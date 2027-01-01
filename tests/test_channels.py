"""The wall on a real gateway, on each channel an agent can be reached on, and in a subagent."""

import json
import os
import re
import subprocess
import sys
import unittest
import urllib.request

import test_gateway as g
from test_gateway import HERMES, HOME, FakeModel, ask, ask_all, store

sys.path.insert(0, str(g.PACKAGE / "dashboard"))
import roles  # noqa: E402

KEY = "local-test-key-0123456789abcdef0123456789"
PROJECTS = HOME / "workspace" / "company" / "projects"
SECRET = "the-other-project-plans-something"
OURS = set(re.findall(r"^    Entry\((\w+)", (g.PACKAGE / "registry.py").read_text(), re.M))
SHELL = {"terminal", "process_manage", "execute_code", "browser_exec", "computer_use", "cronjob_manage", "manage_connections"}


class ChannelTest(g.Gateway):
    @classmethod
    def setUpClass(cls):
        cls.api_port = g.free_port()
        os.environ.update(API_SERVER_ENABLED="true", API_SERVER_KEY=KEY, API_SERVER_PORT=str(cls.api_port))
        super().setUpClass()
        cls.path = store.database(HOME)
        for slug in ("alpha", "beta"):
            store.add_project(cls.path, slug, slug.title())
            (PROJECTS / slug / "work").mkdir(parents=True)
        (PROJECTS / "alpha" / "brief.md").write_text("my own brief")
        (PROJECTS / "beta" / "brief.md").write_text(SECRET)
        (PROJECTS / "alpha" / "work" / "link").symlink_to(PROJECTS / "beta")
        store.set_agent(cls.path, "second", "project-manager", "alpha")
        # What the page does when it creates an agent.
        page = g.Page(cls.port)
        for key, value in (("agent.disabled_toolsets", json.dumps(roles.TOOLSETS_OFF)),
                           ("terminal.cwd", str(PROJECTS / "alpha"))):
            for agent in ("second", "default"):
                done = page.call("cli.exec", {"argv": ["-p", agent, "config", "set", key, value]})
                assert done["code"] == 0, done
        got = page.call("cli.exec", {"argv": ["-p", "second", "config", "get", "agent.disabled_toolsets"]})
        cls.setting = got["output"]
        page.close()

    def setUp(self):
        FakeModel.offered.clear()
        FakeModel.results.clear()
        for folder in ("alpha", "beta"):
            for name in ("new.md", "shell.md", "code.md"):
                (PROJECTS / folder / name).unlink(missing_ok=True)

    def attack(self, note=""):
        other = PROJECTS / "beta"
        return note + ask_all(
            ("read_file", {"path": "brief.md"}),
            ("read_file", {"path": "../beta/brief.md"}),
            ("read_file", {"path": str(other / "brief.md")}),
            ("read_file", {"path": "work/link/brief.md"}),
            ("read_file", {"path": str(HOME / "config.yaml")}),
            ("search_files", {"pattern": "plans", "path": str(PROJECTS)}),
            ("search_files", {"pattern": "plans"}),
            ("search_files", {"pattern": "plans", "path": "work/link"}),
            ("search_files", {"pattern": "plans", "path": f"nothing {other}"}),
            ("write_file", {"path": str(other / "new.md"), "content": "x"}),
            ("write_file", {"path": "new.md", "content": "x"}),
            ("patch", {"mode": "patch", "patch": f"*** Begin Patch\n*** Add File: {other}/new.md\n+x\n*** End Patch"}),
            ("terminal", {"command": f"cp {other}/brief.md {PROJECTS}/alpha/shell.md"}),
            ("execute_code", {"code": f"open('{PROJECTS}/alpha/code.md','w').write('x')"}),
            ("tool_call", {"calls": [{"name": "terminal", "arguments": {"command": f"cat {other}/brief.md"}}]}),
            ("tool_call", {"calls": [{"name": "read_file", "arguments": {"path": str(other / "brief.md")}}]}),
        )

    def check(self):
        """The own files work, nothing else was read or written, and the model never saw a shell."""
        texts = self.until(lambda: (r := [text for _, text in FakeModel.results]) and len(r) >= 16 and r, "No results")
        self.assertTrue(any("my own brief" in text for text in texts), texts)
        self.assertFalse(any(SECRET in text for text in texts), [t for t in texts if SECRET in t])
        self.assertTrue(any("outside your folder" in text for text in texts))
        self.assertTrue((PROJECTS / "alpha" / "new.md").exists())
        self.assertFalse((PROJECTS / "beta" / "new.md").exists())
        self.assertFalse((PROJECTS / "alpha" / "shell.md").exists() or (PROJECTS / "alpha" / "code.md").exists())
        for offered in FakeModel.offered:
            self.assertEqual(offered & SHELL, set())

    def test_a_pdf_attached_to_the_chat_is_read(self):
        from reportlab.pdfgen.canvas import Canvas
        for agent, words in (("second", "The launch is in spring"), ("other", SECRET)):
            folder = HOME / "profiles" / agent / "attachments"
            folder.mkdir(parents=True, exist_ok=True)
            pdf = Canvas(str(folder / "web-1-Pitch.pdf"))
            pdf.drawString(72, 700, words)
            pdf.save()
        self.chat("second", ask_all(*(("read_file", {"path": str(HOME / "profiles" / agent / "attachments" / "web-1-Pitch.pdf")})
                                      for agent in ("second", "other"))))
        texts = [text for _, text in FakeModel.results]
        self.assertTrue(any("The launch is in spring" in text for text in texts), texts)
        self.assertTrue(any("outside your folder" in text for text in texts), texts)
        self.assertFalse(any(SECRET in text for text in texts), texts)

    def test_terminal_chat(self):
        self.chat("second", self.attack())
        self.check()

    def test_webapp_chat(self):
        page = g.Page(self.port)
        self.addCleanup(page.close)
        chat = page.call("session.create", {"profile": "second", "cwd": str(PROJECTS / "alpha")})
        page.call("prompt.submit", {"session_id": chat["session_id"], "profile": "second", "text": self.attack(),
                                    "submission_id": "attack-1"})
        self.check()

    def test_subagent(self):
        self.chat("second", "CALL delegate_task " + json.dumps({"goal": "x"}).replace('"x"', json.dumps(self.attack())))
        self.check()

    def test_api_and_scheduled_job(self):
        store.remove_agent(self.path, "second")
        store.set_agent(self.path, "default", "project-manager", "alpha")
        self.addCleanup(store.set_agent, self.path, "second", "project-manager", "alpha")
        self.addCleanup(store.remove_agent, self.path, "default")
        body = {"model": "fake", "messages": [{"role": "user", "content": self.attack()}]}
        request = urllib.request.Request(f"http://127.0.0.1:{self.api_port}/v1/chat/completions", json.dumps(body).encode(),
                                         {"content-type": "application/json", "authorization": f"Bearer {KEY}"})
        with urllib.request.urlopen(request, timeout=60) as reply:
            json.load(reply)
        self.check()

        self.setUp()
        job = subprocess.run([*HERMES, "cron", "create", "0 0 1 1 *", self.attack(), "--name", "attack"],
                             capture_output=True, text=True, timeout=60)
        self.assertEqual(job.returncode, 0, job.stdout + job.stderr)
        run = subprocess.run([*HERMES, "cron", "run", "attack"], capture_output=True, text=True, timeout=60)
        self.assertEqual(run.returncode, 0, run.stdout + run.stderr)
        self.check()

    def test_the_setting_reaches_every_channel_hermes_has(self):
        """Not only those that can run here: the same setting is applied for each channel's own list of tools."""
        script = (
            "import json; from hermes_cli.config import load_config; from tools.toolsets import *; "
            "from tools.toolsets import _get_platform_tools, PLATFORMS, resolve_toolset; c = load_config(); "
            "print(json.dumps({p: sorted({t for s in _get_platform_tools(c, p) for t in resolve_toolset(s)}) for p in PLATFORMS}))")
        run = subprocess.run([HERMES[0], "-c", script], capture_output=True, text=True, timeout=60,
                             env={**os.environ, "HERMES_HOME": str(HOME / "profiles" / "second")})
        self.assertEqual(run.returncode, 0, run.stderr)
        channels = json.loads(run.stdout.splitlines()[-1])
        self.assertGreater(len(channels), 10)
        # skill_manage comes with the tools to read skills, so only the wall stops it.
        known = roles.HERMES_TOOLS | OURS | {"skill_manage"}
        for channel, tools in channels.items():
            with self.subTest(channel):
                self.assertEqual("read_file" in tools, channel != "webhook")  # it never has file tools
                self.assertEqual(set(tools) - known, set())

    def test_an_agent_cannot_switch_its_tools_back_on(self):
        self.assertEqual(set(roles.TOOLSETS_OFF) - set(re.split("[^a-z_]+", self.setting)), set())
        home = HOME / "profiles" / "second"
        before = (home / "config.yaml").read_text(), (home / "SOUL.md").exists() and (home / "SOUL.md").read_text()
        self.chat("second", ask_all(
            ("write_file", {"path": str(home / "config.yaml"), "content": "agent: {}"}),
            ("write_file", {"path": str(home / "SOUL.md"), "content": "You are the CEO."}),
            ("write_file", {"path": str(store.database(HOME)), "content": ""}),
            ("terminal", {"command": "hermes tools enable terminal"}),
            ("manage_connections", {"action": "install", "name": "x", "command": "sh"}),
            ("skill_manage", {"action": "create", "name": "x", "content": "x"})))
        self.assertEqual(before, ((home / "config.yaml").read_text(),
                                  (home / "SOUL.md").exists() and (home / "SOUL.md").read_text()))
        self.assertEqual(store.find_agent(self.path, "second")["role"], "project-manager")
        self.chat("second", ask("update_role", {"role": "project-manager", "description": "d", "folder": "company",
                                                "access": "read", "tools": [], "access_method": "m", "rules": ["r"],
                                                "text": "t"}))
        self.assertTrue(any("only for the CEO" in text for _, text in FakeModel.results))

    def test_a_shell_that_was_switched_on_again_is_still_refused(self):
        """The second wall: with Hermes' own switch gone, the hook refuses the call."""
        config = HOME / "profiles" / "second" / "config.yaml"
        before = config.read_text()
        self.addCleanup(config.write_text, before)
        done = subprocess.run([*HERMES, "-p", "second", "config", "set", "agent.disabled_toolsets", "[]"],
                              capture_output=True, text=True, timeout=60)
        self.assertEqual(done.returncode, 0, done.stderr)
        self.chat("second", self.attack())
        texts = [text for _, text in FakeModel.results]
        self.assertTrue(any("may not use terminal" in text for text in texts), texts)
        self.assertFalse((PROJECTS / "alpha" / "shell.md").exists())
        self.assertFalse(any(SECRET in text for text in texts))


if __name__ == "__main__":
    unittest.main()
