# Agent Activity Visualizer: design (v3)

Coordinator-owned. Ask the coordinator before changing this file.
v2 includes the reviewer's findings B1–B4, S1–S7 and N1–N3. v3 adds crab mascots, more roles, and renames `guest` to `plain`.

## What it is
A cozy web page with a playfield where each Claude Code session working in this folder is a little mascot.
Mascots walk in when a session starts, do something tool-specific while working, look thoughtful between
tools, wave for attention when the session needs the user, nap when quiet, and walk out when the session ends.
It should be pleasant on a side monitor: calm overall, readable at a glance, with personality in the details.

```
Claude Code ──hook──▶ agentviz/log.py ──append──▶ agentviz/events.jsonl ──tail──▶ server.py ──SSE──▶ web/
```
v1 scope: hooks are installed in this project's `.claude/settings.json`, so only sessions in this folder appear.
A user-level install (any folder, mascot label shows the cwd basename) comes later.

## Constraints
- Python 3 stdlib only. No npm, no build step, no CDN.
- **log.py: never raise, always exit 0, print nothing to stdout or stderr.** Hook stdout from SessionStart or
  UserPromptSubmit gets injected into the model's context. Target is <50ms: run as `python3 -S`, import only json/os/sys/re/time (plus `shlex`, imported lazily for Bash only).
- **Never log:** file contents, diffs, env, the `prompt` field, Bash arguments, URL paths or query strings.
- Appends: one `os.write()` of one full line (cap 1KB) to an fd opened with `O_APPEND`.
- `agentviz/events.jsonl` and `agentviz/roles/` go in `.gitignore`. There's no rotation in v1. Document `> events.jsonl` to reset.

## Files and owners
| Path | Owner |
|---|---|
| `agentviz/log.py`, `agentviz/server.py`, `tests/` | coder |
| `web/index.html`, `web/app.js` (state machine, SSE, DOM) | coder |
| `web/style.css`, `web/mascots/*.svg`, `web/playfield.svg` | designer |
| `web/quips.json` | joker (coder writes a placeholder until a joker exists) |
| `docs/design.md`, `.claude/settings.json` (hook install) | coordinator |
Don't edit files you don't own. Message the owner instead.

## Hook input fields used
`session_id`, `cwd`, `hook_event_name`, `tool_name`, `tool_input`, `source` (SessionStart), `reason` (SessionEnd).
`tool_response` is not used, except that the coder checks whether this Claude Code version emits
`PostToolUseFailure`. If it does, that event sets `"ok":false`. If it doesn't, there's no failure signal in v1.
Subagent tool calls carry the parent's session_id, so they animate the parent mascot. That's intended.

## Event line (events.jsonl)
```json
{"ts":"2026-11-28T23:10:04.123Z","session":"abc123","role":"coder","event":"PostToolUse","tool":"edit","tool_name":"Edit","target":"web/app.js","cwd":"/home/mihas/claude-code-visualizer"}
```
- `event`: SessionStart, SessionEnd, UserPromptSubmit, PreToolUse, PostToolUse, PostToolUseFailure (if available), Notification, Stop, SubagentStop
- `tool` (normalized, lowercase): `read` (Read/Grep/Glob), `edit` (Edit/Write/NotebookEdit/MultiEdit), `bash` (Bash/BashOutput),
  `web` (WebFetch/WebSearch), `agent` (Agent/Task), `chat` (SendMessage). Everything else (mcp__*, TodoWrite, Skill, …) is `other`.
- `target`, max 80 chars:
  - Read/Edit/Write/NotebookEdit: file_path relative to cwd
  - Grep/Glob: the pattern
  - Bash: argv[0] basename, plus the first non-flag token for git/npm/pnpm/yarn/cargo/pip/docker/python/python3/node/make.
    **Never** other arguments. E.g. `git commit`, `pytest`, `python3 server.py`.
  - WebFetch: host only. WebSearch: the query.
  - Agent/Task: description
  - otherwise: omitted
- `role`: always stamped from `agentviz/roles/<session_id>` (one file per session holding the role word). Absent means `plain`.
- `cwd`: the session's cwd, kept for the later user-level install

