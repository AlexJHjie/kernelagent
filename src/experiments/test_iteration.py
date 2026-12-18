"""Offline regression tests for the quick iteration workflow."""
import csv
import json
import tempfile
import unittest
from collections import Counter
from pathlib import Path
from unittest.mock import Mock

from agent.config import mechanisms, system_prompt
from agent.core import repair, TOOLS
from agent.model import Model
from .analysis.attribution import read_index
from .analysis.compare import compare, status
from .analysis.sota import METRICS, write
from .splits import SPLITS, QUOTAS, build, load_split


class BaselineTests(unittest.TestCase):
    def test_default_unchanged(self):
        self.assertEqual(mechanisms({}), ())
        self.assertEqual(system_prompt('x\n', ()), 'x\n')
        model = Mock()
        model.turn.return_value = ('done', [])
        result = repair(Mock(), model, 10, model.log)
        self.assertEqual(result['termination'], 'final_text')
        model.turn.assert_called_once_with(TOOLS)
        with self.assertRaises(ValueError):
            mechanisms({'mechanisms': ['other']})

    def test_explicit_refusal(self):
        model = Model({'api_type':'responses'},'test','example',Mock())
        model.request = Mock(return_value={'output':[{'type':'message','content':[{'type':'refusal'}]}]})
        with self.assertRaisesRegex(RuntimeError,'model_refusal'):
            model.turn([])


