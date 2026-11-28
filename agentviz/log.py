#!/usr/bin/env -S python3 -S
"""Claude Code hook -> one JSON line in events.jsonl (spec v2, docs/design.md).

Run as `python3 -S agentviz/log.py`. Reads the hook payload on stdin.
Never raises, prints nothing, always exits 0. Never logs contents, prompts,
Bash arguments, URL paths/queries, or env.
"""
import json
import os
import re
import sys
import time

MAX_TARGET = 80
MAX_LINE = 1024
EVENTS = {"SessionStart", "SessionEnd", "UserPromptSubmit", "PreToolUse", "PostToolUse",
          "PostToolUseFailure", "Notification", "Stop", "SubagentStop"}
TOOL_EVENTS = {"PreToolUse", "PostToolUse", "PostToolUseFailure"}
KIND = {"Read": "read", "Grep": "read", "Glob": "read",
        "Edit": "edit", "Write": "edit", "NotebookEdit": "edit", "MultiEdit": "edit",
        "Bash": "bash", "BashOutput": "bash", "WebFetch": "web", "WebSearch": "web",
        "Agent": "agent", "Task": "agent", "SendMessage": "chat"}
ROLE_WORD = r"[a-z][a-z0-9-]{1,20}"
ROLE_RE = re.compile(r"\s*echo\s+agentviz-role=(" + ROLE_WORD + r")\s*")
ARGV0 = re.compile(r"[A-Za-z0-9._+-]{1,32}")
SUBNAME = re.compile(r"[a-z][a-z0-9._-]{0,24}")
PUNCT = ";&|()<>\n"
# Things that look like pasted credentials rather than command names.
TOKENISH = re.compile(r"^(sk-|ghp_|gho_|ghs_|ghu_|github_pat_|glpat-|xox[a-z]-|AKIA)"
                      r"|[A-Za-z0-9]{16,}")
ASSIGN = re.compile(r"[A-Za-z_][A-Za-z0-9_]*=")
# Subcommands are shown only from these fixed sets (allowlist; anything else -> argv0 alone).
_NPM = {"run", "install", "i", "test", "ci", "exec", "add", "build", "start"}
SUBCMD = {
    "git": {"status", "diff", "log", "add", "commit", "push", "pull", "fetch", "checkout", "switch",
            "branch", "merge", "rebase", "stash", "show", "reset", "restore", "clone", "init", "tag",
            "remote"},
    "npm": _NPM, "pnpm": _NPM, "yarn": _NPM,
    "cargo": {"build", "run", "test", "check", "clippy", "fmt"},
    "pip": {"install", "uninstall", "list", "show", "freeze"},
    "docker": {"run", "build", "ps", "exec", "compose", "logs", "pull", "push", "images", "stop", "rm"},
}
SUBCMD["pip3"] = SUBCMD["pip"]
# Flags that consume the next token, so it isn't mistaken for the subcommand.
FLAG_ARG = {"git": {"-C", "-c"}, "docker": {"-H", "--host", "--context", "-c", "--config"}}
SCRIPT_EXT = (".py", ".js", ".mjs", ".ts")
INTERP = {"python", "python3", "node"}
CD = {"cd", "pushd", "popd"}
# The only cd prefix we look past: raw text `cd X && rest` / `cd X; rest`, X plain (no quotes,
# escapes, $, backticks, redirections or separators). Anything else with a leading cd logs "cd".
CD_PREFIX = re.compile(r"\s*cd\s+[^\s<>|&;$`'\"\\#]+\s*(?:&&|;)\s*(.*)\Z", re.S)
# Wrappers that are skipped to find the real command, with their flags that take an argument.
WRAPPERS = {"sudo": {"-u", "-g", "-p", "-C", "-D", "-h", "-U", "-r", "-t"},
            "env": {"-u", "-C", "-S", "--unset", "--chdir", "--split-string"},
            "nice": {"-n", "--adjustment"},
            "timeout": {"-s", "-k", "--signal", "--kill-after"},
            "stdbuf": {"-i", "-o", "-e", "--input", "--output", "--error"},
            "nohup": set(), "time": set(), "exec": set(), "command": set()}


