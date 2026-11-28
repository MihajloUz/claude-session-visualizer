"""Tests for agentviz/log.py (spec v2). Run: python3 -m unittest discover -s tests"""
import json
import os
import statistics
import subprocess
import sys
import tempfile
import time
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
# Tests the live hook by default. While a change is being reviewed, run them against the
# candidate: AGENTVIZ_TEST_TARGET=agentviz/log_next.py python3 -m unittest tests.test_log
LOG_PY = os.path.join(ROOT, os.environ.get("AGENTVIZ_TEST_TARGET", "agentviz/log.py"))
CWD = "/home/mihas/claude-code-visualizer"


def target_has_chat():
    with open(LOG_PY) as f:
        return "def chat_say" in f.read()


def run_hook(stdin, log_path, **env_over):
    if isinstance(stdin, str):
        stdin = stdin.encode()
    env = dict(os.environ, AGENTVIZ_LOG=log_path)
    env.pop("CLAUDE_PID", None)
    for k, v in env_over.items():
        if v is None:
            env.pop(k, None)
        else:
            env[k] = v
    return subprocess.run([sys.executable, "-S", LOG_PY], input=stdin,
                          capture_output=True, env=env, timeout=10)


def hook(event, session="abc123", **extra):
    d = {"session_id": session, "hook_event_name": event, "cwd": CWD,
         "transcript_path": "/secret/transcript.jsonl", "permission_mode": "default"}
    d.update(extra)
    return json.dumps(d)


def pre(tool, session="abc123", **inp):
    return hook("PreToolUse", session=session, tool_name=tool, tool_input=inp)


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.log = os.path.join(self.tmp.name, "events.jsonl")

    def tearDown(self):
        self.tmp.cleanup()

    def run_ok(self, stdin, log=None, **env):
        r = run_hook(stdin, log or self.log, **env)
        self.assertEqual(r.returncode, 0)
        self.assertEqual(r.stdout, b"")
        self.assertEqual(r.stderr, b"")
        return r

    def lines(self):
        if not os.path.exists(self.log):
            return []
        with open(self.log, "rb") as f:
            return [json.loads(l) for l in f.read().splitlines()]

    def one(self, stdin, **env):
        self.reset()
        self.run_ok(stdin, **env)
        ls = self.lines()
        self.assertEqual(len(ls), 1)
        return ls[0]

    def reset(self):
        if os.path.exists(self.log):
            os.remove(self.log)

    def target(self, stdin):
        return self.one(stdin).get("target")


