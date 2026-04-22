# Reverse-Engineered Claude Runtime On This PC — 2026-04-23

## Scope

Primary active artifact:

- `C:\Users\Oleh\.local\bin\claude.exe`

Related VS Code packaged artifact:

- `C:\Users\Oleh\.vscode\extensions\anthropic.claude-code-2.1.114-win32-x64\resources\native-binary\claude.exe`

Related extension package:

- `C:\Users\Oleh\.vscode\extensions\anthropic.claude-code-2.1.114-win32-x64`

This note studies the active native Claude CLI/runtime on this PC first, then
compares it with the VS Code packaged native runtime and extension shell.

Confidence labels used throughout:

- `Verified`: directly observed from local CLI output, package metadata, PE
  metadata, hashes, local state inspection, or direct binary string search
- `Inferred`: strong deduction from verified evidence
- `Speculative`: plausible, but not confirmed locally

## Sources Inspected

- Active CLI:
  - `claude.exe --version`
  - `claude.exe --help`
  - `claude.exe auth --help`
  - `claude.exe mcp --help`
  - `claude.exe agents --help`
  - `claude.exe auto-mode --help`
  - `claude.exe install --help`
  - `claude.exe doctor --help`
  - `claude.exe mcp serve --help`
- VS Code extension package:
  - `package.json`
  - `README.md`
- Native artifact metadata:
  - file version info
  - SHA-256 hashes
  - `rizin -q -c "iI; iS"`
  - `rizin -q -c "s entry0; pd 120"`
  - representative `dumpbin /imports`
- Local persistent state:
  - `C:\Users\Oleh\.claude`
  - `C:\Users\Oleh\.claude.json`
  - `C:\Users\Oleh\AppData\Roaming\Claude`
  - `C:\Users\Oleh\AppData\Roaming\Claude Code`
- Direct string-anchor search inside the active native binary

## Artifact Identity And Packaging

### Active CLI/runtime

- `Verified`: `claude` in PowerShell resolves to
  `C:\Users\Oleh\.local\bin\claude.exe`.
- `Verified`: the active CLI reports version `2.1.117 (Claude Code)`.
- `Verified`: version metadata says:
  - `FileDescription: Claude Code`
  - `Product: Claude Code`
  - `InternalName: bun`
- `Verified`: the active binary size is `247,959,712` bytes.
- `Inferred`: the native Claude runtime is built as a Bun-packaged native
  executable rather than a small launcher around external scripts.

### VS Code packaged runtime

- `Verified`: the Anthropic VS Code extension also carries a native
  `claude.exe`.
- `Verified`: that packaged binary reports version `2.1.114 (Claude Code)`.
- `Verified`: the packaged binary size is `245,966,496` bytes.
- `Verified`: the active and packaged binaries are not identical.
  - active hash:
    `1EA41BAA6102C0AE3E3EA9D29A7CD809165DC498E82A8AE10D1E78A297EFEFA1`
  - extension hash:
    `6F4A961EA8A1D656C41DD71CBEF202CB71D13C443F86818C721167C33F8A51FD`
- `Inferred`: the standalone installed Claude and the VS Code bundled Claude
  are separate release artifacts on this PC, with the standalone one newer.

### VS Code extension shell

- `Verified`: the extension package is:
  - name: `claude-code`
  - display name: `Claude Code for VS Code`
  - version: `2.1.114`
  - publisher: `Anthropic`
  - main entry: `./extension.js`
- `Verified`: the extension contributes launch and integration settings such as:
  - `claudeCode.useTerminal`
  - `claudeCode.claudeProcessWrapper`
  - `claudeCode.initialPermissionMode`
  - `claudeCode.environmentVariables`
  - `claudeCode.usePythonEnvironment`
- `Verified`: the extension contributes `21` commands.
- `Verified`: representative extension commands include:
  - `claude-vscode.editor.open`
  - `claude-vscode.window.open`
  - `claude-vscode.createWorktree`
  - `claude-vscode.newConversation`
  - `claude-vscode.update`
  - `claude-vscode.terminal.open`
  - `claude-vscode.showLogs`
- `Verified`: the extension README explicitly says some agentic features can be
  configured only via the command-line interface.
