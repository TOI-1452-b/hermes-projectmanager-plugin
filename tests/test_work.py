"""Long work on a real gateway: an approved plan becomes a goal, a stop reaches the inbox, a restart is recovered.

The model and Hermes' judge are a stand-in. The waiting times of the plugin are shortened in a copy of it.
"""

import json
import shutil
import signal
import tempfile
import threading
import time
import unittest
from pathlib import Path

import test_gateway as g
from test_gateway import HOME, Page, store

API = "/api/plugins/pm-hub"


class Model(g.FakeModel):
    verdicts: list = []  # what the judge says next; afterwards always "continue"
    turns: list = []  # the last message of every turn of the agent
    free = threading.Event()  # cleared: the agent's model does not answer
    free.set()

    def do_POST(self):
        request = json.loads(self.rfile.read(int(self.headers["content-length"])))
        if "strict judge" in json.dumps(request["messages"][0]):
            text = json.dumps(self.verdicts.pop(0) if self.verdicts else {"verdict": "continue", "reason": "More to do"})
        else:
            if request.get("tools"):
                self.turns.append(str(request["messages"][-1]["content"]))
                time.sleep(0.3)
                self.free.wait(60)
            text = "One step done."
        message, base = {"role": "assistant", "content": text}, {"id": "x", "model": "fake", "created": 0}
        try:
            if request.get("stream"):
                chunks = [{"index": 0, "delta": message, "finish_reason": None},
                          {"index": 0, "delta": {}, "finish_reason": "stop"}]
                lines = [json.dumps({**base, "object": "chat.completion.chunk", "choices": [c]}) for c in chunks]
                self._send("text/event-stream", "".join(f"data: {line}\n\n" for line in [*lines, "[DONE]"]))
            else:
                self._send("application/json", json.dumps({**base, "object": "chat.completion", "choices": [
                    {"index": 0, "message": message, "finish_reason": "stop"}]}))
        except OSError:
            pass  # The gateway was killed in the middle of a turn.


def faster_copy():
    """The plugin with short waiting times. The test fails when one of them is not found."""
    copy = Path(tempfile.mkdtemp(dir=HOME.parent)) / "pm-hub"
    shutil.copytree(g.PACKAGE, copy)
    for name, changes in {
        "dashboard/work.py": {"GRACE_MS = 120_000": "GRACE_MS = 3_000", "RESTART_MS = 20_000": "RESTART_MS = 1_000",
                              "* 60_000": "* 1_000"},
        "roles/roles.json": {'"goal_turns": 100': '"goal_turns": 4', '"stalled_after_minutes": 30': '"stalled_after_minutes": 5'},
    }.items():
        text = (copy / name).read_text()
        for old, new in changes.items():
            assert text.count(old) == 1, old
            text = text.replace(old, new)
        (copy / name).write_text(text)
    return copy


