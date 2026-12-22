"""0.46: an idle `mcp serve` swaps to the new code by itself (mcp_reload.py)."""
import dataclasses
import json
import os
import queue
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from datetime import datetime, timezone
from pathlib import Path
from unittest import mock

from sampan import dispatch, heartbeat, mcp_reload, mcp_server
from sampan.send import Caller
from tests.fakes import FakeRunner, cp, ps_line
from tests.helpers import make_env
from tests.test_mcp_server import init, req

CALLER = Caller("a", "alice", "claude", "%1", id="id-a")


class FakeServer:
    """What Reload asks of the server."""

    def __init__(self, cfg, **kw):
        self.caller, self.parent_agent, self.client_name, self.told = CALLER, True, "claude-code", {"send": True}
        self.start_of, self.nonce, self.mine = None, "abcd", set()
        self.round_lock = threading.Lock()
        self.is_quiet, self.busy, self.flushed = True, False, 0
        self.__dict__.update(kw)

    def quiet(self):
        return self.is_quiet

    def mail_busy(self):
        return self.busy

    def flush(self):
        self.flushed += 1


class Clock:
    def __init__(self):
        self.t = 1000.0

    def __call__(self):
        return self.t


class Base(unittest.TestCase):
    def setUp(self):
        self.cfg = dataclasses.replace(make_env(Path(tempfile.mkdtemp())), mcp_reload=True)
        self.clock, self.execs, self.checks = Clock(), [], []
        self.target, self.at = "0.46.1", 100.0

    def reload(self, check=None, **kw):
        def run_check(target):
            self.checks.append(target)
            return check

        class Sync(mcp_reload.Reload):  # the check runs at once, not in a thread
            def _start_check(self):
                self.state = "checking"
                self._check(self.target)

        args = dict(clock=self.clock, wall=lambda: self.clock.t, version_fn=lambda: self.target, booted="0.46.0",
                    installed_at=lambda: self.at, exec_fn=lambda *a: self.execs.append(a), run_check=run_check, launcher=["-m", "sampan"],
                    log=lambda text: None)
        args.update(kw)
        return Sync(self.cfg, **args)

    def run_ticks(self, rl, server, seconds=60, step=1):
        for _ in range(int(seconds / step)):
            self.clock.t += step
            rl.tick(server)


