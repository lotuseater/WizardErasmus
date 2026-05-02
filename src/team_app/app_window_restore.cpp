#include "app_window.h"

#include "app_window_followup_internal.h"
#include "app_window_instance_automation_internal.h"
#include "app_window_restore_internal.h"
#include "launch_profile_utils.h"

#include "resources.h"

#include <algorithm>
#include <fstream>
#include <set>
#include <thread>
#include <wininet.h>
#include <windowsx.h>

#include <nlohmann/json.hpp>

using namespace team_app;

namespace {

constexpr UINT WM_DEFERRED_CONSOLE_UI_APPLY_RESTORE = WM_APP + 0x32;

using json = nlohmann::json;
using team_app::countTreeAgents;
using team_app::endsWith;
using team_app::findTreeAgent;
using team_app::flattenTreeAgents;
using team_app::isEranaId;
using team_app::isLeaderId;
using team_app::isPrimaryWorkerId;
using team_app::isSubworkerId;
using team_app::normalizeWhitespace;
using team_app::startsWith;
using team_app::toLowerCopy;
using team_app::trimCopy;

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

std::wstring shutdownStateBadge(std::string_view shutdown_state) {
    if (shutdown_state == "clean") {
        return L"[clean exit] ";
    }
    if (shutdown_state == "abrupt") {
        return L"[abrupt exit] ";
    }
    if (shutdown_state == "running") {
        return L"[running] ";
    }
    return {};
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

std::string utf8PathString(const std::filesystem::path& path) {
    const std::u8string value = path.u8string();
    return std::string(value.begin(), value.end());
}

std::string restoreErrorMessageFromResponse(const nlohmann::json& response,
                                            const std::string& transport_error) {
    if (!transport_error.empty()) {
        return transport_error;
    }
    if (const auto msg = response.find("msg"); msg != response.end() && msg->is_string()) {
        return msg->get<std::string>();
    }
    if (const auto error = response.find("error"); error != response.end()) {
        if (error->is_string()) {
            return error->get<std::string>();
        }
        if (error->is_object()) {
            if (const auto message = error->find("message");
                message != error->end() && message->is_string()) {
                return message->get<std::string>();
            }
        }
    }
    return "restore failed";
}

std::wstring ellipsizeWide(const std::wstring& text, size_t max_chars) {
    if (text.size() <= max_chars) {
        return text;
    }
    if (max_chars <= 3) {
        return text.substr(0, max_chars);
    }
    return text.substr(0, max_chars - 3) + L"...";
}

std::string ellipsizeUtf8(const std::string& text, size_t max_chars) {
    return wideToUtf8Local(ellipsizeWide(utf8ToWideLocal(text), max_chars));
}

void replaceAll(std::string& text, const std::string& from, const std::string& to) {
    if (from.empty()) {
        return;
    }
    size_t pos = 0;
    while ((pos = text.find(from, pos)) != std::string::npos) {
        text.replace(pos, from.size(), to);
        pos += to.size();
    }
}

std::string stripLeadingPoliteness(std::string text) {
    static constexpr std::string_view kPrefixes[] = {
        "please ", "please, ", "please: ",
        "can you ", "could you ", "would you ", "kindly ",
    };

    bool changed = true;
    while (changed) {
        changed = false;
        std::string lower = toLowerCopy(text);
        for (std::string_view prefix : kPrefixes) {
            if (startsWith(lower, prefix)) {
                text = trimCopy(text.substr(prefix.size()));
                changed = true;
                break;
            }
        }
    }
    return text;
}

std::string shortenTitlePhrase(std::string text, size_t max_chars) {
    text = normalizeWhitespace(text);
    if (text.empty()) {
        return {};
    }

    for (char marker : {'.', '!', '?', ';', '\n', '\r'}) {
        size_t pos = text.find(marker);
        if (pos != std::string::npos && pos >= 18) {
            text = trimCopy(text.substr(0, pos));
            break;
        }
    }

    if (text.size() <= max_chars) {
        return text;
    }

    size_t cut = text.rfind(' ', max_chars - 3);
    if (cut == std::string::npos || cut < max_chars / 2) {
        cut = max_chars - 3;
    }
    return trimCopy(text.substr(0, cut)) + "...";
}

std::string deriveSessionTitle(const std::string& task, const std::string& project_path) {
    std::string normalized = stripLeadingPoliteness(normalizeWhitespace(task));
    if (normalized.empty()) {
        return {};
    }

    std::string project_name;
    if (!project_path.empty()) {
        std::filesystem::path project = std::filesystem::u8path(project_path);
        project_name = project.filename().string();
        if (project_name.empty()) {
            project_name = project.stem().string();
        }
        if (!project_name.empty()) {
            replaceAll(normalized, project_path, project_name);
            std::string alt = std::filesystem::path(project_path).generic_string();
            replaceAll(normalized, alt, project_name);
        }
    }

    std::string phrase = shortenTitlePhrase(normalized, 72);
    if (phrase.empty()) {
        phrase = ellipsizeUtf8(normalized, 72);
    }

    if (!project_name.empty()) {
        std::string lower_phrase = toLowerCopy(phrase);
        std::string lower_project = toLowerCopy(project_name);
        if (lower_phrase.find(lower_project) == std::string::npos) {
            phrase = project_name + ": " + phrase;
        }
    }

    return ellipsizeUtf8(phrase, 72);
}

bool looksLikeRecoverableCodexExecArgvBug(std::string_view detail) {
    return team_app::shouldAutoRetryRecoverableCliExecFailure(detail);
}

std::vector<std::string> staleFailoverCandidateAgentIds(const TeamWorkflowState& wf) {
    std::vector<std::string> ids;
    for (const auto& [agent_id, pending] : wf.pending_agent_resumes) {
        if (pending.detail.find("automatically switched this agent to Codex") != std::string::npos) {
            ids.push_back(agent_id);
        }
    }
    return ids;
}

} // namespace

void AppWindow::refreshRecentRestoreEntries() {
    if (console_wrapper_mode_ || !session_restore_service_) {
        return;
    }
    unsigned long long start_tick = GetTickCount64();
    session_restore_service_->refreshRecentRestoreEntries({
        .wf = *wf_,
        .recent_restore_fallback_scanned = recent_restore_fallback_scanned_,
        .derive_session_title = [](const std::string& task, const std::string& project_path) {
            return deriveSessionTitle(task, project_path);
        },
    });
    appendUiTraceTiming("restore_index_refresh", GetTickCount64() - start_tick,
                        "entries=" + std::to_string(wf_->recent_restore_entries.size()));
}

void AppWindow::persistRestorableSessionState(bool shutdown_snapshot) {
    if (!session_restore_service_ || !runtime_host_) {
        return;
    }
    PendingPersistWrite request;
    request.generation = ++persist_generation_;
    request.shutdown_snapshot = shutdown_snapshot;
    request.wf = *wf_;
    request.run_artifact_dir = run_artifact_dir_;
    request.restore_state_path = restore_state_path_;
    request.phase_label = currentPhaseLabel();
    request.state = session_restore_service_->buildRestorableSessionState({
        .wf = *wf_,
        .host = *runtime_host_,
        .chat_mutex = chat_mutex_,
        .agent_overrides = agent_overrides_,
        .fenrus_launcher_override = fenrus_launcher_override_,
        .fenrus_launcher_follows_shared_profile = fenrus_launcher_sync_with_shared_profile_,
        .run_artifact_dir = run_artifact_dir_,
        .restore_state_path = restore_state_path_,
        .default_profile = default_profile_,
        .current_tab = current_tab_,
        .current_session_chat_start_index = current_session_chat_start_index_,
        .selected_agent_id = selected_agent_id_,
        .selected_terminal_agent_id = selected_terminal_agent_id_,
        .terminal_show_low_signal = terminal_show_low_signal_,
        .chat_input_text = toUtf8(controlText(chat_input_)),
        .terminal_input_text = toUtf8(controlText(terminal_input_)),
        .current_phase_label = [this]() { return currentPhaseLabel(); },
        .launch_profile_to_json = [](const LaunchProfile& profile) {
            return serializeLaunchProfile(profile);
        },
        .resolve_agent_id_for_session = [this](std::string_view id) {
            return resolveAgentIdForProcess(std::string(id));
        },
    }, shutdown_snapshot);
    {
        std::lock_guard lock(background_write_mutex_);
        queued_persist_write_ = std::move(request);
    }
    startQueuedPersistWrite();
    wf_->last_restore_state_persist_tick = static_cast<unsigned long long>(GetTickCount64());
}

void AppWindow::startQueuedPersistWrite() {
    PendingPersistWrite request;
    {
        std::lock_guard lock(background_write_mutex_);
        if (persist_write_in_flight_ || !queued_persist_write_.has_value()) {
            return;
        }
        persist_write_in_flight_ = true;
        request = std::move(*queued_persist_write_);
        queued_persist_write_.reset();
    }

    HWND notify = hwnd_;
    std::thread([notify, request = std::move(request)]() mutable {
        team_app::SessionRestoreService restore_service;
        restore_service.writeRestorableSessionState(
            {.wf = request.wf,
             .run_artifact_dir = request.run_artifact_dir,
             .restore_state_path = request.restore_state_path,
             .phase_label = request.phase_label},
            request.state,
            request.shutdown_snapshot);
        if (notify && IsWindow(notify)) {
            auto* generation = new unsigned long long(request.generation);
            PostMessageW(notify, WM_PERSIST_COMPLETE, 0, reinterpret_cast<LPARAM>(generation));
        }
    }).detach();
}

bool AppWindow::restoreSessionFromPath(const std::filesystem::path& requested_path, bool interactive_request) {
    if (!session_restore_service_) {
        return false;
    }
    const std::filesystem::path resolved_state_path =
        session_restore_service_->resolveRestoreStatePath(
            wideToUtf8Portable(requested_path.wstring()));
    if (resolved_state_path.empty()) {
        return false;
    }
    if (console_wrapper_mode_) {
        pollConsoleRuntimeLaunch();
        if ((console_runtime_cmd_path_.empty() || console_runtime_resp_path_.empty()) &&
            console_runtime_launch_inflight_) {
            const unsigned long long deadline = currentTickMs() + 2000ULL;
            while ((console_runtime_cmd_path_.empty() || console_runtime_resp_path_.empty()) &&
                   console_runtime_launch_inflight_ &&
                   currentTickMs() < deadline) {
                Sleep(25);
                pollConsoleRuntimeLaunch();
            }
        }
        if (console_runtime_cmd_path_.empty() || console_runtime_resp_path_.empty()) {
            addChatLine(L"System",
                        L"Restore failed in console runtime.\nConsole runtime is not connected.",
                        kErrorColor);
            return false;
        }
        if (console_runtime_pid_ != 0 && !isProcessRunningPortable(console_runtime_pid_)) {
            addChatLine(L"System",
                        L"Restore failed in console runtime.\nConsole runtime is not connected.",
                        kErrorColor);
            return false;
        }
        if (restore_in_progress_) {
            return false;
        }

        team_app::instance_automation::ActiveTeamAppInstance instance;
        instance.pid = console_runtime_pid_;
        instance.instance_id = console_runtime_instance_id_;
        instance.session_id = console_runtime_session_id_;
        instance.cmd_path = console_runtime_cmd_path_;
        instance.resp_path = console_runtime_resp_path_;
        instance.events_path = console_runtime_events_path_;

        const std::string restore_path_utf8 = utf8PathString(resolved_state_path);
        appendRunLogEvent("restore_requested", resolved_state_path.string());
        if (interactive_request) {
            setStatusText(0, L"Restoring in console runtime...");
        }
        const unsigned long long started = currentTickMs();
        nlohmann::json response;
        std::string error;
        const bool sent = team_app::instance_automation::sendAutomationCommandToInstance(
            instance,
            nlohmann::json{{"cmd", "restore_session"},
                           {"path", restore_path_utf8},
                           {"interactive_request", interactive_request}},
            15000,
            response,
            error);
        const unsigned long long elapsed = currentTickMs() - started;
        appendUiTraceTiming("restore_load", elapsed,
                            "wrapper path=" + resolved_state_path.string());
        const bool restored = sent && response.value("status", std::string{}) == "ok";
        if (restored) {
            appendUiTraceTiming("restore_apply", elapsed,
                                "wrapper path=" + resolved_state_path.string());
            console_post_restore_inspect_grace_until_tick_ =
                static_cast<unsigned long long>(GetTickCount64()) + 15000ULL;
            if (interactive_request) {
                console_force_ui_apply_ = true;
                setStatusText(0, L"Restored in console runtime");
                if (hwnd_ && IsWindow(hwnd_)) {
                    PostMessageW(hwnd_, WM_DEFERRED_CONSOLE_UI_APPLY_RESTORE, 0, 0);
                }
            }
        } else {
            const std::string failure_message =
                restoreErrorMessageFromResponse(response, error);
            appendRunLogEvent("restore_failed",
                              restore_path_utf8 + " | error=" + failure_message);
            if (interactive_request) {
                setStatusText(0, L"Restore failed");
                addChatLine(L"System",
                            L"Restore failed in console runtime.\n" +
                                toWide(failure_message),
                            kErrorColor);
            }
        }
        return restored;
    }
    if (!runtime_host_ || restore_in_progress_) {
        return false;
    }

    std::error_code ec;
    if (!std::filesystem::exists(resolved_state_path, ec)) {
        return false;
    }

    if (interactive_request && (!wf_->tree_agents.empty() || !wf_->current_task_utf8.empty())) {
        int choice = MessageBoxW(
            hwnd_,
            L"Replace the current Team App session with the selected restored session?",
            L"Restore Session",
            MB_ICONQUESTION | MB_YESNO);
        if (choice != IDYES) {
            return false;
        }
    }

    const bool erana_enabled = wf_->erana_enabled;
    const std::string cli_preset_label = wf_->cli_preset_label;
    auto recent_restore_entries = wf_->recent_restore_entries;
    const unsigned long long recent_restore_entries_refresh_tick = wf_->recent_restore_entries_refresh_tick;
    const unsigned long long last_team_plan_refresh_tick = wf_->last_team_plan_refresh_tick;
    const std::string fallback_session_id = wf_->session_id;
    const unsigned long long request_id = ++restore_request_generation_;
    const HWND notify = hwnd_;

    restore_in_progress_ = true;
    EnableWindow(restore_button_, FALSE);
    setStatusText(0, L"Loading restore...");
    appendRunLogEvent("restore_requested", resolved_state_path.string());

    std::thread([notify,
                 request_id,
                 state_path = resolved_state_path,
                 fallback_session_id,
                 erana_enabled,
                 cli_preset_label,
                 recent_restore_entries = std::move(recent_restore_entries),
                 recent_restore_entries_refresh_tick,
                 last_team_plan_refresh_tick]() mutable {
        auto completion = std::make_unique<RestoreLoadCompletion>();
        completion->request_id = request_id;
        completion->state_path = state_path;
        completion->erana_enabled = erana_enabled;
        completion->cli_preset_label = std::move(cli_preset_label);
        completion->recent_restore_entries = std::move(recent_restore_entries);
        completion->recent_restore_entries_refresh_tick = recent_restore_entries_refresh_tick;
        completion->last_team_plan_refresh_tick = last_team_plan_refresh_tick;

        const unsigned long long start_tick = GetTickCount64();
        team_app::SessionRestoreService restore_service;
        completion->restored = restore_service.loadRestoreState({
            .state_path = state_path,
            .fallback_session_id = fallback_session_id,
            .current_tick_ms = static_cast<unsigned long long>(GetTickCount64()),
            .erana_enabled = erana_enabled,
            .derive_session_title =
                [](const std::string& task, const std::string& project_path) {
                    return deriveSessionTitle(task, project_path);
                },
            .launch_profile_from_json =
                [](const json& payload) {
                    return deserializeLaunchProfile(payload);
                },
            .is_recoverable_failed_turn =
                [](std::string_view detail) {
                    return looksLikeRecoverableCodexExecArgvBug(detail);
                },
        });
        completion->load_elapsed_ms = GetTickCount64() - start_tick;

        if (notify && IsWindow(notify)) {
            PostMessageW(notify, WM_RESTORE_READY, 0, reinterpret_cast<LPARAM>(completion.release()));
        }
    }).detach();

    return true;
}

bool AppWindow::applyLoadedRestoreState(team_app::SessionRestoreService::RestoreData restored,
                                        const std::filesystem::path& state_path,
                                        bool erana_enabled,
                                        std::string cli_preset_label,
                                        std::vector<RecentRestoreEntry> recent_restore_entries,
                                        unsigned long long recent_restore_entries_refresh_tick,
                                        unsigned long long last_team_plan_refresh_tick) {
    unsigned long long start_tick = GetTickCount64();
    const std::string restored_shutdown_state = restored.restored_shutdown_state;
    const std::string saved_selected_agent_id = restored.selected_agent_id;
    const std::string saved_selected_terminal_agent_id = restored.selected_terminal_agent_id;

    abandonProjectScanThread();
    clearRuntimeSessions();
    automation_trust_decision_.reset();
    restored.wf.erana_enabled = erana_enabled;
    restored.wf.cli_preset_label = std::move(cli_preset_label);
    restored.wf.recent_restore_entries = std::move(recent_restore_entries);
    restored.wf.recent_restore_entries_refresh_tick = recent_restore_entries_refresh_tick;
    restored.wf.last_team_plan_refresh_tick = last_team_plan_refresh_tick;

    current_tab_ = restored.current_tab;
    selected_agent_id_ = restored.selected_agent_id;
    selected_terminal_agent_id_ = restored.selected_terminal_agent_id;
    resetTerminalSelectionTracking();
    if (!selected_terminal_agent_id_.empty() &&
        findTreeAgent(wf_->tree_agents, selected_terminal_agent_id_)) {
        markTerminalSelectionRestored(selected_terminal_agent_id_);
    }
    terminal_show_low_signal_ = restored.terminal_show_low_signal;
    Button_SetCheck(terminal_trace_check_, terminal_show_low_signal_ ? BST_CHECKED : BST_UNCHECKED);

    default_profile_ = restored.default_profile;
    refreshDefaultLauncherUi();

    agent_overrides_ = restored.agent_overrides;

    if (environment_service_) {
        environment_service_->reconcileProjectTrustState(restored.wf);
    }

    std::vector<std::string> stale_failover_reset_ids;
    {
        const auto stale_failover_candidates = staleFailoverCandidateAgentIds(restored.wf);
        stale_failover_reset_ids = team_app::clearStaleFailoverOverridesPortable(
            agent_overrides_, default_profile_, stale_failover_candidates);
        for (const auto& agent_id : stale_failover_reset_ids) {
            addChatLine(L"System",
                displayNameForAgentId(agent_id) +
                    L" was on a stale failover preset - reset to " +
                    toWide(launchPresetNamePortable(default_profile_.preset)) + L".",
                kDimText);
        }
    }

    syncOverridesWithDefaultLauncher(default_profile_);

    if (!stale_failover_reset_ids.empty()) {
        auto& ss = restored.session_states;
        const auto& wf_ref = restored.wf;
        ss.erase(std::remove_if(ss.begin(), ss.end(),
            [&](const nlohmann::json& state) {
                const std::string pid = state.value("id", std::string{});
                std::string base;
                if (auto it = wf_ref.legacy_prompt_agents.find(pid);
                    it != wf_ref.legacy_prompt_agents.end()) {
                    base = it->second;
                } else {
                    std::vector<const TreeAgent*> flat;
                    flattenTreeAgents(wf_ref.tree_agents, flat);
                    for (const TreeAgent* a : flat) {
                        if (!a) {
                            continue;
                        }
                        if (pid == a->id ||
                            startsWith(pid, a->id + "-") ||
                            startsWith(pid, a->id + " ")) {
                            if (a->id.size() > base.size()) {
                                base = a->id;
                            }
                        }
                    }
                }
                return std::find(stale_failover_reset_ids.begin(),
                                 stale_failover_reset_ids.end(),
                                 base) != stale_failover_reset_ids.end();
            }), ss.end());
    }

    fenrus_launcher_override_ = restored.fenrus_launcher_override;
    fenrus_launcher_sync_with_shared_profile_ =
        restored.fenrus_launcher_follows_shared_profile;
    refreshFenrusLauncherUi();
    syncManagedFenrusLauncherOverride();

    deferred_restore_session_states_.clear();
    deferred_restore_session_states_.reserve(restored.session_states.size());
    deferred_restore_repair_pending_ = false;

    auto* restored_ptr = &restored;
    const auto resolve_restored_agent_id = [restored_ptr](std::string_view process_id) {
        if (auto it = restored_ptr->wf.legacy_prompt_agents.find(std::string(process_id));
            it != restored_ptr->wf.legacy_prompt_agents.end()) {
            return it->second;
        }

        std::vector<const TreeAgent*> flat;
        flattenTreeAgents(restored_ptr->wf.tree_agents, flat);

        std::string best;
        for (const TreeAgent* agent : flat) {
            if (!agent) {
                continue;
            }
            if (process_id == agent->id ||
                startsWith(process_id, agent->id + "-") ||
                startsWith(process_id, agent->id + " ")) {
                if (agent->id.size() > best.size()) {
                    best = agent->id;
                }
            }
        }
        return best;
    };
    const auto should_restore_runtime_session_now =
        [&, restored_phase = restored.wf.phase,
         selected_terminal_id = restored.selected_terminal_agent_id](const nlohmann::json& state) {
            const std::string process_id = state.value("id", std::string{});
            const std::string base_id = resolve_restored_agent_id(process_id);
            if (base_id.empty()) {
                return false;
            }
            if (!selected_terminal_id.empty() && base_id == selected_terminal_id) {
                return true;
            }
            return restored_phase == Phase::Planning && base_id == "erasmus";
        };
    const auto replay = session_restore_service_->replayRestoreSessions({
        .data = restored,
        .current_tick_ms = static_cast<unsigned long long>(GetTickCount64()),
        .restore_runtime_session = [this, &should_restore_runtime_session_now](const nlohmann::json& state) {
            if (!should_restore_runtime_session_now(state)) {
                deferred_restore_session_states_.push_back(state);
                return std::string{};
            }
            return restoreRuntimeSession(state);
        },
        .resolve_agent_id_for_session = resolve_restored_agent_id,
        .is_recoverable_failed_turn = [](std::string_view detail) {
            return looksLikeRecoverableCodexExecArgvBug(detail);
        },
        .parse_validation_follow_up_task = [](std::string_view response) {
            return parseValidationFollowUpTask(response);
        },
        .ensure_validation_follow_up_indicator =
            [](std::string validation, std::string_view follow_up_task) {
                return ensureValidationFollowUpIndicator(
                    std::move(validation), follow_up_task);
            },
    });
    const bool normalized_phase_on_restore = replay.normalized_phase_on_restore;
    const std::string restored_follow_up_task = replay.restored_follow_up_task;

    *wf_ = std::move(restored.wf);
    {
        const unsigned long long now_tick = static_cast<unsigned long long>(GetTickCount64());
        for (auto& [agent_id, pending] : wf_->pending_agent_resumes) {
            if (std::find(stale_failover_reset_ids.begin(),
                          stale_failover_reset_ids.end(),
                          agent_id) != stale_failover_reset_ids.end()) {
                pending.resume_attempts = 0;
                pending.next_retry_tick = 0;
                pending.wait_for_network = !wf_->network_available;
                if (!team_app::looksLikeProviderCapacityFailure(pending.detail)) {
                    pending.automatic_retry = true;
                }
                continue;
            }
            autoFailoverPendingResumeToCodex(agent_id, pending, now_tick);
        }
    }
    {
        std::lock_guard lock(chat_mutex_);
        current_session_chat_start_index_ = restored.current_session_chat_start_index;
    }
    chat_display_dirty_ = true;
    if (current_tab_ == 0) {
        reloadChatDisplay();
        chat_display_dirty_ = false;
    }
    refreshTeamPlanFile();
    loadUserMessageHistory();

    SetWindowTextW(chat_input_, toWide(restored.chat_input_text).c_str());
    SetWindowTextW(terminal_input_, toWide(restored.terminal_input_text).c_str());
    refreshSessionTitleUi();

    const auto restore_saved_selection = [&]() {
        if (!saved_selected_agent_id.empty() &&
            findTreeAgent(wf_->tree_agents, saved_selected_agent_id)) {
            selected_agent_id_ = saved_selected_agent_id;
        }
        if (!saved_selected_terminal_agent_id.empty() &&
            findTreeAgent(wf_->tree_agents, saved_selected_terminal_agent_id)) {
            selected_terminal_agent_id_ = saved_selected_terminal_agent_id;
            markTerminalSelectionRestored(saved_selected_terminal_agent_id);
        }
    };

    restore_saved_selection();
    refreshTree();
    syncTerminalTabs();
    restore_saved_selection();
    updateTerminalSelection(current_tab_ == 1);
    if (current_tab_ < 0 || current_tab_ > 2) {
        current_tab_ = 0;
    }
    showTab(current_tab_);
    if (wf_->phase == Phase::Complete) {
        renderSummaryView();
    } else {
        setSummaryPlaceholderText(L"Restored session. Final summary will refresh when the resumed run settles.");
    }
    switch (wf_->phase) {
    case Phase::Planning:
        setStatusText(0, L"Planning phase");
        break;
    case Phase::Execution:
        setStatusText(0, L"Execution phase");
        break;
    case Phase::Synthesis:
        setStatusText(0, L"Synthesis phase");
        break;
    case Phase::Validation:
        setStatusText(0, L"Validation phase");
        break;
    case Phase::Complete:
        setStatusText(0, L"Complete");
        break;
    case Phase::Idle:
    default:
        setStatusText(0, L"Ready");
        break;
    }

    std::wstring restore_message = L"Restored Team App session from " + state_path.wstring() + L".";
    COLORREF restore_color = kDimText;
    if (restored_shutdown_state == "abrupt") {
        restore_message += L" Previous exit appears abrupt.";
        restore_color = kErrorColor;
    } else if (restored_shutdown_state == "clean") {
        restore_message += L" Previous exit was clean.";
    }
    addChatLine(L"System", restore_message, restore_color);
    if (normalized_phase_on_restore) {
        addChatLine(
            L"System",
            L"Restore reopened worker review, so the session was returned to execution before resuming.",
            kErrorColor);
    }
    appendRunLogEvent("session_restored", state_path.string());
    deferred_restore_repair_pending_ = true;

    if (!restored_follow_up_task.empty()) {
        startAutomaticFollowUpTask(restored_follow_up_task, wf_->validation_result);
    }

    SetTimer(hwnd_, IDT_DEFERRED_RESUME, 500, nullptr);
    wf_->last_restore_state_persist_tick = 0;
    appendUiTraceTiming("restore_apply", GetTickCount64() - start_tick, state_path.string());
    return true;
}
