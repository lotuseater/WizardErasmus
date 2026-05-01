#include "team_workflow_controller.h"

#include "team_workflow_controller_internal.h"
#include "team_workflow_delegate.h"

#include <algorithm>
#include <cstdlib>
#include <sstream>

using namespace team_app;
std::string TeamWorkflowController::nextWorkflowObjectId(const std::string& prefix) {
    ++s_.next_workflow_object_id;
    return prefix + "-" + std::to_string(s_.next_workflow_object_id);
}

std::string TeamWorkflowController::workstreamIdForAgent(const std::string& agent_id) const {
    for (const auto& [workstream_id, workstream] : s_.workstreams) {
        if (workstream.agent_id == agent_id) {
            return workstream_id;
        }
    }
    return {};
}

std::string TeamWorkflowController::taskNodeIdForAgent(const std::string& agent_id) const {
    for (const auto& [task_id, task] : s_.task_nodes) {
        if (task.agent_id == agent_id) {
            return task_id;
        }
    }
    return {};
}

std::string TeamWorkflowController::activeReviewGateIdForScope(const std::string& scope_id,
                                                               const std::string& stage) const {
    for (const auto& [gate_id, gate] : s_.review_gates) {
        if (gate.scope_id == scope_id && gate.stage == stage) {
            return gate_id;
        }
    }
    return {};
}

bool TeamWorkflowController::workstreamDependenciesSatisfied(const std::string& worker_id,
                                                             std::string* blocker_detail) const {
    const auto workstream_id = workstreamIdForAgent(worker_id);
    if (workstream_id.empty()) {
        return true;
    }
    const auto it = s_.workstreams.find(workstream_id);
    if (it == s_.workstreams.end()) {
        return true;
    }

    for (const auto& dependency_id : it->second.meta.dependencies) {
        auto finished_it = s_.worker_finished.find(dependency_id);
        const bool dependency_finished =
            finished_it != s_.worker_finished.end() && finished_it->second;
        if (!dependency_finished) {
            if (blocker_detail) {
                *blocker_detail = dependency_id + " must finish before this workstream can start";
            }
            return false;
        }
    }

    for (const auto& [intervention_id, intervention] : s_.interventions) {
        if (!intervention.active || !intervention.branch_frozen) {
            continue;
        }
        if (intervention.target_agent_id == worker_id || intervention.target_scope_id == workstream_id) {
            if (blocker_detail) {
                *blocker_detail = !trimCopy(intervention.status_detail).empty()
                    ? intervention.status_detail
                    : "Fenrus froze this branch pending a corrective intervention";
            }
            return false;
        }
    }

    return true;
}

void TeamWorkflowController::syncWorkstreamStatus(const std::string& worker_id,
                                                  const std::string& status,
                                                  const std::string& rationale) {
    const auto workstream_id = workstreamIdForAgent(worker_id);
    if (workstream_id.empty()) {
        return;
    }
    auto it = s_.workstreams.find(workstream_id);
    if (it == s_.workstreams.end()) {
        return;
    }
    it->second.meta.status = status;
    it->second.meta.updated_tick = delegate_ ? delegate_->currentTickMs() : it->second.meta.updated_tick;
    if (!trimCopy(rationale).empty()) {
        it->second.meta.latest_rationale = rationale;
    }
}

