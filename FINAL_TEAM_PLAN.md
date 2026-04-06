# Final Team Plan

Date: 2026-04-02
Scope: highest-value Team App improvements justified by `build/src/team_app/docs` and the current codebase.

## What landed

### 1. Harden the Team App mixed-language helper boundary

Delivered:
- Replaced the scanner helper launch path with a direct `CreateProcessW` execution path instead of shelling through `cmd.exe` and `<` redirection.
- Split helper stdout and stderr in `CommandResult` / `PythonResult`, added `timed_out`, and preserved a bounded command preview for diagnostics.
- Added explicit working-directory support for Python helpers so the scanner no longer depends on the inherited process CWD.

Why this was first:
- The docs identified `project_scanner.py` as the only live Team App C++ to Python helper boundary.
- That path previously relied on a relative script path, merged stderr into JSON stdout, and failed silently.

Primary files:
- `src/team_app/agent_process.h`
- `src/team_app/agent_process.cpp`
- `src/team_app/app_window.cpp`

### 2. Make project scanning deterministic and observable

Delivered:
- `project_scanner.py` now returns a stable envelope: `{"version":1,"ok":bool,"data":...,"error":...}`.
- Scanner failures are surfaced in Team App instead of being dropped silently.
- Added snapshot state for `project_scan_status`, `project_scan_error`, and `project_summary`.
- Improved repo-root detection so scanner and MCP setup can resolve repo-relative assets even when Team App is launched from outside the repo root.
- Forced the scanner CLI onto the lightweight no-embedding path to avoid one-shot model startup stalls.

Why this matters:
- The docs called out the scanner boundary as fragile, shell-mediated, and failure-silent.
- The non-repo-CWD launch case was a concrete regression risk.

Primary files:
- `src/team_app/project_scanner.py`
- `src/team_app/app_window.h`
- `src/team_app/app_window.cpp`

### 3. Fix reused Codex session handoff

Delivered:
- When Team App reuses an existing Codex session, it now refreshes the stored `LaunchProfile` before the next child run.
- This makes per-agent override changes apply on the next turn instead of only after session respawn.

Why this matters:
- The docs identified launch-profile reuse as a real execution-correctness bug on the active Codex path.

Primary files:
- `src/team_app/agent_process.h`
- `src/team_app/agent_process.cpp`
- `src/team_app/app_window.cpp`

### 4. Tighten Codex MCP preflight

Delivered:
- Switched MCP maintenance calls to direct argv-based launches instead of shell strings.
- Parsed `codex mcp get wizard-codex --json` structurally instead of using substring heuristics.
- Made failed repair steps observable by treating `mcp remove` failure as a real error path.

Why this matters:
- The docs called out coarse MCP setup status and ignored subprocess results as a boundary weakness.

Primary files:
- `src/team_app/app_window.cpp`

## Verification

### Required native verification

Attempted:
- `cmake --build build`

Blocked by environment:
- `build/src/team_app/wizard_team_app.exe` was locked by live `wizard_team_app.exe` processes, so the link step failed with `LNK1168`.

Completed in a clean verification tree:
- `cmake -S . -B build_verify_msvc -G Ninja -DCMAKE_BUILD_TYPE=Debug -DCMAKE_TOOLCHAIN_FILE=C:/Users/Oleh/Documents/GitHub/vcpkg/scripts/buildsystems/vcpkg.cmake -DVCPKG_TARGET_TRIPLET=x64-windows -DCMAKE_C_COMPILER=cl -DCMAKE_CXX_COMPILER=cl`
- `cmake --build build_verify_msvc`
- `ctest --test-dir build_verify_msvc --output-on-failure`

Result:
- native suite passed: 149 / 149 tests

### New Team App regressions run directly

Executed against `build_verify_msvc/src/team_app/wizard_team_app.exe`:
- `TestProjectScannerBoundary.test_project_scanner_works_when_app_launches_outside_repo_root`
- `TestCodexLaunchProfileRefresh.test_reused_codex_session_uses_updated_launch_profile_on_next_turn`

Result:
- both passed

Primary test file:
- `src/team_app/test_team_app.py`

## Highest-value next steps

1. Seal the remaining DAB/governor bypasses outside Team App.
   - Route `InstanceManager::typeIntoTerminal(...)` through a governor-visible execution path.
   - Normalize `dab.py` and `DabSubprocess::runDab(...)` onto one strict success/error envelope.

2. Surface helper and MCP diagnostics more directly in the UI.
   - Add last failing command / stderr / timeout detail to the snapshot and operator-visible status surfaces.

3. Continue extracting runtime services out of `AppWindow`.
   - The UI shell still owns too much orchestration, trust, MCP, and recovery policy.
   - That refactor should happen after the execution boundary is fully sealed, not before.

## Non-goals for this pass

- Broad Win32 shell refactors
- Visual redesign work
- Rewriting the DAB/governor architecture without a narrowly scoped ingress plan

