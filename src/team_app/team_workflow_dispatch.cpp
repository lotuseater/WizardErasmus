// Phase E2: prompt-routing slice extracted from team_workflow_controller.cpp.
// Hosts routePromptToAgent — the entry point that ferries an outgoing prompt
// to the runtime delegate, applies retry/auto-failover policy, and updates
// agent visible-status as a side effect.

#include "team_workflow_controller.h"

#include "team_workflow_controller_internal.h"
#include "team_workflow_delegate.h"
#include "team_types.h"

#include <algorithm>
#include <string>

using namespace team_app;

bool TeamWorkflowController::routePromptToAgent(
    const std::string& agent_id, const std::string& prompt,
    bool add_chat_notice, const std::string& tag_prefix) {
    if (agent_id.empty() || trimCopy(prompt).empty() || !delegate_) {
        return false;
    }

    const TreeAgent* agent = findTreeAgent(s_.tree_agents, agent_id);
    std::string role = agent ? agent->role : "worker";
    std::string cwd = s_.target_project_path.empty() ? "." : s_.target_project_path;
    std::string tag = nextTag(tag_prefix.empty() ? agent_id : tag_prefix);
    bool fresh_context = usesFreshReviewContext(tag);
    bool prioritize = startsWith(tag, "manual-");

    ++s_.token_metrics.total_agent_calls;

    bool dispatched = delegate_->dispatchPromptToRuntime(
        agent_id, prompt, tag, role, cwd, fresh_context, prioritize);

    if (!dispatched) {
        if (isEranaId(agent_id)) {
            delegate_->onChatLine(ChatLineRole::Dim, kEranaId,
                "Gemini unavailable: failed to start or queue the advisory request.");
            updateAgentStatus(agent_id, "waiting");
        } else {
            // Build PendingResume for retry.
            bool is_review_critical = tag.find("-review-by-") != std::string::npos ||
                tag.find("-rework") != std::string::npos;
            unsigned long long now_tick = delegate_->currentTickMs();

            std::string cli = s_.cli_preset_label;
            std::string detail = trimCopy(delegate_->lastRuntimeDispatchFailureDetail(agent_id));
            if (s_.trust_status == "prompt_required") {
                detail = cli + " startup is blocked until project trust is approved.";
            } else if (s_.trust_status == "denied") {
                detail = cli + " startup is blocked because project trust was denied.";
            } else if (s_.trust_status == "write_failed") {
                detail = cli + " startup is blocked because Team App could not write the trusted project entry.";
            } else if (s_.mcp_status == "missing_codex" || s_.mcp_status == "missing_claude") {
                detail = cli + " CLI was not found on this system.";
            } else if (s_.mcp_status == "missing_bridge") {
                detail = cli + " startup could not complete because the MCP bridge was not found.";
            } else if (s_.mcp_status == "bridge_rebuild_failed") {
                detail = cli + " startup could not complete because Wizard bridge repair failed.";
            } else {
                if (detail.empty()) {
                    detail = cli + " startup could not complete.";
                }
            }
            const bool retry_allowed =
                shouldAutoRetryLauncherStartupFailure(s_.trust_status, s_.mcp_status, detail);
            const bool automatic_retry =
                retry_allowed &&
                !looksLikeProviderCapacityFailure(detail) &&
                (looksLikeRecoverableCliExecFailure(detail) || is_review_critical || retry_allowed);

            if (automatic_retry) {
                dispatched = delegate_->dispatchPromptToRuntime(
                    agent_id, prompt, tag, role, cwd, fresh_context, prioritize);
                if (dispatched) {
                    s_.pending_agent_resumes.erase(agent_id);
                    detail.clear();
                }
            }

            if (!dispatched) {
                PendingResume pending{
                    .prompt = prompt,
                    .tag = tag,
                    .detail = detail,
                    .wait_for_network = false,
                    .automatic_retry = automatic_retry,
                    .resume_attempts = 0,
                    .queued_tick = now_tick,
                    .next_retry_tick = automatic_retry ? (now_tick + automaticResumeRetryDelayMs(0)) : 0,
                };
                if (auto it = s_.pending_agent_resumes.find(agent_id); it != s_.pending_agent_resumes.end()) {
                    pending.resume_attempts = it->second.resume_attempts;
                    pending.queued_tick = it->second.queued_tick;
                }
                s_.pending_agent_resumes[agent_id] = std::move(pending);
                updateAgentStatus(agent_id, "paused");

                std::string label = agent ? toUtf8(agent->label) : displayNameForAgentIdUtf8(agent_id);
                delegate_->onChatLine(ChatLineRole::Error, "System",
                    label + " paused before " + cli + " could start. " + detail);
                return false;
            }
        }
    }

    s_.pending_agent_resumes.erase(agent_id);

    // Status updates based on agent type.
    if (isEranaId(agent_id)) {
        updateAgentStatus(agent_id, "commenting");
    } else if (isLeaderId(agent_id)) {
        // In Phase::Complete, leaderBaselineStatus returns "complete" — but the
        // CLI is actually running a follow-up prompt right now. Show "working"
        // so the user sees the agent is active. The tag is always user-driven
        // in this phase (manual-followup-*), and handleCompletedPrompt resets
        // back to "complete" via leaderBaselineStatus when the response lands.
        if (s_.phase == Phase::Complete) {
            updateAgentStatus(agent_id, "working");
        } else {
            updateAgentStatus(agent_id, leaderBaselineStatus(agent_id));
        }
    } else if (isPrimaryWorkerId(agent_id)) {
        auto state_it = s_.worker_subplan_states.find(agent_id);
        if (state_it != s_.worker_subplan_states.end()) {
            if (auto review_it = s_.completion_review_states.find(agent_id);
                review_it != s_.completion_review_states.end() &&
                (!review_it->second.primary_review_complete ||
                 (review_it->second.primary_review_complete &&
                  !review_it->second.primary_wants_revision &&
                  !review_it->second.secondary_reviewer.empty() &&
                  !review_it->second.secondary_review_complete))) {
                updateAgentStatus(agent_id, "awaiting_review");
            } else if (s_.worker_finished[agent_id]) {
                updateAgentStatus(agent_id, "done");
            } else if (state_it->second.synthesis_started) {
                updateAgentStatus(agent_id, "synthesizing");
            } else if (state_it->second.subworkers_launched) {
                updateAgentStatus(agent_id, "supervising");
            } else {
                updateAgentStatus(agent_id, "planning");
            }
        } else {
            updateAgentStatus(agent_id, "working");
        }
    } else {
        updateAgentStatus(agent_id, "working");
    }

    delegate_->onTerminalAgentRouted(agent_id);

    if (add_chat_notice) {
        std::string label = agent ? toUtf8(agent->label) : displayNameForAgentIdUtf8(agent_id);
        delegate_->onChatLine(ChatLineRole::Dim, "System", "Routed prompt to " + label + ".");
    }
    return true;
}