- `Inferred`: the extension is an integration shell around a Claude runtime,
  not the core runtime itself.

## High-Level Runtime Decomposition

### Main command surface

- `Verified`: `claude --help` shows an interactive-by-default CLI with a large
  option surface.
- `Verified`: major behaviors visible in the CLI include:
  - interactive session by default
  - non-interactive print mode via `-p/--print`
  - continue and resume flows
  - named sessions
  - explicit session IDs
  - worktree creation
  - IDE auto-connect
  - Chrome integration
  - model selection
  - permission modes
  - MCP configuration
  - custom agents
  - plugins
  - skills
  - debug and debug-file output
  - budget, JSON schema, and streaming output for headless use

### Subcommand families

- `Verified`: the active CLI exposes these subcommands:
  - `agents`
  - `auth`
  - `auto-mode`
  - `doctor`
  - `install`
  - `mcp`
  - `plugin` / `plugins`
  - `setup-token`
  - `update` / `upgrade`
- `Verified`: `claude auth` manages login, logout, and auth status.
- `Verified`: `claude mcp` manages MCP servers and can also `serve`.
- `Verified`: `claude auto-mode` exposes classifier config, defaults, and
  critique tooling.
- `Inferred`: Claude is not just a single interactive shell; it is a
  stateful agent runtime with distinct subsystems for auth, MCP, plugin
  loading, auto-mode policy, and installation/update lifecycle.

## Native Binary Shape

### Active binary

- `Verified`: the active Claude binary is:
  - signed
  - `PE32+`
  - 64-bit
  - Windows CUI
  - not stripped at PE metadata level
  - NX enabled
  - PIE enabled
- `Verified`: the active binary uses these sections:
  - `.text`
  - `.rdata`
  - `.data`
  - `.pdata`
  - `.fptable`
  - `.tls`
  - `RDATA`
  - multiple `DATA*` segments
  - `.rsrc`
  - `.reloc`
  - `.bun`
- `Verified`: debug metadata points to
  `D:\bun\build\release\bun-profile.pdb`.
- `Inferred`: the `.bun` section is strong evidence that the runtime is shipped
  as a Bun-native executable with a large embedded application payload.

### Representative native capability surface

- `Verified`: representative imported APIs from the active Claude binary
  include:
  - `CreateNamedPipeW`
  - `ConnectNamedPipe`
  - `CreateProcessW`
  - `ReadDirectoryChangesW`
- `Inferred`: even without a full import audit, the active runtime clearly owns
  process spawning, local IPC, and directory watching directly.

### Entrypoint disassembly snapshot

- `Verified`: `rizin` disassembly of the active and packaged Claude binaries
  shows a nearly identical entry pattern:
  - tiny entry stub
  - call into a nearby startup routine
  - jump onward into a larger initialization path
- `Verified`: the next-stage startup code dynamically resolves:
  - `KERNEL32.DLL`
  - `AcquireSRWLockExclusive`
  - `ReleaseSRWLockExclusive`
- `Verified`: the same startup neighborhood performs PE/self-inspection by
  walking from the in-memory `MZ` base and checking image headers.
- `Verified`: the active startup path also calls `VirtualQuery` and
  `GetSystemInfo`.
- `Inferred`: Claude’s native bootstrap is not just Bun boilerplate; it
  includes runtime capability probing, low-level synchronization setup, and
  memory/image introspection before handing off to higher-level application
  logic.

### VS Code packaged binary

- `Verified`: the extension-packaged Claude binary has the same broad PE shape,
  including a `.bun` section and Bun-related debug path.
- `Verified`: its compile timestamp and file size differ from the active
  standalone binary.
- `Inferred`: the two Claude binaries are separate builds of the same overall
  runtime family, likely with mostly similar architecture but different release
  snapshots.

## Verified Binary String Anchors

- `Verified`: direct search inside the active native binary found these strings:
  - `history.jsonl`
  - `sessions`
  - `plugins`
  - `rules`
  - `projects`
  - `.credentials.json`
  - `permission-mode`
  - `--resume`
  - `mcp`
  - `agent`
  - `auto-mode`
  - `chrome`
  - `ide`
  - `worktree`
