"""0.44: the service directory (catalog, `sampan service`, MCP list_services): a person lists which session offers what,
an agent only reads; nothing here starts, stops or approves anything."""
import dataclasses
import hashlib
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from sampan import catalog, catalogcmd, doctor, mcp_server, tree
from sampan.registry import Row, write_rows
from sampan.session_run import cmd_forget
from tests import test_profile_ops
from tests.fakes import cp
from tests.helpers import make_env
from tests.test_ctx_notify import CALLER_A, server
from tests.test_session_run import Base as RunBase

ID = "11111111-0000-4000-8000-000000000001"
ID2 = "22222222-0000-4000-8000-000000000002"
A = "aaaaaaaa-1111-4111-8111-111111111111"
B = "bbbbbbbb-2222-4222-8222-222222222222"

DRAFT = """name = "repo"
provides = "開 PR、推工作分支"
session = "s1"
credential = "gh：只限一個 repo"
wake = "restore"
"""


def rows(conv=A, state="active"):
    return [Row("s1", "claude", "alice", conv, "/c/repo", state, id=ID), Row("s2", "claude", "alice", B, "/c/pm", id=ID2)]


class Base(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tmp = Path(tmp.name)
        self.cfg = make_env(self.tmp)
        self.state = self.cfg.state_dir
        self.registry(rows())
        self.lines = []

    def registry(self, items):
        write_rows(self.cfg.registry_path, items, "t", self.cfg.history_dir)

    def draft(self, text=DRAFT, name="d.toml"):
        p = self.tmp / name
        p.write_bytes(text.encode() if isinstance(text, str) else text)
        return str(p), hashlib.sha256(p.read_bytes()).hexdigest()

    def run_(self, action, *args, src=None, sha=None, answer="y"):
        self.lines.clear()
        self.asked = []

        def ask(q):
            self.asked.append(q)
            return answer
        rc = catalogcmd.cmd_service(self.cfg, self.lines.append, action, list(args), src=src, sha=sha, ask=ask)
        return rc, "\n".join(self.lines)

    def add(self, text=DRAFT, **kw):
        src, sha = self.draft(text)
        return self.run_("add", src=src, sha=sha, **kw)

    def names(self):
        return sorted(catalog.load(self.state))

    def set_parent(self, child, parent, confirmed=True):
        def edit(t):
            e = t.ensure(child)
            e.parent, e.set_by, e.confirmed_at = parent, "human", "t" if confirmed else ""
        tree.edit(self.state, edit)


class AddTest(Base):
    def test_add_after_the_person_typed_the_sha_and_y(self):
        rc, text = self.add()
        self.assertEqual(rc, 0, text)
        for needle in ("開 PR、推工作分支", "s1", "/c/repo", "alice", ID[:8]):
            self.assertIn(needle, text)
        e = catalog.load(self.state)["repo"]
        self.assertEqual((e["session"], e["session_id"], e["provides"], e["credential"], e["wake"]),
                         (ID, A, "開 PR、推工作分支", "gh：只限一個 repo", "restore"))
        self.assertNotIn("approval", e)
        p = self.state / "services.json"
        self.assertEqual(p.stat().st_mode & 0o777, 0o600)

    def test_without_sha_or_with_another_sha_only_the_text_is_shown(self):
        src, sha = self.draft()
        rc, text = self.run_("add", src=src)
        self.assertEqual(rc, 2)
        self.assertIn(sha, text)
        self.assertIn("開 PR", text)
        rc, text = self.run_("add", src=src, sha="0" * 64)
        self.assertEqual(rc, 2)
        self.assertEqual(self.asked, [])
        self.assertEqual(self.names(), [])

    def test_no_means_nothing_written(self):
        self.assertEqual(self.add(answer="n")[0], 2)
        self.assertEqual(self.names(), [])

    def test_a_draft_that_does_not_pass(self):
        bad = [DRAFT + 'approval = "pre"\n', DRAFT + 'pack = "x"\n', DRAFT.replace('"repo"', '"Repo/x"'),
               DRAFT.replace('session = "s1"\n', ""), DRAFT.replace('"restore"', '"always"'),
               DRAFT.replace("開 PR、推工作分支", "a\u202eb"), DRAFT.replace('"開 PR、推工作分支"', '"a\\u001b[2Jb"'),
               DRAFT.replace('"開 PR、推工作分支"', '"a\\nb"'), DRAFT.replace("開 PR、推工作分支", "x" * 301),
               DRAFT.replace("gh：只限一個 repo", "ghp_" + "a1B2" * 9), "not toml =", "",
               DRAFT.encode() + b"\xff", DRAFT + "#" + "x" * 40000]
        for text in bad:
            with self.subTest(text=text[:60]):
                self.assertEqual(self.add(text)[0], 2)
                self.assertEqual(self.asked, [])
                self.assertFalse((self.state / "services.json").exists())

    def test_a_key_with_an_escape_in_its_name_never_reaches_the_terminal(self):
        rc, text = self.add(DRAFT + '"\\u001b[2J\\u202e" = 1\n' + '"' + "k" * 500 + '" = 1\n')
        self.assertEqual(rc, 2)
        printed = text.split("❌")[1]
        self.assertNotIn("\x1b", text)
        self.assertNotIn("\u202e", text)
        self.assertLess(len(printed), 500)

    def test_a_symlinked_draft_is_not_read(self):
        src, sha = self.draft()
        link = self.tmp / "l.toml"
        link.symlink_to(src)
        self.assertEqual(self.run_("add", src=str(link), sha=sha)[0], 2)

    def test_an_unknown_session_name_and_a_session_already_used(self):
        self.assertEqual(self.add(DRAFT.replace('"s1"', '"nobody"'))[0], 2)
        self.assertEqual(self.add()[0], 0)
        rc, text = self.add(DRAFT.replace('"repo"', '"other"'))
        self.assertEqual(rc, 2)
        self.assertIn("repo", text)
        rc, text = self.add(DRAFT.replace('"s1"', '"s2"'))  # the same name again
        self.assertEqual(rc, 2)
        self.assertEqual(catalog.load(self.state)["repo"]["session"], ID)

    def test_a_session_with_one_below_it_is_refused(self):
        self.set_parent(ID2, ID)
        rc, text = self.add()
        self.assertEqual(rc, 2)
        self.assertIn("下級", text)
        self.assertEqual(self.asked, [])

    def test_an_unconfirmed_child_only_warns(self):
        self.set_parent(ID2, ID, confirmed=False)
        rc, text = self.add()
        self.assertEqual(rc, 0, text)
        self.assertIn("⚠", text)

    def test_a_confirmed_new_session_child_is_refused(self):
        def edit(t):
            e = t.ensure(ID2)
            e.parent, e.set_by, e.confirmed_at = ID, f"new_session:{ID}", "t"
        tree.edit(self.state, edit)
        self.assertEqual(self.add()[0], 2)

    def test_the_tree_root_is_refused(self):
        self.cfg = dataclasses.replace(self.cfg, tree=dataclasses.replace(self.cfg.tree, root=ID))
        self.assertEqual(self.add()[0], 2)

    def test_without_tree_json_it_warns_and_goes_on(self):
        rc, text = self.add()
        self.assertEqual(rc, 0, text)
        self.assertIn("查不到上下級", text)

    def test_a_broken_tree_json_refuses(self):
        self.state.mkdir(parents=True, exist_ok=True)
        (self.state / "tree.json").write_text("{nope")
        self.assertEqual(self.add()[0], 2)
        self.assertEqual(self.names(), [])


class ListShowRemoveTest(Base):
    def test_list_show_remove(self):
        self.assertIn("沒有登記任何服務", self.run_("list")[1])
        self.add()
        rc, text = self.run_("list")
        self.assertEqual(rc, 0)
        for needle in ("repo", "s1", "開 PR、推工作分支", "confirm"):
            self.assertIn(needle, text)
        self.assertNotIn("對話換過", text)
        rc, text = self.run_("show", "repo")
        self.assertIn("gh：只限一個 repo", text)
        self.assertEqual(self.run_("show", "nope")[0], 2)
        self.assertEqual(self.run_("remove", "nope")[0], 2)
        self.assertEqual(self.run_("remove", "repo")[0], 0)
        self.assertEqual(self.names(), [])

    def test_approval_is_the_current_confirm_setting(self):
        self.add()
        self.cfg = dataclasses.replace(self.cfg, mcp_confirm=False)
        self.assertEqual(catalog.listing(self.cfg, rows())[0]["approval"], "none")

    def test_another_conversation_and_a_missing_session_are_marked(self):
        self.add()
        self.registry(rows(conv=B))
        self.assertIn("對話換過", self.run_("list")[1])
        self.assertIn("對話換過", self.run_("show", "repo")[1])
        self.registry(rows()[1:])
        rc, text = self.run_("list")
        self.assertIn("不在登記表", text)

    def test_wrong_command_lines(self):
        for action, args, kw in (("add", (), {}), ("add", ("x",), {}), ("list", ("x",), {}), ("show", (), {}), ("remove", (), {}),
                                 ("list", (), {"sha": "a"})):
            self.assertEqual(self.run_(action, *args, **kw)[0], 2, (action, args, kw))


class StoreTest(Base):
    def file(self, data):
        self.state.mkdir(parents=True, exist_ok=True)
        (self.state / "services.json").write_text(data if isinstance(data, str) else json.dumps(data))

    ENTRY = {"provides": "p", "session": ID, "session_id": A, "credential": "", "wake": "", "added_at": "t"}

    def test_a_file_that_cannot_be_used_is_never_written_over(self):
        for data in ("{nope", {"version": 2, "services": {}}, {"version": 1, "services": []},
                     {"version": 1, "services": {"a": {"provides": 1, "session": ID}}},
                     {"version": 1, "services": {"a": dict(self.ENTRY, provides="x\x1b[2J")}},
                     {"version": 1, "services": {"A B": self.ENTRY}}, []):
            self.file(data)
            before = (self.state / "services.json").read_text()
            with self.assertRaises(catalog.CatalogError, msg=data):
                catalog.load(self.state)
            self.assertEqual(self.add()[0], 2)
            self.assertEqual(self.run_("list")[0], 2)
            self.assertEqual(self.run_("remove", "a")[0], 2)
            self.assertEqual(catalog.forget(self.state, ID)[0], [])
            self.assertIn("services.json", catalog.forget(self.state, ID)[1])
            self.assertEqual((self.state / "services.json").read_text(), before)

    def test_files_that_would_crash_hang_or_leak_are_refused(self):
        token = "ghp_" + "a1B2" * 9
        for data in ("[" * 200000, {"version": True, "services": {}}, {"version": 1.0, "services": {}},
                     {"version": 1, "services": {"a": dict(self.ENTRY, credential=token)}},
                     {"version": 1, "services": {"a": dict(self.ENTRY, provides=token)}}):
            self.file(data)
            with self.assertRaises(catalog.CatalogError) as cm:
                catalog.load(self.state)
            self.assertNotIn(token, str(cm.exception))
            self.assertEqual(catalog.forget(self.state, ID)[0], [])
        (self.state / "services.json").unlink()
        os.mkfifo(self.state / "services.json")
        with self.assertRaises(catalog.CatalogError):
            catalog.load(self.state)
        self.assertEqual(catalog.forget(self.state, ID)[0], [])

    def test_unknown_fields_are_ignored_and_kept(self):
        self.file({"version": 1, "extra": 1, "services": {"old": dict(self.ENTRY, pack="x@1", session=ID2)}})
        self.assertEqual(self.add()[0], 0)
        data = json.loads((self.state / "services.json").read_text())
        self.assertEqual((data["extra"], data["services"]["old"]["pack"]), (1, "x@1"))
        self.assertEqual(self.names(), ["old", "repo"])

    def test_forget_removes_the_entries_of_that_session(self):
        self.add()
        self.assertEqual(catalog.forget(self.state, ID2), ([], ""))
        self.assertEqual(catalog.forget(self.state, ID), (["repo"], ""))
        self.assertEqual(self.names(), [])


class ForgetTest(RunBase):
    def setUp(self):
        super().setUp()
        self.registry([Row("u", "claude", "alice", A, str(self.cwd), "retired", "t", "srv", None, id=ID)])
        catalog.add(self.cfg.state_dir, "repo", {"provides": "p", "session": ID, "session_id": A, "credential": "",
                                                 "wake": "", "added_at": "t"})

    def runner(self):
        r = super().runner()
        r.on(["tmux", "-u", "list-panes"], cp(rc=1, err="no server running"))
        r.on(["tmux", "-u", "has-session"], cp(rc=1))
        return r

    def test_forget_takes_the_service_entry_with_it_and_says_so(self):
        with mock.patch("sampan.session_run.Tmux.require_panes", return_value=[]):
            self.assertEqual(cmd_forget(self.cfg, self.runner(), self.msgs.append, "u"), 0)
        self.assertEqual(catalog.load(self.cfg.state_dir), {})
        self.assertIn("repo", "\n".join(self.msgs))

    def test_a_directory_that_cannot_be_read_is_said(self):
        (self.cfg.state_dir / "services.json").write_text("{nope")
        with mock.patch("sampan.session_run.Tmux.require_panes", return_value=[]):
            self.assertEqual(cmd_forget(self.cfg, self.runner(), self.msgs.append, "u"), 0)
        self.assertIn("服務目錄沒有清", "\n".join(self.msgs))

    def test_dry_run_keeps_it(self):
        with mock.patch("sampan.session_run.Tmux.require_panes", return_value=[]):
            cmd_forget(self.cfg, self.runner(), self.msgs.append, "u", dry_run=True)
        self.assertEqual(list(catalog.load(self.cfg.state_dir)), ["repo"])


class DoctorTest(Base):
    def checks(self):
        return [(c.level, c.title) for c in doctor._services(self.cfg)]

    def test_nothing_without_services(self):
        self.assertEqual(self.checks(), [])

    def test_a_good_entry_says_nothing(self):
        self.add()
        self.assertEqual(self.checks(), [])

    def test_what_it_reports(self):
        self.add()
        self.registry(rows(conv=B))
        self.assertEqual([s for s, _ in self.checks()], ["info"])
        self.registry(rows(state="retired"))
        self.assertIn("retired", self.checks()[0][1])
        self.registry(rows()[1:])
        self.assertEqual(self.checks()[0][0], "warn")
        self.registry(rows())
        self.set_parent(ID2, ID)
        status, title = self.checks()[0]
        self.assertEqual(status, "warn")
        self.assertIn("下級", title)

    def test_a_broken_tree_json_is_left_to_the_tree_check(self):
        self.add()
        (self.state / "tree.json").write_text("{nope")
        self.assertEqual(self.checks(), [])

    def test_two_entries_on_one_session(self):
        self.add()
        data = json.loads((self.state / "services.json").read_text())
        data["services"]["twin"] = data["services"]["repo"]
        (self.state / "services.json").write_text(json.dumps(data))
        self.assertEqual([s for s, _ in self.checks()], ["warn"])

    def test_a_file_that_cannot_be_read(self):
        self.state.mkdir(parents=True, exist_ok=True)
        (self.state / "services.json").write_text("{nope")
        self.assertEqual(self.checks()[0][0], "warn")


class McpTest(Base):
    def server(self):
        self.status_fn = lambda *a, **k: []
        return server(self, CALLER_A)

    def test_list_services_is_read_only_and_needs_no_approval(self):
        self.assertNotIn("list_services", mcp_server.ACTING_TOOLS)
        tool = {t["name"]: t for t in mcp_server.tools_list(True)}["list_services"]
        self.assertNotIn("_meta", tool)
        self.assertEqual(tool["inputSchema"]["properties"], {})

    def test_list_services_answer(self):
        self.assertEqual(self.server().tool_list_services({}), {"services": []})
        self.add()
        self.registry(rows(conv=B))
        before = (self.state / "services.json").read_bytes()
        got = self.server().tool_list_services({})["services"]
        self.assertEqual(got, [{"name": "repo", "provides": "開 PR、推工作分支", "session": "s1", "id": ID,
                                "agent": "claude", "profile": "alice", "state": "active",
                                "credential": "gh：只限一個 repo", "wake": "restore", "approval": "confirm",
                                "conversation_changed": True}])
        self.assertEqual((self.state / "services.json").read_bytes(), before)

    def test_a_broken_file_is_a_tool_error(self):
        self.state.mkdir(parents=True, exist_ok=True)
        (self.state / "services.json").write_text("{nope")
        with self.assertRaises(mcp_server.ToolError):
            self.server().tool_list_services({})


class ProfileForgetTest(test_profile_ops.Base):
    toml = test_profile_ops.ForgetTest.toml
    forget = test_profile_ops.ForgetTest.forget

    def test_profile_forget_takes_the_entries_of_its_sessions(self):
        self.write_registry([Row("w1", "claude", "work", A, "/c", "active", id=ID)])
        catalog.add(self.cfg.state_dir, "repo", {"provides": "p", "session": ID, "session_id": A, "credential": "",
                                                 "wake": "", "added_at": "t"})
        rc, _ = self.forget("work")
        self.assertEqual(rc, 0)
        self.assertEqual(catalog.load(self.cfg.state_dir), {})
        self.assertIn("repo", "\n".join(self.msgs))


if __name__ == "__main__":
    unittest.main()
