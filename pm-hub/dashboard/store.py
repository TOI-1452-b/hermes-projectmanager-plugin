"""The hub's one database, shared by every agent.

Each agent has its own Hermes home (``<root>/profiles/<name>``; the default agent uses ``<root>``),
and the SDK's ``data_dir`` is per agent. Rows written there would be invisible to the others, so the
hub keeps its file at the root: ``<root>/plugin-data/pm-hub/pm-hub.db``.

Standard library only: the agent half imports this file as part of the package, the REST half loads
it by path.
"""

import json
import re
import sqlite3
import sys
import time
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

# When this program started: the gateway, for both halves of the plugin. It is kept outside the module, because
# switching the plugin off and on loads the module again.
STARTED = sys.__dict__.setdefault("_pm_hub_started", time.time_ns() // 1_000_000)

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

-- What the CEO proposed, kept with its request.
CREATE TABLE IF NOT EXISTS proposals (
    request INTEGER PRIMARY KEY REFERENCES owner_requests (id),
    name TEXT NOT NULL,
    goal TEXT NOT NULL,
    brief TEXT NOT NULL
);

-- An agent that is being created, for a project or as the CEO (no request). The row is there from before
-- the first step until everything is saved or undone, so an interrupted setup can be cleaned up.
CREATE TABLE IF NOT EXISTS setups (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    request INTEGER UNIQUE REFERENCES owner_requests (id),
    slug TEXT UNIQUE,
    agent TEXT NOT NULL UNIQUE,
    soul TEXT NOT NULL,
    started_at INTEGER NOT NULL,
    CHECK ((request IS NULL) = (slug IS NULL))
);
CREATE UNIQUE INDEX IF NOT EXISTS one_ceo_setup ON setups (request IS NULL) WHERE request IS NULL;

-- Roles the CEO proposed and the owner approved. The two built-in ones are in roles/roles.json.
CREATE TABLE IF NOT EXISTS roles (
    role TEXT PRIMARY KEY,
    data TEXT NOT NULL,
    changed_at INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS role_proposals (
    request INTEGER PRIMARY KEY REFERENCES owner_requests (id),
    role TEXT NOT NULL,
    data TEXT NOT NULL
);

-- Folders outside its own that an agent asked for. Open from granted_at until ends_at or revoked_at. A row is
-- never deleted, so this is also the log of every grant and revoke.
CREATE TABLE IF NOT EXISTS grants (
    request INTEGER PRIMARY KEY REFERENCES owner_requests (id),
    agent TEXT NOT NULL,
    folder TEXT NOT NULL,
    mode TEXT NOT NULL CHECK (mode IN ('read', 'read-write')),
    granted_at INTEGER,
    ends_at INTEGER,
    revoked_at INTEGER
);

-- The last check of the vault, at most one row. session_id: the chat of the CEO that waits for a check to pass.
CREATE TABLE IF NOT EXISTS vault (
    id INTEGER PRIMARY KEY CHECK (id = 1),
    connected INTEGER NOT NULL DEFAULT 0,
    provider TEXT,
    checked_at INTEGER,
    agent TEXT,
    session_id TEXT
);

-- The work on an approved plan, one row per project, from the first approval on. work.py reads the state from it.
-- request: the inbox line about the current stop. noticed_at: when a page first saw that a restart cut it off.
CREATE TABLE IF NOT EXISTS work (
    project TEXT PRIMARY KEY REFERENCES projects (slug),
    agent TEXT NOT NULL,
    session_id TEXT NOT NULL,
    plan TEXT NOT NULL,
    running INTEGER NOT NULL DEFAULT 0,
    turns INTEGER NOT NULL DEFAULT 0,
    last_activity INTEGER NOT NULL,
    verdict TEXT,
    reason TEXT,
    wait_until INTEGER,
    request INTEGER REFERENCES owner_requests (id),
    noticed_at INTEGER,
    recoveries INTEGER NOT NULL DEFAULT 0,
    restarted_at INTEGER,
    resumed_at INTEGER
);
"""

_PURPOSES = "purpose IN ('project', 'plan', 'result', 'role', 'access', 'paused')"

# Columns that came after the first version of a table.
_ADDED = {
    "projects": {
        "goal": "TEXT NOT NULL DEFAULT ''",
        "status": "TEXT NOT NULL DEFAULT 'planning' CHECK (status IN ('planning', 'working', 'finished'))",
        "report": "TEXT",
        "reported_at": "INTEGER",
        "archived_at": "INTEGER",
    },
    # The agent's main chat, when its first message was sent, and the version of the role it was set up with.
    "agents": {"chat_session": "TEXT", "started_at": "INTEGER", "role_version": "TEXT"},
    # What an approval of this request changes. NULL for ask_owner.
    "owner_requests": {"purpose": f"TEXT CHECK ({_PURPOSES})"},
}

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
        _add_columns(connection)
        _allow_new_purposes(connection)
        connection.execute("PRAGMA foreign_keys = ON")
        with connection:
            yield connection
    finally:
        connection.close()


def _add_columns(connection: sqlite3.Connection) -> None:
    for table, columns in _ADDED.items():
        present = {row["name"] for row in connection.execute(f"PRAGMA table_info({table})")}
        for name, kind in columns.items():
            if name not in present:
                try:
                    connection.execute(f"ALTER TABLE {table} ADD COLUMN {name} {kind}")
                except sqlite3.OperationalError as error:
                    if "duplicate column" not in str(error):  # another process was faster
                        raise


def _allow_new_purposes(connection: sqlite3.Connection) -> None:
    """Older versions allowed fewer purposes. SQLite cannot change a CHECK, so the table is copied once."""
    find = "SELECT sql FROM sqlite_master WHERE name = 'owner_requests'"
    if _PURPOSES in connection.execute(find).fetchone()["sql"]:
        return
    connection.execute("BEGIN IMMEDIATE")
    with connection:
        old = connection.execute(find).fetchone()["sql"]
        if _PURPOSES not in old:  # else another process was faster
            new = re.sub(r"purpose IN \([^)]*\)", _PURPOSES, old).replace("owner_requests", "owner_requests_new", 1)
            connection.execute(new)
            connection.execute("INSERT INTO owner_requests_new SELECT * FROM owner_requests")
            connection.execute("DROP TABLE owner_requests")
            connection.execute("ALTER TABLE owner_requests_new RENAME TO owner_requests")
            connection.execute("CREATE INDEX open_requests ON owner_requests (agent) WHERE status != 'done'")


def _now() -> int:
    """Milliseconds since 1970, UTC."""
    return time.time_ns() // 1_000_000


# What a project's status becomes when the owner approves its plan or its result.
_AFTER_APPROVAL = {"plan": "working", "result": "finished"}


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
            "SELECT slug AS project, p.name, goal, p.status, report, reported_at, archived_at, p.created_at,"
            " a.agent AS project_manager, a.chat_session, a.started_at,"
            " (SELECT count(*) FROM owner_requests r WHERE r.project = p.slug AND r.status = 'needs_you') AS needs_you"
            " FROM projects p LEFT JOIN agents a ON a.project = p.slug AND a.role = 'project-manager'"
            " WHERE ? IS NULL OR slug = ? ORDER BY p.name", (only, only)
        )
        return [dict(row) for row in rows]


def report_project(path: Path, slug: str, report: str) -> None:
    with _open(path) as connection:
        connection.execute("UPDATE projects SET report = ?, reported_at = ? WHERE slug = ?", (report, _now(), slug))


def archive_project(path: Path, slug: str, archived: bool) -> bool:
    """Archive or reopen. False when there is no such project."""
    with _open(path) as connection:
        return bool(connection.execute("UPDATE projects SET archived_at = ? WHERE slug = ?",
                                       (_now() if archived else None, slug)).rowcount)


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
        row = connection.execute("SELECT * FROM agents WHERE agent = ?", (agent,)).fetchone()
        return dict(row) if row else None


def list_agents(path: Path) -> list[dict]:
    with _open(path) as connection:
        return [dict(row) for row in connection.execute("SELECT * FROM agents ORDER BY agent")]


def set_role_version(path: Path, agent: str, version: str) -> None:
    """The agent now has the text and the tools of this version of its role."""
    with _open(path) as connection:
        connection.execute("UPDATE agents SET role_version = ? WHERE agent = ?", (version, agent))


def list_roles(path: Path) -> list[dict]:
    """The approved roles, without the built-in ones."""
    with _open(path) as connection:
        return [{"role": row["role"], **json.loads(row["data"])}
                for row in connection.execute("SELECT role, data FROM roles ORDER BY role")]


def set_agent_chat(path: Path, agent: str, session_id: str, started: bool) -> dict | None:
    """Remember the agent's main chat. None when its first message was already sent."""
    with _open(path) as connection:
        row = connection.execute(
            "UPDATE agents SET chat_session = ?, started_at = ? WHERE agent = ? AND started_at IS NULL RETURNING *",
            (session_id, _now() if started else None, agent)).fetchone()
        return dict(row) if row else None


def begin_setup(path: Path, request: int | None, slug: str | None, agent: str, soul: str) -> dict:
    """Reserve the names before anything is created. ``sqlite3.IntegrityError`` when they are taken."""
    with _open(path) as connection:
        return dict(connection.execute(
            "INSERT INTO setups (request, slug, agent, soul, started_at) VALUES (?, ?, ?, ?, ?) RETURNING *",
            (request, slug, agent, soul, _now())).fetchone())


def list_setups(path: Path) -> list[dict]:
    with _open(path) as connection:
        return [dict(row) for row in connection.execute("SELECT * FROM setups ORDER BY id")]


def end_setup(path: Path, setup: int) -> None:
    """Forget a setup that was undone."""
    with _open(path) as connection:
        connection.execute("DELETE FROM setups WHERE id = ?", (setup,))


def finish_setup(path: Path, setup: int) -> dict | None:
    """Save the project, the role and the owner's approval together, so there is never only a part of them.
    Returns the approved request, or None for the CEO."""
    now = _now()
    with _open(path) as connection:
        row = connection.execute("DELETE FROM setups WHERE id = ? RETURNING *", (setup,)).fetchone()
        if row is None:
            raise LookupError("This setup was already finished or undone.")
        if row["request"] is None:
            connection.execute("INSERT INTO agents (agent, role) VALUES (?, 'ceo')", (row["agent"],))
            return None
        connection.execute("INSERT INTO projects (slug, name, goal, created_at)"
                           " SELECT ?, name, goal, ? FROM proposals WHERE request = ?", (row["slug"], now, row["request"]))
        connection.execute("INSERT INTO agents (agent, role, project) VALUES (?, 'project-manager', ?)",
                           (row["agent"], row["slug"]))
        approved = connection.execute(
            "UPDATE owner_requests SET status = 'with_pm', decision = 'approved', answered_at = ?"
            " WHERE id = ? AND status = 'needs_you' RETURNING *", (now, row["request"])).fetchone()
        if approved is None:
            raise LookupError("This proposal already has an answer.")
        return dict(approved)


def find_proposal(path: Path, request: int) -> dict | None:
    """A proposal that still waits for the owner."""
    with _open(path) as connection:
        row = connection.execute("SELECT p.* FROM proposals p JOIN owner_requests r ON r.id = p.request"
                                 " WHERE r.id = ? AND r.status = 'needs_you'", (request,)).fetchone()
        return dict(row) if row else None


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
                subject: str, body: str, purpose: str | None = None,
                proposal: dict | None = None) -> tuple[dict, bool]:
    """Store a request to the owner. Asking the same again while it is open gives the open one and False.

    With a ``purpose`` it is the new version of what still waits: an older plan, result or proposal with the
    same subject is closed, so the owner never sees two."""
    same = (agent, session_id, kind, subject, body)
    with _open(path) as connection:
        # Take the write lock first, so two calls at the same moment cannot both add it.
        connection.execute("BEGIN IMMEDIATE")
        row = connection.execute(
            "SELECT * FROM owner_requests WHERE agent = ? AND session_id = ? AND kind = ? AND subject = ?"
            " AND body = ? AND status = 'needs_you'", same).fetchone()
        if row:
            return dict(row), False
        if purpose:
            if connection.execute(
                    "SELECT 1 FROM setups JOIN owner_requests r ON r.id = request WHERE r.agent = ? AND r.subject = ?",
                    (agent, subject)).fetchone():
                raise LookupError("The owner has just approved this and it is being set up.")
            connection.execute(
                "UPDATE owner_requests SET status = 'done', decision = 'replied', reply = 'Replaced by a newer version.',"
                " answered_at = ?, delivered_at = ?, closed_at = ?"
                " WHERE agent = ? AND purpose = ? AND subject = ? AND status = 'needs_you'",
                (*[_now()] * 3, agent, purpose, subject))
        row = connection.execute(
            "INSERT INTO owner_requests (agent, session_id, kind, subject, body, role, project, priority, purpose,"
            " created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?) RETURNING *",
            (*same, role, project, priority, purpose, _now())).fetchone()
        if purpose == "role":
            connection.execute("INSERT INTO role_proposals (request, role, data) VALUES (?, ?, ?)",
                               (row["id"], proposal["role"], json.dumps(proposal["data"])))
        elif purpose == "access":
            connection.execute("INSERT INTO grants (request, agent, folder, mode) VALUES (?, ?, ?, ?)",
                               (row["id"], agent, proposal["folder"], proposal["mode"]))
        elif proposal:
            connection.execute("INSERT INTO proposals (request, name, goal, brief) VALUES (?, ?, ?, ?)",
                               (row["id"], proposal["name"], proposal["goal"], proposal["brief"]))
        return dict(row), True


def list_requests(path: Path, done_limit: int = 200) -> list[dict]:
    """Every open request and the latest closed ones. Needs you first, then by priority, then oldest first."""
    with _open(path) as connection:
        rows = connection.execute(
            "SELECT r.*, p.name AS project_name FROM owner_requests r LEFT JOIN projects p ON p.slug = r.project"
            " WHERE r.status != 'done' OR r.id IN"
            " (SELECT id FROM owner_requests WHERE status = 'done' ORDER BY closed_at DESC, id DESC LIMIT ?)"
            " ORDER BY CASE r.status WHEN 'needs_you' THEN 0 WHEN 'with_pm' THEN 1 ELSE 2 END,"
            " CASE r.priority WHEN 'urgent' THEN 0 WHEN 'high' THEN 1 ELSE 2 END, r.created_at, r.id", (done_limit,))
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
                   delivered: bool = False, ends_at: int | None = None) -> dict | None:
    """Record the owner's answer, and what it changes. ``ends_at`` is the end of an approved access. None when there is no such request, it
    already has an answer, or it is a proposal: a yes to that is recorded by ``finish_setup``."""
    now = _now()
    with _open(path) as connection:
        if decision == "denied":
            # The agent did not ask this, so it gets no answer. It just stays paused.
            row = connection.execute(
                "UPDATE owner_requests SET status = 'done', decision = 'denied', answered_at = ?, delivered_at = ?,"
                " closed_at = ? WHERE id = ? AND purpose = 'paused' AND status = 'needs_you' RETURNING *",
                (now, now, now, request)).fetchone()
            if row:
                return dict(row)
        row = connection.execute(
            "UPDATE owner_requests SET status = 'with_pm', decision = ?, reply = ?, answered_at = ?, delivered_at = ?"
            " WHERE id = ? AND status = 'needs_you' AND NOT (purpose IS 'project' AND ? = 'approved')"
            " AND id NOT IN (SELECT request FROM setups WHERE request IS NOT NULL) RETURNING *",
            (decision, reply, now, now if delivered else None, request, decision)).fetchone()
        if row and decision == "approved" and row["purpose"] in _AFTER_APPROVAL:
            connection.execute("UPDATE projects SET status = ? WHERE slug = ?",
                               (_AFTER_APPROVAL[row["purpose"]], row["project"]))
        if row and decision == "approved" and row["purpose"] == "role":
            connection.execute("INSERT INTO roles (role, data, changed_at) SELECT role, data, ? FROM role_proposals"
                               " WHERE request = ? ON CONFLICT (role) DO UPDATE SET data = excluded.data,"
                               " changed_at = excluded.changed_at", (now, request))
        if row and decision == "approved" and row["purpose"] == "access":
            connection.execute("UPDATE grants SET granted_at = ?, ends_at = ? WHERE request = ?", (now, ends_at, request))
        if row and decision == "approved" and row["purpose"] == "plan":
            connection.execute(
                "INSERT INTO work (project, agent, session_id, plan, last_activity) VALUES (?, ?, ?, ?, ?)"
                " ON CONFLICT (project) DO UPDATE SET agent = excluded.agent, session_id = excluded.session_id,"
                " plan = excluded.plan", (row["project"], row["agent"], row["session_id"], row["body"], now))
        if row:
            # The answer starts the agent again, with all its turns.
            connection.execute("UPDATE work SET turns = 0, recoveries = 0, verdict = NULL, reason = NULL, request = NULL,"
                               " noticed_at = NULL, last_activity = ? WHERE agent = ?", (now, row["agent"]))
        return dict(row) if row else None


