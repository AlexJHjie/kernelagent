"""Offline, within-patch statistics for a frozen three-repeat study."""
import argparse
import json
from collections import Counter
from itertools import combinations
from math import sqrt
from pathlib import Path
from statistics import mean, stdev

from .. import legacy
from ..evaluation import DIMENSIONS
from ..review_cache import complete, effective, inputs, profile
from ..stability import ROUNDS
from .sota import pct, table, write


def measures(series):
    return stdev(series), max(series) - min(series)


def summarize(groups, threshold):
    """Only complete triplets enter estimates. Each patch has equal weight."""
    stats = []
    decisions = []
    for scores in groups:
        if len(scores) != ROUNDS:
            raise ValueError('expected complete triplets')
        decisions.append([r['average'] >= threshold for r in scores])
    for field in ('average', *DIMENSIONS):
        spreads = [measures([r[field] for r in group]) for group in groups]
        sd, spans = zip(*spreads)
        stats.append(['Mean' if field=='average' else field,
                      f'{mean(sd):.3f}', f'{sqrt(mean(x*x for x in sd)):.3f}',
                      f'{max(sd):.3f}',f'{mean(spans):.3f}',f'{max(spans):.3f}',
                      sum(x==0 for x in spans)])
    agree = sum(len(set(row))==1 for row in decisions)
    pairs = [a==b for row in decisions for a,b in combinations(row,2)]
    return stats, agree, sum(pairs), len(pairs)