class Events(Base):
    def assertBase(self, l, event):
        self.assertEqual(l["session"], "abc123")
        self.assertEqual(l["event"], event)
        self.assertEqual(l["cwd"], CWD)
        self.assertRegex(l["ts"], r"^\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d\.\d{3}Z$")
        self.assertNotIn("transcript", json.dumps(l))

    def test_simple_events(self):
        for ev in ("SessionStart", "SessionEnd", "Stop", "SubagentStop", "Notification"):
            with self.subTest(ev=ev):
                l = self.one(hook(ev, message="SECRET note", source="startup"))
                self.assertBase(l, ev)
                self.assertNotIn("tool", l)
                self.assertNotIn("SECRET", json.dumps(l))

    def test_notification_type(self):
        for nt in ("permission_prompt", "idle_prompt", "elicitation_dialog", "auth_success"):
            with self.subTest(nt=nt):
                l = self.one(hook("Notification", notification_type=nt, message="SECRET"))
                self.assertEqual(l["ntype"], nt)
                self.assertNotIn("SECRET", json.dumps(l))
        for bad in ("SECRET value", "x" * 40, 5, None):
            with self.subTest(bad=bad):
                self.assertNotIn("ntype", self.one(hook("Notification", notification_type=bad)))
        self.assertNotIn("ntype", self.one(hook("Stop", notification_type="idle_prompt")))

    def test_user_prompt_not_logged(self):
        l = self.one(hook("UserPromptSubmit", prompt="my password is hunter2"))
        self.assertBase(l, "UserPromptSubmit")
        self.assertNotIn("hunter2", json.dumps(l))

    def test_pre_and_post(self):
        for ev in ("PreToolUse", "PostToolUse"):
            with self.subTest(ev=ev):
                l = self.one(hook(ev, tool_name="Edit",
                                  tool_input={"file_path": CWD + "/web/app.js",
                                              "old_string": "SECRET_OLD", "new_string": "SECRET_NEW"},
                                  tool_response={"filePath": "x", "content": "SECRET"}))
                self.assertBase(l, ev)
                self.assertEqual((l["tool"], l["tool_name"], l["target"]), ("edit", "Edit", "web/app.js"))
                self.assertNotIn("ok", l)
                self.assertNotIn("SECRET", json.dumps(l))

    def test_post_tool_use_failure(self):
        l = self.one(hook("PostToolUseFailure", tool_name="Bash",
                          tool_input={"command": "false"}, error="SECRET boom"))
        self.assertBase(l, "PostToolUseFailure")
        self.assertIs(l["ok"], False)
        self.assertEqual(l["target"], "false")
        self.assertNotIn("SECRET", json.dumps(l))

    def test_unknown_event_dropped(self):
        self.run_ok(hook("SomethingNew"))
        self.assertEqual(self.lines(), [])

    def test_appends(self):
        self.run_ok(hook("SessionStart"))
        self.run_ok(hook("Stop"))
        self.assertEqual([l["event"] for l in self.lines()], ["SessionStart", "Stop"])

    def test_line_capped_1kb(self):
        self.run_ok(hook("Stop", session="s" * 5000).replace(CWD, "/" + "d" * 5000))
        with open(self.log, "rb") as f:
            raw = f.read()
        self.assertLessEqual(len(raw), 1024)
        self.assertTrue(raw.endswith(b"\n"))
        json.loads(raw)


class ToolMapping(Base):
    def test_normalized_tool(self):
        cases = {"Read": "read", "Grep": "read", "Glob": "read", "Edit": "edit",
                 "Write": "edit", "NotebookEdit": "edit", "MultiEdit": "edit", "Bash": "bash",
                 "BashOutput": "bash", "WebFetch": "web", "WebSearch": "web", "Agent": "agent",
                 "Task": "agent", "TodoWrite": "other", "Skill": "other", "mcp__x__y": "other"}
        for name, kind in cases.items():
            with self.subTest(name=name):
                l = self.one(hook("PreToolUse", tool_name=name, tool_input={}))
                self.assertEqual((l["tool"], l["tool_name"]), (kind, name))

    def test_file_targets(self):
        self.assertEqual(self.target(pre("Read", file_path=CWD + "/a/b.py")), "a/b.py")
        self.assertEqual(self.target(pre("Read", file_path="/etc/hosts")), "/etc/hosts")
        self.assertEqual(self.target(pre("NotebookEdit", notebook_path=CWD + "/n.ipynb",
                                         new_source="SECRET")), "n.ipynb")
        self.assertEqual(self.target(pre("Write", file_path=CWD + "/x", content="SECRET")), "x")

    def test_rel_with_root_cwd(self):
        l = self.one(json.dumps({"session_id": "s", "hook_event_name": "PreToolUse", "cwd": "/",
                                 "tool_name": "Read", "tool_input": {"file_path": "/etc/hosts"}}))
        self.assertEqual(l["target"], "/etc/hosts")

    def test_grep_glob_pattern(self):
        self.assertEqual(self.target(pre("Grep", pattern="foo", path=CWD + "/web")), "foo")
        self.assertEqual(self.target(pre("Glob", pattern="**/*.py")), "**/*.py")

    def test_agent_web(self):
        self.assertEqual(self.target(pre("Agent", description="Find hooks", prompt="SECRET")),
                         "Find hooks")
        self.assertEqual(self.target(pre("Task", description="x" * 200)), "x" * 80)
        self.assertEqual(self.target(pre("WebSearch", query="sse python")), "sse python")

    def test_other_has_no_target(self):
        self.assertIsNone(self.target(pre("mcp__x__y", secret="SECRET")))
        self.assertIsNone(self.target(pre("TodoWrite", todos=[{"content": "SECRET"}])))


