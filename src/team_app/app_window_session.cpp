#include "app_window.h"

#include "agent_process.h"
#include "environment_service.h"
#include "launch_profile_utils.h"
#include "platform_utils.h"
#include "team_workflow_state.h"

#include <algorithm>
#include <cctype>
#include <optional>
#include <string>
#include <string_view>
#include <utility>

#include <nlohmann/json.hpp>

using namespace team_app;

namespace {

using team_app::findTreeAgent;
using team_app::trimCopy;

bool isExecPresetLocal(LaunchPreset preset) {
    return preset == LaunchPreset::ClaudeCode || preset == LaunchPreset::Codex;
}

bool launchProfileNeedsFreshSessionLocal(const LaunchProfile& current, const LaunchProfile& desired) {
    if (!team_app::launchProfileSharesLauncherIdentityPortable(current, desired)) {
        return true;
    }
    if (current.interactive_backend == SessionBackend::StreamJson) {
        return current.model != desired.model ||
            current.reasoning_effort != desired.reasoning_effort ||
            current.dangerous_mode != desired.dangerous_mode;
    }
    return false;
}

bool usesInteractiveAgentSessionLocal(const LaunchProfile& profile) {
    if (profile.interactive_backend == SessionBackend::StreamJson && isExecPresetLocal(profile.preset)) {
        return true;
    }
    return profile.interactive_backend == SessionBackend::ConPty &&
           (isExecPresetLocal(profile.preset) || profile.preset == LaunchPreset::CustomLegacy);
}

std::string flattenPromptLocal(const std::string& prompt) {
    std::string flat;
    flat.reserve(prompt.size());
    bool last_space = false;
    for (char ch : prompt) {
        if (ch == '\r' || ch == '\n' || ch == '\t') {
            if (!last_space) {
                flat += " | ";
                last_space = true;
            }
            continue;
        }
        if (std::isspace(static_cast<unsigned char>(ch))) {
            if (!last_space) {
                flat.push_back(' ');
                last_space = true;
            }
            continue;
        }
        flat.push_back(ch);
        last_space = false;
    }
    return trimCopy(flat);
}

std::string wrapPromptForMarkersLocal(const std::string& prompt, const std::string& tag) {
    if (tag.empty()) {
        return flattenPromptLocal(prompt);
    }
    const std::string begin = "<<" + tag + ":BEGIN>>";
    const std::string end = "<<" + tag + ":END>>";
    return "Wizard Team App protocol: start your answer with " + begin +
        " and end your answer with " + end +
        ". Do not use those tokens anywhere else. " + flattenPromptLocal(prompt);
}

std::string jsonStringValueOrLocal(const nlohmann::json& payload,
                                   const char* key,
                                   std::string fallback = {}) {
    if (!payload.is_object() || !key) {
        return fallback;
    }
    auto it = payload.find(key);
    if (it == payload.end() || it->is_null()) {
        return fallback;
    }
    if (it->is_string()) {
        return it->get<std::string>();
    }
    return fallback;
}

std::wstring displayNameForAgentIdLocal(std::string_view agent_id) {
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
            return L"Worker " + utf8ToWidePortable(std::string(agent_id.substr(worker_num_pos)));
        }
        std::wstring worker_num = utf8ToWidePortable(std::string(agent_id.substr(
            worker_num_pos,
            subworker_pos - worker_num_pos)));
        std::wstring subworker_num = utf8ToWidePortable(std::string(agent_id.substr(
            subworker_pos + std::string_view("-subworker-").size())));
        return L"Subworker " + worker_num + L"." + subworker_num;
    }
    return utf8ToWidePortable(std::string(agent_id));
}

} // namespace

std::string AppWindow::ensureAgentSession(const std::string& id, const std::wstring& label,
                                          const std::string& role, const std::string& cwd) {
    LaunchProfile profile = profileForAgent(id);
    if (!usesInteractiveAgentSessionLocal(profile)) {
        return {};
    }
    if (isExecPresetLocal(profile.preset) && !ensureCodexEnvironment(profile, cwd)) {
        return {};
    }

    if (auto* current = latestProcessForAgent(id)) {
        if (!current->isDone()) {
            if (launchProfileNeedsFreshSessionLocal(current->launch_profile, profile) &&
                !current->awaitingResponse()) {
                current->kill();
                {
                    std::lock_guard lock(current->outputMutex);
                    current->status = AgentStatus::Done;
                    current->completionHandled = true;
                }
            } else {
                current->applyLaunchProfile(profile);
                return current->id;
            }
        }
    }

    std::string spawn_id = latestProcessForAgent(id) ? nextTag(id + "-session") : id;
    std::string process_id = spawnRuntimeSession(spawn_id, role, label, profile, "", cwd);
    if (process_id.empty()) {
        if (AgentProcess* failed = latestProcessForAgent(id)) {
            std::string detail = failed->startupFailureDetail();
            if (detail.empty()) {
                if (std::optional<FailedRun> failed_run = failed->failedRun();
                    failed_run && !failed_run->detail.empty()) {
                    detail = failed_run->detail;
                }
            }
            if (!detail.empty()) {
                runtime_dispatch_failure_details_[id] = std::move(detail);
            }
        }
        return {};
    }
    runtime_dispatch_failure_details_.erase(id);
    AgentProcess* proc = runtimeSessionByProcessId(process_id);
    if (proc && proc->status != AgentStatus::Error && proc->isInteractive()) {
        ++wf_->token_metrics.interactive_sessions;
    }
    return process_id;
}

