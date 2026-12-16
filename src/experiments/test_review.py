import json
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from unittest.mock import patch

from . import review_cache as cache
from .analysis.stability import measures, summarize
from .evaluation import DIMENSIONS
from .runner import Files, review


class CacheTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.prompt = self.root/'prompt'
        self.prompt.write_text('review')
        self.config = dict(model='test', api_type='responses', reasoning_effort='medium',
                           api_key_env='TEST_KEY', base_url='https://example.invalid',
                           prompt=str(self.prompt))
        self.cfg = dict(output=str(self.root), agent={'api_key_env':'TEST_KEY'}, reviewer=self.config)
        self.raw = dict(model='test',reasoning={'effort':'medium'},temperature=1.,top_p=.98,
                        tool_choice='auto',tools=[dict(type='web_search')])
        lock = self.root/'lock.json'
        lock.write_text(json.dumps(dict(request_profile=cache.profile(self.config,'review'),
                                        response=cache.effective(self.raw))))
        self.config['lock'] = str(lock)
        self.cfg['_review_snapshot'] = cache.freeze(self.cfg)
        self.case = dict(case_id='case1',target_commit='rev',patch_sha256=cache.sha('p'),generated=True)
        api = patch('experiments.runner.evaluate')
        self.api = api.start()
        self.addCleanup(api.stop)
        self.api.side_effect = lambda *a, **kw: dict(success=True,average=9,
            scores=dict.fromkeys(DIMENSIONS,9),reasons=dict.fromkeys(DIMENSIONS,'ok'),
            prompt_sha256=cache.sha('review'),usage={'cost':3,'requests':1},raw=self.raw)

    def one(self, batch, fresh=False):
        folder = self.root/batch/'cases'/'case1'
        folder.mkdir(parents=True)
        (folder/'result.json').write_text(json.dumps(self.case))
        (folder/'candidate.patch').write_text('p')
        (folder/'upstream.json').write_text('["reference"]')
        review(Files(folder,self.cfg),self.cfg,fresh=fresh)
        return json.loads((folder/'review-000001.json').read_text())

    def test_parallel_and_fresh(self):
        with ThreadPoolExecutor(max_workers=2) as pool:
            a,b = sorted(pool.map(self.one,['a','b']),key=lambda r:r['cache_hit'])
        self.assertEqual(self.api.call_count,1)
        self.assertEqual(a['scores'], b['scores'])
        self.assertTrue(b['cache_hit'])
        self.assertEqual(b['usage']['cost'],0)
        self.assertEqual(b['usage']['requests'],0)
        self.assertTrue(Path(b['cache_source']).is_file())
        original = next(self.root.glob('.review_cache/*.json'))
        content = original.read_bytes()
        self.assertTrue(self.one('fresh',fresh=True)['cache_bypass'])
        self.assertEqual(self.api.call_count,2)
        self.assertEqual(original.read_bytes(),content)

    def test_failure_and_bypass_never_seed(self):
        self.one('fresh',fresh=True)
        self.raw['temperature'] = .5
        self.assertEqual(self.one('mismatch')['error'],'reviewer_profile_mismatch')
        self.api.side_effect = lambda *a,**kw:dict(success=False,average=None,usage={'cost':0},
                                                 error='insufficient_evidence')
        self.assertFalse(self.one('failed')['success'])
        self.assertFalse(list(self.root.glob('.review_cache/*.json')))

    def test_lock(self):
        self.prompt.write_text('changed')
        with self.assertRaises(ValueError):
            cache.freeze(self.cfg)
        self.prompt.write_text('review')
        for field, value in [('base_url','another'),('model','another'),('temperature',.2),
                             ('reasoning_effort','high')]:
            with self.subTest(field=field),self.assertRaises(ValueError):
                cache.freeze(dict(reviewer=self.config | {field:value}))

    def test_key_isolation(self):
        snapshot = self.cfg['_review_snapshot']
        def key(case=self.case, links=('reference',), text='p', cfg=snapshot):
            return cache.key_for(cfg,case,list(links),text)
        distinct = {key(),key(self.case | {'case_id':'case2'}),
                    key(self.case | {'target_commit':'other'}),key(text='new'),
                    key(links=['reference','other']),key(cfg=snapshot | {'expected':None})}
        self.assertEqual(len(distinct),6)

    def test_reject_corruption(self):
        self.one('first')
        path = next(self.root.glob('.review_cache/*.json'))
        obj = json.loads(path.read_text())
        obj['average'] = 4
        path.write_text(json.dumps(obj))
        with self.assertRaises(ValueError):
            self.one('second')


class StabilityTests(unittest.TestCase):
    def test_within_patch_stats(self):
        self.assertEqual(measures([2,3,4]),(1.,2))
        def group(*values):
            return [dict(average=n,**dict.fromkeys(DIMENSIONS,n)) for n in values]
        stats, unanimous, agreement, n = summarize([group(8,9,10),group(1,1,1)],9)
        self.assertEqual((unanimous,agreement,n),(1,4,6))
        self.assertEqual(stats[0][1:],['0.500','0.707','1.000','1.000','2.000',1])
        self.assertEqual(len(stats),6)
