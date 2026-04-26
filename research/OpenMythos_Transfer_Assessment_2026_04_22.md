# OpenMythos Transfer Assessment

Date: 2026-04-22

## Scope

Assess whether `C:\Users\Oleh\Documents\GitHub\OpenMythos` or ideas from it are beneficial to:

- `C:\Users\Oleh\Documents\GitHub\Wizard_Erasmus`
- `C:\Users\Oleh\Documents\GitHub\Cognos`

This is a research memo only. No implementation changes are proposed here beyond concrete plans.

## Sources Inspected

### OpenMythos local sources

- `README.md`
- `docs/open_mythos.md`
- `open_mythos/main.py`
- `open_mythos/variants.py`
- `training/3b_fine_web_edu.py`
- `docs/datasets.md`
- `test_main.py`

### OpenMythos referenced paper abstracts verified on 2026-04-22

- Loop, Think, & Generalize: Implicit Reasoning in Recurrent-Depth Transformers
  - https://arxiv.org/abs/2604.07822
- Parcae: Scaling Laws For Stable Looped Language Models
  - https://arxiv.org/abs/2604.12946
- Universal Transformers
  - https://arxiv.org/abs/1807.03819
- Reasoning with Latent Thoughts: On the Power of Looped Transformers
  - https://arxiv.org/abs/2502.17416
- Training Large Language Models to Reason in a Continuous Latent Space
  - https://arxiv.org/abs/2412.06769
- Relaxed Recursive Transformers: Effective Parameter Sharing with Layer-wise LoRA
  - https://arxiv.org/abs/2410.20672

### Supporting OpenMythos repo notes

- `docs/open_mythos_team_app_assessment.md`
- `docs/openmythos_cognos_worker2.md`

These two notes were treated as supporting drafts, not as primary evidence.

### Wizard_Erasmus sources

- `src/team_app/team_types.h`
- `src/team_app/team_prompt_builder.cpp`
- `src/team_app/team_workflow_controller.cpp`
- `src/team_app/director_preprocessor.py`

### Cognos sources

- `README.md`
- `src/orchestration/team_orchestrator.cpp`
- `tools/build_sft_dataset.py`
- `tools/train_local_adapter.py`

## Bottom Line

OpenMythos is useful to both projects as a control-policy and training-design reference, not as an architecture to transplant literally.

The strongest transferable ideas are:

1. repeated refinement against a frozen task signal,
2. explicit iteration purpose instead of blind repetition,
3. bounded halting and anti-overthinking logic,
4. allocating extra depth only to hard cases, and
5. preserving critique-and-revision traces as reusable training data.

The ideas that should not be copied literally are OpenMythos model internals:

- MLA and GQA attention mechanics,
- RoPE and loop-index embeddings as neural features,
- LTI-stable injection parameterization,
- sparse MoE routing code,
- per-depth LoRA inside the model,
- KV-cache mechanics.

## Verified Findings: What OpenMythos Actually Ships

From `README.md`, `docs/open_mythos.md`, and `open_mythos/main.py`:

- OpenMythos implements a three-stage model: Prelude, one looped Recurrent Block, and Coda.
- The Prelude output is frozen as encoded input `e` and injected unchanged on every recurrent pass.
- The recurrent block is one shared block reused across loop depth, not a stack of unique layers.
- Repeated passes are explicitly differentiated with `loop_index_embedding(...)`.
- Halting is explicit through `ACTHalting`.
- The recurrent FFN uses routed experts plus always-on shared experts.
- The implementation includes an `LTIInjection` update path for recurrent-state stability.

From `training/3b_fine_web_edu.py`:

- the training path is still a conventional next-token pretraining job,
- over FineWeb-Edu streaming shards,
- with AdamW,
- with a fixed warmup plus cosine schedule,
- with fixed token-budget style training,
- and periodic checkpointing.

Important constraint:

- the repo README repeatedly moves from implemented mechanics into speculative claims about Claude Mythos itself;
- that speculation is useful as intuition, but it is not evidence about Anthropic internals.

## Verified Findings: What The Referenced Papers Actually Add

### Loop, Think, & Generalize

