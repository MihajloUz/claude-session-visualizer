"""agentviz/tui/text.py: the sanitizer, display widths and clipping (the terminal-injection guard)."""
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from agentviz.tui import text as T  # noqa: E402

NASTY = [
    "\x1b[2J", "\x1b]0;pwned\x07", "\x1b]52;c;ZXZpbA==\x07", "\x9b31m", "\x90evil\x9c", "a\x07b", "\x7f",
    "‮evil‬", "⁦x⁩", "​", "‍", "﻿", " ", " ", "\ud800",
    "", "\U000f0000", "͸", "é", "️", "︎", "\x00", "\r", "\x85",
]


class Sanitize(unittest.TestCase):
    def test_strips_everything_dangerous(self):
        for s in NASTY:
            with self.subTest(s=repr(s)):
                out = T.safe(s)
                self.assertFalse(any(ord(c) < 0x20 or 0x7f <= ord(c) <= 0x9f for c in out), repr(out))
                for bad in "\x1b‮‬⁦⁩​‍﻿  ́️︎":
                    self.assertNotIn(bad, out)

    def test_zero_width_marks_dropped(self):
        for ch in ("\u0e31", "\u0903", "\u1160", "\ud7b0", "\u20dd", "\u0301"):
            self.assertEqual(T.safe("a" + ch + "b"), "ab", hex(ord(ch)))

    def test_keeps_normal_text(self):
        self.assertEqual(T.safe("editing app.js"), "editing app.js")
        self.assertEqual(T.safe("крабы ü 日本"), "крабы ü 日本")
        self.assertEqual(T.safe("hmm…  ✓ 💬"), "hmm…  ✓ 💬")

    def test_whitespace_controls_become_spaces(self):
        self.assertEqual(T.safe("a\tb\nc"), "a b c")

    def test_non_strings(self):
        self.assertEqual(T.safe(None), "")
        self.assertEqual(T.safe(42), "42")
        self.assertEqual(T.safe(b"\x1b[31mx"), "")     # bytes are never trusted

    def test_esc_sequence_payload_is_inert(self):
        # The ESC is gone, so what's left is printable junk, not a sequence.
        self.assertEqual(T.safe("\x1b[31mred"), "[31mred")


class Width(unittest.TestCase):
    def test_char_widths(self):
        self.assertEqual(T.width("abc"), 3)
        self.assertEqual(T.width("日本"), 4)
        self.assertEqual(T.width("💬"), 2)
        self.assertEqual(T.width("…✓"), 2)
        self.assertEqual(T.width(""), 0)

    def test_clip(self):
        self.assertEqual(T.clip("hello world", 5), "hell…")
        self.assertEqual(T.clip("hello", 5), "hello")
        self.assertEqual(T.clip("日本語テキスト", 5), "日本…")       # 2+2+1
        self.assertEqual(T.clip("日本語", 4), "日…")                 # never split a wide char: pad
        self.assertEqual(T.width(T.clip("日本語", 4)), 3)
        self.assertEqual(T.clip("abc", 0), "")
        self.assertEqual(T.clip("abc", 1), "…")
        self.assertEqual(T.clip("\x1b[2Jabc", 10), "[2Jabc")     # clip sanitizes too

    def test_clip_never_exceeds(self):
        import random
        rng = random.Random(3)
        alphabet = "ab日💬…\x1b‮ é"
        for _ in range(2000):
            s = "".join(rng.choice(alphabet) for _ in range(rng.randint(0, 30)))
            w = rng.randint(0, 20)
            self.assertLessEqual(T.width(T.clip(s, w)), w)

    def test_ascii_fallback(self):
        self.assertEqual(T.asciify("hmm… ✓ 💬 → ▼"), "hmm... + * -> v")
        self.assertTrue(all(ord(c) < 128 for c in T.asciify("крабы 日本")))


if __name__ == "__main__":
    unittest.main()