def here(*p):
    return os.path.join(os.path.dirname(os.path.abspath(__file__)), *p)


def log_path():
    return os.environ.get("AGENTVIZ_LOG") or here("events.jsonl")


def roles_dir():
    return os.path.join(os.path.dirname(os.path.abspath(log_path())), "roles")


def sanitize(sid):
    return re.sub(r"[^A-Za-z0-9_-]", "", sid)[:128]


def clip(s):
    s = " ".join(s.split())
    return s[:MAX_TARGET] if s else None


# ---------- Bash: argv[0] (+ subcommand) only ----------
def strip_prefix(toks):
    """Drop VAR=val assignments and wrappers like sudo/env with their flags."""
    i = 0
    while i < len(toks):
        t = toks[i]
        if ASSIGN.match(t):
            i += 1
        elif t in WRAPPERS:
            w = t
            i += 1
            while i < len(toks) and (toks[i].startswith("-") or ASSIGN.match(toks[i])):
                i += 2 if toks[i] in WRAPPERS[w] else 1
            if w == "timeout" and i < len(toks):
                i += 1  # the duration
        else:
            break
    return toks[i:]


def base(t):
    return t.rstrip("/").rsplit("/", 1)[-1]


def ok_argv0(t):
    return bool(ARGV0.fullmatch(t)) and not t.startswith("-") and not t.isdigit() \
        and not TOKENISH.search(t)


def bash_target(cmd):
    """argv[0] basename (+ subcommand for a few tools). Fails closed: anything odd -> "bash"."""
    for _ in range(4):
        m = CD_PREFIX.match(cmd)
        if not m:
            break
        cmd = m.group(1)
    try:
        import shlex
        # backslash-newline is a line continuation: bash removes it entirely
        lx = shlex.shlex(cmd.replace("\\\n", ""), posix=True, punctuation_chars=PUNCT)
        lx.whitespace = " \t\r"     # newline is a separator, not whitespace
        lx.whitespace_split = True
        lx.commenters = ""          # bash only treats # as a comment at word start
        allt = list(lx)             # parse ALL of it: a bad quote anywhere -> "bash"
    except Exception:
        return "bash"
    segs, cur, skip = [], [], False
    for t in allt:
        punct = bool(t) and all(c in PUNCT for c in t)
        if skip:
            skip = False            # the redirection's target (a file, or the fd after >&)
        elif punct and ("<" in t or ">" in t):
            skip = True             # a redirection, not a segment break
        elif punct:
            segs.append(cur)
            cur = []
        else:
            cur.append(t)
    segs.append(cur)
    toks = strip_prefix(segs[0])
    if not toks:
        return "bash"
    argv0 = base(toks[0])
    if argv0 in CD:
        return argv0                # any cd we didn't safely look past above
    if not ok_argv0(argv0):
        return "bash"
    sub = subcommand(argv0, toks[1:])
    return argv0 + " " + sub if sub else argv0


def subcommand(argv0, rest):
    if argv0 == "make":
        t = rest[0] if rest else ""
        return t if SUBNAME.fullmatch(t) else None
    if argv0 in INTERP:
        i = 0
        while i < len(rest):
            t = rest[i]
            if t == "-m":
                m = rest[i + 1] if i + 1 < len(rest) else ""
                return m if SUBNAME.fullmatch(m) else None
            if t.startswith("-"):
                if t in ("-c", "-e", "--eval", "-p"):
                    return None
                i += 1
                continue
            b = base(t)
            return b if b.endswith(SCRIPT_EXT) and SUBNAME.fullmatch(b) else None
        return None
    allowed = SUBCMD.get(argv0)
    if not allowed:
        return None
    i = 0
    while i < len(rest):
        t = rest[i]
        if t in FLAG_ARG.get(argv0, ()):
            i += 2
        elif t.startswith("-"):
            i += 1
        else:
            return t if t in allowed else None
    return None


