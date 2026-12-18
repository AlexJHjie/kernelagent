"""Source gate for abstract Linux precedents after strict ancestry verification.

Each match connects an operation visible in signed changed lines to a
corresponding obligation in numbered target C source. A role alone never
admits a transfer. The returned descriptions are audit signals, not edits.
"""

import re


def _code(lines):
    """Ignore prose, quoted strings, paths and diff context as operational evidence."""
    text = "\n".join(lines)
    text = re.sub(r'/\*[\s\S]*?(?:\*/|\Z)|//[^\n]*|"(?:\\.|[^"\\])*"', ' ', text)
    # Context fragments can start halfway through a block comment.
    text = re.sub(r'(?m)^[ \t]*\*(?:[ \t]|/)[^\n]*', '', text)
    return " ".join(text.split())


def _targets(witness):
    """Do not assemble an operation from unrelated files in one witness."""
    paths = {}
    path = ""
    for line in witness.splitlines():
        match = re.match(r'^(\d+)\s+(.*)', line)
        if re.fullmatch(r"[\w./+-]+\.[ch]", line):
            path = line
        elif match:
            paths.setdefault(path, {})[int(match[1])] = match[2]
    for numbered in paths.values():
        yield _code(numbered[n] for n in sorted(numbered))


def _has(text, *patterns):
    return all(re.search(pattern, text) for pattern in patterns)