bool AppWindow::dispatchPromptToRuntime(const std::string& agent_id,
                                        const std::string& prompt,
                                        const std::string& tag,
                                        const std::string& role,
                                        const std::string& cwd,
                                        bool fresh_context,
                                        bool prioritize) {
    const TreeAgent* agent = findTreeAgent(wf_->tree_agents, agent_id);
    std::wstring label = agent ? agent->label : displayNameForAgentIdLocal(agent_id);
    LaunchProfile profile = profileForAgent(agent_id);
    runtime_dispatch_failure_details_.erase(agent_id);

    if (usesInteractiveAgentSessionLocal(profile)) {
        std::string process_id = ensureAgentSession(agent_id, label, role, cwd);
        if (process_id.empty()) {
            return false;
        }
        bool resume_context = !fresh_context;
        if (!queueRuntimePrompt(process_id, prompt, tag, resume_context, prioritize)) {
            if (AgentProcess* proc = runtimeSessionByProcessId(process_id)) {
                std::string detail = proc->startupFailureDetail();
                if (detail.empty()) {
                    if (std::optional<FailedRun> failed = proc->failedRun();
                        failed && !failed->detail.empty()) {
                        detail = failed->detail;
                    }
                }
                if (!detail.empty()) {
                    runtime_dispatch_failure_details_[agent_id] = std::move(detail);
                }
            }
            return false;
        }
        runtime_dispatch_failure_details_.erase(agent_id);
    } else {
        std::string proc_id = agent_id + "-" + tag;
        wf_->legacy_prompt_tags[proc_id] = tag;
        wf_->legacy_prompt_agents[proc_id] = agent_id;
        wf_->legacy_prompt_bodies[proc_id] = prompt;
        spawnRuntimeSession(proc_id, role, label, profile, wrapPromptForMarkersLocal(prompt, tag), cwd);
    }
    return true;
}

bool AppWindow::ensureCodexEnvironment(const LaunchProfile& profile, const std::string& cwd) {
    if (!environment_service_) {
        return false;
    }
    const auto result = environment_service_->ensureCodexEnvironment(
        *wf_,
        default_profile_,
        profile,
        cwd,
        cliPresetLabel(),
        headless_prompts_,
        automation_trust_decision_,
        wf_->target_project_path);
    if (result.restart_project_scan_now) {
        startProjectScan("trust approved");
    }
    return result.ok;
}

bool AppWindow::ensureCodexMcpServer() {
    return environment_service_ &&
           environment_service_->ensureCodexMcpServer(*wf_, default_profile_, wf_->target_project_path);
}

bool AppWindow::ensureProjectTrust(const std::string& cwd) {
    if (console_wrapper_mode_ && console_runtime_connected_) {
        nlohmann::json response;
        std::string error;
        nlohmann::json command = {
            {"cmd", "request_project_trust"},
            {"cwd", cwd},
        };
        if (automation_trust_decision_.has_value()) {
            command = {
                {"cmd", "answer_trust_prompt"},
                {"approved", automation_trust_decision_.value()},
            };
        }
        if (sendCommandToConsoleRuntime(
                command,
                5000,
                response,
                error) &&
            response.value("status", std::string{}) == "ok") {
            automation_trust_decision_.reset();
            wf_->trust_status = jsonStringValueOrLocal(response, "trust_status");
            wf_->pending_trust_project = jsonStringValueOrLocal(response, "pending_trust_project");
            if (!wf_->pending_agent_resumes.empty()) {
                resumePendingAgentPrompts(L"Trust", true);
            }
            // Trust may have flipped to "trusted" on the child side without
            // any pending_agent_resumes mirrored back to the GUI's wf_.
            // Tell the child to drain its own paused-agent queue so Erasmus
            // actually re-dispatches after a console-routed approval.
            if (wf_->trust_status == "trusted") {
                nlohmann::json resume_response;
                std::string resume_error;
                (void)sendCommandToConsoleRuntime(
                    nlohmann::json{
                        {"cmd", "ui_invoke"},
                        {"action", "resume_pending_agents"},
                    },
                    5000,
                    resume_response,
                    resume_error);
            }
            return true;
        }
    }
    if (!environment_service_) {
        return false;
    }
    const auto outcome = environment_service_->ensureProjectTrust(
        *wf_,
        cwd,
        cliPresetLabel(),
        headless_prompts_ || automation_trust_decision_.has_value(),
        automation_trust_decision_,
        wf_->target_project_path);
    if (outcome.restart_project_scan_now) {
        startProjectScan("trust approved");
    }
    if (outcome.ok && !wf_->pending_agent_resumes.empty()) {
        resumePendingAgentPrompts(L"Trust", true);
    }
    return outcome.ok;
}