class WebFetchHost(Base):
    def test_host_only(self):
        cases = {"https://x.com/cb?token=SECRET": "x.com",
                 "https://user:SECRET@example.org:8443/p#SECRET": "example.org:8443",
                 "http://localhost:8765": "localhost:8765",
                 "example.com/SECRET": "example.com",
                 "https://h.io?SECRET=1": "h.io"}
        for url, want in cases.items():
            with self.subTest(url=url):
                t = self.target(pre("WebFetch", url=url, prompt="SECRET"))
                self.assertEqual(t, want)


class BashTarget(Base):
    def bt(self, cmd):
        return self.target(pre("Bash", command=cmd, description="SECRET"))

    def test_argv0_only(self):
        cases = {
            'curl -H "Authorization: Bearer sk-ant-SECRET123" https://api': "curl",
            "pytest -x tests/SECRET": "pytest",
            "/usr/bin/ls -la SECRET": "ls",
            "git commit -m 'SECRET message'": "git commit",
            "git -C repo status": "git status",
            "git -c http.extraHeader=SECRET push": "git push",
            "npm run build": "npm run",
            "python3 agentviz/server.py --port 1": "python3 server.py",
            "python3 -m pytest SECRET": "python3 pytest",
            "make": "make",
            "docker run --env TOKEN=SECRET img": "docker run",
            "FOO=SECRET BAR=x pytest": "pytest",
            "sudo -u root rm -rf SECRET": "rm",
            "env TOKEN=SECRET node app.js": "node app.js",
            "cd SECRETDIR && npm test": "npm test",
            "cat SECRET | grep x": "cat",
            "ls; rm SECRET": "ls",
            "echo SECRET\nrm x": "echo",
            "  ": "bash",
            "$(echo SECRET)": "bash",
            '"unterminated SECRET': "bash",
            # backslash escapes must not split a token (reviewer B1)
            "API_KEY=sk\\ SECRET123 curl x": "curl",
            'FOO="a\\" SECRET" pytest': "pytest",
            "echo a\\;SECRET": "echo",
            # escaped separators must not start a new segment (reviewer recheck)
            "FOO=a\\;SECRETPART curl x": "curl",
            "FOO=a\\&SECRETPART curl x": "curl",
            "FOO=a\\|SECRETPART curl x": "curl",
            "TOKEN='a;SECRET' curl": "curl",
            'TOKEN="a|SECRET" curl': "curl",
            "FOO=x \\\npytest -k SECRET": "pytest",
            "cd SECRETDIR; ls": "ls",
            "cd SECRETDIR": "cd",
            "cd SECRETDIR && cd x && make test": "make test",
            "cd SECRETDIR && ;": "bash",
            # reviewer fuzz: line continuation is removed, and a bad quote ANYWHERE fails closed
            "TOKEN=abc\\\ndef curl": "curl",
            'FOO=x curl "unterminated': "bash",
            "ls; echo 'SECRET": "bash",
            # redirections are not segment breaks; # only comments at word start (reviewer rerun)
            "cd x 2>/tmp/SECRETQ && ls": "cd",
            "cd /x > /dev/null 2>&1 && make test": "cd",
            # coordinator's dumb-and-safe cd rule: only plain `cd X && / ; rest` is looked past
            'cd "SECRET dir" && ls': "cd",
            "cd $SECRET && ls": "cd",
            "cd a\\ SECRET && ls": "cd",
            "cd `SECRET` && ls": "cd",
            "cd x | SECRET": "cd",
            "cd x || SECRET": "cd",
            "cd x\nls": "cd",
            "cd SECRET": "cd",
            "pushd SECRET && ls": "pushd",
            "  cd web/x-y.z  ;  npm test": "npm test",
            "python3 -m pytest 2>&1 | tail": "python3 pytest",
            "ls > SECRET.txt": "ls",
            "git status # note SECRET": "git status",
            "echo hi #'": "bash",
            "a#'SECRET": "bash",
            # wrapper flags that take an argument (reviewer S2)
            "nice -n 10 make build": "make build",
            "timeout -s KILL 5 pytest": "pytest",
            "timeout --signal=KILL 5 pytest": "pytest",
            "env -u SECRETVAR python3 x.py": "python3 x.py",
            "stdbuf -o L ls": "ls",
            "123 x": "bash",
            # pasted tokens run as commands (reviewer S3)
            "sk-ant-api03-SECRETVALUE --help": "bash",
            "ghp_SECRETabc123 x": "bash",
            "xoxb-SECRET": "bash",
            "a1b2c3d4e5f6a7b8c9d0e1f2SECRET": "bash",
            "git ghp_SECRETabc123": "git",
            "update-alternatives --list": "update-alternatives",
            # fail-closed shlex version (coordinator)
            "(cd SECRET; ls)": "bash",
            "ls>SECRET": "ls",
            "-u SECRET": "bash",
            "sudo -- rm SECRET": "rm",
            "FOO=1;curl SECRET": "bash",
            "git Commit": "git",
            "a" * 33: "bash",
            # subcommand allowlist (coordinator)
            "git --token abc123 push": "git",
            "git SECRETsub": "git",
            "npm SECRET": "npm",
            "npm i": "npm i",
            "cargo clippy --fix": "cargo clippy",
            "pip3 install SECRET": "pip3 install",
            "docker compose up": "docker compose",
            "make -j4 build": "make",
            "make test": "make test",
            "make SECRET_X": "make",
            "python3 SECRETscript": "python3",
            "python3 tools/Build.py": "python3",
            "node --inspect app.mjs": "node app.mjs",
            "node -e SECRET": "node",
            "python3 -c 'print(SECRET)'": "python3",
            "python3 -m http.server 8000": "python3 http.server",
        }
        for cmd, want in cases.items():
            with self.subTest(cmd=cmd):
                l = self.one(pre("Bash", command=cmd))
                self.assertEqual(l.get("target"), want)
                self.assertNotIn("SECRET", json.dumps(l))


    @unittest.skipUnless(target_has_chat(), "v3.4 fix (log_next.py)")
    def test_cd_hash_is_comment(self):
        # bash treats `#x && ...` as a comment, so the target is just "cd"
        self.assertEqual(self.bt("cd #x && SECRET"), "cd")

    def test_fuzz_never_leaks(self):
        # argv0 is logged by design (a command literally named SECRET... is shown);
        # the guarantee is that nothing AFTER argv0 ever carries the marker.
        import random
        rng = random.Random(1234)
        parts = ["SECRET", "FOO=", "\\", "'", '"', ";", "&", "|", "\n", " ", "$(", ")", "`",
                 "git", "sudo", "-u", "env", "=", "cd", "x", "\\\n", "python3", "-c", "#", "~/"]
        cmds = ["".join(rng.choice(parts) for _ in range(rng.randint(1, 12))) for _ in range(300)]
        script = ("import sys,json,importlib.util as u;s=u.spec_from_file_location('log',%r);"
                  "log=u.module_from_spec(s);s.loader.exec_module(log)\n" % LOG_PY) + \
            "for c in json.load(sys.stdin):\n t=log.bash_target(c)\n assert t and ' ' not in t.split(' ',1)[-1] and 'SECRET' not in t.split(' ',1)[1:2] and not (len(t.split(' '))>1 and 'SECRET' in t.split(' ')[1]), (c,t)\n"
        r = subprocess.run([sys.executable, "-S", "-c", script], input=json.dumps(cmds).encode(),
                           capture_output=True, timeout=30)
        self.assertEqual(r.returncode, 0, r.stderr.decode()[-500:])


