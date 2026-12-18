"""Offline four-arm comparison from frozen trial IDs and per-case receipts.

Run from the project root with manifest.json and an output directory. The
optional pilot_runs map preserves the initial trial after a version change.
Only --pilot reads these IDs. A missing final result is never backfilled.
"""
import argparse
import csv
import json
import re
from collections import Counter
from datetime import datetime
from pathlib import Path
from statistics import mean

from .. import legacy
from ..review_cache import effective
from .diagnostics import strict
from .paired_revision import FIELDS, archive, cell, read
from .sota import METRICS, MISSING, parse, table, write

ARMS = ('A', 'B', 'C', 'D')
C2 = 'r1_guard_c2'
STRATEGIES = {'combo': 'Combined', 'single': 'Single', 'source': 'Source only', 'keep': 'Keep draft', 'unknown': 'No decision record'}
MEASURES = ('average', 'Repair completeness', 'Regression safety')
USAGE = ('requests', 'tokens', 'wait_seconds', 'seconds', 'generation_cost',
         'review_requests', 'review_tokens', 'review_wait_seconds', 'review_seconds', 'review_cost')
COLUMNS = ('phase', 'case_id', 'arm', 'pilot', *FIELDS,
           'target_commit', 'model', 'reasoning_effort', 'prompt_sha256', 'mode',
           'strategy', 'reason', 'observations', 'source_sha256', 'changed',
           'atomic_operations', 'selected_experiences', 'dependency_order', 'conflicts',
           'operation_audit', 'model_tool_calls', 'tool_errors', 'fallback_reason',
           'outcome', 'wait_seconds', 'generation_cost', 'review_attempts', 'review_cache_hits',
           'review_requests', 'review_tokens', 'review_wait_seconds', 'review_cost',
           'patch_path', 'result_path', 'refinement_path', 'review_path', 'trajectory_path')


def selections(plan, pilot=False):
    # The route-1 driver was originally frozen for exp30.  Keep accepting
    # that manifest while allowing the exp60 manifest to use its explicit
    # ``new60`` field.  Infer the sample name once so the rest of the
    # reporting code can preserve the phase label in its outputs.
    sample_fields = [field for field in ('new60', 'new30') if field in plan]
    if len(sample_fields) != 1:
        raise ValueError('manifest must contain exactly one new30 or new60 sample')
    sample = sample_fields[0]
    sample_size = 60 if sample == 'new60' else 30
    for field, size in [(sample, sample_size), ('pilot', 6), ('regression', 10)]:
        ids = plan.get(field)
        if (not isinstance(ids, list) or len(ids) != size or
                any(not isinstance(k, str) or not re.fullmatch('[a-f0-9]{40}', k) for k in ids)
                or len(set(ids)) != size):
            raise ValueError(f'{field} must contain {size} unique full case IDs')
    if set(plan['regression']) & set(plan[sample]) or not set(plan['pilot']) <= set(plan[sample]):
        raise ValueError(f'expected disjoint {sample} and regression IDs, with pilot inside {sample}')

    owners = {'batch': 'H0', C2: 'C2'}

    def check(arm, name):
        if (not isinstance(name, str) or not re.fullmatch('[a-zA-Z0-9][a-zA-Z0-9_.-]*', name)
                or owners.setdefault(name, arm) != arm):
            raise ValueError('use a separate, valid experiment ID for each arm')

    for field in ('runs', 'pilot_runs'):
        if field == 'pilot_runs' and field not in plan:
            continue
        runs = plan.get(field)
        if not isinstance(runs, dict) or set(runs) != set(ARMS):
            raise ValueError(f'{field} must map A/B/C/D to experiment IDs')
        for arm, name in runs.items():
            check(arm, name)
    regression = plan.get('regression_run', plan['runs']['D'])
    check('D', regression)
    runs = plan.get('pilot_runs', plan['runs']) if pilot else plan['runs']
    phase = 'pilot' if pilot else sample
    selected = {phase: (plan[phase], {'H0': 'batch', **{a: runs[a] for a in ARMS}})}
    if not pilot:
        selected['regression'] = (plan['regression'], {'H0': 'batch', 'C2': C2, 'D': regression})
    return selected


