# Cache / Memory State — 2026-04-19

Date: 2026-04-19
Author: Worker 1 (docs + commits synthesis lane) inside Wizard Team App.

## Scope

This is a descriptive state-of-play document. Inputs:

- The 9 research docs with mtime ≥ 2026-04-18 00:00 listed in the Worker 1
  assignment.
- `git log --since="2026-04-18 00:00" -- src/mcp/ research/` (the cache/memory
  slice of the tree).
- A live `cache_stats(since_days=7, include_test=false)` +
  `cache_miss_reasons(since_days=7, limit=30)` snapshot taken at the start of
  this pass (not a measurement run — just a current-state datum).

This document does NOT prescribe which items to implement next.
Prioritisation is deferred to `research/Cache_Memory_Improvement_Plan_2026_04_19.md`,
which will be written after Worker 2 (`Cache_Effectiveness_Report_2026_04_19.md`)
and Worker 3 (`Hooks_Tools_Skills_Usage_Report_2026_04_19.md`) land.

## §1. Shipped since 2026-04-18 00:00

### 1a. Cache track

| Hash | Subject | Files touched | Follow-up hinted in the commit / doc |
|---|---|---|---|
| `e26a707` | `docs(cache): Phase A — miss-reason telemetry baseline 2026-04-19` | `research/Cache_MissReason_Telemetry_2026_04_19.md` | Baseline document. Definition-of-done: re-snapshot `cache_stats` after 4 h of real use; target `row 1 (Bash disabled) drops > 50 %`, `row 3 (unknown) drops to near zero`, hit-rate moves into 25–35 % band. |
| `6594cfa` | `feat(cache): Bash semicolon form + git ls-files whitelist` | `src/mcp/hooks/cache_config.py`, `src/mcp/test_bash_canonicalization.py`, `src/mcp/tool_cache.py` | B1 lever. Folds `cmd1;cmd2` ↔ `cmd1 ; cmd2`; widens whitelist to `git ls-files`. No explicit open item in the commit. |
| `5f91603` | `docs(memory): audit first-run report + over-revision incident case study` | `research/Memory_Audit_FirstRun_2026_04_19.md` | Documents over-revision incident. Followups are listed inline in §6 of that doc (see §2 below). |
| `c68dcbc` | `fix(memory): restore 10 self_knowledge memories spuriously superseded by 2026-04-19 canary revise` | `scripts/restore_memory_incident_2026_04_19.py` | Data-restore script. No residual hint beyond the matcher fix tracked as `28a4cae`. |
| `6df5c83` | `feat(cache): Read content-hash fallback (256 KB cap)` | `src/mcp/test_read_content_hash_fallback.py`, `src/mcp/tool_cache.py` | B3 lever. `_deps_fresh` falls back to sha256 when mtime/size drift but content is identical, capped at 256 KB. Follow-up: size cap is explicit and intentional; future tuning must stay coupled with Phase-C write ceiling. |
| `67491fc` | `feat(cache): Grep canonicalization — -C, -n, path case fold` | `src/mcp/test_tool_cache.py`, `src/mcp/tool_cache.py` | B4 lever. Folds `-C` onto `context`, drops `-n: True` default, case-folds `path`. Explicit non-goal in the source doc: `head_limit` fold NOT attempted (low ROI). |
| `28a4cae` | `fix(memory): gate find_contradicting_memories by memory_type + cosine floor 0.82` | `src/mcp/test_wizard_db.py`, `src/mcp/wizard_db.py` | Structural matcher fix. Adds `memory_type` scope + `cosine_floor=0.82`. Backward-compatible signature extension. Regression test `test_find_contradicting_memories_canary_scope`. |
| `54d010e` | `fix(cache): propagate tool_name_hint on Codex pretool_lookup` | `src/mcp/hooks/codex_cache_bridge.py`, `src/mcp/test_cache_miss_reasons.py`, `src/mcp/test_codex_cache_bridge.py` | B2 lever. Covers Codex side of tool_name_hint propagation. Follow-up (per Codex_Read_Slice_Followup §Narrow telemetry): audit remaining `get()`-as-presence-probe call sites; current audit is bounded to Read warmup + Claude/Codex slice fallback paths. |
| `306afda` | `feat(cache): Glob empty-path fold` | `src/mcp/test_tool_cache.py`, `src/mcp/tool_cache.py` | B5 lever. Empty / unset `path` → cwd key. No explicit open item. |
| `08b9fce` | `docs(cache): Phase B addendum — baseline contamination from cache_clear` | `research/Cache_MissReason_Telemetry_2026_04_19.md` | Addendum documenting two destructive-default `cache_clear` invocations during Worker 2's lane. **Adjusted protocol**: 4 h warmup + per_tool live-entry recovery before Phase-B impact measurement. Cross-reference episodic memory 10315. |
| `9f61ff9` | `feat(cache): Phase C — size-aware write policy (256 KB + hit-prob gate)` | `src/mcp/hooks/posttool_cache_hook.py`, `src/mcp/hooks/test_cache_hooks.py`, `src/mcp/test_tool_cache.py`, `src/mcp/tool_cache.py` | `_SIZE_CEILING_BYTES = 256 * 1024`; `_HIT_PROB_THRESHOLD = 0.25` matching Laplace prior (α=1, β=3). Follow-up: measure net effect on write volume once warmup window closes. |

