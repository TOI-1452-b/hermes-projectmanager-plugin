"""The wall around an agent with a role: which tools it may use, and which files it reaches.

It runs before every tool call, on every channel and in subagents. An agent without a role in Pm-ai-hub is
never touched. When this code fails, Hermes refuses the call.
"""

import json
import os
import time
from collections.abc import Mapping
from pathlib import Path

from hermes_sdk import HookContext, Plugin, tool
from hermes_sdk.hooks import ModifyArgs, RequestApproval, ToolBlock, ToolProposed

from .dashboard import projects, roles, store

_WRITES = {"write_file", "patch"}
# The tools with one path, and every argument we know. An argument we do not know is refused, because it could
# lead somewhere else: ``device``, for example, runs the tool on another computer.
_FILE_TOOLS = {
    "read_file": {"path", "offset", "limit"},
    "write_file": {"path", "content"},
    "patch": {"path", "old_string", "new_string", "replace_all", "mode"},
    "search_files": {"path", "pattern", "target", "file_glob", "limit", "offset", "order", "output_mode", "context"},
}
# Where Hermes puts what somebody attaches to a chat with this agent: files, and pictures.
_UPLOADS = ("attachments", "images")
_ONLINE = ("http://", "https://", "data:")
_LEAVES_THE_COMPANY = ("mcp__", "connectors__")
# What an access mode may not use of the tools that roles may use. Nobody is there to answer ``clarify``.
_NOT_FOR = {"reader": {"clarify", "web_search", "web_extract", "write_file", "patch"}, "worker": {"clarify"},
            roles.EXTENDED: {"clarify"}}


class Stop(Exception):
    """The call must not run. The agent reads the message."""


def register(plugin: Plugin, own_tools: frozenset[str]) -> None:
    def decide(ctx: HookContext, event: ToolProposed) -> ToolBlock | RequestApproval | None:
        member = _member(ctx)
        if member is None:
            return None
        try:
            return _check(ctx, member, event.tool_name, event.args, own_tools)
        except Stop as stop:
            _log(ctx, member, event, str(stop))
            return ToolBlock(str(stop))

    plugin.on(tool.edit_args)(full_path)
    plugin.on(tool.before_call)(decide)


def _member(ctx: HookContext) -> dict | None:
    path = store.database(ctx.services.profile_home)
    return store.find_agent(path, ctx.services.profile) if path.exists() else None


def _reach(ctx: HookContext, member: dict) -> roles.Reach:
    path = store.database(ctx.services.profile_home)
    role = roles.find(member["role"], store.list_roles(path))
    grants = store.list_grants(path, member["agent"])
    if member["role"] == roles.EXTENDED:
        hired = store.find_employee(path, member["agent"]) or {}
        if hired.get("extra") == "read_project":
            others = Path(os.path.realpath(roles.company(projects.root(ctx.services.profile_home)) / "projects"))
            grants.append({"folder": str(others / hired["target"]), "mode": "read"})
    # Read on every call, so a grant or a revoke counts from the next one.
    reach = role and roles.reach(member["role"], role, projects.root(ctx.services.profile_home), member["project"],
                                 grants)
    if not reach:
        raise Stop("Your role in Pm-ai-hub is not set up completely, so you cannot use tools. Tell the user.")
    return reach


def full_path(ctx: HookContext, event: ToolProposed) -> ModifyArgs | None:
    """Turn the path into the one real path it means, seen from the agent's folder. The check then judges
    exactly the path the tool opens, and a link or ``..`` in it has no effect any more."""
    name = "image_url" if event.tool_name == "vision_analyze" else "path"
    if event.tool_name not in _FILE_TOOLS and name != "image_url":
        return None
    given = event.args.get(name)
    if given in (None, "") and event.tool_name == "search_files":
        given = "."
    if not isinstance(given, str) or not given or given.startswith("~") or "\0" in given:
        return None  # The check refuses these.
    if name == "image_url" and ("://" in given or given.startswith("data:")):
        return None
    member = _member(ctx)
    if member is None:
        return None
    try:
        return ModifyArgs({name: os.path.realpath(_reach(ctx, member).base / given)})
    except Stop:
        return None


