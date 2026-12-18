# Three-hour targeted revision experiment

Complete selection, design, coding, experiments, verification and a Chinese report in `/home/jhj/github/kernelagent`. Follow this file and the user's requirements in the new session. Treat `PLAN.md` as background only. Earlier task briefs are unnecessary. As the experimenter, extract lessons, write rules and check each case yourself without waiting for outside experts. Record the UTC start time, dispatch cutoff and the roughly three-hour deadline at the beginning.

## Start with concrete failures and derive patterns from them

**As the experimenter, read the official answers first and identify the capabilities the agent lacks.** Use all 279 cases as development data, including the original Validation and Reserve sets. Tune repeatedly on these cases and prioritize actual patch quality.

1. **Study specific failures.** Start with low H0 scores, especially cases where Codex passed and H0 failed. Compare the official patch, draft and P0 deductions to identify the step driving the score gap. Then hide the answer and find clues in the contemporary report, source and draft that could guide the agent to that step.
2. **Derive mechanisms from effective practices.** When a strategy is missing, find an earlier commit using it and infer the features needed to retrieve it. For missing companion operations, write a check verifiable from source. When the official fix requires two steps, find evidence for each and test whether complementary historical examples help the agent perform both.
3. **Validate on the original cases.** Put representative cases that inspired the design into the first batch of 6. Check whether their scores improve first, then examine which other similar cases benefit and whether previously passing patches regress. Decide based on net new passes and net score gain. Retain even narrowly useful mechanisms when gains are reproducible, documenting their scope.

The researcher may inspect answers. The revision agent may use only evidence available at the time. Retain failures and regressions. Distinguish cases that informed the design from additional similar cases in the report. Both are development data. Reserve independent generalization claims for new data outside the repository.

## Questions for this round

**Can the same revision mechanism help more existing cases while preserving the gains from the previous round?** Prioritize the net increase in strict passes for actual patches, then completeness, mean score and regression safety. Separately quantify the contributions of source checks, single historical examples and combinations.

This round covers only the original 10 regression cases and 30 new cases. The user will separately launch a later phase of roughly 8 hours on 100 new cases. After all 279 cases are handled, study generalization on 100 additional cases outside the repository. Do not use either future batch early.

## Establish the current state

- First read `README.md`, `analysis/route1/README.md`, `analysis/route1/method.md` and `analysis/route1/prep/README.md`. This file's 30-case, four-arm design replaces the preliminary 12-case, three-arm proposal.
- `experiments/batch` is frozen H0. A draft is the previously generated first patch. Among 279 cases, 277 have drafts, 276 can be scored, 139 pass strictly and 105 have completeness below 8. Select using `analysis/results/h0_cases.csv` and raw receipts. The 96 cases in `datasets/selection/` come from older target versions and serve only to reproduce old splits.
- Get the original 10 from `round2` in `analysis/route1/manifest.json`. H0 and plain revision each passed 2/10. Last round's final version, `experiments/r1_guard_c2`, passed 8/10. Previous checks never triggered on the other 267 drafts, as recorded in `analysis/route1/prep/coverage.csv`. Among the remaining cases, 97 still have completeness below 8.
- Last round's code could provide up to two supporting examples for **the same problem** and trace interface history. Use the previous C2 as the regression reference. Create a true single-example arm this round and try combining **distinct, complementary revision lessons**.
- Preserve the working tree, H0 prompt, original splits, P0 reviewer lock, cache and previous artifacts. The initial Git commit omits some work. A local snapshot exists at `work/snapshots/route1-20261216/`. Do not reset the working tree or restart old batches.

## Selecting and using the 30 new cases

1. Outside the original 10, select 30 cases with an H0 draft and all five scores. Prefer **24 failures and 6 passes**. Prioritize low completeness, cases where Codex passed but H0 failed, and shared issues verifiable in existing source. For passes, prefer drafts where new rules actually suggest changes to test regression risk. If the desired mix is unavailable, document actual counts and still reach 30.
2. Inspect the official changes first, then compare H0 patches and P0 deductions. Document each draft's gap, the official approach, clues available at the time, useful historical operations and conditions that preclude copying them. Aim for 3–5 reusable strategies, such as checking multiple entry points for one field, format limits and producer formulas, conditional values and companion outputs, or staged rollback on initialization failure. Adapt to the actual distribution. Flag reports sharing an official fix and choose distinct fixes when possible.
3. Include cases with two independently verifiable omissions where possible so combinations have a real opportunity to help. Start with a pilot of 6 cases, preferably 5 failures and 1 pass, with at least one opportunity for combination. Then add the remaining 24. The pilot 6 count toward the 30.
4. Before the first model call, save the complete roster, pilot subset, grouping rationale and primary design. The old 10 and new 30 must be disjoint. After seeing results, keep the sample fixed and retain failures. All new cases are development samples. Answers may inform mechanism design but must stay out of generation inputs.

## Three areas for improvement

**1. Broaden coverage while controlling false positives.** Infer omissions from draft edits, field usage, call relationships, error exits and neighboring operations. Reduce reliance on specific filenames and constant spellings. Add positive and negative tests for each rule. Replay all available drafts using `src/experiments/analysis/guard_coverage.py` or an extension. Compare coverage across the original 10, new 30 and remaining cases. Replay offline only, with no full-dataset model calls. Distinguish five stages, check triggered, historical evidence found, suggestion issued, edit actually applied and score improved.

