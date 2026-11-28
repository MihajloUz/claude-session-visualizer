#!/usr/bin/env python3
"""Claude Code hook -> one JSON line in events.jsonl.

Reads the hook payload on stdin. Never raises, never prints, always exits 0.
Logs only: ts, session, event, tool, short target, cwd, ok (PostToolUse), role claim.
"""
import json
import os
import re
import sys
import time

MAX = 80
ROLE_RE = re.compile(r"agentviz-role=([A-Za-z]+)")
EVENTS = {"SessionStart", "SessionEnd", "UserPromptSubmit", "PreToolUse",
          "PostToolUse", "Stop", "SubagentStop"}
PATH_KEYS = ("file_path", "notebook_path", "path")


def log_path():
    return os.environ.get("AGENTVIZ_LOG") or os.path.join(
        os.path.dirname(os.path.abspath(__file__)), "events.jsonl")


def short(s):
    return " ".join(s.split())[:MAX]


def rel(p, cwd):
    if cwd and p.startswith(cwd.rstrip("/") + "/"):
        return p[len(cwd.rstrip("/")) + 1:]
    return p


def target_of(tool, inp, cwd):
    if not isinstance(inp, dict):
        return None
    if tool == "Bash":
        v = inp.get("command")
    elif tool in ("Agent", "Task"):
        v = inp.get("description")
    elif tool == "WebFetch":
        v = inp.get("url")
    elif tool == "WebSearch":
        v = inp.get("query")
    else:
        v = next((inp[k] for k in PATH_KEYS if isinstance(inp.get(k), str)), None)
        if isinstance(v, str):
            v = rel(v, cwd)
        elif tool in ("Grep", "Glob"):
            v = inp.get("pattern")
    return short(v) if isinstance(v, str) and v.strip() else None


def ok_of(resp):
    if isinstance(resp, dict):
        return not (resp.get("is_error") is True or resp.get("error")
                    or resp.get("success") is False)
    if isinstance(resp, str):
        return not resp.lstrip().lower().startswith("error")
    return True


def build(d):
    event = d.get("hook_event_name")
    if event not in EVENTS:
        return None
    cwd = d.get("cwd") if isinstance(d.get("cwd"), str) else ""
    line = {"ts": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
            "session": str(d.get("session_id") or "unknown")[:64],
            "event": event, "cwd": cwd}
    tool = d.get("tool_name")
    if event in ("PreToolUse", "PostToolUse") and isinstance(tool, str):
        line["tool"] = tool[:MAX]
        inp = d.get("tool_input")
        t = target_of(tool, inp, cwd)
        if t:
            line["target"] = t
        if tool == "Bash" and isinstance(inp, dict) and isinstance(inp.get("command"), str):
            m = ROLE_RE.search(inp["command"])
            if m:
                line["role"] = m.group(1).lower()
        if event == "PostToolUse":
            line["ok"] = ok_of(d.get("tool_response"))
    return line


def main():
    try:
        d = json.loads(sys.stdin.read() or "null")
        if not isinstance(d, dict):
            return
        line = build(d)
        if line is None:
            return
        data = (json.dumps(line, separators=(",", ":")) + "\n").encode()
        fd = os.open(log_path(), os.O_WRONLY | os.O_APPEND | os.O_CREAT, 0o644)
        try:
            os.write(fd, data)
        finally:
            os.close(fd)
    except BaseException:
        pass


if __name__ == "__main__":
    main()
    os._exit(0)
