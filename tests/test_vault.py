"""The vault gate on a real gateway, with Hermes' real commands and a stand-in for the tool of 1Password."""

import json
import unittest

import test_gateway as g
from test_gateway import HOME, ask, store

API = "/api/plugins/pm-hub"


class VaultTest(g.Gateway):
    def setUp(self):
        self.page = g.Page(self.port)
        self.addCleanup(self.page.close)

    def post(self, path, body, status=200):
        got, answer = self.get(API + path, body=body)
        self.assertEqual(got, status, path)
        return answer

    def vault(self, *command):
        done = self.page.call("cli.exec", {"argv": ["-p", "default", "secrets", "onepassword", *command]})
        return done["code"], done["output"]

    def check_vault(self):
        """The marks of the checklist, and everything the page and the hub got to see."""
        status, sync = self.vault("status"), self.vault("sync")
        found = self.post("/vault/check", {"provider": "onepassword", "status": status[1], "sync_code": sync[0], "sync": sync[1]})
        return [found[mark] for mark in ("installed", "connected", "read")], found, json.dumps([found, status, sync])

    def test_projects_are_locked_until_the_test_read_passes(self):
        path = store.database(HOME)
        store.set_agent(path, "second", "ceo")
        session = self.page.call("session.create", {"profile": "second"})["stored_session_id"]
        wanted = ask("propose_project", {"name": "New", "goal": "G", "brief": "B"})

        def calls(outcome):
            return [call["tool"] for call in store.list_calls(path) if call["outcome"] == outcome]

        self.page.send(session, "second", wanted, "v1")
        self.until(lambda: calls("refused") == ["propose_project"], "The proposal was not refused")
        self.page.send(session, "second", ask("start_vault_setup", {"provider": "onepassword"}), "v2")
        self.until(lambda: calls("ok") == ["start_vault_setup"], "The CEO could not open the window")
        # A proposal from before this version. It still waits, and its approval creates nothing.
        old, _ = store.add_request(path, "second", "ceo", None, session, "approval", "normal", "Old?", "B", "project",
                                   {"name": "Old", "goal": "G", "brief": "B"})

        op, env = HOME.parent / "op", HOME / ".env"
        op.write_text("""#!/bin/sh
case "$1" in --version) echo 2.44.0;; read) [ "$OP_SERVICE_ACCOUNT_TOKEN" = the-token ] && echo the-secret && exit 0; echo "no access" >&2; exit 1;; *) exit 1;; esac
""")
        op.chmod(0o755)
        before = env.read_text() if env.exists() else ""
        env.write_text(f"{before}\nOP_SERVICE_ACCOUNT_TOKEN=wrong\n")
        self.assertEqual(self.vault("setup", "--binary-path", str(op))[0], 0)
        self.assertEqual(self.vault("set", "PM_HUB_VAULT_TEST", "op://Hermes/Test/password")[0], 0)
        marks, found, _ = self.check_vault()  # Hermes itself ends with 0 here
        self.assertEqual((marks, found["tell"]), ([True, True, False], None))
        self.assertIn("no access", found["detail"])
        self.assertFalse(self.get(f"{API}/projects")[1]["vault"]["connected"])
        self.post("/setups", {"request": old["id"]}, status=409)
        env.write_text(f"{before}\nOP_SERVICE_ACCOUNT_TOKEN=the-token\n")
        marks, found, seen = self.check_vault()
        self.assertEqual((marks, found["tell"]["session_id"]), ([True] * 3, session))
        self.assertNotRegex(seen, "the-token|the-secret")
        self.assertTrue(self.get(f"{API}/projects")[1]["vault"]["connected"])
        self.page.send(session, "second", f"{found['tell']['message']} {wanted.replace('New', 'Newer')}", "v3")
        self.until(lambda: "propose_project" in calls("ok"), "The proposal was still refused")


if __name__ == "__main__":
    unittest.main()
