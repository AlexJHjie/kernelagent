"""Exercise frozen four-arm comparisons without model calls or a checkout."""
import csv
import json
import tempfile
import unittest
from hashlib import sha256
from pathlib import Path
from statistics import mean

from .four_way import C2, METRICS, read, report, selections, waiting


def save(path, data):
    path.write_text(json.dumps(data))


def digest(data):
    return sha256(data.encode()).hexdigest()


class FourWayTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.output = self.root / 'out'
        self.keys = [digest(str(i))[:40] for i in range(40)]
        self.runs = {a: a.lower() for a in 'ABCD'}
        self.plan = dict(pilot=self.keys[:6], new30=self.keys[:30], regression=self.keys[30:], runs=self.runs)
        (self.root / 'configs').mkdir()
        save(self.root / 'configs/reviewer.lock.json', {'request_profile': {'prompt_sha256': 'P0'}})
        (self.root / 'total_cases.csv').write_text(
            f'case_ID,codex_experiment\n{self.keys[0]},"Pass/9.4(10,10,7,10,10)"\n'
            f'{self.keys[1]},"N/A(10,Insufficient evidence,7,10,10)"\n')

    def record(self, arm, i, score, *, patch=None, strategy=None, selected=None, action='applied', run=None):
        name = run or self.runs.get(arm, arm)
        key = self.keys[i]
        folder = self.root / 'experiments' / name / 'cases' / key
        folder.mkdir(parents=True)
        task = dict(case_id=key, target_commit='target', crash_report='text', repro_syz=None)
        save(folder / 'input.json', task)
        save(folder / 'upstream.json', ['ref'])
        patch = patch or name
        (folder / 'candidate.patch').write_text(patch)
        data = dict(**task, generated=True, turns=2, termination='finish', seconds=3,
                    model='model', reasoning_effort='medium', patch_sha256=digest(patch),
                    usage=dict(requests=2, total=700, cost=.1))
        if name != 'batch':
            ref = dict(input_sha256=digest('batch'), common_evidence_sha256='context', mode=arm,
                       assessment={'decision': 'revise'}, revision_status=action)
            if arm in ('B', 'C', 'D'):
                sources = selected if selected is not None else {'B': [], 'C': ['x'], 'D': ['x', 'y']}[arm]
                ref['history'] = dict(strategy=strategy or {'B': 'source', 'C': 'single', 'D': 'combo'}[arm],
                                      selected=sources, observations=['a'], source_sha256='source', reason='why',
                                      status='abstain' if strategy == 'keep' else 'supported')
            data['refinement'] = ref
            save(folder / 'refinement.json', ref)
        save(folder / 'result.json', data)
        if score != 'pending':
            receipt = dict(success=score is not None, seconds=4, patch_sha256=digest(patch), prompt_sha256='P0',
                           usage=dict(requests=1, total=55, cost=None))
            if score is None:
                receipt.update(error='insufficient_evidence')
            else:
                scores = [score] * 5 if isinstance(score, int) else score
                receipt.update(average=mean(scores), scores=dict(zip(METRICS, scores)),
                               reasons=dict.fromkeys(METRICS, 'ok'))
            save(folder / 'review-000001.json', receipt)
        return folder

    def results(self, pilot=False):
        stats = report(self.plan, self.output, self.root, pilot=pilot)
        self.assertEqual(stats, read(self.output / 'summary.json'))
        with (self.output / 'cases.csv').open(encoding='utf-8-sig') as stream:
            rows = {(r['case_id'], r['arm']): r for r in csv.DictReader(stream)}
        self.assertEqual(len(rows), 36 if pilot else 220)
        return stats, rows, (self.output / 'report.md').read_text()

    def test_validate_frozen_ids(self):
        for override in [dict(new30=[]), dict(new30=self.keys[:29] + [self.keys[0]]),
                         dict(pilot=self.keys[25:31]), dict(regression=self.keys[29:39]),
                         dict(regression=self.keys[30:39] + ['incomplete']),
                         dict(runs={'A': 'a'}), dict(runs=self.runs | {'D': 'b'}),
                         dict(runs=self.runs | {'B': '../b'}), dict(regression_run='batch'),
                         dict(pilot_runs=self.runs | {'D': C2})]:
            with self.subTest(override=override), self.assertRaises(ValueError):
                selections(self.plan | override)

    def test_paired_and_complete_only(self):
        for i, values in enumerate([(6, 9, 7, 8, 9), (9, 9, 9, 9, 7), (7, 7, 9, 9, None),
                                    (7, 'pending', 8, 7, 9), (7, 8, 7, 8, [10, 10, 7, 10, 10])]):
            for arm, score in zip(('batch', 'A', 'B', 'C', 'D'), values):
                self.record(arm, i, score)
        stats, rows, text = self.results()
        group = stats['new30']
        self.assertEqual(len(group['complete_ids']), 3)
        pair = group['paired']['D-C']
        self.assertEqual((pair['pairs'], pair['gains'], pair['losses'], pair['net']), (4, 2, 1, 1))
        self.assertEqual((pair['crossed'], pair['dropped']), (1, 2))
        self.assertEqual(group['complete_pairs']['D-C']['net'], 0)
        self.assertEqual(group['paired']['C-B']['pairs'], 5)
        self.assertIn('| D-H0 | 4/30 | 1 → 2 | 2 / 1 / +1 | 2 / 1 |', text)
        self.assertEqual(rows[self.keys[0], 'Codex']['strict'], 'False')
        self.assertEqual(rows[self.keys[1], 'Codex']['status'], 'Insufficient evidence')
        self.assertEqual(rows[self.keys[2], 'D']['status'], 'Insufficient evidence')
        self.assertEqual(rows[self.keys[3], 'A']['status'], 'Pending review')
        self.assertEqual(rows[self.keys[4], 'D']['strict'], 'False')
        self.assertEqual(rows[self.keys[5], 'D']['status'], 'Missing')
        self.assertEqual(group['strategies']['combo']['D-C'], pair | {'total': 5})

    def test_pilot_not_backfilled_or_counted_twice(self):
        self.plan['pilot_runs'] = self.runs | {'D': 'd0'}
        self.record('batch', 0, 7)
        self.record('A', 0, 10)
        self.record('D', 0, 9, run='d0')
        pilot, _, text = self.results(True)
        self.assertEqual(pilot['pilot']['paired']['D-H0']['net'], 1)
        self.assertNotIn('Original 10 regression cases', text)
        stats, rows, _ = self.results()
        self.assertEqual(rows[self.keys[0], 'D']['status'], 'Missing')
        self.assertEqual(stats['new30']['usage']['A']['requests'], 2)
        self.assertEqual(stats['new30']['usage']['D']['records'], 0)

    def test_fallback_and_edit_diagnostics(self):
        states = [('single', ['x'], 'apply_failed'), ('source', [], 'keep'),
                  ('keep', [], 'abstain'), ('combo', ['x', 'y'], 'applied')]
        for i, (strategy, selected, action) in enumerate(states):
            self.record('batch', i, 7)
            self.record('D', i, 6, patch='batch' if i < 3 else 'different',
                        strategy=strategy, selected=selected, action=action)
        stats, rows, _ = self.results()
        row = rows[self.keys[0], 'D']
        self.assertTrue((self.root / row['patch_path']).is_file())
        self.assertTrue((self.root / row['review_path']).is_file())
        self.assertEqual((row['average'], row['raw_average'], row['score_source']), ('7', '6', 'batch'))
        self.assertEqual((row['reason'], row['observations'], row['selected']), ('why', 'a', 'x'))
        self.assertEqual(stats['new30']['outcomes']['D'],
                         {'Edit failed': 1, 'Model kept draft': 1, 'Policy kept draft': 1, 'Changed without gain': 1, 'Missing': 26})
        for label, *_ in states:
            self.assertEqual(stats['new30']['strategies'][label]['total'], 1)

    def test_retention_not_overstated_by_new_gains(self):
        self.plan['regression_run'] = 'd_old'
        for i in range(30, 40):
            self.record('batch', i, 7)
            self.record(C2, i, 9 if i < 38 else 7)
            if i != 31:
                self.record('D', i, 7 if i == 30 else 9, run='d_old')
        stats, _, text = self.results()
        self.assertEqual(stats['regression']['retention'], dict(previous=8, retained=6, lost=1, missing=1))
        self.assertEqual(stats['regression']['paired']['D-C2']['gains'], 2)
        self.assertEqual(stats['new30']['paired']['D-H0']['pairs'], 0)
        self.assertIn(f'Failed last round {self.keys[39][:10]}', text)

    def test_cache_and_waiting(self):
        self.record('batch', 0, 8)
        folder = self.record('A', 0, None)
        receipt = read(folder / 'review-000001.json')
        scores = dict.fromkeys(METRICS, 9)
        receipt.update(success=True, average=9, scores=scores, reasons=dict.fromkeys(METRICS, 'ok'), cache_hit=True,
                       seconds=.1, usage=dict(requests=0, total=0, cost=0))
        save(folder / 'review-000002.json', receipt)

        def event(second, name, attempt=1):
            return json.dumps(dict(time=f'2026-01-01T01:00:{second:02}+00:00', event=name, attempt=attempt)) + '\n'
        (folder / 'trajectory.jsonl').write_text(event(1, 'request') + event(2, 'request_error') +
                                                event(4, 'request') + event(6, 'response'))
        (folder / 'review.jsonl').write_text(event(1, 'request') + event(3, 'response') + event(5, 'cache_hit', 2)
                                             + event(6, 'request', 3))
        stats, rows, _ = self.results()
        usage = stats['new30']['usage']['A']
        self.assertEqual((usage['wait_seconds'], usage['review_wait_seconds']), (3, 2))
        self.assertEqual((usage['review_seconds'], usage['cache_hits'], usage['review_attempts']), (4.1, 1, 2))
        self.assertEqual((usage['review_requests'], usage['review_tokens'], usage['review_cost']), (1, 55, None))
        self.assertEqual(rows[self.keys[0], 'A']['average'], '9')
        self.assertIsNone(waiting(folder / 'trajectory.jsonl', 3))
        self.assertEqual(waiting(folder / 'missing', 0), 0)

    def test_history_alignment_and_uncapped_combinations(self):
        self.record('batch', 0, 7)
        self.record('B', 0, 7)
        self.record('C', 0, 7)
        folder = self.record('D', 0, 7)
        path = folder / 'result.json'
        data = read(path)
        data['refinement']['history']['selected'] = ['x', 'y', 'z']
        save(path, data)
        _, rows, _ = self.results()
        self.assertEqual(rows[self.keys[0], 'D']['selected'], 'x y z')
        for changes in [dict(selected=['y', 'x']), dict(selected=['x', 'x']),
                        dict(source_sha256='other'), dict(strategy='single')]:
            data = read(path)
            data['refinement']['history'].update(changes)
            save(path, data)
            with self.assertRaises(ValueError):
                self.results()
            data['refinement']['history'].update(selected=['x', 'y'], strategy='combo', source_sha256='source')
            save(path, data)

    def test_integrity(self):
        self.record('batch', 0, 7)
        folder = self.record('A', 0, 9)
        receipt = folder / 'review-000001.json'
        original = read(receipt)
        for change in [dict(prompt_sha256='other'), dict(average=10), dict(scores={})]:
            save(receipt, original | change)
            with self.assertRaisesRegex(ValueError, 'P0 receipt'):
                self.results()
        save(receipt, original)
        (folder / 'candidate.patch').write_text('different')
        with self.assertRaisesRegex(ValueError, 'patch changed'):
            self.results()