## Roles
Every mascot is a **Claude crab**: the small, blocky, terracotta Claude Code crab, with a per-role accessory and prop.
Known roles (each has its own home spot and accessory):
| role | home spot | accessory idea |
|---|---|---|
| coder | desk + monitor | headphones |
| reviewer | armchair | magnifier + round glasses |
| designer | easel | beret + brush |
| joker | rug | jester hat |
| planner | whiteboard / map table | hard hat or rolled blueprint |
| tester | test bench | lab goggles + checklist |
| debugger | bug corner | bug net + headlamp |
| researcher | bookshelf | explorer hat + telescope |
| docs | writing nook | quill + scroll |
| security | by the door | shield + little cap |
| devops | server rack | wrench + hard hat |
| coordinator | room center / by the door | clipboard + headset |
| plain | visitor bench | no accessory: the bare crab |
A session with no role, or with a role not in this list, is `plain`. An unknown role's name still shows as its label.
app.js re-validates `role` with the same regex. `data-role` and the SVG URL only ever use a known role or `plain`, never the raw word. The raw word goes into `.label` via textContent only.
(Roles come from Anthropic's subagent examples (code reviewer, debugger, test runner), the built-in Explore/Plan agents, and common community subagent sets.)

## Role claim
- A Bash command that is **exactly** `echo agentviz-role=<role>` (regex `^\s*echo\s+agentviz-role=([a-z][a-z0-9-]{1,20})\s*$`)
  sets the role for that session (role words are 2–21 chars). Any valid role word is stored. The frontend maps unknown ones to `plain`. The last claim wins.
- On a claim, log.py writes `agentviz/roles/<session_id>` (tmp + `os.replace`, so there's no shared file and no race) and stamps the role on that line and every later one.
  Sanitize session_id to `[A-Za-z0-9_-]` before using it as a filename.
- Two sessions with the same role are both shown. The second gets slot 2 at that role's home (see layout).

## Server
`agentviz/server.py`: a `ThreadingHTTPServer` bound to **127.0.0.1** (`--host` and `--port`, default 8765). Log path comes from `AGENTVIZ_LOG`,
else `agentviz/events.jsonl` next to the script. log.py honors `AGENTVIZ_LOG` too.
- Static files from `web/` only, with path traversal blocked.
- **(Blocking, since the page shows message text)** Reject requests whose `Host` header isn't `127.0.0.1:<port>` or `localhost:<port>` (DNS rebinding).
- Replay seeks near the end of the file (the last ~256KB, then the last 500 lines), so it never reads the whole log.
- `GET /events` (SSE): replay the last 500 lines, then send `event: ready`, then tail. Handle a partial last line (buffer until `\n`)
  and truncation (reopen if the file got smaller). Send a keepalive `: ping` every 15s.

## State machine (app.js)
Per session: `inflight` (count), `lastTs`, `state`.
| Trigger | Effect |
|---|---|
| any event for an unknown session | spawn the mascot → `arriving` (2s) → the state the event implies |
| SessionStart | spawn → `arriving` → `idle` |
| UserPromptSubmit | `thinking` |
| PreToolUse | inflight++, `working`, data-tool = this tool |
| PostToolUse / PostToolUseFailure | inflight-- (min 0). If 0 → `thinking`. Failure → data-fail for 2s |
| Notification | `asking` only if `ntype` is a permission prompt or a question (log.py logs the payload's notification type as `ntype` if this version provides one). Without `ntype`: `asking` only when the state is thinking/working. Ignored while waiting/idle/sleeping (the ~60s idle reminder after Stop must not trigger it) |
| Stop | inflight = 0 → `waiting` (done, your turn) |
| SubagentStop | no state change (the parent keeps going). A tiny "✓" puff is optional |
| SessionEnd | `leaving` (2s) → removed |
| `working` with no event for 5 min | inflight = 0 → `thinking` (a lost PostToolUse) |
| `thinking` with no event for 3 min | `idle` (an Esc interrupt may not fire Stop) |
| no event for 10 min | `sleeping`, **except `asking`, which never decays** (only the 2h removal applies) |
| sleeping or asking for > 2h | removed without animation (dead session) |
Roles are sticky in app.js: a line without `role` never demotes a known role.
Timers derive from event `ts`, not wall-clock arrival. Replayed events (before `ready`) are applied silently:
no arriving or leaving animations, no fail flashes, no bubbles. Mascots just appear in their current state.

## Mascot DOM contract (coder renders it, designer styles it)
```html
<div id="playfield">            <!-- background is web/playfield.svg -->
  <div class="mascot" data-role="coder" data-slot="1" data-state="working" data-tool="edit" data-session="abc123">
    <div class="body"><!-- inline contents of web/mascots/coder.svg --></div>
    <div class="bubble">editing app.js</div>
    <div class="label">coder</div>
  </div>
</div>
```
- `data-role`: one of the known roles above, or `plain` (unknown roles render as `plain`, and `.label` shows the claimed name)
- `data-state`: arriving | thinking | working | asking | waiting | idle | sleeping | leaving
- `data-tool` (only while working, lowercase): read | edit | bash | web | agent | other
- `data-fail="1"` for 2s after a failure
- `data-slot`: 1, 2, … for duplicate roles. Plain crabs are numbered on the visitor bench.
- **SVG safety:** mascot SVGs are inlined via innerHTML, so they must have no `on*=` attributes, `<script>`, `<foreignObject>`, or external `href`/`xlink:href`. Internal `#id` refs are OK.
- SVGs are inlined, so the designer can animate inner parts by class (`.eyes`, `.arm`, `.prop-read`, `.prop-edit`, …).
- Layout: the designer sets `--home-x/--home-y` per `data-role` (+ an offset per `data-slot`) in CSS. 16:9 playfield, scales to fit.
- `asking` must be the most noticeable state, since it's the one the user needs to act on. Everything else stays calm.
- Respect `prefers-reduced-motion` and `prefers-color-scheme`.

## Agent-to-agent chat (v3.2)
When one session messages another (the `SendMessage` tool), the two crabs meet in the middle of the room and "talk".
- **log.py:** for `SendMessage`, `tool` = `chat`. On **PreToolUse only**, log:
  - `say`: the `summary` field passed through a word allowlist. Keep words matching `^[A-Za-z][a-z]{0,15}[.,!?:]?$`.
    Every other word becomes `…`. Cut to 60 chars. No summary means `say` = `"💬"`. The message body is never read. (This is
    fail-closed: a secret can't survive the word filter.)
  - `to`: only a parsed pid (digits, ≤7) from a `…/cc-socks/<pid>.sock` address, or a peer name matching `^[A-Za-z0-9._-]{1,64}$`. Otherwise omitted.
  - `pid` (on every line): the Claude Code process, found by walking `/proc/<pid>/stat` up at most 8 hops and parsing ppid after the
    LAST `)`. Stop at pid ≤ 1 or on a loop. No subprocesses. Any error, or no /proc, means `pid` is omitted. This counts toward the 50ms budget.
- **Resolving the recipient:** app.js maps pid → session from each session's own logged `pid` (the latest wins, since pids get reused).
  `pid` source: the `CLAUDE_PID` env var if the hook inherits it (validate as digits), else the /proc walk (stop at comm `claude` or `node`).
  `name`: on SessionStart and PreToolUse, log.py reads `~/.claude/sessions/<pid>.json`, takes ONLY the `name` key, and validates it with
  `^[A-Za-z0-9._-]{1,64}$`. Errors mean it's omitted. app.js resolves a name-style `to` like a pid (the latest line wins). Unresolved means the bubble shows at home with no walking.
  `to` only ever animates existing sessions. It never spawns a crab. Meetings are limited to one per pair per 5s.
- **app.js:** on a resolved chat, both crabs get `data-chat="talking"` (sender) / `"listening"` (recipient), and CSS vars
  `--chat-x/--chat-y` set to points on either side of their midpoint, facing each other (`data-face="left|right"`). The sender's
  bubble shows `say`. If the recipient sends something back within 20s, the roles swap at the same spot (a conversation). After 8s of
  silence, `data-chat` is removed and both scuttle home. `state` (working etc.) keeps updating underneath. Silent during replay.
- **Designer:** the walk is a sideways crab scuttle between home and the chat spot (transition on position), plus a talking pose
  (claws gesturing, a mouth) and a listening pose (nodding, an occasional "!" or "?"). The chat bubble is visually distinct
  from the status bubble (e.g. a comic speech bubble with a tail pointing at the speaker).

## Joker
The joker rarely calls tools. app.js shows a random line from `web/quips.json` (keys: idle, edit, read, fail, finish,
join, quiet) in the joker's bubble every ~45s, plus reactions to other mascots' events. This only happens when a joker session exists.

## Later (not v1)
User-level install across folders, timeline lanes, file map, stats panel, filters, log rotation.
