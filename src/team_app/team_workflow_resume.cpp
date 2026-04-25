#include "team_workflow_controller.h"

#include "team_workflow_delegate.h"
#include "team_types.h"

#include <string_view>
#include <utility>
#include <vector>

namespace team_app {
namespace {

bool looksLikeRecoverableCodexExecArgvBug(std::string_view detail) {
    return shouldAutoRetryRecoverableCliExecFailure(detail);
}

bool isNonBlockingLeaderSupervisionTag(const std::string& agent_id, const std::string& tag) {
    if (!isLeaderId(agent_id)) {
        return false;
    }
    return startsWith(tag, "oversight-") || startsWith(tag, "leader-note-");
}

} // namespace

bool TeamWorkflowController::restoreMissingPendingResumeState() {
    if (!delegate_) {
        return false;
    }
    unsigned long long now_tick = delegate_->currentTickMs();
    bool changed = false;

    auto queue_pending = [&](const std::string& agent_id,
                             const std::string& prompt,
                             const std::string& tag,
                             const std::string& detail,
                             bool automatic_retry) {
        if (agent_id.empty() || prompt.empty() || tag.empty() || hasPendingResume(agent_id) ||
            completionReviewReachedLimit(agent_id)) {
            return;
        }

        PendingResume pending{
            .prompt = prompt,
            .tag = tag,
            .detail = detail,
            .wait_for_network = automatic_retry && !s_.network_available,
            .automatic_retry = automatic_retry,
            .resume_attempts = 0,
            .queued_tick = now_tick,
            .next_retry_tick = (automatic_retry && s_.network_available)
                ? (now_tick + automaticResumeRetryDelayMs(0))
                : 0,
        };
        s_.pending_agent_resumes[agent_id] = std::move(pending);
        updateAgentStatus(agent_id, "paused");
        delegate_->onStateAuditIssue(
            "Reconstructed Missing Pending Resume",
            "Recovered a missing pending-resume record for `" + agent_id + "`.\n\n"
            "Detail: " + detail + "\n"
            "Tag: `" + tag + "`");
        changed = true;
    };

    for (const auto& agent_id : delegate_->activeExecAgentIds()) {
        if (agent_id.empty() || hasPendingResume(agent_id)) {
            continue;
        }
        if (completionReviewReachedLimit(agent_id)) {
            delegate_->clearAgentFailedRun(agent_id);
            continue;
        }

        auto failed = delegate_->agentFailedRunSnapshot(agent_id);
        if (failed.present) {
            if (isNonBlockingLeaderSupervisionTag(agent_id, failed.tag)) {
                delegate_->clearAgentFailedRun(agent_id);
                updateAgentStatus(agent_id, leaderBaselineStatus(agent_id));
                markSupervisorDirty(agent_id);
                continue;
            }
            queue_pending(
                agent_id,
                failed.prompt,
                failed.tag,
                failed.detail,
                !looksLikeProviderCapacityFailure(failed.detail) &&
                    (!trimCopy(failed.detail).empty() ||
                     failed.likely_transient ||
                     looksLikeRecoverableCodexExecArgvBug(failed.detail)));
            delegate_->clearAgentFailedRun(agent_id);
            continue;
        }
    }

    for (const auto& [proc_id, tag] : s_.legacy_prompt_tags) {
        auto agent_it = s_.legacy_prompt_agents.find(proc_id);
        auto prompt_it = s_.legacy_prompt_bodies.find(proc_id);
        if (agent_it == s_.legacy_prompt_agents.end() || prompt_it == s_.legacy_prompt_bodies.end()) {
            continue;
        }
        const std::string& agent_id = agent_it->second;
        if (agent_id.empty() || tag.empty() || hasPendingResume(agent_id)) {
            continue;
        }
        if (completionReviewReachedLimit(agent_id)) {
            continue;
        }
        if (!delegate_->legacyProcessNeedsRecovery(proc_id, agent_id)) {
            continue;
        }
        std::string detail = delegate_->getAgentLatestError(agent_id);
        if (detail.empty()) {
            detail = "This legacy turn was interrupted when Team App closed. Continue to rerun this step.";
        }
        queue_pending(
            agent_id,
            prompt_it->second,
            tag,
            detail,
            false);
    }

    return changed;
}

bool TeamWorkflowController::clearNonBlockingLeaderPendingResumes() {
    if (!delegate_) {
        return false;
    }

    std::vector<std::pair<std::string, std::string>> cleared;
    for (const auto& [agent_id, pending] : s_.pending_agent_resumes) {
        if (!isNonBlockingLeaderSupervisionTag(agent_id, pending.tag)) {
            continue;
        }
        cleared.push_back({agent_id, pending.tag});
    }

    if (cleared.empty()) {
        return false;
    }

    for (const auto& [agent_id, tag] : cleared) {
        s_.pending_agent_resumes.erase(agent_id);
        delegate_->clearAgentFailedRun(agent_id);
        updateAgentStatus(agent_id, leaderBaselineStatus(agent_id));
        if (startsWith(tag, "leader-note-")) {
            markSupervisorDirty("erasmus");
            markSupervisorDirty("fenrus");
        } else {
            markSupervisorDirty(agent_id);
        }
        delegate_->onStateAuditIssue(
            "Cleared Non-Blocking Leader Resume",
            "Removed the saved paused resume for `" + agent_id +
                "` because `" + tag +
                "` is a low-priority leader supervision turn, not blocking execution.");
    }
    return true;
}

} // namespace team_app
