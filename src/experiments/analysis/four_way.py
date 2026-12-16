"""Offline four-arm comparison from frozen trial IDs and per-case receipts.

Run from the project root with manifest.json and an output directory. The
optional pilot_runs map preserves the initial trial after a version change.
Only --pilot reads these IDs. A missing final result is never backfilled.
"""
import argparse
import csv
import json
import re
from collections import Counter
from datetime import datetime
from pathlib import Path
from statistics import mean

from ..review_cache import effective
from .diagnostics import strict
from .paired_revision import FIELDS, archive, cell, read
from .sota import METRICS, MISSING, parse, table, write

ARMS = ('A', 'B', 'C', 'D')
C2 = 'r1_guard_c2'
STRATEGIES = {'combo': '组合', 'single': '单条', 'source': '仅源码', 'keep': '保留原稿', 'unknown': '无决策记录'}
MEASURES = ('average', '修复完整性', '回归安全性')
USAGE = ('requests', 'tokens', 'wait_seconds', 'seconds', 'generation_cost',
         'review_requests', 'review_tokens', 'review_wait_seconds', 'review_seconds', 'review_cost')
COLUMNS = ('phase', 'case_id', 'arm', 'pilot', *FIELDS,
           'target_commit', 'model', 'reasoning_effort', 'prompt_sha256', 'mode',
           'strategy', 'reason', 'observations', 'source_sha256', 'assessment', 'changed',
           'outcome', 'wait_seconds', 'generation_cost', 'review_attempts', 'review_cache_hits',
           'review_requests', 'review_tokens', 'review_wait_seconds', 'review_cost',
           'patch_path', 'result_path', 'refinement_path', 'review_path', 'trajectory_path')


def selections(plan, pilot=False):
    for field, size in [('new30', 30), ('pilot', 6), ('regression', 10)]:
        ids = plan.get(field)
        if (not isinstance(ids, list) or len(ids) != size or
                any(not isinstance(k, str) or not re.fullmatch('[a-f0-9]{40}', k) for k in ids)
                or len(set(ids)) != size):
            raise ValueError(f'{field} must contain {size} unique full case IDs')
    if set(plan['regression']) & set(plan['new30']) or not set(plan['pilot']) <= set(plan['new30']):
        raise ValueError('expected disjoint new and regression IDs, with pilot inside new30')

    owners = {'batch': 'H0', C2: 'C2'}

    def check(arm, name):
        if (not isinstance(name, str) or not re.fullmatch('[a-zA-Z0-9][a-zA-Z0-9_.-]*', name)
                or owners.setdefault(name, arm) != arm):
            raise ValueError('use a separate, valid experiment ID for each arm')

    for field in ('runs', 'pilot_runs'):
        if field == 'pilot_runs' and field not in plan:
            continue
        runs = plan.get(field)
        if not isinstance(runs, dict) or set(runs) != set(ARMS):
            raise ValueError(f'{field} must map A/B/C/D to experiment IDs')
        for arm, name in runs.items():
            check(arm, name)
    regression = plan.get('regression_run', plan['runs']['D'])
    check('D', regression)
    runs = plan.get('pilot_runs', plan['runs']) if pilot else plan['runs']
    phase = 'pilot' if pilot else 'new30'
    selected = {phase: (plan[phase], {'H0': 'batch', **{a: runs[a] for a in ARMS}})}
    if not pilot:
        selected['regression'] = (plan['regression'], {'H0': 'batch', 'C2': C2, 'D': regression})
    return selected


def waiting(path, requests, attempts=None):
    """Sum request→response/error intervals. Never impute missing times."""
    if requests == 0:
        return 0
    if requests is None or not path.exists():
        return None
    start, count, seconds = None, 0, 0.
    with path.open(encoding='utf8') as log:
        for line in log:
            if not line.endswith('\n'):  # concurrent writer
                break
            item = json.loads(line)
            if attempts is not None and item.get('attempt') not in attempts:
                continue
            if item['event'] == 'request':
                if start is not None:
                    return None
                start = datetime.fromisoformat(item['time'])
            elif item['event'] in ('response', 'request_error'):
                if start is None:
                    return None
                elapsed = (datetime.fromisoformat(item['time']) - start).total_seconds()
                if elapsed < 0:
                    return None
                seconds += elapsed
                count += 1
                start = None
    return round(seconds, 6) if start is None and count == requests else None