class SwapTest(Base):
    def test_a_newer_version_is_taken_after_it_settled_and_the_check_passed(self):
        rl, server = self.reload(), FakeServer(self.cfg)
        self.run_ticks(rl, server)
        self.assertEqual(self.checks, ["0.46.1"])
        self.assertEqual(len(self.execs), 1)
        path, argv, env = self.execs[0]
        self.assertEqual(path, sys.executable)
        handover = mcp_reload.take_handover({mcp_reload.ENV: env[mcp_reload.ENV]}, os.getpid())
        self.assertEqual(handover, {"client": "claude-code", "told": {"send": True}, "from": "0.46.0"})
        self.assertEqual(server.flushed, 1)

    def test_it_does_nothing_before_the_version_has_stayed_the_same(self):
        rl, server = self.reload(), FakeServer(self.cfg)
        self.run_ticks(rl, server, 3)
        self.assertEqual((self.checks, self.execs), ([], []))

    def test_a_target_that_keeps_changing_is_not_taken(self):
        rl, server = self.reload(), FakeServer(self.cfg)
        for i in range(60):
            self.target = f"0.46.{i}"
            self.run_ticks(rl, server, 1)
        self.assertEqual((self.checks, self.execs), ([], []))

    def test_an_older_equal_or_unreadable_version_is_never_taken(self):
        for target in ("0.45.0", "0.46.0", "unknown", "", None, "0.46.0.dev3+gabc", "0.46.1.dev3+gabc"):
            self.target = target
            rl, server = self.reload(), FakeServer(self.cfg)
            self.run_ticks(rl, server)
        self.assertEqual((self.checks, self.execs), ([], []))

    def test_a_dev_build_is_never_the_one_that_swaps(self):
        for booted in ("", "unknown", "0.46.0.dev3+gabc"):
            self.run_ticks(self.reload(booted=booted), FakeServer(self.cfg))
        self.assertEqual(self.execs, [])

    def test_a_result_for_a_target_given_up_meanwhile_does_not_count(self):
        for late in (None, "壞了"):  # a late pass must not vouch for the next version, a late failure not hold it back
            self.target, self.execs, self.checks = "0.46.1", [], []
            rl, server = self.reload(), FakeServer(self.cfg)
            old = None
            real = rl.run_check

            def run_check(target):
                nonlocal old
                if target == "0.46.1":  # 0.46.2 is installed while the check of 0.46.1 runs
                    old = rl.target
                    self.target = "0.46.2"
                    rl._aim(("0.46.2", self.at))
                    return late
                return real(target)
            rl.run_check = run_check
            self.run_ticks(rl, server, 90)
            self.assertEqual(old[0], "0.46.1")
            self.assertEqual((self.checks, len(self.execs)), (["0.46.2"], 1))

    def test_a_check_that_passed_long_ago_is_run_again_before_the_swap(self):
        rl, server = self.reload(), FakeServer(self.cfg, busy=True)
        self.run_ticks(rl, server, 300)
        self.assertEqual((len(self.checks), self.execs), (1, []))
        server.busy = False
        self.run_ticks(rl, server, 20)
        self.assertEqual((len(self.checks), len(self.execs)), (2, 1))

    def test_the_same_failure_is_logged_once(self):
        said = []
        rl = self.reload(check="x", log=said.append)
        self.run_ticks(rl, FakeServer(self.cfg), 2000)
        self.assertGreater(len(self.checks), 2)
        self.assertEqual(len(said), 1)

    def test_off_by_default_and_only_for_the_listed_profiles(self):
        for cfg in (dataclasses.replace(self.cfg, mcp_reload=False),
                    dataclasses.replace(self.cfg, mcp_reload_profiles=("work",))):
            rl, server = self.reload(), FakeServer(cfg)
            rl.cfg = cfg
            self.run_ticks(rl, server)
        self.assertEqual(self.execs, [])
        cfg = dataclasses.replace(self.cfg, mcp_reload_profiles=("alice", "work"))
        rl = self.reload()
        rl.cfg = cfg
        self.run_ticks(rl, FakeServer(cfg))
        self.assertEqual(len(self.execs), 1)

    def test_only_a_registered_claude_code_session_started_by_claude(self):
        for kw in ({"client_name": "codex-mcp-client"}, {"client_name": None}, {"parent_agent": False},
                   {"told": None}, {"caller": Caller(None, "", "", None)},
                   {"caller": Caller("a", "alice", "codex", "%1", id="id-a")},
                   {"caller": Caller("a", "alice", "claude", "%1")}):
            rl, server = self.reload(), FakeServer(self.cfg, **kw)
            self.run_ticks(rl, server)
        self.assertEqual(self.execs, [])

    def test_a_process_that_was_not_started_as_mcp_serve_never_swaps(self):
        rl = self.reload(launcher=None)
        with mock.patch.object(sys, "orig_argv", ["python", "-c", "x"]):
            self.run_ticks(rl, FakeServer(self.cfg))
        self.assertEqual(self.execs, [])

    def test_it_waits_while_busy_and_goes_when_idle(self):
        rl, server = self.reload(), FakeServer(self.cfg, is_quiet=False)
        self.run_ticks(rl, server, 40)
        self.assertEqual(self.execs, [])
        server.is_quiet, server.busy = True, True
        self.run_ticks(rl, server, 20)
        self.assertEqual(self.execs, [])
        server.busy = False
        self.run_ticks(rl, server, 20)
        self.assertEqual(len(self.execs), 1)

    def test_a_running_watcher_round_holds_it_back(self):
        rl, server = self.reload(), FakeServer(self.cfg)
        with server.round_lock:
            self.run_ticks(rl, server, 40)
        self.assertEqual(self.execs, [])
        self.run_ticks(rl, server, 20)
        self.assertEqual(len(self.execs), 1)

    def test_a_failed_check_leaves_things_as_they_are_and_is_not_repeated(self):
        rl, server = self.reload(check="匯入失敗"), FakeServer(self.cfg)
        self.run_ticks(rl, server, 300)
        self.assertEqual((len(self.checks), self.execs), (1, []))
        self.run_ticks(rl, server, 400)  # after the back-off it tries once more
        self.assertEqual(len(self.checks), 2)

    def test_a_changed_install_starts_the_wait_again(self):
        rl, server = self.reload(check="x"), FakeServer(self.cfg)
        self.run_ticks(rl, server, 60)
        self.assertEqual(len(self.checks), 1)
        self.at += 5
        self.run_ticks(rl, server, 60)
        self.assertEqual(len(self.checks), 2)

    def test_a_failed_exec_keeps_the_process_and_says_so(self):
        said = []

        def boom(*a):
            raise OSError("no such file")
        rl, server = self.reload(exec_fn=boom, log=said.append), FakeServer(self.cfg)
        self.run_ticks(rl, server)
        self.assertTrue(any("exec 失敗" in s for s in said), said)
        self.assertTrue(server.round_lock.acquire(blocking=False))  # the lock was given back
        self.assertEqual(rl.state, "failed")

    def test_the_steps_are_in_actions_log(self):
        rl, server = self.reload(), FakeServer(self.cfg)
        self.run_ticks(rl, server)
        text = (self.cfg.state_dir / "actions.log").read_text()
        self.assertIn("換版 0.46.0 → 0.46.1", text)


