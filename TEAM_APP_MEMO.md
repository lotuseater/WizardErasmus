==☀️Team App🔮==
Team of agents solves tasks
Participants:
1. Agents:
   + wizard Erasmus -- planning, supervising, synthesing, follow-ups.
   + magic rat Fenrus -- reviewing, follow-ups.
   + workers -- planning subtasks, implementing subtasks.

  2. User - prompts, follow-ups, supervising.

==The flow ==
🌈🍀
1. User gives selects params - launcher (AI on which agents are based), Fenrus launcher.
2. User gives a task in common chat.
3. Erasmus does initial planning. How to do the task, how to subdivide it, how many workers needed - from 1 to 7 workers, Erasmus may the number change on follow-ups or observations if needed.
4. Fenrus reviews the plan, make suggestions to Erasmus or tells to proceed with the plan.
5. Planning and reviewing may repeat 3 times. 4-th version of plan is accepted automatically.
6. Subtasks are given to workers.
7. Workers plan subtasks implementing.
8. Erasmus may comment the plans.
9. Fenrus reviews the plans.
10.  Planning and reviewing may repeat 3 times. 4-th version of plan is accepted automatically.
11. Workers implement the tasks.
12. Erasmus supervises - may give comments, suggest corrections or other approach. May stop, restart workers, change their params - model, level of effort, mode (planning, working), call any commands of agents.
13. Subtasks finished
14. Erasmus synthesises the result.
15. Fenrus reviews the result.
16. Fenrus or user may give a follow-up - in that case the whole flow starts again from point one. Worker coun t may change, their context cleared or compacted.
User may write a comment in common chart or in specific agent's terminal at any time. And also call a command in terminal, same way as Erasmus. So user also supervises planning and working as Erasmus does and may give follow-ups as Fenrus does. But such actions from user should be minimizes - actions, pro-activity from Erasmus and Fenrus are prefered. User shouldn't need to type "go on" or give permissions or point on obvios mistake or ignorance - that all Erasmus or Fenrus should do.

