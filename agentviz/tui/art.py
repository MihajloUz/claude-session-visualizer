"""Loads the designer's pixel art (agentviz/tui/art/): palette, crab and prop sprites, room tiles, layout.

Sprite file format (crabs/*.txt, props/*.txt, room/**/*.txt):
    # comment
    @legend x=color_name      optional per-file extra pixel chars
    @anchor X Y               optional anchor pixel (default: bottom-centre)
    @repeat x|y|xy            optional, for room tiles
    @frame NAME
    <exactly H rows of exactly W chars; '.' is transparent>
Every frame in a file has the same size. Unknown chars, ragged rows or mixed sizes raise ArtError(file:line).
"""
import json
import os

ART_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "art")
ROLES = ("coder", "reviewer", "designer", "joker", "planner", "tester", "debugger", "researcher", "docs",
         "security", "devops", "coordinator", "plain")
PROP_TOOLS = ("read", "edit", "bash", "web", "agent", "chat", "other")
UI_COLORS = ("ui_border", "ui_title", "ui_bar_bg", "ui_text", "ui_dim", "ui_highlight", "needs_you",
             "ui_select", "ui_modal_bg", "ui_ok", "ui_err",
             "feed_read", "feed_edit", "feed_bash", "feed_web", "feed_agent", "feed_chat", "feed_other",
             "room_wall", "room_floor", "room_line")


class ArtError(Exception):
    pass


def hex_rgb(h, where):
    if not (isinstance(h, str) and len(h) == 7 and h[0] == "#"):
        raise ArtError("%s: bad colour %r" % (where, h))
    try:
        return tuple(int(h[i:i + 2], 16) for i in (1, 3, 5))
    except ValueError:
        raise ArtError("%s: bad colour %r" % (where, h))


class Palette:
    def __init__(self, chars, themes):
        self.chars = chars            # pixel char -> colour name
        self.themes = themes          # theme -> {colour name -> (r, g, b)}

    def colors(self, theme):
        return self.themes.get(theme) or self.themes["dark"]


def load_palette(path):
    try:
        with open(path, encoding="utf-8") as f:
            d = json.load(f)
    except (OSError, ValueError) as e:
        raise ArtError("%s: %s" % (path, e))
    if not isinstance(d, dict) or not isinstance(d.get("chars"), dict):
        raise ArtError("%s: needs a \"chars\" object" % path)
    chars = {}
    for c, name in d["chars"].items():
        if not (isinstance(c, str) and len(c) == 1 and c != "." and isinstance(name, str)):
            raise ArtError("%s: bad chars entry %r" % (path, c))
        chars[c] = name
    themes = {}
    for theme in ("dark", "light"):
        t = d.get(theme)
        if not isinstance(t, dict):
            raise ArtError("%s: missing theme %r" % (path, theme))
        themes[theme] = {k: hex_rgb(v, "%s %s.%s" % (path, theme, k)) for k, v in t.items()}
    for theme, t in themes.items():
        missing = sorted(set(chars.values()) - set(t))
        if missing:
            raise ArtError("%s: theme %s lacks colours %s" % (path, theme, ", ".join(missing)))
    return Palette(chars, themes)


