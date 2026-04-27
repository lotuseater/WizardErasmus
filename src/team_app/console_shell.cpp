#include "console_shell.h"

#include "app_window_followup_internal.h"
#include "runtime_api.h"             // Phase G2: console_shell.h fwd-decls runtime::Host.
#include "team_app_core_terminal.h"  // Phase G2: console_shell.h dropped this; keep here.
#include "console_wrapper_cleanup.h"
#include "launch_profile_utils.h"
#include "local_environment_note.h"
#include "managed_terminal_registry.h"
#include "managed_terminal_semantics.h"
#include "platform_utils.h"
#include "task_project_path.h"
#include "team_prompt_builder.h"
#include "team_shell_presentation.h"
#include "team_workflow_controller.h"
#include "team_types.h"
#include "terminal_buffer.h"
#include "win_cmdline.h"

#include <chrono>
#include <cstdlib>
#include <ctime>
#include <fstream>
#include <iomanip>
#include <iostream>
#include <sstream>
#include <thread>

#ifdef _WIN32
#include <windows.h>
#endif

namespace team_app {

namespace {

// Console runtime owns the durable Team App state. Runtime checkpoints can be
// less frequent because shutdown still forces a final snapshot.
constexpr unsigned long long kConsoleRestoreStatePersistIntervalMs = 60000ULL;
constexpr std::string_view kActiveAwaitingResponseReason =
    "executing current turn; waiting on agent response";

std::string utf8PathString(const std::filesystem::path& path) {
    const std::u8string value = path.u8string();
    return std::string(value.begin(), value.end());
}

unsigned long long steadyTickMs() {
    return static_cast<unsigned long long>(
        std::chrono::duration_cast<std::chrono::milliseconds>(
            std::chrono::steady_clock::now().time_since_epoch())
            .count());
}

std::string firstToken(const std::string& text) {
    size_t start = text.find_first_not_of(" \t");
    if (start == std::string::npos) return {};
    size_t end = text.find_first_of(" \t", start);
    return text.substr(start, end == std::string::npos ? std::string::npos : end - start);
}

std::string restAfterToken(const std::string& text) {
    size_t start = text.find_first_not_of(" \t");
    if (start == std::string::npos) return {};
    size_t end = text.find_first_of(" \t", start);
    if (end == std::string::npos) return {};
    size_t rest = text.find_first_not_of(" \t", end);
    if (rest == std::string::npos) return {};
    return text.substr(rest);
}

unsigned long long envUnsignedLongLongOrDefault(const char* name,
                                                unsigned long long fallback) {
    if (const char* env = std::getenv(name)) {
        std::string value = trimCopy(std::string(env));
        if (!value.empty()) {
            try {
                return static_cast<unsigned long long>(std::stoull(value));
            } catch (...) {
            }
        }
    }
    return fallback;
}

LaunchPreset presetFromName(const std::string& name) {
    std::string lower = toLowerCopy(name);
    if (lower == "claude-code" || lower == "claude" || lower == "claudecode") return LaunchPreset::ClaudeCode;
    if (lower == "codex") return LaunchPreset::Codex;
    if (lower == "claude-legacy" || lower == "claudelegacy") return LaunchPreset::ClaudeLegacy;
    if (lower == "custom-legacy" || lower == "customlegacy" || lower == "custom") return LaunchPreset::CustomLegacy;
    if (lower == "gemini") return LaunchPreset::Gemini;
    return LaunchPreset::ClaudeCode;
}

std::string presetName(LaunchPreset preset) {
    switch (preset) {
    case LaunchPreset::ClaudeCode: return "claude-code";
    case LaunchPreset::Codex: return "codex";
    case LaunchPreset::ClaudeLegacy: return "claude-legacy";
    case LaunchPreset::CustomLegacy: return "custom-legacy";
    case LaunchPreset::Gemini: return "gemini";
    }
    return "unknown";
}

std::size_t visiblePrimaryWorkerCountFromTree(const nlohmann::json& tree_agents) {
    if (!tree_agents.is_array()) {
        return 0;
    }
    for (const auto& root : tree_agents) {
        if (!root.is_object() || root.value("id", std::string{}) != "erasmus") {
            continue;
        }
        const auto children_it = root.find("children");
        if (children_it == root.end() || !children_it->is_array()) {
            continue;
        }
        std::size_t count = 0;
        for (const auto& child : *children_it) {
            if (child.is_object() && isPrimaryWorkerId(child.value("id", std::string{}))) {
                ++count;
            }
        }
        if (count > 0) {
            return count;
        }
    }
    return 0;
}

std::size_t visibleCompletedWorkerCountFromStatuses(const nlohmann::json& statuses) {
    if (!statuses.is_object()) {
        return 0;
    }
    std::size_t count = 0;
    for (auto it = statuses.begin(); it != statuses.end(); ++it) {
        if (!isPrimaryWorkerId(it.key()) || !it.value().is_string()) {
            continue;
        }
        const std::string status = trimCopy(it.value().get<std::string>());
        if (status == "done" || status == "complete") {
            ++count;
        }
    }
    return count;
}

bool parsePresetField(const std::string& value,
                      LaunchPreset& preset,
                      std::string& error_message) {
    const std::string lower = toLowerCopy(trimCopy(value));
    if (lower == "claude-code" || lower == "claude" || lower == "claudecode") {
        preset = LaunchPreset::ClaudeCode;
        return true;
    }
    if (lower == "codex") {
        preset = LaunchPreset::Codex;
        return true;
    }
    if (lower == "claude-legacy" || lower == "claudelegacy") {
        preset = LaunchPreset::ClaudeLegacy;
        return true;
    }
    if (lower == "custom-legacy" || lower == "customlegacy" || lower == "custom") {
        preset = LaunchPreset::CustomLegacy;
        return true;
    }
    if (lower == "gemini") {
        preset = LaunchPreset::Gemini;
        return true;
    }
    error_message = "launcher preset must be one of claude-code, codex, claude-legacy, custom-legacy, or gemini";
    return false;
}

bool consoleNeedsCmdWrapper(const std::string& command) {
    std::filesystem::path path(command);
    std::string ext = path.extension().string();
    std::transform(ext.begin(), ext.end(), ext.begin(), [](unsigned char ch) {
        return static_cast<char>(std::tolower(ch));
    });
    return ext == ".cmd" || ext == ".bat";
}

std::string readConsoleCommandFile(const std::filesystem::path& path) {
    std::ifstream in(path, std::ios::binary);
    if (!in) {
        return {};
    }
    return std::string(std::istreambuf_iterator<char>(in), std::istreambuf_iterator<char>());
}

std::filesystem::path consoleCommandTempPath(const char* suffix) {
    const auto root = std::filesystem::temp_directory_path() / "wizard_team_app_console_cmd";
    std::error_code ec;
    std::filesystem::create_directories(root, ec);
    std::ostringstream name;
    name << "cmd_"
         << static_cast<unsigned int>(currentProcessIdPortable()) << "_"
         << steadyTickMs() << "_"
         << std::hash<std::thread::id>{}(std::this_thread::get_id()) << "_"
         << suffix;
    return root / name.str();
}

std::string providerNameForAgent(const std::string& agent_id, const LaunchProfile& profile) {
    (void)agent_id;
    return launchPresetNamePortable(profile.preset);
}

std::string strictSupervisionRulesLocal() {
    return
        "This is a supervision-only turn. Do not do the work yourself. Do not edit files, do not run builds/tests, "
        "and do not write code in this turn. Use only the transcripts and the smallest necessary read-only checks. "
        "Return only the requested directive lines. No headings, bullets, code fences, or extra narrative.";
}

std::string markdownTimestampNow() {
    const auto now = std::chrono::system_clock::now();
    const std::time_t tt = std::chrono::system_clock::to_time_t(now);
    std::tm local_tm{};
#ifdef _WIN32
    localtime_s(&local_tm, &tt);
#else
    localtime_r(&tt, &local_tm);
#endif
    std::ostringstream out;
    out << std::put_time(&local_tm, "%Y-%m-%d %H:%M:%S");
    return out.str();
}

std::vector<std::string> staleFailoverCandidateAgentIds(const TeamWorkflowState& wf) {
    std::vector<std::string> candidates;
    for (const auto& [agent_id, pending] : wf.pending_agent_resumes) {
        if (pending.detail.find("automatically switched this agent to Codex") != std::string::npos) {
            candidates.push_back(agent_id);
        }
    }
    return candidates;
}

bool isNonBlockingLeaderSupervisionTag(const std::string& agent_id, const std::string& tag) {
    if (!isLeaderId(agent_id)) {
        return false;
    }
    return startsWith(tag, "oversight-") || startsWith(tag, "leader-note-");
}

void appendStateAuditIssueMarkdown(const std::filesystem::path& run_dir,
                                   const std::string& title,
                                   const std::string& detail) {
    if (run_dir.empty() || title.empty() || detail.empty()) {
        return;
    }

    std::error_code ec;
    std::filesystem::create_directories(run_dir, ec);
    const std::filesystem::path path = run_dir / "state_audit_issues.md";
    const bool new_file = !std::filesystem::exists(path, ec);
    std::ofstream out(path, std::ios::binary | std::ios::app);
    if (!out) {
        return;
    }
    if (new_file) {
        out << "# Team App State Audit Issues\n\n";
    }
    out << "## " << markdownTimestampNow() << " - " << title << "\n\n";
    out << detail << "\n\n";
}

std::uint32_t colorForChatRole(ChatLineRole role) {
    switch (role) {
    case ChatLineRole::System:  return 0x00F4E6D6;
    case ChatLineRole::Erasmus: return 0x00FFE800;
    case ChatLineRole::Fenrus:  return 0x0046D0FF;
    case ChatLineRole::Erana:   return 0x00B685FF;
    case ChatLineRole::Worker:  return 0x00A0D9FF;
    case ChatLineRole::Error:   return 0x005A5AFF;
    case ChatLineRole::User:    return 0x00FFC4BE;
    case ChatLineRole::Dim:     return 0x00A28D7E;
    }
    return 0x00F4E6D6;
}

std::string jsonStringField(const nlohmann::json& payload,
                            std::initializer_list<const char*> keys) {
    for (const char* key : keys) {
        auto it = payload.find(key);
        if (it == payload.end() || !it->is_string()) {
            continue;
        }
        const std::string value = trimCopy(it->get<std::string>());
        if (!value.empty()) {
            return value;
        }
    }
    return {};
}

std::optional<std::string> optionalJsonStringField(const nlohmann::json& payload,
                                                   std::initializer_list<const char*> keys) {
    for (const char* key : keys) {
        auto it = payload.find(key);
        if (it == payload.end() || !it->is_string()) {
            continue;
        }
        return trimCopy(it->get<std::string>());
    }
    return std::nullopt;
}

bool parseRunModeField(const nlohmann::json& payload,
                       TeamRunMode& mode,
                       std::string& error_message) {
    const std::optional<std::string> raw =
        optionalJsonStringField(payload, {"team_mode", "mode"});
    if (!raw.has_value()) {
        return false;
    }
    const std::string lower = toLowerCopy(*raw);
    if (lower == "agent") {
        mode = TeamRunMode::Agent;
        return true;
    }
    if (lower == "simple") {
        mode = TeamRunMode::Simple;
        return true;
    }
    if (lower == "full") {
        mode = TeamRunMode::Full;
        return true;
    }
    error_message = "team_mode must be agent, simple, or full";
    return false;
}

bool hasSubstantiveRestoredWorkflowState(const TeamWorkflowState& wf) {
    return wf.active_plan_draft.has_value() ||
        !wf.review_gates.empty() ||
        !wf.workstreams.empty() ||
        !wf.task_nodes.empty() ||
        !wf.completion_review_states.empty() ||
        !wf.pending_agent_resumes.empty() ||
        !wf.last_completed_response.empty() ||
        !trimCopy(wf.erasmus_plan).empty() ||
        !trimCopy(wf.erasmus_history).empty() ||
        !trimCopy(wf.fenrus_history).empty() ||
        !trimCopy(wf.synthesis_result).empty() ||
        !trimCopy(wf.validation_result).empty();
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

ConsoleShell::ConsoleShell(std::unique_ptr<runtime::Host> host)
    : wf_(std::make_unique<TeamWorkflowState>()),
      host_(std::move(host)),
      ctrl_storage_(std::make_shared<TeamWorkflowController>(*wf_)),
      ctrl_(*ctrl_storage_),
      environment_service_(std::make_unique<EnvironmentService>(*this)) {
    ctrl_.setDelegate(this);
    default_profile_.preset = LaunchPreset::Codex;
    default_profile_.interactive_backend =
        defaultSessionBackendForPresetPortable(default_profile_.preset);
    default_profile_.dangerous_mode = true;
    default_profile_ = normalizeLaunchProfileDefaultsPortable(default_profile_);
    wf_->run_mode = TeamRunMode::Full;
}

AutomationController::State ConsoleShell::automationState() {
    return {
        automation_prefix_,
        automation_cmd_path_,
        automation_resp_path_,
        automation_events_path_,
        run_log_path_,
        artifact_dir_,
        run_artifact_dir_,
        restore_state_path_,
        auto_last_seq_,
        keep_automation_artifacts_,
        headless_prompts_,
        automation_trust_decision_,
    };
}

int ConsoleShell::run(int argc, char** argv) {
    running_ = true;
    if (const char* env = std::getenv("WIZARD_TEAM_APP_HEADLESS_PROMPTS")) {
        headless_prompts_ = std::string_view(env) == "1";
    }
    if (const char* env = std::getenv("WIZARD_TEAM_APP_AUTOMATION_PREFIX")) {
        const std::string configured = trimCopy(std::string(env));
        if (!configured.empty()) {
            automation_prefix_ = configured;
        }
    } else if (trimCopy(automation_prefix_).empty() || trimCopy(automation_prefix_) == "_console") {
        automation_prefix_ = team_app::buildDefaultConsoleAutomationPrefix(
            currentProcessIdPortable());
    }

    // Capture the automation-mode signal from the inherited environment BEFORE
    // automation_controller_.init() runs. init() calls setEnvVarPortable() for
    // WIZARD_TEAM_APP_TEMP_DIR / WIZARD_TEAM_APP_RUN_ARTIFACT_DIR so the
    // children it spawns inherit the right artifact paths, but reading those
    // env vars AFTER init() would always return non-null and mask every
    // interactive launch as automation. WIZARD_TEAM_APP_GUI_WRAPPER_CHILD is
    // the explicit signal the GUI wrapper sets on its hidden console child.
    const bool automation_mode =
        std::getenv("WIZARD_TEAM_APP_AUTOMATION_PREFIX") != nullptr ||
        std::getenv("WIZARD_TEAM_APP_TEMP_DIR") != nullptr ||
        std::getenv("WIZARD_TEAM_APP_ARTIFACT_DIR") != nullptr ||
        std::getenv("WIZARD_TEAM_APP_GUI_WRAPPER_CHILD") != nullptr;
    if (const char* env = std::getenv("WIZARD_TEAM_APP_GUI_WRAPPER_PARENT_PID")) {
        try {
            wrapper_parent_pid_ = static_cast<unsigned int>(std::stoul(trimCopy(std::string(env))));
        } catch (...) {
            wrapper_parent_pid_ = 0;
        }
    }
    if (const char* env = std::getenv("WIZARD_TEAM_APP_GUI_WRAPPER_INSTANCE_ID")) {
        wrapper_instance_id_ = trimCopy(std::string(env));
    }

    std::vector<std::string> scripted_commands;
    std::string restore_path;
    std::string startup_task;
    std::string startup_follow_up;
    std::string startup_follow_up_agent;

    for (int i = 1; i < argc; ++i) {
        std::string arg = argv[i];
        if (arg == "--cmd" && i + 1 < argc) {
            scripted_commands.emplace_back(argv[++i]);
        } else if ((arg == "--restore-run" || arg == "--restore-session-id") && i + 1 < argc) {
            restore_path = argv[++i];
        } else if (arg == "--startup-task" && i + 1 < argc) {
            startup_task = argv[++i];
        } else if (arg == "--startup-follow-up" && i + 1 < argc) {
            startup_follow_up = argv[++i];
        } else if (arg == "--startup-follow-up-agent" && i + 1 < argc) {
            startup_follow_up_agent = argv[++i];
        }
    }

    std::cout << "Wizard Team App Console\n";
    std::cout << "Type 'help' for available commands.\n\n";
    std::cout.flush();

    automation_controller_.init(automationState(), *wf_, 0);

    auto shutdown_runtime = [this]() {
        // Emit run_end before tearing down automation so the event lands in
        // the same run-log file the GUI snapshot exposes via restore_refs.
        // Mirrors AppWindow::beginShutdown which emits run_end at the same
        // point in its lifecycle.
        onRunLogEvent("run_end", "");
        persistRestorableSessionState(true);
        stopBackgroundPoller();
        automation_controller_.shutdown(automationState(), *wf_);
        if (host_) host_->killAll();
    };

    if (!restore_path.empty()) {
        if (restoreSessionFromPath(std::filesystem::path(restore_path), false)) {
            std::cout << "Session restored. Phase: " << ctrl_.currentPhaseLabel()
                      << ", Agents: " << countTreeAgents(wf_->tree_agents) << "\n";
        } else {
            std::cout << "Failed to load restore state from: " << restore_path << "\n";
        }
    }

    refreshRecentRestoreEntries();

    startBackgroundPoller();

    if (!trimCopy(startup_task).empty()) {
        startTask(startup_task);
    }
    if (!trimCopy(startup_follow_up).empty()) {
        if (!trimCopy(startup_follow_up_agent).empty()) {
            selected_agent_id_ = startup_follow_up_agent;
            selected_terminal_agent_id_ = startup_follow_up_agent;
        }
        if (!dispatchFollowUpText(startup_follow_up)) {
            syncPrint("Failed to dispatch startup follow-up: no active session.");
        }
    }

    if (!scripted_commands.empty()) {
        for (const auto& cmd : scripted_commands) {
            std::cout << "> " << cmd << "\n";
            processCommand(cmd);
        }
        drainPendingWork();
        shutdown_runtime();
        return 0;
    }

    if (automation_mode) {
        while (running_) {
            std::this_thread::sleep_for(std::chrono::milliseconds(100));
        }
        shutdown_runtime();
        return 0;
    }

    std::string line;
    while (running_) {
        {
            std::lock_guard lock(print_mutex_);
            std::cout << consolePrompt() << std::flush;
        }
        if (!std::getline(std::cin, line)) break;
        std::string trimmed = trimCopy(line);
        if (trimmed.empty()) continue;
        if (terminal_mode_active_) {
            processTerminalLine(trimmed);
        } else {
            processCommand(trimmed);
        }
    }

    shutdown_runtime();
    return 0;
}

void ConsoleShell::processCommand(const std::string& line) {
    std::string cmd = toLowerCopy(firstToken(line));
    std::string args = restAfterToken(line);

    if (cmd == "help" || cmd == "?") cmdHelp();
    else if (cmd == "options") cmdOptions();
    else if (cmd == "set") cmdSet(args);
    else if (cmd == "launcher") cmdLauncher(args);
    else if (cmd == "fenrus") cmdFenrus(args);
    else if (cmd == "prompt") cmdPrompt(args);
    else if (cmd == "followup" || cmd == "follow-up") cmdFollowUp(args);
    else if (cmd == "restore") cmdRestore(args);
    else if (cmd == "sessions") cmdSessions();
    else if (cmd == "status") cmdStatus();
    else if (cmd == "agents" || cmd == "tree") cmdAgents();
    else if (cmd == "select") cmdSelect(args);
    else if (cmd == "chat") cmdChat(args);
    else if (cmd == "summary") cmdSummary();
    else if (cmd == "terminal") cmdTerminal(args);
    else if (cmd == "exit" || cmd == "quit") running_ = false;
    else std::cout << "Unknown command: " << cmd << ". Type 'help' for available commands.\n";
}

bool ConsoleShell::dispatchTerminalInputForTesting(const std::string& agent_id,
                                                   const std::string& text) {
    return dispatchTerminalInput(agent_id, text);
}

// ── Command handlers ─────────────────────────────────────────────

void ConsoleShell::cmdHelp() {
    std::cout <<
        "Commands:\n"
        "  help                   Show this help\n"
        "  options                Show current settings\n"
        "  set mode agent|simple|full   Set run mode\n"
        "  launcher <preset>      Set default launcher preset\n"
        "  fenrus <preset|default> Set Fenrus launcher override\n"
        "  set launcher <preset>  Set default launcher (claude-code, codex, claude-legacy, custom-legacy, gemini)\n"
        "  set fenrus <preset>    Set Fenrus launcher override (or 'default')\n"
        "  set dangerous on|off   Toggle dangerous mode\n"
        "  set command <cmd>      Set custom command override\n"
        "  prompt [text]          Start a new task (multiline if no text given)\n"
        "  followup [text]        Send follow-up to running/completed session\n"
        "  restore <path|latest|index|session-id> Restore a session\n"
        "  sessions               List recent restorable sessions\n"
        "  status                 Show phase, options, and agent summary\n"
        "  agents | tree          List agent tree with statuses\n"
        "  select <agent_id>      Select an agent for inspection\n"
        "  chat [n]               Show last n chat lines (default: all)\n"
        "  summary                Show session summary\n"
        "  terminal [agent_id]    Enter focused terminal mode for an agent\n"
        "  exit                   Quit\n";
}

void ConsoleShell::cmdOptions() {
    std::cout << "Mode:      " << teamRunModeWireValue(wf_->run_mode) << "\n"
              << "Launcher:  " << presetName(default_profile_.preset) << "\n"
              << "Fenrus:    " << (fenrus_launcher_override_ ? presetName(*fenrus_launcher_override_) : "(default)") << "\n"
              << "Dangerous: " << (default_profile_.dangerous_mode ? "on" : "off") << "\n"
              << "Command:   " << (default_profile_.command.empty() ? "(default)" : default_profile_.command) << "\n"
              << "Model:     " << (default_profile_.model.empty() ? "(default)" : default_profile_.model) << "\n";
}

void ConsoleShell::cmdSet(const std::string& args) {
    std::string key = toLowerCopy(firstToken(args));
    std::string value = trimCopy(restAfterToken(args));

    if (key == "mode") {
        if (toLowerCopy(value) == "agent") {
            wf_->run_mode = TeamRunMode::Agent;
            std::cout << "Mode set to agent.\n";
        } else if (toLowerCopy(value) == "simple") {
            wf_->run_mode = TeamRunMode::Simple;
            std::cout << "Mode set to simple.\n";
        } else if (toLowerCopy(value) == "full") {
            wf_->run_mode = TeamRunMode::Full;
            std::cout << "Mode set to full.\n";
        } else {
            std::cout << "Usage: set mode agent|simple|full\n";
        }
    } else if (key == "launcher") {
        default_profile_.preset = presetFromName(value);
        default_profile_.interactive_backend =
            default_profile_.preset == LaunchPreset::ClaudeCode
                ? SessionBackend::StreamJson
                : (default_profile_.preset == LaunchPreset::Codex
                       ? SessionBackend::ConPty
                       : SessionBackend::LegacyPipe);
        default_profile_ = normalizeLaunchProfileDefaultsPortable(default_profile_);
        std::cout << "Launcher set to " << presetName(default_profile_.preset) << ".\n";
    } else if (key == "fenrus") {
        if (toLowerCopy(value) == "default") {
            fenrus_launcher_override_.reset();
            agent_overrides_.erase("fenrus");
            std::cout << "Fenrus launcher reset to default.\n";
        } else {
            LaunchPreset preset = presetFromName(value);
            fenrus_launcher_override_ = preset;
            agent_overrides_["fenrus"].preset = preset;
            agent_overrides_["fenrus"].use_default = false;
            std::cout << "Fenrus launcher set to " << presetName(preset) << ".\n";
        }
    } else if (key == "dangerous") {
        std::string lower = toLowerCopy(value);
        default_profile_.dangerous_mode = (lower == "on" || lower == "true" || lower == "yes" || lower == "1");
        std::cout << "Dangerous mode " << (default_profile_.dangerous_mode ? "on" : "off") << ".\n";
    } else if (key == "command") {
        default_profile_.command = value;
        std::cout << "Command override set to: " << (value.empty() ? "(cleared)" : value) << "\n";
    } else if (key == "model") {
        default_profile_.model = value;
        std::cout << "Model set to: " << (value.empty() ? "(default)" : value) << "\n";
    } else {
        std::cout << "Unknown setting: " << key << ". Try: mode, launcher, fenrus, dangerous, command, model\n";
    }
}

void ConsoleShell::cmdLauncher(const std::string& args) {
    const std::string preset = trimCopy(args);
    if (preset.empty()) {
        std::cout << "Usage: launcher <claude-code|codex|claude-legacy|custom-legacy|gemini>\n";
        return;
    }
    cmdSet("launcher " + preset);
}

void ConsoleShell::cmdFenrus(const std::string& args) {
    const std::string preset = trimCopy(args);
    if (preset.empty()) {
        std::cout << "Usage: fenrus <claude-code|codex|claude-legacy|custom-legacy|gemini|default>\n";
        return;
    }
    cmdSet("fenrus " + preset);
}

void ConsoleShell::cmdPrompt(const std::string& args) {
    std::string task = trimCopy(args);
    if (task.empty()) {
        std::cout << "Enter task (end with a line containing only '.'):\n";
        task = readMultilineInput();
    }
    if (task.empty()) {
        std::cout << "No task provided.\n";
        return;
    }
    startTask(task);
}

void ConsoleShell::cmdFollowUp(const std::string& args) {
    std::string text = trimCopy(args);
    if (text.empty()) {
        std::cout << "Enter follow-up (end with a line containing only '.'):\n";
        text = readMultilineInput();
    }
    if (text.empty()) {
        std::cout << "No follow-up text provided.\n";
        return;
    }
    if (!dispatchFollowUpText(text)) {
        std::cout << "No active session. Use 'prompt' to start a task first.\n";
        return;
    }
    std::cout << "Follow-up sent to Erasmus.\n";
}

void ConsoleShell::cmdRestore(const std::string& args) {
    std::string path_str = trimCopy(args);
    if (path_str.empty()) {
        std::cout << "Usage: restore <path> | restore latest | restore <session-index> | restore <session-id>\n";
        return;
    }

    if (toLowerCopy(path_str) == "latest") {
        if (wf_->recent_restore_entries.empty()) {
            refreshRecentRestoreEntries();
        }
        if (wf_->recent_restore_entries.empty()) {
            std::cout << "No recent sessions found.\n";
            return;
        }
        path_str = wf_->recent_restore_entries.front().state_path.string();
        std::cout << "Restoring latest: " << path_str << "\n";
    } else {
        try {
            const int index = std::stoi(path_str);
            if (wf_->recent_restore_entries.empty()) {
                refreshRecentRestoreEntries();
            }
            if (index <= 0 || static_cast<size_t>(index) > wf_->recent_restore_entries.size()) {
                std::cout << "Session index out of range.\n";
                return;
            }
            path_str = wf_->recent_restore_entries[static_cast<size_t>(index - 1)].state_path.string();
            std::cout << "Restoring session " << index << ": " << path_str << "\n";
        } catch (...) {
        }
    }

    if (!restoreSessionFromPath(std::filesystem::path(path_str), false)) {
        std::cout << "Failed to load restore state from: " << path_str << "\n";
        return;
    }

    std::cout << "Session restored. Phase: " << ctrl_.currentPhaseLabel()
              << ", Agents: " << countTreeAgents(wf_->tree_agents) << "\n";
}

void ConsoleShell::cmdSessions() {
    refreshRecentRestoreEntries();

    if (wf_->recent_restore_entries.empty()) {
        std::cout << "No recent sessions found.\n";
        return;
    }

    std::cout << "Recent sessions:\n";
    for (size_t i = 0; i < wf_->recent_restore_entries.size(); ++i) {
        const auto& entry = wf_->recent_restore_entries[i];
        std::cout << "  " << (i + 1) << ". " << entry.session_title
                  << " [" << entry.phase << "]"
                  << (entry.session_id.empty() ? "" : " [" + entry.session_id + "]")
                  << " — " << entry.saved_at << "\n"
                  << "     " << entry.state_path.string() << "\n";
    }
}

void ConsoleShell::cmdStatus() {
    SessionPreview preview = buildPreview();
    std::cout << preview.primary_status << "\n"
              << preview.secondary_status << "\n"
              << "Task: " << (trimCopy(wf_->current_task_utf8).empty() ? "(none)" : normalizeWhitespace(wf_->current_task_utf8).substr(0, 120)) << "\n"
              << "Selected: " << (selected_agent_id_.empty() ? "(none)" : selected_agent_id_) << "\n";
    cmdOptions();
}

void ConsoleShell::cmdAgents() {
    SessionPreview preview = buildPreview();
    if (preview.agents.empty()) {
        std::cout << "No agents.\n";
        return;
    }
    printAgentTree(preview.agents, 0);
}

void ConsoleShell::cmdSelect(const std::string& args) {
    std::string id = trimCopy(args);
    if (id.empty()) {
        std::cout << "Usage: select <agent_id>\n";
        return;
    }
    if (!findTreeAgent(wf_->tree_agents, id)) {
        std::cout << "Unknown agent: " << id << "\n";
        return;
    }
    selected_agent_id_ = id;
    selected_terminal_agent_id_ = id;
    markTerminalSelectionManual();
    std::cout << "Selected: " << id << "\n";
}

void ConsoleShell::cmdChat(const std::string& args) {
    int limit = 0;
    if (!trimCopy(args).empty()) {
        try { limit = std::stoi(args); } catch (...) {}
    }

    std::lock_guard lock(chat_mutex_);
    size_t start = 0;
    if (limit > 0 && static_cast<size_t>(limit) < wf_->chat_lines.size()) {
        start = wf_->chat_lines.size() - static_cast<size_t>(limit);
    }
    for (size_t i = start; i < wf_->chat_lines.size(); ++i) {
        const auto& line = wf_->chat_lines[i];
        std::cout << toUtf8(line.sender) << ": " << toUtf8(line.text) << "\n";
    }
    if (wf_->chat_lines.empty()) {
        std::cout << "No chat messages.\n";
    }
}

void ConsoleShell::cmdSummary() {
    SessionPreview preview = buildPreview();
    std::cout << preview.summary << "\n";
}

void ConsoleShell::cmdTerminal(const std::string& args) {
    std::string agent_id = trimCopy(args);
    if (agent_id.empty()) {
        agent_id = selected_terminal_agent_id_;
    }
    if (agent_id.empty()) {
        std::cout << "No agent selected. Usage: terminal <agent_id>\n";
        return;
    }
    if (!findTreeAgent(wf_->tree_agents, agent_id)) {
        std::cout << "Unknown agent: " << agent_id << "\n";
        return;
    }
    enterTerminalMode(agent_id);
}

// ── Internal helpers ─────────────────────────────────────────────

void ConsoleShell::resetStateForFreshTask() {
    wf_->phase = Phase::Idle;
    wf_->tree_agents.clear();
    wf_->chat_lines.clear();
    wf_->synthesis_result.clear();
    wf_->validation_result.clear();
    wf_->recent_result_summary.clear();
    wf_->last_restore_state_persist_tick = 0;
    wf_->last_team_plan_refresh_tick = 0;
    wf_->erasmus_plan.clear();
    wf_->erasmus_history.clear();
    wf_->fenrus_history.clear();
    wf_->project_scan_status = "idle";
    wf_->project_scan_error.clear();
    wf_->project_summary.clear();
    wf_->project_scan_retry_count = 0;
    wf_->retry_project_scan_after_trust_approval = false;
    wf_->plan_review_pending = false;
    wf_->workers_launched = false;
    wf_->active_worker_count = kWorkerCount;
    wf_->review_round = 0;
    wf_->plan_recovery_attempts = 0;
    wf_->workers_done = 0;
    wf_->workers_errored = 0;
    wf_->oversight_round = 0;
    wf_->task_counter = 0;
    wf_->simple_execution_agent.clear();
    wf_->simple_supervisor_agent.clear();
    wf_->synthesis_agent_id = "erasmus";
    wf_->validation_agent_id = "fenrus";
    wf_->worker_subplan_states.clear();
    wf_->completion_review_states.clear();
    wf_->worker_redirects_without_progress.clear();
    wf_->worker_transcript_size_at_redirect.clear();
    wf_->worker_progress_marker_at_redirect.clear();
    wf_->worker_last_redirect_instruction.clear();
    wf_->leader_transcript_size_at_note.clear();
    wf_->leader_last_peer_note.clear();
    wf_->subworker_escalation_count.clear();
    wf_->subworker_assigned_complexity.clear();
    wf_->deferred_follow_up_notes.clear();
    wf_->follow_up_items.clear();
    wf_->interventions.clear();
    wf_->active_plan_draft.reset();
    wf_->workstreams.clear();
    wf_->task_nodes.clear();
    wf_->review_gates.clear();
    wf_->inspection_state = {};
    wf_->next_workflow_object_id = 0;
    wf_->supervisor_dirty_since_tick.clear();
    wf_->erana_advice_by_scope.clear();
    wf_->last_erana_periodic_comment_tick = 0;
    wf_->initial_erana_warmup_deadline_tick = 0;
    wf_->initial_erasmus_plan_pending = false;
    wf_->pending_initial_erasmus_plan_prompt.clear();
    wf_->token_metrics = {};
    wf_->worker_finished.clear();
    wf_->last_completed_response.clear();
    wf_->legacy_prompt_tags.clear();
    wf_->legacy_prompt_agents.clear();
    wf_->legacy_prompt_bodies.clear();
    wf_->pending_agent_resumes.clear();
    wf_->agent_last_stall_recovery_tick.clear();
    wf_->agent_stall_output_size.clear();
    wf_->agent_stall_recovery_count.clear();
    wf_->agent_stall_recovery_scope.clear();
    wf_->agent_stall_progress_marker.clear();
    wf_->agent_last_state_audit_recovery_tick.clear();
    wf_->agent_state_audit_output_size.clear();
    wf_->review_recovery_next_tick.clear();
    wf_->review_recovery_attempts.clear();
    wf_->state_audit_running = false;
    wf_->had_agent_errors = false;
    selected_agent_id_.clear();
    selected_terminal_agent_id_.clear();
    resetTerminalSelectionTracking();
    terminal_mode_active_ = false;
    preview_dirty_ = true;
    chat_snapshot_dirty_ = true;
    cached_chat_snapshot_ = nlohmann::json::array();
    cached_preview_ = SessionPreview{};
    cached_preview_json_ = nlohmann::json::object();
}

void ConsoleShell::startTask(const std::string& task_text) {
    if (host_) {
        host_->clearAll();
    }
    resetStateForFreshTask();

    wf_->current_task_utf8 = task_text;
    if (isTinyConversationalTask(task_text)) {
        wf_->run_mode = TeamRunMode::Agent;
    }
    wf_->target_project_path = inferTaskProjectPath(task_text, std::filesystem::current_path());
    wf_->local_environment_note = wf_->target_project_path.empty()
        ? std::string{}
        : detectLocalEnvironmentNote(std::filesystem::path(wf_->target_project_path));
    wf_->session_title = normalizeWhitespace(task_text).substr(0, 80);
    wf_->cli_preset_label = launchPresetNamePortable(default_profile_.preset);

    TreeAgent erasmus{ "erasmus", L"Erasmus", "leader", "planning", {} };
    if (wf_->run_mode == TeamRunMode::Full) {
        for (const auto& worker_id : workerIdsForCount(kWorkerCount)) {
            const std::string label_utf8 = displayNameForAgentIdUtf8(worker_id);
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

    {
        std::lock_guard lock(chat_mutex_);
        wf_->chat_lines.push_back(ChatLine{
            .sender = L"User",
            .text = utf8ToWidePortable(task_text),
            .color = 0,
            .plan_related = true,
        });
        auto append_system_line = [this](const std::string& text, bool plan_related = true) {
            wf_->chat_lines.push_back(ChatLine{
                .sender = L"System",
                .text = utf8ToWidePortable(text),
                .color = 0,
                .plan_related = plan_related,
            });
            syncPrint("System: " + text);
        };
        append_system_line("Creating team for: " + task_text);
        if (wf_->erana_enabled) {
            append_system_line(
                "Erana will add optional Gemini commentary on planning and review stages when available.");
        }
        if (!wf_->target_project_path.empty()) {
            append_system_line("Target project: " + wf_->target_project_path);
        }
        if (!trimCopy(wf_->local_environment_note).empty()) {
            append_system_line("Local environment note: " + wf_->local_environment_note);
        }
        append_system_line("Erasmus is creating the initial plan.");
    }
    chat_snapshot_dirty_ = true;

    if (wf_->run_mode == TeamRunMode::Agent) {
        ctrl_.setPhase(Phase::Planning, "console_task_start");
        std::string prompt = buildInitialPlanningPrompt(*wf_);
        ctrl_.routePromptToAgent("erasmus", prompt, true, "erasmus-plan");
    } else if (wf_->run_mode == TeamRunMode::Simple) {
        ctrl_.launchSimpleExecution();
    } else {
        ctrl_.setPhase(Phase::Planning, "console_task_start");
        std::string prompt = buildInitialPlanningPrompt(*wf_);
        ctrl_.routePromptToAgent("erasmus", prompt, true, "erasmus-plan");
    }

    std::cout << "Task started in " << teamRunModeWireValue(wf_->run_mode) << " mode.\n";
}

bool ConsoleShell::dispatchFollowUpText(const std::string& text) {
    if (wf_->tree_agents.empty()) {
        return false;
    }

    const std::string normalized = toLowerCopy(normalizeWhitespace(text));
    const bool resume_command =
        normalized == "go on" ||
        normalized == "continue" ||
        normalized == "resume" ||
        normalized == "go ahead" ||
        normalized == "carry on";
    if (resume_command) {
        if (!wf_->pending_agent_resumes.empty()) {
            requestResumePendingAgentPrompts("User", false);
            return true;
        }
        if (wf_->phase == Phase::Complete) {
            {
                std::lock_guard lock(chat_mutex_);
                wf_->chat_lines.push_back(ChatLine{
                    .sender = L"System",
                    .text = L"No paused agent task is waiting. This restored session is already complete; describe the next follow-up task instead of typing 'go on'.",
                    .color = 0,
                    .plan_related = false,
                });
            }
            syncPrint("System: No paused agent task is waiting. This restored session is already complete; describe the next follow-up task instead of typing 'go on'.");
            preview_dirty_ = true;
            chat_snapshot_dirty_ = true;
            return true;
        }
    }

    if (wf_->phase == Phase::Complete) {
        std::ostringstream prompt;
        prompt
            << "You are Wizard Erasmus, handling a user follow-up after the previous Team App run already completed.\n"
            << "Respond directly to the user, then decide whether a concrete next task should start now.\n\n"
            << "Return exactly these structured lines:\n"
            << "REPLY | <concise reply to the user>\n"
            << "FOLLOW_UP | NONE\n"
            << "or FOLLOW_UP | START | <self-contained next task>\n"
            << "Return only the structured lines above. No extra prose.\n\n"
            << "Completed task:\n" << wf_->current_task_utf8 << "\n\n";
        if (!trimCopy(wf_->synthesis_result).empty()) {
            prompt << "Latest synthesis summary:\n" << wf_->synthesis_result << "\n\n";
        }
        if (!trimCopy(wf_->validation_result).empty()) {
            prompt << "Latest validation summary:\n" << wf_->validation_result << "\n\n";
        }
        prompt << "User follow-up:\n" << text;
        ctrl_.routePromptToAgent("erasmus", prompt.str(), false, "manual-followup-erasmus");
        return true;
    }

    std::ostringstream prompt;
    prompt
        << "You are Wizard Erasmus, handling a live follow-up from the user inside Team App while the run is already active.\n"
        << "Respond directly to the user, then decide whether the current approved work should stay as-is, be deferred, or be adjusted now.\n\n"
        << "Return exactly these structured lines:\n"
        << "REPLY | <concise reply to the user>\n"
        << "FOLLOW_UP | NONE\n"
        << "or FOLLOW_UP | DEFER | <short note to carry after the current plan completes>\n"
        << "or FOLLOW_UP | ADJUST | <short reason>\n"
        << "Return only the structured lines above. No extra prose.\n\n"
        << "Current phase: " << ctrl_.currentPhaseLabel() << "\n"
        << buildOriginalTaskBlock(*wf_) << "\n\n"
        << "User follow-up:\n" << text;
    ctrl_.routePromptToAgent("erasmus", prompt.str(), false, "manual-followup-erasmus");
    return true;
}

bool ConsoleShell::dispatchTerminalInput(const std::string& agent_id,
                                         const std::string& text) {
    if (agent_id.empty() || text.empty() || !host_) {
        return false;
    }
    runtime::Session* session = host_->findLatestSessionByPrefix(agent_id);
    if (!session) {
        return false;
    }
    auto action_snapshot = terminalControlSnapshotForAgent(agent_id);
    action_snapshot.terminal_control_mode =
        session->usesExecTransport() ? "queued_turn" : "stdin";
    action_snapshot.terminal_writable = !session->isDone();
    action_snapshot.terminal_live = !session->isDone();
    if (!session->usesExecTransport()) {
        auto result = session->sendInput(text, true);
        team_app::recordTerminalControlAction(last_terminal_control_action_by_agent_,
                                              agent_id,
                                              "operator",
                                              text,
                                              result.ok() ? "sent" : "send_failed",
                                              action_snapshot,
                                              steadyTickMs());
        return result.ok();
    }
    auto result = session->queuePrompt({text, "console-terminal-input", true, true});
    team_app::recordTerminalControlAction(last_terminal_control_action_by_agent_,
                                          agent_id,
                                          "operator",
                                          text,
                                          result.ok() ? "queued" : "queue_failed",
                                          action_snapshot,
                                          steadyTickMs());
    return result.ok();
}

bool ConsoleShell::restoreSessionFromPath(const std::filesystem::path& path,
                                          bool /*interactive_request*/) {
    std::string stage = "load";
    try {
        stage = "resolve";
        const std::filesystem::path resolved_path =
            restore_service_.resolveRestoreStatePath(wideToUtf8Portable(path.wstring()));
        if (resolved_path.empty()) {
            return false;
        }
        auto data = restore_service_.loadRestoreState({
            .state_path = resolved_path,
            .fallback_session_id = wf_->session_id,
            .current_tick_ms = steadyTickMs(),
            .derive_session_title = [](const std::string& id, const std::string& task) {
                return task.empty() ? id : normalizeWhitespace(task).substr(0, 80);
            },
            .launch_profile_from_json = [](const nlohmann::json& j) -> LaunchProfile {
                return deserializeLaunchProfile(j);
            },
        });

        if (!data) {
            return false;
        }

        const auto resolve_restored_agent_id = [&data](std::string_view process_id) {
            if (auto it = data->wf.legacy_prompt_agents.find(std::string(process_id));
                it != data->wf.legacy_prompt_agents.end()) {
                return it->second;
            }

            std::vector<const TreeAgent*> flat;
            flattenTreeAgents(data->wf.tree_agents, flat);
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

        stage = "clear_sessions";
        if (host_) {
            host_->clearAll();
        }

        stage = "replay";
        const auto replay = restore_service_.replayRestoreSessions({
            .data = *data,
            .current_tick_ms = steadyTickMs(),
            .restore_runtime_session = [this](const nlohmann::json& state) {
                if (!host_) {
                    return std::string{};
                }
                auto restored = host_->restoreSession(state);
                return restored.ok() && restored.session
                    ? std::string(restored.session->id())
                    : std::string{};
            },
            .resolve_agent_id_for_session = resolve_restored_agent_id,
            .is_recoverable_failed_turn = [](std::string_view) { return false; },
            .parse_validation_follow_up_task = [](std::string_view response) {
                return parseValidationFollowUpTask(response);
            },
            .ensure_validation_follow_up_indicator =
                [](std::string validation, std::string_view follow_up_task) {
                    return ensureValidationFollowUpIndicator(std::move(validation), follow_up_task);
                },
        });

        stage = "apply";
        *wf_ = std::move(data->wf);
        default_profile_ = data->default_profile;
        agent_overrides_ = std::move(data->agent_overrides);
        fenrus_launcher_override_ = data->fenrus_launcher_override;
        selected_agent_id_ = data->selected_agent_id;
        selected_terminal_agent_id_ = data->selected_terminal_agent_id;
        resetTerminalSelectionTracking();
        if (!selected_terminal_agent_id_.empty() &&
            findTreeAgent(wf_->tree_agents, selected_terminal_agent_id_)) {
            markTerminalSelectionRestored(selected_terminal_agent_id_);
        }
        terminal_show_low_signal_ = data->terminal_show_low_signal;
        wf_->last_restore_state_persist_tick = 0;
        preview_dirty_ = true;

        const unsigned long long now_tick = steadyTickMs();
        const std::vector<std::string> stale_failover_reset_ids =
            team_app::clearStaleFailoverOverridesPortable(agent_overrides_,
                                                          default_profile_,
                                                          staleFailoverCandidateAgentIds(*wf_));
        if (std::find(stale_failover_reset_ids.begin(), stale_failover_reset_ids.end(), "fenrus") !=
            stale_failover_reset_ids.end()) {
            fenrus_launcher_override_.reset();
        }
        for (const auto& agent_id : stale_failover_reset_ids) {
            appendChatLine(ChatLineRole::System,
                           "System",
                           displayNameForAgentIdUtf8(agent_id) +
                               " was on a stale failover preset and was reset to " +
                               launchPresetNamePortable(default_profile_.preset) + ".",
                           false);
        }
        for (auto& [agent_id, pending] : wf_->pending_agent_resumes) {
            if (std::find(stale_failover_reset_ids.begin(),
                          stale_failover_reset_ids.end(),
                          agent_id) != stale_failover_reset_ids.end()) {
                pending.resume_attempts = 0;
                pending.next_retry_tick = 0;
                pending.wait_for_network = !wf_->network_available;
                if (!looksLikeProviderCapacityFailure(pending.detail)) {
                    pending.automatic_retry = true;
                }
                continue;
            }
            autoFailoverPendingResumeToCodex(agent_id, pending, now_tick);
        }

        stage = "recent";
        refreshRecentRestoreEntries();
        const bool has_live_runtime_sessions = host_ && !host_->allSessions().empty();
        const bool has_substantive_restore_state = hasSubstantiveRestoredWorkflowState(*wf_);
        const bool should_repair_restored_workflow =
            has_substantive_restore_state &&
            (wf_->phase == Phase::Planning ||
             wf_->phase == Phase::Execution ||
             wf_->phase == Phase::Synthesis ||
             wf_->phase == Phase::Validation);
        const bool needs_task_restart =
            !has_live_runtime_sessions &&
            !has_substantive_restore_state &&
            wf_->pending_agent_resumes.empty() &&
            !trimCopy(wf_->current_task_utf8).empty() &&
            (wf_->phase == Phase::Planning || wf_->phase == Phase::Execution) &&
            countTreeAgents(wf_->tree_agents) > 0;
        if (needs_task_restart) {
            stage = "restart";
            const std::string task = wf_->current_task_utf8;
            startTask(task);
            return true;
        }
        if (should_repair_restored_workflow) {
            stage = "repair";
            ctrl_.runStateConsistencyAudit(StateAuditTrigger::Transition);
        }
        if (!replay.restored_follow_up_task.empty()) {
            stage = "follow_up";
            startTask(replay.restored_follow_up_task);
        } else if (!wf_->pending_agent_resumes.empty()) {
            stage = "resume";
            requestResumePendingAgentPrompts("System", true);
        }
        return true;
    } catch (const std::exception& ex) {
        throw std::runtime_error("restoreSessionFromPath(" + stage + "): " + ex.what());
    }
}

void ConsoleShell::persistRestorableSessionState(bool shutdown_snapshot) {
    if (!host_ || restore_state_path_.empty()) {
        return;
    }
    restore_service_.persistRestorableSessionState({
        .wf = *wf_,
        .host = *host_,
        .chat_mutex = chat_mutex_,
        .agent_overrides = agent_overrides_,
        .fenrus_launcher_override = fenrus_launcher_override_,
        .fenrus_launcher_follows_shared_profile = !fenrus_launcher_override_.has_value(),
        .run_artifact_dir = run_artifact_dir_,
        .restore_state_path = restore_state_path_,
        .default_profile = default_profile_,
        .current_tab = 0,
        .current_session_chat_start_index = 0,
        .selected_agent_id = selected_agent_id_,
        .selected_terminal_agent_id = selected_terminal_agent_id_,
        .terminal_show_low_signal = terminal_show_low_signal_,
        .chat_input_text = {},
        .terminal_input_text = {},
        .current_phase_label = [this]() { return currentPhaseLabel(); },
        .launch_profile_to_json = [](const LaunchProfile& profile) {
            return serializeLaunchProfile(profile);
        },
        .resolve_agent_id_for_session = [this](std::string_view id) {
            return ctrl_.resolveAgentIdForProcess(std::string(id));
        },
    }, shutdown_snapshot);
    wf_->last_restore_state_persist_tick = steadyTickMs();
}

void ConsoleShell::pollUntilIdle() {
    if (!host_) return;

    host_->pollOutput([this](runtime::Session& /*session*/, const std::string& output) {
        if (!output.empty()) {
            syncPrint(output);
        }
    });

    for (auto* session : host_->allSessions()) {
        if (!session) continue;
        while (auto completed = session->drainCompletedPrompt()) {
            std::string agent_id = ctrl_.resolveAgentIdForProcess(std::string(session->id()));
            if (!agent_id.empty()) {
                ctrl_.handleCompletedPrompt(agent_id, completed->tag, completed->response);
            }
        }
        if (session->hasFinishedRun() && !session->completionHandled()) {
            (void)session->finalizeFinishedRun();
            bool drained_after_finalize = false;
            while (auto completed = session->drainCompletedPrompt()) {
                std::string agent_id = ctrl_.resolveAgentIdForProcess(std::string(session->id()));
                if (!agent_id.empty()) {
                    ctrl_.handleCompletedPrompt(agent_id, completed->tag, completed->response);
                    drained_after_finalize = true;
                }
            }
            session->markCompletionHandled(true);
            std::string agent_id = ctrl_.resolveAgentIdForProcess(std::string(session->id()));
            if (!agent_id.empty()) {
                auto failed = session->failureState();
                if (failed) {
                    syncPrint("[error] " + agent_id + " failed: " + failed->detail);
                    session->clearFailureState();
                } else if (drained_after_finalize) {
                    continue;
                }
            }
        }
    }
}

void ConsoleShell::drainPendingWork() {
    if (!host_) return;
    constexpr int kMaxPollIterations = 600;
    constexpr int kPollIntervalMs = 500;
    for (int i = 0; i < kMaxPollIterations; ++i) {
        pollUntilIdle();
        bool any_active = false;
        for (auto* session : host_->allSessions()) {
            if (session && !session->isDone()) {
                any_active = true;
                break;
            }
        }
        if (!any_active) break;
        std::this_thread::sleep_for(std::chrono::milliseconds(kPollIntervalMs));
    }
}

void ConsoleShell::refreshPreviewIfDirty() {
    if (!preview_dirty_) {
        return;
    }
    cached_preview_ = buildSessionPreview({
        .wf = *wf_,
        .prompt_text = wf_->current_task_utf8,
        .backend_label = "console",
        .summary_text = trimCopy(wf_->recent_result_summary).empty() ? std::string{} : wf_->recent_result_summary,
        .selected_agent_id = selected_agent_id_,
        .selected_terminal_agent_id = selected_terminal_agent_id_,
        .terminal_show_low_signal = terminal_show_low_signal_,
        .transcript_for_agent = [this](const std::string& agent_id) -> std::string {
            return rawAgentTranscript(agent_id);
        },
    });
    cached_preview_json_ = sessionPreviewToJson(cached_preview_);
    preview_dirty_ = false;
}

void ConsoleShell::syncPrint(const std::string& text) {
    std::lock_guard lock(print_mutex_);
    std::cout << text;
    if (!text.empty() && text.back() != '\n') std::cout << "\n";
    std::cout << std::flush;
}

void ConsoleShell::appendChatLine(ChatLineRole role,
                                  const std::string& sender_utf8,
                                  const std::string& text_utf8,
                                  bool plan_related) {
    std::lock_guard lock(chat_mutex_);
    wf_->chat_lines.push_back(ChatLine{
        .sender = utf8ToWidePortable(sender_utf8),
        .text = utf8ToWidePortable(text_utf8),
        .color = colorForChatRole(role),
        .plan_related = plan_related,
    });
    preview_dirty_ = true;
    chat_snapshot_dirty_ = true;
}

void ConsoleShell::persistVisibleStateSoon(bool force) {
    if (!host_ || restore_state_path_.empty()) {
        return;
    }
    const unsigned long long now_tick = steadyTickMs();
    constexpr unsigned long long kMinPersistGapMs = 250ULL;
    if (!force &&
        last_visible_state_persist_tick_ != 0 &&
        now_tick > last_visible_state_persist_tick_ &&
        now_tick - last_visible_state_persist_tick_ < kMinPersistGapMs) {
        return;
    }
    persistRestorableSessionState(false);
    last_visible_state_persist_tick_ = wf_->last_restore_state_persist_tick;
}

void ConsoleShell::runPeriodicOversightIfDue(unsigned long long now_tick) {
    const unsigned long long oversight_interval_ms =
        envUnsignedLongLongOrDefault("WIZARD_TEAM_APP_OVERSIGHT_INTERVAL_MS", 1000ULL);
    if (oversight_interval_ms == 0) {
        return;
    }
    if (last_oversight_tick_ != 0 &&
        now_tick > last_oversight_tick_ &&
        now_tick - last_oversight_tick_ < oversight_interval_ms) {
        return;
    }
    last_oversight_tick_ = now_tick;
    ctrl_.runOversight(false);
}

void ConsoleShell::enterTerminalMode(const std::string& agent_id) {
    selected_agent_id_ = agent_id;
    selected_terminal_agent_id_ = agent_id;
    terminal_mode_active_ = true;
    std::cout << "Terminal mode for " << agent_id
              << ". Type /exit to return to command mode.\n";
    const std::string transcript = requestAgentTranscript(agent_id);
    if (!trimCopy(transcript).empty()) {
        syncPrint(transcript);
    } else {
        std::cout << "No terminal output available for " << agent_id << ".\n";
    }
}

void ConsoleShell::exitTerminalMode() {
    if (!terminal_mode_active_) {
        return;
    }
    terminal_mode_active_ = false;
    std::cout << "Exited terminal mode.\n";
}

void ConsoleShell::processTerminalLine(const std::string& line) {
    const std::string trimmed = trimCopy(line);
    const std::string command = toLowerCopy(trimCopy(firstToken(trimmed)));
    const std::string args = restAfterToken(trimmed);

    if (command == "/exit") {
        exitTerminalMode();
        return;
    }
    if (command == "/help") {
        std::cout << "Terminal mode commands: /exit, /help, /trace on|off, /switch <agent_id>\n";
        return;
    }
    if (command == "/trace") {
        const std::string lower = toLowerCopy(trimCopy(args));
        if (lower == "on") {
            terminal_show_low_signal_ = true;
            std::cout << "Terminal trace enabled.\n";
            return;
        }
        if (lower == "off") {
            terminal_show_low_signal_ = false;
            std::cout << "Terminal trace disabled.\n";
            return;
        }
        std::cout << "Usage: /trace on|off\n";
        return;
    }
    if (command == "/switch") {
        const std::string agent_id = trimCopy(args);
        if (agent_id.empty()) {
            std::cout << "Usage: /switch <agent_id>\n";
            return;
        }
        if (!findTreeAgent(wf_->tree_agents, agent_id)) {
            std::cout << "Unknown agent: " << agent_id << "\n";
            return;
        }
        enterTerminalMode(agent_id);
        return;
    }

    if (!dispatchTerminalInput(selected_terminal_agent_id_, trimmed)) {
        std::cout << "Failed to send input to " << selected_terminal_agent_id_
                  << ". The agent may not have an active session yet.\n";
    }
}

std::string ConsoleShell::consolePrompt() const {
    if (terminal_mode_active_) {
        const std::string focus = trimCopy(selected_terminal_agent_id_);
        return (focus.empty() ? "terminal" : focus) + "> ";
    }
    return "> ";
}

void ConsoleShell::startBackgroundPoller() {
    poll_stop_ = false;
    poll_thread_ = std::thread([this] {
        while (!poll_stop_.load(std::memory_order_relaxed)) {
            try {
                if (host_) {
                    struct PendingCompletedPrompt {
                        std::string agent_id;
                        std::string tag;
                        std::string response;
                    };
                    std::vector<PendingCompletedPrompt> completed_prompts;

                    host_->pollOutput([this](runtime::Session& session, const std::string& output) {
                        if (!terminal_mode_active_ || output.empty()) {
                            return;
                        }
                        const std::string agent_id =
                            ctrl_.resolveAgentIdForProcess(std::string(session.id()));
                        if (agent_id == selected_terminal_agent_id_) {
                            syncPrint(output);
                        }
                    });

                    for (auto* session : host_->allSessions()) {
                        if (!session) continue;
                        const std::string session_id(session->id());
                        try {
                            while (auto completed = session->drainCompletedPrompt()) {
                                std::string agent_id = ctrl_.resolveAgentIdForProcess(session_id);
                                // A completion we cannot route is data loss: the turn
                                // ran, the response exists, but the orchestrator never
                                // sees it — phase stays stuck. Log and fall back to the
                                // session id itself so the controller can still record
                                // the response instead of silently dropping it.
                                if (agent_id.empty()) {
                                    onRunLogEvent(
                                        "completed_prompt_unresolved",
                                        "session_id=" + session_id +
                                            " tag=" + completed->tag +
                                            " resp_chars=" + std::to_string(completed->response.size()));
                                    agent_id = session_id;
                                } else {
                                    onRunLogEvent(
                                        "completed_prompt_drained",
                                        "agent=" + agent_id +
                                            " session=" + session_id +
                                            " tag=" + completed->tag +
                                            " resp_chars=" + std::to_string(completed->response.size()));
                                }
                                completed_prompts.push_back(
                                    PendingCompletedPrompt{
                                        .agent_id = std::move(agent_id),
                                        .tag = completed->tag,
                                        .response = completed->response,
                                    });
                            }
                            if (session->hasFinishedRun() && !session->completionHandled()) {
                                (void)session->finalizeFinishedRun();
                                bool drained_after_finalize = false;
                                while (auto completed = session->drainCompletedPrompt()) {
                                    std::string agent_id = ctrl_.resolveAgentIdForProcess(session_id);
                                    if (agent_id.empty()) {
                                        onRunLogEvent(
                                            "completed_prompt_unresolved",
                                            "session_id=" + session_id +
                                                " tag=" + completed->tag +
                                                " resp_chars=" + std::to_string(completed->response.size()));
                                        agent_id = session_id;
                                    } else {
                                        onRunLogEvent(
                                            "completed_prompt_drained",
                                            "agent=" + agent_id +
                                                " session=" + session_id +
                                                " tag=" + completed->tag +
                                                " resp_chars=" + std::to_string(completed->response.size()));
                                    }
                                    completed_prompts.push_back(
                                        PendingCompletedPrompt{
                                            .agent_id = std::move(agent_id),
                                            .tag = completed->tag,
                                            .response = completed->response,
                                        });
                                    drained_after_finalize = true;
                                }
                                session->markCompletionHandled(true);
                                std::string agent_id = ctrl_.resolveAgentIdForProcess(session_id);
                                onRunLogEvent(
                                    "session_finished_run",
                                        "session=" + session_id +
                                            " agent=" + (agent_id.empty() ? "<unresolved>" : agent_id));
                                if (drained_after_finalize) {
                                    continue;
                                }
                                if (!agent_id.empty()) {
                                    auto failed = session->failureState();
                                    if (failed) {
                                        const unsigned long long now_tick = steadyTickMs();
                                        if (!failed->prompt.empty() && !failed->tag.empty()) {
                                            if (isNonBlockingLeaderSupervisionTag(agent_id, failed->tag)) {
                                                ctrl_.updateAgentStatus(agent_id, ctrl_.leaderBaselineStatus(agent_id));
                                                syncPrint("[resume] " + agent_id +
                                                          " supervision turn was interrupted but non-blocking; it can be rerun if still needed.");
                                            } else {
                                                const bool provider_capacity =
                                                    looksLikeProviderCapacityFailure(failed->detail);
                                                bool automatic_retry =
                                                    !provider_capacity &&
                                                    (!trimCopy(failed->detail).empty() ||
                                                     failed->likely_transient ||
                                                     !wf_->network_available);
                                                PendingResume pending{
                                                    .prompt = failed->prompt,
                                                    .tag = failed->tag,
                                                    .detail = failed->detail,
                                                    .wait_for_network = !wf_->network_available,
                                                    .automatic_retry = automatic_retry,
                                                    .resume_attempts = 0,
                                                    .queued_tick = now_tick,
                                                    .next_retry_tick =
                                                        (automatic_retry && wf_->network_available)
                                                            ? (now_tick + automaticResumeRetryDelayMs(0))
                                                            : 0,
                                                };
                                                autoFailoverPendingResumeToCodex(agent_id, pending, now_tick);
                                                wf_->pending_agent_resumes[agent_id] = pending;
                                                ctrl_.updateAgentStatus(agent_id, "paused");
                                                syncPrint("[error] " + agent_id + " failed: " + failed->detail);
                                            }
                                        } else {
                                            syncPrint("[error] " + agent_id + " failed: " + failed->detail);
                                            ctrl_.updateAgentStatus(agent_id, "error");
                                        }
                                        session->clearFailureState();
                                    }
                                }
                            }
                        } catch (const std::exception& ex) {
                            onRunLogEvent(
                                "poller_session_exception",
                                "session=" + session_id + " detail=" + ex.what());
                            syncPrint("[error] background poller recovered from a session exception for " +
                                      session_id + ": " + ex.what());
                        } catch (...) {
                            onRunLogEvent(
                                "poller_session_exception",
                                "session=" + session_id + " detail=<unknown>");
                            syncPrint("[error] background poller recovered from an unknown session exception for " +
                                      session_id + ".");
                        }
                    }

                    for (const auto& completed : completed_prompts) {
                        try {
                            ctrl_.handleCompletedPrompt(
                                completed.agent_id,
                                completed.tag,
                                completed.response);
                        } catch (const std::exception& ex) {
                            onRunLogEvent(
                                "poller_completion_exception",
                                "agent=" + completed.agent_id +
                                    " tag=" + completed.tag +
                                    " detail=" + ex.what());
                            syncPrint("[error] background poller recovered while applying a completed prompt for " +
                                      completed.agent_id + ": " + ex.what());
                        } catch (...) {
                            onRunLogEvent(
                                "poller_completion_exception",
                                "agent=" + completed.agent_id +
                                    " tag=" + completed.tag +
                                    " detail=<unknown>");
                            syncPrint("[error] background poller recovered while applying an unknown completed prompt failure for " +
                                      completed.agent_id + ".");
                        }
                    }
                }
                const unsigned long long now_tick = steadyTickMs();
                if ((!trimCopy(wf_->current_task_utf8).empty() || !wf_->tree_agents.empty() ||
                     !wf_->chat_lines.empty()) &&
                    (wf_->last_restore_state_persist_tick == 0 ||
                     now_tick <= wf_->last_restore_state_persist_tick ||
                     now_tick - wf_->last_restore_state_persist_tick >=
                         envUnsignedLongLongOrDefault(
                             "WIZARD_TEAM_APP_PERSIST_INTERVAL_MS",
                             kConsoleRestoreStatePersistIntervalMs))) {
                    persistRestorableSessionState(false);
                }
                automation_controller_.poll(automationState(), *wf_);
                if (wf_->network_available && !wf_->pending_agent_resumes.empty()) {
                    requestResumePendingAgentPrompts("System", true);
                }
                if (wrapper_parent_pid_ != 0 &&
                    !isProcessRunningPortable(wrapper_parent_pid_)) {
                    onRunLogEvent(
                        "wrapper_parent_exited",
                        "parent_pid=" + std::to_string(wrapper_parent_pid_) +
                            " instance=" + (wrapper_instance_id_.empty()
                                                ? std::string("<unknown>")
                                                : wrapper_instance_id_));
                    running_ = false;
                    poll_stop_.store(true, std::memory_order_relaxed);
                    continue;
                }

                // Periodic stall recovery — without this the child orchestrator
                // only runs recoverStalledAgents when the user (or automation)
                // explicitly fires the `health_check` action, which means a
                // hung `codex exec` subprocess stays hung until manual kill.
                // Observed in prod 2026-04-21: Fenrus's codex had CLOSE_WAIT
                // sockets + 0% CPU for 25+ minutes; only manual `taskkill`
                // unstuck it. 10-second cadence matches the stall-threshold
                // granularity (idle 120s / runtime 480s) with room for
                // cooldowns to fire between checks.
                const unsigned long long stall_interval_ms =
                    envUnsignedLongLongOrDefault(
                        "WIZARD_TEAM_APP_STALL_RECOVERY_INTERVAL_MS", 10000ULL);
                if (stall_interval_ms > 0 &&
                    (last_stall_recovery_tick_ == 0 ||
                     now_tick - last_stall_recovery_tick_ >= stall_interval_ms)) {
                    last_stall_recovery_tick_ = now_tick;
                    try {
                        ctrl_.recoverStalledAgents();
                        ctrl_.runStateConsistencyAudit(StateAuditTrigger::Periodic);
                    } catch (...) {
                        // Never let a stall-recovery exception kill the poller
                        // thread — the run_log will still have the pre-throw
                        // events; manual fallback remains available.
                    }
                }
                runPeriodicOversightIfDue(now_tick);
            } catch (const std::exception& ex) {
                onRunLogEvent("poller_loop_exception", ex.what());
                syncPrint("[error] background poller recovered from exception: " + std::string(ex.what()));
            } catch (...) {
                onRunLogEvent("poller_loop_exception", "<unknown>");
                syncPrint("[error] background poller recovered from an unknown exception.");
            }
            std::this_thread::sleep_for(std::chrono::milliseconds(100));
        }
    });
}

void ConsoleShell::stopBackgroundPoller() {
    poll_stop_.store(true, std::memory_order_relaxed);
    if (poll_thread_.joinable()) poll_thread_.join();
}

LaunchProfile ConsoleShell::resolvedProfileForAgent(const std::string& agent_id) const {
    auto it = agent_overrides_.find(agent_id);
    if (it != agent_overrides_.end() && !it->second.use_default) {
        LaunchProfile profile = it->second;
        if (profile.command.empty()) profile.command = default_profile_.command;
        if (profile.model.empty()) profile.model = default_profile_.model;
        if (profile.reasoning_effort.empty()) {
            profile.reasoning_effort = default_profile_.reasoning_effort;
        }
        profile.dangerous_mode = default_profile_.dangerous_mode;
        return normalizeLaunchProfileDefaultsPortable(profile);
    }
    return normalizeLaunchProfileDefaultsPortable(default_profile_);
}

bool ConsoleShell::switchAgentToCodexOverride(const std::string& agent_id) {
    if (agent_id.empty() || !codexCliAvailablePortable()) {
        return false;
    }

    if (auto it = agent_overrides_.find(agent_id);
        it != agent_overrides_.end() && it->second.user_explicit &&
        it->second.preset != LaunchPreset::Codex) {
        return false;
    }

    const LaunchProfile current = resolvedProfileForAgent(agent_id);
    if (current.preset == LaunchPreset::Codex) {
        return true;
    }

    LaunchProfile fallback = current;
    fallback.use_default = false;
    fallback.follow_default_launcher = default_profile_.preset == LaunchPreset::Codex;
    fallback.preset = LaunchPreset::Codex;
    fallback.interactive_backend = defaultSessionBackendForPresetPortable(LaunchPreset::Codex);
    fallback.command.clear();
    fallback.args.clear();
    fallback.model.clear();
    fallback.reasoning_effort.clear();
    agent_overrides_[agent_id] = normalizeLaunchProfileDefaultsPortable(std::move(fallback));

    if (agent_id == "fenrus") {
        fenrus_launcher_override_ = LaunchPreset::Codex;
    }
    return true;
}

bool ConsoleShell::autoFailoverPendingResumeToCodex(const std::string& agent_id,
                                                    PendingResume& pending,
                                                    unsigned long long now_tick) {
    if (!looksLikeProviderCapacityFailure(pending.detail) ||
        !switchAgentToCodexOverride(agent_id)) {
        return false;
    }

    pending.wait_for_network = !wf_->network_available;
    pending.automatic_retry = true;
    pending.resume_attempts = 0;
    pending.next_retry_tick =
        wf_->network_available ? (now_tick + automaticResumeRetryDelayMs(0)) : 0;
    if (pending.detail.find("Team App automatically switched this agent to Codex.") ==
        std::string::npos) {
        pending.detail = trimCopy(
            pending.detail + " Team App automatically switched this agent to Codex.");
    }

    if (TreeAgent* agent = findTreeAgentMutable(wf_->tree_agents, agent_id)) {
        agent->status = "paused";
    }
    appendChatLine(ChatLineRole::System,
                   "System",
                   displayNameForAgentIdUtf8(agent_id) +
                       " automatically switched to Codex after the previous launcher reported a capacity limit.",
                   false);
    return true;
}

std::string ConsoleShell::buildAgentAttentionSummary(const std::string& agent_id) const {
    if (agent_id.empty()) {
        return {};
    }

    std::vector<std::string> notes;
    const ManagedTerminalSnapshot managed = terminalControlSnapshotForAgent(agent_id);
    if (const std::string managed_reason = managedTerminalReasonText(managed);
        !managed_reason.empty()) {
        notes.push_back(managed_reason);
        if (!managed.last_no_focus_failure.empty()) {
            notes.push_back("managed_terminal_delivery_issue=" + managed.last_no_focus_failure);
        }
    }
    if (auto pending_it = wf_->pending_agent_resumes.find(agent_id);
        pending_it != wf_->pending_agent_resumes.end()) {
        const PendingResume& pending = pending_it->second;
        std::ostringstream note;
        note << "paused after a CLI exec failure";
        if (pending.wait_for_network && !wf_->network_available) {
            note << "; waiting for network before automatic retry";
        } else if (pending.automatic_retry) {
            note << "; automatic retry";
            const unsigned long long now_tick = steadyTickMs();
            if (pending.next_retry_tick > now_tick) {
                note << " in " << ((pending.next_retry_tick - now_tick + 999ULL) / 1000ULL) << "s";
            } else {
                note << " due now";
            }
        } else if (pendingResumeAutoRetryExhausted(pending)) {
            note << "; automatic retry exhausted; waiting for manual resume or redirection";
        } else {
            note << "; waiting for manual resume or redirection";
        }
        if (pending.resume_attempts > 0) {
            note << " (resume attempts=" << pending.resume_attempts << ")";
        }
        notes.push_back(note.str());
        if (!trimCopy(pending.detail).empty()) {
            notes.push_back("failure_detail: " + pending.detail.substr(0, 240));
        }
    }

    const AgentProcessSnapshot snap = agentProcessSnapshot(agent_id);
    if (snap.exists) {
        if (snap.uses_exec_transport && !managed.present) {
            notes.push_back("managed_terminal_missing_for_exec_session");
        }
        if (snap.waiting_for_server_reply && snap.server_wait_ms > 0) {
            notes.push_back("request accepted by agent CLI; waiting_for_server_reply_seconds=" +
                std::to_string(snap.server_wait_ms / 1000ULL));
        } else if (snap.awaiting_response) {
            notes.push_back("agent CLI accepted this turn and response output has started");
        }
        if (snap.idle_ms >= 120000ULL) {
            notes.push_back("idle_without_progress_seconds=" + std::to_string(snap.idle_ms / 1000ULL));
        }
        if (snap.has_finished_run && !snap.completion_handled) {
            notes.push_back("finished run is waiting for completion handling");
        }
    }

    if (notes.empty()) {
        return agentVisibleStatusReason(agent_id);
    }

    std::ostringstream joined;
    for (size_t index = 0; index < notes.size(); ++index) {
        if (index > 0) {
            joined << "; ";
        }
        joined << notes[index];
    }
    return joined.str();
}

std::string ConsoleShell::rawAgentTranscript(const std::string& agent_id) const {
    const std::string persisted = persistedTranscriptForAgent(*wf_, agent_id);
    std::string combined;
    runtime::Session* latest_session = nullptr;
    if (host_) {
        for (auto* session : host_->allSessions()) {
            if (!session) {
                continue;
            }
            const std::string session_id(session->id());
            if (ctrl_.resolveAgentIdForProcess(session_id) != agent_id) {
                continue;
            }
            latest_session = session;
            const runtime::SessionSnapshot session_snapshot = session->snapshot();
            const auto* buf = session->terminalBuffer();
            std::string session_text;
            if (buf) {
                auto terminal_snapshot = buf->snapshot();
                for (const auto& line : terminal_snapshot.lines) {
                    for (const auto& cell : line) {
                        session_text.push_back(cell.ch < 128 ? static_cast<char>(cell.ch) : '?');
                    }
                    while (!session_text.empty() && session_text.back() == ' ') {
                        session_text.pop_back();
                    }
                    session_text.push_back('\n');
                }
                while (!session_text.empty() && session_text.back() == '\n') {
                    session_text.pop_back();
                }
            }
            if (trimCopy(session_text).empty()) {
                session_text = session_snapshot.output_buffer;
            }
            if (trimCopy(session_text).empty()) {
                session_text = session_snapshot.raw_output_buffer;
            }
            if (trimCopy(session_text).empty()) {
                continue;
            }
            if (!combined.empty()) {
                combined.append("\n");
            }
            combined.append(session_text);
        }
    }
    if (!trimCopy(combined).empty()) {
        if (!trimCopy(persisted).empty() &&
            latest_session && !latest_session->awaitingResponse() &&
            !transcriptHasMeaningfulAgentOutput(combined)) {
            return persisted;
        }
        return combined;
    }
    return persisted;
}

std::string ConsoleShell::readableAgentTranscript(const std::string& agent_id,
                                                  bool show_low_signal) const {
    return buildReadableTerminalText(rawAgentTranscript(agent_id), show_low_signal);
}

void ConsoleShell::clearSelectedAgentOverride() {
    if (selected_agent_id_.empty()) {
        return;
    }
    agent_overrides_.erase(selected_agent_id_);
}

void ConsoleShell::setSelectedAgentLauncherPreset(LaunchPreset preset) {
    if (selected_agent_id_.empty()) {
        return;
    }

    LaunchProfile profile = resolvedProfileForAgent(selected_agent_id_);
    profile.use_default = false;
    profile.follow_default_launcher = false;
    profile.preset = preset;
    profile.interactive_backend =
        preset == LaunchPreset::ClaudeCode
            ? SessionBackend::StreamJson
            : (preset == LaunchPreset::Codex ? SessionBackend::ConPty : SessionBackend::LegacyPipe);
    agent_overrides_[selected_agent_id_] = normalizeLaunchProfileDefaultsPortable(profile);
}

std::string ConsoleShell::readMultilineInput() {
    std::ostringstream buffer;
    std::string line;
    bool first = true;
    while (std::getline(std::cin, line)) {
        if (trimCopy(line) == ".") break;
        if (!first) buffer << "\n";
        buffer << line;
        first = false;
    }
    return trimCopy(buffer.str());
}

SessionPreview ConsoleShell::buildPreview() {
    return buildSessionPreview({
        .wf = *wf_,
        .prompt_text = wf_->current_task_utf8,
        .backend_label = "console",
        .summary_text = {},
        .selected_agent_id = selected_agent_id_,
        .selected_terminal_agent_id = selected_terminal_agent_id_,
        .terminal_show_low_signal = terminal_show_low_signal_,
        .transcript_for_agent = [this](const std::string& agent_id) -> std::string {
            return rawAgentTranscript(agent_id);
        },
    });
}

void ConsoleShell::printAgentTree(const std::vector<AgentPreview>& agents, int indent) {
    for (const auto& agent : agents) {
        for (int i = 0; i < indent; ++i) std::cout << "  ";
        std::cout << agent.id << " [" << agent.role << "] — " << agent.status << "\n";
        printAgentTree(agent.children, indent + 1);
    }
}

// ── WorkflowDelegate implementation ──────────────────────────────

void ConsoleShell::onChatLine(ChatLineRole role, const std::string& sender_utf8,
                              const std::string& text_utf8, bool plan_related) {
    appendChatLine(role, sender_utf8, text_utf8, plan_related);
    persistVisibleStateSoon();
    if (terminal_mode_active_) {
        return;
    }
    syncPrint(sender_utf8 + ": " + text_utf8);
}

void ConsoleShell::onRunLogEvent(const std::string& event, const std::string& detail) {
    // Persist every workflow event to the run_log jsonl file so post-mortems
    // can trace phase transitions, completions, errors etc. Previously this
    // handler only forwarded the message to stdout — file-backed logging was
    // wired on the GUI side but not on the console. That meant the child
    // console's run_log never recorded anything beyond run_start/session_start,
    // which hid the precise step that dropped completions in the "hej" repro.
    automation_controller_.appendRunLogEvent(automationState(), *wf_, event, detail);
    if (terminal_mode_active_) {
        return;
    }
    std::string msg = "[log] " + event;
    if (!detail.empty()) msg += " — " + detail;
    syncPrint(msg);
}

void ConsoleShell::onAgentStatusChanged(const std::string& agent_id, const std::string& new_status) {
    TreeAgent* agent = findTreeAgentMutable(wf_->tree_agents, agent_id);
    if (agent) agent->status = new_status;
    preview_dirty_ = true;
    persistVisibleStateSoon();
}

void ConsoleShell::onPhaseChanged(Phase, Phase new_phase, const std::string& reason) {
    (void)new_phase;
    persistVisibleStateSoon(new_phase == Phase::Complete);
    if (terminal_mode_active_) {
        return;
    }
    syncPrint("[phase] " + ctrl_.currentPhaseLabel() + " (" + reason + ")");
    preview_dirty_ = true;
}

void ConsoleShell::onStatusBarUpdate(int, const std::string& text_utf8) {
    if (terminal_mode_active_) {
        return;
    }
    syncPrint("[status] " + text_utf8);
}

void ConsoleShell::onTreeRefreshNeeded() {
    preview_dirty_ = true;
    persistVisibleStateSoon();
}
void ConsoleShell::onTerminalTabsChanged() { preview_dirty_ = true; }
void ConsoleShell::onTeamPlanRefreshNeeded() { preview_dirty_ = true; }

std::string ConsoleShell::requestAgentSession(const std::string& id,
                                               const std::string& label_utf8,
                                               const std::string& role,
                                               const LaunchProfileRef& profile_ref,
                                               const std::string& prompt,
                                               const std::string& cwd) {
    if (!host_) return {};
    LaunchProfile resolved = resolvedProfileForAgent(id);
    runtime::LaunchProfile lp;
    lp.command = profile_ref.command.empty() ? resolved.command : profile_ref.command;
    lp.args = profile_ref.args;
    lp.model = profile_ref.model.empty() ? resolved.model : profile_ref.model;
    lp.reasoning_effort = profile_ref.reasoning_effort.empty()
        ? resolved.reasoning_effort
        : profile_ref.reasoning_effort;
    lp.cwd = profile_ref.cwd.empty() ? cwd : profile_ref.cwd;
    lp.dangerous_mode = resolved.dangerous_mode;
    lp.interactive_backend = resolved.interactive_backend;
    lp.wizard_bridge_mode = resolved.wizard_bridge_mode;
    if (!profile_ref.use_default) {
        lp.preset = presetFromName(profile_ref.preset_name);
    } else {
        lp.preset = resolved.preset;
    }

    runtime::SessionCreateRequest req;
    req.id = id;
    req.role = role;
    req.label = std::wstring(label_utf8.begin(), label_utf8.end());
    req.launch_profile = lp;
    req.initial_prompt = prompt;
    req.working_directory = cwd;

    if (!ensureProjectTrust(lp.cwd)) {
        return {};
    }

    auto result = host_->createSession(req);
    if (!result.ok()) {
        syncPrint("[error] Failed to create session for " + id);
        return {};
    }
    return std::string(result.session->id());
}

bool ConsoleShell::requestPromptQueue(const std::string& process_id,
                                       const std::string& prompt,
                                       const std::string& tag,
                                       bool resume_context,
                                       bool prioritize) {
    if (!host_) return false;
    runtime::Session* session = host_->findSession(process_id);
    if (!session) return false;
    auto result = session->queuePrompt({prompt, tag, resume_context, prioritize});
    return result.ok();
}

bool ConsoleShell::requestProjectTrust(const std::string& cwd) {
    std::cout << "Trust project: " << cwd << "? [Y/n] " << std::flush;
    std::string answer;
    std::getline(std::cin, answer);
    std::string lower = toLowerCopy(trimCopy(answer));
    return lower.empty() || lower == "y" || lower == "yes";
}

std::string ConsoleShell::requestAgentTranscript(const std::string& agent_id) const {
    return readableAgentTranscript(agent_id, terminal_show_low_signal_);
}

unsigned long long ConsoleShell::currentTickMs() const {
    return steadyTickMs();
}

std::string ConsoleShell::currentPhaseLabel() const {
    return ctrl_.currentPhaseLabel();
}

std::string ConsoleShell::runtimeModeLabel() const {
    return "console";
}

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
        statuses[agent->id] = agentDerivedVisibleStatus(agent->id);
        reasons[agent->id] = agentVisibleStatusReason(agent->id);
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

nlohmann::json ConsoleShell::buildChatSnapshot() const {
    if (!chat_snapshot_dirty_) {
        return cached_chat_snapshot_;
    }
    nlohmann::json chat = nlohmann::json::array();
    std::lock_guard lock(chat_mutex_);
    for (const auto& line : wf_->chat_lines) {
        chat.push_back({
            {"sender", toUtf8(line.sender)},
            {"text", toUtf8(line.text)},
            {"plan_related", line.plan_related},
        });
    }
    cached_chat_snapshot_ = std::move(chat);
    chat_snapshot_dirty_ = false;
    return cached_chat_snapshot_;
}

std::string ConsoleShell::summaryTextUtf8() const {
    const_cast<ConsoleShell*>(this)->refreshPreviewIfDirty();
    return cached_preview_.summary;
}

nlohmann::json ConsoleShell::buildSessionPreviewSnapshot() const {
    const_cast<ConsoleShell*>(this)->refreshPreviewIfDirty();
    return cached_preview_json_;
}

nlohmann::json ConsoleShell::buildTerminalSnapshots() const {
    nlohmann::json terminals = nlohmann::json::object();
    std::function<void(const std::vector<TreeAgent>&)> append = [&](const std::vector<TreeAgent>& agents) {
        for (const auto& agent : agents) {
            terminals[agent.id] = requestAgentTranscript(agent.id);
            append(agent.children);
        }
    };
    append(wf_->tree_agents);
    return terminals;
}

nlohmann::json ConsoleShell::buildManagedTerminalSnapshot() const {
    if (!host_) {
        return nlohmann::json::array();
    }
    std::vector<runtime::SessionSnapshot> sessions;
    for (auto* session : host_->allSessions()) {
        if (!session) {
            continue;
        }
        sessions.push_back(session->snapshot());
    }
    return team_app::buildManagedTerminalSnapshot(
        sessions,
        [this](std::string_view session_id) {
            return ctrl_.resolveAgentIdForProcess(std::string(session_id));
        });
}

void ConsoleShell::queueTeamCreation(const std::string& task) {
    startTask(task);
}

void ConsoleShell::selectAgentForAutomation(const std::string& agent_id,
                                            bool switch_to_terminal) {
    if (agent_id.empty()) {
        return;
    }
    selected_agent_id_ = agent_id;
    if (switch_to_terminal) {
        markTerminalSelectionManual();
        selected_terminal_agent_id_ = agent_id;
    }
    preview_dirty_ = true;
}

void ConsoleShell::sendTerminalForAutomation(const std::string& agent_id,
                                             const std::string& text) {
    if (agent_id.empty() || text.empty()) {
        return;
    }
    runtime::Session* session = host_ ? host_->findLatestSessionByPrefix(agent_id) : nullptr;
    const bool uses_exec = session && session->usesExecTransport();
    const bool ok = dispatchTerminalInput(agent_id, text);
    auto action_snapshot = terminalControlSnapshotForAgent(agent_id);
    if (session) {
        action_snapshot.terminal_control_mode = uses_exec ? "queued_turn" : "stdin";
        action_snapshot.terminal_writable = !session->isDone();
        action_snapshot.terminal_live = !session->isDone();
    }
    team_app::recordTerminalControlAction(last_terminal_control_action_by_agent_,
                                          agent_id,
                                          "automation",
                                          text,
                                          ok ? (uses_exec ? "queued" : "sent")
                                             : (uses_exec ? "queue_failed"
                                                          : "send_failed"),
                                          action_snapshot,
                                          steadyTickMs());
}

bool ConsoleShell::setAgentModelOverrideForAutomation(const std::string& agent_id,
                                                      const std::string& model,
                                                      std::string& error) {
    const std::string resolved_agent = trimCopy(agent_id).empty()
        ? trimCopy(selected_agent_id_)
        : trimCopy(agent_id);
    const std::string resolved_model = trimCopy(model);
    if (resolved_agent.empty()) {
        error = "no selected agent";
        return false;
    }
    if (resolved_model.empty()) {
        error = "missing model";
        return false;
    }
    setAgentModelOverride(resolved_agent, resolved_model);
    return true;
}

bool ConsoleShell::setControlTextForAutomation(const std::string&,
                                               const std::wstring&,
                                               std::string& error) {
    error = "console runtime does not expose UI control text automation";
    return false;
}

bool ConsoleShell::clickControlForAutomation(const std::string&,
                                             std::string& error) {
    error = "console runtime does not expose clickable UI controls";
    return false;
}

bool ConsoleShell::sendKeyForAutomation(const std::string&,
                                        const std::string&,
                                        bool,
                                        bool,
                                        bool,
                                        std::string& error) {
    error = "console runtime does not expose UI key automation";
    return false;
}

bool ConsoleShell::selectComboForAutomation(const std::string&,
                                            int,
                                            std::string& error) {
    error = "console runtime does not expose combo automation";
    return false;
}

bool ConsoleShell::setCheckForAutomation(const std::string& control,
                                         bool checked,
                                         std::string& error) {
    const std::string normalized_control = toLowerCopy(trimCopy(control));
    if (normalized_control == "terminal_trace" || normalized_control == "terminal_trace_check") {
        terminal_show_low_signal_ = checked;
        preview_dirty_ = true;
        return true;
    }
    error = "console runtime only exposes terminal_trace checkbox automation";
    return false;
}

bool ConsoleShell::selectTabForAutomation(const std::string&,
                                          int,
                                          std::string& error) {
    error = "console runtime does not expose tab automation";
    return false;
}

bool ConsoleShell::invokeAutomationAction(const std::string& action,
                                          std::string& error) {
    const std::string key = toLowerCopy(trimCopy(action));
    if (key == "close_app") {
        // Mirror the GUI WM_CLOSE -> beginShutdown sequence so an automation-
        // initiated close is visible in the run log. The matching run_end is
        // appended by shutdown_runtime() in run().
        onRunLogEvent("wm_close", "");
        running_ = false;
        return true;
    }
    if (key == "force_oversight" || key == "trigger_oversight") {
        ctrl_.runOversight(true);
        return true;
    }
    if (key == "health_check" || key == "trigger_health_check") {
        ctrl_.recoverStalledAgents();
        ctrl_.runStateConsistencyAudit(StateAuditTrigger::Periodic);
        if (wf_->network_available && !wf_->pending_agent_resumes.empty()) {
            requestResumePendingAgentPrompts("System", true);
        }
        return true;
    }
    if (key == "resume_pending_agents" || key == "resume_paused_agents") {
        requestResumePendingAgentPrompts("System", true);
        return true;
    }
    if (key == "interrupt_selected_agent" || key == "interrupt_current_agent" || key == "interrupt_agent") {
        if (selected_agent_id_.empty()) {
            error = "no selected agent";
            return false;
        }
        if (!interruptActiveAgentRun(selected_agent_id_,
                                     "Manual interruption requested from the VS Code Wizard shell.")) {
            error = "selected agent has no active run to interrupt";
            return false;
        }
        return true;
    }
    if (key == "agent_use_default") {
        if (selected_agent_id_.empty()) {
            error = "no selected agent";
            return false;
        }
        clearSelectedAgentOverride();
        return true;
    }
    if (key == "agent_force_codex") {
        if (selected_agent_id_.empty()) {
            error = "no selected agent";
            return false;
        }
        setSelectedAgentLauncherPreset(LaunchPreset::Codex);
        return true;
    }
    if (key == "agent_force_claude") {
        if (selected_agent_id_.empty()) {
            error = "no selected agent";
            return false;
        }
        setSelectedAgentLauncherPreset(LaunchPreset::ClaudeLegacy);
        return true;
    }
    if (key == "agent_force_claude_code") {
        if (selected_agent_id_.empty()) {
            error = "no selected agent";
            return false;
        }
        setSelectedAgentLauncherPreset(LaunchPreset::ClaudeCode);
        return true;
    }
    if (key == "flush_snapshot") {
        persistRestorableSessionState(false);
        return true;
    }
    if (key == "restore_latest_session") {
        refreshRecentRestoreEntries();
        if (wf_->recent_restore_entries.empty()) {
            error = "no recent sessions";
            return false;
        }
        return restoreSessionFromPath(wf_->recent_restore_entries.front().state_path, false);
    }
    error = "console runtime does not support generic automation actions";
    return false;
}

std::string ConsoleShell::controlTextForAutomation(const std::string& control,
                                                   std::string& error) {
    const std::string normalized_control = toLowerCopy(trimCopy(control));
    if (normalized_control == "terminal_view" || normalized_control == "terminal_trace" ||
        normalized_control == "terminal_trace_check") {
        error.clear();
        return requestAgentTranscript(selected_terminal_agent_id_);
    }
    error = "console runtime only exposes terminal_view control text";
    return {};
}

nlohmann::json ConsoleShell::viewMetricsForAutomation(const std::string&,
                                                      std::string& error) {
    error = "console runtime does not expose UI view metrics";
    return nlohmann::json::object();
}

bool ConsoleShell::captureWindowForAutomation(const std::filesystem::path&,
                                              std::string& error) {
    error = "console runtime does not expose window capture";
    return false;
}

std::string ConsoleShell::selectedAgentId() const {
    return selected_agent_id_;
}

std::string ConsoleShell::selectedTerminalAgentId() const {
    return selected_terminal_agent_id_;
}

bool ConsoleShell::launchInstanceForAutomation(const nlohmann::json& request,
                                               nlohmann::json& response_payload,
                                               std::string& error_code,
                                               std::string& error_message) {
    const std::string startup_task = jsonStringField(request, {"startup_task", "initial_prompt", "task"});
    const std::string restore_utf8 = jsonStringField(request, {"restore_path", "path", "restore"});
    if (!trimCopy(restore_utf8).empty()) {
        if (!restoreSessionFromPath(std::filesystem::u8path(restore_utf8), false)) {
            error_code = "restore_failed";
            error_message = "restore failed";
            return false;
        }
        response_payload = nlohmann::json{
            {"instance_id", wf_->session_id},
            {"pid", currentProcessIdPortable()},
            {"restore_path", restore_utf8},
            {"reused_runtime", true},
        };
        return true;
    }
    if (trimCopy(startup_task).empty()) {
        error_code = "invalid_request";
        error_message = "console runtime requires startup_task or restore_path";
        return false;
    }
    startTask(startup_task);
    response_payload = nlohmann::json{
        {"instance_id", wf_->session_id},
        {"pid", currentProcessIdPortable()},
        {"startup_task_chars", startup_task.size()},
        {"reused_runtime", true},
    };
    return true;
}

bool ConsoleShell::closeInstanceForAutomation(const nlohmann::json&,
                                              nlohmann::json& response_payload,
                                              std::string& error_code,
                                              std::string& error_message) {
    error_code.clear();
    error_message.clear();
    running_ = false;
    response_payload = nlohmann::json{
        {"pid", currentProcessIdPortable()},
        {"instance_id", wf_->session_id},
        {"queued_close", true},
    };
    return true;
}

bool ConsoleShell::submitInitialPromptForAutomation(const nlohmann::json& request,
                                                    nlohmann::json& response_payload,
                                                    std::string& error_code,
                                                    std::string& error_message) {
    const std::string prompt = jsonStringField(request, {"prompt", "task", "text", "value"});
    if (trimCopy(prompt).empty()) {
        error_code = "invalid_request";
        error_message = "missing prompt";
        return false;
    }
    startTask(prompt);
    response_payload = nlohmann::json{
        {"instance_id", wf_->session_id},
        {"pid", currentProcessIdPortable()},
        {"prompt_chars", prompt.size()},
        {"queued", true},
    };
    return true;
}

bool ConsoleShell::submitFollowUpForAutomation(const nlohmann::json& request,
                                               nlohmann::json& response_payload,
                                               std::string& error_code,
                                               std::string& error_message) {
    const std::string prompt = jsonStringField(request, {"prompt", "text", "value"});
    if (trimCopy(prompt).empty()) {
        error_code = "invalid_request";
        error_message = "missing prompt";
        return false;
    }
    if (!dispatchFollowUpText(prompt)) {
        error_code = "invalid_request";
        error_message = "no active session";
        return false;
    }
    response_payload = nlohmann::json{
        {"instance_id", wf_->session_id},
        {"pid", currentProcessIdPortable()},
        {"prompt_chars", prompt.size()},
        {"queued", true},
    };
    return true;
}

bool ConsoleShell::setStartupProfileForAutomation(const nlohmann::json& request,
                                                  nlohmann::json& response_payload,
                                                  std::string& error_code,
                                                  std::string& error_message) {
    response_payload = nlohmann::json::object();
    error_code.clear();
    error_message.clear();

    const LaunchProfile previous_default = default_profile_;
    bool changed_default_profile = false;
    bool changed_fenrus_launcher = false;
    bool changed_team_mode = false;

    TeamRunMode parsed_mode = wf_->run_mode;
    std::string mode_error;
    if (parseRunModeField(request, parsed_mode, mode_error)) {
        changed_team_mode = wf_->run_mode != parsed_mode;
        wf_->run_mode = parsed_mode;
    } else if (!mode_error.empty()) {
        error_code = "invalid_request";
        error_message = mode_error;
        return false;
    }

    if (const std::optional<std::string> launcher =
            optionalJsonStringField(request, {"launcher_preset", "launcher", "preset"})) {
        LaunchPreset preset = LaunchPreset::Gemini;
        std::string preset_error;
        if (!parsePresetField(*launcher, preset, preset_error)) {
            error_code = "invalid_request";
            error_message = preset_error;
            return false;
        }
        default_profile_.preset = preset;
        default_profile_.interactive_backend =
            defaultSessionBackendForPresetPortable(default_profile_.preset);
        changed_default_profile = true;
    }

    if (request.contains("dangerous_mode")) {
        if (!request["dangerous_mode"].is_boolean()) {
            error_code = "invalid_request";
            error_message = "dangerous_mode must be a boolean";
            return false;
        }
        default_profile_.dangerous_mode = request["dangerous_mode"].get<bool>();
        changed_default_profile = true;
    }

    if (const std::optional<std::string> command =
            optionalJsonStringField(request, {"command"})) {
        default_profile_.command = *command;
        default_profile_.args.clear();
        changed_default_profile = true;
    }

    if (const std::optional<std::string> model =
            optionalJsonStringField(request, {"model"})) {
        default_profile_.model = *model;
        changed_default_profile = true;
    }

    if (const std::optional<std::string> effort =
            optionalJsonStringField(request, {"reasoning_effort"})) {
        default_profile_.reasoning_effort = *effort;
        changed_default_profile = true;
    }

    if (const std::optional<std::string> fenrus =
            optionalJsonStringField(request, {"fenrus_launcher", "fenrus",
                                              "fenrus_launcher_selection"})) {
        const std::string lower = toLowerCopy(*fenrus);
        if (lower.empty() || lower == "default" || lower == "shared" || lower == "inherit") {
            changed_fenrus_launcher = fenrus_launcher_override_.has_value();
            fenrus_launcher_override_.reset();
        } else {
            LaunchPreset next = LaunchPreset::ClaudeCode;
            std::string preset_error;
            if (!parsePresetField(lower, next, preset_error)) {
                error_code = "invalid_request";
                error_message = "fenrus_launcher " + preset_error;
                return false;
            }
            changed_fenrus_launcher = !fenrus_launcher_override_.has_value() ||
                                      fenrus_launcher_override_.value() != next;
            fenrus_launcher_override_ = next;
        }
    }

    if (!changed_team_mode && !changed_default_profile && !changed_fenrus_launcher) {
        error_code = "invalid_request";
        error_message = "set_startup_profile requires at least one supported field";
        return false;
    }

    if (changed_default_profile) {
        default_profile_ = normalizeLaunchProfileDefaultsPortable(default_profile_);
        wf_->cli_preset_label = launchPresetNamePortable(default_profile_.preset);
        if (previous_default.preset != default_profile_.preset ||
            previous_default.command != default_profile_.command ||
            previous_default.args != default_profile_.args ||
            previous_default.model != default_profile_.model ||
            previous_default.reasoning_effort != default_profile_.reasoning_effort ||
            previous_default.interactive_backend != default_profile_.interactive_backend ||
            previous_default.cwd != default_profile_.cwd ||
            previous_default.wizard_bridge_mode != default_profile_.wizard_bridge_mode) {
            requestResumePendingAgentPrompts("System", false);
        }
    }

    response_payload = nlohmann::json{
        {"instance_id", wf_->session_id},
        {"pid", currentProcessIdPortable()},
        {"team_mode", teamRunModeWireValue(wf_->run_mode)},
        {"default_profile", serializeLaunchProfile(default_profile_)},
        {"fenrus_launcher_selection",
         fenrus_launcher_override_ ? presetName(*fenrus_launcher_override_) : std::string("default")},
        {"fenrus_launcher_follows_shared_profile", !fenrus_launcher_override_.has_value()},
    };
    return true;
}

nlohmann::json ConsoleShell::startupProfileSnapshotForAutomation() const {
    return nlohmann::json{
        {"team_mode", teamRunModeWireValue(wf_->run_mode)},
        {"default_profile", serializeLaunchProfile(default_profile_)},
        {"fenrus_launcher_selection",
         fenrus_launcher_override_ ? presetName(*fenrus_launcher_override_) : std::string("default")},
        {"fenrus_launcher_follows_shared_profile", !fenrus_launcher_override_.has_value()},
    };
}

bool ConsoleShell::ensureProjectTrust(const std::string& cwd) {
    if (!environment_service_) {
        if (automation_trust_decision_.has_value()) {
            return automation_trust_decision_.value();
        }
        if (headless_prompts_) {
            return true;
        }
        return requestProjectTrust(cwd);
    }
    const auto outcome = environment_service_->ensureProjectTrust(
        *wf_,
        cwd,
        wf_->cli_preset_label.empty() ? launchPresetNamePortable(default_profile_.preset)
                                     : wf_->cli_preset_label,
        headless_prompts_ || automation_trust_decision_.has_value(),
        automation_trust_decision_,
        wf_->target_project_path);
    // Trust just transitioned to "trusted" — drain any agent that was
    // previously paused by the trust gate. Use the manual-resume path
    // (automatic_only=false) so trust-blocked entries (which carry
    // automatic_retry=false) actually fire instead of being filtered out.
    if (outcome.ok && !wf_->pending_agent_resumes.empty()) {
        requestResumePendingAgentPrompts("Trust", false);
    }
    return outcome.ok;
}

CommandResult ConsoleShell::runCommand(const std::vector<std::string>& command_args,
                                       const std::string& cwd,
                                       int timeout_ms) {
    CommandResult result;
    if (command_args.empty()) {
        return result;
    }

    std::vector<std::string> actual_args = command_args;
    if (!actual_args.empty() && consoleNeedsCmdWrapper(actual_args.front())) {
        actual_args = {"cmd.exe", "/d", "/c", team_app::joinWindowsCommandArgsForCreateProcess(command_args)};
    }
    result.command_preview = team_app::joinWindowsCommandArgsForCreateProcess(actual_args);

    SECURITY_ATTRIBUTES sa{sizeof(sa), nullptr, TRUE};
    const auto stdout_path = consoleCommandTempPath("stdout.txt");
    const auto stderr_path = consoleCommandTempPath("stderr.txt");

    HANDLE stdout_handle = CreateFileW(stdout_path.wstring().c_str(),
                                       GENERIC_WRITE,
                                       FILE_SHARE_READ | FILE_SHARE_WRITE,
                                       &sa,
                                       CREATE_ALWAYS,
                                       FILE_ATTRIBUTE_TEMPORARY,
                                       nullptr);
    HANDLE stderr_handle = CreateFileW(stderr_path.wstring().c_str(),
                                       GENERIC_WRITE,
                                       FILE_SHARE_READ | FILE_SHARE_WRITE,
                                       &sa,
                                       CREATE_ALWAYS,
                                       FILE_ATTRIBUTE_TEMPORARY,
                                       nullptr);
    if (stdout_handle == INVALID_HANDLE_VALUE || stderr_handle == INVALID_HANDLE_VALUE) {
        if (stdout_handle != INVALID_HANDLE_VALUE) {
            CloseHandle(stdout_handle);
        }
        if (stderr_handle != INVALID_HANDLE_VALUE) {
            CloseHandle(stderr_handle);
        }
        return result;
    }

    const auto stdin_path = consoleCommandTempPath("stdin.txt");
    {
        std::ofstream empty(stdin_path, std::ios::binary | std::ios::trunc);
    }
    HANDLE stdin_handle = CreateFileW(stdin_path.wstring().c_str(),
                                      GENERIC_READ,
                                      FILE_SHARE_READ | FILE_SHARE_WRITE,
                                      &sa,
                                      OPEN_EXISTING,
                                      FILE_ATTRIBUTE_NORMAL,
                                      nullptr);
    if (stdin_handle == INVALID_HANDLE_VALUE) {
        CloseHandle(stdout_handle);
        CloseHandle(stderr_handle);
        std::error_code ec;
        std::filesystem::remove(stdin_path, ec);
        return result;
    }

    STARTUPINFOW si{sizeof(si)};
    si.dwFlags = STARTF_USESTDHANDLES | STARTF_USESHOWWINDOW;
    si.hStdOutput = stdout_handle;
    si.hStdError = stderr_handle;
    si.hStdInput = stdin_handle;
    si.wShowWindow = SW_HIDE;

    PROCESS_INFORMATION pi{};
    std::wstring full_command = utf8ToWidePortable(result.command_preview);
    std::wstring cwd_wide = utf8ToWidePortable(cwd);
    const BOOL created = CreateProcessW(nullptr,
                                        full_command.empty() ? nullptr : full_command.data(),
                                        nullptr,
                                        nullptr,
                                        TRUE,
                                        CREATE_NO_WINDOW,
                                        nullptr,
                                        cwd.empty() ? nullptr : cwd_wide.c_str(),
                                        &si,
                                        &pi);

    CloseHandle(stdout_handle);
    CloseHandle(stderr_handle);
    CloseHandle(stdin_handle);
    if (!created) {
        std::error_code ec;
        std::filesystem::remove(stdout_path, ec);
        std::filesystem::remove(stderr_path, ec);
        std::filesystem::remove(stdin_path, ec);
        return result;
    }

    const DWORD wait_result = WaitForSingleObject(
        pi.hProcess,
        timeout_ms > 0 ? static_cast<DWORD>(timeout_ms) : INFINITE);
    if (wait_result == WAIT_TIMEOUT) {
        result.timed_out = true;
        TerminateProcess(pi.hProcess, 1);
        WaitForSingleObject(pi.hProcess, 1000);
    }

    DWORD exit_code = 1;
    GetExitCodeProcess(pi.hProcess, &exit_code);
    result.exit_code = static_cast<int>(exit_code);
    result.stdout_output = readConsoleCommandFile(stdout_path);
    result.stderr_output = readConsoleCommandFile(stderr_path);
    result.output = result.stdout_output;
    if (!result.stderr_output.empty()) {
        if (!result.output.empty() && result.output.back() != '\n') {
            result.output.push_back('\n');
        }
        result.output += result.stderr_output;
    }
    result.success = !result.timed_out && exit_code == 0;

    CloseHandle(pi.hProcess);
    CloseHandle(pi.hThread);
    std::error_code ec;
    std::filesystem::remove(stdout_path, ec);
    std::filesystem::remove(stderr_path, ec);
    std::filesystem::remove(stdin_path, ec);
    return result;
}

bool ConsoleShell::confirmProjectTrust(const std::wstring& message,
                                       const std::wstring& title) {
    syncPrint(wideToUtf8Portable(title));
    syncPrint(wideToUtf8Portable(message));
    return requestProjectTrust(wf_->pending_trust_project.empty() ? wf_->target_project_path
                                                                 : wf_->pending_trust_project);
}

std::wstring ConsoleShell::toWideText(const std::string& text) const {
    return std::wstring(text.begin(), text.end());
}

bool ConsoleShell::dispatchPromptToRuntime(const std::string& agent_id,
                                           const std::string& prompt,
                                           const std::string& tag,
                                           const std::string& role,
                                           const std::string& cwd,
                                            bool fresh_context,
                                            bool prioritize) {
    runtime::Session* session = host_ ? host_->findLatestSessionByPrefix(agent_id) : nullptr;
    if (session && !fresh_context) {
        if (!session->hasLiveProcess() && !session->awaitingResponse() && session->resumeRestoredQueue()) {
            return true;
        }
        auto result = session->queuePrompt({prompt, tag, true, prioritize});
        return result.ok();
    }
    // Creating a new session: passing `prompt` as the initial prompt would
    // make `AgentProcess::spawn` queue it under the auto-generated
    // "<id>-bootstrap" tag, which handleCompletedPrompt has no handler for —
    // the completion arrives, last_completed_response is updated, but no
    // phase advancement is triggered (erasmus-plan / worker-N-plan branches
    // never fire), so the workflow stalls in "planning". Create the session
    // with an empty initial prompt and then queue the real prompt under the
    // orchestrator's tag.
    std::string proc_id = requestAgentSession(agent_id, displayNameForAgentIdUtf8(agent_id),
                                               role, LaunchProfileRef{.cwd = cwd}, "", cwd);
    if (proc_id.empty()) {
        return false;
    }
    runtime::Session* new_session = host_ ? host_->findSession(proc_id) : nullptr;
    if (!new_session) {
        return false;
    }
    auto result = new_session->queuePrompt({prompt, tag, true, prioritize});
    return result.ok();
}

void ConsoleShell::resetTerminalSelectionTracking() {
    terminal_selection_source_ = TerminalSelectionSource::Auto;
    terminal_execution_autofocus_done_ = false;
}

void ConsoleShell::markTerminalSelectionManual() {
    restored_terminal_selection_lock_.clear();
    terminal_selection_source_ = TerminalSelectionSource::Manual;
    terminal_execution_autofocus_done_ = true;
}

void ConsoleShell::markTerminalSelectionRestored(const std::string& agent_id) {
    const std::string trimmed = trimCopy(agent_id);
    restored_terminal_selection_lock_ = trimmed;
    terminal_selection_source_ = trimmed.empty()
        ? TerminalSelectionSource::Auto
        : TerminalSelectionSource::Restored;
    terminal_execution_autofocus_done_ = !trimmed.empty();
}

bool ConsoleShell::shouldAutoFocusTerminalRoute(const std::string& agent_id) const {
    const std::string routed = trimCopy(agent_id);
    if (routed.empty()) {
        return false;
    }
    if (terminal_selection_source_ != TerminalSelectionSource::Auto ||
        terminal_execution_autofocus_done_) {
        return false;
    }
    if (selected_terminal_agent_id_.empty() || selected_terminal_agent_id_ == routed) {
        return true;
    }
    if (!findTreeAgent(wf_->tree_agents, selected_terminal_agent_id_)) {
        return true;
    }
    return !isLeaderId(routed) && isLeaderId(selected_terminal_agent_id_);
}

void ConsoleShell::onTerminalAgentRouted(const std::string& agent_id) {
    if (!restored_terminal_selection_lock_.empty() &&
        !findTreeAgent(wf_->tree_agents, restored_terminal_selection_lock_)) {
        restored_terminal_selection_lock_.clear();
        if (terminal_selection_source_ == TerminalSelectionSource::Restored) {
            resetTerminalSelectionTracking();
        }
    }

    bool focused_execution_lane = false;
    if (!restored_terminal_selection_lock_.empty() &&
        findTreeAgent(wf_->tree_agents, restored_terminal_selection_lock_)) {
        selected_terminal_agent_id_ = restored_terminal_selection_lock_;
    } else if (shouldAutoFocusTerminalRoute(agent_id)) {
        selected_terminal_agent_id_ = agent_id;
        selected_agent_id_ = agent_id;
        terminal_execution_autofocus_done_ = true;
        focused_execution_lane = true;
    } else if (selected_terminal_agent_id_.empty()) {
        selected_terminal_agent_id_ = agent_id;
        selected_agent_id_ = agent_id;
        terminal_execution_autofocus_done_ = !isLeaderId(agent_id);
        focused_execution_lane = true;
    }
    if (focused_execution_lane) {
        preview_dirty_ = true;
    } else if (terminal_mode_active_) {
        selected_agent_id_ = selected_terminal_agent_id_.empty()
            ? agent_id
            : selected_terminal_agent_id_;
    }
}

void ConsoleShell::requestEranaCommentary(const std::string&, const std::string&,
                                           const std::string&, const std::string&) {
    // Erana is out of scope for console v1
}

void ConsoleShell::onValidationDone(const std::string& response) {
    ValidationVerdict verdict = parseValidationVerdict(response);
    if (verdict == ValidationVerdict::Fail || verdict == ValidationVerdict::Unknown) {
        wf_->validation_result = response;
        syncPrint("[validation] Failed — requesting revisions.");
        ctrl_.requestValidationRework(ctrl_.validationAgentId(), response);
        return;
    }

    std::string follow_up = parseValidationFollowUpTask(response);
    wf_->validation_result = ensureValidationFollowUpIndicator(response, follow_up);

    if (!follow_up.empty()) {
        syncPrint("[validation] Passed with follow-up task: " + follow_up.substr(0, 120));
        startTask(follow_up);
        return;
    }

    ctrl_.setPhase(Phase::Complete, "validation_done");
    if (wf_->run_mode == TeamRunMode::Simple && !wf_->simple_execution_agent.empty()) {
        wf_->worker_finished[wf_->simple_execution_agent] = true;
        ctrl_.updateAgentStatus(wf_->simple_execution_agent, "done");
    }
    ctrl_.updateAgentStatus("erasmus", ctrl_.leaderBaselineStatus("erasmus"));
    ctrl_.updateAgentStatus("fenrus", ctrl_.leaderBaselineStatus("fenrus"));
    const std::string executor_id = ctrl_.synthesisAgentId();
    if (!executor_id.empty()) {
        auto it = wf_->last_completed_response.find(executor_id);
        if (it != wf_->last_completed_response.end() && !trimCopy(it->second).empty()) {
            ChatLineRole role = ChatLineRole::Worker;
            if (executor_id == "erasmus") {
                role = ChatLineRole::Erasmus;
            } else if (executor_id == "fenrus") {
                role = ChatLineRole::Fenrus;
            }
            appendChatLine(role, displayNameForAgentIdUtf8(executor_id), it->second, false);
        }
    }
    appendChatLine(ChatLineRole::Dim,
                   "System",
                   "Task complete. Summary is available in the Summary tab.",
                   false);
    if (!wf_->deferred_follow_up_notes.empty()) {
        appendChatLine(ChatLineRole::Dim,
                       "System",
                       "Deferred follow-up notes are queued in TEAM_PLAN.md for the next run.",
                       true);
    }
    persistVisibleStateSoon(true);
    syncPrint("[validation] Passed. Task complete.");
}

void ConsoleShell::dispatchInitialErasmusPlanIfReady(bool) {
    // No Erana warmup in console mode; plan dispatch is immediate
}

void ConsoleShell::startCompletedSessionFollowUpTask(const std::string& detail) {
    std::string task = trimCopy(detail);
    if (task.empty()) return;
    syncPrint("[follow-up] Starting: " + task.substr(0, 120));
    startTask(task);
}

int ConsoleShell::applySupervisorDirectivesFromResponse(
    const std::string& supervisor_id,
    const std::string& response,
    std::vector<std::string>* targets) {
    return ctrl_.applySupervisorDirectives(supervisor_id, response, targets);
}

bool ConsoleShell::applyPeerLeaderNote(const std::string&, const std::string& response) {
    auto note = parsePeerLeaderNote(response);
    if (note) {
        syncPrint("[leader-note] " + *note);
    }
    return note.has_value();
}

void ConsoleShell::restoreAgentVisibleStatus(const std::string& agent_id) {
    TreeAgent* agent = findTreeAgentMutable(wf_->tree_agents, agent_id);
    if (agent) {
        preview_dirty_ = true;
    }
}

bool ConsoleShell::agentHasActiveOrPendingTurn(const std::string& agent_id) const {
    if (!host_) return false;
    runtime::Session* session = host_->findLatestSessionByPrefix(agent_id);
    if (!session) {
        return false;
    }
    if (wf_->pending_agent_resumes.contains(agent_id)) {
        return true;
    }
    if (session->hasFinishedRun() && !session->completionHandled()) {
        return true;
    }
    return session->hasActiveOrQueuedTurn();
}

bool ConsoleShell::agentHasTagActiveOrQueued(const std::string& agent_id,
                                              const std::string& tag) const {
    if (!host_) return false;
    runtime::Session* session = host_->findLatestSessionByPrefix(agent_id);
    if (!session) return false;
    if (session->hasFinishedRun() && !session->completionHandled()) {
        return session->activeTaskTag().find(tag) != std::string::npos;
    }
    return session->hasActiveOrQueuedTurn() &&
           session->activeTaskTag().find(tag) != std::string::npos;
}

void ConsoleShell::onStateAuditIssue(const std::string& title, const std::string& detail) {
    appendStateAuditIssueMarkdown(run_artifact_dir_, title, detail);
    syncPrint("[audit] " + title + ": " + detail);
}

std::vector<std::string> ConsoleShell::activeExecAgentIds() const {
    std::vector<std::string> ids;
    if (!host_) return ids;
    for (auto* session : host_->allSessions()) {
        if (session && session->usesExecTransport() && !session->isDone()) {
            ids.emplace_back(session->id());
        }
    }
    return ids;
}

bool ConsoleShell::legacyProcessNeedsRecovery(const std::string&, const std::string&) const {
    return false;
}

WorkflowDelegate::AgentProcessSnapshot ConsoleShell::agentProcessSnapshot(const std::string& agent_id) const {
    AgentProcessSnapshot snap;
    if (!host_) return snap;
    runtime::Session* session = host_->findLatestSessionByPrefix(agent_id);
    if (!session) return snap;
    snap.exists = true;
    snap.uses_exec_transport = session->usesExecTransport();
    snap.awaiting_response = session->awaitingResponse();
    snap.waiting_for_server_reply = session->serverTurnStarted();
    snap.has_finished_run = session->hasFinishedRun();
    snap.completion_handled = session->completionHandled();
    snap.is_done = session->isDone();
    snap.idle_ms = session->idleDurationMs();
    snap.run_ms = session->runDurationMs();
    snap.server_wait_ms = session->serverWaitDurationMs();
    snap.active_task_tag = session->activeTaskTag();
    return snap;
}

WorkflowDelegate::AgentFailedRunSnapshot ConsoleShell::agentFailedRunSnapshot(const std::string& agent_id) const {
    AgentFailedRunSnapshot snap;
    if (!host_) return snap;
    runtime::Session* session = host_->findLatestSessionByPrefix(agent_id);
    if (!session) return snap;
    auto failed = session->failureState();
    if (!failed) return snap;
    snap.present = true;
    snap.prompt = failed->prompt;
    snap.tag = failed->tag;
    snap.detail = failed->detail;
    snap.likely_transient = failed->likely_transient;
    return snap;
}

WorkflowDelegate::ManagedTerminalSnapshot
ConsoleShell::agentManagedTerminalSnapshot(const std::string& agent_id) const {
    return managedTerminalSnapshotForAgent(buildManagedTerminalSnapshot(), agent_id);
}

WorkflowDelegate::ManagedTerminalSnapshot
ConsoleShell::terminalControlSnapshotForAgent(const std::string& agent_id) const {
    return terminalControlSnapshotForAgent(agent_id, buildManagedTerminalSnapshot());
}

WorkflowDelegate::ManagedTerminalSnapshot
ConsoleShell::terminalControlSnapshotForAgent(const std::string& agent_id,
                                              const nlohmann::json& managed_snapshot) const {
    if (trimCopy(agent_id).empty()) {
        return {};
    }
    runtime::Session* session = host_ ? host_->findLatestSessionByPrefix(agent_id) : nullptr;
    return mergeTerminalControlSnapshot(managedTerminalSnapshotForAgent(managed_snapshot, agent_id),
                                        providerNameForAgent(agent_id,
                                                             resolvedProfileForAgent(agent_id)),
                                        session != nullptr,
                                        session ? session->isDone() : true,
                                        session ? session->usesExecTransport() : false);
}

std::string ConsoleShell::getAgentLatestError(const std::string& agent_id) const {
    std::lock_guard lock(state_mutex_);
    auto snap = agentFailedRunSnapshot(agent_id);
    return snap.detail;
}

void ConsoleShell::clearAgentFailedRun(const std::string& agent_id) {
    if (!host_) return;
    runtime::Session* session = host_->findLatestSessionByPrefix(agent_id);
    if (session) session->clearFailureState();
}

bool ConsoleShell::abortStalledAgent(const std::string& agent_id, const std::string& reason) {
    if (!host_) return false;
    runtime::Session* session = host_->findLatestSessionByPrefix(agent_id);
    if (!session) return false;
    return session->abortStalledRun(reason).ok();
}

bool ConsoleShell::nudgeStalledAgent(const std::string& agent_id,
                                     const std::string& prompt,
                                     const std::string& tag,
                                     const std::string& reason) {
    if (!host_ || trimCopy(prompt).empty() || tag.empty()) {
        return false;
    }
    runtime::Session* session = host_->findLatestSessionByPrefix(agent_id);
    if (!session) {
        return false;
    }
    if (session->usesExecTransport()) {
        if (!session->interruptActiveRun(reason, true).ok()) {
            return false;
        }
        return session->queuePrompt({prompt, tag, true, true}).ok();
    }
    return session->sendInput(prompt, true).ok();
}

void ConsoleShell::markAgentTerminationHandled(const std::string& agent_id) {
    if (!host_) return;
    runtime::Session* session = host_->findLatestSessionByPrefix(agent_id);
    if (session) {
        session->markCompletionHandled(true);
    }
}

std::string ConsoleShell::agentDerivedVisibleStatus(const std::string& agent_id) const {
    if (agent_id.empty()) {
        return "waiting";
    }
    if (wf_->pending_agent_resumes.contains(agent_id)) {
        return "paused";
    }
    const TreeAgent* tree_agent = findTreeAgent(wf_->tree_agents, agent_id);
    if (isLeaderId(agent_id)) {
        const std::string baseline = ctrl_.leaderBaselineStatus(agent_id);
        if (!host_) {
            return baseline;
        }
        runtime::Session* session = host_->findLatestSessionByPrefix(agent_id);
        if (session && session->awaitingResponse()) {
            if (wf_->run_mode == TeamRunMode::Full || wf_->phase != Phase::Execution) {
                return baseline;
            }
            return "working";
        }
        return baseline;
    }
    if (!host_) {
        return tree_agent && !tree_agent->status.empty() ? tree_agent->status : "unknown";
    }
    runtime::Session* session = host_->findLatestSessionByPrefix(agent_id);
    const std::string approval_state = ctrl_.buildApprovalState(agent_id);
    if (approval_state == "awaiting_primary_review" ||
        approval_state == "awaiting_secondary_review") {
        return "awaiting_review";
    }
    if (approval_state == "approved" &&
        wf_->worker_finished.contains(agent_id) &&
        wf_->worker_finished.at(agent_id)) {
        return "done";
    }
    if (!session) {
        return tree_agent && !tree_agent->status.empty() ? tree_agent->status : "waiting";
    }
    if (session->awaitingResponse()) {
        return "working";
    }
    if (tree_agent && !tree_agent->status.empty() &&
        tree_agent->status != "unknown" &&
        tree_agent->status != "idle") {
        return tree_agent->status;
    }
    if (approval_state == "revision_requested") {
        return "working";
    }
    if (session->isDone()) {
        return wf_->worker_finished.contains(agent_id) && wf_->worker_finished.at(agent_id)
            ? "done"
            : "awaiting_review";
    }
    return "idle";
}

std::string ConsoleShell::agentVisibleStatusReason(const std::string& agent_id) const {
    if (agent_id.empty()) {
        return {};
    }
    if (wf_->pending_agent_resumes.contains(agent_id)) {
        return "paused turn is queued for resume";
    }
    const ManagedTerminalSnapshot managed = terminalControlSnapshotForAgent(agent_id);
    if (const std::string managed_reason = managedTerminalReasonText(managed);
        !managed_reason.empty()) {
        return managed_reason;
    }
    const TreeAgent* tree_agent = findTreeAgent(wf_->tree_agents, agent_id);
    if (isLeaderId(agent_id)) {
        runtime::Session* session = host_ ? host_->findLatestSessionByPrefix(agent_id) : nullptr;
        const std::string baseline = ctrl_.leaderBaselineStatus(agent_id);
        if (session && session->awaitingResponse() &&
            wf_->run_mode != TeamRunMode::Full &&
            wf_->phase == Phase::Execution) {
            return std::string(kActiveAwaitingResponseReason);
        }
        if (baseline == "planning") {
            return "preparing the team plan";
        }
        if (baseline == "reviewing") {
            return "blocking review is in progress";
        }
        if (baseline == "synthesizing") {
            return "synthesizing worker results";
        }
        if (baseline == "supervising") {
            if (wf_->phase == Phase::Planning) {
                return "supervising Erasmus while the team plan is still taking shape";
            }
            return "overseeing active worker lanes";
        }
        if (baseline == "awaiting_review") {
            return "waiting for blocking review";
        }
        if (baseline == "complete") {
            return "workflow is complete";
        }
        return "no active turn";
    }
    runtime::Session* session = host_ ? host_->findLatestSessionByPrefix(agent_id) : nullptr;
    const std::string approval_state = ctrl_.buildApprovalState(agent_id);
    if (approval_state == "awaiting_primary_review") {
        if (auto review_it = wf_->completion_review_states.find(agent_id);
            review_it != wf_->completion_review_states.end()) {
            return "waiting for " + review_it->second.primary_reviewer +
                " to approve the completed result";
        }
        return "waiting for blocking review";
    }
    if (approval_state == "awaiting_secondary_review") {
        if (auto review_it = wf_->completion_review_states.find(agent_id);
            review_it != wf_->completion_review_states.end()) {
            return "waiting for " + review_it->second.secondary_reviewer +
                " to approve the completed result";
        }
        return "waiting for blocking review";
    }
    if (approval_state == "revision_requested") {
        return "review requested more concrete work before acceptance";
    }
    if (approval_state == "approved" &&
        wf_->worker_finished.contains(agent_id) &&
        wf_->worker_finished.at(agent_id)) {
        return "completed work was reviewed and approved";
    }
    if (!session) {
        const std::string fallback = tree_agent ? tree_agent->status : std::string{};
        if (fallback == "planning") {
            return "drafting or revising the worker's three-way sub-plan";
        }
        if (fallback == "supervising") {
            return "overseeing active subworkers";
        }
        if (fallback == "synthesizing") {
            return "synthesizing subworker results";
        }
        if (fallback == "awaiting_review" || fallback == "reviewing") {
            return "waiting for blocking review";
        }
        if (fallback == "done" || fallback == "complete") {
            return "completed work was reviewed and approved";
        }
        if (fallback == "working") {
            return "ready to resume saved execution";
        }
        return "no session";
    }
    if (session->awaitingResponse()) {
        return std::string(kActiveAwaitingResponseReason);
    }
    if (tree_agent) {
        const std::string fallback = tree_agent->status;
        if (fallback == "planning") {
            return "drafting or revising the worker's three-way sub-plan";
        }
        if (fallback == "supervising") {
            return "overseeing active subworkers";
        }
        if (fallback == "synthesizing") {
            return "synthesizing subworker results";
        }
        if (fallback == "reviewing_subworkers") {
            return "reviewing completed subworker output";
        }
    }
    if (session->isDone()) {
        return wf_->worker_finished.contains(agent_id) && wf_->worker_finished.at(agent_id)
            ? "completed work was reviewed and approved"
            : "waiting for blocking review";
    }
    return "idle";
}

void ConsoleShell::refreshRecentRestoreEntries() {
    bool dummy = false;
    restore_service_.refreshRecentRestoreEntries({
        .wf = *wf_,
        .recent_restore_fallback_scanned = dummy,
        .derive_session_title = [](const std::string& id, const std::string& task) {
            return task.empty() ? id : normalizeWhitespace(task).substr(0, 80);
        },
    });
}

void ConsoleShell::requestResumePendingAgentPrompts(const std::string&, bool automatic_only) {
    if (automatic_only && !wf_->network_available) {
        return;
    }

    const unsigned long long now_tick = steadyTickMs();
    std::map<std::string, PendingResume> remaining;
    for (const auto& [agent_id, pending] : wf_->pending_agent_resumes) {
        if (automatic_only) {
            if (!pending.automatic_retry) {
                remaining.emplace(agent_id, pending);
                continue;
            }
            if (pending.wait_for_network && !wf_->network_available) {
                remaining.emplace(agent_id, pending);
                continue;
            }
            if (pending.next_retry_tick != 0 && pending.next_retry_tick > now_tick) {
                remaining.emplace(agent_id, pending);
                continue;
            }
        }
        const TreeAgent* agent = findTreeAgent(wf_->tree_agents, agent_id);
        const std::string role = agent ? agent->role : "worker";
        if (!dispatchPromptToRuntime(agent_id, pending.prompt, pending.tag,
                                     role, wf_->target_project_path, false, false)) {
            remaining.emplace(agent_id, pending);
        }
    }
    wf_->pending_agent_resumes = std::move(remaining);
    persistVisibleStateSoon(true);
}

bool ConsoleShell::agentNeedsRecoveryAttention(const std::string& agent_id) const {
    if (agent_id.empty()) {
        return false;
    }
    if (wf_->pending_agent_resumes.contains(agent_id)) {
        return true;
    }
    const ManagedTerminalSnapshot managed = agentManagedTerminalSnapshot(agent_id);
    if (managedTerminalNeedsRecoveryAttention(managed)) {
        return true;
    }

    const TreeAgent* found = nullptr;
    std::function<void(const std::vector<TreeAgent>&)> scan = [&](const std::vector<TreeAgent>& agents) {
        for (const auto& agent : agents) {
            if (agent.id == agent_id) {
                found = &agent;
                return;
            }
            scan(agent.children);
            if (found) {
                return;
            }
        }
    };
    scan(wf_->tree_agents);
    if (found && (found->status == "paused" || found->status == "error")) {
        return true;
    }

    auto snap = agentProcessSnapshot(agent_id);
    if (!snap.exists) {
        return false;
    }
    return snap.idle_ms > 120000 || (snap.has_finished_run && !snap.completion_handled);
}

std::string ConsoleShell::buildOversightPromptFor(const std::string& supervisor_id) const {
    std::vector<std::string> children = ctrl_.superviseeIds(supervisor_id);
    std::ostringstream prompt;
    prompt
        << "You are " << promptIdentityForAgent(supervisor_id) << " supervising a live Wizard Team App run.\n"
        << "Current phase: " << currentPhaseLabel() << ".\n"
        << strictSupervisionRulesLocal() << "\n";

    if (wf_->phase == Phase::Execution) {
        if (isLeaderId(supervisor_id)) {
            if (wf_->run_mode == TeamRunMode::Simple) {
                prompt
                    << "Simple mode is active. Review the executor progress below and decide whether they should keep going, be redirected, or be stopped and restarted with a better instruction.\n\n";
                if (!children.empty()) {
                    prompt
                        << "Return exactly one line in one of these formats:\n"
                        << children.front() << ": CONTINUE\n"
                        << children.front() << ": REDIRECT | <replacement instruction>\n"
                        << children.front() << ": STOP | <replacement instruction>\n\n";
                }
                prompt
                    << "Use REDIRECT or STOP when the executor is drifting, blocked, over-researching, or taking too long without producing the concrete requested artifact. "
                    << "Treat paused CLI failures as blocked. The app will retry transient CLI failures automatically when possible, so only redirect or stop when the work itself should change. "
                    << "Return only the executor directive line. No extra prose.\n\n";
            } else {
                std::string peer_id = peerLeaderId(supervisor_id);
                const TreeAgent* peer_agent = findTreeAgent(wf_->tree_agents, peer_id);
                const AgentProcessSnapshot peer_snap =
                    peer_id.empty() ? AgentProcessSnapshot{} : agentProcessSnapshot(peer_id);
                std::string peer_transcript = tailExcerpt(rawAgentTranscript(peer_id), 2000);
                std::string peer_status = peer_agent ? peer_agent->status : "unknown";
                std::string peer_attention = buildAgentAttentionSummary(peer_id);
                if (peer_snap.awaiting_response) {
                    peer_status += " (active)";
                }

                prompt
                    << "Review the worker progress below and decide whether each worker should keep going, be redirected, or be stopped and restarted with a better instruction.\n\n"
                    << "For each worker output exactly one line in one of these formats:\n"
                    << "worker-1: CONTINUE\n"
                    << "worker-2: REDIRECT | <replacement instruction>\n"
                    << "worker-3: STOP | <replacement instruction>\n\n"
                    << "After the worker lines you may optionally add one line in this format:\n"
                    << "LEADER_NOTE | <short corrective note for " << promptIdentityForAgent(peer_id) << ">\n\n"
                    << "Use REDIRECT or STOP when a worker is drifting, over-researching, blocked, or taking too long without producing the concrete requested artifact. "
                    << "Treat paused CLI failures and workers stuck in sub-planning without launching subworkers as blocked. "
                    << "The app will retry transient CLI failures automatically when possible, so only redirect or stop when the work itself should change. "
                    << "Use LEADER_NOTE when the other leader is missing a concrete risk, overcomplicating the work, or should change emphasis. "
                    << "Do not tell the other leader to stop. "
                    << "Return only the worker lines and an optional LEADER_NOTE line. No extra prose.\n\n";

                prompt << "Peer leader state:\n";
                prompt << "=== " << promptIdentityForAgent(peer_id) << " ===\n";
                prompt << "status: " << peer_status << "\n";
                prompt << "status_reason: " << agentVisibleStatusReason(peer_id) << "\n";
                appendManagedTerminalPromptBlock(
                    prompt,
                    peer_id,
                    [&](const std::string& agent_id) {
                        return terminalControlSnapshotForAgent(agent_id);
                    },
                    last_terminal_control_action_by_agent_);
                prompt << "attention: " << peer_attention << "\n";
                prompt << "recent_transcript:\n";
                prompt << (peer_transcript.empty() ? "<no transcript yet>" : peer_transcript) << "\n\n";
            }
        } else {
            prompt
                << "Review the subworker progress below and decide whether each subworker should keep going, be redirected, or be stopped and restarted with a better instruction.\n\n"
                << "Use the exact child ids shown below when you answer, for example:\n";
            for (const auto& child_id : children) {
                prompt << child_id << ": CONTINUE\n";
            }
            prompt << "\nUse REDIRECT or STOP when a subworker is drifting, blocked, or taking too long without producing the requested artifact. "
                   << "Treat paused CLI failures as blocked. The app retries transient CLI failures automatically when possible, so only redirect or stop when the work itself should change. "
                   << "Return only the subworker directive lines. No extra prose.\n\n";
            if (auto it = wf_->worker_subplan_states.find(supervisor_id); it != wf_->worker_subplan_states.end()) {
                prompt << "Your assignment from Erasmus:\n" << it->second.assignment << "\n\n";
                prompt << "Your approved sub-plan:\n" << it->second.plan << "\n\n";
            }
        }

        prompt << buildOriginalTaskBlock(*wf_) << "\n\n";
        prompt << "Current supervisee state:\n";
        for (const auto& child_id : children) {
            const AgentProcessSnapshot snap = agentProcessSnapshot(child_id);
            bool done = wf_->worker_finished.contains(child_id) && wf_->worker_finished.at(child_id);
            const TreeAgent* child = findTreeAgent(wf_->tree_agents, child_id);
            std::string transcript = tailExcerpt(rawAgentTranscript(child_id), 2000);

            prompt << "=== " << child_id << " ===\n";
            prompt << "status: "
                   << (done ? "done" : (child ? child->status : (snap.awaiting_response ? "running" : "idle")))
                   << "\n";
            prompt << "status_reason: " << agentVisibleStatusReason(child_id) << "\n";
            appendManagedTerminalPromptBlock(
                prompt,
                child_id,
                [&](const std::string& agent_id) {
                    return terminalControlSnapshotForAgent(agent_id);
                },
                last_terminal_control_action_by_agent_);
            if (snap.run_ms > 0) {
                prompt << "run_seconds: " << (snap.run_ms / 1000ULL) << "\n";
            }
            if (snap.idle_ms > 0) {
                prompt << "idle_seconds: " << (snap.idle_ms / 1000ULL) << "\n";
            }
            auto retry_it = wf_->worker_redirects_without_progress.find(child_id);
            int retries = retry_it == wf_->worker_redirects_without_progress.end() ? 0 : retry_it->second;
            prompt << "redirects_without_progress: " << retries << "\n";
            prompt << "attention: " << buildAgentAttentionSummary(child_id) << "\n";
            if (isPrimaryWorkerId(child_id)) {
                if (auto state_it = wf_->worker_subplan_states.find(child_id); state_it != wf_->worker_subplan_states.end()) {
                    prompt << "subplan_present: " << (!state_it->second.plan.empty() ? "yes" : "no") << "\n";
                    prompt << "subworkers_launched: " << (state_it->second.subworkers_launched ? "yes" : "no") << "\n";
                    prompt << "worker_review_round: " << state_it->second.review_round << "\n";
                }
            }
            prompt << "recent_transcript:\n";
            prompt << (transcript.empty() ? "<no transcript yet>" : transcript) << "\n\n";
        }
        return prompt.str();
    }

    std::string peer_id = peerLeaderId(supervisor_id);
    const TreeAgent* peer_agent = findTreeAgent(wf_->tree_agents, peer_id);
    const AgentProcessSnapshot peer_snap =
        peer_id.empty() ? AgentProcessSnapshot{} : agentProcessSnapshot(peer_id);
    std::string peer_transcript = tailExcerpt(rawAgentTranscript(peer_id), 2000);
    std::string peer_status = peer_agent ? peer_agent->status : "unknown";
    std::string peer_attention = buildAgentAttentionSummary(peer_id);
    if (peer_snap.awaiting_response) {
        peer_status += " (active)";
    }

    prompt
        << "Review the latest result below and decide whether it is acceptable as-is or needs concrete rework.\n"
        << strictSupervisionRulesLocal() << "\n"
        << "Return exactly one line in one of these formats:\n"
        << "LEADER_NOTE | <short corrective note for " << promptIdentityForAgent(peer_id) << ">\n"
        << "or CONTINUE\n"
        << "Return only the requested line. No extra prose.\n\n"
        << buildOriginalTaskBlock(*wf_) << "\n\n"
        << "Peer leader state:\n"
        << "=== " << promptIdentityForAgent(peer_id) << " ===\n"
        << "status: " << peer_status << "\n"
        << "status_reason: " << agentVisibleStatusReason(peer_id) << "\n";
    appendManagedTerminalPromptBlock(
        prompt,
        peer_id,
        [&](const std::string& agent_id) {
            return terminalControlSnapshotForAgent(agent_id);
        },
        last_terminal_control_action_by_agent_);
    prompt
        << "attention: " << peer_attention << "\n"
        << "recent_transcript:\n"
        << (peer_transcript.empty() ? "<no transcript yet>" : peer_transcript) << "\n";
    return prompt.str();
}

std::size_t ConsoleShell::agentTranscriptSize(const std::string& agent_id) const {
    return requestAgentTranscript(agent_id).size();
}

bool ConsoleShell::interruptActiveAgentRun(const std::string& agent_id, const std::string& reason) {
    if (!host_) return false;
    runtime::Session* session = host_->findLatestSessionByPrefix(agent_id);
    if (!session) return false;
    return session->interruptActiveRun(reason).ok();
}

double ConsoleShell::agentCpuUsagePercent(const std::string& agent_id) const {
    if (!host_) return 0.0;
    runtime::Session* session = host_->findLatestSessionByPrefix(agent_id);
    return session ? session->sampleCpuUsagePercent() : 0.0;
}

std::string ConsoleShell::agentCurrentModel(const std::string& agent_id) const {
    auto it = agent_overrides_.find(agent_id);
    if (it != agent_overrides_.end() && !it->second.model.empty()) {
        return it->second.model;
    }
    return default_profile_.model;
}

void ConsoleShell::setAgentModelOverride(const std::string& agent_id, const std::string& model) {
    const LaunchProfile resolved = resolvedProfileForAgent(agent_id);
    const LaunchPreset target_preset =
        inferredPresetForModelOverridePortable(model, resolved.preset);

    LaunchProfile profile = resolved;
    profile.use_default = false;
    profile.follow_default_launcher = target_preset == default_profile_.preset;
    profile.preset = target_preset;
    profile.interactive_backend = defaultSessionBackendForPresetPortable(target_preset);
    profile.model = model;
    if (target_preset != resolved.preset) {
        profile.command.clear();
        profile.args.clear();
        profile.reasoning_effort = defaultReasoningEffortForPresetPortable(target_preset);
    }
    agent_overrides_[agent_id] = normalizeLaunchProfileDefaultsPortable(std::move(profile));
}

void ConsoleShell::setAgentReasoningEffortOverride(const std::string& agent_id,
                                                   const std::string& effort) {
    LaunchProfile profile = resolvedProfileForAgent(agent_id);
    profile.use_default = false;
    profile.reasoning_effort = effort;
    agent_overrides_[agent_id] = normalizeLaunchProfileDefaultsPortable(std::move(profile));
}

} // namespace team_app
