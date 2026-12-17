import json
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from adapters import registry  # noqa: E402
from adapters.iam.linux import LinuxIam  # noqa: E402
from harness import tools  # noqa: E402


class RegistryTest(unittest.TestCase):
    def test_unknown_permutation_falls_back_loudly(self):
        adapter, note = registry.select("azure")
        self.assertEqual(adapter.name, "linux")
        self.assertIn("unknown permutation", note)

    def test_declared_permutations_are_complete(self):
        inventory = {row["permutation"]: row for row in registry.inventory()}
        self.assertEqual(sorted(inventory), ["aws", "gcp", "keycloak", "linux"])
        for row in inventory.values():
            self.assertTrue(row["capabilities"], row["permutation"])

    def test_unpinned_binary_keeps_a_permutation_dark(self):
        aws = registry.PERMUTATIONS["aws"]()
        usable, reason = aws.probe()
        self.assertFalse(usable)
        self.assertTrue("aws" in reason, reason)

    def test_keycloak_needs_environment(self):
        saved = {k: os.environ.pop(k, None) for k in ("KC_URL", "KC_REALM", "KC_TOKEN")}
        try:
            usable, reason = registry.PERMUTATIONS["keycloak"]().probe()
            self.assertFalse(usable)
            self.assertIn("missing environment", reason)
        finally:
            for key, value in saved.items():
                if value is not None:
                    os.environ[key] = value


class LinuxIamTest(unittest.TestCase):
    def setUp(self):
        self.adapter = LinuxIam()

    def payload(self, capability, args=None):
        return json.loads(self.adapter.call(capability, args or {}))

    def test_every_declared_capability_answers(self):
        for capability in self.adapter.capabilities():
            payload = self.payload(capability["name"],
                                   {"user": os.environ.get("USER", "root")})
            self.assertNotIn("unknown capability", json.dumps(payload))

    def test_whoami_is_this_process(self):
        payload = self.payload("iam.whoami")
        self.assertEqual(payload["uid"], os.getuid())
        self.assertIn("groups", payload)

    def test_principals_filter_by_uid(self):
        payload = self.payload("iam.list_principals", {"min_uid": 0})
        self.assertGreater(payload["count"], 0)
        self.assertTrue(all(a["uid"] >= 0 for a in payload["accounts"]))

    def test_unknown_user_is_reported_not_guessed(self):
        payload = self.payload("iam.describe_access", {"user": "definitely-not-a-real-user"})
        self.assertIn("no such local account", payload["error"])

    def test_absent_and_unreadable_are_different_findings(self):
        payload = self.payload("iam.list_privileged")
        self.assertIn("sudoers_files_missing", payload)
        self.assertIn("unreadable", payload)

    def test_uid_zero_counts_as_privileged(self):
        payload = self.payload("iam.list_privileged")
        self.assertIn("uid_zero_accounts", payload)
        if os.getuid() == 0:
            self.assertTrue(payload["uid_zero_accounts"])

    def test_read_only_policy_blocks_mutation(self):
        # The surface is opted in here so this test measures the policy layer, not the surface:
        # with the default surface, "refused" would fire for the wrong reason.
        result = tools.execute("shell", {"cmd": "rm -rf /tmp/nope"}, self.adapter, "read_only",
                               {"shell": True})
        self.assertTrue(result.startswith("refused:"), result)
        self.assertIn("mutating", result)

    def test_read_only_policy_allows_inspection(self):
        result = tools.execute("shell", {"cmd": "printf ok"}, self.adapter, "read_only",
                               {"shell": True})
        self.assertIn("exit 0", result)

    def test_capability_name_is_model_safe(self):
        names = [t["name"] for t in tools.build(self.adapter, "read_only")]
        self.assertIn("iam_list_principals", names)
        self.assertTrue(all("." not in name for name in names))

    def test_unknown_tool_lists_alternatives(self):
        result = tools.execute("iam_drop_table", {}, self.adapter)
        self.assertIn("unknown tool", result)
        self.assertIn("iam_whoami", result)


if __name__ == "__main__":
    unittest.main()
