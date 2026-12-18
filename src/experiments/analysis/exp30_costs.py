"""Recount all r1_e30_* revision and review receipts without invoking a model."""
import argparse
import json
import os
from collections import defaultdict
from pathlib import Path

from ..legacy import normalize
from ..review_cache import complete
from .four_way import ARMS, read, selections, total, waiting
from .sota import table, write

STAGES = ('revision', 'review')
NUMBERS = ('requests', 'retries', 'request_errors', 'responses', 'valid_responses', 'tokens',
           'wait_seconds', 'seconds', 'cost')
STATS = tuple(f'{stage}_{name}' for stage in STAGES for name in NUMBERS)
COUNTS = ('generation_failed', 'edit_failed', 'review_failed', 'review_attempts',
          'cache_hits', 'scored', 'pending')
COLUMNS = ('run', 'case_id', 'sample', 'phase', 'pilot', 'termination', 'revision_status',
           *COUNTS, *STATS, 'result_path', 'review_paths', 'failure_index')


def details(log, receipts, attempts, issues):
    """Check logged HTTP counts against the usage objects of closed attempts."""
    requests = sum(r['usage']['requests'] for r in receipts)
    responses = sum(r['usage']['responses'] for r in receipts)
    observed = retries = errors = received = valid = 0
    if log.exists():
        with log.open(encoding='utf8') as stream:
            for number, line in enumerate(stream, 1):
                if not line.endswith('\n'):
                    break
                e = json.loads(line)
                if attempts is not None and e.get('attempt') not in attempts:
                    continue
                name, data = e['event'], e['data']
                if name == 'request':
                    observed += 1
                    retries += int(data['retry'] > 0)
                elif name == 'request_error':
                    errors += 1
                    code = f"HTTP {data['status_code']}" if isinstance(data, dict) else 'Network error'
                    issues.append((log, number, code))
                elif name == 'response':
                    received += 1
                    if data.get('status') == 'completed' and not data.get('error'):
                        valid += 1
                    else:
                        issues.append((log, number, 'Server did not complete'))
    if (observed, received) != (requests, responses):
        raise ValueError(f'usage disagrees with request log: {log}')
    return dict(requests=requests, retries=retries, request_errors=errors, responses=responses,
                valid_responses=valid, tokens=sum(r['usage']['total'] for r in receipts),
                wait_seconds=waiting(log, requests, attempts), seconds=sum(r['seconds'] for r in receipts),
                cost=total(r['usage'].get('cost') for r in receipts))


def receipt(path, sample, final, pilot):
    result = read(path)
    folder, key = path.parent, path.parent.name
    if key != result['case_id']:
        raise ValueError(f'wrong case ID in {path}')
    review_paths = sorted(folder.glob('review-*.json'))
    reviews = [normalize(read(p)) for p in review_paths]
    attempts = {int(p.stem.split('-')[1]) for p in review_paths}
    ref = result.get('refinement', {})
    status = ref.get('revision_status')
    issues = []
    failed = not result['generated']
    edit_failed = status in ('apply_failed', 'invalid_edit', 'empty_edit')
    if failed:
        reason = 'Empty patch' if result['termination'] == 'finish' else 'Generation error'
        if 'invalid revision' in result.get('error', ''):
            reason = 'Invalid edit, no patch'
        issues.append((path, None, reason))
    if edit_failed:
        error = ref.get('revision_error', '')
        reason = {'apply_failed': 'Patch location or application failed', 'invalid_edit': 'Invalid edit format',
                  'empty_edit': 'Revision removed the entire draft'}[status]
        if 'hunk has no changes' in error:
            reason = 'No changes in edit block'
        elif 'context not found' in error:
            reason = 'Edit context missing'
        issues.append((path, None, reason + ', reverted'))
    for p, review in zip(review_paths, reviews):
        if not complete(review):
            issues.append((p, None, 'Review failure or insufficient evidence'))
    row = dict(run=folder.parents[1].name, case_id=key, sample=sample, phase='Final' if final else 'Development',
               pilot=pilot, termination=result['termination'], revision_status=status,
               generation_failed=int(failed), edit_failed=int(edit_failed),
               review_failed=sum(not complete(r) for r in reviews), review_attempts=len(reviews),
               cache_hits=sum(bool(r.get('cache_hit')) for r in reviews),
               scored=int(bool(reviews) and complete(reviews[-1])),
               pending=int(result['generated'] and not reviews), result_path=str(path),
               review_paths=' '.join(map(str, review_paths)))
    for stage, log, records, chosen in [('revision', 'trajectory.jsonl', [result], None),
                                        ('review', 'review.jsonl', reviews, attempts)]:
        usage = details(folder / log, records, chosen, issues)
        row.update({stage + '_' + k: v for k, v in usage.items()})
    row['failure_index'] = ' | '.join(f"{str(p)}{('#L'+str(n)) if n else ''} {why}" for p, n, why in issues)
    return row, issues


def summary(rows):
    return {field: total(row[field] for row in rows) for field in COUNTS + STATS}


def fmt(value):
    if value is None:
        return '—'
    return f'{value:,.2f}' if isinstance(value, float) else f'{value:,}'


