"""Differential fuzz: random event sequences through web/app.js (node) and agentviz/tui/model.py must give
identical per-session snapshots after every step. Seeded (50 runs); skipped without node.
Generator by the reviewer session; record mode lives in tests/test_vectors.js."""
import json
import os
import random
import shutil
import subprocess
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))
from agentviz.tui import model as M  # noqa: E402
from tests.test_tui_model import Clock, iso  # noqa: E402

SEEDS = range(20261128, 20261128 + 50)
SIDS = ["s1", "s2", "s3", "s4"]
PIDS = {"s1": 101, "s2": 102, "s3": 103, "s4": 104}
NAMES = {"s1": "alpha", "s2": "beta", "s3": "gamma", "s4": "delta"}
ROLES = ["coder", "reviewer", "designer", "tester", "intern", "coordinator", None, None, None]
TOOLS = ["Read", "Edit", "Bash", "WebFetch", "Agent", "mcp__x", "SendMessage", "Grep"]
KIND = {"Read": "read", "Grep": "read", "Edit": "edit", "Bash": "bash", "WebFetch": "web", "Agent": "agent",
        "SendMessage": "chat"}
FIELDS = ["state", "role", "label", "slot", "chat", "face", "text", "tool", "fail", "chat_x"]


def gen(r):
    steps, ready_at = [], r.randint(0, 25)
    for i in range(r.randint(20, 90)):
        if i == ready_at:
            steps.append({"ready": True})
        sid = r.choice(SIDS)
        ev = {"session": sid, "cwd": r.choice(["/a", "/b"])}
        if r.random() < 0.6:
            ev["pid"] = PIDS[sid]
        if r.random() < 0.3:
            ev["name"] = NAMES[sid]
        role = r.choice(ROLES)
        if role:
            ev["role"] = role
        e = r.choice(["SessionStart", "UserPromptSubmit", "PreToolUse", "PreToolUse", "PostToolUse", "PostToolUse",
                      "PostToolUseFailure", "Notification", "Stop", "SubagentStop", "SessionEnd"])
        ev["event"] = e
        if e.startswith("P") and "Tool" in e:
            t = r.choice(TOOLS)
            ev["tool_name"], ev["tool"] = t, KIND.get(t, "other")
            if r.random() < 0.7:
                ev["target"] = r.choice(["web/app.js", "git status", "x.example.com", "Find hooks"])
            if t == "SendMessage" and e == "PreToolUse":
                ev["say"] = r.choice(["hi there", "looks good", "…", "\U0001f4ac"])
                o = r.choice(SIDS + ["zz"])
                ev["to"] = r.choice([str(PIDS.get(o, 999)), NAMES.get(o, "nobody")])
            if e == "PostToolUseFailure":
                ev["ok"] = False
        if e == "Notification" and r.random() < 0.7:
            ev["ntype"] = r.choice(["permission_prompt", "idle_prompt", "elicitation_dialog", "auth_success"])
        steps.append({"ev": ev, "ago_ms": r.choice([0, 0, 0, 500, 3000, 70000, 400000, 9000000])})
        x = r.random()
        if x < 0.35:
            steps.append({"advance": r.choice([100, 600, 1500, 2000, 4000, 8000, 21000, 190000, 310000, 610000, 7300000])})
        elif x < 0.5:
            steps.append({"tick": True})
        steps.append({"snap": True})
    if not any("ready" in st for st in steps):
        steps.append({"ready": True})
    steps += [{"advance": 9000}, {"snap": True}, {"tick": True}, {"snap": True}]
    return {"name": "fuzz", "start": "2026-11-28T12:00:00Z",
            "homes": {"s1": [20, 70], "s2": [40, 70], "s3": [60, 70], "s4": [80, 70]}, "steps": steps}


def py_run(vec):
    clock = Clock(M.parse_ts(vec["start"]))
    homes = vec["homes"]
    m = M.Model(clock=clock, home_of=lambda s: tuple(homes.get(s.id, (50, 75))), rng=random.Random(0))
    m.begin_replay()
    out = []
    for step in vec["steps"]:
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
        elif "snap" in step:
            out.append({sid: {"state": s.state, "role": s.role, "label": s.shown_label, "slot": s.slot, "chat": s.chat,
                              "face": s.face, "text": s.text, "tool": s.tool, "fail": s.fail, "chat_x": s.chat_x}
                        for sid, s in m.sessions.items()})
    return out


@unittest.skipUnless(shutil.which("node"), "node not installed")
class ParityFuzz(unittest.TestCase):
    def test_app_js_and_model_py_agree(self):
        vecs = {seed: gen(random.Random(seed)) for seed in SEEDS}
        with tempfile.NamedTemporaryFile("w", suffix=".json", delete=False) as f:
            json.dump(list(vecs.values()), f)
            path = f.name
        try:
            r = subprocess.run(["node", os.path.join(HERE, "test_vectors.js"), path], capture_output=True, text=True,
                               timeout=120)
        finally:
            os.unlink(path)
        self.assertEqual(r.returncode, 0, r.stderr[-2000:])
        js_all = json.loads(r.stdout)
        self.assertEqual(len(js_all), len(vecs))
        for (seed, vec), js in zip(vecs.items(), js_all):
            py = py_run(vec)
            for i, (a, b) in enumerate(zip(js, py)):
                if a != b:
                    diffs = [(sid, f, (a.get(sid) or {}).get(f, "<absent>"), (b.get(sid) or {}).get(f, "<absent>"))
                             for sid in sorted(set(a) | set(b)) for f in FIELDS
                             if (a.get(sid) or {}).get(f, "<absent>") != (b.get(sid) or {}).get(f, "<absent>")]
                    self.fail("seed %d diverges at snapshot %d (js vs py): %s" % (seed, i, diffs[:4]))
            self.assertEqual(len(js), len(py), "seed %d: snapshot count" % seed)


if __name__ == "__main__":
    unittest.main()
