#!/usr/bin/env python3
"""Write a believable stream of fake hook events for a demo without real hooks.

Usage:
  python3 agentviz/server.py &            # then open http://localhost:8765
  python3 tests/fake_events.py            # 4 core roles, planner, tester, intern (unknown) + a plain crab
  python3 tests/fake_events.py --speed 3 --duration 60 --log /tmp/x.jsonl

Lines use the events.jsonl format from docs/design.md (v2) and are appended to
$AGENTVIZ_LOG / --log / agentviz/events.jsonl, one os.write per line, like log.py.
"""
import argparse
import json
import os
import random
import threading
import time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
CWD = ROOT
LOCK = threading.Lock()
SIDS = {}   # role -> session id, so the conversation thread can find the crabs

CONVO = [("coder", "reviewer", "log.py is ready for review"),
         ("reviewer", "coder", "Found a leak, fixing notes now"),
         ("coder", "reviewer", "Fixed! Please rerun the fuzz"),
         ("reviewer", "coder", "Passes. Ship it."),
         ("designer", "coder", "New crab art is in"),
         ("coder", "designer", "Looks great!"),
         ("planner", "tester", None)]   # no summary -> say defaults to the speech emoji

TOOLS = {
    "coder": [("Read", "read", "agentviz/log.py"), ("Edit", "edit", "agentviz/log.py"),
              ("Edit", "edit", "web/app.js"), ("Bash", "bash", "python3 pytest"),
              ("Bash", "bash", "git commit"), ("Grep", "read", "def main"),
              ("Write", "edit", "tests/test_log.py")],
    "reviewer": [("Read", "read", "agentviz/log.py"), ("Read", "read", "web/app.js"),
                 ("Grep", "read", "os.write"), ("Bash", "bash", "python3 pytest"),
                 ("Bash", "bash", "git diff")],
    "designer": [("Write", "edit", "web/style.css"), ("Edit", "edit", "web/mascots/coder.svg"),
                 ("Read", "read", "docs/design.md"), ("WebFetch", "web", "developer.mozilla.org"),
                 ("Edit", "edit", "web/playfield.svg")],
    "joker": [("Edit", "edit", "web/quips.json")],
    "planner": [("Read", "read", "docs/design.md"), ("Write", "edit", "docs/plan.md"),
                ("Agent", "agent", "Plan the server work")],
    "tester": [("Bash", "bash", "python3 pytest"), ("Read", "read", "tests/test_log.py"),
               ("Bash", "bash", "make test")],
    "intern": [("Read", "read", "README.md"), ("Grep", "read", "TODO")],   # unknown role -> plain
    "plain": [("WebSearch", "web", "server-sent events python"), ("Read", "read", "README.md"),
              ("Agent", "agent", "Explore the repo"), ("mcp__docs__read", "other", None)],
}


def ts():
    t = time.time()
    return time.strftime("%Y-%m-%dT%H:%M:%S", time.gmtime(t)) + ".%03dZ" % (int(t * 1000) % 1000)


class Writer:
    def __init__(self, path):
        self.path = path
        self.ident = {}   # session -> (pid, name), like log.py's pid/name fields

    def emit(self, session, role, event, **kw):
        line = {"ts": ts(), "session": session, "event": event, **kw}
        pid, name = self.ident.get(session, (None, None))
        if pid:
            line["pid"] = pid
        if name and event in ("SessionStart", "PreToolUse"):
            line["name"] = name
        if role != "plain":
            line["role"] = role
        line["cwd"] = CWD
        data = (json.dumps(line, separators=(",", ":")) + "\n").encode()
        with LOCK:
            fd = os.open(self.path, os.O_WRONLY | os.O_APPEND | os.O_CREAT, 0o600)
            try:
                os.write(fd, data)
            finally:
                os.close(fd)


