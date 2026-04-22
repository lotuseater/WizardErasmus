# Reverse-Engineered Gemini Runtime On This PC — 2026-04-23

## Scope

Primary active artifact:

- PowerShell shim:
  `C:\Users\Oleh\AppData\Roaming\npm\gemini.ps1`
- Active npm package:
  `C:\Users\Oleh\AppData\Roaming\npm\node_modules\@google\gemini-cli`
- Active bundle entry:
  `C:\Users\Oleh\AppData\Roaming\npm\node_modules\@google\gemini-cli\bundle\gemini.js`

Related VS Code extension package:

- `C:\Users\Oleh\.vscode\extensions\google.geminicodeassist-2.78.0`

This note studies the active Gemini CLI/runtime on this PC first, then the VS
Code extension package as a separate integration shell.

Confidence labels used throughout:

- `Verified`: directly observed from local CLI output, package metadata, bundle
  layout, README text, local state inspection, or string search across the
  bundle
- `Inferred`: strong deduction from verified evidence
- `Speculative`: plausible, but not confirmed locally

## Sources Inspected

- Active CLI:
  - `gemini --version`
  - `gemini --help`
  - `gemini mcp --help`
  - `gemini skills --help`
  - `gemini extensions --help`
  - `gemini hooks --help`
- Active package:
  - `@google/gemini-cli/package.json`
  - `README.md`
  - `bundle/` file layout
  - PowerShell shim contents
  - `bundle/gemini.js`
  - keyword search across the bundle
- Local persistent state:
  - `C:\Users\Oleh\.gemini`
- VS Code extension package:
  - `google.geminicodeassist-2.78.0/package.json`
  - `README.md`
- Bundle-level keyword search across the active Gemini bundle

## Artifact Identity And Packaging

### Active CLI/runtime

- `Verified`: `gemini` in PowerShell resolves to
  `C:\Users\Oleh\AppData\Roaming\npm\gemini.ps1`.
- `Verified`: that PowerShell shim launches Node against:
  `node_modules/@google/gemini-cli/bundle/gemini.js`.
- `Verified`: the active CLI reports version `0.38.1`.
- `Verified`: the npm package metadata says:
  - name: `@google/gemini-cli`
  - description: `Gemini CLI`
  - version: `0.38.1`
  - type: `module`
  - bin: `gemini -> bundle/gemini.js`
- `Verified`: the package repository points to
  `https://github.com/google-gemini/gemini-cli.git`.
- `Verified`: the package README describes Gemini CLI as an open-source terminal
  AI agent.
- `Inferred`: unlike Claude or Codex on this PC, Gemini is not a native
  Windows executable; it is a Node/npm-distributed bundled JavaScript runtime.

### VS Code extension shell

- `Verified`: the installed Gemini VS Code extension is:
  - name: `geminicodeassist`
  - display name: `Gemini Code Assist`
  - version: `2.78.0`
  - publisher: `google`
  - main entry: `./dist/extension.js`
- `Verified`: a recursive scan of the extension found:
  - `package.json`
  - `README.md`
  - images/readme assets
- `Verified`: that scan did not reveal a bundled `gemini.exe` or a comparable
  native CLI payload.
- `Verified`: the VS Code extension contributes `45` commands and `30`
  configuration keys.
- `Verified`: representative extension commands include:
  - `geminicodeassist.signin`
  - `geminicodeassist.startagent`
  - `geminicodeassist.stopagent`
  - `geminicodeassist.generateCode`
  - `geminicodeassist.addFileToContext`
  - `geminicodeassist.terminal.addSelectionToChatContext`
- `Verified`: representative extension settings include:
  - `geminicodeassist.project`
  - `geminicodeassist.verboseLogging`
  - `geminicodeassist.enableTelemetry`
  - `geminicodeassist.localCodebaseAwareness`
  - `geminicodeassist.rules`
  - `geminicodeassist.agentYoloMode`
  - `geminicodeassist.agentDebugMode`
- `Inferred`: on this PC, the VS Code extension is an editor integration shell,
  while the actual CLI runtime is the separate npm package.

## High-Level Runtime Decomposition

### Main command surface

- `Verified`: `gemini --help` presents an interactive-by-default CLI with a
  headless mode via `--prompt`.
