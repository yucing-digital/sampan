"""0.43: the per-session environment (envstore, `sampan env`, `new --env`) and the launch paths that refuse before they
stop or create anything when it does not pass."""
import argparse
import dataclasses
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from sampan import cli, doctor, envcmd, envstore, launch, mcp_server, person, profile_ops, steps
from sampan import plugin_apply as pa
from sampan.registry import Row, load_rows, write_rows
from sampan.restart import RestartPlan, cmd_restart
from sampan.restore import cmd_restore, start_one
from sampan.session_run import cmd_forget, cmd_move, cmd_new
from tests.fakes import FakeRunner, cp
from tests.helpers import TOML, make_env
from tests.test_restore import A, B, dead
from tests.test_restore import Base as RestoreBase
from tests.test_session_move import MoveFixture
from tests.test_session_run import Base as RunBase

ID = "11111111-0000-4000-8000-000000000001"
ID2 = "22222222-0000-4000-8000-000000000002"
TOKENS = ("GH_TOKEN", "GITHUB_TOKEN", "GH_ENTERPRISE_TOKEN", "GITHUB_ENTERPRISE_TOKEN")


def gh_dir(tmp, name="gh"):
    d = Path(tmp) / name
    d.mkdir(exist_ok=True)
    d.chmod(0o700)
    return str(d)


