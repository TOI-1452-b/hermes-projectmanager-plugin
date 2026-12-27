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
CEO, MANAGER = registry.CEO, registry.PROJECT_MANAGER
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

    def test_rows_come_back_newest_first(self):
        path = store.database(self.root)
        store.add_ping(path, "default", "s1")
        newest = store.add_ping(path, "agent-a", "s2")
        rows = store.list_pings(path)
        self.assertEqual([row["agent"] for row in rows], ["agent-a", "default"])
        self.assertEqual(rows[0], newest)

    def test_reading_before_the_first_ping_creates_nothing(self):
        path = store.database(self.root)
        self.assertEqual(store.list_pings(path), [])
        self.assertFalse(path.parent.exists())

    def test_a_database_from_version_0_1_keeps_its_pings(self):
        path = store.database(self.root)
        path.parent.mkdir(parents=True)
        with sqlite3.connect(path) as old:
            old.execute("CREATE TABLE pings (id INTEGER PRIMARY KEY AUTOINCREMENT, agent TEXT NOT NULL,"
                        " session_id TEXT NOT NULL, created_at INTEGER NOT NULL)")
            old.execute("INSERT INTO pings (agent, session_id, created_at) VALUES ('default', 's1', 1)")
        old.close()
        store.add_project(path, "alpha", "Alpha")
        self.assertEqual(len(store.list_pings(path)), 1)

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
        self.call("pm_ping")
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
            None: {"pm_ping"},
            CEO: {"pm_ping", "list_projects", "get_project", "list_roles", "ask_owner", "propose_project", "update_brief",
                  "propose_role", "update_role", "start_vault_setup"},
            MANAGER: {"pm_ping", "list_projects", "get_project", "ask_owner", "submit_plan", "report_status",
                      "submit_result", "request_access"},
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
        }
        registry.projects.create_folder(Path(self.home), "alpha", "Old")
        self.be(MANAGER, "alpha")
        self.call("submit_plan", {"plan": "0."})
        store.answer_request(self.path, 1, "approved")  # a result needs an approved plan
        self.be(CEO)
        self.call("propose_role", {"name": "Reviewer", **role})
        store.answer_request(self.path, 2, "approved")
        store.save_vault_check(self.path, "bitwarden", True)
        for role, allowed in may.items():
            if role is None:
                store.remove_agent(self.path, self.agent)
            else:
                self.be(role, "alpha" if role == MANAGER else None)
            for entry in registry.TOOLS:
                arguments = examples.get(entry.name, {})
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
        with patch.object(store, "start_call", side_effect=sqlite3.OperationalError("disk full")):
            with self.assertRaises(sqlite3.OperationalError):
                self.call("pm_ping")
        self.assertEqual(len(store.list_pings(self.path)), 1)  # only the one from setUp


class ToolTest(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.home = folder.name
        self.services = FakeServices(profile_home=self.home)
        self.events = self.services.events

    def ping(self):
        with TestHost(hub.plugin, services=self.services) as host:
            host.call_tool("pm_ping", {})
        return store.list_pings(store.database(self.home))

    def test_a_ping_is_stored_and_announced(self):
        rows = self.ping()
        self.assertEqual(len(rows), 1)
        self.assertEqual(self.events.emitted, [("ping.added", {"id": rows[0]["id"]})])

    def test_a_failing_event_does_not_lose_the_ping(self):
        with patch.object(self.events, "emit", side_effect=RuntimeError("no event service")):
            self.assertEqual(len(self.ping()), 1)


class RequestTest(unittest.TestCase):
    """A request to the owner, from the tool call to Done."""

    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.home = folder.name
        self.path = store.database(self.home)
        with self.host() as host:
            host.call_tool("pm_ping", {})
        self.agent = store.list_pings(self.path)[0]["agent"]  # the name Hermes' stand-in services call with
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
        return added[0]

    def row(self, number=1):
        return next(r for r in store.list_requests(self.path) if r["id"] == number)

    def test_a_request_keeps_who_asked_and_is_announced(self):
        self.assertEqual(self.ask(priority="high")["request"], 1)
        self.assertEqual(self.events.emitted, [("requests.changed", {"id": 1})])
        row = self.row()
        self.assertEqual([row[k] for k in ("agent", "role", "project", "project_name", "session_id", "status", "priority")],
                         [self.agent, MANAGER, "alpha", "Alpha", "s1", "needs_you", "high"])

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
        self.assertIn("press Approve in the CEO Inbox", added["context"])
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
