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

using team_app::trimCopy;
using team_app::isEranaId;
using team_app::kEranaId;
using team_app::findTreeAgent;
using team_app::flattenTreeAgents;

// kEranaId, trimCopy, isEranaId, findTreeAgent, flattenTreeAgents — now in team_types.h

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

// isEranaId — now in team_types.h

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
    InvalidateRect(rich, nullptr, FALSE);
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
    const auto collapse_first_quoted_path = [&](std::wstring& value) {
        const size_t first_quote = value.find(L'"');
        if (first_quote == std::wstring::npos) {
            return;
        }
        const size_t second_quote = value.find(L'"', first_quote + 1);
        if (second_quote == std::wstring::npos || second_quote <= first_quote + 1) {
            return;
        }
        const std::wstring quoted = value.substr(first_quote + 1, second_quote - first_quote - 1);
        if (quoted.find(L'\\') == std::wstring::npos && quoted.find(L'/') == std::wstring::npos) {
            return;
        }
        size_t slash = quoted.find_last_of(L"\\/");
        const std::wstring file_name = slash == std::wstring::npos ? quoted : quoted.substr(slash + 1);
        value.replace(first_quote + 1, second_quote - first_quote - 1, file_name);
    };
    if (startsWithWide(line, L"[Codex] command_execution:") ||
        startsWithWide(line, L"[Team App] command:")) {
        collapse_first_quoted_path(line);
    }
    return line;
}

bool isLowSignalReadableLine(std::wstring_view line) {
    return startsWithWide(line, L"[Team App] queued") ||
        startsWithWide(line, L"[Team App] turn started") ||
        startsWithWide(line, L"[Team App] turn completed") ||
        startsWithWide(line, L"[Team App] thread:") ||
        startsWithWide(line, L"[Team App] prompt:") ||
        startsWithWide(line, L"[Team App] cwd:") ||
        startsWithWide(line, L"[Team App] command:") ||
        startsWithWide(line, L"[Codex] command_execution:") ||
        startsWithWide(line, L"[Codex] mcp_tool_call");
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

std::vector<team_app::DocumentRun> structuredRunsForLine(std::wstring_view line,
                                                         COLORREF base_color,
                                                         StructuredLineKind kind) {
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
    return { team_app::DocumentRun{ std::wstring(line), color, bold } };
}

std::vector<team_app::DocumentRun> hiddenTracePlaceholderRuns(int hidden_lines) {
    std::wostringstream msg;
    msg << L"... " << hidden_lines << L" low-signal session line";
    if (hidden_lines != 1) {
        msg << L"s";
    }
    msg << L" hidden. Enable Show Trace to reveal them.";
    return { team_app::DocumentRun{ msg.str(), kDimText, false } };
}

void appendStructuredDocumentLine(team_app::DocumentModel& document,
                                  std::wstring_view line,
                                  COLORREF base_color,
                                  StructuredLineKind kind) {
    document.appendLine(structuredRunsForLine(line, base_color, kind));
}

void appendStructuredDocument(team_app::DocumentModel& document,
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
        document.appendLine(hiddenTracePlaceholderRuns(hidden_lines));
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
            document.appendBlankLine();
            continue;
        }
        appendStructuredDocumentLine(document, line, base_color, classifyStructuredLine(line));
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

// findTreeAgent, flattenTreeAgents — now in team_types.h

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
    if (chat_document_.lineCount() > 0) {
        chat_document_.appendBlankLine();
    }
    std::wstring sender = toUpperCopy(line.sender);
    chat_document_.appendLine(L"[" + sender + L"]", line.color, true);
    appendStructuredDocument(chat_document_, line.text, line.color, false, true);
}

void AppWindow::reloadChatDisplay() {
    unsigned long long start_tick = GetTickCount64();
    chat_document_.clear();
    {
        std::lock_guard lock(chat_mutex_);
        for (const auto& line : wf_.chat_lines) {
            renderChatLine(line);
        }
    }
    chat_view_.setModel(&chat_document_);
    chat_view_.scrollToBottom();
    appendUiTraceTiming("chat_update", GetTickCount64() - start_tick,
        "lines=" + std::to_string(chat_document_.lineCount()));
}

