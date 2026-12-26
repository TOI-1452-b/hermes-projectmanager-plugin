"""The hub's one database, shared by every agent.

Each agent has its own Hermes home (``<root>/profiles/<name>``; the default agent uses ``<root>``),
and the SDK's ``data_dir`` is per agent. Rows written there would be invisible to the others, so the
hub keeps its file at the root: ``<root>/plugin-data/pm-hub/pm-hub.db``.

Standard library only: the agent half imports this file as part of the package, the REST half loads
it by path.
"""

import sqlite3
import time
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

_SCHEMA = """
CREATE TABLE IF NOT EXISTS pings (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    agent TEXT NOT NULL,
    session_id TEXT NOT NULL,
    created_at INTEGER NOT NULL
);

CREATE TABLE IF NOT EXISTS projects (
    slug TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    created_at INTEGER NOT NULL
);

-- Who is part of Pm-ai-hub. The CEO has no project, every other role has exactly one.
CREATE TABLE IF NOT EXISTS agents (
    agent TEXT PRIMARY KEY,
    role TEXT NOT NULL,
    project TEXT REFERENCES projects (slug),
    CHECK ((role = 'ceo') = (project IS NULL))
);
CREATE UNIQUE INDEX IF NOT EXISTS one_ceo ON agents (role) WHERE role = 'ceo';
CREATE UNIQUE INDEX IF NOT EXISTS one_manager ON agents (project) WHERE role = 'project-manager';

-- Every tool call. outcome: started (never finished), ok, refused or failed.
CREATE TABLE IF NOT EXISTS calls (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    agent TEXT NOT NULL,
    role TEXT,
    project TEXT,
    session_id TEXT NOT NULL,
    tool TEXT NOT NULL,
    arguments TEXT NOT NULL,
    outcome TEXT NOT NULL DEFAULT 'started',
    result TEXT,
    created_at INTEGER NOT NULL,
    finished_at INTEGER
);

-- What agents asked the owner. A row is never deleted, and an answer is never changed.
-- status: needs_you (waiting for the owner), with_pm (answered, the agent is on it) or done.
CREATE TABLE IF NOT EXISTS owner_requests (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    agent TEXT NOT NULL,
    role TEXT NOT NULL,
    project TEXT REFERENCES projects (slug),
    session_id TEXT NOT NULL,
    kind TEXT NOT NULL CHECK (kind IN ('approval', 'information')),
    priority TEXT NOT NULL CHECK (priority IN ('urgent', 'high', 'normal')),
    subject TEXT NOT NULL,
    body TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'needs_you' CHECK (status IN ('needs_you', 'with_pm', 'done')),
    decision TEXT CHECK (decision IN ('approved', 'denied', 'replied')),
    reply TEXT,
    created_at INTEGER NOT NULL,
    answered_at INTEGER,
    delivered_at INTEGER,
    closed_at INTEGER,
    CHECK ((status = 'needs_you') = (decision IS NULL))
);
CREATE INDEX IF NOT EXISTS open_requests ON owner_requests (agent) WHERE status != 'done';
"""

# A log row keeps the start of a long result, so the log does not become a second copy of the data.
_RESULT_LIMIT = 2000


def database(profile_home: Path) -> Path:
    """The shared file, found from the home of whichever agent is asking."""
    home = Path(profile_home)
    root = home.parent.parent if home.parent.name == "profiles" else home
    return root / "plugin-data" / "pm-hub" / "pm-hub.db"


@contextmanager
def _open(path: Path) -> Iterator[sqlite3.Connection]:
    path.parent.mkdir(parents=True, exist_ok=True)
    # Agents can run in separate processes: wait for another writer instead of failing.
    connection = sqlite3.connect(path, timeout=10)
    try:
        connection.row_factory = sqlite3.Row
        connection.executescript(_SCHEMA)
        connection.execute("PRAGMA foreign_keys = ON")
        with connection:
            yield connection
    finally:
        connection.close()


