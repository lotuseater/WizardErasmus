# Continuation: Wizard Erasmus Testing & Improvement

## What Was Done (2026-03-27)

### Commits on `claude-code-orchestrator` branch:
1. **635746a** — Brain-like memory graph, OpenClaw infra patterns, 30 new cognitive tools
2. **7d9d976** — Proactive tool triggers, slash commands, cognitive test prompts
3. **aa00c98** — 102 Python tool dispatch tests + 27 C++ filesystem/process tool tests

### Test Status (all green):
- **Python cognitive tools**: 73 tests (`test_cognitive_tools.py`)
- **Python tool dispatch**: 102 tests (`test_tool_dispatch.py`) — DAB, VS Code, instance mgmt, MagicHat
- **Python DB**: 17 tests (`test_wizard_db.py`)
- **C++ unit tests**: 82 tests (governor, hard_blocks, tool_registry, protocol, conversation, filesystem_tool, process_tool)
- **Total: 274 tests all passing**

### What's NOT yet tested:
- C++ code_tools.cpp, git_tools.cpp, analysis_tools.cpp, index_tools.cpp, memory_tools.cpp, lsp_tools.cpp, screenshot_tool.cpp, ui_interaction_tool.cpp
- C++ engine.cpp, instance_manager.cpp, session.cpp, config.cpp
- C++ ws_server.cpp, upnp.cpp, qrcodegen.cpp
- VS Code extension (TypeScript) — no test suite exists
- Python test_dab_integration.py — requires live DAB process

## What To Do Next

### Priority 1: Fix `send_to_instance` Bug
In `wizard_mcp_server.py:1038`, `_time.sleep(0.2)` references `_time` which is only imported inside `tool_stop_instance`. This will crash at runtime. Fix: use `time.sleep(0.2)` (the module-level import).

### Priority 2: More C++ Tool Tests
Write tests for these tool registration functions (follow the pattern in `filesystem_tool_test.cpp`):
- `registerCodeTools` — search_code, find_files, edit_file, code_tree
- `registerGitTools` — git_status, git_diff, git_log, git_commit, git_branch
- `registerAnalysisTools` — index_symbols, analyze_dependencies, parse_build_errors, suggest_context

Each test file needs: Governor setup (Allowlist + AuditLog), tool registration, then test the tools through `registry_.execute()`.

### Priority 3: VS Code Extension Tests
The extension at `extensions/vscode-wizard-erasmus/` has no test suite. Consider:
- Unit tests for `wizard-client.ts` (WebSocket connection logic)
- Mock the WebSocket and test message handling
- Test dashboard-view rendering

### Priority 4: Architecture Improvements
- The `chat-view.ts` in the VS Code extension may be dead code (replaced by dashboard). Verify and remove if unused.
- Knowledge indexing (`src/index/`) — unclear if actively used in the core flow. Investigate.
- LSP client has no POSIX implementation — add if cross-platform is needed.

### Priority 5: Integration Testing
- End-to-end: start bridge, connect MCP server, send tool calls, verify responses
- Instance lifecycle: create → send instruction → read output → stop
- MagicHat roundtrip with actual bridge WebSocket

## Key Files
- `src/mcp/wizard_mcp_server.py` — 89+ MCP tools (Python)
- `src/mcp/wizard_db.py` — SQLite with brain graph, working memory, Prolog facts
- `src/tools/*.cpp` — 41 C++ tools
- `tests/unit/*.cpp` — C++ unit tests
- `CMakeLists.txt` — add new test files to `wizard_tests` target
- `extensions/vscode-wizard-erasmus/` — VS Code extension

## Build Commands
```bash
# Python tests
cd src/mcp && python -m pytest test_cognitive_tools.py test_tool_dispatch.py test_wizard_db.py -v

# C++ build + test
cmake --build build --target wizard_tests
build/wizard_tests.exe --gtest_filter="-DabBridgeTest.*"  # skip live DAB tests
```
