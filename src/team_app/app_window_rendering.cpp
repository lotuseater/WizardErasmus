#include "app_window.h"

#include "resources.h"

#include <algorithm>
#include <cctype>
#include <cwctype>
#include <cstdio>
#include <filesystem>
#include <fstream>
#include <optional>
#include <richedit.h>
#include <sstream>
#include <string_view>

namespace {

constexpr char kEranaId[] = "Erana";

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

std::wstring trimCopy(std::wstring value) {
    auto is_space = [](wchar_t ch) { return std::iswspace(ch) != 0; };
    while (!value.empty() && is_space(value.front())) {
        value.erase(value.begin());
    }
    while (!value.empty() && is_space(value.back())) {
        value.pop_back();
    }
    return value;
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

bool isEranaId(std::string_view id) {
    return id == kEranaId;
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

void richAppend(HWND rich, const std::wstring& text, COLORREF color, bool bold = false) {
    CHARRANGE range{ -1, -1 };
    SendMessageW(rich, EM_EXSETSEL, 0, reinterpret_cast<LPARAM>(&range));

    CHARFORMAT2W fmt{};
    fmt.cbSize = sizeof(fmt);
    fmt.dwMask = CFM_COLOR | CFM_BOLD;
    fmt.crTextColor = color;
    fmt.dwEffects = bold ? CFE_BOLD : 0;
    SendMessageW(rich, EM_SETCHARFORMAT, SCF_SELECTION, reinterpret_cast<LPARAM>(&fmt));
    SendMessageW(rich, EM_REPLACESEL, FALSE, reinterpret_cast<LPARAM>(text.c_str()));
}

void clearRich(HWND rich) {
    if (!rich) {
        return;
    }
    SendMessageW(rich, WM_SETREDRAW, FALSE, 0);
    SetWindowTextW(rich, L"");
}

void finishRich(HWND rich) {
    if (!rich) {
        return;
    }
    SendMessageW(rich, WM_SETREDRAW, TRUE, 0);
    InvalidateRect(rich, nullptr, TRUE);
}

bool startsWithWide(std::wstring_view value, std::wstring_view prefix) {
    return value.substr(0, prefix.size()) == prefix;
}

std::wstring toUpperCopy(std::wstring_view value) {
    std::wstring out(value);
    std::transform(out.begin(), out.end(), out.begin(), [](wchar_t ch) {
        return static_cast<wchar_t>(std::towupper(ch));
    });
    return out;
}

std::wstring normalizeRichLine(std::wstring line) {
    std::replace(line.begin(), line.end(), L'\t', L' ');
    return line;
}

void replaceAllWide(std::wstring& target, std::wstring_view from, std::wstring_view to) {
    if (from.empty()) {
        return;
    }
    size_t pos = 0;
    while ((pos = target.find(from, pos)) != std::wstring::npos) {
        target.replace(pos, from.size(), to);
        pos += to.size();
    }
}

std::wstring normalizeReadableTerminalLine(std::wstring line) {
    line = normalizeRichLine(trimCopy(std::move(line)));
    replaceAllWide(line, L"erasmus", L"Erasmus");
    replaceAllWide(line, L"fenrus", L"Fenrus");
    replaceAllWide(line, L"erana", L"Erana");
    return line;
}

bool isLowSignalReadableLine(std::wstring_view line) {
    return startsWithWide(line, L"[Team App] queued") ||
        startsWithWide(line, L"[Team App] turn started") ||
        startsWithWide(line, L"[Team App] turn completed") ||
        startsWithWide(line, L"[Team App] thread:") ||
        startsWithWide(line, L"[Team App] prompt:");
}

size_t countTranscriptLines(std::string_view transcript) {
    if (transcript.empty()) {
        return 0;
    }
    size_t lines = static_cast<size_t>(std::count(transcript.begin(), transcript.end(), '\n'));
    if (transcript.back() != '\n') {
        ++lines;
    }
    return std::max<size_t>(lines, 1);
}

std::wstring buildReadableTerminalSegment(std::string_view transcript, bool show_low_signal) {
    if (transcript.empty()) {
        return {};
    }

    std::wistringstream in(utf8ToWideLocal(std::string(transcript)));
    std::wstring line;
    int hidden_lines = 0;
    std::wostringstream out;
    auto flush_hidden = [&]() {
        if (hidden_lines <= 0) {
            return;
        }
        out << L"... " << hidden_lines << L" low-signal session line";
        if (hidden_lines != 1) {
            out << L"s";
        }
        out << L" hidden. Enable Show Trace to reveal them.\n";
        hidden_lines = 0;
    };

    while (std::getline(in, line)) {
        line = normalizeReadableTerminalLine(std::move(line));
        if (!show_low_signal && isLowSignalReadableLine(line)) {
            ++hidden_lines;
            continue;
        }
        flush_hidden();
        out << line << L"\n";
    }

    flush_hidden();
    return out.str();
}

enum class StructuredLineKind {
    Plain,
    Heading,
    Subheading,
    Bullet,
    Directive,
    Verdict,
    Command,
    Tool,
    Error,
    Dim,
};

StructuredLineKind classifyStructuredLine(std::wstring_view line) {
    if (line.empty()) {
        return StructuredLineKind::Plain;
    }
    if (startsWithWide(line, L"###") || startsWithWide(line, L"**")) {
        return StructuredLineKind::Subheading;
    }
    if (startsWithWide(line, L"##") || startsWithWide(line, L"===") || startsWithWide(line, L"---")) {
        return StructuredLineKind::Heading;
    }
    if (startsWithWide(line, L"- ") || startsWithWide(line, L"* ")) {
        return StructuredLineKind::Bullet;
    }
    if (startsWithWide(line, L"[Team App] command:")) {
        return StructuredLineKind::Command;
    }
    if (startsWithWide(line, L"[Codex]")) {
        return StructuredLineKind::Tool;
    }
    if (startsWithWide(line, L"[Team App] cwd:") || startsWithWide(line, L"[Team App]")) {
        return StructuredLineKind::Dim;
    }
    if (line.find(L"DECISION:") != std::wstring::npos || line.find(L"VERDICT:") != std::wstring::npos) {
        return StructuredLineKind::Verdict;
    }
    if (line.find(L": CONTINUE") != std::wstring::npos ||
        line.find(L"REDIRECT |") != std::wstring::npos ||
        line.find(L"STOP |") != std::wstring::npos ||
        line.find(L"LEADER_NOTE |") != std::wstring::npos) {
        return StructuredLineKind::Directive;
    }

    std::wstring upper = toUpperCopy(line);
    if (upper.find(L"ERROR") != std::wstring::npos ||
        upper.find(L"FAILED") != std::wstring::npos ||
        upper.find(L"BLOCKED") != std::wstring::npos ||
        upper.find(L"TIMEOUT") != std::wstring::npos) {
        return StructuredLineKind::Error;
    }
    return StructuredLineKind::Plain;
}

void appendStructuredRichText(HWND rich,
                              const std::wstring& text,
                              COLORREF base_color,
                              bool collapse_low_signal = false,
                              bool show_low_signal = true) {
    std::wistringstream in(text);
    std::wstring line;
    int hidden_lines = 0;
    auto flush_hidden = [&]() {
        if (hidden_lines <= 0) {
            return;
        }
        std::wostringstream msg;
        msg << L"... " << hidden_lines << L" low-signal session line";
        if (hidden_lines != 1) {
            msg << L"s";
        }
        msg << L" hidden. Enable Show Trace to reveal them.\r\n";
        richAppend(rich, msg.str(), kDimText, false);
        hidden_lines = 0;
    };

    while (std::getline(in, line)) {
        line = normalizeRichLine(trimCopy(line));
        if (collapse_low_signal && !show_low_signal && isLowSignalReadableLine(line)) {
            ++hidden_lines;
            continue;
        }
        flush_hidden();
        if (line.empty()) {
            richAppend(rich, L"\r\n", base_color, false);
            continue;
        }

        StructuredLineKind kind = classifyStructuredLine(line);
        COLORREF color = base_color;
        bool bold = false;
        switch (kind) {
        case StructuredLineKind::Heading:
            color = kAccent;
            bold = true;
            break;
        case StructuredLineKind::Subheading:
            color = RGB(255, 110, 220);
            bold = true;
            break;
        case StructuredLineKind::Bullet:
            color = RGB(150, 255, 225);
            break;
        case StructuredLineKind::Directive:
            color = RGB(255, 213, 72);
            bold = true;
            break;
        case StructuredLineKind::Verdict:
            color = RGB(255, 244, 120);
            bold = true;
            break;
        case StructuredLineKind::Command:
            color = RGB(255, 168, 72);
            bold = true;
            break;
        case StructuredLineKind::Tool:
            color = RGB(124, 201, 255);
            break;
        case StructuredLineKind::Error:
            color = kErrorColor;
            bold = true;
            break;
        case StructuredLineKind::Dim:
            color = kDimText;
            break;
        case StructuredLineKind::Plain:
            break;
        }
        richAppend(rich, line + L"\r\n", color, bold);
    }

    flush_hidden();
}

std::string markdownFence(std::string text) {
    text = trimCopy(std::move(text));
    if (text.empty()) {
        return {};
    }

    std::ostringstream out;
    out << "~~~~text\n" << text;
    if (text.back() != '\n') {
        out << '\n';
    }
    out << "~~~~\n";
    return out.str();
}

const TreeAgent* findTreeAgent(const std::vector<TreeAgent>& agents, const std::string& id) {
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

void flattenTreeAgents(const std::vector<TreeAgent>& agents, std::vector<const TreeAgent*>& flat) {
    for (const auto& agent : agents) {
        flat.push_back(&agent);
        flattenTreeAgents(agent.children, flat);
    }
}

std::string timestampForFilename() {
    SYSTEMTIME st{};
    GetLocalTime(&st);
    char buf[64] = {};
    std::snprintf(buf, sizeof(buf), "%04u%02u%02u_%02u%02u%02u_%03u",
        static_cast<unsigned>(st.wYear),
        static_cast<unsigned>(st.wMonth),
        static_cast<unsigned>(st.wDay),
        static_cast<unsigned>(st.wHour),
        static_cast<unsigned>(st.wMinute),
        static_cast<unsigned>(st.wSecond),
        static_cast<unsigned>(st.wMilliseconds));
    return buf;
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

std::string resolvedLaunchCommandPreview(const LaunchProfile& profile) {
    if (!profile.command.empty()) {
        return profile.command;
    }
    switch (profile.preset) {
    case LaunchPreset::ClaudeCode:
        return resolveClaudeCliPath();
    case LaunchPreset::Codex:
        return resolveCodexCliPath();
    case LaunchPreset::ClaudeLegacy:
        return "claude";
    case LaunchPreset::CustomLegacy:
        return "cmd.exe";
    case LaunchPreset::Gemini:
        return "gemini";
    }
    return {};
}

bool isExecPreset(LaunchPreset preset) {
    return preset == LaunchPreset::ClaudeCode || preset == LaunchPreset::Codex;
}

std::string providerNameForAgent(std::string_view agent_id, const LaunchProfile& profile) {
    if (isEranaId(agent_id)) {
        return "gemini";
    }
    return launchPresetName(profile.preset);
}

}  // namespace

void AppWindow::renderChatLine(const ChatLine& line) {
    if (!chat_display_) {
        return;
    }
    if (SendMessageW(chat_display_, WM_GETTEXTLENGTH, 0, 0) > 0) {
        richAppend(chat_display_, L"\r\n", kDimText, false);
    }

    std::wstring sender = toUpperCopy(line.sender);
    richAppend(chat_display_, L"[" + sender + L"]\r\n", line.color, true);
    appendStructuredRichText(chat_display_, line.text, line.color, false, true);
}

void AppWindow::reloadChatDisplay() {
    if (!chat_display_) {
        return;
    }
    clearRich(chat_display_);
    {
        std::lock_guard lock(chat_mutex_);
        for (const auto& line : chat_lines_) {
            renderChatLine(line);
        }
    }
    finishRich(chat_display_);
    SendMessageW(chat_display_, WM_VSCROLL, SB_BOTTOM, 0);
}

std::filesystem::path AppWindow::teamPlanPath() const {
    if (target_project_path_.empty()) {
        return {};
    }
    std::error_code ec;
    std::filesystem::path project_root = std::filesystem::u8path(target_project_path_);
    if (std::filesystem::is_regular_file(project_root, ec)) {
        project_root = project_root.parent_path();
    }
    project_root = std::filesystem::absolute(project_root, ec).lexically_normal();
    if (project_root.empty()) {
        return {};
    }
    return project_root / "TEAM_PLAN.md";
}

std::string AppWindow::buildTeamPlanMarkdown() const {
    std::vector<ChatLine> plan_lines;
    {
        std::lock_guard lock(chat_mutex_);
        size_t begin = std::min(current_session_chat_start_index_, chat_lines_.size());
        for (size_t index = begin; index < chat_lines_.size(); ++index) {
            const auto& line = chat_lines_[index];
            if (line.plan_related) {
                plan_lines.push_back(line);
            }
        }
    }

    std::ostringstream out;
    out << "# TEAM_PLAN\n\n";
    out << "Generated by Wizard Team App. This file captures the planning conversation and the latest planning state for the active run.\n\n";
    out << "- Session: " << (session_title_.empty() ? "(untitled session)" : session_title_) << "\n";
    out << "- Phase: " << currentPhaseLabel() << "\n";
    out << "- Mode: " << (run_mode_ == TeamRunMode::Simple ? "simple" : "full") << "\n";
    out << "- Updated: " << timestampForFilename() << "\n";
    out << "- Project: " << teamPlanPath().parent_path().generic_string() << "\n\n";

    out << "## Task\n\n";
    if (trimCopy(current_task_utf8_).empty()) {
        out << "_No task is recorded for this session yet._\n\n";
    } else {
        out << markdownFence(current_task_utf8_) << "\n";
    }

    out << "## Deferred Follow-ups\n\n";
    if (deferred_follow_up_notes_.empty()) {
        out << "_No deferred follow-ups are currently queued._\n\n";
    } else {
        for (const auto& note : deferred_follow_up_notes_) {
            out << "- " << note << "\n";
        }
        out << "\n";
    }

    out << "## Current Planning Snapshot\n\n";
    bool wrote_snapshot = false;
    if (!trimCopy(erasmus_plan_).empty()) {
        out << "### Erasmus Latest Plan\n\n";
        out << markdownFence(erasmus_plan_) << "\n";
        wrote_snapshot = true;
    }

    for (const auto& worker_id : { std::string("worker-1"), std::string("worker-2"), std::string("worker-3") }) {
        auto it = worker_subplan_states_.find(worker_id);
        if (it == worker_subplan_states_.end()) {
            continue;
        }

        if (!trimCopy(it->second.assignment).empty()) {
            out << "### " << worker_id << " Current Assignment\n\n";
            out << markdownFence(it->second.assignment) << "\n";
            wrote_snapshot = true;
        }
        if (!trimCopy(it->second.plan).empty()) {
            out << "### " << worker_id << " Current Sub-plan\n\n";
            out << markdownFence(it->second.plan) << "\n";
            wrote_snapshot = true;
        }
        if (!trimCopy(it->second.erasmus_review).empty()) {
            out << "### " << worker_id << " Latest Erasmus Review\n\n";
            out << markdownFence(it->second.erasmus_review) << "\n";
            wrote_snapshot = true;
        }
        if (!trimCopy(it->second.fenrus_review).empty()) {
            out << "### " << worker_id << " Latest Fenrus Review\n\n";
            out << markdownFence(it->second.fenrus_review) << "\n";
            wrote_snapshot = true;
        }
    }

    if (!wrote_snapshot) {
        out << "_No planning state has been captured yet._\n\n";
    }

    out << "## Planning Transcript\n\n";
    if (plan_lines.empty()) {
        out << "_No planning transcript has been captured yet._\n";
        return out.str();
    }

    size_t entry_index = 0;
    for (const auto& line : plan_lines) {
        ++entry_index;
        std::string sender = wideToUtf8Local(line.sender);
        if (trimCopy(sender).empty()) {
            sender = "Unknown";
        }
        out << "### " << entry_index << ". " << sender << "\n\n";
        out << markdownFence(wideToUtf8Local(line.text)) << "\n";
    }
    return out.str();
}

void AppWindow::refreshTeamPlanFile() {
    auto now = GetTickCount64();
    if (now - last_team_plan_refresh_tick_ < 5000) {
        return;
    }
    last_team_plan_refresh_tick_ = now;

    std::filesystem::path path = teamPlanPath();
    if (path.empty()) {
        return;
    }

    std::error_code ec;
    std::filesystem::create_directories(path.parent_path(), ec);
    if (ec) {
        return;
    }

    std::string markdown = buildTeamPlanMarkdown();
    if (markdown.empty()) {
        return;
    }

    std::filesystem::path tmp = path;
    tmp += ".tmp";
    {
        std::ofstream out(tmp, std::ios::binary | std::ios::trunc);
        if (!out) {
            return;
        }
        out << markdown;
        if (!out) {
            return;
        }
    }

    std::filesystem::rename(tmp, path, ec);
    if (ec) {
        std::filesystem::remove(path, ec);
        ec.clear();
        std::filesystem::rename(tmp, path, ec);
    }
}

void AppWindow::renderSummaryView() {
    if (!summary_text_) {
        return;
    }

    clearRich(summary_text_);
    richAppend(summary_text_, L"SUMMARY\r\n", kAccent, true);
    if (run_mode_ == TeamRunMode::Simple) {
        richAppend(summary_text_, L"Outcome, executor result, validation, and run metrics.\r\n\r\n", kDimText, false);
    } else {
        richAppend(summary_text_, L"Outcome, worker results, validation, and run metrics.\r\n\r\n", kDimText, false);
    }

    richAppend(summary_text_, L"## Task\r\n", kAccent, true);
    appendStructuredRichText(summary_text_, toWide(current_task_utf8_) + L"\r\n", kTextColor, false, true);
    if (!target_project_path_.empty()) {
        richAppend(summary_text_, L"\r\n## Target Project\r\n", kAccent, true);
        appendStructuredRichText(summary_text_, toWide(target_project_path_) + L"\r\n", kDimText, false, true);
        std::filesystem::path planning_path = teamPlanPath();
        appendStructuredRichText(summary_text_, L"Planning transcript: " + planning_path.wstring() + L"\r\n", kDimText, false, true);
        std::filesystem::path plan_path = std::filesystem::u8path(target_project_path_) / "FINAL_TEAM_PLAN.md";
        appendStructuredRichText(summary_text_, L"Plan path: " + plan_path.wstring() + L"\r\n", kDimText, false, true);
    }
    if (!project_summary_.empty()) {
        richAppend(summary_text_, L"\r\n## Project Snapshot\r\n", RGB(255, 110, 220), true);
        appendStructuredRichText(summary_text_, toWide(project_summary_) + L"\r\n", kTextColor, false, true);
    }

    richAppend(summary_text_, L"\r\n## Providers\r\n", kAccent, true);
    std::vector<const TreeAgent*> flat_agents;
    flattenTreeAgents(tree_agents_, flat_agents);
    for (const TreeAgent* agent : flat_agents) {
        if (!agent) {
            continue;
        }
        std::wstring line = toWide(agent->id) + L": " + toWide(launchPresetName(profileForAgent(agent->id).preset));
        if (!agent->status.empty()) {
            line += L"  [" + toWide(agent->status) + L"]";
        }
        richAppend(summary_text_, line + L"\r\n", kTextColor, false);
    }

    if (run_mode_ == TeamRunMode::Simple) {
        std::string executor_id = synthesisAgentId();
        richAppend(summary_text_, L"\r\n## Executor Result\r\n", kAccent, true);
        richAppend(summary_text_, L"### " + toWide(executor_id) + L"\r\n", RGB(255, 110, 220), true);
        std::wstring executor_text = toWide(last_completed_response_[executor_id]);
        if (trimCopy(executor_text).empty()) {
            executor_text = L"No executor completion summary was captured.";
        }
        appendStructuredRichText(summary_text_, executor_text + L"\r\n\r\n", kTextColor, false, true);
    } else {
        richAppend(summary_text_, L"\r\n## Worker Results\r\n", kAccent, true);
        for (const auto& worker : { std::string("worker-1"), std::string("worker-2"), std::string("worker-3") }) {
            richAppend(summary_text_, L"### " + toWide(worker) + L"\r\n", RGB(255, 110, 220), true);
            std::wstring worker_text = toWide(last_completed_response_[worker]);
            if (trimCopy(worker_text).empty()) {
                worker_text = L"No worker completion summary was captured for this lane.";
            }
            appendStructuredRichText(summary_text_, worker_text + L"\r\n", kTextColor, false, true);
            richAppend(summary_text_, L"\r\n", kTextColor, false);
        }
    }

    richAppend(summary_text_, L"## " + toWide(synthesisAgentId()) +
        (run_mode_ == TeamRunMode::Simple ? L" Execution Summary\r\n" : L" Synthesis\r\n"), kAccent, true);
    std::wstring synthesis_text = toWide(synthesis_result_);
    if (trimCopy(synthesis_text).empty()) {
        synthesis_text = L"No synthesis summary was captured. The app reconstructed this summary from the available agent outputs.";
    }
    appendStructuredRichText(summary_text_, synthesis_text + L"\r\n",
        synthesisAgentId() == "fenrus" ? kFenrusColor : kErasmusColor, false, true);

    richAppend(summary_text_, L"\r\n## " + toWide(validationAgentId()) + L" Validation\r\n", kAccent, true);
    std::wstring validation_text = toWide(validation_result_);
    if (trimCopy(validation_text).empty()) {
        validation_text = L"No validation summary was captured. The app reconstructed this summary from the available agent outputs.";
    }
    appendStructuredRichText(summary_text_, validation_text + L"\r\n",
        validationAgentId() == "erasmus" ? kErasmusColor : kFenrusColor, false, true);

    richAppend(summary_text_, L"\r\n## Metrics\r\n", kAccent, true);
    std::wostringstream metrics;
    metrics << L"- agent launches: " << token_metrics_.total_agent_calls << L"\r\n"
            << L"- interactive sessions: " << token_metrics_.interactive_sessions << L"\r\n"
            << L"- local preprocessing: " << token_metrics_.local_llm_calls << L"\r\n"
            << L"- fallbacks: " << token_metrics_.fallback_count << L"\r\n";
    if (token_metrics_.subworker_light_model_launches + token_metrics_.subworker_strong_model_launches > 0) {
        metrics << L"- subworker light model: " << token_metrics_.subworker_light_model_launches << L"\r\n"
                << L"- subworker strong model: " << token_metrics_.subworker_strong_model_launches << L"\r\n";
        if (token_metrics_.subworker_escalations > 0) {
            metrics << L"- model escalations: " << token_metrics_.subworker_escalations << L"\r\n";
        }
    }
    appendStructuredRichText(summary_text_, metrics.str(), kTextColor, false, true);

    finishRich(summary_text_);
    SendMessageW(summary_text_, WM_VSCROLL, SB_TOP, 0);
}

bool AppWindow::areAllTreeAgentsSettled() const {
    std::vector<const TreeAgent*> flat;
    flattenTreeAgents(tree_agents_, flat);
    if (flat.empty()) {
        return false;
    }
    for (const TreeAgent* agent : flat) {
        if (!agent) {
            continue;
        }
        if (isEranaId(agent->id)) {
            continue;
        }
        if (agent->status != "done" && agent->status != "complete") {
            return false;
        }
    }
    return true;
}

bool AppWindow::summaryNeedsRefresh() const {
    if (!summary_text_) {
        return false;
    }
    std::wstring text = trimCopy(controlText(summary_text_));
    if (text.empty()) {
        return true;
    }
    std::wstring upper = toUpperCopy(text);
    return upper == L"SUMMARY" ||
        upper.find(L"WAITING FOR THE CURRENT TEAM RUN TO FINISH") != std::wstring::npos;
}

void AppWindow::ensureSummaryVisibleContent() {
    if (!summary_text_) {
        return;
    }

    bool settled = areAllTreeAgentsSettled();
    if (!settled && phase_ != Phase::Complete && phase_ != Phase::Idle) {
        bool all_idle = pending_agent_resumes_.empty();
        for (auto* proc : agents_.getAll()) {
            if (proc && (proc->awaitingResponse() || proc->hProcess)) {
                all_idle = false;
                break;
            }
        }
        if (all_idle && !last_completed_response_.empty()) {
            settled = true;
        }
    }
    if (phase_ != Phase::Complete && !settled) {
        return;
    }
    if (!summaryNeedsRefresh() && phase_ == Phase::Complete &&
        (!trimCopy(toWide(synthesis_result_)).empty() || !trimCopy(toWide(validation_result_)).empty())) {
        return;
    }

    if (synthesis_result_.empty()) {
        if (auto it = last_completed_response_.find(synthesisAgentId()); it != last_completed_response_.end()) {
            synthesis_result_ = it->second;
        }
    }
    if (validation_result_.empty()) {
        if (auto it = last_completed_response_.find(validationAgentId()); it != last_completed_response_.end()) {
            validation_result_ = it->second;
        }
    }

    if (phase_ != Phase::Complete && settled) {
        if (phase_ == Phase::Synthesis) {
            if (synthesis_result_.empty()) {
                if (auto it = last_completed_response_.find(synthesisAgentId());
                    it != last_completed_response_.end()) {
                    synthesis_result_ = it->second;
                }
            }
            if (!synthesis_result_.empty()) {
                addChatLine(L"System",
                    L"Recovered Erasmus's final synthesis from the completed agent outputs after the run settled.",
                    kDimText);
                onSynthesisDone(synthesis_result_);
            }
            return;
        }

        if (phase_ == Phase::Validation) {
            if (validation_result_.empty()) {
                if (auto it = last_completed_response_.find(validationAgentId());
                    it != last_completed_response_.end()) {
                    validation_result_ = it->second;
                }
            }
            if (!validation_result_.empty()) {
                addChatLine(L"System",
                    L"Recovered Fenrus's validation result from the completed agent outputs after the run settled.",
                    kDimText);
                onValidationDone(validation_result_);
            }
            return;
        }

        setPhase(Phase::Complete, "summary_recovered");
        setStatusText(0, L"Complete");
        updateAgentStatus("erasmus", leaderBaselineStatus("erasmus"));
        updateAgentStatus("fenrus", leaderBaselineStatus("fenrus"));
        addChatLine(L"System",
            L"Recovered the final summary from the completed agent outputs after the run settled.",
            kDimText);
    }

    renderSummaryView();
}

std::wstring AppWindow::buildReadableTerminalTranscript(const std::string& agent_id, bool show_low_signal) const {
    std::string transcript = buildAgentTranscript(agent_id);
    if (transcript.empty()) {
        return L"NO SIGNAL\nSelect an agent terminal to watch the live session or wait for output.";
    }

    constexpr size_t kMaxLines = 2000;
    size_t total_lines = countTranscriptLines(transcript);
    size_t skipped_lines = 0;
    std::string_view visible = transcript;
    if (total_lines > kMaxLines) {
        skipped_lines = total_lines - kMaxLines;
        size_t start = 0;
        size_t remaining_to_skip = skipped_lines;
        while (remaining_to_skip > 0) {
            size_t newline = transcript.find('\n', start);
            if (newline == std::string::npos) {
                break;
            }
            start = newline + 1;
            --remaining_to_skip;
        }
        visible = std::string_view(transcript).substr(start);
    }

    std::wostringstream out;
    if (skipped_lines > 0) {
        out << L"... [earlier session output truncated (" << skipped_lines << L" lines)] ...\n";
    }
    out << buildReadableTerminalSegment(visible, show_low_signal);
    return out.str();
}

std::wstring AppWindow::buildTerminalMetaText(const std::string& agent_id) const {
    if (agent_id.empty()) {
        return L"No agent selected.";
    }
    std::wstring label = displayNameForAgentId(agent_id);
    std::wstring provider = L"none";
    std::wstring status = L"idle";
    std::wstring backend = L"n/a";
    LaunchProfile active_profile = profileForAgent(agent_id);
    if (const TreeAgent* agent = findTreeAgent(tree_agents_, agent_id)) {
        label = agent->label;
        if (!agent->status.empty()) {
            status = toWide(agent->status);
        }
    }
    if (auto* proc = latestProcessForAgent(agent_id)) {
        backend = proc->usesStreamJsonTransport() ? L"stream-json" :
            (proc->usesCodexExecTransport() ? L"CLI exec" :
            (proc->isInteractive() ? L"PTY" : L"legacy pipe"));
        active_profile = proc->launch_profile;
        if (proc->status == AgentStatus::Error) {
            status = L"error";
        }
    } else {
        backend = (isExecPreset(active_profile.preset) &&
            active_profile.interactive_backend == SessionBackend::ConPty)
            ? L"CLI exec"
            : L"legacy pipe";
    }
    provider = toWide(providerNameForAgent(agent_id, active_profile));

    std::wstring meta = label + L"  |  provider: " + provider +
        L"  |  backend: " + backend + L"  |  status: " + status +
        L"  |  source: " + std::wstring(active_profile.use_default ? L"default" : L"override") +
        L"  |  danger: " + std::wstring(active_profile.dangerous_mode ? L"on" : L"off");
    std::string status_reason = buildAgentStatusReason(agent_id);
    if (!trimCopy(status_reason).empty() && status_reason != "none") {
        meta += L"  |  reason: " + utf8ToWideLocal(ellipsizeUtf8(status_reason, 120));
    }
    std::string command_preview = resolvedLaunchCommandPreview(active_profile);
    if (!command_preview.empty()) {
        meta += L"  |  command: " + utf8ToWideLocal(ellipsizeUtf8(command_preview, 84));
    }
    return meta;
}

void AppWindow::renderSelectedTerminalReadable() {
    if (!terminal_rich_) {
        return;
    }
    if (selected_terminal_agent_id_.empty()) {
        terminal_last_rendered_size_ = 0;
        terminal_last_rendered_agent_id_.clear();
        terminal_last_rendered_transcript_.clear();
        terminal_last_rendered_meta_text_.clear();
        terminal_last_rendered_truncated_ = false;
        clearRich(terminal_rich_);
        richAppend(terminal_rich_, L"READABLE TERMINAL VIEW\r\n", kAccent, true);
        richAppend(terminal_rich_, L"Select an agent to see the readable terminal timeline.\r\n", kDimText, false);
        finishRich(terminal_rich_);
        return;
    }

    std::wstring meta_text = buildTerminalMetaText(selected_terminal_agent_id_);
    std::string transcript = buildAgentTranscript(selected_terminal_agent_id_);
    constexpr size_t kMaxLines = 2000;
    size_t total_lines = countTranscriptLines(transcript);
    bool truncated = total_lines > kMaxLines;

    bool agent_changed = terminal_last_rendered_agent_id_ != selected_terminal_agent_id_;
    bool meta_changed = terminal_last_rendered_meta_text_ != meta_text;
    bool mode_changed = terminal_last_rendered_show_low_signal_ != terminal_show_low_signal_;
    bool transcript_shrank = transcript.size() < terminal_last_rendered_transcript_.size();
    bool transcript_rewritten =
        !terminal_last_rendered_transcript_.empty() &&
        transcript.size() >= terminal_last_rendered_transcript_.size() &&
        !transcript.starts_with(terminal_last_rendered_transcript_);
    bool can_incrementally_append =
        !agent_changed &&
        !meta_changed &&
        !mode_changed &&
        !terminal_last_rendered_truncated_ &&
        !truncated &&
        !terminal_last_rendered_transcript_.empty() &&
        !transcript_shrank &&
        !transcript_rewritten &&
        transcript.size() > terminal_last_rendered_transcript_.size() &&
        terminal_last_rendered_transcript_.back() == '\n';

    if (!agent_changed &&
        !meta_changed &&
        !mode_changed &&
        !transcript_rewritten &&
        transcript.size() == terminal_last_rendered_transcript_.size()) {
        return;
    }

    if (can_incrementally_append) {
        std::string delta = transcript.substr(terminal_last_rendered_transcript_.size());
        std::wstring appended = buildReadableTerminalSegment(delta, terminal_show_low_signal_);
        if (!appended.empty()) {
            appendStructuredRichText(
                terminal_rich_,
                appended,
                kTextColor,
                true,
                terminal_show_low_signal_);
            SendMessageW(terminal_rich_, WM_VSCROLL, SB_BOTTOM, 0);
        }
    } else {
        clearRich(terminal_rich_);
        richAppend(terminal_rich_, L"READABLE TERMINAL VIEW\r\n", kAccent, true);
        appendStructuredRichText(
            terminal_rich_,
            meta_text + L"\r\n\r\n",
            kDimText,
            false,
            true);
        appendStructuredRichText(
            terminal_rich_,
            buildReadableTerminalTranscript(selected_terminal_agent_id_, terminal_show_low_signal_),
            kTextColor,
            true,
            terminal_show_low_signal_);
        finishRich(terminal_rich_);
        SendMessageW(terminal_rich_, WM_VSCROLL, SB_BOTTOM, 0);
    }

    terminal_last_rendered_size_ = transcript.size();
    terminal_last_rendered_agent_id_ = selected_terminal_agent_id_;
    terminal_last_rendered_transcript_ = std::move(transcript);
    terminal_last_rendered_meta_text_ = std::move(meta_text);
    terminal_last_rendered_truncated_ = truncated;
    terminal_last_rendered_show_low_signal_ = terminal_show_low_signal_;
}

void AppWindow::addChatLine(const std::wstring& sender, const std::wstring& text, COLORREF color, bool plan_related) {
    {
        std::lock_guard lock(chat_mutex_);
        chat_lines_.push_back({ sender, text, color, plan_related });
        renderChatLine(chat_lines_.back());
    }
    SendMessageW(chat_display_, WM_VSCROLL, SB_BOTTOM, 0);
    refreshTeamPlanFile();
}
