// Mechanical slice from console_shell.cpp — JSON snapshot builders.
// Decouples the heavy nlohmann/json template instantiation from the
// console-shell run loop. Helpers live in console_shell_internal.h.

#include "console_shell.h"

#include "console_shell_internal.h"
#include "app_window.h"                   // toUtf8
#include "app_window_instance_automation_internal.h"
#include "launch_profile_utils.h"         // serializeLaunchProfile
#include "managed_terminal_semantics.h"
#include "platform_utils.h"
#include "team_app_core_terminal.h"       // buildManagedTerminalByAgentPayload
#include "team_types.h"
#include "team_types_helpers.h"           // trimCopy, normalizeWhitespace, sanitizeUtf8, ...
#include "team_workflow_controller.h"     // ctrl_.buildApprovalState

#include <nlohmann/json.hpp>

#include <cstddef>
#include <filesystem>
#include <functional>
#include <string>
#include <vector>

using namespace team_app_internal;

namespace team_app {

namespace {

// Local copy of the same anonymous-namespace helper still defined in
// console_shell.cpp; each translation unit holds its own internal-linkage
// copy. Promote to console_shell_internal if it grows additional users.
std::string utf8PathString(const std::filesystem::path& path) {
    const std::u8string value = path.u8string();
    return std::string(value.begin(), value.end());
}

} // namespace

std::string ConsoleShell::buildSnapshotJson() {
    if (!host_) {
        return R"({"status":"error","msg":"runtime host unavailable"})";
    }
    nlohmann::json snapshot = nlohmann::json::object();
    nlohmann::json statuses = nlohmann::json::object();
    nlohmann::json reasons = nlohmann::json::object();
    nlohmann::json approvals = nlohmann::json::object();
    nlohmann::json desired_profiles = nlohmann::json::object();
    nlohmann::json active_providers = nlohmann::json::object();
    nlohmann::json session_profiles = nlohmann::json::object();
    nlohmann::json tree_agents = nlohmann::json::array();
    nlohmann::json tree_children_by_agent = nlohmann::json::object();
    nlohmann::json recent_restore_sessions = nlohmann::json::array();
    nlohmann::json pending_resume_agents = nlohmann::json::array();

    std::vector<const TreeAgent*> flat_agents;
    flattenTreeAgents(wf_->tree_agents, flat_agents);
    std::vector<std::string> agent_ids;
    agent_ids.reserve(flat_agents.size());
    for (const TreeAgent* agent : flat_agents) {
        if (!agent) {
            continue;
        }
        agent_ids.push_back(agent->id);
        const LaunchProfile profile = resolvedProfileForAgent(agent->id);
        statuses[agent->id] = agentDerivedVisibleStatus(agent->id);
        reasons[agent->id] = agentVisibleStatusReason(agent->id);
        approvals[agent->id] = ctrl_.buildApprovalState(agent->id);
        desired_profiles[agent->id] = serializeLaunchProfile(profile);
        session_profiles[agent->id] = serializeLaunchProfile(profile);
        active_providers[agent->id] = providerNameForAgent(agent->id, profile);
    }
    const nlohmann::json managed_terminals = buildManagedTerminalSnapshot();
    nlohmann::json managed_terminal_by_agent = buildManagedTerminalByAgentPayload(
        agent_ids,
        managed_terminals,
        [&](const std::string& agent_id) {
            return terminalControlSnapshotForAgent(agent_id, managed_terminals);
        },
        last_terminal_control_action_by_agent_);

    std::function<void(const TreeAgent&)> append_tree_children =
        [&](const TreeAgent& agent) {
        nlohmann::json child_ids = nlohmann::json::array();
        for (const auto& child : agent.children) {
            child_ids.push_back(child.id);
            append_tree_children(child);
        }
        tree_children_by_agent[agent.id] = std::move(child_ids);
    };
    std::function<nlohmann::json(const TreeAgent&)> snapshot_tree_json =
        [&](const TreeAgent& agent) -> nlohmann::json {
        nlohmann::json payload = {
            {"id", agent.id},
            {"label", toUtf8(agent.label)},
            {"role", agent.role},
            {"status", agent.status},
            {"children", nlohmann::json::array()},
        };
        for (const auto& child : agent.children) {
            payload["children"].push_back(snapshot_tree_json(child));
        }
        return payload;
    };
    for (const auto& root : wf_->tree_agents) {
        tree_agents.push_back(snapshot_tree_json(root));
        append_tree_children(root);
    }

    for (const auto& entry : wf_->recent_restore_entries) {
        recent_restore_sessions.push_back({
            {"state_path", utf8PathString(entry.state_path)},
            {"run_dir", utf8PathString(entry.run_dir)},
            {"session_id", entry.session_id},
            {"session_title", entry.session_title},
            {"task_excerpt", entry.task_excerpt},
            {"phase", entry.phase},
            {"saved_at", entry.saved_at},
            {"project_path", entry.project_path},
        });
    }
    for (const auto& [agent_id, pending] : wf_->pending_agent_resumes) {
        pending_resume_agents.push_back({
            {"agent_id", agent_id},
            {"detail", pending.detail},
            {"resume_attempts", pending.resume_attempts},
            {"wait_for_network", pending.wait_for_network},
            {"automatic_retry", pending.automatic_retry},
        });
    }

    std::string summary_source = "recent_result_summary";
    std::string summary_text = trimCopy(wf_->recent_result_summary);
    if (summary_text.empty()) {
        summary_text = trimCopy(wf_->validation_result);
        summary_source = "validation_result";
    }
    if (summary_text.empty()) {
        summary_text = trimCopy(wf_->synthesis_result);
        summary_source = "synthesis_result";
    }
    if (summary_text.empty()) {
        for (const auto& [agent_id, text] : wf_->last_completed_response) {
            if (!trimCopy(text).empty()) {
                summary_text = trimCopy(text);
                summary_source = "last_completed_response:" + agent_id;
                break;
            }
        }
    }
    summary_text = normalizeWhitespace(std::move(summary_text));
    bool summary_truncated = summary_text.size() > 280;
    const std::string summary_excerpt =
        summary_truncated ? summary_text.substr(0, 280) : summary_text;

    snapshot["status"] = "ok";
    snapshot["tab"] = 1;
    snapshot["prompt"] = wf_->current_task_utf8;
    snapshot["window_title"] = "Wizard Team App Console";
    snapshot["background_launch_mode"] = true;
    snapshot["selected_agent"] = selected_agent_id_;
    snapshot["selected_terminal_id"] = selected_terminal_agent_id_;
    snapshot["terminal_tab_count"] = countTreeAgents(wf_->tree_agents);
    snapshot["terminal_show_low_signal"] = terminal_show_low_signal_;
    snapshot["automation_prefix"] = automation_prefix_;
    snapshot["artifact_dir"] = utf8PathString(artifact_dir_);
    snapshot["cmd_path"] = utf8PathString(automation_cmd_path_);
    snapshot["resp_path"] = utf8PathString(automation_resp_path_);
    snapshot["run_artifact_dir"] = utf8PathString(run_artifact_dir_);
    snapshot["run_log_path"] = utf8PathString(run_log_path_);
    snapshot["restore_state_path"] = utf8PathString(restore_state_path_);
    snapshot["session_title"] = wf_->session_title;
    snapshot["task"] = wf_->current_task_utf8;
    snapshot["phase"] = currentPhaseLabel();
    snapshot["team_mode"] = teamRunModeWireValue(wf_->run_mode);
    snapshot["agents"] = countTreeAgents(wf_->tree_agents);
    snapshot["project_scan_status"] = wf_->project_scan_status;
    snapshot["project_scan_error"] = wf_->project_scan_error;
    snapshot["project_summary"] = wf_->project_summary;
    snapshot["local_environment_note"] = wf_->local_environment_note;
    snapshot["project_path"] = wf_->target_project_path;
    snapshot["mcp_status"] = wf_->mcp_status;
    snapshot["mcp_detail"] = wf_->mcp_detail;
    snapshot["trust_status"] = wf_->trust_status;
    snapshot["pending_trust_project"] = wf_->pending_trust_project;
    snapshot["network_available"] = wf_->network_available;
    snapshot["simple_execution_agent"] = wf_->simple_execution_agent;
    snapshot["simple_supervisor_agent"] = wf_->simple_supervisor_agent;
    snapshot["session_id"] = wf_->session_id;
    snapshot["default_provider"] = providerNameForAgent("erasmus", default_profile_);
    snapshot["active_provider_by_agent"] = std::move(active_providers);
    snapshot["last_completed_response_by_agent"] = wf_->last_completed_response;
    snapshot["agent_status_by_agent"] = std::move(statuses);
    snapshot["agent_status_reason_by_agent"] = std::move(reasons);
    snapshot["managed_terminal_by_agent"] = std::move(managed_terminal_by_agent);
    snapshot["agent_approval_state_by_agent"] = std::move(approvals);
    snapshot["desired_launch_profile_by_agent"] = std::move(desired_profiles);
    snapshot["session_launch_profile_by_agent"] = std::move(session_profiles);
    snapshot["tree_agents"] = std::move(tree_agents);
    snapshot["tree_children_by_agent"] = std::move(tree_children_by_agent);
    snapshot["recent_restore_sessions"] = std::move(recent_restore_sessions);
    snapshot["pending_resume_agents"] = std::move(pending_resume_agents);
    snapshot["pending_resumes"] = wf_->pending_agent_resumes.size();
    const std::size_t visible_worker_count = visiblePrimaryWorkerCountFromTree(tree_agents);
    const std::size_t visible_workers_done = visibleCompletedWorkerCountFromStatuses(statuses);
    snapshot["task_state"] = {
        {"phase", currentPhaseLabel()},
        {"run_mode", teamRunModeWireValue(wf_->run_mode)},
        {"task", wf_->current_task_utf8},
        {"active_worker_count", visible_worker_count > 0 ? visible_worker_count : static_cast<std::size_t>(wf_->active_worker_count)},
        {"workers_done", visible_workers_done > 0 ? visible_workers_done : static_cast<std::size_t>(wf_->workers_done)},
        {"workers_errored", wf_->workers_errored},
        {"pending_resumes", wf_->pending_agent_resumes.size()},
        {"review_round", wf_->review_round},
        {"oversight_round", wf_->oversight_round},
        {"ready_workstreams", wf_->inspection_state.ready_workstream_ids.size()},
        {"waiting_workstreams", wf_->inspection_state.waiting_workstream_ids.size()},
        {"blocked_workstreams", wf_->inspection_state.blocked_workstream_ids.size()},
    };
    snapshot["health"] = {
        {"network_available", wf_->network_available},
        {"network_probe_failures", wf_->network_probe_failures},
        {"had_agent_errors", wf_->had_agent_errors},
        {"pending_resumes", wf_->pending_agent_resumes.size()},
        {"control_plane_heartbeat_ts", wf_->inspection_state.last_control_plane_heartbeat_tick},
        {"control_plane_wait_reason", wf_->inspection_state.last_wait_reason},
    };
    snapshot["inspection_state"] = {
        {"last_snapshot_tick", wf_->inspection_state.last_snapshot_tick},
        {"last_scheduler_tick", wf_->inspection_state.last_scheduler_tick},
        {"last_control_plane_heartbeat_tick",
         wf_->inspection_state.last_control_plane_heartbeat_tick},
        {"snapshot_stale", wf_->inspection_state.snapshot_stale},
        {"active_intervention_id", sanitizeUtf8(wf_->inspection_state.active_intervention_id)},
        {"queued_follow_up_ids", wf_->inspection_state.queued_follow_up_ids},
        {"ready_workstream_ids", wf_->inspection_state.ready_workstream_ids},
        {"waiting_workstream_ids", wf_->inspection_state.waiting_workstream_ids},
        {"blocked_workstream_ids", wf_->inspection_state.blocked_workstream_ids},
        {"last_wait_reason", sanitizeUtf8(wf_->inspection_state.last_wait_reason)},
    };
    snapshot["result_summary"] = {
        {"short_text", summary_excerpt},
        {"source", summary_source},
        {"truncated", summary_truncated},
    };
    return snapshot.dump();
}

std::string ConsoleShell::buildLightweightSnapshotJson() {
    if (!host_) {
        return R"({"status":"error","msg":"runtime host unavailable"})";
    }

    nlohmann::json statuses = nlohmann::json::object();
    nlohmann::json reasons = nlohmann::json::object();
    nlohmann::json active_providers = nlohmann::json::object();
    nlohmann::json pending_resume_agents = nlohmann::json::array();
    nlohmann::json recent_restore_sessions = nlohmann::json::array();
    nlohmann::json tree_agents = nlohmann::json::array();
    nlohmann::json tree_children_by_agent = nlohmann::json::object();

    std::vector<const TreeAgent*> flat_agents;
    flattenTreeAgents(wf_->tree_agents, flat_agents);
    std::vector<std::string> agent_ids;
    agent_ids.reserve(flat_agents.size());
    for (const TreeAgent* agent : flat_agents) {
        if (!agent) {
            continue;
        }
        agent_ids.push_back(agent->id);
        const LaunchProfile profile = resolvedProfileForAgent(agent->id);
        statuses[agent->id] = agentDerivedVisibleStatus(agent->id);
        reasons[agent->id] = agentVisibleStatusReason(agent->id);
        active_providers[agent->id] = providerNameForAgent(agent->id, profile);
    }
    const nlohmann::json managed_terminals = buildManagedTerminalSnapshot();
    nlohmann::json managed_terminal_by_agent = buildManagedTerminalByAgentPayload(
        agent_ids,
        managed_terminals,
        [&](const std::string& agent_id) {
            return terminalControlSnapshotForAgent(agent_id, managed_terminals);
        },
        last_terminal_control_action_by_agent_);
    std::function<void(const TreeAgent&)> append_tree_children =
        [&](const TreeAgent& agent) {
        nlohmann::json child_ids = nlohmann::json::array();
        for (const auto& child : agent.children) {
            child_ids.push_back(child.id);
            append_tree_children(child);
        }
        tree_children_by_agent[agent.id] = std::move(child_ids);
    };
    std::function<nlohmann::json(const TreeAgent&)> snapshot_tree_json =
        [&](const TreeAgent& agent) -> nlohmann::json {
        nlohmann::json payload = {
            {"id", agent.id},
            {"label", toUtf8(agent.label)},
            {"role", agent.role},
            {"status", agentDerivedVisibleStatus(agent.id)},
            {"children", nlohmann::json::array()},
        };
        for (const auto& child : agent.children) {
            payload["children"].push_back(snapshot_tree_json(child));
        }
        return payload;
    };
    for (const auto& root : wf_->tree_agents) {
        tree_agents.push_back(snapshot_tree_json(root));
        append_tree_children(root);
    }
    for (const auto& [agent_id, _] : wf_->pending_agent_resumes) {
        pending_resume_agents.push_back(agent_id);
    }
    for (const auto& entry : wf_->recent_restore_entries) {
        recent_restore_sessions.push_back({
            {"session_title", entry.session_title},
            {"path", utf8PathString(entry.state_path)},
            {"saved_at", entry.saved_at},
        });
    }

    nlohmann::json snapshot = nlohmann::json::object();
    snapshot["status"] = "ok";
    snapshot["tab"] = 1;
    snapshot["selected_agent"] = selected_agent_id_;
    snapshot["selected_terminal_id"] = selected_terminal_agent_id_;
    snapshot["terminal_tab_count"] = countTreeAgents(wf_->tree_agents);
    snapshot["automation_prefix"] = automation_prefix_;
    snapshot["artifact_dir"] = utf8PathString(artifact_dir_);
    snapshot["run_artifact_dir"] = utf8PathString(run_artifact_dir_);
    snapshot["run_log_path"] = utf8PathString(run_log_path_);
    snapshot["restore_state_path"] = utf8PathString(restore_state_path_);
    snapshot["session_title"] = wf_->session_title;
    snapshot["task"] = wf_->current_task_utf8;
    snapshot["phase"] = currentPhaseLabel();
    snapshot["team_mode"] = teamRunModeWireValue(wf_->run_mode);
    snapshot["agents"] = countTreeAgents(wf_->tree_agents);
    snapshot["session_id"] = wf_->session_id;
    snapshot["project_path"] = wf_->target_project_path;
    snapshot["default_profile"] = serializeLaunchProfile(default_profile_);
    snapshot["default_provider"] = providerNameForAgent("erasmus", default_profile_);
    snapshot["fenrus_launcher_selection"] =
        fenrus_launcher_override_
            ? launchPresetNamePortable(*fenrus_launcher_override_)
            : std::string("default");
    snapshot["fenrus_launcher_follows_shared_profile"] =
        !fenrus_launcher_override_.has_value();
    snapshot["active_provider_by_agent"] = std::move(active_providers);
    snapshot["recent_restore_sessions"] = std::move(recent_restore_sessions);
    snapshot["pending_resume_agents"] = std::move(pending_resume_agents);
    snapshot["agent_status_by_agent"] = std::move(statuses);
    snapshot["agent_status_reason_by_agent"] = std::move(reasons);
    snapshot["managed_terminal_by_agent"] = std::move(managed_terminal_by_agent);
    snapshot["tree_agents"] = std::move(tree_agents);
    snapshot["tree_children_by_agent"] = std::move(tree_children_by_agent);
    snapshot["pending_resumes"] = wf_->pending_agent_resumes.size();
    const std::size_t visible_worker_count = visiblePrimaryWorkerCountFromTree(snapshot["tree_agents"]);
    const std::size_t visible_workers_done =
        visibleCompletedWorkerCountFromStatuses(snapshot["agent_status_by_agent"]);
    snapshot["task_state"] = {
        {"phase", currentPhaseLabel()},
        {"run_mode", teamRunModeWireValue(wf_->run_mode)},
        {"task", wf_->current_task_utf8},
        {"active_worker_count", visible_worker_count > 0 ? visible_worker_count : static_cast<std::size_t>(wf_->active_worker_count)},
        {"workers_done", visible_workers_done > 0 ? visible_workers_done : static_cast<std::size_t>(wf_->workers_done)},
        {"workers_errored", wf_->workers_errored},
        {"pending_resumes", wf_->pending_agent_resumes.size()},
    };
    snapshot["health"] = {
        {"network_available", wf_->network_available},
        {"network_probe_failures", wf_->network_probe_failures},
        {"had_agent_errors", wf_->had_agent_errors},
        {"pending_resumes", wf_->pending_agent_resumes.size()},
        {"control_plane_heartbeat_ts", wf_->inspection_state.last_control_plane_heartbeat_tick},
        {"control_plane_wait_reason", wf_->inspection_state.last_wait_reason},
    };
    return snapshot.dump();
}

} // namespace team_app
