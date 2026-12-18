"""Read-only postcheck of whether planned operations appear in a final tree."""
from __future__ import annotations

import re
from typing import Any, Mapping

from .contract_checks import site_status


def _text_tree(source: Any) -> str:
    if isinstance(source, Mapping):
        return "\n".join(f"{path}\n{text}" for path, text in sorted(source.items()))
    return str(source or "")


def _patterns(operation: Mapping[str, Any]) -> list[tuple[str, str | None]]:
    check = operation.get("read_only_postcheck")
    values: list[Any] = []
    if isinstance(check, Mapping):
        raw = check.get("patterns", check.get("pattern", ()))
        values = list(raw) if isinstance(raw, (list, tuple)) else [raw]
    elif isinstance(check, (list, tuple)):
        values = list(check)
    elif isinstance(check, str) and check.strip():
        values = [check]
    result: list[tuple[str, str | None]] = []
    for value in values:
        if isinstance(value, Mapping):
            result.append((str(value.get("pattern", "")), value.get("file")))
        elif value:
            text = str(value).strip()
            # Natural-language postchecks from offline extraction describe a
            # review task and cannot prove implementation presence.  Keep
            # those as unconfirmed rather than reporting a false missing edit.
            if re.match(
                    r"^(?:check|inspect|verify|ensure|confirm|review)\b", text,
                    re.IGNORECASE):
                continue
            result.append((text.removeprefix("regex:").removeprefix("literal:"), None))
    return [(pattern, path) for pattern, path in result if pattern]


def audit(plan: Any, final_source: Any, *, final_diff: str = "") -> dict[str, Any]:
    """Return one status for each operation without invoking a model or editing files."""
    operations = plan.operations if hasattr(plan, "operations") else plan.get("operations", [])
    tree = _text_tree(final_source)
    if final_diff:
        tree += "\n" + final_diff
    records: list[dict[str, Any]] = []
    for raw in operations:
        operation = raw.to_dict() if hasattr(raw, "to_dict") else dict(raw)
        operation_id = str(operation.get("operation_id", ""))
        patterns = _patterns(operation)
        check = operation.get("read_only_postcheck")
        sites = check.get("sites", []) if isinstance(check, Mapping) else []
        site_results = []
        if sites:
            for site in sites:
                source = final_source.get(site["file"]) if isinstance(final_source, Mapping) else None
                result = site_status(source, site) if source is not None else None
                site_results.append(dict(file=site["file"], function=site["function"], present=result))
            results = [s["present"] for s in site_results]
            status = "missing" if False in results else "unconfirmed" if None in results else "confirmed"
        elif patterns:
            matches = []
            for pattern, path in patterns:
                haystack = tree
                if path and isinstance(final_source, Mapping):
                    haystack = str(final_source.get(path, ""))
                try:
                    found = bool(re.search(pattern, haystack, re.MULTILINE))
                except re.error:
                    found = pattern in haystack
                matches.append(found)
            status = "confirmed" if all(matches) else "missing"
        else:
            status = "unconfirmed"
        records.append(dict(operation_id=operation_id, status=status, sites=site_results,
                            matched=status == "confirmed", patterns=[p for p, _ in patterns]))
    counts = {name: sum(row["status"] == name for row in records)
              for name in ("confirmed", "missing", "unconfirmed")}
    return dict(operations=records, **counts,
                total=len(records), implementation_rate=(counts["confirmed"] / len(records)
                                                         if records else 1.0))


def audit_operations(plan: Any, final_source: Any, *, final_diff: str = "") -> dict[str, Any]:
    return audit(plan, final_source, final_diff=final_diff)