- `Inferred`: the binary carries a large amount of its own state-path and
  feature-surface metadata as plain embedded strings.

## Persistent Local State

### `C:\Users\Oleh\.claude`

- `Verified`: the active Claude runtime uses `C:\Users\Oleh\.claude` as its
  main persistent state root.
- `Verified`: this directory currently contains:
  - `history.jsonl`
  - `.credentials.json`
  - `settings.json`
  - `mcp-needs-auth-cache.json`
  - `backups`
  - `cache`
  - `chrome`
  - `debug`
  - `file-history`
  - `ide`
  - `memory`
  - `paste-cache`
  - `plans`
  - `plugins`
  - `projects`
  - `rules`
  - `session-env`
  - `sessions`
  - `shell-snapshots`
  - `tasks`
  - `telemetry`
- `Inferred`: the persistent layout directly mirrors major runtime subsystems:
  sessions, plans, memory, plugins, rules, IDE integration, Chrome integration,
  shell capture, telemetry, and task orchestration.

### Session and project transcript layout

- `Verified`: `.claude\sessions` currently contains lightweight JSON records.
- `Verified`: one sampled session file contains top-level fields:
  - `pid`
  - `sessionId`
  - `cwd`
  - `startedAt`
  - `version`
  - `kind`
  - `entrypoint`
- `Verified`: the sampled file recorded:
  - a concrete `sessionId`
  - `cwd`
  - runtime version `2.1.113`
- `Verified`: `.claude\projects` contains many sanitized path-based directories
  such as:
  - `C--Users-Oleh-Documents-GitHub-Wizard-Erasmus`
  - `C--Users-Oleh-Documents-GitHub-SlavaTask`
  - `C--Users-Oleh-Documents-GitHub-wa-bulk`
- `Verified`: inside a sampled project directory, per-session transcript files
  are stored as `<uuid>.jsonl`.
- `Verified`: sampled transcript rows include event records such as:
  - `ai-title`
  - `queue-operation`
  - `user`
  - `file-history-snapshot`
- `Verified`: sampled transcript rows also record metadata such as:
  - `entrypoint`
  - `cwd`
  - `permissionMode`
  - `version`
  - `gitBranch`
  - `slug`
- `Inferred`: Claude separates:
  - lightweight active session descriptors under `.claude/sessions`
  - richer per-project transcript/event logs under `.claude/projects/.../*.jsonl`

### `C:\Users\Oleh\.claude.json`

- `Verified`: `.claude.json` exists separately from `.claude/settings.json`.
- `Verified`: it stores global native-install state and usage metadata such as:
  - `installMethod`
  - `autoUpdates`
  - `projects`
  - `mcpServers`
  - `oauthAccount`
  - cached feature flags
  - usage counters
  - onboarding state
  - model option caches
- `Verified`: `installMethod` is `native`.
- `Verified`: `autoUpdates` is `false`.
- `Verified`: the `projects` object stores per-project trust, MCP, and recent
  session metrics.
- `Verified`: for `Wizard_Erasmus`, the project state includes a configured
  stdio MCP server named `wizard-claude`.
- `Inferred`: `.claude.json` is effectively a user-level operational state
  database for the native runtime, while `.claude/settings.json` is a narrower
  configuration file.

### `C:\Users\Oleh\.claude\settings.json`

- `Verified`: this settings file contains top-level keys:
  - `permissions`
  - `model`
  - `hooks`
  - `enabledPlugins`
  - `effortLevel`
  - `voice`
  - `skipDangerousModePermissionPrompt`
  - `voiceEnabled`
- `Inferred`: Claude separates durable user settings from broader runtime state,
  caches, and project telemetry.

### `AppData\Roaming\Claude*`

- `Verified`: `C:\Users\Oleh\AppData\Roaming\Claude` and
  `C:\Users\Oleh\AppData\Roaming\Claude Code` also exist.
- `Inferred`: the native runtime and desktop/integration surfaces likely use a
  mix of home-directory and roaming-appdata storage, though the active CLI
  clearly centers on `C:\Users\Oleh\.claude`.

## Caching And Token Saving

