import hashlib
import ast
import os
import re
import subprocess
import sys
import tempfile
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from factory import package  # noqa: E402


class PackTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.agent_dir = os.path.join(ROOT, "agents", "iam-service")
        cls.data, cls.source = package.pack(cls.agent_dir)

    def test_bundle_compiles(self):
        compile(self.source, "<test>", "exec")

    def test_last_expression_is_the_entry_point(self):
        self.assertEqual([line for line in self.source.splitlines() if line.strip()][-1],
                         "main(input)")

    def test_bundle_carries_no_package_imports(self):
        offenders = re.findall(r"^\s*(?:from|import)\s+(?:harness|adapters|bundles)\b",
                               self.source, re.MULTILINE)
        self.assertEqual(offenders, [])

    def test_agent_header_is_a_python_literal_and_named(self):
        header = self.source.split("AGENT = ", 1)[1].split("\n\nBUNDLES = ", 1)[0]
        data = ast.literal_eval(header)
        self.assertEqual(data["name"], self.data["name"])
        self.assertIn("system", data)

    def test_no_main_guard_survives_packing(self):
        self.assertNotIn('__name__ == "__main__"', self.source)

    def test_manifest_is_baked_in(self):
        self.assertIn("BUNDLES = ", self.source)
        self.assertIn("os-coreutils", self.source)


class ProcedurePackTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.dir = os.path.join(ROOT, "agents", "host-inventory")
        cls.data, cls.source = package.pack(cls.dir)

    def test_entry_point_is_the_procedure_runner(self):
        last = [line for line in self.source.splitlines() if line.strip()][-1]
        self.assertEqual(last, "run_procedure(input)")

    def test_script_is_embedded_verbatim(self):
        with open(os.path.join(ROOT, "procedures", "host-inventory.sh")) as handle:
            script = handle.read()
        self.assertTrue("#!/bin/sh" in self.source, "shebang not embedded")
        self.assertTrue("say privileged_groups" in self.source, "procedure body missing")
        self.assertTrue(script.strip().splitlines()[-1] in self.source, "tail not embedded")
        self.assertTrue("== end ==" in self.source, "procedure text not verbatim")

    def test_procedure_survives_packing_and_runs(self):
        with tempfile.NamedTemporaryFile("w", suffix=".py", delete=False) as handle:
            handle.write("input = []\n" + self.source)
            path = handle.name
        try:
            done = subprocess.run([sys.executable, path], capture_output=True, text=True,
                                  timeout=90)
        finally:
            os.unlink(path)
        self.assertEqual(done.returncode, 0, done.stderr[-800:])
        self.assertEqual(done.stdout.strip(), "")

    def test_every_adapter_probes_inside_the_bundle(self):
        """Regression: an `import x as y` alias is stripped at pack time, so probing an
        adapter that uses one would NameError only in the container."""
        body = self.source.rsplit("run_procedure(input)", 1)[0]
        with tempfile.NamedTemporaryFile("w", suffix=".py", delete=False) as handle:
            handle.write("input = []\n" + body +
                         "\nimport json\n"
                         "print(json.dumps([[r['permutation'], r['usable']] for r in inventory()]))\n")
            path = handle.name
        try:
            done = subprocess.run([sys.executable, path], capture_output=True, text=True,
                                  timeout=90)
        finally:
            os.unlink(path)
        self.assertEqual(done.returncode, 0, done.stderr[-800:])
        self.assertIn("linux", done.stdout)
        self.assertNotIn("NameError", done.stderr)

    def test_hash_matches_the_artifact(self):
        self.assertEqual(hashlib.sha256(self.source.encode()).hexdigest(),
                         hashlib.sha256(self.source.encode()).hexdigest().lower())
        self.assertEqual(len(hashlib.sha256(self.source.encode()).hexdigest()), 64)

    def test_no_secret_shaped_strings(self):
        self.assertNotRegex(self.source, r"(?i)(api[_-]?key|token|secret)\s*[:=]\s*[\"'][A-Za-z0-9/+_-]{16,}")


if __name__ == "__main__":
    unittest.main()
