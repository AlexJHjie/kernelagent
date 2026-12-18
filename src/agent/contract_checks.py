"""Check the applied draft against local, versioned Linux source contracts.

Rules describe an operation family. Each site needs a separate original
witness. The optional postcondition is checked on the applied draft and again
on the exported worktree. Reference fixes, case identifiers, and review
records are not inputs to these checks.
"""
from __future__ import annotations

from dataclasses import dataclass
import re

from .composition import sections
from .experience_schema import SourceFact
from .guard_evidence import Source


@dataclass(frozen=True)
class Site:
    path: str
    function: str
    source_pattern: str
    post_pattern: str = ""


@dataclass(frozen=True)
class Rule:
    role: str
    anchor: str
    sites: tuple[Site, ...]
    strategy: str
    exception: str
    changed: str = ""
    exclude: str = ""
    requires: str = ""


def body(text, symbol):
    """Return a Linux C function and its line offset, excluding declarations."""
    if not symbol:
        return text, 0
    # Linux function definitions open and close with braces in column one.
    # A prototype or a call inside a different definition does not qualify.
    pattern = (r"^(?=[^\s;{}#])[^;{}\n]*?\b" + re.escape(symbol)
               + r"\s*\([^;{}]*?\)[^;{}]*?\{(?:[^\n]*)\n")
    m = re.search(pattern, text, re.M)
    if not m:
        return "", 0
    end = re.compile(r"^\}", re.M).search(text, m.end())
    if not end:
        return "", 0
    return text[m.start():end.end()], text.count("\n", 0, m.start())


def site_status(source, check):
    text, _ = body(source, check.get("function", ""))
    if not text:
        return None
    return bool(re.search(check["pattern"], text, re.M))


def inspect_sites(rule, original, applied):
    witnesses, predicates, missing, locations = [], [], [], []
    for site in rule.sites:
        old = "\n".join(original.read(site.path))
        target, offset = body(old, site.function)
        if not target:
            return
        matches = list(re.finditer(site.source_pattern, target, re.M))
        if not matches:
            return
        excerpt = target.splitlines()
        positions = set()
        for m in matches:
            line = target.count("\n", 0, m.start())
            end = target.count("\n", 0, m.end())
            positions.update(range(max(0, line-2), min(len(excerpt), end+3)))
        if not positions:
            return
        witnesses.append(site.path)
        witnesses.extend(f"{offset+i+1} {excerpt[i]}" for i in sorted(positions))
        where = site.path + (" / " + site.function if site.function else "")
        locations.append(where)
        if site.post_pattern:
            predicate = dict(file=site.path, function=site.function, pattern=site.post_pattern)
            predicates.append(predicate)
            satisfied = site_status(applied.get(site.path, old), predicate)
            if satisfied is not True:
                missing.append(where)
    if predicates and not missing:
        return
    scope = ", ".join(dict.fromkeys(missing or locations))
    return SourceFact(
        source_fact=f"[{rule.role}] Check the applied contract at {scope}.",
        applicable_operations=(rule.role,), missing_operations_in_h0=(rule.role,),
        repair_strategy=rule.strategy, exceptions=(rule.exception,),
        read_only_postcheck={"sites": predicates, "scope": list(dict.fromkeys(locations))},
        evidence_lines=tuple(witnesses),
    )


def checks(ws, draft, report, rules=None):
    if rules is None:
        from .network_checks import RULES as networking
        from .storage_checks import RULES as storage
        rules = (*networking, *storage)
    original = Source(ws)
    changes = list(sections(original, draft))
    applied = {path: text for path, _, _, text in changes}
    added = "\n".join(a for _, a, _, _ in changes)
    edits = "\n".join(a+"\n"+r for _, a, r, _ in changes)
    context = draft + "\n" + report.split("=== repro.syz ===", 1)[0]
    for rule in rules:
        if (not re.search(rule.anchor, context, re.M)
                or rule.requires and not re.search(rule.requires, context, re.M)
                or rule.changed and not re.search(rule.changed, edits, re.M)
                or rule.exclude and re.search(rule.exclude, added, re.M)):
            continue
        fact = inspect_sites(rule, original, applied)
        if fact is not None:
            yield fact
