"""The tool layer: every Pm-ai-hub tool, who may use it, and the check that runs on every call.

To add a tool, write its function and add one line to ``TOOLS``. Then run
``hermes plugins manifest pm-hub`` so ``plugin.yaml`` lists it.

A handler gets a ``Caller``, never the raw call. Who is calling comes from Hermes and the hub's own
database, so nothing the model writes can change it.
"""

import json
import logging
import os
from collections.abc import Callable
from dataclasses import dataclass
from inspect import Parameter, Signature, signature
from pathlib import Path
from typing import Literal

from hermes_sdk import Plugin, ToolCall, ToolError

from .dashboard import projects, roles, store, vault
from .dashboard.roles import CEO, PROJECT_MANAGER

logger = logging.getLogger(__name__)

SUBJECT_LIMIT = 160
NAME_LIMIT = 60
REPORT_LIMIT = 500
ROLE_TEXT_LIMIT = 4000
NO_VAULT = ("No vault is connected, so there can be no new project yet. Ask the owner whether they use 1Password or "
            "Bitwarden, then call start_vault_setup.")
ACCESS_IN_WORDS = {"read": "Read", "read-write": "Read and write"}


class Refused(Exception):
    """The call is not allowed or cannot work. The agent reads the message."""


@dataclass(frozen=True)
class Caller:
    """The agent behind a call. ``role`` is None for an agent that is not part of Pm-ai-hub."""

    agent: str
    role: str | None
    project: str | None
    session_id: str
    database: Path
    emit: Callable[[str, dict], object]
    subagent: bool = False
    home: Path = Path()  # the Hermes home all agents share

    @property
    def scope(self) -> str | None:
        """The one project this agent may see, or None for the CEO, who sees all of them."""
        if self.role == CEO:
            return None
        if self.project is None:
            raise Refused("You are not assigned to a project.")
        return self.project

    def announce(self, event: str, payload: dict) -> None:
        """Tell open pages about a change. Without the event they find it on their next poll."""
        try:
            self.emit(event, payload)
        except RuntimeError:
            logger.debug("pm-hub: no event service here", exc_info=True)


# --- the tools ---------------------------------------------------------------------------------


def pm_ping(caller: Caller) -> dict:
    """Leave a ping on the Pm-ai-hub page. Use it when the user asks you to ping the hub or to
    check that Pm-ai-hub works. It records which agent called, in which session, and when."""
    row = store.add_ping(caller.database, caller.agent, caller.session_id)
    caller.announce("ping.added", {"id": row["id"]})
    return {"ok": True, "ping": row}


def list_projects(caller: Caller) -> dict:
    """List the Pm-ai-hub projects you may see, each with its Project Manager. The CEO sees every
    project, a Project Manager only its own. These are not Hermes' own coding projects."""
    found = {"projects": [_for_agent(row) for row in store.list_projects(caller.database, only=caller.scope)]}
    if caller.role == CEO and not store.vault(caller.database)["connected"]:
        found["vault"] = NO_VAULT
    return found


def start_vault_setup(caller: Caller, provider: Literal["onepassword", "bitwarden"]) -> dict:
    """Open the window in the Webapp that guides the owner to connect a vault, 1Password or Bitwarden. Projects stay
    locked until one is connected. Ask the owner first which of the two they use. You never need the token: the owner
    types it into Hermes' own command, not into the chat."""
    if caller.session_id and not caller.subagent:
        store.await_vault(caller.database, caller.agent, caller.session_id)
    caller.announce("vault.setup", {"provider": provider})
    return {"ok": True, "next": f"The window for {vault.NAMES[provider]} opens in the Webapp. If the owner does not see "
                                "it: Company Projects, button Connect a vault. Tell the owner to follow the steps there "
                                "and to press Check again, then end your turn. You get a message when the check passed."}


def get_project(caller: Caller, project: str | None = None) -> dict:
    """Read one Pm-ai-hub project: its goal, brief, folder, status and latest report. `project` is the short
    name from list_projects. A Project Manager can leave it out to read its own project."""
    wanted = project or caller.scope
    if wanted is None:
        raise Refused("Say which project. Call list_projects to see the short names.")
    found = _find_project(caller, wanted)
    return {"project": {**_for_agent(found), "folder": str(projects.folder(caller.home, wanted)),
                        "brief": projects.read_brief(caller.home, wanted)}}


def _find_project(caller: Caller, wanted: str) -> dict:
    found = store.list_projects(caller.database, only=wanted)
    if not found:
        raise Refused(f"There is no project '{wanted}'. Call list_projects to see the short names.")
    return found[0]


