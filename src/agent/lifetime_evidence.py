"""Review ownership transfers made by a draft against the original source.

Patterns are intentionally local. A second relation requires another operation
with its own witness. Audits of cleanup are allowed to confirm an existing fix.
"""
import re

from .guard_evidence import Observation
from .precedents import Change


CHANGES = (
    Change('lookup_exit', '18f02ad19e2c2a1d9e1d55a4e1c0cbf51419151c', '5.7-rc2',
           'net/ipv4/tcp_bpf.c',
           'Receiving a message after a successful socket lookup acquired a reference.',
           'TCP BPF moved an early exit before acquisition and paired sk_psock_get with '
           'sk_psock_put on another exit. Account for each path separately.',
           'A failed lookup or a borrowed reference has no matching put.'),
    Change('lookup_exit', '62b4011fa7bef9fa00a6aeec26e69685dc1cc21e', '5.7-rc2',
           'net/tls/tls_sw.c',
           'A queue test and a successful lookup had shared a conditional.',
           'TLS separated the test for data readiness from the reference test. Even an '
           'empty queue needs a put when lookup succeeded.',
           'Skip the put when no psock was returned.'),
    Change('list_reference', '0408c58be5a475c99b271f08d85859f7b59ec767', '4.12-rc7',
           'net/lapb/lapb_iface.c',
           'A newly created control block gains independent references.',
           'LAPB converted initial count one, hold increment and final put to refcount_t '
           'together. Count the creator, list membership and temporary users separately.',
           'A list that takes ownership without a hold consumes the original reference.'),
    Change('worker_owner', '51f1de79ad8ed3555fd01ae8fd432691d397684b', '4.15-rc9',
           'net/smc/af_smc.c',
           'A listening socket can have work in flight during close.',
           'SMC replaced delayed sock_put work with explicit accounting, distinguishing '
           'passive closing from final release. Identify the owner of each object first.',
           'A worker may own a temporary reference independently of the parent.'),
    Change('worker_wait', '3d502067599f0db12e74e6646aee8728efe3e5be', '4.16-rc4',
           'net/smc/smc_close.c',
           'Closing a listener must wait for its accept worker to finish.',
           'SMC dropped the socket lock around flush_work so the worker could finish. '
           'Synchronize with the worker before freeing a shared dependency.',
           'Worker completion does not show all other socket operations have ended.'),
    Change('acquired_stage', 'fc09785de0a364427a5df63d703bae9a306ed116', '4.14-rc1',
           'drivers/net/wireless/intersil/p54/main.c',
           'Initialization of a subordinate resource follows a fallible operation.',
           'p54 guarded the LED unregister call by the registered state. A setup error '
           'can put the driver on a release path before initialization has completed.',
           'Use a status flag only if it demonstrates acquisition and continued ownership.'),
    Change('minor_lifetime', '2da78092dda13f1efd26edbbf99a567776913750', '3.17-rc3',
           'block/genhd.c',
           'A device number remains observable while open references survive deletion.',
           'Block moved blk_free_devt from del_gendisk to disk_release, keeping the minor '
           'allocated until the last reference. Match the callback context.',
           'Before acquiring the minor, no identifier is owed.'),
    Change('registration_rollback', '72c91ce8523ae5828fe5e4417ae0aaab53707a08', '4.5-rc3',
           'drivers/char/tpm/tpm-chip.c',
           'Character-device registration and device publication can fail separately.',
           'TPM undid cdev_add when device_add failed and avoided device_unregister '
           'after an unsuccessful add. Roll back completed stages in reverse order.',
           'A composite cdev helper may already undo its own partial publication.'),
    Change('skb_metadata', '37a9a8df8ce9de6ea73349c9ac8bdf6ba4ec4f70', '4.1-rc7',
           'net/unix/af_unix.c',
           'Stream and datagram sends need consistent ancillary data initialization.',
           'Unix sockets moved security data setup to unix_scm_to_skb, the shared '
           'initialization helper. Check its return before publishing the buffer.',
           'Only transfer metadata the sending operation actually supports.'),
    Change('first_buffer', '8ba69ba6a324b13e1190fc31e41954d190fd4f1d', '2.6.31-rc5',
           'net/unix/af_unix.c',
           'One sendmsg may enqueue several buffers containing ancillary data.',
           'Unix stream sends tracked fds_sent so descriptors were attached to the first '
           'buffer only. Check which buffer is first if the data loop runs zero times.',
           'Per-buffer credentials have a different lifetime.'),
    Change('poll_admission', 'b532576ed39efe3b351ae8320b2ab67a4c4c3719', '5.7-rc4',
           'fs/io_uring.c',
           'An inline operation is valid on a polling ring but needs no later I/O poll.',
           'io_uring tested req->file as a proxy for pollability after dispatch so buffer '
           'commands could still run. Recheck that proxy for other inline operations.',
           'Asynchronous I/O may require polling for completion.'),
    Change('file_ownership', '95d1c8e5f801e959a89181a2548a3efa60a1a6ce', '5.9-rc1',
           'fs/io_uring.c',
           'A file pointer can survive the end of ownership.',
           'io_uring cleared a file-table slot on replacement failure to prevent later use '
           'of a released file. Verify both reference accounting and pointer invalidation.',
           'Borrowed or fixed files can have different release rules.'),
    Change('requeue', '6bdc8de2e86e717124a715ecc480892a2c331ff5', '4.13-rc1',
           'drivers/infiniband/ulp/ipoib/ipoib_multicast.c',
           'Shutdown encounters delayed work which can requeue itself.',
           'IPoIB used cancel_delayed_work_sync to stop the task because a separate '
           'cancel and flush could leave delayed work pending when the callback runs again.',
           'Check that work may be cancelled and that no required completion is lost.'),
    Change('requeue', '41ff9142df375ac319b1d9fe50d88e4247da6f1a', '4.5-rc1',
           'drivers/media/dvb-frontends/ts2020.c',
           'A periodic callback can outlive the media device being stopped.',
           'TS2020 used cancel_delayed_work_sync before removal to stop statistics polling '
           'while the device was still valid.',
           'It skipped cancellation if polling had never been enabled.'),
    Change('rollback_count', '4c048af708a8d562d02c5a2c8f46e01de6d81e34', '4.6-rc2',
           'drivers/crypto/mxc-scc.c',
           'A loop registered only the prefix before a failed item.',
           'MXC decremented before each unregister to include the first success and exclude '
           'the failed item. Track allocation separately from registration.',
           'Reversing the loop is unnecessary when the same bounds hold in forward order.'),
)


