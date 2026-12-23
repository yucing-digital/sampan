"""Whether an installed plugin is what its held marketplace has (0.48). Offline: the installed folder against the clone.

The recorded commit alone does not say it. In a repo with many plugins it often differs while the files are the same, and
Claude reuses an old folder with the same version string while it records the new commit."""
import filecmp
import json
import os
import shlex
from dataclasses import dataclass
from pathlib import Path

from .config import is_commit
from .pins import behind, clone_dir, clone_head, off_ref, ref_of

IGNORED = frozenset({".git", ".in_use", ".orphaned_at", "__pycache__", "node_modules", ".DS_Store"})


@dataclass(frozen=True)
class Verdict:
    """state: "same"; "recorded" (outside the marketplace: only the commit id was compared); "extra" (more files than
    upstream); "differs"; "floating" (nothing holds it); "unknown"."""
    state: str
    detail: str = ""


def catalog_entry(profile, pid):
    """(marketplace.json, the plugin's entry) from the clone, or (None, None)."""
    short, name = pid.split("@", 1)
    try:
        data = json.loads((clone_dir(profile, name) / ".claude-plugin" / "marketplace.json").read_text())
        return data, next(e for e in data["plugins"] if isinstance(e, dict) and e.get("name") == short)
    except (OSError, ValueError, KeyError, TypeError, StopIteration):
        return None, None


def floating_source(source):
    """Why a catalog entry's source is not held by holding the marketplace ("" when it is): it lives elsewhere and the
    catalog names no commit. A `ref` there may be a branch."""
    if isinstance(source, str) or not isinstance(source, dict):
        return ""
    if isinstance(source.get("sha"), str) and is_commit(source["sha"]):
        return ""
    if source.get("sha"):
        return f"本體在 {_plain(source.get('url') or source.get('repo') or '外部')}，目錄的 sha {_plain(source['sha'])} 不是 commit"
    where = source.get("url") or source.get("repo") or source.get("package") or source.get("source") or "外部"
    return f"本體在 {_plain(where)}，目錄" + (f"只寫了 ref {_plain(source['ref'])}" if source.get("ref") else "沒寫 commit")


def _plain(text):
    from .upstream import clean  # what someone else's marketplace.json says
    return clean(text, 80)


def floating(profile, pid):
    _data, entry = catalog_entry(profile, pid)
    return floating_source(entry.get("source")) if entry else ""


def source_dir(clone, data, source):
    """The folder in the clone of a plugin with a relative source, or None when it is not inside the clone."""
    root = Path(os.path.realpath(clone))
    meta = data.get("metadata")
    base = meta.get("pluginRoot") if isinstance(meta, dict) else None
    path = Path(os.path.realpath(root / (base if isinstance(base, str) and not source.startswith("./") else "") / source))
    return path if path.is_relative_to(root) and path.is_dir() else None


def _tree(top, clone=None):
    """{relative path: Path of a file, or the text of a symlink} below top. clone: links that leave top but stay in the
    clone are followed, as Claude does when it copies; one that leaves the clone raises ValueError."""
    found = {}

    def walk(folder, rel, seen):
        for e in sorted(os.scandir(folder), key=lambda e: e.name):
            if e.name in IGNORED:
                continue
            name = f"{rel}{e.name}"
            if e.is_symlink():
                target = Path(os.path.realpath(e.path))
                if clone is None or target.is_relative_to(top):
                    found[name] = os.readlink(e.path)
                elif not target.is_relative_to(clone):
                    raise ValueError(f"{_plain(name)} 指到來源目錄外")
                elif target.is_dir():
                    if target in seen:
                        raise ValueError(f"{_plain(name)} 是循環的連結")
                    walk(target, name + "/", seen | {target})
                else:
                    found[name] = target
            elif e.is_dir():
                walk(e.path, name + "/", seen)
            else:
                found[name] = Path(e.path)
    walk(top, "", frozenset({top}))
    return found


