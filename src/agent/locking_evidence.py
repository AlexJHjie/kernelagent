"""Check whether a draft changed the protection assumed by reported operations."""
import re

from .guard_evidence import Observation
from .precedents import Change


CHANGES = (
    Change('irq_wait', 'ae62c16e105a869524afcf8a07ee85c5ae5d0479', '4.19',
           'fs/userfaultfd.c',
           'A hand-coded waitqueue reader participates in poll with interrupt-sensitive callers.',
           'Userfaultfd used spin_lock_irq for the outer queue, matched the release and '
           'reacquisition around schedule, and kept enqueue and task state changes ordered.',
           'A wait helper that releases its lock before the condition is tested changes the '
           'critical section. Do not assume this protects other independently acquired locks.'),
    Change('irq_peers', '653cd284a8a857ddfcf24f5bc3bd204a229f6c9f', '4.18',
           'net/sched/act_bpf.c',
           'An action lock is shared with a softirq timer callback.',
           'Traffic control paired spin_lock_bh and spin_unlock_bh at init and dump sites, '
           'including failure exits. Apply the required interrupt discipline at every '
           'independent acquisition of a shared lock.',
           'Bottom halves differ from hard IRQs. Preserve an outer interrupt mask at nested '
           'sites and restore prior state when the incoming IRQ state is uncertain.'),
    Change('freeze_caller', '9d1ccbe70e0b14545caad12dc73adb3605447df0', '4.9-rc6',
           'fs/quota/dquot.c',
           'A filesystem caller already holds s_umount and an inner lock conflicts with freezing.',
           'Quota relied on caller-held s_umount for the relevant operations, asserted the '
           'precondition on writeback and removed the redundant lock pair.',
           'Prove the precondition per caller. A shared helper may also serve unrelated callers.'),
    Change('freeze_worker', '4b674b9ac852937af1f8c62f730c325fb6eadcdb', '5.7-rc1',
           'fs/xfs/xfs_icache.c',
           'A background worker and a synchronous filesystem operation share a helper.',
           'XFS protected worker calls against freezing with sb_start_write_trylock and '
           'sb_end_write. The ioctl caller could take blocking protection for its own call.',
           'Trylock suited work that could be skipped. Retain existing blocking behavior '
           'unless the current worker is allowed to skip a write.'),
    Change('rcu_walk', '547da76b5777859f98bb78e6b57f19463f803c04', '4.14-rc3',
           'drivers/gpu/drm/i915/i915_gem_context.c',
           'A radix tree traversal depends on the lifetime of nodes holding the iterator slots.',
           'i915 bracketed iteration with rcu_read_lock and rcu_read_unlock to keep the '
           'iterator valid across slot accesses. Account for nested loops and every exit.',
           'A verified exclusive tree lock may suffice. RCU alone does not serialize updates.'),
    Change('rcu_effect', '94dec87159af6f3dcc0b78d3f909aefa9e29c01a', '4.14-rc3',
           'drivers/gpu/drm/i915/i915_gem_context.c',
           'A radix tree loop performs a second operation that may sleep.',
           'i915 kept the traversal protected while moving a potentially sleeping close '
           'outside the RCU read-side critical section, preserving dependency order.',
           'Never move uses of unpinned objects past unlock without a lifetime guarantee. '
           'A nonblocking operation may be safe inside the section.'),
)

_DEF = re.compile(r'^(?:[a-zA-Z_]\w*[ \t*]+)+([a-zA-Z_]\w*)\s*\([^;]*$')


def _sites(path, lines, indices):
    """Attach enclosing declarations to sparse, numbered source lines."""
    result = set(indices)
    head = None
    for i, line in enumerate(lines):
        if _DEF.match(line):
            head = i
        if i in result and head is not None:
            result.add(head)
    return '\n'.join([path, *(f'{i+1} {lines[i][:165]}' for i in sorted(result))])


