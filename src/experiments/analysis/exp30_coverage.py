"""Replay D's evidence selection on archived H0 drafts without generation or scoring."""
import argparse
import csv
import json
import os
import subprocess
import tempfile
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from agent.cases import user_message
from agent.refinement import digest
from .four_way import read, selections
from .guard_coverage import Index
from .verify_exp30 import graph_dir

FIELDS = ('case_id', 'group', 'target_commit', 'draft_sha256', 'context_sha256', 'source_sha256',
          'observation', 'history_evidence', 'suggestion', 'status', 'strategy', 'selected',
          'reason', 'hint_sha256', 'trace')


def scan(ws, folder, group, composition):
    result = read(folder / 'result.json')
    if result['case_id'] != folder.name:
        raise ValueError('case ID mismatch')
    row = dict(case_id=folder.name, group=group, target_commit=result.get('target_commit'))
    if not result['generated']:
        return dict(row, status='no_draft'), dict(status='no_draft')
    task, draft = read(folder / 'input.json'), (folder / 'candidate.patch').read_text()
    if (not draft or digest(draft) != result['patch_sha256'] or task['target_commit'] != row['target_commit']
            or task['case_id'] != folder.name):
        raise ValueError('input mismatch')
    report = user_message(task['crash_report'], task['repro_syz'])
    context = composition.base_context(ws.context(result, draft), draft)
    hint, trace = composition.advise(ws, report, context, draft, 'combined_revision')
    row.update(draft_sha256=result['patch_sha256'], context_sha256=digest(context),
               source_sha256=trace.get('source_sha256'), observation=','.join(trace['observations']) or 'none',
               history_evidence=any(item.get('change_sha256') for item in trace['ranking']),
               suggestion=trace['status'] == 'supported' and bool(hint), status=trace['status'],
               strategy=trace['strategy'], selected=' '.join(trace['selected']),
               reason=trace.get('reason'), hint_sha256=digest(hint))
    return row, trace


def replay(items, composition):
    # One independent index per worker. All newly written objects are disposable.
    with tempfile.TemporaryDirectory() as temp:
        subprocess.run(['git', 'init', '-q', '--template=', temp], check=True)
        ws = Index(temp)
        ws.env = dict(os.environ, GIT_ALTERNATE_OBJECT_DIRECTORIES=str((graph_dir() / 'objects').resolve()))
        results = []
        for folder, group in items:
            try:
                results.append(scan(ws, folder, group, composition))
            except (OSError, ValueError, KeyError) as error:
                row = dict(case_id=folder.name, group=group, status='unavailable', reason=str(error)[:300])
                results.append((row, dict(status=row['status'], reason=row['reason'])))
        return results


def summarize(rows):
    valid = [r for r in rows if r['status'] in ('abstain', 'supported')]
    return dict(total=len(rows), drafts_replayed=len(valid),
                no_draft=sum(r['status'] == 'no_draft' for r in rows),
                unavailable=sum(r['status'] == 'unavailable' for r in rows),
                observations=sum(r['observation'] != 'none' for r in valid),
                history_evidence=sum(r['history_evidence'] for r in valid),
                history_selected=sum(bool(r['selected']) for r in valid),
                suggestions=sum(r['suggestion'] for r in valid),
                strategies=Counter(r['strategy'] for r in valid),
                relations=Counter(name for r in valid for name in set(r['observation'].split(',')) if name != 'none'))


def coverage(folder, out, jobs, subset, composition):
    plan = read(folder / 'manifest.json')
    selections(plan)
    groups = {key: group for group in ('regression', 'new30') for key in plan[group]}
    if subset == 'pilot':
        groups.update({key: 'pilot' for key in plan['pilot']})
    source = Path('experiments/batch/cases')
    ids = plan[subset] if subset else sorted(p.name for p in source.iterdir() if p.is_dir())
    if not subset and (len(ids) != 279 or not set(groups) <= set(ids)):
        raise ValueError('expected the full 279-case H0 archive')
    items = [(source / key, groups.get(key, 'other')) for key in ids]
    with ThreadPoolExecutor(jobs) as pool:
        parts = list(pool.map(lambda i: replay(items[i::jobs], composition), range(min(jobs, len(items)))))
    rows = []
    (out / 'traces').mkdir(parents=True, exist_ok=True)
    for row, trace in sorted((item for part in parts for item in part), key=lambda pair: pair[0]['case_id']):
        row['trace'] = f"traces/{row['case_id']}.json"
        (out / row['trace']).write_text(json.dumps(trace, ensure_ascii=False, indent=2) + '\n', encoding='utf8')
        rows.append(row)
    with (out / 'coverage.csv').open('w', newline='', encoding='utf8') as stream:
        writer = csv.DictWriter(stream, fieldnames=FIELDS, lineterminator='\n')
        writer.writeheader()
        writer.writerows(rows)
    stats = {g: summarize([r for r in rows if r['group'] == g]) for g in sorted({r['group'] for r in rows})}
    stats['all'] = summarize(rows)
    data = json.dumps(stats, ensure_ascii=False, sort_keys=True, indent=2)
    (out / 'coverage.json').write_text(data + '\n', encoding='utf8')
    print(data)
    if stats['all']['unavailable']:
        raise ValueError('replay failures retained in coverage.csv')
    return stats


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('folder', type=Path)
    parser.add_argument('--jobs', type=int, choices=range(1, 9), default=4)
    parser.add_argument('--output', type=Path)
    subset = parser.add_mutually_exclusive_group()
    subset.add_argument('--regression-only', dest='subset', action='store_const', const='regression')
    subset.add_argument('--pilot', dest='subset', action='store_const', const='pilot')
    args = parser.parse_args()
    from agent import composition
    output = args.output or (args.folder / (args.subset + '_coverage') if args.subset else args.folder)
    coverage(args.folder, output, args.jobs, args.subset, composition)
