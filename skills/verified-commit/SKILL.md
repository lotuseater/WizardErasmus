---
name: verified-commit
description: Use when the user wants to commit work with full verification — build, test, security review, message generation. Narrower than verified-delivery (no patch/fix step). Replaces the legacy /verified-commit slash command.
---

# Verified Commit

Use this when the user has finished a change and asks to "commit this", "ship it", "verified commit", or close paraphrase. Walks the gate sequence so nothing slips through.

## Workflow

1. **Build gate** — `smart_build` (or `smart_test` for Python-only changes). Block on failure: report the first error, do NOT proceed.
2. **Test gate** — `smart_test` on changed test files (`smart_test_select` if available). Block on failure.
3. **Diff review gate** — `analyze_git_diff` (staged_only=true). Surface secrets, oversized changesets, missing tests. Block on hard issues; pass through with warnings on soft ones.
4. **Message** — call `generate_commit_msg` (the deterministic G6 generator) first. If it returns `LOW_CONFIDENCE`, write a real message yourself. Use conventional-commit format.
5. **Commit + push** only after all four gates pass. Use `git add` for the specific files; never `git add -A` unless the user explicitly asked.

## Output format (when reporting back)

```
## Verified commit

- build:    OK | FAIL (<first error>)
- test:     OK | FAIL (<first failing test>)
- diff:     OK | WARN (<short reason>) | FAIL (<hard issue>)
- message:  <conventional-commit subject line>
- commit:   <short hash> | not yet
```

## Boundaries

- Never use `--no-verify` to bypass git hooks.
- Never amend an already-pushed commit unless the user explicitly says so.
- If a gate fails, stop and report — do not silently retry.
- This is for *committing already-completed work*. If the user wants the change to be made AND committed, use `verified-delivery` instead.
