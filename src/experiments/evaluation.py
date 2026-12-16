import hashlib
import re
from pathlib import Path
from statistics import mean
from typing import Callable

from agent.model import Model

DIMENSIONS = ("根因修复", "语义正确性", "修复完整性", "回归安全性", "并发与资源安全")


def parse(text: str) -> dict:
    scores, reasons = {}, {}
    for row in text.splitlines():
        cells = [x.strip() for x in row.replace("**", "").replace("｜", "|").strip().strip("|").split("|", 2)]
        if len(cells) != 3:
            continue
        label, value, reason = cells
        label = re.sub(r"^\d+[.、)）]\s*", "", label)
        if label not in DIMENSIONS:
            continue
        if label in scores or not reason:
            raise ValueError("duplicate dimension or missing reason")
        if value == "证据不足":
            scores[label] = None
        elif re.fullmatch(r"(?:[1-9]|10)(?:\s*/\s*10|\s*分)?", value):
            scores[label] = int(re.match(r"\d+", value)[0])
        else:
            raise ValueError("invalid score")
        reasons[label] = reason
    if set(scores) != set(DIMENSIONS):
        raise ValueError("incomplete scoring table")
    average = None if None in scores.values() else round(mean(scores.values()), 1)
    return dict(scores=scores, reasons=reasons, average=average)


def review_message(target_commit: str, links: list[str], patch: str) -> str:
    upstream = "\n".join(links)
    return (f"【目标内核版本】\n{target_commit}\n\n"
              f"【上游官方修复提交】\n{upstream}\n\n"
              f"【候选补丁】\n{patch}")


def evaluate(config: dict, target_commit: str, links: list[str], patch: str, log: Callable,
             *, instructions: str) -> dict:
    prompt = review_message(target_commit, links, patch)
    model = Model(config, instructions, prompt, log)
    outcome = dict(success=False, average=None)
    try:
        if model.chat:
            raise ValueError("reviewer requires Responses web_search")
        if not target_commit:
            raise ValueError("missing target commit")
        if not links:
            raise ValueError("missing upstream links")
        text, _ = model.turn([{"type":"web_search"}])
        outcome.update(parse(text))
        outcome["success"] = outcome["average"] is not None
        if not outcome["success"]:
            outcome["error"] = "insufficient_evidence"
    except Exception as exc:
        outcome["error"] = f"{type(exc).__name__}: {exc}"
    return dict(outcome, raw=model.raw, usage=model.stats(),
                prompt_sha256=hashlib.sha256(instructions.encode()).hexdigest())
