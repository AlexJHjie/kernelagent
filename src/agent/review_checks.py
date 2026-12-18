"""Review the distribution of a change across the source of an existing draft."""
import re
from pathlib import PurePosixPath
from .guard_evidence import Observation


def report_anchors(src, report):
    """Expose source witnesses when the crash names a coupled entry point.

    Some drafts edit a nearby symptom while the failing invariant lives in a
    different helper.  These checks use only the crash report and the target
    revision's source.  They ask the reviewer to trace the invariant and do
    not contain an answer patch.
    """
    text = report.lower()

    if ('mt_validate_nulls' in text or 'validate_mm+0x' in text) and 'maple_tree' in text:
        witness = src.excerpt('mm/mmap.c', r'if \(unlock\)\s*$', after=18, count=2)
        if not witness:
            witness = src.excerpt('mm/mmap.c', r'mmap_read_unlock\(mm\)', before=5, after=6)
        if witness and 'validate_mm(mm)' in witness:
            yield Observation(
                'lock_validation',
                'The report reaches Maple Tree validation through the mmap unmap path. '
                'Trace which mmap lock mode protects the VMA tree while validation runs. '
                'Does the validation occur before the optional read unlock on every success '
                'path, and do error paths preserve their existing lock contract? Keep the '
                'debug check coupled to the mutation it verifies.',
                witness)

    if ('z_erofs_decompressqueue_work' in text or 'z_erofs_decompressqueue' in text) \
            and 'erofs' in text:
        witness = src.excerpt('fs/erofs/zmap.c', r'm->clusterofs = le16_to_cpu',
                              before=8, after=8, count=2)
        if witness:
            yield Observation(
                'extent_domain',
                'The report reaches EROFS decompression after parsing an on-disk cluster '
                'index. Check the decoded cluster offset against the logical cluster size '
                'for every non-compact HEAD/plain form before it feeds extent arithmetic. '
                'Keep the valid compact and non-head encodings and use the existing corrupted '
                'metadata error path for an impossible offset.',
                witness)

    if (('udf_setsize' in text or 'udf_extend_file' in text) and 'udf' in text
            and not any(x in text for x in ('udf_get_filelongad', 'udf_current_aext'))):
        witness = src.excerpt('fs/udf/file.c', r'static ssize_t udf_file_write_iter',
                              after=43)
        if witness and 'i_lenAlloc' in witness and '__generic_file_write_iter' in witness:
            yield Observation(
                'write_commit',
                'The report reaches UDF metadata sizing. Trace the inline-file length update '
                'through the generic write result. Is the cached allocation length changed '
                'only after a positive write, including partial writes and expansion failures? '
                'Preserve inode and data-semaphore ordering on every exit.',
                witness)

    if 'xfrm_state_find' in text and 'stack-out-of-bounds' in text:
        witness = src.excerpt('net/xfrm/xfrm_user.c', r'static int validate_tmpl',
                              after=58)
        if witness and 'ut[i].mode' in witness:
            yield Observation(
                'range',
                'The report reaches xfrm state lookup with a user template mode. Check the '
                'mode selector against the table extent before later indexing, while keeping '
                'the existing family compatibility and protocol checks independent. Reject '
                'invalid numeric modes at the admission boundary.',
                witness)


