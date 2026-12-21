# `sampan web`：本機網頁介面（0.40，唯讀）

`sampan web` 在這台機器上開一個網頁，顯示 sampan 畫面看得到的東西：session 清單（燈號、context）、單一 session 的詳情、
派工、設定與診斷結果。**它不改任何東西**：沒有送訊息、停止、重開、取消的按鈕；除了 `GET`，所有請求一律回 405
（唯一的 `POST` 只是把權杖換成密鑰）。

## 啟動

```
sampan web [--port N] [--as OWNER] [--copy]
```

- 這是人的指令：stdin、stdout 都要是終端機；agent 的 shell 呼叫會被拒絕（`person.PERSON`）。
- 只聽 `127.0.0.1`，位址不能改。埠預設由系統挑一個沒人用的，`--port` 可指定。
- 印出一個網址 `http://127.0.0.1:<埠>/#t=<權杖>`。**這個網址只能用一次。** 第一次開啟時，網頁把權杖換成密鑰，放在瀏覽器分頁
  （`sessionStorage`），之後用標頭送出。第二次有人兌換（權杖對不對都算）整個服務就失效：所有密鑰作廢，終端機會說，要重新執行
  `sampan web`。
- `--as OWNER`：你是誰；只有這個 owner 的 session 會給畫面快照。**設定裡只要有 owner 的概念**（`[limits.owners]`、`[tree] owner`、`tree.json` 裡的 owner，或讀不了的 `tree.json`），`--as` 就是必填，而且要是已知的 owner，否則 `sampan web` 不啟動。沒有 owner 的 session 不屬於任何人，空的 `--as` 對不上任何 session（fail closed）。只有完全沒有 owner 概念的機器，才把所有 session 都當成你的。`[tree] mode = "single"` 時，`[tree] owner` 是**所有** session 的 owner，所以那個模式下每個 session 都屬於它。
- `--copy`：用 `pbcopy`（stdin）複製網址。`sampan web` 不會幫你開瀏覽器，所以權杖不會出現在行程參數裡。
- 密鑰閒置 30 分鐘，服務就結束（權杖也不能再用），重新執行即可；「登出」會忘掉這個分頁的密鑰。
- 它不跑 `migrate`、也不移除升版通知（兩者都會寫檔）。資料還沒升級時，網頁會警告：先跑任何其他 sampan 指令。

## 有哪些頁

| 頁 | 內容 |
|---|---|
| 總覽 | 所有 session：燈號、狀態、context 與上限（和上限的來源）、owner、wake、sampan 行程是不是比安裝的舊 |
| session 詳情 | 同上，加上下級關係、未取走的派工、最近的派工、最後畫面 |
| 派工 | 全部派工（清單裡內容截到 200 字，單筆給全文） |
| 設定與診斷 | 版本（已安裝、快取裡的最新版、這個網頁啟動時的版本）、profile、舊的 sampan 行程、doctor 的檢查（不連網） |

網頁每 4 秒輪詢；伺服器 3 秒內所有分頁共用一次讀取。

### 最後畫面

畫面可能有機密：**預設遮住，按了才載入**；**別人的 session 一律不給**（伺服器端就拒絕，不只是網頁藏起來）。「別人」是看
session 的 owner（`tree.json`、`[tree] owner`、`[limits.owners]`）對 `--as`。

### 舊的 sampan 行程

某個 `sampan mcp serve` 的版本跟現在安裝的不同（0.45 起看心跳記的啟動版本；沒有這種心跳的，看它是不是在目前安裝的套件寫入之前啟動），
就顯示「跟安裝的版本不同」：在那個 session 輸入 `/mcp`、選 sampan、Reconnect。pane 底下沒有 `sampan mcp serve` 是「沒有 sampan 行程」；`ps`／tmux 讀不到或安裝時間不明是「無法判斷」。
同一個 session 有好幾個 `sampan mcp serve` 時，以啟動最晚的為準（舊的旁邊有新的，不算舊）。行程從行程表找，心跳只用來知道它啟動時的版本。同一個 pane 裡舊的 `sampan send` 或 sampan 畫面不會讓 session 被標成舊。

## 讀什麼、不寫什麼

只讀：登記表、`folders.json`、`tree.json`、`wake.json`、`ctx.json`、`seen.json`、`dispatches.db`、更新快取、行程表、tmux
（`list-*`、`show-*`、`display-message`、`capture-pane`）。不呼叫 `dispatch.transaction`、`lights.mark_seen`、
`migrate.ensure`、`machine.load_or_create`、`resources.snapshot`（它們會寫）；所有外部指令都經過一份只放行讀取的清單（`webview.is_read`：`ps`、`sysctl -n`、`vm_stat`、唯讀的 `tmux` 子指令（`;` 串接的每一段都檢查）、`launchctl print`、`git config --list`…），其餘一律拒絕。診斷頁可能跳出鑰匙圈解鎖視窗（只讀登入項目的屬性，不讀密碼）。它不跑 `claude auth status`（它可能連網刷新登入），並註明沒檢查。
`dispatch.load` 用讀寫連線開資料庫（`store.py` 沒有唯讀模式），但不寫入；SQLite 可能在旁邊建 `-wal`、`-shm`。

## 擋不住的

這是防呆，不是邊界。

- 有 shell 的 agent 可以 `tmux new-window 'sampan web'`、從那個 pane 讀網址、使用網頁：那個行程上面沒有 agent。這一版網頁什麼都不能改，
  它拿到的是所有 session 的狀態，以及它自己 owner 的畫面。
- 網址用掉之前會留在終端機捲動紀錄和瀏覽器歷史；同帳號的行程讀得到 pane。權杖只能用一次，用過的網址已經沒用。
- 同機其他系統帳號連得到 `127.0.0.1`，有 ssh 的人可以轉埠；權杖是唯一的防線。`Host` 要是 loopback 名稱（埠不限，ssh 轉埠用得到）。
- 能讓你的瀏覽器第二次打開這個網址的人（別的網站可以把分頁導到它）會用第二次兌換讓服務失效。這只是中斷，不洩漏資料，重新執行 `sampan web` 即可。
- 瀏覽器擴充套件讀得到網頁；agent 操作你已登入的瀏覽器分頁，拿到的就是你拿到的。
- `--as` 是你自己說的；伺服器分不出瀏覽器前面是誰。
- 沒重開的 `sampan web` 用的是啟動它那一版的規則；設定頁會同時顯示兩個版本。

每個回應都帶 `Content-Security-Policy`（`script-src 'self'`、`frame-ancestors 'none'`）、`X-Frame-Options`、`nosniff`、`no-store`、
`no-referrer`；所有文字用 `textContent` 放進頁面；沒有 cookie。

## 開發：用真的 Chrome 檢查前端

`python3 scripts/web_smoke.py [輸出目錄]`：用暫存的設定與 state 起一個私有伺服器（假 session、假派工），再各用一個一次性的無頭 Chrome
（自己的設定目錄與 `127.0.0.1` 除錯埠，結束就刪）逐頁截圖：總覽、session 詳情（含「顯示最後畫面」）、派工、單筆派工、找不到的 session、
設定與診斷、權杖第二次兌換、錯誤權杖。任何頁面出現錯誤橫幅、console 錯誤或例外就失敗。需要 Chrome 和 node 22 以上（`CHROME=<路徑>` 可指定
瀏覽器），沒有就略過；不在單元測試裡。單元測試裡的 `tests/test_webapp_render.py` 用 node 的假 DOM 跑同樣的頁面，不需要 Chrome。
