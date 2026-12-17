"""A receipt that cannot detect tampering is not a receipt.

Signs a throwaway statement with a throwaway key, proves it verifies, then changes one field and
proves verification fails. No image and no network: this is about the signature, not the content.
"""

import json
import os
import sys
import tempfile
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from factory import attest  # noqa: E402


class ReceiptTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.key = os.path.join(self.tmp, "attest_ed25519")
        attest.ensure_key(self.key)
        self.path = os.path.join(self.tmp, "receipt.json")
        self.statement = {"schema": 1, "name": "test",
                          "content": {"files": 3, "manifest_sha256": "a" * 64}}
        with open(self.path, "w") as handle:
            json.dump(self.statement, handle, indent=2)

    def test_valid_signature_verifies(self):
        signature = attest.sign(self.path, self.key)
        ok, note = attest.verify(self.path, signature, self.key)
        self.assertTrue(ok, note)

    def test_changed_field_fails_verification(self):
        signature = attest.sign(self.path, self.key)
        with open(self.path) as handle:
            data = json.load(handle)
        data["content"]["manifest_sha256"] = "b" * 64
        with open(self.path, "w") as handle:
            json.dump(data, handle, indent=2)
        ok, note = attest.verify(self.path, signature, self.key)
        self.assertFalse(ok, note)

    def test_wrong_key_fails_verification(self):
        signature = attest.sign(self.path, self.key)
        other = os.path.join(self.tmp, "other_ed25519")
        attest.ensure_key(other)
        ok, note = attest.verify(self.path, signature, other)
        self.assertFalse(ok, note)

    def test_key_is_not_world_readable(self):
        mode = os.stat(self.key).st_mode & 0o777
        self.assertEqual(mode & 0o077, 0, "private key must not be group/world readable")


if __name__ == "__main__":
    unittest.main()
