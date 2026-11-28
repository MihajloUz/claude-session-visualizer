# Status / handoff (coordinator-owned)

Last updated: 2026-11-28 ~23:25. If the coordinator session is gone, read this and docs/design.md, then continue.

## Team (separate Claude sessions in this folder, auto-named, so confirm roles by asking)
- coder: claude-code-visualizer-a2. Owns agentviz/, tests/, web/index.html, web/app.js
- reviewer: claude-code-visualizer-5d. Reviews only, never commits
- designer: claude-code-visualizer-ec. Owns web/style.css, web/playfield.svg, web/mascots/
- claude-code-visualizer-8a: general assistant with no role, not the joker. There's no joker session yet
- coordinator: owns docs/, .gitignore, .claude/settings.json

## Done
- Spec v3.2 (docs/design.md): crab mascots, 11 roles + plain, chat feature
- server.py (SSE, replay, ready marker), app.js v2 state machine, fake_events.py demo, cozy studio playfield + 5 v1 mascots (non-crab)

## In progress, in order
1. ~~log.py~~ PASSED f4913f4. ~~Hooks~~ INSTALLED 51939dd. Every session must run `echo agentviz-role=<role>` as a standalone command.
   log.py is LIVE: develop changes in agentviz/log_next.py and swap only after the reviewer passes.
2. **Designer: full pixel-art redo** matching docs/ref/clawd-reference.png (flat crab, square eyes, no mouth) + a pixel 320x180 scene + steps() animations.
3. **Coder: chat feature v3.4** (log_next.py: say/to/pid/name, then app.js meetings), reviewed by 5d.
## Demo
`python3 agentviz/server.py & python3 tests/fake_events.py`, then open http://localhost:8765
