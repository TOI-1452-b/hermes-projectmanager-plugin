"""What a role is: its folder, its tools and its text. The two built-in roles are data in ``roles/roles.json``,
the others are rows the owner approved.

Standard library only, and no import of ``store``: both halves of the plugin load this file.
"""

import hashlib
import json
import os
from dataclasses import dataclass
from pathlib import Path

CEO = "ceo"
PROJECT_MANAGER = "project-manager"

_TEXTS = Path(__file__).parent.parent / "roles"
_PLUGIN = json.loads((Path(__file__).parent / "manifest.json").read_text(encoding="utf-8"))["version"]
BUILT_IN: dict[str, dict] = json.loads((_TEXTS / "roles.json").read_text(encoding="utf-8"))

# Hermes' own tools a role may use. Every other tool is refused, also one that a later Hermes adds.
# Each of these was read for a way to the disk; ``wall.py`` checks the arguments that are one.
HERMES_TOOLS = frozenset({
    "read_file", "search_files", "write_file", "patch", "vision_analyze", "web_search", "web_extract", "todo_list",
    "memory", "session_search", "clarify", "delegate_task", "skills_list", "skill_view",
    # The bridge to other tools. Hermes asks the wall again for each tool behind it.
    "tool_search", "tool_describe", "tool_call",
})

# Switched off in the agent's settings, on every channel, so the agent does not even see them. The wall
# refuses them too, so this list may miss one.
TOOLSETS_OFF = (
    "terminal", "code_execution", "browser", "computer_use", "cronjob", "connections", "catalog", "desktop_ui",
    "project", "kanban", "image_gen", "video", "video_gen", "tts", "x_search", "discord", "discord_admin",
)


def find(role: str, custom: list[dict]) -> dict | None:
    """The role with this key, built in or approved."""
    return BUILT_IN.get(role) or next((row for row in custom if row["role"] == role), None)


def company(home: Path) -> Path:
    return home / "workspace" / "company"


def access_in_words(role: dict) -> str:
    if role["folder"] == "company":
        return "Reads all projects, changes nothing in them"
    return "Reads and writes its own project" if role["access"] == "read-write" else "Reads its own project"


@dataclass(frozen=True)
class Reach:
    """Where a role may read and write. All paths are real ones, without links."""

    base: Path
    write: bool
    sealed: Path | None = None  # inside ``base``, but never written to

    def reads(self, path: Path) -> bool:
        return path.is_relative_to(self.base)

    def writes(self, path: Path) -> bool:
        return self.write and self.reads(path) and not (self.sealed and path.is_relative_to(self.sealed))


def reach(key: str, role: dict, home: Path, project: str | None) -> Reach | None:
    """None when the role needs a project and the agent has none."""
    if role["folder"] == "company":
        base = Path(os.path.realpath(company(home)))
        return Reach(base, write=key == CEO, sealed=base / "projects")
    if project is None:
        return None
    # The project's own folder must not be a link: that would move the wall.
    projects = Path(os.path.realpath(company(home) / "projects"))
    return Reach(projects / project, write=role["access"] == "read-write")


def text(key: str, role: dict, folder: Path, project: str = "") -> str:
    """The role text an agent of this role is created with."""
    source = role["text"] if "text" in role else (_TEXTS / f"{key}.md").read_text(encoding="utf-8")
    rules = "\n".join(f"- {rule}" for rule in role["rules"])
    if "text" in role:
        source = f"{source.strip()}\n\nYour folder is {{folder}}\n\nYour rules:\n{{rules}}\n"
    for name, value in (("rules", rules), ("folder", str(folder)), ("project", project)):
        source = source.replace(f"{{{name}}}", value)
    return source


def version(soul: str) -> str:
    """Changes with the text and the tools of a role, and with every version of the plugin, whose code each agent
    has to load again. So agents that have something old are found."""
    return hashlib.sha256(json.dumps([_PLUGIN, soul, TOOLSETS_OFF]).encode()).hexdigest()[:16]
