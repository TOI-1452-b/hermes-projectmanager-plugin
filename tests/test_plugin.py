"""The tool layer and the shared store, offline."""

import importlib.util
import json
import sqlite3
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from hermes_sdk import Plugin, ToolError, turn
from hermes_sdk.services import ClientInfo
from hermes_sdk.surface import PromptSession
from hermes_sdk.testing import FakeServices, FakeSession, TestHost

PACKAGE = Path(__file__).parent.parent / "pm-hub"


def load_package():
    spec = importlib.util.spec_from_file_location(
        "pm_hub_under_test", PACKAGE / "__init__.py", submodule_search_locations=[str(PACKAGE)]
    )
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


hub = load_package()
registry = hub.registry
store = registry.store
work = sys.modules[f"{hub.__name__}.dashboard.work"]
CEO, MANAGER, MODES = registry.CEO, registry.PROJECT_MANAGER, registry.MODES
ELSEWHERE = {"review_task", "request_employee", "hire_employee", "change_mode", "release_employee", "assign_task"}
QUESTION = {"kind": "approval", "subject": "May I send the offer?", "body": "It goes to the client today."}


def panel(**rows):
    """What ``hermes secrets <vault> status`` prints."""
    lines = [f"│   {label.replace('_', ' '):<20} {value:<40}│" for label, value in rows.items()]
    return "\n".join(["  1Password: applied 1 secret", "╭─ status ─╮", *lines, "╰──────────╯"])


class VaultTest(unittest.TestCase):
    """Reading what Hermes' own commands print. test_setup.py does the same with the real commands."""

    def judge(self, *given):
        found = registry.vault.judge(*given)
        return [found["installed"], found["connected"], found["read"]], found["detail"]

    def test_1password(self):
        ready = panel(Enabled="yes", Token_in_env="yes", op_binary="/x/op (2.44.0)")
        missing = panel(Enabled="no", Token_in_env="no", op_binary="not found")
        off = "1Password integration is disabled.  Run `hermes secrets onepassword setup` \nfirst.\n"
        self.assertEqual(self.judge("onepassword", missing, 1, off),
                         ([False] * 3, "1Password integration is disabled.  Run `hermes secrets onepassword setup` first."))
        row = "┃ Env var ┃ Action ┃\n│ TEST    │ {} │\n└───┘\n{}\n  This was a dry-run — more would follow"
        # Hermes ends with 0 in all of these.
        for sync, passed, said in (
                (row.format("would export", ""), True, ""), (row.format("would export (overrides)", ""), True, ""),
                (row.format("would export", "").replace("│", "|"), True, ""),
                (row.format("unresolved (see warnings)", "warning: op read failed"), False, "warning: op read failed"),
                (row.format("skip (already set)", ""), False, ""),
                ("No op:// references configured.  You would add one.", False, "No op:// references configured.  You would add one.")):
            with self.subTest(sync):
                self.assertEqual(self.judge("onepassword", ready, 0, sync), ([True, True, passed], said))
        self.assertEqual(self.judge("onepassword", "a crash", 1, "a crash"), ([False] * 3, "a crash"))

    def test_bitwarden(self):
        ready = panel(Enabled="yes", Token_validation="passed", bws_binary="/x/bws (1.0)")
        wrong = panel(Enabled="yes", Token_validation="failed", bws_binary="/x/bws (1.0)")
        absent = panel(Enabled="no", Token_validation="not checked (integration disabled)", bws_binary="not installed")
        self.assertEqual(self.judge("bitwarden", ready, 0, "No secrets in project."), ([True] * 3, ""))
        self.assertEqual(self.judge("bitwarden", wrong, 1, "Fetch failed: 400"), ([True, False, False], "Fetch failed: 400"))
        self.assertEqual(self.judge("bitwarden", absent, 1, "")[0], [False] * 3)

    def test_the_reply_to_the_vault_message_stays_open_in_the_chat(self):
        # The Webapp folds the reply to every text that starts like this (AGENT_MESSAGE_RE).
        self.assertNotRegex(registry.store.VAULT_MESSAGE, r"(?i)^\W*message from")

    def test_the_install_command_survives_a_redeploy(self):
        vault = registry.vault
        with patch.object(vault.platform, "machine", return_value="x86_64"):
            with patch.object(vault.platform, "system", return_value="Linux"):
                line = vault.install_op(Path("/data dir"))
                self.assertIn("_amd64_", line)
                # Both in Hermes' own folder and known to Hermes, so PATH does not matter.
                op = "'/data dir/plugin-data/pm-hub/bin/op'"
                self.assertIn(f"install -D -m 755 op {op}", line)
                self.assertTrue(line.endswith(f"config set secrets.onepassword.binary_path {op}"))
            with patch.object(vault.platform, "system", return_value="Darwin"):
                self.assertIsNone(vault.install_op(Path("/data dir")))


