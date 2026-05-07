#include "app_window.h"

#include "console_snapshot_merge.h"
#include "launch_profile_utils.h"
#include "managed_terminal_registry.h"
#include "managed_terminal_semantics.h"
#include "runtime_api.h"
#include "session_restore_service.h"
#include "team_app_core_terminal.h"
#include "team_shell_preview.h"
#include "team_workflow_controller.h"
#include "team_workflow_state.h"

#include <windows.h>

#include <algorithm>
#include <cstdint>
#include <filesystem>
#include <functional>
#include <mutex>
#include <sstream>
#include <string>
#include <string_view>
#include <vector>

#include <nlohmann/json.hpp>

using namespace team_app;

namespace {

using json = nlohmann::json;
using team_app::countTreeAgents;
using team_app::flattenTreeAgents;
using team_app::isEranaId;
using team_app::isPrimaryWorkerId;
using team_app::startsWith;
using team_app::trimCopy;
using team_app::TreeAgent;

std::string utf8PathString(const std::filesystem::path& path) {
    const std::u8string value = path.u8string();
    return std::string(value.begin(), value.end());
}

std::wstring controlText(HWND hwnd) {
    int len = GetWindowTextLengthW(hwnd);
    if (len <= 0) {
        return {};
    }
    std::wstring text(static_cast<size_t>(len + 1), L'\0');
    int written = GetWindowTextW(hwnd, text.data(), len + 1);
    text.resize(static_cast<size_t>(std::max(written, 0)));
    return text;
}

std::string wideToUtf8Local(const std::wstring& text) {
    if (text.empty()) {
        return {};
    }
    int len = WideCharToMultiByte(CP_UTF8, 0, text.c_str(), -1, nullptr, 0, nullptr, nullptr);
    if (len <= 0) {
        return {};
    }
    std::string buffer(static_cast<size_t>(len), '\0');
    WideCharToMultiByte(CP_UTF8, 0, text.c_str(), -1, buffer.data(), len, nullptr, nullptr);
    buffer.resize(static_cast<size_t>(std::max(len - 1, 0)));
    return buffer;
}

bool isEmptyWorkflowSummaryPlaceholder(const std::string& text) {
    const std::string trimmed = trimCopy(text);
    return trimmed.find("No worker completion summary was captured") != std::string::npos;
}

std::string jsonStringValueOr(const json& payload,
                              std::string_view key,
                              const std::string& fallback = std::string()) {
    const auto it = payload.find(std::string(key));
    if (it == payload.end()) {
        return fallback;
    }
    if (it->is_string()) {
        return trimCopy(it->get<std::string>());
    }
    if (it->is_boolean()) {
        return it->get<bool>() ? "true" : "false";
    }
    if (it->is_number()) {
        return it->dump();
    }
    return fallback;
}

nlohmann::json jsonObjectValueOr(const json& payload,
                                 std::string_view key) {
    const auto it = payload.find(std::string(key));
    if (it != payload.end() && it->is_object()) {
        return *it;
    }
    return nlohmann::json::object();
}

nlohmann::json jsonArrayValueOr(const json& payload,
                                std::string_view key) {
    const auto it = payload.find(std::string(key));
    if (it != payload.end() && it->is_array()) {
        return *it;
    }
    return nlohmann::json::array();
}

json normalizeConsoleSnapshotForUi(const json& snapshot) {
    if (!snapshot.is_object()) {
        return json::object();
    }

    json normalized = json::object();
    const std::initializer_list<const char*> passthrough_keys = {
        "phase",
        "team_mode",
        "task",
        "project_scan_status",
        "project_scan_error",
        "project_summary",
        "local_environment_note",
        "session_title",
        "project_path",
        "mcp_status",
        "mcp_detail",
        "trust_status",
        "pending_trust_project",
        "network_available",
        "simple_execution_agent",
        "simple_supervisor_agent",
        "session_id",
        "default_provider",
        "active_provider_by_agent",
        "last_completed_response_by_agent",
        "default_profile",
        "fenrus_launcher_selection",
        "fenrus_launcher_follows_shared_profile",
        "open_incident_count",
        "agent_status_reason_by_agent",
        "agent_status_by_agent",
        "agent_approval_state_by_agent",
        "recent_restore_sessions",
        "restore_refs",
        "task_state",
        "health",
        "result_summary",
        "tree_agents",
        "tree_children_by_agent",
        "desired_launch_profile_by_agent",
        "session_launch_profile_by_agent",
        "selected_agent",
        "selected_terminal_id",
        "terminal_show_low_signal",
    };
    for (const char* key : passthrough_keys) {
        if (const auto it = snapshot.find(key); it != snapshot.end()) {
            normalized[key] = *it;
        }
    }
    return normalized;
}

void appendTreeChildrenByAgent(const TreeAgent& agent, json& children_by_agent) {
    json child_ids = json::array();
    for (const auto& child : agent.children) {
        child_ids.push_back(child.id);
        appendTreeChildrenByAgent(child, children_by_agent);
    }
    children_by_agent[agent.id] = std::move(child_ids);
}

std::string sessionBackendName(SessionBackend backend) {
    switch (backend) {
    case SessionBackend::ConPty:
        return "pty";
    case SessionBackend::StreamJson:
        return "stream_json";
    case SessionBackend::LegacyPipe:
    default:
        return "legacy";
    }
}

LaunchProfile normalizeLaunchProfileForTeamApp(LaunchProfile profile) {
    return normalizeLaunchProfileDefaultsPortable(std::move(profile));
}

std::string providerNameForAgent(std::string_view agent_id, const LaunchProfile& profile) {
    if (isEranaId(agent_id)) {
        return "gemini";
    }
    return launchPresetName(profile.preset);
}

json launchProfileToJson(const LaunchProfile& profile) {
    LaunchProfile normalized = normalizeLaunchProfileForTeamApp(profile);
    return json{
        {"preset", launchPresetName(normalized.preset)},
        {"use_default", normalized.use_default},
        {"follow_default_launcher", normalized.follow_default_launcher},
        {"command", normalized.command},
        {"args", normalized.args},
        {"model", normalized.model},
        {"reasoning_effort", normalized.reasoning_effort},
        {"cwd", normalized.cwd},
        {"dangerous_mode", normalized.dangerous_mode},
        {"interactive_backend", sessionBackendName(normalized.interactive_backend)},
        {"wizard_bridge_mode", wizardBridgeModeNamePortable(normalized.wizard_bridge_mode)},
    };
}

std::string persistedTranscriptForAgent(const TeamWorkflowState& wf, const std::string& agent_id) {
    if (agent_id.empty()) {
        return {};
    }

    if (auto it = wf.last_completed_response.find(agent_id);
        it != wf.last_completed_response.end() && !trimCopy(it->second).empty()) {
        return it->second;
    }

    if (agent_id == "erasmus" && !trimCopy(wf.erasmus_history).empty()) {
        return wf.erasmus_history;
    }
    if (agent_id == "fenrus" && !trimCopy(wf.fenrus_history).empty()) {
        return wf.fenrus_history;
    }

    return {};
}

bool transcriptHasMeaningfulAgentOutput(const std::string& transcript) {
    std::istringstream lines(transcript);
    for (std::string line; std::getline(lines, line);) {
        line = trimCopy(line);
        if (line.empty()) {
            continue;
        }
        if (startsWith(line, "[Team App]") || startsWith(line, "[Codex]")) {
            continue;
        }
        return true;
    }
    return false;
}

} // namespace

