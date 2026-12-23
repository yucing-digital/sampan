"""Moving a marketplace to another ref (sync, 0.48): settings.json's entry is taken out first, then `marketplace add
source#ref` clones it again and Claude writes the entry back. Never `marketplace remove`: that takes the plugins, their
options and their data with it.

The entry is taken out instead of rewritten because Claude does not load the plugins while the two files disagree, but does
when the entry is missing: whatever interrupts this (kill -9 included), the old version keeps working."""
import json
import os
import shlex
import stat
from pathlib import Path

from . import fsutil
from .clock import now_dt
from .config import is_commit, redact, same_source
from .pins import clone_head, ref_of, short

KEY = "extraKnownMarketplaces"


class Settings:
    """The settings.json of one profile: one marketplace entry at a time, one backup per sync."""

    def __init__(self, profile):
        self.path = Path(profile.config_dir) / "settings.json"
        self.backup = None  # its name, once made

    def read(self):
        """(raw bytes or None when missing, data); ValueError with the reason for a file that cannot be edited."""
        try:
            raw = self.path.read_bytes()
        except FileNotFoundError:
            return None, {}
        except OSError as e:
            raise ValueError(f"{self.path} 讀不了（{e}）") from None
        try:
            data = json.loads(raw)
        except ValueError:
            raise ValueError(f"{self.path} 不是合法的 JSON") from None
        if not isinstance(data, dict) or not isinstance(data.get(KEY) or {}, dict):  # null, as 0.47 took it, is none
            raise ValueError(f"{self.path} 的 {KEY} 格式不認得")
        if data.get(KEY) is None and KEY in data:
            data[KEY] = {}
        return raw, data

    def edit(self, change):
        """Apply change(data) → bool (False: nothing to write) to the file as it is now; returns (bytes before, bytes
        written) or None. Raises ValueError. A write by someone else between the read and ours is read again."""
        for _ in range(5):
            raw, data = self.read()
            if not change(data):
                return None
            new = (json.dumps(data, indent=2, ensure_ascii=False) + "\n").encode()
            try:
                if raw is not None and self.backup is None:
                    target = fsutil.write_target(self.path)
                    self.backup = fsutil.backup(target, raw, stat.S_IMODE(target.stat().st_mode), now_dt()).name
                if self.read()[0] != raw:
                    continue
                fsutil.atomic_write(self.path, new)
            except OSError as e:
                raise ValueError(f"{self.path} 寫不進去（{e}）") from None
            return raw, new
        raise ValueError(f"{self.path} 一直被別的程式改，請再試一次")

    def take_out(self, name):
        """Remove the entry; returns (the entry, bytes before, bytes written), or None when there is none."""
        entry = []

        def change(data):
            entry[:] = [data[KEY].pop(name)] if name in data.get(KEY, {}) else []
            return bool(entry)
        done = self.edit(change)
        return (entry[0], *done) if done else None

    def put_back(self, name, taken):
        """Undo take_out: the very bytes when nobody wrote since, else only the entry. An entry that is there and holds the
        same ref is left; one that holds another ref (a failed add wrote it) is replaced."""
        entry, before, written = taken
        try:
            if self.path.read_bytes() == written:
                fsutil.atomic_write(self.path, before)
                return
        except OSError as e:
            raise ValueError(f"{self.path} 寫不進去（{e}）") from None

        def change(data):
            have = data.setdefault(KEY, {}).get(name)
            if have is not None and ref_of(have) == ref_of(entry):  # one that is there and says the same is left
                return False
            data[KEY][name] = entry
            return True
        self.edit(change)

    def declare(self, name, source, entry=None):
        """The entry says `source`, and has the other keys (autoUpdate) the old entry had."""
        more = {k: v for k, v in entry.items() if k != "source"} if isinstance(entry, dict) else {}

        def change(data):
            now = data.setdefault(KEY, {}).get(name)
            want = {**(now if isinstance(now, dict) else {}), "source": source}
            want.update({k: v for k, v in more.items() if k not in want})
            data[KEY][name] = want
            return now != want
        self.edit(change)


