# Plan For Lower-Token Agent Workflows In Wizard_Erasmus — 2026-04-24

## Summary

This plan reduces future token use for Codex and Claude without weakening correctness.

The order is intentional:

1. measure current context cost and live Codex token use
2. improve repo discovery cost
3. decompose oversized files
4. tighten agent-facing context surfaces
5. refine hooks, wrappers, and skills using evidence already gathered

The plan changes docs, search defaults, file structure, memory curation, skills, hooks, wrappers, and telemetry practice. It does not require immediate binary or runtime surgery.

## Ordered Work Plan

### Phase 1: Add Measurement Surfaces

Add a small reporting script under `scripts/` that emits:

- largest tracked code and docs files
- highest line-count files
- likely search-noise paths
- optionally known reread hotspots from existing telemetry artifacts

Add a live Codex token benchmark that:

- runs a fixed read-only repo-grounding scenario
- captures Codex `tokenUsage` from the wrapper JSON event stream
- saves before and after results to artifact files
- can render a markdown comparison report

Add one short usage note in docs explaining:

- how to run it
- what thresholds mean
- how to use it before and after refactors

Acceptance:

- stable output on this repo
- clear identification of oversized files and noisy directories
- saved `before_refactor` live Codex token result in an artifact file

### Phase 2: Reduce Default Search Noise

Add `.rgignore` or equivalent repo search-ignore policy.

Default ignore targets:

- `articles/**`
- bulky `research/*.rtf`
- root scratch and temp directories
- generated cache or experiment directories that are not normal engineering inputs
- large one-off fixtures that are not part of normal coding work

Do not ignore:

- `src/**`
- `tests/**`
- `docs/**`
- `memory/**`
- `skills/**`
- `prompts/**`
- `config/**`

Add one short doc note so humans, wrappers, and future agents use the same expected discovery surface.

Acceptance:

- `rg --files` becomes materially cleaner
- targeted `rg` probes stop surfacing bulky inactive material by default
- core engineering surfaces remain visible

### Phase 3: Decompose The Largest Token-Cost Files

Refactor in this order:

1. `src/mcp/wizard_db.py`
2. `src/mcp/wizard_mcp_server.py`
3. `src/team_app/app_window.cpp`
4. `src/team_app/test_team_app.py`
5. `src/team_app/team_workflow_controller.cpp`
6. `src/team_app/console_shell.cpp`
7. `src/team_app/session_restore_service.cpp`
8. `src/team_app/agent_process.cpp`
9. `src/automation/python/dab.py`

Refactor rule:

- split by subsystem boundary
- do not mix unrelated feature work into these refactors
- preserve behavior first
- add or preserve targeted tests before moving to the next file
- avoid starting in a locally dirty hot area if a cleaner high-value target exists

Expected split directions:

- `app_window.cpp`
  - layout and rendering
  - message handling
  - automation integration
  - restore and session UI wiring
- `wizard_mcp_server.py`
  - tool registration
  - tool-family handlers
  - report and telemetry tools
  - rollout helper surfaces
- `wizard_db.py`
  - memory persistence
  - cache and report queries
  - maintenance and indexing helpers
  - utility glue
- `test_team_app.py`
  - launch and restore
  - automation contract
  - UI behavior
  - longer resilience flows
- `team_workflow_controller.cpp`
  - state transitions
  - worker orchestration
  - serialization or automation-facing state
- `console_shell.cpp`
  - input and parsing
  - state sync
  - presentation
- `session_restore_service.cpp`
  - persistence and loading
  - validation and migration logic
- `agent_process.cpp`
  - launch configuration
  - lifecycle state
  - stream handling
- `dab.py`
  - capture and inspection
  - input delivery
  - window resolution
  - JSON command routing

Acceptance:

- materially smaller high-churn files
- easier focused reading and testing
- preserved behavior

### Phase 4: Tighten Agent-Facing Context Surfaces

Add or refine lightweight context surfaces:

- one short repo index doc for “where things live”
- one short workflow doc for common build, test, and verification commands
- a review pass on `memory/MEMORY.md` and `memory/DECISIONS.md`
- a review pass on the current skill pack for length and overlap

Placement rules:

- repo-wide durable instructions in `AGENTS.md`
- durable project facts in `memory/MEMORY.md`
- chosen tradeoffs in `memory/DECISIONS.md`
- repeated workflow instructions in skills
- subsystem-local navigation in nearby README or index docs
- one-off analysis in `docs/research/`

Acceptance:

- root instructions remain concise
- duplicated guidance is reduced
- future implementers have one obvious home for each kind of knowledge

### Phase 5: Hook, Wrapper, And Skill Cleanup

Review existing hooks and wrappers using current telemetry and repo audits.

Keep:

- sidecar summaries
- chain-packet reuse
- structural hooks that measurably improve behavior
- diagnostics and telemetry surfaces that support future audits

Trim or demote:

- advisory hooks that mostly inject prompt text without changing outcomes
- overlapping or oversized skills
- redundant policy duplication between docs, memory, skills, and wrappers

Decision rules:

- keep a hook if it blocks, defers, validates, records, or reuses context with measured value
- demote a hook if it mainly adds standing prompt noise
- keep a skill if it compresses repeated workflow explanation
- split or trim a skill if it behaves like a handbook

Acceptance:

- lower injected-context noise
- no regression in startup or rollout discipline
- telemetry remains usable

### Phase 6: Improve Future Cross-Project Agent Behavior

Create a compact repo-visible summary of cross-project rules drawn from this work.

Promote globally only:

- stable tool-order rules
- stable memory-curation rules
- stable rollout-safety rules
- stable “avoid mega-files and giant docs” rules

Keep repo-local:

- subsystem ownership
- project architecture details
- project-specific commands and quirks

Acceptance:

- better consistency across future Codex and Claude usage
- no leakage of project-specific noise into global memory

## Verification Plan

For discovery work:

- run `rg --files`
- run targeted `rg` probes
- confirm noisy paths no longer dominate default discovery

For each C++ refactor slice:

```bash
cmake --build build
ctest --test-dir build --output-on-failure
```

For each Python refactor slice:

- run targeted pytest lanes for moved modules
- keep wrapper and hook tests green where related surfaces moved

For hook, wrapper, and skill cleanup:

- verify startup still works
- verify no duplicate context injection
- verify telemetry and diagnostics still report useful data

For the full initiative:

- rerun the context-cost audit after each phase
- compare oversized-file counts and search-noise output over time

## Success Metrics

- fewer files above `2,000` lines
- fewer bulky inactive artifacts in default search results
- fewer repeated whole-file reads in telemetry-heavy workflows
- lower advisory-hook prompt noise
- more reuse through compact summaries, chain packets, and curated memory
- faster grounding for repo-triage style tasks

## Assumptions And Defaults

- deliverable format is two docs, not one combined note
- both docs belong in `docs/research/`
- scope includes repo changes plus future Codex and Claude behavior guidance
- earliest practical wins are:
  - search-noise reduction
  - large-file decomposition
  - curation of memory, skills, and hooks
- wrapper, config, skill, and doc changes are preferred before invasive native patching
- unrelated working-tree changes must remain untouched during implementation

## Immediate Next Implementation Targets

When this plan starts being executed in code, the first concrete batch should be:

1. add the context-cost audit script
2. add the live Codex token benchmark and save a `before_refactor` result
3. add `.rgignore` or equivalent search-ignore policy
4. document the default search surface and benchmark workflow
5. split the first cleaner `src/mcp` hotspot before returning to the active `src/team_app` area

This order gives the fastest reduction in future agent context cost while keeping behavior risk relatively low.
