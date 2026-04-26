# Codex Persistent Memory Suggestions

These are candidate durable rules for future system-wide Codex memory. They are
phrased as short rules so they can be copied into external memory or AGENTS
surfaces without rewording.

## General Rules

- For software-engineering tasks, review the implemented change before stopping and fix obvious nearby problems in the same turn when it is safe.
- Treat terse continuation prompts like `go on`, `continue`, `resume`, and `commit and push` as authorization to keep driving the most relevant unfinished path without re-asking.
- Prefer real runtime or live session evidence over source-only diagnosis when the user points to visible behavior.
- Prefer app-native or project-local automation contracts over generic desktop automation when both exist.
- When the user asks for findings, research, or review output, write a repo-visible Markdown note instead of leaving the result only in chat.
- Do not claim a system surface is unavailable when it is writable in the current environment; verify actual access first.
- Prefer explicit rollback-backed rollout for machine-level Codex changes instead of one-off edits under `~/.codex`.
- When a change is for fresh sessions only, say that explicitly and do not imply retroactive effect on already-running sessions.
- Keep focus on the user-facing path first; use reduced or synthetic repros only after the real path is understood.

## Rules For Skills, Tools, And Scripts

- Use shell search and targeted file reads first; escalate to indexed tools only when the search surface gets broad or noisy.
- Use `project_detect` early when a repo’s build or test shape is unclear.
- Treat Wizard indexed and telemetry tools as the project-database layer:
  `search_symbols`, `smart_context`, `get_project_notes`, `recall_procedure`,
  `tool_usage_stats`, `codex_history_report`, `memory_hygiene_report`,
  `cache_hotspots`, and `cache_stats`.
- Use a skill only when it compresses a repeated workflow materially better than one or two direct tool calls.
- Use `conversation-forensics` for Codex-local history and session mining, not for ordinary repo exploration.
- Use `memory-hygiene-audit` when the task is about duplicates, orphan notes, episodic imbalance, or MEMORY index drift.
- Use `cache-telemetry-audit` when proposing cache changes; tie every recommendation to a real miss family or hot-path pattern.
- Use `persistent-memory-sync` when converting findings into durable rules; choose the target surface explicitly instead of duplicating rules everywhere.
- Use `research-to-md` when the user asked for analysis or findings in a Markdown document and implementation is not yet authorized.
- Use `rollout-operator` and the managed rollout scripts for wrapper, hook, skill-pack, or binary-level Codex changes.
- Treat `wizard_tool_rollout.py` as the source of truth for skill-pack and wrapper promotion, verification, inspection, and rollback.
- Treat the Codex memory-write binary patch as a staged workflow: prepare copied binary, verify copied binary, activate wrapper/shim, then keep rollback ready.
- Use visual inspection tools only when live state matters.
  Prefer `dab_find_window`, `dab_window_check`, `dab_screenshot`, `dab_ocr`,
  `dab_visual_scan`, and `dab_element_map` before any click or key tools.
- Use `dab_navigate` before raw click tools when a reversible keyboard path is available.
- Use `dab_smart_click`, `dab_click`, `dab_bg_click`, and `dab_send_keys` only after inspection confirmed the target window and control.
- For `Wizard_Erasmus` and Team App work, prefer wrapper channels, restore payloads, and live session artifacts before generic outer-window inspection.
- For repos with their own inner visual automation, use the repo-local harness first and DAB second.
