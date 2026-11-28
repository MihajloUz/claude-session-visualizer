"""Tests for agentviz/install.py.

Each test runs a COPY of install.py + log.py inside a temp "repo", with HOME pointed at a temp dir,
so the real checkout, its installs.json and the real ~/.claude are never touched.
"""
import glob
import importlib.util
import json
import os
import shutil
import stat
import subprocess
import sys
import tempfile
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
EVENTS = ["PreToolUse", "PostToolUse", "PostToolUseFailure", "SessionStart", "SessionEnd",
          "UserPromptSubmit", "Notification", "Stop", "SubagentStop"]
TOOL_EVENTS = {"PreToolUse", "PostToolUse", "PostToolUseFailure"}


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        t = self.tmp.name
        self.repo = os.path.join(t, "repo")
        os.makedirs(os.path.join(self.repo, "agentviz"))
        for f in ("install.py", "log.py"):
            shutil.copy(os.path.join(ROOT, "agentviz", f), os.path.join(self.repo, "agentviz", f))
        self.install = os.path.join(self.repo, "agentviz", "install.py")
        self.log_py = os.path.join(self.repo, "agentviz", "log.py")
        self.proj = os.path.join(t, "proj")
        self.home = os.path.join(t, "home")
        os.makedirs(self.proj)
        os.makedirs(self.home)

    def tearDown(self):
        self.tmp.cleanup()

    def run_install(self, *args, ok=True, cwd=None):
        env = dict(os.environ, HOME=self.home)
        r = subprocess.run([sys.executable, self.install, *args], capture_output=True, text=True,
                           env=env, timeout=20, cwd=cwd or self.tmp.name)
        if ok:
            self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        return r

    def path(self, base=None, name="settings.local.json"):
        return os.path.join(base or self.proj, ".claude", name)

    def user_path(self):
        return self.path(self.home, "settings.json")

    def load(self, p=None):
        with open(p or self.path(), encoding="utf-8") as f:
            return json.load(f)

    def write(self, data, p=None, mode=None):
        p = p or self.path()
        os.makedirs(os.path.dirname(p), exist_ok=True)
        with open(p, "w", encoding="utf-8") as f:
            f.write(data if isinstance(data, str) else json.dumps(data, indent=2))
        if mode is not None:
            os.chmod(p, mode)

    def ours(self, settings):
        out = {}
        for ev, groups in settings.get("hooks", {}).items():
            for g in groups:
                for h in g.get("hooks", []):
                    if "agentviz/log.py" in h.get("command", ""):
                        out.setdefault(ev, []).append(h)
        return out

    def backups(self, p=None):
        return glob.glob((p or self.path()) + ".bak-*")

    def mode(self, p):
        return stat.S_IMODE(os.stat(p).st_mode)

    def registry(self):
        p = os.path.join(self.repo, "agentviz", "installs.json")
        if not os.path.exists(p):
            return {}
        with open(p) as f:
            return json.load(f)


