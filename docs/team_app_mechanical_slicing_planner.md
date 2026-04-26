# Cross-pollination: Python `python_split_planner.py` → C++ slicer

## Source

The Serial_to_Google_Doc_topdown sister repo ships a planner that ranks safe-to-extract groups in a Python module:

- `tools/python_split_planner.py`
- `docs/mechanical_python_split_strategy_2026-04-26.md`
- `docs/_generated_python_split_planner_2026-04-26.md`

It is conservative on purpose. It does not rewrite files. It only points at "good seams" so the human picks the next 1–2 mechanical extractions and the smallest verified-commit lane.

This doc records which ideas of that planner **transfer to this C++ codebase**, which **don't**, and what concrete adaptation makes sense for `team_workflow_controller.cpp` and `app_window.cpp`.

## What transfers cleanly

| Python planner concept | C++ equivalent | Worth porting? |
|---|---|---|
| AST-parse top-level functions | Detect `Class::method(...)` definitions and free helpers in a `.cpp` | **Yes** |
| Internal call edges (`graph[src] = {dst,…}`) | Method body → set of called identifiers (anon-ns helpers + sibling member methods) | **Yes** |
| External calls / imports | Calls to symbols declared in headers (`team_types_helpers.h`, `team_prompt_builder.h`, `WorkflowDelegate*`) | **Yes** |
| Family grouping by name prefix (`apply_*`, `build_*`, `_normalize_old_*`) | Family by class-method prefix (`ensure*Active`, `promote*`, `on*Done`, `paint*`, `handleCompleted*`) | **Yes — high signal in our code** |
| Weakly-connected component grouping | Same; identifies the "giant component" that resists splitting | **Yes** |
| Group score = base − dynamic_import_penalty − cross_out_penalty − external_calls_penalty | Group score = base − cross_out_penalty − header_dep_penalty − Win32_API_count_penalty | **Yes, with adjusted weights** |
| Output a markdown ranked report | Same | **Yes** |

For team_workflow_controller.cpp, a port would have **automatically surfaced** the slice families we did by hand:

- `ensure*Active` → `team_workflow_review_gates.cpp` (4 methods, scored high — contiguous, modest external calls)
- `promote*Acceptance*` + `accept*WithoutReview` → `team_workflow_review_decisions.cpp`
- `on*Done`, `launch*Execution`, `setPhase` → `team_workflow_phases.cpp`
- `applySupervisorDirectives` → `team_workflow_directives.cpp`
- `recordCompletionReview` → `team_workflow_review_record.cpp` (single high-LOC method, low fan-out)
- `repair*`, `force*Recover*`, `runStateConsistencyAudit` → `team_workflow_validation.cpp`

It would also have **flagged the danger** in `routePromptToAgent` + `handleCompletedPrompt`: extremely high external-call fan-in to ~30 anon-ns helpers. We discovered that the hard way; a planner would have warned upfront.

## What does NOT transfer

| Python planner concern | C++ equivalent | Action |
|---|---|---|
| Dynamic imports inside function bodies | n/a (C++ has no runtime imports) | **Skip** |
| Test monkeypatching (`monkeypatch.setattr`) | n/a (C++ tests do dependency injection through interfaces, not runtime patching) | **Skip** |
| `runtime alias indirection`, `c_core` handles | partly applies: `WorkflowDelegate*` is the analogue but it's a stable API, not a moving target | **Reduced weight** |
| Hidden semantic clusters that share formatting helpers | applies: `extractCommandOptionValueLocal`, `pathToUtf8`, `trimMatchingQuotesLocal` style | **Keep as a penalty** |
| AST parse via Python's `ast` module | requires libclang or a regex-heuristic parser for C++ | **Adaptation cost** |

The biggest difference: in Python, the danger is "fully automatic rewrite is unsafe because of monkeypatching/dynamic imports". **In C++, the equivalent danger is "fully automatic helper de-duplication breaks ODR if you forget to delete the per-TU duplicates".** That's exactly the trap I hit when promoting helpers to `team_workflow_controller_internal.h` — the existing slices' anon-ns duplicates collided with the new header inline functions, producing an `'ambiguous call'` build error.

So the C++-adapted lesson is:

> **Mechanical seam detection: yes. Mechanical slice extraction: yes (with helper-promotion as a one-time prep step). Blind helper-promotion across TUs: no — must clean up per-TU duplicates in the same atomic change.**

## Concrete adaptation for this repo

A C++ port that would pay for itself in the remaining E2 + future D4 work:

### `tools/cpp_split_planner.py`

Inputs: one or more `.cpp` files in `src/team_app/`.

Output: a ranked markdown report with:

1. Top-level helpers (anon-ns or file-scope free functions) — for each: name, line range, LOC, called set, callers set.
2. Class methods (`Class::method`) — same metadata.
3. Family groups by name prefix.
4. Weakly-connected components — to surface the "giant component" hot path that should NOT be sliced blindly.
5. Score for each group:
   - `+100` base
   - `−min(15·external_header_calls, 45)` (penalty for cross-header chatter)
   - `−min(3·cross_group_calls, 30)` (penalty for cohesion leakage)
   - `−min(2·win32_api_calls, 20)` (Win32 fan-out — applies to app_window.cpp)
   - `−10` if group contains a known hot-path method (`handleCompletedPrompt`, `wndProc`, `handleMessage`)
