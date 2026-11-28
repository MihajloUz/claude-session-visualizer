"""Tests for agentviz/install.py. Everything runs in temp dirs; HOME is overridden for --user."""
import glob
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
INSTALL = os.path.join(ROOT, "agentviz", "install.py")
LOG_PY = os.path.join(ROOT, "agentviz", "log.py")
EVENTS = ["PreToolUse", "PostToolUse", "PostToolUseFailure", "SessionStart", "SessionEnd",
          "UserPromptSubmit", "Notification", "Stop", "SubagentStop"]
TOOL_EVENTS = {"PreToolUse", "PostToolUse", "PostToolUseFailure"}


class InstallTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.proj = os.path.join(self.tmp.name, "proj")
        self.home = os.path.join(self.tmp.name, "home")
        os.makedirs(self.proj)
        os.makedirs(self.home)

    def tearDown(self):
        self.tmp.cleanup()

    def run_install(self, *args, ok=True):
        env = dict(os.environ, HOME=self.home)
        r = subprocess.run([sys.executable, INSTALL, *args], capture_output=True, text=True,
                           env=env, timeout=20)
        if ok:
            self.assertEqual(r.returncode, 0, r.stderr)
        return r

    def settings_path(self, base=None):
        return os.path.join(base or self.proj, ".claude", "settings.json")

    def load(self, base=None):
        with open(self.settings_path(base)) as f:
            return json.load(f)

    def write(self, data, base=None):
        p = self.settings_path(base)
        os.makedirs(os.path.dirname(p), exist_ok=True)
        with open(p, "w") as f:
            f.write(data if isinstance(data, str) else json.dumps(data, indent=2))

    def ours(self, settings):
        """{event: [command, ...]} of agentviz hooks."""
        out = {}
        for ev, groups in settings.get("hooks", {}).items():
            for g in groups:
                for h in g.get("hooks", []):
                    if "agentviz/log.py" in h.get("command", ""):
                        out.setdefault(ev, []).append(h)
        return out

    def backups(self, base=None):
        return glob.glob(self.settings_path(base) + ".bak-*")

    # ---------------------------------------------------------------- project
    def test_fresh_project_install(self):
        self.run_install("--project", self.proj)
        s = self.load()
        ours = self.ours(s)
        self.assertEqual(sorted(ours), sorted(EVENTS))
        for ev, hooks in ours.items():
            self.assertEqual(len(hooks), 1)
            h = hooks[0]
            self.assertEqual(h["type"], "command")
            self.assertEqual(h["timeout"], 5)
            self.assertIn(LOG_PY, h["command"])      # absolute path to THIS repo's log.py
            self.assertTrue(h["command"].startswith("python3 -S "))
            self.assertTrue(h["command"].endswith(" 2>/dev/null || true"))
        for ev in EVENTS:
            g = s["hooks"][ev][0]
            self.assertEqual(g.get("matcher"), "*" if ev in TOOL_EVENTS else None)
        self.assertEqual(self.backups(), [])          # nothing to back up

    def test_command_actually_runs_and_logs_centrally(self):
        self.run_install("--project", self.proj)
        cmd = self.ours(self.load())["Stop"][0]["command"]
        log = os.path.join(self.tmp.name, "central.jsonl")
        payload = json.dumps({"session_id": "x", "hook_event_name": "Stop", "cwd": self.proj})
        r = subprocess.run(["sh", "-c", cmd], input=payload, text=True, cwd=self.proj,
                           env=dict(os.environ, AGENTVIZ_LOG=log), capture_output=True)
        self.assertEqual((r.returncode, r.stdout, r.stderr), (0, "", ""))
        with open(log) as f:
            self.assertEqual(json.loads(f.read())["cwd"], self.proj)

    def test_merge_keeps_existing_hooks_and_settings(self):
        existing = {
            "permissions": {"allow": ["Bash(ls:*)"]},
            "hooks": {
                "PreToolUse": [{"matcher": "Bash", "hooks": [{"type": "command", "command": "echo mine"}]}],
                "Stop": [{"hooks": [{"type": "command", "command": "notify-send done"}]}],
                "SomeOtherEvent": [{"hooks": [{"type": "command", "command": "x"}]}],
            },
        }
        self.write(existing)
        self.run_install("--project", self.proj)
        s = self.load()
        self.assertEqual(s["permissions"], existing["permissions"])
        self.assertIn(existing["hooks"]["PreToolUse"][0], s["hooks"]["PreToolUse"])
        self.assertIn(existing["hooks"]["Stop"][0], s["hooks"]["Stop"])
        self.assertEqual(s["hooks"]["SomeOtherEvent"], existing["hooks"]["SomeOtherEvent"])
        self.assertEqual(sorted(self.ours(s)), sorted(EVENTS))
        # backup holds the original, byte for byte
        (bak,) = self.backups()
        with open(bak) as f:
            self.assertEqual(json.load(f), existing)

    def test_idempotent(self):
        self.run_install("--project", self.proj)
        first = self.load()
        r = self.run_install("--project", self.proj)
        self.assertEqual(self.load(), first)
        self.assertIn("already", r.stdout.lower())
        self.assertEqual(self.backups(), [])          # no write, no backup

    def test_replaces_old_agentviz_entries(self):
        # e.g. this repo's own $CLAUDE_PROJECT_DIR-style hooks, or an old checkout path
        old = 'python3 -S "/old/place/agentviz/log.py" 2>/dev/null || true'
        self.write({"hooks": {ev: [{"hooks": [{"type": "command", "command": old, "timeout": 5}]}]
                              for ev in ("Stop", "PreToolUse")}})
        self.run_install("--project", self.proj)
        ours = self.ours(self.load())
        for ev in EVENTS:
            self.assertEqual(len(ours[ev]), 1, ev)
            self.assertIn(LOG_PY, ours[ev][0]["command"])

    def test_invalid_json_is_not_clobbered(self):
        self.write("{ this is not json")
        r = self.run_install("--project", self.proj, ok=False)
        self.assertNotEqual(r.returncode, 0)
        with open(self.settings_path()) as f:
            self.assertEqual(f.read(), "{ this is not json")
        self.assertEqual(self.backups(), [])

    def test_wrong_shapes_are_not_clobbered(self):
        for bad in ([1, 2], {"hooks": []}, {"hooks": {"Stop": {"not": "a list"}}}):
            with self.subTest(bad=bad):
                self.write(bad)
                r = self.run_install("--project", self.proj, ok=False)
                self.assertNotEqual(r.returncode, 0)
                with open(self.settings_path()) as f:
                    self.assertEqual(json.load(f), bad)

    def test_missing_project_dir(self):
        r = self.run_install("--project", os.path.join(self.tmp.name, "nope"), ok=False)
        self.assertNotEqual(r.returncode, 0)

    def test_uninstall_project(self):
        existing = {"hooks": {"Stop": [{"hooks": [{"type": "command", "command": "notify-send done"}]}],
                              "PreToolUse": [{"matcher": "Bash", "hooks": [
                                  {"type": "command", "command": "echo mine"}]}]},
                    "env": {"A": "1"}}
        self.write(existing)
        self.run_install("--project", self.proj)
        self.run_install("--project", self.proj, "--uninstall")
        s = self.load()
        self.assertEqual(self.ours(s), {})
        self.assertEqual(s, existing)                 # exactly back to what the user had
        self.assertEqual(len(self.backups()), 2)

    def test_uninstall_drops_empty_hooks(self):
        self.run_install("--project", self.proj)
        self.run_install("--project", self.proj, "--uninstall")
        self.assertEqual(self.load(), {})

    def test_uninstall_when_absent(self):
        r = self.run_install("--project", self.proj, "--uninstall")
        self.assertIn("nothing", r.stdout.lower())
        self.assertFalse(os.path.exists(self.settings_path()))

    def test_mixed_group_keeps_other_hook(self):
        # our hook sharing a group with someone else's: uninstall removes only ours
        cmd = f'python3 -S "{LOG_PY}" 2>/dev/null || true'
        self.write({"hooks": {"Stop": [{"hooks": [
            {"type": "command", "command": cmd, "timeout": 5},
            {"type": "command", "command": "notify-send done"}]}]}})
        self.run_install("--project", self.proj, "--uninstall")
        self.assertEqual(self.load(), {"hooks": {"Stop": [{"hooks": [
            {"type": "command", "command": "notify-send done"}]}]}})

    # ---------------------------------------------------------------- user
    def test_user_prints_only(self):
        r = self.run_install("--user")
        self.assertFalse(os.path.exists(self.settings_path(self.home)))
        self.assertIn('"hooks"', r.stdout)
        self.assertIn(LOG_PY, r.stdout)
        self.assertIn("--write", r.stdout)

    def test_user_write(self):
        self.write({"model": "x"}, base=self.home)
        self.run_install("--user", "--write")
        s = self.load(self.home)
        self.assertEqual(s["model"], "x")
        self.assertEqual(sorted(self.ours(s)), sorted(EVENTS))
        self.assertEqual(len(self.backups(self.home)), 1)

    def test_user_uninstall_needs_write(self):
        self.run_install("--user", "--write")
        before = self.load(self.home)
        self.run_install("--user", "--uninstall")      # dry run
        self.assertEqual(self.load(self.home), before)
        self.run_install("--user", "--uninstall", "--write")
        self.assertEqual(self.ours(self.load(self.home)), {})

    def test_project_and_user_are_exclusive(self):
        r = self.run_install("--project", self.proj, "--user", ok=False)
        self.assertNotEqual(r.returncode, 0)
        r = self.run_install(ok=False)
        self.assertNotEqual(r.returncode, 0)


class CentralLogTest(unittest.TestCase):
    def test_log_path_follows_log_py_not_cwd(self):
        # A copy of log.py in its own dir, run from an unrelated cwd, logs next to itself.
        with tempfile.TemporaryDirectory() as t:
            repo = os.path.join(t, "repo", "agentviz")
            os.makedirs(repo)
            shutil.copy(LOG_PY, repo)
            other = os.path.join(t, "elsewhere")
            os.makedirs(other)
            env = {k: v for k, v in os.environ.items() if k != "AGENTVIZ_LOG"}
            payload = json.dumps({"session_id": "s", "hook_event_name": "Stop", "cwd": other})
            r = subprocess.run([sys.executable, "-S", os.path.join(repo, "log.py")], input=payload,
                               text=True, cwd=other, env=env, capture_output=True)
            self.assertEqual(r.returncode, 0)
            with open(os.path.join(repo, "events.jsonl")) as f:
                self.assertEqual(json.loads(f.read())["cwd"], other)
            self.assertEqual(os.listdir(other), [])


if __name__ == "__main__":
    unittest.main()