class Project(Base):
    def test_fresh_install_is_local_and_private(self):
        r = self.run_install("--project", self.proj)
        self.assertIn("settings.local.json", r.stdout)
        self.assertFalse(os.path.exists(self.path(name="settings.json")))
        s = self.load()
        ours = self.ours(s)
        self.assertEqual(sorted(ours), sorted(EVENTS))
        for ev, hooks in ours.items():
            (h,) = hooks
            self.assertEqual((h["type"], h["timeout"]), ("command", 5))
            self.assertEqual(h["command"], "python3 -S %s 2>/dev/null || true" % self.log_py)
            self.assertEqual(s["hooks"][ev][0].get("matcher"), "*" if ev in TOOL_EVENTS else None)
        self.assertEqual(self.mode(self.path()), 0o600)
        self.assertEqual(self.backups(), [])
        self.assertEqual(list(self.registry()), [os.path.realpath(self.path())])

    def test_shared_flag(self):
        r = self.run_install("--project", self.proj, "--shared")
        self.assertIn("settings.json", r.stdout)
        self.assertEqual(sorted(self.ours(self.load(self.path(name="settings.json")))), sorted(EVENTS))
        self.assertFalse(os.path.exists(self.path()))

    def test_default_dir_is_cwd(self):
        self.run_install("--project", cwd=self.proj)
        self.assertEqual(sorted(self.ours(self.load())), sorted(EVENTS))

    def test_command_runs_and_logs_centrally(self):
        self.run_install("--project", self.proj)
        cmd = self.ours(self.load())["Stop"][0]["command"]
        env = {k: v for k, v in os.environ.items() if k != "AGENTVIZ_LOG"}
        payload = json.dumps({"session_id": "x", "hook_event_name": "Stop", "cwd": self.proj})
        r = subprocess.run(["sh", "-c", cmd], input=payload, text=True, cwd=self.proj, env=env,
                           capture_output=True)
        self.assertEqual((r.returncode, r.stdout, r.stderr), (0, "", ""))
        with open(os.path.join(self.repo, "agentviz", "events.jsonl")) as f:
            self.assertEqual(json.loads(f.read())["cwd"], self.proj)

    def test_merge_keeps_everything_and_backs_up(self):
        existing = {
            "permissions": {"allow": ["Bash(ls:*)"]},
            "hooks": {
                "PreToolUse": [{"matcher": "Bash", "hooks": [{"type": "command", "command": "echo mine"}]}],
                "Stop": [{"hooks": [{"type": "command", "command": "notify-send done"}]}],
                "SomeOtherEvent": [{"hooks": [{"type": "command", "command": "x"}]}],
            },
        }
        self.write(existing)
        with open(self.path(), "rb") as f:
            raw = f.read()
        self.run_install("--project", self.proj)
        s = self.load()
        self.assertEqual(s["permissions"], existing["permissions"])
        self.assertIn(existing["hooks"]["PreToolUse"][0], s["hooks"]["PreToolUse"])
        self.assertIn(existing["hooks"]["Stop"][0], s["hooks"]["Stop"])
        self.assertEqual(s["hooks"]["SomeOtherEvent"], existing["hooks"]["SomeOtherEvent"])
        (bak,) = self.backups()
        with open(bak, "rb") as f:
            self.assertEqual(f.read(), raw)

    def test_permissions_preserved(self):
        for m in (0o600, 0o640, 0o644):
            with self.subTest(mode=oct(m)):
                for b in self.backups():
                    os.remove(b)
                self.write({"env": {"API_KEY": "sk-secret"}}, mode=m)
                self.run_install("--project", self.proj, "--uninstall")   # no-op: no write
                self.run_install("--project", self.proj)
                self.assertEqual(self.mode(self.path()), m)
                (bak,) = self.backups()
                self.assertEqual(self.mode(bak), m)
                self.assertEqual(self.load()["env"], {"API_KEY": "sk-secret"})
                self.run_install("--project", self.proj, "--uninstall")
                self.assertEqual(self.mode(self.path()), m)

    def test_symlink_written_through(self):
        dot = os.path.join(self.tmp.name, "dotfiles")
        os.makedirs(dot)
        real = os.path.join(dot, "settings.local.json")
        self.write({"model": "x"}, p=real, mode=0o600)
        os.makedirs(os.path.dirname(self.path()))
        os.symlink(real, self.path())
        r = self.run_install("--project", self.proj)
        self.assertIn("symlink", r.stdout)
        self.assertTrue(os.path.islink(self.path()))
        s = self.load(real)
        self.assertEqual(s["model"], "x")
        self.assertEqual(sorted(self.ours(s)), sorted(EVENTS))
        self.assertEqual(self.mode(real), 0o600)
        self.assertEqual(len(self.backups(real)), 1)
        self.assertEqual(os.listdir(os.path.dirname(self.path())), ["settings.local.json"])

    def test_utf8_roundtrip(self):
        self.write({"note": "крабы 🦀 ü"})
        self.run_install("--project", self.proj)
        self.assertEqual(self.load()["note"], "крабы 🦀 ü")
        with open(self.path(), encoding="utf-8") as f:
            self.assertIn("🦀", f.read())

    def test_idempotent(self):
        self.run_install("--project", self.proj)
        with open(self.path(), "rb") as f:
            first = f.read()
        r = self.run_install("--project", self.proj)
        with open(self.path(), "rb") as f:
            self.assertEqual(f.read(), first)
        self.assertIn("already", r.stdout.lower())
        self.assertEqual(self.backups(), [])

    def test_replaces_old_agentviz_entries(self):
        old = 'python3 -S "$CLAUDE_PROJECT_DIR/agentviz/log.py" 2>/dev/null || true'
        self.write({"hooks": {ev: [{"hooks": [{"type": "command", "command": old, "timeout": 5}]}]
                              for ev in ("Stop", "PreToolUse")}})
        self.run_install("--project", self.proj)
        ours = self.ours(self.load())
        for ev in EVENTS:
            self.assertEqual(len(ours[ev]), 1, ev)
            self.assertIn(self.log_py, ours[ev][0]["command"])

    def test_bad_files_are_not_clobbered(self):
        for bad in ("{ not json", "[1, 2]", '{"hooks": []}', '{"hooks": {"Stop": {"x": 1}}}',
                    '{"hooks": {"Stop": [{"hooks": "nope"}]}}', b"\xff\xfe{}"):
            with self.subTest(bad=bad):
                p = self.path()
                os.makedirs(os.path.dirname(p), exist_ok=True)
                with open(p, "wb") as f:
                    f.write(bad if isinstance(bad, bytes) else bad.encode())
                r = self.run_install("--project", self.proj, ok=False)
                self.assertEqual(r.returncode, 2, r.stderr)
                with open(p, "rb") as f:
                    self.assertEqual(f.read(), bad if isinstance(bad, bytes) else bad.encode())
                self.assertEqual(self.backups(), [])

    def test_missing_project_dir(self):
        self.assertNotEqual(self.run_install("--project", "/nonexistent/x", ok=False).returncode, 0)


