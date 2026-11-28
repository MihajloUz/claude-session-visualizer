"""Follow agentviz/events.jsonl: replay the last lines (reading only the end of the file), then tail.

Handles a missing file (waits for it), truncation and replacement (starts over), partial last lines
(buffered until the newline) and garbage lines (skipped). Returns parsed dicts.
"""
import collections
import json
import os

REPLAY_LINES = 500
REPLAY_BYTES = 256 * 1024
MAX_LINE = 64 * 1024        # a runaway line without a newline is dropped, not buffered forever


class Tail:
    def __init__(self, path):
        self.path = path
        self.pos = 0
        self.ino = None
        self.buf = b""
        self.skip_partial = False
        self.reset = False          # set when the file was truncated/replaced: caller should rebuild

    def replay(self):
        """The last REPLAY_LINES events, reading at most REPLAY_BYTES from the end."""
        try:
            st = os.stat(self.path)
        except OSError:
            return []
        self.ino, self.pos, self.buf = st.st_ino, 0, b""
        if st.st_size > REPLAY_BYTES:
            self.pos = st.st_size - REPLAY_BYTES
            try:
                with open(self.path, "rb") as f:
                    f.seek(self.pos - 1)
                    self.skip_partial = f.read(1) != b"\n"
            except OSError:
                self.skip_partial = True
        return list(collections.deque(self._read(), REPLAY_LINES))

    def poll(self):
        """New complete events since the last call."""
        return list(self._read())

    def _read(self):
        try:
            st = os.stat(self.path)
        except OSError:
            return
        if st.st_ino != self.ino or st.st_size < self.pos:
            if self.ino is not None:
                self.reset = True
            self.ino, self.pos, self.buf, self.skip_partial = st.st_ino, 0, b"", False
        if st.st_size == self.pos:
            return
        try:
            with open(self.path, "rb") as f:
                f.seek(self.pos)
                chunk = f.read(st.st_size - self.pos)
        except OSError:
            return
        self.pos += len(chunk)
        *lines, self.buf = (self.buf + chunk).split(b"\n")
        if len(self.buf) > MAX_LINE:
            self.buf = b""
            self.skip_partial = True     # the rest of that line is junk too
        if self.skip_partial and lines:
            lines, self.skip_partial = lines[1:], False
        for raw in lines:
            raw = raw.strip()
            if not raw:
                continue
            try:
                ev = json.loads(raw.decode("utf-8", "replace"))
            except ValueError:
                continue
            if isinstance(ev, dict):
                yield ev
