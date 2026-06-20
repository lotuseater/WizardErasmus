# Delegation-Injection VARIANT 2 — "Checklist" (imperative, skim-optimized)
# Slice C — 2026-06-19

Source inputs: `01_codex_reference.md`, `02_hook_mechanism.md`,
`codex-rs/agent-policy/src/plan_prompt.rs` (read-only), `03_donut_tasks.md`.

---

## 1. Framing & design intent

VARIANT 2 is the **checklist** variant: a six-step imperative checklist
(decompose / estimate / plan / delegate>K / coordinate / integrate) optimized for
**skimming**, with an explicit "trivial turn → skip" escape hatch as the first clause so
it adds **zero ceremony** to one-liners.

Where a prose variant (VARIANT 1) reads as flowing guidance the agent must parse, the
checklist reads as a **scannable procedure**: each verb is a step the agent either does or
visibly skips. This matters for an always-on `UserPromptSubmit` injection, which is
prepended to *every* turn — most turns are trivial, so the dominant requirement is that the
agent can glance at it, see "trivial → ignore," and move on. The imperative-list shape is
the lowest-friction way to encode "here is the procedure for a BIG task; if this isn't one,
drop it." It mirrors the existing hook's house style (`- ` bullets, one self-contained line)
but adds internal `→`-delimited micro-steps so the procedure is legible at a glance without
inflating the word count.

It distills the **portable** essence of codex's two role-specific hints
(`DEFAULT_PLAN_TOKEN_ECONOMY_PROMPT_TEXT` + the root-overseer mandatory-delegation-line)
into ONE root-coordinator line — the agent receiving the user prompt IS the root — and drops
all codex-only machinery (PowerShell exec sessions, `first_moves_predict`, `list_agents`,
the integer ROI rubric, the 5-min poll cadence), exactly per the KEEP/DROP table in
`01_codex_reference.md §4`.

---

## 2. EXACT injection text (ready to emit from the hook)

The hook emits the shared `HEADER` line (unchanged, from `prompt_economy_hook.py`) followed
by this single bullet. **Bullet body = 104 words** (well under the 120-word cap).

```
- Delegation checklist (big tasks only; one-liners/chat → skip, no plan): (1) DECOMPOSE the task into subtasks; (2) ESTIMATE each subtask's token cost in one line; (3) PLAN — a 3-6 step mini-plan stating, per subtask, delegate-or-inline + why; (4) DELEGATE>K — hand any subtask whose estimate ≥ K=20000 tokens AND that is independent to a FRESH subagent; keep smaller/tightly-coupled ones and all git/finalize/exact-lookup steps inline; (5) COORDINATE — stay a lean planner/reviewer, don't do a worker's heavy reading in root, one fresh worker per unrelated slice; (6) INTEGRATE — review each worker's result, then assemble + verify.
```

### Verbatim Python constant (drop-in for the candidate hook file)

Mirrors the formatting of `BATCH_PROGRAMMING` / `TOKEN_ECONOMY` exactly (parenthesized
implicit-concatenated string literals; `K` left as a substitutable field):

```python
DELEGATION_CHECKLIST = (
    "- Delegation checklist (big tasks only; one-liners/chat -> skip, no plan): "
    "(1) DECOMPOSE the task into subtasks; "
    "(2) ESTIMATE each subtask's token cost in one line; "
    "(3) PLAN -- a 3-6 step mini-plan stating, per subtask, delegate-or-inline + why; "
    "(4) DELEGATE>K -- hand any subtask whose estimate >= K={k} tokens AND that is "
    "independent to a FRESH subagent; keep smaller/tightly-coupled ones and all "
    "git/finalize/exact-lookup steps inline; "
    "(5) COORDINATE -- stay a lean planner/reviewer, don't do a worker's heavy reading "
    "in root, one fresh worker per unrelated slice; "
    "(6) INTEGRATE -- review each worker's result, then assemble + verify."
).replace("{k}", str(DELEGATION_K))   # DELEGATION_K read from state, default 20000
```

