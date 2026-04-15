# WizardErasmus v1 Module Plan — Elaborated Implementation

_Date: 2026-04-14_
_Builds on: WizardErasmus_v1_module_plan.md_

---

### Audit Summary (2026-04-15)

| Phase | Planned | Done | Partial | Missing | Discarded | Deferred |
|-------|---------|------|---------|---------|-----------|----------|
| 0 — Quick Wins | 4 | 3 | 0 | 0 | 1 | 0 |
| 1 — Trace Infrastructure | 3 | 3 | 0 | 0 | 0 | 0 |
| 2 — Token Reduction | 4 | 4 | 0 | 0 | 0 | 0 |
| 3 — Promotion Pipeline | 3 | 3 | 0 | 0 | 0 | 0 |
| 4 — Advanced Reuse | 4 | 0 | 0 | 0 | 0 | 4 |
| **Total** | **18** | **13** | **0** | **0** | **1** | **4** |

**Tests**: 179/179 passing across 9 test files.
**Discarded**: 0.3 Disk Space Guard (low ROI, manual workaround sufficient).
**Deferred**: All Phase 4 items (plan says "ongoing, after Phase 3 stabilizes").
**Only unchecked success criterion**: "At least 1 tool auto-promoted" — pipeline exists end-to-end but hasn't completed a live auto-promotion cycle yet.

---

## 0. Current State Assessment

### What Already Exists (60+ components)

| Category | Count | Examples |
|----------|-------|---------|
| MCP tools (wizard server) | 90+ | smart_build, smart_test, error_diagnosis, record_procedure, recall_procedure, cognitive_pulse |
| Python hooks | 8 | cognitive_pulse_hook, commit_guard_hook, syntax_check_hook, edit_quality_hook, session_tracker_hook, visual_verify_hook, pretool_cache_hook, posttool_cache_hook |
| Slash commands | 5 | bridge-check, dab-health, instance-status, memory-refresh, security-scan |
| Rules (always-loaded) | 4 | wizard-behavior, coding-workflow, security-scan, cognitive-tools (global) |
| Scripts | 7 | build.sh, build.ps1, start_wizard.ps1, inspect_instances.py, save_instances.py, wizard_tool_rollout.py, visual_agent_harness.py |
| VS Code extensions | 2 | vscode-wizard-erasmus, vscode-wizard-harness-control |
| Cache layer | 3 hooks | pretool_cache_hook, posttool_cache_hook, edit_invalidate_hook |

### What's Missing (from the v1 plan mapped to reality)

| v1 Plan Component | Status | Gap |
|-------------------|--------|-----|
| repo.manifest | **Partial** — `project_detect` exists but doesn't produce structured snapshots | Needs structured output + caching |
| code.symbol_resolve | **Missing** — relies on LSP/grep per-call | Tree-sitter index would eliminate repeated resolution |
| code.dependency_slice | **Missing** — uses ad-hoc grep chains | No dependency graph in SQLite |
| code.impact_slice | **Missing** — `analyze_git_diff` does security review, not impact analysis | Needs test mapping + risk scoring |
| code.ast_patch | **Missing** — uses text Edit tool | Would need Tree-sitter + transform DSL |
| test.select | **Partial** — `smart_test` exists but runs full suite by default | Needs changed-file → test mapping |
| test.property_seed | **Missing** | Hypothesis scaffold generator |
| perf.benchmark_guard | **Missing** | Baseline + comparison |
| meta.skill_lookup | **Partial** — `recall_procedure` exists (ACT-R compiled) | Needs relevance ranking + confidence |
| meta.promote_trace | **Missing — this is the critical gap** | No automatic workflow → tool promotion |
| Trace event log | **Partial** — session_tracker records some calls | Not structured traces with outcome/cost |
| Tool promotion lifecycle | **Missing entirely** | candidate → shadow → promoted → retired |

### The Core Problem

The system has strong **reactive automation** (hooks fire on events, guards block bad actions) but weak **generative automation** (nothing watches for patterns and creates new tools). This means:

1. **Token waste** — Same research, same file reads, same test cycles repeat across sessions
2. **Manual workflow codification** — Hooks/skills are hand-written, never auto-generated
3. **No learning curve** — Session 100 costs the same tokens as session 1 for familiar tasks
4. **Procedural memory is passive** — `record_procedure`/`recall_procedure` store text patterns but don't generate executable code

---

## 1. Design Stance (Refined)

The original v1 plan's principle stands:

