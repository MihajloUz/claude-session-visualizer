// Runs tests/vectors/*.json against web/app.js (the same vectors tests/test_tui_model.py runs against
// agentviz/tui/model.py), so the two state machines can't drift. Needs node; stub DOM + fake clock.
"use strict";
const fs = require("fs"), path = require("path"), vm = require("vm"), assert = require("assert");
const ROOT = path.join(__dirname, "..");
const APP = fs.readFileSync(path.join(ROOT, "web", "app.js"), "utf8");
let SNAPS = null;     // record mode (tests/test_parity_fuzz.py): `{snap:true}` steps dump every session

function mkEl() {
  const e = { dataset: {}, hidden: true, style: { p: {}, setProperty(k, v) { this.p[k] = v; }, removeProperty(k) { delete this.p[k]; } },
    children: {}, _text: "", querySelector(sel) { return this.children[sel] || (this.children[sel] = mkEl()); },
    remove() {}, appendChild() {}, set textContent(v) { this._text = v; }, get textContent() { return this._text; },
    set innerHTML(v) {}, get innerHTML() { return ""; } };
  return e;
}

function runVector(vec) {
  let T = Date.parse(vec.start);
  let timers = [], seq = 0;
  const homes = vec.homes || {};
  const listeners = {}; let es;
  const ctx = {
    console, Promise,
    Date: class extends Date { static now() { return T; } static parse(s) { return Date.parse(s); } },
    setTimeout(fn, ms) { const id = ++seq; timers.push({ at: T + (ms || 0), seq: id, fn }); return id; },
    clearTimeout(id) { timers = timers.filter((t) => t.seq !== id); }, setInterval() {},
    getComputedStyle(el) {
      const h = homes[el.dataset.session] || [50, 75];
      return { getPropertyValue: (k) => ({ "--home-x": String(h[0]), "--home-y": String(h[1]) })[k] || "" };
    },
    fetch: () => Promise.resolve({ ok: true, text: () => Promise.resolve("<svg/>"), json: () => Promise.resolve({}) }),
    document: { title: "", getElementById: (() => { const m = {}; return (id) => m[id] || (m[id] = mkEl()); })(), createElement: () => mkEl() },
    EventSource: function () { es = this; this.addEventListener = (n, f) => (listeners[n] = f); },
  };
  vm.createContext(ctx);
  vm.runInContext(APP + "\nthis.__sessions = sessions;", ctx);
  const fire = () => {
    for (;;) {
      const due = timers.filter((t) => t.at <= T).sort((a, b) => a.at - b.at || a.seq - b.seq);
      if (!due.length) return;
      const t = due[0];
      timers = timers.filter((x) => x !== t);
      t.fn();
    }
  };
  return new Promise((resolve) => setImmediate(() => {   // let the SVG preload resolve and connect()
    fire();
    es.onopen();
    vec.steps.forEach((step, i) => {
      const where = `${vec.name} step ${i}`;
      if (step.ready) listeners.ready();
      else if (step.ev) {
        const ev = Object.assign({}, step.ev);
        if (!ev.ts) ev.ts = new Date(T - (step.ago_ms || 0)).toISOString();
        es.onmessage({ data: JSON.stringify(ev) });
      } else if (step.advance !== undefined) { T += step.advance; fire(); }
      else if (step.tick) vm.runInContext("tick()", ctx);
      else if (step.snap) {
        const out = {};
        for (const [sid, s] of ctx.__sessions) out[sid] = { state: s.state, role: s.el.dataset.role,
          label: s.el.querySelector(".label").textContent, slot: s.slot, chat: s.el.dataset.chat || null,
          face: s.el.dataset.face || null, text: s.el.querySelector(".bubble").textContent,
          tool: s.tool === undefined ? null : s.tool, fail: !!s.fail, chat_x: s.chatX === undefined ? null : s.chatX };
        SNAPS.push(out);
      } else if (step.expect) {
        for (const [sid, want] of Object.entries(step.expect)) {
          if (sid === "_count") { assert.equal(ctx.__sessions.size, want, where); continue; }
          const s = ctx.__sessions.get(sid);
          if (want === null) { assert.equal(s, undefined, `${where}: ${sid} should be gone`); continue; }
          assert.ok(s, `${where}: ${sid} missing`);
          const got = { state: s.state, role: s.el.dataset.role, label: s.el.querySelector(".label").textContent,
            slot: s.slot, chat: s.el.dataset.chat || null, face: s.el.dataset.face || null,
            text: s.el.querySelector(".bubble").textContent, tool: s.tool === undefined ? null : s.tool,
            fail: !!s.fail, chat_x: s.chatX === undefined ? null : s.chatX };
          for (const [k, v] of Object.entries(want)) assert.deepStrictEqual(got[k], v, `${where}: ${sid}.${k}`);
        }
      }
    });
    resolve();
  }));
}

(async () => {
  if (process.argv[2]) {          // record mode: a JSON list of vectors in, a list of snapshot lists out
    const out = [];
    for (const vec of JSON.parse(fs.readFileSync(process.argv[2], "utf8"))) {
      SNAPS = [];
      await runVector(vec);
      out.push(SNAPS);
    }
    process.stdout.write(JSON.stringify(out));
    return;
  }
  const dir = path.join(__dirname, "vectors");
  const files = fs.readdirSync(dir).filter((f) => f.endsWith(".json")).sort();
  for (const f of files) await runVector(JSON.parse(fs.readFileSync(path.join(dir, f), "utf8")));
  console.log(`vectors: ${files.length} passed against web/app.js`);
})().catch((e) => { console.error(e.message); process.exit(1); });
