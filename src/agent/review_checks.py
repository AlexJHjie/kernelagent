"""Review the distribution of a change across the source of an existing draft."""
import re
from pathlib import PurePosixPath
from .guard_evidence import Observation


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
        elif 'menu_skip_mask' in added:
            uses = src.excerpt(path, r'menu_skip_mask &', before=3, after=2, count=3)
            if uses:
                yield Observation('mask_index', 'Does the new width check protect each mask read '
                                  'without excluding valid menu items outside the mask?', uses)

    if '!len' in added and 'sizeof(' in added and 'nla_len(' in applied:
        for count in re.findall(r'\b(\w+) = nla_len\(\w+\) / sizeof\(', applied):
            if f'!{count}' in applied:
                continue
            body = src.excerpt(path, rf'{count} = nla_len\(', before=6, after=17)
            if re.search(r'_alloc\('+count+r'\)', body) and 'ERR_PTR(' in body:
                direct = src.excerpt(path, r'->\w+\[0\]\.\w+->', before=4, after=3, count=2)
                yield Observation('group_count', 'Does the constructor also depend on a nonempty '
                                  'group? Check how it would reject zero before allocating, and '
                                  'whether the present callers already establish that precondition. '
                                  'If an unconditional first-member read relies on this invariant, '
                                  'consider enforcing it at construction as well as validating the '
                                  'input, without losing the detailed input diagnostic.',
                                  (body+'\n'+direct).strip())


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
        splice = src.excerpt(path, r'skb_splice_from_iter\(', before=7, after=10)
        formula = src.excerpt(path, r'copy = .*fraggap.*pagedlen', before=4, after=5)
        if 'msg_iter' in splice and formula and 'goto error' in splice:
            yield Observation('iterator_limit', 'Besides accounting for the fragment gap, verify '
                              'how much data the iterator can still supply at the actual splice. '
                              'Distinguish progress on a short copy from an impossible request.',
                              formula+'\n'+splice)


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
        bypass = src.excerpt(path, r'\w+_basechain_hooks\(net, table->family,$', 9, 10, 3)
        phase = src.excerpt(path, r'flags &= ~\w+_DORMANT;', 10, 6)
        if bypass and phase:
            final = src.excerpt(path, r'->flags \|= \w+_DORMANT;', 6, 3, 2)
            entry = src.excerpt(path, r'if \(table->flags & \w+_DORMANT', 5, 8, 2)
            yield Observation('hook_dispatch', 'Trace enable, disable and rollback through the '
                              'state-aware wrappers versus direct calls. When must the dormant '
                              'state change so a legitimate re-enable is still reachable? '
                              'Compare request-time and commit-time flags when two operations '
                              'are staged together. Is each transition idempotent? Verify the '
                              'restored flags on registration failure and partial rollback.',
                              '\n'.join(filter(None, (bypass, phase, final, entry))))


def inspect(src, path, added, removed, applied, report):
    for query in (metadata, domain, consumers, hooks):
        yield from query(src, path, added, removed, applied)
