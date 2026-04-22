# Wrapper vs Binary Improvement Analysis For Codex, Claude, And Gemini — 2026-04-23

## Scope

This note compares where improvements should live for the three local AI
runtimes already studied in adjacent notes:

- Codex
- Claude
- Gemini

Focus areas:

- cache behavior
- memory and context management
- token saving
- session and resume flow
- diagnostics and overall functionality

This note is not another reverse-engineering dump. It is a decision memo about
where to intervene:

- binary editing or patching
- wrapper or launcher editing
- config or sidecar augmentation

Confidence labels used throughout:

- `Verified`: directly observed from local docs, local launchers, local state,
  or generated protocol artifacts
- `Inferred`: strong deduction from verified evidence
- `Speculative`: plausible, but not directly confirmed locally

## Sources Inspected

- `codex_binary_reverse_engineering_2026_04_22.md`
- `claude_runtime_reverse_engineering_2026_04_23.md`
- `gemini_runtime_reverse_engineering_2026_04_23.md`
- current local launch paths:
  - `C:\Users\Oleh\.codex\system-wrapper\codex.cmd`
  - `C:\Users\Oleh\.dotnet\tools\codex.cmd`
  - `C:\Users\Oleh\.codex\system-wrapper\system.codex-wrapper.env.json`
  - `C:\Users\Oleh\AppData\Roaming\npm\gemini.ps1`
- extension package metadata for:
  - Anthropic Claude Code
  - Google Gemini Code Assist

## Current Leverage Points

### Codex

- `Verified`: the active `codex` command on this PC already runs through a
  wrapper chain before it reaches the real executable.
- `Verified`: the wrapper ultimately points at a patched copy of `codex.exe`.
- `Verified`: Codex also exposes a formal app-server protocol with:
  - token usage updates
  - compaction
  - thread start, resume, fork, and list
  - config and command execution RPC
- `Inferred`: Codex is the strongest candidate for wrapper-driven enhancement
  because both the launcher chain and the protocol surface are already under
  control.

### Claude

- `Verified`: the active runtime is a standalone native `claude.exe`.
- `Verified`: the VS Code extension exposes `claudeCode.claudeProcessWrapper`.
- `Verified`: Claude already has native flags and local state that are useful
  for token saving:
  - `--exclude-dynamic-system-prompt-sections`
  - `--bare`
  - `PreCompact` hook support
  - explicit local tool cache and cache-token counters
- `Inferred`: Claude has a good wrapper insertion point, but less structured
  runtime protocol surface than Codex.

### Gemini

- `Verified`: the active `gemini` command is a PowerShell shim that launches
  Node on `bundle/gemini.js`.
- `Verified`: Gemini is not a PE-native runtime on this PC; it is a bundled
  Node application.
- `Verified`: its settings and local state are highly visible and writable:
  - `.gemini/settings.json`
  - `.gemini/history`
  - `.gemini/tmp`
  - checkpoint and compression-related bundle settings
- `Inferred`: Gemini is the easiest runtime to steer with wrapper plus config
  management, and the easiest one to patch if a wrapper is not enough.

## High-Level Decision

### Best default by product

| Runtime | Best default | Why |
|---|---|---|
| Codex | Wrapper first, targeted binary patch second | Existing launcher chain plus formal app-server make wrapper work strong; native picker and hidden resume logic are still binary-owned |
| Claude | Wrapper first, native patch only as last resort | Native PE is large and opaque, but wrapper hooks and cache/compaction signals are already present |
| Gemini | Wrapper/config first, bundle patch second | Main runtime is bundled JS, so wrappers are easy and bundle edits are easier than PE surgery |

### Best default by improvement type

| Problem type | Preferred location |
|---|---|
| New diagnostics | Wrapper |
| Token telemetry | Wrapper |
| Large-output truncation | Wrapper |
| Session summary sidecars | Wrapper |
| Resume list speed from external indexes | Wrapper |
| Native TUI picker latency | Binary or bundle patch |
| Hidden native compaction defaults | Binary or bundle patch |
| Built-in UI behavior that wrappers cannot reach | Binary or bundle patch |

## Detailed Comparison

### 1. Codex

#### What a wrapper can improve well

- `Verified`: Codex already exposes enough state and protocol to build:
  - a faster external session browser
  - token accounting dashboards
  - compaction-aware resume logic
  - large-output summarization before model replay
  - cache and model diagnostics using `models_cache.json`, `state_5.sqlite`,
    `session_index.jsonl`, and app-server signals
