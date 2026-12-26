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
