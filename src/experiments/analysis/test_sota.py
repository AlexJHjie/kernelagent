import unittest

from .sota import FAIL, MISSING, PARTIAL, PASS, parse, summary


class ReviewTest(unittest.TestCase):
    def test_denominators(self):
        rows = [parse(v) for v in (
            '-', '不计算（9、9、证据不足、9、9）', '8.8（8、9、9、9、9）',
            '成功/9.2（10、10、10、10、6）', '成功/9.0（10、9、9、9、8）',
            '成功/9.0（9、9、9、9、9）')]
        self.assertEqual([r[0] for r in rows], [MISSING, PARTIAL, FAIL, PASS, PASS, PASS])
        self.assertEqual(summary(rows)[:9], [6, 1, 1, 4, 3, '75.0%', '50.0%', '25.0%', '9.00'])
        self.assertEqual(summary(rows[:2])[5], '—')

    def test_reject_bad_scores(self):
        for value in ['9.0（9、9、9、9、9）', '成功/9.0（9、9、9、9、8）',
                      '8.8（11、9、9、9、6）', '8.0（8、8、8、8）']:
            with self.subTest(value=value), self.assertRaises(ValueError):
                parse(value)
