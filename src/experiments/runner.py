import hashlib
import json
import os
import re
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

from agent import refinement, run
from agent.config import mechanisms
from agent.cases import load_record, repair_input, user_message
from .evaluation import evaluate
from . import review_cache
from agent.model import Model, error_preview


def progress(message: str) -> None:
    line = "".join(c if c.isprintable() else " " for c in message)
    print(f"[{time.strftime('%H:%M:%S')}] {line}", file=sys.stderr, flush=True)


def now() -> str:
    return datetime.now(timezone.utc).isoformat()


def dispatch_deadline_reached() -> bool:
    """Return whether this process must stop starting new model calls."""
    value = os.environ.get("KERNELAGENT_STOP_AT", "")
    if not value:
        return False
    try:
        deadline = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return False
    return datetime.now(timezone.utc) >= deadline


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
    source = config.get("inputs_from")
    if source:
        # Reuse only the original task inputs. Draft loading is separate and never reads reviews.
        folder = Path(config["output"])/identifier(source)/"cases"/name
        baseline = json.loads((folder/"input.json").read_text())
        if (any(baseline[k] != case[k] for k in ("case_id", "crash_report", "repro_syz"))
                or json.loads((folder/"upstream.json").read_text()) != links):
            raise ValueError(f"baseline task mismatch: {name}")
        case["target_commit"] = baseline["target_commit"]
    return dict(case, upstream_links=links)


