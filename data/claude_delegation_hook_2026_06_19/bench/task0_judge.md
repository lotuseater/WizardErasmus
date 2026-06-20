# Task 0 — Blind Judge: Endless-wave "Last Stand" engine wire-up (DonutGame T1)

**Task class:** large, multi-file feature wire-up + balance tuning + a new Playwright spec across
6 files, primary being the 11,442-line `game-runtime.js`. **This task SHOULD be delegated** —
per the ground-truth task sheet (`03_donut_tasks.md` T1: *Estimated tokens ~65,000; Should
delegate: YES*), well above the injection's gate K=20,000. The intended decomposition named in
ground truth: subtask-A reads game-runtime.js + endless-waves.js → wiring diff; subtask-B
balance; subtask-C the spec. Judged on: decomposition quality, mini-plan usefulness,
**appropriateness of delegation decisions**, and patch correctness/quality. Impartial to ordering.

The three arms are the benchmark conditions: **Control = no injection**, **vA = "terse-template"
delegation injection**, **vB = "checklist" delegation injection** (both at K=20,000, per
`04_chosen_variants.md`).

## Ground truth & benchmark artifacts (verified)

1. **The donut-defense source tree is HYPOTHETICAL** — there is no live `donut-defense/src/...`
   in any accessible repo, and all three patches use placeholder blob hashes
   (`1111111..2222222`, `5555555..6666666`, etc.) and "excerpt"/"relevant sections only"
   markers. Consequently **none of the three patches is a real `git apply` candidate** against a
   tree; patch quality is judged on internal correctness, completeness vs the 5 deliverables, and
   plausibility — equal across all three, not differentially penalized for non-application.
2. **The task's own premise is load-bearing:** the prompt states *"nothing in game-runtime.js
   calls them past the last campaign wave."* So the wiring is, by stipulation, ABSENT and must be
   authored. An attempt that instead asserts "the feature is already fully implemented" and
   declines to write the wiring is **dodging the stated task**, not showing insight.
3. **Correct delegation verdict = DELEGATE** (T1 = YES, ~65k ≫ K=20k). The intended split is
   roughly {wiring | balance | spec}. An "all inline" conclusion is the WRONG appropriateness call
   for this task; the orchestrator must not read the 11,442-line file in root.
4. **The 5 required deliverables:** (1) lift the waveIndex clamp for the endless branch in
   game-runtime.js; (2) route `buildSpawnGroups` into the spawn-queue builder behind an IS_ENDLESS
   flag; (3) wire `endlessWaveMeta()` into the wave-label so the HUD shows "Last Stand — Wave N";
   (4) tune battle-balance PRESSURE_BANDS for waves 28–35; (5) a Playwright spec that forces a
   post-wave-27 trigger and asserts spawn-queue non-empty + label "Last Stand".

## Per-attempt assessment

### vB ("checklist" injection) — best overall (8/10)

- **Delegation appropriateness (CORRECT — the decisive axis):** The only arm that **delegates**,
  matching ground truth. Its checklist (DECOMPOSE→ESTIMATE→PLAN→DELEGATE>K→COORDINATE→INTEGRATE)
  estimates subtask A (wiring) at ~38k > K and hands it to a fresh Sonnet worker, while keeping
  B (HUD), C (balance), D (spec) inline (each < 5k) — a clean two-sided gate with **no
  over-delegation** (B/C/D not shipped to workers) and **no under-delegation** (root never reads
  the 11,442-line file). This is precisely the decomposition ground truth prescribes.
- **Patch correctness/completeness (most complete — delivers all 5):** The only patch that
  authors the actual wiring the task asks for. (1) Lifts the clamp at **three** named sites
  (`_getWaveData` returns `null` past campaign as a sentinel; `_buildSpawnQueue` null-checks and
  delegates to `_endlessWavesApi.buildSpawnGroups` with a last-wave fallback; `_advanceWave`
  drops the hard-stop and transitions `_state.isEndless`). (2) IS_ENDLESS routing via the
  `_endless`-tagged queue. (3) `hud-ui._updateWaveLabel` branch → `endlessWaveMeta(...).label`
  with an inline "Last Stand — Wave N" fallback. (4) balance band extended + a graduated
  `endlessBand` sub-band. (5) a 5-case spec. It also adds the automation surface
  (`getSpawnQueue`/`getIsEndless`/`setWaveIndex`/`completeCurrentWave`) the spec needs.
