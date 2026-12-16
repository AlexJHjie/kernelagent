"""Standalone CLI for a single report and repository revision."""
import argparse
import json
import os
import sys
import tomllib
from pathlib import Path

from dotenv import load_dotenv

from . import run
from .cases import load_record, repair_input, user_message
from .config import mechanisms, model_config, system_prompt
from .model import Model, error_preview
from .sandbox import check


def log_error(event: str, data: object) -> None:
    if event == "request_error":
        print(f"🤖 Model request failed · {error_preview(data)}", file=sys.stderr, flush=True)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--case", help="case ID or unique prefix in KBenchSYZ")
    parser.add_argument("--repository", type=Path)
    parser.add_argument("--target", help="full target commit SHA")
    parser.add_argument("--report", type=Path)
    parser.add_argument("--repro", type=Path, help="optional repro.syz text for manual mode")
    parser.add_argument("--draft", type=Path, help="candidate Git diff for refinement")
    parser.add_argument("--config", type=Path, help="optional TOML file")
    parser.add_argument("--prompt", type=Path, help="override the default system prompt")
    args = parser.parse_args()
    manual = (args.repository, args.target, args.report)
    if args.case is not None:
        if args.repro is not None or any(item is not None for item in manual):
            parser.error("--case cannot be combined with --repository, --target, --report or --repro")
    elif not all(manual):
        parser.error("provide --case or all of --repository, --target and --report")
    load_dotenv(".env")
    try:
        cfg = tomllib.loads(args.config.read_text()) if args.config else {}
        if args.case is not None:
            case = repair_input(cfg, *load_record(cfg, args.case, allow_prefix=True))
            repository, target = Path(case["source_repository"]), case["target_commit"]
            message = user_message(case["crash_report"], case["repro_syz"])
        else:
            repository, target = args.repository, args.target
            message = user_message(args.report.read_text(), args.repro.read_text() if args.repro else None)
        settings = model_config(cfg.get("agent", dict(
            api_type="responses", base_url="${OPENAI_BASE_URL}", api_key_env="OPENAI_API_KEY",
            model="${EXPERT_MODEL}", reasoning_effort="${EXPERT_REASONING_EFFORT}",
            request_timeout=180 if args.case is not None else 120)))
        key = os.getenv(settings["api_key_env"])
        if not key or not settings["base_url"] or not settings["model"]:
            parser.error("missing model, URL or API key")
        prompt = args.prompt or Path(cfg.get("prompt", Path(__file__).with_name("repair_agent.txt")))
        enabled = mechanisms(settings)
        model = Model(settings, system_prompt(prompt.read_text(), enabled), message.replace(key, "[REDACTED]"), log_error)
        limits = cfg.get("limits", {})
        if set(limits) - {"max_duration"}:
            parser.error("[limits] accepts only max_duration")
        sandbox = cfg.get("sandbox", {})
        check(sandbox)
        draft = args.draft.read_text() if args.draft else None
        if draft and key in draft:
            parser.error("draft contains sensitive data")
        session, patch = run(model, repository, target, sandbox=sandbox, mechanisms=enabled,
                             draft=draft, **limits)
        if key in patch:
            parser.error("candidate contains sensitive data")
        sys.stdout.write(patch)
        print(json.dumps(session, ensure_ascii=False).replace(key, "[REDACTED]"), file=sys.stderr)
        if session["termination"] not in ("finish", "final_text"):
            raise SystemExit(1)
    except (OSError, ValueError, RuntimeError, KeyError) as exc:
        parser.error(str(exc))


if __name__ == "__main__":
    main()
