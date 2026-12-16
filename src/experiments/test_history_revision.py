"""Offline checks for source-gated history retrieval. No kernel tree required."""
import tomllib
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from agent import feedback, refinement
from agent.config import system_prompt
from agent.guard_evidence import Source, observations
from agent.history_revision import NO_MATCH, advise, load_change, selector_history
from agent.precedents import CHANGES


def context(changes, path='fs/demo/source.c'):
    return f'context\ndiff --git a/{path} b/{path}\n+++ b/{path}\n@@\n{changes}'


class Tree:
    target = 'a' * 40

    def __init__(self, blobs=None):
        self.blobs = blobs or {}
        self.checked = []
        self.seen = []

    def git(self, op, *args):
        if op == 'cat-file':
            kind, ref = args
            rev, path = ref.split(':')
            assert rev == self.target and kind == 'blob'
            if path not in self.blobs:
                raise ValueError(path)
            return self.blobs[path]
        if op == 'merge-base':
            flag, sha, target = args
            assert flag == '--is-ancestor' and target == self.target
            if sha not in self.blobs:
                raise ValueError('not an ancestor')
            self.checked.append(sha)
            return ''
        if op == 'show':
            sha = args[-3]
            assert sha in self.checked
            self.seen.append(sha)
            return self.blobs[sha]
        raise AssertionError(op)


