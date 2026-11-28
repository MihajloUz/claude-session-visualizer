#!/usr/bin/env python3
"""Install (or remove) the agentviz hooks for another project, or print them for your user settings.

  python3 agentviz/install.py --project ~/code/other-repo          # merge hooks into its .claude/settings.json
  python3 agentviz/install.py --project ~/code/other-repo --uninstall
  python3 agentviz/install.py --user                               # only PRINTS the block for ~/.claude/settings.json
  python3 agentviz/install.py --user --write                       # ...actually writes it
  python3 agentviz/install.py --user --uninstall [--write]

Every hook points at the absolute path of THIS checkout's log.py, so all sessions in all
installed folders log to one central agentviz/events.jsonl here.
Existing settings and other hooks are kept; the old file is backed up next to it first.
"""
import argparse
import copy
import json
import os
import shlex
import sys
import time

LOG_PY = os.path.join(os.path.dirname(os.path.abspath(__file__)), "log.py")
MARK = "agentviz/log.py"   # how we recognise our hooks (any checkout path)
TOOL_EVENTS = ["PreToolUse", "PostToolUse", "PostToolUseFailure"]
EVENTS = TOOL_EVENTS + ["SessionStart", "SessionEnd", "UserPromptSubmit", "Notification", "Stop",
                        "SubagentStop"]


class SettingsError(Exception):
    pass


def command():
    return "python3 -S %s 2>/dev/null || true" % shlex.quote(LOG_PY)


def our_group(event):
    g = {"hooks": [{"type": "command", "command": command(), "timeout": 5}]}
    if event in TOOL_EVENTS:
        g = {"matcher": "*", **g}
    return g


def is_ours(h):
    return isinstance(h, dict) and isinstance(h.get("command"), str) and MARK in h["command"]


def load(path):
    if not os.path.exists(path):
        return {}
    try:
        with open(path) as f:
            s = json.load(f)
    except ValueError as e:
        raise SettingsError("%s is not valid JSON (%s); not touching it" % (path, e))
    if not isinstance(s, dict):
        raise SettingsError("%s is not a JSON object; not touching it" % path)
    hooks = s.get("hooks", {})
    if not isinstance(hooks, dict):
        raise SettingsError('%s: "hooks" is not an object; not touching it' % path)
    for ev, groups in hooks.items():
        if not isinstance(groups, list) or not all(isinstance(g, dict) for g in groups):
            raise SettingsError('%s: "hooks.%s" is not a list of objects; not touching it' % (path, ev))
        for g in groups:
            if "hooks" in g and not isinstance(g["hooks"], list):
                raise SettingsError('%s: a "hooks.%s" group has non-list "hooks"' % (path, ev))
    return s


def strip(settings):
    """Copy of settings without our hooks. Only containers WE emptied are dropped."""
    s = copy.deepcopy(settings)
    hooks = s.get("hooks")
    if not hooks:
        return s
    for ev in list(hooks):
        groups = []
        for g in hooks[ev]:
            inner = g.get("hooks", [])
            kept = [h for h in inner if not is_ours(h)]
            if inner and not kept:
                continue                      # group held only our hooks
            if len(kept) != len(inner):
                g = dict(g, hooks=kept)
            groups.append(g)
        if hooks[ev] and not groups:
            del hooks[ev]
        else:
            hooks[ev] = groups
    if not hooks and "hooks" in settings and settings["hooks"]:
        del s["hooks"]
    return s


def with_ours(settings):
    s = strip(settings)
    hooks = s.setdefault("hooks", {})
    for ev in EVENTS:
        hooks.setdefault(ev, []).append(our_group(ev))
    return s


def backup_path(path):
    base = "%s.bak-%s" % (path, time.strftime("%Y%m%d-%H%M%S"))
    p, n = base, 1
    while os.path.exists(p):
        n += 1
        p = "%s-%d" % (base, n)
    return p


def write(path, settings):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    if os.path.exists(path):
        bak = backup_path(path)
        with open(path, "rb") as src, open(bak, "wb") as dst:
            dst.write(src.read())
        print("backed up %s -> %s" % (path, bak))
    tmp = "%s.tmp-%d" % (path, os.getpid())
    with open(tmp, "w") as f:
        json.dump(settings, f, indent=2)
        f.write("\n")
    os.replace(tmp, path)


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0],
                                 formatter_class=argparse.RawDescriptionHelpFormatter, epilog=__doc__)
    where = ap.add_mutually_exclusive_group(required=True)
    where.add_argument("--project", metavar="DIR", help="install into DIR/.claude/settings.json")
    where.add_argument("--user", action="store_true", help="~/.claude/settings.json (prints unless --write)")
    ap.add_argument("--uninstall", action="store_true", help="remove agentviz hooks instead")
    ap.add_argument("--write", action="store_true", help="with --user: really write the file")
    a = ap.parse_args(argv)

    if a.project:
        if not os.path.isdir(a.project):
            ap.error("no such directory: %s" % a.project)
        path = os.path.join(os.path.abspath(a.project), ".claude", "settings.json")
        do_write = True
    else:
        path = os.path.join(os.path.expanduser("~"), ".claude", "settings.json")
        do_write = a.write

    try:
        cur = load(path)
    except SettingsError as e:
        print("error: %s" % e, file=sys.stderr)
        return 2

    new = strip(cur) if a.uninstall else with_ours(cur)
    if new == cur:
        print("nothing to remove from %s" % path if a.uninstall
              else "agentviz hooks already installed in %s" % path)
        return 0

    if not do_write:
        if a.uninstall:
            print("Would remove the agentviz hooks from %s." % path)
        else:
            print("Add this to %s (merged with what's there):\n" % path)
            print(json.dumps({"hooks": {ev: [our_group(ev)] for ev in EVENTS}}, indent=2))
            print("\nEvery Claude Code session on this machine would then log to %s."
                  % os.path.join(os.path.dirname(LOG_PY), "events.jsonl"))
        print("\nNothing written. Re-run with --write to apply (the old file is backed up first).")
        return 0

    write(path, new)
    print("%s agentviz hooks %s %s" % ("removed" if a.uninstall else "installed",
                                       "from" if a.uninstall else "in", path))
    if not a.uninstall:
        print("Running sessions there may need /hooks approval or a restart.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