Residual untracked doc file landed in-tree without a dedicated commit
(still staged / unstaged in `git status`):

- `research/Cache_Codex_Read_Slice_Followup_2026_04_19.md` — Codex bridge
  follow-up. Documents `Get-Content -TotalCount N`, `Get-Content | Select-Object
  -Skip/-First`, `gc` alias, JSON envelope normalisation, whole-file → slice
  Codex-side reuse, `probe()` adoption on fallback paths. Verification pack
  `136 passed in 26.94 s`.
- `research/Memory_Cache_Context_Followup_2026_04_19.md` — memory-derived cache
  invalidation helper + `prepare_context` token compaction. Verification pack
  `388 passed, 8 skipped in 77.34 s`.
- `research/Memory_Cache_Invalidation_Helper_2026_04_19.md` — concrete companion
  for the helper, listing the 4 covered read tools and 8 covered write paths.

### 1b. Memory / reasoning track (2026-04-18 window)

| Hash | Subject | Files touched | Follow-up hinted |
|---|---|---|---|
| `c7df787` | `feat(memory): T3.3 — mcp__wizard__memory_audit corpus probe (Cognos P7 port)` | `src/mcp/test_memory_audit.py`, `src/mcp/wizard_db.py`, `src/mcp/wizard_mcp_server.py` | Corpus-audit read-only probe. No explicit follow-up in the commit; Memory_Audit_FirstRun is the downstream doc. |
| `cc7d21a` | `feat(mcp): add schema memory handoff and calibration` | `src/mcp/test_mcp_server.py`, `src/mcp/test_wizard_db.py`, `src/mcp/wizard_db.py`, `src/mcp/wizard_mcp_server.py` | Schema memory MCP surface + calibration wiring. Upstream of cross-repo Phase 2 / 4. |
| `3ca97ee` | `feat: harden hooks and team plan execution` | `src/mcp/embedding_utils.py`, `src/mcp/session_tracker_hook.py`, `src/mcp/test_hook_state.py`, `src/team_app/team_types.h`, `src/team_app/team_workflow_controller.cpp`, `tests/unit/team_workflow_controller_test.cpp` | Hook hardening. Partially implements Collaborative_Game_Theory_Implementation_Roadmap §1 Plan Stability Guard (structural validation pass). |
| `5b14684` | `Add schema-guided retrieval and outcome calibration` | `src/mcp/test_mcp_server.py`, `src/mcp/wizard_db.py`, `src/mcp/wizard_mcp_server.py` | Schema-guided retrieval + outcome calibration; adjacent to cross-repo Wizard Phase 2. |
| `c1b7734` | `feat(commit-guard): aspect-verifier chain with 2/3 voting (T3.1)` | `src/mcp/commit_guard_hook.py`, `src/mcp/test_commit_guard_verifiers.py` | Structural 2/3-vote commit gate. No explicit follow-up in the commit. |
| `653ac70` | `feat(memory): T3.4 A-MEM retroactive linking in save_memory` | `src/mcp/test_retroactive_linking.py`, `src/mcp/wizard_db.py` | Bidirectional `similar_to` edges on save_memory, top-5 cos≥0.70 neighbours, 18 ms hot-path. |
| `095d4ea` | `feat(memory): T3.2 neighbor-support reranking in recall_memories` | `src/mcp/test_neighbor_rerank.py`, `src/mcp/test_retroactive_linking.py`, `src/mcp/wizard_db.py` | Boost top-N candidates by graph-neighbour scores (α=0.10). Closes Tier-3 recall plan. |
| `e48c707` | `test(memory): cover induce_relation_schemas + idempotency` | `src/mcp/test_wizard_db.py` | Test-only; consolidates relation-schema induction. |