def _signals(role, added, removed, source):
    """Check both sides of a typed transfer, preserving the target API contract."""
    if role == "invalid_state":
        # Only the lock-balanced admission decision transfers. The predicate
        # and error code remain those of the local lifecycle.
        if (_has(added, r"\bif\s*\([^;{}]*\)\s*\{\s*release_sock\([^)]+\);\s*return -E\w+;")
                and _has(source, r"\block_sock\((\w+)\);.*?\brelease_sock\(\1\);",
                         r"\bif\s*\([^;{}]*->sk_state\s*[!=]=\s*\w+\)",
                         r"->sk_state\s*=\s*\w+;")):
            yield "socket admission before a locked state change"
            yield "early rejection must balance the socket lock"

    elif role == "error_exit":
        # An RCU unlock is not a socket unlock. What can transfer is a
        # *status-preserving exit topology* when both functions already have
        # recognizable acquisition and release boundaries.
        if (_has(removed, r"\breturn\s+\w+\s*;")
                and _has(added, r"rcu_read_lock\(\);", r"goto (\w+);.*?\1:\s*rcu_read_unlock\(\);\s*return \w+;")
                and _has(source, r"\bif\s*\([^;{}]*\)\s*goto (\w+);.*?\1:\s*release_sock\([^;]+\);\s*return \w+;",
                         r"\brelease_sock\([^;]+\);", r"\b\w+\s*=\s*-E\w+;")):
            yield "multiple error branches converge on one guarded release"
            yield "return the operation status after unlocking"

    elif role == "release_owner":
        # Require an owned storage slot in teardown. A callback completion,
        # file-owner permission check or queue stop is not a slot destructor.
        if re.search(r"\b(?:cb_context|completion|dev_check_owner|transfer_ownership)\b", source):
            return
        if (_has(added, r"\bkfree(?:_skb)?\((\w+->\w+)\);\s*\1\s*=\s*NULL;")
                and _has(source, r"\b\w+_(?:free|destroy|release|close)\s*\(",
                         r"\bkfree(?:_skb)?\([^;]*->\w+\);",
                         r"\b(?:for|while)\s*\(|\bif\s*\([^;]*->\w+\)")):
            yield "terminal cleanup of an owned pointer stored in an object"
            yield "release each still-owned slot once"

    elif role == "skb_header":
        if (_has(added, r"\bskb_reset_mac_header\s*\(")
                and _has(source, r"\beth_hdr\s*\(|\bskb_mac_header\s*\(",
                         r"\bskb_mac_header_was_set\s*\(")
                and not re.search(r"\b(?:skb_pull|__skb_pull|eth_type_trans)\s*\(", source)):
            yield "Ethernet access depends on a valid saved MAC header offset"

    elif role == "metadata_inode":
        # Transfer the role-specific representation check only. A regular-file
        # condition from another filesystem cannot define local metadata flags.
        if (_has(added, r"(?:metadata|journal|xattr)_\w*inode\s*\(",
                 r"\bS_IS\w+\([^)]*->i_mode\)", r"\breturn -E\w+;")
                and _has(source, r"\b\w+_iget\w*\s*\(",
                         r"(?:EA_INODE|METADATA_INODE|JOURNAL_INODE|XATTR_INODE)",
                         r"\b(?:IS_ERR|PTR_ERR)\s*\(")):
            yield "a dedicated metadata inode has stricter representation constraints"
            yield "validate its role at decode and propagate corruption errors"

    elif role == "allocation_failure":
        # A warning policy is evidence for a recoverable, variable allocation
        # only. It says nothing about in-lock progress or retry after a split.
        if (_has(added, r"\bWARN\w*\([^;]*__GFP_NOWARN", r"\b\w+\s*>\s*\w+_MAX\b")
                and _has(source, r"\b(?:k|kv|v)(?:c?alloc|malloc|malloc_array|zalloc)\w*\s*\(\s*\w+(?:->\w+)?\s*,",
                         r"\bGFP_\w+\b", r"\bif\s*\(![^;{}]+\)\s*return -ENOMEM;")
                and not re.search(r"\b(?:GFP_ATOMIC|__GFP_NOFAIL|__GFP_NOWARN|BUG_ON|spin_lock\w*)\b", source)):
            yield "variable allocation with caller-selected GFP policy"
            yield "warning policy is independent of a recoverable allocation failure"

    elif role == "range":
        # Learn selector-domain admission only when the destination exposes a
        # corresponding upper bound. A parser's negative sentinel, an MTU
        # and a netlink payload size are different domains.
        if (_has(added, r"if\s*\([^;{}]*\.\w+\s*>=?\s*[A-Z]\w*_MAX\)\s*return -EINVAL;")
                and _has(source, r"\b(\w+)\s*<\s*0\s*\|\|\s*\1\s*>\s*max_\1\b",
                         r"\bmax_\w+\s*=\s*\w+;", r"\breturn -EINVAL;")
                and not re.search(r"\b(?:Opt_err|NLA_POLICY_MAX|ALIGN|round_down)\b", source)):
            yield "reject a selector beyond its consumer-defined upper bound"
            yield "retain the local inclusive bound and independent compatibility checks"

    elif role == "mapping_range":
        # Compare quantities in one unit before computing a residual. A
        # shortening or splitting fix does not establish rejection semantics.
        if (_has(added, r"\bif\s*\(\w+\[\d+\]\s*<\s*\d+\)\s*goto (\w+);"
                 r".*?if\s*\(\w+\s*<\s*\w+\)\s*goto \1;")
                and _has(source, r"\b(\w+)\s*>\s*(\w+)\s*\|\|\s*[^;{}]+>\s*\2\s*-\s*\1\b",
                         r"\b(?:bio_sectors|bdev_nr_sectors|blk_rq_sectors)\s*\(")
                and not re.search(r"\b(?:min_t|clamp_t|DIV_ROUND_UP)\s*\(", added)):
            yield "reject insufficient capacity before computing a remaining range"
            yield "bound the complete request without clipping or splitting"

    elif role == "diagnostic":
        # A deleted warning with no replacement proves no diagnostic policy.
        # Retain useful reporting and all of the target's failure behavior.
        if (_has(added, r"\b\w*(?:print_stack|warn|diagnos\w*)\s*\(",
                 r"case -E\w+:.*?return false;.*?return true;")
                and _has(source, r"\bWARN\w*\s*\(", r"\breturn -EFAULT;",
                         r"\b\w+\s*<\s*\w+->vm_start\b")
                and not re.search(r"\b(?:BUG_ON|VM_BUG_ON|panic)\s*\(", source)):
            yield "separate ordinary input failure from stack diagnostics"
            yield "preserve the caller-visible error"

    elif role == "group_count":
        if (_has(added, r"\bif\s*\(!\w+\)\s*\{[^}]*-EINVAL;[^}]*parse_error\(")
                and _has(source, r"=\s*nla_len\([^;]+\)\s*/\s*sizeof\s*\(",
                         r"->\w+\[0\]\.", r"\w+_alloc\(\w+\)")
                and not re.search(r"\b(?:NLM_F_DUMP|NLM_F_REPLACE)\b", source)):
            yield "nonempty parse result before constructing member-dependent state"


def transfer_support(item, change, witness):
    """Return operational support for one abstract role, or abstain.

    Call only after the selector has verified the historical revision and
    target role. Neither operation prose nor historical identifiers can supply
    missing code evidence. A different role requires its own transfer rule.
    """
    if not change or not witness or len(item.operation_set) != 1:
        return ()
    added = _code(line[1:] for line in change.splitlines()
                  if line.startswith("+") and not line.startswith("+++"))
    removed = _code(line[1:] for line in change.splitlines()
                    if line.startswith("-") and not line.startswith("---"))
    if not added or added == removed:
        return ()
    return tuple(dict.fromkeys(signal for source in _targets(witness)
                               for signal in _signals(item.operation_set[0], added, removed, source)))
