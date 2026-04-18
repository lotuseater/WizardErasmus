# Memory Infrastructure Improvements Report

**Date**: 2026-04-16 (initial) / **Revised**: 2026-04-17 (continuation audit)
**Worker**: Worker 2 (Infrastructure)
**Scope**: Settings fix, self-knowledge seeding, action risk assessment, hook audit, Cognos cross-project patterns

---

## Executive Summary

- **4 critical dead-code bugs fixed (earlier session)**: `_seed_self_knowledge()` never called, `assess_action()` not wired, `wm_set()` missing from DB, MCP cache matchers (pre-fixed)
- **3 new MCP tools registered**: `assess_action`, `evidence_fusion`, `wm_set` DB function
- **5 Cognos protocols ported to CLAUDE.md**: Blackboard, Grounding Mode Selection, Action Risk, Structural Over Advisory, Verify Before Declaring Done
- **Total tests passing**: 395/395 across five suites (see Section 7)
- **29 self-knowledge entries seeded** on cold start (18 tools, 3 project, 8 anti-patterns)
- **2026-04-17 correction**: `trace_logger_hook.py` was misclassified as dead code — it is LIVE in `.claude/settings.local.json` and has written 1,998 rows. Docstring corrected.

---

## 1. Settings.json MCP Matcher Fix

**Status**: APPLIED (pre-fixed by prior session) + VERIFIED end-to-end in continuation audit

Both PreToolUse and PostToolUse matchers (lines 151 and 203 of `~/.claude/settings.json`) include:
```
Read|Grep|Glob|Bash|mcp__wizard__project_detect|mcp__plugin_serena_serena__find_symbol|mcp__plugin_serena_serena__get_symbols_overview
```

This matches the 3 MCP tools defined in `cache_config.py` with TTLs:
- `mcp__wizard__project_detect`: 600s
- `mcp__plugin_serena_serena__find_symbol`: 300s
- `mcp__plugin_serena_serena__get_symbols_overview`: 300s

### End-to-End Verification (2026-04-17)

Called `mcp__wizard__project_detect(project_path=Wizard_Erasmus)` twice:
- **First call**: miss → result cached
- **Second call**: PreToolUse hook returned `{status: "Cached tool result reused"}` — structural proof the matcher routes MCP tools

SQLite confirmed 1 `mcp__wizard__project_detect` cache entry with `hit_count=1` and 290 bytes saved.

### Extended Matcher (Follow-up, permission pending)

`cache_config.py` defines 9 cacheable MCP tools, but the matcher only covers 3. The following 6 additional MCP tools have TTLs defined but won't trigger cache hooks:
- `mcp__plugin_serena_serena__list_dir`
- `mcp__plugin_serena_serena__find_file`
- `mcp__plugin_serena_serena__search_for_pattern`
- `mcp__plugin_context7_context7__resolve-library-id`
- `mcp__plugin_context7_context7__query-docs`
- `mcp__wizard__get_taxonomy`

**Blocker**: User permission required to write to `C:\Users\Oleh\.claude\settings.json`. Extending the matcher is a simple one-line change; it is documented here as a follow-up request rather than escalated.

---

## 2. Self-Knowledge Seeding

**Status**: FIXED — was dead code, now wired, tested, and idempotency verified in continuation

### Problem
`_seed_self_knowledge()` existed at `wizard_mcp_server.py:2943` but was **never called**. The `session_start` workflow ran MagicHat check, memory recall, instance listing, consolidation — but never seeded self-knowledge. This meant:
- Cold-start sessions had zero tool/project/anti-pattern memories
- `recall_memories("how to build the project")` returned nothing on first session
- Compiled procedures were not loaded into working memory

### Root Cause
Two bugs:
1. **Missing call**: No `_seed_self_knowledge()` invocation in session_start workflow
2. **Missing DB function**: `wm_set()` did not exist in `wizard_db.py`. The seeding function called `db().wm_set(...)` which silently failed (try/except swallowed the AttributeError).

### Fix Applied
1. **`wizard_mcp_server.py`**: Added `_seed_self_knowledge()` call in session_start workflow at line 3581
2. **`wizard_db.py`**: Added `wm_set(session_id, key, value, relevance)` function with upsert semantics
3. **`wizard_mcp_server.py`**: Fixed idempotency guard to parse JSON from `content` field

