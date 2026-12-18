"""Offline comparison of the three existing review datasets."""
import argparse
import csv
import hashlib
import re
from collections import Counter, defaultdict
from pathlib import Path
from statistics import mean

from .. import legacy
from ..evaluation import DIMENSIONS as METRICS

DATA = Path.cwd() / 'analysis'
SYSTEMS = ('kpatchagent', 'ksan2patch', 'codex_experiment')
TAGS = ('Change scope', 'Call path type', 'Root cause type', 'Concurrency complexity')
MISSING, PARTIAL, FAIL, PASS = 'Missing', 'Insufficient evidence', 'Fail', 'Pass'


def parse(value):
    value = legacy.score_text(value)
    if value == '-':
        return MISSING, (None,) * 5
    prefix, body = value.removesuffix(')').split('(')
    scores = tuple(None if x == PARTIAL else int(x) for x in body.split(','))
    if len(scores) != 5 or any(x is not None and not 1 <= x <= 10 for x in scores):
        raise ValueError(value)
    if None in scores:
        expected, status = 'N/A', PARTIAL
    else:
        avg = mean(scores)
        status = PASS if avg >= 9 else FAIL
        expected = ('Pass/' if status == PASS else '') + f'{avg:.1f}'
    if prefix != expected or not value.endswith(')'):
        raise ValueError(value)
    return status, scores


def load(source):
    cases = {}
    with source.open(encoding='utf-8-sig', newline='') as f:
        for row in legacy.rows(f):
            key = row['case_ID']
            if key in cases or not re.fullmatch('[0-9a-f]{40}', key):
                raise ValueError(key)
            results = {}
            for system in SYSTEMS:
                status, scores = parse(row[system])
                if status != MISSING:
                    path = source.parent / system / 'report/patch_equivalence' / (key + '.txt')
                    raw = path.read_text(encoding='utf8')
                    cells = [(legacy.label(label.strip()), legacy.label(value.strip()))
                             for label, value in re.findall(r'^\|([^|\n]+)\|([^|\n]+)\|', raw, re.M)]
                    for metric, score in zip(METRICS, scores):
                        matches = [value for label, value in cells if label == metric]
                        if matches != [str(score or PARTIAL)]:
                            raise ValueError(f'{path} {metric} {matches}')
                results[system] = status, scores
            cases[key] = row, results
    return cases


def pct(n, total):
    return f'{n/total:.1%}' if total else '—'


def summary(records):
    counts = Counter(status for status, _ in records)
    scores = [s for status, s in records if status in (PASS, FAIL)]
    n = len(scores)
    strict = sum(mean(s) >= 9 and min(s) >= 8 for s in scores)
    excellent = sum(min(s) >= 9 for s in scores)
    return [len(records), counts[MISSING], counts[PARTIAL], n, counts[PASS],
            pct(counts[PASS], n), pct(strict, n), pct(excellent, n),
            *([f'{mean(col):.2f}' for col in [[mean(s) for s in scores], *zip(*scores)]]
              if n else ['—'] * 6)]


def table(header, rows):
    return '\n'.join('| ' + ' | '.join(map(str, row)) + ' |'
                     for row in [header, ['---'] * len(header), *rows])


def write(path, header, rows):
    with path.open('w', newline='', encoding='utf-8-sig') as f:
        writer = csv.writer(f, lineterminator='\n')
        writer.writerow(header)
        writer.writerows(rows)


