"""Marketplaces held at a tag or a commit ([pins], 0.48).

Three places say where a marketplace is: [pins] (what the user wants), the profile's known_marketplaces.json (what Claude
uses; here "known") and its settings.json extraKnownMarketplaces (here "declared"). Claude does not load the plugins of a
marketplace whose known and declared sources differ, the ref included."""
import json
from dataclasses import dataclass
from pathlib import Path

from .config import is_commit, same_source, source_key, strip_credentials


def ref_of(source):
    """The ref of a `source` object, or None."""
    ref = source.get("ref") if isinstance(source, dict) else None
    return ref if isinstance(ref, str) and ref else None


def short(ref):
    """A ref for the screen: a commit id is cut to 7 characters, no ref is 「沒鎖」."""
    return "沒鎖" if ref is None else ref[:7] if is_commit(ref) else ref


def repo_of(source):
    """The repo of a `source` object as [marketplaces] writes it, or None (never with credentials)."""
    if source.get("source") == "github":
        return source.get("repo")
    return strip_credentials(source.get("url")) if source.get("source") == "git" else None


def kept_ref(known, declared, registered):
    """What a marketplace that is not in [pins] is moved to: (ref or None, problem).

    The one place that decides what taking a line out of [pins] means: the marketplace stays where it is, and only
    `sync --unpin` lets it go (a typo or an old copy of the file must not bring in versions nobody looked at).
    declared is None when settings.json has no entry. The two sources differing in ref is not guessed at."""
    if not registered:
        return ref_of(declared), ""
    if not declared or ref_of(known) == ref_of(declared):  # {}: an entry without a source says nothing
        return ref_of(known), ""
    return None, (f"登記是 {short(ref_of(known))}、settings.json 的宣告是 {short(ref_of(declared))}，兩邊不一致，plugin 載不了；"
                  "請寫進 [pins] 再 sync，或用 sampan plugins sync --unpin 回到不鎖")


@dataclass(frozen=True)
class Decision:
    """What sync does with one marketplace of one profile. error: nothing of it is touched."""
    ref: str | None = None  # where it should be; None: not pinned
    move: bool = False  # add it again at ref (`marketplace add source#ref`)
    declare: bool = False  # known is right, settings.json lacks the entry
    source: str = ""  # what to give `marketplace add`, without the ref
    kept: bool = False  # held at a ref that [pins] does not name
    error: str = ""


def _source_text(cfg, name, known, declared):
    """(the text for `marketplace add`, problem): Claude wants the same spelling (owner/repo or URL) as it has."""
    for src in (known, declared):
        if not src:
            continue
        if odd := sorted(set(src) - {"source", "repo", "url", "ref"}):
            return "", f"來源設定有 {'、'.join(odd)}，重新加入會弄丟它，請自己處理"
        text = src.get("repo") if src.get("source") == "github" else src.get("url")
        if not isinstance(text, str) or not same_source(text, cfg.marketplaces[name]):
            return "", f"settings.json 的宣告是 {repo_of(src) or '本機或不支援的來源'}，清單要求 {cfg.marketplaces[name]}"
        if strip_credentials(text) != text:
            return "", "來源網址裡有帳號或 token，請先改掉（認證交給 git 的 credential helper）"
    first = known or declared
    if first:
        return first.get("repo") if first.get("source") == "github" else first.get("url"), ""
    return cfg.marketplaces[name], ""


def decide(cfg, state, name, *, unpin=False):
    """The Decision for a marketplace of [marketplaces]. Without a ref in any of the three places it is Decision():
    sync then does what it did before 0.48. The caller has checked the known source against [marketplaces]."""
    if problem := cfg.pin_problem(name):
        return Decision(error=problem)
    registered = name in state.marketplaces
    known, declared = state.known.get(name) or {}, state.declared.get(name)
    pin = cfg.pins.get(name)
    if unpin:
        ref = None
    elif pin is not None:
        ref = pin
    else:
        ref, problem = kept_ref(known, declared, registered)
        if problem:
            return Decision(error=problem)
    if ref is None and ref_of(known) is None and ref_of(declared) is None:
        return Decision()
    move = not registered or ref_of(known) != ref or bool(declared) and ref_of(declared) != ref
    declare = not move and not declared
    source, problem = _source_text(cfg, name, known, declared) if move or declare else ("", "")
    if problem:
        return Decision(error=problem)
    return Decision(ref, move, declare, source, kept=pin is None and ref is not None)


