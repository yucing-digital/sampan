"""Role definitions (0.42): a role is a text file a person approved, put in front of a session's messages.

The source is a folder of `<name>.md` files (`[definitions] path`). Nothing is read from it except by
`sampan definitions approve`, which a person runs: it checks the file, stores a read-only copy as
`state_dir/roles/<full sha256>.md` (the name is the content, so two sessions with two versions never clash) and records
the approved sha in `definitions.json`. `new --role` and the send that follows a /clear use only the approved copy.

A guard against accidents, not a security boundary: an agent can write the source folder and every file of the same user
(see person.py). What the approval buys is that a changed file does not reach a session until a person looked at it.
"""
import fcntl
import hashlib
import json
import os
import re
import secrets
import stat
import unicodedata
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path

from .clock import now_iso
from .fsutil import PRIVATE_FILE, atomic_write, private_dir, try_chmod

NAME_RE = re.compile(r"^[a-z0-9][a-z0-9-]{0,63}$")
MAX_BYTES = 32 * 1024
ALLOWED_CONTROL = ("\n", "\t", "\r")
SHA_RE = re.compile(r"^[0-9a-f]{64}$")
# Default_Ignorable_Code_Point characters outside the "Cf" category (they show as nothing, so a line could hide among them)
INVISIBLE = ((0x034F, 0x034F), (0x115F, 0x1160), (0x17B4, 0x17B5), (0x180B, 0x180F), (0x3164, 0x3164), (0xFE00, 0xFE0F),
             (0xFFA0, 0xFFA0), (0xE0000, 0xE0FFF))


class RoleError(Exception):
    """The text is the reason, ready to show."""


@dataclass(frozen=True)
class Role:
    name: str
    sha: str  # the full sha256 of the bytes
    text: str

    @property
    def sha8(self):
        return self.sha[:8]


def roles_dir(cfg):
    return Path(cfg.state_dir) / "roles"


def role_path(cfg, sha):
    return roles_dir(cfg) / f"{sha}.md"


def approvals_path(cfg):
    return Path(cfg.state_dir) / "definitions.json"


def name_problem(name):
    if not isinstance(name, str) or not NAME_RE.match(name):
        return f"角色名稱要符合 a-z、0-9、- ，開頭是英數字，最長 64 字：{name!r}"
    return None


def invisible_char(text, allowed=ALLOWED_CONTROL):
    """The first character of text that shows as nothing or moves the cursor (other than those in allowed), or None."""
    for ch in text:
        if ((unicodedata.category(ch) in ("Cc", "Cf", "Cs", "Co", "Cn", "Zl", "Zp") and ch not in allowed)
                or any(lo <= ord(ch) <= hi for lo, hi in INVISIBLE)):
            return ch
    return None


def text_problem(data):
    """Why these bytes are not a role file, or None: strict UTF-8, within MAX_BYTES, and no invisible or control
    characters (direction marks, zero-width characters and the like could hide an instruction from the person approving)."""
    if len(data) > MAX_BYTES:
        return f"角色檔太大（{len(data)} bytes，上限 {MAX_BYTES}）"
    if not data.strip():
        return "角色檔是空的"
    try:
        text = data.decode("utf-8")
    except UnicodeDecodeError:
        return "角色檔不是合法的 UTF-8"
    if ch := invisible_char(text):
        return f"角色檔含看不見的字元 U+{ord(ch):04X}（{unicodedata.name(ch, unicodedata.category(ch))}），不收；用文字編輯器找出來刪掉"
    if "\r" in text.replace("\r\n", "\n"):  # a lone CR returns the cursor: the rest of the line would overwrite what the approver reads
        return "角色檔有單獨的 \\r（不是 \\r\\n 的一部分），不收；改成一般換行"
    return None


def _read_regular(path):
    """The bytes of a regular file without following a symlink at the end; RoleError when it is anything else."""
    try:
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    except OSError as e:
        raise RoleError(f"讀不到 {path}：{e.strerror or type(e).__name__}（符號連結不收）") from None
    try:
        st = os.fstat(fd)
        if not stat.S_ISREG(st.st_mode):
            raise RoleError(f"{path} 不是一般檔案")
        if st.st_size > MAX_BYTES:
            raise RoleError(f"角色檔太大（{st.st_size} bytes，上限 {MAX_BYTES}）")
        with os.fdopen(fd, "rb", closefd=False) as fh:
            return fh.read(MAX_BYTES + 1)
    finally:
        os.close(fd)


def read_source(cfg, name):
    """The role `name` from the source folder, checked. RoleError with the reason when it cannot be used."""
    if problem := name_problem(name):
        raise RoleError(problem)
    src = cfg.definitions.path
    if src is None:
        raise RoleError("config.toml 沒有設 [definitions] path（放角色檔的資料夾）")
    if not Path(src).is_dir():
        raise RoleError(f"[definitions] path 不是資料夾：{src}")
    data = _read_regular(Path(src) / f"{name}.md")
    if problem := text_problem(data):
        raise RoleError(f"{name}.md：{problem}")
    return Role(name, hashlib.sha256(data).hexdigest(), data.decode("utf-8"))


def source_names(cfg):
    """The role names the source folder holds (valid names with a regular, non-link file), sorted; [] without a source."""
    src = cfg.definitions.path
    if src is None or not Path(src).is_dir():
        return []
    out = []
    for f in Path(src).glob("*.md"):
        if name_problem(f.stem) is None and f.is_file() and not f.is_symlink():
            out.append(f.stem)
    return sorted(out)


