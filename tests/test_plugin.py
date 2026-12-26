"""The tool layer and the shared store, offline."""

import importlib.util
import json
import sqlite3
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from hermes_sdk import Plugin, ToolError
from hermes_sdk.testing import FakeServices, TestHost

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
CEO, MANAGER = registry.CEO, registry.PROJECT_MANAGER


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
        with TestHost(plugin, services=FakeServices(profile_home=self.home)) as host:
            result = host.call_tool(name, arguments or {})
        return {"error": result.message} if isinstance(result, ToolError) else result

    def last(self):
        return store.list_calls(self.path, 1)[0]

    def test_every_role_and_tool(self):
        may = {
            None: {"pm_ping"},
            CEO: {"pm_ping", "list_projects", "get_project", "list_roles"},
            MANAGER: {"pm_ping", "list_projects", "get_project"},
        }
        for role, allowed in may.items():
            if role:
                self.be(role, "alpha" if role == MANAGER else None)
            for entry in registry.TOOLS:
                arguments = {"project": "alpha"} if entry.name == "get_project" else {}
                with self.subTest(role=role, tool=entry.name):
                    refused = "error" in self.call(entry.name, arguments)
                    self.assertEqual(refused, entry.name not in allowed)
                    self.assertEqual(self.last()["outcome"], "refused" if refused else "ok")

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


if __name__ == "__main__":
    unittest.main()
