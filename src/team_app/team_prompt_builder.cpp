// Platform-neutral prompt construction for the team workflow.
// All public functions are pure: they read TeamWorkflowState and produce strings.

#include "team_prompt_builder.h"
#include "team_types.h"

#include <algorithm>
#include <sstream>
#include <string>

namespace {

std::string displayNameUtf8(const std::string& agent_id) {
    using namespace team_app;
    if (agent_id == "erasmus") return "Erasmus";
    if (agent_id == "fenrus") return "Fenrus";
    if (agent_id == kEranaId) return "Erana";
    if (startsWith(agent_id, "worker-")) {
        auto sub = agent_id.find("-subworker-");
        if (sub == std::string::npos) {
            return "Worker " + agent_id.substr(7);
        }
        return "Subworker " + agent_id.substr(7, sub - 7) + "." + agent_id.substr(sub + 11);
    }
    return agent_id;
}

std::string eranaScopeLabel(const std::string& scope) {
    if (scope == "task") return "Task warm-up";
    if (scope == "plan") return "Plan";
    if (scope == "synthesis") return "Synthesis";
    return displayNameUtf8(scope);
}

} // anonymous namespace

namespace team_app {

std::string readOnlyReviewRules() {
    return
        "This is a read-only review turn. Do not edit files, do not run build/test commands, "
        "do not change plans directly, and do not claim execution work happened in this turn. "
        "If a quick check is necessary, keep it read-only and minimal.";
}

std::string buildFenrusPlanReviewPrompt(const TeamWorkflowState& wf) {
    std::string erana_advisory = buildOptionalEranaAdvisory(wf, { "task", "plan" });
    if (wf.run_mode == TeamRunMode::Simple) {
        return
            "You are Fenrus, reviewing Erasmus's simple-mode plan. "
            "Call out concrete flaws. Decide whether the plan should execute now or must be revised first. "
            "Do not ask for worker or subworker breakdowns; the plan should stay directly executable by one person. "
            "Start with the highest-risk assumptions you can verify quickly. If that is not enough for a clear decision, do one more narrow read-only check, then decide. Do not re-audit the whole repository before answering. "
            + readOnlyReviewRules() + " "
            "End with exactly one line: DECISION: EXECUTE or DECISION: REVISE.\n\n"
            "Original task:\n" + wf.current_task_utf8 + "\n\n"
            "Plan:\n" + wf.erasmus_plan +
            erana_advisory;
    }

    return
        "You are Fenrus, reviewing Erasmus's team plan. "
        "Call out concrete flaws. Decide whether the plan should execute now or must be revised first. "
        "Start with the highest-risk assumptions you can verify quickly. If that is not enough for a clear decision, do one more narrow read-only check, then decide. Do not re-audit the whole repository before answering. "
        + readOnlyReviewRules() + " "
        "End with exactly one line: DECISION: EXECUTE or DECISION: REVISE.\n\n"
        "Original task:\n" + wf.current_task_utf8 + "\n\n"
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
            erana_advisory;
    }

    return
        "Fenrus reviewed your plan and requested revisions. "
        "Previous revision rounds did not resolve the concerns, so rewrite the team plan from scratch instead of patching the last draft. "
        "Keep exactly three worker assignments, start with a short 'Highest-risk seams' section naming the boundaries or dependencies that were underdefined, "
        "then give a full replacement split that resolves them concretely.\n\n"
        "Return the replacement plan in this response; do not continue broad repo exploration here.\n\n"
        "Fenrus review history:\n" + wf.fenrus_history + "\n\nCurrent plan:\n" + wf.erasmus_plan +
        erana_advisory;
}

