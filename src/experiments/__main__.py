"""Run, review, or compare experiments from the project root."""
import argparse
import json
import os
import tomllib
from pathlib import Path

from dotenv import load_dotenv

from agent import refinement
from agent.config import mechanisms, model_config, system_prompt
from agent.sandbox import check, DEFAULTS
from .runner import Files, batch, identifier, progress, read_case, read_draft, digest
from .splits import load_split, SELECTABLE
from .summary import summarize
from .review_cache import freeze, seed


def arguments():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="mode", required=True)
    for mode in ("run", "review", "summary"):
        sub = commands.add_parser(mode)
        sub.add_argument("experiment", type=identifier)
        sub.add_argument("--config", type=Path, default=Path("configs/h0.toml"))
        if mode == "summary":
            continue
        group = sub.add_mutually_exclusive_group()
        group.add_argument("--case", nargs="+", type=identifier)
        group.add_argument("--split", choices=SELECTABLE)
        sub.add_argument("--jobs", type=int, choices=range(1, 5), default=1)
        if mode == "review":
            sub.add_argument("--fresh", action="store_true", help="bypass cache reads and writes")
        if mode == "run":
            sub.add_argument("--inputs-from", type=identifier, help="match saved input revisions")
    sub = commands.add_parser("seed-cache")
    sub.add_argument("experiment", type=identifier)
    sub.add_argument("--config", type=Path, default=Path("configs/h0.toml"))
    sub = commands.add_parser("compare")
    sub.add_argument("base", type=identifier)
    sub.add_argument("trial", type=identifier)
    sub.add_argument("--split", choices=SELECTABLE)
    sub.add_argument("--root", type=Path, default=Path("experiments"))
    sub.add_argument("--out", type=Path)
    return parser


def prepare(args, cfg, root):
    agent = cfg["agent"]
    if not agent["model"] or not agent["base_url"] or not os.getenv(agent["api_key_env"]):
        raise ValueError("missing agent configuration")
    if set(cfg["limits"]) != {"max_duration"} or cfg["limits"]["max_duration"] <= 0:
        raise ValueError("[limits] accepts only a positive max_duration")
    cfg["sandbox"] = DEFAULTS | cfg.get("sandbox", {})
    enabled = mechanisms(agent)
    if enabled and not cfg.get("experiment", {}).get("version"):
        raise ValueError("enabled mechanisms require an experiment version")
    prompt = system_prompt(Path(cfg["prompt"]).read_text(), enabled)
    dataset = Path(cfg["dataset"])
    names = load_split(args.split) if args.split else args.case
    names = names or sorted(p.stem for p in dataset.glob("*.json"))
    if not names or any(not (dataset/(n+".json")).is_file() for n in names):
        raise ValueError("missing case inputs")
    kind = refinement.mode(enabled)
    if kind and not args.inputs_from:
        raise ValueError("draft refinement requires --inputs-from")
    if args.inputs_from:
        if args.inputs_from == args.experiment:
            raise ValueError("cannot use the same experiment as input and output")
        cfg["inputs_from"] = args.inputs_from
        for name in names:
            case = read_case(cfg, name)
            if kind:
                sha = digest(read_draft(cfg, case))
                result = root/"cases"/name/"result.json"
                if result.exists() and json.loads(result.read_text()).get("refinement", {}).get("input_sha256") != sha:
                    raise ValueError(f"saved draft changed: {name}")
    if args.split:
        previous_cases = {p.parent.name for p in root.glob("cases/*/result.json")}
        if not previous_cases.issubset(names):
            raise ValueError("experiment already contains cases outside this split")
        manifest = root/f"split-{args.split}.json"
        if manifest.exists() and names != json.loads(manifest.read_text()):
            raise ValueError("split changed, choose a new experiment ID")
    existing = root/"config.json"
    if existing.exists():
        previous = json.loads(existing.read_text())
        if previous.get("prompt") == "configs/system.txt":
            previous["prompt"] = "prompts/repair_agent.txt"
        fields = (previous.keys() | cfg.keys()) - {"reviewer", "threshold"}
        if (any(previous.get(k) != cfg.get(k) for k in fields)
                or prompt != (root/"system.txt").read_text()):
            raise ValueError("generation configuration changed, choose a new experiment ID")
    progress("Checking sandbox...")
    check(cfg["sandbox"])
    root.mkdir(parents=True, exist_ok=True)
    files = Files(root, cfg)
    if not existing.exists():
        files.save("system.txt", prompt)
        files.save("config.json", cfg)
    if args.split:
        files.save(manifest.name, names)
    return names


def execute(args):
    if args.mode == "compare":
        from .analysis.compare import compare
        suffix = f"_{args.split}" if args.split else ""
        out = args.out or Path("analysis/comparisons")/f"{args.base}_vs_{args.trial}{suffix}"
        compare(args.root/args.base, args.root/args.trial, out,
                load_split(args.split) if args.split else None)
        progress(f"Saved comparison in {out}/")
        return
    load_dotenv(".env")
    cfg = tomllib.loads(args.config.read_text())
    for role in ("agent", "reviewer"):
        cfg[role] = model_config(cfg[role])
    root = Path(cfg["output"])/args.experiment
    snapshot = freeze(cfg) if args.mode != "summary" else None
    if args.mode == "seed-cache":
        if not (root/"cases").is_dir():
            raise ValueError("experiment not found")
        print(json.dumps(seed(root, root.parent/".review_cache", snapshot)))
        return
    if args.mode == "run":
        names = prepare(args, cfg, root)
        cfg["_review_snapshot"] = snapshot
        batch(root, cfg, names, jobs=args.jobs)
    elif not (root/"config.json").exists():
        raise ValueError("experiment not found")
    elif args.mode == "review":
        names = load_split(args.split) if args.split else args.case
        names = names or sorted(p.name for p in (root/"cases").iterdir() if p.is_dir())
        cfg.update(_review_snapshot=snapshot, _fresh=args.fresh)
        batch(root, cfg, names, review_only=True, jobs=args.jobs)
    summarize(root, cfg["threshold"])
    progress(f"Saved summary.json and summary.csv in {root}/")


def main() -> None:
    parser = arguments()
    args = parser.parse_args()
    try:
        execute(args)
    except (ValueError, RuntimeError, KeyError, OSError) as exc:
        parser.error(str(exc))


if __name__ == "__main__":
    main()