### Local cache and memory stores

- `Verified`: `C:\Users\Oleh\.claude` contains several cache-oriented roots:
  - `cache`
  - `memory`
  - `paste-cache`
  - `file-history`
  - `shell-snapshots`
- `Verified`: `C:\Users\Oleh\.claude\cache` currently contains:
  - `tool_cache.sqlite`
  - `changelog.md`
  - `gemini_self_improve`
- `Verified`: the current cache directory footprint is about `5.15` MB across
  two files on this machine.
- `Inferred`: Claude separates durable session/transcript state from reusable
  local cache and memory state.

### Tool cache database

- `Verified`: `tool_cache.sqlite` contains:
  - `tool_cache`
  - `cache_deps`
  - `cache_miss_reasons`
  - `cache_stats_daily`
  - `edit_progress_events`
- `Verified`: the `tool_cache` table stores:
  - cache key
  - tool name
  - canonical input
  - output text
  - file dependencies
  - project dir
  - created/last-hit timestamps
  - hit count
  - bytes out
  - TTL seconds
  - source agent
- `Verified`: sampled row counts on this machine are:
  - `tool_cache`: `126`
  - `cache_stats_daily`: `2`
  - `cache_miss_reasons`: `1385`
- `Inferred`: Claude has a real dependency-aware local tool-result cache with
  invalidation telemetry, not just an opaque blob store.

### Prompt-cache and compaction signals

- `Verified`: `claude --help` exposes
  `--exclude-dynamic-system-prompt-sections`.
- `Verified`: its help text explicitly says this
  "improves cross-user prompt-cache reuse."
- `Verified`: `claude --help` also exposes `--bare`, which skips:
  - hooks
  - plugin sync
  - auto-memory
  - background prefetches
  - keychain reads
  - `CLAUDE.md` auto-discovery
- `Verified`: local `.claude.json` contains cache- and compaction-related
  feature/config keys such as:
  - `tengu_compact_cache_prefix`
  - `tengu_system_prompt_global_cache`
  - `tengu_prompt_cache_1h_config`
  - `tengu_sm_compact_config`
  - `minimumMessageTokensToInit`
  - `minimumTokensBetweenUpdate`
  - `rolling_compact`
- `Verified`: local usage/cache counters in `.claude.json` include:
  - `cacheReadInputTokens`
  - `cacheCreationInputTokens`
  - `lastTotalCacheReadInputTokens`
  - `lastTotalCacheCreationInputTokens`
- `Inferred`: Claude is explicitly optimized around prompt-cache reuse and
  rolling compaction of long sessions, and it tracks cache-read token savings
  separately from ordinary input tokens.

### Session persistence versus token burn

- `Verified`: `claude --help` exposes:
  - `--continue`
  - `--resume`
  - `--fork-session`
  - `--no-session-persistence`
- `Verified`: local `settings.json` contains a `PreCompact` hook entry.
- `Inferred`: Claude keeps enough local transcript state to restore long
  sessions, but also has an explicit pre-compaction phase where history can be
  reduced before the next model turn.

## Action And Interaction Flows

### Interactive session flow

- `Verified`: interactive mode is the default.
- `Verified`: resume surfaces include:
  - `-c/--continue`
  - `-r/--resume [value]`
  - `--fork-session`
  - `--session-id`
  - `--from-pr [value]`
- `Verified`: the CLI help explicitly says resume can open an interactive picker
  with an optional search term.
- `Inferred`: the runtime maintains a persistent session index and session store
  under `.claude/sessions`, `.claude/projects/.../*.jsonl`, and `history.jsonl`
  to power interactive restore.

### Non-interactive / structured flow

- `Verified`: `-p/--print` enables headless output and supports:
  - text output
  - JSON output
  - stream-JSON output
  - JSON schema validation
  - streaming input mode
  - max budget
  - output replay and partial messages
- `Inferred`: Claude has a formal machine-facing headless execution path, even
  though it is presented primarily as a CLI.

### MCP and plugin flow

- `Verified`: `claude mcp` supports:
  - `add`
  - `add-json`
  - `get`
  - `list`
  - `remove`
  - `reset-project-choices`
  - `serve`