def waiting(path, requests, attempts=None):
    """Sum request→response/error intervals. Never impute missing times."""
    if requests == 0:
        return 0
    if requests is None or not path.exists():
        return None
    start, count, seconds = None, 0, 0.
    with path.open(encoding='utf8') as log:
        for line in log:
            if not line.endswith('\n'):  # concurrent writer
                break
            item = json.loads(line)
            if attempts is not None and item.get('attempt') not in attempts:
                continue
            if item['event'] == 'request':
                if start is not None:
                    return None
                start = datetime.fromisoformat(item['time'])
            elif item['event'] in ('response', 'request_error'):
                if start is None:
                    return None
                elapsed = (datetime.fromisoformat(item['time']) - start).total_seconds()
                if elapsed < 0:
                    return None
                seconds += elapsed
                count += 1
                start = None
    return round(seconds, 6) if start is None and count == requests else None


def total(values):
    values = list(values)
    return None if None in values else sum(values)


def enrich(row, project, key, lock):
    folder = project / 'experiments' / row['experiment'] / 'cases' / key
    data = read(folder / 'result.json')
    ref = data.get('refinement', {})
    history = ref.get('history', {})
    paths = sorted(folder.glob('review-*.json'))
    attempts = [read(path) for path in paths]
    if paths:
        last = attempts[-1]
        if (last.get('success') and not last.get('cache_hit') and lock.get('response')
                and effective(last.get('raw') or {}) != lock['response']):
            raise ValueError(f'P0 response mismatch in {folder}')
        row['review_path'] = str(paths[-1].relative_to(project))
    for field, name in [('patch_path', 'candidate.patch'), ('result_path', 'result.json'),
                        ('refinement_path', 'refinement.json'), ('trajectory_path', 'trajectory.jsonl')]:
        if (folder / name).exists():
            row[field] = str((folder / name).relative_to(project))
    for field in ('target_commit', 'model', 'reasoning_effort', 'prompt_sha256'):
        row[field] = data.get(field)
    row.update(mode=ref.get('mode'), strategy=history.get('strategy'), reason=history.get('reason'),
               observations=' | '.join(history.get('observations', [])),
               source_sha256=ref.get('source_evidence_sha256', history.get('source_sha256')),
               atomic_operations=' '.join(ref.get('atomic_operations', [])),
               selected_experiences=' '.join(ref.get('selected_experiences', [])),
               dependency_order=' '.join(ref.get('dependency_order', [])),
               conflicts=json.dumps(ref.get('conflicts', []), ensure_ascii=False),
               operation_audit=json.dumps(ref.get('operation_audit', {}), ensure_ascii=False),
               model_tool_calls=ref.get('model_tool_calls', data.get('tool_calls', 0)),
               tool_errors=ref.get('tool_errors', data.get('tool_errors', 0)),
               fallback_reason=history.get('fallback'),
               generation_cost=data['usage'].get('cost'), review_attempts=len(attempts),
               review_cache_hits=sum(bool(a.get('cache_hit')) for a in attempts),
               wait_seconds=waiting(folder / 'trajectory.jsonl', row['requests']))
    for field, value in [('requests', 'requests'), ('tokens', 'total'), ('cost', 'cost')]:
        row['review_' + field] = total(a.get('usage', {}).get(value) for a in attempts)
    row['review_wait_seconds'] = waiting(folder / 'review.jsonl', row['review_requests'],
                                         {int(p.stem.split('-')[1]) for p in paths})


def validate(key, rows):
    # Earlier C2 may use a different editor and context. It is a frozen comparator.
    revisions = {a: rows[a] for a in ARMS if a in rows and rows[a].get('patch_sha256')}
    for field in ('model', 'reasoning_effort', 'common_evidence_sha256', 'source_sha256'):
        values = {r[field] for a, r in revisions.items() if a != 'A' or field != 'source_sha256'}
        if len(values) > 1:
            raise ValueError(f'{field} differs for {key}')
    for arm, row in revisions.items():
        selected = row['selected'].split()
        strategy = row['strategy']
        # C is the single-history control. D receives every program-confirmed
        # compatible experience, so it has no project-level count cap.
        cap = {'A': 0, 'B': 0, 'C': 1, 'D': None}[arm]
        if ((cap is not None and len(selected) > cap)
                or len(set(selected)) != len(selected)
                or (strategy and strategy not in ('combo', 'single', 'source', 'keep'))
                or (strategy == 'combo' and len(selected) < 2)
                or (strategy == 'single' and len(selected) != 1)
                or (strategy in ('source', 'keep') and selected)):
            raise ValueError(f'inconsistent history selection for {key} {arm}')
    if ('C' in revisions and 'D' in revisions and
            revisions['C']['selected'].split() != revisions['D']['selected'].split()[:1]):
        raise ValueError(f'C and D start with different sources for {key}')