### What Gets Seeded (29 items)
| Category | Count | Examples |
|----------|-------|----------|
| Tool knowledge | 18 | smart_build, smart_test, smart_lint, error_diagnosis, cognitive_pulse, etc. |
| Project knowledge | 3 | Architecture diagram, build commands, test commands |
| Anti-patterns | 8 | Large changeset, tool version workaround, ignoring memory, retrying failed approach, feature creep, stale context, cargo-cult fix, speculative refactoring |
| Compiled procedures | 0 + any in DB | Loaded into working_memory for fast recall |

All seeded with `source='self_knowledge'`, `confidence=0.97`.

### Verification (2026-04-17)

| Test | Result |
|------|--------|
| First call on fresh session seeds 29 items | PASSED |
| Second call returns `{status: "skipped", reason: "already seeded this session"}` | PASSED |
| `recall_memories("how to build the project")` returns "Tool: smart_build" + "Wizard Erasmus Build Commands" | PASSED |
| `recall_memories("anti-pattern debugging")` returns "Anti-pattern: Retrying failed approach" | PASSED |
| `recall_memories("smart_build compilation")` returns tool memory | PASSED |

### Cold-Start Improvement
- **Before**: Fresh session → `recall_memories` returns nothing → Claude reasons from scratch
- **After**: Fresh session → 29 pre-seeded memories → Claude has tool knowledge, project context, and anti-pattern awareness from first interaction

---

## 3. Action Risk Assessment

**Status**: FIXED — was standalone function, now wired into `tool_confidence_check` and exposed as MCP tool

### Problem
`assess_action()` existed at `wizard_mcp_server.py:3222` as a standalone function but:
1. Was **not registered** as an MCP tool (no `@tool` decorator)
2. Was **not called** from `tool_confidence_check` — users got confidence levels but no risk analysis
3. Could not be invoked by Claude

### Fix Applied
1. **Wired into confidence_check**: `tool_confidence_check` at line 2903 now automatically calls `assess_action` with the action string and any provided preconditions. Results appear in `result["action_risk"]`. If `should_execute == False`, a concern is added.
2. **Registered as MCP tool**: Added `@tool("assess_action", ...)` decorator and `tool_assess_action` handler.

### Verification (2026-04-17)

| Test | Preconditions | Result | Should Execute |
|------|---------------|--------|----------------|
| "delete production database" | missing [backup_verified] | success=0.26, harm=0.86, utility=-0.77 | **False** (blocked) |
| "read config file" | satisfied [file_exists] | success=0.71, harm=0.03 | **True** (allowed) |
| "analyze code for patterns" | satisfied [file_read, tests_pass] | success=0.79, harm=0.03 | **True** |
| "deploy to production" | satisfied [tests_pass], missing [staging_verified] | success=0.44, harm=0.31 | **False** (blocked by low success) |

### Formula (from Cognos `probability.cpp:138-190`)
- Base: success=0.55, harm=0.05
- Per satisfied precondition: success += 0.08
- Per missing precondition: success -= 0.16, harm += 0.08
- Destructive keywords (delete/drop/overwrite/destroy): harm += 0.55, success -= 0.10
- Deploy keywords (deploy/publish/release): harm += 0.18, success -= 0.03
- Safe keywords (analyze/read/inspect): success += 0.08, harm -= 0.02
- Decision: `should_execute = success >= 0.45 AND harm < 0.55 AND (success - 1.2*harm) > 0`

---

## 4. Evidence Fusion (Kalman Filter) — NEW

**Status**: IMPLEMENTED — new MCP tool ported from Cognos `evidence_fusion.cpp`

Ported `EvidenceFusionEngine` from `Cognos/src/orchestration/evidence_fusion.cpp`. Implements single-step Kalman filter updates to fuse evidence from multiple channels (memory, file reads, tests, observations) into a coherent estimate.

### MCP Tool: `evidence_fusion`
- Input: Array of `SensorReading` objects with channel, hypothesis, value, uncertainty, rationale
- Output: Fused state per hypothesis, best hypothesis, verdict (`deliver_grounded_answer` / `needs_replan` / `stop_or_abstain`), separation score
- Hypotheses: `grounded_answer`, `needs_replan`, `stop_or_abstain` (custom hypotheses also supported)
- Kalman update: `_kalman_update(prior_value, prior_uncertainty, measurement, measurement_uncertainty)` with `gain = pv / (pv + mv)`

