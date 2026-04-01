# Wizard Erasmus

A secure AI orchestrator that coordinates multiple Claude Code and Codex instances through desktop automation, structured teamwork, and cognitive reasoning tools. Built on C++23 with a Python MCP server and a VS Code extension for visual team management.

## Architecture

```
MagicHat (Android)
     |
     | WebSocket (PSK auth)
     v
C++ Bridge Service (wizard_erasmus.exe)
     |
     | SQLite (wizard_state.db)
     v
Python MCP Server (wizard_mcp_server.py) -----> DAB (Desktop Automation Bridge)
     |                                                |
     | stdio MCP                                      | SendInput / PostMessage / OCR
     v                                                v
Claude Code (you) <-- VS Code Extension --> VS Code Windows / Terminals
```

**Components:**

| Layer | Language | Purpose |
|-------|----------|---------|
| C++ Bridge | C++23 | Security governor, tool registry, WebSocket server, MagicHat communication |
| Python MCP | Python 3.10+ | 138 MCP tools, hooks, database, cognitive reasoning, team coordination |
| VS Code Extension | TypeScript | Agent tree view, terminal tabs, automation panel, recovery UI |
| DAB | Python (Win32) | Window discovery, mouse/keyboard, screenshots, OCR, UI tree inspection |

## Prerequisites

- **OS**: Windows 10/11 (DAB uses Win32 APIs)
- **C++ Compiler**: MSVC 2022+ with C++23 support (or Visual Studio Build Tools)
- **CMake**: 3.24+
- **Python**: 3.10+ with pip
- **Node.js**: 18+ (for VS Code extension)
- **VS Code**: 1.85+
- **Claude Code CLI**: installed and authenticated (`npm install -g @anthropic-ai/claude-code`)

### Python Dependencies

```bash
pip install pyyaml pyautogui pillow pytesseract
# Optional for enhanced features:
pip install sqlite-vec   # Vector similarity search for memories
pip install numpy        # Embedding support
```

### C++ Dependencies (fetched by CMake)

nlohmann_json, spdlog, yaml-cpp, cpp-httplib, OpenSSL, ixwebsocket, sqlite3, miniupnpc, GTest

## Build

### C++ Bridge Service

```bash
cmake --preset default
cmake --build build
```

The binary lands at `build/wizard_erasmus.exe`.

### VS Code Extension

```bash
cd extensions/vscode-wizard-erasmus
npm install
npm run compile
```

To install globally so VS Code loads it automatically:

```bash
# Copy the compiled extension to VS Code's extension directory
mkdir -p ~/.vscode/extensions/wizard-erasmus.wizard-erasmus-3.0.0
cp -r extensions/vscode-wizard-erasmus/out ~/.vscode/extensions/wizard-erasmus.wizard-erasmus-3.0.0/
cp extensions/vscode-wizard-erasmus/package.json ~/.vscode/extensions/wizard-erasmus.wizard-erasmus-3.0.0/
```

## Test

### Python MCP Server (unit tests)

```bash
cd src/mcp
python -m pytest test_wizard_db.py test_mcp_server.py -v
```

### Python Cognitive Tools

```bash
cd src/mcp
python -m pytest test_cognitive_tools.py -v
```

### Desktop Automation Integration

```bash
cd src/mcp
python -m pytest test_dab_integration.py -v   # Requires a live desktop
```

### C++ Unit Tests

```bash
cmake --build build
ctest --test-dir build --output-on-failure
```

### VS Code Extension Tests

```bash
cd extensions/vscode-wizard-erasmus
npm test
```

## Project Structure

```
Wizard_Erasmus/
  .claude/
    settings.json              # Project-level permissions and MCP server toggling
    commands/                  # Slash commands (/bridge-check, /dab-health, etc.)
    rules/                     # Behavior rules and hookified guards
  .mcp.json                    # MCP server definitions (serena, wizard-codex)
  config/
    default.yaml               # Runtime config (API keys, allowed apps, domains)
  extensions/
    vscode-wizard-erasmus/     # VS Code extension source
      src/                     # TypeScript source (13 modules)
      test/                    # Tests (9 files, 25+ test cases)
      package.json             # Extension manifest, commands, settings
  research/                    # Cognitive architecture research papers
  src/
    ai/                        # Claude API client, conversation, tool registry
    automation/                # DAB bridge + Python UI automation (dab.py, dab_vscode.py)
    cli/                       # REPL interface
    core/                      # Engine, instance manager, session, config
    gui/                       # Windows GUI (optional)
    index/                     # Knowledge base, HTN planner, cognitive engine
    lsp/                       # Language Server Protocol client
    mcp/                       # Python MCP server, hooks, database, tests
    security/                  # Governor, hard blocks, allowlist, audit log
    server/                    # WebSocket server, tool dispatch, auth, UPnP
    team_app/                  # Standalone Team Orchestrator (Win32 GUI, agent spawning, file IPC)
    tools/                     # 11+ C++ tool modules
  tests/
    unit/                      # C++ unit tests (11 files)
    integration/               # DAB bridge integration test
```