### 1c. Live snapshot at start of this pass (reference only)

Not a measurement run. Captured so §2 can cite the current `unknown/no_entry`
and `Bash/disabled_for_tool` magnitudes that the research docs referenced
pre-Phase-B/C landing.

```
cache_stats(since_days=7, include_test=false):
  hits=188, misses=779, hit_rate=0.1944, bytes_saved=18,320,618
  per_tool: Read(entries=80, hits=54), Grep(entries=8, hits=0), Bash(entries=3, hits=0)

cache_miss_reasons(since_days=7, limit=30):
  Bash    disabled_for_tool  1209  46.1%
  Read    no_entry            705  26.9%
  Grep    no_entry            220   8.4%
  unknown no_entry            201   7.7%
  Bash    no_entry            174   6.6%
  Read    file_dep_changed     53   2.0%
  Glob    no_entry             49   1.9%
  Bash    ttl_expired          13   0.5%
```

Interpretation is deferred to Worker 2's report. This snapshot is only recorded
so Phase C can tell whether the warmup-after-landing-Phase-C protocol in
`Cache_MissReason_Telemetry` §Addendum has since been run.

## §2. Still-open per doc

Each entry quotes or paraphrases the doc's own explicit deferred / not-touched
/ next-step items. Source section cited. Nothing here is my reinterpretation.

### 2.1 Cache_MissReason_Telemetry_2026_04_19.md

Phases A–D all shipped. Remaining:

- **Phase B acceptance measurement** (Definition of done): 4 h warmup + per_tool
  live-entry recovery + re-snapshot `cache_stats` + compare to 25–35 % hit-rate
  target. Explicitly deferred until warmup elapsed. Not yet measured.
- **Addendum protocol** (post-Worker-2 `cache_clear` contamination): 5-step
  warmup-and-re-baseline must be noted in the Phase B PR description. Pending
  the first measurement run.
- **Residual follow-up risk** (Current-synthesis §): "Any future call site that
  uses `tool_cache.get()` as a presence probe instead of `tool_cache.probe()`
  will inflate `no_entry` telemetry." Guarded by `test_cache_miss_reasons.py`
  for known sites; global audit not landed.
- **Destructive-default pattern** (Addendum §Cross-reference): precondition
  gates on `cache_clear` and `memory_revise` — "a follow-up lane (not this
  one) should add precondition gates to both tools." Owner TBD. Episodic
  memory 10315.

### 2.2 Cache_Codex_Read_Slice_Followup_2026_04_19.md

All three levers (PowerShell slice parse, JSON envelope normalisation,
whole-file → slice Codex reuse) shipped. Explicit non-goals for this pass:

- "No new telemetry sweep beyond the bounded code-path check above."
- "No memory/cache invalidation changes."
- "No Bash whitelist widening."

Narrow telemetry follow-up (`probe()` adoption on slice fallback) is described
as "separately reviewable from the `gc` alias parity follow-up above; one does
not block the other." Both have landed in this pass.

### 2.3 Memory_Audit_FirstRun_2026_04_19.md

Matcher fix (`28a4cae`) + restore (`c68dcbc`) + doc (`5f91603`) shipped.
§6 "Not touched in this worker pass":

