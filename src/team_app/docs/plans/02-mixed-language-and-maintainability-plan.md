# Mixed-Language Boundary And AppWindow Maintainability Plan

Date: 2026-04-02

Scope: staged refactor plan for the Team App C++/Python subprocess boundary and `AppWindow` maintainability debt. This is a docs-only plan; no code changes are included here.

Related findings:

- `src/team_app/docs/research/02-mixed-language-and-maintainability-findings.md`

## Goals

- Make the C++/Python subprocess seam deterministic, typed, and diagnosable.
- Reduce `AppWindow` from a workflow-and-infrastructure owner to a UI shell and presentation coordinator.
- Preserve current Team App behavior while refactoring in small, testable slices.

## Non-Goals

- No redesign of the visible UI in this phase.
- No expansion of agent features beyond what is needed to stabilize boundaries and maintainability.
- No broad repository architecture rewrite outside `src/team_app`.

## Stage 1. Harden The Python Boundary

Target outcome:

- The `project_scanner.py` path becomes a typed transport instead of a shell-string convention.

Changes:

- Introduce a dedicated C++ bridge helper, for example `python_bridge.h/.cpp`, to own Python subprocess launch, stdin/stdout pipes, timeout handling, and JSON decoding.
- Replace shell redirection with direct stdin piping. The Python process should receive JSON over stdin without depending on `cmd.exe /d /c`.
- Split stdout and stderr handling so only stdout is treated as protocol output.
- Define one response envelope for Team App Python helpers:
  - `version`
  - `ok`
  - `data`
  - `error`
  - `warnings`
- Wrap `project_scanner.py` entry-point execution in a top-level exception boundary that always returns valid JSON, even on failure.

Acceptance criteria:

- A successful scan returns a well-formed JSON envelope with `ok: true` and typed `data`.
- A Python exception returns a well-formed JSON envelope with `ok: false` and a readable `error`.
- Stderr noise does not corrupt JSON parsing in C++.
- Timeout, missing script, and invalid JSON are distinguishable in logs and caller behavior.

## Stage 2. Isolate Project Scan And Background Task Handling

Target outcome:

- `AppWindow` no longer owns detached Python scan orchestration directly.

Changes:

- Extract project scanning into a service such as `ProjectScanService`.
- Replace the detached lambda in `onGoClicked` with a small task object or background worker that posts a typed result back to the window.
- Log scan success and failure through one result path instead of silently returning on every error branch.
- Keep the UI behavior the same: Team creation still starts quickly and still updates the project summary asynchronously.

Acceptance criteria:

- The scan result path is owned by one service and one message contract.
- Shutdown does not depend on detached thread lifetime.
- Scan failures become visible in logs and can be surfaced in the status bar or summary view.

## Stage 3. Split Automation IPC Out Of AppWindow

Target outcome:

- The file-based automation API becomes a separate boundary with handler-level ownership.

Changes:

- Extract automation file polling, request parsing, deduplication, and response writing into an `AutomationController` or similarly named component.
- Replace the large `if/else if` command chain with a command registry keyed by command name.
- Add per-command request validation before the command touches UI state.
- Keep `AppWindow` responsible only for operations that truly require direct access to controls or view state.

Acceptance criteria:

- New automation commands can be added without editing one giant dispatcher.
- Invalid requests return structured errors consistently.
- The automation boundary can be tested with command/response fixtures without driving the full workflow stack.

## Stage 4. Split Workflow And Prompt Policy From The UI Shell

Target outcome:

- Leader/worker orchestration stops living inside the Win32 window class.

Changes:

- Extract workflow state and transitions into a `TeamWorkflowController`.
- Move leader and worker prompt templates into dedicated prompt builder code or external prompt resources.
- Move supervisor review and redirect logic behind explicit workflow methods instead of embedding them in general-purpose UI code.
- Keep `AppWindow` responsible for rendering workflow state and forwarding user actions.

Acceptance criteria:

- Prompt construction can be tested without HWND dependencies.
- Workflow state transitions are visible as explicit controller operations.
- `AppWindow` becomes thinner and easier to reason about during UI changes.

## Stage 5. Move Environment Bootstrap And Trust Flow Into Services

Target outcome:

- Codex/MCP setup and project trust checks are no longer mixed into the main window.

Changes:

- Extract `ensureCodexEnvironment`, `ensureCodexMcpServer`, `ensureProjectTrust`, and related repo-root/bootstrap helpers into separate services.
- Keep service outputs small and typed so the window can present status without owning bootstrap details.
- Consolidate run-log emission points so service outcomes are observable without scattering status logic across the window implementation.

Acceptance criteria:

- Environment repair logic can evolve without increasing `AppWindow` size.
- Trust-state changes and MCP repair paths are testable without UI orchestration side effects.

## Recommended Order

1. Stage 1, because it stabilizes the highest-risk mixed-language seam.
2. Stage 2, because project scanning already has a clear service boundary.
3. Stage 3, because automation IPC is currently the most obvious extractable `AppWindow` subsystem.
4. Stage 4, because workflow extraction is easier once scan and automation are out.
5. Stage 5, because environment/bootstrap services become cleaner after the workflow shell is thinner.

## Verification Plan

- Add unit coverage for Python bridge response parsing, timeout handling, stderr separation, and invalid JSON.
- Add a focused Team App automation test that exercises `create_team`, `snapshot`, and one or two UI commands through the extracted automation boundary.
- Add regression checks for project-scan success and failure reporting.
- Track `app_window.cpp` size reduction after each stage to ensure the refactor is actually shrinking the God object.

## Sequencing Notes

- Stages 1 and 2 should not change visible UX; they are boundary-hardening and ownership moves.
- Stage 3 can preserve the current command set exactly while changing only internal routing.
- Stage 4 is the first stage likely to affect execution semantics, so it should follow the earlier safety and observability improvements.
- Stage 5 should be done after the workflow split so service ownership lines stay clean.
