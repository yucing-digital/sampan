import json
import os
import shlex
from dataclasses import dataclass, field
from pathlib import Path

from . import pin_move, pins, plugin_content, upstream
from .config import claude_added, is_commit, redact, same_source, strip_credentials


@dataclass
class ProfilePluginState:
    installed: dict
    project_scoped: list
    enabled: set
    marketplaces: dict
    extra_marketplaces: set
    scoped: list = field(default_factory=list)  # [(plugin id, scope, projectPath)], installs other than user scope
    commits: dict = field(default_factory=dict)  # plugin id -> gitCommitSha of the user-scope entry
    market_info: dict = field(default_factory=dict)  # marketplace name -> {"updated": lastUpdated or None, "auto": autoUpdate or None}
    known: dict = field(default_factory=dict)  # marketplace name -> its `source` object in known_marketplaces.json as it is (a URL may hold credentials: never print it)
    declared: dict = field(default_factory=dict)  # the same of settings.json extraKnownMarketplaces; {} for an entry without one
    paths: dict = field(default_factory=dict)  # plugin id -> installPath of the user-scope entry


def _json(path):
    try:
        return json.loads(Path(path).read_text())
    except (OSError, ValueError):
        return None


def source_of(src):
    """The source in known_marketplaces.json → GitHub owner/repo, a git URL, or None (a local directory or another source sampan does not manage)."""
    if not isinstance(src, dict):
        return None
    if src.get("source") == "github":
        return src.get("repo")
    if src.get("source") == "git":
        return strip_credentials(src.get("url"))
    return None


def _source(entry):
    src = entry.get("source") if isinstance(entry, dict) else None
    return src if isinstance(src, dict) else {}


def read_state(profile):
    pd = Path(profile.config_dir) / "plugins"
    installed, project_scoped, scoped, commits, paths = {}, [], [], {}, {}
    for pid, entries in ((_json(pd / "installed_plugins.json") or {}).get("plugins") or {}).items():
        for e in entries:
            if e.get("scope") == "user":
                installed[pid] = str(e.get("version") or "?")
                if e.get("gitCommitSha"):
                    commits[pid] = str(e["gitCommitSha"])
                if isinstance(e.get("installPath"), str):
                    paths[pid] = e["installPath"]
            else:
                where = f" {e['projectPath']}" if e.get("projectPath") else ""
                project_scoped.append(f"{pid}（{e.get('scope')}{where}）")
                scoped.append((pid, e.get("scope"), e.get("projectPath")))
    marketplaces, market_info, known = {}, {}, {}
    for name, v in (_json(pd / "known_marketplaces.json") or {}).items():
        v = v if isinstance(v, dict) else {}
        marketplaces[name] = source_of(v.get("source") or {})
        known[name] = _source(v)
        upd, auto = v.get("lastUpdated"), v.get("autoUpdate")
        market_info[name] = {"updated": upd if isinstance(upd, str) else None, "auto": auto if isinstance(auto, bool) else None}
    settings = _json(Path(profile.config_dir) / "settings.json") or {}
    enabled = {k for k, v in (settings.get("enabledPlugins") or {}).items() if v}
    extras = settings.get("extraKnownMarketplaces") or {}
    return ProfilePluginState(installed, project_scoped, enabled, marketplaces, set(extras.keys()), scoped, commits, market_info,
                              known, {name: _source(v) for name, v in extras.items()}, paths)


def _held(state, pid):
    """Whether the plugin's marketplace is held at a ref in this profile."""
    return pins.ref_of(state.known.get(_mkt(pid))) is not None


def missing_dir_message(profile):
    return f"⚠ {profile.name}：{profile.config_dir} 不存在，略過（不會建立）"