def _check(ctx: HookContext, member: dict, name: str, args: Mapping, own_tools: frozenset[str]) -> RequestApproval | None:
    if member["role"] == roles.RELEASED:
        raise Stop("Your work on this project has ended, so you cannot use tools any more. End your turn.")
    if name in own_tools:
        return None  # These have a check of their own, in ``registry.py``.
    employee = member["role"] in roles.MODES
    if name.startswith(_LEAVES_THE_COMPANY):
        if employee:
            _check_service(ctx, member, name)
        # A key of its own per call: "always" must not cover the next one.
        return RequestApproval(f"{ctx.services.profile} wants to use a connected service. This can leave the company.",
                               rule_key=f"pm-hub:{name}:{time.time_ns()}")
    if name not in roles.HERMES_TOOLS:
        raise Stop(f"Your role in Pm-ai-hub may not use {name}. Do not look for a way around it. Work with your "
                   f"other tools, or {_whom_to_tell(member)} what you cannot do.")
    if employee and name in _NOT_FOR[member["role"]]:
        raise Stop(f"Your access mode does not include {name}. Do not look for a way around it. If you need it, "
                   f"{_whom_to_tell(member)}.")
    if name in _FILE_TOOLS:
        _check_file(ctx, member, name, args)
    elif name == "vision_analyze":
        _check_image(ctx, member, args.get("image_url"))
    elif name == "delegate_task":
        _check_images_of_subagents(ctx, member, args)
    elif name == "session_search":
        _check_chats(ctx, args)
    return None


def _whom_to_tell(member: dict) -> str:
    if member["role"] in roles.MODES:
        return "ask your Project Manager with update_task and question set to true"
    return "tell the owner with ask_owner"


def _check_service(ctx: HookContext, member: dict, name: str) -> None:
    """Only the one service the owner approved. Each call still needs a yes, because a service can do more than send."""
    hired = store.find_employee(store.database(ctx.services.profile_home), member["agent"]) or {}
    service = name.split("__")[1].casefold() if name.count("__") >= 2 else ""
    if member["role"] != roles.EXTENDED or hired.get("extra") != "send_messages" or service != hired["target"].casefold():
        raise Stop(f"You may not use {name}. Nothing leaves the company without the owner. If the task needs it, "
                   f"{_whom_to_tell(member)}.")


def _check_file(ctx: HookContext, member: dict, name: str, args: Mapping) -> None:
    unknown = sorted(key for key in set(args) - _FILE_TOOLS[name] if args[key])
    if unknown:
        hint = " Use path, old_string and new_string." if name == "patch" else ""
        raise Stop(f"You cannot use {name} with {', '.join(unknown)}.{hint}")
    path = _inside(ctx, member, args.get("path"))
    if name == "search_files" and not path.exists():
        # Hermes would split a path that does not exist at spaces and commas, and search every part.
        raise Stop(f"{path} does not exist.")
    if name in _WRITES:
        _check_write(ctx, member, path)


def _inside(ctx: HookContext, member: dict, given: object) -> Path:
    """The path, when the agent may read it."""
    reach = _reach(ctx, member)
    # After ``full_path`` a good path is always real and absolute. Anything else never went through it.
    if not isinstance(given, str) or "\0" in given or not os.path.isabs(given) or os.path.realpath(given) != given:
        raise Stop(f"Give a path inside your folder, {reach.base}.")
    path = Path(given)
    if _is_upload(ctx, path):
        return path
    if not reach.area(path) and member["role"] in roles.MODES:
        raise Stop(f"{given} is outside your folder, {reach.base}. Do not look for a way around it. If you need it, "
                   f"{_whom_to_tell(member)}.")
    if not reach.area(path):
        ask = "request_access" if member["role"] == roles.PROJECT_MANAGER else "ask_owner"
        raise Stop(f"{given} is outside your folder, {reach.base}, and the owner has not opened it for you. Do not look "
                   f"for a way around it. If you need it, ask the owner with {ask}.")
    return path