def _for_agent(row: dict) -> dict:
    shown = {name: row[name] for name in ("project", "name", "goal", "status", "report", "project_manager")}
    return {**shown, "archived": row["archived_at"] is not None, "requests_waiting_for_owner": row["needs_you"]}


def propose_project(caller: Caller, name: str, goal: str, brief: str) -> dict:
    """Propose a new project to the owner. It creates nothing: the proposal goes to the CEO Inbox, and only the
    owner's approval creates the project with its folder, its brief and a Project Manager. Calling it again with
    the same name replaces a proposal that is still waiting.

    name: a short name for the project, at most 60 characters.
    goal: what the owner wants to achieve, in one sentence.
    brief: the full brief in Markdown with Goal, Result, Done when, Limits and Open points. The Project Manager
    works from this text alone."""
    if not store.vault(caller.database)["connected"]:
        raise Refused(NO_VAULT)
    name, goal, brief = " ".join(name.split()), " ".join(goal.split()), brief.strip()
    if not name or not goal or not brief:
        raise Refused("Give a name, a goal and a brief.")
    if len(name) > NAME_LIMIT:
        raise Refused(f"The name can have at most {NAME_LIMIT} characters.")
    if any(row["name"].casefold() == name.casefold() for row in store.list_projects(caller.database)):
        raise Refused(f"There is already a project named '{name}'. Call list_projects, or choose another name.")
    return _send_to_owner(caller, "approval", "normal", f'Set up the project "{name}"?', f"Goal: {goal}\n\n{brief}",
                          "project", {"name": name, "goal": goal, "brief": brief})


def update_brief(caller: Caller, project: str, brief: str) -> dict:
    """Replace the brief of a project. Only when the owner asked for the change. `project` is the short name from
    list_projects. `brief` is the whole new text in Markdown, not only the changed part."""
    _find_project(caller, project)
    if not brief.strip():
        raise Refused("Give the whole new brief.")
    projects.write_brief(caller.home, project, brief)
    caller.announce("projects.changed", {"project": project})
    return {"ok": True, "next": "The Project Manager gets no message about this. Tell the owner to mention the change "
                                "in the project's chat."}


def submit_plan(caller: Caller, plan: str) -> dict:
    """Send the plan for your project to the owner and wait for the approval. Call it before you start any work,
    and again when scope, cost or deadline have to change. A new plan replaces one that is still waiting.

    plan: the steps in order, the files you will create, what you need, and the risks. Markdown, one page at most."""
    if not plan.strip():
        raise Refused("Give the plan.")
    name = _find_project(caller, caller.scope)["name"]
    return _send_to_owner(caller, "approval", "normal", f"Plan for {name}", plan.strip(), "plan")


def report_status(caller: Caller, summary: str) -> dict:
    """Report where your project stands. The owner and the CEO see it in the projects list. It replaces your last
    report and asks nothing.

    summary: one or two sentences: what is done, what comes next, what blocks you."""
    summary = " ".join(summary.split())
    if not summary or len(summary) > REPORT_LIMIT:
        raise Refused(f"Give a summary of at most {REPORT_LIMIT} characters.")
    store.report_project(caller.database, caller.scope, summary)
    caller.announce("projects.changed", {"project": caller.scope})
    return {"ok": True}


def submit_result(caller: Caller, summary: str) -> dict:
    """Hand in the finished work of your project. The project is finished only when the owner approves it.

    summary: what you made, the files with their names, how it meets each "Done when" point, and what is open."""
    if not summary.strip():
        raise Refused("Give a summary of the result.")
    found = _find_project(caller, caller.scope)
    if found["status"] != "working":
        raise Refused("The project is already finished." if found["status"] == "finished" else
                      "The owner has not approved a plan yet. Send your plan with submit_plan first.")
    return _send_to_owner(caller, "approval", "normal", f"Result of {found['name']}", summary.strip(), "result")


def list_roles(caller: Caller) -> dict:
    """List the Pm-ai-hub roles, what each one may read, write and call, and the agents that have it."""
    agents, custom = store.list_agents(caller.database), store.list_roles(caller.database)
    return {"roles": [
        {
            "role": key,
            "name": role["name"],
            "description": role["description"],
            "built_in": key in roles.BUILT_IN,
            "access": roles.access_in_words(role),
            "rules": role["rules"],
            "tools": [{"name": t.name, "needs_owner": t.needs_owner} for t in TOOLS if t.allows(key, role)],
            "agents": [{"agent": a["agent"], "project": a["project"]} for a in agents if a["role"] == key],
        }
        for key, role in [*roles.BUILT_IN.items(), *((row["role"], row) for row in custom)]
    ], "tools_for_new_roles": [t.name for t in TOOLS if t.grantable]}


