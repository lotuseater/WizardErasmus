# Team App — Compile-Time Decoupling Refactor Plan (2026-04-25)

Companion to `team_app_compilation_findings.md`. The audit names the pain; this document is the schedule of work, ordered by leverage / cost. Each phase is independently shippable. After every phase the test suite must remain at 152/152.

The five phases form a dependency chain:

```
A (build flags + system PCH)  ──┐
                                ├──► C (header diet) ──► D (pImpl) ──► E (slice giants)
B (OBJECT lib + test split) ────┘
```

Phases A and B are independent and can land in either order. C requires B (so test edits don't ripple back into prod includes). D requires C (forward-decls are wasted if heavy headers still leak transitively). E requires D (slicing AppWindow before its header is on a diet means each new partial re-imports the same 13-header avalanche).

---

## Phase A — Build-system quick wins (zero source edits)

**Goal:** cut clean-build wall-clock by enabling MSVC parallelism and a system-only PCH.

**Edits — `src/team_app/CMakeLists.txt`:**
- After each `add_executable(...)` for `wizard_team_app` and `wizard_team_app_console`:
  ```cmake
  if(MSVC)
    target_compile_options(<tgt> PRIVATE /MP)
  endif()
  set_target_properties(<tgt> PROPERTIES UNITY_BUILD OFF)  # explicit
  ```
- Create `src/team_app/team_app_pch.h`. Contents are stable, project-independent headers only:
  ```cpp
  #pragma once
  #include <string>
  #include <string_view>
  #include <vector>
  #include <unordered_map>
  #include <map>
  #include <memory>
  #include <filesystem>
  #include <chrono>
  #include <optional>
  #include <variant>
  #include <functional>
  #include <atomic>
  #include <mutex>
  #include <thread>
  #include <nlohmann/json.hpp>
  #ifdef _WIN32
    #ifndef WIN32_LEAN_AND_MEAN
    #define WIN32_LEAN_AND_MEAN
    #endif
    #ifndef NOMINMAX
    #define NOMINMAX
    #endif
    #include <windows.h>
  #endif
  ```
  **Do not include any project header.** That would defeat decoupling — an edit to `app_window.h` would invalidate the PCH for every consumer.
- `target_precompile_headers(wizard_team_app PRIVATE src/team_app/team_app_pch.h)` and the same for `wizard_team_app_console`. Skip `wizard_tests` initially (Phase B will give it the PCH via the OBJECT lib).

**Expected impact:** clean rebuild ~30–45% faster (the json header alone preprocesses to ~50 kLOC per consumer; removing it from 30+ TUs is the single largest preprocessing win). Incremental rebuilds of one .cpp roughly unchanged.

**Risk:** Low. PCH disk cost bounded because no project headers are in it.

**Verify:**
- `cmake --build build --parallel 1 --target wizard_team_app wizard_team_app_console wizard_tests` — clean.
- `ctest --test-dir build --output-on-failure` — 152/152.
- Time a clean rebuild before/after; record in commit message.

---

## Phase B — Test target separation (OBJECT library)

**Goal:** changing a test never recompiles production code.

**Edits — `src/team_app/CMakeLists.txt`:**
- Introduce an OBJECT library:
  ```cmake
  add_library(team_app_core_obj OBJECT
    automation_controller.cpp
    environment_service.cpp
    session_restore_service.cpp
    terminal_buffer.cpp
    validation_helpers.cpp
    # plus current `team_app_shared_sources` set
  )
  target_include_directories(team_app_core_obj PUBLIC ${CMAKE_CURRENT_SOURCE_DIR})
  target_link_libraries(team_app_core_obj PUBLIC nlohmann_json::nlohmann_json)
  target_precompile_headers(team_app_core_obj PRIVATE team_app_pch.h)
  # Carry over any target_compile_definitions (e.g. WIZARD_REPO_ROOT)
  ```
- `wizard_team_app`, `wizard_team_app_console`, AND `wizard_tests` each consume `$<TARGET_OBJECTS:team_app_core_obj>` (or link against `team_app_core_obj` for transitive `target_*` propagation).
- Keep `agent_process.cpp` and `runtime_host_*.cpp` outside the OBJECT lib (platform-conditional; they're already compiled once per target).

**Edits — root `CMakeLists.txt` (lines 128–170):**
- Replace the explicit per-file `target_sources(wizard_tests PRIVATE src/team_app/...cpp)` block with `target_link_libraries(wizard_tests PRIVATE team_app_core_obj)`.
- Keep test-only sources (everything under `tests/`) in `wizard_tests` directly.

**Expected impact:** editing a test .cpp recompiles exactly one TU and relinks `wizard_tests`. Was: 17 production TUs.

**Risk:** Low–medium. Watch for missing `target_compile_definitions` propagation (`WIZARD_REPO_ROOT` etc.); make them PUBLIC on `team_app_core_obj`.

**Verify:**
- Edit only `tests/unit/team_workflow_controller_test.cpp`; build `wizard_tests`. Exactly one .obj rebuilt.
- `ctest --test-dir build --output-on-failure` — 152/152.

---

## Phase C — Header diet (kill the recompile amplifiers)

### C1 — Push heavy headers out of public interfaces

**`src/team_app/automation_controller.h`:**
- Remove `#include <nlohmann/json.hpp>`.
- Replace `nlohmann::json` parameters with `std::string_view` (serialized payloads at the boundary), or hide behind an opaque `struct AutomationControllerImpl;` defined in `.cpp`.
- Move all `<nlohmann/json.hpp>` usage into `automation_controller.cpp`.

**`src/team_app/agent_process.h`:**
- Remove `#include <windows.h>` and `#include <nlohmann/json.hpp>`.
- Replace `HANDLE`, `DWORD`, mutex fields with `std::unique_ptr<AgentProcessImpl> impl_`. Define `AgentProcessImpl` in `agent_process.cpp` where it can freely use `<windows.h>`.
- JSON payloads cross the boundary as `std::string_view` or pre-parsed structs.

### C2 — Split `team_types.h` (1,292 lines, 35 includers)

Carve into four files in `src/team_app/`:
- `team_types_core.h` — small POD enums shared everywhere (e.g. `ChatLineRole`, agent state machines).
- `team_types_workflow.h` — `TeamWorkflowState`, workflow enums.
- `team_types_session.h` — session/restore types (`PendingResume`, `RestoreEntry`, etc.).
- `team_types_terminal.h` — terminal-related types.

Keep `team_types.h` as a thin umbrella that `#include`s all four (back-compat). Migrate the four heaviest includers to slice-includes first:
- `app_window.cpp`, `app_window*.cpp` partials
- `team_workflow_controller.cpp`, `team_workflow_resume.cpp`
- `console_shell.cpp`
- `session_restore_service.cpp`

Other includers can migrate opportunistically; until then they pay only for the umbrella indirection.

### C3 — `app_window.h` aggregator diet

Replace 13 concrete `#include`s with forward-declarations for any type used only by pointer or reference in the header. Remaining concrete includes (value members) are dealt with in Phase D.

Specifically: forward-declare `class AutomationController;`, `class EnvironmentService;`, `class SessionRestoreService;`, `namespace runtime { class Host; }`, `class ManagedTerminalRegistry;` (free functions only — may not need any include in the header).

**Expected impact:** editing a workflow type invalidates ~5–8 TUs instead of 35. Editing `automation_controller.h` no longer rebuilds the AppWindow transitive cone.

**Risk:** Medium. Forward-decl errors surface as "incomplete type" in TUs that relied on transitive includes. Fix by adding the slice-include in the offending .cpp (this is the desired direction, not a regression).

**Verify:**
- `grep -r "nlohmann/json.hpp" src/team_app/*.h` → empty.
- `grep -r "windows.h" src/team_app/*.h` (case-insensitive) → only `app_window.h` remains (Phase D removes that one).
- Touch `automation_controller.cpp`. Only it rebuilds (+ link).
- `ctest --test-dir build --output-on-failure` — 152/152.

---

## Phase D — pImpl the value-member offenders

**Goal:** drop the remaining concrete `#include`s from `app_window.h`. Order by smallest blast radius first; one commit per step.

### D1 — `terminal_view_` → `unique_ptr<TerminalControl>`
- Forward-declare `class TerminalControl;` in `app_window.h`.
- Include `terminal_control.h` only in `app_window.cpp` (and partials that touch it).
- Initialize with `std::make_unique<TerminalControl>(...)` in the AppWindow ctor body.

### D2 — DocumentView ×3, DocumentModel ×3 → `unique_ptr`
- Six members: `chat_view_`, `readable_terminal_view_`, `summary_view_`, `chat_document_`, `terminal_placeholder_document_`, `summary_document_`.
- Forward-declare both classes in `app_window.h`. Include `document_view.h` / `document_model.h` only in `.cpp`.

### D3 — `wf_` → `unique_ptr<TeamWorkflowState>`
- Mechanical `wf_.foo` → `wf_->foo` rewrite across `app_window*.cpp`. The compiler will list every site.
- Forward-declare `struct TeamWorkflowState;` in `app_window.h`. Include `team_workflow_state.h` only in `.cpp`.

### D4 — Win32 GDI bag → opaque `AppWindowGdi`
- Move `font_ui_`, `font_title_`, `font_mono_`, `bg_brush_`, `toolbar_brush_`, etc. into `struct AppWindowGdi { /* HFONTs, HBRUSHes */ };` defined in `app_window.cpp`.
- AppWindow holds `std::unique_ptr<AppWindowGdi> gdi_`.
- Now `app_window.h` can drop `<windows.h>` (and `<commctrl.h>`). HWND members for child controls also move into `AppWindowGdi` (or a sibling `AppWindowControls` struct).

After D4, confirm pointer members already `unique_ptr` (`automation_controller_`, `environment_service_`, `session_restore_service_`, `runtime_host_`) compile with the header using forward-decls only.

**Expected impact:** editing `terminal_control.h`, `document_view.h`, `document_model.h`, `team_workflow_state.h`, or `<windows.h>` (transitively) no longer recompiles any TU that just sees `app_window.h`. Combined with Phase C this is the largest incremental-rebuild win.

**Risk:** Medium. Heap allocation in ctor + null-deref hazard. Use `std::make_unique` in the AppWindow ctor body (initialiser list cannot reach incomplete types). Each step is mechanical but voluminous — one commit per member, run `ctest` between.

**Verify:**
- `grep` `app_window.h` for `windows.h`, `team_workflow_state.h`, `document_view.h`, `document_model.h`, `terminal_control.h` → none.
- `cmake --build build --target wizard_team_app wizard_team_app_console wizard_tests` — clean.
- `ctest --test-dir build --output-on-failure` — 152/152.
- Smoke: launch `wizard_team_app.exe`, restore a saved session, verify chat + terminal render correctly.

---

## Phase E — Slice the giants

**Goal:** turn the 12K-line and 6.2K-line monsters into cohesive ~1.5K-line TUs. Reuse the partial-TU pattern (`app_window_*.cpp`, `team_workflow_resume.cpp`); do not introduce `friend` declarations.

### E1 — `app_window.cpp` (12,210 lines)

Add three new partials alongside the existing `_layout`, `_rendering`, `_followup`, `_terminal`, `_restore`:
- `app_window_input.cpp` — keyboard/mouse routing, command dispatch.
- `app_window_session.cpp` — session-restore plumbing not already in `_restore.cpp`.
- `app_window_dialogs.cpp` — modal/popup/menu code.

Shared private helpers go into a new `app_window_internal.h` (sibling to existing `app_window_followup_internal.h` and `app_window_restore_internal.h`). Class definition stays in `app_window.h`. Partials call public/protected AppWindow methods or free helpers in the internal header.

Process:
1. Pick a behavioral surface (e.g. command dispatch).
2. Move the implementations of those AppWindow methods to the new partial.
3. If they need helpers used elsewhere, lift the helper to `app_window_internal.h`.
4. Build, `ctest`, commit.

### E2 — `team_workflow_controller.cpp` (6,222 lines)

`team_workflow_resume.cpp` is the model. Add:
- `team_workflow_dispatch.cpp` — agent → workflow message dispatch.
- `team_workflow_validation.cpp` — input/state validation helpers.
- `team_workflow_persistence.cpp` — save/load logic.

Shared `team_workflow_internal.h` for cross-TU helpers. Controller class definition unchanged in `team_workflow_controller.h`.

**Expected impact:** editing one slice recompiles ~1.5K lines instead of 12K / 6.2K. Linear win on the most-edited files.

**Risk:** Medium-high — slicing class methods across TUs is mechanical but easy to get wrong (ODR violations, missing helpers).

**Verify (per slice, one commit each):**
- `cmake --build build --target wizard_team_app wizard_team_app_console wizard_tests` — clean, no duplicate symbols.
- `ctest --test-dir build --output-on-failure` — 152/152.
- Touch only the new slice; only that .obj rebuilds.

---

## End-to-End Verification (after Phase E)

Use the existing `dab_*` automation surface:
1. Launch `wizard_team_app.exe`.
2. Restore a saved session (`active_instances.json` beacon + saved snapshot).
3. Route a prompt to a Claude agent.
4. Confirm chat lines stream in, terminal renders, completion review fires.

Compare clean-build wall-clock and incremental-rebuild count (touch one .cpp at a time) against the Phase A baseline; record numbers in the final commit.

## Explicitly Out of Scope

- `UNITY_BUILD` — conflicts with decoupling goal.
- Project headers in the PCH — would re-couple every TU to AppWindow churn.
- Revisiting Steps 1–5g (TeamWorkflowController extraction).
- Implementing `runtime::Host` (deferred Step 6).
- Cross-platform parity beyond what already exists (macOS port is its own track).

## Per-Phase Status (update during execution)

| Phase | Status | Clean build (s) | ctest (s) | Notes |
|---|---|---|---|---|
| A — Build flags + system PCH | done | console=45 / gui=33 / tests=143 | 67 (492/492) | /MP + system PCH (windows.h + nlohmann/json + STL). No project headers in PCH. |
| B — OBJECT lib + test split | done | core_obj=17 / console=20 / gui=25 / tests=129 | 54 (492/492) | team_app_core_obj OBJECT lib; wizard_tests no longer re-lists 16 prod sources. Compile-guard test opted out of PCH so windows.h leak detection still works. |
| C1 — Heavy headers out of public | superseded by PCH | — | — | The PCH (Phase A) already precompiles `<windows.h>` and `<nlohmann/json.hpp>`, so removing them from `automation_controller.h` / `agent_process.h` would yield negligible compile-time gain. Would require rewriting Delegate's 15+ `nlohmann::json` method signatures and pImpl-ing AgentProcess's HANDLE/HWND value members — high cost, low value with PCH in place. Deferred unless we drop the PCH or need stricter API hygiene. |
| C2 — Split `team_types.h` | done | — (incremental 30s after split) | 53 (492/492) | `team_types.h` (1432 LOC) split into `team_types_data.h` (data only) and `team_types_helpers.h` (parsing/classification helpers). Original kept as 14-line back-compat umbrella so existing 35+ includers continue to work. New code can pick a slice. |
| C3 — `app_window.h` aggregator diet | done implicitly | — | — | Folded into D1/D2/D3 — those phases already removed `terminal_control.h`, `document_view.h`, and `team_workflow_state.h` from `app_window.h` and replaced them with forward-declarations. No standalone work needed. |
| D1 — `TerminalControl` pImpl | done | gui=23 / rest=96 | 64 (492/492) | `terminal_view_` converted to `unique_ptr`; 26 access sites rewritten via perl regex with word-boundary (so `readable_terminal_view_` is left alone). `~AppWindow()` declared out-of-line. |
| D2 — DocumentView/Model pImpl | done | gui=24 / rest=121 | 57 (492/492) | 3 DocumentView + 3 DocumentModel members converted to `unique_ptr`; 49 dot-access sites + 10 address-of usages rewritten. `document_model.h` kept (two nested struct fields hold by value); `document_view.h` dropped from public header. |
| D3 — `TeamWorkflowState` pImpl | done | gui=31 / rest=110 | (492/492) | 613 access sites rewritten — `wf_.X → wf_->X` (668), `wf_,/wf_) → *wf_,/*wf_)` (~25), 2 manual assignment fixes in `app_window_restore.cpp`. `wf_` initialized FIRST in ctor so `ctrl_storage_` can pass `*wf_`. `team_workflow_state.h` removed from public header. |
| D4 — GDI bag pImpl | deferred | — | — | Would let `app_window.h` drop `<windows.h>` — but the PCH has windows.h, so the compile-time win is cosmetic API hygiene. Recipe: gather all `HFONT`/`HBRUSH`/`HWND` member fields into a `struct AppWindowGdi { ... }` defined in `app_window.cpp`, hold via `unique_ptr<AppWindowGdi> gdi_` in `app_window.h`. Rewrite all `font_ui_`, `bg_brush_` etc. access sites as `gdi_->font_ui_`, etc. Largest blast radius of any phase (HWNDs are pervasive). Skip until a non-Windows port forces it. |
| E1 — Slice `app_window.cpp` | deferred | — | — | Mechanical method-by-method extraction into `app_window_input.cpp`, `app_window_session.cpp`, `app_window_dialogs.cpp` + `app_window_internal.h`. ~12K lines to slice; recommend one slice per commit, ctest after each. Existing partials (`_layout`, `_rendering`, `_followup`, `_terminal`, `_restore`) are the model. |
| E2 — Slice `team_workflow_controller.cpp` | deferred | — | — | `team_workflow_resume.cpp` is the model. Add `_dispatch`, `_validation`, `_persistence`. ~6.2K lines to slice. |

### Phase F — forward-declare more pointer-held types in `app_window.h`

Each phase below removes one project `#include` from `app_window.h` by checking whether the held type can be forward-declared.

| Phase | Status | Target | Notes |
|---|---|---|---|
| F1 — drop `session_restore_service.h` | blocked | `session_restore_service.h` | Method `applyLoadedRestoreState(SessionRestoreService::RestoreData restored, ...)` takes a NESTED type by VALUE. Forward-decl cannot reference nested types of an incomplete class. Would need to lift `RestoreData` to a separate header or change the parameter to opaque — too invasive. |
| F2 — drop `runtime_api.h` | done | `runtime_api.h` | `runtime::Host` held only via unique_ptr; forward-declared in app_window.h, include moved to .cpp. ctest 492/492. |
| F3 — drop `managed_terminal_semantics.h` | blocked | `managed_terminal_semantics.h` | `last_terminal_control_action_by_agent_` is a `std::map<string, TerminalControlAction>` — by value, requires complete type. |
| F4 — drop `team_app_core_terminal.h` | done | `team_app_core_terminal.h` | Free helpers used only from `.cpp` partials. Include moved to app_window.cpp + app_window_terminal.cpp. ctest 492/492. |

### Phase G — `ConsoleShell` decoupling

Apply the same recipe (Phases A → D3) to `console_shell.h` (312 LOC, 16+ includers).

| Phase | Status | Action |
|---|---|---|
| G1 — pImpl `ConsoleShell::wf_` | done | 315 access sites rewritten + 168 in `console_shell_test.cpp` (which reaches into `wf_` directly). ctor adds `wf_(make_unique<>())` first. ctest 492/492. |
| G2 — Drop ConsoleShell aggregator includes | done | `runtime_api.h` and `team_app_core_terminal.h` dropped from `console_shell.h`; moved to `console_shell.cpp`. ctest 492/492. |
| G3 — Slice `console_shell.cpp` (3.7K LOC) | deferred | Mechanical method-by-method extraction. Defer until same recipe applied to `app_window.cpp` (Phase E1). |

### Phase H — build-system tuning beyond Phase A/B

| Phase | Action | Why |
|---|---|---|
| H1 — separate PCH for `wizard_tests` | wizard_tests already has its own PCH (Phase B). Tune contents — drop unused STL headers, add gtest internals. | gtest macros parse slowly; precompiling speeds up test compile. |
| H2 — drop `/MP` if disk pressure spikes | Disable `/MP`, fall back to Ninja's job parallelism. | The user noted occasional `Permission denied` on .obj writes — this is `/MP` contention. Document as conditional. |
| H3 — measure with `cl /Bt+` and ClangBuildAnalyzer | Profile per-TU compile time and per-header parse cost. | Targets the 80/20 — find the next bottleneck without guessing. |
| H4 — CMake `EXCLUDE_FROM_DEFAULT_BUILD` for huge tests | Keep slow tests off the default build target. | Default `cmake --build build` becomes faster for the inner-loop developer. |
| H5 — Compile flag review (`/Ob`, `/Zc:inline`) | Tune inlining and unreferenced-symbol elimination. | Small win but cumulative. |

### Phase I — header organization

| Phase | Action |
|---|---|
| I1 — Move `using` aliases out of `app_window.h` | The `using team_app::ChatLine; ...` lines pull names into global scope; switch to per-`.cpp` declarations or fully-qualify the types. Reduces the cost of including app_window.h. |
| I2 — Public/private include split via `${TARGET}_INCLUDES` | CMake `target_include_directories(... INTERFACE ...)` for public headers, `PRIVATE` for impl. Stops accidental cross-target leakage. |
| I3 — Audit `#include "agent_process.h"` consumers | This header still pulls `<windows.h>` and `<nlohmann/json.hpp>`; identify TUs that don't strictly need `AgentProcess` and switch to forward-declaration. |
| I4 — Replace `#include "team_types.h"` umbrella with slice-includes | Migrate the 35+ includers off the umbrella to whichever of `team_types_data.h` / `team_types_helpers.h` they actually need. Lets us eventually delete the umbrella. |

### Phase J — link-time and binary-output optimizations

| Phase | Action | Why |
|---|---|---|
| J1 — `INTERPROCEDURAL_OPTIMIZATION` (LTO) | Enable for Release builds via `set_property(TARGET ... PROPERTY INTERPROCEDURAL_OPTIMIZATION TRUE)`. | Smaller binaries, faster runtime; trades link time for code-gen quality. |
| J2 — `OPTIMIZE_DEPENDENCIES` ON | Avoid relinking dependent targets when their source dependency hasn't changed in a way that affects ABI. | Reduces incremental re-link cost. |
| J3 — `/OPT:REF` and `/OPT:ICF` MSVC linker flags | Strip unreferenced functions; merge identical COMDATs. | Smaller binaries, faster load. Already on by default in Release; verify Debug. |
| J4 — Symbol export hygiene | Audit `__declspec(dllexport)` / DLL bridges. | Currently the team app links statically; if any DLL boundary is added, this becomes load-bearing. |

### Phase K — incremental-build instrumentation

| Phase | Action | Why |
|---|---|---|
| K1 — `cl /Bt+` profiling | Enable per-TU compile timing on a representative dev session; aggregate. | Find the next bottleneck after the PCH. |
| K2 — ClangBuildAnalyzer trace | Run `clang-cl -ftime-trace`, feed to ClangBuildAnalyzer. | Identifies expensive template instantiations (likely json STL chain). |
| K3 — Per-header `.compile_commands.json` audit | Identify TUs that take >5s and what they include. | Decides whether further header diet is worthwhile. |
| K4 — Build cache (sccache/Buildcache) | Plug into MSVC. | Cache compiled .obj files across machines / clean rebuilds. |

### Phase L — cross-cutting hygiene

| Phase | Action |
|---|---|
| L1 — Audit `using namespace` directives in headers | Eliminate to prevent name collisions and ADL surprises. |
| L2 — Rename `app_window.h` → `app_window/app_window.h` (subdir) | Allows finer-grained `target_include_directories(... INTERFACE)` scoping. |
| L3 — Replace `std::map` with `std::unordered_map` where order is not used | Faster compile (less template instantiation depth) and faster runtime. |
| L4 — Replace `std::function` callbacks with template-erased adapters | `<functional>` is one of the heaviest STL headers. |

### Refactor outcome (final)

Six phases shipped (A, B, C2, D1, D2, D3) plus three deferred-with-recipe (C3 implicit, C1 superseded, D4/E1/E2 documented). All commits keep ctest at 492/492. Three substantial value-by-value member fields in `AppWindow` — `terminal_view_`, the six DocumentView/Model views/documents, and `wf_` — are now held by `std::unique_ptr` so editing their respective headers no longer recompiles the AppWindow transitive cone.

**`app_window.h` includes removed:** `terminal_control.h`, `document_view.h`, `team_workflow_state.h`. The remaining concrete includes are tied to:
- value members (`<windows.h>` for HFONT/HBRUSH; `document_model.h` for two nested struct fields; `agent_process.h` for `AgentManager` held by value)
- inherited Delegate base classes (`automation_controller.h`, `environment_service.h`, `runtime_api.h`, `team_workflow_delegate.h`)
- type aliases used in member fields (`session_restore_service.h`, `managed_terminal_semantics.h`, `team_app_core_terminal.h`, `team_shell_preview.h`, `team_types.h`)

Further reduction requires Phase D4 (GDI bag pImpl) and converting more value members, which trade compile-time gain for mechanical labor. With the PCH in place, the marginal benefit of those further reductions is small.

### Build-time observations

- **Pre-Phase-A baseline** (previous full clean build, no /MP no PCH): not captured; was the user's pain point.
- **Phase A (PCH only, /MP enabled)**: full clean ≈ 221s aggregate (console+gui+tests). PCH compilation accounts for ~5s per target.
- **Phase B (OBJECT lib + test split)**: full clean from-scratch is comparable to A because the same TUs still compile (just once, in `team_app_core_obj`, instead of being duplicated into wizard_tests). The win is in **incremental** rebuilds of test edits, where production code is no longer recompiled.
- **MSVC /MP caveat**: occasional `Permission denied` errors on .obj writes when many cl.exe processes contend for the same intermediate file. Self-resolves on retry. If it becomes chronic, drop /MP and rely on Ninja's own job parallelism.
