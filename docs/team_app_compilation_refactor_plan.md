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
| C1 — Heavy headers out of public | superseded | — | — | The PCH (Phase A) already precompiles `<windows.h>` and `<nlohmann/json.hpp>`, so removing them from `automation_controller.h` / `agent_process.h` would yield negligible compile-time gain. Doing so would require rewriting Delegate's 15+ `nlohmann::json` method signatures and pImpl-ing AgentProcess's HANDLE/HWND value members — high cost, low value. Deferred unless we drop the PCH or need stricter API hygiene. |
| C2 — Split `team_types.h` | done | — (incremental 30s after split) | 53 (492/492) | `team_types.h` (1432 LOC) split into `team_types_data.h` (data only) and `team_types_helpers.h` (parsing/classification helpers). Original kept as 14-line back-compat umbrella so existing 35+ includers continue to work. New code can pick a slice. |
| C3 — `app_window.h` aggregator diet | deferred | — | — | Most of the includes left in `app_window.h` are tied to value members (DocumentView/Model, TerminalControl, TeamWorkflowState) or to inherited Delegate base classes (AutomationController::Delegate, EnvironmentService::Delegate, WorkflowDelegate). Forward-decl cleanup is wasted work until Phase D pImpls those members. Folded into Phase D. |
| D1 — `TerminalControl` pImpl | deferred | — | — | ~26 access sites (`terminal_view_.foo` and `readable_terminal_view_.foo`) across 5 files must be converted to `->`. Mechanical but error-prone. Recommended approach: tooling-assisted rewrite (clang-rename or sed pass with explicit field-name regex), one commit, run ctest, revert if anything breaks. |
| D2 — DocumentView/Model pImpl | deferred | — | — | Same shape as D1 but covers 6 members. Do D1 first; if its rewrite recipe holds up, D2 reuses it. |
| D3 — `TeamWorkflowState` pImpl | deferred | — | — | Highest blast radius — `wf_.X` appears in nearly every method of `app_window.cpp` and partials. Easier to do AFTER E1 has split `app_window.cpp` into smaller files (smaller per-file rewrites). |
| D4 — GDI bag pImpl | deferred | — | — | Final piece that lets `app_window.h` drop `<windows.h>`. Requires D1-D3 first; otherwise the header is still chained to other Win32 includes. |
| E1 — Slice `app_window.cpp` | deferred | — | — | Add `app_window_input.cpp`, `app_window_session.cpp`, `app_window_dialogs.cpp` partials with shared `app_window_internal.h`. Existing partials (`_layout`, `_rendering`, `_followup`, `_terminal`, `_restore`) are the model. One slice per commit. |
| E2 — Slice `team_workflow_controller.cpp` | deferred | — | — | `team_workflow_resume.cpp` is the model. Add `_dispatch`, `_validation`, `_persistence`. |

### Build-time observations

- **Pre-Phase-A baseline** (previous full clean build, no /MP no PCH): not captured; was the user's pain point.
- **Phase A (PCH only, /MP enabled)**: full clean ≈ 221s aggregate (console+gui+tests). PCH compilation accounts for ~5s per target.
- **Phase B (OBJECT lib + test split)**: full clean from-scratch is comparable to A because the same TUs still compile (just once, in `team_app_core_obj`, instead of being duplicated into wizard_tests). The win is in **incremental** rebuilds of test edits, where production code is no longer recompiled.
- **MSVC /MP caveat**: occasional `Permission denied` errors on .obj writes when many cl.exe processes contend for the same intermediate file. Self-resolves on retry. If it becomes chronic, drop /MP and rely on Ninja's own job parallelism.
