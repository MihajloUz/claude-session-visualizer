// Agent Activity Visualizer: SSE -> per-session state machine -> mascot DOM.
// Contract: docs/design.md (v2). The designer owns style.css and the SVGs.
"use strict";

// Known roles get their own mascot + home; any other (or no) role renders as "plain" (spec v3).
const KNOWN_ROLES = ["coder", "reviewer", "designer", "joker", "planner", "tester", "debugger",
                     "researcher", "docs", "security", "devops"];
const ROLE_WORD = /^[a-z][a-z0-9-]{1,20}$/;      // same rule as log.py
const ASK_NTYPES = new Set(["permission_prompt", "elicitation_dialog"]);
const TOOLS = ["read", "edit", "bash", "web", "agent", "other"];
const ARRIVE_MS = 2000, LEAVE_MS = 2000, FAIL_MS = 2000, PUFF_MS = 1500;
const LOST_POST_MS = 5 * 60 * 1000;    // working with no event: assume a lost PostToolUse
const THINK_IDLE_MS = 3 * 60 * 1000;   // thinking with no event: an Esc interrupt may not fire Stop
const SLEEP_MS = 10 * 60 * 1000;
const GONE_MS = 2 * 60 * 60 * 1000;   // sleeping or asking for > 2h: dead session
const QUIP_EVERY_MS = 45000, QUIP_SHOW_MS = 6000, REACT_GAP_MS = 8000;

const STATE_BUBBLE = { thinking: "hmm…", asking: "needs you!", waiting: "your turn", leaving: "bye!" };

const field = document.getElementById("playfield");
const statusEl = document.getElementById("status");
const sessions = new Map();   // session id -> session
const svgCache = new Map();   // role -> Promise<string>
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
    default: return clip((name || "tool").replace(/^mcp__/, ""), 30);
  }
}

function svgFor(role) {
  if (!svgCache.has(role)) {
    svgCache.set(role, fetch("mascots/" + role + ".svg")
      .then((r) => (r.ok ? r.text() : ""))
      .then((t) => (t.includes("<svg") ? t : ""))
      .catch(() => ""));
  }
  return svgCache.get(role);
}

// ---------- DOM ----------
function makeEl(s) {
  const el = document.createElement("div");
  el.className = "mascot";
  el.dataset.session = s.id;
  el.innerHTML = '<div class="body"></div><div class="bubble"></div><div class="label"></div>';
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
  const text = s.quip || s.puff || s.bubble;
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
              bubble: "", quip: "", puff: "", fail: false, lastTs: 0, timers: {} };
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
    if (!sessions.has(s.id)) return;
    fn();
    render(s);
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
  const live = !replaying;
  const cur = (s.state === "arriving" ? s.pending : s.state) || "idle";
  if (ev.event === "Notification" && !isAsk(ev, cur)) { render(s); return; }  // e.g. idle reminder
  if (cur === "sleeping") enter(s, "idle");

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
// Preload every mascot SVG first so no .body ever renders empty (svgFor never rejects).
Promise.all([...KNOWN_ROLES, "plain"].map(svgFor)).then(connect);
