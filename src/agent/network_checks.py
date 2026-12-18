"""Source contracts for protocol, device and asynchronous kernel paths.

Each rule starts at an observed edit or stack frame. The source sites
establish which side of the API owns the state. Matching a subsystem or
a generic word in a report is insufficient.
"""
from .contract_checks import Rule, Site

VB2 = "drivers/media/common/videobuf2/videobuf2-core.c"
RFCOMM = "net/bluetooth/rfcomm/sock.c"
HCI = "net/bluetooth/hci_event.c"
SENDMSG = "net/rxrpc/sendmsg.c"
VIRTIO = "drivers/char/hw_random/virtio-rng.c"
ETH = "net/ethtool/bitset.c"
TIMEOUT = "net/netfilter/nfnetlink_cttimeout.c"
NFT = "net/netfilter/nf_tables_api.c"
GENL = "net/netlink/genetlink.c"
SMC = "net/smc/af_smc.c"

# A timer can complete before the asynchronous transport reports a failure.
_NFC_NETLINK = "net/nfc/netlink.c"
_ST21NFCA = "drivers/nfc/st21nfca/se.c"
_ST_NCI = "drivers/nfc/st-nci/se.c"
_NFC_DRIVER_REJECTION = (r"\A(?:(?!kfree\s*\()[\s\S])*?cb_context\s*=\s*cb_context;"
                         r"\s*mod_timer\([^;]+;\s*info->se_info\.bwi_active\s*=\s*(?:true|1);\s*return\s+\w+send_event\([^;]*;\s*default:"
                         r"\s*(?:/\*[\s\S]*?\*/\s*)?kfree\(cb_context\);\s*return\s+-ENODEV;")
_NFC_RELEASE = Rule(
    "release_owner", "nfc_genl_se_io",
    (Site(_NFC_NETLINK, "nfc_genl_se_io", r"ctx = kzalloc|rc = nfc_se_io\("),
     Site(_NFC_NETLINK, "se_io_cb", r"ctx = context|kfree\(ctx\)"),
     Site(_NFC_NETLINK, "nfc_se_io", r"goto error|ops->se_io|error:",
          r"rc\s*=\s*dev->ops->se_io\([^;]*;\s*(?:goto\s+(\w+);|device_unlock\([^;]*;\s*return rc;)"
          r"\s*error:\s*kfree\(cb_context\);\s*(?(1)\1:\s*)device_unlock\([^;]*;\s*return rc;"),
     Site(_ST_NCI, "st_nci_se_io", r"cb_context|mod_timer|TRANSMIT_DATA|default:", _NFC_DRIVER_REJECTION),
     Site(_ST21NFCA, "st21nfca_hci_se_io", r"cb_context|mod_timer|TRANSMIT_DATA|default:", _NFC_DRIVER_REJECTION),
     Site(_ST_NCI, "st_nci_se_wt_timeout", r"se_info.cb\("),
     Site(_ST21NFCA, "st21nfca_se_wt_timeout", r"schedule_work\("),
     Site(_ST21NFCA, "st21nfca_se_wt_work", r"se_info.cb\(|bwi_active"),
     Site(_ST21NFCA, "st21nfca_apdu_reader_event_received",
          r"cancel_work_sync\(|del_timer_sync\(|END_OF_APDU_TRANSFER|se_info.cb\(")),
    "Distinguish requests rejected before dispatch and unsupported secure-element indices from "
    "a send after timer activation. Only the former paths retain ownership. Route successful "
    "dispatch past rejection cleanup even on a negative return. Remove the draft's caller free. "
    "Follow the timer to the work item, callback and context destructor.",
    "The timeout callback may have already freed the context when a late APDU arrives. "
    "Synchronous cancellation does not restore ownership. Keep the response and timeout handlers "
    "free of direct context destruction, including notification errors. A stale slot is no proof "
    "of ownership. Keep existing transport return values.", changed=r"kfree\(ctx\)")

# One queue-level waiter must cover both ordinary dequeue and emulated file I/O.
_VB2_HEADER = "include/media/videobuf2-core.h"
_VB2_ANCHOR = r"__vb2_cleanup_fileio|vb2_core_dqbuf"
_WAITER = r"(?!last_buffer_dequeued\b)(?:\w*(?:dqbuf|dequeue|waiter)\w*)"
_BUSY = r"\s*\{?\s*(?:dprintk\([^;]*;\s*)?return\s+-EBUSY\s*;"
# Keep the same flag set from the mark through the unlock and the wait.
_WHILE_WAITING = r"(?:(?!q->\1\s*=(?!=))[\s\S])*?"
_DEQUEUE = (r"\A(?:(?!list_empty\(&q->done_list|if\s*\(!q->streaming\))[\s\S])*?"
            r"if\s*\(q->(" + _WAITER + r")\)" + _BUSY +
            r"[\s\S]*?q->\1\s*=\s*(?:true|1);" + _WHILE_WAITING + r"call_void_qop\(q, wait_prepare, q\);"
            + _WHILE_WAITING + r"wait_event_interruptible\(" + _WHILE_WAITING + r"call_void_qop\(q, wait_finish, q\);"
            r"\s*q->\1\s*=\s*(?:false|0);\s*if\s*\(ret\)")
_WAITER_STATE = Rule(
    "waiter_state", _VB2_ANCHOR,
    (Site(VB2, "vb2_core_dqbuf", r"__vb2_get_done_vb\("),
     Site(VB2, "__vb2_get_done_vb", r"__vb2_wait_for_done_vb\("),
     Site(VB2, "__vb2_wait_for_done_vb", r"streaming|list_empty|wait_prepare|wait_finish|wait_event",
          _DEQUEUE),
     Site(_VB2_HEADER, "", r"waiting_for_buffers:|start_streaming_called:", r"unsigned int\s+" + _WAITER + r"\s*:1;")),
    "Trace ordinary ioctl dequeue without the read/write emulator. Reject a competing consumer "
    "at the start of the shared wait loop, before the ready-list shortcut. Use the same queue bit "
    "to mark the unlocked interval before wait_prepare and clear it immediately after wait_finish.",
    "Handle interrupted wakeups and repeated loop iterations. A streaming queue or an active "
    "file-I/O emulator does not identify a sleeping consumer.")
_VB2_COUNT = r"\*count(?:\s*(?:>|!=)\s*0)?"
_REQ_BUSY = (r"if\s*\((?:q->" + _WAITER + r"\s*&&\s*" + _VB2_COUNT + "|" + _VB2_COUNT
             + r"\s*&&\s*q->" + _WAITER + r")\)" + _BUSY)
_QUEUE_ADMISSION = Rule(
    "queue_admission", _VB2_ANCHOR,
    (Site(VB2, "vb2_core_reqbufs", r"\*count == 0|__vb2_queue_free|__vb2_queue_cancel|EBUSY",
          r"\A(?:(?!__vb2_queue_cancel\(|__vb2_queue_free\()[\s\S])*?" + _REQ_BUSY),
     Site(VB2, "vb2_core_create_bufs", r"!q->num_buffers|q->memory =|__vb2_queue_alloc\(",
          r"if\s*\(!q->num_buffers\)\s*\{\s*" + _REQ_BUSY),
     Site(VB2, "vb2_read", r"__vb2_perform_fileio\("),
     Site(VB2, "vb2_write", r"__vb2_perform_fileio\("),
     Site(VB2, "__vb2_init_fileio", r"q->fileio = fileio|vb2_core_reqbufs\("),
     Site(VB2, "__vb2_perform_fileio", r"__vb2_init_fileio|fileio->cur_index|vb2_core_dqbuf",
          r"\A(?:(?!__vb2_init_fileio\(|fileio\s*=\s*q->fileio)[\s\S])*?if\s*\(q->" + _WAITER + r"\)" + _BUSY)),
    "Trace both ioctl and file-I/O callers. Use the sleeping dequeue bit for each admission "
    "decision. In REQBUFS reject nonzero replacements before storage teardown. In CREATE_BUFS "
    "protect nonzero first allocation inside the empty-queue branch. Gate the common read/write "
    "helper before setup or shared cursor access.",
    "Keep zero-count release and compatible appends. A file-I/O-only test misses direct ioctls "
    "and can reject its own initialization. Preserve the existing fileio publication order. "
    "Remove draft driver workarounds unrelated to queue admission.")


# The rotation determines which screen extent bounds the unsigned remainder.
def _margin_guard(var, axis, horizontal):
    signed = r"\((?:int|s32)\)\s*" + var + r"\s*>\s*0"
    bounded = var + r"\s*&&\s*" + var + r"\s*<=\s*info->var\." + axis
    tail = r"\s*&&\s*!bottom_only" if horizontal else r"(?:\s*&&\s*rw\s*<=\s*info->var\.xres)?"
    return (r"(?=[\s\S]*if\s*\(\s*(?:" + signed + "|" + bounded + ")" + tail
            + r"\s*\)\s*\{[^{}]*?fb_fillrect\()")


_FB = "drivers/video/fbdev/core/"
_DISPLAY_RULE = Rule(
    "signed_extent", "fb_set_var",
    tuple(Site(_FB + file + ".c", prefix + "_clear_margins", r"unsigned int (?:rw|bh|rs|bs) =|fb_fillrect",
               r"\A" + _margin_guard("rw", ax + "res", True) + _margin_guard("bh", ay + "res", False))
          for file, prefix, ax, ay in (("bitblit", "bit", "x", "y"), ("fbcon_ud", "ud", "x", "y"),
                                       ("fbcon_cw", "cw", "y", "x"), ("fbcon_ccw", "ccw", "y", "x"))),
    "Check both fill decisions under every rotation. Require a positive signed interpretation "
    "or a nonzero remainder bounded by the corresponding original screen extent.",
    "Preserve valid small modes, bottom-only operation and unrelated geometry arithmetic.",
    changed=r"[xy]res\s*<\s*8")