class CheckChildTest(unittest.TestCase):
    def reload(self, out, rc=0, target="0.46.1"):
        rl = mcp_reload.Reload(make_env(Path(tempfile.mkdtemp())), launcher=["/x/sampan"], booted="0.46.0")
        cp = subprocess.CompletedProcess([], rc, stdout=out, stderr="")
        with mock.patch("subprocess.run", return_value=cp) as run:
            got = rl._run_check(target)
        return got, run

    def test_a_good_report_passes(self):
        got, run = self.reload(json.dumps({"handover": 1, "version": "0.46.1", "problems": []}))
        self.assertIsNone(got)
        self.assertEqual(run.call_args.args[0][-2:], ["mcp", "reload-check"])

    def test_every_other_report_is_a_reason_not_to_swap(self):
        good = {"handover": 1, "version": "0.46.1", "problems": []}
        for out, rc in ((json.dumps({**good, "handover": 2}), 0), (json.dumps({**good, "version": "0.46.0"}), 0),
                        (json.dumps({**good, "problems": ["x"]}), 0), ("not json", 0), ("", 0), (json.dumps(good), 1)):
            got, _ = self.reload(out, rc)
            self.assertTrue(got, (out, rc))

    def test_a_check_that_cannot_run_or_times_out(self):
        rl = mcp_reload.Reload(make_env(Path(tempfile.mkdtemp())), launcher=["/x/sampan"], booted="0.46.0")
        for exc in (OSError("x"), subprocess.TimeoutExpired("x", 1)):
            with mock.patch("subprocess.run", side_effect=exc):
                self.assertTrue(rl._run_check("0.46.1"))

    def test_check_reads_the_registry_and_names_a_due_migration(self):
        cfg = make_env(Path(tempfile.mkdtemp()))
        got = mcp_reload.check(cfg)
        self.assertEqual((got["handover"], got["problems"]), (mcp_reload.HANDOVER, []))
        with mock.patch("sampan.migrate.needed", return_value=True):
            self.assertTrue(mcp_reload.check(cfg)["problems"])
        with mock.patch("sampan.migrate_017.reverted", return_value=True):  # mcp serve would refuse to start
            self.assertTrue(mcp_reload.check(cfg)["problems"])

    def test_check_does_not_write_anything(self):
        cfg = make_env(Path(tempfile.mkdtemp()))
        mcp_reload.check(cfg)
        self.assertFalse(cfg.state_dir.exists() and any(cfg.state_dir.iterdir()))