class Roles(Base):
    def roles_dir(self):
        return os.path.join(self.tmp.name, "roles")

    def test_claim_and_stamp(self):
        self.run_ok(hook("SessionStart", session="s1"))
        self.run_ok(pre("Bash", session="s1", command="echo agentviz-role=coder"))
        self.run_ok(pre("Read", session="s1", file_path="x"))
        self.run_ok(hook("Stop", session="s2"))
        ls = self.lines()
        self.assertNotIn("role", ls[0])
        self.assertEqual(ls[1]["role"], "coder")
        self.assertEqual(ls[2]["role"], "coder")
        self.assertNotIn("role", ls[3])
        with open(os.path.join(self.roles_dir(), "s1")) as f:
            self.assertEqual(f.read().strip(), "coder")

    def test_last_claim_wins(self):
        self.run_ok(pre("Bash", command="echo agentviz-role=coder"))
        self.run_ok(pre("Bash", command="  echo   agentviz-role=joker  "))
        self.assertEqual(self.lines()[-1]["role"], "joker")

    def test_spoofs_rejected(self):
        for cmd in ("echo agentviz-role=Admin", "echo agentviz-role=x", "echo agentviz-role=-x",
                    "echo agentviz-role=" + "a" * 22, "echo agentviz-role=a_b", "echo agentviz-role=1abc",
                    "cat x | grep agentviz-role=coder", "grep -rn agentviz-role= docs/",
                    "echo agentviz-role=coder && rm x", "echo agentviz-role=coderX",
                    "printf agentviz-role=coder"):
            with self.subTest(cmd=cmd):
                l = self.one(pre("Bash", command=cmd))
                self.assertNotIn("role", l)
        self.assertFalse(os.path.exists(self.roles_dir()) and os.listdir(self.roles_dir()))

    def test_open_role_words(self):
        # v3: any [a-z][a-z0-9-]{1,20} word is stored; the frontend maps unknown ones to plain.
        for role in ("admin", "planner", "devops", "intern", "qa-2", "a" * 21):
            with self.subTest(role=role):
                self.run_ok(pre("Bash", command="echo agentviz-role=" + role))
                self.run_ok(hook("Stop"))
                self.assertEqual(self.lines()[-1]["role"], role)

    def test_claim_happens_on_pre_tool_use(self):
        # Documented v1 behavior: the claim is taken at PreToolUse, before the command is
        # approved or run, so a denied `echo agentviz-role=...` still claims the role.
        self.run_ok(pre("Bash", command="echo agentviz-role=reviewer"))
        self.run_ok(hook("Stop"))
        self.assertEqual(self.lines()[-1]["role"], "reviewer")

    def test_shebang_runs_with_S(self):
        with open(LOG_PY) as f:
            self.assertEqual(f.readline().strip(), "#!/usr/bin/env -S python3 -S")
        self.assertTrue(os.access(LOG_PY, os.X_OK))

    def test_claim_only_from_bash(self):
        self.assertNotIn("role", self.one(pre("Write", file_path="echo agentviz-role=coder")))

    def test_session_id_sanitized(self):
        self.run_ok(pre("Bash", session="../../evil", command="echo agentviz-role=coder"))
        self.assertEqual(os.listdir(self.roles_dir()), ["evil"])
        self.assertFalse(os.path.exists(os.path.join(self.tmp.name, "..", "evil")))

    def test_corrupt_role_file_ignored(self):
        os.makedirs(self.roles_dir())
        with open(os.path.join(self.roles_dir(), "abc123"), "wb") as f:
            f.write(b"\xffgarbage")
        self.assertNotIn("role", self.one(hook("Stop")))

    def test_parallel_claims_all_survive(self):
        roles = ["coder", "reviewer", "designer", "joker"]
        env = dict(os.environ, AGENTVIZ_LOG=self.log)
        procs = []
        for i in range(20):
            p = subprocess.Popen([sys.executable, "-S", LOG_PY], stdin=subprocess.PIPE,
                                 stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, env=env)
            procs.append((p, pre("Bash", session=f"s{i}",
                                 command=f"echo agentviz-role={roles[i % 4]}").encode()))
        for p, data in procs:
            p.communicate(data)
        for i in range(20):
            with open(os.path.join(self.roles_dir(), f"s{i}")) as f:
                self.assertEqual(f.read().strip(), roles[i % 4])
        self.assertEqual(len(self.lines()), 20)


