"""Freeze exploratory cohorts from existing labels. Only IDs reach generation."""
import argparse
import hashlib
import json
import re
from collections import Counter
from pathlib import Path

from .analysis.attribution import read_index
from .analysis.sota import SYSTEMS, PASS, FAIL, table

QUOTAS = {"F1": 4, "F2/F4": 5, "F3": 3, "F5": 2, "F7/F8": 2, "Pass": 4}
SPLITS = ("debug", "dev", "validation", "reserve")
SELECTABLE = SPLITS + ("h1_confirm",)


def select(cases, labels, seed):
    if {k for k,v in cases.items() if v['H0'] == FAIL} != labels.keys():
        raise ValueError("H0 annotations do not match the failed cases")
    def rank(k):
        return hashlib.sha256(f"{seed}:{k}".encode()).digest()
    def category(k):
        return labels[k]['primary_label'] if k in labels else cases[k]['H0']
    def tier(k):
        values = [cases[k][s] for s in SYSTEMS]
        return str(values.count(PASS)) if all(v in (PASS, FAIL) for v in values) else "Incomplete"

    ordered = sorted(cases, key=rank)
    dev, reasons = [], {}
    for group, size in QUOTAS.items():
        pool = [k for k in ordered if category(k) in group.split('/')]
        # Cycle across patch sizes within each failure category.
        used = Counter()
        for _ in range(size):
            key = min(pool, key=lambda k: used[cases[k]['Change scope']])
            used[cases[key]['Change scope']] += 1
            pool.remove(key)
            dev.append(key)
            reasons[key] = f"Development {group} · {category(key)}"
    debug = [next(k for k in dev if category(k) in group.split('/'))
             for group in ('F2/F4','F1','F3','F5','Pass')]
    pool = [k for k in ordered if k not in dev and cases[k]['Previously sampled'] == 'False'
            and cases[k]['H0'] in (PASS, FAIL)]
    def stratum(k):
        return (cases[k]['Change scope'], tier(k))
    sizes = Counter(map(stratum, pool))
    used = Counter()
    validation = []
    for _ in range(50):
        key = min(pool, key=lambda k: used[stratum(k)]*sizes.total() - 50*sizes[stratum(k)])
        pool.remove(key)
        validation.append(key)
        used[stratum(key)] += 1
        reasons[key] = f"Validation · {stratum(key)[0]} · External passes {tier(key)}"
    reserve = [k for k in ordered if k not in dev and k not in validation]
    for k in reserve:
        reasons[k] = ('Incomplete H0 scores' if cases[k]['H0'] not in (PASS, FAIL)
                      else 'Previously sampled' if cases[k]['Previously sampled']=='True' else 'Reserved after stratification')
    return dict(debug=debug, dev=dev, validation=validation, reserve=reserve), reasons


def build(out, seed=20261215):
    cases = read_index(Path("datasets/selection/h0_cases.csv"))
    labels = read_index(Path("datasets/selection/h0_labels.csv"))
    groups, reasons = select(cases, labels, seed)
    out.mkdir(exist_ok=True, parents=True)
    rows = []
    for name, ids in groups.items():
        data = dict(seed=seed, split=name, cases=[dict(case_id=k, reason=reasons[k]) for k in ids])
        (out/f"{name}.json").write_text(json.dumps(data, ensure_ascii=False, indent=2)+"\n")
        sizes = Counter(cases[k]['Change scope'] for k in ids)
        rows.append([name,len(ids),*[sizes[s] for s in ('Single function','Multiple functions','Multiple files')],
                     sum(cases[k]['H0']==PASS for k in ids)])
    (out/'statistics.md').write_text(f"""# Frozen exploratory splits

Using seed {seed}, the SHA-256 of the seed and case ID breaks ties. Debug is a subset of Dev. The other three splits are disjoint.

{table(['Group','Total','Single function','Multiple functions','Multiple files','H0 passes at selection'], rows)}

The selection records in `datasets/selection/` refer to the parent revisions of historical fixes. Current evaluation uses the reported kernel revisions and retains the same IDs.

Dev balances change scope within F1, F2/F4, F3, F5, F7/F8 and passing cases, drawing 4, 5, 3, 2, 2 and 4 respectively.
Debug draws one case each from F2/F4, F1, F3, F5 and passing cases.
Validation excludes previously sampled cases and incomplete H0 scores, then stratifies approximately by change scope and external pass count.
Reserve contains the rest. The entire batch contributed to exploratory analysis.
Only case IDs reach task selection. The agent receives no labels, selection reasons or external results.
""")


def load_split(name: str, directory: Path = Path("datasets")) -> list[str]:
    if name not in SELECTABLE:
        raise ValueError("unknown split")
    data = json.loads((directory/f"{name}.json").read_text())
    ids = [row['case_id'] for row in data['cases']]
    if (data['split'] != name or not ids or len(ids) != len(set(ids))
            or not all(re.fullmatch('[0-9a-f]{40}', k) for k in ids)):
        raise ValueError(f"invalid split: {name}")
    return ids


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('--seed', type=int, default=20261215)
    parser.add_argument('--out', type=Path, default=Path('datasets'))
    args = parser.parse_args()
    build(args.out, args.seed)
