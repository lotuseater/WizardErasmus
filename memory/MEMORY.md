# Project Memory

## Project Identity
- Wizard Erasmus: secure AI desktop automation assistant for coding tasks
- MagicHat: companion cross-platform messenger (separate repo)
- Inspired by OpenClaw but narrower scope, stronger security
- C++23 core, Python DAB subprocess for Win32 automation

## Teamwork Defaults
- In Wizard Erasmus agent teams, Wizard Erasmus and Fenrus are the two directors when the Fenrus CLI is available.
- Wizard Erasmus has the lead voice, about 60%, and is responsible for distributing subtasks across the team.
- Fenrus should be auto-attached on team creation by default, but teams must continue working if the Fenrus launcher is unavailable.
- Fenrus first challenges Wizard's draft plan in a short bounded exchange; the final plan is treated as jointly approved by Wizard and Fenrus.
- Wizard and Fenrus should sometimes review each other's decisions directly and call out weak assumptions, bad sequencing, or wrong execution.
- During execution, Fenrus oversees worker quality, may redirect or stop a weak approach, and may fix a problem directly before telling the worker what was wrong and what changed.

## Recent Team App Additions
- Team App now repairs visible status mismatches through the runtime state audit and logs rule-coded findings to per-run `state_audit_issues.md`.
- Completion is approval-gated: subworkers and workers move through explicit review before they become `done`.
- Supervision is driven primarily by transition-triggered dirty markers with a slower periodic safety pass.
- Erana warm-up/advisory context is forwarded into later prompts, and the fake backends now cover adopt/defer behavior in tests.
- Team App test artifacts now live under the per-test temp root instead of writing `_ui_e2e_result.txt` or fake state files into the repo root.
- The Team App left bar now includes lightweight built-in pixel-art Erasmus/Fenrus scenes rather than relying on external image assets.

## Remaining Follow-Up
- Repo-wide disk cleanup is still a manual review task for untracked user files that are not clearly Team App-generated scratch.

## Cache And Memory Policy (Codex + Claude)
- Shared tool cache now supports both Claude and Codex sessions through compatible env resolution (`CODEX_PROJECT_DIR`/`CLAUDE_PROJECT_DIR` and shared cache-dir overrides).
- Only deterministic read-only tool outputs are cached (Read, Grep, Glob, strict Bash whitelist, selected read-only MCP calls).
- Codex-heavy read shells are first-class cache targets: `rg`, `rg --files`, `Get-Content`, and `Get-ChildItem` (without pipes/redirection).
- Never cache mutating tool calls, dangerous shell commands, or side-effecting MCP tools.
- History import reads both Claude and Codex local session roots and extracts only high-signal memory candidates plus repeated file/tool hints for cache warming.

## DAB Text Capture
- For live Codex sessions in Windows Terminal, prefer reading the visible terminal buffer through the UIA text surface exposed in the terminal tree instead of OCR.
- Treat OCR as fallback only when no stable UIA text node is available for the target window.
- This preference matters for loop/menu supervision because UIA buffer text is more stable than OCR for Codex prompts such as plan questions and permission menus.
- Before claiming a loop-driven live run is good, verify the actual visible outcome from the target window using UIA text, OCR, screenshots, or another content-reading path. Do not treat a clean process exit alone as success.

## Managed Terminal Control
- Wrapper-launched Codex loop sessions now create managed terminal session records under the Wizard sidecar area with `session_id`, `window_title`, `hwnd`, `transport`, and capability flags.
- Prefer the managed terminal helpers in `ai_wrappers._dab_bridge` (`terminal_list_managed`, `terminal_resolve`, `terminal_read_text`, `terminal_write_input`, `terminal_send_keys`, `terminal_status`) before ad hoc hwnd/title automation when the target session was launched through the wrapper.
- The current transport is still `dab-background-first`: UIA-first reads are reliable without focus, while writes remain best-effort background input with focused SendInput fallback recorded as `last_delivery_mode`.
- The same managed-terminal and skill-hint direction should be reused for Claude wrapper/hook work instead of inventing a separate terminal-control contract.
- For real `codex loop` startup on this machine, preseed or repair the repo trust entry in `~/.codex/config.toml` before launch; the startup directory-trust prompt is more robustly avoided via config repair than dismissed by no-focus terminal key injection.
- The live no-focus loop canary now has an env-gated pytest lane at `ai_wrappers/test_loop_no_focus_live.py` that captures per-run UIA text snapshots and screenshots under a chosen artifact directory.