def propose_role(caller: Caller, name: str, description: str, folder: Literal["project", "company"],
                 access: Literal["read", "read-write"], tools: list[str], access_method: str, rules: list[str],
                 text: str) -> dict:
    """Propose a new role to the owner. It exists only after the owner approves it in the CEO Inbox, and it can never
    have more access than you. Calling it again with the same name replaces a proposal that is still waiting.

    name: a short name, for example "Reviewer".
    description: one line that says what the role is for.
    folder: "project" for the one project the agent works in, "company" for all projects.
    access: "read", or "read-write", which works only with folder "project".
    tools: the Pm-ai-hub tools it may call. list_roles shows which ones you can give.
    access_method: how an agent of this role gets access to something more, in one sentence.
    rules: what it must ask the owner before doing, and what it decides alone. One sentence each.
    text: the role text the agent is created with."""
    key = projects.short_name(name)
    if roles.find(key, store.list_roles(caller.database)):
        raise Refused(f"There is already a role '{key}'. Use update_role, or choose another name.")
    return _propose_role(caller, key, "Add", name, description, folder, access, tools, access_method, rules, text)


def update_role(caller: Caller, role: str, description: str, folder: Literal["project", "company"],
                access: Literal["read", "read-write"], tools: list[str], access_method: str, rules: list[str],
                text: str) -> dict:
    """Propose a change to a role that was added with propose_role. Send every field, not only the changed ones. It
    changes only after the owner approves it. The CEO and the Project Manager roles are built in and cannot be
    changed.

    role: the short name from list_roles. The other fields are the same as in propose_role."""
    if role in roles.BUILT_IN:
        raise Refused(f"The role '{role}' is built in and cannot be changed.")
    found = roles.find(role, store.list_roles(caller.database))
    if not found:
        raise Refused(f"There is no role '{role}'. Call list_roles to see the short names.")
    return _propose_role(caller, role, "Change", found["name"], description, folder, access, tools, access_method,
                         rules, text)


def _propose_role(caller: Caller, key: str, verb: str, name: str, description: str, folder: str, access: str,
                  tools: list[str], access_method: str, rules: list[str], text: str) -> dict:
    line = {field: " ".join(value.split()) for field, value in
            (("name", name), ("description", description), ("access_method", access_method))}
    rules, text = [" ".join(rule.split()) for rule in rules if rule.strip()], text.strip()
    if not all(line.values()) or not rules or not text:
        raise Refused("Give a name, a description, an access method, at least one rule and the role text.")
    if len(line["name"]) > NAME_LIMIT or len(text) > ROLE_TEXT_LIMIT:
        raise Refused(f"The name can have at most {NAME_LIMIT} characters and the text at most {ROLE_TEXT_LIMIT}.")
    if folder == "company" and access != "read":
        raise Refused("No role can have more access than you, and you cannot change project files. Use access 'read', or "
                      "folder 'project'.")
    grantable = [entry.name for entry in TOOLS if entry.grantable]
    if missing := sorted(set(tools) - set(grantable)):
        raise Refused(f"You cannot give a role {', '.join(missing)}. You can give: {', '.join(grantable)}.")
    data = {**line, "folder": folder, "access": access, "tools": sorted({*tools, "ask_owner"}), "rules": rules,
            "text": text}
    body = "\n\n".join((
        line["description"], f"Access: {roles.access_in_words(data)}. No shell and no code.",
        f"More access: {line['access_method']}", f"Tools: {', '.join(data['tools'])}",
        "Rules:\n" + "\n".join(f"- {rule}" for rule in rules), f"Role text:\n{text}"))
    return _send_to_owner(caller, "approval", "normal", f'{verb} the role "{line["name"]}"?', body, "role",
                          {"role": key, "data": data})


def ask_owner(caller: Caller, kind: Literal["approval", "information"], subject: str, body: str,
              priority: Literal["urgent", "high", "normal"] = "normal") -> dict:
    """Ask the owner of the company and wait for the answer. Call this before you do anything you may not
    decide alone, and when you need something only the owner knows. It puts one line in the owner's CEO
    Inbox. The answer comes later, as a message in this chat.

    kind: "approval" when the owner has to say yes or no, "information" when you need an answer in words.
    subject: one sentence that says what you need. The owner sees only this line in the list.
    body: what you want to do or know, why, and what happens after a yes or a no.
    priority: "urgent" only when work stands still or damage is near, "high" when it blocks you soon."""
    if len(" ".join(subject.split())) > SUBJECT_LIMIT:
        raise Refused(f"The subject is one line of at most {SUBJECT_LIMIT} characters. Move the details to the body.")
    return _send_to_owner(caller, kind, priority, subject, body)