def total(values):
    values = list(values)
    return None if None in values else sum(values)


def enrich(row, project, key, lock):
    folder = project / 'experiments' / row['experiment'] / 'cases' / key
    data = read(folder / 'result.json')
    ref = data.get('refinement', {})
    history = ref.get('history', {})
    paths = sorted(folder.glob('review-*.json'))
    attempts = [read(path) for path in paths]
    if paths:
        last = attempts[-1]
        if (last.get('success') and not last.get('cache_hit') and lock.get('response')
                and effective(last.get('raw') or {}) != lock['response']):
            raise ValueError(f'P0 response mismatch in {folder}')
        row['review_path'] = str(paths[-1].relative_to(project))
    for field, name in [('patch_path', 'candidate.patch'), ('result_path', 'result.json'),
                        ('refinement_path', 'refinement.json'), ('trajectory_path', 'trajectory.jsonl')]:
        if (folder / name).exists():
            row[field] = str((folder / name).relative_to(project))
    for field in ('target_commit', 'model', 'reasoning_effort', 'prompt_sha256'):
        row[field] = data.get(field)
    row.update(mode=ref.get('mode'), strategy=history.get('strategy'), reason=history.get('reason'),
               observations=' | '.join(history.get('observations', [])),
               source_sha256=history.get('source_sha256'), assessment=ref.get('assessment', {}).get('decision'),
               generation_cost=data['usage'].get('cost'), review_attempts=len(attempts),
               review_cache_hits=sum(bool(a.get('cache_hit')) for a in attempts),
               wait_seconds=waiting(folder / 'trajectory.jsonl', row['requests']))
    for field, value in [('requests', 'requests'), ('tokens', 'total'), ('cost', 'cost')]:
        row['review_' + field] = total(a.get('usage', {}).get(value) for a in attempts)
    row['review_wait_seconds'] = waiting(folder / 'review.jsonl', row['review_requests'],
                                         {int(p.stem.split('-')[1]) for p in paths})


def validate(key, rows):
    # Earlier C2 may use a different editor and context. It is a frozen comparator.
    revisions = {a: rows[a] for a in ARMS if a in rows and rows[a].get('patch_sha256')}
    for field in ('model', 'reasoning_effort', 'common_evidence_sha256', 'source_sha256'):
        values = {r[field] for a, r in revisions.items() if a != 'A' or field != 'source_sha256'}
        if len(values) > 1:
            raise ValueError(f'{field} differs for {key}')
    for arm, row in revisions.items():
        selected = row['selected'].split()
        strategy = row['strategy']
        if (len(selected) > {'A': 0, 'B': 0, 'C': 1, 'D': 2}[arm]
                or len(set(selected)) != len(selected)
                or (strategy and strategy not in ('combo', 'single', 'source', 'keep'))
                or (strategy == 'combo' and len(selected) < 2)
                or (strategy == 'single' and len(selected) != 1)
                or (strategy in ('source', 'keep') and selected)):
            raise ValueError(f'inconsistent history selection for {key} {arm}')
    if ('C' in revisions and 'D' in revisions and
            revisions['C']['selected'].split() != revisions['D']['selected'].split()[:1]):
        raise ValueError(f'C and D start with different sources for {key}')


def outcome(row, base):
    if not row.get('patch_sha256'):
        return row['status']
    if row['changed']:
        if 'average' not in row or 'average' not in base:
            return '已改待核分'
        return '已改提分' if row['average'] > base['average'] else '已改未提分'
    return {'apply_failed': '编辑失败', 'keep': '模型保留', 'abstain': '机制保留',
            'empty_edit': '完全撤销回退', 'invalid_edit': '格式错误回退',
            'applied': '应用后未变'}.get(row['revision_status'], '未变')


