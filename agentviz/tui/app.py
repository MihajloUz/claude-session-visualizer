"""visual-claude: Claw'd Studio in the terminal. Raw ANSI + termios + select; no curses.

The terminal is always restored: restore() is idempotent and runs from `finally`, atexit, and on
SIGTERM/SIGHUP (which just raise SystemExit). Ctrl-Z suspends by hand and redraws on resume.
"""
import argparse
import atexit
import codecs
import json
import locale
import os
import select
import signal
import sys
import termios
import time
import traceback
import tty

from . import herdr
from . import text as TX
from . import model as M
from . import view as V
from .art import Art, layout_for
from .tail import Tail

REPO = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
DEFAULT_LOG = os.path.join(REPO, "agentviz", "events.jsonl")
PAUSE_CAP = 10000
ENTER_SEQ = "\x1b[?1049h\x1b[?25l\x1b[?7l\x1b[2J"
LEAVE_SEQ = "\x1b[0m\x1b[?25h\x1b[?7h\x1b[?1049l"


# ------------------------------------------------------------------ terminal
class Terminal:
    def __init__(self, fd_in, fd_out):
        self.fd_in, self.fd_out = fd_in, fd_out
        self.saved = termios.tcgetattr(fd_in)
        self.active = False

    def write(self, s):
        data = s.encode("utf-8", "replace")
        while data:
            try:
                n = os.write(self.fd_out, data)
            except InterruptedError:
                continue
            except BlockingIOError:
                select.select([], [self.fd_out], [], 0.1)
                continue
            data = data[n:]

    def enter(self):
        tty.setraw(self.fd_in)              # ISIG off: Ctrl-C/Ctrl-Z arrive as bytes
        self.active = True
        self.write(ENTER_SEQ)

    def restore(self):
        if not self.active:
            return
        self.active = False
        try:
            termios.tcsetattr(self.fd_in, termios.TCSADRAIN, self.saved)
        except (OSError, termios.error):
            pass
        try:
            self.write(LEAVE_SEQ)
        except OSError:
            pass

    def size(self):
        try:
            c, r = os.get_terminal_size(self.fd_out)
        except OSError:
            return 0, 0
        return c, r


# ------------------------------------------------------------------ settings
def state_path():
    base = os.environ.get("XDG_CONFIG_HOME") or os.path.join(os.path.expanduser("~"), ".config")
    return os.path.join(base, "visual-claude", "state.json")


def load_state():
    try:
        with open(state_path(), encoding="utf-8") as f:
            d = json.load(f)
        return d if isinstance(d, dict) else {}
    except (OSError, ValueError):
        return {}


def save_state(d):
    p = state_path()
    try:
        os.makedirs(os.path.dirname(p), mode=0o700, exist_ok=True)
        tmp = p + ".tmp-%d" % os.getpid()
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(d, f)
        os.replace(tmp, p)
    except OSError:
        pass


def detect_theme(arg):
    if arg in ("dark", "light"):
        return arg
    bgv = os.environ.get("COLORFGBG", "").split(";")[-1]
    return "light" if bgv in ("7", "15") else "dark"


def detect_color():
    if os.environ.get("NO_COLOR"):
        return "none"
    return "truecolor" if os.environ.get("COLORTERM", "").lower() in ("truecolor", "24bit") else "256"


def utf8_ok():
    enc = getattr(sys.stdout, "encoding", None) or locale.getpreferredencoding(False) or ""
    try:
        return codecs.lookup(enc).name == "utf-8"
    except LookupError:
        return False


# ------------------------------------------------------------------ folders (watch-only picker)
def known_folders(model):
    """[(path, hooked)] from the install registry, this checkout, and cwds seen in the log."""
    out = {}
    try:
        sys.path.insert(0, os.path.join(REPO, "agentviz"))
        import install  # noqa: E402
        for settings_path, info in install.installs().items():
            where = info.get("where") if isinstance(info, dict) else None
            # the registry key is the RESOLVED settings file (maybe a symlink target); "where" is the folder
            folder = where if isinstance(where, str) and os.path.isabs(where) else os.path.dirname(os.path.dirname(settings_path))
            out[folder] = True
    except Exception:
        pass
    out.setdefault(REPO, True)
    for cwd in model.folders():
        out.setdefault(cwd, False)
    return out


