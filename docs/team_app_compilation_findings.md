# Team App — Compilation & Coupling Audit (2026-04-25)

Snapshot of the team_app C++ codebase at `src/team_app/` measured against the goal of fast incremental builds and weak coupling between translation units. This document is the input to `team_app_compilation_refactor_plan.md` — it answers "where does the pain come from?", not "what do we do about it?".

## TL;DR

- **One file dominates compile time:** `app_window.cpp` is 12,210 lines and `team_workflow_controller.cpp` is 6,222 lines. Editing either pays the full preprocessing + codegen cost of an outsized translation unit.
- **One header dominates recompilation:** `team_types.h` is 1,292 lines and is included by 35 files. Any edit to it cascades into ~17 production TUs and the entire test target.
- **Public headers leak heavy dependencies:** `<nlohmann/json.hpp>` and `<windows.h>` appear in `automation_controller.h` and `agent_process.h`. Every consumer of those headers pays the JSON template cost plus the Windows preprocessor mass.
- **Test target re-compiles production code:** `wizard_tests` re-lists `src/team_app/*.cpp` directly, so editing a test invalidates 17 prod object files.
- **Build-system levers are unused:** no `/MP` (MSVC parallelism), no PCH, no OBJECT library split.
- **What's already done:** TeamWorkflowController extraction (Steps 1–5g) is complete and stable. WorkflowDelegate and the other Delegate interfaces are in place. 152/152 tests pass. Don't redo this.

## File Size Inventory

| File | Lines | Notes |
|---|---|---|
| `app_window.cpp` | 12,210 | Already partly sliced into `_layout.cpp`, `_rendering.cpp`, `_followup.cpp`, `_terminal.cpp`, `_restore.cpp`. Still huge. |
| `team_workflow_controller.cpp` | 6,222 | `team_workflow_resume.cpp` exists as a partial; more slicing needed. |
| `console_shell.cpp` | 3,715 | |
| `session_restore_service.cpp` | 3,052 | |
| `agent_process.cpp` | 2,911 | |
| `automation_controller.cpp` | 1,840 | |
| `team_types.h` | 1,292 | Public header. Worst recompilation amplifier. |
| `app_window_rendering.cpp` | 1,147 | |
| `environment_service.cpp` | 1,136 | |
| Everything else | < 900 | |

## Header Fan-Out (recompile amplifiers)

| Header | Includers | Risk |
|---|---|---|
| `team_types.h` | 35 | **Highest.** A single struct change rebuilds the world. |
| `app_window.h` | 30+ | 803 lines, includes 13 concrete project headers. Aggregator anti-pattern. |
| `console_shell.h` | 16+ | Includes 8 project headers. |
| `automation_controller.h` | many | Public header pulls `<nlohmann/json.hpp>`. |
| `environment_service.h` | many | Reached transitively through `app_window.h`. |

## Heavy-Header Pollution

Headers that drag system / vcpkg cost into every consumer:

| Public header | Pulls | Why bad |
|---|---|---|
| `agent_process.h` | `<windows.h>`, `<nlohmann/json.hpp>` | Pollutes any TU that just wants the `AgentProcess` symbol. |
| `automation_controller.h` | `<nlohmann/json.hpp>` | Heavy template instantiation for every includer. |
| `app_window.h` | `<windows.h>`, `<commctrl.h>`, `<atomic>`, `<deque>`, `<future>`, `<thread>` | The aggregator. |

`<nlohmann/json.hpp>` is included from 30+ TUs across team_app. With no PCH, every one of those preprocesses ~50k lines of templates.

## Public-Header Weight (% private detail leaked)

| Header | Public API | Private state in header | Verdict |
|---|---|---|---|
| `app_window.h` (803 LOC) | ~150 lines (delegate overrides + `run()`) | ~650 lines (250+ private methods, ~400 lines of HWND/HFONT/HBRUSH/state fields) | ~87% private leakage. Strong pImpl candidate. |
| `automation_controller.h` (215 LOC) | ~20 lines + `Delegate` (~150) | ~100 lines | Boundary already abstract; State struct still leaks 12 refs. |
| `console_shell.h` (312 LOC) | ~10 lines + delegate overrides | ~80 lines | Transitive include chain is the bigger problem than private leakage. |
| `agent_process.h` (193 LOC) | small | HANDLE/DWORD/mutex fields | Win32 fields force `<windows.h>` in the public header. |

## Member Field Matrix — Forward-Decl Eligibility

`AppWindow`'s members fall into two camps:

