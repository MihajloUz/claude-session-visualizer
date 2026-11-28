// State-machine checks for web/app.js with a stub DOM and fake clock. Optional: needs node.
// Run: node tests/test_app.js   (or via python3 -m unittest, which skips without node)
const fs = require("fs"), vm = require("vm"), assert = require("assert");
function mkEl() { const e = { dataset: {}, style: { setProperty() {} }, children: {}, _text: "", innerHTML: "",
  querySelector(sel) { return this.children[sel] || (this.children[sel] = mkEl()); }, remove() { this.removed = true; },
  appendChild() {}, set textContent(v) { this._text = v; }, get textContent() { return this._text; } }; return e; }
let T = Date.parse("2026-11-28T12:00:00Z"); const timers = [];
const listeners = {}; let es;
const ctx = { console, Date: class extends Date { static now() { return T; } static parse(s) { return Date.parse(s); } },
  setTimeout(fn, ms) { timers.push({ at: T + ms, fn }); return timers.length; }, clearTimeout() {}, setInterval() {},
  fetch: () => Promise.resolve({ ok: true, text: () => Promise.resolve("<svg/>"), json: () => Promise.resolve({}) }),
  document: { getElementById: () => mkEl(), createElement: () => mkEl() },
  EventSource: function () { es = this; this.addEventListener = (n, f) => (listeners[n] = f); } };
vm.createContext(ctx);
vm.runInContext(fs.readFileSync(require("path").join(__dirname, "..", "web", "app.js"), "utf8") + "\nthis.sessions = sessions;", ctx);
const iso = (t) => new Date(t).toISOString();
const send = (o) => es.onmessage({ data: JSON.stringify({ ts: iso(T), session: "s1", ...o }) });
const st = () => ctx.sessions.get("s1");
const advance = (ms) => { T += ms; for (const t of timers.splice(0)) if (t.at <= T) t.fn(); else timers.push(t); };
setTimeout(() => {
  es.onopen(); listeners.ready();
  send({ event: "SessionStart" }); advance(2100);
  assert.equal(st().state, "idle");
  send({ event: "PreToolUse", tool: "bash", tool_name: "Bash", target: "echo", role: "intern" });
  assert.equal(st().role, "plain"); assert.equal(st().el.querySelector(".label").textContent, "intern");
  assert.equal(st().el.dataset.role, "plain");
  send({ event: "PreToolUse", tool: "bash", role: "coder" });
  assert.equal(st().el.dataset.role, "coder");
  send({ event: "PostToolUse", tool: "bash" });            // no role field: sticky
  assert.equal(st().role, "coder");
  send({ event: "PostToolUse", tool: "bash", role: "../x" }); // invalid word ignored
  assert.equal(st().role, "coder"); assert.equal(st().state, "thinking");
  send({ event: "Notification", ntype: "idle_prompt" });   // not an ask
  assert.equal(st().state, "thinking");
  send({ event: "Notification", ntype: "permission_prompt" });
  assert.equal(st().state, "asking");
  advance(60 * 60 * 1000); vm.runInContext("tick()", ctx);
  assert.equal(st().state, "asking", "asking never sleeps");
  send({ event: "Stop" }); assert.equal(st().state, "waiting");
  send({ event: "Notification" });                          // no ntype while waiting: ignored
  assert.equal(st().state, "waiting");
  send({ event: "UserPromptSubmit" }); send({ event: "Notification" });
  assert.equal(st().state, "asking", "no ntype mid-turn -> asking");
  send({ event: "UserPromptSubmit" });
  advance(3 * 60 * 1000 + 1000); vm.runInContext("tick()", ctx);
  assert.equal(st().state, "idle", "thinking -> idle after 3 min");
  advance(8 * 60 * 1000); vm.runInContext("tick()", ctx);
  assert.equal(st().state, "sleeping");
  send({ event: "Notification", ntype: "idle_prompt" });
  assert.equal(st().state, "sleeping", "ignored notification doesn't wake");
  // asking removed after 2h
  send({ event: "UserPromptSubmit" }); send({ event: "Notification", ntype: "elicitation_dialog" });
  advance(2 * 60 * 60 * 1000 + 1000); vm.runInContext("tick()", ctx);
  assert.equal(st(), undefined, "asking > 2h removed");
  // edit bubble without target
  assert.equal(vm.runInContext('toolBubble("edit","Edit","")', ctx), "editing");
  console.log("app.js state checks: all passed");
}, 0);
