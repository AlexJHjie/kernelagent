"""Source contracts for storage, virtual memory and variable-size I/O.

Match an edit or a failing call path, then require witnesses at the owner
of the state and its consumers. Sites with no postcondition are evidence
only. The postconditions test local, observable properties of the applied
tree and are intentionally independent of review scores.
"""

from .contract_checks import Rule, Site


def absent(pattern):
    """Require the specified operation to be absent throughout the function."""
    return rf"\A(?![\s\S]*(?:{pattern}))"


_BTRFS_EXTENTS = "fs/btrfs/extent-tree.c"
_DIO = "fs/iomap/direct-io.c"
_NILFS_INODE = "fs/nilfs2/inode.c"
_NILFS_SEGMENT = "fs/nilfs2/segment.c"
_EXT4_SUPER = "fs/ext4/super.c"
_EXT4_INODE = "fs/ext4/inode.c"
_REPLAY_IMPORT = r"s_mount_state\s*=\s*le16_to_cpu\(es->s_state\);"
_SYNC_POLL = r"\bbio_poll\("


# Trace the failing buffer consumer to destructive block-device operations.
_BLOCK_DEV = "fs/block_dev.c"
_BLOCK_IOCTL = "block/ioctl.c"
_EXT4_JOURNAL = "fs/ext4/ext4_jbd2.c"
_BLOCK_ANCHOR = "ext4_mb_mark_diskspace_used"
_BLOCK_EDIT = r"bd_inode->i_mapping|ext4_check_bdev_write_error"
_BLOCK_DISPATCH = r"\bblkdev_issue_(?:discard|zeroout)\s*\("
_TRUNCATE = r"\btruncate_inode_pages_range\s*\("
_RANGE_CALL = r"\b\w*(?:truncate|claim|invalidate)\w*\s*\("
_BLOCK_CALLERS = ((_BLOCK_IOCTL, "blk_ioctl_discard"), (_BLOCK_IOCTL, "blk_ioctl_zeroout"),
                  (_BLOCK_DEV, "blkdev_fallocate"))
_CLAIM_FAILURE = (r"\A(?:(?!" + _BLOCK_DISPATCH + r")[\s\S])*?\b(\w+)\s*=\s*"
                  + _RANGE_CALL + r"[^;]*;\s*"
                  r"if\s*\(\1(?:\s*<\s*0)?\)\s*\{?\s*return\s+\1;[\s\S]*" + _BLOCK_DISPATCH)
# One bounded helper must acquire and release the same temporary claim without
# dispatching I/O. Require evidence at each caller independently as well.
_NARROW_HELPER = (
    r"^(?:static\s+)?int\s+\w+\(struct block_device \*bdev,\s*fmode_t\s+(\w+),[^;{}]*\)\s*\{"
    r"(?:(?!^\}|" + _BLOCK_DISPATCH + r")[\s\S])*?if\s*\(\s*!\(\1\s*&\s*FMODE_EXCL\)\s*\)\s*\{"
    r"[^{}]*?\b(\w+)\s*=\s*bd_prepare_to_claim\(bdev,\s*([\w>.-]+),\s*(\w+)\);"
    r"\s*if\s*\(\2\)\s*return\s+\2;\s*\}\s*" + _TRUNCATE +
    r"[^;]+;\s*if\s*\(\s*\3\s*\)\s*bd_abort_claiming\(bdev,\s*\3,\s*\4\);"
    r"\s*return\s+0;\s*\}")
_EXCLUSIVE_CLAIM = Rule(
    "exclusive_claim", _BLOCK_ANCHOR,
    (Site(_BLOCK_DEV, "bd_prepare_to_claim", r"bd_may_claim\(|whole->bd_claiming|prepare_to_wait\("),
     Site(_BLOCK_DEV, "bd_abort_claiming", r"bd_clear_claiming\("),
     Site("include/linux/blkdev.h", "", r"bd_prepare_to_claim\(|invalidate_bdev\(|sync_blockdev\("),
     Site(_EXT4_JOURNAL, "ext4_journal_check_start", r"might_sleep\(|ext4_forced_shutdown\("),
     Site(_EXT4_JOURNAL, "__ext4_journal_get_write_access", r"ext4_check_bdev_write_error\("),
     Site(_BLOCK_DEV, "", r"^void invalidate_bdev\(|EXPORT_SYMBOL\(invalidate_bdev\)", _NARROW_HELPER),
     *(Site(path, fn, _TRUNCATE + r"|invalidate_inode_pages2_range\(",
            r"\A(?![\s\S]*" + _TRUNCATE + r")(?=[\s\S]*" + _RANGE_CALL + r"\s*bdev,\s*" +
            (r"file->f_mode" if fn == "blkdev_fallocate" else "mode") + r",\s*start,)")
       for path, fn in _BLOCK_CALLERS)),
    "A competing claimant can wait on the whole device. Centralize the temporary claim around "
    "destructive cache truncation only. Release it with the same holder and containing device "
    "before any discard or zero operation. Check the shared block header and its configuration "
    "branches. The open mode for fallocate comes from the file, independently of allocation flags.",
    "An existing exclusive handle needs no temporary claim. Preserve final fallocate invalidation. "
    "The draft moved ext4 write-error reporting to journal start. Restore its original timing "
    "unless there is independent evidence requiring that unrelated policy change.",
    changed=_BLOCK_EDIT)
_BLOCK_ERROR_EXIT = Rule(
    "error_exit", _BLOCK_ANCHOR,
    tuple(Site(path, fn, _BLOCK_DISPATCH + r"|return -EINVAL;|return error;", _CLAIM_FAILURE)
          for path, fn in _BLOCK_CALLERS),
    "A claim failure must stop the range operation before destructive truncation or device I/O. "
    "At all three callers return the exact error from the shared cache operation before dispatch.",
    "Keep argument validation, independent operation errors and the final fallocate cache check.",
    changed=_BLOCK_EDIT)

# Separate refill policy from recovery after a partial range update.
_BITS = "fs/btrfs/extent-io-tree.c"
_BIT_ANCHOR = r"fs/btrfs/extent-io-tree\.c"
_RANGE_FNS = ("__clear_extent_bit", "__set_extent_bit")
_ATOMIC = r"\bprealloc\s*=\s*alloc_extent_state_atomic\s*\(\s*prealloc\s*\)\s*;"
_RETRY = r"\s*if\s*\(\s*!\s*prealloc\s*\)\s*\{?\s*goto\s+search_again;"
_ALL_RESTART = (r"\A(?![\s\S]*(?:-ENOMEM|BUG_ON\s*\(\s*!\s*prealloc\s*\)))"
                r"(?=[\s\S]*" + _ATOMIC + r")(?![\s\S]*" + _ATOMIC + r"(?!" + _RETRY + r"))"
                r"(?=[\s\S]*search_again:[\s\S]*?spin_unlock\(&tree->lock\);[\s\S]*?goto again;)")
# Allow explanatory comments, but never a second condition restricting refill.
_MASKED = (r"\A(?![\s\S]*__GFP_NOFAIL)(?=[\s\S]*\bagain:\s*if\s*\(!prealloc\)(?:\s*\{)?"
           r"(?:\s|/\*(?:(?!\*/)[\s\S])*\*/|//[^\n]*\n)*"
           r"prealloc\s*=\s*alloc_extent_state\(mask\);\s*\}?\s*spin_lock\(&tree->lock\);)"
           r"(?=[\s\S]*search_again:[\s\S]*?spin_unlock\(&tree->lock\);\s*"
           r"if\s*\(gfpflags_allow_blocking\(mask\)\)\s*cond_resched\(\);\s*goto again;)")
