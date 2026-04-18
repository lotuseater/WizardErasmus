# Memory & thinking improvements for Claude on Wizard_Erasmus

## Context

The user asked for "any other memory and thinking improvements for Claude — reread
research docs, look at Cognos, look at suggestions on web. Document your findings in
a file, then implement, test, commit, push."

Three parallel research sweeps gathered evidence:

1. **Internal audit (`research/Memory_Findings.md`, `research/Memory_Implementation_Status_2026_04_16.md`, `research/Cognos_Deep_Survey_2026_04_16.md`):** 11 items are still missing after prior Cognos ports — notably Beta-binomial belief engine, 2-pass neighbor-support reranking, PostToolUse episodic **writer** (matcher is live but the DB write never happens), per-type decay, score-breakdown struct, corpus audit tool, and a blackboard Gather→Fuse→Decide pattern.
2. **Cognos candidates:** P1 Beta-binomial (HIGH), P3 neighbor-support reranking (MEDIUM-HIGH), P7 corpus audit tool (MEDIUM). Rollout of these is Codex-wide; Cognos has them as C++ contracts we can port to Python.
3. **2025–2026 LLM research:**
   - **SWE-bench empirical study (arXiv 2509.13941):** 49–52% of agent failures are **non-progressive iteration** — same file edited 3+ times with <5-line diffs. Dominant failure mode.
   - **A-MEM (arXiv 2502.12110):** retroactive linking — every new memory reopens past notes to add cross-references.
   - **Titans (arXiv 2501.00663):** **surprise-gated writes** — only persist events that deviate from prior predictions.
   - **Episodic Memory Missing Piece (arXiv 2502.06975):** contextual relations (**when / where / why**) are the single weakest property in LLM episodic stores. LTM benchmarks improve most when these are stored at write time, not reconstructed at read time.
   - **Multi-Agent Verification (arXiv 2502.20379):** aspect-verifiers (3 orthogonal critics, 2/3-to-pass) beat self-consistency at a similar cost.
4. **`research/Claude_Cache_Audit_2026_04_17.md` (explicit user pointer):**
   - Prompt cache already delivers ~96% hit share in Wizard_Erasmus sessions. **Local tool cache should be sold on latency, not tokens.**
   - Real local-cache hit rate is **~0%** once synthetic `project_b` data is excluded (49 rows, only 2 genuine hits).
   - **Largest real-world gap: `Read` is cached as independent slices.** The same file read with different `offset`/`limit` creates unrelated keys. Called out as "probably the single biggest local-cache design weakness right now."
   - Secondary gap: `Bash` classifier rejects `cd … && git status` / `… | tail -40` patterns that are genuinely read-only.
   - Stats pollution: synthetic `c:/users/test/project_b` entries dominate the visible hit picture and must be segregated from production metrics.

## Scope (what this plan ships)

Three tiers. Tier 1 is the committed scope for this iteration. Tier 2 ships if implementation is smooth. Tier 3 is deferred but documented.

### Tier 1 — structural, evidence-backed (must ship)

**T1.1  Non-progress blocker hook (`edit_progress_hook.py`, PreToolUse Edit/Write).**
Counts recent Edit/Write events on the same file via a rolling SQLite table; if **3+ edits** in the current session touch the same file with **each diff <5 lines**, the hook emits `{"permissionDecision":"ask", "permissionDecisionReason":"…"}` with a structured reason pointing the model at `detect_impasse`. Targets SWE-bench's #1 failure mode (49–52%).
- Files: new `src/mcp/edit_progress_hook.py`, new table `edit_progress_events` in `tool_cache.sqlite` (or separate DB), wire into `~/.claude/settings.json` PreToolUse `Edit|Write`.
- Test: `src/mcp/test_edit_progress_hook.py` — 4 tests (first-edit allows, 3rd-small-edit blocks, large-edit resets counter, different-file resets counter).

**T1.2  Surprise-gated PostToolUse episodic writer (`error_memory_hook.py`).**
The matcher for `smart_test` / `smart_build` / `error_diagnosis` is already live but never writes. This hook calls `mcp__wizard__recall_memories` with the error text; if **cosine similarity to the top-1 match < 0.80** (surprise), it calls `save_memory(visibility='private', type='episodic', relations={'when': ts, 'where': cwd, 'why': triggering_tool})`. Closes the Titans-inspired gap AND the "matcher live, writer missing" gap AND the contextual-relation gap in one hook.
- Files: new `src/mcp/error_memory_hook.py`, reuse existing `recall_memories` + `save_memory` MCP tools.
- Test: `src/mcp/test_error_memory_hook.py` — 4 tests (novel error writes, duplicate error skipped, success path skipped, relations populated correctly).

