import json
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path
from unittest import mock

from sampan import webview
from sampan.registry import Row, write_rows
from tests.fakes import FakeRunner, cp, pane_line, ps_line
from tests.helpers import make_env
from tests.test_claude_state import write_session

A = "aaaaaaaa-0000-4000-8000-000000000001"
B = "bbbbbbbb-0000-4000-8000-000000000002"
C = "cccccccc-0000-4000-8000-000000000003"

OWNERS = """
[limits.owners]
alice = ["alice"]
bob = ["work"]
"""


def build(tmp, owners=True):
    from tests.helpers import TOML
    cfg = make_env(tmp, TOML + (OWNERS if owners else ""))
    write_rows(cfg.registry_path, [
        Row("mine", "claude", "alice", A, "/c"), Row("theirs", "claude", "work", B, "/c"),
        Row("down", "claude", "alice", C, "/c"),
    ], "t", cfg.history_dir)
    panes = [pane_line("mine", "%1", 100, "claude", "/c"), pane_line("theirs", "%2", 101, "claude", "/c")]
    write_session(cfg, "alice", 200, sid=A, tmux="mine:@1.%1", status="idle")
    write_session(cfg, "work", 201, sid=B, tmux="theirs:@2.%2", status="busy")
    procs = [ps_line(100 + i, 1, "-zsh", "-zsh") for i in range(2)] + \
            [ps_line(200 + i, 100 + i, "claude", "claude") for i in range(2)]
    r = FakeRunner()
    r.on(["tmux", "-u", "list-panes"], cp(out="\n".join(panes) + "\n"))
    r.on(["ps", "-A"], cp(out="\n".join(procs) + "\n"))
    r.on(["tmux", "-u", "capture-pane"], cp(out="line one\n<script>alert(1)</script>\n\n"))
    return cfg, r


class ReadOnlyRunTest(unittest.TestCase):
    def test_refuses_writes(self):
        run = webview.read_only_run(FakeRunner())
        for argv in (["tmux", "send-keys", "-t", "x", "a"], ["tmux", "-L", "s", "kill-session", "-t", "x"],
                     ["tmux", "-u", "new-session"], ["launchctl", "load", "x"], ["git", "pull"], ["uv", "tool", "install", "x"],
                     ["/usr/bin/sampan", "stop", "x"]):
            with self.assertRaises(webview.WriteRefused, msg=argv):
                run(argv)

    def test_allows_reads(self):
        run = webview.read_only_run(FakeRunner())
        for argv in (["tmux", "-u", "list-panes", "-a"], ["tmux", "-L", "s", "capture-pane", "-p"], ["tmux", "-V"],
                     ["ps", "-A"], ["uv", "tool", "dir"], ["git", "config", "--list", "-z"], ["claude", "--version"]):
            run(argv)