- `Verified`: major visible runtime capabilities include:
  - interactive CLI
  - headless prompt mode
  - interactive prompt-and-continue mode
  - worktree creation
  - sandboxing
  - approval modes
  - policy files
  - ACP mode
  - MCP server management
  - extensions
  - skills
  - hooks
  - session resume/list/delete
  - multiple output formats
  - screen-reader support

### Subcommand families

- `Verified`: top-level subcommand groups include:
  - `mcp`
  - `extensions`
  - `skills`
  - `hooks`
- `Verified`: `gemini mcp` manages configured MCP servers.
- `Verified`: `gemini skills` manages agent skills and supports install, link,
  enable, disable, and uninstall.
- `Verified`: `gemini extensions` manages install, update, validate, config,
  link, enable/disable, and boilerplate generation.
- `Verified`: `gemini hooks` currently exposes at least:
  - `migrate`
- `Verified`: `gemini hooks migrate` is explicitly for migrating hooks from
  Claude Code to Gemini CLI.
- `Inferred`: Gemini intentionally models itself as an extensible agent runtime
  with a plugin-like ecosystem and explicit migration paths from competing
  tools.

## Runtime Packaging And Bundle Shape

### Active bundle layout

- `Verified`: the active runtime bundle contains:
  - `gemini.js`
  - multiple large `chunk-*.js` files
  - several `interactiveCli-*.js` bundles
  - `core-*.js`
  - `memoryDiscovery-*.js`
  - `oauth2-provider-*.js`
  - `devtools-*.js`
  - `devtoolsService-*.js`
  - `tree-sitter-bash-*.js`
  - `tree-sitter-*.js`
  - `builtin/`
  - `bundled/`
  - `node_modules/`
  - `policies/`
  - macOS sandbox policy files
- `Verified`: the top-level bundle entry `gemini.js` itself is large
  (`553,015` bytes) and dispatches into many chunked modules.
- `Verified`: some bundle chunks are very large, including:
  - `chunk-QVG5CRLZ.js`
  - `chunk-VTZC6I7F.js`
  - `chunk-XGCOPSUV.js`
  - `chunk-ZTFHMKKJ.js`
- `Inferred`: the CLI is shipped as a pre-bundled application with most logic
  already compiled into large JS chunks, not as a thin script around many loose
  source files.

### Bundle entry decomposition

- `Verified`: the top of `bundle/gemini.js` is readable ESM, not a native
  stub.
- `Verified`: `gemini.js` imports a large runtime surface directly from bundled
  chunks, including:
  - `BuiltinCommandLoader`
  - `CommandService`
  - `ExtensionManager`
  - `SessionSelector`
  - `cleanupCheckpoints`
  - `cleanupExpiredSessions`
  - `cleanupToolOutputFiles`
  - `loadSettings`
  - `loadTrustedFolders`
  - `ShellExecutionService`
  - `PolicyIntegrityManager`
  - `UserAccountManager`
  - `createPolicyEngineConfig`
  - `createWorktreeService`
  - `getCheckpointInfoList`
  - `listExtensions`
  - `listMemoryFiles`
  - `performInit`
  - `performRestore`
  - `refreshMemory`
  - `showMemory`
  - `terminalCapabilityManager`
  - `uiTelemetryService`
  - `writeToStdout`
  - `writeToStderr`
- `Inferred`: the main entry script is effectively a composition root for the
  runtime, wiring together commands, policies, auth, memory, sessions,
  extensions, MCP, PTY/shell execution, and cleanup tasks.

### Bundled dependencies and notable assets

- `Verified`: the package includes optional/runtime dependencies such as:
  - `@lydell/node-pty`
  - `@lydell/node-pty-win32-x64`
  - `keytar`
  - `node-pty`
- `Verified`: the bundle also includes:
  - `chrome-devtools-mcp.mjs`
  - `gemini-cli-devtools`
  - tree-sitter assets
  - policy files
  - machine-id helpers per platform
- `Inferred`: the runtime directly supports:
  - PTY-backed terminal orchestration
  - MCP integration
  - devtools integration
  - policy-engine driven execution control
  - project memory/context discovery

## Verified Bundle String Signals

- `Verified`: searching the bundled JS files found repeated occurrences of:
  - `resume`
  - `list-sessions`
  - `delete-session`
  - `checkpoint`
  - `history`
  - `sandbox`
  - `approval-mode`
  - `policy`
  - `acp`
  - `mcp`
  - `extensions`
  - `skills`
  - `hooks`
  - `oauth`
  - `trustedFolders`
  - `projects.json`
  - `GEMINI.md`
  - `memory`
