# macOS Team App Follow-up Handoff

This handoff is for the macOS instance that will continue the Team App port on actual macOS hardware.

## What is already done on Windows

- Shared workflow/controller extraction is live in:
  - `src/team_app/team_workflow_controller.h/.cpp`
  - `src/team_app/team_workflow_state.h`
  - `src/team_app/team_prompt_builder.h/.cpp`
- Shared restore and runtime seams are already in place on the Win32 shell:
  - `src/team_app/runtime_api.h`
  - `src/team_app/runtime_host_win.cpp`
  - `src/team_app/session_restore_service.h/.cpp`
- The mac placeholder shell now consumes a shared preview model instead of inventing its own hardcoded sidebar/session shape:
  - `src/team_app/team_shell_preview.h/.cpp`
  - `src/team_app_mac/agent_process_mac.h/.cpp`
  - `src/team_app_mac/app_window_mac.mm`
- A mac runtime stub now exists so the runtime seam is explicit:
  - `src/team_app_mac/runtime_host_mac.cpp`

## Important constraint

Do not fork workflow logic into AppKit code. The mac shell should render shared state and forward user intents into the shared controller. Any behavior that can live in shared C++ should stay there.

## First thing to do on macOS

1. Configure and build only Team App:

```bash
cmake -S . -B build-mac -G Ninja -DWIZARD_BUILD_TEAM_APP_ONLY=ON
cmake --build build-mac --target wizard_team_app
```

2. Fix any Objective-C++ or framework issues in:
   - `src/team_app_mac/app_window_mac.mm`
   - `src/team_app_mac/AppDelegate.mm`
   - `src/team_app_mac/terminal_view_mac.mm`

3. Verify the current placeholder window launches and renders the shared preview model.

## Main implementation tasks on macOS

1. Replace the stub in `src/team_app_mac/runtime_host_mac.cpp`.
   - Implement `team_app::runtime::Host` for macOS.
   - Back it with a real macOS session/process layer.
   - `createSession`, `restoreSession`, `findSession`, `allSessions`, and `pollOutput` must work.

2. Build the macOS session/process layer.
   - Expand `src/team_app_mac/agent_process_mac.h/.cpp` from preview-only code into a real session manager.
   - Match the Win32 runtime surface, not the Win32 implementation details.
   - Keep JSON/session snapshot semantics aligned with `runtime_api.h`.

3. Bind AppKit to the shared controller.
   - Add `TeamWorkflowState`, `TeamWorkflowController`, and `runtime::Host` ownership to `src/team_app_mac/app_window_mac.mm`.
   - Implement a macOS `WorkflowDelegate`.
   - Map delegate callbacks to AppKit widgets instead of duplicating workflow transitions locally.

4. Remove preview-only behavior once live state is wired.
   - `makeInitialSessionPreview()` should stop being the main data source.
   - The shell should rebuild its visible model from live workflow state using `buildSessionPreview(...)`.

5. Wire restore and automation only after the runtime host works.
   - Reuse `SessionRestoreService` once `restoreSession()` is real.
   - Keep unsupported features explicit until they are implemented.

## Validation checklist on macOS

- Window launches without placeholder-only text that contradicts live state.
- Starting a task routes through shared controller logic, not AppKit-local workflow logic.
- Sidebar/tree, status strip, chat transcript, summary, and terminal pane all reflect shared state.
- Runtime session create/restore errors surface through the runtime API instead of silent no-ops.
- Resume/restore paths do not bypass the shared restore service.

## Suggested order

1. Build and fix compile issues.
2. Replace `runtime_host_mac.cpp` stub.
3. Add a minimal mac session manager in `agent_process_mac.*`.
4. Instantiate shared controller + delegate in `app_window_mac.mm`.
5. Swap the UI from preview snapshots to live state.
6. Validate restore/resume.

## Notes for the Mac instance

- The Windows build/test gate already covers the shared layer. Do not rewrite shared behavior to “make mac easier.”
- If you need new logic for macOS, first ask whether it belongs in shared C++ and only keep AppKit-specific rendering/input in `app_window_mac.mm`.
- Treat `src/team_app_mac/runtime_host_mac.cpp` as the intentional insertion point for the real mac runtime.
