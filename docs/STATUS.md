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
1. **log.py fail-closed allowlist rewrite.** The reviewer is fuzzing it. Two last one-line fixes are pending (backslash-newline, unbalanced quote after a separator).
   The gate: the reviewer says "log.py PASSED <hash>".
2. **Hook install** (coordinator) after that pass. Write `.claude/settings.json` with the events SessionStart, SessionEnd, UserPromptSubmit,
   PreToolUse, PostToolUse, PostToolUseFailure, Notification, Stop, SubagentStop. Each one gets:
   `{"type":"command","command":"python3 -S \"$CLAUDE_PROJECT_DIR/agentviz/log.py\" 2>/dev/null || true","timeout":5}`,
   with matcher "*" for the tool events. Show the reviewer the diff first. Then every session runs `echo agentviz-role=<role>`.
3. **Designer: Claude crab redraw** (top priority for ec). 12 SVGs on one terracotta crab body, plain.svg replaces guest.svg.
4. **Coder: v3/v3.1 app.js + server changes.** Delete the inline fallback <style> in index.html, add plain + new roles,
   Notification gating, Host check, tail-seek replay.
5. **Chat feature (v3.2):** coder (log `to`/`say`/`pid`, resolve recipients) + designer (scuttle, talk/listen poses, chat bubble).

## Demo
`python3 agentviz/server.py & python3 tests/fake_events.py`, then open http://localhost:8765
