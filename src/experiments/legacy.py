"""Read-only adapters for pre-English review receipts and frozen CSV inputs.

Translate exact historical field names and categorical values only. Descriptive
text, raw model responses, code and hashes must remain intact for verification.
"""

import csv
from pathlib import Path

# Wire labels in the original frozen records. Entries are kept separate from
# current prompt and report strings so that new data always uses English.
_LABELS = {
    '\u6839\u56e0\u4fee\u590d': 'Root cause repair',
    '\u8bed\u4e49\u6b63\u786e\u6027': 'Semantic correctness',
    '\u4fee\u590d\u5b8c\u6574\u6027': 'Repair completeness',
    '\u56de\u5f52\u5b89\u5168\u6027': 'Regression safety',
    '\u5e76\u53d1\u4e0e\u8d44\u6e90\u5b89\u5168': 'Concurrency and resource safety',
    '\u4e3b\u6807\u7b7e': 'primary_label',
    '\u8bc4\u5ba1\u6458\u8981': 'review_summary',
    '\u56db\u65b9\u5171\u540c\u96c6': 'Four-system overlap',
    '\u5df2\u62bd\u6837': 'Previously sampled',
    '\u4fee\u6539\u89c4\u6a21': 'Change scope',
    '\u8c03\u7528\u8def\u5f84\u7c7b\u578b': 'Call path type',
    '\u6839\u56e0\u7c7b\u578b': 'Root cause type',
    '\u5e76\u53d1\u590d\u6742\u5ea6': 'Concurrency complexity',
    'H0\u5747\u5206': 'H0 mean',
    '\u7ec8\u6b62\u72b6\u6001': 'Termination',
    '\u751f\u6210tokens': 'Generation tokens',
    '\u603b\u79d2\u6570': 'Total seconds',
    '\u5355\u51fd\u6570': 'Single function',
    '\u8de8\u51fd\u6570': 'Multiple functions',
    '\u8de8\u6587\u4ef6': 'Multiple files',
    '\u5355\u8def\u5f84': 'Single path',
    '\u591a\u8def\u5f84': 'Multiple paths',
    '\u65e0\u5e76\u53d1': 'No concurrency',
    '\u751f\u547d\u5468\u671f': 'Lifetime',
    '\u9501\u7ea6\u675f': 'Lock constraint',
    'RCU\u9519\u8bef': 'RCU error',
    '\u5185\u5b58\u5206\u914d/\u91ca\u653e\u9519\u8bef': 'Allocation or deallocation error',
    '\u521d\u59cb\u5316\u9519\u8bef': 'Initialization error',
    '\u5f15\u7528\u8ba1\u6570\u9519\u8bef': 'Reference counting error',
    '\u6570\u636e\u4e00\u81f4\u6027\u9519\u8bef': 'Data consistency error',
    '\u6574\u6570\u6ea2\u51fa': 'Integer overflow',
    '\u6574\u6570\u6ea2\u51fa/\u4e0b\u6ea2': 'Integer overflow or underflow',
    '\u672a\u521d\u59cb\u5316\u6570\u636e': 'Uninitialized data',
    '\u6743\u9650\u6821\u9a8c\u9519\u8bef': 'Permission check error',
    '\u6761\u4ef6\u7f16\u8bd1\u9519\u8bef': 'Conditional compilation error',
    '\u6b7b\u9501': 'Deadlock',
    '\u72b6\u6001\u9519\u8bef': 'State error',
    '\u79fb\u4f4d\u9519\u8bef': 'Shift error',
    '\u7a7a\u6307\u9488\u89e3\u5f15\u7528': 'Null pointer dereference',
    '\u7ade\u6001': 'Race',
    '\u7ebf\u7a0b\u4e0a\u4e0b\u6587\u9519\u8bef': 'Thread context error',
    '\u8d44\u6e90\u6cc4\u6f0f': 'Resource leak',
    '\u8d44\u6e90\u751f\u547d\u5468\u671f\u9519\u8bef': 'Resource lifetime error',
    '\u8f93\u5165\u6821\u9a8c\u9519\u8bef': 'Input validation error',
    '\u8fb9\u754c\u9519\u8bef': 'Bounds error',
    '\u9501\u9519\u8bef': 'Locking error',
    '\u9519\u8bef\u5904\u7406': 'Error handling',
    '\u672a\u8fbe\u6807': 'Fail',
    '\u8fbe\u6807': 'Pass',
    '\u4e25\u683c\u8fbe\u6807': 'Strict pass',
    '\u8bc1\u636e\u4e0d\u8db3': 'Insufficient evidence',
    '\u7f3a\u5931': 'Missing',
    '\u63a5\u8fd1\u9608\u503c': 'Near threshold',
    '\u5176\u4ed6': 'Other',
    '\u8bed\u4e49': 'Semantics',
    '\u7cfb\u7edf': 'System',
    '\u4fdd\u7559\u5224\u65ad': 'Inconclusive',
    '\u9996\u8f6e': 'First round',
    '\u6700\u7ec8': 'Final',
    '\u7814\u53d1': 'Development',
    '\u4e0a\u8f6e\u5f85\u6539\u8fdb': 'Failed last round',
    '\u4e0a\u8f6e\u8fbe\u6807': 'Passed last round',
    '\u5b8c\u6574\u6027\u4f4e\u4e8e 8': 'Completeness below 8',
    '\u5176\u4ed6\u5355\u9879\u4f4e\u4e8e 8': 'Another metric below 8',
    '\u5747\u5206\u4f4e\u4e8e 9': 'Mean below 9',
    '\u4e0e\u5165\u9009\u6848\u4f8b\u5171\u7528\u5b98\u65b9\u4fee\u6539': 'Shares an upstream fix with a selected case',
    '\u6392\u5e8f\u5728\u540d\u989d\u4e4b\u5916': 'Below the selection cut-off',
    '\u5df2\u8bc4': 'Reviewed',
    '\u7f3a\u8bc4': 'Unreviewed',
    'P0\u5931\u8d25': 'P0 failure',
    '\u7f16\u8f91\u5931\u8d25': 'Edit failed',
    '\u6a21\u578b\u4fdd\u7559': 'Model kept draft',
    '\u673a\u5236\u4fdd\u7559': 'Policy kept draft',
    '\u5df2\u6539\u672a\u63d0\u5206': 'Changed without gain',
    '\u5df2\u6539\u63d0\u5206': 'Changed and improved',
    '\u5df2\u6539\u5f85\u6838\u5206': 'Changed, score pending',
    '\u5b8c\u5168\u64a4\u9500\u56de\u9000': 'Reverted full deletion',
    '\u683c\u5f0f\u9519\u8bef\u56de\u9000': 'Reverted malformed edit',
    '\u5e94\u7528\u540e\u672a\u53d8': 'Identical after edit',
    '\u672a\u53d8': 'Unchanged',
    '\u8bbe\u8ba1': 'Design',
    '\u6269\u5c55': 'Extension',
    '\u56de\u5f52': 'Regression',
    '\u591a\u8def\u5f84\uff082\u6761\uff09': 'Multiple paths (2)',
    '\u591a\u8def\u5f84\uff083\u6761\uff09': 'Multiple paths (3)',
    '\u591a\u8def\u5f84\uff084\u6761\uff09': 'Multiple paths (4)',
    '\u591a\u8def\u5f84\uff085\u6761\uff09': 'Multiple paths (5)',
    '\u591a\u8def\u5f84\uff086\u6761\uff09': 'Multiple paths (6)',
    '\u591a\u8def\u5f84\uff087\u6761\uff09': 'Multiple paths (7)',
}