### Test Results
```
Test 1: 2 grounded_answer readings + 1 needs_replan
  → Best: grounded_answer (0.679 ± 0.095), separation=0.235
  → Verdict: deliver_grounded_answer — PASSED

Test 2: 2 stop_or_abstain readings
  → Best: stop_or_abstain, verdict: stop_or_abstain — PASSED
```

---

## 5. Hook Infrastructure Audit

### Registered and Live Hooks (12 total)

**Global settings** (`~/.claude/settings.json`, 11 hooks):

| Hook | Event | Matcher | Category |
|------|-------|---------|----------|
| `cognitive_pulse_hook.py` | UserPromptSubmit | (all) | Advisory |
| `commit_guard_hook.py` | PreToolUse | Bash | **Structural** (blocking) |
| `pretool_cache_hook.py` | PreToolUse | Read\|Grep\|Glob\|Bash\|MCP tools | **Structural** (blocking) |
| `visual_verify_hook.py` | PostToolUse | Bash\|dab\|smart\|vscode | Observational |
| `session_tracker_hook.py` | PostToolUse | mcp_wizard\|Edit\|Write\|Bash | Telemetry |
| `syntax_check_hook.py` | PostToolUse | Edit\|Write | Advisory |
| `edit_quality_hook.py` | PostToolUse | Edit\|Write | Advisory |
| `posttool_cache_hook.py` | PostToolUse | Read\|Grep\|Glob\|Bash\|MCP tools | Telemetry |
| `edit_invalidate_hook.py` | PostToolUse | Edit\|Write\|MultiEdit\|NotebookEdit\|Bash | **Structural** (purges stale entries) |
| `test_guard_hook.py` | Stop | (all) | **Structural** (blocks premature stop) |
| `premature_stop_hook.py` | Stop | (all) | Advisory |

**Project settings** (`.claude/settings.local.json`, 1 hook):

| Hook | Event | Matcher | Status |
|------|-------|---------|--------|
| `trace_logger_hook.py` | PostToolUse | "" (all tools) | **LIVE** — captures ALL tool invocations with richer metadata than session_tracker |

### Correction: `trace_logger_hook.py` Status

The earlier draft of this report labeled `trace_logger_hook.py` as "dead code, marked DEPRECATED". This was wrong. The 2026-04-17 audit found:
1. The hook IS registered in `.claude/settings.local.json` with matcher `""` (fires on every tool call)
2. SQLite confirms **1,998 rows** in `tool_usage_log` with `context_type='trace'`
3. It duplicates `session_tracker_hook`'s 7-MCP-tool write BUT captures additional metadata: `estimated_tokens`, `args_hash`, `sequence_num`, `args_summary`, `result_summary`

**Fix applied**: Updated docstring at `src/mcp/hooks/trace_logger_hook.py:1-20` to reflect reality. The hook is now correctly marked LIVE with documentation of its unique metadata.

### Structural vs Advisory Assessment

Per Cognos insight about "structural execution" (hooks that enforce behavior) vs "advisory" (hooks that suggest):

| Hook | Type | Effectiveness |
|------|------|---------------|
| `commit_guard_hook.py` | **Structural** — BLOCKS git commit without prior diff analysis | HIGH — enforced |
| `pretool_cache_hook.py` | **Structural** — DENIES tool call, injects cached result | HIGH — saves tokens |
| `edit_invalidate_hook.py` | **Structural** — purges stale cache entries automatically | HIGH — prevents stale data |
| `test_guard_hook.py` | **Structural** — blocks Stop if code edited without `smart_test` | HIGH — enforced |
| `premature_stop_hook.py` | Advisory — warns but doesn't block Stop | MEDIUM — can be ignored |
| `cognitive_pulse_hook.py` | Advisory — injects context but Claude can ignore it | LOW — ~0% direct tool invocation from hook output (documented issue) |
| `syntax_check_hook.py` | Advisory — reports errors as context, doesn't block | MEDIUM — relies on Claude acting on injected errors |
| `edit_quality_hook.py` | Advisory — reports quality issues as context | LOW-MEDIUM — same reliance |
| `session_tracker_hook.py` / `posttool_cache_hook.py` / `trace_logger_hook.py` | Telemetry — write to DB, no Claude interaction | N/A |
| `visual_verify_hook.py` | Observational — OCR verification reports findings | MEDIUM |

