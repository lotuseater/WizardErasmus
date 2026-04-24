# Repo Navigation Index

Use this as the cheap first-pass map before broad repo exploration.

## Core Areas

- `src/team_app/`: C++ Team App runtime, orchestration, UI, automation integration.
- `src/mcp/`: Python MCP server, wrappers, hooks, cache, memory, and benchmark tooling.
- `src/automation/python/`: Desktop Automation Bridge scripts used across the C++ and MCP sides.
- `ai_wrappers/`: higher-level terminal and UI automation wrappers around the bridge.
- `tests/` and `src/mcp/test_*.py`: focused verification for repo scripts, wrappers, hooks, and MCP behavior.

## Agent Context Surfaces

- `AGENTS.md`: durable repo-wide execution rules.
- `memory/MEMORY.md`: durable project facts only.
- `memory/DECISIONS.md`: chosen engineering policies and tradeoffs.
- `docs/team_app_navigation_index.md`: cheap map for restore, controller, console, and runtime Team App work.
- `docs/mcp_navigation_index.md`: cheap map for the Python MCP/memory/reporting side.
- `docs/agent_token_benchmarking.md`: how to measure token-efficiency changes.
- `docs/shared_build_coordination.md`: how to avoid reusing stale binaries when multiple local agents are building.
- `docs/research/agent_token_efficiency_*.md`: research and rollout plan background.

## Current Token-Cost Hotspots

- `src/team_app/app_window.cpp`
- `src/mcp/wizard_mcp_server.py`
- `src/team_app/test_team_app.py`
- `src/team_app/team_workflow_controller.cpp`
- `src/mcp/wizard_db.py`

Start with targeted `rg` or line-range reads around the subsystem you need. Use the benchmark docs and the MCP helper modules before rereading the biggest files whole.
