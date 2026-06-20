# Codex /delegate-prompt Reference Extraction (Slice C1)

Source (read-only): `C:/Users/Oleh/Documents/GitHub/open_ai/codex/codex-rs/agent-policy/src/plan_prompt.rs`
Extracted: 2026-06-19. Purpose: distill codex's plan-token-economy / delegation prompt into a reusable
spec for a Claude-side `UserPromptSubmit` injection that mirrors `prompt_economy_hook.py`.

---

## 1. The canonical delegation prompt text (EXACT)

This is the atomic, model-agnostic "decompose → mini-plan → estimate → delegate-over-K" instruction.
It is `DEFAULT_PLAN_TOKEN_ECONOMY_PROMPT_TEXT` and is embedded into BOTH the root and the subagent
hints. Quoted verbatim:

> Consider whether the current task can be decomposed into subtasks efficiently. If so, decompose it,
> make a mini-plan, and estimate the token cost of each subtask. Delegate a subtask only when expected
> cost is at least [K] tokens and delegation has positive ROI after coordination overhead. Use the same
> model and reasoning effort as yourself for delegated agents as a floor; prefer the highest-capability/
> best model and highest reasoning effort whenever you are not sure a cheaper worker can do the task
> with the same quality. For large subtasks unrelated to a previous worker's context, prefer spawning a
> fresh worker or clearing the previous worker's context before reuse. Keep yourself primarily as
> planner, coordinator, and reviewer. Prefer bounded sequential delegation when a child may recursively
> subdivide work. Do not check worker sessions too often; sleep roughly 1-5 minutes between useful
> checks while workers are doing useful work. When command output may be long or precision matters,
> write it to a temporary file and inspect targeted slices from that file, because prompt reduction may
> clip inline output.

Note the literal token `[K]` inside the sentence "at least [K] tokens" — it is a **textual placeholder
left as-is** (it is NOT substituted by the formatter). The actual numeric K is appended separately as a
suffix (see §2). So the model sees both the symbolic `[K]` in prose AND a concrete `K = 26000` trailer.

## 2. How K is parameterized

Three distinct mechanisms, all in `plan_prompt.rs`:

| Mechanism | Code | Value / behavior |
|---|---|---|
| Compiled-in default constant | `pub const DEFAULT_PLAN_TOKEN_ECONOMY_DELEGATION_K: usize = 26_000;` | **26000** tokens |
| Test/stability anchor substring | `pub const DEFAULT_PLAN_TOKEN_ECONOMY_DELEGATION_K_PROMPT_TEXT: &str = "K = 26000";` | the literal trailer string tests assert on |
| Runtime override generators | `default_multi_agent_v2_root_usage_hint_text_with_k(k: usize)` and `..._subagent_..._with_k(k)` | accept any `k`, `format!`-substitute `{k}` |
| Thin wrappers | `default_multi_agent_v2_root_usage_hint_text()` / `..._subagent_...()` | call the `_with_k` form with the 26000 default |

How the number reaches the model:
- The body string `DEFAULT_PLAN_TOKEN_ECONOMY_PROMPT_TEXT` keeps the symbolic `[K]`.
- The hint generators **append a trailer** `"{delegation} K = {k}"` (and in the root hint, the body
  also references `Default K={k}` in several ROI sentences via `{k}` substitution).
- So the effective contract the model reads = the prose rule with `[K]` + an explicit `K = 26000`
  (or whatever runtime k) telling it what `[K]` equals.

There are also TWO higher numeric thresholds that appear ONLY in the heavier root/MAIN-agent ROI text
(`MAIN_AGENT_PLAN_DELEGATION_PROMPT` and the root hint), independent of the `{k}` substitution:
- `estimated subtask cost is >= 25000 tokens` (the ROI-rubric spawn gate), and
- `Recursively delegate ... estimated at >= 25000 tokens` (the recursion gate).

i.e. codex actually ships **two near-identical numbers**: the substitutable plan-token K (26000) and a
hard-coded 25000 inside the verbose ROI rubric. For a Claude injection we collapse these to a single
clean K (the 26000 plan-token gate is the canonical one; the 25000 is just the older rubric value).

## 3. Root vs. subagent variants

Codex emits a DIFFERENT, role-specific hint to the planner/root vs. a spawned worker. Both end with the
same `{delegation} K = {k}` trailer, but the surrounding framing differs sharply.

