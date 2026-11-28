# Agent Playfield 🦀

A cozy little room where every Claude Code session working in this folder shows up as a crab.
Crabs walk in when a session starts, fiddle with tool-specific props while they work, look thoughtful
between steps, wave for your attention when a session needs you, nap when things go quiet, and walk out
when the session ends. When two sessions message each other, their crabs meet in the middle for a chat.

```
Claude Code ──hook──▶ agentviz/log.py ──▶ agentviz/events.jsonl ──▶ agentviz/server.py ──SSE──▶ web/
```

Python 3 standard library only. No npm, no build step.

## Run it

```sh
python3 agentviz/server.py          # then open http://localhost:8765
```

The hooks in `.claude/settings.json` are already set up, so any Claude Code session started in this folder
appears automatically. (A session that was already running may need `/hooks` approval or a restart.)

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
label. A session that never claims a role is a plain crab too.

## What gets logged, and what never does

Each hook event becomes one short line: time, session id, event, tool kind, a short target, role, and the
session's working directory.

- **Targets are minimal:** a file path, a search pattern, the command name only (`git commit`, `pytest`:
  never its arguments), the host of a fetched URL, or a subagent's description. Anything that looks odd
  is logged as plain `bash`.
- **Chat:** a SendMessage logs who it went to and its `summary`, filtered down to plain words. Anything
  else in the summary becomes `…`. The message body is never read.
- **Never logged:** file contents, diffs, prompts, Bash arguments, URL paths or query strings, environment
  variables.

The log and role files stay on your machine (`agentviz/events.jsonl`, `agentviz/roles/`, both
git-ignored). The server only listens on 127.0.0.1 and rejects requests from other hostnames.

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
