"""`sampan definitions list | show | approve` (0.42): which role files exist, and the person's approval of one version.

approve is for a person at a terminal (person.ACTION_TABLE keeps an agent out); list and show only read. The approval
pins the full sha256 the person typed after reading the text, so a file that changed in between is not approved by
mistake. It is a guard against accidents, not a security boundary (roles.py).
"""
import re

from . import actionlog, roles

USAGE = "sampan definitions list | show <名稱> | approve <名稱> --sha <完整 64 碼 sha>"


def cmd_definitions(cfg, out, action, args, *, sha=None, ask=input):
    """Exit codes: 0 done / shown, 2 a wrong command line, a role that cannot be used, or nothing changed."""
    if sha is not None and action != "approve":
        out("❌ --sha 只用在 approve")
        return 2
    if action == "list" and not args:
        return _list(cfg, out)
    if action in ("show", "approve") and len(args) == 1:
        try:
            role = roles.read_source(cfg, args[0])
        except roles.RoleError as e:
            out(f"❌ {e}")
            return 2
        return _show(cfg, out, role) if action == "show" else _approve(cfg, out, role, sha, ask)
    out(f"❌ 用法：{USAGE}")
    return 2


def _list(cfg, out):
    for p in cfg.definitions.problems:
        out(f"⚠ {p}")
    try:
        approved = roles.load_approvals(cfg)
    except roles.RoleError as e:
        out(f"❌ {e}")
        return 2
    names = sorted(set(roles.source_names(cfg)) | set(approved))
    if not names:
        out("沒有角色。" + ("" if cfg.definitions.path else "config.toml 還沒設 [definitions] path（放角色檔的資料夾）。"))
        return 0
    for name in names:
        out(f"{name}  {_state(cfg, name, approved)}")
    return 0


def _state(cfg, name, approved):
    try:
        src = roles.read_source(cfg, name).sha
    except roles.RoleError as e:
        src, why = None, str(e)
    ok = approved.get(name, {}).get("sha")
    if ok is None:
        return f"未核准（來源 {src[:8]}）" if src else f"未核准；來源不能用：{why}"
    if src is None:
        return f"核准 {ok[:8]}；來源不能用：{why}"
    return f"核准 {ok[:8]}" + ("" if src == ok else f"；來源已改成 {src[:8]}，尚未核准")


def _show(cfg, out, role):
    out(f"角色 {role.name}　sha256 {role.sha}")
    out("─" * 40)
    out(role.text.rstrip("\n"))
    out("─" * 40)
    out(f"核准這一版：sampan definitions approve {role.name} --sha {role.sha}")
    return 0


def _approve(cfg, out, role, sha, ask):
    if sha is None or not re.fullmatch(r"[0-9a-f]{64}", sha):
        out("❌ approve 要帶 --sha <完整 64 碼 sha>（先用 sampan definitions show 看全文和 sha，確認後再貼）")
        return 2
    if sha != role.sha:
        out(f"❌ 來源檔現在的 sha 是 {role.sha}，不是你給的 {sha[:8]}…：檔案在你看過之後被改了，請重新 show 再核准")
        return 2
    out(f"角色 {role.name}　sha256 {role.sha}")
    out("─" * 40)
    out(role.text.rstrip("\n"))
    out("─" * 40)
    try:
        answer = ask(f"確定核准 {role.name}（{role.sha[:8]}）？核准後新開和 /clear 之後的 session 都會用這一版 [y/N] ")
    except (EOFError, KeyboardInterrupt):
        answer = ""
    if answer.strip().lower() not in ("y", "yes"):
        out("沒有核准。")
        return 2
    try:
        path = roles.approve(cfg, role)
    except (roles.RoleError, OSError) as e:
        out(f"❌ {e}")
        return 2
    actionlog.append(cfg, "definitions", f"核准角色 {role.name} {role.sha[:8]}")
    out(f"✔ 已核准 {role.name}（{role.sha[:8]}）：{path}")
    return 0
