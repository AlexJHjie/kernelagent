"""Offline checks for source-gated history retrieval. No kernel tree required."""
import tomllib
import unittest
from pathlib import Path
from unittest.mock import Mock, call

from agent.config import mechanisms, system_prompt
from agent.guard_evidence import Source, observations
from agent.history_revision import load_change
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
        def normalized(name):
            cfg = tomllib.loads((Path('configs') / f'{name}.toml').read_text())
            cfg.pop('experiment')
            modes = mechanisms(cfg['agent'])
            self.assertEqual(modes, (name,))
            cfg['agent'].pop('mechanisms')
            self.assertIn('apply_patch', system_prompt('base', modes))
            return cfg

        baseline = normalized('plain_revision')
        for name in ('history_revision', 'history_revision_v2'):
            self.assertEqual(baseline, normalized(name))

    def test_change_is_scoped_to_an_ancestor_and_path(self):
        item = CHANGES[0]
        ws = Mock(target='a' * 40)
        ws.git.side_effect = ['', 'diff --git a/file b/file\n--- a/file\n+++ b/file\n'
                                  '@@ -1 +1,2 @@\n-old\n+ if (mode == DEMO_ALL)\n+  act();\n context']
        self.assertEqual(load_change(ws, item), 'if (mode == DEMO_ALL)\nact();')
        self.assertEqual(ws.git.call_args_list, [
            call('merge-base', '--is-ancestor', item.commit, ws.target),
            call('show', '--format=', '--no-ext-diff', '--no-textconv',
                 '--no-renames', '-U0', item.commit, '--', item.path),
        ])

    def test_unreadable_or_empty_change_supplies_no_evidence(self):
        for answer in (ValueError('missing'), '+++ b/demo.c\n-removed\n context', '+    '):
            with self.subTest(answer=answer):
                ws = Mock(target='a' * 40)
                ws.git.side_effect = ['', answer]
                self.assertIsNone(load_change(ws, CHANGES[0]))
        for ref in ('HEAD', 'b' * 39, '-' * 40):
            ws = Mock(target='a' * 40)
            self.assertIsNone(load_change(ws, Mock(commit=ref, path='fs/demo.c')))
            ws.git.assert_not_called()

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

    def test_string_guard_requires_a_peer_and_a_remaining_gap(self):
        code = context(' int f(char *p)\n+ if (!p)\n+  return -EINVAL;\n kern_path(p, 0, &q);')
        ws = Tree({'fs/block_dev.c': 'if (!path || !*path)\n return -EINVAL;\nkern_path(path, 0, &q);'})
        fact, = observations(ws, code, 'path')
        self.assertEqual(fact.relation, 'string')
        self.assertIn('fs/block_dev.c', fact.witness)
        self.assertFalse(list(observations(ws, code.replace('!p)', '!p || !*p)'), 'path')))
        self.assertFalse(list(observations(Tree(), code, 'path')))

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
