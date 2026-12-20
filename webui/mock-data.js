// 假資料：只用 alice、bob、box1、box2、/home/alice/…。畫面上的時間以 NOW 為基準。
window.MOCK = (() => {
  const NOW = new Date("2026-12-09T15:30:00+08:00");
  const ago = (min) => new Date(NOW - min * 60000).toISOString();

  const machine = { id: "m-7c1e", name: "box1", owner: "alice", version: "0.34.0", latest: "0.35.0" };

  const accounts = [
    { name: "alice-main", kind: "claude", running: 5, five_h: 42, week: 18, read_at: ago(3), statusline: true },
    { name: "alice-team", kind: "claude", running: 3, five_h: 86, week: 61, reset_at: "17:20", read_at: ago(2), statusline: true, warn: true },
    { name: "alice-codex", kind: "codex", running: 1, five_h: 12, week: 33, read_at: ago(5), statusline: null },
    { name: "spare", kind: "claude", running: 0, five_h: 100, week: 74, reset_at: "16:05", read_at: ago(40), statusline: false, full: true },
  ];

  const resources = {
    light: "yellow", compress: 39, swap_gb: 3.6, load: 3.6, running: 9, limit: 16,
    note: "壓縮偏高，但沒有在寫出 swap；新開照常可以。",
  };

  // light: 執行中 / 等人 / 待看 / 閒置 / null（已停止、retired、異常不亮燈）
  const sessions = [
    { id: "a1f3c9e2", name: "shop-pm", alias: "商店 PM", folder: "客戶/甲", agent: "claude", profile: "alice-main", model: "opus",
      cwd: "/home/alice/Projects/shop", state: "running", activity: "busy", light: "執行中", last: ago(0.2), ctx: 182, ctxWarn: false,
      lastLine: "好，我先把結帳流程的三個問題列出來，再派給 shop-dev。", inboxPending: 0 },
    { id: "b72d0e41", name: "shop-dev", alias: "", folder: "客戶/甲", agent: "claude", profile: "alice-main", model: "sonnet",
      cwd: "/home/alice/Projects/shop", state: "running", activity: "waiting", light: "等人", last: ago(4), ctx: 96,
      waitingFor: "permission", prompt: "Bash：npm run test -- --runInBand\n允許這次執行嗎？ 1 是　2 是，且不再問　3 否",
      lastLine: "測試要跑大約兩分鐘，需要你允許執行。", inboxPending: 1 },
    { id: "c0e9a7b3", name: "shop-docs", alias: "", folder: "客戶/甲", agent: "claude", profile: "alice-team", model: "",
      cwd: "/home/alice/Projects/shop/docs", state: "running", activity: "idle", light: "待看", last: ago(12), ctx: 264, ctxWarn: true,
      lastLine: "說明文件第 3 章改好了，請看 docs/checkout.md。", inboxPending: 0 },
    { id: "d4b81f05", name: "shop-qa", alias: "", folder: "客戶/甲/測試", agent: "codex", profile: "alice-codex", model: "",
      cwd: "/home/alice/Projects/shop", state: "running", activity: "idle", light: "閒置", last: ago(55), ctx: 71, ctxWindow: 272,
      lastLine: "全部 214 個測試通過。", inboxPending: 0 },
    { id: "e5c2a8d6", name: "garden-api", alias: "花園 API", folder: "客戶/乙", agent: "claude", profile: "alice-team", model: "sonnet[1m]",
      cwd: "/home/alice/Projects/garden/api", state: "running", activity: "idle", light: "閒置", last: ago(80), ctx: 140,
      lastLine: "部署腳本已更新，等你決定什麼時候上線。", inboxPending: 0 },
    { id: "f61be7a0", name: "garden-ui", alias: "", folder: "客戶/乙", agent: "claude", profile: "alice-team", model: "",
      cwd: "/home/alice/Projects/garden/ui", state: "stopped", activity: null, light: null, last: ago(60 * 26), ctx: 58,
      lastLine: "登入頁的深色模式做好了。", inboxPending: 0 },
    { id: "07a3d4c8", name: "notes", alias: "筆記整理", folder: "", agent: "claude", profile: "alice-main", model: "haiku",
      cwd: "/home/alice/notes", state: "running", activity: "idle", light: "待看", last: ago(7), ctx: 33,
      lastLine: "今天的會議重點整理好了，共 6 點。", inboxPending: 2 },
    { id: "18e4f0b9", name: "watch", alias: "值班", folder: "", agent: "claude", profile: "alice-main", model: "haiku",
      cwd: "/home/alice/ops", state: "running", activity: "busy", light: "執行中", last: ago(0.5), ctx: 12,
      lastLine: "box2 的備份正在跑，目前 63%。", inboxPending: 0 },
    { id: "29c5a1e3", name: "blog", alias: "", folder: "", agent: "claude", profile: "spare", model: "",
      cwd: "/home/alice/Projects/blog", state: "stopped", activity: null, light: null, last: ago(60 * 24 * 5), ctx: 210,
      lastLine: "文章草稿存在 drafts/winter.md。", inboxPending: 0 },
    { id: "3ad6b2f4", name: "old-migrate", alias: "", folder: "", agent: "claude", profile: "alice-main", model: "",
      cwd: "/home/alice/Projects/shop", state: "retired", activity: null, light: null, last: ago(60 * 24 * 21), ctx: 301,
      lastLine: "資料搬移完成。", inboxPending: 0 },
    { id: "4be7c305", name: "scratch", alias: "", folder: "", agent: "claude", profile: "alice-team", model: "",
      cwd: "/home/alice", state: "abnormal", abnormal: "等待信任確認", activity: null, light: null, last: ago(3), ctx: null,
      lastLine: "", inboxPending: 0 },
    { id: "6d09e527", name: "console", alias: "主控台", folder: "", agent: "claude", profile: "alice-main", model: "haiku",
      cwd: "/home/alice", state: "running", activity: "idle", light: "閒置", last: ago(20), ctx: 18, sampanHere: true,
      lastLine: "（這個 tmux session 的另一個 pane 正在跑 sampan web）", inboxPending: 0 },
    { id: "5cf8d416", name: "bob-helper", alias: "", folder: "", agent: "claude", profile: "bob-main", model: "",
      cwd: "/home/bob/tools", state: "running", activity: "idle", light: "閒置", last: ago(30), ctx: 45,
      lastLine: "工具清單更新好了。", inboxPending: 0, owner: "bob" },
  ];

  // 終端機畫面快照（唯讀）
  const screens = {
    "shop-dev": [
      "● 我會先跑整套測試，確認結帳流程的修正沒有弄壞別的地方。",
      "",
      "╭──────────────────────────────────────────────────────────╮",
      "│ Bash command                                             │",
      "│                                                          │",
      "│   npm run test -- --runInBand                            │",
      "│   Run the full test suite                                │",
      "│                                                          │",
      "│ Do you want to proceed?                                  │",
      "│ ❯ 1. Yes                                                 │",
      "│   2. Yes, and don't ask again for npm run test commands  │",
      "│   3. No, and tell Claude what to do differently (esc)    │",
      "╰──────────────────────────────────────────────────────────╯",
    ],
    default: [
      "● 好，我先把結帳流程的三個問題列出來，再派給 shop-dev。",
      "",
      "  1. 優惠碼在購物車清空後沒有失效",
      "  2. 運費在切換地址時沒有重算",
      "  3. 付款失敗頁的返回按鈕回到首頁",
      "",
      "✻ Thinking… (12s · esc to interrupt)",
      "",
      "────────────────────────────────────────────────────────────",
      "> ",
      "────────────────────────────────────────────────────────────",
      "  ⏵⏵ accept edits on · shop-pm · ctx 182k",
    ],
  };

  // 派工：state = queued / rung / taken / replied / failed / cancelled / unanswered
  const dispatches = [
    { id: "9c41", from: "shop-pm", to: "shop-dev", status: "taken", created: ago(18),
      message: "請修三個結帳問題：優惠碼失效、運費重算、付款失敗頁返回。修完跑整套測試再回報。", replies: [] },
    { id: "7f3a", from: "網頁", to: "shop-docs", status: "replied", created: ago(40),
      message: "把結帳流程的說明更新到第 3 章，用一般人看得懂的話。",
      replies: [{ at: ago(12), how: "reply", text: "第 3 章改好了：docs/checkout.md。改了三段，把「session」都換成「工作視窗」。" }] },
    { id: "b50e", from: "終端機", to: "notes", status: "rung", created: ago(6),
      message: "把今天下午兩場會議的重點合成一份。", replies: [] },
    { id: "2d77", from: "garden-api", to: "garden-ui", status: "failed", created: ago(95),
      message: "API 的登入回傳多了 expires_at 欄位，請前端顯示到期時間。", reason: "對方沒在執行（已停止）", replies: [] },
    { id: "e018", from: "網頁", to: "watch", status: "queued", created: ago(1),
      message: "備份做完後檢查 box2 的磁碟剩多少。", reason: "對方正在忙", replies: [] },
    { id: "51ab", from: "shop-pm", to: "shop-qa", status: "replied", created: ago(130),
      message: "跑一次完整回歸測試。", replies: [{ at: ago(55), how: "paste", text: "全部 214 個測試通過，花了 6 分 12 秒。" }] },
    { id: "0c9d", from: "終端機", to: "blog", status: "cancelled", created: ago(60 * 30),
      message: "把冬季文章改成三段。", reason: "寄件者已取消", replies: [] },
  ];

  const channels = [
    { name: "team", paused: false, created: ago(60 * 24 * 3), members: [
        { session: "shop-pm", profile: "alice-main", state: "ok", sent24h: 14 },
        { session: "bob-helper", profile: "bob-main", state: "ok", sent24h: 6 },
        { session: "notes", profile: "alice-main", state: "paused", reason: "換了 profile，要重新同意", sent24h: 0 },
      ], queued: 1, limit: { perHour: 30, perDay: 100, channelDay: 200 }, used: { channelDay: 20 } },
    { name: "garden", paused: true, created: ago(60 * 24 * 9), members: [
        { session: "garden-api", profile: "alice-team", state: "paused", reason: "頻道暫停中", sent24h: 0 },
        { session: "garden-ui", profile: "alice-team", state: "paused", reason: "頻道暫停中", sent24h: 0 },
      ], queued: 3, limit: { perHour: 30, perDay: 100, channelDay: 200 }, used: { channelDay: 0 } },
  ];

  const doctor = [
    { level: "ok", title: "sampan 0.34.0", detail: "有新版 0.35.0。", fix: "sampan update" },
    { level: "ok", title: "tmux 讀得到", detail: "12 個 session 登記在表上，9 個正在跑。" },
    { level: "warn", title: "alice-team 的額度快用完", detail: "5h 用了 86%，17:20 重置。", fix: "換到其他帳號：在 session 上用終端機按 P" },
    { level: "warn", title: "scratch 停在「信任這個資料夾？」", detail: "這個問題要你自己回答，sampan 不會代按。", fix: "sampan 畫面裡移到 scratch，按 Enter 進去回答" },
    { level: "info", title: "spare 帳號沒裝狀態列", detail: "所以看不到它的即時額度，數字是 40 分鐘前的。", fix: "sampan statusline install --profile spare" },
    { level: "ok", title: "Codex 常駐服務在執行", detail: "每 30 秒讀一次狀態與額度。" },
    { level: "warn", title: "Claude Code 2.1.341 比查證過的新", detail: "畫面判斷可能失效；認不得時 sampan 不會亂按鍵。", fix: "先 sampan update，還是不行就回報版本" },
    { level: "ok", title: "自動存檔正常", detail: "上次存檔 3 分鐘前。" },
  ];

  const plugins = [
    { name: "notes-kit", versions: { "alice-main": "2.4.1", "alice-team": "2.4.1", spare: "2.3.0" }, latest: "2.4.1" },
    { name: "superpowers", versions: { "alice-main": "5.1.0", "alice-team": "5.1.0", spare: "—" }, latest: "5.1.0" },
    { name: "frontend-design", versions: { "alice-main": "1.1.1", "alice-team": "—", spare: "—" }, latest: "1.1.1" },
  ];

  return { NOW, machine, accounts, resources, sessions, screens, dispatches, channels, doctor, plugins };
})();