void TeamWorkflowController::upsertReviewGateForPlan(bool active,
                                                     const std::string& decision,
                                                     const std::string& reason) {
    if (!s_.active_plan_draft.has_value()) {
        return;
    }
    PlanDraft& plan = *s_.active_plan_draft;
    std::string gate_id = plan.review_gate_id;
    if (gate_id.empty()) {
        gate_id = activeReviewGateIdForScope(plan.id, "plan");
    }
    if (gate_id.empty()) {
        gate_id = nextWorkflowObjectId("review-gate");
        plan.review_gate_id = gate_id;
    }
    ReviewGate& gate = s_.review_gates[gate_id];
    if (gate.id.empty()) {
        gate.id = gate_id;
        gate.scope_id = plan.id;
        gate.requested_by = "erasmus";
        gate.blocking_reviewer = "fenrus";
        gate.stage = "plan";
        gate.meta.owner = "fenrus";
        gate.meta.created_tick = delegate_ ? delegate_->currentTickMs() : 0;
        gate.meta.source_phase = workflowPhaseLabel(s_.phase);
        gate.meta.approval_policy = "fenrus_blocking";
        gate.meta.retry_policy = "single_plan_gate";
    }
    gate.active = active;
    gate.decision_complete = !active && !trimCopy(decision).empty();
    gate.meta.status = active ? "reviewing" : (trimCopy(decision).empty() ? "pending" : decision);
    gate.decision = trimCopy(decision).empty() ? "pending" : decision;
    gate.decision_reason = reason;
    gate.meta.updated_tick = delegate_ ? delegate_->currentTickMs() : gate.meta.updated_tick;
    gate.meta.latest_rationale = reason;
    gate.meta.latest_reviewer_note = !trimCopy(s_.fenrus_history).empty()
        ? tailExcerpt(s_.fenrus_history, 2000)
        : gate.meta.latest_reviewer_note;

    plan.meta.status = active ? "pending_review" : gate.meta.status;
    plan.meta.updated_tick = gate.meta.updated_tick;
    plan.meta.latest_reviewer_note = gate.meta.latest_reviewer_note;
    plan.meta.latest_rationale = reason;
    plan.approved = gate.decision == "approved";
}

void TeamWorkflowController::upsertCompletionReviewGate(const std::string& subject_id,
                                                        bool active,
                                                        const std::string& decision,
                                                        const std::string& reason) {
    if (subject_id.empty()) {
        return;
    }

    std::string scope_id = taskNodeIdForAgent(subject_id);
    if (scope_id.empty()) {
        scope_id = workstreamIdForAgent(subject_id);
    }
    if (scope_id.empty()) {
        scope_id = subject_id;
    }

    std::string gate_id = activeReviewGateIdForScope(scope_id, "completion");
    if (gate_id.empty()) {
        gate_id = nextWorkflowObjectId("review-gate");
    }
    ReviewGate& gate = s_.review_gates[gate_id];
    if (gate.id.empty()) {
        gate.id = gate_id;
        gate.scope_id = scope_id;
        gate.requested_by = subject_id;
        gate.blocking_reviewer = isSubworkerId(subject_id)
            ? parentWorkerIdForSubworker(subject_id)
            : std::string("fenrus");
        gate.stage = "completion";
        gate.meta.owner = gate.blocking_reviewer;
        gate.meta.created_tick = delegate_ ? delegate_->currentTickMs() : 0;
        gate.meta.source_phase = workflowPhaseLabel(s_.phase);
        gate.meta.approval_policy = isSubworkerId(subject_id)
            ? "parent_worker_review"
            : "fenrus_blocking";
        gate.meta.retry_policy = "bounded_rework";
    }
    gate.active = active;
    gate.decision_complete = !active && !trimCopy(decision).empty();
    gate.meta.status = active ? "reviewing" : (trimCopy(decision).empty() ? "pending" : decision);
    gate.decision = trimCopy(decision).empty() ? "pending" : decision;
    gate.decision_reason = reason;
    gate.meta.updated_tick = delegate_ ? delegate_->currentTickMs() : gate.meta.updated_tick;
    gate.meta.latest_rationale = reason;
}

void TeamWorkflowController::appendFollowUpItem(const std::string& source,
                                                const std::string& mode,
                                                const std::string& scope_kind,
                                                const std::string& scope_id,
                                                const std::string& effect,
                                                const std::string& target_owner,
                                                const std::string& detail,
                                                bool supersedes_current_work,
                                                int priority) {
    FollowUpItem item;
    item.id = nextWorkflowObjectId("follow-up");
    item.source = source;
    item.mode = mode;
    item.scope_kind = scope_kind;
    item.scope_id = scope_id;
    item.effect = effect;
    item.target_owner = target_owner;
    item.priority = priority;
    item.supersedes_current_work = supersedes_current_work;
    item.active = true;
    item.detail = detail;
    item.meta.owner = target_owner;
    item.meta.status = mode == "defer" ? "queued" : "active";
    item.meta.created_tick = delegate_ ? delegate_->currentTickMs() : 0;
    item.meta.updated_tick = item.meta.created_tick;
    item.meta.source_phase = workflowPhaseLabel(s_.phase);
    item.meta.latest_rationale = detail;
    s_.follow_up_items[item.id] = std::move(item);
}

