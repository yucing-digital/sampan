"""`sampan service add | list | show | remove` (0.44): the service directory (catalog.py).

add and remove are for a person at a terminal (person.ACTION_TABLE keeps an agent out); list and show only read. add is
like `definitions approve`: it shows the draft, wants the full sha256 of the text the person read, and asks y, so a
draft an agent wrote (or changed afterwards) is not registered unread. A guard against accidents, not a security boundary.
"""
from . import actionlog, catalog, tree
from .clock import now_iso
from .registry import RegistryError, load_rows
from .send import _find_session

USAGE = "sampan service add --from <草稿檔> [--sha <完整 sha>] | list | show <名稱> | remove <名稱>"


def cmd_service(cfg, out, action, args, *, src=None, sha=None, ask=input):
    """Exit codes: 0 done / shown, 2 a wrong command line, a refusal, or nothing changed."""
    if action != "add" and (src is not None or sha is not None):
        out("❌ --from、--sha 只用在 add")
        return 2
    try:
        if action == "add" and not args and src is not None:
            return _add(cfg, out, src, sha, ask)
        if action == "list" and not args:
            return _list(cfg, out)
        if action == "show" and len(args) == 1:
            return _show(cfg, out, args[0])
        if action == "remove" and len(args) == 1:
            return _remove(cfg, out, args[0])
    except (catalog.CatalogError, RegistryError, tree.TreeError, OSError) as e:
        out(f"❌ {e}；什麼都沒改" if action in ("add", "remove") else f"❌ {e}")
        return 2
    out(f"❌ 用法：{USAGE}")
    return 2


def _rows(cfg):
    return load_rows(cfg.registry_path, codex_profile=cfg.codex.profile)


def _parent(view, id_):
    name, pid = view.parent(id_)
    return name or (f"{pid[:8]}（不在登記表）" if pid else "（無）")


def _add(cfg, out, src, sha, ask):
    fields, actual, text = catalog.read_draft(src)
    out(f"草稿 {src}　sha256 {actual}")
    out("─" * 40)
    out(text.rstrip("\n"))
    out("─" * 40)
    if sha != actual:
        out("❌ 檔案現在的 sha 和你給的不同：在你看過之後被改了，請看完上面的全文再決定。" if sha else "還沒登記。")
        out(f"看過全文、確定要登記：sampan service add --from {src} --sha {actual}")
        return 2
    row = _find_session(cfg, fields["session"])
    if isinstance(row, str):
        out(f"❌ {row}")
        return 2
    if not row.id:
        out(f"❌ {row.tmux} 在登記表裡還沒有 id（先 sampan save）")
        return 2
    rows = _rows(cfg)
    name = fields["name"]
    if why := catalog.taken(catalog.load(cfg.state_dir), name, row.id):
        out(f"❌ {why}")
        return 2
    refusal, warnings = catalog.below(cfg, row, rows)
    if refusal:
        out(f"❌ {refusal}")
        return 2
    t = tree.view(cfg, rows)
    out(f"服務 {name} 會指向：{row.tmux}" + (f"（{row.alias}）" if row.alias else "") + f"　id {row.id[:8]}")
    out(f"  {row.agent}:{row.profile}　目錄 {row.cwd}")
    if t is not None:
        out(f"  擁有者 {t.owner(row.id)[0] or '（無）'}　上級 {_parent(t, row.id)}　下級 （沒有已確認的）")
    if row.state == "retired":
        warnings.append(f"⚠ {row.tmux} 是 retired：要叫得起來得先 sampan activate")
    for w in warnings:
        out(w)
    try:
        answer = ask(f"確定登記 {name} → {row.tmux}？agent 會從 list_services 看到它 [y/N] ")
    except (EOFError, KeyboardInterrupt):
        answer = ""
    if answer.strip().lower() not in ("y", "yes"):
        out("沒有登記。")
        return 2
    catalog.add(cfg.state_dir, name, {"provides": fields["provides"], "session": row.id, "session_id": row.session_id,
                                      "credential": fields["credential"], "wake": fields["wake"], "added_at": now_iso()})
    actionlog.append(cfg, "service", [f"service add {name} → {row.tmux}#{row.id[:8]}"])
    out(f"✔ 已登記服務 {name}")
    return 0


def _marks(item):
    if item["state"] == "gone":
        return "　⚠ session 已不在登記表"
    if item["state"] == "unsupported":
        return "　⚠ 這版 sampan 不支援它的 agent"
    marks = "　（retired）" if item["state"] == "retired" else ""
    return marks + ("　⚠ 對話換過（/clear 之後也會這樣；如果是同名重開的另一個 session，確認它該不該提供這個服務）"
                    if item["conversation_changed"] else "")


def _list(cfg, out):
    items = catalog.listing(cfg, _rows(cfg))
    if not items:
        out("沒有登記任何服務。")
        return 0
    for i in items:
        out(f"{i['name']} → {i['session'] or i['id'][:8]}{_marks(i)}")
        out(f"  {i['provides']}　核准：{i['approval']}")
    return 0


def _show(cfg, out, name):
    item = next((i for i in catalog.listing(cfg, _rows(cfg)) if i["name"] == name), None)
    if item is None:
        out(f"❌ 沒有服務 {name}")
        return 2
    out(f"服務 {name}{_marks(item)}")
    out(f"  提供：{item['provides']}")
    out(f"  session：{item['session'] or '（不在了）'}　id {item['id'][:8]}　{item['agent']}:{item['profile']}")
    out(f"  憑證（名稱與範圍）：{item['credential'] or '（沒寫）'}")
    out(f"  停著時：{'用 send 的 restore 叫起' if item['wake'] == 'restore' else '（沒寫）'}　核准：{item['approval']}（照目前的 [mcp] confirm）")
    return 0


def _remove(cfg, out, name):
    if not catalog.remove(cfg.state_dir, name):
        out(f"❌ 沒有服務 {name}")
        return 2
    actionlog.append(cfg, "service", [f"service remove {name}"])
    out(f"✔ 已移除服務 {name}（session 沒有動）")
    return 0
