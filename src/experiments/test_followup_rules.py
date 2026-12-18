"""Offline source contract and preservation tests using synthetic kernel excerpts."""
import unittest
from unittest.mock import Mock, patch

import agent
from agent import network_checks as net, storage_checks as storage
from agent.anchored_history import line_ids
from agent.contract_checks import inspect_sites, site_status
from agent.experience_schema import SourceFact
from agent.guard_evidence import Source
from agent.scope_checks import consolidate, preserved, refine_facts
from experiments.test_storage_checks import Blobs


def function(name, code):
    return f"int {name}(void)\n{{\n{code}\n}}\n"


def rule_for(role, symbol):
    rule, = (r for r in (*net.RULES, *storage.RULES) if r.role == role
             and any(s.function == symbol for s in r.sites))
    return rule


def matches(role, symbol, code, *, anchor=None):
    rule = rule_for(role, anchor or symbol)
    site, = (s for s in rule.sites if s.function == symbol and s.post_pattern)
    text = function(symbol, code) if symbol else code
    return site_status(text, dict(function=symbol, pattern=site.post_pattern))


def evidence(role, *lines):
    return SourceFact(role, (role,), (role,), evidence_lines=lines)


def statuses(sites, files):
    return {r["function"]: r["present"] for r in preserved(sites, files)}


