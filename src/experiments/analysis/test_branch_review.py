import unittest

from .branch_review import CONDITION, END, JUMP, PUT, START, compare


def example(*lines):
    return '\n'.join((START+'void)', '{', *lines, '', PUT, '}', END))


class BranchReviewTests(unittest.TestCase):
    h0 = example(CONDITION, '\t'+JUMP)

    def test_b4_inserted_statement_displaces_jump(self):
        for indent in ('\t', '    '):
            changed = example(CONDITION, indent+PUT, indent+JUMP)
            self.assertEqual(compare(self.h0, changed), 'unguarded_jump')

    def test_d4_braces_and_unchanged_are_distinct(self):
        changed = example(CONDITION+' {', '\t'+PUT, '\t'+JUMP, '}')
        self.assertEqual(compare(self.h0, changed), 'braced')
        self.assertEqual(compare(self.h0, self.h0), 'original')

    def test_no_inference_for_unrelated_edits_or_ambiguous_guard(self):
        self.assertEqual(compare(self.h0, example(CONDITION, 'other();', JUMP)), 'unclassified')
        with self.assertRaises(ValueError):
            compare(self.h0, example(CONDITION, JUMP, CONDITION, PUT, JUMP))