class WorkTest(g.Gateway):
    @classmethod
    def setUpClass(cls):
        g.FakeModel, g.PACKAGE = Model, faster_copy()
        super().setUpClass()

    @classmethod
    def agent(cls, name, home, model_port, enabled):
        super().agent(name, home, model_port, enabled)
        config = json.loads((home / "config.yaml").read_text())
        # What limit() of the page sets.
        (home / "config.yaml").write_text(json.dumps({**config, "goals": {"max_turns": 4}}))

    def setUp(self):
        self.path = store.database(HOME)
        Model.verdicts.clear()
        Model.free.set()

    # The page's part, call by call: deliver() and recover() in plugin.js.

    def deliver(self, row):
        page, delivery = Page(self.port), row["delivery"]
        chat = {"session_id": row["session_id"], "profile": row["agent"]}
        opened = page.call("session.resume", {**chat, "omit_messages": True})
        if delivery["interrupt"]:
            # Hermes' own client adds the number of the running turn.
            page.call("session.interrupt", {**chat, "execution_generation": opened["execution_generation"]})
        for _ in range(10 if delivery["interrupt"] else 1):
            if page.call("command.dispatch", {**chat, "name": "goal", "arg": delivery["goal"]})["type"] == "send":
                break
            time.sleep(0.5)
        page.call("prompt.submit", {**chat, "text": delivery["message"], "submission_id": delivery["submission_id"]})
        page.close()  # Nobody watches from here on.

    def answer(self, row, decision="approved"):
        status, saved = self.get(f"{API}/requests/{row['id']}/answer", body={"decision": decision})
        self.assertEqual(status, 200)
        return saved["request"]

    def begin(self, slug, hangs=False):
        """A project with an approved plan and its Project Manager at work."""
        before = len(Model.turns)
        store.add_project(self.path, slug, slug.title())
        store.set_agent(self.path, "second", "project-manager", slug)
        page = Page(self.port)
        session = page.call("session.create", {"profile": "second"})["stored_session_id"]
        page.send(session, "second", "Hello", f"hello-{slug}")
        page.close()
        self.until(lambda: len(Model.turns) > before, "The chat never began")
        time.sleep(1)  # until that turn is over
        if hangs:
            Model.free.clear()
        row, _ = store.add_request(self.path, "second", "project-manager", slug, session, "approval", "normal", "Plan",
                                   "1. Read\nFiles: a.md\nDone: when all is written", "plan")
        self.addCleanup(store.remove_agent, self.path, "second")
        self.addCleanup(self.forget, slug)
        self.deliver(self.answer(row))
        return session

    def forget(self, slug):
        with store._open(self.path) as connection:
            connection.execute("DELETE FROM work WHERE project = ?", (slug,))

    def work(self, slug):
        return next(p["work"] for p in self.get(f"{API}/projects")[1]["projects"] if p["project"] == slug)

    def reaches(self, slug, state):
        return self.until(lambda: (w := self.work(slug))["state"] == state and w, f"Never {state}: {self.work(slug)}")

    def line(self, slug):
        """The open inbox line about stopped work."""
        return next((r for r in self.get(f"{API}/requests")[1]["requests"] if r["project"] == slug
                     and r["purpose"] == "paused" and r["status"] == "needs_you"), None)

    def test_a_goal_runs_without_a_page_and_every_stop_reaches_the_inbox(self):
        Model.turns.clear()
        session = self.begin("alpha")
        self.reaches("alpha", "working")
        # All four turns run with no page open. Then the limit of the role stops them.
        paused = self.reaches("alpha", "paused")
        self.assertIn("all 4 turns", paused["why"])
        self.assertEqual(len([t for t in Model.turns if t.startswith("[Continuing toward")]), 3)
        self.assertIn("Files: a.md Done: when", Model.turns[-1])  # the plan is one line, not settings of the goal
        line = self.line("alpha")
        self.assertEqual((line["subject"], line["priority"]), ("PM paused, continue?", "high"))
        self.assertEqual(self.line("alpha")["id"], line["id"])

        # "Not now" leaves it paused and does not ask again. The button on the project page still works.
        self.assertEqual(self.answer(line, "denied")["status"], "done")
        self.assertEqual((self.work("alpha")["state"], self.line("alpha")), ("paused", None))
        Model.verdicts[:] = [{"verdict": "needs_user", "reason": "Which \"colour\"?"}]
        self.deliver(self.get(f"{API}/projects/alpha/continue", body={})[1]["request"])
        self.until(lambda: "Which" in self.work("alpha")["why"], "The judge's reason never arrived")
        self.assertEqual(self.work("alpha")["why"], 'Which "colour"?')

        # The owner answers in the chat: Hermes goes on by itself and the line leaves the inbox.
        self.assertIsNotNone(self.line("alpha"))
        Model.verdicts[:] = [{"verdict": "done", "reason": "Answered"}]
        page = Page(self.port)
        page.send(session, "second", "Blue", "typed-blue")
        page.close()
        self.until(lambda: self.line("alpha") is None, "The line stayed in the inbox")

        self.reaches("alpha", "paused")
        self.assertEqual(self.get(f"{API}/projects/alpha/archive", body={})[1]["pause"],
                         {"agent": "second", "session_id": session, "goal": "pause"})
        self.assertEqual(self.get(f"{API}/projects/alpha/continue", body={})[0], 409)

    def test_a_turn_that_hangs_is_stalled_and_can_be_continued(self):
        self.begin("beta", hangs=True)
        self.reaches("beta", "stalled")
        line = self.line("beta")
        self.assertEqual(line["subject"], "PM stalled, continue?")
        saved = self.answer(line)
        self.assertTrue(saved["delivery"]["interrupt"])
        before = len(Model.turns)
        self.deliver(saved)
        Model.free.set()
        self.until(lambda: any("your work had stopped" in t for t in Model.turns[before:]), "The work did not go on")
        self.until(lambda: any(t.startswith("[Continuing toward") for t in Model.turns[before:]), "The goal is gone")

    def test_work_goes_on_after_a_restart_in_the_middle_of_a_turn(self):
        for how in (signal.SIGTERM, signal.SIGKILL):
            with self.subTest(how.name):
                slug = f"restart-{how.name.lower()}"
                before = len(Model.turns)
                self.begin(slug, hangs=True)
                # This turn, and not a late one of the test before: Hermes starts a turn by itself that had not begun.
                self.until(lambda: any(t.startswith("Answer from the owner") for t in Model.turns[before:]),
                           "The work never began")
                self.gateway.send_signal(how)
                Model.free.set()
                self.gateway.wait(30)
                before = len(Model.turns)
                self.start_gateway()

                # Hermes itself does not go on, so an open page does.
                found = self.until(lambda: self.get(f"{API}/requests")[1]["restarts"], "No page was told")[0]
                self.assertIn("restarted", self.work(slug)["why"])
                self.assertEqual(before, len(Model.turns))
                lost_turns = []
                for _ in range(2):  # two windows
                    page = Page(self.port)
                    chat = {"session_id": found["session_id"], "profile": found["agent"]}
                    opened = page.call("session.resume", {**chat, "omit_messages": True})
                    lost = [t for t in opened["pending"] if t["status"] == "unknown"]
                    lost_turns.append(len(lost))
                    for turn in lost:
                        self.assertTrue(turn["text"].startswith("Answer from the owner to your request #"))
                        page.call("prompt.resolve_unknown", {**chat, "admission_id": turn["admission_id"],
                                                             "execution_generation": turn["execution_generation"]})
                    self.assertEqual(page.call("session.control.read", chat)["control"]["goal"]["status"], "active")
                    page.call("prompt.submit", {**chat, "text": found["message"], "submission_id": found["submission_id"]})
                    page.close()
                # Only a crash leaves a lost turn behind, and it holds up every later message.
                self.assertEqual(lost_turns, [int(how == signal.SIGKILL), 0])
                self.until(lambda: self.work(slug)["resumed_at"], "The restart was not noted")
                self.until(lambda: any(t.startswith("[Continuing toward") for t in Model.turns[before:]),
                           "The goal did not go on")
                self.assertEqual(len([t for t in Model.turns[before:] if "Hermes was restarted" in t]), 1)
                self.assertEqual(self.get(f"{API}/requests")[1]["restarts"], [])
                self.reaches(slug, "paused")
                self.doCleanups()


if __name__ == "__main__":
    unittest.main()