def metadata(src, path, added, removed, applied):
    here = PurePosixPath(path)
    if 'ENOENT' in removed and added.count('== -ENOENT') >= 2:
        calls = re.findall(r'\w+ = (\w+)\(.*?, 0\);\s+(?:if \(\w+ < 0\) {\s+)?if \(\w+ == -ENOENT\)', applied)
        for fn in sorted(set(calls)):
            if calls.count(fn) < 2 or applied.count(fn+'(') < 4:
                continue
            body = src.excerpt(path, rf'^static int {fn}\(', after=6)
            peers = src.excerpt(path, rf'= {fn}\(', before=1, after=4, count=6)
            if 'return ' in body and peers.count(fn) >= 3:
                yield Observation('errno_contract', 'Which callers of this shared helper still '
                                  'receive raw absence? Compare one consistent classification at '
                                  'the producer with repeated local conversions. Avoid duplicate logging.',
                                  body+'\n'+peers)
    elif ('== 0' in added and 'LEVEL' in added and 'ROOT' in applied and
          '!= -ENOENT' in applied and 'submit_block(' in applied):
        caller = src.excerpt(path, r'if \(\w+ != -ENOENT\)', before=4, after=9)
        read = src.excerpt(path, r'= \w+_submit_block\(', before=10, after=8)
        translate = src.excerpt(str(here.with_name('btnode.c')), r'= \w+_translate\(', 2, 5)
        mapping = src.excerpt(str(here.with_name('dat.c')), r'= -ENOENT;', 3, 3)
        if all((caller, read, translate, mapping)):
            yield Observation('errno_contract', 'Trace the expected miss through lookup and '
                              'the shared read operation. Can a failed translation of a required '
                              'node be mistaken for a normal miss? Distinguish cache hits, readahead, '
                              'and genuine misses. Does the new root predicate address this path?',
                              '\n'.join([caller, read, translate, mapping]))
    elif (re.search(r'\b\w+_abort_entry\(', added) and 'return -EINVAL;' in added
          and 'le64_to_cpu(' in added):
        release = src.excerpt(path, r'void \w+_abort_entry\(', after=6)
        if release and 'brelse(' in release:
            yield Observation('paired_abort', 'Is the new failure between prepare and commit '
                              'balanced by the matching abort? Keep if ownership already matches.', release)
        return
    else:
        return
    convert = src.excerpt(str(here.with_name('bmap.c')), r'^static int \w+_convert_error\(', after=12)
    if '-EINVAL' in convert and '-EIO' in convert:
        yield Observation('metadata_error', 'Which internal status signals unusable metadata to '
                          'the block map? Preserve ordinary misses and other errors.', convert)


