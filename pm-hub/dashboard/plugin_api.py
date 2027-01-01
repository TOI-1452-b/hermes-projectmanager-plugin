"""Pm-ai-hub, REST half: served under ``/api/plugins/pm-hub``."""

import importlib.util
import sqlite3
import time
from pathlib import Path
from typing import Literal

from fastapi import APIRouter, HTTPException
from hermes_sdk.services import DashboardServices
from pydantic import BaseModel, Field


def _load(name: str):
    # Hermes loads this file on its own, not as part of the package, so relative imports do not work.
    # The name prefix lets Hermes drop the modules together with this one when the plugin is updated.
    spec = importlib.util.spec_from_file_location(f"{__name__}_{name}", Path(__file__).with_name(f"{name}.py"))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


store = _load("store")
projects = _load("projects")
roles = _load("roles")
vault = _load("vault")
work = _load("work")
deletion = _load("deletion")

_LIMITS = roles.BUILT_IN[roles.PROJECT_MANAGER]

# An answer waits while the agent is still busy, and gets lost if the page closes before sending it.
# After this long the page offers to send it again. A second copy never runs twice.
_LATE_MS = 30_000
# Creating an agent takes about a minute, and the page gives up on each of its two slow steps after three.
# A setup older than this was interrupted.
_SETUP_LATE_MS = 400_000
# An agent at work hears news by itself within seconds, when its next turn starts.
_WAKE_MS = 15_000
# After a start of Hermes an employee gets this long before its Project Manager hears that a restart cut it off.
_RESTART_MS = 20_000


class Answer(BaseModel):
    decision: Literal["approved", "denied"]
    comment: str = ""
    ends_at: int | None = None  # milliseconds since 1970: when an approved access ends


class Priority(BaseModel):
    priority: Literal["urgent", "high", "normal"]


class Deletion(BaseModel):
    name: str  # what the owner typed
    agents: list[str]  # the agents the owner saw in the preview
    did: str | None = None  # what the page has just tried: "stop", or "agent:" with the name
    error: str | None = None  # why that failed


class Setup(BaseModel):
    request: int | None = None  # the approved proposal, or None to create the CEO


class Limits(BaseModel):
    employees: int = Field(ge=0, le=20)
    working: int = Field(ge=1, le=20)


class RoleVersion(BaseModel):
    version: str


class VaultCheck(BaseModel):
    """What Hermes' own commands printed. Read here and not saved."""

    provider: Literal["onepassword", "bitwarden"]
    status: str
    sync_code: int
    sync: str


class Chat(BaseModel):
    session_id: str
    started: bool


def _first_message(home: Path, agent: dict, project: dict | None = None) -> dict | None:
    """What the page still has to send so that a new agent begins, or None when it already began."""
    if agent["started_at"] is not None:
        return None
    if project is None:
        about = {"title": "CEO", "cwd": str(roles.company(home)), "message": "Please introduce yourself."}
    else:
        about = {"title": project["name"], "cwd": str(projects.folder(home, project["project"])),
                 "message": "The owner approved your project. Read the brief and send your plan with submit_plan."}
    return {**about, "agent": agent["agent"], "submission_id": f"pm-hub-start-{agent['agent']}"}


def _goal(row: dict, job: dict | None) -> str | None:
    """What the page tells Hermes' goal command before it sends this answer. Every answer starts the work again."""
    if job is None or job["session_id"] != row["session_id"]:
        return None
    if job["status"] == "finished":
        return "clear"
    # Without an approved plan there is nothing to work on until a new one is approved.
    return None if row["purpose"] == "plan" and row["decision"] == "denied" else work.goal(job["name"], job["plan"])


