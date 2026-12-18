"""Pair experiment summaries by case id, keeping unscored runs visible."""
import hashlib
import json
from collections import Counter
from pathlib import Path
from statistics import mean

from .. import legacy
from .attribution import read_index
from .diagnostics import HEADER, diagnostic
from .sota import DATA, METRICS, PASS, FAIL, table, write

SCORES = ("average", *METRICS)
COSTS = ("tokens", "seconds", "tool_calls", "turns", "cost")
FILTERS = ("content_filter", "content_policy_violation", "safety_filter",
           "safety_violation", "model_refusal", "safety_identifier_blocked")


def read_run(root: Path):
    with (root/'summary.csv').open(encoding='utf-8-sig', newline='') as stream:
        rows = list(legacy.rows(stream))
    index = {r['case_id']: r for r in rows}
    meta = json.loads((root/'summary.json').read_text())
    if not index or len(index) != len(rows) or len(rows) != meta['total']:
        raise ValueError(f"empty, duplicate or inconsistent summary: {root}")
    for key, row in index.items():
        if len(key) != 40 or any(c not in '0123456789abcdef' for c in key):
            raise ValueError("invalid case id")
        if row['reviewed'] == 'True':
            scores = [int(row[m]) for m in METRICS]
            if (row['generated'] != 'True' or not all(1 <= x <= 10 for x in scores)
                    or mean(scores) != float(row['average'])
                    or (mean(scores) >= meta['threshold']) != (row['high_quality'] == 'True')):
                raise ValueError(f'inconsistent scores {key}')
    return index, meta['threshold']


def status(row, directory):
    if row is None:
        return 'Missing', '—'
    result = directory/'result.json'
    data = json.loads(result.read_text()) if result.exists() else {}
    mode = (data.get('refinement') or {}).get('mode', '—')
    if row['reviewed'] == 'True':
        return (PASS if row['high_quality']=='True' else FAIL), mode
    reviews = sorted(directory.glob("review-*.json"))
    error = (json.loads(reviews[-1].read_text()) if reviews else data).get('error','')
    if any(v in error.lower() for v in FILTERS):
        return 'Refusal or safety filter', mode
    if 'insufficient_evidence' in error:
        return 'Insufficient evidence', mode
    if row['generated'] != 'True':
        return ('Empty patch' if row['termination'] in ('finish','final_text') else 'Generation error'), mode
    return ('Review error' if reviews else 'Pending review'), mode


def check_patch(folder):
    patch = folder/'candidate.patch'
    if not patch.exists():
        return None
    digest = hashlib.sha256(patch.read_bytes()).hexdigest()
    result = json.loads((folder/'result.json').read_text())
    attempts = sorted(folder.glob('review-*.json'))
    review = json.loads(attempts[-1].read_text()) if attempts else {}
    if result['patch_sha256'] != digest or (review and review['patch_sha256'] != digest):
        raise ValueError(f"patch changed since generation or review: {folder.name}")
    return digest


def comparison(left, right, ids, field):
    paired = [k for k in ids if left[k].get(field) and right[k].get(field)]
    if not paired:
        return [0,'—','—','—']
    a,b = [mean(float(run[k][field]) for k in paired) for run in (left,right)]
    return [len(paired),f'{a:.3f}',f'{b:.3f}',f'{b-a:+.3f}']