std::string AppWindow::buildAgentTranscript(const std::string& agent_id) const {
    if (agent_id.empty()) {
        return {};
    }
    const std::string persisted = persistedTranscriptForAgent(*wf_, agent_id);
    if (console_wrapper_mode_) {
        auto remote_it = remote_terminal_snapshots_.find(agent_id);
        if (remote_it != remote_terminal_snapshots_.end() && !trimCopy(remote_it->second).empty()) {
            if (!trimCopy(persisted).empty() &&
                !transcriptHasMeaningfulAgentOutput(remote_it->second)) {
                return persisted;
            }
            return remote_it->second;
        }
        std::string snapshot_status;
        std::string snapshot_reason;
        if (trimCopy(persisted).empty() && !console_last_snapshot_payload_.empty()) {
            const auto remote_snapshot =
                nlohmann::json::parse(console_last_snapshot_payload_, nullptr, false);
            if (remote_snapshot.is_object()) {
                if (const auto it = remote_snapshot.find("last_completed_response_by_agent");
                    it != remote_snapshot.end() && it->is_object()) {
                    if (const auto completed_it = it->find(agent_id);
                        completed_it != it->end() && completed_it->is_string()) {
                        const std::string completed = completed_it->get<std::string>();
                        if (!trimCopy(completed).empty()) {
                            return completed;
                        }
                    }
                }
                if (const auto it = remote_snapshot.find("agent_status_by_agent");
                    it != remote_snapshot.end() && it->is_object()) {
                    if (const auto status = it->find(agent_id);
                        status != it->end() && status->is_string()) {
                        snapshot_status = status->get<std::string>();
                    }
                }
                if (const auto it = remote_snapshot.find("agent_status_reason_by_agent");
                    it != remote_snapshot.end() && it->is_object()) {
                    if (const auto reason = it->find(agent_id);
                        reason != it->end() && reason->is_string()) {
                        snapshot_reason = reason->get<std::string>();
                    }
                }
            }
        }
        const auto status_it = remote_status_by_agent_.find(agent_id);
        if (trimCopy(persisted).empty() &&
            (status_it != remote_status_by_agent_.end() || !trimCopy(snapshot_status).empty())) {
            const std::string status =
                status_it != remote_status_by_agent_.end() ? status_it->second : snapshot_status;
            std::ostringstream out;
            out << "Agent " << agent_id << " is " << status << ".\n";
            if (const auto reason_it = remote_status_reason_by_agent_.find(agent_id);
                reason_it != remote_status_reason_by_agent_.end() &&
                !trimCopy(reason_it->second).empty()) {
                out << "Reason: " << reason_it->second << "\n";
            } else if (!trimCopy(snapshot_reason).empty()) {
                out << "Reason: " << snapshot_reason << "\n";
            }
            out << "Waiting for first terminal output from the live worker.";
            return out.str();
        }
        return persisted;
    }
    // Concatenate output from ALL processes for this agent (not just the latest).
    // Legacy pipe creates a separate process per prompt, and oversight prompts can
    // push the synthesis/work process out of the "latest" slot.  Showing the full
    // history is both more correct and more useful for the terminal viewer.
    std::string combined;
    for (auto* proc : const_cast<AgentManager&>(agents_).getAll()) {
        if (!proc || resolveAgentIdForProcess(proc->id) != agent_id) {
            continue;
        }
        std::lock_guard lock(proc->outputMutex);
        if (proc->outputBuffer.empty()) {
            continue;
        }
        if (!combined.empty()) {
            combined += "\n";
        }
        combined += proc->outputBuffer;
    }
    if (!trimCopy(combined).empty()) {
        if (!trimCopy(persisted).empty() &&
            !transcriptHasMeaningfulAgentOutput(combined)) {
            return persisted;
        }
        return combined;
    }
    return persisted;
}

