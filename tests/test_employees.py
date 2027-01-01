"""Employees, offline: hiring, access modes, tasks, limits and release. Hermes' own commands are replaced here;
test_hiring.py runs them on a real gateway."""

import json
import os
import re
import shutil
import sqlite3
import stat
import sys
import tempfile
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from hermes_sdk import ToolError, turn
from hermes_sdk.surface import PromptSession
from hermes_sdk.testing import FakeServices, TestHost
from test_plugin import CEO, MANAGER, hub, registry, store
from test_wall import Offline, roles

staff = registry.staff
SEND = {"mode": "extended", "extra": "send_messages", "extra_target": "gmail"}


class Company(Offline):
    """A CEO, two Project Managers and a project with a vault. ``as_`` lets any agent call a tool."""

    def setUp(self):
        super().setUp()
        store.remove_agent(self.path, self.agent)
        store.set_agent(self.path, "ceo", CEO)
        store.set_agent(self.path, "pm-alpha", MANAGER, "alpha")
        store.set_agent(self.path, "pm-beta", MANAGER, "beta")
        for agent in ("ceo", "pm-alpha"):
            store.set_agent_chat(self.path, agent, f"s-{agent}", True)
        store.save_vault_check(self.path, "onepassword", True)
        self.steps, self.breaks = [], None
        for name in ("create", "remove"):
            patcher = patch.object(staff, name, getattr(self, name))
            patcher.start()
            self.addCleanup(patcher.stop)

    def create(self, home, agent, description, soul, off, folder):
        self.steps.append(("create", agent))
        self.made = {"soul": soul, "off": off, "folder": folder}
        # The limits must hold before the agent exists.
        self.assertIn(store.find_agent(self.path, agent)["role"], roles.MODES)
        (home / "profiles" / agent).mkdir()
        if self.breaks:
            raise self.breaks

    def remove(self, home, agent):
        self.steps.append(("remove", agent))
        shutil.rmtree(home / "profiles" / agent, ignore_errors=True)

    def as_(self, agent, name, /, **arguments):
        services = FakeServices(profile_home=self.home, profile=agent, session_id=f"s-{agent}")
        with TestHost(hub.plugin, services=services) as host:
            result = host.call_tool(name, arguments)
        return {"error": result.message} if isinstance(result, ToolError) else result

    def hire(self, name="Ann", mode="worker", project="alpha", **more):
        return self.as_("ceo", "hire_employee", project=project, name=name, job="Finds prices.", mode=mode, **more)

    def hired(self, name="Ann", mode="worker", **more):
        """An employee that is there. For Extended with the owner's yes."""
        done = self.hire(name, mode, **more)
        if "request" in done:
            store.answer_request(self.path, done["request"], "approved")
            done = self.hire(name, mode, **more)
        return done["employee"]

    def task(self, title="Prices"):
        return store.add_task(self.path, "alpha", title, "Find three prices.", "pm-alpha", "s-pm-alpha")[0]["id"]

    def hears(self, agent):
        with TestHost(hub.plugin, services=FakeServices(profile_home=self.home, profile=agent, session_id="x")) as host:
            added = host.fire_hook(turn.before_start, {
                "session_id": "x", "user_message": "Hi", "conversation_history": [], "is_first_turn": False})
        return next((a["context"] for a in added if a), "")

    def stops(self, agent, **changes):
        with TestHost(hub.plugin, services=FakeServices(profile_home=self.home, profile=agent, session_id="x")) as host:
            host.fire_hook(turn.end, {"session_id": "x", "completed": True, "failed": False, "interrupted": False, **changes})

    def wakes(self):
        return {row["agent"] for row in store.list_wakes(self.path, 0)}

    def be(self, agent):
        """The wall's helpers judge for this agent from now on."""
        self.agent = agent
        self.host = lambda: TestHost(hub.plugin, services=FakeServices(profile_home=self.home, profile=agent, session_id="s1"))