class StoreTest(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)

    def test_every_agent_uses_the_same_file(self):
        expected = self.root / "plugin-data" / "pm-hub" / "pm-hub.db"
        self.assertEqual(store.database(self.root), expected)
        self.assertEqual(store.database(self.root / "profiles" / "agent-a"), expected)

    def test_the_pings_of_an_older_database_are_dropped_and_the_rest_stays(self):
        path = store.database(self.root)
        store.add_project(path, "alpha", "Alpha")
        store.set_agent(path, "anna", MANAGER, "alpha")
        store.add_request(path, "anna", MANAGER, "alpha", "s1", "approval", "normal", "May I?", "B")
        everything = store.list_projects, store.list_agents, store.list_requests
        before = [read(path) for read in everything]
        with sqlite3.connect(path) as old:
            old.execute("CREATE TABLE pings (id INTEGER PRIMARY KEY AUTOINCREMENT, agent TEXT NOT NULL,"
                        " session_id TEXT NOT NULL, created_at INTEGER NOT NULL)")
            old.execute("INSERT INTO pings (agent, session_id, created_at) VALUES ('default', 's1', 1)")
        old.close()
        for _ in range(2):  # the second time there is nothing left to drop
            self.assertEqual([read(path) for read in everything], before)
        with sqlite3.connect(path) as raw:
            self.assertEqual(raw.execute("SELECT name FROM sqlite_master WHERE name = 'pings'").fetchall(), [])
        raw.close()

    def test_an_older_database_accepts_the_new_kinds_of_requests(self):
        for version, purposes in (("0.4", "('project', 'plan', 'result')"),
                                  ("0.5", "('project', 'plan', 'result', 'role')")):
            with self.subTest(version):
                self.update_from(self.root / version, purposes)

    def update_from(self, root, purposes):
        path = store.database(root)
        old = {**store._ADDED, "owner_requests": {"purpose": f"TEXT CHECK (purpose IN {purposes})"}}
        access = {"folder": "/x", "mode": "read"}
        ask = ("agent-a", CEO, None, "s1", "approval", "normal")
        with patch.object(store, "_ADDED", old), patch.object(store, "_allow_new_purposes", lambda connection: None):
            store.add_request(path, *ask, "New?", "B", "project", {"name": "N", "goal": "G", "brief": "B"})
            before = store.list_requests(path)
            with self.assertRaises(sqlite3.IntegrityError):
                store.add_request(path, *ask, "Access?", "B", "access", access)
        self.assertEqual(store.list_requests(path), before)
        self.assertEqual(store.find_proposal(path, 1)["name"], "N")
        row, _ = store.add_request(path, *ask, "Role?", "B", "role", {"role": "r", "data": {}})
        self.assertEqual(row["id"], 2)
        store.add_request(path, *ask, "Access?", "B", "access", access)
        with sqlite3.connect(path) as raw:
            self.assertEqual(raw.execute("PRAGMA foreign_key_check").fetchall(), [])
            self.assertEqual(raw.execute("SELECT count(*) FROM sqlite_master WHERE name LIKE '%_new'").fetchone(), (0,))
        raw.close()

    def test_a_database_from_version_0_3_gets_the_new_columns(self):
        path = store.database(self.root)
        path.parent.mkdir(parents=True)
        with patch.object(store, "_ADDED", {}):
            store.list_agents(path)
        with sqlite3.connect(path) as old:
            old.execute("INSERT INTO projects (slug, name, created_at) VALUES ('alpha', 'Alpha', 1)")
        old.close()
        self.assertEqual(store.list_projects(path)[0]["status"], "planning")

    def test_one_ceo_one_manager_per_project_and_only_real_projects(self):
        path = store.database(self.root)
        store.add_project(path, "alpha", "Alpha")
        store.set_agent(path, "boss", CEO)
        store.set_agent(path, "anna", MANAGER, "alpha")
        for wrong in [("boss-2", CEO, None), ("ben", MANAGER, "alpha"), ("ben", MANAGER, None),
                      ("ben", CEO, "alpha"), ("ben", MANAGER, "missing")]:
            with self.subTest(wrong), self.assertRaises(sqlite3.IntegrityError):
                store.set_agent(path, *wrong)
        self.assertEqual([a["agent"] for a in store.list_agents(path)], ["anna", "boss"])