class HandoverTest(unittest.TestCase):
    def env(self, **over):
        data = {"v": 1, "pid": os.getpid(), "client": "claude-code", "told": {"send": True}, "from": "0.46.0"}
        data.update(over)
        return {mcp_reload.ENV: json.dumps(data)}

    def test_it_is_taken_once_and_removed(self):
        env = self.env()
        got = mcp_reload.take_handover(env, os.getpid())
        self.assertEqual((got["client"], got["told"]), ("claude-code", {"send": True}))
        self.assertNotIn(mcp_reload.ENV, env)
        self.assertIsNone(mcp_reload.take_handover(env, os.getpid()))

    def test_another_pid_another_format_or_garbage_is_refused_and_still_removed(self):
        for env in (self.env(pid=os.getpid() + 1), self.env(v=2), {mcp_reload.ENV: "{"},
                    {mcp_reload.ENV: "[]"}):
            self.assertIsNone(mcp_reload.take_handover(env, os.getpid()))
            self.assertNotIn(mcp_reload.ENV, env)

    def test_a_malformed_part_is_dropped_not_trusted(self):
        got = mcp_reload.take_handover(self.env(told="x", client=5), os.getpid())
        self.assertEqual((got["told"], got["client"]), (None, None))


class LineReaderTest(unittest.TestCase):
    def setUp(self):
        self.r, self.w = os.pipe()
        self.addCleanup(os.close, self.r)
        self.rd = mcp_reload.LineReader(self.r)

    def test_lines_timeout_end(self):
        os.write(self.w, b"a\nb\npart")
        self.assertEqual((self.rd.readline(0.1), self.rd.readline(0.1)), (b"a\n", b"b\n"))
        self.assertFalse(self.rd.idle())  # a half line is buffered: not idle
        self.assertIsNone(self.rd.readline(0.05))
        os.write(self.w, b"ial\n")
        self.assertEqual(self.rd.readline(0.1), b"partial\n")
        self.assertTrue(self.rd.idle())
        os.write(self.w, b"x")
        self.assertFalse(self.rd.idle())  # unread bytes in the pipe: not idle
        os.close(self.w)
        self.assertEqual((self.rd.readline(0.1), self.rd.readline(0.1)), (b"x", b""))

    def test_reader_of_a_stream_without_a_descriptor_is_the_stream_itself(self):
        import io
        text = io.TextIOWrapper(io.BytesIO(b""))
        self.assertIs(mcp_reload.reader(text), text.buffer)