def request_access(caller: Caller, path: str, mode: Literal["read", "read-write"], reason: str) -> dict:
    """Ask the owner to open one more folder for you, for example the folder of another project. It opens only after
    the owner approves it in the CEO Inbox, and the owner can end it at any time. Hermes' own files are never opened.

    path: the full path of one folder that exists, not of a file. It opens with everything inside it, so ask for the
    smallest folder that is enough.
    mode: "read", or "read-write" only when you have to change something there.
    reason: what you need from it and why, in one or two sentences."""
    role = roles.find(caller.role, store.list_roles(caller.database))
    reach = roles.reach(caller.role, role, caller.home, caller.project, store.list_grants(caller.database, caller.agent))
    # The owner must see the exact path, so one that looks different on the page than it is cannot be asked for.
    if not path.isprintable() or path != " ".join(path.split()):
        raise Refused("Give the path without line breaks, special characters or double spaces.")
    reason = " ".join(reason.split())
    if not path or not reason:
        raise Refused("Give a path and a reason.")
    folder = Path(os.path.realpath(reach.base / path))
    if not str(folder).isprintable() or not folder.is_dir() or roles.off_limits(folder, caller.home):
        raise Refused(f"You cannot ask for {path}. Give the full path of a folder that exists, not of a file. Hermes' own "
                      "files, and folders that contain them, are never opened.")
    if reach.area(folder, write=mode == "read-write"):
        raise Refused(f"{folder} is already open to you.")
    words = ACCESS_IN_WORDS[mode]
    return _send_to_owner(caller, "approval", "normal", f'{words} the folder "{folder.name}"? {folder}',
                          f"Folder: {folder}, with everything in it\nAccess: {words}\nFor: {caller.agent}\n\n"
                          f"The agent's reason: {reason}", "access", {"folder": str(folder), "mode": mode})


def _send_to_owner(caller: Caller, kind: str, priority: str, subject: str, body: str, purpose: str | None = None,
                   proposal: dict | None = None) -> dict:
    if caller.subagent:
        raise Refused("A subagent cannot ask the owner, because the answer would not reach it. "
                      "End your work and tell the agent that started you what has to be asked.")
    if not caller.session_id:
        raise Refused("This only works inside a chat, because the owner's answer comes back into it.")
    subject, body = " ".join(subject.split()), body.strip()
    if not subject or not body:
        raise Refused("Give a subject and a body.")
    try:
        row, added = store.add_request(caller.database, caller.agent, caller.role, caller.project, caller.session_id,
                                       kind, priority, subject, body, purpose, proposal)
    except LookupError as refusal:
        raise Refused(str(refusal)) from refusal
    if added:
        caller.announce("requests.changed", {"id": row["id"]})
    return {"request": row["id"], "status": "waiting for the owner", "next":
            "You have no answer yet. Do not do what you asked about, and do not ask again. Finish what does not "
            "depend on the answer, then tell the user it is waiting in the CEO Inbox and end your turn."}


# --- the registry ------------------------------------------------------------------------------


@dataclass(frozen=True)
class Entry:
    """One tool. Its name, description and inputs come from the handler."""

    handler: Callable[..., dict]
    summary: str
    roles: frozenset[str] | None  # None: any agent that has the plugin, with or without a role
    needs_owner: bool = False
    changes: bool = False  # refused for an archived project
    grantable: bool = False  # the CEO can propose a role that has it

    @property
    def name(self) -> str:
        return self.handler.__name__

    def allows(self, key: str | None, role: dict | None = None) -> bool:
        """``role`` is needed for one that is not built in: it carries its own list of tools."""
        return self.roles is None or key in self.roles or (
            self.grantable and key not in roles.BUILT_IN and self.name in (role or {}).get("tools", ()))


