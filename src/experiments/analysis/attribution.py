"""Aggregate review-based H0 annotations without rerunning the agent or reviewer."""
import argparse
import hashlib
import json
from collections import Counter
from pathlib import Path

from .. import legacy
from .h0 import DATA, SCALES, audit
from .sota import FAIL, METRICS, PASS, pct, table, write

BATCH = DATA.parent / 'experiments/batch'
NEAR = 'Near threshold'
CATEGORIES = {
    'F1': ('Repair target differs from the reviewed root cause', 'Check the assumed cause against the report'),
    'F2': ('Scope too narrow', 'Check local and shared responsibilities'),
    'F3': ('Required constraint missing', 'State the invariant after the change'),
    'F4': ('Missed paths', 'Check other paths subject to the same constraint'),
    'F5': ('Missed exception, rollback or cleanup', 'Check cleanup at each failure stage'),
    'F6': ('Incorrect state update sequence', 'Check the order of state changes'),
    'F7': ('Locking or concurrency issue', 'Check synchronization requirements'),
    'F8': ('Resource lifetime issue', 'Check resource ownership and release timing'),
    'F9': ('Suspected build or patch application issue', 'Record build results separately'),
    'F10': ('Insufficient verification', 'Distinguish missing verification from failed verification'),
    'F11': ('Regression from additional changes', 'Check preservation of valid input behavior'),
    'F12': ('Tool failure or missing information', 'Recheck tool logs and missing evidence'),
    'Semantics': ('Interface or return behavior difference', 'Check the interface contract separately'),
    'Other': ('Diagnostics or overhead', 'Check whether the difference is material'),
    NEAR: ('All five scores at least 8', 'Check score calibration first'),
}


def read_index(path):
    with path.open(encoding='utf-8-sig', newline='') as stream:
        rows = list(legacy.rows(stream))
    index = {row['case_ID']: row for row in rows}
    if len(index) != len(rows):
        raise ValueError(f'Duplicate case in {path}')
    return index


def validate(label, scores, review_bytes):
    code = label['primary_label']
    if (code not in CATEGORIES or (code == NEAR) != (min(scores) >= 8)
            or not label['review_summary'].strip()
            or hashlib.sha256(review_bytes).hexdigest() != label['review_sha256']):
        raise ValueError(f"Check annotation for {label['case_ID']}")
    return code


def analyze(batch, index, out, labels_path):
    results, _, _ = audit(batch)
    cases = read_index(index)
    labels = read_index(labels_path)
    failed = {k for k, (state, _) in results.items() if state == FAIL}
    if labels.keys() != failed or cases.keys() != results.keys():
        raise ValueError('Labels or case index do not match the review batch')
    counts = Counter()
    scales = Counter()
    codex = Counter()
    detail = []
    for key, (state, scores) in results.items():
        case = cases[key]
        if case['H0'] != state or case['Change scope'] not in SCALES:
            raise ValueError(key)
        if state != FAIL:
            continue
        folder = batch/'cases'/key
        review = sorted(folder.glob('review-*.json'))[-1]
        code = validate(labels[key], scores, review.read_bytes())
        final = json.loads((folder/'final_response.json').read_text())
        calls = [json.loads(line) for line in (folder/'tool_calls.jsonl').read_text().splitlines()]
        tools = Counter(e['data']['name'] for e in calls if e['event'] == 'call')
        scale = case['Change scope']
        counts[code] += 1
        scales[scale,code] += 1
        if case['codex_experiment'] == PASS:
            codex[code] += 1
        detail.append([key, scale, case['codex_experiment'], code, labels[key]['review_summary'],
                       CATEGORIES[code][1], *scores, ' / '.join(final['files']),
                       json.dumps(dict(tools), sort_keys=True), str(review.relative_to(batch))])
    out.mkdir(parents=True, exist_ok=True)
    write(out/'h0_attribution.csv', ['case_ID','Change scope','Codex','primary_label','review_summary',
          'Suggested review',*METRICS,'Agent report files','Tool call distribution','Review file in batch'], detail)
    rows = [[code, desc, counts[code], *[scales[s,code] for s in SCALES], codex[code]]
            for code, (desc, _) in CATEGORIES.items()]
    lines = ['# Attribution of H0 failures', '',
             f'The {len(failed)} complete reviews with a mean below 9 receive one primary label each. '
             'Two cases lacked a patch and one lacked sufficient evidence. The last column is a subset '
             'of the three change scope columns.', '',
             table(['primary_label','Meaning','Total',*SCALES,'Codex passes among these'],rows), '',
             '## Evidence of omitted repair scope', '',
             'The narrow definition counts F4. The broader measure adds F2, keeping F5 cleanup issues separate '
             'to avoid counting all incomplete repairs as scope problems.', '']
    scope = []
    for title, sizes in [('All', SCALES), ('Single function', SCALES[:1]), ('Multiple functions or files', SCALES[1:])]:
        totals = Counter({k: sum(scales[s,k] for s in sizes) for k in CATEGORIES})
        n = totals.total()
        broad = totals['F2'] + totals['F4']
        scope.append([title,n,totals['F1'],totals['F4'],broad,pct(broad,n),pct(broad,n-totals[NEAR])])
    lines += [table(['Scope','Fail','F1','F4','F2 + F4','Share of failures','Excluding near-threshold cases'],scope), '',
              f'Among {codex.total()} Codex passes that failed in H0, {codex[NEAR]} scored at least 8 '
              f'on every dimension and {codex["F2"]+codex["F4"]} were F2 or F4. '
              'Pass counts alone may exaggerate small differences.', '',
              '## Evidence and limitations', '',
              'A model summarized the original reviews. F1 also uses the cause field in the final agent report. '
              'The reviewer and task may disagree. Tool counts and file names do not establish what the agent '
              'understood. Follow CSV paths to review reasons, final_response.json and tool_calls.jsonl.', '',
              'Separate cases with five scores of at least 8, then use the most direct review finding. F1 means '
              'a different objective, F2 a local fix instead of a shared fix, F3 a missing constraint, F4 a missed '
              'parallel path and F5 missing cleanup. Interface differences and other issues are separate. '
              'A single label can hide secondary issues. Strata depend on the original scope labels.', '',
              'There was no build or dynamic validation. F9 remains a suspicion. No case had enough evidence '
              'for F10 or F12 as the primary cause. Zero counts provide no guarantee of capability. '
              'This was exploratory work on the full batch. Future confirmation requires independent data.']
    (out/'h0_attribution.md').write_text('\n'.join(lines)+'\n', encoding='utf8')


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('--batch', type=Path, default=BATCH)
    parser.add_argument('--index', type=Path, default=DATA/'results/h0_cases.csv')
    parser.add_argument('--out', type=Path, default=DATA/'results')
    parser.add_argument('--labels', type=Path, required=True, help='labels matched to this batch by review hash')
    args = parser.parse_args()
    analyze(args.batch, args.index, args.out, args.labels)