- `Verified`: these strings appear across:
  - `gemini.js`
  - multiple large `chunk-*.js` bundles
  - `interactiveCli-*.js`
  - `core-*.js`
  - `memoryDiscovery-*.js`
- `Inferred`: the active runtime bundles its own logic for session persistence,
  checkpointing, sandbox/policy handling, MCP, skill/extension systems,
  authentication, project memory discovery, and trusted-folder management.

## Persistent Local State

### `C:\Users\Oleh\.gemini`

- `Verified`: the active Gemini runtime uses `C:\Users\Oleh\.gemini` as its
  main local state root.
- `Verified`: this directory currently contains:
  - `history`
  - `tmp`
  - `google_accounts.json`
  - `installation_id`
  - `oauth_creds.json`
  - `projects.json`
  - `settings.json`
  - `state.json`
  - `trusted_hooks.json`
  - `trustedFolders.json`

### State files

- `Verified`: `settings.json` contains top-level keys:
  - `security`
  - `general`
  - `output`
  - `ui`
  - `model`
  - `tools`
  - `experimental`
  - `ide`
- `Verified`: `state.json` contains top-level keys:
  - `tipsShown`
  - `startupWarningCounts`
  - `focusUiEnabled`
  - `defaultBannerShownCount`
- `Verified`: `projects.json` contains a `projects` mapping from absolute local
  paths to project names.
- `Verified`: the recorded Gemini project map on this PC includes entries such
  as:
  - `wizard_erasmus`
  - `applehedgehog`
  - `serial_to_google_doc_topdown`
  - `browser_ai_hand`
  - `logs`
  - `slavatask`
- `Inferred`: Gemini maintains a project registry separate from raw session
  history, similar in purpose to Codex and Claude project-aware state stores.

### Auth and trust files

- `Verified`: `.gemini` stores:
  - `google_accounts.json`
  - `oauth_creds.json`
  - `trusted_hooks.json`
  - `trustedFolders.json`
- `Inferred`: the runtime has explicit local trust and auth layers for:
  - Google account selection
  - OAuth credentials
  - hook trust
  - trusted workspace folders

### History and temp layout

- `Verified`: `.gemini\history` contains both:
  - human-readable project names such as `wizard-erasmus`, `slavatask`,
    `serial-to-google-doc-topdown`
  - long hashed directory names
- `Verified`: `.gemini\tmp` mirrors that pattern and also contains extra runtime
  directories such as:
  - `background-processes`
  - `bin`
- `Verified`: a sampled project-named history directory contains lightweight
  repository marker files such as:
  - `.git`
  - `.gitconfig`
  - `.gitignore`
  - `.project_root`
- `Verified`: a sampled hashed history directory contains a similar lightweight
  repository marker layout.
- `Inferred`: Gemini likely materializes per-project or per-session lightweight
  workspace mirrors/snapshots under both `history` and `tmp`, rather than using
  a single flat transcript file model.

### Settings decomposition

- `Verified`: `.gemini/settings.json` has these top-level sections:
  - `security`
  - `general`
  - `output`
  - `ui`
  - `model`
  - `tools`
  - `experimental`
  - `ide`
- `Verified`: sampled nested keys show:
  - `security.auth`
  - `general.defaultApprovalMode`
  - `general.plan`
  - `output.format`
  - `ui.inlineThinkingMode`
  - `ui.showStatusInTitle`
  - `ui.showCitations`
  - `tools.sandboxNetworkAccess`
  - `tools.sandboxAllowedPaths`
  - `experimental.worktrees`
  - `experimental.modelSteering`
  - `ide.enabled`
- `Inferred`: Gemini’s config model is intentionally split across auth,
  approval, UI, model, tool sandboxing, experimental features, and IDE linkage.

## Caching And Token Saving

### Local state footprint relevant to caching

- `Verified`: `C:\Users\Oleh\.gemini` currently contains:
  - `history`
  - `tmp`
  - `settings.json`
  - `projects.json`
  - `state.json`
- `Verified`: current on-disk footprints are:
  - `.gemini/history`: `1084` files, about `62.8` MB
  - `.gemini/tmp`: `3382` files, about `115.0` MB