std::string AppWindow::buildWrapperShellSnapshot() const {
    nlohmann::json snapshot = nlohmann::json::object();
    if (console_pending_snapshot_dirty_ && console_pending_snapshot_.is_object()) {
        snapshot = console_pending_snapshot_;
    } else {
        try {
            if (!trimCopy(console_last_snapshot_payload_).empty()) {
                snapshot = nlohmann::json::parse(console_last_snapshot_payload_);
            }
        } catch (...) {
            snapshot = nlohmann::json::object();
        }
    }
    if (!snapshot.is_object()) {
        snapshot = nlohmann::json::object();
    }

    const auto nested_string = [&](std::string_view object_key,
                                   std::string_view field_key,
                                   const std::string& fallback = std::string()) {
        const auto outer_it = snapshot.find(std::string(object_key));
        if (outer_it != snapshot.end() && outer_it->is_object()) {
            const auto inner_it = outer_it->find(std::string(field_key));
            if (inner_it != outer_it->end() && inner_it->is_string()) {
                return inner_it->get<std::string>();
            }
        }
        return fallback;
    };
    const auto first_tree_agent_id = [&](const nlohmann::json& tree_agents) -> std::string {
        if (!tree_agents.is_array()) {
            return {};
        }
        std::function<std::string(const nlohmann::json&)> walk =
            [&](const nlohmann::json& node) -> std::string {
            if (!node.is_object()) {
                return {};
            }
            const std::string id = jsonStringValueOr(node, "id");
            if (!trimCopy(id).empty()) {
                return id;
            }
            const auto child_it = node.find("children");
            if (child_it != node.end() && child_it->is_array()) {
                for (const auto& child : *child_it) {
                    const std::string child_id = walk(child);
                    if (!trimCopy(child_id).empty()) {
                        return child_id;
                    }
                }
            }
            return {};
        };
        for (const auto& node : tree_agents) {
            const std::string id = walk(node);
            if (!trimCopy(id).empty()) {
                return id;
            }
        }
        return {};
    };
    const auto remote_string = [&](std::string_view key,
                                   const std::string& fallback = std::string()) {
        const auto it = snapshot.find(std::string(key));
        if (it != snapshot.end() && it->is_string()) {
            const std::string value = trimCopy(it->get<std::string>());
            if (!value.empty()) {
                return value;
            }
        }
        return fallback;
    };
    const auto number_or = [&](std::string_view key, std::size_t fallback) {
        const auto it = snapshot.find(std::string(key));
        if (it == snapshot.end()) {
            return fallback;
        }
        if (it->is_number_unsigned()) {
            return static_cast<std::size_t>(it->get<std::uint64_t>());
        }
        if (it->is_number_integer()) {
            const auto value = it->get<std::int64_t>();
            return value >= 0 ? static_cast<std::size_t>(value) : fallback;
        }
        return fallback;
    };

    nlohmann::json statuses = jsonObjectValueOr(snapshot, "agent_status_by_agent");
    nlohmann::json reasons = jsonObjectValueOr(snapshot, "agent_status_reason_by_agent");
    nlohmann::json approvals = jsonObjectValueOr(snapshot, "agent_approval_state_by_agent");
    nlohmann::json desired_profiles =
        jsonObjectValueOr(snapshot, "desired_launch_profile_by_agent");
    nlohmann::json tree_agents = jsonArrayValueOr(snapshot, "tree_agents");
    nlohmann::json tree_children_by_agent =
        jsonObjectValueOr(snapshot, "tree_children_by_agent");
    const bool remote_has_live_tree = tree_agents.is_array() && !tree_agents.empty();
    const bool remote_has_live_statuses = statuses.is_object() && !statuses.empty();
    const bool prefer_remote_runtime_state = remote_has_live_tree || remote_has_live_statuses;
    const auto visible_primary_worker_count = [&](const nlohmann::json& status_map,
                                                  const nlohmann::json& children_by_agent) {
        std::size_t count = 0;
        if (children_by_agent.is_object()) {
            const auto erasmus_it = children_by_agent.find("erasmus");
            if (erasmus_it != children_by_agent.end() && erasmus_it->is_array()) {
                for (const auto& child : *erasmus_it) {
                    if (child.is_string() && isPrimaryWorkerId(child.get<std::string>())) {
                        ++count;
                    }
                }
            }
        }
        if (count > 0) {
            return count;
        }
        if (status_map.is_object()) {
            for (auto it = status_map.begin(); it != status_map.end(); ++it) {
                if (isPrimaryWorkerId(it.key())) {
                    ++count;
                }
            }
        }
        return count;
    };
    const auto visible_workers_done = [&](const nlohmann::json& status_map) {
        std::size_t done = 0;
        if (!status_map.is_object()) {
            return done;
        }
        for (auto it = status_map.begin(); it != status_map.end(); ++it) {
            if (!isPrimaryWorkerId(it.key()) || !it.value().is_string()) {
                continue;
            }
            const std::string status = trimCopy(it.value().get<std::string>());
            if (status == "done" || status == "complete") {
                ++done;
            }
        }
        return done;
    };

    std::vector<const TreeAgent*> flat_agents;
    flattenTreeAgents(wf_->tree_agents, flat_agents);
    std::vector<std::string> agent_ids;
    agent_ids.reserve(flat_agents.size());
    for (const TreeAgent* agent : flat_agents) {
        if (!agent) {
            continue;
        }
        agent_ids.push_back(agent->id);
        if (!prefer_remote_runtime_state || !statuses.contains(agent->id)) {
            statuses[agent->id] = derivedVisibleStatus(agent->id);
        }
        if (!prefer_remote_runtime_state || !reasons.contains(agent->id)) {
            reasons[agent->id] = buildAgentStatusReason(agent->id);
        }
        if (!prefer_remote_runtime_state || !approvals.contains(agent->id)) {
            approvals[agent->id] = buildApprovalState(agent->id);
        }
        if (!prefer_remote_runtime_state || !desired_profiles.contains(agent->id)) {
            desired_profiles[agent->id] = launchProfileToJson(profileForAgent(agent->id));
        }
    }
    std::function<json(const TreeAgent&)> snapshot_tree_json =
        [&](const TreeAgent& agent) -> json {
        const auto remote_it = remote_status_by_agent_.find(agent.id);
        json payload = {
            {"id", agent.id},
            {"label", wideToUtf8Local(agent.label)},
            {"role", agent.role},
            {"status",
             remote_it != remote_status_by_agent_.end() &&
                     !trimCopy(remote_it->second).empty()
                 ? remote_it->second
                 : agent.status},
            {"children", json::array()},
        };
        for (const auto& child : agent.children) {
            payload["children"].push_back(snapshot_tree_json(child));
        }
        return payload;
    };
    if (!prefer_remote_runtime_state) {
        for (const auto& root : wf_->tree_agents) {
            tree_agents.push_back(snapshot_tree_json(root));
            appendTreeChildrenByAgent(root, tree_children_by_agent);
        }
    }

    snapshot["status"] = "ok";
    snapshot["tab"] = current_tab_;
    snapshot["prompt"] = toUtf8(controlText(chat_input_));
    snapshot["window_title"] = toUtf8(controlText(hwnd_));
    snapshot["background_launch_mode"] = background_launch_mode_;
    const std::string first_terminal_candidate =
        !terminal_tab_order_.empty()
            ? terminal_tab_order_.front()
            : (!trimCopy(first_tree_agent_id(tree_agents)).empty()
                   ? first_tree_agent_id(tree_agents)
                   : (!statuses.empty() && statuses.begin().value().is_string()
                          ? statuses.begin().key()
                          : std::string{}));
    const unsigned long long now =
        static_cast<unsigned long long>(GetTickCount64());
    const std::string automation_console_selection =
        now <= automation_terminal_selection_lock_until_tick_
            ? trimCopy(automation_terminal_selection_lock_)
            : std::string{};
    const std::string effective_selected_agent =
        !automation_console_selection.empty()
            ? automation_console_selection
            : (!trimCopy(selected_agent_id_).empty()
            ? selected_agent_id_
            : first_terminal_candidate);
    const std::string effective_selected_terminal =
        !automation_console_selection.empty()
            ? automation_console_selection
            : (!trimCopy(selected_terminal_agent_id_).empty()
            ? selected_terminal_agent_id_
            : (!effective_selected_agent.empty()
                   ? effective_selected_agent
                   : first_terminal_candidate));
    snapshot["selected_agent"] = effective_selected_agent;
    snapshot["selected_terminal_id"] = effective_selected_terminal;
    snapshot["terminal_tab_count"] = number_or(
        "terminal_tab_count",
        terminal_tab_order_.empty() ? statuses.size() : terminal_tab_order_.size());
    snapshot["terminal_show_low_signal"] = terminal_show_low_signal_;
    snapshot["automation_prefix"] = automation_prefix_;
    snapshot["artifact_dir"] = utf8PathString(artifact_dir_);
    snapshot["cmd_path"] = utf8PathString(automation_cmd_path_);
    snapshot["resp_path"] = utf8PathString(automation_resp_path_);
    const std::string run_artifact_u8 = utf8PathString(run_artifact_dir_);
    snapshot["run_artifact_dir"] = nested_string(
        "restore_refs",
        "run_artifact_dir",
        run_artifact_u8);
    const std::string run_log_u8 = utf8PathString(run_log_path_);
    snapshot["run_log_path"] = nested_string(
        "restore_refs",
        "run_log_path",
        run_log_u8);
    const std::string restore_state_u8 = utf8PathString(restore_state_path_);
    snapshot["restore_state_path"] = nested_string(
        "restore_refs",
        "restore_state_path",
        restore_state_u8);
    snapshot["session_title"] = remote_string("session_title", wf_->session_title);
    snapshot["task"] = remote_string("task", wf_->current_task_utf8);
    snapshot["phase"] = remote_string("phase", currentPhaseLabel());
    snapshot["team_mode"] = remote_string("team_mode", teamRunModeWireValue(wf_->run_mode));
    snapshot["session_id"] = remote_string("session_id", wf_->session_id);
    snapshot["project_path"] = remote_string("project_path", wf_->target_project_path);
    snapshot["agents"] = number_or(
        "agents",
        countTreeAgents(wf_->tree_agents) == 0 ? statuses.size() : countTreeAgents(wf_->tree_agents));
    snapshot["sidebar_art_enabled"] = sidebar_art_ != nullptr;
    snapshot["sidebar_art_frame"] = sidebar_art_frame_;
    snapshot["pending_resume_agents"] = nlohmann::json::array();
    snapshot["agent_status_by_agent"] = std::move(statuses);
    snapshot["agent_status_reason_by_agent"] = std::move(reasons);
    const nlohmann::json managed_terminals = buildManagedTerminalSnapshot();
    nlohmann::json managed_terminal_by_agent = buildManagedTerminalByAgentPayload(
        agent_ids,
        managed_terminals,
        [&](const std::string& agent_id) {
            return terminalControlSnapshotForAgent(agent_id, managed_terminals);
        },
        last_terminal_control_action_by_agent_);
    snapshot["managed_terminal_by_agent"] = std::move(managed_terminal_by_agent);
    snapshot["agent_approval_state_by_agent"] = std::move(approvals);
    snapshot["desired_launch_profile_by_agent"] = std::move(desired_profiles);
    snapshot["tree_agents"] = std::move(tree_agents);
    snapshot["tree_children_by_agent"] = std::move(tree_children_by_agent);

    nlohmann::json inspection_state = jsonObjectValueOr(snapshot, "inspection_state");
    inspection_state["snapshot_stale"] =
        console_snapshot_stale_ || !console_runtime_connected_;
    inspection_state["last_snapshot_tick"] = console_last_successful_sync_tick_;
    snapshot["inspection_state"] = inspection_state;

    nlohmann::json health = jsonObjectValueOr(snapshot, "health");
    const std::size_t pending_resumes = wf_->pending_agent_resumes.size();
    for (const auto& [agent_id, _] : wf_->pending_agent_resumes) {
        snapshot["pending_resume_agents"].push_back(agent_id);
    }
    health["pending_resumes"] = pending_resumes;
    health["console_runtime_connected"] = console_runtime_connected_;
    health["console_snapshot_stale"] =
        console_snapshot_stale_ || !console_runtime_connected_;
    health["console_transport_paths_ready"] =
        !console_runtime_cmd_path_.empty() && !console_runtime_resp_path_.empty();
    health["console_inspect_inflight"] = console_inspect_inflight_;
    health["console_last_inspect_status"] = console_last_inspect_status_;
    health["console_last_inspect_error"] = console_last_inspect_error_;
    health["console_last_inspect_result_tick"] = console_last_inspect_result_tick_;
    health["console_runtime_pid"] = console_runtime_pid_;
    snapshot["health"] = health;

    nlohmann::json task_state = jsonObjectValueOr(snapshot, "task_state");
    task_state["phase"] = remote_string("phase", currentPhaseLabel());
    task_state["run_mode"] = remote_string("team_mode", teamRunModeWireValue(wf_->run_mode));
    task_state["task"] = remote_string("task", wf_->current_task_utf8);
    const std::size_t visible_worker_count =
        visible_primary_worker_count(snapshot["agent_status_by_agent"], snapshot["tree_children_by_agent"]);
    const std::size_t visible_done_count = visible_workers_done(snapshot["agent_status_by_agent"]);
    if (!task_state.contains("active_worker_count") || !task_state["active_worker_count"].is_number_integer() ||
        (visible_worker_count > 0 && static_cast<std::size_t>(task_state.value("active_worker_count", 0)) != visible_worker_count)) {
        task_state["active_worker_count"] = visible_worker_count > 0 ? visible_worker_count : wf_->active_worker_count;
    }
    if (!task_state.contains("workers_done") || !task_state["workers_done"].is_number_integer() ||
        (visible_done_count > 0 && static_cast<std::size_t>(task_state.value("workers_done", 0)) < visible_done_count)) {
        task_state["workers_done"] = visible_done_count > 0 ? visible_done_count : wf_->workers_done;
    }
    if (!task_state.contains("workers_errored") || !task_state["workers_errored"].is_number_integer()) {
        task_state["workers_errored"] = wf_->workers_errored;
    }
    task_state["pending_resumes"] = pending_resumes;
    snapshot["task_state"] = task_state;
    snapshot["pending_resumes"] = pending_resumes;
    return snapshot.dump();
}

