"""state/env/<registry id>.json (0.43): the environment a person gave one session, put in front of its launch line.

    {"version": 1, "env": {"GH_CONFIG_DIR": "/abs/dir"}, "session_id": "<conversation id when it was set>", "at": "<UTC>"}

One file per session, so a broken file stops only that session's launch. Written only by `sampan env set|unset` and
`sampan new --env` (a person at a terminal); an older sampan does not read the folder (the registry is not changed).
The only name allowed is GH_CONFIG_DIR: the gh login this session starts with (a least-privilege default, not
isolation: any process of the same user can still read the default gh login). Whatever is in a file is checked again at
every launch (`launch_env`), not only when it was set, because the file can be edited by hand.

Fail closed: a record that cannot be read or does not pass is an `EnvProblem`; the launch paths ask `problem()` before
they stop or create anything, and `launch_env()` (reached through `steps.launch_cmd`) refuses again as the last guard.
A session without a record has no environment of its own and starts as before."""
import fcntl
import json
import os
import re
import stat
import unicodedata
from contextlib import contextmanager
from dataclasses import dataclass, field
from pathlib import Path

from .clock import now_iso
from .fsutil import PRIVATE_FILE, atomic_write, private_dir, try_chmod

VERSION = 1
DIR = "env"
LOCK_FILE = "env.lock"
ALLOWED = ("GH_CONFIG_DIR",)
# Tokens in the shell that gh reads before the config folder: unset together with GH_CONFIG_DIR. (A `settings.json` `env`
# block is applied by Claude after it starts: `env -u` cannot reach it, `doctor` looks for it.)
TOKEN_VARS = ("GH_TOKEN", "GITHUB_TOKEN", "GH_ENTERPRISE_TOKEN", "GITHUB_ENTERPRISE_TOKEN")
UNSET_WITH = {"GH_CONFIG_DIR": TOKEN_VARS}
VALUE_MAX = 1024
ID_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9_-]{0,63}")  # sampan ids are uuid4; the rule only has to keep a file name safe
KEY_VALUE = re.compile(r"([A-Z][A-Z0-9_]*)=(.*)", re.S)


class EnvError(Exception):
    """The record (or the folder) cannot be read, or is not what this version writes."""


class EnvProblem(ValueError):
    """A launch must not go on: the session's environment is unreadable or does not pass the check."""


@dataclass
class Record:
    env: dict = field(default_factory=dict)
    session_id: str = ""
    at: str = ""


def directory(state_dir):
    return Path(state_dir) / DIR


def path(state_dir, sid):
    if not isinstance(sid, str) or not ID_RE.fullmatch(sid):
        raise EnvError(f"登記表 id {sid!r} 不能當檔名")
    return directory(state_dir) / f"{sid}.json"


def has_control(text):
    return any(unicodedata.category(c) in ("Cc", "Cf", "Zl", "Zp") for c in text)


def parse_pair(text, home=None):
    """KEY=VALUE from the command line → (key, value) or a str saying why not. A leading ~/ means the home folder."""
    m = KEY_VALUE.fullmatch(text or "")
    if not m:
        return "要寫成 KEY=VALUE（KEY 是大寫英數與 _）"
    key, value = m.groups()
    if home is not None and value.startswith("~/"):
        value = str(Path(home) / value[2:])
    return key, value


def value_problem(key, value):
    """Why value cannot be the folder for key, or None. Looks at the disk (it must exist now)."""
    if key not in ALLOWED:
        return f"不支援 {key}（只能設 {'、'.join(ALLOWED)}）"
    if not isinstance(value, str) or not value:
        return "值是空的"
    if has_control(value):
        return "值含控制字元或換行"
    if len(value) > VALUE_MAX:
        return f"值超過 {VALUE_MAX} 字"
    if not os.path.isabs(value) or os.path.normpath(value) != value:
        return "要是乾淨的絕對路徑（不含 .、..、重複的 /）"
    try:
        st = os.lstat(value)
    except FileNotFoundError:
        return f"資料夾不存在：{value}"
    except OSError as e:
        return f"讀不到 {value}：{e}"
    if stat.S_ISLNK(st.st_mode):
        return f"{value} 是符號連結"
    if not stat.S_ISDIR(st.st_mode):
        return f"{value} 不是資料夾"
    if st.st_uid != os.getuid():
        return f"{value} 不是你自己的資料夾"
    if st.st_mode & 0o022:
        return f"{value} 別人可寫（chmod 700 {value}）"
    return None


def load(state_dir, sid):
    """The session's Record, None when it has none; EnvError when the file or the folder cannot be read."""
    if not isinstance(sid, str) or not ID_RE.fullmatch(sid):
        return None  # no such record can exist: set_value refuses to write one under it
    d = directory(state_dir)
    if d.is_symlink():
        raise EnvError(f"{d} 是符號連結")
    p = path(state_dir, sid)
    try:
        fd = os.open(p, os.O_RDONLY | os.O_NOFOLLOW)
    except FileNotFoundError:
        return None
    except OSError as e:
        raise EnvError(f"讀不到 {p}：{e}") from e
    try:
        with os.fdopen(fd, "r", encoding="utf-8") as fh:
            raw = fh.read(65536)
    except (OSError, UnicodeDecodeError) as e:
        raise EnvError(f"讀不到 {p}：{e}") from e
    try:
        data = json.loads(raw)
    except ValueError as e:
        raise EnvError(f"{p} 不是正確的 JSON：{e}") from e
    if not isinstance(data, dict) or data.get("version") != VERSION:
        raise EnvError(f"{p} 的版本是 {data.get('version') if isinstance(data, dict) else '?'}，這個 sampan 只認得 {VERSION}（不會覆蓋它）")
    env = data.get("env")
    if not isinstance(env, dict) or not all(isinstance(k, str) and isinstance(v, str) for k, v in env.items()):
        raise EnvError(f"{p} 的 env 格式不對")
    return Record(dict(env), str(data.get("session_id") or ""), str(data.get("at") or ""))


