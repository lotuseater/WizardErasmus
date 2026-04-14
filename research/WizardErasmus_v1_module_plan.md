# WizardErasmus v1 Module Plan

_Date: 2026-04-14_

## Purpose

This document turns the earlier design discussion into a concrete implementation plan for **WizardErasmus**.

It combines three inputs:

1. The earlier repo-level analysis and architecture discussion from this conversation.
2. The uploaded note **"AI Agents: Self-Created Tools"**, especially its emphasis on program-aided execution, tool-making, dynamic skill libraries, algorithmic efficiency, validation, and sandboxing.
3. A compact set of stronger external patterns that fit the project well: **PAL**, **LATM**, **Voyager-style skill libraries**, **workflow-first orchestration**, **small well-designed tool surfaces**, **property-based validation**, **complexity-aware code evaluation**, and **stateless layered agent runtimes**.

The core design stance is simple:

> **Workflow first, agent second. Code first, prose second.**

Natural-language reasoning should be reserved for the high-entropy parts of programming tasks: architecture, ambiguity, tradeoffs, naming, and explanation. Deterministic subproblems should be solved by code, tools, indexes, validators, and workflows.

---

## 1. Design Principles

### 1.1 Tool-first execution
If a subproblem is deterministic, it should be solved by a tool rather than repeated free-form reasoning.

Good candidates:
- symbol lookup
- dependency analysis
- test selection
- contract diffing
- AST transformation
- benchmark comparison
- log filtering
- file discovery

### 1.2 Three-memory model
WizardErasmus should treat memory as three distinct stores:

- **Semantic memory**: what the repo is
- **Episodic memory**: what happened during runs
- **Procedural memory**: how to do things again

The third one is the most important. If successful solutions stay only as text, the system remains expensive. If they are distilled into reusable tools, workflows, and repair macros, the system gets cheaper over time.

### 1.3 Workflow-first orchestration
Prefer explicit workflows where the task shape is known.

Examples:
- inspect repo → locate symbol → compute impact → patch → run selected tests
- read benchmark baseline → patch candidate → run microbench → compare → accept/reject

Only switch to open-ended agent mode when workflow coverage is insufficient.

### 1.4 Small tool surface, strong contracts
Do not flood the agent with dozens of overlapping tools.

A few well-designed, namespaced, predictable tools outperform a sprawling toolbox. Each tool should have:
- a clear name
- a stable input schema
- a stable output schema
- bounded permissions
- an evaluation suite

### 1.5 Promote repeated traces into reusable machinery
The system should record structured traces of successful work. Repeated patterns should be clustered and promoted into tools or workflows.

This is the practical bridge from “agent reasoning” to “agent-built procedural memory.”

### 1.6 Validation is mandatory
Any writable or behavior-changing action must be followed by validation:
- unit tests
- selected tests
- property-based tests where possible
- contract checks
- benchmark guards for performance-sensitive areas

### 1.7 Stateless core, isolated execution
The core agent runtime should be stateless by default, with mutable state stored externally in logs and artifacts.

Execution should happen in a bounded workspace with explicit permissions.

---

## 2. Repository Layout

```text
WizardErasmus/
  pyproject.toml
  README.md
  CLAUDE.md
  .env.example

  docs/
    architecture/
      000-v1-overview.md
      010-event-model.md
      020-memory-model.md
      030-tool-protocol.md
      040-tool-promotion.md
      050-security.md
      060-evals.md
    adr/
      0001-workflow-first.md
      0002-procedural-memory.md
      0003-single-mutable-state.md

  apps/
    cli/
      __init__.py
      main.py
    api/
      __init__.py
      main.py
      routes_tasks.py
      routes_artifacts.py
      routes_tools.py

  wizard_erasmus/
    sdk/
      agent/
        loop.py
        router.py
        workflows.py
        policies.py
        budget.py

      state/
        conversation.py
        task_run.py
        events.py

      memory/
        semantic_store.py
        episodic_store.py
        procedural_store.py
        condenser.py

      registry/
        tool_registry.py
        skill_registry.py
        artifact_store.py
        versioning.py

      index/
        ast_index.py
        symbol_table.py
        dep_graph.py
        span_index.py
        search_index.py
        fingerprint.py

      llm/
        provider.py
        prompts.py
        reducers.py
        summaries.py

      introspection/
        narrator.py
        critic.py

      schemas/
        repo.py
        task.py
        tool.py
        trace.py
        skill.py
        eval.py
        security.py

    tools/
      repo/
        manifest.py
      code/
        symbol_resolve.py
        dependency_slice.py
        impact_slice.py
        ast_patch.py
      test/
        select.py
        property_seed.py
      perf/
        benchmark_guard.py
      meta/
        skill_lookup.py
        promote_trace.py

    workspace/
      local.py
      docker.py
      remote.py
      fs_guard.py
      process_guard.py
      secrets.py

    services/
      indexer.py
      evaluator.py
      toolsmith.py
      scheduler.py
      cache_warmer.py

    evals/
      regression/
      property/
      benchmark/
      goldens/
      fixtures/

    storage/
      migrations/
      sqlite/

  tests/
    unit/
    integration/
    e2e/

  examples/
    hello_agent.py
    promote_trace_demo.py

  scripts/
    bootstrap_local.sh
    run_evals.sh
    reindex.sh
```