class RemoveTest(unittest.TestCase):
    def test_only_an_agent_that_a_hire_made_is_removed(self):
        with tempfile.TemporaryDirectory() as home, patch.object(staff, "hermes") as hermes:
            own = Path(home) / "profiles" / "emp-a"
            own.mkdir(parents=True)
            staff.remove(Path(home), "emp-a")
            (own / "profile.yaml").write_text("description: Somebody made this one\n")
            staff.remove(Path(home), "emp-a")
            hermes.assert_not_called()
            (own / "profile.yaml").write_text("description: Ann, employee of Alpha (pm-hub:emp-a)\n")
            staff.remove(Path(home), "emp-a")
            self.assertEqual(hermes.call_args.args, (Path(home), "profile", "delete", "emp-a", "-y"))


class HireTest(Company):
    def test_the_manager_asks_and_the_ceo_hires_without_the_owner(self):
        self.assertTrue(self.as_("pm-alpha", "request_employee", job="Finds prices.", reason="Three shops.")["ok"])
        self.assertEqual(self.wakes(), {"ceo"})
        self.assertRegex(self.hears("ceo"), "project alpha .*Finds prices.*Three shops")
        done = self.hire()
        self.assertEqual((done["employee"], done["mode"]), ("emp-alpha-ann", "worker"))
        self.assertEqual(store.list_requests(self.path), [])
        self.assertRegex(self.hears("pm-alpha"), "hired Ann .*assign_task")
        self.assertIn("Finds prices.", self.made["soul"])
        self.assertIn("Your access mode is Worker", self.made["soul"])
        self.assertNotIn("{", self.made["soul"])
        self.assertEqual(self.made["folder"], self.mine)
        [row] = self.as_("pm-alpha", "list_employees")["employees"]
        self.assertEqual([row[k] for k in ("employee", "name", "job", "mode", "extra", "approved_by", "open_tasks", "ready")],
                         ["emp-alpha-ann", "Ann", "Finds prices.", "worker", None, "CEO", 0, True])
        self.assertEqual([(r["event"], r["mode"], r["decided_by"]) for r in store.staff_log(self.path, "alpha")],
                         [("hired", "worker", "CEO")])

    def test_what_is_refused(self):
        self.hire()
        for change, words in ((dict(name="ann"), "already has an employee"), (dict(name=""), "Give a name"),
                              (dict(name="x" * 61), "at most 60"), (dict(project="missing"), "no project"),
                              (dict(name="B", mode="extended"), "exactly one extra"),
                              (dict(name="B", extra="read_project", extra_target="beta"), "Only the mode extended"),
                              (dict(name="B", mode="extended", extra="read_project", extra_target="alpha"), "another project"),
                              (dict(name="B", mode="extended", extra="read_project", extra_target="../beta"), "another project"),
                              (dict(name="B", mode="extended", extra="send_messages", extra_target="a, b"), "one connected"),
                              (dict(name="B", mode="extended", extra="read_vault_entry", extra_target="op://all"), "one entry")):
            with self.subTest(change):
                self.assertIn(words, self.hire(**change)["error"])
        self.assertIn("error", self.as_("pm-alpha", "hire_employee", project="alpha", name="B", job="J", mode="reader"))
        store.archive_project(self.path, "alpha", True)
        self.assertIn("archived", self.hire("B")["error"])
        store.archive_project(self.path, "alpha", False)
        store.save_vault_check(self.path, "onepassword", False)
        self.assertIn("No vault", self.hire("B")["error"])
        self.assertEqual((self.steps, store.list_requests(self.path)), ([("create", "emp-alpha-ann")], []))

    def test_the_owners_limit_and_the_place_that_becomes_free(self):
        for name in "ABCDE":
            self.hired(name)
        self.assertIn("at most 5", self.hire("F")["error"])
        self.assertIn("at most 5", self.hire("F", **SEND)["error"])
        self.hired("F", project="beta")  # the limit is one per project
        self.as_("ceo", "release_employee", employee="emp-alpha-a")
        self.assertEqual(self.hired("A"), "emp-alpha-a-2")  # the old agent keeps its name
        store.set_limits(self.path, "alpha", 6, 1)
        self.hired("G")
        # The check that counts is made together with the reservation.
        with self.assertRaisesRegex(LookupError, "at most 6"):
            store.begin_hire(self.path, "emp-x", "alpha", "reader", "v", "X", "J", None, None, "CEO")

    def test_a_hire_that_fails_leaves_nothing(self):
        for self.breaks in (staff.Failed("Hermes said no."), OSError("disk full")):
            self.assertIn("Nobody was hired", self.hire()["error"])
            self.assertEqual((store.list_employees(self.path), store.find_agent(self.path, "emp-alpha-ann")), ([], None))
            self.assertFalse((self.home / "profiles" / "emp-alpha-ann").exists())
        # When even that fails, the agent keeps its limits, and a later hire cleans up.
        with patch.object(staff, "remove", side_effect=staff.Failed("busy")):
            self.hire()
        self.assertEqual(store.find_agent(self.path, "emp-alpha-ann")["role"], "worker")
        self.assertFalse(self.as_("ceo", "list_employees")["employees"][0]["ready"])
        self.breaks = None
        self.assertIn("already", self.hire()["error"])
        with store._open(self.path) as db:
            db.execute("UPDATE employees SET started_at = 1")
        self.assertEqual(self.hire()["employee"], "emp-alpha-ann")

    def test_a_project_deleted_during_the_hire(self):
        create = self.create

        def slow(*given):
            create(*given)
            store.undo_hire(self.path, given[1])  # what the deletion does to these rows

        with patch.object(staff, "create", slow):
            self.assertIn("deleted in the meantime", self.hire()["error"])
        self.assertFalse((self.home / "profiles" / "emp-alpha-ann").exists())

    def test_an_extended_hire_has_no_effect_before_the_owner_said_yes(self):
        extra = dict(mode="extended", extra="read_project", extra_target="beta")
        asked = self.hire(**extra)
        self.assertEqual((asked["status"], self.steps, store.list_employees(self.path)), ("waiting for the owner", [], []))
        row = store.list_requests(self.path)[0]
        self.assertEqual((row["project"], row["purpose"]), ("alpha", "employee"))
        for part in ("Ann", "Finds prices.", "Read the folder of the project beta"):
            self.assertIn(part, row["body"])
        self.assertEqual(self.hire(**extra)["request"], asked["request"])  # still the same open one
        store.answer_request(self.path, asked["request"], "denied")
        self.assertNotEqual(self.hire(**extra)["request"], asked["request"])
        again = store.list_requests(self.path)[0]
        answer = store.answer_message(store.answer_request(self.path, again["id"], "approved"))
        self.assertIn("hire_employee again", answer)
        self.assertEqual(self.steps, [])
        # Other values are not what the owner approved.
        self.assertIn("request", self.hire(**{**extra, "extra_target": "alpha-2"}))
        self.assertIn("request", self.as_("ceo", "hire_employee", project="alpha", name="Ann", job="Other.", **extra))
        self.assertEqual(self.steps, [])
        self.assertEqual(self.hire(**extra)["employee"], "emp-alpha-ann")
        self.assertEqual(store.list_employees(self.path)[0]["approved_by"], "owner")
        # One yes is for one employee.
        self.as_("ceo", "release_employee", employee="Ann")
        self.assertIn("request", self.hire(**extra))

    def test_a_change_of_the_mode(self):
        agent = self.hired(mode="reader")
        self.assertEqual(self.as_("ceo", "change_mode", employee="Ann", mode="worker")["mode"], "worker")
        self.assertIn("already has", self.as_("ceo", "change_mode", employee=agent, mode="worker")["error"])
        asked = self.as_("ceo", "change_mode", employee=agent, **SEND)
        self.assertEqual(store.find_agent(self.path, agent)["role"], "worker")
        store.answer_request(self.path, asked["request"], "approved")
        self.assertEqual(store.find_agent(self.path, agent)["role"], "extended")
        self.assertIsNone(store.approved_hire(self.path, {"project": "alpha", "name": "Ann", "job": "Finds prices.",
                                                         "extra": "send_messages", "target": "gmail"}))
        self.as_("ceo", "change_mode", employee=agent, mode="reader")
        row = store.find_employee(self.path, agent)
        self.assertEqual((row["mode"], row["extra"], row["target"], row["approved_by"]), ("reader", None, None, "CEO"))
        self.assertEqual([(r["event"], r["mode"], r["decided_by"]) for r in store.staff_log(self.path, "alpha")],
                         [("mode", "reader", "CEO"), ("mode", "extended", "owner"), ("mode", "worker", "CEO"),
                          ("hired", "reader", "CEO")])
        # A yes that comes after the release gives nothing.
        asked = self.as_("ceo", "change_mode", employee=agent, **SEND)
        self.as_("ceo", "release_employee", employee=agent)
        store.answer_request(self.path, asked["request"], "approved")
        self.assertEqual(store.find_agent(self.path, agent)["role"], "released")

    def test_an_employee_changes_nothing_about_itself(self):
        agent = self.hired(mode="reader")
        for name, arguments in (("change_mode", dict(employee=agent, mode="worker")), ("list_employees", {}), ("list_roles", {}),
                                ("ask_owner", dict(kind="approval", subject="S", body="B")),
                                ("request_access", dict(path="/x", mode="read", reason="R")),
                                ("hire_employee", dict(project="alpha", name="B", job="J", mode="worker")),
                                ("assign_task", dict(task=1, employee=agent)), ("release_employee", dict(employee=agent)),
                                ("submit_result", dict(summary="S")), ("read_vault_entry", {})):
            with self.subTest(name):
                self.assertIn("You are an employee", self.as_(agent, name, **arguments)["error"])
        self.assertEqual((store.find_agent(self.path, agent)["role"], store.list_requests(self.path)), ("reader", []))

    def test_the_rule_in_the_prompt(self):
        agent = self.hired()

        def rule():
            section = next(s for s in hub.plugin.surfaces if getattr(s, "id", "") == "ask-owner")
            return section.content(PromptSession(), SimpleNamespace(profile_home=self.home, profile=agent))

        self.assertIn("employee", rule())
        self.assertNotIn("ask_owner", rule())
        store.release_employee(self.path, agent)
        self.assertEqual(rule(), "")