## Configuration

### `.mcp.json` -- MCP Servers

```json
{
  "serena": {
    "command": "serena",
    "args": ["start-mcp-server"]
  },
  "wizard-codex": {
    "command": "python",
    "args": ["src/mcp/codex_bridge_server.py"],
    "env": { "WIZARD_CODEX_BINARY": "build/wizard_erasmus.exe" }
  }
}
```

The `wizard-codex` bridge discovers tools from the C++ binary (`--list-tools --tool-profile codex`) and routes all execution through the C++ security governor.

### `config/default.yaml` -- Runtime Config

Set the Anthropic API key, workspace directories, allowed applications, and allowed domains. The security governor reads this at startup.

### `.claude/settings.json` -- Project Permissions

```json
{
  "permissions": [
    "Bash(*)", "Read", "Edit", "Write",
    "Glob", "Grep", "WebFetch", "WebSearch",
    "mcp__wizard__*"
  ],
  "enableAllProjectMcpServers": true
}
```

This allows Claude Code to call any `mcp__wizard__*` tool without prompting.

## Hook System

Hooks are shell scripts that run automatically in response to Claude Code events. They enforce quality gates without requiring the user to remember manual steps.

All hooks live in `src/mcp/` and are registered in the global `~/.claude/settings.json`.

### Hook Configuration

Add the following to `~/.claude/settings.json` (adjust the `WIZARD_PROJECT` path):

```json
{
  "hooks": {
    "UserPromptSubmit": [
      {
        "matcher": "",
        "hooks": [{
          "type": "command",
          "command": "python src/mcp/cognitive_pulse_hook.py",
          "timeout": 8000
        }]
      }
    ],
    "PreToolUse": [
      {
        "matcher": "Bash",
        "hooks": [{
          "type": "command",
          "command": "python src/mcp/commit_guard_hook.py",
          "timeout": 5000
        }]
      }
    ],
    "PostToolUse": [
      {
        "matcher": "Bash|mcp__wizard__dab_|mcp__wizard__smart_|mcp__wizard__vscode_terminal",
        "hooks": [{
          "type": "command",
          "command": "python src/mcp/visual_verify_hook.py",
          "timeout": 12000
        }]
      },
      {
        "matcher": "mcp__|Edit|Write|Bash",
        "hooks": [{
          "type": "command",
          "command": "python src/mcp/session_tracker_hook.py",
          "timeout": 3000
        }]
      },
      {
        "matcher": "Edit|Write",
        "hooks": [{
          "type": "command",
          "command": "python src/mcp/syntax_check_hook.py",
          "timeout": 5000
        }]
      },
      {
        "matcher": "Edit|Write",
        "hooks": [{
          "type": "command",
          "command": "python src/mcp/edit_quality_hook.py",
          "timeout": 5000
        }]
      }
    ],
    "Stop": [
      {
        "matcher": "",
        "hooks": [{
          "type": "command",
          "command": "python src/mcp/test_guard_hook.py",
          "timeout": 5000
        }]
      }
    ]
  }
}
```

### Hook Reference