- **`save_memory` signature** — metaphor-relations schema extension
  (`analog_of`, `metaphor_for`, `contrast_with`) deferred per fenrus corrective.
- **CLAUDE.md** — no edits this pass.
- **Optional Commit 4** — `wizard_mcp_server.py` MCP-schema arg expansion with
  `memory_revise dry_run=True` default. Lands only if `test_memory_revise_*`
  stays green without touching existing assertions.

§5 "Threshold decision — no daily audit scheduler":

- **No `schedule`-skill cron slot, no Stop-hook registration** this pass
  (real finding rate 9 % < 10 % threshold). "Re-evaluate only if a later
  audit clears 10 % after seed filtering."

§3 "Collateral findings — `cache_clear` invocations":

- **Corrective recorded**: "any further session-local state invalidation in
  this lane must go through `working_memory_clear`." No structural gate
  landed — the corrective is procedural.

### 2.4 Memory_Cache_Context_Followup_2026_04_19.md

Helper `_invalidate_current_project_memory_cache()` + `prepare_context`
token compaction shipped. Verification: 388 passed / 8 skipped.

Explicit non-goals:

- "No scheduler/cron expansion for memory audit."
- "No broader schema redesign beyond the in-flight `wizard_db.py` relation
  work."
- "No additional cache-core telemetry sweep here."

### 2.5 Memory_Cache_Invalidation_Helper_2026_04_19.md

Descriptive companion for 2.4. Lists 4 covered read tools
(`recall_memories`, `memory_stats`, `enhanced_memory_stats`, `spaced_review`)
and 8 covered write paths (`save_memory`, `memory_revise`, `validate_memory`,
`validate_memory_simple`, `delete_memory`, `working_memory_load`,
`working_memory_clear`, `schedule_review`). No explicit open items of its own.

### 2.6 Collaborative_Game_Theory_for_Team_App_2026_04_18.md

Theoretical paper. Open items = the 6 "Concrete Product Features" (§):

1. Coalition Planner (pre-execution team-shape estimation).
2. Bid-Based Subtask Routing (contract-net cards).
3. Marginal Contribution Dashboard.
4. Stability Checker (partial — see 2.7).
5. Reputation and Reciprocity Layer.
6. Coordination Tax Budget.

Implementation priority explicitly ranked in §"Implementation Priority":

- High value, low risk: bid cards for subtask routing, contribution logging
  fields, reviewer policies by task risk, reputation metrics for reminders /
  blockers / proof quality.
- High value, medium risk: coalition planner, stability checker, helper-pruning
  via marginal contribution.
- Longer-horizon: approximate Shapley-style contribution model, adaptive
  auction policies, automated coalition compression.

### 2.7 Collaborative_Game_Theory_Implementation_Roadmap_2026_04_18.md

§1 Plan Stability Guard marked "implemented in this pass" (covered by
`3ca97ee`). Still-open (§2–§6):

- §2 Enforced Dependency Contracts — worker-level contract dependencies only
  partially reflected in runtime; suggested next.
- §3 Coalition Compression Heuristic — `coordination tax` score + compress-plan
  prompt back to Erasmus.
- §4 Contract-Net Routing Cards — announcement / bid / award / completion
  artifacts; start with planner-driven manual bids.
- §5 Marginal Contribution Logging — per-agent metrics for blocker removal,
  accepted artifacts, review issues, verification commands, redirection, rework.
- §6 Repeated-Game Reputation Layer — persisted reliability metrics across runs.

"Practical Recommendation": next implementation pass should focus on
Enforced Dependency Contracts + small automation/UI exposure for blocker
reasons.

### 2.8 cross_repo_relational_schema_implementation_plan_2026_04_18.md

Cognos Phase 1–5 are out-of-repo scope and not trackable here. Wizard
side (§"Wizard_Erasmus plan"):

