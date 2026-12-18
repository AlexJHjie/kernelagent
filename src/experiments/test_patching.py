import unittest
from unittest.mock import Mock, call, patch

from agent.patching import normalize
from agent.workspace import Workspace

ONE = 'static int first(int a,\n                 int b)\n{\n\twork();\n\treturn done;\n}\n'
TWO = ONE.replace('first', 'second')
EDIT = '@@\n \twork();\n-\treturn done;\n+\treturn result;\n'


def update(change):
    return '*** Begin Patch\n*** Update File: test.c\n'+change+'*** End Patch\n'


def workspace(source):
    """Use the real Workspace parser and validator without starting a sandbox."""
    ws = Workspace.__new__(Workspace)
    ws.read_patch_source = Mock(return_value=source)
    ws.git = Mock(return_value='100644 blob')
    ws.patch_git = Mock(return_value='1\t1\ttest.c\0')
    return ws


class WorkspaceEditorTests(unittest.TestCase):
    def test_only_virtual_root_can_prefix_a_working_directory(self):
        ws = workspace(ONE)
        with patch("agent.workspace.service", side_effect=ValueError("isolated")) as service:
            for name in (".", "net", "/workspace/linux", "/workspace/linux/drivers/media"):
                self.assertEqual(ws.execute("pwd", name)["stderr"], "isolated")
            for name in ("/workspace", "/workspace/linux2", "/workspace/linux/../",
                         "/workspace/linux/.git", "/workspace/linux//tmp", "/tmp"):
                self.assertIn("outside allowed", ws.execute("pwd", name)["stderr"])
            self.assertEqual(service.call_count, 4)

    def test_direct_patch_needs_only_patch_text(self):
        ws = workspace(ONE)
        self.assertEqual(ws.apply_patch(patch=update(EDIT)), {'edited': ['test.c']})
        ws.git.assert_called_once_with('ls-files', '-s', '--', ':(literal)test.c')
        data = normalize(update(EDIT), lambda _: ONE)[0]
        flags = ('apply', '--unidiff-zero', '--whitespace=nowarn')
        self.assertEqual(ws.patch_git.call_args_list, [
            call(*flags, '--numstat', '-z', '-', data=data),
            call(*flags, '-', data=data),
        ])

    def test_missing_or_malformed_patch_never_runs_git(self):
        ws = workspace(ONE)
        with self.assertRaises(TypeError):
            ws.apply_patch()
        for value in ('', None, update(EDIT) + '\0', '*** Begin Patch\n*** Update File: test.c'):
            with self.subTest(value=value), self.assertRaises(ValueError):
                ws.apply_patch(value)
        ws.git.assert_not_called()
        ws.patch_git.assert_not_called()

    def test_forbidden_paths_rejected_before_source_read(self):
        for path in ('/outside', '../outside', 'fs/../outside', '.git/config',
                     'fs/.ENV.local', 'fs/patch_reviewer.py', 'bad\tname.c'):
            with self.subTest(path=path):
                ws = workspace(ONE)
                with self.assertRaisesRegex(ValueError, 'outside allowed source paths'):
                    ws.apply_patch(update(EDIT).replace('test.c', path))
                ws.read_patch_source.assert_not_called()
                ws.git.assert_not_called()
                ws.patch_git.assert_not_called()

    def test_symlinks_and_submodules_are_rejected(self):
        for mode in ('120000', '160000'):
            with self.subTest(mode=mode):
                ws = workspace(ONE)
                ws.git.return_value = mode + ' blob'
                with self.assertRaisesRegex(ValueError, 'regular files only'):
                    ws.apply_patch(update(EDIT))
                ws.patch_git.assert_not_called()

    def test_git_path_disagreement_blocks_the_edit(self):
        for parsed in ('', '1\t1\tother.c\0', '1\t1\ttest.c\0' '1\t1\tother.c\0'):
            with self.subTest(parsed=parsed):
                ws = workspace(ONE)
                ws.patch_git.return_value = parsed
                with self.assertRaisesRegex(ValueError, 'ambiguous patch paths'):
                    ws.apply_patch(update(EDIT))
                ws.patch_git.assert_called_once()
                self.assertIn('--numstat', ws.patch_git.call_args.args)

    def test_reject_whole_request_if_second_anchor_is_missing(self):
        ws = workspace(ONE + TWO)
        change = EDIT.replace('@@', '@@ function first') + EDIT.replace('@@', '@@ function missing')
        with self.assertRaisesRegex(ValueError, 'missing function anchor'):
            ws.apply_patch(update(change))
        ws.patch_git.assert_not_called()


class EditorTests(unittest.TestCase):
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

    def test_repeated_outer_wrapper_is_accepted(self):
        repeated = '*** Begin Patch\n' + update(EDIT)
        parsed = normalize(repeated, lambda name: ONE, check_positions=True)[0].decode()
        self.assertIn('return result', parsed)
        with self.assertRaises(ValueError):
            normalize(repeated.replace('test.c', '../outside'), lambda name: ONE)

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
        extra = '*** Update File: extra.c\n'
        ws = workspace(self.original)
        ws.patch_git.return_value = '2\t1\ttest.c\0' '3\t2\textra.c\0'
        # Position checking is an explicit normalizer option. The Workspace
        # consumes its result as a single unified diff, checking all paths.
        raw, names = normalize(update(self.first + extra + self.last + self.first),
                               ws.read_patch_source, check_positions=True)
        self.assertEqual(names, ['test.c', 'extra.c'])
        expected = normalize(update(self.first + extra + self.first + self.last), ws.read_patch_source)
        self.assertEqual((raw, names), expected)
        self.assertEqual(ws.apply_patch(raw.decode()), {'edited': names})
        self.assertEqual(ws.patch_git.call_count, 2)
        self.assertEqual([inv.kwargs['data'] for inv in ws.patch_git.call_args_list], [raw, raw])

    def test_invalid_second_file_blocks_both_files(self):
        for suffix in ('@@\n-missing\n+stale\n', self.first + self.first,
                       '@@\n-alpha\n+stale\n*** Update File: test.c\n' + self.first):
            with self.subTest(suffix=suffix):
                ws = workspace(self.original)
                with self.assertRaises(ValueError):
                    ws.apply_patch(update(self.first + '*** Update File: extra.c\n' + suffix))
                ws.patch_git.assert_not_called()

    def test_reordering_does_not_hide_an_invalid_second_file(self):
        for suffix in ('@@\n-missing\n+stale\n', '@@\n+unanchored\n', self.first + self.first):
            with self.subTest(suffix=suffix), self.assertRaises(ValueError):
                normalize(update(self.last + self.first + '*** Update File: extra.c\n' + suffix),
                          lambda _: self.original, check_positions=True)
