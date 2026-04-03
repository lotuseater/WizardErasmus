# Team App Docs

Date: 2026-04-02

This directory under `src/team_app/docs` is the source-of-truth docs set for Team App research and planning.

Important pathing note:

- `src/team_app/docs` is the repo path that should be reviewed, staged, and committed.
- `build/src/team_app/docs` is a non-canonical build copy under `build/`; handle it with the `ignore`/`prune`/`regenerate from source docs` policy in [build_copy_policy.md](build_copy_policy.md), not by editing the build copy directly.

No runtime code was changed as part of this documentation pass.

## Read Order

1. `research/multi_agent_collaboration_patterns.md`
2. `research/team_app_internal_architecture_and_boundary_audit.md`
3. `research/live_collaboration_and_runtime_recovery_ux.md`
4. `research/pre_run_setup_and_onboarding_ux.md`
5. `research/02-mixed-language-and-maintainability-findings.md`
6. `research/02-mixed-language-boundary-audit.md`
7. `research/02-execution-boundary-audit.md`
8. `plans/cross_cutting_improvement_backlog.md`
9. `plans/state_audit_logic_issue_register.md`
10. `plans/artifact_hygiene_and_disk_review.md`
11. `plans/ui_ux_improvement_plan.md`
12. `plans/runtime_and_boundary_improvement_plan.md`
13. `plans/pre_run_setup_and_onboarding_plan.md`
14. `plans/live_collaboration_and_runtime_recovery_plan.md`
15. `plans/02-mixed-language-and-maintainability-plan.md`
16. `plans/02-mixed-language-boundary-plan.md`
17. `plans/02-execution-boundary-plan.md`

## Canonical Research Scope

- `research/multi_agent_collaboration_patterns.md`
  - canonical for external multi-agent collaboration research and source-backed pattern synthesis
- `research/team_app_internal_architecture_and_boundary_audit.md`
  - canonical for internal Team App architecture review, launch paths, and subsystem-level improvement opportunities
- `research/live_collaboration_and_runtime_recovery_ux.md`
  - canonical for post-start operator UX, blocked state, recovery, and live runtime visibility
- `research/pre_run_setup_and_onboarding_ux.md`
  - canonical for first-run setup, launcher clarity, trust explanation, and safe-start UX
- `research/02-mixed-language-and-maintainability-findings.md`
  - canonical for the Team App C++/Python subprocess seam and `AppWindow` maintainability debt
- `research/02-mixed-language-boundary-audit.md`
  - canonical for the broader Team App launch/orchestration boundary across Team App, security, and tool-launch surfaces
- `research/02-execution-boundary-audit.md`
  - canonical for the governor checkpoint, `hard_blocks`, and the `dab.py` JSON execution boundary

## Canonical Plan Scope

- `plans/cross_cutting_improvement_backlog.md`
  - umbrella prioritization layer across the research set
- `plans/state_audit_logic_issue_register.md`
  - tracked register for recurring runtime state-audit rules and confirmed logic defects
- `plans/artifact_hygiene_and_disk_review.md`
  - tracked classification of durable state, build outputs, and scratch artifact policy
- `plans/ui_ux_improvement_plan.md`
  - runtime UI and operator-experience plan
- `plans/runtime_and_boundary_improvement_plan.md`
  - launch, subprocess, and boundary improvement plan rooted in the Team App architecture audit and external collaboration research
- `plans/pre_run_setup_and_onboarding_plan.md`
  - detailed startup and safe-first-run plan
- `plans/live_collaboration_and_runtime_recovery_plan.md`
  - detailed runtime recovery and post-start legibility plan
- `plans/02-mixed-language-and-maintainability-plan.md`
  - staged refactor plan for the Team App mixed-language seam and `AppWindow`
- `plans/02-mixed-language-boundary-plan.md`
  - broader runtime launch and boundary hardening plan across Team App and security-adjacent launch surfaces
- `plans/02-execution-boundary-plan.md`
  - focused plan for governor-only DAB ingress and a stricter `dab.py` JSON contract

## Dedup Rules

- Add new external research to `research/multi_agent_collaboration_patterns.md`, not to the backlog.
- Add new startup findings to `research/pre_run_setup_and_onboarding_ux.md`.
- Add new post-start runtime findings to `research/live_collaboration_and_runtime_recovery_ux.md`.
- Add new Team App maintainability findings to `research/02-mixed-language-and-maintainability-findings.md`.
- Add new Team App launch/orchestration boundary findings to `research/02-mixed-language-boundary-audit.md`.
- Add new governor or `dab.py` boundary findings to `research/02-execution-boundary-audit.md`.
- Keep `plans/cross_cutting_improvement_backlog.md` focused on sequencing and priority, not detailed implementation notes.
- Do not treat `build/src/team_app/docs` as canonical, even if it contains newer-looking copies.
- Treat `src/team_app/docs` as authoritative and use [build_copy_policy.md](build_copy_policy.md) for the build-copy disposition rules.

## Coverage Summary

Taken together, the current tracked docs set covers:

- external multi-agent collaboration patterns
- Team App internal architecture and subprocess boundaries
- runtime observability and recovery UX
- pre-run onboarding and safety
- Team App mixed-language and maintainability debt
- broader launch/orchestration boundary risk
- governor and `dab.py` execution-boundary risk
- cross-cutting prioritization and specialized plan tracks

The main risk now is drift between overlapping notes, not lack of broad research coverage.
