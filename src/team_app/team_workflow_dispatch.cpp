// Phase E2: prompt-routing slice extracted from team_workflow_controller.cpp.
// Hosts routePromptToAgent — the entry point that ferries an outgoing prompt
// to the runtime delegate, applies retry/auto-failover policy, and updates
// agent visible-status as a side effect.

#include "team_workflow_controller.h"

#include "team_workflow_controller_internal.h"
#include "team_workflow_delegate.h"
#include "team_prompt_builder.h"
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


void TeamWorkflowController::launchWorkerPlanning(const std::string& worker_id) {
    auto it = s_.worker_subplan_states.find(worker_id);
    if (it == s_.worker_subplan_states.end()) {
        return;
    }

    std::string erana_advisory = buildOptionalEranaAdvisory(s_, { "task", worker_id });
    updateWorkerLaneState(s_, worker_id, [&](WorkerSubplanState::LaneStateSnapshot& lane_state) {
        lane_state.current_round = std::max(1, it->second.review_round + 1);
        lane_state.round_objective = it->second.review_round == 0
            ? "Bind scope and produce the first executable contract."
            : laneRoundObjectiveFor(std::max(2, lane_state.current_round));
        lane_state.convergence_status = "needs_rework";
        lane_state.strongest_evidence = "Current workstream assignment plus the approved team plan.";
    });
    std::string prompt =
        "You are " + promptIdentityForAgent(worker_id) + " inside Wizard Team App. "
        "Convert your assigned workstream into a bounded execution contract before implementation. "
        "This is not a separate approval ceremony: Team App will schedule the contract directly once it is structurally sound. "
        "If Erasmus already gave you an exact command, output path, or numbered operational checklist, preserve that contract exactly and prefer direct execution over helper-task fan-out. "
        "If the work is narrow or mostly sequential, start with `EXECUTION_MODE: DIRECT` and include `Goal:`, `Dependencies:`, `Steps:`, and `Verification:` lines. "
        "If the work has real internal parallelism, start with `SUBWORKER_COUNT: <1-3>` and then provide that many concrete helper-task sections with headings `Subworker 1`, `Subworker 2`, and `Subworker 3` only as needed. "
        "Any helper tasks you define inherit Erasmus's context contract and may only narrow it unless a concrete blocker requires broadening. "
        "Use helper tasks only when the work is independently parallelizable; otherwise keep ownership and execute directly. "
        "If part of your assignment depends on another lane, name that explicitly with a `Dependencies:` line instead of pretending it can run in parallel. "
        "Timebox reconnaissance aggressively: inspect only the minimum needed to produce the first executable contract in this response. "
        "If the Local environment note identifies a fixable repo or runtime blocker, keep it as owned execution work instead of reopening discovery around it. "
        "Do not execute the task yet.\n\n"
        + buildOriginalTaskBlock(s_) + "\n\n"
        "Your assignment from Erasmus:\n" + it->second.assignment +
        buildLaneStateBlockForWorker(s_, worker_id) +
        erana_advisory;
    routePromptToAgent(worker_id, prompt, false, worker_id + "-plan");
    updateAgentStatus(worker_id, "planning");
    syncWorkstreamStatus(worker_id, "planning", "worker is drafting a bounded execution contract");
}

void TeamWorkflowController::startWorkerSubplanReview(const std::string& worker_id) {
    auto it = s_.worker_subplan_states.find(worker_id);
    if (it == s_.worker_subplan_states.end()) {
        return;
    }

    it->second.active_review_round = std::max(1, it->second.review_round + 1);
    it->second.erasmus_review = "ADVISORY: Erasmus keeps the global run context but does not block worker contract approval.";
    it->second.erasmus_review_complete = true;
    it->second.fenrus_review_complete = false;
    it->second.erasmus_wants_revision = false;
    it->second.fenrus_wants_revision = false;

    std::string fenrus_prompt = buildWorkerSubplanReviewPrompt(s_, worker_id, "fenrus");
    routePromptToAgent(
        "fenrus",
        fenrus_prompt,
        false,
        withReviewRoundTag("fenrus-review-" + worker_id + "-subplan", it->second.active_review_round));
    syncWorkstreamStatus(worker_id, "reviewing", "Fenrus is reviewing the worker execution contract");
    rebuildInspectionState();
}

