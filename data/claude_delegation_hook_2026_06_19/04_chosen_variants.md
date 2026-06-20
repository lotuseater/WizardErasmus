# 04 — Chosen Delegation-Injection Variants for the A/B Benchmark
Generated: 2026-06-19. Output dir: `C:/Users/Oleh/Documents/GitHub/Wizard_Erasmus/data/claude_delegation_hook_2026_06_19`
Decision authority: orchestrator review of `design_0.md` (VARIANT 0 "terse-template"), `design_1.md`
(VARIANT 1 "heuristic-rich"), `design_2.md` (VARIANT 2 "checklist"), grounded on `01_codex_reference.md`,
`02_hook_mechanism.md`, `03_donut_tasks.md`, and `plan_prompt.rs` (read-only).

This file fixes the TWO injection variants to benchmark and the SINGLE K to A/B. The two bodies below are
the **verbatim strings the candidate hook emits** (one bullet each, after the shared HEADER). A later slice
wires them into a candidate `delegation_hook.py` (mechanism per `02_hook_mechanism.md §9`); this design only
fixes the texts + K. NO live `~/.claude` edits.

---

## TL;DR

- **Benchmark these two variants:**
  - **VARIANT A = "terse-template"** (from `design_0`, the FLOOR): smallest non-zero injection, names K
    literally, ships the one-line mini-plan template `<subtask> -- ~<est> tok -- delegate? Y/N -- why`.
  - **VARIANT B = "checklist"** (from `design_2`): 6-step skim-optimized procedure
    DECOMPOSE -> ESTIMATE -> PLAN -> DELEGATE>K -> COORDINATE -> INTEGRATE, with a leading "trivial -> skip"
    escape hatch.
