"""Delete an archived project for good: its rows, the agents Pm-ai-hub created for it, and its folder.

Only the owner's page starts this, and only the page can ask Hermes to delete an agent. So the page calls
``advance`` again and again: each call does what the server can do by itself and names what the page has to do next.
Every decision is made here, from the database and the disk, and is made again on every call.

What this reads in an agent's own home (chats, goals, scheduled jobs, channels) has no function in the plugin SDK for
another agent. ``docs/14-answers.md`` says where Hermes keeps it. It is only read, never changed.
"""

import base64
import json
import os
import re
import secrets
import shutil
import sqlite3
import threading
import time
import zipfile
from pathlib import Path
from urllib.parse import quote

STEPS = ("check", "stop", "grants", "requests", "tasks", "agents", "folder", "record")
PART = 4 * 1024 * 1024
_OLD_DOWNLOAD_S = 3600
_one_at_a_time = threading.RLock()


class Refused(Exception):
    """This cannot be done. The owner reads the message."""


# --- the project folder ----------------------------------------------------------------------------


def folder(home: Path, slug: str) -> Path:
    """The folder of this project, only when it really is that folder: no other path, and no link on the way."""
    if not slug or slug in (".", "..") or "/" in slug or "\\" in slug or "\0" in slug:
        raise Refused(f"'{slug}' is not a name of a project folder.")
    path = home / "workspace" / "company" / "projects" / slug
    if os.path.realpath(path) != os.path.join(os.path.realpath(home), "workspace", "company", "projects", slug):
        raise Refused(f"{path} is a link, or lies behind one. Pm-ai-hub does not delete through links.")
    if path.exists() and not path.is_dir():
        raise Refused(f"{path} is not a folder.")
    return path


def _walk(path: Path):
    """Every folder and every file below ``path``. Links are given as files and never followed."""
    def stop(error: OSError):
        raise error

    if not path.is_dir():
        return
    for current, folders, names in os.walk(path, onerror=stop):
        for name in folders:
            yield Path(current) / name, not (Path(current) / name).is_symlink()
        for name in names:
            yield Path(current) / name, False


def count_files(path: Path) -> dict:
    files = size = links = 0
    for entry, is_folder in _walk(path):
        if entry.is_symlink():
            links += 1
        elif not is_folder:
            files += 1
            size += entry.lstat().st_size
    return {"files": files, "size": size, "links": links}


def _downloads(home: Path) -> Path:
    return home / "plugin-data" / "pm-hub" / "downloads"


def _forget_downloads(home: Path, slug: str) -> None:
    """Remove the archives of this project, and those of others that nobody fetched to the end."""
    for path in _downloads(home).glob("*.zip"):
        if path.name.rpartition("-")[0] == slug or time.time() - path.stat().st_mtime > _OLD_DOWNLOAD_S:
            path.unlink(missing_ok=True)


