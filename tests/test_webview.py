import json
import sqlite3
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
    REFUSED = (["tmux", "send-keys", "-t", "x", "a"], ["tmux", "-L", "s", "kill-session", "-t", "x"], ["tmux", "-u", "new-session"],
               ["tmux", "-u", "list-panes", ";", "kill-server"], ["tmux", "-u", "list-panes", "\\;", "send-keys", "x"], ["tmux", "list-sessions", "-F", "A;", "kill-server"],
               ["tmux", "list-sessions", "-F", "A;", "display-message", "-p", "x", ";", "send-keys", "k"], ["tmux", "list-sessions", ";", "kill-server"],
               ["tmux", "display-message", "-p", "#(touch /tmp/x)"], ["tmux", "list-sessions", "-F", "#(id)"],
               ["security", "find-generic-password", "-gs", "x"], ["security", "find-generic-password", "-s", "x", "-gw"],
               ["security", "find-generic-password", "-w"], ["security", "find-generic-password", "-s", "x", "-j", "y"],
               ["security", "find-generic-password", "-s"],
               ["launchctl", "load", "x"], ["launchctl", "bootout", "x"], ["git", "pull"], ["git", "config", "--global", "a", "b"],
               ["uv", "tool", "install", "x"], ["/usr/bin/sampan", "stop", "x"], ["sampan", "update"],
               ["claude", "auth", "status", "--json"], ["codex", "remote-control", "start"], ["sysctl", "-w", "a=1"],
               ["security", "find-generic-password", "-w", "-s", "x"], ["tmutil", "addexclusion", "x"], ["rm", "-rf", "x"],
               ["open", "http://x"])
    ALLOWED = (["tmux", "-u", "list-panes", "-a"], ["tmux", "-L", "s", "capture-pane", "-p"], ["tmux", "-V"], ["ps", "-A"],
               ["uv", "tool", "dir"], ["git", "config", "--list", "-z"], ["claude", "--version"],
               ["launchctl", "print", "gui/501/x"], ["codex", "app-server", "daemon", "version"], ["sysctl", "-n", "hw.ncpu"],
               ["vm_stat"], ["security", "find-generic-password", "-s", "x"], ["tmutil", "isexcluded", "x"], ["/usr/sbin/lsof", "-p", "1"],
               ["tmux", "-u", "list-panes", ";", "list-sessions"], ["tmux", "list-sessions", "-F", "A\\;B"],
               ["security", "find-generic-password", "-a", "u", "-s", "svc"], ["sampan", "--version"])

    def test_refuses_what_is_not_a_read(self):
        run = webview.read_only_run(FakeRunner())
        for argv in self.REFUSED:
            with self.assertRaises(webview.WriteRefused, msg=argv):
                run(argv)

    def test_allows_reads(self):
        run = webview.read_only_run(FakeRunner())
        for argv in self.ALLOWED:
            run(argv)

    def test_soft_mode_answers_126_and_keeps_the_list(self):
        seen = []
        inner = FakeRunner()
        run = webview.read_only_run(inner, soft=seen)
        self.assertEqual(run(["claude", "auth", "status"]).returncode, 126)
        self.assertEqual(len(seen), 1)
        self.assertFalse(inner.calls)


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

    # a Linux-like reading (swap counters present), so the memory sample is taken on every machine: on Linux it used to keep
    # resources.json fresh from the diagnostics page (limits.doctor_lines → resources.snapshot)
    RAW = {"ram": 8 << 30, "swap_used": 0, "swap_total": 0, "compressed": 0, "level": 1, "load5": 0.1, "cores": 4,
           "swapouts": 3918, "boot": 1797652601.0}

    def test_the_memory_sample_is_not_kept_by_a_page(self):
        from sampan import resources
        r = webview.Reader(self.cfg, self.run, owner="alice", installed_at=lambda: 1.0)
        before = state_files(self.tmp)
        with mock.patch("sampan.resources.read_raw", return_value=dict(self.RAW)):
            r.overview()
            r.diagnostics()
            resources.snapshot(self.run, self.cfg.state_dir, self.cfg.limits, write=False)
        self.assertEqual(state_files(self.tmp), before)
        with mock.patch("sampan.resources.read_raw", return_value=dict(self.RAW)):
            resources.snapshot(self.run, self.cfg.state_dir, self.cfg.limits)
        self.assertTrue((self.cfg.state_dir / "resources.json").exists(), "the normal sample still keeps its file")

    def test_the_write_out_note_is_not_written_by_a_page(self):
        """resources._note appends to actions.log when the write-out rate passes half the threshold: not with write=False."""
        from sampan import resources
        t0 = 1_000_000.0
        boot = self.RAW["boot"]
        resources._write_state(self.cfg.state_dir, {"t": t0, "swapouts": 1000, "boot": boot}, None, boot, t0)
        before = state_files(self.tmp)
        raw = {**self.RAW, "swapouts": 1000 + 10 * self.cfg.limits.swapout_per_min}  # 10x the threshold per minute
        with mock.patch("sampan.resources.read_raw", return_value=raw):
            snap = resources.snapshot(self.run, self.cfg.state_dir, self.cfg.limits, now=t0 + 60, write=False)
        self.assertGreater(snap.rate, self.cfg.limits.swapout_per_min / 2)  # the branch is reached
        self.assertEqual(state_files(self.tmp), before)
        self.assertFalse((self.cfg.state_dir / "actions.log").exists())
        with mock.patch("sampan.resources.read_raw", return_value=raw):  # control: the sampler's own call does write the note
            resources.snapshot(self.run, self.cfg.state_dir, self.cfg.limits, now=t0 + 60)
        self.assertIn("swap 寫出", (self.cfg.state_dir / "actions.log").read_text())

    def test_every_page_writes_nothing(self):
        # What this patch set can and cannot see: `boom` only fails a call that is made and then propagates. A write inside a
        # broad `except Exception` (several readers swallow errors so a page never breaks) would raise AssertionError, be
        # swallowed, and leave this test green. The real check is the last line: no state file changed, byte for byte and
        # mtime. Keep that comparison, and add a write path to the patch list when one is added to a page.
        boom = mock.Mock(side_effect=AssertionError("a page wrote"))
        r = webview.Reader(self.cfg, self.run, owner="alice", installed_at=lambda: 1.0)
        before = state_files(self.tmp)
        with mock.patch("sampan.dispatch.transaction", boom), mock.patch("sampan.lights.mark_seen", boom), \
                mock.patch("sampan.migrate.ensure", boom), mock.patch("sampan.update.write_cache", boom), \
                mock.patch("sampan.resources._write_state", boom), mock.patch("sampan.machine._write", boom), \
                mock.patch("sampan.lights.atomic_write", boom), \
                mock.patch("sampan.update.atomic_write", boom), mock.patch("sampan.folders.atomic_write", boom), \
                mock.patch("sampan.resources.fsutil.atomic_write", boom):
            with mock.patch("sampan.resources.read_raw", return_value=dict(self.RAW)):
                r.overview()
                r.diagnostics()
            r.session("mine")
            r.snapshot("mine")
            r.dispatches()
            r.settings()
            r.diagnostics()
        self.assertEqual(state_files(self.tmp), before)


