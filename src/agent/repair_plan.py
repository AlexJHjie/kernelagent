"""Build one complete, ordered repair plan before the model is called."""
from __future__ import annotations

from copy import deepcopy
from dataclasses import dataclass, field
from typing import Any, Iterable, Mapping

from .experience_schema import Experience, SourceFact
from .operation_graph import OperationGraph


@dataclass
class PlannedOperation:
    operation_id: str
    reason: str = ""
    source_evidence: list[Any] = field(default_factory=list)
    history_evidence: list[Any] = field(default_factory=list)
    preconditions: list[Any] = field(default_factory=list)
    exceptions: list[Any] = field(default_factory=list)
    required_before: list[str] = field(default_factory=list)
    implementation_guidance: str = ""
    read_only_postcheck: Any = ""

    def to_dict(self) -> dict[str, Any]:
        return {"operation_id": self.operation_id, "reason": self.reason,
                "source_evidence": self.source_evidence, "history_evidence": self.history_evidence,
                "preconditions": self.preconditions, "exceptions": self.exceptions,
                "required_before": self.required_before,
                "implementation_guidance": self.implementation_guidance,
                "read_only_postcheck": self.read_only_postcheck}


@dataclass
class RepairPlan:
    operations: list[PlannedOperation]
    source_facts: list[Any] = field(default_factory=list)
    selected_experiences: list[str] = field(default_factory=list)
    conflicts: list[tuple[str, str]] = field(default_factory=list)
    dependency_order: list[str] = field(default_factory=list)
    candidate_trace: list[dict[str, Any]] = field(default_factory=list)
    version: str = "source-contract-plan-v4"

    def to_dict(self) -> dict[str, Any]:
        return {"version": self.version, "operations": [x.to_dict() for x in self.operations],
                "source_facts": self.source_facts, "selected_experiences": self.selected_experiences,
                "conflicts": [list(x) for x in self.conflicts],
                "dependency_order": self.dependency_order, "candidate_trace": self.candidate_trace}

    def prompt(self) -> str:
        """Stable text representation given to the repair model."""
        rows = ["Unified repair plan. Numbered evidence comes from the original target before H0.",
                "Edit the applied tree. Use the original lines to distinguish the draft from existing behavior."]
        if self.version == "source-contract-plan-v4" and self.operations:
            rows.append("Required changes in order. Preserve valid inputs, caller-visible errors and ownership.")
            for op in self.operations:
                local = op.implementation_guidance.partition(" Earlier operation: ")[0]
                rows.append(f"- {op.operation_id} — {local or op.reason}")
            rows.append("The numbered excerpts below show pre-draft behavior. Read the applied code too.")
        for number, operation_id in enumerate(self.dependency_order, 1):
            item = next(x for x in self.operations if x.operation_id == operation_id)
            rows.append(f"\n{number}. {operation_id}\nReason: {item.reason}")
            if item.source_evidence:
                rows.append("Original source evidence:\n" + "\n".join(map(str, item.source_evidence)))
            if item.history_evidence:
                rows.append("History evidence: " + " | ".join(map(str, item.history_evidence)))
            if item.preconditions:
                rows.append("Preconditions: " + " | ".join(map(str, item.preconditions)))
            if item.exceptions:
                rows.append("Exceptions: " + " | ".join(map(str, item.exceptions)))
            if item.implementation_guidance:
                if self.version == "source-contract-plan-v4":
                    _, sep, past = item.implementation_guidance.partition(" Earlier operation: ")
                    if sep:
                        rows.append("Earlier operation: " + past)
                else:
                    rows.append("Implementation guidance: " + item.implementation_guidance)
            if item.required_before:
                rows.append("Prerequisites: " + ", ".join(item.required_before))
        return "\n".join(rows)


def _source_fact(value: SourceFact | Mapping[str, Any]) -> SourceFact:
    return value if isinstance(value, SourceFact) else SourceFact.from_dict(value)


