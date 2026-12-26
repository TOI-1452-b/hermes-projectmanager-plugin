"""The whole path on a real gateway: two agents call pm_ping in a chat, the REST route shows both rows.

The model is a small local stand-in that always answers "ping" with a call to pm_ping.
"""

import json
import os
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

PACKAGE = Path(__file__).parent.parent / "pm-hub"
HOME = Path(os.environ["HERMES_HOME"])
HERMES = [os.environ["HERMES_TEST_PYTHON"], "-m", "hermes_cli.main"]


class FakeModel(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def do_GET(self):
        self._send("application/json", json.dumps({"data": [{"id": "fake", "context_length": 200000}]}))

    def do_POST(self):
        request = json.loads(self.rfile.read(int(self.headers["content-length"])))
        last = request["messages"][-1]
        message, finish = {"role": "assistant", "content": "Done."}, "stop"
        # Hermes offers plugin tools through its tool_call bridge, not one by one.
        if last["role"] == "user" and "ping" in json.dumps(last["content"]) and request.get("tools"):
            call = {"name": "tool_call", "arguments": json.dumps({"calls": [{"name": "pm_ping", "arguments": {}}]})}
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


class GatewayTest(unittest.TestCase):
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
        gateway = subprocess.Popen(
            [*HERMES, "gateway", "run", "--force"], stdout=cls.log, stderr=subprocess.STDOUT,
            env={**os.environ, "HERMES_WEBAPP_DIST": str(page)},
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
    def get(cls, path, login=True):
        token = HOME / "webapp" / "session-token"
        headers = {"X-Hermes-Session-Token": token.read_text().strip()} if login and token.exists() else {}
        try:
            request = urllib.request.Request(f"http://127.0.0.1:{cls.port}{path}", headers=headers)
            with urllib.request.urlopen(request, timeout=30) as reply:
                return reply.status, json.load(reply)
        except urllib.error.HTTPError as error:
            return error.code, None
        except OSError:
            return 0, None

    def test_pings_from_two_agents_reach_the_page_route(self):
        for agent in ("default", "second"):
            chat = subprocess.run([*HERMES, "-p", agent, "-z", "ping the hub"], capture_output=True, text=True, timeout=60)
            self.assertEqual(chat.returncode, 0, chat.stderr)

        status, body = self.get("/api/plugins/pm-hub/pings")
        self.assertEqual(status, 200)
        self.assertEqual([ping["agent"] for ping in body["pings"]], ["second", "default"])
        self.assertTrue(all(ping["session_id"] and ping["created_at"] for ping in body["pings"]))

        # The page asks through whichever agent is selected: same rows, or a refusal without the plugin.
        self.assertEqual(self.get("/api/plugins/pm-hub/pings?profile=second"), (200, body))
        self.assertEqual(self.get("/api/plugins/pm-hub/pings?profile=without")[0], 404)
        self.assertEqual(self.get("/api/plugins/pm-hub/pings", login=False)[0], 401)

        # The Webapp gets the page half from the server, copied out of the package.
        root = self.get("/api/desktop-plugins/root")[1]["root"]
        published = Path(root) / "pm-hub" / "plugin.js"
        self.assertEqual(published.read_text(), (PACKAGE / "desktop" / "plugin.js").read_text())


if __name__ == "__main__":
    unittest.main()
