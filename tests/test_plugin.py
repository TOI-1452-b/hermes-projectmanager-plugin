"""The tool and the shared store, offline."""

import importlib.util
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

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
store = hub.store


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