def status_lines(cfg):
    profiles = list(cfg.profiles.values())
    missing = {p.name for p in profiles if not Path(p.config_dir).is_dir()}
    states = {p.name: read_state(p) for p in profiles}
    ids = sorted(set().union(*(set(p.plugins) for p in profiles), *(set(s.installed) for s in states.values())))
    lines = ["plugin".ljust(46) + "".join(p.name.ljust(16) for p in profiles)]
    for pid in ids:
        cells, versions = [], set()
        for p in profiles:
            v, listed = states[p.name].installed.get(pid), pid in p.plugins
            if p.name in missing:
                cells.append("目錄不存在")
            elif v and listed:
                cells.append(v[:14])
                versions.add(v)
            elif v:
                cells.append(f"{v[:12]} +")
            else:
                cells.append("✗ 未裝" if listed else "—")
        mark = "  ← 版本不一致" if len(versions) > 1 else ""
        lines.append(pid.ljust(46) + "".join(c.ljust(16) for c in cells) + mark)
    lines.append("（+ = 裝了但不在清單；✗ = 清單有但沒裝）")
    for p in profiles:
        st = states[p.name]
        if p.name in missing:
            lines.append(missing_dir_message(p))
            continue
        for x in st.project_scoped:
            lines.append(f"⚠ {p.name}：project scope 安裝 {x}")
    present = {n: s for n, s in states.items() if n not in missing}
    notes = {}
    for p in profiles:
        loose = [pid for pid in p.plugins if p.name in present and _held(present[p.name], pid) and plugin_content.floating(p, pid)]
        for pid in loose:
            old = notes.get((p.name, _mkt(pid)))
            notes[(p.name, _mkt(pid))] = f"{old}、{pid.split('@', 1)[0]}" if old else f"鎖了也沒用：{pid.split('@', 1)[0]}"
    return lines + pins.status_lines(cfg, present, notes)


def cmd_plugins_status(cfg, out):
    for line in status_lines(cfg):
        out(line)
    return 0


@dataclass
class SyncPlan:
    markets: list  # [(name, pins.Decision, whether a plugin to sync is from it)]
    plugins: list  # ids to install or update, in the list's order
    errors: list
    warnings: list


def make_plan(cfg, profile, state, *, unpin=(), only=()):
    """What sync does with one profile. unpin: only these marketplaces and the listed plugins from them; only: only
    these plugins and their marketplaces."""
    errors, warnings, markets, blocked = [], [], [], set()
    wanted = [pid for pid in profile.plugins if (not unpin or _mkt(pid) in unpin) and (not only or pid in only)]
    used = {_mkt(pid) for pid in wanted}
    if unpin:
        names = used | {m for m in unpin if m in state.marketplaces or pins.ref_of(state.declared.get(m))}
    elif only:
        names = used
    else:  # a pinned marketplace the profile has but does not use follows too, or doctor would ask for it forever
        names = used | {m for m in state.marketplaces if m in cfg.marketplaces and (m in cfg.pins or cfg.pin_problem(m))}
    for m in sorted(names):
        want = cfg.marketplaces[m]
        if m in state.marketplaces and not same_source(state.marketplaces[m], want):
            errors.append(f"marketplace {m} 的來源是 {state.marketplaces[m] or '本機或不支援的來源'}，清單要求 {want}；"
                          f"不自動改（見 sampan doctor），這個 marketplace 的 plugin 這次略過")
            blocked.add(m)
            continue
        d = pins.decide(cfg, state, m, unpin=m in unpin)
        if d.error:
            errors.append(f"marketplace {m}：{d.error}；這個 marketplace 的 plugin 這次略過")
            blocked.add(m)
        elif m in unpin and not d.move:
            warnings.append(f"{m} 本來就沒鎖，不動")
            blocked.add(m)
        else:
            if d.kept:
                warnings.append(f"{m} 鎖在 {pins.short(d.ref)}，但 [pins] 沒寫；維持鎖著。"
                                f"要回到不鎖，在一般終端機跑 sampan plugins sync --unpin {m}")
            markets.append((m, d, m in used))
    if not unpin and not only:
        for m in sorted(set(state.marketplaces) - set(cfg.marketplaces)):
            if not claude_added(m, state.marketplaces[m]):
                warnings.append(f"清單外的 marketplace：{m}")
        for pid in sorted(state.enabled - set(profile.plugins)):
            warnings.append(f"清單外但已啟用：{pid}")
        if state.scoped:
            warnings.append(f"另有 {len(state.scoped)} 筆 user 以外的安裝（sampan doctor 有說明；local 的可用 --prune 移除）")
    return SyncPlan(markets, [pid for pid in wanted if _mkt(pid) not in blocked], errors, warnings)


def _mkt(pid):
    return pid.split("@", 1)[1]


def market_commands(cfg, state, name, decision, used):
    """The commands for a marketplace that is not moved (0.47's), or the one `add` of a move."""
    if decision.move:
        return [["claude", "plugin", "marketplace", "add", decision.source + (f"#{decision.ref}" if decision.ref else "")]]
    cmds = [] if name in state.marketplaces else [["claude", "plugin", "marketplace", "add", cfg.marketplaces[name]]]
    return cmds + ([["claude", "plugin", "marketplace", "update", name]] if used else [])


