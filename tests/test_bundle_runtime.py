"""The bundle must actually run, not merely compile.

Guards the class of bug where a stripped `from harness import x` leaves a module name
undefined until the container executes it.
"""

import os
import subprocess
import sys
import tempfile
import time
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from factory import package  # noqa: E402


class BundledRuntimeTest(unittest.TestCase):
    def test_bundle_runs_end_to_end_without_network(self):
        _, source = package.pack(os.path.join(ROOT, "agents", "iam-service"))
        with tempfile.NamedTemporaryFile("w", suffix=".py", delete=False) as handle:
            # The container supplies `input`; the entry point is the bundle's last expression.
            handle.write("input = []\n" + source)
            path = handle.name
        env = dict(os.environ, HARNESS_LLM_URL="http://127.0.0.1:9",
                   HARNESS_LLM_RETRIES="1", HARNESS_STEPS="1")
        started = time.time()
        try:
            done = subprocess.run([sys.executable, path], capture_output=True, text=True,
                                  timeout=60, env=env)
        finally:
            os.unlink(path)
        elapsed = time.time() - started
        self.assertEqual(done.returncode, 0, done.stderr[-1500:])
        # A refused port must fail in a second, not hang: if the baked llm_url ever wins over
        # the environment again, this test would reach for a real network and time out instead.
        self.assertLess(elapsed, 20, "the bundle did not respect HARNESS_LLM_URL")
        self.assertNotIn("NameError", done.stderr)
        self.assertNotIn("Traceback", done.stderr)
        # The container runs the bundle as __main__. If a module's CLI shim survived
        # packing it would run here, print a report, and exit before the entry point.
        self.assertEqual(done.stdout.strip(), "", "bundle executed a __main__ block")

    def test_verification_permutation_is_read_only_by_default(self):
        data, _ = package.pack(os.path.join(ROOT, "agents", "iam-service"))
        self.assertEqual(data["policy"], "read_only")


if __name__ == "__main__":
    unittest.main()
