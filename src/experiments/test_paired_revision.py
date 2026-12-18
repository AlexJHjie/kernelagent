"""Exercise the two-round analysis without contacting a reviewer."""
import csv
import hashlib
import json
import tempfile
import unittest
from pathlib import Path
from statistics import mean

from .analysis.paired_revision import report, selections
from .analysis.sota import METRICS


class PairedTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.ids = [str(i) * 40 for i in range(10)]
        self.plan = dict(round1=self.ids[:5], round2=self.ids, a1='a1', a2='a2', c1='c1', c2='c2')
        (self.root/'configs').mkdir()
        (self.root/'configs/reviewer.lock.json').write_text('{"request_profile":{"prompt_sha256":"P0"}}')
        (self.root/'total_cases.csv').write_text(
            f'case_ID,codex_experiment\n{self.ids[0]},"Pass/9.4(10,10,7,10,10)"\n')

    def save(self, name, i, score, patch=None):
        key = self.ids[i]
        folder = self.root / 'experiments' / name / 'cases' / key
        folder.mkdir(parents=True)
        task = dict(case_id=key, target_commit='same', crash_report='same', repro_syz=None)
        (folder/'input.json').write_text(json.dumps(task))
        (folder/'upstream.json').write_text('["reference"]')
        patch = (patch or name).encode()
        digest = hashlib.sha256(patch).hexdigest()
        result = dict(**task, generated=True, patch_sha256=digest, turns=2, seconds=3, usage={'total': 7},
                      refinement=dict(input_sha256=hashlib.sha256(b'batch').hexdigest()), termination='finish')
        (folder/'candidate.patch').write_bytes(patch)
        (folder/'result.json').write_text(json.dumps(result))
        review = dict(success=score is not None, patch_sha256=digest, prompt_sha256='P0', seconds=2)
        if score is None:
            review['error'] = 'insufficient_evidence'
        else:
            values = [score] * 5 if isinstance(score, int) else score
            review.update(scores=dict(zip(METRICS, values)), average=mean(values), reasons=dict.fromkeys(METRICS, 'ok'))
        (folder/'review-000001.json').write_text(json.dumps(review))
        return folder

    def results(self):
        out = self.root/'out'
        report(self.plan, out, self.root)
        with (out/'cases.csv').open(encoding='utf-8-sig') as stream:
            rows = {(r['phase'], r['case_id'], r['arm']): r for r in csv.DictReader(stream)}
        self.assertEqual(len(rows), 60)
        return rows, (out/'report.md').read_text()

    def test_plan(self):
        for fields in (dict(round1=[]), dict(round2=self.ids[:9]*2), dict(round1=self.ids[:4]+['a'*40]),
                       dict(round2=self.ids[:9]+self.ids[:1]), dict(c2='batch'), dict(rerun_c='false'),
                       dict(rerun_c=True, c2='c1'), dict(a2='c1')):
            with self.assertRaises(ValueError):
                list(selections(self.plan | fields))

    def test_unchanged_arm_can_extend_existing_id(self):
        self.plan['a2'] = 'a1'
        rows, _ = self.results()
        self.assertEqual(rows['Final', self.ids[0], 'A']['reused_round1'], 'True')
        self.assertEqual(rows['Final', self.ids[5], 'A']['reused_round1'], 'False')

    def test_rerun_without_cherry_picking_or_backfill(self):
        self.plan['rerun_c'] = True
        for i in (0, 1):
            self.save('batch', i, 7)
            self.save('a1', i, 8)
            self.save('c1', i, 10)
        self.save('c2', 0, 6)
        rows, _ = self.results()
        self.assertEqual(rows['Final', self.ids[0], 'A']['reused_round1'], 'True')
        self.assertEqual(rows['First round', self.ids[0], 'C']['average'], '10')
        self.assertEqual(rows['Final', self.ids[0], 'C']['average'], '6')
        self.assertEqual(rows['Final', self.ids[1], 'C']['status'], 'Missing')

    def test_paired_changes_and_same_patch(self):
        for i, scores in enumerate(((7, 9, 9), (9, 8, 7), (7, 8, 9), (7, 9, None))):
            for name, score in zip(('batch', 'a1', 'c1'), scores):
                self.save(name, i, score)
        self.save('batch', 5, 7)
        self.save('a2', 5, 9, patch='batch')
        self.save('c2', 5, 9)
        rows, text = self.results()
        self.assertEqual(rows['Final', self.ids[0], 'Codex']['strict'], 'False')
        self.assertEqual(rows['Final', self.ids[3], 'C']['status'], 'Insufficient evidence')
        a = rows['Final', self.ids[5], 'A']
        self.assertEqual((a['average'], a['raw_average'], a['score_source']), ('7', '9', 'batch'))
        self.assertIn('| H0 → C | 4/10 | 1 → 3 | 3 / 1 / +2 | 3 / 1 |', text)
        self.assertIn('| A → C | 4/10 | 1 → 3 | 2 / 0 / +2 | 1 / 1 |', text)
        self.assertIn('Both improved to strict pass (1) (0000000000)', text)
        self.assertIn('Only C improved to strict pass (2) (2222222222, 5555555555)', text)

    def test_input_and_patch_integrity(self):
        self.save('batch', 0, 9)
        folder = self.save('a1', 0, 7)
        (folder/'candidate.patch').write_bytes(b'changed')
        with self.assertRaisesRegex(ValueError, 'patch changed'):
            self.results()
        (folder/'upstream.json').write_text('["different"]')
        with self.assertRaisesRegex(ValueError, 'task mismatch'):
            self.results()
