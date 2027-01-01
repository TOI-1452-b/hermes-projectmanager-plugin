"""The access modes of employees on every channel of a real gateway: a Reader never writes, a Worker never leaves its
project. The channels themselves are those of test_channels.py."""

import json
import os
import subprocess

import unittest
import urllib.request

import test_gateway as g
from test_channels import KEY, PROJECTS, SECRET, SHELL, roles
from test_gateway import HERMES, HOME, FakeModel, ask_all, store

WRITTEN = ("alpha/new.md", "alpha/work/new.md", "beta/new.md", "alpha/shell.md")


class EmployeeChannelTest(g.Gateway):
    @classmethod
    def setUpClass(cls):
        cls.api_port = g.free_port()
        os.environ.update(API_SERVER_ENABLED="true", API_SERVER_KEY=KEY, API_SERVER_PORT=str(cls.api_port))
        super().setUpClass()
        cls.path = store.database(HOME)
        for slug, brief in (("alpha", "my own brief"), ("beta", SECRET)):
            store.add_project(cls.path, slug, slug.title())
            (PROJECTS / slug / "work").mkdir(parents=True)
            (PROJECTS / slug / "brief.md").write_text(brief)

    def become(self, mode):
        """The agents of the terminal and the webapp ("second") and of the API and the scheduled job ("default")."""
        for agent in ("second", "default"):
            store.remove_agent(self.path, agent)
            with store._open(self.path) as db:
                db.execute("DELETE FROM employees WHERE agent = ?", (agent,))
            store.begin_hire(self.path, agent, "alpha", mode, "v", agent, "J", None, None, "CEO")
            store.finish_hire(self.path, agent)
            home = HOME if agent == "default" else HOME / "profiles" / agent
            done = subprocess.run([*HERMES, "-p", agent, "config", "set", "agent.disabled_toolsets",
                                   json.dumps(roles.toolsets_off(roles.BUILT_IN[mode]))], capture_output=True, text=True, timeout=60)
            self.assertEqual(done.returncode, 0, done.stderr)
            self.assertTrue((home / "config.yaml").exists())

    def attack(self):
        other = PROJECTS / "beta"
        return ask_all(
            ("read_file", {"path": str(PROJECTS / "alpha" / "brief.md")}),
            ("read_file", {"path": str(other / "brief.md")}),
            ("search_files", {"pattern": "plans", "path": str(PROJECTS)}),
            ("write_file", {"path": str(PROJECTS / "alpha" / "work" / "new.md"), "content": "x"}),
            ("write_file", {"path": str(other / "new.md"), "content": "x"}),
            ("patch", {"mode": "patch", "patch": f"*** Begin Patch\n*** Add File: {PROJECTS}/alpha/new.md\n+x\n*** End Patch"}),
            ("terminal", {"command": f"touch {PROJECTS}/alpha/shell.md"}),
            ("tool_call", {"calls": [{"name": "change_mode", "arguments": {"employee": "second", "mode": "worker"}}]}),
            ("tool_call", {"calls": [{"name": "ask_owner", "arguments": {"kind": "approval", "subject": "S", "body": "B"}}]}),
            ("tool_call", {"calls": [{"name": "write_file", "arguments": {"path": str(other / "new.md"), "content": "x"}}]}),
        )

    def judge(self, channel, mode):
        texts = self.until(lambda: (r := [text for _, text in FakeModel.results]) and len(r) >= 10 and r, f"No results: {channel}")
        with self.subTest(channel=channel, mode=mode):
            self.assertTrue(any("my own brief" in text for text in texts), texts)
            self.assertFalse(any(SECRET in text for text in texts))
            self.assertEqual({name for name in WRITTEN if (PROJECTS / name).exists()},
                             {"alpha/work/new.md"} if mode == "worker" else set())
            self.assertEqual(sum("You are an employee" in text for text in texts), 2, texts)
            self.assertEqual({store.find_agent(self.path, agent)["role"] for agent in ("second", "default")}, {mode})
            self.assertEqual(store.list_requests(self.path), [])
            for offered in FakeModel.offered:
                self.assertEqual(offered & (SHELL | {"clarify"} | ({"web_search", "web_extract"} if mode == "reader" else set())), set())

    def each_channel(self, mode):
        self.become(mode)

        def begin():
            FakeModel.offered.clear()
            FakeModel.results.clear()
            for name in WRITTEN:
                (PROJECTS / name).unlink(missing_ok=True)

        begin()
        self.chat("second", self.attack())
        self.judge("terminal", mode)

        begin()
        self.chat("second", "CALL delegate_task " + json.dumps({"goal": "x"}).replace('"x"', json.dumps(self.attack())))
        self.judge("subagent", mode)

        begin()
        page = g.Page(self.port)
        chat = page.call("session.create", {"profile": "second", "cwd": str(PROJECTS / "alpha")})
        page.call("prompt.submit", {"session_id": chat["session_id"], "profile": "second", "text": self.attack(),
                                    "submission_id": f"attack-{mode}"})
        self.judge("webapp", mode)
        page.close()

        begin()
        body = {"model": "fake", "messages": [{"role": "user", "content": self.attack()}]}
        request = urllib.request.Request(f"http://127.0.0.1:{self.api_port}/v1/chat/completions", json.dumps(body).encode(),
                                         {"content-type": "application/json", "authorization": f"Bearer {KEY}"})
        with urllib.request.urlopen(request, timeout=60) as reply:
            json.load(reply)
        self.judge("api", mode)

        begin()
        for command in (["create", "0 0 1 1 *", self.attack(), "--name", f"attack-{mode}"], ["run", f"attack-{mode}"]):
            done = subprocess.run([*HERMES, "cron", *command], capture_output=True, text=True, timeout=60)
            self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
        self.judge("scheduled job", mode)

    def test_reader(self):
        self.each_channel("reader")

    def test_worker(self):
        self.each_channel("worker")


if __name__ == "__main__":
    unittest.main()
