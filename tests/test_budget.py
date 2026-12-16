import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from harness.budget import Budget  # noqa: E402


class BudgetTest(unittest.TestCase):
    def test_step_limit(self):
        budget = Budget(steps=2)
        self.assertTrue(budget.take_step())
        self.assertTrue(budget.take_step())
        self.assertFalse(budget.take_step())
        self.assertEqual(budget.exhausted, "steps")
        self.assertEqual(budget.usage()["steps"], 2)

    def test_tool_call_limit(self):
        budget = Budget(tool_calls=1)
        self.assertTrue(budget.take_tool_call())
        self.assertFalse(budget.take_tool_call())
        self.assertEqual(budget.exhausted, "tool_calls")

    def test_token_limit_is_inclusive_of_zero(self):
        budget = Budget(tokens=100)
        self.assertTrue(budget.add_tokens(99))
        self.assertFalse(budget.add_tokens(1))
        self.assertEqual(budget.exhausted, "tokens")

    def test_usage_payload_is_json_safe(self):
        budget = Budget(steps=1)
        budget.take_step()
        usage = budget.usage()
        self.assertEqual(sorted(usage), ["budget", "elapsed_s", "exhausted", "steps",
                                         "tokens", "tool_calls"])
        self.assertFalse(usage["exhausted"])

    def test_exhaustion_is_sticky(self):
        budget = Budget(steps=1)
        budget.take_step()
        budget.take_step()
        budget.take_tool_call()
        self.assertEqual(budget.exhausted, "steps")
        self.assertEqual(budget.tool_calls, 0)


if __name__ == "__main__":
    unittest.main()
