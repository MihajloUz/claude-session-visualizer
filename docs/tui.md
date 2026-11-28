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
╭─ Claw'd Studio ── ▸ claude-code-visualizer ── 4 crabs · 1 needs you ─────────── 23:41 ─╮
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

## v1.1: review decisions (all of the reviewer's findings are accepted)
**Terminal**
- Use **raw mode** (`tty.setraw`, ISIG off). Ctrl-C arrives as 0x03 and means quit. Ctrl-Z (0x1a) suspends by hand: restore → `SIGTSTP` with SIG_DFL →
  on SIGCONT, re-enter raw + alt screen + hide cursor + `\e[?7l`, re-read the size, invalidate the diff buffer, full redraw.
- One idempotent `restore()`: tcsetattr(saved, TCSADRAIN) + `\e[0m\e[?25h\e[?7h\e[?1049l`. It's called from finally and atexit, and EIO is swallowed.
  SIGTERM/SIGHUP handlers only raise SystemExit. Print crash tracebacks only after restore(). The README documents `reset` for SIGKILL.
- If stdin/stdout isn't a tty, refuse with a clear message. Write with an os.write loop. A lone Esc waits 50ms. Use signal.set_wakeup_fd so SIGWINCH wakes the select.
- Autowrap is off while running (`\e[?7l`). Size comes from os.get_terminal_size, and 0×0 counts as too small. Every resize = clear + full redraw.
- Property test: every size 1..250 × 1..80, with modals and panels open, must render with no exception and no out-of-bounds cell.
- Theme auto = COLORFGBG if present, else dark. No OSC queries. Honor NO_COLOR. In a non-UTF-8 locale, use an ASCII fallback for chrome and
  sprites (`#`-style blocks). Output is always encoded as UTF-8 bytes. No mouse, no bracketed paste. Both `q` and `Q` quit.
- No emoji in the chrome.

**Sanitizer**: a single choke point. The cell/text writer is the ONLY output path and sanitizes everything (log fields, tool_name, ids, folder names,
completion entries, install messages). It drops Unicode categories Cs, Cc, Cf, Co, Cn, Zl and Zp, plus ZWJ, VS15/16 and combining marks. Width: east_asian_width W/F
or non-BMP → 2. A 2-wide char is never split at the right edge (pad it).

**CPU**: the select timeout = the next animation deadline. Idle animations run at 2–4 fps, model ticks at 1 Hz, and the clock repaints once a minute. With --no-motion and
no events, it wakes about 1×/s. Measured with getrusage on a pty over 30s, it must be < 3%. The pause buffer is capped at 10k events, then shows "missed N".

**Model parity**: shared JSON test vectors at `tests/vectors/*.json` (event sequence + virtual clock → expected per-session state/role/slot/chat),
used by BOTH the node harness (app.js) and the Python tests. The chat pair rate limit follows app.js: **20s per pair**, which is the spec value now.
Under a folder filter, a chat with a crab in a hidden folder shows the visible crab's bubble at home, with no walk.

**Folder add**: refactor install.py so the core functions return `(rc, messages)` (or take a log callback) and never print. The CLI prints
those messages. Exit 3 (duplicate) is shown as a message. The TUI never offers --force. Path input: `~`/`~user` only at the start, and relative
paths are relative to the launch cwd (shown in the prompt). Strip the input, reject non-directories, and show the realpath before confirming. Tab completion catches
PermissionError and caps at 200 entries. The confirm defaults to N. Writes never happen while paused or during replay.
state.json: `$XDG_CONFIG_HOME/visual-claude/` (else ~/.config), dir 0700, file 0600, tmp + os.replace, corrupt → ignore.

**--bin**: writes ONLY `~/.local/bin/visual-claude` (mkdir the dir 0755 if needed), as a symlink via tmp + os.replace. If the path exists and isn't our symlink,
it refuses unless --force. It never touches PATH or rc files, and prints a hint if ~/.local/bin isn't on PATH. `--bin --uninstall` removes only our link.
bin/visual-claude finds the repo via realpath(__file__) and is mode 100755 in git. `agentviz/__init__.py` stays empty.

## v1.2: crew launcher (tmux)
The user wants to pile a bunch of agents into one split tmux window and talk to them in their panes. The crab room is the map.

### `visual-claude crew [DIR] [--roles coder,reviewer,designer] [--layout top|left] [--name NAME]`
- DIR defaults to the cwd. If DIR has no Claw'd hooks, ask "Add hooks to DIR? y/N" and use install.py's functions (no shell, never --force).
- Creates a tmux session `clawd-<dirname>` (if already inside tmux: a new window in the current session instead).
  - The pane layout (default `top`): the crab TUI (`visual-claude --folder DIR`) on top at ~40% height, and agent panes tiled below.
    `left`: the TUI on the left at ~45%, agents stacked on the right. Re-tile after each split (`select-layout` for the agent area).
  - One pane per role, started in DIR with `claude "<role intro>"`. The intro prompt is:
    `You are the <role> on this team, working in <DIR>. First run exactly this as its own Bash command: echo agentviz-role=<role>  Then wait for instructions.`
  - Pane titles are set to the role (`select-pane -T`), with pane border titles on.
