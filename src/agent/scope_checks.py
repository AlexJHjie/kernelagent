"""Resolve overlaps and keep existing behavior separate from missing operations."""
from dataclasses import replace
import re

from .guard_evidence import Source

USB = "drivers/usb/gadget/udc/dummy_hcd.c"
API = "include/uapi/linux/usb/ch11.h"
HOSTS = "drivers/scsi/hosts.c"


def _usb_domains(lines):
    """Derive the notification and packed-bit constraints from the original target."""
    by_file = {}
    path = ""
    for line in lines:
        if re.fullmatch(r"[\w./+-]+\.[ch]", line):
            path = line
        elif path and (m := re.match(r"^(\d+) (.*)$", line)):
            by_file.setdefault(path, {})[int(m[1])] = m[2]
    source = "\n".join(text for _, text in sorted(by_file.get(USB, {}).items()))
    header = "\n".join(text for _, text in sorted(by_file.get(API, {}).items()))
    mask = re.search(r"^#define PORT_C_MASK\s+((?:.*\\\n)*.*)$", source, re.M)
    shift = re.search(r"port_status >> (\d+)", source)
    if not mask or not shift:
        return (), ()
    bits = {name: int(value, 0) for name, value in re.findall(
        r"^#define USB_PORT_STAT_C_(\w+)\s+(0x[0-9a-fA-F]+)\b", header, re.M)}
    subscribed = set(re.findall(r"USB_PORT_STAT_C_(\w+)", mask[1]))
    # Different API spellings can denote the same signal. Defer unmatched
    # or multi-bit cases rather than invent a mapping.
    incompatible, mismatched = [], []
    for name, code in re.findall(r"^#define USB_PORT_FEAT_C_(\w+)\s+(\d+)\b", header, re.M):
        key = name.replace("PORT_", "").replace("OVER_CURRENT", "OVERCURRENT")
        value = bits.get(key)
        if not value or value & (value - 1):
            continue
        position = int(shift[1]) + value.bit_length() - 1
        if key not in subscribed or (
                key == "OVERCURRENT" and source.count("HUB_CHAR_COMMON_OCPM") >= 2
                and "HUB_CHAR_INDV_PORT_OCPM" not in source):
            incompatible.append("USB_PORT_FEAT_C_" + name)
        if int(code) != position:
            mismatched.append(f"{name} selector {code}, packed change bit {position}")
    return tuple(sorted(incompatible)), tuple(sorted(mismatched))


def _restrict(fact, unsupported):
    """Detect success on an unadvertised event, with or without a speed guard."""
    action = "Clear" if fact.applicable_operations == ("mask_index",) else "Set"
    labels = "|".join(map(re.escape, unsupported))
    header = rf"case {action}PortFeature:(?:(?!^\tcase |^\tdefault:)[\s\S])*?"
    block = r"(?:(?!^\s*(?:case |default:))[\s\S])*?"
    group = (header + rf"case (?:{labels}):(?:\s*case USB_PORT_FEAT_\w+:)*"
             + block + r"break;")
    if action == "Set":
        # Any generation-dependent behavior requires checking the final
        # label as well as the first label in a group.
        group += (r"|" + header + r"case USB_PORT_FEAT_C_\w+:"
                  r"(?:(?!HCD_USB3|^\s*(?:case |default:))[\s\S])*?break;")
    check = fact.read_only_postcheck
    sites = [dict(site, pattern=r"\A(?![\s\S]*?(?:" + group + r"))[\s\S]*?" + site["pattern"])
             if site["file"] == USB else site for site in check["sites"]]
    return replace(fact, read_only_postcheck=dict(check, sites=sites))


def refine_facts(facts):
    """Resolve a duplicated ownership problem and strengthen witnessed USB postchecks."""
    facts = list(facts)
    usb = next((f for f in facts if f.applicable_operations == ("mask_index",)
                and USB in f.evidence_lines and API in f.evidence_lines), None)
    unsupported, mismatched = _usb_domains(usb.evidence_lines) if usb else ((), ())
    # Scope consolidation to facts which refer to the same shared decrement.
    shared = any(f.applicable_operations == ("double_release",) and HOSTS in f.evidence_lines
                 and "scsi_proc_host_add(shost)" in "\n".join(f.evidence_lines)
                 and "SHOST_CREATED" in "\n".join(f.evidence_lines) for f in facts)
    for fact in facts:
        if (shared and fact.applicable_operations in {("acquired_stage",), ("proc_cleanup",)}
                and HOSTS in fact.evidence_lines
                and "scsi_proc_hostdir_rm(" in "\n".join(fact.evidence_lines)):
            continue
        if unsupported and USB in fact.evidence_lines:
            if fact is usb:
                if mismatched:
                    fact = replace(fact, repair_strategy=fact.repair_strategy
                                   + " The original definitions give " + ". ".join(mismatched) + ".")
                fact = _restrict(fact, unsupported)
            elif fact.applicable_operations == ("usb_feature_domain",):
                fact = _restrict(fact, unsupported)
        yield fact


