"""0.46: a `sampan mcp serve` that is idle takes the new code by itself after an upgrade (exec), so the person need not
type /mcp → Reconnect in every session. Off by default (`[mcp] reload`), and only for Claude Code (Codex does not look at a
changed tool list again, so a Codex session is never swapped).

The swap is `os.execv`-style: the same process (pid, start time, parent, stdin and stdout) runs the new program, so the
client sees no disconnect. What makes it safe:
  * it happens only on the main thread, between two requests, when nothing is in flight: no tool call, no watcher round,
    nothing unread on stdin (own line buffer: LineReader), and no live message to or from this session;
  * a child process of the new version has to pass `sampan mcp reload-check` first (every module imports, the config and
    the registry read, nothing to migrate, the same handover format); a target that fails is not tried again until the
    install changes, and an older or equal version is never swapped to;
  * the handover (SAMPAN_MCP_HANDOVER) carries only what `initialize` and tools/list told the old process: the client name and
    the tool marks the client was given. Who the caller is, the config and the heartbeat are found again. The new process
    accepts it only when it names its own pid, and removes it from the environment before it starts any child;
  * an acting tool the client was not told to ask about (a mark the old list did not carry) is refused until the client
    asks for the list again; the new process says the list changed (notifications/tools/list_changed).
Whatever fails before the exec leaves the old process running. A new process that cannot start (a config that broke
meanwhile) does not end: stand_in() keeps the connection and answers every call with the reason. The check's result, the
swap and its end are written to actions.log."""
import hashlib
import json
import os
import select
import sqlite3
import subprocess
import sys
import threading
import time

from . import actionlog, update

ENV = "SAMPAN_MCP_HANDOVER"
HANDOVER = 1  # the handover format this version writes and accepts (reload-check reports it)
POLL_S = 1.0  # how long the main loop waits for a line before it looks whether it may swap
LOOK_EVERY_S = 15  # how often the installed version is looked at
SETTLE_S = 8  # the target version must have stayed the same, and the install untouched, this long
JITTER_S = 20  # the sessions of one machine do not all swap in the same second
CHECK_TIMEOUT_S = 60
FRESH_S = 60  # a passed check older than this is run again before the swap (the config may have broken since)
BACKOFF_S = 600  # a failed target is tried again after this, or when the install changed
CLIENT = "claude-code"
STALE_LIST = "這個連線拿到的工具清單沒有要求先問使用者（換版前的清單）；請在這個 session 輸入 /mcp、選 sampan、Reconnect"


class LineReader:
    """Lines from a file descriptor with a buffer of our own, so that nothing can sit unseen in a Python-level buffer when
    the process is replaced. readline(timeout) returns a line (bytes, with its newline), b"" at the end, None when nothing
    arrived within timeout."""

    poll_s = POLL_S

    def __init__(self, fd, *, select_fn=select.select, read=os.read):
        self.fd, self._select, self._read, self.buf = fd, select_fn, read, b""

    def readline(self, timeout=None):
        while True:
            i = self.buf.find(b"\n")
            if i >= 0:
                line, self.buf = self.buf[:i + 1], self.buf[i + 1:]
                return line
            ready, _, _ = self._select([self.fd], [], [], timeout)
            if not ready:
                return None
            data = self._read(self.fd, 65536)
            if not data:
                line, self.buf = self.buf, b""
                return line
            self.buf += data

    def idle(self):
        """Nothing buffered and nothing waiting in the pipe."""
        return not self.buf and not self._select([self.fd], [], [], 0)[0]


def reader(stdin):
    """The input of mcp serve: a LineReader on the real stdin; anything without a file descriptor (a test's stream) as it
    is, which never swaps."""
    try:
        return LineReader(stdin.fileno())
    except (OSError, ValueError, AttributeError):
        return stdin.buffer if hasattr(stdin, "buffer") else stdin


def enabled(cfg, caller):
    """Whether [mcp] reload covers this caller's profile ([mcp] reload_profiles empty = every profile)."""
    return bool(cfg.mcp_reload) and (not cfg.mcp_reload_profiles or caller.profile in cfg.mcp_reload_profiles)


