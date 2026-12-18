"""Select strict-ancestor precedents for independently evidenced operations."""
from collections import defaultdict
from dataclasses import replace
from functools import lru_cache
from hashlib import sha256
from pathlib import Path
import json
import re

from . import io_precedents, lifecycle_precedents
from .experience_db import ExperienceDB
from .experience_retrieval import AtomicProblem, retrieve
from .experience_schema import Experience
from .history_revision import tokens
from .transfer_checks import transfer_support
from .operation_graph import OperationGraph
from .semantic_catalog import COMPLEMENTS, CONFLICTS, DEPENDENCIES

DATABASE = Path(__file__).with_name("history_data")
VERSION = "linux-semantic-v1"
SELECTOR_VERSION = "source-anchored-v3"
GATES = io_precedents.GATES | lifecycle_precedents.GATES


# Distinguish the concrete API used by older examples from an abstract L2
# transfer. Terms like "state", "task" or "size" occur in unrelated code.
MANUAL_CONTEXT = {
    "worker_owner": r"sock_put|sock_hold|clcsock|listen_work",
    "worker_wait": r"flush_work|listen_work|lock_sock|release_sock",
    "poll_admission": r"io_(?:kiocb|uring|poll)|REQ_F_.*POLL",
    "rcu_effect": r"(?:radix_tree|idr_|xa_).*|rcu_read_(?:lock|unlock)",
    "range": r"XFRM_MODE_|RTN_|fib_info|rtm_type",
    "options": r"SCTP_|PACKET_FANOUT|l2cap_|sockaddr_l2",
    "representation": r"TCF_EM_|ematch|em->|nft_expr|nft_data",
    "signed_extent": r"symlink|i_size|loff_t|xfs_file",
    "list_reference": r"refcount_|_hold\b|_hold\(|_put\(|kref_|atomic_inc",
    "acquired_stage": r"(?i:register|_init\(|_exit\(|_release\(|_unregister|initialized)",
    "scale": r"cluster|ag[l_]2|L2BPER|log2|blocksize|block_size",
}


def history_fits(item, witness):
    """Require an iterator-aware precedent when the source exposes partial splice returns."""
    if ("iterator_limit" in item.operation_set
            and re.search(r"^\d+\s+.*skb_splice_from_iter\(", witness, re.M)
            and re.search(r"^\d+\s+return spliced \?: ret;", witness, re.M)):
        return any(re.search(r"iov_iter|msg_iter|splice", signal) for signal in item.source_signals)
    return True


def manual_support(item, witness, shared):
    role = item.operation_set[0]
    gate = GATES.get(item.historical_commit)
    if gate:
        return all(re.search(pattern, witness, re.M) for pattern in gate)
    condition = MANUAL_CONTEXT.get(role)
    if condition:
        return bool(re.search(condition, witness))
    return any(("_" in word or len(word) >= 6 or word in {"poll", "idr", "handle", "nilfs"})
               and word not in {"continue", "default", "einval", "return", "sizeof", "module", "object"}
               for word in shared)


@lru_cache(maxsize=1)
def database():
    from .composition import CHANGES
    records = []
    manifest = json.loads((DATABASE / "manifest.json").read_text())
    if manifest["version"] != VERSION:
        raise ValueError("history catalog version mismatch")
    for filename in ("l1.jsonl", "l2.jsonl"):
        path = DATABASE / filename
        if sha256(path.read_bytes()).hexdigest() != manifest["sha256"][filename]:
            raise ValueError("history catalog checksum mismatch")
        records.extend(ExperienceDB.load(path))
    for x in CHANGES + io_precedents.CHANGES + lifecycle_precedents.CHANGES:
        records.append(Experience(
            experience_id=f"precedent:{x.relation}:{x.commit}", abstraction_level="L1",
            problem_pattern=x.relation, operation_set=(x.relation,), preconditions=(x.relation,),
            root_cause=x.when, affected_roles=(x.relation,), source_signals=(x.path, x.relation),
            exceptions=(x.exception,), evidence_lines=(x.path,), historical_commit=x.commit,
            historical_version=x.version, action=x.action, rationale=x.when,
            validation=("Check the original ownership and failure conventions.",),
        ))
    return ExperienceDB(records, version=VERSION)