- **Wizard Phase 1** — Strengthen `analogical_transfer`. Partial: T3.2
  (`095d4ea`) + T3.4 (`653ac70`) add neighbour-support rerank and retroactive
  linking. The doc's stated target — "replace the current marker-based
  structure heuristic with explicit extracted relation patterns" — is NOT
  DONE. Acceptance: "`analogical_transfer` can explain which relation pattern
  matched and why."
- **Wizard Phase 2** — Schema memory in `wizard_db.py`. Partial: `cc7d21a` +
  `5b14684` + `c7df787` + `e48c707` ship schema-memory MCP surface + outcome
  calibration + induction tests. The doc's explicit target — "add schema rows
  or a dedicated schema table", "support schema provenance, success rate, and
  negative examples" — is partially covered; dedicated schema table vs.
  `structured_memory`-with-type-`schema` design is not stated in the commits.
  Acceptance: "schema memories can be traversed through the knowledge graph."
- **Wizard Phase 3** — Integrate schema retrieval into cognitive workflows.
  NOT DONE. Target: "`prepare_context` and `cognitive_pulse` should retrieve
  relevant schemas before raw memories"; "`counterfactual_reason` and
  `abductive_explain` should use schemas as hypothesis templates."
- **Wizard Phase 4** — Explicit transfer outcome logging. Partial: calibration
  is present per `cc7d21a`; schema-specific success/failure reinforcement loop
  around `analogical_transfer` is not landed.

"Shared rules for both repos" (§) are policy statements; no shippable items.

### 2.9 metaphor_relational_memory_study_2026_04_18.md

Scoping / rationale doc. Implementation targets are:

§"Best immediate fit for Wizard_Erasmus":

1. Extract relation tuples and small schemas from episodic/procedural memories.
2. Store role labels and constraints, not just edge names.
3. Rank analogies by structural fit first, lexical fit second.
4. Track transfer outcomes so good analogies get reinforced and bad analogies
   get penalised.
5. Add negative analogies: cases that looked similar but failed to transfer.

Overlaps substantially with 2.8 Wizard Phases 1–4. Treated as the
motivational twin of the cross-repo plan.

## §3. Open contradictions / tensions

Pairs of docs whose recommendations or scoping rules are in tension.
This is not a list of things to resolve in Phase A; Phase C will triage.

### 3.1 Metaphor schema extension: deferral vs. forward plan

- `Memory_Audit_FirstRun §6` defers `analog_of`, `metaphor_for`,
  `contrast_with` on `save_memory` "per fenrus corrective".
- `metaphor_relational_memory_study_2026_04_18` §"Best immediate fit" lists
  step 2 as "Store role labels and constraints, not just edge names" — which
  implies the same schema extension.
- `cross_repo_relational_schema_implementation_plan` Wizard Phase 2 makes
  that schema work the central next step.

Two docs push forward, one (same day) pulls back. The corrective is scoped
to one worker pass; the forward plans are multi-pass. Resolution surface only.

### 3.2 `get()` presence-probe discipline: guarded vs. global

- `Cache_Codex_Read_Slice_Followup §Narrow-telemetry-follow-up` asserts
  call-site-level `probe()` discipline on Read warmup + Claude/Codex slice
  fallback paths, and `test_cache_miss_reasons.py` guards the contract.
- `Cache_MissReason_Telemetry §Current-synthesis/Remaining-follow-up-risk`
  flags any other `get()`-for-existence usage as a future-regression hazard
  without a global audit.

Not a true contradiction — both docs agree the hazard is real. The tension
is that current coverage is inductive (add tests as sites are found) rather
than structural (e.g. lint rule banning `get()` on code paths whose purpose
is existence probing).

### 3.3 Destructive-default tools: corrective vs. structural gate

- `Memory_Audit_FirstRun §3` documents the cross-lane `cache_clear`
  mis-invocation and records the corrective: "any further session-local
  state invalidation in this lane must go through `working_memory_clear`."
- `Cache_MissReason_Telemetry §Addendum/Cross-reference` states "a follow-up
  lane (not this one) should add precondition gates to both tools
  (`cache_clear`, `memory_revise`)."