class Uninstall(Base):
    def test_roundtrip_is_exact(self):
        existing = {"hooks": {"Stop": [{"hooks": [{"type": "command", "command": "notify-send done"}]}],
                              "PreToolUse": [{"matcher": "Bash", "hooks": [
                                  {"type": "command", "command": "echo mine"}]}]},
                    "env": {"A": "1"}}
        self.write(existing)
        self.run_install("--project", self.proj)
        self.run_install("--project", self.proj, "--uninstall")
        self.assertEqual(self.load(), existing)
        self.assertEqual(len(self.backups()), 2)
        self.assertEqual(self.registry(), {})

    def test_drops_empty_hooks(self):
        self.run_install("--project", self.proj)
        self.run_install("--project", self.proj, "--uninstall")
        self.assertEqual(self.load(), {})

    def test_when_absent(self):
        r = self.run_install("--project", self.proj, "--uninstall")
        self.assertIn("nothing", r.stdout.lower())
        self.assertFalse(os.path.exists(self.path()))

    def test_mixed_group_keeps_other_hook(self):
        cmd = 'python3 -S "/x/agentviz/log.py" 2>/dev/null || true'
        self.write({"hooks": {"Stop": [{"hooks": [
            {"type": "command", "command": cmd, "timeout": 5},
            {"type": "command", "command": "notify-send done"}]}]}})
        self.run_install("--project", self.proj, "--uninstall")
        self.assertEqual(self.load(), {"hooks": {"Stop": [{"hooks": [
            {"type": "command", "command": "notify-send done"}]}]}})

    def test_list_and_uninstall_all(self):
        other = os.path.join(self.tmp.name, "other")
        os.makedirs(other)
        self.run_install("--project", self.proj)
        self.run_install("--project", other, "--shared")
        r = self.run_install("--list")
        self.assertIn(os.path.realpath(self.path()), r.stdout)
        self.assertIn(os.path.realpath(self.path(other, "settings.json")), r.stdout)
        # someone removes one by hand: --list says so
        os.remove(self.path(other, "settings.json"))
        self.assertIn("no longer there", self.run_install("--list").stdout)
        self.run_install("--uninstall", "--all")
        self.assertEqual(self.ours(self.load()), {})
        self.assertEqual(self.registry(), {})
        self.assertIn("no installs found", self.run_install("--list").stdout)
        self.assertIn("no recorded installs", self.run_install("--uninstall", "--all").stdout)

    def test_uninstall_all_survives_a_bad_entry(self):
        self.run_install("--project", self.proj)
        bad = os.path.join(self.tmp.name, "aaa", ".claude", "settings.local.json")
        self.write("{ not json", p=bad)
        reg = self.registry()
        reg[os.path.realpath(bad)] = {"where": "aaa", "since": "x"}      # sorts first
        with open(os.path.join(self.repo, "agentviz", "installs.json"), "w") as f:
            json.dump(reg, f)
        r = self.run_install("--uninstall", "--all", ok=False)
        self.assertEqual(r.returncode, 2)
        self.assertIn("not valid JSON", r.stderr)
        self.assertNotIn("Traceback", r.stderr)
        self.assertEqual(self.ours(self.load()), {})          # the good install was still removed

    @unittest.skipIf(os.geteuid() == 0, "root ignores directory permissions")
    def test_unwritable_folder_is_a_clean_error(self):
        os.chmod(self.proj, 0o500)
        try:
            r = self.run_install("--project", self.proj, ok=False)
        finally:
            os.chmod(self.proj, 0o700)
        self.assertEqual(r.returncode, 2)
        self.assertIn("error:", r.stderr)
        self.assertNotIn("Traceback", r.stderr)

    def test_all_needs_uninstall(self):
        self.assertNotEqual(self.run_install("--all", ok=False).returncode, 0)