def list_work(path: Path) -> list[dict]:
    """The work of every project that has an approved plan, with what its state depends on."""
    with _open(path) as connection:
        return [dict(row) for row in connection.execute(
            "SELECT w.*, p.name, p.status, p.archived_at, (SELECT count(*) FROM owner_requests r WHERE r.agent = w.agent"
            " AND r.status = 'needs_you' AND r.purpose IS NOT 'paused') AS waiting"
            " FROM work w JOIN projects p ON p.slug = w.project")]


def find_work(path: Path, agent: str) -> dict | None:
    with _open(path) as connection:
        row = connection.execute("SELECT * FROM work WHERE agent = ?", (agent,)).fetchone()
        return dict(row) if row else None


def ask_to_continue(path: Path, project: str, subject: str, why: str) -> dict | None:
    """The inbox line about work that stopped, once for each stop. None when there already is one."""
    with _open(path) as connection:
        connection.execute("BEGIN IMMEDIATE")
        row = connection.execute("SELECT * FROM work WHERE project = ? AND request IS NULL", (project,)).fetchone()
        if row is None:
            return None
        request = connection.execute(
            "INSERT INTO owner_requests (agent, session_id, kind, subject, body, role, project, priority, purpose,"
            " created_at) VALUES (?, ?, 'approval', ?, ?, 'project-manager', ?, 'high', 'paused', ?) RETURNING *",
            (row["agent"], row["session_id"], subject, why, project, _now())).fetchone()
        connection.execute("UPDATE work SET request = ? WHERE project = ?", (request["id"], project))
        return dict(request)