class ModeTest(Company):
    """What the wall says, for every mode. test_employee_channels.py does it on the real channels."""

    READ = [("read_file", {"path": "brief.md"}), ("search_files", {"pattern": "a"})]
    WRITE = [("write_file", {"path": "work/a.md", "content": "x"}),
             ("patch", {"path": "work/a.md", "old_string": "x", "new_string": "y"})]
    WEB = [("web_search", {"query": "x"}), ("web_extract", {"urls": ["https://example.com"]}),
           ("vision_analyze", {"image_url": "https://example.com/a.png"})]
    NEVER = [("terminal", {"command": "ls"}), ("execute_code", {"code": "1"}), ("clarify", {"question": "?"}),
             ("cronjob_manage", {}), ("mcp__gmail__send", {}), ("connectors__gmail__SEND", {}),
             ("read_file", {"path": "../beta/brief.md"}), ("write_file", {"path": "../beta/a.md", "content": "x"}),
             ("write_file", {"path": ".hidden", "content": "x"}), ("session_search", {"query": "x", "profile": "ceo"})]

    def outside(self):
        return [("read_file", {"path": str(self.home / name)}) for name in (
            "config.yaml", "plugin-data/pm-hub/pm-hub.db", "profiles/other/SOUL.md", f"profiles/{self.agent}/config.yaml")] + [
            ("write_file", {"path": str(self.home / name), "content": "x"}) for name in (
                "plugin-data/pm-hub/pm-hub.db", f"profiles/{self.agent}/config.yaml", f"profiles/{self.agent}/SOUL.md")]

    def test_reader(self):
        self.be(self.hired(mode="reader"))
        for call in self.READ:
            self.allowed(*call)
        for call in [*self.WRITE, *self.WEB, *self.NEVER, *self.outside()]:
            self.assertNotIn("ask_owner", self.refused(*call))
        self.refused("delegate_task", {"tasks": [{"goal": "x", "images": ["https://example.com/a.png"]}]})

    def test_worker(self):
        self.be(self.hired())
        for call in [*self.READ, *self.WRITE, *self.WEB]:
            self.allowed(*call)
        for call in [*self.NEVER, *self.outside()]:
            self.assertNotIn("ask_owner", self.refused(*call))

    def test_a_mode_counts_from_the_next_call_on(self):
        self.be(self.hired())
        self.allowed(*self.WRITE[0])
        self.as_("ceo", "change_mode", employee="Ann", mode="reader")
        self.refused(*self.WRITE[0])

    def test_extended_to_send(self):
        self.be(self.hired(**SEND))
        for name in ("mcp__gmail__send", "connectors__gmail__SEND_EMAIL", "mcp__Gmail__send"):
            self.assertEqual(self.judge(name, {})[0]["action"], "approve", name)  # the owner still confirms each one
        for name in ("mcp__drive__read", "connectors__drive__READ", "connectors__execute", "mcp__gmail", "mcp__gmail2__send"):
            self.refused(name, {})
        self.refused("read_file", {"path": "../beta/brief.md"})
        self.assertIn("no entry", self.as_(self.agent, "read_vault_entry")["error"])

    def test_extended_to_read_a_project(self):
        self.be(self.hired(mode="extended", extra="read_project", extra_target="beta"))
        self.allowed("read_file", {"path": "../beta/brief.md"})
        for call in (("write_file", {"path": "../beta/a.md", "content": "x"}), ("read_file", {"path": "../alpha-2/brief.md"}),
                     ("mcp__gmail__send", {}), *self.outside()):
            self.refused(*call)
        # The other project is deleted: a later one with the same short name is not open.
        store.archive_project(self.path, "beta", True)
        store.begin_deletion(self.path, "beta", "Beta", [])
        store.finish_deletion(self.path, "beta")
        self.assertEqual(store.find_agent(self.path, self.agent)["role"], "worker")
        self.refused("read_file", {"path": "../beta/brief.md"})

    def test_a_released_employee_can_do_nothing(self):
        self.be(self.hired())
        self.as_("ceo", "release_employee", employee="Ann")
        for call in [*self.READ, *self.WRITE, *self.WEB, *self.NEVER, ("memory", {}), ("todo_list", {})]:
            self.assertIn("ended", self.refused(*call))
        for name in ("list_tasks", "list_employees", "get_project"):
            self.assertIn("ended", self.as_(self.agent, name)["error"])

    def test_while_it_is_being_created_the_limits_hold(self):
        store.begin_hire(self.path, "emp-new", "alpha", "reader", "v", "New", "J", None, None, "CEO")
        self.be("emp-new")
        self.refused(*self.WRITE[0])
        self.refused("terminal", {"command": "ls"})

    def test_the_switched_off_tools(self):
        for mode in roles.MODES:
            off = roles.toolsets_off(roles.BUILT_IN[mode])
            self.assertLessEqual({*roles.TOOLSETS_OFF, "clarify"}, set(off))
            self.assertEqual("web" in off, mode == "reader")
        self.assertEqual(roles.version("a"), roles.version("a", roles.toolsets_off(roles.BUILT_IN[MANAGER])))