void TeamWorkflowController::finishWorkerSubplanReview(const std::string& worker_id) {
    auto it = s_.worker_subplan_states.find(worker_id);
    if (it == s_.worker_subplan_states.end()) {
        return;
    }

    if (it->second.fenrus_wants_revision) {
        if (it->second.review_round < kMaxReviewRounds) {
            ++it->second.review_round;
            it->second.active_review_round = std::max(1, it->second.review_round + 1);
            it->second.erasmus_review =
                "ADVISORY: Erasmus keeps the overall plan but Fenrus is the only blocking reviewer here.";
            it->second.erasmus_review_complete = true;
            it->second.fenrus_review_complete = false;
            it->second.erasmus_wants_revision = false;
            it->second.fenrus_wants_revision = false;

            std::string revise_prompt =
                "Fenrus reviewed your execution structure and wants a stronger bounded contract. "
                "Revise it accordingly.\n\n"
                "You may either:\n"
                "- use `EXECUTION_MODE: DIRECT` and provide a bounded execution contract when the work is narrow or sequential, or\n"
                "- use `SUBWORKER_COUNT: <1-3>` and provide that many concrete helper-task sections when the work is independently parallelizable.\n\n"
                "Any helper subworker sections inherit Erasmus's context contract from your lane and may only narrow it unless a concrete blocker requires broadening.\n\n"
                "If the review calls out a concrete repo or runtime defect that belongs in execution, give it explicit ownership and verification instead of restating it as a blocker.\n\n"
                "Return only the revised execution contract.\n\n"
                + buildOriginalTaskBlock(s_) + "\n\n"
                "Your assignment from Erasmus:\n" + it->second.assignment + "\n\n"
                + buildLaneStateBlockForWorker(s_, worker_id) + "\n\n"
                "Fenrus review:\n" + it->second.fenrus_review + "\n\n"
                "Current sub-plan:\n" + it->second.plan +
                buildOptionalEranaAdvisory(s_, { "task", worker_id });
            routePromptToAgent(worker_id, revise_prompt, false, worker_id + "-plan-revise");
            updateAgentStatus(worker_id, "planning");
            syncWorkstreamStatus(worker_id, "needs_rework", "Fenrus requested a stronger execution contract");
            rebuildInspectionState();
            return;
        }
        // TEAM_APP_MEMO.md F8: "4-th version of plan is accepted automatically."
        // Fenrus still wanted revisions but we are at the configured round
        // limit, so we fall through into the approval flow below. Surface the
        // override so it is visible in chat and the run log instead of silent.
        if (delegate_) {
            delegate_->onChatLine(ChatLineRole::Dim, "System",
                "Worker subplan for " + worker_id + " auto-accepted after " +
                std::to_string(kMaxReviewRounds) +
                " review rounds (memo policy: 4th version is accepted automatically).");
            delegate_->onRunLogEvent(
                "worker_plan_auto_accepted",
                worker_id +
                " round=" + std::to_string(it->second.review_round + 1));
        }
    }

    if (!it->second.fenrus_review_complete) {
        updateAgentStatus(worker_id, "planning");
        return;
    }

    ReviewDecision fenrus_decision = parseReviewDecision(
        it->second.fenrus_review, "decision: approve", "decision: revise");
    if (fenrus_decision == ReviewDecision::Unknown) {
        updateAgentStatus(worker_id, "planning");
        return;
    }

    it->second.execute_directly = workerPlanExecutesDirectly(it->second.plan);
    it->second.planned_subworker_count = parsePlannedSubworkerCount(it->second.plan);
    updateWorkerLaneState(s_, worker_id, [&](WorkerSubplanState::LaneStateSnapshot& lane_state) {
        lane_state.current_round = std::max(1, it->second.review_round + 1);
        lane_state.round_objective = laneRoundObjectiveFor(lane_state.current_round);
        lane_state.verification_target =
            "Deliver the owned lane and run the focused verification promised in the approved execution structure.";
        lane_state.convergence_status = "needs_rework";
    });
    if (!subplanHasLaunchableStructure(it->second)) {
        routePromptToAgent(
            worker_id,
            "Your approved worker structure is still not launchable by Team App. "
            "Rewrite it so it is structurally valid.\n\n"
            "Use either `EXECUTION_MODE: DIRECT` with a short execution outline, or `SUBWORKER_COUNT: <1-3>` followed by that many concrete subworker sections.\n\n"
            + buildOriginalTaskBlock(s_) + "\n\n"
            "Your assignment from Erasmus:\n" + it->second.assignment + "\n\n"
            "Current structure:\n" + it->second.plan,
            false,
            worker_id + "-plan-revise-structure");
        updateAgentStatus(worker_id, "planning");
        syncWorkstreamStatus(worker_id, "needs_rework", "execution contract was not structurally launchable");
        rebuildInspectionState();
        return;
    }

    if (const auto workstream_id = workstreamIdForAgent(worker_id); !workstream_id.empty()) {
        auto ws_it = s_.workstreams.find(workstream_id);
        if (ws_it != s_.workstreams.end()) {
            ws_it->second.execution_contract = it->second.plan;
            ws_it->second.ready_to_schedule = true;
            ws_it->second.meta.status = "ready";
            ws_it->second.meta.updated_tick = delegate_ ? delegate_->currentTickMs() : ws_it->second.meta.updated_tick;
            ws_it->second.meta.latest_reviewer_note = it->second.fenrus_review;
        }
    }

    if (it->second.execute_directly || it->second.planned_subworker_count <= 0) {
        launchWorkerExecution(worker_id);
        return;
    }

    launchSubworkersFor(worker_id);
}