std::string AppWindow::buildSnapshot() {
    if (console_wrapper_mode_) {
        return buildWrapperShellSnapshot();
    }
    if (!session_restore_service_ || !runtime_host_) {
        return "{}";
    }
    unsigned long long start_tick = GetTickCount64();
    std::string snapshot = session_restore_service_->buildSnapshot({
        .wf = *wf_,
        .host = *runtime_host_,
        .hwnd_value = reinterpret_cast<uintptr_t>(hwnd_),
        .current_tab = current_tab_,
        .phase_label = currentPhaseLabel(),
        .prompt_text = toUtf8(controlText(chat_input_)),
        .window_title = toUtf8(controlText(hwnd_)),
        .background_launch_mode = background_launch_mode_,
        .team_plan_path = teamPlanPath(),
        .selected_agent_id = selected_agent_id_,
        .selected_terminal_id = selected_terminal_agent_id_,
        .terminal_tab_count = terminal_tab_order_.size(),
        .terminal_show_low_signal = terminal_show_low_signal_,
        .automation_prefix = automation_prefix_,
        .artifact_dir = artifact_dir_,
        .automation_cmd_path = automation_cmd_path_,
        .automation_resp_path = automation_resp_path_,
        .run_artifact_dir = run_artifact_dir_,
        .run_log_path = run_log_path_,
        .restore_state_path = restore_state_path_,
        .default_profile = default_profile_,
        .fenrus_launcher_override = fenrus_launcher_override_,
        .fenrus_launcher_follows_shared_profile = fenrus_launcher_sync_with_shared_profile_,
        .codex_cli_available = codexCliAvailable(),
        .codex_cli_path = resolveCodexCliPath(),
        .open_incident_count = ctrl_.countOpenStateAuditIssues(),
        .sidebar_art_enabled = sidebar_art_ != nullptr,
        .sidebar_art_frame = sidebar_art_frame_,
        .status_for_agent = [this](const std::string& agent_id, const std::string&) {
            return derivedVisibleStatus(agent_id);
        },
        .profile_for_agent = [this](const std::string& agent_id) { return profileForAgent(agent_id); },
        .provider_for_agent = [](const std::string& agent_id, const LaunchProfile& profile) {
            return providerNameForAgent(agent_id, profile);
        },
        .status_reason_for_agent = [this](const std::string& agent_id) {
            return buildAgentStatusReason(agent_id);
        },
        .recovery_attention_for_agent = [this](const std::string& agent_id) {
            return agentNeedsRecoveryAttention(agent_id);
        },
        .attention_summary_for_agent = [this](const std::string& agent_id) {
            return buildAgentAttentionSummary(agent_id);
        },
        .approval_state_for_agent = [this](const std::string& agent_id) {
            return buildApprovalState(agent_id);
        },
        .launch_profile_to_json = [](const LaunchProfile& profile) {
            return launchProfileToJson(profile);
        },
    });
    nlohmann::json parsed = nlohmann::json::parse(snapshot, nullptr, false);
    if (parsed.is_object()) {
        std::vector<const TreeAgent*> flat_agents;
        flattenTreeAgents(wf_->tree_agents, flat_agents);
        std::vector<std::string> agent_ids;
        agent_ids.reserve(flat_agents.size());
        for (const TreeAgent* agent : flat_agents) {
            if (agent) {
                agent_ids.push_back(agent->id);
            }
        }
        const nlohmann::json managed_terminals = buildManagedTerminalSnapshot();
        nlohmann::json managed_terminal_by_agent = buildManagedTerminalByAgentPayload(
            agent_ids,
            managed_terminals,
            [&](const std::string& agent_id) {
                return terminalControlSnapshotForAgent(agent_id, managed_terminals);
            },
            last_terminal_control_action_by_agent_);
        parsed["managed_terminal_by_agent"] = std::move(managed_terminal_by_agent);
        snapshot = parsed.dump();
    }
    appendUiTraceTiming("snapshot_build", GetTickCount64() - start_tick);
    return snapshot;
}

