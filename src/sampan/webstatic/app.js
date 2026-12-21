"use strict";
// sampan web: every piece of text goes in with textContent (h() below); no markup is ever built from a string.
(function () {
  var KEY = "sampan-web-key";
  var timer = null;

  function h(tag, props) {
    var el = document.createElement(tag);
    var kids = Array.prototype.slice.call(arguments, 2);
    Object.keys(props || {}).forEach(function (k) {
      if (k === "class") el.className = props[k];
      else if (k === "text") el.textContent = props[k];
      else if (k.slice(0, 2) === "on") el.addEventListener(k.slice(2), props[k]);
      else el.setAttribute(k, props[k]);
    });
    (function add(list) {
      list.forEach(function (c) {
        if (c === null || c === undefined || c === false) return;
        if (Array.isArray(c)) { add(c); return; }
        el.appendChild(typeof c === "string" || typeof c === "number" ? document.createTextNode(String(c)) : c);
      });
    })(kids);
    return el;
  }
  function clear(el) { while (el.firstChild) el.removeChild(el.firstChild); }
  function banner(text, bad) {
    var b = document.getElementById("banner");
    b.hidden = !text; b.textContent = text || ""; b.className = "banner" + (bad ? " bad" : "");
  }

  function api(path) {
    return fetch(path, { headers: { "X-Sampan-Key": sessionStorage.getItem(KEY) || "" }, cache: "no-store" }).then(function (r) {
      if (r.status === 401 || r.status === 410) { sessionStorage.removeItem(KEY); throw new Error("login"); }
      return r.json().then(function (j) {
        if (j === null || typeof j !== "object" || Array.isArray(j)) j = { value: j };
        if (r.status >= 500 || (r.status === 200 && j.error)) throw new Error(j.error || ("HTTP " + r.status));
        j.__status = r.status; return j;
      });
    });
  }

  function redeem(token) {
    return fetch("/api/redeem", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ token: token }) })
      .then(function (r) {
        return r.json().then(function (j) {
          if (r.status === 200 && j.key) { sessionStorage.setItem(KEY, j.key); return true; }
          banner(r.status === 410 ? "這個網頁服務已經失效（網址被用過第二次）。請回終端機重新執行 sampan web。" : "網址的權杖不對。", true);
          return false;
        });
      });
  }

  function lampClass(l) { return { "執行中": "run", "等人": "wait", "待看": "seen" }[l] || ""; }
  function ctxText(c) {
    if (!c || c.tokens === null || c.tokens === undefined) return "-";
    return Math.round(c.tokens / 1000) + "k / " + Math.round(c.limit / 1000) + "k" + (c.warn ? " ⚠" : "");
  }
  var MCP = { stale: "跟安裝的版本不同（在該 session 輸入 /mcp、選 sampan、Reconnect）", none: "沒有 sampan 行程", unknown: "無法判斷" };

  function overview(root, filter) {
    return api("/api/overview").then(function (d) {
      clear(root);
      document.getElementById("where").textContent = (d.machine && d.machine.name) || "";
      if (d.warning) banner(d.warning, false); else banner("");
      if (d.web_version) { /* shown in settings */ }
      var chips = h("div", { class: "chips" });
      Object.keys(d.counts || {}).forEach(function (k) { chips.appendChild(h("span", { class: "chip" }, k + " " + d.counts[k])); });
      if (d.limits) chips.appendChild(h("span", { class: "chip" }, "執行中 " + d.limits.total + (d.limits.limit ? "/" + d.limits.limit : "") + "｜記憶體 " + d.limits.memory));
      var rows = (d.sessions || []).map(function (s) {
        var name = h("a", { href: "#/s/" + encodeURIComponent(s.name) }, s.name);
        return h("tr", { class: s.mine ? "" : "other" },
          h("td", {}, h("span", { class: "lamp " + lampClass(s.light) }), s.light || "-"),
          h("td", {}, name, s.alias ? " · " + s.alias : ""),
          h("td", {}, s.agent + " / " + s.profile),
          h("td", { class: "mono" }, s.cwd),
          h("td", {}, s.state_label),
          h("td", {}, ctxText(s.context)),
          h("td", {}, s.owner || ""),
          h("td", { class: s.mcp_state === "stale" ? "warn" : "muted" }, MCP[s.mcp_state] || ""));
      });
      root.appendChild(h("h1", {}, "總覽"));
      root.appendChild(chips);
      root.appendChild(h("table", {}, h("thead", {}, h("tr", {}, ["燈號", "名稱", "agent", "目錄", "狀態", "context", "owner", "sampan 行程"].map(function (t) { return h("th", {}, t); }))), h("tbody", {}, rows)));
    });
  }

  function kv(pairs) {
    var g = h("div", { class: "kv" });
    pairs.forEach(function (p) { g.appendChild(h("span", { class: "muted" }, p[0])); g.appendChild(h("span", {}, p[1] === null || p[1] === undefined ? "" : String(p[1]))); });
    return g;
  }

  function sessionPage(root, name) {
    return api("/api/session/" + encodeURIComponent(name)).then(function (d) {
      clear(root);
      if (d.__status === 404 || !d.session) { root.appendChild(h("p", {}, "沒有這個 session：" + name)); return; }
      var s = d.session;
      root.appendChild(h("p", {}, h("a", { href: "#/" }, "← 總覽")));
      root.appendChild(h("h1", {}, s.name + (s.alias ? " · " + s.alias : "")));
      root.appendChild(h("div", { class: "card" }, kv([
        ["燈號", s.light || "-"], ["狀態", s.state_label], ["agent", s.agent + " / " + s.profile], ["目錄", s.cwd], ["資料夾", s.folder],
        ["模型", s.model], ["context", ctxText(s.context) + "（上限來源：" + s.context.limit_from + "）"], ["owner", s.owner], ["上級", s.parent],
        ["wake", s.wake], ["未取走", s.inbox_pending], ["sampan 行程", MCP[s.mcp_state] || (s.mcp_state === "current" ? "最新" : "")]])));
      var box = h("div", {});
      if (s.mine && s.live === "running") {
        var pre = h("pre", { hidden: "hidden" });
        var btn = h("button", { type: "button", onclick: function () {
          api("/api/session/" + encodeURIComponent(s.name) + "/snapshot").then(function (r) {
            pre.hidden = false; pre.textContent = r.text !== undefined ? r.text : "（拿不到畫面：" + (r.error || "") + "）";
          });
        } }, "顯示最後畫面（可能含機密）");
        box.appendChild(h("h2", {}, "最後畫面")); box.appendChild(btn); box.appendChild(pre);
      } else {
        box.appendChild(h("h2", {}, "最後畫面"));
        box.appendChild(h("p", { class: "muted" }, s.mine ? "沒有在執行，沒有畫面。" : "這是別人（" + (s.owner || "其他") + "）的 session，不提供畫面。"));
      }
      root.appendChild(box);
      root.appendChild(h("h2", {}, "派工（最近 50 筆）"));
      root.appendChild(dispatchTable(d.dispatches || []));
    });
  }

  function dispatchTable(items) {
    return h("table", {}, h("thead", {}, h("tr", {}, ["編號", "從", "給", "狀態", "時間", "內容"].map(function (t) { return h("th", {}, t); }))),
      h("tbody", {}, items.map(function (x) {
        return h("tr", {}, h("td", { class: "mono" }, h("a", { href: "#/d/" + encodeURIComponent(x.id) }, x.id)), h("td", {}, x.from), h("td", {}, x.to),
          h("td", {}, x.status), h("td", { class: "mono" }, x.created), h("td", {}, x.text));
      })));
  }

  function dispatchesPage(root) {
    return api("/api/dispatches").then(function (d) {
      clear(root); root.appendChild(h("h1", {}, "派工（唯讀）"));
      if (d.warning) root.appendChild(h("p", { class: "warn" }, d.warning));
      root.appendChild(dispatchTable(d.dispatches || []));
    });
  }

  function dispatchOne(root, id) {
    return api("/api/dispatch/" + encodeURIComponent(id)).then(function (x) {
      clear(root); root.appendChild(h("p", {}, h("a", { href: "#/dispatches" }, "← 派工")));
      if (x.__status === 404) { root.appendChild(h("p", {}, "沒有這筆派工")); return; }
      root.appendChild(h("h1", {}, "派工 " + x.id));
      root.appendChild(h("div", { class: "card" }, kv([["從", x.from + (x.web ? "（網頁）" : "")], ["給", x.to], ["狀態", x.status], ["建立", x.created], ["送出", x.sent_at], ["完成", x.done_at], ["原因", x.reason]])));
      root.appendChild(h("h2", {}, "內容")); root.appendChild(h("pre", {}, x.text));
      root.appendChild(h("h2", {}, "回覆")); root.appendChild(h("pre", {}, x.reply || ""));
    });
  }

  function settingsPage(root) {
    return Promise.all([api("/api/settings"), api("/api/diagnostics")]).then(function (r) {
      var s = r[0], dg = r[1];
      clear(root); root.appendChild(h("h1", {}, "設定與診斷"));
      var v = s.version || {};
      root.appendChild(h("div", { class: "card" }, kv([["已安裝版本", v.installed], ["最新版本（快取）", v.latest], ["這個網頁服務啟動的版本", v.web_started + (v.web_is_old ? "（已經不是目前安裝的版本，請重新執行 sampan web）" : "")],
        ["ctx 模式 / 上限", (s.ctx || {}).mode + " / " + (s.ctx || {}).limit], ["tree", (s.tree || {}).mode]])));
      root.appendChild(h("h2", {}, "profile"));
      root.appendChild(h("table", {}, h("tbody", {}, (s.profiles || []).map(function (p) { return h("tr", {}, h("td", {}, p.name), h("td", {}, p.disabled ? "已停用" : ""), h("td", {}, p.owner)); }))));
      root.appendChild(h("h2", {}, "sampan 行程（跟安裝的版本不同的）"));
      var pr = s.processes || {};
      root.appendChild(pr.installed_known ? (pr.stale.length ? h("table", {}, h("tbody", {}, pr.stale.map(function (p) { return h("tr", {}, h("td", {}, p.command), h("td", {}, p.where || "（tmux 外）"), h("td", { class: "mono" }, p.pids.join(", "))); }))) : h("p", { class: "ok" }, "沒有")) : h("p", { class: "muted" }, "無法判斷（讀不到安裝時間）"));
      root.appendChild(h("h2", {}, "診斷"));
      root.appendChild(h("table", {}, h("tbody", {}, (dg.checks || []).map(function (c) {
        return h("tr", {}, h("td", { class: c.level === "ok" ? "ok" : c.level === "fail" ? "bad" : c.level === "warn" ? "warn" : "muted" }, { ok: "✅", info: "ℹ️", warn: "⚠️", fail: "❌" }[c.level] || ""), h("td", {}, c.title), h("td", { class: "muted" }, c.detail));
      }))));
    });
  }

  function route() {
    if (timer) { clearTimeout(timer); timer = null; }
    var root = document.getElementById("root");
    var parts = (location.hash || "#/").slice(2).split("/");
    var arg = parts[1] || "";
    try { arg = decodeURIComponent(arg); } catch (e) { arg = ""; }
    var page = parts[0] || "overview";
    document.querySelectorAll("#nav a").forEach(function (a) {
      var cur = a.getAttribute("data-p") === (page === "s" ? "overview" : page === "d" ? "dispatches" : page);
      if (cur) a.setAttribute("aria-current", "page"); else a.removeAttribute("aria-current");
    });
    var p = page === "s" ? sessionPage(root, arg) : page === "dispatches" ? dispatchesPage(root) : page === "d" ? dispatchOne(root, arg)
      : page === "settings" ? settingsPage(root) : overview(root);
    p.then(function () { if (page === "overview" || page === "") timer = setTimeout(route, 4000); })
      .catch(function (e) {
        if (e && e.message === "login") { clear(root); root.appendChild(h("p", {}, "請用 sampan web 印出的網址開啟（網址只能用一次；失效了就回終端機重新執行）。")); }
        else { banner("讀取失敗：" + (e && e.message), true); timer = setTimeout(route, 6000); }
      });
  }

  document.getElementById("logout").addEventListener("click", function () { sessionStorage.removeItem(KEY); location.hash = "#/"; location.reload(); });
  window.addEventListener("hashchange", route);

  var m = /(?:^|[#&])t=([^&]+)/.exec(location.hash || "");
  if (m) {
    history.replaceState(null, "", location.pathname + "#/");
    var tok = m[1];
    try { tok = decodeURIComponent(tok); } catch (e) { /* the token is url-safe: used as it is */ }
    redeem(tok).then(function (ok) { if (ok) route(); });
  } else { route(); }
})();