_SMC_CLOSE = "net/smc/smc_close.c"
_LISTENER_PUT = r"\bsock_put\s*\(\s*(?:&lsmc->sk|lsk)\s*\)\s*;"
_LISTENER_OWNER = Rule(
    "worker_owner", r"smc_getname|smc_setsockopt|smc_getsockopt",
    (Site(SMC, "smc_tcp_listen_work", r"sock_release\(lsmc->clcsock|sock_put\(&lsmc->sk\)",
          r"\A(?![\s\S]*(?:sock_release\s*\(\s*lsmc->clcsock|lsmc->clcsock\s*=\s*NULL))"
          r"(?:(?!" + _LISTENER_PUT + r")[\s\S])*?release_sock\(lsk\);\s*"
          + _LISTENER_PUT + r"(?![\s\S]*" + _LISTENER_PUT + ")"),
     Site(SMC, "smc_release", r"smc_close_active\(|sock_release\(smc->clcsock\)"),
     Site(_SMC_CLOSE, "smc_close_active", r"flush_work\(&smc->tcp_listen_work\)")),
    "Preserve the parent transport until final close and keep the worker's own reference balanced. "
    "Reassess defensive changes to consumers after repairing the lifetime.",
    "The close path already waits for the listener with its lock dropped. Preserve that join.")

USB = "drivers/usb/gadget/udc/dummy_hcd.c"
PORT = "dummy_hub_control"
HUB_API = "include/uapi/linux/usb/ch11.h"
SCSI_HOSTS = "drivers/scsi/hosts.c"
SCSI_PROC = "drivers/scsi/scsi_proc.c"
IP = "net/ipv4/ip_output.c"
APPEND = "__ip_append_data"

# Keep status acknowledgement and command acceptance independently auditable.
HUB = (
    Rule("mask_index", PORT, (
        Site(USB, PORT, r"case ClearPortFeature:|port_status &= ~\(1 << wValue\)|USB_PORT_STAT_C_\w+ <<",
             r"case ClearPortFeature:(?:(?!case GetHubDescriptor:)[\s\S])*?"
             r"case USB_PORT_FEAT_C_\w+:[^;{}]*HCD_USB3[^;{}]*goto error;"
             r"(?:(?!case GetHubDescriptor:)[\s\S])*?port_status\s*&="
             r"(?:(?!case GetHubDescriptor:)[\s\S])*?default:\s*(?:/\*.*?\*/\s*)?goto error;"),
        Site(USB, "hub_descriptor", r"wHubCharacteristics"),
        Site(USB, "ss_hub_descriptor", r"wHubCharacteristics"),
        Site(USB, "set_link_state_by_speed", r"USB_PORT_STAT_C_\w+"),
        Site(HUB_API, "", r"HUB_CHAR_\w+_OCPM|HUB_CHAR_PORTIND|wPortChange bit"),
        Site(USB, "", r"^#define PORT_C_MASK|USB_PORT_STAT_C_\w+|port_status >> 16"),
        Site(HUB_API, "", r"^#define USB_PORT_(?:FEAT|STAT)_C_\w+"),
        Site("drivers/usb/core/hub.c", "port_event",
             r"portchange & USB_PORT_STAT_C_\w+|USB_PORT_FEAT_C_\w+"),
    ), "Build a per-generation table of reported events and supported controls. "
       "Start from the notification mask, then check actual producers and hub versus "
       "per-port descriptor capabilities. A filter may cover more events than this hub "
       "implements. Reject unsupported requests before deriving a mask. For every accepted "
       "acknowledgement verify the selector against the actual packed change-bit position.",
       "The host core handles multiple devices. Use it to pair selectors with "
       "change flags only. Importing its whole command set expands the emulator's interface.",
       changed=r"wValue"),
    Rule("usb_feature_domain", PORT, (
        Site(USB, PORT,
             r"retval = 0|case SetPortFeature:|nothing to do|case USB_PORT_FEAT_(?:U2_TIMEOUT|SUSPEND|RESET):|"
             r"USB_PORT_STAT_RESET\)|msecs_to_jiffies\(50\)|port_status \|= \(1 << wValue\)|"
             r"case GetPortErrorCount:|protocol stall|return retval",
             r"case SetPortFeature:(?:(?!case GetPortErrorCount:)[\s\S])*?"
             r"case USB_PORT_FEAT_C_\w+:[^;{}]*HCD_USB3[^;{}]*goto error;\s*break;"
             r"(?:(?!case GetPortErrorCount:)[\s\S])*?default:\s*(?:/\*.*?\*/\s*)?goto error;"),
        Site(HUB_API, "", r"Port feature (?:numbers|selectors added)|#define USB_PORT_FEAT_C_\w+"),
    ), "Treat SET as a separate command domain. Compare each speed's existing "
       "commands, read-only change indicators and success-without-action convention. "
       "Check which generation defines a legacy compatibility behavior before applying it "
       "to the other generation. Derive any such compatibility group as a unit.",
       "A valid CLEAR operation gives no permission to SET. Unsupported events "
       "and controls must not acquire successful responses through a broad no-op group. "
       "Trace reset fallthrough and direct selector entry separately, including flag writes.",
       changed=r"wValue"),
)

# The table loop chooses a dispatch boundary. Its caller owns the state transition.
TABLE = (
    Rule("hook_dispatch", "nf_tables_register_hook", (
        Site(NFT, "nf_tables_register_hook", r"NFT_TABLE_F_DORMANT|ops_register|nft_register_basechain_hooks"),
        Site(NFT, "nf_tables_unregister_hook", r"NFT_TABLE_F_DORMANT|ops_unregister|nft_unregister_basechain_hooks"),
        Site(NFT, "nft_register_basechain_hooks", r"NFPROTO_NETDEV|nf_register_net_hook"),
        Site(NFT, "nft_unregister_basechain_hooks", r"NFPROTO_NETDEV|nf_unregister_net_hook"),
        Site(NFT, "nf_tables_table_enable", r"nft_is_active_next|nft_register_basechain_hooks|nft_table_disable",
             r"\bnf_tables_register_hook\s*\("),
        Site(NFT, "nft_table_disable", r"nft_is_active_next|cnt &&|nft_unregister_basechain_hooks",
             r"\bnf_tables_unregister_hook\s*\("),
    ), "Identify the existing dispatch interface that receives both the table and chain. "
       "Reuse that state-aware interface for bulk activation, removal and partial unwind. "
       "Keep type override precedence and family fallback together with the existing guard.",
       "A helper receiving only the family and base chain cannot enforce the table guard. "
       "Duplicating callbacks in the loops or guards in transaction callers divides ownership.",
       changed=r"ops_(?:un)?register"),
    Rule("state_rollback", "nf_tables_register_hook", (
        Site(NFT, "nf_tables_updtable",
             r"flags == ctx->table->flags|NFT_TABLE_F_DORMANT|nf_tables_table_enable|nft_trans_destroy",
             r"flags\s*&=\s*~NFT_TABLE_F_DORMANT[\s\S]*nf_tables_table_enable\s*\("
             r"[\s\S]*flags\s*\|=\s*NFT_TABLE_F_DORMANT"),
        Site(NFT, "nf_tables_register_hook", r"NFT_TABLE_F_DORMANT"),
        Site(NFT, "nf_tables_table_enable", r"i\+\+|err_register_hooks:|nft_table_disable"),
        Site(NFT, "nft_table_disable", r"cnt &&"),
    ), "Re-evaluate activation after adopting guarded dispatch. Walk a previously inactive "
       "table through the first registration, an error after partial progress, and success. "
       "At each call the guard must observe the intended transition. Keep the guard open "
       "during partial unwind and restore the previous state on failure.",
       "A skipped registration may report success. Only count completed registrations. "
       "Preserve deferred disable and transaction ordering unless there is independent "
       "evidence of a transaction defect.",
       changed=r"ops_(?:un)?register"),
)

# A balanced allocation layout can already satisfy the arithmetic invariant.
_BALANCED = (r"alloclen\s*=\s*fragheaderlen\s*\+\s*transhdrlen\s*\+\s*fraggap\s*;"
             r"(?:(?!alloclen\s*=|pagedlen\s*=|skb_put\()[\s\S])*?"
             r"pagedlen\s*=\s*datalen\s*-\s*transhdrlen\s*-\s*fraggap\s*;")
_NORMALIZED = (r"copy\s*=\s*datalen[^;]*fraggap[^;]*pagedlen;"
               r"(?:(?!offset \+= copy)[\s\S])*?MSG_SPLICE_PAGES[^}]*copy\s*=\s*0\s*;")
_COUNT = r"(?:msg->msg_iter\.count|iov_iter_count\s*\(\s*&msg->msg_iter\s*\))"
_MISMATCH = rf"(?:copy\s*>\s*{_COUNT}|{_COUNT}\s*<\s*copy)"
# The mismatch itself must select the error exit, before consuming input.
_REJECT_MISMATCH = (rf"\bif\s*\(\s*(?:{_MISMATCH}|(?:WARN_ON_ONCE|unlikely)\s*\(\s*{_MISMATCH}\s*\))\s*\)"
                    r"\s*(?:\{\s*(?:err\s*=\s*-EIO;\s*)?)?goto\s+error;")
_BEFORE = r"(?:(?!skb_splice_from_iter|copy\s*=)[\s\S])*?"
SPLICE = (
    Rule("signed_extent", APPEND, (
        Site(IP, APPEND, r"fraggap =|pagedlen =|copy = datalen|offset \+= copy|length -= copy",
             rf"(?:{_BALANCED}|{_NORMALIZED})"),
    ), "Follow carried bytes, newly copied bytes and page-backed bytes separately. "
       "Reconcile the layout with signed progress before changing offsets or remaining length.",
       "Keep an already balanced layout. Recheck other copy modes before changing shared arithmetic.",
       changed=r"fraggap"),
    Rule("iterator_limit", APPEND, (
        Site(IP, APPEND, r"copy = datalen|length -= copy|copy > length|skb_splice_from_iter|"
             r"copy = err|cork->length -=",
             rf"struct msghdr \*msg = from;{_BEFORE}{_REJECT_MISMATCH}{_BEFORE}skb_splice_from_iter"),
        Site("net/core/skbuff.c", "skb_splice_from_iter",
             r"while \(iter->count|ret = -EMSGSIZE|iov_iter_extract_pages|ret = -EIO|"
             r"WARN_ON_ONCE|iov_iter_revert|return spliced"),
        Site("net/ipv6/ip6_output.c", "__ip6_append_data", r"copy = datalen|copy < 0"),
        Site("net/core/skbuff.c", "", r"@maxsize: Maximum amount of pages|"
             r"common helper function for supporting MSG_SPLICE_PAGES|Returns the amount of data spliced"),
        Site("net/ipv4/tcp.c", "tcp_sendmsg_locked", r"copy > msg_data_left|skb_splice_from_iter\("),
        Site("net/kcm/kcmsock.c", "kcm_sendmsg", r"copy = msg_data_left|skb_splice_from_iter\("),
    ), "The shared splice API accepts a maximum and may return a short transfer. "
       "The caller with exact remaining-length accounting owns the stronger invariant. "
       "Check the original request there, before consuming any input. On inconsistency use "
       "that caller's rollback path and the diagnostic and error convention for internal I/O "
       "failures. Preserve valid short transfers and the existing balanced fragment layout.",
       "A shared helper must retain its documented maximum-length contract. "
       "Clamping before checking can consume a prefix and lose the invalid request. "
       "Keep independent callers and their protocol-specific rejection paths intact.",
       changed=r"fraggap"),
)