def domain(src, path, added, removed, applied):
    if 'idr_alloc(' in applied and re.search(r'\*\w+ < 0', added):
        calls = src.excerpt(path, r'= idr_alloc\(', before=1, after=3, count=4)
        client = src.excerpt(path, r'^\s*\w+ = \w+->sq_\w+;', before=10, after=14)
        uapi = src.excerpt('include/uapi/linux/'+PurePosixPath(path).stem+'.h', r'__u32\s+sq_', 6, 3)
        proto = src.excerpt('lib/idr.c', r' \* idr_alloc_u32\(\)', after=23)
        if uapi and client and 'capable(' in applied and ' + 1' in calls:
            gate = src.excerpt(path, r'< .*&& !capable\(', before=2, after=5)
            limits = src.excerpt(path, r'#define \w+_(MIN|MAX)_EPH_', count=2)
            signed = src.excerpt('lib/idr.c', r' \* idr_alloc\(\) -', after=12)
            yield Observation('id_domain', 'Separate the representation needed for allocation '
                              'from admission policy. Evaluate the ORIGINAL signed comparison for '
                              'reserved and high values, including which require privilege. Preserve '
                              'the original capability condition and order exactly. Can allocation '
                              'use a wider domain without changing any permission or mapping?',
                              '\n'.join([uapi, client, signed, limits, gate]))
            if 'inclusive' in proto and 'Return:' in proto:
                yield Observation('id_protocol', 'Check the allocation contract for automatic, '
                                  'reserved and exact requests. Which bound is inclusive, where is the '
                                  'result stored and what is returned on failure? Compare a uniform '
                                  'allocation contract across branches with keeping the narrow API '
                                  'for some branches. Preserve the actual bounds and error mapping.',
                                  calls+'\n'+proto)

    if 'i_size < 0' in added and 'goto ' in added:
        for label in re.findall(r'goto (\w+);', added):
            exit_code = src.excerpt(path, rf'^{label}:', after=5)
            fast = src.excerpt(path, r'kmalloc\(\w+->i_size \+', before=14, after=4)
            if 'BUG' in exit_code and 'i_size >=' in fast:
                yield Observation('signed_extent', 'Is the optimization eligible for this signed '
                                  'length? Compare using the existing generic fallback with introducing '
                                  'a new error that reaches an assertion in debug builds.',
                                  exit_code+'\n'+fast)

    for operand in re.findall(r'(\w+->\w+)\s*<=\s*\d+', added):
        if '1 << '+operand not in applied:
            continue
        fields = re.findall(r'[.>](\w+)\s*=\s*\(1 << '+operand+r'\)', applied)
        if not fields:
            continue
        targets = '|'.join(sorted(set(fields)))
        peers = src.excerpt(path, rf'(?:{targets})\s*=\s*\(1 << \w+\[\d+\]', before=13, after=13, count=3)
        width = src.excerpt(path, rf'hweight\d+\(.*(?:{targets})', before=2, after=1, count=2)
        if peers and width:
            fetch = src.excerpt(path, rf'\b{operand.split("->")[0]} = \w+\(', 3, 10)
            yield Observation('descriptor_paths', 'Find alternate descriptor formats producing '
                              'the same masks. Are both directions checked before consuming the '
                              'descriptor? Review the unit skipped by rejection. If a finder '
                              'can continue scanning within the same endpoint, compare checking '
                              'at its caller before side effects to preserve first-match semantics. '
                              'For a separate loop that supports multiple formats, can invalid '
                              'counts in one candidate hide another usable format? Preserve the '
                              'existing end-of-scan outcome and fallback choices.',
                              peers+'\n'+fetch)
            yield Observation('descriptor_count', 'Derive a count limit from the downstream mask '
                              'width. Distinguish the largest valid count from a bit index.',
                              width+'\n'+src.excerpt(path, rf'1 << {operand}', before=2, after=2, count=2))

    if '<<' in added and re.search(r'(?:>= 32|< 64)', added):
        fallback = src.excerpt(path, r'port_status.*1 <<', before=9, after=3, count=3)
        if 'default:' in fallback and 'switch (wValue)' in applied:
            supported = src.excerpt('include/uapi/linux/usb/ch11.h', r'^#define USB_PORT_FEAT_', count=26)
            if supported:
                peer = src.excerpt('drivers/usb/host/ehci-hub.c',
                                   r'case (?:ClearPortFeature|SetPortFeature|USB_PORT_FEAT_\w+):',
                                   count=20)
                status = src.excerpt('include/uapi/linux/usb/ch11.h',
                                     r'^#define USB_(?:SS_)?PORT_STAT_', count=34)
                yield Observation('mask_index', 'Compare the feature selectors admitted by the '
                                  'default arms with supported operations, speed and the width of '
                                  'the mask. A selector number need not be a writable status bit. '
                                  'Distinguish clearing change indications from setting them, '
                                  'unsupported requests from harmless no-ops, and link changes from '
                                  'read-only status. Use peer handlers as evidence only for the '
                                  'same operation and speed. Preserve deliberate fallthrough.',
                                  '\n'.join(filter(None, (fallback, supported, status, peer))))
                # USB root-hub requests have two independent contracts.  A
                # width check prevents an invalid shift, while the feature
                # selector and USB speed decide which operations are legal.
                # Keep this witness separate so a reviewer does not stop at
                # changing 1 << x to 1U << x or accepting every small x.
                if (path.endswith('drivers/usb/gadget/udc/dummy_hcd.c')
                        and 'USB_PORT_FEAT_' in applied):
                    clear = src.excerpt(path, r'case ClearPortFeature:', before=2, after=38)
                    set_feature = src.excerpt(path, r'case SetPortFeature:', before=2, after=50)
                    if clear and set_feature:
                        yield Observation(
                            'usb_feature_domain',
                            'Separate the shift-width guard from the USB port-feature domain. '
                            'Audit ClearPortFeature and SetPortFeature independently. Which '
                            'selectors are supported for this root-hub emulation, which are '
                            'change bits, and which are forbidden or USB-2/USB-3 specific? '
                            'Reject unsupported selectors instead of letting a default arm '
                            'shift them, while preserving the speed-dependent behavior and '
                            'deliberate fallthrough.',
                            clear + '\n' + set_feature)
        elif 'menu_skip_mask' in added:
            uses = src.excerpt(path, r'menu_skip_mask &', before=3, after=2, count=3)
            if uses:
                yield Observation('mask_index', 'Does the new width check protect each mask read '
                                  'without excluding valid menu items outside the mask?', uses)

    if '!len' in added and 'sizeof(' in added and 'nla_len(' in applied:
        # Accept both an inline conversion and the common declaration-plus-
        # division form (``unsigned int len = nla_len(...); len /= ...``).
        counts = set(re.findall(r'\b(\w+)\s*=\s*nla_len\([^)]*\)', applied))
        counts = {count for count in counts if re.search(
            rf'\b{count}\s*(?:/=|=\s*nla_len\([^)]*\)\s*/=?)\s*sizeof\(', applied)}
        counts.update(re.findall(r'\b(\w+)\s*=\s*nla_len\([^)]*\)\s*/\s*sizeof\(', applied))
        for count in sorted(counts):
            if f'!{count}' in applied and not path.endswith('net/ipv4/nexthop.c'):
                continue
            body = src.excerpt(path, rf'{count} = nla_len\(', before=6, after=17)
            constructor = (src.excerpt(path, r'static struct nexthop \*nexthop_create_group',
                                        after=58)
                          if path.endswith('net/ipv4/nexthop.c') else '')
            allocates_count = re.search(r'_alloc\('+count+r'\)', body)
            reusable_group = (constructor and 'nexthop_grp_alloc(num_nh)' in constructor
                              and 'ERR_PTR(' in constructor)
            if (allocates_count or reusable_group) and ('ERR_PTR(' in body or reusable_group):
                direct = src.excerpt(path, r'->\w+\[0\]\.\w+->', before=4, after=3, count=2)
                witness = (body+'\n'+direct).strip()
                question = ('Does the constructor also depend on a nonempty group? Check how it '
                            'would reject zero before allocating, and whether the present callers '
                            'already establish that precondition. If an unconditional first-member '
                            'read relies on this invariant, consider enforcing it at construction '
                            'as well as validating the input, without losing the detailed input '
                            'diagnostic.')
                if path.endswith('net/ipv4/nexthop.c'):
                    callers = src.excerpt(path, r'\bnexthop_create_group\(', before=6, after=7,
                                          count=4)
                    if constructor:
                        witness += '\n' + constructor
                        question += (' The constructor is a reusable boundary and allocates the '
                                     'group before its first entry is consumed. Verify zero-count '
                                     'defense there even when the current netlink validator rejects '
                                     'empty input, and compare every caller shown.')
                    if callers:
                        witness += '\n' + callers
                yield Observation('group_count', question, witness)


