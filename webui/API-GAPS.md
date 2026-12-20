# 網頁介面缺的資料與動作（API-GAPS）

> 對象：之後要開後端的人。這份只記錄「模擬畫面需要、但現在 sampan 沒有（或不是機器可讀）」的東西，不實作。
> 依據：sampan 0.34（`main` 26beb6b）的程式與 `docs/`。
> 「現在有沒有」只看**機器可讀**：印給人看的表格不算，因為格式不固定、會隨翻譯改。

## 總結

- 現在機器可讀的只有兩種：MCP（`sampan mcp serve`，stdio，給 agent 用，而且只看得到呼叫者自己的派工），以及 `sampan hub machines --json`、`sampan hub audit --json`（hub 用）。`status`、`dispatches`、`doctor`、`limits`、`local-channel list`、`plugins status` 都只印人讀的文字。
- 建議做法：一個本機的 `sampan web` 行程，直接 import 現有模組（`status.status_rows`、`lights.light`、`dispatch`、`limits`、`usage`、`doctor`…），對瀏覽器提供 JSON。不要讓網頁去解析 CLI 的輸出。
- 會改資料的動作，全部走現有指令背後的同一段程式（同樣的檢查、同樣寫 `actions.log`），網頁不自己另寫一套規則。

## 唯讀資料

| # | 畫面哪裡要用 | 需要的資料 | 現在有沒有 | 建議形式 |
|---|---|---|---|---|
| R1 | 總覽清單、詳情卡 | 每個 session：名稱、id、別名、agent、profile、模型、目錄、資料夾、狀態、`registry`、`live`、活動、最後活動 | ✅ MCP `list_sessions` 都有（`mcp_server.py`）；CLI `sampan status` 只有人讀的表 | 唯讀，沿用 `list_sessions` 的欄位 |
| R2 | 總覽燈號、上方計數、篩選 | 燈號：執行中／等人／待看／閒置 | ❌ 只在畫面內算（`lights.light()`，要 tmux 的 `session_last_attached`、`seen.json`、派工取走時間） | 唯讀，R1 每列多一個 `light` |
| R3 | 清單 context 欄、詳情 | context 用量（token 數）與 ⚠ 門檻（Claude 250k、Codex 自己 window 的 80%） | ⚠️ `status.py` 算得出來、印在 `sampan status`；`list_sessions` 沒有 | 唯讀，R1 多 `context_tokens`、`context_window`、`context_warn` |
| R4 | 詳情卡 | 最後一句話（資訊卡上那行） | ⚠️ 畫面內有；沒有對外 | 唯讀，R1 多 `last_line`（截短） |
| R5 | 詳情、收件匣「要你本人回答」 | 停在哪種提示：權限提示（含提示內容）、信任目錄、worktree 問題、異常原因 | ⚠️ 分散在 `status.py`（`_at_trust_prompt`）、`claude_state.py`；權限提示的內容沒有結構化 | 唯讀，`waiting_for`：`permission`／`trust`／`worktree`／`question`，加 `prompt_text`（純文字，不給選項按鈕） |
| R6 | 詳情「最後畫面」 | 終端機畫面快照 | ⚠️ 畫面的預覽用 `tmux capture-pane -p`（`ui/screen.py`、`ui/text.py`），沒對外 | 唯讀；**畫面可能有機密，要權杖**；只給文字，不給輸入 |
| R7 | 總覽帳號列、設定帳號表 | 每個帳號：執行中數、5h／週百分比、重置時間、讀取時間、狀態列有沒有接上 | ⚠️ 狀態目錄 `usage/<profile>.json`、`usage.py`；Codex 由常駐服務或 rollout 檔；沒有統一輸出 | 唯讀，`accounts[]` |
| R8 | 頂端資源列、設定「記憶體與數量」 | 記憶體燈、壓縮、swap、負載、執行中／上限、紅燈原因 | ⚠️ `resources.json`、`limits.py`、`ui/resource_bar.gauge()`；`sampan limits` 只有人讀 | 唯讀，`resources` |
| R9 | 派工頁、詳情的派工、收件匣 | **所有**派工：編號、從、給、狀態、建立時間、原因、全文、回覆段落 | ⚠️ `dispatches.db`；MCP `dispatch_result` 只給「呼叫者自己發的」；`sampan dispatches`、`show`、`search` 只有人讀 | 唯讀，`dispatches`（清單＋單筆），支援篩選未結案／失敗 |
| R10 | 收件匣「還沒被取走」、詳情 | 每個 session 還沒取走的訊息數 | ⚠️ `sampan dispatches inbox <session>` 人讀 | 唯讀，R1 多 `inbox_pending` |
| R11 | 本機頻道頁 | 頻道、成員、成員狀態與暫停原因、排隊數、流量用量 | ⚠️ `sampan local-channel list` 人讀；MCP `local_channel_list` 只給一個 session 看到的 | 唯讀，`local_channels[]` |
| R12 | 設定「診斷」 | doctor 每一項：等級（✅⚠️ℹ️）、標題、說明、建議指令 | ❌ `doctor.py` 直接印 | 唯讀，`doctor[]`（要先把「判斷」和「印出」分開） |
| R13 | 設定「plugin」 | 各 profile 的 plugin 版本與最新版 | ⚠️ `sampan plugins status` 人讀；畫面用 `ui/plugin_state.py` | 唯讀，不連網（只讀快取） |
| R14 | 設定「版本」 | 目前版本、最新版 | ⚠️ `update-check.json` 快取 | 唯讀，只讀快取，網頁不觸發連網 |
| R15 | 頂端機器名稱 | 機器 id、名稱 | ✅ `list_sessions` 的 `machine` | 唯讀 |
| R16 | 畫面要自動更新 | 有變化時通知（燈號、派工狀態） | ❌ | 先用每 3–5 秒輪詢 R1／R9；之後再考慮 SSE。不要比終端機畫面讀得更頻繁 |

