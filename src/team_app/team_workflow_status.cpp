// Platform-neutral workflow controller — pure status/query helpers.

#include "team_workflow_controller.h"
#include "team_workflow_delegate.h"
#include "team_types.h"

#include <algorithm>

using namespace team_app;

namespace {

std::string activeCompletionReviewerForSubject(const TeamWorkflowState& state,
                                               const std::string& subject_id) {
    auto it = state.completion_review_states.find(subject_id);
    if (it == state.completion_review_states.end()) {
        return {};
    }
    const CompletionReviewState& review = it->second;
    if (!review.primary_review_complete) {
        return review.primary_reviewer;
    }
    if (!review.primary_wants_revision &&
        !review.secondary_reviewer.empty() &&
        !review.secondary_review_complete) {
        return review.secondary_reviewer;
    }
    return {};
}

std::string activeCompletionReviewTagForSubject(const TeamWorkflowState& state,
                                                const std::string& subject_id) {
    auto it = state.completion_review_states.find(subject_id);
    if (it == state.completion_review_states.end()) {
        return {};
    }
    const std::string reviewer_id = activeCompletionReviewerForSubject(state, subject_id);
    if (reviewer_id.empty()) {
        return {};
    }
    const int round = std::max(1, it->second.active_review_round > 0
                                      ? it->second.active_review_round
                                      : it->second.review_round + 1);
    return subject_id + "-review-by-" + reviewer_id + "-round-" + std::to_string(round);
}

bool completionReviewHasEffectiveReviewerTurn(const TeamWorkflowState& state,
                                              const WorkflowDelegate* delegate,
                                              const std::string& subject_id) {
    if (!delegate) {
        return false;
    }
    const std::string reviewer_id = activeCompletionReviewerForSubject(state, subject_id);
    if (reviewer_id.empty()) {
        return false;
    }
    const std::string review_tag = activeCompletionReviewTagForSubject(state, subject_id);
    if (!review_tag.empty() && delegate->agentHasTagActiveOrQueued(reviewer_id, review_tag)) {
        return true;
    }
    return delegate->agentHasActiveOrPendingTurn(reviewer_id);
}

} // namespace

std::string TeamWorkflowController::currentPhaseLabel() const {
    switch (s_.phase) {
    case Phase::Idle:       return "idle";
    case Phase::Planning:   return "planning";
    case Phase::Execution:  return "execution";
    case Phase::Synthesis:  return "synthesis";
    case Phase::Validation: return "validation";
    case Phase::Complete:   return "complete";
    }
    return "unknown";
}

std::string TeamWorkflowController::synthesisAgentId() const {
    if (s_.run_mode == TeamRunMode::Simple && !s_.simple_execution_agent.empty()) {
        return s_.simple_execution_agent;
    }
    return s_.synthesis_agent_id.empty() ? std::string("erasmus") : s_.synthesis_agent_id;
}

std::string TeamWorkflowController::validationAgentId() const {
    if (s_.run_mode == TeamRunMode::Simple) {
        if (!s_.simple_supervisor_agent.empty()) {
            return s_.simple_supervisor_agent;
        }
        if (!s_.validation_agent_id.empty()) {
            return s_.validation_agent_id;
        }
        return std::string("fenrus");
    }
    return s_.validation_agent_id.empty() ? std::string("fenrus") : s_.validation_agent_id;
}

std::string TeamWorkflowController::buildApprovalState(const std::string& agent_id) const {
    auto review_it = s_.completion_review_states.find(agent_id);
    if (review_it == s_.completion_review_states.end()) {
        auto finished_it = s_.worker_finished.find(agent_id);
        return (finished_it != s_.worker_finished.end() && finished_it->second) ? "approved" : "none";
    }

    const CompletionReviewState& state = review_it->second;
    if (!state.primary_review_complete) {
        return "awaiting_primary_review";
    }
    if (state.primary_wants_revision) {
        return "revision_requested";
    }
    if (!state.secondary_reviewer.empty() && !state.secondary_review_complete) {
        return "awaiting_secondary_review";
    }
    if (state.secondary_wants_revision) {
        return "revision_requested";
    }
    return "approved";
}

std::string TeamWorkflowController::leaderBaselineStatus(const std::string& leader_id) const {
    if (!isLeaderId(leader_id)) {
        return "waiting";
    }
    if (hasPendingResume(leader_id)) {
        return "paused";
    }

    switch (s_.phase) {
    case Phase::Planning:
        if (leader_id == "erasmus") {
            return "planning";
        }
        if (s_.plan_review_pending) {
            return "reviewing";
        }
        if (delegate_ && delegate_->agentHasActiveOrPendingTurn("erasmus")) {
            return "supervising";
        }
        return "waiting";
    case Phase::Execution:
        if (s_.run_mode == TeamRunMode::Agent) {
            if (leader_id == "erasmus") {
                auto finished_it = s_.worker_finished.find(leader_id);
                return (finished_it != s_.worker_finished.end() && finished_it->second) ? "done" : "working";
            }
            return "waiting";
        }
        if (s_.run_mode == TeamRunMode::Simple) {
            if (leader_id == s_.simple_execution_agent) {
                auto finished_it = s_.worker_finished.find(leader_id);
                return (finished_it != s_.worker_finished.end() && finished_it->second) ? "done" : "working";
            }
            if (leader_id == s_.simple_supervisor_agent) {
                return "supervising";
            }
        }
        for (const auto& [subject_id, state] : s_.completion_review_states) {
            auto finished_it = s_.worker_finished.find(subject_id);
            const bool finished = finished_it != s_.worker_finished.end() && finished_it->second;
            if (finished) {
                continue;
            }
            if (!state.primary_review_complete &&
                state.primary_reviewer == leader_id &&
                completionReviewHasEffectiveReviewerTurn(s_, delegate_, subject_id)) {
                return "reviewing";
            }
            if (state.primary_review_complete &&
                !state.primary_wants_revision &&
                !state.secondary_review_complete &&
                state.secondary_reviewer == leader_id &&
                completionReviewHasEffectiveReviewerTurn(s_, delegate_, subject_id)) {
                return "reviewing";
            }
        }
        return "supervising";
    case Phase::Synthesis:
        return leader_id == synthesisAgentId() ? "synthesizing" : "supervising";
    case Phase::Validation:
        if (s_.run_mode == TeamRunMode::Agent) {
            return leader_id == "erasmus" ? "reviewing" : "waiting";
        }
        if (s_.run_mode == TeamRunMode::Simple && leader_id == s_.simple_execution_agent) {
            auto finished_it = s_.worker_finished.find(leader_id);
            return (finished_it != s_.worker_finished.end() && finished_it->second) ? "done" : "awaiting_review";
        }
        return leader_id == validationAgentId() ? "reviewing" : "supervising";
    case Phase::Complete:
        return "complete";
    case Phase::Idle:
    default:
        return "waiting";
    }
}