def outcome(row, base):
    if not row.get('patch_sha256'):
        return row['status']
    if row['changed']:
        if 'average' not in row or 'average' not in base:
            return 'Changed, score pending'
        return 'Changed and improved' if row['average'] > base['average'] else 'Changed without gain'
    return {'apply_failed': 'Edit failed', 'keep': 'Model kept draft', 'abstain': 'Policy kept draft',
            'empty_edit': 'Reverted full deletion', 'invalid_edit': 'Reverted malformed edit',
            'applied': 'Identical after edit'}.get(row['revision_status'], 'Unchanged')


def case(project, key, runs, codex, lock):
    rows, identical = {}, {}
    for arm, name in runs.items():
        draft = rows.get('H0', {}).get('patch_sha256')
        row = archive(project / 'experiments', name, key, draft, lock['request_profile']['prompt_sha256'])
        if row.get('status') != MISSING:
            enrich(row, project, key, lock)
        if 'average' in row:
            source = identical.setdefault(row['patch_sha256'], row)
            row.update(score_source=source['experiment'], average=source['average'],
                       **{m: source[m] for m in METRICS})
        if arm != 'H0':
            if row.get('patch_sha256'):
                row['changed'] = row['patch_sha256'] != draft
            row['outcome'] = outcome(row, rows['H0'])
        rows[arm] = row
    validate(key, rows)
    state, scores = parse(codex.get(key, '-'))
    external = dict(experiment='codex_experiment', status=state, **dict(zip(METRICS, scores)))
    if None not in scores:
        external.update(average=mean(scores), score_source='total_cases.csv')
    rows['Codex'] = external
    for row in rows.values():
        if 'average' in row:
            row['strict'] = strict(row)
            row['status'] = 'Strict pass' if row['strict'] else 'Fail'
    return rows


def metrics(rows):
    valid = [r for r in rows if 'strict' in r]
    return dict(valid=len(valid), strict=sum(r['strict'] for r in valid),
                **{m: mean(r[m] for r in valid) if valid else None for m in MEASURES})


def contrast(cases, left, right):
    matched = [(r[left], r[right]) for r in cases.values() if 'strict' in r[left] and 'strict' in r[right]]
    before, after = (metrics([pair[i] for pair in matched]) for i in (0, 1))
    gains = sum(not a['strict'] and b['strict'] for a, b in matched)
    losses = sum(a['strict'] and not b['strict'] for a, b in matched)
    return dict(total=len(cases), pairs=len(matched), before=before, after=after, gains=gains, losses=losses,
                net=gains-losses, crossed=sum(a['Repair completeness'] < 8 <= b['Repair completeness'] for a, b in matched),
                dropped=sum(b['Repair completeness'] < 8 <= a['Repair completeness'] for a, b in matched),
                delta={m: after[m] - before[m] if matched else None for m in MEASURES})


def consumption(rows):
    actual = [r for r in rows if r.get('result_path')]
    return dict(records=len(actual), review_attempts=sum(r['review_attempts'] for r in actual),
                cache_hits=sum(r['review_cache_hits'] for r in actual),
                **{field: total(r.get(field) for r in actual) if actual else None for field in USAGE})