class Duplicates(Base):
    def test_project_refused_when_user_hooks_exist(self):
        self.write({"hooks": {"Stop": [{"hooks": [{"type": "command",
                   "command": "python3 -S /elsewhere/agentviz/log.py"}]}]}}, p=self.user_path())
        r = self.run_install("--project", self.proj, ok=False)
        self.assertEqual(r.returncode, 3)
        self.assertIn(self.user_path(), r.stderr)
        self.assertFalse(os.path.exists(self.path()))
        self.run_install("--project", self.proj, "--force")
        self.assertEqual(sorted(self.ours(self.load())), sorted(EVENTS))

    def test_project_refused_when_other_project_file_has_hooks(self):
        self.run_install("--project", self.proj)                       # local
        r = self.run_install("--project", self.proj, "--shared", ok=False)
        self.assertEqual(r.returncode, 3)

    def test_user_refused_when_repo_or_tracked_project_has_hooks(self):
        self.run_install("--project", self.proj)
        r = self.run_install("--user", "--write", ok=False)
        self.assertEqual(r.returncode, 3)
        self.assertIn(os.path.realpath(self.path()), r.stderr)
        self.run_install("--project", self.proj, "--uninstall")
        self.write({"hooks": {"Stop": [{"hooks": [{"type": "command", "command":
                   'python3 -S "$CLAUDE_PROJECT_DIR/agentviz/log.py"'}]}]}},
                   p=self.path(self.repo, "settings.json"))
        self.assertEqual(self.run_install("--user", "--write", ok=False).returncode, 3)

    def test_uninstall_never_blocked(self):
        self.run_install("--project", self.proj)
        self.write({"hooks": {"Stop": [{"hooks": [{"type": "command",
                   "command": "/x/agentviz/log.py"}]}]}}, p=self.user_path())
        self.run_install("--project", self.proj, "--uninstall")


class OwnCheckout(Base):
    """This checkout's own hooks live in its .claude/settings.json, installed by hand (no registry entry)."""
    def setUp(self):
        super().setUp()
        self.write({"hooks": {ev: [{"hooks": [{"type": "command", "command":
                   'python3 -S "$CLAUDE_PROJECT_DIR/agentviz/log.py" 2>/dev/null || true', "timeout": 5}]}]
                   for ev in EVENTS}}, p=self.path(self.repo, "settings.json"))

    def test_list_shows_hand_installed_hooks(self):
        r = self.run_install("--list")
        self.assertIn(os.path.realpath(self.path(self.repo, "settings.json")), r.stdout)
        self.assertIn("set up by hand", r.stdout)

    def test_installing_into_the_checkout_itself_is_refused(self):
        r = self.run_install("--project", self.repo, ok=False)
        self.assertEqual(r.returncode, 3)
        self.assertIn("settings.json", r.stderr)
        self.assertFalse(os.path.exists(self.path(self.repo)))       # no settings.local.json written
        r = self.run_install("--project", ok=False, cwd=self.repo)     # same via cwd default
        self.assertEqual(r.returncode, 3)

    def test_uninstall_all_leaves_hand_installed_hooks(self):
        self.run_install("--uninstall", "--all")
        self.assertEqual(sorted(self.ours(self.load(self.path(self.repo, "settings.json")))), sorted(EVENTS))


