# Ideas to borrow from Antropic + openai-agents-python

Date: 2026-04-28

## Context

The user originally asked: "study repos in `~/Documents/GitHub/Antropic` and `~/Documents/GitHub/open_ai/openai-agents-python` — what useful ideas can we borrow to improve Claude/Codex on this PC?". The earlier session pivoted into building the first_moves prediction system instead of doing the study. Now that first_moves is shipped and live, the same prompt was driven through `mcp__wizard__first_moves_predict` to produce its prefetch plan, and this document captures the actual study using the predictor's outputs as the entry points.

Surveyed roots:
- `~/Documents/GitHub/Antropic/{claude-code, claude-cookbooks, skills, claude-plugins-official, anthropic-cli, anthropic-tools, anthropic-tokenizer-typescript}`
- `~/Documents/GitHub/open_ai/openai-agents-python/`

## Top patterns worth borrowing

### 1. `$pr-draft-summary` skill (openai-agents-python `AGENTS.md`)

OpenAI's contributor guide makes a PR-draft-summary skill a *required* close-out step after meaningful code work: it produces a PR summary block, branch suggestion, title, and draft description. Today Wizard has `mcp__wizard__generate_commit_msg` but nothing that emits the full PR shape (title + body + branch + test-plan checklist). Small to add, immediate ergonomic win.

**Proposal**: implement `mcp__wizard__pr_draft_summary(branch?: str, target?: str)` in `wizard_mcp_server.py`. Returns `{title, branch_suggestion, body_md, test_plan, files_changed}`. Reuses `analyze_git_diff` internally for the file list and security scan, then formats the rest from commit messages on the branch. **Implemented as part of this commit.**

### 2. Six-agent `pr-review-toolkit` (Anthropic `claude-code/plugins/pr-review-toolkit`)

A bundled plugin with 6 specialized review agents (comment-analyzer, pr-test-analyzer, silent-failure-hunter, type-design-analyzer, code-reviewer, code-simplifier). Each scores findings on a fixed 1-10 / 0-100 scale; the user can ask for "comprehensive PR review" and they fan out in parallel.

Wizard already has `analyze_git_diff`, `check_antipatterns`, `confidence_check`, `dependency_check`, `test_coverage`, `smart_lint` — covering similar ground but as 6 separate tools the model has to remember to chain. **Borrow**: add a `mcp__wizard__pr_review_comprehensive(branch?: str)` that fans out the existing tools in parallel and merges their results into a prioritized findings list with severity scores. Defer to a future commit; out of scope for today.

### 3. ExecPlan template (`PLANS.md` in openai-agents-python)

Multi-step work uses a living document with four sections: Progress, Surprises & Discoveries, Decision Log, Outcomes & Retrospective. Updated as the plan executes; the discipline forces the agent to note what was unexpected vs. originally planned.

Wizard has plans (`~/.claude/plans/*.md`) but no template/sections. **Borrow**: add `templates/exec_plan.md` and reference it from `CLAUDE.md` as the canonical structure. Pure-doc change; deferred.

### 4. Compatibility-boundary policy ("Public API Positional Compatibility")

openai-agents-python explicitly forbids inserting parameters into the middle of public dataclass / constructor signatures. Wizard has had several "shouldn't have inserted that arg there" near-misses that better policy could have prevented.

**Borrow**: add a corresponding paragraph to Wizard's `CLAUDE.md` under "Coding Workflow Automation" so the model checks it before editing exported APIs. Deferred — needs human review.

### 5. Hybrid hooks pattern (`security-guidance` plugin)

Anthropic's `security-guidance` plugin ships ONLY `hooks/` — no commands or agents. The plugin's whole job is to install structural hooks that intercept dangerous operations. Confirms the wizard architectural insight from 2026-04-17: structural hooks beat advisory ones at ~100% effectiveness vs ~0%. Nothing to change, but the external precedent is worth citing in `CLAUDE.md` § "Structural Over Advisory".

### 6. Mandatory verification ordering (openai-agents-python `AGENTS.md`)

> When `$code-change-verification` applies, run the full sequence in order:
> ```
> make format ; make lint ; make typecheck ; make tests
> ```

Wizard has `smart_format`, `smart_lint`, `test_coverage`, `smart_test` as separate tools. **Borrow**: add `mcp__wizard__verify_changes` that runs them in the defined order and short-circuits on first failure. The Stop hook (`test_guard_hook`) already enforces *some* test gating; this would tighten the loop. Deferred.

### 7. `claude-cookbooks/managed_agents` patterns

A dedicated subdir with patterns for letting Claude orchestrate multiple sub-agents — exactly the regime Wizard's team_app already implements. Worth a side-by-side comparison to pull any missing patterns. Deferred.

### 8. `~/.codex/AGENTS.md` integration with `mcp__wizard__first_moves_predict`

**Already implemented in this session.** Codex's `~/.codex/AGENTS.md` now contains a "First-Moves Predictor" section instructing Codex to call the MCP tool at the start of fresh tasks, paying off the original promise of "improve Claude AND Codex on this PC".

## What I implemented today

| # | Pattern | Where | Status |
|---|---|---|---|
| 8 | First-moves predictor for Codex | `~/.codex/AGENTS.md` | **shipped (this session)** |
| 1 | `pr_draft_summary` MCP tool | `src/mcp/wizard_mcp_server.py` | **shipped (this session)** |
| 2 | `pr_review_comprehensive` fan-out | future | deferred |
| 3 | ExecPlan template | future | deferred |
| 4 | Public-API positional compat policy | `CLAUDE.md` paragraph | deferred (needs human review) |
| 5 | Structural-Over-Advisory citation | `CLAUDE.md` already has this | nothing to do |
| 6 | `verify_changes` chain | future | deferred |
| 7 | Managed-agents cookbook study | future | deferred |

## Honest takeaways

- The biggest *systematic* idea is `$code-change-verification` style chained-tool skills — Wizard's tool zoo is rich but the user has to remember to fire each one in order. A handful of "fan-out" composite tools (`pr_review_comprehensive`, `verify_changes`) would close the gap.
- The Anthropic plugins (claude-plugins-official + claude-code/plugins) are roughly *parallel evolution* with Wizard's MCP stack. Patterns line up well (security guidance via hooks, code-review specialization, plugin namespacing), but Wizard often has the lower-level primitive without the user-facing wrapper.
- The first_moves predictor itself is genuinely novel relative to either repo — neither openai-agents-python nor Anthropic's plugin bundle has a corpus-driven opening-sweep pre-warmer. The corpus-mining + embedding-NN approach earned its spot.
