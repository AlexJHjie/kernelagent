"""Freeze exploratory cohorts from existing labels. Only IDs reach generation."""
import argparse
import hashlib
import json
import re
from collections import Counter
from pathlib import Path

from .analysis.attribution import read_index
from .analysis.sota import SYSTEMS, PASS, FAIL, table

QUOTAS = {"F1": 4, "F2/F4": 5, "F3": 3, "F5": 2, "F7/F8": 2, "达标": 4}
SPLITS = ("debug", "dev", "validation", "reserve")
SELECTABLE = SPLITS + ("h1_confirm",)


def select(cases, labels, seed):
    if {k for k,v in cases.items() if v['H0'] == FAIL} != labels.keys():
        raise ValueError("H0 annotations do not match the failed cases")
    def rank(k):
        return hashlib.sha256(f"{seed}:{k}".encode()).digest()
    def category(k):
        return labels[k]['主标签'] if k in labels else cases[k]['H0']
    def tier(k):
        values = [cases[k][s] for s in SYSTEMS]
        return str(values.count(PASS)) if all(v in (PASS, FAIL) for v in values) else "不完整"

    ordered = sorted(cases, key=rank)
    dev, reasons = [], {}
    for group, size in QUOTAS.items():
        pool = [k for k in ordered if category(k) in group.split('/')]
        # Cycle across patch sizes within each failure category.
        used = Counter()
        for _ in range(size):
            key = min(pool, key=lambda k: used[cases[k]['修改规模']])
            used[cases[key]['修改规模']] += 1
            pool.remove(key)
            dev.append(key)
            reasons[key] = f"开发组 {group} · {category(key)}"
    debug = [next(k for k in dev if category(k) in group.split('/'))
             for group in ('F2/F4','F1','F3','F5','达标')]
    pool = [k for k in ordered if k not in dev and cases[k]['已抽样'] == 'False'
            and cases[k]['H0'] in (PASS, FAIL)]
    def stratum(k):
        return (cases[k]['修改规模'], tier(k))
    sizes = Counter(map(stratum, pool))
    used = Counter()
    validation = []
    for _ in range(50):
        key = min(pool, key=lambda k: used[stratum(k)]*sizes.total() - 50*sizes[stratum(k)])
        pool.remove(key)
        validation.append(key)
        used[stratum(key)] += 1
        reasons[key] = f"验证组 · {stratum(key)[0]} · 三方达标数 {tier(key)}"
    reserve = [k for k in ordered if k not in dev and k not in validation]
    for k in reserve:
        reasons[k] = ('H0 无完整评分' if cases[k]['H0'] not in (PASS, FAIL)
                      else '此前已抽样' if cases[k]['已抽样']=='True' else '分层后保留')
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
        sizes = Counter(cases[k]['修改规模'] for k in ids)
        rows.append([name,len(ids),*[sizes[s] for s in ('单函数','跨函数','跨文件')],
                     sum(cases[k]['H0']==PASS for k in ids)])
    (out/'statistics.md').write_text(f"""# 固定探索性分组

种子为 {seed}。按种子与案例 ID 的 SHA-256 排序打破平局。Debug 是 Dev 子集，其他三组互斥。

{table(['分组','总数','单函数','跨函数','跨文件','分组时 H0 达标'], rows)}

分组依据保存在 `datasets/selection/`，对应历史修复提交的父版本。当前基线按报告中的内核版本评测，分组只沿用案例 ID。

Dev 按 F1、F2/F4、F3、F5、F7/F8 和达标分别取 4、5、3、2、2、4 例，组内优先均衡修改规模。
Debug 从 F2/F4、F1、F3、F5 和达标各取一例。Validation 排除此前已抽样和 H0 缺失完整评分的案例，
按修改规模与三方达标情况近似比例分配。Reserve 保留剩余案例。全批数据都参与过探索性分析。
仅 case_id 用于选择任务。原因、标签及其他系统结果均不发给 Agent。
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
