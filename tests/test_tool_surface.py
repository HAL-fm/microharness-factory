"""The tool surface is a boundary, not a hint.

An agent owns an intent. If it was built capabilities-only, the primitives are not merely absent
from the list the model sees -- they are refused if a prompt produces the call anyway.
"""

import os
import sys
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from harness import tools  # noqa: E402


class FakeAdapter:
    name = "fake"

    def capabilities(self):
        return [{"name": "fake.ping", "description": "ping the thing"}]

    def call(self, name, args):
        return "pong"

    def probe(self):
        return True, "ok"

    def run(self, argv, timeout=30):
        return 0, "ok", ""


class ToolSurfaceTest(unittest.TestCase):
    def test_default_is_deny(self):
        names = [t["name"] for t in tools.build(FakeAdapter())]
        self.assertEqual(names, ["fake_ping"], "a tool nobody opted into was offered")

    def test_shell_needs_an_explicit_opt_in(self):
        names = [t["name"] for t in tools.build(FakeAdapter(), "read_only", {"shell": True})]
        self.assertIn("shell", names)
        self.assertNotIn("read_file", names)

    def test_write_file_still_needs_mutate_policy_on_top_of_the_opt_in(self):
        allow = {"write_file": True}
        readonly = [t["name"] for t in tools.build(FakeAdapter(), "read_only", allow)]
        mutate = [t["name"] for t in tools.build(FakeAdapter(), "mutate", allow)]
        self.assertNotIn("write_file", readonly)
        self.assertIn("write_file", mutate)

    def test_capabilities_only_leaves_just_the_intents(self):
        allow = {"shell": False, "read_file": False, "write_file": False}
        names = [t["name"] for t in tools.build(FakeAdapter(), "read_only", allow)]
        self.assertEqual(names, ["fake_ping"])

    def test_a_capabilities_only_agent_refuses_a_shell_call_it_never_offered(self):
        out = tools.execute("shell", {"cmd": "cat /etc/synapse/homeserver.yaml"},
                            FakeAdapter(), "read_only", {"shell": False})
        self.assertIn("refused", out)
        self.assertIn("capabilities-only", out)

    def test_file_reads_are_refused_too(self):
        out = tools.execute("read_file", {"path": "/etc/passwd"}, FakeAdapter(),
                            "read_only", {"read_file": False})
        self.assertIn("refused", out)

    def test_capabilities_still_answer(self):
        out = tools.execute("fake_ping", {}, FakeAdapter(), "read_only",
                            {"shell": False, "read_file": False})
        self.assertEqual(out, "pong")


if __name__ == "__main__":
    unittest.main()
