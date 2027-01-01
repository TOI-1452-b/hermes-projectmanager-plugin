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
EXTENDED = "extended"
# The access modes of employees. The mode is the role of the agent.
MODES = ("reader", "worker", EXTENDED)
# An employee whose work ended. It is no role with rules: it may do nothing.
RELEASED = "released"

# The one thing more an Extended employee can get, each for one named target.
EXTRAS = {
    "send_messages": "Send emails or messages to people outside the company, with the connected service {}",
    "read_vault_entry": "Read this one entry of the vault: {}",
    "read_project": "Read the folder of the project {}",
}

_TEXTS = Path(__file__).parent.parent / "roles"
PLUGIN = json.loads((Path(__file__).parent / "manifest.json").read_text(encoding="utf-8"))["version"]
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


def extra_in_words(extra: str | None, target: str | None) -> str:
    return EXTRAS[extra].format(target) if extra else ""


def toolsets_off(role: dict) -> tuple[str, ...]:
    return (*TOOLSETS_OFF, *role.get("toolsets_off", ()))


def access_in_words(role: dict) -> str:
    if "in_words" in role:
        return role["in_words"]
    if role["folder"] == "company":
        return "Reads all projects, changes nothing in them"
    return "Reads and writes its own project" if role["access"] == "read-write" else "Reads its own project"


@dataclass(frozen=True)
class Reach:
    """Where an agent may read and write. All paths are real ones, without links."""

    base: Path  # the agent's own folder
    write: bool
    home: Path
    sealed: Path | None = None  # inside ``base``, but never written to
    grants: tuple[tuple[Path, bool], ...] = ()  # other folders the owner opened, and whether to write there

    def area(self, path: Path, write: bool = False) -> Path | None:
        """The open folder this path is in, or None when the agent may not read it (or write to it)."""
        if path.is_relative_to(self.base) and (
                not write or (self.write and not (self.sealed and path.is_relative_to(self.sealed)))):
            return self.base
        return next((folder for folder, writable in self.grants if (writable or not write)
                     and path.is_relative_to(folder) and not off_limits(path, self.home)), None)


def off_limits(path: Path, home: Path) -> bool:
    """Whether no grant may ever cover this real path: Hermes' home except the company folder, a folder that has
    Hermes' home in it, and what the system shows about running programs. It compares the folders themselves,
    so a second name for one (another mount, other capitals) does not help."""
    if path.is_relative_to(os.path.realpath(company(home))):
        return False

    def same(one: Path, other: Path) -> bool:
        try:
            return one.samefile(other)
        except OSError:
            return False

    hermes = Path(os.path.realpath(home))
    return (path.parts[1:2] in (("proc",), ("sys",), ("dev",)) or any(same(up, hermes) for up in (path, *path.parents))
            or any(same(up, path) for up in hermes.parents))


def reach(key: str, role: dict, home: Path, project: str | None, grants: list[dict] = ()) -> Reach | None:
    """None when the role needs a project and the agent has none. ``grants`` are rows of the store."""
    if role["folder"] == "company":
        base = Path(os.path.realpath(company(home)))
        return Reach(base, write=key == CEO, home=home, sealed=base / "projects")
    if project is None:
        return None
    # The project's own folder must not be a link: that would move the wall.
    projects = Path(os.path.realpath(company(home) / "projects"))
    return Reach(projects / project, write=role["access"] == "read-write", home=home,
                 grants=tuple((Path(grant["folder"]), grant["mode"] == "read-write") for grant in grants))


def text(key: str, role: dict, folder: Path, project: str = "", name: str = "", job: str = "", extra: str = "") -> str:
    """The role text an agent of this role is created with. ``name``, ``job`` and ``extra``: of an employee."""
    source = role["text"] if "text" in role else (_TEXTS / f"{'employee' if key in MODES else key}.md").read_text(encoding="utf-8")
    rules = "\n".join(f"- {rule}" for rule in role["rules"])
    if "text" in role:
        source = f"{source.strip()}\n\nYour folder is {{folder}}\n\nYour rules:\n{{rules}}\n"
    for name, value in (("rules", rules), ("folder", str(folder)), ("project", project), ("mode", role["name"]),
                        ("extra", f"\nThe one extra the owner approved for you: {extra}." if extra else ""), ("name", name),
                        # Last: these are words of the CEO, and nothing in them is replaced.
                        ("job", job)):
        source = source.replace(f"{{{name}}}", value)
    return source


def version(soul: str, off: tuple[str, ...] = TOOLSETS_OFF) -> str:
    """Changes with the text and the tools of a role, and with every version of the plugin, whose code each agent
    has to load again. So agents that have something old are found."""
    return hashlib.sha256(json.dumps([PLUGIN, soul, off]).encode()).hexdigest()[:16]
