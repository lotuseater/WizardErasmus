# Reverse-Engineered Stock `codex.exe` Architecture — 2026-04-22

## Scope

Target artifact:

- `C:\Users\Oleh\.vscode\extensions\openai.chatgpt-26.415.20818-win32-x64\bin\windows-x86_64\codex.exe`

This note studies the stock VS Code extension binary, not the local Wizard
wrapper chain or the patched copies currently used for day-to-day launches on
this PC.

Confidence labels used throughout:

- `Verified`: directly observed from local CLI output, generated artifacts,
  installed tools, PE metadata, imports/exports, runtime observation, or local
  state inspection
- `Inferred`: strong deduction from verified evidence
- `Speculative`: plausible, but not confirmed locally

## What Changed In Pass 2

- `Verified`: the app-server protocol surface is much larger and more formal
  than pass 1 showed.
  - `generate-ts` exposes exact request, notification, and server-initiated
    approval method names.
- `Verified`: `~/.codex/state_5.sqlite` is a real structured state database,
  not just an opaque cache.
  - It stores thread metadata, thread spawn edges, remote-control enrollments,
    dynamic tools, staged outputs, and job state.
- `Verified`: the stock binary contains direct string anchors for:
  - `session_index.jsonl`
  - `thread/start`
  - `thread/resume`
  - `turn/start`
  - `review/start`
  - `readyz`
  - `healthz`
  - `ThreadStartParams`
  - `windowsSandbox/setupCompleted`
- `Verified`: the app-server and exec-server loopback listeners were confirmed
  again from the stock binary.
- `Corrective note`: the earlier claim that the stock binary visibly embedded
  Rust source-path strings such as `rollout/src/session_index.rs` was not
  reverified in the stock extension binary during this pass, so those paths are
  not used as evidence here.

## Sources Inspected

- Stock binary help surfaces:
  - `codex.exe --help`
  - `codex.exe resume --help`
  - `codex.exe fork --help`
  - `codex.exe exec --help`
  - `codex.exe debug --help`
  - `codex.exe app-server --help`
  - `codex.exe mcp --help`
  - `codex.exe mcp-server --help`
  - `codex.exe sandbox --help`
  - `codex.exe cloud --help`
- VS Code extension metadata:
  - `package.json`
  - `readme.md`
- PE metadata and imports:
  - `dumpbin /headers`
  - `dumpbin /imports`
  - `rz-bin -I`
  - `rz-bin -i`
  - `rz-bin -E`
  - `rizin -q -c "iI; iS"`
- Generated protocol artifacts:
  - `codex app-server generate-json-schema --out ...`
  - `codex app-server generate-ts --out ...`
- Runtime observation:
  - start `app-server` on loopback
  - start `exec-server` on loopback
  - inspect emitted addresses and listener behavior
- Local persistent state inspection:
  - `state_5.sqlite`
  - `logs_2.sqlite`
  - `~/.codex` file layout
- Direct binary string-anchor search on the stock binary

## Free Tool Primer

### `dumpbin.exe`

- `Verified`: Microsoft PE/COFF inspection tool from Visual Studio.
- Best use:
  - PE headers
  - sections
  - imports
  - TLS
  - load config
  - resources
- Limitation:
  - weak for large-scale function recovery and cross-reference work.

### `Rizin`

- `Verified`: installed locally at `C:\Program Files\Rizin\bin\rizin.exe`.
- Best use:
  - PE metadata
  - imports/exports
  - targeted disassembly
  - section layout
- Practical result here:
  - good for metadata and selected disassembly
  - weaker than hoped for scripted xref recovery on this 200+ MB PE without
    interactive analysis work.

### `Cutter`

- `Verified`: installed and callable as `cutter.exe`.
- Best use:
  - interactive navigation over Rizin analysis
  - graph browsing
  - manual cross-reference work
- Limitation in this pass:
  - not used as the main evidence source because the deeper unattended pass was
    kept non-GUI after popup-heavy tools became disruptive.

