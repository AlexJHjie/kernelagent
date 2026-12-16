"""Pair experiment summaries by case id, keeping unscored runs visible."""
import csv
import hashlib
import json
from collections import Counter
from pathlib import Path
from statistics import mean

from .attribution import read_index
from .diagnostics import HEADER, diagnostic
from .sota import DATA, METRICS, PASS, FAIL, table, write

SCORES = ("average", *METRICS)
COSTS = ("tokens", "seconds", "tool_calls", "turns", "cost")
FILTERS = ("content_filter", "content_policy_violation", "safety_filter",
           "safety_violation", "model_refusal", "safety_identifier_blocked")


def read_run(root: Path):
    with (root/'summary.csv').open(encoding='utf-8-sig', newline='') as stream:
        rows = list(csv.DictReader(stream))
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
        return '缺失', '—'
    result = directory/'result.json'
    data = json.loads(result.read_text()) if result.exists() else {}
    mode = (data.get('refinement') or {}).get('mode', '—')
    if row['reviewed'] == 'True':
        return (PASS if row['high_quality']=='True' else FAIL), mode
    reviews = sorted(directory.glob("review-*.json"))
    error = (json.loads(reviews[-1].read_text()) if reviews else data).get('error','')
    if any(v in error.lower() for v in FILTERS):
        return '拒答或安全拦截', mode
    if 'insufficient_evidence' in error:
        return '证据不足', mode
    if row['generated'] != 'True':
        return ('空补丁' if row['termination'] in ('finish','final_text') else '生成异常'), mode
    return ('评审异常' if reviews else '待评审'), mode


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
    target = '修复完整性'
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
        patch_status = '未核对'
        if old in (PASS,FAIL) and new in (PASS,FAIL):
            scored.append(k)
            group = ('unchanged' if old==new else 'improved' if new==PASS else 'regressed')
            before, after = [check_patch(p.parent) for p in inputs]
            if before and after:
                patch_status = '相同' if before == after else '不同'
                (same if before == after else changed).append(k)
            delta = [round(float(b[m])-float(a[m]),2) for m in SCORES]
        groups[group].append([k, tags.get(k, {}).get('修改规模', ''), old, new, mode, patch_status,
                              (a or {}).get('average', ''), (b or {}).get('average', ''), *delta])
        costs.append([k,*[(run or {}).get(m,'') for m in COSTS for run in (a,b)]])
    header = ['case_id','修改规模','基线状态','候选状态','复核模式','补丁字节','基线均分','候选均分',
              '均分变化', *[m+'变化' for m in METRICS]]
    out.mkdir(exist_ok=True,parents=True)
    for group, rows in groups.items():
        write(out/(group+'.csv'), header, rows)
    write(out/'cost.csv',['case_id',*[s+'_'+m for m in COSTS for s in ('base','trial')]],costs)
    matched = sorted(set(ids) & left.keys() & right.keys())
    metrics = [[m,*comparison(left,right,scored,m)] for m in SCORES]
    for title, size in [('单函数',['单函数']), ('跨函数与跨文件',['跨函数','跨文件'])]:
        keys = [k for k in scored if tags.get(k,{}).get('修改规模') in size]
        metrics.append([title+target,*comparison(left,right,keys,target)])
    for label, subset in [('相同补丁',same),('不同补丁',changed)]:
        for m in ('average',target):
            metrics.append([label+' / '+m,*comparison(left,right,subset,m)])
    metrics.extend([m,*comparison(left,right,matched,m)] for m in COSTS)
    columns = ['指标','配对数',base.name,trial.name,'变化']
    write(out/'metrics.csv',columns,metrics)
    good = [sum(r[k]['high_quality']=='True' for k in scored) for r in (left,right)]
    breakdown = []
    for title, keys in [
        ('全部', scored),
        ('单函数', [k for k in scored if tags.get(k, {}).get('修改规模') == '单函数']),
        ('跨函数及跨文件', [k for k in scored if tags.get(k, {}).get('修改规模') in ('跨函数','跨文件')]),
        ('相同补丁', same), ('不同补丁', changed),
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
            sensitivity.append(['全部', field, len(scored), len(same),
                                f'{mean(diffs.values()):+.3f}', f'{frozen:+.3f}'])
    paired_metrics = diagnostic((left[k],left[k] if k in same else right[k]) for k in scored)
    write(out/'diagnostics.csv',HEADER,[paired_metrics])
    lines = [f'# {base.name} 与 {trial.name} 的逐例对照','',
             f'选取 {len(ids)} 例，双方可评 {len(scored)} 例，缺失或不可评 {len(groups["unscored"])} 例。'
             f'在可评对中，均分 ≥ {threshold:g} 的案例从 {good[0]} 例变为 {good[1]} 例。','',
             table(HEADER,[paired_metrics]),'',
             '严格达标要求五项均有分、均分至少 9 且最低项至少 8。完整性改善率仅以基线完整性低于 8 的可评对为分母，'
             '候选达到 8 计为改善。上表相同补丁沿用基线评分，下列原始评分保留历史回执。','',
             table(['基线','候选','案例数'], [[*pair,n] for pair,n in sorted(states.items())]),'',
             f'核对了 {verified}/{len(matched)} 对存档输入的目标提交、崩溃报告与复现文本。'
             '修改规模仅用于离线分层。','',
             f'可评对中 {len(same)} 例补丁逐字节相同，其中 '
             f'{sum(float(left[k]["average"]) != float(right[k]["average"]) for k in same)} 例评审均分仍有变化。'
             f'{len(changed)} 例补丁字节不同，另有 {len(scored)-len(changed)-len(same)} 例未核对。'
             '相同补丁上的分差反映评审波动。不同补丁也可能只有格式差异，分组结果仅供诊断。','',
             table(['可评组','样本数',target+'上升','不变','下降','基线达标','候选达标'],breakdown),'',
             table(columns,metrics),'',
             *(['## 相同补丁的评分敏感性','',
                '保留全部原始评分。另将相同补丁的分差设为零，分母仍用该组全部可评案例。'
                '该检验仅衡量重复评分对结果的影响。','',
                table(['分组','指标','配对数','相同补丁','原始均差','相同补丁同分时的均差'],sensitivity),'']
               if sensitivity else []),
             '分数仅使用双方完整评分。消耗按双方有记录的案例计算。tokens 为生成用量，seconds 含评审。'
             '修订实验的消耗只包含本轮新增工作。费用按已配置价格计算。'
             'improved、regressed 和 unchanged 按达标状态划分，明细保留各维分差。'
             '静态评分只衡量补丁的评审结果。']
    (out/'report.md').write_text('\n'.join(lines)+'\n',encoding='utf8')
