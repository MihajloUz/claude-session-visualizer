"""agentviz/tui/screen.py (cell grid, pixels, diff output) and tail.py."""
import json
import os
import random
import re
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from agentviz.tui import screen as S  # noqa: E402
from agentviz.tui import tail as TL  # noqa: E402
from agentviz.tui import text as T  # noqa: E402

OUR_SEQ = re.compile(r"\x1b\[(?:\d+;\d+H|[0-9;]*m)")
NASTY = "ab日💬…\x1b[2J\x1b]0;x\x07\x9b‮‍️ é\x00\x7f\r\n\t"


def stray_controls(out):
    """Anything control-like left after removing the sequences we emit on purpose."""
    rest = OUR_SEQ.sub("", out)
    return [c for c in rest if ord(c) < 0x20 or 0x7f <= ord(c) <= 0x9f or c in "‮‍️́"]


class ScreenText(unittest.TestCase):
    def test_injection_never_reaches_output(self):
        rng = random.Random(7)
        for mode in ("truecolor", "256", "none"):
            for _ in range(200):
                sc = S.Screen(rng.randint(1, 60), rng.randint(1, 10), color=mode)
                for _ in range(5):
                    s = "".join(rng.choice(NASTY) for _ in range(rng.randint(0, 40)))
                    sc.text(rng.randint(-5, 65), rng.randint(-2, 12), s, fg=(1, 2, 3), bg=(4, 5, 6),
                            maxw=rng.choice([None, 0, 3, 10]))
                out = sc.render()
                self.assertEqual(stray_controls(out), [], repr(out[:200]))

    def test_frame_title_is_sanitized(self):
        sc = S.Screen(40, 5)
        sc.frame(0, 0, 40, 5, title="\x1b]0;pwn\x07folder", footer="‮evil")
        self.assertEqual(stray_controls(sc.render()), [])

    def test_clipping_and_bounds(self):
        sc = S.Screen(10, 2)
        n = sc.text(7, 0, "hello")
        self.assertEqual(n, 3)
        self.assertEqual("".join(c[0] for c in sc.cells[0][7:]), "he…")
        self.assertEqual(sc.text(0, 5, "x"), 0)                # off-screen row
        self.assertEqual(sc.text(20, 0, "x"), 0)               # off-screen column

    def test_wide_char_never_split(self):
        sc = S.Screen(5, 1)
        sc.text(3, 0, "日本")
        row = [c[0] for c in sc.cells[0]]
        self.assertNotIn("本", row)
        self.assertTrue(row[3] in (" ", "…") or row[3] == "日" and row[4] == S.WIDE_TAIL)
        sc2 = S.Screen(4, 1)
        sc2.text(0, 0, "日日")
        self.assertEqual([c[0] for c in sc2.cells[0]], ["日", S.WIDE_TAIL, "日", S.WIDE_TAIL])
        out = sc2.render()
        self.assertEqual(OUR_SEQ.sub("", out), "日日")

    def test_overwriting_half_of_wide_char(self):
        sc = S.Screen(4, 1)
        sc.text(0, 0, "日")
        sc.text(1, 0, "x")
        self.assertEqual([c[0] for c in sc.cells[0]][:2], [" ", "x"])

    def test_ascii_mode(self):
        sc = S.Screen(30, 3, ascii_only=True)
        sc.frame(0, 0, 30, 3, title="hmm… ✓")
        sc.text(1, 1, "крабы 💬")
        out = OUR_SEQ.sub("", sc.render())
        self.assertTrue(all(ord(c) < 128 for c in out), out)


