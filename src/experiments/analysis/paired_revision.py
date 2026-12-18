"""Compare two rounds from the project root.

Manifest JSON lists full IDs under round1 and round2, and run IDs under
a1, c1, a2, c2. Set rerun_a or rerun_c to true for full second-round runs.
"""
import argparse
import csv
import json
import re
from pathlib import Path
from statistics import mean

from .. import legacy
from ..review_cache import complete
from .compare import check_patch, status
from .diagnostics import strict
from .sota import METRICS, MISSING, parse, table, write

ARMS = ('H0', 'A', 'C', 'Codex')
FIELDS = ('experiment', 'status', 'strict', 'average', *METRICS, 'score_source',
          'patch_sha256', 'cache_hit', 'cache_source', 'termination', 'revision_status',
          'turns', 'requests', 'tokens', 'seconds', 'review_seconds', 'history_status', 'selected',
          'suppressed_edit', 'common_evidence_sha256', 'raw_average', *('raw_' + k for k in METRICS))


def selections(plan):
    first, all_ids = plan['round1'], plan['round2']
    if (len(first) != 5 or len(all_ids) != 10 or len(set(first)) != 5 or len(set(all_ids)) != 10
            or not set(first) <= set(all_ids) or any(not re.fullmatch('[a-f0-9]{40}', k) for k in all_ids)):
        raise ValueError('expected nested lists of 5 and 10 unique full case IDs')
    a, c = ({plan[arm + n] for n in '12'} for arm in 'ac')
    if a & c or 'batch' in a | c or any(not re.fullmatch(r'[A-Za-z0-9][\w.-]*', n) for n in a | c):
        raise ValueError('expected separate revision runs for A and C')
    for arm, names in [('a', a), ('c', c)]:
        rerun = plan.get('rerun_' + arm, False)
        if type(rerun) is not bool or (rerun and len(names) != 2):
            raise ValueError('expected boolean rerun flag and a new ID for any full rerun')
    for phase, ids in (('First round', first), ('Final', all_ids)):
        for key in ids:
            def source(arm):
                reuse = key in first and not plan.get('rerun_' + arm)
                return plan[arm + ('1' if phase == 'First round' or reuse else '2')]
            yield phase, key, {'H0': 'batch', 'A': source('a'), 'C': source('c')}


def read(path):
    return json.loads(path.read_text(encoding='utf8'))


def archive(root, name, key, draft_hash, prompt_hash):
    """Use the actual receipts, including finished cases in an interrupted batch."""
    folder = root / name / 'cases' / key
    result = folder / 'result.json'
    if not result.exists():
        return dict(experiment=name, status=MISSING)
    data = read(result)
    if data['case_id'] != key:
        raise ValueError(f'case ID mismatch in {folder}')
    attempts = [read(path) for path in sorted(folder.glob('review-*.json'))]
    review = legacy.normalize(attempts[-1]) if attempts else {}
    ref = data.get('refinement', {})
    history = ref.get('history', {})
    row = dict(experiment=name, termination=data['termination'], revision_status=ref.get('revision_status'),
               turns=data['turns'], requests=data['usage'].get('requests'),
               tokens=data['usage']['total'], seconds=data['seconds'],
               history_status=history.get('status'), selected=' '.join(history.get('selected', [])),
               suppressed_edit=ref.get('suppressed_edit'),
               common_evidence_sha256=ref.get('common_evidence_sha256', ref.get('evidence_sha256')),
               review_seconds=sum(r['seconds'] for r in attempts), cache_hit=review.get('cache_hit', False),
               cache_source=review.get('cache_source'))
    if data['generated']:
        base = root / 'batch' / 'cases' / key
        task, original = read(folder / 'input.json'), read(base / 'input.json')
        if (task['case_id'] != key or data['target_commit'] != task['target_commit']
                or any(task[k] != original[k] for k in ('target_commit', 'crash_report', 'repro_syz'))
                or read(folder / 'upstream.json') != read(base / 'upstream.json')):
            raise ValueError(f'task mismatch in {folder}')
        if name != 'batch' and (not draft_hash or ref.get('input_sha256') != draft_hash):
            raise ValueError(f'draft mismatch in {folder}')
        row['patch_sha256'] = check_patch(folder)
        if not row['patch_sha256']:
            raise ValueError(f'missing candidate in {folder}')
    if review.get('success'):
        if not data['generated'] or not complete(review) or review['prompt_sha256'] != prompt_hash:
            raise ValueError(f'inconsistent P0 receipt in {folder}')
        row.update(average=review['average'], **review['scores'])
    else:
        stub = dict(reviewed='False', generated=str(data['generated']), termination=data['termination'])
        row['status'] = status(stub, folder)[0]
    row.update(raw_average=review.get('average'), **{'raw_' + k: v for k, v in review.get('scores', {}).items()})
    return row


def case(root, key, runs, codex, prompt_hash):
    rows, same_patch = {}, {}
    for arm, name in runs.items():
        row = archive(root, name, key, rows.get('H0', {}).get('patch_sha256'), prompt_hash)
        if 'average' in row:
            source = same_patch.setdefault(row['patch_sha256'], row)
            row.update(score_source=source['experiment'], average=source['average'],
                       **{m: source[m] for m in METRICS})
        rows[arm] = row
    common = {r['common_evidence_sha256'] for r in rows.values() if r.get('common_evidence_sha256')}
    if len(common) > 1:
        raise ValueError(f'common source context differs for {key}')
    state, values = parse(codex.get(key, '-'))
    external = dict(experiment='codex_experiment', status=state, **dict(zip(METRICS, values)))
    if None not in values:
        external.update(average=mean(values), score_source='total_cases.csv')
    rows['Codex'] = external
    for row in rows.values():
        if 'average' in row:
            row['strict'] = strict(row)
            row['status'] = 'Strict pass' if row['strict'] else 'Fail'
    return rows


