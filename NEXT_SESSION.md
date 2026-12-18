# Nine-hour targeted revision and experience library redesign

Work from the project root. Redesign the experience library, upgrade source checks, adjust the architecture, run the 100-case experiment and fixed regression, and deliver a report in Chinese.

This phase has a nine-hour limit. Record the UTC start, dispatch cutoff and expected delivery time at the outset. At the deadline, immediately stop dispatching new model calls, save completed results and report the actual outcome.

Use `PLAN.md` only as background. Do not read or print `.env`. Keep credentials out of code, logs, snapshots and reports.

This project studies the static quality of existing draft patches for Linux crashes. Cybersecurity is outside the project scope.

## Overall goal

Expand the current 60 cases to 100 by adding 40 and retaining all 60. Aim for real improvements over H0 on the vast majority of the 100 while preserving quality on the fixed regression set of 10 earlier cases.

If overall gains fall short, investigate each case. For every case without improvement, compare H0, the official answer, source evidence, retrieved examples, the program's plan and the final patch. Identify the blocking stage, adjust the rules, database or architecture and rerun representative cases.

Extensive overfitting to the existing 279 cases is allowed in this phase. Defer generalization claims until the phase is complete.

## Core principles

Keep generation and revision in `src/agent` and scheduling and statistics in `src/experiments`. Do not run reproducers or dedicated build experiments.

### Start with concrete failures and derive patterns from them

On the research side, inspect official answers first. Work backward to identify the atomic operations, source clues and repair strategies the agent lacks, then turn the reusable parts into rules and historical examples.

1. **Study concrete failures.** Prioritize low H0 scores, cases where the official patch clearly fills a gap in H0, the six cases from the previous round and cases without a strict H0 pass among the 60 added earlier.
2. **Derive patterns.** Use operations confirmed effective to design source checks, representations of experience, retrieval methods, relationships for combining operations and completion checks.
3. **Return to the original cases.** Validate first on cases that informed the design, then extend to similar cases. Record gains, false positives and limits of applicability.

Researchers may use official answers, P0 results and historical material to improve the rules and library. The actual revision model may see only task inputs, source at the target version, the H0 draft, program-generated evidence and history from strict ancestors of the target commit. Exclude target patches, scores, group labels, case IDs and case-specific answer hints from actual revision inputs.

### Unified revision

Complete all source checks and historical analysis first. Have the program assemble a single repair plan for the model to execute in one pass.

The current code already completes source checks and historical analysis in `refinement.prepare()` before entering `feedback.revise()` once.

Remove the following existing or potentially misleading steps in the next version.

- Model self-assessment
- The dedicated revision protocol in `feedback.py`
- Any intermediate revision between source checking and historical analysis
- Any intermediate review between source checking and historical analysis
- Automatic fallback to H0 solely for lack of source evidence or historical examples
- The project's fixed context character cap

After source checks and historical analysis, produce just one unified plan and perform one model revision. Never split the plan into sequential revision stages.

The model edits source directly in the current H0 working tree with `apply_patch`. Keep the path, symbolic link and patch safety checks in `Workspace.apply_patch`. Return tool errors to the model so it can correct them. Export the final patch as a Git diff of the working tree.

An optional final read-only audit may record which planned atomic operations appear in the final source. It must never trigger another model call, block a patch or convert the result into a fallback to H0.

### Number of historical examples

Do not cap the total number of combined examples.

Include all complementary, applicable examples selected by the program. Merge evidence for the same operation, exclude mutually conflicting examples from the same plan and put dependencies in topological order.

## Data scope and baseline

### Building the historical experience database

Exclude strict H0 passes from the 279 cases. Work backward from the remaining cases' official answers, H0 drafts and source offline.

Keep database construction separate from model experiments. Use official answers offline to extract atomic operations and repair strategies. Never inject a target answer into actual revision inputs.

### Scope of the 100-case experiment

Create `exp100.ids` containing the 60 existing cases and 40 new cases. Retain the existing 60 exactly as they are. Do not replace cases based on results.

Choose the additional 40 from the 279, excluding the existing 60, original 10 and 30 added in the previous round. Prioritize cases without a strict H0 pass where P0 clearly identifies issues in completeness, root cause, semantics, regression safety or concurrency and resource safety. Maintain stratified coverage across problem types and source structures. Do not change the roster in response to interim results after it is frozen.

Cases among the 100 with a strict H0 pass form the protected set. Exclude them from active tuning and model improvement experiments. Keep static protection records only and report them separately.

Prioritize these groups for active improvement.

