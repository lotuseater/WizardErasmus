# first_moves Direct Repo Analysis

Generated: 2026-05-01 20:31:33

These are compact direct-analysis expectations used to judge first_moves output.

## Serial_to_Google_Doc_topdown

Root: `C:\Users\Oleh\Documents\GitHub\Serial_to_Google_Doc_topdown`

Direct analysis says current source layout must beat old corpus history here: recent commits are C++ migration/refactor work, and the active flow is folder_to_doc -> analysis/c_core -> report output.

| Expected first read |
|---|
| `CLAUDE.md` |
| `AGENTS.md` |
| `README.md` |
| `pyproject.toml` |
| `CMakeLists.txt` |
| `folder_to_doc.py` |
| `analysis_engine.py` |
| `c_core_runtime.py` |
| `build_c_core.py` |
| `report_sections.py` |
| `core/analysis_runner.cpp` |
| `core/pipeline_runner.cpp` |
| `tests/cpp/test_analysis_ranking.cpp` |

## mempalace

Root: `C:\Users\Oleh\Documents\GitHub\mempalace`

Direct analysis should not pick split_mega_files.py just because the prompt says files. Memory, retrieval, ingestion, MCP, graph, and hook surfaces are the expected first reads.

| Expected first read |
|---|
| `CLAUDE.md` |
| `README.md` |
| `pyproject.toml` |
| `mempalace/palace.py` |
| `mempalace/searcher.py` |
| `mempalace/miner.py` |
| `mempalace/convo_miner.py` |
| `mempalace/mcp_server.py` |
| `mempalace/knowledge_graph.py` |
| `mempalace/hooks_cli.py` |
| `mempalace/backends/base.py` |
| `mempalace/backends/chroma.py` |

Avoided first reads:

| Avoided read |
|---|
| `tests/test_hooks_cli.py` |
| `split_mega_files.py` |

## openai-agents-python

Root: `C:\Users\Oleh\Documents\GitHub\open_ai\openai-agents-python`

Direct analysis favors core SDK files. Experimental Codex or sandbox files should only win when the prompt asks for them.

| Expected first read |
|---|
| `AGENTS.md` |
| `README.md` |
| `pyproject.toml` |
| `src/agents/agent.py` |
| `src/agents/run.py` |
| `src/agents/tool.py` |
| `src/agents/run_internal/tool_execution.py` |
| `src/agents/tracing/model_tracing.py` |
| `src/agents/models/interface.py` |
| `src/agents/models/openai_responses.py` |
| `src/agents/mcp/util.py` |

## claude-code

Root: `C:\Users\Oleh\Documents\GitHub\Antropic\claude-code`

Plugin-heavy docs repos need the predictor to route into nested README and hook/config surfaces, not just the root README.

| Expected first read |
|---|
| `README.md` |
| `SECURITY.md` |
| `plugins/README.md` |
| `plugins/plugin-dev/README.md` |
| `plugins/pr-review-toolkit/README.md` |
| `plugins/security-guidance/hooks/hooks.json` |
| `plugins/hookify/README.md` |
| `plugins/feature-dev/README.md` |
| `plugins/code-review/README.md` |
| `plugins/commit-commands/README.md` |
| `examples/hooks/bash_command_validator_example.py` |
| `examples/settings/README.md` |

Avoided first reads:

| Avoided read |
|---|
| `plugins/ralph-wiggum/README.md` |
| `plugins/hookify/hooks/__init__.py` |
| `plugins/hookify/hooks/posttooluse.py` |

## claude-cookbooks

Root: `C:\Users\Oleh\Documents\GitHub\Antropic\claude-cookbooks`

Cookbook repos should surface compound topical directories early, especially managed_agents and patterns/agents, instead of letting generic subtree scans consume the bundle first.

| Expected first read |
|---|
| `README.md` |
| `CLAUDE.md` |
| `pyproject.toml` |
| `managed_agents/README.md` |
| `managed_agents/utilities.py` |
| `patterns/agents/README.md` |
| `patterns/agents/util.py` |
| `skills/skill_utils.py` |
| `tool_use/__init__.py` |
| `tool_use/memory_tool.py` |

## Cognos

Root: `C:\Users\Oleh\Documents\GitHub\Cognos`

Direct analysis says Prolog/ProbLog should be measured as both cached overlay and bounded live lanes. The useful default depends on whether those lanes beat direct repo analysis for this prompt.

| Expected first read |
|---|
| `CLAUDE.md` |
| `AGENTS.md` |
| `README.md` |
| `CMakeLists.txt` |
| `src/memory/knowledge_base.h` |
| `src/logic/problog_bridge.h` |
| `src/logic/problog_bridge.cpp` |
| `src/logic/solver_bridge.h` |
| `src/core/probability.h` |
| `src/training/memory_consolidator.h` |
| `src/orchestration/team_orchestrator.h` |
| `src/orchestration/evidence_fusion.h` |
| `tools/problog_bridge.py` |

## Wizard_Erasmus

Root: `C:\Users\Oleh\Documents\GitHub\Wizard_Erasmus`

Regression control: predictor, hook, feedback DB, preflight, and tests should remain in the first read set.

| Expected first read |
|---|
| `CLAUDE.md` |
| `AGENTS.md` |
| `docs/repo_navigation_index.md` |
| `docs/mcp_navigation_index.md` |
| `src/mcp/move_predictor.py` |
| `src/mcp/first_moves_db.py` |
| `src/mcp/hooks/first_moves_hook.py` |
| `src/mcp/hooks/first_moves_hit_tracker_hook.py` |
| `src/mcp/codex_preflight.py` |
| `tests/test_first_moves.py` |
| `scripts/ab_test_first_moves.py` |
