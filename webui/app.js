// sampan 網頁介面（模擬）：純前端、假資料、hash 路由。所有動作只跳確認框和提示，不會真的做任何事。
(() => {
  const M = window.MOCK;
  const $root = document.getElementById("root");
  const $dlg = document.getElementById("dlg");

  const ui = {
    filter: "全部", query: "", collapsed: new Set(), selected: new Set(),
    openDispatch: null, dFilter: "全部",
  };

  // ---------- 小工具 ----------
  // 事件不寫在 HTML 裡：data-act 放動作名稱，data-args 放 JSON 參數，由下面一個 listener 分派。
  const act = (name, ...args) => `data-act="${name}" data-args="${esc(JSON.stringify(args))}"`;
  const esc = (s) => String(s ?? "").replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
  const ago = (iso) => {
    if (!iso) return "—";
    const m = Math.round((M.NOW - new Date(iso)) / 60000);
    if (m < 1) return "剛剛";
    if (m < 60) return `${m} 分鐘前`;
    if (m < 60 * 24) return `${Math.round(m / 60)} 小時前`;
    return `${Math.round(m / 1440)} 天前`;
  };
  const byName = (n) => M.sessions.find((s) => s.name === n);
  const lampOf = (s) => s.light || "off";
  const stateText = (s) => {
    if (s.state === "stopped") return "已停止";
    if (s.state === "retired") return "retired";
    if (s.state === "abnormal") return s.abnormal || "異常";
    return s.light || "執行中";
  };
  const ctxText = (s) => {
    if (s.ctx == null) return "—";
    const warn = s.ctxWarn || (s.agent === "claude" && s.ctx >= 250) || (s.ctxWindow && s.ctx / s.ctxWindow >= 0.8);
    return warn ? `<span class="ctxwarn" title="接回後第一次互動會整段重讀">⚠ ${s.ctx}k</span>` : `${s.ctx}k`;
  };
  const notMine = (s) => s.owner && s.owner !== M.machine.owner;
  const isBusy = (s) => s.state === "running" && (s.activity === "busy" || s.activity === "waiting");
  const waitingCount = () => M.sessions.filter((s) => s.light === "等人" || s.light === "待看").length + M.sessions.filter((s) => s.state === "abnormal").length;

  function toast(msg) {
    document.querySelector(".toast")?.remove();
    const t = document.createElement("div");
    t.className = "toast"; t.setAttribute("role", "status"); t.textContent = msg;
    document.body.appendChild(t);
    setTimeout(() => t.remove(), 3200);
  }

  // ---------- 主題 ----------
  const THEMES = ["auto", "light", "dark"];
  const THEME_LABEL = { auto: "跟著系統", light: "淺色", dark: "深色" };
  let theme = "auto";
  try { theme = localStorage.getItem("sampan-theme") || "auto"; } catch (_) {}
  const applyTheme = () => {
    if (theme === "auto") document.documentElement.removeAttribute("data-theme");
    else document.documentElement.setAttribute("data-theme", theme);
  };
  applyTheme();
  window.cycleTheme = () => {
    theme = THEMES[(THEMES.indexOf(theme) + 1) % THEMES.length];
    try { localStorage.setItem("sampan-theme", theme); } catch (_) {}
    applyTheme(); render();
  };

  // ---------- 確認框 ----------
  // opts: title, will[], skip[[name, why]], note, okText, danger, body(html), onOk
  function confirmBox(opts) {
    const will = (opts.will || []).map((w) => `<li>${esc(w)}</li>`).join("");
    const skip = (opts.skip || []).map(([n, why]) => `<li>${esc(n)}（${esc(why)}）</li>`).join("");
    $dlg.innerHTML = `
      <form method="dialog" class="dlg">
        <h2>${esc(opts.title)}</h2>
        ${opts.body || ""}
        ${will ? `<div class="sect"><b>將會</b><ul>${will}</ul></div>` : ""}
        ${skip ? `<div class="sect"><b>略過</b><ul>${skip}</ul></div>` : ""}
        ${opts.note ? `<div class="notice ${opts.danger ? "warn" : "info"}">${opts.note}</div>` : ""}
        <div class="foot">
          <button class="btn" value="cancel">取消</button>
          <button class="btn ${opts.danger ? "danger solid" : "primary"}" value="ok" ${opts.disabled ? "disabled" : ""}>${esc(opts.okText || "確定")}</button>
        </div>
      </form>`;
    $dlg.onclose = () => { if ($dlg.returnValue === "ok") opts.onOk?.(); };
    $dlg.returnValue = "";
    $dlg.showModal();
    $dlg.querySelector("button[value=cancel]").focus();
  }

  const done = (msg) => () => toast(`${msg}（模擬畫面，沒有真的做）`);

  // ---------- 動作 ----------
  const A = {};
  A.stop = (names) => {
    const ss = names.map(byName);
    const will = [], skip = [];
    for (const s of ss) {
      if (notMine(s)) skip.push([s.name, `${s.owner} 的 session`]);
      else if (s.state !== "running") skip.push([s.name, s.state === "stopped" ? "已經停了" : "沒在跑"]);
      else if (s.sampanHere) skip.push([s.name, "sampan web 自己在這裡跑，停掉會關掉網頁"]);
      else if (s.activity === "busy") skip.push([s.name, "正在忙"]);
      else will.push(`讓 ${s.name} 正常結束，關掉它的 tmux（對話保留，之後可以接回）`);
    }
    confirmBox({ title: names.length > 1 ? `停止 ${names.length} 個 session？` : `停止 ${names[0]}？`, will, skip,
      okText: "停止", danger: true, disabled: !will.length, onOk: done(`已停止 ${will.length} 個`) });
  };
  A.restart = (names) => {
    const ss = names.map(byName);
    const will = [], skip = [];
    for (const s of ss) {
      if (notMine(s)) skip.push([s.name, `${s.owner} 的 session`]);
      else if (s.state === "retired") skip.push([s.name, "retired"]);
      else if (s.sampanHere) skip.push([s.name, "sampan web 自己在這裡跑，重開會關掉網頁"]);
      else if (isBusy(s)) skip.push([s.name, s.activity === "waiting" ? "在等人" : "正在忙"]);
      else if (s.state === "stopped") will.push(`接回 ${s.name}（同一段對話）`);
      else if (s.state === "running") will.push(`重開 ${s.name}：停掉再接回同一段對話，context 會重讀`);
      else skip.push([s.name, "狀態異常"]);
    }
    confirmBox({ title: names.length > 1 ? `重開 ${names.length} 個 session？` : `重開 ${names[0]}？`, will, skip,
      note: M.resources.light === "red" ? "記憶體紅燈：本來停著的不會被接回。" : "", okText: "重開", disabled: !will.length,
      onOk: done(`已開始重開 ${will.length} 個，在背景進行`) });
  };
  A.resume = (name) => confirmBox({ title: `接回 ${name}？`, will: [`在原本的目錄、用原本的帳號接回同一段對話`, `多吃約 0.4–0.5 GB 記憶體`],
    note: `執行中 ${M.resources.running}／上限 ${M.resources.limit}。`, okText: "接回", onOk: done(`正在接回 ${name}`) });
  A.retire = (name) => {
    const s = byName(name);
    if (s.sampanHere && s.state === "running") return confirmBox({ title: `${name} 現在不能標成做完了`, body: `<p>sampan web 自己在這裡跑，標成做完了會先停掉它、把網頁關掉。請在終端機做。</p>`, okText: "知道了", disabled: true });
    if (isBusy(s)) return confirmBox({ title: `${name} 正在忙`, body: `<p>忙的 session 不能標成做完了。等它做完再來。</p>`, okText: "知道了", disabled: true });
    confirmBox({ title: `${name} 這件事做完了？`, will: [
      ...(s.state === "running" ? [`先停掉 ${name}（停成功才標記）`] : []),
      `標成 retired：之後不會被一次接回、也不收訊息`, `對話紀錄保留，要的話可以恢復`],
      okText: "標成做完了", danger: true, onOk: done(`${name} 已標成 retired`) });
  };
  A.activate = (name) => confirmBox({ title: `恢復 ${name}？`, will: [`取消 retired，回到「已停止」`, `不會自動接回`], okText: "恢復", onOk: done(`${name} 已恢復`) });
  A.alias = (name) => {
    const s = byName(name);
    confirmBox({ title: `改 ${name} 的別名`, body: `<label class="small muted">別名（給人看的名字，最長 50 字，可以有中文和空白）</label>
      <input id="alias-in" class="search" style="max-width:none;width:100%;margin-top:4px" value="${esc(s.alias)}" maxlength="50">`,
      will: [`登記表的別名改掉`, `下次啟動時才套用到 Claude 的名稱與 Remote Control`], okText: "儲存", onOk: done(`${name} 的別名已更新`) });
  };
  A.folder = (names) => {
    const folders = [...new Set(M.sessions.map((s) => s.folder).filter(Boolean))].sort();
    confirmBox({ title: `搬到資料夾`, body: `<label class="small muted">要搬去哪裡</label>
      <select class="search" style="max-width:none;width:100%;margin-top:4px">
        <option>（最外層）</option>${folders.map((f) => `<option>${esc(f)}</option>`).join("")}<option>新資料夾…</option></select>`,
      will: [`把 ${names.join("、")} 搬過去`, `只改畫面的分組，不會停掉或動到 session`], okText: "搬過去", onOk: done(`已搬好`) });
  };
  A.send = (names) => {
    const ss = names.map(byName);
    const one = ss.length === 1;
    $dlg.innerHTML = `
      <form method="dialog" class="dlg" id="send-form">
        <h2>${one ? `傳訊息給 ${esc(names[0])}` : `同一則訊息送給 ${ss.length} 個 session`}</h2>
        <textarea id="msg" placeholder="要它做什麼？（多行可以）"></textarea>
        <label class="check" id="raw-wrap" hidden><input type="checkbox" id="raw">
          <span>直接送，不加 sampan 的標頭。<br><span class="muted small">對方的 Claude 會把它當指令執行（例如 /compact）。只限一行、以 / 開頭。</span></span></label>
        <div class="foot"><button class="btn" value="cancel">取消</button><button class="btn primary" id="next" type="button">下一步：確認</button></div>
      </form>`;
    $dlg.returnValue = ""; $dlg.onclose = null; $dlg.showModal();
    const $msg = $dlg.querySelector("#msg"); $msg.focus();
    $msg.addEventListener("input", () => { $dlg.querySelector("#raw-wrap").hidden = !$msg.value.trim().startsWith("/"); });
    $dlg.querySelector("#next").onclick = () => {
      const text = $msg.value.trim();
      if (!text) { $msg.focus(); return; }
      const raw = $dlg.querySelector("#raw").checked && text.startsWith("/");
      const will = [], skip = [];
      for (const s of ss) {
        if (notMine(s)) skip.push([s.name, `${s.owner} 的 session`]);
        else if (s.state === "running" && !one && isBusy(s)) skip.push([s.name, "不是閒著，批次不排隊"]);
        else if (s.state === "running") will.push(one && isBusy(s) ? `送給 ${s.name}：它正在忙，先排隊，閒下來才送` : `送給 ${s.name}`);
        else if (s.state === "stopped") will.push(`${s.name} 已停止：先接回同一段對話，閒下來再送`);
        else skip.push([s.name, s.state === "retired" ? "retired 不收訊息" : "狀態異常"]);
      }
      const head = raw ? "" : "〔sampan 轉送｜來自 網頁｜派工 ····｜直接回覆文字即可，sampan 會帶回〕\n";
      $dlg.close();
      confirmBox({ title: "送出前確認", will, skip,
        body: `<div class="sect"><b>對方會看到</b><div class="preview">${esc(head + text)}</div></div>`,
        note: raw ? "直接送的訊息會被當成指令執行。" : "回覆會出現在「派工」和「收件匣」。",
        danger: raw, okText: "送出", disabled: !will.length, onOk: done(`已送出 ${will.length} 則，派工編號 e1c4`) });
    };
  };
  A.cancelDispatch = (id) => {
    const d = M.dispatches.find((x) => x.id === id);
    const queued = d.status === "queued" || d.status === "rung";
    confirmBox({ title: `取消派工 ${id}？`, will: queued ? [`從隊伍拿掉，不會送給 ${d.to}`] : [`不再等 ${d.to} 回覆`, `訊息已經送到了，收不回來`],
      okText: queued ? "取消派工" : "不再等回覆", danger: true, onOk: done(`派工 ${id} 已取消`) });
  };
  A.resend = (id) => {
    const d = M.dispatches.find((x) => x.id === id);
    confirmBox({ title: `重送派工 ${id}？`, will: [`放回隊伍，再送一次給 ${d.to}`, `編號和舊的回覆都留著`],
      note: byName(d.to)?.state === "stopped" ? `${d.to} 現在已停止，會一直排隊直到它被接回。` : "", okText: "重送", onOk: done(`派工 ${id} 已放回隊伍`) });
  };
  A.copy = (text) => { try { navigator.clipboard.writeText(text); toast("已複製，貼到終端機執行"); } catch (_) { toast("複製不了，請手動選取"); } };
  A.chPause = (ch, who) => confirmBox({ title: who ? `暫停 ${who}？` : `暫停頻道 ${ch}？`,
    will: who ? [`${who} 暫時收不到、也送不出 ${ch} 的訊息`, `恢復要你本人在終端機重新同意`] : [`所有成員一起暫停`, `排隊的訊息最多留 48 小時`, `恢復要你本人在終端機做，每個成員也要各自重新同意`],
    okText: "暫停", danger: true, onOk: done(`${who || ch} 已暫停`) });
  A.chLeave = (ch, who) => confirmBox({ title: `讓 ${who} 離開 ${ch}？`, will: [`${who} 不再是成員；要回來得重新加入（本人在終端機）`], okText: "離開", danger: true, onOk: done(`${who} 已離開 ${ch}`) });
  A.chRemove = (ch) => confirmBox({ title: `移除頻道 ${ch}？`, will: [`頻道和所有成員都移除`, `排隊中的訊息丟掉`], okText: "移除頻道", danger: true, onOk: done(`頻道 ${ch} 已移除`) });
  window.A = A;

  // ---------- 外框 ----------
  const NAV = [
    ["#/", "總覽", "home"], ["#/inbox", "收件匣", "inbox"], ["#/dispatches", "派工", "dispatches"],
    ["#/channels", "本機頻道", "channels"], ["#/settings", "設定與診斷", "settings"],
  ];
  function shell(active, title, content) {
    const r = M.resources;
    const wc = waitingCount();
    return `
    <div class="app">
      <nav class="rail" aria-label="主選單">
        <div class="brand">
          <svg width="30" height="30" viewBox="0 0 30 30" aria-hidden="true"><path d="M3 18h24l-4 6H7z" fill="var(--ink)"/><path d="M15 4v13M15 5l7 11h-7" fill="none" stroke="var(--ink)" stroke-width="1.8" stroke-linejoin="round"/><rect x="12.6" y="13.6" width="4.8" height="4.8" transform="rotate(45 15 16)" fill="var(--run)"/></svg>
          <div><b>sampan</b><span>${esc(M.machine.name)} · 本機</span></div>
        </div>
        ${NAV.map(([href, label, key]) => `<a href="${href}" ${active === key ? 'aria-current="page"' : ""}><span>${label}</span>${key === "inbox" && wc ? `<span class="count">${wc}</span>` : ""}</a>`).join("")}
        <div class="foot">只在這台機器（127.0.0.1）<br>v${esc(M.machine.version)}</div>
      </nav>
      <div class="main">
        <header class="topbar">
          <span class="where">${esc(title)}</span>
          <span class="mockflag">模擬畫面・假資料</span>
          <span class="spacer"></span>
          <span class="res" title="${esc(r.note)}">
            <span class="memlamp ${r.light}"></span><span>記憶體</span>
            <span class="hide-narrow">壓縮 <b>${r.compress}%</b></span>
            <span class="hide-narrow">swap <b>${r.swap_gb}G</b></span>
            <span class="hide-narrow">負載 <b>${r.load}</b></span>
            <span>執行中 <b class="${r.running > r.limit ? "over" : ""}">${r.running}/${r.limit}${r.running > r.limit ? "!" : ""}</b></span>
          </span>
          <button class="iconbtn" ${act("cycleTheme")} title="切換淺色／深色">${THEME_LABEL[theme]}</button>
        </header>
        <main class="page">${content}</main>
      </div>
    </div>`;
  }

  // ---------- 總覽 ----------
  const FILTERS = ["全部", "等人", "執行中", "閒置", "已停止", "異常"];
  function matchFilter(s, f) {
    switch (f) {
      case "全部": return true;
      case "等人": return s.light === "等人" || s.light === "待看";
      case "執行中": return s.light === "執行中";
      case "閒置": return s.state === "running" && s.activity === "idle";
      case "已停止": return s.state === "stopped";
      case "異常": return s.state === "abnormal";
    }
  }
  function visibleSessions() {
    const q = ui.query.toLowerCase();
    return M.sessions.filter((s) => (ui.filter === "全部" || s.state !== "retired") && matchFilter(s, ui.filter)
      && (!q || s.name.toLowerCase().includes(q) || s.alias.toLowerCase().includes(q)));
  }

  function sessionRow(s, depth) {
    const checked = ui.selected.has(s.name);
    return `<div class="row ${s.state === "retired" ? "retired" : ""}" ${act("go", "#/s/" + encodeURIComponent(s.name))}>
      <input type="checkbox" aria-label="勾選 ${esc(s.name)}" ${checked ? "checked" : ""} ${act("toggleSel", s.name)}>
      <span class="lamp ${lampOf(s)}" title="${esc(stateText(s))}"></span>
      <span class="name" style="padding-left:${depth * 16}px">${esc(s.name)}${s.alias ? ` <small>${esc(s.alias)}</small>` : ""}</span>
      <span class="c-profile small muted">${esc(s.agent === "codex" ? "codex" : s.profile)}</span>
      <span class="cwd c-cwd">${esc(s.cwd)}</span>
      <span class="num">${ctxText(s)}</span>
      <span class="c-model small muted">${esc(s.model || "-")}</span>
      <span class="state c-last">${s.light ? `<span class="small">${esc(stateText(s))}</span>` : `<span class="muted small">${esc(stateText(s))}</span>`}<br><span class="muted small">${ago(s.last)}</span></span>
    </div>`;
  }

  function buildTree(list) {
    const root = { name: "", path: "", kids: new Map(), sessions: [] };
    for (const s of list) {
      let node = root;
      if (s.folder) for (const part of s.folder.split("/")) {
        const path = node.path ? `${node.path}/${part}` : part;
        if (!node.kids.has(part)) node.kids.set(part, { name: part, path, kids: new Map(), sessions: [] });
        node = node.kids.get(part);
      }
      node.sessions.push(s);
    }
    return root;
  }
  const allIn = (node) => [...node.sessions, ...[...node.kids.values()].flatMap(allIn)];
  function renderNode(node, depth) {
    let html = "";
    for (const kid of [...node.kids.values()].sort((a, b) => a.name.localeCompare(b.name))) {
      const all = allIn(kid);
      const w = all.filter((s) => s.light === "等人" || s.light === "待看").length;
      const r = all.filter((s) => s.light === "執行中").length;
      const closed = ui.collapsed.has(kid.path) && !ui.query;
      html += `<div class="folder" role="button" tabindex="0" aria-expanded="${!closed}" ${act("toggleFolder", kid.path)} style="padding-left:${14 + depth * 16}px">
        <span class="caret">${closed ? "▸" : "▾"}</span><b>${esc(kid.name)}</b><span class="muted small">(${all.length})</span>
        <span class="tally">${w ? `<span class="w">${w} 等人</span>` : ""}${r ? `<span class="r">${r} 執行中</span>` : ""}</span></div>`;
      if (!closed) html += renderNode(kid, depth + 1);
    }
    html += node.sessions.sort((a, b) => a.name.localeCompare(b.name)).map((s) => sessionRow(s, depth)).join("");
    return html;
  }

  function pageOverview() {
    const list = visibleSessions();
    const count = (f) => M.sessions.filter((s) => s.state !== "retired" && matchFilter(s, f)).length;
    const harbor = ["等人", "執行中", "閒置", "已停止", "異常"].map((f) => {
      const lamp = { 等人: "等人", 執行中: "執行中", 閒置: "閒置", 已停止: "off", 異常: "off" }[f];
      const hint = { 等人: "要你回答或還沒看", 執行中: "正在回答", 閒置: "做完了、閒著", 已停止: "對話保留著", 異常: "要你去看一下" }[f];
      return `<button aria-pressed="${ui.filter === f}" ${act("setFilter", f)}><span class="lamp ${lamp}"></span><span class="n">${count(f)}</span><span class="l">${f}<br>${hint}</span></button>`;
    }).join("");
    const accts = M.accounts.map((a) => {
      const worst = Math.max(a.five_h, a.week);
      const head = a.full ? `⛔ 5h 已用完（${a.reset_at} 重置）・週 ${a.week}%` : a.warn ? `⚠ 5h ${a.five_h}%（${a.reset_at} 重置）・週 ${a.week}%` : `5h ${a.five_h}%・週 ${a.week}%`;
      return `<div class="acct ${a.full ? "full" : a.warn ? "warn" : ""}"><b>${esc(a.name)}</b> <span class="muted">${a.running} 個執行中</span><br>${head}
        <span class="muted">（${ago(a.read_at)}）</span><div class="bar"><i style="width:${worst}%"></i></div></div>`;
    }).join("");
    const sel = [...ui.selected];
    return shell("home", "總覽", `
      <h1>這台機器上的 session</h1>
      <div class="harbor" role="group" aria-label="依狀態篩選">${harbor}</div>
      <div class="accounts">${accts}</div>
      <div class="toolbar">
        <input class="search" type="search" placeholder="搜尋名稱或別名" value="${esc(ui.query)}" data-input="setQuery" aria-label="搜尋">
        <div class="chips">${FILTERS.map((f) => `<button class="chip" aria-pressed="${ui.filter === f}" ${act("setFilter", f)}>${f}</button>`).join("")}</div>
        <span class="muted small">${list.length} 個</span>
      </div>
      <div class="list" id="list">
        <div class="row head"><span></span><span></span><span>名稱</span><span class="c-profile">帳號</span><span class="c-cwd">目錄</span><span class="num">context</span><span class="c-model">模型</span><span class="c-last">狀態／最後活動</span></div>
        ${list.length ? renderNode(buildTree(list), 0) : `<div class="row" style="cursor:default"><span></span><span></span><span class="muted">沒有符合的 session。換個篩選，或清掉搜尋。</span></div>`}
      </div>
      ${sel.length ? `<div class="selbar"><b>已勾 ${sel.length} 個</b><span class="spacer" style="flex:1"></span>
        <button class="btn" ${act("send", sel)}>傳訊息</button>
        <button class="btn" ${act("restart", sel)}>重開</button>
        <button class="btn" ${act("stop", sel)}>停止</button>
        <button class="btn" ${act("folder", sel)}>搬資料夾</button>
        <button class="btn" ${act("clearSel")}>取消勾選</button></div>` : ""}
    `);
  }
  window.setFilter = (f) => { ui.filter = ui.filter === f && f !== "全部" ? "全部" : f; render(); };
  window.setQuery = (q) => { ui.query = q; render(); const el = document.querySelector(".search"); el.focus(); el.setSelectionRange(q.length, q.length); };
  window.toggleFolder = (p) => { ui.collapsed.has(p) ? ui.collapsed.delete(p) : ui.collapsed.add(p); render(); };
  window.toggleSel = (n) => { ui.selected.has(n) ? ui.selected.delete(n) : ui.selected.add(n); render(); };
  window.clearSel = () => { ui.selected.clear(); render(); };

  // ---------- session 詳情 ----------
  function pageSession(name) {
    const s = byName(name);
    if (!s) return shell("home", "找不到", `<h1>沒有叫「${esc(name)}」的 session</h1><p><a href="#/">回總覽</a></p>`);
    const n = JSON.stringify([s.name]);
    const busy = isBusy(s);
    let actions = "";
    if (s.state === "running") actions = `
      <button class="btn primary" ${act("send", [s.name])}>傳訊息</button>
      <button class="btn" ${act("restart", [s.name])} ${busy ? 'disabled title="正在忙或在等人，先不要重開"' : s.sampanHere ? 'disabled title="sampan web 自己在這裡跑"' : ""}>重開</button>
      <button class="btn danger" ${act("stop", [s.name])} ${s.activity === "busy" ? 'disabled title="正在忙"' : s.sampanHere ? 'disabled title="sampan web 自己在這裡跑"' : ""}>停止</button>
      <button class="btn danger" ${act("retire", s.name)}>這件事做完了</button>`;
    else if (s.state === "stopped") actions = `
      <button class="btn primary" ${act("resume", s.name)}>接回</button>
      <button class="btn" ${act("send", [s.name])}>接回後傳訊息</button>
      <button class="btn danger" ${act("retire", s.name)}>這件事做完了</button>`;
    else if (s.state === "retired") actions = `<button class="btn" ${act("activate", s.name)}>恢復</button>`;
    if (s.owner && s.owner !== M.machine.owner) actions = "";
    const othersNote = s.owner && s.owner !== M.machine.owner
      ? `<div class="notice info">這是 ${esc(s.owner)} 的 session，只能看、不能操作。</div>` : "";
    const myD = M.dispatches.filter((d) => d.to === s.name || d.from === s.name);
    const screen = M.screens[s.name] || M.screens.default;
    const approval = s.waitingFor === "permission" ? `
      <div class="approval" role="alert"><span class="lamp 等人"></span><div>
        <h3>${esc(s.name)} 在等你本人核准</h3>
        <pre class="mono">${esc(s.prompt)}</pre>
        <div class="small">核准只能你自己做：回到終端機（<span class="mono">sampan</span> 畫面移到這一列按 Enter），或用手機的 Remote Control。<b>這個網頁不會代你按。</b></div>
        <div class="copy"><code>tmux attach -t ${esc(s.name)}</code><button class="btn" ${act("copy", `tmux attach -t ${s.name}`)}>複製</button></div>
      </div></div>` : "";
    const abnormal = s.state === "abnormal" ? `
      <div class="approval" role="alert"><span class="lamp 等人"></span><div>
        <h3>${esc(s.name)} 停在「${esc(s.abnormal)}」</h3>
        <div class="small">這個問題要你自己在終端機回答，sampan 不會代按。</div>
        <div class="copy"><code>tmux attach -t ${esc(s.name)}</code><button class="btn" ${act("copy", `tmux attach -t ${s.name}`)}>複製</button></div>
      </div></div>` : "";
    return shell("home", s.name, `
      <div class="crumbs"><a href="#/">總覽</a>${s.folder ? ` / ${esc(s.folder)}` : ""}</div>
      <div class="detail-head"><span class="lamp ${lampOf(s)}"></span><h1>${esc(s.name)}</h1>${s.alias ? `<span class="muted">${esc(s.alias)}</span>` : ""}
        <span class="tag">${esc(stateText(s))}</span></div>
      ${approval}${abnormal}
      <div class="grid2">
        <div>
          <div class="card">
            <dl class="kv">
              <dt>狀態</dt><dd>${esc(stateText(s))}${s.activity ? ` <span class="muted small">（${esc(s.activity)}）</span>` : ""}</dd>
              <dt>最後活動</dt><dd>${ago(s.last)}</dd>
              <dt>目錄</dt><dd class="mono">${esc(s.cwd)}</dd>
              <dt>帳號</dt><dd>${esc(s.agent)} · ${esc(s.profile)}</dd>
              <dt>模型</dt><dd>${esc(s.model || "跟帳號預設")}</dd>
              <dt>context</dt><dd>${ctxText(s)}${s.ctx >= 250 ? `<div class="small muted">接回後第一次互動會整段重讀</div>` : ""}</dd>
              <dt>對話 id</dt><dd class="mono">${esc(s.id)}</dd>
              <dt>資料夾</dt><dd>${esc(s.folder || "（最外層）")}</dd>
              <dt>別名</dt><dd>${esc(s.alias || "（沒設）")}</dd>
              ${s.inboxPending ? `<dt>待取訊息</dt><dd>${s.inboxPending} 則還沒取走</dd>` : ""}
            </dl>
            ${s.lastLine ? `<p class="quote">${esc(s.lastLine)}</p>` : ""}
          </div>
          <div class="card">
            <h3>能做的事</h3>
            ${othersNote}<div class="btns">${actions || (othersNote ? "" : `<span class="muted small">先在終端機處理上面的問題。</span>`)}</div>
            ${othersNote ? "" : `<div class="btns" style="margin-top:8px">
              <button class="btn" ${act("alias", s.name)}>改別名</button>
              <button class="btn" ${act("folder", [s.name])}>搬資料夾</button>
            </div>`}
            <p class="small muted" style="margin:10px 0 0">換帳號、換目錄、從登記表移除：請在終端機的 sampan 畫面做（P、m、X）。</p>
          </div>
        </div>
        <div>
          <div class="term-head"><h3 style="margin:0">最後畫面</h3><span class="small muted">${s.state === "running" ? "唯讀，每 2 秒更新；要打字請用「傳訊息」或回終端機" : "沒在跑，沒有畫面"}</span></div>
          <div class="term" aria-label="終端機畫面快照（唯讀）">${s.state === "running" ? esc(screen.join("\n")) : ""}</div>
          <div class="section-title"><h2 style="margin:0">派工</h2><a href="#/dispatches" class="small">全部派工</a></div>
          ${myD.length ? dispatchList(myD) : `<p class="muted">還沒有和它有關的派工。</p>`}
        </div>
      </div>`);
  }

  // ---------- 派工 ----------
  const D_LABEL = { queued: "排隊中", rung: "已按門鈴", taken: "已取走", replied: "已回覆", failed: "失敗", cancelled: "已取消", unanswered: "已取走沒回覆" };
  const D_OPEN = ["queued", "rung", "taken"];
  function dispatchList(list) {
    return `<div class="dlist">
      <div class="drow head"><span>編號</span><span>從</span><span></span><span>給</span><span>狀態</span><span class="c-time">建立</span></div>
      ${list.map((d) => {
        const open = ui.openDispatch === d.id;
        const acts = [
          D_OPEN.includes(d.status) ? `<button class="btn danger" ${act("cancelDispatch", d.id)}>${d.status === "taken" ? "不再等回覆" : "取消"}</button>` : "",
          ["failed", "cancelled", "replied"].includes(d.status) ? `<button class="btn" ${act("resend", d.id)}>重送</button>` : "",
        ].join("");
        return `<div class="drow" role="button" tabindex="0" aria-expanded="${open}" ${act("openD", d.id)}>
          <span class="mono">${d.id}</span><span>${esc(d.from)}</span><span class="muted">→</span><span>${esc(d.to)}</span>
          <span><span class="tag ${d.status}">${D_LABEL[d.status]}</span></span><span class="c-time small muted">${ago(d.created)}</span></div>
          ${open ? `<div class="dbody">
            <p>${esc(d.message)}</p>
            ${d.reason ? `<p class="small muted">原因：${esc(d.reason)}</p>` : ""}
            ${d.replies.map((r) => `<div class="reply"><div class="small muted">回覆・${ago(r.at)}</div>${esc(r.text)}</div>`).join("")}
            ${!d.replies.length && D_OPEN.includes(d.status) ? `<p class="small muted">還在等 ${esc(d.to)} 回覆。</p>` : ""}
            ${acts ? `<div class="btns" style="margin-top:10px">${acts}</div>` : ""}
          </div>` : ""}`;
      }).join("")}
    </div>`;
  }
  window.openD = (id) => { ui.openDispatch = ui.openDispatch === id ? null : id; render(); };
  function pageDispatches() {
    const F = { 全部: () => true, 未結案: (d) => D_OPEN.includes(d.status), 失敗: (d) => d.status === "failed", 已回覆: (d) => d.status === "replied" };
    const list = M.dispatches.filter(F[ui.dFilter]);
    return shell("dispatches", "派工", `
      <h1>派工</h1>
      <p class="muted">誰送了什麼給誰、對方回了什麼。新的在上面。</p>
      <div class="toolbar"><div class="chips">${Object.keys(F).map((f) => `<button class="chip" aria-pressed="${ui.dFilter === f}" ${act("setDF", f)}>${f}（${M.dispatches.filter(F[f]).length}）</button>`).join("")}</div></div>
      ${list.length ? dispatchList(list) : `<p class="muted">這一類沒有派工。</p>`}`);
  }
  window.setDF = (f) => { ui.dFilter = f; render(); };

  // ---------- 收件匣 ----------
  function pageInbox() {
    const approvals = M.sessions.filter((s) => s.waitingFor === "permission" || s.state === "abnormal");
    const unseen = M.sessions.filter((s) => s.light === "待看");
    const mine = M.dispatches.filter((d) => d.from === "網頁" || d.from === "終端機");
    const failed = M.dispatches.filter((d) => d.status === "failed");
    const pending = M.sessions.filter((s) => s.inboxPending);
    const item = (lamp, title, body, acts) => `<div class="item"><span class="lamp ${lamp}"></span><div class="body"><b>${title}</b><div class="small muted">${body}</div></div><div class="act">${acts || ""}</div></div>`;
    const go = (n) => `<a class="btn" href="#/s/${encodeURIComponent(n)}">打開</a>`;
    return shell("inbox", "收件匣", `
      <h1>等你處理的事</h1>
      <p class="muted">需要你本人回答的、做完還沒看的、你送出的派工有了結果的。</p>
      <div class="section-title"><h2>要你本人回答（${approvals.length}）</h2></div>
      <div class="stack">${approvals.map((s) => item("等人", esc(s.name) + (s.state === "abnormal" ? `：${esc(s.abnormal)}` : "：在等你核准"),
        s.state === "abnormal" ? "要在終端機回答，網頁不代按。" : esc(s.prompt.split("\n")[0]) + "・要在終端機或 Remote Control 核准，網頁不代按。", go(s.name))).join("") || `<p class="muted">沒有。</p>`}</div>
      <div class="section-title"><h2>做完了、你還沒看（${unseen.length}）</h2></div>
      <div class="stack">${unseen.map((s) => item("待看", esc(s.name), `${ago(s.last)}・${esc(s.lastLine)}`, go(s.name))).join("")}</div>
      <div class="section-title"><h2>你送出的派工</h2><a class="small" href="#/dispatches">全部派工</a></div>
      <div class="stack">${mine.map((d) => item(d.status === "replied" ? "閒置" : "off", `${d.id} → ${esc(d.to)}：${D_LABEL[d.status]}`,
        d.replies.length ? esc(d.replies.at(-1).text) : esc(d.reason || d.message))).join("")}</div>
      <div class="section-title"><h2>失敗的派工（${failed.length}）</h2></div>
      <div class="stack">${failed.map((d) => item("off", `${d.id}：${esc(d.from)} → ${esc(d.to)}`, `原因：${esc(d.reason)}`,
        `<button class="btn" ${act("resend", d.id)}>重送</button>`)).join("")}</div>
      <div class="section-title"><h2>還沒被取走的訊息</h2></div>
      <div class="stack">${pending.map((s) => item(lampOf(s), `${esc(s.name)}：${s.inboxPending} 則`, "已按門鈴，等它取信。", go(s.name))).join("")}</div>`);
  }

  // ---------- 本機頻道 ----------
  function pageChannels() {
    const cards = M.channels.map((c) => `
      <div class="card">
        <div class="section-title" style="margin-top:0"><h2 style="margin:0">${esc(c.name)} ${c.paused ? `<span class="tag taken">整個頻道暫停中</span>` : ""}</h2>
          <div class="btns">${c.paused ? "" : `<button class="btn danger" ${act("chPause", c.name)}>暫停頻道</button>`}<button class="btn danger" ${act("chRemove", c.name)}>移除頻道</button></div></div>
        <div style="overflow-x:auto"><table class="t" style="min-width:560px"><thead><tr><th>成員</th><th>帳號</th><th>狀態</th><th>24 小時送出</th><th></th></tr></thead><tbody>
        ${c.members.map((m) => `<tr><td><a href="#/s/${encodeURIComponent(m.session)}">${esc(m.session)}</a></td><td>${esc(m.profile)}</td>
          <td>${m.state === "ok" ? "正常" : `暫停<div class="small muted">${esc(m.reason)}</div>`}</td><td>${m.sent24h}</td>
          <td><div class="btns">${m.state === "ok" ? `<button class="btn" ${act("chPause", c.name, m.session)}>暫停</button>` : ""}<button class="btn danger" ${act("chLeave", c.name, m.session)}>離開</button></div>
          ${m.state !== "ok" && !c.paused ? `<div class="copy"><code>sampan local-channel join ${esc(c.name)} ${esc(m.session)} --resume</code><button class="btn" ${act("copy", `sampan local-channel join ${c.name} ${m.session} --resume`)}>複製</button></div>` : ""}</td></tr>`).join("")}
        </tbody></table></div>
        <p class="small muted">排隊中的訊息 ${c.queued} 則・頻道今天用了 ${c.used.channelDay}／${c.limit.channelDay} 則</p>
        ${c.paused ? `<div class="notice warn">要恢復，請本人在終端機執行（每個成員之後也要各自重新同意）：<div class="copy"><code>sampan local-channel resume ${esc(c.name)}</code><button class="btn" ${act("copy", `sampan local-channel resume ${c.name}`)}>複製</button></div></div>` : ""}
      </div>`).join("");
    return shell("channels", "本機頻道", `
      <h1>本機頻道</h1>
      <p class="muted">同一台機器上的 session 互相傳訊，不用每則核准。接上的成員可以把文字送進彼此的 session。</p>
      <div class="notice info">建立頻道、加入、恢復只能你本人在終端機做，網頁只能暫停、離開、移除（這些只會縮小信任範圍）。
        <div class="copy"><code>sampan local-channel create &lt;名稱&gt;</code><button class="btn" ${act("copy", `sampan local-channel create `)}>複製</button></div></div>
      <div style="margin-top:16px">${cards}</div>`);
  }

  // ---------- 設定與診斷 ----------
  function pageSettings() {
    const r = M.resources;
    const ico = { ok: "✅", warn: "⚠️", info: "ℹ️" };
    const profiles = M.accounts.filter((a) => a.kind === "claude").map((a) => a.name);
    return shell("settings", "設定與診斷", `
      <h1>設定與診斷</h1>
      <div class="grid2">
        <div>
          <div class="card"><h2>版本</h2>
            <p style="margin:0">目前 v${esc(M.machine.version)}，<b>有新版 v${esc(M.machine.latest)}</b>。</p>
            <p class="small muted">更新會重開 sampan，請在終端機執行：</p>
            <div class="copy"><code>sampan update</code><button class="btn" ${act("copy", `sampan update`)}>複製</button></div></div>
          <div class="card"><h2>記憶體與數量</h2>
            <dl class="kv"><dt>記憶體燈</dt><dd><span class="memlamp ${r.light}"></span> ${{ green: "綠：正常", yellow: "黃：偏高", red: "紅：新開會被擋" }[r.light]}</dd>
              <dt>說明</dt><dd>${esc(r.note)}</dd><dt>壓縮</dt><dd>${r.compress}%</dd><dt>swap</dt><dd>${r.swap_gb} GB</dd><dt>負載</dt><dd>${r.load}</dd>
              <dt>執行中</dt><dd>${r.running}／${r.limit}（上限依這台機器的記憶體推算）</dd></dl>
            <p class="small muted" style="margin-bottom:0">sampan 從不代你停 session；太多時會建議可以先停哪幾個。</p></div>
          <div class="card"><h2>這個網頁</h2>
            <dl class="kv"><dt>只聽</dt><dd class="mono">127.0.0.1:8765</dd><dt>權杖</dt><dd>這次啟動的一次性權杖有效・關掉 <span class="mono">sampan web</span> 就失效</dd></dl>
            <p class="small"><a href="#/locked">看看沒有權杖時的畫面</a></p></div>
        </div>
        <div>
          <div class="card"><h2>診斷</h2>
            ${M.doctor.map((d) => `<div class="doc"><span class="ico">${ico[d.level]}</span><div><b>${esc(d.title)}</b><div class="small muted">${esc(d.detail)}</div>
              ${d.fix ? `<div class="small">建議：<span class="mono">${esc(d.fix)}</span></div>` : ""}</div></div>`).join("")}</div>
        </div>
      </div>
      <div class="section-title"><h2>帳號</h2></div>
      <div class="card" style="overflow-x:auto"><table class="t"><thead><tr><th>帳號</th><th>類型</th><th>執行中</th><th>5h</th><th>週</th><th>額度讀自</th></tr></thead><tbody>
        ${M.accounts.map((a) => `<tr><td>${esc(a.name)}</td><td>${a.kind}</td><td>${a.running}</td><td>${a.full ? "⛔ " : a.warn ? "⚠ " : ""}${a.five_h}%</td><td>${a.week}%</td>
          <td class="small">${a.statusline === null ? "Codex 紀錄" : a.statusline ? `狀態列・${ago(a.read_at)}` : `<span class="muted">沒裝狀態列・${ago(a.read_at)}</span>`}</td></tr>`).join("")}
      </tbody></table><p class="small muted" style="margin-bottom:0">新增、改名、停用帳號請在終端機的 sampan 畫面按 o。</p></div>
      <div class="section-title"><h2>plugin（唯讀）</h2></div>
      <div class="card" style="overflow-x:auto"><table class="t"><thead><tr><th>plugin</th>${profiles.map((p) => `<th>${esc(p)}</th>`).join("")}<th>最新</th></tr></thead><tbody>
        ${M.plugins.map((p) => `<tr><td>${esc(p.name)}</td>${profiles.map((pr) => { const v = p.versions[pr] || "—"; return `<td>${v !== "—" && v !== p.latest ? `<b style="color:var(--wait)">${v}</b>` : esc(v)}</td>`; }).join("")}<td>${esc(p.latest)}</td></tr>`).join("")}
      </tbody></table><p class="small muted" style="margin-bottom:0">安裝、更新、移除請在終端機的 sampan 畫面按 p。</p></div>`);
  }

  function pageLocked() {
    return `<div class="locked"><div class="card">
      <h1 style="margin-bottom:10px">請用終端機印出的網址打開</h1>
      <p>這個網頁能操作你的 session，所以每次啟動都會產生一個新的一次性網址。沒有它就不能看、也不能操作。</p>
      <ol class="small"><li>在終端機執行 <span class="mono">sampan web</span></li><li>點它印出的網址（只在這台機器有效）</li><li>關掉 <span class="mono">sampan web</span> 後，網址就失效</li></ol>
      <div class="copy"><code>sampan web</code><button class="btn" ${act("copy", `sampan web`)}>複製</button></div>
      <p class="small muted" style="margin-bottom:0">模擬畫面：<a href="#/">回總覽</a></p>
    </div></div>`;
  }

  // ---------- 路由 ----------
  function render() {
    const h = decodeURIComponent(location.hash.slice(1) || "/");
    let html;
    if (h.startsWith("/s/")) html = pageSession(h.slice(3));
    else html = ({ "/": pageOverview, "/dispatches": pageDispatches, "/inbox": pageInbox, "/channels": pageChannels, "/settings": pageSettings, "/locked": pageLocked }[h] || pageOverview)();
    $root.innerHTML = html;
  }
  window.addEventListener("hashchange", () => { ui.openDispatch = null; render(); window.scrollTo(0, 0); });
  const H = () => ({ ...A, go: (h) => { location.hash = h; }, toggleSel, toggleFolder, setFilter, clearSel, openD, setDF, cycleTheme });
  document.addEventListener("click", (e) => {
    const el = e.target.closest?.("[data-act]");
    if (!el) return;
    const fn = H()[el.dataset.act];
    if (fn) fn(...JSON.parse(el.dataset.args || "[]"));
  });
  document.addEventListener("input", (e) => { if (e.target.dataset?.input === "setQuery") setQuery(e.target.value); });
  document.addEventListener("keydown", (e) => {
    const t = e.target;
    if ((e.key === "Enter" || e.key === " ") && t.matches?.(".folder, .drow[role=button]")) { e.preventDefault(); t.click(); }
  });
  render();
})();
