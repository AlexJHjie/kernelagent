"""Rebuild or verify the next development cohort from frozen local records only."""
import argparse
import csv
import json
import re
import tempfile
from pathlib import Path

from .. import legacy
from .h0 import audit
from .sota import FAIL, METRICS, PASS, parse

LAST = Path('analysis/route1/exp30')
OUT = LAST.parent / 'prep100'
BATCH = Path('experiments/batch')


def check(value, message):
    if not value:
        raise ValueError(message)


def read(path):
    return json.loads(path.read_bytes())


def index(path, column, arm=None):
    with path.open(encoding='utf-8-sig', newline='') as stream:
        rows = [r for r in legacy.rows(stream) if arm is None or r['arm'] == arm]
    by_id = {r[column]: r for r in rows}
    check(len(rows) == len(by_id), f'duplicate ID in {path}')
    return by_id


def choose(scores, codex, fixes, old):
    """Take all low-completeness drafts first, then avoid repeated official fixes."""
    candidates = [k for k, (status, _) in scores.items() if k not in old and status == FAIL]

    def priority(k):
        values = scores[k][1]
        return values[2] >= 8, min(values) >= 8, codex[k] != PASS, sum(values), k

    picked, skipped, seen = [], {}, set()
    for key in sorted(candidates, key=priority):
        if seen.intersection(fixes[key]):
            skipped[key] = 'Shares an upstream fix with a selected case'
        elif len(picked) == 100:
            skipped[key] = 'Below the selection cut-off'
        else:
            picked.append(key)
            seen.update(fixes[key])
    return picked, skipped


def build(out):
    plan = read(LAST / 'manifest.json')
    old = plan['regression'] + plan['new30']
    prev = index(LAST / 'final/cases.csv', 'case_id', 'D')
    check(len(old) == len(set(old)) == 40 and set(old) == prev.keys(), 'old cohort')
    scores, _, raw = audit(BATCH)
    labels = index(Path('analysis/results/h0_cases.csv'), 'case_ID')
    archived = index(Path('total_cases.csv'), 'case_ID')
    coverage = index(LAST / 'v5/coverage/coverage.csv', 'case_id')
    check(scores.keys() == labels.keys() == archived.keys() == coverage.keys(), 'H0 index mismatch')
    codex, fixes = {}, {}
    for key, (status, values) in scores.items():
        check(re.fullmatch('[0-9a-f]{40}', key), 'case ID')
        if status in (PASS, FAIL):
            check((min(values) >= 8 and sum(values) >= 45) == (status == PASS), f'strict H0 {key}')
        row = labels[key]
        check(row['H0'] == status and all(row[m] == raw[key][m] for m in METRICS), f'H0 {key}')
        codex[key] = parse(archived[key]['codex_experiment'])[0]
        check(codex[key] == row['codex_experiment'], f'Codex {key}')
        fixes[key] = sorted({f['hash'] for f in read(Path('KBenchSYZ') / f'{key}.json')['fix-commits']})
        check(fixes[key] and all(re.fullmatch('[0-9a-f]{40}', h) for h in fixes[key]), f'fix {key}')
    picked, skipped = choose(scores, codex, fixes, set(old))
    low = [k for k in picked if scores[k][1][2] < 8]
    other = [k for k in picked if k not in low]
    check(len(low) == 75 and len(other) == 25 and len(skipped) == 5, 'new cohort')
    check(all(scores[k][1][2] >= 8 for k in skipped), 'low completeness case was omitted')
    for key in old:
        r = prev[key]
        values = [int(r[m]) for m in METRICS]
        expected = plan['regression_run'] if key in plan['regression'] else plan['runs']['D']
        check(r['experiment'] == expected and (min(values) >= 8 and sum(values) >= 45)
              == (r['strict'] == 'True') and sum(values) == round(5 * float(r['average'])), f'old D {key}')
    focus = [k for k in old if prev[k]['strict'] == 'False']
    protect = [k for k in old if prev[k]['strict'] == 'True']
    rest = sorted(set(scores) - set(old) - set(picked))
    check(len(focus) == 6 and len(protect) == 34 and len(rest) == 139, 'old or remaining count')
    check(len({h for k in picked for h in fixes[k]}) == sum(len(fixes[k]) for k in picked) == 104,
          'shared fix within new 100')
    shared = {k: [o for o in old if set(fixes[k]).intersection(fixes[o])] for k in picked}
    check(sum(map(len, shared.values())) == 1, 'old/new shared fix count')
    out.mkdir(parents=True, exist_ok=True)
    manifest = dict(new100=picked, low75=low, other25=other, regression40=old, focus6=focus,
                    protect34=protect, remaining139=rest)
    (out / 'cohorts.json').write_text(json.dumps(manifest, indent=2) + '\n')
    columns = ['case_id', 'group', 'reason', 'H0', 'H0 mean', *METRICS, 'Codex', 'old_D_run',
               'old_D_average', 'old_D_strict', 'v5_observation', 'shared_with_old', 'official_fixes']
    with (out / 'inventory.csv').open('w', encoding='utf-8-sig', newline='') as stream:
        writer = csv.writer(stream, lineterminator='\n')
        writer.writerow(columns)
        for k in picked + focus + protect + rest:
            status, values = scores[k]
            if k in old:
                group, reason = ('focus6', 'Failed last round') if k in focus else ('protect34', 'Passed last round')
            elif k in low:
                group, reason = 'low75', 'Completeness below 8'
            elif k in other:
                group, reason = 'other25', 'Another metric below 8' if min(values) < 8 else 'Mean below 9'
            else:
                group, reason = 'remaining139', skipped.get(k, status)
            before = prev.get(k, {})
            writer.writerow([k, group, reason, status, raw[k]['average'], *values, codex[k],
                             before.get('experiment'), before.get('average'), before.get('strict'),
                             coverage[k]['observation'], ' '.join(shared.get(k, [])), ' '.join(fixes[k])])


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output', type=Path, help='write to a new directory instead of comparing')
    args = parser.parse_args()
    if args.output:
        args.output.mkdir(parents=True, exist_ok=False)
        build(args.output)
    else:
        with tempfile.TemporaryDirectory() as tmp:
            build(Path(tmp))
            check((OUT / 'cohorts.json').read_bytes() == (Path(tmp) / 'cohorts.json').read_bytes(),
                  'drift in cohorts.json')
            with (OUT / 'inventory.csv').open(encoding='utf-8-sig') as frozen, \
                    (Path(tmp) / 'inventory.csv').open(encoding='utf-8-sig') as generated:
                check(list(legacy.rows(frozen)) == list(csv.DictReader(generated)), 'drift in inventory.csv')
    print('Verified 279 records, 100 new (75 + 25), 40 previous (6 + 34), 139 remaining.')
