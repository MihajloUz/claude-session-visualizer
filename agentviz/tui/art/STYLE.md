# visual-claude: chrome style notes (for the renderer)

Everything is named in `palette.json` (dark first; `light` has the same names). Use those names, never raw hex.
Orange is reserved: **`needs_you` is the only orange on screen.** The terracotta `ui_title` is the crab body colour and is
used only for the app title and the crab-count text.

## Principles
- Calm by default, loud only for "needs you". Everything else is muted: `ui_dim` for secondary text, `ui_border` for lines.
- Rounded boxes everywhere: `╭ ╮ ╰ ╯ ─ │`, with `├ ┤ ┬ ┴` for joins. Single-width characters only. Never use double or heavy lines.
- One accent per zone: title = `ui_title`, selection = `ui_select`, links/keys = `ui_highlight`, success = `ui_ok`, error = `ui_err`.
- Backgrounds: the room paints its own pixels. Bars use `ui_bar_bg`. Modals use `ui_modal_bg`. The terminal default background shows nowhere else.

## Frame and top bar
```
╭─ Claw'd Studio ─ 📁 folder ─ 4 crabs · 1 needs you ───────────────── 23:41 ─╮
```
- Border `ui_border`. Title text `Claw'd Studio` in **bold `ui_title`**, with one space of padding on each side, and the `─` runs stay `ui_border`.
- Separators between title segments are `─` (not `|` or `·` except inside the count text, which uses ` · `).
- The folder segment: `ui_text`, prefixed `📁 ` only if emoji width is trusted (otherwise `▸ `). "all folders" is `ui_dim`.
- Counts: `4 crabs` in `ui_text`; ` · ` in `ui_dim`. When `needs you` > 0, the whole `N needs you` span is **bold `needs_you`** on the
  normal bar background and BLINKS its leading `●` once a second (steady if motion is off). At 0, show nothing (no "0 needs you").
- Clock: right-aligned in `ui_dim`, `HH:MM`, 1 space of padding before the closing `─╮`.
- Narrow terminals drop segments in this order: clock, folder, counts. The title never drops.

## Bottom bar (key hints)
`S folders  ←→ select  ⏎ details  F feed  C chats  T theme  ? help  Q quit`
- Each key is `ui_highlight` (bold), its label `ui_dim`, two spaces between items, on `ui_bar_bg`.
- Below ~70 cols show only `? help`. State badges sit at the right end: `PAUSED` (reverse video, `ui_select`), `MOTION OFF` (`ui_dim`).

## Selected crab
- A `▼` in **`ui_select`** one cell above the crab's top accessory row, centred, plus the crab's label drawn in reverse video
  (`ui_bar_bg` on `ui_select`). The marker blinks at 1 Hz (hold it on if motion is off). No outline is drawn around the sprite.
- A crab that needs you AND is selected keeps its orange `!` (part of the `ask` frame) and the `▼` stays `ui_select`.

## Labels and bubbles
- **Label** (under the feet): the role name, `ui_dim` on the room (no background), clipped with `…` to the crab's canvas width (20 cells).
  The selected crab's label uses the reverse treatment above.
- **Status bubble** (above the head, clamped inside the room):
  ```
  ╭───────────────╮
  │ editing app.js │
  ╰──────┬────────╯
         ╵
  ```
  Border `ui_border`, text `ui_text`, background = room-transparent (leave the pixels). Tail chars: `┬` in the bottom border over the speaker,
  then `╵` one row lower. Max width 28 cells, wrap on word boundaries, never more than 3 lines.
- **Asking bubble**: the same box but the border and text are `needs_you` (bold), and the tail is `▼`: `╰──────▼────────╯`. It is the only
  bubble with a coloured border.
- **Chat bubble** (the speaker during a meeting): a heavier look so it never reads as status: double top corners are NOT used.
  Use rounded corners with a thick base: `╭────────╮` / `│ text  │` / `╰▄▄▄┬▄▄▄▄╯`, where the `▄` run is `ui_text`-coloured,
  and the tail char under the speaker is `▼` in `feed_chat`. Border `feed_chat`, text `ui_text`. Place it beside the speaker
  on the side away from the listener when there is room, otherwise above the head.
- Never print log text raw: sanitise first (the spec). Bubble text is `ui_text` and never inherits a log-provided colour.

## Modals (folder picker, details, help)
```
╭─ Watch folder ───────────────────────────────╮
│ ▸ All folders                    5 crabs     │
│   claude-code-visualizer   ●     4 crabs     │
╰─ ↑↓ move  ⏎ watch  A add  D unhook  Esc ─────╯
```
- Centred, `ui_modal_bg` fill, 1-cell padding inside. Border `ui_border`. Title in the top border: `ui_title` bold with a space either side.
- The footer hint lives in the bottom border (keys `ui_highlight`, labels `ui_dim`).
- Cursor row: `▸ ` marker plus reverse video `ui_text` on `ui_bar_bg`... use `ui_highlight` for the `▸` and bold text. Active session `●` in `ui_ok`, hooked-but-idle `○` in `ui_dim`.
- Confirmation lines ("Add Claw'd hooks to …? y/N"): text `ui_text`, the `y/N` in `ui_highlight`. Errors in `ui_err`, success in `ui_ok`.
- Help overlay: two columns, keys `ui_highlight` bold right-aligned in a 12-cell gutter, descriptions `ui_text`; section headings `ui_dim` underlined with `─`.
- Dim the room behind a modal by halving its brightness (cheap and it focuses the eye). Do not blank it.

## Details panel
Role + session name as the heading (`ui_title`), then `state · tool · target` lines: the tool name in its `feed_<tool>` colour.
"Last 15 events" are listed newest-first: a timestamp (`ui_dim`), a 2-cell tool tag in the `feed_<tool>` colour, then the text.

## Feed and chats panels
- Right-side panel, `ui_border` left edge `│`, same rounded corners where it meets the frame.
- Feed row: `HH:MM:SS ` (`ui_dim`) + `● ` in the tool colour + role (`ui_text`) + tool + target (clipped with `…`).
  Tool colours: `feed_read` `feed_edit` `feed_bash` `feed_web` `feed_agent` `feed_chat` `feed_other`. Failures: `ui_err` ✗ prefix.
- Chats row: `from → to` (roles in `ui_text`, arrow `feed_chat`), then the `say` text in `ui_dim` below it, indented by 2.

## Compact mode (below the min room size)
One row per crab: a 6x4-cell mini sprite (idle frame, downsampled), `role` (`ui_text`), a state glyph + word (`ui_dim`,
`needs you` in bold `needs_you`), then the tool (`feed_<tool>`) and the target (`ui_dim`, clipped). Selected row = reverse.

## Motion (when enabled)
Crab frames: work/walk alternate at ~4 Hz, blink every ~4.5 s, sleep/sleep_b at 0.5 Hz, ask (75% on) at 1 Hz, talk at 2 Hz.
Station frames a/b alternate at ~1 Hz. Prop frames a/b at ~2 Hz. Selection `▼` and the needs-you `●` blink at 1 Hz.
With motion off: still poses; the ask frame and the `needs you` badge stay (they are the loudest state, not decoration).
