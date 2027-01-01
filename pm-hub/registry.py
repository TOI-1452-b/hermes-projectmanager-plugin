"""The tool layer: every Pm-ai-hub tool, who may use it, and the check that runs on every call.

To add a tool, write its function and add one line to ``TOOLS``. Then run
``hermes plugins manifest pm-hub`` so ``plugin.yaml`` lists it.

A handler gets a ``Caller``, never the raw call. Who is calling comes from Hermes and the hub's own
database, so nothing the model writes can change it.
"""

import dataclasses
import json
import logging
import os
import re
import sqlite3
import time
from collections.abc import Callable
from dataclasses import dataclass
from inspect import Parameter, Signature, signature
from pathlib import Path
from typing import Literal

from hermes_sdk import Plugin, ToolCall, ToolError

from . import staff
from .dashboard import projects, roles, store, vault
from .dashboard.roles import CEO, EXTENDED, MODES, PROJECT_MANAGER

logger = logging.getLogger(__name__)

SUBJECT_LIMIT = 160
NAME_LIMIT = 60
REPORT_LIMIT = 500
ROLE_TEXT_LIMIT = 4000
TASK_TITLE_LIMIT = 120
TASK_TEXT_LIMIT = 1000
SEND_BACK_LIMIT = 2
# A hire takes one or two minutes, and Hermes ends a tool call after seven. An older unfinished one was interrupted.
HIRE_LATE_MS = 480_000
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
    secret: Callable[[str], str | None] = lambda name: None  # a declared secret of this agent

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
                                "it: Company · Projects, button Connect a vault. Tell the owner to follow the steps there "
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
    """Propose a new project to the owner. It creates nothing: the proposal goes to the Company · Inbox, and only the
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


def create_task(caller: Caller, title: str, description: str) -> dict:
    """Add one task to your project's board, where the owner follows your work. Create one task for each step of the
    approved plan before you start, in the order of the work. A task that is still open with the same title is not
    created again.

    title: what gets done, in a few words, at most 120 characters.
    description: one to three sentences: what belongs to it and when it is finished."""
    title, description = " ".join(title.split()), description.strip()
    if not title or not description:
        raise Refused("Give a title and a description.")
    if len(title) > TASK_TITLE_LIMIT or len(description) > TASK_TEXT_LIMIT:
        raise Refused(f"The title can have at most {TASK_TITLE_LIMIT} characters and the description at most "
                      f"{TASK_TEXT_LIMIT}.")
    if (status := _find_project(caller, caller.scope)["status"]) != "working":
        raise Refused("The project is already finished." if status == "finished" else
                      "The owner has not approved a plan yet. Send your plan with submit_plan first.")
    row, added = store.add_task(caller.database, caller.scope, title, description, caller.agent, _chat(caller))
    if added:
        caller.announce("projects.changed", {"project": caller.scope})
    return {"task": row["id"], "status": row["status"]}


def update_task(caller: Caller, task: int, status: Literal["todo", "in_progress", "in_review", "waiting", "done"],
                note: str = "", request: int | None = None, question: bool = False) -> dict:
    """Move a task that you do yourself on the board. Set it to "in_progress" before you work on it. When it is
    finished, a Project Manager sets its own task to "done", and every other agent sets it to "in_review": then the
    Project Manager reviews it. Set it to "waiting" when an open request to the owner blocks it: send the request
    first, for example with ask_owner. After the owner's answer the task goes back to "in_progress" by itself.

    task: the number from create_task or list_tasks.
    note: one or two sentences: what was done, or what is missing.
    request: only with "waiting", and only when several of your requests are open: the number of the one it needs.
    question: only for employees, with "in_progress": the note is a question to your Project Manager. The answer starts
    you again."""
    note, employee = note.strip(), caller.role in MODES
    if len(note) > TASK_TEXT_LIMIT:
        raise Refused(f"The note can have at most {TASK_TEXT_LIMIT} characters.")
    if employee and status == "waiting":
        raise Refused("You cannot wait for the owner. Ask your Project Manager: status in_progress, your question as the "
                      "note, and question set to true.")
    if question and not (employee and status == "in_progress" and note):
        raise Refused("A question is only for employees: status in_progress, and the question as the note.")
    manager = _find_project(caller, caller.scope)["project_manager"]
    who = _called(caller)

    def decide(row: dict) -> dict:
        if row["agent"] != caller.agent:
            raise Refused(f"{row['agent']} does this task, so you cannot move it. " + (
                "When it is in review, decide with review_task." if caller.agent == manager else "Work on your own tasks."))
        if employee or (manager and caller.agent != manager):  # somebody else reviews it
            if status == "done":
                raise Refused("You cannot set your own task to done. Set it to in_review. The Project Manager reviews it.")
            if row["status"] in ("in_review", "done") or row["with_ceo"]:
                raise Refused("This task is done." if row["status"] == "done" else
                              "This task is being reviewed. You hear about it when it comes back to you.")
        elif status == "in_review":
            raise Refused("Nobody reviews their own work. Set your own task to done when it is finished. The owner "
                          "checks it with the final result.")
        about = f'Task {task} "{row["title"]}" of {who}'
        news = [(manager, "", f"{about} is ready for your review. Check the work against the description, then decide with "
                 "review_task.", True)] if status == "in_review" else []
        if question:
            news = [(manager, "", f"{about} has a question for you: {note} Answer it with assign_task: the same task and "
                     "employee, and the answer as the note.", True)]
        return {"status": status, "request": request, "news": [entry for entry in news if entry[0]],
                "note": note and {"status": status, "note": note, **({"question": True} if question else {})},
                **({"session_id": _chat(caller)} if _chat(caller) else {})}

    row = _change_task(caller, task, decide)
    return {"task": row["id"], "status": row["status"],
            **({"request": row["request"]} if status == "waiting" else {})}


def _called(caller: Caller) -> str:
    """How others know this agent."""
    found = caller.role in MODES and store.find_employee(caller.database, caller.agent)
    return f"{found['name']} ({caller.agent})" if found else caller.agent


def _change_task(caller: Caller, task: int, decide: Callable[[dict], dict]) -> dict:
    try:
        row = store.change_task(caller.database, caller.scope, task, decide, asker=caller.agent)
    except LookupError as error:
        raise Refused("A task waits for the owner only while a request of yours is open in the Company · Inbox. Send the "
                      "request first, then set the task to waiting.") from error
    if row is None:
        raise Refused(f"There is no task {task}{' in your project' if caller.scope else ''}. Call list_tasks to see the "
                      "numbers.")
    caller.announce("projects.changed", {"project": row["project"]})
    return row


def review_task(caller: Caller, task: int, decision: Literal["approve", "send_back", "ask_ceo"], comment: str) -> dict:
    """Decide about a task of another agent that is in review. Look at the work first.

    The Project Manager reviews the tasks of its project. After a task was sent back twice, the next "send_back" goes
    to the CEO instead of the agent. The CEO decides only about tasks that wait for the CEO.

    decision: "approve" sets the task to done. "send_back" returns it to the agent with your comment. "ask_ceo" is for
    the Project Manager when it is unsure: the CEO decides.
    comment: why, and for "send_back" exactly what has to change. For "approve" one sentence."""
    comment = comment.strip()
    if not comment or len(comment) > TASK_TEXT_LIMIT:
        raise Refused(f"Give a comment of at most {TASK_TEXT_LIMIT} characters.")
    ceo = next((row["agent"] for row in store.list_agents(caller.database) if row["role"] == CEO), None)
    listed = {row["project"]: row for row in store.list_projects(caller.database)}

    def decide(row: dict) -> dict:
        by_ceo, about = caller.role == CEO, f'Task {task} "{row["title"]}" of the project {row["project"]}'
        manager = listed[row["project"]]["project_manager"]
        if listed[row["project"]]["archived_at"] is not None:
            raise Refused("This project is archived, so it can only be read. The owner can reopen it.")
        if row["agent"] == caller.agent:
            raise Refused("Nobody reviews their own work. The owner checks yours with the final result.")
        if by_ceo and not row["with_ceo"]:
            raise Refused("This task does not wait for you. The Project Manager reviews it.")
        if not by_ceo and row["with_ceo"]:
            raise Refused("This task waits for the CEO. You hear about it when the CEO has decided.")
        if row["status"] != "in_review":
            raise Refused("This task waits for the owner's answer." if row["status"] == "waiting" else
                          "This task is not in review.")
        final = decision
        if by_ceo and decision == "ask_ceo":
            raise Refused("You are the CEO. Approve the task or send it back. Ask the owner with ask_owner, and give the "
                          "task there, only for what you may not decide alone.")
        if not by_ceo and decision == "send_back" and row["sent_back"] >= SEND_BACK_LIMIT:
            final = "ask_ceo"
        if final == "ask_ceo" and ceo is None:
            raise Refused("There is no CEO to ask. Ask the owner with ask_owner.")
        news = []
        if final == "approve":
            if by_ceo:
                news.append((manager, "", f"The CEO approved {about}. Comment: {comment}", False))
            elif ceo:
                news.append((ceo, "", f"{about} is done. {caller.agent} approved the work of {row['agent']}. This is only "
                             "information.", False))
        elif final == "send_back":
            news.append((row["agent"], row["session_id"], f"{about} came back to you from the review. Comment: {comment} "
                         "Work on it again, then set it to in_review.", True))
            if by_ceo:
                news.append((manager, "", f"The CEO sent {about} back to {row['agent']}. Comment: "
                             f"{comment}", False))
        else:
            news.append((ceo, "", f"{about} needs your decision. {row['agent']} did it, and it was sent back "
                         f"{row['sent_back']} times. {caller.agent} says: {comment} Read the work in the project folder "
                         "and the task with list_tasks, then decide with review_task. Only for what you may not decide "
                         "alone, call ask_owner and give the task.", True))
        return {"status": {"approve": "done", "send_back": "in_progress"}.get(final, "in_review"),
                "with_ceo": final == "ask_ceo", "review": {"by": caller.agent, "agent": row["agent"], "decision": final, "comment": comment},
                "news": [entry for entry in news if entry[0]]}

    row = _change_task(caller, task, decide)
    done = {"task": row["id"], "status": row["status"], "sent_back": row["sent_back"]}
    if row["with_ceo"]:
        done["next"] = "The task now waits for the CEO. Go on with other work. You hear about it when the CEO has decided."
    return done


def list_tasks(caller: Caller, project: str | None = None) -> dict:
    """List the tasks of a project in their order, with their status, last note and reviews. An employee sees only its
    own tasks. Everybody but the CEO sees only its own project and can leave `project` out. The CEO gives the short name from list_projects, or leaves it out to see
    the tasks of every project."""
    wanted = project or caller.scope
    if wanted is not None:
        _find_project(caller, wanted)
    return {"tasks": [
        {**{name: row[name] for name in ("id", "project", "title", "description", "status", "agent")},
         "note": row["notes"][-1]["note"] if row["notes"] else None,
         "reviews": [{name: review[name] for name in ("by", "decision", "comment")} for review in row["reviews"]],
         "sent_back": row["sent_back"], "waits_for_ceo": row["with_ceo"] and row["status"] == "in_review",
         "waits_for_request": row["request"] if row["status"] == "waiting" else None}
        for row in store.list_tasks(caller.database, wanted) if caller.role not in MODES or row["agent"] == caller.agent]}


def _chat(caller: Caller) -> str:
    """The chat the owner can open. That of a subagent is gone when its work is done."""
    return "" if caller.subagent else caller.session_id


# --- employees ---


Mode = Literal["reader", "worker", "extended"]
Extra = Literal["none", "send_messages", "read_vault_entry", "read_project"]


def request_employee(caller: Caller, job: str, reason: str) -> dict:
    """Ask the CEO for an employee who does tasks of your project. The CEO decides who is hired and what the employee
    may access. You hear about it as news. Call list_employees first: maybe somebody already fits.

    job: what the employee does, in one to three sentences.
    reason: why the project needs this employee, and what it has to read, write or look up on the web for it."""
    job, reason = " ".join(job.split()), " ".join(reason.split())
    if not job or not reason or max(len(job), len(reason)) > TASK_TEXT_LIMIT:
        raise Refused(f"Give the job and the reason, each with at most {TASK_TEXT_LIMIT} characters.")
    found = _find_project(caller, caller.scope)
    ceo = next((row["agent"] for row in store.list_agents(caller.database) if row["role"] == CEO), None)
    if ceo is None:
        raise Refused("There is no CEO who could hire somebody. Tell the owner with ask_owner.")
    store.tell(caller.database, ceo, caller.scope, f"The Project Manager of the project {caller.scope} "
               f"({found['name']}) needs an employee. The job: {job} The reason: {reason} Decide it: call list_employees "
               "for the project, then hire_employee with the lowest mode that is enough.")
    caller.announce("requests.changed", {})
    return {"ok": True, "next": "The CEO decides about it. You hear about it as news. Go on with what does not need the "
                                "employee, or end your turn."}


def hire_employee(caller: Caller, project: str, name: str, job: str, mode: Mode, extra: Extra = "none",
                  extra_target: str = "") -> dict:
    """Hire an employee for one project. It reports to the Project Manager there, who hears about it and gives it tasks.
    It takes one or two minutes. Reader and Worker start at once, you decide them alone. Extended first goes to the owner
    as a request. After the approval, call it again with exactly the same values.

    project: the short name from list_projects.
    name: a short name for the employee, for example "Researcher".
    job: what the employee does, in one to three sentences. It gets this text as its job.
    mode: "reader" reads the project folder and its tasks. "worker" also writes in the folder, searches the web, reads
    pages and makes documents (Markdown, HTML) and spreadsheets (CSV). "extended" is a worker with one extra. Take the
    lowest that is enough. Nobody can run code.
    extra: only for "extended": "send_messages" to people outside the company, "read_vault_entry" for one entry of the
    vault, or "read_project" for the folder of another project.
    extra_target: what the extra is for: the name of the connected service as in its tool names (mcp__NAME__...), the
    entry (op://vault/item/field for 1Password, the id of the secret for Bitwarden), or the short name of the other
    project."""
    if caller.subagent:
        raise Refused("A subagent cannot hire anybody. Do it yourself.")
    if not store.vault(caller.database)["connected"]:
        raise Refused(NO_VAULT)
    found = _find_project(caller, project)
    name, job = " ".join(name.split()), " ".join(job.split())
    if not name or not name.isprintable() or len(name) > NAME_LIMIT or not job or len(job) > TASK_TEXT_LIMIT:
        raise Refused(f"Give a name of at most {NAME_LIMIT} and a job of at most {TASK_TEXT_LIMIT} characters.")
    extra, extra_target = _check_extra(caller, project, mode, extra, extra_target)
    _clean_up_hires(caller, project)
    here = store.list_employees(caller.database, project)
    if any(row["name"].casefold() == name.casefold() for row in here):
        raise Refused(f"This project already has an employee named {name}.")
    if len(here) >= found["max_employees"]:
        raise Refused(f"This project already has {len(here)} employees, and the owner allows at most "
                      f"{found['max_employees']}. Release one that is not needed any more, or give the work to the "
                      "employees that are there.")
    request = None
    if mode == EXTENDED:
        wanted = {"project": project, "agent": None, "name": name, "job": job, "extra": extra, "target": extra_target}
        request = store.approved_hire(caller.database, wanted)
        if request is None:
            return _ask_for_extended(caller, found, wanted, f'Hire "{name}" for {found["name"]} with an extra?')
    return _hire(caller, found, name, job, mode, extra, extra_target, request)


def _hire(caller: Caller, found: dict, name: str, job: str, mode: str, extra: str | None, target: str | None,
          request: int | None) -> dict:
    project, role = found["project"], roles.BUILT_IN[mode]
    folder, off = projects.folder(caller.home, project), roles.toolsets_off(role)
    known = {row["agent"] for row in store.list_agents(caller.database)}
    # Hermes allows 64 characters, and a second one with the same name gets a number.
    agent = projects.free_name(f"emp-{project}-{projects.short_name(name)}"[:58].strip("-"),
                               lambda one: one in known or projects.agent_home(caller.home, one).exists())
    soul = roles.text(mode, role, folder, found["name"], name, job, roles.extra_in_words(extra, target))
    try:
        # On record first, so its limits hold from its first moment on.
        store.begin_hire(caller.database, agent, project, mode, roles.version(soul, off), name, job, extra, target,
                         "owner" if request else "CEO")
    except (LookupError, sqlite3.IntegrityError) as error:
        raise Refused(str(error) if isinstance(error, LookupError) else "This employee is just being hired.") from error
    caller.announce("projects.changed", {"project": project})
    try:
        staff.create(caller.home, agent, f"{name}, employee of {found['name']}", soul, off, folder)
        if not store.finish_hire(caller.database, agent, request):
            raise staff.Failed("The project was deleted in the meantime.")
    except (staff.Failed, OSError) as error:
        _undo_hire(caller, agent)
        raise Refused(f"Nobody was hired: {error} Try it once more. If it fails again, tell the owner.") from error
    finally:
        caller.announce("projects.changed", {"project": project})
    caller.announce("requests.changed", {})
    return {"employee": agent, "name": name, "mode": mode, "next": "The Project Manager hears about it and gives the "
            "employee its tasks. You have nothing more to do."}


def _undo_hire(caller: Caller, agent: str) -> None:
    try:
        staff.remove(caller.home, agent)
    except staff.Failed:
        # Its record stays, and with it the limits. The next hire for the project tries again.
        logger.warning("pm-hub: %s could not be removed after a hire that failed", agent, exc_info=True)
        return
    store.undo_hire(caller.database, agent)


def _clean_up_hires(caller: Caller, project: str) -> None:
    """Remove what a hire left behind that Hermes was stopped in."""
    for row in store.list_employees(caller.database, project):
        if row["hired_at"] is None and time.time() * 1000 - row["started_at"] > HIRE_LATE_MS:
            _undo_hire(caller, row["agent"])


def _check_extra(caller: Caller, project: str, mode: str, extra: str, target: str) -> tuple[str | None, str | None]:
    target = target.strip()
    if mode != EXTENDED:
        if extra != "none" or target:
            raise Refused("Only the mode extended has an extra.")
        return None, None
    if extra == "none" or not target:
        raise Refused("The mode extended needs exactly one extra and what it is for. Without one, use worker.")
    if extra == "send_messages" and ("__" in target or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_-]{0,59}", target)):
        raise Refused("Name one connected service, exactly as in the names of its tools: mcp__NAME__...")
    if extra == "read_vault_entry":
        provider = store.vault(caller.database)["provider"]
        if provider is None or not staff.is_entry(provider, target):
            raise Refused("Name one entry of the connected vault: op://vault/item/field for 1Password, or the id of the "
                          "secret for Bitwarden. Ask the owner for it. Never ask for the value.")
    if extra == "read_project" and (target == project or not store.list_projects(caller.database, only=target)):
        raise Refused("Give the short name of another project from list_projects.")
    return extra, target


def _ask_for_extended(caller: Caller, found: dict, wanted: dict, subject: str) -> dict:
    words = roles.extra_in_words(wanted["extra"], wanted["target"])
    more = {
        "send_messages": "You still confirm each use of the service, because it can do more than send. It has to be connected "
                         "for this agent in Hermes.",
        "read_vault_entry": "The value is shown to the agent. So it reaches the model's provider and stays in the agent's chat.",
        "read_project": "It can read every file there and change none.",
    }[wanted["extra"]]
    body = (f"Project: {found['name']}\nEmployee: {wanted['name']}\nJob: {wanted['job']}\n\nThe extra: {words}.\n{more}\n\n"
            "Besides that it may do what every Worker may: read and write in the project folder, search the web and read "
            "pages. No shell and no code.")
    return _send_to_owner(dataclasses.replace(caller, project=found["project"]), "approval", "normal", subject, body,
                          "employee", wanted)


def _find_employee(caller: Caller, wanted: str) -> dict:
    """An employee by the name of its agent, or by its own name when only one has it. Only of projects the caller may
    see."""
    found = [row for row in store.list_employees(caller.database, caller.scope) if row["hired_at"] is not None]
    match = [row for row in found if row["agent"] == wanted] or [
        row for row in found if row["name"].casefold() == wanted.strip().casefold()]
    if len(match) != 1:
        raise Refused(f"There is no employee '{wanted}'. Call list_employees." if not match else
                      f"Several employees are called {wanted}. Use one of: {', '.join(row['agent'] for row in match)}.")
    return match[0]


def change_mode(caller: Caller, employee: str, mode: Mode, extra: Extra = "none", extra_target: str = "") -> dict:
    """Change what an employee may access. Reader and Worker count at once. Extended, or another extra, counts only after
    the owner approved it in Company · Inbox.

    employee: from list_employees. The other fields are the same as in hire_employee."""
    row = _find_employee(caller, employee)
    found = _find_project(caller, row["project"])
    if found["archived_at"] is not None:
        raise Refused("This project is archived, so it can only be read. The owner can reopen it.")
    extra, target = _check_extra(caller, row["project"], mode, extra, extra_target)
    if (row["mode"], row["extra"], row["target"]) == (mode, extra, target):
        raise Refused(f"{row['name']} already has this mode.")
    if mode == EXTENDED:
        return _ask_for_extended(caller, found, {
            "project": row["project"], "agent": row["agent"], "name": row["name"], "job": row["job"], "extra": extra,
            "target": target}, f'Give "{row["name"]}" of {found["name"]} an extra?')
    if not store.set_mode(caller.database, row["agent"], mode):
        raise Refused("This employee was released in the meantime.")
    caller.announce("projects.changed", {"project": row["project"]})
    return {"employee": row["agent"], "mode": mode, "next": "It counts from the employee's next step on."}


def release_employee(caller: Caller, employee: str) -> dict:
    """End the work of an employee on its project, for good. From this moment it can read and do nothing there. Its open
    tasks go back to To do, and the Project Manager hears about it.

    employee: from list_employees."""
    row = _find_employee(caller, employee)
    tasks = store.release_employee(caller.database, row["agent"])
    if tasks is None:
        raise Refused("This employee was already released.")
    caller.announce("projects.changed", {"project": row["project"]})
    caller.announce("requests.changed", {})
    return {"released": row["agent"], "tasks_open_again": tasks}


def list_employees(caller: Caller, project: str | None = None) -> dict:
    """List the employees of a project: name, job, access mode, extra, who approved it and how many tasks are open. A
    Project Manager sees those of its own project and can leave `project` out. The CEO gives the short name from
    list_projects, or leaves it out to see all."""
    wanted = project or caller.scope
    if wanted is not None:
        _find_project(caller, wanted)
    limits = {row["project"]: {"employees": row["max_employees"], "working_at_once": row["max_working"]}
              for row in store.list_projects(caller.database, only=wanted)}
    return {"employees": [
        {"employee": row["agent"], **{key: row[key] for key in ("project", "name", "job", "mode", "approved_by", "open_tasks")},
         "extra": roles.extra_in_words(row["extra"], row["target"]) or None, "ready": row["hired_at"] is not None}
        for row in store.list_employees(caller.database, wanted)], "limits": limits}


def assign_task(caller: Caller, task: int, employee: str, note: str = "") -> dict:
    """Give a task to an employee of your project. The employee starts by itself and hands the task in for your review.
    Also use it to answer an employee's question, or to start one again that stopped: the same task and employee, and
    what you have to say as the note.

    task: the number from create_task or list_tasks.
    employee: from list_employees.
    note: what the employee has to know besides the description of the task."""
    note, person = note.strip(), _find_employee(caller, employee)
    if len(note) > TASK_TEXT_LIMIT:
        raise Refused(f"The note can have at most {TASK_TEXT_LIMIT} characters.")

    def decide(row: dict) -> dict:
        if row["status"] == "done":
            raise Refused("This task is done. Create a new one with create_task.")
        if row["status"] == "in_review" or row["with_ceo"]:
            raise Refused("This task is in review. Decide about it first, with review_task.")
        if row["status"] == "waiting":
            raise Refused("This task waits for the owner's answer.")
        same = row["agent"] == person["agent"]
        said = f" Your Project Manager says: {note}" if note else ""
        news = [(person["agent"], "", f'Task {task} "{row["title"]}" is yours. What to do: {row["description"]}{said}', True)]
        if not same and any(row["agent"] == other["agent"] for other in store.list_employees(caller.database, caller.scope)):
            news.append((row["agent"], "", f'Task {task} "{row["title"]}" is not yours any more. Stop working on it.', False))
        return {"agent": person["agent"], "session_id": row["session_id"] if same else "",
                "status": row["status"] if same else "todo", "news": news,
                "note": {"status": row["status"], "note": note or f"Given to {person['name']}."}}

    row = _change_task(caller, task, decide)
    caller.announce("requests.changed", {})
    return {"task": row["id"], "employee": person["agent"], "status": row["status"],
            "next": "You hear about it when it is ready for your review. When nothing is left for you to do right now, end "
                    "your turn and say that you wait for your employees."}


def read_vault_entry(caller: Caller) -> dict:
    """Read the one entry of the vault that the owner approved for you. Use the value only for your task. Never write it
    into a file, a note or a message."""
    found = store.find_employee(caller.database, caller.agent)
    if not found or found["extra"] != "read_vault_entry":
        raise Refused("You have no entry of the vault. If your task needs one, ask your Project Manager.")
    try:
        value = staff.read_entry(caller.home, store.vault(caller.database)["provider"], found["target"], caller.secret)
    except staff.Failed as error:
        raise Refused(str(error)) from error
    return {"entry": found["target"], "value": value}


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
    """Propose a new role to the owner. It exists only after the owner approves it in the Company · Inbox, and it can never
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
              priority: Literal["urgent", "high", "normal"] = "normal", task: int | None = None) -> dict:
    """Ask the owner of the company and wait for the answer. Call this before you do anything you may not
    decide alone, and when you need something only the owner knows. It puts one line in the owner's CEO
    Inbox. The answer comes later, as a message in this chat.

    kind: "approval" when the owner has to say yes or no, "information" when you need an answer in words.
    subject: one sentence that says what you need. The owner sees only this line in the list.
    body: what you want to do or know, why, and what happens after a yes or a no.
    priority: "urgent" only when work stands still or damage is near, "high" when it blocks you soon.
    task: only for the CEO: the number of a task that waits for your decision, when you need the owner for it. It
    shows as waiting for the owner until the answer."""
    if len(" ".join(subject.split())) > SUBJECT_LIMIT:
        raise Refused(f"The subject is one line of at most {SUBJECT_LIMIT} characters. Move the details to the body.")
    if task is None:
        return _send_to_owner(caller, kind, priority, subject, body)
    found = next((row for row in store.list_tasks(caller.database) if row["id"] == task), None)
    if caller.role != CEO or not found or not found["with_ceo"] or found["status"] != "in_review":
        raise Refused("Give a task only when you are the CEO and it waits for your decision. A Project Manager sends the "
                      "request first and then sets its task to waiting with update_task.")
    sent = _send_to_owner(caller, kind, priority, subject, body)
    _change_task(caller, task, lambda row: {"status": "waiting", "request": sent["request"]})
    return sent


