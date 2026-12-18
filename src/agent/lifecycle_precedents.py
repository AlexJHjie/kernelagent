"""Linux precedents for staged initialization, shutdown and metadata lifetimes."""
from .precedents import Change


CHANGES = (
    Change("partial_init", "be90cc8e4ac08bcb4ca517cd4ae25aa8441e2d88", "4.13-rc4",
           "drivers/media/usb/dvb-usb/dw2102.c",
           "A DVB USB probe acquires resources in stages and can fail before dvb_usb_device_init succeeds.",
           "dw2102_probe used a separate unwind entry for each failure. Later failures released the "
           "completed prefix in reverse order while preserving the originating error. Trace the same "
           "ownership boundary inside each nested initializer.",
           "An outer device cleanup cannot release a partially built adapter it has never counted. "
           "Leave resources that a failing helper already unwound alone."),
    Change("async_cleanup", "3856e548372513665670ca5db60d9a74b970fe0d", "3.17-rc4",
           "drivers/char/hw_random/virtio-rng.c",
           "A virtio entropy reader can block on have_data while the host stops delivering buffers.",
           "Before resetting the device, remove_common recorded zero available bytes and signaled "
           "have_data. Identify which cleanup paths must let a waiter return without waiting for "
           "another device callback.",
           "A synthetic completion does not reclaim a buffer from the virtqueue. Preserve the "
           "normal data path when the device actually returned bytes."),
    Change("async_reader_exit", "cc8744e12936680478ce82b0f21dbaa272df1447", "3.5",
           "drivers/char/hw_random/virtio-rng.c",
           "A reader waiting for virtio entropy can leave the wait without receiving a buffer.",
           "virtio_read checked wait_for_completion_killable before clearing busy and reporting "
           "data_avail. Keep a non-data exit separate from normal completion bookkeeping. Inspect "
           "what proves the device actually returned the request after a wakeup.",
           "An interrupted wait propagates its error. A cleanup wakeup may return success from "
           "the wait while supplying no bytes. Preserve the established read result for each case."),
    Change("teardown_order", "8cccf05fe857a18ee26e20d11a8455a73ffd4efd", "6.1-rc4",
           "fs/nilfs2/segment.c",
           "NILFS log writer lifetime spans multiple operations on the same filesystem.",
           "The remount fix retained the existing writer and checked read-only state at writer "
           "users. Audit the whole interval in which a late callback can observe a detached "
           "ns_writer, including deferred work after the writer lock is dropped.",
           "Remount and final detachment have different ownership rules. Recovery can run "
           "before writer attachment, so absence of a writer alone does not establish teardown."),
    Change("metadata_inode", "c6cb7e776ad59feba5d84b2524efd6dcbc618e42", "4.8-rc4",
           "fs/ext4/super.c",
           "A dedicated metadata inode is decoded using fields also present in ordinary inodes.",
           "ext4_get_journal_inode isolated journal lookup and validation. It checked i_nlink "
           "and S_ISREG(i_mode) before handing the inode to journal users. Identify the metadata "
           "role before checking its required type at the shared load boundary.",
           "Keep legitimate ordinary inode types and local stale-inode handling. The journal "
           "helper's failure sentinel and reference ownership belong to its own caller."),
    Change("config_publish", "54a611b605901c7d5d05b6b8f5d04a6ceb0962aa", "6.0-rc3",
           "include/linux/maple_tree.h",
           "An externally locked Maple Tree changes between private use and shared traversal.",
           "The Maple Tree API separates mt_init_flags and external locking from the RCU mode. "
           "mt_set_in_rcu and mt_clear_in_rcu require the external lock when configured. Track "
           "the transition at publication and withdrawal for each tree independently.",
           "A private temporary tree can use the same lock without inheriting every flag. "
           "Switching modes does not itself exclude readers or establish a grace period."),
)

# Match the numbered source witnesses for one operation, independently of other roles.
GATES = {
    "be90cc8e4ac08bcb4ca517cd4ae25aa8441e2d88": (
        r"\bdvb_usb_device_init\s*\(", r"\bdvb_usb_adapter_init\s*\(",
    ),
    "3856e548372513665670ca5db60d9a74b970fe0d": (
        r"\bif\s*\(\s*\w+->busy\s*\)", r"\bwait_for_completion\s*\(&\w+->have_data\)",
    ),
    "cc8744e12936680478ce82b0f21dbaa272df1447": (
        r"\bwait_for_completion_killable\s*\(&\w+->have_data\)",
        r"->busy\s*=\s*false\s*;", r"\breturn\s+\w+->data_avail\s*;",
    ),
    "8cccf05fe857a18ee26e20d11a8455a73ffd4efd": (
        r"\bnilfs_segctor_destroy\s*\(\w+->ns_writer\)",
        r"->ns_writer\s*=\s*NULL", r"\bnilfs_dispose_list\s*\(",
    ),
    "c6cb7e776ad59feba5d84b2524efd6dcbc618e42": (
        r"\bnilfs_is_metadata_file_inode\s*\(",
        r"->i_mode\s*=\s*le16_to_cpu\(", r"\bS_ISREG\(\w+->i_mode\)",
    ),
    "54a611b605901c7d5d05b6b8f5d04a6ceb0962aa": (
        r"\bmt_init_flags\s*\(", r"\bmt_set_in_rcu\s*\(",
        r"\bmt_clear_in_rcu\s*\(", r"\b__mt_destroy\s*\(&\w+->mm_mt\)",
    ),
}