- `Verified`: Codex app-server includes:
  - `thread/tokenUsage/updated`
  - `thread/compact/start`
  - `thread/compacted`
  - `cachedInputTokens`
- `Inferred`: wrapper-side logic can reduce token burn by summarizing and
  sidecarring old history before resume, and by avoiding huge shell/tool output
  becoming model-visible history.

#### What likely needs binary editing

- `Verified`: the stock runtime owns the native `resume` and `fork` picker path.
- `Inferred`: if the goal is "old sessions appear instantly in the native UI",
  that is fundamentally a binary-owned behavior unless the wrapper replaces the
  picker entirely.
- `Inferred`: if native compaction thresholds or hidden replay rules are wrong,
  only the binary can change them cleanly.

#### Pros of wrapper

- low-risk rollout and rollback
- can be additive instead of invasive
- can use supported protocol surfaces
- easy to iterate and observe

#### Cons of wrapper

- split truth between native state and wrapper sidecars
- native picker and native defaults stay unchanged unless replaced
- some behavior will still feel external rather than built-in

#### Pros of binary editing

- best user experience for native resume and compaction
- no duplicate session browser if patched correctly
- fixes apply inside the real flow, not beside it

#### Cons of binary editing

- high fragility across Codex updates
- harder testing and rollback
- much more reverse-engineering effort per feature

#### Codex recommendation

- `Recommended`: keep Codex improvements wrapper-first for:
  - token saving
  - cache and memory diagnostics
  - session summaries
  - output truncation
  - alternative fast session list
- `Recommended`: reserve binary editing for:
  - native resume picker speed
  - native hidden replay/compaction defaults
  - native introspection commands that do not exist

### 2. Claude

#### What a wrapper can improve well

- `Verified`: Claude has explicit cache and compaction signals already visible:
  - prompt-cache reuse flag
  - `--bare`
  - `PreCompact`
  - `tool_cache.sqlite`
  - `cacheReadInputTokens`
  - `cacheCreationInputTokens`
- `Verified`: VS Code exposes `claudeCode.claudeProcessWrapper`.
- `Inferred`: a wrapper can apply stable launch profiles such as:
  - minimal-context automation
  - compact-resume mode
  - full interactive mode
- `Inferred`: a wrapper can also read `.claude/projects/.../*.jsonl` and build
  its own session summaries and large-output distillation without changing the
  native runtime.

#### What likely needs binary editing

- `Inferred`: only native patching can change hidden defaults inside Bun-packed
  startup and internal session-browser behavior.
- `Inferred`: if you want Claude’s own internal UI and native resume flow to
  understand external compact summaries, the wrapper will not be enough.

#### Pros of wrapper

- official wrapper hook already exists
- existing flags already support token-friendly behavior
- real local cache DB provides observability
- much safer than editing a large Bun-packed PE

#### Cons of wrapper

- wrapper can steer but not fully rewrite native heuristics
- wrapper behavior may differ between direct CLI use and extension-hosted use
- native UI remains partially opaque

#### Pros of binary editing

- can change real defaults instead of wrapper-applied defaults
- can improve native UX without extra wrapper concepts

#### Cons of binary editing

- highest PE-patching risk of the three
- lower return than Codex because fewer structured runtime surfaces are exposed
- higher chance that updates invalidate the patch

#### Claude recommendation

- `Recommended`: wrapper-first almost everywhere.
- `Recommended`: use native patching only if a concrete must-have behavior
  cannot be achieved via:
  - wrapper flags
  - launch profiles
  - hooks
  - session summary sidecars

### 3. Gemini

#### What a wrapper can improve well

- `Verified`: Gemini already launches through a PowerShell shim.
- `Verified`: the runtime exposes config-visible context controls:
  - `historyWindow.maxTokens`
  - `retainedTokens`
  - per-turn token budgets
  - tool output truncation threshold
  - checkpointing enablement
- `Verified`: `.gemini/history` and `.gemini/tmp` are large and clearly central
  to session persistence.
- `Inferred`: wrapper-side profile management can drive most useful token-saving
  behavior by controlling settings and pre-resume distillation.

#### What likely needs bundle patching

- `Inferred`: if you want changed built-in defaults independent of wrapper use,
  patching bundled JS is the direct route.
