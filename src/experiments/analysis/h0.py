"""Read-only H0 batch audit and matched comparisons with the SOTA reviews."""
import argparse
import csv
import json
from collections import Counter
from statistics import mean
from pathlib import Path

from .sota import (DATA, SYSTEMS, METRICS, TAGS, PASS, FAIL, PARTIAL, MISSING,
                  load, pct, summary, table, write)

SCALES = ('单函数', '跨函数', '跨文件')
PATHS = ('单路径', '多路径')
VALID = (PASS, FAIL)


def audit(batch):
    meta = json.loads((batch/'summary.json').read_text())
    with (batch/'summary.csv').open(encoding='utf-8-sig') as f:
        rows = list(csv.DictReader(f))
    results = {}
    if meta['total'] != 279:
        raise ValueError('本报告仅用于 279 例 H0 批次')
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
            review = json.loads(sorted(folder.glob('review-*.json'))[-1].read_text())
            prompts.add(review['prompt_sha256'])
            if (case['case_id'] != key or case['patch_sha256'] != review['patch_sha256']
                    or tuple(review['scores'][m] for m in METRICS) != scores
                    or review['success'] != (row['reviewed'] == 'True')):
                raise ValueError(f'评审不一致 {key}')
            if review['success']:
                if mean(scores) != float(row['average']) or review['average'] != mean(scores):
                    raise ValueError(f'均分不一致 {key}')
                status = PASS if mean(scores) >= 9 else FAIL
            elif review['error'].startswith('insufficient_evidence'):
                status = PARTIAL
            else:
                raise ValueError(review['error'])
        if (row['high_quality'] == 'True') != (status == PASS):
            raise ValueError(f'达标标志不一致 {key}')
        results[key] = status, scores
    counts = Counter(v[0] for v in results.values())
    checks = dict(total=len(rows), generated=len(rows)-counts[MISSING],
                  reviewed=counts[PASS]+counts[FAIL], high_quality=counts[PASS], threshold=9)
    if any(meta[k] != v for k, v in checks.items()) or len(prompts) != 1:
        raise ValueError('批次汇总或评审提示词不一致')
    return results, meta, {r['case_id']: r for r in rows}