def _for_page(row: dict, jobs: list[dict] = ()) -> dict:
    """The row, with the message the page still has to send into the agent's session."""
    if row["status"] != "with_pm" or row["delivered_at"] is not None:
        return row
    job = next((job for job in jobs if job["agent"] == row["agent"]), None)
    return {**row, "delivery": {
        "message": store.answer_message(row),
        "submission_id": store.answer_submission(row),
        "late": time.time() * 1000 - row["answered_at"] > _LATE_MS,
        "goal": _goal(row, job),
        # A turn that hangs has to end before the work can go on.
        "interrupt": bool(job and job["running"] and row["purpose"] == "paused"),
    }}


class Backend:
    def build_router(self, dashboard: DashboardServices) -> APIRouter:
        router = APIRouter()

        def database() -> Path:
            return store.database(dashboard.services.profile_home)

        def home() -> Path:
            return projects.root(dashboard.services.profile_home)

        def announce(event: str) -> None:
            try:
                dashboard.services.events.emit(event, {})
            except RuntimeError:
                pass  # Other open pages find the change on their next poll.

        def setup_state(row: dict) -> dict:
            return {"id": row["id"], "late": time.time() * 1000 - row["started_at"] > _SETUP_LATE_MS}

        def find_setup(setup: int) -> dict:
            found = next((row for row in store.list_setups(database()) if row["id"] == setup), None)
            if found is None:
                raise HTTPException(409, "This setup was already finished or undone.")
            return found

        def find_project(slug: str) -> dict:
            found = store.list_projects(database(), only=slug)
            if not found:
                raise HTTPException(404, "There is no such project.")
            return found[0]

        def changed(row: dict | None, refusal: str) -> dict:
            if row is None:
                raise HTTPException(409, refusal)
            announce("requests.changed")
            return {"request": _for_page(row, store.list_work(database()))}

        def look_at_work(path: Path) -> tuple[dict, list[dict]]:
            """The state of each project's work, and the work a page has to start again after a restart. Work that
            stopped gets its line in the inbox here."""
            now, states, restarts = time.time_ns() // 1_000_000, {}, []
            for job in store.list_work(path):
                found = work.state(job, _LIMITS, store.STARTED, now)
                states[job["project"]] = {
                    **{key: found[key] for key in ("state", "why")}, "turns": job["turns"],
                    "goal_turns": _LIMITS["goal_turns"], "last_activity": job["last_activity"],
                    "restarted_at": job["restarted_at"], "resumed_at": job["resumed_at"]}
                if found["state"] not in ("paused", "stalled") or job["archived_at"] is not None:
                    continue
                if found["restart"]:
                    if now - store.STARTED > work.RESTART_MS:
                        restarts.append({
                            "agent": job["agent"], "session_id": job["session_id"], "message": store.RESTART_MESSAGE,
                            "submission_id": f"pm-hub-restart-{job['project']}-{store.STARTED}"})
                    if now - store.notice_restart(path, job["project"]) < work.GRACE_MS:
                        continue
                if job["request"] is None:
                    store.ask_to_continue(path, job["project"], f"PM {found['state']}, continue?", found["why"])
            return states, restarts

        def wakes(path: Path) -> list[dict]:
            """The agents a page has to start, because they must act on news. Of the employees of a project only as many
            as the owner lets work at the same time. The others wait for their turn."""
            root, limits = home(), {row["project"]: row["max_working"] for row in store.list_projects(path)}
            working: dict[str, int] = {}
            at_work = set()
            for person in store.list_employees(path):
                if person["hired_at"] is None:
                    continue
                if is_working(root, person["agent"]):
                    at_work.add(person["agent"])
                    working[person["project"]] = working.get(person["project"], 0) + 1
                elif time.time() * 1000 - store.STARTED > _RESTART_MS:
                    store.check_after_restart(path, person["agent"])
            found = []
            for row in store.list_wakes(path, _WAKE_MS):
                if row["employee"]:
                    if row["agent"] in at_work or working.get(row["project"], 0) >= limits[row["project"]]:
                        continue
                    working[row["project"]] = working.get(row["project"], 0) + 1
                started = {"title": row["name"], "cwd": str(projects.folder(root, row["project"]))} if row["first"] else None
                found.append({"agent": row["agent"], "session_id": row["session_id"], "message": store.NEWS_MESSAGE,
                              "submission_id": f"pm-hub-news-{row['id']}-{store.STARTED}", "first": started})
            return found

        def is_working(root: Path, agent: str) -> bool:
            try:
                return deletion.is_working(projects.agent_home(root, agent))
            except deletion.Refused:
                return True  # Not known, so it is not started now.

        def for_owner(row: dict) -> dict:
            """An employee, as the pages show it."""
            return {**{key: row[key] for key in ("agent", "name", "job", "mode", "approved_by", "open_tasks", "hired_at")},
                    "mode_name": roles.BUILT_IN[row["mode"]]["name"], "extra": roles.extra_in_words(row["extra"], row["target"])}

        @router.get("/requests")
        def requests() -> dict:
            path = database()
            _, restarts = look_at_work(path)
            jobs = store.list_work(path)
            setups = {row["request"]: setup_state(row) for row in store.list_setups(path)}
            staff = {row["agent"] for row in store.list_employees(path)}
            return {"requests": [{**_for_page(row, jobs), "setup": setups.get(row["id"])}
                                 for row in store.list_requests(path)],
                    "projects": store.list_projects(path), "restarts": restarts, "wakes": wakes(path),
                    # Employees whose mode changed. A page gives them the text and the tools of the new one.
                    "new_modes": [f"{row['agent']}:{row['version']}" for row in (agents_by_role(path, home()) if staff else ())
                                  if row["agent"] in staff and not row["up_to_date"]]}

        @router.post("/requests/{request}/answer")
        def answer(request: int, body: Answer) -> dict:
            comment = body.comment.strip() if body.decision == "denied" else ""
            if body.ends_at is not None and body.ends_at <= time.time() * 1000:
                raise HTTPException(422, "The end date is in the past.")
            return changed(store.answer_request(database(), request, body.decision, comment or None, ends_at=body.ends_at),
                           "This request already has an answer, or its project is being set up.")

        @router.post("/requests/{request}/priority")
        def priority(request: int, body: Priority) -> dict:
            return changed(store.set_request_priority(database(), request, body.priority),
                           "This request is already done.")

        @router.get("/projects")
        def project_list() -> dict:
            # Asking Hermes for the home takes about 0.1 seconds, so not once per project.
            path, root = database(), home()
            agents = {row["agent"]: row for row in store.list_agents(path)}
            states, _ = look_at_work(path)
            deletions = {row["project"]: row for row in store.list_deletions(path)}
            staff: dict[str, list[dict]] = {}
            for row in store.list_employees(path):
                staff.setdefault(row["project"], []).append(for_owner(row))
            ceo = next((row for row in agents.values() if row["role"] == "ceo"), None)
            setup = next((row for row in store.list_setups(path) if row["request"] is None), None)
            return {
                "vault": store.vault(path),
                "ceo": ceo and {**ceo, "start": _first_message(root, ceo)},
                "setup": setup and setup_state(setup),
                "projects": [{**row, "work": states.get(row["project"]), "employees": staff.get(row["project"], []),
                              "deletion": deletion.state(deletions.get(row["project"])), "start": row["project_manager"] and
                              _first_message(root, agents[row["project_manager"]], row)}
                             for row in store.list_projects(path)],
            }

        @router.get("/projects/{slug}")
        def project(slug: str) -> dict:
            manager = find_project(slug)["project_manager"]
            return {"folder": str(projects.folder(home(), slug)), "brief": projects.read_brief(home(), slug),
                    "grants": store.list_grants(database(), manager) if manager else [],
                    "staff_log": [{**{key: row[key] for key in ("id", "name", "event", "decided_by", "at")},
                                   "mode_name": roles.BUILT_IN.get(row["mode"], {"name": ""})["name"],
                                   "extra": roles.extra_in_words(row["extra"], row["target"])}
                                  for row in store.staff_log(database(), slug)[:50]],
                    **projects.list_files(home(), slug)}

        @router.get("/projects/{slug}/tasks")
        def tasks(slug: str) -> dict:
            find_project(slug)
            return {"tasks": store.list_tasks(database(), slug)}

        @router.get("/projects/{slug}/file")
        def file(slug: str, path: str) -> dict:
            find_project(slug)
            try:
                return projects.read_file(home(), slug, path)
            except ValueError as error:
                raise HTTPException(413, str(error)) from error
            except OSError as error:
                raise HTTPException(404, "There is no such file in this project.") from error

        @router.post("/projects/{slug}/continue")
        def continue_work(slug: str) -> dict:
            """The owner continues stopped work from the project page, also after saying no in the inbox."""
            path, found = database(), find_project(slug)
            job = next((row for row in store.list_work(path) if row["project"] == slug), None)
            if job is None or found["archived_at"] is not None or work.state(
                    job, _LIMITS, store.STARTED, time.time_ns() // 1_000_000)["state"] not in ("paused", "stalled"):
                raise HTTPException(409, "This work is not paused.")
            line = next((row for row in store.open_requests(path, job["agent"])
                         if row["purpose"] == "paused" and row["status"] == "needs_you"), None)
            if line is None:
                store.forget_question(path, slug)
                line = store.ask_to_continue(path, slug, "PM paused, continue?", "You continued it from the project page.")
            return changed(line and store.answer_request(path, line["id"], "approved"), "This work is not paused.")

        # --- deleting a project. No agent has a tool for it.

        @router.get("/projects/{slug}/deletion")
        def deletion_preview(slug: str) -> dict:
            try:
                return deletion.preview(store, database(), home(), find_project(slug))
            except (deletion.Refused, OSError) as error:
                raise HTTPException(409, str(error)) from error

        @router.post("/projects/{slug}/deletion")
        def delete_project(slug: str, body: Deletion) -> dict:
            try:
                result = deletion.advance(store, database(), home(), find_project(slug), body.name, body.agents, body.did,
                                          body.error)
            except deletion.Refused as error:
                raise HTTPException(409, str(error)) from error
            announce("projects.changed")
            announce("requests.changed")
            return result

        @router.post("/projects/{slug}/download")
        def pack_files(slug: str) -> dict:
            find_project(slug)
            try:
                return deletion.pack(home(), slug)
            except (deletion.Refused, OSError) as error:
                raise HTTPException(409, str(error)) from error

        @router.get("/projects/{slug}/download/{ident}")
        def packed_files(slug: str, ident: str, part: int) -> dict:
            find_project(slug)
            try:
                return {"base64": deletion.fetch(home(), slug, ident, part)}
            except OSError as error:
                raise HTTPException(404, "This download is not there any more. Start it again.") from error

        @router.post("/projects/{slug}/limits")
        def limits(slug: str, body: Limits) -> dict:
            """Only the owner's page sets them. No agent has a tool for it."""
            find_project(slug)
            store.set_limits(database(), slug, body.employees, body.working)
            announce("projects.changed")
            return {"ok": True}

        @router.post("/projects/{slug}/{change}")
        def archive(slug: str, change: Literal["archive", "reopen"]) -> dict:
            find_project(slug)
            if store.find_deletion(database(), slug):
                raise HTTPException(409, "The deletion of this project has begun, so it can only be finished.")
            store.archive_project(database(), slug, change == "archive")
            announce("projects.changed")
            job = next((row for row in store.list_work(database()) if row["project"] == slug), None)
            # Without this Hermes would go on working for an archived project.
            return {"pause": job and change == "archive" and job["status"] == "working" and {
                "agent": job["agent"], "session_id": job["session_id"], "goal": "pause"} or None}

        @router.post("/grants/{request}/revoke")
        def revoke(request: int) -> dict:
            if not store.revoke_grant(database(), request):
                raise HTTPException(409, "This access was already revoked.")
            announce("projects.changed")
            return {"ok": True}

        @router.get("/vault")
        def vault_state() -> dict:
            return {**store.vault(database()), "install_op": vault.install_op(home())}

        @router.post("/vault/check")
        def vault_check(body: VaultCheck) -> dict:
            result = vault.judge(body.provider, body.status, body.sync_code, body.sync)
            tell = store.save_vault_check(database(), body.provider, result["read"])
            announce("projects.changed")
            return {**result, "tell": tell and {
                **tell, "message": store.VAULT_MESSAGE, "submission_id": f"pm-hub-vault-{time.time_ns()}"}}

        def agents_by_role(path: Path, root: Path) -> list[dict]:
            """For each agent what its role says it must have."""
            custom, names = store.list_roles(path), {row["project"]: row["name"] for row in store.list_projects(path)}
            staff, agents = {row["agent"]: row for row in store.list_employees(path)}, []
            for row in store.list_agents(path):
                role, person = roles.find(row["role"], custom), staff.get(row["agent"])
                if role is None or (row["role"] in roles.MODES and (person is None or person["hired_at"] is None)):
                    continue  # released, or just being created
                if not deletion.is_agent(root, row["agent"]):
                    continue  # The owner deleted it in Hermes. Nothing is left that could get the rules.
                folder = projects.folder(root, row["project"]) if row["project"] else roles.company(root)
                more = (person["name"], person["job"], roles.extra_in_words(person["extra"], person["target"])) if person else ()
                soul, off = roles.text(row["role"], role, folder, names.get(row["project"], ""), *more), roles.toolsets_off(role)
                agents.append({"agent": row["agent"], "role": role["name"], "soul": soul, "folder": str(folder),
                               "toolsets_off": off, "goal_turns": role.get("goal_turns"),
                               "version": roles.version(soul, off),
                               "up_to_date": row["role_version"] == roles.version(soul, off)})
            return agents

        @router.get("/roles")
        def role_list() -> dict:
            """The roles, and for each agent what its role says it must have. The page compares and re-applies."""
            path, root = database(), home()  # once, as in project_list
            custom, names = store.list_roles(path), {row["project"]: row["name"] for row in store.list_projects(path)}
            who: dict[str, list[dict]] = {}
            for row in store.list_employees(path):
                who.setdefault(row["mode"], []).append({"name": row["name"], "project": names[row["project"]]})
            agents = agents_by_role(path, root)
            return {"plugin": roles.PLUGIN, "agents": agents, "roles": [
                {"role": key, "name": role["name"], "description": role["description"],
                 "access": roles.access_in_words(role), "employees": who.get(key, [])}
                for key, role in [*roles.BUILT_IN.items(), *((row["role"], row) for row in custom)]]}

        @router.post("/agents/{agent}/role")
        def role_applied(agent: str, body: RoleVersion) -> dict:
            store.set_role_version(database(), agent, body.version)
            return {"ok": True}

        @router.post("/agents/{agent}/chat")
        def chat(agent: str, body: Chat) -> dict:
            if store.set_agent_chat(database(), agent, body.session_id, body.started) is None:
                raise HTTPException(409, "This agent has already started.")
            announce("projects.changed")
            return {"ok": True}

        # --- creating an agent. The page runs these steps, because only a page can ask Hermes for a new
        # agent: begin, create the agent, files, switch the plugin on for it, finish. After a failure: undo.

        @router.post("/setups")
        def begin(body: Setup) -> dict:
            path = database()
            agents = {row["agent"] for row in store.list_agents(path)}

            def agent_taken(name: str) -> bool:
                # A role can outlive its agent, and a new agent must not inherit it.
                return name in agents or projects.agent_home(home(), name).exists()

            slug = None
            if body.request is None:
                if any(row["role"] == "ceo" for row in store.list_agents(path)):
                    raise HTTPException(409, "There is already a CEO.")
                agent = projects.free_name("ceo", agent_taken)
                title, soul, description = "CEO", roles.text("ceo", roles.BUILT_IN["ceo"], roles.company(home())), "CEO: turns your goals into projects and keeps them on track."
            else:
                proposal = store.find_proposal(path, body.request)
                if proposal is None:
                    raise HTTPException(409, "This proposal already has an answer.")
                if not store.vault(path)["connected"]:
                    raise HTTPException(409, "Connect a vault first. You can do that under Company · Projects.")
                known = {row["project"] for row in store.list_projects(path)}
                slug = projects.free_name(projects.short_name(proposal["name"]), lambda name:
                                          name in known or projects.folder(home(), name).exists())
                agent = projects.free_name(f"pm-{slug}", agent_taken)
                title = f"PM {proposal['name']}"
                soul = roles.text("project-manager", roles.BUILT_IN["project-manager"], projects.folder(home(), slug),
                                  proposal["name"])
                description = f"Project Manager of {proposal['name']}"
            try:
                setup = store.begin_setup(path, body.request, slug, agent, soul)
            except sqlite3.IntegrityError as error:
                raise HTTPException(409, "This is already being set up.") from error
            announce("requests.changed")
            return {"id": setup["id"], "agent": agent, "title": title, "soul": soul,
                    "description": description, "toolsets_off": roles.TOOLSETS_OFF,
                    "goal_turns": _LIMITS["goal_turns"] if slug else None,
                    "folder": str(projects.folder(home(), slug) if slug else roles.company(home()))}

        @router.post("/setups/{setup}/files")
        def files(setup: int) -> dict:
            row = find_setup(setup)
            if not projects.has_soul(home(), row["agent"], row["soul"]):
                raise HTTPException(409, f"Hermes did not create the agent '{row['agent']}' as asked.")
            try:
                projects.link_plugin(home(), row["agent"])
                (roles.company(home()) / "projects").mkdir(parents=True, exist_ok=True)
                if row["request"] is not None:
                    proposal = store.find_proposal(database(), row["request"])
                    if proposal is None:
                        raise HTTPException(409, "This proposal already has an answer.")
                    projects.create_folder(home(), row["slug"], proposal["brief"])
            except OSError as error:
                raise HTTPException(500, str(error)) from error
            return {"ok": True}

        @router.post("/setups/{setup}/finish")
        def finish(setup: int) -> dict:
            row = find_setup(setup)
            if row["slug"] and projects.read_brief(home(), row["slug"]) is None:
                raise HTTPException(409, "The project folder is missing.")
            try:
                approved = store.finish_setup(database(), setup)
            except (LookupError, sqlite3.IntegrityError) as error:
                raise HTTPException(409, str(error)) from error
            store.set_role_version(database(), row["agent"], roles.version(row["soul"]))
            announce("requests.changed")
            announce("projects.changed")
            return {"request": approved and _for_page(approved),
                    "start": _first_message(home(), store.find_agent(database(), row["agent"]),
                                            find_project(row["slug"]) if row["slug"] else None)}

        @router.post("/setups/{setup}/undo")
        def undo(setup: int) -> dict:
            """Remove what the setup made. While ``delete_agent`` names the agent, the page deletes it through
            Hermes and calls this again."""
            row = find_setup(setup)
            try:
                if row["slug"]:
                    projects.remove_new_folder(home(), row["slug"])
            except OSError as error:
                raise HTTPException(409, str(error)) from error
            if projects.agent_home(home(), row["agent"]).exists():
                if not projects.has_soul(home(), row["agent"], row["soul"]):
                    raise HTTPException(409, f"The agent '{row['agent']}' does not look like the one this setup made. "
                                             "Check it, and delete it in Hermes if you do not need it.")
                return {"delete_agent": row["agent"]}
            store.end_setup(database(), setup)
            announce("requests.changed")
            return {"delete_agent": None}

        return router


dashboard_backend = Backend()
