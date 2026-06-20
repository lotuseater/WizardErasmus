# Design 1 — Delegation-Injection VARIANT 1 ("heuristic-rich") — Slice C-design-1
Generated: 2026-06-19. Output dir: `C:/Users/Oleh/Documents/GitHub/Wizard_Erasmus/data/claude_delegation_hook_2026_06_19`
Grounded on: `01_codex_reference.md`, `02_hook_mechanism.md`, `plan_prompt.rs` (read-only), `03_donut_tasks.md`.

This is the FIRST of several candidate delegation-injection variants. Variant 1 is the **heuristic-rich**
framing: a fuller single paragraph that carries the load-bearing behaviors codex's prompt encodes
(decompose → mini-plan with per-subtask token estimates → fresh-worker-per-slice → best-model-when-in-doubt),
but treats **K as a guideline, not a hard cliff**, and explicitly tells the agent to skip the ceremony on
trivial turns. It is the "does the richer wording earn its tokens" arm of the benchmark (contrast: a future
leaner variant, and a future +ROI-rubric variant).

---

## 1. EXACT injection text (ready to emit from the hook)

This is the literal string the hook prints (one bullet, prepended verbatim to the turn). The header line
(`[delegation-economy: …]` — shared across variants, see §6) is emitted separately, exactly as
`prompt_economy_hook.py` emits its `HEADER`.

> - Task-delegation planning: for any non-trivial task, first decompose it into subtasks and write a
> short mini-plan with a one-line token-cost estimate per subtask. Delegate a subtask to a FRESH
> subagent when its estimate is roughly K+ tokens AND it is independent enough that coordination pays
> off; keep small, tightly-coupled, exact-lookup, or finalization/commit work inline. K≈20000 is a
> guideline, not a hard cliff — near it, let independence and parallel gain decide. When unsure a
> cheaper model matches the quality, give the worker your own best model and effort, and spawn a fresh
> worker per unrelated slice. Stay primarily a planner/coordinator/reviewer; don't do heavy reading or
> implementation in the root that a worker could own. Skip all of this on trivial or conversational turns.

**Word count: 118 words** (≤ 120 constraint satisfied). Plain text, no envelope, ASCII-safe (the hook is a
`UserPromptSubmit` command that writes stdout → prepended verbatim; exit 0 always; fail-OPEN).

