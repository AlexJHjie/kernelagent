import unittest
from unittest.mock import Mock

from agent import feedback
from agent.patching import normalize

ONE = 'static int first(int a,\n                 int b)\n{\n\twork();\n\treturn done;\n}\n'
TWO = ONE.replace('first', 'second')
EDIT = '@@\n \twork();\n-\treturn done;\n+\treturn result;\n'


def update(change):
    return '*** Begin Patch\n*** Update File: test.c\n'+change+'*** End Patch\n'


class EditorTests(unittest.TestCase):
    def test_full_reversal_preserves_original(self):
        model, ws = Mock(), Mock()
        model.history = []
        model.stats.return_value = dict(total=2)
        ws.read_patch_source.return_value = ONE
        original = ('draft', dict(files=['test.c']))
        ws.export.side_effect = [original, ('',dict(files=[])), original]
        model.turn.side_effect = [
            ('',[('a','assessment',dict(decision='revise', evidence='ok', uncertainty=''))]),
            ('',[('r','revision',dict(reason='undo',patch=update(EDIT)))])]
        record = dict(mode='source_revision')
        feedback.revise(ws, model, record, 'draft')
        self.assertEqual(record['revision_status'], 'empty_edit')
        ws.apply_patch.assert_called_with('draft')

    def test_missing_revision_field_preserves_draft(self):
        for mode in feedback.NEW_MODES:
            model, ws = Mock(), Mock()
            model.history = []
            model.stats.return_value = dict(total=2)
            ws.export.return_value = ('draft', dict(files=['test.c']))
            model.turn.side_effect = [
                ('',[('a','assessment',dict(decision='revise', evidence='ok', uncertainty=''))]),
                ('',[('r','revision',dict(patch=update(EDIT)))])]
            record = dict(mode=mode)
            feedback.revise(ws, model, record, 'draft')
            self.assertEqual(record['revision_status'], 'invalid_edit')
            self.assertEqual(model.turn.call_count, 2)
            ws.apply_patch.assert_not_called()

    def parse(self, change, text=ONE+TWO):
        return normalize(update(change), lambda name: text, check_positions=True)[0].decode()

    def test_unambiguous_run(self):
        patch = self.parse(EDIT*2)
        self.assertIn('@@ -4,2 +4,2 @@', patch)
        self.assertIn('@@ -10,2 +10,2 @@', patch)

    def test_function_or_context_anchor(self):
        for anchor, num in [('function first', 4), ('function second', 10),
                            (ONE.splitlines()[0], 4), (TWO.splitlines()[0], 10)]:
            patch = self.parse(EDIT.replace('@@', '@@ '+anchor))
            self.assertIn(f'@@ -{num},2 +{num},2 @@', patch)
            self.assertEqual(patch.count('+\treturn'), 1)

    def test_stale_or_ambiguous_anchor(self):
        for anchor, source in [('function absent', ONE+TWO), ('function first', ONE+ONE),
                               ('function first', ONE.replace('work', 'other')+TWO),
                               (ONE.splitlines()[0], ONE.replace('work', 'other')+TWO),
                               ('\twork();', ONE+TWO)]:
            with self.subTest(anchor=anchor), self.assertRaises(ValueError):
                self.parse(EDIT.replace('@@', '@@ '+anchor), source)

    def test_ambiguous_and_partial_repeats(self):
        for change, source in [(EDIT, ONE+TWO), (EDIT*2, ONE+TWO+ONE), (EDIT*2, ONE),
                               (EDIT+EDIT.replace('result', 'x'), ONE+TWO)]:
            with self.assertRaises(ValueError):
                self.parse(change, source)

    def test_numbered_position_is_checked(self):
        self.parse(EDIT.replace('@@', '@@ -4,2 +4,2 @@'))
        with self.assertRaisesRegex(ValueError, 'stale'):
            self.parse(EDIT.replace('@@', '@@ -6,2 +6,2 @@'))

    def test_reject_whole_request(self):
        for mode in feedback.NEW_MODES:
            ws, model = Mock(), Mock()
            model.history = []
            model.stats.return_value = dict(total=2)
            ws.export.return_value = ('draft', dict(files=['test.c']))
            ws.read_patch_source.return_value = ONE+TWO
            change = EDIT.replace('@@', '@@ function first')+EDIT.replace('@@', '@@ function missing')
            model.turn.side_effect = [
                ('',[('a','assessment',dict(decision='revise', evidence='ok', uncertainty=''))]),
                ('',[('r','revision',dict(reason='ok',patch=update(change)))])]
            record = dict(mode=mode)
            feedback.revise(ws, model, record, 'draft')
            self.assertIn('@@ function NAME', model.history[-1]['content'])
            self.assertEqual(record['revision_status'], 'apply_failed')
            ws.apply_patch.assert_not_called()


