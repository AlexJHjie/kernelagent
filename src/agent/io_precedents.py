"""Linux precedents for operations across an I/O or socket lock boundary.

Each gate is a conjunction over the original, numbered source witnesses for
one role. A matching report or draft alone cannot establish applicability.
"""
from .precedents import Change


_LOOP = "ecbe6bc0003bfd5bf8581cb679cae0eb944432cb"
_SCO_CONNECT = "734bc5ff783115aa3164f4e9dd5967ae78e0a8ab"
_SCO_HOLD = "f4712fa993f688d0a48e0c28728fcdeb88c1ea58"
_VB2 = "63faabfd89f4db9862ae2a663193e511419c67eb"
_RXRPC = "03a6c82218b9a87014b2c6c4e178294fdc8ebd8a"
_DIO = "94c2ed58d0d856a35c04365bdb39fee6e77547de"

GATES = {
    _LOOP: (r"\bbd_may_claim\(", r"\bbd_clear_claiming\(", r"\btruncate_inode_pages_range\("),
    _SCO_CONNECT: (r"\block_sock\(", r"\brelease_sock\(", r"\bBT_OPEN\b"),
    _SCO_HOLD: (r"\bbt_sock_wait_state\(", r"\bBT_CONNECT\b"),
    _VB2: (r"\b__vb2_queue_free\(", r"\bnum_buffers\b", r"\b__vb2_queue_alloc\("),
    _RXRPC: (r"\buser_mutex\b", r"\bsock_intr_errno\(", r"\bmutex_lock_interruptible\("),
    _DIO: (r"\bbio_poll\(", r"\bblk_io_schedule\(", r"\b(?:IOCB_HIPRI|REQ_POLLED)\b"),
}

CHANGES = (
    Change("exclusive_claim", _LOOP, "5.8-rc2", "drivers/block/loop.c",
           "A loop configuration change must exclude competing owners while the caller holds an open device.",
           "The loop driver used bd_prepare_to_claim with the containing device and loop_configure "
           "as holder. Failure skipped the change. Each path after a temporary claim paired it "
           "with bd_abort_claiming using the same holder.",
           "An existing FMODE_EXCL handle did not acquire or release a temporary claim."),
    Change("lock_order", _SCO_CONNECT, "5.14-rc1", "net/bluetooth/sco.c",
           "Bluetooth connection setup and its callback can take the socket and device locks in opposite orders.",
           "SCO moved device locking out of the nested connect helper. The caller acquired the "
           "device lock before lock_sock and released the device before bt_sock_wait_state.",
           "The device lock was available to the SCO caller. A helper that owns its lock internally "
           "may need a different boundary to avoid nesting."),
    Change("ref_balance", _SCO_HOLD, "5.14-rc7", "net/bluetooth/sco.c",
           "A Bluetooth connection operation uses its socket after dropping the lock protecting the lookup.",
           "SCO moved sock_hold into the protected lookup before sco_conn_unlock. The reference "
           "kept the socket live through subsequent socket locking and ended with sock_put.",
           "A null lookup acquired nothing. A live reference alone does not guarantee a connected socket."),
    Change("queue_admission", _VB2, "3.13-rc1", "drivers/media/v4l2-core/videobuf2-core.c",
           "Video buffer preparation releases the queue lock while another operation can replace the buffers.",
           "Videobuf2 checked the transient PREPARING state in __vb2_queue_free before freeing "
           "any requested buffer. REQBUFS propagated rejection so preparation could complete safely.",
           "That state belonged to a specific buffer. An operation waiting for any buffer needs "
           "a witness at the queue level. Follow the local busy or retry convention."),
    Change("lock_context", _RXRPC, "4.14", "net/rxrpc/sendmsg.c",
           "RxRPC paths reach the same send routine exit with different ownership of the call mutex.",
           "A successful accept returned a locked call. RxRPC routed it through out_put_unlock "
           "to release user_mutex before dropping the reference. An interrupted mutex acquisition "
           "used the separate error_put path.",
           "Socket lock release, call reference release and mutex release have separate preconditions."),
    Change("worker_wait", _DIO, "5.15-rc6", "fs/direct-io.c",
           "A synchronous direct I/O waiter uses a submission cookie to poll for completion.",
           "Legacy direct I/O removed the polling cookie and the IOCB_HIPRI submission flag "
           "translation together. dio_await_one kept its completion loop and used blk_io_schedule "
           "after releasing the bio lock.",
           "This path lacked asynchronous polling support. Preserve independent asynchronous poll owners."),
)
