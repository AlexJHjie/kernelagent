"""Read-only H0 batch audit and matched comparisons with the SOTA reviews."""
import argparse
import json
from collections import Counter
from statistics import mean
from pathlib import Path

from .. import legacy
from .sota import (DATA, SYSTEMS, METRICS, TAGS, PASS, FAIL, PARTIAL, MISSING,
                  load, pct, summary, table, write)

SCALES = ('Single function', 'Multiple functions', 'Multiple files')
PATHS = ('Single path', 'Multiple paths')
VALID = (PASS, FAIL)


def audit(batch):
    meta = json.loads((batch/'summary.json').read_text())
    with (batch/'summary.csv').open(encoding='utf-8-sig') as f:
        rows = list(legacy.rows(f))
    results = {}
    if meta['total'] != 279:
        raise ValueError('This report requires the original 279-case H0 batch')
    prompts = set()
    for row in rows:
        key = row['case_id']
        scores = tuple(int(row[m]) if row[m] else None for m in METRICS)
        if key in results or any(v is not None and not 1 <= v <= 10 for v in scores):
            raise ValueError(key)
        if row['generated'] == 'False':
            status = MISSING
        else:
            folder = batch/'cases'/key
            case = json.loads((folder/'result.json').read_text())
            review = legacy.normalize(json.loads(sorted(folder.glob('review-*.json'))[-1].read_text()))
            prompts.add(review['prompt_sha256'])
            if (case['case_id'] != key or case['patch_sha256'] != review['patch_sha256']
                    or tuple(review['scores'][m] for m in METRICS) != scores
                    or review['success'] != (row['reviewed'] == 'True')):
                raise ValueError(f'Review mismatch for {key}')
            if review['success']:
                if mean(scores) != float(row['average']) or review['average'] != mean(scores):
                    raise ValueError(f'Mean mismatch for {key}')
                status = PASS if mean(scores) >= 9 else FAIL
            elif review['error'].startswith('insufficient_evidence'):
                status = PARTIAL
            else:
                raise ValueError(review['error'])
        if (row['high_quality'] == 'True') != (status == PASS):
            raise ValueError(f'Pass flag mismatch for {key}')
        results[key] = status, scores
    counts = Counter(v[0] for v in results.values())
    checks = dict(total=len(rows), generated=len(rows)-counts[MISSING],
                  reviewed=counts[PASS]+counts[FAIL], high_quality=counts[PASS], threshold=9)
    if any(meta[k] != v for k, v in checks.items()) or len(prompts) != 1:
        raise ValueError('Batch summary or reviewer prompt mismatch')
    return results, meta, {r['case_id']: r for r in rows}