**T1.3  `Read` whole-file caching with in-memory slice satisfaction.**
Claude_Cache_Audit's #1 recommendation. New code path in `pretool_cache_hook.py`:
- When `tool_name == "Read"` with `offset`/`limit`, look up the key for `{tool:"Read", path, offset:0, limit:None}` (the "full file" canonical key).
- If hit and mtime unchanged, **slice in-process** to produce the requested `offset/limit` output and emit `cache-hit` with `hookSpecificOutput` carrying the sliced content.
- Size guard: full-file entry skipped if file > 1 MB (already the existing Read ceiling).
- Writer side: `posttool_cache_hook.py` stores the full-file version when a Read returns the whole file; slice reads still store their slice normally (so first-time slice reads stay cached too).
- Files: `src/mcp/hooks/pretool_cache_hook.py` (add slice-satisfaction branch), `src/mcp/hooks/posttool_cache_hook.py` (full-file write on whole-file reads), `src/mcp/tool_cache.py` (new helper `get_full_file_for_slice(path)`).
- Test: `src/mcp/test_read_slice_cache.py` — 4 tests (full-file hit slices correctly, mtime change invalidates, slice-only write still cacheable as slice, binary-ext skipped).

**T1.4  Stats segregation — production vs synthetic.**
Claude_Cache_Audit's #1 priority-order item. Add `source_trust` column (`'prod'|'test'`) to `tool_cache` and `cache_stats_daily`. Test code (`test_tool_cache.py` and friends) sets `source_trust='test'` on every write. `cache_stats` excludes `test` by default; accepts `include_test=true` to show it.
- Files: `src/mcp/tool_cache.py` (column + default filter), `src/mcp/wizard_mcp_server.py::tool_cache_stats` (plumb the flag), test fixtures.
- Test: `src/mcp/test_cache_stats_segregation.py` — 3 tests (test rows excluded by default, `include_test=true` shows them, migration is idempotent).

### Tier 2 — ship if Tier 1 is green

**T2.1  Beta-binomial belief tracking (Cognos P1 port).** `bayesian_confidence` currently adds evidence in decibels. Port the Beta(α, β) update rule from Cognos: each outcome increments α (success) or β (failure); posterior mean = α/(α+β); credible interval via `scipy.stats.beta.interval(0.95, α, β)`. Replaces the heuristic dB math with proper posterior + uncertainty bounds.
- Files: `src/mcp/cognitive/bayesian_confidence.py` (or wherever it lives — confirm at implementation time via `grep "bayesian_confidence" src/mcp/`).
- Test: 4 tests (single-success update, repeated-failure decline, credible-interval shrinks with evidence, ports a Cognos reference case).

**T2.2  Bash cd-wrapper + safe-pipeline normalization.**
Targets Claude_Cache_Audit finding #3. Update `cache_config.py::_canonicalize_bash` to:
- Strip `cd <path> && ` prefix (normalize to the wrapped command in that `cwd`).
- Accept `| head -N`, `| tail -N`, `| wc -l` suffixes when the left side is already whitelisted read-only.
- Do NOT widen the whitelist itself — this is a **normalization** change, not a safety change.
- Files: `src/mcp/hooks/cache_config.py`, tests in existing `test_tool_cache.py`.

### Tier 3 — deferred (documented but not shipped)

- **T3.1** Aspect-verifier chain in `commit_guard_hook` (3 critics: secrets-scan, test-coverage-of-changed-lines, scope-bounded-diff; 2/3 pass). Defer: needs a 2-hour verifier design pass before implementation.
- **T3.2** Neighbor-support reranking (Cognos P3, 2-pass recall). Defer: requires KG edge-weight audit first.
- **T3.3** `mcp__wizard__memory_audit` corpus audit tool (Cognos P7). Defer: high-value but standalone; separate iteration.
- **T3.4** A-MEM retroactive linking on every `save_memory`. Defer: needs cost/latency profile (it reads the whole corpus on every write).

## Critical files to modify