std::filesystem::path AppWindow::teamPlanPath() const {
    if (wf_.target_project_path.empty()) {
        return {};
    }
    std::error_code ec;
    std::filesystem::path project_root = std::filesystem::u8path(wf_.target_project_path);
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
        size_t begin = std::min(current_session_chat_start_index_, wf_.chat_lines.size());
        for (size_t index = begin; index < wf_.chat_lines.size(); ++index) {
            const auto& line = wf_.chat_lines[index];
            if (line.plan_related) {
                plan_lines.push_back(line);
            }
        }
    }

    std::ostringstream out;
    out << "# TEAM_PLAN\n\n";
    out << "Generated by Wizard Team App. This file captures the planning conversation and the latest planning state for the active run.\n\n";
    out << "- Session: " << (wf_.session_title.empty() ? "(untitled session)" : wf_.session_title) << "\n";
    out << "- Phase: " << currentPhaseLabel() << "\n";
    out << "- Mode: " << teamRunModeWireValue(wf_.run_mode) << "\n";
    out << "- Updated: " << timestampForFilename() << "\n";
    out << "- Project: " << teamPlanPath().parent_path().generic_string() << "\n\n";

    out << "## Task\n\n";
    if (trimCopy(wf_.current_task_utf8).empty()) {
        out << "_No task is recorded for this session yet._\n\n";
    } else {
        out << markdownFence(wf_.current_task_utf8) << "\n";
    }

    out << "## Deferred Follow-ups\n\n";
    if (wf_.deferred_follow_up_notes.empty()) {
        out << "_No deferred follow-ups are currently queued._\n\n";
    } else {
        for (const auto& note : wf_.deferred_follow_up_notes) {
            out << "- " << note << "\n";
        }
        out << "\n";
    }

    out << "## Structured Follow-ups\n\n";
    if (wf_.follow_up_items.empty()) {
        out << "_No structured follow-up items are currently recorded._\n\n";
    } else {
        for (const auto& [item_id, item] : wf_.follow_up_items) {
            out << "- `" << item_id << "` [" << item.mode << "] owner=`" << item.target_owner
                << "` scope=`" << item.scope_kind << ":" << item.scope_id << "` status=`"
                << item.meta.status << "`\n";
            if (!trimCopy(item.detail).empty()) {
                out << "  " << item.detail << "\n";
            }
        }
        out << "\n";
    }

    out << "## Active Interventions\n\n";
    if (wf_.interventions.empty()) {
        out << "_No live interventions are currently recorded._\n\n";
    } else {
        for (const auto& [item_id, intervention] : wf_.interventions) {
            out << "- `" << item_id << "` [" << intervention.type << "] source=`"
                << intervention.source << "` target=`" << intervention.target_agent_id
                << "` status=`" << intervention.meta.status << "`\n";
            if (!trimCopy(intervention.instruction).empty()) {
                out << "  " << intervention.instruction << "\n";
            }
        }
        out << "\n";
    }

    out << "## Workflow Graph\n\n";
    if (wf_.workstreams.empty()) {
        out << "_No structured workflow graph has been captured yet._\n\n";
    } else {
        for (const auto& [workstream_id, workstream] : wf_.workstreams) {
            out << "- `" << workstream_id << "` -> `" << workstream.agent_id << "` ["
                << workstream.meta.status << "]";
            if (!workstream.meta.dependencies.empty()) {
                out << " deps=";
                for (size_t index = 0; index < workstream.meta.dependencies.size(); ++index) {
                    if (index > 0) {
                        out << ",";
                    }
                    out << workstream.meta.dependencies[index];
                }
            }
            if (workstream.accepted) {
                out << " accepted";
            }
            out << "\n";
        }
        if (!trimCopy(wf_.inspection_state.last_wait_reason).empty()) {
            out << "\nLatest wait reason: " << wf_.inspection_state.last_wait_reason << "\n\n";
        } else {
            out << "\n";
        }
    }

    out << "## Current Planning Snapshot\n\n";
    bool wrote_snapshot = false;
    if (!trimCopy(wf_.erasmus_plan).empty()) {
        out << "### Erasmus Latest Plan\n\n";
        out << markdownFence(wf_.erasmus_plan) << "\n";
        wrote_snapshot = true;
    }

    for (const auto& worker_id : team_app::workerIdsForCount(wf_.active_worker_count)) {
        auto it = wf_.worker_subplan_states.find(worker_id);
        if (it == wf_.worker_subplan_states.end()) {
            continue;
        }

        if (!trimCopy(it->second.assignment).empty()) {
            out << "### " << worker_id << " Current Assignment\n\n";
            out << markdownFence(it->second.assignment) << "\n";
            wrote_snapshot = true;
        }
        if (!trimCopy(it->second.plan).empty()) {
            out << "### " << worker_id << " Current Execution Structure\n\n";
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
    if (now - wf_.last_team_plan_refresh_tick < 5000) {
        return;
    }
    wf_.last_team_plan_refresh_tick = now;

    std::filesystem::path path = teamPlanPath();
    if (path.empty()) {
        return;
    }

    std::string markdown = buildTeamPlanMarkdown();
    if (markdown.empty()) {
        return;
    }
    {
        std::lock_guard lock(background_write_mutex_);
        queued_team_plan_write_ = PendingTeamPlanWrite{
            .generation = ++team_plan_write_generation_,
            .path = std::move(path),
            .markdown = std::move(markdown),
        };
    }
    startQueuedTeamPlanWrite();
}

void AppWindow::renderSummaryView() {
    unsigned long long start_tick = GetTickCount64();
    summary_document_.clear();
    summary_document_.appendLine(L"SUMMARY", kAccent, true);
    if (wf_.run_mode != TeamRunMode::Full) {
        summary_document_.appendLine(L"Outcome, executor result, validation, and run metrics.", kDimText, false);
    } else {
        summary_document_.appendLine(L"Outcome, worker results, validation, and run metrics.", kDimText, false);
    }
    summary_document_.appendBlankLine();

    summary_document_.appendLine(L"## Task", kAccent, true);
    appendStructuredDocument(summary_document_, toWide(wf_.current_task_utf8), kTextColor, false, true);
    if (!wf_.target_project_path.empty()) {
        summary_document_.appendBlankLine();
        summary_document_.appendLine(L"## Target Project", kAccent, true);
        appendStructuredDocument(summary_document_, toWide(wf_.target_project_path), kDimText, false, true);
        std::filesystem::path planning_path = teamPlanPath();
        appendStructuredDocument(summary_document_, L"Planning transcript: " + planning_path.wstring(), kDimText, false, true);
        std::filesystem::path plan_path = std::filesystem::u8path(wf_.target_project_path) / "FINAL_TEAM_PLAN.md";
        appendStructuredDocument(summary_document_, L"Plan path: " + plan_path.wstring(), kDimText, false, true);
    }
    if (!wf_.project_summary.empty()) {
        summary_document_.appendBlankLine();
        summary_document_.appendLine(L"## Project Snapshot", RGB(255, 110, 220), true);
        appendStructuredDocument(summary_document_, toWide(wf_.project_summary), kTextColor, false, true);
    }

    summary_document_.appendBlankLine();
    summary_document_.appendLine(L"## Providers", kAccent, true);
    std::vector<const TreeAgent*> flat_agents;
    flattenTreeAgents(wf_.tree_agents, flat_agents);
    for (const TreeAgent* agent : flat_agents) {
        if (!agent) {
            continue;
        }
        std::wstring line = toWide(agent->id) + L": " + toWide(launchPresetName(profileForAgent(agent->id).preset));
        if (!agent->status.empty()) {
            line += L"  [" + toWide(agent->status) + L"]";
        }
        summary_document_.appendLine(line, kTextColor, false);
    }

    if (wf_.run_mode != TeamRunMode::Full) {
        std::string executor_id = synthesisAgentId();
        summary_document_.appendBlankLine();
        summary_document_.appendLine(L"## Executor Result", kAccent, true);
        summary_document_.appendLine(L"### " + toWide(executor_id), RGB(255, 110, 220), true);
        std::wstring executor_text = toWide(wf_.last_completed_response[executor_id]);
        if (trimCopy(executor_text).empty()) {
            executor_text = L"No executor completion summary was captured.";
        }
        appendStructuredDocument(summary_document_, executor_text, kTextColor, false, true);
    } else {
        summary_document_.appendBlankLine();
        summary_document_.appendLine(L"## Worker Results", kAccent, true);
        for (const auto& worker : team_app::workerIdsForCount(wf_.active_worker_count)) {
            summary_document_.appendLine(L"### " + toWide(worker), RGB(255, 110, 220), true);
            std::wstring worker_text = toWide(wf_.last_completed_response[worker]);
            if (trimCopy(worker_text).empty()) {
                worker_text = L"No worker completion summary was captured for this lane.";
            }
            appendStructuredDocument(summary_document_, worker_text, kTextColor, false, true);
            summary_document_.appendBlankLine();
        }
    }

    summary_document_.appendLine(L"## " + toWide(synthesisAgentId()) +
        (wf_.run_mode == TeamRunMode::Full ? L" Synthesis" : L" Execution Summary"), kAccent, true);
    std::wstring synthesis_text = toWide(wf_.synthesis_result);
    if (trimCopy(synthesis_text).empty()) {
        synthesis_text = L"No synthesis summary was captured. The app reconstructed this summary from the available agent outputs.";
    }
    appendStructuredDocument(summary_document_, synthesis_text,
        synthesisAgentId() == "fenrus" ? kFenrusColor : kErasmusColor,
        false,
        true);

    summary_document_.appendBlankLine();
    summary_document_.appendLine(L"## " + toWide(validationAgentId()) + L" Validation", kAccent, true);
    std::wstring validation_text = toWide(wf_.validation_result);
    if (trimCopy(validation_text).empty()) {
        validation_text = L"No validation summary was captured. The app reconstructed this summary from the available agent outputs.";
    }
    appendStructuredDocument(summary_document_, validation_text,
        validationAgentId() == "erasmus" ? kErasmusColor : kFenrusColor,
        false,
        true);

    summary_document_.appendBlankLine();
    summary_document_.appendLine(L"## Metrics", kAccent, true);
    std::wostringstream metrics;
    metrics << L"- agent launches: " << wf_.token_metrics.total_agent_calls << L"\n"
            << L"- interactive sessions: " << wf_.token_metrics.interactive_sessions << L"\n"
            << L"- local preprocessing: " << wf_.token_metrics.local_llm_calls << L"\n"
            << L"- fallbacks: " << wf_.token_metrics.fallback_count << L"\n";
    if (wf_.token_metrics.subworker_light_model_launches + wf_.token_metrics.subworker_strong_model_launches > 0) {
        metrics << L"- subworker light model: " << wf_.token_metrics.subworker_light_model_launches << L"\n"
                << L"- subworker strong model: " << wf_.token_metrics.subworker_strong_model_launches << L"\n";
        if (wf_.token_metrics.subworker_escalations > 0) {
            metrics << L"- model escalations: " << wf_.token_metrics.subworker_escalations << L"\n";
        }
    }
    appendStructuredDocument(summary_document_, metrics.str(), kTextColor, false, true);

    summary_view_.setModel(&summary_document_);
    summary_view_.scrollToTop();
    summary_dirty_ = false;
    appendUiTraceTiming("summary_update", GetTickCount64() - start_tick,
        "lines=" + std::to_string(summary_document_.lineCount()));
}

void AppWindow::setSummaryPlaceholderText(const std::wstring& detail) {
    summary_document_.clear();
    summary_document_.appendLine(L"SUMMARY", kAccent, true);
    summary_document_.appendLine(detail, kDimText, false);
    summary_view_.setModel(&summary_document_);
    summary_view_.scrollToTop();
}

bool AppWindow::areAllTreeAgentsSettled() const {
    return ctrl_.areAllTreeAgentsSettled();
}

bool AppWindow::summaryNeedsRefresh() const {
    std::wstring text = trimCopy(summary_document_.plainText());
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
    if (console_wrapper_mode_) {
        summary_document_.clear();
        summary_document_.appendLine(L"SUMMARY", kAccent, true);
        summary_document_.appendBlankLine();
        if (trimCopy(console_summary_text_).empty()) {
            summary_document_.appendLine(L"Waiting for the console runtime summary.", kDimText, false);
        } else {
            appendStructuredDocument(summary_document_,
                                     toWide(console_summary_text_),
                                     kTextColor,
                                     false,
                                     true);
        }
        summary_view_.setModel(&summary_document_);
        return;
    }

    bool settled = areAllTreeAgentsSettled();
    if (!settled && wf_.phase != Phase::Complete && wf_.phase != Phase::Idle) {
        bool all_idle = wf_.pending_agent_resumes.empty();
        for (auto* proc : agents_.getAll()) {
            if (proc && (proc->awaitingResponse() || proc->hProcess)) {
                all_idle = false;
                break;
            }
        }
        if (all_idle && !wf_.last_completed_response.empty()) {
            settled = true;
        }
    }
    if (wf_.phase != Phase::Complete && !settled) {
        return;
    }
    if (!summaryNeedsRefresh() && wf_.phase == Phase::Complete &&
        (!trimCopy(toWide(wf_.synthesis_result)).empty() || !trimCopy(toWide(wf_.validation_result)).empty())) {
        return;
    }

    if (wf_.synthesis_result.empty()) {
        if (auto it = wf_.last_completed_response.find(synthesisAgentId()); it != wf_.last_completed_response.end()) {
            wf_.synthesis_result = it->second;
        }
    }
    if (wf_.validation_result.empty()) {
        if (auto it = wf_.last_completed_response.find(validationAgentId()); it != wf_.last_completed_response.end()) {
            wf_.validation_result = it->second;
        }
    }

    if (wf_.phase != Phase::Complete && settled) {
        if (wf_.phase == Phase::Synthesis) {
            if (wf_.synthesis_result.empty()) {
                if (auto it = wf_.last_completed_response.find(synthesisAgentId());
                    it != wf_.last_completed_response.end()) {
                    wf_.synthesis_result = it->second;
                }
            }
            if (!wf_.synthesis_result.empty()) {
                addChatLine(L"System",
                    L"Recovered Erasmus's final synthesis from the completed agent outputs after the run settled.",
                    kDimText);
                onSynthesisDone(wf_.synthesis_result);
            }
            return;
        }

        if (wf_.phase == Phase::Validation) {
            if (wf_.validation_result.empty()) {
                if (auto it = wf_.last_completed_response.find(validationAgentId());
                    it != wf_.last_completed_response.end()) {
                    wf_.validation_result = it->second;
                }
            }
            if (!wf_.validation_result.empty()) {
                addChatLine(L"System",
                    L"Recovered Fenrus's validation result from the completed agent outputs after the run settled.",
                    kDimText);
                onValidationDone(wf_.validation_result);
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
    if (const TreeAgent* agent = findTreeAgent(wf_.tree_agents, agent_id)) {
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
    const auto completed_it = wf_.last_completed_response.find(agent_id);
    if (!latestProcessForAgent(agent_id) &&
        derivedVisibleStatus(agent_id) == "supervising" &&
        completed_it != wf_.last_completed_response.end() &&
        !trimCopy(completed_it->second).empty()) {
        meta +=
            L"\nShowing the last completed leader transcript while active worker lanes continue.";
    }
    return meta;
}

void AppWindow::rebuildReadableTerminalCache(const std::string& agent_id,
                                             const std::string& transcript,
                                             const std::wstring& meta_text,
                                             bool truncated) {
    auto& cache = terminal_readable_cache_[agent_id];
    cache.transcript = transcript;
    cache.meta_text = meta_text;
    cache.truncated = truncated;
    cache.filtered_hidden_lines = 0;
    cache.filtered_placeholder_pending = false;
    cache.filtered_document.clear();
    cache.trace_document.clear();

    auto init_document = [&](team_app::DocumentModel& document) {
        document.appendLine(L"READABLE TERMINAL VIEW", kAccent, true);
        appendStructuredDocument(document, meta_text, kDimText, false, true);
        document.appendBlankLine();
    };

    init_document(cache.filtered_document);
    init_document(cache.trace_document);

    if (transcript.empty()) {
        const std::wstring empty_text = L"NO SIGNAL\nSelect an agent terminal to watch the live session or wait for output.";
        appendStructuredDocument(cache.filtered_document, empty_text, kDimText, false, true);
        appendStructuredDocument(cache.trace_document, empty_text, kDimText, false, true);
        return;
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

    if (skipped_lines > 0) {
        std::wostringstream skipped;
        skipped << L"... [earlier session output truncated (" << skipped_lines << L" lines)] ...";
        cache.filtered_document.appendLine(skipped.str(), kDimText, false);
        cache.trace_document.appendLine(skipped.str(), kDimText, false);
    }

    std::wistringstream in(utf8ToWideLocal(std::string(visible)));
    std::wstring line;
    int hidden_lines = 0;
    while (std::getline(in, line)) {
        line = normalizeReadableTerminalLine(std::move(line));
        const StructuredLineKind kind = classifyStructuredLine(line);
        if (line.empty()) {
            if (hidden_lines > 0) {
                cache.filtered_document.appendLine(hiddenTracePlaceholderRuns(hidden_lines));
                hidden_lines = 0;
            }
            cache.filtered_document.appendBlankLine();
            cache.trace_document.appendBlankLine();
            continue;
        }

        appendStructuredDocumentLine(cache.trace_document, line, kTextColor, kind);
        if (isLowSignalReadableLine(line)) {
            ++hidden_lines;
            continue;
        }
        if (hidden_lines > 0) {
            cache.filtered_document.appendLine(hiddenTracePlaceholderRuns(hidden_lines));
            hidden_lines = 0;
        }
        appendStructuredDocumentLine(cache.filtered_document, line, kTextColor, kind);
    }

    if (hidden_lines > 0) {
        cache.filtered_document.appendLine(hiddenTracePlaceholderRuns(hidden_lines));
        cache.filtered_hidden_lines = hidden_lines;
        cache.filtered_placeholder_pending = true;
    }
}

void AppWindow::appendReadableTerminalDelta(const std::string& agent_id,
                                            std::string_view delta) {
    auto it = terminal_readable_cache_.find(agent_id);
    if (it == terminal_readable_cache_.end() || delta.empty()) {
        return;
    }

    auto& cache = it->second;
    std::wistringstream in(utf8ToWideLocal(std::string(delta)));
    std::wstring line;
    while (std::getline(in, line)) {
        line = normalizeReadableTerminalLine(std::move(line));
        const StructuredLineKind kind = classifyStructuredLine(line);
        if (line.empty()) {
            cache.trace_document.appendBlankLine();
            if (cache.filtered_hidden_lines > 0) {
                cache.filtered_hidden_lines = 0;
                cache.filtered_placeholder_pending = false;
            }
            cache.filtered_document.appendBlankLine();
            continue;
        }

        appendStructuredDocumentLine(cache.trace_document, line, kTextColor, kind);
        if (isLowSignalReadableLine(line)) {
            ++cache.filtered_hidden_lines;
            if (cache.filtered_placeholder_pending) {
                cache.filtered_document.replaceLastLine(hiddenTracePlaceholderRuns(cache.filtered_hidden_lines));
            } else {
                cache.filtered_document.appendLine(hiddenTracePlaceholderRuns(cache.filtered_hidden_lines));
                cache.filtered_placeholder_pending = true;
            }
            continue;
        }

        cache.filtered_hidden_lines = 0;
        cache.filtered_placeholder_pending = false;
        appendStructuredDocumentLine(cache.filtered_document, line, kTextColor, kind);
    }
}

void AppWindow::updateReadableTerminalCache(const std::string& agent_id) {
    if (agent_id.empty()) {
        return;
    }

    unsigned long long start_tick = GetTickCount64();
    std::wstring meta_text = buildTerminalMetaText(agent_id);
    std::string transcript = buildAgentTranscript(agent_id);
    constexpr size_t kMaxLines = 2000;
    const bool truncated = countTranscriptLines(transcript) > kMaxLines;

    auto it = terminal_readable_cache_.find(agent_id);
    if (it == terminal_readable_cache_.end()) {
        rebuildReadableTerminalCache(agent_id, transcript, meta_text, truncated);
        appendUiTraceTiming("terminal_update", GetTickCount64() - start_tick,
            "agent=" + agent_id + " | mode=rebuild");
        return;
    }

    auto& cache = it->second;
    const bool meta_changed = cache.meta_text != meta_text;
    const bool transcript_shrank = transcript.size() < cache.transcript.size();
    const bool transcript_rewritten =
        !cache.transcript.empty() &&
        transcript.size() >= cache.transcript.size() &&
        !transcript.starts_with(cache.transcript);
    const bool can_append =
        !meta_changed &&
        !cache.truncated &&
        !truncated &&
        !cache.transcript.empty() &&
        !transcript_shrank &&
        !transcript_rewritten &&
        transcript.size() > cache.transcript.size() &&
        cache.transcript.back() == '\n';

    if (!meta_changed &&
        cache.truncated == truncated &&
        transcript.size() == cache.transcript.size() &&
        !transcript_rewritten) {
        return;
    }

    if (can_append) {
        appendReadableTerminalDelta(agent_id, std::string_view(transcript).substr(cache.transcript.size()));
        cache.transcript = std::move(transcript);
        appendUiTraceTiming("terminal_update", GetTickCount64() - start_tick,
            "agent=" + agent_id + " | mode=append");
        return;
    }

    rebuildReadableTerminalCache(agent_id, transcript, meta_text, truncated);
    appendUiTraceTiming("terminal_update", GetTickCount64() - start_tick,
        "agent=" + agent_id + " | mode=rebuild");
}

const team_app::DocumentModel* AppWindow::selectedReadableTerminalDocument() const {
    if (selected_terminal_agent_id_.empty()) {
        return &terminal_placeholder_document_;
    }
    auto it = terminal_readable_cache_.find(selected_terminal_agent_id_);
    if (it == terminal_readable_cache_.end()) {
        return &terminal_placeholder_document_;
    }
    return terminal_show_low_signal_ ? &it->second.trace_document : &it->second.filtered_document;
}

std::string AppWindow::readableTerminalTextForSelectedAgent() const {
    const team_app::DocumentModel* document = selectedReadableTerminalDocument();
    return document ? toUtf8(document->plainText()) : std::string{};
}

void AppWindow::refreshSelectedReadableTerminalView() {
    readable_terminal_view_.setModel(selectedReadableTerminalDocument());
}

void AppWindow::renderSelectedTerminalReadable() {
    if (selected_terminal_agent_id_.empty()) {
        terminal_placeholder_document_.clear();
        terminal_placeholder_document_.appendLine(L"READABLE TERMINAL VIEW", kAccent, true);
        terminal_placeholder_document_.appendLine(L"Select an agent to see the readable terminal timeline.", kDimText, false);
        readable_terminal_view_.setModel(&terminal_placeholder_document_);
        readable_terminal_view_.scrollToBottom();
        terminal_last_rendered_size_ = 0;
        terminal_last_rendered_agent_id_.clear();
        terminal_last_rendered_transcript_.clear();
        terminal_last_rendered_meta_text_.clear();
        terminal_last_rendered_truncated_ = false;
        return;
    }

    const bool agent_changed = terminal_last_rendered_agent_id_ != selected_terminal_agent_id_;
    if (agent_changed && !latestProcessForAgent(selected_terminal_agent_id_)) {
        restoreDeferredRuntimeSessionsForAgent(selected_terminal_agent_id_);
    }
    updateReadableTerminalCache(selected_terminal_agent_id_);
    refreshSelectedReadableTerminalView();
    if (agent_changed) {
        readable_terminal_view_.scrollToBottom();
    }

    const auto cache_it = terminal_readable_cache_.find(selected_terminal_agent_id_);
    if (cache_it != terminal_readable_cache_.end()) {
        terminal_last_rendered_size_ = cache_it->second.transcript.size();
        terminal_last_rendered_transcript_ = cache_it->second.transcript;
        terminal_last_rendered_meta_text_ = cache_it->second.meta_text;
        terminal_last_rendered_truncated_ = cache_it->second.truncated;
    } else {
        terminal_last_rendered_size_ = 0;
        terminal_last_rendered_transcript_.clear();
        terminal_last_rendered_meta_text_.clear();
        terminal_last_rendered_truncated_ = false;
    }
    terminal_last_rendered_agent_id_ = selected_terminal_agent_id_;
    terminal_last_rendered_show_low_signal_ = terminal_show_low_signal_;
}

void AppWindow::addChatLine(const std::wstring& sender, const std::wstring& text, COLORREF color, bool plan_related) {
    ChatLine line;
    {
        std::lock_guard lock(chat_mutex_);
        wf_.chat_lines.push_back({ sender, text, color, plan_related });
        line = wf_.chat_lines.back();
    }
    renderChatLine(line);
    chat_view_.setModel(&chat_document_);
    markSummaryDirty();
    refreshTeamPlanFile();
}
