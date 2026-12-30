"""A project from proposal to finished, on a real gateway: the steps of the page, the agents and the folder."""

import json
import unittest
import urllib.request

import test_gateway as g
from test_gateway import HOME, ask, store

API = "/api/plugins/pm-hub"


class SetupTest(g.Gateway):
    def setUp(self):
        self.path = store.database(HOME)
        self.page = g.Page(self.port)
        self.addCleanup(self.page.close)

    def post(self, path, body=None, status=200):
        got, answer = self.get(API + path, body=body or {})
        self.assertEqual(got, status, path)
        return answer

    def create(self, request=None):
        """The first two steps of the page."""
        setup = self.post("/setups", {"request": request})
        self.page.call("profiles.create", {k: setup[k] for k in ("description", "soul")} | {
            "name": setup["agent"], "no_alias": True})
        self.post(f"/setups/{setup['id']}/files")
        return setup

    def finish(self, setup):
        for key, value in (("agent.disabled_toolsets", json.dumps(setup["toolsets_off"])), ("terminal.cwd", setup["folder"])):
            done = self.page.call("cli.exec", {"argv": ["-p", setup["agent"], "config", "set", key, value]})
            self.assertEqual(done["code"], 0, done)
        toggled = self.page.call("plugins.manage", {
            "action": "toggle", "name": "pm-hub", "enable": True, "profile": setup["agent"]})
        self.assertTrue(toggled["ok"])
        return self.post(f"/setups/{setup['id']}/finish")

    def start(self, start, message=None):
        place = {"cwd": start["cwd"]} if "cwd" in start else {}  # the CEO has no folder
        chat = self.page.call("session.create", {"profile": start["agent"], "title": start["title"], **place})
        session = chat["stored_session_id"]
        self.post(f"/agents/{start['agent']}/chat", {"session_id": session, "started": False})
        self.page.call("prompt.submit", {"session_id": session, "profile": start["agent"],
                                         "text": message or start["message"], "submission_id": start["submission_id"]})
        self.post(f"/agents/{start['agent']}/chat", {"session_id": session, "started": True})
        self.post(f"/agents/{start['agent']}/chat", {"session_id": "other", "started": True}, status=409)
        return session

    def delete(self, agent):
        token = (HOME / "webapp" / "session-token").read_text().strip()
        request = urllib.request.Request(f"http://127.0.0.1:{self.port}/api/profiles/{agent}", method="DELETE",
                                         headers={"X-Hermes-Session-Token": token})
        with urllib.request.urlopen(request, timeout=60) as reply:
            json.load(reply)

    def waiting(self, purpose):
        return self.until(lambda: next((r for r in self.get(f"{API}/requests")[1]["requests"]
                                        if r["purpose"] == purpose and r["status"] == "needs_you"), None),
                          f"No {purpose} arrived")

    def approve(self, row):
        saved = self.post(f"/requests/{row['id']}/answer", {"decision": "approved"})["request"]
        self.page.submit(saved)
        self.until(lambda: self.request(row["id"])["status"] == "done", "The agent never finished with the answer")

    def test_from_a_goal_to_a_finished_project(self):
        # The CEO is an agent of its own. The default agent keeps its role: none.
        setup = self.create()
        self.assertEqual(setup["agent"], "ceo")
        ceo = self.finish(setup)["start"]
        self.post("/setups", status=409)
        self.assertIsNone(store.find_agent(self.path, "default"))
        store.save_vault_check(self.path, "bitwarden", True)  # connecting one: test_vault.py
        session = self.start(ceo, ask("propose_project", {"name": "Test Project", "goal": "Compare.", "brief": "# Goal"}))

        proposal = self.waiting("project")
        self.assertEqual((proposal["agent"], proposal["session_id"]), ("ceo", session))
        folder = HOME / "workspace" / "company" / "projects" / "test-project"

        # A failure half way: everything is gone again, and the proposal still waits.
        broken = self.create(proposal["id"])
        self.assertTrue((folder / "brief.md").exists())
        self.assertEqual(store.list_projects(self.path), [])
        self.post(f"/requests/{proposal['id']}/answer", {"decision": "denied"}, status=409)
        self.assertEqual(self.post(f"/setups/{broken['id']}/undo"), {"delete_agent": "pm-test-project"})
        self.delete("pm-test-project")
        self.assertEqual(self.post(f"/setups/{broken['id']}/undo"), {"delete_agent": None})
        self.assertFalse(folder.exists() or (HOME / "profiles" / "pm-test-project").exists())
        self.assertTrue((HOME / "plugins" / "pm-hub" / "plugin.yaml").exists())
        self.assertEqual(self.waiting("project")["setup"], None)

        # A plain approval cannot create the project, the setup does.
        self.post(f"/requests/{proposal['id']}/answer", {"decision": "approved"}, status=409)
        done = self.finish(self.create(proposal["id"]))
        self.page.submit(done["request"])
        self.assertEqual((folder / "brief.md").read_text(), "# Goal\n")
        self.assertEqual((done["start"]["cwd"], done["start"]["title"]), (str(folder), "Test Project"))
        soul = (HOME / "profiles" / "pm-test-project" / "SOUL.md").read_text()
        self.assertIn(str(folder), soul)
        self.assertNotIn("{", soul)

        # The agent has exactly what its role says, so the Role Hub has nothing to put back.
        for agent in self.get(f"{API}/roles")[1]["agents"]:
            self.assertTrue(agent["up_to_date"], agent["agent"])
            self.assertEqual(self.page.call("profiles.describe", {"name": agent["agent"]})["soul"].strip(), agent["soul"].strip())

        # The new agent has our tools at once, and works in its folder.
        manager = self.start(done["start"], ask("submit_plan", {"plan": "1. Write."}))
        self.approve(self.waiting("plan"))
        self.assertEqual(self.get(f"{API}/projects/test-project/tasks"), (200, {"tasks": []}))
        self.page.send(manager, "pm-test-project", ask("create_task", {"title": "Write", "description": "D"}), "t0")
        task = self.until(lambda: next(iter(self.get(f"{API}/projects/test-project/tasks")[1]["tasks"]), None),
                          "No task arrived")
        self.assertEqual((task["title"], task["status"], task["agent"], task["session_id"], task["notes"]),
                         ("Write", "todo", "pm-test-project", manager, []))
        self.assertEqual(self.get(f"{API}/projects/missing/tasks")[0], 404)

        # The work of another agent: the Project Manager hands the review to the CEO, and a page starts the CEO's turn.
        other, _ = store.add_task(self.path, "test-project", "Check", "D", "second", "")
        store.change_task(self.path, "test-project", other["id"], lambda row: {"status": "in_review"})
        self.page.send(manager, "pm-test-project", ask("review_task", {
            "task": other["id"], "decision": "ask_ceo", "comment": "Is it in scope?"}), "t0b")
        wake = self.until(lambda: next(iter(self.get(f"{API}/requests")[1]["wakes"]), None), "The CEO is not started")
        self.assertEqual((wake["agent"], wake["session_id"]), ("ceo", session))
        self.page.send(wake["session_id"], wake["agent"], wake["message"], wake["submission_id"])
        self.until(lambda: not self.get(f"{API}/requests")[1]["wakes"], "The CEO never heard the news")
        self.page.send(manager, "pm-test-project", ask("report_status", {"summary": "Half done."}), "t1")
        self.until(lambda: store.list_projects(self.path)[0]["report"], "No report arrived")
        (folder / "result.md").write_text("Done")
        self.page.send(manager, "pm-test-project", ask("submit_result", {"summary": "See result.md"}), "t2")
        self.approve(self.waiting("result"))

        [row] = self.get(f"{API}/projects?profile=pm-test-project")[1]["projects"]
        self.assertEqual([row[k] for k in ("name", "status", "report", "project_manager", "chat_session", "start")],
                         ["Test Project", "finished", "Half done.", "pm-test-project", manager, None])
        detail = self.get(f"{API}/projects/test-project")[1]
        self.assertEqual([f["path"] for f in detail["files"]], ["brief.md", "result.md"])
        self.assertEqual(self.get(f"{API}/projects/test-project/file?path=result.md")[1]["text"], "Done")
        self.assertEqual(self.get(f"{API}/projects/test-project/file?path=../../../../config.yaml")[0], 404)
        self.post("/projects/test-project/archive")
        self.assertTrue(store.list_projects(self.path)[0]["archived_at"])


if __name__ == "__main__":
    unittest.main()
