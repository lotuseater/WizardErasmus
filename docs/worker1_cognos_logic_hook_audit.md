# Worker 1: Cognos Logic Audit For Codex-Facing Wizard Hooks

Date: 2026-04-17

## Scope reviewed

Cognos:
- `../Cognos/README.md`
- `../Cognos/docs/cognos_hybrid_architecture_research.md`
- `../Cognos/src/logic/solver_bridge.h`
- `../Cognos/src/logic/solver_bridge.cpp`
- `../Cognos/src/logic/problog_bridge.h`
- `../Cognos/src/logic/problog_bridge.cpp`
- `../Cognos/src/orchestration/team_orchestrator.h`
- `../Cognos/src/orchestration/team_orchestrator.cpp`
- `../Cognos/tools/problog_bridge.py`

Wizard touchpoints:
- `src/mcp/codex_bridge_server.py`
- `src/mcp/codex_preflight.py`
- `src/mcp/hook_utils.py`
- `src/mcp/hooks/pretool_cache_hook.py`
- `src/mcp/hooks/posttool_cache_hook.py`
- `src/mcp/wizard_mcp_server.py`
- `scripts/wizard_tool_rollout.py`
- `config/tool_rollout/ladder.json`
- `docs/tool_and_hook_rollout.md`

## Guardrails

- No proposal here bypasses `src/security/governor.*`.
- No proposal here weakens `src/security/hard_blocks.*`.
- Any logic layer for Codex must stay advisory before tool execution or explanatory after governor decisions.
- At the C++/Python boundary, checks must operate on explicit JSON schemas and subprocess status, not on free-form text.

## What Cognos actually contributes

Within the scoped files, Cognos contributes four relevant patterns:

1. Deterministic symbolic gating in `solver_bridge.*`
   - Good at yes/no policy checks, missing-precondition lists, and conflict detection.
   - Already framed as `forbidden`, `blocked`, and `requires_confirmation` predicates.

2. Probabilistic evidence scoring in `problog_bridge.*` plus `tools/problog_bridge.py`
   - Good at combining noisy evidence into `should_execute` / `harmful` style probabilities.
   - Implemented through a strict subprocess boundary with file-based model I/O.

3. Reviewer orchestration in `team_orchestrator.*`
   - Useful idea: planner output is reviewed against explicit evidence, not trusted by default.
   - Less useful detail: the full mission blackboard is far too heavy for Codex hooks.

4. Fusion-style abstain/revise behavior
   - Useful when several weak signals should combine into `proceed`, `warn`, or `stop`.
   - Only worth copying in narrow cases where the input facts are already structured.

## Borrow matrix

### Borrow now

| Candidate from Cognos | Why it fits Codex/Wizard now | Wizard target touchpoints |
|---|---|---|
| Deterministic rule checks from `solver_bridge.*` | Wizard already has explicit rollout steps, workspace allowlists, and governor outcomes. A small rule layer can catch contradictions and rollout misuse before Codex wastes turns. | `src/mcp/codex_preflight.py`, `scripts/wizard_tool_rollout.py`, `config/tool_rollout/ladder.json`, `docs/tool_and_hook_rollout.md` |
| Structured preflight verdict shape inspired by `ValidationResult` | Codex hooks need compact machine-readable outcomes such as `valid`, `blocked`, `missing_preconditions`, `reason`. This improves hook quality without changing tool enforcement. | `src/mcp/codex_preflight.py`, `src/mcp/wizard_mcp_server.py`, `src/mcp/test_codex_preflight.py` |
| Strict subprocess-and-output contract discipline from `problog_bridge.*` / `tools/problog_bridge.py` | The main transfer value is not ProbLog itself but the fail-closed subprocess wrapper pattern: absolute paths, bounded temp files, explicit parse rules, explicit error file, no text scraping. | `src/mcp/codex_preflight.py`, `src/mcp/wizard_mcp_server.py`, `scripts/wizard_tool_rollout.py`, docs for any future logic helper |

### Adapt later

| Candidate from Cognos | Why later instead of now | Wizard target touchpoints |
|---|---|---|
| Small Prolog ruleset for contradiction detection across memories/procedures | Useful, but only after Wizard memory/procedure records expose a stable normalized fact view. Current hook/session state is still mixed free text and ad hoc JSON. | `src/mcp/hook_utils.py`, `src/mcp/wizard_mcp_server.py`, `docs/` |
| ProbLog evidence fusion for reviewer decisions | Could help with “approve / needs review / stop” when multiple structured signals already exist, but it will add noise if introduced before the evidence schema is cleaned up. | `src/mcp/codex_preflight.py`, `src/mcp/wizard_mcp_server.py`, `src/team_app/` docs, `config/tool_rollout/` |
| Planner-reviewer separation concept from `team_orchestrator.*` | The high-level discipline is good, but Codex hooks should stay lightweight. Only adapt the narrow “proposal + review” contract, not the blackboard architecture. | `src/mcp/codex_preflight.py`, hook docs, rollout docs |

### Do not borrow

| Candidate from Cognos | Why not |
|---|---|
| Full `team_orchestrator` blackboard, plan history, and mission trace model | Too heavy for hook execution; it would create maintenance cost and latency without improving Codex safety proportionally. |
| ProbLog for generic prompt understanding or open-ended coding quality | The inputs are too fuzzy. It will turn soft judgments into pseudo-precision. |
| SWI-Prolog embedded runtime as a general Codex dependency | Too much operational weight for a cross-project hook path. Use simple Python-side logic first if adopted at all. |
| Cognos’s full evidence-fusion stack as a baseline hook | Wizard’s current hooks are intentionally quiet and staged. Pulling in a large fusion subsystem would work against that rollout discipline. |

