#pragma once

// Platform-neutral workflow state container.
// Must not include <windows.h> or any platform-specific headers.

#include "team_types.h"

#include <map>
#include <string>
#include <vector>

namespace team_app {

struct LaunchProfileRef {
    // Minimal cross-platform launch profile reference for agent overrides.
    // Full LaunchProfile is Win32-specific; this stores just the identity needed
    // by the workflow controller.
    std::string preset_name;
    std::string command;
    std::string args;
    std::string model;
    std::string reasoning_effort;
    std::string cwd;
    bool dangerous_mode = true;
    bool use_default = true;
    bool follow_default_launcher = false;
};

struct TeamWorkflowState {
    // ── Phase & mode ──────────────────────────────────────────────
    Phase phase = Phase::Idle;
    TeamRunMode run_mode = TeamRunMode::Full;
    std::string current_task_utf8;

    // ── Core workflow counters ─────────────────────────────────────
    bool workers_launched = false;
    int active_worker_count = kWorkerCount;
    int review_round = 0;
    int plan_recovery_attempts = 0;
    int workers_done = 0;
    int workers_errored = 0;
    int oversight_round = 0;
    int task_counter = 0;

    // ── Agent identity state ──────────────────────────────────────
    std::string erasmus_history;
    std::string fenrus_history;
    std::string target_project_path;
    std::string local_environment_note;
    std::string erasmus_plan;
    std::string simple_execution_agent;
    std::string simple_supervisor_agent;
    std::string synthesis_result;
    std::string validation_result;
    std::string synthesis_agent_id = "erasmus";
    std::string validation_agent_id = "fenrus";

    // ── Project scan state ────────────────────────────────────────
    std::string project_scan_status = "idle";
    std::string project_scan_error;
    std::string project_summary;
    int project_scan_retry_count = 0;
    bool retry_project_scan_after_trust_approval = false;

    // ── Plan & review state ───────────────────────────────────────
    bool plan_review_pending = false;
    bool plan_revision_prompt_pending = false;
    std::map<std::string, WorkerSubplanState> worker_subplan_states;
    std::map<std::string, CompletionReviewState> completion_review_states;

    // ── Redirect/progress tracking ────────────────────────────────
    std::map<std::string, int> worker_redirects_without_progress;
    std::map<std::string, size_t> worker_transcript_size_at_redirect;
    std::map<std::string, std::string> worker_progress_marker_at_redirect;
    std::map<std::string, std::string> worker_last_redirect_instruction;
    std::map<std::string, size_t> leader_transcript_size_at_note;
    std::map<std::string, std::string> leader_last_peer_note;
    std::map<std::string, int> subworker_escalation_count;
    std::map<std::string, std::string> subworker_assigned_complexity;

    // ── Follow-up notes ───────────────────────────────────────────
    std::vector<std::string> deferred_follow_up_notes;
    std::map<std::string, FollowUpItem> follow_up_items;
    std::map<std::string, Intervention> interventions;
    std::optional<PlanDraft> active_plan_draft;
    std::map<std::string, Workstream> workstreams;
    std::map<std::string, TaskNode> task_nodes;
    std::map<std::string, ReviewGate> review_gates;
    RunInspectionState inspection_state;
    int next_workflow_object_id = 0;

    // ── Supervision state ─────────────────────────────────────────
    std::map<std::string, unsigned long long> supervisor_dirty_since_tick;

    // ── Erana integration ─────────────────────────────────────────
    std::map<std::string, std::string> erana_advice_by_scope;
    bool erana_enabled = false;
    unsigned long long last_erana_periodic_comment_tick = 0;
    unsigned long long initial_erana_warmup_deadline_tick = 0;
    bool initial_erasmus_plan_pending = false;
    std::string pending_initial_erasmus_plan_prompt;

    // ── Token metrics ─────────────────────────────────────────────
    TokenMetrics token_metrics;

    // ── Agent tree & completion tracking ──────────────────────────
    std::vector<TreeAgent> tree_agents;
    std::map<std::string, bool> worker_finished;
    std::map<std::string, std::string> last_completed_response;
    std::map<std::string, std::string> legacy_prompt_tags;
    std::map<std::string, std::string> legacy_prompt_agents;
    std::map<std::string, std::string> legacy_prompt_bodies;
    std::map<std::string, PendingResume> pending_agent_resumes;

    // ── Chat lines (guarded by chat_mutex externally) ─────────────
    std::vector<ChatLine> chat_lines;

    // ── Session persistence ───────────────────────────────────────
    std::string session_id;
    std::string session_title;
    unsigned long long startup_tick = 0;
    unsigned long long last_activity_tick = 0;
    std::string last_activity_event;
    std::string last_activity_detail;
    std::string recent_result_summary;
    std::vector<RecentRestoreEntry> recent_restore_entries;
    unsigned long long recent_restore_entries_refresh_tick = 0;
    unsigned long long last_restore_state_persist_tick = 0;
    unsigned long long last_team_plan_refresh_tick = 0;

    // ── Stall recovery ────────────────────────────────────────────
    std::map<std::string, unsigned long long> agent_last_stall_recovery_tick;
    std::map<std::string, size_t> agent_stall_output_size;
    std::map<std::string, int> agent_stall_recovery_count;
    std::map<std::string, std::string> agent_stall_recovery_scope;
    std::map<std::string, std::string> agent_stall_progress_marker;
    std::map<std::string, unsigned long long> agent_last_soft_nudge_tick;
    std::map<std::string, size_t> agent_soft_nudge_output_size;
    std::map<std::string, int> agent_soft_nudge_count;
    std::map<std::string, std::string> agent_soft_nudge_scope;
    std::map<std::string, std::string> agent_soft_nudge_progress_marker;
    std::map<std::string, unsigned long long> agent_last_state_audit_recovery_tick;
    std::map<std::string, size_t> agent_state_audit_output_size;
    std::map<std::string, unsigned long long> review_recovery_next_tick;
    std::map<std::string, int> review_recovery_attempts;
    bool state_audit_running = false;

    // ── Environment/trust ─────────────────────────────────────────
    std::string cli_preset_label = "Claude Code";
    std::string mcp_status = "not_checked";
    std::string mcp_detail;
    std::string trust_status = "not_checked";
    std::string pending_trust_project;
    bool codex_mcp_ready = false;

    // ── Error tracking ────────────────────────────────────────────
    bool had_agent_errors = false;
    std::string shutdown_reason = "destroy";

    // ── Network state ─────────────────────────────────────────────
    bool network_available = true;
    int network_probe_failures = 0;

    // ── Managed terminal trust recovery ───────────────────────────
    std::map<std::string, std::string> agent_trust_recovery_marker;
};

} // namespace team_app