### `x64dbg`

- `Verified`: installed at
  `C:\Users\Oleh\AppData\Local\Microsoft\WinGet\Packages\x64dbg.x64dbg_Microsoft.Winget.Source_8wekyb3d8bbwe\release\x64\x64dbg.exe`.
- Best use:
  - live stepping and breakpoint-based tracing
- Limitation in this pass:
  - launching it was intrusive in the current desktop session, so it was
    stopped and not used for sustained evidence gathering.

### `Process Monitor`

- `Verified`: installed as `procmon.exe`.
- Best use:
  - file, registry, process, and network tracing
- Limitation in this pass:
  - first unattended runs caused popups and access-noise in this session, so it
    was not used as a trusted final evidence source.

### `llvm-objdump.exe`

- `Verified`: present locally, but the installed copy is from
  `C:\LLVM-ET-Arm` and failed against this x86-64 PE.
- Limitation:
  - not usable for this target on this machine.

### Ghidra

- `Verified`: not installed in this pass.
- `Inferred`: if a future static pass needs stronger decompiler-grade recovery,
  Ghidra remains the strongest free next tool.

## Artifact Identity And Packaging

- `Verified`: extension package name is `chatgpt`, publisher `openai`, version
  `26.415.20818`.
- `Verified`: the extension display name is `Codex – OpenAI’s coding agent`.
- `Verified`: the binary size on disk is `209,457,616` bytes.
- `Verified`: the extension contributes the application-level setting
  `chatgpt.cliExecutable`.
- `Verified`: the extension UI and webview assets are packaged alongside the
  binary.
- `Inferred`: `codex.exe` is one major runtime component of the extension, not
  the whole product.

## High-Level Binary Decomposition

### Command families

- `Verified`: the binary exposes these primary command families:
  - interactive CLI entry
  - `exec`
  - `review`
  - `login`
  - `logout`
  - `mcp`
  - `marketplace`
  - `mcp-server`
  - `app-server`
  - `sandbox`
  - `debug`
  - `apply`
  - `resume`
  - `fork`
  - `cloud`
  - `exec-server`
  - `features`

### Subsystems now directly evidenced

- `Verified`: the help surfaces and generated protocol files prove the binary
  contains at least these functional domains:
  - CLI dispatch and TUI session entry
  - thread/session lifecycle management
  - turn/review orchestration
  - file-system RPC
  - command execution RPC
  - approval and request/response mediation
  - MCP orchestration and OAuth login
  - Windows sandbox setup
  - account/auth and rate-limit state
  - plugin, app, marketplace, and skill management
  - realtime transcript/audio transport
  - remote/cloud task integration
- `Inferred`: the binary is better described as a local agent runtime and
  control plane than as a simple terminal chatbot executable.

## PE Layout And Native Runtime Shape

- `Verified`: this is a signed 64-bit `PE32+` Windows CUI executable.
- `Verified`: base address is `0x140000000`.
- `Verified`: entry point RVA is `0x9251ADC`.
- `Verified`: the image contains 7 sections:
  - `.text`
  - `malloc_h`
  - `.rdata`
  - `.data`
  - `.pdata`
  - `.rsrc`
  - `.reloc`
- `Verified`: TLS data is present.
- `Verified`: debug metadata points to `codex.pdb`.
- `Verified`: the PE metadata is not stripped.
- `Verified`: NX is enabled.
- `Inferred`: the runtime is built as a substantial native host with explicit
  exception/unwind support, not as a thin launcher.

## Imports, Exports, And Native Capability Surface

### Verified capability categories from imports

- `Verified`: imports cover:
  - process creation and token/logon APIs
  - named pipes and local IPC
  - Winsock networking
  - credential and data-protection APIs
  - directory watching
  - file mapping and memory-mapped I/O
  - clipboard APIs
  - COM and WinRT activation
  - crash and stack-walking APIs
