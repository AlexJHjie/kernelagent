"""Read-only checks for pre-existing exp30 source observations.

Only select a check if its original file or its calling contract is evidenced.
The model never receives the patterns, which recognize some valid spellings
and do not establish semantic correctness.
"""

_STATUS = ("sctp_getsockopt_pr_assocstatus", "sctp_getsockopt_pr_streamstatus")

CHECKS = (
    ("string", "dev_name", "fs/gfs2/ops_fstype.c", ("gfs2_mount_meta",),
     r"(?:!\s*\*dev_name|!\s*dev_name\[0\]|dev_name\[0\]\s*==)"),
    ("identity", "ether_addr", "net/mac80211/rx.c", ("ieee80211_accept_frame",),
     r"(?:!is_valid_ether_addr|is_zero_ether_addr)\(hdr->addr2\)"),
    ("options", "SCTP_PR_", "net/sctp/socket.c", _STATUS,
     r"SCTP_PR_SCTP_(?:ALL|MASK)\s*\)\s*&&[\s\S]*?SCTP_PR_SCTP_(?:ALL|MASK)"),
    ("aggregate", "SCTP_PR_", "net/sctp/socket.c", _STATUS,
     r"policy\s*==\s*SCTP_PR_SCTP_ALL"),
    ("boot_encoding", "sectors_per_clusters", "fs/ntfs3/super.c", ("true_sectors_per_clst",),
     r"(?:0x[fF]4|[<>]=?\s*12\b|MAXIMUM_CLUSTER_SIZE|MAX_CLUSTER_SIZE)"),
    ("scale", "sectors_per_clusters", "fs/ntfs3/super.c", ("ntfs_init_from_boot",),
     r"if\s*\([^\n]*sct_per_clst\s*(?:<=?|==)\s*0"),
    ("range", "XFRM_MODE_", "net/xfrm/xfrm_user.c", ("validate_tmpl",),
     r"(?=[\s\S]*mode\s*>=\s*XFRM_MODE_MAX)[\s\S]*mode\s*==\s*XFRM_MODE_TRANSPORT"),
    ("representation", "ematch", "net/sched/ematch.c", ("tcf_em_validate",),
     r"(?:if\s*\(\s*em->ops->datalen\s*\)|em->ops->datalen\s*(?:>|!=)\s*0|\|\|\s*em->ops->datalen\s*\))"),
    ("optional_group", "smc_ib", "net/smc/smc_ib.c", ("smc_nl_handle_smcr_dev",),
     r"smc_set_pci_values\([^;]+;[^}]*?(?:SMC_NLA_DEV_PCI_|smc_\w*pci_\w+\()"),
    ("presence", "smc_ib", "net/smc/smc_ib.c", ("smc_nl_handle_smcr_dev",),
     r"if\s*\([^)]*parent[^)]*\)\s*\{[^}]*smc_set_pci_values"),
    ("scale", "L2MAXAG", "fs/jfs/jfs_dmap.c", ("dbMount",),
     r"(?:db_agl2size\s*<\s*0[\s\S]*L2MAXL2SIZE\s*-\s*L2MAXAG|L2MAXL2SIZE\s*-\s*L2MAXAG[\s\S]*db_agl2size\s*<\s*0)"),
)


def postcheck(observation, draft):
    sites = []
    for role, marker, path, functions, pattern in CHECKS:
        if role == observation.relation and marker in observation.witness + draft and path in draft:
            sites.extend(dict(file=path, function=fn, pattern=pattern) for fn in functions)
    return dict(sites=sites, scope=[s["file"] + " / " + s["function"] for s in sites])
