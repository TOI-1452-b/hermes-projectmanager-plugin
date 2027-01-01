"""Deleting a project with its agents: the server's decisions in a made-up home, then the whole way on a real gateway."""

import base64
import importlib.util
import io
import json
import os
import shutil
import sqlite3
import tempfile
import time
import unittest
import urllib.error
import urllib.request
import zipfile
from pathlib import Path
from unittest.mock import patch

import test_gateway as g
import test_setup
from test_gateway import HOME, PACKAGE, ask, store

API = "/api/plugins/pm-hub"


def load(name):
    spec = importlib.util.spec_from_file_location(f"pm_hub_{name}", PACKAGE / "dashboard" / f"{name}.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


deletion = load("deletion")


def picture(root):
    """Every file and link below a folder, with its content."""
    return {str(path.relative_to(root)): os.readlink(path) if path.is_symlink() else path.read_bytes()
            for path in sorted(root.rglob("*")) if path.is_symlink() or path.is_file()}


class ServerTest(unittest.TestCase):
    """No Hermes here: the homes of the agents hold only what the deletion reads."""

    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.home = Path(temporary.name).resolve() / "home"
        self.path = store.database(self.home)
        self.folders = self.home / "workspace" / "company" / "projects"
        self.make_agent("ceo", "none")
        self.make_agent("pm-stranger", "none")  # looks like ours, but is not on record
        with store._open(self.path) as db:
            db.execute("INSERT INTO agents (agent, role) VALUES ('ceo', 'ceo')")
        for slug in ("alpha", "alpha-2"):
            self.make_project(slug)
        store.archive_project(self.path, "alpha", True)

    def make_agent(self, name, slug, chat=None):
        own = self.home / "profiles" / name
        (own / "cron").mkdir(parents=True)
        (own / "SOUL.md").write_text(f"Your project folder is {self.folders / slug}\nThe brief is there.")
        (own / "cron" / "jobs.json").write_text('{"jobs": []}')
        with self.chats(name) as db:
            db.executescript("CREATE TABLE sessions (id TEXT, parent_session_id TEXT);"
                             "CREATE TABLE state_meta (key TEXT, value TEXT);"
                             "CREATE TABLE session_turn_leases (conversation_id TEXT, expires_at REAL)")
            db.execute("INSERT INTO sessions VALUES (?, NULL)", (chat or f"chat-{name}",))
        return own

    def chats(self, agent):
        connection = sqlite3.connect(self.home / "profiles" / agent / "state.db")
        self.addCleanup(connection.close)
        return connection

    def make_project(self, slug):
        """The rows a finished setup leaves, with one request, one open question and one grant."""
        agent = f"pm-{slug}"
        store.add_project(self.path, slug, slug.title())
        with store._open(self.path) as db:
            db.execute("INSERT INTO agents (agent, role, project, chat_session, started_at) VALUES (?, 'project-manager', ?, ?, 1)",
                       (agent, slug, f"chat-{agent}"))
        self.make_agent(agent, slug)
        (self.folders / slug / "work").mkdir(parents=True)
        (self.folders / slug / "brief.md").write_text("# Goal")
        (self.folders / slug / "work" / ".hidden").write_text("12345")
        ask_owner = (self.path, agent, "project-manager", slug, "s", "approval", "normal")
        store.add_request(*ask_owner, "Question", "Body")
        row, _ = store.add_request(*ask_owner, "Access", "Body", "access", {"folder": "/x", "mode": "read"})
        store.answer_request(self.path, row["id"], "approved")
        plan, _ = store.add_request(*ask_owner, "Plan", "Body", "plan")
        store.answer_request(self.path, plan["id"], "approved")

    def project(self, slug="alpha"):
        return store.list_projects(self.path, only=slug)[0]

    def preview(self, slug="alpha"):
        return deletion.preview(store, self.path, self.home, self.project(slug))

    def advance(self, name="Alpha", shown=("pm-alpha",), did=None, error=None, slug="alpha"):
        return deletion.advance(store, self.path, self.home, self.project(slug), name, list(shown), did, error)

    def remove_agent(self, name="pm-alpha"):
        """What Hermes does."""
        shutil.rmtree(self.home / "profiles" / name)
        (self.home / "profiles" / ".deleted").mkdir(exist_ok=True)
        (self.home / "profiles" / ".deleted" / name).write_text("deleted\n")

    def run_all(self, **more):
        self.assertEqual(self.advance(**more), {"todo": {"agent": "pm-alpha"}})
        self.remove_agent()
        return self.advance(did="agent:pm-alpha", **more)

    def refused(self, *given, **more):
        before, rows = picture(self.home / "workspace"), store.list_deletions(self.path)
        with self.assertRaises(deletion.Refused) as caught:
            self.advance(*given, **more)
        self.assertEqual((picture(self.home / "workspace"), store.list_deletions(self.path)), (before, rows))
        return str(caught.exception)

    def rows(self, slug):
        """Everything the database says about one project."""
        with store._open(self.path) as db:
            requests = [tuple(r) for r in db.execute("SELECT * FROM owner_requests WHERE project = ?", (slug,))]
            return [requests, *([tuple(r) for r in db.execute(f"SELECT * FROM {rest}", (slug,))] for rest in (
                "projects WHERE slug = ?", "agents WHERE project = ?", "work WHERE project = ?",
                "grants WHERE request IN (SELECT id FROM owner_requests WHERE project = ?)"))]

    def test_only_this_project_and_its_agent_go(self):
        outside = self.home.parent / "outside"
        outside.mkdir()
        (outside / "mine.txt").write_text("mine")
        (self.folders / "alpha" / "work" / "link").symlink_to(outside)
        found = self.preview()
        self.assertEqual((found["folder"]["files"], found["folder"]["size"], found["folder"]["links"]), (2, 11, 1))
        self.assertEqual(found["record"], {"requests": 3, "grants": 1, "tasks": 0, "reports": 0})
        [agent] = found["agents"]
        self.assertEqual({k: agent[k] for k in ("agent", "action", "chats", "jobs", "channels", "working")},
                         {"agent": "pm-alpha", "action": "delete", "chats": 1, "jobs": 0, "channels": [], "working": False})
        self.assertEqual(found["stays"], {"ceo": "ceo", "projects": 1, "agents": 3})

        others = [self.home / "profiles" / name for name in ("ceo", "pm-stranger", "pm-alpha-2")]
        others += [self.folders / "alpha-2", outside]
        before, rows = [picture(path) for path in others], self.rows("alpha-2")
        done = self.run_all()["finished"]
        self.assertEqual((done["name"], done["files"], done["agents"]), ("Alpha", 2, 1))
        self.assertFalse((self.folders / "alpha").exists())
        self.assertEqual(self.rows("alpha"), [[]] * 5)
        self.assertEqual(([picture(path) for path in others], self.rows("alpha-2")), (before, rows))
        self.assertEqual([row["agent"] for row in store.list_agents(self.path)], ["ceo", "pm-alpha-2"])
        [line] = store.list_deletions(self.path)
        self.assertEqual([line[k] for k in ("project", "plan", "step", "error")], [None] * 4)
        self.assertEqual((line["name"], line["files"], line["agents"], line["finished_at"] > 0), ("Alpha", 2, 1, True))

    def test_the_tasks_and_their_news_go(self):
        for slug in ("alpha", "alpha", "alpha-2"):
            task, _ = store.add_task(self.path, slug, f"T{len(store.list_tasks(self.path))}", "D", f"pm-{slug}", "")
            store.change_task(self.path, slug, task["id"], lambda row: {
                "status": "in_progress", "news": [("ceo", "", f"news of {row['project']}", False)]})
        self.assertEqual(self.preview()["record"]["tasks"], 2)
        self.assertIn("finished", self.run_all())
        self.assertEqual([row["project"] for row in store.list_tasks(self.path)], ["alpha-2"])
        self.assertEqual(store.take_news(self.path, "ceo"), ["news of alpha-2"])

    def test_an_agent_with_a_task_in_another_project_stays(self):
        store.add_task(self.path, "alpha-2", "T", "D", "pm-alpha", "")
        [agent] = self.preview()["agents"]
        self.assertEqual(agent["action"], "keep")
        self.assertIn("another project", agent["why"])
        self.assertIn("finished", self.advance(shown=[]))
        self.assertTrue((self.home / "profiles" / "pm-alpha").exists())

    def test_the_employees_go_with_their_project(self):
        def hire(agent, slug, mode="worker", extra=None, target=None, ready=True):
            store.begin_hire(self.path, agent, slug, mode, "v", agent, "J", extra, target, "CEO")
            if ready:
                self.make_agent(agent, slug)
                store.finish_hire(self.path, agent)

        store.archive_project(self.path, "alpha", False)
        hire("emp-working", "alpha")
        hire("emp-released", "alpha")
        hire("emp-half", "alpha", ready=False)  # Hermes was stopped before it existed
        hire("emp-other", "alpha-2", "extended", "read_project", "alpha")
        store.release_employee(self.path, "emp-released")
        store.archive_project(self.path, "alpha", True)
        shown = [a["agent"] for a in self.preview()["agents"]]
        self.assertEqual(set(shown), {"pm-alpha", "emp-working", "emp-released", "emp-half"})
        self.assertIn("not in the list you saw", self.refused())  # the owner has to see all of them
        done, gone = self.advance(shown=shown), set()
        while "agent" in done.get("todo", {}):
            agent = done["todo"]["agent"]
            gone.add(agent)
            self.remove_agent(agent)
            done = self.advance(shown=shown, did=f"agent:{agent}")
        self.assertEqual(gone, {"pm-alpha", "emp-working", "emp-released"})
        self.assertEqual([row["agent"] for row in store.list_employees(self.path)], ["emp-other"])
        self.assertEqual((store.list_projects(self.path, only="alpha"), store.staff_log(self.path, "alpha")), ([], []))
        self.assertIsNone(store.find_agent(self.path, "emp-released"))
        # Nobody keeps an access to a folder that is gone.
        self.assertEqual(store.find_agent(self.path, "emp-other")["role"], "worker")

    def test_what_the_server_refuses(self):
        for name in ("", "alpha", "Alpha ", "Alpha-2"):
            self.assertIn("does not match", self.refused(name))
        self.assertIn("not in the list you saw", self.refused(shown=[]))
        store.archive_project(self.path, "alpha", False)
        self.assertIn("Archive the project first", self.refused())
        with self.assertRaises(deletion.Refused):
            self.preview()

    def test_a_working_agent_stops_it(self):
        with self.chats("pm-alpha") as db:
            db.execute("INSERT INTO session_turn_leases VALUES ('chat-pm-alpha', ?)", (time.time() + 200,))
        self.assertTrue(self.preview()["agents"][0]["working"])
        self.assertIn("working right now", self.refused())
        with self.chats("pm-alpha") as db:
            db.execute("UPDATE session_turn_leases SET expires_at = ?", (time.time() - 1,))
        self.assertEqual(self.advance(), {"todo": {"agent": "pm-alpha"}})
        # It begins to work between two steps.
        with self.chats("pm-alpha") as db:
            db.execute("UPDATE session_turn_leases SET expires_at = ?", (time.time() + 200,))
        self.assertEqual(self.advance()["failed"]["step"], "check")
        self.assertTrue((self.folders / "alpha" / "brief.md").exists())
        # Not knowing is not the same as "nobody works".
        (self.home / "profiles" / "pm-alpha" / "state.db").write_text("broken" * 999)
        self.assertIn("cannot be read", self.advance()["failed"]["error"])

    def test_goals_and_jobs_stand_still_first(self):
        jobs = self.home / "profiles" / "pm-alpha" / "cron" / "jobs.json"
        jobs.write_text(json.dumps({"jobs": [{"id": "j1", "enabled": True}, {"id": "j2", "enabled": False, "state": "paused"}]}))
        with self.chats("pm-alpha") as db:
            db.executemany("INSERT INTO state_meta VALUES (?, ?)", [
                ("goal:chat-pm-alpha", '{"status": "active"}'), ("goal:gone", '{"status": "active"}')])
        self.assertEqual(self.preview()["agents"][0]["jobs"], 2)
        todo = {"goals": [{"agent": "pm-alpha", "session_id": "chat-pm-alpha", "goal": "pause"}],
                "jobs": [{"agent": "pm-alpha", "id": "j1"}]}
        self.assertEqual(self.advance(), {"todo": {"stop": todo}})
        failed = self.advance(did="stop", error="Hermes is away")["failed"]
        self.assertEqual((failed["step"], failed["error"], failed["done"]), ("stop", "Hermes is away", ["check"]))
        jobs.write_text('{"jobs": []}')
        with self.chats("pm-alpha") as db:
            db.execute("DELETE FROM state_meta")
        self.assertEqual(self.advance(did="stop"), {"todo": {"agent": "pm-alpha"}})
        with store._open(self.path) as db:
            self.assertEqual({(r["status"], r["reply"]) for r in db.execute(
                "SELECT * FROM owner_requests WHERE project = 'alpha'")}, {("done", "Project deleted")})
            self.assertEqual([r["revoked_at"] is not None for r in db.execute(
                "SELECT g.* FROM grants g JOIN owner_requests r ON r.id = request ORDER BY project")], [True, False])

    def test_channels_come_from_the_settings_and_the_gateway(self):
        (self.home / "profiles" / "pm-alpha" / "config.yaml").write_text(
            "platforms:\n  telegram:\n    enabled: true\n  slack:\n    enabled: false\n")
        (self.home / "gateway_state.json").write_text(json.dumps(
            {"platforms": {"pm-alpha:discord": {}, "pm-alpha-2:signal": {}, "email": {}}}))
        self.assertEqual(self.preview()["agents"][0]["channels"], ["discord", "telegram"])

    def judged(self):
        [agent] = self.preview()["agents"]
        return agent["action"], agent["why"]

    def test_an_agent_that_is_not_surely_ours_stays(self):
        own = self.home / "profiles" / "pm-alpha"

        def change(sql):
            with store._open(self.path) as db:
                db.execute(sql)

        # Named by another project too.
        change("UPDATE work SET agent = 'pm-alpha' WHERE project = 'alpha-2'")
        self.assertEqual(self.judged()[0], "keep")
        self.assertIn("another project", self.judged()[1])
        change("UPDATE work SET agent = 'pm-alpha-2' WHERE project = 'alpha-2'")
        self.assertEqual(self.judged()[0], "delete")
        # It got its role later.
        change("UPDATE agents SET created_here = 0 WHERE agent = 'pm-alpha'")
        self.assertIn("did not create it", self.judged()[1])
        change("UPDATE agents SET created_here = 1 WHERE agent = 'pm-alpha'")
        # Somebody deleted ours and made a new agent with the same name.
        shutil.rmtree(own)
        self.make_agent("pm-alpha", "alpha-2", chat="other")
        self.assertEqual(self.judged()[0], "keep")
        self.assertIn("not certain", self.judged()[1])
        before = picture(own)
        self.assertEqual(self.advance(shown=[])["finished"]["agents"], 0)
        self.assertEqual(picture(own), before)
        self.assertIsNone(store.find_agent(self.path, "pm-alpha"))

    def test_without_yaml_the_pages_work_and_nothing_is_deleted(self):
        (self.home / "profiles" / "ceo" / "profile.yaml").write_text("previous_names: []\n")
        with patch.dict("sys.modules", yaml=None):
            self.assertIsNone(load("deletion").state(None))
            self.assertIn("Select the default agent", self.refused())
            with self.assertRaises(deletion.Refused):
                self.preview()

    def test_a_renamed_a_linked_and_a_missing_agent(self):
        own, new = self.home / "profiles" / "pm-alpha", self.home / "profiles" / "helper"
        own.rename(new)
        (new / "profile.yaml").write_text("previous_names:\n- pm-alpha\n")
        self.assertEqual(self.judged()[0], "gone")
        self.assertIn("now called helper", self.judged()[1])
        # A later agent with the old name, made from ours: its role text is the same, its chats are not.
        self.make_agent("pm-alpha", "alpha", chat="other")
        self.assertEqual(self.judged()[0], "keep")
        shutil.rmtree(own)
        own.symlink_to(self.home / "profiles" / "pm-alpha-2")
        self.assertIn("is a link", self.judged()[1])
        own.unlink()
        before = picture(new)
        self.assertEqual(self.advance(shown=[])["finished"]["agents"], 0)
        self.assertEqual(picture(new), before)

    def test_an_agent_that_never_started_is_known_by_its_role_text(self):
        with store._open(self.path) as db:
            db.execute("UPDATE agents SET chat_session = NULL")
        self.assertEqual(self.judged()[0], "delete")
        (self.home / "profiles" / "pm-alpha" / "SOUL.md").write_text(f"folder {self.folders / 'alpha-2'}")
        self.assertEqual(self.judged()[0], "keep")

    def test_a_path_or_a_link_that_leads_away_is_refused(self):
        for slug in ("", ".", "..", "../company", "a/b", "a\\b", "a\0b", "/etc"):
            with self.subTest(slug), self.assertRaises(deletion.Refused):
                deletion.folder(self.home, slug)
        other = self.home.parent / "other"
        other.mkdir()
        (other / "alpha").mkdir()
        (other / "alpha" / "mine.txt").write_text("mine")
        shutil.rmtree(self.folders / "alpha")
        for target in (other / "alpha", self.folders / "alpha-2"):
            (self.folders / "alpha").symlink_to(target)
            self.assertIn("link", self.refused())
            with self.assertRaises(deletion.Refused):
                deletion.pack(self.home, "alpha")
            (self.folders / "alpha").unlink()
        # The folder above is a link.
        self.folders.rename(self.home / "moved")
        self.folders.symlink_to(other)
        self.assertIn("link", self.refused())
        self.assertEqual((other / "alpha" / "mine.txt").read_text(), "mine")
        self.assertTrue((self.home / "profiles" / "pm-alpha" / "SOUL.md").exists())

    def test_a_failure_in_every_step_is_kept_and_can_be_retried(self):
        broken = {"grants": (store, "revoke_project_grants"), "requests": (store, "close_project_requests"),
                  "tasks": (store, "delete_project_tasks"), "folder": (deletion.shutil, "rmtree"),
                  "record": (store, "finish_deletion")}
        order = list(deletion.STEPS)
        for step in ("grants", "requests", "tasks"):
            with patch.object(*broken[step], side_effect=OSError(f"no {step}")):
                failed = self.advance()["failed"]
            self.assertEqual((failed["step"], failed["error"]), (step, f"no {step}"))
            self.assertEqual(failed["done"], order[:order.index(step)])
            self.assertEqual(self.preview()["deletion"], failed)
        self.assertEqual(self.advance(), {"todo": {"agent": "pm-alpha"}})
        failed = self.advance(did="agent:pm-alpha", error="Hermes is away")["failed"]
        self.assertEqual((failed["step"], failed["error"], failed["removed"]), ("agents", "Hermes is away", []))
        # Hermes began with the agent and stopped half way: the files that prove who it is are gone.
        (self.home / "profiles" / ".deleted").mkdir()
        (self.home / "profiles" / ".deleted" / "pm-alpha").write_text("incomplete\n")
        (self.home / "profiles" / "pm-alpha" / "state.db").unlink()
        (self.home / "profiles" / "pm-alpha" / "SOUL.md").unlink()
        self.assertEqual(self.judged()[0], "delete")
        self.assertEqual(self.advance(), {"todo": {"agent": "pm-alpha"}})
        self.remove_agent()
        for step in ("folder", "record"):
            with patch.object(*broken[step], side_effect=sqlite3.OperationalError(f"no {step}")):
                failed = self.advance(shown=[])["failed"]
            self.assertEqual((failed["step"], failed["removed"]), (step, ["pm-alpha"]))
            self.assertEqual(self.project()["project"], "alpha")
            self.assertIsNone(store.list_deletions(self.path)[0]["finished_at"])
            if step == "folder":  # it went in part
                (self.folders / "alpha" / "brief.md").unlink()
        done = self.advance(shown=[])["finished"]
        self.assertEqual((done["files"], done["agents"]), (2, 1))
        self.assertEqual(len(store.list_deletions(self.path)), 1)

    def test_the_record_goes_completely_or_not_at_all(self):
        self.advance()
        self.remove_agent()
        with store._open(self.path) as db:
            db.execute("CREATE TRIGGER no BEFORE DELETE ON projects BEGIN SELECT RAISE(ABORT, 'no'); END")
        rows = self.rows("alpha")
        self.assertEqual(self.advance()["failed"]["step"], "record")
        self.assertEqual(self.rows("alpha"), rows)
        with store._open(self.path) as db:
            db.execute("DROP TRIGGER no")
        self.assertIn("finished", self.advance(shown=[]))

    def test_all_files_come_as_one_archive_in_parts(self):
        (self.folders / "alpha" / "big.bin").write_bytes(os.urandom(5_000_000))
        (self.folders / "alpha" / "link").symlink_to(self.home / "profiles")
        deletion.pack(self.home, "alpha")  # one that nobody fetches
        packed = deletion.pack(self.home, "alpha")
        self.assertEqual((packed["name"], packed["parts"]), ("alpha.zip", 2))
        data = b"".join(base64.b64decode(deletion.fetch(self.home, "alpha", packed["id"], i)) for i in range(2))
        with zipfile.ZipFile(io.BytesIO(data)) as archive:
            self.assertIsNone(archive.testzip())
            self.assertEqual({n for n in archive.namelist() if not n.endswith("/")},
                             {"alpha/brief.md", "alpha/big.bin", "alpha/work/.hidden"})
        for ident in (packed["id"], "../../x", "0" * 32):
            with self.assertRaises(OSError):
                deletion.fetch(self.home, "alpha", ident, 0)
        self.assertEqual(list((self.path.parent / "downloads").iterdir()), [])

    def test_a_database_of_an_older_version_counts_its_agents_as_created_here(self):
        with store._open(self.path) as db:
            db.execute("ALTER TABLE agents DROP COLUMN created_here")
        self.assertEqual({row["created_here"] for row in store.list_agents(self.path)}, {1})
        store.add_project(self.path, "beta", "Beta")
        store.set_agent(self.path, "later", "project-manager", "beta")
        self.assertEqual(store.find_agent(self.path, "later")["created_here"], 0)


class GatewayTest(g.Gateway):
    """Two projects made the way the page makes them, one deleted, on a real Hermes."""

    setUp = test_setup.SetupTest.setUp
    create, start = (vars(test_setup.SetupTest)[name] for name in ("create", "start"))

    def post(self, path, body=None, status=200):
        """Like the one of SetupTest, but a refusal is shown with its reason."""
        token = (HOME / "webapp" / "session-token").read_text().strip()
        request = urllib.request.Request(f"http://127.0.0.1:{self.port}{API}{path}", json.dumps(body or {}).encode(),
                                         {"X-Hermes-Session-Token": token, "content-type": "application/json"})
        try:
            with urllib.request.urlopen(request, timeout=60) as reply:
                got, answer = reply.status, json.load(reply)
        except urllib.error.HTTPError as error:
            got, answer = error.code, error.read().decode()
        self.assertEqual(got, status, f"{path}: {answer}")
        return answer

    def finish(self, setup):
        """Without what does not matter here: the agent's own settings, and the plugin in the agents that stay. Hermes
        builds a Python environment for each agent that has the plugin, which takes half a minute."""
        if setup["agent"] == "pm-throwaway":
            self.page.call("plugins.manage", {"action": "toggle", "name": "pm-hub", "enable": True, "profile": setup["agent"]})
        return self.post(f"/setups/{setup['id']}/finish")

    def hermes_deletes(self, agent):
        """The request behind ``host.deleteProfile``."""
        token = (HOME / "webapp" / "session-token").read_text().strip()
        request = urllib.request.Request(f"http://127.0.0.1:{self.port}/api/profiles/{agent}", method="DELETE",
                                         headers={"X-Hermes-Session-Token": token})
        with urllib.request.urlopen(request, timeout=90) as reply:
            json.load(reply)

    def test_a_project_goes_with_its_agent_and_everything_else_stays(self):
        self.finish(self.create())
        store.save_vault_check(self.path, "bitwarden", True)
        for name in ("Throwaway", "Real Work"):
            row, _ = store.add_request(self.path, "ceo", "ceo", None, "s", "approval", "normal", name, "B", "project",
                                       {"name": name, "goal": "G", "brief": "# Goal"})
            done = self.finish(self.create(row["id"]))
            chat = self.start(done["start"])
            if name == "Throwaway":
                session = chat
        self.page.call("profiles.create", {"name": "pm-stranger", "soul": "Mine", "no_alias": True})
        chat = {"session_id": session, "profile": "pm-throwaway"}
        self.until(lambda: not deletion.is_working(HOME / "profiles" / "pm-throwaway"), "The first turn never ended")
        self.page.call("cron.manage", {"action": "add", "name": "job", "schedule": "every 2h", "prompt": "x",
                                       "profile": "pm-throwaway"})
        self.page.call("session.resume", {**chat, "omit_messages": True})
        self.page.call("command.dispatch", {**chat, "name": "goal", "arg": "go on"})
        route = f"{API}/projects/throwaway/deletion"
        body = {"name": "Throwaway", "agents": ["pm-throwaway"]}

        self.assertEqual((self.get(route)[0], self.get(route, body=body)[0]), (409, 409))  # not archived
        self.post("/projects/throwaway/archive")
        self.assertEqual(self.get(route, login=False)[0], 401)
        self.post("/projects/throwaway/deletion", {**body, "name": "throwaway"}, status=409)
        preview = self.get(route)[1]
        [agent] = preview["agents"]
        self.assertEqual([agent[k] for k in ("agent", "action", "chats", "jobs", "channels")],
                         ["pm-throwaway", "delete", 1, 1, []])
        self.assertEqual((preview["folder"]["files"], preview["stays"]["ceo"]), (1, "ceo"))

        packed = self.post("/projects/throwaway/download")
        part = f"{API}/projects/throwaway/download/{packed['id']}?part=0"
        with zipfile.ZipFile(io.BytesIO(base64.b64decode(self.get(part)[1]["base64"]))) as archive:
            self.assertEqual(archive.read("throwaway/brief.md").strip(), b"# Goal")
        self.assertEqual(self.get(part)[0], 404)  # fetched to the end

        # While a turn runs nothing is deleted.
        original = g.FakeModel._send

        def slowly(model, kind, text):
            time.sleep(4 if "completion" in text else 0)
            original(model, kind, text)

        with patch.object(g.FakeModel, "_send", slowly):
            self.page.call("prompt.submit", {**chat, "text": "work", "submission_id": "slow"})
            self.until(lambda: self.get(route)[1]["agents"][0]["working"], "The running turn was not seen")
            self.post("/projects/throwaway/deletion", body, status=409)
            self.page.call("command.dispatch", {**chat, "name": "goal", "arg": "pause"})
            self.until(lambda: not self.get(route)[1]["agents"][0]["working"], "The turn never ended")
        # An active goal with no turn: setting one starts nothing, resuming one can.
        self.page.call("command.dispatch", {**chat, "name": "goal", "arg": "go on again"})

        real = HOME / "workspace" / "company" / "projects" / "real-work"
        souls = {name: (HOME / "profiles" / name / "SOUL.md").read_bytes() for name in ("ceo", "pm-real-work", "pm-stranger")}
        before = picture(real)
        answer, seen = self.post("/projects/throwaway/deletion", body), []
        self.post("/projects/throwaway/reopen", status=409)
        listed = {row["project"]: row["deletion"] for row in self.get(f"{API}/projects")[1]["projects"]}
        self.assertEqual((listed["throwaway"]["done"], listed["real-work"]), (["check"], None))
        while "todo" in answer:
            self.assertLess(len(seen), 5, seen)
            if agent := answer["todo"].get("agent"):
                seen.append(agent)
                self.hermes_deletes(agent)
                did = f"agent:{agent}"
            else:
                stop, did = answer["todo"]["stop"], "stop"
                seen.append((len(stop["goals"]), len(stop["jobs"])))
                for goal in stop["goals"]:
                    self.page.call("command.dispatch", {"session_id": goal["session_id"], "profile": goal["agent"],
                                                        "name": "goal", "arg": goal["goal"]})
                for job in stop["jobs"]:
                    self.page.call("cron.manage", {"action": "pause", "name": job["id"], "profile": job["agent"]})
            answer = self.post("/projects/throwaway/deletion", {**body, "did": did})
        self.assertEqual((answer["finished"]["files"], answer["finished"]["agents"]), (1, 1), answer)
        self.assertEqual(seen, [(1, 1), "pm-throwaway"])  # one goal, one job, then the agent

        names = {row["name"] for row in self.page.call("profiles.list", {})["profiles"]}
        self.assertEqual(names, {"default", "second", "without", "ceo", "pm-real-work", "pm-stranger"})
        self.assertFalse((HOME / "profiles" / "pm-throwaway").exists() or (real.parent / "throwaway").exists())
        self.assertEqual({name: (HOME / "profiles" / name / "SOUL.md").read_bytes() for name in souls}, souls)
        self.assertEqual(picture(real), before)
        self.assertTrue((HOME / "plugins" / "pm-hub" / "plugin.yaml").exists())  # behind the link in the agent
        listed = self.get(f"{API}/projects")[1]["projects"]
        self.assertEqual([(row["project"], row["deletion"]) for row in listed], [("real-work", None)])
        self.assertEqual(self.get(route)[0], 404)
        self.assertEqual(len(store.list_deletions(self.path)), 1)


if __name__ == "__main__":
    unittest.main()
