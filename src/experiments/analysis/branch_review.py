"""Retrospective check of the single archived 7c512c7 receive-queue branch."""
import csv
import json
import subprocess
import tempfile
from hashlib import sha256
from pathlib import Path

from .guard_coverage import Index

ROOT = Path("analysis/route1/exp30")
CASE = "7c512c7b421b211e4408a4bc7ac759e3a3eb0d44"
SOURCE = "net/qrtr/qrtr.c"
START = "int qrtr_endpoint_post("
END = "EXPORT_SYMBOL_GPL(qrtr_endpoint_post);"
CONDITION = "if (sock_queue_rcv_skb(&ipc->sk, skb))"
PUT = "qrtr_port_put(ipc);"
JUMP = "goto err;"


def branch(source):
    """Only inspect the known guard and its next three lines inside the reported function."""
    lines = source.splitlines()
    first, = [i for i, s in enumerate(lines) if s.startswith(START)]
    last = lines.index(END, first)
    index, = [i for i in range(first, last)
              if lines[i].strip() in (CONDITION, CONDITION + " {")]
    return index + 1, lines[index:index+4]


def compare(h0, revised):
    """Classify a single statement inserted between a bare if and its original jump."""
    before, after = branch(h0)[1], branch(revised)[1]
    if [s.strip() for s in before[:2]] != [CONDITION, JUMP]:
        raise ValueError("unexpected H0 branch")
    statements = [s.strip() for s in after]
    if statements[:2] == [CONDITION, JUMP]:
        return "original"
    if statements == [CONDITION + " {", PUT, JUMP, "}"]:
        return "braced"
    if statements[:3] == [CONDITION, PUT, JUMP]:
        return "unguarded_jump"
    return "unclassified"


def restore(ws, run, target):
    directory = Path("experiments") / run / "cases" / CASE
    result = json.loads((directory / "result.json").read_text())
    patch = (directory / "candidate.patch").read_bytes()
    receipt = json.loads((directory / "review-000001.json").read_text())
    signature = sha256(patch).hexdigest()
    if (result["case_id"] != CASE or result["target_commit"] != target
            or signature != result["patch_sha256"] or signature != receipt["patch_sha256"]):
        raise ValueError(f"inconsistent inputs for {run}")
    ws.context(result, patch.decode())
    return ws.git("cat-file", "blob", ":" + SOURCE), signature, receipt["average"]


def main():
    manifest = json.loads((ROOT / "v4/manifest.json").read_text())
    if CASE not in manifest["new30"] or set(manifest["runs"]) != set("ABCD"):
        raise ValueError("incompatible v4 manifest")
    baseline = Path("experiments/batch/cases") / CASE
    target = json.loads((baseline / "input.json").read_text())["target_commit"]
    rows = []
    with tempfile.TemporaryDirectory() as tmp:
        ws = Index(tmp)
        ws.env = dict(PATH="/usr/bin:/bin", GIT_CONFIG_GLOBAL="/dev/null",
                      GIT_CONFIG_NOSYSTEM="1", GIT_NO_REPLACE_OBJECTS="1",
                      GIT_ALTERNATE_OBJECT_DIRECTORIES=str(Path("work/cache/linux.git/objects").resolve()))
        subprocess.run(["git", "init", "-q", "--template=", tmp], check=True, env=ws.env)
        h0, original, _ = restore(ws, "batch", target)
        for arm in "ABCD":
            run = manifest["runs"][arm]
            source, patch, average = restore(ws, run, target)
            line, _ = branch(source)
            decision = compare(h0, source)
            rows.append(dict(case_id=CASE, arm=arm, run=run, target=target, path=SOURCE,
                             h0_if_line=branch(h0)[0], revised_if_line=line,
                             check=decision, p0_average=average,
                             h0_sha256=original, patch_sha256=patch))
    with (ROOT / "editor/branches.csv").open("w", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=list(rows[0]), lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)
    print([(row["arm"], row["check"]) for row in rows])


if __name__ == "__main__":
    main()