def plugin_command(state, pid):
    return ["claude", "plugin", "update" if pid in state.installed else "install", pid, "--scope", "user"]


def plan_sync(cfg, profile, state):
    """(every command in order, errors, warnings)."""
    plan = make_plan(cfg, profile, state)
    cmds = [c for m, d, used in plan.markets for c in market_commands(cfg, state, m, d, used)]
    return cmds + [plugin_command(state, pid) for pid in plan.plugins], plan.errors, plan.warnings


def plan_prune(cfg, profile, state):
    """Plugins/marketplaces outside the list and duplicate installs outside user scope → ([(command, cwd or None)], [notes on what was skipped]).

    Project scope is never touched: the one at ~ is ~/.claude/settings.json (the default profile's user settings), and
    removing it would disable the default profile's plugins too; the one in a repo is written to the git-tracked .claude/settings.json."""
    cmds, skipped, home = [], [], []
    for pid in sorted(set(state.installed) - set(profile.plugins)):
        cmds.append((["claude", "plugin", "uninstall", pid, "--scope", "user"], None))
    for pid, scope, path in state.scoped:
        if scope == "local":
            if path and Path(path).is_dir():
                cmds.append((["claude", "plugin", "uninstall", pid, "--scope", "local"], path))
            else:
                skipped.append(f"{pid} 的 local 安裝在 {path}，目錄不存在，略過")
        elif path and Path(path) == cfg.home:
            if not profile.uses_home:
                home.append(pid)
        else:
            skipped.append(f"{pid}：{scope} scope 由 {path}/.claude/settings.json 啟用（進 git），不自動改")
    if home:
        skipped.append(f"{len(home)} 個 plugin 的 ~ project scope 來自 ~/.claude/settings.json（預設 profile 的 user 設定），不動；"
                       f"成因是有 {profile.name} 的 session 工作目錄是 ~（見 sampan doctor）")
    for m in sorted(set(state.marketplaces) - set(cfg.marketplaces)):
        if not claude_added(m, state.marketplaces[m]):  # Claude's own default, not sampan's to remove
            cmds.append((["claude", "plugin", "marketplace", "remove", m], None))
    return cmds, skipped


def _refusal(cfg, targets, unpin, only, prune):
    """Why this sync cannot start at all, or None."""
    if cfg.pins_error:
        return f"{cfg.pins_error}；改好前不安裝也不更新任何 plugin"
    given = [name for name, value in (("--only", only), ("--unpin", unpin), ("--prune", prune)) if value]
    if len(given) > 1:
        return f"{' 和 '.join(given)} 不能一起用"
    for pid in only:
        if not any(pid in p.plugins for p in targets):
            return f"{pid} 不在{'這個 profile' if len(targets) == 1 else '任何 profile'} 的 plugins 清單（要寫成 plugin@marketplace）"
    for m in unpin:
        if m not in cfg.marketplaces:
            return f"[marketplaces] 沒有 {m}"
        if m in cfg.pins or m in cfg.pin_problems:
            return f"[pins] 還有 {m}，先從設定檔拿掉那一行，再用 --unpin"
    return None


def _sync_markets(cfg, profile, state, plan, claude, up, out):
    """Phase one: every marketplace where it should be. Returns (errors, marketplaces whose plugins are left alone, moved ones)."""
    errors, blocked, moved = [], set(), set()
    settings = pin_move.Settings(profile)
    for m, d, used in plan.markets:
        if d.move:
            problem = up.tag_problem(cfg.marketplaces[m], d.ref) if d.ref and not d.kept and not is_commit(d.ref) else ""
            problem = f"marketplace {m} 沒有換：{problem}" if problem else pin_move.move(cfg, profile, m, d, settings, claude, out)
            if problem:
                errors.append(f"{problem}；這個 marketplace 的 plugin 這次略過")
                blocked.add(m)
            else:
                moved.add(m)
            continue
        if d.declare:
            try:
                settings.declare(m, state.known[m])
            except ValueError as e:
                errors.append(f"marketplace {m} 的宣告沒寫進 settings.json：{e}")
        again = bool(d.ref) and bool(pins.off_ref(profile, state, m)) and not pins.clone_head(profile, m)[1]  # an add that stopped half-way: the clone is elsewhere (a branch is not moved, it is refused below)
        for c in market_commands(cfg, state, m, d, used or again):
            r = claude(c)
            if r.returncode != 0:
                errors.append(pin_move.failed(c, r))
        on_branch = d.kept and pins.clone_head(profile, m)[1]  # put there by hand: followed, as before 0.48
        if d.ref and not on_branch and (why := pins.off_ref(profile, read_state(profile), m)):
            errors.append(f"marketplace {m} {why}；這個 marketplace 的 plugin 這次略過")
            blocked.add(m)
    return errors, blocked, moved