> Notes for the implementer (matches `02_hook_mechanism.md §9`):
> - The `-> / >=` ASCII forms are the safe payload for the source constant; the rendered
>   one-turn text above uses the prettier `→ / ≥` glyphs. Either is fine — Claude reads both;
>   prefer ASCII in the `.py` to avoid any console-encoding surprise under the PowerShell
>   launcher (`& py -3.14 …`).
> - `K` is NOT hardcoded into the literal — it is a `{k}` field substituted from the state
>   file (`"k": 20000`), symmetric with codex's `_with_k(k)` generators. Default 20000.
> - Register as `_TOKENS["delegation"|"delegate"|"checklist"|"dlc"] = DELEGATION_CHECKLIST`
>   and append to `_ORDER`; add to an `"all"`/`"full"` preset and an optional
>   `economy_plus_delegation = [BATCH_PROGRAMMING, TOKEN_ECONOMY, DELEGATION_CHECKLIST]`.
>   Select live via `{"status":"active","variant":"delegation","k":20000}` — zero restart.

---

## 3. K value(s) this variant should use

**Recommended default K = 20000.** Rationale specific to VARIANT 2 and to Claude:

- **Match Claude's native gate, not codex's.** Claude's own `delegate-independent-tasks`
  rule already fires its "size" trigger at **~20,000 tokens** ("likely exceeds ~20,000
  tokens of work → delegate"). A checklist variant's job is to make an *existing* instinct
  procedural and consistent, not to introduce a foreign threshold. Aligning K to the rule
  the agent already internalizes minimizes contradiction and maximizes uptake — the agent
  reads `K=20000` and recognizes its own rule rather than arbitrating against codex's 26000.
- **codex's 26000 is a codex artifact.** It coincides with codex's older hard-coded
  `25000` ROI-gate; there is no evidence 26000 transfers to Claude, whose ecosystem brackets
  the gate at 20k (size) below and 100k (`optimize-large-plans`) above. 20k is the
  lower, Claude-native anchor.
- **The DonutGame task mix is bimodal with a wide valley, so 20000 separates cleanly.**
  From `03_donut_tasks.md`: inline cluster = T4 (6k), T5 (8k); delegate cluster = T2 (40k),
  T3 (48k), T1 (65k). The gap between the largest-inline (8k) and smallest-delegate (40k) is
  a 5× valley. **K=20000 sits in the middle of that valley** → it classifies all five tasks
  correctly with the widest two-sided margin (12k of headroom below the smallest delegate,
  12k above the largest inline). That symmetric margin is exactly what makes the gate robust
  to noisy self-estimates: a worker whose estimate of T5 drifts +50% (8k→12k) still stays
  inline, and one whose estimate of T2 drifts −50% (40k→20k) still lands at the boundary, not
  below it.

So the variant ships with `K=20000` as the default field value; the K-sweep below confirms
whether a different value separates the realistic task distribution any better.

---

## 4. Why it improves decomposition/delegation WITHOUT adding ceremony to trivial turns

**Improves the substantive behavior:**
1. **Decomposition becomes a named first step, not an afterthought.** Step (1) `DECOMPOSE`
   forces the split before any work; the benchmark scores decomposition quality, and an
   imperative "do this first" verb reliably triggers it on big tasks.
2. **The estimate is mandatory and one-line.** Step (2) makes the per-subtask token estimate
   a required, *cheap* artifact — the load-bearing measurable behavior from codex's canonical
   text — without inviting an essay.
3. **The delegate decision is a hard, two-sided gate.** Step (4) encodes BOTH directions the
   benchmark scores for *appropriateness*: delegate big **independent** subtasks (≥K), and
   explicitly **keep** small/tightly-coupled/finalization/exact-lookup work inline. The
   `AND that is independent` clause is what prevents over-delegating a large-but-coupled slice
   (the most common appropriateness error), and the explicit keep-inline list (mirroring
   codex's keep-local list, condensed) prevents under-keeping.
4. **Root-as-coordinator is operationalized.** Steps (5)/(6) turn "stay lean" into concrete
   don'ts ("don't do a worker's heavy reading in root", "one fresh worker per unrelated
   slice") + an integrate-and-verify close, mirroring codex's "keep yourself primarily as
   planner, coordinator, and reviewer."

**Adds no ceremony to trivial turns:**
- The **first clause is the escape hatch**: `(big tasks only; one-liners/chat → skip, no
  plan)`. Before the agent reads a single step it has already been told the entire procedure
  is conditional and that trivial turns produce **no plan at all**. This is the same
  "SKIP the overhead on trivial or conversational turns" contract the existing `HEADER`
  carries — restated inside the bullet so it binds even if the header is skimmed.
- **Format is skim-first.** A numbered imperative list is read as "is this a big task? no →
  done" in a fraction of the cognitive cost of parsing a prose paragraph. The checklist shape
  is *itself* the ceremony-reduction mechanism: ceremony comes from forcing structure where
  none is needed; the explicit "skip" branch removes the structure for the cases that don't
  need it.
- **No rubric, no cadence, no tooling.** By dropping codex's integer ROI rubric and 5-min
  poll cadence, the variant stays ~100 words — short enough that even when it *does* apply,
  the overhead is one mini-plan, not a bureaucratic checklist of scores.

**Net:** the variant raises decomposition/estimate/appropriateness on the three big tasks
(T1/T2/T3) while collapsing to a no-op on the two trivial ones (T4/T5) and on the
overwhelmingly common one-line/chat turn — which is precisely the A/B contrast the benchmark
measures.

---

## 5. Proposed K-sweep values to test

Test the recommended default plus brackets on both sides of Claude's native gate and codex's
default, against the DonutGame task mix. Each task is scored for whether the variant's
delegate verdict at that K matches the ground-truth `Should delegate` label.

| K to test | Position / why test it | Predicted DonutGame verdicts (T1 65k, T2 40k, T3 48k / T4 6k, T5 8k) | Misclassifications |
|-----------|------------------------|----------------------------------------------------------------------|--------------------|
| **15000** | Below Claude's ~20k size rule — aggressive (more delegation). | T1/T2/T3 = delegate; T4/T5 = inline | **0** |
| **20000** | **RECOMMENDED** — Claude's native `delegate-independent-tasks` size trigger; centre of the 8k→40k valley. | T1/T2/T3 = delegate; T4/T5 = inline | **0** |
| **26000** | codex's `DEFAULT_PLAN_TOKEN_ECONOMY_DELEGATION_K` — the literal value being ported; tests whether codex's number transfers. | T1/T2/T3 = delegate; T4/T5 = inline | **0** |
| **40000** | Conservative high gate (≈ codex's 25k ROI rubric scaled up) — tests the boundary case. | T2 = **BOUNDARY** (est 40k == K, may flip to inline); T1/T3 delegate; T4/T5 inline | **0–1** (T2 brittle) |

### What the sweep is actually discriminating

All of {15000, 20000, 26000} classify the five DonutGame tasks identically (0 errors) because
the task mix has a wide 8k→40k valley — so DonutGame **alone cannot rank them**. The sweep's
real job is to surface behavior on tasks that land *in* the valley and at the margins:

- **15000 vs 20000 vs 26000 — over- vs under-delegation pressure.** On a realistic stream of
  *medium* tasks (a 15k–30k two-file change with a spec), the three diverge: K=15000 will
  delegate some borderline-coupled medium work that a coordinator should keep inline
  (over-delegation → wasted coordination + the appropriateness penalty for spawning on
  coupled work); K=26000 will keep inline some genuinely-independent ~22k work that *should*
  have been split (under-delegation → root context bloat). **K=20000 is the predicted argmax**
  because it is the centre of the realistic medium-task band and matches the rule the agent
  already follows, so its boundary calls are the most self-consistent.
- **40000 is the brittleness probe.** It sits exactly on T2's estimate, so a small downward
  drift in the agent's self-estimate flips T2 to inline — demonstrating that a high gate is
  fragile near common task sizes and over-suppresses delegation. Include it precisely to show
  the cost of going too high, not because it is expected to win.

### Recommendation

**Ship K = 20000 as the default.** Report the full sweep, but unless the benchmark surfaces a
medium-task regime where 15000 or 26000 demonstrably separates appropriateness better,
20000 is the Claude-native, valley-centred, two-sided-margin-maximizing choice — the value at
which the agent recognizes its own `delegate-independent-tasks` rule rather than arbitrating a
foreign codex constant. Treat the value as a state-file field (`"k"`), so the recommended K
can be retuned after the benchmark with zero code change, symmetric with codex's `_with_k(k)`.

---

## 6. One-line summary

VARIANT 2 = a 6-step skim-optimized checklist
(DECOMPOSE→ESTIMATE→PLAN→DELEGATE>K→COORDINATE→INTEGRATE) with a leading "trivial → skip, no
plan" escape hatch; ships `K=20000` (Claude's native size gate, centre of the DonutGame
8k→40k valley) as a runtime-swappable state field; K-sweep {15000, 20000, 26000, 40000} with
20000 the predicted argmax and 40000 the brittleness probe.