class TaskTest(Company):
    def setUp(self):
        super().setUp()
        self.ann = self.hired()
        self.hears("pm-alpha")

    def state(self, task=1):
        return next(row for row in store.list_tasks(self.path) if row["id"] == task)

    def test_from_the_task_to_the_approval(self):
        self.task()
        self.assertEqual(self.as_("pm-alpha", "assign_task", task=1, employee="Ann", note="Shops in Berlin.")["status"], "todo")
        self.assertEqual(self.wakes(), {self.ann})
        self.assertRegex(self.hears(self.ann), "Find three prices.*Shops in Berlin")
        self.task("Other")
        self.assertEqual([t["id"] for t in self.as_(self.ann, "list_tasks")["tasks"]], [1])
        self.assertIn("error", self.as_(self.ann, "update_task", task=2, status="in_progress"))
        self.as_(self.ann, "update_task", task=1, status="in_progress")
        for status in ("done", "waiting"):
            self.assertIn("error", self.as_(self.ann, "update_task", task=1, status=status))
        self.as_(self.ann, "update_task", task=1, status="in_review", note="In work/a.md")
        self.assertRegex(self.hears("pm-alpha"), r"Ann \(emp-alpha-ann\) is ready for your review")
        self.assertIn("in review", self.as_("pm-alpha", "assign_task", task=1, employee="Ann")["error"])
        self.assertEqual(self.as_("pm-alpha", "review_task", task=1, decision="approve", comment="Good.")["status"], "done")
        self.assertIn("done", self.as_("pm-alpha", "assign_task", task=1, employee="Ann")["error"])
        self.assertEqual(store.list_requests(self.path), [])  # the owner was asked nothing

    def test_a_question_goes_to_the_manager_and_the_answer_back(self):
        self.task()
        self.as_("pm-alpha", "assign_task", task=1, employee="Ann")
        self.hears(self.ann)
        self.assertIn("error", self.as_(self.ann, "update_task", task=1, status="in_progress", question=True))
        self.as_(self.ann, "update_task", task=1, status="in_progress", note="Which shops?", question=True)
        self.stops(self.ann)
        said = self.hears("pm-alpha")
        self.assertIn("Which shops?", said)
        self.assertNotIn("stopped", said)
        self.as_("pm-alpha", "assign_task", task=1, employee="Ann", note="Any three.")
        self.assertEqual((self.state()["status"], self.wakes()), ("in_progress", {self.ann}))
        self.assertIn("Any three.", self.hears(self.ann))
        self.assertIn("error", self.as_("pm-alpha", "update_task", task=1, status="in_progress", note="N", question=True))

    def test_the_manager_hears_when_an_employee_stops_too_early(self):
        self.task()
        self.as_("pm-alpha", "assign_task", task=1, employee="Ann")
        self.stops(self.ann)  # it has not heard of the task yet, so it is started for it next
        self.assertEqual(self.hears("pm-alpha"), "")
        self.hears(self.ann)
        for failed in (False, True):
            self.stops(self.ann, failed=failed, completed=not failed)
        self.assertEqual(self.hears("pm-alpha").count("stopped working"), 1)
        self.stops("pm-alpha")
        self.assertEqual(self.wakes(), set())
        # A restart ends a turn without a word. It is noticed once.
        self.assertFalse(store.check_after_restart(self.path, self.ann))  # hired after the start
        with store._open(self.path) as db:
            db.execute("UPDATE employees SET started_at = 1")
        self.assertEqual([store.check_after_restart(self.path, self.ann) for _ in range(2)], [True, False])
        self.assertIn("stopped working", self.hears("pm-alpha"))

    def test_only_employees_of_the_own_project_get_tasks(self):
        other = self.hired("Bob", project="beta")
        self.task()
        for name in (other, "Bob", "pm-beta", "missing"):
            self.assertIn("There is no employee", self.as_("pm-alpha", "assign_task", task=1, employee=name)["error"])
        self.assertIn("There is no task", self.as_("pm-beta", "assign_task", task=1, employee="Bob")["error"])
        self.assertEqual([e["name"] for e in self.as_("pm-beta", "list_employees")["employees"]], ["Bob"])
        self.assertIn("only have access", self.as_("pm-beta", "list_employees", project="alpha")["error"])
        self.assertEqual(len(self.as_("ceo", "list_employees")["employees"]), 2)
        self.hired("Ann", project="beta")
        self.assertIn("Several", self.as_("ceo", "release_employee", employee="Ann")["error"])

    def test_a_release_gives_the_tasks_back(self):
        for title in ("A", "B", "C"):
            self.as_("pm-alpha", "assign_task", task=self.task(title), employee="Ann")
        self.hears(self.ann)
        self.as_(self.ann, "update_task", task=1, status="in_review")
        self.as_("pm-alpha", "review_task", task=1, decision="approve", comment="C")
        self.as_(self.ann, "update_task", task=2, status="in_review")
        self.hears("pm-alpha")
        self.assertEqual(self.as_("ceo", "release_employee", employee="Ann")["tasks_open_again"], [2, 3])
        self.assertEqual([(t["status"], t["agent"]) for t in store.list_tasks(self.path)],
                         [("done", self.ann), ("todo", "pm-alpha"), ("todo", "pm-alpha")])
        self.assertIn("open again: 2, 3", self.hears("pm-alpha"))
        self.assertEqual(self.wakes(), set())
        self.assertIn("no employee", self.as_("pm-alpha", "assign_task", task=2, employee="Ann")["error"])

    def test_the_two_tries_count_for_the_employee_that_has_the_task(self):
        self.hired("Bob")
        self.task()
        self.as_("pm-alpha", "assign_task", task=1, employee="Ann")
        for _ in range(2):
            self.as_(self.ann, "update_task", task=1, status="in_review")
            self.as_("pm-alpha", "review_task", task=1, decision="send_back", comment="Again.")
        self.assertEqual(self.state()["sent_back"], 2)
        self.hears(self.ann)
        self.as_("pm-alpha", "assign_task", task=1, employee="Bob")
        self.assertEqual((self.state()["sent_back"], self.state()["status"]), (0, "todo"))
        self.assertIn("not yours any more", self.hears(self.ann))

    def test_the_first_chat_is_begun_by_one_page(self):
        self.task()
        self.as_("pm-alpha", "assign_task", task=1, employee="Ann")
        [row] = store.list_wakes(self.path, 0)
        self.assertEqual((row["first"], row["name"], row["session_id"]), (1, "Ann", None))
        self.assertTrue(store.set_agent_chat(self.path, self.ann, "s1", False))
        self.assertIsNone(store.set_agent_chat(self.path, self.ann, "s2", False))
        self.assertEqual(store.list_wakes(self.path, 0), [])
        with patch.object(store, "FIRST_CHAT_MS", -1):  # that page was closed before it got further
            self.assertEqual(len(store.list_wakes(self.path, 0)), 1)
            self.assertTrue(store.set_agent_chat(self.path, self.ann, "s3", False))
        store.set_agent_chat(self.path, self.ann, "s3", True)
        self.assertEqual([(r["first"], r["session_id"]) for r in store.list_wakes(self.path, 0)], [(0, "s3")])

    def test_the_work_of_a_manager_that_waits_for_employees_is_not_paused(self):
        row, _ = store.add_request(self.path, "pm-alpha", MANAGER, "alpha", "s", "approval", "normal", "Plan", "1.", "plan")
        store.answer_request(self.path, row["id"], "approved")
        self.task()
        self.assertFalse(store.list_work(self.path)[0]["helped"])
        self.as_("pm-alpha", "assign_task", task=1, employee="Ann")
        [job] = store.list_work(self.path)
        work, limits = sys.modules[f"{hub.__name__}.dashboard.work"], {"goal_turns": 10, "stalled_after_minutes": 30}

        def state(**changes):
            return work.state({**job, "verdict": "needs_user", **changes}, limits, 0, int(time.time() * 1000))["state"]

        self.assertEqual((state(), state(helped=0), state(verdict="failed")), ("working", "paused", "paused"))
        self.assertIn("600 seconds", work.goal("Alpha", "x" * 5000)[:1500])