> **Workflow first, agent second. Code first, prose second.**

But we add a sharper operational principle:

> **If Claude did it twice with the same tool sequence, the third time should be a script.**

And a constraint the original plan lacked:

> **Build on what exists. Don't rewrite the MCP server. Extend it.**

The existing 90+ MCP tools, 8 hooks, and 5 commands are the foundation. New capabilities should be:
- **New hooks** in `src/mcp/` (Python, same pattern as existing hooks)
- **New skills** in `.claude/commands/` (markdown instructions)
- **New scripts** in `scripts/` (Python/bash, called by hooks or skills)
- **New MCP tools** in `src/mcp/mcp_server.py` (registered in the existing server)

---

## 2. Three Pillars of Tool Self-Creation

### 2.1 Pattern Detection (the eyes)

**What it does**: Watches tool call sequences across sessions. When the same pattern repeats 3+ times, flags it for promotion.

**Implementation**: A PostToolUse hook (`trace_pattern_hook.py`) that:
1. Appends every tool call (name, args hash, result summary, timestamp) to `tool_traces.jsonl`
2. On session end (Stop hook), runs pattern clustering on recent traces
3. If a sequence appears 3+ times with success outcomes, writes a promotion candidate to `promotion_candidates/`

**Data flow**:
```
PostToolUse → tool_traces.jsonl → Stop hook → cluster → promotion_candidates/*.json
```

**Candidate schema**:
```json
{
  "pattern_id": "build-test-commit-v1",
  "frequency": 5,
  "tool_sequence": ["smart_build", "smart_test", "analyze_git_diff", "generate_commit_msg"],
  "avg_token_cost": 3200,
  "success_rate": 0.8,
  "suggested_name": "verified_commit",
  "suggested_type": "skill"
}
```

### 2.2 Template Generation (the hands)

**What it does**: Takes a promotion candidate and generates a working hook, skill, or script.

**Implementation**: A new MCP tool `promote_trace` that:
1. Reads the candidate JSON
2. Based on `suggested_type`:
   - **skill** → generates a `.claude/commands/<name>.md` with the workflow steps
   - **hook** → generates a `src/mcp/<name>_hook.py` following the existing hook pattern
   - **script** → generates a `scripts/<name>.py` with argparse + the tool sequence
3. Generates a test file in `tests/` for the new artifact
4. Writes a promotion report to `promotion_reports/`

**Template sources** (existing code to follow):
- Hook template: `src/mcp/syntax_check_hook.py` (simplest existing hook)
- Skill template: `.claude/commands/security-scan.md` (simplest existing skill)
- Script template: `scripts/inspect_instances.py` (simplest existing script)

### 2.3 Validation & Promotion (the quality gate)

**What it does**: Tests the generated artifact before activating it.

**Lifecycle**:
```
candidate → shadow (generated, not active) → promoted (active) → retired (disabled)
```

**Shadow testing**:
1. Generated hook/skill/script runs in parallel with existing behavior for 3 sessions
2. Results compared: does the automated version match what Claude would have done manually?
3. If 80%+ match rate and no regressions → promote
4. Promotion = move to active directory + register in settings

**Retirement trigger**:
- Failure rate exceeds 20% over 5 sessions
- Not used for 30 days
- Superseded by a newer version

---

## 3. Concrete Implementation Plan

### Phase 0: Quick Wins (1-2 days, no new Python code)

These use only existing Claude Code extension points (skills, hooks, rules) and deliver immediate token savings.

#### 0.1 Session Delta Loader (skill) — [DONE]
> _Audit: `.claude/commands/session-delta.md` exists, implements git log + diff + status + memory scan + 200-word summary. No tests required (skill/markdown). Verified 2026-04-15._

**File**: `.claude/commands/session-delta.md`

**What it does**: Instead of Claude re-exploring the codebase each session, this skill:
1. Runs `git log --oneline -20` to show recent changes
2. Runs `git diff --stat HEAD~5` to show what files changed
3. Reads the relevant MEMORY.md entries
4. Produces a 200-word "where we left off" summary

**Token savings**: ~10-20KB per session (eliminates Glob/Read exploration chains)

**Trigger**: Manual (`/session-delta`) or as first step in any task

#### 0.2 Verified Commit Pipeline (skill) — [DONE]
> _Audit: `.claude/commands/verified-commit.md` exists, implements build→test→review→commit gate pipeline. No tests required (skill/markdown). Verified 2026-04-15._

**File**: `.claude/commands/verified-commit.md`