| Hook | Event | Purpose |
|------|-------|---------|
| `cognitive_pulse_hook.py` | UserPromptSubmit | Runs cognitive pulse on every user message. Injects memory scan, anti-pattern detection, and action recommendations into context. |
| `commit_guard_hook.py` | PreToolUse (Bash) | **Blocks** `git commit` unless `analyze_git_diff` was called in the last 30 minutes. Prevents unreviewed code from being committed. |
| `visual_verify_hook.py` | PostToolUse | Captures screenshots/OCR after DAB actions and build/test commands. Detects tool-vs-visual discrepancies. |
| `session_tracker_hook.py` | PostToolUse | Tracks which tools were used (git diff, tests, builds, edits). Auto-broadcasts procedure recordings and impasse resolutions to peer instances. |
| `syntax_check_hook.py` | PostToolUse (Edit/Write) | Validates `.py`, `.json`, `.yaml` syntax after every file edit. Injects error details if syntax is broken. |
| `edit_quality_hook.py` | PostToolUse (Edit/Write) | Catches bare `except:`, hardcoded secrets, functions >50 lines, and leftover `print()` debug statements. |
| `test_guard_hook.py` | Stop | Warns if the session is ending without running tests after code edits. |

### Guard Rules (`.claude/rules/`)

| Rule | File | Behavior |
|------|------|----------|
| Coding workflow | `coding-workflow.local.md` | Warns on session stop if no tests were run |
| Security scan | `security-scan.local.md` | Warns on session stop if code was committed without `analyze_git_diff` |
| Wizard behavior | `wizard-behavior.md` | Session start checklist, desktop automation guidelines, safety rules |

## Slash Commands

Custom commands available via `/<command>` in Claude Code:

| Command | File | Purpose |
|---------|------|---------|
| `/bridge-check` | `bridge-check.md` | Verify C++/Python migration parity (MAE < 0.001 tolerance) |
| `/dab-health` | `dab-health.md` | Test DAB availability, window discovery, OCR, DPI scaling |
| `/instance-status` | `instance-status.md` | Show all running Claude Code instances with status and recommendations |
| `/memory-refresh` | `memory-refresh.md` | Restate critical context from memory files (combats context rot) |
| `/security-scan` | `security-scan.md` | Check changed files for injection, dangling refs, hardcoded secrets |

## VS Code Extension

### Installation

After building the extension (see Build section above), reload VS Code. The extension adds:

- **Activity Bar**: "Wizard Erasmus" icon in the sidebar
- **Agents View**: Hierarchical tree of teams, members, beliefs, and dependencies
- **Automation Panel**: Docked webview for DAB automation controls
- **Status Bar**: Quick access to the automation panel

### Agent Terminal Tabs

Every agent gets a dedicated VS Code terminal tab with an ASCII art banner:

- **Wizard Erasmus** (`Ctrl+click` in sidebar): Cyan terminal, wizard hat banner
- **Fenrus** (co-director): Yellow terminal, rat banner, shows `[codex]` or `[claude]` engine
- **Workers**: Green terminals, named by subtask, show assigned engine

Click any agent in the sidebar tree to jump to their terminal tab.

### Fenrus Co-Director

Fenrus is the second director who reviews plans and oversees workers:

- **Default engine**: Codex (`wizard-erasmus.fenrus.launchCommand`)
- **Automatic fallback**: If Codex is unavailable (out of tokens, not installed), Fenrus launches as a Claude Code instance instead
- **Protocol**: Wizard leads (60%), Fenrus challenges (40%), max 2 rounds, 3 bullets per turn
- **Authority**: Can redirect workers, pause bad approaches, take over fixes

### Key Commands

| Command | Keybinding | Description |
|---------|-----------|-------------|
| Create Agent Team | -- | Decompose a task into subtasks with auto-assigned workers |
| Bootstrap Team | -- | Launch worker terminals and dispatch subtasks |
| Add Fenrus Helper | -- | Attach Fenrus co-director to a team |
| Refresh | `Ctrl+Alt+Shift+R` | Reload team state from the database |
| Open Automation Panel | `Ctrl+Alt+Shift+W` | Show the docked DAB automation view |
| Seed Demo Team | `Ctrl+Alt+Shift+S` | Create a demo team for testing the UI |
| Toggle Hints | `Ctrl+Alt+Shift+H` | Show/hide automation hotspot outlines |

### Context Menu (right-click an agent)

- Read Output, Send Reminder, Restart Worker, Replace Worker
- Reassign Subtask, Update Belief Card, Set Dependency
- Pause Recovery, Escalate to Fenrus

### Extension Settings

All settings are under `wizard-erasmus.*` in VS Code settings:

| Setting | Default | Description |
|---------|---------|-------------|
| `projectRoot` | auto-detect | Override the Wizard Erasmus repo root |
| `pythonPath` | `python` | Python executable for MCP calls |
| `refreshIntervalSeconds` | 15 | How often to poll team state |
| `fenrus.enabled` | true | Enable Fenrus integration |
| `fenrus.launchCommand` | `codex` | CLI to launch Fenrus (falls back to `claude`) |
| `fenrus.autoProvisionOnTeamCreate` | true | Auto-attach Fenrus on team creation |
| `fenrus.maxRounds` | 2 | Max planning rounds between Wizard and Fenrus |
| `team.workerLaunchCommand` | `claude` | CLI for worker instances |
| `team.autoLaunchWorkersOnCreate` | true | Auto-bootstrap workers on team creation |
| `recovery.enabled` | true | Enable automated recovery suggestions |
| `recovery.mode` | `autonomous` | `autonomous` auto-applies high-confidence actions; `manual` only prompts |
| `recovery.staleMinutes` | 8 | Minutes without progress before worker is flagged stale |

## Team Orchestrator (Standalone App)

A native Win32 C++ desktop application that orchestrates multi-agent coding teams through a review loop.

### How It Works

1. **User enters a task** in the prompt bar and clicks **Go**
2. **Erasmus** (Claude CLI) creates a plan breaking the task into 3 worker subtasks
3. **Fenrus** (Claude CLI) reviews the plan, flags issues and edge cases
4. **Review loop** runs up to 3 rounds: Erasmus revises based on Fenrus's feedback, Fenrus re-reviews
5. **Workers 1-3** (Claude CLI) are dispatched with their assigned subtasks after the final review
6. All agent output streams into a **Leaders Chat** panel with colored, sender-tagged RichEdit text

### Build & Run

```bash
cmake --build build --target wizard_team_app
build/src/team_app/wizard_team_app.exe
```

### UI Layout

```
+--[Prompt bar + Go]----------------------------------------+
|                                                            |
|  [Tree: agents]  |  [Tabs: Leaders Chat | Worker | Sum]  |
|  Erasmus         |  [Erasmus] cyan bold                   |
|  Fenrus          |  [Fenrus]  gold bold                   |
|  Worker 1-3      |  [System]  gray                        |
|                  |  [User]    lavender                     |
|                                                            |
+--[Status bar: team | agents | automation]-----------------+
```

Click any agent in the tree to see their full output in the **Worker Output** tab. The tree uses prefix matching so "Fenrus" shows the latest review round's output.

### File-Based Automation IPC

The app exposes a file-based protocol for programmatic control (used by tests and Claude Code):

| File | Direction | Purpose |
|------|-----------|---------|
| `<prefix>_cmd.json` | Client writes | Commands (`snapshot`, `create_team`, `get_chat`) |
| `<prefix>_resp.jsonl` | App writes | JSON responses keyed by `seq` number |
| `<prefix>_events.jsonl` | App writes | Session lifecycle events |

The default prefix is `_auto`. Set `WIZARD_TEAM_APP_AUTOMATION_PREFIX=<prefix>` to isolate multiple running Team App instances for testing or automation.

### Tests

```bash
python src/team_app/test_team_app.py -v
```

16 tests across 6 classes: smoke, hierarchy execution, leaders-chat bootstrap, leader oversight, multi-instance automation isolation, and trust-prompt automation. Tests launch the app as a subprocess and drive it through the file IPC.

## MCP Tools (138 tools)

The Python MCP server exposes tools organized by category:

### Desktop Automation (DAB)
`dab_focus`, `dab_click`, `dab_type_text`, `dab_send_keys`, `dab_screenshot`, `dab_ocr`, `dab_find_window`, `dab_tree`, `dab_clipboard_set/get`, `dab_bg_click`, `dab_post_keys`, `dab_scroll`, `dab_drag`, `dab_find_image`, `dab_click_image`, `dab_wait_element`, `dab_smart_click`, `dab_element_map`, `dab_navigate`, `dab_visual_scan`, `dab_window_check`, and more.

### VS Code Control
`vscode_find`, `vscode_open_project`, `vscode_command_palette`, `vscode_terminal_run`, `vscode_launch_claude`, `vscode_launch_agent`, `vscode_ocr_read`, `vscode_ocr_terminal`, `vscode_quick_open`, `vscode_goto_line`, `vscode_save`, `vscode_save_all`, `vscode_next_tab`, `vscode_prev_tab`, `vscode_split_editor`.

### Instance Management
`list_instances`, `get_instance`, `create_instance`, `stop_instance`, `restart_instance`, `send_to_instance`, `read_instance_output`.

