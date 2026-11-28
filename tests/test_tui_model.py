"""agentviz/tui/model.py: shared state-machine vectors (also run against web/app.js) + extra cases."""
import glob
import json
import os
import random
import sys
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
from agentviz.tui import model as M  # noqa: E402

VECTORS = sorted(glob.glob(os.path.join(ROOT, "tests", "vectors", "*.json")))


def iso(ms):
    import time
    return time.strftime("%Y-%m-%dT%H:%M:%S", time.gmtime(ms // 1000)) + ".%03dZ" % (ms % 1000)


class Clock:
    def __init__(self, start):
        self.t = start

    def __call__(self):
        return self.t


def run_vector(tc, vec):
    clock = Clock(M.parse_ts(vec["start"]))
    homes = vec.get("homes", {})
    m = M.Model(clock=clock, home_of=lambda s: tuple(homes.get(s.id, (50, 75))), rng=random.Random(0))
    m.begin_replay()
    for i, step in enumerate(vec["steps"]):
        where = "%s step %d" % (vec["name"], i)
        if "ready" in step:
            m.ready()
        elif "ev" in step:
            ev = dict(step["ev"])
            ev.setdefault("ts", iso(clock.t - step.get("ago_ms", 0)))
            m.handle(ev)
        elif "advance" in step:
            clock.t += step["advance"]
            m.fire_timers(clock.t)
        elif "tick" in step:
            m.tick(clock.t)
        elif "expect" in step:
            for sid, want in step["expect"].items():
                if sid == "_count":
                    tc.assertEqual(len(m.sessions), want, where)
                    continue
                s = m.sessions.get(sid)
                if want is None:
                    tc.assertIsNone(s, "%s: %s should be gone" % (where, sid))
                    continue
                tc.assertIsNotNone(s, "%s: %s missing" % (where, sid))
                got = {"state": s.state, "role": s.role, "label": s.shown_label, "slot": s.slot, "chat": s.chat,
                       "face": s.face, "text": s.text, "tool": s.tool, "fail": s.fail, "chat_x": s.chat_x}
                for k, v in want.items():
                    tc.assertEqual(got[k], v, "%s: %s.%s" % (where, sid, k))


class Vectors(unittest.TestCase):
    def test_vectors_exist(self):
        self.assertGreaterEqual(len(VECTORS), 4)

    def test_all_vectors(self):
        for path in VECTORS:
            with self.subTest(vector=os.path.basename(path)):
                with open(path, encoding="utf-8") as f:
                    run_vector(self, json.load(f))


class Extra(unittest.TestCase):
    def setUp(self):
        self.clock = Clock(M.parse_ts("2026-11-28T12:00:00Z"))
        self.m = M.Model(clock=self.clock, rng=random.Random(1))
        self.m.ready()

    def ev(self, sid, event, **kw):
        self.m.handle({"session": sid, "event": event, "ts": iso(self.clock.t), **kw})

    def test_garbage_events_ignored(self):
        for bad in (None, [], "x", {"session": 1, "event": "Stop"}, {"session": "s"}, {"event": "Stop"}):
            self.m.handle(bad)
        self.assertEqual(len(self.m.sessions), 0)

    def test_bad_ts_falls_back_to_clock(self):
        self.m.handle({"session": "s", "event": "Stop", "ts": "yesterday"})
        self.assertEqual(self.m.sessions["s"].last_ts, self.clock.t)

    def test_weird_pid_and_name_types(self):
        self.ev("s", "SessionStart", pid=True, name="has space")
        self.ev("t", "SessionStart", pid=99999999, name="x" * 65)
        self.ev("u", "SessionStart", pid="12a")
        self.assertEqual(self.m.by_pid, {})
        self.assertEqual(self.m.by_name, {})

    def test_history_feed_and_chat_log(self):
        self.ev("s", "SessionStart", role="coder")
        for i in range(20):
            self.ev("s", "PreToolUse", tool="read", target="f%d" % i)
        self.assertEqual(len(self.m.sessions["s"].events), M.HISTORY)
        self.assertEqual(self.m.sessions["s"].events[-1]["target"], "f19")
        self.ev("s", "PreToolUse", tool="chat", to="nobody", say="hi there")
        self.assertEqual(self.m.chats[-1]["say"], "hi there")
        self.assertIsNone(self.m.chats[-1]["to"])
        self.assertEqual(self.m.feed[-1]["event"], "PreToolUse")

    def test_version_bumps_and_deadline(self):
        v = self.m.version
        self.ev("s", "SessionStart")
        self.assertGreater(self.m.version, v)
        # earliest: the joker's "join" reaction (600ms), then the walk-in (2s)
        self.assertEqual(self.m.next_deadline(), self.clock.t + M.REACT_DELAY_MS)
        self.clock.t += M.ARRIVE_MS
        self.m.update()
        self.assertEqual(self.m.sessions["s"].state, "idle")
        self.assertIsNone(self.m.next_deadline())

    def test_folder_queries(self):
        self.ev("a", "SessionStart", cwd="/p/one")
        self.ev("b", "SessionStart", cwd="/p/two")
        self.ev("b", "UserPromptSubmit")
        self.ev("b", "Notification", ntype="permission_prompt")
        self.clock.t += 3000
        self.m.update()
        self.assertTrue(self.m.multi_folder())
        self.assertFalse(self.m.multi_folder("/p/one"))
        self.assertEqual([s.id for s in self.m.needs_you()], ["b"])
        self.assertEqual(self.m.needs_you("/p/one"), [])
        self.assertEqual(self.m.folders(), {"/p/one": 1, "/p/two": 1})

    def test_joker_quips(self):
        self.m.quips = {"join": ["welcome!"], "idle": ["hmm"], "quiet": ["shh"]}
        self.ev("j", "SessionStart", role="joker")
        self.clock.t += 9000
        self.ev("x", "SessionStart")                  # join reaction (600ms later)
        self.clock.t += 700
        self.m.update()
        self.assertEqual(self.m.sessions["j"].quip, "welcome!")
        self.clock.t += M.QUIP_SHOW_MS + 10
        self.m.update()
        self.assertEqual(self.m.sessions["j"].quip, "")

    def test_parse_ts(self):
        self.assertEqual(M.parse_ts("1970-01-01T00:00:01.5Z"), 1500)
        for bad in ("", "2026-13-45T99:99:99Z", None, 5, "2026-11-28 12:00:00Z"):
            self.assertIsNone(M.parse_ts(bad), bad)


if __name__ == "__main__":
    unittest.main()
