"""One repair conversation, with tool results returned to the same model."""
import json
import unittest
from pathlib import Path
from unittest.mock import Mock, call, create_autospec, patch

from agent import refinement, run
from agent.core import repair
from agent.model import Model
from agent.repair_plan import build_plan
from agent.workspace import Workspace


def finish():
    return ('end', 'finish', dict(generated=True, cause='missing guard', fix='check the caller',
                                  files=['caller.c'], uncertainties=''))


class FeedbackTests(unittest.TestCase):
    def setUp(self):
        self.model = Model(dict(api_type='responses', model='test'), 'repair', 'task', Mock())
        self.model.turn = Mock()
        self.ws = create_autospec(Workspace, instance=True)
        self.ws.apply_patch.return_value = {'edited': ['caller.c']}
        self.ws.diff.return_value = dict(stdout='source context', exit_code=0, truncated=False)

    def test_deliberate_finish_leaves_the_original_draft_in_place(self):
        self.ws.export.return_value = ('draft', dict(files=['callee.c']))
        self.model.turn.return_value = ('', [
            ('done', 'finish', dict(generated=True, cause='missing guard', fix='draft handles it',
                                    files=['callee.c'], uncertainties='')),
        ])
        with patch('agent.Workspace', return_value=self.ws):
            result, diff = run(self.model, Path('unused'), 'a' * 40, draft='draft',
                               mechanisms=('plain_anchored',), max_duration=10)
        self.assertEqual(result['termination'], 'finish')
        self.assertFalse(result['refinement']['changed'])
        self.assertEqual(diff, 'draft')
        self.ws.apply_patch.assert_called_once_with('draft')
        self.model.turn.assert_called_once()

    def test_empty_history_does_not_suppress_a_supported_edit(self):
        self.model.history.append(dict(role='assistant', content='earlier observation'))
        self.model.turn.side_effect = [
            ('', [('edit', 'apply_patch', dict(patch='caller change'))]),
            ('', [finish()]),
        ]
        self.ws.export.side_effect = [
            ('draft', dict(files=['callee.c'])),
            ('updated', dict(files=['callee.c', 'caller.c'])),
        ]
        with patch('agent.Workspace', return_value=self.ws), patch.object(
                refinement, '_plan', return_value=(build_plan(), dict(status='abstain', selected=[]))):
            result, diff = run(self.model, Path('unused'), 'a' * 40, draft='draft',
                               mechanisms=('combined_revision',), max_duration=10)
        self.assertEqual(diff, 'updated')
        self.assertEqual(self.ws.apply_patch.call_args_list, [call('draft'), call(patch='caller change')])
        self.assertEqual(result['termination'], 'finish')
        self.assertEqual((result['turns'], result['tool_calls'], result['tool_errors']), (2, 2, 0))
        self.assertTrue(result['refinement']['changed'])
        self.assertEqual(result['refinement']['selected_experiences'], [])
        self.assertEqual(self.model.history[1]['content'], 'earlier observation')
        self.assertIn('source context', self.model.history[2]['content'])
        self.assertEqual(self.model.turn.call_count, 2)
        for invocation in self.model.turn.call_args_list:
            self.assertEqual({t['name'] for t in invocation.args[0]}, {'exec', 'apply_patch', 'finish'})

    def test_failed_patch_returns_error_before_model_retries(self):
        self.ws.apply_patch.side_effect = [ValueError('test.c: ambiguous context'), {'edited': ['caller.c']}]
        seen = []
        requests = iter([('bad', 'apply_patch', {'patch': 'ambiguous'}),
                         ('retry', 'apply_patch', '{"patch":"anchored"}'), finish()])

        def respond(_tools):
            seen.append(list(self.model.history))
            return '', [next(requests)]

        self.model.turn.side_effect = respond
        result = repair(self.ws, self.model, 10, self.model.log)
        self.assertEqual(result['termination'], 'finish')
        self.assertEqual((result['tool_errors'], result['tool_calls']), (1, 3))
        self.assertEqual(self.ws.apply_patch.call_args_list, [call(patch='ambiguous'), call(patch='anchored')])
        self.assertEqual(seen[1][-1]['call_id'], 'bad')
        self.assertEqual(json.loads(seen[1][-1]['output']), {'error': 'test.c: ambiguous context'})
        self.assertEqual(seen[2][-1]['call_id'], 'retry')
        self.assertEqual(json.loads(seen[2][-1]['output']), {'edited': ['caller.c']})

    def test_bad_tool_arguments_return_errors_without_touching_workspace(self):
        self.model.turn.side_effect = [
            ('', [('bad_json', 'apply_patch', '{'), ('missing', 'apply_patch', {}),
                  ('wrong_tool', 'exec', {'patch': 'text'}),
                  ('bad_finish', 'finish', dict(generated=True))]),
            ('', [finish()]),
        ]
        result = repair(self.ws, self.model, 10, self.model.log)
        self.assertEqual(result['termination'], 'finish')
        self.assertEqual(result['tool_errors'], 4)
        replies = self.model.history[1:]
        self.assertEqual([r['call_id'] for r in replies], ['bad_json', 'missing', 'wrong_tool', 'bad_finish'])
        for reply in replies:
            self.assertTrue(json.loads(reply['output'])['error'])
        self.ws.execute.assert_not_called()
        self.ws.apply_patch.assert_not_called()
