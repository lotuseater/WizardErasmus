# Team App Conformance Plan — `TEAM_APP_MEMO.md`

One section per memo feature. Each section: **state** (already-shipped / partial / missing) → **gap** → **action** (specific files & functions) → **test**.

Acceptance gate: a real Team-App run with Claude launcher where multiple workers each write a different file, Erasmus synthesizes, Fenrus reviews. See §17.

## Shipped status

| F# | Feature | Status |
|----|---------|--------|
| F1–F4, F6, F7, F10, F11 | Already shipped before this plan | ✓ |
| F5  | Plan auto-accept on round 4 | ✓ shipped (`e1ceae4`, re-applied `a1f8cb4` after a parallel refactor revert), unit-tested |
| F8  | Worker subplan auto-accept on round 4 | ✓ shipped (`e1ceae4`) |
| F9  | Worker partial-completion gate | ✓ already conformant — `agent_process.cpp:2061` rejects partial responses when `code != 0` |
| F12 | Wrong-state prevention | ✓ de-facto — Transition-trigger audit + new run-log entry |
| F13 | Claude stuck-nudge selector (managed-state aware) | ✓ shipped (`0cdf583`) + 4 unit tests (`e342267`) |
| F14 | UI thread async routing | ⏳ open — needs `scheduleAsync` plumbing |
| F15 | Role re-injection on restore/compaction | ⏳ open — needs sticky-role design |
| F16 | Run-log convergence (state-audit, soft-nudge, watchdog, plan/worker-plan auto-accept) | ✓ shipped (`1dc78ed`, `e1ceae4`) |
| §17 Hi smoke | ✓ shipped — `TestSimpleHiPromptDoesNotCrash` passes with extensive UI checks (every tab, chat, summary, agent statuses, run-log) |
| §17 MWFW smoke | ⏳ skipped — see "MWFW cascade" below |
| Real-backend HI/MWFW + capacity fallback | ✓ shipped (`26c5d0a`) — `LAUNCHER_FALLBACK_CHAIN`, `--launcher auto`, `_looks_like_capacity_failure` |

Test fixture: `WIZARD_FAKE_FENRUS_PLAN_REVISES` env in `fake_agent.py` (`70aaf28`) drives Fenrus through N plan-review revises so future tests can exercise F5/F8 auto-accept.

## Integration-harness fixes shipped this session

| Commit | What |
|---|---|
| `802a0c6` | `wm_close` + `run_end` now fire from console-runtime shutdown — restored `TestRunLogging` 3/3 |
| `4c8768c` | startup-profile sync 5s→30s + transient handling for target-instance timeouts; missing `team_workflow_controller.h` include in `app_window_workflow_apply.cpp` |
| `d469841` | stale-watchdog disconnect suppressed while `console_profile_sync_pending_` |
| `849fdef` | GUI→child `resume_pending_agents` IPC after a console-routed trust approval |

## MWFW cascade — open items pointing at the next single concrete fix

The fake-backend MWFW smoke walks through these failure layers in order:

1. ✓ Trust prompt fires for the test artifact dir — `approve_trust_if_prompted` handles it.
2. ✓ Post-trust startup-profile push used to time out at 5s → fixed in `4c8768c`.
3. ✓ Stale-watchdog used to flip `console_runtime_connected=false` during the sync → fixed in `d469841`.
4. ✓ GUI→child resume-on-trust IPC used to be missing → wired in `849fdef`.
5. ✓ **Trust-blocked entries were filtered out of `automatic_only` resume drains.** Fixed in `f9fe785`: `ConsoleShell::ensureProjectTrust` now calls `requestResumePendingAgentPrompts("Trust", false)` on a successful trust outcome so manual-only entries (`automatic_retry=false`, the trust-blocked default) actually fire. Erasmus visibly transitions to `paused turn is queued for resume` post-fix.

6. ⏳ **Trust state flickers across console disconnect/reconnect.** After a successful approval the snapshot reverts to `trust_status='prompt_required'` once the console runtime momentarily disconnects and reconnects, so the resume drain triggered by a later trust-approval cycle finds an empty queue (or the queue gets repopulated and never drained again). Fix point: the trust persistence path — `session_restore_service` or whatever rebuilds `wf_->trust_status` on console reconnect should preserve the prior approval rather than reverting to `prompt_required`.