Both docs agree the current protection is procedural, not structural.
CLAUDE.md's "Structural Over Advisory (2026-04-17)" lesson argues that
procedural correctives have ~0 % effectiveness. The structural gate remains
unowned.

### 3.4 Three-worker recon default vs. coalition compression

- The task plan for this assignment uses 3 workers (per `TEAM_PLAN.md`).
- `Collaborative_Game_Theory_Implementation_Roadmap §3` ("Coalition
  Compression Heuristic") explicitly names the pattern to avoid: "if
  planner + 1 worker dominates planner + reviewer + 3 workers + subworkers,
  do not force the larger team." §1 (Plan Stability Guard) shipped without
  a compression step.

Not resolvable here. Surfaced because the same roadmap §1 is what `3ca97ee`
landed; the companion §3 heuristic is the declared follow-up, not this pass.

### 3.5 Audit scheduler: threshold gate vs. freshness pressure

- `Memory_Audit_FirstRun §5` says don't land a daily scheduler because
  findings rate is 9 % (< 10 % threshold).
- `cross_repo_relational_schema_implementation_plan` and
  `metaphor_relational_memory_study` both rely on up-to-date schema /
  relation memories, which a daily audit would help keep clean.

Weak contradiction. The scheduler question can stay deferred without
blocking the schema-work track; the only coupling is that if schema
induction starts writing false positives at scale, the 10 % audit threshold
could fire and retroactively justify the scheduler.

### 3.6 Write-policy size cap vs. content-hash fallback size cap

- `9f61ff9` Phase C: don't store if bytes ≥ 256 KB AND `hit_prob < 0.25`
  (write-side gate).
- `6df5c83` B3: content-hash fallback applies when each `file_dep` is ≤ 256
  KB (read-side freshness).

Phase C commit message explicitly calls out the alignment: "matches B3's
content-hash cap on purpose — above that size we're also outside the
content-hash fast-lane, so the two policies agree on what 'large' means."
Not a contradiction today; future tuning must keep them coupled.

## §4. Ranked backlog of unimplemented recommendations

Rank inherits each source doc's own stated priority. No cross-doc
re-prioritisation by me. Phase C (after Worker 2 + Worker 3 reports)
re-ranks using the empirical evidence those workers produce.

### Top tier (directly extend the 2026-04-19 shipped work; low risk)

| # | Item | Source doc / section |
|---|---|---|
| 1 | Run 4 h warmup, re-snapshot `cache_stats`, verify Phase B/C against 25–35 % hit-rate target per §Definition-of-done and §Adjusted-protocol. Measurement only. | `Cache_MissReason_Telemetry_2026_04_19.md §Definition-of-done`, §Addendum |
| 2 | Audit remaining `tool_cache.get()` call sites outside the already-guarded paths; convert presence-probe usages to `probe()`. Reduces residual `unknown/no_entry` in telemetry. | `Cache_MissReason_Telemetry §Current-synthesis/Residual-risk`, `Cache_Codex_Read_Slice_Followup §Narrow-telemetry-follow-up` |
| 3 | Precondition gates on destructive-default tools (`cache_clear`, `memory_revise`). Structural, not procedural. | `Memory_Audit_FirstRun §3`, `Cache_MissReason_Telemetry §Addendum/Cross-reference`, episodic memory 10315 |
| 4 | Optional Commit 4: `memory_revise dry_run=True` default + MCP-schema arg expansion. Condition: `test_memory_revise_*` stays green without modifying existing assertions. | `Memory_Audit_FirstRun §6` |

### Mid tier (multi-file but well-scoped)

| # | Item | Source doc / section |
|---|---|---|
| 5 | Enforced Dependency Contracts + blocker-reason UI exposure (next implementation pass per the roadmap's "Practical Recommendation"). | `Collaborative_Game_Theory_Implementation_Roadmap §2` |
| 6 | Strengthen `analogical_transfer`: replace marker-based heuristic with explicit extracted relation patterns; return role mappings and confidence. | `cross_repo_relational_schema_implementation_plan §Wizard-Phase-1`; overlaps with `metaphor_relational_memory_study §Best-immediate-fit 1–3` |
| 7 | Schema memory in `wizard_db.py` — dedicated rows/table, provenance, success rate, negative examples. Acceptance: schema memories traversable through the knowledge graph. | `cross_repo_relational_schema_implementation_plan §Wizard-Phase-2` |
| 8 | `save_memory` signature extension: `analog_of`, `metaphor_for`, `contrast_with`. Currently deferred per fenrus corrective; same design target as #7. | `Memory_Audit_FirstRun §6`, `metaphor_relational_memory_study §Design-conclusion` |

### Lower tier (larger scope or longer horizon)

| # | Item | Source doc / section |
|---|---|---|
| 9 | Coalition Compression Heuristic (coordination-tax score + compress-plan prompt). | `Collaborative_Game_Theory_Implementation_Roadmap §3`, `Collaborative_Game_Theory_for_Team_App §Coordination-Tax-Budget` |
| 10 | Contract-Net Routing Cards (announcement / bid / award / completion artifacts; planner-driven manual bids to start). | `Collaborative_Game_Theory_Implementation_Roadmap §4`, `Collaborative_Game_Theory_for_Team_App §Bid-Based-Subtask-Routing` |
| 11 | Integrate schema retrieval into cognitive workflows: `prepare_context` + `cognitive_pulse` retrieve schemas before raw memories; `counterfactual_reason` + `abductive_explain` use schemas as hypothesis templates. | `cross_repo_relational_schema_implementation_plan §Wizard-Phase-3` |
| 12 | Marginal Contribution Logging (per-agent metrics for blocker removal, accepted artifacts, review issues, verification commands, redirection, rework). | `Collaborative_Game_Theory_Implementation_Roadmap §5`, `Collaborative_Game_Theory_for_Team_App §Marginal-Contribution-Dashboard` |
| 13 | Repeated-Game Reputation Layer (persisted reliability metrics across runs). | `Collaborative_Game_Theory_Implementation_Roadmap §6`, `Collaborative_Game_Theory_for_Team_App §Reputation-and-Reciprocity-Layer` |
| 14 | Schema-specific transfer outcome logging (reinforce good analogies, penalise bad). | `cross_repo_relational_schema_implementation_plan §Wizard-Phase-4`, `metaphor_relational_memory_study §Best-immediate-fit 4` |
| 15 | Negative analogies — explicit counterexamples stored against a schema. | `metaphor_relational_memory_study §Best-immediate-fit 5`, `cross_repo_relational_schema_implementation_plan §Core-design` |
| 16 | Re-evaluate daily audit scheduler if findings rate exceeds 10 % after seed filtering. Conditional. | `Memory_Audit_FirstRun §5` |
| 17 | Failure-aware transfer calibration (Cognos-style schema trust updates from outcomes). | `cross_repo_relational_schema_implementation_plan §Cognos-Phase-5` (Cognos scope — tracked for cross-repo alignment) |

## §5. Inputs verified against the on-disk tree

Commits traced: `e26a707`, `6594cfa`, `5f91603`, `c68dcbc`, `6df5c83`,
`67491fc`, `28a4cae`, `54d010e`, `306afda`, `08b9fce`, `9f61ff9`
(cache / memory track, 2026-04-19) plus `c7df787`, `cc7d21a`, `3ca97ee`,
`5b14684`, `c1b7734`, `653ac70`, `095d4ea`, `e48c707` (2026-04-18 memory /
reasoning track). UI-only commits after `9f61ff9` on the master branch
are out of scope for this doc.

Docs read: the 9 files listed in the Worker 1 assignment.

Live-state datum: `cache_stats` + `cache_miss_reasons` snapshot at pass
start. Not a measurement run.

## §6. Handoff

Next action for this worker: HALT. Resume only when both
`research/Cache_Effectiveness_Report_2026_04_19.md` (Worker 2) and
`research/Hooks_Tools_Skills_Usage_Report_2026_04_19.md` (Worker 3) exist
on disk. At that point: re-read both reports fresh, then write
`research/Cache_Memory_Improvement_Plan_2026_04_19.md` and proceed with
steps 4–7 of the original assignment.
