"""state/services.json (0.44): the service directory, a person's list of which session offers what. Agents only read it
(MCP list_services). Not service.py, which is the launchd / systemd unit of `sampan connect`.

    {"version": 1, "services": {"<name>": {"provides": "…", "session": "<registry id>", "session_id": "<conversation when it was added>",
                                           "credential": "<name and scope, never a value>", "wake": "restore" | "", "added_at": "<UTC>"}}}

Nothing here starts, stops or approves anything: a service is reached with the ordinary `send` (`restore` when it is
stopped), under `[mcp] confirm` as always, so no approval field is stored. An entry points at a registry id, so a rename
keeps it; `session_id` only lets a person see that the conversation is another one now (a /clear, or a different session
opened under the same name inherits the id). Fields this version does not know are ignored and written back as they were;
a file of another version, or one that cannot be read, is never written over."""
import fcntl
import hashlib
import json
import os
import re
import stat
import tomllib
from contextlib import contextmanager
from pathlib import Path

from . import registry, tree
from .actionlog import scrub
from .fsutil import PRIVATE_FILE, atomic_write, private_dir, try_chmod
from .registry import shown_keys
from .roles import invisible_char

VERSION = 1
FILE = "services.json"
LOCK_FILE = "services.lock"
NAME_RE = re.compile(r"[a-z0-9][a-z0-9-]{0,63}")
TEXT_MAX = 300  # characters of provides / credential: one line for a person and an agent to read
DRAFT_MAX = 16 * 1024
FILE_MAX = 1024 * 1024
DRAFT_KEYS = ("name", "provides", "session", "credential", "wake")
WAKE = ("", "restore")
TEXT_FIELDS = ("provides", "session", "session_id", "credential", "wake", "added_at")


class CatalogError(Exception):
    """The text is the reason, ready to show."""


def path(state_dir):
    return Path(state_dir) / FILE


def name_problem(name):
    if not isinstance(name, str) or not NAME_RE.fullmatch(name):
        return f"服務名稱要符合 a-z、0-9、- ，開頭是英數字，最長 64 字：{name!r}"
    return None


def value_problem(value):
    """Why this cannot be a one-line field (something that reaches a terminal and an agent), or None."""
    if not isinstance(value, str):
        return "要是字串"
    if len(value) > TEXT_MAX:
        return f"超過 {TEXT_MAX} 字"
    if ch := invisible_char(value, allowed=()):
        return f"含控制字元、換行或看不見的字元 U+{ord(ch):04X}"
    return None