class LayerTest(unittest.TestCase):
    """Who may call what, what they see, and what the log says."""

    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.home = folder.name
        self.path = store.database(self.home)
        self.call("list_projects")
        self.agent = self.last()["agent"]  # the name Hermes' stand-in services call with
        store.add_project(self.path, "alpha", "Alpha")
        store.add_project(self.path, "beta", "Beta")

    def be(self, role, project=None):
        """Give the calling agent this role."""
        store.set_agent(self.path, self.agent, role, project)

    def call(self, name, arguments=None, plugin=hub.plugin):
        with TestHost(plugin, services=FakeServices(profile_home=self.home, session_id="s1")) as host:
            result = host.call_tool(name, arguments or {})
        return {"error": result.message} if isinstance(result, ToolError) else result

    def last(self):
        return store.list_calls(self.path, 1)[0]

    def test_every_role_and_tool(self):
        may = {
            None: set(),
            CEO: {"list_projects", "get_project", "list_roles", "ask_owner", "propose_project", "update_brief",
                  "propose_role", "update_role", "start_vault_setup", "list_tasks", "review_task", "hire_employee",
                  "change_mode", "release_employee", "list_employees"},
            MANAGER: {"list_projects", "get_project", "ask_owner", "submit_plan", "report_status",
                      "submit_result", "request_access", "create_task", "update_task", "list_tasks", "review_task",
                      "request_employee", "list_employees", "assign_task"},
            **{mode: {"list_tasks", "update_task"} for mode in MODES},
            "released": set(),
        }
        role = {"description": "D", "folder": "project", "access": "read", "tools": [], "access_method": "M",
                "rules": ["R"], "text": "T"}
        examples = {
            "propose_role": {"name": "New", **role}, "update_role": {"role": "reviewer", **role},
            "request_access": {"path": self.home + "/workspace/company", "mode": "read", "reason": "R"},
            "start_vault_setup": {"provider": "bitwarden"},
            "get_project": {"project": "alpha"}, "ask_owner": QUESTION, "submit_plan": {"plan": "1."},
            "propose_project": {"name": "New", "goal": "G", "brief": "B"}, "report_status": {"summary": "Fine."},
            "update_brief": {"project": "alpha", "brief": "B"}, "submit_result": {"summary": "Done."},
            "create_task": {"title": "New", "description": "D"}, "update_task": {"task": 1, "status": "done"},
            "review_task": {"task": 1, "decision": "approve", "comment": "C"},
            "request_employee": {"job": "J", "reason": "R"}, "assign_task": {"task": 1, "employee": "nobody"},
            "hire_employee": {"project": "alpha", "name": "N", "job": "J", "mode": "reader"},
            "change_mode": {"employee": "nobody", "mode": "reader"}, "release_employee": {"employee": "nobody"},
        }
        registry.projects.create_folder(Path(self.home), "alpha", "Old")
        self.be(MANAGER, "alpha")
        self.call("submit_plan", {"plan": "0."})
        store.answer_request(self.path, 1, "approved")  # a result needs an approved plan
        store.add_task(self.path, "alpha", "First", "D", self.agent, "s1")
        self.be(CEO)
        self.call("propose_role", {"name": "Reviewer", **role})
        store.answer_request(self.path, 2, "approved")
        store.save_vault_check(self.path, "bitwarden", True)
        for role, allowed in may.items():
            if role is None:
                store.remove_agent(self.path, self.agent)
            else:
                self.be(role, None if role == CEO else "alpha")
            store.change_task(self.path, "alpha", 1, lambda row: {"status": "todo"})
            for entry in registry.TOOLS:
                if entry.name in ELSEWHERE and entry.name in allowed:
                    continue  # it needs another agent: see ReviewTest and test_employees.py
                arguments = {**examples.get(entry.name, {}), **({"status": "in_progress"} if entry.name == "update_task" and role in MODES else {})}
                with self.subTest(role=role, tool=entry.name):
                    refused = "error" in self.call(entry.name, arguments)
                    self.assertEqual(refused, entry.name not in allowed)
                    self.assertEqual(self.last()["outcome"], "refused" if refused else "ok")

    def test_without_a_vault_there_is_no_proposal(self):
        self.be(MANAGER, "alpha")
        self.assertNotIn("vault", self.call("list_projects"))
        self.be(CEO)
        wanted = {"name": "New", "goal": "G", "brief": "B"}
        self.assertIn("start_vault_setup", self.call("propose_project", wanted)["error"])
        self.assertIn("No vault", self.call("list_projects")["vault"])
        self.assertEqual(store.list_requests(self.path), [])
        self.assertEqual(self.call("start_vault_setup", {"provider": "onepassword"})["ok"], True)
        self.assertIn("error", self.call("propose_project", wanted))  # opening the window is not enough
        self.assertIsNone(store.save_vault_check(self.path, "onepassword", False))
        self.assertIn("error", self.call("propose_project", wanted))
        # The chat that asked hears about it, once.
        self.assertEqual(store.save_vault_check(self.path, "onepassword", True), {"agent": self.agent, "session_id": "s1"})
        self.assertIsNone(store.save_vault_check(self.path, "onepassword", True))
        self.assertNotIn("vault", self.call("list_projects"))
        store.save_vault_check(self.path, "bitwarden", False)  # trying the other one breaks nothing
        self.assertIn("request", self.call("propose_project", wanted))
        store.save_vault_check(self.path, "onepassword", False)
        self.assertIn("error", self.call("propose_project", wanted))

    def test_a_manager_calling_a_ceo_tool_is_refused_and_logged(self):
        self.be(MANAGER, "alpha")
        error = self.call("list_roles")["error"]
        self.assertIn("only for the CEO", error)
        row = self.last()
        self.assertEqual((row["agent"], row["role"], row["project"], row["tool"], row["outcome"], row["result"]),
                         (self.agent, MANAGER, "alpha", "list_roles", "refused", error))
        self.assertTrue(row["created_at"] and row["finished_at"])

    def test_a_manager_only_ever_sees_its_own_project(self):
        self.be(MANAGER, "alpha")
        self.assertEqual([p["project"] for p in self.call("list_projects")["projects"]], ["alpha"])
        self.assertEqual(self.call("get_project")["project"]["project"], "alpha")
        other = self.call("get_project", {"project": "beta"})
        self.assertEqual(set(other), {"error"})
        self.assertEqual(json.loads(self.last()["arguments"]), {"project": "beta"})
        # A project that exists and one that does not get the same answer.
        self.assertEqual(self.call("get_project", {"project": "missing"}), other)
        self.assertIn("error", self.call("get_project", {"project": ""}))

    def test_the_ceo_sees_every_project(self):
        self.be(CEO)
        self.assertEqual([p["project"] for p in self.call("list_projects")["projects"]], ["alpha", "beta"])
        self.assertEqual(self.call("get_project", {"project": "beta"})["project"]["name"], "Beta")
        self.assertIn("There is no project", self.call("get_project", {"project": "missing"})["error"])
        self.assertIn("Say which project", self.call("get_project")["error"])

    def test_a_manager_never_reaches_a_task_of_another_project(self):
        mine, _ = store.add_task(self.path, "alpha", "Mine", "D", self.agent, "s1")
        other, _ = store.add_task(self.path, "beta", "Secret", "D", "pm-beta", "s2")
        self.be(MANAGER, "alpha")
        self.assertEqual([t["title"] for t in self.call("list_tasks")["tasks"]], ["Mine"])
        self.assertEqual([t["title"] for t in self.call("list_tasks", {"project": "alpha"})["tasks"]], ["Mine"])
        self.assertEqual(set(self.call("list_tasks", {"project": "beta"})), {"error"})
        # One that exists and one that does not get the same answer.
        refused = [self.call("update_task", {"task": number, "status": "done", "note": "N"})["error"]
                   for number in (other["id"], 99)]
        self.assertEqual(refused[0].replace(str(other["id"]), "99"), refused[1])
        self.assertNotIn("Secret", refused[0])
        self.assertEqual({k: v for k, v in store.list_tasks(self.path, "beta")[0].items() if k in other},
                         other)
        self.assertIn("There is no task", self.call("review_task", {
            "task": other["id"], "decision": "approve", "comment": "C"})["error"])
        self.assertEqual(self.call("update_task", {"task": mine["id"], "status": "done"}), {"task": mine["id"], "status": "done"})
        # The CEO reads all of them and changes none.
        self.be(CEO)
        self.assertEqual([t["title"] for t in self.call("list_tasks")["tasks"]], ["Mine", "Secret"])
        self.assertEqual([t["title"] for t in self.call("list_tasks", {"project": "beta"})["tasks"]], ["Secret"])
        self.assertIn("error", self.call("list_tasks", {"project": "missing"}))
        for name, arguments in (("update_task", {"task": other["id"], "status": "done"}),
                                ("create_task", {"title": "T", "description": "D"})):
            self.assertIn("only for the Project Manager", self.call(name, arguments)["error"])

    def test_an_agent_cannot_name_itself_or_its_role(self):
        self.be(MANAGER, "alpha")
        for claim in ({"role": CEO}, {"agent": "boss"}, {"caller": "boss"}, {"ctx": {}}):
            with self.subTest(claim), TestHost(hub.plugin, services=FakeServices(profile_home=self.home)) as host:
                with self.assertRaises(TypeError):
                    host.call_tool("list_roles", claim)

    def test_a_new_role_applies_to_the_next_call(self):
        self.be(CEO)
        self.assertIn("roles", self.call("list_roles"))
        store.remove_agent(self.path, self.agent)
        self.assertIn("you have none", self.call("list_roles")["error"])

    def test_a_role_the_layer_does_not_know_may_do_nothing(self):
        self.be("intern", "alpha")
        self.assertIn("error", self.call("list_projects"))

    def test_a_new_tool_is_one_entry(self):
        def close_project(caller: registry.Caller, project: str, note: str = "") -> dict:
            """Close a project."""
            return {"closed": project, "note": note}

        plugin = Plugin()
        entry = registry.Entry(close_project, "Close a project", roles=frozenset({MANAGER}))
        registry.register(plugin, (*registry.TOOLS, entry))
        schema = plugin.tools[-1].schema
        self.assertEqual(schema["description"], "Close a project.")
        self.assertEqual((set(schema["parameters"]["properties"]), schema["parameters"]["required"]),
                         ({"project", "note"}, ["project"]))
        self.be(MANAGER, "alpha")
        self.assertEqual(self.call("close_project", {"project": "alpha"}, plugin), {"closed": "alpha", "note": ""})
        self.assertIn("error", self.call("close_project", {"project": "beta"}, plugin))
        self.be(CEO)
        self.assertIn("only for the Project Manager", self.call("close_project", {"project": "alpha"}, plugin)["error"])

    def test_a_crash_is_logged(self):
        def crash(caller: registry.Caller) -> dict:
            """Crash."""
            raise ValueError("broken")

        plugin = Plugin()
        registry.register(plugin, (registry.Entry(crash, "Crash", roles=None),))
        with self.assertRaises(ValueError):
            self.call("crash", plugin=plugin)
        self.assertEqual((self.last()["outcome"], self.last()["result"]), ("failed", "ValueError: broken"))

    def test_a_call_that_cannot_be_logged_does_not_run(self):
        self.be(MANAGER, "alpha")
        with patch.object(store, "start_call", side_effect=sqlite3.OperationalError("disk full")):
            with self.assertRaises(sqlite3.OperationalError):
                self.call("ask_owner", QUESTION)
        self.assertEqual(store.list_requests(self.path), [])