The paper supports the strongest part of the OpenMythos intuition:

- recurrent-depth transformers can improve systematic generalization,
- they can depth-extrapolate by running more inference-time recurrence,
- and they can also overthink, where excessive recurrence hurts performance.

Transfer relevance:

- repeated refinement can be valuable,
- but recurrence needs explicit stopping logic.

### Universal Transformers

This paper supports two workflow-relevant ideas:

- recurrent refinement over the same computation block can outperform fixed-depth behavior on some tasks,
- and dynamic halting can help allocate more computation only where needed.

Transfer relevance:

- stronger bounded refinement in Team App is justified,
- and hard-case-only extra depth in Cognos is justified.

### Parcae

This paper mainly strengthens the caution side:

- looped systems can become unstable,
- stability needs explicit control,
- training and test-time depth scaling have predictable but saturating returns,
- and more looping is not automatically better.

Transfer relevance:

- do not create unbounded recurrent review loops in Team App,
- do not add open-ended retries in Cognos,
- make depth allocation bounded and evidence-driven.

### Reasoning with Latent Thoughts

This paper adds one useful distinction:

- effective depth matters strongly for reasoning,
- looped models can approximate deeper non-looped models on reasoning tasks,
- and the paper explicitly separates reasoning-friendly looping behavior from plain memorization.

Transfer relevance:

- Cognos should distinguish grounded-memory examples from critique-and-revision examples in training,
- Team App should prefer deeper same-lane refinement only when the task is reasoning-heavy,
- neither repo should infer that a looped base-model rebuild is required.

### Training Large Language Models to Reason in a Continuous Latent Space

This paper is the most architecture-specific reference, but it still adds one usable analogy:

- reasoning can benefit from internal hidden-state refinement instead of always externalizing every step in tokens,
- and latent-space refinement can support broader search than a single committed token path.

Transfer relevance:

- Team App should keep repeated passes compact and objective-driven instead of forcing verbose rediscovery,
- Cognos should preserve internal critique-and-repair traces as training signal,
- this does not justify porting latent-state model mechanics into either repo.

### Relaxed Recursive Transformers

This paper is the weakest direct transfer, but it still contributes one useful principle:

- repeated shared computation can be differentiated slightly across depth,
- and early-exit plus depth-aware batching can improve efficiency.

Transfer relevance:

- repeated passes should have explicit round objectives,
- and future task-routing can vary computation by difficulty instead of treating all tasks equally.

## Inference

The references make OpenMythos more useful as a workflow-design analogy than as a code donor.

They support:

- recurrent refinement,
- explicit loop purpose,
- bounded halting,
- and adaptive extra depth.

They do not support:

- rebuilding either project around a new neural architecture.

## Wizard_Erasmus

### Verified Current Baseline

Current Team App already has much of the shell needed for a recurrent-refinement design:

- `Phase` already distinguishes `Planning`, `Execution`, `Synthesis`, `Validation`, and `Complete`.
- `TeamRunMode` already distinguishes `Agent`, `Simple`, and `Full`.
- the planning prompt already pushes Erasmus to choose the lightest structure first:
  - `TEAM_COMPOSITION: SOLO`
  - `TEAM_COMPOSITION: PEER`
  - or bounded `WORKER_COUNT`
- worker subplans already track `review_round` and `active_review_round`.
- completion review already tracks review rounds too.
- workers in `Full` already start with `execute_directly = true` after Fenrus approves the plan.
- approved workers are immediately scheduled with `scheduleExecutionWork("fenrus_plan_gate_approved")`.
- completion-review rejection already sends the same lane back for improvement instead of inventing a fresh lane.
- validation failure already reopens the run for corrective work.
- no-progress redirect limiting already exists via `kMaxRedirectsWithoutProgress`.

The main missing piece is not a new global phase. The main missing piece is a compact, stable per-lane state object that survives review and redirect cycles.

`director_preprocessor.py` currently emits only:

- `summary`
- `classifications`
- `needs_attention`
- `token_savings`

That is compression, not lane memory.

### Transfer Inference

The best OpenMythos-inspired transfer is frozen lane-state reinjection.

Analogy:

