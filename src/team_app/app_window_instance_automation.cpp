#include "app_window.h"

#include "app_window_instance_automation_internal.h"
#include "launch_profile_utils.h"
#include "platform_utils.h"
#include "resources.h"
#include "team_workflow_controller.h"
#include "team_workflow_state.h"

#include <windows.h>

#include <filesystem>
#include <string>

#include <nlohmann/json.hpp>

using namespace team_app;

namespace {

using json = nlohmann::json;
using team_app::trimCopy;
using team_app::toLowerCopy;
using team_app::instance_automation::ActiveTeamAppInstance;
using team_app::instance_automation::effectiveInstanceId;
using team_app::instance_automation::ensureSelfInstanceInList;
using team_app::instance_automation::jsonStringField;
using team_app::instance_automation::launchTeamAppInstanceProcess;
using team_app::instance_automation::readActiveTeamAppInstances;
using team_app::instance_automation::resolveSelfInstanceIdForResponse;
using team_app::instance_automation::resolveTargetInstance;
using team_app::instance_automation::sendAutomationCommandToInstance;

struct ParsedAutomationInvokeAction {
    std::string key;
    json params = json::object();
};

bool parseAutomationInvokeAction(const std::string& action,
                                 ParsedAutomationInvokeAction& parsed,
                                 std::string& error) {
    const std::string raw = trimCopy(action);
    if (raw.empty()) {
        error = "missing action";
        return false;
    }

    parsed.params = json::object();
    const auto separator = raw.find(':');
    if (separator == std::string::npos) {
        parsed.key = toLowerCopy(raw);
        return true;
    }

    parsed.key = toLowerCopy(trimCopy(raw.substr(0, separator)));
    std::string payload_text = trimCopy(raw.substr(separator + 1));
    if (payload_text.empty()) {
        return true;
    }

    if (!payload_text.empty() && payload_text.front() == '{') {
        try {
            parsed.params = json::parse(payload_text);
            if (!parsed.params.is_object()) {
                error = "action payload must be a JSON object";
                return false;
            }
            return true;
        } catch (const std::exception& ex) {
            error = std::string("invalid action payload: ") + ex.what();
            return false;
        }
    }

    parsed.params["value"] = payload_text;
    return true;
}

bool hasTargetSelector(const nlohmann::json& request) {
    return request.contains("instance_id") || request.contains("target_instance_id") ||
           request.contains("session_id") || request.contains("target_session_id") ||
           request.contains("pid") || request.contains("target_pid") ||
           request.contains("target") || request.contains("index");
}

} // namespace