class RequestTest(unittest.TestCase):
    """A request to the owner, from the tool call to Done."""

    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.home = folder.name
        self.path = store.database(self.home)
        with self.host() as host:
            host.call_tool("list_projects", {})
        self.agent = store.list_calls(self.path)[0]["agent"]  # the name Hermes' stand-in services call with
        store.add_project(self.path, "alpha", "Alpha")
        store.set_agent(self.path, self.agent, MANAGER, "alpha")

    def host(self, session="s1", **facts):
        # "s1-later" is what Hermes calls the conversation "s1" after compressing it.
        lineage = {"s1-later": ("s1", "s1-later")}
        sessions = SimpleNamespace(lineage=lambda session_id: lineage.get(session_id, (session_id,)))
        services = FakeServices(profile_home=self.home, session=FakeSession(session, **facts), sessions=sessions)
        self.events = services.events
        return TestHost(hub.plugin, services=services)

    def ask(self, session="s1", **changes):
        with self.host(session) as host:
            result = host.call_tool("ask_owner", {**QUESTION, **changes})
        return {"error": result.message} if isinstance(result, ToolError) else result

    def turn(self, message, session="s1", end=None, client=ClientInfo(name="desktop"), **facts):
        """The agent gets a message and, unless `end` says otherwise, finishes the turn."""
        with self.host(session, turn_client=client, **facts) as host:
            added = host.fire_hook(turn.before_start, {
                "session_id": session, "user_message": message, "conversation_history": [], "is_first_turn": False})
            host.fire_hook(turn.end, {
                "session_id": session, "completed": True, "failed": False, "interrupted": False, **(end or {})})
        return next((answer for answer in added if answer), None)

    def row(self, number=1):
        return next(r for r in store.list_requests(self.path) if r["id"] == number)

    def test_a_request_keeps_who_asked_and_is_announced(self):
        self.assertEqual(self.ask(priority="high")["request"], 1)
        self.assertEqual(self.events.emitted, [("requests.changed", {"id": 1})])
        row = self.row()
        self.assertEqual([row[k] for k in ("agent", "role", "project", "project_name", "session_id", "status", "priority")],
                         [self.agent, MANAGER, "alpha", "Alpha", "s1", "needs_you", "high"])

    def test_a_failing_event_does_not_lose_the_request(self):
        with self.host() as host, patch.object(self.events, "emit", side_effect=RuntimeError("no event service")):
            host.call_tool("ask_owner", QUESTION)
        self.assertEqual(self.row()["subject"], QUESTION["subject"])

    def test_the_same_open_request_is_stored_once(self):
        self.assertEqual(self.ask()["request"], self.ask()["request"])
        self.assertEqual(self.ask(body="Something else.")["request"], 2)

    def test_bad_requests_are_refused(self):
        for wrong in ({"subject": " "}, {"body": ""}, {"subject": "x" * 161}):
            with self.subTest(wrong):
                self.assertIn("error", self.ask(**wrong))
        self.assertIn("error", self.ask(session=""))
        with self.host(delegated_child=True) as host:
            self.assertIn("subagent", host.call_tool("ask_owner", QUESTION).message)
        self.assertEqual(store.list_requests(self.path), [])

    def test_the_message_about_the_vault_is_no_answer_of_the_owner(self):
        self.ask()
        self.assertIsNone(self.turn(store.VAULT_MESSAGE))
        self.assertEqual(self.row()["status"], "needs_you")

    def test_the_order_of_the_list(self):
        for subject, priority in (("a", "normal"), ("b", "urgent"), ("c", "high"), ("d", "urgent"), ("e", "urgent")):
            self.ask(subject=subject, priority=priority)
        store.answer_request(self.path, 5, "approved")
        self.assertEqual([r["subject"] for r in store.list_requests(self.path)], ["b", "d", "c", "a", "e"])

    def test_an_approval_from_the_inbox_goes_to_the_agent_and_ends_done(self):
        self.ask()
        row = store.answer_request(self.path, 1, "approved")
        self.turn("Something from a job", client=None)
        self.assertEqual((self.row()["status"], self.row()["delivered_at"]), ("with_pm", None))
        self.assertIsNone(self.turn(store.answer_message(row), end={"completed": False, "interrupted": True}))
        self.assertEqual(self.row()["status"], "with_pm")
        self.assertTrue(self.row()["delivered_at"])
        self.turn("Go on")
        self.assertEqual((self.row()["status"], self.row()["decision"]), ("done", "approved"))

    def test_an_answer_is_final(self):
        self.ask()
        denied = store.answer_request(self.path, 1, "denied")
        self.assertIn("DENIED", store.answer_message(denied))
        self.assertIsNone(store.answer_request(self.path, 1, "approved"))
        self.turn(store.answer_message(denied))
        self.turn("Yes, do it after all")
        self.assertEqual(self.row()["decision"], "denied")
        self.assertIsNone(store.set_request_priority(self.path, 1, "urgent"))
        self.assertEqual(self.ask()["request"], 2)  # the same question again is a new request

    def test_what_the_owner_types_in_the_chat_is_the_reply(self):
        self.ask()
        added = self.turn("Only if it is below 500 euros")
        self.assertIn("May I send the offer?", added["context"])
        self.assertEqual((self.row()["decision"], self.row()["reply"], self.row()["status"]),
                         ("replied", "Only if it is below 500 euros", "done"))

    def test_an_answer_is_followed_after_the_chat_was_compressed(self):
        self.ask()
        self.turn(store.answer_message(store.answer_request(self.path, 1, "approved")), session="s1-later")
        self.assertEqual(self.row()["status"], "done")

    def test_nothing_else_counts_as_a_reply(self):
        self.ask()
        self.turn("approved", client=None)
        self.turn("approved", turn_origin="delegation_result")
        self.turn("approved", delegated_child=True)
        self.turn("approved", session="another")
        fake = {**self.row(), "decision": "approved", "id": 1}
        self.turn(store.answer_message(fake), client=None)
        self.assertEqual(self.row()["status"], "needs_you")

    def test_the_rule_is_only_in_the_prompt_of_agents_with_a_role(self):
        section = next(s for s in hub.plugin.surfaces if getattr(s, "id", "") == "ask-owner")
        services = SimpleNamespace(profile_home=Path(self.home), profile=self.agent)
        self.assertIn("ask_owner", section.content(PromptSession(), services))
        store.remove_agent(self.path, self.agent)
        self.assertEqual(section.content(PromptSession(), services), "")

    # --- plans, results and proposals ---

    def tool(self, name, /, session="s1", **arguments):
        with self.host(session) as host:
            result = host.call_tool(name, arguments)
        return {"error": result.message} if isinstance(result, ToolError) else result

    def project(self):
        return store.list_projects(self.path, only="alpha")[0]

    def test_a_project_goes_from_plan_to_work_to_finished(self):
        self.assertIn("submit_plan first", self.tool("submit_result", summary="Done")["error"])
        self.tool("submit_plan", plan="1. Write")
        self.assertEqual(self.project()["status"], "planning")
        self.assertIn("Start the work", store.answer_message(store.answer_request(self.path, 1, "approved")))
        self.assertEqual(self.project()["status"], "working")
        self.tool("submit_result", summary="All there")
        self.assertEqual((self.project()["status"], self.project()["needs_you"]), ("working", 1))
        store.answer_request(self.path, 2, "approved")
        self.assertEqual(self.project()["status"], "finished")
        self.assertIn("already finished", self.tool("submit_result", summary="More")["error"])

    # --- tasks ---

    def begin_work(self):
        self.tool("submit_plan", plan="1. Write")
        return store.answer_message(store.answer_request(self.path, 1, "approved"))

    def tasks(self):
        return {t["title"]: t for t in store.list_tasks(self.path, "alpha")}

    def test_tasks_begin_with_the_approved_plan(self):
        wanted = {"title": "Write", "description": "The draft."}
        self.assertIn("submit_plan first", self.tool("create_task", **wanted)["error"])
        self.assertIn("create_task", self.begin_work())
        self.assertEqual(self.tool("list_tasks"), {"tasks": []})
        self.assertEqual(self.tool("create_task", **wanted), {"task": 1, "status": "todo"})
        self.assertEqual(self.events.emitted, [("projects.changed", {"project": "alpha"})])
        self.assertEqual(self.tool("create_task", **wanted)["task"], 1)  # a repeated turn makes no copy
        self.assertEqual(self.events.emitted, [])
        self.tool("create_task", title="Check", description="Read it again.")
        self.assertEqual([t["title"] for t in self.tool("list_tasks")["tasks"]], ["Write", "Check"])
        for wrong in ({"title": " "}, {"description": ""}, {"title": "x" * 121}, {"description": "x" * 1001}):
            with self.subTest(wrong):
                self.assertIn("error", self.tool("create_task", **{**wanted, **wrong}))
        self.tool("update_task", session="s2", task=1, status="in_progress", note="Started")
        self.tool("update_task", session="", task=1, status="done", note="Saved")
        row = self.tasks()["Write"]
        self.assertEqual([(n["status"], n["note"]) for n in row["notes"]], [("in_progress", "Started"), ("done", "Saved")])
        self.assertEqual((row["status"], row["session_id"], row["agent"]), ("done", "s2", self.agent))
        self.assertEqual(self.tool("create_task", **wanted)["task"], 3)  # the first one is done
        self.assertEqual(self.project()["tasks_changed_at"], max(t["updated_at"] for t in store.list_tasks(self.path)))
        store.archive_project(self.path, "alpha", True)
        self.assertIn("archived", self.tool("update_task", task=3, status="done")["error"])
        self.assertEqual(len(self.tool("list_tasks")["tasks"]), 3)

    def test_a_waiting_task_is_linked_to_its_request_until_the_answer(self):
        self.begin_work()
        for title in ("Send", "Print"):
            self.tool("create_task", title=title, description="D")
        self.assertIn("Send the request first", self.tool("update_task", task=1, status="waiting")["error"])
        self.assertEqual(self.tasks()["Send"]["status"], "todo")
        first, second = self.ask()["request"], self.ask(subject="Which paper?", kind="information")["request"]
        self.assertEqual(self.tool("update_task", task=2, status="waiting")["request"], second)
        self.assertEqual(self.tool("update_task", task=1, status="waiting", request=first)["request"], first)
        self.assertIn("error", self.tool("update_task", task=1, status="waiting", request=1))  # it has its answer
        self.assertEqual([t["waits_for_request"] for t in self.tool("list_tasks")["tasks"]], [first, second])
        self.assertEqual(self.tasks()["Send"]["request_status"], "needs_you")
        store.answer_request(self.path, first, "denied")
        self.assertEqual([(t["status"], t["request"], t["request_status"]) for t in self.tasks().values()],
                         [("in_progress", first, "with_pm"), ("waiting", second, "needs_you")])
        self.turn("Recycled paper")  # a reply in the chat counts too
        self.assertEqual(self.tasks()["Print"]["status"], "in_progress")

    def test_a_waiting_task_follows_a_newer_result_and_ends_with_it(self):
        self.begin_work()
        self.tool("create_task", title="Hand in", description="D")
        self.tool("submit_result", summary="Done")
        self.tool("update_task", task=1, status="waiting")
        newer = self.tool("submit_result", summary="Done, with a list")["request"]
        self.assertEqual((self.tasks()["Hand in"]["status"], self.tasks()["Hand in"]["request"]), ("waiting", newer))
        store.answer_request(self.path, newer, "approved")
        self.assertEqual(self.tasks()["Hand in"]["status"], "done")

    def test_deleting_the_requests_or_the_project_leaves_no_broken_task(self):
        self.begin_work()
        self.tool("create_task", title="Send", description="D")
        self.ask()
        self.tool("update_task", task=1, status="waiting")
        with store._open(self.path) as connection:
            connection.execute("DELETE FROM work")
            connection.execute("DELETE FROM owner_requests")
        self.assertIsNone(self.tasks()["Send"]["request"])
        with store._open(self.path) as connection:
            connection.execute("DELETE FROM tasks WHERE project = 'alpha'")
        self.assertEqual(self.tasks(), {})

    def test_a_denied_plan_brings_the_comment_back_and_changes_nothing(self):
        self.tool("submit_plan", plan="1. Write")
        message = store.answer_message(store.answer_request(self.path, 1, "denied", "Shorter, please"))
        self.assertIn("Shorter, please", message)
        self.assertIn("do not start", message)
        self.assertEqual(self.project()["status"], "planning")
        self.turn(message)
        self.assertEqual(self.row()["status"], "done")

    def test_a_new_plan_replaces_the_waiting_one(self):
        self.tool("submit_plan", plan="1. Write")
        self.tool("submit_plan", plan="1. Write less", session="s2")
        self.assertEqual([(r["id"], r["status"]) for r in store.list_requests(self.path)], [(2, "needs_you"), (1, "done")])

    def test_a_yes_in_the_chat_does_not_approve_a_plan(self):
        self.tool("submit_plan", plan="1. Write")
        added = self.turn("Yes, go")
        self.assertIn("press Approve in the Company · Inbox", added["context"])
        self.assertEqual((self.row()["status"], self.project()["status"]), ("needs_you", "planning"))

    def test_an_archived_project_can_only_be_read(self):
        store.archive_project(self.path, "alpha", True)
        for name, arguments in (("submit_plan", {"plan": "1."}), ("report_status", {"summary": "Fine"}), ("ask_owner", QUESTION)):
            with self.subTest(name):
                self.assertIn("archived", self.tool(name, **arguments)["error"])
        self.assertTrue(self.tool("get_project")["project"]["archived"])
        store.archive_project(self.path, "alpha", False)
        self.assertEqual(self.tool("report_status", summary="Fine"), {"ok": True})

    def test_a_proposal_creates_nothing_and_needs_the_setup(self):
        store.set_agent(self.path, self.agent, CEO)
        store.save_vault_check(self.path, "bitwarden", True)
        wanted = {"name": "Beta", "goal": "Grow", "brief": "# Goal"}
        self.assertIn("already a project", self.tool("propose_project", **{**wanted, "name": "ALPHA"})["error"])
        self.tool("propose_project", **wanted)
        self.assertEqual(len(store.list_projects(self.path)), 1)
        self.assertIsNone(store.answer_request(self.path, 1, "approved"))
        setup = store.begin_setup(self.path, 1, "beta", "pm-beta", "soul")
        self.assertIsNone(store.answer_request(self.path, 1, "denied"))
        self.assertIn("being set up", self.tool("propose_project", **{**wanted, "brief": "Other"})["error"])
        with self.assertRaises(sqlite3.IntegrityError):
            store.begin_setup(self.path, 1, "beta-2", "pm-beta-2", "soul")
        self.assertEqual(store.finish_setup(self.path, setup["id"])["decision"], "approved")
        self.assertEqual(store.find_agent(self.path, "pm-beta")["project"], "beta")
        with self.assertRaises(LookupError):
            store.finish_setup(self.path, setup["id"])

    def test_a_setup_is_saved_completely_or_not_at_all(self):
        store.set_agent(self.path, self.agent, CEO)
        store.save_vault_check(self.path, "bitwarden", True)
        self.tool("propose_project", name="Beta", goal="Grow", brief="B")
        setup = store.begin_setup(self.path, 1, "beta", self.agent, "soul")  # this agent already has a role
        with self.assertRaises(sqlite3.IntegrityError):
            store.finish_setup(self.path, setup["id"])
        self.assertEqual([p["project"] for p in store.list_projects(self.path)], ["alpha"])
        self.assertEqual((self.row()["status"], len(store.list_setups(self.path))), ("needs_you", 1))


