# visual-claude: terminal app (TUI) spec v1

Coordinator-owned. Same backend as the web app: hooks → `agentviz/log.py` → `agentviz/events.jsonl`. The web app stays.
The TUI reads the log file directly, so no server is needed.

## Goal
One command, `visual-claude`, opens a full-screen, good-looking pixel-art Claw'd Studio in the terminal. Same crabs, same
states, same chat walks. Keyboard-driven. `S` picks which folder to watch, and folders can be added from inside the app.

## Run
- `visual-claude` (installed as `~/.local/bin/visual-claude` via `install.py --bin`, a symlink to `bin/visual-claude`)
- `python3 -m agentviz.tui` also works
- Flags: `--folder DIR` (start filtered), `--log PATH`, `--theme auto|dark|light`, `--no-motion`, `--fps N` (default 12)
- Python 3 stdlib only. **No curses for output**: use raw ANSI + `termios`/`tty` + `select` + `signal(SIGWINCH)`, in the alternate
  screen with the cursor hidden. Truecolor when `COLORTERM` is truecolor/24bit, otherwise quantize to 256 colors.
- The terminal must ALWAYS be restored (try/finally + atexit + SIGTERM/SIGHUP handlers), including on crashes. Ctrl-Z suspends and resumes cleanly.

## Screen layout
```
╭─ Claw'd Studio ── 📁 claude-code-visualizer ── 4 crabs · 1 needs you ─────────── 23:41 ─╮
│                                                                                         │
│                     ROOM (half-block pixel art, scaled to fit)                          │
│                                                                                         │
├─────────────────────────────────────────────────────────────────── [feed panel if on] ──┤
│ S folders  ←→ select  ⏎ details  F feed  C chats  T theme  ? help  Q quit              │
╰─────────────────────────────────────────────────────────────────────────────────────────╯
```
- Top bar: app name, current folder (or "all folders"), crab count, and the count of crabs that need you (highlighted when > 0), plus a clock.
- Room: rendered with `▀` half-blocks (1 cell = 2 vertical pixels). Stations and crabs are placed by layout percent, so the room scales.
  Below a minimum size (e.g. 60×20) it switches to a **compact mode**: one row per crab with a mini sprite, role, state and tool.
  Below 30×8 it shows "terminal too small".
- Bottom bar: key hints. They shrink to just `? help` when narrow.
- Optional right-side panels (toggle): Feed (`F`) and Chats (`C`). The room reflows to the remaining width.

## Keybinds
| Key | Action |
|---|---|
| `S` | **Folder picker** (modal) |
| `←` `→` / `h` `l` / `Tab` `Shift-Tab` | Select the previous/next crab (the selected crab gets a blinking outline or a ▼ marker) |
| `Enter` | Details for the selected crab: role, session name, folder, state, current tool + target, last 15 events |
| `N` | Jump to the next crab that **needs you** (asking). Cycles |
| `F` | Toggle the activity feed panel (scrolling events, colored by tool) |
| `C` | Toggle the chat history panel (who → who: say) |
| `T` | Cycle theme: auto → dark → light |
| `M` | Toggle motion (reduced motion = still poses, no walks; blink badges stay) |
| `Space` | Pause/resume the live view (shows a PAUSED badge; events buffer) |
| `?` | Help overlay listing all keys |
| `Esc` | Close the modal/panel/details |
| `Q` / `Ctrl-C` | Quit |

### Folder picker (`S`)
```
╭─ Watch folder ───────────────────────────────╮
│ ▸ All folders                    5 crabs     │
│   claude-code-visualizer   ●     4 crabs     │
│   lab-4                    ●     1 crab      │
│   old-project              ○     0 · hooked  │
│ ──────────────────────────────────────────── │
│   + Add folder…                              │
╰─ ↑↓ move  ⏎ watch  A add  D unhook  Esc ─────╯
```
- Entries: "All folders", then every folder from (a) the install registry + this checkout, and (b) cwds seen in the log. Show a live
  crab count, ● = active session(s), ○ = hooked but idle. Sort with active first.
- `Enter` filters the room to that folder. The choice is remembered in `~/.config/visual-claude/state.json`.
- `A` / "+ Add folder…": a path input with `Tab` completion of directories and `~` expansion. It confirms ("Add Claw'd hooks to
  <path>/.claude/settings.local.json? y/N"), then calls install.py's install function **directly (no shell)** and shows the
  result. Sessions in that folder show up after they (re)start or approve via `/hooks`. Say so in the result message.
- `D`: unhook the highlighted folder (with a confirm). Uses install.py uninstall. Never offered for this checkout's hand-installed hooks.

## Model (port of web/app.js)
`agentviz/tui/model.py`: a pure, testable port of the v3.4 state machine (inflight, thinking/working/asking/waiting/idle/sleeping/
leaving, the 3 min thinking timeout, 5 min lost-Post, 10 min sleep, asking never sleeps, 2h eviction, sticky roles, the known-role list +
plain, slots, Notification gating, chat meetings with the pid/name resolution, 20s swap, 8s end, 5s rate limit, silent replay with
ts-based timers). Same inputs → same states as app.js. Tests mirror the node harness cases.
`agentviz/tui/tail.py`: replays the last 500 lines (seek near the end), then tails, handling partial lines, truncation and a missing file.

## Rendering
- `agentviz/tui/canvas.py`: an RGB pixel framebuffer → half-block cells. **Diff-based output** (only changed cells are written).
  It skips rendering when nothing changed. Target < 3% CPU idle.
- Sprites and the room come from the designer as **text pixel grids** (below), loaded at start.
- Bubbles and labels are drawn as text cells over the room. Labels get the same ellipsis rules. Bubbles get box-drawing borders and
  a tail char, clamped inside the room.
- **Every string from the log is sanitized before printing**: strip C0/C1 controls, ESC, DEL, and bidi overrides. Clip by display
  width (wide chars and emoji count as 2). This is the terminal-injection guard.

## Art format (designer)
`agentviz/tui/art/`:
- `palette.json`: named colors for `dark` and `light` (crab body, eyes, accessories, room, UI chrome: borders, bars, highlight,
  needs-you orange, per-tool feed colors).
- `crabs/<role>.txt`: frames as character grids (one char = one pixel, `.` = transparent, letters map to palette keys).
  Frames: `idle`, `blink`, `work_a`, `work_b` (arms), `walk_a`, `walk_b`, `sleep`, `ask`, `talk`. The canvas may be larger than
  12×8 to fit accessories (e.g. 16×12, anchored bottom-center). The base body must match docs/ref/clawd-reference.png.
- `props/<tool>.txt`: read, edit, bash, web, agent, chat, other (small, held at the side).
- `room/*.txt` + `room/layout.json`: background wall/floor tiles + station sprites with percent positions and each role's home
  spot + the bench. It must look good from ~100×30 up to 250×70 cells.
- Style direction: the same cozy pixel studio as the web version, readable on dark terminals first. UI chrome uses rounded box-drawing,
  muted borders, and a terracotta accent for the title. Orange is used ONLY for needs-you.

## Ownership
| Path | Owner |
|---|---|
| `agentviz/tui/*.py`, `bin/visual-claude`, `install.py --bin`, tests | coder |
| `agentviz/tui/art/**` | designer |
| `docs/tui.md` | coordinator |
The reviewer reviews: terminal restore, injection sanitizing, resize/tiny terminals, CPU, the folder-add path (no shell, confirm,
symlink/permissions via install.py), and that `--bin` only writes `~/.local/bin/visual-claude`.