class EndpointTests(unittest.TestCase):
    def test_single_copy_store_is_also_a_headroom_update(self):
        def check(s):
            return matches("headroom", "ipip6_tunnel_bind_dev", s)
        self.assertTrue(check("dev->needed_headroom = t_hlen + hlen;"))
        self.assertTrue(check("WRITE_ONCE(dev->needed_headroom, t_hlen + hlen);"))
        self.assertFalse(check("hlen = tdev->needed_headroom + tdev->hard_header_len;"))

    def test_pull_failure_must_not_report_a_bad_packet(self):
        def check(s):
            return matches("pull_order", "packet_parse_headers", s)
        action = "skb_set_network_header(skb, depth);"
        self.assertTrue(check("if (pskb_may_pull(skb, depth)) " + action))
        self.assertFalse(check("if (!pskb_may_pull(skb, depth)) return -EINVAL; " + action))
        self.assertFalse(check("if (pskb_may_pull(skb, short_len)) " + action))

    def test_logical_resize_must_not_derive_rows_from_scan_lines(self):
        resize = "vc_resize(vc, v.v_cols, v.v_rows);"
        self.assertTrue(matches("options", "vt_resizex", resize))
        self.assertFalse(matches("options", "vt_resizex", "v.v_rows = v.v_vlin / v.v_clin;" + resize))

    def test_padding_can_guard_modulo_and_clamp_separately(self):
        def check(text):
            return matches("range", "calculate_skb_padding", text)
        code = ("unit = skb->len;\nif (likely(PACKET_CB(skb)->mtu))\nunit %= PACKET_CB(skb)->mtu;\n"
                "size = ALIGN(unit, MULTIPLE);\nif (PACKET_CB(skb)->mtu && size > PACKET_CB(skb)->mtu){}")
        self.assertTrue(check(code))
        self.assertFalse(check(code.replace("PACKET_CB(skb)->mtu && ", "")))

    def test_key_index_helper_requires_a_capability_check(self):
        def check(text):
            return matches("range", "", text, anchor="nl80211_del_key")
        signature = "bool valid_key_idx(void) { "
        consumer = " }\nint cfg80211_validate_key_settings(void) { return valid_key_idx(); }"
        self.assertFalse(check(signature + "return idx <= 5;" + consumer))
        self.assertTrue(check(signature + "return idx <= 3 || igtk_supported(dev);" + consumer))

    def test_exec_intent_must_survive_open_mode_conversion(self):
        code = "if ((f->{} & FMODE_EXEC) && !S_ISREG(mode)) return -EACCES;\nf->f_op->open(inode, f);"
        self.assertFalse(matches("device_type", "do_dentry_open", code.format("f_mode")))
        self.assertTrue(matches("device_type", "do_dentry_open", code.format("f_flags")))

    def test_nonresident_extent_bounds_support_transitive_ordering(self):
        def check(text):
            return matches("extent_domain", "ntfs_read_mft", text + " goto out;\nswitch (attr->type)")
        data, alloc, valid = [f"le64_to_cpu(attr->nres.{k}_size)" for k in ("data", "alloc", "valid")]
        self.assertTrue(check(f"size = {alloc}; if ({data} > size || {valid} > size)"))
        self.assertTrue(check(f"if ({data} > {alloc} || {valid} > {data})"))
        self.assertFalse(check(f"size = {alloc}; if ({data} > size || {valid} > other)"))

    def test_readable_fragments_do_not_establish_a_linear_header(self):
        def check(text):
            return matches("frame_length", "virtio_net_hdr_to_skb", text)
        self.assertFalse(check("thlen = tcp_hdrlen(skb); skb_header_pointer(skb, off, thlen, buf);"))
        partial = "if (skb_transport_offset(skb) + len > skb_headlen(skb)) return -EINVAL;\n"
        self.assertFalse(check(partial))
        both = partial + ("if (!skb_flow_dissect_flow_keys_basic(NULL, skb, &keys, 0)) return -EINVAL;\n"
                          "if (keys.control.thoff + len > skb_headlen(skb) || keys.basic.ip_proto != proto)"
                          " return -EINVAL;")
        self.assertTrue(check(both))
        self.assertFalse(check(both.replace("thoff + len", "thoff + other")))

    def test_control_and_final_release_can_use_distinct_stop_helpers(self):
        def check(symbol, text):
            return matches("release_owner", symbol, text, anchor="vhost_vsock_stop")
        self.assertTrue(check("vhost_vsock_stop", "__vhost_vsock_stop(vsock);"))
        self.assertFalse(check("vhost_vsock_stop", "vhost_dev_check_owner(dev); __vhost_vsock_stop(vsock);"))
        self.assertTrue(check("vhost_vsock_dev_ioctl", "return vhost_vsock_stop_owner(vsock);"))
        self.assertFalse(check("vhost_vsock_dev_ioctl", "return vhost_vsock_stop(vsock);"))
        release = function("vhost_vsock_dev_release", "vhost_vsock_stop(vsock);\n"
                           "vhost_vsock_flush(vsock);\nvhost_dev_stop(&vsock->dev);")
        self.assertFalse(check("", release))
        self.assertTrue(check("", function("vhost_vsock_stop_owner", "vhost_dev_check_owner(dev);") + release))
        self.assertTrue(check("", release.replace("stop(vsock)", "stop(vsock, false)")))

    def test_reset_must_precede_the_first_saved_header_access(self):
        check = lambda s: matches("skb_header", "ipvlan_xmit_mode_l2", s)
        self.assertTrue(check("eth = skb_eth_hdr(skb);\nskb_reset_mac_header(skb);"))
        self.assertTrue(check("skb_reset_mac_header(skb);\neth = eth_hdr(skb);"))
        self.assertFalse(check("eth = eth_hdr(skb);\nskb_reset_mac_header(skb);"))

    def test_oversize_extent_can_also_skip_the_merge(self):
        check = lambda s: matches("extent_domain", "udf_merge_extents", s)
        action = "li->extLength = lip1->extLength + aligned;"
        self.assertTrue(check("if (sum <= UDF_EXTENT_LENGTH_MASK) {" + action + "}"))
        self.assertTrue(check("if (sum & ~UDF_EXTENT_LENGTH_MASK) continue;\n" + action))
        self.assertFalse(check("if (sum & ~UDF_EXTENT_LENGTH_MASK)\n" + action))

    def test_adapter_only_guard_is_incomplete(self):
        sites = rule_for("device_type", "vga16fb_init").sites
        check = next(s.post_pattern for s in sites if not s.function and s.post_pattern)
        adapter = "#ifdef CONFIG_X86\nif (screen_info.orig_video_isVGA != VIDEO_TYPE_VGAC) return -ENODEV;"
        mode = "\nif (screen_info.orig_video_mode != 0x12) return -ENODEV;"
        self.assertFalse(site_status(adapter, dict(pattern=check)))
        self.assertTrue(site_status(adapter + mode, dict(pattern=check)))

    def test_quota_progress_is_bound_to_the_same_scan_and_flag(self):
        def check(action, guard="started"):
            return matches("quota_state", "btrfs_qgroup_rescan_worker",
                           "bool started = false;\n" + action +
                           f"\nif ({guard}) trans = btrfs_start_transaction(fs_info->quota_root, 1);")

        call = "err = qgroup_rescan_leaf(trans, path);"
        self.assertTrue(check("started = true;\n" + call))
        self.assertTrue(check(call + "\nstarted = true;"))
        self.assertFalse(check("started = true;\n" + call, "progress"))
        self.assertFalse(check("started = true;"))

    def test_disposal_flag_accepts_the_same_filesystem_through_the_inode(self):
        def check(condition):
            return matches("invalid_state", "__nilfs_mark_inode_dirty",
                           f"if ({condition}) return 0;\nerr = nilfs_load_inode_block(inode, &ibh);")

        self.assertTrue(check("unlikely(nilfs_purging(nilfs))"))
        self.assertTrue(check("nilfs_inode_disposing(inode->i_sb->s_fs_info)"))
        self.assertFalse(check("!nilfs_disposing(nilfs)"))
        self.assertFalse(check("nilfs_disposing(other)"))

    def test_block_mapping_requires_room_for_the_second_lookup(self):
        def check(source):
            return matches("mapping_range", "ext4_punch_hole",
                           source + "\nstop_block = end >> bits;\next4_ind_remove_space(inode, start, stop_block);")

        self.assertFalse(check("if (offset >= sbi->s_bitmap_maxbytes) return 0;"))
        self.assertFalse(check("length = sbi->s_bitmap_maxbytes - offset;"))
        self.assertFalse(check("max = sbi->s_bitmap_maxbytes - blocksize;"))
        self.assertTrue(check("max = sbi->s_bitmap_maxbytes - inode->i_sb->s_blocksize;\n"
                              "if (length > max - offset) length = max - offset;"))