---

## 3. Runtime Layers

WizardErasmus should have four hard architectural boundaries.

### 3.1 SDK / Core
This is the durable heart of the system.

Responsibilities:
- agent loop
- routing
- workflow execution
- state handling
- memory interfaces
- schemas
- prompt reducers and summaries

### 3.2 Tools
Built-in tools follow one protocol and live behind a registry.

Responsibilities:
- deterministic repo inspection
- structured code analysis
- structured edits
- test planning
- performance checks
- meta-tools for skill lookup and promotion

### 3.3 Workspace
This layer controls where code runs and what it may touch.

Responsibilities:
- local workspace execution
- sandbox or container execution
- filesystem guards
- process guards
- secret injection
- permission checks

### 3.4 Apps and Services
These are the interfaces and background workers.

Responsibilities:
- CLI
- API server
- index maintenance
- evaluation jobs
- tool generation and promotion
- cache warming
- scheduled maintenance

---

## 4. Memory Model

### 4.1 Semantic Memory
**Purpose:** store stable knowledge about the codebase.

Contents:
- package boundaries
- modules
- symbols
- docs
- APIs
- coding conventions
- architectural notes
- dependency structure

Suggested backing:
- SQLite tables for metadata
- FTS5 for lexical retrieval
- incremental AST-derived indexes

### 4.2 Episodic Memory
**Purpose:** store task traces and outcomes.

Contents:
- task goals
- tool calls
- tool results
- patches
- test outcomes
- benchmark results
- failures and rollbacks
- summaries

Suggested backing:
- append-only event log
- blob storage for large artifacts
- summary records for replay and clustering

### 4.3 Procedural Memory
**Purpose:** store reusable know-how.

Contents:
- promoted tools
- workflows
- macros
- repair templates
- evaluator recipes
- reusable scaffolds

Suggested backing:
- versioned artifact registry
- semantic retrieval over descriptions and traces
- explicit promotion and retirement lifecycle

---

## 5. Background Services

These are the practical form of the earlier “subconscious helpers.”

### 5.1 `indexer`
Maintains all repo-understanding indexes.

Responsibilities:
- incremental AST updates
- symbol table rebuilds
- dependency graph refresh
- lexical index updates
- source fingerprinting

### 5.2 `evaluator`
Runs validators against patches, tools, and workflows.

Responsibilities:
- selected tests
- property-based tests
- contract checks
- benchmark checks
- regression checks

### 5.3 `toolsmith`
Turns repeated successful traces into candidate tools.

Responsibilities:
- trace clustering
- candidate schema inference
- code generation
- golden-test derivation
- shadow deployment
- promotion reports

### 5.4 `scheduler`
Runs maintenance tasks on a schedule.

Responsibilities:
- nightly reindexing
- benchmark baseline refresh
- stale-skill review
- flaky-test clustering
- cache rebuilds

### 5.5 `cache_warmer`
Precomputes likely lookups after file changes.

Responsibilities:
- warm symbol lookups
- warm dependency neighborhoods
- warm impact slices
- warm skill retrievals

### 5.6 `narrator`
Explains what the system did in concise human terms.

This is not an internal monologue engine. It is a post-hoc explanation layer.

### 5.7 `critic`
Analyzes failures compactly.

Responsibilities:
- classify failure type
- detect likely root cause
- recommend workflow or tool retry path

---

## 6. Data Structures and Storage Choices

To save tokens, the agent must stop rediscovering the same information in prose.

