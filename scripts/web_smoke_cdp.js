// Drives one headless Chrome over the DevTools Protocol (node 22+ has WebSocket): redeems the token once, visits every page of
// `sampan web`, saves a screenshot of each and fails on a console error, an exception or an error banner.
// Chrome is started on the page's address by the caller (a Page.navigate from DevTools to 127.0.0.1 never connects in Chrome 159
// headless, a command-line address does): this script attaches to that tab.
// usage: node web_smoke_cdp.js <devtools-port> <base-url> <out-dir> <session> <dispatch-id> <main|used|wrong>
"use strict";
const fs = require("fs");
const [port, base, out, sess, did, mode] = process.argv.slice(2);
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));

async function newTab() {
  let t;
  for (let i = 0; i < 50 && !t; i++) {
    try { t = (await (await fetch(`http://127.0.0.1:${port}/json/list`)).json()).find((x) => x.type === "page" && x.url.startsWith(base)); } catch (e) { /* Chrome is still starting */ }
    if (!t) await sleep(200);
  }
  if (!t) throw new Error("no tab on " + base);
  const ws = new WebSocket(t.webSocketDebuggerUrl);
  await new Promise((res, rej) => { ws.onopen = res; ws.onerror = rej; });
  let id = 0; const pending = {}; const problems = [];
  ws.onmessage = (m) => {
    const d = JSON.parse(m.data); if (process.env.CDP_DEBUG) console.log("<-", (d.method || ("id " + d.id)), JSON.stringify(d.result || d.params || "").slice(0, 100));
    if (d.id && pending[d.id]) { pending[d.id](d); delete pending[d.id]; return; }
    if (d.method === "Runtime.exceptionThrown") problems.push("exception: " + JSON.stringify(d.params.exceptionDetails.exception || d.params.exceptionDetails.text).slice(0, 300));
    if (d.method === "Runtime.consoleAPICalled" && d.params.type === "error") problems.push("console.error: " + d.params.args.map((a) => a.value || a.description).join(" "));
    if (d.method === "Log.entryAdded" && d.params.entry.level === "error" && d.params.entry.source !== "network") /* the 4xx answers a page is meant to get are not errors */ problems.push("log: " + d.params.entry.text + " " + (d.params.entry.url || ""));
  };
  const send = (method, params = {}) => new Promise((res, rej) => {
    const i = ++id; pending[i] = res; ws.send(JSON.stringify({ id: i, method, params }));
    setTimeout(() => { if (pending[i]) { delete pending[i]; rej(new Error("DevTools did not answer " + method)); } }, 20000);
  });
  await send("Page.bringToFront");  // a screenshot of a tab that was never brought to the front is not answered
  await send("Page.enable"); await send("Runtime.enable"); await send("Log.enable");
  const evalJs = async (expr) => (await send("Runtime.evaluate", { expression: expr, returnByValue: true })).result.result.value;
  return { send, evalJs, problems, close: async () => { ws.close(); } };
}

(async () => {
  fs.mkdirSync(out, { recursive: true });
  const fails = [];
  const shot = async (tab, name, expect) => {
    await sleep(1500);
    const r = await tab.send("Page.captureScreenshot", { format: "png" });
    fs.writeFileSync(`${out}/${name}.png`, Buffer.from(r.result.data, "base64"));
    const s = JSON.parse(await tab.evalJs(`JSON.stringify({banner: document.getElementById("banner").hidden ? "" : document.getElementById("banner").textContent, text: document.getElementById("root").innerText, rows: document.querySelectorAll("#root tr").length})`));
    const bad = [];
    if (expect.banner ? !s.banner.includes(expect.banner) : s.banner) bad.push("banner " + JSON.stringify(s.banner));
    if (expect.text && !s.text.includes(expect.text)) bad.push("missing text " + JSON.stringify(expect.text));
    if (expect.rows && s.rows < expect.rows) bad.push(`rows ${s.rows} < ${expect.rows}`);
    bad.push(...tab.problems.splice(0));
    console.log((bad.length ? "FAIL " : "ok   ") + name + (bad.length ? ": " + bad.join("; ") : ` (${s.rows} rows)`));
    if (bad.length) fails.push(name);
  };
  const go = async (tab, hash) => { await tab.evalJs(`location.hash = ${JSON.stringify(hash)}`); };

  const tab = await newTab();
  if (mode === "main") {
    await shot(tab, "1-overview", { text: "總覽", rows: 3 });
    await go(tab, `#/s/${sess}`); await shot(tab, "2-session", { text: "最後畫面", rows: 2 });
    const clicked = await tab.evalJs(`(function(){var b=document.querySelector("#root button"); if(!b) return false; b.click(); return true;})()`);
    if (clicked) { await sleep(1500); await shot(tab, "3-session-snapshot", { text: "line one" }); } else { console.log("FAIL 3-session-snapshot: no button"); fails.push("snapshot"); }
    await go(tab, "#/dispatches"); await shot(tab, "4-dispatches", { text: "派工", rows: 3 });
    await go(tab, `#/d/${did}`); await shot(tab, "5-dispatch", { text: "回覆" });
    await go(tab, "#/s/no-such-session"); await shot(tab, "6-no-session", { text: "沒有這個 session" });
    await go(tab, "#/settings"); await shot(tab, "7-settings", { text: "已安裝版本", rows: 3 });
  } else if (mode === "used") {
    await shot(tab, "8-token-used-twice", { banner: "失效" });
  } else {
    await shot(tab, "9-wrong-token", { banner: "權杖" });
  }
  await tab.close();
  // the browser's own 4xx console lines for the refused redeems are expected and not counted above (they are network logs, not page errors)
  process.exit(fails.length ? 1 : 0);
})().catch((e) => { console.error(e); process.exit(2); });