_BLOCK = "fs/block_dev.c"
_EXT4 = "fs/ext4/ext4_jbd2.c"
_NL = "net/nfc/netlink.c"
_ST = "drivers/nfc/st21nfca/se.c"
_NCI = "drivers/nfc/st-nci/se.c"
_VIDEO = "drivers/media/common/videobuf2/videobuf2-core.c"
_FB = "drivers/video/fbdev/core/"
_SMC = "net/smc/af_smc.c"
_SMC_CLOSE = "net/smc/smc_close.c"
_NO_FREE = r"\A(?![\s\S]*\bkfree\s*\(\s*(?:\((?:struct\s+)?\w+\s*\*\)\s*)?(?:info->se_info\.)?(?:cb_context|ctx)\s*\))"
PRESERVE = {
    "exclusive_claim": (
        (_EXT4, "ext4_journal_check_start", r"\A(?![\s\S]*ext4_check_bdev_write_error\()"),
        (_EXT4, "__ext4_journal_get_write_access", r"ext4_check_bdev_write_error\(bh->b_bdev->bd_super\)"),
        (_BLOCK, "blkdev_fallocate", r"blkdev_issue_discard\([\s\S]*invalidate_inode_pages2_range\(")),
    "release_owner": (
        (_NL, "nfc_genl_se_io", _NO_FREE),
        (_NL, "se_io_cb", r"kfree\(ctx\)"),
        (_ST, "st21nfca_se_wt_work", _NO_FREE + r"(?=[\s\S]*se_info.cb\()"),
        (_ST, "st21nfca_apdu_reader_event_received", _NO_FREE + r"(?=[\s\S]*se_info.cb\()"),
        (_NCI, "st_nci_se_wt_timeout", _NO_FREE + r"(?=[\s\S]*se_info.cb\()"),
        (_NCI, "st_nci_hci_apdu_reader_event_received", _NO_FREE + r"(?=[\s\S]*se_info.cb\()")),
    "queue_admission": (
        (_VIDEO, "__vb2_init_fileio", r"q->fileio\s*=\s*fileio;\s*ret\s*=\s*vb2_core_reqbufs\("),),
    "signed_extent": (
        (_FB + "fbmem.c", "fb_set_var", r"\A(?![\s\S]*var->[xy]res\s*<\s*8)"),),
    "worker_owner": (
        (_SMC_CLOSE, "smc_close_active", r"release_sock\(sk\);\s*flush_work\(&smc->tcp_listen_work\);\s*lock_sock\(sk\);"),
        (_SMC, "smc_release", r"smc_close_active\(smc\)[\s\S]*sock_release\(smc->clcsock\);"),
        (_SMC, "smc_getname", r"return smc->clcsock->ops->getname\(")),
}


# These obligations must hold in the original source. Never report them as
# missing repairs or select an extra example to add behavior already present.
def consolidate(ws, facts):
    from .contract_checks import site_status
    facts = list(refine_facts(facts))
    source = Source(ws)
    guards = []
    for fact in facts:
        for op in fact.missing_operations_in_h0:
            for path, function, pattern in PRESERVE.get(op, ()):
                if not any(line == path or path == _FB + "fbmem.c" and line.startswith(_FB)
                           for line in fact.evidence_lines):
                    continue
                site = dict(file=path, function=function, pattern=pattern)
                text = "\n".join(source.read(path))
                if site_status(text, site) and site not in guards:
                    guards.append(site)
    if any(g["file"] == _SMC_CLOSE and g["function"] == "smc_close_active" for g in guards):
        facts = [f for f in facts if not (
            f.applicable_operations == ("worker_wait",) and _SMC_CLOSE in f.evidence_lines
            and "flush_work(&smc->tcp_listen_work)" in "\n".join(f.evidence_lines))]
    return facts, guards


def preserved(sites, sources):
    from .contract_checks import site_status
    results = []
    for site in sites:
        text = sources.get(site["file"])
        result = site_status(text, site) if text else None
        results.append(dict(file=site["file"], function=site["function"], present=result))
    return results
