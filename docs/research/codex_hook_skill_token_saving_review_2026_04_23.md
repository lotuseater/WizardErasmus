# Codex Hook/Skill Token-Saving Review - 2026-04-23

## Summary

This review covers only the Codex-facing changes from the current hook/skill token-saving conversation. Claude code and live Claude behavior were intentionally not tested in this pass.

Reviewed Codex behavior:

- Compact `chain_packets` sidecars for repeated diff/test/commit/verify chains.
- `codex_cli_wrapper.py diag chains`.
- Shared skill-hint classification used by Codex.
- `codex_cli_wrapper.py diag skills`.

## Findings

### Fixed: stale `diag skills` active hint

`diag skills` generated a fresh prompt-specific skill hint, but returned the previously loaded hint as the active `hint`. This made output confusing when the old sidecar was expired or matched a different prompt.

Fix applied:

- `diagnose_skills()` now reports the generated hint as the active hint when a prompt generates one.
- Output now includes `used_generated_hint: true` and `reason: generated`.
- Regression coverage verifies stale hints are replaced in diagnostic output.

### No blocking Codex regressions found

Focused Codex tests pass after the fix. Live diagnostics also return useful data.

## Benefit Assessment

### Chain packets

Chain packets are beneficial for repeated workflows where prior intermediate output would otherwise be replayed or rediscovered:

- Diff/status to commit-message chains.
- Test/build failure to verification chains.
- Continuation prompts after large helper output.

They preserve compact model-visible summaries while leaving raw history and sidecars intact.

### Skill hints

Skill hints are useful as advisory routing/context metadata. They should not directly downgrade model/effort by themselves.

The tested example:

```text
inspect cache misses and token savings
```

correctly maps to:

```text
cache-telemetry-audit
```

## Verification

Focused Codex test lane:

```powershell
py -3.14 -m pytest --basetemp=build\pytest-codex-review-2 src\mcp\test_codex_cli_wrapper.py src\mcp\test_skill_route_hints.py -q
```

Result:

```text
44 passed in 1.82s
```

Live Codex skill diagnostic:

```powershell
py -3.14 src\mcp\codex_cli_wrapper.py diag skills "inspect cache misses and token savings"
```

Observed result:

```text
hint.skill_candidate = cache-telemetry-audit
valid = true
reason = generated
used_generated_hint = true
```

Live Codex chain diagnostic:

```powershell
py -3.14 src\mcp\codex_cli_wrapper.py diag chains
```

Observed result:

```text
Returned an existing chain_packets sidecar for Wizard_Erasmus with token_usage:
input_tokens = 380703
cached_input_tokens = 283904
output_tokens = 2371
```

## Notes

- Claude was not tested in this pass.
- No binary edits were made.
- No launcher changes were made.
- The Codex changes remain wrapper/sidecar-only.
