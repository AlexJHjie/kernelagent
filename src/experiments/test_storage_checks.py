"""Synthetic storage contracts with no kernel checkout or external services."""
from difflib import unified_diff
import re
import unittest

from agent.contract_checks import checks, site_status
from agent.network_checks import RULES as NETWORK
from agent.operation_audit import audit
from agent.repair_plan import build_plan
from agent.storage_checks import RULES as STORAGE


class Blobs:
    target = "fixture"

    def __init__(self, files):
        self.files = files

    def git(self, command, kind, spec):
        if (command, kind) != ("cat-file", "blob") or not spec.startswith(self.target + ":"):
            raise AssertionError((command, kind, spec))
        return self.files.get(spec.split(":", 1)[1], "")


def inspect(files, edits, report):
    draft = []
    for path, after in edits.items():
        draft.append(f"diff --git a/{path} b/{path}\n")
        draft.extend(unified_diff(files[path].splitlines(True), after.splitlines(True),
                                  "a/" + path, "b/" + path))
    return list(checks(Blobs(files), "".join(draft), report))


class StorageChecks(unittest.TestCase):
    def test_each_contract_can_be_checked_on_the_applied_source(self):
        for rule in (*STORAGE, *NETWORK):
            with self.subTest(role=rule.role, anchor=rule.anchor):
                self.assertTrue(rule.strategy and rule.exception and rule.anchor)
                self.assertTrue(any(site.post_pattern for site in rule.sites))
                for pattern in (rule.anchor, rule.changed, rule.exclude, rule.requires):
                    re.compile(pattern, re.M)
                for site in rule.sites:
                    self.assertTrue(site.path and site.source_pattern)
                    re.compile(site.source_pattern, re.M)
                    re.compile(site.post_pattern, re.M)

    def test_requires_edit_report_and_owning_function(self):
        path = "fs/hfs/trans.c"
        files = {path: "int\nhfs_asc2mac(void)\n{\n\twhile (srclen > 0) dstlen--;\n}\n"}
        edit = {path: files[path].replace("srclen > 0", "srclen < HFS_NAMELEN")}
        fact, = inspect(files, edit, "hfs_strcmp")
        self.assertEqual(fact.applicable_operations, ("iterator_limit",))
        self.assertIn("4 \twhile (srclen > 0) dstlen--;", fact.evidence_lines)
        self.assertFalse(inspect(files, edit, "unrelated\n=== repro.syz ===\nhfs_strcmp"))
        self.assertFalse(inspect(files, {path: files[path].replace("srclen", "len")}, "hfs_strcmp"))
        prototype = "int hfs_asc2mac(void);\n" + files[path].replace("hfs_asc2mac", "other")
        self.assertFalse(inspect({path: prototype}, edit, "hfs_strcmp"))
        corrected = edit[path].replace("while (", "while (dstlen > 0 && ")
        self.assertFalse(inspect(files, {path: corrected}, "hfs_strcmp"))

    def test_partial_repair_still_reports_the_other_import(self):
        path = "fs/ext4/super.c"
        extra = "fs/ext4/extents_status.c"
        before = "s_mount_state = le16_to_cpu(es->s_state);"
        after = before[:-1] + " & ~EXT4_FC_REPLAY;"
        imports = "".join(f"int {fn}(void)\n{{\n\t{before}\n}}\n"
                          for fn in ("__ext4_fill_super", "__ext4_remount"))
        files = {path: imports, extra: "if (s_mount_state & EXT4_FC_REPLAY) return;\n"}
        edit = {path: imports.replace(before, after, 1) + "EXT_FIRST_INDEX(ex);\n"}
        fact, = inspect(files, edit, "ext4_cache_extents")
        self.assertIn("__ext4_remount", fact.source_fact)
        self.assertNotIn("__ext4_fill_super", fact.source_fact)
        sites = fact.read_only_postcheck["sites"]
        self.assertEqual([site_status(edit[path], site) for site in sites], [True, False])
        self.assertFalse(inspect({path: imports}, edit, "ext4_cache_extents"))
        edit[path] = edit[path].replace(before, after)
        self.assertFalse(inspect(files, edit, "ext4_cache_extents"))

    def test_independent_waiters_survive_a_local_polling_repair(self):
        dio, block, swap = "fs/iomap/direct-io.c", "block/fops.c", "mm/page_io.c"
        files = {
            dio: "int iomap_dio_submit_bio(void)\n{\n\tif (IOCB_HIPRI) poll_bio();\n}\n"
                 "int __iomap_dio_rw(void)\n{\n\tdio->wait_for_completion = true;\n\tbio_poll(bio);\n}\n"
                 "int iomap_dio_bio_end_io(void)\n{\n\tatomic_dec_and_test(&refs);\n}\n",
            block: "int __blkdev_direct_IO_simple(void)\n{\n\tbio_poll(bio);\n\tbio_uninit(bio);\n}\n",
            "block/bio.c": "int submit_bio_wait(void)\n{\n\tbio->bi_end_io = complete;\n}\n",
            swap: "int swap_readpage(void)\n{\n\tbio_poll(bio);\n\tbio_put(bio);\n}\n",
        }
        edit = {dio: files[dio].replace("poll_bio()", "submit()")}
        self.assertEqual({f.applicable_operations[0] for f in inspect(files, edit, "bio_poll")},
                         {"poll_admission", "worker_wait"})
        edit[dio] = (edit[dio].replace("IOCB_HIPRI", "IOCB_HIPRI && !is_sync_kiocb(iocb)")
                     .replace("bio_poll(bio)", "schedule()"))
        fact, = inspect(files, edit, "bio_poll")
        self.assertEqual(fact.applicable_operations, ("worker_wait",))
        for path in (block, swap):
            edit[path] = files[path].replace("bio_poll", "submit_bio_wait")
        self.assertFalse(inspect(files, edit, "bio_poll"))

    def test_private_request_storage_can_keep_local_buffer(self):
        header, source = "include/net/genetlink.h", "net/netlink/genetlink.c"
        files = {
            header: "struct genl_family { struct nlattr **attrbuf; };\n",
            source: "int genl_register_family(void)\n{\n\tfamily->attrbuf = alloc();\n}\n"
                    "int genl_family_rcv_msg_attrs_parse(void)\n{\n\tattrbuf = family->attrbuf;\n}\n",
        }
        edit = {source: files[source].replace("attrbuf = family->", "attrbuf = local ? alloc() : family->")}
        fact, = inspect(files, edit, "genl_family_rcv_msg_attrs_parse")
        self.assertEqual(fact.applicable_operations, ("request_storage",))
        plan = build_plan([fact])
        self.assertIn("3 \tfamily->attrbuf = alloc();", plan.prompt())
        for site in fact.read_only_postcheck["sites"]:
            self.assertNotIn(site["pattern"], plan.prompt())
        self.assertEqual(audit(plan, files | edit)["missing"], 1)
        edit = {header: "struct genl_family { int flags; };\n",
                source: "int genl_register_family(void)\n{\n\treturn 0;\n}\n"
                        "int genl_family_rcv_msg_attrs_parse(void)\n{\n\tattrbuf = alloc();\n}\n"}
        self.assertFalse(inspect(files, edit, "genl_family_rcv_msg_attrs_parse"))
        self.assertEqual(audit(plan, edit)["confirmed"], 1)
        self.assertEqual(audit(plan, {header: edit[header]})["unconfirmed"], 1)
