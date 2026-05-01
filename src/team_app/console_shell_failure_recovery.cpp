// Mechanical slice from console_shell.cpp — agent failure / stall recovery.
// Cohesive group of WorkflowDelegate methods that operate on the active
// runtime::Session for an agent: read failed-run state, clear it, abort or
// nudge stalled runs, and acknowledge termination. Lifted as-is so the
// console_shell.cpp TU shrinks; semantics unchanged.

#include "console_shell.h"

#include "runtime_api.h"
#include "team_types_helpers.h"  // team_app::trimCopy
#include "team_workflow_controller.h"

#include <mutex>
#include <string>

namespace team_app {

WorkflowDelegate::AgentFailedRunSnapshot
ConsoleShell::agentFailedRunSnapshot(const std::string& agent_id) const {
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

} // namespace team_app
