"""Positive and negative local-evidence checks on synthetic C snippets."""
import unittest

from agent.guard_evidence import Source
from agent.lifetime_evidence import CHANGES, inspect


class LifetimeTests(unittest.TestCase):
    def evidence(self, before, added, removed='', companions=None):
        src = Source(None)
        src.files = {key: text.splitlines() for key, text in (companions or {}).items()}
        src.files['net/sample.c'] = before.splitlines()
        return list(inspect(src, 'net/sample.c', added, removed, before + '\n' + added, ''))

    def test_shared_accounting_requires_identical_counter(self):
        call = 'test_proc_dir_rm(dev->t);'
        text = f'{call}\n{call}\nif (err) goto fail;\ntest_proc_dir_add(dev->t);\nfail: put_device(d);'
        add = 'if (state != DONE) ' + call
        def question(counter):
            code = 'int test_proc_dir_add(void) { n->users++; }\nvoid test_proc_dir_rm(void) { --n->' + counter + '; }'
            return self.evidence(text, add, call, {'net/test_proc.c': code})[0].question
        self.assertIn('shared key', question('users'))
        self.assertNotIn('shared key', question('other'))

    def test_matching_credential_and_lock_order(self):
        text = """int init(struct scm_cookie *m) {
pid = get_pid(m->pid);
skb->destructor = cleanup;
return err;
}
static void maybe_add_creds(struct sk_buff *s) { uid = get_pid(p); }
err = init(m, skb, !fds_sent);
if (err) kfree_skb(skb);
unix_state_lock(sk);
maybe_add_creds(skb);
if (msg->msg_flags & MSG_OOB) queue_aux();"""
        add = 'skb->destructor = cleanup;'
        facts = self.evidence(text, add)
        self.assertIn('PID references', facts[0].question)
        self.assertIn('unix_state_lock', facts[0].witness)
        self.assertEqual(facts[1].relation, 'first_buffer')
        other = self.evidence(text.replace('get_pid(p)', 'different(p)'), add)
        self.assertNotIn('PID references', other[0].question)
        self.assertNotIn('PID references', self.evidence(text.replace('_lock(', '_unlock('), add)[0].question)

    def test_abort_scope_requires_wait_and_stop(self):
        driver = """schedule_delayed_work(&dev->task, ms);
container_of(x, type, task.work);
v4l2_m2m_job_finish(dev, ctx);
job_run(j);
ops.streamoff = v4l2_m2m_ioctl_streamoff;"""
        code = """if (m2m_ctx->job_flags & TRANS_RUNNING) wait_event(done);
v4l2_m2m_cancel_job(m2m_ctx);
vb2_streamoff(q);"""
        def fact(framework):
            return self.evidence(driver, 'flush_delayed_work(&dev->task);', 'flush_scheduled_work();',
                                 {'drivers/media/v4l2-core/v4l2-mem2mem.c': framework})[0]
        self.assertIn('per-context', fact(code).question)
        self.assertNotIn('per-context', fact(code.replace('wait_event', 'schedule')).question)

    def review(self, before, add, remove='', applied=None, close=''):
        src = Source(None)
        path = 'net/example.c'
        src.files = {path: before.splitlines(), 'net/test_close.c': close.splitlines()}
        final = before + '\n' + add if applied is None else applied
        facts = list(inspect(src, path, add, remove, final, ''))
        for fact in facts:
            self.assertIn(fact.relation, {c.relation for c in CHANGES})
            self.assertRegex(fact.witness, r'net/\w+\.c\n\d+ ')
        return [fact.relation for fact in facts]

    def test_exit_skipping_put(self):
        text = """p = x_lookup(port);
if (!p) goto err;
if (queue(&p->sk, skb)) goto err;
x_put(p);
p = x_lookup(other);
sock_hold(&p->sk);"""
        self.assertEqual(self.review(text, 'x_put(p);'), ['lookup_exit'])
        self.assertFalse(self.review(text, 'x_put(p);', applied=text.replace('skb)) goto', 'skb)) x_put(p); goto')))
        self.assertFalse(self.review(text.replace('sock_hold', 'borrow'), 'x_put(p);'))

    def test_list_reference_requires_independent_hold(self):
        text = """refcount_set(&obj->count, 1);
list_add(&obj->link, list);
t_hold(obj);
list_del(&obj->link);
t_put(obj);"""
        self.assertEqual(self.review(text, 't_put(obj);'), ['list_reference'])
        self.assertFalse(self.review(text.replace('t_hold', 'borrow'), 't_put(obj);'))

    def test_dependent_socket_wait_requires_separate_source(self):
        text = """test_close_active(x);
sock_release(x->child);
x->child = NULL;
sock_release(y->child);
y->child = NULL;
sock_put(&y->sk);
return x->child->ops->getname(x);"""
        add = 'lock_sock(sk);\nif (x->child) x->child->ops->set(x);'
        close = 'release_sock(sk);\nflush_work(&x->listen);'
        self.assertEqual(self.review(text, add, close=close), ['worker_owner', 'worker_wait'])
        self.assertEqual(self.review(text, add), ['worker_owner'])
        self.assertFalse(self.review(text.replace('y->child', 'y->other'), add, close=close))

    def test_late_acquisition(self):
        call = 'attr_rm(h->t);'
        add = 'if (h->state != DONE) ' + call
        text = f'{call}\n{call}\nif (x) goto fail;\nattr_add(h->t);\nfail: put_device(d);'
        self.assertEqual(self.review(text, add, call), ['acquired_stage'])
        self.assertFalse(self.review(text.replace('attr_add', 'other_add'), add, call))
        self.assertFalse(self.review(text.replace('put_device', 'finish'), add, call))

    def test_minor_and_publication(self):
        free = 'ida_simple_remove(&pool, MINOR(d->dev.devt));'
        text = f'ida_simple_get(&pool, 0, 0, g);\ndevice_initialize(d);\n{free}\n{free}'
        add = 'd->dev.release = rel;\nput_device(d);\nkfree(d);'
        publish = text + '\nif (cdev_device_add(c,d)) goto out;'
        self.assertEqual(self.review(publish, add), ['minor_lifetime', 'registration_rollback'])
        self.assertEqual(self.review(text, add), ['minor_lifetime'])
        self.assertFalse(self.review(text, add, applied=text.replace(free, '', 1)))

    def test_failed_setup_cleanup(self):
        text = 'err = foo_alloc(&d->a, n);\nif (err) return err;\nfoo_free(&d->a);'
        add = 'goto fail;\nfail: foo_free(&d->a);'
        self.assertEqual(self.review(text, add, 'return err;'), ['acquired_stage'])
        self.assertFalse(self.review(text.replace('foo_alloc', 'other_alloc'), add, 'return err;'))

    def test_loop_rollback(self):
        text = 'i++;\nlist_for_each_entry_safe(x, y, a, b) {\nif (i-- <= 0) break;\nlist_del(x);'
        add = 'if (i-- > 0) bar_unregister_obj(x);'
        self.assertEqual(self.review(text, add, 'break;'), ['rollback_count'])
        self.assertFalse(self.review(text.replace('i++;', 'j++;'), add, 'break;'))

    def test_packet_requires_matching_initializer(self):
        add = 'skb->destructor = done;'
        text = f'int init(struct scm_cookie *m) {{\n{add}\nreturn err;\n}}'
        aux = '\ninit(m, skb, !fds_sent);\nkfree_skb(skb);\nif (msg->msg_flags & MSG_OOB)\nqueue_aux();'
        self.assertEqual(self.review(text + aux, add), ['skb_metadata', 'first_buffer'])
        self.assertEqual(self.review(text, add), ['skb_metadata'])
        self.assertFalse(self.review(text + aux, 'skb->destructor = other;'))

    def test_delayed_work_needs_requeue_evidence(self):
        text = 'schedule_delayed_work(&a->task, ms);\ncontainer_of(x, type, task.work);\njob_run(j);'
        add, remove = 'flush_delayed_work(&b->task);', 'flush_scheduled_work();'
        self.assertEqual(self.review(text, add, remove), ['requeue'])
        self.assertFalse(self.review(text.replace('job_run', 'finish'), add, remove))
        self.assertFalse(self.review(text, add.replace('task', 'other'), remove))

    def test_inline_poll_requires_dispatch(self):
        text = """int send_prep(void);
int send(struct io_kiocb *req) {
io_fill_cqe_aux(target_ctx, a);
__io_req_complete(req);
}
send(req, flags);
if ((flags & IOPOLL) && req->file)
io_iopoll_req_issued(req);"""
        add = 'if (flags & IOPOLL) return -EINVAL;'
        self.assertEqual(self.review(text, add), ['poll_admission'])
        ownership = '\nif (!(flags & REQ_F_FIXED_FILE)) io_put_file(req->file);'
        self.assertEqual(self.review(text + ownership, add), ['poll_admission', 'file_ownership'])
        self.assertFalse(self.review(text.replace('send(req,', 'other(req,'), add))