==Typical problems==
1. Wrong states of agents: a) waiting or paused while should be  working, reviewing, planning, supervising, synthesing; b) working while should be reviewing, planning or supervising or synthesing.
2. Stuck - a) doing nothing although  state indicates activity b) asking question or permission - should be answered by system automatically or by supervisor (Fenrus and Erasmus also supervise each other.
    3.  UI unresponsive. UI should be always responsive to the user. It is just the shell around real team app core.
    4. Agents forget about their roles or known tools, information, permissions.
Agents have the whole access to inner processes of each as in powershell terminals of Claude or Codex sessions and can fully control each other states and actions.
Also agents have access to DAB, visual automation utility and gui app harness and can click buttons and take screen captures, call and fully control apps on their own.

Problems often happen on session  restore, but in usual flow too.
It is preferred 1. to avoid such situations at all by correct app logic, 2. still in case they happen the app should resolve them automatically. 3. In case system can't resolve it, supervisors should note and resolve.

Recent real-launch verification lanes:
1. Simple "Hi" smoke through the real Codex launcher. Verified passing on 2026-05-06, including a rerun after hardening the trust-approval startup wait in the real-launch harness:
   `src/team_app/test_team_app_real_launchers_impl.py::TestRealLaunchers::test_real_codex_hi`
2. Simple byte-exact file creation through the real launcher. Verified passing on 2026-05-06, including the paired rerun with the "Hi" canary after the trust-approval startup wait hardening:
   `src/team_app/test_team_app_real_launchers_impl.py::TestRealLaunchers::test_real_codex_simple_file_task`
3. Five-worker timer/file task, with each worker writing unique timed lines to its own file, plus GUI checkpoint screenshots and restore/follow-up validation. Verified passing on 2026-05-06, including a rerun after the hidden-console executable fallback fix:
   `src/team_app/test_team_app_real_launchers_impl.py::TestRealLaunchers::test_real_codex_visual_full_team_workflow_and_restore`
4. Five-worker story/dialog line writing through the real launcher. Verified passing on 2026-05-06 with a random topic per run and no predefined dialog phrases: each worker writes three original role-prefixed lines into fixed turn positions, producing a fresh 15-line dialog. Use this less often because it spends more tokens than the timer/file workflow. Completed story files are preserved under `.codex-test-temp/team_app_story_dialogs` with unique timestamp/prefix/topic names; the latest verified sample was `20260506_193026__auto_real_codex_story_dialog_26056_cd9a870b_clockwork_market_doorway_story_dialog.txt`.
   `src/team_app/test_team_app_real_launchers_impl.py::TestRealLaunchers::test_real_codex_full_story_dialog_by_all_workers`

Focused wrapper responsiveness lanes verified passing on 2026-05-06:
0. Console-wrapper timed-out `create_team` dispatch is treated as an unknown/deferred outcome instead of reconnecting and re-dispatching the same prompt:
   `src/team_app/test_team_app_console.py::TestGuiConsoleWrapper::test_gui_create_team_timeout_is_deferred_not_retried`
0a. Console-wrapper proxy commands keep using high monotonic sequence numbers after the hidden console response log compacts old high responses. This protects live Summary/snapshot/follow-up proxy calls from being rejected as `stale_seq_without_response`:
   `src/team_app/test_team_app_console.py::TestGuiConsoleWrapper::test_gui_proxy_sequence_survives_hidden_console_response_compaction`
1. Visible wrapper Terminal tab during an active fake full-team run. Covers Go click dispatch to the hidden runtime, terminal tab opening, repeated wrapper snapshots, nonblank terminal text, and select-agent commands staying responsive:
   `src/team_app/test_team_app_automation.py::TestVisibleWrapperDragResponsiveness::test_terminal_tab_during_active_team_run_keeps_wrapper_snapshots_responsive`
2. Visible wrapper Summary tab during an active fake full-team run. Covers opening Summary while the hidden runtime is busy, `get_control_text("summary")` returning from cached/local UI state, and wrapper snapshots staying responsive:
   `src/team_app/test_team_app_automation.py::TestVisibleWrapperDragResponsiveness::test_summary_tab_during_active_team_run_stays_responsive`
3. Visible wrapper title-bar drag during an active fake full-team run. Covers the same UI Go-click dispatch path, trust approval path, and follow-up snapshots/window responsiveness while the wrapper is visible:
   `src/team_app/test_team_app_automation.py::TestVisibleWrapperDragResponsiveness::test_title_bar_drag_during_active_task_keeps_window_responsive`
4. Visible wrapper latest-session restore responsiveness and failure propagation. Covers successful restore via the hidden runtime without UI stall rows, and verifies wrapper automation reports hidden-runtime restore errors instead of returning early success:
   `src/team_app/test_team_app_automation.py::TestVisibleWrapperDragResponsiveness::test_restore_latest_session_uses_index_quickly`
   `src/team_app/test_team_app_automation.py::TestVisibleWrapperDragResponsiveness::test_restore_latest_session_reports_hidden_runtime_failure_in_wrapper_mode`
5. Managed-terminal DAB follow-up delivery. Covers the fallback console path accepting a successfully submitted prompt even when the submitted line remains visible in scrollback above `Working...`, preventing duplicate fallback injection and false no-reaction reports:
   `ai_wrappers/test_dab_bridge.py::test_build_dab_injector_accepts_submitted_console_input_left_in_scrollback`
6. Recent restore list stale-process state. Covers `recent_sessions.json` rows that still say `shutdown_state:"running"` after their `session_pid` has exited, so restore UI entries are reclassified as `abrupt` instead of looking live:
   `tests/unit/session_restore_service_test.cpp::SessionRestoreServiceTest.RefreshRecentRestoreEntriesReclassifiesStaleRunningIndexEntryAsAbrupt`
7. Real launcher hidden-console availability. If `wizard_team_app_console.exe` is missing, the GUI wrapper must fail clearly rather than falling back to `wizard_team_app.exe` and recursively spawning wrapper windows. The real `"Hi"` and simple file canaries were rerun after rebuilding both app binaries:
   `src/team_app/test_team_app_real_launchers_impl.py::TestRealLaunchers::test_real_codex_hi`
   `src/team_app/test_team_app_real_launchers_impl.py::TestRealLaunchers::test_real_codex_simple_file_task`
8. Real launcher trust approval wait. The real-launch harness keeps the outer startup wait alive when a short trust-approval poll races hidden-runtime inspect/profile sync, so a healthy launch is not failed after a 3s checkpoint:
   `src/team_app/test_team_app_real_launchers_impl.py::TestRealLaunchers::test_real_codex_hi`
9. Console-wrapper profile sync while a task is pending. Covers the reconnect/buffered-task path where the wrapper must keep inspect alive so it can observe hidden-runtime profile state, then dispatch the pending task exactly once:
   `src/team_app/test_team_app_console.py::TestGuiConsoleWrapper::test_gui_pending_task_dispatches_after_profile_sync_inspect`
10. Real-launch wrapper progress waits. The real-launch harness waits for user-visible progress through the GUI wrapper and treats direct hidden-runtime snapshots as best-effort only, avoiding command-file contention with the wrapper's own inspect/profile-sync loop. The real Codex `"Hi"` canary was rerun after this harness change:
   `src/team_app/test_team_app_real_launchers_impl.py::TestRealLaunchers::test_real_codex_hi`

For visual evidence, set `WIZARD_TEAM_APP_KEEP_SCREENSHOTS=1` when running the GUI tests. Live checkpoint screenshots are written under `%LOCALAPPDATA%\WizardTeamAppTestCheckpoints`; failed or explicitly retained test artifacts are copied under `.codex-test-temp/pytest-tempfiles/wizard_team_app_tests/_retained_checkpoints`.
