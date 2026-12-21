"""`sampan env set | unset | show` (0.43): the environment one session starts with (only GH_CONFIG_DIR).

set and unset are for a person at a terminal (person.ACTION_TABLE keeps an agent out); show only reads. It changes the
record, not a running agent: the value is put in front of the launch line, so it takes effect the next time the session
is started (`new`, `restore`, `restart`, `switch`, `move`, `send --restore`); a `/clear` does not start it again.
A guard against accidents, not a security boundary (envstore.py)."""
from . import actionlog, envstore
from .send import _find_session

USAGE = "sampan env set <session> GH_CONFIG_DIR=<資料夾> | unset <session> [KEY] | show [session]"


def cmd_env(cfg, run, out, action, args):
    """Exit codes: 0 done / shown, 2 a wrong command line, a refused value, or nothing changed."""
    if action == "show" and len(args) <= 1:
        return _show(cfg, out, args[0] if args else None)
    if action == "set" and len(args) == 2:
        return _set(cfg, out, args[0], args[1])
    if action == "unset" and len(args) in (1, 2):
        return _unset(cfg, out, args[0], args[1] if len(args) == 2 else None)
    out(f"❌ 用法：{USAGE}")
    return 2


def _session(cfg, out, ref):
    row = _find_session(cfg, ref)
    if isinstance(row, str):
        out(f"❌ {row}")
        return None
    if not row.id:
        out(f"❌ {row.tmux} 在登記表裡還沒有 id（先 sampan save）")
        return None
    return row


def _set(cfg, out, ref, pair):
    row = _session(cfg, out, ref)
    if row is None:
        return 2
    parsed = envstore.parse_pair(pair, cfg.home)
    if isinstance(parsed, str):
        out(f"❌ {parsed}")
        return 2
    key, value = parsed
    if why := envstore.value_problem(key, value):
        out(f"❌ {key}：{why}；什麼都沒改")
        return 2
    try:
        envstore.set_value(cfg.state_dir, row.id, key, value, row.session_id)
    except (envstore.EnvError, OSError) as e:
        out(f"❌ {e}；什麼都沒改（壞掉的紀錄用 sampan env unset {row.tmux} 清掉再設）")
        return 2
    actionlog.append(cfg, "env", [f"env set {row.tmux}#{row.id[:8]} {key}"])
    out(f"已記下 {row.tmux} 的 {key}={value}")
    out("  執行中的 session 不會變；下次啟動才生效（sampan restart、或停掉再 restore）。"
        "/clear 不會重新啟動 agent。")
    return 0


def _unset(cfg, out, ref, key):
    row = _session(cfg, out, ref)
    if row is None:
        return 2
    if key is not None and key not in envstore.ALLOWED:
        out(f"❌ 不支援 {key}（只能設 {'、'.join(envstore.ALLOWED)}）")
        return 2
    try:
        found = envstore.unset(cfg.state_dir, row.id, key)
    except (envstore.EnvError, OSError) as e:
        out(f"❌ {e}；什麼都沒改（不指定 KEY 的 unset 能清掉壞掉的紀錄）")
        return 2
    if not found:
        out(f"{row.tmux} 沒有 env 紀錄，什麼都沒改")
        return 0
    actionlog.append(cfg, "env", [f"env unset {row.tmux}#{row.id[:8]} {key or '（全部）'}"])
    out(f"已清掉 {row.tmux} 的 env{'（' + key + '）' if key else ''}；下次啟動起不再帶")
    return 0


def _describe(cfg, row):
    """Lines for one session's record, "ok" or the reason it would refuse a launch."""
    try:
        rec = envstore.load(cfg.state_dir, row.id)
    except envstore.EnvError as e:
        return None, [f"  ❌ 紀錄讀不了：{e}"]
    if rec is None:
        return None, []
    lines = []
    for key, value in rec.env.items():
        why = envstore.value_problem(key, value)
        lines.append(f"  {key}={value}  " + (f"❌ {why}" if why else "✔ 合格"))
    if rec.session_id and rec.session_id != row.session_id:
        lines.append(f"  設定時的對話 {rec.session_id[:8]}，現在 {row.session_id[:8]}（/clear 之後也會這樣；"
                     "如果是你用同一個名字重開的另一個 session，確認它該不該帶這個 env）")
    return rec, lines


def _show(cfg, out, ref):
    from .registry import RegistryError, load_rows
    try:
        rows = load_rows(cfg.registry_path, codex_profile=cfg.codex.profile)
    except RegistryError as e:
        out(f"❌ {e}")
        return 2
    if ref is not None:
        row = _session(cfg, out, ref)
        if row is None:
            return 2
        rec, lines = _describe(cfg, row)
        out(f"{row.tmux}：" + ("沒有 env 紀錄" if rec is None and not lines else ""))
        for line in lines:
            out(line)
        return 0
    try:
        ids = envstore.all_ids(cfg.state_dir)
    except envstore.EnvError as e:
        out(f"❌ {e}")
        return 2
    by_id = {r.id: r for r in rows if r.id}
    if not ids:
        out("沒有任何 session 設了 env。")
        return 0
    for sid in ids:
        row = by_id.get(sid)
        if row is None:
            out(f"（登記表已沒有 {sid[:8]}；孤兒紀錄，sampan doctor 會列出）")
            continue
        out(f"{row.tmux}：")
        for line in _describe(cfg, row)[1]:
            out(line)
    return 0
