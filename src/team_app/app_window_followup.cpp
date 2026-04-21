#include "app_window.h"
#include "app_window_followup_internal.h"
#include "platform_utils.h"
#include "task_project_path.h"
#include "team_prompt_builder.h"

#include "resources.h"

#include <algorithm>
#include <cctype>
#include <fstream>
#include <functional>
#include <iomanip>
#include <sstream>
#include <string_view>

namespace {

using team_app::trimCopy;
using team_app::toLowerCopy;
using team_app::startsWith;

constexpr size_t kMaxUserMessageHistoryEntries = 200;

std::filesystem::path historyRootPath() {
    std::filesystem::path root = team_app::defaultRunArtifactRootPortable().parent_path();
    if (root.empty()) {
        root = team_app::homeDirectoryPortable();
    }
    return root;
}

std::filesystem::path legacyUserMessageHistoryPath() {
    return historyRootPath() / "message_history.json";
}

std::filesystem::path globalUserMessageHistoryPath() {
    return historyRootPath() / "history" / "message_history_global.json";
}

std::string historyFileNameForProject(const std::filesystem::path& project_path) {
    const std::string project_key = team_app::normalizedPathKeyPortable(project_path);
    if (project_key.empty()) {
        return "message_history.json";
    }
    std::ostringstream name;
    name << "message_history_" << std::hex << std::hash<std::string>{}(project_key) << ".json";
    return name.str();
}

// trimCopy, toLowerCopy, startsWith — now in team_types.h

std::wstring controlTextLocal(HWND hwnd) {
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

// tailExcerpt — now in team_types.h
using team_app::tailExcerpt;

std::wstring displayNameForAgentIdLocal(std::string_view agent_id) {
    if (agent_id == "erasmus") {
        return L"Erasmus";
    }
    if (agent_id == "fenrus") {
        return L"Fenrus";
    }
    if (agent_id == "Erana") {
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

std::string promptIdentityForAgentLocal(std::string_view agent_id) {
    if (agent_id == "erasmus") {
        return "Erasmus";
    }
    if (agent_id == "fenrus") {
        return "Fenrus";
    }
    if (agent_id == "Erana") {
        return "Erana";
    }
    return std::string(agent_id);
}

const TreeAgent* findTreeAgentLocal(const std::vector<TreeAgent>& agents, const std::string& id) {
    for (const auto& agent : agents) {
        if (agent.id == id) {
            return &agent;
        }
        if (const TreeAgent* child = findTreeAgentLocal(agent.children, id)) {
            return child;
        }
    }
    return nullptr;
}

bool hasValidationFollowUpDirective(std::string_view response) {
    std::istringstream in{ std::string(response) };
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

        std::string key = toLowerCopy(trimCopy(trimmed.substr(0, split)));
        if (key == "follow_up" || key == "follow up" || key == "follow-up") {
            return true;
        }
    }
    return false;
}

bool isUserFollowUpPreemptibleLeaderTurn(const std::string& tag) {
    return startsWith(tag, "leader-note-") || startsWith(tag, "oversight-");
}

std::vector<std::wstring> loadHistoryEntries(const nlohmann::json& entries) {
    std::vector<std::wstring> loaded;
    if (!entries.is_array()) {
        return loaded;
    }
    for (const auto& item : entries) {
        if (!item.is_string()) {
            continue;
        }
        std::wstring text = team_app::utf8ToWidePortable(item.get<std::string>());
        if (!trimCopy(text).empty()) {
            loaded.push_back(std::move(text));
        }
    }
    if (loaded.size() > kMaxUserMessageHistoryEntries) {
        loaded.erase(
            loaded.begin(),
            loaded.end() - static_cast<std::ptrdiff_t>(kMaxUserMessageHistoryEntries));
    }
    return loaded;
}

nlohmann::json saveHistoryEntries(const std::vector<std::wstring>& entries) {
    nlohmann::json payload = nlohmann::json::array();
    for (const auto& entry : entries) {
        payload.push_back(team_app::wideToUtf8Portable(entry));
    }
    return payload;
}

std::vector<std::wstring> loadHistoryEntriesFromPath(const std::filesystem::path& path) {
    std::ifstream input(path, std::ios::binary);
    if (!input) {
        return {};
    }

    try {
        nlohmann::json payload = nlohmann::json::parse(
            std::string((std::istreambuf_iterator<char>(input)), std::istreambuf_iterator<char>()));
        if (payload.is_object()) {
            if (payload.contains("entries")) {
                return loadHistoryEntries(payload["entries"]);
            }
            return {};
        }
        return loadHistoryEntries(payload);
    } catch (...) {
        return {};
    }
}

void appendMergedHistoryEntries(std::vector<std::wstring>& merged,
                                const std::vector<std::wstring>& entries) {
    for (const auto& entry : entries) {
        const std::wstring normalized = trimCopy(entry);
        if (normalized.empty()) {
            continue;
        }
        if (auto it = std::find(merged.begin(), merged.end(), normalized); it != merged.end()) {
            merged.erase(it);
        }
        merged.push_back(normalized);
        if (merged.size() > kMaxUserMessageHistoryEntries) {
            merged.erase(merged.begin());
        }
    }
}

void persistHistoryPayload(const std::filesystem::path& path,
                           const std::vector<std::wstring>& entries,
                           std::string_view project_path_utf8 = {},
                           std::string_view scope = {}) {
    std::error_code ec;
    std::filesystem::create_directories(path.parent_path(), ec);

    nlohmann::json payload = nlohmann::json::object();
    payload["version"] = 3;
    if (!scope.empty()) {
        payload["scope"] = std::string(scope);
    }
    if (!project_path_utf8.empty()) {
        payload["project_path"] = std::string(project_path_utf8);
    }
    payload["entries"] = saveHistoryEntries(entries);

    std::ofstream output(path, std::ios::binary | std::ios::trunc);
    if (!output) {
        return;
    }
    output << payload.dump(2);
}

std::vector<std::filesystem::path> historyBootstrapPaths() {
    std::vector<std::filesystem::path> paths;
    const std::filesystem::path history_dir = historyRootPath() / "history";
    const std::filesystem::path global_path = globalUserMessageHistoryPath();
    const std::filesystem::path legacy_path = legacyUserMessageHistoryPath();

    std::error_code ec;
    if (std::filesystem::exists(history_dir, ec)) {
        for (const auto& entry : std::filesystem::directory_iterator(history_dir, ec)) {
            if (ec) {
                break;
            }
            if (!entry.is_regular_file()) {
                continue;
            }
            const auto name = entry.path().filename().wstring();
            if (name.rfind(L"message_history", 0) != 0) {
                continue;
            }
            if (entry.path() == global_path) {
                continue;
            }
            paths.push_back(entry.path());
        }
    }

    if (std::filesystem::exists(legacy_path, ec)) {
        paths.push_back(legacy_path);
    }

    const auto rank = [](const std::filesystem::path& path) {
        std::error_code local_ec;
        auto write_time = std::filesystem::last_write_time(path, local_ec);
        if (local_ec) {
            return std::filesystem::file_time_type::min();
        }
        return write_time;
    };
    std::sort(paths.begin(), paths.end(),
              [&](const std::filesystem::path& a, const std::filesystem::path& b) {
                  const auto a_time = rank(a);
                  const auto b_time = rank(b);
                  if (a_time != b_time) {
                      return a_time < b_time;
                  }
                  return a.generic_u8string() < b.generic_u8string();
              });
    return paths;
}

}  // namespace

ValidationVerdict parseValidationVerdict(std::string text) {
    text = toLowerCopy(std::move(text));
    if (text.find("verdict: pass with notes") != std::string::npos) {
        return ValidationVerdict::PassWithNotes;
    }
    if (text.find("verdict: fail") != std::string::npos) {
        return ValidationVerdict::Fail;
    }
    if (text.find("verdict: pass") != std::string::npos) {
        return ValidationVerdict::Pass;
    }
    auto has_word = [&](const std::string& word) {
        size_t pos = 0;
        while ((pos = text.find(word, pos)) != std::string::npos) {
            bool left_ok = (pos == 0) || !std::isalnum(static_cast<unsigned char>(text[pos - 1]));
            size_t end = pos + word.size();
            bool right_ok = (end >= text.size()) || !std::isalnum(static_cast<unsigned char>(text[end]));
            if (left_ok && right_ok) {
                return true;
            }
            pos = end;
        }
        return false;
    };
    if (has_word("passed") || has_word("pass") || has_word("approved") || has_word("validated")) {
        return ValidationVerdict::Pass;
    }
    if (has_word("fail") || has_word("failed") || has_word("rejected")) {
        return ValidationVerdict::Fail;
    }
    return ValidationVerdict::Unknown;
}

std::string parseValidationFollowUpTask(std::string_view response) {
    std::istringstream in{ std::string(response) };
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

        std::string key = toLowerCopy(trimCopy(trimmed.substr(0, split)));
        if (key != "follow_up" && key != "follow up" && key != "follow-up") {
            continue;
        }

        std::string detail = trimCopy(trimmed.substr(split + 1));
        std::string lower_detail = toLowerCopy(detail);
        if (detail.empty() || lower_detail == "none" || lower_detail == "n/a" || lower_detail == "no") {
            return {};
        }
        return detail;
    }
    return {};
}

std::string ensureValidationFollowUpIndicator(std::string validation, std::string_view follow_up_task) {
    if (hasValidationFollowUpDirective(validation)) {
        return validation;
    }

    std::string normalized = trimCopy(std::move(validation));
    if (!normalized.empty()) {
        normalized += "\n";
    }

    std::string detail = trimCopy(std::string(follow_up_task));
    if (detail.empty()) {
        detail = "NONE";
    }
    normalized += "FOLLOW_UP: " + detail;
    return normalized;
}

void AppWindow::sendChatToErasmus() {
    std::wstring text = controlTextLocal(chat_input_);
    if (text.empty()) {
        return;
    }
    SetWindowTextW(chat_input_, L"");
    user_message_history_index_ = -1;
    user_message_history_draft_.clear();
    recordUserMessageHistory(text);
    bool plan_related = wf_.phase == Phase::Planning;

    if (console_wrapper_mode_) {
        addChatLine(L"User", text, kUserColor, plan_related);
        nlohmann::json response;
        std::string error;
        const bool has_active_or_restored_session =
            !trimCopy(wf_.current_task_utf8).empty() ||
            !wf_.tree_agents.empty() ||
            wf_.phase != Phase::Idle;
        if (!has_active_or_restored_session) {
            const std::string text_utf8 = AppWindow::toUtf8(text);
            if (!sendCommandToConsoleRuntime(
                    nlohmann::json{{"cmd", "create_team"},
                                   {"task", text_utf8}},
                    10000,
                    response,
                    error) ||
                response.value("status", std::string{}) != "ok") {
                const std::string detail = error.empty()
                    ? response.value(
                          "msg",
                          response.value("error", nlohmann::json::object())
                              .value("message", std::string("create_team failed")))
                    : error;
                if (detail == "console runtime is not connected") {
                    pending_console_runtime_task_ = text_utf8;
                    startup_requests_completed_ = false;
                    setStatusText(0, L"Waiting for console runtime...");
                    appendRunLogEvent("console_task_buffered",
                                      "chat_send_disconnected | prompt=" +
                                          tailExcerpt(text_utf8, 220));
                    reconnectConsoleRuntime("chat_send_create_team_disconnected");
                    return;
                }
                addChatLine(L"System",
                            L"Failed to start the task in the console runtime.\n" +
                                AppWindow::toWide(detail),
                            kErrorColor);
            } else {
                console_force_ui_apply_ = true;
            }
            return;
        }

        std::string target_agent = trimCopy(selected_terminal_agent_id_);
        if (target_agent.empty()) {
            target_agent = trimCopy(selected_agent_id_);
        }
        if (!sendCommandToConsoleRuntime(
                nlohmann::json{{"cmd", "submit_follow_up"},
                               {"prompt", AppWindow::toUtf8(text)},
                               {"target", "self"},
                               {"target_agent_id", target_agent}},
                10000,
                response,
                error) ||
            response.value("status", std::string{}) != "ok") {
            const std::string detail = error.empty()
                ? response.value(
                      "msg",
                      response.value("error", nlohmann::json::object())
                          .value("message", std::string("submit_follow_up failed")))
                : error;
            addChatLine(L"System",
                        L"Failed to send the follow-up to the console runtime.\n" +
                            AppWindow::toWide(detail),
                        kErrorColor);
        } else {
            console_force_ui_apply_ = true;
        }
        return;
    }

    if (wf_.tree_agents.empty()) {
        {
            std::lock_guard lock(chat_mutex_);
            current_session_chat_start_index_ = wf_.chat_lines.size();
        }
        addChatLine(L"User", text, kUserColor, true);
        addChatLine(L"System", L"Chat bootstrapped a new team run.", kDimText, true);
        onGoClicked(text);
        return;
    }

    {
        std::string utf8 = toLowerCopy(trimCopy(AppWindow::toUtf8(text)));
        if (utf8 == "/rebuild-all" || utf8 == "/rebuild_all") {
            addChatLine(L"User", text, kUserColor);
            scheduleRebuildAllInstances();
            return;
        }
        if (utf8 == "/rebuild" || utf8 == "/self-rebuild") {
            addChatLine(L"User", text, kUserColor);
            scheduleSelfRebuild();
            return;
        }
    }

    addChatLine(L"User", text, kUserColor, plan_related);
    if (isResumeCommand(text)) {
        resumePendingAgentPrompts(L"User", false);
        return;
    }

    bool preempted_leader_turn = false;
    if (wf_.phase != Phase::Planning) {
        if (auto* proc = latestProcessForAgent("erasmus")) {
            std::string active_tag = proc->activeTaskTag();
            if (isUserFollowUpPreemptibleLeaderTurn(active_tag) &&
                proc->interruptActiveRun(
                    "User follow-up took priority over the current low-priority leader supervision turn.",
                    true)) {
                preempted_leader_turn = true;
                markSupervisorDirty("erasmus");
            }
        }
    }
    if (preempted_leader_turn) {
        addChatLine(
            L"System",
            L"Erasmus paused a low-priority supervision turn so your follow-up can run immediately.",
            kDimText);
    }

    if (wf_.phase == Phase::Complete) {
        std::ostringstream prompt;
        prompt
            << "You are Wizard Erasmus, handling a user follow-up after the previous Team App run already completed.\n"
            << "Respond directly to the user, then decide whether a concrete next task should start now.\n\n"
            << "Return exactly these structured lines:\n"
            << "REPLY | <concise reply to the user>\n"
            << "FOLLOW_UP | NONE\n"
            << "or FOLLOW_UP | START | <self-contained next task>\n"
            << "Return only the structured lines above. No extra prose.\n\n"
            << "Completed task:\n" << wf_.current_task_utf8 << "\n\n";
        if (!trimCopy(wf_.synthesis_result).empty()) {
            prompt << "Latest synthesis summary:\n" << wf_.synthesis_result << "\n\n";
        }
        if (!trimCopy(wf_.validation_result).empty()) {
            prompt << "Latest validation summary:\n" << wf_.validation_result << "\n\n";
        }
        prompt
            << "If the user clearly wants more work based on the completed result, convert that into one concrete next task and use FOLLOW_UP | START.\n"
            << "If no new task should start, use FOLLOW_UP | NONE.\n\n"
            << "User follow-up:\n" << AppWindow::toUtf8(text);
        ctrl_.routePromptToAgent("erasmus", prompt.str(), false, "manual-followup-erasmus");
        return;
    }

    std::vector<std::string> directive_targets = teamChatDirectiveTargetIds();
    std::ostringstream prompt;
    prompt
        << "You are Wizard Erasmus, handling a live follow-up from the user inside Team App while the run is already active.\n"
        << "Respond directly to the user, then decide whether the current approved work should stay as-is, be deferred for after the current plan completes, or be adjusted now.\n\n"
        << "Return exactly these structured lines:\n"
        << "REPLY | <concise reply to the user>\n"
        << "FOLLOW_UP | NONE\n"
        << "or FOLLOW_UP | DEFER | <short note to carry after the current plan completes>\n"
        << "or FOLLOW_UP | ADJUST | <short reason>\n";
    if (!directive_targets.empty()) {
        prompt
            << "\nIf you choose ADJUST, you may then add directive lines using only these active targets:\n";
        for (const auto& target_id : directive_targets) {
            prompt << target_id << ": CONTINUE\n";
        }
        prompt
            << "\nYou may also add one peer-note line if Fenrus should adjust his supervision:\n"
            << "LEADER_NOTE | <short corrective note for Fenrus>\n";
    }
    prompt
        << "\nUse DEFER when the user message is valid but should wait until the current plan finishes.\n"
        << "Use ADJUST only when the user message materially changes the implementation or priority right now.\n"
        << "Return only the structured lines above. No extra prose.\n\n"
        << "Current phase: " << currentPhaseLabel() << "\n"
        << "Original task:\n" << wf_.current_task_utf8 << "\n\n";
    if (!trimCopy(wf_.erasmus_plan).empty()) {
        prompt << "Latest Erasmus plan:\n" << wf_.erasmus_plan << "\n\n";
    }
    prompt << "Current team state:\n";
    for (const auto& target_id : directive_targets) {
        const TreeAgent* agent = findTreeAgentLocal(wf_.tree_agents, target_id);
        prompt << "=== " << target_id << " ===\n"
               << "status: " << (agent ? agent->status : "unknown") << "\n"
               << "status_reason: " << buildAgentStatusReason(target_id) << "\n"
               << "attention: " << buildAgentAttentionSummary(target_id) << "\n"
               << "recent_transcript:\n" << tailExcerpt(buildAgentTranscript(target_id), 1200) << "\n\n";
    }
    prompt << "User follow-up:\n" << AppWindow::toUtf8(text);
    ctrl_.routePromptToAgent("erasmus", prompt.str(), false, "manual-followup-erasmus");
}

std::filesystem::path AppWindow::userMessageHistoryPath() const {
    return historyRootPath() / "history" / historyFileNameForProject(userMessageHistoryProjectPath());
}

std::filesystem::path AppWindow::userMessageHistoryProjectPath(std::wstring_view text) const {
    std::filesystem::path project_path;
    if (!trimCopy(wf_.target_project_path).empty()) {
        project_path = std::filesystem::u8path(wf_.target_project_path);
    }

    if (project_path.empty() && !text.empty()) {
        const std::string inferred =
            team_app::inferTaskProjectPath(team_app::wideToUtf8Portable(std::wstring(text)));
        if (!trimCopy(inferred).empty()) {
            project_path = std::filesystem::u8path(inferred);
        }
    }

    if (project_path.empty()) {
        project_path = resolveRepoRoot();
    }

    if (project_path.empty()) {
        std::error_code ec;
        project_path = std::filesystem::current_path(ec);
        if (ec) {
            project_path = team_app::homeDirectoryPortable();
        }
    }

    return project_path.lexically_normal();
}

void AppWindow::loadUserMessageHistory() {
    user_message_history_.clear();
    user_message_history_index_ = -1;
    user_message_history_draft_.clear();

    user_message_history_ = loadHistoryEntriesFromPath(globalUserMessageHistoryPath());
    if (user_message_history_.empty()) {
        for (const auto& path : historyBootstrapPaths()) {
            appendMergedHistoryEntries(user_message_history_, loadHistoryEntriesFromPath(path));
        }
        if (!user_message_history_.empty()) {
            persistHistoryPayload(globalUserMessageHistoryPath(), user_message_history_, {}, "global");
        }
        return;
    }

    appendMergedHistoryEntries(user_message_history_, loadHistoryEntriesFromPath(userMessageHistoryPath()));
}

void AppWindow::persistUserMessageHistory() const {
    persistHistoryPayload(globalUserMessageHistoryPath(), user_message_history_, {}, "global");
}

void AppWindow::recordUserMessageHistory(const std::wstring& text) {
    const std::wstring normalized = trimCopy(text);
    if (normalized.empty()) {
        return;
    }
    if (!user_message_history_.empty() && user_message_history_.back() == normalized) {
        return;
    }
    user_message_history_.push_back(normalized);
    if (user_message_history_.size() > kMaxUserMessageHistoryEntries) {
        user_message_history_.erase(user_message_history_.begin());
    }
    persistUserMessageHistory();

    const std::filesystem::path project_path = userMessageHistoryProjectPath(normalized);
    const std::filesystem::path project_history_path =
        historyRootPath() / "history" / historyFileNameForProject(project_path);
    auto project_entries = loadHistoryEntriesFromPath(project_history_path);
    if (project_entries.empty() || project_entries.back() != normalized) {
        project_entries.push_back(normalized);
        if (project_entries.size() > kMaxUserMessageHistoryEntries) {
            project_entries.erase(project_entries.begin());
        }
        persistHistoryPayload(project_history_path,
                              project_entries,
                              team_app::wideToUtf8Portable(project_path.wstring()),
                              "project");
    }
}

bool AppWindow::canUseHistoryNavigation(HWND hwnd, bool older) const {
    if (hwnd != chat_input_) {
        return false;
    }
    if ((GetKeyState(VK_SHIFT) & 0x8000) != 0 ||
        (GetKeyState(VK_CONTROL) & 0x8000) != 0 ||
        (GetKeyState(VK_MENU) & 0x8000) != 0) {
        return false;
    }
    DWORD start = 0;
    DWORD end = 0;
    SendMessageW(hwnd, EM_GETSEL, reinterpret_cast<WPARAM>(&start), reinterpret_cast<LPARAM>(&end));
    const int line_count = std::max(1, static_cast<int>(SendMessageW(hwnd, EM_GETLINECOUNT, 0, 0)));
    const int current_line = static_cast<int>(SendMessageW(hwnd, EM_LINEFROMCHAR, static_cast<WPARAM>(start), 0));
    return older ? (current_line <= 0 && start == end) : (current_line >= line_count - 1 && start == end);
}

bool AppWindow::navigateUserMessageHistory(bool older) {
    if (user_message_history_.empty()) {
        return false;
    }

    if (older) {
        if (user_message_history_index_ < 0) {
            user_message_history_draft_ = controlTextLocal(chat_input_);
            user_message_history_index_ = static_cast<int>(user_message_history_.size()) - 1;
        } else if (user_message_history_index_ > 0) {
            --user_message_history_index_;
        }
    } else {
        if (user_message_history_index_ < 0) {
            return false;
        }
        ++user_message_history_index_;
    }

    if (user_message_history_index_ >= static_cast<int>(user_message_history_.size())) {
        user_message_history_index_ = -1;
        SetWindowTextW(chat_input_, user_message_history_draft_.c_str());
    } else {
        SetWindowTextW(chat_input_, user_message_history_[static_cast<size_t>(user_message_history_index_)].c_str());
    }
    SendMessageW(chat_input_, EM_SETSEL, static_cast<WPARAM>(-1), static_cast<LPARAM>(-1));
    SendMessageW(chat_input_, EM_SCROLLCARET, 0, 0);
    return true;
}

void AppWindow::handleValidationFailure(const std::string& validation) {
    wf_.validation_result = validation;
    wf_.oversight_round = 0;

    if (wf_.run_mode == TeamRunMode::Simple) {
        wf_.worker_finished[wf_.simple_execution_agent] = false;
        setPhase(Phase::Execution, "simple_validation_failed");
        updateAgentStatus("erasmus", leaderBaselineStatus("erasmus"));
        updateAgentStatus("fenrus", leaderBaselineStatus("fenrus"));
        addChatLine(L"System",
            displayNameForAgentIdLocal(wf_.simple_supervisor_agent) + L" requested execution revisions before completion.",
            kErrorColor);
        setStatusText(0, L"Execution phase");

        std::string prompt =
            "You are " + promptIdentityForAgentLocal(wf_.simple_execution_agent) + " inside Wizard Team App simple mode. "
            "Execute the task directly using the agreed plan again. "
            "The supervisor did not approve the current result. Improve the work accordingly, "
            "verify the corrected result, and report only the concrete completed result.\n\n"
            "Original task:\n" + wf_.current_task_utf8 + "\n\n"
            "Agreed plan:\n" + wf_.erasmus_plan + "\n\n"
            "Previous result:\n" + wf_.synthesis_result + "\n\n"
            "Validation feedback from " + wf_.simple_supervisor_agent + ":\n" + validation +
            team_app::buildOptionalEranaAdvisory(wf_, { "task", "plan" });
        ctrl_.routePromptToAgent(wf_.simple_execution_agent, prompt, false,
            "simple-execution-" + wf_.simple_execution_agent + "-rework");
        updateAgentStatus(wf_.simple_execution_agent, "working");
        return;
    }

    setPhase(Phase::Synthesis, "validation_failed");
    updateAgentStatus("erasmus", leaderBaselineStatus("erasmus"));
    updateAgentStatus("fenrus", leaderBaselineStatus("fenrus"));
    addChatLine(L"System",
        displayNameForAgentIdLocal(validationAgentId()) + L" requested synthesis revisions before completion.",
        kErrorColor);
    setStatusText(0, L"Synthesis phase");

    std::ostringstream outputs;
    for (const auto& worker : team_app::workerIdsForCount(wf_.active_worker_count)) {
        outputs << "=== " << worker << " ===\n"
                << wf_.last_completed_response[worker] << "\n\n";
    }

    std::string prompt =
        "You are Wizard Erasmus. Revise the final synthesis because validation did not approve it. "
        "Correct unsupported claims, address the validation findings, and return one revised final summary. "
        "Only claim checks you directly performed or that are explicitly supported by the worker outputs.\n\n"
        "Original task:\n" + wf_.current_task_utf8 + "\n\n"
        "Current synthesis:\n" + wf_.synthesis_result + "\n\n"
        "Validation feedback:\n" + validation + "\n\n"
        "Worker outputs:\n" + outputs.str() +
        team_app::buildOptionalEranaAdvisory(wf_, { "task", "synthesis" });
    ctrl_.routePromptToAgent("erasmus", prompt, false, "erasmus-synthesis-revise");
}

void AppWindow::startAutomaticFollowUpTask(const std::string& task, const std::string& validation) {
    std::string follow_up_task = trimCopy(task);
    if (follow_up_task.empty()) {
        return;
    }

    if (!wf_.target_project_path.empty()) {
        std::string lower_follow_up = toLowerCopy(follow_up_task);
        std::string lower_project = toLowerCopy(wf_.target_project_path);
        if (lower_follow_up.find(lower_project) == std::string::npos) {
            follow_up_task += "\n\nProject path: " + wf_.target_project_path;
        }
    }

    wf_.validation_result = ensureValidationFollowUpIndicator(validation, follow_up_task);
    wf_.synthesis_result.clear();
    wf_.oversight_round = 0;
    updateAgentStatus("erasmus", leaderBaselineStatus("erasmus"));
    updateAgentStatus("fenrus", leaderBaselineStatus("fenrus"));
    addChatLine(
        L"System",
        L"Validation approved the current delivery and started an automatic follow-up task.",
        kDimText);
    addChatLine(
        L"System",
        L"Automatic follow-up task:\n" + AppWindow::toWide(follow_up_task),
        kDimText,
        true);
    appendRunLogEvent("validation_follow_up_started",
        "task_chars=" + std::to_string(follow_up_task.size()));
    {
        std::lock_guard lock(chat_mutex_);
        current_session_chat_start_index_ = wf_.chat_lines.size();
    }
    onGoClicked(AppWindow::toWide(follow_up_task));
}

void AppWindow::startCompletedSessionFollowUpTask(const std::string& task) {
    std::string follow_up_task = trimCopy(task);
    if (follow_up_task.empty()) {
        return;
    }

    if (!wf_.target_project_path.empty()) {
        std::string lower_follow_up = toLowerCopy(follow_up_task);
        std::string lower_project = toLowerCopy(wf_.target_project_path);
        if (lower_follow_up.find(lower_project) == std::string::npos) {
            follow_up_task += "\n\nProject path: " + wf_.target_project_path;
        }
    }

    wf_.validation_result = ensureValidationFollowUpIndicator(wf_.validation_result, follow_up_task);
    wf_.synthesis_result.clear();
    wf_.oversight_round = 0;
    updateAgentStatus("erasmus", leaderBaselineStatus("erasmus"));
    updateAgentStatus("fenrus", leaderBaselineStatus("fenrus"));
    addChatLine(
        L"System",
        L"Erasmus started a new follow-up task from the completed session.",
        kDimText);
    addChatLine(
        L"System",
        L"Follow-up task:\n" + AppWindow::toWide(follow_up_task),
        kDimText,
        true);
    appendRunLogEvent("manual_follow_up_started",
        "task_chars=" + std::to_string(follow_up_task.size()));
    {
        std::lock_guard lock(chat_mutex_);
        current_session_chat_start_index_ = wf_.chat_lines.size();
    }
    onGoClicked(AppWindow::toWide(follow_up_task));
}

void AppWindow::onValidationDone(const std::string& validation) {
    if (wf_.phase != Phase::Validation) {
        return;
    }

    ValidationVerdict verdict = parseValidationVerdict(validation);
    if (verdict == ValidationVerdict::Fail || verdict == ValidationVerdict::Unknown) {
        handleValidationFailure(validation);
        return;
    }

    std::string follow_up_task = parseValidationFollowUpTask(validation);
    std::string normalized_validation = ensureValidationFollowUpIndicator(validation, follow_up_task);
    if (!follow_up_task.empty()) {
        startAutomaticFollowUpTask(follow_up_task, normalized_validation);
        return;
    }

    setPhase(Phase::Complete, "validation_done");
    wf_.validation_result = normalized_validation;
    if (wf_.run_mode == TeamRunMode::Simple && !wf_.simple_execution_agent.empty()) {
        wf_.worker_finished[wf_.simple_execution_agent] = true;
        updateAgentStatus(wf_.simple_execution_agent, "done");
    }
    updateAgentStatus("erasmus", leaderBaselineStatus("erasmus"));
    updateAgentStatus("fenrus", leaderBaselineStatus("fenrus"));
    const std::string executor_id = synthesisAgentId();
    if (!executor_id.empty()) {
        if (auto it = wf_.last_completed_response.find(executor_id);
            it != wf_.last_completed_response.end() && !trimCopy(it->second).empty()) {
            COLORREF color = kTextColor;
            if (executor_id == "erasmus") {
                color = kErasmusColor;
            } else if (executor_id == "fenrus") {
                color = kFenrusColor;
            }
            addChatLine(toWide(team_app::displayNameForAgentIdUtf8(executor_id)), toWide(it->second), color);
        }
    }
    addChatLine(L"System", L"Task complete. Summary is available in the Summary tab.", kDimText);
    if (!wf_.deferred_follow_up_notes.empty()) {
        addChatLine(
            L"System",
            L"Deferred follow-up notes are queued in TEAM_PLAN.md for the next run.",
            kDimText,
            true);
    }
    setStatusText(0, L"Complete");
    renderSummaryView();
    showTab(2);
}
