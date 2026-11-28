// Agent Activity Visualizer: SSE -> per-session state machine -> mascot DOM (see docs/design.md).
"use strict";

const ROLES = ["coder", "reviewer", "designer", "joker", "guest"];
const ARRIVE_MS = 2000, LEAVE_MS = 2000, FAIL_MS = 2000, DECAY_MS = 4000;
const SLEEP_MS = 10 * 60 * 1000;
const GONE_MS = 2 * 60 * 60 * 1000;   // hide sessions silent for 2h (crashed, no SessionEnd)
const REPLAY_SLACK_MS = 5000;         // events older than this are history: no animations
const QUIP_EVERY_MS = 45000, QUIP_SHOW_MS = 6000, REACT_GAP_MS = 8000;

const TOOL_KIND = {
  Read: "read", Grep: "read", Glob: "read",
  Edit: "edit", Write: "edit", NotebookEdit: "edit", MultiEdit: "edit",
  Bash: "bash", WebFetch: "web", WebSearch: "web", Agent: "agent", Task: "agent",
};

const field = document.getElementById("playfield");
const statusEl = document.getElementById("status");
const sessions = new Map();   // id -> session
const svgCache = new Map();   // role -> Promise<string>
let quips = {};
let lastReact = 0;

// ---------- helpers ----------
const now = () => Date.now();
const base = (p) => (p || "").split("/").filter(Boolean).pop() || p || "";
const pick = (a) => (Array.isArray(a) && a.length ? a[Math.floor(Math.random() * a.length)] : "");
const clip = (s, n) => (s.length > n ? s.slice(0, n - 1) + "…" : s);

