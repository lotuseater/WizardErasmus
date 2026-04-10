#include "automation_controller.h"

#include <windows.h>

#include <chrono>
#include <cstdio>
#include <cstdlib>
#include <fstream>
#include <set>

#include "team_types.h"

using json = nlohmann::json;

namespace team_app {

namespace {

constexpr wchar_t kRestoreStateFileName[] = L"session_restore.json";

std::filesystem::path defaultRunArtifactRoot() {
    if (const char* env = std::getenv("WIZARD_TEAM_APP_RUN_ARTIFACT_ROOT")) {
        std::string value = trimCopy(std::string(env));
        if (!value.empty()) {
            return std::filesystem::u8path(value);
        }
    }
    if (const char* env = std::getenv("LOCALAPPDATA")) {
        std::string value = trimCopy(std::string(env));
        if (!value.empty()) {
            return std::filesystem::u8path(value) / "wizard_team_app" / "runs";
        }
    }
    std::error_code ec;
    return std::filesystem::temp_directory_path(ec) / "wizard_team_app" / "runs";
}

void appendFile(const std::filesystem::path& path, const std::string& line) {
    if (path.empty()) {
        return;
    }
    std::ofstream out(path, std::ios::binary | std::ios::app);
    if (!out) {
        return;
    }
    out << line << '\n';
}

std::string sanitizeFilePart(std::string value) {
    for (char& ch : value) {
        if (!(std::isalnum(static_cast<unsigned char>(ch)) != 0) &&
            ch != '-' && ch != '_' && ch != '.') {
            ch = '_';
        }
    }
    value = trimCopy(std::move(value));
    return value.empty() ? std::string("run") : value;
}

std::string timestampForFilename() {
    SYSTEMTIME st{};
    GetLocalTime(&st);
    char buffer[64];
    std::snprintf(buffer,
                  sizeof(buffer),
                  "%04u%02u%02u_%02u%02u%02u",
                  static_cast<unsigned>(st.wYear),
                  static_cast<unsigned>(st.wMonth),
                  static_cast<unsigned>(st.wDay),
                  static_cast<unsigned>(st.wHour),
                  static_cast<unsigned>(st.wMinute),
                  static_cast<unsigned>(st.wSecond));
    return buffer;
}

std::filesystem::path beaconPath() {
    std::error_code ec;
    return std::filesystem::temp_directory_path(ec) / "wizard_team_app" / "active_instances.json";
}

} // namespace

void AutomationController::init(State state,
                                TeamWorkflowState& wf,
                                uintptr_t hwnd_value) const {
    if (const char* env = std::getenv("WIZARD_TEAM_APP_AUTOMATION_PREFIX")) {
        std::string value = trimCopy(std::string(env));
        if (!value.empty()) {
            state.automation_prefix = value;
        }
    }
    if (const char* env = std::getenv("WIZARD_TEAM_APP_KEEP_AUTOMATION_ARTIFACTS")) {
        state.keep_automation_artifacts = std::string_view(env) == "1";
    }
    wf.session_id = state.automation_prefix + "_" +
                    std::to_string(static_cast<unsigned int>(GetCurrentProcessId())) + "_" +
                    timestampForFilename();
    pruneStaleArtifactDirectories();

    if (const char* env = std::getenv("WIZARD_TEAM_APP_TEMP_DIR")) {
        std::string value = trimCopy(std::string(env));
        if (!value.empty()) {
            state.artifact_dir = std::filesystem::u8path(value);
        }
    }
    if (state.artifact_dir.empty()) {
        if (const char* env = std::getenv("WIZARD_TEAM_APP_ARTIFACT_DIR")) {
            std::string value = trimCopy(std::string(env));
            if (!value.empty()) {
                state.artifact_dir = std::filesystem::u8path(value);
            }
        }
    }
    if (const char* env = std::getenv("WIZARD_TEAM_APP_RUN_ARTIFACT_DIR")) {
        std::string value = trimCopy(std::string(env));
        if (!value.empty()) {
            state.run_artifact_dir = std::filesystem::u8path(value);
        }
    }
    if (state.artifact_dir.empty()) {
        std::error_code ec;
        state.artifact_dir = std::filesystem::temp_directory_path(ec) /
                             "wizard_team_app" /
                             "transient" /
                             std::filesystem::u8path(wf.session_id);
    }
    if (state.run_artifact_dir.empty()) {
        state.run_artifact_dir = defaultRunArtifactRoot() / std::filesystem::u8path(wf.session_id);
    }
    std::error_code ec;
    std::filesystem::create_directories(state.artifact_dir, ec);
    std::filesystem::create_directories(state.run_artifact_dir, ec);
    _putenv_s("WIZARD_TEAM_APP_TEMP_DIR", state.artifact_dir.string().c_str());
    _putenv_s("WIZARD_TEAM_APP_RUN_ARTIFACT_DIR", state.run_artifact_dir.string().c_str());
    state.restore_state_path = state.run_artifact_dir / kRestoreStateFileName;
    state.automation_cmd_path = state.artifact_dir / (state.automation_prefix + "_cmd.json");
    state.automation_resp_path = state.artifact_dir / (state.automation_prefix + "_resp.jsonl");
    state.automation_events_path = state.artifact_dir / (state.automation_prefix + "_events.jsonl");
    initRunLog(state, wf);

    {
        FILE* f = _wfopen(state.automation_events_path.c_str(), L"w");
        if (f) {
            fclose(f);
        }
    }
    {
        FILE* f = _wfopen(state.automation_resp_path.c_str(), L"w");
        if (f) {
            fclose(f);
        }
    }
    appendFile(state.automation_events_path,
               json{{"ts", delegate_.currentTickMs()},
                    {"type", "session_start"},
                    {"pid", static_cast<unsigned int>(GetCurrentProcessId())},
                    {"automation_prefix", state.automation_prefix},
                    {"run_log_path", state.run_log_path.u8string()}}
                   .dump());
    appendRunLogEvent(state, wf, "session_start");
    writeBeaconFile(state, wf, hwnd_value);
    delegate_.refreshRecentRestoreEntries();
}

void AutomationController::initRunLog(State state, const TeamWorkflowState& wf) const {
    std::string base = "team_app_run_" + timestampForFilename() + "_pid" +
                       std::to_string(static_cast<unsigned int>(GetCurrentProcessId())) + "_" +
                       sanitizeFilePart(state.automation_prefix) + ".jsonl";
    state.run_log_path = state.run_artifact_dir / base;
    FILE* f = _wfopen(state.run_log_path.c_str(), L"w");
    if (f) {
        fclose(f);
    }
    appendRunLogEvent(state, wf, "run_start");
}

void AutomationController::appendRunLogEvent(State state,
                                             const TeamWorkflowState& wf,
                                             const std::string& event,
                                             const std::string& detail) const {
    if (state.run_log_path.empty()) {
        return;
    }
    json payload{{"ts", delegate_.currentTickMs()},
                 {"event", event},
                 {"pid", static_cast<unsigned int>(GetCurrentProcessId())},
                 {"automation_prefix", state.automation_prefix},
                 {"phase", delegate_.currentPhaseLabel()},
                 {"shutdown_reason", wf.shutdown_reason},
                 {"session_title", wf.session_title}};
    if (!detail.empty()) {
        payload["detail"] = detail;
    }
    appendFile(state.run_log_path, payload.dump());
}

void AutomationController::cleanupArtifacts(State state, const TeamWorkflowState& wf) const {
    const bool keep_for_debug =
        state.keep_automation_artifacts || wf.had_agent_errors ||
        !wf.pending_agent_resumes.empty() ||
        (wf.phase != Phase::Idle && wf.phase != Phase::Complete) ||
        (wf.shutdown_reason != "wm_close" && wf.shutdown_reason != "destroy");
    if (keep_for_debug) {
        return;
    }

    std::error_code ec;
    if (!state.artifact_dir.empty()) {
        std::filesystem::remove_all(state.artifact_dir, ec);
    }
    if (!state.run_artifact_dir.empty() &&
        std::filesystem::is_directory(state.run_artifact_dir, ec)) {
        std::error_code empty_ec;
        if (std::filesystem::is_empty(state.run_artifact_dir, empty_ec)) {
            std::filesystem::remove(state.run_artifact_dir, empty_ec);
        }
    }
}

void AutomationController::pruneStaleArtifactDirectories() const {
    const auto prune_children = [](const std::filesystem::path& root, bool remove_closed_sessions) {
        if (root.empty()) {
            return;
        }
        std::error_code ec;
        if (!std::filesystem::exists(root, ec) || !std::filesystem::is_directory(root, ec)) {
            return;
        }
        const auto now = std::filesystem::file_time_type::clock::now();
        constexpr auto kMaxAge = std::chrono::hours(24);

        for (const auto& entry : std::filesystem::directory_iterator(root, ec)) {
            if (ec || !entry.is_directory(ec)) {
                continue;
            }
            std::error_code child_ec;
            if (std::filesystem::is_empty(entry.path(), child_ec)) {
                std::filesystem::remove(entry.path(), child_ec);
                continue;
            }
            if (!remove_closed_sessions) {
                continue;
            }

            const auto last_write = entry.last_write_time(child_ec);
            if (child_ec) {
                continue;
            }
            if (now - last_write < kMaxAge) {
                continue;
            }

            const std::string dirname = entry.path().filename().string();
            DWORD dir_pid = 0;
            if (auto first_underscore = dirname.find('_', 1);
                first_underscore != std::string::npos) {
                if (auto second_underscore =
                        dirname.find('_', first_underscore + 1);
                    second_underscore != std::string::npos) {
                    const std::string pid_str = dirname.substr(first_underscore + 1,
                                                               second_underscore -
                                                                   first_underscore - 1);
                    try {
                        dir_pid = static_cast<DWORD>(std::stoul(pid_str));
                    } catch (...) {
                    }
                }
            }

            bool process_alive = false;
            if (dir_pid > 0) {
                HANDLE h_process = OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, FALSE, dir_pid);
                if (h_process) {
                    DWORD exit_code = 0;
                    process_alive =
                        GetExitCodeProcess(h_process, &exit_code) && exit_code == STILL_ACTIVE;
                    CloseHandle(h_process);
                }
            }
            if (!process_alive) {
                std::filesystem::remove_all(entry.path(), child_ec);
            }
        }
    };

