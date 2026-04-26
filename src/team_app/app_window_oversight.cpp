// Oversight prompt construction for AppWindow's WorkflowDelegate bridge.

#include "app_window.h"

#include "team_app_core_terminal.h"
#include "team_prompt_builder.h"
#include "team_types.h"
#include "team_workflow_controller.h"

#include <cstdlib>
#include <sstream>
#include <string>
#include <vector>

using namespace team_app;

namespace {

std::string strictSupervisionRules() {
    return
        "This is a supervision-only turn. Do not do the work yourself. Do not edit files, do not run builds/tests, "
        "and do not write code in this turn. Use only the transcripts and the smallest necessary read-only checks. "
        "Return only the requested directive lines. No headings, bullets, code fences, or extra narrative.";
}

unsigned long long envUnsignedLongLongOrDefault(const char* name, unsigned long long fallback) {
    const char* raw = std::getenv(name);
    if (!raw || !*raw) {
        return fallback;
    }
    try {
        return std::stoull(raw);
    } catch (...) {
        return fallback;
    }
}

}  // namespace

std::string AppWindow::buildOversightPromptFor(const std::string& supervisor_id) const {
    std::vector<std::string> children = superviseeIds(supervisor_id);
    std::ostringstream prompt;
    prompt
        << "You are " << promptIdentityForAgent(supervisor_id) << " supervising a live Wizard Team App run.\n"
        << "Current phase: " << currentPhaseLabel() << ".\n"
        << strictSupervisionRules() << "\n";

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
                auto* peer_proc = peer_id.empty() ? nullptr : latestProcessForAgent(peer_id);
                std::string peer_transcript = tailExcerpt(buildAgentTranscript(peer_id), 2000);
                std::string peer_status = peer_agent ? peer_agent->status : "unknown";
                std::string peer_attention = buildAgentAttentionSummary(peer_id);
                if (peer_proc && peer_proc->awaitingResponse()) {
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
                prompt << "status_reason: " << buildAgentStatusReason(peer_id) << "\n";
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
            auto* proc = latestProcessForAgent(child_id);
            unsigned long long run_ms = proc ? proc->runDurationMs() : 0;
            unsigned long long idle_ms = proc ? proc->idleDurationMs() : 0;
            bool done = wf_->worker_finished.contains(child_id) && wf_->worker_finished.at(child_id);
            const TreeAgent* child = findTreeAgent(wf_->tree_agents, child_id);
            std::string transcript = tailExcerpt(buildAgentTranscript(child_id), 2000);

            prompt << "=== " << child_id << " ===\n";
            prompt << "status: " << (done ? "done" : (child ? child->status : (proc && proc->awaitingResponse() ? "running" : "idle"))) << "\n";
            prompt << "status_reason: " << buildAgentStatusReason(child_id) << "\n";
            appendManagedTerminalPromptBlock(
                prompt,
                child_id,
                [&](const std::string& agent_id) {
                    return terminalControlSnapshotForAgent(agent_id);
                },
                last_terminal_control_action_by_agent_);
            if (run_ms > 0) {
                prompt << "run_seconds: " << (run_ms / 1000) << "\n";
            }
            if (idle_ms > 0) {
                prompt << "idle_seconds: " << (idle_ms / 1000) << "\n";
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
    auto* peer_proc = peer_id.empty() ? nullptr : latestProcessForAgent(peer_id);
    std::string peer_transcript = tailExcerpt(buildAgentTranscript(peer_id), 2000);
    std::string peer_status = peer_agent ? peer_agent->status : "unknown";
    std::string peer_attention = buildAgentAttentionSummary(peer_id);
    if (peer_proc && peer_proc->awaitingResponse()) {
        peer_status += " (active)";
    }

    prompt
        << "Focus on the other leader's current work and decide whether they need a non-blocking corrective note.\n"
        << strictSupervisionRules() << "\n"
        << "Output exactly one line in one of these formats:\n"
        << "LEADER_NOTE | <short corrective note for " << promptIdentityForAgent(peer_id) << ">\n"
        << "LEADER_NOTE | NONE\n\n"
        << "Do not tell the other leader to stop; give a concise adjustment they can incorporate on their next step.\n\n"
        << buildOriginalTaskBlock(*wf_) << "\n\n"
        << "Peer leader state:\n"
        << "=== " << promptIdentityForAgent(peer_id) << " ===\n"
        << "status: " << peer_status << "\n"
        << "status_reason: " << buildAgentStatusReason(peer_id) << "\n";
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

void AppWindow::maybeRequestEranaCommentary(const std::string& stage_tag,
                                            const std::string& subject_label,
                                            const std::string& plan_text,
                                            const std::string& extra_context) {
    if (!wf_->erana_enabled) return;
    if (trimCopy(plan_text).empty()) {
        return;
    }
    const TreeAgent* EranaAgent = findTreeAgent(wf_->tree_agents, kEranaId);
    if (!EranaAgent) {
        return;
    }
    if (auto* proc = latestProcessForAgent(kEranaId); proc && proc->awaitingResponse()) {
        return;
    }

    std::ostringstream prompt;
    prompt
        << "You are Erana, a good witch in Wizard Team App.\n"
        << "You are an optional advisory overseer only. Do not block the work, do not ask the team to stop, and do not issue hard directives.\n"
        << "Comment on the planning or review stage below with concise optional suggestions the team may adopt or ignore.\n"
        << "Keep the answer short: at most three bullets, or one short paragraph if the plan is already sound.\n"
        << "Focus on code quality, optimization, verification quality, or safer implementation details.\n"
        << "If Gemini is unavailable, say so plainly in one line.\n\n"
        << buildOriginalTaskBlock(*wf_) << "\n\n"
        << "Stage label:\n" << subject_label << "\n\n"
        << "Stage artifact text:\n" << plan_text;
    if (!trimCopy(extra_context).empty()) {
        prompt << "\n\nSupporting context:\n" << extra_context;
    }
    ctrl_.routePromptToAgent(kEranaId, prompt.str(), false, "Erana-comment-" + stage_tag);
}

bool AppWindow::maybeRunEranaAdvisoryPass() {
    if (!wf_->erana_enabled) return false;
    if (wf_->run_mode != TeamRunMode::Full || wf_->phase != Phase::Execution) {
        return false;
    }
    const TreeAgent* EranaAgent = findTreeAgent(wf_->tree_agents, kEranaId);
    if (!EranaAgent) {
        return false;
    }
    if (auto* proc = latestProcessForAgent(kEranaId); proc && proc->awaitingResponse()) {
        return false;
    }

    unsigned long long now_tick = static_cast<unsigned long long>(GetTickCount64());
    const unsigned long long interval_ms =
        envUnsignedLongLongOrDefault("WIZARD_TEAM_APP_ERANA_PERIODIC_MS", 600000ULL);
    if (wf_->last_erana_periodic_comment_tick != 0 &&
        now_tick > wf_->last_erana_periodic_comment_tick &&
        now_tick - wf_->last_erana_periodic_comment_tick < interval_ms) {
        return false;
    }

    for (int worker_index = 1; worker_index <= kWorkerCount; ++worker_index) {
        std::string worker_id = "worker-" + std::to_string(worker_index);
        for (int subworker_index = 1; subworker_index <= 3; ++subworker_index) {
            std::string subworker_id = worker_id + "-subworker-" + std::to_string(subworker_index);
            if (wf_->worker_finished[subworker_id]) {
                continue;
            }
            std::string transcript = tailExcerpt(buildAgentTranscript(subworker_id), 1600);
            if (trimCopy(transcript).empty()) {
                continue;
            }
            auto plan_it = wf_->worker_subplan_states.find(worker_id);
            std::string assignment =
                plan_it == wf_->worker_subplan_states.end() ? std::string{} : extractSubworkerSection(plan_it->second.plan, subworker_index);
            maybeRequestEranaCommentary(
                "periodic-" + subworker_id,
                promptIdentityForAgent(subworker_id) + " active work",
                transcript,
                "This is a sparse periodic advisory glance at an active subworker. Offer only optional optimization, code-quality, or verification suggestions.\n\nAssigned slice:\n" + assignment);
            wf_->last_erana_periodic_comment_tick = now_tick;
            return true;
        }
    }
    return false;
}
