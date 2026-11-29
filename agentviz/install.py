#!/usr/bin/env python3
"""Add (or remove) the agentviz hooks for a project folder, so its Claude Code sessions join the playfield.

  python3 agentviz/install.py --project                 # this folder: .claude/settings.local.json
  python3 agentviz/install.py --project ~/code/other    # another folder
  python3 agentviz/install.py --project DIR --shared    # .claude/settings.json instead (usually committed!)
  python3 agentviz/install.py --list                    # where are our hooks installed?
  python3 agentviz/install.py --project DIR --uninstall
  python3 agentviz/install.py --uninstall --all         # remove every install listed by --list
  python3 agentviz/install.py --user [--write]          # ~/.claude/settings.json: prints unless --write

Every hook points at the absolute path of THIS checkout's log.py, so all sessions log to one central
agentviz/events.jsonl here. Existing settings and other hooks are kept. The old file is backed up next
to it first, with the same permissions. Symlinked settings files are written through, not replaced.
"""
import argparse
import copy
import json
import os
import shlex
import stat
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(HERE)
LOG_PY = os.path.join(HERE, "log.py")
INSTALLS = os.path.join(HERE, "installs.json")      # tracked installs (git-ignored)
MARK = "agentviz/log.py"   # any hook whose command mentions this is ours (any checkout, any form)
TOOL_EVENTS = ["PreToolUse", "PostToolUse", "PostToolUseFailure"]
EVENTS = TOOL_EVENTS + ["SessionStart", "SessionEnd", "UserPromptSubmit", "Notification", "Stop",
                        "SubagentStop"]


class SettingsError(Exception):
    pass


# ---------------------------------------------------------------- hooks block
def command():
    return "python3 -S %s 2>/dev/null || true" % shlex.quote(LOG_PY)


def our_group(event):
    g = {"hooks": [{"type": "command", "command": command(), "timeout": 5}]}
    if event in TOOL_EVENTS:
        g = {"matcher": "*", **g}
    return g


def is_ours(h):
    return isinstance(h, dict) and isinstance(h.get("command"), str) and MARK in h["command"]


def has_ours(settings):
    return any(is_ours(h) for groups in settings.get("hooks", {}).values()
               for g in groups for h in g.get("hooks", []))


def strip(settings):
    """Copy of settings without our hooks. Only containers WE emptied are dropped.
    (Known edge: an event list that was already empty before install is dropped too.)"""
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
                continue
            if len(kept) != len(inner):
                g = dict(g, hooks=kept)
            groups.append(g)
        if hooks[ev] and not groups:
            del hooks[ev]
        else:
            hooks[ev] = groups
    if not hooks and settings.get("hooks"):
        del s["hooks"]
    return s


def with_ours(settings):
    s = strip(settings)
    hooks = s.setdefault("hooks", {})
    for ev in EVENTS:
        hooks.setdefault(ev, []).append(our_group(ev))
    return s


# ---------------------------------------------------------------- settings files
def resolve(path):
    """Write through symlinks (dotfile setups): operate on the real file."""
    return os.path.realpath(path)


def load(path):
    """-> (settings, stat or None). Validates the shape we touch; never guesses."""
    try:
        st = os.stat(path)
    except FileNotFoundError:
        return {}, None
    try:
        with open(path, encoding="utf-8") as f:
            s = json.load(f)
    except (ValueError, UnicodeDecodeError) as e:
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
    return s, st


def peek(path):
    """Settings at path, or {} if missing/unreadable (for duplicate checks only)."""
    try:
        return load(resolve(path))[0]
    except (SettingsError, OSError):
        return {}


def _create(path, data, mode, owner):
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, mode)
    try:
        os.fchmod(fd, mode)                   # exact mode, regardless of umask
        if owner:
            try:
                os.fchown(fd, *owner)
            except PermissionError:
                pass
        os.write(fd, data)
    finally:
        os.close(fd)


def write(path, settings, st_before, msgs=None):
    """Back up and atomically replace `path` (already resolved), keeping mode and owner.
    Aborts if the file changed since it was loaded (e.g. Claude Code wrote it meanwhile)."""
    d = os.path.dirname(path)
    os.makedirs(d, exist_ok=True)
    mode = stat.S_IMODE(st_before.st_mode) if st_before else 0o600
    owner = (st_before.st_uid, st_before.st_gid) if st_before else None
    if st_before:
        with open(path, "rb") as f:
            original = f.read()
        bak = "%s.bak-%s" % (path, time.strftime("%Y%m%d-%H%M%S"))
        n, p = 1, bak
        while os.path.exists(p):
            n += 1
            p = "%s-%d" % (bak, n)
        _create(p, original, mode, owner)
        if msgs is not None:
            msgs.append("backed up %s -> %s" % (path, p))
    tmp = os.path.join(d, ".%s.agentviz-%d.tmp" % (os.path.basename(path), os.getpid()))
    data = (json.dumps(settings, indent=2, ensure_ascii=False) + "\n").encode("utf-8")
    _create(tmp, data, mode, owner)
    try:
        try:
            now = os.stat(path)
        except FileNotFoundError:
            now = None
        before = (st_before.st_mtime_ns, st_before.st_size) if st_before else None
        if ((now.st_mtime_ns, now.st_size) if now else None) != before:
            raise SettingsError("%s changed while we were editing it; nothing written, try again" % path)
        os.replace(tmp, path)
    except BaseException:
        if os.path.exists(tmp):
            os.unlink(tmp)
        raise


