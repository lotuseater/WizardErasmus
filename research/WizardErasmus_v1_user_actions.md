# WizardErasmus v1 — User Actions Required

_Date: 2026-04-14_
_Companion to: WizardErasmus_v1_module_plan_elaborated.md_

This document lists actions that require the user (Oleh) to perform manually because they involve system-level configuration, credential management, permission changes, or decisions that shouldn't be automated.

---

## Phase 0: Quick Wins

### Action 1: Approve new hooks in settings.json

**When**: Before Phase 1 hooks can fire
**What**: After I create `trace_logger_hook.py`, it needs to be registered in `.claude/settings.json` under the hooks section. I can write the file, but you should review and approve the hook configuration.

**Decision needed**: Should trace logging be enabled by default for all sessions, or gated behind an environment variable (e.g., `WIZARD_TRACE_ENABLED=1`)?

**Recommendation**: Enabled by default. The overhead is one JSONL append per tool call (<1ms). Disable only if disk I/O becomes a concern.

---

### Action 2: Create data directories

**When**: Before Phase 1
**What**: The following directories need to exist (I can create them, but listing for awareness):

```
data/tool_traces/           # Daily JSONL trace files
data/promotion_candidates/  # Candidate tool patterns
data/shadow_results/        # Shadow test outcomes
data/repo_snapshot/         # Session state snapshots
promotion_reports/          # Human-readable promotion reports
```

**Decision needed**: Should `data/` be gitignored (session-specific, potentially large) or tracked (shared across machines)?

**Recommendation**: Add `data/tool_traces/` and `data/shadow_results/` to `.gitignore`. Track `data/test_map.json` and `data/promotions.json` (small, valuable across machines).

---

### Action 3: Set token budget preferences

**When**: Phase 2 context compaction
**What**: The context compaction trigger needs to know your preferred thresholds.

**Decision needed**:
- At what context percentage should compaction be suggested? (Default: 60%)
- Should it auto-compact or just warn? (Default: warn only)
- Should it save working state before compaction? (Default: yes)

**Recommendation**: Warn at 60%, auto-save at 70%, suggest compaction at 80%.

---

## Phase 1: Trace Infrastructure

### Action 4: Review first batch of detected patterns

**When**: After 5-10 sessions with trace logging enabled
**What**: `detect_patterns.py` will identify repeated tool sequences. Before any auto-promotion, you should review the first batch of candidates.

**Where to look**: `data/promotion_candidates/*.json`

**What to check**:
- Does the pattern make sense? (Not a coincidence of unrelated tool calls)
- Is the pattern worth automating? (Some sequences are intentionally manual)
- Is the suggested type (skill/hook/script) correct?

**Action**: Mark candidates as `approved`, `rejected`, or `needs_review` in the JSON.

---

### Action 5: Bootstrap test mapping

**When**: Phase 2, before smart_test_select is useful
**What**: Run the full test suite once with coverage tracking to build the initial file → test mapping.

**Command** (I'll prepare this, but you may need to ensure coverage tools are installed):
```bash
cd src/mcp
python -m pytest --cov=. --cov-report=json -v
```

**Decision needed**: Is `pytest-cov` installed? If not, I'll add it to requirements.

---

## Phase 3: Promotion Pipeline

### Action 6: Approve first auto-promoted tool

**When**: When the first tool passes shadow testing
**What**: Review the generated skill/hook/script before it becomes active.

**Where to look**: `promotion_reports/<pattern_id>.md`

**What to check**:
- Generated code is correct and safe
- No security concerns (no shell injection, no secret exposure)
- The tool actually saves time vs manual execution

**Action**: Run `manage_promotions promote <id>` to activate, or `manage_promotions reject <id>` to discard.

---

### Action 7: Configure retention policy

**When**: After 30 days of trace logging
**What**: Decide how long to keep trace data.

**Decision needed**:
- Trace retention: 30 days? 90 days? (Default: 30 days)
- Promotion candidate retention: keep forever? (Default: yes, they're small)
- Shadow results retention: 90 days? (Default: 90 days)

**Recommendation**: 30-day traces, keep candidates forever, 90-day shadow results.

---

## Ongoing / Periodic

### Action 8: Monthly tool health review

**When**: Monthly (suggest first Monday)
**What**: Review promoted tools for staleness.

**Check**:
- Any promoted tool with >20% failure rate → investigate or retire
- Any promoted tool unused for 30 days → consider retiring
- Any pattern detected 5+ times but not yet promoted → review for promotion

**Where to look**: Run `/tool-health` skill (created in Phase 3)

---

### Action 9: Cross-project tool sharing decisions

**When**: When a tool is promoted in Wizard_Erasmus that might help other projects
**What**: Decide whether to install the skill/hook in other project directories.

**Projects to consider**:
- `Serial_to_Google_Doc` — C++ migration, similar build/test patterns
- `Serial_to_Google_Doc_topdown` — Python testing, similar test selection needs
- `desktop-automation-bridge` — DAB testing, similar visual verification patterns

**Action**: I'll suggest cross-project installations; you approve per-project.

---

## One-Time Setup (if not already done)

### Action 10: Ensure Python dependencies for new tools

**When**: Before Phase 1 implementation
**What**: The following Python packages may be needed:

```
pytest-cov          # Test coverage for test mapping bootstrap
```

Most other dependencies (json, pathlib, hashlib, collections) are stdlib.

**Check**: `pip list | grep pytest-cov`

---

## Summary

| # | Action | Phase | Effort | Blocking? |
|---|--------|-------|--------|-----------|
| 1 | Approve hook config | 0 | 2 min | Yes |
| 2 | Create data dirs | 1 | 1 min | Yes (I can do this) |
| 3 | Set token thresholds | 2 | 2 min | No (has defaults) |
| 4 | Review pattern candidates | 1+ | 10 min | Yes (first time only) |
| 5 | Bootstrap test mapping | 2 | 5 min | Yes |
| 6 | Approve first promotion | 3 | 10 min | Yes (first time only) |
| 7 | Configure retention | 1+ | 2 min | No (has defaults) |
| 8 | Monthly tool review | Ongoing | 15 min/month | No |
| 9 | Cross-project sharing | 4 | 5 min/decision | No |
| 10 | Install pytest-cov | 2 | 1 min | Only for Phase 2 |

**Total user effort**: ~30 minutes for initial setup, ~15 minutes/month ongoing.

Everything else is automated.
