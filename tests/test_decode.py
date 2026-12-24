import json
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from harness import decode  # noqa: E402


class RepairTest(unittest.TestCase):
    def test_arguments_that_are_already_json_are_left_alone(self):
        arguments, repair = decode.repair_arguments('{"path": "/etc/hosts", "limit": 5}')
        self.assertEqual(repair, "", "a clean decode must not be reported as a repair")
        self.assertEqual(arguments, {"path": "/etc/hosts", "limit": 5})

    def test_a_dict_passes_through(self):
        arguments, repair = decode.repair_arguments({"a": 1})
        self.assertEqual((arguments, repair), ({"a": 1}, ""))

    def test_empty_means_no_arguments_rather_than_a_failure(self):
        for nothing in ("", "   ", None):
            self.assertEqual(decode.repair_arguments(nothing), ({}, ""), repr(nothing))

    def test_a_fenced_block_is_unfenced(self):
        arguments, repair = decode.repair_arguments('```json\n{"path": "/tmp"}\n```')
        self.assertEqual(arguments, {"path": "/tmp"})
        self.assertEqual(repair, "unfenced")

    def test_an_object_inside_a_sentence_is_cut_out(self):
        arguments, repair = decode.repair_arguments('Sure, here it is: {"path": "/tmp"} — done.')
        self.assertEqual(arguments, {"path": "/tmp"})
        self.assertEqual(repair, "envelope cut")

    def test_a_trailing_comma_is_dropped(self):
        arguments, repair = decode.repair_arguments('{"path": "/tmp", "limit": 3,}')
        self.assertEqual(arguments, {"path": "/tmp", "limit": 3})
        self.assertEqual(repair, "trailing commas")

    def test_single_quotes_are_doubled(self):
        arguments, repair = decode.repair_arguments("{'path': '/tmp'}")
        self.assertEqual(arguments, {"path": "/tmp"})
        self.assertEqual(repair, "single quotes")

    def test_python_literals_become_json(self):
        arguments, repair = decode.repair_arguments('{"all": True, "dry": False, "x": None}')
        self.assertEqual(arguments, {"all": True, "dry": False, "x": None})
        self.assertEqual(repair, "python literals")

    def test_unreadable_arguments_keep_the_raw_shape(self):
        arguments, repair = decode.repair_arguments("definitely not json")
        self.assertEqual(repair, "unreadable")
        self.assertEqual(arguments, {"_raw": "definitely not json"})

    def test_json_that_is_not_an_object_is_not_accepted_as_arguments(self):
        arguments, repair = decode.repair_arguments("[1, 2, 3]")
        self.assertEqual(repair, "unreadable")
        self.assertIn("_raw", arguments)


class CutTest(unittest.TestCase):
    def test_a_repeated_paragraph_is_cut_to_its_first_copy(self):
        paragraph = ("The adapter probed cleanly and the identity records agree. " * 3).strip()
        text = paragraph + "\n\n" + (paragraph + "\n\n") * 6
        cut = decode.cut_repetition(text)
        self.assertLess(len(cut), len(text))
        self.assertEqual(cut.count(paragraph), 1, "one copy survives, the runaway does not")

    def test_short_text_is_never_touched(self):
        text = "stop stop stop"
        self.assertEqual(decode.cut_repetition(text), text)

    def test_a_long_answer_that_does_not_repeat_is_untouched(self):
        text = "".join("line %d of an ordinary report\n" % number for number in range(40))
        self.assertEqual(decode.cut_repetition(text), text)

    def test_a_runaway_tail_is_cut_on_the_smallest_period(self):
        # A repeated sentence, not a paragraph: the cut has to find the smallest period, or it
        # returns a paragraph-sized chunk of the runaway still repeating.
        sentence = "The adapter reported the same record again. "
        text = sentence * 12
        cut = decode.cut_repetition(text)
        self.assertEqual(cut, sentence.strip(), "one copy of the sentence survives")

    def test_a_long_run_of_one_glyph_is_data_and_is_left_alone(self):
        # A dashed rule, a line of underscores, a hex blob: it repeats hundreds of times and none
        # of that repetition is a model losing its thread. Cutting it would corrupt output.
        text = "a real finding. " * 20 + "-" * 400
        self.assertEqual(decode.cut_repetition(text), text)


class PackingTest(unittest.TestCase):
    def test_the_packer_ships_the_decoder(self):
        # The bundle is a flat concatenation of MODULES with our own imports stripped, so a module
        # that is not named here is not in the bundle — and the harness fails at import, in the
        # container, where it is expensive to find out.
        from factory import package

        self.assertIn("harness/decode.py", package.MODULES)


if __name__ == "__main__":
    unittest.main()
