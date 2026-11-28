// State-machine checks for web/app.js with a stub DOM and fake clock. Optional: needs node.
// Run: node tests/test_app.js   (or via python3 -m unittest, which skips without node)
const fs = require("fs"), vm = require("vm"), assert = require("assert");
function mkEl() { const e = { dataset: {}, style: { setProperty() {}, removeProperty() {} }, children: {}, _text: "", innerHTML: "",
  querySelector(sel) { return this.children[sel] || (this.children[sel] = mkEl()); }, remove() { this.removed = true; },
  appendChild() {}, set textContent(v) { this._text = v; }, get textContent() { return this._text; } }; return e; }
let T = Date.parse("2026-11-28T12:00:00Z"); const timers = [];
const listeners = {}; let es;
const ctx = { console, Date: class extends Date { static now() { return T; } static parse(s) { return Date.parse(s); } },
  setTimeout(fn, ms) { timers.push({ at: T + ms, fn }); return timers.length; }, clearTimeout() {}, setInterval() {},
  fetch: () => Promise.resolve({ ok: true, text: () => Promise.resolve("<svg/>"), json: () => Promise.resolve({}) }),
  document: { title: "", getElementById: (() => { const els = {}; return (id) => els[id] || (els[id] = mkEl()); })(), createElement: () => mkEl() },
  getComputedStyle: (el) => ({ getPropertyValue: (k) => (k === "--home-x" ? String(el._hx ?? 50) : k === "--home-y" ? "75" : "") }),
  EventSource: function () { es = this; this.addEventListener = (n, f) => (listeners[n] = f); } };
vm.createContext(ctx);
vm.runInContext(fs.readFileSync(require("path").join(__dirname, "..", "web", "app.js"), "utf8") + "\nthis.sessions = sessions;", ctx);
const iso = (t) => new Date(t).toISOString();
const send = (o) => es.onmessage({ data: JSON.stringify({ ts: iso(T), session: "s1", ...o }) });
const sendAs = (sid, o) => es.onmessage({ data: JSON.stringify({ ts: iso(T), session: sid, ...o }) });
const S = (id) => ctx.sessions.get(id);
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
  // coordinator is a known role (not plain)
  sendAs("k", { event: "SessionStart", role: "coordinator" }); advance(2100);
  assert.equal(S("k").el.dataset.role, "coordinator");
  // ---- folder tags + title ----
  const where = (id) => S(id).el.querySelector(".where");
  sendAs("f1", { event: "SessionStart", cwd: "/home/u/proj-a" }); advance(2100);
  assert.equal(ctx.document.title.startsWith("Claw'd Studio"), true);
  sendAs("f2", { event: "PreToolUse", tool: "read", cwd: "/home/u/proj-b/" });
  advance(2100);
  assert.equal(where("f1").hidden, false); assert.equal(where("f2").textContent, "proj-b");
  assert.equal(ctx.document.getElementById("playfield").dataset.multi, "1");
  assert.ok(/\(\d+ working\)/.test(ctx.document.title), ctx.document.title);
  sendAs("f2", { event: "Notification", ntype: "permission_prompt" });
  assert.equal(ctx.document.title, "Claw'd Studio · ! needs you");
  sendAs("f2", { event: "SessionEnd" }); advance(2100);
  sendAs("f1", { event: "Stop" });
  // ---- chat ----
  sendAs("a", { event: "SessionStart", pid: 111, name: "proj-aa", role: "coder" });
  sendAs("b", { event: "SessionStart", pid: 222, name: "proj-bb", role: "reviewer" });
  advance(2100);
  S("a").el._hx = 20; S("b").el._hx = 60;
  sendAs("a", { event: "PreToolUse", tool: "chat", tool_name: "SendMessage", to: "222", say: "Review please", pid: 111 });
  assert.equal(S("a").el.dataset.chat, "talking"); assert.equal(S("b").el.dataset.chat, "listening");
  assert.equal(S("a").el.dataset.face, "right"); assert.equal(S("b").el.dataset.face, "left");
  assert.equal(S("a").el.querySelector(".bubble").textContent, "Review please");
  assert.ok(S("a").chatX < S("b").chatX && Math.abs((S("a").chatX + S("b").chatX) / 2 - 40) < 0.01);
  advance(8100);
  assert.equal(S("a").el.dataset.chat, undefined, "8s silence -> home");
  // reply by name within 20s: same spot, roles swapped
  sendAs("b", { event: "PreToolUse", tool: "chat", to: "proj-aa", say: "On it!" });
  assert.equal(S("b").el.dataset.chat, "talking"); assert.equal(S("a").el.dataset.chat, "listening");
  assert.equal(S("b").el.dataset.face, "left");
  advance(8100);
  // unknown recipient: never spawns, bubble at home
  const n = ctx.sessions.size;
  sendAs("a", { event: "PreToolUse", tool: "chat", to: "99999", say: "hello?" });
  assert.equal(ctx.sessions.size, n); assert.equal(S("a").el.dataset.chat, undefined);
  assert.equal(S("a").el.querySelector(".bubble").textContent, "hello?");
  // missing say
  advance(30000);
  sendAs("a", { event: "PreToolUse", tool: "chat", to: "222" });
  assert.equal(S("a").el.querySelector(".bubble").textContent, "💬");
  // pid reuse: latest line wins
  sendAs("c", { event: "SessionStart", pid: 222 }); advance(2100);
  advance(30000);
  sendAs("a", { event: "PreToolUse", tool: "chat", to: "222", say: "x" });
  assert.equal(S("c").el.dataset.chat, "listening");
  // recipient leaving -> meeting ends
  sendAs("c", { event: "SessionEnd" }); advance(2100);
  assert.equal(S("a").el.dataset.chat, undefined);
  // overlapping meetings: A->B, then A->C 4s later; B's timer must not yank A home
  advance(30000);
  sendAs("d", { event: "SessionStart", pid: 444, role: "tester" }); advance(2100);
  S("d").el._hx = 80;
  sendAs("a", { event: "PreToolUse", tool: "chat", to: "proj-bb", say: "one" });
  advance(4000);
  sendAs("a", { event: "PreToolUse", tool: "chat", to: "444", say: "two" });
  assert.equal(S("a").el.dataset.chat, "talking"); assert.equal(S("d").el.dataset.chat, "listening");
  advance(4500);   // meeting 1's timers fire
  assert.equal(S("b").el.dataset.chat, undefined, "B goes home");
  assert.equal(S("a").el.dataset.chat, "talking", "A stays in meeting 2");
  assert.equal(S("a").el.querySelector(".bubble").textContent, "two");
  advance(4000);
  assert.equal(S("a").el.dataset.chat, undefined); assert.equal(S("d").el.dataset.chat, undefined);
  console.log("app.js state checks: all passed");
}, 0);