def forget_question(path: Path, project: str) -> None:
    """The owner answered the last line about this stop and may now be asked again."""
    with _open(path) as connection:
        connection.execute("UPDATE work SET request = NULL WHERE project = ?", (project,))


def notice_restart(path: Path, project: str) -> int:
    """When a page first saw that a restart cut this work off."""
    with _open(path) as connection:
        return connection.execute("UPDATE work SET noticed_at = coalesce(noticed_at, ?) WHERE project = ?"
                                  " RETURNING noticed_at", (_now(), project)).fetchone()["noticed_at"]


def _work_goes_on(connection: sqlite3.Connection, agent: str) -> bool:
    """The question whether to continue has answered itself. True when a line left the inbox."""
    now = _now()
    connection.execute("UPDATE work SET request = NULL, noticed_at = NULL WHERE agent = ?", (agent,))
    return bool(connection.execute(
        "UPDATE owner_requests SET status = 'done', decision = 'replied', reply = 'The work went on.', answered_at = ?,"
        " delivered_at = ?, closed_at = ? WHERE agent = ? AND purpose = 'paused' AND status = 'needs_you'",
        (now, now, now, agent)).rowcount)


def work_turn_starts(path: Path, agent: str, session_id: str, after_restart: bool) -> bool:
    """``session_id``: Hermes gives a long chat a new one when it compresses it. True when this took a line out of
    the inbox."""
    now = _now()
    with _open(path) as connection:
        if after_restart:
            connection.execute("UPDATE work SET restarted_at = ?, resumed_at = ?, recoveries = recoveries + 1"
                               " WHERE agent = ?", (STARTED, now, agent))
        connection.execute("UPDATE work SET running = 1, session_id = ?, last_activity = ?, verdict = NULL,"
                           " reason = NULL, wait_until = NULL WHERE agent = ?", (session_id, now, agent))
        return _work_goes_on(connection, agent)


