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
  * the handover (SAMPAN_MCP_HANDOVER) carries the nonce, the client name and the tool marks the client was given; the new
    process accepts it only when it names its own pid and removes it from the environment at once;
  * an acting tool the client was not told to ask about (a mark the old list did not carry) is refused until the client
    asks for the list again; the new process says the list changed (notifications/tools/list_changed).
Whatever fails before the exec leaves the old process running, and every step is written to actions.log."""
import hashlib
import json
import os
import select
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
    if not isinstance(data, dict) or data.get("v") != HANDOVER or data.get("pid") != pid or not isinstance(data.get("nonce"), str):
        return None
    told = data.get("told")
    return {"nonce": data["nonce"], "client": data.get("client") if isinstance(data.get("client"), str) else None,
            "told": told if isinstance(told, dict) else None, "mine": [m for m in data.get("mine") or () if isinstance(m, str)],
            "from": str(data.get("from") or "")}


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
        from . import migrate, migrate_017, registry
        registry.load_rows(cfg.registry_path, codex_profile=cfg.codex.profile)
        if migrate.needed(cfg) or (not migrate_017.reverted(cfg) and migrate_017.needed(cfg)):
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
        self.failed_at = None
        self._thread = None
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
            self.target, self.state = None, ""
            return
        target, at = self.version_fn(), self.installed_at()
        if not self.booted or not target or target == "unknown" or not update.newer(self.booted, target):
            self.target, self.state = None, ""
            return
        if self.target is None or self.target[0] != target:
            self.target, self.since, self.state = (target, at), now, ""
            self.next_look = now + SETTLE_S  # look again after the settle time
            return
        if at != self.target[1]:  # the install was touched since: start waiting again
            self.target, self.since, self.state = (target, at), now, ""
            self.next_look = now + SETTLE_S
            return
        if self.state == "failed":
            if now - self.failed_at < BACKOFF_S:
                return
            self.state = ""
        jitter = int(hashlib.sha256(server.nonce.encode()).hexdigest()[:4], 16) % JITTER_S
        if now - self.since < SETTLE_S + jitter or (at is not None and self.wall() - at < SETTLE_S):
            self.next_look = now + 2
            return
        if self.state == "":
            self._start_check(target)
            return
        if self.state == "ready":
            self.next_look = now + 2  # while it is busy, look again soon
            self._swap(server, target)

    def _allowed(self, server):
        caller = server.caller
        if not enabled(self.cfg, caller):
            return False
        return (caller.agent == "claude" and bool(caller.id) and server.parent_agent and server.client_name == CLIENT
                and server.told is not None and self._launch() is not None)

    def _launch(self):
        return self.launcher if self.launcher is not None else _launcher()

    # -- the check of the new code (in a child, off the main thread) -------------------------------------------------

    def _start_check(self, target):
        self.state = "checking"

        def work():
            try:
                reason = self.run_check(target)
            except Exception as e:  # noqa: BLE001
                reason = f"自檢沒跑成：{type(e).__name__}: {e}"
            if reason:
                self.failed_at, self.state = self.clock(), "failed"
                self.say(f"不換到 {target}：{reason}（{BACKOFF_S // 60} 分鐘後或安裝有變動時再試；這個行程照舊）")
            else:
                self.state = "ready"
        self._thread = threading.Thread(target=work, daemon=True, name="sampan-mcp-reload-check")
        self._thread.start()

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
            if not server.quiet() or server.mail_busy():
                return
            handover = {"v": HANDOVER, "pid": os.getpid(), "nonce": server.nonce, "client": server.client_name,
                        "told": server.told, "mine": sorted(server.mine), "from": self.booted}
            env = dict(os.environ)
            env[ENV] = json.dumps(handover)
            self.say(f"換版 {self.booted} → {target}（pid {os.getpid()}，exec）")
            server.flush()
            self.exec_fn(sys.executable, [sys.executable, *sys.orig_argv[1:]], env)
            self.state = "swapped"  # only a test's exec_fn returns
        except OSError as e:
            self.failed_at, self.state = self.clock(), "failed"
            self.say(f"exec 失敗（{type(e).__name__}: {e}）；這個行程照舊")
        finally:
            server.round_lock.release()
