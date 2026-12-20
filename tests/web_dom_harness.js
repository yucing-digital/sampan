// Runs src/sampan/webstatic/app.js against a minimal fake DOM and canned API answers (stdin: {"routes":[{hash, api:{path:{status,json}}}]}).
// The fake DOM is as strict as a browser where it counts: appendChild refuses anything that is not a node.
"use strict";
const fs = require("fs");
const vm = require("vm");

class Node {
  constructor() { this.children = []; this.parent = null; }
  get firstChild() { return this.children[0] || null; }
  appendChild(c) {
    if (!(c instanceof Node)) throw new TypeError("Failed to execute 'appendChild' on 'Node': parameter 1 is not of type 'Node'.");
    this.children.push(c); c.parent = this; return c;
  }
  removeChild(c) { this.children.splice(this.children.indexOf(c), 1); return c; }
  get text() { return this.children.map((c) => c.text).join(" "); }
}
class Text extends Node {
  constructor(t) { super(); this.data = t; }
  get text() { return this.data; }
}
class El extends Node {
  constructor(tag) { super(); this.tag = tag; this.attrs = {}; this.className = ""; this.hidden = false; this.listeners = {}; }
  set textContent(t) { this.children = []; if (t) this.appendChild(new Text(String(t))); }
  get textContent() { return this.text; }
  setAttribute(k, v) { this.attrs[k] = String(v); if (k === "hidden") this.hidden = true; }
  getAttribute(k) { return k in this.attrs ? this.attrs[k] : null; }
  removeAttribute(k) { delete this.attrs[k]; }
  addEventListener(k, f) { this.listeners[k] = f; }
}
function walk(n, f) { f(n); n.children.forEach((c) => walk(c, f)); }

async function run(route) {
  const ids = {};
  ["banner", "root", "where", "logout"].forEach((i) => { ids[i] = new El("x"); });
  ids.banner.hidden = true;
  const asked = [];
  const doc = {
    createElement: (t) => new El(t), createTextNode: (t) => new Text(t),
    getElementById: (i) => ids[i], querySelectorAll: () => [],
  };
  const store = { "sampan-web-key": "k" };
  const ctx = {
    document: doc, console,
    window: { addEventListener() {} },
    location: { hash: route.hash, pathname: "/" },
    history: { replaceState() {} },
    sessionStorage: { getItem: (k) => store[k] || null, setItem() {}, removeItem() {} },
    setTimeout: () => 0, clearTimeout() {},
    encodeURIComponent, decodeURIComponent, Promise, Object, Array, String, Math, JSON, Error,
    fetch: (path) => {
      asked.push(path);
      const a = route.api[path];
      if (!a) return Promise.reject(new Error("no canned answer for " + path));
      return Promise.resolve({ status: a.status, json: () => Promise.resolve(JSON.parse(JSON.stringify(a.json))) });
    },
  };
  vm.runInNewContext(fs.readFileSync(route.script, "utf8"), ctx);
  for (let i = 0; i < 20; i++) await new Promise((r) => setImmediate(r));
  const tags = {};
  walk(ids.root, (n) => { if (n instanceof El) tags[n.tag] = (tags[n.tag] || 0) + 1; });
  return { hash: route.hash, asked, banner: { hidden: ids.banner.hidden, text: ids.banner.text, cls: ids.banner.className },
    where: ids.where.text, text: ids.root.text, tags };
}

(async () => {
  const input = JSON.parse(fs.readFileSync(0, "utf8"));
  const out = [];
  for (const r of input.routes) out.push(await run({ ...r, script: input.script }));
  process.stdout.write(JSON.stringify(out));
})();
