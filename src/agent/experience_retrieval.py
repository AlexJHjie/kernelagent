"""Deterministic retrieval of applicable experiences for atomic problems."""
from __future__ import annotations

from dataclasses import dataclass
import re
from typing import Any, Iterable, Mapping

from .experience_db import ExperienceDB
from .experience_schema import Experience, SourceFact


def _tokens(value: Any) -> set[str]:
    if value is None:
        return set()
    if isinstance(value, (list, tuple, set, frozenset)):
        text = " ".join(str(x) for x in value)
    else:
        text = str(value)
    lowered = text.lower()
    tokens = set(re.findall(r"[a-z][a-z0-9_]{2,}", lowered))
    return tokens - {
        "the", "and", "for", "with", "from", "that", "this", "into", "when",
        "then", "must", "have", "has", "not", "only", "are", "was", "were",
        "can", "may", "use", "using", "check", "return", "error", "line",
    }


@dataclass(frozen=True)
class AtomicProblem:
    problem_id: str
    problem_pattern: str = ""
    root_cause: str = ""
    source_signals: tuple[Any, ...] = ()
    affected_roles: tuple[Any, ...] = ()
    operation_candidates: tuple[str, ...] = ()
    preconditions: tuple[Any, ...] = ()
    exceptions: tuple[Any, ...] = ()
    h0_operations: tuple[str, ...] = ()

    @classmethod
    def from_dict(cls, value: Mapping[str, Any]) -> "AtomicProblem":
        if not isinstance(value, Mapping) or not value.get("problem_id"):
            raise ValueError("atomic problem requires problem_id")
        kwargs = dict(value)
        for key in ("source_signals", "affected_roles", "operation_candidates",
                    "preconditions", "exceptions", "h0_operations"):
            value = kwargs.get(key, ())
            kwargs[key] = (value,) if isinstance(value, str) else tuple(value or ())
        return cls(**kwargs)


@dataclass(frozen=True)
class Candidate:
    experience: Experience
    score: int
    applicable: bool
    reason: str
    matched_terms: tuple[str, ...] = ()
    exclusions: tuple[str, ...] = ()

    def to_dict(self) -> dict[str, Any]:
        return dict(experience_id=self.experience.experience_id, score=self.score,
                    applicable=self.applicable, reason=self.reason,
                    matched_terms=list(self.matched_terms), exclusions=list(self.exclusions))


def _problem(value: AtomicProblem | Mapping[str, Any]) -> AtomicProblem:
    return value if isinstance(value, AtomicProblem) else AtomicProblem.from_dict(value)


def retrieve(db: ExperienceDB, problem: AtomicProblem | Mapping[str, Any], *,
             source_facts: Iterable[SourceFact | Mapping[str, Any]] = ()) -> list[Candidate]:
    """Rank all candidates, including rejected rows for the audit trail."""
    target = _problem(problem)
    facts = [x if isinstance(x, SourceFact) else SourceFact.from_dict(x) for x in source_facts]
    supported = set(target.operation_candidates) & {
        role for fact in facts if fact.evidence_lines for role in fact.missing_operations_in_h0
    }
    source = _tokens(target.source_signals) - {
        "void", "int", "static", "char", "bool", "true", "false", "null", "struct", "else",
        "net", "linux", "include", "drivers", "check", "size_t", "goto", "const", "unsigned",
    }
    available = set(target.preconditions)
    candidates = []
    for item in db:
        operations = set(item.operation_set)
        if not operations & set(target.operation_candidates):
            continue  # The role index never retrieves unrelated operations.
        reasons = []
        if not operations <= supported:
            reasons.append("missing independent source evidence")
        if operations & set(target.h0_operations):
            reasons.append("already covered by the draft")
        if operations & set(target.exceptions):
            reasons.append("target exception applies")
        if not set(item.preconditions) <= available:
            reasons.append("unproven semantic precondition")
        signals = _tokens(item.source_signals[1:]) - operations
        matched = tuple(sorted(signals & source))
        manual = item.experience_id.startswith("precedent:")
        # Concrete instructions require a local API/field match. L2 can
        # transfer a typed contract across unrelated implementations.
        if item.abstraction_level == "L1" and not manual and not matched:
            reasons.append("no shared local identifier for concrete action")
        score = 4 * len(matched) + (2 if item.abstraction_level == "L1" else 0)
        candidates.append(Candidate(item, score, not reasons, "; ".join(reasons) or "role supported",
                                    matched, tuple(reasons)))
    ranked = sorted(candidates, key=lambda x: (-x.score, x.experience.experience_id))
    return [x for x in ranked if x.applicable] + [x for x in ranked if not x.applicable]
