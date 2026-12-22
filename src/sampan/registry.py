import fcntl
import json
import os
import shutil
from contextlib import contextmanager
from dataclasses import asdict, dataclass, field, fields
from pathlib import Path

from . import ids
from .clock import now_stamp
from .fsutil import PRIVATE_FILE, atomic_write, private_dir, private_file, try_chmod
from .procs import is_uuid

STATES = ("active", "retired")
AGENTS = ("claude", "codex")
VERSION = 3
OPTIONAL_KEYS = ("model", "role", "role_sha", "role_sid")  # a row field that is left out of the file while empty
READABLE = (1, 2, 3)


class RegistryError(Exception):
    pass


@dataclass
class Row:
    tmux: str
    agent: str  # "claude" | "codex"
    profile: str  # codex 列是 Codex profile 名稱（舊資料可能是 ""）
    session_id: str
    cwd: str
    state: str = "active"
    seen_at: str = ""
    server: str = ""  # tmux server when it was last seen (pid-start_time)
    pid: int | None = None  # agent process last seen
    id: str = ""  # stable sampan id (uuid4), kept across saves and renames; "" until write_rows fills it
    alias: str = ""  # free-form name people recognise; "" = unset (the session name stands in)
    model: str = ""  # model this session is started with (Claude `--model`, Codex `-m`); "" = unset: the profile's (or ~/.codex/config.toml's) own default. Not written to the file when empty
    role: str = ""  # 0.42: the role (a definitions name) this session was opened with; "" = none. Not written when empty
    role_sha: str = ""  # the full sha256 of the role text last put in front of it
    role_sid: str = ""  # the conversation id the role was last put into: another id (a /clear) means the role goes in again
    # Keys of the file row this sampan does not know (a newer one wrote them), written back as they were read. An older
    # sampan keeps such a value but neither updates nor obeys it: see "Registry versions" in ARCHITECTURE.md.
    extra: dict = field(default_factory=dict)


@dataclass(frozen=True)
class Foreign:
    """A row of an agent this sampan does not know (a newer one wrote it, 0.47). It is not a Row: load_rows leaves it out, so
    nothing that starts, sends to, stops, renames or removes a session can reach it; write_rows writes `raw` back as it was."""
    tmux: str
    agent: str
    id: str
    state: str
    profile: str
    session_id: str
    raw: dict = field(compare=False, default_factory=dict)

    def refusal(self):
        return (f"{self.tmux} 的 agent 是 {self.agent}，這版 sampan 不支援（多半是較新版寫的）：不能啟動、送訊息、停止或修改；"
                "登記表會照原樣保留。請升級 sampan")


@dataclass(frozen=True)
class Observed:
    tmux: str
    agent: str
    profile: str
    session_id: str
    cwd: str
    pid: int
    sampan_id: str = ""  # the id sampan stamped on the tmux session, "" when not stamped


@dataclass
class MergeResult:
    rows: list
    added: list = field(default_factory=list)
    updated: list = field(default_factory=list)
    renamed: list = field(default_factory=list)
    pending: list = field(default_factory=list)
    warnings: list = field(default_factory=list)