### 6.1 Incremental parsing
Use **Tree-sitter** for incremental AST parsing so edits only trigger local reparses.

### 6.2 Lexical retrieval
Use **SQLite FTS5** for cheap exact search over:
- code
- comments
- docs
- test failures
- tool descriptions
- traces

### 6.3 Symbol table
Use a hash map keyed by fully-qualified symbol identifiers.

### 6.4 Dependency graph
Use adjacency lists stored in SQLite for imports, call edges, and module relationships.

### 6.5 Span index
Use an interval tree for mapping diagnostics and symbol locations to source ranges.

### 6.6 Pure-tool cache
Use LRU or content-addressed memoization keyed by:
- tool name
- normalized args
- repo snapshot hash

### 6.7 Artifact store
Store patches, tools, traces, and evaluation outputs as content-addressed artifacts.

---

## 7. Core Schemas

These should be Pydantic models from the first implementation pass.

### 7.1 Repo snapshot
```python
from pydantic import BaseModel

class RepoSnapshot(BaseModel):
    repo_root: str
    vcs_ref: str
    snapshot_hash: str
    languages: list[str]
    manifests: list[str]
    test_commands: list[str]
```

### 7.2 Task envelope
```python
from pydantic import BaseModel
from typing import Literal

class Budget(BaseModel):
    max_tokens: int
    max_seconds: int
    max_tool_calls: int

class TaskEnvelope(BaseModel):
    task_id: str
    goal: str
    mode: Literal["workflow", "agent", "toolsmith"]
    repo: RepoSnapshot
    constraints: list[str] = []
    budget: Budget
```

### 7.3 Tool spec
```python
from pydantic import BaseModel
from typing import Literal, Any

class ToolSpec(BaseModel):
    name: str
    version: str
    description: str
    input_schema: dict[str, Any]
    output_schema: dict[str, Any]
    purity: Literal["pure", "repo_read", "repo_write", "exec", "external_io"]
    permissions: list[str]
    owner: Literal["builtin", "generated"]
    eval_suite: list[str]
```

### 7.4 Trace event
```python
from pydantic import BaseModel
from datetime import datetime
from typing import Literal, Any

class TraceEvent(BaseModel):
    ts: datetime
    task_id: str
    step: int
    actor: Literal["router", "llm", "tool", "evaluator", "toolsmith"]
    kind: Literal[
        "message", "tool_call", "tool_result",
        "patch", "test", "benchmark", "rollback", "summary"
    ]
    payload: dict[str, Any]
```

### 7.5 Skill artifact
```python
from pydantic import BaseModel
from typing import Literal

class SkillArtifact(BaseModel):
    skill_id: str
    name: str
    version: str
    source_trace_ids: list[str]
    tool_spec: ToolSpec
    implementation_ref: str
    fingerprint: str
    status: Literal["candidate", "shadow", "promoted", "retired"]
```

### 7.6 Evaluation report
```python
from pydantic import BaseModel

class EvalReport(BaseModel):
    subject_id: str
    passed: bool
    unit_pass: bool
    property_pass: bool
    benchmark_pass: bool
    notes: list[str] = []
    metrics: dict[str, float] = {}
```

---

## 8. The First 10 Tools to Implement

These ten tools are intentionally small, composable, and high-leverage.

| Tool | Purpose | Why it matters |
|---|---|---|
| `repo.manifest` | Return languages, package roots, build/test commands, entrypoints, and workspace shape | Front door to the repo |
| `code.symbol_resolve` | Resolve symbols from name, file, or cursor position | Removes a large class of token waste |
| `code.dependency_slice` | Return import/call/dependency neighborhood around a file or symbol | Gives local structure without rereading the repo |
| `code.impact_slice` | Estimate impacted files, tests, docs, and risk from a proposed change | Makes edits safer and cheaper |
| `code.ast_patch` | Perform structured AST-based edits | Safer than brittle text replacement |
| `test.select` | Choose the minimal relevant test set for changed files/symbols | Cuts runtime and avoids panic-running full suites |
| `test.property_seed` | Propose invariants and generate Hypothesis scaffolds | Converts vague correctness into executable properties |
| `perf.benchmark_guard` | Compare patch performance against baseline | Stops regressions from sneaking in |
| `meta.skill_lookup` | Retrieve reusable skills and workflows from procedural memory | Makes reuse practical rather than aspirational |
| `meta.promote_trace` | Turn repeated successful traces into candidate tools or workflows | Core mechanism for self-created tools |