@contextmanager
def _lock(state_dir):
    d = private_dir(state_dir)
    with os.fdopen(os.open(d / LOCK_FILE, os.O_WRONLY | os.O_CREAT, PRIVATE_FILE), "w") as fh:
        try_chmod(fh.fileno(), PRIVATE_FILE)
        fcntl.flock(fh, fcntl.LOCK_EX)
        try:
            yield
        finally:
            fcntl.flock(fh, fcntl.LOCK_UN)


def _write(state_dir, sid, env, session_id):
    d = directory(state_dir)
    if d.is_symlink():
        raise EnvError(f"{d} 是符號連結")
    private_dir(d)
    body = {"version": VERSION, "env": env, "session_id": session_id, "at": now_iso()}
    atomic_write(path(state_dir, sid), json.dumps(body, ensure_ascii=False, indent=1) + "\n", mode=PRIVATE_FILE)


def set_value(state_dir, sid, key, value, session_id=""):
    """Record key=value for the session (a record that cannot be read is not replaced: EnvError, nothing written)."""
    with _lock(state_dir):
        rec = load(state_dir, sid) or Record()
        rec.env[key] = value
        _write(state_dir, sid, rec.env, session_id or rec.session_id)


def unset(state_dir, sid, key=None):
    """Remove one key (None: the whole record). Returns whether something was there. An unreadable record can still be
    removed whole (that is how a person repairs it), but one key of it cannot be taken out."""
    with _lock(state_dir):
        if directory(state_dir).is_symlink():
            raise EnvError(f"{directory(state_dir)} 是符號連結")
        if key is None:
            p = path(state_dir, sid)
            try:
                p.unlink()
            except FileNotFoundError:
                return False
            return True
        rec = load(state_dir, sid)
        if rec is None or key not in rec.env:
            return False
        del rec.env[key]
        if rec.env:
            _write(state_dir, sid, rec.env, rec.session_id)
        else:
            path(state_dir, sid).unlink(missing_ok=True)
        return True


def forget(state_dir, sid):
    """The session was forgotten (or never came up): its record goes. Best effort, never raises."""
    try:
        unset(state_dir, sid)
    except (OSError, EnvError):
        pass


def all_ids(state_dir):
    """The ids that have a record file (names only); EnvError when the folder cannot be listed."""
    d = directory(state_dir)
    try:
        return sorted(p.stem for p in d.glob("*.json") if ID_RE.fullmatch(p.stem))
    except OSError as e:
        raise EnvError(f"讀不到 {d}：{e}") from e


def unset_for(env):
    """The variables to unset together with these (a gh token in the shell would win over GH_CONFIG_DIR)."""
    out = []
    for key in env:
        out += [v for v in UNSET_WITH.get(key, ()) if v not in out]
    return tuple(out)


def launch_env(cfg, row):
    """(env to set, variables to unset) for this row's launch line, checked now. Nothing recorded: ({}, ()).
    Raises EnvProblem when the record cannot be read or any value fails: the launch must not go on without it."""
    sid = getattr(row, "id", "")
    if not sid:
        return {}, ()
    name = getattr(row, "tmux", "") or sid[:8]
    try:
        rec = load(cfg.state_dir, sid)
    except EnvError as e:
        raise EnvProblem(f"{name}：env 紀錄讀不了（{e}）；修好或 sampan env unset {name} 之後再試") from e
    if rec is None or not rec.env:
        return {}, ()
    for key, value in rec.env.items():
        why = value_problem(key, value)
        if why:
            raise EnvProblem(f"{name}：env {key} 不合格（{why}）；sampan env show {name}，改用 sampan env set 或 env unset")
    return dict(rec.env), unset_for(rec.env)


def problem(cfg, row):
    """Why this row must not be launched now (a str), or None. Read only."""
    try:
        launch_env(cfg, row)
    except EnvProblem as e:
        return str(e)
    return None


def problems_of_profile(cfg, profile, agent="claude"):
    """problems() for every registered session of the profile (a restart of the profile stops them by profile)."""
    from .registry import RegistryError, load_rows
    try:
        names = [r.tmux for r in load_rows(cfg.registry_path, codex_profile=cfg.codex.profile)
                 if r.agent == agent and r.profile == profile and r.state == "active"]
    except RegistryError:
        return {}
    return problems(cfg, names)


def problems(cfg, names):
    """{session name: problem} for the registered sessions called names that must not be launched. A registry that cannot
    be read gives {} (the launch path itself says so)."""
    from .registry import RegistryError, load_rows
    try:
        rows = {r.tmux: r for r in load_rows(cfg.registry_path, codex_profile=cfg.codex.profile)}
    except RegistryError:
        return {}
    found = {}
    for n in names:
        row = rows.get(n)
        if row is not None and (why := problem(cfg, row)):
            found[n] = why
    return found