- Default roles when `--roles` is omitted: read `DIR/.claude/crew.json` (`{"roles":[...]}`) if present, else `coder,reviewer`.
  `--save` writes the given roles to crew.json.
- Never attaches to the agents' input; the user types in the panes.
- **Safety:** every tmux call uses `subprocess.run([...argv...])`, never `shell=True`. The command string tmux runs in a pane is built with
  `shlex.join`/`shlex.quote` (DIR may contain spaces or quotes). Role words are validated with the role regex before use. If tmux isn't
  installed, say so and exit 1.

### In the TUI
- `J`: jump to the selected crab's tmux pane. Map the crab's logged `pid` → the tmux pane whose `pane_pid` is that pid or an ancestor of it
  (`tmux list-panes -a -F '#{pane_id} #{pane_pid}'` + the /proc ppid walk, bounded), then `tmux switch-client -t` / `select-window` /
  `select-pane`. If it's not in tmux or no pane is found: a toast showing the session name + folder.
- `+`: add an agent pane to the current crew: a role picker (known roles + free text validated by the regex), then split + re-tile.
  Only offered when the TUI itself runs inside a crew window.
- The help overlay and bottom hints include J and +.

### v1.2.1: reviewer criteria for the crew launcher and J (adopted)
1. No shell: subprocess argv lists only. The cwd goes via tmux `-c DIR`, and `claude` + its prompt are SEPARATE argv items (a single string arg would be sh-parsed).
   Test with DIR = `a b; touch PWNED $(id)`.
2. The intro prompt is claude's positional arg (no send-keys). It's built only from the validated role + the folder **basename**. No free text.
3. Never add permission-bypass flags. Crew sessions get the user's normal permission prompts.
4. tmux session/window names are sanitized to `[A-Za-z0-9_-]`. An existing session gets attached or suffixed -2/-3. Never kill or reuse sessions we didn't create.
5. With `$TMUX` set, create windows in the current session (or switch-client). Never nest.
6. No tmux → a clear message, exit 1. In the TUI, J shows "tmux not available".
7. pid → pane: list-panes pane_pid + a bounded ancestry check (reuse log.py's walk). Validate pane_id with `^%\d+$`. Cache with a TTL. Every tmux call gets timeout=2s.
   The render loop never blocks (a brief stall is acceptable only on the J keypress).
8. Before any attach/switch-client that takes over the terminal, the TUI restores the terminal and re-enters afterwards (the suspend path). Switching panes within the same window doesn't need it.

### v1.2.2: `--layout tabs`
`visual-claude crew --layout tabs`: one tmux window ("tab") per agent, named by role, plus a first window `crabs` running the TUI.
In tabs mode, J = `select-window` to that agent's window. Inside an existing tmux session (`$TMUX` set), all windows are added to the current session.
Never assume window or pane indices (the user has base-index 1): target by window_id `@N` / pane_id `%N` captured with `-P -F`, or by name. Tests use a private tmux socket (`-L`) with base-index 1.
Layouts: `top` (default, split panes), `left` (split panes), `tabs` (a window per agent). crew.json may store `"layout"` too.

## v1.3: herdr instead of tmux (user decision)
The user runs herdr (`~/.local/bin/herdr`, v0.9.5, socket API + CLI). **herdr replaces tmux** for the crew/J features. Learn the API with `herdr --skill`.
- **Mapping:** `herdr agent list` (JSON) gives `agent_session.value` == the Claude `session_id` we log, plus `pane_id`, `tab_id`, `workspace_id`, `agent_status`.
  Map crab → herdr agent by session_id. No pid walk is needed. Cache it with a ~3s TTL. Every call is an argv subprocess with a 2s timeout and is skipped if herdr is absent.
- **J**: `herdr agent focus <pane_id>` for the selected crab. If herdr is absent or the crab is unmapped, show a toast.
- **P (prompt)**: a one-line input "Say to <role>:" → confirm → `herdr agent prompt <pane_id> <text>` (argv, the text as one arg). It's the user's own words into
  that agent's input, exactly like typing there. Disabled while paused. Sanitize the echo in the UI only. The text is sent as typed (minus controls/newlines).
- **crew**: `visual-claude crew [DIR] --roles …` → a herdr workspace (or a tab in the current one) with a pane running `visual-claude --folder DIR` plus one pane per role.
  Each gets `herdr agent start` for claude with the role intro prompt (same rules as v1.2.1: validated role, basename only, no bypass flags). Target by herdr ids, never indices.
- tmux support is dropped from scope.
