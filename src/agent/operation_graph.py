"""Dependency, compatibility and conflict relations between operations."""
from __future__ import annotations

from collections import defaultdict, deque
from typing import Any, Iterable, Mapping

from .experience_schema import Experience


class OperationGraph:
    def __init__(self) -> None:
        self.nodes: set[str] = set()
        self._requires: dict[str, set[str]] = defaultdict(set)
        self._compatible: dict[str, set[str]] = defaultdict(set)
        self._conflicts: dict[str, set[str]] = defaultdict(set)

    def add(self, operation: str) -> None:
        if not isinstance(operation, str) or not operation.strip():
            raise ValueError("operation must be non-empty text")
        self.nodes.add(operation)

    def add_dependency(self, operation: str, required_before: str) -> None:
        self.add(operation)
        self.add(required_before)
        self._requires[operation].add(required_before)

    def add_compatibility(self, left: str, right: str) -> None:
        self.add(left)
        self.add(right)
        self._compatible[left].add(right)
        self._compatible[right].add(left)

    def add_conflict(self, left: str, right: str) -> None:
        self.add(left)
        self.add(right)
        self._conflicts[left].add(right)
        self._conflicts[right].add(left)

    def add_experience(self, experience: Experience | Mapping[str, Any]) -> None:
        item = experience if isinstance(experience, Experience) else Experience.from_dict(experience)
        for operation in item.operation_set:
            self.add(operation)
            for required in item.required_before:
                self.add_dependency(operation, required)
            for other in item.compatible_operations:
                self.add_compatibility(operation, other)
            for other in item.conflicting_operations:
                self.add_conflict(operation, other)

    def dependencies(self, operation: str) -> frozenset[str]:
        return frozenset(self._requires.get(operation, ()))

    def conflicts(self, operation: str) -> frozenset[str]:
        return frozenset(self._conflicts.get(operation, ()))

    def are_compatible(self, left: str, right: str) -> bool:
        return right in self._compatible.get(left, ()) and right not in self._conflicts.get(left, ())

    def topological_order(self, operations: Iterable[str], *, covered: Iterable[str] = ()) -> list[str]:
        satisfied = set(covered)
        selected = set(operations) - satisfied
        pending = list(selected)
        while pending:
            operation = pending.pop()
            for peer in self.dependencies(operation) - selected - satisfied:
                selected.add(peer)
                pending.append(peer)
        indegree = {operation: 0 for operation in selected}
        after: dict[str, set[str]] = defaultdict(set)
        for operation in selected:
            for required in self._requires.get(operation, ()):
                if required not in selected:
                    continue
                indegree[operation] += 1
                after[required].add(operation)
        queue = deque(sorted(x for x, degree in indegree.items() if degree == 0))
        result: list[str] = []
        while queue:
            current = queue.popleft()
            result.append(current)
            for dependent in sorted(after.get(current, ())):
                indegree[dependent] -= 1
                if indegree[dependent] == 0:
                    queue.append(dependent)
        if len(result) != len(selected):
            raise ValueError("operation dependency cycle")
        return result

    def check_conflicts(self, operations: Iterable[str]) -> list[tuple[str, str]]:
        selected = set(operations)
        return sorted((left, right) for left in selected for right in self._conflicts.get(left, ())
                      if right in selected and left < right)

    def select_all(self, operations: Iterable[str], *, h0_operations: Iterable[str] = ()) -> tuple[list[str], list[dict[str, Any]]]:
        """Select every non-conflicting operation and return exclusions as trace."""
        h0 = set(h0_operations)
        requested = set(operations)
        selected: list[str] = []
        trace = [dict(operation_id=op, selected=False, reason="covered by H0")
                 for op in sorted(requested & h0)]
        for operation in self.topological_order(requested, covered=h0):
            missing = sorted(self.dependencies(operation) - h0 - set(selected))
            if missing:
                trace.append(dict(operation_id=operation, selected=False,
                                  reason="blocked prerequisite " + ", ".join(missing)))
                continue
            conflict = sorted(set(selected) & set(self._conflicts.get(operation, ())))
            if conflict:
                trace.append(dict(operation_id=operation, selected=False,
                                  reason="conflicts with " + ", ".join(conflict)))
                continue
            selected.append(operation)
            trace.append(dict(operation_id=operation, selected=True, reason="complementary"))
        return selected, trace

    def to_dict(self) -> dict[str, Any]:
        return {
            "dependency_graph": {key: sorted(value) for key, value in sorted(self._requires.items()) if value},
            "compatibility_graph": {key: sorted(value) for key, value in sorted(self._compatible.items()) if value},
            "conflict_graph": {key: sorted(value) for key, value in sorted(self._conflicts.items()) if value},
        }

    @classmethod
    def from_dict(cls, value: Mapping[str, Any]) -> "OperationGraph":
        graph = cls()
        for operation, required in value.get("dependency_graph", {}).items():
            for item in required:
                graph.add_dependency(operation, item)
        for operation, peers in value.get("compatibility_graph", {}).items():
            for peer in peers:
                graph.add_compatibility(operation, peer)
        for operation, peers in value.get("conflict_graph", {}).items():
            for peer in peers:
                graph.add_conflict(operation, peer)
        return graph