def compare(base: Path, trial: Path, out: Path, selected=None):
    left, threshold = read_run(base)
    right, second = read_run(trial)
    if threshold != second:
        raise ValueError("threshold mismatch")
    ids = sorted(selected if selected is not None else right)
    if not ids or len(set(ids)) != len(ids) or not set(ids) & left.keys() & right.keys():
        raise ValueError("no matching cases or duplicate IDs")
    index = DATA/'results/h0_cases.csv'
    tags = read_index(index) if index.exists() else {}
    target = 'Repair completeness'
    groups = {k: [] for k in ('improved','regressed','unchanged','unscored')}
    states = Counter()
    verified = 0
    scored = []
    costs = []
    same, changed = [], []
    for k in ids:
        a,b = left.get(k),right.get(k)
        inputs = [path/'cases'/k/'input.json' for path in (base,trial)]
        if a and b and all(p.is_file() for p in inputs):
            original, current = [json.loads(p.read_text()) for p in inputs]
            for field in ("case_id", "target_commit", "crash_report", "repro_syz"):
                if original.get(field) != current.get(field):
                    raise ValueError(f"input mismatch ({field}): {k}")
            verified += 1
            refs = [p.with_name("upstream.json") for p in inputs]
            if all(p.is_file() for p in refs) and json.loads(refs[0].read_text()) != json.loads(refs[1].read_text()):
                raise ValueError(f"upstream mismatch: {k}")
        old, _ = status(a,base/'cases'/k)
        new, mode = status(b,trial/'cases'/k)
        states[old,new] += 1
        delta = ['']*len(SCORES)
        group = 'unscored'
        patch_status = 'Unchecked'
        if old in (PASS,FAIL) and new in (PASS,FAIL):
            scored.append(k)
            group = ('unchanged' if old==new else 'improved' if new==PASS else 'regressed')
            before, after = [check_patch(p.parent) for p in inputs]
            if before and after:
                patch_status = 'Identical' if before == after else 'Different'
                (same if before == after else changed).append(k)
            delta = [round(float(b[m])-float(a[m]),2) for m in SCORES]
        groups[group].append([k, tags.get(k, {}).get('Change scope', ''), old, new, mode, patch_status,
                              (a or {}).get('average', ''), (b or {}).get('average', ''), *delta])
        costs.append([k,*[(run or {}).get(m,'') for m in COSTS for run in (a,b)]])
    header = ['case_id','Change scope','Baseline status','Candidate status','Review mode','Patch bytes','Baseline mean','Candidate mean',
              'Mean change', *[m+' change' for m in METRICS]]
    out.mkdir(exist_ok=True,parents=True)
    for group, rows in groups.items():
        write(out/(group+'.csv'), header, rows)
    write(out/'cost.csv',['case_id',*[s+'_'+m for m in COSTS for s in ('base','trial')]],costs)
    matched = sorted(set(ids) & left.keys() & right.keys())
    metrics = [[m,*comparison(left,right,scored,m)] for m in SCORES]
    for title, size in [('Single function',['Single function']), ('Multiple functions or files',['Multiple functions','Multiple files'])]:
        keys = [k for k in scored if tags.get(k,{}).get('Change scope') in size]
        metrics.append([title+' / '+target,*comparison(left,right,keys,target)])
    for label, subset in [('Identical patches',same),('Different patches',changed)]:
        for m in ('average',target):
            metrics.append([label+' / '+m,*comparison(left,right,subset,m)])
    metrics.extend([m,*comparison(left,right,matched,m)] for m in COSTS)
    columns = ['Metric','Pairs',base.name,trial.name,'Change']
    write(out/'metrics.csv',columns,metrics)
    good = [sum(r[k]['high_quality']=='True' for k in scored) for r in (left,right)]
    breakdown = []
    for title, keys in [
        ('All', scored),
        ('Single function', [k for k in scored if tags.get(k, {}).get('Change scope') == 'Single function']),
        ('Multiple functions or files', [k for k in scored if tags.get(k, {}).get('Change scope') in ('Multiple functions','Multiple files')]),
        ('Identical patches', same), ('Different patches', changed),
    ]:
        if not keys:
            continue
        deltas = [int(right[k][target])-int(left[k][target]) for k in keys]
        breakdown.append([title,len(keys),sum(d>0 for d in deltas),deltas.count(0),
                          sum(d<0 for d in deltas),*[sum(run[k]['high_quality']=='True' for k in keys)
                                                    for run in (left,right)]])
    sensitivity = []
    # Keep the original paired results. Separately quantify how much of the
    # observed difference remains when identical patches receive equal scores.
    if scored and len(scored) == len(same) + len(changed):
        for field in ('average', target):
            diffs = {k: float(right[k][field])-float(left[k][field]) for k in scored}
            frozen = sum(diffs[k] for k in changed) / len(scored)
            sensitivity.append(['All', field, len(scored), len(same),
                                f'{mean(diffs.values()):+.3f}', f'{frozen:+.3f}'])
    paired_metrics = diagnostic((left[k],left[k] if k in same else right[k]) for k in scored)
    write(out/'diagnostics.csv',HEADER,[paired_metrics])
    lines = [f'# Case comparison of {base.name} and {trial.name}', '',
             f'Selected {len(ids)} cases. Scored pairs numbered {len(scored)}. '
             f'{len(groups["unscored"])} were missing or unscored. '
             f'Among pairs, counts with mean ≥ {threshold:g} went from {good[0]} to {good[1]}.', '',
             table(HEADER,[paired_metrics]),'',
             'A strict pass requires all five scores, a mean ≥ 9 and minimum ≥ 8. Completeness improvement '
             'counts candidate scores ≥ 8 among scored pairs with baseline completeness below 8. The table above '
             'uses baseline scores for identical patches. The raw scores below preserve original receipts.', '',
             table(['Baseline','Candidate','Cases'], [[*pair,n] for pair,n in sorted(states.items())]),'',
             f'Checked target commits, crash reports and reproducer text in {verified}/{len(matched)} pairs. '
             'Change scope is for offline stratification only.', '',
             f'{len(same)} scored pairs had identical patch bytes. '
             f'{sum(float(left[k]["average"]) != float(right[k]["average"]) for k in same)} still had different mean scores. '
             f'{len(changed)} pairs differed and {len(scored)-len(changed)-len(same)} were unchecked. '
             'Score changes on identical patches indicate review variation. Patches can also differ only in '
             'formatting, so these groups are diagnostic.', '',
             table(['Scored group','Sample size',target+' higher','Same','Lower','Baseline passes','Candidate passes'],breakdown),'',
             table(columns,metrics),'',
             *(['## Score sensitivity on identical patches', '',
                'The alternative measure assigns zero change to identical patches and retains all scored pairs '
                'in the denominator. It measures the impact of repeated scoring.', '',
                table(['Group','Metric','Pairs','Identical patches','Raw mean change','Mean change with equal scores for identical patches'],sensitivity),'']
               if sensitivity else []),
             'Scores require complete paired reviews. Usage requires records on both sides. Tokens cover generation. '
             'Seconds include review. Revision costs cover only additional work at configured prices. '
             'The improved, regressed and unchanged groups use pass status. Details retain per-dimension changes. '
             'These are static patch reviews.']
    (out/'report.md').write_text('\n'.join(lines)+'\n',encoding='utf8')
