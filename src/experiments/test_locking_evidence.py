import unittest

from agent.guard_evidence import Source
from agent.locking_evidence import inspect


class LockCheckTests(unittest.TestCase):
    def relations(self, source, added, removed, report, header=None, applied=None):
        src = Source(None)
        src.files['samples/sample.c'] = source.splitlines()
        for path in ('fs/namespace.c', 'fs/super.c', 'include/linux/fs.h',
                     'include/linux/radix-tree.h', 'include/linux/rcupdate.h'):
            src.files[path] = (header or '').splitlines()
        facts = list(inspect(src, 'samples/sample.c', added, removed,
                             added if applied is None else applied, report))
        for f in facts:
            self.assertIn('samples/sample.c', f.witness)
            self.assertLess(len(f.witness), 3000)
        return [f.relation for f in facts]

    def test_wait_requires_nested_reported_lock_and_peer(self):
        outer = 'spin_lock_irq(&a->outer.lock);'
        wait = 'prepare_to_wait(&a->outer, &wait, mode);'
        section = outer+'''
        __add_wait_queue(&a->outer, &wait);
        spin_lock(&a->inner.lock);
        spin_unlock(&a->inner.lock);
        __remove_wait_queue(&a->outer, &wait);
        spin_unlock_irq(&a->outer.lock);
        '''
        peer = 'spin_lock(&a->inner.lock);\nspin_unlock(&a->inner.lock);'
        report = 'IRQ lock inner'
        self.assertEqual(self.relations(section+peer, wait, outer, report), ['irq_wait', 'irq_peers'])
        self.assertEqual(self.relations(section, wait, outer, report), ['irq_wait'])
        self.assertEqual(self.relations(section+peer, wait, outer, 'IRQ lock unrelated'), [])
        self.assertEqual(self.relations(section+peer, '', outer, report), [])

    def test_freeze_distinguishes_callers(self):
        removed = 'sb_start_write(sb);\nsb_end_write(sb);'
        source = 'static int common(void)\n{\n'+removed+'''\n}
int mounting(void)
{
    return common();
}
'''
        worker = '''static void work(void)
{
    if (!kthread_should_stop())
        common();
}
'''
        header = 'sb_start_write - contract\ns_umount'
        report = 'mounting s_umount'
        self.assertEqual(self.relations(source+worker, '', removed, report, header),
                         ['freeze_caller', 'freeze_worker'])
        self.assertEqual(self.relations(source+worker.replace('kthread_should_stop', 'stop'), '',
                                        removed, report, header), ['freeze_caller'])
        self.assertEqual(self.relations(source, '', removed, report, header), [])
        self.assertEqual(self.relations(source+worker, '', removed, report, header, removed), [])
        self.assertEqual(self.relations(source+worker, '', removed, report), [])

    def test_rcu_requires_slot_and_separate_effect(self):
        removed = 'item = radix_tree_deref_slot(slot);'
        added = 'item = rcu_dereference_protected(*slot, 1);'
        header = 'radix_tree_deref_slot - contract\nreturn rcu_dereference(*slot);\nexplicit blocking is illegal'
        source = 'radix_tree_for_each_slot(slot, &tree, &it, 0) {\n'+removed+'\n'
        effect = 'ret = kernel_sendmsg(sock, msg);\nreturn ret;'
        self.assertEqual(self.relations(source+effect, added, removed, 'RCU', header),
                         ['rcu_walk', 'rcu_effect'])
        self.assertEqual(self.relations(source, added, removed, 'RCU', header), ['rcu_walk'])
        self.assertEqual(self.relations(source+effect, added.replace('1', 'held()'),
                                        removed, 'RCU', header), [])
        self.assertEqual(self.relations(source+effect, added, removed, 'RCU'), [])

    def test_poll_queue_requires_linked_callback_and_ordered_acquisition(self):
        from agent.locking_evidence import _poll_chain
        src = Source(None)
        lines = ['poll_wait(file, &ctx->outer, wait);']
        aio = '''aio_poll_queue_proc(struct file *file, struct wait_queue_head *head,
        pt->iocb->poll.head = head;
        add_wait_queue(head, &pt->iocb->poll.wait);
static int aio_poll(struct aio_kiocb *aiocb)
        struct poll_iocb *req = &aiocb->poll;
        apt.pt._qproc = aio_poll_queue_proc;
        mask = vfs_poll(file, &apt.pt);
        spin_lock_irq(&ctx->ctx_lock);
        spin_lock(&req->head->lock);'''
        report = 'aio_poll ctx_lock'
        target = 'samples/sample.c'

        def chain(source, queue='ctx->outer', text=report):
            src.files['fs/aio.c'] = source.splitlines()
            return _poll_chain(src, target, lines, queue, text)
        witness = chain(aio)
        self.assertIn('poll_wait(', witness)
        self.assertIn('aio_poll_queue_proc(', witness)
        self.assertIn('spin_lock(&req->head->lock);', witness)
        self.assertFalse(chain(aio, 'ctx->other'))
        self.assertFalse(chain(aio, text='ctx_lock'))
        self.assertFalse(chain(aio.replace('->poll.head = head;', '->other.head = head;')))
        self.assertFalse(chain(aio.replace('spin_lock(&req', 'spin_unlock_irq(&ctx->ctx_lock);\nspin_lock(&req')))

    def test_deletion_requires_iterated_root_lifetime_and_continuation(self):
        from agent.locking_evidence import _deleting_walk
        src = Source(None)
        src.files['include/linux/radix-tree.h'] = ['radix_tree_iter_resume - invalidated']
        lib = '''radix_tree_node_free(struct radix_tree_node *node)
    call_rcu(&node->rcu_head, release);
static bool delete_node(struct radix_tree_root *root,
    radix_tree_node_free(node);
    return node && delete_node(root, node);
    __radix_tree_delete(root, node, slot);
    return radix_tree_delete_item(root, index, NULL);'''
        source = '''static int remove_item(struct storage *store, int key)
{
    radix_tree_delete(&store->items, key);
}
radix_tree_for_each_slot(slot, &store->items, &iter, 0) {
    item = radix_tree_deref_slot(slot);
    remove_item(store, item->key);
}'''

        def deletion(code, library=lib):
            src.files['lib/radix-tree.c'] = library.splitlines()
            return _deleting_walk(src, 'samples/sample.c', code.splitlines(), [5])
        witness = deletion(source)
        self.assertIn('radix_tree_delete(&store->items', witness)
        self.assertIn('call_rcu(', witness)
        self.assertIn('radix_tree_iter_resume', witness)
        self.assertFalse(deletion(source.replace('items', 'unrelated', 1)))
        self.assertFalse(deletion(source.replace('remove_item(store', 'remove_item(other')))
        self.assertFalse(deletion(source.replace('item->key);', 'item->key);\n    break;')))
        self.assertFalse(deletion(source, lib.replace('call_rcu(', 'unrelated(')))
