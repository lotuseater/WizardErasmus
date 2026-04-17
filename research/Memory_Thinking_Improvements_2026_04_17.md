# Memory & Thinking Improvements — Findings (2026-04-17)

## Source material

1. Internal prior work:
   - `research/Memory_Findings.md`
   - `research/Memory_Implementation_Status_2026_04_16.md`
   - `research/Cognos_Deep_Survey_2026_04_16.md`
   - `research/Cognos_Borrow_Candidates_2026_04_16.md`
   - `research/Cache_Chaining_Analysis_2026_04_17.md`
   - `research/Claude_Cache_Audit_2026_04_17.md`
2. Cognos candidates (from `C--Users-Oleh-Documents-GitHub-Cognos` and the
   existing Memory_Findings Borrow audit).
3. Public 2025-2026 research (citations below).

## The one-slide picture

| Layer | What is shipped | What is still missing |
|-------|-----------------|-----------------------|
| Prompt cache (Anthropic) | Already delivers ~96% cache-read share on Wizard_Erasmus sessions | Nothing actionable — vendor-managed |
| Local tool cache | memoization + chain hooks + miss-reason table + session_scope (shipped 2026-04-17) | Real hit rate ~0% on `Read` because slices are independent keys; synthetic test rows pollute stats |
| Memory store (save_memory) | Belief revision, defeaters, epistemic status, per-type decay, score breakdown | Surprise-gated PostToolUse writer never runs (matcher is live, writer is a no-op) |
| Thinking layer | cognitive_pulse, multi_hypothesis, abductive_explain, impasse detection | Non-progress blocker, Beta-binomial belief engine, 2-pass neighbor-support reranking, aspect-verifier chain, A-MEM retroactive linking |

The single highest-value gap is the **non-progress edit loop** — SWE-bench
empirical data puts it at 49-52% of all agent failures. The second is
**surprise-gated episodic writes**, which literally never happen today.
Closing these two accounts for a large share of the plausibly achievable win.

## Findings — organized by evidence tier

### Tier A — evidence-heavy, concrete gap

**A1. Non-progress iteration dominates agent failures.**
Source: arXiv 2509.13941 ("The Landscape of Agentic Failures on SWE-bench").
- 49-52% of 8000+ studied failures are repeated edits to the same file with
  near-identical diffs. The agent sees the same test fail, changes 3-4 lines,
  sees the same test fail again, repeats.
- Wizard already has `detect_impasse` and the impasse-learning SOAR loop — but
  they only fire when the agent calls them. There is no structural block.
- Close the gap with a PreToolUse Edit/Write hook that counts small edits per
  file per session and asks the model to pause (not block) after the third
  such edit. Structural, self-executing; does not rely on the model
  remembering to call `detect_impasse`.

**A2. Surprise-gated episodic writes are absent.**
Source: arXiv 2501.00663 (Titans). Also `research/Memory_Implementation_Status_2026_04_16.md:142-165`.
- The existing PostToolUse matcher for `smart_test` / `smart_build` /
  `error_diagnosis` routes into `episodic_writer` — but that writer is a
  placeholder that never calls `save_memory`.
- Titans showed that indiscriminate writes hurt recall quality more than
  they help. The proper gate: write only when the new event is surprising
  (cosine similarity to the top-1 prior memory < 0.80).
- This single hook closes three gaps at once: (a) the Titans gap, (b) the
  "matcher live, writer missing" gap, (c) the contextual-relation (when/where/
  why) gap highlighted by arXiv 2502.06975.

**A3. Read slices are cached as independent keys.**
Source: `research/Claude_Cache_Audit_2026_04_17.md:258-271`.
- 21 Read entries in production DB → 1 real hit across 7 days.
- Root cause: each `{offset, limit}` pair is a different key, so repeated
  partial reads of the same file never coalesce.
- Fix: cache the full file once; slice in-process to satisfy any subsequent
  `{offset, limit}` read while mtime is unchanged. Size-capped at the
  existing 1 MB Read ceiling.
- Audit explicitly calls this "probably the single biggest local-cache
  design weakness right now."

**A4. Stats pollution by synthetic test rows.**
Source: `research/Claude_Cache_Audit_2026_04_17.md:186-196`.
- The top hit entry in the live cache (`grep foo` in `c:/users/test/project_b`
  with 33 hits) is synthetic. Remove it and the real hit rate for Read is
  1/21; for Bash 0/6; for Glob 0/7.
- Audit's priority-order #1 recommendation: segregate test traffic from
  production stats via a source_trust field.

### Tier B — strong evidence, requires integration work