def _references(src, path, added, applied):
    for family, obj in sorted(set(re.findall(r'\b(\w+)_put\((\w+)\);', added))):
        # Separate the lookup contract from paths containing two different
        # resources (e.g. a packet and a socket).
        getter, put = f'{family}_lookup', f'{family}_put'
        calls = rf'\b{obj}\s*=\s*{getter}\('
        if len(re.findall(calls, applied)) >= 2:
            jump = (rf'{calls}[^\n]+\n\s*if \(!{obj}\)\s+goto (\w+);\s+'
                    rf'if \([^\n]*\b{obj}->[^\n]*\)\s+goto \1;\s+{put}\({obj}\);')
            if re.search(jump, applied):
                peers = src.excerpt(path, calls, after=15, count=2)
                contract = src.excerpt(path, rf'(\brelease with {put}\(|\b\w+_hold\(&{obj}->)', count=2)
                if contract and put in peers:
                    yield Observation('lookup_exit',
                                      f'Compare the {getter} callers. Does a successful lookup followed '
                                      f'by queue failure bypass {put}? Distinguish packet disposal from '
                                      'the acquired reference and leave failed lookup alone.',
                                      contract + '\n' + peers)
        hold = rf'\b{family}_hold\({obj}\)'
        if re.search(hold, applied) and re.search(rf'refcount_set\(&{obj}->\w+, 1\)', applied):
            peers = src.excerpt(path, hold, before=2, after=1)
            origin = src.excerpt(path, rf'refcount_set\(&{obj}->', after=2)
            drops = src.excerpt(path, rf'{put}\({obj}\)', before=2, count=3)
            if 'list_add' in peers and 'list_del' in drops and origin:
                yield Observation('list_reference',
                                  'Count creator, list and temporary lookup references. If dropping the '
                                  'creator reference already balances them, keep the draft unchanged.',
                                  '\n'.join((peers, origin, drops)))