def case(project, key, runs, codex, lock):
    rows, identical = {}, {}
    for arm, name in runs.items():
        draft = rows.get('H0', {}).get('patch_sha256')
        row = archive(project / 'experiments', name, key, draft, lock['request_profile']['prompt_sha256'])
        if row.get('status') != MISSING:
            enrich(row, project, key, lock)
        if 'average' in row:
            source = identical.setdefault(row['patch_sha256'], row)
            row.update(score_source=source['experiment'], average=source['average'],
                       **{m: source[m] for m in METRICS})
        if arm != 'H0':
            if row.get('patch_sha256'):
                row['changed'] = row['patch_sha256'] != draft
            row['outcome'] = outcome(row, rows['H0'])
        rows[arm] = row
    validate(key, rows)
    state, scores = parse(codex.get(key, '-'))
    external = dict(experiment='codex_experiment', status=state, **dict(zip(METRICS, scores)))
    if None not in scores:
        external.update(average=mean(scores), score_source='total_cases.csv')
    rows['Codex'] = external
    for row in rows.values():
        if 'average' in row:
            row['strict'] = strict(row)
            row['status'] = '严格达标' if row['strict'] else '未达标'
    return rows


def metrics(rows):
    valid = [r for r in rows if 'strict' in r]
    return dict(valid=len(valid), strict=sum(r['strict'] for r in valid),
                **{m: mean(r[m] for r in valid) if valid else None for m in MEASURES})


def contrast(cases, left, right):
    matched = [(r[left], r[right]) for r in cases.values() if 'strict' in r[left] and 'strict' in r[right]]
    before, after = (metrics([pair[i] for pair in matched]) for i in (0, 1))
    gains = sum(not a['strict'] and b['strict'] for a, b in matched)
    losses = sum(a['strict'] and not b['strict'] for a, b in matched)
    return dict(total=len(cases), pairs=len(matched), before=before, after=after, gains=gains, losses=losses,
                net=gains-losses, crossed=sum(a['修复完整性'] < 8 <= b['修复完整性'] for a, b in matched),
                dropped=sum(b['修复完整性'] < 8 <= a['修复完整性'] for a, b in matched),
                delta={m: after[m] - before[m] if matched else None for m in MEASURES})


def consumption(rows):
    actual = [r for r in rows if r.get('result_path')]
    return dict(records=len(actual), review_attempts=sum(r['review_attempts'] for r in actual),
                cache_hits=sum(r['review_cache_hits'] for r in actual),
                **{field: total(r.get(field) for r in actual) if actual else None for field in USAGE})


def summarize(phase, cases, runs):
    regression = phase == 'regression'
    summary = dict(total=len(cases), runs=runs, arms={}, usage={}, strategies={}, outcomes={})
    for arm in (*runs, 'Codex'):
        rows = [r[arm] for r in cases.values()]
        summary['arms'][arm] = dict(metrics(rows), status=Counter(r['status'] for r in rows))
        if arm in ARMS:
            summary['usage'][arm] = consumption(rows)
            summary['outcomes'][arm] = Counter(r['outcome'] for r in rows)
    pairs = [('C2', 'D')] if regression else [('H0', 'A'), ('A', 'B'), ('B', 'C'), ('C', 'D'), ('A', 'D')]
    pairs += [('H0', 'D'), ('Codex', 'D')]
    summary['paired'] = {b + '-' + a: contrast(cases, a, b) for a, b in pairs}
    if regression:
        passed = {k: r['D'].get('strict') for k, r in cases.items() if r['C2'].get('strict')}
        summary['retention'] = dict(previous=len(passed), retained=sum(v is True for v in passed.values()),
                                    lost=sum(v is False for v in passed.values()),
                                    missing=sum(v is None for v in passed.values()))
        summary['previously_failed'] = [k for k, r in cases.items() if r['C2'].get('strict') is False]
    else:
        complete = {k: r for k, r in cases.items() if all('strict' in r[a] for a in runs)}
        summary['complete_ids'] = list(complete)
        summary['complete_pairs'] = {b + '-' + a: contrast(complete, a, b) for a, b in pairs if a != 'Codex'}
    for key in STRATEGIES:
        subset = {k: r for k, r in cases.items() if (r['D'].get('strategy') or 'unknown') == key}
        previous = 'C2' if regression else 'C'
        summary['strategies'][key] = dict(total=len(subset), changed=sum(bool(r['D'].get('changed'))
                                                                          for r in subset.values()),
                                           **{'D-H0': contrast(subset, 'H0', 'D'),
                                              'D-' + previous: contrast(subset, previous, 'D')})
    return summary


