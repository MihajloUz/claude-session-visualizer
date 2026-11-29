"""visual-claude app: terminal restore in a real pty, key parsing, render-at-every-size smoke test."""
import json
import os
import pty
import random
import select
import signal
import sys
import tempfile
import time
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
from agentviz.tui import app as APP  # noqa: E402
from agentviz.tui import model as M  # noqa: E402
from agentviz.tui import view as V  # noqa: E402
from agentviz.tui.art import Art  # noqa: E402


def run_in_pty(keys, log, kill=None, env_extra=None):
    """Start the app in a pty, send keys (or a signal), return (exit status, all output)."""
    pid, fd = pty.fork()
    if pid == 0:
        os.environ.update({"TERM": "xterm-256color", "COLORTERM": "truecolor", "AGENTVIZ_LOG": log,
                           "XDG_CONFIG_HOME": os.path.dirname(log), **(env_extra or {})})
        os.chdir(ROOT)
        os.execv(sys.executable, [sys.executable, "-m", "agentviz.tui"])
    out = b""
    deadline = time.time() + 15

    def drain(t):
        nonlocal out
        end = time.time() + t
        while time.time() < end:
            r, _, _ = select.select([fd], [], [], 0.05)
            if r:
                try:
                    chunk = os.read(fd, 65536)
                except OSError:
                    return False
                if not chunk:
                    return False
                out += chunk
        return True

    drain(1.5)                                        # let it start and draw
    if kill:
        os.kill(pid, kill)
    else:
        os.write(fd, keys)
    done, status = 0, 0
    while time.time() < deadline:
        alive = drain(0.2)              # False once the pty hits EOF; the child may not be reapable yet
        done, status = os.waitpid(pid, os.WNOHANG)
        if done:
            break
        if not alive:
            time.sleep(0.05)
    if not done:
        os.kill(pid, signal.SIGKILL)
        _, status = os.waitpid(pid, 0)
        raise AssertionError("app did not exit; output tail: %r" % out[-300:])
    drain(0.2)
    os.close(fd)
    return status, out


