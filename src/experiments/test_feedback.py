import unittest
from unittest.mock import Mock, patch

from agent import feedback
from agent.config import mechanisms
from agent.model import Model


class FeedbackTests(unittest.TestCase):
    def test_revision_mode(self):
        self.assertEqual(mechanisms({'mechanisms':['plain_revision']}), ('plain_revision',))
        with self.assertRaises(ValueError):
            mechanisms({'mechanisms':['plain_revision', 'plain_revision']})

    def run_arm(self, edit=''):
        model = Model(dict(api_type='responses',model='test'),'repair','task',Mock())
        model.history.extend([dict(role='assistant',content='private'),dict(role='user',content='context')])
        seen = []
        def turn(client,tools):
            seen.append((client.system,list(client.history)))
            client.usage.update(input=7,output=3)
            name = tools[0]['name']
            args = (dict(decision='keep',evidence='e',uncertainty='') if name=='assessment'
                    else dict(reason='ok',patch=edit))
            return '', [('id',name,args)]
        ws = Mock()
        ws.export.return_value = ('draft',dict(files=['demo']))
        record = {}
        with patch.object(Model,'turn',turn):
            feedback.revise(ws,model,record,'draft')
        self.assertEqual(record['assessment_tokens'],10)
        self.assertEqual(model.stats()['total'],20)
        self.assertEqual(len(seen),2)
        return seen,record,ws

    def test_keep_draft(self):
        seen, record, ws = self.run_arm()
        self.assertIn('private', str(seen[0]))
        self.assertEqual(record['revision_status'], 'keep')
        ws.apply_patch.assert_not_called()

    def test_scope(self):
        with patch.object(feedback,'normalize',return_value=(b'', ['unrelated'])):
            _,record,ws = self.run_arm('edit')
        ws.apply_patch.assert_not_called()
        self.assertEqual(record['revision_status'],'apply_failed')
        with patch.object(feedback,'normalize',return_value=(b'', ['demo'])):
            _,record,ws = self.run_arm('edit')
        ws.apply_patch.assert_called_once()
        self.assertEqual(record['revision_status'],'applied')