class VideoTests(unittest.TestCase):
    def test_flag_must_be_checked_and_balanced_around_the_same_wait(self):
        before = "if (q->waiting_in_dqbuf) return -EBUSY;\n"
        wait = ("if (!q->streaming) return -EINVAL;\nq->waiting_in_dqbuf = true;\n"
                "call_void_qop(q, wait_prepare, q);\nwait_event_interruptible(q->done_wq, ready);\n"
                "call_void_qop(q, wait_finish, q);\nq->waiting_in_dqbuf = false;\nif (ret) return ret;")
        check = lambda code: matches("waiter_state", "__vb2_wait_for_done_vb", code)
        self.assertTrue(check(before + wait))
        for bad in (wait, "if (!list_empty(&q->done_list)) break;\n" + before + wait,
                    before + wait.replace("waiting_in_dqbuf = false", "other = false"),
                    before + wait.replace("wait_finish", "wait_prepare"),
                    (before + wait).replace("waiting_in_dqbuf", "last_buffer_dequeued")):
            with self.subTest(bad=bad):
                self.assertFalse(check(bad))
        for token in ("call_void_qop(q, wait_prepare", "wait_event_interruptible", "call_void_qop(q, wait_finish"):
            with self.subTest(token=token):
                self.assertFalse(check(before + wait.replace(token, "q->waiting_in_dqbuf = false;\n" + token)))

    def test_replacement_first_allocation_and_shared_fileio_are_distinct(self):
        busy = "if (q->waiting_in_dqbuf && *count) return -EBUSY;"
        free = "__vb2_queue_cancel(q);"
        empty = "if (!q->num_buffers) {\n"
        req = lambda code: matches("queue_admission", "vb2_core_reqbufs", code)
        create = lambda code: matches("queue_admission", "vb2_core_create_bufs", code)
        self.assertTrue(req(busy + free))
        self.assertTrue(create(empty + busy + "\n\t}"))
        self.assertFalse(req(free + busy))
        self.assertFalse(create(busy))
        for bad in ("!*count", "*count == 0", "true"):
            self.assertFalse(req(busy.replace("*count", bad)))
        self.assertFalse(req(busy.replace("q->waiting_in_dqbuf", "vb2_fileio_is_active(q)")))
        fileio = lambda code: matches("queue_admission", "__vb2_perform_fileio", code)
        guard = "if (q->waiting_in_dqbuf) return -EBUSY;"
        self.assertTrue(fileio(guard + "__vb2_init_fileio(q);"))
        self.assertFalse(fileio("fileio = q->fileio;" + guard))

    def test_queue_witness_includes_allocation_and_preserves_publication(self):
        setup = "q->fileio = fileio;\nret = vb2_core_reqbufs(q, memory, count);"
        code = "".join(function(fn, body) for fn, body in (
            ("vb2_core_reqbufs", "__vb2_queue_free(q, q->num_buffers);"),
            ("vb2_core_create_bufs", "if (!q->num_buffers) reset();\n\n\n\n__vb2_queue_alloc(q);"),
            ("vb2_read", "__vb2_perform_fileio(q);"), ("vb2_write", "__vb2_perform_fileio(q);"),
            ("__vb2_init_fileio", setup), ("__vb2_perform_fileio", "fileio->cur_index++;")))
        ws = Blobs({net.VB2: code})
        fact = inspect_sites(rule_for("queue_admission", "vb2_core_reqbufs"), Source(ws), {})
        self.assertIn("__vb2_queue_alloc(q);", "\n".join(fact.evidence_lines))
        _, guards = consolidate(ws, [fact])
        self.assertEqual(statuses(guards, ws.files), {"__vb2_init_fileio": True})
        moved = code.replace(setup, "\n".join(reversed(setup.splitlines())))
        self.assertEqual(statuses(guards, {net.VB2: moved}), {"__vb2_init_fileio": False})

    def test_rotations_match_both_correct_axes_and_keep_bottom_only(self):
        for name in ("bit", "ud", "cw", "ccw"):
            symbol = name + "_clear_margins"
            x, y = ("x", "y") if name in ("bit", "ud") else ("y", "x")
            first = f"if (rw && rw <= info->var.{x}res && !bottom_only) {{ fb_fillrect(); }}"
            second = f"if (bh && bh <= info->var.{y}res) {{ fb_fillrect(); }}"
            self.assertTrue(matches("signed_extent", symbol, first + second))
            cast = "if ((int) rw > 0 && !bottom_only) { fb_fillrect(); }if ((int) bh > 0) { fb_fillrect(); }"
            self.assertTrue(matches("signed_extent", symbol, cast))
            for bad in (first, first.replace("!bottom_only", "bottom_only") + second,
                        first.replace(x + "res", y + "res") + second,
                        first + second.replace(y + "res", x + "res")):
                with self.subTest(name=name, bad=bad):
                    self.assertFalse(matches("signed_extent", symbol, bad))


