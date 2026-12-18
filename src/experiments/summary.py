import csv
import json
from collections import Counter
from pathlib import Path
from statistics import mean

from .evaluation import DIMENSIONS
from .legacy import normalize


def summarize(root: Path, threshold: float) -> dict:
    rows, valid, failures = [], [], Counter()
    for file in sorted(root.glob("cases/*/result.json")):
        case = json.loads(file.read_text())
        usage = case["usage"]
        attempts = [json.loads(p.read_text()) for p in sorted(file.parent.glob("review-*.json"))]
        review = normalize(attempts[-1]) if attempts else {}
        if review.get("success"):
            valid.append(review)
        elif attempts:
            failures["review:" + review["error"].split(":")[0]] += 1
        if case["termination"] not in ("finish", "final_text"):
            failures[case.get("error", case["termination"]).split(":")[0]] += 1
        elif not case["generated"]:
            failures["empty_patch"] += 1
        costs = [a["usage"]["cost"] for a in attempts]
        review_cost = None if None in costs else sum(costs)
        cost = None if None in (usage["cost"], review_cost) else usage["cost"] + review_cost
        rows.append(dict(case_id=case["case_id"], generated=case["generated"],
                         review_cache_hit=review.get("cache_hit", False),
                         review_source=review.get("cache_source", ""),
                         reviewed=review.get("success"), average=review.get("average"),
                         high_quality=bool(review.get("success") and review["average"] >= threshold),
                         termination=case["termination"], tool_calls=case["tool_calls"],
                         turns=case["turns"], requests=usage["requests"], tokens=usage["total"],
                         seconds=case["seconds"]+sum(a["seconds"] for a in attempts),
                         generation_cost=usage["cost"], review_cost=review_cost, cost=cost,
                         **{k: review.get("scores", {}).get(k) for k in DIMENSIONS}))
    n = len(rows)
    generated = sum(r["generated"] for r in rows)
    high = sum(r["high_quality"] for r in rows)
    costs = [r["cost"] for r in rows]
    report = dict(total=n, generated=generated, no_patch=n-generated,
                  generation_rate=generated/n if n else None, reviewed=len(valid),
                  review_cache_hits=sum(r["review_cache_hit"] for r in rows),
                  review_failed=sum(r["reviewed"] is False for r in rows),
                  pending_review=sum(r["generated"] and r["reviewed"] is None for r in rows),
                  dimension_means={k: mean(v["scores"][k] for v in valid) if valid else None
                                   for k in DIMENSIONS},
                  mean_score=mean(v["average"] for v in valid) if valid else None,
                  threshold=threshold, high_quality=high, high_quality_all=high/n if n else None,
                  high_quality_reviewed=high/len(valid) if valid else None,
                  total_cost=sum(costs) if None not in costs else None,
                  termination=Counter(r["termination"] for r in rows), failures=failures)
    for key in ("tool_calls", "turns", "requests", "tokens", "seconds", "cost"):
        values = [r[key] for r in rows]
        report["mean_"+key] = mean(values) if values and None not in values else None
    (root/"summary.json").write_text(json.dumps(report, ensure_ascii=False, indent=2))
    with (root/"summary.csv").open("w", newline="") as stream:
        if rows:
            writer = csv.DictWriter(stream, fieldnames=list(rows[0]))
            writer.writeheader()
            writer.writerows(rows)
    return report