- `Verified`: representative imported APIs include:
  - `CreateProcessW`
  - `CreateProcessAsUserW`
  - `CreateProcessWithLogonW`
  - `CreateNamedPipeW`
  - `ConnectNamedPipe`
  - `WSAStartup`
  - `socket`
  - `bind`
  - `listen`
  - `accept`
  - `connect`
  - `CryptUnprotectData`
  - `CredReadW`
  - `CredWriteW`
  - `ReadDirectoryChangesW`
  - `CreateFileMappingW`
  - `MapViewOfFile`
  - `FlushViewOfFile`
  - `SetUnhandledExceptionFilter`
  - `StackWalk64`
  - `SymFromAddr`
  - `OpenClipboard`
  - `SetClipboardData`
  - `CoInitializeEx`
  - `CoCreateInstance`
  - `RoGetActivationFactory`
- `Inferred`: the binary directly owns process launch, local IPC, loopback
  serving, file watching, local credential integration, and crash diagnostics.

### Exports

- `Verified`: the export table includes many Oniguruma symbols, AWS-LC entropy
  symbols, and `tree_sitter_bash`.
- `Inferred`: at least some parser and crypto/runtime components are embedded
  into the binary rather than shipped only as side DLLs.

## Verified String Anchors In The Stock Binary

- `Verified`: direct binary search found these stock-binary string anchors:
  - `session_index.jsonl`
  - `thread/start`
  - `thread/resume`
  - `turn/start`
  - `review/start`
  - `readyz`
  - `healthz`
  - `ThreadStartParams`
  - `ThreadResumeParams`
  - `windowsSandbox/setupCompleted`
- `Verified`: all sampled anchors resolved inside `.rdata`.
- `Inferred`: the binary ships a substantial amount of protocol and state-path
  metadata as plain string constants.

## Persistent Local State

### Verified `~/.codex` artifacts

- `Verified`: important state files and directories present on this machine
  include:
  - `config.toml`
  - `auth.json`
  - `history.jsonl`
  - `sessions\**\*.jsonl`
  - `archived_sessions\*.jsonl`
  - `session_index.jsonl`
  - `state_5.sqlite`
  - `state_5.sqlite-wal`
  - `logs_2.sqlite`
  - `logs_2.sqlite-wal`
  - `models_cache.json`
  - `tmp\...`

### `state_5.sqlite`

- `Verified`: `state_5.sqlite` contains these tables:
  - `_sqlx_migrations`
  - `threads`
  - `thread_spawn_edges`
  - `thread_dynamic_tools`
  - `agent_jobs`
  - `agent_job_items`
  - `jobs`
  - `remote_control_enrollments`
  - `stage1_outputs`
- `Verified`: the `threads` table stores:
  - thread id
  - rollout path
  - created/updated timestamps
  - source
  - model provider
  - cwd
  - title
  - sandbox policy
  - approval mode
  - token usage
  - archive flags
  - git metadata
  - CLI version
  - first user message
  - agent nickname and role
  - memory mode
  - model and reasoning effort
  - agent path
- `Verified`: `thread_spawn_edges` explicitly models parent and child thread
  relationships.
- `Verified`: `thread_dynamic_tools` stores per-thread dynamic tool specs.
- `Verified`: `remote_control_enrollments` stores websocket URL, account id,
  server id, environment id, and server/app-server client identity.
- `Verified`: `stage1_outputs` stores `raw_memory` and `rollout_summary`.
- `Verified`: current table counts on this machine include:
  - `threads`: `7391`
  - `thread_spawn_edges`: `92`
  - `thread_dynamic_tools`: `0`
  - `remote_control_enrollments`: `0`
  - `stage1_outputs`: `85`
- `Inferred`: `state_5.sqlite` is the stock binary’s authoritative structured
  index for thread metadata and orchestration state, while JSONL files preserve
  raw conversation/session history.

### `logs_2.sqlite`