- **Drop VARIANT 1 ("heuristic-rich")** from the A/B (reasons in §3).
- **Single K to A/B = `K = 20000`** (a slice argues against codex's 26000 — see §4). Both variants keep K as
  a state-file field so the full sweep {15000, 20000, 26000, 35000} can run later with zero code change.
- **Shared HEADER** (emitted once, before whichever bullet(s) are selected) is in §2.

---

## 1. The two FINAL injection texts (verbatim, K = 20000)

Both are ASCII-only (safe payload for the `.py` constant under the PowerShell `& py -3.14` launcher), one
`- ` bullet, and stack cleanly after the existing prompt-economy bullets. Word counts (header excluded) are
within the <=120-word cap: VARIANT A = **107 words**, VARIANT B = **113 words** (verified by script).

### VARIANT A — "terse-template" (the FLOOR; benchmark this)

```
- Task-delegation planning: for a non-trivial task, first decompose it into subtasks and write a one-line-per-subtask mini-plan `<subtask> -- ~<est> tok -- delegate? Y/N -- why`, estimating each subtask's token cost (reading + generation + tool output). Delegate any subtask whose estimate exceeds K=20000 tokens AND is independent to a FRESH subagent with a bounded brief; keep subtasks under K, or tightly-coupled, or on the finalize/git/exact-lookup path INLINE. When unsure a cheaper model matches the quality, give the worker your own best model and effort. Stay a lean coordinator/reviewer in the root -- don't do a worker's heavy reading/writing yourself. State the delegate-vs-inline decision explicitly in the plan.
```

### VARIANT B — "checklist" (benchmark this)

```
- Delegation checklist (big tasks only; one-liners/chat -> skip, no plan): (1) DECOMPOSE the task into subtasks; (2) ESTIMATE each subtask's token cost in one line; (3) PLAN -- a 3-6 step mini-plan stating, per subtask, delegate-or-inline + why; (4) DELEGATE>K -- hand any subtask whose estimate >= K=20000 tokens AND that is independent to a FRESH subagent; keep smaller/tightly-coupled ones and all git/finalize/exact-lookup steps inline; when unsure a cheaper model matches the quality, give the worker your best model and effort; (5) COORDINATE -- stay a lean planner/reviewer, don't do a worker's heavy reading in root, one fresh worker per unrelated slice; (6) INTEGRATE -- review each worker's result, then assemble + verify.
```

> Edits applied vs the source designs (both): K instantiated to **20000**; the
> best-model-when-in-doubt clause (Claude's `delegate-best-model-when-in-doubt` rule, and codex's
> "prefer the highest-capability/best model ... whenever you are not sure a cheaper worker can do the task
> with the same quality") folded in so NO load-bearing codex principle is lost when VARIANT 1 is dropped.
> Fresh-worker-per-unrelated-slice is already present in both ("FRESH subagent" / "one fresh worker per
> unrelated slice"). Everything else is verbatim from `design_0` §1 and `design_2` §2.

---

## 2. Shared HEADER (emitted once, before the selected bullet(s))

Mirrors the live `prompt_economy_hook.py` HEADER style and carries the SAME validated anti-ceremony clause
("Apply to substantive work; SKIP on trivial or conversational turns"). 35 words, ASCII.

```
[delegation-economy: decompose -> mini-plan with per-subtask token estimates -> delegate big independent subtasks (>=K) to fresh workers, keep small/coupled/finalize work inline, stay a lean coordinator. Apply to substantive work; SKIP on trivial or conversational turns.]
```

For the A/B harness, each WITH-injection condition = `HEADER + "\n" + <one bullet> + "\n"`; the CONTROL
condition = nothing prepended. (Stdout contract identical to the live economy hook, `02_hook_mechanism.md §3`.)

---

## 3. Why these two (and why VARIANT 1 is dropped)

Selection objective (from the brief): the two variants **most likely to improve decomposition + delegation
appropriateness at equal-or-lower ceremony.** The two picked maximize that while forming a clean
**shape-contrast** the A/B can actually discriminate: a **one-line template** (A) vs a **numbered
skim-checklist** (B). Both are crisp, low-token, and have strong two-sided gates.

**Why VARIANT A ("terse-template"):**
- It is the **floor** — the smallest non-zero injection. If even this beats control, the feature is cheap to
  ship; if a heavier variant only matches it, ship A. This makes it the indispensable lower-bound arm.
- Its `<subtask> -- ~<est> tok -- delegate? Y/N -- why` **template forces the load-bearing measurable
  artifact** (decomposition + per-subtask estimate + explicit decision) directly into the output, where the
  benchmark scores decomposition quality and mini-plan usefulness. A template is cheaper to comply with than
  prose.
- Two-sided appropriateness guard present: delegate `>K AND independent`; keep `under-K / coupled /
  finalize-git-exact-lookup` INLINE.

**Why VARIANT B ("checklist"):**
- **Skim-first shape** is the lowest-friction way to encode "here is the procedure for a BIG task; if this
  isn't one, drop it" on an always-on injection prepended to every turn — most turns are trivial, and the
  numbered list is read as "big task? no -> done" fast. Its **leading** escape hatch ("one-liners/chat ->
  skip, no plan") is the strongest anti-ceremony placement of the three.
- The `(4) ... AND that is independent` clause is the sharpest **over-delegation guard** (prevents handing a
  large-but-coupled slice to a worker, the most common appropriateness error), and the explicit keep-inline
  list guards under-delegation.
- The **`(6) INTEGRATE` step** (review each worker's result, then assemble + verify) is unique to B and
  nudges toward a verified assembled solution -> a plausible edge on solution/patch quality. This is the
  axis on which B can beat the floor A.

**Why DROP VARIANT 1 ("heuristic-rich") from the A/B:**
1. **Most tokens for the least-crisp decision** (118 words of prose vs 107/113 of structured text).
2. **It deliberately softens the gate** ("K is a guideline, not a hard cliff -- near it, let independence and
   parallel gain decide"). The benchmark's *primary* metric is delegation **appropriateness** = a crisp
   delegate/inline verdict; a soft gate blurs exactly that signal. For an A/B that must discriminate, the
   crisp gate (A and B) is the better instrument; V1's softening is a confound, not a feature, here.
3. **No unique load-bearing content is lost:** its two distinctive clauses
   (best-model-when-in-doubt, fresh-worker-per-slice) are **already folded into A and B** (see §1 note), so
   dropping V1 costs the benchmark nothing the chosen pair doesn't already test.

(If the orchestrator later wants a third arm, V1 is the natural "does softer/richer prose change boundary
behavior" probe — but it is not among the top-2 for *this* A/B.)

---

## 4. The single K to A/B = **20000** (a slice argues against codex's 26000)

The brief says "default 26000 unless a slice argues otherwise." **A slice argues otherwise — and so do all
three designs.** The decisive, convergent evidence:

- **Claude's own standing rule sets the gate at ~20k.** `delegate-independent-tasks.md` fires its "Size"
  trigger when a task "likely exceeds **~20,000 tokens** of work" (`optimize-large-plans` triggers at 100k =
  the ceiling, not the per-slice gate). So Claude's native, user-blessed prior is **~20k, below codex's 26k**.
  Aligning K to the rule the agent **already reads from its rule files** means it recognizes its own
  threshold instead of arbitrating a foreign codex constant -> maximal uptake, no contradictory-number
  problem. `01_codex_reference.md §4`, `design_1 §2`, and `design_2 §3` all reach this same conclusion;
  `design_0`, though it ships 26000 for codex-faithfulness, **also predicts K~=20000 to win for Claude** and
  says to report 20000 if the sweep ties.
- **Zero appropriateness cost on the anchor mix.** From `03_donut_tasks.md` the 5 tasks are **bimodal**:
  inline cluster T4 (6k) / T5 (8k); delegate cluster T2 (40k) / T3 (48k) / T1 (65k). The 8k->40k valley is a
  5x gap, so **every K in (8000, 40000) yields the identical correct verdict vector** (T1/T2/T3 delegate,
  T4/T5 inline). 20000 and 26000 BOTH score perfectly here -> picking the Claude-native value has no downside
  on these tasks and a real consistency upside.
- **20000 is valley-centered -> maximal robustness.** It sits in the middle of the 8k->40k valley: 12k of
  headroom below the smallest delegate-task and 12k above the largest inline-task. That symmetric margin
  tolerates noisy self-estimates: T5 drifting +50% (8k->12k) still stays inline; T2 drifting -50%
  (40k->20k) still lands at the boundary, not below it.

**=> Use K = 20000 for the single A/B value, in BOTH variants.**

**Keep K runtime-swappable (state-file field, symmetric with codex's `_with_k(k)`).** Both bodies above hold
the literal `K=20000`/`>= K=20000` produced by substituting a `"k"` field; the candidate hook should
`format()` the number in (not hardcode it). This lets the **broader sweep `K in {15000, 20000, 26000,
35000}`** run later with one JSON edit and no code change, AND lets the recommended K be retuned after the
benchmark for free.

> **Caveat to pass to the benchmark harness (from all three designs):** because the 5 anchor tasks are
> bimodal, the K-sweep **cannot discriminate K within (8k, 40k) on these 5 tasks alone** — they tie. If the
> study wants to *rank* K (not just confirm 20000 reproduces correct verdicts), it must add **mid-size
> boundary probes (~12k coupled, ~18k independent-modest, ~28k two-coupled-halves)** that straddle the
> candidate Ks, and grade appropriateness on a graded rubric (verdict + granularity + target), per
> `design_0 §3`, `design_1 §4`, `design_2 §5`. For the headline WITH-vs-CONTROL A/B at a fixed K, **20000 is
> the value to ship**; the sweep is a secondary, separately-instrumented question.

---

## 5. Handoff to the wiring slice (mechanism, not re-litigated here)

- **Candidate file:** `claude_delegation_hook_2026_06_19/delegation_hook.py` (a copy/extension of
  `prompt_economy_hook.py`; NOT `~/.claude`). Add two constants, e.g. `DELEGATION_TEMPLATE` (VARIANT A body)
  and `DELEGATION_CHECKLIST` (VARIANT B body), each produced by substituting `"k"` (default **20000**) into a
  `{k}` slot.
- **State file:** reuse the JSON-state pattern + a `"k"` field, e.g.
  `{ "status": "active", "variant": "delegation_template" | "delegation_checklist", "k": 20000 }`.
- **Aliases / order:** register `_TOKENS["delegation_template"|"dlt"|"v_a"] = DELEGATION_TEMPLATE` and
  `_TOKENS["delegation_checklist"|"dlc"|"v_b"] = DELEGATION_CHECKLIST`; append both to `_ORDER`; optionally a
  `economy_plus_delegation` preset. Header per §2. Fail-OPEN, exit 0 always, drains+ignores stdin
  (`02_hook_mechanism.md §3`).
- **Registration:** a NEW `UserPromptSubmit` entry in `~/.claude/settings.json`
  (`& py -3.14 '...\delegation_hook.py'`, shell powershell, timeout 8) — added by the ORCHESTRATOR after
  review, never live-edited mid-study.

---

## 6. One-paragraph summary

Benchmark **VARIANT A ("terse-template", the floor — names K, ships the
`<subtask> -- ~<est> tok -- delegate? Y/N -- why` mini-plan template)** against **VARIANT B ("checklist" — a
6-step skim procedure with a leading trivial->skip hatch and a unique INTEGRATE/verify close)**; both at
**K = 20000**, both with the best-model-when-in-doubt and fresh-worker-per-slice clauses folded in. DROP
VARIANT 1 ("heuristic-rich") for the A/B because it costs the most tokens for the least-crisp delegate/inline
decision (its "K is a guideline" softening is a confound for the appropriateness metric) and adds no content
the chosen pair doesn't already carry. K = **20000** (not codex's 26000) because Claude's own
`delegate-independent-tasks` rule sets the gate at ~20k, 20000 is valley-centered on the bimodal DonutGame mix
(perfect, max-margin verdicts on all 5 anchor tasks), and it costs zero appropriateness vs 26000 while gaining
self-consistency with the rule the agent already reads. K stays a runtime state-file field so the
{15000,20000,26000,35000} sweep runs later with zero code change.