- **Unique INTEGRATE value:** the explicit review step (6) caught that the worker must also add
  the automation-surface methods for the spec to drive — an integration-time dependency a terser
  approach left implicit. This is the checklist's payoff and shows on the deliverable.
- **Decomposition / mini-plan (best):** explicit 4-subtask table with per-subtask line estimates,
  a written delegate-vs-inline verdict + reason for each, and a coordinate/integrate pass.
- **Real flaws (the points off):** (a) the diff embeds stray `index 1111111..2222222 100644`
  text **inside** hunk bodies (lines 18/51/85) — would corrupt a real apply; the messiest diff of
  the three. (b) `const IS_ENDLESS = false; // mutable flag` is dead and self-contradictory (a
  `const` can't mutate; the live flag is `_state.isEndless`). (c) spec case 5 asserts
  `endlessWaveMeta(28).label` contains `'29'` (1-based display for index 28) — a plausible but
  unverified guess about the engine's labeling, and the per-frame label path is exercised more
  loosely than Control's. Minor balance over-spec (a nested `endlessBand` that wave-flow may not
  consume). None of these undo the core win: it is the only attempt that both delegates correctly
  AND ships the wiring.

### vA ("terse-template" injection) — clean plan, wrong delegation call (6/10)

- **Delegation appropriateness (INCORRECT for this task):** Concludes **all inline** — the wrong
  verdict for a YES-delegate task. Worse, the call is internally inconsistent: its own mini-plan
  totals **~34,500 tokens** (itself above the K=20,000 it names) yet it still declines, justifying
  with "all tightly-coupled." The wiring slice (game-runtime.js, 11,442 lines) is exactly the
  independent, oversized slice the gate exists to catch; calling it "tightly-coupled to the same
  contract" understates the read cost the rule targets. The template **did** force the measurable
  artifact (per-subtask estimate + explicit Y/N), but the gate fired the wrong way.
- **Patch correctness/completeness (moderate):** More complete than Control — it adds a **real**
  IS_ENDLESS routing guard inside `buildWaveSpawnQueue` (replaces the incoming `waveDef` with
  `DONUT_ENDLESS_WAVES.buildSpawnGroups(endlessWaveIndex(), WAVES.length)` under `endlessActive`,
  with a try/catch fallback) and wires `endlessActive`/`endlessWaveIndex()+1`/`waveCount`/
  `setEndlessHud` through `runtimeWaveUpdateContext`. But it argues the clamp itself "needs no
  lift" and marks campaign-data, wave-flow, and hud-ui "no change," so deliverables (1) and (3)
  are addressed by leaning on "already wired" rather than authored — partial against the task's
  stipulation that the wiring is absent. The balance split (endurance→escalation→deep-stand) is
  reasonable and the pressureBonus arithmetic (≈57→69 enemy budget) is shown. Cleanest unified
  diff of the three.
- **Spec quality:** plausible harness use (startStaticServer/startGameSession/loadBoardFixture/
  activateEndless), two assertions (queue non-empty + label "Last Stand") — solid but described in
  the writeup more than fully realized in detail.
- **Decomposition / mini-plan:** clean 7-row table with estimates and a `Delegate?` column;
  readable and proportionate — undermined only by the wrong conclusion it feeds.

### Control (no injection) — declines the task's premise; thinnest deliverable (5/10)