def _now() -> int:
    """Milliseconds since 1970, UTC."""
    return time.time_ns() // 1_000_000


def add_ping(path: Path, agent: str, session_id: str) -> dict:
    """Store one ping."""
    created_at = _now()
    with _open(path) as connection:
        cursor = connection.execute(
            "INSERT INTO pings (agent, session_id, created_at) VALUES (?, ?, ?)",
            (agent, session_id, created_at),
        )
        return {"id": cursor.lastrowid, "agent": agent, "session_id": session_id, "created_at": created_at}


def list_pings(path: Path, limit: int = 100) -> list[dict]:
    """The latest pings, newest first."""
    if not path.exists():
        return []
    with _open(path) as connection:
        rows = connection.execute(
            "SELECT id, agent, session_id, created_at FROM pings ORDER BY id DESC LIMIT ?", (limit,)
        )
        return [dict(row) for row in rows]


def add_project(path: Path, slug: str, name: str) -> None:
    with _open(path) as connection:
        connection.execute("INSERT INTO projects (slug, name, created_at) VALUES (?, ?, ?)", (slug, name, _now()))


def list_projects(path: Path, only: str | None = None) -> list[dict]:
    """Every project by name, or the one with the short name ``only``."""
    with _open(path) as connection:
        rows = connection.execute(
            "SELECT slug AS project, name, agent AS project_manager, created_at FROM projects"
            " LEFT JOIN agents ON agents.project = projects.slug AND role = 'project-manager'"
            " WHERE ? IS NULL OR slug = ? ORDER BY name", (only, only)
        )
        return [dict(row) for row in rows]


def set_agent(path: Path, agent: str, role: str, project: str | None = None) -> None:
    """Give an agent its role, replacing the one it had."""
    with _open(path) as connection:
        connection.execute(
            "INSERT INTO agents (agent, role, project) VALUES (?, ?, ?)"
            " ON CONFLICT (agent) DO UPDATE SET role = excluded.role, project = excluded.project",
            (agent, role, project),
        )


def remove_agent(path: Path, agent: str) -> None:
    with _open(path) as connection:
        connection.execute("DELETE FROM agents WHERE agent = ?", (agent,))


def find_agent(path: Path, agent: str) -> dict | None:
    with _open(path) as connection:
        row = connection.execute("SELECT agent, role, project FROM agents WHERE agent = ?", (agent,)).fetchone()
        return dict(row) if row else None


def list_agents(path: Path) -> list[dict]:
    with _open(path) as connection:
        return [dict(row) for row in connection.execute("SELECT agent, role, project FROM agents ORDER BY agent")]


def start_call(path: Path, agent: str, role: str | None, project: str | None, session_id: str, tool: str,
               arguments: str) -> int:
    """Log a tool call before it runs and return its id."""
    with _open(path) as connection:
        return connection.execute(
            "INSERT INTO calls (agent, role, project, session_id, tool, arguments, created_at)"
            " VALUES (?, ?, ?, ?, ?, ?, ?)", (agent, role, project, session_id, tool, arguments, _now())
        ).lastrowid


def finish_call(path: Path, call: int, outcome: str, result: str) -> None:
    with _open(path) as connection:
        connection.execute("UPDATE calls SET outcome = ?, result = ?, finished_at = ? WHERE id = ?",
                           (outcome, result[:_RESULT_LIMIT], _now(), call))


def list_calls(path: Path, limit: int = 100) -> list[dict]:
    """The latest tool calls, newest first."""
    with _open(path) as connection:
        return [dict(row) for row in connection.execute("SELECT * FROM calls ORDER BY id DESC LIMIT ?", (limit,))]