class ReviewTest(unittest.TestCase):
    """The work of another agent: its Project Manager reviews it, and the CEO decides when they do not agree."""

    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.home = Path(folder.name)
        self.path = store.database(self.home)
        for slug in ("alpha", "beta"):
            store.add_project(self.path, slug, slug.title())
        store.set_agent(self.path, "boss", CEO)
        store.set_agent(self.path, "pm", MANAGER, "alpha")
        store.set_agent(self.path, "dev", "developer", "alpha")
        store.set_agent(self.path, "dev-2", "developer", "alpha")
        store.set_agent_chat(self.path, "boss", "s-boss", True)
        store.set_agent_chat(self.path, "pm", "s-pm", True)
        # Hiring comes later: here the role and the task are given directly.
        data = {"name": "Developer", "description": "D", "folder": "project", "access": "read-write", "access_method": "M",
                "rules": ["R"], "text": "T", "tools": ["ask_owner", "list_tasks", "update_task"]}
        with store._open(self.path) as connection:
            connection.execute("INSERT INTO roles (role, data, changed_at) VALUES ('developer', ?, 1)", (json.dumps(data),))
        store.add_task(self.path, "alpha", "Build", "D", "dev", "s-dev")

    def as_(self, agent, name, **arguments):
        services = FakeServices(profile_home=self.home, profile=agent, session_id=f"s-{agent}")
        with TestHost(hub.plugin, services=services) as host:
            result = host.call_tool(name, arguments)
        return {"error": result.message} if isinstance(result, ToolError) else result

    def task(self):
        return store.list_tasks(self.path)[0]

    def hears(self, agent):
        with TestHost(hub.plugin, services=FakeServices(profile_home=self.home, profile=agent, session_id="x")) as host:
            added = host.fire_hook(turn.before_start, {
                "session_id": "x", "user_message": "Hi", "conversation_history": [], "is_first_turn": False})
        return next((a["context"] for a in added if a), "")

    def wakes(self):
        return [(w["agent"], w["session_id"]) for w in store.list_wakes(self.path, 0)]

    def review(self, agent, decision, comment="Because."):
        return self.as_(agent, "review_task", task=1, decision=decision, comment=comment)

    def hand_in(self):
        return self.as_("dev", "update_task", task=1, status="in_review", note="Ready")

    def test_an_agent_cannot_finish_its_own_task_when_there_is_a_reviewer(self):
        self.as_("dev", "update_task", task=1, status="in_progress")
        self.assertIn("in_review", self.as_("dev", "update_task", task=1, status="done")["error"])
        self.assertIn("only for", self.review("dev", "approve")["error"])
        self.assertEqual(self.hand_in()["status"], "in_review")
        for status in ("in_progress", "done"):  # it cannot take it out of the review
            self.assertIn("error", self.as_("dev", "update_task", task=1, status=status))
        self.assertIn("review_task", self.as_("pm", "update_task", task=1, status="done")["error"])
        self.assertIn("error", self.as_("dev-2", "update_task", task=1, status="in_progress"))
        self.assertEqual(self.task()["status"], "in_review")
        self.assertEqual(self.wakes(), [("pm", "s-pm")])
        self.assertIn('"Build" of dev is ready for your review', self.hears("pm"))
        self.assertEqual((self.hears("pm"), self.wakes()), ("", []))

    def test_an_approval_ends_the_task_and_only_informs_the_ceo(self):
        self.hand_in()
        self.hears("pm")
        self.assertEqual(self.review("pm", "approve", "Good.")["status"], "done")
        self.assertEqual((store.list_requests(self.path), self.wakes()), ([], []))
        self.assertIn("only information", self.hears("boss"))
        self.assertEqual([(r["by"], r["decision"], r["comment"]) for r in self.task()["reviews"]], [("pm", "approve", "Good.")])
        self.assertIn("not in review", self.review("pm", "send_back")["error"])
        self.assertIn("error", self.as_("dev", "update_task", task=1, status="in_progress"))

    def test_the_third_time_it_goes_to_the_ceo(self):
        for times in (1, 2):
            self.hand_in()
            self.assertEqual(self.review("pm", "send_back", f"Fix {times}"),
                             {"task": 1, "status": "in_progress", "sent_back": times})
            self.assertIn(("dev", "s-dev"), self.wakes())
            self.assertIn(f"Fix {times}", self.hears("dev"))
        self.hand_in()
        self.hears("pm")
        self.assertIn("waits for the CEO", self.review("pm", "send_back", "Still wrong")["next"])
        self.assertEqual([self.task()[k] for k in ("status", "with_ceo", "sent_back")], ["in_review", True, 2])
        self.assertEqual((self.hears("dev"), self.wakes()), ("", [("boss", "s-boss")]))
        self.assertIn("Still wrong", self.hears("boss"))
        self.assertTrue(self.as_("boss", "list_tasks")["tasks"][0]["waits_for_ceo"])
        self.assertIn("waits for the CEO", self.review("pm", "approve")["error"])
        self.assertEqual(self.review("boss", "send_back", "Do it like this")["status"], "in_progress")
        self.assertIn("Do it like this", self.hears("dev"))
        self.assertIn("The CEO sent", self.hears("pm"))
        self.assertFalse(self.task()["with_ceo"])

    def test_the_ceo_asks_the_owner_and_then_decides(self):
        self.hand_in()
        self.assertIn("does not wait for you", self.review("boss", "approve")["error"])
        self.assertIn("error", self.as_("boss", "ask_owner", **QUESTION, task=1))
        self.assertEqual(store.list_requests(self.path), [])
        self.review("pm", "ask_ceo", "Is this in scope?")
        self.assertIn("error", self.as_("pm", "ask_owner", **QUESTION, task=1))
        self.assertIn("error", self.review("boss", "ask_ceo"))
        request = self.as_("boss", "ask_owner", **QUESTION, task=1)["request"]
        self.assertEqual([self.task()[k] for k in ("status", "request", "request_status", "request_project")],
                         ["waiting", request, "needs_you", None])
        self.assertIn("waits for the owner", self.review("boss", "approve")["error"])
        store.answer_request(self.path, request, "approved")
        self.assertEqual((self.task()["status"], self.task()["with_ceo"]), ("in_review", True))
        self.assertEqual(self.review("boss", "approve")["status"], "done")
        self.assertIn("The CEO approved", self.hears("pm"))

    def test_nobody_reviews_the_own_work(self):
        store.add_task(self.path, "alpha", "Plan", "D", "pm", "s-pm")
        self.assertIn("Nobody reviews", self.as_("pm", "update_task", task=2, status="in_review")["error"])
        self.assertIn("Nobody reviews", self.as_("pm", "review_task", task=2, decision="approve", comment="C")["error"])
        self.assertEqual(self.as_("pm", "update_task", task=2, status="done")["status"], "done")
        # Without a Project Manager there is no reviewer.
        store.remove_agent(self.path, "pm")
        self.assertEqual(self.as_("dev", "update_task", task=1, status="done")["status"], "done")

    def test_the_agent_can_wait_for_the_owner_itself(self):
        self.as_("dev", "ask_owner", **QUESTION)
        self.as_("dev", "update_task", task=1, status="waiting")
        store.answer_request(self.path, 1, "approved")
        self.assertEqual(self.task()["status"], "in_progress")

    def test_news_do_not_answer_a_request_and_an_archived_project_wakes_nobody(self):
        self.as_("pm", "ask_owner", **QUESTION)
        self.hand_in()
        with TestHost(hub.plugin, services=FakeServices(
                profile_home=self.home, profile="pm", session=FakeSession("s-pm", turn_client=ClientInfo(name="desktop")))) as host:
            host.fire_hook(turn.before_start, {"session_id": "s-pm", "user_message": store.NEWS_MESSAGE,
                                               "conversation_history": [], "is_first_turn": False})
        self.assertEqual(store.list_requests(self.path)[0]["status"], "needs_you")
        self.review("pm", "ask_ceo")
        store.archive_project(self.path, "alpha", True)
        self.assertEqual(self.wakes(), [])
        self.assertIn("archived", self.review("boss", "approve")["error"])


