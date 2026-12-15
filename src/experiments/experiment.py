import hashlib
import json
import os
import re
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

from agent import run
from agent.cases import load_record, repair_input, user_message
from .evaluation import evaluate
from agent.model import Model, error_preview


def progress(message: str) -> None:
    line = "".join(c if c.isprintable() else " " for c in message)
    print(f"[{time.strftime('%H:%M:%S')}] {line}", file=sys.stderr, flush=True)


def now() -> str:
    return datetime.now(timezone.utc).isoformat()


def identifier(value: str) -> str:
    if not re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9_.-]*", value):
        raise ValueError("invalid case or experiment ID")
    return value


def digest(text: str) -> str:
    return hashlib.sha256(text.encode()).hexdigest()


def read_case(config: dict, name: str) -> dict:
    name, record = load_record(config, name)
    case = repair_input(config, name, record)
    links = ([c["link"] for c in record["fix-commits"]] if "crashes" in record
             else record.get("upstream_links", []))
    return dict(case, upstream_links=links)


class Files:
    def __init__(self, root: Path, config: dict):
        self.root = root
        self.keys = [os.getenv(config[k]["api_key_env"]) for k in ("agent", "reviewer")]

    def clean(self, text: str) -> str:
        for key in self.keys:
            if key:
                text = text.replace(json.dumps(key, ensure_ascii=False)[1:-1], "[REDACTED]")
                text = text.replace(key, "[REDACTED]")
        return re.sub(r'(?i)\b(?:sk-[\w-]{20,}|Bearer [\w.=-]{10,})', '[REDACTED]', text)

    def show(self, event: str, data: dict | str, role: str = "Model") -> None:
        if event == "request":
            retry = f" (retry {data['retry']}/{data['retries']})" if data["retry"] else ""
            progress(f"🤖 {role} request #{data['turn']}{retry}")
        elif event == "request_error":
            progress(f"🤖 {role} request failed · {self.clean(error_preview(data))}")
        elif event == "call":
            name = data["name"]
            preview = ""
            if name == "exec":
                args = data["arguments"]
                if isinstance(args, str):
                    try:
                        args = json.loads(args)
                    except ValueError:
                        args = None
                if isinstance(args, dict) and isinstance(args.get("command"), str):
                    command = self.clean(args["command"]).splitlines()
                    if command:
                        preview = " · " + command[0][:100]
                        if len(command) > 1 or len(command[0]) > 100:
                            preview += "…"
            icon = {"exec": "💻", "apply_patch": "📝", "finish": "🏁"}.get(str(name), "🔧")
            progress(f"{icon} {self.clean(str(name))[:32]}{preview}")
        elif event == "result":
            result = data["result"]
            if result.get("timed_out"):
                progress("💻 Command timed out")
            elif "error" in result:
                reason = self.clean(str(result["error"])).strip().splitlines()
                detail = reason[0][:180] if reason else "See tool_calls.jsonl"
                progress(f"Tool call failed · {detail}")
            elif result.get("exit_code"):
                progress(f"💻 Exit code {result['exit_code']}")

    def save(self, name: str, obj: object) -> None:
        content = obj if isinstance(obj, str) else json.dumps(obj, ensure_ascii=False, indent=2)
        tmp = self.root/(name+".tmp")
        tmp.write_text(self.clean(content))
        tmp.replace(self.root/name)

    def log(self, event: str, data: object) -> None:
        if event in ("request", "request_error", "call", "result"):
            self.show(event, data)
        elif event == "tools":
            progress("Workspace ready")
        def public(value):
            if isinstance(value, dict):
                return {k: public(v) for k, v in value.items()
                        if k not in ("reasoning_content", "encrypted_content")}
            if isinstance(value, list):
                return [public(v) for v in value]
            return value
        line = self.clean(json.dumps(dict(time=now(), event=event, data=public(data)), ensure_ascii=False))
        for name in (["trajectory.jsonl","tool_calls.jsonl"] if event in ("call","result")
                     else ["trajectory.jsonl"]):
            with (self.root/name).open("a") as stream:
                print(line, file=stream)
        with (self.root/"agent.log").open("a") as stream:
            print(now(), event, file=stream)


