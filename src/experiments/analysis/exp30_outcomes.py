"""Join final run receipts, source replay, and per-operation manual classifications.

Use the archived audit.csv and a four-way summary. Never infer adoption from scores.
"""
import re
from collections import Counter
from pathlib import Path

from agent.composition import CHANGES
from .. import legacy
from .four_way import ARMS, read, table, write, selections, contrast, pair_table
from .check_exp30_archive import check

ROOT = Path('analysis/route1/exp30')
LABELS = ('full', 'partial', 'already', 'none')


def load(path):
    with path.open(encoding='utf-8-sig', newline='') as f:
        return list(legacy.rows(f))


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
    cohort = {key: legacy.label(value) for key, value in re.findall(
        r'^\|([a-f0-9]{7}) · [0-9a-f]+\|(\w+)', (folder/'selection.md').read_text(), re.M)
        if legacy.label(value) in ('Design', 'Extension')}
    check(len(cohort) == 30, 'missing design labels')
    for phase, (ids, runs) in selections(plan).items():
        cases[phase] = {}
        for key in ids:
            replay = snapshots['v5'][key]
            rows = cases[phase][key] = {r['arm']:r for r in detail if r['case_id']==key}
            for arm in runs:
                row = rows[arm]
                check(row['strict'] in ('True','False'), f'incomplete score {key} {arm}')
                for metric in ('average', 'Repair completeness', 'Regression safety'):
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
                        cohort=cohort[key[:7]] if phase=='new30' else 'Regression',
                        assessment=(ref.get('assessment') or {}).get('decision', ''),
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
    # Later trials added more precedents. Only the original inventory belongs here.
    lessons = {entry.commit: entry for entry in CHANGES}
    check(len(provenance) == 55 and provenance.keys() <= lessons.keys(), 'exp30 evidence inventory changed')
    write(final/'lessons.csv',('origin','date','version','path','relation','when','action','exception',
                               'stable_patch_id','C_new','D_new','D_old'),
          ([i.commit,provenance[i.commit]['date'],i.version,i.path,i.relation,i.when,i.action,
            i.exception,provenance[i.commit]['stable_patch_id'],
            *(sum(r['origin']==i.commit and r['arm']==arm and r['phase']==phase for r in decisions)
              for phase,arm in [('new30','C'),('new30','D'),('regression','D')])] for i in (lessons[k] for k in provenance)))
    summary = read(folder/'v5/coverage/coverage.json')
    lines = ['# Operation review', '',
             'See [scores](report.md), [manual adoption checks](decisions.csv) and '
             '[applicability, action, exceptions and frequency by source](lessons.csv).', '',
             '## Outcomes after checks matched', '',
             'Arm D counts a match when a check finds evidence. A candidate is a readable historical change. '
             'Weak source evidence can prevent selection. Suggestions include source-only guidance. '
             'Changed patches differ from H0, and improvement requires a strictly higher mean.', '']
    stages_rows = []
    for phase,label in [('new30','New'),('regression','Regression'),('other','Remaining')]:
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
    lines += [table(['Scope','Total','Draft available','Previous matches','Current matches','With candidates','With selected history','Suggestions','Changed','Improved','New strict passes'],
                    stages_rows), '',
              'The remaining 239 cases had offline replay only. The sole match, 316ecfd, shares an upstream fix '
              'with 75fe6df. Coverage concentrates on development cases, leaving independent transfer untested.', '',
              '## Adoption', '',
              'Full, partial, already and none indicate a completed operation, partial implementation, '
              'an operation present in the draft or no implementation. Count each history separately. '
              'Without history, use the complete source suggestion and separate retained drafts.', '']
    counts=[]
    for arm,phase in [('B','new30'),('C','new30'),('D','new30'),('D','regression')]:
        for rank in range(3):
            rows = [r for r in decisions if r['arm']==arm and r['phase']==phase and int(r['rank'])==rank]
            if not rows:
                continue
            kinds=Counter(r['adoption'] for r in rows)
            counts.append([('New' if phase=='new30' else 'Regression')+' '+arm, ['No history','First','Second'][rank],len(rows),
                           *(kinds[k] for k in LABELS)])
    lines += [table(['Sample','Evidence','Count',*LABELS],counts),'',
              'Suggestions and actual additions are counted separately. Use paired results for attribution.', '',
              '## Design and extension cases', '',
              'Both groups used upstream answers during development. The extension includes six passing controls.', '']
    new = cases['new30']
    subsets = {g:{k:x for k,x in new.items() if cohort[k[:7]]==g} for g in ('Design','Extension')}
    lines += [pair_table({label+' D-H0':contrast(data,'H0','D') for label,data in subsets.items()}),'',
              '## Differences in evidence', '',
              'Groups use actual input hashes. All arms share the protocol, model and editor. Identical '
              'evidence can still produce different patches. One run cannot isolate generation variance.', '']
    pairs, diffrows = {}, []
    for a,b in [('B','C'),('C','D')]:
        for same in (False,True):
            subset = {k:r for k,r in new.items() if (evidence[k,a]==evidence[k,b])==same}
            label=b+'-'+a+(' same evidence' if same else ' added history')
            pairs[label]=contrast(subset,a,b)
            diffrows.append([label,len(subset),sum(r[a]['patch_sha256']!=r[b]['patch_sha256'] for r in subset.values()),
                             ', '.join(k[:7] for k,r in subset.items() if r[a]['strict']!=r[b]['strict']) or '—'])
    combo = {k:r for k,r in new.items() if r['D']['strategy']=='combo'}
    aligned = {k:r for k,r in combo.items() if all(r[a]['revision_status']=='applied' for a in ('C','D'))}
    secondary = {'Combined D-B':contrast(combo,'B','D'),
                 'Combined D-C, both applied':contrast(aligned,'C','D')}
    lines += [pair_table(pairs),'',table(['Comparison','Cases','Patch differs','Pass status changed'], diffrows),'',
              '### Impact of edit failures', '',
              'The next table groups cases by complementary history in D. The second row is a post hoc '
              'comparison where both C and D edits applied. Official results include edit failures.', '',
              pair_table(secondary), '', '## Version consistency', '',
              f'Of 279 replays, {len(changed)} changed between v4 and v5, all in the regression set '
              f'({", ".join(k[:7] for k in changed)}). The 130 final revisions matched H0 inputs, target '
              'source, evidence and archived reviews. D rankings and decisions matched offline v5 replay. '
              'B, C and D had the same source. C used the first historical example in D.', '']
    (final/'mechanisms.md').write_text('\n'.join(lines))
    return len(decisions)


if __name__=='__main__':
    print(stages(ROOT, ROOT/'final'))