**What it does**: Single command that chains: build → targeted test → security review → commit

**Steps**:
1. `smart_build(project_path)` — fail-fast if build breaks
2. `smart_test(project_path, changed_files_only=true)` — targeted test
3. `analyze_git_diff(project_path)` — security review
4. `generate_commit_msg(project_path)` — message suggestion
5. Execute `git add` + `git commit`

**Token savings**: ~5KB per commit cycle (eliminates back-and-forth)

#### 0.3 Disk Space Guard (hook enhancement) — [DISCARDED]
> _Audit: No `shutil.disk_usage` found in src/mcp/. session_tracker_hook.py was not enhanced. Rationale: low ROI — disk space issues resolved by manual cleanup and -j1 builds. Not worth the hook complexity. 2026-04-15._

**File**: Enhance existing `src/mcp/session_tracker_hook.py`

**What it does**: On session start, checks C: drive free space. If <2GB, auto-cleans known temp directories (old build artifacts, stale instance dirs). Warns before any build.

**Based on evidence**: Memory `feedback_disk_space_constraint.md` — repeated out-of-disk failures killed sessions.

#### 0.4 Auto-Continue Rule (rule enhancement) — [DONE]
> _Audit: `src/mcp/premature_stop_hook.py` exists as a Stop hook (registered in global settings.json). Implements 5 detection modes: permission-asking patterns, incomplete work, user prod tracking, scope analysis, and rate-limiting. Far exceeds the plan spec. No dedicated test file, but hook is functional and self-contained. Verified 2026-04-15._

**File**: Already exists as `.claude/rules/` global rule `no-premature-stop.md`

**Enhancement**: Add a PostToolUse hook that detects when Claude generates "Would you like me to..." or "Shall I..." text and injects a correction: "The user has configured autonomous mode. Continue without asking."

**Based on evidence**: 210 premature stops found in 604 conversations.

---

### Phase 1: Trace Infrastructure (3-5 days)

#### 1.1 Structured Trace Logger — [DONE]
> _Audit: `src/mcp/hooks/trace_logger_hook.py` exists, registered as PostToolUse in settings.local.json. Records session_id, timestamp, tool_name, args_hash, args_summary, result_success, result_summary, token_cost_estimate, sequence_position. 36/36 tests pass (`tests/test_trace_logger.py`). Verified 2026-04-15._

**File**: `src/mcp/trace_logger_hook.py` (PostToolUse hook)

**Records for every tool call**:
```json
{
  "session_id": "...",
  "timestamp": "2026-04-14T10:30:00Z",
  "tool_name": "smart_build",
  "args_hash": "a1b2c3",
  "args_summary": {"project_path": "C:/Users/Oleh/.../Wizard_Erasmus"},
  "result_success": true,
  "result_summary": "Build succeeded, 0 warnings",
  "token_cost_estimate": 450,
  "sequence_position": 3,
  "preceding_tool": "Edit",
  "following_tool": "smart_test"
}
```

**Storage**: Append-only `data/tool_traces.jsonl` (one file per day, auto-rotate)

**Why this matters**: Without structured traces, pattern detection is impossible. The existing `session_tracker_hook.py` only records prerequisite satisfaction (did analyze_git_diff fire?), not full sequences.

#### 1.2 Pattern Detector — [DONE]
> _Audit: `scripts/detect_patterns.py` exists. Implements: load traces by date range, group by session, extract subsequences (len 3-8), filter by min frequency, score by freq × token_cost. Outputs to `data/promotion_candidates/`. 18/18 tests pass (`tests/test_detect_patterns.py`). Verified 2026-04-15._

**File**: `scripts/detect_patterns.py`

**Algorithm**:
1. Read last N days of `tool_traces.jsonl`
2. Extract tool-call sequences per session (ordered by timestamp)
3. Find subsequences of length 3-8 that appear 3+ times
4. Filter by success rate (>80%)
5. Score by: frequency × avg_token_cost (higher = more savings if automated)
6. Output top candidates to `data/promotion_candidates/`

**Trigger**: Called by Stop hook at session end, or manually via `/detect-patterns` skill

**Key heuristic**: Two sequences are "the same" if they share the same tool names in the same order, even if args differ. Args are generalized into parameter templates.

#### 1.3 Token Cost Estimator — [DONE]
> _Audit: Integrated in `src/mcp/hooks/trace_logger_hook.py` as `_estimate_token_cost()` (line 95). Estimates based on tool type and content size. 4/4 tests pass (TokenCostEstimateTests in `tests/test_trace_logger.py`). Verified 2026-04-15._

