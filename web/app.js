// Agent Activity Visualizer: SSE -> per-session state machine -> mascot DOM.
// Contract: docs/design.md (v2). The designer owns style.css and the SVGs.
"use strict";

// Known roles get their own mascot + home; any other (or no) role renders as "plain" (spec v3).
const KNOWN_ROLES = ["coder", "reviewer", "designer", "joker", "planner", "tester", "debugger",
                     "researcher", "docs", "security", "devops", "coordinator"];
const ROLE_WORD = /^[a-z][a-z0-9-]{1,20}$/;      // same rule as log.py
const ASK_NTYPES = new Set(["permission_prompt", "elicitation_dialog"]);
const TOOLS = ["read", "edit", "bash", "web", "agent", "chat", "other"];
const NAME_RE = /^[A-Za-z0-9._-]{1,64}$/;
const ARRIVE_MS = 2000, LEAVE_MS = 2000, FAIL_MS = 2000, PUFF_MS = 1500;
const LOST_POST_MS = 5 * 60 * 1000;    // working with no event: assume a lost PostToolUse
const THINK_IDLE_MS = 3 * 60 * 1000;   // thinking with no event: an Esc interrupt may not fire Stop
const SLEEP_MS = 10 * 60 * 1000;
const GONE_MS = 2 * 60 * 60 * 1000;   // sleeping or asking for > 2h: dead session
const CHAT_SHOW_MS = 8000;    // silence after which both crabs scuttle home
const CHAT_REPLY_MS = 20000;  // a reply within this re-forms the meeting at the same spot, roles swapped
const CHAT_GAP = 4;           // half-distance between the two crabs at the meeting point (% of playfield)
const QUIP_EVERY_MS = 45000, QUIP_SHOW_MS = 6000, REACT_GAP_MS = 8000;

const STATE_BUBBLE = { thinking: "hmm…", asking: "needs you!", waiting: "your turn", leaving: "bye!" };

const field = document.getElementById("playfield");
const statusEl = document.getElementById("status");
const sessions = new Map();   // session id -> session
const svgCache = new Map();   // role -> Promise<string>
const byPid = new Map();      // Claude Code pid -> session id (latest logged line wins; pids get reused)
const byName = new Map();     // session name -> session id (latest wins)
const meetings = new Map();   // "idA|idB" (sorted) -> { a, b, spot, lastMsg, startedAt }
let replaying = true;         // true until the server's `ready` event
let quips = {};
let lastReact = 0;

// ---------- helpers ----------
const now = () => Date.now();
const base = (p) => (p || "").split("/").filter(Boolean).pop() || p || "";
const pick = (a) => (Array.isArray(a) && a.length ? a[Math.floor(Math.random() * a.length)] : "");
const clip = (s, n) => (s.length > n ? s.slice(0, n - 1) + "…" : s);

function toolBubble(kind, name, target) {
  const t = target || "";
  switch (kind) {
    case "read": return t ? "reading " + clip(base(t), 26) : "reading";
    case "edit": return t ? "editing " + clip(base(t), 26) : "editing";
    case "bash": return "$ " + clip(t || "…", 28);
    case "web": return name === "WebSearch" ? "searching " + clip(t, 22) : "browsing " + clip(t, 24);
    case "agent": return "delegating: " + clip(t, 20);
    case "chat": return "messaging";
    default: return clip((name || "tool").replace(/^mcp__/, ""), 30);
  }
}

function svgFor(role) {
  if (!svgCache.has(role)) {
    svgCache.set(role, fetch("mascots/" + role + ".svg")
      .then((r) => (r.ok ? r.text() : ""))
      .then((t) => (t.includes("<svg") ? t : ""))
      .catch(() => "")
      // A role whose art isn't drawn yet borrows the plain crab rather than rendering empty.
      .then((t) => (t || role === "plain" ? t : svgFor("plain"))));
  }
  return svgCache.get(role);
}

// ---------- DOM ----------
function makeEl(s) {
  const el = document.createElement("div");
  el.className = "mascot";
  el.dataset.session = s.id;
  el.innerHTML = '<div class="body"></div><div class="bubble"></div><div class="label"></div>' +
    '<div class="where" hidden></div>';   // folder tag, shown only when several folders are active
  field.appendChild(el);
  return el;
}