- `Verified`: `claude --help` supports:
  - `--mcp-config`
  - `--strict-mcp-config`
  - `--plugin-dir`
  - plugin management subcommands
- `Inferred`: MCP and plugin loading are first-class runtime capabilities, not
  just extension-only features.

### Install and health-check flow

- `Verified`: `claude install` explicitly installs a native build and can target
  `stable`, `latest`, or a specific version.
- `Verified`: `claude doctor` is specifically described as an auto-updater
  health check.
- `Verified`: `claude mcp serve` starts a Claude Code MCP server directly.
- `Inferred`: the active CLI includes its own installation and updater control
  plane, not just conversation/runtime commands.

### Permission and policy flow

- `Verified`: visible permission modes include:
  - `acceptEdits`
  - `auto`
  - `bypassPermissions`
  - `default`
  - `dontAsk`
  - `plan`
- `Verified`: the runtime also exposes:
  - `--allow-dangerously-skip-permissions`
  - `--dangerously-skip-permissions`
- `Verified`: `claude auto-mode` exposes configuration and rule critique.
- `Inferred`: Claude has at least two distinct policy layers:
  - explicit user-selected permission mode
  - an auto-mode classifier/rules subsystem

### IDE and Chrome flow

- `Verified`: CLI help includes `--ide` and `--chrome`.
- `Verified`: `.claude` contains both `ide` and `chrome` directories.
- `Verified`: the VS Code extension contributes settings specifically for how
  the runtime is launched inside the editor.
- `Inferred`: the same core Claude runtime is designed to operate both as a
  terminal agent and as a backend for IDE and browser-adjacent integrations.

## Runtime Model

- `Inferred`: the Claude runtime on this PC looks like:
  - native Bun-based executable
  - local state root under `.claude`
  - project-aware trust/MCP/session model
  - interactive TUI-first UX
  - structured headless output path
  - extension and integration shells around the same core runtime family
- `Inferred`: the active standalone native binary is the primary artifact for
  actual terminal use, while the VS Code extension packages an older copy of the
  same runtime family for editor integration.

## Improvement Analysis

### 1. Better official architecture introspection

- `Verified`: the CLI exposes many capabilities, but there is no single
  user-facing `debug architecture` style command.
- `Inferred`: a built-in architecture or state-introspection command would make
  wrapper and extension integration far easier to reason about.

### 2. Better explanation of storage roles

- `Verified`: Claude uses both:
  - `.claude/settings.json`
  - `.claude.json`
  - many structured directories under `.claude`
- `Inferred`: official documentation should clarify which file owns:
  - user settings
  - session state
  - project trust
  - MCP configuration
  - telemetry and caches

### 3. Better separation between native runtime and extension shell

- `Verified`: the extension bundles its own Claude runtime copy, and the active
  installed runtime is newer.
- `Inferred`: explicit version and capability compatibility reporting between
  extension shell and native runtime would reduce confusion when both are
  installed.

### 4. Better session / picker diagnostics

- `Verified`: the runtime visibly supports continue, resume, PR-linked session
  resume, and session forking.
- `Inferred`: a debug surface that explains which session stores were consulted
  would help diagnose stale or missing conversation lists.

### 5. Better exposure of auto-mode logic

- `Verified`: `auto-mode` exists and exposes config/defaults/critique, which is
  unusually explicit compared with many CLIs.
- `Inferred`: extending that transparency to permission decisions, tool gating,
  and MCP approval paths would make Claude easier to integrate and debug.

## Bottom Line

- `Verified`: the active Claude runtime on this PC is a large native Bun-based
  Windows executable with a broad agent surface:
  auth, MCP, plugins, agents, auto-mode, IDE/Chrome integration, worktrees,
  session restore, and structured headless output.
- `Verified`: the active standalone Claude CLI and the VS Code bundled Claude
  runtime are different versions of the same runtime family.
- `Verified`: the local state model is rich and explicit under `C:\Users\Oleh\.claude`
  plus `.claude.json`.
- `Inferred`: Claude is architecturally closer to a stateful local agent runtime
  with multiple integration shells than to a simple terminal chatbot binary.