def _poll_chain(src, path, lines, queue, report):
    """Connect a registered queue to the lock nesting seen in the report."""
    registration = [i for i, s in enumerate(lines) if re.search(
        r'\bpoll_wait\(\w+,\s*&' + re.escape(queue) + r'\s*,', s)]
    if not registration or 'aio_poll' not in report or 'ctx_lock' not in report:
        return ''
    aio = src.read('fs/aio.c')
    points = []
    for fragment in ('aio_poll_queue_proc(', '->poll.head = head;', 'add_wait_queue(head,', 'aio_poll(struct ',
                     '->poll;', '._qproc = aio_poll_queue_proc;', 'vfs_poll(',
                     'spin_lock_irq(&ctx->ctx_lock);', 'spin_lock(&req->head->lock);'):
        start = points[-1] + 1 if points else 0
        point = next((i for i in range(start, len(aio)) if fragment in aio[i]), None)
        if point is None or (points and point - points[0] > 80):
            return ''
        points.append(point)
    if points[-1] != points[-2] + 1:
        return ''
    # Some kernel functions put the return type and name on separate lines.
    return _sites(path, lines, registration) + '\nfs/aio.c\n' + '\n'.join(
        f'{i+1} {aio[i][:165]}' for i in points)


def _wait(src, path, removed, applied, report):
    if not re.search(r'irq.*lock|lock.*irq', report, re.I):
        return
    outer = re.search(r'spin_lock_irq\(&([\w.>\-]+)\.lock\);', removed)
    if not outer or f'prepare_to_wait(&{outer[1]},' not in applied:
        return
    lines = src.read(path)
    start = next((i for i, s in enumerate(lines) if outer[0] in s), None)
    if start is None:
        return
    release = outer[0].replace('spin_lock', 'spin_unlock')
    end = next((i for i in range(start+1, len(lines)) if release in lines[i]), None)
    if end is None or end-start > 300:
        return
    inner = re.compile(r'spin_lock\(&([\w.>\-]+\.lock)\);')
    nested = {m[1] for s in lines[start:end] if (m := inner.search(s))}
    if not nested or not any(lock.split('->')[-1][:-5] in report for lock in nested):
        return
    wait = src.excerpt(path, re.escape(outer[0])+'|'+re.escape(release), 1, 3, 4)
    wait += '\n' + _sites(path, lines, [i for i in range(start, end) if inner.search(lines[i])])
    if '__add_wait_queue' not in wait or '__remove_wait_queue' not in wait:
        return
    if 'DECLARE_WAITQUEUE(' in applied:
        init = src.excerpt('include/linux/wait.h', r'^#define __WAITQUEUE_INITIALIZER', after=6)
        use = src.excerpt('kernel/sched/wait.c', r'^prepare_to_wait\(', after=10)
        if init and 'list_empty(' in use and len(wait + init + use) < 2998:
            wait += '\n' + init + '\n' + use
    question = ('The draft changed waitqueue registration and the outer critical section. '
                'Check list initialization, wakeup order and IRQ state around scheduling. '
                'Can the original waiting protocol be preserved?')
    chain = _poll_chain(src, path, lines, outer[1], report)
    if chain and len(wait + chain) < 2998:
        wait += '\n' + chain
        question += (' Poll exposes the outer queue to an IRQ-sensitive caller. Trace which '
                     'queue locks inherit its mask and where that mask ends. Prefer retaining '
                     'the documented nesting, enqueue and schedule protocol if a consistent '
                     'IRQ discipline at independent acquisitions suffices. Just initializing '
                     'a wait entry addresses a different issue introduced by the draft.')
    yield Observation('irq_wait', question, wait)
    # Exclude calls inside the original IRQ-disabled critical section. The
    # remaining sites are candidates to review, subject to their callers.
    peers = [i for i, line in enumerate(lines) if not start <= i <= end
             and any(f'spin_{op}(&{lock});' in line for op in ('lock', 'unlock') for lock in nested)]
    if not peers or not all(any(f'spin_lock(&{lock});' in lines[i] for i in peers) and
                            any(f'spin_unlock(&{lock});' in lines[i] for i in peers)
                            for lock in nested):
        return
    # Additional neighbours distinguish repeated pairs within a function.
    points = set(peers)
    for i in peers:
        points.update(range(max(0, i-1), min(len(lines), i+2)))
    for i, j in zip(peers, peers[1:]):
        if j-i <= 6 and any('schedule();' in s for s in lines[i:j]):
            points.update(range(i, j))
    witness = _sites(path, lines, points)
    if len(witness) < 3000:
        yield Observation('irq_peers', 'Audit the independent pairs below by function and '
                          'in source order, including cleanup, wakeup, reporting and reacquisition '
                          'after a sleep. When preserving the original nesting, each standalone '
                          'acquisition of either inner queue needs the corresponding IRQ discipline. '
                          'Keep nested unlocks from enabling IRQs. Save and restore prior state if '
                          'entry conditions vary. Match every change on all exits.', witness)