Once layer 6 lands, MWFW's `@unittest.skip` can be removed and the full plan→review→execution chain should drive to completion.

---

## Context

`TEAM_APP_MEMO.md` defines a 16-step flow (§§ F1–F11 below) plus 4 typical failure modes (§§ F12–F15) and a logging requirement (§ F16). Default launcher is Claude (`LaunchPreset::ClaudeCode`, since 2026-04-14). Wrapper passes `--dangerously-skip-permissions` per `project_claude_auto_skip_permissions.md`. Role/system prompt must travel via `--system-prompt` per `feedback_system_prompt_for_protocol.md`. Touch only `src/team_app/*` and its smoke harness.

## Anchor map (cited paths)

| Concern | File | Pin |
|---|---|---|
| Spec | `TEAM_APP_MEMO.md` | — |
| Controller core | `src/team_app/team_workflow_controller.{h,cpp}` | — |
| Phase dispatch | `src/team_app/team_workflow_dispatch.cpp`, `team_workflow_phases.cpp` | — |
| Oversight (soft-nudge + watchdog) | `src/team_app/team_workflow_oversight.cpp` | `kStalledRunRecoveryIdleMs` ~21; soft-nudge ~557–622 |
| Validation (state audit rules) | `src/team_app/team_workflow_validation.cpp` | rule codes ~42; loop ~170–340 |
| Review gates | `src/team_app/team_workflow_review_gates.cpp` | — |
| UI shell | `src/team_app/app_window.cpp` + slices | `appendRunLogEvent` decl `app_window.h:509`, def `app_window.cpp:4726`; `kUiStallThresholdMs=2000` at 4755 |
| Artifact recovery (worker output → done) | `src/team_app/app_window_artifact_recovery.cpp` | gate 169–172; caller `app_window.cpp:5178` |
| Agent process / launcher | `src/team_app/agent_process.cpp` | `discoverClaudeCliPathImpl`; `--system-prompt` builder ~1071–1082; role JSON 2736 / 2772 / 2933 |
| Console exe args | `src/team_app/main_console.cpp`, `console_shell.cpp:470` | `--restore-run`, `--startup-task` only |
| Smoke harness | `src/team_app/test_real_tasks.py:384` | `--launcher {claude_code,codex}` |

Memory-store entries (resolve via `mcp__wizard__recall_memories` at impl time): `feedback_use_automation_layer`, `feedback_use_beacon_for_automation`, `feedback_worker_stall_pattern`, `feedback_use_terminal_text_not_screenshots`, `feedback_dont_declare_broken_test_production_path`, `feedback_no_caveats_actually_test`, `feedback_ctest_serial`.

---

## F1 — User selects launcher params (memo flow §1)

- **State**: shipped. GUI dropdown + `LaunchPreset::ClaudeCode` default; `WIZARD_CLAUDE_CLI` env override.
- **Gap**: none.
- **Action**: none.
- **Test**: covered by existing `test_team_app.py` launch-preset cases.

## F2 — User enters task in common chat (memo flow §2)

- **State**: shipped. `--startup-task` + GUI common-chat input.
- **Gap**: none.
- **Action**: none.
- **Test**: existing.

## F3 — Erasmus initial plan with 1–7 workers, count adjustable (memo flow §3)

- **State**: shipped. Worker count is a controller parameter; Erasmus may change it on follow-up.
- **Gap**: none.
- **Action**: none.
- **Test**: existing.

## F4 — Fenrus reviews plan (memo flow §4)

- **State**: shipped via `team_workflow_review_gates.cpp`.
- **Gap**: none functional; covered by F12 invariants below.
- **Action**: none here.

## F5 — Plan/review iterates ≤ 3 rounds, 4th auto-accepted (memo flow §5, §10)

- **State**: partial. Round counting exists; need to confirm auto-accept fires on the 4th plan, not the 3rd.
- **Gap**: confirm exact off-by-one; confirm a single counter is shared with worker-plan iterations §10.
- **Action**: read counter logic in `team_workflow_review_gates.cpp`; if needed, add `kMaxPlanRounds=3` (auto-accept on round 4) constant in `team_workflow_controller.h`. Emit `appendRunLogEvent("plan_auto_accepted", "<round> <reason>")` when auto-accept fires.
- **Test**: `test_team_app.py::test_plan_auto_accepts_on_round_4` — three explicit revise → fourth round accepted without Fenrus turn.

