#pragma once

#include <filesystem>
#include <fstream>
#include <map>
#include <optional>
#include <set>
#include <string>
#include <utility>
#include <vector>

#include "team_app/team_workflow_controller.h"
#include "team_app/team_workflow_delegate.h"
#include "team_app/team_types.h"

namespace team_workflow_controller_test_support {

using team_app::ChatLineRole;
using team_app::CompletionReviewState;
using team_app::PendingResume;
using team_app::Phase;
using team_app::RecentRestoreEntry;
using team_app::TeamRunMode;
using team_app::TeamWorkflowController;
using team_app::TeamWorkflowState;
using team_app::TreeAgent;
using team_app::WorkflowDelegate;
using team_app::Workstream;

inline TreeAgent makeAgent(std::string id,
                           std::string label_utf8,
                           std::string role,
                           std::string status,
                           std::vector<TreeAgent> children = {}) {
    TreeAgent agent;
    agent.id = std::move(id);
    agent.label.assign(label_utf8.begin(), label_utf8.end());
    agent.role = std::move(role);
    agent.status = std::move(status);
    agent.children = std::move(children);
    return agent;
}

inline std::filesystem::path makeArtifactFixtureDir(const std::string& name) {
    std::filesystem::path dir = std::filesystem::temp_directory_path() /
        ("wizard_team_workflow_" + name);
    std::error_code ec;
    std::filesystem::remove_all(dir, ec);
    std::filesystem::create_directories(dir);
    return dir;
}

inline void writeTimedWorkerArtifact(const std::filesystem::path& dir,
                                     int worker_id,
                                     int iterations = 5) {
    std::ofstream output(dir / ("worker_" + std::to_string(worker_id) + "_output.txt"),
                         std::ios::binary);
    for (int i = 1; i <= iterations; ++i) {
        output << "worker=" << worker_id
               << " tick=" << i
               << " ts=2026-04-23T08:12:1" << i << "Z"
               << " sha256=abc123def4567890abc123def4567890\n";
    }
}

inline std::string pathUtf8(const std::filesystem::path& path) {
    const auto value = path.u8string();
    return std::string(value.begin(), value.end());
}

class MockWorkflowDelegate final : public WorkflowDelegate {
public:
    struct DispatchRecord {
        std::string agent_id;
        std::string prompt;
        std::string tag;
        std::string role;
        std::string cwd;
        bool fresh_context = false;
        bool prioritize = false;
    };

    std::uint64_t now_tick = 1000;
    bool default_dispatch_result = true;
    int tree_refresh_count = 0;
    int terminal_tabs_change_count = 0;
    int team_plan_refresh_count = 0;
    int recent_restore_refresh_count = 0;
    std::vector<DispatchRecord> dispatches;
    std::vector<std::pair<std::string, std::string>> status_changes;
    std::vector<std::pair<Phase, Phase>> phase_changes;
    std::vector<std::pair<ChatLineRole, std::string>> chat_lines;
    std::vector<std::pair<std::string, std::string>> aborted_agents;
    std::vector<DispatchRecord> nudges;
    std::vector<std::pair<std::string, std::string>> state_audit_reports;
    std::vector<std::string> cleared_failed_runs;
    std::vector<std::string> started_follow_up_tasks;
    std::vector<std::string> terminal_routed_agents;
    std::vector<std::string> trust_requests;
    std::vector<std::string> validation_done_responses;
    std::map<std::string, bool> dispatch_result_by_agent;
    std::map<std::string, std::string> dispatch_failure_detail_by_agent;
    std::map<std::string, bool> active_turn_by_agent;
    std::map<std::string, std::vector<std::string>> active_tags_by_agent;
    std::map<std::string, AgentProcessSnapshot> process_snapshot_by_agent;
    std::map<std::string, AgentFailedRunSnapshot> failed_run_by_agent;
    std::map<std::string, ManagedTerminalSnapshot> managed_snapshot_by_agent;
    std::map<std::string, std::string> derived_status_by_agent;
    std::map<std::string, std::string> transcript_by_agent;
    std::map<std::string, std::string> model_by_agent;
    std::map<std::string, double> cpu_by_agent;
    std::set<std::string> legacy_recovery_pairs;
    std::vector<std::string> active_exec_agents;
    std::map<std::string, std::string> reasoning_effort_by_agent;

