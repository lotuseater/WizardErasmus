# Team App Runtime and Boundary Improvement Plan

Date: 2026-04-02

Inputs:

- `research/team_app_internal_architecture_and_boundary_audit.md`
- `research/multi_agent_collaboration_patterns.md`

## Goal

Make the Team App's launch paths, subprocess behavior, and C++/Python contracts easier to reason about, safer to operate, and easier to debug.

## Priority 0: Publish a launch-surface inventory

### Change

Document separate inventories for:

- runtime agent launches
- runtime helper launches
- MCP bridge setup launches
- test-only launches

For each inventory row, capture:

- owner file and call site
- executable or script
- arguments
- expected stdout or stderr shape
- whether the path is production, advanced, or test-only

### Why

The code currently mixes normal agents, helper scripts, MCP bridge setup, and fake backends.
That is workable in code but under-documented operationally.

## Priority 0: Define explicit JSON contracts for app-owned Python boundaries

### Change

Start with the boundaries that are clearly visible today:

1. `project_scanner.py`
2. codex exec event parsing
3. automation command and snapshot payloads

For each one, define:

- input schema
- output schema
- error schema
- timeout behavior
- versioning policy

### Why

Right now these paths are parsed dynamically.
That is fast to build but expensive to maintain.

## Priority 1: Make structured launch configuration the default path

### Change

Keep advanced command override, but move the mainstream workflow toward validated fields:

- launcher preset
- executable path
- model
- danger mode
- optional advanced args

### Why

The current free-text command override is powerful but high-risk.
It makes support, testing, and operator trust harder than necessary.

## Priority 1: Distinguish runtime failures from shell failures

### Change

Improve error reporting so the UI can distinguish:

- launcher not found
- shell or quoting failure
- script exited non-zero
- JSON parse failure
- timeout
- trust or MCP precondition failure

### Why

Today many failures collapse into generic runtime problems.
That slows diagnosis and makes the product feel less deterministic than it is.

## Priority 1: Surface local-model preprocessing decisions

### Change

When local preprocessing or routing changes the path, record:

- whether local LLM was used
- whether fallback was used
- which summary or classification path was chosen
- whether a result is heuristic or model-derived

### Why

The optimization is good, but invisible behavior is hard to trust and hard to debug.

## Priority 2: Add stable tracing identifiers to runs and incidents

### Change

Use one visible run ID and per-agent incident IDs for:

- redirects
- pauses
- resumes
- trust prompts
- scanner failures
- Codex or MCP repair events

### Why

The app already has strong artifact and automation plumbing.
The missing piece is a human-readable trace layer that links UI state to logs and tests.

## Priority 2: Separate test-only affordances from runtime affordances

### Change

Make it clear in documentation and, where surfaced, in the UI:

- fake agent and fake Codex launchers are harness tools
- automation channels are for deterministic testing and tooling
- runtime defaults should remain oriented around real agent backends

### Why

This reduces confusion and lowers the chance of treating a test path as a supported production path.

## Non-Negotiable Constraints

- Do not bypass the Security Governor.
- Do not weaken `src/security/hard_blocks.h`.
- Treat `app_window.cpp` and `agent_process.cpp` as one orchestration surface when changing launch behavior.
- Preserve docs-only scope until implementation work is explicitly requested.

## Recommended Delivery Order

1. Launch inventory and boundary documentation.
2. JSON schema definition for scanner, event stream, and automation payloads.
3. Structured launch configuration and clearer failure categories.
4. Local-model decision tracing.
5. Run and incident identifiers.
6. Test-versus-runtime separation in docs and support surfaces.

## First-Slice Rule: Prefer explicit unresolved rows over endless tracing

For the first implementation slice, the runtime doc set should allow entries marked `unresolved` when:

- the launch path is known to exist but not yet fully cataloged
- a JSON field is observed but not yet versioned
- a boundary is visible but not yet surfaced in the operator UI

That rule keeps delivery moving while still making the uncertainty visible.
The bar is not "trace everything first"; the bar is "write the missing row down, label it, and do not hide it."

## Priority 0: Surface Security Governor coverage in Team App

### Change

Add a documented and user-visible distinction between:

- local process launch paths
- MCP bridge paths that route into governed tool execution
- trust prompts
- hard-block denials
- other runtime failures such as shell, timeout, or JSON errors

Translate governor outcomes into operator-facing language based on the actual governor surface:

- `Allow`
- `AllowLogged`
- `DenySilent`
- `DenyExplain`
- `AskUser`

### Why

The governor is the central safety boundary in the repo, but the current Team App experience emphasizes launch mechanics more than policy outcomes. That is a coverage gap.

### Success criteria

- Operators can tell whether an action was blocked by policy, denied by a compiled hard block, deferred for user approval, or failed for a non-policy runtime reason.
- Runtime docs explicitly state which Team App paths are governed and which are local-only.

## Canonical Boundary Reference

Use `research/team_app_internal_architecture_and_boundary_audit.md` as the single research source for launch, JSON-boundary, governor, and hard-block analysis.
Do not fork that analysis into `build/src/team_app` or into parallel research notes; update the canonical audit and let plan docs reference it.