def graph_for(roles):
    graph = OperationGraph()
    for role in roles:
        graph.add(role)
    for first, second in DEPENDENCIES:
        if first in roles and second in roles:
            graph.add_dependency(second, first)
    for first, second in COMPLEMENTS | {("aggregate", "options"), ("allocation_policy", "allocation_failure")}:
        graph.add_compatibility(first, second)
    for first, second in CONFLICTS:
        graph.add_conflict(first, second)
    return graph


def line_ids(fact):
    path = ""
    for line in fact.evidence_lines:
        if re.fullmatch(r"[\w./+-]+\.[ch]", line):
            path = line
        elif path and re.match(r"^\d+\s+\S", line):
            yield path, int(line.split()[0])


def historical_change(ws, item, ancestry):
    commit = item.historical_commit
    if not re.fullmatch(r"[a-f0-9]{40}", commit) or commit == ws.target:
        return None
    path = item.source_signals[0]
    if not re.fullmatch(r"(?:[\w.+-]+/)+[\w.+-]+\.[ch]", path):
        return None
    if commit not in ancestry:
        try:
            ws.git("merge-base", "--is-ancestor", commit, ws.target)
        except (ValueError, OSError):
            ancestry[commit] = False
        else:
            ancestry[commit] = True
    if not ancestry[commit]:
        return None
    try:
        text = ws.git("show", "--format=", "--no-ext-diff", "--no-textconv",
                      "--no-renames", "-U0", commit, "--", path)
    except (ValueError, OSError):
        return None
    # Signed changes include deletion-only lifetime fixes.
    return "\n".join(line for line in text.splitlines()
                     if line.startswith(("+", "-")) and not line.startswith(("+++", "---"))) or None


def groups(available, graph):
    """Connected operations describe one problem, e.g. ownership and teardown."""
    remaining = set(available)
    while remaining:
        frontier = [min(remaining)]
        group = set()
        while frontier:
            role = frontier.pop()
            if role not in remaining:
                continue
            remaining.remove(role)
            group.add(role)
            frontier.extend(peer for peer in remaining if graph.are_compatible(role, peer))
        yield sorted(group)


def _unsupported_candidates(db, draft, report):
    """Retain possible identifier links without treating them as evidence."""
    identifiers = set(re.findall(r"\b[a-zA-Z]\w*_\w+\b", draft + "\n" + report))
    for item in db:
        matches = sorted(identifiers.intersection(item.source_signals[1:]) - set(item.operation_set))
        if not matches:
            continue
        for op in item.operation_set:
            yield dict(experience_id=item.experience_id, operation=op,
                       problem_id="unconfirmed", matched_terms=matches, selected=False,
                       applicable=False, preconditions_met=False, witness_count=0,
                       score=0, why_retrieved="task or draft identifier",
                       reason="no independent source witness", dependencies=list(item.required_before),
                       complements=list(item.compatible_operations), conflicts=list(item.conflicting_operations))