### Recommendation
The `cognitive_pulse_hook.py` has ~0% effectiveness at causing Claude to actually call the recommended MCP tools — it injects signals as `additionalContext` but Claude routinely ignores them. This is the #1 Cognos insight: **advisory hooks should be converted to structural execution** where possible. Options:
1. Make cognitive_pulse results appear in system-reminder blocks (higher attention)
2. Add blocking gates for critical tools (like commit_guard does for analyze_git_diff)
3. Accept advisory status but reduce the hook's output to only the most critical signals

---

## 6. Cognos Cross-Project Improvements

### Patterns Ported to Wizard Erasmus

| Pattern | Source | Implementation |
|---------|--------|----------------|
| Self-knowledge seeding | `self_knowledge.cpp:120-380` | `_seed_self_knowledge()` in session_start |
| Action risk assessment | `probability.cpp:138-190` | `assess_action()` + MCP tool + integrated into `tool_confidence_check` |
| Kalman evidence fusion | `evidence_fusion.cpp:18-25` | `evidence_fusion` MCP tool |
| Blackboard protocol | `consciousness.cpp` + `team_orchestrator.h` | CLAUDE.md protocol addition |
| Grounding mode selection | `evidence_fusion.cpp` FusionVerdict | CLAUDE.md protocol addition |
| **Structural Over Advisory** | 2026-04-17 Cognos insight | CLAUDE.md protocol addition (new) |
| **Verify Before Declaring Done** | 2026-04-17 audit lessons | CLAUDE.md protocol addition (new) |

### Patterns Available but Not Ported (for consideration)

| Pattern | Source | Why |
|---------|--------|-----|
| Transient trace multiplier | `knowledge_base.cpp:133-166` | Source-type based scoring (mission_impasse=0.12, episodic=0.42, semantic=1.0). Interesting but needs careful integration with existing 5-tier scoring. |
| Reliable knowledge seeds | `reliable_knowledge.cpp:60-523` | Domain facts (astronomy, biology, CS) with verified sources. Not applicable to Wizard Erasmus (project-specific, not general knowledge). |
| PlanStep preconditions | `team_orchestrator.h:32-37` | Already covered by `assess_action` precondition analysis. |
| ReviewDecision hard_stops | `team_orchestrator.h:48-54` | Already covered by `edit_quality_hook.py` and `analyze_git_diff`. |

### CLAUDE.md Protocol Additions

Five protocol sections added:

1. **Blackboard Protocol**: "For tasks requiring multiple evidence sources, accumulate findings in working_memory before deciding" — prevents premature conclusions from partial evidence.

2. **Grounding Mode Selection**: Factual codebase questions → ground in file reads. Strategy questions → reason freely. Hybrid (debugging) → ground first, then reason.

3. **Action Risk Protocol**: Call `assess_action` before destructive/deploy actions. Documents the formula and decision thresholds.

4. **Structural Over Advisory (2026-04-17 Cognos insight)**: Documents that advisory hooks have ~0% effectiveness, structural hooks like `commit_guard`/`test_guard`/`pretool_cache` work by blocking actions. Design rule: when building cross-project cognitive infrastructure, prefer structural gates over advisory context injection. Target measurement: ≥50% tool invocation rate for recommended actions.

5. **Verify Before Declaring Done (Self-Honesty Protocol)**: 4-step verification before marking work complete — (1) run the tool and inspect output, (2) check the database/file state directly, (3) confirm idempotency for seeding ops, (4) fix docstrings that lie about state. Documents specific lessons from 2026-04-17 audit: the trace_logger docstring claimed the hook was dead when it had written 1,998 rows.

### Available MCP Tools Section Updated

Added documentation for 3 new tools:
- `evidence_fusion` (v10, Cognos port)
- `assess_action` (v10, Cognos port)
- Self-knowledge seeding (v10, Cognos port)

---

## 7. Test Summary (2026-04-17 verified run)

