// Platform-neutral prompt construction for the team workflow.
// All public functions are pure: they read TeamWorkflowState and produce strings.

#include "team_prompt_builder.h"
#include "team_types.h"

#include <algorithm>
#include <cstdlib>
#include <sstream>
#include <string>

namespace {

std::string eranaScopeLabel(const std::string& scope) {
    if (scope == "task") return "Task warm-up";
    if (scope == "plan") return "Plan";
    if (scope == "synthesis") return "Synthesis";
    return team_app::displayNameForAgentIdUtf8(scope);
}

bool localEnvironmentIndicatesUnbornHead(const team_app::TeamWorkflowState& wf) {
    const std::string lower = team_app::toLowerCopy(wf.local_environment_note);
    return lower.find("head` is unborn") != std::string::npos ||
           lower.find("head is unborn") != std::string::npos ||
           lower.find("no initial git commit") != std::string::npos;
}

bool localEnvironmentIndicatesGateBootstrap(const team_app::TeamWorkflowState& wf) {
    const std::string lower = team_app::toLowerCopy(wf.local_environment_note);
    return lower.find("contract markers") != std::string::npos ||
           lower.find("cannot be treated as branchable git gates") != std::string::npos ||
           lower.find("_contract_sha") != std::string::npos;
}

bool isExactCommandOperationalTask(const team_app::TeamWorkflowState& wf) {
    const std::string lower = team_app::toLowerCopy(wf.current_task_utf8);
    return lower.find("operational coordination task") != std::string::npos ||
           lower.find("operational coordination only") != std::string::npos ||
           lower.find("do not inspect the repo") != std::string::npos ||
           lower.find("no repo exploration") != std::string::npos ||
           lower.find("exact launch commands") != std::string::npos ||
           lower.find("keep this exact mapping") != std::string::npos ||
           lower.find("worker-to-command mapping") != std::string::npos ||
           lower.find("helper script") != std::string::npos;
}

const team_app::WorkerSubplanState::LaneStateSnapshot* findLaneState(
    const team_app::TeamWorkflowState& wf,
    const std::string& worker_id) {
    if (auto it = wf.worker_subplan_states.find(worker_id); it != wf.worker_subplan_states.end()) {
        return &it->second.lane_state;
    }
    for (const auto& [_, workstream] : wf.workstreams) {
        if (workstream.agent_id == worker_id) {
            return &workstream.lane_state;
        }
    }
    return nullptr;
}

std::string laneStateBlock(const team_app::WorkerSubplanState::LaneStateSnapshot* lane_state) {
    if (lane_state == nullptr) {
        return {};
    }

    const auto joined_dependencies = [&]() {
        if (lane_state->dependencies.empty()) {
            return std::string{"none"};
        }
        std::ostringstream deps;
        for (std::size_t index = 0; index < lane_state->dependencies.size(); ++index) {
            if (index > 0) {
                deps << ", ";
            }
            deps << lane_state->dependencies[index];
        }
        return deps.str();
    };

    const std::string context_contract =
        team_app::buildAgentContextContractBlock(lane_state->context_contract);
    std::ostringstream out;
    out << "\n\nPersistent lane state:\n"
        << "- Goal: "
        << (team_app::trimCopy(lane_state->goal).empty() ? "Deliver the owned lane cleanly." : lane_state->goal) << "\n"
        << "- Owned scope: "
        << (team_app::trimCopy(lane_state->owned_scope).empty() ? "Own the assigned workstream scope." : lane_state->owned_scope) << "\n"
        << "- Dependencies: " << joined_dependencies() << "\n"
        << "- Verification target: "
        << (team_app::trimCopy(lane_state->verification_target).empty()
                ? "Return a concrete artifact plus focused verification."
                : lane_state->verification_target)
        << "\n"
        << "- Strongest evidence: "
        << (team_app::trimCopy(lane_state->strongest_evidence).empty()
                ? "The approved team plan and the latest reviewer feedback."
                : lane_state->strongest_evidence)
        << "\n"
        << "- Open blocker: "
        << (team_app::trimCopy(lane_state->open_blocker).empty() ? "none" : lane_state->open_blocker) << "\n"
        << "- Current round: " << std::max(1, lane_state->current_round) << "\n"
        << "- Round objective: "
        << (team_app::trimCopy(lane_state->round_objective).empty()
                ? "Finish the next bounded iteration without reopening broad discovery."
                : lane_state->round_objective)
        << "\n"
        << "- Convergence status: "
        << (team_app::trimCopy(lane_state->convergence_status).empty()
                ? "needs_rework"
                : lane_state->convergence_status)
        << "\n";
    if (!context_contract.empty()) {
        out << "\n" << context_contract << "\n";
    }
    out << "Re-use this lane state and context contract in your next step instead of rediscovering scope from scratch.";
    return out.str();
}

std::string buildProjectAndEnvironmentContext(const team_app::TeamWorkflowState& wf) {
    std::ostringstream out;
    if (!team_app::trimCopy(wf.target_project_path).empty()) {
        out << "\n\nProject path: " << wf.target_project_path
            << "\nWork inside this directory. Use relative file paths from there.";
    }
    if (!team_app::trimCopy(wf.local_environment_note).empty()) {
        out << "\n\nLocal environment note:\n" << wf.local_environment_note;
    }
    if (localEnvironmentIndicatesUnbornHead(wf)) {
        out << "\n\nGreenfield git bootstrap guidance:\n"
            << "If the task clearly creates or initializes this project, treat repo bootstrap as normal execution work. "
            << "Create the repo if needed, run `git init`, make the first commit once the initial scaffold is coherent, "
            << "and then repin any contract or gate files to real commit SHAs. Do not stall in review just because git history starts empty.";
    }
    if (localEnvironmentIndicatesUnbornHead(wf) && localEnvironmentIndicatesGateBootstrap(wf)) {
        out << "\n\nBootstrap gate guidance:\n"
            << "If reviewers notice `GATE_*_CONTRACT_SHA` is not a real branchable commit before the first commit exists, "
            << "treat that as bootstrap work to fix immediately: make the first coherent commit, rewrite the gate file to the real `HEAD` commit SHA, "
            << "and continue. Do not spend more review rounds re-reporting the same pre-bootstrap gate mismatch.";
    }
    return out.str();
}

std::string taskInterpretationGuidance() {
    return
        "Treat the Task block below as the complete user-visible request for this turn. "
        "Do not infer a hidden prior task, hidden Team App session, or hidden running instance unless the provided context explicitly says so. "
        "If the task is only a short greeting or conversational opener, keep the response minimal and do not inspect repository, session, beacon, or restore-state files first.";
}

std::string workerContextContractPlanningRules(bool exact_command_task) {
    std::string exact_note = exact_command_task
        ? " For exact-command lanes with no repo exploration, `FIRST_READS: none - execute the assigned command` is acceptable, but `CONTEXT_AREA` must still name the owned command, output file, or working directory."
        : " For code/repo work, `FIRST_READS` must name the first files, tests, docs, or narrow searches the worker should use instead of saying to inspect everything.";
    return
        "\n\nEvery `Worker N` section must include an Erasmus context contract with these exact parseable lines:\n"
        "CONTEXT_AREA: <specific files, modules, commands, output paths, or UI/runtime area this worker should look at first>\n"
        "DO_NOT_INSPECT: <directories, logs, generated files, unrelated modules, or `none` if no extra exclusions>\n"
        "FIRST_READS: <ordered first files/searches/tools, or none only for exact no-repo command lanes>\n"
        "TOOL_HINTS: <concrete tools or commands likely to save tokens, e.g. rg, focused test, app harness, DAB, run_with_digest>\n"
        "TOKEN_TIP: <one short instruction for limiting context and avoiding broad rediscovery>\n"
        "VERIFICATION: <focused check the worker should run or observable artifact it must produce>\n"
        "TOOL_IDEA: <optional helper/tool improvement if one would materially reduce repeated work>\n"
        "Reject broad placeholders like `whole repo`, `project root`, `TBD`, or `TODO` in these fields."
        + exact_note + " Subworkers inherit the parent worker's contract unless their subworker section gives a narrower one.";
}

} // anonymous namespace