def merge(old, observed, tmux_sessions, now, server, keep_silently=frozenset()):
    """Merge what is running now into the registry.

    Rows are never dropped: a row whose tmux session is gone (stopped, closed by hand, or a reboot) is kept as
    pending for `sampan restore`; only the user retires it. A row whose tmux session is still
    there but has no observed agent is kept as is, with a warning unless its name is in
    keep_silently (sessions the caller already explained, or a Codex with no thread yet).
    """
    res = MergeResult(rows=[])
    by_name = {r.tmux: r for r in old}
    used = set()
    new_rows = {}
    for ob in observed:
        prev = by_name.get(ob.tmux)
        if ob.sampan_id:  # the stamped id decides first: a session carrying another row's id is that row, renamed
            by_id = next((o for o in old if o.id == ob.sampan_id and o.tmux not in used
                          and (o.tmux == ob.tmux or o.tmux not in tmux_sessions)), None)
            if by_id is not None:
                prev = by_id
        if prev is None or prev.tmux in used:
            prev = next((o for o in old if o.session_id == ob.session_id
                         and o.tmux not in tmux_sessions and o.tmux not in used), None)
            if prev is None:
                res.added.append(ob.tmux)
            else:
                res.renamed.append((prev.tmux, ob.tmux))
        elif prev.tmux != ob.tmux:
            res.renamed.append((prev.tmux, ob.tmux))
        elif (prev.agent, prev.profile, prev.session_id, prev.cwd) != (ob.agent, ob.profile, ob.session_id, ob.cwd):
            res.updated.append(ob.tmux)
        if prev is not None:
            used.add(prev.tmux)
        state = prev.state if prev is not None else "active"
        new_rows[ob.tmux] = Row(ob.tmux, ob.agent, ob.profile, ob.session_id, ob.cwd, state, now, server, ob.pid,
                                prev.id if prev is not None else ids.new_id(), prev.alias if prev is not None else "",
                                prev.model if prev is not None else "",
                                prev.role if prev is not None else "", prev.role_sha if prev is not None else "",
                                prev.role_sid if prev is not None else "",
                                dict(prev.extra) if prev is not None else {})
    for r in old:
        if r.tmux in used:
            continue
        if r.tmux in new_rows:  # an older row holding the name a renamed session now has: the live session wins the name
            if new_rows[r.tmux].id != r.id:
                res.warnings.append(f"{r.tmux}：這個名稱已被改名後的 session 用掉，舊的同名登記列（{r.session_id[:8]}）不再保留")
            continue
        if r.tmux in tmux_sessions:
            new_rows[r.tmux] = r
            if r.state == "active" and r.tmux not in keep_silently:
                res.warnings.append(f"{r.tmux}：沒有 {r.agent}，沿用上次的對話 {r.session_id[:8]}")
        elif r.state == "retired":
            new_rows[r.tmux] = r
        else:
            new_rows[r.tmux] = r
            res.pending.append(r.tmux)
    res.pending.sort()
    res.rows = sorted(new_rows.values(), key=lambda r: r.tmux)
    return res


def display_name(row):
    """What people call a session: its alias, else its session name (Row.tmux, StatusRow.name)."""
    return row.alias or getattr(row, "tmux", None) or row.name


def id_problem(session_id):
    """Why a registered conversation id cannot be resumed (None = it is a UUID). Checked before any lookup: an empty or
    malformed id would make claude/codex start a new conversation."""
    if not session_id:
        return "沒有對話 id，無法接回（不改開新對話）"
    if not is_uuid(session_id):
        return f"對話 id {session_id!r} 不是 UUID，無法接回（不改開新對話）"
    return None


@contextmanager
def lock(state_dir):
    state_dir = private_dir(state_dir)
    with os.fdopen(os.open(state_dir / "registry.lock", os.O_WRONLY | os.O_CREAT, PRIVATE_FILE), "w") as fh:
        try_chmod(fh.fileno(), PRIVATE_FILE)
        fcntl.flock(fh, fcntl.LOCK_EX)
        try:
            yield
        finally:
            fcntl.flock(fh, fcntl.LOCK_UN)


NEWER_HELP = ("多半是較新版 sampan 寫的。不會覆蓋它；請重新啟動這個程式（agent 裡用 /mcp → Reconnect，畫面就關掉重開）或升級 sampan；"
              "不要從 history 還原（會丟掉較新的紀錄）。")


def shown_keys(keys):
    """Names read from a file, safe to print: escaped, cut, and only the first few."""
    return "、".join(ascii(k)[:60] for k in keys[:5]) + ("…" if len(keys) > 5 else "")


def _is_foreign(s):
    """Whether a file row is of an agent this sampan does not know. An agent that is no name at all is a broken file, not this."""
    return isinstance(s, dict) and isinstance(s.get("agent"), str) and s["agent"].strip() != "" and s["agent"] not in AGENTS