## 會改資料或影響 session 的動作

全部要權杖（見「安全」），網頁上都先跳確認框。「現在有沒有」指的是有沒有可以直接呼叫的同一段程式。

| # | 畫面哪裡要用 | 動作 | 現在有沒有 | 注意 |
|---|---|---|---|---|
| W1 | 詳情、總覽批次、收件匣 | 傳訊息（一個／一批），含「直接送」`/` 指令、已停止的先接回 | ✅ `send.py`（`sampan send`、`send-batch`、`--raw`、`--restore`） | **新的寄件者身分**：現在的 `from_kind` 是 `terminal`、`unregistered`、`session`（`dispatch.py`）。需要 `from_kind = "web"`（顯示「網頁」），回覆留在派工裡給網頁讀，**也要顯示在終端機畫面的訊息區**（已決定，見 W12） |
| W2 | 詳情、批次 | 停止 | ✅ `sampan stop` | 忙的照舊略過 |
| W3 | 詳情、批次 | 重開 | ✅ `sampan restart` | 忙的、retired、sampan 自己的 pane 略過；**`sampan web` 所在的 pane 也要略過**（停止也是），否則會把網頁自己關掉。R1 每列要多一個「sampan 在這裡跑」的旗標 |
| W4 | 詳情（已停止） | 接回 | ✅ `sampan restore <名稱>` | 停在啟動提示時網頁**不代選**，只回「請到終端機回答」 |
| W5 | 詳情 | 這件事做完了／恢復 | ✅ `sampan retire`、`activate` | |
| W6 | 詳情 | 改別名 | ✅ `sampan alias` | |
| W7 | 詳情、批次 | 搬資料夾 | ✅ `sampan folder move`（MCP `folder_move`） | 只改分組 |
| W8 | 總覽資料夾列 | 收合／展開 | ⚠️ 終端機畫面寫在 `folders.json` | 建議網頁的收合**只存在瀏覽器**，不要和終端機畫面互相蓋 |
| W9 | 派工頁 | 取消、不再等回覆、重送 | ✅ `sampan dispatches cancel`、`resend` | 現在 MCP 只能動自己發的；網頁是本人，可以動全部 |
| W10 | 本機頻道 | 暫停頻道或成員、成員離開、移除頻道 | ✅ `sampan local-channel pause／leave／remove` | 這幾個本來就只縮小信任，agent 也能跑 |
| W12 | 終端機畫面（不是網頁） | 網頁送出的派工有回覆或失敗時，在終端機 `sampan` 畫面的訊息區顯示一行（例如「網頁 → shop-docs 派工 7f3a 已回覆」） | ❌ 現在完成通知只送給發派工的 session；寄件者是「網頁」時沒有地方送 | 終端機畫面要改：讀 `from_kind = "web"` 的派工狀態變化 |
| W11 | 詳情（打開時） | 記成「看過了」（待看 → 閒置） | ⚠️ `lights.mark_seen()`（`seen.json`） | 低風險寫入；打開詳情超過 3 秒才算，和終端機畫面規則一樣 |