### Team Coordination
`create_team`, `bootstrap_team`, `add_team_member`, `start_team`, `team_status`, `sync_team_coordination`, `update_team_belief`, `set_team_dependency`, `reassign_team_member`, `team_remind`, `suggest_team_recovery`, `apply_team_recovery`, `complete_team`, `create_sub_team`, `team_tree`.

### Cognitive Reasoning
`cognitive_pulse`, `prepare_context`, `reflect`, `confidence_check`, `check_antipatterns`, `bayesian_confidence`, `multi_hypothesis`, `abductive_explain`, `counterfactual_reason`, `metacognitive_route`, `experience_replay`, `analogical_transfer`, `spaced_review`.

### Memory & Knowledge
`save_memory`, `recall_memories`, `validate_memory`, `link_memories`, `memory_stats`, `memory_consolidate`, `memory_revise`, `add_defeater`, `get_defeaters`, `belief_revision_history`, `spreading_activation`, `hebbian_learn`, `chunk_memories`, `working_memory_load/get/clear`.

### Coding Workflow
`smart_build`, `smart_test`, `smart_lint`, `smart_format`, `parse_build_errors`, `analyze_git_diff`, `generate_commit_msg`, `error_diagnosis`, `project_detect`, `dependency_check`, `test_coverage`, `get_alternative_tools`.

### Procedural Learning (ACT-R + SOAR)
`record_procedure`, `recall_procedure`, `detect_impasse`, `resolve_impasse`, `calibration_stats`, `record_outcome`.

### MagicHat Communication
`check_magichat_messages`, `send_magichat_update`, `mark_messages_read`.

### Logic & Prolog
`prolog_create_kb`, `prolog_query`, `prolog_add_facts`, `prolog_list_kbs`, `prolog_auto_analyze`, `prolog_validate_security`, `prolog_task_schedule`.

## Local LLM Integration (Ollama)

A local small LLM preprocesses, classifies, and summarizes text before it reaches Claude — saving ~60% of input tokens while maintaining quality. All preprocessing is optional and degrades gracefully.

### Installation

```bash
# Install Ollama (Windows)
# Download OllamaSetup.exe from https://ollama.com/download and run it

# Pull the coding model (~1.9GB)
ollama pull qwen2.5-coder:3b
```

Ollama runs as a background service on `http://localhost:11434`. All code auto-detects it — if Ollama isn't running, everything falls back to regex heuristics or passes raw text to Claude.

### Automatic Project Scanning

When you start a Claude Code session in **any** project directory, the cognitive pulse hook automatically:

1. Checks if `.wizard_project_graph.db` exists in the project root
2. If missing or older than 1 hour, launches a **background scan** (fire-and-forget subprocess)
3. The scanner indexes all code files, creates embeddings, and parses import/include dependencies
4. Next user message picks up the cached context — project summary and relevant files are injected into Claude's context

No manual setup needed. Works for any project with code files. Rescans incrementally — only re-embeds files modified since the last scan.

### How It Works

Two separate preprocessing pipelines, no collision:

| Pipeline | Trigger | What it does |
|----------|---------|-------------|
| **Team app** (C++) | IDT_OVERSIGHT timer, onWorkersDone | Compresses worker output for director oversight (1500→200 chars) |
| **MCP instances** (Python) | `tool_create_instance()` | Enriches instruction with project context + relevant files |
| **Cognitive pulse hook** | Every user message | Injects cached project summary + relevant files into Claude's context |

### 3-Tier Task Routing

The system self-assesses which tasks are suitable for the local model (calibrated from benchmarks):

| Tier | When | Accuracy | Latency | Examples |
|------|------|----------|---------|----------|
| **1: Always local** | Classification, status detection | 88-100% | 5s | error type, worker status, commit messages |
| **2: Local if time allows** | Summarization (input <3000 chars) | 100% adequate | 16s | condense worker output, extract key facts |
| **3: Never local** | Reasoning, implementation, design | N/A | N/A | debug, architect, review, implement, fix |

Unknown task types default to Claude for quality safety.

### Worker Preprocessing Modes

Directors (Erasmus/Fenrus) choose per-worker how much local AI preprocessing each gets:

- **`MODE: direct`** — Raw task to Claude. Best for simple, clear subtasks.
- **`MODE: preprocessed`** — Project scanner finds relevant files via embedding similarity, injects into worker prompt.
- **`MODE: tips`** — Local LLM pre-analyzes subtask, appends output as advisory hints that Claude can use or ignore.