function render(s) {
  const el = s.el;
  if (!el) return;
  const label = s.label || s.role;
  const labelEl = el.querySelector(".label");
  if (labelEl.textContent !== label) labelEl.textContent = label;   // raw role word: text only
  if (el.dataset.role !== s.role) {
    el.dataset.role = s.role;     // always a known role or "plain", never the raw word
    const body = el.querySelector(".body"), role = s.role;
    body.innerHTML = "";
    // The SVGs come from our own web/mascots/ (designer-owned), so inlining them is trusted.
    svgFor(role).then((svg) => { if (s.role === role) body.innerHTML = svg; });
  }
  el.dataset.slot = String(s.slot);
  el.dataset.state = s.state;
  if (s.state === "working" && s.tool) el.dataset.tool = s.tool; else delete el.dataset.tool;
  if (s.fail) el.dataset.fail = "1"; else delete el.dataset.fail;
  if (s.chat) {
    el.dataset.chat = s.chat;
    el.dataset.face = s.face;
    el.style.setProperty("--chat-x", String(s.chatX));
    el.style.setProperty("--chat-y", String(s.chatY));
  } else {
    delete el.dataset.chat;
    delete el.dataset.face;
    el.style.removeProperty("--chat-x");
    el.style.removeProperty("--chat-y");
  }
  const where = el.querySelector(".where");
  const folder = base(s.cwd || "");
  if (where.textContent !== folder) where.textContent = folder;
  const text = s.quip || s.puff || s.say || s.bubble;
  const b = el.querySelector(".bubble");
  if (b.textContent !== text) b.textContent = text;
}

// Smallest free slot for this role (1-based), so same-role mascots don't stack.
function freeSlot(role, self) {
  const used = new Set();
  for (const o of sessions.values()) if (o !== self && o.role === role) used.add(o.slot);
  let i = 1;
  while (used.has(i)) i++;
  return i;
}

// ---------- state machine ----------
function spawn(id) {
  const s = { id, role: "plain", label: "", slot: 0, state: "idle", pending: null, inflight: 0, tool: null,
              bubble: "", quip: "", puff: "", say: "", chat: null, face: null, chatX: null, chatY: null,
              fail: false, lastTs: 0, timers: {} };
  sessions.set(id, s);
  s.slot = freeSlot(s.role, s);
  s.el = makeEl(s);
  if (!replaying) {
    s.state = "arriving";
    later(s, "arrive", ARRIVE_MS, () => {
      if (s.state !== "arriving") return;
      const next = s.pending || "idle";
      s.state = "idle";          // leave arriving first, or enter() would defer again
      enter(s, next);
    });
    react("join", s);
  }
  return s;
}

function later(s, name, ms, fn) {
  clearTimeout(s.timers[name]);
  s.timers[name] = setTimeout(() => {
    delete s.timers[name];
    if (!sessions.has(s.id)) { chrome(); return; }
    fn();
    render(s);
    chrome();
  }, ms);
}

// Move to a state. While arriving, remember the target and let the walk-in finish.
function enter(s, state) {
  if (s.state === "leaving") return;
  if (s.state === "arriving" && state !== "leaving") { s.pending = state; return; }
  s.state = state;
  s.pending = null;
  if (state !== "working") s.tool = null;
  if (!replaying && state !== "working") s.bubble = STATE_BUBBLE[state] || "";
}

function removeSession(s) {
  for (const t of Object.values(s.timers)) clearTimeout(t);
  for (const [k, m] of [...meetings]) {
    if (m.a === s.id || m.b === s.id) { endMeeting(k, m); }
  }
  for (const map of [byPid, byName]) for (const [k, v] of [...map]) if (v === s.id) map.delete(k);
  if (s.el) s.el.remove();
  sessions.delete(s.id);
}

// Sticky: only a valid role word changes anything; lines without a role never demote.
function setRole(s, word) {
  if (typeof word !== "string" || !ROLE_WORD.test(word)) return;
  s.label = word;
  const role = KNOWN_ROLES.includes(word) ? word : "plain";
  if (role === s.role) return;
  s.role = role;
  s.slot = freeSlot(role, s);
}

// Notification -> asking? Only for permission prompts/questions; without ntype, only mid-turn.
function isAsk(ev, cur) {
  if (ev.ntype) return ASK_NTYPES.has(ev.ntype);
  return cur === "thinking" || cur === "working";
}

