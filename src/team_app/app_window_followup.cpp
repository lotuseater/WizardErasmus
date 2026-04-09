#include "app_window.h"
#include "app_window_followup_internal.h"

#include "resources.h"

#include <algorithm>
#include <cctype>
#include <sstream>
#include <string_view>

namespace {

std::string trimCopy(std::string value) {
    auto is_space = [](unsigned char ch) { return std::isspace(ch) != 0; };
    while (!value.empty() && is_space(static_cast<unsigned char>(value.front()))) {
        value.erase(value.begin());
    }
    while (!value.empty() && is_space(static_cast<unsigned char>(value.back()))) {
        value.pop_back();
    }
    return value;
}

std::string toLowerCopy(std::string value) {
    std::transform(value.begin(), value.end(), value.begin(), [](unsigned char ch) {
        return static_cast<char>(std::tolower(ch));
    });
    return value;
}

bool startsWith(std::string_view text, std::string_view prefix) {
    return text.substr(0, prefix.size()) == prefix;
}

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

std::string tailExcerpt(const std::string& text, size_t max_chars) {
    if (text.size() <= max_chars) {
        return text;
    }
    return text.substr(text.size() - max_chars);
}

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
    bool plan_related = phase_ == Phase::Planning;

    if (tree_agents_.empty()) {
        {
            std::lock_guard lock(chat_mutex_);
            current_session_chat_start_index_ = chat_lines_.size();
        }
        addChatLine(L"User", text, kUserColor, true);
        addChatLine(L"System", L"Chat bootstrapped a new team run.", kDimText, true);
        onGoClicked(text);
        return;
    }

    {
        std::string utf8 = toLowerCopy(trimCopy(AppWindow::toUtf8(text)));
        if (utf8 == "/rebuild" || utf8 == "/self-rebuild") {
            addChatLine(L"User", text, kUserColor);
            scheduleSelfRebuild();
            return;
        }
    }

    addChatLine(L"User", text, kUserColor, plan_related);
    if (isResumeCommand(text)) {
        if (resumePendingAgentPrompts(L"User", false) > 0) {
            return;
        }
    }