class WorkStateTest(unittest.TestCase):
    """What the owner sees, from the notes about the work."""

    LIMITS = {"goal_turns": 10, "stalled_after_minutes": 30}
    NOW, MINUTE = 100_000_000, 60_000

    def state(self, minutes_ago=0, started=0, **changes):
        row = {"status": "working", "running": 0, "turns": 1, "verdict": "continue", "reason": "", "wait_until": None,
               "waiting": 0, "recoveries": 0, "last_activity": self.NOW - minutes_ago * self.MINUTE, **changes}
        found = work.state(row, self.LIMITS, started, self.NOW)
        return "restart" if found["restart"] else found["state"]

    def test_each_state(self):
        after = self.NOW - self.MINUTE  # a restart one minute ago
        for expected, about in (
            ("done", {"status": "finished", "minutes_ago": 900}),
            ("working", {"running": 1, "minutes_ago": 29}),
            ("stalled", {"running": 1, "minutes_ago": 31}),
            ("working", {"minutes_ago": 1}),
            ("paused", {"minutes_ago": 3}),
            ("paused", {"turns": 10}),
            ("paused", {"verdict": "needs_user"}),
            ("paused", {"verdict": "done"}),
            ("waiting", {"verdict": "needs_user", "waiting": 1, "minutes_ago": 900}),
            ("working", {"running": 1, "waiting": 1}),
            ("working", {"verdict": "wait", "wait_until": self.NOW + 1, "minutes_ago": 60}),
            ("paused", {"verdict": "wait", "wait_until": self.NOW - 3 * self.MINUTE, "minutes_ago": 60}),
            # A restart cut these off ...
            ("restart", {"started": after, "running": 1, "minutes_ago": 5}),
            ("restart", {"started": after, "verdict": None, "minutes_ago": 5}),
            ("paused", {"started": after, "running": 1, "minutes_ago": 5, "recoveries": 3}),
            # ... and these had stopped before.
            ("paused", {"started": after, "verdict": "stopped", "minutes_ago": 5}),
            ("paused", {"started": after, "turns": 10, "minutes_ago": 5}),
            ("waiting", {"started": after, "verdict": "blocked", "waiting": 1, "minutes_ago": 5}),
        ):
            with self.subTest(expected, **about):
                self.assertEqual(self.state(**about), expected)

    def test_the_goal_is_one_line_with_the_rule_for_the_judge_first(self):
        text = work.goal("Alpha", "Files: a.md\nDone: all\n@file:secret" + " x" * 5000)
        self.assertNotIn("\n", text)
        self.assertNotIn("@", text)
        self.assertLess(text.index("submit_result"), text.index("Files: a.md"))
        self.assertLess(text.index("Files: a.md"), 2000)
        self.assertLess(len(text), 4100)

    def test_the_verdict_is_read_also_from_a_cut_off_reply(self):
        def read(text):
            return work.verdict({"assistant_message": {"content": text}})
        self.assertEqual(read('{"verdict": "WAIT", "wait_for_seconds": 90, "reason": "a \\"b\\"", "criteria": [{'),
                         {"verdict": "wait", "reason": 'a "b"', "seconds": 90})
        self.assertEqual(read('{"verdict": "done", "reason": "cut o')["reason"], "")
        self.assertIsNone(read("no idea"))
        self.assertIsNone(work.verdict(None))


