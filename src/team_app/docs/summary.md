# Team App Summary

Date: 2026-04-02

## Bottom line

The Team App model is worth keeping.
The main opportunity is not a role redesign; it is making the current Erasmus/Fenrus/Worker system easier to start safely, supervise while running, and understand when something is blocked.

## What most needs improvement

1. Startup and safe-first-run UX
   - launcher choice, trust state, and governed versus local execution paths are still too implicit

2. Live runtime legibility
   - blocked, paused, trust, MCP, and recovery states are not visible enough without reading chat or raw terminals

3. Mixed-language and launch boundaries
   - Team App launch behavior spans `app_window.cpp`, `agent_process.cpp`, Python helpers, test launchers, and bridge setup paths
   - those paths need one explicit launch inventory and clearer JSON contracts

4. Security Governor coverage
   - the product should clearly distinguish normal runtime failures from policy denials, hard-block denials, and approval-required paths

5. Maintainability
   - orchestration logic is spread across the window layer and process layer, which raises support and refactor cost

## What external research supports

- keep the orchestrator-reviewer-worker model
- prefer bounded parallelism over deeper nesting by default
- treat human review, pause, and resume as first-class runtime states
- improve observability before adding more autonomy

## Best first implementation slice

1. Add a visible incident panel and explicit resume or trust actions.
2. Show each agent's assignment, status reason, and latest meaningful update.
3. Publish one canonical launch and JSON-boundary inventory.
4. Surface Security Governor verdicts in operator-facing language.

## Canonical docs to read next

- `research/multi_agent_collaboration_patterns.md`
- `research/live_collaboration_and_runtime_recovery_ux.md`
- `research/pre_run_setup_and_onboarding_ux.md`
- `research/02-mixed-language-and-maintainability-findings.md`
- `research/02-execution-boundary-audit.md`
- `plans/cross_cutting_improvement_backlog.md`
