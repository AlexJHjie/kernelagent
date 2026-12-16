"""Source checks are gated on both a supplied edit and an independent witness."""
import unittest
from unittest.mock import patch
from agent import composition as c
from agent.guard_evidence import Source, Observation
from agent.review_checks import inspect


class Composition(unittest.TestCase):
    def test_representation_consumer_pair(self):
        src = Source(None)
        key = 'lib/reader.c'
        fact = Observation('representation', 'Check storage', key+'\n4 struct header;')
        src.files[key] = ['kfree((void *) val->data);']
        first = c.clarify(fact, src, '', '')
        self.assertNotIn('serialization', first.question)
        src.files[key].append('nla_put_nohdr(buf, val->datalen, (void *) val->data);')
        both = c.clarify(fact, src, '', '')
        self.assertIn('serialization', both.question)
        self.assertIn('kfree', both.witness)
        self.assertIn('nla_put_nohdr', both.witness)

    def compare(self, facts, mode='combined_revision', load=True):
        with patch.object(c, 'checks', return_value=facts), patch.object(
                c, 'load_change', side_effect=lambda ws, x: x.action if load else None):
            return c.advise(None, 'report', 'context', 'idr_alloc_u32 handle', mode)

    def test_combination(self):
        facts = [Observation('id_domain','domain','lib/f.c\n7 idr_alloc_u32'),
                 Observation('id_protocol','protocol','lib/f.c\n12 handle')]
        (b, tb), (s, ts), (d, td) = [
            self.compare(facts, mode) for mode in ('source_revision', 'single_revision', 'combined_revision')]
        self.assertTrue(d.startswith(s) and s.startswith(b))
        self.assertEqual(ts['selected'], td['selected'][:1])
        self.assertEqual([len(t['selected']) for t in (tb,ts,td)], [0,1,2])
        self.assertEqual(len({t['source_sha256'] for t in (tb,ts,td)}), 1)
        self.assertEqual(self.compare(facts,load=False)[1]['strategy'], 'source')
        self.assertEqual(self.compare([])[1]['status'], 'abstain')
        self.assertEqual(self.compare(facts[1:])[1]['strategy'], 'single')
        for second in [Observation('id_protocol','same','lib/f.c\n7 handle'),
                       Observation('mask_index','unrelated','lib/f.c\n12 command')]:
            self.assertEqual(self.compare([facts[0],second])[1]['strategy'], 'single')

    def test_context_budget(self):
        text = c.base_context('a\n'*9500,'short draft')
        self.assertLessEqual(len(text),9250)
        self.assertTrue(text.endswith('short draft'))
        self.assertEqual(c.base_context('normal','test'),'normal')

    def test_distinct_sites_share_one_check(self):
        one = Observation('scan', 'Compare both calls.', 'lib/x.c\n8 call()')
        two = Observation('scan', one.question, 'lib/y.c\n15 call()')
        self.assertEqual(list(c.consolidate([one, one], 100)), [one])
        self.assertEqual(list(c.consolidate([one, two], 18)), [one])
        answer, = c.consolidate([one, two, two], 100)
        self.assertEqual(answer.witness, one.witness+'\n'+two.witness)