def agent(w, role, speed, stop, rng):
    sid = "fake-%s-%04x" % (role, rng.randrange(65536))
    w.ident[sid] = (rng.randrange(10000, 999999), "demo-" + role)
    SIDS[role] = sid
    nap = lambda a, b: stop.wait(rng.uniform(a, b) / speed)
    claimed = role == "plain"
    w.emit(sid, "plain", "SessionStart")
    nap(1, 3)
    if not claimed:
        w.emit(sid, role, "PreToolUse", tool="bash", tool_name="Bash", target="echo")
        w.emit(sid, role, "PostToolUse", tool="bash", tool_name="Bash", target="echo")
    while not stop.is_set():
        w.emit(sid, role, "UserPromptSubmit")
        nap(1, 4)
        for _ in range(rng.randint(1, 1 if role == "joker" else 7)):
            if stop.is_set():
                break
            name, kind, target = rng.choice(TOOLS[role])
            kw = {"tool": kind, "tool_name": name}
            if target:
                kw["target"] = target
            w.emit(sid, role, "PreToolUse", **kw)
            if rng.random() < 0.08:
                w.emit(sid, role, "Notification", ntype="permission_prompt")
                nap(4, 9)
            nap(0.5, 4 if kind != "bash" else 7)
            if rng.random() < 0.1:
                w.emit(sid, role, "PostToolUseFailure", ok=False, **kw)
            else:
                w.emit(sid, role, "PostToolUse", **kw)
            if kind == "agent":
                w.emit(sid, role, "SubagentStop")
            nap(0.5, 2.5)
        w.emit(sid, role, "Stop")
        if rng.random() < 0.3:
            nap(3, 6)
            w.emit(sid, role, "Notification", ntype="idle_prompt")   # must NOT make it ask
        nap(6, 20 if role != "joker" else 60)
    w.emit(sid, role, "SessionEnd")


def conversation(w, speed, stop, rng):
    """A little back-and-forth between crabs, addressed by pid (socket style) or by name."""
    stop.wait(12 / speed)
    while not stop.is_set():
        for frm, to, say in CONVO:
            if stop.is_set() or frm not in SIDS or to not in SIDS:
                continue
            sid, target = SIDS[frm], w.ident[SIDS[to]]
            addr = str(target[0]) if rng.random() < 0.5 else target[1]   # pid or name
            kw = {"tool": "chat", "tool_name": "SendMessage", "to": addr}
            if say:
                kw["say"] = say
            w.emit(sid, frm, "PreToolUse", **kw)
            w.emit(sid, frm, "PostToolUse", tool="chat", tool_name="SendMessage")
            stop.wait(rng.uniform(3, 7) / speed)
        stop.wait(rng.uniform(20, 40) / speed)


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("--log", default=os.environ.get("AGENTVIZ_LOG")
                    or os.path.join(ROOT, "agentviz", "events.jsonl"))
    ap.add_argument("--speed", type=float, default=1.0, help="time multiplier (2 = twice as fast)")
    ap.add_argument("--duration", type=float, default=0, help="seconds to run (0 = until Ctrl-C)")
    ap.add_argument("--seed", type=int, default=None)
    a = ap.parse_args()
    rng = random.Random(a.seed)
    w, stop = Writer(a.log), threading.Event()
    print(f"fake_events: writing to {a.log} (Ctrl-C to stop)", flush=True)
    threads = [threading.Thread(target=conversation, args=(w, a.speed, stop, random.Random(rng.random())),
                                daemon=True)]
    threads[0].start()
    for i, role in enumerate(["coder", "reviewer", "designer", "joker", "planner", "tester", "intern", "plain"]):
        t = threading.Thread(target=agent, args=(w, role, a.speed, stop, random.Random(rng.random())),
                             daemon=True)
        threads.append(t)
        t.start()
        stop.wait(1.5 / a.speed)   # stagger the walk-ins
    try:
        if a.duration:
            stop.wait(a.duration)
        else:
            while True:
                time.sleep(3600)
    except KeyboardInterrupt:
        pass
    stop.set()
    for t in threads:
        t.join(timeout=2)   # lets each agent emit SessionEnd


if __name__ == "__main__":
    main()