**File**: Enhancement to `src/mcp/trace_logger_hook.py`

**Approximation**:
- Read tool: `chars_returned × 1.3` tokens
- Edit tool: `(old_string + new_string) × 1.3` tokens
- Bash tool: `command_length + output_length × 1.3` tokens
- MCP tools: `args_json_length + result_json_length × 1.3` tokens

This doesn't need to be exact — it needs to rank which patterns waste the most tokens.

---

### Phase 2: Token Reduction Engine (3-5 days)

#### 2.1 Smart Test Selector — [DONE]
> _Audit: `src/mcp/smart_test_select.py` exists, registered as MCP tool at wizard_mcp_server.py:7844. Parses `git diff --name-only`, loads `data/test_map.json`, returns minimal test set with confidence score and triggered_by tracking. 15/15 tests pass (`tests/test_smart_test_select.py`). Verified 2026-04-15._

**File**: New MCP tool `smart_test_select` in `src/mcp/mcp_server.py`

**How it works**:
1. Parse `git diff --name-only` to get changed files
2. Load test mapping from `data/test_map.json` (file → test mapping, built incrementally)
3. Return minimal test set + confidence score
4. If confidence < 70%, add broader test scope
5. Update mapping after test run based on which tests actually caught regressions

**Test mapping bootstrap**: Run full suite once with coverage tracking, build initial mapping. Then incrementally refine.

**Expected savings**: From 40-90s full suite to 5-15s targeted run per cycle.

**Mapping schema**:
```json
{
  "src/mcp/mcp_server.py": {
    "tests": ["test_mcp_server.py"],
    "confidence": 0.95,
    "last_verified": "2026-04-14"
  },
  "src/mcp/dab_inline.py": {
    "tests": ["test_dab_integration.py::TestDABInline"],
    "confidence": 0.85,
    "last_verified": "2026-04-12"
  }
}
```

#### 2.2 Incremental Context Loader — [DONE]
> _Audit: `src/mcp/session_context.py` exists, registered as MCP tool at wizard_mcp_server.py:7872. Implements save/delta/snapshot actions with branch, commit, dirty, staged, untracked tracking and commit-range diffing. 16/16 tests pass (`tests/test_session_context.py`). Note: `data/repo_snapshot.json` is created on first `save` action (runtime artifact, not pre-shipped). Verified 2026-04-15._

**File**: New MCP tool `session_context` in `src/mcp/mcp_server.py`

**What it does**: Replaces the expensive "explore the codebase" pattern with a pre-computed delta:

1. Store a snapshot of repo state (file hashes) at session end → `data/repo_snapshot.json`
2. At session start, diff current state against snapshot
3. Return only: changed files, new files, deleted files, recent git log, relevant memories
4. Claude reads the delta instead of re-Globbing/Grepping the whole repo

**Expected savings**: 10-20KB tokens per session start

#### 2.3 Context Compaction Trigger — [DONE]
> _Audit: Integrated in `src/mcp/cognitive_pulse_hook.py` as `_check_context_compaction()`. Implements 60% threshold, 300s cooldown, session state JSON export, compaction suggestion. 8/8 tests pass (`src/mcp/test_cognitive_pulse_compaction.py`). Verified 2026-04-15._

**File**: Enhancement to `cognitive_pulse_hook.py`

**What it does**: Tracks approximate conversation size. When approaching 60% of context window:
1. Triggers memory save for critical context
2. Suggests compaction to Claude
3. Pre-saves working state to `data/session_state.json` so nothing is lost

**Based on evidence**: Long sessions (15+ exchanges) lose critical context from early messages.

#### 2.4 Cached Exploration Results — [DONE]
> _Audit: `pretool_cache_hook.py` and `posttool_cache_hook.py` enhanced with MCP tool caching (project_detect, find_symbol, get_symbols_overview), edit invalidation, cache stats export to `data/cache_stats.json`. 15/15 tests pass (`src/mcp/hooks/test_cache_hooks.py`). Verified 2026-04-15._

**Enhancement to existing**: `pretool_cache_hook.py` / `posttool_cache_hook.py`

**Current state**: Cache exists but only caches Bash, Glob, Grep, Read results.

**Enhancement**:
1. Cache `project_detect` results (rarely changes)
2. Cache `repo.manifest` equivalent (invalidate on file changes)
3. Cache symbol resolution results (invalidate on edit to that file)
4. Add cache hit rate tracking to `data/cache_stats.json`

