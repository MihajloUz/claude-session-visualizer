"""Folder picker A (add hooks) / D (unhook) in visual-claude: path rules, completion, confirm, install.py."""
import argparse
import json
import os
import sys
import tempfile
import unittest
from unittest import mock

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
from agentviz.tui import app as APP  # noqa: E402


class Paths(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.t = self.tmp.name
        for d in ("aa1", "aa2", "b", ".hidden", "home/proj"):
            os.makedirs(os.path.join(self.t, d))
        open(os.path.join(self.t, "afile"), "w").close()

    def tearDown(self):
        self.tmp.cleanup()

    def test_resolve(self):
        with mock.patch.dict(os.environ, {"HOME": os.path.join(self.t, "home")}):
            self.assertEqual(APP.resolve_path("~/proj", "/"), (os.path.realpath(os.path.join(self.t, "home/proj")), ""))
        self.assertEqual(APP.resolve_path(" b ", self.t)[0], os.path.realpath(os.path.join(self.t, "b")))
        self.assertIsNone(APP.resolve_path("x~/proj", self.t)[0])        # ~ only at the start
        self.assertIn("not a directory", APP.resolve_path("afile", self.t)[1])
        self.assertIsNone(APP.resolve_path("", self.t)[0])
        self.assertIsNone(APP.resolve_path("a\x00b", self.t)[0])

    def test_complete(self):
        self.assertEqual(APP.complete_path("a", self.t), ("aa", ["aa1", "aa2"]))   # files and dotdirs excluded
        self.assertEqual(APP.complete_path("b", self.t)[0], "b/")
        self.assertEqual(APP.complete_path(self.t + "/aa1", "/")[0], self.t + "/aa1/")
        self.assertEqual(APP.complete_path(".h", self.t)[0], ".hidden/")
        self.assertEqual(APP.complete_path("zz", self.t), ("zz", []))
        self.assertEqual(APP.complete_path("/nonexistent/x", self.t), ("/nonexistent/x", []))

    def test_completion_cap(self):
        many = os.path.join(self.t, "many")
        for i in range(250):
            os.makedirs(os.path.join(many, "d%03d" % i))
        self.assertLessEqual(len(APP.complete_path("many/d", self.t)[1]), APP.COMPLETE_CAP)

    @unittest.skipIf(os.geteuid() == 0, "root ignores permissions")
    def test_unreadable_dir(self):
        locked = os.path.join(self.t, "locked")
        os.makedirs(os.path.join(locked, "x"))
        os.chmod(locked, 0)
        try:
            self.assertEqual(APP.complete_path("locked/", self.t), ("locked/", []))
        finally:
            os.chmod(locked, 0o700)


class PickerFlow(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        t = self.tmp.name
        self.home = os.path.join(t, "home")
        self.proj = os.path.join(t, "my proj")
        os.makedirs(self.home)
        os.makedirs(self.proj)
        self.env = mock.patch.dict(os.environ, {"HOME": self.home, "XDG_CONFIG_HOME": os.path.join(t, "cfg")})
        self.env.start()
        inst = APP.install_mod()
        self.reg = mock.patch.object(inst, "INSTALLS", os.path.join(t, "installs.json"))
        self.reg.start()
        self.app = APP.App(argparse.Namespace(folder=None, log=os.path.join(t, "none.jsonl"), theme="dark",
                                              no_motion=True, fps=12))
        self.app.model.ready()
        self.app.launch_cwd = t

    def tearDown(self):
        self.reg.stop()
        self.env.stop()
        self.tmp.cleanup()

    def keys(self, *ks):
        for k in ks:                                   # key names as-is; other strings are typed char by char
            for c in ([k] if k in ("space", "tab", "enter", "esc", "backspace") else list(k)):
                self.app.key(c)

    def settings(self):
        return os.path.join(self.proj, ".claude", "settings.local.json")

    def add(self, answer):
        self.keys("S", "A")
        self.assertEqual(self.app.ui.modal, "input")
        self.keys("my", "space", "pr", "tab")
        self.assertEqual(self.app.ui.input, "my proj/")
        self.keys("enter")
        self.assertEqual(self.app.ui.modal, "confirm")
        self.assertIn(os.path.join(os.path.realpath(self.proj), ".claude", "settings.local.json"), self.app.ui.confirm)
        self.app.key(answer)

    def test_no_writes_without_y(self):
        self.add("n")
        self.assertFalse(os.path.exists(self.settings()))
        self.add("enter")                                  # anything but y is no
        self.assertFalse(os.path.exists(self.settings()))

    def test_add_then_unhook(self):
        self.add("y")
        self.assertEqual(self.app.ui.modal, "message")
        self.assertEqual(self.app.ui.message[1], "ui_ok")
        with open(self.settings()) as f:
            self.assertIn("agentviz/log.py", json.dumps(json.load(f)))
        self.app.key("x")                                  # close the message
        self.keys("S")
        rows = self.app.ui.picker
        i = next(n for n, e in enumerate(rows) if e.get("path") == os.path.realpath(self.proj))
        self.app.ui.picker_idx = i
        self.keys("D")
        self.assertEqual(self.app.ui.modal, "confirm")
        self.app.key("y")
        with open(self.settings()) as f:
            self.assertNotIn("agentviz/log.py", f.read())

    def test_own_checkout_never_unhooked(self):
        self.keys("S")
        i = next(n for n, e in enumerate(self.app.ui.picker) if e.get("own"))
        self.app.ui.picker_idx = i
        self.keys("D")
        self.assertNotEqual(self.app.ui.modal, "confirm")
        self.assertIn("by hand", self.app.ui.toast[0])

    def test_hidden_characters_flagged(self):
        odd = os.path.join(self.tmp.name, "pro\u202ej")
        os.makedirs(odd)
        self.app.launch_cwd = self.tmp.name
        self.keys("S", "A", "pro\u202ej")
        self.assertEqual(self.app.ui.input, "proj")          # typing can't insert invisible chars...
        self.app.ui.input = ""
        self.keys("pro", "tab")                              # ...but a name on disk can arrive via Tab
        self.assertEqual(self.app.ui.input, "pro\u202ej/")
        self.keys("enter")
        self.assertIn("hidden characters", self.app.ui.confirm)

    def test_unhook_symlinked_settings(self):
        real = os.path.join(self.tmp.name, "dot")
        os.makedirs(real)
        os.makedirs(os.path.join(self.proj, ".claude"))
        with open(os.path.join(real, "s.json"), "w") as f:
            f.write("{}")
        os.symlink(os.path.join(real, "s.json"), self.settings())
        self.add("y")
        self.app.key("x")
        self.keys("S")
        self.app.ui.picker_idx = next(n for n, e in enumerate(self.app.ui.picker) if e.get("path") == os.path.realpath(self.proj))
        self.keys("D")
        self.assertEqual(self.app.ui.modal, "confirm")
        self.app.key("y")
        with open(os.path.join(real, "s.json")) as f:
            self.assertNotIn("agentviz/log.py", f.read())

    def test_paused_refuses(self):
        self.app.ui.paused = True
        self.keys("S", "A")
        self.assertNotEqual(self.app.ui.modal, "input")
        self.assertFalse(os.path.exists(self.settings()))

    def test_bad_path_stays_in_input(self):
        self.keys("S", "A", "nope", "enter")
        self.assertEqual(self.app.ui.modal, "input")
        self.assertEqual(self.app.ui.message[1], "ui_err")


if __name__ == "__main__":
    unittest.main()