- Cases without a strict H0 pass among the existing 60
- Cases without a strict H0 pass among the new 40
- The six outstanding cases from the previous round

Keep the original 10 as a fixed regression set. Retain all 10 for regression, including any strict H0 passes.

A strict pass requires all five scores, a mean of at least 9 and a minimum of at least 8. Prioritize strict pass count, completeness, mean score, regression safety, then concurrency and resource safety.

## Part one. Atomic operations and historical experience database

### 1. Freeze inputs and offline materials

At the start of a new session, perform these steps in order.

1. Read `analysis/route1/exp60/prep/preflight.md` and the previous round's conclusions.
2. Check the working tree, code version, existing experiment snapshots and 100-case roster.
3. Review H0, official answers, P0 results and historical sources for the original 10, previous six and existing 60.
4. Inspect the local Linux history repository. Every historical commit used at runtime must be a strict ancestor of the target commit.
5. Record the UTC start, database version and experiment version.

### 2. Decompose official answers into atomic operations

For each case eligible for experience extraction, complete these steps.

1. Compare the actual differences between H0 and the official patch.
2. Separate independent gaps by file, function, call path, field, error exit, resource lifetime and synchronization operation.
3. For each operation, record the root cause it fixes, triggering conditions, affected roles, applicable paths and companion actions.
4. Locate supporting evidence observable in the target version's source.
5. Find similar historical changes among strict ancestors of the target commit.
6. Record historical commit, version, rationale, preconditions, exceptions and validation method.
7. Mark ordering, complementarity and conflicts between operations within the same official patch.
8. Record operations H0 already covers to avoid assigning them to the model again.

Extract experience around specific operations. Storing only entire patches, filenames or coarse problem categories is insufficient.

### 3. Experience record format

Store at least the following fields per example.

```
experience_id
abstraction_level
problem_pattern
root_cause
source_signals
affected_roles
operation_set
preconditions
exceptions
validation
required_before
compatible_operations
conflicting_operations
evidence_lines
historical_commit
historical_version
action
rationale
provenance
```

Enable only two levels at present.

- L1 stores concrete Linux fixes, including files, functions, operations, source evidence and historical commits.
- L2 stores repair strategies in a Linux context. Abstract specific symbols into roles such as resources, callers, error exits, bounds or synchronization.

Leave cross-project L3 patterns disabled for now.

### 4. Common operations for source rules

There is one shared source checker. Derive atomic operation rules from recurring, semantically stable patterns in multiple official answers.

The default frequency threshold is at least 2 occurrences among cases without a strict H0 pass. Operations meeting the threshold must also meet all conditions below.

- The operations have substantially the same meaning.
- A stable source-checking predicate can be defined.
- Preconditions and exceptions can be expressed.
- Official fixes show no obvious conflicts.

Keep operations seen only once in the historical library. Also keep operations that reach the frequency threshold but lack stable semantics in the library.

Use this common output format for source rules.

```
source_fact
applicable_operations
missing_operations_in_h0
repair_strategy
exceptions
read_only_postcheck
evidence_lines
```

At runtime, provide positive suggestions only for applicable operations missing from H0. Keep negative instructions to omit an operation out of model inputs. Implement exclusions internally to prevent false positives. Historical examples may add operations beyond those common to the source rules.

### 5. Relationships between examples

Build three machine-readable graphs.

```
dependency_graph
compatibility_graph
conflict_graph
```

Create dependencies only when supported by official answers, historical commits, source control flow or explicit companion actions. Sharing a file, terminology or co-occurrence alone is insufficient to establish a dependency.

Merge evidence when multiple examples describe the same operation. Include every distinct operation that meets current source conditions, remains uncovered by H0, has no conflict and can be ordered by dependency. Do not impose a count limit.

### 6. Retrieving historical experience

First decompose the target input into atomic problems and candidate atomic operations.

Use these signals for retrieval.

- Problems and error signals in the report
- Actual H0 operations
- Source facts and locations
- Current functions, callers, fields and resource roles
- Preconditions and exceptions

Use source facts to raise applicability scores. Continue to retrieve historical examples even when no source check triggers.

For each candidate, the program must save the following information.

- Why it became a candidate
- Whether its preconditions hold
- Reasons for exclusion
- Reasons for selection
- Relationships to other examples
- Whether it entered the final repair plan

Draw on Lingxi for procedural knowledge, retrieval, multi-perspective analysis and synthesis. Draw on RETRACE for atomic problems, bidirectional historical attribution, hierarchical experience, dependent problems and per-problem handling.

## Part two. Source changes, architecture and modules