def _foreign_raw(path):
    """The rows of unknown agents in the file at path, as they are ([] when it cannot be read: load_rows says why)."""
    try:
        return [s for s in json.loads(Path(path).read_text())["sessions"] if _is_foreign(s)]
    except (OSError, ValueError, KeyError, TypeError):
        return []


def load_foreign(path):
    """The rows of unknown agents (Foreign), for showing them and for not taking what is theirs for a leftover. Never raises."""
    def text(s, key):
        return s[key] if isinstance(s.get(key), str) else ""
    return [Foreign(text(s, "tmux"), s["agent"], text(s, "id"), text(s, "state") if s.get("state") in STATES else "active",
                    text(s, "profile"), text(s, "session_id"), s) for s in _foreign_raw(path)]


def foreign_named(path, name):
    """The Foreign row of session `name`, or None."""
    return next((f for f in load_foreign(path) if f.tmux and f.tmux == name), None)


def load_rows(path, *, codex_profile=""):
    """The rows of the agents this sampan runs; rows of other agents are left out (load_foreign)."""
    path = Path(path)
    if not path.exists():
        return []
    try:
        data = json.loads(path.read_text())
        version = data["version"]
        if version not in READABLE:
            help_ = NEWER_HELP if type(version) is int and version > max(READABLE) else "不會覆蓋它；請從 state/history/ 挑一份還原。"
            raise RegistryError(f"{path} 是未知的版本 {version!r}（只認得 1、2、3）。{help_}")
        rows = [_row(s) for s in data["sessions"] if not _is_foreign(s)]
        held = {s["tmux"] for s in data["sessions"] if _is_foreign(s) and isinstance(s.get("tmux"), str)}
    except (OSError, ValueError, KeyError, TypeError) as e:
        raise RegistryError(f"{path} 無法解析（{e}）。不會覆蓋它；請從 state/history/ 挑一份還原。") from e
    for r in rows:
        if r.agent == "codex" and r.profile == "":  # old rows: fill in the Codex profile name
            r.profile = codex_profile
        if r.state not in STATES:
            raise RegistryError(f"{path}：{r.tmux} 的 state 是 {r.state!r}，只能是 {STATES}")
        if r.tmux in held:  # only a hand-edited file: write_rows would refuse every write, so say it at the read
            raise RegistryError(f"{path}：{r.tmux} 有兩列，其中一列的 agent 是這版不支援的；請拿掉其中一列")
        if r.agent not in AGENTS:  # an unknown name was left out above: this one is empty or no text
            raise RegistryError(f"{path}：{r.tmux} 的 agent 是 {r.agent!r}，只能是 {AGENTS}")
        if not isinstance(r.session_id, str):
            raise RegistryError(f"{path}：{r.tmux} 的 session_id 是 {r.session_id!r}，必須是字串")
        if r.pid is not None and (type(r.pid) is not int):
            raise RegistryError(f"{path}：{r.tmux} 的 pid 是 {r.pid!r}，必須是整數或 null")
    return rows


_KNOWN = frozenset(f.name for f in fields(Row)) - {"extra"}  # a file key called "extra" is an unknown key like any other


def _row(s):
    """A Row from one file row (a dict; anything else raises TypeError)."""
    s = {"agent": "claude", "pid": None} | s
    return Row(**{k: v for k, v in s.items() if k in _KNOWN}, extra={k: v for k, v in s.items() if k not in _KNOWN})


def _file_row(r):
    d = asdict(r)
    extra = d.pop("extra")
    # an empty model or role is no key: files stay as older sampan wrote them. The known fields win over extra.
    return {k: v for k, v in extra.items() if k not in _KNOWN} | {k: v for k, v in d.items() if k not in OPTIONAL_KEYS or v}