function bubbleFor(tool, target) {
  const kind = TOOL_KIND[tool] || "other";
  const t = target || "";
  switch (kind) {
    case "read": return "reading " + clip(base(t), 28);
    case "edit": return "editing " + clip(base(t), 28);
    case "bash": return "$ " + clip(t, 28);
    case "web": return "browsing " + clip(t.replace(/^https?:\/\//, ""), 24);
    case "agent": return "delegating: " + clip(t, 22);
    default: return clip(tool.replace(/^mcp__/, ""), 30);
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
  if (el.dataset.role !== s.role) {
    el.dataset.role = s.role;
    el.querySelector(".label").textContent = s.role;
    const body = el.querySelector(".body"), role = s.role;
    body.innerHTML = "";
    // SVG files come from our own web/ folder (designer-owned), so inlining them is trusted.
    svgFor(role).then((svg) => { if (s.role === role) body.innerHTML = svg; });
  }
  el.dataset.state = s.state;
  if (s.state === "working" && s.tool) el.dataset.tool = s.tool; else delete el.dataset.tool;
  if (s.fail) el.dataset.fail = "1"; else delete el.dataset.fail;
  const text = s.quip || s.bubble;
  const b = el.querySelector(".bubble");
  if (b.textContent !== text) b.textContent = text;
  layout();
}

// Same-role sessions and guests need distinct spots: expose an index for CSS.
function layout() {
  const counts = {};
  for (const s of sessions.values()) {
    if (s.state === "leaving") continue;
    const i = counts[s.role] = (counts[s.role] || 0) + 1;
    s.el.style.setProperty("--i", String(i - 1));
  }
}

// ---------- state machine ----------
function getSession(id, live) {
  let s = sessions.get(id);
  if (!s) {
    s = { id, role: "guest", state: live ? "arriving" : "idle", tool: null, bubble: "",
          quip: "", fail: false, lastTs: 0, timers: {} };
    s.el = makeEl(s);
    sessions.set(id, s);
    if (live) {
      later(s, "arrive", ARRIVE_MS, () => { if (s.state === "arriving") setState(s, s.pending || "idle"); });
      if (id) react("join", s);
    }
  }
  return s;
}

function later(s, name, ms, fn) {
  clearTimeout(s.timers[name]);
  s.timers[name] = setTimeout(() => { delete s.timers[name]; fn(); render(s); }, ms);
}

function setState(s, state) {
  // While arriving, remember where we're headed but let the walk-in finish.
  if (s.state === "arriving" && state !== "leaving") { s.pending = state; return; }
  s.state = state;
  s.pending = null;
  if (state !== "working") s.tool = null;
}

function removeSession(s) {
  for (const t of Object.values(s.timers)) clearTimeout(t);
  s.el.remove();
  sessions.delete(s.id);
  layout();
}

function handle(ev) {
  if (!ev || typeof ev.session !== "string" || typeof ev.event !== "string") return;
  const ts = Date.parse(ev.ts) || now();
  const live = now() - ts < REPLAY_SLACK_MS;
  const s = getSession(ev.session, live);
  s.lastTs = Math.max(s.lastTs, ts);
  if (ROLES.includes(ev.role) && ev.role !== s.role) s.role = ev.role;
  if (s.state === "sleeping") setState(s, "idle");

  switch (ev.event) {
    case "SessionStart":
      if (s.state !== "arriving") setState(s, "idle");
      s.bubble = "";
      break;
    case "UserPromptSubmit":
      setState(s, "working");
      s.tool = "other";
      s.bubble = "thinking…";
      clearTimeout(s.timers.decay);
      break;
    case "PreToolUse":
      setState(s, "working");
      s.tool = TOOL_KIND[ev.tool] || "other";
      if (s.pending) s.pendingTool = s.tool;
      s.bubble = bubbleFor(ev.tool || "", ev.target);
      clearTimeout(s.timers.decay);
      if (live) react(s.tool === "edit" ? "edit" : s.tool === "read" ? "read" : null, s, 0.15);
      break;
    case "PostToolUse":
      if (ev.ok === false && live) {
        s.fail = true;
        s.bubble = "oops";
        later(s, "fail", FAIL_MS, () => { s.fail = false; });
        react("fail", s);
      }
      if (live) {
        later(s, "decay", DECAY_MS, () => {
          if (s.state === "working") { setState(s, "idle"); s.bubble = ""; }
        });
      } else if (now() - ts > DECAY_MS && s.state === "working") {
        setState(s, "idle");
        s.bubble = "";
      }
      break;
    case "SubagentStop":
      s.bubble = "subagent done";
      break;
    case "Stop":
      setState(s, "waiting");
      s.bubble = "your turn";
      if (live) react("finish", s);
      break;
    case "SessionEnd":
      if (!live) { removeSession(s); return; }
      setState(s, "leaving");
      s.bubble = "bye!";
      later(s, "leave", LEAVE_MS, () => removeSession(s));
      break;
  }
  render(s);
}

// Sleep after 10 min of quiet; drop sessions silent for 2h.
function tick() {
  const t = now();
  for (const s of [...sessions.values()]) {
    if (s.state === "leaving" || s.state === "arriving") continue;
    if (t - s.lastTs > GONE_MS) { removeSession(s); continue; }
    if (s.state !== "sleeping" && t - s.lastTs > SLEEP_MS) {
      setState(s, "sleeping");
      s.bubble = "zzz";
      render(s);
    }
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
  if (!kind || (who && who.role === "joker")) return;
  if (now() - lastReact < REACT_GAP_MS || Math.random() > chance) return;
  lastReact = now();
  setTimeout(() => sayQuip(kind), 600);
}

function periodicQuip() {
  const j = joker();
  if (!j || j.quip) return;
  const others = [...sessions.values()].filter((s) => s !== j);
  const quiet = others.length > 0 && others.every((s) => s.state === "sleeping" || s.state === "idle");
  sayQuip(quiet && Math.random() < 0.5 ? "quiet" : "idle");
}

// ---------- wiring ----------
function connect() {
  const es = new EventSource("events");
  es.onopen = () => {
    // The server replays history on every (re)connect: rebuild from scratch.
    for (const s of [...sessions.values()]) removeSession(s);
    statusEl.textContent = "";
  };
  es.onmessage = (m) => { try { handle(JSON.parse(m.data)); } catch (e) { console.warn(e); } };
  es.onerror = () => { statusEl.textContent = "reconnecting…"; };
}

fetch("quips.json").then((r) => r.json()).then((q) => { quips = q || {}; }).catch(() => {});
setInterval(tick, 5000);
setInterval(periodicQuip, QUIP_EVERY_MS);
connect();
