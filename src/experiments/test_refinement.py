import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from agent import refinement
from agent.config import mechanisms, system_prompt
from agent.experience_schema import Experience
from agent.repair_plan import build_plan
from agent.workspace import Workspace
from .runner import read_draft


class RefinementTests(unittest.TestCase):
    def setUp(self):
        self.ws = Mock(spec=Workspace)
        self.ws.export.return_value = ('draft', {})
        self.ws.diff.return_value = dict(stdout='context', exit_code=0, truncated=False)
        self.model = Mock(history=[dict(role='user', content='report')])

    def test_one_mechanism_at_a_time(self):
        self.assertEqual(mechanisms({}), ())
        for kind in ('plain_revision', 'plain_anchored', 'history_revision', 'history_revision_v2',
                     'source_revision', 'single_revision', 'combined_revision'):
            modes = mechanisms({'mechanisms': [kind]})
            self.assertEqual(modes, (kind,))
            self.assertIn('apply_patch', system_prompt('base', modes))
        for invalid in (['unknown'], ['plain_revision', 'plain_revision'],
                        ['plain_anchored', 'source_revision'], 'plain_revision'):
            with self.subTest(invalid=invalid), self.assertRaises(ValueError):
                mechanisms({'mechanisms': invalid})

    def test_failed_round_trip_stops_before_plan_or_model_call(self):
        self.ws.export.return_value = ('other', {})
        with self.assertRaisesRegex(ValueError, 'round-trip'):
            refinement.prepare(self.ws, self.model, 'plain_revision', 'draft')
        self.ws.apply_patch.assert_called_once_with('draft')
        self.ws.diff.assert_not_called()
        self.assertEqual(self.model.history, [dict(role='user', content='report')])
        self.model.turn.assert_not_called()
        self.model.log.assert_not_called()

    def test_workspace_errors_or_truncation_are_never_used_as_evidence(self):
        for status, truncated in ((1, False), (0, True)):
            self.ws.diff.return_value = dict(stdout='partial', stderr='incomplete diff',
                                             exit_code=status, truncated=truncated)
            with self.assertRaisesRegex(ValueError, 'incomplete diff'):
                refinement.prepare(self.ws, self.model, 'plain_revision', 'draft')
        self.assertEqual(len(self.model.history), 1)
        self.model.turn.assert_not_called()

    def test_plain_preparation_appends_all_function_context_once(self):
        diff = 'diff --git a/lib/demo.c b/lib/demo.c\n' + ' context\n' * 20000 + '+tail\n'
        self.ws.diff.return_value['stdout'] = diff
        record = refinement.prepare(self.ws, self.model, 'plain_anchored', 'draft')
        self.ws.apply_patch.assert_called_once_with('draft')
        self.ws.diff.assert_called_once()
        self.assertIn('--function-context', self.ws.diff.call_args.args[0])
        self.assertEqual(record['input_sha256'], refinement.digest('draft'))
        self.assertEqual(record['atomic_operations'], [])
        self.assertEqual(record['selected_experiences'], [])
        self.assertEqual(len(self.model.history), 2)
        content = self.model.history[-1]['content']
        self.assertEqual(content.count(diff), 1)
        self.assertEqual(record['evidence_chars'], len(content))
        self.assertEqual(record['evidence_sha256'], refinement.digest(content))
        self.model.log.assert_called_once_with('repair_plan', dict(record, content=content))
        self.model.turn.assert_not_called()

    def test_two_contracts_for_one_operation_are_preserved(self):
        facts = [dict(source_fact=reason, applicable_operations=["range"],
                      missing_operations_in_h0=["range"], repair_strategy="Bound the index.",
                      read_only_postcheck=dict(sites=[dict(file=path, function="index")]))
                 for reason, path in [("Bound the selector.", "a.c"), ("Keep valid modes.", "b.c")]]
        plan = build_plan(facts)
        self.assertEqual(len(plan.operations), 1)
        text = plan.prompt()
        self.assertIn("Bound the selector.", text)
        self.assertIn("Keep valid modes.", text)
        self.assertEqual(text.count("Bound the index."), 1)
        self.assertEqual(len(plan.operations[0].read_only_postcheck["sites"]), 2)
        self.assertEqual(len(facts[0]["read_only_postcheck"]["sites"]), 1)

    def test_combined_plan_preserves_all_operations_in_dependency_order(self):
        self.ws.diff.return_value['stdout'] = 'diff --git a/lib/demo.c b/lib/demo.c\n+guard();\n'
        history = [Experience(
            experience_id=f'entry-{i}', abstraction_level='L1',
            operation_set=(f'operation-{i}',), evidence_lines=(f'lib/demo.c line {i}',),
            action=f'Inspect site {i}.', required_before=(f'operation-{i + 1}',) if i < 31 else (),
        ) for i in range(32)]
        plan = build_plan(experiences=history)
        ids = [x.experience_id for x in history]
        with patch.object(refinement, '_plan', return_value=(plan, dict(status='supported', selected=ids))):
            record = refinement.prepare(self.ws, self.model, 'combined_revision', 'draft')
        order = [f'operation-{i}' for i in reversed(range(32))]
        self.assertEqual(record['atomic_operations'], order)
        self.assertEqual(record['dependency_order'], order)
        self.assertEqual(record['selected_experiences'], ids)
        self.assertEqual(record['repair_plan'], plan.to_dict())
        content = self.model.history[-1]['content']
        positions = [content.index(x.action) for x in reversed(history)]
        self.assertEqual(positions, sorted(positions))
        self.assertEqual(len(self.model.history), 2)
        self.model.turn.assert_not_called()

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