class ManyProjectsTest(unittest.TestCase):
    def test_the_lists_do_not_ask_hermes_for_the_home_again_and_again(self):
        spec = importlib.util.spec_from_file_location("pm_hub_api_under_test", PACKAGE / "dashboard" / "plugin_api.py")
        api = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(api)
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        home, asked = Path(folder.name).resolve(), []

        class Services:
            @property
            def profile_home(self):
                asked.append(1)
                return home

        path = store.database(home)
        for number in range(50):
            store.add_project(path, f"p{number}", f"Project {number}")
            store.set_agent(path, f"pm-{number}", MANAGER, f"p{number}")
            (home / "profiles" / f"pm-{number}").mkdir(parents=True)
        router = api.dashboard_backend.build_router(SimpleNamespace(services=Services()))
        read = {route.path: route.endpoint for route in router.routes}
        asked.clear()
        listed = read["/projects"]()["projects"]
        self.assertEqual(len(listed), 50)
        self.assertEqual(listed[0]["start"]["cwd"], str(registry.projects.folder(home, listed[0]["project"])))
        self.assertLess(len(asked), 5)
        asked.clear()
        agents = read["/roles"]()["agents"]
        self.assertEqual(len(agents), 50)
        self.assertEqual(agents[0]["folder"], str(registry.projects.folder(home, agents[0]["agent"].replace("pm-", "p"))))
        self.assertLess(len(asked), 5)
        # An agent that was deleted in Hermes cannot get new rules, so the page must not try it on every load.
        (home / "profiles" / "pm-7").rmdir()
        (home / "profiles" / ".deleted").mkdir()
        (home / "profiles" / ".deleted" / "pm-8").write_text("deleted")
        store.set_agent(path, "default", CEO)
        left = {agent["agent"] for agent in read["/roles"]()["agents"]}
        self.assertEqual(left, {"default", *(f"pm-{number}" for number in range(50) if number not in (7, 8))})