## F6 — Workers plan subtasks (memo flow §6, §7)

- **State**: shipped.
- **Gap**: none.
- **Action**: none.
- **Test**: existing.

## F7 — Erasmus comments worker plans (memo flow §8)

- **State**: shipped.
- **Gap**: none.
- **Action**: none.
- **Test**: existing.

## F8 — Fenrus reviews worker plans (memo flow §9)

- **State**: shipped.
- **Gap**: same auto-accept counter as F5.
- **Action**: shared with F5.
- **Test**: `test_worker_plan_auto_accepts_on_round_4`.

## F9 — Workers implement subtasks (memo flow §11, §13)

- **State**: shipped.
- **Gap**: partial-completion path can mark a worker `done` on stream-json crash before exit code arrives.
- **Action**: ensure worker-completion gate requires `exit_code == 0` AND artifact present. Verify `app_window_artifact_recovery.cpp:169–172` gate composition with the stream-json completion path. Add `state_invariant_blocked` log on the bad transition (covered by F12).
- **Test**: `test_team_app.py::test_partial_completion_does_not_mark_done_on_crash` (kill worker mid-stream and assert no `done`).

## F10 — Erasmus supervises (stop / restart / change model / change effort / change mode / call commands) (memo flow §12)

- **State**: shipped (`AutomationController` exposes these).
- **Gap**: ensure each supervisory call emits a run-log event (covered by F16).
- **Action**: see F16.
- **Test**: see F16.

## F11 — Erasmus synthesizes; Fenrus reviews result; follow-up loops the flow (memo flow §14, §15, §16)

- **State**: shipped end-to-end (synthesis prompt → review prompt → followup gate).
- **Gap**: ensure the follow-up entry path resets per-iteration state (worker count, contexts) and re-asserts roles (covered by F15).
- **Action**: in `app_window_followup.cpp`, on followup entry call `AgentProcess::reinjectRoleSystemPrompt()` for every retained agent (added in F15) and `appendRunLogEvent("followup_started", "<reason>")`.
- **Test**: `test_followup_resets_state_and_reasserts_roles`.

---

## F12 — Memo problem (1) "wrong agent state": prevent at runtime

- **State**: detect-and-repair only. State-audit rules (`SA-STATUS-001`, `SA-REVIEW-001/002`, `SA-RESTORE-001`, `SA-COMPLETION-001`) run inside `validateTeamWorkflowState(...)` from restore + diagnostic paths.
- **Gap**: no transition-time enforcement; bad transitions land first, are repaired second.
- **Action**:
  - Add `assertVisibleStatusInvariant(agent_id)` next to `stateAuditRuleCode` in `team_workflow_validation.cpp:~42`, factored from the inspection loop body 170–176.
  - Call from every transition mutating `agent_visible_status` in `team_workflow_dispatch.cpp` and `team_workflow_phases.cpp`. On violation: refuse → existing repair → escalate to Erasmus → `appendRunLogEvent("state_invariant_blocked", "<agent_id> <rule>")`.
  - Add SA-REVIEW-002 pre-check before `team_workflow_review_gates.cpp` opens a review turn.
- **Test**: `TestStateInvariantsPrevent` in `test_team_app.py`, parametrized per rule, asserting refused-transition behavior; unit test that each public dispatch entry calls the assertion.

## F13 — Memo problem (2) "stuck / auto-recover": Claude-launcher coverage

- **State**: shipped for Codex (soft-nudger + 120s watchdog + artifact recovery, all launcher-agnostic at the gate). For Claude, bare `"go on"` doesn't satisfy plan-mode menus and clarifying questions.
- **Gap**: controller-side stuck-nudge has no Claude-specific selector.
- **Action**:
  - New TU `src/team_app/team_workflow_claude_stuck.cpp` (header in `team_workflow_controller_internal.h`) exporting `chooseClaudeStuckNudge(snapshot)` returning one of `"go on"` | `"<accept default>"` | `"think on your own what is best in longer perspective and proceed"`. Selection by fingerprint over the last buffer slice via `automation_controller`'s buffer read — not OCR (per `feedback_use_automation_layer.md`, `feedback_use_terminal_text_not_screenshots.md`).
  - In `team_workflow_oversight.cpp:~557` `soft_nudge_due` block: branch on launcher; for Claude use the new selector; else keep `"go on"`.
  - Per `feedback_worker_stall_pattern.md`: STOP a worker after 3 stuck cycles, restart with single-item scope. Wire that flow through F12 invariant + F16 logging.
  - Confirm `recoverCompletedOperationalWorkersFromArtifacts` activates for Claude workers (gate is launcher-agnostic).