void TeamWorkflowController::appendIntervention(const std::string& source,
                                                const std::string& target_scope_id,
                                                const std::string& target_agent_id,
                                                const std::string& type,
                                                const std::string& instruction,
                                                const std::string& status_detail,
                                                bool branch_frozen,
                                                int priority,
                                                bool active) {
    Intervention intervention;
    intervention.id = nextWorkflowObjectId("intervention");
    intervention.source = source;
    intervention.target_scope_id = target_scope_id;
    intervention.target_agent_id = target_agent_id;
    intervention.type = type;
    intervention.instruction = instruction;
    intervention.status_detail = status_detail;
    intervention.branch_frozen = branch_frozen;
    intervention.priority = priority;
    intervention.active = active;
    intervention.meta.owner = source;
    intervention.meta.status = active ? "active" : "recorded";
    intervention.meta.created_tick = delegate_ ? delegate_->currentTickMs() : 0;
    intervention.meta.updated_tick = intervention.meta.created_tick;
    intervention.meta.source_phase = workflowPhaseLabel(s_.phase);
    intervention.meta.latest_rationale = instruction;
    intervention.meta.latest_reviewer_note = status_detail;
    s_.interventions[intervention.id] = std::move(intervention);
}

std::size_t TeamWorkflowController::deactivateActiveInterventionsForAgent(
    const std::string& worker_id, const std::string& reason) {
    if (worker_id.empty()) {
        return 0;
    }
    const std::string workstream_id = workstreamIdForAgent(worker_id);
    const unsigned long long now_tick =
        delegate_ ? delegate_->currentTickMs() : 0;
    std::size_t cleared = 0;
    for (auto& [id, intervention] : s_.interventions) {
        if (!intervention.active) {
            continue;
        }
        if (intervention.target_agent_id != worker_id &&
            (workstream_id.empty() || intervention.target_scope_id != workstream_id)) {
            continue;
        }
        intervention.active = false;
        intervention.branch_frozen = false;
        intervention.meta.status = "superseded";
        intervention.meta.updated_tick = now_tick;
        if (!trimCopy(reason).empty()) {
            intervention.meta.latest_reviewer_note = reason;
        }
        ++cleared;
    }
    return cleared;
}

