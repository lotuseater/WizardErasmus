# Mechanical, algorithmic file-slicing recipe (Team App)

## See also

- [team_app_mechanical_slicing_planner.md](./team_app_mechanical_slicing_planner.md) — cross-pollination notes from the sister Python repo (`Serial_to_Google_Doc_topdown/tools/python_split_planner.py`). Records which planner ideas transfer to C++ (AST-based seam detection, family grouping, weakly-connected components, scoring) and which don't (dynamic imports, monkeypatch surfaces). Adds a recommendation to write `tools/cpp_split_planner.py` when the next ≥3000-line C++ file appears.

## Why a new approach was needed

Phase E2's first 7 slices used a "duplicate helpers per-TU" pattern:

1. Identify which methods to extract.
2. `grep` the body for called functions.
3. For each callee, search the source tree to determine: header, member, anon-ns helper.
4. For each anon-ns helper, **copy the body verbatim** into the new slice's anonymous namespace (per-TU duplication is ODR-safe under internal linkage).
5. Resolve transitive helper deps (e.g. `clearCompletionReviewTracking` calls `completionReviewScopeIdForSubject`).
6. Append `<filesystem>`, `<fstream>`, `<cctype>` etc. when the helpers reference them.
7. Build → fix missing identifier or wrong field name → rebuild → repeat.

**Cost**: each slice took 30–60 minutes of agent attention plus 1–3 build cycles to track down missed transitive helpers (e.g. `extractWorkOnlyInPathLocal` → `stripCommandTokenDecorationsLocal`, `extractCommandOptionIntLocal` → `extractCommandOptionValueLocal`). The work scales as **O(N × M)** where N is the slice count and M is the average helper-fan-in per slice.

For the remaining E2 work (`handleCompletedPrompt`, ~836 lines, ~30 helper deps) the fan-in had grown so large that a slice would balloon to ~1500 lines just to carry its duplicate-helper preamble.

## The mechanical alternative

**Promote all pure anon-namespace helpers to the existing internal header once. Then every future slice is a straight copy-paste of method bodies.**

This converts the cost from **O(N × M)** (every slice copies M helpers) to **O(M + N)** (move M helpers once, then N trivial cuts).

### Pre-conditions for promotion safety

A helper is **safe to promote** to a header (and made `inline`) when ALL of:

- It's a free function (not a member).
- It has no `static` storage state.
- It does not capture file-scope mutable globals.
- It does not depend on a translation-unit-private type.
- It is `constexpr`-eligible OR `inline` makes it ODR-compliant.

A helper **must stay in anon namespace** when ANY of:

- It uses `static thread_local` storage.
- It refers to a TU-private struct that we are not also promoting.
- It is a `friend` of an anon-namespace class.

For the file `src/team_app/team_workflow_controller.cpp`, all 35 anonymous-namespace helpers (lines 27–1230) and 4 supporting structs/enums passed the safety check on 2026-04-26: zero `static` state, zero TU-private dependencies. The whole 1204-line block becomes movable.

For `src/team_app/app_window.cpp`, the same audit applies but each anon-ns helper must be re-checked because Win32 callbacks frequently use `static thread_local` for tracking. Run the audit before mass-moving.

## Algorithm (executable pseudocode)

```text
1. boundaries = find_lines(file, "^namespace \\{$") .. find_lines(file, "^\\}  // namespace$")
   helpers   = parse_top_level_declarations(file[boundaries])

2. for each helper in helpers:
       if has_static_state(helper) or uses_global_mutable(helper):
           keep_anon[helper] = true
       else:
           promote[helper]   = true

3. write helpers in `promote` to `<base>_internal.h` as `inline`,
   wrapped in `namespace team_app { ... }` (NOT anon namespace —
   inline functions need external linkage with a name to be ODR-mergeable).

4. delete those helpers from the .cpp file.
   The .cpp file's anon namespace shrinks to only `keep_anon`.

5. Every slice file simply does:
       #include "<base>_internal.h"
   and never duplicates helpers again.

6. Build + ctest. If green, slicing the rest of the file is trivial:
       - select method body line range
       - copy to new <base>_<topic>.cpp with a single header include
       - sed -i 'A,Bd' base.cpp
       - add to CMakeLists
       - one build, one ctest, commit.
```

## Implementation notes for the Wizard Erasmus codebase

### `team_workflow_controller_internal.h` after promotion

The header gains:

- 4 supporting types: `SharedFileProgressSnapshot`, `StateAuditRuleId` enum, `StateAuditIssue`, `PlanStructureDiagnostics`, `StructuredSharedFileWorkerReply`.
- ~8 file-scope `constexpr` constants (`kStateAuditIdleMs`, `kStalledRunRecoveryIdleMs`, …).
- ~35 `inline` free functions (string trimmers, lifecycle-status mappers, plan-structure analyzers, completion-review-state queries, etc.).

All become reachable to any slice via `#include "team_workflow_controller_internal.h"`. The header still uses `team_app::` namespace — same as today — so call sites are unchanged.

### Why `inline` (not `namespace anon`)

A `namespace { inline ... }` would compile but each TU still gets its own copy. Putting `inline` in a header at named namespace scope is the standard ODR-merging recipe: every TU sees the same definition, the linker keeps one copy.

### What NOT to promote

These should stay in the .cpp's anon namespace because they are TU-private to the consumer:

- Lambdas captured by name inside method bodies (they are not free functions).
- Helpers that reference classes only declared in the .cpp file.

In the controller as of 2026-04-26, there are zero such cases. So the entire block can move.

### Cost summary

| Approach | Per-slice token cost | Per-slice human time | Risk |
|---|---|---|---|
| Per-TU duplication (E2.1–E2.7) | ~30–60k tokens | 30–60 min | Medium (transitive helpers easy to miss; rebuild cycles eat time) |
| **Header promotion (this doc)** | **~3–5k tokens** | **~5 min** | **Low** (one big move, then mechanical cuts) |
| Auto-extract script | ~10k tokens upfront, then ~1k per slice | 10 min upfront, ~1 min per slice | Low–Medium (script bugs; less reviewable diffs) |

The header-promotion path wins on every axis once you have ≥3 slices left. For the remaining `handleCompletedPrompt` slice plus any future work on this file, it pays for itself in the first commit.

## When this approach does NOT work

**`app_window.cpp` may have at least one helper with `static thread_local` state** (e.g. WindowProc trampolines, paint cache). Run the audit (`grep -nE "static thread_local|static [A-Z]" src/team_app/app_window.cpp` between the anon-ns boundaries) before mass-moving. If 1–2 helpers fail the audit, leave them in the .cpp anon ns and promote the rest.

**Cross-TU template dependencies** (helpers that take template parameters) need their full bodies in the header anyway, which is what `inline` already gives you. No special handling needed.

**Helpers that depend on a TU-private struct** must be promoted *together with their type*. If the struct is itself unsafe to promote, both stay anon.

## Result on this codebase (2026-04-26)

After header promotion:

- `team_workflow_controller_internal.h`: grows from 33 lines → ~1200 lines (header only, paid once).
- `team_workflow_controller.cpp`: shrinks by ~1200 lines (the whole anon-ns helper block moves out).
- Future slices: each is a 5-minute mechanical operation — `sed` cut + 1-line header include + CMake entry.

The 8 already-shipped E2 slices keep working unchanged: their per-TU helper duplicates are ODR-safe with the new header copies because the duplicates have internal linkage and the header has external linkage; both can coexist. (We can clean up the duplicates in a separate pass; not required for correctness.)