def work_turn_ends(path: Path, agent: str, session_id: str, completed: bool, verdict: str | None) -> None:
    with _open(path) as connection:
        connection.execute("UPDATE work SET running = 0, session_id = ?, last_activity = ?, verdict = ?, turns = turns + ?,"
                           " recoveries = CASE WHEN ? THEN 0 ELSE recoveries END WHERE agent = ?",
                           (session_id, _now(), verdict, completed, completed, agent))


def judge_work(path: Path, agent: str, verdict: str, reason: str, seconds: int) -> bool:
    """Save what Hermes' judge said after the last turn. False when the next turn already runs."""
    now = _now()
    with _open(path) as connection:
        return bool(connection.execute(
            "UPDATE work SET verdict = ?, reason = ?, wait_until = ? WHERE agent = ? AND NOT running",
            (verdict, reason, now + seconds * 1000, agent)).rowcount)


def touch_work(path: Path, agent: str) -> bool:
    """The agent did something. Not counted while a restart is unrepaired: another chat of the agent would hide it.
    True when this took a line out of the inbox."""
    with _open(path) as connection:
        row = connection.execute("UPDATE work SET last_activity = ? WHERE agent = ? AND last_activity >= ? RETURNING *",
                                 (_now(), agent, STARTED)).fetchone()
        return bool(row and row["running"] and row["request"]) and _work_goes_on(connection, agent)


