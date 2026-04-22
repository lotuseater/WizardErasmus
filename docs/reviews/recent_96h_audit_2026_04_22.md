# WizardErasmus 96h Audit

## Summary

The last 96 hours were dominated by three clusters:

- Team App wrapper, restore, and runtime recovery work
- Codex wrapper, hook, and skill-pack rollout work
- mutable repo-state churn from live runtime outputs

The Team App-focused suites are currently healthy. The concrete regressions found during this audit were in the Codex wrapper lane and in repo hygiene around tracked live artifacts.

## Current Findings

1. `codex_cli_wrapper.py` had an ordering regression in injected turn text.
   Auto-continue was prepended before preflight, which broke the expected prompt contract and the targeted wrapper tests.

2. `test_codex_cli_wrapper.py` was not hermetic on this machine.
   The resolver tests allowed `WIZARD_CODEX_REAL_EXE` and local shim state to leak into extension-discovery assertions.

3. Mutable runtime-state outputs were still tracked in the repo.
   `data/session_state.json` and `data/cache_stats.json` were behaving as live operational outputs, which created review noise and repeated accidental churn.

4. The recent Team App repair sequence contains real follow-up fixes that must be preserved.
   The remediation in this pass is deliberately additive: it hardens the broken contracts and adds safeguards instead of flattening the recent fix chain.

## Improvements Applied

- Codex wrapper injection order is now explicit and tested.
  When preflight is present, it leads. Continuation or auto-continue follows, then the original user prompt.

- Codex executable resolution tests are now hermetic.
  Production precedence remains:
  `WIZARD_CODEX_REAL_EXE` -> `PATH` -> editor extension binary.
  The tests now isolate that policy instead of depending on the developer shell.

- Live runtime outputs moved behind ignored runtime-artifact paths.
  Writers now target `data/runtime/` instead of tracked repo-root JSON files.

- Commit guard now blocks staging live runtime artifacts.
  The rejection message tells the engineer to use fixtures or archived examples instead of current live outputs.

## Safeguards Added

- exact-order wrapper tests for preflight, continuation, and auto-continue
- explicit resolver-tier tests for env override and extension fallback
- runtime-artifact path coverage for compaction and cache export
- commit-guard tests proving live runtime artifacts are rejected

## Verification Notes

This audit should be considered healthy only when both are green:

- the targeted Python MCP/wrapper suite
- the focused Team App restore and wrapper suite

That is important because several recent Team App commits intentionally repaired behavior introduced by earlier commits in the same window.