- `Inferred`: Gemini leans heavily on filesystem-backed local state for session
  restore, temp workspaces, and intermediate execution artifacts.

### Bundle-level context management features

- `Verified`: the active bundle contains explicit context-management settings
  definitions.
- `Verified`: `contextManagement.historyWindow.maxTokens` defaults to `150000`
  and is described as:
  - "The number of tokens to allow before triggering compression."
- `Verified`: `contextManagement.historyWindow.retainedTokens` defaults to
  `40000`.
- `Verified`: `contextManagement.messageLimits.normalMaxTokens` defaults to
  `2500`.
- `Verified`: `contextManagement.messageLimits.retainedMaxTokens` defaults to
  `12000` and is described as the maximum tokens a single turn can consume
  before truncation.
- `Verified`: Gemini also defines `truncateToolOutputThreshold`, described as
  the maximum characters to show before tool output truncation.
- `Inferred`: Gemini has a built-in history-compression and per-turn
  truncation pipeline, with explicit retained-context budgets rather than only
  ad hoc clipping.

### Checkpointing, compression, and history distillation

- `Verified`: the bundle imports and uses:
  - `cleanupCheckpoints`
  - `cleanupExpiredSessions`
  - `convertSessionToClientHistory`
  - `getTruncatedCheckpointNames`
  - `stripThoughtsFromHistory`
- `Verified`: the bundled settings schema defines:
  - `checkpointing.enabled`
  - hook execution "before chat history compression"
  - a `contextManagement` section for "agent history and tool distillation
    context management"
- `Verified`: bundle strings explicitly mention:
  - session checkpointing for recovery
  - history compression
  - tool distillation
- `Inferred`: Gemini uses checkpointing plus history/tool distillation as its
  main strategy for keeping long-running agent sessions recoverable without
  replaying every raw detail forever.

### In-process and bundle cache signals

- `Verified`: the bundle imports `createCache` and `lru-cache`.
- `Verified`: it also defines a `settingsCache`.
- `Verified`: the top-level bundle exposes `tokenLimit`.
- `Inferred`: in addition to filesystem state, Gemini uses in-process caching
  for settings and runtime objects, while the larger token-saving logic lives in
  explicit history-compression and truncation subsystems.

## Action And Interaction Flows

### Interactive and headless flow

- `Verified`: interactive mode is the default.
- `Verified`: headless mode uses `-p/--prompt`.
- `Verified`: `-i/--prompt-interactive` executes an initial prompt and stays in
  interactive mode.
- `Verified`: output modes include:
  - `text`
  - `json`
  - `stream-json`
- `Inferred`: Gemini supports both human-oriented terminal interaction and
  structured automation-friendly invocation.

### Session flow

- `Verified`: session-related options include:
  - `--resume`
  - `--list-sessions`
  - `--delete-session`
- `Verified`: the help text indicates:
  - `--resume latest`
  - index-based session selection
  - current-project scoped session listing
- `Verified`: bundle strings and local state both reinforce that history and
  checkpointing are first-class concepts.
- `Inferred`: Gemini likely uses the `.gemini/history` directory and project
  registry together to drive session restore and checkpointing.

### Permission, policy, and sandbox flow

- `Verified`: the CLI exposes:
  - `--sandbox`
  - `--approval-mode`
  - `--policy`
  - `--admin-policy`
  - deprecated `--allowed-tools`
  - `--yolo`
- `Verified`: approval mode choices are:
  - `default`
  - `auto_edit`
  - `yolo`
  - `plan`
- `Verified`: the package ships policy files and sandbox policy assets.
- `Inferred`: Gemini’s execution control is policy-engine centric, with tool
  approvals and sandbox behavior treated as configurable runtime policy rather
  than only prompt-level behavior.

### Runtime cleanup and restore flow

- `Verified`: `gemini.js` imports cleanup and restore helpers such as:
  - `cleanupCheckpoints`
  - `cleanupExpiredSessions`
  - `cleanupToolOutputFiles`
  - `performRestore`
  - `performInit`
- `Verified`: the CLI exposes resume, list, and delete session flows.
- `Inferred`: session lifecycle management is a first-class runtime subsystem
  with explicit cleanup and restore phases, not a thin history append-only path.

### MCP, skills, extensions, and hooks flow