bool AppWindow::automationInvoke(const std::string& action, std::string& error) {
    ParsedAutomationInvokeAction parsed;
    if (!parseAutomationInvokeAction(action, parsed, error)) {
        return false;
    }

    const std::string& key = parsed.key;
    const json& payload = parsed.params;
    WORD id = 0;
    if (key == "agent_use_default") id = IDM_AGENT_USE_DEFAULT;
    else if (key == "agent_override_current") id = IDM_AGENT_OVERRIDE_CURRENT;
    else if (key == "agent_force_claude_code") id = IDM_AGENT_FORCE_CLAUDE_CODE;
    else if (key == "agent_force_codex") id = IDM_AGENT_FORCE_CODEX;
    else if (key == "agent_force_claude") id = IDM_AGENT_FORCE_CLAUDE;
    else if (key == "launch_instance" || key == "open_instance" || key == "new_instance") {
        json request = payload;
        if (!request.contains("cmd")) {
            request["cmd"] = "launch_instance";
        }
        json response_payload = json::object();
        std::string error_code;
        std::string error_message;
        if (!launchInstanceForAutomation(request,
                                         response_payload,
                                         error_code,
                                         error_message)) {
            error = error_message.empty() ? "launch_instance failed" : error_message;
            return false;
        }
        return true;
    }
    else if (key == "close_instance") {
        json request = payload;
        if (!request.contains("cmd")) {
            request["cmd"] = "close_instance";
        }
        json response_payload = json::object();
        std::string error_code;
        std::string error_message;
        if (!closeInstanceForAutomation(request,
                                        response_payload,
                                        error_code,
                                        error_message)) {
            error = error_message.empty() ? "close_instance failed" : error_message;
            return false;
        }
        return true;
    }
    else if (key == "submit_initial_prompt" || key == "submit_prompt") {
        json request = payload;
        if (!request.contains("cmd")) {
            request["cmd"] = "submit_initial_prompt";
        }
        if (!hasTargetSelector(request)) {
            request["target"] = "self";
        }
        json response_payload = json::object();
        std::string error_code;
        std::string error_message;
        if (!submitInitialPromptForAutomation(request,
                                              response_payload,
                                              error_code,
                                              error_message)) {
            error = error_message.empty() ? "submit_initial_prompt failed" : error_message;
            return false;
        }
        return true;
    }
    else if (key == "submit_follow_up" || key == "follow_up") {
        json request = payload;
        if (!request.contains("cmd")) {
            request["cmd"] = "submit_follow_up";
        }
        if (!request.contains("target_agent_id") && payload.contains("agent_id")) {
            request["target_agent_id"] = payload["agent_id"];
        }
        if (!hasTargetSelector(request)) {
            request["target"] = "self";
        }
        json response_payload = json::object();
        std::string error_code;
        std::string error_message;
        if (!submitFollowUpForAutomation(request,
                                         response_payload,
                                         error_code,
                                         error_message)) {
            error = error_message.empty() ? "submit_follow_up failed" : error_message;
            return false;
        }
        return true;
    }
    else if (key == "tree_select_agent" || key == "select_tree_agent") {
        std::string agent_id = jsonStringField(payload, {"agent_id", "id", "value"});
        return automationSelectTreeAgent(agent_id, error);
    }
    else if (key == "restore_session_targeted" || key == "restore_instance" ||
             key == "restore_session_to_instance") {
        json request = payload;
        if (!request.contains("cmd")) {
            request["cmd"] = "restore_session";
        }
        if (!request.contains("launch_if_missing")) {
            request["launch_if_missing"] =
                payload.value("launch_new_instance", false) ||
                payload.value("new_instance", false);
        }
        json response_payload = json::object();
        std::string error_code;
        std::string error_message;
        if (!restoreSessionForAutomation(request,
                                         response_payload,
                                         error_code,
                                         error_message)) {
            error = error_message.empty() ? "restore_session failed" : error_message;
            return false;
        }
        return true;
    }
    else if (key == "close_app") {
        PostMessageW(hwnd_, WM_CLOSE, 0, 0);
        return true;
    }
    else if (key == "rebuild_all_instances" || key == "rebuild_all") {
        scheduleRebuildAllInstances();
        return true;
    }
    else if (key == "self_rebuild" || key == "rebuild") {
        scheduleSelfRebuild();
        return true;
    }
    else if (key == "force_oversight" || key == "trigger_oversight") {
        ctrl_.runOversight(true);
        return true;
    }
    else if (key == "health_check" || key == "trigger_health_check") {
        monitorConnectivityAndResume();
        recoverCompletedOperationalWorkersFromArtifacts();
        ctrl_.recoverStalledAgents();
        ctrl_.runStateConsistencyAudit(StateAuditTrigger::Periodic);
        return true;
    }
    else if (key == "flush_snapshot") {
        persistRestorableSessionState(false);
        return true;
    }
    else if (key == "resume_pending_agents" || key == "resume_paused_agents") {
        requestResumePendingAgentPrompts("System", false);
        return true;
    }
    else if (key == "interrupt_selected_agent" || key == "interrupt_current_agent" ||
             key == "interrupt_agent") {
        if (trimCopy(selected_agent_id_).empty()) {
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
    else if (key == "restore_latest_session") {
        if (console_wrapper_mode_) {
            const unsigned long long started = currentTickMs();
            if (!console_runtime_connected_ ||
                console_runtime_cmd_path_.empty() ||
                console_runtime_resp_path_.empty()) {
                error = "console runtime is not connected";
                return false;
            }
            ActiveTeamAppInstance instance;
            instance.pid = console_runtime_pid_;
            instance.instance_id = console_runtime_instance_id_;
            instance.session_id = console_runtime_session_id_;
            instance.cmd_path = console_runtime_cmd_path_;
            instance.resp_path = console_runtime_resp_path_;
            instance.events_path = console_runtime_events_path_;
            nlohmann::json response;
            std::string command_error;
            auto note_proxy_elapsed = [&]() {
                const unsigned long long elapsed = currentTickMs() - started;
                appendRunLogEvent(
                    "ui_timing",
                    "section=restore_index_refresh | ms=" +
                        std::to_string(elapsed) +
                        " | wrapper proxy");
                if (elapsed < 5000ULL) {
                    suppress_next_automation_poll_stall_ = true;
                }
            };
            if (!sendAutomationCommandToInstance(
                    instance,
                    nlohmann::json{{"cmd", "ui_invoke"}, {"action", "restore_latest_session"}},
                    15000,
                    response,
                    command_error)) {
                note_proxy_elapsed();
                error = command_error.empty() ? "restore latest session failed" : command_error;
                return false;
            }
            note_proxy_elapsed();
            if (response.value("status", std::string{}) != "ok") {
                error = response.value("msg", std::string("no recent sessions"));
                return false;
            }
            console_force_ui_apply_ = true;
            return true;
        }
        else {
            refreshRecentRestoreEntries();
        }
        if (wf_->recent_restore_entries.empty()) {
            error = "no recent sessions";
            return false;
        }
        return restoreSessionFromPath(wf_->recent_restore_entries.front().state_path, false);
    }

    if (!id) {
        error = "unknown action";
        return false;
    }
    onCommand(id, 0);
    return true;
}

bool AppWindow::closeInstanceForAutomation(const nlohmann::json& request,
                                           nlohmann::json& response_payload,
                                           std::string& error_code,
                                           std::string& error_message) {
    response_payload = nlohmann::json::object();
    error_code.clear();
    error_message.clear();

    std::vector<ActiveTeamAppInstance> instances = readActiveTeamAppInstances();
    const unsigned int self_pid = currentProcessIdPortable();
    ensureSelfInstanceInList(
        instances, self_pid, {}, wf_->session_id, automation_cmd_path_, automation_resp_path_);
    const std::string self_instance_id =
        resolveSelfInstanceIdForResponse(instances, self_pid, wf_->session_id);

    std::string resolve_error;
    auto target = resolveTargetInstance(instances, self_pid, request, resolve_error);
    if (!target) {
        error_code = "invalid_request";
        error_message = resolve_error.empty() ? "target instance not found" : resolve_error;
        return false;
    }

    const bool force = request.value("force", false);
    if (target->pid == self_pid) {
        PostMessageW(hwnd_, WM_CLOSE, 0, 0);
        appendRunLogEvent("instance_close_requested", "pid=self");
        response_payload = nlohmann::json{
            {"pid", self_pid},
            {"instance_id", self_instance_id},
            {"session_id", wf_->session_id},
            {"requested_force", force},
            {"queued_close", true},
        };
        return true;
    }

    nlohmann::json response;
    std::string command_error;
    if (!sendAutomationCommandToInstance(*target,
                                         nlohmann::json{{"cmd", "ui_invoke"},
                                                        {"action", "close_app"}},
                                         8000,
                                         response,
                                         command_error)) {
        error_code = "command_failed";
        error_message = command_error.empty() ? "close command failed" : command_error;
        return false;
    }
    if (response.value("status", std::string{}) != "ok") {
        error_code =
            response.value("error", nlohmann::json::object()).value("code", "close_failed");
        error_message = response.value(
            "msg",
            response.value("error", nlohmann::json::object())
                .value("message", std::string("close command failed")));
        return false;
    }

    appendRunLogEvent("instance_close_requested",
                      "pid=" + std::to_string(target->pid));
    response_payload = nlohmann::json{
        {"pid", target->pid},
        {"instance_id", effectiveInstanceId(*target)},
        {"session_id", target->session_id},
        {"requested_force", force},
        {"queued_close", true},
    };
    return true;
}

bool AppWindow::submitInitialPromptForAutomation(const nlohmann::json& request,
                                                 nlohmann::json& response_payload,
                                                 std::string& error_code,
                                                 std::string& error_message) {
    response_payload = nlohmann::json::object();
    error_code.clear();
    error_message.clear();

    const std::string prompt =
        jsonStringField(request, {"prompt", "task", "text", "value"});
    if (trimCopy(prompt).empty()) {
        error_code = "invalid_request";
        error_message = "missing prompt";
        return false;
    }

    if (!hasTargetSelector(request)) {
        error_code = "invalid_request";
        error_message = "missing target instance selector";
        return false;
    }

    std::vector<ActiveTeamAppInstance> instances = readActiveTeamAppInstances();
    const unsigned int self_pid = currentProcessIdPortable();
    ensureSelfInstanceInList(
        instances, self_pid, {}, wf_->session_id, automation_cmd_path_, automation_resp_path_);

    std::string resolve_error;
    auto target = resolveTargetInstance(instances, self_pid, request, resolve_error);
    if (!target) {
        error_code = "invalid_request";
        error_message = resolve_error.empty() ? "target instance not found" : resolve_error;
        return false;
    }

    if (target->pid == self_pid) {
        queueTeamCreation(prompt);
    } else {
        nlohmann::json response;
        std::string command_error;
        if (!sendAutomationCommandToInstance(*target,
                                             nlohmann::json{{"cmd", "create_team"},
                                                            {"task", prompt}},
                                             10000,
                                             response,
                                             command_error)) {
            error_code = "command_failed";
            error_message =
                command_error.empty() ? "create_team command failed" : command_error;
            return false;
        }
        if (response.value("status", std::string{}) != "ok") {
            error_code =
                response.value("error", nlohmann::json::object())
                    .value("code", "dispatch_failed");
            error_message = response.value(
                "msg",
                response.value("error", nlohmann::json::object())
                    .value("message", std::string("create_team failed")));
            return false;
        }
    }

    appendRunLogEvent(
        "initial_prompt_dispatched",
        "target_pid=" + std::to_string(target->pid) +
            " | chars=" + std::to_string(prompt.size()));

    response_payload = nlohmann::json{
        {"instance_id", effectiveInstanceId(*target)},
        {"session_id", target->session_id},
        {"pid", target->pid},
        {"prompt_chars", prompt.size()},
        {"queued", true},
    };
    return true;
}

bool AppWindow::submitFollowUpForAutomation(const nlohmann::json& request,
                                            nlohmann::json& response_payload,
                                            std::string& error_code,
                                            std::string& error_message) {
    response_payload = nlohmann::json::object();
    error_code.clear();
    error_message.clear();

    const std::string prompt = jsonStringField(request, {"prompt", "text", "value"});
    if (trimCopy(prompt).empty()) {
        error_code = "invalid_request";
        error_message = "missing prompt";
        return false;
    }

    if (!hasTargetSelector(request)) {
        error_code = "invalid_request";
        error_message = "missing target instance selector";
        return false;
    }

    std::string agent_id = jsonStringField(
        request, {"target_agent_id", "agent_id", "target_agent", "agent"});

    std::vector<ActiveTeamAppInstance> instances = readActiveTeamAppInstances();
    const unsigned int self_pid = currentProcessIdPortable();
    ensureSelfInstanceInList(
        instances, self_pid, {}, wf_->session_id, automation_cmd_path_, automation_resp_path_);

    std::string resolve_error;
    auto target = resolveTargetInstance(instances, self_pid, request, resolve_error);
    if (!target) {
        error_code = "invalid_request";
        error_message = resolve_error.empty() ? "target instance not found" : resolve_error;
        return false;
    }

    if (target->pid == self_pid) {
        std::string resolved_agent = trimCopy(agent_id);
        if (resolved_agent.empty()) {
            resolved_agent = selectedTerminalAgentId();
        }
        if (resolved_agent.empty()) {
            resolved_agent = selectedAgentId();
        }
        if (resolved_agent.empty()) {
            error_code = "invalid_request";
            error_message = "no target agent selected for follow-up";
            return false;
        }
        sendTerminalForAutomation(resolved_agent, prompt);
        agent_id = resolved_agent;
    } else {
        nlohmann::json command{{"cmd", "submit_follow_up"},
                               {"prompt", prompt},
                               {"target", "self"}};
        if (!trimCopy(agent_id).empty()) {
            command["target_agent_id"] = agent_id;
        }
        nlohmann::json response;
        std::string command_error;
        if (!sendAutomationCommandToInstance(
                *target, command, 10000, response, command_error)) {
            error_code = "command_failed";
            error_message =
                command_error.empty() ? "submit_follow_up command failed" : command_error;
            return false;
        }
        if (response.value("status", std::string{}) != "ok") {
            error_code =
                response.value("error", nlohmann::json::object())
                    .value("code", "dispatch_failed");
            error_message = response.value(
                "msg",
                response.value("error", nlohmann::json::object())
                    .value("message", std::string("submit_follow_up failed")));
            return false;
        }
    }

    appendRunLogEvent(
        "follow_up_dispatched",
        "target_pid=" + std::to_string(target->pid) +
            " | chars=" + std::to_string(prompt.size()));

    response_payload = nlohmann::json{
        {"instance_id", effectiveInstanceId(*target)},
        {"session_id", target->session_id},
        {"pid", target->pid},
        {"prompt_chars", prompt.size()},
        {"queued", true},
    };
    if (!trimCopy(agent_id).empty()) {
        response_payload["target_agent_id"] = agent_id;
    }
    return true;
}

bool AppWindow::setStartupProfileForAutomation(const nlohmann::json& request,
                                               nlohmann::json& response_payload,
                                               std::string& error_code,
                                               std::string& error_message) {
    response_payload = nlohmann::json::object();
    if (console_wrapper_mode_) {
        nlohmann::json command = request;
        command["cmd"] = "set_startup_profile";
        nlohmann::json response;
        if (!sendCommandToConsoleRuntime(command, 5000, response, error_message)) {
            error_code = "command_failed";
            if (error_message.empty()) {
                error_message = "set_startup_profile failed";
            }
            return false;
        }
        if (response.value("status", std::string{}) != "ok") {
            error_code =
                response.value("error", nlohmann::json::object()).value("code", "command_failed");
            error_message = response.value(
                "msg",
                response.value("error", nlohmann::json::object())
                    .value("message", std::string("set_startup_profile failed")));
            return false;
        }
        response_payload = response;
        console_force_ui_apply_ = true;
        return true;
    }
    if (!applyStartupProfileForAutomation(request, error_code, error_message)) {
        return false;
    }

    const unsigned int self_pid = currentProcessIdPortable();
    std::vector<ActiveTeamAppInstance> instances = readActiveTeamAppInstances();
    ensureSelfInstanceInList(
        instances, self_pid, {}, wf_->session_id, automation_cmd_path_, automation_resp_path_);
    response_payload = nlohmann::json{
        {"instance_id", resolveSelfInstanceIdForResponse(instances, self_pid, wf_->session_id)},
        {"session_id", wf_->session_id},
        {"pid", self_pid},
        {"team_mode", team_app::teamRunModeWireValue(wf_->run_mode)},
        {"default_profile", serializeLaunchProfile(default_profile_)},
        {"fenrus_launcher_selection",
         fenrus_launcher_override_ ? launchPresetNamePortable(*fenrus_launcher_override_) : std::string("default")},
        {"fenrus_launcher_follows_shared_profile", fenrus_launcher_sync_with_shared_profile_},
    };
    return true;
}

json AppWindow::startupProfileSnapshotForAutomation() const {
    return json{
        {"team_mode", team_app::teamRunModeWireValue(wf_->run_mode)},
        {"default_profile", serializeLaunchProfile(default_profile_)},
        {"fenrus_launcher_selection",
         fenrus_launcher_override_ ? launchPresetNamePortable(*fenrus_launcher_override_) : std::string("default")},
        {"fenrus_launcher_follows_shared_profile", fenrus_launcher_sync_with_shared_profile_},
    };
}

bool AppWindow::restoreSessionForAutomation(const nlohmann::json& request,
                                            nlohmann::json& response_payload,
                                            std::string& error_code,
                                            std::string& error_message) {
    response_payload = nlohmann::json::object();
    error_code.clear();
    error_message.clear();

    const std::string restore_utf8 =
        jsonStringField(request, {"path", "restore_path", "value", "restore_session_id"});
    if (trimCopy(restore_utf8).empty()) {
        error_code = "invalid_request";
        error_message = "missing path or restore_session_id";
        return false;
    }
    const std::filesystem::path restore_path = std::filesystem::u8path(restore_utf8);
    const bool interactive_request = request.value("interactive_request", false);
    const bool launch_if_missing = request.value("launch_if_missing", false);

    const auto launch_new_instance = [&]() -> bool {
        unsigned int launched_pid = 0;
        std::string launch_error;
        if (!launchTeamAppInstanceProcess(teamAppConsoleBinaryPathPortable(),
                                          restore_path,
                                          {},
                                          {},
                                          {},
                                          &launched_pid,
                                          launch_error)) {
            error_code = "launch_failed";
            error_message = launch_error.empty() ? "failed to launch Team App instance"
                                                 : launch_error;
            return false;
        }
        appendRunLogEvent("restore_launch_requested",
                          "pid=" + std::to_string(launched_pid) +
                              " | path=" + restore_utf8);
        response_payload = nlohmann::json{
            {"path", restore_utf8},
            {"interactive_request", interactive_request},
            {"launched", true},
            {"pid", launched_pid},
        };
        return true;
    };

    if (!hasTargetSelector(request)) {
        if (!restoreSessionFromPath(restore_path, interactive_request)) {
            error_code = "restore_failed";
            error_message = "restore failed";
            return false;
        }
        response_payload = nlohmann::json{
            {"path", restore_utf8},
            {"interactive_request", interactive_request},
            {"instance_id", resolveSelfInstanceIdForResponse(
                                readActiveTeamAppInstances(),
                                currentProcessIdPortable(),
                                wf_->session_id)},
            {"session_id", wf_->session_id},
            {"pid", currentProcessIdPortable()},
        };
        return true;
    }

    std::vector<ActiveTeamAppInstance> instances = readActiveTeamAppInstances();
    const unsigned int self_pid = currentProcessIdPortable();
    ensureSelfInstanceInList(
        instances, self_pid, {}, wf_->session_id, automation_cmd_path_, automation_resp_path_);
    const std::string self_instance_id =
        resolveSelfInstanceIdForResponse(instances, self_pid, wf_->session_id);

    std::string resolve_error;
    auto target = resolveTargetInstance(instances, self_pid, request, resolve_error);
    if (!target) {
        if (launch_if_missing) {
            return launch_new_instance();
        }
        error_code = "invalid_request";
        error_message = resolve_error.empty() ? "target instance not found" : resolve_error;
        return false;
    }

    if (target->pid == self_pid) {
        if (!restoreSessionFromPath(restore_path, interactive_request)) {
            error_code = "restore_failed";
            error_message = "restore failed";
            return false;
        }
        response_payload = nlohmann::json{
            {"path", restore_utf8},
            {"interactive_request", interactive_request},
            {"instance_id", self_instance_id},
            {"session_id", wf_->session_id},
            {"pid", self_pid},
        };
        return true;
    }

    nlohmann::json response;
    std::string command_error;
    if (!sendAutomationCommandToInstance(*target,
                                         nlohmann::json{
                                             {"cmd", "restore_session"},
                                             {"path", restore_utf8},
                                             {"interactive_request", interactive_request},
                                         },
                                         15000,
                                         response,
                                         command_error)) {
        error_code = "command_failed";
        error_message =
            command_error.empty() ? "restore command failed" : command_error;
        return false;
    }
    if (response.value("status", std::string{}) != "ok") {
        error_code =
            response.value("error", nlohmann::json::object()).value("code", "restore_failed");
        error_message = response.value(
            "msg",
            response.value("error", nlohmann::json::object())
                .value("message", std::string("restore command failed")));
        return false;
    }

    appendRunLogEvent("restore_dispatched",
                      "target_pid=" + std::to_string(target->pid) +
                          " | path=" + restore_utf8);
    response_payload = nlohmann::json{
        {"path", restore_utf8},
        {"interactive_request", interactive_request},
        {"instance_id", effectiveInstanceId(*target)},
        {"session_id", target->session_id},
        {"pid", target->pid},
    };
    return true;
}