- `Verified`: `logs_2.sqlite` contains a `logs` table with:
  - timestamp fields
  - level
  - target
  - feedback body
  - module path
  - file
  - line
  - thread id
  - process UUID
  - estimated bytes
- `Inferred`: the runtime emits structured local logs into SQLite rather than
  relying only on text files.

## Caching And Token Saving

### Local cache layers

- `Verified`: the runtime root on this machine includes explicit cache and
  index artifacts:
  - `~/.codex/cache`
  - `models_cache.json`
  - `session_index.jsonl`
- `Verified`: `~/.codex/cache/codex_apps_tools/...json` stores cached app/tool
  metadata with top-level fields:
  - `schema_version`
  - `tools`
- `Verified`: `models_cache.json` stores fetched model metadata with top-level
  fields:
  - `fetched_at`
  - `etag`
  - `client_version`
  - `models`
- `Verified`: the first sampled model entries include a local `context_window`
  and reasoning/verbosity defaults.
- `Inferred`: Codex uses separate caches for:
  - discovered tool/app capabilities
  - model-catalog metadata
  - session/resume indexing

### Token accounting and compaction

- `Verified`: generated app-server types expose first-class token accounting.
  - `ThreadTokenUsage` contains `total`, `last`, and `modelContextWindow`.
  - `TokenUsageBreakdown` contains:
    - `totalTokens`
    - `inputTokens`
    - `cachedInputTokens`
    - `outputTokens`
    - `reasoningOutputTokens`
- `Verified`: the server emits `thread/tokenUsage/updated`.
- `Verified`: the protocol exposes explicit compaction through:
  - `thread/compact/start`
  - `thread/compacted`
  - `ResponseItem` of type `compaction`
- `Verified`: generated config types expose:
  - `model_auto_compact_token_limit`
  - `compact_prompt`
- `Inferred`: context shrinking is a built-in runtime behavior, not merely a UI
  concern layered on top.

### Persistence versus replay cost

- `Verified`: thread start, resume, and fork parameters all include
  `persistExtendedHistory`.
- `Verified`: `ThreadResumeParams` can resume a thread from provided `history`.
- `Verified`: the protocol also exposes `getConversationSummary`.
- `Inferred`: Codex deliberately separates:
  - raw persisted history for restore and audit
  - a summarized or compacted model-visible context
  - lightweight summary objects for browsers and pickers
- `Inferred`: this is the main local mechanism by which Codex can preserve long
  sessions without forcing full token replay on every turn.

### Other token-saving signals

- `Verified`: generated types define `WebSearchMode` as:
  - `disabled`
  - `cached`
  - `live`
- `Inferred`: Codex has an explicit cached-versus-live retrieval mode for web
  context, which is both a latency and token-cost control surface.

## Verified Local Server Surfaces

### `app-server`

- `Verified`: `codex app-server --help` supports:
  - `stdio://`
  - websocket listeners via `ws://...`
  - auth and token options for non-loopback listeners
  - analytics-default behavior
  - protocol code generation
- `Verified`: starting
  `codex.exe app-server --listen ws://127.0.0.1:0`
  produced:
  - a loopback websocket listener
  - a printed websocket URL
  - `readyz` and `healthz` HTTP endpoints on the same port
  - a note that it binds localhost only
- `Inferred`: `app-server` is the main IDE-facing structured transport.

### `exec-server`

- `Verified`: `codex exec-server --help` exposes websocket listening only.
- `Verified`: starting
  `codex.exe exec-server --listen ws://127.0.0.1:0`
  printed a websocket URL and listened on loopback.
- `Inferred`: `exec-server` is a narrower execution-oriented local service, not
  the full general IDE protocol surface.

### `mcp-server`

- `Verified`: `codex mcp-server --help` exposes stdio startup only.
- `Verified`: `codex mcp --help` exposes server lifecycle management:
  - `list`
  - `get`
  - `add`
  - `remove`
  - `login`
  - `logout`