6. A "blockers" section listing helpers that need promotion-then-de-dup before the group can be safely sliced.

Implementation note: parse with regex first (cheap, ~80% accuracy on our codebase because we've already enforced consistent formatting). Upgrade to libclang only if the regex misses real cases. For the families we already shipped, a regex parser would have correctly grouped:

- `^bool TeamWorkflowController::ensure(\w+)\(` → `ensure_*` family
- `^void TeamWorkflowController::on(\w+)Done\(` → `on_*Done` family
- `^bool TeamWorkflowController::promote(\w+)\(` → `promote_*` family

Class methods are already easy to extract algorithmically; the hard part — what we discovered the hard way — is **which anon-ns helpers each group transitively pulls in**. The planner's job is to spit out that helper-fan-in set so the slice file can be assembled mechanically.

### Where the C++ planner would have changed our timeline

Looking back at the 7 E2 slices already shipped this session, each took 30–60 min of agent attention because of the "find all helpers, check transitive deps, copy them" loop. A planner would have collapsed steps 1–3 of [the algorithm in `mechanical_slicing.md`](./team_app_mechanical_slicing.md) into a 5-second invocation:

```
py -3.14 tools/cpp_split_planner.py src/team_app/team_workflow_controller.cpp \
    --markdown-out docs/_generated_cpp_split_2026-04-26.md
```

Output would have a section per candidate slice with helper-fan-in pre-computed:

```
## Group: review_gates  (score 87)
methods (4): ensureSubplanReviewActive, ensureCompletionReviewActive, ensureCriticalReviewTurnsActive, ensurePhaseCriticalTurnActive
loc: 800
helper fan-in (anon-ns):
  - completionReviewHasEffectiveReviewerTurn  (line 766)
  - hasActiveWorkerTurn                         (line 1332)
  - hasTaggedLeaderTurn                         (line 1345)
  - clearCompletionReviewTracking              (line 1203)
  - … 12 more
header fan-in:
  - team_types_helpers.h: 18 calls
  - team_prompt_builder.h: 7 calls
cross-group calls: 3 (warn — verify before extracting)
blockers: none
recommendation: extract as team_workflow_review_gates.cpp
```

This is the 80% of slice prep that we currently do by hand.

## Why I'm NOT writing the planner right now

Two reasons:

1. The remaining E2 work is small enough (1–2 slices left) that the planner doesn't pay for itself on the return. It DOES pay for itself the next time someone faces a 6,000+ line .cpp file in this or another C++ project.
2. The header-promotion approach in `mechanical_slicing.md` already collapses the per-slice cost to ~5 minutes — the planner would mostly help with the FIRST cut (deciding what to promote and what each group's fan-in is). For team_workflow_controller.cpp, that audit is already done (1204 lines of helpers identified, all promotable).

So the cost/benefit favours: **keep the doc as a future-build recipe; ship the planner only if/when a third large file comes in.**

## Strategy recap (combined)

After this cross-pollination, the consolidated splitting-refactor strategy for the Wizard Erasmus C++ codebase is:

| Step | Tool | Output |
|---|---|---|
| 1. Identify slice candidates | (manual now; future: `cpp_split_planner.py`) | Ranked list of method families with helper fan-in |
| 2. Promote pure anon-ns helpers to `<base>_internal.h` as `inline` | One-shot Python regex transform (proven for `team_workflow_controller_internal.h`, see `mechanical_slicing.md`) | Header grows by ~1200 lines, .cpp shrinks by same, slices stop needing duplicates |
| 3. **Atomically** delete per-TU duplicates from existing slice files | Mechanical sed deletion of anon-ns blocks (see `mechanical_slicing.md` Step 5) | No ambiguous-call build errors |
| 4. For each new slice: `sed` cut method bodies + 1-line header include + CMake entry | Manual (5 min) | Slice file ready |
| 5. Build + ctest per slice (or batched 2–3 if recipe is validated; see `feedback_bigger_steps_when_straightforward`) | `cmake --build … && ctest` | 495/495 green |

The Python repo's lesson — "mechanical planner first; small verified extraction commits second; never one-shot blind rewrite" — applies here too. The exact ratio of automation vs. manual review is different (C++ is more amenable to mechanical extraction once helpers are promoted; Python's monkeypatch surfaces are more of a hazard) but the philosophy is the same.

## Recommended next ports (if planner gets written)

If/when `cpp_split_planner.py` ships, the highest-value targets in this repo are, in order:

1. `src/team_app/app_window.cpp` (10,141 lines, ~190 methods after E1) — would surface the next set of slice families (`recoverCompleted*`, `console_runtime_*`, `automation_*`).
2. `src/team_app/team_workflow_controller.cpp` (currently 2,400 lines after the in-progress promotion + 7 E2 slices) — to confirm the giant `routePromptToAgent`/`handleCompletedPrompt` component really is one un-slice-able chunk vs. having an internal seam.
3. Future C++ files in this codebase that grow past ~3,000 lines.