def picker_entries(model):
    counts = model.folders()
    rows = [{"label": "All folders", "path": None, "crabs": sum(counts.values()), "hooked": False}]
    folders = known_folders(model)
    items = sorted(folders.items(), key=lambda kv: (-counts.get(kv[0], 0), os.path.basename(kv[0])))
    for path, hooked in items:
        rows.append({"label": os.path.basename(path.rstrip("/")) or path, "path": path,
                     "crabs": counts.get(path, 0), "hooked": hooked, "own": path == REPO})
    rows.append({"add": True, "label": "+ Add folder…", "path": None, "crabs": 0})
    return rows


def install_mod():
    p = os.path.join(REPO, "agentviz")
    if p not in sys.path:
        sys.path.insert(0, p)
    import install
    return install


COMPLETE_CAP = 200


def resolve_path(text, cwd):
    """(realpath, error). `~` only at the start; relative paths are relative to the launch cwd."""
    t = (text or "").strip()
    if not t:
        return None, "type a folder path"
    if "\x00" in t:
        return None, "invalid path"
    t = os.path.expanduser(t) if t.startswith("~") else t
    p = os.path.realpath(t if os.path.isabs(t) else os.path.join(cwd, t))
    if not os.path.isdir(p):
        return None, "not a directory: %s" % p
    return p, ""


def complete_path(text, cwd):
    """Tab completion of directory names: (new text, matches shown)."""
    t = text or ""
    exp = os.path.expanduser(t) if t.startswith("~") else t
    full = exp if os.path.isabs(exp) else os.path.join(cwd, exp)
    d, prefix = os.path.split(full)
    names = []
    try:
        with os.scandir(d or "/") as it:
            for e in it:
                if len(names) >= COMPLETE_CAP:
                    break
                try:
                    if e.name.startswith(prefix) and e.is_dir() and (prefix.startswith(".") or not e.name.startswith(".")):
                        names.append(e.name)
                except OSError:
                    continue
    except OSError:
        return t, []
    names.sort()
    if not names:
        return t, []
    common = os.path.commonprefix(names)
    head = t[:len(t) - len(prefix)] if prefix else t
    if len(names) == 1:
        return head + names[0] + "/", names
    return head + common, names


# ------------------------------------------------------------------ keys
KEYS = {"\x1b[D": "left", "\x1bOD": "left", "\x1b[C": "right", "\x1bOC": "right", "\x1b[A": "up", "\x1bOA": "up",
        "\x1b[B": "down", "\x1bOB": "down", "\x1b[Z": "backtab", "\t": "tab", "\r": "enter", "\n": "enter",
        "\x03": "quit", "\x1a": "suspend", "\x7f": "backspace", "\x08": "backspace", " ": "space"}


def parse_keys(data):
    """Split raw input into key names / characters. Unknown escape sequences are dropped."""
    out, i = [], 0
    while i < len(data):
        if data[i] == "\x1b":
            if i + 1 >= len(data):
                out.append("esc")
                i += 1
                continue
            for seq in sorted((k for k in KEYS if k.startswith("\x1b")), key=len, reverse=True):
                if data.startswith(seq, i):
                    out.append(KEYS[seq])
                    i += len(seq)
                    break
            else:
                j = i + 1
                if j < len(data) and data[j] in "[O":     # skip an unknown CSI/SS3 sequence
                    j += 1
                    while j < len(data) and not ("@" <= data[j] <= "~"):
                        j += 1
                    i = j + 1
                else:
                    out.append("esc")
                    i += 1
            continue
        ch = data[i]
        out.append(KEYS.get(ch, ch))
        i += 1
    return out


