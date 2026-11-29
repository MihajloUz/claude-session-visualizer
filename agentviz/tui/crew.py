"""`visual-claude crew [DIR] --roles coder,reviewer`: a herdr tab with the crab TUI plus one Claude per role.

Safety (spec v1.2.1 + v1.3): herdr is only ever called with argv lists. The one shell-interpreted string
(`herdr pane run`) is built with shlex.join. Each agent's intro prompt is a single argv item built only
from the validated role word and a sanitized folder basename. No permission-bypass flags, ever.
Targets are herdr ids read from each creation response, never computed indices.
"""
import argparse
import json
import os
import re
import shlex
import subprocess
import sys

ROLE_RE = re.compile(r"[a-z][a-z0-9-]{1,20}")
NAME_RE = re.compile(r"[a-z][a-z0-9_-]{0,31}")
REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
BIN = os.path.join(REPO, "bin", "visual-claude")
MAX_ROLES = 8


class CrewError(Exception):
    pass


def herdr(args, timeout=2.0):
    try:
        r = subprocess.run(["herdr", *args], capture_output=True, text=True, timeout=timeout, stdin=subprocess.DEVNULL)
    except subprocess.TimeoutExpired:
        raise CrewError("herdr %s timed out" % args[0])
    except OSError as e:
        raise CrewError("could not run herdr: %s" % e.strerror)
    try:
        data = json.loads(r.stdout) if r.stdout.strip() else {}
    except ValueError:
        data = {}
    if r.returncode != 0:
        err = data.get("error") if isinstance(data, dict) else None
        raise CrewError("herdr %s failed: %s" % (" ".join(args[:2]), (err or {}).get("message") if isinstance(err, dict)
                                                  else (r.stderr.strip() or "error")))
    return data.get("result", {}) if isinstance(data, dict) else {}


def pane_id(res, *path):
    v = res
    for k in path:
        v = v.get(k) if isinstance(v, dict) else None
    if not (isinstance(v, str) and re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9:_-]{0,63}", v)):
        raise CrewError("unexpected herdr response (no %s)" % ".".join(path))
    return v


def safe_base(d):
    b = os.path.basename(d.rstrip("/")) or "folder"
    return re.sub(r"[^A-Za-z0-9._ -]", "_", b)[:40]


def intro(role, folder):
    return ("You are the %s on this team, working in %s. First run exactly this as its own Bash command: "
            "echo agentviz-role=%s  Then wait for instructions." % (role, safe_base(folder), role))


def roles_for(dir_, arg):
    if arg:
        roles = [r.strip() for r in arg.split(",") if r.strip()]
    else:
        try:
            with open(os.path.join(dir_, ".claude", "crew.json"), encoding="utf-8") as f:
                roles = json.load(f).get("roles") or []
        except (OSError, ValueError, AttributeError):
            roles = []
        roles = roles if isinstance(roles, list) and roles else ["coder", "reviewer"]
    bad = [r for r in roles if not (isinstance(r, str) and ROLE_RE.fullmatch(r))]
    if bad:
        raise CrewError("invalid role word(s): %s (use 2-21 chars of a-z, 0-9, -, starting with a letter)"
                        % ", ".join(repr(b) for b in bad))
    if len(roles) > MAX_ROLES:
        raise CrewError("at most %d roles" % MAX_ROLES)
    return roles


def ensure_hooks(dir_, ask=None):
    sys.path.insert(0, os.path.join(REPO, "agentviz"))
    import install
    files = install.project_files(dir_) + [install.user_settings()]
    if any(install.has_ours(install.peek(f)) for f in files):
        return True
    target = os.path.join(dir_, ".claude", "settings.local.json")
    try:
        yes = (ask or input)("Add Claw'd hooks to %s? y/N " % target).strip().lower() == "y"
    except EOFError:
        yes = False
    if not yes:
        print("ok, no hooks: the crabs in %s won't show up in the room." % dir_)
        return False
    rc, msgs = install.apply(target, dir_, False, True, False, False)    # never --force
    for m in msgs:
        print(m, file=sys.stderr if rc else sys.stdout)
    return rc == 0