def compare(batch, source, out):
    h0, meta, raw = audit(batch)
    cases = load(source)
    if cases.keys() != h0.keys():
        raise ValueError('H0 与 SOTA 的案例 ID 集合不同')
    for key, (_, results) in cases.items():
        results['H0'] = h0[key]
    out.mkdir(exist_ok=True, parents=True)
    systems = ('H0', *SYSTEMS)
    valid = [k for k in cases if h0[k][0] in VALID]
    common = [k for k in valid if all(v[0] in VALID for v in cases[k][1].values())]
    with (DATA/'labels.csv').open() as f:
        sample = {r['case_ID'] for r in csv.DictReader(f)}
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
    write(out/'h0_cases.csv', ['case_ID', *systems, '四方共同集', '已抽样', *TAGS,
                               'H0均分', *METRICS, '终止状态', '生成tokens', '总秒数'], detail)
    header = ['范围', '系统', '总数', '无补丁或缺失', '证据不足', '可评', '达标', '达标率',
              '严格率', '优秀率', '均分', *METRICS]
    groups = [['全量', 'H0', *stats(cases)]]
    groups.extend(['共同集', s, *stats(common, s)] for s in systems)
    exceptions = Counter(raw[k]['termination'] for k in cases if h0[k][0] == MISSING)
    if exceptions != Counter(finish=1, agent_error=1) or meta['review_failed'] != 1:
        raise ValueError('本批次的未生成或未评审记录已改变，请复核异常说明')
    lines = ['# H0 与三套系统的静态评审对照', '',
             f"总达标率为 {meta['high_quality']}/{len(cases)}（{meta['high_quality_all']:.1%}）。"
             f"生成 {meta['generated']} 份补丁，逐份核对结果与最新评审中的补丁哈希字段、五项评分及汇总。"
             "汇总显示两例未生成补丁，分别为空补丁和 Agent 异常。另有一例评审证据不足。",
             '', f"每例平均生成消耗 {meta['mean_tokens']:,.0f} tokens，调用工具 {meta['mean_tool_calls']:.2f} 次，"
             f"含评审耗时 {meta['mean_seconds']:.1f} 秒。费用未记录。", '',
             '达标率以完整评分为分母，均分至少为 9。严格率另要求最低分至少为 8，优秀率要求五项均至少为 9。'
             '四方共同集只含均可评的案例。未统一重评，评审差异及样本选择可能影响比较。', '',
             table(header, groups), '', '## H0 与各系统逐例配对', '']
    pairs = []
    for s in SYSTEMS:
        keys = [k for k in valid if cases[k][1][s][0] in VALID]
        counts = Counter((h0[k][0], cases[k][1][s][0]) for k in keys)
        pairs.append([s, len(keys), counts[PASS,PASS], counts[PASS,FAIL], counts[FAIL,PASS],
                      counts[FAIL,FAIL]])
    lines += [table(['对手','双方可评','均达标','仅 H0 达标','仅对手达标','均未达标'], pairs),
              '', '## H0 按案例属性分组', '']
    strata = []
    for i in range(4):
        keys = [k for k in common if sum(cases[k][1][s][0] == PASS for s in SYSTEMS) == i]
        strata.append((f'其他系统 {i} 家达标', keys))
    strata.append(('此前抽样', with_sample))
    for tag in TAGS:
        values = sorted({t for row, _ in cases.values() for t in row[tag].split('、')})
        for v in values:
            groups.append([tag+' / '+v, 'H0', *stats([k for k in cases if v in cases[k][0][tag].split('、')])])
    cells = {}
    for scale in ('', *SCALES):
        for path in ('', *PATHS):
            if not (scale or path):
                continue
            keys = [k for k in valid if cases[k][0]['修改规模'].startswith(scale)
                    and cases[k][0]['调用路径类型'].startswith(path)]
            cells[scale,path] = keys
            strata.append((' '.join([scale,path]).strip(), keys))
    compact = []
    for label, keys in strata:
        v = stats(keys)
        compact.append([label, v[3], v[4], v[5], v[8], v[11]])
        groups.append([label, 'H0', *v])
    write(out/'h0_groups.csv', header, groups)
    lines += [table(['可评子集','案例','达标','达标率','均分','修复完整性'], compact), '']
    weights = {s: len(cells[s,'']) / len(valid) for s in SCALES}
    adjusted = [sum(weights[s]*rate(cells[s,p]) for s in SCALES) for p in PATHS]
    lines += [f'用全部可评案例的修改规模占比作为共同权重，分别加权单路径和多路径在各规模内的达标率，'
              f'得到 {adjusted[0]:.1%} 和 {adjusted[1]:.1%}。差距从 '
              f'{100*(rate(cells["",PATHS[0]])-rate(cells["",PATHS[1]])):.1f} 缩至 '
              f'{100*(adjusted[0]-adjusted[1]):.1f} 个百分点。单路径跨函数和跨文件子组分别只有 {len(cells[SCALES[1],PATHS[0]])} 和 {len(cells[SCALES[2],PATHS[0]])} 例，估计不稳定。',
              '', '报告采用已有的静态评审，四个系统的评分环境可能存在差异。']
    (out/'h0_report.md').write_text('\n'.join(lines)+'\n', encoding='utf8')


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('--batch', type=Path, default=DATA.parent/'experiments/batch')
    parser.add_argument('--source', type=Path, default=DATA.parent.parent/'total_cases.csv')
    parser.add_argument('--out', type=Path, default=DATA/'results')
    args = parser.parse_args()
    compare(args.batch, args.source, args.out)