- `Inferred`: the stock runtime contains both:
  - an MCP-hosted server mode
  - a local MCP client/orchestrator layer for configured external servers

## Verified App-Server Protocol Surface

### Generation surfaces

- `Verified`: the stock binary can generate:
  - JSON Schema via `codex app-server generate-json-schema`
  - TypeScript bindings via `codex app-server generate-ts`
- `Verified`: the generated TypeScript tree contains hundreds of files,
  including a `v2` protocol namespace.
- `Inferred`: the app-server protocol is a first-class product interface, not a
  thin private shim.

### Request surface

- `Verified`: `ClientRequest.ts` defines `66` client-to-server methods.
- `Verified`: these methods include:
  - thread lifecycle:
    `thread/start`, `thread/resume`, `thread/fork`, `thread/archive`,
    `thread/unarchive`, `thread/list`, `thread/read`,
    `thread/loaded/list`, `thread/rollback`, `thread/compact/start`,
    `thread/name/set`, `thread/metadata/update`, `thread/inject_items`,
    `thread/unsubscribe`, `thread/shellCommand`
  - turn and review:
    `turn/start`, `turn/steer`, `turn/interrupt`, `review/start`
  - file-system RPC:
    `fs/readFile`, `fs/writeFile`, `fs/createDirectory`,
    `fs/getMetadata`, `fs/readDirectory`, `fs/remove`, `fs/copy`,
    `fs/watch`, `fs/unwatch`
  - command execution:
    `command/exec`, `command/exec/write`, `command/exec/terminate`,
    `command/exec/resize`
  - MCP and auth:
    `mcpServer/oauth/login`, `mcpServerStatus/list`,
    `mcpServer/resource/read`, `mcpServer/tool/call`
  - sandbox:
    `windowsSandbox/setupStart`
  - account/config:
    `account/login/start`, `account/login/cancel`, `account/logout`,
    `account/rateLimits/read`, `account/read`, `config/read`,
    `config/value/write`, `config/batchWrite`, `configRequirements/read`
  - discovery and integration:
    `skills/list`, `skills/config/write`, `plugin/list`, `plugin/read`,
    `plugin/install`, `plugin/uninstall`, `app/list`, `marketplace/add`,
    `model/list`, `experimentalFeature/list`,
    `experimentalFeature/enablement/set`,
    `externalAgentConfig/detect`, `externalAgentConfig/import`,
    `fuzzyFileSearch`, `feedback/upload`,
    `getConversationSummary`, `gitDiffToRemote`, `getAuthStatus`

### Server notification surface

- `Verified`: `ServerNotification.ts` defines `54` server-to-client
  notifications.
- `Verified`: these notifications include:
  - thread lifecycle:
    `thread/started`, `thread/status/changed`, `thread/archived`,
    `thread/unarchived`, `thread/closed`, `thread/name/updated`,
    `thread/tokenUsage/updated`, `thread/compacted`
  - turn and planning:
    `turn/started`, `turn/completed`, `turn/diff/updated`,
    `turn/plan/updated`
  - item progress:
    `item/started`, `item/completed`,
    `rawResponseItem/completed`, `item/agentMessage/delta`,
    `item/plan/delta`
  - execution and file changes:
    `command/exec/outputDelta`,
    `item/commandExecution/outputDelta`,
    `item/commandExecution/terminalInteraction`,
    `item/fileChange/outputDelta`
  - MCP and account:
    `item/mcpToolCall/progress`,
    `mcpServer/oauthLogin/completed`,
    `mcpServer/startupStatus/updated`,
    `account/updated`,
    `account/rateLimits/updated`,
    `account/login/completed`
  - realtime:
    `thread/realtime/started`,
    `thread/realtime/itemAdded`,
    `thread/realtime/transcript/delta`,
    `thread/realtime/transcript/done`,
    `thread/realtime/outputAudio/delta`,
    `thread/realtime/sdp`,
    `thread/realtime/error`,
    `thread/realtime/closed`
  - environment and warnings:
    `configWarning`, `deprecationNotice`,
    `windows/worldWritableWarning`,
    `windowsSandbox/setupCompleted`

