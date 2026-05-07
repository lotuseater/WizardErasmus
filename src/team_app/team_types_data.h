#pragma once

// Phase C2 split: data definitions (enums, structs, constants) extracted
// from team_types.h. Pure data — no parsing helpers, no platform headers.
// Consumers that only need the type definitions should include this file
// instead of the full team_types.h umbrella.

#include <cstdint>
#include <filesystem>
#include <string>
#include <vector>

namespace team_app {

// ── Enums ─────────────────────────────────────────────────────────

enum class Phase { Idle, Planning, Execution, Synthesis, Validation, Complete };

enum class WorkerMode { Direct, Preprocessed, Tips };

enum class TeamRunMode { Agent, Simple, Full };

enum class StateAuditTrigger { Transition, Periodic };

enum class TerminalPresentationMode { Raw, Mixed, Readable };

enum class ChatLineRole {
    System,
    Erasmus,
    Fenrus,
    Erana,
    Worker,
    Error,
    User,
    Dim,
};

enum class ReviewDecision { Unknown, Approve, Revise };

enum class SupervisorDirectiveMode { Continue, Redirect, Stop };

enum class FollowUpActionMode { None, Defer, Adjust, Start };

enum class PlannedTeamComposition { Unspecified, Solo, Peer, Team };

// ── Data structs ──────────────────────────────────────────────────

struct ChatLine {
    std::wstring sender;
    std::wstring text;
    std::uint32_t color;     // COLORREF-compatible (0x00BBGGRR)
    bool plan_related = false;
};

struct TreeAgent {
    std::string id;
    std::wstring label;
    std::string role;
    std::string status;
    std::vector<TreeAgent> children;
};

struct AgentContextContract {
    std::string context_area;
    std::string do_not_inspect;
    std::string first_reads;
    std::string tool_hints;
    std::string token_tip;
    std::string verification;
    std::string tool_idea;
};

struct WorkerSubplanState {
    std::string assignment;
    std::string plan;
    std::string erasmus_review;
    std::string fenrus_review;
    struct LaneStateSnapshot {
        std::string goal;
        std::string owned_scope;
        std::vector<std::string> dependencies;
        std::string verification_target;
        std::string strongest_evidence;
        std::string open_blocker;
        int current_round = 1;
        std::string round_objective;
        std::string convergence_status = "needs_rework";
        AgentContextContract context_contract;
    } lane_state;
    int review_round = 0;
    int active_review_round = 0;
    int planned_subworker_count = 3;
    bool erasmus_review_complete = false;
    bool fenrus_review_complete = false;
    bool erasmus_wants_revision = false;
    bool fenrus_wants_revision = false;
    bool execute_directly = false;
    bool subworkers_launched = false;
    bool synthesis_started = false;
};

struct CompletionReviewState {
    std::string primary_reviewer;
    std::string secondary_reviewer;
    std::string primary_review;
    std::string secondary_review;
    int review_round = 0;
    int active_review_round = 0;
    bool primary_review_complete = false;
    bool secondary_review_complete = false;
    bool primary_wants_revision = false;
    bool secondary_wants_revision = false;
};

struct PendingResume {
    std::string prompt;
    std::string tag;
    std::string detail;
    bool wait_for_network = false;
    bool automatic_retry = false;
    int resume_attempts = 0;
    unsigned long long queued_tick = 0;
    unsigned long long next_retry_tick = 0;
};

struct RecentRestoreEntry {
    std::filesystem::path state_path;
    std::filesystem::path run_dir;
    std::string session_id;
    std::string session_title;
    std::string task_excerpt;
    std::string phase;
    std::string saved_at;
    std::string project_path;
    unsigned int session_pid = 0;
    std::string shutdown_state;
};

struct TokenMetrics {
    int total_agent_calls = 0;
    int preprocessed_calls = 0;
    int local_llm_calls = 0;
    int fallback_count = 0;
    int estimated_tokens_saved = 0;
    int interactive_sessions = 0;
    int subworker_light_model_launches = 0;
    int subworker_strong_model_launches = 0;
    int subworker_escalations = 0;
};

struct WorkflowObjectMeta {
    std::string owner;
    std::string status = "idle";
    std::vector<std::string> dependencies;
    std::vector<std::string> blockers;
    unsigned long long created_tick = 0;
    unsigned long long updated_tick = 0;
    std::string source_prompt;
    std::string source_phase;
    std::string approval_policy;
    std::string retry_policy;
    std::string latest_rationale;
    std::string latest_reviewer_note;
};

struct PlanDraft {
    std::string id;
    WorkflowObjectMeta meta;
    int worker_count = 0;
    std::vector<std::string> workstream_ids;
    std::string plan_text;
    std::string review_gate_id;
    bool approved = false;
};

struct Workstream {
    std::string id;
    WorkflowObjectMeta meta;
    std::string agent_id;
    std::string assignment;
    std::string execution_contract;
    WorkerSubplanState::LaneStateSnapshot lane_state;
    std::vector<std::string> task_node_ids;
    std::string review_gate_id;
    bool ready_to_schedule = false;
    bool branch_frozen = false;
    bool accepted = false;
};

struct TaskNode {
    std::string id;
    WorkflowObjectMeta meta;
    std::string agent_id;
    std::string parent_workstream_id;
    std::string parent_task_id;
    std::string instruction;
    std::string execution_mode;
    std::string result;
    std::string review_gate_id;
    bool helper_requested = false;
    bool optional = false;
};

struct ReviewGate {
    std::string id;
    WorkflowObjectMeta meta;
    std::string scope_id;
    std::string requested_by;
    std::string blocking_reviewer;
    std::string stage;
    std::string decision = "pending";
    std::string decision_reason;
    int review_round = 0;
    bool active = false;
    bool decision_complete = false;
    std::string latest_review_text;
};

struct Intervention {
    std::string id;
    WorkflowObjectMeta meta;
    std::string source;
    std::string target_scope_id;
    std::string target_agent_id;
    std::string type;
    std::string instruction;
    std::string status_detail;
    bool branch_frozen = false;
    int priority = 0;
    bool active = false;
};

struct FollowUpItem {
    std::string id;
    WorkflowObjectMeta meta;
    std::string source;
    std::string mode = "none";
    std::string scope_kind = "run";
    std::string scope_id;
    std::string effect = "clarify";
    std::string target_owner;
    int priority = 0;
    bool supersedes_current_work = false;
    bool active = false;
    std::string detail;
};

struct RunInspectionState {
    unsigned long long last_snapshot_tick = 0;
    unsigned long long last_scheduler_tick = 0;
    unsigned long long last_control_plane_heartbeat_tick = 0;
    bool snapshot_stale = false;
    std::string active_intervention_id;
    std::vector<std::string> queued_follow_up_ids;
    std::vector<std::string> ready_workstream_ids;
    std::vector<std::string> waiting_workstream_ids;
    std::vector<std::string> blocked_workstream_ids;
    std::string last_wait_reason;
};

struct SupervisorDirective {
    std::string worker_id;
    SupervisorDirectiveMode mode = SupervisorDirectiveMode::Continue;
    std::string instruction;
};

struct FollowUpDecision {
    std::string reply;
    FollowUpActionMode mode = FollowUpActionMode::None;
    std::string detail;
};

// ── Constants ─────────────────────────────────────────────────────

constexpr int kWorkerCount = 7;
constexpr int kMaxReviewRounds = 3;
constexpr int kMaxPlanRecoveryAttempts = 1;
constexpr int kMaxRedirectsWithoutProgress = 2;
constexpr int kMaxAutomaticResumeAttempts = 3;
constexpr char kEranaId[] = "Erana";

constexpr unsigned long long kAutoResumeRetryBaseMs = 5000ULL;
constexpr unsigned long long kAutoResumeRetryMaxMs  = 60000ULL;

} // namespace team_app