def claude_ancestor():
    """What log.py's /proc walk should find from a child of this test process (or None)."""
    p = os.getpid()
    for _ in range(9):
        try:
            with open(f"/proc/{p}/stat") as f:
                st = f.read()
        except OSError:
            return None
        if st[st.index("(") + 1:st.rindex(")")] in ("claude", "node"):
            return p
        p = int(st[st.rindex(")") + 2:].split()[1])
        if p <= 1:
            return None
    return None


@unittest.skipUnless(target_has_chat(), "target has no v3.4 chat support yet (test log_next.py)")
class Chat(Base):
    def send(self, event="PreToolUse", **inp):
        return hook(event, tool_name="SendMessage", tool_input=inp)

    def test_tool_and_no_body(self):
        l = self.one(self.send(to="uds:/run/user/1000/cc-socks/3172807.sock",
                               summary="Review please", message="SECRET body sk-ant-xyz"))
        self.assertEqual((l["tool"], l["tool_name"]), ("chat", "SendMessage"))
        self.assertEqual(l["to"], "3172807")
        self.assertEqual(l["say"], "Review please")
        self.assertNotIn("target", l)
        self.assertNotIn("SECRET", json.dumps(l))

    def test_say_word_allowlist(self):
        cases = {"Ask reviewer to review log.py": "Ask reviewer to review …",
                 "Done! Ready, set: go?": "Done! Ready, set: go?",
                 "token sk-ant-SECRET123 here": "token … here",
                 "AKIASECRET ghp_SECRET": "…",
                 "Hello   WORLD": "Hello …",
                 "a" * 17: "…",
                 "Deploy prod at 5pm": "Deploy prod at …",
                 " ".join(["word"] * 30): ("word " * 12)[:60].rstrip()}
        for summ, want in cases.items():
            with self.subTest(summ=summ):
                l = self.one(self.send(to="x", summary=summ))
                self.assertEqual(l["say"], want)
                self.assertLessEqual(len(l["say"]), 60)

    def test_no_summary(self):
        for inp in ({"to": "x", "message": "SECRET"}, {"to": "x", "summary": ""},
                    {"to": "x", "summary": 5}):
            with self.subTest(inp=inp):
                l = self.one(self.send(**inp))
                self.assertEqual(l["say"], "💬")
                self.assertNotIn("SECRET", json.dumps(l))

    def test_to_forms(self):
        cases = {"uds:/run/user/1000/cc-socks/42.sock": "42",
                 "/run/user/1000/cc-socks/12345678.sock": None,     # > 7 digits
                 "claude-code-visualizer-5d": "claude-code-visualizer-5d",
                 "worker [3fa9c1]": "worker",
                 "main": "main",
                 "has space SECRET": None,
                 "x" * 65: None,
                 "../../SECRET/../x": None}
        for to, want in cases.items():
            with self.subTest(to=to):
                self.assertEqual(self.one(self.send(to=to, summary="hi")).get("to"), want)
        self.assertNotIn("to", self.one(self.send(summary="hi")))

    def test_pre_only(self):
        l = self.one(self.send("PostToolUse", to="main", summary="hi"))
        self.assertEqual(l["tool"], "chat")
        self.assertNotIn("say", l)
        self.assertNotIn("to", l)

    def test_pid_from_env(self):
        self.assertEqual(self.one(hook("Stop"), CLAUDE_PID="4242")["pid"], 4242)
        for bad in ("12345678", "abc", "-1", "0", ""):
            with self.subTest(bad=bad):
                self.assertEqual(self.one(hook("Stop"), CLAUDE_PID=bad).get("pid"),
                                 claude_ancestor())

    def test_pid_from_proc_walk(self):
        self.assertEqual(self.one(hook("Stop")).get("pid"), claude_ancestor())

    def write_session(self, home, pid, data):
        d = os.path.join(home, ".claude", "sessions")
        os.makedirs(d, exist_ok=True)
        with open(os.path.join(d, f"{pid}.json"), "w") as f:
            f.write(data if isinstance(data, str) else json.dumps(data))

    def test_name_from_sessions_file(self):
        home = os.path.join(self.tmp.name, "home")
        self.write_session(home, 4242, {"name": "proj-a2", "sessionId": "abc123",
                                        "messagingSocketPath": "/SECRET"})
        for ev in ("SessionStart", "PreToolUse"):
            with self.subTest(ev=ev):
                l = self.one(hook(ev, tool_name="Read", tool_input={}), CLAUDE_PID="4242", HOME=home)
                self.assertEqual(l["name"], "proj-a2")
                self.assertNotIn("SECRET", json.dumps(l))
        for ev in ("Stop", "PostToolUse", "UserPromptSubmit"):
            with self.subTest(ev=ev):
                l = self.one(hook(ev, tool_name="Read", tool_input={}), CLAUDE_PID="4242", HOME=home)
                self.assertNotIn("name", l)

    def test_bad_sessions_file(self):
        home = os.path.join(self.tmp.name, "home")
        ok = {"sessionId": "abc123"}
        for data in ("{not json", json.dumps({**ok, "name": "bad name SECRET"}), json.dumps(["x"]),
                     json.dumps({**ok, "name": 5}), json.dumps({**ok, "name": "x" * 65}),
                     json.dumps({"name": "stale-pid-reuse", "sessionId": "other-session"}),
                     json.dumps({"name": "no-session-id"}),
                     "[" * 30000 + "]" * 30000):  # deep nesting: RecursionError on older Pythons
            with self.subTest(data=data):
                self.write_session(home, 4242, data)
                l = self.one(hook("SessionStart"), CLAUDE_PID="4242", HOME=home)
                self.assertNotIn("name", l)
                self.assertEqual(l["pid"], 4242)
        l = self.one(hook("SessionStart"), CLAUDE_PID="999", HOME=home)  # no such file
        self.assertNotIn("name", l)