_RETRY_RULE = Rule(
    "allocation_failure", _BIT_ANCHOR,
    (Site(_BITS, "try_lock_extent", r"__set_extent_bit\(|-EEXIST|return 1;"),
     Site(_BITS, "lock_extent", r"__set_extent_bit\(|-EEXIST|return err;"),
     *(Site(_BITS, fn, r"alloc_extent_state_atomic\(|split_state\(|insert_state|search_again:|goto again;",
            _ALL_RESTART) for fn in _RANGE_FNS)),
    "Trace partial updates across all splits and insertions. try_lock_extent treats every result "
    "except a conflict as success. An allocation miss cannot become a new partial-update error. "
    "At every missed atomic allocation in clear and set, follow search_again to drop the lock, "
    "replenish and revalidate the remaining range. Replace the draft's early error exits too.",
    "Preserve conflict reporting and split invariants. A retry can still stall under sustained "
    "pressure. Document that limit without substituting a new result callers cannot handle.",
    changed=r"!prealloc")
_POLICY_RULE = Rule(
    "allocation_policy", _BIT_ANCHOR,
    (Site(_BITS, "alloc_extent_state_atomic", r"if \(!prealloc\)|GFP_ATOMIC"),
     *(Site(_BITS, fn, r"gfpflags_allow_blocking|alloc_extent_state\(mask\)|spin_lock|cond_resched",
            _MASKED) for fn in _RANGE_FNS)),
    "Refill a missing reserve before locking under the caller's mask in both update functions, "
    "including nonblocking callers. Preserve the separate scheduler guard after unlocking.",
    "Keep allocation flags intact. Do not force sleeping or guaranteed allocation.", changed=r"!prealloc")


