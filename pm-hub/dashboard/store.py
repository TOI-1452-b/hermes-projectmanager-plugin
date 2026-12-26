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
)
"""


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
        with connection:
            connection.execute(_SCHEMA)
            yield connection
    finally:
        connection.close()


def add_ping(path: Path, agent: str, session_id: str) -> dict:
    """Store one ping. ``created_at`` is in milliseconds since 1970, UTC."""
    created_at = time.time_ns() // 1_000_000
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