### 3a. ROOT / planner hint — `default_multi_agent_v2_root_usage_hint_text_with_k`
Long (~50 lines). Core obligations imposed on the ROOT:
- **Mandatory delegation-decision line in EVERY plan**: every plan must contain an explicit
  `Agent ROI Estimate` / `Delegation` / `Work Split` section — either the intended split, or an explicit
  "local-only because spawning loses on tokens/latency/review/coupling/simplicity."
- **Root = overseer, not implementer**: "root should coordinate instead of doing implementation/
  testing/verification itself." Reuse/create ≥1 persistent high-capability worker when no suitable one
  is active, no hard keep-local rule applies, and ROI threshold met.
- **An explicit ROI rubric with integer weights** (the spawn calculus):
  `new_agent_cost=3, reuse_cost=1, parallel_gain=0-3, context_gain=0-3, repeat_gain=0-4,
  loop_followup_gain=0-3, risk_penalty=0-3`; `net = parallel + context + repeat + loop_followup − cost
  − risk`; **spawn/reuse only when net ≥ 2** AND the plan-token K gate passes AND bounded contract.
- **Threshold is authoritative**: "If ROI/helper guidance and the plan-token-economy default differ,
  the plan-token threshold is authoritative by default" — don't spawn below K unless the user overrides.
- **Keep-local list** (always inline, never delegate): simple exploration, exact file/symbol lookup,
  first-moves-sufficient routing, git commit/push/tag/rebase/merge, deploy/wrapper promotion, immediate
  critical-path blockers; "Root owns finalization and irreversible repo or system actions."
- **Context contract for every spawned worker**: `CONTEXT_AREA, DO_NOT_INSPECT, SCOUT_EVIDENCE,
  WHY_AGENT/ROI, FIRST_READS, TOOL_HINTS, TOKEN_TIP, VERIFICATION, HANDOFF`.
- **Oversight cadence**: `list_agents` before related follow-ups; sleep ~5 min between checks while
  workers run; read only concise handoffs; compact token-heavy-but-useful helpers; review before
  integrating.
