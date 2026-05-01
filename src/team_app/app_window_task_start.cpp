#include "app_window.h"

#include "local_environment_note.h"
#include "task_project_path.h"
#include "team_prompt_builder.h"
#include "team_workflow_state.h"

#include "resources.h"

#include <windows.h>
#include <windowsx.h>

#include <algorithm>
#include <cstdlib>
#include <filesystem>
#include <string>
#include <string_view>

#include <nlohmann/json.hpp>

using namespace team_app;

namespace {

using team_app::normalizeWhitespace;
using team_app::startsWith;
using team_app::toLowerCopy;
using team_app::trimCopy;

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

std::string detectProjectPath(const std::string& text) {
    return team_app::inferTaskProjectPath(text);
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

} // namespace
void AppWindow::onGoClicked(const std::wstring& taskOverride) {
    if (console_wrapper_mode_) {
        std::wstring task = taskOverride.empty() ? controlText(chat_input_) : taskOverride;
        if (task.empty()) {
            return;
        }
        SetWindowTextW(chat_input_, L"");
        const std::string task_utf8 = toUtf8(task);
        nlohmann::json response;
        std::string error;
        if (!sendCommandToConsoleRuntime(
                nlohmann::json{{"cmd", "create_team"},
                               {"task", task_utf8}},
                10000,
                response,
                error)) {
            const bool runtime_process_exited =
                console_runtime_pid_ != 0 &&
                !isProcessRunningPortable(console_runtime_pid_);
            if (error == "console runtime is not connected" ||
                runtime_process_exited) {
                pending_console_runtime_task_ = task_utf8;
                startup_requests_completed_ = false;
                setStatusText(0, L"Waiting for console runtime...");
                appendRunLogEvent("console_task_buffered",
                                  "go_click_disconnected | error=" +
                                      tailExcerpt(error, 180) +
                                      " | prompt=" +
                                      tailExcerpt(task_utf8, 220));
                reconnectConsoleRuntime("go_click_create_team_disconnected");
                return;
            }
            addChatLine(L"System",
                        L"Failed to create the team in the console runtime.\n" +
                            toWide(error),
                        kErrorColor);
        } else {
            console_force_ui_apply_ = true;
        }
        return;
    }
    if (restore_in_progress_) {
        addChatLine(L"System", L"Wait for the current restore to finish before starting a new task.", kDimText);
        return;
    }

    abandonProjectScanThread();

    std::wstring task = taskOverride.empty() ? controlText(chat_input_) : taskOverride;
    if (task.empty()) {
        return;
    }
    SetWindowTextW(chat_input_, L"");

    if (taskOverride.empty()) {
        std::lock_guard lock(chat_mutex_);
        current_session_chat_start_index_ = wf_->chat_lines.size();
    }

    wf_->current_task_utf8 = toUtf8(task);
    sidebar_art_frame_ = 0;
    wf_->target_project_path = detectProjectPath(wf_->current_task_utf8);
    wf_->local_environment_note = wf_->target_project_path.empty()
        ? std::string{}
        : team_app::detectLocalEnvironmentNote(std::filesystem::path(wf_->target_project_path));
    wf_->session_title = deriveSessionTitle(wf_->current_task_utf8, wf_->target_project_path);
    loadUserMessageHistory();
    refreshSessionTitleUi();
    wf_->project_scan_retry_count = 0;
    wf_->retry_project_scan_after_trust_approval = false;
    wf_->erasmus_plan.clear();
    wf_->erasmus_history.clear();
    wf_->fenrus_history.clear();
    wf_->project_scan_status = "idle";
    wf_->project_scan_error.clear();
    wf_->project_summary.clear();
    wf_->synthesis_result.clear();
    wf_->validation_result.clear();
    wf_->worker_finished.clear();
    wf_->worker_subplan_states.clear();
    wf_->completion_review_states.clear();
    wf_->last_completed_response.clear();
    selected_agent_id_.clear();
    selected_terminal_agent_id_.clear();
    resetTerminalSelectionTracking();
    restored_terminal_selection_lock_.clear();
    terminal_tab_order_.clear();
    terminal_readable_cache_.clear();
    terminal_last_requested_size_by_agent_.clear();
    wf_->last_restore_state_persist_tick = 0;
    setSummaryPlaceholderText(L"Waiting for the current team run to finish.");
    renderSelectedTerminalReadable();
    wf_->legacy_prompt_tags.clear();
    wf_->legacy_prompt_agents.clear();
    wf_->legacy_prompt_bodies.clear();
    wf_->pending_agent_resumes.clear();
    wf_->agent_last_stall_recovery_tick.clear();
    wf_->agent_stall_output_size.clear();
    wf_->agent_stall_recovery_count.clear();
    wf_->agent_stall_recovery_scope.clear();
    wf_->agent_stall_progress_marker.clear();
    wf_->agent_last_soft_nudge_tick.clear();
    wf_->agent_soft_nudge_output_size.clear();
    wf_->agent_soft_nudge_count.clear();
    wf_->agent_soft_nudge_scope.clear();
    wf_->agent_soft_nudge_progress_marker.clear();
    wf_->worker_progress_marker_at_redirect.clear();
    wf_->supervisor_dirty_since_tick.clear();
    wf_->erana_advice_by_scope.clear();
    wf_->subworker_escalation_count.clear();
    wf_->subworker_assigned_complexity.clear();
    wf_->deferred_follow_up_notes.clear();
    wf_->last_erana_periodic_comment_tick = 0;
    wf_->initial_erana_warmup_deadline_tick = 0;
    wf_->initial_erasmus_plan_pending = false;
    wf_->pending_initial_erasmus_plan_prompt.clear();
    wf_->active_worker_count = kWorkerCount;
    wf_->workers_done = 0;
    wf_->workers_errored = 0;
    wf_->workers_launched = false;
    wf_->oversight_round = 0;
    wf_->review_round = 0;
    wf_->plan_recovery_attempts = 0;
    wf_->simple_execution_agent.clear();
    wf_->simple_supervisor_agent.clear();
    wf_->synthesis_agent_id = "erasmus";
    wf_->validation_agent_id = "fenrus";
    wf_->cli_preset_label = cliPresetLabel();
    setPhase(Phase::Planning, "task_started");
    wf_->plan_review_pending = false;
    wf_->leader_transcript_size_at_note.clear();
    wf_->leader_last_peer_note.clear();

    wf_->run_mode = teamRunModeFromComboIndex(ComboBox_GetCurSel(team_mode_combo_));
    if (team_app::isTinyConversationalTask(wf_->current_task_utf8)) {
        wf_->run_mode = TeamRunMode::Agent;
    }
    default_profile_ = buildProfileFromToolbar(false);

    wf_->tree_agents.clear();
    TreeAgent erasmus{ "erasmus", L"Erasmus", "leader", "planning", {} };
    if (wf_->run_mode == TeamRunMode::Full) {
        for (const auto& worker_id : team_app::workerIdsForCount(team_app::kWorkerCount)) {
            const std::string label_utf8 = team_app::displayNameForAgentIdUtf8(worker_id);
            erasmus.children.push_back({
                worker_id,
                std::wstring(label_utf8.begin(), label_utf8.end()),
                "worker",
                "waiting",
                {}
            });
        }
    }
    wf_->tree_agents.push_back(std::move(erasmus));
    if (wf_->run_mode != TeamRunMode::Agent) {
        wf_->tree_agents.push_back({ "fenrus", L"Fenrus", "leader", "waiting", {} });
    }
    if (wf_->erana_enabled) {
        wf_->tree_agents.push_back({ kEranaId, L"Erana", "overseer", "waiting", {} });
    }

    selected_agent_id_ = "erasmus";
    selected_terminal_agent_id_ = "erasmus";
    resetTerminalSelectionTracking();
    refreshTree();
    syncTerminalTabs();
    updateTerminalSelection(false);

    addChatLine(L"System", L"Creating team for: " + task, kDimText, true);
    if (wf_->erana_enabled) {
        addChatLine(L"System", L"Erana will add optional Gemini commentary on planning and review stages when available.", kDimText, true);
    }
    if (!wf_->target_project_path.empty()) {
        addChatLine(L"System", L"Target project: " + toWide(wf_->target_project_path), kDimText, true);
    }
    if (!trimCopy(wf_->local_environment_note).empty()) {
        addChatLine(L"System",
                    L"Local environment note: " + toWide(wf_->local_environment_note),
                    kDimText,
                    true);
    }
    appendRunLogEvent("task_started",
        "project=" + (wf_->target_project_path.empty() ? std::string("<none>") : wf_->target_project_path) +
        " | prompt_chars=" + std::to_string(wf_->current_task_utf8.size()));

    addChatLine(L"System", L"Erasmus is creating the initial plan.", kDimText, true);
    setStatusText(0, L"Planning phase");
    requestEranaWarmup();
    wf_->pending_initial_erasmus_plan_prompt = buildInitialPlanningPrompt(*wf_);
    wf_->initial_erasmus_plan_pending = true;
    wf_->initial_erana_warmup_deadline_tick =
        static_cast<unsigned long long>(GetTickCount64()) +
        envUnsignedLongLongOrDefault("WIZARD_TEAM_APP_ERANA_WARMUP_WAIT_MS", 1000ULL);
    dispatchInitialErasmusPlanIfReady(false);
}