class IterationTests(unittest.TestCase):
    @unittest.skipUnless(Path('datasets').is_dir(), 'Local splits required')
    def test_split_reproducibility(self):
        with tempfile.TemporaryDirectory() as tmp:
            build(Path(tmp))
            for f in Path(tmp).iterdir():
                frozen = Path('datasets') / f.name
                if f.suffix == '.json':
                    # Compare the frozen IDs in order. Only the human-readable language changed.
                    old, new = (json.loads(path.read_text()) for path in (frozen, f))
                    self.assertEqual(old['seed'], new['seed'])
                    self.assertEqual(load_split(f.stem), load_split(f.stem, Path(tmp)))
                    self.assertTrue(all(r['reason'] and r['reason'].replace('·', '-').isascii()
                                        for r in new['cases']))
                else:
                    self.assertEqual(f.name, 'statistics.md')
                    def totals(path):
                        return [s for s in path.read_text().splitlines() if s.startswith('| ')][2:]
                    self.assertEqual(totals(frozen), totals(f))
        debug,dev,val,res = [set(load_split(s)) for s in SPLITS]
        self.assertEqual([len(s) for s in (debug,dev,val,res)],[5,20,50,209])
        self.assertTrue(debug < dev)
        self.assertEqual(len(dev|val|res),279)
        labels = read_index(Path('datasets/selection/h0_labels.csv'))
        cases = read_index(Path('datasets/selection/h0_cases.csv'))
        self.assertEqual(dev|val|res, cases.keys())
        self.assertTrue(all(cases[k]['Previously sampled']=='False' for k in val))
        counts = Counter(labels[k]['primary_label'] if k in labels else cases[k]['H0'] for k in dev)
        for group,size in QUOTAS.items():
            self.assertEqual(sum(counts[k] for k in group.split('/')),size)

    def test_pairing(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            keys = [str(i)*40 for i in range(6)]
            for name,values in [('base',[8,9,9,8,8,8]), ('trial',[9,8,9,7,None])]:
                data = root/name
                data.mkdir()
                (data/'summary.json').write_text(json.dumps(dict(total=len(values),threshold=9)))
                rows = [[k,True,v is not None,v,v==9,*([v]*5)] for k,v in zip(keys,values)]
                write(data/'summary.csv',['case_id','generated','reviewed','average','high_quality',*METRICS],rows)
            out = root/'out'
            compare(root/'base',root/'trial',out,keys)
            for key,count in [('improved',1),('regressed',1),('unchanged',2),('unscored',2)]:
                with (out/(key+'.csv')).open(encoding='utf-8-sig') as f:
                    self.assertEqual(len(list(csv.DictReader(f))),count)
            self.assertIn('Scored pairs numbered 4',(out/'report.md').read_text())
            (root/'result.json').write_text(json.dumps(dict(error='safety_filter')))
            self.assertEqual(status(dict(reviewed='', generated='False'),root)[0],'Refusal or safety filter')


class InputTests(unittest.TestCase):
    def test_saved_target_only(self):
        from .runner import read_case
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            case = dict(case_id='case1', crash_report='example', repro_syz=None,
                        target_commit='a'*40, source_repository='local')
            (root/'case1.json').write_text(json.dumps(case))
            frozen = root/'previous/cases/case1'
            frozen.mkdir(parents=True)
            old = dict(case, target_commit='b'*40, source_repository='other')
            (frozen/'input.json').write_text(json.dumps(old))
            (frozen/'upstream.json').write_text('[]')
            cfg = dict(output=tmp, dataset=tmp, inputs_from='previous')
            record = read_case(cfg,'case1')
            self.assertEqual(record,dict(case, target_commit='b'*40, upstream_links=[]))
            (frozen/'input.json').write_text(json.dumps(dict(old, crash_report='changed')))
            with self.assertRaisesRegex(ValueError,'mismatch'):
                read_case(cfg,'case1')

    def test_reject_different_revisions(self):
        with tempfile.TemporaryDirectory() as tmp:
            root, key = Path(tmp), 'a'*40
            for name in ('first','second'):
                run = root/name
                case = run/'cases'/key
                case.mkdir(parents=True)
                (case/'input.json').write_text(json.dumps(dict(target_commit=name)))
                (run/'summary.json').write_text(json.dumps(dict(total=1,threshold=9)))
                write(run/'summary.csv', ['case_id','reviewed'], [[key,False]])
            with self.assertRaisesRegex(ValueError,'target_commit'):
                compare(root/'first',root/'second',root/'out')

    def test_resume_and_reject_config_changes(self):
        import os
        from unittest.mock import patch
        from .__main__ import arguments, prepare
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            data = root/'data'
            data.mkdir()
            (data/'x.json').write_text('{}')
            prompt = root/'prompt.txt'
            prompt.write_text('base')
            cfg = dict(agent=dict(api_key_env='TEST_API_KEY',model='test',base_url='test'),
                       experiment={'version':'trial'}, reviewer={'api_key_env':'TEST_API_KEY'},
                       limits={'max_duration':1},prompt=str(prompt), dataset=str(data))
            args = arguments().parse_args(['run','trial','--case','x'])
            with patch.dict(os.environ,TEST_API_KEY='fake-value'),patch('experiments.__main__.check'):
                for _ in range(2):
                    self.assertEqual(prepare(args,cfg,root/'trial'),['x'])
                self.assertEqual((root/'trial/system.txt').read_text(), 'base')
                cfg['agent']['model'] = 'changed'
                with self.assertRaisesRegex(ValueError,'configuration changed'):
                    prepare(args,cfg,root/'trial')

    def test_patch_integrity(self):
        import hashlib
        from .analysis.compare import check_patch
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            self.assertIsNone(check_patch(folder))
            (folder/'candidate.patch').write_bytes(b'original')
            digest = hashlib.sha256(b'original').hexdigest()
            for name in ('result.json','review-000001.json'):
                (folder/name).write_text(json.dumps(dict(patch_sha256=digest)))
            self.assertEqual(check_patch(folder),digest)
            (folder/'candidate.patch').write_bytes(b'changed')
            with self.assertRaisesRegex(ValueError,'patch changed'):
                check_patch(folder)

    def test_same_patch_score_drift(self):
        import hashlib
        with tempfile.TemporaryDirectory() as tmp:
            root, key = Path(tmp), 'a'*40
            for name, score in [('first',8),('second',9)]:
                run = root/name
                case = run/'cases'/key
                case.mkdir(parents=True)
                (case/'candidate.patch').write_bytes(b'same')
                (case/'result.json').write_text(json.dumps(dict(patch_sha256=hashlib.sha256(b'same').hexdigest())))
                (run/'summary.json').write_text(json.dumps(dict(total=1,threshold=9)))
                write(run/'summary.csv', ['case_id','generated','reviewed','average','high_quality',*METRICS],
                      [[key,True,True,score,score==9,*([score]*5)]])
            compare(root/'first',root/'second',root/'out')
            text = (root/'out/report.md').read_text()
            self.assertIn('1 still had different mean scores',text)
            self.assertIn('All | Repair completeness | 1 | 1 | +1.000 | +0.000',text)