class VaultEntryTest(Company):
    """The vault's own tools and Hermes' status command are small stand-ins. No real vault was used."""

    def tool(self, text):
        path = self.home / "vault-tool"
        path.write_text(f"#!/usr/bin/env python3\nimport json, os, sys\n{text}")
        path.chmod(path.stat().st_mode | stat.S_IXUSR)
        return path

    def read(self, provider, label, entry, tokens, text, server=""):
        store.save_vault_check(self.path, provider, True)
        agent = self.hired(f"V{time.time_ns()}", mode="extended", extra="read_vault_entry", extra_target=entry)
        path = self.tool(text)
        status = f"│   Server URL           {server or 'default (US Cloud)'}   │\n│   {label}            {path} (1.2.3)     │\n"
        services = FakeServices(profile_home=self.home, profile=agent, session_id="s")
        with patch.object(staff, "hermes", return_value=status), \
                patch.object(type(services.secrets), "get", lambda _, name: tokens.get(name)), \
                TestHost(hub.plugin, services=services) as host:
            result = host.call_tool("read_vault_entry", {})
        return {"error": result.message} if isinstance(result, ToolError) else result

    def test_1password(self):
        text = ("assert os.environ['OP_SERVICE_ACCOUNT_TOKEN'] == 'token-1'\n"
                "assert sys.argv[1:] == ['read', '--', 'op://Work/Shop login/password'], sys.argv\nprint('hunter2')\n")
        entry = "op://Work/Shop login/password"
        with patch.dict(os.environ, SOMETHING_ELSE="x"):
            self.assertEqual(self.read("onepassword", "op binary", entry, {"OP_SERVICE_ACCOUNT_TOKEN": "token-1"}, text)["value"], "hunter2")
        logged = json.dumps(store.list_calls(self.path))
        self.assertNotIn("hunter2", logged)
        self.assertNotIn("token-1", logged)

    def test_bitwarden(self):
        entry = "0b7c1b0a-1111-4222-8333-0123456789ab"
        text = ("assert os.environ['BWS_SERVER_URL'] == 'https://vault.example.com' and os.environ['BWS_ACCESS_TOKEN'] == 't'\n"
                f"assert sys.argv[1:] == ['secret', 'get', '{entry}', '--output', 'json'], sys.argv\n"
                "print(json.dumps({'key': 'K', 'value': 'hunter2'}))\n")
        self.assertEqual(self.read("bitwarden", "bws binary", entry, {"BWS_ACCESS_TOKEN": "t"}, text, "https://vault.example.com")["value"], "hunter2")

    def test_a_failure_says_nothing_about_the_content(self):
        entry = "op://Work/Shop/password"
        said = self.read("onepassword", "op binary", entry, {"OP_SERVICE_ACCOUNT_TOKEN": "t"}, "print('hunter2'); sys.exit(1)")
        self.assertIn("did not give this entry", said["error"])
        self.assertNotIn("hunter2", json.dumps(store.list_calls(self.path)))
        self.assertIn("no token", self.read("onepassword", "op binary", entry, {}, "")["error"])


class MigrationTest(Company):
    def test_a_database_of_version_0_9_gets_the_limits_and_the_new_request(self):
        with sqlite3.connect(self.path) as db:
            for table in ("employees", "employee_proposals", "staff_log"):
                db.execute(f"DROP TABLE {table}")
            for column in ("max_employees", "max_working"):
                db.execute(f"ALTER TABLE projects DROP COLUMN {column}")
            sql = db.execute("SELECT sql FROM sqlite_master WHERE name = 'owner_requests'").fetchone()[0]
            db.execute("PRAGMA writable_schema = ON")
            db.execute("UPDATE sqlite_master SET sql = ? WHERE name = 'owner_requests'", (sql.replace(", 'employee'", ""),))
        db.close()
        self.assertIsNotNone(re.search("5.*3", str([(p["max_employees"], p["max_working"]) for p in store.list_projects(self.path)])))
        self.assertIn("request", self.hire(**SEND))


if __name__ == "__main__":
    unittest.main()