void TeamWorkflowController::launchWorkerExecution(const std::string& worker_id) {
    auto it = s_.worker_subplan_states.find(worker_id);
    if (it == s_.worker_subplan_states.end()) {
        return;
    }

    TreeAgent* worker = findTreeAgentMutable(s_.tree_agents, worker_id);
    if (worker) {
        worker->children.clear();
    }
    it->second.execute_directly = true;
    it->second.subworkers_launched = false;
    if (delegate_) {
        delegate_->onTreeRefreshNeeded();
        delegate_->onTerminalTabsChanged();
    }

    const bool serial_shared_file_lane = isExplicitSerialSharedFileContributionTask(s_);
    if (serial_shared_file_lane && delegate_) {
        delegate_->setAgentReasoningEffortOverride(worker_id, "low");
    }
    const std::string context_contract =
        buildAgentContextContractBlock(it->second.lane_state.context_contract);
    const std::string context_guidance = context_contract.empty()
        ? std::string{}
        : context_contract +
              "\nStay inside this context contract first. Broaden only when a concrete blocker requires it, and say why.\n\n";
    const std::string operational_guidance = isExactCommandOperationalTask(s_)
        ? "This is an exact-command operational lane. Run the assigned command yourself before you answer. "
          "Do not restate the numbered plan, do not return `WORKER_COUNT`, and do not tell Erasmus or Fenrus what they should do next. "
          "Your reply must contain only observed execution facts from your lane, including the owned output file name plus concrete values such as line count, last line, timestamp, and final hash. "
          "If execution fails or the file is missing, say that plainly with the exact command outcome instead of pretending the plan executed. "
        : std::string{};
    const std::string serial_shared_file_guidance = serial_shared_file_lane
        ? "This is an explicit serial shared-file contribution lane. Only perform your own assigned contribution. "
          "Do not coordinate the remaining workers, do not summarize the whole staged task, do not return `WORKER_COUNT`, "
          "and do not report a global blocker just because later workers depend on your output. "
          "If you completed your assigned line or append step, report only that concrete contribution plus the updated shared-file state needed to verify it, "
          "such as the file name, current line count, and the exact line you added. "
        : std::string{};
    const std::string dependency_guidance = serial_shared_file_lane
        ? "Treat later workers as normal downstream consumers of your output, not as a blocker for your own completion.\n\n"
        : "If your plan names dependencies, complete the independent work first and clearly call out any remaining blocked step.\n\n";

    std::string prompt;
    if (serial_shared_file_lane) {
        const std::string project_path = !trimCopy(s_.target_project_path).empty()
            ? s_.target_project_path
            : pathToUtf8(extractWorkOnlyInPathLocal(s_.current_task_utf8).value_or(std::filesystem::path{}));
        const auto expected_lines = expectedSerialSharedFileLineCountForWorker(worker_id);
        const std::string file_name = extractCreatedBacktickFilenameLocal(s_.current_task_utf8);
        prompt =
            "You are " + promptIdentityForAgent(worker_id) + " inside Wizard Team App.\n"
            "Work only in: " + project_path + "\n\n"
            + context_guidance +
            "This is a serial shared-file micro-lane. Do only your assigned create/append step now.\n"
            "Do not plan, do not summarize the team task, do not coordinate other workers, and do not return `WORKER_COUNT`.\n"
            "The assigned line text is authoritative. Write exactly that line, then verify the shared file state.\n"
            "Return exactly this format and nothing else:\n"
            "FILE: " + file_name + "\n"
            "COUNT: " + (expected_lines ? std::to_string(*expected_lines) : "<current non-empty line count>") + "\n"
            "LINE: <exact line you added>\n\n"
            "Assignment:\n" + it->second.assignment + "\n\n"
            "Approved execution structure:\n" + it->second.plan;
    } else {
        prompt =
            "You are " + promptIdentityForAgent(worker_id) + " inside Wizard Team App. "
            "Execute your assignment directly in the target project instead of spawning subworkers. "
            "Finish the work end-to-end yourself, run the targeted verification needed to defend the result, and report only concrete completed outcomes. "
            "When Erasmus already gave you exact commands, output paths, or expected file contents, follow that contract directly instead of broadening the task into exploratory repo work. "
            "Stay inside the Erasmus context contract first; broaden only when a concrete blocker requires it and state why. "
            + dependency_guidance
            + operational_guidance
            + serial_shared_file_guidance + "\n\n"
            + buildOriginalTaskBlock(s_) + "\n\n"
            "Your assignment from Erasmus:\n" + it->second.assignment + "\n\n"
            "Approved execution structure:\n" + it->second.plan +
            buildLaneStateBlockForWorker(s_, worker_id) +
            buildOptionalEranaAdvisory(s_, { "task", worker_id });
    }
    routePromptToAgent(worker_id, prompt, false, worker_id + "-task");
    updateWorkerLaneState(s_, worker_id, [&](WorkerSubplanState::LaneStateSnapshot& lane_state) {
        lane_state.current_round =
            std::max(1, 1 + s_.worker_redirects_without_progress[worker_id]);
        lane_state.round_objective = laneRoundObjectiveFor(lane_state.current_round);
        lane_state.convergence_status = "needs_rework";
    });
    if (hasPendingResume(worker_id)) {
        updateAgentStatus(worker_id, "paused");
        syncWorkstreamStatus(worker_id, "paused", "worker launch paused before the runtime could start");
    } else {
        updateAgentStatus(worker_id, "working");
        syncWorkstreamStatus(worker_id, "working", "worker is executing directly");
    }
    if (const auto task_id = taskNodeIdForAgent(worker_id); !task_id.empty()) {
        auto task_it = s_.task_nodes.find(task_id);
        if (task_it != s_.task_nodes.end()) {
            task_it->second.meta.status = "working";
            task_it->second.meta.updated_tick = delegate_ ? delegate_->currentTickMs() : task_it->second.meta.updated_tick;
            task_it->second.execution_mode = "direct";
            task_it->second.instruction = it->second.plan;
        }
    }
    rebuildInspectionState();
}

