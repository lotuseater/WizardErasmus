# PowerShell and WizardErasmus Integration Opportunities

Date: 2026-04-29

## Scope

This note records the current integration surface between the local PowerShell fork and WizardErasmus, then turns the seven observed opportunities into an implementation order.

## Sources Inspected

- `PowerShell/src/Modules/Shared/Microsoft.PowerShell.Wizard/*`
- `PowerShell/src/Microsoft.PowerShell.ConsoleHost/host/msh/WizardControlServer*.cs`
- `PowerShell/tools/wizard/clients/python/wizard_pwsh_client.py`
- `Wizard_Erasmus/ai_wrappers/idle_watch_loop.py`
- `Wizard_Erasmus/ai_wrappers/wizard_pwsh_layered.py`
- `Wizard_Erasmus/ai_wrappers/_dab_bridge.py`
- `Wizard_Erasmus/scripts/session_handoff.py`
- `Wizard_Erasmus/src/team_app/*managed_terminal*`

## Current State

The PowerShell fork already exposes an agent-oriented module with bounded command execution, repo search, repo build/test routing, control-pipe session discovery, loop wake signals, managed terminal launch, hook-host calls, and lock files.

WizardErasmus already benefits from this in two important places:

- `codex loop` and `codex loop resume` can launch controlled sessions through `Start-WizardManagedTerminal`.
- The loop driver layers PowerShell `read`/`write` over DAB so it can observe and type into the right terminal tab without focus theft.

The remaining gap is that several pieces are still generic or text-heuristic driven. PowerShell can become the structured, low-noise runtime substrate for WizardErasmus if we tighten repo adapters, session discovery, terminal semantics, signal publishing, hook warmup, and maintenance cmdlets.

## 2026-04-30 Managed Terminal Update

The managed-terminal launch path is now the expected default for Team App and
loop workers. `WIZARD_USE_MANAGED_TERMINAL_CMDLET` is default-on; setting it to
`0` is only a kill switch for debugging the legacy in-process spawn path.

Implemented and verified:

- `Start-WizardManagedTerminal` assigns stable hash-derived automatic Windows
  Terminal tab colors with a much larger color space than the original fixed
  palette, and reports `WtTabColor`.
- Spawned shells receive an isolated `PSModuleAnalysisCachePath` unless the
  caller explicitly supplies one.
- WizardErasmus preserves this metadata in launcher sidecars, team-app managed
  terminal snapshots, prompt lines, and UI hints.
- The loop driver now lets an empty visible Codex prompt override recent
  PowerShell control-pipe freshness, preventing controller-side status reads
  from suppressing a required continuation nudge.
- The Team App test launcher skips stale PowerShell publishes that do not carry
  the required managed-terminal markers, while explicit `WIZARD_PWSH_EXE`
  continues to win.
- Real Codex canaries passed for both a simple byte-exact file task and the
  five-worker story/dialog task using auto-selected custom Release PowerShell.
- After replacing the fixed tab-color palette with hash-derived colors, the
  updated module was copied into both Debug and Release `PSHOME` module
  directories. A Release-module self-check produced `#1F1FDB`, outside the old
  palette, and the real Codex simple-file canary passed again.

## Findings

1. `Invoke-RepoBuild` and `Invoke-RepoTest` are useful but generic. WizardErasmus needs a repo-specific route that knows CMake presets, CTest, focused pytest, and live loop canaries.
2. `Get-WizardSessions` scans many stale session records. On this machine there were over a thousand session JSON files and only dozens of live sessions, so stale pruning and newest-first filtering matter.
3. `Find-Code` wraps ripgrep well, but the cap is effectively per file and repo-generated JSON can still flood output. It needs a true global cap and stronger default ignores.
4. `read.structured` is the right direction. It should surface semantic terminal state, especially Codex resume picker, plan mode, permission prompt, idle prompt, and process-exited states.
5. WizardErasmus should prefer structured PowerShell terminal state before falling back to text heuristics and OCR.
6. The signal bus is present but underused. Loop lifecycle events should be emitted for attach, picker hold, nudge, suppression, delivery fallback, and process exit.
7. Repeated operational tasks should become cmdlets: stale session cleanup, loop session listing, guarded exited-loop tab cleanup, and Release rebuild/smoke repair.

## Implementation Order

1. Write this note so the intent survives the implementation.
2. Improve PowerShell repo/search/session primitives, because everything else depends on fast and bounded discovery.
3. Extend PowerShell structured terminal semantics.
4. Teach WizardErasmus to consume structured state and publish richer loop signals.
5. Add operational cmdlets for maintenance and rollout.
6. Run focused Pester and Python tests.
7. Rebuild PowerShell Release and verify the system-wide shim.

## Acceptance Criteria

- PowerShell focused Pester tests cover the new repo adapter, session cleanup, search cap, structured terminal semantics, and operational cmdlets.
- WizardErasmus loop tests cover structured-state preference and new loop signal events.
- `wizard-pwsh.cmd` still launches the Release build and loads `Microsoft.PowerShell.Wizard`.
- Unrelated dirty worktree files remain unstaged.
