# Claw'd Studio 🦀

![Claw'd Studio: a crew of Claude crabs in a pixel studio](docs/screenshot.png)

# DISCLAIMER: WAS WRITTEN MOSTLY BY AGENTS

A cozy little room where every Claude Code session working in this folder shows up as a crab.
Crabs walk in when a session starts, fiddle with tool-specific props while they work, look thoughtful
between steps, wave for your attention when a session needs you, nap when things go quiet, and walk out
when the session ends. When two sessions message each other, their crabs meet in the middle for a chat.

There are two ways to watch the room. Both read the same event log:

- **`visual-claude`**, a full-screen pixel-art terminal app (TUI). No server needed.
- **The web app**, a page served from `localhost`.

```
Claude Code ──hook──▶ agentviz/log.py ──▶ agentviz/events.jsonl ──┬──▶ visual-claude (reads the log directly)
                                                                  └──▶ agentviz/server.py ──SSE──▶ web/
```

Python 3 standard library only. No npm, no build step.

## Terminal app (`visual-claude`)

```sh
python3 agentviz/install.py --bin     # links ~/.local/bin/visual-claude to this checkout (once)
visual-claude                         # or: python3 -m agentviz.tui
```

Flags: `--folder DIR` (start filtered to one folder), `--log PATH`, `--theme auto|dark|light`,
`--no-motion`, `--fps N` (1-60, default 12). It needs a real terminal; if it ever dies without
restoring it, run `reset`.

| Key | Action |
|---|---|
| `S` | folder picker: choose which folder to watch. `A` adds hooks to a folder, `D` removes them |
| `←` `→` / `Tab` | select a crab, `Enter` for its details |
| `N` | jump to the next crab that needs you |
| `F` / `C` | toggle the activity feed / the chat history |
| `T` / `M` / `Space` | cycle the theme / toggle motion / pause |
| `J` / `P` | herdr only: focus the selected crab's pane / send it a prompt |
| `?` | help, `Q` quit |

`visual-claude crew [DIR] --roles coder,reviewer` opens a herdr workspace with the crab room plus one
Claude Code session per role. Full spec in [`docs/tui.md`](docs/tui.md).

## Web app

```sh
python3 agentviz/server.py          # then open http://localhost:8765
```

The hooks in `.claude/settings.json` are already set up, so any Claude Code session started in this folder
appears automatically in either app. (A session that was already running may need `/hooks` approval or a restart.)

No sessions handy? Watch a fake crew instead, without touching the real log:

```sh
AGENTVIZ_LOG=/tmp/demo.jsonl python3 agentviz/server.py --port 8766 &
python3 tests/fake_events.py --log /tmp/demo.jsonl
```

## Give your crab a role

Run this as its own Bash command, with nothing before or after it (no `cd … &&`, no `;`):

```sh
echo agentviz-role=coder
```

The last claim wins. Known roles get their own crab and home spot:

`coder` · `reviewer` · `designer` · `joker` · `planner` · `tester` · `debugger` · `researcher` ·
`docs` · `security` · `devops` · `coordinator`

Any other word (`echo agentviz-role=intern`) gives a plain crab on the visitor bench with that word as its
label. A session that never claims a role is a plain crab too. A role word is 2–21 characters of `a-z`, `0-9`
and `-`, starting with a letter. Anything else (like `QA`) is silently ignored.

## What gets logged, and what never does

Each hook event becomes one JSON line with only these fields:

| field | what it is |
|---|---|
| `ts`, `session`, `event` | time (ms), Claude Code session id, hook event name |
| `tool`, `tool_name` | tool kind (`read`/`edit`/`bash`/`web`/`agent`/`chat`/`other`) and the tool's name |
| `target` | a short hint of what the tool is working on (see below) |
| `ok` | `false` on `PostToolUseFailure` |
| `ntype` | the kind of notification (e.g. `permission_prompt`) |
| `say`, `to` | for SendMessage only: the filtered summary and the recipient (pid or session name) |
| `pid` | the Claude Code process id |
| `name` | the session's name, read from `~/.claude/sessions/<pid>.json`, only when that file's sessionId matches |
| `role` | the role this session claimed |
| `cwd` | the session's working directory |

**Targets:** a file path (relative inside the project, absolute outside it), a Grep/Glob pattern, the full
WebSearch query (text you or the agent wrote), the host of a fetched URL, or a subagent's description. For
Bash it's the command name, plus, for a few tools, a known subcommand, script name or make target
(`git commit`, `python3 server.py`, `make test`). Never other arguments. Anything that looks odd is logged
as plain `bash`.

**Chat:** a SendMessage logs who it went to and its `summary`, filtered down to plain words. Anything else
in the summary becomes `…`. The message body is never read.

**Never logged:** file contents, diffs, prompts, Bash arguments, URL paths or query strings, notification
messages, tool output/responses, the transcript path, environment variables.

The log and role files stay on your machine (`agentviz/events.jsonl`, `agentviz/roles/`, both git-ignored).
The server binds to 127.0.0.1 by default (`--host` changes that) and rejects requests whose Host isn't
`127.0.0.1` or `localhost`.

## Other folders

Sessions in other projects can join the same room. Their hooks point at this checkout's `log.py`, so
everything lands in this one log, and each crab gets a small folder tag when more than one folder is active.

```sh
cd ~/code/other-repo && python3 ~/path/to/agentviz/install.py --project   # or: --project ~/code/other-repo
python3 agentviz/install.py --list                                       # where are the hooks installed?
python3 agentviz/install.py --project ~/code/other-repo --uninstall
python3 agentviz/install.py --uninstall --all                            # remove every install
```

The hooks go into that folder's `.claude/settings.local.json`, which is personal and not committed. Use
`--shared` for the committed `.claude/settings.json`. Existing settings and hooks are kept, and the old
file is backed up next to it first. If hooks are already installed somewhere that would make sessions log
everything twice, the installer stops and tells you where.

## Reset

```sh
> agentviz/events.jsonl        # empty the log (the page rebuilds on reload)
rm -rf agentviz/roles          # forget role claims
```

## Tests

```sh
python3 -m unittest discover -s tests     # the app.js tests run too if node is installed
```

Design notes and the full event/DOM contract live in [`docs/design.md`](docs/design.md).