def unique_name(role, taken):
    for i in range(1, 50):
        n = role if i == 1 else "%s-%d" % (role, i)
        n = n[:32]
        if NAME_RE.fullmatch(n) and n not in taken:
            taken.add(n)
            return n
    raise CrewError("no free agent name for %s" % role)


def live_names():
    try:
        res = herdr(["agent", "list"])
    except CrewError:
        return set()
    agents = res.get("agents", res) if isinstance(res, dict) else res
    return {a.get("name") for a in agents if isinstance(a, dict) and isinstance(a.get("name"), str)} \
        if isinstance(agents, list) else set()


def start_agent(pane, role, dir_, taken):
    name = unique_name(role, taken)
    herdr(["agent", "start", name, "--kind", "claude", "--pane", pane, "--timeout", "30000", "--", intro(role, dir_)],
          timeout=40.0)
    return name


def launch(dir_, roles, layout):
    tui_cmd = shlex.join([sys.executable, BIN, "--folder", dir_])
    taken = live_names()
    out = []
    label = "crabs " + safe_base(dir_)
    res = herdr(["tab", "create", "--cwd", dir_, "--label", label, "--focus"])
    root = pane_id(res, "root_pane", "pane_id")
    herdr(["pane", "run", root, tui_cmd])
    out.append(("crabs", root))
    if layout == "tabs":
        for role in roles:
            r = herdr(["tab", "create", "--cwd", dir_, "--label", role, "--no-focus"])
            p = pane_id(r, "root_pane", "pane_id")
            out.append((start_agent(p, role, dir_, taken), p))
        return out
    first_dir, then_dir = ("down", "right") if layout == "top" else ("right", "down")
    prev = None
    for i, role in enumerate(roles):
        if i == 0:
            r = herdr(["pane", "split", root, "--direction", first_dir, "--ratio", "0.4", "--cwd", dir_, "--no-focus"])
        else:
            r = herdr(["pane", "split", prev, "--direction", then_dir, "--cwd", dir_, "--no-focus"])
        p = pane_id(r, "pane", "pane_id")
        out.append((start_agent(p, role, dir_, taken), p))
        prev = p
    return out


def main(argv):
    ap = argparse.ArgumentParser(prog="visual-claude crew", description="Open a herdr tab with the crab room and one Claude per role.")
    ap.add_argument("dir", nargs="?", default=".")
    ap.add_argument("--roles", help="comma-separated, e.g. coder,reviewer,tester (default: .claude/crew.json or coder,reviewer)")
    ap.add_argument("--layout", choices=["top", "left", "tabs"])
    ap.add_argument("--save", action="store_true", help="remember --roles/--layout in DIR/.claude/crew.json")
    a = ap.parse_args(argv)
    try:
        d = os.path.realpath(os.path.expanduser(a.dir))
        if not os.path.isdir(d):
            raise CrewError("no such directory: %s" % a.dir)
        if "\\" in d or "\n" in d:      # shlex.join quoting is POSIX; fish treats \ inside '' differently
            raise CrewError("folder paths with a backslash or newline aren't supported for crew")
        if os.environ.get("HERDR_ENV") != "1":
            raise CrewError("crew needs herdr: run this from a herdr pane")
        roles = roles_for(d, a.roles)
        layout = a.layout
        if not layout:
            try:
                with open(os.path.join(d, ".claude", "crew.json"), encoding="utf-8") as f:
                    layout = json.load(f).get("layout")
            except (OSError, ValueError, AttributeError):
                layout = None
            layout = layout if layout in ("top", "left", "tabs") else "top"
        if a.save:
            os.makedirs(os.path.join(d, ".claude"), exist_ok=True)
            with open(os.path.join(d, ".claude", "crew.json"), "w", encoding="utf-8") as f:
                json.dump({"roles": roles, "layout": layout}, f, indent=2)
        ensure_hooks(d)
        panes = launch(d, roles, layout)
    except CrewError as e:
        print("visual-claude crew: %s" % e, file=sys.stderr)
        return 1
    for name, p in panes:
        print("%-12s %s" % (name, p))
    return 0
