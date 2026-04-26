#include "app_window.h"

#include "agent_process.h"
#include "platform_utils.h"
#include "resources.h"
#include "team_workflow_state.h"

#include <algorithm>
#include <optional>
#include <string>
#include <string_view>

using namespace team_app;

namespace {

using team_app::isEranaId;
using team_app::isLeaderId;
using team_app::startsWith;
using team_app::tailExcerpt;
using team_app::trimCopy;

constexpr int kNetworkFailureConfirmationCount = 2;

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

bool applyNetworkProbeResultLocal(bool previous_online, bool raw_online, int& failure_count) {
    if (raw_online) {
        failure_count = 0;
        return true;
    }

    failure_count = std::min(kNetworkFailureConfirmationCount, failure_count + 1);
    if (!previous_online) {
        return false;
    }
    return failure_count < kNetworkFailureConfirmationCount;
}

bool looksLikeRecoverableCodexExecArgvBugLocal(std::string_view detail) {
    return team_app::shouldAutoRetryRecoverableCliExecFailure(detail);
}

std::optional<std::string> extractTaggedTextLocal(const std::string& text, const std::string& tag) {
    const std::string begin = "<<" + tag + ":BEGIN>>";
    const std::string end = "<<" + tag + ":END>>";
    size_t begin_pos = text.find(begin);
    if (begin_pos == std::string::npos) {
        return std::nullopt;
    }
    begin_pos += begin.size();
    size_t end_pos = text.find(end, begin_pos);
    if (end_pos == std::string::npos) {
        return std::nullopt;
    }
    return trimCopy(text.substr(begin_pos, end_pos - begin_pos));
}

bool isNonBlockingLeaderSupervisionTagLocal(const std::string& agent_id, const std::string& tag) {
    if (!isLeaderId(agent_id)) {
        return false;
    }
    return startsWith(tag, "leader-note-") || startsWith(tag, "oversight-");
}

} // namespace

