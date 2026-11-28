"""Text safety for the terminal: the sanitizer, display widths and clipping.

Everything the app prints goes through Screen.text() -> safe(), so no string from the log (or a folder
name, tool name, install message...) can carry escape sequences, bidi overrides or other invisible tricks.
"""
import unicodedata

# Unicode categories that never reach the terminal: surrogates, controls, format chars (bidi, ZWJ, BOM...),
# private use, unassigned, line/paragraph separators.
_DROP_CATS = {"Cs", "Cc", "Cf", "Co", "Cn", "Zl", "Zp", "Mn", "Me", "Mc"}   # M*: zero-width marks
_WS = {"\t": " ", "\n": " ", "\r": " ", "\v": " ", "\f": " "}
_ASCII = {"…": "...", "✓": "+", "💬": "*", "→": "->", "←": "<-", "▼": "v", "▲": "^", "▸": ">", "●": "*",
          "○": "o", "·": "-", "─": "-", "│": "|", "╭": "+", "╮": "+", "╰": "+", "╯": "+", "├": "+", "┤": "+",
          "⏎": "Enter", "↑": "^", "↓": "v", "█": "#", "▀": "#", "▄": "#", "📁": ""}


def safe(s):
    """A string that is safe to print: no controls, ESC, DEL, C1, bidi/format chars, combining marks,
    variation selectors, private-use or unassigned code points. Tabs/newlines become spaces.
    Non-str input is converted with str(), except bytes, which are dropped (never decoded blindly)."""
    if s is None or isinstance(s, (bytes, bytearray)):
        return ""
    if not isinstance(s, str):
        s = str(s)
    out = []
    for ch in s:
        ch = _WS.get(ch, ch)
        if unicodedata.category(ch) in _DROP_CATS or unicodedata.combining(ch):
            continue
        if "\u1160" <= ch <= "\u11ff" or "\ud7b0" <= ch <= "\ud7ff":         # zero-width Hangul jamo
            continue
        if "︀" <= ch <= "️" or "\U000e0100" <= ch <= "\U000e01ef":   # variation selectors
            continue
        out.append(ch)
    return "".join(out)


def char_width(ch):
    if ord(ch) > 0xFFFF or unicodedata.east_asian_width(ch) in ("W", "F"):
        return 2
    return 1


def width(s):
    return sum(char_width(c) for c in s)


def clip(s, w, ellipsis="…"):
    """Sanitize, then cut to at most `w` display cells, ending in an ellipsis if cut.
    A wide char that would straddle the limit is dropped (never split)."""
    s = safe(s)
    if w <= 0:
        return ""
    if width(s) <= w:
        return s
    room = w - width(ellipsis)
    out, used = [], 0
    for ch in s:
        cw = char_width(ch)
        if used + cw > room:
            break
        out.append(ch)
        used += cw
    return "".join(out) + ellipsis if room >= 0 else ellipsis[:w]


def asciify(s):
    """For non-UTF-8 terminals: a 7-bit rendering (known symbols mapped, everything else '?')."""
    out = []
    for ch in s:
        if ord(ch) < 128:
            out.append(ch)
        elif ch in _ASCII:
            out.append(_ASCII[ch])
        else:
            out.append("?")
    return "".join(out)
