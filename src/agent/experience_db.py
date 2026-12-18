"""Loading, validation and deterministic merging of repair experiences."""
from __future__ import annotations

from dataclasses import replace
import json
from pathlib import Path
from typing import Any, Iterable, Iterator, Mapping

from .experience_schema import Experience


class ExperienceDB:
    """Small on-disk-friendly database for L1/L2 records.

    It intentionally has no global result or history-count limit.  Runtime
    selection is responsible for checking applicability and conflicts.
    """

    def __init__(self, experiences: Iterable[Experience | Mapping[str, Any]] = (), *,
                 version: str = "exp100-v1") -> None:
        self.version = version
        self._records: dict[str, Experience] = {}
        for record in experiences:
            self.add(record)

    def __iter__(self) -> Iterator[Experience]:
        return iter(self._records.values())

    def __len__(self) -> int:
        return len(self._records)

    def add(self, record: Experience | Mapping[str, Any]) -> Experience:
        item = record if isinstance(record, Experience) else Experience.from_dict(record)
        old = self._records.get(item.experience_id)
        if old is None:
            self._records[item.experience_id] = item
            return item
        if old.fingerprint() != item.fingerprint():
            raise ValueError(f"duplicate experience_id with different content: {item.experience_id}")
        self._records[item.experience_id] = self._merge(old, item)
        return self._records[item.experience_id]

    def merge_duplicates(self) -> None:
        """Merge records with the same operation and historical evidence."""
        merged: dict[str, Experience] = {}
        by_fingerprint: dict[str, Experience] = {}
        for item in self._records.values():
            prior = by_fingerprint.get(item.fingerprint())
            if prior is None:
                by_fingerprint[item.fingerprint()] = item
                merged[item.experience_id] = item
                continue
            combined = self._merge(prior, item)
            merged.pop(prior.experience_id, None)
            merged[combined.experience_id] = combined
            by_fingerprint[item.fingerprint()] = combined
        self._records = merged

    @staticmethod
    def _merge(left: Experience, right: Experience) -> Experience:
        def union(name: str) -> tuple[Any, ...]:
            values = list(getattr(left, name)) + list(getattr(right, name))
            result: list[Any] = []
            for value in values:
                if value not in result:
                    result.append(value)
            return tuple(result)

        provenance: Any
        if left.provenance == right.provenance:
            provenance = left.provenance
        elif isinstance(left.provenance, list):
            provenance = left.provenance + [right.provenance]
        else:
            provenance = [left.provenance, right.provenance]
        return replace(
            left,
            source_signals=union("source_signals"), affected_roles=union("affected_roles"),
            preconditions=union("preconditions"), exceptions=union("exceptions"),
            validation=union("validation"), required_before=union("required_before"),
            compatible_operations=union("compatible_operations"),
            conflicting_operations=union("conflicting_operations"),
            evidence_lines=union("evidence_lines"), provenance=provenance,
        )

    def by_level(self, level: str) -> list[Experience]:
        if level not in {"L1", "L2"}:
            raise ValueError("level must be L1 or L2")
        return [x for x in self if x.abstraction_level == level]

    def get(self, experience_id: str) -> Experience | None:
        return self._records.get(experience_id)

    def to_dict(self) -> dict[str, Any]:
        return {"version": self.version, "experiences": [x.to_dict() for x in self]}

    def save(self, path: str | Path) -> None:
        destination = Path(path)
        destination.parent.mkdir(parents=True, exist_ok=True)
        destination.write_text(json.dumps(self.to_dict(), ensure_ascii=False, indent=2) + "\n")

    @classmethod
    def load(cls, path: str | Path) -> "ExperienceDB":
        source = Path(path)
        if source.is_dir():
            records: list[Mapping[str, Any]] = []
            for child in sorted(source.rglob("*.json")):
                records.extend(cls._decode(child.read_text(), child))
            return cls(records)
        return cls(cls._decode(source.read_text(), source))

    @staticmethod
    def _decode(text: str, source: Path) -> list[Mapping[str, Any]]:
        try:
            data = json.loads(text)
        except json.JSONDecodeError as exc:
            # JSONL is convenient for large offline extraction runs.
            rows = []
            for number, line in enumerate(text.splitlines(), 1):
                if not line.strip():
                    continue
                try:
                    rows.append(json.loads(line))
                except json.JSONDecodeError as line_error:
                    raise ValueError(f"{source}:{number}: invalid experience JSON") from line_error
            return rows
        if isinstance(data, Mapping):
            rows = data.get("experiences", data.get("records"))
            if rows is None:
                rows = [data]
        elif isinstance(data, list):
            rows = data
        else:
            raise ValueError(f"{source}: expected an object or list")
        if not isinstance(rows, list) or any(not isinstance(row, Mapping) for row in rows):
            raise ValueError(f"{source}: experiences must be a list of objects")
        return rows

