"""Inspect source contracts shared with the earlier experiments.

Neither the selector nor the checks have access to reference fixes or scores.
"""
import re

from . import lifetime_evidence, locking_evidence, repair_lessons
from .guard_evidence import Source, Observation, observations
from dataclasses import replace
from .review_checks import inspect, report_anchors
from .precedents import CHANGES as CORE_CHANGES
from .refinement import digest

CHANGES = CORE_CHANGES + repair_lessons.CHANGES + lifetime_evidence.CHANGES + locking_evidence.CHANGES

def base_context(context, draft):
    # The service owns its context window. The project must not turn a long
    # witness into a KEEP decision by clipping it at a fixed character count.
    return context


def sections(src, draft):
    """Reconstruct each touched file from the preimage and verified H0 hunks."""
    for section in ('\n' + draft).split('\ndiff --git ')[1:]:
        dest = re.search(r'^\+\+\+ b/(\S+\.[ch])$', section, re.M)
        if not dest:
            continue
        path = dest[1]
        old = src.read(path)
        if not old:
            continue
        added, removed, lines = [], [], []
        cursor = 0
        for line in section[dest.end():].splitlines():
            if line.startswith('@@ '):
                pos, size = re.match(r'@@ -(\d+)(?:,(\d+))?', line).groups()
                start = int(pos) - int(size != '0')
                lines.extend(old[cursor:start])
                cursor = start
            elif line[:1] in (' ', '-'):
                if line.startswith('-'):
                    removed.append(line[1:])
                else:
                    lines.append(line[1:])
                cursor += 1
            elif line.startswith('+'):
                added.append(line[1:])
                lines.append(line[1:])
        lines.extend(old[cursor:])
        yield path, '\n'.join(added), '\n'.join(removed), '\n'.join(lines)


def clarify(fact, src, context, report):
    """Test the scope of an existing validation against its consumer contract."""
    detail = ''
    extra = ''
    if fact.relation == 'identity':
        extra = src.excerpt('include/linux/etherdevice.h', r'is_valid_ether_addr -', after=13)
        detail = ('For an actual peer, check the full validity contract even if one class '
                  'triggered the report. Preserve independent identity comparisons.')
    elif fact.relation == 'representation':
        for module in re.findall(r'\b(net/sched/em_\w+\.c):\d+', report):
            body = src.excerpt(module, r'\*\)\s*\w+->data;', before=4, after=2)
            decl = src.excerpt(module, r'\.datalen\s*=', before=2, after=2)
            if body and decl:
                extra = body + '\n' + decl
                break
        path = fact.witness.splitlines()[0]
        release = src.excerpt(path, r'kfree\(\(void \*\) \w+->data\);', before=5, after=1)
        serialize = src.excerpt(path, r'nla_put_nohdr\(.*->datalen, .*->data\);', before=6, after=1)
        if release and serialize:
            extra = '\n'.join(filter(None, (extra, release, serialize)))
            detail = ('Trace the type through serialization and release. Check the reason for '
                      'any edit against both consumers and include it with the final patch. ')
        detail += ('Consider a declared private struct which fits in one word. Does its size '
                  'make an inline integer a usable pointer? Enforce the shared representation '
                  'contract for all lengths. Keep the original scalar admission interval. '
                  'A minimum byte count permits longer payloads. Preserve the original callback '
                  'order, scalar read and length bookkeeping on those paths.')
    elif fact.relation == 'range':
        detail = ('Once the independent bound is enforced, verify whether the draft changed '
                  'which valid modes are compatible. Restore the original compatibility rule '
                  'unless independent evidence calls for changing it.')
    elif fact.relation == 'scale' and 'encoded exponent' in fact.question:
        path = fact.witness.splitlines()[0]
        extra = src.excerpt(path, r'cluster_size\s*= .* \*', before=2, after=13)
        detail = ('Compute the greatest possible exponent from the maximum documented size '
                  'divided by the minimum unit. Check before conversion and multiplication. '
                  'A power-of-two check alone cannot enforce that maximum.')
    elif fact.relation == 'lookup_exit':
        detail = ('The scope is the reference contract across these callers, including '
                  'directly evidenced parallel error exits even if only one was reported.')
    if detail:
        return replace(fact, question=fact.question+' '+detail,
                       witness=(fact.witness+'\n'+extra).rstrip())
    return fact


def checks(ws, context, draft, report):
    src = Source(ws)
    yield from report_anchors(src, report)
    for fact in observations(ws, context, report):
        yield clarify(fact, src, context, report)
        if fact.relation == 'presence':
            for path, added, _, applied in sections(src, draft):
                if 'dev_is_pci(' in added and 'nla_put_' in applied:
                    peer = src.excerpt(path, r'if \(!rdma_is_port_valid\(', before=4, after=6)
                    if peer:
                        yield Observation('optional_group', 'Compare the adjacent optional group. '
                                          'What distinguishes no provider from a provider reporting '
                                          'zero? Avoid fabricating a group of attributes when the '
                                          'provider is absent. Preserve the other device properties.', peer)
        if fact.selector:
            path, symbol = fact.selector
            peer = src.excerpt(path, rf'==\s*{symbol}\b', before=5, after=7)
            if peer:
                yield Observation('aggregate', 'Does the original comparison implement an aggregate '
                                  'request distinct from a single policy? Check mixed requests at both inputs before dispatch, preserving valid exact choices.', peer)
    for args in sections(src, draft):
        yield from inspect(src, *args, report)
        for fact in lifetime_evidence.inspect(src, *args, report):
            yield clarify(fact, src, context, report)
        yield from locking_evidence.inspect(src, *args, report)


def advise(ws, report, context, draft, mode):
    """Replay the runtime planner for offline coverage reports."""
    import json
    from .refinement import _plan

    plan, trace = _plan(ws, mode, context, draft, report)
    prompt = plan.prompt() if plan.operations else ""
    trace.update(ranking=trace["candidates"],
                 source_sha256=digest(json.dumps(plan.source_facts, ensure_ascii=False)))
    return prompt, trace
