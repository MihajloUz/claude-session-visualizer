"""Session state machine for the terminal app: a pure, deterministic port of web/app.js (spec v3.4).

No I/O, no wall clock unless you ask for it: time is injected (milliseconds), and the timers that
app.js runs with setTimeout are per-session deadlines fired by `update(now)`. Same inputs -> same
states as app.js. The renderer reads Session fields and `version` (bumped on every visible change).
"""
import collections
import random
import re
import time

KNOWN_ROLES = ("coder", "reviewer", "designer", "joker", "planner", "tester", "debugger",
               "researcher", "docs", "security", "devops", "coordinator")
ROLE_WORD = re.compile(r"[a-z][a-z0-9-]{1,20}")         # same rule as log.py
NAME_RE = re.compile(r"[A-Za-z0-9._-]{1,64}")
PID_RE = re.compile(r"\d{1,7}")
ASK_NTYPES = {"permission_prompt", "elicitation_dialog"}
TOOLS = ("read", "edit", "bash", "web", "agent", "chat", "other")

ARRIVE_MS = LEAVE_MS = FAIL_MS = 2000
PUFF_MS = 1500
LOST_POST_MS = 5 * 60 * 1000      # working with no event: assume a lost PostToolUse
THINK_IDLE_MS = 3 * 60 * 1000     # thinking with no event: an Esc interrupt may not fire Stop
SLEEP_MS = 10 * 60 * 1000
GONE_MS = 2 * 60 * 60 * 1000      # sleeping or asking for > 2h: dead session
CHAT_SHOW_MS = 8000               # silence after which both crabs walk home
CHAT_REPLY_MS = 20000             # a reply within this re-forms the meeting in place, roles swapped
CHAT_GAP = 4                      # half-distance between the two crabs at the meeting point (% of room)
QUIP_EVERY_MS, QUIP_SHOW_MS, REACT_GAP_MS, REACT_DELAY_MS = 45000, 6000, 8000, 600

STATE_BUBBLE = {"thinking": "hmm…", "asking": "needs you!", "waiting": "your turn", "leaving": "bye!"}
HISTORY = 15                      # events kept per session for the details view
FEED = 300                        # global activity feed length
CHATS = 100                       # chat history length


def now_ms():
    return int(time.time() * 1000)


def parse_ts(ts):
    """ISO-8601 'YYYY-MM-DDTHH:MM:SS(.mmm)Z' -> epoch ms, or None."""
    if not isinstance(ts, str):
        return None
    m = re.fullmatch(r"(\d{4})-(\d\d)-(\d\d)T(\d\d):(\d\d):(\d\d)(?:\.(\d{1,6}))?Z", ts)
    if not m:
        return None
    import calendar
    y, mo, d, h, mi, s = (int(x) for x in m.groups()[:6])
    frac = (m.group(7) or "0").ljust(3, "0")[:3]
    try:
        return calendar.timegm((y, mo, d, h, mi, s, 0, 0, 0)) * 1000 + int(frac)
    except (ValueError, OverflowError):
        return None


def base(p):
    parts = [x for x in (p or "").split("/") if x]
    return parts[-1] if parts else (p or "")


def clip(s, n):
    return s[:n - 1] + "…" if len(s) > n else s


def tool_bubble(kind, name, target):
    t = target if isinstance(target, str) else ""
    name = name if isinstance(name, str) else ""
    if kind == "read":
        return "reading " + clip(base(t), 26) if t else "reading"
    if kind == "edit":
        return "editing " + clip(base(t), 26) if t else "editing"
    if kind == "bash":
        return "$ " + clip(t or "…", 28)
    if kind == "web":
        return "searching " + clip(t, 22) if name == "WebSearch" else "browsing " + clip(t, 24)
    if kind == "agent":
        return "delegating: " + clip(t, 20)
    if kind == "chat":
        return "messaging"
    return clip(re.sub(r"^mcp__", "", name or "tool"), 30)


