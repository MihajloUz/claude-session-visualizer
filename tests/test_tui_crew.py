"""`visual-claude crew` against a fake herdr: argv-only, hostile DIR, ids from responses, no bypass flags."""
import json
import os
import shlex
import sys
import tempfile
import unittest
from unittest import mock

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
from agentviz.tui import crew as CR  # noqa: E402

FAKE = r'''#!/usr/bin/env python3
import json, os, sys
log = os.environ["FAKE_HERDR_LOG"]
with open(log, "a") as f:
    f.write(json.dumps(sys.argv[1:]) + "\n")
n = sum(1 for _ in open(log))
a = sys.argv[1:]
if a[:2] == ["agent", "list"]:
    r = {"agents": [{"name": "coder", "pane_id": "w1:p1"}]}
elif a[:2] == ["tab", "create"]:
    r = {"tab": {"tab_id": "w9:t%d" % n}, "root_pane": {"pane_id": "w9:p%d" % n}}
elif a[:2] == ["pane", "split"]:
    r = {"pane": {"pane_id": "w9:p%d" % n}}
else:
    r = {}
print(json.dumps({"id": "x", "result": r}))
'''


class Crew(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        b = os.path.join(self.tmp.name, "bin")
        os.makedirs(b)
        with open(os.path.join(b, "herdr"), "w") as f:
            f.write(FAKE)
        os.chmod(os.path.join(b, "herdr"), 0o755)
        self.log = os.path.join(self.tmp.name, "calls.jsonl")
        self.dir = os.path.join(self.tmp.name, "a b; touch PWNED $(id)")
        os.makedirs(self.dir)
        home = os.path.join(self.tmp.name, "home")
        os.makedirs(home)
        self.env = mock.patch.dict(os.environ, {"PATH": b + os.pathsep + os.environ["PATH"], "HERDR_ENV": "1",
                                                "FAKE_HERDR_LOG": self.log, "HOME": home})
        self.env.start()
        self.inp = mock.patch("builtins.input", return_value="n")
        self.inp.start()

    def tearDown(self):
        self.inp.stop()
        self.env.stop()
        self.tmp.cleanup()

    def calls(self):
        with open(self.log) as f:
            return [json.loads(l) for l in f]

    def test_split_layout_is_safe(self):
        self.assertEqual(CR.main([self.dir, "--roles", "coder,reviewer"]), 0)
        calls = self.calls()
        flat = [x for c in calls for x in c]
        self.assertFalse(any("PWNED" in f for f in os.listdir(self.tmp.name) if f != os.path.basename(self.dir)))
        self.assertFalse(os.path.exists("PWNED"))
        self.assertFalse(any("dangerously" in x or "skip-permissions" in x or "bypass" in x for x in flat))
        tab = next(c for c in calls if c[:2] == ["tab", "create"])
        self.assertEqual(tab[tab.index("--cwd") + 1], os.path.realpath(self.dir))       # one argv item
        run = next(c for c in calls if c[:2] == ["pane", "run"])
        self.assertEqual(shlex.split(run[3]), [sys.executable, CR.BIN, "--folder", os.path.realpath(self.dir)])
        starts = [c for c in calls if c[:2] == ["agent", "start"]]
        self.assertEqual([c[2] for c in starts], ["coder-2", "reviewer"])                 # "coder" was taken
        for c in starts:
            self.assertEqual(c[c.index("--kind") + 1], "claude")
            intro = c[c.index("--") + 1:]
            self.assertEqual(len(intro), 1)                                                # the prompt is ONE item
            self.assertIn("echo agentviz-role=%s " % c[2].split("-")[0], intro[0])
            self.assertNotIn("$(id)", intro[0])                                            # basename sanitized
            self.assertNotIn(";", intro[0])
        splits = [c for c in calls if c[:2] == ["pane", "split"]]
        self.assertEqual(splits[0][2], run[2])                                             # split the TUI pane by id
        self.assertEqual(splits[1][2], starts[0][starts[0].index("--pane") + 1])           # then the previous agent pane
        self.assertEqual([s[s.index("--direction") + 1] for s in splits], ["down", "right"])

    def test_tabs_layout(self):
        CR.main([self.dir, "--roles", "tester", "--layout", "tabs"])
        tabs = [c for c in self.calls() if c[:2] == ["tab", "create"]]
        self.assertEqual([t[t.index("--label") + 1] for t in tabs][1:], ["tester"])
        self.assertFalse([c for c in self.calls() if c[:2] == ["pane", "split"]])

    def test_rejects_bad_roles_and_outside_herdr(self):
        self.assertEqual(CR.main([self.dir, "--roles", "coder,Bad;rm"]), 1)
        self.assertEqual(CR.main([self.dir, "--roles", ",".join("r%d" % i for i in range(20))]), 1)
        with mock.patch.dict(os.environ, {"HERDR_ENV": ""}):
            self.assertEqual(CR.main([self.dir]), 1)
        self.assertFalse(os.path.exists(self.log))                                         # herdr never called

    def test_backslash_dir_rejected(self):
        d = os.path.join(self.tmp.name, "x\\'y")
        os.makedirs(d)
        self.assertEqual(CR.main([d, "--roles", "coder"]), 1)
        self.assertFalse(os.path.exists(self.log))

    def test_hooks_prompt_no_writes_nothing(self):
        CR.main([self.dir, "--roles", "coder"])
        self.assertFalse(os.path.exists(os.path.join(self.dir, ".claude", "settings.local.json")))

    def test_save_and_defaults(self):
        CR.main([self.dir, "--roles", "planner,docs", "--layout", "left", "--save"])
        with open(os.path.join(self.dir, ".claude", "crew.json")) as f:
            self.assertEqual(json.load(f), {"roles": ["planner", "docs"], "layout": "left"})
        self.assertEqual(CR.roles_for(os.path.realpath(self.dir), None), ["planner", "docs"])


if __name__ == "__main__":
    unittest.main()