- `Verified`: Gemini has explicit subcommands for:
  - MCP server management
  - extension management
  - skill management
  - hook management
- `Verified`: extension operations include:
  - install
  - uninstall
  - update
  - disable / enable
  - link
  - new
  - validate
  - config
- `Verified`: skill operations include:
  - list
  - enable / disable
  - install
  - link
  - uninstall
- `Verified`: `hooks migrate` explicitly mentions migration from Claude Code.
- `Inferred`: Gemini has an ecosystem/runtime architecture that combines:
  - MCP servers
  - extensions
  - skills
  - hooks
  as separate but interacting capability layers.

### ACP and devtools flow

- `Verified`: the CLI exposes `--acp`.
- `Verified`: the bundle includes:
  - `gemini-cli-devtools`
  - `chrome-devtools-mcp.mjs`
  - multiple `devtoolsService-*.js` bundles
- `Inferred`: ACP and devtools support are meaningful runtime features, not
  incidental dependencies.

## VS Code Extension Context

- `Verified`: the Gemini Code Assist extension is a JavaScript extension with
  `./dist/extension.js` as the main entry.
- `Verified`: the extension contributes a broad settings surface including:
  - enable/disable
  - verbose logging
  - telemetry
  - project selection
  - inline suggestion behavior
  - local codebase awareness
  - context exclusion files
  - custom commands
  - rules
- `Verified`: the README describes chat, code generation, citations, testing,
  debugging, and cloud/infrastructure assistance.
- `Inferred`: the extension is an IDE-native product shell for Gemini features,
  while the installed npm CLI is a separate terminal-first runtime product.
- `Inferred`: unlike Claude’s VS Code package, the Gemini extension on this PC
  does not visibly embed the active CLI runtime as a native binary payload.

## Runtime Model

- `Inferred`: Gemini on this PC looks like:
  - Node/npm-distributed bundled runtime
  - PowerShell shim into `bundle/gemini.js`
  - local state root under `.gemini`
  - interactive terminal UX by default
  - headless automation mode
  - explicit session/history/checkpoint support
  - policy-engine and approval-mode controls
  - MCP + extensions + skills + hooks capability stack
  - separate VS Code extension shell for IDE use
- `Inferred`: Gemini is architecturally closer to a bundled JavaScript agent
  platform than to a single-script CLI.

## Improvement Analysis

### 1. Better runtime self-description

- `Verified`: the CLI exposes many capabilities, but there is no single
  diagnostic command that explains the runtime architecture and storage model.
- `Inferred`: a `gemini debug architecture` or `gemini debug state` command
  would greatly reduce black-box investigation effort.

### 2. Better documentation of local state files

- `Verified`: `.gemini` contains several durable stores:
  projects, state, auth, trusted hooks, trusted folders, history, and temp.
- `Inferred`: official docs should explain which files are:
  - authoritative
  - cache-like
  - safe to inspect
  - safe to reset

### 3. Better separation between CLI runtime and VS Code extension

- `Verified`: the active CLI and the VS Code extension are clearly separate
  installation paths on this PC.
- `Inferred`: official docs should make that distinction more explicit so users
  understand when they are debugging:
  - terminal runtime issues
  - extension UX issues
  - shared auth/project state

### 4. Better session/index diagnostics

- `Verified`: Gemini exposes resume/list/delete session commands and stores
  project and history state locally.
- `Inferred`: a diagnostics surface that explains how session listing is built
  would help investigate stale or missing session history.

### 5. Better documentation of capability layers

- `Verified`: Gemini has separate surfaces for:
  MCP, extensions, skills, hooks, ACP, and policy.
- `Inferred`: users would benefit from a clearer capability map showing how
  those layers interact and which one should be used for which kind of
  integration.

## Bottom Line

- `Verified`: the active Gemini runtime on this PC is an npm-installed,
  Node-based bundled CLI rooted at `@google/gemini-cli 0.38.1`.
- `Verified`: it has first-class support for sessions, checkpointing, policies,
  sandboxing, MCP, extensions, skills, hooks, auth, and project-aware local
  state.
- `Verified`: the VS Code Gemini Code Assist extension appears to be a separate
  JavaScript editor integration shell rather than a packaged copy of the active
  CLI runtime.
- `Inferred`: Gemini is best understood here as a bundled JavaScript agent
  runtime plus separate IDE integrations, not as a minimal terminal wrapper.