def _freeze(src, path, removed, applied, report):
    pair = re.search(r'sb_start_write\((\w+)\);', removed)
    if (not pair or f'sb_end_write({pair[1]});' not in removed or pair[0] in applied
            or 's_umount' not in report):
        return
    lines = src.read(path)
    owner = ''
    functions = {}
    for i, line in enumerate(lines):
        if m := _DEF.match(line):
            owner = m[1]
        functions[i] = owner
    candidates = {functions[i] for i, s in enumerate(lines) if pair[0] in s} - {''}
    if len(candidates) != 1:
        return
    helper, = candidates
    calls = [i for i, s in enumerate(lines) if f'{helper}(' in s and functions[i] != helper]
    stack = [i for i in calls if functions[i] and functions[i] in report]
    others = [i for i in calls if i not in stack]
    if not stack or not others:
        return
    doc = src.excerpt('include/linux/fs.h', r'sb_start_write -', after=17)
    if 's_umount' not in doc:
        return
    around = [j for i in stack for j in range(max(0, i-2), min(len(lines), i+3))]
    witness = _sites(path, lines, around) + '\n' + doc
    reconfigure = src.excerpt('fs/super.c', r'^int reconfigure_super\(', after=11)
    if 'SB_UNFROZEN' in reconfigure:
        witness += '\n' + reconfigure
        caller = src.excerpt('fs/namespace.c', r'^\s*err = reconfigure_super\(fc\);', before=4, after=8)
        if 's_umount' in caller:
            witness += '\n' + caller
    if len(witness) < 3000:
        yield Observation('freeze_caller', 'Compare the reported caller to the freeze lock '
                          'order. Which call path can establish that freezing is already '
                          'excluded? Consider separating a protected wrapper from the common '
                          'work rather than changing the contract for every caller.', witness)
    worker = [i for i, s in enumerate(lines) if 'kthread_should_stop(' in s
              and functions[i] in {functions[j] for j in others}]
    if worker:
        witness = _sites(path, lines, worker+others)
        if len(witness) < 3000:
            yield Observation('freeze_worker', 'Other invocations run in a background '
                              'thread outside the reported caller. Check all its writes '
                              'including shutdown. What pairs protection and release on '
                              'failure as well as success?', witness)


def _deleting_walk(src, path, lines, slots):
    """Look for deletion of the iterated tree by a local helper."""
    for slot in slots:
        loop = '\n'.join(lines[max(0, slot-6):slot])
        trees = re.findall(r'radix_tree_for_each_slot\(\w+,\s*&(\w+)->(\w+),', loop)
        if not trees or slot+1 >= len(lines):
            continue
        root, field = trees[-1]
        call = re.match(r'\s*(\w+)\(' + re.escape(root) + r',\s*\w+->\w+\);', lines[slot+1])
        if (not call or any('radix_tree_iter_resume(' in s for s in lines[slot:slot+3])
                or slot+2 >= len(lines) or lines[slot+2].strip() != '}'):
            continue
        head = next((i for i, s in enumerate(lines) if (m := _DEF.match(s)) and m[1] == call[1]), None)
        if head is None:
            continue
        end = next((i for i in range(head+1, len(lines)) if lines[i] == '}'), None)
        if end is None or not re.search(r'\b' + root + r'\s*,', lines[head]):
            continue
        deletes = [i for i in range(head, end) if f'radix_tree_delete(&{root}->{field},' in lines[i]]
        if not deletes:
            continue
        lib = src.read('lib/radix-tree.c')
        steps = ('radix_tree_node_free(struct ', 'call_rcu(&node->rcu_head', 'static bool delete_node(',
                 'radix_tree_node_free(node);', 'return node && delete_node(',
                 '__radix_tree_delete(root, node, slot);', 'return radix_tree_delete_item(')
        evidence = []
        for fragment in steps:
            start = evidence[-1] + 1 if evidence else 0
            point = next((i for i in range(start, len(lib)) if fragment in lib[i]), None)
            if point is None:
                return ''
            evidence.append(point)
        resume = src.excerpt('include/linux/radix-tree.h', r'radix_tree_iter_resume -', after=10)
        if 'invalidated' in resume:
            chain = 'lib/radix-tree.c\n' + '\n'.join(f'{i+1} {lib[i][:165]}' for i in evidence)
            return '\n'.join((_sites(path, lines, [slot, slot+1, *deletes]), chain, resume))
    return ''


