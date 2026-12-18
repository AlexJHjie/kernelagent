"""Source checks are gated on both a supplied edit and an independent witness."""
import unittest
from unittest.mock import patch
from agent import composition as c
from agent.guard_evidence import Source, Observation
from agent.review_checks import inspect, report_anchors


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

    @staticmethod
    def compare(facts, mode='combined_revision', change='+ idr_alloc_u32 handle'):
        with patch.object(c, 'checks', return_value=facts), patch(
                'agent.anchored_history.historical_change', return_value=change):
            return c.advise(None, 'report', 'context', 'idr_alloc_u32 handle', mode)

    def test_combination(self):
        facts = [Observation('id_domain', 'domain', 'lib/f.c\n7 idr_alloc_u32'),
                 Observation('id_protocol', 'protocol', 'lib/f.c\n12 handle')]
        (b, tb), (s, ts), (d, td) = [
            self.compare(facts, mode) for mode in ('source_revision', 'single_revision', 'combined_revision')]
        self.assertEqual(ts['selected'], td['selected'][:1])
        self.assertEqual([len(t['selected']) for t in (tb,ts,td)], [0,1,2])
        self.assertEqual(len({t['source_sha256'] for t in (tb,ts,td)}), 1)
        self.assertEqual(self.compare(facts, change=None)[1]['strategy'], 'source')
        self.assertEqual(self.compare([])[1]['status'], 'abstain')
        for hint in (b,s,d):
            self.assertIn('lib/f.c\n7 idr_alloc_u32', hint)
            self.assertNotIn('post_pattern', hint)
        self.assertNotIn('History evidence', b)
        self.assertEqual(d.count('History evidence'), 2)

    def test_combination_requires_independent_sites(self):
        facts = [Observation(role, role, 'lib/f.c\n7 idr_alloc_u32 handle')
                 for role in ('id_domain', 'id_protocol')]
        _, trace = self.compare(facts)
        self.assertEqual(len(trace['selected']), 1)
        self.assertIn('no independent source location', {x['reason'] for x in trace['ranking']})

    def test_role_requires_numbered_source(self):
        for witness in ('lib/f.c', 'idr_alloc_u32', 'lib/f.c\nidr_alloc_u32'):
            _, trace = self.compare([Observation('id_domain', 'domain', witness)])
            self.assertFalse(trace['selected'])

    def test_context_free_overlap_is_rejected(self):
        for role, sample in (("worker_wait", "task break"), ("range", "match_token -EINVAL"),
                             ("representation", "module sizeof"), ("signed_extent", "data length")):
            facts = [Observation(role, role, 'lib/f.c\n7 ' + sample)]
            _, trace = self.compare(facts, change='+' + sample)
            self.assertFalse(any(t['selected'] and t['experience_id'].startswith('precedent:')
                                 for t in trace['candidates']))

    def test_full_context(self):
        text = 'a\n'*9500
        self.assertEqual(c.base_context(text,'draft'), text)

    def test_distinct_sites_share_one_operation(self):
        one = Observation('scan', 'Compare both calls.', 'lib/x.c\n8 call()')
        two = Observation('scan', one.question, 'lib/y.c\n15 call()')
        answer, _ = self.compare([one, two, one, two])
        self.assertEqual(answer.count(one.witness), 1)
        self.assertEqual(answer.count(two.witness), 1)
        self.assertEqual(answer.count('1. scan'), 1)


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

    def test_report_anchors_are_source_gated(self):
        src = Source(None)
        src.files = {
            'mm/mmap.c': ['unmap_region(mm);', 'if (unlock)', 'mmap_read_unlock(mm);',
                          'validate_mm(mm);'],
            'fs/erofs/zmap.c': ['m->clusterofs = le16_to_cpu(di->di_clusterofs);'],
            'fs/udf/file.c': ['static ssize_t udf_file_write_iter(void)',
                              'iinfo->i_lenAlloc = max(end, inode->i_size);',
                              'retval = __generic_file_write_iter(iocb, from);'],
            'net/xfrm/xfrm_user.c': ['static int validate_tmpl(int nr)', 'ut[i].mode = mode;'],
        }
        reports = [
            ('mt_validate_nulls maple_tree', 'lock_validation'),
            ('z_erofs_decompressqueue_work erofs', 'extent_domain'),
            ('WARNING udf_setsize udf', 'write_commit'),
            ('KASAN stack-out-of-bounds xfrm_state_find', 'range'),
        ]
        for report, relation in reports:
            self.assertIn(relation, {x.relation for x in report_anchors(src, report)})
        self.assertFalse(list(report_anchors(src, 'unrelated warning in foo.c')))

    def test_lifecycle_contracts(self):
        def relations(path, add, old, report='', others=None, delete=''):
            src = Source(None)
            src.files = {p: text.splitlines() for p, text in (others or {}).items()}
            src.files[path] = old.splitlines()
            return {f.relation for f in inspect(src, path, add, delete, old + '\n' + add, report)}

        self.assertIn('async_cleanup', relations(
            'drivers/char/hw_random/virtio-rng.c',
            'register_buffer(vi, vi->data, size);\nwait_for_completion(&vi->have_data);',
            'static int virtio_read(struct hwrng *rng)\nstatic void virtio_cleanup(struct hwrng *rng)\n'
            'static void random_recv_done(struct virtqueue *vq)\n'))
        self.assertIn('partial_init', relations(
            'drivers/media/usb/dvb-usb/m920x.c', 'goto err;\ndvb_usb_device_exit(intf);',
            'static int m920x_probe(struct usb_interface *intf)\n',
            others={'drivers/media/usb/dvb-usb/dvb-usb-init.c':
                    'static int dvb_usb_adapter_init(struct dvb_usb_device *d)\n'}))
        self.assertIn('shared_attrbuf', relations(
            'net/netlink/genetlink.c', 'attrbuf = family->attrbuf;\nfree(attrbuf);',
            'genl_family_rcv_msg_attrs_parse(struct genl_family *family)\n'
            'struct genl_start_context {\n',
            others={'include/net/genetlink.h': 'struct genl_family {\nattrbuf;\n'}))
        self.assertIn('metadata_inode', relations(
            'fs/nilfs2/inode.c', 'if (nilfs_is_metadata_file_inode(inode)) return -EINVAL;',
            'int nilfs_read_inode_common(struct inode *inode)\n'
            'nilfs_is_metadata_file_inode(inode)\n'))
        self.assertIn('bitset_bound', relations(
            'net/ethtool/bitset.c', 'attr_nwords = DIV_ROUND_UP_ULL(nbits, 32);',
            'static int ethnl_compact_sanity_checks(unsigned int nbits)\n'
            'static const struct nla_policy bitset_policy[ETHTOOL_A_BITSET_MAX + 1] = {\n',
            others={'net/ethtool/bitset.h': '#define MAX_BITSET 4096\n'}))
        self.assertIn('socket_worker', relations(
            'net/smc/af_smc.c', 'lock_sock(sk);\nsmc->clcsock->ops->getname',
            'static int smc_getname(struct socket *sock)\n'
            'static void smc_tcp_listen_work(struct work_struct *work)\n'))
        self.assertIn('boot_encoding', relations(
            'fs/ntfs3/super.c', 'return 1u << (0 - boot->sectors_per_clusters);',
            'static u32 true_sectors_per_clst(const struct NTFS_BOOT *boot)\n'
            'sct_per_clst = true_sectors_per_clst(boot);\n'))
        self.assertIn('validation_scope', relations(
            'lib/maple_tree.c', 'if (offset >= slots) return;',
            'static void mt_validate_nulls(struct maple_tree *mt)\n',
            report='BUG: KASAN slab out of bounds in maple_tree',
            others={'mm/mmap.c': 'validate_mm(mm);\nvalidate_mm(mm);\n'}))
        self.assertIn('reported_site', relations(
            'mm/vmalloc.c', 'if (order) gfp &= ~__GFP_NOFAIL;',
            'static struct page *vm_area_alloc_pages(void)\n',
            report='BUG: EROFS invalid cluster offset',
            others={'fs/erofs/zmap.c':
                    'static int legacy_load_cluster_from_disk(struct z_erofs_maprecorder *m)\n'}))

        self.assertNotIn('reported_site', relations(
            'mm/vmalloc.c', 'if (order) gfp &= ~__GFP_NOFAIL;',
            'static struct page *vm_area_alloc_pages(void)\n',
            report='BUG: ordinary allocator failure'))
