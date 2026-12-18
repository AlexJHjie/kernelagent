"""Typed records used by the offline repair-experience database.

The records deliberately contain no model-specific fields.  They can therefore
be generated from developer patches offline and passed to the runtime selector
without exposing an answer patch or a score to the repair model.
"""
from __future__ import annotations

from dataclasses import asdict, dataclass, field
from hashlib import sha256
import json
from typing import Any, Mapping


EXPERIENCE_FIELDS = (
    "experience_id", "abstraction_level", "problem_pattern", "root_cause",
    "source_signals", "affected_roles", "operation_set", "preconditions",
    "exceptions", "validation", "required_before", "compatible_operations",
    "conflicting_operations", "evidence_lines", "historical_commit",
    "historical_version", "action", "rationale", "provenance",
)
LEVELS = frozenset(("L1", "L2"))


def _sequence(value: Any) -> tuple[Any, ...]:
    """Normalize a repeated field while preserving structured evidence."""
    if value is None:
        return ()
    if isinstance(value, (str, bytes)):
        return (value.decode() if isinstance(value, bytes) else value,)
    if isinstance(value, Mapping):
        return (dict(value),)
    try:
        return tuple(value)
    except TypeError as exc:
        raise ValueError("expected a string or sequence") from exc


def _text(value: Any, field_name: str, *, required: bool = False) -> str:
    if value is None:
        value = ""
    if not isinstance(value, str):
        raise ValueError(f"{field_name} must be text")
    if required and not value.strip():
        raise ValueError(f"{field_name} must not be empty")
    return value


@dataclass(frozen=True)
class Experience:
    """One L1 concrete change or L2 Linux repair strategy.

    Repeated fields are tuples so records are immutable once validated.  The
    provenance field remains structured because a merged record may contain
    several source commits and extraction receipts.
    """

    experience_id: str
    abstraction_level: str
    problem_pattern: str = ""
    root_cause: str = ""
    source_signals: tuple[Any, ...] = ()
    affected_roles: tuple[Any, ...] = ()
    operation_set: tuple[str, ...] = ()
    preconditions: tuple[Any, ...] = ()
    exceptions: tuple[Any, ...] = ()
    validation: tuple[Any, ...] = ()
    required_before: tuple[str, ...] = ()
    compatible_operations: tuple[str, ...] = ()
    conflicting_operations: tuple[str, ...] = ()
    evidence_lines: tuple[Any, ...] = ()
    historical_commit: str = ""
    historical_version: str = ""
    action: str = ""
    rationale: str = ""
    provenance: Any = field(default_factory=dict)

    def __post_init__(self) -> None:
        if not isinstance(self.experience_id, str) or not self.experience_id.strip():
            raise ValueError("experience_id must not be empty")
        if self.abstraction_level not in LEVELS:
            raise ValueError("abstraction_level must be L1 or L2")
        for name in ("problem_pattern", "root_cause", "historical_commit",
                     "historical_version", "action", "rationale"):
            _text(getattr(self, name), name)
        for name in ("source_signals", "affected_roles", "operation_set",
                     "preconditions", "exceptions", "validation",
                     "required_before", "compatible_operations",
                     "conflicting_operations", "evidence_lines"):
            value = getattr(self, name)
            if not isinstance(value, tuple):
                raise ValueError(f"{name} must be normalized to a tuple")
        if not self.operation_set:
            raise ValueError("operation_set must contain at least one operation")
        if any(not isinstance(op, str) or not op.strip() for op in self.operation_set):
            raise ValueError("operation_set entries must be non-empty text")

    @classmethod
    def from_dict(cls, value: Mapping[str, Any]) -> "Experience":
        if not isinstance(value, Mapping):
            raise ValueError("experience must be an object")
        unknown = set(value) - set(EXPERIENCE_FIELDS)
        kwargs = dict(value)
        if not kwargs.get("experience_id") and kwargs.get("operation_id"):
            kwargs["experience_id"] = str(kwargs["operation_id"])
        # Extraction jobs commonly retain case IDs, patch hashes and links.
        # They are useful provenance but are not part of the runtime schema.
        # Preserve them under provenance instead of rejecting an otherwise
        # valid record.
        if unknown:
            extras = {name: value[name] for name in sorted(unknown)}
            provenance = kwargs.get("provenance", {})
            if isinstance(provenance, Mapping):
                kwargs["provenance"] = dict(provenance, extraction=extras)
            else:
                kwargs["provenance"] = {"source": provenance, "extraction": extras}
            kwargs = {name: item for name, item in kwargs.items() if name in EXPERIENCE_FIELDS}
        for name in ("source_signals", "affected_roles", "operation_set",
                     "preconditions", "exceptions", "validation",
                     "required_before", "compatible_operations",
                     "conflicting_operations", "evidence_lines"):
            kwargs[name] = _sequence(kwargs.get(name))
        kwargs.setdefault("provenance", {})
        return cls(**kwargs)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    def fingerprint(self) -> str:
        """Stable identity used when records from several cases are merged."""
        key = {
            "abstraction_level": self.abstraction_level,
            "operation_set": sorted(set(self.operation_set)),
            "historical_commit": self.historical_commit,
            "action": " ".join(self.action.split()),
        }
        encoded = json.dumps(key, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
        return sha256(encoded.encode()).hexdigest()


@dataclass(frozen=True)
class SourceFact:
    """A source checker result and its positive repair suggestions."""

    source_fact: str
    applicable_operations: tuple[str, ...] = ()
    missing_operations_in_h0: tuple[str, ...] = ()
    repair_strategy: str = ""
    exceptions: tuple[Any, ...] = ()
    read_only_postcheck: Any = ""
    evidence_lines: tuple[Any, ...] = ()

    def __post_init__(self) -> None:
        if not isinstance(self.source_fact, str) or not self.source_fact.strip():
            raise ValueError("source_fact must not be empty")
        for name in ("applicable_operations", "missing_operations_in_h0",
                     "exceptions", "evidence_lines"):
            if not isinstance(getattr(self, name), tuple):
                raise ValueError(f"{name} must be normalized to a tuple")

    @classmethod
    def from_dict(cls, value: Mapping[str, Any]) -> "SourceFact":
        if not isinstance(value, Mapping):
            raise ValueError("source fact must be an object")
        allowed = {"source_fact", "applicable_operations", "missing_operations_in_h0",
                   "repair_strategy", "exceptions", "read_only_postcheck", "evidence_lines"}
        # Rule extraction may attach a frequency, rule ID, or provenance.  The
        # runtime fact schema keeps the semantic fields and safely ignores
        # those bookkeeping columns.
        kwargs = {name: item for name, item in value.items() if name in allowed}
        for name in ("applicable_operations", "missing_operations_in_h0",
                     "exceptions", "evidence_lines"):
            kwargs[name] = _sequence(kwargs.get(name))
        return cls(**kwargs)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