    void onChatLine(ChatLineRole role,
                    const std::string&,
                    const std::string& text_utf8,
                    bool) override {
        chat_lines.emplace_back(role, text_utf8);
    }

    void onRunLogEvent(const std::string&, const std::string&) override {}

    void onAgentStatusChanged(const std::string& agent_id,
                              const std::string& new_status) override {
        status_changes.emplace_back(agent_id, new_status);
    }

    void onPhaseChanged(Phase old_phase,
                        Phase new_phase,
                        const std::string&) override {
        phase_changes.emplace_back(old_phase, new_phase);
    }

    void onStatusBarUpdate(int, const std::string&) override {}
    void onTreeRefreshNeeded() override { ++tree_refresh_count; }
    void onTerminalTabsChanged() override { ++terminal_tabs_change_count; }
    void onTeamPlanRefreshNeeded() override { ++team_plan_refresh_count; }

    std::string requestAgentSession(const std::string& id,
                                    const std::string&,
                                    const std::string&,
                                    const team_app::LaunchProfileRef&,
                                    const std::string&,
                                    const std::string&) override {
        return id + "-session";
    }

    bool requestPromptQueue(const std::string&,
                            const std::string&,
                            const std::string&,
                            bool,
                            bool) override {
        return true;
    }

    bool requestProjectTrust(const std::string& cwd) override {
        trust_requests.push_back(cwd);
        return true;
    }

    std::string requestAgentTranscript(const std::string& agent_id) const override {
        if (const auto it = transcript_by_agent.find(agent_id); it != transcript_by_agent.end()) {
            return it->second;
        }
        return {};
    }

    unsigned long long currentTickMs() const override { return now_tick; }

    bool dispatchPromptToRuntime(const std::string& agent_id,
                                 const std::string& prompt,
                                 const std::string& tag,
                                 const std::string& role,
                                 const std::string& cwd,
                                 bool fresh_context,
                                 bool prioritize) override {
        dispatches.push_back({agent_id, prompt, tag, role, cwd, fresh_context, prioritize});
        if (const auto it = dispatch_result_by_agent.find(agent_id); it != dispatch_result_by_agent.end()) {
            return it->second;
        }
        return default_dispatch_result;
    }

    std::string lastRuntimeDispatchFailureDetail(const std::string& agent_id) const override {
        if (const auto it = dispatch_failure_detail_by_agent.find(agent_id);
            it != dispatch_failure_detail_by_agent.end()) {
            return it->second;
        }
        return {};
    }

    void onTerminalAgentRouted(const std::string& agent_id) override {
        terminal_routed_agents.push_back(agent_id);
    }

    void requestEranaCommentary(const std::string&,
                                const std::string&,
                                const std::string&,
                                const std::string&) override {}
    void onValidationDone(const std::string& response) override {
        validation_done_responses.push_back(response);
    }
    void dispatchInitialErasmusPlanIfReady(bool) override {}
    void startCompletedSessionFollowUpTask(const std::string& detail) override {
        started_follow_up_tasks.push_back(detail);
    }

    int applySupervisorDirectivesFromResponse(const std::string&,
                                              const std::string&,
                                              std::vector<std::string>*) override {
        return 0;
    }

    bool applyPeerLeaderNote(const std::string&, const std::string&) override { return false; }
    void restoreAgentVisibleStatus(const std::string&) override {}

    bool agentHasActiveOrPendingTurn(const std::string& agent_id) const override {
        if (const auto it = active_turn_by_agent.find(agent_id); it != active_turn_by_agent.end()) {
            return it->second;
        }
        return false;
    }