def take_handover(environ, pid):
    """The handover the process before the exec left, or None. Always removed from the environment (a child of this
    process must not inherit it); accepted only when it is of this format and names this very pid."""
    raw = environ.pop(ENV, None)
    if raw is None:
        return None
    try:
        data = json.loads(raw)
    except ValueError:
        return None
    if not isinstance(data, dict) or data.get("v") != HANDOVER or data.get("pid") != pid:
        return None
    told = data.get("told")
    return {"client": data.get("client") if isinstance(data.get("client"), str) else None,
            "told": told if isinstance(told, dict) else None, "from": str(data.get("from") or "")}


def drop_heartbeat(state_dir, pid):
    """Take back what the program before the exec said of this process: that it takes the inbox and knows the channel rules.
    Same pid and start time, so nobody else can tell that it no longer does. Never raises. When the dispatches cannot be
    opened the usual way (a failed upgrade may be why we are here), one plain DELETE in the database file."""
    from . import dispatch, heartbeat, store
    try:
        with dispatch.transaction(state_dir, wait_s=10) as items:
            heartbeat.forget_pid(items.conn, pid)
        return
    except Exception as e:  # noqa: BLE001
        print(f"sampan mcp: 心跳刪不掉，改直接刪：{e!r}", file=sys.stderr, flush=True)
    path = os.path.join(state_dir, store.DB_FILE)
    if not os.path.exists(path):
        return
    try:
        conn = sqlite3.connect(path, timeout=5.0)
        try:
            with conn:
                heartbeat.forget_pid(conn, pid)
        finally:
            conn.close()
    except sqlite3.Error as e:
        print(f"sampan mcp: 心跳還是刪不掉：{e!r}", file=sys.stderr, flush=True)


def children(run, pid):
    """The pids of pid's children, ended ones included (not the ps that looks): what the program before the exec started and
    the new one knows nothing of. [] when ps fails."""
    from .procs import list_procs
    try:
        return [p.pid for p in list_procs(run).values() if p.ppid == pid and p.comm not in ("ps", "(ps)")]
    except Exception:  # noqa: BLE001  zombies are untidy, not a reason to stop
        return []


def reap(pids, *, waitpid=os.waitpid):
    """Collect the ones of pids that have ended; returns the ones still running. Only by pid, never -1: that would take the
    exit status of a child another thread is waiting for."""
    left = []
    for pid in pids:
        try:
            if waitpid(pid, os.WNOHANG)[0] == 0:
                left.append(pid)
        except OSError:  # not our child any more
            pass
    return left


def stand_in(stdin, stdout, reason):
    """Serve in place of a swapped process that could not start: the client's connection stays, and every request but ping
    is answered with why, until stdin closes. Returns 2."""
    text = f"sampan mcp 換版後起不來：{reason}。處理好之後，在這個 session 輸入 /mcp、選 sampan、Reconnect"
    print(f"sampan mcp: {text}", file=sys.stderr, flush=True)
    rd = reader(stdin)
    while line := rd.readline():
        try:
            msg = json.loads(line)
        except ValueError:
            continue
        if not isinstance(msg, dict) or "id" not in msg or not isinstance(msg.get("method"), str):
            continue
        answer = {"jsonrpc": "2.0", "id": msg["id"]}
        if msg["method"] == "ping":
            answer["result"] = {}
        elif msg["method"] == "tools/call":
            answer["result"] = {"content": [{"type": "text", "text": text}], "isError": True}
        else:
            answer["error"] = {"code": -32603, "message": text}
        try:
            stdout.write(json.dumps(answer) + "\n")
            stdout.flush()
        except (OSError, ValueError):
            break
    return 2