def summarize(phase, cases, runs):
    regression = phase == 'regression'
    summary = dict(total=len(cases), runs=runs, arms={}, usage={}, strategies={}, outcomes={})
    for arm in (*runs, 'Codex'):
        rows = [r[arm] for r in cases.values()]
        summary['arms'][arm] = dict(metrics(rows), status=Counter(r['status'] for r in rows))
        if arm in ARMS:
            summary['usage'][arm] = consumption(rows)
            summary['outcomes'][arm] = Counter(r['outcome'] for r in rows)
    pairs = [('C2', 'D')] if regression else [('H0', 'A'), ('A', 'B'), ('B', 'C'), ('C', 'D'), ('A', 'D')]
    pairs += [('H0', 'D'), ('Codex', 'D')]
    summary['paired'] = {b + '-' + a: contrast(cases, a, b) for a, b in pairs}
    if regression:
        passed = {k: r['D'].get('strict') for k, r in cases.items() if r['C2'].get('strict')}
        summary['retention'] = dict(previous=len(passed), retained=sum(v is True for v in passed.values()),
                                    lost=sum(v is False for v in passed.values()),
                                    missing=sum(v is None for v in passed.values()))
        summary['previously_failed'] = [k for k, r in cases.items() if r['C2'].get('strict') is False]
    else:
        complete = {k: r for k, r in cases.items() if all('strict' in r[a] for a in runs)}
        summary['complete_ids'] = list(complete)
        summary['complete_pairs'] = {b + '-' + a: contrast(complete, a, b) for a, b in pairs if a != 'Codex'}
    for key in STRATEGIES:
        subset = {k: r for k, r in cases.items() if (r['D'].get('strategy') or 'unknown') == key}
        previous = 'C2' if regression else 'C'
        summary['strategies'][key] = dict(total=len(subset), changed=sum(bool(r['D'].get('changed'))
                                                                          for r in subset.values()),
                                           **{'D-H0': contrast(subset, 'H0', 'D'),
                                              'D-' + previous: contrast(subset, previous, 'D')})
    return summary


def number(value):
    return '—' if value is None else f'{value:.2f}' if isinstance(value, float) else value


def pair_table(pairs):
    rows = []
    for label, item in pairs.items():
        left, right = item['before'], item['after']
        row = [label, f"{item['pairs']}/{item['total']}"]
        if item['pairs']:
            row += [f"{left['strict']} → {right['strict']}",
                    f"{item['gains']} / {item['losses']} / {item['net']:+d}",
                    f"{item['crossed']} / {item['dropped']}"]
            row += [f"{left[m]:.2f} → {right[m]:.2f} ({item['delta'][m]:+.2f})" for m in MEASURES]
        else:
            row += ['—'] * 6
        rows.append(row)
    return table(['Comparison', 'Pairs', 'Strict pass', 'Gains / losses / net', 'Completeness crossings, up / down',
                  'Mean', 'Completeness', 'Regression safety'], rows)


def section(phase, cases, stats):
    title = {'pilot': 'Six-case pilot', 'regression': 'Original 10 regression cases'}.get(
        phase, f'{len(cases)} new cases')
    lines = ['## ' + title, '',
             table(['Arm', 'Scored', 'Strict pass', 'Mean', 'Completeness', 'Regression safety'],
                   [[arm, f"{s['valid']}/{len(cases)}", s['strict'] if s['valid'] else '—',
                     *(number(s[m]) for m in MEASURES)] for arm, s in stats['arms'].items()]), '',
             pair_table(stats['paired']), '']
    if phase == 'regression':
        old = stats['retention']
        lines += [f"Of {old['previous']} prior passes, D retained {old['retained']}, lost {old['lost']} "
                  f"and had {old['missing']} missing scores.", '']
        for key in stats['previously_failed']:
            rows = cases[key]
            lines.append(f"- Failed last round {key[:10]} · C2 {cell(rows['C2'])} → D {cell(rows['D'])}")
        lines.append('')
    else:
        count = len(stats['complete_ids'])
        lines += [f'H0 and all four arms have complete scores for {count}/{len(cases)} cases.', '']
        if 0 < count < len(cases):
            lines += ['The following comparison includes only shared cases.', '', pair_table(stats['complete_pairs']), '']
    previous = 'C2' if phase == 'regression' else 'C'
    groups = stats['strategies']
    lines += ['### Evidence provided to D', '',
              table(['Evidence', 'Cases', 'Drafts changed', 'Pairs vs H0', 'Net vs H0', f'Pairs vs {previous}',
                     f'Net vs {previous}', f'Mean delta vs {previous}'],
                    [[STRATEGIES[k], s['total'], s['changed'], h['pairs'], h['net'] if h['pairs'] else '—',
                      p['pairs'], p['net'] if p['pairs'] else '—', number(p['delta']['average'])]
                     for k, s in groups.items()
                     for h, p in [(s['D-H0'], s['D-' + previous])]]), '']
    if phase != 'regression':
        combined = groups['combo']['D-C']
        lines += [f"Both C and D have scores on {combined['pairs']} cases where D received combined history. "
                  "The overall D-C comparison also includes fallback cases.", '']
        if combined['pairs']:
            lines += [pair_table({'Combined only D-C': combined}), '']
    labels = list(dict.fromkeys(v for counter in stats['outcomes'].values() for v in counter))
    lines += ['### Revision outcomes and usage', '',
              table(['Arm', *labels], [[a, *(c.get(k, 0) for k in labels)] for a, c in stats['outcomes'].items()]), '',
              table(['Arm', 'Recorded', 'Revision requests', 'Revision tokens', 'Revision wait (s)', 'Revision time (s)', 'Revision cost', 'Review requests',
                     'Review tokens', 'Review wait (s)', 'Review time (s)', 'Review cost', 'Hits / reviews'],
                    [[arm, s['records'], *(number(s[k]) for k in USAGE), f"{s['cache_hits']} / {s['review_attempts']}"]
                     for arm, s in stats['usage'].items()]), '', '### Individual scores', '']
    arms = stats['arms']
    lines += [table(['Case', *arms, 'D evidence', 'D outcome'],
                    [[key[:10], *(cell(r[arm]) for arm in arms), STRATEGIES[r['D'].get('strategy') or 'unknown'],
                      r['D']['outcome']] for key, r in cases.items()]), '']
    return lines


