"""Runs tests/test_app.js (app.js state machine) under node, if node is installed."""
import os
import shutil
import subprocess
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))


@unittest.skipUnless(shutil.which("node"), "node not installed")
class AppJsTest(unittest.TestCase):
    def test_state_machine(self):
        r = subprocess.run(["node", os.path.join(HERE, "test_app.js")],
                           capture_output=True, text=True, timeout=30)
        self.assertEqual(r.returncode, 0, r.stderr[-2000:])
        self.assertIn("all passed", r.stdout)


if __name__ == "__main__":
    unittest.main()
