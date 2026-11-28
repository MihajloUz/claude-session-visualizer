"""agentviz/tui/art.py: loader strictness, fallbacks, layout tiers."""
import json
import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from agentviz.tui import art as A  # noqa: E402

CH = {"r": "body", "k": "eye"}


class Loader(unittest.TestCase):
    def test_designer_art_loads_strictly(self):
        a = A.Art(strict=True)
        self.assertEqual(a.problems, [])
        for role in A.ROLES:
            sp = a.crab(role)
            self.assertIn("idle", sp.frames)
        self.assertIs(a.crab("no-such-role"), a.crab("plain"))

    def test_parse_basics(self):
        sp = A.parse_sprite("# c\n@anchor 1 1\n@frame idle\nr.\n.k\n@frame b\nkk\nrr\n", CH, "t")
        self.assertEqual((sp.w, sp.h, sp.anchor), (2, 2, (1, 1)))
        self.assertEqual(sp.frames["idle"], [["body", None], [None, "eye"]])
        self.assertIs(sp.frame("missing"), sp.frames["idle"])

    def test_errors_name_file_and_line(self):
        cases = {"@frame a\nrx\n": "t:2:2: unknown pixel char 'x'",
                 "@frame a\nrr\nr\n": "t:3: row is 1 wide",
                 "@frame a\nrr\n@frame b\nrrr\n": "frame 'b' is 3x1",
                 "rr\n": "t:1: pixels before any @frame",
                 "@frame a\n@frame a\nr\n": "frame 'a' is empty",
                 "@bogus\n": "unknown directive @bogus",
                 "@frame a\nr\n@anchor 5 5\n": "outside",
                 "": "no frames",
                 "@legend xx=a\n": "bad @legend"}
        for src, msg in cases.items():
            with self.subTest(src=src):
                with self.assertRaises(A.ArtError) as cm:
                    A.parse_sprite(src, CH, "t")
                self.assertIn(msg, str(cm.exception))

    def test_legend_extends_chars(self):
        sp = A.parse_sprite("@legend z=zz\n@frame a\nzr\n", CH, "t")
        self.assertEqual(sp.frames["a"], [["zz", "body"]])

    def test_missing_art_dir_uses_stubs(self):
        with tempfile.TemporaryDirectory() as d:
            a = A.Art(d)
            self.assertTrue(a.problems)                 # palette missing is reported, not fatal
            self.assertIn("idle", a.crab("coder").frames)
            self.assertIn("ui_border", a.palette.colors("dark"))
            with self.assertRaises(A.ArtError):
                A.Art(d, strict=True)

    def test_room_sprite_stays_inside_art_dir(self):
        with tempfile.TemporaryDirectory() as d:
            os.makedirs(os.path.join(d, "room"))
            with open(os.path.join(d, "palette.json"), "w") as f:
                json.dump({"chars": {"r": "body"}, "dark": {"body": "#ff0000"}, "light": {"body": "#ff0000"}}, f)
            with open(os.path.join(d, "secret.txt"), "w") as f:
                f.write("@frame a\nr\n")
            with open(os.path.join(d, "room", "desk.txt"), "w") as f:
                f.write("@frame a\nrr\n")
            a = A.Art(os.path.join(d, "art_missing"))
            self.assertIsNone(a.room_sprite("../secret.txt"))
            b = A.Art(d)
            self.assertEqual(b.room_sprite("desk").w, 2)
            self.assertIsNone(b.room_sprite("../../etc/passwd"))
            self.assertIsNone(b.room_sprite(None))

    def test_layout_tiers(self):
        lay = dict(A.DEFAULT_LAYOUT, tiers=[{"min_cols": 60, "horizon": 40, "homes": {"coder": [1, 2]}},
                                           {"min_cols": 140, "horizon": 60}])
        self.assertEqual(A.layout_for(lay, 50)["horizon"], 55)
        small = A.layout_for(lay, 100)
        self.assertEqual((small["horizon"], small["homes"]["coder"], small["homes"]["reviewer"]), (40, [1, 2], [40, 75]))
        self.assertEqual(A.layout_for(lay, 200)["horizon"], 60)

    def test_bad_palette(self):
        with tempfile.TemporaryDirectory() as d:
            p = os.path.join(d, "palette.json")
            for bad in ({"chars": {"r": "body"}, "dark": {"body": "red"}, "light": {"body": "#000000"}},
                        {"chars": {"r": "body"}, "dark": {}, "light": {"body": "#000000"}},
                        {"chars": {"..": "x"}, "dark": {}, "light": {}}, []):
                with self.subTest(bad=bad):
                    with open(p, "w") as f:
                        json.dump(bad, f)
                    with self.assertRaises(A.ArtError):
                        A.load_palette(p)


if __name__ == "__main__":
    unittest.main()
