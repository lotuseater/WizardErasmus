# Project Memory

## Project Identity
- Wizard Erasmus is a secure AI desktop automation assistant for coding tasks.
- The repo is mixed-language: C++23 for the core engine and security boundary, Python for MCP and DAB automation.
- MagicHat is the companion messenger project and remains a separate repo.

## Teaming Defaults
- In Wizard Erasmus agent teams, Wizard Erasmus and Fenrus act as the two directors when the Fenrus CLI is available.
- Wizard Erasmus keeps the lead voice and primary subtask-allocation role.
- Teams must continue functioning when Fenrus is unavailable.
- Fenrus is expected to challenge weak plans and redirect weak execution, not just endorse it.

## Cache And Measurement Policy
- Shared tool caching is agent-neutral across Codex and Claude session roots and cache-dir overrides.
- Cache only deterministic read-only outputs; do not cache mutating shells or side-effecting MCP tools.
- High-frequency read shells worth optimizing include `rg`, `rg --files`, `Get-Content`, and `Get-ChildItem` without pipes or redirection.
- Token-efficiency work should be measured with both the deterministic context-cost report and the live Codex benchmark.

## Terminal And Text Capture
- For live Codex sessions in Windows Terminal, prefer UIA-visible terminal text over OCR when reading session content.
- OCR remains the fallback when no stable UIA text surface exists.
- Wrapper-launched terminal sessions should prefer the managed-terminal contract and helpers in `ai_wrappers._dab_bridge` before ad hoc hwnd/title automation.
- For real `codex loop` startup on this machine, preseed or repair the repo trust entry in `~/.codex/config.toml` instead of trying to dismiss the trust prompt with background key injection.
- When a Team App or build/test run hangs, crashes, or shows a popup on this machine, inspect the actual output or live UI before claiming anything about the failure; prefer Team App automation or DAB/live screenshots over inferring from a stuck command line alone.

## Cheap Context Surfaces
- `docs/repo_navigation_index.md` is the first-pass repo map.
- `docs/mcp_navigation_index.md` is the first-pass MCP-side map.
- `memory/DECISIONS.md` holds policy and tradeoff decisions; keep transient rollout details out of this file.
- For large Python/C++ file refactors, run `python tools/slicing_planner.py <file> --markdown-out docs/_generated_<name>_slicing.md` before choosing seams; pair it with the `large-file-slicing` skill. Claude has an advisory UserPromptSubmit hook for this; Codex native hooks stay tool-event-only.
