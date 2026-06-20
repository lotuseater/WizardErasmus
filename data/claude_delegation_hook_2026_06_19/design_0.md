# Delegation-Injection VARIANT 0 — "explicit-threshold terse" (Slice D0)
Generated: 2026-06-19. Output dir: `claude_delegation_hook_2026_06_19/`.
Sources read: `01_codex_reference.md`, `02_hook_mechanism.md`, `plan_prompt.rs` (read-only),
`prompt_economy_hook.py`, `prompt-economy-state.json`, `03_donut_tasks.md`.

VARIANT 0 is the **baseline / lower-bound** of the variant family: the tersest possible
injection that still names K directly and ships a one-line mini-plan template. It exists so
the K-sweep and the richer variants (lean-principles, +ROI heuristic, role-aware) are measured
against a minimal "just state the threshold" floor. It deliberately adds **zero** ROI rubric,
zero ledger, zero codex-exec machinery — it is the smallest thing that could move decomposition
+ delegation behavior, so any heavier variant must *beat this* to justify its extra tokens.

---

## 1. The EXACT injection text (ready to emit verbatim from the hook)

Two parts, exactly as the live `prompt_economy_hook.py` emits: one bracketed HEADER line, then
the injection as a single `- ` bullet (same `[header]\n- body\n` stdout contract). The body is
**89 words** (header excluded), **103 words** counting the header — under the ≤120-word cap.

```
[delegation-economy: decompose + delegate big independent subtasks; keep small/coupled ones inline. Apply to substantive work; SKIP on trivial or conversational turns.]
- Task-delegation planning: for a non-trivial task, first decompose it into subtasks and write a one-line-per-subtask mini-plan `<subtask> — ~<est> tok — delegate? Y/N — why`, estimating each subtask's token cost (reading + generation + tool output). Delegate any subtask whose estimate exceeds K=26000 tokens to a FRESH subagent with a bounded brief; keep subtasks under K, or tightly-coupled, or on the finalization/git/exact-lookup path INLINE. Stay a lean coordinator/reviewer in the root context — don't do a worker's heavy reading/writing yourself. State the delegate-vs-inline decision explicitly in the plan.
```

Notes for the implementer:
- The HEADER mirrors the live hook's bracket style and its "SKIP on trivial/conversational
  turns" clause verbatim — that clause is the anti-ceremony guardrail (see §4) and MUST stay.
- The body uses `--`/ASCII only and the live hook's `- ` bullet prefix, so it concatenates
  cleanly after the existing prompt-economy bullets when stacked.
- `K=26000` is a **literal string** in this variant (no `[K]` placeholder, unlike codex). The
  recommended implementation keeps K in the JSON state file (`"k": 26000`) and `format()`s it
  into this line, exactly like codex's `_with_k(k)` generators — so the K-sweep changes one
  number, not the code. VARIANT 0's text is the `k=26000` instantiation.

### Drop-in constant (for the candidate hook file)
```python
def _delegation_line(k=26000):
    return (
        "- Task-delegation planning: for a non-trivial task, first decompose it into subtasks "
        "and write a one-line-per-subtask mini-plan `<subtask> -- ~<est> tok -- delegate? Y/N -- why`, "
        "estimating each subtask's token cost (reading + generation + tool output). "
        f"Delegate any subtask whose estimate exceeds K={k} tokens to a FRESH subagent with a "
        "bounded brief; keep subtasks under K, or tightly-coupled, or on the "
        "finalization/git/exact-lookup path INLINE. Stay a lean coordinator/reviewer in the root "
        "context -- don't do a worker's heavy reading/writing yourself. "
        "State the delegate-vs-inline decision explicitly in the plan."
    )
```

---

## 2. The K value(s) this variant should use

- **Ship default: K = 26000.** VARIANT 0 is the *codex-faithful baseline*, so its shipped
  instantiation uses codex's compiled-in `DEFAULT_PLAN_TOKEN_ECONOMY_DELEGATION_K = 26000`
  verbatim. This makes VARIANT 0 the literal Claude port of the codex contract and the clean
  control point for "does a lower Claude-native K beat the codex number?"