def consumers(src, path, added, removed, applied):
    if 'is_migration_entry(' in added and 'page_mapcount(' in applied:
        for level, cast in (('pte', 'pte_to_swp_entry'), ('pmd', 'pmd_to_swp_entry')):
            code = src.read(path)
            for i, line in enumerate(code):
                if 'page && page_mapcount(page)' not in line:
                    continue
                start = max(0, i-35)
                if any(cast+'(' in s for s in code[start:i]):
                    text = '\n'.join(f'{j+1} {code[j]}' for j in range(start, min(i+4, len(code))))
                    yield Observation('migration_'+level, 'Compare the other '+level.upper()+
                                      ' reporting path. Which entries support a live mapcount '
                                      'for the exclusivity flag? Keep distinct device-private '
                                      'semantics and configuration guards.', path+'\n'+text)
                    break
    if 'skb_transport_header_was_set' in added and 'skb_transport_offset' in removed:
        consumer = src.excerpt('include/linux/skbuff.h', r'static inline .*skb_checksum_start\(', after=5)
        use = src.excerpt('include/linux/skbuff.h', r'CHECKSUM_PARTIAL &&', after=3, count=5)
        pull = src.excerpt(path, r'pull_len > skb_transport_offset', before=6, after=17)
        if 'skb_pull' in pull and consumer and 'CSUM' in pull:
            yield Observation('checksum_field', 'Which position is actually used for checksum '
                              'offload? Does a transport header guarantee that position? '
                              'Check when the checksum metadata is meaningful.', consumer+'\n'+use)
            yield Observation('pull_order', 'Trace the change in the data pointer at the pull. '
                              'At which point is the remaining checksum range meaningful?', pull)

    if 'rtx_queue_empty(' in added and 'return -EPERM' in added:
        options = src.excerpt(path, r'case \w+_REPAIR_OPTIONS:', before=4, after=10)
        stats = src.excerpt('include/linux/tcp.h', r'\bbytes_sent;', before=1, after=6)
        if options and stats:
            yield Observation('monotone_state', 'Can a temporary empty queue distinguish a new '
                              'connection from a drained one? Check the lifetime counter and the '
                              'state gate for changing negotiated options.', options+'\n'+stats+'\n'+
                              src.excerpt(path, r'->bytes_sent = 0;', before=3, after=3))

    if 'goto ' in added and 'return ' in removed:
        for var in re.findall(r'return (\w+);', removed):
            stat = src.excerpt(path, rf'_add_long\({var},', before=4, after=5, count=4)
            if stat and f'{var} < 0' in stat and f'return {var};' in stat:
                yield Observation('error_count', 'Is a failed read status a byte count? Check the '
                                  'failure counter separately from accounting for successfully read '
                                  'data. Preserve the new common cleanup.', stat)
    if 'fraggap' in added and 'pagedlen' in added:
        # The allocation branch and the splice branch are separate.  A
        # negative copy can first be produced while the new skb is filled,
        # then the same local is consumed later by MSG_SPLICE_PAGES.  Keep
        # both exact source sites in the witness so a revision cannot invent
        # a guard beside the allocation setup and miss the loop accounting.
        splice = src.excerpt(path, r'skb_splice_from_iter\(', before=7, after=12)
        formula = src.excerpt(path, r'^\s*copy = datalen - transhdrlen - fraggap - pagedlen;',
                              before=7, after=10)
        if not formula:
            formula = src.excerpt(path, r'copy = .*fraggap.*pagedlen', before=4, after=5)
        splice_branch = src.excerpt(path, r'^\s*} else if \(flags & MSG_SPLICE_PAGES\)',
                                    before=3, after=13)
        if 'msg_iter' in splice and formula and 'goto error' in splice:
            peer = (src.excerpt('net/ipv6/ip6_output.c', r'copy = datalen - transhdrlen - fraggap - pagedlen;',
                                before=7, after=15)
                    if getattr(src, 'ws', None) is not None else '')
            peer_splice = (src.excerpt('net/ipv6/ip6_output.c', r'skb_splice_from_iter\(', before=9, after=12)
                           if getattr(src, 'ws', None) is not None else '')
            question = ('Verify the remaining iterator length at the point data is consumed. '
                        'Distinguish an impossible request from progress on a short copy. '
                        'Compare the signed length and offset accounting in both protocol '
                        'families. Preserve valid linear and zero-copy paths and use the '
                        'existing error and rollback conventions of each consumer.')
            witness = '\n'.join(filter(None, (formula, splice_branch, splice, peer, peer_splice)))
            yield Observation('iterator_limit', question, witness)