- Codex-specific machinery (NOT portable to Claude): "prefer separate non-interactive Codex exec worker
  sessions in separate PowerShell terminals", `Start-Process powershell`, `.codex/workflow/agents/
  <name>.prompt.md`, `first_moves_predict`, `repo_context_scout`, loop-mode `loop_followup_gain`, etc.

### 3b. SUBAGENT / worker hint — `default_multi_agent_v2_subagent_usage_hint_text_with_k`
Short (~15 lines). Core obligations imposed on a WORKER:
- "You are a bounded worker agent. Stay inside the context contract from the parent. Do not broaden the
  search to the whole repo unless the parent explicitly redirects you."
- Follow the contract fields (`CONTEXT_AREA … VERIFICATION`); ask the parent for precise extra context
  instead of guessing broadly.
- **No finalization**: no git commit/push/tag/rebase/merge, deploy/wrapper promotion unless redirected;
  don't revert others' work; keep edits within assigned ownership.
- Return only what the parent needs; a short summary only when it helps the parent integrate/verify.
- **Recursion**: a worker MAY itself delegate, but only bounded child subtasks ≥ K tokens, same
  model/effort, with the same ownership/verification/handoff discipline (`recursive_roi_gate`).

---

## 4. Distilled spec for a Claude-side injection

The Claude hook (`prompt_economy_hook.py`) injects a SINGLE short block to the agent on every user turn —
it has no notion of "root vs. worker session." So we cannot ship two role-specific hints the way codex
does. Instead we fold the universal, portable essence of BOTH codex variants into one root-coordinator
injection (the agent receiving the user prompt IS the root), and we DROP all the codex-only machinery.

### KEEP (portable, model-agnostic principles)
1. **Decompose** any non-trivial task into subtasks. (The opening sentence of the canonical text.)
2. **Mini-plan + per-subtask token estimate.** Write a short mini-plan; estimate each subtask's token
   cost. This is the load-bearing, measurable behavior.
3. **Delegate-over-K gate.** Delegate a subtask to a FRESH subagent only when its estimated cost ≥ K
   tokens AND delegation has positive ROI after coordination overhead. Below K, or tightly-coupled, or
   on the critical-finalization path → keep inline.
4. **Root stays a lean coordinator.** "Keep yourself primarily as planner, coordinator, and reviewer."
   Don't do heavy implementation/reading in the root context when it can be a worker's slice.
5. **Fresh worker per unrelated slice.** For a large subtask unrelated to a prior worker's context,
   spawn a fresh worker (don't reuse a stale one) — mirrors Claude's `delegate-independent-tasks` rule.
6. **Appropriateness, both directions.** The decision must be calibrated: delegate big INDEPENDENT
   subtasks; KEEP small or tightly-coupled ones (and finalization/git/exact-lookups) inline. This is
   exactly what the benchmark scores as "delegation appropriateness."
7. **Explicit delegation-decision line.** Every plan states what is delegated vs. kept-local and why
   (the root-hint's mandatory `Delegation`/`Work Split` requirement, condensed to one line).
8. **Long output → temp file, targeted slices.** Mirrors Claude's own bank-as-you-go / "don't pull bulk
   data through reasoning" rules (and is already echoed by `token_economy_planning`).

### DROP (codex-only / non-portable)
- Codex-exec PowerShell worker sessions, `Start-Process powershell`, `.codex/workflow/agents/*.prompt.md`,
  `$env:CODEX_WORKER_*` — Claude delegates via the `Agent`/`Task` tool and `Workflow`, not codex exec.
- `first_moves_predict` / `repo_context_scout` / `list_agents` / loop-mode `loop_followup_gain` — codex
  tooling that has no Claude analog in this context.
- The full integer ROI rubric (`new_agent_cost=3 …`). It's a lot of tokens for an always-on injection.
  **Decision for the benchmark:** test a LEAN variant (principles only) AND a variant that adds a
  compact one-line ROI heuristic, to see whether the rubric earns its tokens on Claude.
- The "sleep ~5 min between checks" cadence — relevant only when real persistent workers are running;
  in the no-spawn benchmark it is noise. Keep a trimmed "don't poll workers too often" only in a fuller
  variant.

### K — what to carry, and what to test
- Codex's default is **K = 26000** (≈ the 25000 ROI-gate number). For Claude we should NOT assume 26000
  transfers: Claude's `delegate-independent-tasks` rule already uses a **~20000-token** "size" trigger
  ("likely exceeds ~20,000 tokens of work → delegate"), and its `optimize-large-plans` rule triggers at
  **100000**. So Claude's own ecosystem suggests a LOWER natural gate (~20k) than codex's 26k.
- The benchmark must therefore sweep K. Candidate set to test against DonutGame tasks:
  **K ∈ {15000, 20000, 26000, 35000}** — i.e. below Claude's 20k rule, AT Claude's 20k rule, AT codex's
  26k default, and a conservative higher gate. Recommend the K that best separates "delegate big
  independent subtasks" from "keep small/coupled ones inline" on the task mix (i.e. maximizes delegation
  appropriateness without over- or under-delegating).

### Injection shape (mirror prompt_economy_hook.py exactly)
- A `UserPromptSubmit` hook reading a JSON state file (`status: active|disabled`, plus a `variant` and a
  `k`), printing a `[delegation-economy: …]` HEADER + the selected lines, fail-OPEN, exit 0 always,
  never blocking the prompt. Delivered as a CANDIDATE file under the output dir (NOT hot-swapped into
  `~/.claude`). The variant axis lets us ship multiple wordings (lean / +ROI / role-aware) and the `k`
  axis lets the recommended K be set without code change — symmetric with codex's `_with_k` generators
  and the existing `/action-prompt|/batch-prompt` toggling.

---

## 5. One-paragraph summary

Codex's delegation prompt = "decompose → mini-plan → per-subtask token estimate → delegate only subtasks
≥ K (=26000) tokens with positive ROI, root stays planner/coordinator/reviewer, fresh worker per
unrelated slice, keep finalization/exact-lookups local." It is parameterized by a compile-time
`DEFAULT_PLAN_TOKEN_ECONOMY_DELEGATION_K = 26000` plus `_with_k(k)` runtime generators, and ships two
role variants (verbose root-overseer hint with an integer ROI rubric + mandatory delegation-decision
line; short bounded-worker hint). For Claude we keep the portable principles (1–8 above), drop the
codex-exec/first_moves/loop machinery, fold both roles into one root-coordinator injection, and SWEEP K
∈ {15000, 20000, 26000, 35000} (Claude's own rules hint ~20k is the natural gate, below codex's 26k).
