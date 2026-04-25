# Verified Commit (legacy slash command — superseded)

This slash command is **superseded by the `verified-commit` Skill** at
`skills/verified-commit/SKILL.md`. The Skill version is gated behind
`WIZARD_TOKEN_G_VERIFIED_COMMIT_SKILL=1` and is auto-suggested by
`skill_route_hint_hook.py` when the user's prompt matches the alias set
("ship it", "commit this", "verified commit", etc.).

When the gate is off, this legacy file remains as a manually-invokable
fallback with the same gate sequence below — so an explicit
`/verified-commit` keeps working regardless of env.

## Steps

1. **Build check**: Call `smart_build(project_path)` for the current project
   - If build fails: call `error_diagnosis` with the output, fix the issue, rebuild
   - Do NOT proceed past this step until build succeeds

2. **Targeted test**: Call `smart_test(project_path)` focused on changed files
   - If tests fail: call `error_diagnosis`, fix, retest
   - Do NOT proceed past this step until tests pass

3. **Security review**: Call `analyze_git_diff(project_path)` on staged + unstaged changes
   - If critical findings: fix them before committing
   - If medium/low findings: note them in the commit message

4. **Generate commit message**: Call `generate_commit_msg(project_path)` for a suggested message
   - Review the suggestion for accuracy
   - Adjust if needed to reflect the actual intent of the changes

5. **Stage and commit**:
   - `git add` the relevant files (prefer specific files over `git add -A`)
   - `git commit` with the reviewed message
   - Verify with `git status` that the commit succeeded

6. **Report**: State what was committed, test results, and any security notes

## Key Rules
- Every step is a gate: build must pass before test, test before review, review before commit
- If any gate fails, fix the issue and restart from that gate -- do not skip ahead
- Never use `--no-verify` to bypass hooks
- If no code files changed (docs-only), skip steps 1-2 and go straight to review