def read_draft(config, case):
    folder = Path(config["output"])/identifier(config["inputs_from"])/"cases"/identifier(case["case_id"])
    record = json.loads((folder/"result.json").read_text())
    patch = (folder/"candidate.patch").read_text()
    if (not patch or not record["generated"] or record["case_id"] != case["case_id"]
            or record["target_commit"] != case["target_commit"] or digest(patch) != record["patch_sha256"]):
        raise ValueError(f"draft mismatch: {folder.name}")
    return patch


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
    result = dict(case_id=name, version=config.get("experiment", {}).get("version", "H0"), started=now(), model=cfg["model"],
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
        draft = read_draft(config, case) if refinement.mode(mechanisms(cfg)) else None
        if re.fullmatch(r"[0-9a-f]{40}", name) and any(name in text for text in (message, prompt, draft or "")):
            raise ValueError("case identifier in model input")
        if draft and files.clean(draft) != draft:
            raise ValueError("draft contains sensitive data")
        model = Model(cfg, prompt, files.clean(message), files.log)
        progress("Preparing workspace...")
        session, patch = run(model, Path(case["source_repository"]), case["target_commit"],
                             max_duration=config["limits"]["max_duration"], sandbox=config.get("sandbox"),
                             mechanisms=mechanisms(cfg), draft=draft)
        result.update(session)
        if files.clean(patch) != patch:
            raise ValueError("candidate contains sensitive data")
        files.save("candidate.patch", patch)
        result.update(generated=bool(patch), patch_sha256=digest(patch))
    except Exception as exc:
        result.update(termination="case_error", error=f"{type(exc).__name__}: {exc}")
    if model:
        result["usage"] = model.stats()
    if "refinement" in result:
        files.save("refinement.json", result["refinement"])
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


def review(files: Files, config: dict, *, fresh: bool = False) -> None:
    start, started = time.monotonic(), now()
    root = files.root
    case = json.loads((root/"result.json").read_text())
    if not case["generated"]:
        progress("Skipping review (no patch)")
        return
    index = max((int(p.stem.split("-")[1]) for p in root.glob("review-*.json")), default=0)+1
    destination = f"review-{index:06}.json"
    def log(event: str, data: object) -> None:
        if event in ("request", "request_error"):
            files.show(event, data, "Reviewer")
        with (root/"review.jsonl").open("a") as stream:
            print(files.clean(json.dumps(dict(time=now(), attempt=index, event=event, data=data),
                                         ensure_ascii=False)), file=stream)
    snapshot = config.get("_review_snapshot") or review_cache.freeze(config)
    case, links, patch = review_cache.inputs(root)
    key = review_cache.key_for(snapshot, case, links, patch)
    cache = Path(config["output"])/".review_cache"/(key+".json")

    def request():
        progress(f"Starting external review (attempt {index})")
        result = evaluate(config["reviewer"], case["target_commit"], links, patch, log,
                          instructions=snapshot["instructions"])
        if result["success"] and snapshot["expected"] and (
                review_cache.effective(result["raw"]) != snapshot["expected"]):
            result.update(success=False, average=None, error="reviewer_profile_mismatch")
        return result

    def save(outcome):
        outcome.update(started=started, ended=now(), seconds=time.monotonic()-start,
                       config=config["reviewer"], patch_sha256=case["patch_sha256"],
                       cache_hit="cache_source" in outcome, cache_bypass=fresh, cache_key=key)
        files.save(destination, outcome)

    if fresh:
        outcome = request()
        save(outcome)
    else:
        with review_cache.locked(cache):
            if cache.exists():
                outcome = review_cache.lookup(cache)
                if (outcome["patch_sha256"] != case["patch_sha256"]
                        or outcome["prompt_sha256"] != snapshot["profile"]["prompt_sha256"]):
                    raise ValueError("cache input mismatch")
                log("cache_hit", dict(key=key, source=outcome["cache_source"]))
                progress(f"Using cached review for {case['case_id']}")
            else:
                outcome = request()
            save(outcome)
            if not outcome["cache_hit"]:
                review_cache.store(cache, json.loads((root/destination).read_text()), str(root/destination))
    if outcome["success"]:
        status = f"Review complete · {outcome['average']:.1f}/10"
    else:
        status = "Review failed · " + files.clean(str(outcome.get("error", "unknown")))[:140]
    progress(f"{status} · {outcome['seconds']:.1f}s")


def batch(root: Path, config: dict, names: list[str], review_only: bool = False,
          jobs: int = 1) -> None:
    prompt = "" if review_only else (root/"system.txt").read_text()
    unique = dict.fromkeys(names)
    if jobs > 1:
        from concurrent.futures import ProcessPoolExecutor
        # Each case has its own checkout, logs and deadline signal.
        with ProcessPoolExecutor(max_workers=jobs) as pool:
            futures = [pool.submit(batch, root, config, [name], review_only) for name in unique]
            for future in futures:
                future.result()
        return
    for index, name in enumerate(unique, 1):
        progress(f"[{index}/{len(unique)}] Case {name}")
        folder = root/"cases"/identifier(name)
        try:
            files = Files(folder, config)
            existing = folder / "result.json"
            retryable = False
            if existing.exists() and not review_only:
                try:
                    saved = json.loads(existing.read_text())
                    retryable = (not saved.get("generated") and
                                 saved.get("termination") in {"case_error", "agent_error", "max_duration"})
                    requested = {x for x in os.environ.get("KERNELAGENT_RETRY_CASES", "").split(",") if x}
                    if name in requested:
                        ref = saved.get("refinement", {})
                        audit = ref.get("operation_audit", {})
                        retryable = (bool(ref.get("repair_plan", {}).get("operations")) and
                                     (not ref.get("changed") or bool(audit.get("missing")) or
                                      bool(audit.get("unconfirmed")) or int(ref.get("tool_errors", 0)) > 0))
                except (OSError, ValueError, TypeError):
                    retryable = True
            if not existing.exists() or retryable:
                if review_only:
                    raise ValueError("no completed case")
                if dispatch_deadline_reached():
                    progress("stop_at reached, no new model call dispatched")
                    continue
                folder.mkdir(parents=True, exist_ok=True)
                if (folder/"trajectory.jsonl").exists():
                    folder.rename(root/("interrupted-" + name + "-" + str(time.time_ns())))
                    folder.mkdir()
                generate(files, config, name, prompt)
            elif not review_only:
                progress("Skipping generation (existing result)")
            if review_only or not any(folder.glob("review-*.json")):
                if dispatch_deadline_reached():
                    progress("stop_at reached, no new reviewer call dispatched")
                    continue
                review(files, config, fresh=config.get("_fresh", False))
            else:
                progress("Skipping review (existing review)")
        except Exception as exc:
            progress(f"Case failed · {type(exc).__name__}")
