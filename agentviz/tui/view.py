"""Renderer: (model, art, ui state, time) -> Screen. Pure and size-agnostic, so it can be tested at any
terminal size without a terminal. Every string goes through Screen.text() (sanitized + clipped)."""
import time as _time

from . import art as A
from . import text as T
from .screen import Pixels, Screen

MIN_ROOM = (60, 20)          # below this inner size: compact list instead of the room
MIN_TERM = (30, 8)           # below this: "terminal too small"
PANEL_MIN_ROOM_COLS = 50
WALK_SPEED = 30.0            # % of room width per second when walking to a spot
STATE_WORD = {"arriving": "arriving", "thinking": "thinking", "working": "working", "asking": "needs you",
              "waiting": "your turn", "idle": "idle", "sleeping": "asleep", "leaving": "leaving"}
STATE_GLYPH = {"arriving": "→", "thinking": "…", "working": "⚙", "asking": "!", "waiting": "✓",
               "idle": "·", "sleeping": "z", "leaving": "←"}


class UI:
    """Everything the user controls (the app owns one)."""

    def __init__(self):
        self.selected = None         # session id
        self.panel = None            # None | "feed" | "chats"
        self.modal = None            # None | "help" | "details" | "picker" | "input" | "confirm" | "message"
        self.theme = "dark"
        self.motion = True
        self.paused = False
        self.missed = 0
        self.folder = None           # None = all folders
        self.picker = []             # [dict(label, path, crabs, active, hooked, own)]
        self.picker_idx = 0
        self.input = ""              # path input for "add folder"
        self.input_note = ""         # e.g. "relative to /launch/cwd"
        self.confirm = ""            # question text
        self.message = ("", "ui_text")
        self.toast = None            # (text, colour name, until_ms)
        self.input_title = "Add folder"
        self.input_mode = "say"      # "say" (P) | "add" (folder picker A)
        self.emoji_ok = True
        self.positions = {}          # sid -> [x%, y%] (tweened, for walking)
        self.last_frame_t = None


