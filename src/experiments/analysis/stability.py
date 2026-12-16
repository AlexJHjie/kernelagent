"""Offline, within-patch statistics for a frozen three-repeat study."""
import argparse
import json
from collections import Counter
from itertools import combinations
from math import sqrt
from pathlib import Path
from statistics import mean, stdev

from ..evaluation import DIMENSIONS
from ..review_cache import complete, effective, inputs, key_for, profile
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
        stats.append(['均分' if field=='average' else field,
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
            result = json.loads((folder/'review-000001.json').read_text())
            if (not result['cache_bypass'] or result['cache_hit']
                    or result['cache_key'] != item['key']
                    or key_for(snapshot,*inputs(folder)) != item['key']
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
            rows.append([key[:8],item['original'],*values,'—','—','—','不可评'])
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
                     '翻转' if flip else '一致'])
    out.mkdir(parents=True,exist_ok=True)
    write(out/'reviews.csv',['case_ID','历史分层','历史均分','轮次','有效','均分',*DIMENSIONS,
          '请求数','搜索数','评审tokens','耗时秒','response_id','patch_sha256','错误'],raw)
    if not groups:
        raise ValueError('no complete triplets')
    stats, agree, pair_agree, pairs = summarize(groups,threshold)
    header = ['案例前缀','历史均分','第 1 次','第 2 次','第 3 次','标准差','极差','达标次数','判定']
    metrics = ['指标','平均标准差','合并标准差','最大标准差','平均极差','最大极差','三次同分例数']
    write(out/'cases.csv',header,rows)
    write(out/'metrics.csv',metrics,stats)
    write(out/'within_patch.csv',['case_ID','指标','第1次','第2次','第3次','均值','样本标准差','极差'],patch_stats)
    params = snapshot['expected']
    report = [
        '# P0 评审稳定性实验','',
        f'从 {manifest["source"]} 的历史完整评审中分层抽取 {len(cases)} 份补丁，'
        f'每份重新评审 {ROUNDS} 次。有效 {valid}/{len(raw)}，完整三评 {len(groups)} 组。'
        f'独立响应 ID 共 {len(ids)} 个。历史评分只用于分层，不进入统计。','',
        f'以均分 ≥ {threshold:g} 判定达标。三次结论一致 {agree}/{len(groups)}'
        f'（{pct(agree,len(groups))}），两两一致 {pair_agree}/{pairs}（{pct(pair_agree,pairs)}）。'
        f'历史均分位于 [8.6, 9.4) 的 {near} 例中，{flipped_near} 例跨过阈值。','',
        table(header,rows),'',
        f'补充对照中，历史判定与本次三评多数结论不同的有 {len(historical_changes)}/{len(groups)} 例。'
        + ('涉及 ' + '、'.join(historical_changes) + '。' if historical_changes else '')
        + '历史评分未计入本次三评的一致率。短期重复性不能保证跨批次结果相同。','',
        '## 各维度在同一补丁上的波动','',table(metrics,stats),'',
        '对每份补丁的三次评分计算样本标准差（分母为 2）与极差。平均标准差取各组标准差的算术平均，'
        '合并标准差取组内方差平均值的平方根。两两一致率统计每组三个评分对，同组评分对不独立。'
        '缺少完整评分的组不计入上述统计。','',
        '## 实验条件','',
        f'- 固定模型 {params["model"]}，推理强度 {params["reasoning_effort"]}，'
        f'回执 temperature 为 {params["temperature"]}，top_p 为 {params["top_p"]}。'
        '每次新建会话，跳过本地评审缓存的读取和写入，保留原有网页搜索策略。',
        f'- 按历史分段从低到高抽取 1、2、1、2、2、2 例，分界为 4、7、8.6、9、9.4。'
        f'种子 {manifest["seed"]}，按含分组命名空间的 SHA-256 排序。每次核验补丁、提交、参考链接、提示词与参数。',
        f'- 在 {len(searches)} 份三评完整的补丁中，{sum(len(set(x))>1 for x in searches)} 份的搜索调用次数随轮次变化。'
        '工具调用次数相同也不能保证证据相同。',
        '- 指标反映整套评审流程的重复性。网页内容与搜索结果没有冻结，无法单独归因于模型采样。'
        '这是小样本分层实验，不能推断全量一致率或评分正确性。',
        f'- 失败记录共 {sum(failures.values())} 次。详见[逐次评分](reviews.csv)和[各补丁分项波动](within_patch.csv)。',
    ]
    (out/'report.md').write_text('\n'.join(report)+'\n',encoding='utf-8')


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('root',type=Path)
    parser.add_argument('out',type=Path)
    args = parser.parse_args()
    analyze(args.root,args.out)