def analyze(root: Path, out: Path):
    manifest = json.loads((root/'manifest.json').read_text())
    threshold, snapshot = manifest['threshold'], manifest['snapshot']
    cases = manifest['cases']
    if len({x['case_id'] for x in cases}) != len(cases):
        raise ValueError('duplicate case ID')
    groups, rows, raw = [], [], []
    ids, failures = set(), Counter()
    near = flipped_near = 0
    historical_changes = []
    valid = 0
    patch_stats = []
    searches = []
    for item in cases:
        key = item['case_id']
        group = []
        counts = []
        values = []
        for n in range(1, ROUNDS+1):
            folder = root/f'round-{n}'/key
            result = legacy.normalize(json.loads((folder/'review-000001.json').read_text()))
            if (not result['cache_bypass'] or result['cache_hit']
                    or result['cache_key'] != item['key']
                    or legacy.archived_key(snapshot,*inputs(folder)) != item['key']
                    or result['prompt_sha256'] != snapshot['profile']['prompt_sha256']
                    or profile(result['config'],snapshot['instructions']) != snapshot['profile']):
                raise ValueError(f'input or cache violation: {folder}')
            response = result.get('raw') or {}
            rid = response.get('id')
            if rid and rid in ids:
                raise ValueError('duplicate response ID')
            if rid:
                ids.add(rid)
            ok = complete(result)
            if ok:
                if not rid or effective(response) != snapshot['expected']:
                    raise ValueError('cannot verify independent locked review')
                valid += 1
                counts.append(result["usage"]["searches"])
                group.append(dict(average=result['average'],**result['scores']))
            else:
                failures[result.get('error','unknown')] += 1
            values.append(result['average'] if ok else '—')
            raw.append([key,item['band'],item['original'],n,ok,values[-1],
                        *[result.get('scores',{}).get(d) for d in DIMENSIONS],
                        result['usage']['requests'],result['usage']['searches'],
                        result['usage']['total'],result['seconds'],rid,result['patch_sha256'],
                        result.get('error','')])
        if len(group) != ROUNDS:
            rows.append([key[:8],item['original'],*values,'—','—','—','Unscored'])
            continue
        groups.append(group)
        searches.append(counts)
        for field in ("average", *DIMENSIONS):
            series = [r[field] for r in group]
            std, width = measures(series)
            patch_stats.append([key,field,*series,f"{mean(series):.4f}",f"{std:.4f}",f"{width:.1f}"])
        sd, span = measures(values)
        passes = sum(x>=threshold for x in values)
        flip = 0 < passes < ROUNDS
        if (passes >= 2) != (item['original'] >= threshold):
            historical_changes.append(key[:8])
        if 8.6 <= item['original'] < 9.4:
            near += 1
            flipped_near += flip
        rows.append([key[:8],item['original'],*values,f'{sd:.3f}',f'{span:.1f}',passes,
                     'Flipped' if flip else 'Stable'])
    out.mkdir(parents=True,exist_ok=True)
    write(out/'reviews.csv',['case_ID','Original stratum','Original mean','Round','Valid','Mean',*DIMENSIONS,
          'Requests','Searches','Review tokens','Elapsed (s)','response_id','patch_sha256','Error'],raw)
    if not groups:
        raise ValueError('no complete triplets')
    stats, agree, pair_agree, pairs = summarize(groups,threshold)
    header = ['Case prefix','Original mean','Run 1','Run 2','Run 3','SD','Range','Passes','Decision']
    metrics = ['Metric','Mean SD','Pooled SD','Maximum SD','Mean range','Maximum range','All three equal']
    write(out/'cases.csv',header,rows)
    write(out/'metrics.csv',metrics,stats)
    write(out/'within_patch.csv',['case_ID','Metric','Run 1','Run 2','Run 3','Mean','Sample SD','Range'],patch_stats)
    params = snapshot['expected']
    report = [
        '# P0 review stability','',
        f'The stratified sample contains {len(cases)} patches with complete historical reviews from '
        f'{manifest["source"]}. Each received {ROUNDS} fresh reviews. {valid}/{len(raw)} were valid, with '
        f'{len(groups)} complete triplets and {len(ids)} unique response IDs. Only fresh reviews enter statistics.', '',
        f'Passes require a mean ≥ {threshold:g}. Unanimous triplets numbered {agree}/{len(groups)} '
        f'({pct(agree,len(groups))}). Pairwise agreement reached {pair_agree}/{pairs} ({pct(pair_agree,pairs)}). '
        f'Among {near} cases originally in [8.6, 9.4), {flipped_near} crossed the threshold.', '',
        table(header,rows), '',
        f'The historical result differed from the new majority in {len(historical_changes)}/{len(groups)} cases. '
        + ('Cases ' + ', '.join(historical_changes) + '. ' if historical_changes else '')
        + 'Historical scores do not enter agreement rates. Short-term stability does not ensure repeatability '
        'across batches.', '',
        '## Variation within patches by metric', '', table(metrics,stats), '',
        'Each triplet has a sample standard deviation (denominator 2) and a range. Mean SD averages the '
        'triplet deviations. Pooled SD is the square root of the mean within-triplet variance. Each triplet '
        'has three dependent pairs. Incomplete triplets are excluded.', '',
        '## Conditions','',
        f'- Model {params["model"]} used reasoning effort {params["reasoning_effort"]}, '
        f'temperature {params["temperature"]} and top_p {params["top_p"]}. Each review used a fresh session, '
        'bypassing cache reads and writes and retaining the web search policy.',
        f'- Historical score bands split at 4, 7, 8.6, 9 and 9.4. In ascending order the counts were '
        f'1, 2, 1, 2, 2 and 2, using seed {manifest["seed"]} and namespaced SHA-256 sorting. Each review '
        'checked patch, commit, references, prompt and parameters.',
        f'- Search counts varied across rounds for {sum(len(set(x))>1 for x in searches)}/{len(searches)} complete '
        'triplets. Equal counts alone cannot establish identical evidence.',
        '- These results measure end-to-end repeatability. Web pages and search results can change. '
        'The small stratified sample cannot establish overall consistency or scoring accuracy.',
        f'- There were {sum(failures.values())} failures. See [reviews](reviews.csv) and [within-patch '
        'variation](within_patch.csv).',
    ]
    (out/'report.md').write_text('\n'.join(report)+'\n',encoding='utf-8')


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('root',type=Path)
    parser.add_argument('out',type=Path)
    args = parser.parse_args()
    analyze(args.root,args.out)