# ------------------------------------------------------------------ the app
class App:
    def __init__(self, args):
        self.args = args
        self.art = Art()
        self.ui = V.UI()
        self.ui.theme = detect_theme(args.theme)
        self.theme_arg = args.theme
        self.ui.motion = not args.no_motion
        self.ui.emoji_ok = True
        self.color = detect_color()
        self.ascii = not utf8_ok()
        self.layout = self.art.layout
        self.model = M.Model(home_of=lambda s: V.home_pct(self.layout, s))
        try:
            with open(os.path.join(REPO, "web", "quips.json"), encoding="utf-8") as f:
                self.model.quips = json.load(f)
        except (OSError, ValueError):
            pass
        st = load_state()
        folder = args.folder or st.get("folder")
        self.ui.folder = os.path.realpath(os.path.expanduser(folder)) if isinstance(folder, str) and folder else None
        self.tail = Tail(args.log)
        self.buffer = []
        self.prev = None
        self.dirty = True
        self.last_key = None
        self.running = True
        self.say_to = None
        self.pending = None
        self.launch_cwd = os.getcwd()

    # -------------------------------------------------------------- folder add / unhook (via install.py, no shell)
    def start_add(self):
        if self.ui.paused:
            self.toast("resume (Space) before changing hooks", False)
            return
        ui = self.ui
        ui.input_mode, ui.input, ui.input_title = "add", "", "Add folder"
        ui.input_note = "Path (~ ok; relative to %s)  Tab completes" % self.launch_cwd
        ui.message = ("", "ui_text")
        ui.modal = "input"

    def do_add(self, real):
        if self.ui.paused:
            self.toast("resume (Space) before changing hooks", False)
            return
        inst = install_mod()
        try:
            rc, msgs = inst.apply(os.path.join(real, ".claude", "settings.local.json"), real, False, True, False, False)
        except (inst.SettingsError, OSError) as e:
            rc, msgs = 2, ["error: %s" % e]
        if rc == 0:
            msgs.append("Sessions there show up once they (re)start, or after approving the hooks via /hooks.")
        self.ui.message = ("  ".join(m.replace("\n", " ") for m in msgs), "ui_ok" if rc == 0 else "ui_err")
        self.ui.modal = "message"

    def start_unhook(self, e):
        if e.get("add") or not e.get("path"):
            self.toast("pick a folder first", False)
            return
        if e.get("own"):
            self.toast("this checkout's hooks are set up by hand; not changed here", False)
            return
        if self.ui.paused:
            self.toast("resume (Space) before changing hooks", False)
            return
        inst = install_mod()
        mine = {os.path.realpath(f) for f in inst.project_files(e["path"])}     # also finds symlinked settings
        files = [p for p, info in inst.installs().items()
                 if p in mine or (isinstance(info, dict) and info.get("where") == e["path"])
                 or os.path.dirname(os.path.dirname(p)) == e["path"]]
        if not files:
            self.toast("no Claw'd hooks recorded for that folder", False)
            return
        self.ui.confirm = "Remove Claw'd hooks from %s ?" % ", ".join(files)
        self.pending = lambda: self.do_unhook(e["path"], files)
        self.ui.modal = "confirm"

    def do_unhook(self, path, files):
        inst = install_mod()
        out, worst = [], 0
        for f in files:
            try:
                rc, msgs = inst.apply(f, path, True, True, False, False)
            except (inst.SettingsError, OSError) as err:
                rc, msgs = 2, ["error: %s" % err]
            worst = max(worst, rc)
            out += msgs
        self.ui.message = ("  ".join(m.replace("\n", " ") for m in out), "ui_ok" if worst == 0 else "ui_err")
        self.ui.modal = "message"

    def toast(self, msg, ok):
        self.ui.toast = (msg, "ui_ok" if ok else "ui_err", M.now_ms() + 4000)
        self.dirty = True

    # -------------------------------------------------------------- events
    def load(self):
        self.model.begin_replay()
        for ev in self.tail.replay():
            self.model.handle(ev)
        self.model.ready()

    def pump(self):
        evs = self.tail.poll()
        if self.tail.reset:
            self.tail.reset = False
            self.load()
            return
        if not evs:
            return
        if self.ui.paused:
            room = PAUSE_CAP - len(self.buffer)
            self.buffer.extend(evs[:max(0, room)])
            self.ui.missed += max(0, len(evs) - max(0, room))
            self.dirty = True
            return
        for ev in evs:
            self.model.handle(ev)

    # -------------------------------------------------------------- keys
    def visible_ids(self):
        return [s.id for s in self.model.visible(self.ui.folder)]

    def move(self, step):
        ids = self.visible_ids()
        if not ids:
            return
        i = ids.index(self.ui.selected) if self.ui.selected in ids else -1
        self.ui.selected = ids[(i + step) % len(ids)]

    def key(self, k):
        ui = self.ui
        self.dirty = True
        if k == "quit":
            self.running = False
            return
        if ui.modal == "picker":
            if k in ("esc", "S", "s"):
                ui.modal = None
            elif k == "up":
                ui.picker_idx = max(0, ui.picker_idx - 1)
            elif k == "down":
                ui.picker_idx = min(len(ui.picker) - 1, ui.picker_idx + 1)
            elif k in ("a", "A") or (k == "enter" and ui.picker and ui.picker[ui.picker_idx].get("add")):
                self.start_add()
            elif k in ("d", "D") and ui.picker:
                self.start_unhook(ui.picker[ui.picker_idx])
            elif k == "enter" and ui.picker:
                e = ui.picker[ui.picker_idx]
                ui.folder = e["path"]
                save_state({"folder": ui.folder})
                ui.modal = None
            elif k in ("q", "Q"):
                self.running = False
            return
        if ui.modal == "input":
            if k == "esc":
                ui.modal = None
            elif k == "backspace":
                ui.input = ui.input[:-1]
            elif k == "tab" and ui.input_mode == "add":
                ui.input, names = complete_path(ui.input, self.launch_cwd)
                ui.message = (("%d matches: " % len(names) + "  ".join(names[:8])) if len(names) > 1
                              else "" if names else "no matching folders", "ui_dim")
            elif k == "enter" and ui.input_mode == "add":
                real, err = resolve_path(ui.input, self.launch_cwd)
                if err:
                    ui.message = (err, "ui_err")
                else:
                    target = os.path.join(real, ".claude", "settings.local.json")
                    hidden = " (the name has hidden characters!)" if TX.safe(target) != target else ""
                    ui.confirm = "Add Claw'd hooks to %s ?%s" % (target, hidden)
                    self.pending = lambda: self.do_add(real)
                    ui.modal = "confirm"
            elif k == "enter":
                if ui.input.strip():
                    s = self.model.sessions.get(self.say_to)
                    who = s.shown_label if s else "this crab"
                    ui.confirm = "Send to %s: \"%s\" ?" % (who, herdr.clean_prompt(ui.input).strip())
                    text = ui.input
                    self.pending = lambda: self.toast(*reversed(herdr.prompt(self.say_to, text)))
                    ui.modal = "confirm"
            elif k == "space":
                ui.input += " "
            elif len(k) == 1 and k.isprintable() and len(ui.input) < 2000:
                ui.input += k
            return
        if ui.modal == "confirm":
            ui.modal = None
            act, self.pending = self.pending, None
            if k in ("y", "Y") and act:
                act()
            else:
                self.toast("cancelled", True)
            return
        if ui.modal:
            if k in ("q", "Q") and ui.modal != "input":
                self.running = False
            elif k in ("esc", "enter", "?", " ", "space") or ui.modal == "message":
                ui.modal = None
            return
        if k in ("q", "Q"):
            self.running = False
        elif k in ("right", "l", "tab"):
            self.move(1)
        elif k in ("left", "h", "backtab"):
            self.move(-1)
        elif k == "enter":
            ui.modal = "details"
        elif k in ("n", "N"):
            need = [s.id for s in self.model.needs_you(ui.folder)]
            if need:
                i = need.index(ui.selected) if ui.selected in need else -1
                ui.selected = need[(i + 1) % len(need)]
        elif k in ("s", "S"):
            ui.picker = picker_entries(self.model)
            paths = [e["path"] for e in ui.picker]
            ui.picker_idx = paths.index(ui.folder) if ui.folder in paths else 0
            ui.modal = "picker"
        elif k == "?":
            ui.modal = "help"
        elif k in ("t", "T"):
            order = ["auto", "dark", "light"]
            self.theme_arg = order[(order.index(self.theme_arg) + 1) % 3] if self.theme_arg in order else "dark"
            ui.theme = detect_theme(self.theme_arg)
        elif k in ("m", "M"):
            ui.motion = not ui.motion
        elif k in ("f", "F"):
            ui.panel = None if ui.panel == "feed" else "feed"
        elif k in ("c", "C"):
            ui.panel = None if ui.panel == "chats" else "chats"
        elif k == "space":
            ui.paused = not ui.paused
            if not ui.paused:
                for ev in self.buffer:
                    self.model.handle(ev)
                self.buffer, ui.missed = [], 0
        elif k in ("j", "J"):
            if not ui.selected:
                self.toast("no crab selected", False)
            else:
                ok, msg = herdr.focus(ui.selected)
                self.toast(msg, ok)
        elif k in ("p", "P"):
            s = self.model.sessions.get(ui.selected) if ui.selected else None
            if ui.paused:
                self.toast("resume (Space) before prompting a crab", False)
            elif not s:
                self.toast("no crab selected", False)
            else:
                pane, why = herdr.pane_for(s.id)
                if not pane:
                    self.toast(why, False)
                else:
                    self.say_to = s.id
                    ui.input_mode, ui.message = "say", ("", "ui_text")
                    ui.input, ui.input_title = "", "Say to " + s.shown_label
                    ui.input_note = "Typed into its Claude Code prompt as if you typed it there.  Enter: review  Esc: cancel"
                    ui.modal = "input"
        elif k == "esc":
            ui.panel = None

    # -------------------------------------------------------------- drawing
    def frame_interval(self, now):
        """Seconds until something on screen should change on its own (animation cadence)."""
        crabs = self.model.visible(self.ui.folder)
        moving = any(s.state in ("arriving", "leaving") for s in crabs) or any(
            abs(p[0] - (s.chat_x if s.chat else V.home_pct(self.layout, s)[0])) > 0.01
            for s in crabs for p in [self.ui.positions.get(s.id)] if p)
        if self.ui.motion and moving:
            return 1.0 / max(1, self.args.fps)
        if self.ui.motion:
            return 0.25
        return 1.0

    def draw(self, term, now_ms):
        cols, rows = term.size()
        self.layout = layout_for(self.art.layout, max(0, cols - 2))
        sc = V.render(self.model, self.art, self.ui, cols, rows, now_ms, color=self.color, ascii_only=self.ascii)
        out = sc.render(self.prev)
        if out:
            term.write(out)
        self.prev = sc

    # -------------------------------------------------------------- loop
    def run(self, term):
        self.load()
        wake_r, wake_w = os.pipe()
        os.set_blocking(wake_r, False)
        os.set_blocking(wake_w, False)
        old_wakeup = signal.set_wakeup_fd(wake_w)
        resized = [True]

        def on_winch(*_):
            resized[0] = True
        old_winch = signal.signal(signal.SIGWINCH, on_winch)
        stop_req = [False]

        def on_tstp(*_):                      # an external `kill -TSTP`: suspend cleanly, like Ctrl-Z
            stop_req[0] = True
        old_tstp = signal.signal(signal.SIGTSTP, on_tstp)
        try:
            term.enter()
            next_poll = 0.0
            next_frame = 0.0
            pending_esc = None
            while self.running:
                if stop_req[0]:
                    stop_req[0] = False
                    self.suspend(term)
                    resized[0] = True
                now = time.monotonic()
                if resized[0]:
                    resized[0] = False
                    term.write("\x1b[2J")
                    self.prev = None
                    self.dirty = True
                if now >= next_poll:
                    self.pump()
                    next_poll = now + 0.25
                v = self.model.version
                self.model.update()
                if self.model.version != v:
                    self.dirty = True
                if self.dirty or now >= next_frame:
                    self.draw(term, M.now_ms())
                    self.dirty = False
                    next_frame = now + self.frame_interval(now)
                deadline = min(next_poll, next_frame)
                md = self.model.next_deadline()
                if md is not None:
                    deadline = min(deadline, now + max(0, (md - M.now_ms()) / 1000.0))
                if pending_esc is not None:
                    deadline = min(deadline, pending_esc)
                timeout = max(0.0, deadline - time.monotonic())
                try:
                    r, _, _ = select.select([term.fd_in, wake_r], [], [], timeout)
                except InterruptedError:
                    continue
                if wake_r in r:
                    try:
                        while os.read(wake_r, 64):
                            pass
                    except (BlockingIOError, OSError):
                        pass
                if term.fd_in in r:
                    try:
                        data = os.read(term.fd_in, 4096).decode("utf-8", "replace")
                    except OSError:
                        data = ""
                    if data == "":
                        if not r or term.fd_in in r:
                            pass
                    if data == "\x1b":
                        pending_esc = time.monotonic() + 0.05    # a lone Esc waits 50ms for the rest
                        continue
                    if pending_esc is not None:
                        data = "\x1b" + data
                        pending_esc = None
                    for k in parse_keys(data):
                        if k == "suspend":
                            self.suspend(term)
                            resized[0] = True
                        else:
                            self.key(k)
                        if not self.running:
                            break
                elif pending_esc is not None and time.monotonic() >= pending_esc:
                    pending_esc = None
                    self.key("esc")
        finally:
            term.restore()
            signal.signal(signal.SIGWINCH, old_winch)
            signal.signal(signal.SIGTSTP, old_tstp)
            signal.set_wakeup_fd(old_wakeup)
            os.close(wake_r)
            os.close(wake_w)

    def suspend(self, term):
        term.restore()
        old = signal.signal(signal.SIGTSTP, signal.SIG_DFL)
        os.kill(os.getpid(), signal.SIGTSTP)          # stops here until SIGCONT
        signal.signal(signal.SIGTSTP, old)
        term.enter()
        self.prev = None
        self.dirty = True


