"""Runs the shared state-machine vectors against web/app.js under node (skipped without node)."""
import os
import shutil
import subprocess
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))


@unittest.skipUnless(shutil.which("node"), "node not installed")
class VectorsJs(unittest.TestCase):
    def test_app_js_matches_vectors(self):
        r = subprocess.run(["node", os.path.join(HERE, "test_vectors.js")], capture_output=True, text=True, timeout=60)
        self.assertEqual(r.returncode, 0, r.stderr[-3000:])
        self.assertIn("passed against web/app.js", r.stdout)


if __name__ == "__main__":
    unittest.main()
