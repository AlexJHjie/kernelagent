"""Aggregate review-based H0 annotations without rerunning the agent or reviewer."""
import argparse
import csv
import hashlib
import json
from collections import Counter
from pathlib import Path

from .h0 import DATA, SCALES, audit
from .sota import FAIL, METRICS, PASS, pct, table, write

BATCH = DATA.parent / 'experiments/batch'
NEAR = '接近阈值'
CATEGORIES = {
    'F1': ('修复目标与评审根因不一致', '对照根因假设与报告证据'),
    'F2': ('定位范围过窄', '核对局部与公共层的职责'),
    'F3': ('未恢复必要约束', '陈述修改后应始终满足的条件'),
    'F4': ('遗漏其他路径', '核对同一约束涉及的其他处理路径'),
    'F5': ('异常、回滚或清理遗漏', '检查各失败阶段的清理责任'),
    'F6': ('状态更新顺序不符', '核对状态变化顺序'),
    'F7': ('锁或并发问题', '复核同步要求'),
    'F8': ('资源生命周期问题', '复核资源所有权与释放时机'),
    'F9': ('疑似构建或应用问题', '单独记录实际构建结果'),
    'F10': ('验证不足导致的失败', '区分未验证与验证失败'),
    'F11': ('额外修改造成回归', '核对合法输入行为是否保留'),
    'F12': ('工具失败或信息不足导致的失败', '复查工具记录及缺失证据'),
    '语义': ('接口或返回行为差异', '单独核对接口契约'),
    '其他': ('诊断或额外开销', '复核是否构成实质差异'),
    NEAR: ('五项均至少 8 分', '优先复核评审尺度'),
}


def read_index(path):
    with path.open(encoding='utf-8-sig', newline='') as stream:
        rows = list(csv.DictReader(stream))
    index = {row['case_ID']: row for row in rows}
    if len(index) != len(rows):
        raise ValueError(f'重复案例 {path}')
    return index


def validate(label, scores, review_bytes):
    code = label['主标签']
    if (code not in CATEGORIES or (code == NEAR) != (min(scores) >= 8)
            or not label['评审摘要'].strip()
            or hashlib.sha256(review_bytes).hexdigest() != label['review_sha256']):
        raise ValueError(f"需复核标注 {label['case_ID']}")
    return code


def analyze(batch, index, out, labels_path):
    results, _, _ = audit(batch)
    cases = read_index(index)
    labels = read_index(labels_path)
    failed = {k for k, (state, _) in results.items() if state == FAIL}
    if labels.keys() != failed or cases.keys() != results.keys():
        raise ValueError('标注或案例索引与评审批次不符')
    counts = Counter()
    scales = Counter()
    codex = Counter()
    detail = []
    for key, (state, scores) in results.items():
        case = cases[key]
        if case['H0'] != state or case['修改规模'] not in SCALES:
            raise ValueError(key)
        if state != FAIL:
            continue
        folder = batch/'cases'/key
        review = sorted(folder.glob('review-*.json'))[-1]
        code = validate(labels[key], scores, review.read_bytes())
        final = json.loads((folder/'final_response.json').read_text())
        calls = [json.loads(line) for line in (folder/'tool_calls.jsonl').read_text().splitlines()]
        tools = Counter(e['data']['name'] for e in calls if e['event'] == 'call')
        scale = case['修改规模']
        counts[code] += 1
        scales[scale,code] += 1
        if case['codex_experiment'] == PASS:
            codex[code] += 1
        detail.append([key, scale, case['codex_experiment'], code, labels[key]['评审摘要'],
                       CATEGORIES[code][1], *scores, ' / '.join(final['files']),
                       json.dumps(dict(tools), sort_keys=True), str(review.relative_to(batch))])
    out.mkdir(parents=True, exist_ok=True)
    write(out/'h0_attribution.csv', ['case_ID','修改规模','Codex','主标签','评审摘要',
          '建议复核项',*METRICS,'Agent报告文件','工具调用次数分布','批次内评审文件'], detail)
    rows = [[code, desc, counts[code], *[scales[s,code] for s in SCALES], codex[code]]
            for code, (desc, _) in CATEGORIES.items()]
    lines = ['# H0 未达标案例归因', '',
             f'逐例整理 {len(failed)} 份有完整评分且均分低于 9 的评审。另有两例未生成补丁、一例证据不足，'
             '均未列入补丁归因。每份评审只记一个主标签，最后一列是前三个规模分组中的子集。','',
             table(['主标签','含义','合计',*SCALES,'其中 Codex 达标'],rows), '',
             '## 修复范围遗漏的证据', '',
             '狭义只计 F4。扩展口径加入 F2，排除单独归入 F5 的异常与清理问题，避免事后把所有不完整修复都归为范围问题。', '']
    scope = []
    for title, sizes in [('全部', SCALES), ('单函数', SCALES[:1]), ('跨函数及跨文件', SCALES[1:])]:
        totals = Counter({k: sum(scales[s,k] for s in sizes) for k in CATEGORIES})
        n = totals.total()
        broad = totals['F2'] + totals['F4']
        scope.append([title,n,totals['F1'],totals['F4'],broad,pct(broad,n),pct(broad,n-totals[NEAR])])
    lines += [table(['范围','未达标','F1','F4','F2 + F4','占未达标','排除接近阈值后'],scope), '',
              f'Codex 达标而 H0 未达标的 {codex.total()} 例中，有 {codex[NEAR]} 例五项均不低于 8，'
              f'有 {codex["F2"]+codex["F4"]} 例归为 F2 或 F4。仅按达标数比较可能放大细微差异。','',
              '## 证据与限制','',
              '标注由模型依据原始评审理由归纳。F1 另对照 Agent 最终报告的 cause 字段，只表示目标不一致，'
              '尚不能排除评审基准与实际任务不一致。工具调用量与文件名来自记录，不能证明 Agent 理解了哪些信息。'
              '每例可沿 CSV 中的评审路径查看 reasons，同目录的 final_response.json 和 tool_calls.jsonl 可用于复核。','',
              '先分出五项均至少为 8 的记录，其余按最直接的评审意见归类。目标完全不同记 F1，局部代替公共层记 F2，'
              '同一目标缺少关键约束记 F3，遗漏并列路径记 F4，失败清理优先记 F5。'
              '接口差异与其他未匹配项单列。单标签会低估次要问题。分层依赖原表的修改规模标签。','',
              '本批未实编或动态验证。F9 仅是评审提示的疑点。F10、F12 没有足够证据归为主因，零计数不代表能力完备。'
              '本轮已使用全批结果进行探索，后续确认性评估应使用独立数据。']
    (out/'h0_attribution.md').write_text('\n'.join(lines)+'\n', encoding='utf8')


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('--batch', type=Path, default=BATCH)
    parser.add_argument('--index', type=Path, default=DATA/'results/h0_cases.csv')
    parser.add_argument('--out', type=Path, default=DATA/'results')
    parser.add_argument('--labels', type=Path, required=True, help='labels matched to this batch by review hash')
    args = parser.parse_args()
    analyze(args.batch, args.index, args.out, args.labels)