def _sync_plugins(profile, before, pids, only, moved, claude, out):
    """Phase two: install or update, then look whether a held plugin really has what its marketplace has. Returns errors."""
    errors, done = [], []
    now = read_state(profile)
    for pid in pids:
        if _held(now, pid) and (why := plugin_content.floating(profile, pid)):
            if pid in only:
                out(f"  ⚠ {pid} 鎖了也沒用：{why}；照 --only 裝它現在的最新版")
            elif pid in before.installed:
                out(f"  ⚠ {pid} 鎖了也沒用：{why}；這次不更新它（要更新用 --only {pid}）")
                continue
            else:
                errors.append(f"{pid} 沒有裝：鎖了也沒用，{why}（要裝用 --only {pid}）")
                continue
        c = plugin_command(before, pid)
        r = claude(c)
        if r.returncode != 0:
            errors.append(pin_move.failed(c, r))
        else:
            done.append(pid)
    after = read_state(profile)
    for pid in done:
        if not (_held(after, pid) or _mkt(pid) in moved):
            continue
        v = plugin_content.compare(profile, after, pid)
        if v.state == "differs":
            title, advice = plugin_content.mismatch(profile, after, pid, v)
            errors.append(f"{title}。{advice}")
        elif v.state == "extra":
            out(f"  ⚠ {pid} 比來源多了檔案（{v.detail}）：可能是執行時產生的，也可能是舊版留下的")
        elif v.state == "unknown":
            out(f"  ⚠ {pid} 的內容無法和來源比對（{v.detail}）")
    return errors


def _diffs(profile, before, after):
    diffs = []
    for pid in profile.plugins:
        b, a = before.installed.get(pid), after.installed.get(pid)
        bc, ac = before.commits.get(pid), after.commits.get(pid)
        if b != a:
            diffs.append(f"  {pid}：{b or '未裝'} → {a or '未裝'}")
        elif bc != ac:  # same version string, new commit (a GitHub plugin that did not bump its version)
            diffs.append(f"  {pid}：{a}（{(bc or '?')[:7]} → {(ac or '?')[:7]}）")
    return diffs


def _at(version, commit):
    """A version for the screen, with the commit; a version that is the commit is written once."""
    short = (commit or "?")[:7]
    return short if commit and version == commit[:12] else f"{version}（{short}）"


def _preview(cfg, state, plan, only, up, out):
    """「目前 → 將會」, asked upstream. Returns (errors, plugins sync would leave alone)."""
    errors, left = [], set()
    decisions = {m: d for m, d, _used in plan.markets}
    for m, d in decisions.items():
        if d.move and d.ref and not d.kept and not is_commit(d.ref):
            _commit, why, certain = up.tag(cfg.marketplaces[m], d.ref)
            if certain:
                errors.append(f"marketplace {m} 換不了：{why}")
    for pid in plan.plugins:
        m = _mkt(pid)
        d = decisions[m]
        t = up.plugin(cfg.marketplaces[m], d.ref, pid.split("@", 1)[0])
        have, commit = state.installed.get(pid), state.commits.get(pid)
        now = _at(have, commit) if have else "未裝"
        lock = f" 🔒 鎖在 {pins.short(d.ref)}" if d.ref else ""
        if d.ref and t.floating:
            lock = f" ⚠ 鎖了也沒用：{t.floating}"
            if pid not in only:
                left.add(pid)
                out(f"  {pid}：{now} → 不動{lock}（要裝或更新用 --only {pid}）")
                if not have:
                    errors.append(f"{pid} 不會裝：鎖了也沒用（要裝用 --only {pid}）")
                continue
        if not t.version:
            out(f"  {pid}：{now} → 查不到（{t.why}）{lock}")
            if t.certain:
                errors.append(f"{pid}：{t.why}")
            continue
        about = "約 " if d.ref is None and claude_added(m, cfg.marketplaces[m]) else ""  # Claude has its own download of it
        same = have == t.version
        then = "不變" if same and commit == t.commit else about + _at(t.version, t.commit)
        out(f"  {pid}：{now} → {then}{lock}" + (" ⚠ 版本號相同，Claude 可能不會換內容" if same and commit != t.commit else ""))
    return errors, left


