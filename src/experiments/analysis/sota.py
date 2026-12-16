"""Offline comparison of the three existing review datasets."""
import argparse
import csv
import hashlib
import re
from collections import Counter, defaultdict
from pathlib import Path
from statistics import mean

DATA = Path.cwd() / 'analysis'
SYSTEMS = ('kpatchagent', 'ksan2patch', 'codex_experiment')
METRICS = ('根因修复', '语义正确性', '修复完整性', '回归安全性', '并发与资源安全')
TAGS = ('修改规模', '调用路径类型', '根因类型', '并发复杂度')
MISSING, PARTIAL, FAIL, PASS = '缺失', '证据不足', '未达标', '达标'


def parse(value):
    if value == '-':
        return MISSING, (None,) * 5
    prefix, body = value.removesuffix('）').split('（')
    scores = tuple(None if x == PARTIAL else int(x) for x in body.split('、'))
    if len(scores) != 5 or any(x is not None and not 1 <= x <= 10 for x in scores):
        raise ValueError(value)
    if None in scores:
        expected, status = '不计算', PARTIAL
    else:
        avg = mean(scores)
        status = PASS if avg >= 9 else FAIL
        expected = ('成功/' if status == PASS else '') + f'{avg:.1f}'
    if prefix != expected or not value.endswith('）'):
        raise ValueError(value)
    return status, scores


