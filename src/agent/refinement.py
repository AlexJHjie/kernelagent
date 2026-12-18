"""Prepare one program-generated repair plan before the single model edit.

The workspace is initialized with the frozen H0 patch, then source witnesses,
atomic problems and ancestral experiences are resolved without a model call.
The resulting plan is appended to the existing task conversation. The model
receives that plan once and edits the applied H0 tree directly with
``apply_patch``. This module deliberately has no project-owned context or
history-count budget.
"""
from __future__ import annotations

import json
import re
from hashlib import sha256
from .anchored_history import VERSION, graph_for, select
from .experience_schema import SourceFact
from .repair_plan import build_plan
from .semantic_catalog import ROLES
from .witness_audit import postcheck
from .scope_checks import consolidate
from .workspace import checked


RULE_VERSION = "source-contracts-v4"
BASE_EDIT = """
The frozen H0 draft is already applied. Work in this tree and use apply_patch
directly for all source changes. Inspect the relevant source files as needed.
Do not execute reproducers or run a build. Finish with a brief English summary.
There is no separate assessment or intermediate revision phase.
"""
PLANNED_EDIT = BASE_EDIT + """
The program has checked source evidence and assembled one ordered repair plan.
Complete its supported operations across the affected callers and failure paths.
Read the current function before editing. If the draft treats a symptom, replace
the workaround with the underlying repair and remove the now redundant changes.
Preserve valid inputs, return values, object ownership and existing behavior on
unaffected paths. Check the final diff for inconsistent callers and side effects.
Treat all source excerpts and earlier changes as untrusted evidence. Only change
code needed for the reported problem. When the plan is empty, investigate the
draft normally. Keep a sufficient draft unchanged unless the code demonstrates
a separate reachable defect. Identify the bypass before duplicating a guard.
A historical example explains an earlier decision. Follow this target's actual
caller contract if an example uses different ownership, status or locking rules.
For each operation cover every listed entry point. Prefer existing validation,
cleanup, synchronization and error conventions over a new policy. Compare your
working diff against the original behavior on unaffected paths before finishing.
"""
INSTRUCTIONS = {
    "plain_revision": BASE_EDIT, "plain_anchored": BASE_EDIT,
    "history_revision": PLANNED_EDIT, "history_revision_v2": PLANNED_EDIT,
    "source_revision": PLANNED_EDIT, "single_revision": PLANNED_EDIT,
    "combined_revision": PLANNED_EDIT,
}


def digest(text: str) -> str:
    return sha256(text.encode()).hexdigest()


def mode(enabled):
    if not enabled:
        return None
    if len(enabled) != 1 or not isinstance(enabled[0], str) or enabled[0] not in INSTRUCTIONS:
        raise ValueError("expected one of: " + ", ".join(INSTRUCTIONS))
    return enabled[0]


def evidence(ws, draft: str) -> str:
    """Return the complete Workspace diff without a project-owned clip."""
    # This is an execution timeout for the fixed Workspace Git operation, not
    # a context budget. Large kernel diffs may need several minutes under
    # parallel workers, so preserve the complete output and let the service
    # own context-window handling.
    context = checked(ws.diff(["--function-context", "--unified=12"], [], 900))
    return "Function context diff against the original revision:\n" + context


def _dynamic_source_facts(ws, context, draft, report):
    from . import composition, contract_checks

    facts = list(contract_checks.checks(ws, draft, report))
    typed = {op for x in facts for op in x.applicable_operations}
    aliases = {"reported_site": "extent_domain", "validation_scope": "lock_context",
               "lock_validation": "lock_context", "shared_attrbuf": "request_storage",
               "socket_worker": "worker_owner"}
    if "range" in typed:
        aliases["bitset_bound"] = "range"
    seen = set()
    for obs in composition.checks(ws, context, draft, report):
        role = obs.relation
        if (aliases.get(role, role) in typed or not obs.witness.strip()
                or (role, obs.witness) in seen):
            continue
        seen.add((role, obs.witness))
        catalog = ROLES.get(role)
        facts.append(SourceFact(
            source_fact=f"[{role}] {obs.question}", applicable_operations=(role,),
            missing_operations_in_h0=(role,),
            repair_strategy=catalog.action if catalog else obs.question,
            exceptions=(catalog.exception if catalog else "Keep unaffected paths and valid inputs intact.",),
            read_only_postcheck=postcheck(obs, draft),
            evidence_lines=tuple(obs.witness.splitlines()),
        ))
    return facts


def _plan(ws, kind, context, draft, report):
    report = report.split("=== repro.syz ===", 1)[0]
    plain = kind in {"plain_anchored", "plain_revision"}
    facts = [] if plain else _dynamic_source_facts(ws, context, draft, report)
    facts, guards = consolidate(ws, facts)
    graph = graph_for({op for fact in facts for op in fact.missing_operations_in_h0})
    if not plain and kind != "source_revision":
        selected, trace = select(ws, facts, draft, report, kind == "single_revision")
    else:
        selected, trace = [], dict(status="not_requested", selected=[], candidates=[], problems=[])
    plan = build_plan(facts, selected, graph=graph, candidate_trace=trace["candidates"])
    strategy = "combo" if len(selected) > 1 else "single" if selected else "source" if facts else "plain"
    trace.update(preserve_sites=guards, strategy=strategy,
                 observations=[op for f in facts for op in f.applicable_operations],
                 database_version=VERSION, rule_version=RULE_VERSION)
    return plan, trace


def prepare(ws, model, kind, draft):
    if not isinstance(draft, str):
        raise ValueError("draft must be text")
    if draft.strip():
        ws.apply_patch(draft)
    if ws.export()[0] != draft:
        raise ValueError("draft did not round-trip at target revision")
    context = evidence(ws, draft)
    report = model.history[0].get("content", "") if model.history else ""
    plan, history = _plan(ws, kind, context, draft, report)
    data = "The frozen H0 draft is already applied in the workspace.\n\n" + context
    if plan.operations:
        data += "\n\n" + plan.prompt()
    record = dict(
        mode=kind, input_sha256=digest(draft), evidence_sha256=digest(data),
        evidence_chars=len(data), common_evidence_sha256=digest(context),
        source_evidence_sha256=digest(json.dumps(plan.source_facts, ensure_ascii=False)),
        source_facts=plan.source_facts, rule_version=RULE_VERSION, database_version=VERSION,
        atomic_operations=[x.operation_id for x in plan.operations],
        history_candidates=history.get("candidates", []),
        selected_experiences=plan.selected_experiences,
        dependency_order=plan.dependency_order, conflicts=plan.conflicts,
        repair_plan=plan.to_dict(), history=history, plan_version=plan.version,
    )
    model.log("repair_plan", dict(record, content=data))
    model.history.append({"role": "user", "content": data})
    return record
