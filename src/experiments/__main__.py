import argparse
import json
import os
import tomllib
from pathlib import Path

from dotenv import load_dotenv

from .experiment import Files, batch, identifier, progress
from .summary import summarize
from agent.config import model_config
from agent.sandbox import check, DEFAULTS


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("mode", choices=["run", "review", "summary"])
    parser.add_argument("experiment", type=identifier)
    parser.add_argument("--config", type=Path, default=Path("configs/h0.toml"))
    parser.add_argument("--case", nargs="+", type=identifier)
    args = parser.parse_args()
    load_dotenv(".env")
    cfg = tomllib.loads(args.config.read_text())
    for role in ("agent", "reviewer"):
        try:
            cfg[role] = model_config(cfg[role])
        except ValueError as exc:
            parser.error(str(exc))
    root = Path(cfg["output"])/args.experiment
    if args.mode == "run":
        if not cfg["agent"]["model"] or not cfg["agent"]["base_url"] or not os.getenv(cfg["agent"]["api_key_env"]):
            parser.error("missing agent configuration")
        if set(cfg["limits"]) != {"max_duration"} or cfg["limits"]["max_duration"] <= 0:
            parser.error("[limits] accepts only a positive max_duration")
        cfg["sandbox"] = DEFAULTS | cfg.get("sandbox", {})
        try:
            progress("Checking sandbox...")
            check(cfg["sandbox"])
        except (ValueError, RuntimeError, OSError) as exc:
            parser.error(str(exc))
        prompt = Path(cfg["prompt"]).read_text()
        root.mkdir(parents=True, exist_ok=True)
        files = Files(root, cfg)
        if (root/"config.json").exists():
            previous = json.loads((root/"config.json").read_text())
            if previous.get("prompt") == "configs/system.txt":
                previous["prompt"] = "prompts/repair_agent.txt"
            if (any(previous[k] != cfg[k] for k in cfg if k not in ("reviewer","threshold"))
                    or prompt != (root/"system.txt").read_text()):
                parser.error("generation configuration changed, choose a new experiment ID")
        else:
            files.save("system.txt", prompt)
            files.save("config.json", cfg)
        names = args.case or sorted(p.stem for p in Path(cfg["dataset"]).glob("*.json"))
        batch(root, cfg, names)
    elif not (root/"config.json").exists():
        parser.error("experiment not found")
    elif args.mode == "review":
        names = args.case or sorted(p.name for p in (root/"cases").iterdir() if p.is_dir())
        batch(root, cfg, names, review_only=True)
    summarize(root, cfg["threshold"])
    progress(f"Saved summary.json and summary.csv in {root}/")


if __name__ == "__main__":
    main()