def select(ws, facts, draft, report, single, db=None):
    db = database() if db is None else db
    graph = graph_for({role for f in facts for role in f.missing_operations_in_h0})
    by_role = defaultdict(list)
    for fact in facts:
        for role in fact.missing_operations_in_h0:
            if set(line_ids(fact)):
                by_role[role].append(fact)
    selected, trace, problems = [], [], []
    if not by_role:
        trace.extend(_unsupported_candidates(db, draft, report))
    ancestry, changes = {}, {}
    edits = tokens(draft)
    report_terms = tokens(report)
    for component in groups(by_role, graph):
        problem_id = "+".join(component)
        problems.append(dict(problem_id=problem_id, roles=component))
        pool = []
        for role in component:
            local = by_role[role]
            lines = set().union(*(set(line_ids(f)) for f in local))
            witness = tuple(line for f in local for line in f.evidence_lines)
            source = tokens("\n".join(witness))
            problem = AtomicProblem(problem_id=problem_id, source_signals=witness,
                                    operation_candidates=(role,), preconditions=(role,))
            for candidate in retrieve(db, problem, source_facts=local):
                item = candidate.experience
                row = dict(candidate.to_dict(), problem_id=problem_id, operation=role,
                           selected=False, witness_count=len(lines))
                row.update(why_retrieved="operation evidenced in target source",
                           preconditions_met=candidate.applicable,
                           dependencies=sorted(graph.dependencies(role)),
                           complements=[r for r in component if graph.are_compatible(r, role)],
                           conflicts=sorted(graph.conflicts(role)))
                trace.append(row)
                if not candidate.applicable:
                    continue
                if not history_fits(item, "\n".join(witness)):
                    row.update(applicable=False, preconditions_met=False,
                               reason="incompatible partial-consumption contract")
                    continue
                key = (item.historical_commit, item.source_signals[0])
                if key not in changes:
                    changes[key] = historical_change(ws, item, ancestry)
                change = changes[key]
                if not change:
                    row.update(applicable=False, reason="not a verified strict ancestor change")
                    continue
                commit_terms = tokens(change)
                evidence = commit_terms | tokens(item.action + " " + item.root_cause)
                shared = sorted(source & evidence)
                manual = item.experience_id.startswith("precedent:")
                if manual and not manual_support(item, "\n".join(witness), shared):
                    row.update(applicable=False, preconditions_met=False, reason="specific historical API or resource contract absent")
                    continue
                # An L1 specific to a different helper cannot be justified by
                # a word such as 'state' or 'size' alone.
                if not manual and item.abstraction_level == "L1" and not any(
                        "_" in term or len(term) >= 8 for term in candidate.matched_terms):
                    row.update(applicable=False, preconditions_met=False, reason="no distinctive local identifier")
                    continue
                if not manual:
                    same_family = any(Path(path).parent == Path(item.source_signals[0]).parent
                                      for path, _ in lines)
                    abstract = item.abstraction_level == "L2"
                    if abstract:
                        links = transfer_support(item, change, "\n".join(witness))
                        if not links:
                            row.update(applicable=False, preconditions_met=False,
                                       reason="no shared operational evidence for abstract transfer")
                            continue
                        row["shared_operations"] = list(links)
                    elif not same_family:
                        row.update(applicable=False, preconditions_met=False,
                                   reason="different source family for concrete action")
                        continue
                # Rank only after the role, witness and ancestry gates.
                score = (candidate.score + 3*len(shared) + 2*len(edits & evidence)
                         + len(report_terms & evidence) + 4*len(commit_terms & source))
                row.update(score=score, witness_terms=shared, ancestry_verified=True,
                           change_sha256=sha256(change.encode()).hexdigest())
                pool.append((row, item, lines))
        accepted = []
        for row, item, lines in sorted(pool, key=lambda x: (-x[0]["score"], x[1].experience_id)):
            role = row["operation"]
            if any(role == old for old, _ in accepted):
                row["reason"] = "redundant precedent for the same operation"
            elif single and accepted:
                row["reason"] = "one precedent for this problem in the control arm"
            elif any(not graph.are_compatible(role, old) for old, _ in accepted):
                row["reason"] = "no explicit complementary relationship"
            elif accepted and (not lines.difference(*(old for _, old in accepted)) or any(
                    not old.difference(lines, *(other for _, other in accepted if other is not old))
                    for _, old in accepted)):
                row["reason"] = "no independent source location"
            elif any(peer in graph.conflicts(role) for x in selected for peer in x.operation_set):
                row["reason"] = "explicit conflict"
            else:
                accepted.append((role, lines))
                row.update(selected=True, reason="verified target operation and ancestor")
                # Model-facing material never carries an offline record ID or
                # a reference patch. An L2 transfer exposes only the role.
                citation = f"Linux {item.historical_version} {item.historical_commit[:12]}"
                if item.abstraction_level == "L1":
                    citation += " " + item.source_signals[0]
                if row.get("shared_operations"):
                    citation += " — " + ". ".join(row["shared_operations"])
                selected.append(replace(item, evidence_lines=(citation,),
                                        required_before=tuple(sorted(graph.dependencies(role))),
                                        preconditions=(item.root_cause,)))
    return selected, dict(database_version=db.version, selector_version=SELECTOR_VERSION,
                          candidates=trace, problems=problems,
                          selected=[x.experience_id for x in selected],
                          status="supported" if selected else "abstain")
