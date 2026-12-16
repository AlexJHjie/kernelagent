"""Replay archived v3 tool arguments through v4, using disposable Git indices only."""
import csv
import json
import re
import subprocess
import tempfile
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from agent import feedback
from agent.refinement import digest
from agent.workspace import Workspace
from .guard_coverage import Index


ROOT = Path("analysis/route1/exp30")
OUT = ROOT / "editor"
MODES = dict(A="plain_anchored", B="source_revision", C="single_revision", D="combined_revision")


class Recording:
    """Only return the two actual tool calls, including missing argument fields."""
    def __init__(self, events):
        self.history = []
        calls = [[item for item in event["data"]["output"] if item["type"] == "function_call"]
                 for event in events if event["event"] == "response"]
        (first,), (last,) = calls
        if (first["name"], last["name"]) != ("assessment", "revision"):
            raise ValueError("unexpected v3 tools")
        self.calls = iter((first, last))
        self.raw = last["arguments"]

    def turn(self, tools):
        call = next(self.calls)
        return "", [(call["call_id"], call["name"], call["arguments"])]

    def stats(self):
        return {"total": 0}

    def reply(self, *args):
        pass

    def log(self, *args):
        pass


class SandboxIndex(Index):
    """Keep Workspace.apply_patch's second normalization and path checks.

    Read the current patch preimage from the index, replacing the real checkout
    and the sandbox Git process with an isolated --cached application.
    """
    apply_patch = Workspace.apply_patch

    def read_patch_source(self, name):
        return self.git("cat-file", "blob", ":" + name)

    def patch_git(self, command, *args, data):
        if "--numstat" not in args:
            self.git(command, "--cached", "--check", *args, data=data)
            self.positions.append(" ".join(re.findall(r"(?m)^@@ -(\d+),", data.decode())))
        return self.git(command, "--cached", *args, data=data)

    def export(self):
        patch = self.diff([], [], 60)["stdout"]
        names = self.diff(["--name-only"], [], 60)["stdout"].splitlines()
        return patch, {"files": names}


def replay(ws, case, group, arm, run, draft):
    folder = Path("experiments") / run / "cases" / case
    result = json.loads((folder / "result.json").read_text())
    events = [json.loads(line) for line in (folder / "trajectory.jsonl").read_text().splitlines()]
    record, = [event["data"] for event in events if event["event"] == "draft_evidence"]
    if (result["case_id"] != case or result["target_commit"] != ws.target
            or record["input_sha256"] != digest(draft)
            or record["mode"] != MODES[arm] or result["version"] != MODES[arm]):
        raise ValueError(f"{run}/{case}: wrong draft, mode or target")
    candidate = folder / "candidate.patch"
    old = candidate.read_bytes().decode() if candidate.exists() else None
    if ((old is not None and result.get("patch_sha256") != digest(old))
            or result["generated"] != bool(old)):
        raise ValueError(f"{run}/{case}: inconsistent v3 export")

    model = Recording(events)
    ws.positions = []
    feedback.revise(ws, model, record, draft)
    current = record["revision_status"]
    new, _ = ws.export()
    if not new or (current != "applied" and new != draft):
        raise ValueError(f"{run}/{case}: incomplete fallback")
    previous = result.get("refinement", {})
    status = previous.get("revision_status", "no_record")
    original_error = previous.get("revision_error", result.get("error", ""))
    same = old == new
    if old is None:
        if "reason" in json.loads(model.raw) or current != "invalid_edit" or ws.positions:
            raise ValueError("missing argument was not rejected before applying")
        category = "missing_reason"
    elif old == "":
        if current != "empty_edit" or len(ws.positions) != 2:
            raise ValueError("complete reversal did not restore H0")
        category = "complete_reversal"
    elif status == "apply_failed" and current == "applied":
        if "context not found" not in original_error or new == draft:
            raise ValueError("unexpected recovery")
        category = "reordered"
    elif not same or status != current:
        raise ValueError(f"{run}/{case}: unexpected change")
    elif current == "apply_failed":
        if "hunk has no changes" not in record.get("revision_error", ""):
            raise ValueError("unexpected unresolved failure")
        category = "no_change_hunk"
    else:
        category = "unchanged"
    if group == "regression" and not same:
        raise ValueError("regression export changed")

    args = json.loads(model.raw)
    row = dict(case_id=case, group=group, arm=arm, run=run, target=ws.target,
               v3_status=status, v3_generated=result["generated"], replay_status=current,
               category=category, same_as_v3=same, same_as_h0=new == draft,
               v3_error=original_error, replay_error=record.get("revision_error", ""),
               apply_starts=" / ".join(ws.positions),
               arguments_sha256=digest(model.raw), request_patch_sha256=digest(args["patch"]),
               h0_sha256=digest(draft), v3_sha256=digest(old) if old is not None else "",
               replay_sha256=digest(new))
    return row, new if category == "reordered" else None


def replay_case(task):
    case, group, runs = task
    baseline = Path("experiments/batch/cases") / case
    result = json.loads((baseline / "result.json").read_text())
    draft = (baseline / "candidate.patch").read_bytes().decode()
    if not draft or digest(draft) != result["patch_sha256"]:
        raise ValueError("invalid H0")
    rows = []
    with tempfile.TemporaryDirectory() as temp:
        ws = SandboxIndex(temp)
        ws.env = dict(GIT_CONFIG_GLOBAL="/dev/null", GIT_CONFIG_NOSYSTEM="1",
                      GIT_NO_REPLACE_OBJECTS="1", PATH="/usr/bin:/bin",
                      GIT_ALTERNATE_OBJECT_DIRECTORIES=str(Path("work/cache/linux.git/objects").resolve()))
        subprocess.run(["git", "init", "-q", "--template=", temp], check=True, env=ws.env)
        ws.context(result, draft)
        base_index = Path(temp) / ".git/index"
        saved = base_index.read_bytes()
        for arm, run in runs.items():
            base_index.write_bytes(saved)
            rows.append(replay(ws, case, group, arm, run, draft))
    return rows


def main():
    lock = {path: sha for sha, path in (line.split(maxsplit=1) for line in
                                      (ROOT / "v4/frozen.sha256").read_text().splitlines())}
    for name in ("feedback", "patching", "workspace", "refinement"):
        path = f"src/agent/{name}.py"
        if digest(Path(path).read_bytes().decode()) != lock[path]:
            raise ValueError(f"{path} differs from v4")
    m = json.loads((ROOT / "v3/manifest.json").read_text())
    old, new, runs = m["regression"], m["new30"], m["runs"]
    if len(old) != 10 or len(new) != 30 or len(set(old + new)) != 40 or set(runs) != set(MODES):
        raise ValueError("wrong cohort")
    tasks = [(case, "regression", {"D": runs["D"]}) for case in old]
    tasks.extend((case, "new30", runs) for case in new)
    with ThreadPoolExecutor(max_workers=2) as pool:
        rows = [pair for group in pool.map(replay_case, tasks) for pair in group]
    counts = Counter(row["category"] for row, _ in rows)
    if counts != {"unchanged": 125, "reordered": 1, "missing_reason": 1,
                  "complete_reversal": 1, "no_change_hunk": 2}:
        raise ValueError(counts)
    with (OUT / "replay_v3.csv").open("w", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=list(rows[0][0]), lineterminator="\n")
        writer.writeheader()
        for row, patch in rows:
            writer.writerow(row)
            if patch:
                (OUT / f"{row['case_id']}.patch").write_bytes(patch.encode())
    print(len(rows), dict(counts))


if __name__ == "__main__":
    main()