void TeamWorkflowController::rebuildPlanWorkflowGraph(const std::string& erasmus_plan) {
    s_.workstreams.clear();
    s_.task_nodes.clear();
    s_.review_gates.clear();

    PlanDraft plan;
    plan.id = nextWorkflowObjectId("plan");
    plan.worker_count = parsePlannedWorkerCount(erasmus_plan);
    plan.plan_text = erasmus_plan;
    plan.meta.owner = "erasmus";
    plan.meta.status = s_.plan_review_pending ? "pending_review" : "draft";
    plan.meta.created_tick = delegate_ ? delegate_->currentTickMs() : 0;
    plan.meta.updated_tick = plan.meta.created_tick;
    plan.meta.source_prompt = s_.current_task_utf8;
    plan.meta.source_phase = workflowPhaseLabel(Phase::Planning);
    plan.meta.approval_policy = "fenrus_blocking";
    plan.meta.retry_policy = "single_plan_gate";
    plan.meta.latest_rationale = erasmus_plan;

    const int worker_count = std::max(1, plan.worker_count);
    const std::vector<std::string> allowed_workers = workerIdsForCount(worker_count);
    for (const auto& worker_id : allowed_workers) {
        int index = std::max(1, std::atoi(worker_id.substr(std::string("worker-").size()).c_str()));
        std::string section = extractWorkerSection(erasmus_plan, index);
        if (trimCopy(section).empty()) {
            continue;
        }

        Workstream workstream;
        workstream.id = nextWorkflowObjectId("workstream");
        workstream.agent_id = worker_id;
        workstream.assignment = section;
        workstream.execution_contract = section;
        workstream.lane_state = makeLaneStateSnapshot(worker_id, section, workstream.meta.dependencies);
        workstream.meta.owner = worker_id;
        workstream.meta.status = "planned";
        workstream.meta.dependencies = parseDependencyTargets(section, allowed_workers);
        if (isExplicitSerialSharedFileContributionTask(s_)) {
            if (const auto expected_line_count =
                    expectedSerialSharedFileLineCountForWorker(worker_id);
                expected_line_count && *expected_line_count > 1) {
                const std::string previous_worker =
                    "worker-" + std::to_string(*expected_line_count - 1);
                if (std::find(allowed_workers.begin(), allowed_workers.end(), previous_worker) !=
                        allowed_workers.end() &&
                    std::find(workstream.meta.dependencies.begin(),
                              workstream.meta.dependencies.end(),
                              previous_worker) == workstream.meta.dependencies.end()) {
                    workstream.meta.dependencies.push_back(previous_worker);
                }
            }
        }
        workstream.meta.created_tick = plan.meta.created_tick;
        workstream.meta.updated_tick = plan.meta.created_tick;
        workstream.meta.source_prompt = erasmus_plan;
        workstream.meta.source_phase = workflowPhaseLabel(Phase::Planning);
        workstream.meta.approval_policy = "fenrus_plan_gate_then_fenrus_completion_gate";
        workstream.meta.retry_policy = "branch_local_rework";
        workstream.meta.latest_rationale = section;

        TaskNode task;
        task.id = nextWorkflowObjectId("task");
        task.agent_id = worker_id;
        task.parent_workstream_id = workstream.id;
        task.instruction = section;
        task.execution_mode = "worker_contract";
        task.meta.owner = worker_id;
        task.meta.status = "pending_schedule";
        task.meta.dependencies = workstream.meta.dependencies;
        task.meta.created_tick = plan.meta.created_tick;
        task.meta.updated_tick = plan.meta.created_tick;
        task.meta.source_prompt = erasmus_plan;
        task.meta.source_phase = workflowPhaseLabel(Phase::Planning);
        task.meta.approval_policy = "fenrus_completion_gate";
        task.meta.retry_policy = "branch_local_rework";
        task.meta.latest_rationale = section;

        workstream.task_node_ids.push_back(task.id);
        plan.workstream_ids.push_back(workstream.id);
        s_.task_nodes[task.id] = std::move(task);
        s_.workstreams[workstream.id] = std::move(workstream);
    }

    s_.active_plan_draft = std::move(plan);
    syncPlannedWorkersInTree(worker_count);
    upsertReviewGateForPlan(s_.plan_review_pending);
    rebuildInspectionState();
}

void TeamWorkflowController::syncPlannedWorkersInTree(int worker_count) {
    if (s_.run_mode != TeamRunMode::Full) {
        return;
    }
    TreeAgent* erasmus = findTreeAgentMutable(s_.tree_agents, "erasmus");
    if (erasmus == nullptr) {
        return;
    }

    const std::vector<std::string> planned_workers = workerIdsForCount(std::max(1, worker_count));
    std::vector<TreeAgent> synced_children;
    synced_children.reserve(planned_workers.size());
    for (const auto& worker_id : planned_workers) {
        std::string status = "waiting";
        if (const TreeAgent* existing = findTreeAgent(erasmus->children, worker_id)) {
            status = existing->status;
        }

        TreeAgent worker;
        worker.id = worker_id;
        const std::string label_utf8 = displayNameForAgentIdUtf8(worker_id);
        worker.label.assign(label_utf8.begin(), label_utf8.end());
        worker.role = "worker";
        worker.status = std::move(status);
        synced_children.push_back(std::move(worker));
    }
    erasmus->children = std::move(synced_children);

    if (delegate_) {
        delegate_->onTreeRefreshNeeded();
        delegate_->onTerminalTabsChanged();
    }
}

