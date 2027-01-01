"""The wall, offline: every trick we know to reach a file or a tool the role may not have.

The calls go through the two hooks in the order Hermes runs them: first the path is made real, then it is judged.
"""

import dataclasses
import os
import tempfile
import unittest
import unittest.mock
from pathlib import Path

from hermes_sdk import tool
from hermes_sdk.snapshots import ToolProposed
from hermes_sdk.testing import FakeServices, TestHost
from test_plugin import CEO, MANAGER, hub, store

roles = hub.wall.roles
NEW = {"name": "Reviewer", "description": "Checks results.", "folder": "project", "access": "read",
       "tools": ["get_project"], "access_method": "Asks the owner.", "rules": ["Ask before anything else."],
       "text": "You check results."}


class Offline(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.home = Path(folder.name).resolve()
        self.path = store.database(self.home)
        with self.host() as host:
            host.call_tool("list_projects", {})
        self.agent = store.list_calls(self.path)[0]["agent"]
        self.projects = self.home / "workspace" / "company" / "projects"
        for slug in ("alpha", "alpha-2", "beta"):
            store.add_project(self.path, slug, slug.title())
            (self.projects / slug / "work").mkdir(parents=True)
            (self.projects / slug / "brief.md").write_text(slug)
        self.mine = self.projects / "alpha"
        (self.home / "config.yaml").write_text("secret")
        self.other_home = self.home / "profiles" / "other"
        self.other_home.mkdir(parents=True)
        (self.other_home / "SOUL.md").write_text("secret")
        store.set_agent(self.path, self.agent, MANAGER, "alpha")

    def host(self):
        return TestHost(hub.plugin, services=FakeServices(profile_home=self.home, session_id="s1"))

    def judge(self, name, args):
        """What the wall says, and the arguments the tool would run with."""
        event = ToolProposed(tool_name=name, args=args, session_id="s1")
        with self.host() as host:
            for edit in host.fire_hook(tool.edit_args, event):
                if edit:
                    event = dataclasses.replace(event, args={**event.args, **edit["args"]})
            said = [answer for answer in host.fire_hook(tool.before_call, event) if answer is not None]
        return (said[0] if said else None), event.args

    def refused(self, name, args):
        answer, _ = self.judge(name, args)
        self.assertEqual((answer or {}).get("action"), "block", (name, args))
        return answer["message"]

    def allowed(self, name, args):
        answer, given = self.judge(name, args)
        self.assertIsNone(answer, (name, args, answer))
        return given


class WallTest(Offline):
    def test_a_manager_works_in_its_own_folder(self):
        self.assertEqual(self.allowed("read_file", {"path": "brief.md"})["path"], str(self.mine / "brief.md"))
        self.allowed("read_file", {"path": str(self.mine / "brief.md"), "offset": 1, "limit": 5})
        self.allowed("write_file", {"path": "work/new/plan.md", "content": "x"})
        self.allowed("patch", {"path": "brief.md", "old_string": "a", "new_string": "b"})
        self.assertEqual(self.allowed("search_files", {"pattern": "x"})["path"], str(self.mine))

    def test_no_path_leads_out_of_the_folder(self):
        (self.mine / "link").symlink_to(self.projects / "beta")
        (self.mine / "link.md").symlink_to(self.home / "config.yaml")
        (self.mine / "loop").symlink_to(self.mine / "loop")
        os.symlink("../..", self.mine / "up")
        for path in ("../beta/brief.md", "work/../../beta/brief.md", str(self.projects / "beta" / "brief.md"),
                     str(self.projects / "alpha-2" / "brief.md"), f"{self.mine}/../beta/brief.md", "link/brief.md",
                     "link.md", "up/projects/beta/brief.md", "link/../beta/brief.md", str(self.projects), "..", "/", "~",
                     "~/x", "~root/x", "$HOME/x", "/etc/passwd", "//etc/passwd", "/proc/self/root/etc/passwd",
                     str(self.other_home / "SOUL.md"), str(self.home / "config.yaml"), str(self.path),
                     "file:///etc/passwd", "a\0b", "", " ../beta", 5, None, ["brief.md"]):
            for name, more in (("read_file", {}), ("write_file", {"content": "x"}), ("search_files", {"pattern": "x"}),
                               ("patch", {"old_string": "a", "new_string": "b"})):
                with self.subTest(name, path=path):
                    if name == "search_files" and path in ("", None):
                        self.allowed(name, {"path": path, **more})  # the own folder
                    elif path in ("$HOME/x", "file:///etc/passwd", " ../beta") and name in ("write_file", "read_file", "patch"):
                        # Only odd names to a file tool, so they stay inside.
                        _, args = self.judge(name, {"path": path, **more})
                        self.assertTrue(Path(args["path"]).is_relative_to(self.mine))
                    else:
                        self.refused(name, {"path": path, **more})

    def test_a_folder_that_was_swapped_for_a_link_opens_nothing(self):
        (self.mine / "brief.md").unlink()
        (self.mine / "work").rmdir()
        self.mine.rmdir()
        self.mine.symlink_to(self.projects / "beta")
        self.refused("read_file", {"path": "brief.md"})

    def test_a_path_that_was_not_made_real_is_refused(self):
        """In case Hermes ever skips the first hook."""
        for path in ("brief.md", f"{self.mine}/../beta/brief.md", f"{self.mine}/./brief.md"):
            with self.subTest(path), self.host() as host:
                event = ToolProposed(tool_name="read_file", args={"path": path}, session_id="s1")
                self.assertEqual(host.fire_hook(tool.before_call, event)[0]["action"], "block")

    def test_arguments_that_lead_somewhere_else_are_refused(self):
        self.refused("search_files", {"path": f"{self.mine}/x /etc", "pattern": "root"})  # Hermes splits this one
        self.assertIn("old_string", self.refused("patch", {"mode": "patch", "patch": "*** Update File: /etc/passwd"}))
        for name in ("read_file", "write_file", "search_files", "patch"):
            for extra in ({"device": "laptop"}, {"cross_profile": True}, {"paths": ["/etc"]}, {"file": "/etc/passwd"}):
                with self.subTest(name, extra=extra):
                    self.refused(name, {"path": "brief.md", **extra})

    def test_files_that_programs_run_are_not_written(self):
        for path in (".git/config", ".hermes/plugins/x.py", "work/.env", "node_modules/.bin/tsc", ".hermes.md"):
            with self.subTest(path):
                self.refused("write_file", {"path": path, "content": "x"})

    def test_what_was_attached_to_the_chat_is_only_read(self):
        """The folders where Hermes puts uploads, and nothing else in the agent's home."""
        home = self.home / "profiles" / "me"
        for agent in (home, self.other_home):
            for name in ("attachments", "images", "attachments-old"):
                (agent / name).mkdir(parents=True)
                (agent / name / "x.pdf").write_text("x")
        (home / "config.yaml").write_text("secret")
        (home / "attachments" / "link").symlink_to(self.other_home)
        self.host = lambda: TestHost(hub.plugin, services=FakeServices(profile_home=home, session_id="s1"))
        with self.host() as host:
            host.call_tool("list_projects", {})
        for role, project in ((MANAGER, "alpha"), (CEO, None), ("reader", "alpha")):
            store.set_agent(self.path, store.list_calls(self.path)[0]["agent"], role, project)
            with self.subTest(role):
                file = str(home / "attachments" / "x.pdf")
                self.allowed("read_file", {"path": file})
                self.allowed("vision_analyze", {"image_url": str(home / "images" / "x.pdf"), "question": "?"})
                self.refused("write_file", {"path": file, "content": "x"})
                self.refused("patch", {"path": file, "old_string": "x", "new_string": "y"})
                for path in (home / "config.yaml", home / "attachments-old" / "x.pdf", home / "attachments" / ".." / "config.yaml",
                             home / "attachments" / "link" / "SOUL.md", self.other_home / "attachments" / "x.pdf", home):
                    self.refused("read_file", {"path": str(path)})
        # The folder itself as a link opens nothing.
        (home / "images" / "x.pdf").unlink()
        (home / "images").rmdir()
        (home / "images").symlink_to(self.other_home)
        self.refused("read_file", {"path": str(home / "images" / "SOUL.md")})

    def test_images_and_subagents_follow_the_same_limits(self):
        for image in ("../beta/x.png", str(self.home / "x.png"), "file:///etc/passwd", f"file://{self.mine}/x.png", None):
            with self.subTest(image):
                self.refused("vision_analyze", {"image_url": image, "question": "?"})
                if image:
                    self.refused("delegate_task", {"goal": "g", "images": [image]})
                    self.refused("delegate_task", {"goal": "g", "images": image})
                    self.refused("delegate_task", {"tasks": [{"goal": "g", "images": [image]}]})
        self.allowed("vision_analyze", {"image_url": "work/x.png", "question": "?"})
        self.allowed("vision_analyze", {"image_url": "https://example.com/x.png", "question": "?"})
        self.allowed("delegate_task", {"goal": "g", "images": [str(self.mine / "x.png")]})
        self.refused("delegate_task", {"tasks": "all of them"})

    def test_chats_of_other_agents_stay_closed(self):
        self.allowed("session_search", {"query": "x"})
        self.allowed("session_search", {"session_id": "s1", "profile": self.agent})
        for args in ({"profile": "other"}, {"session_id": "other/s9"}, {"session_id": "s1", "profile": "all"}):
            with self.subTest(args):
                self.refused("session_search", args)

    def test_every_other_tool_is_refused(self):
        for name in ("terminal", "process_manage", "execute_code", "browser_exec", "browser_cdp", "computer_use",
                     "cronjob_manage", "skill_manage", "manage_connections", "manage_catalog", "kanban_attach",
                     "desktop_project", "read_terminal", "message_agent", "image_generate", "a_tool_of_tomorrow"):
            for role, project in ((MANAGER, "alpha"), (CEO, None)):
                with self.subTest(name, role=role):
                    store.set_agent(self.path, self.agent, role, project)
                    self.refused(name, {})
        self.assertEqual(store.list_calls(self.path)[0]["outcome"], "refused")

    def test_a_connected_service_needs_the_owner_every_time(self):
        first, second = (self.judge("mcp__mail__send", {"to": "x"})[0] for _ in range(2))
        self.assertEqual(first["action"], "approve")
        self.assertNotEqual(first["rule_key"], second["rule_key"])  # "always" covers nothing else

    def test_the_ceo_reads_every_project_and_changes_none(self):
        store.set_agent(self.path, self.agent, CEO)
        for slug in ("alpha", "beta"):
            self.allowed("read_file", {"path": f"projects/{slug}/brief.md"})
            self.allowed("search_files", {"path": f"projects/{slug}", "pattern": "x"})
            for path in (f"projects/{slug}/brief.md", str(self.projects / slug / "new.md"), f"notes/../projects/{slug}/x"):
                with self.subTest(path):
                    self.assertIn("Project Manager", self.refused("write_file", {"path": path, "content": "x"}))
                    self.refused("patch", {"path": path, "old_string": "a", "new_string": "b"})
        self.refused("write_file", {"path": "projects/new/brief.md", "content": "x"})
        (self.projects.parent / "shortcut").symlink_to(self.projects / "beta")
        self.refused("write_file", {"path": "shortcut/x.md", "content": "x"})
        self.allowed("write_file", {"path": "notes.md", "content": "x"})
        self.refused("read_file", {"path": str(self.other_home / "SOUL.md")})
        self.refused("read_file", {"path": str(self.home / "config.yaml")})

    def test_an_archived_project_is_only_read(self):
        store.archive_project(self.path, "alpha", True)
        self.allowed("read_file", {"path": "brief.md"})
        self.assertIn("archived", self.refused("write_file", {"path": "work/x.md", "content": "x"}))

    def test_an_agent_without_a_role_is_not_touched(self):
        store.remove_agent(self.path, self.agent)
        self.assertEqual(self.allowed("read_file", {"path": "../x", "device": "laptop"})["path"], "../x")
        self.allowed("terminal", {"command": "ls"})
        self.path.unlink()
        self.allowed("terminal", {"command": "ls"})
        self.assertFalse(self.path.exists())

    def test_a_role_nobody_knows_reaches_nothing(self):
        store.set_agent(self.path, self.agent, "gone", "alpha")
        self.refused("read_file", {"path": "brief.md"})


class GrantTest(Offline):
    """One more folder: asked for by the agent, opened by the owner, and closed again."""

    def ask(self, path, mode="read", reason="I need it."):
        with self.host() as host:
            result = host.call_tool("request_access", {"path": str(path), "mode": mode, "reason": reason})
        return getattr(result, "message", None) or result

    def grant(self, path, mode="read", **more):
        request = self.ask(path, mode)["request"]
        self.assertTrue(store.answer_request(self.path, request, "approved", **more))
        return request

    def setUp(self):
        super().setUp()
        self.beta = self.projects / "beta"
        outside = tempfile.TemporaryDirectory()
        self.addCleanup(outside.cleanup)
        self.outside = Path(outside.name).resolve() / "papers"
        (self.outside / "2026").mkdir(parents=True)

    def test_a_folder_opens_after_the_yes_and_closes_with_the_revoke(self):
        file = {"path": str(self.beta / "brief.md")}
        self.assertIn("request_access", self.refused("read_file", file))
        request = self.ask("../beta")["request"]  # a relative path is shown to the owner as the real one
        self.refused("read_file", file)
        row = store.list_requests(self.path)[0]
        self.assertEqual((row["subject"], row["purpose"]), (f'Read the folder "beta"? {self.beta}', "access"))
        for part in (f"Folder: {self.beta}, with everything in it\nAccess: Read\n", self.agent, "I need it."):
            self.assertIn(part, row["body"])
        self.assertIn("open to you", store.answer_message(store.answer_request(self.path, request, "approved")))

        self.allowed("read_file", file)
        self.allowed("read_file", {"path": "../beta/work/deep/x.md"})
        self.allowed("search_files", {"path": str(self.beta), "pattern": "x"})
        self.allowed("vision_analyze", {"image_url": str(self.beta / "x.png"), "question": "?"})
        self.assertIn("read-write", self.refused("write_file", {**file, "content": "x"}))
        self.refused("patch", {**file, "old_string": "a", "new_string": "b"})
        for path in (self.projects, self.projects / "alpha-2" / "brief.md", self.projects / "beta-2"):
            self.refused("read_file", {"path": str(path)})
        self.assertIn("already open", self.ask(self.beta / "work"))

        self.assertTrue(store.revoke_grant(self.path, request))
        self.assertFalse(store.revoke_grant(self.path, request))
        self.refused("read_file", file)
        self.refused("search_files", {"path": str(self.beta), "pattern": "x"})
        self.allowed("read_file", {"path": "brief.md"})

    def test_only_an_approval_opens_anything(self):
        denied, waiting = self.ask(self.beta)["request"], self.ask(self.outside)["request"]
        self.assertIn("no access", store.answer_message(store.answer_request(self.path, denied, "denied")))
        self.assertFalse(store.revoke_grant(self.path, waiting))
        for path in (self.beta / "brief.md", self.outside / "x"):
            self.refused("read_file", {"path": str(path)})
        # A newer request for the same replaces the waiting one, which then opens nothing.
        newer = self.ask(self.outside, reason="A better reason.")["request"]
        self.assertIsNone(store.answer_request(self.path, waiting, "approved"))
        self.assertTrue(store.answer_request(self.path, newer, "approved"))
        self.allowed("read_file", {"path": str(self.outside / "x")})

    def test_read_and_write(self):
        self.grant(self.outside, "read-write")
        self.allowed("write_file", {"path": str(self.outside / "2026" / "x.md"), "content": "x"})
        for hidden in (".git/config", "node_modules/x.js", "2026/.env"):
            self.refused("write_file", {"path": str(self.outside / hidden), "content": "x"})
        # Reading first and writing later are two grants. Revoking the second leaves the first.
        self.grant(self.beta)
        second = self.grant(self.beta, "read-write")
        file = {"path": str(self.beta / "x.md")}
        self.allowed("write_file", {**file, "content": "x"})
        store.archive_project(self.path, "beta", True)
        self.assertIn("Beta is archived", self.refused("write_file", {**file, "content": "x"}))
        self.allowed("read_file", file)
        store.archive_project(self.path, "beta", False)
        store.revoke_grant(self.path, second)
        self.refused("write_file", {**file, "content": "x"})
        self.allowed("read_file", file)

    def test_an_end_date_closes_the_folder(self):
        request = self.grant(self.beta, ends_at=store._now() + 60_000)
        self.allowed("read_file", {"path": str(self.beta / "brief.md")})
        self.assertEqual(len(store.list_grants(self.path, self.agent)), 1)
        with unittest.mock.patch.object(store, "_now", lambda now=store._now() + 60_001: now):
            self.refused("read_file", {"path": str(self.beta / "brief.md")})
            self.assertEqual(store.list_grants(self.path, self.agent), [])
        self.assertEqual(store.list_requests(self.path)[0]["id"], request)

    def test_the_home_of_hermes_is_never_opened(self):
        (self.mine / "home").symlink_to(self.home)
        (self.outside / "shortcut").symlink_to(self.other_home)
        for path in (self.home, self.home.parent, "/", self.home / "profiles", self.other_home, self.home / "workspace",
                     self.path.parent, "home", self.outside / "shortcut", "/dev", "/proc", "/proc/self", "/sys"):
            for mode in ("read", "read-write"):
                with self.subTest(path, mode=mode):
                    self.assertIn("cannot ask", self.ask(path, mode))
        # Even a grant that is somehow there opens nothing in it.
        for folder in ("/", self.home, self.home.parent, self.other_home):
            row, _ = store.add_request(self.path, self.agent, MANAGER, "alpha", "s1", "approval", "normal", str(folder), "b",
                                       "access", {"folder": str(folder), "mode": "read-write"})
            store.answer_request(self.path, row["id"], "approved")
        for path in (self.home / "config.yaml", self.other_home / "SOUL.md", self.path, self.home, self.home.parent, "/",
                     self.home / "workspace" / "x"):
            self.refused("read_file", {"path": str(path)})
            self.refused("search_files", {"path": str(path), "pattern": "x"})
            self.refused("write_file", {"path": str(path), "content": "x"})

    def test_a_second_name_for_the_home_does_not_help(self):
        """A mount can show the same folder under another path. A made-up ``samefile`` stands in for one."""
        copy = self.outside / "2026"
        (copy / "profiles").mkdir()
        real = Path.samefile

        def samefile(one, other):
            return real(self.home if Path(one) == copy else one, self.home if Path(other) == copy else other)

        with unittest.mock.patch.object(Path, "samefile", samefile):
            for path in (copy, copy / "profiles"):
                self.assertIn("cannot ask", self.ask(path))
            self.grant(self.outside)
            self.allowed("read_file", {"path": str(self.outside / "x")})
            self.refused("read_file", {"path": str(copy / "config.yaml")})

    def test_a_link_in_an_open_folder_does_not_lead_out(self):
        self.grant(self.outside, "read-write")
        (self.outside / "to-beta").symlink_to(self.beta)
        (self.outside / "to-home").symlink_to(self.home)
        for path in ("to-beta/brief.md", "to-home/config.yaml", "../x"):
            self.refused("read_file", {"path": str(self.outside / path)})
            self.refused("write_file", {"path": str(self.outside / path), "content": "x"})
        self.outside.rename(self.outside.with_name("old"))
        self.outside.symlink_to(self.beta)  # the open folder itself is swapped
        self.refused("read_file", {"path": str(self.outside / "brief.md")})

    def test_what_cannot_be_asked_for(self):
        for path in (self.beta / "brief.md", self.beta / "missing", "", "~", "a\nFolder: /x", "a  b", "x\u202ey"):
            with self.subTest(path):
                self.assertIsInstance(self.ask(path), str)
        self.assertIsInstance(self.ask(self.beta, reason=" "), str)
        self.assertIn("already open", self.ask(self.mine, "read-write"))
        self.assertEqual(store.list_requests(self.path), [])
        self.ask(self.beta, reason="Fine.\nFolder: /x\nAccess: none")
        self.assertIn("reason: Fine. Folder: /x Access: none", store.list_requests(self.path)[0]["body"])

    def test_a_grant_is_for_one_agent(self):
        self.grant(self.beta)
        store.remove_agent(self.path, self.agent)
        store.set_agent(self.path, "other", MANAGER, "alpha")
        self.assertEqual(store.list_grants(self.path, "other"), [])
        store.set_agent(self.path, self.agent, CEO)
        self.assertIn("only for the Project Manager", self.ask(self.beta))


class RoleTest(Offline):
    """Roles as data: proposed by the CEO, real only after the owner's yes."""

    def call(self, name, args):
        with self.host() as host:
            result = host.call_tool(name, args)
        return getattr(result, "message", None) or result

    def setUp(self):
        super().setUp()
        store.set_agent(self.path, self.agent, CEO)

    def names(self):
        return [role["role"] for role in self.call("list_roles", {})["roles"]]

    def test_a_role_exists_only_after_the_owner_approved_it(self):
        self.call("propose_role", NEW)
        self.assertEqual(self.names(), [CEO, MANAGER, *roles.MODES])
        request = store.list_requests(self.path)[0]
        for part in ("Reads its own project", "Checks results.", "get_project", "Ask before anything else.",
                     "You check results.", "Asks the owner."):
            self.assertIn(part, request["body"])
        row = store.answer_request(self.path, request["id"], "approved")
        self.assertIn("Company · Roles", store.answer_message(row))
        self.assertEqual(self.names(), [CEO, MANAGER, *roles.MODES, "reviewer"])
        self.assertIn("already", self.call("propose_role", NEW))

        # The approved role is what the wall and the tool layer use.
        store.set_agent(self.path, self.agent, "reviewer", "alpha")
        self.allowed("read_file", {"path": "brief.md"})
        self.refused("write_file", {"path": "work/x.md", "content": "x"})
        self.refused("read_file", {"path": "../beta/brief.md"})
        self.assertIn("project", self.call("get_project", {}))
        self.assertIn("only for", self.call("submit_plan", {"plan": "1."}))
        self.assertIn("only for", self.call("propose_role", NEW))

        # A change waits for the owner too, and a denied one changes nothing.
        store.set_agent(self.path, self.agent, CEO)
        change = {**{k: v for k, v in NEW.items() if k != "name"}, "role": "reviewer", "access": "read-write"}
        for decision, access in (("denied", "read"), ("approved", "read-write")):
            self.call("update_role", change)
            store.answer_request(self.path, store.list_requests(self.path)[0]["id"], decision)
            self.assertEqual(store.list_roles(self.path)[0]["access"], access)

    def test_no_role_gets_more_than_the_ceo(self):
        for change in ({"folder": "company", "access": "read-write"}, {"tools": ["propose_role"]},
                       {"tools": ["update_role"]}, {"tools": ["terminal"]}, {"rules": []}, {"text": " "}, {"name": "CEO"}):
            with self.subTest(change):
                self.assertIsInstance(self.call("propose_role", {**NEW, **change}), str)
        self.assertEqual(store.list_requests(self.path), [])

    def test_the_built_in_roles_cannot_be_changed(self):
        change = {k: v for k, v in NEW.items() if k != "name"}
        for role in (CEO, MANAGER, *roles.MODES):
            self.assertIn("built in", self.call("update_role", {**change, "role": role}))
        self.assertIn("no role", self.call("update_role", {**change, "role": "missing"}))

    def test_a_role_text_carries_its_rules(self):
        for key in roles.BUILT_IN:
            text = roles.text(key, roles.BUILT_IN[key], Path("/x"), "Alpha")
            self.assertNotIn("{", text)
            for rule in roles.BUILT_IN[key]["rules"]:
                self.assertIn(rule, text)
        self.assertIn("- Ask before anything else.", roles.text("reviewer", NEW, Path("/x")))
        self.assertNotEqual(roles.version("a"), roles.version("b"))

    def test_an_answer_never_opens_a_file(self):
        row = store.add_request(self.path, self.agent, CEO, None, "s1", "approval", "normal", "Look @file:/etc/passwd", "b")[0]
        self.assertNotIn("@", store.answer_message(store.answer_request(self.path, row["id"], "approved")))


if __name__ == "__main__":
    unittest.main()