def _known(profile, name):
    try:
        entry = json.loads((Path(profile.config_dir) / "plugins/known_marketplaces.json").read_text())[name]
        return entry if isinstance(entry.get("source"), dict) else {}
    except (OSError, ValueError, KeyError, AttributeError, TypeError):
        return {}


def failed(argv, r):
    return f"{shlex.join(argv)} 失敗：{redact((r.stderr or r.stdout).strip())[:300]}"


def _undo(profile, name, taken, before, settings, claude):
    """After an add that did not work: the entry back, and the clone back at the old ref if the add got that far.
    Returns what could not be put back, or ""."""
    if taken:
        try:
            settings.put_back(name, taken)
        except ValueError as e:
            return f"settings.json 的 {name} 沒能放回去（{e}；備份 {settings.backup}）。plugin 仍可用"
    old_head, ref = before
    head = clone_head(profile, name)
    if old_head[0] is None or head == old_head:
        return ""
    argv = ["claude", "plugin", "marketplace", "update", name]
    r = claude(argv)
    if r.returncode != 0 or is_commit(ref) and clone_head(profile, name)[0] != ref:
        return f"{name} 的來源目錄已經換過、沒能換回 {short(ref)}，請再跑一次 sync"
    return ""


def move(cfg, profile, name, decision, settings, claude, note):
    """Add the marketplace again at decision.ref. claude(argv) runs a command for this profile; note(text) prints.
    Returns the error, or "" when the profile now is there."""
    want = cfg.marketplaces[name]
    old = _known(profile, name)
    before = clone_head(profile, name), ref_of(old.get("source"))

    def arrived():
        src = _known(profile, name).get("source")
        text = src and (src.get("repo") or src.get("url"))
        return src if src and ref_of(src) == decision.ref and same_source(text, want) else None

    try:
        taken = settings.take_out(name)
    except ValueError as e:
        return f"marketplace {name} 沒有換：{e}"
    argv = ["claude", "plugin", "marketplace", "add", decision.source + (f"#{decision.ref}" if decision.ref else "")]
    try:
        r = claude(argv)
    except BaseException:  # Ctrl-C: leave the profile as it was, or complete when Claude got there; then stop
        src = arrived()
        if src is None:
            why = _undo(profile, name, taken, before, settings, claude)
        else:
            try:
                settings.declare(name, src, taken[0] if taken else None)
                why = ""
            except ValueError as e:
                why = str(e)
        if why:
            note(f"  ❌ {profile.name}：{why}")
        raise
    src = arrived()
    if src is None:
        why = failed(argv, r) if r.returncode != 0 else f"{shlex.join(argv)} 之後，來源不在 {short(decision.ref)}"
        left = _undo(profile, name, taken, before, settings, claude)
        return f"marketplace {name} 沒有換：{why}" + (f"。{left}" if left else "（已還原）" if taken else "")
    try:  # also when the command failed after it wrote known_marketplaces.json: held is safer than going back
        settings.declare(name, src, taken[0] if taken else None)
    except ValueError as e:
        return f"marketplace {name} 已換到 {short(decision.ref)}，但 settings.json 的宣告沒寫進去（{e}），請再跑一次 sync"
    note(f"  來源 {name}：{short(before[1])} → {short(decision.ref)}" + (f"（備份 {settings.backup}）" if settings.backup else ""))
    if isinstance(old.get("autoUpdate"), bool) and "autoUpdate" not in _known(profile, name):
        note(f"  ⚠ {name} 原本有設定自動更新（{'開' if old['autoUpdate'] else '關'}），重新加入後被清掉了。"
             "鎖住的來源開自動更新時，Claude 會去更新鎖不住的 plugin（本體在別的 repo、或鎖的是 tag），想鎖住就讓它保持關著")
    return ""


def claude_runner(cfg, profile, run):
    env = profile.env(os.environ)
    return lambda argv: run(argv, env=env, cwd=str(cfg.home))
