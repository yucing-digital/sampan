"""0.42 roles stage 1: the source folder, approval, the stored copy, `new --role`, the guide line after a /clear, doctor."""
import dataclasses
import hashlib
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from sampan import cli, config, definitionscmd, deliver, dispatch, doctor, person, registry, roles, send
from sampan.registry import Row, load_rows, write_rows
from tests.fakes import FakeRunner
from tests.helpers import TOML, make_env
from tests.test_send import CALLER_A, ID_B, NOW, SID_B, Base

TEXT = "你是 reviewer。\n只看 diff。\n"
SHA = hashlib.sha256(TEXT.encode()).hexdigest()


class RolesBase(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.tmp = Path(self._tmp.name)
        self.src = self.tmp / "src"
        self.src.mkdir()
        cfg = make_env(self.tmp)
        self.cfg = dataclasses.replace(cfg, definitions=config.DefinitionsCfg(self.src))

    def put(self, name="reviewer", text=TEXT):
        (self.src / f"{name}.md").write_bytes(text.encode() if isinstance(text, str) else text)

    def approve(self, name="reviewer"):
        role = roles.read_source(self.cfg, name)
        roles.approve(self.cfg, role)
        return role


class SourceTest(RolesBase):
    def test_reads_and_hashes(self):
        self.put()
        r = roles.read_source(self.cfg, "reviewer")
        self.assertEqual((r.sha, r.text, r.sha8), (SHA, TEXT, SHA[:8]))

    def test_refuses_what_is_not_a_role_file(self):
        self.put("big", "x" * (roles.MAX_BYTES + 1))
        self.put("empty", "  \n")
        self.put("bad-utf8", b"\xff\xfe")
        self.put("bidi", "ok \u202e evil")
        self.put("zero", "ok\u200bhidden")
        self.put("ctl", "ok\x1b[31m")
        self.put("lonecr", "good line\rbad overwrite")
        self.put("ignorable", "a\u034fb")
        self.put("selector", "a\ufe0fb")
        self.put("tag", "a\U000e0041b")
        self.put("hangul", "a\u3164b")
        (self.src / "link.md").symlink_to(self.src / "big.md")
        (self.src / "dir.md").mkdir()
        for name in ("big", "empty", "bad-utf8", "bidi", "zero", "ctl", "lonecr", "ignorable", "selector", "tag", "hangul", "link", "dir", "missing"):
            with self.assertRaises(roles.RoleError, msg=name):
                roles.read_source(self.cfg, name)

    def test_names_are_checked(self):
        for name in ("../x", "Bad", "", "a" * 65, "-a", "a.b"):
            with self.assertRaises(roles.RoleError, msg=name):
                roles.read_source(self.cfg, name)

    def test_tab_and_newlines_are_fine(self):
        self.put("ok", "a\tb\r\nc\n")
        self.assertEqual(roles.read_source(self.cfg, "ok").text, "a\tb\r\nc\n")

    def test_no_source_set(self):
        cfg = dataclasses.replace(self.cfg, definitions=config.DefinitionsCfg())
        with self.assertRaises(roles.RoleError):
            roles.read_source(cfg, "reviewer")
        self.assertEqual(roles.source_names(cfg), [])

    def test_source_names(self):
        self.put("b-role")
        self.put("a-role")
        self.put("Bad")
        (self.src / "x.txt").write_text("x")
        self.assertEqual(roles.source_names(self.cfg), ["a-role", "b-role"])


class ConfigTest(unittest.TestCase):
    def load(self, extra):
        with tempfile.TemporaryDirectory() as t:
            return make_env(Path(t), TOML + extra).definitions

    def test_default_is_nothing(self):
        d = self.load("")
        self.assertEqual((d.path, d.problems, d.unknown), (None, (), ()))

    def test_path_and_home(self):
        self.assertEqual(self.load('\n[definitions]\npath = "/srv/roles"\n').path, Path("/srv/roles"))
        self.assertTrue(str(self.load('\n[definitions]\npath = "~/roles"\n').path).endswith("/home/roles"))

    def test_a_wrong_value_is_a_problem_not_an_error(self):
        for bad in ('path = "relative"', "path = 3", 'path = ""'):
            d = self.load(f"\n[definitions]\n{bad}\n")
            self.assertIsNone(d.path)
            self.assertTrue(d.problems, bad)

    def test_unknown_key(self):
        self.assertEqual(self.load('\n[definitions]\npath = "/a"\nfoo = 1\n').unknown, ("foo",))


class ApproveTest(RolesBase):
    def test_approve_stores_a_read_only_copy_named_by_sha(self):
        self.put()
        path = self.approve().sha and roles.role_path(self.cfg, SHA)
        self.assertEqual(path.read_text(), TEXT)
        self.assertEqual(path.stat().st_mode & 0o777, 0o400)
        self.assertEqual(roles.load_approvals(self.cfg)["reviewer"]["sha"], SHA)
        self.assertEqual(roles.approved_role(self.cfg, "reviewer", SHA[:8]), (SHA, path))

    def test_not_approved_and_wrong_sha8(self):
        self.put()
        with self.assertRaises(roles.RoleError) as e:
            roles.approved_role(self.cfg, "reviewer")
        self.assertIn("還沒核准", str(e.exception))
        self.approve()
        with self.assertRaises(roles.RoleError) as e:
            roles.approved_role(self.cfg, "reviewer", "deadbeef")
        self.assertIn(SHA[:8], str(e.exception))

    def test_a_changed_source_is_not_used_until_approved_again(self):
        self.put()
        self.approve()
        self.put(text="新版\n")
        self.assertEqual(roles.approved_role(self.cfg, "reviewer")[0], SHA)
        new = self.approve()
        self.assertEqual(roles.approved_role(self.cfg, "reviewer")[0], new.sha)
        self.assertTrue(roles.role_path(self.cfg, SHA).exists())  # the old copy stays

    def test_a_stored_copy_that_changed_or_went_is_refused(self):
        self.put()
        self.approve()
        p = roles.role_path(self.cfg, SHA)
        p.chmod(0o600)
        p.write_text("tampered")
        with self.assertRaises(roles.RoleError) as e:
            roles.approved_role(self.cfg, "reviewer")
        self.assertIn("被改過", str(e.exception))
        p.unlink()
        with self.assertRaises(roles.RoleError):
            roles.approved_role(self.cfg, "reviewer")

    def test_a_tampered_copy_is_replaced_by_the_next_approve(self):
        self.put()
        self.approve()
        p = roles.role_path(self.cfg, SHA)
        p.chmod(0o600)
        p.write_text("tampered")
        self.approve()
        self.assertEqual(p.read_text(), TEXT)

    def test_the_temp_file_is_never_an_existing_name_or_a_link(self):
        self.put()
        role = roles.read_source(self.cfg, "reviewer")
        d = roles.roles_dir(self.cfg)
        d.mkdir(parents=True)
        victim = self.tmp / "victim"
        victim.write_text("keep")
        with mock.patch("secrets.token_hex", return_value="0000"):
            (d / f".{role.sha}.tmp-{os.getpid()}-0000").symlink_to(victim)
            with self.assertRaises(OSError):
                roles.store(self.cfg, role)
        self.assertEqual(victim.read_text(), "keep")

    def test_the_guide_line_path_is_absolute(self):
        self.assertTrue(roles.guide_line("rel/x.md", SHA).split("：")[1].startswith("/"))

    def test_roles_folder_as_a_symlink_is_refused(self):
        self.put()
        self.cfg.state_dir.mkdir(parents=True, exist_ok=True)
        other = self.tmp / "elsewhere"
        other.mkdir()
        (self.cfg.state_dir / "roles").symlink_to(other)
        with self.assertRaises(roles.RoleError):
            roles.approve(self.cfg, roles.read_source(self.cfg, "reviewer"))
        self.assertEqual(list(other.iterdir()), [])

    def test_an_unreadable_approval_file_approves_nothing_and_is_not_overwritten(self):
        self.put()
        self.cfg.state_dir.mkdir(parents=True, exist_ok=True)
        roles.approvals_path(self.cfg).write_text("{nope")
        with self.assertRaises(roles.RoleError):
            roles.approved_role(self.cfg, "reviewer")
        with self.assertRaises(roles.RoleError):
            roles.approve(self.cfg, roles.read_source(self.cfg, "reviewer"))
        self.assertEqual(roles.approvals_path(self.cfg).read_text(), "{nope")

    def test_ref_parts(self):
        self.assertEqual(roles.ref_parts("a-b"), ("a-b", None))
        self.assertEqual(roles.ref_parts("a@1234abcd"), ("a", "1234abcd"))
        for bad in ("a@123", "a@XXXXXXXX", "A@12345678", "@12345678", "a@1234abcd0"):
            with self.assertRaises(roles.RoleError, msg=bad):
                roles.ref_parts(bad)

    def test_with_role(self):
        self.put()
        text, sha = roles.with_role(self.cfg, "reviewer", "hi")
        self.assertIsNone(sha)
        self.assertTrue(text.endswith("\n\nhi"))
        self.assertIn("沒附角色定義", text)
        self.approve()
        text, sha = roles.with_role(self.cfg, "reviewer", "hi")
        self.assertEqual(sha, SHA)
        self.assertEqual(text, f"〔角色定義：{roles.role_path(self.cfg, SHA)}（sha {SHA[:8]}｜file），請先讀這個檔〕\n\nhi")


class CommandTest(RolesBase):
    def run_(self, action, args, **kw):
        lines = []
        rc = definitionscmd.cmd_definitions(self.cfg, lines.append, action, args, **kw)
        return rc, "\n".join(lines)

    def test_list_show_approve(self):
        self.put()
        rc, text = self.run_("list", [])
        self.assertIn("reviewer  未核准", text)
        rc, text = self.run_("show", ["reviewer"])
        self.assertEqual(rc, 0)
        self.assertIn(SHA, text)
        self.assertIn("只看 diff", text)
        self.assertEqual(roles.load_approvals(self.cfg), {})
        rc, text = self.run_("approve", ["reviewer"], sha=SHA, ask=lambda _p: "y")
        self.assertEqual(rc, 0, text)
        self.assertIn(f"核准 {SHA[:8]}", self.run_("list", [])[1])
        self.put(text="改過\n")
        self.assertIn("來源已改成", self.run_("list", [])[1])

    def test_approve_needs_the_full_sha_and_a_yes(self):
        self.put()
        for sha in (None, SHA[:8], "0" * 64):
            rc, text = self.run_("approve", ["reviewer"], sha=sha, ask=lambda _p: "y")
            self.assertEqual(rc, 2, sha)
        self.assertEqual(self.run_("approve", ["reviewer"], sha=SHA, ask=lambda _p: "")[0], 2)
        self.assertEqual(self.run_("approve", ["reviewer"], sha=SHA, ask=lambda _p: (_ for _ in ()).throw(EOFError()))[0], 2)
        self.assertEqual(roles.load_approvals(self.cfg), {})

    def test_sha_is_only_for_approve(self):
        self.put()
        self.assertEqual(self.run_("show", ["reviewer"], sha=SHA)[0], 2)
        self.assertEqual(self.run_("list", [], sha=SHA)[0], 2)

    def test_usage_and_a_missing_source(self):
        for action, args in (("list", ["x"]), ("show", []), ("approve", ["a", "b"])):
            self.assertEqual(self.run_(action, args)[0], 2)
        self.assertEqual(self.run_("show", ["nope"])[0], 2)

    def test_only_a_person_may_approve(self):
        parser = cli.build_parser()
        for action, expect in (("approve", True), ("list", False), ("show", False)):
            args = parser.parse_args(["definitions", action, "x"])
            self.assertEqual(person.needs_person("definitions", args) is not None, expect, action)


class RegistryFieldsTest(RolesBase):
    def test_empty_role_fields_are_not_written_and_set_ones_round_trip(self):
        rows = [Row("a", "claude", "p", "s1", "/c", id="i1"), Row("b", "claude", "p", "s2", "/c", id="i2",
                                                                    role="reviewer", role_sha=SHA, role_sid="s2")]
        write_rows(self.cfg.registry_path, rows, "t", self.cfg.history_dir)
        data = json.loads(self.cfg.registry_path.read_text())["sessions"]
        self.assertNotIn("role", data[0])
        self.assertNotIn("role_sha", data[0])
        self.assertEqual((data[1]["role"], data[1]["role_sha"], data[1]["role_sid"]), ("reviewer", SHA, "s2"))
        back = load_rows(self.cfg.registry_path)
        self.assertEqual((back[1].role, back[1].role_sha, back[1].role_sid), ("reviewer", SHA, "s2"))

    def test_merge_keeps_the_role_when_the_session_is_seen_again(self):
        old = [Row("b", "claude", "p", "s2", "/c", id="i2", role="reviewer", role_sha=SHA, role_sid="s2")]
        ob = [registry.Observed("b", "claude", "p", "s3", "/c", 7)]
        res = registry.merge(old, ob, {"b"}, "now", "srv")
        self.assertEqual((res.rows[0].role, res.rows[0].role_sha, res.rows[0].role_sid, res.rows[0].session_id),
                         ("reviewer", SHA, "s2", "s3"))


class SendTest(Base):
    """The guide line goes in front of a message when the conversation is not the one the role was put into."""

    def setUp(self):
        super().setUp()
        self.src = self.cfg.state_dir.parent / "src"
        self.src.mkdir()
        (self.src / "reviewer.md").write_text(TEXT)
        self.cfg = dataclasses.replace(self.cfg, definitions=config.DefinitionsCfg(self.src))
        roles.approve(self.cfg, roles.read_source(self.cfg, "reviewer"))
        self.guide = roles.guide_line(roles.role_path(self.cfg, SHA), SHA)
        self.reg(role="reviewer", role_sha=SHA, role_sid=SID_B)

    def reg(self, **kw):
        write_rows(self.cfg.registry_path, [Row("b", "claude", "alice", SID_B, "/c", id=ID_B, **kw)], "t", self.cfg.history_dir)

    def row(self):
        return load_rows(self.cfg.registry_path)[0]

    def deliver(self, d):
        with mock.patch.object(deliver, "to_claude", return_value=None):
            return self.advance(FakeRunner(strict=True), d.id)

    def test_same_conversation_adds_nothing(self):
        d = self.submit()
        self.assertNotIn("角色定義", d.text)
        self.assertNotIn(send.ROLE_KEY, self.stored(d.id).extra)

    def test_a_new_conversation_gets_the_line_once_it_is_sent(self):
        new = "99999999-2222-3333-4444-555555555555"
        self.set_row("b", sid=new)
        d = self.submit()
        self.assertIn(self.guide + "\n\nhello", d.text)
        self.assertEqual(self.row().role_sid, SID_B)  # not before it went out
        self.assertEqual(self.deliver(d).state, "sent")
        r = self.row()
        self.assertEqual((r.role, r.role_sha, r.role_sid), ("reviewer", SHA, new))
        d2 = self.submit(message="again")
        self.assertNotIn("角色定義", d2.text)

    def test_a_message_taken_through_the_inbox_marks_the_role_too(self):
        from sampan import inbox
        from tests.test_ctx_notify import mcp_caller
        new = "99999999-2222-3333-4444-555555555555"
        self.set_row("b", sid=new)
        d = self.submit()
        self.assertIn("角色定義", d.text)
        text = inbox.take(self.cfg, mcp_caller(ID_B, "b"), rows=list(self.rows.values()), now=NOW)
        self.assertIn(d.id, text)
        self.assertEqual(self.stored(d.id).state, "sent")
        self.assertEqual(self.row().role_sid, new)
        self.assertNotIn("角色定義", self.submit(message="next").text)

    def test_a_cancelled_message_does_not_mark_the_role_as_delivered(self):
        new = "99999999-2222-3333-4444-555555555555"
        self.set_row("b", sid=new)
        d = self.submit()
        self.assertIn("角色定義", d.text)
        self.assertEqual(self.row().role_sid, SID_B)
        self.assertIn("角色定義", self.submit(message="second").text)

    def test_raw_sends_never_get_the_line(self):
        self.set_row("b", sid="99999999-2222-3333-4444-555555555555")
        d = self.submit(message="/clear", raw=True)
        self.assertEqual(d.text, "/clear")

    def test_an_unapproved_role_still_sends_with_a_note_and_is_tried_again(self):
        roles.approvals_path(self.cfg).unlink()
        self.set_row("b", sid="99999999-2222-3333-4444-555555555555")
        d = self.submit()
        self.assertIn("沒附角色定義", d.text)
        self.assertIn("還沒核准", d.text)
        self.assertNotIn(send.ROLE_KEY, self.stored(d.id).extra)
        self.deliver(d)
        self.assertEqual(self.row().role_sid, SID_B)

    def test_a_session_without_a_role_is_untouched(self):
        self.reg()
        self.set_row("b", sid="99999999-2222-3333-4444-555555555555")
        self.assertEqual(self.submit().text.count("角色"), 0)

    def test_a_row_with_no_conversation_yet_gets_no_line(self):
        self.set_row("b", sid="")
        self.assertNotIn("角色定義", self.submit().text)

    def test_a_codex_row_whose_role_sid_is_empty_gets_the_line_once(self):
        write_rows(self.cfg.registry_path, [Row("c", "codex", "codex", "t1", "/c", id="cccc", role="reviewer", role_sha=SHA)], "t",
                   self.cfg.history_dir)
        self.set_row("c", id="cccc")
        d = self.submit(to="c")
        self.assertIn(self.guide, d.text)

    def test_batch_gets_the_line_for_the_session_that_needs_it(self):
        self.set_row("b", sid="99999999-2222-3333-4444-555555555555")
        b = send.submit_batch(self.cfg, FakeRunner(strict=True), CALLER_A, ["b"], "hi", raw=False, notify=False, now=NOW,
                              status_fn=self.status_fn)
        self.assertIn(self.guide, b.items[0].text)
        self.assertIn(send.ROLE_KEY, self.stored(b.items[0].id).extra)

    def test_a_registry_that_cannot_be_read_leaves_the_message_alone(self):
        self.cfg.registry_path.write_text("{nope")
        self.set_row("b", sid="99999999-2222-3333-4444-555555555555")
        self.assertEqual(self.submit().text.count("角色"), 0)


class NewTest(RolesBase):
    def test_a_role_that_is_not_approved_is_refused_before_anything_is_made(self):
        from sampan import session_run
        self.put()
        lines = []
        run = FakeRunner(strict=True)
        rc = session_run._cmd_new(self.cfg, run, lines.append, "n1", "claude:alice", str(self.tmp), role="reviewer@" + SHA[:8])
        self.assertEqual(rc, 2)
        self.assertIn("還沒核准", "\n".join(lines))

    def test_a_wrong_sha8_is_refused(self):
        from sampan import session_run
        self.put()
        self.approve()
        lines = []
        rc = session_run._cmd_new(self.cfg, FakeRunner(strict=True), lines.append, "n1", "claude:alice", str(self.tmp),
                                  role="reviewer@deadbeef")
        self.assertEqual(rc, 2)
        self.assertIn(SHA[:8], "\n".join(lines))


class CodexNoteTest(unittest.TestCase):
    def test_a_codex_row_that_save_will_make_is_warned_about(self):
        from sampan import session_run
        lines = []
        session_run._late_role_note(lines.append, "n1", "reviewer")
        session_run._late_role_note(lines.append, "n2", "")
        self.assertEqual(len(lines), 1)
        self.assertIn("n1", lines[0])


class NewRoleTest(RolesBase):
    B = "bbbbbbbb-0000-4000-8000-000000000002"

    def runner(self):
        from tests.fakes import cp
        r = FakeRunner(strict=True)
        r.on(["tmux", "-u", "list-panes"], cp(out=""))
        r.on(["tmux", "-u", "new-session"], cp(out="%50\n"))
        r.on(["tmux", "-u", "set-option"], cp())
        r.on(["tmux", "-u", "has-session"], cp(rc=1))
        r.on(["tmux", "-u", "list-sessions", "-F"], cp())
        r.on(["tmux", "-u", "send-keys"], cp())
        r.on(["ps", "-A"], cp(out=""))
        return r

    def test_a_role_with_and_without_a_message(self):
        from sampan import session_run
        self.put()
        self.approve()
        for name, msg in (("n1", "do it"), ("n2", None)):
            lines = []
            rc = session_run._cmd_new(self.cfg, self.runner(), lines.append, name, "claude:work", str(self.tmp), message=msg,
                                      sleep=lambda _: None, timeout=1, uuid4=lambda: self.B, role=f"reviewer@{SHA[:8]}")
            self.assertEqual(rc, 1, lines)
        rows = {r.tmux: r for r in load_rows(self.cfg.registry_path)}
        for name in ("n1", "n2"):
            self.assertEqual((rows[name].role, rows[name].role_sha, rows[name].role_sid), ("reviewer", SHA, self.B))
        texts = {d.to_name: d.text for d in dispatch.load(self.cfg.state_dir)}
        guide = roles.guide_line(roles.role_path(self.cfg, SHA), SHA)
        self.assertIn(guide + "\n\ndo it", texts["n1"])
        self.assertTrue(texts["n2"].rstrip().endswith(guide))


class DoctorTest(RolesBase):
    def checks(self):
        return doctor._roles(self.cfg)

    def test_nothing_to_say_without_roles(self):
        cfg = dataclasses.replace(self.cfg, definitions=config.DefinitionsCfg())
        self.assertEqual(doctor._roles(cfg), [])

    def test_source_drift_and_a_lost_copy(self):
        self.put()
        self.approve()
        self.assertEqual(self.checks(), [])
        self.put(text="改\n")
        self.assertTrue(any("來源已改成" in c.title for c in self.checks()))
        roles.role_path(self.cfg, SHA).unlink()
        self.assertTrue(any(c.level == "warn" and "存檔不能用" in c.title for c in self.checks()))

    def test_a_session_with_an_unapproved_role_and_the_read_hint(self):
        self.put()
        write_rows(self.cfg.registry_path, [Row("a", "claude", "alice", "s1", "/c", id="i1", role="reviewer")], "t", self.cfg.history_dir)
        titles = [c.title for c in self.checks()]
        self.assertTrue(any("沒有核准" in t for t in titles))
        self.assertTrue(any("沒有允許讀角色資料夾" in t for t in titles))

    def test_read_allowed_by_a_rule_for_the_folder_or_above(self):
        prof = next(iter(self.cfg.profiles.values()))
        settings = Path(prof.config_dir) / "settings.json"
        settings.parent.mkdir(parents=True, exist_ok=True)
        target = str((self.cfg.state_dir / "roles").resolve())
        for rule, want in (("Read", True), (f"Read(/{target}/**)", True), (f"Read(/{target}/*)", True),
                           ("Read(//elsewhere/**)", False), (f"Read({target}/**)", False), ("Bash(ls)", False), (f"Read(/{str(self.cfg.state_dir.resolve())}/**)", True)):
            settings.write_text(json.dumps({"permissions": {"allow": [rule]}}))
            self.assertEqual(doctor._read_allowed(self.cfg, prof), want, rule)
        settings.write_text("{nope")
        self.assertFalse(doctor._read_allowed(self.cfg, prof))


class CliTest(unittest.TestCase):
    def test_new_has_role_and_a_role_alone_goes_through_the_agent_gate(self):
        args = cli.build_parser().parse_args(["new", "n1", "claude:alice", "/tmp", "--role", "reviewer"])
        self.assertEqual((args.role, args.message), ("reviewer", None))
        src = (Path(cli.__file__)).read_text()
        self.assertIn("if args.message is not None or args.role is not None:", src)
        self.assertIn('(cmd == "new" and (args.message is not None or args.role is not None))', src)


if __name__ == "__main__":
    unittest.main()