def number(value):
    return '—' if value is None else f'{value:.2f}' if isinstance(value, float) else value


def pair_table(pairs):
    rows = []
    for label, item in pairs.items():
        left, right = item['before'], item['after']
        row = [label, f"{item['pairs']}/{item['total']}"]
        if item['pairs']:
            row += [f"{left['strict']} → {right['strict']}",
                    f"{item['gains']} / {item['losses']} / {item['net']:+d}",
                    f"{item['crossed']} / {item['dropped']}"]
            row += [f"{left[m]:.2f} → {right[m]:.2f} ({item['delta'][m]:+.2f})" for m in MEASURES]
        else:
            row += ['—'] * 6
        rows.append(row)
    return table(['对照', '配对', '严格达标', '新增 / 退步 / 净增', '完整性过 8 / 跌破', '均分', '完整性', '回归安全性'], rows)


def section(phase, cases, stats):
    title = {'pilot': '试跑 6 例', 'new30': '新增 30 例', 'regression': '原 10 例回归'}[phase]
    lines = ['## ' + title, '',
             table(['组', '可评', '严格达标', '均分', '完整性', '回归安全性'],
                   [[arm, f"{s['valid']}/{len(cases)}", s['strict'] if s['valid'] else '—',
                     *(number(s[m]) for m in MEASURES)] for arm, s in stats['arms'].items()]), '',
             pair_table(stats['paired']), '']
    if phase == 'regression':
        old = stats['retention']
        lines += [f"上轮达标 {old['previous']} 例，D 保住 {old['retained']} 例，退步 {old['lost']} 例，"
                  f"缺评 {old['missing']} 例。", '']
        for key in stats['previously_failed']:
            rows = cases[key]
            lines.append(f"- 上轮未达标 {key[:10]}，C2 {cell(rows['C2'])} → D {cell(rows['D'])}")
        lines.append('')
    else:
        count = len(stats['complete_ids'])
        lines += [f'H0 与 A/B/C/D 均有完整评分的案例共 {count}/{len(cases)} 例。', '']
        if 0 < count < len(cases):
            lines += ['仅限这批共同样本的对照如下。', '', pair_table(stats['complete_pairs']), '']
    previous = 'C2' if phase == 'regression' else 'C'
    groups = stats['strategies']
    lines += ['### D 实际提供的材料', '',
              table(['材料', '例数', '改动草稿', '与 H0 可评对', '相对 H0 净增', f'与 {previous} 可评对',
                     f'相对 {previous} 净增', f'相对 {previous} 均分差'],
                    [[STRATEGIES[k], s['total'], s['changed'], h['pairs'], h['net'] if h['pairs'] else '—',
                      p['pairs'], p['net'] if p['pairs'] else '—', number(p['delta']['average'])]
                     for k, s in groups.items()
                     for h, p in [(s['D-H0'], s['D-' + previous])]]), '']
    if phase != 'regression':
        combined = groups['combo']['D-C']
        lines += [f"真正提供组合经验且 C、D 均可评的有 {combined['pairs']} 例。"
                  "D 与 C 的全组差异也包括回退样本。", '']
        if combined['pairs']:
            lines += [pair_table({'仅组合 D-C': combined}), '']
    labels = list(dict.fromkeys(v for counter in stats['outcomes'].values() for v in counter))
    lines += ['### 修订结果和用量', '',
              table(['组', *labels], [[a, *(c.get(k, 0) for k in labels)] for a, c in stats['outcomes'].items()]), '',
              table(['组', '有记录', '修订请求', '修订 tokens', '修订等待秒', '修订秒', '修订费用', '评审请求',
                     '评审 tokens', '评审等待秒', '评审秒', '评审费用', '命中 / 评审'],
                    [[arm, s['records'], *(number(s[k]) for k in USAGE), f"{s['cache_hits']} / {s['review_attempts']}"]
                     for arm, s in stats['usage'].items()]), '', '### 逐例评分', '']
    arms = stats['arms']
    lines += [table(['案例', *arms, 'D 材料', 'D 结果'],
                    [[key[:10], *(cell(r[arm]) for arm in arms), STRATEGIES[r['D'].get('strategy') or 'unknown'],
                      r['D']['outcome']] for key, r in cases.items()]), '']
    return lines