### Server-request surface

- `Verified`: `ServerRequest.ts` defines `9` server-initiated request methods.
- `Verified`: these are:
  - `item/commandExecution/requestApproval`
  - `item/fileChange/requestApproval`
  - `item/tool/requestUserInput`
  - `mcpServer/elicitation/request`
  - `item/permissions/requestApproval`
  - `item/tool/call`
  - `account/chatgptAuthTokens/refresh`
  - `applyPatchApproval`
  - `execCommandApproval`
- `Inferred`: approvals, interactive tool input, MCP elicitation, token refresh,
  and patch/exec mediation are built into the app-server contract itself rather
  than being bolted on outside it.

## Action And Data Flows

### Interactive thread flow

- `Verified`: request methods prove the basic shape:
  - `initialize`
  - `thread/start` or `thread/resume`
  - `turn/start` or `turn/steer`
  - streamed notifications for items, plans, reasoning, command output, file
    changes, and turn completion
- `Inferred`: a typical interactive lane is:
  - client initializes app-server
  - client opens or resumes a thread
  - client starts a turn
  - runtime emits progress and delta notifications
  - runtime persists thread metadata and logs locally

### Resume and fork flow

- `Verified`: the CLI exposes `resume` and `fork`, both with picker-by-default
  behavior and `--last`.
- `Verified`: the stock binary contains the plain string `session_index.jsonl`.
- `Verified`: `state_5.sqlite` contains a `threads` table whose columns match
  the metadata needed for picker-style listing.
- `Inferred`: stock `resume` and `fork` likely use a hybrid lookup path:
  structured SQLite metadata plus JSONL/session-index artifacts.
- `Verified limitation`: the interactive picker path could not be fully traced
  non-interactively in this pass because `resume --all` rejects redirected
  stdout with `Error: stdout is not a terminal`.

### Command execution flow

- `Verified`: the protocol exposes:
  - command start
  - write-to-stdin
  - resize
  - terminate
  - output delta notifications
  - approval requests
- `Verified`: imports expose:
  - process creation
  - named pipes
  - handle duplication
  - console APIs
- `Inferred`: command execution is a first-class managed subsystem with
  streaming output and approval checkpoints.

### File-system flow

- `Verified`: the protocol exposes read, write, metadata, directory listing,
  create, copy, remove, watch, and unwatch operations.
- `Verified`: notifications include `fs/changed`.
- `Inferred`: the app-server is capable of acting as a structured filesystem
  service for IDE clients, not just as a text-generation endpoint.

### MCP and plugin/app flow

- `Verified`: app-server requests and generated types cover:
  - MCP resource read
  - MCP tool call
  - MCP OAuth login
  - MCP startup status
  - plugin list/read/install/uninstall
  - app list
  - marketplace add
- `Inferred`: the local binary acts as a broker between the UI and an ecosystem
  of MCP servers, plugins, apps, and marketplace-delivered integrations.

### Remote/cloud flow

- `Verified`: `codex cloud --help` exposes:
  - `exec`
  - `status`
  - `list`
  - `apply`
  - `diff`
- `Verified`: `state_5.sqlite` has a `remote_control_enrollments` table.
- `Inferred`: the runtime supports both:
  - local loopback operation for IDE integrations
  - remote task and remote-control style coordination paths

## Server Interaction Model

- `Verified`: the stock binary can host local transports:
  - app-server via stdio or websocket
  - exec-server via websocket
  - mcp-server via stdio
- `Verified`: the binary has explicit account/login, auth-token refresh, and
  rate-limit protocol surfaces.
- `Inferred`: the architecture separates into three tiers:
  - frontend client:
    VS Code extension UI or TUI client
  - local coordinator:
    `codex.exe` thread/session/runtime host
  - remote backend:
    account, model, auth, and cloud task services