### Key Files

| File | Purpose |
|------|---------|
| `src/team_app/local_llm.py` | Ollama REST wrapper, `should_use_local()` routing, generate/classify/summarize |
| `src/team_app/director_preprocessor.py` | Worker output classification + summarization pipeline |
| `src/team_app/project_scanner.py` | Embedding-based project indexing (all-MiniLM-L6-v2, sqlite-vec) |
| `src/mcp/instance_preprocessor.py` | General instruction enrichment for all Claude instances |
| `src/team_app/test_local_llm_quality.py` | 36 benchmark test cases across 6 categories |

### Benchmarks (qwen2.5-coder:3b)

| Task | Accuracy | Avg Latency |
|------|----------|-------------|
| Worker status classification | 10/10 (100%) | 4.6s |
| Error type classification | 7/8 (88%) | 5.0s |
| Output summarization | 3/3 adequate | 15.9s |
| Commit message generation | 2/2 usable | 10.6s |
| Self-assessment routing | 5/5 correct | instant |

## Security

The security model is defense-in-depth:

1. **Hard Blocks** (`src/security/hard_blocks.h`): Compiled into the binary. Cannot be overridden by config. Block mail clients, social media, password managers, banking, and purchase actions.

2. **Security Governor** (`src/security/governor.h`): Central gatekeeper for ALL tool calls. Checks allowlists, classifies URLs and windows, enforces rate limits.

3. **Audit Log** (`src/security/audit_log.h`): Every action is recorded with timestamp, tool name, arguments, and outcome.

4. **Hook Guards**: `commit_guard_hook.py` blocks commits without security review. `edit_quality_hook.py` catches hardcoded secrets.

5. **Codex Profile** (`src/tools/codex_profile.h`): Restricts which tools are available to Codex instances (subset of full tool set).

## Setting Up on a New PC

1. **Clone the repository**
   ```bash
   git clone https://github.com/YourUser/Wizard_Erasmus.git
   cd Wizard_Erasmus
   ```

2. **Install prerequisites** (see Prerequisites section above)

3. **Build the C++ bridge**
   ```bash
   cmake --preset default
   cmake --build build
   ```

4. **Install Python dependencies**
   ```bash
   pip install pyyaml pyautogui pillow pytesseract
   ```

5. **Build and install the VS Code extension**
   ```bash
   cd extensions/vscode-wizard-erasmus
   npm install
   npm run compile
   # Install globally:
   mkdir -p ~/.vscode/extensions/wizard-erasmus.wizard-erasmus-3.0.0
   cp -r out package.json ~/.vscode/extensions/wizard-erasmus.wizard-erasmus-3.0.0/
   cd ../..
   ```

6. **Configure Claude Code hooks** -- copy the hook configuration from the Hook System section into your `~/.claude/settings.json` under `"hooks"`. Adjust paths to point to your local `src/mcp/` directory.

7. **Configure the MCP server** -- the `.mcp.json` in the repo root is picked up automatically by Claude Code when working in this directory. Update `WIZARD_CODEX_BINARY` if your build output is in a different path.

8. **Configure `config/default.yaml`** -- set your Anthropic API key and adjust workspace paths for your machine.

9. **Reload VS Code** -- press `Ctrl+Shift+P` and run "Developer: Reload Window" to load the extension.

10. **Verify** -- run `/dab-health` in Claude Code to check that desktop automation works, and `/instance-status` to verify the instance manager.

## Database

The shared SQLite database (`wizard_state.db`) is created automatically in the project root. It stores:

- **Instances**: Active Claude Code instances (id, project, hwnd, state, task)
- **Teams**: Team hierarchy with members, beliefs, dependencies, context
- **MagicHat Messages**: Mobile communication queue
- **Progress Snapshots**: Worker state checkpoints
- **Structured Memory**: Episodic, semantic, procedural, associative memories with decay
- **Memory Edges**: Knowledge graph with co-activation weights and Hebbian learning
- **Procedures**: Compiled multi-step patterns (ACT-R production compilation)
- **Impasses**: SOAR-style subgoal decomposition history
- **Hypotheses**: Bayesian tracking with evidence chains
- **Calibration**: Prediction accuracy history

## License

Proprietary. All rights reserved.