def report(plan, out, project=Path('.'), pilot=False):
    phases = selections(plan, pilot)
    frozen = project / 'analysis/route1/manifest.json'
    if frozen.exists() and set(read(frozen)['round2']) != set(plan['regression']):
        raise ValueError('regression sample differs from round2')
    codex = {}
    with (project / 'total_cases.csv').open(encoding='utf-8-sig', newline='') as stream:
        for item in csv.DictReader(stream):
            if item['case_ID'] in codex:
                raise ValueError('duplicate Codex archive row')
            codex[item['case_ID']] = item['codex_experiment']
    lock = read(project / 'configs/reviewer.lock.json')
    detail, summary = [], {}
    lines = ['# 四组配对修订实验', '',
             '逐例依次列均分、修复完整性、回归安全性。✓ 要求五项齐全、均分至少 9、最低项至少 8。'
             '对照以左侧组减右侧组，只取双方可评对。完整性过线指从低于 8 升至至少 8。', '',
             'H0 为原稿，A 为普通修订，B 增加源码检查，C 最多提供一条经验，D 尝试组合，C2 为上轮最终版。'
             '同例相同补丁按表中组别顺序复用首个完整评分，缺评不补分。Codex 沿用 total_cases.csv，评审口径可能不同。'
             '本批为定向开发样本，P0 静态评审无法验证运行效果。', '',
             '材料按决策记录归类。改动按补丁字节比较，提分按相对 H0 的均分变化统计，具体经验是否采纳需另行核实。'
             'cases.csv 记录原始分数、决策和相对项目根目录的文件路径。', '',
             '时间和费用为各例累加值。等待从请求发出算至响应或请求错误，包含重试请求，计入各阶段耗时。'
             '费用按已有价格配置，未知显示为 —。评审消耗含历次尝试，评分取最后一份回执。', '']
    for phase, (ids, runs) in phases.items():
        cases = {key: case(project, key, runs, codex, lock) for key in ids}
        summary[phase] = summarize(phase, cases, runs)
        lines += section(phase, cases, summary[phase])
        for key, arms in cases.items():
            for arm, row in arms.items():
                row.update(phase=phase, case_id=key, arm=arm, pilot=key in plan['pilot'])
                detail.append([row.get(k) for k in COLUMNS])
    out.mkdir(parents=True, exist_ok=True)
    write(out / 'cases.csv', COLUMNS, detail)
    (out / 'summary.json').write_text(json.dumps(summary, ensure_ascii=False, indent=2) + '\n', encoding='utf8')
    (out / 'report.md').write_text('\n'.join(lines), encoding='utf8')
    return summary


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('manifest', type=Path)
    parser.add_argument('output', type=Path)
    parser.add_argument('--pilot', action='store_true')
    args = parser.parse_args()
    report(read(args.manifest), args.output, pilot=args.pilot)