RULES = (
    _EXCLUSIVE_CLAIM, _BLOCK_ERROR_EXIT,

    Rule("poll_admission", r"\bbio_poll\b", (
        Site(_DIO, "iomap_dio_submit_bio", r"IOCB_HIPRI", r"!is_sync_kiocb\("),
        Site(_DIO, "__iomap_dio_rw", r"is_sync_kiocb|bio_poll\(", absent(_SYNC_POLL)),
        Site("fs/iomap/direct-io.c", "__iomap_dio_rw",
             r"wait_for_completion = true|dio->wait_for_completion =|WRITE_ONCE\(iocb->private|IOMAP_DIO_FORCE_WAIT"),
        Site("fs/iomap/direct-io.c", "iomap_dio_bio_end_io",
             r"atomic_dec_and_test|WRITE_ONCE\(dio->iocb->private")), "Distinguish the I/O request's intrinsic synchronous type at submission from the local "
       "decision to wait. An asynchronous request can also force a wait, and fallback can change "
       "that decision after submission. Use the request type and polling hint to determine poll "
       "eligibility. A synchronous completion loop must sleep without touching a potentially "
       "completed bio.",
       "Keep asynchronous poll eligibility even for forced waits. Audit H0 changes to pointer "
       "publication and completion ownership against the original final-reference transition. "
       "Preserve its ordering and the late fallback decisions.",
       changed=r"poll_bio|iocb->private"),
    Rule("worker_wait", r"\bbio_poll\b", (
        Site("block/fops.c", "__blkdev_direct_IO_simple", _SYNC_POLL,
             r"submit_bio_wait\("),
        Site("mm/page_io.c", "swap_readpage", r"REQ_POLLED|bio_poll\(",
             absent(r"REQ_POLLED|bio_poll\(")),
        Site("block/fops.c", "__blkdev_direct_IO_simple",
             "bi_private =|bi_end_io =|bio_release_pages|bio_uninit"),
        Site("block/bio.c", "submit_bio_wait",
             "bi_private =|bi_end_io =|REQ_SYNC|return blk_status_to_errno"),
        Site("mm/page_io.c", "swap_readpage",
             r"bi_end_io =|bio_get\(|bio_put\(")), "Compare the stack bio's private callback and wait loop with the existing synchronous "
       "submission helper. Use the helper when it owns both callback and wait, removing redundant "
       "setup while retaining caller-owned release and accounting. For swap, preserve its "
       "specialized end-I/O and lifetime handling and make the synchronous waiter sleep without "
       "polling.",
       "An earlier wait loop may have a different completion owner. Preserve asynchronous swap "
       "reads, page completion, write accounting and error handling.",
       changed=r"poll_bio|iocb->private"),
    Rule("mapping_range", r"\bzram_submit_bio\b", (
        Site("block/blk-core.c", "bio_check_eod", r"nr_sectors && maxsector",
             r"nr_sectors\s*&&\s*\(\s*nr_sectors\s*>\s*maxsector"),
        Site("block/blk-core.c", "", r"if \(unlikely\(bio_check_eod\("),
    ), "Enforce the device capacity contract at the shared end-of-device check. "
       "A device with no sectors still has a known upper bound. Validate nonempty "
       "requests before dispatch, with subtraction safe from underflow.",
       "Empty operations and requests ending exactly at capacity can be valid.",
       changed=r"init_done\(zram\)"),

    # A retry must cover both sides of the same tree operation and restart
    # the search after dropping the lock. Mark each function separately.
    _RETRY_RULE, _POLICY_RULE,
    Rule("retry_progress", r"\bdo_chunk_alloc\b", (
        Site(_BTRFS_EXTENTS, "find_free_extent_clustered", r"retry_clustered",
             absent(r"retry_clustered\b")),
        Site(_BTRFS_EXTENTS, "find_free_extent_unclustered", r"retry_unclustered",
             absent(r"retry_unclustered\b")),
        Site(_BTRFS_EXTENTS, "find_free_extent", r"have_block_group:|retry_clustered",
             r"btrfs_wait_block_group_cache_progress\("),
        Site("fs/btrfs/extent-tree.c", "find_free_extent",
             r"goto loop;|^loop:|do_allocation\(|have_caching_bg = true|find_free_extent_update_loop\("),
        Site("fs/btrfs/extent-tree.c", "find_free_extent_update_loop",
             "LOOP_CACHING_WAIT.*have_caching_bg"),
        Site("fs/btrfs/extent-tree.c", "release_block_group",
             "retry_clustered|retry_unclustered"),
        Site("fs/btrfs/block-group.c", "btrfs_wait_block_group_cache_progress",
             r"if \(!caching_ctl\)|wait_event\(")), "Trace the outer search restart on a still-caching group. Enumerate every route to group "
       "release, including exits before allocator dispatch and failures after an offset is found. "
       "Coordinate one bounded cache-progress retry per eligible group at their common exit. A "
       "positive allocator result alone misses other routes. Refresh the current group's cached "
       "state on retry and reset the retry state when moving to another group.",
       "Keep the nonwaiting pass, error reporting, policy-specific allocation and refill-lock "
       "boundaries intact. Never bypass group eligibility or use another group's cached state on a "
       "branch that precedes its initialization.",
       changed=r"BTRFS_BLOCK_GROUP_SYSTEM"),
    Rule("quota_state", r"btrfs_qgroup_rescan_worker", (
        Site("fs/btrfs/qgroup.c", "btrfs_qgroup_rescan_worker",
             r"rescan_should_stop|qgroup_rescan_leaf\(|start_transaction\(fs_info->quota_root",
             r"\bbool\s+(\w+)\s*=\s*false\s*;[\s\S]*?"
             r"(?:\b\1\s*=\s*true\s*;\s*(?:\w+\s*=\s*)?qgroup_rescan_leaf\("
             r"|qgroup_rescan_leaf\([^;]*;\s*\1\s*=\s*true\s*;)"
             r"[\s\S]*?\bif\s*\(\s*\1\s*\)\s*\{?[^;]*start_transaction\([^;]*quota_root"),
        Site("fs/btrfs/qgroup.c", "btrfs_quota_disable",
             r"btrfs_qgroup_wait_for_completion\(|quota_root = NULL"),
        Site("fs/btrfs/qgroup.c", "btrfs_qgroup_rescan_resume",
             "qgroup_rescan_running = true"),
        Site("fs/btrfs/qgroup.c", "btrfs_qgroup_rescan_worker",
             r"if \(trans\)|complete_all\(|if \(!trans\)|qgroup_rescan_running = false")), "Fix the common worker across ioctl and resumed rescans. Record whether any synchronous leaf "
       "rescan actually ran, including a leaf that returned an error. Use this to gate the final "
       "quota-root transaction. Without a leaf attempt, clear the transaction pointer before common "
       "status handling so a prior error pointer cannot be reused. Preserve completion signaling "
       "and the wait that protects an active worker.",
       "Prefer worker-local progress tracking. Reconsider draft ioctl serialization once the worker "
       "handles zero work safely. Avoid extending semaphore coverage across transaction setup "
       "without a separate requirement.",
       changed=r"subvol_sem"),

    Rule("extent_domain", r"z_erofs_decompress", (
        Site("fs/erofs/zmap.c", "legacy_load_cluster_from_disk",
             r"clusterofs\s*=\s*le16_to_cpu", r"clusterofs\s*>=[^\n]*cluster"),
    ), "Bound decoded offsets by their logical cluster size before using them for "
       "extent arithmetic. Validate every encoding that consumes the on-disk offset.",
       "Preserve synthesized offsets and non-head encodings with different semantics.",
       changed=r"__GFP_NOFAIL|clusterofs"),
    Rule("iterator_limit", r"\bhfs_strcmp\b", (
        Site("fs/hfs/trans.c", "hfs_asc2mac", r"while \(srclen > 0\)|dstlen--|uni2char\(",
             r"while\s*\([^)]*dstlen\s*>\s*0|if\s*\(!dstlen\)\s*break"),
    ), "Trace the filename length back to the encoding loop. Check both remaining "
       "input and destination capacity before every output, including substitutions. "
       "Derive the stored length from bytes actually written.",
       "Keep valid maximum-length names and existing encoding fallback behavior.",
       changed=r"HFS_NAMELEN"),
    Rule("write_commit", r"udf_setsize|udf_extend_file", (
        Site("fs/udf/file.c", "udf_file_write_iter", r"i_lenAlloc\s*=|__generic_file_write_iter",
             r"__generic_file_write_iter[\s\S]*?i_lenAlloc\s*="),
    ), "Commit inline allocation length from the actual file size after successful "
       "writes. Keep expansion checks before the write and account for partial success.",
       "Failed or zero-byte writes leave the previous size intact. Check the inode "
       "and data semaphore on every exit.", changed=r"within_last_ext"),
    Rule("extent_domain", r"udf_get_filelongad|udf_current_aext", (
        Site("fs/udf/inode.c", "udf_merge_extents",
             r"lip1->extLocation\.logicalBlockNum\s*=|UDF_EXTENT_LENGTH_MASK\) \+",
             r"(?:<=\s*UDF_EXTENT_LENGTH_MASK\)\s*\{"
             r"|&\s*~UDF_EXTENT_LENGTH_MASK\)\s*continue;)"
             r"\s*li->extLength\s*=\s*lip1->extLength"),
    ), "Preserve representable extent lengths during coalescing. Check the rounded "
       "combined length against the on-disk width before mutating either descriptor. "
       "Leave adjacent extents separate when a merge would require shifting the "
       "following descriptor's logical location.",
       "The conversion of preallocated extents to holes has separate block-freeing "
       "and flag semantics. Preserve that path.",
       changed=r"epos\.offset|etype\s*==\s*-1"),

    # Distinguish the inode's current representation, its capability to
    # switch representation and pending transitions that invalidate a cache.
    Rule("invalid_state", r"\bext4_da_release_space\b", (
        Site("fs/ext4/extents_status.c", "", r"ext4_da_release_space\(inode, reserved\)"),
        Site("fs/ext4/migrate.c", "ext4_ext_migrate",
             r"EXT4_INODE_EXTENTS|i_data\s*=", r"ext4_has_inline_data\("),
        Site("fs/ext4/ext4.h", "ext4_has_inline_data", r"inline|INLINE"),
        Site("fs/ext4/migrate.c", "ext4_ext_migrate",
             "return -EINVAL|S_ISLNK"),
        Site("fs/ext4/ioctl.c", "",
             r"err = ext4_ext_migrate\(inode\)")), "Trace inconsistent reservations back to the source representation required by migration. "
       "Inline payloads share storage with block pointers. Classify an incompatible source together "
       "with existing invalid migration inputs and preserve their error convention. Both ioctl "
       "routes expose that result.",
       "Retain the fast symlink behavior. Remove unrelated draft edits to extent status and verify "
       "that its file has no residual diff.",
       changed=r"__es_insert_extent|ext4_es_remove_extent"),
    Rule("state_transition", r"\bext4_iomap_begin\b", (
        Site("fs/ext4/file.c", "ext4_dio_write_iter", r"ext4_dio_supported\(|iomap_dio_rw\(",
             r"EXT4_STATE_MAY_INLINE_DATA[\s\S]*?iomap_dio_rw\("),
        Site(_EXT4_INODE, "", r"ext4_test_inode_state\(inode, EXT4_STATE_MAY_INLINE_DATA\)"),
        Site("fs/ext4/file.c", "ext4_dio_supported",
             "ext4_has_inline_data"),
        Site("fs/ext4/file.c", "ext4_dio_write_iter",
             r"ext4_dio_write_checks\(|IOCB_NOWAIT|ext4_buffered_write_iter\(|inode_lock_shared\("),
        Site("fs/ext4/inode.c", "ext4_iomap_begin",
             r"ext4_has_inline_data|EXT4_MAP_MAPPED|ext4_iomap_alloc\(")), "Trace the last shared admission point of a supported direct write. Separate an existing "
       "inline payload from eligibility for future inline creation. End that eligibility under the "
       "inode lock once the write passes admission and before block mapping. Both pre-mapped "
       "overwrites and allocating writes must pass that transition. An allocation callback misses "
       "the fast overwrite path.",
       "Preserve buffered fallback and early check or nonblocking rejections. Keep preallocation "
       "unit conversions unchanged. Reassess and remove any unrelated draft arithmetic once the "
       "representation transition is fixed.",
       changed=r"fe_logical|EXT4_NUM_B2C"),
    Rule("invalid_state", r"\bext4_clu_mapped\b", (
        Site("fs/ext4/extents.c", "ext4_clu_mapped",
             r"EXT4_STATE_MAY_INLINE_DATA|ext4_find_extent\(",
             r"ext4_has_inline_data\([\s\S]*?ext4_find_extent\("),
        Site("fs/ext4/ext4.h", "ext4_has_inline_data", r"inline|INLINE"),
    ), "Establish the actual inode layout before walking its extent tree. An inline "
       "payload has no mapped cluster, even when the transient eligibility bit has "
       "changed. Distinguish a valid inline file from corrupt mapping data.",
       "Keep the existing early return for pending inline creation.",
       changed=r"EXT4_INODE_EXTENTS"),
    Rule("mapping_range", r"\bext4_punch_hole\b", (
        Site(_EXT4_INODE, "ext4_punch_hole", r"stop_block\s*=|ext4_ind_remove_space\(",
             r"s_bitmap_maxbytes\s*-\s*(?:[\w.>_-]+->)?(?:s_blocksize|blocksize)\b"
             r"[\s\S]*?length\s*=[^;]*-\s*offset[\s\S]*?ext4_ind_remove_space\("),
        Site("fs/ext4/indirect.c", "ext4_ind_remove_space", r"ext4_block_to_path\(inode, end"),
        Site("fs/ext4/inode.c", "ext4_punch_hole",
             r"length = inode->i_size|last_block_offset =|ext4_zero_partial_blocks\(|ext4_ext_remove_space\("),
        Site("fs/ext4/indirect.c", "ext4_block_to_path",
             "EXT4_TIND_BLOCK|return n;"),
        Site("fs/ext4/indirect.c", "ext4_ind_remove_space",
             r"max_block =|n2 > n\)|ext4_find_shared\(inode, n2, offsets2")), "Preserve the original indirect traversal. Both endpoints need real paths, even when the "
       "start and exclusive end are at the same depth. In the punch caller, account for EOF page "
       "rounding first, then reserve one filesystem block below the bitmap byte limit for the "
       "exclusive lookup. Apply that byte bound before partial zeroing, page invalidation and "
       "conversion to block indices. Check empty ranges and subtraction at the boundary.",
       "Undo draft depth sentinels and lookup bypasses. A synthetic depth leaves the endpoint "
       "offsets undefined on the same-level path. Check which mapping format needs this bound and "
       "retain the extent path's inclusive endpoint.",
       changed=r"max_block|ext4_block_to_path"),
    Rule("metadata_flags", r"\bext4_cache_extents\b", (
        Site(_EXT4_SUPER, "__ext4_fill_super", _REPLAY_IMPORT,
             r"s_mount_state\s*=[^;]*~EXT4_FC_REPLAY"),
        Site(_EXT4_SUPER, "__ext4_remount", _REPLAY_IMPORT,
             r"s_mount_state\s*=[^;]*~EXT4_FC_REPLAY"),
        Site("fs/ext4/extents_status.c", "", r"s_mount_state & EXT4_FC_REPLAY"),
    ), "Separate persisted state flags from transient recovery state. Check which "
       "runtime flags bypass normal extent handling and sanitize both imports of "
       "the on-disk state before they can activate those paths.",
       "Preserve legitimate replay established internally during recovery.",
       changed=r"EXT_FIRST_EXTENT|EXT_FIRST_INDEX"),
    Rule("state_transition", r"\bext4_update_inline_data\b", (
        Site("fs/ext4/xattr.c", "ext4_expand_extra_isize_ea",
             r"i_extra_isize\s*=\s*new_extra_isize", r"ext4_find_inline_data"),
        Site("fs/ext4/inline.c", "ext4_find_inline_data_nolock", r"i_inline_off\s*="),
        Site("fs/ext4/inline.c", "ext4_update_inline_data", r"i_inline_off|i_inline_size"),
        Site("fs/ext4/xattr.c", "ext4_expand_extra_isize_ea",
             "goto retry|ext4_xattr_shift_entries|^cleanup:"),
        Site("fs/ext4/ext4.h", "ext4_has_inline_data",
             "i_inline_off"),
        Site("fs/ext4/inline.c", "ext4_find_inline_data_nolock",
             r"not_found\)|MAY_INLINE_DATA|brelse\("),
        Site("fs/ext4/inline.c", "ext4_da_convert_inline_data_to_extent",
             "CONVERT_INLINE_DATA|MAY_INLINE_DATA"),
        Site("fs/ext4/inline.c", "ext4_convert_inline_data",
             "filemap_flush"),
        Site("fs/ext4/inode.c", "ext4_do_writepages",
             "MAY_INLINE_DATA"),
        Site("fs/ext4/inode.c", "ext4_iget_extra_inode",
             "ext4_find_inline_data")), "Refresh the cached inline offset and size at the successful xattr shift under the existing "
       "write lock, including the retry with a smaller expansion. Trace every side effect of the "
       "lookup helper in this revision. A deferred conversion can retain an inline payload while "
       "further inline writes are disabled. Keep that permission unchanged during a layout refresh. "
       "Check the writeback assertion and distinguish initial inode decoding from a subsequent "
       "refresh.",
       "Skip unchanged layouts and files without inline data. Preserve initial inline eligibility "
       "on inode load. The offset participates in the presence test, so avoid clearing it "
       "speculatively. Propagate lookup errors through the existing cleanup. Leave unrelated size "
       "estimates alone.",
       changed=r"EXT4_XATTR_SIZE|EXT4_XATTR_ROUND"),
    Rule("metadata_inode", r"ext4_xattr_inode_iget", (
        Site("fs/ext4/xattr.c", "ext4_xattr_inode_iget", r"EXT4_EA_INODE_FL|ext4_iget\("),
        Site(_EXT4_INODE, "__ext4_iget", r"i_file_acl\s*=|ext4_iget_extra_inode\("),
        Site(_EXT4_INODE, "", r"ext4_set_inode_state\(inode, EXT4_STATE_XATTR\)",
             r"(?:EXT4_EA_INODE_FL|EXT4_IGET_EA_INODE)[\s\S]{0,600}"
             r"(?:EXT4_STATE_XATTR[\s\S]{0,120}i_file_acl|i_file_acl[\s\S]{0,120}EXT4_STATE_XATTR)"),
        Site("fs/ext4/xattr.c", "",
             r"EXT4_IGET_NORMAL|S_IFREG \| 0600"),
        Site("fs/ext4/inode.c", "__ext4_iget",
             r"iget_locked\(|I_NEW|i_file_acl &&|unlock_new_inode|iget_failed"),
        Site("fs/ext4/inode.c", "ext4_iget_extra_inode",
             "ext4_set_inode_state|ext4_find_inline_data"),
        Site("fs/ext4/ext4.h", "",
             r"EXT4_IGET_SPECIAL\s*=")), "Identify value inodes by the metadata flag supported by this revision. Check for nested "
       "attributes at the common load boundary, including a cached return. For a fresh inode both "
       "the external attribute pointer and the in-body attribute state must have been decoded "
       "before applying a single shared validity test. Follow normal corruption reporting and the "
       "cleanup appropriate to each path.",
       "Leave ordinary inode attributes valid. A creation mode alone cannot establish a new "
       "rejection criterion for existing files. Reassess the draft's file-type restriction and "
       "avoid duplicating checks across decoders. A rejected cache hit owns a reference, while "
       "failed initialization owns a locked new inode.",
       changed=r"S_ISREG\(inode->i_mode\)"),
    Rule("config_publish", r"__ext4_remount", (
        Site(_EXT4_SUPER, "__ext4_remount",
             r"~SB_RDONLY|dquot_resume\(|ext4_enable_quotas\(",
             r"ext4_enable_quotas\([\s\S]*?~SB_RDONLY"),
        Site("fs/ext4/super.c", "__ext4_remount",
             "enable_quota =|ext4_setup_system_zone|ext4_stop_mmpd|restore_opts:"),
        Site("fs/super.c", "reconfigure_super",
             "remount_ro =|s_readonly_remount"),
        Site("include/linux/fs.h", "",
             r"^static inline bool sb_rdonly\("),
        Site("fs/quota/dquot.c", "dquot_resume",
             "type != -1|sb_has_quota_suspended")), "Trace which flag superblock readers actually observe. Keep the intent to become writable "
       "local to the remount until after fallible setup and the existing quota operations. Publish "
       "the writable state once on the success path before the final protection-thread decision. "
       "Preserve failure restoration.",
       "The VFS manages its own read-only transition marker. Avoid repurposing it or adding another "
       "publication protocol. Retain the existing resume-all quota convention, quota-disabled "
       "builds and read-only transitions.",
       changed=r"s_readonly_remount"),

    # Metadata operations must match both the current request and the
    # filesystem's ability to mutate persistent state.
    Rule("invalid_state", r"nilfs_dat_commit_update|nilfs_palloc_commit_free_entry", (
        Site("fs/nilfs2/dat.c", "nilfs_dat_commit_free",
             r"nilfs_dat_commit_entry\(|nilfs_palloc_commit_free_entry\(",
             r"(?=[^;]*pr_desc_bh)(?=[^;]*pr_bitmap_bh)[^;]*?"
             r"nilfs_(?:error|warn)\([\s\S]*?nilfs_palloc_commit_free_entry\("),
        Site("fs/nilfs2/alloc.c", "nilfs_palloc_commit_free_entry",
             r"req->pr_(?:desc|bitmap)_bh->b_page"),
        Site("fs/nilfs2/dat.c", "nilfs_dat_prepare_update",
             r"prepare_end\(|prepare_alloc\("),
        Site("fs/nilfs2/dat.c", "nilfs_dat_prepare_end",
             "de_blocknr|blocknr == 0|prepare_free_entry"),
        Site("fs/nilfs2/dat.c", "nilfs_dat_commit_end",
             "de_blocknr|blocknr == 0|nilfs_dat_commit_"),
        Site("fs/nilfs2/dat.c", "nilfs_dat_commit_entry",
             "mark_buffer_dirty|brelse"),
        Site("fs/nilfs2/dat.c", "nilfs_dat_abort_end",
             "start ==|abort_free_entry")), "Compare the entry's block number at preparation and at commit. Trace the intervening "
       "allocation changing that value. Keep the commit-time entry decision independent of which "
       "allocator buffers were prepared. Finish the entry update and its reference release even on "
       "inconsistent deallocation. Validate the full buffer pair at the handoff to the allocator "
       "and report a filesystem error identifying the affected entry if either buffer is absent.",
       "Test the case where the entry now requires deallocation and both buffers are missing. "
       "Routing by buffer presence alone hides this error. Preserve the existing preparation and "
       "abort conditions and the normal non-free path.",
       changed=r"pr_(?:bitmap|desc)_bh"),
    Rule("metadata_error", r"nilfs_bmap_lookup_at_level", (
        Site(_NILFS_INODE, "nilfs_read_inode_common", r"i_mode\s*=\s*le16_to_cpu",
             r"nilfs_is_metadata_file_inode\([^;]*!S_ISREG[\s\S]{0,400}return\s+-EIO\b"),
        Site("fs/nilfs2/ifile.c", "", r"nilfs_read_inode_common\("),
        Site("fs/nilfs2/mdt.c", "", r"err = -EIO;"),
    ), "Classify an invalid on-disk metadata inode as a failed metadata read. Match "
       "the I/O error contract of sibling metadata readers at the shared decoding "
       "boundary so all callers propagate the same error class.",
       "Ordinary file types, stale inode errors and invalid caller arguments have "
       "independent semantics.", changed=r"nilfs_is_metadata_file_inode"),
    Rule("teardown_order", r"\bnilfs_dirty_inode\b", (
        Site(_NILFS_SEGMENT, "nilfs_detach_log_writer",
             r"ns_writer = NULL|nilfs_dispose_list\(",
             r"set_nilfs_\w+\([\s\S]*nilfs_dispose_list\([\s\S]*clear_nilfs_\w+\("),
        Site("fs/nilfs2/the_nilfs.h", "", r"THE_NILFS_FNS\(INIT,"),
        Site("fs/nilfs2/segment.c", "nilfs_segctor_destroy",
             r"nilfs_dispose_list\(|nilfs_put_root\(|down_write\(&nilfs->ns_segctor_sem"),
        Site("fs/nilfs2/segment.c", "nilfs_detach_log_writer",
             r"list_splice_init|up_write\(")), "Locate the last root release relative to each disposal list. The constructor drains its own "
       "queues while it still owns a root. In writer detachment expose a single filesystem-wide "
       "cleanup flag after detachment and before extracting the remaining files. Keep it active "
       "across semaphore release and disposal of the final garbage list, then clear it.",
       "Use the existing filesystem flag accessors. Avoid extending the window into constructor "
       "writeout, duplicating state transitions or changing semaphore ownership. Recovery can write "
       "without an attached writer.",
       changed=r"nilfs_get_root|nilfs_put_root", requires=r"nilfs_detach_log_writer"),
    Rule("invalid_state", r"\bnilfs_dirty_inode\b", (
        Site(_NILFS_INODE, "__nilfs_mark_inode_dirty", r"nilfs_load_inode_block\(",
             r"if\s*\(\s*(?:unlikely\s*\(\s*)?nilfs_\w+\(\s*(?:nilfs|inode->i_sb->s_fs_info)\s*\)"
             r"\s*\)?\s*\)\s*\{?\s*return\s+0;[\s\S]*nilfs_load_inode_block\("),
        Site(_NILFS_INODE, "nilfs_dirty_inode", r"__nilfs_mark_inode_dirty\("),
        Site("fs/nilfs2/inode.c", "nilfs_load_inode_block",
             "inode->i_sb->s_fs_info|ii->i_root->ifile")), "Trace the inode-block cache miss to its root access. Use the filesystem from the inode's "
       "superblock to test the disposal flag in the shared dirtying helper. Return success before "
       "block loading during that window, including calls on inodes from other roots.",
       "Preserve dirtying and failures outside the final disposal window. Do not infer teardown "
       "from writer absence or pin only one root.",
       changed=r"nilfs_get_root|nilfs_put_root", requires=r"nilfs_detach_log_writer"),
    Rule("invalid_state", r"\bnilfs_evict_inode\b", (
        Site(_NILFS_INODE, "nilfs_evict_inode",
             r"nilfs_transaction_begin\(|nilfs_truncate_bmap\(|nilfs_ifile_delete_inode\(",
             r"sb_rdonly\([^;]*ns_writer[\s\S]*?nilfs_truncate_bmap\("),
        Site(_NILFS_SEGMENT, "nilfs_detach_log_writer",
             r"ns_writer = NULL|nilfs_dispose_list\("),
    ), "Separate in-memory inode disposal from on-disk deletion. Check that the "
       "filesystem remains writable and its writer is attached before initiating "
       "metadata mutations from eviction. Reuse the normal cleanup-only path.",
       "Keep cached-page truncation, inode clearing and owned references balanced.",
       changed=r"nilfs_put_root|nilfs_get_root"),
    Rule("mapping_range", r"nilfs_resize_fs", (
        Site("include/uapi/linux/nilfs2_ondisk.h", "",
             r"#define NILFS_(?:SB2_OFFSET_BYTES|SEG_MIN_BLOCKS|MIN_BLOCK_SIZE)"),
        Site("fs/nilfs2/super.c", "nilfs_resize_fs", r"NILFS_SB2_OFFSET_BYTES\(",
             r"newsize\s*<[^;]*\)[\s\S]*?-ENOSPC[\s\S]*?NILFS_SB2_OFFSET_BYTES\("),
        Site("fs/nilfs2/ioctl.c", "nilfs_ioctl_set_alloc_range",
             r"NILFS_SB2_OFFSET_BYTES\(|maxseg--",
             r"range\[1\]\s*<[\s\S]*?maxseg\s*<\s*segbytes[\s\S]*?maxseg--"),
        Site("fs/nilfs2/the_nilfs.c", "nilfs_load_super_block", r"NILFS_SB2_OFFSET_BYTES\(",
             r"NILFS_SEG_MIN_BLOCKS[\s\S]*?NILFS_SB2_OFFSET_BYTES\("),
        Site("fs/nilfs2/the_nilfs.c", "nilfs_sb2_bad_offset",
             "NILFS_SEG_MIN_BLOCKS|index < nsegments"),
        Site("fs/nilfs2/the_nilfs.c", "nilfs_load_super_block",
             r"nilfs_sb2_bad_offset\(|valid\[1\] = 0|swp = 0"),
        Site("fs/nilfs2/the_nilfs.c", "init_nilfs",
             r"sb_min_blocksize\(sb, NILFS_MIN_BLOCK_SIZE\)|nilfs_load_super_block\("),
        Site("fs/nilfs2/ioctl.c", "nilfs_ioctl_set_alloc_range",
             r"segbytes =|do_div\(maxseg, segbytes\)")), "Distinguish safe unsigned subtraction from a viable filesystem. Before deriving the mount "
       "offset, require enough physical space for a minimum segment at the minimum supported block "
       "size plus the reserved backup unit. The later offset check can discard the secondary and "
       "proceed with the primary. Independently guard resize and allocation endpoints before the "
       "offset calculation and require at least one whole segment of the actual geometry before "
       "decrementing the upper segment count or changing state.",
       "Allow exact minima. Preserve upper bounds, fallback between valid copies and existing error "
       "distinctions for malformed devices, insufficient resize space and invalid allocation "
       "ranges.",
       changed=r"newsize\s*<"),

    Rule("lock_order", r"f2fs_add_inline_entry", (
        Site("fs/f2fs/inline.c", "f2fs_add_inline_entry", r"f2fs_down_write\(",
             r"f2fs_down_write_nested\("),
        Site("fs/f2fs/f2fs.h", "", r"f2fs_down_read_nested\(|void f2fs_down_write\(",
             r"down_write_nested\(&sem->internal_rwsem"),
        Site("fs/f2fs/dir.c", "", r"f2fs_add_inline_entry\("),
    ), "Distinguish parent and child inode lock classes in the nested inline directory "
       "path. Follow the filesystem's nested-lock wrapper convention for write locks "
       "and retain the actual synchronization in debug and normal configurations.",
       "Use nesting annotations only for a verified parent/child relationship.",
       changed=r"F2FS_I\(inode\)->i_sem"),
    Rule("options", r"__drop_extent_tree", (
        Site("fs/f2fs/super.c", "default_options", r"READ_EXTENT_CACHE|DISABLE_CHECKPOINT|discard_unit",
             r"if\s*\(!\w*(?:remount|reconfig)\w*\)[\s\S]*?READ_EXTENT_CACHE"),
        Site("fs/f2fs/super.c", "f2fs_remount", r"default_options\(|no_read_extent_cache",
             r"default_options\([^;]*,\s*true\)"),
        Site("fs/f2fs/super.c", "f2fs_fill_super", r"default_options\(",
             r"default_options\([^;]*,\s*false\)"),
        Site("fs/f2fs/super.c", "default_options",
             r"set_opt\(sbi, DISCARD\)|\.fs_mode ="),
        Site("fs/f2fs/super.c", "f2fs_remount",
             r"parse_options\(|no_discard ==|enable_checkpoint ==|block_unit_discard !=|mount_opt = org_mount_opt"),
        Site("fs/f2fs/extent_cache.c", "__may_read_extent_tree",
             "READ_EXTENT_CACHE|FI_NO_EXTENT"),
        Site("fs/f2fs/extent_cache.c", "f2fs_lookup_read_extent_cache",
             "__may_extent_tree"),
        Site("fs/f2fs/extent_cache.c", "f2fs_update_read_extent_cache_range",
             "__may_extent_tree"),
        Site("fs/f2fs/extent_cache.c", "__drop_extent_tree",
             "__may_extent_tree|FI_NO_EXTENT")), "Trace the options read by concurrent extent lookup, update and drop. Prevent transient "
       "changes while applying defaults to a live mount. Distinguish fresh setup from remount at "
       "the initializer itself. Audit the read-cache default and every default tied to a later "
       "compatibility check or service transition, including checkpoint disable, discard enablement "
       "and discard granularity. Omitted options must retain these live settings throughout "
       "reconfiguration.",
       "Restoring bits after a reset cannot undo an observation by another thread. Keep explicit "
       "option parsing, change checks, rollback and the normal zoned filesystem mode. Preserve "
       "extent eligibility, including inode-specific exclusions. A pointer-only draft guard loses "
       "those checks.",
       changed=r"__may_extent_tree"),
    Rule("extent_domain", r"\bwnd_init\b", (
        Site("fs/ntfs3/inode.c", "ntfs_read_mft",
             r"nres\.(?:alloc_size|valid_size|data_size)|switch \(attr->type\)",
             r"(?:\b(\w+)\s*=\s*le64_to_cpu\(attr->nres\.alloc_size\);\s*"
             r"if\s*\(le64_to_cpu\(attr->nres\.data_size\)\s*>\s*\1\s*\|\|\s*"
             r"le64_to_cpu\(attr->nres\.valid_size\)\s*>\s*\1\b"
             r"|le64_to_cpu\(attr->nres\.data_size\)\s*>\s*le64_to_cpu\(attr->nres\.alloc_size\)\s*\|\|\s*"
             r"le64_to_cpu\(attr->nres\.valid_size\)\s*>\s*le64_to_cpu\(attr->nres\.(?:data|alloc)_size\))"
             r"\s*\)+\s*goto\s+\w+;\s*\}?\s*switch\s*\(attr->type\)"),
        Site("fs/ntfs3/super.c", "ntfs_fill_super", r"mft\.used\s*=\s*ni->i_valid|inode->i_size\s*>>"),
    ), "Trace bitmap dimensions to the shared decoding of nonresident metadata. "
       "Check logical and initialized lengths against the attribute's own allocation "
       "before dispatching by attribute type. A volume-wide bound on one inode "
       "cannot ensure consistency across consumers.",
       "Preserve resident and continuation record handling and existing corruption errors.",
       changed=r"volume\.size"),
    Rule("allocation_failure", r"\bwnd_init\b", (
        Site("fs/ntfs3/bitmap.c", "wnd_init", r"free_bits\s*=\s*kcalloc",
             r"free_bits\s*=\s*kcalloc\([^;]*__GFP_NOWARN"),
    ), "Handle expected allocation failure at the bitmap window allocation itself. "
       "Use a non-warning allocation policy for the variable-size auxiliary array "
       "and propagate its allocation failure through the existing return path.",
       "Preserve filesystem reclaim restrictions and existing metadata validation.",
       changed=r"volume\.size"),
    Rule("teardown_order", r"hfsplus_release_folio|hfsplus_put_super", (
        Site("fs/hfsplus/inode.c", "hfsplus_release_folio",
             r"->(?:ext|cat)_tree|hfs_bnode_findhash"),
        Site("fs/hfsplus/super.c", "hfsplus_put_super",
             r"hfs_btree_close\(|iput\(sbi->",
             r"iput\(sbi->alloc_file\)[\s\S]*iput\(sbi->hidden_dir\)[\s\S]*hfs_btree_close\("),
        Site("fs/hfsplus/super.c", "", r"iput\(sbi->(?:alloc_file|hidden_dir)\)"),
    ), "Order unmount cleanup by the resources that inode eviction and folio release "
       "can still access. Compare the mount failure path. Drop dependent inode "
       "references while the backing trees are still live.",
       "Preserve the mapping operations used by live inodes and release each tree once.",
       changed=r"i_mapping->a_ops"),
    Rule("teardown_order", r"fscrypt_add_test_dummy_key|fscrypt_init_hkdf", (
        Site("fs/crypto/keyring.c", "fscrypt_sb_delete", r"s_master_keys"),
        Site("fs/super.c", "generic_shutdown_super", r"fscrypt_sb_delete\("),
        Site("fs/super.c", "__put_super", r"security_sb_free\(",
             r"fscrypt_\w+\(s\)"),
        Site("include/linux/fscrypt.h", "", r"fscrypt_sb_delete\("),
    ), "Trace filesystem encryption key ownership across failed mounts and normal "
       "unmount. Cover pre-root failures at the shared superblock lifetime boundary. "
       "Keep cleanup idempotent and available in every encryption configuration.",
       "A mounted filesystem may need to evict hardware keys before block devices "
       "disappear. Preserve that earlier cleanup and its ordering.",
       changed=r"fscrypt_sb_delete\("),
    Rule("rcu_walk", r"ovl_dentry_revalidate", (
        Site("fs/overlayfs/super.c", "ovl_dentry_revalidate_common",
             r"ovl_dentry_upper\(", r"d_inode_rcu\([\s\S]*?-ECHILD[\s\S]*?ovl_i_dentry_upper\("),
        Site("fs/overlayfs/util.c", "ovl_dentry_upper", r"d_inode\(dentry\)"),
        Site("fs/overlayfs/util.c", "ovl_i_dentry_upper", r"ovl_upperdentry"),
        Site("fs/overlayfs/namei.c", "ovl_lookup",
             r"if \(upperdentry \|\| ctr\)|inode = ovl_get_inode|ovl_dentry_update_reval\("),
        Site("fs/overlayfs/util.c", "ovl_dentry_update_reval",
             r"if \(upperdentry\)|oe->numlower"),
        Site("fs/overlayfs/super.c", "ovl_dentry_revalidate_common",
             r"oe->numlower|ovl_revalidate_real\(")), "Trace the upper and lower layers that cause revalidation flags to be installed. A missing "
       "inode snapshot during revalidation gives no proof of a valid negative entry. In the shared "
       "strong and weak callback, request a reference-walk retry on a missing snapshot without "
       "synthesizing success. Use that same RCU inode snapshot to find the upper dentry.",
       "A lower-only positive entry still has an inode. Preserve lower callback order when the "
       "upper dentry is absent and leave unrelated dentry accessors unchanged.",
       changed=r"d_inode\(dentry\)"),
    Rule("device_type", r"do_open_execat|execve", (
        Site("fs/exec.c", "", r"__FMODE_EXEC"),
        Site("fs/open.c", "do_dentry_open", r"f->f_op->open|S_ISREG",
             r"\bf->f_flags\s*&\s*(?:__)?FMODE_EXEC\b[^;]*!S_ISREG[\s\S]*?f->f_op->open"),
        Site("fs/file_table.c", "__alloc_file",
             "f->f_flags =|f->f_mode ="),
        Site("include/linux/fs.h", "",
             r"^#define (?:__FMODE_EXEC|OPEN_FMODE)\b"),
        Site("fs/open.c", "do_dentry_open",
             "f->f_flags & O_PATH|cleanup_file:")), "Follow the execution-open bit from the executable request into file allocation. Compare "
       "stored raw flags with the derived access mode and verify which field actually retains the "
       "bit. Use that field for regular-file admission at common open before invoking any "
       "special-file callback. Follow the existing access-denied convention and release the path "
       "through the appropriate exit.",
       "Similar flag names do not imply that conversion retains the bit. Leave path-only "
       "descriptors, ordinary special-file opens and directory traversal intact. Reassess the "
       "draft's broad permission gate.",
       changed=r"MAY_EXEC", requires=r"do_dentry_open"),
    Rule("teardown_order", r"sget_fc|sget\b", (
        Site("fs/super.c", "deactivate_locked_super",
             r"hlist_del_init\(|super_wake\(s, SB_DEAD\)", absent(r"hlist_del_init\(")),
        Site("fs/super.c", "kill_anon_super",
             r"generic_shutdown_super\(|free_anon_bdev\(",
             r"generic_shutdown_super\([^;]*;\s*(?:\w*notify\w*|super_wake|hlist_del_init)\("),
        Site("fs/super.c", "sget",
             r"test\(old, data\)|grab_super_dead\(old\)"),
        Site("fs/super.c", "grab_super_dead",
             "wait_var_event|lockdep_assert_not_held"),
        Site("fs/super.c", "generic_shutdown_super",
             r"SB_DYING\)|super_unlock_excl\("),
        Site("fs/super.c", "kill_block_super",
             r"generic_shutdown_super\(|blkdev_put\("),
        Site("fs/btrfs/super.c", "btrfs_test_super",
             "fs_info->fs_devices"),
        Site("fs/btrfs/super.c", "btrfs_set_super",
             r"set_anon_super\("),
        Site("fs/btrfs/super.c", "btrfs_kill_super",
             r"kill_anon_super\(|btrfs_free_fs_info\(")), "Follow the keyed mount lookup through its wait for final death. Preserve discoverability "
       "until generic shutdown has announced the dying state and released the unmount lock. In the "
       "anonymous teardown helper, finish unpublication before its callers free their lookup keys. "
       "Couple list removal under sb_lock with final notification after dropping that lock. Share "
       "this idempotent operation with the fallback after the filesystem kill callback, so block "
       "devices have been released before final notification.",
       "An anonymous superblock can represent a real device set. Early unlink based on s_bdev lets "
       "a fresh mount bypass the wait during teardown. Preserve the wait protocol for existing and "
       "newly arriving mounts.", changed=r"s_instances|sb->s_bdev"),

    # Virtual memory APIs share producers across multiple callers. Repair
    # the producer's contract instead of silencing one caller's diagnostic.
    Rule("return_contract", r"\biommufd_test_check_pages\b", (
        Site("drivers/iommu/iommufd/selftest.c", "iommufd_test_check_pages",
             r"get_user_pages_fast\(|rc != 1"),
        Site("mm/gup.c", "internal_get_user_pages_fast",
             r"check_add_overflow\(|!access_ok\(",
             r"check_add_overflow\([^;]*return\s+-EOVERFLOW\b"),
    ), "Check the shared fast page acquisition API. Distinguish arithmetic overflow "
       "of a caller-provided address range from a successful count of zero pages. "
       "Return a specific negative error for overflow before attempting a lookup.",
       "Preserve partial successful counts and warnings about violations by the producer.",
       changed=r"rc\s*!=\s*1"),
    Rule("diagnostic", r"\b__get_user_pages\b", (
        Site("mm/gup.c", "__get_user_pages", r"VM_GROWSDOWN", absent(r"WARN_ON_ONCE\(.*VM_GROWSDOWN")),
        Site("mm/gup.c", "fixup_user_fault", r"VM_GROWSDOWN", absent(r"WARN_ON_ONCE\(.*VM_GROWSDOWN")),
        Site("mm/gup.c", "", r"WARN_ON_ONCE\(.*VM_GROWSDOWN",
             r"VM_GROWSDOWN[\s\S]{0,900}(?:pr_warn|pr_info|pr_notice)"),
        Site("include/linux/mm.h", "",
             r"^#ifdef CONFIG_STACK_GROWSUP|return mtree_load\(&mm->mm_mt, addr\)"),
        Site("include/linux/ratelimit_types.h", "",
             r"^#define DEFAULT_RATELIMIT_INTERVAL|^#define DEFINE_RATELIMIT_STATE\("),
        Site("include/linux/sizes.h", "",
             r"^#define SZ_64K\b"),
        Site("mm/gup.c", "__get_user_pages",
             r"in_gate_area\(mm, start\)"),
        Site("mm/gup.c", "fixup_user_fault",
             r"vma_permits_fault\(")), "Share a lookup that rejects gaps without expanding a stack. On upward-growing architectures "
       "use the ordinary exact-address lookup. On downward-growing architectures distinguish a "
       "nearby gap under a stack from a distant miss. Use a fixed small byte window independent of "
       "page size. Emit a contextual diagnostic naming the process, address and VMA bounds, with a "
       "very low shared rate such as one message per hour.",
       "Check the default printk burst before choosing a limiter. Keep the gate-page fallback and "
       "fault retry checks. Preserve all existing error returns, including gaps that produce no "
       "diagnostic.", changed=r"VM_GROWSDOWN"),
    Rule("allocation_failure", r"\bkvmalloc_node\b", (
        Site("net/xdp/xdp_umem.c", "", r"kvcalloc\(.*__GFP_NOWARN"),
        Site("mm/util.c", "kvmalloc_node", r"WARN_ON_ONCE\(size > INT_MAX\)",
             r"size\s*>\s*INT_MAX[\s\S]{0,200}flags\s*&\s*__GFP_NOWARN"),
    ), "At the shared allocation limit, separate refusal of oversized requests "
       "from the decision to emit a diagnostic. Follow the caller's warning policy "
       "on this failure just as for ordinary allocation failure.",
       "Preserve the size limit and warnings for callers that requested them.",
       changed=r"npgs\s*>\s*INT_MAX"),
    Rule("lock_context", r"mt_validate_nulls|validate_mm\b", (
        Site("mm/mmap.c", "do_vmi_align_munmap", r"mmap_read_unlock\(mm\)|validate_mm\(mm\)",
             r"validate_mm\(mm\);[\s\S]*?mmap_read_unlock\(mm\)"),
    ), "Validate a modified VMA tree while the caller still holds its protecting "
       "lock. Check the common success path and the optional release branch.",
       "Preserve existing lock ownership on errors and when unlock is not requested.",
       changed=r"mt_slots|mmap_read_unlock"),
    Rule("lock_order", r"\bmigrate_folio_unmap\b", (
        Site("mm/migrate.c", "migrate_folio_unmap", r"folio_wait_writeback\(|TTU_BATCH_FLUSH",
             r"MIGRATE_ASYNC\s*\?\s*TTU_BATCH_FLUSH|if\s*\(mode\s*==\s*MIGRATE_ASYNC\)[^;]*TTU_BATCH_FLUSH"),
        Site("mm/migrate.c", "migrate_pages_batch", r"avoid_force_lock|migrate_folio_unmap\(",
             absent(r"\bavoid_force_lock\b")),
        Site("mm/migrate.c", "migrate_pages", r"NR_MAX_BATCHED_MIGRATION|migrate_pages_batch\(",
             r"MIGRATE_ASYNC[\s\S]{0,230}NR_MAX_BATCHED_MIGRATION"),
        Site("mm/migrate.c", "migrate_pages",
             r"list_for_each_entry_safe|folio_nr_pages\(|list_cut_before\(|list_splice_init\(|goto again"),
        Site("mm/migrate.c", "migrate_pages_batch",
             r"no_split_folio_counting = true|list_splice_init\(&split_folios|try_to_unmap_flush\("),
        Site("include/linux/list.h", "list_cut_before",
             "head->next == entry")), "Bound each migration batch at the producer according to whether it may block. Verify "
       "progress independently of locking. Count pages but select whole folios. Trace the exclusive "
       "cut boundary when the first eligible folio reaches or exceeds the limit. The selected batch "
       "must include it and the remaining list must shrink. Check multi-folio split retries for the "
       "same blocking invariant.",
       "Keep asynchronous batching and flush-before-move ordering. Never wait while holding "
       "multiple source folios. Preserve hugetlb handling, retry cleanup and failure accounting for "
       "the original large folio.",
       changed=r"avoid_force_lock|EDEADLOCK"),
    Rule("allocation_policy", r"\bdo_huge_pmd_anonymous_page\b", (
        Site("mm/mempolicy.c", "policy_node", r"MPOL_BIND && \(gfp & __GFP_THISNODE"),
        Site("mm/mempolicy.c", "alloc_pages_vma", r"policy_nodemask\(",
             r"hugepage|TRANSPARENT_HUGEPAGE|\bthp\b"),
        Site("mm/huge_memory.c", "alloc_hugepage_direct_gfpmask", r"__GFP_THISNODE",
             absent(r"__GFP_THISNODE")),
        Site("include/linux/gfp.h", "", r"define alloc_pages_vma\(|extern struct page \*alloc_pages_vma"),
        Site("mm/shmem.c", "", r"alloc_pages_vma\("),
    ), "Separate huge-page locality from generic allocation flags. Resolve node "
       "preference after applying the VMA policy and distinguish huge-page requests "
       "at their call sites. Check shared-memory users, both fault paths, migration "
       "and the configuration-specific allocation wrappers.",
       "Keep bind and interleave policies and regular page allocation semantics intact.",
       changed=r"MPOL_BIND|__GFP_THISNODE"),
    Rule("rcu_walk", r"\bfind_mergeable_anon_vma\b", (
        Site("mm/mmap.c", "find_mergeable_anon_vma", r"MA_STATE\("),
        Site("include/linux/maple_tree.h", "", r"#define MT_FLAGS_USE_RCU"),
        Site("include/linux/mm_types.h", "", r"#define MM_MT_FLAGS",
             r"#define MM_MT_FLAGS[^\n]*?(?:\\\s*)?[^\n]*?MT_FLAGS_USE_RCU"),
        Site("mm/mmap.c", "expand_downwards",
             "shared mmap_lock|mas_store_prealloc"),
        Site("mm/mmap.c", "",
             r"external mmap_lock\(\) is used"),
        Site("kernel/fork.c", "",
             r"mt_init_flags\(&mm->mm_mt")), "Follow the stack writer that can replace a tree entry under a shared mmap lock. Protect "
       "concurrent traversals through the default VMA tree mode. Distinguish the tree's update "
       "policy from the existing external lock used by ordinary lookups. Audit the draft's reader "
       "synchronization against this model.",
       "Preserve range allocation, writer serialization and the existing external-lock contract. "
       "Avoid additional critical sections around selected walks without independent evidence they "
       "need their own lifetime protection.",
       changed=r"page_table_lock"),
    Rule("config_publish", r"\bfind_mergeable_anon_vma\b", (
        Site("kernel/fork.c", "dup_mmap", r"arch_dup_mmap\(",
             r"mt_clear_in_rcu[\s\S]*mt_set_in_rcu"),
        Site("mm/mmap.c", "do_vmi_align_munmap", r"mt_init_flags\(&mt_detach",
             r"mt_init_flags\(&mt_detach[^;]*MT_FLAGS_LOCK_MASK"),
        Site("mm/mmap.c", "exit_mmap", r"__mt_destroy\(&mm->mm_mt",
             r"mt_clear_in_rcu\("),
        Site("include/linux/maple_tree.h", "", r"void mt_(?:clear|set)_in_rcu\("),
        Site("kernel/fork.c", "dup_mmap",
             r"vma_iter_bulk_alloc|for_each_vma\(old_vmi|vma_iter_free|mmap_write_unlock\(mm\)"),
        Site("mm/mmap.c", "do_vmi_align_munmap",
             r"mt_set_external_lock|MA_STATE\(mas_detach|__mt_destroy\(&mt_detach"),
        Site("mm/mmap.c", "exit_mmap",
             r"mmap_write_lock\(mm\)|free_pgtables|remove_vma\("),
        Site("include/linux/maple_tree.h", "",
             r"^#define MT_FLAGS_(?:USE_RCU|LOCK_MASK|LOCK_EXTERN)|BUG_ON\(!mt_lock_is_held")), "Trace private, published and withdrawn states separately. Check fork bulk construction "
       "under the write lock, including failed setup and the success path before unlock. Derive "
       "temporary detach-tree locking from the active iterator's tree and its lock-mode mask, "
       "retaining the external lock association. At exit identify when withdrawal becomes "
       "exclusive. Align the mode transition with the start of private teardown, including "
       "page-table and VMA removal.",
       "The lock mask excludes RCU and allocation flags. Preserve private detach-tree behavior even "
       "if the current lock mode happens to equal a constant. Do not publish failed fork builds or "
       "disable shared-tree protection during the earlier read-locked exit phase.",
       changed=r"page_table_lock"),

    Rule("representation", r"\balg_bind\b", (
        Site("include/uapi/linux/if_alg.h", "", r"salg_name\[\d+\]",
             r"salg_name\[\d+\][\s\S]*salg_name\[\s*\]"),
        Site("crypto/af_alg.c", "alg_bind", r"sizeof\(sa->salg_name\)|bind\(sa->salg_name",
             r"offsetof\([^,]+,\s*salg_name\)"),
    ), "Match the in-memory view to the variable-length name accepted by the "
       "socket ABI. Keep the legacy fixed-size declaration for existing users and "
       "verify the prefix layout of the variable-tail representation at compile time.",
       "Long names remain supported. Existing field offsets must remain stable.",
       changed=r"salg_name"),
    Rule("input_length", r"\balg_bind\b", (
        Site("crypto/af_alg.c", "alg_bind", r"addr_len\s*<|sa->salg_name\[",
             r"addr_len\s*(?:<=\s*(?:sizeof|offsetof)|<\s*(?:sizeof|offsetof)\([^;]*\+\s*1)"),
    ), "Validate the supplied address against the variable-length header plus "
       "space for a terminator. Calculate the final byte relative to the actual "
       "payload and use the same representation when dispatching the name.",
       "Preserve the independent fixed-size type field and feature validation.",
       changed=r"salg_name"),
)