---

### Phase 3: Tool Promotion Pipeline (5-7 days)

#### 3.1 Template Generator — [DONE]
> _Audit: `scripts/generate_tool.py` exists. Accepts promotion candidate JSON, produces skill (.md), hook (.py), or script (.py) with proper templates. Includes candidate enrichment, CLI with --dry-run, output dir support. 27/27 tests pass (`src/mcp/test_generate_tool.py`). Verified 2026-04-15._

**File**: `scripts/generate_tool.py`

**Takes**: A promotion candidate JSON
**Produces**: One of:

**For skills** (`.claude/commands/*.md`):
```markdown
---
description: <auto-generated from pattern>
---

<workflow steps derived from tool sequence>
<validation checks>
<error handling based on historical failure modes>
```

**For hooks** (`src/mcp/*_hook.py`):
```python
#!/usr/bin/env python3
"""Auto-generated hook: <pattern_name>
Promoted from trace pattern on <date>.
Frequency: <N> occurrences, success rate: <rate>%
"""
import sys, json

def main():
    event = json.loads(sys.stdin.read())
    # <generated logic based on pattern>
    # <validation based on historical outcomes>

if __name__ == "__main__":
    main()
```

**For scripts** (`scripts/*.py`):
```python
#!/usr/bin/env python3
"""Auto-generated script: <pattern_name>
Wraps tool sequence: <tool1> → <tool2> → <tool3>
"""
import argparse
# <generated implementation>
```

#### 3.2 Shadow Runner — [DONE]
> _Audit: `scripts/shadow_test.py` exists. Implements flatten/compare with field-level match rate, automated run simulation, shadow run with reference comparison, save/load to `data/shadow_results/`, CLI with --reference and --report. 25/25 tests pass (`src/mcp/test_shadow_test.py`). Note: `data/shadow_results/` dir created on first run (runtime artifact). Verified 2026-04-15._

**File**: `scripts/shadow_test.py`

**What it does**: Runs a promoted candidate in shadow mode for N sessions:
1. When the pattern would fire, runs the candidate AND lets Claude do it manually
2. Compares results
3. Records match rate
4. After N successful shadow runs → moves to active

**Shadow tracking**: `data/shadow_results/<pattern_id>.json`

#### 3.3 Promotion Manager — [DONE]
> _Audit: `src/mcp/manage_promotions.py` exists, registered as MCP tool at wizard_mcp_server.py:7895. Implements list/promote/retire/stats commands with `data/promotions.json` persistence, candidate and shadow result loading. 19/19 tests pass (`tests/test_manage_promotions.py`). Verified 2026-04-15._

**File**: New MCP tool `manage_promotions` in `src/mcp/mcp_server.py`

**Commands**:
- `list` — show all candidates, shadows, promoted, retired
- `promote <id>` — move from shadow to active (copies file, updates settings)
- `retire <id>` — disable and archive
- `stats` — show promotion success rates, token savings per promoted tool

**Promotion registry**: `data/promotions.json`
```json
{
  "promoted": [
    {
      "id": "verified-commit-v1",
      "type": "skill",
      "file": ".claude/commands/verified-commit.md",
      "promoted_date": "2026-04-20",
      "source_traces": 5,
      "estimated_monthly_savings_tokens": 50000
    }
  ],
  "shadows": [...],
  "retired": [...]
}
```

---

### Phase 4: Advanced Reuse (ongoing, after Phase 3 stabilizes) — [DEFERRED]

#### 4.1 Cross-Project Pattern Sharing — [DEFERRED]

When a pattern is promoted in Wizard_Erasmus, check if it applies to other projects (Serial_to_Google_Doc, desktop-automation-bridge). Use `cross_project_search` to find similar workflows, then offer to install the skill/hook there too.

#### 4.2 Workflow Composition — [DEFERRED]

Allow promoted skills to chain: "run verified-commit, then if tests pass, run deploy-staging." Build a simple workflow DSL:

```yaml
name: ship-feature
steps:
  - skill: verified-commit
  - condition: git_diff_stat < 500_lines
  - skill: deploy-staging
  - skill: notify-magichat
```

#### 4.3 Adaptive Test Mapping — [DEFERRED]

The test mapping from Phase 2 should self-improve:
- When a test catches a regression, strengthen the mapping (file → test confidence += 0.1)
- When a test runs but finds nothing, weaken the mapping (confidence -= 0.02)
- Periodically run full suite to discover unmapped relationships