def _devices(src, path, added, removed, applied):
    # A newly conditional teardown may also be called before setup has run.
    for family, arg in re.findall(r'\b(\w+)_rm\((\w+->\w+)\);', added):
        call = rf'{family}_rm\({arg}\)'
        setup = rf'{family}_add\({arg}\)'
        if ('!=' in added and re.search(call, removed) and len(re.findall(call, applied)) >= 2
                and re.search(setup, applied)):
            init = src.excerpt(path, setup, before=10, after=10)
            exits = src.excerpt(path, call, before=3, after=2, count=2)
            if 'goto ' in init and 'put_device(' in init and exits.count('_rm(') >= 2:
                evidence = [init, exits]
                note = ''
                # Look for a companion implementing both operations. A
                # template-wide counter cannot establish per-device ownership.
                parts = family.split('_')
                if len(parts) > 2:
                    companion = path.rsplit('/', 1)[0] + '/' + '_'.join(parts[:-1]) + '.c'
                    add = src.excerpt(companion, rf'^int {family}_add\(', after=19)
                    drop = src.excerpt(companion, rf'^void {family}_rm\(', after=13)
                    counters = set(re.findall(r'->(\w+)\+\+', add))
                    if counters.intersection(re.findall(r'--\w+->(\w+)', drop)):
                        evidence += [add, drop]
                        note = ('The helper counts users of a shared key. Check whether a failed '
                                'instance could consume another instance’s count. A matching key '
                                'alone cannot prove that this instance acquired anything. ')
                yield Observation('acquired_stage',
                                  note + f'Compare both {family}_rm sites. Can a setup failure reach release '
                                  f'before {family}_add succeeds? Which site can prove ownership? '
                                  'Check whether release needs this operation at all.', '\n'.join(evidence))

    if ('.release =' in added and 'put_device(' in added and 'kfree(' in added
            and 'ida_simple_get(' in applied):
        free = r'\bida_simple_remove\(\s*&(\w+),\s*MINOR\((\w+->[\w.]+)\)\);'
        pairs = re.findall(free, applied)
        if len(pairs) == 2 and pairs[0] == pairs[1] and not re.search(free, added):
            removals = src.excerpt(path, free, before=3, after=2, count=2)
            if removals:
                yield Observation('minor_lifetime',
                                  'Do surviving device references also require the minor to stay '
                                  'reserved? Compare both IDA releases to the new final release callback.',
                                  removals)
                publish = src.excerpt(path, r'\bcdev_device_add\(', before=15, after=9)
                if 'device_initialize(' in publish and 'goto ' in publish:
                    yield Observation('registration_rollback',
                                      'Trace failures before device initialization, at publication, and '
                                      'after publication. Check partial opens, a single put per initialized '
                                      'device, and no release of an ID that was never acquired.', publish)

    # A manually balanced probe/remove pair may need no further changes.
    for family, obj in re.findall(r'\b(\w+)_free\(&(\w+->\w+)\);', added):
        if 'goto ' not in added or 'return ' not in removed:
            continue
        alloc = src.excerpt(path, rf'{family}_alloc\(&{obj},', after=4)
        release = src.excerpt(path, rf'{family}_free\(&{obj}\)', before=3)
        if alloc and release and 'return ' in alloc:
            yield Observation('acquired_stage',
                              'Check manual cleanup against the matching allocation and normal removal. '
                              'Keep the draft if later setup failures release once and an unsuccessful '
                              'allocation skips release.', alloc + '\n' + release)
    for index in re.findall(r'if \((\w+)-- > 0\)', added):
        if 'break;' in removed and '_unregister_' in added:
            loop = src.excerpt(path, rf'if \({index}-- <= 0\)', before=17, after=6)
            if 'list_for_each_entry_safe' in loop and 'list_del' in loop and f'{index}++;' in loop:
                yield Observation('rollback_count',
                                  'Check zero, partial and full registration. Count unregister calls '
                                  'separately from freeing list nodes. Keep the draft if both counts match.',
                                  loop)