class StandInTest(unittest.TestCase):
    """A swapped process that cannot start keeps the connection and answers with the reason."""

    def main(self, **patches):
        import io

        from sampan import cli
        env = {mcp_reload.ENV: json.dumps({"v": 1, "pid": os.getpid(), "client": "claude-code", "told": {}, "from": "0.46.0"})}
        text = req(1, "ping") + req(2, "tools/list") + req(3, "tools/call", {"name": "send", "arguments": {}}) + "junk\n" \
            + '{"jsonrpc": "2.0", "method": "notifications/x"}\n'
        out = io.StringIO()
        with mock.patch.dict(os.environ, env), mock.patch("sys.stdin", io.TextIOWrapper(io.BytesIO(text.encode()))), \
                mock.patch("sys.stdout", out), mock.patch("sys.stderr", io.StringIO()), mock.patch.multiple("sampan.cli", **patches):
            rc = cli.main(["mcp", "serve"])
            self.assertNotIn(mcp_reload.ENV, os.environ)
        return rc, [json.loads(x) for x in out.getvalue().splitlines()]

    def check(self, rc, answers, why):
        self.assertEqual(rc, 2)
        self.assertEqual([a["id"] for a in answers], [1, 2, 3])
        self.assertEqual(answers[0]["result"], {})
        self.assertIn(why, answers[1]["error"]["message"])
        self.assertTrue(answers[2]["result"]["isError"])
        self.assertIn("Reconnect", answers[2]["result"]["content"][0]["text"])

    def test_a_broken_config_a_failed_migration_and_a_crash(self):
        from sampan.config import ConfigError
        self.check(*self.main(load_config=mock.Mock(side_effect=ConfigError("壞設定"))), "壞設定")
        self.check(*self.main(load_config=mock.Mock(), _dispatch=mock.Mock(return_value=2)), "資料升級")
        self.check(*self.main(load_config=mock.Mock(), _dispatch=mock.Mock(side_effect=RuntimeError("bug"))), "bug")


    def test_an_error_after_the_server_began_to_serve_is_a_crash_not_a_failed_start(self):
        def serving(_cfg, args):
            args.handover["serving"] = True
            raise RuntimeError("later")
        with self.assertRaisesRegex(RuntimeError, "later"):
            self.main(load_config=mock.Mock(), _dispatch=serving)

    def test_serve_marks_the_handover_when_it_begins_to_read(self):
        hand = {"client": "claude-code", "told": {}, "from": "0.46.0"}
        seen = []

        class In:
            def readline(self):
                seen.append(hand.get("serving"))
                return ""
        cfg = make_env(Path(tempfile.mkdtemp()))
        s = mcp_server.Server(cfg, mock.MagicMock(), In(), mock.MagicMock(), caller=CALLER, parent_agent=True, handover=hand)
        s.serve(None)
        self.assertEqual(seen, [True])

    def test_the_old_heartbeat_goes_so_nobody_counts_on_this_inbox(self):
        cfg = make_env(Path(tempfile.mkdtemp()))
        now = datetime.now(timezone.utc)
        start_of = lambda pid: "2026-12-22T10:00:00"  # noqa: E731  same pid, same start time after the exec

        def beats():
            with dispatch.transaction(cfg.state_dir) as items:
                return [heartbeat.valid(items.conn, session_id=sid, now=now, start_of=start_of, alive=lambda *_: None, **kw) is not None
                        for sid, kw in (("id-a", {}), ("id-a", {"channel": True}), ("id-a", {"local": True}), ("id-z", {}))]

        def write():
            with dispatch.transaction(cfg.state_dir) as items:
                for sid, pid in (("id-a", os.getpid()), ("id-z", 77)):
                    heartbeat.beat(items.conn, session_id=sid, agent="claude", conversation="c", nonce=sid, pid=pid,
                                   started="2026-12-22T10:00:00", version=heartbeat.version_string("0.46.0", "0.46.0"), now=now)
        write()
        self.assertEqual(beats(), [True] * 4)
        with mock.patch("sampan.cli.paths.state_dir", return_value=cfg.state_dir):
            rc, _ = self.main(load_config=mock.Mock(side_effect=RuntimeError("x")))
        self.assertEqual(rc, 2)
        self.assertEqual(beats(), [False, False, False, True])  # mail, channel and local channel alike; others untouched
        write()  # the usual way in fails (what stopped the start may stop it too): deleted all the same
        with mock.patch("sampan.dispatch.transaction", side_effect=dispatch.DispatchError("x")), mock.patch("sys.stderr"):
            mcp_reload.drop_heartbeat(cfg.state_dir, os.getpid())
        self.assertEqual(beats(), [False, False, False, True])
        with mock.patch("sys.stderr"):
            mcp_reload.drop_heartbeat(tempfile.mkdtemp() + "/none", 1)  # nothing there: no error

    def test_children_of_the_program_before_are_collected(self):
        proc = subprocess.Popen([sys.executable, "-c", "import sys; sys.stdin.read()"], stdin=subprocess.PIPE)
        self.addCleanup(proc.stdin.close)
        me = os.getpid()
        run = FakeRunner(strict=True).on(["ps", "-A"], cp(out="\n".join([ps_line(me, 1, "python3", "x"), ps_line(proc.pid, me, "python3", "helper"),
                                                                       ps_line(9, me, "ps", "ps -A"), ps_line(10, 1, "zsh", "zsh")]) + "\n"))
        pids = mcp_reload.children(run, me)
        self.assertEqual(pids, [proc.pid])
        self.assertEqual(mcp_reload.reap(pids), [proc.pid])  # still running: left alone, looked at again
        proc.stdin.close()
        end = time.time() + 10
        while pids and time.time() < end:
            pids = mcp_reload.reap(pids)
            time.sleep(0.02)
        self.assertEqual(pids, [])
        proc.returncode = 0  # collected above
        self.assertEqual(mcp_reload.reap([proc.pid]), [])  # not ours any more
        self.assertEqual(mcp_reload.children(FakeRunner().on(["ps", "-A"], cp(1)), me), [])