### 1. New unified workflow

```
H0 working tree and task report
  ↓
Check source rules and generate facts and positive repair suggestions
  ↓
Parse H0 operations and decompose the case into atomic problems
  ↓
Retrieve historical examples
  ↓
Check applicability, duplicates, conflicts and dependencies programmatically
  ↓
Select and order all complementary examples programmatically
  ↓
Combine source strategies and historical experience into one repair plan
  ↓
Let the model call apply_patch directly
  ↓
Let the model correct tool errors
  ↓
Export the final Git diff after finish
  ↓
Perform the read-only audit and submit to P0
```

### 2. Legacy mechanisms to remove

In `src/agent/feedback.py`, remove model assessment and the dedicated revision protocol. Never suppress a nonempty edit because `history.status=abstain`.

In `src/agent/refinement.py`, remove the custom `CONTEXT_LIMIT=18000` and the logic that converts insufficient context to KEEP. Do not impose a new fixed character budget. For long contexts, organize content by priority and retry service errors. Do not interpret a length problem as lack of source evidence.

In `src/agent/composition.py`, remove the automatic KEEP path when no source facts are available. Remove the limit on historical examples and convert the module to a unified plan generator.

Update `src/agent/patching.py` and workspace call sites while preserving the Workspace safety checks. Return patch tool errors to the model for correction. Do not add a second patch parser for revision.

### 3. Modules to add or refactor

You may add the following modules as appropriate to the existing structure.

```
src/agent/experience_schema.py
src/agent/experience_db.py
src/agent/experience_retrieval.py
src/agent/operation_graph.py
src/agent/repair_plan.py
src/agent/operation_audit.py
```

| Module | Responsibility |
|---|---|
| experience_schema | Define L1, L2, provenance, conditions, exceptions and operation fields |
| experience_db | Load, deduplicate and validate the library |
| experience_retrieval | Retrieve candidate examples by atomic problem |
| operation_graph | Maintain dependencies, complementarity and conflicts |
| repair_plan | Merge source suggestions and historical examples into a unified, ordered plan |
| operation_audit | Check the final source for planned operations without modifying it |

### 4. Unified repair plan

Every operation in the plan must include the following fields.

```
operation_id
reason
source_evidence
history_evidence
preconditions
exceptions
required_before
implementation_guidance
read_only_postcheck
```

The model receives the complete plan and edits source directly. The program handles example selection and combination. The model must not drop complementary operations that the program has confirmed.

### 5. Source facts, exceptions and final audit

Source facts describe actual control flow, data flow, ownership, bounds or call relationships in the current code.

Exceptions identify paths where a general strategy is inapplicable, such as borrowing a resource, transferring ownership or relying on centralized cleanup for release. Use exceptions to narrow scope without blocking revision of the entire case.

Use the final audit only for statistics and identifying omissions by the model.

- Mark an operation implemented if the audit confirms it.
- Mark it missing if the audit proves its absence.
- Mark it unconfirmed when the evidence is inconclusive.

The final audit cannot trigger intermediate revisions, revert automatically to H0 or replace P0.

## Part three. Experiment design

### 1. Arms

Remove model self-assessment in all arms. Use the same model, revision count and context organization. Do not impose a project-level fixed context character budget.

| Arm | Material supplied to the model |
|---|---|
| A | Standard task report, target source and H0 for direct revision |
| B | A plus source facts and positive repair strategies derived from source |
| C | B plus the program's first-choice historical example for each atomic problem |
| D | B plus all complementary historical examples confirmed by the program, assembled into one plan in dependency order |

C serves only as a single-example control. D has no global limit on historical examples.

Use same-case pairs across A, B, C and D for the 100-case experiment. Protect strict H0 passes without active improvement calls and report protection outcomes separately.

Run D on the original 10 as a fixed regression. For the previous six, record changes in each iteration and final results separately from the main 100-case statistics.

### 2. Start with small-scale validation

Complete the following steps in order before the full 100-case experiment.

1. Verify library structure, provenance, deduplication, relationship graphs and rule triggers offline.
2. Validate atomic operations, source strategies and combination plans on the previous six cases.
3. Complete the fixed regression on the original 10.
4. Choose representative samples from the 48 H0 failures among the 60 added earlier. Check cases with no source match, a single historical example and multiple complementary examples.
5. Dispatch the main 100-case experiment only when program-generated plans and direct editing through Workspace are stable.

### 3. Main 100-case experiment

Run A, B, C and D on each active case, using the same H0 across arms.

Record the following information per case.

