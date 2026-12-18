import hashlib
import tempfile
import unittest
from pathlib import Path

from .attribution import BATCH, DATA, NEAR, analyze, validate


class AttributionTest(unittest.TestCase):
    def test_stale_and_threshold(self):
        label = dict(case_ID='x', primary_label=NEAR, review_summary='Test',
                     review_sha256=hashlib.sha256(b'original').hexdigest())
        self.assertEqual(validate(label, [8]*5, b'original'), NEAR)
        with self.assertRaises(ValueError):
            validate(label, [8]*5, b'new')
        with self.assertRaises(ValueError):
            validate(label, [7]*5, b'original')

    @unittest.skipUnless((BATCH/'summary.csv').exists(), 'Local batch required')
    def test_split_labels_cannot_score_current_batch(self):
        index = DATA/'results/h0_cases.csv'
        selection = Path('datasets/selection/h0_labels.csv')
        with tempfile.TemporaryDirectory() as directory:
            with self.assertRaisesRegex(ValueError, 'do not match the review batch'):
                analyze(BATCH, index, Path(directory), selection)