class Session:
    def __init__(self, sid):
        self.id = sid
        self.role = "plain"          # a known role or "plain" (what to draw)
        self.label = ""              # the raw claimed word (what to print)
        self.slot = 0
        self.state = "idle"
        self.pending = None          # the state to enter after the walk-in
        self.inflight = 0
        self.tool = None
        self.bubble = self.quip = self.puff = self.say = ""
        self.chat = None             # "talking" | "listening" | None
        self.face = None             # "left" | "right"
        self.chat_x = self.chat_y = None
        self.meeting_key = None
        self.fail = False
        self.last_ts = 0
        self.cwd = ""
        self.name = ""
        self.pid = None
        self.since = 0               # when the current state was entered (for animation phase)
        self.timers = {}             # name -> [due_ms, fn]
        self.events = collections.deque(maxlen=HISTORY)

    @property
    def text(self):
        """What the bubble shows (same priority as app.js)."""
        return self.quip or self.puff or self.say or self.bubble

    @property
    def shown_label(self):
        return self.label or self.role


class Model:
    def __init__(self, clock=now_ms, home_of=None, rng=None, quips=None):
        self.clock = clock
        self.home_of = home_of or (lambda s: (50.0, 75.0))   # (x%, y%) incl. slot offset; set by the layout
        self.rng = rng or random.Random()
        self.quips = quips or {}
        self.sessions = collections.OrderedDict()
        self.by_pid = {}
        self.by_name = {}
        self.meetings = {}           # "a|b" -> dict(a, b, spot, last_msg, started_at)
        self.replaying = True
        self.last_react = -REACT_GAP_MS
        self.next_quip = None
        self.global_timers = []      # [due, fn]
        self.feed = collections.deque(maxlen=FEED)
        self.chats = collections.deque(maxlen=CHATS)
        self.version = 0

    # ------------------------------------------------------------ lifecycle
    def begin_replay(self):
        """(Re)start from scratch; events until ready() are history and apply silently."""
        for s in list(self.sessions.values()):
            self._remove(s)
        self.replaying = True
        self.feed.clear()
        self.chats.clear()
        self._changed()

    def ready(self):
        self.replaying = False
        self.next_quip = self.clock() + QUIP_EVERY_MS
        self.tick()

    def _changed(self):
        self.version += 1

    # ------------------------------------------------------------ timers
    def _later(self, s, name, ms, fn):
        s.timers[name] = [self.clock() + ms, fn]

    def update(self, now=None):
        """Fire due timers, run the periodic checks and the joker. Call this every frame."""
        now = self.clock() if now is None else now
        self.fire_timers(now)
        self.tick(now)
        if not self.replaying and self.next_quip is not None and now >= self.next_quip:
            self.next_quip = now + QUIP_EVERY_MS
            self._periodic_quip()

    def next_deadline(self):
        """Earliest pending timer (ms), so the app can sleep exactly until then."""
        ds = [t[0] for s in self.sessions.values() for t in s.timers.values()] + [t[0] for t in self.global_timers]
        return min(ds) if ds else None

    def fire_timers(self, now):
        """Run every timer due at or before `now`, earliest first (like setTimeout)."""
        while True:
            due = [(t[0], 0, s, n) for s in self.sessions.values() for n, t in s.timers.items() if t[0] <= now]
            due += [(t[0], 1, None, i) for i, t in enumerate(self.global_timers) if t[0] <= now]
            if not due:
                break
            due.sort(key=lambda d: (d[0], d[1]))
            _, kind, s, key = due[0]
            if kind == 0:
                fn = s.timers.pop(key)[1]
                if s.id in self.sessions:
                    fn()
            else:
                fn = self.global_timers.pop(key)[1]
                fn()
            self._changed()

    # ------------------------------------------------------------ helpers
    def _free_slot(self, role, me):
        used = {o.slot for o in self.sessions.values() if o is not me and o.role == role}
        i = 1
        while i in used:
            i += 1
        return i

    def _spawn(self, sid):
        s = Session(sid)
        self.sessions[sid] = s
        s.slot = self._free_slot(s.role, s)
        s.since = self.clock()
        if not self.replaying:
            s.state = "arriving"

            def arrive():
                if s.state != "arriving":
                    return
                nxt = s.pending or "idle"
                s.state = "idle"          # leave arriving first, or enter() would defer again
                self._enter(s, nxt)
            self._later(s, "arrive", ARRIVE_MS, arrive)
            self._react("join", s)
        return s

    def _enter(self, s, state):
        if s.state == "leaving":
            return
        if s.state == "arriving" and state != "leaving":
            s.pending = state
            return
        if s.state != state:
            s.since = self.clock()
        s.state = state
        s.pending = None
        if state != "working":
            s.tool = None
        if not self.replaying and state != "working":
            s.bubble = STATE_BUBBLE.get(state, "")

    def _remove(self, s):
        s.timers.clear()
        for k, m in list(self.meetings.items()):
            if m["a"] == s.id or m["b"] == s.id:
                self._end_meeting(k, m)
        for mp in (self.by_pid, self.by_name):
            for k, v in list(mp.items()):
                if v == s.id:
                    del mp[k]
        self.sessions.pop(s.id, None)
        self._changed()

    def _set_role(self, s, word):
        if not isinstance(word, str) or not ROLE_WORD.fullmatch(word):
            return                                   # sticky: no/invalid role never demotes
        s.label = word
        role = word if word in KNOWN_ROLES else "plain"
        if role == s.role:
            return
        s.role = role
        s.slot = self._free_slot(role, s)

    @staticmethod
    def _is_ask(ev, cur):
        nt = ev.get("ntype")
        if nt:
            return nt in ASK_NTYPES
        return cur in ("thinking", "working")

    # ------------------------------------------------------------ events
    def handle(self, ev):
        if not isinstance(ev, dict) or not isinstance(ev.get("session"), str) or not isinstance(ev.get("event"), str):
            return
        ts = parse_ts(ev.get("ts")) or self.clock()
        s = self.sessions.get(ev["session"]) or self._spawn(ev["session"])
        s.last_ts = max(s.last_ts, ts)
        self._set_role(s, ev.get("role"))
        pid = ev.get("pid")
        if (isinstance(pid, int) and not isinstance(pid, bool) and 0 <= pid < 10 ** 7) or \
                (isinstance(pid, str) and PID_RE.fullmatch(pid)):
            self.by_pid[str(pid)] = s.id
            s.pid = int(pid)
        name = ev.get("name")
        if isinstance(name, str) and NAME_RE.fullmatch(name):
            self.by_name[name] = s.id
            s.name = name
        live = not self.replaying
        cur = (s.pending if s.state == "arriving" else s.state) or "idle"
        event = ev["event"]
        self._record(s, ev, ts)
        self._changed()
        if event == "Notification" and not self._is_ask(ev, cur):
            return                                   # e.g. the idle reminder after Stop
        if cur == "sleeping":
            self._enter(s, "idle")
        cwd = ev.get("cwd")
        if isinstance(cwd, str) and cwd:
            s.cwd = cwd

        if event == "SessionStart":
            self._enter(s, "idle")
        elif event == "UserPromptSubmit":
            self._enter(s, "thinking")
        elif event == "PreToolUse":
            s.inflight += 1
            self._enter(s, "working")
            tool = ev.get("tool")
            s.tool = tool if tool in TOOLS else "other"
            if live and s.tool == "chat":
                self._chat(s, ev)
            if live:
                s.bubble = tool_bubble(s.tool, ev.get("tool_name"), ev.get("target"))
                if s.tool in ("edit", "read"):
                    self._react(s.tool, s, 0.15)
        elif event in ("PostToolUse", "PostToolUseFailure"):
            s.inflight = max(0, s.inflight - 1)
            if s.inflight == 0:
                self._enter(s, "thinking")
            if (event == "PostToolUseFailure" or ev.get("ok") is False) and live:
                s.fail = True
                s.bubble = "oops"
                self._later(s, "fail", FAIL_MS, lambda: setattr(s, "fail", False))
                self._react("fail", s)
        elif event == "Notification":
            self._enter(s, "asking")
        elif event == "Stop":
            s.inflight = 0
            self._enter(s, "waiting")
            if live:
                self._react("finish", s)
        elif event == "SubagentStop":
            if live:
                s.puff = "✓"
                self._later(s, "puff", PUFF_MS, lambda: setattr(s, "puff", ""))
        elif event == "SessionEnd":
            if not live:
                self._remove(s)
                return
            self._enter(s, "leaving")
            s.state = "leaving"                      # also cancels a walk-in in progress
            s.since = self.clock()
            s.bubble = STATE_BUBBLE["leaving"]
            self._later(s, "leave", LEAVE_MS, lambda: self._remove(s))

    def _record(self, s, ev, ts):
        """History for the details view and the feed panel (raw strings; the UI sanitizes)."""
        item = {"ts": ts, "session": s.id, "event": ev["event"]}
        for k in ("tool", "tool_name", "target", "ntype", "say", "to"):
            if isinstance(ev.get(k), str):
                item[k] = ev[k]
        if ev.get("ok") is False:
            item["ok"] = False
        s.events.append(item)
        if ev["event"] in ("PreToolUse", "PostToolUseFailure", "Notification", "Stop", "SessionStart",
                           "SessionEnd", "UserPromptSubmit"):
            self.feed.append(item)

    # ------------------------------------------------------------ periodic
    def tick(self, now=None):
        """Timers that derive from event ts (s.last_ts), so replayed history lands in the right state."""
        t = self.clock() if now is None else now
        for s in list(self.sessions.values()):
            if s.state in ("leaving", "arriving"):
                continue
            quiet = t - s.last_ts
            if s.state == "asking":                  # the state the user must act on never decays
                if quiet > GONE_MS:
                    self._remove(s)
                continue
            if quiet > SLEEP_MS + GONE_MS:
                self._remove(s)
                continue
            changed = False
            if s.state == "working" and quiet > LOST_POST_MS:
                s.inflight = 0
                self._enter(s, "thinking")
                changed = True
            if s.state == "thinking" and quiet > THINK_IDLE_MS:
                self._enter(s, "idle")
                changed = True
            if s.state != "sleeping" and quiet > SLEEP_MS:
                s.inflight = 0
                self._enter(s, "sleeping")
                changed = True
            if changed:
                self._changed()

    # ------------------------------------------------------------ chat
    def _resolve(self, to):
        if not isinstance(to, str):
            return None
        sid = self.by_pid.get(to) if PID_RE.fullmatch(to) else self.by_name.get(to) if NAME_RE.fullmatch(to) else None
        r = self.sessions.get(sid) if sid else None
        return r if r and r.state != "leaving" else None        # `to` never spawns a crab

    def _chat(self, frm, ev):
        say = ev.get("say")
        say = clip(say, 60) if isinstance(say, str) and say else "💬"
        to = self._resolve(ev.get("to"))
        self.chats.append({"ts": self.clock(), "from": frm.id, "to": to.id if to else None,
                           "to_raw": ev.get("to") if isinstance(ev.get("to"), str) else "", "say": say})
        if not to or to is frm:                                 # unresolved: a bubble at home
            frm.say = say
            self._later(frm, "say", CHAT_SHOW_MS, lambda: setattr(frm, "say", ""))
            return
        key = "|".join(sorted((frm.id, to.id)))
        m = self.meetings.get(key)
        t = self.clock()
        if not m or t - m["last_msg"] > CHAT_REPLY_MS:
            # A pair's record lives >= CHAT_REPLY_MS after its last message, so a pair forms at most
            # one new meeting per 20s; messages in between re-form it in place (stricter than 5s).
            self.meetings.pop(key, None)
            ha, hb = self.home_of(frm), self.home_of(to)
            mx, my = (ha[0] + hb[0]) / 2, (ha[1] + hb[1]) / 2
            left = ha[0] <= hb[0]
            m = {"a": frm.id, "b": to.id, "started_at": t, "last_msg": t,
                 "spot": {frm.id: (mx + (-CHAT_GAP if left else CHAT_GAP), my, "right" if left else "left"),
                          to.id: (mx + (CHAT_GAP if left else -CHAT_GAP), my, "left" if left else "right")}}
            self.meetings[key] = m
        m["last_msg"] = t
        self._place(frm, key, m, "talking", say)
        self._place(to, key, m, "listening", "")

        def end_at():
            if self.meetings.get(key) is m and self.clock() - m["last_msg"] >= CHAT_SHOW_MS - 50:
                self._leave_spot(key, m)
        # Timer names are per meeting, so a crab in two overlapping meetings keeps both timers.
        self._later(frm, "chat:" + key, CHAT_SHOW_MS, end_at)
        self._later(to, "chat:" + key, CHAT_SHOW_MS, end_at)

    def _place(self, s, key, m, role, say):
        x, y, face = m["spot"][s.id]
        s.meeting_key = key
        s.chat, s.face, s.chat_x, s.chat_y = role, face, round(x, 2), round(y, 2)
        s.say = say

    def _leave_spot(self, key, m):
        for sid in (m["a"], m["b"]):
            s = self.sessions.get(sid)
            # Only if this is still the crab's current meeting: it may have moved on to another.
            if s and s.chat and s.meeting_key == key:
                s.chat = s.face = s.meeting_key = None
                s.say = ""
        self._changed()

    def _end_meeting(self, key, m):
        self.meetings.pop(key, None)
        self._leave_spot(key, m)

    # ------------------------------------------------------------ joker
    def _joker(self):
        for s in self.sessions.values():
            if s.role == "joker" and s.state != "leaving":
                return s
        return None

    def _say_quip(self, kind):
        j = self._joker()
        lines = self.quips.get(kind) if isinstance(self.quips, dict) else None
        if not j or not isinstance(lines, list) or not lines:
            return
        line = self.rng.choice(lines)
        if not isinstance(line, str):
            return
        j.quip = line
        self._later(j, "quip", QUIP_SHOW_MS, lambda: setattr(j, "quip", ""))
        self._changed()

    def _react(self, kind, who, chance=1.0):
        if self.replaying or not kind or (who and who.role == "joker"):
            return
        if self.clock() - self.last_react < REACT_GAP_MS or self.rng.random() > chance:
            return
        self.last_react = self.clock()
        self.global_timers.append([self.clock() + REACT_DELAY_MS, lambda: self._say_quip(kind)])

    def _periodic_quip(self):
        j = self._joker()
        if not j or j.quip:
            return
        others = [s for s in self.sessions.values() if s is not j]
        calm = others and all(s.state in ("sleeping", "idle", "waiting") for s in others)
        self._say_quip("quiet" if calm and self.rng.random() < 0.5 else "idle")

    # ------------------------------------------------------------ queries for the UI
    def visible(self, folder=None):
        """Sessions to draw, optionally only those whose cwd is `folder` (exact path)."""
        return [s for s in self.sessions.values() if folder is None or s.cwd == folder]

    def needs_you(self, folder=None):
        return [s for s in self.visible(folder) if s.state == "asking"]

    def multi_folder(self, folder=None):
        live = [s for s in self.visible(folder) if s.state != "leaving"]
        return len({s.cwd for s in live if s.cwd}) > 1

    def folders(self):
        """cwd -> number of live sessions there."""
        out = collections.Counter()
        for s in self.sessions.values():
            if s.cwd and s.state != "leaving":
                out[s.cwd] += 1
        return dict(out)