def _fps(v):
    try:
        n = int(v)
    except ValueError:
        raise argparse.ArgumentTypeError("--fps must be a whole number")
    if not 1 <= n <= 60:
        raise argparse.ArgumentTypeError("--fps must be between 1 and 60")
    return n


def main(argv=None):
    argv = sys.argv[1:] if argv is None else argv
    if argv and argv[0] == "crew":
        from . import crew
        return crew.main(argv[1:])
    ap = argparse.ArgumentParser(prog="visual-claude", description="Claw'd Studio: your Claude Code sessions as crabs.")
    ap.add_argument("--folder", help="start watching only this folder")
    ap.add_argument("--log", default=os.environ.get("AGENTVIZ_LOG") or DEFAULT_LOG, help="events.jsonl to read")
    ap.add_argument("--theme", default="auto", choices=["auto", "dark", "light"])
    ap.add_argument("--no-motion", action="store_true", help="still poses, no walking")
    ap.add_argument("--fps", type=_fps, default=12, help="max frames per second while crabs walk (1-60)")
    args = ap.parse_args(argv)
    if not (os.isatty(0) and os.isatty(1)):
        print("visual-claude needs an interactive terminal (stdin and stdout must be a tty).", file=sys.stderr)
        return 2
    app = App(args)
    term = Terminal(0, 1)
    atexit.register(term.restore)

    def bye(*_):
        raise SystemExit(0)
    signal.signal(signal.SIGTERM, bye)
    signal.signal(signal.SIGHUP, bye)
    try:
        app.run(term)
    except (SystemExit, KeyboardInterrupt):
        term.restore()
    except BaseException:
        term.restore()                                  # tracebacks only after the terminal is back
        traceback.print_exc()
        return 1
    return 0