std::string buildWorkerSubplanReviewPrompt(const TeamWorkflowState& wf,
                                           const std::string& worker_id,
                                           const std::string& reviewer_id) {
    auto it = wf.worker_subplan_states.find(worker_id);
    if (it == wf.worker_subplan_states.end()) {
        return {};
    }
    std::string erana_advisory = buildOptionalEranaAdvisory(wf, { "task", worker_id });

    if (reviewer_id == "erasmus") {
        return
            "You are Wizard Erasmus, reviewing " + worker_id + "'s sub-plan. "
            "Decide whether the worker's three-way delegation is concrete enough to execute. "
            "Start with the highest-risk gap you can verify quickly. If that is not enough for a clear decision, do one more narrow read-only check, then decide. Do not re-research the whole repository here. "
            "Call out missing coverage, overlap, or weak verification. " + readOnlyReviewRules() + " "
            "End with exactly one line: DECISION: APPROVE or DECISION: REVISE.\n\n"
            "Original task:\n" + wf.current_task_utf8 + "\n\n"
            "Worker assignment:\n" + it->second.assignment + "\n\n"
            "Worker sub-plan:\n" + it->second.plan +
            erana_advisory;
    }

    if (reviewer_id == "fenrus") {
        return
            "You are Fenrus, reviewing " + worker_id + "'s sub-plan. "
            "Decide whether the worker's three-way delegation is concrete enough to execute. "
            "Start with the highest-risk implementation gap you can verify quickly. If that is not enough for a clear decision, do one more narrow read-only check, then decide. Do not re-research the whole repository here. "
            "Call out missing coverage, overlap, or weak verification. " + readOnlyReviewRules() + " "
            "End with exactly one line: DECISION: APPROVE or DECISION: REVISE.\n\n"
            "Original task:\n" + wf.current_task_utf8 + "\n\n"
            "Worker assignment:\n" + it->second.assignment + "\n\n"
            "Worker sub-plan:\n" + it->second.plan + "\n\n"
            "Erasmus review:\n" + it->second.erasmus_review +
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

        return
            "You are " + promptIdentityForAgent(primary_reviewer) + " inside Wizard Team App. "
            "Review the completed result from " + subject_id + ". "
            "Decide whether it is ready to accept or must be improved before you continue. "
            "Start with the single highest-risk gap you can verify quickly. "
            "Do not approve it merely because the subworker returned text; require a concrete completed artifact or a direct verification you can defend. "
            + readOnlyReviewRules() + " "
            "End with exactly one line: DECISION: APPROVE or DECISION: REVISE.\n\n"
            "Original task:\n" + wf.current_task_utf8 + "\n\n"
            "Your assignment from Erasmus:\n" + assignment + "\n\n"
            "Approved worker sub-plan:\n" + plan + "\n\n"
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

    if (reviewer_id == "erasmus") {
        return
            "You are Wizard Erasmus, reviewing " + subject_id + "'s completed execution result. "
            "Decide whether it is ready to accept or must be improved before the team can move on. "
            "Start with the highest-risk gap you can verify quickly. "
            "Do not approve it merely because the worker returned text; require a concrete completed artifact or a direct verification you can defend. "
            + readOnlyReviewRules() + " "
            "End with exactly one line: DECISION: APPROVE or DECISION: REVISE.\n\n"
            "Original task:\n" + wf.current_task_utf8 + "\n\n"
            "Worker assignment:\n" + assignment + "\n\n"
            "Approved worker sub-plan:\n" + plan + "\n\n"
            "Completed worker result:\n" + result_it->second +
            erana_advisory;
    }

    if (reviewer_id == "fenrus" && review_state) {
        return
            "You are Fenrus, reviewing " + subject_id + "'s completed execution result. "
            "Decide whether it is ready to accept or must be improved before the team can move on. "
            "Start with the highest-risk gap you can verify quickly. "
            "Do not approve it merely because the worker returned text; require a concrete completed artifact or a direct verification you can defend. "
            + readOnlyReviewRules() + " "
            "End with exactly one line: DECISION: APPROVE or DECISION: REVISE.\n\n"
            "Original task:\n" + wf.current_task_utf8 + "\n\n"
            "Worker assignment:\n" + assignment + "\n\n"
            "Approved worker sub-plan:\n" + plan + "\n\n"
            "Completed worker result:\n" + result_it->second + "\n\n"
            "Erasmus review:\n" + review_state->primary_review +
            erana_advisory;
    }

    return {};
}

std::string buildWorkerResultsSummary(const TeamWorkflowState& wf) {
    std::ostringstream outputs;
    for (const auto& worker : { std::string("worker-1"), std::string("worker-2"), std::string("worker-3") }) {
        auto it = wf.last_completed_response.find(worker);
        outputs << "=== " << worker << " ===\n"
                << (it != wf.last_completed_response.end() ? it->second : std::string{}) << "\n\n";
    }
    return outputs.str();
}

std::string buildFinalSynthesisPrompt(const TeamWorkflowState& wf) {
    std::string erana_advisory = buildOptionalEranaAdvisory(wf, { "task", "synthesis" });
    return
        "You are Wizard Erasmus. Synthesize the worker results into one concise delivery summary.\n\n"
        "Original task:\n" + wf.current_task_utf8 + "\n\n"
        "Worker results:\n" + buildWorkerResultsSummary(wf) +
        "\nState what was completed, what remains risky, and what the user should know next. "
        "Only claim facts supported by the worker outputs. Do not introduce extra requirements or unsupported verification claims." +
        erana_advisory;
}

std::string buildFinalValidationPrompt(const TeamWorkflowState& wf, const std::string& synthesis) {
    std::string erana_advisory = buildOptionalEranaAdvisory(wf, { "task", "synthesis" });
    return
        "You are Fenrus. Validate the final result against the original task and the worker outputs.\n\n"
        "Original task:\n" + wf.current_task_utf8 + "\n\n"
        "Erasmus synthesis:\n" + synthesis + "\n\n"
        "Worker outputs:\n" + buildWorkerResultsSummary(wf) +
        "\nWhen the task involves files or code in the target project, independently inspect the relevant artifacts before deciding. "
        "Say what you directly checked. Rate the result, note real risks, and end with VERDICT: PASS, PASS WITH NOTES, or FAIL. "
        "Use VERDICT: FAIL only when the current run must be revised before it can finish. "
        "If the current run is acceptable to finish but you found concrete next work that should continue automatically, add exactly one line "
        "FOLLOW_UP: <self-contained next task>. Otherwise add FOLLOW_UP: NONE." +
        erana_advisory;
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

} // namespace team_app