class Restore(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.log = os.path.join(self.tmp.name, "events.jsonl")
        with open(self.log, "w") as f:
            for i, role in enumerate(["coder", "reviewer"]):
                f.write(json.dumps({"ts": "2026-11-28T12:00:00.000Z", "session": "s%d" % i, "event": "SessionStart",
                                    "role": role, "cwd": "/p"}) + "\n")
                f.write(json.dumps({"session": "s%d" % i, "event": "PreToolUse", "tool": "edit",
                                    "target": "\x1b]0;pwned\x07evil‮.py", "role": role}) + "\n")

    def tearDown(self):
        self.tmp.cleanup()

    def check(self, status, out):
        self.assertTrue(os.WIFEXITED(status), status)
        text = out.decode("utf-8", "replace")
        self.assertIn(APP.ENTER_SEQ, text)
        self.assertTrue(text.rstrip().endswith(APP.LEAVE_SEQ) or APP.LEAVE_SEQ in text[-200:], repr(text[-200:]))
        self.assertNotIn("\x1b]0;pwned", text)       # log text never reaches the terminal raw
        self.assertNotIn("‮", text)
        self.assertNotIn("Traceback", text)

    def test_q_quits_and_restores(self):
        status, out = run_in_pty(b"q", self.log)
        self.check(status, out)
        self.assertEqual(os.WEXITSTATUS(status), 0)

    def test_ctrl_c_quits_and_restores(self):
        self.check(*run_in_pty(b"\x03", self.log))

    def test_sigterm_restores(self):
        self.check(*run_in_pty(b"", self.log, kill=signal.SIGTERM))

    def test_external_sigtstp_restores_then_resumes(self):
        # Under pty.fork the app is a session leader in an orphaned process group, where the kernel
        # discards the stop itself; what we can check is that SIGTSTP restores the terminal first,
        # then the app re-enters cleanly and still quits normally.
        pid, fd = pty.fork()
        if pid == 0:
            os.environ.update({"TERM": "xterm-256color", "AGENTVIZ_LOG": self.log, "XDG_CONFIG_HOME": self.tmp.name})
            os.chdir(ROOT)
            os.execv(sys.executable, [sys.executable, "-m", "agentviz.tui"])
        out = b""

        def drain(t):
            nonlocal out
            end = time.time() + t
            while time.time() < end:
                if select.select([fd], [], [], 0.05)[0]:
                    try:
                        out += os.read(fd, 65536)
                    except OSError:
                        return
        try:
            drain(1.5)
            mark = len(out)
            os.kill(pid, signal.SIGTSTP)
            drain(1.0)
            after = out[mark:].decode("utf-8", "replace")
            self.assertIn(APP.LEAVE_SEQ, after)                      # restored before (trying to) stop
            self.assertIn(APP.ENTER_SEQ, after[after.index(APP.LEAVE_SEQ):])   # and re-entered after
            os.kill(pid, signal.SIGCONT)
            os.write(fd, b"q")
            end = time.time() + 10
            while time.time() < end:
                drain(0.2)
                done, status = os.waitpid(pid, os.WNOHANG)
                if done:
                    break
            else:
                self.fail("app did not quit after SIGTSTP/SIGCONT")
            self.assertTrue(os.WIFEXITED(status))
        finally:
            try:
                os.kill(pid, signal.SIGKILL)
                os.waitpid(pid, 0)
            except (ProcessLookupError, ChildProcessError):
                pass
            os.close(fd)

    def test_fps_validated(self):
        import argparse
        for bad in ("0", "-3", "61", "x"):
            with self.assertRaises(argparse.ArgumentTypeError):
                APP._fps(bad)
        self.assertEqual(APP._fps("12"), 12)

    def test_keys_then_quit(self):
        self.check(*run_in_pty(b"\x1b[C\x1b[D\r\x1b?\x1bTMS\x1b[B\r\x1bq", self.log))


class Keys(unittest.TestCase):
    def test_parse(self):
        self.assertEqual(APP.parse_keys("\x1b[C\x1b[Dq\r\t\x1b[Z\x03"), ["right", "left", "q", "enter", "tab", "backtab", "quit"])
        self.assertEqual(APP.parse_keys("\x1b"), ["esc"])
        self.assertEqual(APP.parse_keys("\x1b[200~x"), ["x"])          # unknown CSI dropped
        self.assertEqual(APP.parse_keys("\x1b[1;5Cy"), ["y"])


class EverySize(unittest.TestCase):
    """Smoke: render with panels/modals at many sizes; no exceptions, no out-of-bounds cells."""

    def test_render_every_size(self):
        art = Art()
        m = M.Model(clock=lambda: 1795867200000)
        m.ready()
        for i, role in enumerate(["coder", "reviewer", "intern", "joker", None, "coder"]):
            m.handle({"session": "s%d" % i, "event": "UserPromptSubmit", "role": role, "cwd": "/p/%d" % (i % 2),
                      "ts": "2026-11-28T12:00:00Z"})
            m.handle({"session": "s%d" % i, "event": "PreToolUse", "tool": "edit", "target": "日本語\x1b[2J" * 5,
                      "ts": "2026-11-28T12:00:00Z"})
        m.handle({"session": "s1", "event": "Notification", "ntype": "permission_prompt", "ts": "2026-11-28T12:00:00Z"})
        ui = V.UI()
        ui.picker = [{"label": "All folders", "path": None, "crabs": 3, "hooked": False},
                     {"label": "x" * 80, "path": "/x", "crabs": 0, "hooked": True}]
        ui.message = ("installed \x1b[31m ok", "ui_ok")
        ui.confirm = "Add hooks to /some/very/long/path? " * 3
        rng = random.Random(5)
        full = os.environ.get("VISUAL_CLAUDE_FULL_SIZES") == "1"
        sizes = [(c, r) for c in range(0, 251) for r in range(0, 81)] if full else (
            [(c, r) for c in (0, 1, 29, 30, 31, 59, 60, 61, 99, 100, 140, 170, 230, 250) for r in (0, 1, 7, 8, 9, 19, 20, 30, 54, 80)]
            + [(rng.randint(1, 250), rng.randint(1, 80)) for _ in range(120)])
        modals = [None, "help", "details", "picker", "input", "confirm", "message"]
        for c, r in sizes:
            ui.modal = rng.choice(modals)
            ui.panel = rng.choice([None, "feed", "chats"])
            ui.selected = "s1"
            sc = V.render(m, art, ui, c, r, now_ms=1795867200000 + rng.randint(0, 5000))
            self.assertEqual(len(sc.cells), max(0, r))
            self.assertTrue(all(len(row) == max(0, c) for row in sc.cells), (c, r))
            out = sc.render()
            self.assertNotIn("\x1b[2J", out)               # the target's injected clear never survives
            self.assertNotIn("\x1b]", out)


if __name__ == "__main__":
    unittest.main()