- `src/mcp/hooks/pretool_cache_hook.py` — T1.3 slice-satisfaction branch
- `src/mcp/hooks/posttool_cache_hook.py` — T1.3 full-file writer, T1.4 source_trust
- `src/mcp/hooks/cache_config.py` — T2.2 cd/pipe normalization
- `src/mcp/tool_cache.py` — T1.3 `get_full_file_for_slice`, T1.4 `source_trust` column + migration
- `src/mcp/wizard_mcp_server.py::tool_cache_stats` — T1.4 `include_test` flag
- `src/mcp/edit_progress_hook.py` (NEW) — T1.1
- `src/mcp/error_memory_hook.py` (NEW) — T1.2
- `~/.claude/settings.json` — PreToolUse Edit/Write → edit_progress_hook; PostToolUse `smart_test|smart_build|error_diagnosis` → error_memory_hook (matcher already wired, needs writer)
- `src/mcp/cognitive/bayesian_confidence.py` or equivalent — T2.1 (path verified at start of T2.1 implementation)

## Existing utilities to reuse (don't reinvent)

- `mcp__wizard__save_memory` with `type='episodic'`, `visibility='private'`, `relations={…}` — T1.2 writer.
- `mcp__wizard__recall_memories` with cosine-similarity return field — T1.2 surprise gate.
- `tool_cache.canonical_key` and `put()` — T1.3 full-file cache storage.
- `posttool_cache_hook._maybe_export_stats` — hook back into stats segregation for T1.4.
- `session_tracker_hook` / `visual_verify_hook` additionalContext pattern — emission shape for T1.1's `ask` decision.

## Plan workflow references

- **Commit gate** (per `CLAUDE.md`): `analyze_git_diff` → `smart_test` → HEREDOC commit → optional `git push`.
- **Feedback to honor** (per MEMORY.md): run full `src/mcp/` test pack after each Tier's hooks land; don't batch-commit — one logical commit per Tier.
- **Structural-over-advisory discipline:** every new hook in this plan self-executes; none inject advice. This is the design rule that distinguishes T1 items from the historical advisory-hook failure mode (1,223 pulses → 0 downstream tool calls).

## Verification

1. **T1.1 non-progress blocker:** synthetic sequence — 3 Edits of same file with <5-line diffs in quick succession → third Edit returns `permissionDecision=ask` with the detect_impasse pointer. A 4th event after a large-diff Edit or a different file resets the counter.
2. **T1.2 surprise-gated write:** run `smart_test` twice against a failing test; first failure writes an episodic memory, second identical failure does NOT (cosine > 0.80). `recall_memories(query=error_text)` then returns the written memory with `when/where/why` populated.
3. **T1.3 Read slice cache:** call `Read(file, offset=0, limit=None)`, then `Read(file, offset=100, limit=50)` — second call returns `cache-hit` with slice content. `touch` the file; third call misses correctly.
4. **T1.4 stats segregation:** `tool_cache_stats()` excludes synthetic `project_b` rows; `tool_cache_stats(include_test=true)` includes them.
5. **T2.x** (if shipped): Beta-binomial test suite passes; Bash-canonicalization suite shows `cd … && git status` folding into the `git status` key and hitting.
6. **Regression:** `python -m pytest src/mcp/ -v` stays green end-to-end.
7. **Real-world metric (72 h post-merge):** `tool_cache_stats(since_days=3, exclude_test=true)` should show ≥ 25% hit rate (vs the current real-world ~0% once synthetic data is filtered out). Target driven by Claude_Cache_Audit's projection that `Read` slice-merge alone closes most of the real-workflow gap.

## Open risks

- **T1.3 slice logic on Windows:** path canonicalization + mtime check must be case-insensitive and resilient to forward/back-slash. Existing `_canonicalize` already case-folds; reuse it.
- **T1.2 cost:** every `smart_test` failure triggers a `recall_memories` call. Keep the query bounded (`limit=5`) and measure latency in the test suite; if > 200 ms per failure, move to a lighter KD-tree lookup.
- **T1.1 false positives:** a legitimate 4-line-fix-then-another-4-line-fix sequence could trigger the blocker. Mitigation: `ask` rather than `deny`, and include the triggering reasoning in the decision message so the user can approve.

## Out of scope

- Further expansion of the memoization whitelist (Claude_Cache_Audit recommends canonicalization, not whitelisting).
- A-MEM retroactive linking, neighbor-support reranking, corpus audit — documented in Tier 3, deferred.
- Changes to the Anthropic prompt cache layer (the audit confirms it is already carrying 96% of the token savings; no action needed).
