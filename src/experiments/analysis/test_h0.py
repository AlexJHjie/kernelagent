import csv
import tempfile
import unittest
from pathlib import Path

from .h0 import DATA, compare


class BatchRegression(unittest.TestCase):
    @unittest.skipUnless((DATA.parent/'experiments/batch/summary.csv').exists()
                         and (DATA.parent.parent/'total_cases.csv').exists(), 'Local batch required')
    def test_matched_sets(self):
        with tempfile.TemporaryDirectory() as folder:
            out = Path(folder)
            compare(DATA.parent/'experiments/batch', DATA.parent.parent/'total_cases.csv', out)
            with (out/'h0_cases.csv').open(encoding='utf-8-sig') as f:
                rows = list(csv.DictReader(f))
            self.assertEqual(len(rows), 279)
            self.assertEqual(sum(r['H0'] == 'Pass' for r in rows), 139)
            shared = [r for r in rows if r['Four-system overlap'] == 'True']
            self.assertEqual(len(shared), 164)
            self.assertEqual(sum(r['H0'] == 'Pass' for r in shared), 85)
            self.assertIn('-1.3 percentage points', (out/'h0_report.md').read_text())