# ------------------------------------------------------------------ helpers
def dim(c):
    return None if c is None else (c[0] // 2, c[1] // 2, c[2] // 2)


def slot_offset(n, dx, dy=0.0):
    """Slot 1 at home; then alternate sides: 2 -> +1, 3 -> -1, 4 -> +2, ..."""
    if n <= 1:
        return 0.0, 0.0
    k = n // 2
    sign = 1 if n % 2 == 0 else -1
    return sign * k * dx, k * dy


def home_pct(layout, s):
    h = layout["homes"].get(s.role) or layout["homes"].get("plain") or [75, 80]
    if s.role == "plain":
        ox, oy = slot_offset(s.slot, float(layout.get("bench", {}).get("dx", 7)))
    else:
        sl = layout.get("slots", {})
        ox, oy = slot_offset(s.slot, float(sl.get("dx", 6)), float(sl.get("dy", 2)))
    return float(h[0]) + ox, float(h[1]) + oy


def crab_frame(s, sp, t_ms, motion, moving):
    """Which frame of the crab sprite to show (STYLE.md motion rates)."""
    ph = t_ms if motion else 0
    has = sp.frames.__contains__
    if moving and motion:
        return "walk_a" if (ph // 250) % 2 == 0 else "walk_b"
    st = s.state
    if st == "asking":
        return "ask" if not motion or (ph % 1000) < 750 else "idle"
    if s.chat == "talking":
        return "talk" if not motion or (ph // 500) % 2 == 0 else "idle"
    if st == "working":
        return "work_a" if not motion or (ph // 250) % 2 == 0 else "work_b"
    if st == "sleeping":
        return "sleep_b" if motion and has("sleep_b") and (ph // 2000) % 2 else "sleep"
    if st == "thinking" and has("think"):
        return "think"
    if st == "waiting" and has("done"):
        return "done"
    if motion and (ph % 4500) < 150:
        return "blink"
    return "idle"


def wrap(s, w, max_lines=3):
    words, lines, cur = T.safe(s).split(), [], ""
    for wd in words:
        cand = (cur + " " + wd) if cur else wd
        if T.width(cand) <= w:
            cur = cand
        else:
            if cur:
                lines.append(cur)
            cur = wd if T.width(wd) <= w else T.clip(wd, w)
        if len(lines) >= max_lines:
            break
    if cur and len(lines) < max_lines:
        lines.append(cur)
    if len(lines) == max_lines and len(" ".join(words)) > len(" ".join(lines)):
        lines[-1] = T.clip(lines[-1] + " …", w)
    return lines or [""]


# ------------------------------------------------------------------ main entry
def render(model, art, ui, cols, rows, now_ms=None, color="truecolor", ascii_only=False):
    now_ms = int(_time.time() * 1000) if now_ms is None else now_ms
    sc = Screen(cols, rows, color=color, ascii_only=ascii_only)
    C = art.palette.colors(ui.theme)
    if cols < MIN_TERM[0] or rows < MIN_TERM[1]:
        msg = "terminal too small"
        sc.text(max(0, (cols - T.width(msg)) // 2), rows // 2, msg, C["ui_text"], C["ui_bar_bg"], maxw=cols)
        return sc
    sc.fill(0, 0, cols, rows, bg=C["ui_bar_bg"])
    crabs = [s for s in model.visible(ui.folder)]
    ids = [s.id for s in crabs]
    if ui.selected not in ids:
        ui.selected = ids[0] if ids else None

    _top_bar(sc, model, ui, C, cols, now_ms)
    # body area inside the frame, above the hint row
    bx, by, bw, bh = 1, 1, cols - 2, rows - 4
    sc.frame(0, 0, cols, rows, fg=C["ui_border"], bg=C["ui_bar_bg"])
    _top_bar(sc, model, ui, C, cols, now_ms)
    sc._put(0, rows - 3, sc.box["lt"], C["ui_border"], C["ui_bar_bg"])
    sc._put(cols - 1, rows - 3, sc.box["rt"], C["ui_border"], C["ui_bar_bg"])
    sc.hline(1, rows - 3, cols - 2, fg=C["ui_border"], bg=C["ui_bar_bg"])
    _hints(sc, ui, C, cols, rows - 2)

    pw = 0
    if ui.panel and bw - 30 >= PANEL_MIN_ROOM_COLS:
        pw = max(24, min(48, bw // 3))
    rw = bw - pw
    if rw >= MIN_ROOM[0] and bh >= MIN_ROOM[1] // 2 + 2 and bh * 2 >= MIN_ROOM[1]:
        _room(sc, model, art, ui, C, crabs, bx, by, rw, bh, now_ms)
    else:
        _compact(sc, art, ui, C, crabs, bx, by, rw, bh, now_ms)
    if pw:
        px = bx + rw
        for y in range(by, by + bh):
            sc._put(px, y, sc.box["v"], C["ui_border"], C["ui_bar_bg"])
        (_feed if ui.panel == "feed" else _chats)(sc, model, ui, C, px + 1, by, pw - 1, bh)

    if ui.modal:
        _dim_all(sc, 1, 1, cols - 2, rows - 4)
        {"help": _help, "details": _details, "picker": _picker, "input": _input, "confirm": _confirm,
         "message": _message}.get(ui.modal, lambda *a: None)(sc, model, art, ui, C, cols, rows)
    return sc


def _dim_all(sc, x, y, w, h):
    for yy in range(max(0, y), min(sc.rows, y + h)):
        row = sc.cells[yy]
        for xx in range(max(0, x), min(sc.cols, x + w)):
            ch, fg, bg, b = row[xx]
            row[xx] = (ch, dim(fg), dim(bg), b)


# ------------------------------------------------------------------ bars
def _top_bar(sc, model, ui, C, cols, now_ms):
    bg = C["ui_bar_bg"]
    x = 2
    x += sc.text(x, 0, " Claw'd Studio ", C["ui_title"], bg, bold=True, maxw=cols - 4)
    segs = []
    n = len([s for s in model.visible(ui.folder) if s.state != "leaving"])
    need = len(model.needs_you(ui.folder))
    blink_on = not ui.motion or (now_ms % 1000) < 500
    counts = [("%d crab%s" % (n, "" if n == 1 else "s"), C["ui_title"], False)]
    if need:
        counts += [(" · ", C["ui_dim"], False),
                   (("● " if blink_on else "  ") + "%d needs you" % need, C["needs_you"], True)]
    folder = ("▸ " + T.safe(_basename(ui.folder))) if ui.folder else "all folders"
    folder_fg = C["ui_text"] if ui.folder else C["ui_dim"]
    clock = _time.strftime("%H:%M", _time.localtime(now_ms / 1000))
    room = cols - 2 - x - 2
    # drop order when narrow: clock, folder, counts (the title never drops)
    want_counts = sum(T.width(t) for t, _, _ in counts) + 3
    want_folder = T.width(folder) + 3
    want_clock = len(clock) + 3
    show_counts = room >= want_counts
    show_folder = room >= want_counts + want_folder
    show_clock = room >= want_counts + want_folder + want_clock
    if show_folder:
        x += 1
        x += sc.text(x, 0, " " + folder + " ", folder_fg, bg, maxw=cols - 3 - x)
    if show_counts:
        x += 1
        x += sc.text(x, 0, " ", None, bg)
        for t, fg, b in counts:
            x += sc.text(x, 0, t, fg, bg, bold=b, maxw=cols - 3 - x)
        sc.text(x, 0, " ", None, bg, maxw=cols - 3 - x)
    if show_clock:
        sc.text(cols - 3 - len(clock) - 1, 0, " " + clock + " ", C["ui_dim"], bg)


def _basename(p):
    parts = [x for x in (p or "").split("/") if x]
    return parts[-1] if parts else (p or "/")


HINTS = [("S", "folders"), ("←→", "select"), ("⏎", "details"), ("J", "jump"), ("P", "prompt"), ("N", "needs you"), ("F", "feed"),
         ("C", "chats"), ("T", "theme"), ("?", "help"), ("Q", "quit")]


def _hints(sc, ui, C, cols, y):
    bg = C["ui_bar_bg"]
    badges = []
    if ui.paused:
        badges.append((" PAUSED%s " % (" · %d new" % ui.missed if ui.missed else ""), C["ui_bar_bg"], C["ui_select"]))
    if not ui.motion:
        badges.append((" MOTION OFF ", C["ui_dim"], bg))
    if ui.toast and ui.toast[2] > _time.time() * 1000:
        badges.insert(0, (" " + T.clip(ui.toast[0], max(10, cols // 2)) + " ", C.get(ui.toast[1], C["ui_text"]), bg))
    bw = sum(T.width(b[0]) + 1 for b in badges)
    x, limit = 2, cols - 2 - bw
    items = HINTS if cols >= 70 else [("?", "help")]
    for key, label in items:
        need = T.width(key) + 1 + T.width(label) + 2
        if x + need > limit:
            break
        x += sc.text(x, y, key, C["ui_highlight"], bg, bold=True)
        x += sc.text(x, y, " " + label + "  ", C["ui_dim"], bg)
    bx = cols - 2 - bw
    for t, fg, b in badges:
        bx += sc.text(bx, y, t, fg, b) + 1


# ------------------------------------------------------------------ room
def _room(sc, model, art, ui, C, crabs, x0, y0, w, h, now_ms):
    L = A.layout_for(art.layout, w)
    pw, ph = w, h * 2
    px = Pixels(pw, ph, C.get("room_wall"))
    hz = int(ph * float(L.get("horizon", 55)) / 100)
    _tile(px, art.room_sprite(L.get("wall_tile")), 0, 0, pw, hz, C)
    px.rect(0, hz, pw, ph - hz, C.get("room_floor"))
    _tile(px, art.room_sprite(L.get("floor_tile")), 0, hz, pw, ph - hz, C)
    wain = art.room_sprite(L.get("wainscot_tile"))
    if wain:
        _tile(px, wain, 0, hz - wain.h, pw, wain.h, C)
    bb = art.room_sprite(L.get("baseboard_tile"))
    if bb:
        _tile(px, bb, 0, hz - 1, pw, bb.h, C)
    blink_b = ui.motion and (now_ms // 1000) % 2 == 1
    stations = [s for s in (L.get("stations") or []) if isinstance(s, dict)]
    stations.sort(key=lambda s: (s.get("z", 0), s.get("y", 0)))
    for st in stations:
        sp = art.room_sprite(st.get("sprite"))
        if not sp:
            continue
        fr = sp.frame("b" if blink_b and "b" in sp.frames else "a")
        ax, ay = _pct(st.get("x"), st.get("y"), pw, ph)
        px.blit(fr, ax - sp.anchor[0], ay - sp.anchor[1], C)

    # crabs: compute positions (tweened), draw back to front
    dt = 0.0 if ui.last_frame_t is None else max(0.0, min(0.5, (now_ms - ui.last_frame_t) / 1000.0))
    ui.last_frame_t = now_ms
    door = L.get("door") or [95, 75]
    placed = []
    for s in crabs:
        hx, hy = home_pct(L, s)
        if s.chat and s.chat_x is not None:
            tx, ty = s.chat_x, s.chat_y
        else:
            tx, ty = hx, hy
        k = max(0.0, min(1.0, (now_ms - s.since) / 2000.0))
        if s.state == "arriving":
            tx, ty = door[0] + (hx - door[0]) * k, door[1] + (hy - door[1]) * k
        elif s.state == "leaving":
            tx, ty = hx + (door[0] - hx) * k, hy + (door[1] - hy) * k
        pos = ui.positions.get(s.id)
        if pos is None or not ui.motion or s.state in ("arriving", "leaving"):
            pos = [tx, ty]
        else:
            step = WALK_SPEED * dt
            for i, t in ((0, tx), (1, ty)):
                d = t - pos[i]
                pos[i] = t if abs(d) <= step else pos[i] + (step if d > 0 else -step)
        ui.positions[s.id] = pos
        moving = s.state in ("arriving", "leaving") or abs(pos[0] - tx) > 0.01 or abs(pos[1] - ty) > 0.01
        placed.append((pos[1], s, pos, moving))
    for gone in set(ui.positions) - {s.id for s in crabs}:
        ui.positions.pop(gone, None)
    placed.sort(key=lambda p: p[0])
    boxes = []
    for _, s, pos, moving in placed:
        sp = art.crab(s.role)
        fx, fy = _pct(pos[0], pos[1], pw, ph)
        left, top = fx - sp.anchor[0], fy - sp.anchor[1]
        flip = s.face == "left" or (moving and s.state == "leaving")
        px.blit(sp.frame(crab_frame(s, sp, now_ms, ui.motion, moving)), left, top, C, flip=flip)
        if s.state == "working" and s.tool and not moving:
            pr = art.prop(s.tool)
            if pr:
                pf = "b" if ui.motion and (now_ms // 500) % 2 and "b" in pr.frames else ("a" if "a" in pr.frames else "idle")
                px.blit(pr.frame(pf), fx - pr.anchor[0], fy - pr.anchor[1], C)
        boxes.append((s, left, top, sp))
    sc.pixels(x0, y0, px, default_bg=C.get("room_floor"))

    # text overlays: labels, selection marker, bubbles (clamped inside the room)
    multi = model.multi_folder(ui.folder)
    for s, left, top, sp in boxes:
        cx = x0 + left + sp.w // 2
        label_y = y0 + (top + sp.h + 1) // 2
        label = s.shown_label + (("  " + _basename(s.cwd)) if multi and s.cwd else "")
        lw = min(sp.w + 4, T.width(T.safe(label)))
        lx = max(x0, min(x0 + w - lw, cx - lw // 2))
        if label_y < y0 + h:
            if s.id == ui.selected:
                sc.text(lx, label_y, label, C["ui_bar_bg"], C["ui_select"], maxw=lw)
            else:
                sc.text(lx, label_y, label, C["ui_dim"], keep_bg=True, maxw=lw)
        head_y = y0 + top // 2
        if s.id == ui.selected and (not ui.motion or (now_ms % 1000) < 600):
            sc.text(max(x0, min(x0 + w - 1, cx)), max(y0, head_y - 1), "▼", C["ui_select"], keep_bg=True)
        _bubble(sc, s, C, cx, head_y, x0, y0, w, h)


def _pct(x, y, pw, ph):
    try:
        return int(round(float(x) * pw / 100.0)), int(round(float(y) * ph / 100.0))
    except (TypeError, ValueError):
        return 0, 0


def _tile(px, sp, x, y, w, h, C):
    if not sp or w <= 0 or h <= 0:
        return
    fr = sp.frame("idle")
    for ty in range(y, y + h, sp.h) if "y" in sp.repeat else [y]:
        for tx in range(x, x + w, sp.w) if "x" in sp.repeat else [x]:
            rows = [r[:max(0, x + w - tx)] for r in fr[:max(0, y + h - ty)]]
            px.blit(rows, tx, ty, C)


def _bubble(sc, s, C, cx, head_y, x0, y0, w, h):
    text = s.text
    if not text:
        return
    asking = s.state == "asking" and not s.say
    talking = s.chat == "talking"
    lines = wrap(text, 26, 3)
    tw = max(T.width(l) for l in lines)
    bw, bh = tw + 4, len(lines) + 2
    bx = max(x0, min(x0 + w - bw, cx - bw // 2))
    by = head_y - bh - 1
    if by < y0:
        by = y0
    if bw > w or by + bh > y0 + h:
        return
    border = C["needs_you"] if asking else C["feed_chat"] if talking else C["ui_border"]
    fg = C["needs_you"] if asking else C["ui_text"]
    bg = C["ui_modal_bg"]
    sc.frame(bx, by, bw, bh, fg=border, bg=bg)
    for i, l in enumerate(lines):
        sc.fill(bx + 1, by + 1 + i, bw - 2, 1, bg=bg)
        sc.text(bx + 2, by + 1 + i, l, fg, bg, bold=asking, maxw=bw - 4)
    tail_x = max(bx + 1, min(bx + bw - 2, cx))
    if talking:
        for xx in range(bx + 1, bx + bw - 1):
            sc._put(xx, by + bh - 1, "▄" if not sc.ascii else "_", C["ui_text"], bg)
    sc._put(tail_x, by + bh - 1, ("v" if sc.ascii else "▼") if (asking or talking) else ("+" if sc.ascii else "┬"),
            C["feed_chat"] if talking else border, bg)
    if not (asking or talking) and by + bh < y0 + h:
        sc._put(tail_x, by + bh, "'" if sc.ascii else "╵", border, sc.bg_at(tail_x, by + bh))


# ------------------------------------------------------------------ compact list
def _compact(sc, art, ui, C, crabs, x0, y0, w, h, now_ms):
    bg = C["ui_bar_bg"]
    if not crabs:
        sc.text(x0 + 1, y0, "no crabs yet: start Claude Code in a hooked folder", C["ui_dim"], bg, maxw=w - 2)
        return
    sel = [s.id for s in crabs].index(ui.selected) if ui.selected in [s.id for s in crabs] else 0
    row_h = 2 if h >= len(crabs) * 2 else 1
    per_page = max(1, h // row_h)
    first = max(0, min(sel - per_page // 2, len(crabs) - per_page))
    for i, s in enumerate(crabs[first:first + per_page]):
        y = y0 + i * row_h
        selected = s.id == ui.selected
        rbg = C["ui_select"] if selected else bg
        rfg = C["ui_bar_bg"] if selected else C["ui_text"]
        sc.fill(x0, y, w, row_h, bg=rbg)
        x = x0 + 1
        if row_h == 2 and w >= 40:
            sp = art.crab(s.role)
            mini = _mini(sp.frame(crab_frame(s, sp, now_ms, ui.motion, False)), 6, 4, C)
            sc.pixels(x, y, mini, default_bg=rbg)
            x += 7
        x += sc.text(x, y, s.shown_label + " ", rfg, rbg, bold=True, maxw=max(0, min(16, x0 + w - x)))
        word = STATE_WORD.get(s.state, s.state)
        need = s.state == "asking"
        sfg = C["needs_you"] if need and not selected else rfg if selected else C["ui_dim"]
        x += sc.text(x, y, STATE_GLYPH.get(s.state, "·") + " " + word + "  ", sfg, rbg, bold=need, maxw=max(0, x0 + w - x))
        if s.state == "working" and s.tool:
            x += sc.text(x, y, s.tool + " ", rfg if selected else C.get("feed_" + s.tool, C["ui_text"]), rbg,
                         maxw=max(0, x0 + w - x))
        if s.text:
            sc.text(x, y, s.text, rfg if selected else C["ui_dim"], rbg, maxw=max(0, x0 + w - x - 1))


def _mini(frame, cw, chh, C):
    """Downsample a sprite frame to cw x (2*chh) pixels (nearest), colours resolved."""
    fh, fw = len(frame), len(frame[0]) if frame else 0
    out = Pixels(cw, chh * 2)
    if not fw:
        return out
    for y in range(chh * 2):
        for x in range(cw):
            name = frame[min(fh - 1, y * fh // (chh * 2))][min(fw - 1, x * fw // cw)]
            out.px[y][x] = C.get(name) if name else None
    return out


# ------------------------------------------------------------------ panels
def _feed(sc, model, ui, C, x0, y0, w, h):
    bg = C["ui_bar_bg"]
    sc.text(x0 + 1, y0, "Activity", C["ui_dim"], bg, bold=True, maxw=w - 2)
    items = [e for e in model.feed if ui.folder is None or _cwd_of(model, e) == ui.folder]
    rows = items[-(h - 1):] if h > 1 else []
    for i, e in enumerate(reversed(rows)):
        y = y0 + 1 + i
        x = x0 + 1
        x += sc.text(x, y, _time.strftime("%H:%M:%S ", _time.localtime(e["ts"] / 1000)), C["ui_dim"], bg, maxw=w - 2)
        tool = e.get("tool") if e.get("tool") in ("read", "edit", "bash", "web", "agent", "chat", "other") else "other"
        if e.get("ok") is False or e["event"] == "PostToolUseFailure":
            x += sc.text(x, y, "✗ ", C["ui_err"], bg, maxw=max(0, x0 + w - x))
        else:
            x += sc.text(x, y, "● ", C["feed_" + tool] if e["event"] == "PreToolUse" else C["ui_dim"], bg,
                         maxw=max(0, x0 + w - x))
        s = model.sessions.get(e["session"])
        who = s.shown_label if s else "gone"
        x += sc.text(x, y, who + " ", C["ui_text"], bg, maxw=max(0, x0 + w - x))
        what = _event_text(e)
        sc.text(x, y, what, C["ui_dim"], bg, maxw=max(0, x0 + w - x - 1))


def _cwd_of(model, e):
    s = model.sessions.get(e["session"])
    return s.cwd if s else None


def _event_text(e):
    ev = e["event"]
    if ev == "PreToolUse":
        return ((e.get("tool_name") or e.get("tool") or "tool") + " " + (e.get("target") or "")).strip()
    return {"Stop": "done, your turn", "Notification": "needs you", "SessionStart": "joined",
            "SessionEnd": "left", "UserPromptSubmit": "new prompt", "PostToolUseFailure": "tool failed"}.get(ev, ev)


def _chats(sc, model, ui, C, x0, y0, w, h):
    bg = C["ui_bar_bg"]
    sc.text(x0 + 1, y0, "Chats", C["ui_dim"], bg, bold=True, maxw=w - 2)
    y = y0 + 1
    for c in reversed(model.chats):
        if y + 1 >= y0 + h:
            break
        a = model.sessions.get(c["from"])
        b = model.sessions.get(c["to"]) if c["to"] else None
        if ui.folder is not None and not ((a and a.cwd == ui.folder) or (b and b.cwd == ui.folder)):
            continue
        x = x0 + 1
        x += sc.text(x, y, a.shown_label if a else "gone", C["ui_text"], bg, maxw=max(0, x0 + w - x))
        x += sc.text(x, y, " → ", C["feed_chat"], bg, maxw=max(0, x0 + w - x))
        sc.text(x, y, b.shown_label if b else (c.get("to_raw") or "?"), C["ui_text"], bg, maxw=max(0, x0 + w - x - 1))
        sc.text(x0 + 3, y + 1, c["say"], C["ui_dim"], bg, maxw=w - 4)
        y += 2
    if not model.chats:
        sc.text(x0 + 1, y, "no chats yet", C["ui_dim"], bg, maxw=w - 2)


# ------------------------------------------------------------------ modals
def _modal_box(sc, C, cols, rows, w, h, title, footer=None):
    w, h = min(w, cols - 2), min(h, rows - 2)
    x, y = (cols - w) // 2, (rows - h) // 2
    sc.fill(x, y, w, h, bg=C["ui_modal_bg"])
    sc.frame(x, y, w, h, fg=C["ui_border"], bg=C["ui_modal_bg"], title=title, title_fg=C["ui_title"], footer=footer)
    return x, y, w, h


HELP = [("Moving around", [("← → h l", "select previous / next crab"), ("Tab", "next crab"), ("N", "next crab that needs you"),
                           ("Enter", "details for the selected crab")]),
        ("herdr", [("J", "jump to the crab's pane"), ("P", "prompt the crab (asks first)")]),
        ("Views", [("S", "pick the folder to watch"), ("F", "activity feed"), ("C", "chat history"),
                   ("T", "theme: auto, dark, light"), ("M", "motion on / off"), ("Space", "pause / resume")]),
        ("", [("Esc", "close"), ("Q", "quit")])]


def _help(sc, model, art, ui, C, cols, rows):
    n = sum(len(sec) + (2 if t else 1) for t, sec in HELP) + (2 if art.problems else 0)
    x, y, w, h = _modal_box(sc, C, cols, rows, 56, n + 2, "Help", "Esc close")
    bg = C["ui_modal_bg"]
    yy = y + 1
    for title, items in HELP:
        if title and yy < y + h - 1:
            sc.text(x + 2, yy, title, C["ui_dim"], bg, maxw=w - 4)
            yy += 1
        for key, desc in items:
            if yy >= y + h - 1:
                break
            kw = min(12, w // 3)
            sc.text(x + 2 + max(0, kw - T.width(key)), yy, key, C["ui_highlight"], bg, bold=True, maxw=kw)
            sc.text(x + 4 + kw, yy, desc, C["ui_text"], bg, maxw=max(0, w - kw - 6))
            yy += 1
        yy += 1
    if art.problems and yy < y + h - 1:
        sc.text(x + 2, yy, "art: %d problem(s), first: %s" % (len(art.problems), art.problems[0]), C["ui_err"], bg, maxw=w - 4)


def _details(sc, model, art, ui, C, cols, rows):
    s = model.sessions.get(ui.selected)
    x, y, w, h = _modal_box(sc, C, cols, rows, 70, 22, "Details", "Esc close")
    bg = C["ui_modal_bg"]
    if not s:
        sc.text(x + 2, y + 1, "no crab selected", C["ui_dim"], bg, maxw=w - 4)
        return
    head = s.shown_label + ("  " + s.name if s.name else "")
    sc.text(x + 2, y + 1, head, C["ui_title"], bg, bold=True, maxw=w - 4)
    sc.text(x + 2, y + 2, "folder " + (s.cwd or "?"), C["ui_dim"], bg, maxw=w - 4)
    line = STATE_WORD.get(s.state, s.state)
    xx = x + 2 + sc.text(x + 2, y + 3, line, C["needs_you"] if s.state == "asking" else C["ui_text"], bg, maxw=w - 4)
    if s.tool:
        xx += sc.text(xx, y + 3, " · " + s.tool, C.get("feed_" + s.tool, C["ui_text"]), bg, maxw=max(0, x + w - 2 - xx))
    if s.text:
        sc.text(xx, y + 3, " · " + s.text, C["ui_dim"], bg, maxw=max(0, x + w - 2 - xx))
    sc.text(x + 2, y + 5, "Last events", C["ui_dim"], bg, maxw=w - 4)
    for i, e in enumerate(reversed(s.events)):
        yy = y + 6 + i
        if yy >= y + h - 1:
            break
        xx = x + 2
        xx += sc.text(xx, yy, _time.strftime("%H:%M:%S ", _time.localtime(e["ts"] / 1000)), C["ui_dim"], bg, maxw=w - 4)
        tool = e.get("tool") if e.get("tool") in ("read", "edit", "bash", "web", "agent", "chat", "other") else None
        xx += sc.text(xx, yy, "●  " if tool else "   ", C.get("feed_%s" % tool, C["ui_dim"]), bg, maxw=max(0, x + w - 2 - xx))
        sc.text(xx, yy, _event_text(e), C["ui_text"], bg, maxw=max(0, x + w - 2 - xx))


def _picker(sc, model, art, ui, C, cols, rows):
    n = len(ui.picker)
    x, y, w, h = _modal_box(sc, C, cols, rows, 60, n + 5, "Watch folder", "↑↓ move  ⏎ watch  A add  D unhook  Esc")
    bg = C["ui_modal_bg"]
    vis = max(1, h - 4)
    first = max(0, min(ui.picker_idx - vis // 2, n - vis))
    for i, e in enumerate(ui.picker[first:first + vis]):
        idx = first + i
        yy = y + 1 + i
        cur = idx == ui.picker_idx
        rbg = C["ui_bar_bg"] if cur else bg
        sc.fill(x + 1, yy, w - 2, 1, bg=rbg)
        sc.text(x + 2, yy, "▸ " if cur else "  ", C["ui_highlight"], rbg)
        if e.get("add"):
            sc.text(x + 4, yy, "+ Add folder…", C["ui_highlight"], rbg, bold=cur, maxw=w - 6)
            continue
        right = "%d crab%s" % (e["crabs"], "" if e["crabs"] == 1 else "s")
        if e.get("hooked") and not e["crabs"]:
            right += " · hooked"
        rw = T.width(right)
        sc.text(x + w - 3 - rw, yy, right, C["ui_dim"], rbg)
        mark_x = x + w - 6 - rw
        if e.get("path") is not None:
            sc.text(mark_x, yy, "●" if e["crabs"] else "○", C["ui_ok"] if e["crabs"] else C["ui_dim"], rbg)
        sc.text(x + 4, yy, e["label"], C["ui_text"], rbg, bold=cur, maxw=max(0, mark_x - x - 5))
    if ui.message[0]:
        sc.text(x + 2, y + h - 2, ui.message[0], C.get(ui.message[1], C["ui_text"]), bg, maxw=w - 4)


def _input(sc, model, art, ui, C, cols, rows):
    x, y, w, h = _modal_box(sc, C, cols, rows, 70, 7, ui.input_title,
                            "Tab complete  ⏎ next  Esc cancel" if ui.input_mode == "add" else "⏎ review  Esc cancel")
    bg = C["ui_modal_bg"]
    sc.text(x + 2, y + 1, ui.input_note, C["ui_dim"], bg, maxw=w - 4)
    field = w - 4
    shown = T.safe(ui.input)
    while T.width(shown) > field - 1 and shown:
        shown = shown[1:]
    sc.fill(x + 2, y + 3, field, 1, bg=C["ui_bar_bg"])
    used = sc.text(x + 2, y + 3, shown, C["ui_text"], C["ui_bar_bg"], maxw=field - 1)
    sc.text(x + 2 + used, y + 3, "▏" if not sc.ascii else "_", C["ui_highlight"], C["ui_bar_bg"])
    if ui.message[0]:
        sc.text(x + 2, y + 5, ui.message[0], C.get(ui.message[1], C["ui_text"]), bg, maxw=w - 4)


def _confirm(sc, model, art, ui, C, cols, rows):
    lines = wrap(ui.confirm, 64, 4)
    x, y, w, h = _modal_box(sc, C, cols, rows, 70, len(lines) + 4, "Confirm", "y yes  N no")
    bg = C["ui_modal_bg"]
    for i, l in enumerate(lines):
        sc.text(x + 2, y + 1 + i, l, C["ui_text"], bg, maxw=w - 4)
    sc.text(x + 2, y + 2 + len(lines), "y/N", C["ui_highlight"], bg, bold=True)


def _message(sc, model, art, ui, C, cols, rows):
    text, color = ui.message
    lines = []
    for para in T.safe(text).split("  "):
        lines += wrap(para, 64, 6)
    lines = lines[:10]
    x, y, w, h = _modal_box(sc, C, cols, rows, 70, len(lines) + 3, "visual-claude", "any key")
    bg = C["ui_modal_bg"]
    for i, l in enumerate(lines):
        sc.text(x + 2, y + 1 + i, l, C.get(color, C["ui_text"]), bg, maxw=w - 4)