def build_plan(source_suggestions: Iterable[SourceFact | Mapping[str, Any]] = (),
               experiences: Iterable[Experience | Mapping[str, Any]] = (), *,
               graph: OperationGraph | None = None,
               h0_operations: Iterable[str] = (),
               candidate_trace: Iterable[Mapping[str, Any]] = ()) -> RepairPlan:
    """Merge all source and history evidence without an experience count cap."""
    facts = [_source_fact(x) for x in source_suggestions]
    history = [x if isinstance(x, Experience) else Experience.from_dict(x) for x in experiences]
    graph = graph or OperationGraph()
    for item in history:
        graph.add_experience(item)
    h0 = set(h0_operations)
    operations: dict[str, PlannedOperation] = {}

    def ensure(operation_id: str) -> PlannedOperation | None:
        if not isinstance(operation_id, str) or not operation_id.strip() or operation_id in h0:
            return None
        return operations.setdefault(operation_id, PlannedOperation(operation_id))

    for fact in facts:
        for operation_id in fact.missing_operations_in_h0 or fact.applicable_operations:
            item = ensure(operation_id)
            if item is None:
                continue
            if fact.source_fact not in item.reason.split("\n"):
                item.reason = (item.reason + "\n" + fact.source_fact).strip()
            if (fact.repair_strategy and fact.repair_strategy not in item.reason
                    and fact.repair_strategy not in item.implementation_guidance):
                item.implementation_guidance = (item.implementation_guidance + " " + fact.repair_strategy).strip()
            if fact.evidence_lines:
                item.source_evidence.extend(fact.evidence_lines)
            else:
                item.source_evidence.append(fact.source_fact)
            for prerequisite in sorted(graph.dependencies(operation_id)):
                if prerequisite not in h0 and prerequisite not in item.required_before:
                    item.required_before.append(prerequisite)
            item.exceptions.extend(x for x in fact.exceptions if x not in item.exceptions)
            check = fact.read_only_postcheck
            if isinstance(check, dict) and isinstance(item.read_only_postcheck, dict):
                for key in ("sites", "scope"):
                    old = item.read_only_postcheck.setdefault(key, [])
                    old.extend(x for x in check.get(key, ()) if x not in old)
            elif check and not item.read_only_postcheck:
                item.read_only_postcheck = deepcopy(check)
            item.required_before.extend(x for x in fact.applicable_operations
                                        if x != operation_id and x not in h0 and x in graph.dependencies(operation_id)
                                        and x not in item.required_before)

    for experience in history:
        for operation_id in experience.operation_set:
            item = ensure(operation_id)
            if item is None:
                continue
            item.reason = item.reason or experience.root_cause or experience.problem_pattern
            if experience.evidence_lines:
                item.history_evidence.extend(x for x in experience.evidence_lines if x not in item.history_evidence)
            else:
                item.history_evidence.append(experience.experience_id)
            for field_name in ("preconditions", "exceptions"):
                target = getattr(item, field_name)
                target.extend(x for x in getattr(experience, field_name) if x not in target)
            item.required_before.extend(x for x in experience.required_before if x not in h0 and x not in item.required_before)
            if experience.action:
                detail = "Earlier operation: " + experience.action
                item.implementation_guidance = (item.implementation_guidance + " " + detail).strip()
            item.read_only_postcheck = item.read_only_postcheck or (experience.validation[0] if experience.validation else "")

    # Satisfied prerequisites end the search. Resolve the full closure before
    # conflict selection to avoid adding back a rejected or already covered node.
    for operation_id in graph.topological_order(operations, covered=h0):
        item = ensure(operation_id)
        for required in sorted(graph.dependencies(operation_id) - h0):
            dependency = ensure(required)
            if required not in item.required_before:
                item.required_before.append(required)
            dependency.reason = dependency.reason or f"required before {operation_id}"

    selected, trace = graph.select_all(operations, h0_operations=h0)
    conflicts = graph.check_conflicts(selected)
    if conflicts:
        raise ValueError("conflicting operations in repair plan")
    ordered = [x for x in selected if x in operations]
    return RepairPlan([operations[x] for x in ordered], [x.to_dict() for x in facts],
                      [x.experience_id for x in history if set(x.operation_set) & set(ordered)], conflicts, ordered,
                      list(candidate_trace) + trace)


unified_plan = build_plan