**2. Extract, filter and combine historical experience.** Find genuine earlier changes in the local `work/cache/linux.git`. Record source SHA, version, preconditions, rationale, companion actions and counterexamples. Deduplicate by semantics and patch fingerprint. Retrieve candidates using reports and drafts. Rank them by current source support, matching historical actions, counterexamples and conflicts. Save the reasons for selection and rejection.

Adapt the experience combination approach from [Lingxi](https://arxiv.org/abs/2510.11838). Start with the strongest evidence and add compatible examples that fill other omissions, up to 2–3 in total. For example, one example may identify which values to check and another which entry points must share that check. Repeated support for the same point does not count as complementary. Each extra example needs independent source evidence. D starts with the same example chosen by C. Fall back to one example if no reliable combination exists, use source checks alone if history is unsupported and preserve the draft if source evidence is also insufficient. Record the corresponding action, adoption and fallback reason for every example. Compare actual scores for single and combined examples. Do not concatenate historical patches.

**3. Resolve repeated-code locations.** Replay the original revision request for `ec324fb` offline. Two functions contained identical old text, producing `ambiguous context`. Support unambiguous function or context anchors in `src/agent/patching.py` and the revision context. Test editing both locations, editing just one, stale locations and unresolved ambiguity. Reject the entire edit and preserve the draft when the location is unclear. Never take the first match arbitrarily. Share the same editor across all arms.

Researchers may read official answers. Actual revisions may use only task inputs, target source, H0 drafts, tool evidence and strict ancestors of the target commit. Exclude the target fix, related backports, future commits, scores, group labels, answer lookups by case ID and case-specific hints. Verify the provenance of new examples. Keep generation and revision in `src/agent` and scheduling and statistics in `src/experiments`. Do not run reproducers or dedicated build experiments.

## Four equal-budget arms and regression

| Arm | Material provided to the revision model |
|---|---|
| A | Plain second-pass revision based on `configs/plain_revision.toml` |
| B | A plus programmatic checks and current source evidence, without history |
| C | B plus the single highest-ranked applicable historical example |
| D | B plus complementary examples, with the fallback rules above |

- All four arms share H0, target commit, model, reasoning effort, source permissions, editor, edit scope, context cap and output cap. Use one assessment and one revision per case. B/C/D share identical source evidence. Interface history counts as historical material. C has a total limit of one historical source. If edits beyond draft files are allowed, change permissions in all arms together. Record actual requests, tokens, waits, elapsed time and cache hits.
- **Use D as the primary design by default.** Compare B−A, C−B, D−C, D−A and D−H0. Plan 120 revisions on the new 30 cases. Separately rerun D on the original 10 from the same H0 and compare each against last round's final C2. Aim to retain all 8 original passes. Report improvements in the 2 original failures separately. Exclude the old 10 from gains on the new 30. Before each version change, replay checks, editing and fallback tests on the original 10. The final version needs actual regression results.
- Reuse P0 for identical patches. Reuse revision results only after confirming identical inputs, code, prompts and configuration. Give modified versions new experiment IDs and use the final version across all affected arms. Never pick the best score per case. Separately count and report D results for actual combinations, single-example fallback, source only and preserved drafts. State explicitly when too few real combinations limit the evidence.
- Run `PYTHONPATH=src python -m experiments run` from the project root. Explicitly provide a new ID, `--config`, `--inputs-from batch`, complete IDs after `--case` and `--jobs`. Check nonempty selection, expected count and uniqueness first. Never omit case selection. Use last round's scripts only as format references. The original `paired_revision.py` assumes 5/10 cases and two arms. Add or extend and test statistics support. Keep the old reproduction commands working.

## Three-hour schedule

| Elapsed time | Goal |
|---|---|
| 0–25 minutes | Verify the baseline, analyze answers, freeze the 30 cases and pilot 6, record expectations and risks. |
| 25–65 minutes | Implement checks, combinations, edit anchors, four configurations and statistics. Replay the old 10 offline. |
| 65–90 minutes | Pilot all four arms on 6 cases. Measure throughput, diagnose failures and prioritize the single most consequential fix. |
| 90–165 minutes | Freeze the final version, finish D regression on the original 10 and all four paired arms on the new 30. Reuse unchanged arms. |
| 165–180 minutes | Stop dispatching new tasks. Verify patches, scores and costs. Deliver a Chinese report. |

This schedule is a budget. Advance to the next step when ready. Parallelize analysis, implementation and verification as useful, adjusting concurrency and scheduling to observed throughput and review speed. Aim for 120 new revisions and 10 regressions in three hours, with extra reruns for changed versions. If time is short, prioritize regression on the original 10 and complete four-arm pairs for each case. Report actual results at the deadline, including missing results and failures.

## Deliverables at the deadline

- Save the manifest, code and configuration versions, reproduction commands, per-case patch and score indexes, trigger and adoption records, failures and timings in a new directory. Retain old results. Save a rollback point for the new version and exclude credentials.
- A strict pass requires all five scores, a mean of at least 9 and a minimum of at least 8. List H0, A/B/C/D and available Codex results per case. Report valid pair counts, new strict passes, losses and net gains, completeness scores rising to at least 8 or falling below 8, mean score and regression safety. Use archived external Codex scores and note scoring differences. P0 is a static review.
- State how many additional cases passed among the 30 new cases, how many of the original 8 passes were retained, how much single-example history added over source checks, how much combinations added over one example and whether repeated-code positioning was resolved in practice. Separate model non-adoption, editing failures and unchanged scores.
- Leave the next 100-case phase the current 40-case roster with completion status by case, remaining candidates and applicable rules, cost estimates and improvement priorities. If there are too few completeness cases, select topics by root cause, semantics, error handling and regression risk. Do not start the next batch in this round.
