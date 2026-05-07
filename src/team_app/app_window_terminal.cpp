#include "app_window.h"

#include "launch_profile_utils.h"
#include "platform_utils.h"
#include "resources.h"
#include "team_app_core_terminal.h"  // Phase F4: app_window.h dropped this; keep here.
#include "team_workflow_controller.h"

#include <algorithm>
#include <cctype>
#include <cstdlib>
#include <filesystem>
#include <fstream>
#include <sstream>
#include <string_view>
#include <vector>
#include <windowsx.h>

using namespace team_app;

namespace {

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

std::wstring displayNameForAgentIdLocal(std::string_view agent_id) {
    return utf8ToWideLocal(team_app::displayNameForAgentIdUtf8(agent_id));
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

std::string providerNameForAgentLocal(std::string_view agent_id, const LaunchProfile& profile) {
    if (isEranaId(agent_id)) {
        return "gemini";
    }
    return launchPresetName(profile.preset);
}

constexpr COLORREF kTerminalUserColor = RGB(214, 232, 244);
constexpr COLORREF kTerminalErrorColor = RGB(170, 80, 80);

std::string utf8PathStringLocal(const std::filesystem::path& path) {
    const std::u8string value = path.u8string();
    return std::string(value.begin(), value.end());
}

std::string envStringLocal(const char* name) {
    if (!name) {
        return {};
    }
    const char* raw = std::getenv(name);
    if (!raw) {
        return {};
    }
    return trimCopy(std::string(raw));
}

bool envFlagEnabledLocal(const char* name, bool default_value = true) {
    const std::string value = toLowerCopy(envStringLocal(name));
    if (value.empty()) {
        return default_value;
    }
    if (value == "0" || value == "false" || value == "off" || value == "no") {
        return false;
    }
    if (value == "1" || value == "true" || value == "on" || value == "yes") {
        return true;
    }
    return default_value;
}

std::string safePipeSegmentLocal(std::string_view value) {
    std::string result;
    result.reserve(std::min<size_t>(value.size(), 96));
    for (unsigned char ch : value) {
        if (std::isalnum(ch) || ch == '-' || ch == '_') {
            result.push_back(static_cast<char>(ch));
        } else {
            result.push_back('-');
        }
        if (result.size() >= 96) {
            break;
        }
    }
    while (!result.empty() && result.front() == '-') {
        result.erase(result.begin());
    }
    while (!result.empty() && result.back() == '-') {
        result.pop_back();
    }
    return result.empty() ? std::string("session") : result;
}

std::filesystem::path envPathLocal(const char* name) {
    const std::string value = envStringLocal(name);
    if (value.empty()) {
        return {};
    }
    return std::filesystem::u8path(value);
}

std::wstring quoteForPowerShellSingleQuotedLocal(std::wstring value) {
    size_t pos = 0;
    while ((pos = value.find(L'\'', pos)) != std::wstring::npos) {
        value.insert(pos, 1, L'\'');
        pos += 2;
    }
    return value;
}

bool terminateProcessByPidLocal(unsigned int pid, DWORD timeout_ms) {
    if (pid == 0) {
        return true;
    }
    HANDLE process = OpenProcess(PROCESS_TERMINATE | SYNCHRONIZE, FALSE, pid);
    if (!process) {
        return !isProcessRunningPortable(pid);
    }
    TerminateProcess(process, 0);
    WaitForSingleObject(process, timeout_ms);
    CloseHandle(process);
    return !isProcessRunningPortable(pid);
}

}  // namespace

void AppWindow::sendTerminalInputToSelectedAgent() {
    const ManagedTerminalSnapshot control_snapshot = selectedTerminalControlSnapshot();
    if (!control_snapshot.terminal_writable) {
        pending_terminal_action_actor_ = "operator";
        return;
    }
    std::wstring text = controlTextLocal(terminal_input_);
    if (text.empty()) {
        pending_terminal_action_actor_ = "operator";
        return;
    }
    SetWindowTextW(terminal_input_, L"");

    const TreeAgent* agent = findTreeAgent(wf_->tree_agents, selected_terminal_agent_id_);
    std::wstring label = agent ? agent->label : displayNameForAgentIdLocal(selected_terminal_agent_id_);
    bool plan_related = wf_->phase == Phase::Planning || (agent && agent->status == "planning");
    addChatLine(L"User", L"[To " + label + L"] " + text, kTerminalUserColor, plan_related);
    if (isResumeCommand(text)) {
        resumePendingAgentPrompts(L"User", false);
        recordTerminalControlAction(selected_terminal_agent_id_,
                                    pending_terminal_action_actor_,
                                    toUtf8(text),
                                    "resume_pending_prompts");
        pending_terminal_action_actor_ = "operator";
        return;
    }
    if (console_wrapper_mode_) {
        nlohmann::json response;
        std::string error;
        if (!sendCommandToConsoleRuntime(
                nlohmann::json{{"cmd", "send_terminal"},
                               {"agent_id", selected_terminal_agent_id_},
                               {"text", toUtf8(text)}},
                5000,
                response,
                error)) {
            addChatLine(L"System",
                        L"Failed to dispatch terminal input to the console runtime.\n" +
                            toWide(error),
                        kTerminalErrorColor);
            recordTerminalControlAction(selected_terminal_agent_id_,
                                        pending_terminal_action_actor_,
                                        toUtf8(text),
                                        "console_dispatch_failed");
        } else {
            console_force_ui_apply_ = true;
            recordTerminalControlAction(selected_terminal_agent_id_,
                                        pending_terminal_action_actor_,
                                        toUtf8(text),
                                        trimCopy(response.value("terminal_control_mode", std::string{})) ==
                                                "queued_turn"
                                            ? "queued"
                                            : "sent");
        }
        pending_terminal_action_actor_ = "operator";
        return;
    }
    AgentProcess* proc = latestProcessForAgent(selected_terminal_agent_id_);
    if (proc && !proc->usesExecTransport()) {
        const bool ok = sendRuntimeInput(selected_terminal_agent_id_, toUtf8(text), true);
        recordTerminalControlAction(selected_terminal_agent_id_,
                                    pending_terminal_action_actor_,
                                    toUtf8(text),
                                    ok ? "sent" : "send_failed");
        pending_terminal_action_actor_ = "operator";
        return;
    }
    ctrl_.routePromptToAgent(selected_terminal_agent_id_, toUtf8(text), false,
        "manual-" + selected_terminal_agent_id_);
    recordTerminalControlAction(selected_terminal_agent_id_,
                                pending_terminal_action_actor_,
                                toUtf8(text),
                                "queued");
    pending_terminal_action_actor_ = "operator";
}

void AppWindow::sendTerminalPresetToSelectedAgent() {
    if (!selectedTerminalSessionWritable()) {
        return;
    }
    const std::string command = selectedTerminalPresetCommand();
    if (trimCopy(command).empty()) {
        return;
    }
    SetWindowTextW(terminal_input_, utf8ToWideLocal(command).c_str());
    sendTerminalInputToSelectedAgent();
}

bool AppWindow::selectedTerminalSessionWritable() const {
    return selectedTerminalControlSnapshot().terminal_writable;
}

std::string AppWindow::selectedTerminalPresetCommand() const {
    if (!terminal_preset_combo_) {
        return {};
    }
    const int selected = ComboBox_GetCurSel(terminal_preset_combo_);
    if (selected == CB_ERR) {
        return {};
    }
    const int length = ComboBox_GetLBTextLen(terminal_preset_combo_, selected);
    if (length <= 0) {
        return {};
    }
    std::wstring text(static_cast<size_t>(length + 1), L'\0');
    ComboBox_GetLBText(terminal_preset_combo_, selected, text.data());
    text.resize(static_cast<size_t>(length));
    return toUtf8(text);
}

void AppWindow::refreshTerminalPresetOptions() {
    if (!terminal_preset_combo_) {
        return;
    }

    const int previous_selection = ComboBox_GetCurSel(terminal_preset_combo_);
    std::string previous_value;
    if (previous_selection != CB_ERR) {
        previous_value = selectedTerminalPresetCommand();
    }

    ComboBox_ResetContent(terminal_preset_combo_);
    const ManagedTerminalSnapshot control_snapshot = selectedTerminalControlSnapshot();
    if (!control_snapshot.terminal_writable) {
        ComboBox_AddString(terminal_preset_combo_, L"No live terminal commands");
        ComboBox_SetCurSel(terminal_preset_combo_, 0);
        return;
    }

    std::vector<std::string> presets{"go on"};
    const std::string provider =
        providerNameForAgentLocal(selected_terminal_agent_id_,
                                  profileForAgent(selected_terminal_agent_id_));
    if (provider == "codex") {
        presets.push_back("/plan");
        presets.push_back("/permissions");
    } else if (startsWith(provider, "claude")) {
        presets.push_back("/effort low");
        presets.push_back("/effort medium");
        presets.push_back("/effort high");
    }

    int selection_index = 0;
    for (size_t index = 0; index < presets.size(); ++index) {
        ComboBox_AddString(terminal_preset_combo_,
                           utf8ToWideLocal(presets[index]).c_str());
        if (!previous_value.empty() && previous_value == presets[index]) {
            selection_index = static_cast<int>(index);
        }
    }
    ComboBox_SetCurSel(terminal_preset_combo_, selection_index);
}

WorkflowDelegate::ManagedTerminalSnapshot
AppWindow::terminalControlSnapshotForAgent(const std::string& agent_id) const {
    return terminalControlSnapshotForAgent(agent_id, buildManagedTerminalSnapshot());
}

WorkflowDelegate::ManagedTerminalSnapshot
AppWindow::terminalControlSnapshotForAgent(const std::string& agent_id,
                                           const nlohmann::json& managed_snapshot) const {
    if (trimCopy(agent_id).empty()) {
        return {};
    }
    AgentProcess* proc = latestProcessForAgent(agent_id);
    return mergeTerminalControlSnapshot(managedTerminalSnapshotForAgent(managed_snapshot, agent_id),
                                        providerNameForAgentLocal(agent_id, profileForAgent(agent_id)),
                                        proc != nullptr,
                                        proc ? proc->isDone() : true,
                                        proc ? proc->usesExecTransport() : false);
}

WorkflowDelegate::ManagedTerminalSnapshot AppWindow::selectedTerminalControlSnapshot() const {
    return terminalControlSnapshotForAgent(selected_terminal_agent_id_);
}

void AppWindow::recordTerminalControlAction(const std::string& agent_id,
                                            const std::string& actor,
                                            const std::string& text,
                                            const std::string& result) {
    const std::string normalized_agent = trimCopy(agent_id);
    if (normalized_agent.empty()) {
        return;
    }
    team_app::recordTerminalControlAction(last_terminal_control_action_by_agent_,
                                          normalized_agent,
                                          trimCopy(actor).empty() ? "operator"
                                                                  : trimCopy(actor),
                                          text,
                                          result,
                                          terminalControlSnapshotForAgent(normalized_agent),
                                          static_cast<unsigned long long>(GetTickCount64()));
}

void AppWindow::syncSingleAgentTerminalMirror() {
    if (!console_wrapper_mode_ ||
        wf_->run_mode != TeamRunMode::Agent ||
        !envFlagEnabledLocal("WIZARD_TEAM_APP_AGENT_MIRROR_ENABLED", true)) {
        stopSingleAgentTerminalMirror();
        return;
    }

    std::string agent_id;
    std::string transcript;
    const auto try_agent = [&](const std::string& candidate) -> bool {
        if (trimCopy(candidate).empty()) {
            return false;
        }
        auto it = remote_terminal_snapshots_.find(candidate);
        if (it == remote_terminal_snapshots_.end()) {
            return false;
        }
        if (trimCopy(it->second).empty()) {
            return false;
        }
        agent_id = candidate;
        transcript = it->second;
        return true;
    };

    if (!try_agent(selected_terminal_agent_id_) &&
        !try_agent(selected_agent_id_) &&
        !try_agent("erasmus")) {
        for (const auto& [candidate_id, candidate_text] : remote_terminal_snapshots_) {
            if (!trimCopy(candidate_text).empty()) {
                agent_id = candidate_id;
                transcript = candidate_text;
                break;
            }
        }
    }

    if (trimCopy(agent_id).empty() || transcript.empty()) {
        return;
    }

    if (single_agent_terminal_mirror_log_path_.empty()) {
        const std::filesystem::path base_dir =
            !run_artifact_dir_.empty() ? run_artifact_dir_ : artifact_dir_;
        single_agent_terminal_mirror_log_path_ = base_dir / "single_agent_terminal.log";
    }
    if (single_agent_terminal_mirror_capture_path_.empty()) {
        single_agent_terminal_mirror_capture_path_ =
            envPathLocal("WIZARD_TEAM_APP_AGENT_MIRROR_CAPTURE_PATH");
    }

    const std::string title_suffix = trimCopy(
        wf_->session_title.empty() ? wf_->current_task_utf8 : wf_->session_title);
    const std::string title =
        title_suffix.empty() ? "Team App Single Agent" : "Team App Single Agent - " + title_suffix;

    const auto write_full_log = [&](const std::string& text) {
        try {
            std::filesystem::create_directories(single_agent_terminal_mirror_log_path_.parent_path());
            std::ofstream output(single_agent_terminal_mirror_log_path_, std::ios::binary | std::ios::trunc);
            if (!output) {
                return false;
            }
            output << "[Team App] visible single-agent terminal mirror\n"
                   << "[Team App] title: " << title << "\n"
                   << "[Team App] agent: " << agent_id << "\n\n"
                   << text;
            return true;
        } catch (...) {
            return false;
        }
    };

    const auto append_log_delta = [&](std::string_view delta) {
        try {
            std::ofstream output(single_agent_terminal_mirror_log_path_, std::ios::binary | std::ios::app);
            if (!output) {
                return false;
            }
            output.write(delta.data(), static_cast<std::streamsize>(delta.size()));
            return true;
        } catch (...) {
            return false;
        }
    };

    const bool needs_full_refresh =
        single_agent_terminal_mirror_title_ != title ||
        single_agent_terminal_mirror_agent_id_ != agent_id ||
        !startsWith(transcript, single_agent_terminal_mirror_last_text_);
    if (needs_full_refresh) {
        if (!write_full_log(transcript)) {
            return;
        }
    } else if (transcript.size() > single_agent_terminal_mirror_last_text_.size()) {
        const std::string_view delta =
            std::string_view(transcript).substr(single_agent_terminal_mirror_last_text_.size());
        if (!append_log_delta(delta)) {
            return;
        }
    }

    if (single_agent_terminal_mirror_capture_path_ != std::filesystem::path{} &&
        (needs_full_refresh || !single_agent_terminal_mirror_capture_only_)) {
        try {
            std::filesystem::create_directories(single_agent_terminal_mirror_capture_path_.parent_path());
            std::ofstream capture(single_agent_terminal_mirror_capture_path_, std::ios::binary | std::ios::trunc);
            if (capture) {
                capture << nlohmann::json{
                    {"title", title},
                    {"agent_id", agent_id},
                    {"log_path", utf8PathStringLocal(single_agent_terminal_mirror_log_path_)},
                    {"mode", "capture"},
                }.dump(2);
            }
            single_agent_terminal_mirror_capture_only_ = true;
        } catch (...) {
        }
    }

    const bool managed_mirror_active =
        single_agent_terminal_mirror_managed_ &&
        single_agent_terminal_mirror_pid_ != 0 &&
        isProcessRunningPortable(single_agent_terminal_mirror_pid_);
    if (single_agent_terminal_mirror_managed_ &&
        single_agent_terminal_mirror_pid_ != 0 && !managed_mirror_active) {
        // Managed terminal exited (user closed window or shell quit). Clear bookkeeping
        // so the relaunch below isn't suppressed.
        single_agent_terminal_mirror_pid_ = 0;
        single_agent_terminal_mirror_managed_ = false;
    }
    const bool mirror_active =
        single_agent_terminal_mirror_process_ != nullptr || managed_mirror_active;
    if (!single_agent_terminal_mirror_capture_only_ &&
        (!mirror_active || single_agent_terminal_mirror_title_ != title)) {
        stopSingleAgentTerminalMirror();
        write_full_log(transcript);

        const std::wstring powershell = utf8ToWideLocal(resolveWizardPwshExePortable());
        const std::wstring escaped_title = quoteForPowerShellSingleQuotedLocal(toWide(title));
        const std::wstring escaped_path =
            quoteForPowerShellSingleQuotedLocal(single_agent_terminal_mirror_log_path_.wstring());
        const std::wstring script =
            L"$Host.UI.RawUI.WindowTitle = '" + escaped_title +
            L"'; $path = '" + escaped_path +
            L"'; if (!(Test-Path -LiteralPath $path)) { New-Item -ItemType File -Path $path -Force | Out-Null }; " +
            L"Get-Content -LiteralPath $path -Wait -Encoding UTF8";
        const std::string powershell_utf8 = wideToUtf8Portable(powershell);
        bool launched = false;

        if (envFlagEnabledLocal("WIZARD_USE_MANAGED_TERMINAL_CMDLET", true)) {
            const std::string session_id = "teamapp-mirror-" + safePipeSegmentLocal(agent_id);
            const std::string pipe_name = "wizard-" + session_id;
            const auto psq = [](const std::string& value) {
                return quoteForPowerShellSingleQuotedLocal(utf8ToWideLocal(value));
            };
            const std::wstring invoke_script =
                L"$ErrorActionPreference = 'Stop'; "
                L"$env:WIZARD_USE_MANAGED_TERMINAL_CMDLET = '1'; "
                L"$result = Start-WizardManagedTerminal "
                L"-Provider 'teamapp' "
                L"-CommandScript '" + quoteForPowerShellSingleQuotedLocal(script) + L"' "
                L"-SessionId '" + psq(session_id) + L"' "
                L"-Title '" + psq(title) + L"' "
                L"-Cwd '" +
                quoteForPowerShellSingleQuotedLocal(std::filesystem::current_path().wstring()) + L"' "
                L"-PwshExe '" + quoteForPowerShellSingleQuotedLocal(powershell) + L"' "
                L"-CurrentWindow "
                L"-Env @{ "
                L"'WIZARD_TEAM_APP_AGENT_ID' = '" + psq(agent_id) + L"'; "
                L"'WIZARD_TEAM_APP_MIRROR_LOG' = '" + escaped_path + L"'; "
                L"'WIZARD_PWSH_CONTROL_PIPE' = '" + psq(pipe_name) + L"'; "
                L"'WIZARD_TEAM_APP_MIRROR' = '1' "
                L"}; "
                L"$result | ConvertTo-Json -Compress -Depth 6";
            const CommandResult launch_result = agents_.runCommand(
                {
                    powershell_utf8.empty() ? std::string("powershell.exe") : powershell_utf8,
                    "-NoLogo",
                    "-NoProfile",
                    "-ExecutionPolicy",
                    "Bypass",
                    "-Command",
                    wideToUtf8Portable(invoke_script),
                },
                utf8PathStringLocal(std::filesystem::current_path()),
                20000);
            const std::string payload_text =
                trimCopy(launch_result.stdout_output.empty()
                             ? launch_result.output
                             : launch_result.stdout_output);
            const nlohmann::json payload =
                nlohmann::json::parse(payload_text, nullptr, false);
            if (launch_result.success && payload.is_object()) {
                const unsigned int launcher_pid = payload.value("Pid", 0u);
                const unsigned int shell_pid = payload.value("ShellPid", 0u);
                const std::string display_host =
                    payload.value("TerminalDisplayHost", std::string{});
                const std::string shell_pipe =
                    payload.value("ShellPipe", payload.value("Pipe", std::string{}));
                if (shell_pid != 0) {
                    single_agent_terminal_mirror_pid_ = shell_pid;
                } else if (display_host != "windows_terminal") {
                    single_agent_terminal_mirror_pid_ = launcher_pid;
                } else {
                    appendRunLogEvent(
                        "single_agent_terminal_visible_failed",
                        "title=" + title +
                            " | spawn_via=start_wizard_managed_terminal" +
                            " | host=" + display_host +
                            " | launcher_pid=" + std::to_string(launcher_pid) +
                            " | error=missing_shell_pid");
                    single_agent_terminal_mirror_pid_ = 0;
                }
                launched = single_agent_terminal_mirror_pid_ != 0;
                single_agent_terminal_mirror_managed_ = launched;
                if (launched) {
                    appendRunLogEvent(
                        "single_agent_terminal_visible",
                        "pid=" + std::to_string(single_agent_terminal_mirror_pid_) +
                            " | launcher_pid=" + std::to_string(launcher_pid) +
                            " | pipe=" + shell_pipe +
                            " | title=" + title +
                            " | spawn_via=start_wizard_managed_terminal" +
                            " | host=" + display_host +
                            " | tab_color=" + payload.value("WtTabColor", std::string{}) +
                            " | pwsh=" + payload.value("ShellExecutable", std::string{}));
                }
            } else {
                appendRunLogEvent(
                    "single_agent_terminal_visible_failed",
                    "title=" + title +
                        " | spawn_via=start_wizard_managed_terminal" +
                        " | exit=" + std::to_string(launch_result.exit_code) +
                        " | error=" +
                        trimCopy(launch_result.stderr_output.empty()
                                     ? launch_result.output
                                     : launch_result.stderr_output));
            }
        }

        if (!launched) {
            std::wstring command_line =
                L"\"" + powershell + L"\" -NoLogo -NoExit -ExecutionPolicy Bypass -Command \"" +
                script + L"\"";
            STARTUPINFOW startup_info{};
            startup_info.cb = sizeof(startup_info);
            PROCESS_INFORMATION process_info{};
            if (CreateProcessW(nullptr,
                               command_line.data(),
                               nullptr,
                               nullptr,
                               FALSE,
                               CREATE_NEW_CONSOLE | CREATE_NEW_PROCESS_GROUP,
                               nullptr,
                               nullptr,
                               &startup_info,
                               &process_info)) {
                single_agent_terminal_mirror_process_ = process_info.hProcess;
                single_agent_terminal_mirror_pid_ = process_info.dwProcessId;
                single_agent_terminal_mirror_managed_ = false;
                CloseHandle(process_info.hThread);
                launched = true;
                appendRunLogEvent("single_agent_terminal_visible",
                                  "pid=" + std::to_string(single_agent_terminal_mirror_pid_) +
                                      " | title=" + title + " | host=classic_console");
            } else {
                appendRunLogEvent("single_agent_terminal_visible_failed",
                                  "title=" + title + " | host=classic_console | error=" +
                                      std::to_string(GetLastError()));
            }
        }
    }

    single_agent_terminal_mirror_title_ = title;
    single_agent_terminal_mirror_agent_id_ = agent_id;
    single_agent_terminal_mirror_last_text_ = std::move(transcript);
}

void AppWindow::stopSingleAgentTerminalMirror() {
    if (single_agent_terminal_mirror_process_) {
        TerminateProcess(single_agent_terminal_mirror_process_, 0);
        WaitForSingleObject(single_agent_terminal_mirror_process_, 1000);
        CloseHandle(single_agent_terminal_mirror_process_);
        single_agent_terminal_mirror_process_ = nullptr;
    } else if (single_agent_terminal_mirror_pid_ != 0) {
        // Managed mirrors (Start-WizardManagedTerminal) and classic mirrors both
        // need PID-based termination here; otherwise the stale Windows Terminal
        // tab keeps tailing the log file forever.
        terminateProcessByPidLocal(single_agent_terminal_mirror_pid_, 1000);
    }
    single_agent_terminal_mirror_pid_ = 0;
    single_agent_terminal_mirror_managed_ = false;
    single_agent_terminal_mirror_title_.clear();
    single_agent_terminal_mirror_agent_id_.clear();
    single_agent_terminal_mirror_last_text_.clear();
    single_agent_terminal_mirror_capture_only_ = false;
}


std::string AppWindow::nextTag(const std::string& prefix) {
    return ctrl_.nextTag(prefix);
}

std::string AppWindow::resolveAgentIdForProcess(const std::string& process_id) const {
    return ctrl_.resolveAgentIdForProcess(process_id);
}

AgentProcess* AppWindow::latestProcessForAgent(const std::string& agent_id) const {
    AgentProcess* latest = nullptr;
    for (auto* proc : runtimeSessions()) {
        if (proc && resolveAgentIdForProcess(proc->id) == agent_id) {
            latest = proc;
        }
    }
    return latest;
}

std::vector<AgentProcess*> AppWindow::runtimeSessions() const {
    return const_cast<AgentManager&>(agents_).getAll();
}

AgentProcess* AppWindow::runtimeSessionByProcessId(const std::string& process_id) const {
    if (process_id.empty()) {
        return nullptr;
    }
    for (auto* proc : runtimeSessions()) {
        if (proc && proc->id == process_id) {
            return proc;
        }
    }
    return nullptr;
}

std::string AppWindow::spawnRuntimeSession(const std::string& process_id,
                                           const std::string& role,
                                           const std::wstring& label,
                                           const LaunchProfile& profile,
                                           const std::string& prompt,
                                           const std::string& cwd) {
    if (!runtime_host_) {
        return {};
    }
    team_app::runtime::SessionCreateRequest request;
    request.id = process_id;
    request.role = role;
    request.label = label;
    request.launch_profile.preset = profile.preset;
    request.launch_profile.use_default = profile.use_default;
    request.launch_profile.follow_default_launcher = profile.follow_default_launcher;
    request.launch_profile.command = profile.command;
    request.launch_profile.args = profile.args;
    request.launch_profile.model = profile.model;
    request.launch_profile.reasoning_effort = profile.reasoning_effort;
    request.launch_profile.cwd = profile.cwd;
    request.launch_profile.dangerous_mode = profile.dangerous_mode;
    request.launch_profile.interactive_backend = profile.interactive_backend;
    request.launch_profile.wizard_bridge_mode = profile.wizard_bridge_mode;
    request.initial_prompt = prompt;
    request.working_directory = cwd;
    auto opened = runtime_host_->createSession(request);
    return opened.ok() ? std::string(opened.session->id()) : std::string{};
}

std::string AppWindow::restoreRuntimeSession(const nlohmann::json& state) {
    if (!runtime_host_) {
        return {};
    }
    auto opened = runtime_host_->restoreSession(state);
    return opened.ok() ? std::string(opened.session->id()) : std::string{};
}

void AppWindow::restoreDeferredRuntimeSessionsForAgent(const std::string& agent_id) {
    if (agent_id.empty() || deferred_restore_session_states_.empty()) {
        return;
    }

    const unsigned long long start_tick = GetTickCount64();
    bool restored_any = false;
    for (auto it = deferred_restore_session_states_.begin();
         it != deferred_restore_session_states_.end();) {
        const std::string process_id = it->value("id", std::string{});
        if (resolveAgentIdForProcess(process_id) != agent_id) {
            ++it;
            continue;
        }
        restoreRuntimeSession(*it);
        it = deferred_restore_session_states_.erase(it);
        restored_any = true;
    }

    if (restored_any) {
        appendUiTraceTiming("restore_session_replay",
                            GetTickCount64() - start_tick,
                            "agent=" + agent_id +
                                " | remaining=" +
                                std::to_string(deferred_restore_session_states_.size()));
    }
}

void AppWindow::clearRuntimeSessions() {
    if (runtime_host_) {
        runtime_host_->clearAll();
    } else {
        agents_.clearAll();
    }
}

bool AppWindow::queueRuntimePrompt(const std::string& process_id, const std::string& prompt,
                                   const std::string& tag, bool resume_context,
                                   bool prioritize) {
    if (!runtime_host_) {
        return false;
    }
    team_app::runtime::Session* session = runtime_host_->findSession(process_id);
    if (!session) {
        return false;
    }
    return session->queuePrompt({prompt, tag, resume_context, prioritize}).ok();
}

bool AppWindow::sendRuntimeInput(const std::string& agent_id, const std::string& text,
                                 bool append_newline) {
    AgentProcess* proc = latestProcessForAgent(agent_id);
    if (!proc || proc->isDone() || proc->usesExecTransport()) {
        return false;
    }
    proc->sendInput(text, append_newline);
    return true;
}

void AppWindow::resizeRuntimeSession(const std::string& agent_id, short cols, short rows) {
    AgentProcess* proc = latestProcessForAgent(agent_id);
    if (proc && proc->isInteractive()) {
        proc->resizeTerminal(cols, rows);
    }
}

bool AppWindow::pollRuntimeOutput() {
    if (!runtime_host_) {
        return false;
    }
    unsigned long long start_tick = GetTickCount64();
    bool saw_output = false;
    runtime_host_->pollOutput([this, &saw_output](team_app::runtime::Session& session,
                                                  const std::string& output) {
        const std::string agent_id = resolveAgentIdForProcess(std::string(session.id()));
        if (agent_id.empty()) {
            return;
        }
        if (!output.empty()) {
            saw_output = true;
        }
        if (automationCommandPending()) {
            if (selected_terminal_agent_id_ == agent_id) {
                terminal_selection_dirty_ = true;
            }
            return;
        }
        if (selected_terminal_agent_id_ == agent_id) {
            updateReadableTerminalCache(agent_id);
        }
        if (selected_terminal_agent_id_ == agent_id && current_tab_ == 1) {
            refreshSelectedReadableTerminalView();
        }
    });
    appendUiTraceTiming("output_poll", GetTickCount64() - start_tick);
    return saw_output;
}

bool AppWindow::pumpRuntimeSessions(bool flush_ui_on_output) {
    if (console_wrapper_mode_) {
        return false;
    }
    if (output_poll_in_progress_) {
        return false;
    }
    output_poll_in_progress_ = true;
    struct PollGuard { bool& flag; ~PollGuard() { flag = false; } } guard{ output_poll_in_progress_ };

    const bool saw_output = pollRuntimeOutput();
    bool state_transition = false;
    bool has_more_work = false;
    const auto service_automation_if_pending = [this]() {
        if (!automationCommandPending()) {
            return;
        }
        pollAutomation();
    };

    int transition_budget = 8;
    for (auto* proc : runtimeSessions()) {
        while (transition_budget > 0) {
            auto completed = proc->drainCompletedPrompt();
            if (!completed) {
                break;
            }
            handleCompletedPrompt(proc->id, *completed);
            service_automation_if_pending();
            state_transition = true;
            --transition_budget;
        }
        if (transition_budget == 0) {
            has_more_work = true;
            break;
        }
        if (proc->hasFinishedRun() && !proc->completionHandled) {
            handleAgentTermination(proc->id);
            service_automation_if_pending();
            markRuntimeSessionCompletionHandled(proc->id);
            state_transition = true;
            --transition_budget;
            if (transition_budget == 0) {
                has_more_work = true;
                break;
            }
        }
    }
    if (state_transition) {
        service_automation_if_pending();
        ctrl_.runStateConsistencyAudit(StateAuditTrigger::Transition);
        service_automation_if_pending();
        ctrl_.runOversight(false);
        service_automation_if_pending();
        maybeRunEranaAdvisoryPass();
        service_automation_if_pending();
        markSummaryDirty();
    }
    if (state_transition || has_more_work || (flush_ui_on_output && saw_output)) {
        flushDeferredUiRefreshes(false);
    }
    if (has_more_work) {
        PostMessage(hwnd_, WM_TIMER, IDT_OUTPUT_POLL, 0);
    }
    return saw_output || state_transition || has_more_work;
}

std::optional<nlohmann::json> AppWindow::snapshotRuntimeSession(const std::string& process_id) const {
    AgentProcess* proc = runtimeSessionByProcessId(process_id);
    if (!proc) {
        return std::nullopt;
    }
    return proc->snapshotState();
}

bool AppWindow::resumeRuntimeSession(const std::string& process_id) {
    if (!runtime_host_) {
        return false;
    }
    team_app::runtime::Session* session = runtime_host_->findSession(process_id);
    return session ? session->resumeRestoredQueue() : false;
}

bool AppWindow::interruptRuntimeSession(const std::string& agent_id, const std::string& reason,
                                        bool requeue_active_task) {
    AgentProcess* proc = latestProcessForAgent(agent_id);
    if (!proc || !proc->usesExecTransport() || !proc->awaitingResponse()) {
        return false;
    }
    return proc->interruptActiveRun(reason, requeue_active_task);
}

bool AppWindow::abortRuntimeSession(const std::string& agent_id, const std::string& reason) {
    AgentProcess* proc = latestProcessForAgent(agent_id);
    return proc ? proc->abortStalledRun(reason) : false;
}

void AppWindow::markRuntimeSessionCompletionHandled(const std::string& process_id) {
    if (AgentProcess* proc = runtimeSessionByProcessId(process_id)) {
        proc->completionHandled = proc->hasFinishedRun();
    }
}