def normalize(record: dict) -> dict:
    """Return an English view of one flat CSV row or JSON review receipt."""
    output = {}
    for key, value in record.items():
        field = _LABELS.get(key, key)
        if isinstance(key, str) and key.startswith("raw_"):
            field = "raw_" + _LABELS.get(key[4:], key[4:])
        if field in output:
            raise ValueError(f"duplicate normalized field {field!r}")
        if field in ("scores", "reasons", "dimension_means") and isinstance(value, dict):
            value = {_LABELS.get(k, k): v for k, v in value.items()}
            if len(value) != len(record[key]):
                raise ValueError(f"duplicate normalized dimension in {field}")
        elif field == "Root cause type" and isinstance(value, str):
            value = ", ".join(_LABELS.get(s, s) for s in value.split("\u3001"))
        elif isinstance(value, str) and field in (
            "H0", "kpatchagent", "ksan2patch", "codex_experiment", "Codex",
            "Change scope", "Call path type", "Concurrency complexity",
            "primary_label", "phase", "reason", "status", "outcome", "cohort", "p0_status",
        ):
            value = _LABELS.get(value, value)
        output[field] = value
    return output


def rows(stream):
    """Read frozen CSV columns in either historical or current format."""
    return map(normalize, csv.DictReader(stream))


def score_text(value: str) -> str:
    """Decode the compact score representation in total_cases.csv."""
    return (value.replace("\u6210\u529f/", "Pass/")
            .replace("\u4e0d\u8ba1\u7b97", "N/A")
            .replace("\u8bc1\u636e\u4e0d\u8db3", "Insufficient evidence")
            .translate(str.maketrans("\uff08\uff09\u3001", "(),")))


def label(value: str) -> str:
    return _LABELS.get(value, value)


def archived_lock(project: Path) -> Path:
    """Reports for exp10/exp30 must verify the original reviewer profile."""
    path = project / "configs/reviewer.v1.lock.json"
    return path if path.is_file() else project / "configs/reviewer.lock.json"


def archived_key(snapshot, case, links, patch):
    """Recompute the v1 message digest for offline verification only."""
    import json
    from .review_cache import fingerprint, key_for, sha

    lock = Path("configs/reviewer.v1.lock.json")
    if not lock.exists() or snapshot["profile"] != json.loads(lock.read_text())["request_profile"]:
        return key_for(snapshot, case, links, patch)

    # The cache key includes byte-exact section headers from the original wire format.
    sections = (
        ("\u3010\u76ee\u6807\u5185\u6838\u7248\u672c\u3011", case["target_commit"]),
        ("\u3010\u4e0a\u6e38\u5b98\u65b9\u4fee\u590d\u63d0\u4ea4\u3011", "\n".join(links)),
        ("\u3010\u5019\u9009\u8865\u4e01\u3011", patch),
    )
    message = "\n\n".join(f"{label}\n{body}" for label, body in sections)
    return fingerprint(dict(profile=snapshot["profile"], expected=snapshot["expected"],
                            case_id=case["case_id"], target_commit=case["target_commit"],
                            upstream=links, patch_sha256=case["patch_sha256"],
                            message_sha256=sha(message)))


def archived_cache(path: Path) -> dict:
    """Verify the raw checksum before converting legacy dimension keys."""
    import json
    from .review_cache import complete, fingerprint

    record = json.loads(path.read_text())
    digest = record.pop("record_sha256")
    if digest != fingerprint(record):
        raise ValueError(f"corrupt archive record in {path}")
    review = normalize(record)
    if not complete(review):
        raise ValueError(f"incomplete archive record in {path}")
    return review