class StorageTests(unittest.TestCase):
    def test_claim_device_holder_and_interval_are_matched(self):
        helper = """int truncate_range(struct block_device *bdev, fmode_t mode, loff_t start, loff_t end)
{
    struct block_device *whole = NULL;
    if (!(mode & FMODE_EXCL)) {
        whole = bdev->bd_contains;
        err = bd_prepare_to_claim(bdev, whole, truncate_range);
        if (err) return err;
    }
    truncate_inode_pages_range(mapping, start, end);
    if (whole) bd_abort_claiming(bdev, whole, truncate_range);
    return 0;
}"""
        check = lambda code: matches("exclusive_claim", "", code, anchor="blkdev_fallocate")
        self.assertTrue(check(helper))
        for old, new in (("whole, truncate_range);", "other, truncate_range);"),
                         ("whole, truncate_range);", "whole, different_holder);"),
                         ("if (whole)", "if (!whole)"), ("if (err) return err;", ""),
                         ("if (whole)", "blkdev_issue_discard(bdev); if (whole)")):
            with self.subTest(new=new):
                self.assertFalse(check(helper.replace(old, new, 1)))

    def test_fallocate_mode_and_error_order(self):
        call = "ret = truncate_range(bdev, file->f_mode, start, end);"
        failure = "if (ret) return ret;"
        dispatch = "return blkdev_issue_zeroout(bdev);"
        good = call + failure + dispatch
        self.assertTrue(matches("exclusive_claim", "blkdev_fallocate", good))
        self.assertFalse(matches("exclusive_claim", "blkdev_fallocate", good.replace("file->f_mode", "mode")))
        self.assertFalse(matches("exclusive_claim", "blkdev_fallocate", good.replace("truncate_range", "unrelated")))
        self.assertFalse(matches("exclusive_claim", "blkdev_fallocate", "truncate_inode_pages_range (mapping);" + good))
        self.assertTrue(matches("error_exit", "blkdev_fallocate", good))
        for bad in (dispatch + call + failure, call + dispatch, call + "if (ret) return 0;" + dispatch):
            self.assertFalse(matches("error_exit", "blkdev_fallocate", bad))

    def test_claim_and_dispatch_have_independent_numbered_evidence(self):
        dev, ioctl, journal = "fs/block_dev.c", "block/ioctl.c", "fs/ext4/ext4_jbd2.c"
        def caller(name):
            return function(name, "if (invalid) return -EINVAL;\n\n\n\ntruncate_inode_pages_range(mapping);\n"
                            "\n\n\nreturn blkdev_issue_discard(bdev);")
        ws = Blobs({dev: "void invalidate_bdev(struct block_device *bdev);\n"
                    + function("bd_prepare_to_claim", "bd_may_claim(bdev, whole, holder);")
                    + function("bd_abort_claiming", "bd_clear_claiming(whole, holder);")
                    + caller("blkdev_fallocate"),
                    ioctl: caller("blk_ioctl_discard") + caller("blk_ioctl_zeroout"),
                    journal: function("ext4_journal_check_start", "might_sleep();")
                    + function("__ext4_journal_get_write_access", "ext4_check_bdev_write_error(bh->b_bdev->bd_super);"),
                    "include/linux/blkdev.h": "void invalidate_bdev(struct block_device *bdev);"})
        ids = [set(line_ids(inspect_sites(rule_for(role, "blkdev_fallocate"), Source(ws), {})))
               for role in ("exclusive_claim", "error_exit")]
        self.assertTrue(ids[0] - ids[1])
        self.assertTrue(ids[1] - ids[0])

    def test_all_atomic_misses_need_restart_independently_of_refill(self):
        reserve = "again:\nif (!prealloc) prealloc = alloc_extent_state(mask);\nspin_lock(&tree->lock);\n"
        miss = "prealloc = alloc_extent_state_atomic(prealloc);\nif (!prealloc) goto search_again;\n"
        retry = ("search_again:\nspin_unlock(&tree->lock);\n"
                 "if (gfpflags_allow_blocking(mask)) cond_resched();\ngoto again;")
        for symbol, count in (("__clear_extent_bit", 2), ("__set_extent_bit", 4)):
            repair = reserve + miss * count + retry
            for op in ("allocation_policy", "allocation_failure"):
                self.assertTrue(matches(op, symbol, repair))
            for outcome in ("goto out;", "return -ENOMEM;", "goto again;"):
                partial = repair.replace("goto search_again;", outcome, 1)
                self.assertFalse(matches("allocation_failure", symbol, partial))
                self.assertTrue(matches("allocation_policy", symbol, partial))
            spaced = miss.replace("atomic(prealloc)", "atomic ( prealloc )")
            self.assertTrue(matches("allocation_failure", symbol, repair.replace(miss, spaced, 1)))
            for bad in ("if (!prealloc) goto out;", "BUG_ON ( !prealloc );"):
                modified = spaced.replace("if (!prealloc) goto search_again;", bad)
                self.assertFalse(matches("allocation_failure", symbol, repair.replace(miss, modified, 1)))
            for comment in ("/* early refill */", "// early refill\n"):
                refill = "{ " + comment + "\nprealloc = alloc_extent_state(mask); }"
                allowed = repair.replace("prealloc = alloc_extent_state(mask);", refill)
                self.assertTrue(matches("allocation_policy", symbol, allowed))
                nested = allowed.replace("prealloc = alloc_extent_state(mask);",
                                         "if (gfpflags_allow_blocking(mask)) prealloc = alloc_extent_state(mask);")
                self.assertFalse(matches("allocation_policy", symbol, nested))
            for bad in (repair.replace("state(mask)", "state(mask | __GFP_NOFAIL)"),
                        repair.replace("if (gfpflags_allow_blocking(mask)) ", ""),
                        repair.replace("!prealloc)", "!prealloc && gfpflags_allow_blocking(mask))", 1)):
                self.assertFalse(matches("allocation_policy", symbol, bad))


