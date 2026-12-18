"""Local case inputs shared by the CLI and experiment scheduler."""
import hashlib
import json
import re
from pathlib import Path


def load_record(config: dict, name: str, *, allow_prefix: bool = False) -> tuple[str, dict]:
    if not re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9_.-]*", name):
        raise ValueError("invalid case ID")
    dataset = Path(config.get("dataset", "KBenchSYZ"))
    path = dataset / (name + ".json")
    if allow_prefix and not path.is_file():
        matches = list(dataset.glob(name + "*.json"))
        if not matches:
            raise ValueError(f"case not found: {name}")
        if len(matches) > 1:
            raise ValueError(f"ambiguous case ID: {name}, use a longer prefix")
        path, = matches
    return path.stem, json.loads(path.read_text())


def cached_text(downloads: Path, link: str) -> str:
    url = "https://syzkaller.appspot.com"+link if link.startswith("/") else link
    return (downloads / hashlib.sha256(url.encode()).hexdigest()).read_text(errors="replace")


_TRACKER = re.compile(
    r"(?im)^[ \t]*#[ \t]*https?://syzkaller\.appspot\.com/bug\?(?:ext)?id=[a-f0-9]+[ \t]*\r?\n?"
)


def user_message(report: str, repro_syz: str | None = None) -> str:
    """Keep original task data on disk. Remove tracker metadata from model input."""
    report = _TRACKER.sub("", report)
    repro = _TRACKER.sub("", repro_syz or "")
    if not repro.strip():
        return report
    return f"=== crash.report ===\n{report}\n\n=== repro.syz ===\n{repro}"


def repair_input(config: dict, name: str, record: dict) -> dict:
    if "crashes" in record:
        if not record["crashes"]:
            raise ValueError("case has no crash report")
        crash = record["crashes"][0]
        downloads = Path(config.get("downloads", "work/cache/downloads"))
        report = cached_text(downloads, crash["crash-report-link"])
        repro = None
        if crash.get("syz-reproducer"):
            try:
                repro = cached_text(downloads, crash["syz-reproducer"])
            except FileNotFoundError:
                pass  # A missing optional cache entry leaves a report-only case.
        target = crash["kernel-source-commit"]
    else:
        repro = record.get("repro_syz")
        report, target = record["crash_report"], record["target_commit"]
    if record.get("case_id", record.get("id", name)) != name or not report.strip():
        raise ValueError("case ID mismatch or empty report")
    if repro is not None and not isinstance(repro, str):
        raise ValueError("repro_syz must be text")
    return dict(case_id=name, crash_report=report, repro_syz=repro, target_commit=target,
                source_repository=record.get("source_repository", config.get("repository", "work/cache/linux.git")))