# ---------------------------------------------------------------- install registry
def installs():
    try:
        with open(INSTALLS, encoding="utf-8") as f:
            d = json.load(f)
        return d if isinstance(d, dict) else {}
    except (OSError, ValueError):
        return {}


def save_installs(d):
    tmp = INSTALLS + ".tmp-%d" % os.getpid()
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(d, f, indent=2, sort_keys=True)
        f.write("\n")
    os.replace(tmp, INSTALLS)


def track(path, label, installed):
    d = installs()
    if installed:
        d[path] = {"where": label, "since": time.strftime("%Y-%m-%d %H:%M")}
    else:
        d.pop(path, None)
    save_installs(d)


# ---------------------------------------------------------------- duplicates
def user_settings():
    return os.path.join(os.path.expanduser("~"), ".claude", "settings.json")


def project_files(d):
    return [os.path.join(d, ".claude", n) for n in ("settings.json", "settings.local.json")]


def conflicts(target, is_user):
    """Other settings files whose agentviz hooks would make sessions log every event twice."""
    if is_user:
        cands = project_files(REPO) + list(installs())
    else:
        cands = [user_settings()] + project_files(os.path.dirname(os.path.dirname(target)))
    seen, out = {resolve(target)}, []
    for c in cands:
        r = resolve(c)
        if r not in seen and has_ours(peek(r)):
            seen.add(r)
            out.append(c)
    return out


# ---------------------------------------------------------------- actions
def apply(path, label, uninstall, do_write, force, is_user):
    """Install or remove our hooks in one settings file. Never prints: returns (rc, messages).
    rc 0 = ok, 3 = refused (duplicate hooks elsewhere). Raises SettingsError/OSError on bad files."""
    msgs = []
    shown = path
    path = resolve(path)
    if path != shown:
        msgs.append("%s is a symlink; editing its target %s" % (shown, path))
    cur, st = load(path)
    new = strip(cur) if uninstall else with_ours(cur)
    if new == cur:
        msgs.append("nothing to remove from %s" % path if uninstall
                    else "agentviz hooks already installed in %s" % path)
        track(path, label, not uninstall)    # keep the registry honest either way
        return 0, msgs
    if not uninstall and not force:
        dup = conflicts(path, is_user)
        if dup:
            msgs.append("error: agentviz hooks are already in:\n  " + "\n  ".join(dup) +
                        "\nSessions would log every event twice. Remove those first, e.g.\n"
                        "  python3 agentviz/install.py --project <dir> --uninstall\n"
                        "or pass --force to install anyway.")
            return 3, msgs
    if not do_write:
        if uninstall:
            msgs.append("Would remove the agentviz hooks from %s." % path)
        else:
            msgs.append("Add this to %s (merged with what's there):\n" % path)
            msgs.append(json.dumps({"hooks": {ev: [our_group(ev)] for ev in EVENTS}}, indent=2))
        msgs.append("\nNothing written. Re-run with --write to apply (the old file is backed up first).")
        return 0, msgs
    write(path, new, st, msgs)
    track(path, label, not uninstall)
    msgs.append("%s agentviz hooks %s %s" % ("removed" if uninstall else "installed",
                                             "from" if uninstall else "in", path))
    if not uninstall:
        msgs.append("Sessions already running there may need /hooks approval or a restart.")
    return 0, msgs


def _emit(result):
    """CLI only: print an (rc, messages) result."""
    rc, msgs = result
    for m in msgs:
        print(m, file=sys.stderr if rc else sys.stdout)
    return rc


def cmd_list():
    d = installs()
    # This checkout's own hooks are set up by hand (not via install.py), so they aren't in the registry.
    own = [p for p in map(resolve, project_files(REPO)) if p not in d and has_ours(peek(p))]
    if not d and not own:
        print("no installs found")
        return 0
    for p in own:
        print("%-16s  %s   (this checkout, set up by hand)" % ("-", p))
    for path, info in sorted(d.items()):
        live = has_ours(peek(path))
        print("%-16s  %s%s" % (info.get("since", "?"), path, "" if live else "   (hooks no longer there)"))
    return 0


