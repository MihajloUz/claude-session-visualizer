"""Cell grid + pixel buffer + diff-based ANSI output.

Screen.text() is the only way text gets into a cell, and it sanitizes and clips everything (see text.py).
The other writers only place fixed, known glyphs (box drawing, half blocks). render() emits only the
cells that changed since the previous frame.
"""
from . import text as T

ESC = "\x1b["
UPPER = "▀"
BOX = {"tl": "╭", "tr": "╮", "bl": "╰", "br": "╯", "h": "─", "v": "│", "lt": "├", "rt": "┤"}
BOX_ASCII = {"tl": "+", "tr": "+", "bl": "+", "br": "+", "h": "-", "v": "|", "lt": "+", "rt": "+"}
WIDE_TAIL = ""   # marker for the right half of a 2-cell character


def to256(c):
    """Nearest xterm-256 colour index for (r, g, b)."""
    r, g, b = c
    def cube(v):
        return 0 if v < 48 else 1 if v < 115 else (v - 35) // 40
    ci = 16 + 36 * cube(r) + 6 * cube(g) + cube(b)
    steps = [0, 95, 135, 175, 215, 255]
    cr, cg, cb = steps[cube(r)], steps[cube(g)], steps[cube(b)]
    gray = round((r + g + b) / 3)
    gi = 232 + max(0, min(23, (gray - 8) // 10))
    gv = 8 + 10 * (gi - 232)
    d_cube = (cr - r) ** 2 + (cg - g) ** 2 + (cb - b) ** 2
    d_gray = (gv - r) ** 2 + (gv - g) ** 2 + (gv - b) ** 2
    return gi if d_gray < d_cube else ci


class Pixels:
    """An RGB framebuffer; None = transparent (shows the cell background)."""

    def __init__(self, w, h, fill=None):
        self.w, self.h = max(0, w), max(0, h)
        self.px = [[fill] * self.w for _ in range(self.h)]

    def set(self, x, y, c):
        if 0 <= x < self.w and 0 <= y < self.h and c is not None:
            self.px[y][x] = c

    def rect(self, x, y, w, h, c):
        for yy in range(max(0, y), min(self.h, y + h)):
            row = self.px[yy]
            for xx in range(max(0, x), min(self.w, x + w)):
                row[xx] = c

    def blit(self, frame, x, y, colors, flip=False):
        """Draw a sprite frame (rows of colour names / None) with its top-left at (x, y)."""
        for dy, row in enumerate(frame):
            yy = y + dy
            if yy < 0 or yy >= self.h:
                continue
            n = len(row)
            for dx in range(n):
                name = row[n - 1 - dx] if flip else row[dx]
                if name is None:
                    continue
                xx = x + dx
                if 0 <= xx < self.w:
                    c = colors.get(name)
                    if c is not None:
                        self.px[yy][xx] = c


class Screen:
    def __init__(self, cols, rows, color="truecolor", ascii_only=False):
        self.cols, self.rows = max(0, cols), max(0, rows)
        self.color = color                    # "truecolor" | "256" | "none"
        self.ascii = ascii_only
        self.box = BOX_ASCII if ascii_only else BOX
        self.clear()

    def clear(self, bg=None):
        self.cells = [[(" ", None, bg, False) for _ in range(self.cols)] for _ in range(self.rows)]

    def _put(self, x, y, ch, fg, bg, bold=False):
        if 0 <= x < self.cols and 0 <= y < self.rows:
            row = self.cells[y]
            # Overwriting half of a wide char blanks its other half.
            old = row[x][0]
            if old == WIDE_TAIL and x > 0:
                p = row[x - 1]
                row[x - 1] = (" ", p[1], p[2], p[3])
            elif x + 1 < self.cols and row[x + 1][0] == WIDE_TAIL:
                n = row[x + 1]
                row[x + 1] = (" ", n[1], n[2], n[3])
            row[x] = (ch, fg, bg, bold)

    def bg_at(self, x, y):
        if 0 <= x < self.cols and 0 <= y < self.rows:
            return self.cells[y][x][2]
        return None

    # ---------------------------------------------------------------- the only text entry point
    def text(self, x, y, s, fg=None, bg=None, bold=False, maxw=None, keep_bg=False):
        """Write sanitized, width-clipped text. Returns the number of cells used."""
        if y < 0 or y >= self.rows or x >= self.cols:
            return 0
        limit = self.cols - x if maxw is None else min(maxw, self.cols - x)
        if x < 0:
            limit += x
        s = T.clip(s, max(0, limit))
        if self.ascii:
            s = T.clip(T.asciify(s), max(0, limit), ellipsis="...")
        used = 0
        for ch in s:
            w = T.char_width(ch)
            cx = x + used
            b = self.bg_at(cx, y) if keep_bg else bg
            if w == 2:
                if cx + 1 >= self.cols or used + 2 > limit:
                    self._put(cx, y, " ", fg, b, bold)     # never split a wide char: pad
                    used += 1
                    break
                self._put(cx, y, ch, fg, b, bold)
                self._put(cx + 1, y, WIDE_TAIL, fg, self.bg_at(cx + 1, y) if keep_bg else bg, bold)
            else:
                self._put(cx, y, ch, fg, b, bold)
            used += w
        return used

    # ---------------------------------------------------------------- fixed glyphs only
    def fill(self, x, y, w, h, fg=None, bg=None):
        for yy in range(max(0, y), min(self.rows, y + h)):
            for xx in range(max(0, x), min(self.cols, x + w)):
                self._put(xx, yy, " ", fg, bg)

    def hline(self, x, y, w, fg=None, bg=None, ch="h"):
        for xx in range(x, x + w):
            self._put(xx, y, self.box[ch], fg, bg)

    def frame(self, x, y, w, h, fg=None, bg=None, title=None, title_fg=None, footer=None):
        """Rounded box. Title/footer go through text() (sanitized)."""
        if w < 2 or h < 2:
            return
        b = self.box
        self._put(x, y, b["tl"], fg, bg)
        self._put(x + w - 1, y, b["tr"], fg, bg)
        self._put(x, y + h - 1, b["bl"], fg, bg)
        self._put(x + w - 1, y + h - 1, b["br"], fg, bg)
        for xx in range(x + 1, x + w - 1):
            self._put(xx, y, b["h"], fg, bg)
            self._put(xx, y + h - 1, b["h"], fg, bg)
        for yy in range(y + 1, y + h - 1):
            self._put(x, yy, b["v"], fg, bg)
            self._put(x + w - 1, yy, b["v"], fg, bg)
        if title and w > 6:
            self.text(x + 2, y, " " + title + " ", title_fg or fg, bg, bold=True, maxw=w - 4)
        if footer and w > 6:
            self.text(x + 2, y + h - 1, " " + footer + " ", fg, bg, maxw=w - 4)

    def pixels(self, x0, y0, px, default_bg=None):
        """Paint a Pixels buffer as half-blocks: one cell = 2 vertical pixels."""
        for cy in range(px.h // 2):
            y = y0 + cy
            if y < 0 or y >= self.rows:
                continue
            top_row, bot_row = px.px[2 * cy], px.px[2 * cy + 1]
            for cx in range(px.w):
                x = x0 + cx
                if x < 0 or x >= self.cols:
                    continue
                top, bot = top_row[cx], bot_row[cx]
                if top is None and bot is None:
                    self._put(x, y, " ", None, default_bg)
                elif self.ascii or self.color == "none":
                    self._put(x, y, "#" if self.ascii else "█", None, default_bg)
                elif top == bot:
                    self._put(x, y, " ", None, top)
                else:
                    self._put(x, y, UPPER, top if top is not None else default_bg, bot if bot is not None else default_bg)

    # ---------------------------------------------------------------- output
    def _sgr(self, fg, bg, bold):
        parts = ["0"]
        if bold:
            parts.append("1")
        if self.color == "truecolor":
            if fg is not None:
                parts.append("38;2;%d;%d;%d" % fg)
            if bg is not None:
                parts.append("48;2;%d;%d;%d" % bg)
        elif self.color == "256":
            if fg is not None:
                parts.append("38;5;%d" % to256(fg))
            if bg is not None:
                parts.append("48;5;%d" % to256(bg))
        return ESC + ";".join(parts) + "m"

    def render(self, prev=None):
        """ANSI for the cells that differ from `prev` (another Screen of the same size), or all of them."""
        full = prev is None or prev.cols != self.cols or prev.rows != self.rows
        out, cur_attr = [], None
        for y in range(self.rows):
            row = self.cells[y]
            prow = None if full else prev.cells[y]
            x, cursor_x = 0, None
            while x < self.cols:
                cell = row[x]
                if not full and prow[x] == cell:
                    x += 1
                    continue
                if cell[0] == WIDE_TAIL:             # drawn by its left half
                    x += 1
                    continue
                if cursor_x != x:
                    out.append("%s%d;%dH" % (ESC, y + 1, x + 1))
                attr = (cell[1], cell[2], cell[3])
                if attr != cur_attr:
                    out.append(self._sgr(*attr))
                    cur_attr = attr
                out.append(cell[0])
                w = 2 if x + 1 < self.cols and row[x + 1][0] == WIDE_TAIL else 1
                x += w
                cursor_x = x
        if out:
            out.append(ESC + "0m")
        return "".join(out)