def check(cfg):
    """What `sampan mcp reload-check` prints (run by the old process in a child of the NEW code): the problems found, none
    when this version may take over. Read only."""
    import importlib
    import pkgutil

    import sampan
    problems = []
    for mod in pkgutil.walk_packages(sampan.__path__, "sampan."):
        if mod.name.endswith(".__main__"):
            continue  # running it runs the program
        try:
            importlib.import_module(mod.name)
        except Exception as e:  # noqa: BLE001  whatever an import raises is a reason not to swap
            problems.append(f"{mod.name}: {type(e).__name__}: {e}")
    try:
        from . import mcp_server, migrate, migrate_017, registry
        mcp_server.tools_list(cfg.mcp_confirm)
        registry.load_rows(cfg.registry_path, codex_profile=cfg.codex.profile)
        if migrate_017.reverted(cfg):
            problems.append(migrate_017.REVERTED_NOTE)  # mcp serve refuses to start then
        elif migrate.needed(cfg) or migrate_017.needed(cfg):
            problems.append("資料要先遷移（跑一次 sampan 指令）")
    except Exception as e:  # noqa: BLE001
        problems.append(f"讀登記表或遷移狀態失敗：{type(e).__name__}: {e}")
    return {"handover": HANDOVER, "version": update.current_version(), "problems": problems}


def _launcher():
    """The command words that start this program without `mcp serve` (so `mcp reload-check` can be added), or None when
    this process was not started as `<python> … mcp serve`."""
    argv = list(getattr(sys, "orig_argv", ()) or ())
    return argv[1:-2] if len(argv) >= 3 and argv[-2:] == ["mcp", "serve"] else None