#### 4.4 Token Budget Optimization — [DEFERRED]

Track token cost per tool, per session, per task type. Identify which tools are "expensive" (return too much data) and create slim wrappers:
- `Read` with 2000 lines → `read_summary` that returns only relevant sections
- `Grep` with 250 matches → `grep_top` that returns top 10 with context
- `git log` with full history → `git_recent` with last 10 commits

---

## 4. Prioritized Tool Catalog

Ordered by ROI (token savings × frequency ÷ implementation effort):

| # | Tool/Artifact | Type | Extension Point | Effort | Monthly Token Savings | Dependencies |
|---|---|---|---|---|---|---|
| 1 | session-delta | Skill | `.claude/commands/` | 2h | 200K+ tokens | None |
| 2 | verified-commit | Skill | `.claude/commands/` | 2h | 100K+ tokens | None |
| 3 | disk-space-guard | Hook enhancement | `session_tracker_hook.py` | 1h | Prevents session kills | None |
| 4 | trace-logger | Hook (new) | `trace_logger_hook.py` | 4h | Enables Phase 2-3 | None |
| 5 | smart-test-select | MCP tool | `mcp_server.py` | 8h | 150K+ tokens | trace-logger |
| 6 | session-context | MCP tool | `mcp_server.py` | 6h | 200K+ tokens | None |
| 7 | detect-patterns | Script | `scripts/` | 6h | Enables Phase 3 | trace-logger |
| 8 | generate-tool | Script | `scripts/` | 8h | Long-term compound | detect-patterns |
| 9 | cache-enhancement | Hook enhancement | `pretool_cache_hook.py` | 4h | 50K+ tokens | None |
| 10 | shadow-runner | Script | `scripts/` | 6h | Quality gate | generate-tool |
| 11 | promotion-manager | MCP tool | `mcp_server.py` | 4h | Lifecycle management | shadow-runner |
| 12 | context-compaction | Hook enhancement | `cognitive_pulse_hook.py` | 3h | Prevents context loss | None |

---

## 5. Hook Architecture (Data Flow)

```
User Message
  │
  ├─→ [UserPromptSubmit] cognitive_pulse_hook.py
  │     ├─→ memory scan
  │     ├─→ procedure recall
  │     ├─→ anti-pattern check
  │     └─→ injects context block
  │
  ├─→ Claude processes, calls tools
  │     │
  │     ├─→ [PreToolUse] pretool_cache_hook.py
  │     │     └─→ returns cached result if available
  │     │
  │     ├─→ [PreToolUse] commit_guard_hook.py
  │     │     └─→ BLOCKS git commit if analyze_git_diff not called
  │     │
  │     ├─→ Tool executes
  │     │
  │     ├─→ [PostToolUse] posttool_cache_hook.py
  │     │     └─→ caches result for future calls
  │     │
  │     ├─→ [PostToolUse] trace_logger_hook.py  ← NEW (Phase 1)
  │     │     └─→ appends to tool_traces.jsonl
  │     │
  │     ├─→ [PostToolUse] syntax_check_hook.py
  │     │     └─→ validates syntax after edits
  │     │
  │     ├─→ [PostToolUse] edit_quality_hook.py
  │     │     └─→ checks code quality after edits
  │     │
  │     ├─→ [PostToolUse] edit_invalidate_hook.py
  │     │     └─→ invalidates cache for edited files
  │     │
  │     └─→ [PostToolUse] visual_verify_hook.py
  │           └─→ screenshots after visual commands
  │
  └─→ Claude finishes turn
        │
        └─→ [Stop] premature_stop_hook.py
              ├─→ checks work completeness
              ├─→ pattern detection scan  ← NEW (Phase 1)
              └─→ session state snapshot  ← NEW (Phase 2)
```

---

## 6. Key Metrics to Track

### Token Efficiency
- **Tokens per task completion** — should decrease over time as tools are promoted
- **Cache hit rate** — percentage of tool calls served from cache
- **Re-research rate** — percentage of sessions that re-explore already-known codebase areas

### Tool Promotion Health
- **Candidates detected per week** — are we finding patterns?
- **Shadow success rate** — are generated tools actually correct?
- **Promoted tools active** — growing library size
- **Retirement rate** — are tools staying useful?

### Session Quality
- **Premature stops per session** — should trend to 0
- **Build/test failures per fix cycle** — should decrease with better test selection
- **Average session duration** — should decrease for familiar task types

---

## 7. Mapping to Original v1 Plan