def behind(cfg, state, name, profile=None):
    """Why the plugins of this marketplace must not be installed or updated before a sync ("" when they may): the
    profile is not where [pins] says, so Claude would take another version."""
    if problem := cfg.pin_problem(name):
        return problem
    pin = cfg.pins.get(name)
    if pin is None or name not in state.marketplaces:
        return ""
    declared = state.declared.get(name)
    if ref_of(state.known.get(name)) == pin and (not declared or ref_of(declared) == pin):
        return off_ref(profile, state, name) if profile is not None else ""  # a branch is no pin
    return f"{name} 還沒照 [pins] 鎖在 {short(pin)}，先跑 sampan plugins sync"


def add_source(cfg, name, source):
    """What `marketplace add` is given for a marketplace a profile does not have yet: held where [pins] says."""
    ref = cfg.pins.get(name)
    return f"{source}#{ref}" if ref else source


def clone_dir(profile, name):
    return Path(profile.config_dir) / "plugins" / "marketplaces" / name


def clone_head(profile, name):
    """(commit or None, on a branch) of the marketplace's clone, read from .git/HEAD. Claude's own download of the
    official marketplace is no git repo: (None, False)."""
    git = clone_dir(profile, name) / ".git"
    try:
        text = (git / "HEAD").read_text().strip()
        if not text.startswith("ref: "):
            return (text if is_commit(text) else None), False
        try:
            text = (git / text[5:]).read_text().strip()
        except OSError:
            return None, True
        return (text if is_commit(text) else None), True
    except (OSError, ValueError):
        return None, False


def off_ref(profile, state, name):
    """Why the clone is not at the ref the marketplace is held at ("" when it is, or it cannot be told)."""
    ref = ref_of(state.known.get(name))
    if ref is None:
        return ""
    head, branch = clone_head(profile, name)
    if branch:
        return f"{ref} 是分支，內容會變，不算鎖住；請改成 tag 或 commit"
    if is_commit(ref) and head and head != ref.lower():
        return f"來源目錄在 {short(head)}，不在鎖定的 {short(ref)}"
    return ""


def held_names(cfg, states):
    """Marketplaces that are pinned in the config or in a profile, sorted."""
    names = set(cfg.pins) & set(cfg.marketplaces)
    for st in states.values():
        names |= {n for n in cfg.marketplaces if ref_of(st.known.get(n)) or ref_of(st.declared.get(n))}
    return sorted(names)


def status_lines(cfg, states, notes=None):
    """The part of `plugins status` about pins; [] when nothing is pinned. states: {profile name: state}, missing profiles
    left out. notes: {(profile name, marketplace): text to add}."""
    lines = [f"  ❌ {p}" for p in ([cfg.pins_error] if cfg.pins_error else cfg.pin_problems.values())]
    for name in held_names(cfg, states):
        pin = cfg.pins.get(name)
        cells = []
        for pname, st in states.items():
            ref, declared = ref_of(st.known.get(name)), st.declared.get(name)
            if name not in st.marketplaces and not ref_of(declared):
                cells.append(f"{pname} —")
            elif name in st.marketplaces and declared and ref_of(declared) != ref:
                cells.append(f"{pname} ✗ 登記和宣告不一致")
            elif why := off_ref(cfg.profiles[pname], st, name):
                cells.append(f"{pname} ✗ {why}")
            elif pin is None:
                cells.append(f"{pname} {short(ref)}" + ("（手動，[pins] 沒寫）" if ref else ""))
            else:
                cells.append(f"{pname} ✔" if ref == pin else f"{pname} ✗ {short(ref)}")
            if more := (notes or {}).get((pname, name)):
                cells[-1] += f" ⚠ {more}"
        lines.append(f"  {name}  {f'[pins] {short(pin)}' if pin else '[pins] 沒寫'}  " + "  ".join(cells))
    return ["來源鎖定：", *lines] if lines else []