def list_grants(path: Path, agent: str) -> list[dict]:
    """The folders that are open to an agent right now, besides its own."""
    with _open(path) as connection:
        rows = connection.execute(
            "SELECT * FROM grants WHERE agent = ? AND granted_at IS NOT NULL AND revoked_at IS NULL"
            " AND (ends_at IS NULL OR ends_at > ?) ORDER BY folder, request", (agent, _now()))
        return [dict(row) for row in rows]


def revoke_grant(path: Path, request: int) -> bool:
    """False when there is no such grant, or it was already revoked."""
    with _open(path) as connection:
        return bool(connection.execute("UPDATE grants SET revoked_at = ? WHERE request = ? AND granted_at IS NOT NULL"
                                       " AND revoked_at IS NULL", (_now(), request)).rowcount)


def vault(path: Path) -> dict:
    """Whether a vault passed its last check, which one and when."""
    if not path.exists():
        return {"connected": False, "provider": None, "checked_at": None}
    with _open(path) as connection:
        row = connection.execute("SELECT connected, provider, checked_at FROM vault").fetchone()
        return {**dict(row), "connected": bool(row["connected"])} if row else {
            "connected": False, "provider": None, "checked_at": None}


def await_vault(path: Path, agent: str, session_id: str) -> None:
    """Remember the chat that wants to hear when a vault is connected."""
    with _open(path) as connection:
        connection.execute("INSERT INTO vault (id, agent, session_id) VALUES (1, ?, ?) ON CONFLICT (id) DO UPDATE SET"
                           " agent = excluded.agent, session_id = excluded.session_id", (agent, session_id))