### 8.1 Tool Notes

#### `repo.manifest`
Inputs:
- repo root

Outputs:
- languages
- package roots
- manifests
- build files
- test commands
- linter and formatter commands
- workspace summary

#### `code.symbol_resolve`
Inputs:
- symbol name
- file path
- optional cursor line/column

Outputs:
- definitions
- references
- enclosing scope
- module path
- short source slices

#### `code.dependency_slice`
Inputs:
- symbol or file
- radius or depth

Outputs:
- neighboring import graph
- neighboring call graph
- impacted modules

#### `code.impact_slice`
Inputs:
- diff, file list, symbol list, or patch intent

Outputs:
- impacted files
- probable impacted tests
- probable impacted docs
- risk score
- rationale summary

#### `code.ast_patch`
Inputs:
- target nodes
- transformation DSL or patch instruction

Examples of transformations:
- rename symbol
- wrap function body
- insert import
- replace call site
- extract helper
- insert guard clause

Outputs:
- structured patch
- conflict report
- changed symbol list

#### `test.select`
Inputs:
- changed files
- changed symbols
- impact slice

Outputs:
- prioritized test plan
- confidence score
- fallback full-suite threshold

#### `test.property_seed`
Inputs:
- function, module, or interface

Outputs:
- candidate invariants
- edge-case classes
- Hypothesis seed scaffolds

#### `perf.benchmark_guard`
Inputs:
- target function/module
- benchmark command or baseline artifact

Outputs:
- timing delta
- memory delta
- pass/fail
- notes on likely bottlenecks

#### `meta.skill_lookup`
Inputs:
- task fingerprint
- repo snapshot hash

Outputs:
- best matching tools
- best matching workflows
- prior related traces

#### `meta.promote_trace`
Inputs:
- one or more successful traces

Outputs:
- candidate tool/workflow
- inferred schema
- generated tests
- evaluation plan
- promotion report

---

## 9. Execution Loop

The normal control flow should look like this:

```text
task
  -> router
    -> choose workflow path or agent path
  -> meta.skill_lookup
  -> repo.manifest
  -> code.symbol_resolve / code.impact_slice
  -> code.ast_patch
  -> test.select
  -> test.property_seed
  -> perf.benchmark_guard
  -> evaluator
  -> trace recorder
  -> meta.promote_trace (when repetition threshold is met)
  -> procedural memory
```

### Router rule
The router should be conservative and practical:

1. If a known workflow can solve the task, use the workflow.
2. Else if an existing promoted skill can solve it, use the skill.
3. Else use tool-assisted agent mode.
4. Only fall back to broad open-ended planning when necessary.

---

## 10. Tool Promotion Lifecycle

This is the mechanism that turns repeated reasoning into reusable machinery.

### 10.1 Record traces
Every task should emit structured events:
- goal
- repo snapshot
- tool sequence
- outputs
- patch artifacts
- validation results
- runtime and token costs

### 10.2 Detect repetition
Cluster successful traces by normalized shape.

Possible signals:
- same ordered tool calls
- similar goal fingerprints
- same input/output pattern
- same validation profile

### 10.3 Infer schema
Extract a candidate input/output schema from repeated traces.

### 10.4 Generate candidate tool
Create a parameterized implementation and corresponding tests.

### 10.5 Evaluate in shadow mode
Do not promote immediately.

Run:
- regression checks
- property-based checks
- compatibility checks
- benchmark checks

### 10.6 Promote
Promote only when quality thresholds are met.

### 10.7 Retire or downgrade
If the skill begins to fail after repo drift or API changes, move it to:
- shadow
- deprecated
- retired

---

## 11. Security and Execution Model

WizardErasmus should assume a zero-trust runtime by default.

### 11.1 Workspace policy
- read/write only inside a bounded workspace
- no host-level writes outside allowed roots
- no shell escape into unsafe paths

### 11.2 Network policy
- default: no external network access
- allowlist only when required
- separate permissions for read-only remote operations vs mutable remote operations

### 11.3 Secrets policy
- no broad environment-variable dumping
- short-lived task-scoped credentials
- explicit permission grants for secret usage

### 11.4 Tool permission model
Each tool should declare permissions such as:
- `read_repo`
- `write_repo`
- `run_tests`
- `run_benchmarks`
- `network_none`
- `network_allowlisted`