def _dry_run(cfg, state, plan, only, up, out):
    """Returns the errors a real sync is sure to have."""
    errors, left = _preview(cfg, state, plan, only, up, out)
    for m, d, used in plan.markets:
        for c in market_commands(cfg, state, m, d, used):
            if d.move:
                at = pins.ref_of(state.known.get(m)) if m in state.marketplaces else None
                out(f"  [dry-run] 換 ref：{m} {pins.short(at) if m in state.marketplaces else '未加入'} → {pins.short(d.ref)}"
                    f"（備份並改 settings.json，再 {shlex.join(c)}）")
            else:
                out(f"  [dry-run] {shlex.join(c)}")
    for pid in plan.plugins:
        if pid not in left:
            out(f"  [dry-run] {shlex.join(plugin_command(state, pid))}")
    return errors


def cmd_sync(cfg, run, out, *, profile=None, dry_run=False, prune=False, unpin=(), only=()):
    if profile is not None and profile not in cfg.profiles:
        out(f"❌ 未知的 profile：{profile}")
        return 2
    targets = [cfg.profiles[profile]] if profile else list(cfg.profiles.values())
    if why := _refusal(cfg, targets, unpin, only, prune):
        out(f"❌ {why}")
        return 1 if cfg.pins_error else 2
    with upstream.Upstream(run) as up:
        return _sync(cfg, run, out, targets, up, dry_run, prune, unpin, only)


def _sync(cfg, run, out, targets, up, dry_run, prune, unpin, only):
    failures, changed = [], False
    for m in sorted((set(cfg.pins) | set(cfg.pin_problems)) - set(cfg.marketplaces)):
        out(f"⚠ [pins] 的 {m} 不在 [marketplaces]，不理它")
    for p in targets:
        out(f"== {p.name}")
        failed_before = len(failures)
        if not Path(p.config_dir).is_dir():
            out(missing_dir_message(p))
            continue
        before = read_state(p)
        if only and not set(only) & set(p.plugins):
            out("  清單沒有指定的 plugin，略過")
            continue
        plan = make_plan(cfg, p, before, unpin=unpin, only=only)
        failures += [f"{p.name}：{e}" for e in plan.errors]
        for w in plan.warnings:
            out(f"  ⚠ {w}")
        env = p.env(os.environ)
        if dry_run:
            failures += [f"{p.name}：{e}" for e in _dry_run(cfg, before, plan, only, up, out)]
        else:
            claude = pin_move.claude_runner(cfg, p, run)
            errors, blocked, moved = _sync_markets(cfg, p, before, plan, claude, up, out)
            failures += [f"{p.name}：{e}" for e in errors]
            failures += [f"{p.name}：{e}" for e in _sync_plugins(p, before, [x for x in plan.plugins if _mkt(x) not in blocked],
                                                                only, moved, claude, out)]
            after = read_state(p)
            for m in sorted(moved) if only else ():
                rest = [pid for pid in p.plugins if _mkt(pid) == m and pid not in only and pid in after.installed]
                if rest:
                    out(f"  ⚠ {m} 換了位置，同來源的 {'、'.join(rest)} 還停在原本的版本，下次 sync 會跟上")
            diffs = _diffs(p, before, after)
            for line in diffs:
                out(line)
            if not diffs and not moved and len(failures) == failed_before:
                out("  沒有變動")
            changed = changed or bool(diffs)
        if prune:
            pcmds, skipped = plan_prune(cfg, p, before if dry_run else read_state(p))
            for s in skipped:
                out(f"  ⚠ {s}")
            for c, cwd in pcmds:
                where = f"（在 {cwd}）" if cwd else ""
                if dry_run:
                    out(f"  [dry-run] {shlex.join(c)}{where}")
                    continue
                r = run(c, env=env, cwd=cwd or str(cfg.home))
                if r.returncode != 0:
                    failures.append(f"{p.name}：{shlex.join(c)} 失敗：{redact((r.stderr or r.stdout).strip())[:300]}")
                else:
                    out(f"  移除：{shlex.join(c[2:])}{where}")
                    changed = True
    if changed:
        out("要生效需整個重開該 profile 的 session：sampan stop --profile <p> && sampan restore"
            "（不要用 /reload-plugins）")
    for f in failures:
        out(f"  ❌ {f}")
    return 1 if failures else 0
