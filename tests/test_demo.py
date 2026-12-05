"""The demonstration script must keep passing: python -m intake.demo runs the normal path (L-0413)
and the exception paths (L-0412, S1 to S7) and exits 0 only when every expected outcome is met."""
import os
import subprocess
import sys
import tempfile
import unittest


class Demonstration(unittest.TestCase):               # S1 to S7 end to end
    def test_demo_meets_every_expected_outcome_and_writes_the_summaries(self):
        with tempfile.TemporaryDirectory() as out:
            env = dict(os.environ, INTAKE_MODEL="fake", PYTHONIOENCODING="utf-8")
            run = subprocess.run([sys.executable, "-m", "intake.demo", "--out", out], env=env,
                                 capture_output=True, text=True, encoding="utf-8")
            self.assertEqual(run.returncode, 0, run.stdout[-2000:] + run.stderr[-2000:])
            self.assertIn(", 0 not met.", run.stdout)
            self.assertNotIn("[FAILED]", run.stdout)
            written = sorted(os.path.join(os.path.relpath(d, out), f).replace(os.sep, "/")
                             for d, _, fs in os.walk(out) for f in fs
                             if f.startswith("summary"))
            self.assertEqual(written, ["cases/L-0412/summary-v1.html", "cases/L-0412/summary-v2.html",
                                       "cases/L-0413/summary-v1.html"])


if __name__ == "__main__":
    unittest.main()