def doctor_items(cfg, profile, state):
    """[(level, title, detail)] about the pins of one profile; [] when nothing is pinned."""
    out = []
    fix = f"sampan plugins sync --profile {profile.name}"
    for name in sorted(cfg.marketplaces):
        known, declared = state.known.get(name) or {}, state.declared.get(name)
        ref, pin, registered = ref_of(known), cfg.pins.get(name), name in state.marketplaces
        if cfg.pin_problem(name) or not (pin or ref or ref_of(declared)) \
                or registered and not same_source(state.marketplaces[name], cfg.marketplaces[name]):
            continue  # said once for the config, or as a wrong source
        decision = decide(cfg, state, name)
        if registered and declared and ref_of(declared) != ref:
            out.append(("fail", f"{profile.name}：marketplace {name} 登記是 {short(ref)}、settings.json 的宣告是 {short(ref_of(declared))}，plugin 載不了",
                        decision.error or fix))
        elif decision.error:
            out.append(("fail", f"{profile.name}：marketplace {name} 沒辦法照 [pins] 處理", decision.error))
        elif registered and pin and ref != pin:
            out.append(("fail", f"{profile.name}：marketplace {name} 應鎖在 {short(pin)}，現在是 {short(ref)}", fix))
        elif registered and (why := off_ref(profile, state, name)):
            branch = clone_head(profile, name)[1]
            out.append(("fail" if pin else "warn", f"{profile.name}：marketplace {name} {why}",
                        (f"改好 [pins] 後 {fix}" if pin else "寫進 [pins] 再 sync，或用 --unpin 回到不鎖") if branch else fix))
        elif ref and pin is None:
            out.append(("warn", f"{profile.name}：marketplace {name} 鎖在 {short(ref)}，但 [pins] 沒寫",
                        f"寫進 [pins]，或在一般終端機用 sampan plugins sync --unpin {name} 回到不鎖"))
        if registered and ref and _auto_update(profile, name):
            out.append(("warn", f"{profile.name}：marketplace {name} 鎖住了，但開著自動更新",
                        "Claude 會自己更新鎖不住的 plugin（本體在別的 repo、或鎖的是 tag）；想鎖住就把它的 autoUpdate 關掉"))
    return out


def _auto_update(profile, name):
    """Whether Claude is told to update this marketplace by itself (the `autoUpdate` of its known entry)."""
    try:
        path = Path(profile.config_dir) / "plugins" / "known_marketplaces.json"
        return json.loads(path.read_text())[name].get("autoUpdate") is True
    except (OSError, ValueError, KeyError, AttributeError, TypeError):
        return False


def config_items(cfg):
    """[(level, title, detail)] about [pins] itself."""
    if cfg.pins_error:
        return [("fail", cfg.pins_error, "改好前 sampan 不會安裝或更新任何 plugin")]
    out = [("fail", p, "改好前 sampan 不會安裝或更新這個來源的 plugin") for p in cfg.pin_problems.values()]
    for name in sorted((set(cfg.pins) | set(cfg.pin_problems)) - set(cfg.marketplaces)):
        out.append(("warn", f"[pins] 的 {name} 不在 [marketplaces]", "拿掉它，或補上來源"))
    for name, ref in cfg.pins.items():
        if is_commit(ref) and source_key(cfg.marketplaces.get(name, "")).startswith("anthropics/"):
            out.append(("warn", f"[pins] 的 {name} 是官方來源，Claude 不收 commit（只收 tag）", "從 [pins] 拿掉"))
    return out
