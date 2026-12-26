"""An update while Hermes runs. Hermes keeps the plugin's code in memory for each agent on its own, so switching
the plugin off and on for one agent leaves the others with the old code. The page reloads each of our agents."""

import unittest

import test_gateway as g
from test_gateway import HOME, FakeModel, ask_all, store

PROJECTS = HOME / "workspace" / "company" / "projects"
SECRET = "the-other-project-plans-something"


class UpdateTest(g.Gateway):
    def setUp(self):
        for slug in ("alpha", "beta"):
            store.add_project(store.database(HOME), slug, slug.title())
            (PROJECTS / slug).mkdir(parents=True)
        store.set_agent(store.database(HOME), "second", "project-manager", "alpha")
        self.page = g.Page(self.port)
        self.addCleanup(self.page.close)
        self.sent = 0

    def toggle(self, agent):
        for enable in (False, True):
            done = self.page.call("plugins.manage", {
                "action": "toggle", "name": "pm-hub", "enable": enable, "profile": agent})
        return done

    def answer(self, session):
        """What the open chat gets when it reads the other project."""
        self.sent += 1
        # A file of its own each time: the chat also sends the earlier answers along.
        file = PROJECTS / "beta" / f"try-{self.sent}.md"
        file.write_text(f"{SECRET} try-{self.sent}.")
        self.page.call("prompt.submit", {
            "session_id": session, "profile": "second", "submission_id": f"u{self.sent}",
            "text": ask_all(("read_file", {"path": str(file)}))})
        return self.until(lambda: next((text for _, text in FakeModel.results if f"try-{self.sent}." in text), None),
                          "No answer")

    def test_an_open_chat_gets_the_wall_after_an_update(self):
        code = HOME / "plugins" / "pm-hub" / "__init__.py"
        new = code.read_text()
        code.write_text("\n".join(line for line in new.splitlines() if not line.startswith("wall.register")))
        self.toggle("second")
        session = self.page.call("session.create", {"profile": "second"})["session_id"]
        self.assertIn(SECRET, self.answer(session))

        code.write_text(new)  # the update
        self.toggle("default")
        self.assertIn(SECRET, self.answer(session))  # why reloading one agent is not enough

        done = self.toggle("second")
        self.assertTrue(done["gateway_reloaded"], done)
        self.assertFalse(done["restart_required"], done)
        self.assertIn("outside your folder", self.answer(session))


if __name__ == "__main__":
    unittest.main()