def _sockets(src, path, added, applied):
    for field in sorted(set(re.findall(r'if \(\w+->(\w+)\)', added))):
        if 'lock_sock(' not in added or f'->{field}->ops->' not in added:
            continue
        release = rf'sock_release\((\w+)->{field}\);\s+\1->{field} = NULL;'
        if len(re.findall(release, applied)) < 2:
            continue
        worker = src.excerpt(path, rf'sock_release\(\w+->{field}\);', before=3, after=4, count=4)
        uses = src.excerpt(path, rf'->\w+\b.*->{field}->|return \w+->{field}->ops->', count=4)
        if 'sock_put(' in worker and uses:
            yield Observation('worker_owner',
                              f'Can other callbacks still need {field} after the listener worker '
                              'exits? Compare releasing a dependent socket there with its owner’s '
                              'final close. Keep distinct worker references balanced.',
                              worker + '\n' + uses)

            # Derive the companion source from the caller's actual close symbol.
            owner = src.excerpt(path, rf'sock_release\(\w+->{field}\);', before=8)
            fn = re.search(r'\b(\w+_close)_active\(', owner)
            if fn:
                close = path.rsplit('/', 1)[0] + '/' + fn[1] + '.c'
                sync = src.excerpt(close, r'flush_work\(.*listen', before=4, after=2)
                if sync and 'release_sock(' in sync:
                    yield Observation('worker_wait',
                                      'Verify the owner waits for listener work without holding its '
                                      'socket lock. If this already orders close, avoid introducing '
                                      'unnecessary locking around dependent socket operations.', sync)

    for obj, destructor in re.findall(r'(\w+)->destructor = (\w+);', added):
        init = src.excerpt(path, rf'{obj}->destructor = {destructor};', before=12, after=2)
        helper = re.search(r'\bint (\w+)\(struct scm_cookie\b', init)
        if not helper or 'return err' not in init or f'{helper[1]}(' in added:
            continue
        evidence = [init]
        order = ''
        # Compare the ordinary packet path against the new destructor
        # placement. Late initialization may overwrite an acquired reference.
        pair = src.excerpt(path, rf'{helper[1]}\([^;]*!\w+\);', after=23)
        creds = src.excerpt(path, r'^static void maybe_add_creds\(', after=10)
        if ('get_pid(' in init and 'get_pid(' in creds
                and re.search(r'kfree_skb\(.*?state_lock\(.*?maybe_add_creds\(', pair, re.S)):
            evidence.extend((creds, pair))
            order = ('Trace the ordinary sender’s order from fresh allocation through initialization, '
                     'state lock and optional credentials. Both helpers can take PID references. '
                     'Can late initialization overwrite credentials? Check each new failure exit '
                     'against the resources and locks held at that point. ')
        yield Observation('skb_metadata',
                          order + 'Does installing just the destructor establish the metadata that it '
                          'consumes? Compare the shared initializer and handle its failure before '
                          'publishing the packet.', '\n'.join(evidence))
        calls = src.excerpt(path, rf'{helper[1]}\([^;]*!\w+\);', before=2, after=6)
        following = src.excerpt(path, r'if \(msg->msg_flags & MSG_OOB\)', after=8, count=3)
        if 'kfree_skb(' in calls and 'fds_sent' in calls and 'queue_' in following:
            initial = src.excerpt(path, r'bool fds_sent = false;', before=2, after=3)
            yield Observation('first_buffer',
                              'Check whether any normal payload was queued before the auxiliary '
                              'buffer. Does the callee know whether descriptors have already been '
                              'sent? Preserve both empty-payload and mixed sends and the caller’s '
                              'existing error handling.', '\n'.join(filter(None, (initial, calls, following))))