- OpenMythos keeps `e` frozen so recurrence does not drift.
- Team App should keep a compact lane card frozen across rework so the lane does not drift toward only the most recent complaint.

### Recommended Wizard_Erasmus Plan

#### 1. Add a structured lane card to current `Full`

Highest-value change.

Recommended fields:

- `goal`
- `owned_scope`
- `dependencies`
- `verification_target`
- `strongest_evidence`
- `open_blocker`
- `current_round`
- `round_objective`

Best target files:

- `src/team_app/team_types.h`
- `src/team_app/team_workflow_controller.cpp`
- `src/team_app/team_prompt_builder.cpp`
- `src/team_app/director_preprocessor.py`

#### 2. Reinject the lane card on every rework path

Use the same normalized lane card in:

- worker launch,
- supervisor redirects,
- completion-review rework,
- validation rework,
- synthesis correction.

This is the direct workflow analogue of frozen input reinjection.

#### 3. Make repeated passes explicitly round-aware

Recommended round objective pattern:

- round 1: bind scope and produce first direct evidence,
- round 2: close the highest-risk review gap,
- round 3+: converge, verify, and stop broad rediscovery.

This uses the existing review-round machinery, but gives it a durable semantic purpose.

#### 4. Consolidate lane convergence into one explicit policy

Today Team App already has:

- review-round limits,
- validation reopening,
- completion review retries,
- no-progress redirect caps.

Those guards should be unified into one lane-level convergence policy:

- `converged`: contract satisfied and directly verified,
- `blocked`: real blocker with no new state,
- `needs_rework`: gap is concrete and recoverable,
- `halted`: repeated redirection without meaningful delta.

That is the practical ACT analogue for Team App.

#### 5. Only then consider a new Team Mode

Do not add another Team Mode first.

Strengthen current `Full` first. If medium, mostly sequential tasks still get over-split after steps 1-4, then add a new mode.

### Proposed Future Mode: `Refine`

Only if the strengthened `Full` still leaves a gap.

Shape:

- one deep execution lane,
- Erasmus keeps ownership,
- Fenrus remains the blocking reviewer,
- no worker fan-out by default,
- repeated bounded refinement against the same lane card.

When it would help:

- medium tasks,
- mostly sequential work,
- tasks where depth matters more than parallelism,
- tasks that are too big for `Simple` but too narrow for multi-worker `Full`.

Why not first:

- current `Full` already contains most of the required control logic,
- the real gap is lane-state quality, not mode count.

## Cognos

### Verified Current Baseline

Cognos is explicitly a hybrid system, not a from-scratch model-training repo.

Verified from `README.md` and training tooling:

- the repo is local-first and hybrid,
- adapter training targets an existing base model,
- the default adapter path is `Qwen/Qwen2.5-3B-Instruct`,
- the training backend is MLX LoRA,
- `train_local_adapter.py` builds the SFT dataset, converts the base model to MLX, trains a LoRA adapter, and then fuses and quantizes when possible.

Verified from `team_orchestrator.cpp`:

- `run_mission()` already implements a bounded critique-and-revision loop,
- it drafts a plan,
- drafts a response,
- runs analytic review,
- fuses signals into a verdict,
- can convert an apparent approval into `Stop` or `Modify` from the fusion guard,
- retries plan refinement for up to three iterations,
- can force abstention,
- and can do one final grounded recovery pass in a hard case.

Verified from the mission-trace pipeline:

- `append_mission_trace(...)` persists:
  - `objective`
  - `visible_response`
  - `accepted_plan_steps`
  - `best_hypothesis`
  - `final_recommendation`
  - `rationale_summary`
  - several confidence fields
  - `sensor_readings`
- it does not persist:
  - `draft_response`
  - `analytic_critique`
  - detailed review status
  - suggested repair
  - iteration count

Verified from `build_sft_dataset.py`:

- `mission_trace_records(...)` currently exports only:
  - `mission_trace`
  - `fusion_trace`
- the SFT builder otherwise mostly concatenates:
  - corpus records
  - command catalog records
  - synthetic records
  - optional mission trace records