def add_request(path: Path, agent: str, role: str, project: str | None, session_id: str, kind: str, priority: str,
                subject: str, body: str) -> tuple[dict, bool]:
    """Store a request to the owner. Asking the same again while it is open gives the open one and False."""
    same = (agent, session_id, kind, subject, body)
    with _open(path) as connection:
        # One statement, so two calls at the same moment cannot both add it.
        added = connection.execute(
            "INSERT INTO owner_requests (agent, session_id, kind, subject, body, role, project, priority, created_at)"
            " SELECT ?, ?, ?, ?, ?, ?, ?, ?, ? WHERE NOT EXISTS (SELECT 1 FROM owner_requests WHERE agent = ?"
            " AND session_id = ? AND kind = ? AND subject = ? AND body = ? AND status = 'needs_you')",
            (*same, role, project, priority, _now(), *same)
        ).rowcount
        row = connection.execute(
            "SELECT * FROM owner_requests WHERE agent = ? AND session_id = ? AND kind = ? AND subject = ?"
            " AND body = ? AND status = 'needs_you'", same).fetchone()
        return dict(row), bool(added)


def list_requests(path: Path, done_limit: int = 200) -> list[dict]:
    """Every open request and the latest closed ones. Needs you first, then by priority, then oldest first."""
    with _open(path) as connection:
        rows = connection.execute(
            "SELECT r.*, p.name AS project_name FROM owner_requests r LEFT JOIN projects p ON p.slug = r.project"
            " WHERE status != 'done' OR id IN"
            " (SELECT id FROM owner_requests WHERE status = 'done' ORDER BY closed_at DESC, id DESC LIMIT ?)"
            " ORDER BY CASE status WHEN 'needs_you' THEN 0 WHEN 'with_pm' THEN 1 ELSE 2 END,"
            " CASE priority WHEN 'urgent' THEN 0 WHEN 'high' THEN 1 ELSE 2 END, created_at, id", (done_limit,))
        return [dict(row) for row in rows]


def open_requests(path: Path, agent: str) -> list[dict]:
    """The requests of one agent that are not done, oldest first."""
    if not path.exists():
        return []
    with _open(path) as connection:
        rows = connection.execute(
            "SELECT * FROM owner_requests WHERE agent = ? AND status != 'done' ORDER BY id", (agent,))
        return [dict(row) for row in rows]


def _change_request(path: Path, request: int, change: str, values: tuple, only_if: str) -> dict | None:
    with _open(path) as connection:
        row = connection.execute(f"UPDATE owner_requests SET {change} WHERE id = ? AND {only_if} RETURNING *",
                                 (*values, request)).fetchone()
        return dict(row) if row else None


def answer_request(path: Path, request: int, decision: str, reply: str | None = None,
                   delivered: bool = False) -> dict | None:
    """Record the owner's answer. None when there is no such request or it already has an answer."""
    now = _now()
    return _change_request(path, request, "status = 'with_pm', decision = ?, reply = ?, answered_at = ?, delivered_at = ?",
                           (decision, reply, now, now if delivered else None), "status = 'needs_you'")


def deliver_request(path: Path, request: int) -> dict | None:
    """The answer reached the agent."""
    return _change_request(path, request, "delivered_at = ?", (_now(),), "status = 'with_pm' AND delivered_at IS NULL")


def close_request(path: Path, request: int) -> dict | None:
    """The agent finished its work on the answer."""
    return _change_request(path, request, "status = 'done', closed_at = ?", (_now(),),
                           "status = 'with_pm' AND delivered_at IS NOT NULL")


def set_request_priority(path: Path, request: int, priority: str) -> dict | None:
    return _change_request(path, request, "priority = ?", (priority,), "status != 'done'")


def answer_message(row: dict) -> str:
    """The answer from the inbox, as the message the agent gets in its session."""
    about = f'Answer from the owner to your request #{row["id"]} "{row["subject"]}": '
    if row["decision"] == "approved":
        return about + "APPROVED. Continue with exactly what you asked for."
    return about + ("DENIED. This is final for this request: do not do it, and do not look for a way around it. "
                    "If it is still needed, send a new request with ask_owner and say what changed.")


def answer_submission(row: dict) -> str:
    """The id the answer is sent under. Hermes runs a message with the same id only once."""
    return f"pm-hub-request-{row['id']}-{row['created_at']}"