def _rcu(src, path, added, removed, report):
    if ('radix_tree_deref_slot(' not in removed or 'rcu' not in report.lower()
            or not re.search(r'rcu_dereference_protected\(\*\w+,\s*1\)', added)):
        return
    lines = src.read(path)
    slots = [i for i, line in enumerate(lines) if 'radix_tree_deref_slot(' in line]
    if not slots or not all(any('radix_tree_for_each_slot(' in s
                                for s in lines[max(i-6, 0):i]) for i in slots):
        return
    doc = src.excerpt('include/linux/radix-tree.h', r'radix_tree_deref_slot -', after=14)
    if 'rcu_dereference(' not in doc:
        return
    loops = [i for i, s in enumerate(lines) if 'radix_tree_for_each_slot(' in s]
    witness = _sites(path, lines, loops+slots) + '\n' + doc
    deletion = _deleting_walk(src, path, lines, slots)
    if deletion:
        extended = _sites(path, lines, loops+slots) + '\n' + deletion
        if len(extended) < 3000:
            witness = extended
        else:
            deletion = ''
    if len(witness) < 3000:
        question = ('Check each loop from iteration through the last slot access, including '
                    'nested walks. What establishes the protected predicate?')
        if deletion:
            question += (' The loop calls a helper deleting from the same tree. Even a sole '
                         'worker can invalidate its own iterator. A true predicate cannot '
                         'delay the RCU callback. Check the next iteration after removal. '
                         'Where ownership permits, consider saving the resume position before '
                         'deletion and restarting from the next index. A different tree or '
                         'a loop that exits immediately would not expose this issue.')
        yield Observation('rcu_walk', question, witness)
    calls = [i for i, s in enumerate(lines) if 'kernel_sendmsg(' in s]
    near = [i for i in calls if any(0 < i-slot < 15 for slot in slots)]
    returns = [i for i, s in enumerate(lines) if 'return ' in s
               and any(0 < i-slot <= 16 for slot in slots)]
    if near and returns:
        constraints = src.excerpt('include/linux/rcupdate.h',
                                  'explicit blocking is illegal', before=5, after=4)
        if not constraints:
            return
        witness = _sites(path, lines, calls+returns) + '\n' + constraints
        if deletion:
            # Include indirect sends in the delete helper as well as direct sends.
            operations = [i for i, s in enumerate(lines)
                          if any(x in s for x in ('lookup_notify(', 'service_announce_', 'kfree(srv)'))
                          and not s.startswith('static ')]
            extra = _sites(path, lines, operations)
            if len(witness + extra) < 2998:
                witness += '\n' + extra
        if len(witness) < 3000:
            question = ('Check which operations may sleep or return early. Keep blocking '
                        'work outside an RCU read section while preserving object lifetime, '
                        'iteration and existing return values, including success when a loop is empty.')
            if deletion:
                question += (' Trace sends through helpers too. Verify that a resumed walk '
                             'drops all stale slot references before a possible sleep. '
                             'Keep the element valid until its final notification.')
            yield Observation('rcu_effect', question, witness)


def inspect(src, path, added, removed, applied, report):
    yield from _wait(src, path, removed, applied, report)
    yield from _freeze(src, path, removed, applied, report)
    yield from _rcu(src, path, added, removed, report)