SERVE = "/u/.local/share/uv/tools/sampan/bin/python3 /u/.local/bin/sampan mcp serve"
OLD, NEW = "Mon Nov 30 10:00:00 2026", "Wed Dec 16 10:00:00 2026"
INSTALLED = datetime(2026, 12, 10, 12, 0, 0).timestamp()


class McpStateTest(unittest.TestCase):
    def setUp(self):
        self.cfg, self.run = build(Path(tempfile.mkdtemp()))

    def world(self, extra, starts, installed=INSTALLED):
        """mine: pane 100 -> claude 200 -> the extra processes (pid, ppid, comm, args); starts: {pid: lstart text}."""
        procs = [ps_line(100, 1, "-zsh", "-zsh"), ps_line(101, 1, "-zsh", "-zsh"), ps_line(200, 100, "claude", "claude"),
                 ps_line(201, 101, "claude", "claude"), *[ps_line(*p) for p in extra]]
        self.run.on(["ps", "-A"], cp(out="\n".join(procs) + "\n"))
        for pid, text in starts.items():
            self.run.on(["ps", "-o", "lstart=", "-p", str(pid)], cp(out=text + "\n"))
        return webview.Reader(self.cfg, self.run, owner="alice", installed_at=lambda: installed)

    def state(self, reader, name="mine"):
        s = {x["name"]: x for x in reader.overview()["sessions"]}[name]
        return s["mcp_state"], s["mcp_started"]

    def test_old_server_is_stale(self):
        r = self.world([(300, 200, "python3", SERVE)], {300: OLD})
        self.assertEqual(self.state(r), ("stale", "2026-11-30T10:00:00"))

    def test_old_and_new_server_in_one_session_the_latest_counts(self):
        r = self.world([(300, 200, "python3", SERVE), (301, 200, "python3", SERVE)], {300: OLD, 301: NEW})
        self.assertEqual(self.state(r), ("current", "2026-12-16T10:00:00"))

    def test_old_screen_or_send_in_the_pane_is_not_a_server(self):
        other = "/u/.local/share/uv/tools/sampan/bin/python3 /u/.local/bin/sampan"
        r = self.world([(300, 200, "python3", other), (301, 200, "python3", other + " send a b"), (302, 200, "python3", SERVE)],
                       {300: OLD, 301: OLD, 302: NEW})
        self.assertEqual(self.state(r)[0], "current")

    def test_none_unknown(self):
        self.assertEqual(self.state(self.world([], {}))[0], "none")
        self.assertEqual(self.state(self.world([(300, 200, "python3", SERVE)], {300: OLD}, installed=None))[0], "unknown")
        # a server whose start time ps cannot give
        r = self.world([(300, 200, "python3", SERVE)], {})
        self.run.on(["ps", "-o", "lstart=", "-p", "300"], cp(out="", rc=2))
        self.assertEqual(self.state(r)[0], "unknown")

    def test_one_start_readable_and_one_not_is_unknown(self):
        r = self.world([(300, 200, "python3", SERVE), (301, 200, "python3", SERVE)], {301: NEW})
        self.run.on(["ps", "-o", "lstart=", "-p", "300"], cp(out="", rc=2))
        self.assertEqual(self.state(r)[0], "unknown")

    def test_not_running_has_no_state(self):
        self.assertEqual(self.state(self.world([], {}), "down"), ("", None))

    def test_heartbeat_table_failing_changes_nothing(self):
        """The page never reads the heartbeats: every sqlite read of the inboxes table raises, and the pages still answer."""
        from sampan import store
        self.cfg.state_dir.mkdir(parents=True, exist_ok=True)
        store.connect(self.cfg.state_dir, create=True).close()
        r = self.world([(300, 200, "python3", SERVE)], {300: NEW})
        real = sqlite3.connect

        def connect(*a, **k):
            conn = real(*a, **k)
            conn.set_authorizer(lambda action, a1, a2, db, src: sqlite3.SQLITE_DENY if a1 == "inboxes" else sqlite3.SQLITE_OK)
            return conn
        with mock.patch("sqlite3.connect", connect):
            with self.assertRaises(sqlite3.DatabaseError):  # the trap works: a read of inboxes would fail
                conn = store.connect(self.cfg.state_dir)
                try:
                    conn.execute("SELECT * FROM inboxes").fetchall()
                finally:
                    conn.close()  # an unclosed sqlite connection prints a ResourceWarning into whatever test runs when it is collected
            self.assertEqual(self.state(r)[0], "current")
            r.settings()
            r.diagnostics()
            r.dispatches()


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
