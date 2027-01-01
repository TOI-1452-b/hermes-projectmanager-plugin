"""The way of the ticket on a real gateway: the CEO hires with Hermes' own commands, and an employee works.

The owner's page is played call by call. Nobody restarts the gateway.
"""

import json
import sqlite3
import time
import unittest
from unittest.mock import patch

import test_gateway as g
import test_plugin
from test_gateway import HOME, FakeModel, ask, ask_all, store

API = "/api/plugins/pm-hub"
PROJECTS = HOME / "workspace" / "company" / "projects"


class HiringTest(g.Gateway):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.path = store.database(HOME)
        for slug in ("alpha", "beta"):
            store.add_project(cls.path, slug, slug.title())
            (PROJECTS / slug / "work").mkdir(parents=True)
            (PROJECTS / slug / "brief.md").write_text(f"The brief of {slug}")
        with store._open(cls.path) as db:
            db.execute("UPDATE projects SET status = 'working'")
        store.set_agent(cls.path, "default", "ceo")
        store.set_agent(cls.path, "second", "project-manager", "alpha")
        store.save_vault_check(cls.path, "bitwarden", True)

    def say(self, agent, text, session=None):
        """A message in the agent's chat, from a page that does not stay open."""
        page = g.Page(self.port)
        session = session or page.call("session.create", {"profile": agent})["stored_session_id"]
        page.send(session, agent, text, f"t{time.time_ns()}")
        page.close()
        return session

    def tool(self, agent, name, seconds=20, session=None, /, **arguments):
        """The agent calls one of our tools in its chat. Gives the outcome and the result."""
        before = {call["id"] for call in store.list_calls(self.path)}
        self.say(agent, ask(name, arguments), session)
        deadline = time.monotonic() + seconds
        while True:
            for call in store.list_calls(self.path):
                if call["id"] not in before and (call["agent"], call["tool"]) == (agent, name) and call["outcome"] != "started":
                    return call["outcome"], call["result"]
            self.assertLess(time.monotonic(), deadline, f"{agent} never called {name}")
            time.sleep(0.2)

    def wakes(self):
        return self.get(f"{API}/requests")[1]["wakes"]

    def wake(self, agent):
        """What a page does for an agent that has to act on news."""
        row = self.until(lambda: next((w for w in self.wakes() if w["agent"] == agent), None), f"{agent} is not started")
        page = g.Page(self.port)
        session = row["session_id"]
        if row["first"]:
            session = page.call("session.create", {"profile": agent, **row["first"]})["stored_session_id"]
            self.assertEqual(self.get(f"{API}/agents/{agent}/chat", body={"session_id": session, "started": False})[0], 200)
            # A second window is refused.
            self.assertEqual(self.get(f"{API}/agents/{agent}/chat", body={"session_id": "other", "started": False})[0], 409)
        page.send(session, agent, row["message"], row["submission_id"])
        if row["first"]:
            self.assertEqual(self.get(f"{API}/agents/{agent}/chat", body={"session_id": session, "started": True})[0], 200)
        page.close()
        self.until(lambda: agent not in [w["agent"] for w in self.wakes()], f"{agent} never heard the news")
        return session

    def until(self, condition, what):
        deadline = time.monotonic() + 45  # news wait 15 seconds before a page starts somebody
        while not (found := condition()):
            self.assertLess(time.monotonic(), deadline, what)
            time.sleep(0.3)
        return found

    def test_a_project_runs_with_an_employee_and_the_owner_is_asked_nothing(self):
        for agent in ("default", "second"):
            store.set_agent_chat(self.path, agent, self.say(agent, "Hello"), True)
        self.assertEqual(self.tool("second", "request_employee", job="Finds prices.", reason="Three shops.")[0], "ok")
        self.wake("default")
        outcome, result = self.tool("default", "hire_employee", 300, project="alpha", name="Ann", job="Finds prices.", mode="worker")
        self.assertEqual(outcome, "ok", result)
        ann = json.loads(result)["employee"]
        self.assertEqual(ann, "emp-alpha-ann")

        # The mark by which a failed hire knows its own agent.
        described = (HOME / "profiles" / ann / "profile.yaml").read_text()
        self.assertIn(f"pm-hub:{ann}", described)

        # The agent has exactly what its mode says, and the page has nothing to put back.
        [row] = [a for a in self.get(f"{API}/roles")[1]["agents"] if a["agent"] == ann]
        self.assertTrue(row["up_to_date"])
        page = g.Page(self.port)
        self.assertEqual(page.call("profiles.describe", {"name": ann})["soul"].strip(), row["soul"].strip())
        off = page.call("cli.exec", {"argv": ["-p", ann, "config", "get", "agent.disabled_toolsets"]})["output"]
        page.close()
        for name in ("terminal", "code_execution", "clarify"):
            self.assertIn(name, off)
        [project] = [p for p in self.get(f"{API}/projects")[1]["projects"] if p["project"] == "alpha"]
        self.assertEqual([(e["name"], e["mode_name"], e["approved_by"]) for e in project["employees"]], [("Ann", "Worker", "CEO")])

        self.wake("second")
        self.assertEqual(self.tool("second", "create_task", title="Prices", description="Find three prices.")[0], "ok")
        self.assertEqual(self.tool("second", "assign_task", task=1, employee="Ann")[0], "ok")
        chat = self.wake(ann)
        self.assertEqual(self.tool(ann, "update_task", 20, chat, task=1, status="in_progress")[0], "ok")

        # The wall holds for the new agent, which nobody restarted.
        FakeModel.results.clear()
        self.say(ann, ask_all(("write_file", {"path": "work/prices.md", "content": "1, 2, 3"}),
                              ("write_file", {"path": "../beta/work/a.md", "content": "x"}),
                              ("read_file", {"path": "../beta/brief.md"}), ("read_file", {"path": "brief.md"}),
                              ("terminal", {"command": f"touch {PROJECTS}/alpha/shell"})), chat)
        self.until(lambda: len(FakeModel.results) >= 5, "No results")
        self.assertEqual((PROJECTS / "alpha" / "work" / "prices.md").read_text(), "1, 2, 3")
        self.assertFalse((PROJECTS / "beta" / "work" / "a.md").exists() or (PROJECTS / "alpha" / "shell").exists())
        texts = str(FakeModel.results)
        self.assertIn("The brief of alpha", texts)
        self.assertNotIn("The brief of beta", texts)
        self.assertEqual(self.tool(ann, "change_mode", 20, chat, employee=ann, mode="extended", extra="read_project", extra_target="beta")[0], "refused")
        self.assertEqual(self.tool(ann, "ask_owner", 20, chat, kind="approval", subject="S", body="B")[0], "refused")

        self.assertEqual(self.tool(ann, "update_task", 20, chat, task=1, status="in_review", note="See work/prices.md")[0], "ok")
        self.wake("second")
        self.assertEqual(self.tool("second", "review_task", task=1, decision="approve", comment="Good.")[0], "ok")
        self.assertEqual(self.get(f"{API}/projects/alpha/tasks")[1]["tasks"][0]["status"], "done")
        self.assertEqual(store.list_requests(self.path), [])

        # Extended waits for the owner. A released employee reads nothing any more, in the same chat.
        self.assertIn("waiting for the owner", self.tool("default", "hire_employee", project="alpha", name="Bob", job="J",
                      mode="extended", extra="read_project", extra_target="beta")[1])
        self.assertFalse((HOME / "profiles" / "emp-alpha-bob").exists())
        self.assertEqual(self.tool("default", "release_employee", employee="Ann")[0], "ok")
        FakeModel.results.clear()
        self.say(ann, ask_all(("read_file", {"path": "brief.md"})), chat)
        self.until(lambda: any("has ended" in text for _, text in FakeModel.results), "It was not refused")
        self.assertEqual(self.tool(ann, "list_tasks", 20, chat)[0], "refused")

    def test_a_failed_hire_removes_its_agent_with_hermes_own_command(self):
        staff, own = test_plugin.registry.staff, HOME / "profiles" / "emp-beta-gone"
        real = staff.hermes

        def breaks(home, *command, **more):
            if "config" in command:
                raise staff.Failed("Something went wrong.")
            return real(home, *command, **more)

        with patch.object(staff, "hermes", breaks):
            with self.assertRaises(staff.Failed):
                staff.create(HOME, "emp-beta-gone", "Gone, employee of Beta", "Soul", ("terminal",), PROJECTS / "beta")
            self.assertTrue(own.is_dir())
            staff.remove(HOME, "emp-beta-gone")
        self.assertFalse(own.exists())
        self.assertTrue((HOME / "profiles" / "second").is_dir())

    def test_only_as_many_as_the_owner_allows_are_started_at_the_same_time(self):
        for number in range(4):
            agent = f"w{number}"
            (HOME / "profiles" / agent).mkdir(exist_ok=True)
            store.begin_hire(self.path, agent, "beta", "worker", "v", agent, "J", None, None, "CEO")
            store.finish_hire(self.path, agent)
            store.tell(self.path, agent, "beta", "Do it.")
        with store._open(self.path) as db:
            db.execute("UPDATE task_news SET created_at = 1")

        def started():
            return [w["agent"] for w in self.wakes() if w["agent"].startswith("w")]

        self.assertEqual(started(), ["w0", "w1", "w2"])
        self.assertEqual(self.get(f"{API}/projects/beta/limits", body={"employees": 5, "working": 1})[0], 200)
        self.assertEqual(started(), ["w0"])
        self.assertEqual(self.get(f"{API}/projects/beta/limits", body={"employees": 5, "working": 0})[0], 422)
        # w3 has a running turn, so nobody else begins.
        with sqlite3.connect(HOME / "profiles" / "w3" / "state.db") as db:
            db.execute("CREATE TABLE session_turn_leases (conversation_id TEXT, expires_at REAL)")
            db.execute("INSERT INTO session_turn_leases VALUES ('x', ?)", (time.time() + 60,))
        db.close()
        self.assertEqual(started(), [])


if __name__ == "__main__":
    unittest.main()