    prune_children(defaultRunArtifactRoot(), false);
    std::error_code temp_ec;
    const std::filesystem::path transient_root =
        std::filesystem::temp_directory_path(temp_ec) / "wizard_team_app" / "transient";
    prune_children(transient_root, true);
}

void AutomationController::poll(State state, TeamWorkflowState& wf) const {
    std::ifstream input(state.automation_cmd_path, std::ios::binary);
    if (!input) {
        return;
    }

    const std::string data((std::istreambuf_iterator<char>(input)),
                           std::istreambuf_iterator<char>());
    input.close();
    if (data.empty()) {
        return;
    }

    json cmd;
    try {
        cmd = json::parse(data);
    } catch (...) {
        return;
    }

    const long long seq = cmd.value("seq", -1LL);
    if (seq <= state.auto_last_seq) {
        return;
    }
    state.auto_last_seq = seq;

    json resp;
    resp["seq"] = seq;
    resp["ts"] = delegate_.currentTickMs();

    try {
        const std::string name = cmd.value("cmd", "");
        if (name == "snapshot") {
            resp.update(json::parse(delegate_.buildSnapshotJson()));
        } else if (name == "inspect") {
            const bool include_chat = cmd.value("include_chat", true);
            const bool include_summary = cmd.value("include_summary", true);
            const bool include_terminals = cmd.value("include_terminals", true);
            resp["status"] = "ok";
            resp["snapshot"] = json::parse(delegate_.buildSnapshotJson());
            if (include_chat) {
                resp["chat"] = delegate_.buildChatSnapshot();
            }
            if (include_summary) {
                resp["summary_text"] = delegate_.summaryTextUtf8();
            }
            if (include_terminals) {
                resp["terminals_by_agent"] = delegate_.buildTerminalSnapshots();
            }
        } else if (name == "create_team") {
            delegate_.queueTeamCreation(cmd.value("task", ""));
            resp["status"] = "ok";
            resp["queued"] = true;
        } else if (name == "get_chat") {
            resp["status"] = "ok";
            resp["lines"] = delegate_.buildChatSnapshot();
        } else if (name == "select_agent") {
            delegate_.selectAgentForAutomation(cmd.value("agent_id", ""),
                                               cmd.value("switch_to_terminal", true));
            resp["status"] = "ok";
            resp["selected_agent"] = delegate_.selectedAgentId();
            resp["selected_terminal_id"] = delegate_.selectedTerminalAgentId();
        } else if (name == "send_terminal") {
            const std::string agent_id =
                cmd.value("agent_id", delegate_.selectedTerminalAgentId());
            const std::string text = cmd.value("text", "");
            if (!agent_id.empty() && !text.empty()) {
                delegate_.sendTerminalForAutomation(agent_id, text);
            }
            resp["status"] = "ok";
        } else if (name == "ui_set_text") {
            std::string error;
            resp["status"] =
                delegate_.setControlTextForAutomation(cmd.value("control", ""),
                                                      delegate_.toWideText(cmd.value("text", "")),
                                                      error)
                    ? "ok"
                    : "error";
            if (!error.empty()) {
                resp["msg"] = error;
            }
        } else if (name == "ui_click") {
            std::string error;
            resp["status"] =
                delegate_.clickControlForAutomation(cmd.value("control", ""), error) ? "ok"
                                                                                     : "error";
            if (!error.empty()) {
                resp["msg"] = error;
            }
        } else if (name == "ui_send_key") {
            std::string error;
            resp["status"] =
                delegate_.sendKeyForAutomation(cmd.value("control", ""),
                                               cmd.value("key", ""),
                                               cmd.value("shift", false),
                                               cmd.value("ctrl", false),
                                               cmd.value("alt", false),
                                               error)
                    ? "ok"
                    : "error";
            if (!error.empty()) {
                resp["msg"] = error;
            }
        } else if (name == "ui_select_combo") {
            std::string error;
            resp["status"] =
                delegate_.selectComboForAutomation(cmd.value("control", ""),
                                                   cmd.value("index", -1),
                                                   error)
                    ? "ok"
                    : "error";
            if (!error.empty()) {
                resp["msg"] = error;
            }
        } else if (name == "ui_set_check") {
            std::string error;
            resp["status"] =
                delegate_.setCheckForAutomation(cmd.value("control", ""),
                                                cmd.value("checked", false),
                                                error)
                    ? "ok"
                    : "error";
            if (!error.empty()) {
                resp["msg"] = error;
            }
        } else if (name == "ui_select_tab") {
            std::string error;
            resp["status"] =
                delegate_.selectTabForAutomation(cmd.value("control", ""),
                                                 cmd.value("index", -1),
                                                 error)
                    ? "ok"
                    : "error";
            if (!error.empty()) {
                resp["msg"] = error;
            }
        } else if (name == "ui_invoke") {
            std::string error;
            resp["status"] =
                delegate_.invokeAutomationAction(cmd.value("action", ""), error) ? "ok"
                                                                                : "error";
            if (!error.empty()) {
                resp["msg"] = error;
            }
        } else if (name == "get_control_text") {
            std::string error;
            const std::string text =
                delegate_.controlTextForAutomation(cmd.value("control", ""), error);
            resp["status"] = error.empty() ? "ok" : "error";
            if (!error.empty()) {
                resp["msg"] = error;
            }
            resp["text"] = text;
        } else if (name == "get_terminal_text") {
            const std::string agent_id =
                cmd.value("agent_id", delegate_.selectedTerminalAgentId());
            std::string error;
            resp["status"] = "ok";
            resp["agent_id"] = agent_id;
            resp["text"] = delegate_.controlTextForAutomation("terminal_view", error);
            if (!agent_id.empty() && agent_id != delegate_.selectedTerminalAgentId()) {
                resp["text"] = delegate_.buildTerminalSnapshots().value(agent_id, "");
            }
        } else if (name == "set_headless_prompts") {
            state.headless_prompts = cmd.value("enabled", false);
            resp["status"] = "ok";
            resp["enabled"] = state.headless_prompts;
        } else if (name == "answer_trust_prompt") {
            state.automation_trust_decision = cmd.value("approved", false);
            if (state.automation_trust_decision.value_or(false) &&
                !wf.pending_trust_project.empty()) {
                (void)delegate_.ensureProjectTrust(wf.pending_trust_project);
            }
            resp["status"] = "ok";
            resp["trust_status"] = wf.trust_status;
            resp["pending_trust_project"] = wf.pending_trust_project;
        } else if (name == "request_project_trust") {
            resp["status"] =
                delegate_.ensureProjectTrust(cmd.value("cwd", ".")) ? "ok" : "blocked";
            resp["trust_status"] = wf.trust_status;
            resp["pending_trust_project"] = wf.pending_trust_project;
        } else if (name == "restore_session") {
            const std::filesystem::path path =
                std::filesystem::u8path(cmd.value("path", std::string{}));
            const bool ok = delegate_.restoreSessionFromPath(path, false);
            resp["status"] = ok ? "ok" : "error";
            if (!ok) {
                resp["msg"] = "restore failed";
            }
        } else if (name == "get_automation_paths") {
            resp["status"] = "ok";
            resp["cmd_path"] = state.automation_cmd_path.u8string();
            resp["resp_path"] = state.automation_resp_path.u8string();
            resp["events_path"] = state.automation_events_path.u8string();
            resp["artifact_dir"] = state.artifact_dir.u8string();
            resp["run_artifact_dir"] = state.run_artifact_dir.u8string();
            resp["beacon_path"] = beaconPath().u8string();
        } else {
            resp["status"] = "error";
            resp["msg"] = "unknown cmd";
        }
    } catch (const std::exception& ex) {
        resp["status"] = "error";
        resp["msg"] = ex.what();
    }

    appendFile(state.automation_resp_path, resp.dump());
}