class ServerSideTest(unittest.TestCase):
    """The server's half: the marks, the refusal of a tool the old list did not mark, the notice after a swap."""

    def server(self, **kw):
        cfg = make_env(Path(tempfile.mkdtemp()))
        out = []

        class Out:
            def write(self, s):
                out.append(s)

            def flush(self):
                pass
        return mcp_server.Server(cfg, mock.MagicMock(), None, Out(), caller=CALLER, parent_agent=True, **kw), out

    def test_tools_list_records_the_marks_the_client_got(self):
        s, _ = self.server()
        s._handle_line(req(1, "tools/list"))
        self.assertTrue(s.told["send"])
        self.assertFalse(s.told["list_sessions"])
        self.assertFalse(s.told_old)

    def test_after_a_swap_a_tool_the_old_list_did_not_mark_is_refused_until_the_client_lists_again(self):
        hand = {"client": "claude-code", "told": {"send": False, "new_session": True}, "from": "0.46.0"}
        s, _ = self.server(handover=hand)
        self.assertEqual((s.client_name, s.told_old), ("claude-code", True))
        self.assertEqual(s._client_asks("send"), mcp_reload.STALE_LIST)
        self.assertIsNone(s._client_asks("new_session"))
        s._handle_line(req(1, "tools/list"))
        self.assertIsNone(s._client_asks("send"))

    def test_the_new_process_tells_the_client_the_list_may_have_changed(self):
        hand = {"client": "claude-code", "told": {}, "from": "0.46.0"}
        s, out = self.server(handover=hand)
        s._log_swapped()
        self.assertEqual(json.loads(out[0]), {"jsonrpc": "2.0", "method": "notifications/tools/list_changed"})

    def test_quiet_means_no_running_tool_and_an_empty_reader(self):
        class Rd:
            def __init__(self):
                self.ok = True

            def idle(self):
                return self.ok
        s, _ = self.server()
        s.stdin = Rd()
        self.assertTrue(s.quiet())
        s.stdin.ok = False
        self.assertFalse(s.quiet())
        s.stdin.ok = True
        gate = threading.Event()
        t = threading.Thread(target=gate.wait)
        t.start()
        s._threads = [t]
        self.assertFalse(s.quiet())
        gate.set()
        t.join()
        self.assertTrue(s.quiet())

    def test_mail_busy_sees_live_mail_to_or_from_this_session_only(self):
        s, _ = self.server()
        self.assertFalse(s.mail_busy())
        with mock.patch("sampan.mcp_server.dispatch.load", return_value=[]), mock.patch("sampan.mcp_server.send.pending", return_value=[]):
            self.assertFalse(s.mail_busy())
        mine = mock.MagicMock(id="d1", to_id="id-a", from_id="x", to_name="a", from_kind="session", from_name="q")
        other = mock.MagicMock(id="d2", to_id="id-z", from_id="id-y", to_name="z", from_kind="session", from_name="y")
        with mock.patch("sampan.mcp_server.dispatch.load", return_value=[other]), \
                mock.patch("sampan.mcp_server.send.pending", return_value=["d2"]), \
                mock.patch("sampan.mcp_server.send.needs_settling", return_value=False):
            self.assertFalse(s.mail_busy())
        with mock.patch("sampan.mcp_server.dispatch.load", return_value=[other, mine]), \
                mock.patch("sampan.mcp_server.send.pending", return_value=["d1", "d2"]), \
                mock.patch("sampan.mcp_server.send.needs_settling", return_value=False):
            self.assertTrue(s.mail_busy())
        for state, me_from, busy in (("done", False, False), ("failed", False, False), ("done", True, True), ("queued", False, True)):
            # a finished one whose sender (stopped, say) is still owed the notice is the sender's business, not the receiver's
            d = mock.MagicMock(id="d3", state=state, from_kind="session", from_name="a" if me_from else "q",
                               from_id="id-a" if me_from else "id-q", to_id="id-q" if me_from else "id-a", to_name="q" if me_from else "a")
            with self.subTest(state=state, me_from=me_from), mock.patch("sampan.mcp_server.dispatch.load", return_value=[d]), \
                    mock.patch("sampan.mcp_server.send.pending", return_value=["d3"]), \
                    mock.patch("sampan.mcp_server.send.needs_settling", return_value=False):
                self.assertIs(s.mail_busy(), busy)
        with mock.patch("sampan.mcp_server.dispatch.load", side_effect=dispatch.DispatchError("x")):
            self.assertTrue(s.mail_busy())  # unreadable: busy
        s.mine = {"dX"}
        with mock.patch("sampan.mcp_server.dispatch.load", return_value=[mock.MagicMock(id="dX", to_id="", from_id="", to_name="", from_kind="session", from_name="")]), \
                mock.patch("sampan.mcp_server.send.pending", return_value=[]), mock.patch("sampan.mcp_server.send.needs_settling", return_value=False):
            self.assertTrue(s.mail_busy())  # a dispatch this server made