function handle(ev) {
  if (!ev || typeof ev.session !== "string" || typeof ev.event !== "string") return;
  const ts = Date.parse(ev.ts) || now();
  const s = sessions.get(ev.session) || spawn(ev.session);
  s.lastTs = Math.max(s.lastTs, ts);
  setRole(s, ev.role);
  if (typeof ev.pid === "number" || (typeof ev.pid === "string" && /^\d{1,7}$/.test(ev.pid))) byPid.set(String(ev.pid), s.id);
  if (typeof ev.name === "string" && NAME_RE.test(ev.name)) byName.set(ev.name, s.id);
  const live = !replaying;
  const cur = (s.state === "arriving" ? s.pending : s.state) || "idle";
  if (ev.event === "Notification" && !isAsk(ev, cur)) { render(s); return; }  // e.g. idle reminder
  if (cur === "sleeping") enter(s, "idle");
  if (typeof ev.cwd === "string" && ev.cwd) s.cwd = ev.cwd;

  switch (ev.event) {
    case "SessionStart":
      enter(s, "idle");
      break;
    case "UserPromptSubmit":
      enter(s, "thinking");
      break;
    case "PreToolUse":
      s.inflight++;
      enter(s, "working");
      s.tool = TOOLS.includes(ev.tool) ? ev.tool : "other";
      if (live && s.tool === "chat") chat(s, ev);
      if (live) {
        s.bubble = toolBubble(s.tool, ev.tool_name, ev.target);
        if (s.tool === "edit" || s.tool === "read") react(s.tool, s, 0.15);
      }
      break;
    case "PostToolUse":
    case "PostToolUseFailure":
      s.inflight = Math.max(0, s.inflight - 1);
      if (s.inflight === 0) enter(s, "thinking");
      if ((ev.event === "PostToolUseFailure" || ev.ok === false) && live) {
        s.fail = true;
        s.bubble = "oops";
        later(s, "fail", FAIL_MS, () => { s.fail = false; });
        react("fail", s);
      }
      break;
    case "Notification":
      enter(s, "asking");
      break;
    case "Stop":
      s.inflight = 0;
      enter(s, "waiting");
      if (live) react("finish", s);
      break;
    case "SubagentStop":
      if (live) { s.puff = "✓"; later(s, "puff", PUFF_MS, () => { s.puff = ""; }); }
      break;
    case "SessionEnd":
      if (!live) { removeSession(s); return; }
      enter(s, "leaving");
      s.state = "leaving";   // also cancels a walk-in in progress
      s.bubble = STATE_BUBBLE.leaving;
      later(s, "leave", LEAVE_MS, () => removeSession(s));
      break;
  }
  render(s);
  if (live) chrome();
}

// Page-level bits: folder tags when sessions span several cwds, and a live tab title.
const TITLE = "Claw'd Studio";
function chrome() {
  const all = [...sessions.values()].filter((s) => s.state !== "leaving");
  const multi = new Set(all.map((s) => s.cwd).filter(Boolean)).size > 1;
  if (multi) field.dataset.multi = "1"; else delete field.dataset.multi;
  for (const s of all) { const w = s.el.querySelector(".where"); if (w.hidden !== !multi) w.hidden = !multi; }
  const asking = all.filter((s) => s.state === "asking").length;
  const working = all.filter((s) => s.state === "working").length;
  const t = asking ? TITLE + " · ! needs you" : working ? `${TITLE} (${working} working)` : TITLE + " · agent playfield";
  if (document.title !== t) document.title = t;
}

// Timers derive from event ts (s.lastTs), so replayed history lands in the right state.
function tick() {
  const t = now();
  for (const s of [...sessions.values()]) {
    if (s.state === "leaving" || s.state === "arriving") continue;
    const quiet = t - s.lastTs;
    if (s.state === "asking") {           // the state the user must act on never decays
      if (quiet > GONE_MS) removeSession(s);
      continue;
    }
    if (quiet > SLEEP_MS + GONE_MS) { removeSession(s); continue; }
    let changed = false;
    if (s.state === "working" && quiet > LOST_POST_MS) { s.inflight = 0; enter(s, "thinking"); changed = true; }
    if (s.state === "thinking" && quiet > THINK_IDLE_MS) { enter(s, "idle"); changed = true; }
    if (s.state !== "sleeping" && quiet > SLEEP_MS) { s.inflight = 0; enter(s, "sleeping"); changed = true; }
    if (changed) render(s);
  }
  chrome();
}

// ---------- agent-to-agent chat ----------
function resolveTo(to) {
  if (typeof to !== "string") return null;
  const id = /^\d{1,7}$/.test(to) ? byPid.get(to) : NAME_RE.test(to) ? byName.get(to) : null;
  const r = id && sessions.get(id);
  return r && r.state !== "leaving" ? r : null;   // `to` never spawns a crab
}

function homeOf(s) {
  const cs = getComputedStyle(s.el);
  const num = (k, d) => { const v = parseFloat(cs.getPropertyValue(k)); return isFinite(v) ? v : d; };
  // --dx/--dy (slot offsets) are in cqw/cqh, i.e. % of the playfield, same as --home-x/--home-y.
  return { x: num("--home-x", 50) + num("--dx", 0), y: num("--home-y", 75) + num("--dy", 0) };
}

