#pragma once

// Platform-neutral types shared between Win32 and macOS team app shells.
// Must not include <windows.h> or any platform-specific headers.

#include <algorithm>
#include <cctype>
#include <cstdint>
#include <cwctype>
#include <filesystem>
#include <optional>
#include <sstream>
#include <string>
#include <string_view>
#include <vector>

#include "platform_utils.h"

namespace team_app {

// ── Enums ─────────────────────────────────────────────────────────

enum class Phase { Idle, Planning, Execution, Synthesis, Validation, Complete };

enum class WorkerMode { Direct, Preprocessed, Tips };

enum class TeamRunMode { Agent, Simple, Full };

enum class StateAuditTrigger { Transition, Periodic };

enum class TerminalPresentationMode { Raw, Mixed, Readable };

// Semantic role for chat lines — platform shells map to actual colors.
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

// ── Constants ─────────────────────────────────────────────────────

constexpr int kWorkerCount = 7;
constexpr int kMaxReviewRounds = 3;
constexpr int kMaxPlanRecoveryAttempts = 1;
constexpr int kMaxRedirectsWithoutProgress = 2;
constexpr int kMaxAutomaticResumeAttempts = 3;
constexpr char kEranaId[] = "Erana";

// ── Free helper functions ─────────────────────────────────────────

inline std::string trimCopy(std::string value) {
    auto is_space = [](unsigned char ch) { return ch <= ' '; };
    while (!value.empty() && is_space(static_cast<unsigned char>(value.front()))) {
        value.erase(value.begin());
    }
    while (!value.empty() && is_space(static_cast<unsigned char>(value.back()))) {
        value.pop_back();
    }
    return value;
}

inline std::wstring trimCopy(std::wstring value) {
    while (!value.empty() && iswspace(value.front())) {
        value.erase(value.begin());
    }
    while (!value.empty() && iswspace(value.back())) {
        value.pop_back();
    }
    return value;
}

inline std::string toLowerCopy(std::string value) {
    for (auto& ch : value) {
        ch = static_cast<char>(std::tolower(static_cast<unsigned char>(ch)));
    }
    return value;
}

inline bool startsWith(std::string_view text, std::string_view prefix) {
    return text.size() >= prefix.size() && text.substr(0, prefix.size()) == prefix;
}

inline bool endsWith(std::string_view text, std::string_view suffix) {
    return text.size() >= suffix.size() &&
        text.substr(text.size() - suffix.size()) == suffix;
}

inline std::string normalizeWhitespace(std::string value) {
    std::string normalized;
    normalized.reserve(value.size());
    bool in_space = false;
    for (unsigned char ch : value) {
        if (std::isspace(ch) != 0) {
            if (!in_space && !normalized.empty()) {
                normalized.push_back(' ');
            }
            in_space = true;
            continue;
        }
        normalized.push_back(static_cast<char>(ch));
        in_space = false;
    }
    return trimCopy(normalized);
}

inline bool looksLikeRecoverableCliExecFailure(std::string_view detail) {
    std::string lower = toLowerCopy(normalizeWhitespace(std::string(detail)));
    if (lower.empty()) {
        return false;
    }

    if (lower.find("error: unexpected argument") != std::string::npos &&
        (lower.find("usage: codex exec") != std::string::npos ||
         lower.find("usage: claude exec") != std::string::npos)) {
        return true;
    }

    for (const char* needle : {
             "network",
             "connection",
             "timed out",
             "timeout",
             "transport",
             "temporarily",
             "temporary",
             "service unavailable",
             "connection reset",
             "connection refused",
             "could not resolve",
             "dns",
             "429",
             "rate limit",
             "hit your limit",
             "too many requests",
             "502",
             "503",
             "504",
             "bad gateway",
             "gateway timeout",
             "unavailable",
             "health watchdog",
             "stalled run recovery",
             "out of memory",
             "process out of memory",
             "heap out of memory",
             "javascript heap out of memory",
             "zone allocation failed",
             "last few gcs",
             "allocation failure",
             "native stack trace",
          }) {
        if (lower.find(needle) != std::string::npos) {
            return true;
        }
    }

    return false;
}

inline bool looksLikeLauncherSwitchRequiredFailure(std::string_view detail) {
    const std::string lower = toLowerCopy(normalizeWhitespace(std::string(detail)));
    if (lower.empty()) {
        return false;
    }

    return lower.find("switch launchers to continue") != std::string::npos ||
        lower.find("switch launcher to continue") != std::string::npos;
}

inline bool looksLikeProviderCapacityFailure(std::string_view detail) {
    const std::string lower = toLowerCopy(normalizeWhitespace(std::string(detail)));
    if (lower.empty()) {
        return false;
    }

    if (looksLikeLauncherSwitchRequiredFailure(lower)) {
        return true;
    }

    for (const char* needle : {
             "hit your limit",
             "usage limit reached",
             "quota exhausted",
             "plan quota exhausted",
             "plan limit reached",
          }) {
        if (lower.find(needle) != std::string::npos) {
            return true;
        }
    }
    return false;
}

inline bool shouldAutoRetryRecoverableCliExecFailure(std::string_view detail) {
    return looksLikeRecoverableCliExecFailure(detail) &&
        !looksLikeProviderCapacityFailure(detail);
}

inline bool looksLikeNonRecoverableLauncherFailure(std::string_view detail) {
    const std::string lower = toLowerCopy(normalizeWhitespace(std::string(detail)));
    if (lower.empty()) {
        return false;
    }

    for (const char* needle : {
             "error_bad_exe_format",
             "not a valid win32 application",
             "unsupported 16-bit application",
             "unsupported 16-bit",
             "create_process_error=193",
             "create_process_error=2",
             "the system cannot find the file specified",
             "is not recognized as an internal or external command",
             "cli was not found",
             "bridge rebuild failed",
          }) {
        if (lower.find(needle) != std::string::npos) {
            return true;
        }
    }
    return false;
}

inline bool shouldAutoRetryLauncherStartupFailure(std::string_view trust_status,
                                                  std::string_view mcp_status,
                                                  std::string_view detail = {}) {
    const std::string trust = toLowerCopy(std::string(trust_status));
    const std::string mcp = toLowerCopy(std::string(mcp_status));

    if (trust == "denied") {
        return false;
    }
    if (looksLikeProviderCapacityFailure(detail)) {
        return false;
    }
    return true;
}

inline std::string teamRunModeWireValue(TeamRunMode mode) {
    switch (mode) {
    case TeamRunMode::Agent:
        return "agent";
    case TeamRunMode::Simple:
        return "simple";
    case TeamRunMode::Full:
        return "full";
    }
    return "full";
}

inline std::string teamRunModeLabel(TeamRunMode mode) {
    switch (mode) {
    case TeamRunMode::Agent:
        return "Agent";
    case TeamRunMode::Simple:
        return "Simple";
    case TeamRunMode::Full:
        return "Full";
    }
    return "Full";
}

inline bool shouldConsumeAutomaticResumeAttempt(std::string_view trust_status,
                                                std::string_view mcp_status,
                                                std::string_view detail = {}) {
    const std::string trust = toLowerCopy(std::string(trust_status));
    const std::string mcp = toLowerCopy(std::string(mcp_status));

    if (trust == "prompt_required" || trust == "write_failed") {
        return false;
    }
    if (mcp == "missing_codex" || mcp == "missing_claude" || mcp == "missing_bridge" ||
        mcp == "bridge_rebuild_failed" || mcp == "query_timeout" ||
        mcp == "config_write_failed" || mcp == "config_repair_failed" ||
        mcp == "repair_failed" || mcp == "repair_timeout" ||
        mcp == "add_failed" || mcp == "add_timeout") {
        return false;
    }
    if (looksLikeNonRecoverableLauncherFailure(detail)) {
        return false;
    }
    return true;
}

// Detect when a Claude agent self-censored a file edit because it wrongly
// believed it lacked permissions — despite --dangerously-skip-permissions
// being active.  Used by the controller to auto-nudge the agent to retry.
inline bool looksLikePermissionSelfCensoring(std::string_view response) {
    const std::string lower = toLowerCopy(normalizeWhitespace(std::string(response)));
    for (const char* needle : {
             "permission-blocked",
             "permission blocked",
             "hasn't granted permission",
             "hasn't granted permission",
             "not have permission",
             "don't have permission",
             "doesn't have permission",
             "permission denied to write",
             "skip this file due to permission",
             "defer this edit due to permission",
             "is permission-blocked",
             "edit is blocked",
         }) {
        if (lower.find(needle) != std::string::npos) {
            return true;
        }
    }
    return false;
}

inline bool pendingResumeAutoRetryExhausted(const PendingResume& pending) {
    return !pending.automatic_retry &&
        pending.resume_attempts >= kMaxAutomaticResumeAttempts;
}

// ── Tree agent helpers ────────────────────────────────────────────

inline void flattenTreeAgents(const std::vector<TreeAgent>& agents,
                              std::vector<const TreeAgent*>& flat) {
    for (const auto& agent : agents) {
        flat.push_back(&agent);
        flattenTreeAgents(agent.children, flat);
    }
}

inline size_t countTreeAgents(const std::vector<TreeAgent>& agents) {
    size_t count = 0;
    for (const auto& agent : agents) {
        ++count;
        count += countTreeAgents(agent.children);
    }
    return count;
}

inline const TreeAgent* findTreeAgent(const std::vector<TreeAgent>& agents,
                                       const std::string& id) {
    for (const auto& agent : agents) {
        if (agent.id == id) {
            return &agent;
        }
        if (const TreeAgent* child = findTreeAgent(agent.children, id)) {
            return child;
        }
    }
    return nullptr;
}

inline TreeAgent* findTreeAgentMutable(std::vector<TreeAgent>& agents,
                                        const std::string& id) {
    for (auto& agent : agents) {
        if (agent.id == id) {
            return &agent;
        }
        if (TreeAgent* child = findTreeAgentMutable(agent.children, id)) {
            return child;
        }
    }
    return nullptr;
}

// ── Agent ID predicates ───────────────────────────────────────────

inline bool isPrimaryWorkerId(std::string_view id) {
    if (!startsWith(id, "worker-")) {
        return false;
    }
    std::string suffix(id.substr(std::string_view("worker-").size()));
    if (suffix.empty() || suffix.find('-') != std::string::npos) {
        return false;
    }
    return std::all_of(suffix.begin(), suffix.end(),
                       [](unsigned char ch) { return std::isdigit(ch) != 0; });
}

inline bool isAnyWorkerId(std::string_view id) {
    return startsWith(id, "worker-");
}

inline bool isSubworkerId(std::string_view id) {
    return id.find("-subworker-") != std::string_view::npos;
}

inline bool isLeaderId(std::string_view id) {
    return id == "erasmus" || id == "fenrus";
}

inline bool isEranaId(std::string_view id) {
    return id == kEranaId;
}

inline std::string parentWorkerIdForSubworker(std::string_view id) {
    size_t pos = id.find("-subworker-");
    if (pos == std::string_view::npos) {
        return {};
    }
    return std::string(id.substr(0, pos));
}

inline std::string subworkerIdFor(const std::string& worker_id, int sub_index) {
    return worker_id + "-subworker-" + std::to_string(sub_index);
}

inline std::string workerIdFor(int index) {
    return "worker-" + std::to_string(index);
}

inline int clampConfiguredWorkerCount(int count) {
    return std::clamp(count, 1, kWorkerCount);
}

inline std::vector<std::string> workerIdsForCount(int count) {
    std::vector<std::string> ids;
    int normalized = clampConfiguredWorkerCount(count);
    ids.reserve(static_cast<std::size_t>(normalized));
    for (int index = 1; index <= normalized; ++index) {
        ids.push_back(workerIdFor(index));
    }
    return ids;
}

inline std::string subworkerLabelForUtf8(const std::string& worker_id, int sub_index) {
    std::string base = "Subworker ";
    if (startsWith(worker_id, "worker-")) {
        return base + worker_id.substr(std::string("worker-").size()) + "." + std::to_string(sub_index);
    }
    return base + worker_id + "." + std::to_string(sub_index);
}

inline std::string primaryWorkerIdFromTag(const std::string& tag) {
    for (const auto& worker_id : workerIdsForCount(kWorkerCount)) {
        if (tag.find(worker_id) != std::string::npos) {
            return worker_id;
        }
    }
    return {};
}

inline std::string peerLeaderId(std::string_view leader_id) {
    if (leader_id == "erasmus") return "fenrus";
    if (leader_id == "fenrus") return "erasmus";
    return {};
}

inline std::string baseAgentIdFromProcess(const std::string& id) {
    if (startsWith(id, "erasmus")) return "erasmus";
    if (startsWith(id, "fenrus")) return "fenrus";
    if (startsWith(id, "Erana")) return kEranaId;
    for (const auto& worker_id : workerIdsForCount(kWorkerCount)) {
        if (startsWith(id, worker_id)) {
            return worker_id;
        }
    }
    size_t dash = id.find('-');
    return dash == std::string::npos ? id : id.substr(0, dash);
}

// ── Section extraction helpers ────────────────────────────────────

inline std::string extractIndexedSection(const std::string& plan,
                                          const std::string& noun,
                                          int index, int max_index) {
    auto heading_matches = [&](std::string line, int target_index) {
        line = toLowerCopy(trimCopy(std::move(line)));
        while (!line.empty() &&
               (line.front() == '#' || line.front() == '-' || line.front() == '*' || line.front() == '>')) {
            line = trimCopy(line.substr(1));
        }
        for (const auto& pattern : {
                 std::string(noun + " " + std::to_string(target_index)),
                 std::string(noun + " #" + std::to_string(target_index)),
                 std::string(noun + "-" + std::to_string(target_index)),
             }) {
            if (!startsWith(line, pattern)) {
                continue;
            }
            if (line.size() == pattern.size()) {
                return true;
            }
            const char next = line[pattern.size()];
            if (next == ':' || next == '|' || next == '-' ||
                std::isspace(static_cast<unsigned char>(next)) != 0) {
                return true;
            }
        }
        return false;
    };

    size_t begin = std::string::npos;
    size_t end = plan.size();
    size_t line_start = 0;

    while (line_start < plan.size()) {
        size_t line_end = plan.find('\n', line_start);
        if (line_end == std::string::npos) {
            line_end = plan.size();
        }
        const std::string line = plan.substr(line_start, line_end - line_start);
        if (begin == std::string::npos) {
            if (heading_matches(line, index)) {
                begin = line_start;
            }
        } else {
            bool found_next = false;
            for (int next = index + 1; next <= max_index; ++next) {
                if (heading_matches(line, next)) {
                    end = line_start;
                    found_next = true;
                    break;
                }
            }
            if (found_next) {
                break;
            }
        }
        if (line_end == plan.size()) {
            break;
        }
        line_start = line_end + 1;
    }

    if (begin == std::string::npos || begin >= end) {
        return {};
    }
    return trimCopy(plan.substr(begin, end - begin));
}

inline std::string extractWorkerSection(const std::string& plan, int worker_index) {
    return extractIndexedSection(plan, "worker", worker_index, kWorkerCount);
}

inline std::string extractSubworkerSection(const std::string& plan, int subworker_index) {
    return extractIndexedSection(plan, "subworker", subworker_index, kWorkerCount);
}

inline int parseTaggedPositiveCount(std::string_view text,
                                    std::string_view key,
                                    int max_value) {
    std::istringstream in{std::string(text)};
    std::string line;
    const std::string lower_key = toLowerCopy(trimCopy(std::string(key)));
    while (std::getline(in, line)) {
        std::string trimmed = trimCopy(line);
        if (trimmed.empty()) {
            continue;
        }
        size_t split = trimmed.find(':');
        if (split == std::string::npos) {
            split = trimmed.find('|');
        }
        if (split == std::string::npos) {
            continue;
        }
        if (toLowerCopy(trimCopy(trimmed.substr(0, split))) != lower_key) {
            continue;
        }
        try {
            return std::clamp(std::stoi(trimCopy(trimmed.substr(split + 1))), 0, max_value);
        } catch (...) {
            return -1;
        }
    }
    return -1;
}

inline std::string parseTaggedDirectiveValue(std::string_view text,
                                             std::string_view key) {
    std::istringstream in{std::string(text)};
    std::string line;
    const std::string lower_key = toLowerCopy(trimCopy(std::string(key)));
    while (std::getline(in, line)) {
        std::string trimmed = trimCopy(line);
        if (trimmed.empty()) {
            continue;
        }
        size_t split = trimmed.find(':');
        if (split == std::string::npos) {
            split = trimmed.find('|');
        }
        if (split == std::string::npos) {
            continue;
        }
        if (toLowerCopy(trimCopy(trimmed.substr(0, split))) == lower_key) {
            return trimCopy(trimmed.substr(split + 1));
        }
    }
    return {};
}

inline int inferIndexedSectionCount(const std::string& plan,
                                    const std::string& noun,
                                    int max_index) {
    int highest = 0;
    for (int index = 1; index <= max_index; ++index) {
        if (!extractIndexedSection(plan, noun, index, max_index).empty()) {
            highest = index;
        }
    }
    return highest;
}

inline int parsePlannedWorkerCount(std::string_view plan) {
    int explicit_count = parseTaggedPositiveCount(plan, "worker_count", kWorkerCount);
    if (explicit_count > 0) {
        return clampConfiguredWorkerCount(explicit_count);
    }
    int inferred = inferIndexedSectionCount(std::string(plan), "worker", kWorkerCount);
    return inferred > 0 ? clampConfiguredWorkerCount(inferred) : 0;
}

enum class PlannedTeamComposition { Unspecified, Solo, Peer, Team };

inline PlannedTeamComposition parsePlannedTeamComposition(std::string_view plan) {
    const std::string composition =
        toLowerCopy(trimCopy(parseTaggedDirectiveValue(plan, "team_composition")));
    if (composition == "solo" || composition == "erasmus" || composition == "self") {
        return PlannedTeamComposition::Solo;
    }
    if (composition == "peer" || composition == "simple" ||
        composition == "peer_review" || composition == "peer-review" ||
        composition == "erasmus+fenrus") {
        return PlannedTeamComposition::Peer;
    }
    if (composition == "team" || composition == "workers" || composition == "full") {
        return PlannedTeamComposition::Team;
    }
    if (parsePlannedWorkerCount(plan) > 0) {
        return PlannedTeamComposition::Team;
    }
    return PlannedTeamComposition::Unspecified;
}

inline bool workerPlanExecutesDirectly(std::string_view plan) {
    std::string mode = toLowerCopy(trimCopy(parseTaggedDirectiveValue(plan, "execution_mode")));
    if (mode == "direct" || mode == "execute_directly" || mode == "execute directly") {
        return true;
    }
    int explicit_count = parseTaggedPositiveCount(plan, "subworker_count", kWorkerCount);
    return explicit_count == 0;
}

inline int parsePlannedSubworkerCount(std::string_view plan) {
    if (workerPlanExecutesDirectly(plan)) {
        return 0;
    }
    int explicit_count = parseTaggedPositiveCount(plan, "subworker_count", kWorkerCount);
    if (explicit_count > 0) {
        return clampConfiguredWorkerCount(explicit_count);
    }
    int inferred = inferIndexedSectionCount(std::string(plan), "subworker", kWorkerCount);
    return inferred > 0 ? clampConfiguredWorkerCount(inferred) : 0;
}

// ── Display helpers ───────────────────────────────────────────────

inline std::string promptIdentityForAgent(std::string_view agent_id) {
    if (agent_id == "erasmus") return "Erasmus";
    if (agent_id == "fenrus") return "Fenrus";
    if (agent_id == kEranaId) return "Erana";
    return std::string(agent_id);
}

inline std::string workflowPhaseLabel(Phase phase) {
    switch (phase) {
    case Phase::Planning: return "planning";
    case Phase::Execution: return "execution";
    case Phase::Synthesis: return "synthesis";
    case Phase::Validation: return "validation";
    case Phase::Complete: return "complete";
    case Phase::Idle:
    default:
        return "idle";
    }
}

// UTF-8 display name for agent IDs (platform-neutral equivalent of displayNameForAgentId).
inline std::string displayNameForAgentIdUtf8(std::string_view agent_id) {
    if (agent_id == "erasmus") return "Erasmus";
    if (agent_id == "fenrus") return "Fenrus";
    if (agent_id == kEranaId) return "Erana";
    if (agent_id.find("worker-") == 0) {
        size_t worker_num_pos = 7; // length of "worker-"
        size_t subworker_pos = agent_id.find("-subworker-");
        if (subworker_pos == std::string_view::npos) {
            return "Worker " + std::string(agent_id.substr(worker_num_pos));
        }
        std::string worker_num(agent_id.substr(worker_num_pos, subworker_pos - worker_num_pos));
        std::string subworker_num(agent_id.substr(subworker_pos + 11)); // 11 = length of "-subworker-"
        return "Subworker " + worker_num + "." + subworker_num;
    }
    return std::string(agent_id);
}

// Narrow a wstring to real UTF-8 so shared previews/shells preserve Unicode chat.
inline std::string toUtf8(const std::wstring& ws) {
    return wideToUtf8Portable(ws);
}

inline void appendUniqueScope(std::vector<std::string>& scopes, const std::string& scope) {
    if (trimCopy(scope).empty()) return;
    if (std::find(scopes.begin(), scopes.end(), scope) == scopes.end()) {
        scopes.push_back(scope);
    }
}

inline bool isTinyConversationalTask(std::string text) {
    text = toLowerCopy(normalizeWhitespace(std::move(text)));
    if (text.empty()) {
        return false;
    }

    std::string cleaned;
    cleaned.reserve(text.size());
    for (char ch : text) {
        if (std::isalnum(static_cast<unsigned char>(ch)) != 0 ||
            ch == ' ' || ch == '\'' || ch == '-') {
            cleaned.push_back(ch);
        }
    }
    cleaned = trimCopy(normalizeWhitespace(std::move(cleaned)));
    if (cleaned.empty()) {
        return false;
    }

    std::vector<std::string> tokens;
    std::istringstream in(cleaned);
    std::string token;
    while (in >> token) {
        tokens.push_back(token);
        if (tokens.size() > 3) {
            return false;
        }
    }
    if (tokens.empty() || tokens.size() > 3) {
        return false;
    }

    static const std::vector<std::string> kTinyPhrases = {
        "hi", "hey", "hej", "hello", "yo", "sup", "hola", "ciao",
        "good morning", "good afternoon", "good evening",
        "how are you", "thanks", "thank you",
    };
    if (std::find(kTinyPhrases.begin(), kTinyPhrases.end(), cleaned) != kTinyPhrases.end()) {
        return true;
    }

    return tokens.size() == 1 &&
           std::find(kTinyPhrases.begin(), kTinyPhrases.end(), tokens.front()) != kTinyPhrases.end();
}

// ── Review/parsing enums and types ───────────────────────────────

enum class ReviewDecision { Unknown, Approve, Revise };

enum class SupervisorDirectiveMode { Continue, Redirect, Stop };

struct SupervisorDirective {
    std::string worker_id;
    SupervisorDirectiveMode mode = SupervisorDirectiveMode::Continue;
    std::string instruction;
};

inline std::string normalizeSupervisorInstruction(const std::string& instruction) {
    return toLowerCopy(normalizeWhitespace(instruction));
}

enum class FollowUpActionMode { None, Defer, Adjust, Start };

struct FollowUpDecision {
    std::string reply;
    FollowUpActionMode mode = FollowUpActionMode::None;
    std::string detail;
};

// ── Response parsing helpers ─────────────────────────────────────

inline ReviewDecision parseReviewDecision(std::string_view text,
                                          std::string_view approve_token,
                                          std::string_view revise_token) {
    const std::string lower = toLowerCopy(std::string(text));
    auto parse_explicit_line = [](const std::string& haystack) -> ReviewDecision {
        std::istringstream in(haystack);
        std::string line;
        ReviewDecision decision = ReviewDecision::Unknown;
        while (std::getline(in, line)) {
            std::string trimmed = toLowerCopy(trimCopy(line));
            if (trimmed.empty()) {
                continue;
            }
            size_t split = trimmed.find(':');
            if (split == std::string::npos) {
                split = trimmed.find('|');
            }
            if (split == std::string::npos) {
                continue;
            }
            std::string key = trimCopy(trimmed.substr(0, split));
            if (key != "decision" && key != "verdict") {
                continue;
            }
            std::string value = trimCopy(trimmed.substr(split + 1));
            if (value.find("revise") != std::string::npos ||
                value.find("rework") != std::string::npos ||
                value.find("reject") != std::string::npos ||
                value.find("fail") != std::string::npos) {
                decision = ReviewDecision::Revise;
            } else if (value.find("approve") != std::string::npos ||
                       value.find("accept") != std::string::npos ||
                       value.find("execute") != std::string::npos ||
                       value.find("pass") != std::string::npos ||
                       value.find("continue") != std::string::npos) {
                decision = ReviewDecision::Approve;
            }
        }
        return decision;
    };

    if (ReviewDecision explicit_decision = parse_explicit_line(lower);
        explicit_decision != ReviewDecision::Unknown) {
        return explicit_decision;
    }

    if (lower.find(toLowerCopy(std::string(revise_token))) != std::string::npos) {
        return ReviewDecision::Revise;
    }
    if (lower.find(toLowerCopy(std::string(approve_token))) != std::string::npos) {
        return ReviewDecision::Approve;
    }
    if (lower.find("revise") != std::string::npos ||
        lower.find("rework") != std::string::npos ||
        lower.find("reject") != std::string::npos ||
        lower.find("fail") != std::string::npos) {
        return ReviewDecision::Revise;
    }
    if (lower.find("approve") != std::string::npos ||
        lower.find("accept") != std::string::npos ||
        lower.find("execute") != std::string::npos ||
        lower.find("pass") != std::string::npos) {
        return ReviewDecision::Approve;
    }
    return ReviewDecision::Unknown;
}

inline int parseReviewRoundFromTag(std::string_view tag) {
    static constexpr std::string_view marker = "-round-";
    size_t pos = tag.rfind(marker);
    if (pos == std::string_view::npos) {
        return 0;
    }
    pos += marker.size();
    size_t end = pos;
    while (end < tag.size() && std::isdigit(static_cast<unsigned char>(tag[end])) != 0) {
        ++end;
    }
    if (end == pos) {
        return 0;
    }
    try {
        return std::stoi(std::string(tag.substr(pos, end - pos)));
    } catch (...) {
        return 0;
    }
}

// ── Subworker complexity classifier ───────────────────────────────
// Inline keyword matching to pick the right model for a subworker section.
// Mirrors subworker_classifier.py but avoids subprocess overhead.
inline const std::string& kSubworkerStrongModel() {
    static const std::string value = "best";
    return value;
}

inline const std::string& kSubworkerLightModel() {
    return kSubworkerStrongModel();
}

inline std::string classifySubworkerComplexity(const std::string& section,
                                                const std::string& worker_assignment) {
    static const std::vector<std::string> kSimpleKeywords = {
        "review", "format", "formatting", "docs", "documentation",
        "rename", "lint", "linting", "typo", "comment", "comments",
        "verify", "check", "checking", "move", "copy", "list", "count",
        "cleanup", "clean up", "spelling", "whitespace", "style",
        "readme", "changelog", "license", "trivial", "simple",
        "log", "logging", "print", "cosmetic",
    };
    static const std::vector<std::string> kComplexKeywords = {
        "implement", "implementation", "debug", "debugging",
        "security", "vulnerability", "architect", "architecture",
        "refactor", "refactoring", "create", "build", "building",
        "fix", "fixing", "diagnose", "diagnosis", "design",
        "optimize", "optimization", "performance", "concurrency",
        "threading", "async", "integration", "migrate", "migration",
        "rewrite", "restructure", "algorithm", "cryptograph",
        "authentication", "authorization", "injection", "exploit",
    };

    std::string text = section + " " + worker_assignment;
    for (auto& ch : text) {
        ch = static_cast<char>(std::tolower(static_cast<unsigned char>(ch)));
    }
    int simple_hits = 0;
    int complex_hits = 0;
    for (const auto& kw : kSimpleKeywords) {
        if (text.find(kw) != std::string::npos) ++simple_hits;
    }
    for (const auto& kw : kComplexKeywords) {
        if (text.find(kw) != std::string::npos) ++complex_hits;
    }
    if (complex_hits > 0 && complex_hits >= simple_hits) {
        return kSubworkerStrongModel();
    }
    if (simple_hits > 0 && complex_hits == 0) {
        return kSubworkerLightModel();
    }
    return kSubworkerStrongModel();
}

inline bool responseRequestsRevision(std::string text,
                                     std::string_view approve_decision,
                                     std::string_view revise_decision) {
    text = toLowerCopy(std::move(text));
    std::string approve = toLowerCopy(std::string(approve_decision));
    std::string revise = toLowerCopy(std::string(revise_decision));
    bool wants_revision = text.find(revise) != std::string::npos;
    if (!wants_revision && text.find(approve) == std::string::npos) {
        wants_revision = text.find("revise") != std::string::npos ||
            text.find("fail") != std::string::npos;
    }
    return wants_revision;
}

inline std::string reviewSubjectIdFromTag(const std::string& tag) {
    static constexpr std::string_view kMarker = "-review-by-";
    size_t pos = tag.find(kMarker);
    if (pos == std::string::npos) return {};
    return tag.substr(0, pos);
}

inline bool usesFreshReviewContext(std::string_view tag_prefix) {
    return startsWith(tag_prefix, "fenrus-review") ||
        startsWith(tag_prefix, "erasmus-review-") ||
        tag_prefix.find("-review-by-") != std::string_view::npos ||
        startsWith(tag_prefix, "oversight-") ||
        startsWith(tag_prefix, "fenrus-validation");
}

// ── Supervisor directive parsing ─────────────────────────────────

inline std::string matchDirectiveTarget(std::string token,
                                        const std::vector<std::string>& allowed_ids) {
    token = toLowerCopy(trimCopy(token));
    if (token.empty()) return {};
    for (const auto& allowed_id : allowed_ids) {
        if (token == toLowerCopy(allowed_id)) return allowed_id;
        if (isPrimaryWorkerId(allowed_id)) {
            std::string suffix = allowed_id.substr(std::string("worker-").size());
            if (token == "worker " + suffix || token == "worker #" + suffix) return allowed_id;
        }
        if (isSubworkerId(allowed_id)) {
            size_t marker = allowed_id.rfind("-subworker-");
            if (marker != std::string::npos) {
                std::string suffix = allowed_id.substr(marker + std::string("-subworker-").size());
                if (token == "subworker-" + suffix || token == "subworker " + suffix ||
                    token == "subworker #" + suffix) {
                    return allowed_id;
                }
            }
        }
    }
    return {};
}

inline std::vector<std::string> parseDependencyTargets(
    std::string_view text,
    const std::vector<std::string>& allowed_ids) {
    std::vector<std::string> dependencies;
    std::istringstream in{std::string(text)};
    std::string line;
    while (std::getline(in, line)) {
        std::string trimmed = trimCopy(line);
        if (trimmed.empty()) {
            continue;
        }
        size_t split = trimmed.find(':');
        if (split == std::string::npos) {
            split = trimmed.find('|');
        }
        if (split == std::string::npos) {
            continue;
        }
        const std::string key = toLowerCopy(trimCopy(trimmed.substr(0, split)));
        if (key != "dependencies" && key != "dependency") {
            continue;
        }
        std::string rest = trimCopy(trimmed.substr(split + 1));
        std::string lower = toLowerCopy(rest);
        if (rest.empty() || lower == "none" || lower == "n/a") {
            return {};
        }
        std::string current;
        for (char ch : rest) {
            if (ch == ',' || ch == ';') {
                std::string target = matchDirectiveTarget(current, allowed_ids);
                if (!target.empty() &&
                    std::find(dependencies.begin(), dependencies.end(), target) == dependencies.end()) {
                    dependencies.push_back(target);
                }
                current.clear();
                continue;
            }
            current.push_back(ch);
        }
        std::string target = matchDirectiveTarget(current, allowed_ids);
        if (!target.empty() &&
            std::find(dependencies.begin(), dependencies.end(), target) == dependencies.end()) {
            dependencies.push_back(target);
        }
        break;
    }
    return dependencies;
}

inline std::optional<SupervisorDirective> parseSupervisorDirectiveLine(
    const std::string& line,
    const std::vector<std::string>& allowed_ids) {
    std::string trimmed = trimCopy(line);
    if (trimmed.empty()) return std::nullopt;
    size_t colon = trimmed.find(':');
    if (colon == std::string::npos) return std::nullopt;
    std::string worker = matchDirectiveTarget(trimCopy(trimmed.substr(0, colon)), allowed_ids);
    if (worker.empty()) return std::nullopt;
    std::string command = trimCopy(trimmed.substr(colon + 1));
    std::string lower_command = toLowerCopy(command);
    SupervisorDirective directive;
    directive.worker_id = worker;
    if (startsWith(lower_command, "continue")) {
        directive.mode = SupervisorDirectiveMode::Continue;
        return directive;
    }
    size_t pipe = command.find('|');
    std::string action = toLowerCopy(trimCopy(command.substr(0, pipe)));
    std::string instruction = pipe == std::string::npos ? std::string() : trimCopy(command.substr(pipe + 1));
    if (action == "redirect" || action == "revise") {
        directive.mode = SupervisorDirectiveMode::Redirect;
        directive.instruction = instruction;
        return directive;
    }
    if (action == "stop" || action == "cancel") {
        directive.mode = SupervisorDirectiveMode::Stop;
        directive.instruction = instruction;
        return directive;
    }
    return std::nullopt;
}

inline std::vector<SupervisorDirective> parseSupervisorDirectives(
    const std::string& response,
    const std::vector<std::string>& allowed_ids) {
    std::vector<SupervisorDirective> directives;
    std::istringstream in(response);
    std::string line;
    while (std::getline(in, line)) {
        if (auto directive = parseSupervisorDirectiveLine(line, allowed_ids)) {
            directives.push_back(*directive);
        }
    }
    return directives;
}

inline std::optional<std::string> parsePeerLeaderNote(const std::string& response) {
    std::istringstream in(response);
    std::string line;
    while (std::getline(in, line)) {
        std::string trimmed = trimCopy(line);
        if (trimmed.empty()) continue;
        size_t split = trimmed.find('|');
        if (split == std::string::npos) split = trimmed.find(':');
        if (split == std::string::npos) continue;
        std::string key = toLowerCopy(trimCopy(trimmed.substr(0, split)));
        if (key != "leader_note" && key != "leader note" && key != "leader-note") continue;
        std::string note = trimCopy(trimmed.substr(split + 1));
        std::string lower_note = toLowerCopy(note);
        if (note.empty() || lower_note == "none" || lower_note == "no note") return std::nullopt;
        return note;
    }
    return std::nullopt;
}

// ── Follow-up decision parsing ───────────────────────────────────

inline std::optional<FollowUpDecision> parseFollowUpDecision(const std::string& response) {
    FollowUpDecision decision;
    bool saw_reply = false;
    bool saw_action = false;
    std::istringstream in(response);
    std::string line;
    while (std::getline(in, line)) {
        std::string trimmed = trimCopy(line);
        if (trimmed.empty()) continue;
        size_t split = trimmed.find(':');
        size_t pipe = trimmed.find('|');
        if (split == std::string::npos || (pipe != std::string::npos && pipe < split)) {
            split = pipe;
        }
        if (split == std::string::npos) continue;
        std::string key = toLowerCopy(trimCopy(trimmed.substr(0, split)));
        std::string rest = trimCopy(trimmed.substr(split + 1));
        if (key == "reply") { decision.reply = rest; saw_reply = !decision.reply.empty(); continue; }
        if (key != "follow_up" && key != "follow up" && key != "follow-up") continue;
        saw_action = true;
        std::string action = rest;
        std::string detail;
        size_t action_split = rest.find('|');
        if (action_split != std::string::npos) {
            action = trimCopy(rest.substr(0, action_split));
            detail = trimCopy(rest.substr(action_split + 1));
        }
        std::string lower_action = toLowerCopy(action);
        if (lower_action == "defer") { decision.mode = FollowUpActionMode::Defer; decision.detail = detail; }
        else if (lower_action == "start" || lower_action == "begin") { decision.mode = FollowUpActionMode::Start; decision.detail = detail; }
        else if (lower_action == "adjust" || lower_action == "redirect") { decision.mode = FollowUpActionMode::Adjust; decision.detail = detail; }
        else { decision.mode = FollowUpActionMode::None; decision.detail.clear(); }
    }
    if (!saw_reply && !saw_action) return std::nullopt;
    return decision;
}

// ── Erana scope parsing ──────────────────────────────────────────

inline std::string stripTrailingNumericSuffix(std::string value) {
    size_t dash = value.rfind('-');
    if (dash == std::string::npos || dash + 1 >= value.size()) return value;
    if (std::all_of(value.begin() + static_cast<std::ptrdiff_t>(dash + 1), value.end(),
            [](unsigned char ch) { return std::isdigit(ch) != 0; })) {
        value.erase(dash);
    }
    return value;
}

inline std::vector<std::string> eranaScopesFromCommentTag(const std::string& tag) {
    if (!startsWith(tag, "Erana-comment-")) return {};
    std::string base = stripTrailingNumericSuffix(tag.substr(std::string("Erana-comment-").size()));
    std::vector<std::string> scopes;
    if (base == "warmup-task") { appendUniqueScope(scopes, "task"); return scopes; }
    if (base == "initial-plan" || base == "revised-plan") { appendUniqueScope(scopes, "plan"); return scopes; }
    if (startsWith(base, "periodic-")) base = base.substr(std::string("periodic-").size());
    if (endsWith(base, "-revised-subplan") || endsWith(base, "-subplan")) {
        appendUniqueScope(scopes, primaryWorkerIdFromTag(base));
        return scopes;
    }
    if (endsWith(base, "-review")) {
        std::string subject = base.substr(0, base.size() - std::string("-review").size());
        if (isSubworkerId(subject)) {
            appendUniqueScope(scopes, parentWorkerIdForSubworker(subject));
            appendUniqueScope(scopes, subject);
            return scopes;
        }
        appendUniqueScope(scopes, subject);
        return scopes;
    }
    if (isSubworkerId(base)) {
        appendUniqueScope(scopes, parentWorkerIdForSubworker(base));
        appendUniqueScope(scopes, base);
        return scopes;
    }
    appendUniqueScope(scopes, primaryWorkerIdFromTag(base));
    return scopes;
}

inline bool supervisorInstructionRequestsSubworkerLaunch(std::string_view instruction) {
    std::string lower = toLowerCopy(normalizeWhitespace(std::string(instruction)));
    if (lower.empty()) return false;
    return lower.find("launch subworker") != std::string::npos ||
        lower.find("launch all three subworkers") != std::string::npos ||
        lower.find("launch the three subworkers") != std::string::npos ||
        lower.find("stop planning") != std::string::npos ||
        (lower.find("execute it") != std::string::npos &&
         lower.find("sub-plan") != std::string::npos) ||
        (lower.find("sub-plan") != std::string::npos &&
         lower.find("accepted") != std::string::npos &&
         lower.find("launch") != std::string::npos);
}

// ── Misc utility helpers ─────────────────────────────────────────

inline std::string sanitizeUtf8(const std::string& s) {
    std::string out;
    out.reserve(s.size());
    size_t i = 0;
    while (i < s.size()) {
        unsigned char c = static_cast<unsigned char>(s[i]);
        if (c < 0x80) { out.push_back(s[i]); ++i; continue; }
        int len = 0;
        if ((c & 0xE0) == 0xC0) len = 2;
        else if ((c & 0xF0) == 0xE0) len = 3;
        else if ((c & 0xF8) == 0xF0) len = 4;
        else { out += "\xEF\xBF\xBD"; ++i; continue; }
        if (i + len > s.size()) { out += "\xEF\xBF\xBD"; ++i; continue; }
        bool valid = true;
        for (int j = 1; j < len; ++j) {
            if ((static_cast<unsigned char>(s[i + j]) & 0xC0) != 0x80) { valid = false; break; }
        }
        if (valid) { out.append(s, i, len); i += len; }
        else { out += "\xEF\xBF\xBD"; ++i; }
    }
    return out;
}

inline std::string tailExcerpt(const std::string& text, size_t max_chars) {
    if (text.size() <= max_chars) return text;
    return text.substr(text.size() - max_chars);
}

constexpr unsigned long long kAutoResumeRetryBaseMs = 5000ULL;
constexpr unsigned long long kAutoResumeRetryMaxMs  = 60000ULL;

inline unsigned long long automaticResumeRetryDelayMs(int resume_attempts) {
    unsigned long long multiplier = static_cast<unsigned long long>(std::max(1, resume_attempts + 1));
    return std::min(kAutoResumeRetryMaxMs, kAutoResumeRetryBaseMs * multiplier);
}

} // namespace team_app