def generate(files: Files, config: dict, name: str, prompt: str) -> None:
    start = time.monotonic()
    cfg = config["agent"]
    result = dict(case_id=name, version="H0", started=now(), model=cfg["model"],
                  reasoning_effort=cfg.get("reasoning_effort"), prompt_sha256=digest(prompt),
                  turns=0, tool_calls=0, generated=False, files_changed=0, additions=0, deletions=0,
                  usage=dict(requests=0, total=0, cost=0))
    model = None
    try:
        case = read_case(config, name)
        links = case.pop("upstream_links")
        files.save("input.json", case)
        files.save("upstream.json", links)
        result["target_commit"] = case["target_commit"]
        message = user_message(case["crash_report"], case["repro_syz"])
        model = Model(cfg, prompt, files.clean(message), files.log)
        progress("Preparing workspace...")
        session, patch = run(model, Path(case["source_repository"]), case["target_commit"],
                             max_duration=config["limits"]["max_duration"], sandbox=config.get("sandbox"))
        result.update(session)
        if files.clean(patch) != patch:
            raise ValueError("candidate contains sensitive data")
        files.save("candidate.patch", patch)
        result.update(generated=bool(patch), patch_sha256=digest(patch))
    except Exception as exc:
        result.update(termination="case_error", error=f"{type(exc).__name__}: {exc}")
    if model:
        result["usage"] = model.stats()
    files.save("usage.json", result["usage"])
    files.save("final_response.json", result.pop("final", None))
    result.update(ended=now(), seconds=time.monotonic()-start)
    files.log("end", result)
    files.save("result.json", result)
    status = (f"Patch generated · files changed: {result['files_changed']}" if result["generated"] else "No patch generated")
    reason = result["termination"]
    if result.get("error"):
        reason += " · " + files.clean(result["error"])[:140]
    progress(f"{status} · {reason} · {result['seconds']:.1f}s")


def review(files: Files, config: dict) -> None:
    start, started = time.monotonic(), now()
    root = files.root
    case = json.loads((root/"result.json").read_text())
    if not case["generated"]:
        progress("Skipping review (no patch)")
        return
    index = max((int(p.stem.split("-")[1]) for p in root.glob("review-*.json")), default=0)+1
    progress(f"Starting external review (attempt {index})")
    def log(event: str, data: object) -> None:
        if event in ("request", "request_error"):
            files.show(event, data, "Reviewer")
        with (root/"review.jsonl").open("a") as stream:
            print(files.clean(json.dumps(dict(time=now(), attempt=index, event=event, data=data),
                                         ensure_ascii=False)), file=stream)
    try:
        patch = (root/"candidate.patch").read_bytes().decode()
        if not patch or digest(patch) != case["patch_sha256"]:
            raise ValueError("candidate changed")
        links = json.loads((root/"upstream.json").read_text())
        outcome = evaluate(config["reviewer"], case["target_commit"], links, patch, log)
    except Exception as exc:
        outcome = dict(success=False, error=f"{type(exc).__name__}: {exc}", usage={"cost":None})
    outcome.update(started=started, ended=now(), seconds=time.monotonic()-start,
                   config=config["reviewer"], patch_sha256=case["patch_sha256"])
    files.save(f"review-{index:06}.json", outcome)
    if outcome["success"]:
        status = f"Review complete · {outcome['average']:.1f}/10"
    else:
        status = "Review failed · " + files.clean(str(outcome.get("error", "unknown")))[:140]
    progress(f"{status} · {outcome['seconds']:.1f}s")


def batch(root: Path, config: dict, names: list[str], review_only: bool = False) -> None:
    prompt = "" if review_only else (root/"system.txt").read_text()
    unique = dict.fromkeys(names)
    for index, name in enumerate(unique, 1):
        progress(f"[{index}/{len(unique)}] Case {name}")
        folder = root/"cases"/identifier(name)
        try:
            files = Files(folder, config)
            if not (folder/"result.json").exists():
                if review_only:
                    raise ValueError("no completed case")
                folder.mkdir(parents=True, exist_ok=True)
                if (folder/"trajectory.jsonl").exists():
                    folder.rename(root/("interrupted-" + name + "-" + str(time.time_ns())))
                    folder.mkdir()
                generate(files, config, name, prompt)
            elif not review_only:
                progress("Skipping generation (existing result)")
            if review_only or not any(folder.glob("review-*.json")):
                review(files, config)
            else:
                progress("Skipping review (existing review)")
        except Exception as exc:
            progress(f"Case failed · {type(exc).__name__}")