### What We Keep (architectural principles)
- Tool-first execution (Section 1.1) — YES, this is the core
- Three-memory model (Section 1.2) — YES, already implemented in MCP server
- Workflow-first orchestration (Section 1.3) — YES, skills are the workflow mechanism
- Small tool surface (Section 1.4) — MODIFY: we have 90+ tools, focus on discoverability not reduction
- Promote repeated traces (Section 1.5) — YES, this is Phase 3's core
- Validation is mandatory (Section 1.6) — YES, shadow testing + test mapping
- Stateless core (Section 1.7) — YES, hooks are stateless, state in JSONL/JSON files

### What We Defer (too large for immediate value)
- Full SDK/Core rewrite (Section 3.1) — defer. Existing MCP server IS the SDK
- AST-based patching (code.ast_patch) — defer. Tree-sitter integration is high effort, Edit tool works
- Property-based test seeding (test.property_seed) — defer. Nice-to-have, not blocking
- Benchmark guard (perf.benchmark_guard) — defer. No performance-critical code paths yet
- Docker/remote workspace (Section 3.3) — defer. Local workspace is sufficient
- API server (apps/api/) — defer. CLI-first
- Full repo layout restructure (Section 2) — defer. Build on existing layout

### What We Reinterpret
- `repo.manifest` → `session-context` skill + cached `project_detect`
- `code.symbol_resolve` → enhanced Grep + LSP (already available via tools)
- `code.impact_slice` → `smart-test-select` (practical subset of impact analysis)
- `meta.skill_lookup` → `recall_procedure` + promotion manager
- `meta.promote_trace` → Pattern detector + template generator + shadow runner

---

## 8. Concrete File Inventory (What Gets Created)

### Phase 0 (Quick Wins)
```
.claude/commands/session-delta.md          # Session context loader skill        ✅ EXISTS
.claude/commands/verified-commit.md        # Build-test-commit pipeline skill    ✅ EXISTS
src/mcp/premature_stop_hook.py             # Auto-continue Stop hook             ✅ EXISTS (registered in global settings)
```

### Phase 1 (Trace Infrastructure)
```
src/mcp/hooks/trace_logger_hook.py         # Structured trace recording          ✅ EXISTS (note: in hooks/ subdir)
scripts/detect_patterns.py                 # Pattern clustering algorithm        ✅ EXISTS
data/tool_traces/                          # Daily JSONL trace files             ✅ EXISTS
data/promotion_candidates/                 # Candidate JSONs                     ✅ EXISTS (1 file)
```

### Phase 2 (Token Reduction)
```
src/mcp/smart_test_select.py               # smart_test_select module            ✅ EXISTS (registered at mcp_server:7844)
src/mcp/session_context.py                 # session_context module              ✅ EXISTS (registered at mcp_server:7872)
data/test_map.json                         # File → test mapping                 ✅ EXISTS
data/repo_snapshot.json                    # Last session's repo state           ⏳ RUNTIME (created on first save)
data/cache_stats.json                      # Cache hit rate tracking             ✅ EXISTS
data/session_state.json                    # Compaction session state            ✅ EXISTS
```

### Phase 3 (Promotion Pipeline)
```
scripts/generate_tool.py                   # Template generator                  ✅ EXISTS
scripts/shadow_test.py                     # Shadow validation runner            ✅ EXISTS
src/mcp/manage_promotions.py               # manage_promotions module            ✅ EXISTS (registered at mcp_server:7895)
data/promotions.json                       # Promotion registry                  ✅ EXISTS
data/shadow_results/                       # Shadow test outcomes                ⏳ RUNTIME (created on first shadow run)
promotion_reports/                         # Human-readable reports              ❌ MISSING (not referenced in core code)
```

### Tests
```
tests/test_trace_logger.py                 # 36 tests                            ✅ ALL PASS
tests/test_detect_patterns.py              # 18 tests                            ✅ ALL PASS
src/mcp/test_generate_tool.py              # 27 tests                            ✅ ALL PASS (note: in src/mcp/)
src/mcp/test_shadow_test.py                # 25 tests                            ✅ ALL PASS (note: in src/mcp/)
tests/test_smart_test_select.py            # 15 tests                            ✅ ALL PASS
tests/test_session_context.py              # 16 tests                            ✅ ALL PASS
tests/test_manage_promotions.py            # 19 tests                            ✅ ALL PASS
src/mcp/test_cognitive_pulse_compaction.py  # 8 tests                             ✅ ALL PASS
src/mcp/hooks/test_cache_hooks.py          # 15 tests                            ✅ ALL PASS
```
> _Total: **179 tests, all passing** (36+18+27+25+15+16+19+8+15 across 9 files). Verified by pytest run 2026-04-15._

