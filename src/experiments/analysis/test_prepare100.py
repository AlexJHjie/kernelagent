import unittest

from .prepare100 import choose
from .sota import FAIL, PASS


class CohortSelection(unittest.TestCase):
    def test_eligibility_priorities_and_deduplication(self):
        scores = {'old': (FAIL, (2, 2, 2, 2, 2)), 'passed': (PASS, (9,) * 5),
                  'low': (FAIL, (9, 9, 7, 9, 9)), 'other': (FAIL, (9, 7, 9, 9, 9)),
                  'near': (FAIL, (9, 9, 9, 9, 8)), 'repeat': (FAIL, (8,) * 5)}
        codex = {k: FAIL for k in scores}
        codex['near'] = PASS
        fixes = {k: [k] for k in scores}
        fixes['repeat'].append('low')
        picked, skipped = choose(scores, codex, fixes, {'old'})
        self.assertEqual(picked, ['low', 'other', 'near'])
        self.assertEqual(set(skipped), {'repeat'})

    def test_cap_and_stable_tie_breaking(self):
        keys = [f'{i:040x}' for i in reversed(range(101))]
        picked, skipped = choose({k: (FAIL, (8,) * 5) for k in keys}, {k: FAIL for k in keys},
                                 {k: [k] for k in keys}, set())
        self.assertEqual(picked, sorted(keys)[:100])
        self.assertEqual(set(skipped), {keys[0]})