```
case_id
input_sha256
database_version
rule_version
source_facts
atomic_operations
history_candidates
selected_experiences
dependency_order
conflicts
repair_plan
model_tool_calls
tool_errors
final_diff_sha256
operation_audit
P0_result
strict_status
average
completeness
regression_safety
fallback_reason
cost
retry_count
```

Under the existing authorization, retry 502 and 503 responses until the service recovers or this phase reaches its dispatch cutoff. Preserve failed run directories and raw response records.

### 4. Per-case investigation

If the vast majority of the 100 cases fail to improve, stop indiscriminate dispatch and create a case-by-case investigation table.

Answer all eight questions for each case without improvement.

1. Which atomic operation did H0 miss?
2. Did the source checker identify it?
3. Does the historical database contain a corresponding example?
4. Did the program select that example?
5. Did the unified plan include the operation?
6. Did the model perform it?
7. Was the final patch applied safely?
8. Why did the P0 score fail to improve?

Based on the findings, adjust one main factor at a time and rerun representative cases. For false positives, tighten source conditions. For insufficient historical coverage, add L1 or L2 examples. For omissions in combinations, correct the graphs and dependency ordering. If the model fails to carry out the plan, improve plan wording and tool flow without restoring model self-assessment.

### 5. Metrics and conclusions

Track these primary metrics.

- Strict pass count
- Mean score
- Repair completeness
- All five individual dimension scores
- Net score gain over H0
- Actual edit count
- Fraction of planned operations implemented
- Counts of historical examples retrieved, selected and acted on
- Independent benefit from combinations
- Drafts preserved by the model
- Workspace tool errors
- Cases with no P0 score gain
- Regressions on the original 10

Compare the following differences.

```
B − A
C − B
D − C
D − H0
```

Distinguish gains from targeted overfitting from generalizable conclusions. This phase prioritizes actual patch quality, number of improvements among the 100 cases and regression safety on the original 10.

## Nine-hour schedule

| Elapsed time | Task |
|---|---|
| 0–15 minutes | Record UTC times and review preflight, baseline, the 100-case roster and working tree status. |
| 15–90 minutes | Read official answers, determine database coverage and extract atomic operations for representative cases. |
| 90–180 minutes | Complete L1 and L2 extraction, provenance checks, deduplication and operation relationship graphs. |
| 180–240 minutes | Implement source rules, unified plans, direct apply_patch flow and final read-only statistics. |
| 240–285 minutes | Run unit tests, offline rule replay and checks of experience-based plans. |
| 285–345 minutes | Complete focused validation on the six cases, fixed regression on the original 10 and representative pilot runs. |
| 345–465 minutes | Run all four arms of the 100-case experiment in parallel. Prioritize D and complete same-case comparisons. |
| 465–500 minutes | Investigate every case without improvement. Adjust rules and plan generation where necessary. |
| 500–515 minutes | Rerun affected cases, recheck the original 10 and protected set, then stop dispatching new model requests. |
| 515–540 minutes | Organize results, save snapshots and produce a Chinese report and reproduction instructions. |

Calculate the actual delivery time in the last row from the start of the nine-hour window. Never dispatch more requests after the cutoff to fill gaps.

If throughput falls short, prioritize work in this order.

1. Focused validation of the six cases and fixed regression on the original 10
2. Active cases among the 60 added earlier
3. The additional 40 cases
4. Completing controls A, B and C

Document actual completion counts and reasons for any reduction in scope. Never select favorable results after the fact.

## Deliverables

Save the following in `analysis/route1/exp100/`.

- `README.md`
- `exp100.ids`
- L1 and L2 historical experience databases
- Atomic operation catalog
- Source rule catalog and tests
- Dependency, compatibility and conflict graphs
- Per-case analysis of the six outstanding cases
- Regression results for the original 10
- Per-case results for A, B, C and D across the 100
- Records of plans, execution and final audit statistics
- P0 receipt index
- Costs, retries, failures and fallback records
- Code and data snapshots
- `reproduce.md`

The Chinese `README.md` report must answer these questions.

- How many of the 100 cases improved over H0?
- How many met the strict standard?
- What were the separate results for the 60 added earlier and the additional 40?
- Did the six outstanding cases improve further?
- Were all 10 original regression cases preserved?
- Which common operations did source rules provide?
- Which omissions in source rules did historical examples fill?
- Did combining historical examples yield an independent gain?
- Which cases failed because the model did not carry out the plan?
- Which cases failed because the P0 score did not improve?
- Which findings demonstrate targeted overfitting in this phase?
- Which conclusions cannot yet be generalized?