def load(source):
    cases = {}
    with source.open(encoding='utf-8-sig', newline='') as f:
        for row in csv.DictReader(f):
            key = row['case_ID']
            if key in cases or not re.fullmatch('[0-9a-f]{40}', key):
                raise ValueError(key)
            results = {}
            for system in SYSTEMS:
                status, scores = parse(row[system])
                if status != MISSING:
                    path = source.parent / system / 'report/patch_equivalence' / (key + '.txt')
                    raw = path.read_text(encoding='utf8')
                    for metric, score in zip(METRICS, scores):
                        matches = re.findall(r'^\|\s*' + metric + r'\s*\|\s*(\d+|证据不足)\s*\|', raw, re.M)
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
        tier = str(statuses.count(PASS)) if complete else '不完整'
        strata[tier].append(key)
        detail.append([key, *statuses, tier, *(row[t] for t in TAGS)])
        labels = [('全量', '全部')]
        if complete:
            labels.append(('共同集', '全部'))
            labels.append(('共同集路径', row['调用路径类型'][:3]))
            labels.append(('共同集规模', row['修改规模']))
        for tag in TAGS:
            for val in set(row[tag].split('、')):
                labels.append((tag, val))
            if tag == '调用路径类型':
                labels.append(('路径分组', row[tag][:3]))
        for group, value in labels:
            for name, record in results.items():
                groups[group, value, name].append(record)
    write(out/'cases.csv', ['case_ID', *SYSTEMS, '共同集达标系统数', *TAGS], detail)
    header = ['系统','案例','缺失','证据不足','可评','达标','达标率','严格率','优秀率','均分',*METRICS]
    stats = {k: summary(v) for k, v in sorted(groups.items())}
    write(out/'groups.csv', ['分层','取值',*header], [[*k,*v] for k,v in stats.items()])
    for group in ('全量','共同集'):
        for name in SYSTEMS:
            records = groups[group,'全部',name]
            for i, metric in enumerate(METRICS):
                freq = Counter(s[i] for state,s in records if state != MISSING)
                distribution.append([group,name,metric,freq[None],*[freq[j] for j in range(1,11)]])
    write(out/'scores.csv', ['范围','系统','指标','证据不足',*range(1,11)], distribution)
    lines = ['# 三套系统的静态补丁评审', '', '[本批结果解读与实验建议](../README.md#本批结果解读)', '',
             f'共 {len(cases)} 个唯一 case_ID。按指标核对原始评审与 CSV。缺失和证据不足均不计入均分及达标率分母，单项分布保留部分可评记录。仅反映评审结果，未验证运行效果。',
             '', '达标要求均分 ≥ 9。严格率另要求最低分 ≥ 8，优秀率要求五项均 ≥ 9。']
    for group in ('全量','共同集'):
        lines.extend(['','## '+group,'',table(header,[[s,*stats[group,'全部',s]] for s in SYSTEMS])])
    lines += ['', '共同集仅含三方五项评分均完整的案例。各系统面对相同案例，但样本可能偏向容易获得补丁的任务。','',
              table(['达标系统数','3','2','1','0','不完整'],[['案例数',*[len(strata[k]) for k in ('3','2','1','0','不完整')]]]),
              '', '## 各系统可评分案例中的达标数 / 可评数', '',
              '各格分母可能不同。根因按多标签拆分，同一案例可出现多次。此处仅展示至少 20 个案例的根因，完整结果见 groups.csv。','']
    rows = []
    for tag,val in sorted({k[:2] for k in stats if k[0] in ('修改规模','并发复杂度','路径分组','根因类型')}):
        if tag == '根因类型' and stats[tag,val,SYSTEMS[0]][0] < 20:
            continue
        row = [tag,val]
        for s in SYSTEMS:
            v = stats[tag,val,s]
            row.append(f'{v[4]}/{v[3]} ({v[5]})')
        rows.append(row)
    lines.append(table(['维度','标签',*SYSTEMS],rows))
    lines += ['', '## 共同集内的对照', '']
    paired = []
    for tag in ('共同集路径', '共同集规模'):
        for val in sorted({k[1] for k in stats if k[0] == tag}):
            values = [stats[tag,val,s] for s in SYSTEMS]
            paired.append([val,values[0][3],*[f'{v[4]} ({v[5]})' for v in values]])
    lines.append(table(['标签','共同案例',*SYSTEMS],paired))
    sample = []
    codes = Counter()
    with (DATA/'labels.csv').open(encoding='utf8') as f:
        labels = {(r['case_ID'], r['系统']): (r['主标签'], r['评审摘要'])
                  for r in csv.DictReader(f)}
    for tier,size in [('2',12),('1',4),('0',4)]:
        keys = sorted(strata[tier], key=lambda x:hashlib.sha256(x.encode()).digest())
        for key in keys[:size]:
            results = cases[key][1]
            passed = '/'.join(s for s in SYSTEMS if results[s][0] == PASS)
            for s in SYSTEMS:
                state,scores = results[s]
                if state != FAIL:
                    continue
                code,note = labels.get((key,s),('待复核',''))
                codes[code] += 1
                sample.append([key,s,passed,mean(scores),*scores,code,note,
                               f'{s}/report/patch_equivalence/{key}.txt'])
    write(out/'sample.csv',['case_ID','系统','同例达标系统','均分',*METRICS,'主标签','评审摘要','评审相对数据根路径'],sample)
    lines += ['', '## 评审归因抽样','',
              '在共同集中按 case_ID 的 SHA-256 升序，从两家、一家、零家达标层分别取前 12、4、4 例。重点观察结果分歧。每份未达标评审只记一个主要标签，详见 sample.csv。抽样比例不代表总体，多个系统可能对应同一案例。',
              '',table(['标签','评审数','涉及案例数'],[[k,n,len({r[0] for r in sample if r[-3]==k})] for k,n in codes.most_common()])]
    lines += ['', 'F2 为定位范围过窄，F3 为未恢复安全不变量，F4 为路径遗漏，F5 为失败清理或回滚遗漏，F6 为时序问题，F7 为锁或并发问题，F11 为额外修改导致回归。保留判断表示现有评审未明确证明实质错误。',
              '', '标签来自已有评审意见的模型阅读与归纳，未独立验证补丁，也无法据此推断生成时模型看过哪些信息。未观察到的类别不能据此排除。']
    (out/'report.md').write_text('\n'.join(lines)+'\n',encoding='utf8')


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('--source',type=Path,default=DATA.parent.parent/'total_cases.csv')
    parser.add_argument('--out',type=Path,default=DATA/'results')
    args = parser.parse_args()
    analyze(args.source,args.out)