def hooks(src, path, added, removed, applied):
    if 'DORMANT' in added and 'unregister_net_hook' in added and 'dev_net(' in applied:
        phase = src.excerpt(str(PurePosixPath(path).with_name('nf_tables_api.c')),
                            r'\b\w+_pre_exit_net\(', after=6)
        notify = src.excerpt(path, r'\.net\s*= dev_net\(', 8, 12)
        guard = src.excerpt('include/net/net_namespace.h', r'int check_net\(', after=4)
        if 'release_hooks' in phase and 'UNREGISTER' in notify and guard:
            yield Observation('net_exit', 'Is a late per-table flag sufficient during namespace '
                              'exit? Compare an event-level lifetime check with changing unrelated '
                              'table state. Preserve ordinary notifications.', notify+'\n'+guard)
            yield Observation('hook_owner', 'Has a pre-exit path taken responsibility for all '
                              'hook removals? Reconcile any older comments with the current order '
                              'for both single and multiple hooks.', phase+'\n'+
                              src.excerpt(path, r'if \(n > 1\)', 2, 14))
    elif 'ops_unregister' in added and 'ops_register' in removed and 'DORMANT' in applied:
        phase = src.excerpt(path, r'flags &= ~\w+_DORMANT;', 10, 6)
        if phase:
            final = src.excerpt(path, r'->flags \|= \w+_DORMANT;', 6, 3, 2)
            entry = src.excerpt(path, r'if \(table->flags & \w+_DORMANT', 5, 8, 2)
            callback = src.excerpt(path, r'if \(basechain->type->ops_(?:register|unregister)\)',
                                   before=4, after=8, count=3)
            calls = src.excerpt(path, r'\bnft_(?:register|unregister)_basechain_hooks\(',
                                before=2, after=6, count=4)
            evidence = '\n'.join(filter(None, (phase, final, entry, callback, calls)))
            yield Observation('hook_dispatch', 'Trace enable, disable and rollback through the '
                              'state-aware wrappers versus direct calls. When must the dormant '
                              'state change so a legitimate re-enable is still reachable? '
                              'Compare request-time and commit-time flags when two operations '
                              'are staged together. Is each transition idempotent? Verify the '
                              'restored flags on registration failure and partial rollback. '
                              'The helper is called directly by table enable and disable paths '
                              'that do not pass through the public table/chain wrapper. Keep the '
                              'custom ops_register and ops_unregister contract consistent at every '
                              'caller, including partial rollback, instead of moving a callback '
                              'check into only one helper.', evidence)


