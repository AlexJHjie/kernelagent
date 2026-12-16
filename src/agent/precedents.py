"""Hand-curated Linux changes. Versions refer to the Makefile of the source tree.

Keep historical actions and their exceptions together. Do not put assessment
labels, benchmark identifiers or desired edits to the current tree here.
"""
from dataclasses import dataclass


@dataclass(frozen=True)
class Change:
    relation: str
    commit: str
    version: str
    path: str
    when: str
    action: str
    exception: str


CHANGES = (
    Change("string", "c98f533c9497e285109a047bfb955d683f33f7e4", "3.6", "fs/ceph/super.c",
           "Parsing a required mount device name whose path component can be optional.",
           "Ceph rejected a null or empty device specification before parsing. Both lack a server.",
           "The path following a valid server specification may itself be empty."),
    Change("string", "421748ecde8e69a6364e5ae66eb3bf87e1f995c0", "2.6.27", "fs/block_dev.c",
           "A device name is a mandatory pathname passed to kern_path.",
           "The path lookup migration preserved the precondition on both pointer and first "
           "character in lookup_bdev, using the existing invalid-argument exit.",
           "An API that explicitly permits empty paths may resolve them specially."),
    Change("identity", "2fcf282471f04f465d0368e46e973e01504292b3", "2.6.39", "net/mac80211/iface.c",
           "An Ethernet address identifies a unicast interface.",
           "mac80211 removed a zero-address exemption and used is_valid_ether_addr as the "
           "complete validity predicate. Separate identity comparisons have a different job.",
           "Do not require unicast validity for a group destination or a wildcard."),
    Change("identity", "b618ad1103c9ea0c4a69b44f42fc3c7b4e231e22", "3.8-rc3",
           "net/batman-adv/distributed-arp-table.c",
           "Learning a peer from the source of an ARP frame.",
           "The distributed ARP table excluded both multicast and all-zero sender addresses "
           "before learning. Either would give an unusable peer identity.",
           "The target field of an ARP request need not identify a known peer."),
    Change("range", "b59f45d0b2878ab76f8053b0973654e6621828ee", "2.6.17", "net/xfrm/xfrm_policy.c",
           "An encapsulation mode is a numeric selector into a mode table.",
           "Registration, removal and lookup each rejected selectors at or above the table "
           "extent. Compatibility checks between fields are independent of index validity.",
           "Check whether MAX is an exclusive array dimension or an inclusive last value."),
    Change("range", "4c8237cd76a0510677dc2e3dd0f8866ec8e0b1e5", "2.6.38-rc7",
           "net/ipv4/fib_semantics.c",
           "A route type will index a table after construction.",
           "IPv4 moved the type bound to route insertion and kept the scope constraint. "
           "The selector needs a check even when the other field is compatible.",
           "RTN_MAX itself was valid. Other enums may use the count instead."),
    Change("options", "52ccb8e90c0ace233b8b740f2fc5de0dbd706b27", "2.6.15", "net/sctp/socket.c",
           "A socket option packs multiple alternatives into a flags word.",
           "SCTP checked enable and disable in each option group for mutual exclusion at "
           "input. An allowed-bit mask alone admits combinations of known bits.",
           "Independent groups may coexist. A multibit field can encode one valid value."),
    Change("options", "77f65ebdca506870d99bfabe52bde222511022ec", "3.9-rc2", "net/packet/af_packet.c",
           "One option requests an aggregate behavior and a second selects a specific mode.",
           "Fanout rejected the redundant rollover mode plus rollover flag at setup. "
           "Giving one mode precedence silently accepts an invalid combination.",
           "The flag can be combined with a different fanout mode."),
    Change("options", "80c1a2e76dbb36588facb265ab364b1302f7ef8c", "3.11", "net/bluetooth/l2cap_sock.c",
           "Two socket entry points take the same user-supplied selector.",
           "Both bind and connect checked the address type before consuming it. "
           "Parallel interfaces need the same admission rule before dispatch.",
           "Only transfer a check if both operations actually share the field contract."),
    Change("scale", "c9200760da8a728eb9767ca41a956764b28c1310", "5.10-rc5", "fs/ext4/super.c",
           "On-disk block or cluster size is encoded as an exponent at mount.",
           "Ext4 bounded the log value before shifting, using maximum log size minus "
           "the base unit's log size. A shift fitting the integer can exceed the format. "
           "Invalid input followed the mount failure path.",
           "Derive units from the local format and its producer. Do not transplant ext4 constants."),
    Change("scale", "8800a044c71a128633cf3febaf4780531a991334", "2.6.35-rc4", "fs/omfs/inode.c",
           "A filesystem imports a cluster size into runtime state.",
           "OMFS enforced both a minimum and a filesystem maximum at decode time, "
           "releasing the metadata buffer on error.",
           "Limits on a whole device or a compressed stream need not bound an individual group."),
    Change("representation", "55cd9f67f1e45de8517cdaab985fb8e56c0bc1d8", "5.5-rc7", "net/sched/ematch.c",
           "A classifier accepts inline data as well as module-owned state.",
           "When the change callback owned the configuration, ematch rejected SIMPLE "
           "before invoking it. Storage interpretation depends on the module contract, "
           "even when a payload fits in one word.",
           "A genuinely scalar module may accept inline data. Preserve payload length checks."),
    Change("representation", "341b6941608762d8235f3fd1e45e4d7114ed8c2c", "5.19",
           "net/netfilter/nf_tables_api.c",
           "A descriptor specifies the type of a key or value and the length of the data.",
           "nf_tables checked type, capacity and expected length at initialization. "
           "The representation must agree with the consumer independently of byte count.",
           "Variable length is allowed when the interface does not require an exact size."),
    Change("presence", "915136065b7ca75af4cae06281e4dc43926edbfe", "3.16-rc1",
           "net/netfilter/nft_nat.c",
           "A netlink dump emits a group of optional attributes from the same source.",
           "NAT emitted both port attributes under the presence condition. Emitting defaults "
           "would describe an unset property as present. Each put retained its error path.",
           "Required attributes and unrelated groups remain unconditional."),
    Change("presence", "79e09ef96b6a5fb888f5241f3aa707e9ad0b1cce", "4.11-rc3",
           "net/netfilter/nft_hash.c",
           "A value is available internally even when the user supplied no attribute.",
           "The dump distinguished an autogenerated seed from an explicit one, "
           "serializing only the explicit attribute to preserve round-trip behavior.",
           "Do not infer absence from a zero value when zero is meaningful."),
)