- **Test**:
  - `test_artifact_recovery_works_for_claude_worker` in `test_team_app.py`.
  - `test_claude_stuck_nudge_prefers_accept_default_on_menu_fingerprint`.
  - `test_worker_stopped_and_restarted_after_3_stuck_cycles`.

## F14 — Memo problem (3) "UI always responsive"

- **State**: partial. `appendRunLogEvent("ui_stall", ...)` already fires above 2000 ms; file-IPC automation client decouples UI thread from work.
- **Gap**: a few sync paths in `app_window_lifecycle.cpp`, `app_window_restore.cpp`, `app_window_session.cpp` can still block UI ≥ 2 s on slow disk or large `active_instances.json`.
- **Action**: route `managed_terminal_registry` reads, recent-session list rebuilds, and `active_instances.json` parses through `automation_controller_->scheduleAsync(...)` (per `feedback_use_beacon_for_automation.md`). Confirm `recoverCompletedOperationalWorkersFromArtifacts` runs only on the timer tick (debouncer `WIZARD_TEAM_APP_ARTIFACT_RECOVERY_POLL_MS` ~136–141), never in input handlers.
- **Test**: `test_ui_remains_responsive_during_3_worker_launch` asserting **no** `ui_stall` event during a scripted 3-worker launch.

## F15 — Memo problem (4) "role/permission persistence"

- **State**: partial. `--system-prompt` injection works at first launch (`agent_process.cpp:944–953, 1071–1082`); role string round-trips via JSON (2736 / 2772 / 2933), but the **rendered prompt** is rebuilt from scratch and may diverge after restore / compaction / wrapper restart.
- **Gap**: no re-injection point on those three boundaries; rendered body not persisted.
- **Action**:
  - Add `AgentProcess::reinjectRoleSystemPrompt()` that re-runs the launch-time builder.
  - Call from `session_restore_service.cpp` (post-restore) and from the post-compaction codepath in `app_window_followup.cpp` (search `compact`).
  - Persist the rendered system-prompt body into `session_restore.json` (schema bump in `session_restore_service.h:21+`) so a wrapper restart restores byte-identical args.
- **Test**: `tests/unit/session_restore_service_test.cpp` round-trip (dump → restore → assert `--system-prompt` equality); `test_team_app.py::test_role_reasserted_after_compaction`, `::test_role_persisted_through_wrapper_restart`.

## F16 — Run-log convergence (memo: "a note in run log with problem description should be saved")

- **State**: partial. `appendRunLogEvent` already fires for `task_started`, `ui_stall`, `console_task_buffered`, `instance_close_requested`, `artifact_worker_recovered`, `self_rebuild`, `rebuild_all_instances`, `startup_task_queued`, `buffered_console_task_queued`.
- **Gap** (4 missing kinds):
  1. Soft-nudge events (`team_workflow_oversight.cpp:557–622`).
  2. State-audit findings (`team_workflow_validation.cpp:170–340` — currently writes `state_audit_issues.md` only).
  3. Stalled-run watchdog firing (`kStalledRunRecoveryIdleMs`).
  4. F13 Claude permission/menu auto-answer.
- **Action**: add `WorkflowDelegate::onSupervisoryEvent(kind, detail)` mirroring callbacks in `team_workflow_delegate.h`; UI shell forwards to `appendRunLogEvent`. Wire from each of the 4 sites above.
- **Test**: `test_team_app.py::TestRunLog` (or new) — one assertion per kind after a scripted scenario.

---

## §17 — Acceptance: end-to-end smoke (multi-worker, Claude launcher)

**Build**: `cmake --preset default && cmake --build build`. Exe: `build/wizard_team_app.exe` (per `src/team_app/README.md:44`).