class Reload:
    """The per-server state of the swap. tick() is called by the main loop whenever no line arrived for POLL_S."""

    def __init__(self, cfg, *, clock=time.monotonic, wall=time.time, version_fn=update.current_version,
                 booted=None, installed_at=update.installed_at, run_check=None, exec_fn=os.execve, log=None, launcher=None):
        self.cfg, self.clock, self.wall = cfg, clock, wall
        self.version_fn, self.installed_at = version_fn, installed_at
        self.booted = update.started_with() if booted is None else booted
        self.run_check, self.exec_fn, self.launcher = run_check or self._run_check, exec_fn, launcher
        self.log_fn = log
        self.next_look = 0.0
        self.target = None  # (version, installed_at) of the target being waited for
        self.since = 0.0
        self.state = ""  # "" | "checking" | "ready" | "failed"
        self.failed_at = self.passed_at = None
        self._thread = None
        self._result_lock = threading.Lock()  # target and state change together (main loop, check thread)
        self._said = set()

    # -- logging --------------------------------------------------------------------------------------------------

    def say(self, text, *, once=None):
        if once is not None:
            if once in self._said:
                return
            self._said.add(once)
        if self.log_fn:
            self.log_fn(text)
        try:
            actionlog.append(self.cfg, "mcp-reload", [text])
        except Exception:  # noqa: BLE001  a log that cannot be written never stops the server
            pass

    # -- the look -------------------------------------------------------------------------------------------------

    def tick(self, server):
        now = self.clock()
        if self.state == "swapped" or now < self.next_look:
            return
        self.next_look = now + LOOK_EVERY_S
        if not self._allowed(server):
            self._aim(None)
            return
        target, at = self.version_fn(), self.installed_at()
        # clean releases only: a dev build after 0.46.0 calls itself 0.46.1.devN, which update.newer takes for 0.46.1
        if not (update.clean_release(self.booted) and update.clean_release(target) and update.newer(self.booted, target)):
            self._aim(None)
            return
        if self.target is None or self.target[0] != target:
            self._aim((target, at))
            self.since = now
            self.next_look = now + SETTLE_S  # look again after the settle time
            return
        if at != self.target[1]:  # the install was touched since: start waiting again
            self._aim((target, at))
            self.since = now
            self.next_look = now + SETTLE_S
            return
        if self.state == "failed":
            if now - self.failed_at < BACKOFF_S:
                return
            self.state = ""
        if self._thread is not None and self._thread.is_alive():
            return  # one check at a time (also one of a target given up since)
        jitter = int(hashlib.sha256(server.nonce.encode()).hexdigest()[:4], 16) % JITTER_S
        if now - self.since < SETTLE_S + jitter or (at is not None and self.wall() - at < SETTLE_S):
            self.next_look = now + 2
            return
        if self.state == "":
            self._start_check()
            return
        if self.state == "ready":
            self.next_look = now + 2  # while it is busy, look again soon
            self._swap(server, target)

    def _aim(self, target):
        with self._result_lock:
            self.target, self.state = target, ""

    def _allowed(self, server):
        caller = server.caller
        if not enabled(self.cfg, caller):
            return False
        return (caller.agent == "claude" and bool(caller.id) and server.parent_agent and server.client_name == CLIENT
                and server.told is not None and self._launch() is not None)

    def _launch(self):
        return self.launcher if self.launcher is not None else _launcher()

    # -- the check of the new code (in a child, off the main thread) -------------------------------------------------

    def _start_check(self):
        self.state = "checking"
        self._thread = threading.Thread(target=self._check, args=(self.target,), daemon=True, name="sampan-mcp-reload-check")
        self._thread.start()

    def _check(self, looked_at):
        """looked_at: the self.target this check is for. tick makes a new one whenever the version or the install changes, so
        a result that comes late counts for nothing."""
        version = looked_at[0]
        try:
            reason = self.run_check(version)
        except Exception as e:  # noqa: BLE001
            reason = f"自檢沒跑成：{type(e).__name__}: {e}"
        with self._result_lock:
            if self.target is not looked_at:
                return
            if reason:
                self.failed_at, self.state = self.clock(), "failed"
            else:
                self.passed_at, self.state = self.clock(), "ready"
        if reason:
            self.say(f"不換到 {version}：{reason}（這個行程照舊；每 {BACKOFF_S // 60} 分鐘或安裝有變動時再試，同樣的原因不再記）",
                     once=(looked_at, reason))

    def _run_check(self, target):
        """None when the new code passes, else why not."""
        launcher = self._launch()
        cmd = [sys.executable, *launcher, "mcp", "reload-check"]
        try:
            r = subprocess.run(cmd, capture_output=True, text=True, timeout=CHECK_TIMEOUT_S, stdin=subprocess.DEVNULL)
        except (OSError, subprocess.SubprocessError) as e:
            return f"自檢跑不起來（{type(e).__name__}）"
        try:
            got = json.loads((r.stdout or "").strip().splitlines()[-1])
        except (ValueError, IndexError):
            return f"自檢沒有正常回報（exit {r.returncode}）"
        if r.returncode != 0 or not isinstance(got, dict):
            return f"自檢失敗（exit {r.returncode}）"
        if got.get("handover") != HANDOVER:
            return f"新版的交接格式是 {got.get('handover')!r}，這版只會 {HANDOVER}"
        if got.get("version") != target:
            return f"自檢跑的版本是 {got.get('version')!r}，不是 {target}（安裝還在變）"
        if got.get("problems"):
            return "；".join(str(p) for p in got["problems"][:3])
        return None

    # -- the swap ---------------------------------------------------------------------------------------------------

    def _swap(self, server, target):
        if not server.round_lock.acquire(blocking=False):
            return  # a watcher round is running
        try:
            if server.mail_busy():
                return
            if self.clock() - self.passed_at > FRESH_S:  # it was busy for long: check again, then swap
                self.state, self.next_look = "", 0.0
                return
            if not server.quiet():  # last: what arrives after this stays in the pipe for the new process
                return
            handover = {"v": HANDOVER, "pid": os.getpid(), "client": server.client_name, "told": server.told, "from": self.booted}
            env = dict(os.environ)
            env[ENV] = json.dumps(handover)
            self.say(f"換版 {self.booted} → {target}（pid {os.getpid()}，exec）")
            server.flush()
            self.exec_fn(sys.executable, [sys.executable, *sys.orig_argv[1:]], env)
            self.state = "swapped"  # only a test's exec_fn returns
        except OSError as e:
            self.failed_at, self.state = self.clock(), "failed"
            self.say(f"exec 失敗（{type(e).__name__}: {e}）；這個行程照舊", once=(target, str(e)))
        finally:
            server.round_lock.release()
