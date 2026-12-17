"""Two supply-chain facts that are cheap to regress, so they are tested.

1. An agent definition may not carry `requirements`. The python-agent runtime pip-installs
   them at registration, from the network, inside the container (measured: `six 1.17.0` on
   the vendor image). That is arbitrary code execution at registration.
2. The packed bundle must not contain one either, since the packager is the only thing that
   writes the template.
"""

import json
import os
import shutil
import sys
import tempfile
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from factory import package  # noqa: E402


class RequirementsGateTest(unittest.TestCase):
    def test_requirements_are_refused_at_pack_time(self):
        source = os.path.join(ROOT, "agents", "iam-service")
        with tempfile.TemporaryDirectory() as scratch:
            target = os.path.join(scratch, "agent-with-requirements")
            shutil.copytree(source, target, ignore=shutil.ignore_patterns("dist"))
            path = os.path.join(target, "agent.json")
            with open(path) as handle:
                data = json.load(handle)
            data["requirements"] = {"six": {"operator": ">=", "version": "1.0"}}
            with open(path, "w") as handle:
                json.dump(data, handle)
            with self.assertRaises(SystemExit) as raised:
                package.pack(target)
            self.assertIn("requirements are not allowed", str(raised.exception))

    def test_shipped_agents_carry_no_requirements(self):
        for name in os.listdir(os.path.join(ROOT, "agents")):
            with open(os.path.join(ROOT, "agents", name, "agent.json")) as handle:
                self.assertNotIn("requirements", json.load(handle), name)


if __name__ == "__main__":
    unittest.main()