def read_draft(source):
    """(fields, sha256, text) of a draft file a person is about to register; CatalogError when it cannot be used."""
    try:
        fd = os.open(source, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    except OSError as e:
        raise CatalogError(f"讀不到 {source}：{e.strerror or type(e).__name__}（符號連結不收）") from None
    try:
        if not stat.S_ISREG(os.fstat(fd).st_mode):
            raise CatalogError(f"{source} 不是一般檔案")
        with os.fdopen(fd, "rb", closefd=False) as fh:
            data = fh.read(DRAFT_MAX + 1)
    finally:
        os.close(fd)
    if len(data) > DRAFT_MAX:
        raise CatalogError(f"草稿檔超過 {DRAFT_MAX} bytes")
    try:
        text = data.decode("utf-8")
    except UnicodeDecodeError:
        raise CatalogError("草稿檔不是合法的 UTF-8") from None
    if ch := invisible_char(text) or ("\r" if "\r" in text.replace("\r\n", "\n") else None):
        raise CatalogError(f"草稿檔含看不見的字元 U+{ord(ch):04X}，不收")
    try:
        raw = tomllib.loads(text)
    except tomllib.TOMLDecodeError as e:
        raise CatalogError(f"草稿檔不是正確的 TOML：{e}") from None
    if extra := sorted(set(raw) - set(DRAFT_KEYS)):
        raise CatalogError(f"草稿檔有不認得的欄位：{shown_keys(extra)}（只能有 {'、'.join(DRAFT_KEYS)}；核准一律照 [mcp] confirm，不能在這裡設）")
    fields = {k: raw.get(k, "") for k in DRAFT_KEYS}
    for key, value in fields.items():
        if why := value_problem(value):
            raise CatalogError(f"{key}：{why}")
    for key in ("name", "provides", "session"):
        if not fields[key].strip():
            raise CatalogError(f"草稿檔缺少 {key}")
    if why := name_problem(fields["name"]):
        raise CatalogError(why)
    for key in ("provides", "credential"):
        if scrub(fields[key]) != fields[key]:
            raise CatalogError(f"{key} 看起來含有憑證的值；這裡只寫名稱與範圍")
    if fields["wake"] not in WAKE:
        raise CatalogError('wake 只能是 "restore" 或不寫')
    return fields, hashlib.sha256(data).hexdigest(), text


def _document(state_dir):
    """The whole file as a dict ({"version": 1, "services": {}} when there is none); CatalogError when it cannot be used."""
    p = path(state_dir)
    try:
        fd = os.open(p, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    except FileNotFoundError:
        return {"version": VERSION, "services": {}}
    except OSError as e:
        raise CatalogError(f"讀不到 {p}：{e}") from e
    try:
        with os.fdopen(fd, "r", encoding="utf-8") as fh:
            if not stat.S_ISREG(os.fstat(fh.fileno()).st_mode):
                raise CatalogError(f"{p} 不是一般檔案")
            data = json.loads(fh.read(FILE_MAX))
    except (OSError, ValueError, RecursionError) as e:
        raise CatalogError(f"{p} 讀不了（{e}）") from e
    version = data.get("version") if isinstance(data, dict) else None
    if type(version) is not int or version != VERSION:
        raise CatalogError(f"{p} 的版本是 {version!r}，這個 sampan 只認得 {VERSION}（不會覆蓋它）")
    services = data.get("services")
    if not isinstance(services, dict):
        raise CatalogError(f"{p} 的 services 格式不對")
    for name, entry in services.items():
        if name_problem(name) or not isinstance(entry, dict):
            raise CatalogError(f"{p} 的服務 {name!r} 格式不對")
        for key in TEXT_FIELDS:
            if why := value_problem(entry.get(key, "")):
                raise CatalogError(f"{p} 的服務 {name} 的 {key}：{why}")
        for key in ("provides", "credential"):
            if scrub(entry.get(key, "")) != entry.get(key, ""):
                raise CatalogError(f"{p} 的服務 {name} 的 {key} 看起來含有憑證的值；這裡只寫名稱與範圍")
        if not entry.get("session"):
            raise CatalogError(f"{p} 的服務 {name} 沒有 session")
    return data


def load(state_dir):
    return _document(state_dir)["services"]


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


def _write(state_dir, data):
    atomic_write(path(state_dir), json.dumps(data, ensure_ascii=False, indent=1) + "\n", mode=PRIVATE_FILE)


def taken(services, name, sid):
    """Why name / the session cannot be added to these services, or None."""
    if name in services:
        return f"服務 {name} 已經登記了；要改先 sampan service remove {name}"
    used = next((n for n, e in services.items() if e.get("session") == sid), None)
    if used:
        return f"這個 session 已經是服務 {used}（一個 session 只提供一個服務）"
    return None


def add(state_dir, name, entry):
    with _lock(state_dir):
        data = _document(state_dir)
        if why := taken(data["services"], name, entry["session"]):
            raise CatalogError(why)
        data["services"][name] = entry
        _write(state_dir, data)


def remove(state_dir, name):
    """Whether it was there."""
    with _lock(state_dir):
        data = _document(state_dir)
        if data["services"].pop(name, None) is None:
            return False
        _write(state_dir, data)
        return True


def forget(state_dir, sid):
    """The session was forgotten: (the names of the services that pointed at it, now removed; why the directory could not be
    cleared, or ""). Never raises."""
    if not sid or not os.path.lexists(path(state_dir)):
        return [], ""
    try:
        with _lock(state_dir):
            data = _document(state_dir)
            names = sorted(n for n, e in data["services"].items() if e.get("session") == sid)
            if names:
                for n in names:
                    del data["services"][n]
                _write(state_dir, data)
            return names, ""
    except (OSError, CatalogError) as e:
        return [], str(e)


def listing(cfg, rows):
    """What `service list` and list_services say about each service, given the registry rows. state is the registry's
    (active / retired), "gone" when the session is no longer registered, "unsupported" when its agent is one this version does
    not know."""
    by_id = {r.id: r for r in rows if r.id}
    foreign = {f.id for f in registry.load_foreign(cfg.registry_path)}
    out = []
    for name, e in sorted(load(cfg.state_dir).items()):
        row = by_id.get(e["session"])
        out.append({"name": name, "provides": e.get("provides", ""), "session": row.tmux if row else "", "id": e["session"],
                    "agent": row.agent if row else "", "profile": row.profile if row else "", "state": row.state if row else "unsupported" if e["session"] in foreign else "gone",
                    "credential": e.get("credential", ""), "wake": e.get("wake", ""),
                    "approval": "confirm" if cfg.mcp_confirm else "none",
                    "conversation_changed": bool(row and e.get("session_id") and e["session_id"] != row.session_id)})
    return out


def below(cfg, row, rows):
    """(refusal or None, warnings): whether sessions are under this one (tree.json). A service must not be a session that
    directs others: an agent reaching it would reach what it can do."""
    if cfg.tree.root and cfg.tree.root == row.id:
        return f"{row.tmux} 是 [tree] root（所有 session 的最上層），不能登記成服務", []
    if not (cfg.state_dir / "tree.json").exists():
        return None, ["⚠ 這台沒有 tree.json，查不到上下級：請自己確認它不是指揮別人的 session"]
    t = tree.load(cfg.state_dir)  # TreeError: the caller says so
    names = {r.id: r.tmux for r in rows if r.id}
    if below := [names[i] for i in tree.effective_children(t, row.id) if i in names]:
        return f"{row.tmux} 有下級（{'、'.join(below)}），不能登記成服務", []
    if claimed := [names[i] for i in t.children(row.id) if i in names]:
        return None, [f"⚠ tree.json 裡有沒確認過的下級：{'、'.join(claimed)}"]
    return None, []
