# Team App — Next Slice Recommendations (2026-04-27)

Source: `tools/slicing_planner.py` run on all `src/team_app/*.cpp` files >1500 LOC.
Full report: [_generated_team_app_slicing_2026_04_27.md](./_generated_team_app_slicing_2026_04_27.md).
JSON: [_generated_team_app_slicing_2026_04_27.json](./_generated_team_app_slicing_2026_04_27.json).

## Files in scope (>1500 LOC, sorted)

| File | LOC | Symbols (methods/helpers) |
|---|---|---|
| `console_shell.cpp` | 4043 | 164 (138 / 26) |
| `app_window.cpp` | 3560 | 194 (72 / 122) |
| `session_restore_service.cpp` | 3288 | 72 (10 / 62) |
| `agent_process.cpp` | 3154 | 112 (64 / 48) |
| `team_workflow_controller.cpp` | 2157 | 53 (21 / 32) |
| `automation_controller.cpp` | 1671 | 34 (15 / 19) |

Files <1500 LOC are excluded per the slicing-planner threshold.

## Ranked next slices

Ranked by `(score × proportional LOC reduction)`, with hot-path methods and large-fan-in components excluded.

### 1. `automation_controller.cpp` → `automation_controller_snapshots.cpp`

- **Family**: `build_*`
- **Methods (3)**: `buildV1Snapshot` (144 loc), `buildLightweightV1Snapshot` (89 loc), `buildBeaconEntry` (116 loc)
- **Total LOC**: 349 (~21% of the parent file)
- **Score**: 43, blockers: none
- **Helper fan-in (4)**: `beaconPath`, `envUnsignedLongLongOrDefault`, `headExcerpt`, `utf8PathString` — all currently in the .cpp anon-ns, used 36× across the file (must promote, not copy)
- **Required prep**: promote the 4 helpers to `automation_controller_internal.h` as `inline` (header already exists with 8 declarations — additive, low-risk).
- **Decoupling win**: separates "snapshot construction" from "polling/lifecycle/IPC" concerns. Snapshot building is pure state→JSON; the rest of `automation_controller.cpp` runs the run-loop and beacon writes.
- **Compile-time win**: snapshot builders pull in `nlohmann/json` heavily; isolating them lets the rest of the controller iterate without re-running the JSON template instantiation cost.

### 2. `agent_process.cpp` → `agent_process_command_lines.cpp`

- **Family**: `build_*`
- **Methods (4)**: `buildCodexExecCommandLine`, `buildConPtyCommandLine`, `buildLegacyCommandLine`, `buildStreamJsonCommandLine`
- **Total LOC**: 168 (~5% of the parent file)
- **Score**: 34, blockers: none
- **Helper fan-in (6)**: `appendClaudeReasoningEffortArg`, `appendCommandPrefix`, `needsCmdWrapper`, `quoteCmdArg`, `splitResolvedCommandArgs`, `utf8ToWide` — currently anon-ns, must promote.
- **Required prep**: create `agent_process_internal.h` (does not yet exist) and promote the 6 helpers as `inline`.
- **Decoupling win**: command-line construction is pure string manipulation; isolating it lets the new TU avoid the heavy Win32 process-spawn headers (`Windows.h`, ConPTY API). `agent_process.cpp` would shrink and stop pulling string-formatting code through the same compilation unit as `CreateProcess`/`InitializeProcThreadAttributeList`.
- **Compile-time win**: this is the biggest header-decoupling win in the candidate set — the resulting TU compiles in seconds.

### 3. `console_shell.cpp` → small follow-ups

- `ConsoleShell::setStartupProfileForAutomation` (single, 122 LOC, score 40) — clean isolated method; helper fan-in is 4 (parser helpers).
- `ConsoleShell::buildSnapshotJson` + `ConsoleShell::buildLightweightSnapshotJson` (adjacent at lines 2221-2548, 328 LOC combined) — natural pair the planner did not group automatically; would form a `console_shell_snapshots.cpp` slice.

### 4. `session_restore_service.cpp` — defer

The big methods are individually large (`loadRestoreState` 492 loc, `buildSnapshot` 320 loc, `buildRestorableSessionState` 307 loc) but they share a 48-helper fan-in (`component_1` blocker: large helper fan-in). Slicing requires header-promoting ~20+ helpers first — significantly bigger prep than 1+2.

### 5. `team_workflow_controller.cpp` — defer

The remaining mass is dominated by `handleCompletedPrompt` (847 loc, hot-path). The misc group is 20 small methods (avg ~21 loc each) — splitting would create a TU with low LOC-per-method, low payoff. The 7 slices already shipped this session captured the high-value extractions.

### 6. `app_window.cpp` — saturated

After this morning's 12 slice extractions plus the just-committed `app_window_workflow_apply` slice, the planner's top remaining candidate (`component_2`, 485 loc, score 20) is a mixed bag of UI-state helpers with a heavy 9-helper fan-in. Returns are diminishing — only revisit if a clear UI-event family emerges.

## Recommended order

1. **`agent_process.cpp` → command-lines slice** — first, because creating `agent_process_internal.h` (does not yet exist) is the same kind of move as the existing `team_workflow_controller_internal.h` pattern; once done, future slices on this file are cheaper.
2. **`automation_controller.cpp` → snapshots slice** — biggest single proportional reduction; helper-promotion is small (4 helpers added to an existing internal.h).
3. **`console_shell.cpp` → snapshots pair** — two adjacent methods, isolated effort.

## Mechanical recipe (per slice)

Per [`docs/team_app_mechanical_slicing_planner.md`](./team_app_mechanical_slicing_planner.md) and [`docs/team_app_mechanical_slicing.md`](./team_app_mechanical_slicing.md), each slice is one atomic commit:

1. Promote anon-ns helpers to `<base>_internal.h` as `inline`.
2. Delete duplicates from the source `.cpp` anon-ns in the same change.
3. Create new TU; `#include "<base>_internal.h"` at top.
4. Move method bodies with `Class::method(...)` qualification preserved.
5. Add new TU to `CMakeLists.txt`.
6. `cmake --build build -j 1` to verify; `ctest -j 1` for tests.

The orphan-TU bug from commit `4c8768c` (fixed in `48c58d0`) is the prototypical hazard: the new TU was committed but the `CMakeLists.txt` entry was forgotten — so the new TU never compiled and the duplicates would have collided the moment it did. Land step 5 in the same commit as steps 1-4.
