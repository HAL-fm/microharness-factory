"""Ironclad direction: the environment may tighten a boundary and may never widen one."""

import os
import sys
import unittest
from unittest import mock

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from harness import core  # noqa: E402


class BoundaryDirectionTest(unittest.TestCase):
    def test_mutate_requires_the_build_field(self):
        with mock.patch.dict(os.environ, {"HARNESS_POLICY": "mutate"}):
            self.assertEqual(core._policy({}), "read_only",
                             "an environment variable widened a read-only agent to mutate")

    def test_the_build_field_is_honoured(self):
        self.assertEqual(core._policy({"policy": "mutate"}), "mutate")
        self.assertEqual(core._policy({}), "read_only")

    def test_the_environment_can_tighten_policy(self):
        with mock.patch.dict(os.environ, {"HARNESS_POLICY": "read_only"}):
            self.assertEqual(core._policy({"policy": "mutate"}), "read_only")

    def test_the_environment_cannot_widen_the_surface(self):
        with mock.patch.dict(os.environ, {"HARNESS_CAPABILITIES_ONLY": "1"}):
            got = core._surface({"tools": {"shell": True, "read_file": True}})
            self.assertFalse(got.get("shell"))
            self.assertFalse(got.get("read_file"))

    def test_the_default_surface_is_closed(self):
        with mock.patch.dict(os.environ, {}, clear=False):
            os.environ.pop("HARNESS_CAPABILITIES_ONLY", None)
            self.assertEqual(core._surface({}), {})


if __name__ == "__main__":
    unittest.main()