TOOLS = (
    Entry(pm_ping, "Leave a ping on the Pm-ai-hub page", roles=None),
    Entry(list_projects, "List the Pm-ai-hub projects you may see", roles=frozenset({CEO, PROJECT_MANAGER}),
          grantable=True),
    Entry(get_project, "Read one Pm-ai-hub project", roles=frozenset({CEO, PROJECT_MANAGER}), grantable=True),
    Entry(propose_project, "Propose a new project to the owner", roles=frozenset({CEO}), needs_owner=True, changes=True),
    Entry(start_vault_setup, "Open the window that guides the owner to connect a vault", roles=frozenset({CEO})),
    Entry(update_brief, "Replace the brief of a project", roles=frozenset({CEO}), changes=True),
    Entry(submit_plan, "Send the plan for your project to the owner", roles=frozenset({PROJECT_MANAGER}),
          needs_owner=True, changes=True),
    Entry(report_status, "Report where your project stands", roles=frozenset({PROJECT_MANAGER}), changes=True),
    Entry(submit_result, "Hand in the finished work of your project", roles=frozenset({PROJECT_MANAGER}),
          needs_owner=True, changes=True),
    Entry(ask_owner, "Ask the owner for an approval or an answer, before doing what you may not decide alone",
          roles=frozenset({CEO, PROJECT_MANAGER}), changes=True, grantable=True),
    Entry(request_access, "Ask the owner to open one more folder for you", roles=frozenset({PROJECT_MANAGER}),
          needs_owner=True, changes=True),
    Entry(list_roles, "List the Pm-ai-hub roles and what each may do", roles=frozenset({CEO})),
    Entry(propose_role, "Propose a new role to the owner", roles=frozenset({CEO}), needs_owner=True),
    Entry(update_role, "Propose a change to a role", roles=frozenset({CEO}), needs_owner=True),
)


# --- the check ---------------------------------------------------------------------------------


def register(plugin: Plugin, entries: tuple[Entry, ...] = TOOLS) -> None:
    for entry in entries:
        plugin.tool(toolset="pm_hub", summary=entry.summary)(_guarded(entry))


def _guarded(entry: Entry) -> Callable[..., object]:
    """The function Hermes calls: find the caller, log, check, then run the handler."""

    def tool(ctx: ToolCall, **arguments: object) -> object:
        services = ctx.services
        database = store.database(services.profile_home)
        member = store.find_agent(database, services.profile) or {"role": None, "project": None}
        caller = Caller(services.profile, member["role"], member["project"], ctx.session_id, database,
                        lambda event, payload: services.events.emit(event, payload),
                        subagent=ctx.session.in_delegated_child(), home=projects.root(services.profile_home))
        # Logged before anything runs: a call that cannot be logged does not happen.
        call = store.start_call(database, caller.agent, caller.role, caller.project, caller.session_id,
                                entry.name, json.dumps(arguments, default=str))
        try:
            _check(entry, caller, arguments)
            result = entry.handler(caller, **arguments)
        except Refused as refusal:
            store.finish_call(database, call, "refused", str(refusal))
            return ToolError(str(refusal))
        except Exception as error:
            store.finish_call(database, call, "failed", f"{type(error).__name__}: {error}")
            raise
        store.finish_call(database, call, "ok", json.dumps(result, default=str))
        return result

    inputs = list(signature(entry.handler).parameters.values())[1:]
    context = Parameter("ctx", Parameter.POSITIONAL_OR_KEYWORD, annotation=ToolCall)
    tool.__signature__ = Signature([context, *inputs])
    tool.__name__ = tool.__qualname__ = entry.name
    tool.__doc__ = entry.handler.__doc__
    return tool


def _check(entry: Entry, caller: Caller, arguments: dict) -> None:
    custom = store.list_roles(caller.database)
    mine = roles.find(caller.role, custom) if caller.role else None
    if not entry.allows(caller.role, mine):
        if caller.role is None:
            raise Refused(f"{entry.name} is only for agents with a role in Pm-ai-hub, and you have none. "
                          "Do not try again. Tell the user that the owner has to give you a role first.")
        allowed = " or ".join(role["name"] for key, role in roles.BUILT_IN.items() if entry.allows(key))
        raise Refused(f"{entry.name} is only for the {allowed}. You are the {mine['name'] if mine else caller.role}. "
                      "Do not try again. Continue with the tools of your role.")
    # Every tool that takes a project is held to the caller's scope here, not in its handler. The
    # answer is the same whether the other project exists or not.
    wanted = arguments.get("project")
    if wanted is not None and caller.scope not in (None, wanted):
        raise Refused(f"You only have access to your own project, '{caller.scope}'.")
    concerned = wanted or caller.project
    if entry.changes and concerned:
        found = store.list_projects(caller.database, only=concerned)
        if found and found[0]["archived_at"] is not None:
            raise Refused("This project is archived, so it can only be read. The owner can reopen it.")