# ---------- other targets ----------
def url_host(url):
    u = url.strip()
    if "://" in u:
        u = u.split("://", 1)[1]
    for sep in "/?#":
        u = u.split(sep, 1)[0]
    u = u.rsplit("@", 1)[-1]
    return u if re.fullmatch(r"[A-Za-z0-9.:\[\]-]{1,80}", u) else None


def rel(p, cwd):
    c = cwd.rstrip("/")
    if c and p.startswith(c + "/"):
        return p[len(c) + 1:]
    return p


def target_of(tool, inp, cwd):
    if not isinstance(inp, dict):
        return None
    g = lambda k: inp.get(k) if isinstance(inp.get(k), str) else None
    if tool in ("Read", "Edit", "Write", "MultiEdit"):
        v = g("file_path")
        return clip(rel(v, cwd)) if v else None
    if tool == "NotebookEdit":
        v = g("notebook_path") or g("file_path")
        return clip(rel(v, cwd)) if v else None
    if tool in ("Grep", "Glob"):
        v = g("pattern")
    elif tool == "Bash":
        v = g("command")
        v = bash_target(v) if v else None
    elif tool == "WebFetch":
        v = g("url")
        v = url_host(v) if v else None
    elif tool == "WebSearch":
        v = g("query")
    elif tool in ("Agent", "Task"):
        v = g("description")
    else:
        return None
    return clip(v) if v else None


# ---------- chat (SendMessage) ----------
SAY_WORD = re.compile(r"[A-Za-z][a-z]{0,15}[.,!?:]?")
NAME_RE = re.compile(r"[A-Za-z0-9._-]{1,64}")
SOCK_RE = re.compile(r".*/cc-socks/(\d{1,7})\.sock")
REF_SUFFIX = re.compile(r"\s*\[[0-9a-f]{1,16}\]\Z")


def chat_say(inp):
    """The summary through a word allowlist: every other word becomes an ellipsis. Body never read."""
    summ = inp.get("summary")
    if not isinstance(summ, str) or not summ.strip():
        return "\U0001f4ac"
    out = []
    for w in summ.split():
        w = w if SAY_WORD.fullmatch(w) else "\u2026"
        if not (w == "\u2026" and out and out[-1] == "\u2026"):
            out.append(w)
    say = " ".join(out)
    if len(say) > 60:
        say = say[:60].rsplit(" ", 1)[0] if " " in say[:60] else say[:60]
    return say


def chat_to(inp):
    to = inp.get("to")
    if not isinstance(to, str):
        return None
    m = SOCK_RE.fullmatch(to)
    if m:
        return m.group(1)
    to = REF_SUFFIX.sub("", to)          # "name [ref]" -> "name"
    return to if NAME_RE.fullmatch(to) else None


# ---------- which Claude Code process are we under ----------
def claude_pid():
    v = os.environ.get("CLAUDE_PID", "")
    if re.fullmatch(r"[1-9]\d{0,6}", v):
        return int(v)
    try:
        p, seen = os.getppid(), set()
        for _ in range(8):
            if p <= 1 or p in seen:
                return None
            seen.add(p)
            with open("/proc/%d/stat" % p, "rb") as f:
                st = f.read(1024).decode("ascii", "replace")
            r = st.rindex(")")
            if st[st.index("(") + 1:r] in ("claude", "node"):
                return p
            p = int(st[r + 2:].split()[1])
    except Exception:
        pass
    return None


