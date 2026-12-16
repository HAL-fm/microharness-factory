"""The gate that makes the distribution argument true: nothing outside the standard library.

Parses every module we ship and fails on any import that is not stdlib or our own packages.
This is what lets the artifact be a single text file with no resolver behind it.
"""

import ast
import os
import sys
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PACKAGES = ("harness", "adapters", "bundles", "factory")
STDLIB = set(getattr(sys, "stdlib_module_names", set()))


def modules():
    for folder in ("harness", "adapters", "bundles", "factory"):
        for base, _, files in os.walk(os.path.join(ROOT, folder)):
            if "dist" in base:
                continue
            for name in files:
                if name.endswith(".py"):
                    yield os.path.join(base, name)


class SupplyChainTest(unittest.TestCase):
    def test_only_standard_library_and_our_own_packages(self):
        offenders = []
        for path in modules():
            with open(path) as handle:
                tree = ast.parse(handle.read(), path)
            for node in ast.walk(tree):
                if isinstance(node, ast.Import):
                    names = [alias.name for alias in node.names]
                elif isinstance(node, ast.ImportFrom):
                    names = [node.module or ""]
                else:
                    continue
                for name in names:
                    root = name.split(".")[0]
                    if root and root not in STDLIB and root not in PACKAGES:
                        offenders.append("%s imports %s" % (os.path.relpath(path, ROOT), name))
        self.assertEqual(offenders, [], "third-party imports:\n" + "\n".join(offenders))

    def test_every_module_we_ship_parses(self):
        for path in modules():
            with open(path) as handle:
                ast.parse(handle.read(), path)


if __name__ == "__main__":
    unittest.main()
