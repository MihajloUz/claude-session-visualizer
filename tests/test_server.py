"""Tests for agentviz/server.py."""
import json
import os
import socket
import subprocess
import sys
import tempfile
import time
import unittest
import urllib.request

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
SERVER = os.path.join(ROOT, "agentviz", "server.py")


def free_port():
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    p = s.getsockname()[1]
    s.close()
    return p


def line(i):
    return json.dumps({"ts": "2026-11-28T00:00:00Z", "session": "s", "event": "Stop", "i": i})


class ServerTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.log = os.path.join(self.tmp.name, "events.jsonl")
        self.port = free_port()

    def start(self):
        env = dict(os.environ, AGENTVIZ_LOG=self.log)
        self.proc = subprocess.Popen([sys.executable, SERVER, "--port", str(self.port)],
                                     env=env, stdout=subprocess.DEVNULL,
                                     stderr=subprocess.DEVNULL)
        for _ in range(100):
            try:
                socket.create_connection(("127.0.0.1", self.port), 0.1).close()
                return
            except OSError:
                time.sleep(0.05)
        self.fail("server did not start")

    def tearDown(self):
        if hasattr(self, "proc"):
            self.proc.kill()
            self.proc.wait()
        self.tmp.cleanup()

    def sse(self):
        r = urllib.request.urlopen(f"http://127.0.0.1:{self.port}/events", timeout=5)
        self.assertEqual(r.headers["Content-Type"].split(";")[0], "text/event-stream")
        return r

    def read_events(self, r, n):
        """Default (message) events only; named events like `ready` are skipped."""
        out, name = [], None
        while len(out) < n:
            l = r.readline().decode().rstrip("\n")
            if l.startswith("event: "):
                name = l[7:]
            elif l.startswith("data: ") and name is None:
                out.append(json.loads(l[6:]))
            elif l == "":
                name = None
        return out

    def append(self, text):
        with open(self.log, "a") as f:
            f.write(text)

    def test_index_served(self):
        self.start()
        r = urllib.request.urlopen(f"http://127.0.0.1:{self.port}/", timeout=5)
        self.assertEqual(r.status, 200)
        self.assertIn(b"playfield", r.read())

    def test_no_path_traversal(self):
        self.start()
        s = socket.create_connection(("127.0.0.1", self.port))
        s.sendall(b"GET /../agentviz/log.py HTTP/1.0\r\n\r\n")
        data = b""
        while chunk := s.recv(4096):
            data += chunk
        s.close()
        self.assertNotIn(b"def main", data)

    def test_replay_last_500_then_tail(self):
        self.append("".join(line(i) + "\n" for i in range(600)))
        self.start()
        r = self.sse()
        got = self.read_events(r, 500)
        self.assertEqual(got[0]["i"], 100)
        self.assertEqual(got[-1]["i"], 599)
        self.append(line(600) + "\n")
        self.assertEqual(self.read_events(r, 1)[0]["i"], 600)

    def test_ready_after_replay(self):
        self.append(line(1) + "\n" + line(2) + "\n")
        self.start()
        r = self.sse()
        seen = []
        while True:
            l = r.readline().decode().rstrip("\n")
            if l.startswith("data: ") or l.startswith("event: "):
                seen.append(l)
            if l == "event: ready":
                break
        self.assertEqual([s[:6] for s in seen], ["data: ", "data: ", "event:"])
        self.append(line(3) + "\n")
        r.readline()  # ready's data line
        self.assertEqual(self.read_events(r, 1)[0]["i"], 3)

    def raw_get(self, path, host):
        s = socket.create_connection(("127.0.0.1", self.port))
        s.sendall(f"GET {path} HTTP/1.1\r\nHost: {host}\r\nConnection: close\r\n\r\n".encode())
        s.settimeout(3)
        data = b""
        try:
            while chunk := s.recv(4096):
                data += chunk
                if path == "/events":
                    break
        except socket.timeout:
            pass
        s.close()
        return data.split(b"\r\n", 1)[0]

    def test_host_header_checked(self):
        self.append(line(1) + "\n")
        self.start()
        for host in (f"127.0.0.1:{self.port}", f"localhost:{self.port}"):
            with self.subTest(host=host):
                self.assertIn(b" 200 ", self.raw_get("/", host))
                self.assertIn(b" 200 ", self.raw_get("/events", host))
        for host in ("evil.example", f"evil.example:{self.port}", "127.0.0.1:1",
                     f"localhost.evil.example:{self.port}", ""):
            with self.subTest(host=host):
                self.assertIn(b" 403 ", self.raw_get("/", host))
                self.assertIn(b" 403 ", self.raw_get("/events", host))

    def test_replay_reads_only_the_tail(self):
        # 3MB of junk-free but huge lines first, then 600 small ones: replay must not need them
        big = json.dumps({"session": "s", "event": "Stop", "pad": "x" * 5000})
        self.append("".join(big + "\n" for _ in range(600)))
        self.append("".join(line(i) + "\n" for i in range(600)))
        self.start()
        got = self.read_events(self.sse(), 500)
        self.assertEqual(got[0]["i"], 100)
        self.assertEqual(got[-1]["i"], 599)

    def test_replay_from_mid_line_drops_partial(self):
        # a single line straddling the seek point must be dropped, not sent half-parsed
        self.append("".join(line(i) + "\n" for i in range(5)))
        pad = json.dumps({"session": "s", "event": "Stop", "i": -1, "pad": "y" * (300 * 1024)})
        self.append(pad + "\n" + line(5) + "\n")
        self.start()
        r = self.sse()
        self.assertEqual(self.read_events(r, 1)[0]["i"], 5)

    def test_seek_on_line_boundary_keeps_line(self):
        # The last 256KB start exactly at the beginning of a line: that line must be kept.
        rest = line(1) + "\n"
        prefix = '{"session":"s","event":"Stop","i":-1,"pad":"'
        k = 256 * 1024 - len(rest) - len(prefix) - 3          # 3 = '"}\n'
        pad = prefix + "z" * k + '"}\n'
        self.assertEqual(len(pad) + len(rest), 256 * 1024)
        self.append(line(0) + "\n" + pad + rest)
        self.start()
        got = self.read_events(self.sse(), 2)
        self.assertEqual([g["i"] for g in got], [-1, 1])

    def test_missing_log_then_created(self):
        self.start()
        r = self.sse()
        time.sleep(0.3)
        self.append(line(1) + "\n")
        self.assertEqual(self.read_events(r, 1)[0]["i"], 1)

    def test_partial_line_waits_for_newline(self):
        self.start()
        r = self.sse()
        self.append(line(7)[:10])
        time.sleep(0.4)
        self.append(line(7)[10:] + "\n")
        self.assertEqual(self.read_events(r, 1)[0]["i"], 7)

    def test_bad_lines_skipped(self):
        self.append("garbage\n" + line(3) + "\n")
        self.start()
        self.assertEqual(self.read_events(self.sse(), 1)[0]["i"], 3)

    def test_truncation_restarts(self):
        self.append(line(1) + "\n" + line(2) + "\n")
        self.start()
        r = self.sse()
        self.read_events(r, 2)
        with open(self.log, "w") as f:
            f.write(line(9) + "\n")
        self.assertEqual(self.read_events(r, 1)[0]["i"], 9)


if __name__ == "__main__":
    unittest.main()