### 刻意**不**放進網頁的

| 動作 | 為什麼 |
|---|---|
| 核准權限提示、回答信任目錄、worktree 問題 | 只能本人在終端機或 Remote Control 做；網頁只顯示提示內容和 `tmux attach` 指令 |
| 對 session 送任意按鍵、在網頁裡打字進 pane | 會繞過 sampan send 的所有檢查（輸入框有字、選單、捲動模式） |
| `sampan init`、`update`、`mcp install`、`statusline install` | 會改各 profile 的設定或換掉 sampan 本身；第一版只給指令（`update --yes` 技術上不需要終端機，但更新會重開網頁服務，放在終端機做較單純） |
| 本機頻道 `create`、`join`、`join --resume`、`resume` | sampan 規定只能本人在終端機做；網頁只給指令和複製鈕 |
| 記憶體紅燈或超過上限時「仍要開」 | sampan 規定 `--over-limit` 要 stdin 和 stdout 都是終端機；網頁被擋時只顯示原因和可以先停哪幾個 |
| 換帳號、換目錄、從登記表移除、帳號管理、plugin 安裝移除 | 低頻、影響大；第一版留在終端機（已決定，見最後一節） |

## 安全：誰打得開這個網頁

### 先講結論：這是防呆，不是邊界

和本機頻道「同意只是防呆」同一種說法。同一個系統帳號下、有 shell 的 agent，本來就能直接跑 `sampan stop`、改狀態檔；它也能用 `tmux new-window 'sampan web'` 在自己開的 pane 裡啟動網頁服務（那是真的終端機，上層也沒有 agent 行程），再用 `tmux capture-pane -p` 讀到印出來的網址。`cli.py` 對 `--over-limit` 已經寫明同一個限制（agent 在自己開的 tmux pane 裡跑，擋不住）。所以下面的設計**擋得住**的是別的網站、別的系統帳號、和「不小心」；**擋不住**有心的 agent。文件與畫面上都要這樣寫，不能說成「agent 無法經由網頁繞過核准」。

### 威脅

1. **別的網站**：瀏覽器裡任何網頁都能對 `127.0.0.1:<port>` 發請求（CSRF），或用 DNS rebinding 讓自己的網域指到 127.0.0.1 後讀回應。
2. **同一台機器上的其他系統帳號**：127.0.0.1 對同機所有帳號都開著。
3. **同機其他 port 上的網頁**：cookie 和 SameSite 都不分 port。agent 開的開發伺服器、甚至這個模擬畫面自己的 `http.server`，都算「同一個站」，瀏覽器會把 cookie 一起送出去，也能把網頁框起來做點擊劫持。
4. **自己的 agent 繞過核准**：網頁的 API 能送訊息（含直接送 `/` 指令）、停止、取消派工、改別名，這些在 `[mcp] confirm` 開著時 agent 從 Bash 跑是被拒的（`cli.py` 的 confirm 檢查）。網頁等於「本人在終端機」，所以只要權杖外流，這些規則就失效。
5. **瀏覽器自動化**：agent 操作本人已經登入的那個瀏覽器分頁（瀏覽器擴充、用本人設定檔的自動化工具），cookie、Origin、自訂標頭全部會通過，網頁上的確認框也只是它點得到的按鈕。這是最可能「不小心」發生的路。
6. **XSS**：別名、畫面快照（R6）、派工全文與回覆都是 agent 寫的；hub 頻道、本機頻道的成員（別人的 agent）也寫得進派工。任何一處沒跳脫，就以本人的權限在網頁裡執行。
7. 畫面快照和派工全文可能含有機密；網址可能留在瀏覽器歷史紀錄（同一個系統帳號讀得到）。
8. 有「所有網站」權限的瀏覽器擴充：防不了，寫在文件上。

### 提議（只記錄，不實作）