    bool preempted_leader_turn = false;
    if (phase_ != Phase::Planning) {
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

    if (phase_ == Phase::Complete) {
        std::ostringstream prompt;
        prompt
            << "You are Wizard Erasmus, handling a user follow-up after the previous Team App run already completed.\n"
            << "Respond directly to the user, then decide whether a concrete next task should start now.\n\n"
            << "Return exactly these structured lines:\n"
            << "REPLY | <concise reply to the user>\n"
            << "FOLLOW_UP | NONE\n"
            << "or FOLLOW_UP | START | <self-contained next task>\n"
            << "Return only the structured lines above. No extra prose.\n\n"
            << "Completed task:\n" << current_task_utf8_ << "\n\n";
        if (!trimCopy(synthesis_result_).empty()) {
            prompt << "Latest synthesis summary:\n" << synthesis_result_ << "\n\n";
        }
        if (!trimCopy(validation_result_).empty()) {
            prompt << "Latest validation summary:\n" << validation_result_ << "\n\n";
        }
        prompt
            << "If the user clearly wants more work based on the completed result, convert that into one concrete next task and use FOLLOW_UP | START.\n"
            << "If no new task should start, use FOLLOW_UP | NONE.\n\n"
            << "User follow-up:\n" << AppWindow::toUtf8(text);
        routePromptToAgent("erasmus", prompt.str(), L"User", false, "manual-followup-erasmus");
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
        << "Original task:\n" << current_task_utf8_ << "\n\n";
    if (!trimCopy(erasmus_plan_).empty()) {
        prompt << "Latest Erasmus plan:\n" << erasmus_plan_ << "\n\n";
    }
    prompt << "Current team state:\n";
    for (const auto& target_id : directive_targets) {
        const TreeAgent* agent = findTreeAgentLocal(tree_agents_, target_id);
        prompt << "=== " << target_id << " ===\n"
               << "status: " << (agent ? agent->status : "unknown") << "\n"
               << "status_reason: " << buildAgentStatusReason(target_id) << "\n"
               << "attention: " << buildAgentAttentionSummary(target_id) << "\n"
               << "recent_transcript:\n" << tailExcerpt(buildAgentTranscript(target_id), 1200) << "\n\n";
    }
    prompt << "User follow-up:\n" << AppWindow::toUtf8(text);
    routePromptToAgent("erasmus", prompt.str(), L"User", false, "manual-followup-erasmus");
}

void AppWindow::handleValidationFailure(const std::string& validation) {
    validation_result_ = validation;
    oversight_round_ = 0;

    if (run_mode_ == TeamRunMode::Simple) {
        worker_finished_[simple_execution_agent_] = false;
        setPhase(Phase::Execution, "simple_validation_failed");
        updateAgentStatus("erasmus", leaderBaselineStatus("erasmus"));
        updateAgentStatus("fenrus", leaderBaselineStatus("fenrus"));
        addChatLine(L"System",
            displayNameForAgentIdLocal(simple_supervisor_agent_) + L" requested execution revisions before completion.",
            kErrorColor);
        setStatusText(0, L"Execution phase");

        std::string prompt =
            "You are " + promptIdentityForAgentLocal(simple_execution_agent_) + " inside Wizard Team App simple mode. "
            "Execute the task directly using the agreed plan again. "
            "The supervisor did not approve the current result. Improve the work accordingly, "
            "verify the corrected result, and report only the concrete completed result.\n\n"
            "Original task:\n" + current_task_utf8_ + "\n\n"
            "Agreed plan:\n" + erasmus_plan_ + "\n\n"
            "Previous result:\n" + synthesis_result_ + "\n\n"
            "Validation feedback from " + simple_supervisor_agent_ + ":\n" + validation +
            buildOptionalEranaAdvisory({ "task", "plan" });
        routePromptToAgent(simple_execution_agent_, prompt, L"System", false,
            "simple-execution-" + simple_execution_agent_ + "-rework");
        updateAgentStatus(simple_execution_agent_, "working");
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
    for (const auto& worker : { std::string("worker-1"), std::string("worker-2"), std::string("worker-3") }) {
        outputs << "=== " << worker << " ===\n"
                << last_completed_response_[worker] << "\n\n";
    }

    std::string prompt =
        "You are Wizard Erasmus. Revise the final synthesis because validation did not approve it. "
        "Correct unsupported claims, address the validation findings, and return one revised final summary. "
        "Only claim checks you directly performed or that are explicitly supported by the worker outputs.\n\n"
        "Original task:\n" + current_task_utf8_ + "\n\n"
        "Current synthesis:\n" + synthesis_result_ + "\n\n"
        "Validation feedback:\n" + validation + "\n\n"
        "Worker outputs:\n" + outputs.str() +
        buildOptionalEranaAdvisory({ "task", "synthesis" });
    routePromptToAgent("erasmus", prompt, L"System", false, "erasmus-synthesis-revise");
}

void AppWindow::startAutomaticFollowUpTask(const std::string& task, const std::string& validation) {
    std::string follow_up_task = trimCopy(task);
    if (follow_up_task.empty()) {
        return;
    }

    if (!target_project_path_.empty()) {
        std::string lower_follow_up = toLowerCopy(follow_up_task);
        std::string lower_project = toLowerCopy(target_project_path_);
        if (lower_follow_up.find(lower_project) == std::string::npos) {
            follow_up_task += "\n\nProject path: " + target_project_path_;
        }
    }

    validation_result_ = ensureValidationFollowUpIndicator(validation, follow_up_task);
    synthesis_result_.clear();
    oversight_round_ = 0;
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
        current_session_chat_start_index_ = chat_lines_.size();
    }
    onGoClicked(AppWindow::toWide(follow_up_task));
}

void AppWindow::startCompletedSessionFollowUpTask(const std::string& task) {
    std::string follow_up_task = trimCopy(task);
    if (follow_up_task.empty()) {
        return;
    }

    if (!target_project_path_.empty()) {
        std::string lower_follow_up = toLowerCopy(follow_up_task);
        std::string lower_project = toLowerCopy(target_project_path_);
        if (lower_follow_up.find(lower_project) == std::string::npos) {
            follow_up_task += "\n\nProject path: " + target_project_path_;
        }
    }

    validation_result_ = ensureValidationFollowUpIndicator(validation_result_, follow_up_task);
    synthesis_result_.clear();
    oversight_round_ = 0;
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
        current_session_chat_start_index_ = chat_lines_.size();
    }
    onGoClicked(AppWindow::toWide(follow_up_task));
}

void AppWindow::onValidationDone(const std::string& validation) {
    if (phase_ != Phase::Validation) {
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
    validation_result_ = normalized_validation;
    if (run_mode_ == TeamRunMode::Simple && !simple_execution_agent_.empty()) {
        worker_finished_[simple_execution_agent_] = true;
        updateAgentStatus(simple_execution_agent_, "done");
    }
    updateAgentStatus("erasmus", leaderBaselineStatus("erasmus"));
    updateAgentStatus("fenrus", leaderBaselineStatus("fenrus"));
    addChatLine(L"System", L"Task complete. Summary is available in the Summary tab.", kDimText);
    if (!deferred_follow_up_notes_.empty()) {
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
