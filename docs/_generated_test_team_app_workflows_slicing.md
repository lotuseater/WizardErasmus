# Slicing Planner Report

## src\team_app\test_team_app_workflows.py

- language: `python`
- symbols: 112 (112 methods, 0 helpers/functions)

### Ranked Candidates

#### component_29 (score 55, loc 346)

- symbols (9): _prepare_project, test_restored_session_retries_timed_out_project_scan, test_full_team_writes_planning_transcript_to_target_repo, test_team_chat_can_adjust_the_active_implementation, test_starting_new_run_does_not_block_on_inflight_project_scan, test_trust_approval_restarts_project_scan_automatically, test_team_chat_can_defer_a_follow_up_and_persist_it_in_team_plan, test_project_scan_timeout_retries_automatically, test_simple_mode_writes_leader_only_team_plan
- helper fan-in (0): none
- internal cross-calls (0): none
- external call names: 39
- Win32 call count: 0
- blockers: none

#### component_41 (score 55, loc 208)

- symbols (3): _prepare_completed_restore_fixture, test_completed_session_go_on_reports_no_paused_resume, test_completed_session_chat_follow_up_starts_new_task
- helper fan-in (0): none
- internal cross-calls (0): none
- external call names: 26
- Win32 call count: 0
- blockers: none

#### single_test_plan_review_limit_requeues_revision_instead_of_forcing_execution (score 55, loc 198)

- symbols (1): test_plan_review_limit_requeues_revision_instead_of_forcing_execution
- helper fan-in (0): none
- internal cross-calls (0): none
- external call names: 28
- Win32 call count: 0
- blockers: none

#### single_test_restored_validation_pass_with_follow_up_restarts_planning (score 55, loc 180)

- symbols (1): test_restored_validation_pass_with_follow_up_restarts_planning
- helper fan-in (0): none
- internal cross-calls (0): none
- external call names: 23
- Win32 call count: 0
- blockers: none

#### single_test_validation_pass_without_follow_up_persists_follow_up_none (score 55, loc 153)

- symbols (1): test_validation_pass_without_follow_up_persists_follow_up_none
- helper fan-in (0): none
- internal cross-calls (0): none
- external call names: 20
- Win32 call count: 0
- blockers: none

#### single_test_restore_of_completed_session_without_follow_up_normalizes_summary (score 55, loc 148)

- symbols (1): test_restore_of_completed_session_without_follow_up_normalizes_summary
- helper fan-in (0): none
- internal cross-calls (0): none
- external call names: 20
- Win32 call count: 0
- blockers: none

#### single__prepare_completed_restore_fixture (score 55, loc 134)

- symbols (1): _prepare_completed_restore_fixture
- helper fan-in (0): none
- internal cross-calls (0): none
- external call names: 10
- Win32 call count: 0
- blockers: none

#### component_2 (score 55, loc 93)

- symbols (4): _create_scan_project, test_project_scanner_invalid_stdout_is_reported_cleanly, test_project_scanner_stderr_noise_does_not_break_scan, test_project_scanner_works_when_app_launches_outside_repo_root
- helper fan-in (0): none
- internal cross-calls (0): none
- external call names: 21
- Win32 call count: 0
- blockers: none

#### component_51 (score 55, loc 72)

- symbols (9): _run_classifier, test_escalation_from_sonnet_on_review_reject, test_moderate_task_gets_default, test_simple_task_still_gets_best_model, test_complex_task_gets_best_model, test_no_escalation_when_already_on_best, test_no_escalation_when_already_on_opus_alias_family, test_escalation_on_repeated_stall, test_no_escalation_on_first_stall
- helper fan-in (0): none
- internal cross-calls (0): none
- external call names: 7
- Win32 call count: 0
- blockers: none

#### component_52 (score 55, loc 49)

- symbols (4): _bootstrap_sources, test_helper_contract_pins_typed_bootstrap_result, test_app_window_consumes_helper_and_keeps_trust_pending_local, _ensure_codex_mcp_server_body
- helper fan-in (0): none
- internal cross-calls (0): none
- external call names: 12
- Win32 call count: 0
- blockers: none

#### misc (score 45, loc 749)

- symbols (44): _create_scan_project, setUpClass, tearDownClass, setUpClass, tearDownClass, setUpClass, tearDownClass, setUpClass, tearDownClass, setUpClass, tearDownClass, setUpClass, ... +32
- helper fan-in (0): none
- internal cross-calls (0): none
- external call names: 41
- Win32 call count: 0
- blockers: none

#### test_* (score 27, loc 2272)

- symbols (68): test_fenrus_launcher_can_override_or_follow_the_shared_launcher, test_project_scanner_works_when_app_launches_outside_repo_root, test_project_scanner_stderr_noise_does_not_break_scan, test_project_scanner_invalid_stdout_is_reported_cleanly, test_unknown_action_returns_status_error_envelope, test_connectivity_override_is_exposed_in_snapshot, test_simple_hi_with_full_team_mode_does_not_crash, test_simple_hi_with_failing_gemini_does_not_crash, test_three_workers_each_finish_and_produce_artifact, test_run_log_is_unique_and_records_clean_shutdown, test_close_app_exits_cleanly_during_active_run, test_transient_dir_is_cleaned_but_run_artifacts_remain, ... +56
- helper fan-in (0): none
- internal cross-calls (6): _bootstrap_sources, _create_scan_project, _ensure_codex_mcp_server_body, _prepare_completed_restore_fixture, _prepare_project, _run_classifier
- external call names: 87
- Win32 call count: 0
- blockers: none

### Largest Symbols

- `TestPlanReviewRevisionLimit.test_plan_review_limit_requeues_revision_instead_of_forcing_execution` (method) lines 582-779, loc 198
- `TestValidationAutoFollowUp.test_restored_validation_pass_with_follow_up_restarts_planning` (method) lines 1233-1412, loc 180
- `TestValidationFollowUpIndicator.test_validation_pass_without_follow_up_persists_follow_up_none` (method) lines 1415-1567, loc 153
- `TestValidationFollowUpIndicator.test_restore_of_completed_session_without_follow_up_normalizes_summary` (method) lines 1569-1716, loc 148
- `TestTeamChatFollowUps._prepare_completed_restore_fixture` (method) lines 2362-2495, loc 134
- `TestSimpleHiPromptWithFailingLauncherDoesNotCrash.test_simple_hi_with_failing_gemini_does_not_crash` (method) lines 287-398, loc 112
- `TestSimpleHiPromptDoesNotCrash.test_simple_hi_with_full_team_mode_does_not_crash` (method) lines 201-270, loc 70
- `TestCodexStartupTrustRecovery.test_startup_launcher_failure_auto_resumes_after_command_fix` (method) lines 1945-2013, loc 69
- `TestMultiWorkerFileWriteWorkflow.test_three_workers_each_finish_and_produce_artifact` (method) lines 418-481, loc 64
- `TestProjectScanRecovery.test_restored_session_retries_timed_out_project_scan` (method) lines 2949-3011, loc 63