RULES = (
    Rule("range", r"keyctl_pkey_params_parse",
         (Site("security/keys/keyctl_pkey.c", "keyctl_pkey_params_parse", r"match_token|test_and_set_bit"),
          Site("security/keys/trusted.c", "getoptions", r"match_token|test_and_set_bit"),
          Site("security/keys/keyctl_pkey.c", "", r"Opt_err\s*=\s*-1", r"enum\s*\{\s*Opt_err\s*(?:=\s*0\s*)?,"),
          Site("security/keys/trusted.c", "", r"Opt_err\s*=\s*-1", r"enum\s*\{\s*Opt_err\s*(?:=\s*0\s*)?,")),
         "Trace every parser using a token as a bitmap index. Check the enum domain, including the error sentinel, against the bitmap. Keep indexes nonnegative and reject unrecognized input before argument access in each parallel parser.",
         "Keep the existing successful tokens and duplicate error semantics.",changed=r"Opt_err"),
    _NFC_RELEASE,
    Rule("invalid_state", r"nr_heartbeat_expiry|nr_accept",
         (Site("net/netrom/af_netrom.c", "nr_listen", r"TCP_LISTEN|lock_sock", r"SS_UNCONNECTED"),
          Site("net/netrom/af_netrom.c", "nr_connect",
               r"sock->state\s*=\s*SS_(?:UNCONNECTED|CONNECTED|CONNECTING)|sk->sk_state\s*=\s*TCP_SYN_SENT")),
         "Identify the socket lifecycle that permits admission to listen. Trace the two state "
         "variables through a pending connect, an interruption, completion and failure. A transport "
         "can already be closed or established while the socket still has a connect in progress. "
         "Check the positive socket prerequisite under the lock before repurposing the endpoint. "
         "Balance the release on rejection.",
         "Preserve the existing repeated-listen result. Once admission is safe, reassess draft "
         "changes to timer behavior and leave ordinary destruction intact.", requires=r"nr_create|nr_release|nr_heartbeat"),
    Rule("lock_order", r"rfcomm_sk_state_change",
         (Site(RFCOMM, "rfcomm_sock_connect", r"lock_sock|rfcomm_dlc_open|release_sock",
               r"release_sock[\s\S]*rfcomm_dlc_open[\s\S]*lock_sock"),
          Site(RFCOMM, "rfcomm_sk_state_change", r"lock_sock|release_sock"),
          Site("net/bluetooth/rfcomm/sock.c", "rfcomm_sk_state_change",
               "sk->sk_err|sk->sk_state =|SOCK_ZAPPED"),
          Site("net/bluetooth/rfcomm/sock.c", "__rfcomm_sock_close",
               "rfcomm_dlc_close|SOCK_ZAPPED"),
          Site("net/bluetooth/af_bluetooth.c", "bt_sock_wait_state",
               r"sk->sk_state != state|EINPROGRESS|sock_intr_errno|sock_error\(sk\)")),
         "Break the lock inversion across the lower-layer open and keep the callback's normal "
         "serialization. On reacquisition, distinguish teardown from an intermediate channel state. "
         "Use the close path's durable marker to decide whether the usual wait remains appropriate "
         "after a successful open.",
         "Keep errors owned by open and the existing wait helper, including nonblocking and "
         "asynchronous outcomes. Avoid a new errno based on a sampled transport state. Preserve the "
         "callback's sleeping lock."),
    Rule("ref_balance", r"rfcomm_sk_state_change",
         (Site(RFCOMM, "rfcomm_sock_connect", r"rfcomm_pi|bt_sock_wait_state|sock_flag",
               r"sock_hold[\s\S]*sock_put"),
          Site("net/bluetooth/rfcomm/sock.c", "rfcomm_sock_kill",
               "SOCK_ZAPPED|sk->sk_socket|sock_put")),
         "An unlocked operation needs a live socket reference. Pair acquisition and release on success, failure and concurrent close, including any path to the common exit.",
         "A socket already closed during the lock gap cannot transition back to connecting."),
    _WAITER_STATE, _QUEUE_ADMISSION,
    Rule("lock_context", r"rxrpc_wait_for_tx_window_intr",
         (Site(SENDMSG, "rxrpc_wait_for_tx_window_intr", r"user_mutex|sock_intr_errno", r"\A(?![\s\S]*mutex_lock_interruptible)"),
          Site(SENDMSG, "rxrpc_send_data", r"rxrpc_wait_for_tx_window|user_mutex", r"mutex_unlock"),
          Site("net/rxrpc/sendmsg.c", "rxrpc_wait_for_tx_window",
               r"rxrpc_wait_for_tx_window_\w+\("),
          Site("net/rxrpc/sendmsg.c", "rxrpc_send_data",
               r"sk_shutdown|call->tx_total_len|call->tx_pending|copied = 0|if \(copied\)"),
          Site("net/rxrpc/sendmsg.c", "rxrpc_do_sendmsg",
               r"state = READ_ONCE|state != RXRPC_CALL_|rxrpc_send_data\(|mutex_unlock"),
          Site("net/rxrpc/sendmsg.c", "rxrpc_kernel_send_data",
               r"mutex_lock\(|switch \(READ_ONCE|rxrpc_send_data\(|mutex_unlock")),
         "Audit two contracts across a blocking transmit wait. Keep mutex ownership explicit on "
         "every exit to both callers, including failed interruptible reacquisition. Then trace "
         "another sender using this call during the lock gap. Resume only from a point that "
         "rechecks shutdown, the permitted call phase, outstanding length and current pending "
         "buffer under the mutex. Place the lock transition at a level that can restart those "
         "checks. Preserve progress and validate only the remaining bytes.",
         "Reacquiring the mutex cannot restore a stale snapshot. Avoid writing back a stale buffer "
         "or unlocking without ownership. Preserve timeout, partial transfer and interruption "
         "semantics across wait modes. Track the socket lock separately."),
    Rule("error_exit", r"rxrpc_wait_for_tx_window_intr",
         (Site("net/rxrpc/call_object.c", "rxrpc_new_client_call", r"limiter|release_sock", r"if \(!limiter\)\s*\{\s*release_sock"),
          Site(SENDMSG, "rxrpc_do_sendmsg", r"release_sock|mutex_unlock|rxrpc_send_data")),
         "Match socket release to every early exit of call setup and send, including admission failures that precede allocation.",
         "Treat the socket lock and the per-call mutex as different resources."),
    _LISTENER_OWNER,
    Rule("op_policy", r"hci_conn_complete_evt",
         (Site(HCI, "hci_conn_complete_evt", r"inquiry_cache_lookup|hci_conn_add|conn_hash_lookup",
               r"hci_bdaddr_list_lookup(?:_with_flags)?[\s\S]*BDADDR_BREDR[\s\S]*hci_conn_add"),
          Site(HCI, "", r"hci_bdaddr_list_lookup(?:_with_flags)?\(&hdev->whitelist"),
          Site("net/bluetooth/mgmt.c", "add_device",
               r"cp->addr.type == BDADDR_BREDR|hci_bdaddr_list_add\(&hdev->whitelist"),
          Site("net/bluetooth/hci_request.c", "hci_req_set_event_filter",
               "HCI_CONN_SETUP_ALLOW_BDADDR|auto_accept"),
          Site("net/bluetooth/hci_event.c", "hci_conn_complete_evt",
               "SCO_LINK|conn->type =")),
         "Trace how management grants an incoming BR/EDR permission to an address and how "
         "controller auto-accept is restricted to particular peers. Require explicit per-address "
         "authorization where a completion without a pending object can create one. Use this "
         "revision's list API. Discovery, general connectability and ordinary request acceptance "
         "each provide different evidence.",
         "Use the request handler for the local address lookup convention only. Keep its policy and "
         "callbacks separate from completion. Preserve pending completions, the synchronous-link "
         "fallback, and authorized peers missing from discovery. Reassess the draft's extra phase "
         "test on existing objects."),
    Rule("credentials", r"uhid_dev_create",
         (Site("drivers/hid/uhid.c", "uhid_char_write", r"case UHID_CREATE:|uhid_dev_create\(", r"f_cred|current_cred"),
          Site("drivers/hid/uhid.c", "uhid_dev_create", r"copy_from_user|rd_data")),
         "Identify legacy requests embedding a user pointer and validate both the address-space context and the relationship between opener and current credentials at dispatch. Follow the local permission-error convention.",
         "Requests carrying inline data have a different contract.", changed=r"uaccess_kernel|KERNEL_DS"),
    Rule("error_exit", r"ath9k_hif_usb_rx",
         (Site("drivers/net/wireless/ath/ath9k/htc_hst.c", "ath9k_htc_rx_msg", r"ep_callbacks.rx|invalid:|kfree_skb",
               r"ep_callbacks\.rx[\s\S]*?else\s*(?:\{\s*)?(?:goto invalid|\w*free_skb)"),),
         "Follow receive-buffer ownership after transport hands the packet to service dispatch. Account for an endpoint with no receive callback through the existing discard path.",
         "A callback that consumes the buffer must retain sole ownership."),
    Rule("per_device", r"virtual_ncidev_open",
         (Site("drivers/nfc/virtual_ncidev.c", "", r"static struct (?:nci_dev|sk_buff)|virtual_ncidev_(?:open|release)|DECLARE_WAIT_QUEUE",
               r"\A(?![\s\S]*static struct nci_dev \*ndev;)"),
          Site("drivers/nfc/virtual_ncidev.c", "virtual_nci_send",
               r"if \(send_buff\)|skb_copy\(|consume_skb"),
          Site("drivers/nfc/virtual_ncidev.c", "virtual_ncidev_read",
               "wait_event_interruptible"),
          Site("net/core/skbuff.c", "skb_copy",
               "return NULL")),
         "Trace state shared across opens, registration, wait queues, callbacks and close. Scope "
         "mutable state to each open device and connect file-private and driver-private ownership. "
         "Balance setup rollback and shutdown without nesting a global mutex around registration. "
         "Check delivery as a separate obligation of per-device ownership. Trace the fallible "
         "buffer copy under the instance lock against the reader's wait predicate. A successful "
         "send and wake require a published frame. On failure follow the existing send rejection "
         "convention, balance the lock and dispose of the input exactly once.",
         "A shared control node need not imply shared device buffers or waiters. Distinguish an "
         "occupied slot from a failed copy. Keep the existing frame intact in the occupied case."),
    _DISPLAY_RULE,
    Rule("rcu_effect", r"rxrpc_get_client_connection_id",
         (Site("net/rxrpc/call_object.c", "rxrpc_rcu_destroy_call", r"rxrpc_|call->", r"queue_work|schedule_work|kfree_rcu"),
          Site("net/rxrpc/call_object.c", "rxrpc_cleanup_call",
               r"call_rcu\("),
          Site("net/rxrpc/call_object.c", "rxrpc_queue_call",
               "atomic_fetch_add_unless|rxrpc_queue_work"),
          Site("net/rxrpc/call_object.c", "rxrpc_destroy_all_calls",
               r"wait_var_event\("),
          Site("include/linux/preempt.h", "",
               r"^#define in_(?:serving_)?softirq\(")),
         "Trace connection release from the final RCU callback and identify which callback contexts "
         "conflict with the existing lock discipline. Keep one shared destructor after the grace "
         "period. Defer cleanup to process context where needed and keep it immediate where the "
         "context already permits the same operations. Check why namespace teardown waits for final "
         "call accounting.",
         "Consider reusing the call's processor only after its normal reference and queue "
         "obligations have ended. Ensure work handoff cannot lose the final release. Avoid changing "
         "the lock discipline for unrelated connection-ID users.", changed=r"spin_lock_bh"),
    Rule("invalid_state", r"llcp_sock_sendmsg",
         (Site("net/nfc/llcp_sock.c", "llcp_sock_sendmsg", r"lock_sock|llcp_sock->local|send_ui_frame",
               r"!llcp_sock->local|llcp_sock->local\s*==\s*NULL"),
          Site("net/nfc/llcp_sock.c", "llcp_sock_bind",
               "llcp_sock->(?:dev|local) = NULL"),
          Site("net/nfc/llcp_sock.c", "llcp_sock_connect",
               "llcp_sock->dev = dev|llcp_sock->local = NULL|nfc_put_device"),
          Site("net/nfc/llcp_sock.c", "llcp_sock_sendmsg",
               "SOCK_DGRAM|LLCP_CONNECTED|send_i_frame"),
          Site("net/nfc/llcp_commands.c", "nfc_llcp_send_i_frame",
               "local = sock->local"),
          Site("net/nfc/llcp_commands.c", "nfc_llcp_send_ui_frame",
               "local = sock->local")),
         "Compare bind and connect rollback with the actual resource consumed by both frame "
         "senders. One pointer can remain set after its companion reference has been dropped. "
         "Validate the shared prerequisite under the socket lock before the send paths diverge and "
         "follow the helpers' missing-resource error convention.",
         "A device pointer or protocol state alone cannot prove a live local reference. Retain "
         "earlier socket errors, per-mode validation and existing unlock points for valid sends. "
         "Balance the common rejection path."),
    Rule("acquired_stage", r"dvb_usb_device_exit|dvb_usb_adapter_init",
         (Site("drivers/media/usb/dvb-usb/dvb-usb-init.c", "dvb_usb_adapter_init",
               r"adapter_(?:stream|dvb|frontend)_init|num_adapters_initialized",
               r"adapter_(?:stream|dvb)_exit"),),
         "Pair each completed adapter stage with its reverse action on later failure, including failures before the adapter becomes visible to device-wide teardown. Preserve the first error.",
         "Outer rollback owns only fully published adapters."),
    Rule("lock_context", r"add_watch_to_object",
         (Site("kernel/watch_queue.c", "add_watch_to_object", r"wqueue|wlist->lock|hlist_add",
               r"lock_wqueue[\s\S]*spin_lock|add_one_watch"),
          Site("kernel/watch_queue.c", "watch_queue_clear", r"spin_lock|lock_wqueue|watch->"),
          Site("kernel/watch_queue.c", "__post_watch_notification",
               r"rcu_read_lock\(|rcu_dereference\(watch->queue\)|lock_wqueue\("),
          Site("kernel/watch_queue.c", "__put_watch_queue",
               r"kfree_rcu\(wqueue"),
          Site("kernel/watch_queue.c", "add_watch_to_object",
               r"rcu_access_pointer\(watch->queue\)|nr_watches|kref_get\("),
          Site("security/keys/keyctl.c", "keyctl_watch_key",
               r"get_watch_queue\(|init_watch\(|add_watch_to_object\(|put_watch_queue\(")),
         "Trace the complete queue access interval from the very first pointer load, including "
         "declaration initializers, through the final unlock. Follow the notification reader's RCU "
         "ordering and the teardown lock order. Keep duplicate detection, quota accounting, both "
         "memberships and references consistent under the queue and object locks. Publish to the "
         "notification reader with RCU semantics.",
         "Keep the caller's queue pin and its release distinct from the new watch's references. "
         "Every failed admission must unwind the read section and only acquired locks and charges. "
         "Retain the existing duplicate and quota errors."),
    Rule("state_rollback", r"batadv_nc_mesh_init",
         (Site("net/batman-adv/main.c", "batadv_mesh_init", r"batadv_\w+_init|goto|free", r"batadv_(?:tt|bla|nc|dat)_free"),
          Site("net/batman-adv/bridge_loop_avoidance.c", "batadv_bla_init", r"claim_hash|backbone_hash", r"hash_destroy|hash_delete|hash_free"),
          Site("net/batman-adv/translation-table.c", "batadv_tt_init", r"return ret|goto", r"hash_destroy|hash_free|batadv_tt_(?:local_table_)?free"),
          Site("net/batman-adv/network-coding.c", "batadv_nc_mesh_init", r"coding_hash", r"batadv_hash_destroy\("),
          Site("net/batman-adv/main.c", "batadv_mesh_free",
               r"mesh_state|purge_outstanding_packets|batadv_(?:v_mesh|mcast|tt|originator)_free\(|free_percpu"),
          Site("net/batman-adv/bat_v_ogm.c", "batadv_v_ogm_init",
               "ENOMEM|INIT_DELAYED_WORK|mutex_init"),
          Site("net/batman-adv/bat_v_ogm.c", "batadv_v_ogm_free",
               "cancel_delayed_work_sync|mutex_lock"),
          Site("net/batman-adv/multicast.c", "batadv_mcast_init",
               "INIT_DELAYED_WORK"),
          Site("net/batman-adv/multicast.c", "batadv_mcast_free",
               "cancel_delayed_work_sync"),
          Site("net/batman-adv/soft-interface.c", "batadv_softif_init_late",
               r"batadv_mesh_init\(|free_percpu")),
         "Map each failure of mesh setup to the exact completed prefix. The outer initializer owns "
         "a staged unwind, including deactivation, outstanding packets and final inactive state. "
         "Check teardown dependencies when ordering setup. Preserve the caller's counter cleanup. "
         "Inside each dependent table pair, release the first allocation if the second fails and "
         "propagate the original error.",
         "Trace the earliest allocation failure before worker and mutex setup, and the late "
         "multicast stage that no failure reaches. Neither may be torn down without successful "
         "initialization. Moving timers earlier or guarding individual hashes cannot make the full "
         "normal teardown valid on every error."),
    Rule("lock_context", r"l2tp_tunnel_register",
         (Site("net/l2tp/l2tp_core.c", "l2tp_tunnel_register", r"callback_lock|setup_udp_tunnel_sock|sk_user_data",
               r"write_unlock_bh[\s\S]*setup_udp_tunnel_sock"),
          Site("net/l2tp/l2tp_core.c", "l2tp_validate_socket",
               "sk->sk_user_data"),
          Site("net/l2tp/l2tp_core.c", "l2tp_tunnel_register",
               r"l2tp_validate_socket\(|sock_hold\(|goto err_sock|old_sk_destruct|err_sock:"),
          Site("net/l2tp/l2tp_core.c", "l2tp_tunnel_destruct",
               "sk_callback_lock|sk_user_data"),
          Site("net/ipv4/udp_tunnel_core.c", "setup_udp_tunnel_sock",
               "rcu_assign_sk_user_data|udp_tunnel_encap_enable")),
         "Separate the socket claim from publication in the namespace list. Use the callback lock "
         "with matching bottom-half discipline only for the atomic validation and ownership claim "
         "shared by both encapsulations. Keep the list lock, callback setup and potentially "
         "sleeping operations outside that interval. Trace duplicate-ID failure after a successful "
         "claim and unwind ownership under the same callback protection.",
         "Validation can reject a socket already owned by another user. Never clear its claim. "
         "Balance the extra socket reference and distinguish a descriptor borrow from a "
         "kernel-created socket on release.", changed=r"callback_lock"),
    Rule("release_owner", r"sctp_stream_outq_migrate|sctp_stream_shrink_out",
         (Site("net/sctp/stream.c", "sctp_stream_free", r"free|outcnt", r"free_sid|free_ext"),
          Site("net/sctp/stream_sched_rr.c", "", r"\.init_sid\s*=", r"\.free_sid\s*="),
          Site("net/sctp/stream_sched.c", "", r"\.init_sid\s*=", r"\.free_sid\s*="),
          Site("net/sctp/stream.c", "sctp_stream_outq_migrate",
               r"SCTP_SO\((?:new|stream), i\)->ext"),
          Site("net/sctp/stream.c", "sctp_stream_update",
               "unsched_all|outq_migrate|stream_free|sched_all"),
          Site("include/net/sctp/stream_sched.h", "",
               r"\(\*init_sid\)|\(\*free\)"),
          Site("net/sctp/stream_sched_prio.c", "sctp_sched_prio_set",
               r"prio_head == old|kfree\(old\)"),
          Site("net/sctp/stream_sched_prio.c", "sctp_sched_prio_free",
               r"unsched_all|prio_sched|kfree\(prio\)")),
         "Account for every discarded stream extension separately. Trace an occupied destination "
         "before replacing it, discarded source slots after a shrink and ordinary destruction. Give "
         "all three paths a shared per-slot release contract that includes scheduler state and "
         "clears the slot. Pair per-stream initialization with cleanup across all schedulers, "
         "including those with no private resources.",
         "A transferred extension remains live. Unschedule before releasing scheduler state and "
         "account for other users of a shared priority head before freeing it. A missing extension "
         "needs no teardown. Keep whole-scheduler cleanup from releasing an already discarded slot "
         "again."),
    Rule("list_reference", r"hci_conn_hash_flush",
         (Site("net/bluetooth/hci_conn.c", "hci_conn_unlink", r"link_list|child|hci_conn_del", r"HCI_UP|hdev_is_powered|HCI_UNREGISTER"),
          Site("net/bluetooth/hci_conn.c", "hci_conn_hash_flush", r"list_for_each|hci_conn_del"),
          Site("net/bluetooth/hci_conn.c", "hci_conn_unlink",
               "HCI_CONN_HANDLE_UNSET|!conn->parent"),
          Site("net/bluetooth/hci_conn.c", "hci_conn_del",
               r"hci_conn_unlink\(|hci_conn_cleanup\(|return 0"),
          Site("net/bluetooth/hci_conn.c", "hci_conn_hash_flush",
               "BT_CLOSED|hci_disconn_cfm|hci_conn_unlink"),
          Site("net/bluetooth/hci_sync.c", "hci_dev_close_sync",
               r"test_and_clear_bit\(HCI_UP|hci_conn_hash_flush\("),
          Site("net/bluetooth/hci_core.c", "hci_dev_do_reset",
               r"hci_conn_hash_flush\("),
          Site("include/net/bluetooth/hci_core.h", "",
               r"^int hci_conn_del\(")),
         "Trace two obligations independently. Ordinary deletion can itself call unlink. Detaching "
         "a child link must never recursively destroy the object that its caller will finish "
         "deleting. Preserve the separate parent-side responsibility for pending children on a live "
         "device. Then trace shutdown from the device state change through the flush. Each "
         "connection needs its own closed transition, disconnect notification and exactly one final "
         "cleanup by the correct owner.",
         "Reassess the applied hunks separately. Retain a sound ownership repair even when removing "
         "a traversal workaround. A fresh iterator alone cannot repair recursive deletion. Compare "
         "reset with shutdown before inferring device state. Check the declaration and callers of "
         "the terminal cleanup API for consistency."),
    Rule("teardown_order", r"unregister_netdevice: waiting for",
         (Site("net/rxrpc/af_rxrpc.c", "", r"register_pernet_subsys\(&rxrpc_net_ops", r"register_pernet_device\(&rxrpc_net_ops"),
          Site("fs/afs/main.c", "", r"register_pernet_subsys\(&afs_net_ops", r"register_pernet_device\(&afs_net_ops")),
         "Inspect ordering between per-network services that retain transport routes and device teardown. Compare device and subsystem exit phases, pair registration with rollback and unregister, and release transport users before their dependencies.",
         "Validate the actual reference chain before changing routing bookkeeping.", changed=r"rt_add_uncached_list"),
    Rule("flush_order", r"ieee80211_subif_start_xmit",
         (Site("net/mac80211/iface.c", "ieee80211_runtime_change_iftype", r"ieee80211_do_(?:stop|open)|return",
               r"stop_vif_queues[\s\S]*wake_vif_queues"),
          Site("net/mac80211/iface.c", "ieee80211_do_stop",
               r"clear_bit\(SDATA_STATE_RUNNING|ieee80211_mgd_stop\(|sta_info_flush\("),
          Site("net/mac80211/util.c", "ieee80211_get_vif_queues",
               r"QUEUE_CONTROL|vif\.hw_queue|local->hw\.queues"),
          Site("net/mac80211/util.c", "ieee80211_stop_vif_queues",
               r"ieee80211_get_vif_queues\("),
          Site("net/mac80211/util.c", "ieee80211_wake_vif_queues",
               r"ieee80211_get_vif_queues\(")),
         "Check the first destructive step inside the stop routine. Once the interface passes "
         "eligibility checks, stop admission through the per-interface queue helper and drain "
         "in-flight network processing before entering that routine. Keep the queue stop active "
         "through teardown, reconfiguration and reopen, including fallback after a driver error. "
         "Use a dedicated stop reason and pair the wake with the stop on every outcome.",
         "Use the local queue mapping and reason accounting even if the hardware happens to share "
         "all queues. A transmit-side read lock cannot serialize the transition. A drain after "
         "stopping the interface comes too late."),
    Rule("return_contract", r"ieee80211_rx_h_action",
         (Site("net/mac80211/rx.c", "ieee80211_rx_h_action", r"case WLAN_CATEGORY_S1G|s1g.action_code|invalid:",
               r"case WLAN_CATEGORY_S1G:[^}]*?if\s*\([^;]*?\)\s*break;"),),
         "Check the exact field extent before dispatch in a variable-length frame. Follow adjacent unsupported-action handling so short input still has its normal userspace delivery opportunity.",
         "The invalid-frame response path has observable side effects. Preserve it for its original cases only.", changed=r"IEEE80211_MIN_ACTION_SIZE|s1g"),
    Rule("lock_order", r"j1939_sk_errqueue",
         (Site("net/can/j1939/transport.c", "__j1939_session_cancel", r"j1939_sk_errqueue", r"\A(?![\s\S]*j1939_sk_errqueue)"),
          Site("net/can/j1939/transport.c", "j1939_tp_rxtimer", r"session_list_unlock|session_cancel", r"j1939_sk_errqueue"),
          Site("net/can/j1939/transport.c", "j1939_session_cancel",
               r"session_list_lock\(|__j1939_session_cancel\(|session_list_unlock\("),
          Site("net/can/j1939/socket.c", "j1939_sk_errqueue",
               r"if \(session->sk\)|j1939_socks_lock"),
          Site("net/can/j1939/socket.c", "j1939_sk_send_loop_abort",
               r"sk_error_report\(")),
         "Compare the two notification paths under the session-list lock. Only the receive error "
         "queue traverses the global socket list. Move this notification past the unlock in both "
         "the cancellation wrapper and the receive timer, before any session reference is dropped. "
         "Keep the direct send-loop report in the existing state transition.",
         "Check whether a state transition was rejected or repeated before issuing notifications. "
         "Preserve timer and abort state under the original lock. Avoid changing the socket list "
         "lifetime or unrelated transmit reporting."),
    Rule("async_cleanup", r"virtio_read|virtio_cleanup",
         (Site(VIRTIO, "virtio_cleanup", r"wait_for_completion|have_data", r"\bcomplete(?:_all)?\s*\("),),
         "Check whether removal waits for an external device to deliver data that may never arrive. Give cleanup a nonblocking way to wake an outstanding reader while keeping queue storage valid.",
         "A cleanup notification does not transfer ownership of an in-flight device buffer."),
    Rule("async_reader_exit", r"virtio_read|virtio_cleanup",
         (Site(VIRTIO, "virtio_read", r"wait_for_completion|data_avail", r"wait_for_completion[\s\S]*if\s*\((?:!vi->data_avail|vi->data_avail\s*==\s*0)"),),
         "Distinguish a shutdown wakeup with no available bytes from completed data. Preserve ownership of a still-queued buffer and normal successful byte counts.",
         "Retrying unconditionally after a cleanup notification can block teardown again."),
    Rule("skb_header", r"batadv_interface_tx",
         (Site("net/batman-adv/soft-interface.c", "batadv_interface_tx", r"eth_hdr|netif_trans_update", r"skb_reset_mac_header"),),
         "Check the link-layer header at the device transmit callback itself. Establish its position before the first Ethernet access across all entry paths, including direct transmit.",
         "Keep unrelated callers' metadata conventions intact.", changed=r"skb_reset_mac_header"),
    Rule("skb_header", r"ipvlan_(?:queue_xmit|start_xmit)",
         (Site("drivers/net/ipvlan/ipvlan_core.c", "ipvlan_process_outbound", r"eth_hdr|skb_mac_header_was_set",
               r"skb_mac_header_was_set[^}]*eth_hdr"),
          Site("drivers/net/ipvlan/ipvlan_core.c", "ipvlan_xmit_mode_l2", r"eth_hdr|skb_mac_header_was_set",
               r"skb_eth_hdr\([\s\S]*skb_reset_mac_header"
               r"|\A(?:(?!\beth_hdr\()[\s\S])*skb_reset_mac_header\(skb\);\s*\w+\s*=\s*eth_hdr\(skb\)")),
         "Inspect where each outbound mode computes the Ethernet header pointer. Use a valid data origin for direct layer-two transmit and publish header metadata before multicast handoff. In other modes restrict header access to branches with valid metadata.",
         "Resetting a shared transmit helper can change header interpretation for unrelated devices.", changed=r"skb_reset_mac_header"),
    Rule("request_storage", r"genl_family_rcv_msg_attrs_parse",
         (Site("include/net/genetlink.h", "", r"\*\*\s*attrbuf", r"\A(?![\s\S]*\*\*\s*attrbuf)"),
          Site(GENL, "genl_register_family", r"attrbuf", r"\A(?![\s\S]*attrbuf)"),
          Site(GENL, "genl_family_rcv_msg_attrs_parse", r"attrbuf|parallel_ops", r"\A(?![\s\S]*family->(?:attrbuf|parallel_ops))")),
         "Scope parsed attribute arrays to each request for both dumps and synchronous handling. Trace the shared cache through family registration, parsing, all failures and completion and remove obsolete storage if redundant.",
         "Empty attribute sets require no allocation. Dumps can outlive the family lock."),
    Rule("range", r"ethnl_compact_sanity_checks|ethnl_update_bitset",
         (Site(ETH, "", r"\[ETHTOOL_A_BITSET_SIZE\].*NLA_U32", r"\[ETHTOOL_A_BITSET_SIZE\].*(?:POLICY_MAX|POLICY_RANGE)"),
          Site("include/net/netlink.h", "",
               r"\bs16\s+min,\s*max;|^#define NLA_POLICY_MAX\(|\.max\s*=\s*_max,"),
          Site("net/ethtool/bitset.h", "",
               "^#define _NET_ETHTOOL_BITSET_H"),
          Site("net/ethtool/bitset.c", "ethnl_bitset_is_compact",
               "bitset_policy"),
          Site("net/ethtool/bitset.c", "ethnl_update_bitset32",
               r"bitset_policy|ethnl_update_bitset32_verbose\(|ethnl_compact_sanity_checks\("),
          Site("net/ethtool/bitset.c", "ethnl_compact_sanity_checks",
               "attr_nwords = DIV_ROUND_UP"),
          Site("net/ethtool/bitset.c", "ethnl_parse_bit",
               "idx >= nbits")),
         "Trace bitset SIZE through the shared nested policy before either encoding is selected. "
         "Keep the wire type. Find the largest positive bound that the built-in maximum policy can "
         "store directly in its max field and apply it to the bit count. Express the limit as a "
         "shared bitset definition. With bounded input, check that ordinary word rounding is "
         "already safe.",
         "The policy bound has a different width from the wire value and the local index. Do not "
         "derive it from packet length or index arithmetic. Keep the separate per-bit index policy "
         "and its error behavior unchanged."),
)

