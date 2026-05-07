#include "app_window.h"

#include "console_snapshot_merge.h"
#include "launch_profile_utils.h"
#include "team_app_core_terminal.h"
#include "team_workflow_state.h"

#include "resources.h"

#include <windows.h>
#include <windowsx.h>

#include <algorithm>
#include <cstdlib>
#include <filesystem>
#include <functional>
#include <map>
#include <set>
#include <string>
#include <string_view>
#include <utility>
#include <vector>

#include <nlohmann/json.hpp>

using namespace team_app;

namespace {

using json = nlohmann::json;
using team_app::startsWith;
using team_app::toLowerCopy;
using team_app::trimCopy;

unsigned long long envUnsignedLongLongOrDefault(const char* name, unsigned long long fallback) {
    const char* raw = std::getenv(name);
    if (!raw || !*raw) {
        return fallback;
    }
    try {
        return std::stoull(raw);
    } catch (...) {
        return fallback;
    }
}

std::wstring utf8ToWideLocal(const std::string& text) {
    if (text.empty()) {
        return {};
    }
    int len = MultiByteToWideChar(CP_UTF8, 0, text.c_str(), -1, nullptr, 0);
    if (len <= 0) {
        return {};
    }
    std::wstring buffer(static_cast<size_t>(len), L'\0');
    MultiByteToWideChar(CP_UTF8, 0, text.c_str(), -1, buffer.data(), len);
    buffer.resize(static_cast<size_t>(std::max(len - 1, 0)));
    return buffer;
}

std::wstring displayNameForAgentId(std::string_view agent_id) {
    if (agent_id == "erasmus") {
        return L"Erasmus";
    }
    if (agent_id == "fenrus") {
        return L"Fenrus";
    }
    if (agent_id == kEranaId) {
        return L"Erana";
    }
    if (agent_id.find("worker-") == 0) {
        size_t worker_num_pos = std::string_view("worker-").size();
        size_t subworker_pos = agent_id.find("-subworker-");
        if (subworker_pos == std::string_view::npos) {
            return L"Worker " + utf8ToWideLocal(std::string(agent_id.substr(worker_num_pos)));
        }
        std::wstring worker_num = utf8ToWideLocal(std::string(agent_id.substr(worker_num_pos, subworker_pos - worker_num_pos)));
        std::wstring subworker_num = utf8ToWideLocal(std::string(agent_id.substr(subworker_pos + std::string_view("-subworker-").size())));
        return L"Subworker " + worker_num + L"." + subworker_num;
    }
    return utf8ToWideLocal(std::string(agent_id));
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

bool jsonBoolValueOr(const json& payload,
                     std::string_view key,
                     bool fallback = false) {
    const auto it = payload.find(std::string(key));
    if (it == payload.end()) {
        return fallback;
    }
    if (it->is_boolean()) {
        return it->get<bool>();
    }
    if (it->is_number_integer() || it->is_number_unsigned()) {
        return it->get<long long>() != 0;
    }
    if (it->is_string()) {
        const std::string lowered = toLowerCopy(trimCopy(it->get<std::string>()));
        if (lowered == "1" || lowered == "true" || lowered == "yes" || lowered == "on") {
            return true;
        }
        if (lowered == "0" || lowered == "false" || lowered == "no" || lowered == "off") {
            return false;
        }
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
        "phase", "team_mode", "task", "project_scan_status", "project_scan_error",
        "project_summary", "local_environment_note", "session_title", "project_path",
        "mcp_status", "mcp_detail", "trust_status", "pending_trust_project",
        "network_available", "simple_execution_agent", "simple_supervisor_agent",
        "session_id", "default_provider", "active_provider_by_agent",
        "last_completed_response_by_agent", "default_profile", "fenrus_launcher_selection",
        "fenrus_launcher_follows_shared_profile", "open_incident_count",
        "agent_status_reason_by_agent", "agent_status_by_agent",
        "agent_approval_state_by_agent", "recent_restore_sessions", "restore_refs",
        "task_state", "health", "result_summary", "tree_agents",
        "tree_children_by_agent", "desired_launch_profile_by_agent",
        "session_launch_profile_by_agent", "selected_agent", "selected_terminal_id",
        "terminal_show_low_signal",
    };
    for (const char* key : passthrough_keys) {
        if (const auto it = snapshot.find(key); it != snapshot.end()) {
            normalized[key] = *it;
        }
    }
    return normalized;
}

Phase phaseFromLabel(std::string value) {
    value = toLowerCopy(trimCopy(std::move(value)));
    if (value == "planning") {
        return Phase::Planning;
    }
    if (value == "execution") {
        return Phase::Execution;
    }
    if (value == "synthesis") {
        return Phase::Synthesis;
    }
    if (value == "validation") {
        return Phase::Validation;
    }
    if (value == "complete") {
        return Phase::Complete;
    }
    return Phase::Idle;
}

ChatLine chatLineFromAutomationJson(const json& payload) {
    ChatLine line;
    const std::string sender = jsonStringValueOr(payload, "sender");
    const std::string text = jsonStringValueOr(payload, "text");
    line.sender = utf8ToWideLocal(sender);
    line.text = utf8ToWideLocal(text);
    line.plan_related = jsonBoolValueOr(payload, "plan_related", false);

    const std::string lower = toLowerCopy(trimCopy(sender));
    if (lower == "erasmus") {
        line.color = kErasmusColor;
    } else if (lower == "fenrus") {
        line.color = kFenrusColor;
    } else if (lower == "erana") {
        line.color = kEranaColor;
    } else if (lower == "system") {
        line.color = kDimText;
    } else if (lower == "user") {
        line.color = kUserColor;
    } else if (startsWith(lower, "worker") || startsWith(lower, "subworker")) {
        line.color = kWorkerColor;
    } else {
        line.color = kTextColor;
    }
    return line;
}

TreeAgent treeAgentFromAutomationJson(const json& payload) {
    TreeAgent agent;
    agent.id = jsonStringValueOr(payload, "id");
    agent.label = utf8ToWideLocal(jsonStringValueOr(payload, "label"));
    agent.role = jsonStringValueOr(payload, "role");
    agent.status = jsonStringValueOr(payload, "status");
    if (const auto it = payload.find("children");
        it != payload.end() && it->is_array()) {
        for (const auto& child : *it) {
            agent.children.push_back(treeAgentFromAutomationJson(child));
        }
    }
    return agent;
}

std::string roleForAgentId(std::string_view agent_id) {
    if (agent_id == "erasmus" || agent_id == "fenrus") {
        return "leader";
    }
    if (agent_id == kEranaId) {
        return "overseer";
    }
    if (agent_id.find("-subworker-") != std::string_view::npos) {
        return "subworker";
    }
    if (agent_id.find("worker-") == 0) {
        return "worker";
    }
    return "agent";
}

TreeAgent buildTreeAgentFromSnapshotMaps(
    const std::string& agent_id,
    const std::map<std::string, std::vector<std::string>>& children_by_agent,
    const std::map<std::string, std::string>& status_by_agent) {
    TreeAgent agent;
    agent.id = agent_id;
    agent.label = displayNameForAgentId(agent_id);
    agent.role = roleForAgentId(agent_id);
    if (const auto it = status_by_agent.find(agent_id); it != status_by_agent.end()) {
        agent.status = it->second;
    }
    if (const auto it = children_by_agent.find(agent_id); it != children_by_agent.end()) {
        for (const auto& child_id : it->second) {
            agent.children.push_back(
                buildTreeAgentFromSnapshotMaps(child_id, children_by_agent, status_by_agent));
        }
    }
    return agent;
}

RecentRestoreEntry recentRestoreEntryFromAutomationJson(const json& payload) {
    RecentRestoreEntry entry;
    entry.state_path = std::filesystem::u8path(jsonStringValueOr(payload, "state_path"));
    entry.run_dir = std::filesystem::u8path(jsonStringValueOr(payload, "run_dir"));
    entry.session_id = jsonStringValueOr(payload, "session_id");
    entry.session_title = jsonStringValueOr(payload, "session_title");
    entry.task_excerpt = jsonStringValueOr(payload, "task_excerpt");
    entry.phase = jsonStringValueOr(payload, "phase");
    entry.saved_at = jsonStringValueOr(payload, "saved_at");
    entry.project_path = jsonStringValueOr(payload, "project_path");
    entry.session_pid = payload.value("session_pid", 0u);
    entry.shutdown_state = jsonStringValueOr(payload, "shutdown_state");
    return entry;
}

std::string jsonStringOrCommandArgs(const json& payload, const char* key) {
    auto it = payload.find(key);
    if (it == payload.end()) {
        return {};
    }
    if (it->is_string()) {
        return trimCopy(it->get<std::string>());
    }
    if (!it->is_array()) {
        return {};
    }
    std::vector<std::string> parts;
    parts.reserve(it->size());
    for (const auto& item : *it) {
        if (!item.is_string()) {
            continue;
        }
        const std::string value = trimCopy(item.get<std::string>());
        if (!value.empty()) {
            parts.push_back(value);
        }
    }
    std::string joined;
    for (const auto& part : parts) {
        if (!joined.empty()) {
            joined += ' ';
        }
        joined += part;
    }
    return joined;
}

LaunchPreset launchPresetFromName(std::string value) {
    value = toLowerCopy(trimCopy(value));
    if (value == "claude-code") {
        return LaunchPreset::ClaudeCode;
    }
    if (value == "codex") {
        return LaunchPreset::Codex;
    }
    if (value == "claude" || value == "claude-legacy") {
        return LaunchPreset::ClaudeLegacy;
    }
    if (value == "custom" || value == "custom-legacy") {
        return LaunchPreset::CustomLegacy;
    }
    if (value == "gemini") {
        return LaunchPreset::Gemini;
    }
    return LaunchPreset::ClaudeCode;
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

SessionBackend sessionBackendFromName(std::string value) {
    value = toLowerCopy(trimCopy(value));
    if (value == "pty") {
        return SessionBackend::ConPty;
    }
    if (value == "stream_json") {
        return SessionBackend::StreamJson;
    }
    return SessionBackend::LegacyPipe;
}

LaunchProfile normalizeLaunchProfileForTeamApp(LaunchProfile profile) {
    return normalizeLaunchProfileDefaultsPortable(std::move(profile));
}

LaunchProfile launchProfileFromJson(const json& payload) {
    LaunchProfile profile;
    profile.preset = launchPresetFromName(payload.value("preset", launchPresetName(profile.preset)));
    profile.use_default = payload.value("use_default", profile.use_default);
    profile.follow_default_launcher =
        payload.value("follow_default_launcher", profile.follow_default_launcher);
    profile.command = jsonStringOrCommandArgs(payload, "command");
    profile.args = jsonStringOrCommandArgs(payload, "args");
    profile.model = jsonStringOrCommandArgs(payload, "model");
    profile.reasoning_effort = jsonStringOrCommandArgs(payload, "reasoning_effort");
    profile.cwd = jsonStringOrCommandArgs(payload, "cwd");
    profile.dangerous_mode = payload.value("dangerous_mode", profile.dangerous_mode);
    profile.interactive_backend = sessionBackendFromName(
        payload.value("interactive_backend", sessionBackendName(profile.interactive_backend)));
    profile.wizard_bridge_mode = wizardBridgeModeFromNamePortable(
        payload.value("wizard_bridge_mode", wizardBridgeModeNamePortable(profile.wizard_bridge_mode)));
    return normalizeLaunchProfileForTeamApp(profile);
}

} // namespace
void AppWindow::applyConsoleInspectPayload(const nlohmann::json& payload) {
    console_runtime_connected_ = true;
    console_snapshot_stale_ = false;
    console_last_successful_sync_tick_ =
        static_cast<unsigned long long>(GetTickCount64());
    if (const auto it = payload.find("snapshot_rev");
        it != payload.end() && it->is_string()) {
        console_snapshot_rev_ = it->get<std::string>();
    }
    const auto snapshot_it = payload.find("snapshot");
    if (snapshot_it != payload.end() && snapshot_it->is_object()) {
        const json normalized_snapshot = mergeConsoleSnapshotForUi(
            normalizeConsoleSnapshotForUi(*snapshot_it),
            console_last_snapshot_state_);
        const std::string snapshot_payload = normalized_snapshot.dump();
        if (snapshot_payload != console_last_snapshot_payload_) {
            console_last_snapshot_state_ = normalized_snapshot;
            console_last_snapshot_payload_ = snapshot_payload;
            console_pending_snapshot_ = normalized_snapshot;
            console_pending_snapshot_dirty_ = true;
        }
    }

    if (const auto it = payload.find("chat_rev");
        it != payload.end() && it->is_string()) {
        console_chat_rev_ = it->get<std::string>();
    }
    const auto chat_it = payload.find("chat");
    if (chat_it != payload.end() && chat_it->is_array()) {
        const std::string chat_payload = chat_it->dump();
        if (chat_payload != console_last_chat_payload_) {
            console_last_chat_payload_ = chat_payload;
            console_pending_chat_ = *chat_it;
            console_pending_chat_dirty_ = true;
        }
    }

    if (const auto it = payload.find("terminals_rev");
        it != payload.end() && it->is_string()) {
        console_terminals_rev_ = it->get<std::string>();
    }
    const auto terminals_it = payload.find("terminals_by_agent");
    if (terminals_it != payload.end() && terminals_it->is_object()) {
        const std::string terminals_payload = terminals_it->dump();
        if (terminals_payload != console_last_terminals_payload_) {
            console_last_terminals_payload_ = terminals_payload;
            console_pending_terminals_ = *terminals_it;
            console_pending_terminals_dirty_ = true;
        }
    }

    if (const auto it = payload.find("managed_terminals_rev");
        it != payload.end() && it->is_string()) {
        console_managed_terminals_rev_ = it->get<std::string>();
    }
    const auto managed_it = payload.find("managed_terminals");
    if (managed_it != payload.end() && managed_it->is_array()) {
        const std::string managed_payload = managed_it->dump();
        if (managed_payload != console_last_managed_terminals_payload_) {
            console_last_managed_terminals_payload_ = managed_payload;
            console_pending_managed_terminals_ = *managed_it;
            console_pending_managed_terminals_dirty_ = true;
        }
    }

    if (const auto it = payload.find("summary_rev");
        it != payload.end() && it->is_string()) {
        console_summary_rev_ = it->get<std::string>();
    }
    if (const auto it = payload.find("summary_text");
        it != payload.end() && it->is_string()) {
        const std::string summary_text = it->get<std::string>();
        if (summary_text != console_last_summary_text_) {
            console_last_summary_text_ = summary_text;
            console_pending_summary_text_ = summary_text;
            console_pending_summary_dirty_ = true;
        }
    }
}

void AppWindow::flushPendingConsoleUiState(bool force) {
    if (!console_wrapper_mode_) {
        return;
    }
    if (in_move_size_loop_) {
        console_ui_apply_deferred_for_move_size_ = true;
        return;
    }
    const bool automation_pending = !force && automationCommandPending();

    const bool has_pending =
        console_pending_snapshot_dirty_ ||
        console_pending_chat_dirty_ ||
        console_pending_terminals_dirty_ ||
        console_pending_managed_terminals_dirty_ ||
        console_pending_summary_dirty_;
    if (!has_pending) {
        return;
    }
    if (automation_pending &&
        console_pending_summary_dirty_ &&
        (current_tab_ == 2 ||
         wf_->phase == Phase::Complete ||
         trimCopy(console_summary_text_).empty())) {
        applyConsoleSummaryText(console_pending_summary_text_);
        console_pending_summary_dirty_ = false;
    }
    if (automation_pending) {
        return;
    }

    const unsigned long long now = static_cast<unsigned long long>(GetTickCount64());
    const unsigned long long min_interval_ms =
        envUnsignedLongLongOrDefault("WIZARD_TEAM_APP_CONSOLE_UI_APPLY_MS", 125);
    const bool allow_apply =
        force ||
        console_force_ui_apply_ ||
        console_last_ui_apply_tick_ == 0 ||
        now <= console_last_ui_apply_tick_ ||
        now - console_last_ui_apply_tick_ >= min_interval_ms;
    if (!allow_apply) {
        return;
    }

    const bool slice_console_updates =
        console_wrapper_mode_ && console_runtime_connected_ && !force;
    if (console_pending_snapshot_dirty_) {
        applyConsoleSnapshot(console_pending_snapshot_);
        console_pending_snapshot_dirty_ = false;
        if (slice_console_updates || automationCommandPending()) {
            return;
        }
    }
    if (console_pending_summary_dirty_) {
        applyConsoleSummaryText(console_pending_summary_text_);
        console_pending_summary_dirty_ = false;
        if (slice_console_updates || automationCommandPending()) {
            return;
        }
    }
    if (console_pending_chat_dirty_) {
        applyConsoleChatSnapshot(console_pending_chat_);
        console_pending_chat_dirty_ = false;
        if (slice_console_updates || automationCommandPending()) {
            return;
        }
    }
    if (console_pending_terminals_dirty_) {
        applyConsoleTerminalSnapshots(console_pending_terminals_);
        console_pending_terminals_dirty_ = false;
        if (slice_console_updates || automationCommandPending()) {
            return;
        }
    }
    if (console_pending_managed_terminals_dirty_) {
        console_pending_managed_terminals_dirty_ = false;
        if (slice_console_updates || automationCommandPending()) {
            return;
        }
    }
    console_force_ui_apply_ = false;
    console_ui_apply_deferred_for_move_size_ = false;
    console_last_ui_apply_tick_ = now;
}

void AppWindow::applyConsoleSnapshot(const nlohmann::json& snapshot) {
    wf_->phase = phaseFromLabel(jsonStringValueOr(snapshot, "phase"));
    wf_->run_mode = teamRunModeFromComboIndex(comboIndexForTeamRunMode(wf_->run_mode));
    const std::string remote_team_mode =
        toLowerCopy(jsonStringValueOr(snapshot, "team_mode"));
    if (remote_team_mode == "agent") {
        wf_->run_mode = TeamRunMode::Agent;
    } else if (remote_team_mode == "simple") {
        wf_->run_mode = TeamRunMode::Simple;
    } else if (remote_team_mode == "full") {
        wf_->run_mode = TeamRunMode::Full;
    }
    wf_->current_task_utf8 = jsonStringValueOr(snapshot, "task");
    wf_->project_scan_status = jsonStringValueOr(snapshot, "project_scan_status");
    wf_->project_scan_error = jsonStringValueOr(snapshot, "project_scan_error");
    wf_->project_summary = jsonStringValueOr(snapshot, "project_summary");
    wf_->local_environment_note = jsonStringValueOr(snapshot, "local_environment_note");
    wf_->session_title = jsonStringValueOr(snapshot, "session_title");
    wf_->target_project_path =
        jsonStringValueOr(snapshot, "project_path", wf_->target_project_path);
    wf_->mcp_status = jsonStringValueOr(snapshot, "mcp_status");
    wf_->mcp_detail = jsonStringValueOr(snapshot, "mcp_detail");
    wf_->trust_status = jsonStringValueOr(snapshot, "trust_status");
    wf_->pending_trust_project = jsonStringValueOr(snapshot, "pending_trust_project");
    wf_->network_available =
        jsonBoolValueOr(snapshot, "network_available", wf_->network_available);
    wf_->simple_execution_agent = jsonStringValueOr(snapshot, "simple_execution_agent");
    wf_->simple_supervisor_agent = jsonStringValueOr(snapshot, "simple_supervisor_agent");
    wf_->session_id = jsonStringValueOr(snapshot, "session_id", wf_->session_id);
    console_runtime_session_id_ = wf_->session_id;

    nlohmann::json default_profile_state =
        jsonObjectValueOr(snapshot, "default_profile");
    if (default_profile_state.is_object()) {
        default_profile_state.erase("user_explicit");
    }
    nlohmann::json profile_state = {
        {"team_mode", jsonStringValueOr(snapshot, "team_mode")},
        {"default_profile", default_profile_state},
        {"fenrus_launcher_selection",
         jsonStringValueOr(snapshot, "fenrus_launcher_selection", "default")},
        {"fenrus_launcher_follows_shared_profile",
         jsonBoolValueOr(snapshot, "fenrus_launcher_follows_shared_profile", false)},
    };
    const std::string profile_payload = profile_state.dump();
    const bool profile_sync_satisfied =
        console_profile_sync_pending_ &&
        profile_payload == console_profile_sync_payload_;
    const bool preserve_pending_profile =
        console_profile_sync_pending_ && !profile_sync_satisfied;

    if (!preserve_pending_profile) {
        if (const auto it = snapshot.find("default_profile");
            it != snapshot.end() && it->is_object()) {
            default_profile_ = launchProfileFromJson(*it);
        }
    }
    const std::string fenrus_value =
        toLowerCopy(jsonStringValueOr(snapshot, "fenrus_launcher_selection", "default"));
    if (!preserve_pending_profile) {
        if (fenrus_value.empty() || fenrus_value == "default") {
            fenrus_launcher_override_.reset();
        } else {
            fenrus_launcher_override_ = launchPresetFromName(fenrus_value);
        }
        fenrus_launcher_sync_with_shared_profile_ =
            jsonBoolValueOr(snapshot, "fenrus_launcher_follows_shared_profile", false);
    }

    remote_status_reason_by_agent_.clear();
    remote_status_by_agent_.clear();
    if (const auto it = snapshot.find("agent_status_reason_by_agent");
        it != snapshot.end() && it->is_object()) {
        for (auto iter = it->begin(); iter != it->end(); ++iter) {
            if (iter.value().is_string()) {
                remote_status_reason_by_agent_[iter.key()] = iter.value().get<std::string>();
            }
        }
    }
    if (const auto it = snapshot.find("agent_status_by_agent");
        it != snapshot.end() && it->is_object()) {
        for (auto iter = it->begin(); iter != it->end(); ++iter) {
            if (iter.value().is_string()) {
                remote_status_by_agent_[iter.key()] = iter.value().get<std::string>();
            }
        }
    }
    if (const auto it = snapshot.find("last_completed_response_by_agent");
        it != snapshot.end() && it->is_object()) {
        wf_->last_completed_response.clear();
        for (auto iter = it->begin(); iter != it->end(); ++iter) {
            if (iter.value().is_string()) {
                wf_->last_completed_response[iter.key()] = iter.value().get<std::string>();
            }
        }
    }

    wf_->recent_restore_entries.clear();
    if (const auto it = snapshot.find("recent_restore_sessions");
        it != snapshot.end() && it->is_array()) {
        for (const auto& entry : *it) {
            wf_->recent_restore_entries.push_back(recentRestoreEntryFromAutomationJson(entry));
        }
    }

    wf_->tree_agents.clear();
    if (const auto it = snapshot.find("tree_agents");
        it != snapshot.end() && it->is_array()) {
        for (const auto& item : *it) {
            wf_->tree_agents.push_back(treeAgentFromAutomationJson(item));
        }
    } else if (const auto children_it = snapshot.find("tree_children_by_agent");
               children_it != snapshot.end() && children_it->is_object()) {
        std::map<std::string, std::vector<std::string>> children_by_agent;
        std::set<std::string> child_ids;
        for (auto iter = children_it->begin(); iter != children_it->end(); ++iter) {
            if (!iter.value().is_array()) {
                continue;
            }
            auto& children = children_by_agent[iter.key()];
            for (const auto& child_value : iter.value()) {
                if (!child_value.is_string()) {
                    continue;
                }
                const std::string child_id = child_value.get<std::string>();
                children.push_back(child_id);
                child_ids.insert(child_id);
            }
        }

        std::vector<std::string> roots;
        for (const auto& [agent_id, _] : children_by_agent) {
            if (!child_ids.contains(agent_id)) {
                roots.push_back(agent_id);
            }
        }
        for (const auto& [agent_id, _] : remote_status_by_agent_) {
            if (!children_by_agent.contains(agent_id) && !child_ids.contains(agent_id)) {
                roots.push_back(agent_id);
            }
        }
        if (std::find(roots.begin(), roots.end(), "erasmus") != roots.end()) {
            std::stable_sort(
                roots.begin(),
                roots.end(),
                [](const std::string& left, const std::string& right) {
                    if (left == "erasmus") {
                        return true;
                    }
                    if (right == "erasmus") {
                        return false;
                    }
                    if (left == "fenrus") {
                        return true;
                    }
                    if (right == "fenrus") {
                        return false;
                    }
                    return left < right;
                });
        }
        for (const auto& root_id : roots) {
            wf_->tree_agents.push_back(
                buildTreeAgentFromSnapshotMaps(root_id, children_by_agent, remote_status_by_agent_));
        }
    }

    agent_overrides_.clear();
    if (const auto it = snapshot.find("desired_launch_profile_by_agent");
        it != snapshot.end() && it->is_object()) {
        for (auto iter = it->begin(); iter != it->end(); ++iter) {
            if (!iter.value().is_object()) {
                continue;
            }
            LaunchProfile profile = launchProfileFromJson(iter.value());
            if (!profile.use_default) {
                agent_overrides_[iter.key()] = std::move(profile);
            }
        }
    }

    if (profile_sync_satisfied) {
        console_profile_sync_pending_ = false;
        console_profile_sync_payload_.clear();
        console_last_profile_sync_retry_tick_ = 0;
    } else if (console_profile_sync_pending_ &&
               !console_profile_sync_payload_.empty() &&
               currentToolbarProfilePayload() == console_profile_sync_payload_) {
        const unsigned long long now = static_cast<unsigned long long>(GetTickCount64());
        const unsigned long long retry_ms =
            envUnsignedLongLongOrDefault(
                "WIZARD_TEAM_APP_CONSOLE_PROFILE_SYNC_RETRY_MS",
                30000ULL);
        if (console_last_profile_sync_retry_tick_ == 0 ||
            now <= console_last_profile_sync_retry_tick_ ||
            now - console_last_profile_sync_retry_tick_ >= retry_ms) {
            console_last_profile_sync_retry_tick_ = now;
            syncConsoleStartupProfileFromUi();
        }
    }
    if (!console_profile_sync_pending_ &&
        profile_payload != console_last_applied_profile_payload_) {
        console_last_applied_profile_payload_ = profile_payload;
        refreshDefaultLauncherUi();
    }
    refreshSessionTitleUi();

    suppress_console_selection_sync_ = true;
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
            const auto it = node.find("children");
            if (it != node.end() && it->is_array()) {
                for (const auto& child : *it) {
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
    std::string next_selected_agent =
        jsonStringValueOr(snapshot, "selected_agent", selected_agent_id_);
    std::string next_selected_terminal =
        jsonStringValueOr(snapshot, "selected_terminal_id", selected_terminal_agent_id_);
    bool next_show_low_signal = terminal_show_low_signal_;
    if (!console_wrapper_mode_) {
        next_show_low_signal =
            jsonBoolValueOr(snapshot,
                            "terminal_show_low_signal",
                            terminal_show_low_signal_);
    }
    const std::string desired_remote_selection =
        console_selection_sync_dirty_ || console_selection_sync_inflight_
            ? console_selection_sync_agent_id_
            : console_last_selected_agent_id_;
    const unsigned long long now =
        static_cast<unsigned long long>(GetTickCount64());
    const std::string automation_locked_selection =
        now <= automation_terminal_selection_lock_until_tick_
            ? trimCopy(automation_terminal_selection_lock_)
            : std::string{};
    if (automation_locked_selection.empty() &&
        automation_terminal_selection_lock_until_tick_ != 0 &&
        now > automation_terminal_selection_lock_until_tick_) {
        automation_terminal_selection_lock_.clear();
        automation_terminal_selection_lock_until_tick_ = 0;
    }
    const bool remote_matches_desired_selection =
        !desired_remote_selection.empty() &&
        trimCopy(next_selected_agent) == desired_remote_selection &&
        trimCopy(next_selected_terminal) == desired_remote_selection;
    const bool allow_remote_selection_apply =
        trimCopy(selected_agent_id_).empty() ||
        (console_force_ui_apply_ &&
         (desired_remote_selection.empty() || remote_matches_desired_selection));
    if (!allow_remote_selection_apply) {
        next_selected_agent = selected_agent_id_;
        next_selected_terminal = selected_terminal_agent_id_;
    }
    const bool selection_sync_pending =
        console_selection_sync_dirty_ || console_selection_sync_inflight_;
    const bool remote_matches_pending_selection =
        !console_selection_sync_agent_id_.empty() &&
        trimCopy(next_selected_agent) == console_selection_sync_agent_id_ &&
        (!console_selection_sync_switch_to_terminal_ ||
         trimCopy(next_selected_terminal) == console_selection_sync_agent_id_);
    if (selection_sync_pending && !remote_matches_pending_selection) {
        if (!trimCopy(selected_agent_id_).empty()) {
            next_selected_agent = selected_agent_id_;
        } else if (!console_selection_sync_agent_id_.empty()) {
            next_selected_agent = console_selection_sync_agent_id_;
        }
        if (console_selection_sync_switch_to_terminal_ &&
            !console_selection_sync_agent_id_.empty()) {
            next_selected_terminal = console_selection_sync_agent_id_;
        } else if (!trimCopy(selected_terminal_agent_id_).empty()) {
            next_selected_terminal = selected_terminal_agent_id_;
        }
    }
    if (console_wrapper_mode_ &&
        !desired_remote_selection.empty() &&
        !remote_matches_desired_selection) {
        next_selected_agent = desired_remote_selection;
        next_selected_terminal = desired_remote_selection;
    }
    if (console_wrapper_mode_ &&
        terminal_selection_source_ == TerminalSelectionSource::Manual &&
        (desired_remote_selection.empty() || remote_matches_desired_selection)) {
        if (!trimCopy(selected_agent_id_).empty()) {
            next_selected_agent = selected_agent_id_;
        }
        if (!trimCopy(selected_terminal_agent_id_).empty()) {
            next_selected_terminal = selected_terminal_agent_id_;
        }
    }
    if (console_wrapper_mode_ && !automation_locked_selection.empty()) {
        next_selected_agent = automation_locked_selection;
        next_selected_terminal = automation_locked_selection;
    }
    if (trimCopy(next_selected_terminal).empty()) {
        if (!trimCopy(next_selected_agent).empty()) {
            next_selected_terminal = next_selected_agent;
        } else {
            next_selected_terminal =
                first_tree_agent_id(jsonArrayValueOr(snapshot, "tree_agents"));
        }
    }
    if (trimCopy(next_selected_agent).empty()) {
        next_selected_agent = next_selected_terminal;
    }
    const std::string selection_payload = nlohmann::json{
        {"selected_agent", next_selected_agent},
        {"selected_terminal_id", next_selected_terminal},
        {"terminal_show_low_signal", next_show_low_signal},
    }.dump();
    const std::string tree_payload = nlohmann::json{
        {"tree_agents", jsonArrayValueOr(snapshot, "tree_agents")},
        {"agent_status_by_agent", jsonObjectValueOr(snapshot, "agent_status_by_agent")},
        {"agent_status_reason_by_agent",
         jsonObjectValueOr(snapshot, "agent_status_reason_by_agent")},
    }.dump();

    selected_agent_id_ = next_selected_agent;
    selected_terminal_agent_id_ = next_selected_terminal;
    terminal_show_low_signal_ = next_show_low_signal;
    Button_SetCheck(terminal_trace_check_, terminal_show_low_signal_ ? BST_CHECKED : BST_UNCHECKED);
    if (tree_payload != console_last_applied_tree_payload_) {
        console_last_applied_tree_payload_ = tree_payload;
        tree_refresh_dirty_ = true;
        terminal_tabs_dirty_ = true;
        if (current_tab_ == 1) {
            // Apply terminal updates incrementally so wrapper automation stays responsive
            // while the live run is still publishing tree/status changes.
            queueTerminalSelectionRefresh(false);
        }
    }
    if (selection_payload != console_last_applied_selection_payload_) {
        console_last_applied_selection_payload_ = selection_payload;
        queueTerminalSelectionRefresh(current_tab_ == 1);
    }
    suppress_console_selection_sync_ = false;
    syncSingleAgentTerminalMirror();

    const std::wstring phase_label = toWide(jsonStringValueOr(snapshot, "phase", "idle"));
    setStatusText(0, phase_label.empty() ? L"Console runtime connected" : phase_label);
}

void AppWindow::applyConsoleChatSnapshot(const nlohmann::json& chat) {
    std::vector<ChatLine> lines;
    lines.reserve(chat.size());
    for (const auto& item : chat) {
        lines.push_back(chatLineFromAutomationJson(item));
    }
    {
        std::lock_guard lock(chat_mutex_);
        wf_->chat_lines = std::move(lines);
        ++chat_generation_;
    }
    if (current_tab_ == 0) {
        reloadChatDisplay();
    } else {
        chat_display_dirty_ = true;
    }
}

void AppWindow::applyConsoleTerminalSnapshots(const nlohmann::json& terminals) {
    for (auto it = terminals.begin(); it != terminals.end(); ++it) {
        if (it.value().is_string()) {
            remote_terminal_snapshots_[it.key()] = it.value().get<std::string>();
        }
    }
    syncSingleAgentTerminalMirror();
    if (current_tab_ == 1) {
        queueTerminalSelectionRefresh(false);
    }
}

void AppWindow::applyConsoleSummaryText(const std::string& summary_text) {
    console_summary_text_ = summary_text;
    markSummaryDirty();
    if (current_tab_ == 2) {
        ensureSummaryVisibleContent();
    }
}