namespace team_app {

std::string buildOriginalTaskBlock(const TeamWorkflowState& wf) {
    return "Original task:\n" + wf.current_task_utf8 + buildProjectAndEnvironmentContext(wf);
}

std::string readOnlyReviewRules() {
    return
        "This is a read-only review turn. Do not edit files, do not run build/test commands, "
        "do not change plans directly, and do not claim execution work happened in this turn. "
        "If a quick check is necessary, keep it read-only and minimal.";
}

std::string targetedVerificationReviewRules() {
    return
        "This is an execution-capable review turn. You may run targeted read, build, test, and verification commands, "
        "and you may inspect files directly before deciding. Do not rewrite the implementation during review. "
        "If verification finds a real blocker, return a concrete revision request instead of silently fixing the work yourself.";
}

std::string buildInitialPlanningPrompt(const TeamWorkflowState& wf) {
    if (wf.run_mode == TeamRunMode::Agent) {
        return
            "You are Wizard Erasmus in Team App agent mode. "
            "You are the only execution agent for this run. Create a short, directly actionable plan for yourself. "
            "Do not split the work into teams, workers, or future delegation. "
            "Timebox reconnaissance aggressively: inspect only the minimum needed to name the exact edit and the exact verification. "
            + taskInterpretationGuidance() + " "
            "This is the planning stage only: do not execute the task yet and do not claim the work is already complete.\n\n"
            "Task:\n" + wf.current_task_utf8 + buildProjectAndEnvironmentContext(wf);
    }
    if (wf.run_mode == TeamRunMode::Simple) {
        return
            "You are Wizard Erasmus, working with Fenrus in Team App simple mode. "
            "Create a concrete plan for the task without splitting it into worker or subworker assignments. "
            "Do not divide the plan for future delegation. Keep it directly actionable for one executor to carry out. "
            "Timebox reconnaissance aggressively: inspect only the minimum needed to produce a safe, workable plan in this response. "
            "This task is intentionally small, so stop after one or two quick reads once you can name the exact edit and the exact verification command. "
            "If the Local environment note already names the valid build or test tree, treat it as authoritative and do not spend extra turns rediscovering it. "
            + taskInterpretationGuidance() + " "
            "Do not ask for permission; proceed directly. "
            "This is the planning stage only: do not execute the task yet and do not claim the work is already complete.\n\n"
            "Task:\n" + wf.current_task_utf8 + buildProjectAndEnvironmentContext(wf);
    }

    const std::string operational_guidance = isExactCommandOperationalTask(wf)
        ? "This task already gives exact commands, ownership, and outputs. Do not use extra skills, memory passes, or repo archaeology. Translate the supplied mapping into the required worker plan and stop. "
          "Preserve the exact worker count and worker-to-command mapping. For independent per-worker command/output lanes, do not invent serial dependencies; write `Dependencies: none` unless the task explicitly names an upstream worker dependency. "
        : std::string{};

    return
        "You are Wizard Erasmus, leading a small software team in Team App. "
        "Create a concrete team plan for Full mode. "
        "Start with `WORKER_COUNT: <1-7>`. Full mode always requires at least one worker lane, beginning with `Worker 1`, while Fenrus remains the blocking reviewer. "
        "Do not switch to solo or peer composition in Full mode. "
        "Provide exactly that many non-overlapping worker assignments using headings `Worker 1` through `Worker 7` only as needed. "
        "If the task already names worker-specific commands, output paths, or ownership, preserve that mapping exactly instead of redistributing the work. "
        "If the user explicitly wants different workers, perspectives, voices, or turn-taking contributions, preserve that structure even when the execution is intentionally serial. "
        "For ordered shared-file writing, repeat the exact target file in every worker section and add `Dependencies:` lines so Worker 2 depends on Worker 1, Worker 3 on Worker 2, and so on. "
        "Prefer one worker for narrow or sequential tasks so Erasmus can keep the global picture while Worker 1 stays deep in execution context. "
        "Use more workers only when the decomposition is real and the extra coordination cost is justified. "
        "If one worker depends on another, name that explicitly inside the worker section with a `Dependencies:` line that references the upstream lane, for example `Worker-1` or `Worker 1`, instead of pretending the work is fully parallel. "
        "Timebox reconnaissance aggressively: inspect only the minimum needed to split the work safely, then produce the first workable plan in this response. "
        "Do not keep exploring once you can name the execution shape; push deeper investigation into the later execution step. "
        + operational_guidance
        + workerContextContractPlanningRules(isExactCommandOperationalTask(wf)) + "\n\n"
        + taskInterpretationGuidance() + " "
        "Do not ask for permission; proceed directly. "
        "This is the planning stage only: do not execute the task yet and do not claim the work is already complete.\n\n"
        "Task:\n" + wf.current_task_utf8 + buildProjectAndEnvironmentContext(wf);
}

std::string buildPlanRevisionPrompt(const TeamWorkflowState& wf) {
    if (wf.run_mode == TeamRunMode::Simple) {
        return
            "Fenrus reviewed your plan and requested revisions. "
            "Adjust the plan accordingly, keep it directly executable by one person, and do not split it into worker or subworker assignments.\n\n"
            "This is the only revision pass Team App expects for a small simple-mode task, so tighten the plan decisively instead of reopening discovery.\n"
            "Treat the Local environment note as authoritative for local build or test commands unless you found direct contradictory evidence.\n\n"
            "Return the revised plan in this response; do not continue broad repo exploration here.\n\n"
            "Fenrus review:\n" + wf.fenrus_history + "\n\nCurrent plan:\n" + wf.erasmus_plan +
            buildProjectAndEnvironmentContext(wf);
    }

    const std::string operational_guidance = isExactCommandOperationalTask(wf)
        ? "This is an exact-command operational task. Keep the rewrite minimal, preserve the supplied worker-to-command mapping, and do not reopen repo reconnaissance or skill selection. "
          "For independent per-worker command/output lanes, use `Dependencies: none` instead of serial dependencies unless the original task explicitly states a dependency. "
        : std::string{};

    return
        "Fenrus reviewed your plan and requested revisions. "
        "Adjust the plan accordingly, keep a concrete worker split, and preserve an explicit `WORKER_COUNT: <1-7>` line. "
        "If the task is narrower or more sequential than your first draft assumed, reduce the worker count instead of padding the plan with weak lanes. "
        "But if the user explicitly requested different workers, perspectives, voices, or turn-taking contributions, keep that intentional structure unless it is plainly redundant. "
        "If the Local environment note names a fixable repo or runtime blocker, fold that fix into one worker's owned execution scope and verification instead of returning another discovery-only plan.\n\n"
        + operational_guidance +
        workerContextContractPlanningRules(isExactCommandOperationalTask(wf)) +
        "\n\n"
        "Return the revised plan in this response; do not continue broad repo exploration here.\n\n"
        "Fenrus review:\n" + wf.fenrus_history + "\n\nCurrent plan:\n" + wf.erasmus_plan +
        buildProjectAndEnvironmentContext(wf);
}

std::string buildSimpleExecutionPrompt(const TeamWorkflowState& wf) {
    return
        "You are " + promptIdentityForAgent(wf.simple_execution_agent) + " inside Wizard Team App simple mode. "
        "Execute the task directly using the agreed plan. "
        "Work end-to-end, make the necessary changes, and report only concrete completed results and direct verification. "
        "Do not invent extra delegation. Expect supervision notes from " + wf.simple_supervisor_agent + " if adjustments are needed.\n\n"
        + buildOriginalTaskBlock(wf) + "\n\n"
        "Agreed plan:\n" + wf.erasmus_plan +
        buildOptionalEranaAdvisory(wf, { "task", "plan" });
}

std::string buildAgentExecutionPrompt(const TeamWorkflowState& wf) {
    return
        "You are Wizard Erasmus inside Wizard Team App agent mode. "
        "Execute the task directly yourself. "
        "Work end-to-end, make the necessary changes, and report only concrete completed results and direct verification. "
        "Do not invent extra delegation or refer to a separate reviewer.\n\n"
        + buildOriginalTaskBlock(wf) + "\n\n"
        "Agreed plan:\n" + wf.erasmus_plan +
        buildOptionalEranaAdvisory(wf, { "task", "plan" });
}

std::string buildSimpleValidationPrompt(const TeamWorkflowState& wf,
                                        const std::string& executor_id,
                                        const std::string& result) {
    return
        "You are " + promptIdentityForAgent(wf.simple_supervisor_agent) + " in Wizard Team App simple mode. "
        "Validate the executor's result against the original task and the agreed plan.\n\n"
        + buildOriginalTaskBlock(wf) + "\n\n"
        "Agreed plan:\n" + wf.erasmus_plan + "\n\n"
        "Executor result from " + executor_id + ":\n" + result +
        "\n\nWhen the task involves files or code in the target project, independently inspect the relevant artifacts before deciding. "
        "Say what you directly checked. Rate the result, note real risks, and end with VERDICT: PASS, PASS WITH NOTES, or FAIL. "
        "Use VERDICT: FAIL only when the current run must be revised before it can finish. "
        "If the current run is acceptable to finish but you found concrete next work that should continue automatically, add exactly one line "
        "FOLLOW_UP: <self-contained next task>. Otherwise add FOLLOW_UP: NONE." +
        buildOptionalEranaAdvisory(wf, { "task", "plan" });
}

std::string buildFenrusPlanReviewPrompt(const TeamWorkflowState& wf) {
    std::string erana_advisory = buildOptionalEranaAdvisory(wf, { "task", "plan" });
    if (wf.run_mode == TeamRunMode::Simple) {
        return
            "You are Fenrus, reviewing Erasmus's simple-mode plan. "
            "Call out concrete flaws. Decide whether the plan should execute now or must be revised first. "
            "Do not ask for worker or subworker breakdowns; the plan should stay directly executable by one person. "
            "For a tiny or comment-only task, prefer DECISION: EXECUTE as soon as the plan names the exact edit point and a scoped verification command. "
            "Request DECISION: REVISE only for a concrete blocker that would likely make execution fail or validate the wrong thing. "
            "Start with the highest-risk assumptions you can verify quickly. If that is not enough for a clear decision, do at most one more narrow read-only check, then decide. Do not re-audit the whole repository before answering. "
            + readOnlyReviewRules() + " "
            "End with exactly one line: DECISION: EXECUTE or DECISION: REVISE.\n\n"
            + buildOriginalTaskBlock(wf) + "\n\n"
            "Plan:\n" + wf.erasmus_plan +
            erana_advisory;
    }

    const std::string operational_guidance = isExactCommandOperationalTask(wf)
        ? "This is a bounded operational review with exact commands already supplied. Do not do a memory pass, skill selection, or repo archaeology. If the mapping, ownership, verification passes, and cleanup are intact, prefer DECISION: EXECUTE immediately. "
          "Do not request DECISION: REVISE solely because independent exact-command lanes have `Dependencies: none`, or because harmless dependency labels are present while the exact supplied worker-to-command mapping is preserved. "
        : std::string{};

    return
        "You are Fenrus, reviewing Erasmus's team plan. "
        "You are the sole blocking reviewer for this plan. Erasmus is the execution manager, but you hold the authority to approve or block the implementation structure. "
        "Check whether `WORKER_COUNT` matches the actual number of worker sections and whether the split is justified by real parallelism. "
        "If the task is mostly sequential, prefer fewer workers instead of decorative parallelism. "
        "But when the user explicitly asks for different workers, perspectives, speakers, roles, story/dialog lines, or turn-taking contributions, that intentional structure can still be justified even if the execution is serial. Do not collapse that kind of user-requested staging just because later workers depend on earlier output. "
        "For such ordered creative writing tasks, do not request DECISION: REVISE solely because later worker sections lack `Dependencies:` labels when the requested order, file target, and one-contribution-per-worker ownership are otherwise clear. "
        "For software, runtime, repository, or other coordination work, verify that worker dependencies are explicitly named with a `Dependencies:` line if one lane depends on another; accept either `Worker-1` or `Worker 1` notation when the referenced lane is unambiguous. "
        "If the plan already gives clear ownership for a fixable repo or runtime defect, prefer DECISION: EXECUTE and let execution fix it. Request DECISION: REVISE only when ownership or verification for that blocker is still missing. "
        "Reject plans whose worker sections lack the required Erasmus context contract lines (`CONTEXT_AREA`, `DO_NOT_INSPECT`, `FIRST_READS`, `TOOL_HINTS`, `TOKEN_TIP`, `VERIFICATION`) or use broad placeholders like `whole repo`, except exact-command/no-repo lanes that name concrete commands or output files. "
        "Start with the highest-risk assumptions you can verify quickly. If that is not enough for a clear decision, do one more narrow read-only check, then decide. Do not re-audit the whole repository before answering. "
        + operational_guidance
        + readOnlyReviewRules() + " "
        "End with exactly one line: DECISION: EXECUTE or DECISION: REVISE.\n\n"
        + buildOriginalTaskBlock(wf) + "\n\n"
        "Plan:\n" + wf.erasmus_plan +
        erana_advisory;
}

std::string buildPlanRecoveryPrompt(const TeamWorkflowState& wf) {
    std::string erana_advisory = buildOptionalEranaAdvisory(wf, { "task", "plan" });
    if (wf.run_mode == TeamRunMode::Simple) {
        return
            "Fenrus reviewed your plan and requested revisions. "
            "Previous revision rounds did not resolve the concerns, so rewrite the plan from scratch instead of patching the last draft. "
            "Keep it directly executable by one person, explicitly name the highest-risk assumptions that were underdefined, "
            "and replace the prior plan with a tighter version that addresses them directly.\n\n"
            "Return the replacement plan in this response; do not continue broad repo exploration here.\n\n"
            "Fenrus review history:\n" + wf.fenrus_history + "\n\nCurrent plan:\n" + wf.erasmus_plan +
            buildProjectAndEnvironmentContext(wf) +
            erana_advisory;
    }

    return
        "Fenrus reviewed your plan and requested revisions. "
        "Previous revision rounds did not resolve the concerns, so rewrite the team plan from scratch instead of patching the last draft. "
        "Keep an explicit `WORKER_COUNT: <1-7>` line, start with a short 'Highest-risk seams' section naming the boundaries or dependencies that were underdefined, "
        "then give a full replacement split that resolves them concretely."
        + workerContextContractPlanningRules(isExactCommandOperationalTask(wf)) + "\n\n"
        "Return the replacement plan in this response; do not continue broad repo exploration here.\n\n"
        "Fenrus review history:\n" + wf.fenrus_history + "\n\nCurrent plan:\n" + wf.erasmus_plan +
        buildProjectAndEnvironmentContext(wf) +
        erana_advisory;
}

std::string buildLaneStateBlockForWorker(const TeamWorkflowState& wf, const std::string& worker_id) {
    return laneStateBlock(findLaneState(wf, worker_id));
}

std::string buildWorkerSubplanReviewPrompt(const TeamWorkflowState& wf,
                                           const std::string& worker_id,
                                           const std::string& reviewer_id) {
    auto it = wf.worker_subplan_states.find(worker_id);
    if (it == wf.worker_subplan_states.end()) {
        return {};
    }
    std::string erana_advisory = buildOptionalEranaAdvisory(wf, { "task", worker_id });
    const std::string lane_state = buildLaneStateBlockForWorker(wf, worker_id);

    if (reviewer_id == "erasmus") {
        return
            "You are Wizard Erasmus, reviewing " + worker_id + "'s sub-plan. "
            "This is an advisory review only. Fenrus is the blocking reviewer, but you still protect the global plan and dependency structure. "
            "Decide whether the worker should execute directly or delegate to 1-3 subworkers, and whether that structure is concrete enough to execute. "
            "If the Local environment note or review evidence identifies a concrete repo or runtime defect that belongs in execution, prefer approval when the sub-plan gives one subworker clear ownership and verification for fixing it. "
            "Treat `EXECUTION_MODE: DIRECT` as valid when the assignment is narrow or sequential; do not force subworkers unless they materially help. "
            "Start with the highest-risk gap you can verify quickly. If that is not enough for a clear decision, do one more narrow read-only check, then decide. Do not re-research the whole repository here. "
            "Call out missing coverage, overlap, or weak verification. " + readOnlyReviewRules() + " "
            "End with exactly one line: DECISION: APPROVE or DECISION: REVISE.\n\n"
            + buildOriginalTaskBlock(wf) + "\n\n"
            "Worker assignment:\n" + it->second.assignment + "\n\n"
            + lane_state + "\n\n"
            "Worker sub-plan:\n" + it->second.plan +
            erana_advisory;
    }

    if (reviewer_id == "fenrus") {
        return
            "You are Fenrus, reviewing " + worker_id + "'s execution contract. "
            "You are the sole blocking reviewer for this contract before execution. "
            "Decide whether the worker should execute directly or delegate to 1-3 subworkers, and whether that structure is concrete enough to execute. "
            "If the Local environment note or review evidence identifies a concrete repo or runtime defect that belongs in execution, prefer approval when the sub-plan gives one subworker clear ownership and verification for fixing it. "
            "Treat `EXECUTION_MODE: DIRECT` as valid when the assignment is narrow or sequential; do not force subworkers unless they materially help. "
            "Start with the highest-risk implementation gap you can verify quickly. If that is not enough for a clear decision, do one more narrow read-only check, then decide. Do not re-research the whole repository here. "
            "Call out missing coverage, overlap, or weak verification. " + readOnlyReviewRules() + " "
            "End with exactly one line: DECISION: APPROVE or DECISION: REVISE.\n\n"
            + buildOriginalTaskBlock(wf) + "\n\n"
            "Worker assignment:\n" + it->second.assignment + "\n\n"
            + lane_state + "\n\n"
            "Worker execution contract:\n" + it->second.plan +
            erana_advisory;
    }

    return {};
}

std::string buildCompletionReviewPrompt(const TeamWorkflowState& wf,
                                        const std::string& subject_id,
                                        const std::string& reviewer_id,
                                        const CompletionReviewState* review_state) {
    auto result_it = wf.last_completed_response.find(subject_id);
    if (result_it == wf.last_completed_response.end()) {
        return {};
    }

    if (isSubworkerId(subject_id)) {
        std::string primary_reviewer = review_state ? review_state->primary_reviewer : parentWorkerIdForSubworker(subject_id);
        if (reviewer_id != primary_reviewer || primary_reviewer.empty()) {
            return {};
        }

        auto plan_it = wf.worker_subplan_states.find(primary_reviewer);
        std::string assignment = plan_it == wf.worker_subplan_states.end() ? std::string{} : plan_it->second.assignment;
        std::string plan = plan_it == wf.worker_subplan_states.end() ? std::string{} : plan_it->second.plan;
        int subworker_index = 0;
        if (size_t dash = subject_id.rfind('-'); dash != std::string::npos) {
            subworker_index = std::max(0, std::atoi(subject_id.substr(dash + 1).c_str()));
        }
        std::string section = (plan_it == wf.worker_subplan_states.end() || subworker_index <= 0)
            ? std::string{}
            : extractSubworkerSection(plan_it->second.plan, subworker_index);
        std::string erana_advisory =
            buildOptionalEranaAdvisory(wf, { "task", primary_reviewer, subject_id });
        const std::string lane_state = buildLaneStateBlockForWorker(wf, primary_reviewer);

        return
            "You are " + promptIdentityForAgent(primary_reviewer) + " inside Wizard Team App. "
            "Review the completed result from " + subject_id + ". "
            "Decide whether it is ready to accept or must be improved before you continue. "
            "Start with the single highest-risk gap you can verify quickly. "
            "Do not approve it merely because the subworker returned text; require a concrete completed artifact or a direct verification you can defend. "
            + targetedVerificationReviewRules() + " "
            "End with exactly one line: DECISION: APPROVE or DECISION: REVISE.\n\n"
            + buildOriginalTaskBlock(wf) + "\n\n"
            "Your assignment from Erasmus:\n" + assignment + "\n\n"
            "Approved worker sub-plan:\n" + plan + "\n\n"
            + lane_state + "\n\n"
            "Subworker section:\n" + section + "\n\n"
            "Completed result from " + subject_id + ":\n" + result_it->second +
            erana_advisory;
    }

    if (!isPrimaryWorkerId(subject_id)) {
        return {};
    }

    auto plan_it = wf.worker_subplan_states.find(subject_id);
    std::string assignment = plan_it == wf.worker_subplan_states.end() ? std::string{} : plan_it->second.assignment;
    std::string plan = plan_it == wf.worker_subplan_states.end() ? std::string{} : plan_it->second.plan;
    std::string erana_advisory = buildOptionalEranaAdvisory(wf, { "task", subject_id });
    const std::string lane_state = buildLaneStateBlockForWorker(wf, subject_id);

    if (reviewer_id == "erasmus") {
        return
            "You are Wizard Erasmus, reviewing " + subject_id + "'s completed execution result. "
            "This is an advisory review only. Fenrus is the sole blocking reviewer for worker completion acceptance. "
            "Decide whether the worker should move to synthesis or must be improved first. "
            "Start with the highest-risk gap you can verify quickly. "
            "Do not approve it merely because the worker returned text; require a concrete completed artifact or a direct verification you can defend. "
            "If the owned artifact already exists and your narrow verification shows the worker completed their assigned operational step, prefer DECISION: APPROVE instead of forcing a rerun just because the summary omitted metadata that Erasmus can verify directly. "
            + targetedVerificationReviewRules() + " "
            "End with exactly one line: DECISION: APPROVE or DECISION: REVISE.\n\n"
            + buildOriginalTaskBlock(wf) + "\n\n"
            "Worker assignment:\n" + assignment + "\n\n"
            "Approved worker execution contract:\n" + plan + "\n\n"
            + lane_state + "\n\n"
            "Completed worker result:\n" + result_it->second +
            erana_advisory;
    }

    if (reviewer_id == "fenrus" && review_state) {
        return
            "You are Fenrus, reviewing " + subject_id + "'s completed execution result. "
            "You are the sole blocking reviewer for worker completion acceptance. "
            "Decide whether the team should move to synthesis or if this worker must improve their result. "
            "Start with the highest-risk gap you can verify quickly. "
            "Do not approve it merely because the worker returned text; require a concrete completed artifact or a direct verification you can defend. "
            "If the owned artifact already exists and your direct verification shows the worker completed their assigned operational step, prefer DECISION: APPROVE instead of demanding another full rerun for missing summary polish or metadata that Erasmus can verify directly. "
            + targetedVerificationReviewRules() + " "
            "End with exactly one line: DECISION: APPROVE or DECISION: REVISE.\n\n"
            + buildOriginalTaskBlock(wf) + "\n\n"
            "Worker assignment:\n" + assignment + "\n\n"
            "Approved worker execution contract:\n" + plan + "\n\n"
            + lane_state + "\n\n"
            "Completed worker result:\n" + result_it->second +
            erana_advisory;
    }

    return {};
}

std::string buildWorkerResultsSummary(const TeamWorkflowState& wf) {
    std::ostringstream outputs;
    for (const auto& worker : workerIdsForCount(wf.active_worker_count)) {
        auto it = wf.last_completed_response.find(worker);
        outputs << "=== " << worker << " ===\n"
                << (it != wf.last_completed_response.end() ? it->second : std::string{}) << "\n\n";
    }
    return outputs.str();
}

bool isOperationalCoordinationOnlyTask(const TeamWorkflowState& wf) {
    const std::string lower = toLowerCopy(wf.current_task_utf8);
    return lower.find("operational coordination only") != std::string::npos &&
           lower.find("keep this exact mapping") != std::string::npos;
}

std::string buildFinalSynthesisPrompt(const TeamWorkflowState& wf) {
    std::string erana_advisory = buildOptionalEranaAdvisory(wf, { "task", "synthesis" });
    if (isOperationalCoordinationOnlyTask(wf)) {
        return
            "You are Wizard Erasmus. Produce one short final delivery summary for the user.\n\n"
            + buildOriginalTaskBlock(wf) + "\n\n"
            "Recovered worker facts:\n" + buildWorkerResultsSummary(wf) +
            "\nKeep the answer compact. Preserve the exact worker-to-file mapping. "
            "Do not inspect the repo, do not broaden scope, and do not restate the full plan. "
            "State only what completed, whether the two verification passes and cleanup succeeded, "
            "and the final per-file facts the workers reported. "
            "Only mention a residual risk if it is concrete and supported by the worker outputs." +
            erana_advisory;
    }
    return
        "You are Wizard Erasmus. Synthesize the worker results into one concise delivery summary.\n\n"
        + buildOriginalTaskBlock(wf) + "\n\n"
        "Worker results:\n" + buildWorkerResultsSummary(wf) +
        "\nState what was completed, what remains risky, and what the user should know next. "
        "Only claim facts supported by the worker outputs. Do not introduce extra requirements or unsupported verification claims." +
        erana_advisory;
}

std::string buildFinalValidationPrompt(const TeamWorkflowState& wf, const std::string& synthesis) {
    std::string erana_advisory = buildOptionalEranaAdvisory(wf, { "task", "synthesis" });
    if (isOperationalCoordinationOnlyTask(wf)) {
        return
            "You are Fenrus. Validate the final operational result against the exact mapping and the recovered worker facts.\n\n"
            + buildOriginalTaskBlock(wf) + "\n\n"
            "Erasmus synthesis:\n" + synthesis + "\n\n"
            "Recovered worker facts:\n" + buildWorkerResultsSummary(wf) +
            "\nDo not inspect the repo or expand the task. Check only whether the exact worker-to-file mapping held, "
            "the two verification passes happened, cleanup of `timed_writer.py` happened, and the final summary stays grounded in the worker facts. "
            "Say what you directly checked, keep it brief, and end with VERDICT: PASS, PASS WITH NOTES, or FAIL. "
            "If the run is acceptable to finish, add FOLLOW_UP: NONE unless there is one concrete next task that should automatically continue." +
            erana_advisory;
    }
    return
        "You are Fenrus. Validate the final result against the original task and the worker outputs.\n\n"
        + buildOriginalTaskBlock(wf) + "\n\n"
        "Erasmus synthesis:\n" + synthesis + "\n\n"
        "Worker outputs:\n" + buildWorkerResultsSummary(wf) +
        "\nWhen the task involves files or code in the target project, independently inspect the relevant artifacts before deciding. "
        + targetedVerificationReviewRules() + " "
        "Say what you directly checked. Rate the result, note real risks, and end with VERDICT: PASS, PASS WITH NOTES, or FAIL. "
        "Use VERDICT: FAIL only when the current run must be revised before it can finish. "
        "If the current run is acceptable to finish but you found concrete next work that should continue automatically, add exactly one line "
        "FOLLOW_UP: <self-contained next task>. Otherwise add FOLLOW_UP: NONE." +
        erana_advisory;
}

std::string buildValidationReworkPrompt(const TeamWorkflowState& wf,
                                        const std::string& agent_id,
                                        const std::string& latest_result,
                                        const std::string& validation_feedback) {
    const bool full_mode = wf.run_mode == TeamRunMode::Full;
    const std::string agent_identity = promptIdentityForAgent(agent_id);
    const std::vector<std::string> advisory_scopes =
        full_mode ? std::vector<std::string>{ "task", "synthesis", agent_id }
                  : std::vector<std::string>{ "task", agent_id };
    const std::string advisory = buildOptionalEranaAdvisory(wf, advisory_scopes);
    const std::string lane_state = isPrimaryWorkerId(agent_id)
        ? buildLaneStateBlockForWorker(wf, agent_id) + "\n\n"
        : std::string{};

    if (full_mode) {
        return
            "You are " + agent_identity + " inside Wizard Team App. "
            "Fenrus rejected the current final synthesis, so the run is reopening for correction. "
            "Revise the synthesis using the validation feedback below. "
            "If the feedback exposes missing or weak worker output, issue the minimum necessary corrective work through the normal team workflow before returning a revised synthesis. "
            "Do not ignore the validation findings or simply restate the previous answer.\n\n"
            + buildOriginalTaskBlock(wf) + "\n\n"
            "Previous synthesis:\n" + latest_result + "\n\n"
            "Worker outputs:\n" + buildWorkerResultsSummary(wf) + "\n\n"
            "Fenrus validation feedback:\n" + validation_feedback + advisory;
    }

    return
        "You are " + agent_identity + " inside Wizard Team App. "
        "Fenrus rejected the current final result, so you need to improve the work before the run can finish. "
        "Use the validation feedback below to correct the result directly, re-check the relevant files or outputs, and return one revised final result. "
        "Do not only describe what you would change; actually produce the corrected result.\n\n"
        + buildOriginalTaskBlock(wf) + "\n\n"
        + lane_state +
        "Previous result:\n" + latest_result + "\n\n"
        "Fenrus validation feedback:\n" + validation_feedback + advisory;
}

std::string buildOptionalEranaAdvisory(const TeamWorkflowState& wf,
                                       const std::vector<std::string>& scopes) {
    if (!wf.erana_enabled) return {};
    std::vector<std::string> ordered_scopes;
    for (const auto& scope : scopes) {
        appendUniqueScope(ordered_scopes, scope);
    }

    std::ostringstream out;
    bool wrote_any = false;
    for (const auto& scope : ordered_scopes) {
        auto it = wf.erana_advice_by_scope.find(scope);
        if (it == wf.erana_advice_by_scope.end()) {
            continue;
        }
        std::string text = trimCopy(it->second);
        if (text.empty()) {
            continue;
        }
        if (!wrote_any) {
            out << "\n\nOptional Erana advisory:\n";
            wrote_any = true;
        }
        out << "- " << eranaScopeLabel(scope) << ": " << text << "\n";
    }
    if (wrote_any) {
        out << "Treat this as optional context, not a blocking directive. "
               "Adopt it only if it improves the work; if you do adopt it, mention that briefly in your next response.";
    }
    return out.str();
}

namespace {

bool envFlagOne(const char* name) {
    const char* raw = std::getenv(name);
    if (raw == nullptr) return false;
    std::string v(raw);
    while (!v.empty() && (v.back() == ' ' || v.back() == '\t' || v.back() == '\r' || v.back() == '\n')) v.pop_back();
    return v == "1";
}

} // namespace

bool isFenrusBypassEnabled() {
    return envFlagOne("WIZARD_TEAM_APP_FENRUS_BYPASS");
}

bool isPlanStructurallyValid(const std::string& plan) {
    if (plan.empty()) return false;

    // Reject unresolved markers in the plan body.
    auto containsCaseSensitive = [](const std::string& haystack, const std::string& needle) -> bool {
        return haystack.find(needle) != std::string::npos;
    };
    if (containsCaseSensitive(plan, "TODO:") || containsCaseSensitive(plan, "FIXME:")) {
        return false;
    }

    // WORKER_COUNT: <1-7> on a single line.
    bool worker_count_ok = false;
    {
        std::size_t pos = 0;
        while (pos < plan.size()) {
            std::size_t nl = plan.find('\n', pos);
            std::string line = plan.substr(pos, (nl == std::string::npos ? plan.size() : nl) - pos);
            // Trim leading whitespace.
            std::size_t i = 0;
            while (i < line.size() && (line[i] == ' ' || line[i] == '\t')) ++i;
            if (i + 14 <= line.size() && line.compare(i, 14, "WORKER_COUNT: ") == 0) {
                std::size_t j = i + 14;
                // Skip optional opening '<' for placeholder forms; reject those.
                if (j < line.size() && (line[j] == '<' || line[j] == '?')) return false;
                // Read digits.
                int n = 0;
                bool any_digit = false;
                while (j < line.size() && line[j] >= '0' && line[j] <= '9') {
                    n = n * 10 + (line[j] - '0');
                    any_digit = true;
                    ++j;
                    if (n > 99) return false;
                }
                if (any_digit && n >= 1 && n <= 7) {
                    worker_count_ok = true;
                    break;
                }
                return false;
            }
            if (nl == std::string::npos) break;
            pos = nl + 1;
        }
    }
    if (!worker_count_ok) return false;

    // Worker 1: marker (case-insensitive, allow "Worker-1:" too).
    auto containsCaseInsensitive = [](const std::string& haystack, const std::string& needle) -> bool {
        if (needle.size() > haystack.size()) return false;
        for (std::size_t i = 0; i + needle.size() <= haystack.size(); ++i) {
            bool match = true;
            for (std::size_t k = 0; k < needle.size(); ++k) {
                char a = haystack[i + k];
                char b = needle[k];
                if (a >= 'A' && a <= 'Z') a = static_cast<char>(a - 'A' + 'a');
                if (b >= 'A' && b <= 'Z') b = static_cast<char>(b - 'A' + 'a');
                if (a != b) { match = false; break; }
            }
            if (match) return true;
        }
        return false;
    };
    if (!(containsCaseInsensitive(plan, "Worker 1:") || containsCaseInsensitive(plan, "Worker-1:"))) {
        return false;
    }

    const int declared_worker_count = parsePlannedWorkerCount(plan);
    if (declared_worker_count <= 0) {
        return false;
    }
    for (int index = 1; index <= declared_worker_count; ++index) {
        const std::string worker_id = "worker-" + std::to_string(index);
        const std::string section = extractWorkerSection(plan, index);
        if (trimCopy(section).empty()) {
            return false;
        }
        const AgentContextContract contract = parseAgentContextContract(section);
        if (!agentContextContractIssues(contract, worker_id, false).empty()) {
            return false;
        }
    }

    return true;
}

} // namespace team_app