class Sprite:
    """frames: name -> list of rows; each row a list of colour names (None = transparent)."""

    def __init__(self, name, w, h, frames, anchor=None, repeat="xy"):
        self.name, self.w, self.h, self.frames = name, w, h, frames
        self.anchor = anchor or (w // 2, h - 1)
        self.repeat = repeat

    def frame(self, name, fallback="idle"):
        return self.frames.get(name) or self.frames.get(fallback) or next(iter(self.frames.values()))


def parse_sprite(text, chars, where="<sprite>"):
    legend = dict(chars)
    frames, order = {}, []
    anchor, repeat, cur, size = None, "xy", None, None

    def finish():
        if cur is None:
            return
        name, rows, start = cur
        if not rows:
            raise ArtError("%s:%d: frame %r is empty" % (where, start, name))
        nonlocal size
        h, w = len(rows), len(rows[0][1])
        if size is None:
            size = (w, h)
        elif size != (w, h):
            raise ArtError("%s:%d: frame %r is %dx%d, other frames are %dx%d" % (where, start, name, w, h, *size))
        frames[name] = [[None if c == "." else legend[c] for c in r] for _, r in rows]

    for n, raw in enumerate(text.splitlines(), 1):
        line = raw.rstrip("\r\n").rstrip()
        if not line or line.startswith("#"):
            continue
        if line.startswith("@"):
            word, _, arg = line[1:].partition(" ")
            arg = arg.strip()
            if word == "frame":
                finish()
                if not arg:
                    raise ArtError("%s:%d: @frame needs a name" % (where, n))
                if arg in frames or any(c[0] == arg for c in order):
                    raise ArtError("%s:%d: duplicate frame %r" % (where, n, arg))
                cur = (arg, [], n)
                order.append((arg,))
            elif word == "legend":
                for pair in arg.split():
                    c, _, name = pair.partition("=")
                    if len(c) != 1 or c == "." or not name:
                        raise ArtError("%s:%d: bad @legend %r" % (where, n, pair))
                    legend[c] = name
            elif word == "anchor":
                try:
                    ax, ay = (int(v) for v in arg.split())
                except ValueError:
                    raise ArtError("%s:%d: @anchor needs two integers" % (where, n))
                anchor = (ax, ay)
            elif word == "repeat":
                if arg not in ("x", "y", "xy"):
                    raise ArtError("%s:%d: @repeat must be x, y or xy" % (where, n))
                repeat = arg
            else:
                raise ArtError("%s:%d: unknown directive @%s" % (where, n, word))
            continue
        if cur is None:
            raise ArtError("%s:%d: pixels before any @frame" % (where, n))
        for col, c in enumerate(line):
            if c != "." and c not in legend:
                raise ArtError("%s:%d:%d: unknown pixel char %r" % (where, n, col + 1, c))
        rows = cur[1]
        if rows and len(line) != len(rows[0][1]):
            raise ArtError("%s:%d: row is %d wide, frame %r rows are %d wide" % (where, n, len(line), cur[0], len(rows[0][1])))
        rows.append((n, line))
    finish()
    if not frames:
        raise ArtError("%s: no frames" % where)
    w, h = size
    if anchor and not (0 <= anchor[0] < w and 0 <= anchor[1] < h):
        raise ArtError("%s: @anchor %s outside %dx%d" % (where, anchor, w, h))
    return Sprite(where, w, h, frames, anchor, repeat)


def load_sprite(path, chars):
    try:
        with open(path, encoding="utf-8") as f:
            text = f.read()
    except (OSError, UnicodeDecodeError) as e:
        raise ArtError("%s: %s" % (path, e))
    return parse_sprite(text, chars, path)


# ------------------------------------------------------------------ layout
DEFAULT_LAYOUT = {
    "base": [160, 90], "horizon": 55, "wall_tile": None, "floor_tile": None, "stations": [],
    # same numbers as the web CSS (--home-x/--home-y, feet position in % of the room)
    "homes": {"coder": [19, 76], "reviewer": [40, 75], "designer": [55, 76], "joker": [47, 93],
              "planner": [30, 70], "tester": [65, 70], "debugger": [10, 88], "researcher": [28, 88],
              "docs": [62, 88], "security": [88, 72], "devops": [80, 88], "coordinator": [50, 66],
              "plain": [75, 80]},
    "bench": {"dx": 7}, "slots": {"dx": 6, "dy": 2}, "door": [94, 74], "tiers": [],
}


def load_layout(path):
    if not os.path.exists(path):
        return dict(DEFAULT_LAYOUT)
    try:
        with open(path, encoding="utf-8") as f:
            d = json.load(f)
    except (OSError, ValueError) as e:
        raise ArtError("%s: %s" % (path, e))
    if not isinstance(d, dict):
        raise ArtError("%s: not an object" % path)
    out = dict(DEFAULT_LAYOUT)
    out.update(d)
    homes = dict(DEFAULT_LAYOUT["homes"])
    homes.update(d.get("homes") or {})
    out["homes"] = homes
    tiers = d.get("tiers") or []
    if not isinstance(tiers, list) or not all(isinstance(t, dict) and isinstance(t.get("min_cols"), int) for t in tiers):
        raise ArtError("%s: \"tiers\" must be a list of objects with integer min_cols" % path)
    return out


def layout_for(layout, cols):
    """The top-level layout with the largest tier whose min_cols fits merged over it."""
    fit = [t for t in layout.get("tiers", []) if t["min_cols"] <= cols]
    if not fit:
        return layout
    tier = max(fit, key=lambda t: t["min_cols"])
    out = dict(layout)
    for k, v in tier.items():
        if k == "homes":
            h = dict(layout["homes"])
            h.update(v)
            out["homes"] = h
        elif k != "min_cols":
            out[k] = v
    return out


# ------------------------------------------------------------------ stubs (no art dir / partial art)
_STUB_CRAB = """@frame idle
....................
....................
....................
....................
....................
....................
....................
....................
....rrrrrrrrrrrr....
....rrkrrrrrrkrr....
..rrrrrrrrrrrrrrrr..
....rrrrrrrrrrrr....
....rrrrrrrrrrrr....
....rrrrrrrrrrrr....
.....r.r....r.r.....
.....r.r....r.r.....
"""
_STUB_PALETTE = Palette({"r": "body", "k": "eye", "a": "needs_you"}, {
    t: {"body": (0xD9, 0x77, 0x57), "eye": (0x1a, 0x1a, 0x1a), "needs_you": (0xff, 0x8a, 0x1f)} for t in ("dark", "light")})

_UI_DEFAULTS = {
    "dark": {"ui_border": "#5c5f66", "ui_title": "#d97757", "ui_bar_bg": "#1e1f22", "ui_text": "#d8d8d8",
             "ui_dim": "#8a8d93", "ui_highlight": "#6aa9e0", "needs_you": "#ff8a1f", "ui_select": "#e8e8e8",
             "ui_modal_bg": "#26282c", "ui_ok": "#7cc47f", "ui_err": "#e06c6c",
             "feed_read": "#6aa9e0", "feed_edit": "#d9b45a", "feed_bash": "#7cc47f", "feed_web": "#9a8cd8",
             "feed_agent": "#4fb8b0", "feed_chat": "#e0a3c8", "feed_other": "#8a8d93",
             "room_wall": "#3a3530", "room_floor": "#5a4632", "room_line": "#4a3a2a"},
    "light": {"ui_border": "#b8b2a7", "ui_title": "#b85c3e", "ui_bar_bg": "#efe9df", "ui_text": "#2b2b2b",
              "ui_dim": "#7a756c", "ui_highlight": "#2f6fae", "needs_you": "#e06a00", "ui_select": "#111111",
              "ui_modal_bg": "#faf6ee", "ui_ok": "#3d8a42", "ui_err": "#b83b3b",
              "feed_read": "#2f6fae", "feed_edit": "#9a7310", "feed_bash": "#3d8a42", "feed_web": "#5e4fb0",
              "feed_agent": "#1f8079", "feed_chat": "#a8527f", "feed_other": "#7a756c",
              "room_wall": "#efe6d6", "room_floor": "#d9c3a0", "room_line": "#cbb38c"},
}


class Art:
    """Everything the renderer needs. Missing pieces fall back (role -> plain, frame -> idle, no art -> stubs)."""

    def __init__(self, art_dir=ART_DIR, strict=False):
        self.dir = art_dir
        self.problems = []           # non-fatal load errors (shown in the help overlay)
        try:
            self.palette = load_palette(os.path.join(art_dir, "palette.json"))
        except ArtError as e:
            if strict:
                raise
            self.problems.append(str(e))
            self.palette = _STUB_PALETTE
        for theme in ("dark", "light"):
            t = self.palette.themes.setdefault(theme, {})
            for k, v in _UI_DEFAULTS[theme].items():
                t.setdefault(k, hex_rgb(v, "defaults"))
        self.crabs = self._load_dir("crabs", ROLES, strict)
        if "plain" not in self.crabs:
            self.crabs["plain"] = parse_sprite(_STUB_CRAB, self.palette.chars | {"r": "body", "k": "eye"}, "<stub crab>")
        self.props = self._load_dir("props", PROP_TOOLS, strict)
        try:
            self.layout = load_layout(os.path.join(art_dir, "room", "layout.json"))
        except ArtError as e:
            if strict:
                raise
            self.problems.append(str(e))
            self.layout = dict(DEFAULT_LAYOUT)
        self.room = {}               # sprite path (relative to art dir) -> Sprite, loaded on demand
        self.strict = strict

    def _load_dir(self, sub, names, strict):
        out = {}
        for n in names:
            p = os.path.join(self.dir, sub, n + ".txt")
            if not os.path.exists(p):
                continue
            try:
                out[n] = load_sprite(p, self.palette.chars)
            except ArtError as e:
                if strict:
                    raise
                self.problems.append(str(e))
        return out

    def crab(self, role):
        return self.crabs.get(role) or self.crabs["plain"]

    def prop(self, tool):
        return self.props.get(tool)

    def room_sprite(self, rel):
        """A room sprite by layout-relative path (e.g. 'room/desk.txt' or 'desk'), or None."""
        if not isinstance(rel, str) or not rel:
            return None
        if rel not in self.room:
            cands = [rel, rel + ".txt", os.path.join("room", rel + ".txt"), os.path.join("room", "stations", rel + ".txt"),
                     os.path.join("room", "tiles", rel + ".txt")]
            sp = None
            for c in cands:
                p = os.path.normpath(os.path.join(self.dir, c))
                if not p.startswith(os.path.normpath(self.dir) + os.sep):    # stay inside the art dir
                    continue
                if os.path.isfile(p):
                    try:
                        sp = load_sprite(p, self.palette.chars)
                    except ArtError as e:
                        if self.strict:
                            raise
                        self.problems.append(str(e))
                    break
            self.room[rel] = sp
        return self.room[rel]