void AutomationController::shutdown(State state, const TeamWorkflowState& wf) const {
    appendFile(state.automation_events_path,
               json{{"ts", delegate_.currentTickMs()},
                    {"type", "session_end"},
                    {"pid", static_cast<unsigned int>(GetCurrentProcessId())},
                    {"automation_prefix", state.automation_prefix},
                    {"shutdown_reason", wf.shutdown_reason},
                    {"run_log_path", state.run_log_path.u8string()}}
                   .dump());
    removeBeaconEntry();
}

void AutomationController::writeBeaconFile(State state,
                                           const TeamWorkflowState& wf,
                                           uintptr_t hwnd_value) const {
    std::error_code ec;
    const std::filesystem::path path = beaconPath();
    std::filesystem::create_directories(path.parent_path(), ec);

    json instances = json::array();
    {
        std::ifstream input(path, std::ios::binary);
        if (input) {
            const std::string data((std::istreambuf_iterator<char>(input)),
                                   std::istreambuf_iterator<char>());
            try {
                const json existing = json::parse(data);
                if (existing.is_array()) {
                    const DWORD my_pid = GetCurrentProcessId();
                    for (const auto& entry : existing) {
                        const DWORD pid = entry.value("pid", 0u);
                        if (pid == my_pid) {
                            continue;
                        }
                        HANDLE h_process =
                            OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, FALSE, pid);
                        if (h_process) {
                            DWORD exit_code = 0;
                            if (GetExitCodeProcess(h_process, &exit_code) &&
                                exit_code == STILL_ACTIVE) {
                                instances.push_back(entry);
                            }
                            CloseHandle(h_process);
                        }
                    }
                }
            } catch (...) {
            }
        }
    }

    instances.push_back(json{{"pid", static_cast<unsigned int>(GetCurrentProcessId())},
                             {"hwnd", static_cast<unsigned long long>(hwnd_value)},
                             {"session_id", wf.session_id},
                             {"artifact_dir", state.artifact_dir.u8string()},
                             {"cmd_path", state.automation_cmd_path.u8string()},
                             {"resp_path", state.automation_resp_path.u8string()},
                             {"events_path", state.automation_events_path.u8string()},
                             {"run_artifact_dir", state.run_artifact_dir.u8string()},
                             {"started_at", delegate_.currentTickMs()}});

    std::ofstream out(path, std::ios::binary | std::ios::trunc);
    if (out) {
        out << instances.dump(2);
    }
}

void AutomationController::removeBeaconEntry() const {
    std::error_code ec;
    const std::filesystem::path path = beaconPath();
    if (!std::filesystem::exists(path, ec)) {
        return;
    }

    std::ifstream input(path, std::ios::binary);
    if (!input) {
        return;
    }
    const std::string data((std::istreambuf_iterator<char>(input)),
                           std::istreambuf_iterator<char>());

    try {
        const json existing = json::parse(data);
        if (!existing.is_array()) {
            return;
        }
        json remaining = json::array();
        const DWORD my_pid = GetCurrentProcessId();
        for (const auto& entry : existing) {
            if (entry.value("pid", 0u) != my_pid) {
                remaining.push_back(entry);
            }
        }
        std::ofstream out(path, std::ios::binary | std::ios::trunc);
        if (out) {
            out << remaining.dump(2);
        }
    } catch (...) {
    }
}

} // namespace team_app
