import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from harness import protocol  # noqa: E402


class ProtocolTest(unittest.TestCase):
    def test_container_shape(self):
        items = [[{"type": "text", "text": "hello probe"}],
                 [{"type": "text", "text": "second turn"}]]
        messages = protocol.normalize(items)
        self.assertEqual([m["role"] for m in messages], ["user", "user"])
        self.assertEqual(messages[1]["content"], "second turn")

    def test_blocks_are_joined_and_binaries_are_marked(self):
        items = [[{"type": "text", "text": "a"},
                  {"type": "image", "data": "x"},
                  {"type": "text", "text": "b"}]]
        content = protocol.normalize(items)[0]["content"]
        self.assertIn("a", content)
        self.assertIn("b", content)
        self.assertIn("image block omitted", content)

    def test_latest_user_text_skips_empty(self):
        items = [[{"type": "text", "text": "first"}], [{"type": "text", "text": "  "}]]
        self.assertEqual(protocol.latest_user_text(items), "first")

    def test_empty_input(self):
        self.assertEqual(protocol.normalize([]), [])
        self.assertEqual(protocol.latest_user_text(None), "")

    def test_reply_shape(self):
        self.assertEqual(protocol.reply("x"), [{"type": "assistant_text_content", "text": "x"}])


if __name__ == "__main__":
    unittest.main()