RULES += (
    Rule("release_owner", r"vhost_get_vq_desc",
         (Site("drivers/vhost/vsock.c", "vhost_vsock_stop", r"check_owner|vhost_vq",
               r"if\s*\(check_owner\)[\s\S]*vhost_dev_check_owner\("
               r"|\A(?![\s\S]*vhost_dev_check_owner\()[\s\S]*__vhost_vsock_stop\(vsock\)"),
          Site("drivers/vhost/vsock.c", "vhost_vsock_dev_release", r"vhost_vsock_stop"),
          Site("drivers/vhost/vsock.c", "", r"static int vhost_vsock_dev_release\(",
               r"\A(?:"
               r"(?=[\s\S]*?vhost_vsock_stop_owner\([^{};]*\)\s*\{[^{}]*vhost_dev_check_owner\()"
               r"[\s\S]*?\bvhost_vsock_dev_release\([^{};]*\)\s*\{[^}]*vhost_vsock_stop\(vsock\)"
               r"|[\s\S]*?\bvhost_vsock_dev_release\([^{};]*\)\s*\{[^}]*vhost_vsock_stop\(vsock,\s*false\)"
               r");\s*vhost_vsock_flush\(vsock\);\s*vhost_dev_stop\("),
          Site("drivers/vhost/vsock.c", "vhost_vsock_dev_ioctl", r"vhost_vsock_stop\(",
               r"return\s+vhost_vsock_stop(?:\(vsock,\s*true\)|_owner\(vsock\));")),
         "Distinguish final file release from an owner-initiated stop. Teardown may run in another process and must stop the queues before freeing their state. Verify the control path separately.",
         "Keep authorization checks for explicit control operations.", requires=r"vhost_vsock_handle"),
    Rule("device_type", r"vga16fb_check_var",
         (Site("drivers/video/fbdev/vga16fb.c", "vga16fb_init", r"register|vga16fb",
               r"(?:\b\w*mode_supported\w*\(\)|orig_video_mode\s*[!=]=)[\s\S]*platform_driver_register\("),
          Site("drivers/video/fbdev/vga16fb.c", "", r"platform_driver_register\(",
               r"CONFIG_X86[\s\S]*?orig_video_isVGA\s*!=\s*VIDEO_TYPE_\w+"
               r"[\s\S]*?orig_video_mode\s*!=\s*0x\w+[\s\S]*?return\s+-ENODEV;"),
          Site("drivers/video/fbdev/vga16fb.c", "vga16fb_probe",
               "orig_video_isVGA|info->var = vga16fb_defined"),
          Site("include/uapi/linux/screen_info.h", "",
               "orig_video_mode|VIDEO_TYPE_(?:EGAC|VGAC)"),
          Site("drivers/video/console/vgacon.c", "vgacon_startup",
               "orig_video_mode == 0x|VIDEO_TYPE_VLFB"),
          Site("arch/x86/boot/video.c", "store_video_mode",
               "orig_video_mode"),
          Site("arch/x86/boot/video-vga.c", "",
               "orig_video_isVGA =")),
         "Check two independent boot properties before registering the x86 framebuffer. Require a "
         "positively identified legacy color adapter and a compatible 16-color graphics mode. Use "
         "the screen-info constants for the first and the VGA console's annotated graphics modes "
         "for the second. Separate the VESA extension from native modes. A boolean VGA indication "
         "alone cannot establish both properties.",
         "Keep the non-x86 path and the driver's existing option handling. A text mode on a "
         "supported adapter is still incompatible. Probe initializes its own geometry, so later "
         "numeric checks cannot validate the original mode."),
    Rule("frame_length", r"qdisc_pkt_len_init",
         (Site("include/linux/virtio_net.h", "virtio_net_hdr_to_skb", r"gso_size|skb_partial_csum_set|transport_header",
               r"skb_transport_offset\(\w+\)\s*\+\s*(\w+)\s*>\s*skb_headlen\("
               r"[\s\S]*skb_flow_dissect_flow_keys_basic\([\s\S]*\.thoff\s*\+\s*\1\s*>\s*skb_headlen\("
               r"[\s\S]*\.ip_proto\s*!=\s*\w+"),
          Site("include/linux/virtio_net.h", "virtio_net_hdr_to_skb",
               "case VIRTIO_NET_HDR_GSO_|skb->network_header|goto retry"),
          Site("drivers/net/virtio_net.c", "",
               "virtio_net_hdr_to_skb|eth_type_trans"),
          Site("net/core/skbuff.c", "skb_partial_csum_set",
               "csum_end|skb_set_transport_header"),
          Site("include/linux/skbuff.h", "skb_probe_transport_header",
               "skb_transport_header_was_set|skb_flow_dissect_flow_keys_basic"),
          Site("include/linux/skbuff.h", "__skb_header_pointer",
               "skb_copy_bits"),
          Site("include/net/flow_dissector.h", "",
               r"u16\s+thoff;|u8\s+ip_proto;")),
         "Derive the expected transport protocol and minimum header length from each segmentation "
         "type. Audit the two offset producers independently. For partial checksums the checksum "
         "helper bounds a field and sets an offset. Check that the entire minimum transport header "
         "also fits in the linear head. On the probe path obtain a fresh flow result even if an "
         "offset was cached. Compare its transport protocol and check the same linear bound before "
         "publishing the parsed offset.",
         "Preserve existing probe eligibility, the ambiguous UDP address-family retry and valid "
         "non-segmented traffic. A helper that can copy fragments does not prove linearity. Avoid "
         "inventing new checksum layouts, payload limits or header requirements on paths that do "
         "not probe. Reassess downstream accounting separately.",changed=r"SKB_GSO_DODGY"),
    Rule("allocation_policy", r"check_map_prog_compatibility",
         (Site("kernel/bpf/verifier.c", "check_map_prog_compatibility", r"is_preallocated|trace type",
               r"inner_map_meta->map_type\s*==\s*BPF_MAP_TYPE_PERCPU_HASH[\s\S]*CONFIG_PREEMPT_RT"),
          Site("kernel/bpf/hashtab.c", "alloc_htab_elem", r"bpf_map_kmalloc_node|bpf_mem_alloc"),
          Site("kernel/bpf/verifier.c", "check_map_prealloc",
               "BPF_MAP_TYPE_PERCPU_HASH|BPF_F_NO_PREALLOC"),
          Site("kernel/bpf/verifier.c", "is_preallocated_map",
               "inner_map_meta"),
          Site("kernel/bpf/verifier.c", "check_map_prog_compatibility",
               "backwards compatibility|PREEMPT_RT|BPF_PROG_TYPE_PERF_EVENT|Sleepable programs"),
          Site("kernel/bpf/hashtab.c", "alloc_htab_elem",
               r"if \(percpu\)|bpf_map_alloc_percpu"),
          Site("kernel/bpf/hashtab.c", "free_htab_elem",
               r"call_rcu\("),
          Site("kernel/bpf/syscall.c", "bpf_map_kmalloc_node",
               "ptr = kmalloc_node"),
          Site("kernel/bpf/syscall.c", "bpf_map_alloc_percpu",
               "__alloc_percpu_gfp")),
         "Separate three decisions for each affected hash family and its inner maps. Trace ordinary "
         "element allocation, extra per-CPU value allocation and deferred freeing. Keep mandatory "
         "performance-event and sleepable preallocation. For other tracing programs distinguish "
         "real-time allocation safety from non-RT compatibility. Scope the per-CPU diagnostic to "
         "the actual per-CPU allocation and handle ordinary hashes according to the allocator "
         "present in this revision.",
         "Do not turn a warning into a blanket rejection on non-RT. Preserve the ordinary program's "
         "diagnostic through the verifier where appropriate, without warning on all hash types in "
         "the kernel. Preserve RT restrictions where direct allocations remain. Do not assume a "
         "later allocator exists.", changed=r"trace type BPF"),
    Rule("mapping_range", r"vhost_process_iotlb_msg",
         (Site("drivers/vhost/iotlb.c", "vhost_iotlb_add_range_ctx", r"last < start|last - start", r"ULONG_MAX|U64_MAX|check_add_overflow"),
          Site("drivers/vhost/vhost.c", "vhost_chr_write_iter", r"msg\.size|msg->size|IOTLB", r"!\w+(?:->|\.)size|size\s*==\s*0"),
          Site("drivers/vhost/iotlb.c", "vhost_iotlb_add_range_ctx",
               r"nmaps ==|list_first_entry|kmalloc\(|map->opaque|list_add_tail"),
          Site("drivers/vhost/vhost.c", "iotlb_access_ok",
               r"while \(len > s\)|size = map->size|s \+= size"),
          Site("drivers/vhost/vhost.c", "vhost_chr_write_iter",
               "dev->msg_handler|ret = -EFAULT"),
          Site("drivers/vhost/vhost.c", "vhost_process_iotlb_msg",
               r"case VHOST_IOTLB_|msg->iova \+ msg->size"),
          Site("include/uapi/linux/vhost_types.h", "",
               "VHOST_IOTLB_BATCH_BEGIN|fields in the message are ignored")),
         "Separate a size-bearing write request from a valid full-width inclusive interval passed "
         "to the map constructor. Validate range requests at the common entry before handler "
         "dispatch and error translation. Demonstrate progress in the lookup loop for each "
         "resulting range. Handle an unrepresentable length by preserving the full interval with "
         "positive-sized parts, contiguous addresses and matching permission and owner metadata. "
         "Trace allocation failure and the original retirement rule across both insertions.",
         "Keep batch hints independent of unused fields. Check deletion semantics separately from "
         "insertion. Avoid duplicating validation across handlers or changing unrelated memory "
         "registration. Check the smallest capacity explicitly. Avoid new rejection policies for "
         "supported requests or reporting success for a partially installed range."),
    Rule("diagnostic", r"bpf_verifier_vlog",
         (Site("kernel/bpf/verifier.c", "bpf_verifier_vlog", r"WARN_ONCE|vscnprintf|truncated", r"\A(?![\s\S]*WARN_ONCE)"),),
         "Check how the shared formatting routine bounds its output. Treat expected user-influenced log truncation as a normal result while retaining careful length handling and termination.",
         "Avoid imposing a new restriction on unrelated name consumers.", requires=r"btf_"),
    Rule("id_domain", r"qrtr_port_assign",
         (Site("net/qrtr/qrtr.c", "", r"DEFINE_IDR\(qrtr_ports|idr_\w+\(&qrtr_ports", r"DEFINE_XARRAY|struct xarray"),
          Site("net/qrtr/qrtr.c", "qrtr_port_lookup",
               "rcu_read_lock|sock_hold"),
          Site("net/qrtr/qrtr.c", "qrtr_port_remove",
               "__sock_put|synchronize_rcu"),
          Site("net/qrtr/qrtr.c", "qrtr_reset_ports",
               "id == 0|sock_hold|sock_put"),
          Site("lib/idr.c", "idr_alloc_u32",
               r"idr_get_free\("),
          Site("lib/radix-tree.c", "idr_get_free",
               r"radix_tree_node_alloc\("),
          Site("lib/radix-tree.c", "",
               r"caller has pinned this thread|!gfpflags_allow_blocking\(gfp_mask\).*in_interrupt|this_cpu_ptr\(&radix_tree_preloads\)")),
         "Trace allocation context independently of the protocol key width. Follow all port "
         "registrations into the radix tree's nonblocking allocation fallback. Its per-CPU pool "
         "assumes preloading and CPU pinning. The port mutex does not establish either. Use a "
         "sleepable indexed container throughout the port registry and reconcile its internal "
         "locking with RCU lookup, iteration, socket references and removal.",
         "An unsigned iterator alone leaves allocation unchanged. Preserve the lookup-to-reference "
         "interval, removal grace period and control-port exclusion. Keep the unrelated node "
         "registry independent.", changed=r"idr_for_each"),
    Rule("id_protocol", r"qrtr_port_assign",
         (Site("net/qrtr/qrtr.c", "qrtr_port_assign", r"QRTR_(?:MIN|MAX)_EPH_SOCKET|idr_alloc",
               r"xa_alloc|xa_insert|xa_store"),
          Site("net/qrtr/qrtr.c", "__qrtr_bind",
               "qrtr_port_assign|qrtr_port_remove|qrtr_reset_ports"),
          Site("include/linux/xarray.h", "",
               r"^#define DEFINE_XARRAY_ALLOC\(|^static inline (?:int __must_check xa_insert|__must_check int xa_alloc)\(")),
         "Use the XArray allocation and conditional insertion contracts to separate bounded "
         "automatic assignment from exact explicit registration. Use sleepable allocation in all "
         "three paths, including the privileged control slot. Check the actual collision and "
         "exhaustion results against the protocol error contract. Keep the public port separate "
         "from its internal index.",
         "Never overwrite an occupied slot. Keep privilege checks, full-width explicit IDs, and the "
         "prior binding on failure. Acquire the registration reference only on success.", changed=r"idr_for_each"),
    Rule("op_policy", r"do_ipv6_setsockopt",
         (Site("net/ipv6/seg6.c", "seg6_validate_srh", r"segments_left|first_segment|hdrlen", r"reduced|allow_"),
          Site("net/ipv6/ipv6_sockglue.c", "do_ipv6_setsockopt", r"seg6_validate_srh", r"seg6_validate_srh\([^;]*false\)")),
         "Compare all callers of segment routing header validation. The permitted index at initial destination selection differs from a reduced on-wire representation. Make that mode explicit at validation and check declaration and callers.",
         "Keep reduced wire headers legal only where the caller supports them.", changed=r"segments_left"),
    Rule("device_type", r"hci_disconn_loglink_complete_evt",
         (Site(HCI, "hci_disconn_loglink_complete_evt", r"hci_chan|amp_destroy", r"hchan->|chan->amp"),
          Site(HCI, "hci_loglink_complete_evt", r"hci_chan|amp_", r"->amp\s*=")),
         "Track logical-channel provenance when constructing it and check that same property before AMP teardown. Distinguish channel type from the enclosing controller's capabilities.",
         "An unrelated channel on a capable controller is not evidence of AMP ownership.", changed=r"HCI_AMP"),
    Rule("allocation_size", r"snd_pcm_plugin_alloc",
         (Site("sound/core/oss/pcm_oss.c", "snd_pcm_oss_period_size", r"oss_period_size|oss_frag", r"1024|SZ_1M|MAX_PERIOD"),
          Site("sound/core/oss/pcm_oss.c", "snd_pcm_oss_change_params_locked", r"buffer_size|period_size",
               r"oss_period_size\s*=\s*array_size[\s\S]*oss_buffer_size\s*=\s*array_size"),
          Site("sound/core/oss/pcm_plugin.c", "snd_pcm_plugin_alloc", r"channels|frames|width",
               r"(?:array3_size|overflow)[\s\S]*(?:1024|SZ_1M|MAX_PERIOD)"),
          Site("sound/core/oss/pcm_oss.c", "snd_pcm_oss_period_size",
               "oss_period_size < 16|period_bytes =|runtime->oss.fragshift"),
          Site("sound/core/oss/pcm_oss.c", "snd_pcm_oss_change_params_locked",
               r"snd_pcm_plug_alloc\(|oss_buffer_size = oss_period_size"),
          Site("sound/core/oss/pcm_plugin.c", "snd_pcm_plugin_alloc",
               r"size % 8|size /= 8|kvzalloc\("),
          Site("include/linux/overflow.h", "",
               r"^static inline __must_check size_t array3?_size\("),
          Site("sound/drivers/aloop.c", "",
               r"^\s*\.period_bytes_max\s*=")),
         "Separate arithmetic overflow from excessive temporary memory use. Even an exactly "
         "representable request may be too large. Compare the target's loopback PCM period ceiling "
         "as a conservative budget for temporary periods. Check the negotiated period before "
         "publication and independently bound the plugin conversion product before alignment and "
         "division. Check both multiplications used for the final byte budget, including the "
         "aggregate period count.",
         "The generic allocator maximum is not a per-period budget. Track bits and bytes explicitly "
         "and distinguish the period ceiling from the total buffer size. Preserve normal fragment "
         "negotiation, format validation and error cleanup."),
    Rule("output_pair", r"cttimeout_default_get",
         (Site(TIMEOUT, "cttimeout_default_get", r"IPPROTO_UDP|IPPROTO_SCTP|WARN_ON", r"IPPROTO_GRE[\s\S]*|gre_"),),
         "Compare all supported transport timeout providers against the default-query switch. Supply the correct per-network data for UDP variants and GRE, including the matching exported provider interface.",
         "Keep configuration-dependent protocols guarded and report unsupported cases accurately.", changed=r"case IPPROTO_UDPLITE:"),
    Rule("range", r"ieee80211_del_key",
         (Site("net/wireless/nl80211.c", "nl80211_del_key", r"key.idx|del_key", r"valid_key_idx|key_idx_valid"),
          Site("net/wireless/util.c", "", r"cfg80211_validate_key_settings|key_idx",
               r"(?:valid_key_idx|key_idx_valid)\s*\([^;{}]*\)\s*\{[^}]*"
               r"(?:igtk_\w+\(|cipher_suites\[)[\s\S]*?cfg80211_validate_key_settings"
               r"[\s\S]*?(?:valid_key_idx|key_idx_valid)\("),
          Site("net/wireless/nl80211.c", "nl80211_del_key",
               "key.type == -1|key.type = NL80211_KEYTYPE_|!rdev->ops->del_key"),
          Site("net/wireless/util.c", "cfg80211_supported_cipher_suite",
               "wiphy->n_cipher_suites|wiphy->cipher_suites"),
          Site("net/wireless/util.c", "cfg80211_validate_key_settings",
               "BEACON_PROTECTION|WLAN_CIPHER_SUITE_(?:AES_CMAC|BIP_)|key_idx < 4|key_idx > 3")),
         "Share the device-specific index range across installation and deletion. On delete, "
         "resolve the key type first and validate arguments before testing the driver callback. "
         "Start from ordinary slots for both classes. For group keys derive the upper bound from "
         "beacon protection or, without that extension, from support for any of the management "
         "ciphers in the local group-only branch. Check these against the advertised suite list, "
         "since deletion lacks a cipher.",
         "A device with neither extension must reject management indexes. Keep both beacon roles, "
         "all ordinary WEP slots, the stricter cipher checks on install and success-only state "
         "changes on delete."),
    Rule("state_rollback", r"fbcon_do_set_font",
         (Site("drivers/video/fbdev/core/fbcon.c", "fbcon_do_set_font", r"vc_resize|userfont|font.data|vc_hi_font_mask",
               r"set_vc_hi_font[\s\S]*vc_resize[\s\S]*vc_font(?:\.width)?\s*=\s*old_"),
          Site("drivers/video/fbdev/core/fbcon.c", "set_vc_hi_font",
               r"vc->vc_hi_font_mask\s*=|scr_writew\(|vc->vc_attr [<>]"),
          Site("drivers/video/fbdev/core/fbcon.c", "fbcon_set_font",
               r"REFCOUNT\(new_data\)|new_data = \(u8 \*\)|fbcon_do_set_font\("),
          Site("drivers/video/fbdev/core/fbcon.c", "fbcon_set_def_font",
               r"fbcon_do_set_font\("),
          Site("drivers/tty/vt/vt.c", "vc_do_resize",
               r"return -ENOMEM|err = resize_screen\(|update_screen\(vc\)")),
         "Follow user, shared and default font sources into resize. Record the old backing pointers "
         "and ownership even for a built-in font. Ensure nested redraws see a coherent font and "
         "glyph mask. On failure restore both font views, dimensions, count and mode before "
         "returning the resize error. Drop only the new user reference, freeing unshared storage at "
         "zero.",
         "Changing the high-font mode rewrites screen words. Only compensate for a real mode "
         "transition. Inspect the attribute masks for lost bits and avoid extra redraws or "
         "unconditional conversions. Preserve the successful path.", changed=r"vc_resize"),
    Rule("options", r"vt_resizex",
         (Site("drivers/tty/vt/vt_ioctl.c", "vt_resizex", r"v_clin|vc_font.height|vc_scan_lines|vc_resize",
               r"\A(?![\s\S]*(?:vc_font\.height\s*=|vc_scan_lines\s*=|v_vlin\s*/|v_clin\s*>))"
               r"[\s\S]*?vc_resize\([^,]+,\s*v\.v_cols,\s*v\.v_rows\)"),
          Site("drivers/tty/vt/vt_ioctl.c", "", r"case VT_RESIZE:|case VT_RESIZEX:"),
          Site("drivers/tty/vt/vt_ioctl.c", "vt_ioctl",
               r"get_user\(ll, &vtsizes->v_rows\)|vc_resize\(vc_cons\[i\].d, cc, ll\)|case VT_RESIZEX:|vc->vc_resize_user = 1"),
          Site("drivers/tty/vt/vt_ioctl.c", "vt_resizex",
               r"v\.v_vcol|return -EINVAL|vc_cons\[i\]\.d|return ret;"),
          Site("include/uapi/linux/vt.h", "",
               "v_vlin;|v_ccol;"),
          Site("include/linux/printk.h", "",
               r"^#define pr_info_once\(")),
         "Mirror the ordinary VT resize contract after copying the existing extended structure. Use "
         "only the supplied logical row and column counts. Pixel and glyph dimensions should "
         "neither derive new counts nor reject otherwise valid requests. Give a one-time notice for "
         "ignored scan-line and glyph-height requests. Hold the console lock throughout iteration, "
         "including the first lookup, mark each present console for a user resize and follow the "
         "ordinary command's handling of per-console errors.",
         "Keep permission and user-copy failure semantics. Leave font and physical scan-line state "
         "alone. Avoid partial-loop exits or unlocked probes."),
    Rule("net_exit", r"nf_tables_exit_net",
         (Site(NFT, "nf_tables_exit_net", r"commit_list|abort|release", r"module_list[\s\S]*__nf_tables_abort"),),
         "Trace deferred module requests and transaction state through namespace destruction. Check every outstanding list that can require transaction abort when the commit list is empty.",
         "Keep normal batch replay and allocation behavior separate from namespace teardown.", requires=r"nfnetlink_rcv_batch"),
    Rule("range", r"drivers/net/wireguard/send\.c",
         (Site("drivers/net/wireguard/device.c", "wg_setup", r"dev->mtu|dev->max_mtu", r"max_mtu"),
          Site("drivers/net/wireguard/send.c", "calculate_skb_padding", r"mtu|ALIGN",
               r"(?:!.*mtu|mtu\s*==\s*0)[^;]*return\s+ALIGN"
               r"|\b(\w+)\s*=\s*skb->len;[^%]*if\s*\((?:likely\()?PACKET_CB\(skb\)->mtu\)\)?"
               r"\s*\1\s*%=\s*PACKET_CB\(skb\)->mtu;\s*\w+\s*=\s*ALIGN\(\1,"
               r"[\s\S]*?if\s*\(PACKET_CB\(skb\)->mtu\s*&&")),
         "Check padding and maximum advertised MTU together. Account for outer headers and rounding before arithmetic can wrap. Check the no-limit MTU convention at the padding calculation.",
         "Maintain alignment for zero MTU and valid packet lengths.", changed=r"mtu"),
    Rule("output_pair", r"cttimeout_default_get",
         (Site(TIMEOUT, "cttimeout_default_fill_info", r"obj_to_nlattr|nla_nest", r"obj_to_nlattr\(skb,\s*(?!NULL)\w+\)"),
          Site(TIMEOUT, "cttimeout_default_get", r"default_fill_info|l4proto", r"switch|timeouts\b")),
         "Inspect the caller of the timeout serializer. Resolve the actual namespace default policy for the requested protocol and pass the corresponding object through the existing serialization interface.",
         "Preserve the common callback ABI where callers can already provide protocol-specific data.", changed=r"\(\*obj_to_nlattr\)"),
    Rule("headroom", r"sit_tunnel_xmit|ipip6_tunnel_bind_dev",
         (Site("net/ipv6/sit.c", "ipip6_tunnel_bind_dev", r"hard_header_len|needed_headroom|tunnel->hlen|tdev->mtu",
               r"(?:\bdev->needed_headroom\s*=|WRITE_ONCE\(\s*dev->needed_headroom\s*,)\s*\w+\s*\+\s*\w+"),
          Site("net/ipv6/sit.c", "sit_tunnel_xmit", r"ipip6_tunnel_xmit|sit_tunnel_xmit|ip_tunnel"),
          Site("net/ipv6/sit.c", "ipip6_tunnel_init",
               r"ipip6_tunnel_bind_dev\("),
          Site("net/ipv6/sit.c", "ipip6_tunnel_update",
               r"ipip6_tunnel_bind_dev\("),
          Site("net/ipv4/ip_tunnel.c", "ip_tunnel_bind_dev",
               "LL_MAX_HEADER|tunnel->hlen|tdev->hard_header_len|dev->needed_headroom ="),
          Site("net/ipv4/ip_tunnel.c", "ip_tunnel_xmit",
               r"WRITE_ONCE\(dev->needed_headroom")),
         "Compare SIT initialization and rebinding with the neighboring IPv4 tunnel binder. Compute "
         "an absolute device headroom requirement at the common binding point. Include "
         "encapsulation and the outer IP header, plus the usable lower device's own link header and "
         "reserve, with a conservative fallback when no such device exists. Preserve current MTU "
         "handling.",
         "Transmit can raise the reserve for an individual route. Avoid incremental adjustments to "
         "that learned value, changes to failed link updates and per-packet workarounds. Leave "
         "other tunnel drivers unchanged.", changed=r"skb_cow_head"),
    Rule("pull_order", r"skb_mac_gso_segment",
         (Site("net/packet/af_packet.c", "packet_parse_headers", r"__vlan_get_protocol|set_network_header",
               r"if\s*\(pskb_may_pull\(skb,\s*(\w+)\)\)\s*\{?\s*skb_set_network_header\(skb,\s*\1\)"),
          Site("net/core/skbuff.c", "__pskb_pull_tail",
               r"if \(pskb_expand_head\("),
          Site("include/linux/skbuff.h", "pskb_may_pull",
               r"__pskb_pull_tail\("),
          Site("net/packet/af_packet.c", "tpacket_fill_skb",
               r"skb_reset_network_header\(|packet_parse_headers\("),
          Site("net/packet/af_packet.c", "tpacket_snd",
               r"tpacket_fill_skb\(|if \(po->tp_loss\)|TP_STATUS_WRONG_FORMAT")),
         "Keep the shared packet parser's existing void contract. VLAN inspection can read "
         "fragmented headers without making the full depth linear. Publish the adjusted network "
         "offset only after a successful pull through that depth. If parsing or pulling fails, "
         "leave the original offset in place and preserve the usual transport probe and send path.",
         "A pull can fail on allocation for a well-formed packet. Trace the ring's handling of a "
         "negative fill result before introducing any new send error, invalid-format status or "
         "frame drop.", changed=r"vlan_depth"),
    *HUB,
    *TABLE,
    Rule("double_release", r"scsi_host_dev_release",
         (Site(SCSI_HOSTS, "scsi_host_dev_release", r"proc_hostdir_rm", r"\A(?![\s\S]*scsi_proc_hostdir_rm)"),
          Site(SCSI_HOSTS, "", r"scsi_proc_hostdir_(?:add|rm)|scsi_proc_host_(?:add|rm)"),
          Site(SCSI_PROC, "scsi_proc_hostdir_add", r"e->present\+\+"),
          Site(SCSI_PROC, "scsi_proc_hostdir_rm", r"--e->present"),
          Site(SCSI_PROC, "scsi_proc_host_rm", r"remove_proc_entry\("),
          Site("fs/proc/generic.c", "remove_proc_entry", r"if \(!de\)"),
          Site(SCSI_HOSTS, "scsi_host_alloc", r"SHOST_CREATED|scsi_proc_hostdir_add|return shost;|put_device"),
          Site(SCSI_HOSTS, "scsi_add_host_with_dma",
               r"SHOST_RUNNING|scsi_sysfs_add_host|scsi_proc_host_add|return error;"),
          Site(SCSI_HOSTS, "scsi_remove_host", r"scsi_proc_host|SHOST_DEL"),
          Site(SCSI_HOSTS, "scsi_host_dev_release", r"SHOST_CREATED|dev_name\("),
          Site(SCSI_PROC, "scsi_proc_host_add", r"show_info|proc_create_data|goto err;")),
         "Use one ownership trace for the shared template count. Compare allocation "
         "failure before acquisition, successful allocation without publication, failure during "
         "publication and normal removal followed by final release. Identify the narrowest "
         "existing lifecycle boundary that can prove exactly one decrement. Verify the last "
         "fallible step before treating a per-host node as a new cleanup obligation.",
         "A creation state alone can occur before and after acquisition. Preserve any "
         "necessary release-only path without consuming another host's reference. A shared "
         "directory count is distinct from private registration. Avoid new cross-callback state "
         "unless existing ordering is insufficient and its synchronization is established."),
    Rule("cancel_sync", r"vim2m_stop_streaming",
         (Site("drivers/media/platform/vim2m.c", "vim2m_stop_streaming", r"flush_scheduled_work|work_run",
               r"cancel_delayed_work_sync"),),
         "Distinguish flushing a pending item, which can run it, from synchronously stopping the device's delayed work before stream resources are released. Verify the current job and its ownership.",
         "Avoid waiting for unrelated global work or holding a lock required for completion."),
    *SPLICE,
    Rule("invalid_state", r"nh_check_attr_group",
         (Site("net/ipv4/nexthop.c", "nexthop_create_group", r"num_nh|num_grp|num_entries|nh_grp|num\b",
               r"if \(.*(?:!num|num.*== 0|!.*num_nh|num_nh.*== 0)"),),
         "Verify the nonempty group invariant at construction as well as at attribute parsing. Reject an empty derived count before any allocation or first-member access and propagate the expected error.",
         "Keep the normal alignment check for nonempty groups.",changed=r"!len"),
)