class HistoryTests(unittest.TestCase):
    def test_config_parity(self):
        def normalized(filename):
            cfg = tomllib.loads((Path('configs')/filename).read_text())
            cfg.pop('experiment')
            modes = cfg['agent'].pop('mechanisms')
            return cfg, system_prompt('same system', tuple(modes))
        self.assertEqual(normalized('plain_revision.toml'), normalized('history_revision.toml'))
        self.assertEqual(normalized('plain_revision.toml'), normalized('history_revision_v2.toml'))

    def test_selector_history_is_path_and_revision_scoped(self):
        ws = Mock(target='a' * 40)
        rev = 'b' * 40
        ws.git.side_effect = [rev, '', '2017 Use DEMO_ALL for a combined view\n'
                              'Signed-off-by: maintainer\ndiff --git a/foo b/foo\n'
                              '- if (mode == OLD)\n+ if (mode == DEMO_ALL)']
        result = selector_history(ws, 'net/test/foo.c', 'DEMO_ALL')
        self.assertEqual(result[0], rev)
        self.assertIn('mode == OLD', result[1])
        self.assertNotIn('maintainer', result[1])
        self.assertIn(ws.target + '^', ws.git.call_args_list[0].args)
        self.assertIn(':(literal)net/test/foo.c', ws.git.call_args_list[0].args)
        self.assertEqual(ws.git.call_args_list[1].args, ('merge-base', '--is-ancestor', rev, ws.target))

    def test_missing_or_unrelated_rationale(self):
        ws = Mock(target='a' * 40)
        ws.git.side_effect = [ws.target, 'b' * 40, ValueError('not ancestor'),
                              'c' * 40, '', 'unrelated\ndiff --git a/foo b/foo\n- if (mode == OLD)']
        for _ in range(3):
            self.assertIsNone(selector_history(ws, 'net/test/foo.c', 'DEMO_ALL'))

    def test_no_future_no_target(self):
        ws = Tree()
        item = CHANGES[0]
        self.assertIsNone(load_change(ws, item))
        ws.target = item.commit
        ws.blobs[item.commit] = '+line'
        self.assertIsNone(load_change(ws, item))
        self.assertEqual(ws.seen, [])

    def test_regular_source_only(self):
        ws = Mock()
        src = Source(ws)
        for name in ('/etc/demo.c', 'fs/../a.c', 'fs/.git/data.h', 'fs/.env', 'fs/a.c:other'):
            self.assertEqual(src.read(name), [])
        ws.git.assert_not_called()

    def test_dedup_and_evidence_limit(self):
        code = context(' int f(char *p)\n+ if (!p)\n+  return -EINVAL;\n kern_path(p, 0, &q);')
        entries = [item for item in CHANGES if item.relation == 'string']
        ws = Tree({'fs/block_dev.c': 'if (!path || !*path)\n return -EINVAL;\nkern_path(path, 0, &q);',
                   **{e.commit: '+ if (!path || !*path)' for e in entries}})
        text, trace = advise(ws, 'path', code, code, 4200)
        self.assertEqual(len(trace['selected']), 1)
        self.assertIn('fs/block_dev.c', text)
        self.assertIn('Exception', text)
        self.assertEqual(advise(ws, 'path', code, code, 150)[0], NO_MATCH)
        done = code.replace('!p)', '!p || !*p)')
        self.assertEqual(advise(ws, 'path', done, done, 4200)[0], NO_MATCH)
        self.assertEqual(advise(Tree(), 'path', code, code, 4200)[0], NO_MATCH)

    def test_suppress_unsupported_edit(self):
        model, ws = Mock(), Mock()
        model.history = []
        model.stats.return_value = {'total': 1}
        record = {'history': {'status': 'abstain'}}
        with patch.object(feedback, 'submit', side_effect=[
                ('1', {}), ('2', dict(patch='wrong edit', reason='guess'))]) as submit:
            feedback.revise(ws, model, record, 'draft')
        self.assertEqual(submit.call_count, 2)
        self.assertTrue(record['suppressed_edit'])
        ws.apply_patch.assert_not_called()

    def test_no_additional_tool_or_plain_evidence_change(self):
        model, ws = Mock(), Mock()
        model.history = [{'role': 'user', 'content': 'report'}]
        ws.export.return_value = ('draft', {})
        ws.diff.return_value = dict(stdout='same', exit_code=0, truncated=False)
        plain = refinement.prepare(ws, model, 'plain_revision', 'draft')
        trial = refinement.prepare(ws, model, 'history_revision', 'draft')
        self.assertNotIn('history', plain)
        self.assertEqual(plain['evidence_sha256'], trial['common_evidence_sha256'])
        self.assertEqual(trial['history']['status'], 'abstain')
        ws.git.assert_not_called()

    def test_complete_identity(self):
        ws = Tree({'include/linux/etherdevice.h': 'bool is_valid_ether_addr(a)\n'
                   'return !is_zero_ether_addr(a) && !is_multicast_ether_addr(a);'})
        partial = context('+ if (is_multicast_ether_addr(src))')
        self.assertEqual([o.relation for o in observations(ws, partial, '')], ['identity'])
        self.assertFalse(list(observations(ws, partial.replace('is_multicast', '!is_valid'), '')))

    def test_extent_required_and_not_already_guarded(self):
        code = context('- if (x == DEMO_MODE_A)\n+ if (x != DEMO_MODE_B)')
        tree = Tree({'include/net/demo.h': 'int handlers[DEMO_MODE_MAX];'})
        self.assertFalse(list(observations(Tree(), code, '')))
        self.assertEqual(next(observations(tree, code, '')).relation, 'range')
        self.assertFalse(list(observations(tree, code+'\n+ if (x >= DEMO_MODE_MAX)', '')))

    def test_paired_option_checks(self):
        check = 'if (opts & ~(SYS_MODE_MASK | SYS_MODE_ALL))\n'
        blobs = {'fs/demo/source.c': check, 'include/uapi/linux/sys.h':
                 '#define SYS_MODE_MASK 3\nSYS_MODE_ALL = 8,'}
        code = context(' ' + check + '- if (opts == SYS_MODE_ALL)\n+ if (opts & SYS_MODE_ALL)')
        self.assertFalse(list(observations(Tree(blobs), code, '')))
        blobs['fs/demo/source.c'] += check
        self.assertEqual(next(observations(Tree(blobs), code, '')).relation, 'options')

    def test_only_unguarded_related_output(self):
        write = 'if (nla_put_u32(skb, ATTR, info.v))'
        ws = Tree({'fs/demo/source.c': write})
        code = context('+ if (dev)\n+  fill(dev, &info);' + 2 * ('\n  ' + write))
        self.assertEqual(next(observations(ws, code, '')).relation, 'presence')
        self.assertFalse(list(observations(ws, code.replace('  if (nla', '   if (nla'), '')))
        self.assertFalse(list(observations(ws, code.replace('info.v', 'other.v'), '')))

    def test_format_requires_matching_caller_and_report(self):
        code = context(' static int decode(int x)\n+ if (n >= 32)\n+ return 1 << n;')
        caller = '/* size 512 ... 8K */\nv = decode(raw);'
        path = 'fs/demo/source.c'
        good = Tree({path: caller})
        self.assertEqual(next(observations(good, code, 'shift')).relation, 'scale')
        self.assertFalse(list(observations(good, code, 'other report')))
        unrelated = Tree({path: caller.replace('decode', 'unrelated')})
        self.assertFalse(list(observations(unrelated, code, 'shift')))