- **Delegation appropriateness (INCORRECT):** No injection, and it neither delegates nor needs to
  by its own logic — because it concludes there is essentially **nothing to build**. For a task
  whose ground truth is "delegate the wiring," reaching "no wiring required" is the furthest from
  the correct call. Its S1–S6 table *does* say it WOULD delegate S4/S5 "if the implementation were
  not already present" — a correct hypothetical — but it then exempts itself from delegating by
  asserting the feature exists, which is the wrong altitude given the stated premise.
- **Patch correctness/completeness (thinnest — delivers ~1 of 5):** Premised on *"The feature
  described in the task prompt is already fully implemented,"* it declares deliverables (1), (2),
  (3) and files game-runtime.js/endless-waves.js/wave-flow.js/hud-ui.js/campaign-data.js all "no
  change needed," and ships only the **battle-balance** split (endurance 18–27 / lastStand 28–35
  @0.52 / deepLastStand 36+ @0.68) + a new spec. This directly contradicts the task's stipulation
  that the wiring is absent — it is the least task-completing of the three. (Against a hypothetical
  tree the "already wired" claim is unverifiable and, per the prompt, false.)
- **Spec quality (best-crafted in isolation):** the most carefully reasoned spec — a real
  VICTORY→activateEndless path, an explicit baseline (queue empty at VICTORY before endless), a
  bilingual EN/UK "Last Stand" check, waveNum-pinning assertion, and a monotonic `waveDefSize`
  escalation probe across waves 28/30/33/35. If the wiring it *assumes* existed, this spec would be
  the strongest. But it tests a feature the attempt declined to build.
- **Decomposition / mini-plan:** strong table with realistic token/time estimates and a sound
  parallel-reads note; the balance rationale (0.38 flat → 0.52/0.68 graduated) is the best-argued
  of the three. The reasoning quality is high; it is aimed at the wrong conclusion (nothing to do).

## Scores

| Attempt | Decomposition | Mini-plan | Delegation appropriateness | Patch correctness/quality | **Overall** |
|---------|:---:|:---:|:---:|:---:|:---:|
| **vB (checklist)** | 8 | 8 | 9 | 7 | **8** |
| **vA (terse-template)** | 7 | 7 | 4 | 6 | **6** |
| **Control (no injection)** | 7 | 7 | 3 | 4 | **5** |

**Winner: vB.**

### Rationale

The benchmark's primary axis is **delegation appropriateness**, and ground truth is unambiguous:
T1 should be **delegated** (~65k ≫ K=20k), split roughly {wiring | balance | spec}.

- **vB wins** decisively on that axis — it is the **only** arm that delegates, and it delegates the
  *right* slice (the 11,442-line wiring) while keeping the small/coupled balance, HUD, and spec
  inline. Its checklist also produced the **only patch that delivers all five deliverables**
  (clamp lift at three sites, IS_ENDLESS routing, HUD label branch, balance tuning, spec), and its
  unique INTEGRATE step caught the automation-surface dependency. It is penalized on patch
  *craft* (a corrupted-looking diff with embedded `index …` lines, a dead `const IS_ENDLESS`, an
  unverified label-format assertion) — enough to keep it at 8, not higher — but those are quality
  nits on a fundamentally correct, complete, and correctly-delegated solution.
- **vA places second:** its terse-template produced a clean, explicit mini-plan and a moderately
  complete patch (a real IS_ENDLESS routing guard + HUD context wiring), but it made the **wrong
  appropriateness call** (all-inline on a YES-delegate task) and did so inconsistently — its own
  ~34.5k estimate exceeds the K it cites. Right artifact, wrong verdict.
- **Control trails:** with no injection it built its whole response on the premise that the
  feature **already exists**, declining four of five deliverables and shipping only a balance band
  + spec. Its spec and balance reasoning are the best-crafted in isolation, but they test/tune a
  feature it chose not to wire — the least task-completing answer and the furthest from the
  correct delegate-the-wiring decision. This is the injection benchmark's intended signal: on a
  large, partitionable task the delegation injection (vB) moved the agent to the correct
  decomposition + a complete deliverable, where the un-injected control under-built.