def save_vault_check(path: Path, provider: str, passed: bool) -> dict | None:
    """Save a check. Returns the chat to tell about a new connection: the one that waits, else the CEO's own."""
    with _open(path) as connection:
        connection.execute("BEGIN IMMEDIATE")
        connection.execute("INSERT OR IGNORE INTO vault (id) VALUES (1)")
        before = connection.execute("SELECT * FROM vault").fetchone()
        if not passed:
            # Trying the other vault does not disconnect the one that works.
            connection.execute("UPDATE vault SET connected = 0, checked_at = ? WHERE provider = ?", (_now(), provider))
            return None
        connection.execute("UPDATE vault SET connected = 1, provider = ?, checked_at = ?, agent = NULL, session_id = NULL",
                           (provider, _now()))
        if before["session_id"]:
            return {"agent": before["agent"], "session_id": before["session_id"]}
        if before["connected"]:
            return None
        ceo = connection.execute("SELECT agent, chat_session AS session_id FROM agents WHERE role = 'ceo'"
                                 " AND started_at IS NOT NULL").fetchone()
        return dict(ceo) if ceo else None


# Not "Message from …": the Webapp takes that for a chat between two agents and folds the reply away.
VAULT_MESSAGE = ("Pm-ai-hub: a vault is connected and Hermes' test read passed. Projects are unlocked. Tell "
                 "the owner in one sentence, then continue with what they wanted.")