class OwnershipTests(unittest.TestCase):
    def test_nfc_dispatch_must_bypass_rejection_cleanup(self):
        call = "rc = dev->ops->se_io(dev, se_idx, cb, cb_context);"
        out = "device_unlock(&dev->dev); return rc;"
        reject = "error:\nkfree(cb_context);\n"
        for code in (call + out + reject + out, call + "goto unlock;" + reject + "unlock:" + out,
                     call + "goto done;" + reject + "done:" + out):
            self.assertTrue(matches("release_owner", "nfc_se_io", code))
        for code in (call + reject + out, call + "if (rc) goto error;" + out + reject + out,
                     call + out + "error:" + out, call + "goto unlock;" + reject + out,
                     call + "goto unlock;" + reject + "done:" + out):
            self.assertFalse(matches("release_owner", "nfc_se_io", code))

    def test_nfc_driver_must_not_free_after_installing_a_timer(self):
        transfer = ("info->se_info.cb_context = cb_context;\nmod_timer(&info->se_info.bwi_timer, expires);\n"
                    "info->se_info.bwi_active = true;\nreturn nfc_hci_send_event(hdev, event);")
        reject = "default:\nkfree(cb_context);\nreturn -ENODEV;"
        for symbol in ("st_nci_se_io", "st21nfca_hci_se_io"):
            self.assertTrue(matches("release_owner", symbol, transfer + reject))
            for bad in (transfer + "default: return -ENODEV;", "kfree (cb_context);" + transfer + reject,
                        transfer.replace("info->se_info.bwi_active = true;", "kfree(cb_context);") + reject):
                self.assertFalse(matches("release_owner", symbol, bad))

    def test_nfc_completed_callback_and_late_response_are_separate_obligations(self):
        dev, nl = "drivers/nfc/st21nfca/se.c", "net/nfc/netlink.c"
        response = "st21nfca_apdu_reader_event_received"
        cancel = "cancel_work_sync(&info->se_info.timeout_work);"
        callback = "info->se_info.cb(info->se_info.cb_context, NULL, 0, -ETIME);"
        files = {nl: function("nfc_genl_se_io", "return nfc_se_io(dev, ctx);") + function("se_io_cb", "kfree(ctx);"),
                 dev: function("st21nfca_se_wt_work", callback) + function(response, cancel + callback)}
        fact = evidence("release_owner", dev, nl)
        _, guards = consolidate(Blobs(files), [fact, fact])
        self.assertEqual(len(guards), 4)
        self.assertEqual(statuses(guards, files), dict.fromkeys(
            ("nfc_genl_se_io", "se_io_cb", "st21nfca_se_wt_work", response), True))
        for free in ("kfree(info->se_info.cb_context);", "kfree ( info->se_info.cb_context );"):
            late = files[dev].replace(cancel, cancel + "if (error) { " + free + " info->se_info.cb_context = NULL; }")
            results = statuses(guards, {dev: late})
            self.assertFalse(results[response])
            self.assertTrue(results["st21nfca_se_wt_work"])
            self.assertIsNone(results["se_io_cb"])
        self.assertEqual(consolidate(Blobs(files), [evidence("release_owner", "other/file.c")])[1], [])

    def test_smc_worker_keeps_own_put_and_leaves_parent_socket_alive(self):
        valid = "release_sock(lsk);\nsock_put(&lsmc->sk);"
        self.assertTrue(matches("worker_owner", "smc_tcp_listen_work", valid))
        self.assertTrue(matches("worker_owner", "smc_tcp_listen_work", "sock_put(&new_smc->sk);" + valid))
        for bad in ("release_sock(lsk);", "lsmc->clcsock = NULL;" + valid,
                    "sock_release(lsmc->clcsock);" + valid, "sock_release ( lsmc->clcsock );" + valid,
                    valid + "sock_put(&lsmc->sk);", "sock_put(lsk);" + valid):
            self.assertFalse(matches("worker_owner", "smc_tcp_listen_work", bad))

    def test_existing_smc_join_is_evidence_only_before_retrieval(self):
        close = "net/smc/smc_close.c"
        join = "flush_work(&smc->tcp_listen_work);"
        before = function("smc_close_active", "release_sock(sk);\n" + join + "\nlock_sock(sk);")
        ws = Blobs({close: before})
        owner = evidence("worker_owner", close, "3 " + join)
        wait = evidence("worker_wait", close, "3 " + join)
        other = evidence("worker_wait", close, "9 flush_work(&smc->other_work);")
        other_file = evidence("worker_wait", "net/other.c", "3 " + join)
        facts, guards = consolidate(ws, [owner, wait, other, other_file])
        self.assertEqual(facts, [owner, other, other_file])
        self.assertEqual(statuses(guards, ws.files), {"smc_close_active": True})
        broken = {close: before.replace("release_sock(sk);", "")}
        self.assertEqual(statuses(guards, broken), {"smc_close_active": False})
        self.assertEqual(consolidate(Blobs(broken), [owner, wait]), ([owner, wait], []))
        with patch.object(agent.refinement, "_dynamic_source_facts", return_value=[owner, wait]), \
                patch.object(agent.refinement, "select", return_value=([], {"candidates": []})) as select:
            plan, trace = agent.refinement._plan(ws, "combined_revision", "", "draft", "report")
        self.assertEqual(select.call_args.args[1], [owner])
        self.assertEqual(plan.dependency_order, ["worker_owner"])
        self.assertEqual(trace["preserve_sites"], guards)
        self.assertNotIn(guards[0]["pattern"], plan.prompt())

    def test_export_reads_each_path_once_and_records_unknown_guard_separately(self):
        dev, nl = "drivers/nfc/st21nfca/se.c", "net/nfc/netlink.c"
        check = dict(file=dev, function="dispatch", pattern=r"^return ok;")
        guards = [dict(file=path, function="callback", pattern="complete") for path in (dev, nl)]
        plan = dict(operations=[dict(operation_id="release_owner", read_only_postcheck=dict(sites=[check]))])
        record = dict(history=dict(preserve_sites=guards), repair_plan=plan)
        ws = Mock()
        ws.export.return_value = ("candidate", {})
        ws.read_patch_source.side_effect = [function("dispatch", "return ok;") + function("callback", "done();"),
                                            ValueError("unavailable")]
        with patch.object(agent, "Workspace", return_value=ws), \
                patch.object(agent.refinement, "prepare", return_value=record), \
                patch.object(agent, "repair", return_value={"tool_calls": 0, "tool_errors": 0}):
            result, _ = agent.run(Mock(), None, "target", mechanisms=("source_revision",), draft="draft")
        audits = result["refinement"]
        self.assertEqual(audits["operation_audit"]["confirmed"], 1)
        self.assertEqual([r["present"] for r in audits["preservation_audit"]], [False, None])
        self.assertCountEqual([c.args[0] for c in ws.read_patch_source.call_args_list], [dev, nl])