### 11.5 Execution isolation
Support two modes:
- **Local developer mode**: unified local workspace
- **Production / CI mode**: sandboxed or containerized workspace with event-sourced state

---

## 12. Validation Strategy

Example-based testing alone is not enough for self-created tools.

### 12.1 Required validators
For promoted tools and nontrivial patches:
- selected unit/integration tests
- property-based tests where meaningful
- contract checks
- benchmark guard for performance-sensitive paths

### 12.2 Property-based testing targets
Good candidates:
- parsers
- serializers
- transforms
- search utilities
- cache logic
- diffing tools
- tree rewrites

### 12.3 Benchmark targets
Good candidates:
- symbol resolution
- impact analysis
- search and retrieval
- bulk patch application
- graph slicing

---

## 13. Suggested Implementation Phases

### Phase A: Core deterministic repo understanding
Implement first:
- `repo.manifest`
- `code.symbol_resolve`
- `code.impact_slice`
- `test.select`
- event log
- local workspace
- tool registry skeleton

**Goal:** make the agent useful for navigation and low-risk patch planning.

### Phase B: Structured editing and validation
Implement next:
- `code.ast_patch`
- evaluator service
- `test.property_seed`
- `perf.benchmark_guard`

**Goal:** make the agent safe enough to propose and validate patches.

### Phase C: Procedural memory and self-created tools
Implement next:
- `meta.skill_lookup`
- `meta.promote_trace`
- procedural memory registry
- promotion / shadow / retirement lifecycle

**Goal:** make successful work reusable and cumulative.

---

## 14. First Practical Milestone

The first milestone should not try to build a full autonomous coding civilization in one leap. That is how projects end up as beautiful castles built on marshmallow foundations.

A realistic first milestone is:

### Milestone 1
- repo scanner and manifest tool
- symbol lookup tool
- impact slice tool
- selected test planner
- append-only task trace log
- local workspace policy
- CLI command to run one end-to-end task

### Deliverable
A command like:

```bash
wizard task run \
  --goal "rename symbol X to Y and update affected tests" \
  --repo /path/to/repo
```

Where the system:
1. maps the repo
2. resolves the symbol
3. computes impact
4. proposes a patch plan
5. selects tests
6. records the trace

That is already enough to create real leverage, and it lays the rails for the later tool-promotion machinery.

---

## 15. Recommended Initial ADRs

Write these Architecture Decision Records early.

### ADR-0001: Workflow first
Default to explicit workflows when task shape is known.

### ADR-0002: Procedural memory is first-class
Promoted tools and workflows are not optional extras. They are a primary memory form.

### ADR-0003: Single mutable state boundary
Keep mutable task state externalized to logs and artifact records. Keep core components as stateless as practical.

---

## 16. References

### Uploaded note
- **AI Agents: Self-Created Tools** (uploaded document used as one of the design inputs)

### External references used in the earlier design synthesis
- Gao et al., **PAL: Program-aided Language Models**  
  <https://proceedings.mlr.press/v202/gao23f.html>
- Schick et al., **LLMs as Tool Makers** / LATM-related paper trail  
  <https://arxiv.org/abs/2305.17126>
- Wang et al., **Voyager: An Open-Ended Embodied Agent with Large Language Models**  
  <https://arxiv.org/abs/2305.16291>
- Microsoft, **Agent Framework Overview**  
  <https://learn.microsoft.com/en-us/agent-framework/overview/>
- Anthropic, **Writing effective tools for AI agents**  
  <https://www.anthropic.com/engineering/writing-tools-for-agents>
- OpenHands, **Design Principles / SDK Architecture**  
  <https://docs.openhands.dev/sdk/arch/design>
- **BigO(Bench): Can LLMs Generate Code with Controlled Time and Space Complexity?**  
  <https://arxiv.org/abs/2503.15242>
- **Use Property-Based Testing to Bridge LLM Code Generation and Validation**  
  <https://arxiv.org/abs/2506.18315>

---

## 17. Closing Note

The single most important move in WizardErasmus is this:

> **turn repeated successful traces into versioned procedural memory**

That is where the project stops being “an agent that often thinks well” and starts becoming “an agent that increasingly builds its own hands.”

As the proverb says:

> **Festina lente.**  
> **«Поспішай поволі.»**

Build the rails first. Then let the wizard run.