class Robustness(Base):
    def assertNothing(self, stdin, log=None):
        self.run_ok(stdin, log)
        self.assertEqual(self.lines(), [])

    def test_garbage_inputs(self):
        for s in ("", "{not json", "[1,2,3]", "null", '"str"', "\x00\x01"):
            with self.subTest(s=s):
                self.assertNothing(s)

    def test_weird_field_types(self):
        self.run_ok(json.dumps({"session_id": 5, "hook_event_name": "PreToolUse",
                                "tool_name": ["x"], "tool_input": "nope", "cwd": 7}))
        for l in self.lines():
            self.assertNotIn("tool", l)
            self.assertNotIn("target", l)

    def test_non_utf8_stdin(self):
        raw = hook("Stop").encode().replace(b"visualizer", b"visu\xffalizer")
        self.run_ok(raw)
        self.assertEqual(self.lines()[0]["event"], "Stop")

    def test_unwritable_log_path(self):
        self.run_ok(hook("Stop"), "/nonexistent-dir/sub/events.jsonl")
        self.run_ok(pre("Bash", command="echo agentviz-role=coder"),
                    "/nonexistent-dir/sub/events.jsonl")

    def test_log_path_is_directory(self):
        self.run_ok(hook("Stop"), self.tmp.name)

    def test_log_mode_0600(self):
        self.run_ok(hook("Stop"))
        self.assertEqual(os.stat(self.log).st_mode & 0o777, 0o600)

    def test_fast(self):
        data = hook("Stop").encode()
        times = []
        for _ in range(10):
            t = time.perf_counter()
            run_hook(data, self.log)
            times.append(time.perf_counter() - t)
        # min, not median: robust to other load on the machine, still catches a slow log.py
        self.assertLess(min(times), 0.1)


if __name__ == "__main__":
    unittest.main()