class CheckTests(unittest.TestCase):
    def pair(self, expected, add, old, delete='', others=None, path='fs/test.c'):
        src = Source(None)
        src.files = {p:t.splitlines() for p,t in (others or {}).items()}
        src.files[path] = old.splitlines()
        def query(a, d):
            return {f.relation for f in inspect(src,path,a,d,old+'\n'+a,'')}
        self.assertEqual(set(expected.split()),query(add,delete))
        self.assertFalse(query('x = 42;', ''))
        src.files = {p:[] for p in src.files}
        self.assertFalse(query(add,delete))

    def test_lookup_and_conversion(self):
        self.pair('errno_contract metadata_error','if (r == -ENOENT)\nif (r == -ENOENT)',
                  'static int get(\nreturn access();\n'+'r = get(a, 0);\nif (r == -ENOENT)\n'*3,
                  'WARN_ON(r == -ENOENT);', {'fs/bmap.c': 'static int a_convert_error(\n-EINVAL\n-EIO'})
        self.pair('errno_contract metadata_error','ROOT_LEVEL == 0',
                  'if (ret != -ENOENT)\nr = a_submit_block(x);', others={
                      'fs/bmap.c':'static int b_convert_error(\n-EINVAL\n-EIO',
                      'fs/btnode.c':'r = x_translate(n);', 'fs/dat.c':'r = -ENOENT;'})
        self.pair('paired_abort','a_abort_entry(x); return -EINVAL; le64_to_cpu(a);',
                  'void a_abort_entry(x)\nbrelse(x);')

    def test_extent_and_selector(self):
        self.pair('signed_extent','if (x->i_size < 0) goto err;',
                  'err:\nDBG_BUGON(1);\nif (x->i_size >= MAX)\nkmalloc(x->i_size + 1)')
        self.pair('mask_index','if (i < 64 && menu_skip_mask & (1ULL << i))','menu_skip_mask & x')
        self.pair('mask_index','wValue >= 32; 1U << wValue',
                  'switch (wValue)\ndefault:\nx->port_status |= (1 << wValue);',
                  others={'include/uapi/linux/usb/ch11.h':'#define USB_PORT_FEAT_X 2',
                          'drivers/usb/host/ehci-hub.c':'case ClearPortFeature:'})
        self.pair('group_count','if (!len || sizeof(x))','n = nla_len(a) / sizeof(*p);\nobj_alloc(n);\nERR_PTR(e)')
        self.pair('descriptor_paths descriptor_count','x->count <= 16',
                  'p->fields = (1 << x->count);\np->fields = (1 << q[1]);\nhweight16(p->fields);')

    def test_domain(self):
        self.pair('id_domain id_protocol','*p < 0',
                  'port = a->sq_port;\nr = idr_alloc(x, n + 1);\ncapable(x);',
                  others={'include/uapi/linux/test.h':'__u32 sq_port;',
                          'lib/idr.c':' * idr_alloc_u32()\n * inclusive\n * Return: 0'})

    def test_accounting(self):
        self.pair('monotone_state','tcp_rtx_queue_empty(sk); return -EPERM;',
                  'case TCP_REPAIR_OPTIONS:',others={'include/linux/tcp.h':'u64 bytes_sent;'})
        self.pair('iterator_limit','pagedlen -= fraggap;',
                  'copy = len - fraggap - pagedlen;\nskb_splice_from_iter(s, &msg_iter, copy);\ngoto error;')
        self.pair('error_count','goto out;', 'if (len < 0)\nstat_add_long(len, &bytes);\nreturn len;', 'return len;')
        self.pair('migration_pte migration_pmd','is_migration_entry(entry)',
                  'pte_to_swp_entry(n);\npmd_to_swp_entry(m);\nif (page && page_mapcount(page))')
        self.pair('checksum_field pull_order','skb_transport_header_was_set(skb)',
                  'pull_len > skb_transport_offset(skb)\nskb_pull(skb);\nTUNNEL_CSUM',
                  'skb_transport_offset(skb)',{'include/linux/skbuff.h':'static inline u8 *skb_checksum_start(struct sk_buff *skb)'})

    def test_hooks(self):
        self.pair('net_exit hook_owner','DORMANT unregister_net_hook()',
                  'if (n > 1)\n.net = dev_net(dev),\nUNREGISTER',
                  others={'fs/nf_tables_api.c':'void nf_pre_exit_net(net)\nrelease_hooks(net);',
                          'include/net/net_namespace.h':'int check_net(net)'})
        self.pair('hook_dispatch','ops_unregister',
                  'nft_unregister_basechain_hooks(net, table->family,\nflags &= ~F_DORMANT;', 'ops_register')