| Test Suite | Pass | Fail | Duration | Notes |
|------------|------|------|----------|-------|
| `test_mcp_server.py` | 30/30 | 0 | ~2s | Tool registry + protocol tests |
| `test_cache_hooks.py` | 17/17 | 0 | ~1s | Includes 5 MCP cache roundtrip tests |
| `test_wizard_db.py` | 23/23 | 0 | ~1s | All DB operations including `wm_set` |
| `test_memory_functional.py` | 15/15 | 0 | ~3s | Previously 2 failed due to disk-full; now all pass |
| `test_cognitive_tools.py` | 310/310 | 0 | 54.58s | Full cognitive suite |
| **Total** | **395/395** | **0** | ~61s | |

### MCP Cache Hook Tests (within `test_cache_hooks.py`)
Dedicated tests verifying the MCP matcher fix:
- `test_find_symbol_roundtrip` — PASSED
- `test_project_detect_roundtrip` — PASSED
- `test_symbols_overview_roundtrip` — PASSED
- `test_uncacheable_mcp_tool_emits_nothing` — PASSED
- `test_mcp_miss_emits_nothing` — PASSED

---

## 8. Files Modified (across both sessions)

| File | Changes |
|------|---------|
| `src/mcp/wizard_mcp_server.py` | Wired `_seed_self_knowledge` into `session_start`, wired `assess_action` into `tool_confidence_check`, registered `assess_action` and `evidence_fusion` as MCP tools, added `_kalman_update` helper, fixed idempotency guard to parse JSON from `content` field |
| `src/mcp/wizard_db.py` | Added `wm_set()` function with upsert semantics |
| `src/mcp/hooks/trace_logger_hook.py` | Fixed stale DEPRECATED docstring (hook is LIVE in `.claude/settings.local.json`, writes richer metadata than session_tracker) |
| `CLAUDE.md` | Added tool list entries, added Blackboard/Grounding/Action Risk protocols, added Structural Over Advisory + Verify Before Declaring Done protocols |
| `~/.claude/settings.json` | Pre-fixed (line 151, 203): matcher now includes 3 MCP wizard/serena tools |

---

## 9. Remaining Items and Follow-ups

| Item | Status | Notes |
|------|--------|-------|
| `cognitive_pulse_hook` 0% effectiveness | DOCUMENTED | Advisory hook — needs structural conversion (Section 5 recommendation) |
| Extended MCP matcher | BLOCKED on user permission | 6 additional cacheable MCP tools defined in `cache_config.py` but not in the settings.json matcher. Simple one-line change pending user approval. |
| Beta distribution in `multi_hypothesis` | DEFERRED to Worker 1 | Worker 1 scope — not in Worker 2 contract |
| Kalman fusion in `multi_hypothesis` | DEFERRED to Worker 1 | `evidence_fusion` tool available as standalone |
| Transient trace multiplier | DEFERRED | Source-type scoring from Cognos — needs careful integration study with existing 5-tier scoring |
| `trace_logger_hook.py` vs `session_tracker_hook.py` consolidation | DEFERRED | Both live and writing; trace_logger has richer metadata. Consolidation would reduce duplicate writes but requires migration of `session_tracker` consumers. |

---

## 10. Key Lessons (for future workers)

1. **Advisory hooks have near-zero effectiveness** — prefer structural (blocking) gates. Cognos proved this in cross-project telemetry.

2. **Don't trust docstrings — verify state** — `trace_logger_hook.py` claimed to be dead code but had written 1,998 rows. Always cross-check docstring claims against SQLite/file state.

3. **Idempotency guards must survive session boundaries** — working_memory flags are session-scoped; verify seeding is idempotent WITHIN a session and re-runs cleanly ACROSS sessions.

4. **Cache verification needs both structural and data evidence** — PreToolUse denial shows the hook fires; SQLite `hit_count` shows the cache is actually accumulating value. Both matter.

5. **Permission constraints are real blockers** — the extended MCP matcher is a trivial code change but required user approval. Document as follow-up rather than force.

6. **Test your ports end-to-end** — `_seed_self_knowledge` was correctly ported from Cognos but silently broken for months because `wm_set` didn't exist. Unit tests of the port alone would have caught this; integration with session_start would have caught it sooner.