def deliver_request(path: Path, request: int) -> dict | None:
    """The answer reached the agent."""
    return _change_request(path, request, "delivered_at = ?", (_now(),), "status = 'with_pm' AND delivered_at IS NULL")


def close_request(path: Path, request: int) -> dict | None:
    """The agent finished its work on the answer."""
    return _change_request(path, request, "status = 'done', closed_at = ?", (_now(),),
                           "status = 'with_pm' AND delivered_at IS NOT NULL")


def set_request_priority(path: Path, request: int, priority: str) -> dict | None:
    return _change_request(path, request, "priority = ?", (priority,), "status != 'done'")


_APPROVED = {
    None: "Continue with exactly what you asked for.",
    "project": "The project now exists, with its folder, its brief and its Project Manager, who sends the owner a plan "
               "next. Do not propose it again and do not create anything for it. Tell the owner in one sentence.",
    "plan": "Start the work now, exactly as planned. Use report_status after each step, and submit_result at the end.",
    "result": "The project is finished. Thank the owner in one sentence and stop.",
    "role": "The role is saved and shows in the Role Hub. Do not propose it again. Tell the owner in one sentence.",
    "access": "The folder is open to you now, with everything in it. Use its full path. The owner can end this at any "
              "time. Continue your work.",
    "paused": "",
}
_TRY_AGAIN = {
    None: "do not do it, and do not look for a way around it. If it is still needed, send a new request with "
          "ask_owner and say what changed.",
    "project": "the project does not exist. Change the proposal to fit the owner's comment and call propose_project "
               "again. Without a comment, ask the owner what should change.",
    "plan": "do not start the work. Change the plan to fit the owner's comment and call submit_plan again.",
    "result": "the project is not finished. Fix what the owner's comment says and call submit_result again.",
    "role": "nothing about the roles changed. Change the proposal to fit the owner's comment and send it again. "
            "Without a comment, ask the owner what should change.",
    "access": "you have no access to the folder. Do not look for another way to it. Continue without it. If it is "
              "still needed, send a new request with request_access and say what changed.",
}


def answer_message(row: dict) -> str:
    """The answer from the inbox, as the message the agent gets in its session."""
    if row["purpose"] == "paused":
        return (f"Pm-ai-hub: your work had stopped, and the owner wants you to continue it (#{row['id']}). See what is "
                "already done in your project folder, then go on with the approved plan. If you need a decision or an "
                "answer from the owner, ask with ask_owner. When everything is done, call submit_result.")
    # The agent wrote the subject. Hermes opens a file behind an "@file:" in a message, and a wide @ is only text.
    subject = row["subject"].replace("@", "\uff20")
    about = f'Answer from the owner to your request #{row["id"]} "{subject}": '
    if row["decision"] == "approved":
        return f"{about}APPROVED. {_APPROVED[row['purpose']]}"
    comment = f"\n\nThe owner's comment: {row['reply']}" if row["reply"] else ""
    return f"{about}DENIED. This is final for this request: {_TRY_AGAIN[row['purpose']]}{comment}"


RESTART_MESSAGE = ("Pm-ai-hub: Hermes was restarted while you worked. See what is already done in your project folder, "
                   "then go on with the approved plan. Do not repeat finished steps.")


def answer_submission(row: dict) -> str:
    """The id the answer is sent under. Hermes runs a message with the same id only once."""
    return f"pm-hub-request-{row['id']}-{row['created_at']}"