std::string AppWindow::buildLightweightSnapshotJson() {
    nlohmann::json snapshot = nlohmann::json::object();
    std::vector<std::string> agent_ids;

    if (console_wrapper_mode_) {
        const auto nested_string = [&](std::string_view object_key,
                                       std::string_view field_key,
                                       const std::string& fallback = std::string()) {
            const auto outer_it = snapshot.find(std::string(object_key));
            if (outer_it != snapshot.end() && outer_it->is_object()) {
                const auto inner_it = outer_it->find(std::string(field_key));
                if (inner_it != outer_it->end() && inner_it->is_string()) {
                    return inner_it->get<std::string>();
                }
            }
            return fallback;
        };
        const auto first_tree_agent_id = [&](const nlohmann::json& tree_agents) -> std::string {
            if (!tree_agents.is_array()) {
                return {};
            }
            std::function<std::string(const nlohmann::json&)> walk =
                [&](const nlohmann::json& node) -> std::string {
                if (!node.is_object()) {
                    return {};
                }
                const std::string id = jsonStringValueOr(node, "id");
                if (!trimCopy(id).empty()) {
                    return id;
                }
                const auto child_it = node.find("children");
                if (child_it != node.end() && child_it->is_array()) {
                    for (const auto& child : *child_it) {
                        const std::string child_id = walk(child);
                        if (!trimCopy(child_id).empty()) {
                            return child_id;
                        }
                    }
                }
                return {};
            };
            for (const auto& node : tree_agents) {
                const std::string id = walk(node);
                if (!trimCopy(id).empty()) {
                    return id;
                }
            }
            return {};
        };
        const auto remote_string = [&](std::string_view key,
                                       const std::string& fallback = std::string()) {
            const auto it = snapshot.find(std::string(key));
            if (it != snapshot.end() && it->is_string()) {
                const std::string value = trimCopy(it->get<std::string>());
                if (!value.empty()) {
                    return value;
                }
            }
            return fallback;
        };
        const auto number_or = [&](std::string_view key, std::size_t fallback) {
            const auto it = snapshot.find(std::string(key));
            if (it == snapshot.end()) {
                return fallback;
            }
            if (it->is_number_unsigned()) {
                return static_cast<std::size_t>(it->get<std::uint64_t>());
            }
            if (it->is_number_integer()) {
                const auto value = it->get<std::int64_t>();
                return value >= 0 ? static_cast<std::size_t>(value) : fallback;
            }
            return fallback;
        };
        if (console_pending_snapshot_dirty_ && console_pending_snapshot_.is_object()) {
            snapshot = console_pending_snapshot_;
        } else {
            try {
                if (!trimCopy(console_last_snapshot_payload_).empty()) {
                    snapshot = nlohmann::json::parse(console_last_snapshot_payload_);
                }
            } catch (...) {
                snapshot = nlohmann::json::object();
            }
        }
        if (!snapshot.is_object()) {
            snapshot = nlohmann::json::object();
        }
        snapshot = normalizeConsoleSnapshotForUi(snapshot);
        std::function<void(const std::vector<TreeAgent>&)> append_agent_ids =
            [&](const std::vector<TreeAgent>& agents) {
                for (const auto& agent : agents) {
                    agent_ids.push_back(agent.id);
                    append_agent_ids(agent.children);
                }
            };
        append_agent_ids(wf_->tree_agents);
        const nlohmann::json remote_statuses =
            jsonObjectValueOr(snapshot, "agent_status_by_agent");
        const auto visible_primary_worker_count = [&](const nlohmann::json& status_map,
                                                      const nlohmann::json& tree_agents_payload) {
            std::size_t count = 0;
            if (tree_agents_payload.is_array()) {
                for (const auto& root : tree_agents_payload) {
                    if (!root.is_object() || root.value("id", std::string{}) != "erasmus") {
                        continue;
                    }
                    const auto children_it = root.find("children");
                    if (children_it == root.end() || !children_it->is_array()) {
                        continue;
                    }
                    for (const auto& child : *children_it) {
                        if (child.is_object() && isPrimaryWorkerId(child.value("id", std::string{}))) {
                            ++count;
                        }
                    }
                }
            }
            if (count > 0) {
                return count;
            }
            if (status_map.is_object()) {
                for (auto it = status_map.begin(); it != status_map.end(); ++it) {
                    if (isPrimaryWorkerId(it.key())) {
                        ++count;
                    }
                }
            }
            return count;
        };
        const auto visible_workers_done = [&](const nlohmann::json& status_map) {
            std::size_t done = 0;
            if (!status_map.is_object()) {
                return done;
            }
            for (auto it = status_map.begin(); it != status_map.end(); ++it) {
                if (!isPrimaryWorkerId(it.key()) || !it.value().is_string()) {
                    continue;
                }
                const std::string status = trimCopy(it.value().get<std::string>());
                if (status == "done" || status == "complete") {
                    ++done;
                }
            }
            return done;
        };
        snapshot["status"] = "ok";
        snapshot["tab"] = current_tab_;
        const nlohmann::json remote_tree_agents = jsonArrayValueOr(snapshot, "tree_agents");
        const std::string first_terminal_candidate =
            !terminal_tab_order_.empty()
                ? terminal_tab_order_.front()
                : (!trimCopy(first_tree_agent_id(remote_tree_agents)).empty()
                       ? first_tree_agent_id(remote_tree_agents)
                       : (!remote_statuses.empty() && remote_statuses.begin().value().is_string()
                              ? remote_statuses.begin().key()
                              : std::string{}));
        const unsigned long long now =
            static_cast<unsigned long long>(GetTickCount64());
        const std::string automation_console_selection =
            now <= automation_terminal_selection_lock_until_tick_
                ? trimCopy(automation_terminal_selection_lock_)
                : std::string{};
        const std::string manual_console_selection =
            !automation_console_selection.empty()
                ? automation_console_selection
                : (terminal_selection_source_ == TerminalSelectionSource::Manual ||
                   (!trimCopy(console_last_selected_agent_id_).empty() &&
                    trimCopy(console_last_selected_agent_id_) != trimCopy(selected_terminal_agent_id_)))
                ? trimCopy(console_last_selected_agent_id_)
                : std::string{};
        const std::string effective_selected_agent =
            !manual_console_selection.empty()
                ? manual_console_selection
                : (!trimCopy(selected_agent_id_).empty()
                ? selected_agent_id_
                : first_terminal_candidate);
        const std::string effective_selected_terminal =
            !manual_console_selection.empty()
                ? manual_console_selection
                : (!trimCopy(selected_terminal_agent_id_).empty()
                ? selected_terminal_agent_id_
                : (!effective_selected_agent.empty()
                   ? effective_selected_agent
                   : first_terminal_candidate));
        snapshot["selected_agent"] = effective_selected_agent;
        snapshot["selected_terminal_id"] = effective_selected_terminal;
        snapshot["terminal_tab_count"] = number_or(
            "terminal_tab_count",
            terminal_tab_order_.empty() ? remote_statuses.size() : terminal_tab_order_.size());
        snapshot["automation_prefix"] = automation_prefix_;
        snapshot["artifact_dir"] = utf8PathString(artifact_dir_);
        snapshot["cmd_path"] = utf8PathString(automation_cmd_path_);
        snapshot["resp_path"] = utf8PathString(automation_resp_path_);
        const std::string run_artifact_u8 = utf8PathString(run_artifact_dir_);
        snapshot["run_artifact_dir"] = nested_string(
            "restore_refs",
            "run_artifact_dir",
            run_artifact_u8);
        const std::string run_log_u8 = utf8PathString(run_log_path_);
        snapshot["run_log_path"] = nested_string(
            "restore_refs",
            "run_log_path",
            run_log_u8);
        const std::string restore_state_u8 = utf8PathString(restore_state_path_);
        snapshot["restore_state_path"] = nested_string(
            "restore_refs",
            "restore_state_path",
            restore_state_u8);
        snapshot["phase"] = remote_string("phase", currentPhaseLabel());
        snapshot["team_mode"] = remote_string("team_mode", teamRunModeWireValue(wf_->run_mode));
        snapshot["agents"] = number_or(
            "agents",
            countTreeAgents(wf_->tree_agents) == 0
                ? remote_statuses.size()
                : countTreeAgents(wf_->tree_agents));
        snapshot["session_title"] = remote_string("session_title", wf_->session_title);
        snapshot["task"] = remote_string("task", wf_->current_task_utf8);
        snapshot["session_id"] = remote_string("session_id", wf_->session_id);
        snapshot["project_path"] = remote_string("project_path", wf_->target_project_path);
        snapshot["pending_resume_agents"] = nlohmann::json::array();
        for (const auto& [agent_id, _] : wf_->pending_agent_resumes) {
            snapshot["pending_resume_agents"].push_back(agent_id);
        }
        nlohmann::json health = jsonObjectValueOr(snapshot, "health");
        health["pending_resumes"] = wf_->pending_agent_resumes.size();
        health["console_runtime_connected"] = console_runtime_connected_;
        health["console_snapshot_stale"] =
            console_snapshot_stale_ || !console_runtime_connected_;
        health["console_inspect_inflight"] = console_inspect_inflight_;
        health["console_last_inspect_status"] = console_last_inspect_status_;
        health["console_last_inspect_error"] = console_last_inspect_error_;
        health["console_last_inspect_result_tick"] = console_last_inspect_result_tick_;
        snapshot["health"] = std::move(health);
        nlohmann::json task_state = jsonObjectValueOr(snapshot, "task_state");
        task_state["phase"] = remote_string("phase", currentPhaseLabel());
        task_state["run_mode"] = remote_string("team_mode", teamRunModeWireValue(wf_->run_mode));
        task_state["task"] = remote_string("task", wf_->current_task_utf8);
        const std::size_t visible_worker_count =
            visible_primary_worker_count(remote_statuses, remote_tree_agents);
        const std::size_t visible_done_count = visible_workers_done(remote_statuses);
        if (!task_state.contains("active_worker_count") || !task_state["active_worker_count"].is_number_integer() ||
            (visible_worker_count > 0 && static_cast<std::size_t>(task_state.value("active_worker_count", 0)) != visible_worker_count)) {
            task_state["active_worker_count"] = visible_worker_count > 0 ? visible_worker_count : wf_->active_worker_count;
        }
        if (!task_state.contains("workers_done") || !task_state["workers_done"].is_number_integer() ||
            (visible_done_count > 0 && static_cast<std::size_t>(task_state.value("workers_done", 0)) < visible_done_count)) {
            task_state["workers_done"] = visible_done_count > 0 ? visible_done_count : wf_->workers_done;
        }
        if (!task_state.contains("workers_errored") || !task_state["workers_errored"].is_number_integer()) {
            task_state["workers_errored"] = wf_->workers_errored;
        }
        task_state["pending_resumes"] = wf_->pending_agent_resumes.size();
        snapshot["task_state"] = std::move(task_state);
        snapshot["pending_resumes"] = wf_->pending_agent_resumes.size();
        snapshot["background_launch_mode"] = background_launch_mode_;
        snapshot["chat_lines"] = wf_->chat_lines.size();
        snapshot["sidebar_art_enabled"] = sidebar_art_ != nullptr;
        snapshot["sidebar_art_frame"] = sidebar_art_frame_;
        snapshot["terminal_show_low_signal"] = terminal_show_low_signal_;
        snapshot["default_profile"] = launchProfileToJson(default_profile_);
        snapshot["default_provider"] = providerNameForAgent("erasmus", default_profile_);
        nlohmann::json active_providers = jsonObjectValueOr(snapshot, "active_provider_by_agent");
        for (const auto& agent_id : agent_ids) {
            active_providers[agent_id] = providerNameForAgent(agent_id, profileForAgent(agent_id));
        }
        if (!active_providers.contains("erasmus")) {
            active_providers["erasmus"] = providerNameForAgent("erasmus", default_profile_);
        }
        snapshot["active_provider_by_agent"] = std::move(active_providers);
        snapshot["fenrus_launcher_selection"] =
            fenrus_launcher_override_
                ? launchPresetName(*fenrus_launcher_override_)
                : std::string("default");
        snapshot["fenrus_launcher_follows_shared_profile"] =
            fenrus_launcher_sync_with_shared_profile_;
        const nlohmann::json managed_terminals = buildManagedTerminalSnapshot();
        nlohmann::json managed_terminal_by_agent = buildManagedTerminalByAgentPayload(
            agent_ids,
            managed_terminals,
            [&](const std::string& agent_id) {
                return terminalControlSnapshotForAgent(agent_id, managed_terminals);
            },
            last_terminal_control_action_by_agent_);
        snapshot["managed_terminal_by_agent"] = std::move(managed_terminal_by_agent);
        return snapshot.dump();
    }

    nlohmann::json statuses = nlohmann::json::object();
    nlohmann::json reasons = nlohmann::json::object();
    nlohmann::json pending_resume_agents = nlohmann::json::array();
    nlohmann::json recent_restore_sessions = nlohmann::json::array();
    nlohmann::json tree_agents = nlohmann::json::array();
    nlohmann::json tree_children_by_agent = nlohmann::json::object();
    std::vector<const TreeAgent*> flat_agents;
    flattenTreeAgents(wf_->tree_agents, flat_agents);
    for (const TreeAgent* agent : flat_agents) {
        if (!agent) {
            continue;
        }
        agent_ids.push_back(agent->id);
        statuses[agent->id] = derivedVisibleStatus(agent->id);
        reasons[agent->id] = buildAgentStatusReason(agent->id);
    }
        std::function<json(const TreeAgent&)> snapshot_tree_json =
            [&](const TreeAgent& agent) -> json {
        json payload = {
            {"id", agent.id},
            {"label", wideToUtf8Local(agent.label)},
            {"role", agent.role},
            {"status", derivedVisibleStatus(agent.id)},
            {"children", json::array()},
        };
        for (const auto& child : agent.children) {
            payload["children"].push_back(snapshot_tree_json(child));
        }
        return payload;
    };
        for (const auto& root : wf_->tree_agents) {
            tree_agents.push_back(snapshot_tree_json(root));
            appendTreeChildrenByAgent(root, tree_children_by_agent);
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

    snapshot["status"] = "ok";
    snapshot["tab"] = current_tab_;
    snapshot["selected_agent"] = selected_agent_id_;
    snapshot["selected_terminal_id"] = selected_terminal_agent_id_;
    snapshot["terminal_tab_count"] = terminal_tab_order_.size();
    snapshot["automation_prefix"] = automation_prefix_;
    snapshot["artifact_dir"] = utf8PathString(artifact_dir_);
    snapshot["cmd_path"] = utf8PathString(automation_cmd_path_);
    snapshot["resp_path"] = utf8PathString(automation_resp_path_);
    snapshot["run_artifact_dir"] = utf8PathString(run_artifact_dir_);
    snapshot["run_log_path"] = utf8PathString(run_log_path_);
    snapshot["restore_state_path"] = utf8PathString(restore_state_path_);
    snapshot["phase"] = currentPhaseLabel();
    snapshot["team_mode"] = teamRunModeWireValue(wf_->run_mode);
    snapshot["agents"] = countTreeAgents(wf_->tree_agents);
    snapshot["background_launch_mode"] = background_launch_mode_;
    snapshot["session_title"] = wf_->session_title;
    snapshot["task"] = wf_->current_task_utf8;
    snapshot["session_id"] = wf_->session_id;
    snapshot["project_path"] = wf_->target_project_path;
    snapshot["default_profile"] = launchProfileToJson(default_profile_);
    snapshot["default_provider"] = providerNameForAgent("erasmus", default_profile_);
    snapshot["fenrus_launcher_selection"] =
        fenrus_launcher_override_
            ? launchPresetName(*fenrus_launcher_override_)
            : std::string("default");
    snapshot["fenrus_launcher_follows_shared_profile"] =
        fenrus_launcher_sync_with_shared_profile_;
    snapshot["recent_restore_sessions"] = std::move(recent_restore_sessions);
    snapshot["pending_resume_agents"] = std::move(pending_resume_agents);
    snapshot["agent_status_by_agent"] = std::move(statuses);
    snapshot["agent_status_reason_by_agent"] = std::move(reasons);
    const nlohmann::json managed_terminals = buildManagedTerminalSnapshot();
    nlohmann::json managed_terminal_by_agent = buildManagedTerminalByAgentPayload(
        agent_ids,
        managed_terminals,
        [&](const std::string& agent_id) {
            return terminalControlSnapshotForAgent(agent_id, managed_terminals);
        },
        last_terminal_control_action_by_agent_);
    snapshot["managed_terminal_by_agent"] = std::move(managed_terminal_by_agent);
    snapshot["tree_agents"] = std::move(tree_agents);
    snapshot["tree_children_by_agent"] = std::move(tree_children_by_agent);
    snapshot["pending_resumes"] = wf_->pending_agent_resumes.size();
    snapshot["task_state"] = {
        {"phase", currentPhaseLabel()},
        {"run_mode", teamRunModeWireValue(wf_->run_mode)},
        {"task", wf_->current_task_utf8},
        {"active_worker_count", wf_->active_worker_count},
        {"workers_done", wf_->workers_done},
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

nlohmann::json AppWindow::buildChatSnapshot() const {
    if (console_wrapper_mode_ && console_pending_chat_dirty_ &&
        console_pending_chat_.is_array()) {
        return console_pending_chat_;
    }

    nlohmann::json chat = nlohmann::json::array();
    std::unique_lock lock(chat_mutex_, std::try_to_lock);
    if (!lock.owns_lock()) {
        return chat_snapshot_cache_.is_array() ? chat_snapshot_cache_ : chat;
    }
    if (chat_snapshot_generation_seen_ == chat_generation_ &&
        chat_snapshot_cache_.is_array()) {
        return chat_snapshot_cache_;
    }
    for (const auto& line : wf_->chat_lines) {
        chat.push_back({
            {"sender", toUtf8(line.sender)},
            {"text", toUtf8(line.text)},
            {"plan_related", line.plan_related},
        });
    }
    chat_snapshot_cache_ = chat;
    chat_snapshot_generation_seen_ = chat_generation_;
    return chat;
}

SessionPreview AppWindow::buildSharedSessionPreview() const {
    if (console_wrapper_mode_) {
        const std::string cache_key = nlohmann::json{
            {"snapshot", console_last_snapshot_payload_},
            {"chat", console_last_chat_payload_},
            {"terminals", console_last_terminals_payload_},
            {"summary", console_summary_text_},
            {"selected_agent_id", selected_agent_id_},
            {"selected_terminal_agent_id", selected_terminal_agent_id_},
            {"console_last_selected_agent_id", console_last_selected_agent_id_},
            {"terminal_show_low_signal", terminal_show_low_signal_},
        }.dump();
        if (cache_key == shared_session_preview_cache_key_) {
            return shared_session_preview_cache_;
        }
        shared_session_preview_cache_key_ = cache_key;
        shared_session_preview_cache_ = buildSessionPreview({
            .wf = *wf_,
            .prompt_text = wf_->current_task_utf8,
            .backend_label = std::string("gui-wrapper"),
            .summary_text = isEmptyWorkflowSummaryPlaceholder(console_summary_text_) ? std::string{} : console_summary_text_,
            .selected_agent_id =
                (terminal_selection_source_ == TerminalSelectionSource::Manual ||
                 trimCopy(console_last_selected_agent_id_) != trimCopy(selected_terminal_agent_id_)) &&
                        !trimCopy(console_last_selected_agent_id_).empty()
                    ? trimCopy(console_last_selected_agent_id_)
                    : selected_agent_id_,
            .selected_terminal_agent_id =
                (terminal_selection_source_ == TerminalSelectionSource::Manual ||
                 trimCopy(console_last_selected_agent_id_) != trimCopy(selected_terminal_agent_id_)) &&
                        !trimCopy(console_last_selected_agent_id_).empty()
                    ? trimCopy(console_last_selected_agent_id_)
                    : selected_terminal_agent_id_,
            .terminal_show_low_signal = terminal_show_low_signal_,
            .transcript_for_agent = [this](const std::string& agent_id) -> std::string {
                if (const auto it = remote_terminal_snapshots_.find(agent_id);
                    it != remote_terminal_snapshots_.end()) {
                    return it->second;
                }
                return {};
            },
            .provider_label_for_agent = [this](const std::string& agent_id) -> std::string {
                return providerNameForAgent(agent_id, profileForAgent(agent_id));
            },
        });
        shared_session_preview_json_cache_ = sessionPreviewToJson(shared_session_preview_cache_);
        return shared_session_preview_cache_;
    }
    const std::string summary_text =
        trimCopy(wf_->recent_result_summary).empty() ? std::string{} : wf_->recent_result_summary;
    return buildSessionPreview({
        .wf = *wf_,
        .prompt_text = wf_->current_task_utf8,
        .backend_label = std::string("gui"),
        .summary_text = summary_text,
        .selected_agent_id = selected_agent_id_,
        .selected_terminal_agent_id = selected_terminal_agent_id_,
        .terminal_show_low_signal = terminal_show_low_signal_,
        .transcript_for_agent = [this](const std::string& agent_id) -> std::string {
            return buildAgentTranscript(agent_id);
        },
        .provider_label_for_agent = [this](const std::string& agent_id) -> std::string {
            return providerNameForAgent(agent_id, profileForAgent(agent_id));
        },
    });
}

nlohmann::json AppWindow::buildSessionPreviewSnapshot() const {
    if (console_wrapper_mode_) {
        (void)buildSharedSessionPreview();
        return shared_session_preview_json_cache_;
    }
    return sessionPreviewToJson(buildSharedSessionPreview());
}

nlohmann::json AppWindow::buildTerminalSnapshots() const {
    if (console_wrapper_mode_) {
        nlohmann::json terminals = nlohmann::json::object();
        std::function<void(const std::vector<TreeAgent>&)> append =
            [&](const std::vector<TreeAgent>& agents) {
                for (const auto& agent : agents) {
                    terminals[agent.id] = buildAgentTranscript(agent.id);
                    append(agent.children);
                }
            };
        append(wf_->tree_agents);
        for (const auto& [agent_id, transcript] : remote_terminal_snapshots_) {
            if (!terminals.contains(agent_id)) {
                terminals[agent_id] = transcript;
            }
        }
        return terminals;
    }
    nlohmann::json terminals = nlohmann::json::object();
    std::function<void(const std::vector<TreeAgent>&)> append =
        [&](const std::vector<TreeAgent>& agents) {
            for (const auto& agent : agents) {
                terminals[agent.id] = buildAgentTranscript(agent.id);
                append(agent.children);
            }
        };
    append(wf_->tree_agents);
    return terminals;
}

nlohmann::json AppWindow::buildManagedTerminalSnapshot() const {
    if (console_wrapper_mode_) {
        return console_pending_managed_terminals_dirty_ || console_last_managed_terminals_payload_.empty()
            ? console_pending_managed_terminals_
            : nlohmann::json::parse(console_last_managed_terminals_payload_, nullptr, false);
    }
    if (!runtime_host_) {
        return nlohmann::json::array();
    }
    std::vector<team_app::runtime::SessionSnapshot> sessions;
    for (auto* session : runtime_host_->allSessions()) {
        if (!session) {
            continue;
        }
        sessions.push_back(session->snapshot());
    }
    return team_app::buildManagedTerminalSnapshot(
        sessions,
        [this](std::string_view session_id) {
            return resolveAgentIdForProcess(std::string(session_id));
        });
}