def pack(home: Path, slug: str) -> dict:
    """Put the project folder into one archive, for the page to fetch in parts. Links are left out: they can lead
    outside."""
    base = folder(home, slug)
    if not base.is_dir():
        raise Refused("The project folder is not there any more.")
    _downloads(home).mkdir(parents=True, exist_ok=True)
    _forget_downloads(home, slug)
    ident = secrets.token_hex(16)
    path = _downloads(home) / f"{slug}-{ident}.zip"
    try:
        with zipfile.ZipFile(path, "x", zipfile.ZIP_DEFLATED, strict_timestamps=False) as archive:
            for entry, is_folder in _walk(base):
                if not entry.is_symlink() and (is_folder or entry.is_file()):
                    archive.write(entry, Path(slug) / entry.relative_to(base))
    except BaseException:
        path.unlink(missing_ok=True)
        raise
    return {"id": ident, "name": f"{slug}.zip", "parts": -(-path.stat().st_size // PART)}


def fetch(home: Path, slug: str, ident: str, part: int) -> str:
    """One part of an archive, as base64. The last one removes the archive."""
    if not re.fullmatch(r"[0-9a-f]{32}", ident) or part < 0:
        raise FileNotFoundError(ident)
    path = _downloads(home) / f"{slug}-{ident}.zip"
    if path.parent != _downloads(home):
        raise FileNotFoundError(ident)
    with path.open("rb") as archive:
        archive.seek(part * PART)
        data = archive.read(PART)
    if (part + 1) * PART >= path.stat().st_size:
        path.unlink(missing_ok=True)
    return base64.b64encode(data).decode()


# --- the agents ------------------------------------------------------------------------------------


def _yaml(path: Path) -> dict:
    # Not at the top of the file: Hermes loads this file for each agent, and an agent's own Python environment can be
    # without yaml. That must not take the other pages down. And without it a renamed agent would not be recognised.
    try:
        import yaml
    except ImportError as error:
        raise Refused("This cannot be checked while this agent is selected. Select the default agent in Hermes and open "
                      "this window again.") from error
    try:
        found = yaml.safe_load(path.read_text(encoding="utf-8-sig"))
    except (OSError, ValueError, yaml.YAMLError):
        return {}
    return found if isinstance(found, dict) else {}


def _json(path: Path) -> object:
    try:
        return json.loads(path.read_text(encoding="utf-8-sig"), strict=False)
    except FileNotFoundError:
        return {}


def _ask(home: Path, sql: str, *values) -> list[tuple]:
    """Read from the chats database of one agent."""
    path = home / "state.db"
    if not path.exists():
        return []
    try:
        connection = sqlite3.connect(f"file:{quote(str(path))}?mode=ro", uri=True, timeout=10)
        try:
            return connection.execute(sql, values).fetchall()
        finally:
            connection.close()
    except sqlite3.Error as error:
        raise Refused(f"The chats of the agent {home.name} cannot be read ({error}), so it is not known whether it "
                      "is working.") from error


def _tombstone(home: Path) -> str | None:
    """What Hermes noted about deleting this agent: ``incomplete``, ``deleted`` or nothing."""
    try:
        return (home.parent / ".deleted" / home.name).read_text(encoding="utf-8").strip()
    except OSError:
        return None


def _is_there(home: Path) -> bool:
    # After a finished deletion Hermes can leave an empty shell, which it does not count as an agent either.
    return os.path.lexists(home) and _tombstone(home) != "deleted"


def is_agent(home: Path, agent: str) -> bool:
    """Whether Hermes still has this agent. The default agent lives in the home itself."""
    return agent == "default" or _is_there(home / "profiles" / agent)


def is_working(home: Path) -> bool:
    # Hermes holds a lease for every running turn, on every channel, and renews it every minute.
    return bool(_ask(home, "SELECT 1 FROM session_turn_leases WHERE expires_at > ? LIMIT 1", time.time()))


def _active_goals(home: Path) -> list[str]:
    found = []
    # Only of chats that are still there: the goal of a deleted chat runs no more, and nobody could stop it.
    for chat, value in _ask(home, "SELECT s.id, m.value FROM state_meta m JOIN sessions s ON m.key = 'goal:' || s.id"):
        try:
            if json.loads(value)["status"] == "active":
                found.append(chat)
        except (KeyError, TypeError, ValueError):
            continue
    return found


def _jobs(home: Path) -> list[dict]:
    try:
        found = _json(home / "cron" / "jobs.json")
    except (OSError, ValueError) as error:
        raise Refused(f"The scheduled jobs of the agent {home.name} cannot be read ({error}).") from error
    jobs = found.get("jobs", []) if isinstance(found, dict) else found
    if isinstance(jobs, dict):
        jobs = [{"id": key, **job} for key, job in jobs.items() if isinstance(job, dict)]
    return [job for job in jobs or [] if isinstance(job, dict)]


def _runs(job: dict) -> bool:
    return bool(job.get("enabled", True)) and job.get("state") not in ("paused", "completed") and not job.get("paused_at")


def _channels(home: Path, agent: str) -> list[str]:
    """The messaging channels of an agent: what its settings switch on, and what a running gateway serves for it."""
    own, found = home / "profiles" / agent, set()
    settings = _yaml(own / "config.yaml")
    gateway = settings.get("gateway")
    for platforms in (settings.get("platforms"), gateway.get("platforms") if isinstance(gateway, dict) else None):
        if isinstance(platforms, dict):
            found |= {str(name) for name, row in platforms.items() if isinstance(row, dict) and row.get("enabled")}
    for path, prefix in ((home / "gateway_state.json", f"{agent}:"), (own / "gateway_state.json", "")):
        try:
            state = _json(path)
        except (OSError, ValueError):
            continue
        platforms = state.get("platforms") if isinstance(state, dict) else None
        for name in platforms if isinstance(platforms, dict) else ():
            if name.startswith(prefix) and ":" not in name[len(prefix):]:
                found.add(name[len(prefix):])
    return sorted(found)


def _new_name(home: Path, agent: str) -> str | None:
    """The name an agent has now, when it was renamed in Hermes."""
    for path in sorted((home / "profiles").glob("*/profile.yaml")):
        if path.parent.name != agent and agent in (_yaml(path).get("previous_names") or []):
            return path.parent.name
    return None


def _is_the_one(home: Path, row: dict, slug: str, new_name: str | None) -> bool:
    """Whether the agent in Hermes is the one the record means, not a later one with the same name. Hermes has no id
    for an agent besides its name. But its main chat, which the record names, exists only in this agent. When there is
    no such chat, its role text must name this project's folder."""
    own = home / "profiles" / row["agent"]
    if row["chat_session"] and _ask(own, "SELECT 1 FROM sessions WHERE id = ?", row["chat_session"]):
        return True
    if new_name:
        return False
    try:
        soul = (own / "SOUL.md").read_text(encoding="utf-8")
    except (OSError, ValueError):
        return False
    return re.search(rf"workspace/company/projects/{re.escape(slug)}(?![\w.-]*\w)", soul) is not None


def judge(home: Path, row: dict, slug: str, elsewhere: set[str], planned: list[str]) -> dict:
    """What happens to one agent on record for this project: ``delete``, ``keep`` or ``gone``, and why."""
    agent, own = row["agent"], home / "profiles" / row["agent"]

    def is_(action: str, why: str = "") -> dict:
        return {"agent": agent, "action": action, "why": why}

    stays = "It stays, without its role and without the limits of Pm-ai-hub."
    if row["role"] == "ceo" or agent == "default" or not re.fullmatch(r"[a-z0-9][a-z0-9_-]{0,63}", agent):
        return is_("keep", "Pm-ai-hub never deletes this agent.")
    if agent in elsewhere:
        return is_("keep", f"It is also on record for another project. {stays}")
    if own.is_symlink():
        return is_("keep", f"Its folder is a link. {stays}")
    if not _is_there(own):
        new_name = _new_name(home, agent)
        return is_("gone", f"It is now called {new_name} in Hermes. It stays." if new_name else
                   "It is not in Hermes any more.")
    if not row["created_here"]:
        return is_("keep", f"Pm-ai-hub did not create it. {stays}")
    if agent in planned and _tombstone(own) == "incomplete":
        return is_("delete")  # Hermes began to delete it and did not finish, so its files can be gone in part.
    if not _is_the_one(home, row, slug, _new_name(home, agent)):
        return is_("keep", f"There is an agent with this name, but it is not certain that Pm-ai-hub created it. {stays}")
    return is_("delete")


def _half_gone(home: Path, agent: str) -> bool:
    return _tombstone(home / "profiles" / agent) == "incomplete"


def _facts(home: Path, agent: str) -> dict:
    if _half_gone(home, agent):
        return {"chats": 0, "jobs": 0, "channels": [], "working": False}
    own = home / "profiles" / agent
    [[chats]] = _ask(own, "SELECT count(*) FROM sessions WHERE parent_session_id IS NULL") or [[0]]
    return {"chats": chats, "jobs": len(_jobs(own)), "channels": _channels(home, agent), "working": is_working(own)}


# --- the deletion ----------------------------------------------------------------------------------


def _agents(store, path: Path, home: Path, slug: str) -> list[dict]:
    begun = store.find_deletion(path, slug)
    elsewhere = store.agents_elsewhere(path, slug)
    return [judge(home, row, slug, elsewhere, begun["plan"]["agents"] if begun else [])
            for row in store.list_agents(path) if row["project"] == slug]


def _must_be_archived(project: dict) -> None:
    if project["archived_at"] is None:
        raise Refused("Archive the project first. Only an archived project can be deleted.")


def preview(store, path: Path, home: Path, project: dict) -> dict:
    """What would be deleted right now, and what stays."""
    _must_be_archived(project)
    slug = project["project"]
    base = folder(home, slug)
    agents = [{**row, **(_facts(home, row["agent"]) if row["action"] == "delete" else {})}
              for row in _agents(store, path, home, slug)]
    everyone = store.list_agents(path)
    doomed = {row["agent"] for row in agents if row["action"] == "delete"}
    try:
        present = {entry.name for entry in (home / "profiles").iterdir()
                   if entry.is_dir() and not entry.name.startswith(".") and _is_there(entry)}
    except OSError:
        present = set()
    ceo = next((row["agent"] for row in everyone if row["role"] == "ceo"), None)
    return {
        "project": slug, "name": project["name"], "folder": {"path": str(base), "there": base.is_dir(), **count_files(base)},
        "record": {**store.count_records(path, slug), "reports": int(bool(project["report"]))}, "agents": agents,
        # The default agent lives in the home itself, not under profiles.
        "stays": {"ceo": ceo, "projects": len(store.list_projects(path)) - 1, "agents": len(present - doomed - {ceo}) + 1},
        "deletion": state(store.find_deletion(path, slug))}


def state(begun: dict | None) -> dict | None:
    """An unfinished deletion, for the page."""
    return begun and {"step": begun["step"], "error": begun["error"], "done": begun["plan"]["done"],
                      "removed": begun["plan"]["removed"]}


def advance(store, path: Path, home: Path, project: dict, name: str, shown: list[str], did: str | None = None,
            error: str | None = None) -> dict:
    """Go on with the deletion as far as the server can.

    ``name``: what the owner typed. ``shown``: the agents the owner saw in the preview. It only ever narrows: an agent
    that was not shown stops the deletion. ``did``: what the page has just tried, and ``error`` why that failed.

    Returns ``todo`` (for the page: ``stop`` or ``agent``), ``failed`` or ``finished``. Raises ``Refused`` when nothing
    was begun.
    """
    with _one_at_a_time:
        return _advance(store, path, home, project, name, shown, did, error)


def _advance(store, path, home, project, name, shown, did, error) -> dict:
    slug = project["project"]
    _must_be_archived(project)
    if name != project["name"]:
        raise Refused("The name does not match the name of the project.")
    begun = store.find_deletion(path, slug)
    step = "check"
    try:
        base = folder(home, slug)
        agents = [row["agent"] for row in _agents(store, path, home, slug) if row["action"] == "delete"]
        unseen = [agent for agent in agents if agent not in shown]
        if unseen:
            raise Refused(f"The agent {unseen[0]} was not in the list you saw. Open the window again.")
        _nobody_works(home, agents)
        if begun is None:
            store.begin_deletion(path, slug, project["name"], agents)
        else:
            store.plan_agents(path, slug, agents)
        store.deletion_step(path, slug, "check")

        step = "stop"
        work = _work_to_stop(home, agents)
        if work["goals"] or work["jobs"]:
            if did == "stop":
                raise Refused(error or "Hermes did not stop the goals and scheduled jobs.")
            return {"todo": {"stop": work}}
        store.deletion_step(path, slug, step)

        for step, change in (("grants", store.revoke_project_grants), ("requests", store.close_project_requests),
                             ("tasks", store.delete_project_tasks)):
            change(path, slug)
            store.deletion_step(path, slug, step)

        step = "agents"
        store.note_removed(path, slug, [agent for agent in store.find_deletion(path, slug)["plan"]["agents"]
                                        if not _is_there(home / "profiles" / agent) and not _new_name(home, agent)])
        if agents:
            if did == f"agent:{agents[0]}":
                raise Refused(error or f"Hermes still has the agent {agents[0]}.")
            _nobody_works(home, agents)
            return {"todo": {"agent": agents[0]}}
        store.deletion_step(path, slug, step)

        step = "folder"
        # Counted once, before the first file goes. A second try would only count the rest.
        store.note_files(path, slug, count_files(base)["files"])
        if base.is_dir():
            shutil.rmtree(base)  # It removes links, not what they point to.
        _forget_downloads(home, slug)
        store.deletion_step(path, slug, step)

        step = "record"
        return {"finished": store.finish_deletion(path, slug)}
    except (Refused, OSError, sqlite3.Error) as problem:
        if store.find_deletion(path, slug) is None:
            raise problem if isinstance(problem, Refused) else Refused(str(problem)) from problem
        store.fail_deletion(path, slug, step, str(problem))
        return {"failed": state(store.find_deletion(path, slug))}


def _nobody_works(home: Path, agents: list[str]) -> None:
    for agent in agents:
        if not _half_gone(home, agent) and is_working(home / "profiles" / agent):
            raise Refused(f"The agent {agent} is working right now. Stop it in its chat, or wait until it is done, and "
                          "try again. After a crash of Hermes this can take five minutes.")


def _work_to_stop(home: Path, agents: list[str]) -> dict:
    here = [(agent, home / "profiles" / agent) for agent in agents if not _half_gone(home, agent)]
    return {"goals": [{"agent": agent, "session_id": chat, "goal": "pause"} for agent, own in here for chat in _active_goals(own)],
            "jobs": [{"agent": agent, "id": job.get("id")} for agent, own in here for job in _jobs(own) if _runs(job)]}
