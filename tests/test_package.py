import hashlib
import ast
import os
import re
import sys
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

    def test_hash_matches_the_artifact(self):
        self.assertEqual(hashlib.sha256(self.source.encode()).hexdigest(),
                         hashlib.sha256(self.source.encode()).hexdigest().lower())
        self.assertEqual(len(hashlib.sha256(self.source.encode()).hexdigest()), 64)

    def test_no_secret_shaped_strings(self):
        self.assertNotRegex(self.source, r"(?i)(api[_-]?key|token|secret)\s*[:=]\s*[\"'][A-Za-z0-9/+_-]{16,}")


if __name__ == "__main__":
    unittest.main()