- `Inferred`: the local binary is the policy-enforcing and state-owning middle
  layer, not a dumb proxy.

## Limitations Of This Pass

- `Verified`: `x64dbg` and `procmon` were installed, but using them live in this
  desktop session caused popups and access-noise.
- `Verified`: this note therefore relies on:
  - stock help surfaces
  - generated protocol artifacts
  - PE/import/export inspection
  - direct string-anchor search
  - loopback server startup checks
  - local SQLite schema inspection
- `Verified`: the interactive TUI picker path for `resume --all` could not be
  exercised under redirected stdout.
- `Inferred`: the next strongest incremental pass would be either:
  - a quieter dedicated GUI RE session in Cutter/Ghidra, or
  - a dedicated live terminal/desktop run for interactive picker tracing.

## Improvement Analysis

### 1. Expose architecture and protocol introspection directly

- `Verified`: the binary can generate JSON Schema and TypeScript bindings, but
  top-level help does not make this central capability obvious.
- `Inferred`: a first-class `codex debug protocol` or `codex debug
  architecture` command would drastically reduce black-box debugging.

### 2. Expose resume-path diagnostics

- `Verified`: the stock binary clearly uses both `session_index.jsonl` and a
  rich `threads` SQLite table.
- `Inferred`: a `codex debug resume` surface should report:
  - which stores were consulted
  - whether cwd filtering applied
  - whether fallback scanning occurred
  - stale-index or sqlite mismatch details

### 3. Make server-role boundaries clearer

- `Verified`: the product has at least three structured local server surfaces:
  - `app-server`
  - `exec-server`
  - `mcp-server`
- `Inferred`: their roles are still too opaque from CLI help alone.
- Improvement:
  - document expected clients, intended transport, and capability boundaries for
    each server mode.

### 4. Document the local state model

- `Verified`: `state_5.sqlite` is a major structured database, not an incidental
  cache.
- `Inferred`: supportability would improve if OpenAI documented:
  - the stable tables
  - intended ownership of JSONL vs SQLite
  - which files are safe to inspect or rebuild

### 5. Improve approval-flow observability

- `Verified`: server-initiated requests include:
  - command approval
  - file-change approval
  - permissions approval
  - patch approval
  - tool-requested user input
  - MCP elicitation
- `Inferred`: approval logic is central to the product and deserves an explicit
  debug mode showing why an approval was emitted and which policy caused it.

### 6. Improve runtime self-description for integrations

- `Verified`: the generated `ClientRequest`, `ServerNotification`, and
  `ServerRequest` surfaces already form a strong machine-readable contract.
- `Inferred`: the runtime should advertise its protocol version and capability
  matrix explicitly at initialization in a simpler human-facing form as well.

### 7. Improve discoverability of structured non-TUI operation

- `Verified`: the runtime supports:
  - `exec`
  - cloud task commands
  - local loopback/websocket services
  - filesystem RPC
  - command execution RPC
  - generated protocol bindings
- `Inferred`: many integration and debugging workflows would be easier if the
  product described itself less as a CLI app and more as a local agent runtime
  with multiple entrypoints.

## Bottom Line

- `Verified`: the stock `codex.exe` is a large signed Windows-native runtime
  with:
  - a TUI/CLI surface
  - a formal app-server protocol
  - a separate exec-server and mcp-server
  - structured local SQLite state
  - JSONL session artifacts
  - command execution and approval machinery
  - filesystem RPC
  - MCP, plugin, app, and marketplace integration
  - account/auth and cloud-task surfaces
  - realtime transcript/audio notifications
- `Inferred`: the dominant architecture is:
  - frontend client
  - local stateful runtime and policy engine
  - remote model/account/cloud backend
- `Inferred`: for reverse-engineering and support, the generated protocol
  bindings and local SQLite schema are currently the strongest transparent
  windows into the stock binary’s internal structure.