def request_access(caller: Caller, path: str, mode: Literal["read", "read-write"], reason: str) -> dict:
    """Ask the owner to open one more folder for you, for example the folder of another project. It opens only after
    the owner approves it in the Company · Inbox, and the owner can end it at any time. Hermes' own files are never opened.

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
            "depend on the answer, then tell the user it is waiting in the Company · Inbox and end your turn."}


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
    secret: bool = False  # its result is not logged

    @property
    def name(self) -> str:
        return self.handler.__name__

    def allows(self, key: str | None, role: dict | None = None) -> bool:
        """``role`` is needed for one that is not built in: it carries its own list of tools."""
        return self.roles is None or key in self.roles or (
            self.grantable and key not in roles.BUILT_IN and self.name in (role or {}).get("tools", ()))


TOOLS = (
    Entry(list_projects, "List the Pm-ai-hub projects you may see", roles=frozenset({CEO, PROJECT_MANAGER}),
          grantable=True),
    Entry(get_project, "Read one Pm-ai-hub project", roles=frozenset({CEO, PROJECT_MANAGER}), grantable=True),
    Entry(propose_project, "Propose a new project to the owner", roles=frozenset({CEO}), needs_owner=True, changes=True),
    Entry(start_vault_setup, "Open the window that guides the owner to connect a vault", roles=frozenset({CEO})),
    Entry(update_brief, "Replace the brief of a project", roles=frozenset({CEO}), changes=True),
    Entry(submit_plan, "Send the plan for your project to the owner", roles=frozenset({PROJECT_MANAGER}),
          needs_owner=True, changes=True),
    Entry(report_status, "Report where your project stands", roles=frozenset({PROJECT_MANAGER}), changes=True),
    Entry(create_task, "Add a task to your project's board", roles=frozenset({PROJECT_MANAGER}), changes=True),
    Entry(update_task, "Move a task you do on the board", roles=frozenset({PROJECT_MANAGER, *MODES}), changes=True, grantable=True),
    Entry(review_task, "Decide about a task that is in review", roles=frozenset({CEO, PROJECT_MANAGER}), changes=True),
    Entry(list_tasks, "List the tasks of a project", roles=frozenset({CEO, PROJECT_MANAGER, *MODES}), grantable=True),
    Entry(request_employee, "Ask the CEO for an employee for your project", roles=frozenset({PROJECT_MANAGER}), changes=True),
    Entry(hire_employee, "Hire an employee for a project", roles=frozenset({CEO}), changes=True),
    Entry(change_mode, "Change what an employee may access", roles=frozenset({CEO}), changes=True),
    Entry(release_employee, "End the work of an employee", roles=frozenset({CEO})),
    Entry(list_employees, "List the employees of a project", roles=frozenset({CEO, PROJECT_MANAGER})),
    Entry(assign_task, "Give a task to an employee of your project", roles=frozenset({PROJECT_MANAGER}), changes=True),
    Entry(read_vault_entry, "Read the one entry of the vault the owner approved for you", roles=frozenset({EXTENDED}),
          secret=True),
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
                        subagent=ctx.session.in_delegated_child(), home=projects.root(services.profile_home),
                        secret=lambda name: services.secrets.get(name))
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
        store.finish_call(database, call, "ok", "(not logged)" if entry.secret else json.dumps(result, default=str))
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
        if caller.role == roles.RELEASED:
            raise Refused("Your work on this project has ended, so you cannot use tools any more. End your turn.")
        if caller.role in MODES:
            raise Refused(f"You are an employee, so you cannot use {entry.name}. Do not try again. If you need something, ask "
                          "your Project Manager: update_task with status in_progress, your question as the note, and "
                          "question set to true.")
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
