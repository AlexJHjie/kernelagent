import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock

from agent import refinement
from agent.config import mechanisms, system_prompt
from .runner import read_draft


class RefinementTests(unittest.TestCase):
    def test_standalone(self):
        self.assertEqual(mechanisms({'mechanisms':['plain_revision']}), ('plain_revision',))
        prompt = system_prompt('base', ('plain_revision',))
        self.assertIn('Assess your own draft',prompt)
        with self.assertRaises(ValueError):
            mechanisms({'mechanisms':['unknown','plain_revision']})

    def test_round_trip_and_context(self):
        ws, model = Mock(), Mock()
        model.history = []
        ws.export.return_value = ('other',{})
        with self.assertRaises(ValueError):
            refinement.prepare(ws,model,'plain_revision','draft')
        self.assertFalse(model.history)
        ws.export.return_value = ('draft',{})
        ws.diff.return_value = dict(stdout='context',exit_code=0,truncated=False)
        record = refinement.prepare(ws,model,'plain_revision','draft')
        self.assertEqual(record['input_sha256'],refinement.digest('draft'))
        context = model.history[-1]['content']
        self.assertIn('context',context)
        self.assertEqual(record['evidence_sha256'],refinement.digest(context))

    def test_reject_stale_draft(self):
        with tempfile.TemporaryDirectory() as tmp:
            directory = Path(tmp)/'base/cases/test'
            directory.mkdir(parents=True)
            case = dict(case_id='test',target_commit='abc')
            cfg = dict(output=tmp,inputs_from='base')
            record = dict(case,generated=True,patch_sha256=refinement.digest('draft'))
            (directory/'result.json').write_text(json.dumps(record))
            (directory/'candidate.patch').write_text('draft')
            self.assertEqual(read_draft(cfg,case),'draft')
            with self.assertRaises(ValueError):
                read_draft(cfg,dict(case,target_commit='other'))
            (directory/'candidate.patch').write_text('changed')
            with self.assertRaises(ValueError):
                read_draft(cfg,case)
