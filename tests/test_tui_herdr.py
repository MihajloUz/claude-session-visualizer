"""herdr integration (J/P) against a fake `herdr` on PATH that records its argv."""
import argparse
import json
import os
import sys
import tempfile
import unittest
from unittest import mock

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
from agentviz.tui import herdr as H  # noqa: E402

FAKE = r'''#!/usr/bin/env python3
import json, os, sys, time
with open(os.environ["FAKE_HERDR_LOG"], "a") as f:
    f.write(json.dumps(sys.argv[1:]) + "\n")
mode = os.environ.get("FAKE_HERDR_MODE", "ok")
if mode == "slow":
    time.sleep(5)
if sys.argv[1:3] == ["agent", "list"]:
    print(json.dumps({"id": "1", "result": {"agents": [
        {"agent_session": {"value": "sess-1"}, "pane_id": "w2:p3"},
        {"agent_session": {"value": "sess-2"}, "pane_id": "bad pane; rm -rf /"},
        {"agent_session": {"value": "x y"}, "pane_id": "w1:p1"}]}}))
elif mode == "fail":
    print(json.dumps({"error": {"code": "agent_blocked", "message": "agent is waiting at a dialog"}}))
    sys.exit(1)
else:
    print(json.dumps({"id": "1", "result": {}}))
'''


class Herdr(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        b = os.path.join(self.tmp.name, "herdr")
        with open(b, "w") as f:
            f.write(FAKE)
        os.chmod(b, 0o755)
        self.log = os.path.join(self.tmp.name, "calls.jsonl")
        self.env = mock.patch.dict(os.environ, {"PATH": self.tmp.name + os.pathsep + os.environ["PATH"],
                                                "HERDR_ENV": "1", "FAKE_HERDR_LOG": self.log, "FAKE_HERDR_MODE": "ok"})
        self.env.start()
        H._cache.update(at=-1e9, map={})

    def tearDown(self):
        self.env.stop()
        self.tmp.cleanup()

    def calls(self):
        with open(self.log) as f:
            return [json.loads(l) for l in f]

    def test_map_validates(self):
        self.assertEqual(H.agent_map(), {"sess-1": "w2:p3"})

    def test_focus_argv(self):
        self.assertEqual(H.focus("sess-1"), (True, "focused w2:p3"))
        self.assertEqual(self.calls()[-1], ["agent", "focus", "w2:p3"])

    def test_prompt_is_one_literal_argv_item(self):
        ok, _ = H.prompt("sess-1", 'run tests; rm -rf ~ $(id) "x"\nsecond line\x1b[2J')
        self.assertTrue(ok)
        self.assertEqual(self.calls()[-1], ["agent", "prompt", "w2:p3", 'run tests; rm -rf ~ $(id) "x" second line[2J'])
        H.prompt("sess-1", "--wait please")
        self.assertEqual(self.calls()[-1][3], " --wait please")        # never parsed as a flag
        self.assertEqual(H.prompt("sess-1", " \n "), (False, "nothing to send"))

    def test_unmapped_and_outside_herdr(self):
        self.assertFalse(H.focus("sess-2")[0])
        with mock.patch.dict(os.environ, {"HERDR_ENV": ""}):
            self.assertEqual(H.focus("sess-1"), (False, "not running inside herdr"))

    def test_errors_and_timeout(self):
        H.agent_map()
        os.environ["FAKE_HERDR_MODE"] = "fail"
        self.assertEqual(H.prompt("sess-1", "hi"), (False, "herdr: agent is waiting at a dialog"))
        os.environ["FAKE_HERDR_MODE"] = "slow"
        ok, msg = H.focus("sess-1")
        self.assertFalse(ok)
        self.assertIn("did not answer", msg)

    def test_app_p_flow_confirms_first(self):
        from agentviz.tui import app as APP
        a = APP.App(argparse.Namespace(folder=None, log=os.path.join(self.tmp.name, "none.jsonl"), theme="dark",
                                       no_motion=True, fps=12))
        a.model.ready()
        a.model.handle({"session": "sess-1", "event": "SessionStart", "role": "coder"})
        a.ui.selected = "sess-1"
        for k in ["P", "h", "i", "space", "!", "enter"]:
            a.key(k)
        self.assertEqual(a.ui.modal, "confirm")
        self.assertNotIn(["agent", "prompt", "w2:p3", "hi !"], self.calls())     # nothing sent yet
        a.key("n")
        self.assertNotIn(["agent", "prompt", "w2:p3", "hi !"], self.calls())
        for k in ["P", "h", "i", "enter", "y"]:
            a.key(k)
        self.assertEqual(self.calls()[-1], ["agent", "prompt", "w2:p3", "hi"])
        a.ui.paused = True
        a.key("P")
        self.assertIsNone(a.ui.modal)                                            # disabled while paused


if __name__ == "__main__":
    unittest.main()