class ScreenRender(unittest.TestCase):
    def test_diff_is_empty_when_nothing_changed(self):
        a = S.Screen(20, 4)
        a.text(0, 0, "hello", fg=(255, 0, 0))
        b = S.Screen(20, 4)
        b.text(0, 0, "hello", fg=(255, 0, 0))
        self.assertEqual(b.render(a), "")
        b.text(0, 1, "x")
        d = b.render(a)
        self.assertIn("\x1b[2;1H", d)
        self.assertEqual(OUR_SEQ.sub("", d), "x")

    def test_color_modes(self):
        sc = S.Screen(1, 1, color="truecolor")
        sc.text(0, 0, "x", fg=(10, 20, 30), bg=(40, 50, 60))
        self.assertIn("38;2;10;20;30", sc.render())
        sc.color = "256"
        self.assertRegex(sc.render(), r"38;5;\d+;48;5;\d+")
        sc.color = "none"
        self.assertNotRegex(sc.render(), r"38;|48;")

    def test_to256(self):
        self.assertEqual(S.to256((0, 0, 0)), 16)
        self.assertEqual(S.to256((255, 255, 255)), 231)
        self.assertEqual(S.to256((255, 0, 0)), 196)
        self.assertIn(S.to256((128, 128, 128)), range(232, 256))

    def test_pixels_half_blocks(self):
        px = S.Pixels(2, 2)
        px.set(0, 0, (255, 0, 0))
        px.set(0, 1, (0, 0, 255))
        px.set(1, 0, (9, 9, 9))
        px.set(1, 1, (9, 9, 9))
        sc = S.Screen(2, 1)
        sc.pixels(0, 0, px)
        self.assertEqual(sc.cells[0][0], (S.UPPER, (255, 0, 0), (0, 0, 255), False))
        self.assertEqual(sc.cells[0][1], (" ", None, (9, 9, 9), False))

    def test_blit_flip_and_clip(self):
        px = S.Pixels(3, 2)
        frame = [["a", None, "b"], ["a", "a", None]]
        px.blit(frame, 1, 0, {"a": (1, 1, 1), "b": (2, 2, 2)}, flip=True)
        self.assertEqual(px.px[0], [None, (2, 2, 2), None])
        px.blit(frame, -10, -10, {"a": (1, 1, 1)})              # fully off-canvas: no error


class Tail(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.path = os.path.join(self.tmp.name, "events.jsonl")

    def tearDown(self):
        self.tmp.cleanup()

    def add(self, text):
        with open(self.path, "a") as f:
            f.write(text)

    def line(self, i, pad=0):
        return json.dumps({"session": "s", "event": "Stop", "i": i, "pad": "x" * pad}) + "\n"

    def test_missing_then_created(self):
        t = TL.Tail(self.path)
        self.assertEqual(t.replay(), [])
        self.add(self.line(1))
        self.assertEqual([e["i"] for e in t.poll()], [1])

    def test_replay_last_lines_from_the_end(self):
        self.add("".join(self.line(i, 3000) for i in range(300)))       # ~900KB of early junk-free lines
        self.add("".join(self.line(1000 + i) for i in range(600)))
        t = TL.Tail(self.path)
        got = [e["i"] for e in t.replay()]
        self.assertEqual(len(got), TL.REPLAY_LINES)
        self.assertEqual(got[-1], 1599)
        self.assertEqual(got[0], 1100)

    def test_partial_line_waits(self):
        t = TL.Tail(self.path)
        t.replay()
        l = self.line(7)
        self.add(l[:10])
        self.assertEqual(t.poll(), [])
        self.add(l[10:])
        self.assertEqual([e["i"] for e in t.poll()], [7])

    def test_garbage_skipped(self):
        self.add("nope\n[1]\n\xff\n" + self.line(3))
        self.assertEqual([e["i"] for e in TL.Tail(self.path).replay()], [3])

    def test_truncation_resets(self):
        self.add(self.line(1) + self.line(2))
        t = TL.Tail(self.path)
        t.replay()
        with open(self.path, "w") as f:
            f.write(self.line(9))
        self.assertEqual([e["i"] for e in t.poll()], [9])
        self.assertTrue(t.reset)

    def test_runaway_line_dropped(self):
        t = TL.Tail(self.path)
        t.replay()
        self.add("x" * (TL.MAX_LINE + 10))
        self.assertEqual(t.poll(), [])
        self.add("still junk\n" + self.line(5))
        self.assertEqual([e["i"] for e in t.poll()], [5])


if __name__ == "__main__":
    unittest.main()
