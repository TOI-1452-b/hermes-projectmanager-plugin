"""The whole path on a real gateway: agents call the tools in a chat, the REST route and the log show it.

The model is a small local stand-in. Asked "CALL <tool> <arguments>", it calls that tool once.
"""

import importlib.util
import json
import os
import re
import shutil
import socket
import subprocess
import threading
import time
import unittest
import urllib.error
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from websockets.sync.client import connect

PACKAGE = Path(__file__).parent.parent / "pm-hub"
HOME = Path(os.environ["HERMES_HOME"])
HERMES = [os.environ["HERMES_TEST_PYTHON"], "-m", "hermes_cli.main"]


def load_store():
    spec = importlib.util.spec_from_file_location("pm_hub_store", PACKAGE / "dashboard" / "store.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


store = load_store()


def ask(tool, arguments=None):
    """A message that makes the stand-in model call one of our tools."""
    # Hermes offers plugin tools through its tool_call bridge, not one by one.
    return "CALL tool_call " + json.dumps({"calls": [{"name": tool, "arguments": arguments or {}}]})


def ask_all(*calls):
    """A message that makes the stand-in model call several of Hermes' own tools at once."""
    return "CALLS " + json.dumps([{"name": name, "arguments": arguments} for name, arguments in calls]) + " END"


class FakeModel(BaseHTTPRequestHandler):
    offered: list = []  # the tool names of each request
    results: list = []  # every tool result it was sent, as (tool, text)

    def log_message(self, *args):
        pass

    def do_GET(self):
        self._send("application/json", json.dumps({"data": [{"id": "fake", "context_length": 200000}]}))

    def do_POST(self):
        request = json.loads(self.rfile.read(int(self.headers["content-length"])))
        last = request["messages"][-1]
        message, finish = {"role": "assistant", "content": "Done."}, "stop"
        text = last["content"] if isinstance(last["content"], str) else json.dumps(last["content"])
        wanted = re.search(r"CALL (\w+) (\{.*\})", text)
        many = re.search(r"CALLS (\[.*\]) END", text)
        if many and wanted:  # one is the text a subagent gets from the other
            many, wanted = (many, None) if many.start() < wanted.start() else (None, wanted)
        self.offered.append({tool["function"]["name"] for tool in request.get("tools") or []})
        names = {call["id"]: call["function"]["name"] for m in request["messages"] for call in m.get("tool_calls") or []}
        self.results.extend((names.get(m["tool_call_id"]), str(m["content"]))
                            for m in request["messages"] if m["role"] == "tool")
        if last["role"] == "user" and many and request.get("tools"):
            message["tool_calls"] = [
                {"index": i, "id": f"call-{time.time_ns()}-{i}", "type": "function",
                 "function": {"name": call["name"], "arguments": json.dumps(call["arguments"])}}
                for i, call in enumerate(json.loads(many[1]))]
            finish = "tool_calls"
        elif last["role"] == "user" and wanted and request.get("tools"):
            call = {"name": wanted[1], "arguments": wanted[2]}
            message["tool_calls"] = [{"index": 0, "id": f"call-{time.time_ns()}", "type": "function", "function": call}]
            finish = "tool_calls"
        reply = {"id": "x", "model": "fake", "created": 0}
        if request.get("stream"):
            chunks = [{"index": 0, "delta": message, "finish_reason": None}, {"index": 0, "delta": {}, "finish_reason": finish}]
            lines = [json.dumps({**reply, "object": "chat.completion.chunk", "choices": [c]}) for c in chunks]
            self._send("text/event-stream", "".join(f"data: {line}\n\n" for line in [*lines, "[DONE]"]))
        else:
            choice = {"index": 0, "message": message, "finish_reason": finish}
            self._send("application/json", json.dumps({**reply, "object": "chat.completion", "choices": [choice]}))

    def _send(self, kind, text):
        body = text.encode()
        self.send_response(200)
        self.send_header("content-type", kind)
        self.send_header("content-length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)


def free_port():
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        return probe.getsockname()[1]


class Page:
    """The gateway connection of an open page, with the two calls Hermes' own client makes for a message."""

    def __init__(self, port):
        token = (HOME / "webapp" / "session-token").read_text().strip()
        self._socket = connect(f"ws://127.0.0.1:{port}/api/ws?token={token}", max_size=None)
        self.close = self._socket.close
        self._seen, self._calls = [], 0
        self.call("client.capabilities", {"client": {"name": "test-page"}})

    def call(self, method, params):
        self._calls += 1
        self._socket.send(json.dumps({"jsonrpc": "2.0", "id": self._calls, "method": method, "params": params}))
        while True:
            frame = json.loads(self._socket.recv(timeout=90))
            if frame.get("id") == self._calls and "method" not in frame:
                if "error" in frame:
                    raise AssertionError(f"{method}: {frame['error']}")
                return frame["result"]
            self._seen.append(frame)

    def send(self, session_id, profile, text, submission_id):
        target = {"session_id": session_id, "profile": profile}
        self.call("session.resume", {**target, "omit_messages": True})
        self.call("prompt.submit", {**target, "text": text, "submission_id": submission_id})

    def submit(self, row):
        self.send(row["session_id"], row["agent"], row["delivery"]["message"], row["delivery"]["submission_id"])

    def events(self):
        self.call("ping", {})
        return {frame.get("params", {}).get("type") for frame in self._seen}


class Gateway(unittest.TestCase):
    """A running gateway with three agents, one of them without the plugin."""

    @classmethod
    def setUpClass(cls):
        model = ThreadingHTTPServer(("127.0.0.1", 0), FakeModel)
        threading.Thread(target=model.serve_forever, daemon=True).start()
        cls.addClassCleanup(model.shutdown)

        # A stand-in page is enough: this test talks to the REST route, not to a browser.
        page = HOME.parent / "page"
        page.mkdir()
        (page / "index.html").write_text("<!doctype html><title>test</title>")
        cls.port = free_port()
        cls.agent("default", HOME, model.server_port, enabled=["pm-hub"])
        cls.agent("second", HOME / "profiles" / "second", model.server_port, enabled=["pm-hub"])
        cls.agent("without", HOME / "profiles" / "without", model.server_port, enabled=[])
        shutil.copytree(PACKAGE, HOME / "plugins" / "pm-hub")
        (HOME / "profiles" / "second" / "plugins").mkdir()
        (HOME / "profiles" / "second" / "plugins" / "pm-hub").symlink_to("../../../plugins/pm-hub")

        cls.log = open(HOME.parent / "gateway.log", "w+")
        cls.addClassCleanup(cls.log.close)
        cls.start_gateway()

    @classmethod
    def start_gateway(cls):
        cls.gateway = gateway = subprocess.Popen(
            [*HERMES, "gateway", "run", "--force"], stdout=cls.log, stderr=subprocess.STDOUT,
            env={**os.environ, "HERMES_WEBAPP_DIST": str(HOME.parent / "page")},
        )
        cls.addClassCleanup(gateway.wait, 30)
        cls.addClassCleanup(gateway.terminate)
        deadline = time.monotonic() + 60
        while cls.get("/api/health")[0] != 200:
            if time.monotonic() > deadline or gateway.poll() is not None:
                cls.log.seek(0)
                raise RuntimeError(f"The gateway did not start:\n{cls.log.read()}")
            time.sleep(0.3)

    @classmethod
    def agent(cls, name, home, model_port, enabled):
        home.mkdir(parents=True, exist_ok=True)
        (home / "config.yaml").write_text(json.dumps({
            "model": {"provider": "custom", "default": "fake", "api_key": "local-test",
                      "base_url": f"http://127.0.0.1:{model_port}/v1"},
            "plugins": {"enabled": enabled},
            "webapp": {"enabled": True, "host": "127.0.0.1", "port": cls.port},
        }))

    @classmethod
    def get(cls, path, login=True, body=None):
        """GET, or POST when there is a body."""
        token = HOME / "webapp" / "session-token"
        headers = {"X-Hermes-Session-Token": token.read_text().strip()} if login and token.exists() else {}
        try:
            data = None if body is None else json.dumps(body).encode()
            headers["content-type"] = "application/json"
            request = urllib.request.Request(f"http://127.0.0.1:{cls.port}{path}", data, headers)
            with urllib.request.urlopen(request, timeout=30) as reply:
                return reply.status, json.load(reply)
        except urllib.error.HTTPError as error:
            return error.code, None
        except OSError:
            return 0, None

    def chat(self, agent, message):
        chat = subprocess.run([*HERMES, "-p", agent, "-z", message], capture_output=True, text=True, timeout=60)
        self.assertEqual(chat.returncode, 0, chat.stderr)

    def until(self, condition, what):
        deadline = time.monotonic() + 20
        while not (found := condition()):
            self.assertLess(time.monotonic(), deadline, what)
            time.sleep(0.1)
        return found

    def request(self, number):
        return next(r for r in store.list_requests(store.database(HOME)) if r["id"] == number)


class GatewayTest(Gateway):
    def test_an_answer_continues_the_closed_session_it_belongs_to(self):
        path = store.database(HOME)
        store.add_project(path, "gamma", "Gamma")
        store.set_agent(path, "second", "project-manager", "gamma")
        self.addCleanup(store.remove_agent, path, "second")
        page = Page(self.port)
        self.addCleanup(page.close)

        def ask_and_answer(subject, decision):
            self.chat("second", ask("ask_owner", {"kind": "approval", "subject": subject, "body": "Details."}))
            rows = self.get("/api/plugins/pm-hub/requests")[1]["requests"]
            row = next(r for r in rows if r["subject"] == subject)
            self.assertEqual((row["status"], row["project_name"], row["agent"]), ("needs_you", "Gamma", "second"))
            route = f"/api/plugins/pm-hub/requests/{row['id']}"
            self.assertEqual(self.get(f"{route}/priority", body={"priority": "urgent"})[0], 200)
            status, saved = self.get(f"{route}/answer", body={"decision": decision})
            self.assertEqual((status, saved["request"]["status"]), (200, "with_pm"))
            self.assertEqual(self.get(f"{route}/answer", body={"decision": "approved"})[0], 409)
            # Twice, as after a lost connection: the agent must get it once.
            page.submit(saved["request"])
            page.submit(saved["request"])
            self.until(lambda: self.request(row["id"])["status"] == "done", "The agent never finished with the answer")
            page.submit(saved["request"])
            messages = self.get(f"/api/sessions/{row['session_id']}/messages?profile=second")[1]["messages"]
            answers = [m for m in messages if m["role"] == "user" and "Answer from the owner" in str(m["content"])]
            self.assertEqual(len(answers), 1)
            return str(answers[0]["content"])

        self.assertIn("APPROVED", ask_and_answer("May I send it?", "approved"))
        self.assertIn("DENIED", ask_and_answer("May I delete it?", "denied"))
        self.assertEqual(self.get("/api/plugins/pm-hub/requests/1/answer", body={"decision": "maybe"})[0], 422)
        self.assertEqual(self.get("/api/plugins/pm-hub/requests", login=False)[0], 401)
        self.assertIn("plugin.pm-hub.requests.changed", page.events())

        # The owner writes in the chat instead.
        self.chat("second", ask("ask_owner", {"kind": "information", "subject": "Which colour?", "body": "For the logo."}))
        row = next(r for r in store.list_requests(path) if r["subject"] == "Which colour?")
        page.send(row["session_id"], "second", "Blue, please", "typed-1")
        self.until(lambda: self.request(row["id"])["status"] == "done", "The reply was not noticed")
        self.assertEqual(self.request(row["id"])["reply"], "Blue, please")

    def test_the_role_check_holds_through_the_bridge_and_in_a_subagent(self):
        path = store.database(HOME)
        store.add_project(path, "alpha", "Alpha")
        store.add_project(path, "beta", "Beta")
        store.set_agent(path, "default", "ceo")
        store.set_agent(path, "second", "project-manager", "alpha")
        self.addCleanup(store.remove_agent, path, "default")
        self.addCleanup(store.remove_agent, path, "second")

        def log(tool):
            return [(c["agent"], c["role"], c["outcome"]) for c in store.list_calls(path) if c["tool"] == tool]

        self.chat("default", ask("list_roles"))
        self.chat("second", ask("list_roles"))
        self.chat("second", ask("get_project", {"project": "beta"}))
        self.assertEqual(log("list_roles"), [("second", "project-manager", "refused"), ("default", "ceo", "ok")])
        self.assertEqual(log("get_project"), [("second", "project-manager", "refused")])

        # A subagent works for its parent and has the parent's role, no more.
        self.chat("second", "CALL delegate_task " + json.dumps({"goal": ask("list_roles")}))
        deadline = time.monotonic() + 20
        while len(log("list_roles")) < 3 and time.monotonic() < deadline:
            time.sleep(0.2)
        self.assertEqual(log("list_roles")[0], ("second", "project-manager", "refused"))
        self.assertEqual(len({c["session_id"] for c in store.list_calls(path) if c["tool"] == "list_roles"}), 3)

    def test_a_folder_opens_and_closes_in_the_same_chat(self):
        path, folders = store.database(HOME), HOME / "workspace" / "company" / "projects"
        for slug in ("one", "two"):
            store.add_project(path, slug, slug.title())
            (folders / slug).mkdir(parents=True)
        store.set_agent(path, "second", "project-manager", "one")
        self.addCleanup(store.remove_agent, path, "second")
        outside = HOME.parent / "papers"
        outside.mkdir()
        page = Page(self.port)
        self.addCleanup(page.close)
        session = page.call("session.create", {"profile": "second"})["stored_session_id"]
        api = "/api/plugins/pm-hub"
        self.tries = 0

        def tries(folder):
            """What the chat gets when it reads a file there, and whether it can write one."""
            self.tries += 1
            mark = f"try-{self.tries}."
            (folder / f"{mark}md").write_text(f"text of {mark}")
            page.send(session, "second", ask_all(("read_file", {"path": str(folder / f"{mark}md")}),
                                                 ("write_file", {"path": str(folder / f"new-{mark}md"), "content": "x"})),
                      f"grant-{mark}")
            read = self.until(lambda: next((text for tool, text in FakeModel.results
                                            if tool == "read_file" and mark in text), None), "No answer")
            new = folder / f"new-{mark}md"
            # Hermes sends both results together, so the write is done too.
            return f"text of {mark}" in read, new.exists()

        def grant(folder, mode, **more):
            page.send(session, "second", ask("request_access", {"path": str(folder), "mode": mode, "reason": "R"}),
                      f"ask-{folder.name}")
            row = self.until(lambda: next((r for r in store.list_requests(path) if r["purpose"] == "access"
                                           and r["status"] == "needs_you"), None), "No request arrived")
            route = f"{api}/requests/{row['id']}/answer"
            self.assertEqual(self.get(route, body={"decision": "approved", "ends_at": 1})[0], 422)
            status, saved = self.get(route, body={"decision": "approved", **more})
            self.assertEqual(status, 200)
            page.submit(saved["request"])
            self.until(lambda: self.request(row["id"])["status"] == "done", "The agent never finished with the answer")
            return row["id"]

        self.assertEqual(tries(folders / "two"), (False, False))
        first = grant(folders / "two", "read")
        self.assertEqual(tries(folders / "two"), (True, False))
        end = int(time.time() * 1000) + 600_000
        second = grant(outside, "read-write", ends_at=end)
        self.assertEqual(tries(outside), (True, True))
        listed = self.get(f"{api}/projects/one")[1]["grants"]
        self.assertEqual({(g["request"], g["folder"], g["mode"], g["ends_at"]) for g in listed},
                         {(first, str((folders / "two").resolve()), "read", None),
                          (second, str(outside.resolve()), "read-write", end)})
        for request in (first, second):
            self.assertEqual(self.get(f"{api}/grants/{request}/revoke", body={})[0], 200)
            self.assertEqual(self.get(f"{api}/grants/{request}/revoke", body={})[0], 409)
        self.assertEqual(tries(folders / "two"), (False, False))
        self.assertEqual(tries(outside), (False, False))
        self.assertEqual(self.get(f"{api}/projects/one")[1]["grants"], [])

    def test_requests_from_two_agents_reach_the_ceo_inbox(self):
        path, route = store.database(HOME), "/api/plugins/pm-hub/requests"
        store.add_project(path, "delta", "Delta")
        store.set_agent(path, "default", "ceo")
        store.set_agent(path, "second", "project-manager", "delta")
        self.addCleanup(store.remove_agent, path, "default")
        self.addCleanup(store.remove_agent, path, "second")
        for agent in ("default", "second"):
            self.chat(agent, ask("ask_owner", {"kind": "approval", "subject": f"Inbox {agent}", "body": "Details."}))

        def inbox(query=""):
            status, body = self.get(route + query)
            self.assertEqual(status, 200)
            return {(row["agent"], row["project_name"], row["status"], bool(row["session_id"]))
                    for row in body["requests"] if row["subject"].startswith("Inbox ")}

        # The page asks through whichever agent is selected: same rows, or a refusal without the plugin.
        self.assertEqual(inbox(), {("default", None, "needs_you", True), ("second", "Delta", "needs_you", True)})
        self.assertEqual(inbox("?profile=second"), inbox())
        self.assertEqual(self.get(f"{route}?profile=without")[0], 404)
        self.assertEqual(self.get(route, login=False)[0], 401)

        # The Webapp gets the page half from the server, copied out of the package.
        root = self.get("/api/desktop-plugins/root")[1]["root"]
        published = Path(root) / "pm-hub" / "plugin.js"
        self.assertEqual(published.read_text(), (PACKAGE / "desktop" / "plugin.js").read_text())

    def test_there_is_no_ping_any_more(self):
        FakeModel.results.clear()
        self.chat("second", ask("pm_ping"))
        self.assertIn("'pm_ping' is not a known tool name", FakeModel.results[-1][1])
        self.assertEqual([c for c in store.list_calls(store.database(HOME)) if c["tool"] == "pm_ping"], [])
        self.assertEqual(self.get("/api/plugins/pm-hub/pings")[0], 404)


if __name__ == "__main__":
    unittest.main()