def analyze(source, out):
    cases = load(source)
    out.mkdir(parents=True, exist_ok=True)
    groups = defaultdict(list)
    detail, distribution = [], []
    strata = defaultdict(list)
    for key, (row, results) in cases.items():
        statuses = [v[0] for v in results.values()]
        complete = all(x in (PASS, FAIL) for x in statuses)
        tier = str(statuses.count(PASS)) if complete else 'Incomplete'
        strata[tier].append(key)
        detail.append([key, *statuses, tier, *(row[t] for t in TAGS)])
        labels = [('Full batch', 'All')]
        if complete:
            labels.append(('Shared set', 'All'))
            labels.append(('Shared paths', row['Call path type'].split(' (')[0]))
            labels.append(('Shared scope', row['Change scope']))
        for tag in TAGS:
            for val in set(row[tag].split(', ')):
                labels.append((tag, val))
            if tag == 'Call path type':
                labels.append(('Path group', row[tag].split(' (')[0]))
        for group, value in labels:
            for name, record in results.items():
                groups[group, value, name].append(record)
    write(out/'cases.csv', ['case_ID', *SYSTEMS, 'Systems passing in shared set', *TAGS], detail)
    header = ['System','Case','Missing','Insufficient evidence','Scored','Pass','Pass rate','Strict pass rate','Excellent rate','Mean',*METRICS]
    stats = {k: summary(v) for k, v in sorted(groups.items())}
    write(out/'groups.csv', ['Stratum','Value',*header], [[*k,*v] for k,v in stats.items()])
    for group in ('Full batch','Shared set'):
        for name in SYSTEMS:
            records = groups[group,'All',name]
            for i, metric in enumerate(METRICS):
                freq = Counter(s[i] for state,s in records if state != MISSING)
                distribution.append([group,name,metric,freq[None],*[freq[j] for j in range(1,11)]])
    write(out/'scores.csv', ['Scope','System','Metric','Insufficient evidence',*range(1,11)], distribution)
    lines = ['# Static patch reviews for three systems', '', '[Batch interpretation and recommendations](../README.md)', '',
             f'Checked scores for {len(cases)} unique case IDs against the original reviews. Missing or incomplete '
             'reviews are excluded from averages and pass rates. Per-dimension distributions include partial '
             'reviews. Runtime behavior remains unverified.',
             '', 'Passes require a mean of at least 9. Strict passes also require a minimum score of 8. '
             'Excellent patches score at least 9 on every dimension.']
    for group in ('Full batch','Shared set'):
        lines.extend(['','## '+group,'',table(header,[[s,*stats[group,'All',s]] for s in SYSTEMS])])
    lines += ['', 'The shared set requires complete scores from all three systems. This can favor easier tasks.', '',
              table(['Passing systems','3','2','1','0','Incomplete'],[['Cases',*[len(strata[k]) for k in ('3','2','1','0','Incomplete')]]]),
              '', '## Passes per scored case for each system', '',
              'Denominators can differ. A case can have several root cause labels. This table includes root causes '
              'with at least 20 cases. See groups.csv for all results.', '']
    rows = []
    for tag,val in sorted({k[:2] for k in stats if k[0] in ('Change scope','Concurrency complexity','Path group','Root cause type')}):
        if tag == 'Root cause type' and stats[tag,val,SYSTEMS[0]][0] < 20:
            continue
        row = [tag,val]
        for s in SYSTEMS:
            v = stats[tag,val,s]
            row.append(f'{v[4]}/{v[3]} ({v[5]})')
        rows.append(row)
    lines.append(table(['Dimension','Label',*SYSTEMS],rows))
    lines += ['', '## Comparisons on shared cases', '']
    paired = []
    for tag in ('Shared paths', 'Shared scope'):
        for val in sorted({k[1] for k in stats if k[0] == tag}):
            values = [stats[tag,val,s] for s in SYSTEMS]
            paired.append([val,values[0][3],*[f'{v[4]} ({v[5]})' for v in values]])
    lines.append(table(['Label','Shared cases',*SYSTEMS],paired))
    sample = []
    codes = Counter()
    with (DATA/'labels.csv').open(encoding='utf8') as f:
        labels = {(r['case_ID'], r['System']): (r['primary_label'], r['review_summary'])
                  for r in legacy.rows(f)}
    for tier,size in [('2',12),('1',4),('0',4)]:
        keys = sorted(strata[tier], key=lambda x:hashlib.sha256(x.encode()).digest())
        for key in keys[:size]:
            results = cases[key][1]
            passed = '/'.join(s for s in SYSTEMS if results[s][0] == PASS)
            for s in SYSTEMS:
                state,scores = results[s]
                if state != FAIL:
                    continue
                code,note = labels.get((key,s),('To review',''))
                codes[code] += 1
                sample.append([key,s,passed,mean(scores),*scores,code,note,
                               f'{s}/report/patch_equivalence/{key}.txt'])
    write(out/'sample.csv',['case_ID','System','Other passing systems','Mean',*METRICS,'primary_label','review_summary','Review path relative to the dataset'],sample)
    lines += ['', '## Review attribution sample', '',
              'Within each shared stratum, sort by the SHA-256 of case_ID and take 12 cases with two passing '
              'systems, four with one and four with none. This emphasizes disagreement. Each failed review has '
              'one primary label in sample.csv. Sampling fractions do not represent population rates. '
              'A case can appear under several systems.',
              '',table(['Label','Reviews','Cases'],[[k,n,len({r[0] for r in sample if r[-3]==k})] for k,n in codes.most_common()])]
    lines += ['', 'F2 indicates narrow scope, F3 a missing invariant, F4 an omitted path, F5 missing cleanup or '
              'rollback, F6 incorrect ordering, F7 locking or concurrency, and F11 a regression caused by '
              'extra changes. Inconclusive reviews lack proof of a substantive defect.',
              '', 'A model summarized existing reviews. The labels cannot establish what information the agent '
              'used during generation. The patches were not independently verified. Other categories may occur.']
    (out/'report.md').write_text('\n'.join(lines)+'\n',encoding='utf8')


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('--source',type=Path,default=DATA.parent.parent/'total_cases.csv')
    parser.add_argument('--out',type=Path,default=DATA/'results')
    args = parser.parse_args()
    analyze(args.source,args.out)