class LegacyScopeTests(unittest.TestCase):
    def test_iterator_checks_rely_on_documented_short_transfer_and_two_peers(self):
        rule = rule_for("iterator_limit", "__ip_append_data")
        helper = "net/core/skbuff.c"
        tcp, kcm = "net/ipv4/tcp.c", "net/kcm/kcmsock.c"
        files = {
            "net/ipv4/ip_output.c": function("__ip_append_data", "copy = datalen;\nskb_splice_from_iter(iter);"),
            helper: "/* Returns the amount of data spliced */\n"
                    + function("skb_splice_from_iter", "return spliced;"),
            "net/ipv6/ip6_output.c": function("__ip6_append_data", "if (copy < 0) return -EINVAL;"),
            tcp: function("tcp_sendmsg_locked", "if (copy > msg_data_left) copy = msg_data_left;"),
            kcm: function("kcm_sendmsg", "copy = msg_data_left;"),
        }
        fact = inspect_sites(rule, Source(Blobs(files)), {})
        self.assertEqual(len(fact.read_only_postcheck["sites"]), 1)
        self.assertIn("Returns the amount of data spliced", "\n".join(fact.evidence_lines))
        for missing in (tcp, kcm, helper):
            partial = files | {missing: files[missing].split("*/")[-1] if missing == helper else ""}
            self.assertIsNone(inspect_sites(rule, Source(Blobs(partial)), {}))

    def test_iterator_rejects_clamping_and_late_error_handling(self):
        first = "struct msghdr *msg = from;\n"
        guard = "if (copy > iov_iter_count(&msg->msg_iter)) goto error;\n"
        consume = "err = skb_splice_from_iter(iter, skb, copy);\n"
        check = lambda body: matches("iterator_limit", "__ip_append_data", first + body)
        self.assertTrue(check(guard + consume))
        self.assertTrue(check("err = -EIO; if (WARN_ON_ONCE(copy > msg->msg_iter.count)) goto error;" + consume))
        self.assertTrue(check("if (msg->msg_iter.count < copy) { err = -EIO; goto error; }" + consume))
        self.assertFalse(check("if (!(copy > msg->msg_iter.count)) goto error;" + consume))
        self.assertFalse(check("if (copy > msg->msg_iter.count) err = 0; if (other) goto error;" + consume))
        self.assertFalse(check(consume + guard))
        self.assertFalse(check("copy = min(copy, msg->msg_iter.count);\n" + guard + consume))
        self.assertFalse(check(guard.replace("goto error;", "return 0;") + consume))

    def test_scsi_consolidation_requires_the_shared_directory_lifecycle(self):
        hosts, proc = "drivers/scsi/hosts.c", "drivers/scsi/scsi_proc.c"
        remove = "scsi_proc_hostdir_rm(shost->hostt);"
        files = {
            hosts: function("scsi_host_dev_release", "if (shost->state == SHOST_CREATED) return;\n" + remove)
            + function("scsi_host_alloc", "shost->state = SHOST_CREATED;\nscsi_proc_hostdir_add(shost);")
            + function("scsi_add_host_with_dma", "scsi_proc_host_add(shost);")
            + function("scsi_remove_host", "scsi_proc_host_rm(shost);\n" + remove),
            proc: function("scsi_proc_hostdir_add", "e->present++;")
            + function("scsi_proc_hostdir_rm", "--e->present;")
            + function("scsi_proc_host_rm", "remove_proc_entry(name, parent);")
            + function("scsi_proc_host_add", "if (!proc_create_data(name)) goto err;"),
            "fs/proc/generic.c": function("remove_proc_entry", "if (!de) return;"),
        }
        rule = rule_for("double_release", "scsi_host_dev_release")
        fact = inspect_sites(rule, Source(Blobs(files)), {})
        stage = evidence("acquired_stage", hosts, "17 " + remove)
        cleanup = evidence("proc_cleanup", hosts, "21 " + remove)
        independent = evidence("proc_cleanup", hosts, "33 scsi_proc_host_rm(shost);")
        different_file = evidence("proc_cleanup", proc, "8 " + remove)
        self.assertEqual(list(refine_facts([fact, stage, independent, cleanup, different_file])),
                         [fact, independent, different_file])
        self.assertEqual(list(refine_facts([stage, cleanup])), [stage, cleanup])
        for symbol, path in (("scsi_add_host_with_dma", hosts), ("scsi_proc_host_add", proc)):
            partial = files | {path: files[path].replace(symbol, "other_function")}
            self.assertIsNone(inspect_sites(rule, Source(Blobs(partial)), {}))

    def usb_facts(self):
        mask = ("#define PORT_C_MASK (USB_PORT_STAT_C_CONNECTION | " + "\\\n"
                "  USB_PORT_STAT_C_OVERCURRENT | USB_PORT_STAT_C_LINK_STATE)\n")
        hub = mask + function("hub_descriptor", "wHubCharacteristics = HUB_CHAR_COMMON_OCPM;")
        hub += function("ss_hub_descriptor", "wHubCharacteristics = HUB_CHAR_COMMON_OCPM;")
        hub += function("set_link_state_by_speed", "port_status |= USB_PORT_STAT_C_LINK_STATE << 16;")
        hub += function(net.PORT, "change = port_status >> 16;\ncase ClearPortFeature:\n"
                        "port_status &= ~(1 << wValue);\ncase SetPortFeature:\nreturn retval;")
        api = """#define HUB_CHAR_COMMON_OCPM 0
#define USB_PORT_STAT_C_CONNECTION 0x0001
#define USB_PORT_FEAT_C_CONNECTION 16
#define USB_PORT_STAT_C_OVERCURRENT 0x0008
#define USB_PORT_FEAT_C_OVER_CURRENT 19
#define USB_PORT_STAT_C_LINK_STATE 0x0040
#define USB_PORT_FEAT_C_PORT_LINK_STATE 25
#define USB_PORT_STAT_C_RESET 0x0010
#define USB_PORT_FEAT_C_RESET 20
"""
        src = Source(Blobs({net.USB: hub, net.HUB_API: api,
                            "drivers/usb/core/hub.c": function("port_event", "portchange & USB_PORT_STAT_C_CONNECTION;")}))
        return [inspect_sites(rule_for(role, net.PORT), src, {}) for role in ("mask_index", "usb_feature_domain")]

    def test_usb_subscriptions_do_not_make_every_event_an_accepted_command(self):
        facts = self.usb_facts()
        clear, set_command = refine_facts(facts)
        self.assertIn("selector 25, packed change bit 22", clear.repair_strategy)
        self.assertNotIn("packed change bit 22", facts[0].repair_strategy)
        for action, fact in (("Clear", clear), ("Set", set_command)):
            op = "\n\t\t\tport_status &= ~ack;" if action == "Clear" else ""
            start = f"\tcase {action}PortFeature:\n\t\tswitch (wValue) {{\n"
            valid = ("\t\tcase USB_PORT_FEAT_C_PORT_LINK_STATE:\n\t\t\tif (speed != HCD_USB3) goto error;"
                     + op + "\n\t\t\tbreak;\n")
            end = "\t\tdefault: goto error;\n\t\t}"
            site, = fact.read_only_postcheck["sites"]
            check = lambda cases: site_status(function(net.PORT, start + cases + end), site)
            self.assertTrue(check(valid))
            for name in ("RESET", "OVER_CURRENT"):
                self.assertFalse(check("\t\tcase USB_PORT_FEAT_C_" + name + ":\n" + valid))
            if action == "Set":
                self.assertFalse(check(valid + "\t\tcase USB_PORT_FEAT_C_CONNECTION:\n\t\t\tbreak;\n"))


if __name__ == "__main__":
    unittest.main()