def inspect(src, path, added, removed, applied, report):
    """Yield independent source witnesses only for draft actions seen here."""
    # The host-directory helper owns a shared reference count.  Show both
    # lifecycle sites when a draft adds a second conditional release so the
    # reviewer can distinguish duplicate cleanup from the special
    # never-added-host case.
    if (path == 'drivers/scsi/hosts.c' and 'scsi_proc_hostdir_rm' in added
            and 'scsi_proc_hostdir_rm' in removed):
        remove = src.excerpt(path, r'void scsi_remove_host\(', after=38)
        release = src.excerpt(path, r'static void scsi_host_dev_release\(', after=24)
        if remove and release and 'scsi_proc_hostdir_rm' in remove:
            yield Observation(
                'proc_cleanup',
                'Trace ownership of the shared procfs host-directory reference across '
                'scsi_remove_host and scsi_host_dev_release. Is the draft adding a second '
                'release after the normal remove path already consumed it? Keep the ordinary '
                'remove path balanced and handle a separately allocated, never-added host '
                'through its creation-state contract rather than a broad state guard.',
                remove + '\n' + release)
    yield from _references(src, path, added, applied)
    yield from _devices(src, path, added, removed, applied)
    yield from _sockets(src, path, added, applied)
    if 'flush_scheduled_work(' in removed:
        for member in re.findall(r'flush_delayed_work\(&[\w>.-]+->(\w+)\)', added):
            queue = src.excerpt(path, rf'schedule_delayed_work\(&\w+->{member},', before=1, after=7)
            callback = src.excerpt(path, rf'{member}\.work\)', after=48)
            if queue and 'container_of(' in callback and re.search(r'\w+_run\(', callback):
                evidence = [queue, callback]
                # A nonterminal callback can invoke the same scheduling entry
                # again.  Expose that restart edge so flush versus synchronous
                # cancellation is an explicit part of the review.
                restart = src.excerpt(path, r'^(?:static )?void device_run\(', after=34)
                if restart and 'schedule_delayed_work' in restart:
                    evidence.append(restart)
                stop = ''
                if 'v4l2_m2m_ioctl_streamoff' in applied and 'v4l2_m2m_job_finish(' in callback:
                    framework = 'drivers/media/v4l2-core/v4l2-mem2mem.c'
                    wait = src.excerpt(framework, r'if \(m2m_ctx->job_flags & TRANS_RUNNING\)', after=6)
                    off = src.excerpt(framework, r'v4l2_m2m_cancel_job\(m2m_ctx\);', after=4)
                    if 'wait_event(' in wait and 'vb2_streamoff(' in off:
                        evidence.extend((wait, off))
                        stop = ('Compare the framework’s per-context abort and wait with the scope '
                                'of the delayed work. Is the current job already complete at stream '
                                'stop? Distinguish a required completion from a requeued callback. ')
                question = (stop + 'Can this callback start another transaction and queue itself? '
                            'Check whether flushing the current instance is sufficient for '
                            'stream shutdown before buffers are removed.')
                if len(evidence) == 3:
                    question += (' The callback invokes the scheduling entry again on its '
                                 'nonterminal path. Distinguish waiting for the current callback '
                                 'from synchronously cancelling future instances, and preserve '
                                 'the completion needed by the framework.')
                yield Observation('requeue', question, '\n'.join(evidence))
    if 'IOPOLL' in added and 'return -EINVAL' in added:
        dispatch = src.excerpt(path, r'IOPOLL\) && req->file\)', before=17, after=1)
        inline = src.excerpt(path, r'\bio_fill_cqe_aux\(target_ctx,', before=15, after=13)
        fn = re.search(r'\bint (\w+)\(struct io_kiocb\b', inline)
        if (fn and fn[1] + '(req,' in dispatch and 'io_iopoll_req_issued(' in dispatch
                and '__io_req_complete(' in inline and fn[1] + '_prep(' in applied):
            yield Observation('poll_admission',
                              'Is the operation invalid, or is only the subsequent poll invalid? '
                              'Trace successful and failed inline completion through the common '
                              'dispatcher. Can you retain the normal operation and its return values?',
                              inline + '\n' + dispatch)
            ownership = src.excerpt(path, r'io_put_file\(req->file\);', before=13, after=1)
            if 'REQ_F_FIXED_FILE' in ownership:
                yield Observation('file_ownership',
                                  'If the file stops being needed before completion, inspect the '
                                  'generic release path. How do you avoid leaking or putting it twice? '
                                  'Respect the separate fixed-file contract.', ownership)