- `Inferred`: if session restore still replays too much raw state even after
  wrapper-side cleanup, the bundled compression logic may need direct changes.

#### Pros of wrapper

- simplest deployment and rollback
- config and state are transparent
- easiest place to add new diagnostics and profiles
- no native binary surgery

#### Cons of wrapper

- some internal compression behavior stays runtime-owned
- CLI wrapper does not automatically change VS Code extension behavior

#### Pros of bundle patching

- much easier than PE patching
- can directly change default thresholds and feature flags
- can add built-in diagnostics more realistically than on a PE binary

#### Cons of bundle patching

- npm updates overwrite patches
- bundled chunk churn can break offsets and patch logic
- still less maintainable than wrapper/config management

#### Gemini recommendation

- `Recommended`: wrapper plus config management first.
- `Recommended`: patch the bundle only if wrapper-managed defaults are not
  enough, or if the runtime must behave differently even when launched without
  the wrapper.

## By Improvement Category

### Cache

#### Wrapper is better for

- cache inspection commands
- cache hit/miss reporting
- cache-aware launch profiles
- sidecar indexes and capability caches
- storing summaries outside prompt history

#### Binary or bundle patch is better for

- changing built-in cache heuristics
- changing hidden cache TTLs or reuse decisions
- making native UI reveal cache state directly

#### Best candidates

- `Codex`: wrapper
- `Claude`: wrapper
- `Gemini`: wrapper

### Memory and context

#### Wrapper is better for

- external long-session summaries
- pruning and distillation before resume
- profile-based context budgets
- keeping raw history on disk while feeding only compact summaries back

#### Binary or bundle patch is better for

- internal compaction thresholds
- built-in model-visible history construction
- native resume behavior that ignores external compact artifacts

#### Best candidates

- `Codex`: mixed, wrapper first
- `Claude`: wrapper first
- `Gemini`: wrapper plus config first

### Token saving

#### Wrapper is better for

- large-output truncation
- fast resume from summaries instead of raw replay
- token telemetry collection
- per-mode launch policies
- choosing compact versus full resume

#### Binary or bundle patch is better for

- making compact behavior the immutable default
- removing hidden replay paths inside the runtime
- changing compaction prompts or thresholds baked into the runtime

#### Best candidates

- `Codex`: wrapper first, patch native compaction only if needed
- `Claude`: wrapper first
- `Gemini`: wrapper and settings first

### Overall functionality and flow

#### Wrapper is better for

- additive commands
- better diagnostics
- alternative session browsers
- profile and policy selection
- migration and rollback safety

#### Binary or bundle patch is better for

- native picker UX
- built-in extension-integrated behavior
- anything the runtime does before the wrapper can meaningfully intervene

## Most Valuable Concrete Improvements

### Tier 1: Do in wrappers

1. Unified fast session browsers for all three tools
2. Per-session compact summary sidecars for long conversations
3. Large-output distillation so raw shell/tool output stays on disk
4. Token diagnostics commands for each tool
5. Profile-based launch modes:
   - full
   - compact
   - minimal
   - long-session

### Tier 2: Do only where wrappers fall short

1. Codex native `resume` picker and resume-index path
2. Gemini bundled default thresholds if wrapper-managed settings are not enough
3. Claude native patching only for a specific demonstrated blocker

### Tier 3: Avoid unless absolutely needed

1. Deep Claude PE patching for broad policy changes
2. Parallel competing session stores that drift from native state
3. Heavy binary surgery for diagnostics that a wrapper can expose more safely

## Bottom Line

- `Verified`: Codex has the strongest case for mixed strategy.
  - Use wrappers for token, cache, memory, and diagnostics.
  - Use binary editing only for native resume UX and hidden internal replay or
    compaction behavior.
- `Verified`: Claude has the strongest case for wrapper-first strategy.
  - The wrapper hook, flags, hooks, and explicit cache DB already expose most
    of the leverage you need.
  - Native patching is high-risk and should stay exceptional.
- `Verified`: Gemini has the strongest case for wrapper plus config management.
  - It is the easiest runtime to steer externally.
  - Bundle patching is feasible, but still second choice behind wrapper-managed
    defaults.

- `Inferred`: if the goal is practical gains soon, build wrappers first for all
  three.
- `Inferred`: if the goal is seamless native UX, only Codex clearly justifies a
  targeted native patch at this stage.
