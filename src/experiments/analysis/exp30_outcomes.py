"""Join final run receipts, source replay, and per-operation manual classifications.

Run following four_way and audit_exp30. Never infer adoption from scores.
"""
import csv
import re
from collections import Counter
from pathlib import Path

from agent.composition import CHANGES
from .four_way import ARMS, read, table, write, selections, contrast, pair_table
from .audit_exp30 import check

ROOT = Path('analysis/route1/exp30')
LABELS = ('full', 'partial', 'already', 'none')


def load(path):
    with path.open(encoding='utf-8-sig', newline='') as f:
        return list(csv.DictReader(f))


def stages(folder, final):
    plan = read(folder / 'manifest.json')
    snapshots = {v: {r['case_id']: r for r in load(folder / v / 'coverage/coverage.csv')}
                 for v in ('v4', 'v5')}
    check(len(snapshots['v5']) == 279 and snapshots['v4'].keys() == snapshots['v5'].keys(), 'coverage size')
    changed = [k for k, v in snapshots['v5'].items() if snapshots['v4'][k] != v]
    check(changed and set(changed) <= set(plan['regression']), 'new trial inputs changed')
    baseline = {r['case_id']: r['observation'] not in ('none', 'no_draft')
                for r in load(folder.parent / 'prep/coverage.csv')}
    detail = load(final / 'cases.csv')
    audit = {(r['case_id'], r['arm']): r for r in load(final / 'audit.csv')}
    notes = {}
    for name in ('v4/d_new', 'v4/c_new', 'v4/b_new', 'v5/d_regression'):
        for r in load(folder / (name+'.csv')):
            idx = r['case_id'], r['arm'], int(r['rank'])
            check(idx not in notes and r['adoption'] in LABELS and r['note'], f'bad or duplicate note {idx}')
            notes[idx] = r
    cases, decisions, evidence = {}, [], {}
    fields = ('phase','cohort','case_id','arm','experiment','strategy','observations','checked',
              'history_found','suggestion','rank','origin','action','adoption','note','reason',
              'assessment','revision_status','revision_error','changed','outcome','h0_average',
              'average','improved','strict','gained','lost','evidence_sha256','trace',
              'refinement_path','patch_path','review_path')
    cohort = dict(re.findall(r'^\|([a-f0-9]{7}) · [0-9a-f]+\|(设计|扩展)', (folder/'selection.md').read_text(), re.M))
    check(len(cohort) == 30, 'missing design labels')
    for phase, (ids, runs) in selections(plan).items():
        cases[phase] = {}
        for key in ids:
            replay = snapshots['v5'][key]
            rows = cases[phase][key] = {r['arm']:r for r in detail if r['case_id']==key}
            for arm in runs:
                row = rows[arm]
                check(row['strict'] in ('True','False'), f'incomplete score {key} {arm}')
                for metric in ('average', '修复完整性', '回归安全性'):
                    row[metric] = float(row[metric])
                row['strict'] = row['strict']=='True'
                if arm not in ARMS:
                    continue
                a = audit[key, arm]
                check(a['status']=='ok' and a['run']==row['experiment'], 'unverified final receipt')
                check(a['draft_sha256']==replay['draft_sha256'] and a['commit']==replay['target_commit']
                      and row['common_evidence_sha256']==replay['context_sha256'], 'different input')
                base = rows['H0']
                ref = read(Path(row['refinement_path']))
                hist = ref.get('history', {})
                selected = hist.get('selected', [])
                if arm=='A':
                    check(not hist and a['evidence_sha256']==replay['context_sha256'], 'A has extras')
                    continue
                check(a['source_sha256']==replay['source_sha256'], 'different source evidence')
                if arm=='D':
                    check(hist==read(folder/'v5/coverage'/replay['trace']), f'replay mismatch {key}')
                evidence[key,arm] = a['evidence_sha256']
                history = {item['commit']:item for item in hist['ranking']}
                for rank, origin in (list(enumerate(selected, 1)) or [(0,'')]):
                    note = notes.pop((key,arm,rank))
                    op = history[origin]['relation'] if origin else row['strategy']
                    check((note['origin'],note['action'])==(origin,op), f'wrong operation {key} {arm}')
                    check(note['adoption'] not in ('full','partial') or row['changed']=='True', 'no changed patch')
                    decisions.append(row | note | dict(
                        cohort=cohort[key[:7]] if phase=='new30' else '回归',
                        checked=bool(hist['observations']), history_found=any(i.get('change_sha256')
                                                                             for i in history.values()),
                        suggestion=hist['status']=='supported', revision_error=ref.get('revision_error',''),
                        h0_average=base['average'], improved=row['average']>base['average'],
                        gained=row['strict'] and not base['strict'], lost=base['strict'] and not row['strict'],
                        evidence_sha256=a['evidence_sha256'], trace='v5/coverage/'+replay['trace'] if arm=='D' else ''))
            if phase=='new30':
                for before,after in [('B','C'),('C','D')]:
                    check((rows[before]['selected']==rows[after]['selected']) ==
                          (evidence[key,before]==evidence[key,after]), f'unexpected prompt difference {key}')
    check(not notes and len(audit)==130, 'extra notes or missing audit rows')
    write(final/'decisions.csv',fields,([d[c] for c in fields] for d in decisions))
    provenance = {r['origin']:r for r in load(folder/'provenance.csv')}
    write(final/'lessons.csv',('origin','date','version','path','relation','when','action','exception',
                               'stable_patch_id','C_new','D_new','D_old'),
          ([i.commit,provenance[i.commit]['date'],i.version,i.path,i.relation,i.when,i.action,
            i.exception,provenance[i.commit]['stable_patch_id'],
            *(sum(r['origin']==i.commit and r['arm']==arm and r['phase']==phase for r in decisions)
              for phase,arm in [('new30','C'),('new30','D'),('regression','D')])] for i in CHANGES))
    summary = read(folder/'v5/coverage/coverage.json')
    lines = ['# 逐项复核', '',
             '主表见 [四组评分](report.md)。[采纳记录](decisions.csv)按实际补丁逐项人工核对，'
             '[历史操作](lessons.csv)按来源列出适用条件、操作、例外和使用次数。', '',
             '## 检查命中后发生了什么', '',
             '按 D 组统计。命中表示找到检查依据，历史候选表示找到可读取的变更，可能因当前源码支持太弱而未入选。'
             '建议包含仅源码提示。实际修改要求导出补丁不同于 H0，提分按均分严格提高。', '']
    stages_rows = []
    for phase,label in [('new30','新增'),('regression','回归'),('other','其余')]:
        s = summary[phase]
        stage = [label,s['total'],s['drafts_replayed'],sum(baseline[k] for k,v in snapshots['v5'].items()
                                                        if v['group']==phase),s['observations'],s['history_evidence'],
                 s['history_selected'],s['suggestions']]
        if phase in cases:
            data = cases[phase].values()
            stage += [sum(x['D']['changed']=='True' for x in data),
                      sum(x['D']['average']>x['H0']['average'] for x in data),
                      sum(x['D']['strict'] and not x['H0']['strict'] for x in data)]
        else:
            stage += ['—']*3
        stages_rows.append(stage)
    lines += [table(['范围','总数','有稿','上轮命中','本轮命中','有历史候选','选入历史','建议','修改','提分','新增达标'],
                    stages_rows), '',
              '其余 239 例只离线回放。唯一命中的 316ecfd 和新增的 75fe6df 共用官方修复。'
              '全库覆盖集中在参与开发的样本，未验证在独立修复上的迁移。', '',
              '## 采纳', '',
              'full 表示实际补丁完整落实了该操作，partial 表示只完成部分，already 表示原稿已经满足且无须新增，'
              'none 表示未落实。每条历史单独计数。无历史时按整份源码建议记录，原稿机制保留单列。', '']
    counts=[]
    for arm,phase in [('B','new30'),('C','new30'),('D','new30'),('D','regression')]:
        for rank in range(3):
            rows = [r for r in decisions if r['arm']==arm and r['phase']==phase and int(r['rank'])==rank]
            if not rows:
                continue
            kinds=Counter(r['adoption'] for r in rows)
            counts.append([('新增' if phase=='new30' else '回归')+arm, ['无历史','首条','第二条'][rank],len(rows),
                           *(kinds[k] for k in LABELS)])
    lines += [table(['样本','材料','次数',*LABELS],counts),'',
              '提出建议与实际新增修改分开统计。归因须结合下表的同例对照，已有操作不计新增。','',
              '## 参与设计和同类扩展', '',
              '两类都已分析官方答案，属于开发集。同类扩展中包括六个原先已达标的对照。', '']
    new = cases['new30']
    subsets = {g:{k:x for k,x in new.items() if cohort[k[:7]]==g} for g in ('设计','扩展')}
    lines += [pair_table({label+' D-H0':contrast(data,'H0','D') for label,data in subsets.items()}),'',
              '## 材料是否真的不同', '',
              '通过实际输入哈希分组。协议、模型与编辑器相同。相同材料也可能产生不同补丁。'
              '下面只描述这一次运行，无法分离全部生成波动。', '']
    pairs, diffrows = {}, []
    for a,b in [('B','C'),('C','D')]:
        for same in (False,True):
            subset = {k:r for k,r in new.items() if (evidence[k,a]==evidence[k,b])==same}
            label=b+'-'+a+(' 材料相同' if same else ' 追加经验')
            pairs[label]=contrast(subset,a,b)
            diffrows.append([label,len(subset),sum(r[a]['patch_sha256']!=r[b]['patch_sha256'] for r in subset.values()),
                             '、'.join(k[:7] for k,r in subset.items() if r[a]['strict']!=r[b]['strict']) or '—'])
    combo = {k:r for k,r in new.items() if r['D']['strategy']=='combo'}
    aligned = {k:r for k,r in combo.items() if all(r[a]['revision_status']=='applied' for a in ('C','D'))}
    secondary = {'组合样本 D-B':contrast(combo,'B','D'),
                 '两边都应用的组合样本 D-C':contrast(aligned,'C','D')}
    lines += [pair_table(pairs),'',table(['对照','案例','补丁不同','达标状态改变'],diffrows),'',
              '### 编辑成败的影响','',
              '下表按 D 是否收到互补经验分组。第二行是事后敏感性分析，只描述 C、D 都成功应用的样本。'
              '正式结果始终保留编辑失败。','',pair_table(secondary),'',
              '## 版本一致性', '',
              f'v4 与 v5 全量比较，279 条回放中发生变化的有 {len(changed)} 条，'
              f'全部位于旧回归集（{"、".join(k[:7] for k in changed)}）。'
              '最终 130 份修订对齐 H0、目标源码、实际证据和归档评审。每例 D 排序和取舍记录与 v5 离线重算完全一致。'
              'B、C、D 当前源码相同，C 的来源与 D 的首条相同。', '']
    (final/'mechanisms.md').write_text('\n'.join(lines))
    return len(decisions)


if __name__=='__main__':
    print(stages(ROOT, ROOT/'final'))
