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

## Current state (Claw'd Studio)
- log.py chat v3.4 is LIVE (3a5d121). Project hooks are installed here (51939dd). Every session claims its role with a standalone `echo agentviz-role=<role>`.
- Pixel crabs (13 incl. coordinator), pixel room, chat scuttle, and README + hero screenshot are all done and reviewed.
- install.py PASSED (d30edd7 + faf0acc). The user chose PER-FOLDER installs only: `install.py --project [DIR]` writes settings.local.json.
  Pending: a2 is fixing 2 non-blocking should-fixes (a bad registry entry aborts --uninstall --all; traceback on an unwritable dir).
- Next: install into the folders the user names. Motion has not been eyeballed yet (headless can't film it), so ask the user for feedback.
- log.py is live: stage changes in agentviz/log_next.py and swap after the reviewer passes.

## visual-claude TUI (docs/tui.md)
- The MVP PASSED review at 8ed116c and is installed as ~/.local/bin/visual-claude (symlink). Run: `visual-claude`.
- herdr integration (spec v1.3): J/P in e5cf7f0, `visual-claude crew` in ca66e15. tmux was dropped. The first real crew run is the user's call.
- A/D folder add/unhook in the S picker: done (9376d75, 2bef9c3). Parity fuzz in tests/test_parity_fuzz.py. Suite 170/170. Everything in the spec is built.
- Nits fixed in 3a7774e (external SIGTSTP, --fps 1–60).

## Demo
`python3 agentviz/server.py & python3 tests/fake_events.py`, then open http://localhost:8765
