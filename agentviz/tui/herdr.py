"""herdr integration (spec v1.3): map crabs to herdr agent panes, focus them (J), prompt them (P).

Every call is an argv list (never a shell), has a 2s timeout, and is skipped unless we're running inside
herdr (HERDR_ENV=1, as herdr itself requires) with the `herdr` binary on PATH. Each function returns
(ok, message) for the UI; nothing raises.
"""
import json
import os
import re
import shutil
import subprocess
import time

TIMEOUT = 2.0
CACHE_TTL = 3.0
PANE_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9:_-]{0,63}")
SESSION_RE = re.compile(r"[A-Za-z0-9_-]{1,128}")

_cache = {"at": -1e9, "map": {}}


def available():
    if os.environ.get("HERDR_ENV") != "1":
        return False, "not running inside herdr"
    if not shutil.which("herdr"):
        return False, "herdr is not installed"
    return True, ""


def _run(args):
    try:
        r = subprocess.run(["herdr", *args], capture_output=True, text=True, timeout=TIMEOUT,
                           stdin=subprocess.DEVNULL)
    except subprocess.TimeoutExpired:
        return None, "herdr did not answer within %ds" % TIMEOUT
    except OSError as e:
        return None, "could not run herdr: %s" % e.strerror
    try:
        data = json.loads(r.stdout) if r.stdout.strip() else {}
    except ValueError:
        data = {}
    if r.returncode != 0:
        err = data.get("error") if isinstance(data, dict) else None
        msg = (err.get("message") or err.get("code")) if isinstance(err, dict) else (r.stderr.strip().splitlines() or ["failed"])[-1]
        return None, "herdr: %s" % msg
    return data, ""


def agent_map(force=False):
    """session_id -> pane_id for live herdr agents (cached ~3s)."""
    now = time.monotonic()
    if not force and now - _cache["at"] < CACHE_TTL:
        return _cache["map"]
    ok, _ = available()
    out = {}
    if ok:
        data, _ = _run(["agent", "list"])
        res = data.get("result") if isinstance(data, dict) else None
        agents = res.get("agents", res) if isinstance(res, dict) else res
        for a in agents if isinstance(agents, list) else []:
            if not isinstance(a, dict):
                continue
            sess = a.get("agent_session")
            sid = sess.get("value") if isinstance(sess, dict) else None
            pane = a.get("pane_id")
            if isinstance(sid, str) and SESSION_RE.fullmatch(sid) and isinstance(pane, str) and PANE_RE.fullmatch(pane):
                out[sid] = pane
    _cache.update(at=now, map=out)
    return out


def pane_for(session_id):
    ok, why = available()
    if not ok:
        return None, why
    pane = agent_map().get(session_id) or agent_map(force=True).get(session_id)
    if not pane:
        return None, "this crab isn't running in a herdr pane"
    return pane, ""


def focus(session_id):
    pane, why = pane_for(session_id)
    if not pane:
        return False, why
    data, err = _run(["agent", "focus", pane])
    return (True, "focused %s" % pane) if data is not None else (False, err)


def clean_prompt(text):
    """The user's words, minus controls/newlines; a leading '-' can't be read as a herdr flag."""
    t = "".join(" " if c in "\t\r\n" else c for c in (text or "") if c in "\t\r\n" or (ord(c) >= 0x20 and ord(c) != 0x7f
                                                                                   and not 0x80 <= ord(c) <= 0x9f))
    t = " ".join(t.split())
    return (" " + t) if t.startswith("-") else t


def prompt(session_id, text):
    t = clean_prompt(text)
    if not t.strip():
        return False, "nothing to send"
    pane, why = pane_for(session_id)
    if not pane:
        return False, why
    data, err = _run(["agent", "prompt", pane, t])
    return (True, "sent to %s" % pane) if data is not None else (False, err)