void TeamWorkflowController::rebuildInspectionState() {
    s_.inspection_state.ready_workstream_ids.clear();
    s_.inspection_state.waiting_workstream_ids.clear();
    s_.inspection_state.blocked_workstream_ids.clear();
    s_.inspection_state.queued_follow_up_ids.clear();
    s_.inspection_state.active_intervention_id.clear();
    s_.inspection_state.last_control_plane_heartbeat_tick =
        delegate_ ? delegate_->currentTickMs() : s_.inspection_state.last_control_plane_heartbeat_tick;
    s_.inspection_state.last_scheduler_tick = s_.inspection_state.last_control_plane_heartbeat_tick;
    s_.inspection_state.last_wait_reason.clear();

    for (const auto& [workstream_id, workstream] : s_.workstreams) {
        if (workstream.accepted) {
            continue;
        }
        std::string blocker_detail;
        const bool deps_ready = workstreamDependenciesSatisfied(workstream.agent_id, &blocker_detail);
        if (workstream.branch_frozen || !workstream.meta.blockers.empty() || !deps_ready) {
            s_.inspection_state.blocked_workstream_ids.push_back(workstream_id);
            if (s_.inspection_state.last_wait_reason.empty()) {
                s_.inspection_state.last_wait_reason = blocker_detail.empty()
                    ? "a workstream is blocked"
                    : blocker_detail;
            }
            continue;
        }
        if (workstream.ready_to_schedule || workstream.meta.status == "ready" ||
            workstream.meta.status == "planning" || workstream.meta.status == "working") {
            s_.inspection_state.ready_workstream_ids.push_back(workstream_id);
        } else {
            s_.inspection_state.waiting_workstream_ids.push_back(workstream_id);
        }
    }

    for (const auto& [follow_up_id, follow_up] : s_.follow_up_items) {
        if (follow_up.active) {
            s_.inspection_state.queued_follow_up_ids.push_back(follow_up_id);
        }
    }

    for (const auto& [intervention_id, intervention] : s_.interventions) {
        if (intervention.active) {
            s_.inspection_state.active_intervention_id = intervention_id;
            break;
        }
    }
}

void TeamWorkflowController::scheduleExecutionWork(const std::string& reason) {
    if (!delegate_ || s_.run_mode != TeamRunMode::Full || s_.phase != Phase::Execution) {
        rebuildInspectionState();
        return;
    }

    // First, sync worker_finished based on workstream accepted status.
    // An accepted workstream must clear any stale branch freeze so downstream
    // schedulers (synthesis, validation) do not wait on a resolved intervention.
    for (auto& [ws_id, ws] : s_.workstreams) {
        if (ws.accepted) {
            s_.worker_finished[ws.agent_id] = true;
            deactivateActiveInterventionsForAgent(
                ws.agent_id, "workstream accepted; branch freeze cleared");
        }
    }

    for (const auto& worker_id : activeWorkerIds(s_)) {
        if (s_.worker_finished[worker_id]) {
            syncWorkstreamStatus(worker_id, "approved", "workstream accepted");
            continue;
        }

        if (isExplicitSerialSharedFileContributionTask(s_) &&
            promoteSerialSharedFileAcceptanceIfReady(
                worker_id,
                "Team App verified the shared-file artifact during scheduling and accepted the serial lane",
                "scheduler_serial_shared_file_artifact_accepted")) {
            return;
        }

        std::string blocker_detail;
        if (!workstreamDependenciesSatisfied(worker_id, &blocker_detail)) {
            syncWorkstreamStatus(worker_id, "blocked", blocker_detail);
            updateAgentStatus(worker_id, "waiting");
            continue;
        }

        syncWorkstreamStatus(worker_id, "ready", reason);
        if (hasPendingResume(worker_id) || delegate_->agentHasActiveOrPendingTurn(worker_id) ||
            s_.completion_review_states.contains(worker_id)) {
            continue;
        }

        auto state_it = s_.worker_subplan_states.find(worker_id);
        if (state_it == s_.worker_subplan_states.end()) {
            continue;
        }

        WorkerSubplanState& state = state_it->second;
        
        // In the new model, Erasmus's decomposition is the final contract.
        // We skip the mandatory sub-planning turn and launch execution directly.
        if (!state.assignment.empty()) {
            launchWorkerExecution(worker_id);
        } else {
            // Fallback for unexpected empty assignments
            launchWorkerPlanning(worker_id);
        }
    }

    rebuildInspectionState();
}

// ── Tag generation ───────────────────────────────────────────────

