"""Recount all r1_e30_* revision and review receipts without invoking a model."""
import argparse
import json
import os
from collections import defaultdict
from pathlib import Path

from ..review_cache import complete
from .four_way import ARMS, read, selections, total, waiting
from .sota import table, write

STAGES = ('revision', 'review')
NUMBERS = ('requests', 'retries', 'request_errors', 'responses', 'valid_responses', 'tokens',
           'wait_seconds', 'seconds', 'cost')
STATS = tuple(f'{stage}_{name}' for stage in STAGES for name in NUMBERS)
COUNTS = ('generation_failed', 'edit_failed', 'review_failed', 'review_attempts',
          'cache_hits', 'scored', 'pending')
COLUMNS = ('run', 'case_id', 'sample', 'phase', 'pilot', 'termination', 'revision_status',
           *COUNTS, *STATS, 'result_path', 'review_paths', 'failure_index')


def details(log, receipts, attempts, issues):
    """Check logged HTTP counts against the usage objects of closed attempts."""
    requests = sum(r['usage']['requests'] for r in receipts)
    responses = sum(r['usage']['responses'] for r in receipts)
    observed = retries = errors = received = valid = 0
    if log.exists():
        with log.open(encoding='utf8') as stream:
            for number, line in enumerate(stream, 1):
                if not line.endswith('\n'):
                    break
                e = json.loads(line)
                if attempts is not None and e.get('attempt') not in attempts:
                    continue
                name, data = e['event'], e['data']
                if name == 'request':
                    observed += 1
                    retries += int(data['retry'] > 0)
                elif name == 'request_error':
                    errors += 1
                    code = f"HTTP {data['status_code']}" if isinstance(data, dict) else '网络错误'
                    issues.append((log, number, code))
                elif name == 'response':
                    received += 1
                    if data.get('status') == 'completed' and not data.get('error'):
                        valid += 1
                    else:
                        issues.append((log, number, '服务端未正常完成'))
    if (observed, received) != (requests, responses):
        raise ValueError(f'usage disagrees with request log: {log}')
    return dict(requests=requests, retries=retries, request_errors=errors, responses=responses,
                valid_responses=valid, tokens=sum(r['usage']['total'] for r in receipts),
                wait_seconds=waiting(log, requests, attempts), seconds=sum(r['seconds'] for r in receipts),
                cost=total(r['usage'].get('cost') for r in receipts))


def receipt(path, sample, final, pilot):
    result = read(path)
    folder, key = path.parent, path.parent.name
    if key != result['case_id']:
        raise ValueError(f'wrong case ID in {path}')
    review_paths = sorted(folder.glob('review-*.json'))
    reviews = [read(p) for p in review_paths]
    attempts = {int(p.stem.split('-')[1]) for p in review_paths}
    ref = result.get('refinement', {})
    status = ref.get('revision_status')
    issues = []
    failed = not result['generated']
    edit_failed = status in ('apply_failed', 'invalid_edit', 'empty_edit')
    if failed:
        reason = '空补丁' if result['termination'] == 'finish' else '生成异常'
        if 'invalid revision' in result.get('error', ''):
            reason = '修订格式异常，未生成'
        issues.append((path, None, reason))
    if edit_failed:
        error = ref.get('revision_error', '')
        reason = {'apply_failed': '补丁定位或应用失败', 'invalid_edit': '修订格式异常',
                  'empty_edit': '修订抵消整份草稿'}[status]
        if 'hunk has no changes' in error:
            reason = '修改块不含改动'
        elif 'context not found' in error:
            reason = '找不到修改上下文'
        issues.append((path, None, reason + '，已回退'))
    for p, review in zip(review_paths, reviews):
        if not complete(review):
            issues.append((p, None, '评审失败或证据不足'))
    row = dict(run=folder.parents[1].name, case_id=key, sample=sample, phase='最终' if final else '研发',
               pilot=pilot, termination=result['termination'], revision_status=status,
               generation_failed=int(failed), edit_failed=int(edit_failed),
               review_failed=sum(not complete(r) for r in reviews), review_attempts=len(reviews),
               cache_hits=sum(bool(r.get('cache_hit')) for r in reviews),
               scored=int(bool(reviews) and complete(reviews[-1])),
               pending=int(result['generated'] and not reviews), result_path=str(path),
               review_paths=' '.join(map(str, review_paths)))
    for stage, log, records, chosen in [('revision', 'trajectory.jsonl', [result], None),
                                        ('review', 'review.jsonl', reviews, attempts)]:
        usage = details(folder / log, records, chosen, issues)
        row.update({stage + '_' + k: v for k, v in usage.items()})
    row['failure_index'] = ' | '.join(f"{str(p)}{('#L'+str(n)) if n else ''} {why}" for p, n, why in issues)
    return row, issues


def summary(rows):
    return {field: total(row[field] for row in rows) for field in COUNTS + STATS}


def fmt(value):
    if value is None:
        return '—'
    return f'{value:,.2f}' if isinstance(value, float) else f'{value:,}'