def _is_upload(ctx: HookContext, path: Path) -> bool:
    """Whether somebody attached this file to a chat with this agent. It may be read, and never changed."""
    home = Path(os.path.realpath(ctx.services.profile_home))
    # Only what is inside: when the folder itself is a link, the real path is elsewhere and does not match.
    return any(home / name in path.parents for name in _UPLOADS)


def _check_write(ctx: HookContext, member: dict, path: Path) -> None:
    reach = _reach(ctx, member)
    area = reach.area(path, write=True)
    if area is None and _is_upload(ctx, path):
        raise Stop("You may only read what was attached to your chat. Write into your own folder instead.")
    if area is None and member["role"] in roles.MODES:
        raise Stop("Your access mode only lets you read here. Do not look for a way around it. Put your result into the "
                   "note of the task.")
    if area is None and reach.write and not reach.sealed:
        raise Stop("You may only read this folder. If you have to change something in it, ask the owner with "
                   "request_access and the mode read-write.")
    if area is None:
        raise Stop("Your role can read project folders, but not change anything in them. The Project Manager of the "
                   "project does that.")
    inside = path.relative_to(area).parts
    if any(part.startswith(".") or part.lower() == "node_modules" for part in inside):
        # Hermes, git and other programs run or load what such files say.
        raise Stop("You cannot write hidden files or folders (a name that starts with a dot), or node_modules.")
    # A granted folder can belong to another project. An archived one is only read, whoever asks.
    folders = Path(os.path.realpath(roles.company(reach.home))) / "projects"
    touched = {member["project"], *(path.relative_to(folders).parts[:1] if path.is_relative_to(folders) else ())}
    for project in store.list_projects(store.database(ctx.services.profile_home)):
        if project["project"] in touched and project["archived_at"] is not None:
            raise Stop(f"The project {project['name']} is archived, so it can only be read. The owner can reopen it.")


def _check_image(ctx: HookContext, member: dict, source: object) -> None:
    if not (isinstance(source, str) and source.startswith(_ONLINE)):
        _inside(ctx, member, source)
    elif "web_extract" in _NOT_FOR.get(member["role"], ()) and not source.startswith("data:"):
        raise Stop("Your access mode does not include the web, so you can only look at images in your folder.")


def _check_images_of_subagents(ctx: HookContext, member: dict, args: Mapping) -> None:
    tasks = args.get("tasks") or []
    if not isinstance(tasks, (list, tuple)) or not all(isinstance(task, Mapping) for task in tasks):
        raise Stop("Give tasks as a list.")
    for holder in (args, *tasks):
        images = holder.get("images") or []
        for image in images if isinstance(images, (list, tuple)) else [images]:
            _check_image(ctx, member, image)


def _check_chats(ctx: HookContext, args: Mapping) -> None:
    """Hermes lets an agent read the chats of any other agent. A role reads only its own."""
    other, _, rest = str(args.get("session_id") or "").partition("/")
    asked = {str(args.get("profile") or "").strip(), other.strip() if rest else ""} - {"", ctx.services.profile}
    if asked:
        raise Stop("You can only search your own chats, not those of another agent.")


def _log(ctx: HookContext, member: dict, event: ToolProposed, reason: str) -> None:
    path = store.database(ctx.services.profile_home)
    call = store.start_call(path, member["agent"], member["role"], member["project"], event.session_id or "",
                            event.tool_name, json.dumps(dict(event.args), default=str)[:2000])
    store.finish_call(path, call, "refused", reason)
