# MCP Navigation Index

Short map of the MCP-side code for low-token repo grounding.

## Main entry points

- `src/mcp/wizard_mcp_server.py`
  Main MCP stdio server, tool registration surface, and cross-family orchestration.
- `src/mcp/wizard_db.py`
  Compatibility facade for the shared memory/state database API.

## Tool-family helper modules

- `src/mcp/wizard_mcp_memory_tools.py`
  Shared-memory MCP tools: save, recall, validate, link, stats, audit, sync, embed, decay, delete.
- `src/mcp/wizard_mcp_cognitive_tools.py`
  Context and decision-support MCP tools: `prepare_context`, `check_antipatterns`, `reflect`, `confidence_check`.
- `src/mcp/wizard_mcp_report_tools.py`
  Token/cache/history/memory-hygiene reporting helpers.
- `src/mcp/wizard_mcp_instance_tools.py`
  VS Code instance lifecycle, task sending, output reads, and stop/restart flows.

## Database helper modules

- `src/mcp/wizard_db_audit.py`
  Memory audit and memory/tool usage reporting helpers.
- `src/mcp/wizard_db_tool_usage.py`
  Tool usage logging and transition statistics.
- `src/mcp/wizard_db_instances.py`
  Instance records, queue/task state, snapshots, and MagicHat-related state.
- `src/mcp/wizard_db_working_memory.py`
  Session-scoped working-memory storage and retrieval.
- `src/mcp/wizard_db_graph.py`
  Memory graph traversal, neighbors, spreading activation, and Hebbian-style link updates.

## Benchmark and token-efficiency surfaces

- `scripts/context_cost_report.py`
  Structural context-cost report for tracked vs effective discovery burden.
- `scripts/benchmark_codex_token_usage.py`
  Live Codex token benchmark runner and comparison renderer.
- `prompts/token_benchmark_repo_triage.md`
  Fixed read-only benchmark scenario.
- `docs/agent_token_benchmarking.md`
  How to run and interpret the saved token benchmarks.

## High-value tests

- `src/mcp/test_mcp_server.py`
  MCP server contract and registration-facing tests.
- `src/mcp/test_cognitive_tools.py`
  Cognitive, memory, and workflow behavior tests.
- `src/mcp/test_wizard_db.py`
  Database facade behavior.
- `src/mcp/test_memory_audit.py`
  Memory audit behavior.
- `src/mcp/test_codex_workflow_audit.py`
  Cache/history/token reporting surfaces.