def report(plan, out, project=Path('.'), pilot=False):
    phases = selections(plan, pilot)
    frozen = project / 'analysis/route1/manifest.json'
    if frozen.exists() and set(read(frozen)['round2']) != set(plan['regression']):
        raise ValueError('regression sample differs from round2')
    codex = {}
    with (project / 'total_cases.csv').open(encoding='utf-8-sig', newline='') as stream:
        for item in csv.DictReader(stream):
            if item['case_ID'] in codex:
                raise ValueError('duplicate Codex archive row')
            codex[item['case_ID']] = item['codex_experiment']
    lock = read(legacy.archived_lock(project))
    detail, summary = [], {}
    lines = ['# Paired revision experiment with four arms', '',
             'Cells show mean, completeness and regression safety. A check mark requires all five scores, '
             'a mean ≥ 9 and minimum ≥ 8. Differences subtract the right arm from the left arm over scored pairs. '
             'Completeness crosses the threshold when it rises from below 8 to at least 8.', '',
             'H0 is the draft. A is plain revision. B adds source checks. C adds at most one historical example. '
             'D tries to combine history. C2 is the previous final version. Identical patches on the same case '
             'reuse the first complete score in arm order. Missing scores are left blank. Archived Codex scores '
             'in total_cases.csv can reflect different review conditions. Static P0 scores on these development '
             'cases do not verify runtime behavior.', '',
             'Evidence categories use decision records. Changes compare patch bytes and gains compare means '
             'against H0. Adoption of each operation requires separate verification. cases.csv contains '
             'raw scores, decisions and project-relative paths.', '',
             'Time and costs sum across cases. Phase time includes waits from request to response or error, '
             'including retries. Costs use configured prices, with unknown values shown as —. '
             'Usage includes all review attempts. Scores use the latest receipt.', '']
    for phase, (ids, runs) in phases.items():
        cases = {key: case(project, key, runs, codex, lock) for key in ids}
        summary[phase] = summarize(phase, cases, runs)
        lines += section(phase, cases, summary[phase])
        for key, arms in cases.items():
            for arm, row in arms.items():
                row.update(phase=phase, case_id=key, arm=arm, pilot=key in plan['pilot'])
                detail.append([row.get(k) for k in COLUMNS])
    out.mkdir(parents=True, exist_ok=True)
    write(out / 'cases.csv', COLUMNS, detail)
    (out / 'summary.json').write_text(json.dumps(summary, ensure_ascii=False, indent=2) + '\n', encoding='utf8')
    (out / 'report.md').write_text('\n'.join(lines), encoding='utf8')
    return summary


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('manifest', type=Path)
    parser.add_argument('output', type=Path)
    parser.add_argument('--pilot', action='store_true')
    args = parser.parse_args()
    report(read(args.manifest), args.output, pilot=args.pilot)