def _equal(want, have):
    if isinstance(want, str) or isinstance(have, str):
        return want == have
    return filecmp.cmp(want, have, shallow=False)


def _names(names):
    names = sorted(names)
    return "、".join(_plain(n) for n in names[:3]) + (f" 等 {len(names)} 個" if len(names) > 3 else "")


def compare(profile, state, pid):
    """The Verdict on an installed plugin of a marketplace that is held."""
    name = pid.split("@", 1)[1]
    data, entry = catalog_entry(profile, pid)
    if entry is None:
        return Verdict("unknown", "來源的目錄裡沒有它")
    source = entry.get("source")
    if why := floating_source(source):
        return Verdict("floating", why)
    if isinstance(source, dict):
        want, have = source["sha"], state.commits.get(pid)
        if have == want:
            return Verdict("recorded")
        return Verdict("differs", f"應該是 {_plain(want)[:7]}，記錄的是 {(have or '?')[:7]}")
    if not isinstance(source, str) or pid not in state.paths:
        return Verdict("unknown", "找不到安裝的位置")
    clone = Path(os.path.realpath(clone_dir(profile, name)))
    top = source_dir(clone, data, source)
    if top is None:
        return Verdict("unknown", "來源目錄裡找不到它的資料夾")
    try:
        want, have = _tree(top, clone), _tree(Path(os.path.realpath(state.paths[pid])))
        wrong = [n for n, w in want.items() if n not in have or not _equal(w, have[n])]
    except (OSError, ValueError) as e:
        return Verdict("unknown", str(e))
    if wrong:
        return Verdict("differs", f"{_names(wrong)} 不同")
    more = set(have) - set(want)
    return Verdict("extra", _names(more)) if more else Verdict("same")


def reinstall_lines(profile, pid):
    """The commands that do replace the files, for a person to run."""
    env = "env -u CLAUDE_CONFIG_DIR" if profile.uses_home else f"env CLAUDE_CONFIG_DIR={shlex.quote(str(profile.config_dir))}"
    return [f"{env} claude plugin uninstall {shlex.quote(pid)} --scope user --keep-data",
            f"{env} claude plugin install {shlex.quote(pid)} --scope user"]


def mismatch(profile, state, pid, verdict):
    """(title, advice) for a Verdict "differs"."""
    head = clone_head(profile, pid.split("@", 1)[1])[0]
    where = f"來源在 {head[:7]}" if head else "來源已換"
    return (f"{pid} 裝的內容和來源不同（{where}，版本 {_plain(state.installed.get(pid, '?'))}；{verdict.detail}）。"
            "版本號相同時 Claude 不會換內容",
            "要換就移除再裝（這個 plugin 的選項會清掉，停用的會變成啟用）：" + " ; ".join(reinstall_lines(profile, pid)))


def doctor_items(cfg, profile, state):
    """[(level, title, detail)] for the listed plugins of held marketplaces."""
    out = []
    for pid in profile.plugins:
        name = pid.split("@", 1)[1]
        if ref_of(state.known.get(name)) is None or pid not in state.installed:
            continue
        if behind(cfg, state, name) or off_ref(profile, state, name):
            continue  # said about the marketplace; the clone is not what the plugin should be like
        v = compare(profile, state, pid)
        if v.state == "differs":
            title, advice = mismatch(profile, state, pid, v)
            out.append(("fail", f"{profile.name}：{title}", advice))
        elif v.state == "extra":
            out.append(("warn", f"{profile.name}：{pid} 比鎖定的來源多了檔案（{v.detail}）", "可能是執行時產生的，也可能是舊版留下的"))
        elif v.state == "floating":
            out.append(("warn", f"{profile.name}：{pid} 鎖了也沒用：{v.detail}", "sync 不會更新它（--only 指名才會）；要鎖住就改用它本體 repo 自帶的 marketplace"))
        elif v.state == "unknown":
            out.append(("info", f"{profile.name}：{pid} 的內容無法和鎖定的來源比對（{v.detail}）"))
    return out