**Driver**: `src/team_app/test_real_tasks.py --launcher claude_code` (existing argparse at line 384). Don't add an exe-level `--launcher` flag.

**Env**:
```
WIZARD_TEAM_APP_MANAGED=1
WIZARD_TEAM_APP_ARTIFACT_DIR=%TEMP%\team_app_smoke_<rand>
WIZARD_TEAM_APP_ARTIFACT_RECOVERY_POLL_MS=5000
```

**Task prompt** (verifiable, non-gameable):

> Three workers. Each writes `worker_<N>_output.txt` (N is 1-based) into `<artifact_dir>` containing exactly one line: `Worker <N> completed at <ISO-8601 UTC timestamp>`. Erasmus synthesizes `team_summary.txt` listing each filename and its SHA-256 hex digest, one per line. Fenrus reviews and writes `fenrus_review.json` with `{"verdict":"approve|revise","notes":"…"}`.

**Pass criteria** (all must hold):

1. `worker_{1,2,3}_output.txt` exist with the exact one-line shape.
2. `team_summary.txt` SHA-256 lines match `Get-FileHash -Algorithm SHA256` on the worker files.
3. `fenrus_review.json` parses; `verdict ∈ {approve, revise}`.
4. Run-log contains in order: `task_started` → 3× worker-completion events → `synthesis_started` → `review_started` → `task_completed`.
5. All worker exit codes are 0 (gates partial-completion; check structured field, **not** `find("fail")`).

**Forced-fault sub-tests** (one per memo problem):

| # | Memo problem | Inject | Expect |
|---|---|---|---|
| 1 | wrong state (F12) | `Stop-Process` one worker mid-execution | F12 invariant blocks surviving lanes from `done`; controller restarts; run-log: `state_invariant_blocked` |
| 2 | stuck (F13) | drive a Claude worker into a plan-mode menu (test-only env override) | F13 stuck-nudge fires; run-log: chosen `claude_stuck_nudge_*` kind |
| 3 | UI unresponsive (F14) | spam `appendRunLogEvent` + resize console mid-run | zero `ui_stall` events |
| 4 | role amnesia (F15) | send a restore message mid-run | post-restore agent args still include original `--system-prompt`; F15 tests pass |

**Run-the-canonical-user-command-first** (per `feedback_dont_declare_broken_test_production_path.md`): before declaring failure, run the user's exact recipe (no test-only flags) and confirm reproduction. Verify text via UIA / `dab_ocr` per `feedback_use_terminal_text_not_screenshots.md`, not screenshots.

**Artifact capture on failure** (single zip): `<artifact_dir>/session_restore.json`, `run.log`, `automation.jsonl`, `state_audit_issues.md`, per-agent transcripts.

---

## Verification commands

| Layer | Command |
|---|---|
| C++ build | `cmake --preset default && cmake --build build` |
| C++ unit | `ctest --output-on-failure -j 1` (serial per `feedback_ctest_serial.md`) |
| Python | `pytest src/team_app/test_team_app.py -k "invariant or run_log or claude_stuck or role_reasserted or ui_responsive or auto_accepts" -v` |
| E2E smoke | `pytest src/team_app/test_real_tasks.py --launcher claude_code -k multi_worker_file_write -v` (with §17 env) |
| Pre-commit | `mcp__wizard__analyze_git_diff` |

## What we DELIBERATELY don't touch

- 120 s stalled-run watchdog body — only its run-log seam (F16).
- `recoverCompletedOperationalWorkersFromArtifacts` body — only callers + Claude-worker test (F13).
- `automation_controller` core — only consume `scheduleAsync` (F14).
- Coordinate-click anything; hooks that mutate live sessions.
- Wrapper-side loop logic — out of scope, owned elsewhere.

## Risks / open items (non-blocking)

- F5 / F8 round-counter off-by-one needs a code read before patching; if already correct, action collapses to just the `plan_auto_accepted` log line.
- F12 ordering = "block then auto-resolve in one transaction" (chosen reading of memo prevent → auto-resolve). Existing repair path stays the resolver; only the entry point changes.
- F13 default for unrecognized stuck patterns is `"think on your own what is best in longer perspective and proceed"`.
- §17 driver is `test_real_tasks.py` because the exe has no `--launcher` flag (launcher = GUI/preset + `WIZARD_CLAUDE_CLI`).