    bool agentHasTagActiveOrQueued(const std::string& agent_id,
                                   const std::string& tag) const override {
        if (tag.empty()) {
            return false;
        }
        if (const auto it = active_tags_by_agent.find(agent_id);
            it != active_tags_by_agent.end()) {
            for (const auto& active_tag : it->second) {
                if (team_app::startsWith(active_tag, tag)) {
                    return true;
                }
            }
        }
        return false;
    }

    void onStateAuditIssue(const std::string& title,
                           const std::string& detail) override {
        state_audit_reports.emplace_back(title, detail);
    }

    std::vector<std::string> activeExecAgentIds() const override {
        return active_exec_agents;
    }

    bool legacyProcessNeedsRecovery(const std::string& proc_id,
                                    const std::string& agent_id) const override {
        return legacy_recovery_pairs.contains(proc_id + "|" + agent_id);
    }

    AgentProcessSnapshot agentProcessSnapshot(const std::string& agent_id) const override {
        if (const auto it = process_snapshot_by_agent.find(agent_id); it != process_snapshot_by_agent.end()) {
            return it->second;
        }
        return {};
    }

    AgentFailedRunSnapshot agentFailedRunSnapshot(const std::string& agent_id) const override {
        if (const auto it = failed_run_by_agent.find(agent_id); it != failed_run_by_agent.end()) {
            return it->second;
        }
        return {};
    }

    ManagedTerminalSnapshot agentManagedTerminalSnapshot(
        const std::string& agent_id) const override {
        if (const auto it = managed_snapshot_by_agent.find(agent_id);
            it != managed_snapshot_by_agent.end()) {
            return it->second;
        }
        return {};
    }

    std::string getAgentLatestError(const std::string& agent_id) const override { return {}; }
    void clearAgentFailedRun(const std::string& agent_id) override {
        cleared_failed_runs.push_back(agent_id);
        failed_run_by_agent.erase(agent_id);
    }

    bool abortStalledAgent(const std::string& agent_id, const std::string& reason) override {
        aborted_agents.emplace_back(agent_id, reason);
        return true;
    }
    bool nudgeStalledAgent(const std::string& agent_id,
                           const std::string& prompt,
                           const std::string& tag,
                           const std::string& reason) override {
        nudges.push_back({agent_id, prompt, tag, "", "", false, true});
        chat_lines.emplace_back(ChatLineRole::Dim, "nudge-reason=" + reason);
        return true;
    }
    void markAgentTerminationHandled(const std::string&) override {}

    std::string agentDerivedVisibleStatus(const std::string& agent_id) const override {
        if (const auto it = derived_status_by_agent.find(agent_id); it != derived_status_by_agent.end()) {
            return it->second;
        }
        return "waiting";
    }

    std::string agentVisibleStatusReason(const std::string& agent_id) const override {
        return "expected status for " + agent_id;
    }

    void refreshRecentRestoreEntries() override { ++recent_restore_refresh_count; }

    void requestResumePendingAgentPrompts(const std::string&, bool) override {}

    bool agentNeedsRecoveryAttention(const std::string&) const override { return false; }
    std::string buildOversightPromptFor(const std::string&) const override { return {}; }

    std::size_t agentTranscriptSize(const std::string& agent_id) const override {
        return requestAgentTranscript(agent_id).size();
    }

    bool interruptActiveAgentRun(const std::string&, const std::string&) override {
        return true;
    }

    double agentCpuUsagePercent(const std::string& agent_id) const override {
        if (const auto it = cpu_by_agent.find(agent_id); it != cpu_by_agent.end()) {
            return it->second;
        }
        return 0.0;
    }

    std::string agentCurrentModel(const std::string& agent_id) const override {
        if (const auto it = model_by_agent.find(agent_id); it != model_by_agent.end()) {
            return it->second;
        }
        return {};
    }

    void setAgentModelOverride(const std::string& agent_id,
                               const std::string& model) override {
        model_by_agent[agent_id] = model;
    }

    void setAgentReasoningEffortOverride(const std::string& agent_id,
                                         const std::string& effort) override {
        reasoning_effort_by_agent[agent_id] = effort;
    }
};

} // namespace team_workflow_controller_test_support