**權杖**
- `sampan web` 每次啟動產生一個隨機權杖（32 bytes），只印在終端機，不寫進檔案、不放環境變數。
- **只能用一次**：第一次兌換後就失效；有人再拿同一個權杖來兌換，網頁和終端機都要顯示警告（「有人用了已用過的網址」）。這也讓歷史紀錄裡的網址沒用。
- 印出後清掉畫面並 `tmux clear-history`（在 tmux 裡時），縮短被 `capture-pane` 讀到的時間。
- 網址把權杖放在 `#` 後面（`http://127.0.0.1:8765/#t=…`），不會進伺服器 log 或 Referer；網頁讀到後立刻用 `history.replaceState` 清掉。
- 比對用固定時間的比較。

**兌換後的身分**：建議**不用 cookie**，改成兌換到的 session 密鑰存在 `sessionStorage`（每個 port、每個分頁各自一份），每個請求（**包括唯讀**）都放在自訂標頭裡送。這樣其他 port 的網頁拿不到。如果還是用 cookie，就讀和寫都**同時**要求標頭。

**啟動條件**：比照 `--over-limit` 的完整規則：stdin、stdout 都是終端機，**而且**上層行程不是 agent（`cli.py` 的 `_run_by_agent`）。如上所述，這只擋直接從 agent 的 shell 啟動。

**HTTP 層**
- 只綁 127.0.0.1，不提供綁其他位址的選項（要從別台看是 hub 的事）。只用一個標準主機名（`127.0.0.1:<port>`），`localhost` 轉過去。
- 檢查 `Host` 必須是 `127.0.0.1:<port>`，否則 403（擋 DNS rebinding）。
- 會改資料的請求：`POST`、`Origin` 必須等於自己（`Origin: null` 一律拒絕）、帶自訂標頭；不開 CORS。
- 所有回應：`Content-Security-Policy: default-src 'self'; script-src 'self'; frame-ancestors 'none'; base-uri 'none'`、`X-Frame-Options: DENY`、`X-Content-Type-Options: nosniff`、`Cache-Control: no-store`、`Referrer-Policy: no-referrer`；API 只回 `application/json`。

**前端**
- 不寫 inline 的事件（模擬畫面已改成 `data-act` 加一個事件分派），所以 CSP 可以用 `script-src 'self'`。
- agent 寫的文字（別名、最後一句話、畫面快照、派工、回覆、頻道成員名稱）一律 `textContent` 或跳脫後才放進畫面。

**降低瀏覽器自動化的風險**
- 影響大的動作（直接送 `/` 指令、停止、retire、取消派工、批次送）確認框加一步「再輸入一次 session 名稱」或終端機確認碼，不要只有一顆按鈕。
- 網頁做的每個動作寫 `actions.log`，來源寫「網頁」；終端機畫面的訊息區也顯示一行（「網頁：停止 shop-dev」），本人在終端機看得到。

**別人的 session**：sampan 支援兩個人共用一台機器（`[limits.owners]`）。網頁應該只讓本人動自己的 session；別人的只顯示、不給按鈕，批次動作也略過（已決定，見最後一節）。

### 需要權杖的動作（全部列出）

讀：R1–R16 全部（R6 畫面快照、R9 派工全文最敏感）。
寫：W1–W11 全部。其中 W1（送訊息，特別是直接送 `/` 指令）、W2／W3（停止、重開）、W5（retire）、W9（取消派工）影響最大，確認框要列出「將會／略過」，並照上面加一步。

## 已決定（本人 2026-12-09）

1. **收件匣**＝「等你處理的事」：等你本人回答的、做完還沒看的、你送出的派工有了結果的、失敗的派工、各 session 還沒取走的訊息數（見 `SCREENS.md` 第 4 節）。不是某個 agent 的待取訊息。
2. **換帳號、換目錄、從登記表移除**：第一版不放網頁，留在終端機（「刻意不放進網頁的」表）。
3. **網頁送出的派工有回覆或失敗時**，也顯示在終端機 `sampan` 畫面的訊息區（W1、W12）。這樣本人在終端機也看得到網頁做了什麼。
4. **兩人共用一台機器時**，別人的 session 網頁上只能看：詳情頁不給按鈕，批次動作略過並寫明「<名稱> 的 session」。後端需要知道每個 session 的擁有者（`[limits.owners]`），並在**伺服器端**拒絕對別人 session 的寫入，不能只靠畫面藏按鈕。