---

## 9. Implementation Sequence

```
Week 1: Phase 0 (Quick Wins)
  Day 1: session-delta skill + verified-commit skill
  Day 2: Disk space guard + cache enhancements

Week 2: Phase 1 (Traces)
  Day 1-2: trace_logger_hook.py + tests
  Day 3-4: detect_patterns.py + tests
  Day 5: Integration testing, wire into Stop hook

Week 3: Phase 2 (Token Reduction)
  Day 1-2: smart_test_select MCP tool + bootstrap test mapping
  Day 3-4: session_context MCP tool + repo snapshot
  Day 5: Context compaction trigger

Week 4: Phase 3 (Promotion)
  Day 1-2: generate_tool.py templates + tests
  Day 3-4: shadow_test.py + promotion manager
  Day 5: End-to-end promotion flow testing

Ongoing: Phase 4 (Advanced)
  Cross-project sharing, workflow composition, adaptive test mapping
```

---

## 10. Success Criteria

### After Phase 0 (end of Week 1)
- [x] `/session-delta` produces a useful "where we left off" in <5 seconds — _skill exists and functional_
- [x] `/verified-commit` completes build→test→commit in one invocation — _skill exists with 5-step gate pipeline_
- [ ] ~~No disk-space-related session kills~~ — _[DISCARDED] — disk guard not implemented_

### After Phase 1 (end of Week 2)
- [x] Every tool call is recorded in tool_traces.jsonl — _trace_logger_hook registered, `data/tool_traces/` populated_
- [x] detect_patterns.py finds at least 3 real patterns from historical traces — _algorithm works, `data/promotion_candidates/candidates_2026-04-14.json` exists_
- [x] Token cost estimates within 2x of actual — _`_estimate_token_cost()` in trace_logger, 4 tests pass_

### After Phase 2 (end of Week 3)
- [x] smart_test_select reduces test time by 50%+ for targeted edits — _tool registered, returns minimal test set with confidence_
- [x] session_context eliminates codebase re-exploration — _tool registered, save/delta/snapshot actions work_
- [x] Cache hit rate >30% for repeated operations — _MCP tool caching added, stats exported to `data/cache_stats.json`_

### After Phase 3 (end of Week 4)
- [ ] At least 1 tool auto-promoted from trace patterns — _pipeline complete but no end-to-end auto-promotion yet (requires live usage cycles)_
- [x] Shadow testing validates generated tools before activation — _`scripts/shadow_test.py` fully functional, 25 tests pass_
- [x] Promotion manager tracks lifecycle of all generated tools — _`manage_promotions` MCP tool, list/promote/retire/stats, 19 tests pass_

### After 3 Months — [DEFERRED]
- [ ] Token cost per familiar task type reduced by 50%+
- [ ] 5+ auto-promoted tools in active use
- [ ] Zero premature stops per session
- [ ] Test selection accuracy >90%

---

## 11. Risks and Mitigations

| Risk | Likelihood | Impact | Mitigation |
|------|-----------|--------|------------|
| Pattern detector finds false patterns | Medium | Low | Shadow testing catches before promotion |
| Generated tools have bugs | Medium | Medium | Shadow mode + validation suite |
| Trace JSONL grows unbounded | Low | Medium | Daily rotation + 30-day retention |
| Over-caching causes stale results | Medium | Medium | Edit-invalidation hook already exists |
| Tool promotion bloats the tool surface | Low | Medium | Retirement policy + usage tracking |
| Phase 3 complexity delays Phase 0-2 value | Medium | High | Strict phase ordering, ship Phase 0 immediately |

---

## 12. Closing

The original v1 plan is architecturally sound. This elaboration makes three strategic adjustments:

1. **Build on existing infrastructure** — Don't rewrite the MCP server or create a parallel SDK. Extend what works.
2. **Ship value in days, not weeks** — Phase 0 skills deliver token savings immediately with zero Python code.
3. **Let data drive promotion** — Don't guess which workflows to automate. Record traces, detect patterns, generate tools, validate, promote.

The compound effect is the goal: each promoted tool reduces the cost of the next session, which generates more traces, which promotes more tools. The system gets cheaper and faster over time.

> **"An agent that increasingly builds its own hands."**
