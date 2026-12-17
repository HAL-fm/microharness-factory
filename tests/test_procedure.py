import json
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import harness.procedure as procedure  # noqa: E402


class ProcedureTest(unittest.TestCase):
    def setUp(self):
        self.saved = (getattr(procedure, "AGENT", None), getattr(procedure, "PROCEDURE", None))

    def tearDown(self):
        for name, value in zip(("AGENT", "PROCEDURE"), self.saved):
            if value is None:
                continue
            setattr(procedure, name, value)

    def reply_text(self, script, agent=None):
        procedure.PROCEDURE = script
        procedure.AGENT = agent or {"name": "t", "wall_seconds": 10}
        items = procedure.run_procedure([])
        self.assertEqual(len(items), 1)
        self.assertEqual(items[0]["type"], "assistant_text_content")
        return items[0]["text"]

    def usage(self, text):
        return json.loads(text.split("--- usage: ", 1)[1].rsplit(" ---", 1)[0])

    def test_success_carries_output_and_usage(self):
        text = self.reply_text("echo hello from the procedure\n")
        self.assertIn("hello from the procedure", text)
        usage = self.usage(text)
        self.assertEqual(usage["exit_code"], 0)
        self.assertEqual(usage["tokens"], 0)      # a procedure cannot spend tokens
        self.assertEqual(usage["steps"], 0)
        self.assertIsNone(usage["exhausted"])

    def test_failure_reports_the_exit_code_not_success(self):
        text = self.reply_text("echo about to fail\nexit 3\n")
        self.assertIn("failed with exit 3", text)
        self.assertEqual(self.usage(text)["exit_code"], 3)

    def test_stdout_is_kept_on_failure(self):
        text = self.reply_text("printf 'partial findings\\n'; exit 2\n")
        self.assertIn("partial findings", text)

    def test_unpinned_bundle_refuses_before_running(self):
        text = self.reply_text("touch /tmp/should-not-exist\n", {"name": "t",
                                                                 "requires": ["aws-cli"]})
        self.assertIn("refused before running", text)
        self.assertFalse(os.path.exists("/tmp/should-not-exist"))

    def test_empty_procedure_is_refused(self):
        text = self.reply_text("   \n")
        self.assertIn("no procedure embedded", text)

    def test_missing_procedure_global_does_not_explode(self):
        if hasattr(procedure, "PROCEDURE"):
            del procedure.PROCEDURE
        items = procedure.run_procedure([])
        self.assertEqual(items[0]["type"], "assistant_text_content")


if __name__ == "__main__":
    unittest.main()