class ReorderedEditorTests(unittest.TestCase):
    first = '@@\n-alpha\n+one\n+two\n'
    last = '@@\n-omega\n+end\n'
    original = 'alpha\nbeta\nomega\n'

    def test_reorder_matches_forward_including_delta(self):
        reader = Mock(return_value=self.original)
        inverted = update(self.last+self.first)
        norm = normalize(inverted, reader, check_positions=True)
        reader.assert_called_once_with('test.c')
        self.assertEqual(norm, normalize(update(self.first+self.last), reader))
        self.assertIn(b'@@ -3,1 +4,1 @@', norm[0])
        with self.assertRaisesRegex(ValueError, 'context not found'):
            normalize(inverted, reader)

    def test_exact_unique_disjoint_only(self):
        for name, edit, text in [
            ('missing', self.last+self.first, 'omega\n'),
            ('non-exact', self.last+self.first, 'alpha \nbeta\nomega\n'),
            ('ambiguous', self.last+self.first, 'alpha\n'+self.original),
            ('shared context', '@@\n beta\n-omega\n+x\n@@\n-alpha\n+y\n beta\n', self.original),
            ('numbered', self.last.replace('@@','@@ -3 +3 @@')+self.first, self.original),
            ('anchor', self.last.replace('@@','@@ beta')+self.first, self.original),
            ('end marker', self.last+'*** End of File\n'+self.first, self.original),
            ('insert only', self.last+'@@\n+x\n'+self.first, self.original),
            ('empty context', self.last+'@@\n \n+x\n'+self.first, 'alpha\n\nomega\n'),
            ('malformed', self.last+self.first+'unexpected\n', self.original),
        ]:
            with self.subTest(name=name), self.assertRaises(ValueError):
                normalize(update(edit), lambda path: text, check_positions=True)

    def test_two_files_atomic_and_workspace_reparse(self):
        def run(edit, mode):
            ws, model = Mock(), Mock()
            model.history = []
            model.stats.return_value = dict(total=2)
            ws.export.return_value = ('draft', dict(files=['test.c','extra.c']))
            ws.read_patch_source.return_value = self.original
            model.turn.side_effect = [
                ('',[('a','assessment',dict(decision='revise', evidence='ok', uncertainty=''))]),
                ('',[('r','revision',dict(reason='ok',patch=update(edit)))])]
            record = dict(mode=mode)
            feedback.revise(ws, model, record, 'draft')
            return ws, record['revision_status']

        extra = '*** Update File: extra.c\n'
        for mode in feedback.NEW_MODES:
            ws, status = run(self.first+extra+self.last+self.first, mode)
            self.assertEqual(status, 'applied')
            raw, = ws.apply_patch.call_args.args
            parsed, names = normalize(raw, ws.read_patch_source)
            self.assertEqual(names, ['test.c','extra.c'])
            self.assertEqual(parsed, normalize(update(self.first+extra+self.first+self.last),
                                              ws.read_patch_source)[0])
            for suffix in ('@@\n-missing\n+stale\n', '@@\n+unanchored\n', self.first+self.first):
                ws, status = run(self.last+self.first+extra+suffix, mode)
                self.assertEqual(status, 'apply_failed')
                ws.apply_patch.assert_not_called()
        ws, status = run(self.first+extra+self.last+self.first, 'plain_revision')
        self.assertEqual(status, 'apply_failed')
        ws.apply_patch.assert_not_called()