That means Cognos already computes critique-and-revision signals, but does not preserve the best parts for training.

### Transfer Inference

The strongest OpenMythos-inspired transfer to Cognos is not architecture. It is trace-preserving recurrent training signal.

Analogy:

- OpenMythos gets value from repeated refinement over a stable input signal.
- Cognos already performs repeated critique-and-revision externally in the orchestrator.
- The right move is to persist those traces and feed them back into adapter training.

### Recommended Cognos Plan

#### 1. Extend mission traces to preserve critique-and-revision structure

Highest-value change.

Add at least:

- `draft_response`
- `analytic_critique`
- final review status
- top suggested change
- whether fusion forced replanning
- whether fusion forced abstention
- iteration count

Best target file:

- `src/orchestration/team_orchestrator.cpp`

#### 2. Export new SFT record families

Add new record families in `build_sft_dataset.py`:

- `mission_revision`
  - objective + weak draft + critique -> corrected answer
- `mission_policy`
  - objective + draft + fusion summary -> answer, revise, or abstain
- optional `mission_hard_case`
  - objective + hard-case evidence summary -> cautious corrected answer

This keeps training grounded in Cognos's real behavior instead of borrowing OpenMythos runtime code.

#### 3. Make dataset mix an explicit control surface

Right now the dataset builder has only a small number of composition knobs.

Add:

- per-record-family caps,
- per-record-family multipliers,
- or explicit CLI weights.

Initial target mix:

- corpus grounding remains dominant,
- `mission_revision` and `mission_policy` are intentionally upweighted,
- command/help remains small,
- synthetic caution remains a thin regularizer.

Best target files:

- `tools/build_sft_dataset.py`
- `tools/train_local_adapter.py`

#### 4. Add bounded hard-case extra depth in `run_mission()`

This is the safe analogue of adaptive recurrence.

Use existing signals to gate one extra grounded repair cycle only for borderline hard missions:

- low fusion separation,
- persistent unsupported terms,
- contradiction-heavy evidence,
- multi-hop relation-chain presence,
- near-threshold replan pressure.

Do not add open-ended retries.

Best target file:

- `src/orchestration/team_orchestrator.cpp`

#### 5. Evaluate training impact offline before runtime changes

Measure whether the richer trace families improve:

- grounded revision quality,
- abstention quality,
- contradiction handling,
- multi-hop synthesis,
- and overclaim suppression.

That should happen before any larger runtime or model-family change.

## What I Recommend Rejecting

### Reject for Wizard_Erasmus

- copying OpenMythos model internals into Team App concepts,
- adding a new Team Mode before improving lane-state quality in `Full`,
- allowing unbounded recurrent review loops.

### Reject for Cognos

- replacing the current hybrid system with a custom recurrent transformer plan,
- trying to transplant ACT, LTI injection, MLA, GQA, or MoE into the current local-model runtime,
- treating OpenMythos README speculation about Claude Mythos as a product requirement.

## Ranked Cross-Repo Plan

1. `Wizard_Erasmus`: add a structured lane card and reinject it on redirects and rework.
2. `Cognos`: persist critique-and-revision traces in `append_mission_trace(...)`.
3. `Cognos`: emit `mission_revision` and `mission_policy` record families in `build_sft_dataset.py`.
4. `Wizard_Erasmus`: unify lane convergence and halting into one explicit policy.
5. `Cognos`: add dataset mix controls for trace-heavy training.
6. `Wizard_Erasmus`: only if the improved `Full` still over-splits medium tasks, add `TeamRunMode::Refine`.
7. `Cognos`: only after richer traces and offline evaluation, add one bounded hard-case extra repair cycle.

## Final Assessment

OpenMythos is beneficial to both projects, but mostly at the level of control policy.

For `Wizard_Erasmus`, the biggest value is a stronger recurrent-refinement workflow inside current Team App lanes.

For `Cognos`, the biggest value is turning existing critique-and-revision behavior into preserved training data and controlled hard-case depth.

If we apply those transfers, the result is not "make our projects more like OpenMythos." The result is:

- Team App lanes that drift less and converge more cleanly,
- and Cognos training that learns from its own best self-correction behavior.