def compare(batch, source, out):
    h0, meta, raw = audit(batch)
    cases = load(source)
    if cases.keys() != h0.keys():
        raise ValueError('H0 and external datasets have different case IDs')
    for key, (_, results) in cases.items():
        results['H0'] = h0[key]
    out.mkdir(exist_ok=True, parents=True)
    systems = ('H0', *SYSTEMS)
    valid = [k for k in cases if h0[k][0] in VALID]
    common = [k for k in valid if all(v[0] in VALID for v in cases[k][1].values())]
    with (DATA/'labels.csv').open() as f:
        sample = {r['case_ID'] for r in legacy.rows(f)}
    with_sample = [k for k in valid if k in sample]

    def stats(keys, name='H0'):
        return summary([cases[k][1][name] for k in keys])

    def rate(keys):
        return mean(h0[k][0] == PASS for k in keys)

    detail = []
    for k, (tags, results) in cases.items():
        detail.append([k, *[results[s][0] for s in systems], k in common, k in sample,
                       *[tags[t] for t in TAGS], raw[k]['average'], *h0[k][1],
                       *[raw[k][t] for t in ('termination', 'tokens', 'seconds')]])
    write(out/'h0_cases.csv', ['case_ID', *systems, 'Four-system overlap', 'Previously sampled', *TAGS,
                               'H0 mean', *METRICS, 'Termination', 'Generation tokens', 'Total seconds'], detail)
    header = ['Scope', 'System', 'Total', 'No patch or missing', 'Insufficient evidence', 'Scored', 'Pass', 'Pass rate',
              'Strict pass rate', 'Excellent rate', 'Mean', *METRICS]
    groups = [['Full batch', 'H0', *stats(cases)]]
    groups.extend(['Shared set', s, *stats(common, s)] for s in systems)
    exceptions = Counter(raw[k]['termination'] for k in cases if h0[k][0] == MISSING)
    if exceptions != Counter(finish=1, agent_error=1) or meta['review_failed'] != 1:
        raise ValueError('Generation or review failures changed. Check the exception notes.')
    lines = ['# H0 and three external systems in static review', '',
             f"Overall passes reached {meta['high_quality']}/{len(cases)} ({meta['high_quality_all']:.1%}). "
             f"Checked patch hashes, five scores and summary statistics for {meta['generated']} patches. "
             "One generation returned an empty patch and another raised an agent exception. "
             "One review lacked sufficient evidence.",
             '', f"Average generation used {meta['mean_tokens']:,.0f} tokens and {meta['mean_tool_calls']:.2f} tool calls. "
             f"Mean time including review was {meta['mean_seconds']:.1f} s. Cost was unavailable.", '',
             'Pass rates use complete scores and a mean of at least 9. Strict passes also require a minimum of 8. '
             'Excellent patches score at least 9 on all five dimensions. The shared set requires all four systems '
             'to have scores. Scoring conditions and case selection may affect comparisons.', '',
             table(header, groups), '', '## H0 paired with each system', '']
    pairs = []
    for s in SYSTEMS:
        keys = [k for k in valid if cases[k][1][s][0] in VALID]
        counts = Counter((h0[k][0], cases[k][1][s][0]) for k in keys)
        pairs.append([s, len(keys), counts[PASS,PASS], counts[PASS,FAIL], counts[FAIL,PASS],
                      counts[FAIL,FAIL]])
    lines += [table(['Comparator','Scored by both','Both pass','H0 only','Comparator only','Neither passes'], pairs),
              '', '## H0 by case attributes', '']
    strata = []
    for i in range(4):
        keys = [k for k in common if sum(cases[k][1][s][0] == PASS for s in SYSTEMS) == i]
        strata.append((f'{i} external systems pass', keys))
    strata.append(('Previously sampled', with_sample))
    for tag in TAGS:
        values = sorted({t for row, _ in cases.values() for t in row[tag].split(', ')})
        for v in values:
            groups.append([tag+' / '+v, 'H0', *stats([k for k in cases if v in cases[k][0][tag].split(', ')])])
    cells = {}
    for scale in ('', *SCALES):
        for path in ('', *PATHS):
            if not (scale or path):
                continue
            keys = [k for k in valid if cases[k][0]['Change scope'].startswith(scale)
                    and cases[k][0]['Call path type'].startswith(path)]
            cells[scale,path] = keys
            strata.append((' '.join([scale,path]).strip(), keys))
    compact = []
    for label, keys in strata:
        v = stats(keys)
        compact.append([label, v[3], v[4], v[5], v[8], v[11]])
        groups.append([label, 'H0', *v])
    write(out/'h0_groups.csv', header, groups)
    lines += [table(['Scored subset','Case','Pass','Pass rate','Mean','Repair completeness'], compact), '']
    weights = {s: len(cells[s,'']) / len(valid) for s in SCALES}
    adjusted = [sum(weights[s]*rate(cells[s,p]) for s in SCALES) for p in PATHS]
    lines += ['Weighting each path group by the distribution of change scope across all scored cases '
              f'gives pass rates of {adjusted[0]:.1%} and {adjusted[1]:.1%}. The gap changes from '
              f'{100*(rate(cells["",PATHS[0]])-rate(cells["",PATHS[1]])):.1f} to '
              f'{100*(adjusted[0]-adjusted[1]):.1f} percentage points. Single-path groups spanning '
              f'multiple functions or multiple files contain only {len(cells[SCALES[1],PATHS[0]])} and '
              f'{len(cells[SCALES[2],PATHS[0]])} cases respectively, so these estimates are unstable.',
              '', 'The four systems may have used different static review settings.']
    (out/'h0_report.md').write_text('\n'.join(lines)+'\n', encoding='utf8')


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('--batch', type=Path, default=DATA.parent/'experiments/batch')
    parser.add_argument('--source', type=Path, default=DATA.parent.parent/'total_cases.csv')
    parser.add_argument('--out', type=Path, default=DATA/'results')
    args = parser.parse_args()
    compare(args.batch, args.source, args.out)