class ReaderTest(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.cfg, self.run = build(self.tmp)

    def reader(self, owner="alice"):
        return webview.Reader(self.cfg, self.run, owner=owner, installed_at=lambda: None)

    def test_overview_marks_mine(self):
        ov = self.reader().overview()
        by = {s["name"]: s for s in ov["sessions"]}
        self.assertTrue(by["mine"]["mine"])
        self.assertFalse(by["theirs"]["mine"])
        self.assertEqual(by["theirs"]["owner"], "bob")
        self.assertEqual(by["mine"]["light"], "閒置")
        self.assertEqual(by["theirs"]["light"], "執行中")
        self.assertEqual(by["mine"]["mcp_state"], "unknown")  # installed time unknown: not "none"
        self.assertEqual(by["down"]["state"], "stopped")
        json.dumps(ov)  # plain data

    def test_snapshot_only_for_own_running(self):
        r = self.reader()
        text, why = r.snapshot("mine")
        self.assertIn("<script>", text)
        self.assertEqual(r.snapshot("theirs"), (None, "not-yours"))
        self.assertEqual(r.snapshot("down"), (None, "not-running"))
        self.assertEqual(r.snapshot("nope"), (None, "no-session"))
        self.assertFalse([c for c in self.run.calls if "capture-pane" in c["args"] and "%2" in c["args"]])

    def test_dispatches_empty(self):
        self.assertEqual(self.reader().dispatches(), {"dispatches": []})

    def test_diagnostics_offline(self):
        out = self.reader().diagnostics()
        self.assertTrue(out["checks"])
        self.assertTrue(all(c["level"] in ("ok", "info", "warn", "fail") for c in out["checks"]))


def state_files(root):
    out = {}
    for p in sorted(Path(root).rglob("*")):
        if p.is_file() and p.suffix not in (".db-wal", ".db-shm") and not p.name.endswith(("-wal", "-shm")):
            st = p.stat()
            out[str(p)] = (p.read_bytes(), st.st_mtime_ns)
    return out


class NoWriteTest(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.cfg, self.run = build(self.tmp)
        self.cfg.state_dir.mkdir(parents=True, exist_ok=True)

    def test_every_page_writes_nothing(self):
        boom = mock.Mock(side_effect=AssertionError("a page wrote"))
        r = webview.Reader(self.cfg, self.run, owner="alice", installed_at=lambda: 1.0)
        before = state_files(self.tmp)
        with mock.patch("sampan.dispatch.transaction", boom), mock.patch("sampan.lights.mark_seen", boom), \
                mock.patch("sampan.migrate.ensure", boom), mock.patch("sampan.update.write_cache", boom), \
                mock.patch("sampan.fsutil.atomic_write", boom), mock.patch("sampan.resources._write_state", boom), \
                mock.patch("sampan.machine._write", boom):
            r.overview()
            r.session("mine")
            r.snapshot("mine")
            r.dispatches()
            r.settings()
            r.diagnostics()
        self.assertEqual(state_files(self.tmp), before)


class McpStateTest(unittest.TestCase):
    def setUp(self):
        self.cfg, self.run = build(Path(tempfile.mkdtemp()))

    def state(self, stale, have):
        r = webview.Reader(self.cfg, self.run, owner="alice", installed_at=lambda: 1.0)
        with mock.patch("sampan.update.stale_sampan_processes", return_value=stale), \
                mock.patch("sampan.doctor.mcp_serve_states", return_value=have):
            return {s["name"]: s["mcp_state"] for s in r.overview()["sessions"]}

    def test_states(self):
        have = {"mine": "ok", "theirs": "ok"}
        self.assertEqual(self.state([{"pid": 1, "command": "mcp serve", "where": "mine"}], have),
                         {"mine": "stale", "theirs": "current", "down": ""})
        # an old screen or send in the pane does not make the session stale
        old = [{"pid": 1, "command": "send", "where": "mine"}, {"pid": 2, "command": "（畫面）", "where": "mine"}]
        self.assertEqual(self.state(old, have)["mine"], "current")
        self.assertEqual(self.state([], {"mine": "none", "theirs": "ok"})["mine"], "none")
        self.assertEqual(self.state([], {"mine": "unknown", "theirs": "ok"})["mine"], "unknown")
        self.assertEqual(self.state(None, have)["mine"], "unknown")  # install time unknown is not "none"

    def test_heartbeats_are_never_read(self):
        boom = mock.Mock(side_effect=AssertionError("the page read heartbeats"))
        r = webview.Reader(self.cfg, self.run, owner="alice", installed_at=lambda: 1.0)
        with mock.patch("sampan.heartbeat.valid", boom), mock.patch("sampan.heartbeat.beat", boom):
            r.overview()
            r.settings()
            r.diagnostics()


class DoctorSplitTest(unittest.TestCase):
    def test_render_and_json_read_the_same_checks(self):
        from sampan import doctor
        checks = [doctor.Check("ok", "fine", "x"), doctor.Check("warn", "careful", "do this"), doctor.Check("info", "note")]
        self.assertEqual(doctor.render_lines(checks), ["✅ fine", "⚠️  careful", "     → do this", "ℹ️  note"])
        self.assertEqual(doctor.as_json(checks)[1], {"level": "warn", "title": "careful", "detail": "do this"})

    def test_cmd_doctor_prints_what_render_lines_gives(self):
        from sampan import doctor
        checks = [doctor.Check("fail", "bad", "fix it")]
        out = []
        with mock.patch("sampan.doctor.run_checks", return_value=checks):
            rc = doctor.cmd_doctor(None, None, out.append)
        self.assertEqual((rc, out), (1, doctor.render_lines(checks)))

    def test_offline_asks_nothing_and_writes_no_cache(self):
        from sampan import doctor
        cfg, run = build(Path(tempfile.mkdtemp()))
        boom = mock.Mock(side_effect=AssertionError("network or cache write"))
        env = {"SAMPAN_REPO": "https://example.invalid/x/y.git"}
        with mock.patch("sampan.update.probe", boom), mock.patch("sampan.update.write_cache", boom), \
                mock.patch("sampan.update.check", boom):
            checks = doctor.run_checks(cfg, run, now=datetime.now(timezone.utc),
                                       uid=1, offline=True, env=env)
        self.assertFalse([c for c in checks if "連不到更新來源" in c.title])


if __name__ == "__main__":
    unittest.main()