function chat(from, ev) {
  const say = typeof ev.say === "string" && ev.say ? clip(ev.say, 60) : "💬";
  const to = resolveTo(ev.to);
  if (!to || to === from) {                 // unresolved: just a speech bubble at home
    from.say = say;
    later(from, "say", CHAT_SHOW_MS, () => { from.say = ""; });
    return;
  }
  const key = [from.id, to.id].sort().join("|");
  let m = meetings.get(key);
  const t = now();
  if (!m || t - m.lastMsg > CHAT_REPLY_MS) {
    // A pair's record lives >= CHAT_REPLY_MS (20s) after its last message, so a pair forms at most
    // one new meeting per 20s; messages in between only re-form it in place (stricter than the spec's 5s).
    if (m) meetings.delete(key);
    const ha = homeOf(from), hb = homeOf(to);
    const mx = (ha.x + hb.x) / 2, my = (ha.y + hb.y) / 2;
    const fromLeft = ha.x <= hb.x;
    m = { a: from.id, b: to.id, startedAt: t, lastMsg: t,
          spot: { [from.id]: { x: mx + (fromLeft ? -CHAT_GAP : CHAT_GAP), y: my, face: fromLeft ? "right" : "left" },
                  [to.id]: { x: mx + (fromLeft ? CHAT_GAP : -CHAT_GAP), y: my, face: fromLeft ? "left" : "right" } } };
    meetings.set(key, m);
  }
  m.lastMsg = t;
  place(from, key, m, "talking", say);
  place(to, key, m, "listening", "");
  const endAt = () => { if (meetings.get(key) === m && now() - m.lastMsg >= CHAT_SHOW_MS - 50) leaveSpot(key, m); };
  // Timer names are per meeting, so a crab in two overlapping meetings keeps both timers.
  later(from, "chat:" + key, CHAT_SHOW_MS, endAt);
  later(to, "chat:" + key, CHAT_SHOW_MS, endAt);
}

function place(s, key, m, role, say) {
  const sp = m.spot[s.id];
  s.meetingKey = key;
  s.chat = role; s.face = sp.face; s.chatX = +sp.x.toFixed(2); s.chatY = +sp.y.toFixed(2);
  s.say = say;
  render(s);
}

// Both crabs walk home; the meeting record stays for CHAT_REPLY_MS so a reply re-forms it in place.
function leaveSpot(key, m) {
  for (const id of [m.a, m.b]) {
    const s = sessions.get(id);
    // Only if this is still the crab's current meeting: it may have moved on to another one.
    if (s && s.chat && s.meetingKey === key) { s.chat = null; s.say = ""; s.meetingKey = null; render(s); }
  }
}

function endMeeting(key, m) {
  meetings.delete(key);
  leaveSpot(key, m);
}

// ---------- joker ----------
function joker() {
  for (const s of sessions.values()) if (s.role === "joker" && s.state !== "leaving") return s;
  return null;
}

function sayQuip(kind) {
  const j = joker();
  const line = j && pick(quips[kind]);
  if (!line) return;
  j.quip = line;
  render(j);
  later(j, "quip", QUIP_SHOW_MS, () => { j.quip = ""; });
}

function react(kind, who, chance = 1) {
  if (replaying || !kind || (who && who.role === "joker")) return;
  if (now() - lastReact < REACT_GAP_MS || Math.random() > chance) return;
  lastReact = now();
  setTimeout(() => sayQuip(kind), 600);
}

function periodicQuip() {
  const j = joker();
  if (!j || j.quip) return;
  const others = [...sessions.values()].filter((s) => s !== j);
  const calm = others.length > 0 && others.every((s) => s.state === "sleeping" || s.state === "idle" || s.state === "waiting");
  sayQuip(calm && Math.random() < 0.5 ? "quiet" : "idle");
}

// ---------- wiring ----------
function connect() {
  const es = new EventSource("events");
  es.onopen = () => {
    // The server replays history on every (re)connect: rebuild from scratch, silently.
    for (const s of [...sessions.values()]) removeSession(s);
    replaying = true;
    statusEl.textContent = "loading…";
  };
  es.addEventListener("ready", () => {
    replaying = false;
    tick();
    statusEl.textContent = "";
  });
  es.onmessage = (m) => {
    let ev;
    try { ev = JSON.parse(m.data); } catch (e) { return; }
    try { handle(ev); } catch (e) { console.warn("agentviz:", e); }
  };
  es.onerror = () => { statusEl.textContent = "reconnecting…"; };
}

fetch("quips.json").then((r) => r.json()).then((q) => { quips = q || {}; }).catch(() => {});
setInterval(tick, 5000);
setInterval(periodicQuip, QUIP_EVERY_MS);
// Preload every mascot SVG first so no .body ever renders empty (svgFor never rejects),
// but never let a hung fetch block the stream for more than 3s.
Promise.race([Promise.all([...KNOWN_ROLES, "plain"].map(svgFor)),
              new Promise((ok) => setTimeout(ok, 3000))]).then(connect);