def recount(folder, root=Path('experiments')):
    plan = read(folder / 'manifest.json')
    phases = selections(plan)
    final = {(run, key) for keys, runs in phases.values()
             for arm, run in runs.items() if arm in ARMS for key in keys}
    sample = {k: label for field, label in [('new30', 'New 30'), ('regression', 'Original 10')] for k in plan[field]}
    rows, failures, groups, open_runs = [], [], defaultdict(list), []
    for run in sorted(root.glob('r1_e30_*')):
        if not run.is_dir():
            continue
        for case in sorted(run.glob('cases/*')):
            if not case.is_dir():
                continue
            if case.name not in sample:
                raise ValueError(f'unexpected case in exp30: {case}')
            path = case / 'result.json'
            if not path.exists():
                open_runs.append(case)
                continue
            row, issues = receipt(path, sample[case.name], (run.name, case.name) in final, case.name in plan['pilot'])
            rows.append(row)
            groups[run.name, row['sample'], row['phase']].append(row)
            for p, n, why in issues:
                label = p.name + (f'#L{n}' if n else '')
                href = os.path.relpath(p, folder) + (f'#L{n}' if n else '')
                failures.append([run.name, row['sample'], row['phase'], case.name[:12], why, f'[{label}]({href})'])
        open_runs.extend(run.glob('interrupted-*'))

    final_rows = [r for r in rows if r['phase'] == 'Final']
    dev_rows = [r for r in rows if r['phase'] == 'Development']
    totals = [('All', rows), ('Final', final_rows), ('Development', dev_rows)]
    all_stats = summary(rows)
    overall = {k: total(all_stats[s + '_' + k] for s in STAGES) for k in NUMBERS}
    use, errors = [], []
    for label, subset in totals + [(' / '.join(k), subset) for k, subset in groups.items()]:
        if not subset:
            continue
        stats = summary(subset)
        use.append([label, len(subset), *(fmt(stats[stage+'_'+k]) for stage in STAGES
                                          for k in ('requests', 'retries', 'valid_responses', 'tokens',
                                                    'wait_seconds', 'seconds'))])
        errors.append([label, *(stats[k] for k in COUNTS),
                       stats['revision_request_errors']+stats['review_request_errors']])
    top = []
    if rows:
        largest = max(rows, key=lambda r: r['revision_tokens'])
        matching = [r for r in rows if r['case_id'] == largest['case_id']]
        top = [f"The largest revision by tokens was on `{largest['case_id'][:12]}`. Its {len(matching)} revisions "
               f"used {fmt(sum(r['revision_tokens'] for r in matching))} tokens in total.", '']
    lines = ['# Usage and failure records', '',
             f"Recorded {len(rows)} revisions, including {len(final_rows)}/{len(final)} final runs and "
             f"{len(dev_rows)} development runs. The {fmt(overall['requests'])} requests included "
             f"{overall['retries']} retries. The server completed {fmt(overall['valid_responses'])} responses "
             f"with {fmt(overall['tokens'])} tokens. Cumulative wait was {fmt(overall['wait_seconds'])} seconds "
             f"out of {fmt(overall['seconds'])} total seconds. "
             + ('Pricing information is incomplete. Cost is unknown.' if overall['cost'] is None
                else f"Total cost was {overall['cost']:.6f}."), '',
             'Each experiment and case directory counts once with all archived review attempts. '
             'The current runs and regression_run define the final group. All other runs count as development. '
             'The six A1 pilots count once. Earlier H0 and C2 usage is excluded. '
             'Only persisted revisions and review receipts count.', '', *top,
             '## Requests and timing', '',
             'Requests include retries and responses count server completions even if later editing or scoring '
             'failed. Phase durations include all waits for responses or request errors. Parallel durations '
             'are cumulative. Missing values appear as —.', '',
             table(['Scope', 'Revisions', *[f'{stage} {name}' for stage in ('Revision', 'Review')
                     for name in ('requests', 'retries', 'responses', 'tokens', 'wait (s)', 'time (s)')]], use), '',
             '## Failures and cache use', '',
             'Missing patches include errors and empty patches. Reverted edits can still be reviewed. '
             'Review failures count attempts. The latest receipt determines the final score. '
             'Request errors remain recorded after successful retries.', '',
             table(['Scope', 'No patch', 'Edit failed', 'Review failures', 'Review attempts', 'Cache hits',
                    'Scored', 'Pending', 'Request errors'], errors), '',
             '## Failure index', '',
             table(['Experiment', 'Sample', 'Phase', 'Case', 'Reason', 'Receipt or log'], failures) if failures else 'No failures recorded.', '']
    if open_runs:
        lines += ['## Incomplete revision receipts', '', 'Usage excludes the following directories.', '',
                  *(f'- `{p}`' for p in open_runs), '']
    lines += ['[Costs and index](costs.csv) list experiment names, case IDs, counts and project-relative paths. '
              'Recompute from the project root with `PYTHONPATH=src python -m experiments.analysis.exp30_costs`.', '']
    write(folder / 'costs.csv', COLUMNS, ([r[k] for k in COLUMNS] for r in rows))
    (folder / 'costs.md').write_text('\n'.join(lines), encoding='utf8')
    print(lines[2])
    return rows


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('folder', type=Path, nargs='?', default=Path('analysis/route1/exp30'))
    recount(parser.parse_args().folder)
