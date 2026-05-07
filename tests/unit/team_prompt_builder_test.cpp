#include <gtest/gtest.h>

#include "team_app/team_prompt_builder.h"
#include "team_app/team_types.h"

namespace {

using team_app::TeamRunMode;
using team_app::TeamWorkflowState;

TEST(TeamPromptBuilderTest, InitialPlanningPromptIncludesProjectAndEnvironmentContext) {
    TeamWorkflowState wf;
    wf.run_mode = TeamRunMode::Full;
    wf.current_task_utf8 = "Port the mac shell and keep behavior aligned with Windows.";
    wf.target_project_path = "/repo";
    wf.local_environment_note =
        "Use build-host for shared C++ build/test verification and build-mac for the mac app. "
        "Do not rely on build/ without verifying it first.";

    const std::string prompt = team_app::buildInitialPlanningPrompt(wf);

    EXPECT_NE(prompt.find("WORKER_COUNT"), std::string::npos);
    EXPECT_NE(prompt.find("Worker 1"), std::string::npos);
    EXPECT_NE(prompt.find("Prefer one worker for narrow or sequential tasks"), std::string::npos);
    EXPECT_NE(prompt.find("Project path: /repo"), std::string::npos);
    EXPECT_NE(prompt.find("Local environment note"), std::string::npos);
    EXPECT_NE(prompt.find("build-host"), std::string::npos);
    EXPECT_NE(prompt.find("build-mac"), std::string::npos);
    EXPECT_NE(prompt.find("Do not infer a hidden prior task"), std::string::npos);
    EXPECT_NE(prompt.find("Full mode always requires at least one worker lane"), std::string::npos);
    EXPECT_NE(prompt.find("CONTEXT_AREA:"), std::string::npos);
    EXPECT_NE(prompt.find("FIRST_READS:"), std::string::npos);
    EXPECT_NE(prompt.find("TOKEN_TIP:"), std::string::npos);
    EXPECT_NE(prompt.find("Worker 1"), std::string::npos);
    EXPECT_NE(prompt.find("Fenrus remains the blocking reviewer"), std::string::npos);
    EXPECT_EQ(prompt.find("TEAM_COMPOSITION: SOLO"), std::string::npos);
    EXPECT_EQ(prompt.find("TEAM_COMPOSITION: PEER"), std::string::npos);
}

TEST(TeamPromptBuilderTest, SimpleExecutionAndValidationPromptsCarryEnvironmentGuidance) {
    TeamWorkflowState wf;
    wf.run_mode = TeamRunMode::Simple;
    wf.current_task_utf8 = "Add a short compile-guard comment and run the relevant tests.";
    wf.target_project_path = "/repo";
    wf.local_environment_note =
        "Use build-host for shared C++ build/test verification on this checkout.";
    wf.erasmus_plan = "1. Edit the test.\n2. Run the relevant build-host test target.";
    wf.simple_execution_agent = "erasmus";
    wf.simple_supervisor_agent = "fenrus";

    const std::string execution = team_app::buildSimpleExecutionPrompt(wf);
    const std::string validation =
        team_app::buildSimpleValidationPrompt(wf, "erasmus", "Edited the test and ran the build-host target.");

    EXPECT_NE(execution.find("Local environment note"), std::string::npos);
    EXPECT_NE(execution.find("build-host"), std::string::npos);
    EXPECT_NE(validation.find("Local environment note"), std::string::npos);
    EXPECT_NE(validation.find("build-host"), std::string::npos);
    EXPECT_NE(validation.find("Executor result from erasmus"), std::string::npos);
}

TEST(TeamPromptBuilderTest, SimplePlanReviewPromptBiasesTowardScopedExecution) {
    TeamWorkflowState wf;
    wf.run_mode = TeamRunMode::Simple;
    wf.current_task_utf8 = "Add a short compile-guard comment and run the relevant test.";
    wf.target_project_path = "/repo";
    wf.local_environment_note =
        "Use build-host for shared C++ build/test verification on this checkout.";
    wf.erasmus_plan =
        "1. Add one short comment above the compile-guard test.\n"
        "2. Build wizard_tests in build-host.\n"
        "3. Run the single TeamAppSharedCompileGuard test.";

    const std::string review_prompt = team_app::buildFenrusPlanReviewPrompt(wf);
    const std::string revision_prompt = team_app::buildPlanRevisionPrompt(wf);

    EXPECT_NE(review_prompt.find("prefer DECISION: EXECUTE"), std::string::npos);
    EXPECT_NE(review_prompt.find("at most one more narrow read-only check"), std::string::npos);
    EXPECT_NE(revision_prompt.find("only revision pass Team App expects"), std::string::npos);
}

TEST(TeamPromptBuilderTest, FullModePlanPromptsPreserveExplicitSerialMultiVoiceUserIntent) {
    TeamWorkflowState wf;
    wf.run_mode = TeamRunMode::Full;
    wf.current_task_utf8 =
        "Please write a simple surprising talk, each worker from a different perspective adds a line in text in turn.";

    const std::string initial_prompt = team_app::buildInitialPlanningPrompt(wf);
    const std::string review_prompt = team_app::buildFenrusPlanReviewPrompt(wf);
    const std::string revision_prompt = team_app::buildPlanRevisionPrompt(wf);

    EXPECT_NE(initial_prompt.find("If the user explicitly wants different workers, perspectives, voices, or turn-taking contributions"),
              std::string::npos);
    EXPECT_NE(initial_prompt.find("For ordered shared-file writing, repeat the exact target file in every worker section"),
              std::string::npos);
    EXPECT_NE(initial_prompt.find("Worker 2 depends on Worker 1"),
              std::string::npos);
    EXPECT_NE(initial_prompt.find("Every `Worker N` section must include an Erasmus context contract"),
              std::string::npos);
    EXPECT_NE(initial_prompt.find("for example `Worker-1` or `Worker 1`"),
              std::string::npos);
    EXPECT_NE(review_prompt.find("Do not collapse that kind of user-requested staging"),
              std::string::npos);
    EXPECT_NE(review_prompt.find("do not request DECISION: REVISE solely because later worker sections lack `Dependencies:` labels"),
              std::string::npos);
    EXPECT_NE(review_prompt.find("requested order, file target, and one-contribution-per-worker ownership"),
              std::string::npos);
    EXPECT_NE(review_prompt.find("accept either `Worker-1` or `Worker 1` notation"),
              std::string::npos);
    EXPECT_NE(review_prompt.find("Reject plans whose worker sections lack the required Erasmus context contract lines"),
              std::string::npos);
    EXPECT_NE(revision_prompt.find("keep that intentional structure unless it is plainly redundant"),
              std::string::npos);
}

TEST(TeamPromptBuilderTest, AgentContextContractParsesAndRejectsBroadScope) {
    const std::string section =
        "Worker 1: own the prompt builder lane.\n"
        "CONTEXT_AREA: src/team_app/team_prompt_builder.cpp and tests/unit/team_prompt_builder_test.cpp\n"
        "DO_NOT_INSPECT: build artifacts and data/runtime.\n"
        "FIRST_READS: rg for buildInitialPlanningPrompt, then the local test file.\n"
        "TOOL_HINTS: rg plus wizard_tests TeamPromptBuilderTest filter.\n"
        "TOKEN_TIP: read only the matched functions before editing.\n"
        "VERIFICATION: run TeamPromptBuilderTest.\n"
        "TOOL_IDEA: add a helper only if the same contract text repeats.\n";

    const auto contract = team_app::parseAgentContextContract(section);
    EXPECT_EQ(contract.context_area,
              "src/team_app/team_prompt_builder.cpp and tests/unit/team_prompt_builder_test.cpp");
    EXPECT_EQ(contract.tool_idea, "add a helper only if the same contract text repeats.");
    EXPECT_TRUE(team_app::agentContextContractIssues(contract, "worker-1").empty());

    auto broad = contract;
    broad.context_area = "whole repo";
    EXPECT_FALSE(team_app::agentContextContractIssues(broad, "worker-1").empty());
    EXPECT_TRUE(team_app::agentContextContractIssues(broad, "worker-1", true).empty());
}

TEST(TeamPromptBuilderTest, WorkerSubplanReviewPromptCarriesEnvironmentAndExecutionBias) {
    TeamWorkflowState wf;
    wf.run_mode = TeamRunMode::Full;
    wf.current_task_utf8 = "Stabilize the iOS runtime wiring and fix the broken repo gate.";
    wf.target_project_path = "/repo";
    wf.local_environment_note =
        "Project preflight: repository has no initial git commit yet. Treat contract SHA files as markers until the repo is bootstrapped.";
    wf.worker_subplan_states["worker-2"].assignment = "Own the runtime and contract lane.";
    wf.worker_subplan_states["worker-2"].plan =
        "Subworker 1: fix the runtime client split.\n"
        "Subworker 2: add verification.\n"
        "Subworker 3: repair the repo gate bootstrap.";
    wf.worker_subplan_states["worker-2"].lane_state.goal = "Repair the runtime and bootstrap gate lane.";
    wf.worker_subplan_states["worker-2"].lane_state.owned_scope = "Runtime split plus initial gate repair.";
    wf.worker_subplan_states["worker-2"].lane_state.dependencies = {"worker-1"};
    wf.worker_subplan_states["worker-2"].lane_state.verification_target = "Run the runtime split test and verify the gate repin.";
    wf.worker_subplan_states["worker-2"].lane_state.context_contract.context_area =
        "src/team_app runtime split and gate files";
    wf.worker_subplan_states["worker-2"].lane_state.context_contract.do_not_inspect =
        "unrelated platform UI files";
    wf.worker_subplan_states["worker-2"].lane_state.context_contract.first_reads =
        "runtime split source and focused gate test";
    wf.worker_subplan_states["worker-2"].lane_state.context_contract.tool_hints =
        "rg and focused wizard_tests filter";
    wf.worker_subplan_states["worker-2"].lane_state.context_contract.token_tip =
        "avoid rereading all workflow files";
    wf.worker_subplan_states["worker-2"].lane_state.context_contract.verification =
        "runtime split test and gate repin check";
    wf.worker_subplan_states["worker-2"].lane_state.current_round = 2;
    wf.worker_subplan_states["worker-2"].lane_state.round_objective = "Close the highest-risk review gap.";
    wf.worker_subplan_states["worker-2"].lane_state.convergence_status = "needs_rework";
    wf.worker_subplan_states["worker-2"].erasmus_review =
        "Need clearer ownership for the repo gate repair.";

    const std::string erasmus_prompt =
        team_app::buildWorkerSubplanReviewPrompt(wf, "worker-2", "erasmus");
    const std::string fenrus_prompt =
        team_app::buildWorkerSubplanReviewPrompt(wf, "worker-2", "fenrus");

    EXPECT_NE(erasmus_prompt.find("Local environment note"), std::string::npos);
    EXPECT_NE(erasmus_prompt.find("Persistent lane state"), std::string::npos);
    EXPECT_NE(erasmus_prompt.find("Context Contract From Erasmus"), std::string::npos);
    EXPECT_NE(erasmus_prompt.find("CONTEXT_AREA: src/team_app runtime split and gate files"), std::string::npos);
    EXPECT_NE(erasmus_prompt.find("Current round: 2"), std::string::npos);
    EXPECT_NE(erasmus_prompt.find("Dependencies: worker-1"), std::string::npos);
    EXPECT_NE(erasmus_prompt.find("advisory review only"), std::string::npos);
    EXPECT_NE(erasmus_prompt.find("EXECUTION_MODE: DIRECT"), std::string::npos);
    EXPECT_NE(erasmus_prompt.find("repo or runtime defect"), std::string::npos);
    EXPECT_NE(fenrus_prompt.find("Local environment note"), std::string::npos);
    EXPECT_NE(fenrus_prompt.find("sole blocking reviewer"), std::string::npos);
    EXPECT_NE(fenrus_prompt.find("one subworker clear ownership"), std::string::npos);
}

TEST(TeamPromptBuilderTest, CompletionReviewAndValidationPromptsAllowTargetedVerification) {
    TeamWorkflowState wf;
    wf.run_mode = TeamRunMode::Full;
    wf.current_task_utf8 = "Repair restore handling and verify the result.";
    wf.target_project_path = "/repo";
    wf.worker_subplan_states["worker-1"].assignment = "Own the restore fix.";
    wf.worker_subplan_states["worker-1"].plan = "EXECUTION_MODE: DIRECT\n- Fix the restore path.\n- Run the focused test.";
    wf.worker_subplan_states["worker-1"].lane_state.goal = "Repair the restore lane.";
    wf.worker_subplan_states["worker-1"].lane_state.owned_scope = "Restore handling and focused verification.";
    wf.worker_subplan_states["worker-1"].lane_state.verification_target = "Run the focused restore test before handoff.";
    wf.worker_subplan_states["worker-1"].lane_state.current_round = 3;
    wf.worker_subplan_states["worker-1"].lane_state.round_objective = "Verify, converge, and stop reopening broad discovery.";
    wf.worker_subplan_states["worker-1"].lane_state.convergence_status = "needs_rework";
    wf.last_completed_response["worker-1"] = "Patched the restore path and ran the focused test.";
    wf.last_completed_response["worker-1-subworker-1"] = "Fixed the failing helper and verified the output.";
    wf.synthesis_result = "Restore handling repaired.";

    team_app::CompletionReviewState review_state;
    review_state.primary_reviewer = "fenrus";

    const std::string completion_prompt =
        team_app::buildCompletionReviewPrompt(wf, "worker-1", "fenrus", &review_state);
    const std::string validation_prompt =
        team_app::buildFinalValidationPrompt(wf, wf.synthesis_result);

    EXPECT_NE(completion_prompt.find("execution-capable review turn"), std::string::npos);
    EXPECT_NE(completion_prompt.find("Persistent lane state"), std::string::npos);
    EXPECT_NE(completion_prompt.find("Current round: 3"), std::string::npos);
    EXPECT_NE(completion_prompt.find("sole blocking reviewer"), std::string::npos);
    EXPECT_NE(completion_prompt.find("build, test, and verification commands"), std::string::npos);
    EXPECT_NE(validation_prompt.find("execution-capable review turn"), std::string::npos);
    EXPECT_NE(validation_prompt.find("FOLLOW_UP:"), std::string::npos);
}

TEST(TeamPromptBuilderTest, OperationalValidationAndSynthesisStayBoundedForExactMappingTasks) {
    TeamWorkflowState wf;
    wf.run_mode = TeamRunMode::Full;
    wf.current_task_utf8 =
        "Work only in: /repo/fixtures/real_codex_visual_full\n\n"
        "Full mode. Return only a short plan that starts with `WORKER_COUNT: 5`.\n"
        "Operational coordination only.\n"
        "Keep this exact mapping:\n"
        "1: worker_1_output.txt => python timed_writer.py --worker-id 1 --output worker_1_output.txt --iterations 5 --interval-seconds 10\n";
    wf.target_project_path = "/repo/fixtures/real_codex_visual_full";
    wf.active_worker_count = 1;
    wf.last_completed_response["worker-1"] =
        "Recovered completed exact-command worker lane from the owned artifact.\n"
        "`worker_1_output.txt`\n"
        "- Line count: 5\n"
        "- Last line: worker=1 tick=5 sha256=abc123\n";
    wf.synthesis_result = "worker_1_output.txt finished with the expected facts.";

    const std::string synthesis = team_app::buildFinalSynthesisPrompt(wf);
    const std::string validation =
        team_app::buildFinalValidationPrompt(wf, wf.synthesis_result);

    EXPECT_NE(synthesis.find("Do not inspect the repo"), std::string::npos);
    EXPECT_NE(synthesis.find("Keep the answer compact"), std::string::npos);
    EXPECT_NE(validation.find("Do not inspect the repo or expand the task"), std::string::npos);
    EXPECT_NE(validation.find("FOLLOW_UP: NONE"), std::string::npos);
}

TEST(TeamPromptBuilderTest, OperationalPlanReviewAcceptsIndependentExactCommandLanes) {
    TeamWorkflowState wf;
    wf.run_mode = TeamRunMode::Full;
    wf.current_task_utf8 =
        "Work only in: /repo/fixtures/real_codex_visual_full\n\n"
        "Full mode. Return only a short plan that starts with `WORKER_COUNT: 5`.\n"
        "Operational coordination only. No coding, no repo exploration, no extra skills, no memory pass.\n"
        "Keep this exact mapping:\n"
        "1: worker_1_output.txt => python timed_writer.py --worker-id 1 --output worker_1_output.txt --iterations 3 --interval-seconds 3\n"
        "2: worker_2_output.txt => python timed_writer.py --worker-id 2 --output worker_2_output.txt --iterations 3 --interval-seconds 3\n";

    const std::string initial_prompt = team_app::buildInitialPlanningPrompt(wf);
    const std::string revision_prompt = team_app::buildPlanRevisionPrompt(wf);
    const std::string review_prompt = team_app::buildFenrusPlanReviewPrompt(wf);

    EXPECT_NE(initial_prompt.find("Preserve the exact worker count and worker-to-command mapping"),
              std::string::npos);
    EXPECT_NE(initial_prompt.find("do not invent serial dependencies"),
              std::string::npos);
    EXPECT_NE(initial_prompt.find("Dependencies: none"),
              std::string::npos);
    EXPECT_NE(revision_prompt.find("use `Dependencies: none` instead of serial dependencies"),
              std::string::npos);
    EXPECT_NE(review_prompt.find("Do not request DECISION: REVISE solely because independent exact-command lanes have `Dependencies: none`"),
              std::string::npos);
    EXPECT_NE(review_prompt.find("exact supplied worker-to-command mapping is preserved"),
              std::string::npos);
}

TEST(TeamPromptBuilderTest, UnbornHeadEnvironmentNoteAddsGitBootstrapGuidance) {
    TeamWorkflowState wf;
    wf.run_mode = TeamRunMode::Simple;
    wf.current_task_utf8 = "Create a new repo and start the first implementation slice.";
    wf.target_project_path = "/repo/MagicHat";
    wf.local_environment_note =
        "Project preflight: this repository has no initial git commit yet (`HEAD` is unborn). "
        "Project preflight: GATE_1_CONTRACT_SHA cannot be treated as branchable git gates yet. "
        "Treat them as contract markers unless you first create an initial commit and repin them to real commit SHAs.";
    wf.erasmus_plan = "1. Create the repo.\n2. Add the initial scaffold.\n3. Verify the first slice.";
    wf.simple_execution_agent = "erasmus";
    wf.simple_supervisor_agent = "fenrus";

    const std::string prompt = team_app::buildSimpleExecutionPrompt(wf);

    EXPECT_NE(prompt.find("Greenfield git bootstrap guidance"), std::string::npos);
    EXPECT_NE(prompt.find("run `git init`"), std::string::npos);
    EXPECT_NE(prompt.find("make the first commit"), std::string::npos);
    EXPECT_NE(prompt.find("Do not stall in review"), std::string::npos);
    EXPECT_NE(prompt.find("Bootstrap gate guidance"), std::string::npos);
    EXPECT_NE(prompt.find("rewrite the gate file to the real `HEAD` commit SHA"), std::string::npos);
    EXPECT_NE(prompt.find("Do not spend more review rounds"), std::string::npos);
}

TEST(TeamPromptBuilderTest, PlannedTeamCompositionParsesSoloPeerAndWorkerShapes) {
    EXPECT_EQ(team_app::parsePlannedTeamComposition("TEAM_COMPOSITION: SOLO"),
              team_app::PlannedTeamComposition::Solo);
    EXPECT_EQ(team_app::parsePlannedTeamComposition("TEAM_COMPOSITION: PEER"),
              team_app::PlannedTeamComposition::Peer);
    EXPECT_EQ(team_app::parsePlannedTeamComposition(
                  "WORKER_COUNT: 5\n\nWorker 1\n- A\n\nWorker 5\n- E"),
              team_app::PlannedTeamComposition::Team);
    EXPECT_EQ(team_app::parsePlannedTeamComposition("1. Reply briefly to the greeting."),
              team_app::PlannedTeamComposition::Unspecified);
}

} // namespace