# ---- approvals (definitions.json) -------------------------------------------------------------------------------

@contextmanager
def _lock(cfg):
    d = private_dir(cfg.state_dir)
    with os.fdopen(os.open(d / "definitions.lock", os.O_WRONLY | os.O_CREAT, PRIVATE_FILE), "w") as fh:
        fcntl.flock(fh, fcntl.LOCK_EX)
        try:
            yield
        finally:
            fcntl.flock(fh, fcntl.LOCK_UN)


def load_approvals(cfg):
    """{name: {"sha": full sha, "at": iso}}; {} when there is no file. RoleError when the file cannot be read (nothing is
    approved then, and nothing is overwritten)."""
    p = approvals_path(cfg)
    if not p.exists():
        return {}
    try:
        data = json.loads(p.read_text())
        approved = data["approved"]
        if data.get("version") != 1 or not isinstance(approved, dict):
            raise ValueError("version")
        for name, v in approved.items():
            if name_problem(name) or not isinstance(v, dict) or not SHA_RE.match(str(v.get("sha", ""))):
                raise ValueError(name)
    except (OSError, ValueError, KeyError, TypeError, AttributeError) as e:
        raise RoleError(f"{p} 讀不了（{type(e).__name__}）：沒有任何角色算核准；從備份還原或刪掉它再重新 approve") from None
    return approved


def _write_approvals(cfg, approved):
    atomic_write(approvals_path(cfg), json.dumps({"version": 1, "approved": approved}, ensure_ascii=False, indent=2) + "\n",
                 mode=PRIVATE_FILE)


def store(cfg, role):
    """Put the read-only copy of the role at roles/<sha>.md and return its path. A file already there with the right
    content is left alone; roles/ being a symlink is refused."""
    d = roles_dir(cfg)
    if d.is_symlink():
        raise RoleError(f"{d} 是符號連結，不寫")
    private_dir(d)
    path = role_path(cfg, role.sha)
    if stored_problem(cfg, role.sha) is None:
        return path
    tmp = d / f".{role.sha}.tmp-{os.getpid()}-{secrets.token_hex(4)}"
    try:
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)  # never an existing name or a link
        with os.fdopen(fd, "wb") as fh:
            fh.write(role.text.encode("utf-8"))
            try_chmod(fh.fileno(), 0o400)  # the open descriptor, not the path
        os.replace(tmp, path)
    finally:
        tmp.unlink(missing_ok=True)
    return path


def stored_problem(cfg, sha):
    """Why the stored copy for this sha cannot be used (missing, a link, changed), or None."""
    path = role_path(cfg, sha)
    if roles_dir(cfg).is_symlink():
        return f"{roles_dir(cfg)} 是符號連結"
    if not path.exists():
        return f"狀態資料夾裡沒有 {path.name}"
    try:
        data = _read_regular(path)
    except RoleError as e:
        return str(e)
    if hashlib.sha256(data).hexdigest() != sha:
        return f"{path.name} 的內容和檔名的 sha 不符（被改過）"
    return None


def approve(cfg, role, now=None):
    """Record the role as approved at its sha and store its copy. The caller (the command) has shown the text to a person."""
    with _lock(cfg):
        approved = load_approvals(cfg)
        path = store(cfg, role)
        approved[role.name] = {"sha": role.sha, "at": now or now_iso()}
        _write_approvals(cfg, approved)
    return path


def ref_parts(ref):
    """('name', 'sha8' or None) from `name` or `name@sha8`; RoleError for a malformed one."""
    name, sep, sha8 = ref.partition("@")
    if problem := name_problem(name):
        raise RoleError(problem)
    if sep and not re.match(r"^[0-9a-f]{8}$", sha8):
        raise RoleError(f"{ref!r}：@ 後面要是 8 碼 sha（小寫十六進位）")
    return name, (sha8 if sep else None)


def approved_role(cfg, name, sha8=None):
    """(sha, path) of the approved, stored copy of role `name`. RoleError when it is not approved, the copy is gone or
    changed, or sha8 is given and is not the approved one."""
    approved = load_approvals(cfg)
    if name not in approved:
        raise RoleError(f"角色 {name} 還沒核准：請人執行 sampan definitions approve {name}")
    sha = approved[name]["sha"]
    if sha8 is not None and sha[:8] != sha8:
        raise RoleError(f"角色 {name} 核准的版本是 {sha[:8]}，不是 {sha8}")
    if problem := stored_problem(cfg, sha):
        raise RoleError(f"角色 {name}（{sha[:8]}）的檔案不能用：{problem}；請人重新 sampan definitions approve {name}")
    return sha, role_path(cfg, sha)


def guide_line(path, sha):
    """The one line put in front of a message: where the role is and which version."""
    path = Path(os.path.abspath(path))  # a relative state folder would give the session a path it cannot use
    return f"〔角色定義：{path}（sha {sha[:8]}｜file），請先讀這個檔〕"


def missing_line(name, why):
    return f"〔角色 {name}：{why}，這則沒附角色定義〕"


def with_role(cfg, name, message):
    """(message with the guide line in front, sha) for an approved role, or (message with a note that the role is
    missing, None). The note is the way a send still goes out when the role cannot be used."""
    try:
        sha, path = approved_role(cfg, name)
    except RoleError as e:
        return missing_line(name, str(e)) + "\n\n" + message, None
    return guide_line(path, sha) + "\n\n" + message, sha