def session_name(pid, session_id):
    """Only the `name` key of ~/.claude/sessions/<pid>.json, and only if that file is this session's
    (a dead session's file can survive pid reuse)."""
    try:
        with open(os.path.join(os.path.expanduser("~"), ".claude", "sessions", "%d.json" % pid), "rb") as f:
            d = json.loads(f.read(65536))
        if not isinstance(d, dict) or not session_id or d.get("sessionId") != session_id:
            return None
        n = d.get("name")
        return n if isinstance(n, str) and NAME_RE.fullmatch(n) else None
    except Exception:           # incl. RecursionError on deeply nested JSON
        return None


# ---------- roles ----------
def claim_role(sid, inp):
    cmd = inp.get("command") if isinstance(inp, dict) else None
    m = ROLE_RE.fullmatch(cmd) if isinstance(cmd, str) else None
    if not m or not sid:
        return None
    role = m.group(1)
    try:
        d = roles_dir()
        os.makedirs(d, mode=0o700, exist_ok=True)
        tmp = os.path.join(d, ".%s.%d.tmp" % (sid, os.getpid()))
        with open(tmp, "w") as f:
            f.write(role)
        os.replace(tmp, os.path.join(d, sid))
    except OSError:
        pass
    return role


def read_role(sid):
    if not sid:
        return None
    try:
        with open(os.path.join(roles_dir(), sid), "rb") as f:
            r = f.read(64).decode("ascii").strip()
        return r if re.fullmatch(ROLE_WORD, r) else None
    except (OSError, ValueError):
        return None


# ---------- main ----------
def build(d):
    event = d.get("hook_event_name")
    if event not in EVENTS:
        return None
    raw_sid = d.get("session_id")
    raw_sid = raw_sid if isinstance(raw_sid, str) else (str(raw_sid) if raw_sid is not None else "")
    sid = sanitize(raw_sid)
    cwd = d.get("cwd") if isinstance(d.get("cwd"), str) else ""
    t = time.time()
    line = {"ts": time.strftime("%Y-%m-%dT%H:%M:%S", time.gmtime(t)) + ".%03dZ" % (int(t * 1000) % 1000),
            "session": raw_sid[:64] or "unknown", "event": event}
    role = None
    tool = d.get("tool_name")
    if event in TOOL_EVENTS and isinstance(tool, str) and tool:
        inp = d.get("tool_input")
        line["tool"] = KIND.get(tool, "other")
        line["tool_name"] = tool[:64]
        tg = target_of(tool, inp, cwd)
        if tg:
            line["target"] = tg
        if tool == "Bash":
            role = claim_role(sid, inp)
        if event == "PostToolUseFailure":
            line["ok"] = False
        if tool == "SendMessage" and event == "PreToolUse" and isinstance(inp, dict):
            line["say"] = chat_say(inp)
            to = chat_to(inp)
            if to:
                line["to"] = to
    if event == "Notification":
        nt = d.get("notification_type")
        if isinstance(nt, str) and re.fullmatch(r"[a-z_]{1,32}", nt):
            line["ntype"] = nt
    pid = claude_pid()
    if pid:
        line["pid"] = pid
        if event in ("SessionStart", "PreToolUse"):
            name = session_name(pid, raw_sid)
            if name:
                line["name"] = name
    role = role or read_role(sid)
    if role:
        line["role"] = role
    line["cwd"] = cwd[:300]
    return line


def encode(line):
    for drop in (None, "cwd", "target", "say"):
        if drop:
            line.pop(drop, None)
        data = (json.dumps(line, separators=(",", ":")) + "\n").encode()
        if len(data) <= MAX_LINE:
            return data
    return None


def main():
    try:
        d = json.loads(sys.stdin.buffer.read().decode("utf-8", "replace") or "null")
        if not isinstance(d, dict):
            return
        line = build(d)
        data = encode(line) if line else None
        if not data:
            return
        fd = os.open(log_path(), os.O_WRONLY | os.O_APPEND | os.O_CREAT, 0o600)
        try:
            os.write(fd, data)
        finally:
            os.close(fd)
    except BaseException:
        pass


if __name__ == "__main__":
    main()
    os._exit(0)