# ---------------------------------------------------------------- visual-claude launcher
BIN_SRC = os.path.join(REPO, "bin", "visual-claude")


def bin_target():
    return os.path.join(os.path.expanduser("~"), ".local", "bin", "visual-claude")


def _is_our_link(p):
    """A symlink pointing at some checkout's bin/visual-claude (ours or an older path)."""
    if not os.path.islink(p):
        return False
    t = os.readlink(p)
    return t.replace("\\", "/").endswith("/bin/visual-claude")


def bin_link(uninstall=False, force=False):
    """Create/remove ~/.local/bin/visual-claude -> this checkout's bin/visual-claude. Returns (rc, messages).
    Touches nothing else: no PATH edits, no rc files."""
    dst = bin_target()
    if uninstall:
        if _is_our_link(dst):
            os.unlink(dst)
            return 0, ["removed %s" % dst]
        if os.path.lexists(dst):
            return 3, ["%s is not our symlink; left it alone" % dst]
        return 0, ["nothing to remove at %s" % dst]
    if os.path.lexists(dst) and not _is_our_link(dst) and not force:
        return 3, ["%s already exists and is not our symlink; not replacing it (use --force)" % dst]
    if _is_our_link(dst) and os.path.realpath(dst) == os.path.realpath(BIN_SRC):
        msgs = ["visual-claude already linked: %s -> %s" % (dst, BIN_SRC)]
    else:
        d = os.path.dirname(dst)
        os.makedirs(d, mode=0o755, exist_ok=True)
        tmp = os.path.join(d, ".visual-claude.tmp-%d" % os.getpid())
        if os.path.lexists(tmp):
            os.unlink(tmp)
        os.symlink(BIN_SRC, tmp)
        os.replace(tmp, dst)
        msgs = ["linked %s -> %s" % (dst, BIN_SRC)]
    path_dirs = [os.path.realpath(p) for p in os.environ.get("PATH", "").split(os.pathsep) if p]
    if os.path.realpath(os.path.dirname(dst)) not in path_dirs:
        msgs.append("note: %s is not on your PATH; add it in your shell config to run `visual-claude`"
                    % os.path.dirname(dst))
    return 0, msgs


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0],
                                 formatter_class=argparse.RawDescriptionHelpFormatter, epilog=__doc__)
    where = ap.add_mutually_exclusive_group()
    where.add_argument("--project", metavar="DIR", nargs="?", const=".",
                       help="install for a project folder (default: the current directory)")
    where.add_argument("--user", action="store_true", help="~/.claude/settings.json (prints unless --write)")
    where.add_argument("--list", action="store_true", help="show where agentviz hooks are installed")
    where.add_argument("--all", action="store_true", help="with --uninstall: every recorded install")
    where.add_argument("--bin", action="store_true", help="link ~/.local/bin/visual-claude to this checkout")
    ap.add_argument("--shared", action="store_true",
                    help="with --project: use .claude/settings.json (committed) instead of settings.local.json")
    ap.add_argument("--uninstall", action="store_true", help="remove agentviz hooks instead")
    ap.add_argument("--write", action="store_true", help="with --user: really write the file")
    ap.add_argument("--force", action="store_true", help="install even if hooks exist elsewhere (double logging)")
    a = ap.parse_args(argv)

    try:
        if a.list:
            return cmd_list()
        if a.bin:
            rc, msgs = bin_link(a.uninstall, a.force)
            for m in msgs:
                print(m, file=sys.stderr if rc else sys.stdout)
            return rc
        if a.all:
            if not a.uninstall:
                ap.error("--all only works with --uninstall")
            todo = sorted(installs().items())
            if not todo:
                print("no recorded installs")
            rc = 0
            for path, info in todo:     # one bad entry must not stop the others
                try:
                    rc = max(rc, _emit(apply(path, info.get("where", path), True, True, a.force, False)))
                except (SettingsError, OSError) as e:
                    print("error: %s: %s" % (path, e), file=sys.stderr)
                    rc = max(rc, 2)
            return rc
        if a.project is not None:
            d = os.path.abspath(a.project)
            if not os.path.isdir(d):
                ap.error("no such directory: %s" % a.project)
            name = "settings.json" if a.shared else "settings.local.json"
            return _emit(apply(os.path.join(d, ".claude", name), d, a.uninstall, True, a.force, False))
        if a.user:
            return _emit(apply(user_settings(), "user", a.uninstall, a.write, a.force, True))
        ap.error("one of --project [DIR], --list, --uninstall --all, --user is required")
    except (SettingsError, OSError) as e:      # e.g. unwritable folder: a message, not a traceback
        print("error: %s" % e, file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