## Prolog and ProbLog use-case table

Use formal logic only when the trigger produces stable facts first.

| Use case | Best fit | Explicit trigger | Inputs that must already be structured | Output shape |
|---|---|---|---|---|
| Deterministic policy/conflict checking | Prolog-style rules | A rollout step or hook decision depends on exact predicates such as `workspace_allowed`, `tool_enabled_for_step`, `hook_requires_wrapper`, `memory_rule_conflict` | normalized booleans, tool names, step ids, workspace roots, memory/procedure fact ids | `allow`, `block`, `missing_fact[]`, `conflict[]` |
| Tool-plan preflight against hard constraints | Prolog-style rules | Codex proposes a tool chain that conflicts with current rollout rung, missing workspace allowlist, or known prohibited path | tool sequence, active rung, requested workspace, governor-visible category metadata | `valid`, `blocked`, `requires_user`, `reason` |
| Contradiction detection across memory/procedures | Prolog-style rules | The same session or memory set contains mutually exclusive instructions like “always use wrapper” and “preflight stays disabled” for the same context | normalized memory facts, procedure ids, scope tags, timestamps or precedence facts | `contradiction_detected`, `facts_in_conflict[]`, `preferred_fact` |
| Evidence fusion for reviewer decisions | ProbLog-style scoring | Several weak but structured signals exist and the system must pick `approve`, `warn`, or `stop` instead of pretending certainty | signal probabilities, signal provenance, explicit query terms, bounded hypothesis set | `approve_probability`, `warn_probability`, `stop_probability`, rationale |

## Non-adoption note

Formal logic is the wrong fit for these cases:

- Open-ended coding
  - Code generation, refactoring, debugging, and architecture work are too dependent on context and heuristics. Logic can validate constraints around the work, not do the work.

- Fuzzy design exploration
  - UI/UX ideation, naming, product tradeoffs, and broad brainstorming are not stable fact domains. A rule engine will mostly harden weak assumptions.

- Large-context summarization without stable facts
  - If the inputs are long notes, chat transcripts, or mixed prose without normalization, Prolog/ProbLog becomes an expensive parser problem rather than a reasoning gain.

- High-maintenance knowledge base authoring
  - If every hook improvement requires curating new predicates, priorities, and exceptions by hand, the logic layer becomes the product. Wizard should avoid that.

## Approved hook/config touchpoints

### 1. `src/mcp/codex_preflight.py`

Approved pattern:
- Add an optional lightweight rule evaluation stage after `cognitive_pulse` and before formatting the preflight block.
- Keep it advisory only.
- Good uses:
  - detect rollout contradictions such as “tool requested but not enabled for current rung”
  - detect wrapper mismatch such as “hook guidance requested but preflight disabled”
  - detect missing prerequisites such as “workspace root absent” or “build-tree precheck required”

Do not do:
- execute tools from the rule layer
- claim governor approval from the rule layer
- replace `cognitive_pulse`

### 2. `scripts/wizard_tool_rollout.py`

Approved pattern:
- Add deterministic rollout preflight checks derived from ladder facts.
- Example fact set:
  - `enabled_step(kb_status)`
  - `requires_previous(codex_preflight, recall_lessons)`
  - `workspace_root_allowed(path)`
  - `build_tree_valid(path)`

Why here:
- This script already owns ordered rollout verification and canaries.
- It is the cleanest place for exact step/rung consistency checks.

### 3. `config/tool_rollout/ladder.json`

Approved pattern:
- Keep JSON as the source of rollout facts.
- If a rule layer is added, compile facts from this config rather than duplicating truth in another handwritten knowledge base.

Do not do:
- maintain a separate Prolog file that re-states the ladder by hand

### 4. `src/mcp/wizard_mcp_server.py`

Approved pattern:
- If a future reviewer signal combiner is added, use it only for advisory tools like `codex_preflight`, `check_hook_log`, or a new diagnostics tool.
- Keep all actual tool execution on the existing governed binary path or existing MCP tool path.

Best near-term use:
- surface structured explanations such as “blocked by rollout step”, “probabilistic review says low confidence”, or “memory contradiction detected”

### 5. `src/mcp/hook_utils.py` and hook modules

Approved pattern:
- Normalize hook/session state into stable facts before any contradiction checker is attempted.
- Candidate normalized facts:
  - active session id
  - wrapper enabled/disabled
  - workspace root
  - last known rollout step
  - known procedure ids
  - known memory ids with scope tags

Without this normalization, logic adoption should stay out of hook code.

### 6. `docs/`

Approved pattern:
- Document the logic layer as advisory and scoped.
- Add operator-facing wording that explains:
  - what facts were checked
  - whether the result is deterministic or probabilistic
  - that governor and hard blocks still decide actual execution

## Recommended implementation order

1. Borrow now:
   - add a deterministic advisory rule pass to `codex_preflight.py`
   - keep the fact source in `ladder.json` and rollout config
   - extend tests around structured preflight outcomes

2. Adapt later:
   - normalize hook/session/memory facts
   - add contradiction checks for memory/procedure guidance

3. Only after that:
   - evaluate whether one narrow ProbLog reviewer helper is worth the operational cost

## Bottom line

Borrow the narrow logic patterns, not the Cognos reasoning stack.

The right transfer into Wizard is:
- deterministic fact/rule checking for rollout and policy consistency
- strict subprocess/JSON boundary discipline
- optional probabilistic review only when the evidence is already structured

The wrong transfer is:
- embedding full planner/reviewer blackboards into hooks
- using Prolog/ProbLog as a general-purpose thinking engine for Codex
- adding any path that appears to pre-approve tool execution outside the governor