def recount(folder, root=Path('experiments')):
    plan = read(folder / 'manifest.json')
    phases = selections(plan)
    final = {(run, key) for keys, runs in phases.values()
             for arm, run in runs.items() if arm in ARMS for key in keys}
    sample = {k: label for field, label in [('new30', '新增30'), ('regression', '原10')] for k in plan[field]}
    rows, failures, groups, open_runs = [], [], defaultdict(list), []
    for run in sorted(root.glob('r1_e30_*')):
        if not run.is_dir():
            continue
        for case in sorted(run.glob('cases/*')):
            if not case.is_dir():
                continue
            if case.name not in sample:
                raise ValueError(f'unexpected case in exp30: {case}')
            path = case / 'result.json'
            if not path.exists():
                open_runs.append(case)
                continue
            row, issues = receipt(path, sample[case.name], (run.name, case.name) in final, case.name in plan['pilot'])
            rows.append(row)
            groups[run.name, row['sample'], row['phase']].append(row)
            for p, n, why in issues:
                label = p.name + (f'#L{n}' if n else '')
                href = os.path.relpath(p, folder) + (f'#L{n}' if n else '')
                failures.append([run.name, row['sample'], row['phase'], case.name[:12], why, f'[{label}]({href})'])
        open_runs.extend(run.glob('interrupted-*'))

    final_rows = [r for r in rows if r['phase'] == '最终']
    dev_rows = [r for r in rows if r['phase'] == '研发']
    totals = [('全部', rows), ('最终', final_rows), ('研发', dev_rows)]
    all_stats = summary(rows)
    overall = {k: total(all_stats[s + '_' + k] for s in STAGES) for k in NUMBERS}
    use, errors = [], []
    for label, subset in totals + [(' / '.join(k), subset) for k, subset in groups.items()]:
        if not subset:
            continue
        stats = summary(subset)
        use.append([label, len(subset), *(fmt(stats[stage+'_'+k]) for stage in STAGES
                                          for k in ('requests', 'retries', 'valid_responses', 'tokens',
                                                    'wait_seconds', 'seconds'))])
        errors.append([label, *(stats[k] for k in COUNTS),
                       stats['revision_request_errors']+stats['review_request_errors']])
    top = []
    if rows:
        largest = max(rows, key=lambda r: r['revision_tokens'])
        matching = [r for r in rows if r['case_id'] == largest['case_id']]
        top = [f"修订 tokens 最高的案例为 `{largest['case_id'][:12]}`。跨 {len(matching)} 次实际修订，"
               f"共计 {fmt(sum(r['revision_tokens'] for r in matching))} tokens。", '']
    lines = ['# 本轮全部用量和失败记录', '',
             f"收到 {len(rows)} 份修订结果，最终组 {len(final_rows)}/{len(final)}，研发 {len(dev_rows)}。"
             f"共发出 {fmt(overall['requests'])} 次请求，含 {overall['retries']} 次重试。"
             f"服务端正常完成 {fmt(overall['valid_responses'])} 次，记录 {fmt(overall['tokens'])} tokens。"
             f"累计等待 {fmt(overall['wait_seconds'])} 秒，累计耗时 {fmt(overall['seconds'])} 秒。"
             + ('未配置完整价格，费用未知。' if overall['cost'] is None else f"费用合计 {overall['cost']:.6f}。"), '',
             '按实验编号和案例目录计一次，含所有已归档评审尝试。最终组按当前名单的 runs 和 regression_run 判定，'
             '其余均归入研发。A1 首批 6 例只计一次。H0 和上轮 C2 已有消耗不计入本轮。'
             '仅统计已落盘的修订结果和评审回执。', '', *top,
             '## 请求与时间', '',
             '请求含重试，响应按服务端 completed 统计，后续编辑或评分仍可能失败。'
             '等待按每次请求到响应或请求错误的时间差累加，已包含在阶段耗时内。'
             '并行任务耗时相加，不能当作实际经过时间。— 表示缺失。', '',
             table(['范围', '修订数', *[f'{stage}{name}' for stage in ('修订', '评审')
                     for name in ('请求', '重试', '响应', ' tokens', '等待秒', '耗时秒')]], use), '',
             '## 失败与缓存', '',
             '无补丁包含生成异常与空补丁。编辑失败回退原稿后可继续评审。'
             '评审失败按尝试计数，可评按最后一份回执判断。请求错误单独统计，重试成功仍保留错误记录。', '',
             table(['范围', '无补丁', '编辑失败', '评审失败', '评审尝试', '缓存命中', '可评', '待评', '请求错误'], errors), '',
             '## 失败索引', '',
             table(['实验', '样本', '阶段', '案例', '原因', '回执或日志'], failures) if failures else '未观察到失败。', '']
    if open_runs:
        lines += ['## 尚无完整修订回执', '', '以下目录未计入用量。', '',
                  *(f'- `{p}`' for p in open_runs), '']
    lines += ['[逐例成本与完整索引](costs.csv)保留实验编号、案例 ID、计数和相对项目根目录的记录路径。'
              '从项目根目录执行 `PYTHONPATH=src python -m experiments.analysis.exp30_costs` 可重算。', '']
    write(folder / 'costs.csv', COLUMNS, ([r[k] for k in COLUMNS] for r in rows))
    (folder / 'costs.md').write_text('\n'.join(lines), encoding='utf8')
    print(lines[2])
    return rows


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('folder', type=Path, nargs='?', default=Path('analysis/route1/exp30'))
    recount(parser.parse_args().folder)