class ProjectFolderTest(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.home = Path(folder.name).resolve()
        self.files = registry.projects

    def test_the_plugin_makes_the_short_name(self):
        for name, short in {"Test Project": "test-project", "Größe & Maß!": "grosse-mass", "../../etc": "etc",
                            "日本": "project", "x" * 60: "x" * 40}.items():
            with self.subTest(name):
                self.assertEqual(self.files.short_name(name), short)
        self.assertEqual(self.files.free_name("a", {"a", "a-2"}.__contains__), "a-3")

    def test_a_folder_is_never_taken_over_and_only_a_new_one_is_removed(self):
        self.files.create_folder(self.home, "alpha", "Brief")
        with self.assertRaises(FileExistsError):
            self.files.create_folder(self.home, "alpha", "Other")
        work = self.files.folder(self.home, "alpha") / "work.md"
        work.write_text("Work")
        with self.assertRaises(OSError):
            self.files.remove_new_folder(self.home, "alpha")
        self.assertTrue(work.exists())
        work.unlink()
        self.files.remove_new_folder(self.home, "alpha")
        self.assertFalse(self.files.folder(self.home, "alpha").exists())

    def test_files_never_lead_outside_the_folder(self):
        (self.home / "secret.txt").write_text("secret")
        self.files.create_folder(self.home, "alpha", "Brief")
        base = self.files.folder(self.home, "alpha")
        (base / "link.txt").symlink_to(self.home / "secret.txt")
        (base / "links").symlink_to(self.home)
        (base / "photo.bin").write_bytes(b"\0\1")
        self.assertEqual([f["path"] for f in self.files.list_files(self.home, "alpha")["files"]], ["brief.md", "photo.bin"])
        self.assertIsNone(self.files.read_file(self.home, "alpha", "photo.bin")["text"])
        for name in ("link.txt", "links/secret.txt", "../../../../secret.txt", str(self.home / "secret.txt"), "."):
            with self.subTest(name), self.assertRaises(FileNotFoundError):
                self.files.read_file(self.home, "alpha", name)


if __name__ == "__main__":
    unittest.main()