class StoreBase(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(lambda: __import__("shutil").rmtree(self.tmp, ignore_errors=True))
        self.cfg = make_env(self.tmp, TOML)
        self.gh = gh_dir(self.tmp)
        self.state = self.cfg.state_dir

    def record(self, sid=ID, **env):
        for k, v in (env or {"GH_CONFIG_DIR": self.gh}).items():
            envstore.set_value(self.state, sid, k, v, "conv-1")

    def file(self, sid=ID):
        return envstore.path(self.state, sid)


class ValueTest(StoreBase):
    def test_a_good_folder_passes(self):
        self.assertIsNone(envstore.value_problem("GH_CONFIG_DIR", self.gh))

    def test_what_does_not_pass(self):
        f = Path(self.tmp) / "afile"
        f.write_text("x")
        link = Path(self.tmp) / "link"
        link.symlink_to(self.gh)
        loose = Path(self.tmp) / "loose"
        loose.mkdir()
        loose.chmod(0o777)
        group = Path(self.tmp) / "group"
        group.mkdir()
        group.chmod(0o770)
        for key, value in (("PATH", self.gh), ("GH_TOKEN", "x"), ("GH_CONFIG_DIR", ""), ("GH_CONFIG_DIR", "relative/dir"),
                           ("GH_CONFIG_DIR", self.gh + "/../gh"), ("GH_CONFIG_DIR", self.gh + "//"), ("GH_CONFIG_DIR", self.gh + "\n"),
                           ("GH_CONFIG_DIR", self.gh + "\x1b[0m"), ("GH_CONFIG_DIR", self.gh + "\u202e"),
                           ("GH_CONFIG_DIR", "/" + "a" * 1100), ("GH_CONFIG_DIR", str(self.tmp / "missing")),
                           ("GH_CONFIG_DIR", str(f)), ("GH_CONFIG_DIR", str(link)), ("GH_CONFIG_DIR", str(loose)),
                           ("GH_CONFIG_DIR", str(group)), ("GH_CONFIG_DIR", 5)):
            self.assertIsNotNone(envstore.value_problem(key, value), (key, value))

    def test_a_folder_of_somebody_else_does_not_pass(self):
        with mock.patch.object(envstore.os, "getuid", return_value=os.getuid() + 1):
            self.assertIn("不是你自己", envstore.value_problem("GH_CONFIG_DIR", self.gh))

    def test_parse_pair(self):
        self.assertEqual(envstore.parse_pair("GH_CONFIG_DIR=/a b/c"), ("GH_CONFIG_DIR", "/a b/c"))
        self.assertEqual(envstore.parse_pair("GH_CONFIG_DIR=~/x", "/home/u"), ("GH_CONFIG_DIR", "/home/u/x"))
        for bad in ("GH_CONFIG_DIR", "gh=1", "=x", "1A=x", ""):
            self.assertIsInstance(envstore.parse_pair(bad), str, bad)


class StoreTest(StoreBase):
    def test_round_trip_is_private(self):
        self.record()
        rec = envstore.load(self.state, ID)
        self.assertEqual((rec.env, rec.session_id), ({"GH_CONFIG_DIR": self.gh}, "conv-1"))
        self.assertEqual(self.file().stat().st_mode & 0o777, 0o600)
        self.assertEqual(self.file().parent.stat().st_mode & 0o777, 0o700)
        self.assertIsNone(envstore.load(self.state, ID2))
        self.assertEqual(envstore.all_ids(self.state), [ID])

    def test_unset_one_key_and_the_whole_record(self):
        self.record()
        self.assertFalse(envstore.unset(self.state, ID, "OTHER"))
        self.assertTrue(envstore.unset(self.state, ID, "GH_CONFIG_DIR"))
        self.assertFalse(self.file().exists())
        self.assertFalse(envstore.unset(self.state, ID))

    def test_a_broken_record_is_an_error_and_is_not_written_over(self):
        for text in ("{nope", json.dumps({"version": 2, "env": {}}), json.dumps({"version": 1, "env": {"A": 1}}),
                     json.dumps({"version": 1}), "[]"):
            envstore.directory(self.state).mkdir(parents=True, exist_ok=True)
            self.file().write_text(text)
            with self.assertRaises(envstore.EnvError, msg=text):
                envstore.load(self.state, ID)
            with self.assertRaises(envstore.EnvError, msg=text):
                envstore.set_value(self.state, ID, "GH_CONFIG_DIR", self.gh)
            with self.assertRaises(envstore.EnvError, msg=text):
                envstore.unset(self.state, ID, "GH_CONFIG_DIR")
            self.assertEqual(self.file().read_text(), text)
            self.assertTrue(envstore.unset(self.state, ID))  # the way to repair it: remove it whole
            self.assertFalse(self.file().exists())

    def test_a_symlinked_file_or_folder_is_not_followed(self):
        self.record()
        other = self.tmp / "other.json"
        other.write_text(self.file().read_text())
        self.file().unlink()
        self.file().symlink_to(other)
        with self.assertRaises(envstore.EnvError):
            envstore.load(self.state, ID)
        self.file().unlink()
        real = self.tmp / "realenv"
        real.mkdir()
        envstore.directory(self.state).rmdir()
        envstore.directory(self.state).symlink_to(real)
        with self.assertRaises(envstore.EnvError):
            envstore.load(self.state, ID2)
        with self.assertRaises(envstore.EnvError):
            envstore.set_value(self.state, ID2, "GH_CONFIG_DIR", self.gh)

    def test_the_folder_unreadable_refuses_every_session(self):
        self.record()
        envstore.directory(self.state).chmod(0)
        self.addCleanup(lambda: envstore.directory(self.state).chmod(0o700))
        if os.access(envstore.directory(self.state), os.R_OK):
            self.skipTest("this user can read a mode 0 folder")
        with self.assertRaises(envstore.EnvError):
            envstore.load(self.state, ID2)

    def test_unsafe_ids_have_no_record_and_cannot_get_one(self):
        self.assertIsNone(envstore.load(self.state, "../x"))
        with self.assertRaises(envstore.EnvError):
            envstore.set_value(self.state, "../x", "GH_CONFIG_DIR", self.gh)
        with self.assertRaises(envstore.EnvError):
            envstore.path(self.state, "")

    def test_forget_never_raises(self):
        envstore.forget(self.state, ID)
        self.record()
        envstore.forget(self.state, ID)
        self.assertFalse(self.file().exists())


class LaunchEnvTest(StoreBase):
    def row(self, **kw):
        return Row("s1", kw.pop("agent", "claude"), kw.pop("profile", "alice"), A, "/c", id=kw.pop("id", ID))

    def test_no_record_no_id_or_an_empty_record_is_nothing(self):
        self.assertEqual(envstore.launch_env(self.cfg, self.row()), ({}, ()))
        self.assertEqual(envstore.launch_env(self.cfg, self.row(id="")), ({}, ()))
        self.assertIsNone(envstore.problem(self.cfg, self.row()))

    def test_a_good_record_sets_the_folder_and_unsets_every_token(self):
        self.record()
        self.assertEqual(envstore.launch_env(self.cfg, self.row()), ({"GH_CONFIG_DIR": self.gh}, TOKENS))

    def test_it_is_checked_again_at_launch(self):
        self.record()
        Path(self.gh).rmdir()
        with self.assertRaises(envstore.EnvProblem) as c:
            envstore.launch_env(self.cfg, self.row())
        self.assertIn("s1", str(c.exception))
        self.assertIn("不存在", str(c.exception))
        self.assertIsInstance(c.exception, ValueError)
        self.assertIn("不存在", envstore.problem(self.cfg, self.row()))

    def test_a_record_edited_by_hand_to_another_name_is_refused(self):
        self.record()
        data = json.loads(self.file().read_text())
        data["env"]["PATH"] = "/x"
        self.file().write_text(json.dumps(data))
        self.assertIn("不支援", envstore.problem(self.cfg, self.row()))

    def test_an_unreadable_record_is_a_problem_only_for_its_own_session(self):
        envstore.directory(self.state).mkdir(parents=True)
        self.file().write_text("{nope")
        self.assertIn("讀不了", envstore.problem(self.cfg, self.row()))
        self.assertIsNone(envstore.problem(self.cfg, self.row(id=ID2)))

    def test_problems_by_name(self):
        write_rows(self.cfg.registry_path, [Row("s1", "claude", "alice", A, "/c", id=ID), Row("s2", "claude", "alice", B, "/c", id=ID2)],
                   "t", self.cfg.history_dir)
        self.record()
        self.record(ID2, GH_CONFIG_DIR=str(self.tmp / "gone"))
        got = envstore.problems(self.cfg, ["s1", "s2", "nobody"])
        self.assertEqual(list(got), ["s2"])


class LaunchLineTest(StoreBase):
    def test_claude_with_a_profile_folder(self):
        line = launch.launch_line(self.cfg, "claude", "work", resume=A, env=({"GH_CONFIG_DIR": "/a b/gh"}, TOKENS))
        cfgdir = self.cfg.profiles["work"].config_dir
        self.assertEqual(line, f"env -u GH_TOKEN -u GITHUB_TOKEN -u GH_ENTERPRISE_TOKEN -u GITHUB_ENTERPRISE_TOKEN "
                               f"'GH_CONFIG_DIR=/a b/gh' CLAUDE_CONFIG_DIR={cfgdir} claude --resume {A}")

    def test_claude_on_the_home_profile_keeps_unsetting_its_own_folder(self):
        line = launch.launch_line(self.cfg, "claude", "alice", resume=A, env=({"GH_CONFIG_DIR": "/g"}, TOKENS))
        self.assertTrue(line.startswith("env -u CLAUDE_CONFIG_DIR -u GH_TOKEN"), line)
        self.assertIn("GH_CONFIG_DIR=/g claude --resume", line)

    def test_codex(self):
        line = launch.launch_line(self.cfg, "codex", "codex", resume=B, env=({"GH_CONFIG_DIR": "/g"}, TOKENS))
        self.assertTrue(line.startswith("env -u GH_TOKEN"), line)
        self.assertIn("GH_CONFIG_DIR=/g codex resume", line)

    def test_without_env_the_line_is_what_it_always_was(self):
        self.assertEqual(launch.launch_line(self.cfg, "claude", "alice", resume=A),
                         launch.launch_line(self.cfg, "claude", "alice", resume=A, env=({}, ())))
        self.assertEqual(launch.launch_line(self.cfg, "claude", "alice", resume=A), f"env -u CLAUDE_CONFIG_DIR claude --resume {A}")

    def test_launch_cmd_reads_the_record_and_raises_when_it_does_not_pass(self):
        row = Row("s1", "claude", "alice", A, "/c", id=ID)
        self.record()
        self.assertIn(f"GH_CONFIG_DIR={self.gh}", steps.launch_cmd(self.cfg, row))
        Path(self.gh).rmdir()
        with self.assertRaises(envstore.EnvProblem):
            steps.launch_cmd(self.cfg, row)


class EnvCmdTest(StoreBase):
    def setUp(self):
        super().setUp()
        write_rows(self.cfg.registry_path, [Row("s1", "claude", "alice", A, "/c", id=ID), Row("s2", "codex", "codex", B, "/c", id=ID2)],
                   "t", self.cfg.history_dir)
        self.lines = []

    def run_(self, action, *args):
        self.lines.clear()
        rc = envcmd.cmd_env(self.cfg, None, self.lines.append, action, list(args))
        return rc, "\n".join(self.lines)

    def test_set_show_unset(self):
        rc, text = self.run_("set", "s1", f"GH_CONFIG_DIR={self.gh}")
        self.assertEqual(rc, 0, text)
        self.assertIn("下次啟動才生效", text)
        self.assertEqual(envstore.load(self.state, ID).env, {"GH_CONFIG_DIR": self.gh})
        rc, text = self.run_("show", "s1")
        self.assertIn("✔ 合格", text)
        rc, text = self.run_("show")
        self.assertIn("s1：", text)
        self.assertEqual(self.run_("unset", "s1", "GH_CONFIG_DIR")[0], 0)
        self.assertIsNone(envstore.load(self.state, ID))
        self.assertIn("沒有 env 紀錄", self.run_("unset", "s1")[1])
        self.assertIn("沒有 env 紀錄", self.run_("show", "s1")[1])
        self.assertIn("沒有任何", self.run_("show")[1])

    def test_codex_sessions_can_be_set_after_they_are_registered(self):
        self.assertEqual(self.run_("set", "s2", f"GH_CONFIG_DIR={self.gh}")[0], 0)

    def test_wrong_input_changes_nothing(self):
        f = self.tmp / "f"
        f.write_text("x")
        for args in (("set", "s1"), ("set", "s1", "GH_TOKEN=abc"), ("set", "s1", "GH_CONFIG_DIR=relative"), ("set", "s1", f"GH_CONFIG_DIR={f}"),
                     ("set", "nobody", f"GH_CONFIG_DIR={self.gh}"), ("set", "s1", "nope"), ("unset",), ("unset", "s1", "PATH"),
                     ("unset", "s1", "GH_CONFIG_DIR", "x"), ("show", "a", "b")):
            rc, text = self.run_(*args)
            self.assertEqual(rc, 2, (args, text))
        self.assertEqual(envstore.all_ids(self.state), [])

    def test_a_broken_record_is_not_written_over_but_can_be_removed(self):
        envstore.directory(self.state).mkdir(parents=True)
        self.file().write_text("{nope")
        rc, text = self.run_("set", "s1", f"GH_CONFIG_DIR={self.gh}")
        self.assertEqual(rc, 2)
        self.assertIn("什麼都沒改", text)
        self.assertEqual(self.file().read_text(), "{nope")
        self.assertEqual(self.run_("show", "s1")[0], 0)
        self.assertEqual(self.run_("unset", "s1")[0], 0)
        self.assertFalse(self.file().exists())

    def test_show_says_when_the_conversation_changed_and_when_a_value_stopped_passing(self):
        self.run_("set", "s1", f"GH_CONFIG_DIR={self.gh}")
        Path(self.gh).rmdir()
        rows = load_rows(self.cfg.registry_path)
        rows[0].session_id = "another"
        write_rows(self.cfg.registry_path, rows, "t", self.cfg.history_dir)
        text = self.run_("show", "s1")[1]
        self.assertIn("❌", text)
        self.assertIn("設定時的對話", text)

    def test_the_action_is_logged_without_the_value(self):
        from sampan import actionlog
        self.run_("set", "s1", f"GH_CONFIG_DIR={self.gh}")
        log = actionlog.log_path(self.cfg).read_text()
        self.assertIn("env set s1", log)
        self.assertNotIn(self.gh, log)


class PersonTest(unittest.TestCase):
    def ns(self, cmd, **kw):
        return argparse.Namespace(cmd=cmd, **kw)

    def test_env_set_and_unset_are_a_persons_and_show_is_not(self):
        for action, want in (("set", "sampan env set"), ("unset", "sampan env unset"), ("show", None)):
            self.assertEqual(person.needs_person("env", self.ns("env", action=action), False), want, action)

    def test_new_is_anyones_but_new_env_is_a_persons(self):
        self.assertIsNone(person.needs_person("new", self.ns("new", env=None, dry_run=False), False))
        self.assertIsNone(person.needs_person("new", self.ns("new", env=[], dry_run=False), False))
        self.assertEqual(person.needs_person("new", self.ns("new", env=["GH_CONFIG_DIR=/x"], dry_run=False), False), "sampan new --env")
        self.assertEqual(person.needs_person("new", self.ns("new", env=["GH_CONFIG_DIR=/x"], dry_run=False), True), "sampan new --env")

    def test_the_parser_has_both(self):
        p = cli.build_parser()
        a = p.parse_args(["new", "n", "alice", "/c", "--env", "GH_CONFIG_DIR=/x", "--env", "A=b"])
        self.assertEqual(a.env, ["GH_CONFIG_DIR=/x", "A=b"])
        self.assertEqual(p.parse_args(["env", "show"]).action, "show")

    def test_mcp_new_session_has_no_env_parameter(self):
        tool = next(t for t in mcp_server.TOOLS if t["name"] == "new_session")
        self.assertNotIn("env", tool["inputSchema"]["properties"])


class RestorePreflightTest(RestoreBase):
    """restore, send --restore: an env that does not pass is no launch, and nothing is created for it."""

    def setUp(self):
        super().setUp()
        self.gh = gh_dir(self.tmp)
        self.transcript(A)
        self.registry([Row("x", "claude", "alice", A, str(self.cwd), id=ID)])

    def good(self):
        envstore.set_value(self.cfg.state_dir, ID, "GH_CONFIG_DIR", self.gh)

    def bad(self):
        self.good()
        Path(self.gh).rmdir()

    def test_start_one_refuses_before_it_creates_anything(self):
        self.bad()
        r = self.runner()
        why = start_one(self.cfg, r, "x", sleep=self.sleep, out=self.msgs.append, alive=dead)
        self.assertIn("env GH_CONFIG_DIR 不合格", why)
        self.assertEqual(r.called(["tmux", "-u", "new-session"]), [])
        self.assertEqual(self.keys(), [])

    def test_start_one_refuses_before_a_profile_switch_moves_a_transcript(self):
        self.bad()
        r = self.runner()
        with mock.patch("sampan.session_run.rehome_stopped") as rehome:
            why = start_one(self.cfg, r, "x", sleep=self.sleep, out=self.msgs.append, alive=dead, profile="work")
        self.assertIn("不合格", why)
        rehome.assert_not_called()

    def test_start_one_with_a_good_env_launches_with_it(self):
        self.good()
        r = self.runner()
        self.assertIsNone(start_one(self.cfg, r, "x", sleep=self.sleep, out=self.msgs.append, alive=dead))
        line = [k[1] for k in self.keys() if len(k) > 1 and k[1] != "Enter"][0]
        self.assertIn(f"GH_CONFIG_DIR={self.gh}", line)
        self.assertIn("-u GH_TOKEN", line)

    def test_restore_marks_it_skipped_with_the_reason_and_creates_nothing(self):
        self.bad()
        r = self.runner()
        rc = cmd_restore(self.cfg, r, self.msgs.append, None, names=("x",), confirm=False, alive=dead, sleep=self.sleep, wait=False)
        self.assertEqual(rc, 1)
        self.assertEqual(r.called(["tmux", "-u", "new-session"]), [])
        self.assertEqual(self.keys(), [])
        self.assertIn("env GH_CONFIG_DIR 不合格", self.text())

    def test_one_bad_row_does_not_stop_the_others(self):
        self.transcript(B)
        self.registry([Row("x", "claude", "alice", A, str(self.cwd), id=ID), Row("y", "claude", "alice", B, str(self.cwd), id=ID2)])
        self.bad()
        r = self.runner()
        cmd_restore(self.cfg, r, self.msgs.append, None, names=("x", "y"), confirm=False, alive=dead, sleep=self.sleep, wait=False)
        made = [c["args"] for c in r.called(["tmux", "-u", "new-session"])]
        self.assertEqual(len(made), 1)
        self.assertIn("y", " ".join(made[0]))

    def test_the_last_guard_in_launch_builds_the_line_before_tmux_new_session(self):
        from sampan.restore import _launch
        self.bad()
        r = self.runner()
        row = load_rows(self.cfg.registry_path)[0]
        with mock.patch.object(envstore, "problem", return_value=None):  # as if the check before had passed a moment earlier
            self.assertIsNone(_launch(self.cfg, __import__("sampan.tmux", fromlist=["Tmux"]).Tmux(r), row, mock.Mock(panes=[]),
                                      self.msgs.append, self.sleep, False))
        self.assertEqual(r.called(["tmux", "-u", "new-session"]), [])
        self.assertIn("不合格", self.text())

    def test_dry_run_prints_the_reason_not_a_line(self):
        self.bad()
        r = self.runner()
        cmd_restore(self.cfg, r, self.msgs.append, None, names=("x",), dry_run=True, alive=dead, sleep=self.sleep)
        text = self.text()
        self.assertIn("不合格", text)
        self.assertNotIn("--resume", text)

    def test_a_broken_record_refuses_that_row(self):
        envstore.directory(self.cfg.state_dir).mkdir(parents=True)
        envstore.path(self.cfg.state_dir, ID).write_text("{nope")
        r = self.runner()
        why = start_one(self.cfg, r, "x", sleep=self.sleep, out=self.msgs.append, alive=dead)
        self.assertIn("讀不了", why)
        self.assertEqual(r.called(["tmux", "-u", "new-session"]), [])


class RestartPreflightTest(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(lambda: __import__("shutil").rmtree(self.tmp, ignore_errors=True))
        self.cfg = make_env(self.tmp)
        self.gh = gh_dir(self.tmp)
        write_rows(self.cfg.registry_path, [Row("a", "claude", "alice", A, "/c", id=ID), Row("b", "claude", "alice", B, "/c", id=ID2)],
                   "t", self.cfg.history_dir)
        envstore.set_value(self.cfg.state_dir, ID, "GH_CONFIG_DIR", str(self.tmp / "gone"))
        self.lines = []

    def test_cmd_restart_does_not_stop_a_session_whose_env_would_refuse_the_restore(self):
        stopped, restored = [], []

        def stop_fn(cfg, run, out, **kw):
            stopped.append(kw["names"])
            kw["stopped"].extend(kw["names"])
            return 0

        def restore_fn(cfg, run, out, ask, **kw):
            restored.append(kw["names"])
            return 0
        cmd_restart(self.cfg, None, self.lines.append, None, RestartPlan(["a", "b"], [], []), stop_fn=stop_fn, restore_fn=restore_fn)
        self.assertEqual(stopped, [("b",)])
        self.assertEqual(restored, [("b",)])
        text = "\n".join(self.lines)
        self.assertIn("略過：a（env 不合格，沒有動", text)

    def test_cmd_restart_says_it_refused_something(self):
        rc = cmd_restart(self.cfg, None, self.lines.append, None, RestartPlan(["a"], [], []), stop_fn=lambda *a, **k: 0,
                         restore_fn=lambda *a, **k: 0)
        self.assertEqual(rc, 1)

    def test_restart_profiles_does_not_stop_the_profile_when_held_could_not_be_worked_out(self):
        calls = []
        with mock.patch.object(pa, "_running_of", return_value=[]), mock.patch.object(pa, "_memory_red", return_value=False):
            pa.restart_profiles(self.cfg, None, self.lines.append, None, ["alice"], stop_fn=lambda *a, **k: calls.append(k) or 0,
                                restore_fn=lambda *a, **k: 0)
        self.assertEqual(calls, [])

    def test_cmd_restart_leaves_a_stopped_bad_one_alone_too(self):
        restored = []
        cmd_restart(self.cfg, None, self.lines.append, None, RestartPlan([], ["a"], []), stop_fn=lambda *a, **k: 0,
                    restore_fn=lambda *a, **kw: restored.append(kw["names"]) or 0)
        self.assertEqual(restored, [])

    def test_restart_profiles_stops_only_the_good_ones(self):
        calls = []

        def stop_fn(cfg, run, out, **kw):
            calls.append(kw.get("names"))
            kw["stopped"].extend(kw.get("names", ()))
            return 0
        with mock.patch.object(pa, "_running_of", return_value=["a", "b"]), mock.patch.object(pa, "_memory_red", return_value=False):
            pa.restart_profiles(self.cfg, None, self.lines.append, None, ["alice"], stop_fn=stop_fn, restore_fn=lambda *a, **k: 0)
        self.assertEqual(calls, [("b",)])
        self.assertIn("↷ a：env 不合格", "\n".join(self.lines))

    def test_restart_profiles_with_only_a_bad_one_stops_nothing(self):
        calls = []
        with mock.patch.object(pa, "_running_of", return_value=["a"]), mock.patch.object(pa, "_memory_red", return_value=False):
            pa.restart_profiles(self.cfg, None, self.lines.append, None, ["alice"], stop_fn=lambda *a, **k: calls.append(1) or 0,
                                restore_fn=lambda *a, **k: 0)
        self.assertEqual(calls, [])

    def test_restart_profiles_without_a_problem_is_unchanged(self):
        calls = []
        envstore.unset(self.cfg.state_dir, ID)
        with mock.patch.object(pa, "_running_of", return_value=["a", "b"]), mock.patch.object(pa, "_memory_red", return_value=False):
            pa.restart_profiles(self.cfg, None, self.lines.append, None, ["alice"],
                                stop_fn=lambda cfg, run, out, **kw: calls.append(sorted(kw)) or 0, restore_fn=lambda *a, **k: 0)
        self.assertNotIn("names", calls[0])


class MovePreflightTest(MoveFixture):
    def setUp(self):
        super().setUp()
        self.gh = gh_dir(self.tmp)
        self.sid = load_rows(self.cfg.registry_path)[0].id

    def test_move_with_a_bad_env_does_not_ask_the_agent_to_exit(self):
        envstore.set_value(self.cfg.state_dir, self.sid, "GH_CONFIG_DIR", str(self.tmp / "gone"))
        rc = self.move()
        self.assertEqual(rc, 1)
        self.assertEqual(self.keys, [])
        self.assertIn("env GH_CONFIG_DIR 不合格", "\n".join(self.msgs))
        self.assertEqual(self.row().cwd, str(self.old))

    def test_the_line_is_built_once_so_a_change_after_the_exit_cannot_fail_the_launch(self):
        envstore.set_value(self.cfg.state_dir, self.sid, "GH_CONFIG_DIR", self.gh)
        real = steps.launch_cmd
        calls = []

        def once(*a, **k):
            calls.append(1)
            return real(*a, **k)
        with mock.patch.object(steps, "launch_cmd", once):
            self.assertEqual(self.move(), 0, self.msgs)
        self.assertEqual(len(calls), 1)

    def test_move_with_a_good_env_relaunches_with_it(self):
        envstore.set_value(self.cfg.state_dir, self.sid, "GH_CONFIG_DIR", self.gh)
        self.assertEqual(self.move(), 0, self.msgs)
        line = next(k[0] for k in self.keys if len(k) == 2 and "--resume" in k[0])
        self.assertIn(f"GH_CONFIG_DIR={self.gh}", line)

    def test_switch_of_a_stopped_session_moves_no_transcript_for_a_bad_env(self):
        from sampan.session_run import rehome_stopped
        row = load_rows(self.cfg.registry_path)[0]
        envstore.set_value(self.cfg.state_dir, self.sid, "GH_CONFIG_DIR", str(self.tmp / "gone"))
        lines = []
        with mock.patch("sampan.session_run.transcript_carry") as carry:
            rc = rehome_stopped(self.cfg, self.runner(), lines.append, "994-monitor", row, "work")
        self.assertEqual(rc, 2)
        carry.assert_not_called()
        self.assertIn("不換", "\n".join(lines))


class NewEnvTest(RunBase):
    def setUp(self):
        super().setUp()
        self.gh = gh_dir(self.tmp)

    def new(self, r, **kw):
        return cmd_new(self.cfg, r, self.msgs.append, "new-x", "claude:work", str(self.cwd), sleep=lambda _: None, timeout=1,
                       uuid4=lambda: B, **kw)

    def test_the_record_is_written_under_the_row_id_before_the_tmux_session_exists(self):
        order = []
        r = self.runner()
        real = envstore.set_value

        def spy(*a, **k):
            order.append("env")
            return real(*a, **k)
        r.on(["tmux", "-u", "new-session"], lambda a: order.append("tmux") or cp(out="%50\n"))
        with mock.patch.object(envstore, "set_value", spy):
            self.new(r, env={"GH_CONFIG_DIR": self.gh})
        self.assertEqual(order, ["env", "tmux"])
        [row] = load_rows(self.cfg.registry_path)
        self.assertEqual(envstore.load(self.cfg.state_dir, row.id).env, {"GH_CONFIG_DIR": self.gh})
        self.assertIn(f"GH_CONFIG_DIR={self.gh}", self.keys_sent(r)[0][1])
        self.assertIn("-u GH_TOKEN", self.keys_sent(r)[0][1])

    def test_a_record_that_cannot_be_written_stops_with_nothing_created(self):
        r = self.runner()
        with mock.patch.object(envstore, "set_value", side_effect=OSError("disk full")):
            rc = self.new(r, env={"GH_CONFIG_DIR": self.gh})
        self.assertEqual(rc, 2)
        self.assertEqual(r.called(["tmux", "-u", "new-session"]), [])
        self.assertEqual(load_rows(self.cfg.registry_path), [])
        self.assertIn("寫不進去", "\n".join(self.msgs))

    def test_a_value_that_does_not_pass_stops_before_anything(self):
        r = self.runner()
        self.assertEqual(self.new(r, env={"GH_CONFIG_DIR": str(self.tmp / "gone")}), 2)
        self.assertEqual(self.new(r, env={"PATH": self.gh}), 2)
        self.assertEqual(r.called(["tmux", "-u", "new-session"]), [])
        self.assertEqual(envstore.all_ids(self.cfg.state_dir), [])

    def test_codex_is_refused(self):
        r = self.runner()
        rc = cmd_new(self.cfg, r, self.msgs.append, "cx", "codex", str(self.cwd), sleep=lambda _: None, timeout=1, env={"GH_CONFIG_DIR": self.gh})
        self.assertEqual(rc, 2)
        self.assertIn("Codex 還不能用 --env", "\n".join(self.msgs))
        self.assertEqual(r.called(["tmux", "-u", "new-session"]), [])

    def test_tmux_failing_removes_the_record(self):
        r = self.runner()
        r.on(["tmux", "-u", "new-session"], cp(rc=1))
        self.assertEqual(self.new(r, env={"GH_CONFIG_DIR": self.gh}), 1)
        self.assertEqual(envstore.all_ids(self.cfg.state_dir), [])

    def test_dry_run_shows_the_line_and_writes_nothing(self):
        r = self.runner()
        self.assertEqual(self.new(r, env={"GH_CONFIG_DIR": self.gh}, dry_run=True), 0)
        self.assertIn(f"GH_CONFIG_DIR={self.gh}", "\n".join(self.msgs))
        self.assertEqual(envstore.all_ids(self.cfg.state_dir), [])

    def test_without_env_nothing_changes(self):
        r = self.runner()
        self.new(r)
        self.assertEqual(self.keys_sent(r)[0][1], f"env CLAUDE_CONFIG_DIR={self.cfg.profiles['work'].config_dir} claude --session-id {B} --name new-x")
        self.assertFalse(envstore.directory(self.cfg.state_dir).exists())


class ForgetTest(RunBase):
    def setUp(self):
        super().setUp()
        self.gh = gh_dir(self.tmp)
        self.registry([Row("u", "claude", "alice", A, str(self.cwd), "retired", "t", "srv", None, id=ID)])
        envstore.set_value(self.cfg.state_dir, ID, "GH_CONFIG_DIR", self.gh)

    def runner(self):
        r = super().runner()
        r.on(["tmux", "-u", "list-panes"], cp(rc=1, err="no server running"))
        r.on(["tmux", "-u", "has-session"], cp(rc=1))
        return r

    def test_forget_prints_the_line_with_the_env_it_ran_with_and_then_clears_the_record(self):
        with mock.patch("sampan.session_run.Tmux.require_panes", return_value=[]):
            self.assertEqual(cmd_forget(self.cfg, self.runner(), self.msgs.append, "u"), 0)
        self.assertIn(f"GH_CONFIG_DIR={self.gh}", "\n".join(self.msgs))
        self.assertEqual(envstore.all_ids(self.cfg.state_dir), [])

    def test_forget_with_a_bad_record_prints_only_the_id(self):
        Path(self.gh).rmdir()
        with mock.patch("sampan.session_run.Tmux.require_panes", return_value=[]):
            self.assertEqual(cmd_forget(self.cfg, self.runner(), self.msgs.append, "u"), 0)
        self.assertIn(f"對話 id {A}", "\n".join(self.msgs))
        self.assertNotIn("--resume", "\n".join(self.msgs))


class ProfileForgetTest(StoreBase):
    def test_resume_line_has_the_env_and_a_bad_one_gives_only_the_id(self):
        cfg = self.cfg
        row = Row("s1", "claude", "alice", A, "/c", id=ID)
        p = cfg.profiles["alice"]
        self.record()
        self.assertIn(f"GH_CONFIG_DIR={self.gh}", profile_ops._resume_line(cfg, p, row))
        Path(self.gh).rmdir()
        line = profile_ops._resume_line(cfg, p, row)
        self.assertIn(f"對話 id {A}", line)
        self.assertNotIn("--resume", line)


class ScreenResumeTest(StoreBase):
    def test_reattach_in_place_has_no_line_for_an_env_that_does_not_pass(self):
        from sampan.ui.actions import _resume_line
        write_rows(self.cfg.registry_path, [Row("s1", "claude", "alice", A, str(self.tmp), id=ID)], "t", self.cfg.history_dir)
        self.assertNotIn("GH_CONFIG_DIR", _resume_line(self.cfg, "s1"))
        self.record()
        self.assertIn(f"GH_CONFIG_DIR={self.gh}", _resume_line(self.cfg, "s1"))
        Path(self.gh).rmdir()
        self.assertIsNone(_resume_line(self.cfg, "s1"))


class DoctorTest(StoreBase):
    def setUp(self):
        super().setUp()
        write_rows(self.cfg.registry_path, [Row("s1", "claude", "alice", A, "/c", id=ID)], "t", self.cfg.history_dir)

    def run_(self, helper="!/opt/homebrew/bin/gh auth git-credential\n", rc=0):
        r = FakeRunner(strict=True)
        r.on(["git", "config", "--get-urlmatch", "credential.helper", "https://github.com"], cp(out=helper, rc=rc))
        return doctor._env(self.cfg, r), r

    def test_nothing_at_all_without_a_record(self):
        r = FakeRunner(strict=True)
        self.assertEqual(doctor._env(self.cfg, r), [])
        self.assertEqual(r.calls, [])

    def test_a_good_setup_is_quiet(self):
        self.record()
        checks, _ = self.run_("!/opt/homebrew/bin/gh auth git-credential\n")
        self.assertEqual(checks, [])

    def test_the_problems_it_finds(self):
        self.record()
        self.record(ID2, GH_CONFIG_DIR=self.gh)  # a session that is not in the registry
        envstore.directory(self.state).joinpath(f"{ID2}.json").touch()
        (self.cfg.home / ".zshrc").write_text("export GITHUB_TOKEN=abc\nfoo=1\n")
        (self.cfg.profiles["alice"].config_dir / "settings.json").write_text(json.dumps({"env": {"GH_TOKEN": "x", "OTHER": "1"}}))
        Path(self.gh).rmdir()
        checks, _ = self.run_("!osxkeychain\n")
        text = "\n".join(c.title for c in checks)
        self.assertIn("env GH_CONFIG_DIR 不合格", text)
        self.assertIn("~/.zshrc 匯出了 GITHUB_TOKEN", text)
        self.assertIn("settings.json 的 env 設了 GH_TOKEN", text)
        self.assertIn("credential helper 不是 gh", text)
        self.assertIn("2222222", text)

    def test_git_missing_or_unreadable_is_cannot_tell_and_no_helper_is_info(self):
        self.record()
        for rc, out in ((127, ""), (3, ""), (1, "")):
            checks, _ = self.run_(out, rc)
            self.assertEqual([c.level for c in checks], ["info"], rc)
        checks, _ = self.run_("")
        self.assertEqual([c.level for c in checks], ["info"])

    def test_an_unreadable_registry_never_says_orphan_or_delete(self):
        self.record()
        self.cfg.registry_path.write_text("{nope")
        checks, _ = self.run_()
        self.assertEqual([c for c in checks if "孤兒" in c.title or "刪掉" in c.detail], [])

    def test_a_config_dir_override_in_rc_and_settings_is_found(self):
        self.record()
        (self.cfg.home / ".zshrc").write_text("export GH_CONFIG_DIR=/elsewhere\n")
        (self.cfg.profiles["alice"].config_dir / "settings.json").write_text(json.dumps({"env": {"GH_CONFIG_DIR": "/x"}}))
        checks, _ = self.run_()
        text = "\n".join(c.title for c in checks)
        self.assertIn("~/.zshrc 匯出了 GH_CONFIG_DIR", text)
        self.assertIn("settings.json 的 env 設了 GH_CONFIG_DIR", text)

    def test_a_broken_record_and_an_unreadable_folder(self):
        envstore.directory(self.state).mkdir(parents=True)
        self.file().write_text("{nope")
        r = FakeRunner(strict=True)
        checks = doctor._env(self.cfg, r)
        self.assertEqual([c.level for c in checks], ["warn"])
        self.assertIn("s1", checks[0].title)

    def test_the_helper_is_never_set_by_sampan(self):
        self.record()
        _, r = self.run_("!osxkeychain\n")
        self.assertTrue(all(c["args"][:4] == ["git", "config", "--get-urlmatch", "credential.helper"] for c in r.calls))


if __name__ == "__main__":
    unittest.main()