def lifecycle_contracts(src, path, added, removed, applied, report):
    """Expose source contracts for asynchronous and staged initialization edits.

    These checks deliberately describe ownership and state transitions.  They do
    not prescribe a historical patch, which keeps the target-side evidence
    usable when the draft fixed a nearby symptom or changed the wrong layer.
    """
    if path == 'drivers/char/hw_random/virtio-rng.c' and (
            'wait_for_completion' in removed or 'cleanup' in removed
            or 'register_buffer' in added):
        read = src.excerpt(path, r'static int virtio_read\(', after=42)
        cleanup = src.excerpt(path, r'static void virtio_cleanup\(', after=12)
        callback = src.excerpt(path, r'static void random_recv_done\(', after=18)
        if read and cleanup and callback:
            yield Observation(
                'async_cleanup',
                'Trace the hwrng buffer owner through an interrupted read, device removal and '
                'the receive callback. Does cleanup wake a waiter that still owns the request, '
                'and can the read distinguish wakeup from data arrival without copying into a '
                'dead caller buffer? Preserve the callback queue contract and the normal byte '
                'count for successful reads.',
                '\n'.join((read, cleanup, callback)))

    if path.startswith('drivers/media/usb/dvb-usb/') and (
            'goto ' in added or 'dvb_usb_device_exit' in added):
        init = src.excerpt(path, r'\b(?:static )?int m920x_probe\(', after=44)
        shared = src.excerpt('drivers/media/usb/dvb-usb/dvb-usb-init.c',
                             r'\bstatic int dvb_usb_adapter_init\(', after=52)
        if init and shared:
            yield Observation(
                'partial_init',
                'Map each initialization stage to the owner that releases it on a partial '
                'failure. Compare probe setup with adapter stream, DVB and frontend stages. '
                'Does an error path undo exactly the stages acquired by that caller, including '
                'a failure after a shared adapter was initialized? Preserve the first error and '
                'avoid double cleanup across nested callers.',
                init + '\n' + shared)

    if path == 'net/netlink/genetlink.c' and 'attrbuf' in (added + removed):
        parser = src.excerpt(path, r'genl_family_rcv_msg_attrs_parse\(', after=45)
        family = src.excerpt('include/net/genetlink.h', r'struct genl_family \{', after=42)
        dump = src.excerpt(path, r'struct genl_start_context \{', after=34)
        if parser and family and dump:
            yield Observation(
                'shared_attrbuf',
                'Trace attribute-array ownership across synchronous requests, parallel requests '
                'and dumps that outlive the family lock. Is the storage shared by a family or '
                'allocated for each parser invocation? Check every success, parse-error and dump '
                'completion path for exactly one free, while keeping zero-attribute families valid.',
                '\n'.join((parser, family, dump)))

    if path == 'fs/nilfs2/inode.c' and 'nilfs_is_metadata_file_inode' in added:
        body = src.excerpt(path, r'\bint nilfs_read_inode_common\(', after=55)
        helper = src.excerpt(path, r'\bnilfs_is_metadata_file_inode\(', before=3, after=6)
        if body and helper:
            yield Observation(
                'metadata_inode',
                'Check the invariant for a metadata inode at the point where its mode is decoded. '
                'Which error class tells the caller that on-disk metadata is corrupt, and which '
                'ordinary stale or I/O errors must remain distinguishable? Keep validation before '
                'later field use without changing the inode lifecycle or error propagation.',
                body + '\n' + helper)

    if path == 'net/ethtool/bitset.c' and (
            'DIV_ROUND_UP' in added or 'attr_nwords' in added or 'BITSET_SIZE' in added):
        compact = src.excerpt(path, r'\bethnl_compact_sanity_checks\(', after=48)
        policy = src.excerpt(path, r'bitset_policy\[', after=20)
        header = src.excerpt('net/ethtool/bitset.h', r'BITSET_SIZE|MAX_BITSET', after=8)
        if compact and policy:
            yield Observation(
                'bitset_bound',
                'Separate the bit-count admission bound from the rounded word calculation and '
                'the input value-length check. Can an accepted count overflow the arithmetic or '
                'make the compact value exceed the intended protocol limit? Enforce the contract '
                'at the policy boundary and preserve valid noncompact attributes.',
                '\n'.join(filter(None, (compact, policy, header))))

    if path == 'net/smc/af_smc.c' and ('lock_sock' in added or 'clcsock' in added):
        name = src.excerpt(path, r'\bstatic int smc_getname\(', after=34)
        worker = src.excerpt(path, r'\bstatic void smc_tcp_listen_work\(', after=44)
        if name and worker:
            yield Observation(
                'socket_worker',
                'Trace the clcsock reference across the listener worker, getname and close '
                'paths. Does a temporary socket lock establish ownership, or is a worker-held '
                'reference released before the worker stops using the socket? Check both active '
                'and error exits, and preserve the state check without introducing a new lock '
                'ordering cycle.',
                name + '\n' + worker)

    if path == 'fs/ntfs3/super.c' and 'sectors_per_clusters' in (added + removed):
        decoder = src.excerpt(path, r'\btrue_sectors_per_clst\(', after=26)
        caller = src.excerpt(path, r'\bsct_per_clst\s*=', before=3, after=18)
        if decoder and caller:
            yield Observation(
                'boot_encoding',
                'Derive the valid encoded exponent range from the one-byte on-disk field and '
                'the maximum cluster size. Reject values that would produce a negative or '
                'oversized shift, then follow the mount failure path. Preserve ordinary positive '
                'sector counts and distinguish an invalid sentinel from a valid power of two.',
                decoder + '\n' + caller)

    lowered = report.lower()
    if path == 'lib/maple_tree.c' and 'maple' in lowered:
        validate = src.excerpt('mm/mmap.c', r'\bvalidate_mm\(mm\)', before=7, after=6, count=2)
        if validate:
            yield Observation(
                'validation_scope',
                'The crash reaches a maple-tree validation path, so check the lifetime of the '
                'mm lock around validation as well as the local node index. Which invariants are '
                'safe to inspect after detaching the tree, and which require the mmap lock? Keep '
                'debug validation ordered with the lock and preserve the unlock-on-error paths.',
                validate)
    if path != 'fs/erofs/zmap.c' and 'erofs' in lowered:
        zmap = src.excerpt('fs/erofs/zmap.c', r'legacy_load_cluster_from_disk\(', after=46)
        if zmap:
            yield Observation(
                'reported_site',
                'The report identifies an EROFS compressed-mapping path. Compare the draft file '
                'and its failure site with the parser that consumes the on-disk cluster offset. '
                'Before changing an allocator or unrelated subsystem, verify that the edited '
                'layer owns the reported invariant and that malformed metadata reaches the '
                'filesystem error path.',
                zmap)


def inspect(src, path, added, removed, applied, report):
    for query in (metadata, domain, consumers, hooks):
        yield from query(src, path, added, removed, applied)
    yield from lifecycle_contracts(src, path, added, removed, applied, report)