class RealExecTest(unittest.TestCase):
    """A real process, real pipes and a real os.execve: the pipes survive, nothing sent around the swap is lost, and the new
    incarnation takes the handover (it tells the client the list changed) and answers."""

    def start(self, tmp=None):
        env = {**os.environ, "RELOAD_BOOTED": "0.46.0", "RELOAD_TMP": str(tmp or tempfile.mkdtemp())}
        env.pop(mcp_reload.ENV, None)
        proc = subprocess.Popen([sys.executable, "-m", "tests.reload_child"], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                stderr=subprocess.PIPE, env=env, cwd=str(Path(__file__).resolve().parent.parent))
        self.addCleanup(lambda: (proc.kill(), proc.wait(), proc.stdin.close(), proc.stdout.close(), proc.stderr.close()))
        lines = queue.Queue()
        threading.Thread(target=lambda: [lines.put(json.loads(x)) for x in proc.stdout], daemon=True).start()
        return proc, lines

    def get(self, lines, timeout=20):
        return lines.get(timeout=timeout)

    def test_the_swap_keeps_the_pipes_and_loses_no_request(self):
        proc, lines = self.start()
        proc.stdin.write((init(0) + req(1, "tools/list")).encode())
        proc.stdin.flush()
        self.assertEqual(self.get(lines)["id"], 0)
        self.assertEqual(self.get(lines)["id"], 1)
        got, sent = [], 0
        deadline = time.time() + 20
        changed = False
        while time.time() < deadline and not changed:  # pings keep coming while the swap is due
            sent += 1
            proc.stdin.write(req(100 + sent, "ping").encode())
            proc.stdin.flush()
            time.sleep(0.06 + 0.02 * (sent % 3))  # gaps around the child's poll time: some pings land in the swap
            while not lines.empty():
                m = lines.get()
                if m.get("method") == "notifications/tools/list_changed":
                    changed = True
                else:
                    got.append(m["id"])
        self.assertTrue(changed, "no swap within 20 s")
        proc.stdin.write(req(999, "tools/list").encode())
        proc.stdin.flush()
        while True:
            m = self.get(lines)
            got.append(m["id"])
            if m["id"] == 999:
                break
        self.assertEqual(sorted(i for i in got if i != 999), [100 + n for n in range(1, sent + 1)])  # every ping answered once
        self.assertEqual(len(got), len(set(got)))
        self.assertIsNone(proc.poll())  # the same process (same pid) is still the one we started
        proc.stdin.close()
        self.assertEqual(proc.wait(timeout=20), 0)

    def test_the_new_incarnation_does_not_swap_again(self):
        proc, lines = self.start()
        proc.stdin.write((init(0) + req(1, "tools/list")).encode())
        proc.stdin.flush()
        self.get(lines), self.get(lines)
        self.assertEqual(self.get(lines)["method"], "notifications/tools/list_changed")
        time.sleep(1.5)
        self.assertTrue(lines.empty())  # no second notice: it did not swap again
        proc.stdin.close()
        self.assertEqual(proc.wait(timeout=20), 0)
        self.assertEqual(proc.stderr.read().decode().count("exec）"), 1)


if __name__ == "__main__":
    unittest.main()