def cell(row):
    if 'strict' not in row:
        return row['status']
    return f"{row['average']:.1f} / {row['Repair completeness']} / {row['Regression safety']}" + (' ✓' if row['strict'] else '')


def contrast(cases, left, right):
    pairs = [(r[left], r[right]) for r in cases.values() if 'strict' in r[left] and 'strict' in r[right]]
    head = [left + ' → ' + right, f'{len(pairs)}/{len(cases)}']
    if not pairs:
        return head + ['—'] * 6
    up = sum(not a['strict'] and b['strict'] for a, b in pairs)
    down = sum(a['strict'] and not b['strict'] for a, b in pairs)
    gained = sum(a['Repair completeness'] < 8 <= b['Repair completeness'] for a, b in pairs)
    lost = sum(b['Repair completeness'] < 8 <= a['Repair completeness'] for a, b in pairs)

    def change(field):
        x, y = [mean(p[i][field] for p in pairs) for i in (0, 1)]
        return f'{x:.2f} → {y:.2f} ({y-x:+.2f})'
    before = sum(a['strict'] for a, b in pairs)
    return head + [f'{before} → {before+up-down}', f'{up} / {down} / {up-down:+d}', f'{gained} / {lost}',
                   change('average'), change('Repair completeness'), change('Regression safety')]


def section(name, cases):
    lines = ['## ' + name, '']
    if name != 'Added in round 2':
        lines += [table(['Case', *ARMS], [[key[:10], *(cell(r[a]) for a in ARMS)]
                                        for key, r in cases.items()]), '']
    lines += [table(['Comparison', 'Scored pairs', 'Strict pass', 'Gains / losses / net', 'Completeness crossing 8, up / down',
                     'Mean', 'Completeness', 'Regression safety'],
                    [contrast(cases, *pair) for pair in (('H0', 'A'), ('H0', 'C'), ('A', 'C'), ('Codex', 'C'))]), '']
    triples = {k: r for k, r in cases.items() if all('strict' in r[a] for a in ARMS[:3])}
    low = {k: r for k, r in triples.items() if not r['H0']['strict']}
    lines += [f'H0, A and C have full scores for {len(triples)} cases. H0 failed the strict threshold in {len(low)}.', '']
    for label, flags in [('Both improved to strict pass', (True, True)), ('Only A improved to strict pass', (True, False)), ('Only C improved to strict pass', (False, True))]:
        ids = [k[:10] for k, r in low.items() if (r['A']['strict'], r['C']['strict']) == flags]
        lines.append(f'- {label} ({len(ids)})' + (' (' + ', '.join(ids) + ')' if ids else ''))
    return lines + ['']


def report(plan, out, project=Path('.'), first_only=False):
    with (project / 'total_cases.csv').open(encoding='utf-8-sig', newline='') as stream:
        codex = {r['case_ID']: r['codex_experiment'] for r in csv.DictReader(stream)}
    prompt_hash = read(legacy.archived_lock(project))['request_profile']['prompt_sha256']
    groups = {'First round': {}, 'Final': {}, 'Added in round 2': {}}
    if first_only:
        groups = {'First round': {}}
    detail = []
    for phase, key, runs in selections(plan):
        if first_only and phase != 'First round':
            continue
        rows = case(project / 'experiments', key, runs, codex, prompt_hash)
        groups[phase][key] = rows
        if key not in plan['round1']:
            groups['Added in round 2'][key] = rows
        for arm, row in rows.items():
            reused = (phase == 'Final' and key in plan['round1'] and arm in ('A', 'C')
                      and row['experiment'] == plan[arm.lower() + '1'])
            detail.append([phase, key, arm, reused, *(row.get(f) for f in FIELDS)])
    lines = ['# Paired revision results', '',
             'Each cell shows mean, completeness and regression safety. A check mark requires all five scores, '
             'a mean ≥ 9 and minimum ≥ 8. Only scored pairs count. Completeness crosses the threshold '
             'when it rises from below 8 to at least 8.', '',
             'For identical patches on the same case, reuse complete scores in H0, A, C order. '
             'Archived Codex scores in total_cases.csv may reflect different review conditions. '
             'These results describe the selected cases under static review.', '',
             'cases.csv lists sources, raw scores and cache records. seconds is generation time and '
             'review_seconds sums all review attempts. A reused_round1 revision counts only once for usage.', '']
    for name, group in groups.items():
        lines.extend(section(name, group))
    out.mkdir(parents=True, exist_ok=True)
    write(out / 'cases.csv', ['phase', 'case_id', 'arm', 'reused_round1', *FIELDS], detail)
    (out / 'report.md').write_text('\n'.join(lines), encoding='utf8')


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('manifest', type=Path)
    parser.add_argument('output', type=Path)
    parser.add_argument('--first-only', action='store_true')
    args = parser.parse_args()
    report(read(args.manifest), args.output, first_only=args.first_only)
