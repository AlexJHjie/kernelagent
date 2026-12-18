# kernelagent

This research project automates Linux kernel crash repair using an H0 baseline and an independent P0 review. The agent edits source code using a crash report and optional `repro.syz` text. In experiment mode, the system generates a candidate patch, reviews it independently, then summarizes the results. The default threshold for a high-quality candidate is a mean score of at least 9. The project does not run reproducers or perform dynamic validation. A high score cannot prove that a patch fixes a defect.

## Installation and configuration

Run these commands from the project root on Linux with Python 3.11 or later. The system package command is for Debian and Ubuntu.

```bash
sudo apt-get install bubblewrap git ripgrep bash python3 util-linux mawk
conda create -n kernelagent python=3.12 -y
conda activate kernelagent
python -m pip install -e .
```

## Module boundaries

- `src/agent` provides the single-repair interface, CLI, default prompt and runtime tools. It can run independently without the experiment modules, reviewer configuration or experiment data.
- `src/experiments` runs batches through the agent and handles review, summaries and [offline analysis](analysis/README.md). Experiment versions, cohort definitions and scoring rules belong exclusively to this layer.
- Run experiment commands with `python -m experiments`. Raw run data lives in `experiments/` and analysis labels and reports live in `analysis/`.

## Baseline and paired revisions

The [paired English experiment](analysis/route1/exp100_en/README.md) keeps the original 100 cases and H0 patch hashes. The primary arms all start from that same applied draft. A revises it directly. B adds numbered source evidence and proposed operations. C adds one verified historical example per atomic problem. D combines examples with independent evidence and an explicit complementary relationship. The 12 originally passing drafts remain protected. The 10 regression cases and six unresolved cases from [exp30](analysis/route1/exp30/README.md) have separate denominators.

The repair agent builds one plan, edits the sandboxed working tree through `apply_patch` and exports a Git diff. Its final audit compares local source predicates without requesting a second edit. The results distinguish source coverage, historical selection, execution and review outcomes. A positive postcheck alone does not prove correctness. The research rules were designed with access to the local reference corpus and are evaluated in sample.

Use `configs/e100_{a,b,c,d}.toml` and the [reproduction guide](analysis/route1/exp100_en/reproduce.md). The archived [exp30 reproduction guide](analysis/route1/exp30/reproduce.md) explains how to validate historical receipts with their original code. English P0 uses a new prompt and cache identity. Preserve older receipts and re-evaluate frozen reference patches under the current reviewer for direct comparisons.

### Running locally

The task briefs, raw experiments, datasets and rollback snapshots live in the local workspace. Run commands at the project root. Omit `PYTHONPATH=src` if the package is installed. The model client loads endpoint settings and credentials from the local environment or `.env`. See [NEXT_SESSION.md](NEXT_SESSION.md) for the next research phase.

`experiments/batch` is the frozen H0 baseline. Use a unique ID for each new experiment and specify `--inputs-from batch` to match task inputs and target commits when comparing with H0. The plain revision configuration in `configs/plain_revision.toml` loads an existing draft into the isolated tree and permits edits to other affected source files. The default H0 configuration generates a patch directly.

```bash
export PYTHONPATH=src
python -m unittest discover -s src/experiments -t src

# Expand from Debug (5 cases) to Dev (20 cases) under the same experiment ID
python -m experiments run plain_dev --config configs/plain_revision.toml --inputs-from batch --split debug --jobs 4
python -m experiments run plain_dev --config configs/plain_revision.toml --inputs-from batch --split dev --jobs 4
python -m experiments compare batch plain_dev --split dev
```

Rerunning an experiment skips existing results. Use a new ID after changing prompts, model parameters or input sources. The generator receives only task inputs and material allowed by the selected mode. Keep cohort labels, upstream fixes and scores on the evaluation side. See [datasets/statistics.md](datasets/statistics.md) for cohort definitions and provenance.

## P0 review

Review uses `gpt-6.1-sol` with `medium` reasoning effort. The runner verifies the endpoint fingerprint, configuration and prompt before execution. It checks response parameters and search tools on receipt. See the [reviewer lock](configs/reviewer.lock.json).

Reuse the first complete score when the case, target commit, reference links, patch, review messages and reviewer configuration all match. The cache lives in `experiments/.review_cache/`. A separate review appends a receipt and updates the specified experiment's summary. Stability experiments perform three independent reviews in a separate directory.

```bash
python -m experiments seed-cache batch
python -m experiments review plain_dev --config configs/plain_revision.toml --fresh --split debug
python -m experiments summary plain_dev
python -m experiments.stability p0 --source batch --jobs 4
python -m experiments.analysis.stability experiments/.stability/p0 analysis/stability/p0
```

## Standalone repair

`python -m agent` and `kernelagent` are equivalent. They output only a patch and skip review. Both accept unique case ID prefixes and use the bundled prompt and environment variables by default. If you customized the H0 configuration, pass `--config configs/h0.toml` explicitly.

```bash
python -m agent --case f1d54f48 > candidate.patch

# For manual inputs, set SHA to the full target commit. --repro and --prompt are optional.
kernelagent --repository work/cache/linux.git --target "$SHA" --report crash.report \
  --repro repro.syz --prompt prompts/repair_agent.txt --config configs/h0.toml > candidate.patch

# Show help
python -m agent --help
python -m experiments --help
```

## Directory layout

```text
kernelagent/
├── src/
│   ├── agent/              # Standalone repair, model, tools and sandbox
│   └── experiments/        # Scheduling, review, statistics and offline analysis
├── analysis/               # Labels, reports and analysis documentation
├── prompts/                # repair_agent.txt and reviewer.txt
├── configs/h0.toml
├── KBenchSYZ/              # Case metadata
├── work/cache/
│   ├── linux.git/          # Shared source repository
│   └── downloads/          # Cached reports and reproducer text
├── experiments/<name>/     # Generated by a run
│   ├── summary.json
│   ├── summary.csv
│   └── cases/<Case ID>/    # candidate.patch, trajectory, usage and review history
├── pyproject.toml
└── README.md
```

## Sandbox directory layout

The agent starts `exec` in `/workspace/linux` by default. Calls for the same case share the source directory. Each call gets a fresh `/tmp`.

```text
/
├── workspace/
│   └── linux/          # Writable kernel sources for this case
├── tools/
│   ├── git             # Git history query client
│   ├── history.sock    # Connection to this case's history service
│   ├── awk             # Mounted when available on the host
│   └── rg              # Mounted when available on the host
├── usr/                # Mount the following host directories read-only when available
│   ├── bin/
│   ├── lib/
│   ├── lib64/
│   └── share/
├── bin -> usr/bin
├── lib -> usr/lib
├── lib64 -> usr/lib64
├── tmp/                # Temporary files and $HOME
├── proc/               # Sandbox process information
└── dev/                # Sandbox device files
```
