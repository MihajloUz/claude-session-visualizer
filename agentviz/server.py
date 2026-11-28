#!/usr/bin/env python3
"""Serve web/ and stream events.jsonl over SSE at /events.

Usage: python3 agentviz/server.py [--port 8765] [--host 127.0.0.1]
Log path: $AGENTVIZ_LOG or agentviz/events.jsonl.
"""
import argparse
import collections
import functools
import json
import os
import time
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer

HERE = os.path.dirname(os.path.abspath(__file__))
WEB = os.path.join(os.path.dirname(HERE), "web")
REPLAY = 500
POLL = 0.25
HEARTBEAT = 15


def log_path():
    return os.environ.get("AGENTVIZ_LOG") or os.path.join(HERE, "events.jsonl")


def valid(raw):
    try:
        return isinstance(json.loads(raw), dict)
    except ValueError:
        return False


class Tail:
    """Follows a file by byte offset. Handles a missing file, truncation, and partial lines."""

    def __init__(self, path):
        self.path, self.pos, self.buf, self.ino = path, 0, b"", None

    def read_new(self):
        try:
            st = os.stat(self.path)
        except OSError:
            return []
        if st.st_ino != self.ino or st.st_size < self.pos:
            self.pos, self.buf, self.ino = 0, b"", st.st_ino
        if st.st_size == self.pos:
            return []
        with open(self.path, "rb") as f:
            f.seek(self.pos)
            chunk = f.read()
        self.pos += len(chunk)
        data = self.buf + chunk
        *lines, self.buf = data.split(b"\n")
        return [l.decode("utf-8", "replace").strip() for l in lines]


class Handler(SimpleHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def end_headers(self):
        self.send_header("Cache-Control", "no-store")
        super().end_headers()

    def do_GET(self):
        if self.path.split("?")[0] == "/events":
            return self.events()
        return super().do_GET()

    def events(self):
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream; charset=utf-8")
        self.send_header("Connection", "keep-alive")
        self.end_headers()
        tail = Tail(log_path())
        first = collections.deque((l for l in tail.read_new() if l and valid(l)), REPLAY)
        try:
            self.send_lines(first)
            self.wfile.write(b"event: ready\ndata: {}\n\n")
            self.wfile.flush()
            last = time.monotonic()
            while True:
                lines = [l for l in tail.read_new() if l and valid(l)]
                if lines:
                    self.send_lines(lines)
                    last = time.monotonic()
                elif time.monotonic() - last > HEARTBEAT:
                    self.wfile.write(b": ping\n\n")
                    self.wfile.flush()
                    last = time.monotonic()
                time.sleep(POLL)
        except (BrokenPipeError, ConnectionResetError, OSError):
            pass

    def send_lines(self, lines):
        if lines:
            self.wfile.write(b"".join(b"data: " + l.encode() + b"\n\n" for l in lines))
            self.wfile.flush()


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--port", type=int, default=8765)
    ap.add_argument("--host", default="127.0.0.1")
    a = ap.parse_args()
    ThreadingHTTPServer.daemon_threads = True
    srv = ThreadingHTTPServer((a.host, a.port), functools.partial(Handler, directory=WEB))
    print(f"agentviz: http://{a.host}:{a.port}  log={log_path()}", flush=True)
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