class User(Base):
    def test_prints_only(self):
        r = self.run_install("--user")
        self.assertFalse(os.path.exists(self.user_path()))
        self.assertIn('"hooks"', r.stdout)
        self.assertIn(self.log_py, r.stdout)
        self.assertIn("--write", r.stdout)

    def test_write_and_uninstall_need_write(self):
        self.write({"model": "x"}, p=self.user_path(), mode=0o600)
        self.run_install("--user", "--write")
        s = self.load(self.user_path())
        self.assertEqual(s["model"], "x")
        self.assertEqual(sorted(self.ours(s)), sorted(EVENTS))
        self.assertEqual(self.mode(self.user_path()), 0o600)
        before = self.load(self.user_path())
        self.run_install("--user", "--uninstall")
        self.assertEqual(self.load(self.user_path()), before)
        self.run_install("--user", "--uninstall", "--write")
        self.assertEqual(self.load(self.user_path()), {"model": "x"})

    def test_exclusive_flags(self):
        self.assertNotEqual(self.run_install("--project", self.proj, "--user", ok=False).returncode, 0)
        self.assertNotEqual(self.run_install(ok=False).returncode, 0)


class Bin(Base):
    def setUp(self):
        super().setUp()
        os.makedirs(os.path.join(self.repo, "bin"))
        with open(os.path.join(self.repo, "bin", "visual-claude"), "w") as f:
            f.write("#!/bin/sh\n")
        self.dst = os.path.join(self.home, ".local", "bin", "visual-claude")

    def test_link_and_unlink(self):
        r = self.run_install("--bin")
        self.assertTrue(os.path.islink(self.dst))
        self.assertEqual(os.readlink(self.dst), os.path.join(self.repo, "bin", "visual-claude"))
        self.assertIn("not on your PATH", r.stdout)
        self.assertEqual(sorted(os.listdir(self.home)), [".local"])       # nothing else written
        self.assertIn("already linked", self.run_install("--bin").stdout)
        self.run_install("--bin", "--uninstall")
        self.assertFalse(os.path.lexists(self.dst))

    def test_refuses_foreign_file(self):
        os.makedirs(os.path.dirname(self.dst))
        with open(self.dst, "w") as f:
            f.write("mine")
        r = self.run_install("--bin", ok=False)
        self.assertEqual(r.returncode, 3)
        with open(self.dst) as f:
            self.assertEqual(f.read(), "mine")
        self.assertEqual(self.run_install("--bin", "--uninstall", ok=False).returncode, 3)
        self.assertTrue(os.path.isfile(self.dst))
        self.run_install("--bin", "--force")
        self.assertTrue(os.path.islink(self.dst))

    def test_old_checkout_link_is_replaced(self):
        os.makedirs(os.path.dirname(self.dst))
        os.symlink("/old/checkout/bin/visual-claude", self.dst)
        self.run_install("--bin")
        self.assertEqual(os.readlink(self.dst), os.path.join(self.repo, "bin", "visual-claude"))


class LostUpdate(Base):
    def test_concurrent_change_aborts_write(self):
        spec = importlib.util.spec_from_file_location("inst", self.install)
        inst = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(inst)
        p = self.path()
        self.write({"a": 1})
        cur, st = inst.load(p)
        self.write({"a": 2, "changed": "by someone else"})      # e.g. Claude Code's /permissions
        with self.assertRaises(inst.SettingsError):
            inst.write(p, inst.with_ours(cur), st)
        self.assertEqual(self.load(), {"a": 2, "changed": "by someone else"})
        self.assertEqual([f for f in os.listdir(os.path.dirname(p)) if ".tmp" in f], [])


class CentralLog(unittest.TestCase):
    def test_log_path_follows_log_py_not_cwd(self):
        with tempfile.TemporaryDirectory() as t:
            repo = os.path.join(t, "repo", "agentviz")
            os.makedirs(repo)
            shutil.copy(os.path.join(ROOT, "agentviz", "log.py"), repo)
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