def _unknown_header(path):
    """The header keys of the file at path that this sampan does not write itself ({} when it cannot be read)."""
    try:
        data = json.loads(Path(path).read_text())
        return {k: v for k, v in data.items() if k not in ("version", "machine", "saved_at", "sessions")}
    except (OSError, ValueError, AttributeError):
        return {}


# Row fields that change on every save without the session itself changing; ignored when deciding on a history snapshot.
VOLATILE_FIELDS = ("seen_at", "pid", "server")


def _stable_sessions(sessions):
    return [{k: v for k, v in s.items() if k not in VOLATILE_FIELDS} for s in sessions]


def _only_volatile_changes(path, new_sessions):
    """True when the registry at path holds the same sessions as new_sessions apart from VOLATILE_FIELDS.
    An unreadable old file is never "same": it should be kept as a snapshot."""
    try:
        old = json.loads(Path(path).read_text())["sessions"]
        return _stable_sessions(old) == _stable_sessions(new_sessions)
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        return False


def load_machine(path):
    """The machine id recorded in the registry header ("" for a version 1/2 file, a missing or unreadable one)."""
    try:
        m = json.loads(Path(path).read_text()).get("machine", "")
        return m if isinstance(m, str) else ""
    except (OSError, ValueError, AttributeError):
        return ""


def write_rows(path, rows, now, history_dir, keep=20, *, machine=""):
    """Replace the registry with rows, plus the rows of unknown agents now in the file, as they are. A row that takes the
    session name of one of those is refused (RegistryError, nothing written): the callers check the name first."""
    path = Path(path)
    try:
        foreign = [s for s in json.loads(path.read_text())["sessions"] if _is_foreign(s)] if path.exists() else []
    except (OSError, ValueError, KeyError, TypeError) as e:  # never write without knowing what must be kept
        raise RegistryError(f"{path} 寫入前讀不回來（{e}），沒有寫入") from e
    held = {s["tmux"] for s in foreign if isinstance(s.get("tmux"), str)}
    if clash := next((r.tmux for r in rows if r.tmux in held), None):
        raise RegistryError(f"{path}：{clash} 是這版不支援的 agent 的 session，不能用同一個名稱登記。沒有寫入")
    for r in rows:
        if not r.id:
            r.id = ids.new_id()
    history_dir = Path(history_dir)
    private_dir(path.parent)
    sessions = [_file_row(r) for r in rows]
    if foreign:
        sessions = sorted(sessions + foreign, key=lambda s: str(s.get("tmux")))
    header = _unknown_header(path)
    if path.exists() and not _only_volatile_changes(path, sessions):
        private_dir(history_dir)
        snap = history_dir / f"registry-{now_stamp()}.json"
        # Created 0600 and copied by hand, not shutil.copy2: copy2 also copies the mode with chmod, which fails where chmod is refused.
        with open(path, "rb") as src, os.fdopen(os.open(snap, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, PRIVATE_FILE), "wb") as dst:
            shutil.copyfileobj(src, dst)
        private_file(snap)
        st = path.stat()
        try:
            os.utime(snap, ns=(st.st_atime_ns, st.st_mtime_ns))  # keep the registry's mtime: snapshots are pruned by mtime
        except OSError:
            pass
        # By mtime, not by name: older snapshots are named in local time (Taipei), newer ones in UTC, so names
        # from before and after an upgrade do not sort in time order.
        snaps = sorted(history_dir.glob("registry-*.json"), key=lambda p: (p.stat().st_mtime_ns, p.name))
        for old in snaps[:-keep]:
            old.unlink()
        for kept in snaps[-keep:]:
            private_file(kept)  # snapshots an older version left readable by others
    body = header | {"version": VERSION, "machine": machine, "saved_at": now, "sessions": sessions}
    atomic_write(path, json.dumps(body, ensure_ascii=False, indent=2) + "\n", mode=PRIVATE_FILE)


def set_state(rows, name, state):
    if state not in STATES:
        raise ValueError(f"state 只能是 {STATES}，不是 {state!r}")
    for r in rows:
        if r.tmux == name:
            r.state = state
            return True
    return False
