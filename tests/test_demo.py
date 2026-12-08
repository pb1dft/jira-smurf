"""Runs the demo and compares its files with those committed in demo/plannings."""
import os
import subprocess
import sys
import tempfile
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
COMMITTED = os.path.join(ROOT, "demo", "plannings")
# The files committed in demo/plannings; the plan snapshots there are not committed
FILES = ("gantt.html", "stories.csv", "stories.html", "velocity.txt")


class DemoTest(unittest.TestCase):
    def test_demo_matches_the_committed_files(self):
        """Fails when the code changes the demo's output: run demo/demo.py and commit the new files.

        The demo also checks that its stand-ins take the same parameters as the functions they replace.
        """
        with tempfile.TemporaryDirectory() as tmp:
            out = os.path.join(tmp, "plannings")
            run = subprocess.run([sys.executable, os.path.join(ROOT, "demo", "demo.py"), out],
                                 cwd=ROOT, capture_output=True, text=True, timeout=300)
            self.assertEqual(run.returncode, 0, run.stderr)
            for name in FILES:
                with self.subTest(file=name):
                    # Line endings differ between checkouts, so they do not count
                    with open(os.path.join(out, name), encoding="utf-8", newline="") as new, \
                            open(os.path.join(COMMITTED, name), encoding="utf-8", newline="") as old:
                        self.assertTrue(new.read().replace("\r\n", "\n") == old.read().replace("\r\n", "\n"),
                                        f"{name} differs from demo/plannings; run demo/demo.py")


if __name__ == "__main__":
    unittest.main()