**By value (block forward-decl, force `#include` in `app_window.h`):**
| Field | Type | Header pulled |
|---|---|---|
| `wf_` | `TeamWorkflowState` | `team_workflow_state.h` |
| `chat_view_`, `readable_terminal_view_`, `summary_view_` | `DocumentView` ×3 | `document_view.h` |
| `chat_document_`, `terminal_placeholder_document_`, `summary_document_` | `DocumentModel` ×3 | `document_model.h` |
| `terminal_view_` | `TerminalControl` | `terminal_control.h` |
| `font_*`, `*_brush_` | `HFONT`, `HBRUSH` | `<windows.h>` |
| `agent_overrides_` | `map<string, LaunchProfile>` | `launch_profile.h` |

**Already pointer / smart pointer (forward-decl ready):**
| Field | Type | Status |
|---|---|---|
| `ctrl_storage_` | `shared_ptr<TeamWorkflowController>` | OK |
| `automation_controller_` | `unique_ptr<AutomationController>` | Confirm header uses fwd-decl |
| `environment_service_` | `unique_ptr<EnvironmentService>` | Confirm header uses fwd-decl |
| `session_restore_service_` | `unique_ptr<SessionRestoreService>` | Confirm header uses fwd-decl |
| `runtime_host_` | `unique_ptr<runtime::Host>` | Confirm header uses fwd-decl |
| `agents_` | `AgentManager` (by value) | **Blocker** — held by value |

`ConsoleShell` is similar: `wf_` by value (TeamWorkflowState), `ctrl_` and `host_` already `unique_ptr`.

No `friend` declarations exist anywhere — coupling is purely through includes and member fields. That's good news; it means decoupling is mechanical, not architectural.

## Existing Decoupling Seams (leverage, don't reinvent)

- `WorkflowDelegate` (`team_workflow_delegate.h`): pure-virtual, 30+ methods. Boundary controller↔shell. **Solid.**
- `AutomationController::Delegate`: pure-virtual, 25+ methods. Boundary automation↔shell.
- `EnvironmentService::Delegate`: pure-virtual, 3 methods.
- `runtime::Host` / `runtime::Session` (`runtime_api.h`): declared abstract; factory `createRuntimeHost()` returns nullptr (Step 6 deferred — out of scope here).
- Partial-TU pattern: `app_window_layout.cpp`, `app_window_rendering.cpp`, `app_window_followup.cpp`, `app_window_restore.cpp`, `app_window_terminal.cpp`, `team_workflow_resume.cpp` — class stays in one header, methods spread across .cpps.
- Internal-header pattern: `app_window_followup_internal.h`, `app_window_restore_internal.h` — share private helpers across partials without exposing them to consumers.

## Build-System Inventory

- **Toolchain:** CMake 3.28, C++23, MSVC `cl.exe`, Ninja generator, vcpkg for dependencies.
- **Targets:** root produces `wizard_core` (STATIC), `wizard_erasmus` (exe), `wizard_team_app_console` (exe). `src/team_app/CMakeLists.txt` adds `wizard_team_app` (Win32 GUI) and `wizard_team_app_console`.
- **Test target:** `wizard_tests` re-lists `src/team_app/*.cpp` (root `CMakeLists.txt` lines 128–170). Test edits recompile production code.
- **Compile flags applied:** `NOMINMAX`, `WIN32_LEAN_AND_MEAN`, `/bigobj` (MSVC). `/MP` (MSVC parallel compilation) is **not set**.
- **PCH:** no `target_precompile_headers` anywhere.
- **Object libraries:** none in team_app.
- **Unity build:** off (and should stay off — conflicts with decoupling goal).
- **Other tooling:** no `.clang-tidy`, no `.clang-format`, no committed `compile_commands.json`. `compile_commands.json` is generated under `build/`.
- **Disk constraint:** memory notes that C: drive is tight; `--parallel 1` is occasionally forced. PCH disk cost must stay bounded.

## What Already Shipped (Steps 1–5g)

Per `MEMORY.md` and `TEAM_PLAN.md`:
- `team_types.h`, `team_workflow_state.h`, `team_prompt_builder.h/.cpp` extracted as platform-neutral data + helpers.
- `team_workflow_delegate.h` defines the controller↔shell boundary (30+ pure-virtual methods).
- `team_workflow_controller.cpp` (~2.7K lines of orchestration logic) extracted from AppWindow.
- 152/152 tests passing.

Steps 6–10 were assessed and deferred (`project_team_app_refactoring_step6_to_10_assessment.md`); they need real consumers (e.g., a non-Windows port using `runtime::Host`) before the abstraction work pays off. Compile-speed work in this audit is independent of Steps 6–10 and should not block on them.

## Out of Scope

- `runtime::Host` implementation (Step 6 deferred).
- Full macOS port (separate track).
- Unity builds (counter to decoupling goal).
- Project headers inside the PCH (would re-couple every TU to AppWindow churn).
- Revisiting any Step 1–5g extraction.