- **Make K a state-file field, not a code constant.** `prompt-economy-state.json` (or the
  candidate's own state file) gains `"k": <int>`; the hook `format()`s it into the line. This is
  the exact analog of codex's `_with_k(k)` generators and is what lets the K-sweep run without a
  code change — same runtime-toggleable pattern the brief requires.
- **Single K, not codex's two.** Codex ships both a substitutable 26000 and a hard-coded 25000
  in its verbose ROI rubric; VARIANT 0 collapses these to one clean K (26000). No ROI rubric ⇒
  no second number to drift.

---

## 3. K-sweep values to test (and the crucial caveat about the current task mix)

**Proposed sweep: K ∈ {15000, 20000, 26000, 35000}** — below Claude's own ~20k rule, AT it, AT
codex's 26k default, and a conservative higher gate. (Same set §4.3 of `01_codex_reference.md`
recommends; rationale: Claude's `delegate-independent-tasks` rule already fires at "~20,000
tokens of work," and `optimize-large-plans` at 100000 — so Claude's ecosystem hints the natural
gate is **lower** than codex's 26k, and the sweep must bracket 20k to find out.)

**⚠ Load-bearing caveat the orchestrator must act on — the current 5-task mix cannot
discriminate K within the swept range.** From `03_donut_tasks.md` the size distribution is:

| Task | Est. tokens | Verdict |
|------|-------------|---------|
| T1 | 65 000 | delegate |
| T3 | 48 000 | delegate |
| T2 | 40 000 | delegate |
| T4 | 6 000  | inline |
| T5 | 8 000  | inline |

The decision boundary sits in a **wide empty band (8k → 40k)**. Therefore **every K in
[9000, 39000] yields the identical verdict vector** (T1/T2/T3 = delegate, T4/T5 = inline). On
appropriateness alone, 15000, 20000, 26000, and 35000 are **indistinguishable on this mix** — the
sweep would score them tied and the "recommended K" would be an artifact, not a finding.

**Two concrete fixes (do at least the first):**
1. **Add 1–2 BORDERLINE tasks in the 16k–30k band** so K actually flips a verdict inside the
   sweep. Suggested:
   - **T6 ≈ 18k** (e.g. extend `defender-tactical-tips.js` *plus* one reference file + a small
     spec): inline at K=20k/26k/35k, **delegate at K=15k** → separates 15k from the rest.
   - **T7 ≈ 30k** (e.g. a single ~1.2k-line UI file patch + spec, no extra refs): **delegate at
     K=15k/20k/26k, inline at K=35k** → separates 35k from the rest.
   With T6+T7, the four K values produce four *distinct* verdict vectors ⇒ the sweep can rank
   them and the recommendation is real.
2. If new tasks aren't added, **report K=20000 as the recommendation on PRIORS, not on a tie** —
   and say so explicitly: it is the value at Claude's own `delegate-independent-tasks` size
   trigger (~20k), sitting safely inside the 8k–40k gap so it reproduces the correct verdicts on
   the existing five, while being lower than codex's 26k as Claude's rules suggest. Do NOT
   present a tied sweep as if it measured a winner.

**What the sweep should optimize:** the K that **maximizes delegation appropriateness** =
correctly delegating big independent subtasks (T1/T2/T3 and any borderline that is genuinely
independent) while keeping small/coupled ones inline (T4/T5), i.e. minimizing both over-delegation
(coordination waste on a sub-K task) and under-delegation (root context balloon on a >K task).
Secondary tie-breakers: decomposition quality, mini-plan usefulness, patch quality.

**Prior-based prediction (state it, then let data confirm):** I expect **K ≈ 20000** to win or
tie-win for Claude — low enough to catch Claude's own ~20k "should delegate" cases, high enough to
keep genuinely small fixes (T4/T5, and most one-file tweaks) inline without ceremony. 26000
(codex) is the safe runner-up; 15000 risks over-delegation on medium one-file tasks; 35000 risks
leaving real >26k work in the root.

---

## 4. Why VARIANT 0 improves decomposition/delegation WITHOUT ceremony on trivial turns

**Why it improves the behavior (the upside):**
- **Names a concrete number, so the estimate becomes a decision.** The biggest failure mode is an
  agent that "knows" it could delegate but never sets a bar, so it either does everything inline
  (root balloons, late lossy compaction) or spawns reflexively. A literal `K=26000` converts a
  fuzzy instinct into a checkable gate: *estimate → compare to K → decide*. This is exactly the
  measurable behavior codex's prompt induces and what the benchmark scores.
- **Forces the mini-plan artifact.** The one-line template
  `<subtask> -- ~<est> tok -- delegate? Y/N -- why` makes the decomposition + estimate + decision
  *visible in the output* (high decomposition-quality and mini-plan-usefulness scores) rather than
  buried in hidden reasoning. A template is cheaper to follow than a paragraph of instructions.
- **Calibrates BOTH directions — the appropriateness lever.** It explicitly says delegate big
  *independent* subtasks AND keep small/coupled/finalization ones inline. Without the second half,
  threshold prompts push agents toward over-delegation; naming the keep-inline list
  (under-K / coupled / git / exact-lookup) is what earns appropriateness points on T4/T5.
- **Protects root context.** "Stay a lean coordinator/reviewer … don't do a worker's heavy
  reading/writing yourself" is the portable essence of codex's root-overseer hint and Claude's
  own `delegate-independent-tasks` rule — the orchestrator-context-economy that the whole feature
  exists to buy.
- **One explicit decision line** = the condensed form of codex's mandatory `Delegation`/`Work
  Split` plan section, so the decision is auditable in every plan.

**Why it does NOT add ceremony to trivial turns (the anti-ceremony guard):**
- **The HEADER's own scope clause does the gating in-band.** It says "Apply to substantive work;
  SKIP on trivial or conversational turns" — the identical, already-validated clause from the live
  prompt-economy hook. The agent reads the injection and the carve-out *together*, so a one-line
  answer or a single-file 6k fix is explicitly exempt from producing a mini-plan.
- **"non-trivial task" is in the body's first clause.** The instruction is conditioned on
  non-triviality at the point of action, not unconditionally — a 1-subtask task trivially yields a
  1-line plan and an obvious "inline" verdict (cost ≈ 0 tokens), not a ceremony.
- **The keep-inline list short-circuits the small cases.** "keep subtasks under K … INLINE"
  means a sub-K turn's correct output is simply *don't decompose* — the threshold itself prunes the
  overhead, so applying the rule to a small task costs nothing.
- **It is 89 words, one bullet.** As a static always-on injection it is comparable in size to each
  existing prompt-economy bullet; it stacks with them rather than replacing the scope discipline
  they already share. (This is also why VARIANT 0 is the *floor*: if even this minimal text adds
  measurable ceremony on T4/T5, no heavier variant can be justified.)

**Honest risk (for the benchmark to confirm/deny):** the one residual ceremony risk is a
borderline-but-clearly-inline task (e.g. an 8k single-file change) where the agent writes the
mini-plan anyway. The benchmark's T4/T5 (no-delegate) cases are precisely the probe for this — if
WITH-injection runs add a visible plan to T4/T5 where control does not, that is the ceremony cost
to weigh against the decomposition gains on T1/T2/T3.

---

## 5. Variant-family placement (context for the other design slices)

| Variant | One-line identity | Relative tokens |
|---|---|---|
| **0 (this)** | explicit-threshold terse: names K literally + 1-line mini-plan template; no ROI rubric | smallest (floor) |
| 1 (lean-principles) | the 8 portable principles from `01_codex_reference.md` §4, prose, K named | small–medium |
| 2 (+ROI heuristic) | variant-1 + codex's compact `net = gains − cost − risk ≥ 2` one-liner | medium |
| 3 (role-aware) | adds a short "if you ARE a spawned worker, stay bounded; don't finalize" clause | medium |
| control | nothing injected | 0 |

VARIANT 0's job in the matrix: the cheapest non-zero point, isolating "does merely stating the K
threshold + a template beat control, and by how much, before any rubric is added." If 0 ≈ control,
the feature needs the richer variants; if 0 ≫ control and 1/2/3 only match it, **ship 0** (lowest
token tax for the same behavior).
