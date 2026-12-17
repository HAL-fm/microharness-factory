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

    def test_a_failed_run_is_handed_to_the_queue_in_a_fixed_shape(self):
        """A failure never disappears: the caller gets a verdict, and the queue gets a record."""
        import json
        import re

        _, source = package.pack(os.path.join(ROOT, "agents", "iam-service"))
        queue = tempfile.NamedTemporaryFile("w", suffix=".jsonl", delete=False)
        queue.close()
        with tempfile.NamedTemporaryFile("w", suffix=".py", delete=False) as handle:
            # Drop the bundle's trailing entry expression and call it exactly once here:
            # otherwise the appended call and the bundle's own both run, and a single failure
            # would be handed to the queue twice.
            body = source.rsplit("\nmain(input)", 1)[0]
            handle.write("input = []\n" + body + "\nprint(repr(main(input)))\n")
            path = handle.name
        env = dict(os.environ, HARNESS_LLM_URL="http://127.0.0.1:9", HARNESS_LLM_RETRIES="1",
                   HARNESS_STEPS="1", HARNESS_HANDOFF=queue.name)
        try:
            done = subprocess.run([sys.executable, path], capture_output=True, text=True,
                                  timeout=60, env=env)
            written = open(queue.name).read().strip()
        finally:
            os.unlink(path)
            os.unlink(queue.name)

        self.assertEqual(done.returncode, 0, done.stderr[-1500:])
        found = re.search(r"--- outcome: (\{.*?\}) ---", done.stdout)
        if not found:
            self.fail("no machine-readable outcome in the reply: %r" % done.stdout[:400])
        record = json.loads(found.group(1))
        self.assertEqual(record["status"], "failed")
        self.assertIn("agent", record)
        # Exactly one line, and it is the same verdict the caller saw.
        lines = written.splitlines()
        self.assertEqual(len(lines), 1, written)
        self.assertEqual(json.loads(lines[0])["status"], "failed")


if __name__ == "__main__":
    unittest.main()