void TeamWorkflowController::launchSubworkersFor(const std::string& worker_id) {
    auto it = s_.worker_subplan_states.find(worker_id);
    if (it == s_.worker_subplan_states.end()) {
        return;
    }

    if (it->second.planned_subworker_count <= 0) {
        launchWorkerExecution(worker_id);
        return;
    }

    TreeAgent* worker = findTreeAgentMutable(s_.tree_agents, worker_id);
    if (worker) {
        worker->children.clear();
        for (int index = 1; index <= it->second.planned_subworker_count; ++index) {
            TreeAgent child;
            child.id = subworkerIdFor(worker_id, index);
            // Label is a wstring in TreeAgent; build from utf8 helper.
            std::string label_utf8 = subworkerLabelForUtf8(worker_id, index);
            child.label.assign(label_utf8.begin(), label_utf8.end());
            child.role = "subworker";
            child.status = "waiting";
            worker->children.push_back(std::move(child));
        }
    }

    it->second.subworkers_launched = true;
    it->second.execute_directly = false;
    if (delegate_) {
        delegate_->onTreeRefreshNeeded();
        delegate_->onTerminalTabsChanged();
    }
    updateAgentStatus(worker_id, "supervising");
    syncWorkstreamStatus(worker_id, "working", "worker launched helper child tasks");
    if (const auto task_id = taskNodeIdForAgent(worker_id); !task_id.empty()) {
        auto task_it = s_.task_nodes.find(task_id);
        if (task_it != s_.task_nodes.end()) {
            task_it->second.meta.status = "working";
            task_it->second.meta.updated_tick = delegate_ ? delegate_->currentTickMs() : task_it->second.meta.updated_tick;
            task_it->second.execution_mode = "helper_tasks";
            task_it->second.helper_requested = true;
            task_it->second.instruction = it->second.plan;
        }
    }

    const std::string parent_context_contract =
        buildAgentContextContractBlock(
            it->second.lane_state.context_contract,
            "Inherited Context Contract From Erasmus");
    const std::string parent_context_guidance = parent_context_contract.empty()
        ? std::string{}
        : parent_context_contract +
              "\nThis inherited contract bounds all helper child work. A subworker may narrow it in its own section but must not broaden it without a concrete blocker.\n\n";

    for (int index = 1; index <= it->second.planned_subworker_count; ++index) {
        std::string child_id = subworkerIdFor(worker_id, index);
        std::string section = extractSubworkerSection(it->second.plan, index);
        if (section.empty()) {
            section =
                "Take ownership of the concrete part of " + worker_id +
                "'s assignment that best matches " + child_id + ".";
        }

        // Classify task complexity and assign per-subworker model via delegate.
        std::string recommended = classifySubworkerComplexity(section, it->second.assignment);
        if (!recommended.empty() && delegate_) {
            std::string current_model = delegate_->agentCurrentModel(child_id);
            if (current_model != recommended) {
                delegate_->setAgentModelOverride(child_id, recommended);
            }
            bool is_light = (recommended.find("sonnet") != std::string::npos);
            if (is_light) {
                ++s_.token_metrics.subworker_light_model_launches;
            } else {
                ++s_.token_metrics.subworker_strong_model_launches;
            }
        }

        std::string prompt =
            "You are " + promptIdentityForAgent(child_id) + " inside Wizard Team App. "
            "Execute your subtask directly in the target project. "
            "Do the work, verify the result with a direct check, then summarize the concrete changes you made. "
            "Only claim exact properties if you explicitly verified them. "
            "Stay inside the inherited context contract first; broaden only when a concrete blocker requires it and state why.\n\n"
            + buildOriginalTaskBlock(s_) + "\n\n"
            + parent_context_guidance +
            "Your parent worker assignment:\n" + it->second.assignment + "\n\n"
            "Approved worker sub-plan:\n" + it->second.plan + "\n\n"
            "Your subworker section:\n" + section +
            buildOptionalEranaAdvisory(s_, { "task", worker_id, child_id });
        routePromptToAgent(child_id, prompt, false, child_id + "-task");
        updateAgentStatus(child_id, "working");

        TaskNode task;
        task.id = nextWorkflowObjectId("task");
        task.agent_id = child_id;
        task.parent_workstream_id = workstreamIdForAgent(worker_id);
        task.parent_task_id = taskNodeIdForAgent(worker_id);
        task.instruction = section;
        task.execution_mode = "helper_task";
        task.helper_requested = true;
        task.meta.owner = child_id;
        task.meta.status = "working";
        task.meta.created_tick = delegate_ ? delegate_->currentTickMs() : 0;
        task.meta.updated_tick = task.meta.created_tick;
        task.meta.source_phase = workflowPhaseLabel(s_.phase);
        task.meta.approval_policy = "parent_worker_review";
        task.meta.retry_policy = "bounded_rework";
        task.meta.latest_rationale = section;
        s_.task_nodes[task.id] = std::move(task);
    }
    rebuildInspectionState();
}