**B1. Beta-binomial belief tracking (Cognos P1 port).**
- Current `bayesian_confidence` adds evidence in decibels, which is a
  heuristic, not a posterior. Cognos ships a proper Beta(α, β) update rule
  with credible intervals.
- Clean replacement: each outcome bumps α (success) or β (failure); posterior
  mean is α/(α+β); `scipy.stats.beta.interval(0.95, α, β)` yields bounds.
- Keeps the dB compatibility layer as a thin wrapper so existing callers
  don't break.

**B2. Bash cd-wrapper + safe-pipeline normalization.**
- Source: `research/Claude_Cache_Audit_2026_04_17.md:275-284`. Many real
  Bash calls are `cd <dir> && git status` or `git log ... | tail -40`. The
  current classifier rejects these even though they are read-only.
- Proper fix is canonicalization, not whitelist widening: strip the `cd ...
  &&` prefix (applying it as `cwd`), accept `| head`/`| tail`/`| wc` suffix
  when the left side is already whitelisted.

**B3. Aspect-verifier chain at commit.**
- Source: arXiv 2502.20379 (Multi-Agent Verification).
- Three orthogonal critics — (i) secrets/credential scan, (ii)
  test-coverage-of-changed-lines, (iii) scope-bounded-diff — each emits
  pass/fail; 2/3 to pass.
- Beats self-consistency at similar cost. Existing `commit_guard_hook` is
  the natural mount point.

### Tier C — promising but needs profiling

**C1. A-MEM retroactive linking (arXiv 2502.12110).**
Every `save_memory` reopens the top-N related prior memories and adds
cross-reference edges. Novel and high-value, but on a large corpus it
re-reads N memories per write — needs cost profiling first.

**C2. Neighbor-support reranking (Cognos P3).**
Two-pass recall: first pass returns top-K; second pass re-scores each
candidate by the average score of its KG neighbors. Needs an audit of the
current KG edge weights before it will work; deferred.

**C3. Corpus audit tool (Cognos P7).**
Standalone MCP tool that scans the full memory corpus for contradictions,
orphans, stale beliefs. High value but independent of this iteration.

## What is shipping in this iteration (plan = `refactored-forging-acorn.md`)

Tier 1 (committed):
- T1.1 Non-progress blocker hook (A1).
- T1.2 Surprise-gated episodic writer (A2).
- T1.3 Read slice cache (A3).
- T1.4 Stats segregation (A4).

Tier 2 (if T1 green):
- T2.1 Beta-binomial belief (B1).
- T2.2 Bash canonicalization (B2).

Tier 3 (deferred, documented only):
- T3.1 Aspect-verifier chain (B3).
- T3.2 Neighbor-support reranking (C2).
- T3.3 Corpus audit tool (C3).
- T3.4 A-MEM retroactive linking (C1).

## Expected impact (quantified guesses)

All figures are *plausible ceilings*, to be measured after 72h of real use:

| Change | Primary metric | Current | Target |
|--------|----------------|---------|--------|
| T1.1 | Sessions that hit a 3rd-small-edit loop | some % | 0% (hook stops the pattern) |
| T1.2 | Episodic memories written on real error events | 0 per day | 1-5 per day (surprise-gated) |
| T1.3 | Read-cache real hit rate | ~5% (1 of 21 slices) | ~40% (full-file reused across slice reads) |
| T1.4 | Stats accuracy | synthetic dominates | prod-only view available |

## Citations

- arXiv 2509.13941 — "The Landscape of Agentic Failures on SWE-bench".
- arXiv 2501.00663 — Titans: learning to memorize at test time (surprise-gated writes).
- arXiv 2502.12110 — A-MEM: agentic memory with retroactive linking.
- arXiv 2502.06975 — "Episodic Memory: the Missing Piece for Long-Term LLM Agents".
- arXiv 2502.20379 — Multi-Agent Verification (aspect-verifier ensembles).
- Anthropic engineering blog: "Effective Context Engineering" (2026).
- Anthropic engineering blog: "Effective Harnesses for Long-Running Agents" (2026).

## Open questions to flag while implementing

- **T1.2 latency:** does `recall_memories(query=error_text, limit=5)` stay
  under 200 ms per failure? If not, drop to a lighter TF-IDF shortlist.
- **T1.3 slice semantics:** does the existing `Read` canonicalizer already
  normalize missing `offset=None` to `offset=0`? Needs a quick read of
  `tool_cache._canonicalize` before wiring the full-file key.
- **T1.1 false-positive rate:** a legitimate incremental refactor (4-line
  edit → test → 4-line edit) could trigger the blocker. Mitigation: use
  `ask` not `deny`, and include the triggering reasoning in the decision
  message so the user can override.