### Why this exact wording (clause-by-clause → benchmark dimension it targets)
| Clause | Codex source it distills | Benchmark dimension scored |
|---|---|---|
| "decompose it into subtasks" | opening sentence of `DEFAULT_PLAN_TOKEN_ECONOMY_PROMPT_TEXT` | **decomposition quality** |
| "short mini-plan with a one-line token-cost estimate per subtask" | "make a mini-plan, and estimate the token cost of each subtask" | **mini-plan usefulness** (the measurable artifact) |
| "Delegate … when its estimate is roughly K+ tokens AND it is independent enough that coordination pays off" | "Delegate a subtask only when expected cost is at least [K] tokens and delegation has positive ROI after coordination overhead" | **delegation appropriateness (over-delegation guard)** |
| "keep small, tightly-coupled, exact-lookup, or finalization/commit work inline" | root-hint keep-local list (exact lookups, git commit/push, critical-path) | **delegation appropriateness (under-delegation / wrong-target guard)** |
| "K≈20000 is a guideline, not a hard cliff — near it, let independence and parallel gain decide" | (Variant-1-specific softening; codex ships a hard `>= [K]` gate) | margin behavior on mid-size tasks |
| "When unsure a cheaper model matches the quality, give the worker your own best model and effort" | "prefer the highest-capability/best model and highest reasoning effort whenever you are not sure a cheaper worker can do the task with the same quality" | matches Claude's `delegate-best-model-when-in-doubt` rule |
| "spawn a fresh worker per unrelated slice" | "For large subtasks unrelated to a previous worker's context, prefer spawning a fresh worker" | matches Claude's `delegate-independent-tasks` (fresh-per-slice) |
| "Stay primarily a planner/coordinator/reviewer; don't do heavy reading or implementation in the root" | "Keep yourself primarily as planner, coordinator, and reviewer" + root-overseer hint | **solution quality** (lean root) |
| "Skip all of this on trivial or conversational turns" | (Claude-specific; mirrors `prompt_economy_hook.py` HEADER's "SKIP the overhead on trivial turns") | **no-ceremony-on-trivial guard** (the explicit anti-tax) |

### What was deliberately DROPPED vs codex (and why it stays out of Variant 1)
- The full integer ROI rubric (`new_agent_cost=3, reuse_cost=1, parallel_gain=0-3 … net >= 2`) — too many
  tokens for an always-on injection; Variant 1 condenses it to the single phrase "independent enough that
  coordination pays off / parallel gain". (A SEPARATE future variant adds the one-line `net>=2` heuristic to
  test whether the rubric earns its tokens on Claude — that is NOT this variant's job.)
- Codex-exec machinery: `Start-Process powershell`, `.codex/workflow/agents/*.prompt.md`,
  `first_moves_predict`, `repo_context_scout`, `list_agents`, loop-mode `loop_followup_gain`,
  "sleep ~5 min between checks". None have a Claude analog in the no-spawn benchmark; pure noise here.
- The literal symbolic `[K]` placeholder + a separate `K = 26000` trailer (codex's two-part shape). Variant 1
  inlines a single concrete number ("K≈20000") because the Claude hook has no `_with_k` formatter chain — the
  number is set by the hook's `k` state field (§6), not by prose substitution.

---

## 2. K value(s) Variant 1 should use

**Recommended K for Variant 1 = 20000** (emitted as "K≈20000" in the text; backed by the hook's `k` state
field defaulting to `20000`).

Reasoning — Claude's own ecosystem already encodes a delegation gate; carry it rather than import codex's:
- `delegate-independent-tasks.md` (global rule): the **"Size" trigger fires when a task "likely exceeds
  ~20,000 tokens of work"** → that is Claude's native, user-blessed delegation threshold.
- `optimize-large-plans-mathematically.md`: the heavyweight optimization gate triggers at **100000** — far
  above per-subtask delegation, so it is the ceiling, not the per-slice gate.
- Codex ships **K=26000** (≈ its older 25000 ROI-gate number). That is a reasonable but codex-specific value;
  Claude's analog rule says ~20k, so 20000 is the higher-prior choice for a CLAUDE injection and keeps the
  injection consistent with what the agent already reads from its rule files (no contradictory numbers).

Variant 1 frames K as a **guideline** ("not a hard cliff"), so the exact number matters less for behavior
than for anchoring; 20000 anchors to Claude's own rule. The benchmark then confirms or moves it via the sweep.

---

## 3. Proposed K-sweep values to test

**Sweep: K ∈ {15000, 20000, 26000, 35000}.**

| K | Meaning / why included |
|---|---|
| **15000** | BELOW Claude's ~20k rule — an "eager-delegate" gate. Probes whether a lower bar causes over-delegation of mid-size (~15–18k) coupled tasks. |
| **20000** | AT Claude's `delegate-independent-tasks` "Size" trigger — the recommended/native gate (Variant-1 default). |
| **26000** | AT codex's shipped default `DEFAULT_PLAN_TOKEN_ECONOMY_DELEGATION_K` — the cross-tool baseline / parity check. |
| **35000** | A conservative "keep-more-inline" gate — probes whether a higher bar starts wrongly keeping genuinely-delegable ~40k tasks (T2) inline. |

Recommend the K that **maximizes delegation appropriateness** = correctly delegates big independent subtasks
(T1 65k, T3 48k, T2 40k) while keeping small/coupled ones inline (T4 6k, T5 8k), with the best margin on
boundary cases — NOT the one that merely scores highest on the 5 anchor tasks (they don't discriminate; see §4).

---

## 4. CRITICAL measurement caveat (must be honored by the benchmark harness)

The 5 anchor DonutGame tasks have a **wide bimodal size gap**: inline cluster = 6k–8k, delegate cluster =
40k–65k. **Every candidate K in the open interval (8000, 40000) classifies all 5 tasks identically** — so
K=15000, 20000, 26000 are *indistinguishable* on accuracy over these 5 tasks alone, and K=35000 differs only
by whether it (wrongly) keeps the 40k T2 inline.

Implication for the sweep to be meaningful:
1. **Add 2–3 MID-SIZE boundary probes (~12k, ~18k, ~28k)** straddling the candidate Ks — e.g. a ~12k coupled
   single-file refactor (should stay inline at every K), a ~18k task that is independent-but-modest (the
   genuine 15k-vs-20k discriminator), and a ~28k task split into two ~14k coupled halves (probes whether the
   agent delegates the *whole* coupled region as one ≥K unit vs wrongly fragmenting it). Without these, the
   sweep cannot separate the candidate Ks.
2. Score **delegation appropriateness on a graded rubric**, not pass/fail: reward (a) correct
   delegate/inline verdict, (b) correct *granularity* (don't split a coupled region across workers), (c)
   correct *target* (delegate the big independent slice, keep finalization/exact-lookup inline), and
   penalize over-delegation of trivial work AND under-delegation of big independent work symmetrically.
3. Because Variant 1 says "guideline, not a hard cliff," expect its boundary behavior to depend on
   *independence/parallel gain* more than on K's exact value — that is the intended difference from a
   hard-gate variant and should be visible precisely on the ~18k probe.

---

## 5. Rationale — why Variant 1 improves decomposition/delegation WITHOUT taxing trivial turns

**Improves the right behaviors.** The injection names the three measured artifacts in order
(decompose → mini-plan-with-estimates → delegate-over-K), so the agent produces a *structured* plan with
explicit per-subtask cost numbers and an explicit delegate/inline decision line — exactly the three things the
benchmark scores. The two-sided phrasing ("delegate big independent … keep small/coupled/finalization inline")
guards BOTH failure directions, which matters because an injection that only says "delegate more" reliably
causes over-delegation of trivial work (the costly, visible mistake). The best-model-when-in-doubt and
fresh-worker-per-slice clauses align the wording with Claude's own standing rules
(`delegate-best-model-when-in-doubt`, `delegate-independent-tasks`), so the nudge reinforces rather than
contradicts what the agent already believes.

**Does NOT add ceremony to trivial turns.** Three structural safeguards:
1. The text is *conditional* throughout — "for any **non-trivial** task" gates the whole behavior, and the
   final clause "**Skip all of this on trivial or conversational turns**" is an explicit release valve,
   mirroring the proven `prompt_economy_hook.py` HEADER discipline ("Apply to substantive work; SKIP the
   overhead on trivial turns") that the 2026-06-18 blind benchmarks validated as quality-neutral.
2. K as a *guideline* means a small task trivially fails the gate and is kept inline with zero added
   process — the agent isn't pushed to write a mini-plan for a one-line edit.
3. It is **one bullet** (118 words), runtime-toggleable, and additive to the existing economy hook — so it
   can be A/B'd and disabled instantly if the benchmark shows ceremony creep on small turns. Variant 1
   intentionally errs slightly toward richness (it's the "heuristic-rich" arm); if the benchmark shows the
   richness costs quality on small tasks, the leaner sibling variant is the fallback.

**Honest expected trade-off (from the prior economy-injection evidence).** Across the 2026-06-18 benchmarks,
injections bought *efficiency/structure at roughly equal quality*, and a richer paragraph helped on elaborate
work but risked mild overhead on small/creative turns. So the realistic prediction for Variant 1: a clear win
on the big delegate-tasks (T1/T2/T3 — better decomposition, correct delegation, leaner root) and **neutral**
on the inline tasks (T4/T5) provided the "skip on trivial" clause holds. The sweep + mid-size probes are what
turn that prediction into a recommendation.

---

## 6. Delivery shape (CANDIDATE file under the output dir — NOT hot-swapped into ~/.claude)

Variant 1 ships as one named variant inside a candidate hook copy, identical in mechanism to
`prompt_economy_hook.py` so the orchestrator can wire it by review + a one-line settings edit:

- **File:** `claude_delegation_hook_2026_06_19/delegation_hook.py` (a copy/extension of the economy hook;
  authored by a later slice — this design only specifies the Variant-1 constant + K).
- **Constant name:** `DELEGATION_HEURISTIC_RICH` (the §1 string), aliased in `_TOKENS` as
  `"delegation" | "delegate" | "dl" | "heuristic_rich" | "v1"`, appended to `_ORDER`.
- **State file:** reuse the same JSON-state pattern. Add a `k` field so K is set WITHOUT editing prose
  (symmetric with codex's `_with_k(k)` generators): `{ "status": "active", "variant": "delegation", "k": 20000 }`.
  The hook substitutes `{k}` into the "K≈{k}" slot at emit time (so the sweep flips one number, no code change).
- **Header (shared across delegation variants):**
  `[delegation-economy: decompose -> mini-plan with per-subtask token estimates -> delegate big independent subtasks (>=K) to fresh workers, stay a lean coordinator. Apply to substantive work; SKIP on trivial turns.]`
- **Registration:** a NEW `UserPromptSubmit` entry in `~/.claude/settings.json`
  (`& py -3.14 '…\delegation_hook.py'`, shell powershell, timeout 8) — added by the ORCHESTRATOR after
  review, never live-edited during the study. Fail-OPEN, exit 0 always, drains+ignores stdin.

---

## 7. Summary (one paragraph)

Variant 1 ("heuristic-rich") is a single 118-word `UserPromptSubmit` bullet that distills codex's
`DEFAULT_PLAN_TOKEN_ECONOMY_PROMPT_TEXT` into Claude-native form: decompose → mini-plan with per-subtask token
estimates → delegate roughly-K+-token *independent* subtasks to FRESH workers (best-model-when-in-doubt),
keep small/coupled/finalization/exact-lookup work inline, stay a lean planner/coordinator/reviewer, and
**skip the whole thing on trivial turns**. It treats **K≈20000** as a guideline (Claude's own
`delegate-independent-tasks` "Size" trigger, not codex's 26000) and is delivered as a runtime-toggleable
candidate variant with a `k` state field. The proposed sweep is **K ∈ {15000, 20000, 26000, 35000}**, but
because the 5 anchor DonutGame tasks are bimodal (6–8k vs 40–65k) and any K in (8k,40k) classifies them
identically, the benchmark MUST add ~12k/18k/28k mid-size probes and grade delegation appropriateness on
verdict + granularity + target to make the sweep discriminating; recommend the K that best separates "delegate
big independent" from "keep small/coupled inline" with the widest boundary margin.
