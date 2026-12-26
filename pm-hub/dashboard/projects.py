"""Project folders, their files, and the link that gives a new agent this plugin.

Standard library only, and no import of ``store``: both halves of the plugin load this file.
"""

import base64
import os
import re
import unicodedata
from collections.abc import Callable
from pathlib import Path

BRIEF = "brief.md"
WORK = "work"
FILE_LIMIT = 500
SIZE_LIMIT = 10 * 1024 * 1024


def root(profile_home: Path | str) -> Path:
    """The Hermes home all agents share, found from the home of whichever agent is asking."""
    home = Path(profile_home)
    return home.parent.parent if home.parent.name == "profiles" else home


def folder(home: Path, slug: str) -> Path:
    return home / "workspace" / "company" / "projects" / slug


def agent_home(home: Path, agent: str) -> Path:
    return home / "profiles" / agent


def short_name(name: str) -> str:
    """The short name the plugin makes from a project's name: a-z, 0-9 and single dashes."""
    plain = unicodedata.normalize("NFKD", name.replace("ß", "ss")).encode("ascii", "ignore").decode().lower()
    return re.sub(r"[^a-z0-9]+", "-", plain)[:40].strip("-") or "project"


def free_name(name: str, taken: Callable[[str], bool]) -> str:
    """``name``, or ``name-2``, ``name-3`` and so on when it is taken."""
    candidate, number = name, 1
    while taken(candidate):
        number += 1
        candidate = f"{name}-{number}"
    return candidate


def create_folder(home: Path, slug: str, brief: str) -> None:
    path = folder(home, slug)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.mkdir()  # Fails when it exists, so a project never takes over somebody's folder.
    (path / WORK).mkdir()
    write_brief(home, slug, brief)


def remove_new_folder(home: Path, slug: str) -> None:
    """Undo ``create_folder``. Fails when anything but the brief is in it, instead of deleting work."""
    path = folder(home, slug)
    if path.is_dir():
        work = path / WORK
        if any(entry.name not in (BRIEF, WORK) for entry in path.iterdir()) or (work.is_dir() and any(work.iterdir())):
            raise OSError(f"The folder of '{slug}' already has other files in it, so it was not removed.")
        if work.is_dir():
            work.rmdir()
        (path / BRIEF).unlink(missing_ok=True)
        path.rmdir()


def write_brief(home: Path, slug: str, brief: str) -> None:
    path = folder(home, slug) / BRIEF
    draft = path.with_name(f".{BRIEF}.new")
    draft.write_text(brief.strip() + "\n", encoding="utf-8")
    draft.replace(path)


def read_brief(home: Path, slug: str) -> str | None:
    try:
        return (folder(home, slug) / BRIEF).read_text(encoding="utf-8", errors="replace")
    except OSError:
        return None


def link_plugin(home: Path, agent: str) -> None:
    """Hermes loads an agent's tools only from its own ``plugins`` folder. A link keeps one copy to update."""
    if not (home / "plugins" / "pm-hub").is_dir():
        raise OSError("The pm-hub plugin is not installed for the default agent.")
    plugins = agent_home(home, agent) / "plugins"
    plugins.mkdir(exist_ok=True)
    (plugins / "pm-hub").symlink_to(Path("../../../plugins/pm-hub"), target_is_directory=True)


def has_soul(home: Path, agent: str, soul: str) -> bool:
    """Whether this agent was created with exactly this role text."""
    try:
        return (agent_home(home, agent) / "SOUL.md").read_text(encoding="utf-8").strip() == soul.strip()
    except OSError:
        return False


def list_files(home: Path, slug: str) -> dict:
    """The files in a project folder, by path. Links are left out: they can lead outside."""
    base, found = folder(home, slug), []
    for current, folders, names in os.walk(base):
        folders[:] = sorted(name for name in folders if not (Path(current) / name).is_symlink())
        for name in sorted(names):
            path = Path(current) / name
            if path.is_symlink() or not path.is_file():
                continue
            if len(found) == FILE_LIMIT:
                return {"files": found, "more": True}
            facts = path.stat()
            found.append({"path": path.relative_to(base).as_posix(), "size": facts.st_size,
                          "changed_at": int(facts.st_mtime * 1000)})
    return {"files": found, "more": False}


def read_file(home: Path, slug: str, name: str) -> dict:
    """One file of a project: ``text`` when it is text, always ``base64`` for the download."""
    base = folder(home, slug).resolve()
    path = (base / name).resolve()
    if not path.is_relative_to(base) or not path.is_file():
        raise FileNotFoundError("There is no such file in this project.")
    if path.stat().st_size > SIZE_LIMIT:
        raise ValueError("This file is too large to open here (more than 10 MB).")
    data = path.read_bytes()
    try:
        text = None if b"\0" in data else data.decode("utf-8")
    except UnicodeDecodeError:
        text = None
    return {"name": path.name, "size": len(data), "text": text, "base64": base64.b64encode(data).decode()}
