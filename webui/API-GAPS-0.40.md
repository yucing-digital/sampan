# API-GAPS 重驗（0.40，main c14e286）

`API-GAPS.md` 是 0.34 時寫的（保留原樣當素材）。這份是 W0 逐項對現行程式重驗的結果；「W1」是 `webview.py` 現在就給的，
「W2」是其餘唯讀頁，「W3+」是寫入（W1 一律不做）。

## 唯讀

| # | 重驗結果（現行程式） | 歸屬 |
|---|---|---|
| R1 session 欄位 | `status.status_rows` 另有 `tokens`、`context_window`、`pane`、`anomaly`、`sid_live`；MCP `list_sessions` 多了 `wake`、`model`、`alias`、`folder`、`machine`、`owner`/`parent`。`webview.Reader.overview` 全給，另加 `mine`、`mcp_state`、`inbox_pending` | W1 |
| R2 燈號 | `lights.light` 仍只在畫面內算；`webview` 用它，**不呼叫 `lights.mark_seen`**（寫 seen.json） | W1 |
| R3 context | 上限來自 `ctxguard.limit_for`（`ctx.json`、`[ctx.roles]`、`[ctx] limit`）；多 `limit`、`limit_from` | W1 |
| R4 最後一句 | 仍沒有對外；W1 不給（最後活動時間有） | W2 |
| R5 等待提示內容 | 仍分散在 status.py／claude_state.py；W1 只給 `state_label`（等信任等），不給提示內容 | W2 |
| R6 畫面快照 | `Tmux.capture`＋`ui.text.clean_capture`；**預設遮住、按了才載入、別人的 session 一律不給**（`Reader.snapshot`） | W1 |
| R7 帳號用量 | 仍是 `usage/<profile>.json`、`usage.py`；沒有統一輸出 | W2 |
| R8 資源列 | `limits.report(...).as_json()` 現成，但它呼叫的 `resources.snapshot` 會寫 `resources.json`；`webview` 改用不寫入的快照（`_read_snapshot`） | W1 |
| R9 派工 | `dispatch.load`（不用 `transaction`）；清單截短，單筆給全文 | W1 |
| R10 未取走數 | 由同一批派工算（`inbox_pending`） | W1 |
| R11 本機頻道 | 0.37 起有 wake、暫停原因；仍只有人讀的輸出 | W2 |
| R12 doctor | `run_checks` 本來就回 `Check` 清單、`cmd_doctor` 才印；0.40 補 `as_json`、`render_lines`，並加 `offline=True`（不連網、不寫快取、不探測更新來源） | W1 |
| R13 plugin | `plugins status` 人讀 | W2 |
| R14 版本 | 只讀 `update-check.json` 快取（`update.read_cache`）；網頁不觸發連網 | W1 |
| R15 機器名稱 | 直接讀 `machine.toml`；**不用 `machine.load_or_create`**（沒有檔會建檔） | W1 |
| R16 自動更新 | 輪詢 3–5 秒，伺服器端快取 3 秒 | W1 |
| 新增：tree | `tree.view(cfg, rows)`（owner、上級）；`tree show --json` 已有 | W1（owner、上級）／W2（待確認） |
| 新增：ctx 限制 | `ctxguard.limit_for` | W1 |
| 新增：wake | `wakeswitch.entries` | W1 |
| 新增：行程新舊 | `update.stale_sampan_processes`＋`doctor.mcp_serve_states`（不靠心跳；只看 `command == "mcp serve"`） | W1 |
| 新增：升版待辦 | 升版清單設計 9a51bd78 尚未決定 | W2 |

## 動作（W1 一律不做）

| # | 現況 | 歸屬 |
|---|---|---|
| W1 傳訊息 | `send.py`；網頁的 `from_kind` 記 `"unregistered"`、標籤「網頁」，不需要新 kind（計畫第 3.2 節） | W3b |
| W2 停止、W3 重開、W4 接回、W5 retire／恢復 | 都是 `person.PERSON` | W4（先不排） |
| W6 別名、W7 搬資料夾、W10 本機頻道暫停／離開／移除 | agent 也能跑 | W3a |
| W8 收合 | 只存瀏覽器 | W3 |
| W9 取消／重送 | 取消 `ALLOWED`；重送 `PERSON` | W3a／W4 |
| W11 看過了 | `lights.mark_seen` | W3a |
| W12 TUI 完成通知 | 已決定先只在網頁顯示（選項 a） | W2 |