void AppWindow::handleAgentTermination(const std::string& process_id) {
    AgentProcess* proc = runtimeSessionByProcessId(process_id);
    if (!proc) {
        return;
    }

    const std::string base_id = resolveAgentIdForProcess(proc->id);
    if (proc->usesExecTransport()) {
        std::optional<FailedRun> failed = proc->failedRun();
        if (proc->usesExecTransport()) {
            proc->finalizeFinishedRun();
        }
        // User follow-ups dispatch during Complete, so CLI errors must still
        // surface instead of being swallowed after the main run is complete.
        if (proc->status == AgentStatus::Error) {
            std::wstring label = proc->label.empty() ? displayNameForAgentIdLocal(base_id) : proc->label;
            bool online_now = applyNetworkProbeResultLocal(
                wf_->network_available,
                probeNetworkAvailability(),
                wf_->network_probe_failures);
            unsigned long long now_tick = static_cast<unsigned long long>(GetTickCount64());
            wf_->network_available = online_now;
            if (failed && !failed->prompt.empty() && !failed->tag.empty()) {
                if (isNonBlockingLeaderSupervisionTagLocal(base_id, failed->tag)) {
                    proc->clearFailedRun();
                    updateAgentStatus(base_id, leaderBaselineStatus(base_id));
                    if (startsWith(failed->tag, "leader-note-")) {
                        markSupervisorDirty("erasmus");
                        markSupervisorDirty("fenrus");
                    } else {
                        markSupervisorDirty(base_id);
                    }
                    addChatLine(
                        L"System",
                        label +
                            L" supervision turn was interrupted, but it was non-blocking. Team App will rerun leader supervision automatically if it is still needed.",
                        kDimText);
                    return;
                }
                const bool provider_capacity = team_app::looksLikeProviderCapacityFailure(failed->detail);
                bool automatic_retry =
                    !provider_capacity &&
                    (!trimCopy(failed->detail).empty() ||
                     failed->likely_transient ||
                     !online_now ||
                     looksLikeRecoverableCodexExecArgvBugLocal(failed->detail));
                PendingResume pending{
                    .prompt = failed->prompt,
                    .tag = failed->tag,
                    .detail = failed->detail,
                    .wait_for_network = !online_now,
                    .automatic_retry = automatic_retry,
                    .resume_attempts = 0,
                    .queued_tick = now_tick,
                    .next_retry_tick =
                        (automatic_retry && online_now) ? (now_tick + automaticResumeRetryDelayMs(0)) : 0,
                };
                autoFailoverPendingResumeToCodex(base_id, pending, now_tick);
                wf_->pending_agent_resumes[base_id] = pending;
                proc->clearFailedRun();
                std::wstring msg = label + L" paused after a CLI exec failure";
                if (pending.automatic_retry && pending.wait_for_network) {
                    msg += L". The app will retry automatically when network connectivity returns. Leaders will also see the pause during supervision, or you can type 'go on' in Chat or any terminal input.";
                } else if (pending.automatic_retry) {
                    msg += L". The app will retry automatically shortly. Leaders will also see the pause during supervision, or you can type 'go on' in Chat or any terminal input.";
                } else {
                    msg += L". Type 'go on' in Chat or any terminal input to retry this step, or let a leader redirect the work.";
                }
                updateAgentStatus(base_id, "paused");
                markRelevantSupervisorsDirty(base_id);
                addChatLine(L"System", msg, kErrorColor);
            } else {
                addChatLine(L"System", label + L" session failed.", kErrorColor);
                updateAgentStatus(base_id, "error");
            }
        }
        return;
    }

    if (proc->backend == SessionBackend::ConPty && isEranaId(base_id)) {
        std::optional<FailedRun> failed = proc->failedRun();
        if (failed && !trimCopy(failed->detail).empty()) {
            std::string detail = tailExcerpt(trimCopy(failed->detail), 220);
            addChatLine(L"Erana",
                L"Gemini unavailable: " + toWide(detail),
                kDimText,
                true);
            proc->clearFailedRun();
        } else if (proc->status == AgentStatus::Error) {
            addChatLine(L"Erana",
                L"Gemini unavailable: the Gemini CLI session exited unexpectedly.",
                kDimText,
                true);
        }
        updateAgentStatus(base_id, "waiting");
        return;
    }

    if (proc->backend == SessionBackend::LegacyPipe) {
        auto tag_it = wf_->legacy_prompt_tags.find(proc->id);
        if (tag_it != wf_->legacy_prompt_tags.end()) {
            std::string legacy_proc_id = proc->id;
            std::string tag = tag_it->second;
            std::string agent_id_for_proc;
            auto agent_it = wf_->legacy_prompt_agents.find(proc->id);
            if (agent_it != wf_->legacy_prompt_agents.end()) {
                agent_id_for_proc = agent_it->second;
            }
            std::string output;
            {
                std::lock_guard lock(proc->outputMutex);
                output = proc->outputBuffer;
            }

            bool has_tags = output.find("<<" + tag + ":BEGIN>>") != std::string::npos &&
                            output.find("<<" + tag + ":END>>") != std::string::npos;
            if (proc->status == AgentStatus::Error && !has_tags) {
                std::wstring label = proc->label.empty()
                    ? displayNameForAgentIdLocal(base_id) : proc->label;
                std::string detail = tailExcerpt(trimCopy(output), 300);
                addChatLine(L"System",
                    label + L" legacy pipe process failed (exit " +
                    std::to_wstring(proc->exitCode) + L")." +
                    (detail.empty() ? L"" : L" Output: " + toWide(detail)),
                    kErrorColor);

                if (!agent_id_for_proc.empty()) {
                    unsigned long long now_tick = static_cast<unsigned long long>(GetTickCount64());
                    PendingResume pending{
                        .prompt = wf_->legacy_prompt_bodies[proc->id],
                        .tag = tag,
                        .detail = detail,
                        .wait_for_network = !wf_->network_available,
                        .automatic_retry = false,
                        .resume_attempts = 0,
                        .queued_tick = now_tick,
                        .next_retry_tick = 0,
                    };
                    wf_->pending_agent_resumes[agent_id_for_proc] = pending;
                    updateAgentStatus(agent_id_for_proc, "paused");
                    markRelevantSupervisorsDirty(agent_id_for_proc);
                }
                wf_->legacy_prompt_tags.erase(legacy_proc_id);
                wf_->legacy_prompt_agents.erase(legacy_proc_id);
                wf_->legacy_prompt_bodies.erase(legacy_proc_id);
                return;
            }

            std::string response = output;
            if (auto tagged = extractTaggedTextLocal(output, tag)) {
                response = *tagged;
            }
            handleCompletedPrompt(legacy_proc_id, CompletedPrompt{ tag, response });
            wf_->legacy_prompt_tags.erase(legacy_proc_id);
            wf_->legacy_prompt_agents.erase(legacy_proc_id);
            wf_->legacy_prompt_bodies.erase(legacy_proc_id);
            return;
        }
    }

    if (proc->backend == SessionBackend::ConPty && proc->status == AgentStatus::Error) {
        std::wstring label = proc->label.empty() ? displayNameForAgentIdLocal(base_id) : proc->label;
        if (std::optional<FailedRun> failed = proc->failedRun();
            failed && !failed->prompt.empty() && !failed->tag.empty()) {
            if (isNonBlockingLeaderSupervisionTagLocal(base_id, failed->tag)) {
                proc->clearFailedRun();
                updateAgentStatus(base_id, leaderBaselineStatus(base_id));
                if (startsWith(failed->tag, "leader-note-")) {
                    markSupervisorDirty("erasmus");
                    markSupervisorDirty("fenrus");
                } else {
                    markSupervisorDirty(base_id);
                }
                addChatLine(
                    L"System",
                    label +
                        L" supervision turn was interrupted, but it was non-blocking. Team App will rerun leader supervision automatically if it is still needed.",
                    kDimText);
                return;
            }
            if (!failed->detail.empty()) {
                runtime_dispatch_failure_details_[base_id] = failed->detail;
            }
            preserveCodexPromptForRetry(base_id, label, failed->prompt, failed->tag);
            proc->clearFailedRun();
            markRelevantSupervisorsDirty(base_id);
        } else {
            addChatLine(L"System", label + L" terminal session exited unexpectedly.", kErrorColor);
            updateAgentStatus(base_id, "error");
        }
    }
}
