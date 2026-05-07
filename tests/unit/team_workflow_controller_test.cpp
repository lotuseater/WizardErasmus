#include <gtest/gtest.h>

#include "team_workflow_controller_test_support.h"
#include "team_workflow_controller_internal.h"

namespace {

using namespace team_workflow_controller_test_support;

std::string contextContractFor(int worker_index,
                               const std::string& area = "src/team_app") {
    return
        "CONTEXT_AREA: " + area + " lane " + std::to_string(worker_index) + "\n"
        "DO_NOT_INSPECT: build artifacts, data/runtime, and unrelated generated files.\n"
        "FIRST_READS: rg for the owned symbols, then the smallest matching source/test slice.\n"
        "TOOL_HINTS: use rg and the focused wizard_tests filter for this lane.\n"
        "TOKEN_TIP: avoid broad rediscovery; keep reads inside the named context area.\n"
        "VERIFICATION: run the focused test or artifact check promised by this lane.\n";
}

team_app::AgentContextContract contextContractObject(
    int worker_index,
    const std::string& area = "src/team_app") {
    team_app::AgentContextContract contract;
    contract.context_area = area + " lane " + std::to_string(worker_index);
    contract.do_not_inspect = "build artifacts, data/runtime, and unrelated generated files.";
    contract.first_reads = "rg for the owned symbols, then the smallest matching source/test slice.";
    contract.tool_hints = "use rg and the focused wizard_tests filter for this lane.";
    contract.token_tip = "avoid broad rediscovery; keep reads inside the named context area.";
    contract.verification = "run the focused test or artifact check promised by this lane.";
    return contract;
}

TEST(TeamWorkflowControllerTest, SpawnWorkersDispatchesPlanningTurnsAndTransitionsToExecution) {
    TeamWorkflowState wf;
    wf.phase = Phase::Planning;
    wf.current_task_utf8 = "Port Team App to macOS.";
    wf.target_project_path = "C:/repo/team";
    wf.tree_agents = {
        makeAgent("erasmus", "Erasmus", "leader", "planning"),
        makeAgent("fenrus", "Fenrus", "leader", "waiting"),
        makeAgent("worker-1", "Worker 1", "worker", "waiting"),
        makeAgent("worker-2", "Worker 2", "worker", "waiting"),
        makeAgent("worker-3", "Worker 3", "worker", "waiting"),
    };

    MockWorkflowDelegate delegate;
    TeamWorkflowController controller(wf);
    controller.setDelegate(&delegate);

    controller.spawnWorkers(
        "Worker 1: build the shared runtime host.\n" +
        contextContractFor(1, "src/team_app/runtime") +
        "Worker 2: extract environment and restore services.\n" +
        contextContractFor(2, "src/team_app/session_restore_service.cpp") +
        "Worker 3: add parity tests for the workflow controller.\n" +
        contextContractFor(3, "tests/unit/team_workflow_controller_test.cpp"));

    EXPECT_EQ(wf.phase, Phase::Execution);
    EXPECT_TRUE(wf.workers_launched);
    EXPECT_EQ(wf.workers_done, 0);
    EXPECT_EQ(delegate.phase_changes.size(), 1u);
    ASSERT_EQ(delegate.dispatches.size(), 3u);
    EXPECT_EQ(delegate.dispatches[0].agent_id, "worker-1");
    EXPECT_EQ(delegate.dispatches[1].agent_id, "worker-2");
    EXPECT_EQ(delegate.dispatches[2].agent_id, "worker-3");
    EXPECT_TRUE(team_app::startsWith(delegate.dispatches[0].tag, "worker-1-task-"));
    EXPECT_TRUE(team_app::startsWith(delegate.dispatches[1].tag, "worker-2-task-"));
    EXPECT_TRUE(team_app::startsWith(delegate.dispatches[2].tag, "worker-3-task-"));
    EXPECT_EQ(delegate.dispatches[0].cwd, "C:/repo/team");
    EXPECT_EQ(delegate.dispatches[0].role, "worker");
    EXPECT_FALSE(delegate.dispatches[0].fresh_context);
    EXPECT_NE(wf.worker_subplan_states.at("worker-1").assignment.find(
                  "Worker 1: build the shared runtime host."),
              std::string::npos);
    EXPECT_EQ(wf.worker_subplan_states.at("worker-1").lane_state.context_contract.context_area,
              "src/team_app/runtime lane 1");
    EXPECT_NE(delegate.dispatches[0].prompt.find("Context Contract From Erasmus"),
              std::string::npos);
    EXPECT_EQ(team_app::findTreeAgent(wf.tree_agents, "worker-1")->status, "working");
    EXPECT_EQ(team_app::findTreeAgent(wf.tree_agents, "erasmus")->status, "supervising");
    EXPECT_EQ(team_app::findTreeAgent(wf.tree_agents, "fenrus")->status, "supervising");
}

TEST(TeamWorkflowControllerTest, SpawnWorkersHonorsExplicitWorkerCount) {
    TeamWorkflowState wf;
    wf.phase = Phase::Planning;
    wf.current_task_utf8 = "Repair restore flow and add focused tests.";
    wf.target_project_path = "C:/repo/team";
    wf.tree_agents = {
        makeAgent("erasmus", "Erasmus", "leader", "planning", {
            makeAgent("worker-1", "Worker 1", "worker", "waiting"),
            makeAgent("worker-2", "Worker 2", "worker", "waiting"),
            makeAgent("worker-3", "Worker 3", "worker", "waiting"),
        }),
        makeAgent("fenrus", "Fenrus", "leader", "waiting"),
    };

    MockWorkflowDelegate delegate;
    TeamWorkflowController controller(wf);
    controller.setDelegate(&delegate);

    controller.spawnWorkers(
        "WORKER_COUNT: 2\n\n"
        "Worker 1: Repair the runtime restore path.\n" +
        contextContractFor(1, "src/team_app/session_restore_service.cpp") +
        "Worker 2: Add the focused verification.\n" +
        contextContractFor(2, "tests/unit/session_restore_service_test.cpp"));

    EXPECT_EQ(wf.active_worker_count, 2);
    ASSERT_EQ(delegate.dispatches.size(), 2u);
    EXPECT_EQ(delegate.dispatches[0].agent_id, "worker-1");
    EXPECT_EQ(delegate.dispatches[1].agent_id, "worker-2");
    const TreeAgent* erasmus = team_app::findTreeAgent(wf.tree_agents, "erasmus");
    ASSERT_NE(erasmus, nullptr);
    ASSERT_EQ(erasmus->children.size(), 2u);
    EXPECT_EQ(erasmus->children[0].id, "worker-1");
    EXPECT_EQ(erasmus->children[1].id, "worker-2");
}

TEST(TeamWorkflowControllerTest, SpawnWorkersAcceptsMarkdownBoldWorkerHeadings) {
    TeamWorkflowState wf;
    wf.phase = Phase::Planning;
    wf.current_task_utf8 = "Write an ordered two-line result.";
    wf.target_project_path = "C:/repo/team";
    wf.tree_agents = {
        makeAgent("erasmus", "Erasmus", "leader", "planning", {
            makeAgent("worker-1", "Worker 1", "worker", "waiting"),
            makeAgent("worker-2", "Worker 2", "worker", "waiting"),
        }),
        makeAgent("fenrus", "Fenrus", "leader", "waiting"),
    };

    MockWorkflowDelegate delegate;
    TeamWorkflowController controller(wf);
    controller.setDelegate(&delegate);

    controller.spawnWorkers(
        "WORKER_COUNT: 2\n\n"
        "**Worker 1**\n"
        "Create the first line.\n" +
        contextContractFor(1, "story_dialog.txt") + "\n"
        "**Worker 2**\n"
        "Dependencies: Worker 1\n"
        "Create the second line.\n" +
        contextContractFor(2, "story_dialog.txt"));

    EXPECT_EQ(wf.active_worker_count, 2);
    ASSERT_EQ(wf.workstreams.size(), 2u);
    ASSERT_EQ(delegate.dispatches.size(), 1u);
    EXPECT_EQ(delegate.dispatches[0].agent_id, "worker-1");
    auto worker2 = std::find_if(
        wf.workstreams.begin(),
        wf.workstreams.end(),
        [](const auto& item) { return item.second.agent_id == "worker-2"; });
    ASSERT_NE(worker2, wf.workstreams.end());
    ASSERT_EQ(worker2->second.meta.dependencies.size(), 1u);
    EXPECT_EQ(worker2->second.meta.dependencies.front(), "worker-1");
}

TEST(TeamWorkflowControllerTest, SpawnWorkersAcceptsBacktickQuotedDependencies) {
    TeamWorkflowState wf;
    wf.phase = Phase::Planning;
    wf.current_task_utf8 = "Write an ordered two-line result.";
    wf.target_project_path = "C:/repo/team";
    wf.tree_agents = {
        makeAgent("erasmus", "Erasmus", "leader", "planning", {
            makeAgent("worker-1", "Worker 1", "worker", "waiting"),
            makeAgent("worker-2", "Worker 2", "worker", "waiting"),
        }),
        makeAgent("fenrus", "Fenrus", "leader", "waiting"),
    };

    MockWorkflowDelegate delegate;
    TeamWorkflowController controller(wf);
    controller.setDelegate(&delegate);

    controller.spawnWorkers(
        "WORKER_COUNT: 2\n\n"
        "Worker 1\n"
        "- Create the first line.\n" +
        contextContractFor(1, "story_dialog.txt") + "\n"
        "Worker 2\n"
        "- Dependencies: `Worker 1`\n"
        "- Create the second line.\n" +
        contextContractFor(2, "story_dialog.txt"));

    EXPECT_EQ(wf.active_worker_count, 2);
    ASSERT_EQ(delegate.dispatches.size(), 1u);
    EXPECT_EQ(delegate.dispatches[0].agent_id, "worker-1");
    auto worker2 = std::find_if(
        wf.workstreams.begin(),
        wf.workstreams.end(),
        [](const auto& item) { return item.second.agent_id == "worker-2"; });
    ASSERT_NE(worker2, wf.workstreams.end());
    ASSERT_EQ(worker2->second.meta.dependencies.size(), 1u);
    EXPECT_EQ(worker2->second.meta.dependencies.front(), "worker-1");
}

TEST(TeamWorkflowControllerTest, FenrusSupervisesWhileErasmusPlanningTurnIsActive) {
    TeamWorkflowState wf;
    wf.phase = Phase::Planning;
    wf.run_mode = TeamRunMode::Full;
    wf.current_task_utf8 = "Prepare the initial team plan.";
    wf.tree_agents = {
        makeAgent("erasmus", "Erasmus", "leader", "planning"),
        makeAgent("fenrus", "Fenrus", "leader", "waiting"),
    };

    MockWorkflowDelegate delegate;
    delegate.active_turn_by_agent["erasmus"] = true;

    TeamWorkflowController controller(wf);
    controller.setDelegate(&delegate);

    EXPECT_EQ(controller.leaderBaselineStatus("erasmus"), "planning");
    EXPECT_EQ(controller.leaderBaselineStatus("fenrus"), "supervising");
}

TEST(TeamWorkflowControllerTest, InvalidCyclicPlanIsRejectedBeforeFenrusReview) {
    TeamWorkflowState wf;
    wf.phase = Phase::Planning;
    wf.run_mode = TeamRunMode::Full;
    wf.current_task_utf8 = "Split two lanes with a bad dependency cycle.";
    wf.target_project_path = "C:/repo/team";
    wf.tree_agents = {
        makeAgent("erasmus", "Erasmus", "leader", "planning", {
            makeAgent("worker-1", "Worker 1", "worker", "waiting"),
            makeAgent("worker-2", "Worker 2", "worker", "waiting"),
        }),
        makeAgent("fenrus", "Fenrus", "leader", "waiting"),
    };

    MockWorkflowDelegate delegate;
    TeamWorkflowController controller(wf);
    controller.setDelegate(&delegate);

    controller.handleCompletedPrompt(
        "erasmus",
        "erasmus-plan-1",
        "WORKER_COUNT: 2\n\n"
        "Worker 1\n"
        "Dependencies: Worker 2\n"
        "- Own the first lane.\n\n"
        "Worker 2\n"
        "Dependencies: Worker 1\n"
        "- Own the second lane.\n");

    EXPECT_FALSE(wf.plan_review_pending);
    EXPECT_EQ(wf.phase, Phase::Planning);
    ASSERT_EQ(delegate.dispatches.size(), 1u);
    EXPECT_EQ(delegate.dispatches[0].agent_id, "erasmus");
    EXPECT_TRUE(team_app::startsWith(delegate.dispatches[0].tag, "erasmus-adjust-structure-"));
    EXPECT_NE(delegate.dispatches[0].prompt.find("dependency cycles"), std::string::npos);
    EXPECT_TRUE(wf.review_gates.empty());
}

TEST(TeamWorkflowControllerTest, FullPlanningRejectsSoloFallbackAndQueuesStructuralRepair) {
    TeamWorkflowState wf;
    wf.phase = Phase::Planning;
    wf.run_mode = TeamRunMode::Full;
    wf.current_task_utf8 = "hej";
    wf.target_project_path = "C:/repo/team";
    wf.tree_agents = {
        makeAgent("erasmus", "Erasmus", "leader", "planning", {
            makeAgent("worker-1", "Worker 1", "worker", "waiting"),
            makeAgent("worker-2", "Worker 2", "worker", "waiting"),
            makeAgent("worker-3", "Worker 3", "worker", "waiting"),
        }),
        makeAgent("fenrus", "Fenrus", "leader", "waiting"),
    };

    MockWorkflowDelegate delegate;
    TeamWorkflowController controller(wf);
    controller.setDelegate(&delegate);

    controller.handleCompletedPrompt(
        "erasmus",
        "erasmus-plan-1",
        "TEAM_COMPOSITION: SOLO\n"
        "1. Reply briefly to the greeting.\n"
        "2. Let Fenrus comment on the final result.");

    EXPECT_EQ(wf.run_mode, TeamRunMode::Full);
    EXPECT_FALSE(wf.plan_review_pending);
    EXPECT_EQ(wf.phase, Phase::Planning);
    ASSERT_NE(team_app::findTreeAgent(wf.tree_agents, "erasmus"), nullptr);
    EXPECT_EQ(team_app::findTreeAgent(wf.tree_agents, "erasmus")->children.size(), 3u);
    ASSERT_EQ(delegate.dispatches.size(), 1u);
    EXPECT_EQ(delegate.dispatches[0].agent_id, "erasmus");
    EXPECT_TRUE(team_app::startsWith(delegate.dispatches[0].tag, "erasmus-adjust-structure-"));
    EXPECT_NE(delegate.dispatches[0].prompt.find("missing a launchable `WORKER_COUNT` line"), std::string::npos);
    EXPECT_TRUE(wf.review_gates.empty());
}

TEST(TeamWorkflowControllerTest, WorkersDoneDefersSynthesisUntilWorkerTurnsDrain) {
    TeamWorkflowState wf;
    wf.phase = Phase::Execution;
    wf.run_mode = TeamRunMode::Full;
    wf.current_task_utf8 = "Produce the final exact-command summary.";
    wf.target_project_path = "C:/repo/team";
    wf.active_worker_count = 2;
    wf.workers_done = 2;
    wf.worker_finished["worker-1"] = true;
    wf.worker_finished["worker-2"] = true;
    wf.tree_agents = {
        makeAgent("erasmus", "Erasmus", "leader", "supervising", {
            makeAgent("worker-1", "Worker 1", "worker", "done"),
            makeAgent("worker-2", "Worker 2", "worker", "done"),
        }),
        makeAgent("fenrus", "Fenrus", "leader", "supervising"),
    };

    MockWorkflowDelegate delegate;
    delegate.active_turn_by_agent["worker-1"] = true;
    delegate.active_turn_by_agent["worker-2"] = true;

    TeamWorkflowController controller(wf);
    controller.setDelegate(&delegate);

    controller.onWorkersDone();

    EXPECT_EQ(wf.phase, Phase::Synthesis);
    EXPECT_TRUE(delegate.dispatches.empty());
    ASSERT_FALSE(delegate.chat_lines.empty());
    EXPECT_NE(delegate.chat_lines.back().second.find("Waiting for worker turns to finish draining"), std::string::npos);

    delegate.active_turn_by_agent["worker-1"] = false;
    delegate.active_turn_by_agent["worker-2"] = false;
    ASSERT_TRUE(controller.ensurePhaseCriticalTurnActive());
    ASSERT_FALSE(delegate.dispatches.empty());
    EXPECT_EQ(delegate.dispatches.back().agent_id, "erasmus");
    EXPECT_TRUE(team_app::startsWith(delegate.dispatches.back().tag, "erasmus-synthesis"));
}

TEST(TeamWorkflowControllerTest,
     LateArtifactReplyAfterWorkersDoneImmediatelyRestartsDeferredSynthesis) {
    TeamWorkflowState wf;
    wf.phase = Phase::Synthesis;
    wf.run_mode = TeamRunMode::Full;
    wf.current_task_utf8 =
        "Operational coordination task with exact launch commands and worker-to-command mapping.";
    wf.target_project_path = "C:/repo/team";
    wf.active_worker_count = 2;
    wf.workers_done = 2;
    wf.worker_finished["worker-1"] = true;
    wf.worker_finished["worker-2"] = true;
    wf.last_completed_response["worker-1"] = "Recovered artifact summary for worker 1.";
    wf.tree_agents = {
        makeAgent("erasmus", "Erasmus", "leader", "synthesizing", {
            makeAgent("worker-1", "Worker 1", "worker", "done"),
            makeAgent("worker-2", "Worker 2", "worker", "done"),
        }),
        makeAgent("fenrus", "Fenrus", "leader", "supervising"),
    };

    MockWorkflowDelegate delegate;
    delegate.active_turn_by_agent["fenrus"] = true;
    TeamWorkflowController controller(wf);
    controller.setDelegate(&delegate);

    controller.handleCompletedPrompt(
        "worker-1",
        "worker-1-task-3",
        "Still running. I will report the final hash later.");

    ASSERT_FALSE(delegate.dispatches.empty());
    EXPECT_EQ(delegate.dispatches.back().agent_id, "erasmus");
    EXPECT_TRUE(team_app::startsWith(delegate.dispatches.back().tag, "erasmus-synthesis"));
    EXPECT_EQ(wf.last_completed_response.at("worker-1"),
              "Recovered artifact summary for worker 1.");
    ASSERT_FALSE(delegate.chat_lines.empty());
    EXPECT_NE(delegate.chat_lines.front().second.find("late partial reply"), std::string::npos);
}

TEST(TeamWorkflowControllerTest,
     LateConcreteArtifactAcceptanceDuringSynthesisRestartsDeferredSynthesis) {
    const auto fixture_dir = makeArtifactFixtureDir("late_concrete_synthesis_restart");
    writeTimedWorkerArtifact(fixture_dir, 1);
    writeTimedWorkerArtifact(fixture_dir, 2);

    TeamWorkflowState wf;
    wf.phase = Phase::Synthesis;
    wf.run_mode = TeamRunMode::Full;
    wf.current_task_utf8 =
        "Operational coordination task. Do not inspect the repo. Use exact launch commands and preserve the worker-to-command mapping.";
    wf.target_project_path = pathUtf8(fixture_dir);
    wf.active_worker_count = 2;
    wf.workers_done = 1;
    wf.workers_launched = true;
    wf.worker_finished["worker-1"] = true;
    wf.worker_finished["worker-2"] = false;
    wf.last_completed_response["worker-1"] = "Recovered artifact summary for worker 1.";
    wf.tree_agents = {
        makeAgent("erasmus", "Erasmus", "leader", "synthesizing", {
            makeAgent("worker-1", "Worker 1", "worker", "done"),
            makeAgent("worker-2", "Worker 2", "worker", "working"),
        }),
        makeAgent("fenrus", "Fenrus", "leader", "supervising"),
    };
    wf.worker_subplan_states["worker-2"].assignment =
        "Run python timed_writer.py --worker-id 2 --output worker_2_output.txt --iterations 5 --interval-seconds 10.";
    wf.worker_subplan_states["worker-2"].plan =
        "EXECUTION_MODE: DIRECT\n"
        "Run the exact command and report the concrete file facts.";
    wf.worker_subplan_states["worker-2"].execute_directly = true;

    Workstream ws;
    ws.id = "workstream-4";
    ws.agent_id = "worker-2";
    ws.meta.status = "working";
    wf.workstreams[ws.id] = ws;

    MockWorkflowDelegate delegate;
    TeamWorkflowController controller(wf);
    controller.setDelegate(&delegate);

    controller.handleCompletedPrompt(
        "worker-2",
        "worker-2-task-2",
        "worker_2_output.txt exists: true\n"
        "line count: 5\n"
        "last line: worker=2 tick=5 ts=2026-04-23T08:12:15Z sha256=abc123def4567890abc123def4567890");

    EXPECT_TRUE(wf.worker_finished["worker-2"]);
    EXPECT_EQ(wf.workers_done, 2);
    EXPECT_TRUE(wf.workstreams["workstream-4"].accepted);
    ASSERT_FALSE(delegate.dispatches.empty());
    EXPECT_EQ(delegate.dispatches.back().agent_id, "erasmus");
    EXPECT_TRUE(team_app::startsWith(delegate.dispatches.back().tag, "erasmus-synthesis"));
}

TEST(TeamWorkflowControllerTest, SynthesisRecoveryIgnoresStaleGenericLeaderTurnWithoutSynthesisTag) {
    TeamWorkflowState wf;
    wf.phase = Phase::Synthesis;
    wf.run_mode = TeamRunMode::Full;
    wf.current_task_utf8 = "Produce the final exact-command summary.";
    wf.target_project_path = "C:/repo/team";
    wf.active_worker_count = 2;
    wf.workers_done = 2;
    wf.worker_finished["worker-1"] = true;
    wf.worker_finished["worker-2"] = true;
    wf.tree_agents = {
        makeAgent("erasmus", "Erasmus", "leader", "synthesizing", {
            makeAgent("worker-1", "Worker 1", "worker", "done"),
            makeAgent("worker-2", "Worker 2", "worker", "done"),
        }),
        makeAgent("fenrus", "Fenrus", "leader", "supervising"),
    };

    MockWorkflowDelegate delegate;
    delegate.active_turn_by_agent["erasmus"] = true;
    delegate.process_snapshot_by_agent["erasmus"] = WorkflowDelegate::AgentProcessSnapshot{
        .exists = true,
        .has_finished_run = true,
        .completion_handled = false,
    };

    TeamWorkflowController controller(wf);
    controller.setDelegate(&delegate);

    ASSERT_TRUE(controller.ensurePhaseCriticalTurnActive());
    ASSERT_FALSE(delegate.dispatches.empty());
    EXPECT_EQ(delegate.dispatches.back().agent_id, "erasmus");
    EXPECT_TRUE(team_app::startsWith(delegate.dispatches.back().tag, "erasmus-synthesis"));
}

TEST(TeamWorkflowControllerTest, ValidationRecoveryIgnoresStaleGenericLeaderTurnWithoutValidationTag) {
    TeamWorkflowState wf;
    wf.phase = Phase::Validation;
    wf.run_mode = TeamRunMode::Full;
    wf.current_task_utf8 = "Validate the final exact-command summary.";
    wf.target_project_path = "C:/repo/team";
    wf.synthesis_result = "Recovered synthesis summary.";
    wf.synthesis_agent_id = "erasmus";
    wf.validation_agent_id = "fenrus";
    wf.tree_agents = {
        makeAgent("erasmus", "Erasmus", "leader", "done"),
        makeAgent("fenrus", "Fenrus", "leader", "reviewing"),
    };

    MockWorkflowDelegate delegate;
    delegate.active_turn_by_agent["fenrus"] = true;
    delegate.process_snapshot_by_agent["fenrus"] = WorkflowDelegate::AgentProcessSnapshot{
        .exists = true,
        .has_finished_run = true,
        .completion_handled = false,
    };

    TeamWorkflowController controller(wf);
    controller.setDelegate(&delegate);

    ASSERT_TRUE(controller.ensurePhaseCriticalTurnActive());
    ASSERT_FALSE(delegate.dispatches.empty());
    EXPECT_EQ(delegate.dispatches.back().agent_id, "fenrus");
    EXPECT_TRUE(team_app::startsWith(delegate.dispatches.back().tag, "fenrus-validation"));
}

TEST(TeamWorkflowControllerTest, FullPlanningRejectsPeerFallbackAndQueuesStructuralRepair) {
    TeamWorkflowState wf;
    wf.phase = Phase::Planning;
    wf.run_mode = TeamRunMode::Full;
    wf.current_task_utf8 = "Review a tiny result without worker lanes.";
    wf.target_project_path = "C:/repo/team";
    wf.tree_agents = {
        makeAgent("erasmus", "Erasmus", "leader", "planning", {
            makeAgent("worker-1", "Worker 1", "worker", "waiting"),
            makeAgent("worker-2", "Worker 2", "worker", "waiting"),
            makeAgent("worker-3", "Worker 3", "worker", "waiting"),
        }),
        makeAgent("fenrus", "Fenrus", "leader", "waiting"),
    };

    MockWorkflowDelegate delegate;
    TeamWorkflowController controller(wf);
    controller.setDelegate(&delegate);

    controller.handleCompletedPrompt(
        "erasmus",
        "erasmus-plan-1",
        "TEAM_COMPOSITION: PEER\n"
        "1. Erasmus executes directly.\n"
        "2. Fenrus reviews the plan and final result.");

    EXPECT_EQ(wf.run_mode, TeamRunMode::Full);
    EXPECT_FALSE(wf.plan_review_pending);
    EXPECT_EQ(wf.phase, Phase::Planning);
    ASSERT_NE(team_app::findTreeAgent(wf.tree_agents, "erasmus"), nullptr);
    EXPECT_EQ(team_app::findTreeAgent(wf.tree_agents, "erasmus")->children.size(), 3u);
    ASSERT_EQ(delegate.dispatches.size(), 1u);
    EXPECT_EQ(delegate.dispatches[0].agent_id, "erasmus");
    EXPECT_TRUE(team_app::startsWith(delegate.dispatches[0].tag, "erasmus-adjust-structure-"));
    EXPECT_NE(delegate.dispatches[0].prompt.find("missing a launchable `WORKER_COUNT` line"), std::string::npos);
    EXPECT_TRUE(wf.review_gates.empty());
}

TEST(TeamWorkflowControllerTest, FullPlanningShrinksVisibleWorkerTreeToPlannedCountDuringReview) {
    TeamWorkflowState wf;
    wf.run_mode = TeamRunMode::Full;
    wf.current_task_utf8 = "Plan a bounded Team App change.";
    TreeAgent erasmus = makeAgent("erasmus", "Erasmus", "leader", "planning");
    for (const auto& worker_id : team_app::workerIdsForCount(team_app::kWorkerCount)) {
        erasmus.children.push_back(makeAgent(worker_id, team_app::displayNameForAgentIdUtf8(worker_id),
                                             "worker", "waiting"));
    }
    wf.tree_agents.push_back(std::move(erasmus));
    wf.tree_agents.push_back(makeAgent("fenrus", "Fenrus", "leader", "waiting"));
    MockWorkflowDelegate delegate;
    TeamWorkflowController controller(wf);
    controller.setDelegate(&delegate);

    controller.handleCompletedPrompt(
        "erasmus",
        "erasmus-plan-1",
        "WORKER_COUNT: 1\n\n"
        "Worker 1\n"
        "Goal: own the bounded change.\n"
        "Plan:\n"
        "1. Inspect the mode boundary.\n"
        "2. Propose the smallest fix.\n" +
        contextContractFor(1, "src/team_app mode boundary"));

    const TreeAgent* refreshed = team_app::findTreeAgent(wf.tree_agents, "erasmus");
    ASSERT_NE(refreshed, nullptr);
    ASSERT_EQ(refreshed->children.size(), 1u);
    EXPECT_EQ(refreshed->children.front().id, "worker-1");
    EXPECT_TRUE(wf.plan_review_pending);
    EXPECT_EQ(delegate.tree_refresh_count, 1);
    EXPECT_EQ(delegate.terminal_tabs_change_count, 1);
}

TEST(TeamWorkflowControllerTest, AgentExecutionEndsWithFenrusValidation) {
    TeamWorkflowState wf;
    wf.phase = Phase::Execution;
    wf.run_mode = TeamRunMode::Agent;
    wf.current_task_utf8 = "hej";
    wf.tree_agents = {
        makeAgent("erasmus", "Erasmus", "leader", "working"),
        makeAgent("fenrus", "Fenrus", "leader", "waiting"),
    };

    MockWorkflowDelegate delegate;
    TeamWorkflowController controller(wf);
    controller.setDelegate(&delegate);

    controller.handleCompletedPrompt(
        "erasmus",
        "agent-execution-erasmus",
        "Hej. I can help when you have a concrete task.");

    EXPECT_EQ(wf.phase, Phase::Validation);
    EXPECT_EQ(wf.validation_agent_id, "fenrus");
    ASSERT_FALSE(delegate.dispatches.empty());
    EXPECT_EQ(delegate.dispatches.back().agent_id, "fenrus");
    EXPECT_TRUE(team_app::startsWith(delegate.dispatches.back().tag, "fenrus-validation"));
}

TEST(TeamWorkflowControllerTest, SimpleExecutionEndsWithFenrusValidationStatus) {
    TeamWorkflowState wf;
    wf.phase = Phase::Execution;
    wf.run_mode = TeamRunMode::Simple;
    wf.current_task_utf8 = "Review the restore result.";
    wf.simple_execution_agent = "erasmus";
    wf.simple_supervisor_agent = "fenrus";
    wf.validation_agent_id = "fenrus";
    wf.tree_agents = {
        makeAgent("erasmus", "Erasmus", "leader", "working"),
        makeAgent("fenrus", "Fenrus", "leader", "supervising"),
    };

    MockWorkflowDelegate delegate;
    TeamWorkflowController controller(wf);
    controller.setDelegate(&delegate);

    controller.handleCompletedPrompt(
        "erasmus",
        "simple-execution-erasmus",
        "Restore path repaired and verified.");

    EXPECT_EQ(wf.phase, Phase::Validation);
    EXPECT_EQ(wf.validation_agent_id, "fenrus");
    ASSERT_FALSE(delegate.dispatches.empty());
    EXPECT_EQ(delegate.dispatches.back().agent_id, "fenrus");
    EXPECT_TRUE(team_app::startsWith(delegate.dispatches.back().tag, "fenrus-validation"));
    ASSERT_NE(team_app::findTreeAgent(wf.tree_agents, "erasmus"), nullptr);
    ASSERT_NE(team_app::findTreeAgent(wf.tree_agents, "fenrus"), nullptr);
    EXPECT_EQ(team_app::findTreeAgent(wf.tree_agents, "erasmus")->status, "awaiting_review");
    EXPECT_EQ(team_app::findTreeAgent(wf.tree_agents, "fenrus")->status, "reviewing");
}

TEST(TeamWorkflowControllerTest, AgentValidationFailReopensExecutionForErasmus) {
    TeamWorkflowState wf;
    wf.phase = Phase::Validation;
    wf.run_mode = TeamRunMode::Agent;
    wf.current_task_utf8 = "Finalize the restored summary.";
    wf.synthesis_result = "Initial final result.";
    wf.synthesis_agent_id = "erasmus";
    wf.validation_agent_id = "fenrus";
    wf.last_completed_response["erasmus"] = "Initial final result.";
    wf.tree_agents = {
        makeAgent("erasmus", "Erasmus", "leader", "reviewing"),
        makeAgent("fenrus", "Fenrus", "leader", "reviewing"),
    };

    MockWorkflowDelegate delegate;
    TeamWorkflowController controller(wf);
    controller.setDelegate(&delegate);

    controller.handleCompletedPrompt(
        "fenrus",
        "fenrus-validation",
        "I checked the repo output and the summary is missing the test result.\nVERDICT: FAIL\nFOLLOW_UP: NONE");

    EXPECT_EQ(wf.phase, Phase::Execution);
    ASSERT_FALSE(delegate.dispatches.empty());
    EXPECT_EQ(delegate.dispatches.back().agent_id, "erasmus");
    EXPECT_TRUE(team_app::startsWith(delegate.dispatches.back().tag, "validation-rework-erasmus"));
    ASSERT_NE(team_app::findTreeAgent(wf.tree_agents, "erasmus"), nullptr);
    ASSERT_NE(team_app::findTreeAgent(wf.tree_agents, "fenrus"), nullptr);
    EXPECT_EQ(team_app::findTreeAgent(wf.tree_agents, "erasmus")->status, "working");
    EXPECT_EQ(team_app::findTreeAgent(wf.tree_agents, "fenrus")->status, "waiting");
}

TEST(TeamWorkflowControllerTest, FullValidationFailReopensSynthesisForErasmus) {
    TeamWorkflowState wf;
    wf.phase = Phase::Validation;
    wf.run_mode = TeamRunMode::Full;
    wf.current_task_utf8 = "Finalize the team result.";
    wf.synthesis_result = "Initial synthesis.";
    wf.synthesis_agent_id = "erasmus";
    wf.validation_agent_id = "fenrus";
    wf.tree_agents = {
        makeAgent("erasmus", "Erasmus", "leader", "supervising"),
        makeAgent("fenrus", "Fenrus", "leader", "reviewing"),
        makeAgent("worker-1", "Worker 1", "worker", "done"),
    };
    wf.worker_finished["worker-1"] = true;
    wf.last_completed_response["worker-1"] = "Worker output";

    MockWorkflowDelegate delegate;
    TeamWorkflowController controller(wf);
    controller.setDelegate(&delegate);

    controller.handleCompletedPrompt(
        "fenrus",
        "fenrus-validation",
        "The final synthesis ignored the worker evidence.\nVERDICT: FAIL\nFOLLOW_UP: NONE");

    EXPECT_EQ(wf.phase, Phase::Synthesis);
    ASSERT_FALSE(delegate.dispatches.empty());
    EXPECT_EQ(delegate.dispatches.back().agent_id, "erasmus");
    EXPECT_TRUE(team_app::startsWith(delegate.dispatches.back().tag, "validation-rework-erasmus"));
    ASSERT_NE(team_app::findTreeAgent(wf.tree_agents, "erasmus"), nullptr);
    ASSERT_NE(team_app::findTreeAgent(wf.tree_agents, "fenrus"), nullptr);
    EXPECT_EQ(team_app::findTreeAgent(wf.tree_agents, "erasmus")->status, "synthesizing");
    EXPECT_EQ(team_app::findTreeAgent(wf.tree_agents, "fenrus")->status, "supervising");
}

TEST(TeamWorkflowControllerTest, RedirectGuardDoesNotResetOnInstructionTextAlone) {
    TeamWorkflowState wf;
    wf.phase = Phase::Execution;
    wf.current_task_utf8 = "Keep worker-2 moving without replanning loops.";
    wf.tree_agents = {
        makeAgent("erasmus", "Erasmus", "leader", "supervising"),
        makeAgent("fenrus", "Fenrus", "leader", "supervising"),
        makeAgent("worker-2", "Worker 2", "worker", "planning"),
    };

    team_app::WorkerSubplanState state;
    state.assignment = "Implement the bounded cache fix.";
    state.plan = "SUBWORKER_COUNT: 0";
    state.subworkers_launched = false;
    state.synthesis_started = false;
    wf.worker_subplan_states["worker-2"] = state;
    wf.worker_redirects_without_progress["worker-2"] = 1;
    wf.worker_transcript_size_at_redirect["worker-2"] = 0;
    wf.worker_last_redirect_instruction["worker-2"] = "tighten the implementation plan";

    MockWorkflowDelegate delegate;
    delegate.derived_status_by_agent["worker-2"] = "planning";
    delegate.active_turn_by_agent["worker-2"] = false;
    delegate.transcript_by_agent["worker-2"] = "";

    TeamWorkflowController controller(wf);
    controller.setDelegate(&delegate);
    wf.worker_progress_marker_at_redirect["worker-2"] =
        controller.buildWorkerRedirectProgressMarker("worker-2");

    const int applied = controller.applySupervisorDirectives(
        "fenrus",
        "worker-2: REDIRECT | Switch to a direct implementation plan now.");

    EXPECT_EQ(applied, 1);
    ASSERT_EQ(delegate.dispatches.size(), 1u);
    EXPECT_EQ(delegate.dispatches.front().agent_id, "worker-2");
    EXPECT_EQ(wf.worker_redirects_without_progress["worker-2"], 2);

    const int blocked = controller.applySupervisorDirectives(
        "fenrus",
        "worker-2: REDIRECT | Stop replanning and just implement the change.");

    EXPECT_EQ(blocked, 0);
    EXPECT_EQ(delegate.dispatches.size(), 1u);
    ASSERT_FALSE(delegate.chat_lines.empty());
    EXPECT_NE(delegate.chat_lines.back().second.find(
                  "has not shown meaningful new output or changed state"),
              std::string::npos);
}

TEST(TeamWorkflowControllerTest,
     ApplySupervisorDirectivesClearsStaleCompletionReviewBeforeRedirect) {
    TeamWorkflowState wf;
    wf.phase = Phase::Execution;
    wf.run_mode = TeamRunMode::Full;
    wf.tree_agents = {
        makeAgent("erasmus", "Erasmus", "leader", "supervising", {
            makeAgent("worker-1", "Worker 1", "worker", "awaiting_review"),
        }),
        makeAgent("fenrus", "Fenrus", "leader", "reviewing"),
    };
    wf.last_completed_response["worker-1"] =
        "I was counting the tram stops when the moon asked whether I had a spare ticket.";
    wf.completion_review_states["worker-1"] = CompletionReviewState{
        .primary_reviewer = "fenrus",
        .active_review_round = 1,
    };
    team_app::ReviewGate gate;
    gate.id = "review-gate-stale";
    gate.scope_id = "worker-1";
    gate.stage = "completion";
    gate.blocking_reviewer = "fenrus";
    gate.active = true;
    gate.decision = "pending";
    wf.review_gates[gate.id] = gate;

    MockWorkflowDelegate delegate;
    TeamWorkflowController controller(wf);
    controller.setDelegate(&delegate);
    const std::vector<std::string> allowed_targets = {"worker-1"};

    const int applied = controller.applySupervisorDirectives(
        "erasmus",
        "worker-1: REDIRECT | Return only the exact single line now.",
        &allowed_targets);

    EXPECT_EQ(applied, 1);
    EXPECT_FALSE(wf.completion_review_states.contains("worker-1"));
    EXPECT_FALSE(wf.review_gates.contains("review-gate-stale"));
    ASSERT_EQ(delegate.dispatches.size(), 1u);
    EXPECT_EQ(delegate.dispatches.front().agent_id, "worker-1");
    EXPECT_TRUE(team_app::startsWith(delegate.dispatches.front().tag, "worker-1-redirect"));
}

TEST(TeamWorkflowControllerTest, FinishWorkerSubplanReviewCanLaunchDirectWorkerExecution) {
    TeamWorkflowState wf;
    wf.phase = Phase::Execution;
    wf.current_task_utf8 = "Repair restore flow and verify it.";
    wf.target_project_path = "C:/repo/team";
    wf.active_worker_count = 1;
    wf.tree_agents = {
        makeAgent("erasmus", "Erasmus", "leader", "supervising", {
            makeAgent("worker-1", "Worker 1", "worker", "planning"),
        }),
        makeAgent("fenrus", "Fenrus", "leader", "reviewing"),
    };
    wf.worker_subplan_states["worker-1"].assignment = "Own the restore lane.";
    wf.worker_subplan_states["worker-1"].plan =
        "EXECUTION_MODE: DIRECT\n"
        "- Repair the restore path.\n"
        "- Run the focused restore test.";
    wf.worker_subplan_states["worker-1"].erasmus_review = "DECISION: APPROVE";
    wf.worker_subplan_states["worker-1"].fenrus_review = "DECISION: APPROVE";
    wf.worker_subplan_states["worker-1"].erasmus_review_complete = true;
    wf.worker_subplan_states["worker-1"].fenrus_review_complete = true;

    MockWorkflowDelegate delegate;
    TeamWorkflowController controller(wf);
    controller.setDelegate(&delegate);

    controller.finishWorkerSubplanReview("worker-1");

    ASSERT_EQ(delegate.dispatches.size(), 1u);
    EXPECT_EQ(delegate.dispatches[0].agent_id, "worker-1");
    EXPECT_TRUE(team_app::startsWith(delegate.dispatches[0].tag, "worker-1-task-"));
    EXPECT_TRUE(wf.worker_subplan_states["worker-1"].execute_directly);
    ASSERT_NE(team_app::findTreeAgent(wf.tree_agents, "worker-1"), nullptr);
    EXPECT_TRUE(team_app::findTreeAgent(wf.tree_agents, "worker-1")->children.empty());
}

TEST(TeamWorkflowControllerTest, SubworkerPromptsInheritParentContextContract) {
    TeamWorkflowState wf;
    wf.phase = Phase::Execution;
    wf.current_task_utf8 = "Repair restore flow and verify it.";
    wf.target_project_path = "C:/repo/team";
    wf.active_worker_count = 1;
    wf.tree_agents = {
        makeAgent("erasmus", "Erasmus", "leader", "supervising", {
            makeAgent("worker-1", "Worker 1", "worker", "planning"),
        }),
        makeAgent("fenrus", "Fenrus", "leader", "reviewing"),
    };
    wf.worker_subplan_states["worker-1"].assignment = "Own the restore lane.";
    wf.worker_subplan_states["worker-1"].plan =
        "SUBWORKER_COUNT: 2\n\n"
        "Subworker 1\n"
        "- Repair the restore writer.\n\n"
        "Subworker 2\n"
        "- Add focused restore verification.";
    wf.worker_subplan_states["worker-1"].lane_state.context_contract =
        contextContractObject(1, "src/team_app/session_restore_service.cpp");
    wf.worker_subplan_states["worker-1"].erasmus_review = "DECISION: APPROVE";
    wf.worker_subplan_states["worker-1"].fenrus_review = "DECISION: APPROVE";
    wf.worker_subplan_states["worker-1"].erasmus_review_complete = true;
    wf.worker_subplan_states["worker-1"].fenrus_review_complete = true;

    MockWorkflowDelegate delegate;
    TeamWorkflowController controller(wf);
    controller.setDelegate(&delegate);

    controller.finishWorkerSubplanReview("worker-1");

    ASSERT_EQ(delegate.dispatches.size(), 2u);
    EXPECT_EQ(delegate.dispatches[0].agent_id, "worker-1-subworker-1");
    EXPECT_EQ(delegate.dispatches[1].agent_id, "worker-1-subworker-2");
    EXPECT_NE(delegate.dispatches[0].prompt.find("Inherited Context Contract From Erasmus"),
              std::string::npos);
    EXPECT_NE(delegate.dispatches[0].prompt.find(
                  "CONTEXT_AREA: src/team_app/session_restore_service.cpp lane 1"),
              std::string::npos);
    EXPECT_NE(delegate.dispatches[0].prompt.find("must not broaden it"),
              std::string::npos);
}

TEST(TeamWorkflowControllerTest,
     HandleCompletedPromptRetriesExactOperationalWorkerWhenReplyOnlyRestatesPlan) {
    TeamWorkflowState wf;
    wf.phase = Phase::Execution;
    wf.run_mode = TeamRunMode::Full;
    wf.current_task_utf8 =
        "Operational coordination task. Do not inspect the repo. Use exact launch commands and preserve the worker-to-command mapping.";
    wf.target_project_path = "C:/repo/team";
    wf.active_worker_count = 1;
    wf.tree_agents = {
        makeAgent("erasmus", "Erasmus", "leader", "supervising"),
        makeAgent("fenrus", "Fenrus", "leader", "supervising"),
        makeAgent("worker-1", "Worker 1", "worker", "working"),
    };
    wf.worker_subplan_states["worker-1"].assignment =
        "Run python timed_writer.py --worker-id 1 --output worker_1_output.txt --iterations 5 --interval-seconds 10.";
    wf.worker_subplan_states["worker-1"].plan =
        "EXECUTION_MODE: DIRECT\n"
        "Run the exact command and report the concrete file facts.";
    wf.worker_subplan_states["worker-1"].execute_directly = true;

    MockWorkflowDelegate delegate;
    TeamWorkflowController controller(wf);
    controller.setDelegate(&delegate);

    controller.handleCompletedPrompt(
        "worker-1",
        "worker-1-task-1",
        "WORKER_COUNT: 5\n"
        "1. Launch workers 1-5 immediately.\n"
        "2. Verification pass 1 checks uniqueness and hashes.\n"
        "3. Verification pass 2 repeats the checks.\n"
        "4. Fenrus review ends with DECISION: EXECUTE.\n");

    ASSERT_EQ(delegate.dispatches.size(), 1u);
    EXPECT_EQ(delegate.dispatches.front().agent_id, "worker-1");
    EXPECT_TRUE(team_app::startsWith(delegate.dispatches.front().tag, "worker-1-operational-retry-"));
    ASSERT_NE(team_app::findTreeAgent(wf.tree_agents, "worker-1"), nullptr);
    EXPECT_EQ(team_app::findTreeAgent(wf.tree_agents, "worker-1")->status, "working");
    EXPECT_FALSE(wf.completion_review_states.contains("worker-1"));
}

TEST(TeamWorkflowControllerTest,
     HandleCompletedPromptStartsReviewForExactOperationalWorkerWithConcreteEvidence) {
    TeamWorkflowState wf;
    wf.phase = Phase::Execution;
    wf.run_mode = TeamRunMode::Full;
    wf.current_task_utf8 =
        "Operational coordination task. Do not inspect the repo. Use exact launch commands and preserve the worker-to-command mapping.";
    wf.target_project_path = "C:/repo/team";
    wf.active_worker_count = 1;
    wf.tree_agents = {
        makeAgent("erasmus", "Erasmus", "leader", "supervising"),
        makeAgent("fenrus", "Fenrus", "leader", "supervising"),
        makeAgent("worker-1", "Worker 1", "worker", "working"),
    };
    wf.worker_subplan_states["worker-1"].assignment =
        "Run python timed_writer.py --worker-id 1 --output worker_1_output.txt --iterations 5 --interval-seconds 10.";
    wf.worker_subplan_states["worker-1"].plan =
        "EXECUTION_MODE: DIRECT\n"
        "Run the exact command and report the concrete file facts.";
    wf.worker_subplan_states["worker-1"].execute_directly = true;
    wf.last_completed_response["worker-1"] =
        "worker_1_output.txt exists: true\n"
        "line count: 5\n"
        "last line: worker=1 tick=5 ts=2026-04-23T08:12:10Z\n"
        "sha256: a3f09d1cbb7798ef4e2cd5fd8f3aa991";

    MockWorkflowDelegate delegate;
    TeamWorkflowController controller(wf);
    controller.setDelegate(&delegate);

    controller.handleCompletedPrompt(
        "worker-1",
        "worker-1-task-1",
        wf.last_completed_response["worker-1"]);

    ASSERT_EQ(delegate.dispatches.size(), 1u);
    EXPECT_EQ(delegate.dispatches.front().agent_id, "fenrus");
    EXPECT_NE(delegate.dispatches.front().tag.find("worker-1-review-by-fenrus"), std::string::npos);
    EXPECT_TRUE(wf.completion_review_states.contains("worker-1"));
}

TEST(TeamWorkflowControllerTest,
     HandleCompletedPromptAcceptsExactOperationalWorkerWhenOwnedArtifactExists) {
    const auto fixture_dir = makeArtifactFixtureDir("accepts_exact_artifact");
    writeTimedWorkerArtifact(fixture_dir, 1);

    TeamWorkflowState wf;
    wf.phase = Phase::Execution;
    wf.run_mode = TeamRunMode::Full;
    wf.current_task_utf8 =
        "Operational coordination task. Do not inspect the repo. Use exact launch commands and preserve the worker-to-command mapping.";
    wf.target_project_path = pathUtf8(fixture_dir);
    wf.active_worker_count = 1;
    wf.workers_launched = true;
    wf.tree_agents = {
        makeAgent("erasmus", "Erasmus", "leader", "supervising"),
        makeAgent("fenrus", "Fenrus", "leader", "supervising"),
        makeAgent("worker-1", "Worker 1", "worker", "working"),
    };
    wf.worker_subplan_states["worker-1"].assignment =
        "Run python timed_writer.py --worker-id 1 --output worker_1_output.txt --iterations 5 --interval-seconds 10.";
    wf.worker_subplan_states["worker-1"].plan =
        "EXECUTION_MODE: DIRECT\n"
        "Run the exact command and report the concrete file facts.";
    wf.worker_subplan_states["worker-1"].execute_directly = true;

    Workstream ws;
    ws.id = "workstream-2";
    ws.agent_id = "worker-1";
    ws.meta.status = "working";
    wf.workstreams[ws.id] = ws;

    MockWorkflowDelegate delegate;
    TeamWorkflowController controller(wf);
    controller.setDelegate(&delegate);

    controller.handleCompletedPrompt(
        "worker-1",
        "worker-1-task-1",
        "worker_1_output.txt exists: true\n"
        "line count: 5\n"
        "last line: worker=1 tick=5 ts=2026-04-23T08:12:15Z sha256=abc123def4567890abc123def4567890");

    EXPECT_TRUE(wf.worker_finished["worker-1"]);
    EXPECT_EQ(wf.workers_done, 1);
    EXPECT_TRUE(wf.workstreams["workstream-2"].accepted);
    EXPECT_EQ(wf.workstreams["workstream-2"].meta.status, "approved");
    EXPECT_FALSE(wf.completion_review_states.contains("worker-1"));
    EXPECT_EQ(team_app::findTreeAgent(wf.tree_agents, "worker-1")->status, "done");
    EXPECT_TRUE(delegate.dispatches.empty());
}

TEST(TeamWorkflowControllerTest,
     HandleCompletedPromptAcceptsExactSharedFileCommandWithRepeatedLineOptions) {
    const auto fixture_dir = makeArtifactFixtureDir("accepts_exact_shared_file_command_lines");
    {
        std::ofstream output(fixture_dir / "story_dialog.txt", std::ios::binary);
        ASSERT_TRUE(output.good());
        output << "Explorer: The bridge has vanished.\n"
               << "Explorer: Lanterns on water mean someone crossed at dusk.\n"
               << "Explorer: I see fresh footprints beyond the reeds.\n";
    }

    TeamWorkflowState wf;
    wf.phase = Phase::Execution;
    wf.run_mode = TeamRunMode::Full;
    wf.current_task_utf8 =
        "Work only in: " + pathUtf8(fixture_dir) + "\n\n"
        "Full mode. Return only a short plan that starts with `WORKER_COUNT: 5`.\n"
        "Operational coordination only. No coding, no repo exploration, no extra helper scripts.\n"
        "`append_dialog_line.py` already exists and must stay unchanged.\n"
        "All five workers must be used.\n"
        "Each worker runs exactly its mapped command once; each command appends that worker's three assigned lines.\n"
        "Keep this exact mapping:\n"
        "1: story_dialog.txt => `python append_dialog_line.py --file \"story_dialog.txt\" --worker-id 1 --line \"Explorer: The bridge has vanished.\" --line \"Explorer: Lanterns on water mean someone crossed at dusk.\" --line \"Explorer: I see fresh footprints beyond the reeds.\"`\n"
        "Keep the file to exactly fifteen non-empty lines total.\n";
    wf.target_project_path = pathUtf8(fixture_dir);
    wf.active_worker_count = 5;
    wf.workers_launched = true;
    wf.tree_agents = {
        makeAgent("erasmus", "Erasmus", "leader", "supervising"),
        makeAgent("fenrus", "Fenrus", "leader", "supervising"),
        makeAgent("worker-1", "Worker 1", "worker", "working"),
        makeAgent("worker-2", "Worker 2", "worker", "waiting"),
    };
    wf.worker_subplan_states["worker-1"].assignment =
        "Worker 1\n"
        "- Target file: `story_dialog.txt`\n"
        "- Command: `python append_dialog_line.py --file \"story_dialog.txt\" --worker-id 1 --line \"Explorer: The bridge has vanished.\" --line \"Explorer: Lanterns on water mean someone crossed at dusk.\" --line \"Explorer: I see fresh footprints beyond the reeds.\"`";
    wf.worker_subplan_states["worker-1"].plan =
        "EXECUTION_MODE: DIRECT\n"
        "Run the exact mapped command once and report the concrete artifact facts.";
    wf.worker_subplan_states["worker-1"].execute_directly = true;

    Workstream ws;
    ws.id = "workstream-2";
    ws.agent_id = "worker-1";
    ws.meta.status = "working";
    wf.workstreams[ws.id] = ws;

    ASSERT_TRUE(team_app::isExactCommandOperationalTask(wf));
    const auto parsed_lines = team_app::extractCommandOptionValuesLocal(
        wf.worker_subplan_states["worker-1"].assignment + "\n" +
            wf.worker_subplan_states["worker-1"].plan,
        "--line");
    ASSERT_EQ(parsed_lines.size(), 3u);
    EXPECT_EQ(parsed_lines[0], "Explorer: The bridge has vanished.");
    EXPECT_EQ(parsed_lines[1], "Explorer: Lanterns on water mean someone crossed at dusk.");
    EXPECT_EQ(parsed_lines[2], "Explorer: I see fresh footprints beyond the reeds.");
    ASSERT_TRUE(team_app::buildRecoveredWorkerResultFromArtifact(
        wf, "worker-1", wf.worker_subplan_states["worker-1"], 0));

    MockWorkflowDelegate delegate;
    TeamWorkflowController controller(wf);
    controller.setDelegate(&delegate);

    controller.handleCompletedPrompt(
        "worker-1",
        "worker-1-task-1",
        "`story_dialog.txt`\n"
        "- Append command: succeeded\n"
        "- Script output count: `3`\n"
        "- File line count: `3`\n"
        "- Last line: `Explorer: I see fresh footprints beyond the reeds.`\n"
        "- Timestamp: `2026-05-06T18:51:18.6607804+03:00`\n"
        "- SHA256: `57C53A6F6BED36964280EDB64B09390C9C375D02F216EA8A89288BB44080223A`\n");

    EXPECT_TRUE(wf.worker_finished["worker-1"]);
    EXPECT_TRUE(wf.workstreams["workstream-2"].accepted);
    EXPECT_EQ(wf.workstreams["workstream-2"].meta.status, "approved");
    EXPECT_FALSE(wf.completion_review_states.contains("worker-1"));
    ASSERT_NE(team_app::findTreeAgent(wf.tree_agents, "worker-1"), nullptr);
    EXPECT_EQ(team_app::findTreeAgent(wf.tree_agents, "worker-1")->status, "done");
}

TEST(TeamWorkflowControllerTest,
     HandleCompletedPromptAcceptsSerialSharedFileContributionWhenArtifactMatchesOwnedProgress) {
    const auto fixture_dir = makeArtifactFixtureDir("accepts_serial_shared_file_artifact");
    {
        std::ofstream output(fixture_dir / "story_dialog.txt", std::ios::binary);
        output << "Hello there, who's at the door?\n";
    }

    TeamWorkflowState wf;
    wf.phase = Phase::Execution;
    wf.run_mode = TeamRunMode::Full;
    wf.current_task_utf8 =
        "Work only in: " + pathUtf8(fixture_dir) + "\n\n"
        "Full mode. Return only a short plan that starts with `WORKER_COUNT: 5`.\n"
        "Create `story_dialog.txt` in the working directory.\n"
        "Write a simple coherent five-line dialog where each worker contributes exactly one line in turn.\n"
        "Worker 2 appends line 2 responding to Worker 1.\n"
        "Worker 5 appends line 5 that resolves the dialog cleanly.\n"
        "Keep the file to exactly five non-empty lines total.\n"
        "Fenrus should keep the explicit five-worker turn-taking structure unless a worker assignment is missing or contradictory.\n";
    wf.target_project_path = pathUtf8(fixture_dir);
    wf.active_worker_count = 5;
    wf.workers_launched = true;
    wf.tree_agents = {
        makeAgent("erasmus", "Erasmus", "leader", "supervising"),
        makeAgent("fenrus", "Fenrus", "leader", "supervising"),
        makeAgent("worker-1", "Worker 1", "worker", "working"),
    };
    wf.worker_subplan_states["worker-1"].assignment = "Write line 1 in story_dialog.txt.";
    wf.worker_subplan_states["worker-1"].plan =
        "EXECUTION_MODE: DIRECT\nWrite line 1 only.";
    wf.worker_subplan_states["worker-1"].execute_directly = true;

    Workstream ws;
    ws.id = "workstream-2";
    ws.agent_id = "worker-1";
    ws.meta.status = "working";
    wf.workstreams[ws.id] = ws;

    MockWorkflowDelegate delegate;
    TeamWorkflowController controller(wf);
    controller.setDelegate(&delegate);

    controller.handleCompletedPrompt(
        "worker-1",
        "worker-1-task-1",
        "Current line count: `1`\nExact line added: `Hello there, who's at the door?`");

    EXPECT_TRUE(wf.worker_finished["worker-1"]);
    EXPECT_TRUE(wf.workstreams["workstream-2"].accepted);
    EXPECT_FALSE(wf.completion_review_states.contains("worker-1"));
    EXPECT_EQ(team_app::findTreeAgent(wf.tree_agents, "worker-1")->status, "done");
}

TEST(TeamWorkflowControllerTest,
     HandleCompletedPromptAcceptsStructuredSerialSharedFileReplyWhenArtifactMatches) {
    const auto fixture_dir = makeArtifactFixtureDir("accepts_structured_serial_shared_file_reply");
    {
        std::ofstream output(fixture_dir / "story_dialog.txt", std::ios::binary);
        ASSERT_TRUE(output.good());
        output << "Hello, is anyone there?\n"
               << "Yes, I'm here.\n"
               << "Great, I needed that.\n";
    }

    TeamWorkflowState wf;
    wf.phase = Phase::Execution;
    wf.run_mode = TeamRunMode::Full;
    wf.current_task_utf8 =
        "Work only in: " + pathUtf8(fixture_dir) + "\n\n"
        "Full mode. Return only a short plan that starts with `WORKER_COUNT: 5`.\n"
        "Create `story_dialog.txt` in the working directory.\n"
        "Write a simple coherent five-line dialog where each worker contributes exactly one line in turn.\n"
        "Worker 3 appends line 3 continuing the exchange.\n"
        "Keep the file to exactly five non-empty lines total.\n";
    wf.target_project_path = pathUtf8(fixture_dir);
    wf.active_worker_count = 5;
    wf.workers_launched = true;
    wf.tree_agents = {
        makeAgent("erasmus", "Erasmus", "leader", "supervising"),
        makeAgent("fenrus", "Fenrus", "leader", "supervising"),
        makeAgent("worker-1", "Worker 1", "worker", "done"),
        makeAgent("worker-2", "Worker 2", "worker", "done"),
        makeAgent("worker-3", "Worker 3", "worker", "working"),
        makeAgent("worker-4", "Worker 4", "worker", "waiting"),
    };
    wf.worker_finished["worker-1"] = true;
    wf.worker_finished["worker-2"] = true;
    wf.last_completed_response["worker-1"] = "lane 1 done";
    wf.last_completed_response["worker-2"] = "lane 2 done";

    wf.worker_subplan_states["worker-3"].assignment =
        "Worker 3\nDependencies: Worker 2\nAppend line 3 in `story_dialog.txt`, continuing the exchange in one short line.";
    wf.worker_subplan_states["worker-3"].plan =
        "Worker 3\nDependencies: Worker 2\nAppend line 3 in `story_dialog.txt`, continuing the exchange in one short line.";
    wf.worker_subplan_states["worker-3"].execute_directly = true;

    Workstream ws3;
    ws3.id = "workstream-6";
    ws3.agent_id = "worker-3";
    ws3.assignment = wf.worker_subplan_states["worker-3"].assignment;
    ws3.execution_contract = wf.worker_subplan_states["worker-3"].plan;
    ws3.meta.status = "working";
    wf.workstreams[ws3.id] = ws3;

    wf.worker_subplan_states["worker-4"].assignment =
        "Worker 4\nDependencies: Worker 3\nAppend line 4 in `story_dialog.txt` with a small surprising turn.";
    wf.worker_subplan_states["worker-4"].plan =
        "Worker 4\nDependencies: Worker 3\nAppend line 4 in `story_dialog.txt` with a small surprising turn.";
    wf.worker_subplan_states["worker-4"].execute_directly = true;

    Workstream ws4;
    ws4.id = "workstream-8";
    ws4.agent_id = "worker-4";
    ws4.assignment = wf.worker_subplan_states["worker-4"].assignment;
    ws4.execution_contract = wf.worker_subplan_states["worker-4"].plan;
    ws4.meta.status = "blocked";
    ws4.meta.dependencies = {"worker-3"};
    wf.workstreams[ws4.id] = ws4;

    MockWorkflowDelegate delegate;
    TeamWorkflowController controller(wf);
    controller.setDelegate(&delegate);

    controller.handleCompletedPrompt(
        "worker-3",
        "worker-3-task-10",
        "Checking `story_dialog.txt` and appending the assigned third line exactly once, then verifying the file state.\n"
        "FILE: story_dialog.txt\n"
        "COUNT: 3\n"
        "LINE: Great, I needed that.");

    EXPECT_TRUE(wf.worker_finished["worker-3"]);
    EXPECT_TRUE(wf.workstreams["workstream-6"].accepted);
    EXPECT_EQ(wf.workstreams["workstream-6"].meta.status, "approved");
    EXPECT_FALSE(wf.completion_review_states.contains("worker-3"));
    EXPECT_EQ(team_app::findTreeAgent(wf.tree_agents, "worker-3")->status, "done");
    ASSERT_FALSE(delegate.dispatches.empty());
    EXPECT_EQ(delegate.dispatches.back().agent_id, "worker-4");
    EXPECT_TRUE(team_app::startsWith(delegate.dispatches.back().tag, "worker-4-task-"));
    EXPECT_NE(wf.last_completed_response["worker-3"].find("Verified completed serial shared-file contribution"),
              std::string::npos);
}

TEST(TeamWorkflowControllerTest,
     HandleCompletedPromptRejectsSerialSharedFileReplyWhenOwnedLineIsMissing) {
    const auto fixture_dir = makeArtifactFixtureDir("rejects_serial_shared_file_wrong_owned_line");
    {
        std::ofstream output(fixture_dir / "story_dialog.txt", std::ios::binary);
        ASSERT_TRUE(output.good());
        output << "Explorer: The bridge has vanished.\n"
               << "Skeptic: Bridges do not vanish; people hide them.\n"
               << "Mediator: Follow the lights, and argue after breakfast.\n";
    }

    TeamWorkflowState wf;
    wf.phase = Phase::Execution;
    wf.run_mode = TeamRunMode::Full;
    wf.current_task_utf8 =
        "Work only in: " + pathUtf8(fixture_dir) + "\n\n"
        "Full mode. Return only a short plan that starts with `WORKER_COUNT: 5`.\n"
        "Create `story_dialog.txt` in the working directory.\n"
        "Write a simple coherent five-line dialog where each worker contributes exactly one line in turn.\n"
        "Worker 3 appends line 3 continuing the exchange.\n"
        "Keep the file to exactly five non-empty lines total.\n";
    wf.target_project_path = pathUtf8(fixture_dir);
    wf.active_worker_count = 5;
    wf.workers_launched = true;
    wf.tree_agents = {
        makeAgent("erasmus", "Erasmus", "leader", "supervising"),
        makeAgent("fenrus", "Fenrus", "leader", "supervising"),
        makeAgent("worker-1", "Worker 1", "worker", "done"),
        makeAgent("worker-2", "Worker 2", "worker", "done"),
        makeAgent("worker-3", "Worker 3", "worker", "working"),
        makeAgent("worker-4", "Worker 4", "worker", "waiting"),
    };
    wf.worker_finished["worker-1"] = true;
    wf.worker_finished["worker-2"] = true;
    wf.worker_subplan_states["worker-3"].assignment =
        "Worker 3\nDependencies: Worker 2\nAppend line 3: `Builder: Then I will build us a louder one.` to `story_dialog.txt`.";
    wf.worker_subplan_states["worker-3"].plan =
        "Worker 3\nDependencies: Worker 2\nAppend line 3: `Builder: Then I will build us a louder one.` to `story_dialog.txt`.";
    wf.worker_subplan_states["worker-3"].execute_directly = true;

    MockWorkflowDelegate delegate;
    TeamWorkflowController controller(wf);
    controller.setDelegate(&delegate);

    controller.handleCompletedPrompt(
        "worker-3",
        "worker-3-task-10",
        "FILE: story_dialog.txt\n"
        "COUNT: 3\n"
        "LINE: Mediator: Follow the lights, and argue after breakfast.");

    ASSERT_EQ(delegate.dispatches.size(), 1u);
    EXPECT_EQ(delegate.dispatches.back().agent_id, "worker-3");
    EXPECT_TRUE(team_app::startsWith(delegate.dispatches.back().tag, "worker-3-serial-shared-file-retry-1"));
    EXPECT_FALSE(wf.worker_finished["worker-3"]);
    EXPECT_FALSE(wf.completion_review_states.contains("worker-3"));
    ASSERT_NE(team_app::findTreeAgent(wf.tree_agents, "worker-4"), nullptr);
    EXPECT_EQ(team_app::findTreeAgent(wf.tree_agents, "worker-4")->status, "waiting");
}

TEST(TeamWorkflowControllerTest,
     HandleCompletedPromptRetriesSerialSharedFileContributionWhenArtifactDidNotAdvance) {
    const auto fixture_dir = makeArtifactFixtureDir("retries_serial_shared_file_without_progress");
    {
        std::ofstream output(fixture_dir / "story_dialog.txt", std::ios::binary);
        ASSERT_TRUE(output.good());
        output << "Mira: Did you hear that bell?\n";
    }

    TeamWorkflowState wf;
    wf.phase = Phase::Execution;
    wf.run_mode = TeamRunMode::Full;
    wf.current_task_utf8 =
        "Work only in: " + pathUtf8(fixture_dir) + "\n\n"
        "Full mode. Return only a short plan that starts with `WORKER_COUNT: 5`.\n"
        "Create `story_dialog.txt` in the working directory.\n"
        "Write a simple coherent five-line dialog where each worker contributes exactly one line in turn.\n"
        "Worker 2 appends line 2 responding to Worker 1.\n"
        "Keep the file to exactly five non-empty lines total.\n";
    wf.target_project_path = pathUtf8(fixture_dir);
    wf.tree_agents = {
        makeAgent("erasmus", "Erasmus", "leader", "supervising"),
        makeAgent("fenrus", "Fenrus", "leader", "supervising"),
        makeAgent("worker-2", "Worker 2", "worker", "working"),
    };
    wf.worker_subplan_states["worker-2"].assignment =
        "Worker 2\nDependencies: Worker 1\nAppend line 2 to `story_dialog.txt` as a short reply to line 1.";
    wf.worker_subplan_states["worker-2"].plan =
        "Worker 2\nDependencies: Worker 1\nAppend line 2 to `story_dialog.txt` as a short reply to line 1.";

    MockWorkflowDelegate delegate;
    TeamWorkflowController controller(wf);
    controller.setDelegate(&delegate);

    controller.handleCompletedPrompt(
        "worker-2",
        "worker-2-task-1",
        "Checking `story_dialog.txt` for Worker 1's line, then I’ll append Worker 2’s reply and verify the file state.");

    ASSERT_EQ(delegate.dispatches.size(), 1u);
    EXPECT_EQ(delegate.dispatches.back().agent_id, "worker-2");
    EXPECT_TRUE(team_app::startsWith(delegate.dispatches.back().tag, "worker-2-serial-shared-file-retry-1"));
    EXPECT_NE(delegate.dispatches.back().prompt.find("must leave `story_dialog.txt` at exactly 2 non-empty lines"),
              std::string::npos);
    EXPECT_NE(delegate.dispatches.back().prompt.find("- Non-empty line count: 1"),
              std::string::npos);
    EXPECT_FALSE(wf.completion_review_states.contains("worker-2"));
    EXPECT_EQ(wf.worker_redirects_without_progress["worker-2"], 1);
    ASSERT_NE(team_app::findTreeAgent(wf.tree_agents, "worker-2"), nullptr);
    EXPECT_EQ(team_app::findTreeAgent(wf.tree_agents, "worker-2")->status, "working");
}

TEST(TeamWorkflowControllerTest,
     HandleCompletedPromptStartsReviewAfterSerialSharedFileRetryLimitIsHit) {
    const auto fixture_dir = makeArtifactFixtureDir("serial_shared_file_retry_limit");
    {
        std::ofstream output(fixture_dir / "story_dialog.txt", std::ios::binary);
        ASSERT_TRUE(output.good());
        output << "Mira: Did you hear that bell?\n";
    }

    TeamWorkflowState wf;
    wf.phase = Phase::Execution;
    wf.run_mode = TeamRunMode::Full;
    wf.current_task_utf8 =
        "Work only in: " + pathUtf8(fixture_dir) + "\n\n"
        "Full mode. Return only a short plan that starts with `WORKER_COUNT: 5`.\n"
        "Create `story_dialog.txt` in the working directory.\n"
        "Write a simple coherent five-line dialog where each worker contributes exactly one line in turn.\n"
        "Worker 2 appends line 2 responding to Worker 1.\n"
        "Keep the file to exactly five non-empty lines total.\n";
    wf.target_project_path = pathUtf8(fixture_dir);
    wf.tree_agents = {
        makeAgent("erasmus", "Erasmus", "leader", "supervising"),
        makeAgent("fenrus", "Fenrus", "leader", "supervising"),
        makeAgent("worker-2", "Worker 2", "worker", "working"),
    };
    wf.worker_subplan_states["worker-2"].assignment =
        "Worker 2\nDependencies: Worker 1\nAppend line 2 to `story_dialog.txt` as a short reply to line 1.";
    wf.worker_subplan_states["worker-2"].plan =
        "Worker 2\nDependencies: Worker 1\nAppend line 2 to `story_dialog.txt` as a short reply to line 1.";
    wf.worker_redirects_without_progress["worker-2"] = team_app::kMaxRedirectsWithoutProgress;

    MockWorkflowDelegate delegate;
    TeamWorkflowController controller(wf);
    controller.setDelegate(&delegate);

    controller.handleCompletedPrompt(
        "worker-2",
        "worker-2-serial-shared-file-retry-2",
        "Still preparing the file update.");

    ASSERT_EQ(delegate.dispatches.size(), 1u);
    EXPECT_EQ(delegate.dispatches.back().agent_id, "fenrus");
    EXPECT_TRUE(team_app::startsWith(delegate.dispatches.back().tag, "worker-2-review-by-fenrus"));
    EXPECT_TRUE(wf.completion_review_states.contains("worker-2"));
    ASSERT_NE(team_app::findTreeAgent(wf.tree_agents, "worker-2"), nullptr);
    EXPECT_EQ(team_app::findTreeAgent(wf.tree_agents, "worker-2")->status, "awaiting_review");
}

TEST(TeamWorkflowControllerTest,
     RepairInconsistentAgentStatesPromotesAcceptedExactArtifactAndClearsReview) {
    const auto fixture_dir = makeArtifactFixtureDir("repairs_exact_artifact_review");
    writeTimedWorkerArtifact(fixture_dir, 1);

    TeamWorkflowState wf;
    wf.phase = Phase::Execution;
    wf.run_mode = TeamRunMode::Full;
    wf.current_task_utf8 =
        "Operational coordination task. Do not inspect the repo. Use exact launch commands and preserve the worker-to-command mapping.";
    wf.target_project_path = pathUtf8(fixture_dir);
    wf.active_worker_count = 1;
    wf.workers_launched = true;
    wf.tree_agents = {
        makeAgent("erasmus", "Erasmus", "leader", "supervising"),
        makeAgent("fenrus", "Fenrus", "leader", "reviewing"),
        makeAgent("worker-1", "Worker 1", "worker", "awaiting_review"),
    };
    wf.worker_subplan_states["worker-1"].assignment =
        "Run python timed_writer.py --worker-id 1 --output worker_1_output.txt --iterations 5 --interval-seconds 10.";
    wf.worker_subplan_states["worker-1"].plan =
        "EXECUTION_MODE: DIRECT\n"
        "Run the exact command and report the concrete file facts.";
    wf.worker_subplan_states["worker-1"].execute_directly = true;
    wf.worker_finished["worker-1"] = false;

    Workstream ws;
    ws.id = "workstream-2";
    ws.agent_id = "worker-1";
    ws.meta.status = "reviewing";
    ws.meta.latest_rationale = "artifact_recovery_accepted";
    ws.meta.latest_reviewer_note =
        "Team App verified the exact-command output artifact and accepted the lane without a redundant review turn";
    ws.accepted = false;
    wf.workstreams[ws.id] = ws;

    CompletionReviewState review;
    review.primary_reviewer = "fenrus";
    review.primary_review_complete = false;
    wf.completion_review_states["worker-1"] = review;

    MockWorkflowDelegate delegate;
    TeamWorkflowController controller(wf);
    controller.setDelegate(&delegate);

    const bool recovered = controller.ensureCriticalReviewTurnsActive();

    EXPECT_TRUE(recovered);
    EXPECT_TRUE(wf.worker_finished["worker-1"]);
    EXPECT_EQ(wf.workers_done, 1);
    EXPECT_TRUE(wf.workstreams["workstream-2"].accepted);
    EXPECT_EQ(wf.workstreams["workstream-2"].meta.status, "approved");
    EXPECT_FALSE(wf.completion_review_states.contains("worker-1"));
    EXPECT_EQ(team_app::findTreeAgent(wf.tree_agents, "worker-1")->status, "done");
    bool saw_repair = false;
    for (const auto& [title, detail] : delegate.state_audit_reports) {
        if (title == "Recovered Accepted Artifact With Stale Review State" &&
            detail.find("worker-1") != std::string::npos) {
            saw_repair = true;
            break;
        }
    }
    EXPECT_TRUE(saw_repair);
}

TEST(TeamWorkflowControllerTest,
     RepairInconsistentAgentStatesPromotesAcceptedSharedFileArtifactAndClearsStaleState) {
    const auto fixture_dir = makeArtifactFixtureDir("repairs_shared_file_artifact_state");
    {
        std::ofstream output(fixture_dir / "story_dialog.txt", std::ios::binary);
        ASSERT_TRUE(output.good());
        output << "Mira: The lantern is dim tonight.\n"
               << "Jon: Then stay close to me.\n"
               << "Mira: I hear footsteps in the fog.\n";
    }

    TeamWorkflowState wf;
    wf.phase = Phase::Execution;
    wf.run_mode = TeamRunMode::Full;
    wf.current_task_utf8 =
        "Work only in: " + pathUtf8(fixture_dir) + "\n\n"
        "Full mode. Return only a short plan that starts with `WORKER_COUNT: 5`.\n"
        "Create `story_dialog.txt` in the working directory.\n"
        "Write a simple coherent five-line dialog where each worker contributes exactly one line in turn.\n"
        "Worker 3 appends line 3 continuing the exchange.\n"
        "Keep the file to exactly five non-empty lines total.\n";
    wf.target_project_path = pathUtf8(fixture_dir);
    wf.active_worker_count = 5;
    wf.workers_launched = true;
    wf.tree_agents = {
        makeAgent("erasmus", "Erasmus", "leader", "supervising"),
        makeAgent("fenrus", "Fenrus", "leader", "supervising"),
        makeAgent("worker-1", "Worker 1", "worker", "done"),
        makeAgent("worker-2", "Worker 2", "worker", "done"),
        makeAgent("worker-3", "Worker 3", "worker", "awaiting_review"),
    };
    wf.worker_finished["worker-1"] = true;
    wf.worker_finished["worker-2"] = true;
    wf.worker_finished["worker-3"] = false;

    wf.worker_subplan_states["worker-3"].assignment =
        "Worker 3\nDependencies: Worker 2\nAppend line 3 continuing the exchange: `Mira: I hear footsteps in the fog.`";
    wf.worker_subplan_states["worker-3"].plan =
        "Worker 3\nDependencies: Worker 2\nAppend line 3 continuing the exchange: `Mira: I hear footsteps in the fog.`";
    wf.worker_subplan_states["worker-3"].execute_directly = true;

    Workstream ws;
    ws.id = "workstream-6";
    ws.agent_id = "worker-3";
    ws.assignment = wf.worker_subplan_states["worker-3"].assignment;
    ws.execution_contract = wf.worker_subplan_states["worker-3"].plan;
    ws.meta.status = "reviewing";
    ws.meta.latest_reviewer_note =
        "Team App verified the shared-file artifact progress for this serial lane and accepted it without a redundant per-line review turn";
    ws.accepted = false;
    wf.workstreams[ws.id] = ws;
    wf.last_completed_response["worker-3"] =
        "Recovered completed serial shared-file contribution from the owned artifact.";

    MockWorkflowDelegate delegate;
    TeamWorkflowController controller(wf);
    controller.setDelegate(&delegate);

    const bool recovered = controller.ensureCriticalReviewTurnsActive();

    EXPECT_TRUE(recovered);
    EXPECT_TRUE(wf.worker_finished["worker-3"]);
    EXPECT_TRUE(wf.workstreams["workstream-6"].accepted);
    EXPECT_EQ(wf.workstreams["workstream-6"].meta.status, "approved");
    EXPECT_EQ(team_app::findTreeAgent(wf.tree_agents, "worker-3")->status, "done");
    bool saw_repair = false;
    for (const auto& [title, detail] : delegate.state_audit_reports) {
        if (title == "Recovered Serial Shared-File Artifact Progress" &&
            detail.find("worker-3") != std::string::npos) {
            saw_repair = true;
            break;
        }
    }
    EXPECT_TRUE(saw_repair);
}

TEST(TeamWorkflowControllerTest,
     RepairInconsistentAgentStatesPromotesExtendedSharedFileArtifactProgress) {
    const auto fixture_dir = makeArtifactFixtureDir("repairs_extended_shared_file_artifact_state");
    {
        std::ofstream output(fixture_dir / "story_dialog.txt", std::ios::binary);
        ASSERT_TRUE(output.good());
        for (int index = 1; index <= 15; ++index) {
            output << "Line " << index << "\n";
        }
    }

    TeamWorkflowState wf;
    wf.phase = Phase::Execution;
    wf.run_mode = TeamRunMode::Full;
    wf.current_task_utf8 =
        "Work only in: " + pathUtf8(fixture_dir) + "\n\n"
        "Full mode. Return only a short plan that starts with `WORKER_COUNT: 5`.\n"
        "Create `story_dialog.txt` in the working directory.\n"
        "Write a coherent fifteen-line dialog: three rounds where workers 1-5 each contribute one line in turn.\n"
        "Each worker writes exactly three assigned lines from a distinct perspective.\n"
        "Keep the file to exactly fifteen non-empty lines total.\n"
        "Fenrus should keep the explicit five-worker turn-taking structure unless a worker assignment is missing or contradictory.\n";
    wf.target_project_path = pathUtf8(fixture_dir);
    wf.active_worker_count = 5;
    wf.workers_launched = true;
    wf.tree_agents = {
        makeAgent("erasmus", "Erasmus", "leader", "supervising"),
        makeAgent("fenrus", "Fenrus", "leader", "supervising"),
        makeAgent("worker-1", "Worker 1", "worker", "awaiting_review"),
    };
    wf.worker_finished["worker-1"] = false;

    wf.worker_subplan_states["worker-1"].assignment =
        "Worker 1 owns lines 1, 6, and 11 in story_dialog.txt.";
    wf.worker_subplan_states["worker-1"].plan =
        "EXECUTION_MODE: DIRECT\n"
        "Run `python append_dialog_line.py --file \"story_dialog.txt\" --line-number 1 --line \"Line 1\"`\n"
        "Run `python append_dialog_line.py --file \"story_dialog.txt\" --line-number 6 --line \"Line 6\"`\n"
        "Run `python append_dialog_line.py --file \"story_dialog.txt\" --line-number 11 --line \"Line 11\"`";
    wf.worker_subplan_states["worker-1"].execute_directly = true;

    Workstream ws;
    ws.id = "workstream-2";
    ws.agent_id = "worker-1";
    ws.assignment = wf.worker_subplan_states["worker-1"].assignment;
    ws.execution_contract = wf.worker_subplan_states["worker-1"].plan;
    ws.meta.status = "reviewing";
    ws.accepted = false;
    wf.workstreams[ws.id] = ws;
    wf.last_completed_response["worker-1"] = "Worker 1 completed lines 1, 6, and 11.";

    CompletionReviewState review;
    review.primary_reviewer = "fenrus";
    review.primary_review_complete = false;
    wf.completion_review_states["worker-1"] = review;

    MockWorkflowDelegate delegate;
    TeamWorkflowController controller(wf);
    controller.setDelegate(&delegate);

    const bool recovered = controller.ensureCriticalReviewTurnsActive();

    EXPECT_TRUE(recovered);
    EXPECT_TRUE(wf.worker_finished["worker-1"]);
    EXPECT_TRUE(wf.workstreams["workstream-2"].accepted);
    EXPECT_EQ(wf.workstreams["workstream-2"].meta.status, "approved");
    EXPECT_FALSE(wf.completion_review_states.contains("worker-1"));
    ASSERT_NE(team_app::findTreeAgent(wf.tree_agents, "worker-1"), nullptr);
    EXPECT_EQ(team_app::findTreeAgent(wf.tree_agents, "worker-1")->status, "done");
}

TEST(TeamWorkflowControllerTest,
     HandleCompletedPromptIgnoresLateInProgressOperationalReplyAfterArtifactAcceptanceAndRecoversSynthesis) {
    TeamWorkflowState wf;
    wf.phase = Phase::Synthesis;
    wf.run_mode = TeamRunMode::Full;
    wf.current_task_utf8 =
        "Operational coordination task. Do not inspect the repo. Use exact launch commands and preserve the worker-to-command mapping.";
    wf.target_project_path = "C:/repo/team";
    wf.active_worker_count = 1;
    wf.tree_agents = {
        makeAgent("erasmus", "Erasmus", "leader", "synthesizing"),
        makeAgent("fenrus", "Fenrus", "leader", "supervising"),
        makeAgent("worker-1", "Worker 1", "worker", "done"),
    };
    wf.worker_finished["worker-1"] = true;
    wf.last_completed_response["worker-1"] =
        "Recovered completed exact-command worker lane from the owned artifact.\n"
        "line count: 5\n"
        "last line: worker=1 tick=5 ts=2026-04-23T08:12:10Z sha256=abc123def4567890";

    MockWorkflowDelegate delegate;
    TeamWorkflowController controller(wf);
    controller.setDelegate(&delegate);

    controller.handleCompletedPrompt(
        "worker-1",
        "worker-1-task-9",
        "The exact writer command completed successfully. I am doing the narrow file check now: "
        "existence, line count, final line, timestamp, and SHA-256 for the owned output only.");

    EXPECT_TRUE(wf.worker_finished["worker-1"]);
    EXPECT_FALSE(wf.completion_review_states.contains("worker-1"));
    ASSERT_FALSE(delegate.dispatches.empty());
    EXPECT_EQ(delegate.dispatches.back().agent_id, "erasmus");
    EXPECT_TRUE(team_app::startsWith(delegate.dispatches.back().tag, "erasmus-synthesis"));
    EXPECT_NE(wf.last_completed_response["worker-1"].find("Recovered completed exact-command"),
              std::string::npos);
}

TEST(TeamWorkflowControllerTest, CompletionReviewUsesFenrusAsOnlyBlockingReviewerForWorkers) {
    TeamWorkflowState wf;
    wf.phase = Phase::Execution;
    wf.current_task_utf8 = "Repair restore flow and verify it.";
    wf.target_project_path = "C:/repo/team";
    wf.active_worker_count = 1;
    wf.tree_agents = {
        makeAgent("erasmus", "Erasmus", "leader", "supervising"),
        makeAgent("fenrus", "Fenrus", "leader", "supervising"),
        makeAgent("worker-1", "Worker 1", "worker", "working"),
    };
    wf.worker_subplan_states["worker-1"].assignment = "Own the restore lane.";
    wf.worker_subplan_states["worker-1"].plan = "EXECUTION_MODE: DIRECT\n- Repair the restore path.";
    wf.last_completed_response["worker-1"] = "Patched the restore path and ran the focused test.";

    MockWorkflowDelegate delegate;
    TeamWorkflowController controller(wf);
    controller.setDelegate(&delegate);

    controller.startCompletionReview("worker-1");

    ASSERT_EQ(delegate.dispatches.size(), 1u);
    EXPECT_EQ(delegate.dispatches[0].agent_id, "fenrus");
    EXPECT_NE(delegate.dispatches[0].tag.find("-round-1"), std::string::npos);

    controller.recordCompletionReview(
        "worker-1",
        "fenrus",
        "DECISION: APPROVE",
        delegate.dispatches[0].tag);
    EXPECT_TRUE(wf.worker_finished["worker-1"]);
    EXPECT_FALSE(wf.completion_review_states.contains("worker-1"));
    ASSERT_EQ(wf.workstreams.size(), 0u);
}

TEST(TeamWorkflowControllerTest, LaunchWorkerExecutionKeepsPausedStatusWhenRuntimeDispatchFails) {
    TeamWorkflowState wf;
    wf.phase = Phase::Execution;
    wf.run_mode = TeamRunMode::Full;
    wf.cli_preset_label = "Codex";
    wf.trust_status = "prompt_required";
    wf.target_project_path = "C:/repo/team";
    wf.active_worker_count = 1;
    wf.tree_agents = {
        makeAgent("erasmus", "Erasmus", "leader", "supervising"),
        makeAgent("fenrus", "Fenrus", "leader", "supervising"),
        makeAgent("worker-1", "Worker 1", "worker", "waiting"),
    };
    wf.worker_subplan_states["worker-1"].assignment = "Own the timed writer lane.";
    wf.worker_subplan_states["worker-1"].plan = "EXECUTION_MODE: DIRECT\nRun the exact lane.";
    wf.worker_subplan_states["worker-1"].execute_directly = true;

    MockWorkflowDelegate delegate;
    delegate.default_dispatch_result = false;
    TeamWorkflowController controller(wf);
    controller.setDelegate(&delegate);

    controller.launchWorkerExecution("worker-1");

    ASSERT_TRUE(wf.pending_agent_resumes.contains("worker-1"));
    ASSERT_NE(team_app::findTreeAgent(wf.tree_agents, "worker-1"), nullptr);
    EXPECT_EQ(team_app::findTreeAgent(wf.tree_agents, "worker-1")->status, "paused");
}

TEST(TeamWorkflowControllerTest, StartCompletionReviewWaitsWhenReviewerAlreadyHasActiveTurn) {
    TeamWorkflowState wf;
    wf.phase = Phase::Execution;
    wf.current_task_utf8 = "Write one line, then have Fenrus review it.";
    wf.target_project_path = "C:/repo/team";
    wf.active_worker_count = 1;
    wf.tree_agents = {
        makeAgent("erasmus", "Erasmus", "leader", "supervising"),
        makeAgent("fenrus", "Fenrus", "leader", "supervising"),
        makeAgent("worker-1", "Worker 1", "worker", "working"),
    };
    wf.worker_subplan_states["worker-1"].assignment = "Own the first line.";
    wf.worker_subplan_states["worker-1"].plan = "EXECUTION_MODE: DIRECT\n- Write line 1.";
    wf.last_completed_response["worker-1"] = "story_dialog.txt now has one non-empty line.";

    MockWorkflowDelegate delegate;
    delegate.active_turn_by_agent["fenrus"] = true;
    TeamWorkflowController controller(wf);
    controller.setDelegate(&delegate);

    controller.startCompletionReview("worker-1");

    EXPECT_TRUE(delegate.dispatches.empty());
    ASSERT_TRUE(wf.completion_review_states.contains("worker-1"));
    EXPECT_EQ(team_app::findTreeAgent(wf.tree_agents, "worker-1")->status, "awaiting_review");
    EXPECT_EQ(team_app::findTreeAgent(wf.tree_agents, "fenrus")->status, "reviewing");
}

TEST(TeamWorkflowControllerTest,
     StartCompletionReviewKeepsReviewerPausedWhenDispatchDidNotQueueATurn) {
    TeamWorkflowState wf;
    wf.phase = Phase::Execution;
    wf.run_mode = TeamRunMode::Full;
    wf.cli_preset_label = "Codex";
    wf.trust_status = "prompt_required";
    wf.current_task_utf8 = "Write one line, then have Fenrus review it.";
    wf.target_project_path = "C:/repo/team";
    wf.active_worker_count = 1;
    wf.tree_agents = {
        makeAgent("erasmus", "Erasmus", "leader", "supervising"),
        makeAgent("fenrus", "Fenrus", "leader", "supervising"),
        makeAgent("worker-1", "Worker 1", "worker", "working"),
    };
    wf.worker_subplan_states["worker-1"].assignment = "Own the first line.";
    wf.worker_subplan_states["worker-1"].plan = "EXECUTION_MODE: DIRECT\n- Write line 1.";
    wf.last_completed_response["worker-1"] = "A concrete completed line for review.";

    MockWorkflowDelegate delegate;
    delegate.default_dispatch_result = false;
    TeamWorkflowController controller(wf);
    controller.setDelegate(&delegate);

    controller.startCompletionReview("worker-1");

    ASSERT_TRUE(wf.pending_agent_resumes.contains("fenrus"));
    ASSERT_TRUE(wf.completion_review_states.contains("worker-1"));
    EXPECT_EQ(team_app::findTreeAgent(wf.tree_agents, "worker-1")->status, "awaiting_review");
    EXPECT_EQ(team_app::findTreeAgent(wf.tree_agents, "fenrus")->status, "paused");
}

TEST(TeamWorkflowControllerTest,
     HandleCompletedPromptAcceptsLightweightCreativeContributionWithoutReview) {
    TeamWorkflowState wf;
    wf.phase = Phase::Execution;
    wf.run_mode = TeamRunMode::Full;
    wf.current_task_utf8 =
        "please write a simple surprising talk, each worker from a different perspective adds a line in text in turn";
    wf.target_project_path = "C:/repo/team";
    wf.active_worker_count = 3;
    wf.workers_launched = true;
    wf.tree_agents = {
        makeAgent("erasmus", "Erasmus", "leader", "supervising"),
        makeAgent("fenrus", "Fenrus", "leader", "supervising"),
        makeAgent("worker-1", "Worker 1", "worker", "working"),
    };
    wf.worker_subplan_states["worker-1"].assignment =
        "Perspective: skeptical commuter. Add exactly one line to the surprising talk.";
    wf.worker_subplan_states["worker-1"].plan =
        "EXECUTION_MODE: DIRECT\nOutput: line 1 from a skeptical commuter perspective.";

    Workstream ws;
    ws.id = "workstream-1";
    ws.agent_id = "worker-1";
    ws.meta.status = "working";
    wf.workstreams[ws.id] = ws;

    MockWorkflowDelegate delegate;
    TeamWorkflowController controller(wf);
    controller.setDelegate(&delegate);

    controller.handleCompletedPrompt(
        "worker-1",
        "worker-1-task-1",
        "I was counting the tram stops when the moon asked whether I had a spare ticket.");

    EXPECT_TRUE(wf.worker_finished["worker-1"]);
    EXPECT_FALSE(wf.completion_review_states.contains("worker-1"));
    EXPECT_EQ(wf.last_completed_response["worker-1"],
              "I was counting the tram stops when the moon asked whether I had a spare ticket.");
    EXPECT_EQ(team_app::findTreeAgent(wf.tree_agents, "worker-1")->status, "done");
    EXPECT_TRUE(wf.workstreams["workstream-1"].accepted);
}

TEST(TeamWorkflowControllerTest,
     HandleCompletedPromptRetriesLightweightCreativeContributionWhenReplyIsIntentText) {
    TeamWorkflowState wf;
    wf.phase = Phase::Execution;
    wf.run_mode = TeamRunMode::Full;
    wf.current_task_utf8 =
        "please write a simple surprising talk, each worker from a different perspective adds a line in text in turn";
    wf.target_project_path = "C:/repo/team";
    wf.tree_agents = {
        makeAgent("erasmus", "Erasmus", "leader", "supervising"),
        makeAgent("fenrus", "Fenrus", "leader", "supervising"),
        makeAgent("worker-1", "Worker 1", "worker", "working"),
    };
    wf.worker_subplan_states["worker-1"].assignment =
        "Perspective: skeptical commuter. Add exactly one line to the surprising talk.";
    wf.worker_subplan_states["worker-1"].plan =
        "EXECUTION_MODE: DIRECT\nOutput: line 1 from a skeptical commuter perspective.";

    MockWorkflowDelegate delegate;
    TeamWorkflowController controller(wf);
    controller.setDelegate(&delegate);

    controller.handleCompletedPrompt(
        "worker-1",
        "worker-1-task-1",
        "I'm checking the tone first, then I'll write the line from the commuter perspective.");

    ASSERT_EQ(delegate.dispatches.size(), 1u);
    EXPECT_EQ(delegate.dispatches.back().agent_id, "worker-1");
    EXPECT_TRUE(team_app::startsWith(delegate.dispatches.back().tag, "worker-1-creative-retry-1"));
    EXPECT_NE(delegate.dispatches.back().prompt.find("Return only the single concrete line"), std::string::npos);
    EXPECT_FALSE(wf.completion_review_states.contains("worker-1"));
    EXPECT_EQ(team_app::findTreeAgent(wf.tree_agents, "worker-1")->status, "working");
}

TEST(TeamWorkflowControllerTest,
     LaunchWorkerExecutionUsesLocalContributionPromptForExplicitSerialSharedFileTask) {
    TeamWorkflowState wf;
    wf.phase = Phase::Execution;
    wf.run_mode = TeamRunMode::Full;
    wf.current_task_utf8 =
        "Full mode. Return only a short plan that starts with `WORKER_COUNT: 5`.\n"
        "Create `story_dialog.txt` in the working directory.\n"
        "Write a simple coherent five-line dialog where each worker contributes exactly one line in turn.\n"
        "Worker 2 appends line 2 responding to Worker 1.\n"
        "Worker 5 appends line 5 that resolves the dialog cleanly.\n"
        "Keep the file to exactly five non-empty lines total.\n";
    wf.target_project_path = "C:/repo/team";
    wf.tree_agents = {
        makeAgent("erasmus", "Erasmus", "leader", "supervising"),
        makeAgent("fenrus", "Fenrus", "leader", "supervising"),
        makeAgent("worker-1", "Worker 1", "worker", "waiting"),
    };
    wf.worker_subplan_states["worker-1"].assignment =
        "Write line 1 to story_dialog.txt and stop there.";
    wf.worker_subplan_states["worker-1"].plan =
        "EXECUTION_MODE: DIRECT\nAppend only the assigned line.";
    wf.worker_subplan_states["worker-1"].execute_directly = true;
    wf.worker_subplan_states["worker-1"].lane_state.context_contract =
        contextContractObject(1, "story_dialog.txt");

    MockWorkflowDelegate delegate;
    TeamWorkflowController controller(wf);
    controller.setDelegate(&delegate);

    controller.launchWorkerExecution("worker-1");

    ASSERT_EQ(delegate.dispatches.size(), 1u);
    const std::string& prompt = delegate.dispatches[0].prompt;
    EXPECT_NE(prompt.find("serial shared-file micro-lane"), std::string::npos);
    EXPECT_NE(prompt.find("Context Contract From Erasmus"), std::string::npos);
    EXPECT_NE(prompt.find("CONTEXT_AREA: story_dialog.txt lane 1"), std::string::npos);
    EXPECT_NE(prompt.find("The assigned line text is authoritative."), std::string::npos);
    EXPECT_NE(prompt.find("Return exactly this format and nothing else"), std::string::npos);
    EXPECT_NE(prompt.find("FILE: story_dialog.txt"), std::string::npos);
    EXPECT_NE(prompt.find("COUNT: 1"), std::string::npos);
    EXPECT_NE(prompt.find("LINE: <exact line you added>"), std::string::npos);
    EXPECT_EQ(prompt.find("clearly call out any remaining blocked step"), std::string::npos);
    EXPECT_EQ(delegate.reasoning_effort_by_agent["worker-1"], "low");
}

TEST(TeamWorkflowControllerTest, SchedulerWaitsForDependencyBeforeLaunchingSecondWorker) {
    TeamWorkflowState wf;
    wf.phase = Phase::Planning;
    wf.current_task_utf8 = "Repair the restore lane, then add validation after it lands.";
    wf.target_project_path = "C:/repo/team";
    wf.tree_agents = {
        makeAgent("erasmus", "Erasmus", "leader", "planning", {
            makeAgent("worker-1", "Worker 1", "worker", "waiting"),
            makeAgent("worker-2", "Worker 2", "worker", "waiting"),
        }),
        makeAgent("fenrus", "Fenrus", "leader", "waiting"),
    };

    MockWorkflowDelegate delegate;
    TeamWorkflowController controller(wf);
    controller.setDelegate(&delegate);

    controller.spawnWorkers(
        "WORKER_COUNT: 2\n\n"
        "Worker 1: Repair the restore lane.\n" +
        contextContractFor(1, "src/team_app/session_restore_service.cpp") +
        "Worker 2: Add focused validation.\n"
        "- Dependencies: Worker 1\n" +
        contextContractFor(2, "tests/unit/session_restore_service_test.cpp"));

    ASSERT_EQ(delegate.dispatches.size(), 1u);
    EXPECT_EQ(delegate.dispatches[0].agent_id, "worker-1");
    ASSERT_EQ(wf.workstreams.size(), 2u);
    EXPECT_EQ(wf.inspection_state.ready_workstream_ids.size(), 1u);
    EXPECT_EQ(wf.inspection_state.blocked_workstream_ids.size(), 1u);
    auto worker2 = std::find_if(
        wf.workstreams.begin(),
        wf.workstreams.end(),
        [](const auto& item) { return item.second.agent_id == "worker-2"; });
    ASSERT_NE(worker2, wf.workstreams.end());
    ASSERT_EQ(worker2->second.meta.dependencies.size(), 1u);
    EXPECT_EQ(worker2->second.meta.dependencies.front(), "worker-1");
}

TEST(TeamWorkflowControllerTest,
     SchedulerInfersSerialSharedFileDependenciesWhenPlanOmitsLabels) {
    TeamWorkflowState wf;
    wf.phase = Phase::Planning;
    wf.run_mode = TeamRunMode::Full;
    wf.current_task_utf8 =
        "Full mode. Return only a short plan that starts with `WORKER_COUNT: 5`.\n"
        "Create `story_dialog.txt` in the working directory.\n"
        "Write a simple coherent five-line dialog where each worker contributes exactly one line in turn.\n"
        "Worker 2 appends line 2 responding to Worker 1.\n"
        "Worker 3 appends line 3 building on Worker 2.\n"
        "Worker 4 appends line 4 adding a quiet twist.\n"
        "Worker 5 appends line 5 resolving the dialog cleanly.\n"
        "Keep the file to exactly five non-empty lines total.\n";
    wf.target_project_path = "C:/repo/team";
    wf.tree_agents = {
        makeAgent("erasmus", "Erasmus", "leader", "planning", {
            makeAgent("worker-1", "Worker 1", "worker", "waiting"),
            makeAgent("worker-2", "Worker 2", "worker", "waiting"),
            makeAgent("worker-3", "Worker 3", "worker", "waiting"),
            makeAgent("worker-4", "Worker 4", "worker", "waiting"),
            makeAgent("worker-5", "Worker 5", "worker", "waiting"),
        }),
        makeAgent("fenrus", "Fenrus", "leader", "waiting"),
    };

    MockWorkflowDelegate delegate;
    TeamWorkflowController controller(wf);
    controller.setDelegate(&delegate);

    controller.spawnWorkers(
        "WORKER_COUNT: 5\n\n"
        "Worker 1\n"
        "- Command: python append_dialog_line.py --file story_dialog.txt --line-number 1 --line \"Explorer: The bridge has vanished.\"\n" +
        contextContractFor(1, "story_dialog.txt") + "\n"
        "Worker 2\n"
        "- Command: python append_dialog_line.py --file story_dialog.txt --line-number 2 --line \"Skeptic: Bridges do not vanish; people hide them.\"\n" +
        contextContractFor(2, "story_dialog.txt") + "\n"
        "Worker 3\n"
        "- Command: python append_dialog_line.py --file story_dialog.txt --line-number 3 --line \"Builder: Then I will build us a louder one.\"\n" +
        contextContractFor(3, "story_dialog.txt") + "\n"
        "Worker 4\n"
        "- Command: python append_dialog_line.py --file story_dialog.txt --line-number 4 --line \"Witness: Quiet, the river is carrying lanterns.\"\n" +
        contextContractFor(4, "story_dialog.txt") + "\n"
        "Worker 5\n"
        "- Command: python append_dialog_line.py --file story_dialog.txt --line-number 5 --line \"Mediator: Follow the lights, and argue after breakfast.\"\n" +
        contextContractFor(5, "story_dialog.txt"));

    ASSERT_EQ(delegate.dispatches.size(), 1u);
    EXPECT_EQ(delegate.dispatches[0].agent_id, "worker-1");
    EXPECT_EQ(wf.active_worker_count, 5);
    EXPECT_EQ(wf.inspection_state.ready_workstream_ids.size(), 1u);
    EXPECT_EQ(wf.inspection_state.blocked_workstream_ids.size(), 4u);

    for (int index = 2; index <= 5; ++index) {
        const std::string worker_id = "worker-" + std::to_string(index);
        const std::string previous_worker = "worker-" + std::to_string(index - 1);
        const auto workstream = std::find_if(
            wf.workstreams.begin(),
            wf.workstreams.end(),
            [&](const auto& item) { return item.second.agent_id == worker_id; });
        ASSERT_NE(workstream, wf.workstreams.end()) << worker_id;
        ASSERT_EQ(workstream->second.meta.dependencies.size(), 1u) << worker_id;
        EXPECT_EQ(workstream->second.meta.dependencies.front(), previous_worker);
    }
}

TEST(TeamWorkflowControllerTest, AppendInterventionSupersedesPriorBranchFreezeForSameAgent) {
    TeamWorkflowState wf;
    wf.phase = Phase::Execution;
    wf.run_mode = TeamRunMode::Full;
    wf.tree_agents = {
        makeAgent("erasmus", "Erasmus", "leader", "working", {
            makeAgent("worker-1", "Worker 1", "worker", "working"),
        }),
    };

    MockWorkflowDelegate delegate;
    TeamWorkflowController controller(wf);
    controller.setDelegate(&delegate);

    Workstream ws;
    ws.id = "workstream-a";
    ws.agent_id = "worker-1";
    wf.workstreams[ws.id] = ws;

    controller.appendIntervention("fenrus", "workstream-a", "worker-1", "pause",
                                  "rework the lane",
                                  "first intervention", true, 80, true);
    ASSERT_EQ(wf.interventions.size(), 1u);

    const std::size_t cleared = controller.deactivateActiveInterventionsForAgent(
        "worker-1", "new directive superseded the previous one");
    EXPECT_EQ(cleared, 1u);
    controller.appendIntervention("fenrus", "workstream-a", "worker-1", "redirect",
                                  "try the new plan",
                                  "second intervention", true, 80, true);

    int active_count = 0;
    int frozen_count = 0;
    bool latest_active = false;
    for (const auto& [id, iv] : wf.interventions) {
        if (iv.active) {
            ++active_count;
            latest_active = iv.instruction == "try the new plan";
        }
        if (iv.active && iv.branch_frozen) {
            ++frozen_count;
        }
    }
    EXPECT_EQ(active_count, 1);
    EXPECT_EQ(frozen_count, 1);
    EXPECT_TRUE(latest_active);
}

TEST(TeamWorkflowControllerTest, RoutePromptToAgentStoresPendingResumeWhenDispatchFails) {
    TeamWorkflowState wf;
    wf.cli_preset_label = "Codex";
    wf.trust_status = "prompt_required";
    wf.target_project_path = "C:/repo/team";
    wf.tree_agents = {
        makeAgent("worker-1", "Worker 1", "worker", "waiting"),
    };

    MockWorkflowDelegate delegate;
    delegate.now_tick = 3210;
    delegate.default_dispatch_result = false;

    TeamWorkflowController controller(wf);
    controller.setDelegate(&delegate);

    controller.routePromptToAgent(
        "worker-1",
        "Review the extracted session restore logic.",
        false,
        "worker-1-review-by-erasmus");

    ASSERT_TRUE(wf.pending_agent_resumes.contains("worker-1"));
    const PendingResume& pending = wf.pending_agent_resumes.at("worker-1");
    EXPECT_TRUE(pending.automatic_retry);
    EXPECT_EQ(pending.queued_tick, 3210u);
    EXPECT_EQ(pending.next_retry_tick, 3210u + team_app::automaticResumeRetryDelayMs(0));
    EXPECT_NE(pending.detail.find("project trust is approved"), std::string::npos);
    EXPECT_TRUE(wf.had_agent_errors);
    EXPECT_EQ(team_app::findTreeAgent(wf.tree_agents, "worker-1")->status, "paused");
    ASSERT_EQ(delegate.dispatches.size(), 2u);
    EXPECT_TRUE(delegate.dispatches.front().fresh_context);
    EXPECT_TRUE(delegate.dispatches.back().fresh_context);
    ASSERT_EQ(delegate.chat_lines.size(), 1u);
    EXPECT_EQ(delegate.chat_lines.front().first, ChatLineRole::Error);
}

TEST(TeamWorkflowControllerTest, RoutePromptToAgentUsesRuntimeDispatchFailureDetailForRecoverableCrash) {
    TeamWorkflowState wf;
    wf.cli_preset_label = "Codex";
    wf.trust_status = "trusted";
    wf.mcp_status = "ready";
    wf.target_project_path = "C:/repo/team";
    wf.tree_agents = {
        makeAgent("worker-1", "Worker 1", "worker", "waiting"),
    };

    MockWorkflowDelegate delegate;
    delegate.now_tick = 5555;
    delegate.default_dispatch_result = false;
    delegate.dispatch_failure_detail_by_agent["worker-1"] =
        "FATAL ERROR: Zone Allocation failed - process out of memory\n----- Native stack trace -----";

    TeamWorkflowController controller(wf);
    controller.setDelegate(&delegate);

    controller.routePromptToAgent(
        "worker-1",
        "Continue the implementation step.",
        false,
        "worker-1-plan");

    ASSERT_TRUE(wf.pending_agent_resumes.contains("worker-1"));
    const PendingResume& pending = wf.pending_agent_resumes.at("worker-1");
    EXPECT_TRUE(pending.automatic_retry);
    EXPECT_EQ(pending.detail, delegate.dispatch_failure_detail_by_agent["worker-1"]);
    EXPECT_EQ(pending.next_retry_tick, 5555u + team_app::automaticResumeRetryDelayMs(0));
}

TEST(TeamWorkflowControllerTest, RoutePromptToAgentKeepsBadExecutableFailuresAutoResumable) {
    TeamWorkflowState wf;
    wf.cli_preset_label = "Codex";
    wf.trust_status = "trusted";
    wf.mcp_status = "ready";
    wf.target_project_path = "C:/repo/team";
    wf.tree_agents = {
        makeAgent("worker-1", "Worker 1", "worker", "waiting"),
    };

    MockWorkflowDelegate delegate;
    delegate.now_tick = 7777;
    delegate.default_dispatch_result = false;
    delegate.dispatch_failure_detail_by_agent["worker-1"] =
        "cli exec launcher startup failed | create_process_error=193 | code=ERROR_BAD_EXE_FORMAT";

    TeamWorkflowController controller(wf);
    controller.setDelegate(&delegate);

    controller.routePromptToAgent(
        "worker-1",
        "Continue the implementation step.",
        false,
        "worker-1-plan");

    ASSERT_TRUE(wf.pending_agent_resumes.contains("worker-1"));
    const PendingResume& pending = wf.pending_agent_resumes.at("worker-1");
    EXPECT_TRUE(pending.automatic_retry);
    EXPECT_EQ(pending.next_retry_tick, 7777u + team_app::automaticResumeRetryDelayMs(0));
    EXPECT_EQ(pending.detail, delegate.dispatch_failure_detail_by_agent["worker-1"]);
}

TEST(TeamWorkflowControllerTest, RoutePromptToAgentShowsWorkingForLeaderFollowUpInCompletePhase) {
    // In Phase::Complete, leaderBaselineStatus returns "complete". But when
    // routePromptToAgent succeeds — i.e. a user follow-up is actively running —
    // the tree should show "working" so the user sees the CLI is active. The
    // previous bug left it as "complete", making chat follow-ups look ignored.
    TeamWorkflowState wf;
    wf.phase = Phase::Complete;
    wf.cli_preset_label = "Claude";
    wf.trust_status = "trusted";
    wf.mcp_status = "ready";
    wf.target_project_path = "C:/repo/team";
    wf.tree_agents = {
        makeAgent("erasmus", "Erasmus", "leader", "complete"),
    };

    MockWorkflowDelegate delegate;
    delegate.now_tick = 4242;
    delegate.default_dispatch_result = true;

    TeamWorkflowController controller(wf);
    controller.setDelegate(&delegate);

    controller.routePromptToAgent(
        "erasmus",
        "User follow-up: please check the plan file.",
        false,
        "manual-followup-erasmus");

    ASSERT_NE(team_app::findTreeAgent(wf.tree_agents, "erasmus"), nullptr);
    EXPECT_EQ(team_app::findTreeAgent(wf.tree_agents, "erasmus")->status, "working");
    EXPECT_FALSE(wf.pending_agent_resumes.contains("erasmus"));
    ASSERT_EQ(delegate.dispatches.size(), 1u);
    EXPECT_EQ(delegate.dispatches.front().tag, "manual-followup-erasmus-1");
}

TEST(TeamWorkflowControllerTest, RoutePromptToAgentKeepsAwaitingReviewVisibleForWorkerPendingCompletionReview) {
    TeamWorkflowState wf;
    wf.phase = Phase::Execution;
    wf.cli_preset_label = "Codex";
    wf.trust_status = "trusted";
    wf.mcp_status = "ready";
    wf.target_project_path = "C:/repo/team";
    wf.tree_agents = {
        makeAgent("worker-1", "Worker 1", "worker", "awaiting_review"),
    };
    wf.worker_finished["worker-1"] = true;
    wf.worker_subplan_states["worker-1"] = team_app::WorkerSubplanState{
        .assignment = "Keep the restore lane moving.",
        .execute_directly = true,
    };
    wf.completion_review_states["worker-1"] = CompletionReviewState{
        .primary_reviewer = "fenrus",
        .active_review_round = 1,
        .primary_review_complete = false,
    };

    MockWorkflowDelegate delegate;
    delegate.default_dispatch_result = true;

    TeamWorkflowController controller(wf);
    controller.setDelegate(&delegate);

    controller.routePromptToAgent(
        "worker-1",
        "Continue with the bounded execution step.",
        false,
        "worker-1-task");

    ASSERT_NE(team_app::findTreeAgent(wf.tree_agents, "worker-1"), nullptr);
    EXPECT_EQ(team_app::findTreeAgent(wf.tree_agents, "worker-1")->status, "awaiting_review");
    ASSERT_EQ(delegate.dispatches.size(), 1u);
    EXPECT_EQ(delegate.dispatches.front().agent_id, "worker-1");
}

TEST(TeamWorkflowControllerTest, RoutePromptToAgentPausesLeaderFollowUpOnDispatchFailureInCompletePhase) {
    // In Phase::Complete, a failed follow-up dispatch must still produce a
    // PendingResume, paused status, and an error chat line — otherwise the user
    // has no signal that their chat input went nowhere.
    TeamWorkflowState wf;
    wf.phase = Phase::Complete;
    wf.cli_preset_label = "Claude";
    wf.trust_status = "trusted";
    wf.mcp_status = "ready";
    wf.target_project_path = "C:/repo/team";
    wf.tree_agents = {
        makeAgent("erasmus", "Erasmus", "leader", "complete"),
    };

    MockWorkflowDelegate delegate;
    delegate.now_tick = 8888;
    delegate.default_dispatch_result = false;
    delegate.dispatch_failure_detail_by_agent["erasmus"] =
        "CLI exec failed before producing a response.";

    TeamWorkflowController controller(wf);
    controller.setDelegate(&delegate);

    controller.routePromptToAgent(
        "erasmus",
        "User follow-up: please check the plan file.",
        false,
        "manual-followup-erasmus");

    ASSERT_TRUE(wf.pending_agent_resumes.contains("erasmus"));
    ASSERT_NE(team_app::findTreeAgent(wf.tree_agents, "erasmus"), nullptr);
    EXPECT_EQ(team_app::findTreeAgent(wf.tree_agents, "erasmus")->status, "paused");
    EXPECT_TRUE(wf.had_agent_errors);
    ASSERT_FALSE(delegate.chat_lines.empty());
    EXPECT_EQ(delegate.chat_lines.back().first, ChatLineRole::Error);
}

TEST(TeamWorkflowControllerTest, RepairInconsistentAgentStatesFixesStatusesAndRefreshesRestoreEntries) {
    TeamWorkflowState wf;
    wf.tree_agents = {
        makeAgent("erasmus", "Erasmus", "leader", "waiting"),
        makeAgent("worker-1", "Worker 1", "worker", "working"),
    };
    wf.worker_finished["worker-1"] = true;
    wf.completion_review_states["worker-1"] = CompletionReviewState{
        .primary_reviewer = "erasmus",
        .secondary_reviewer = "fenrus",
    };
    wf.recent_restore_entries = {
        RecentRestoreEntry{.session_id = "dup-session"},
        RecentRestoreEntry{.session_id = "dup-session"},
    };

    MockWorkflowDelegate delegate;
    delegate.derived_status_by_agent["erasmus"] = "supervising";
    delegate.derived_status_by_agent["worker-1"] = "done";

    TeamWorkflowController controller(wf);
    controller.setDelegate(&delegate);

    const bool recovered = controller.repairInconsistentAgentStates(team_app::StateAuditTrigger::Transition);

    EXPECT_TRUE(recovered);
    EXPECT_EQ(team_app::findTreeAgent(wf.tree_agents, "erasmus")->status, "supervising");
    EXPECT_EQ(team_app::findTreeAgent(wf.tree_agents, "worker-1")->status, "done");
    EXPECT_FALSE(wf.completion_review_states.contains("worker-1"));
    EXPECT_EQ(delegate.recent_restore_refresh_count, 1);
    ASSERT_GE(delegate.state_audit_reports.size(), 4u);
    EXPECT_TRUE(delegate.state_audit_reports[0].first.find("[SA-STATUS-001]") != std::string::npos);
}

TEST(TeamWorkflowControllerTest, RepairInconsistentAgentStatesRepairsRestoredWorkerStatusAfterSubworkersFinish) {
    TeamWorkflowState wf;
    wf.phase = Phase::Execution;
    wf.workers_launched = true;
    wf.tree_agents = {
        makeAgent("worker-2", "Worker 2", "worker", "supervising", {
            makeAgent("worker-2-subworker-1", "Worker 2 Subworker 1", "subworker", "done"),
            makeAgent("worker-2-subworker-2", "Worker 2 Subworker 2", "subworker", "done"),
            makeAgent("worker-2-subworker-3", "Worker 2 Subworker 3", "subworker", "done"),
        }),
    };
    wf.worker_finished["worker-2"] = false;
    wf.worker_finished["worker-2-subworker-1"] = true;
    wf.worker_finished["worker-2-subworker-2"] = true;
    wf.worker_finished["worker-2-subworker-3"] = true;
    wf.worker_subplan_states["worker-2"] = {
        .assignment = "Summarize the restored subworker outputs.",
        .plan = "Subworker 1: verify state.\nSubworker 2: inspect status.\nSubworker 3: summarize results.",
        .subworkers_launched = true,
        .synthesis_started = true,
    };

    MockWorkflowDelegate delegate;
    delegate.derived_status_by_agent["worker-2"] = "synthesizing";
    delegate.derived_status_by_agent["worker-2-subworker-1"] = "done";
    delegate.derived_status_by_agent["worker-2-subworker-2"] = "done";
    delegate.derived_status_by_agent["worker-2-subworker-3"] = "done";

    TeamWorkflowController controller(wf);
    controller.setDelegate(&delegate);

    const bool recovered = controller.repairInconsistentAgentStates(team_app::StateAuditTrigger::Transition);

    EXPECT_TRUE(recovered);
    ASSERT_NE(team_app::findTreeAgent(wf.tree_agents, "worker-2"), nullptr);
    EXPECT_EQ(team_app::findTreeAgent(wf.tree_agents, "worker-2")->status, "synthesizing");
    ASSERT_EQ(delegate.status_changes.size(), 1u);
    EXPECT_EQ(delegate.status_changes.front().first, "worker-2");
    EXPECT_EQ(delegate.status_changes.front().second, "synthesizing");
    ASSERT_EQ(delegate.state_audit_reports.size(), 1u);
    EXPECT_NE(delegate.state_audit_reports.front().first.find("[SA-STATUS-001]"), std::string::npos);
    EXPECT_NE(delegate.state_audit_reports.front().second.find("Previous status: `supervising`"),
              std::string::npos);
    EXPECT_NE(delegate.state_audit_reports.front().second.find("Expected status: `synthesizing`"),
              std::string::npos);
}

TEST(TeamWorkflowControllerTest, RepairInconsistentAgentStatesRepairsRestoredSubworkerAwaitingReviewStatus) {
    TeamWorkflowState wf;
    wf.phase = Phase::Execution;
    wf.workers_launched = true;
    wf.tree_agents = {
        makeAgent("worker-1", "Worker 1", "worker", "reviewing_subworkers", {
            makeAgent("worker-1-subworker-1", "Worker 1 Subworker 1", "subworker", "done"),
        }),
    };
    wf.worker_finished["worker-1"] = false;
    wf.worker_finished["worker-1-subworker-1"] = false;
    wf.completion_review_states["worker-1-subworker-1"] = CompletionReviewState{
        .primary_reviewer = "worker-1",
    };

    MockWorkflowDelegate delegate;
    delegate.derived_status_by_agent["worker-1"] = "reviewing_subworkers";
    delegate.derived_status_by_agent["worker-1-subworker-1"] = "awaiting_review";
    delegate.active_turn_by_agent["worker-1"] = true;

    TeamWorkflowController controller(wf);
    controller.setDelegate(&delegate);

    const bool recovered = controller.repairInconsistentAgentStates(team_app::StateAuditTrigger::Transition);

    EXPECT_TRUE(recovered);
    ASSERT_NE(team_app::findTreeAgent(wf.tree_agents, "worker-1-subworker-1"), nullptr);
    EXPECT_EQ(team_app::findTreeAgent(wf.tree_agents, "worker-1-subworker-1")->status, "awaiting_review");
    ASSERT_EQ(delegate.status_changes.size(), 1u);
    EXPECT_EQ(delegate.status_changes.front().first, "worker-1-subworker-1");
    EXPECT_EQ(delegate.status_changes.front().second, "awaiting_review");
    ASSERT_EQ(delegate.state_audit_reports.size(), 1u);
    EXPECT_NE(delegate.state_audit_reports.front().first.find("[SA-STATUS-001]"), std::string::npos);
    EXPECT_NE(delegate.state_audit_reports.front().second.find("Previous status: `done`"),
              std::string::npos);
    EXPECT_NE(delegate.state_audit_reports.front().second.find("Expected status: `awaiting_review`"),
              std::string::npos);
}

TEST(TeamWorkflowControllerTest, RepairInconsistentAgentStatesRollsBackSuspiciousShortCompletion) {
    TeamWorkflowState wf;
    wf.phase = Phase::Execution;
    wf.workers_launched = true;
    wf.tree_agents = {
        makeAgent("erasmus", "Erasmus", "leader", "supervising"),
    };
    wf.worker_finished["worker-1"] = true;
    wf.last_completed_response["worker-1"] =
        "Starting Worker 1 assignment. First, I need to understand the existing codebase structure.";
    Workstream ws;
    ws.id = "workstream-2";
    ws.agent_id = "worker-1";
    ws.accepted = true;
    ws.meta.status = "approved";
    wf.workstreams[ws.id] = ws;

    MockWorkflowDelegate delegate;
    delegate.derived_status_by_agent["erasmus"] = "supervising";
    delegate.derived_status_by_agent["worker-1"] = "paused";

    TeamWorkflowController controller(wf);
    controller.setDelegate(&delegate);

    const bool recovered = controller.repairInconsistentAgentStates(team_app::StateAuditTrigger::Transition);

    EXPECT_TRUE(recovered);
    EXPECT_FALSE(wf.worker_finished["worker-1"]);
    EXPECT_FALSE(wf.workstreams["workstream-2"].accepted);
    EXPECT_EQ(wf.workstreams["workstream-2"].meta.status, "ready");
    EXPECT_FALSE(wf.last_completed_response.contains("worker-1"));
    bool saw_rule = false;
    for (const auto& [title, detail] : delegate.state_audit_reports) {
        if (title.find("[SA-COMPLETION-001]") != std::string::npos) {
            saw_rule = true;
            EXPECT_NE(detail.find("Worker: `worker-1`"), std::string::npos);
            break;
        }
    }
    EXPECT_TRUE(saw_rule);
}

TEST(TeamWorkflowControllerTest, RepairInconsistentAgentStatesClearsCompletionReviewWhenRollingBackSuspiciousCompletion) {
    TeamWorkflowState wf;
    wf.phase = Phase::Execution;
    wf.workers_launched = true;
    wf.tree_agents = {
        makeAgent("erasmus", "Erasmus", "leader", "supervising"),
        makeAgent("worker-1", "Worker 1", "worker", "awaiting_review"),
        makeAgent("fenrus", "Fenrus", "leader", "reviewing"),
    };
    wf.worker_finished["worker-1"] = true;
    wf.last_completed_response["worker-1"] =
        "Starting Worker 1 assignment. First, I need to understand the existing codebase structure.";
    wf.completion_review_states["worker-1"] = CompletionReviewState{
        .primary_reviewer = "fenrus",
        .active_review_round = 1,
    };
    team_app::ReviewGate gate;
    gate.id = "review-gate-1";
    gate.scope_id = "workstream-2";
    gate.stage = "completion";
    gate.blocking_reviewer = "fenrus";
    gate.active = true;
    gate.decision = "pending";
    wf.review_gates[gate.id] = gate;
    Workstream ws;
    ws.id = "workstream-2";
    ws.agent_id = "worker-1";
    ws.accepted = true;
    ws.meta.status = "approved";
    wf.workstreams[ws.id] = ws;

    MockWorkflowDelegate delegate;
    delegate.derived_status_by_agent["erasmus"] = "supervising";
    delegate.derived_status_by_agent["worker-1"] = "paused";
    delegate.derived_status_by_agent["fenrus"] = "reviewing";

    TeamWorkflowController controller(wf);
    controller.setDelegate(&delegate);

    const bool recovered = controller.repairInconsistentAgentStates(team_app::StateAuditTrigger::Transition);

    EXPECT_TRUE(recovered);
    EXPECT_FALSE(wf.worker_finished["worker-1"]);
    EXPECT_FALSE(wf.last_completed_response.contains("worker-1"));
    EXPECT_FALSE(wf.completion_review_states.contains("worker-1"));
    EXPECT_FALSE(wf.review_gates.contains("review-gate-1"));
    EXPECT_EQ(wf.workstreams["workstream-2"].meta.status, "ready");
}

TEST(TeamWorkflowControllerTest, RepairInconsistentAgentStatesLeavesLegitimateCompletionAlone) {
    TeamWorkflowState wf;
    wf.phase = Phase::Execution;
    wf.workers_launched = true;
    wf.tree_agents = {
        makeAgent("erasmus", "Erasmus", "leader", "supervising"),
    };
    wf.worker_finished["worker-1"] = true;
    wf.last_completed_response["worker-1"] = std::string(
        "Completed the MCP server extensions across four phases. Phase 1 added test_trace_logger.py "
        "and test_detect_patterns.py (17 tests, all passing). Phase 2 introduced smart_test_select "
        "and session_context tools with bootstrap data/test_map.json (12 tests). Phase 3 delivered "
        "manage_promotions across list/promote/retire/stats commands. All tool registrations landed "
        "in src/mcp/mcp_server.py and tests are in tests/unit/. Total 50/50 new tests pass.");
    Workstream ws;
    ws.id = "workstream-2";
    ws.agent_id = "worker-1";
    ws.accepted = true;
    ws.meta.status = "approved";
    wf.workstreams[ws.id] = ws;

    MockWorkflowDelegate delegate;
    delegate.derived_status_by_agent["erasmus"] = "supervising";

    TeamWorkflowController controller(wf);
    controller.setDelegate(&delegate);

    const bool recovered = controller.repairInconsistentAgentStates(team_app::StateAuditTrigger::Transition);

    EXPECT_FALSE(recovered);
    EXPECT_TRUE(wf.worker_finished["worker-1"]);
    EXPECT_TRUE(wf.workstreams["workstream-2"].accepted);
    EXPECT_TRUE(wf.last_completed_response.contains("worker-1"));
    for (const auto& [title, _] : delegate.state_audit_reports) {
        EXPECT_EQ(title.find("[SA-COMPLETION-001]"), std::string::npos);
    }
}

TEST(TeamWorkflowControllerTest, EnsureCriticalReviewTurnsActiveStartsMissingWorkerSynthesisAfterRestore) {
    TeamWorkflowState wf;
    wf.phase = Phase::Execution;
    wf.workers_launched = true;
    wf.current_task_utf8 = "Resume the restored implementation and report current status.";
    wf.target_project_path = "/repo";
    wf.tree_agents = {
        makeAgent("erasmus", "Erasmus", "leader", "supervising"),
        makeAgent("fenrus", "Fenrus", "leader", "supervising"),
        makeAgent("worker-1", "Worker 1", "worker", "done"),
        makeAgent("worker-2", "Worker 2", "worker", "planning", {
            makeAgent("worker-2-subworker-1", "Worker 2 Subworker 1", "subworker", "done"),
            makeAgent("worker-2-subworker-2", "Worker 2 Subworker 2", "subworker", "done"),
            makeAgent("worker-2-subworker-3", "Worker 2 Subworker 3", "subworker", "done"),
        }),
        makeAgent("worker-3", "Worker 3", "worker", "done"),
    };
    wf.worker_finished["worker-1"] = true;
    wf.worker_finished["worker-2"] = false;
    wf.worker_finished["worker-2-subworker-1"] = true;
    wf.worker_finished["worker-2-subworker-2"] = true;
    wf.worker_finished["worker-2-subworker-3"] = true;
    wf.worker_finished["worker-3"] = true;
    wf.worker_subplan_states["worker-2"] = {
        .assignment = "Restore the runtime bridge and summarize the current status.",
        .plan = "Subworker 1: reconnect the bridge.\nSubworker 2: verify restore state.\nSubworker 3: summarize gaps.",
        .subworkers_launched = true,
        .synthesis_started = false,
    };
    wf.last_completed_response["worker-2-subworker-1"] = "Bridge reconnected.";
    wf.last_completed_response["worker-2-subworker-2"] = "Restore state verified.";
    wf.last_completed_response["worker-2-subworker-3"] = "Remaining gaps summarized.";

    MockWorkflowDelegate delegate;
    TeamWorkflowController controller(wf);
    controller.setDelegate(&delegate);

    const bool changed = controller.ensureCriticalReviewTurnsActive();

    EXPECT_TRUE(changed);
    EXPECT_TRUE(wf.worker_subplan_states.at("worker-2").synthesis_started);
    ASSERT_NE(team_app::findTreeAgent(wf.tree_agents, "worker-2"), nullptr);
    EXPECT_EQ(team_app::findTreeAgent(wf.tree_agents, "worker-2")->status, "synthesizing");
    ASSERT_EQ(delegate.dispatches.size(), 1u);
    EXPECT_EQ(delegate.dispatches.front().agent_id, "worker-2");
    EXPECT_TRUE(team_app::startsWith(delegate.dispatches.front().tag, "worker-2-synthesis-"));
    EXPECT_EQ(delegate.dispatches.front().role, "worker");
    EXPECT_EQ(delegate.dispatches.front().cwd, "/repo");
    ASSERT_EQ(delegate.state_audit_reports.size(), 1u);
    EXPECT_NE(delegate.state_audit_reports.front().first.find("Recovered Missing Worker Synthesis"),
              std::string::npos);
}

TEST(TeamWorkflowControllerTest,
     EnsureCriticalReviewTurnsActiveDemotesPrematureExecutionBackToPlanning) {
    TeamWorkflowState wf;
    wf.phase = Phase::Execution;
    wf.run_mode = TeamRunMode::Full;
    wf.plan_review_pending = true;
    wf.workers_launched = false;
    wf.erasmus_plan = "TEAM_COMPOSITION: PEER";
    wf.tree_agents = {
        makeAgent("erasmus", "Erasmus", "leader", "working"),
        makeAgent("fenrus", "Fenrus", "leader", "waiting"),
    };
    wf.pending_agent_resumes["fenrus"] = {
        .prompt = "review plan",
        .tag = "fenrus-review-1",
    };

    MockWorkflowDelegate delegate;
    TeamWorkflowController controller(wf);
    controller.setDelegate(&delegate);

    EXPECT_TRUE(controller.ensureCriticalReviewTurnsActive());
    EXPECT_EQ(wf.phase, Phase::Planning);
    ASSERT_NE(team_app::findTreeAgent(wf.tree_agents, "erasmus"), nullptr);
    ASSERT_NE(team_app::findTreeAgent(wf.tree_agents, "fenrus"), nullptr);
    EXPECT_EQ(team_app::findTreeAgent(wf.tree_agents, "erasmus")->status, "planning");
    EXPECT_EQ(team_app::findTreeAgent(wf.tree_agents, "fenrus")->status, "paused");
}

TEST(TeamWorkflowControllerTest,
     EnsureCriticalReviewTurnsActiveRepairsRestoredWorkerStuckSupervisingAfterSubworkersFinish) {
    TeamWorkflowState wf;
    wf.phase = Phase::Execution;
    wf.workers_launched = true;
    wf.current_task_utf8 = "Resume the restored implementation and report current status.";
    wf.target_project_path = "/repo";
    wf.tree_agents = {
        makeAgent("erasmus", "Erasmus", "leader", "supervising"),
        makeAgent("fenrus", "Fenrus", "leader", "supervising"),
        makeAgent("worker-1", "Worker 1", "worker", "done"),
        makeAgent("worker-2", "Worker 2", "worker", "supervising", {
            makeAgent("worker-2-subworker-1", "Worker 2 Subworker 1", "subworker", "done"),
            makeAgent("worker-2-subworker-2", "Worker 2 Subworker 2", "subworker", "done"),
            makeAgent("worker-2-subworker-3", "Worker 2 Subworker 3", "subworker", "done"),
        }),
        makeAgent("worker-3", "Worker 3", "worker", "done"),
    };
    wf.worker_finished["worker-1"] = true;
    wf.worker_finished["worker-2"] = false;
    wf.worker_finished["worker-2-subworker-1"] = true;
    wf.worker_finished["worker-2-subworker-2"] = true;
    wf.worker_finished["worker-2-subworker-3"] = true;
    wf.worker_finished["worker-3"] = true;
    wf.worker_subplan_states["worker-2"] = {
        .assignment = "Restore the runtime bridge and summarize the current status.",
        .plan = "Subworker 1: reconnect the bridge.\nSubworker 2: verify restore state.\nSubworker 3: summarize gaps.",
        .subworkers_launched = true,
        .synthesis_started = false,
    };
    wf.last_completed_response["worker-2-subworker-1"] = "Bridge reconnected.";
    wf.last_completed_response["worker-2-subworker-2"] = "Restore state verified.";
    wf.last_completed_response["worker-2-subworker-3"] = "Remaining gaps summarized.";

    MockWorkflowDelegate delegate;
    TeamWorkflowController controller(wf);
    controller.setDelegate(&delegate);

    const bool changed = controller.ensureCriticalReviewTurnsActive();

    EXPECT_TRUE(changed);
    EXPECT_TRUE(wf.worker_subplan_states.at("worker-2").synthesis_started);
    ASSERT_NE(team_app::findTreeAgent(wf.tree_agents, "worker-2"), nullptr);
    EXPECT_EQ(team_app::findTreeAgent(wf.tree_agents, "worker-2")->status, "synthesizing");
    ASSERT_EQ(delegate.dispatches.size(), 1u);
    EXPECT_EQ(delegate.dispatches.front().agent_id, "worker-2");
    EXPECT_TRUE(team_app::startsWith(delegate.dispatches.front().tag, "worker-2-synthesis-"));
    ASSERT_EQ(delegate.state_audit_reports.size(), 1u);
    EXPECT_NE(delegate.state_audit_reports.front().first.find("Recovered Missing Worker Synthesis"),
              std::string::npos);
}

TEST(TeamWorkflowControllerTest,
     EnsureCriticalReviewTurnsActiveRepairsWorkerDoneWhileRestoredSubworkerReviewIsPending) {
    TeamWorkflowState wf;
    wf.phase = Phase::Execution;
    wf.workers_launched = true;
    wf.tree_agents = {
        makeAgent("erasmus", "Erasmus", "leader", "supervising"),
        makeAgent("worker-1", "Worker 1", "worker", "done", {
            makeAgent("worker-1-subworker-1", "Worker 1 Subworker 1", "subworker", "awaiting_review"),
            makeAgent("worker-1-subworker-2", "Worker 1 Subworker 2", "subworker", "done"),
            makeAgent("worker-1-subworker-3", "Worker 1 Subworker 3", "subworker", "done"),
        }),
    };
    wf.worker_finished["worker-1"] = true;
    wf.worker_finished["worker-1-subworker-1"] = false;
    wf.worker_finished["worker-1-subworker-2"] = true;
    wf.worker_finished["worker-1-subworker-3"] = true;
    wf.completion_review_states["worker-1-subworker-1"] = CompletionReviewState{
        .primary_reviewer = "worker-1",
    };

    MockWorkflowDelegate delegate;
    TeamWorkflowController controller(wf);
    controller.setDelegate(&delegate);

    const bool changed = controller.ensureCriticalReviewTurnsActive();

    EXPECT_TRUE(changed);
    EXPECT_FALSE(wf.worker_finished.at("worker-1"));
    ASSERT_NE(team_app::findTreeAgent(wf.tree_agents, "worker-1"), nullptr);
    EXPECT_EQ(team_app::findTreeAgent(wf.tree_agents, "worker-1")->status, "reviewing_subworkers");
    EXPECT_TRUE(delegate.dispatches.empty());
    ASSERT_EQ(delegate.state_audit_reports.size(), 1u);
    EXPECT_NE(
        delegate.state_audit_reports.front().first.find("Recovered Worker-Done-But-Subworker-In-Review"),
        std::string::npos);
}

TEST(TeamWorkflowControllerTest,
     EnsureCriticalReviewTurnsActiveClearsImpossibleRestoredWorkerReviewAndReschedulesExecution) {
    TeamWorkflowState wf;
    wf.phase = Phase::Execution;
    wf.run_mode = TeamRunMode::Full;
    wf.workers_launched = true;
    wf.active_worker_count = 1;
    wf.current_task_utf8 = "Restore the worker and keep the workflow moving.";
    wf.target_project_path = "C:/repo/team";
    wf.tree_agents = {
        makeAgent("erasmus", "Erasmus", "leader", "supervising", {
            makeAgent("worker-1", "Worker 1", "worker", "waiting"),
        }),
        makeAgent("fenrus", "Fenrus", "leader", "supervising"),
    };

    Workstream ws;
    ws.id = "workstream-2";
    ws.agent_id = "worker-1";
    ws.assignment = "Worker 1: own the bounded fix.";
    ws.execution_contract = "EXECUTION_MODE: DIRECT\n1. Apply the fix.\n2. Verify it.";
    ws.ready_to_schedule = true;
    ws.meta.status = "ready";
    wf.workstreams[ws.id] = ws;

    team_app::TaskNode task;
    task.id = "task-3";
    task.agent_id = "worker-1";
    task.parent_workstream_id = ws.id;
    task.instruction = ws.execution_contract;
    task.execution_mode = "direct";
    task.meta.status = "ready";
    wf.task_nodes[task.id] = task;

    team_app::WorkerSubplanState state;
    state.assignment = ws.assignment;
    state.plan = ws.execution_contract;
    state.execute_directly = true;
    state.subworkers_launched = false;
    wf.worker_subplan_states["worker-1"] = state;

    wf.last_completed_response["worker-1"] = "Old stale partial worker output.";
    wf.completion_review_states["worker-1"] = CompletionReviewState{
        .primary_reviewer = "fenrus",
        .active_review_round = 1,
    };
    team_app::ReviewGate gate;
    gate.id = "review-gate-1";
    gate.scope_id = "task-3";
    gate.stage = "completion";
    gate.blocking_reviewer = "fenrus";
    gate.active = true;
    gate.decision = "pending";
    wf.review_gates[gate.id] = gate;

    MockWorkflowDelegate delegate;
    TeamWorkflowController controller(wf);
    controller.setDelegate(&delegate);

    const bool changed = controller.ensureCriticalReviewTurnsActive();

    EXPECT_TRUE(changed);
    EXPECT_FALSE(wf.completion_review_states.contains("worker-1"));
    EXPECT_FALSE(wf.review_gates.contains("review-gate-1"));
    ASSERT_FALSE(delegate.dispatches.empty());
    EXPECT_EQ(delegate.dispatches.back().agent_id, "worker-1");
    EXPECT_TRUE(team_app::startsWith(delegate.dispatches.back().tag, "worker-1-task-"));
    EXPECT_EQ(wf.workstreams.at("workstream-2").meta.status, "working");
    EXPECT_EQ(wf.task_nodes.at("task-3").meta.status, "working");
    ASSERT_NE(team_app::findTreeAgent(wf.tree_agents, "worker-1"), nullptr);
    EXPECT_EQ(team_app::findTreeAgent(wf.tree_agents, "worker-1")->status, "working");
}

TEST(TeamWorkflowControllerTest, ClearCompletionReviewTrackingRemovesSubjectScopedFallbackGate) {
    TeamWorkflowState wf;
    wf.phase = Phase::Execution;
    wf.tree_agents = {
        makeAgent("fenrus", "Fenrus", "leader", "reviewing"),
        makeAgent("worker-9", "Worker 9", "worker", "awaiting_review"),
    };
    wf.last_completed_response["worker-9"] = "completed result";
    wf.worker_finished["worker-9"] = true;
    wf.completion_review_states["worker-9"] = CompletionReviewState{
        .primary_reviewer = "fenrus",
        .active_review_round = 1,
    };
    team_app::ReviewGate gate;
    gate.id = "review-gate-fallback";
    gate.scope_id = "worker-9";
    gate.stage = "completion";
    gate.blocking_reviewer = "fenrus";
    gate.active = true;
    gate.decision = "pending";
    wf.review_gates[gate.id] = gate;

    MockWorkflowDelegate delegate;
    TeamWorkflowController controller(wf);
    controller.setDelegate(&delegate);

    const bool recovered = controller.ensureCompletionReviewActive("worker-9");

    EXPECT_TRUE(recovered);
    EXPECT_FALSE(wf.completion_review_states.contains("worker-9"));
    EXPECT_FALSE(wf.review_gates.contains("review-gate-fallback"));
}

TEST(TeamWorkflowControllerTest,
     EnsureCompletionReviewActiveDoesNotFlipSubjectToReviewingWithoutEffectiveReviewerTurn) {
    TeamWorkflowState wf;
    wf.phase = Phase::Execution;
    wf.run_mode = TeamRunMode::Full;
    wf.cli_preset_label = "Codex";
    wf.trust_status = "prompt_required";
    wf.tree_agents = {
        makeAgent("fenrus", "Fenrus", "leader", "awaiting_review"),
        makeAgent("worker-1", "Worker 1", "worker", "awaiting_review"),
    };
    wf.last_completed_response["worker-1"] = "A concrete completed line for review.";
    wf.completion_review_states["worker-1"] = CompletionReviewState{
        .primary_reviewer = "fenrus",
        .active_review_round = 1,
    };

    MockWorkflowDelegate delegate;
    delegate.default_dispatch_result = false;
    TeamWorkflowController controller(wf);
    controller.setDelegate(&delegate);

    const bool recovered = controller.ensureCompletionReviewActive("worker-1");

    EXPECT_FALSE(recovered);
    ASSERT_TRUE(wf.pending_agent_resumes.contains("fenrus"));
    EXPECT_EQ(team_app::findTreeAgent(wf.tree_agents, "worker-1")->status, "awaiting_review");
    EXPECT_NE(team_app::findTreeAgent(wf.tree_agents, "worker-1")->status, "reviewing");
}

TEST(TeamWorkflowControllerTest,
     EnsureCompletionReviewActiveAcceptsConcreteLightweightCreativeContribution) {
    TeamWorkflowState wf;
    wf.phase = Phase::Execution;
    wf.run_mode = TeamRunMode::Full;
    wf.current_task_utf8 =
        "please write a simple surprising talk, each worker from a different perspective adds a line in text in turn";
    wf.target_project_path = "C:/repo/team";
    wf.active_worker_count = 2;
    wf.tree_agents = {
        makeAgent("erasmus", "Erasmus", "leader", "supervising"),
        makeAgent("fenrus", "Fenrus", "leader", "reviewing"),
        makeAgent("worker-1", "Worker 1", "worker", "awaiting_review"),
    };
    wf.last_completed_response["worker-1"] =
        "Perspective: skeptical commuter\n"
        "I was counting the tram stops when the moon asked whether I had a spare ticket.";
    wf.completion_review_states["worker-1"] = CompletionReviewState{
        .primary_reviewer = "fenrus",
        .active_review_round = 1,
    };

    Workstream ws;
    ws.id = "workstream-1";
    ws.agent_id = "worker-1";
    ws.meta.status = "reviewing";
    wf.workstreams[ws.id] = ws;

    MockWorkflowDelegate delegate;
    TeamWorkflowController controller(wf);
    controller.setDelegate(&delegate);

    const bool recovered = controller.ensureCompletionReviewActive("worker-1");

    EXPECT_TRUE(recovered);
    EXPECT_TRUE(wf.worker_finished["worker-1"]);
    EXPECT_FALSE(wf.completion_review_states.contains("worker-1"));
    EXPECT_EQ(team_app::findTreeAgent(wf.tree_agents, "worker-1")->status, "done");
    EXPECT_TRUE(wf.workstreams["workstream-1"].accepted);
}

TEST(TeamWorkflowControllerTest, StateAuditRecoversBlockedDirectWorkerExecutionTurn) {
    TeamWorkflowState wf;
    wf.phase = Phase::Execution;
    wf.run_mode = TeamRunMode::Full;
    wf.active_worker_count = 1;
    wf.tree_agents = {
        makeAgent("erasmus", "Erasmus", "leader", "supervising"),
        makeAgent("fenrus", "Fenrus", "leader", "supervising"),
        makeAgent("worker-1", "Worker 1", "worker", "working"),
    };
    wf.worker_subplan_states["worker-1"] = team_app::WorkerSubplanState{
        .assignment = "Run the timed writer command.",
        .plan = "EXECUTION_MODE: DIRECT\nRun the exact command and report the hash.",
        .erasmus_review_complete = true,
        .fenrus_review_complete = true,
        .execute_directly = true,
    };

    MockWorkflowDelegate delegate;
    delegate.active_turn_by_agent["worker-1"] = true;
    delegate.derived_status_by_agent["erasmus"] = "supervising";
    delegate.derived_status_by_agent["fenrus"] = "supervising";
    delegate.derived_status_by_agent["worker-1"] = "working";
    delegate.process_snapshot_by_agent["worker-1"] = WorkflowDelegate::AgentProcessSnapshot{
        .exists = true,
        .uses_exec_transport = true,
        .awaiting_response = true,
        .waiting_for_server_reply = true,
        .server_wait_ms = 181000,
    };

    TeamWorkflowController controller(wf);
    controller.setDelegate(&delegate);

    const bool recovered = controller.forceRecoverBlockedState(team_app::StateAuditTrigger::Periodic);

    EXPECT_TRUE(recovered);
    ASSERT_FALSE(delegate.state_audit_reports.empty());
    EXPECT_NE(delegate.state_audit_reports.front().second.find("`worker-1`"),
              std::string::npos);
    ASSERT_FALSE(delegate.chat_lines.empty());
    EXPECT_NE(delegate.chat_lines.back().second.find("State audit restarted blocked work for Worker 1"),
              std::string::npos);
}

TEST(TeamWorkflowControllerTest,
     RecoverStalledAgentsPromotesSerialSharedFileArtifactWhileWorkerTurnIsStillActive) {
    const auto fixture_dir = makeArtifactFixtureDir("stalled_serial_shared_file_artifact");
    {
        std::ofstream output(fixture_dir / "story_dialog.txt", std::ios::binary);
        ASSERT_TRUE(output.good());
        output << "Are you still awake?\n";
        output << "Only enough to hear the rain.\n";
    }

    TeamWorkflowState wf;
    wf.phase = Phase::Execution;
    wf.run_mode = TeamRunMode::Full;
    wf.current_task_utf8 =
        "Work only in: " + pathUtf8(fixture_dir) + "\n\n"
        "Full mode. Return only a short plan that starts with `WORKER_COUNT: 5`.\n"
        "Create `story_dialog.txt` in the working directory.\n"
        "Write a simple coherent five-line dialog where each worker contributes exactly one line in turn.\n"
        "Worker 2 appends line 2 responding to Worker 1.\n"
        "Keep the file to exactly five non-empty lines total.\n";
    wf.target_project_path = pathUtf8(fixture_dir);
    wf.active_worker_count = 2;
    wf.workers_launched = true;
    wf.tree_agents = {
        makeAgent("erasmus", "Erasmus", "leader", "supervising"),
        makeAgent("fenrus", "Fenrus", "leader", "supervising"),
        makeAgent("worker-1", "Worker 1", "worker", "done"),
        makeAgent("worker-2", "Worker 2", "worker", "working"),
    };
    wf.worker_finished["worker-1"] = true;
    wf.workers_done = 1;
    wf.worker_subplan_states["worker-2"] = team_app::WorkerSubplanState{
        .assignment = "Worker 2\nDependencies: Worker 1\nAppend line 2 responding to line 1: \"Only enough to hear the rain.\"",
        .plan = "Worker 2\nDependencies: Worker 1\nAppend line 2 responding to line 1: \"Only enough to hear the rain.\"",
        .execute_directly = true,
    };

    Workstream ws;
    ws.id = "workstream-4";
    ws.agent_id = "worker-2";
    ws.meta.status = "working";
    wf.workstreams[ws.id] = ws;

    MockWorkflowDelegate delegate;
    delegate.process_snapshot_by_agent["worker-2"] = WorkflowDelegate::AgentProcessSnapshot{
        .exists = true,
        .uses_exec_transport = true,
        .awaiting_response = true,
        .waiting_for_server_reply = false,
        .idle_ms = 1000,
        .run_ms = 2000,
    };
    TeamWorkflowController controller(wf);
    controller.setDelegate(&delegate);

    controller.recoverStalledAgents();

    ASSERT_EQ(delegate.aborted_agents.size(), 1u);
    EXPECT_EQ(delegate.aborted_agents.front().first, "worker-2");
    EXPECT_TRUE(wf.worker_finished["worker-2"]);
    EXPECT_EQ(team_app::findTreeAgent(wf.tree_agents, "worker-2")->status, "done");
    EXPECT_EQ(wf.last_completed_response["worker-2"].find("Recovered completed serial shared-file contribution"), 0u);
}

TEST(TeamWorkflowControllerTest,
     RecoverStalledAgentsAcceptsExactCommandArtifactWhileWorkerTurnIsStillActive) {
    const auto fixture_dir = makeArtifactFixtureDir("stalled_exact_command_artifact");
    writeTimedWorkerArtifact(fixture_dir, 1, 3);

    TeamWorkflowState wf;
    wf.phase = Phase::Execution;
    wf.run_mode = TeamRunMode::Full;
    wf.current_task_utf8 =
        "Work only in: " + pathUtf8(fixture_dir) + "\n\n"
        "Operational coordination only. No coding, no repo exploration.\n"
        "Keep this exact mapping:\n"
        "1: worker_1_output.txt => python timed_writer.py --worker-id 1 --output worker_1_output.txt --iterations 3 --interval-seconds 3\n";
    wf.target_project_path = pathUtf8(fixture_dir);
    wf.active_worker_count = 1;
    wf.workers_launched = true;
    wf.tree_agents = {
        makeAgent("erasmus", "Erasmus", "leader", "supervising"),
        makeAgent("fenrus", "Fenrus", "leader", "supervising"),
        makeAgent("worker-1", "Worker 1", "worker", "working"),
    };
    wf.worker_finished["worker-1"] = false;
    wf.worker_subplan_states["worker-1"].assignment =
        "Run python timed_writer.py --worker-id 1 --output worker_1_output.txt --iterations 3 --interval-seconds 3.";
    wf.worker_subplan_states["worker-1"].plan =
        "EXECUTION_MODE: DIRECT\nRun the exact command and report concrete file facts.";
    wf.worker_subplan_states["worker-1"].execute_directly = true;

    Workstream ws;
    ws.id = "workstream-5";
    ws.agent_id = "worker-1";
    ws.meta.status = "working";
    wf.workstreams[ws.id] = ws;

    MockWorkflowDelegate delegate;
    delegate.process_snapshot_by_agent["worker-1"] = WorkflowDelegate::AgentProcessSnapshot{
        .exists = true,
        .uses_exec_transport = true,
        .awaiting_response = true,
        .waiting_for_server_reply = false,
        .has_finished_run = false,
        .completion_handled = false,
        .backend_is_legacy_pipe = false,
        .is_done = false,
        .idle_ms = 1000,
        .run_ms = 2000,
        .active_task_tag = "worker-1-task-5",
        .meaningful_output_size = 256,
    };

    TeamWorkflowController controller(wf);
    controller.setDelegate(&delegate);

    controller.recoverStalledAgents();

    ASSERT_EQ(delegate.aborted_agents.size(), 1u);
    EXPECT_EQ(delegate.aborted_agents.front().first, "worker-1");
    EXPECT_NE(delegate.aborted_agents.front().second.find("exact-command artifact"),
              std::string::npos);
    EXPECT_TRUE(wf.worker_finished["worker-1"]);
    EXPECT_EQ(wf.workers_done, 1);
    EXPECT_EQ(team_app::findTreeAgent(wf.tree_agents, "worker-1")->status, "done");
    EXPECT_TRUE(wf.workstreams["workstream-5"].accepted);
    EXPECT_EQ(wf.last_completed_response["worker-1"].find("Recovered completed exact-command"), 0u);
    EXPECT_EQ(wf.phase, Phase::Validation);
    EXPECT_NE(wf.synthesis_result.find("worker_1_output.txt"), std::string::npos);
    ASSERT_EQ(delegate.validation_done_responses.size(), 1u);
    EXPECT_NE(delegate.validation_done_responses.front().find("VERDICT: PASS"), std::string::npos);
    EXPECT_TRUE(delegate.dispatches.empty());
}

TEST(TeamWorkflowControllerTest,
     RecoverStalledAgentsRetriesSerialSharedFileWorkerEvenWhenCodexStillUsesCpu) {
    const auto fixture_dir = makeArtifactFixtureDir("stalled_serial_shared_file_high_cpu");
    {
        std::ofstream output(fixture_dir / "story_dialog.txt", std::ios::binary);
        ASSERT_TRUE(output.good());
        output << "Explorer: The bridge has vanished.\n";
    }

    TeamWorkflowState wf;
    wf.phase = Phase::Execution;
    wf.run_mode = TeamRunMode::Full;
    wf.current_task_utf8 =
        "Work only in: " + pathUtf8(fixture_dir) + "\n\n"
        "Full mode. Return only a short plan that starts with `WORKER_COUNT: 5`.\n"
        "Create `story_dialog.txt` in the working directory.\n"
        "Write a simple coherent five-line dialog where each worker contributes exactly one line in turn.\n"
        "Worker 2 appends exactly line 2 as the skeptic: `Skeptic: Bridges do not vanish; people hide them.`\n"
        "Keep the file to exactly five non-empty lines total.\n";
    wf.target_project_path = pathUtf8(fixture_dir);
    wf.active_worker_count = 2;
    wf.workers_launched = true;
    wf.tree_agents = {
        makeAgent("erasmus", "Erasmus", "leader", "supervising"),
        makeAgent("fenrus", "Fenrus", "leader", "supervising"),
        makeAgent("worker-1", "Worker 1", "worker", "done"),
        makeAgent("worker-2", "Worker 2", "worker", "working"),
    };
    wf.worker_finished["worker-1"] = true;
    wf.workers_done = 1;
    wf.worker_subplan_states["worker-2"] = team_app::WorkerSubplanState{
        .assignment = "Worker 2\nDependencies: Worker 1\nAppend line 2: `Skeptic: Bridges do not vanish; people hide them.` to `story_dialog.txt`.",
        .plan = "Worker 2\nDependencies: Worker 1\nAppend line 2: `Skeptic: Bridges do not vanish; people hide them.` to `story_dialog.txt`.",
        .execute_directly = true,
    };

    MockWorkflowDelegate delegate;
    delegate.process_snapshot_by_agent["worker-2"] = WorkflowDelegate::AgentProcessSnapshot{
        .exists = true,
        .uses_exec_transport = true,
        .awaiting_response = true,
        .waiting_for_server_reply = false,
        .has_finished_run = false,
        .completion_handled = true,
        .backend_is_legacy_pipe = false,
        .is_done = false,
        .idle_ms = 130000,
        .run_ms = 500000,
        .active_task_tag = "worker-2-task-4",
        .meaningful_output_size = 128,
    };
    delegate.cpu_by_agent["worker-2"] = 95.0;
    wf.agent_soft_nudge_count["worker-2"] = 1;

    TeamWorkflowController controller(wf);
    controller.setDelegate(&delegate);

    controller.recoverStalledAgents();

    ASSERT_EQ(delegate.aborted_agents.size(), 1u);
    EXPECT_EQ(delegate.aborted_agents.front().first, "worker-2");
    EXPECT_NE(delegate.aborted_agents.front().second.find("no output for 130s"),
              std::string::npos);
}

TEST(TeamWorkflowControllerTest,
     StateAuditPromotesSerialSharedFileArtifactProgressAndLaunchesNextWorker) {
    const auto fixture_dir = makeArtifactFixtureDir("audit_promotes_serial_shared_file_progress");
    {
        std::ofstream output(fixture_dir / "story_dialog.txt", std::ios::binary);
        ASSERT_TRUE(output.good());
        output << "Hello there, is anyone awake in this old house?\n";
        output << "I am, and I've been waiting.\n";
        output << "What were you waiting for?\n";
        output << "For the walls to answer you back.\n";
    }

    TeamWorkflowState wf;
    wf.phase = Phase::Execution;
    wf.run_mode = TeamRunMode::Full;
    wf.current_task_utf8 =
        "Work only in: " + pathUtf8(fixture_dir) + "\n\n"
        "Full mode. Return only a short plan that starts with `WORKER_COUNT: 5`.\n"
        "Create `story_dialog.txt` in the working directory.\n"
        "Write a simple coherent five-line dialog where each worker contributes exactly one line in turn.\n"
        "Worker 4 appends line 4 with a small surprising turn: \"For the walls to answer you back.\"\n"
        "Worker 5 appends line 5 resolving the dialog cleanly: \"Then let's leave before they do.\"\n"
        "Keep the file to exactly five non-empty lines total.\n";
    wf.target_project_path = pathUtf8(fixture_dir);
    wf.active_worker_count = 5;
    wf.workers_launched = true;
    wf.workers_done = 3;
    wf.tree_agents = {
        makeAgent("erasmus", "Erasmus", "leader", "supervising"),
        makeAgent("fenrus", "Fenrus", "leader", "supervising"),
        makeAgent("worker-1", "Worker 1", "worker", "done"),
        makeAgent("worker-2", "Worker 2", "worker", "done"),
        makeAgent("worker-3", "Worker 3", "worker", "done"),
        makeAgent("worker-4", "Worker 4", "worker", "working"),
        makeAgent("worker-5", "Worker 5", "worker", "waiting"),
    };
    wf.worker_finished["worker-1"] = true;
    wf.worker_finished["worker-2"] = true;
    wf.worker_finished["worker-3"] = true;
    wf.worker_finished["worker-4"] = false;

    wf.worker_subplan_states["worker-4"] = team_app::WorkerSubplanState{
        .assignment = "Worker 4\nDependencies: Worker 3\nAppend line 4 with a small surprising turn: \"For the walls to answer you back.\"",
        .plan = "Worker 4\nDependencies: Worker 3\nAppend line 4 with a small surprising turn: \"For the walls to answer you back.\"",
        .execute_directly = true,
    };
    wf.worker_subplan_states["worker-5"] = team_app::WorkerSubplanState{
        .assignment = "Worker 5\nDependencies: Worker 4\nAppend line 5 resolving the dialog cleanly: \"Then let's leave before they do.\"",
        .plan = "Worker 5\nDependencies: Worker 4\nAppend line 5 resolving the dialog cleanly: \"Then let's leave before they do.\"",
        .execute_directly = true,
    };

    Workstream ws4;
    ws4.id = "workstream-8";
    ws4.agent_id = "worker-4";
    ws4.assignment = wf.worker_subplan_states["worker-4"].assignment;
    ws4.execution_contract = wf.worker_subplan_states["worker-4"].plan;
    ws4.meta.status = "working";
    wf.workstreams[ws4.id] = ws4;

    Workstream ws5;
    ws5.id = "workstream-10";
    ws5.agent_id = "worker-5";
    ws5.assignment = wf.worker_subplan_states["worker-5"].assignment;
    ws5.execution_contract = wf.worker_subplan_states["worker-5"].plan;
    ws5.meta.status = "blocked";
    ws5.meta.dependencies = {"worker-4"};
    wf.workstreams[ws5.id] = ws5;

    MockWorkflowDelegate delegate;
    TeamWorkflowController controller(wf);
    controller.setDelegate(&delegate);

    controller.runStateConsistencyAudit(team_app::StateAuditTrigger::Periodic);

    EXPECT_TRUE(wf.worker_finished["worker-4"]);
    EXPECT_TRUE(wf.workstreams["workstream-8"].accepted);
    ASSERT_FALSE(delegate.dispatches.empty());
    EXPECT_EQ(delegate.dispatches.back().agent_id, "worker-5");
    EXPECT_TRUE(team_app::startsWith(delegate.dispatches.back().tag, "worker-5-task-"));
    bool saw_repair = false;
    for (const auto& [title, detail] : delegate.state_audit_reports) {
        if (title == "Recovered Serial Shared-File Artifact Progress" &&
            detail.find("worker-4") != std::string::npos) {
            saw_repair = true;
            break;
        }
    }
    EXPECT_TRUE(saw_repair);
}

TEST(TeamWorkflowControllerTest,
     WorkersDoneAutoSynthesizesAndValidatesCompletedSerialSharedFileArtifact) {
    const auto fixture_dir = makeArtifactFixtureDir("workers_done_auto_synthesizes_serial_shared_file");
    {
        std::ofstream output(fixture_dir / "story_dialog.txt", std::ios::binary);
        ASSERT_TRUE(output.good());
        output << "Explorer: The bridge has vanished.\n";
        output << "Skeptic: Bridges do not vanish; people hide them.\n";
        output << "Builder: Then I will build us a louder one.\n";
        output << "Witness: Quiet, the river is carrying lanterns.\n";
        output << "Mediator: Follow the lights, and argue after breakfast.\n";
    }

    TeamWorkflowState wf;
    wf.phase = Phase::Execution;
    wf.run_mode = TeamRunMode::Full;
    wf.current_task_utf8 =
        "Work only in: " + pathUtf8(fixture_dir) + "\n\n"
        "Create `story_dialog.txt` in the working directory.\n"
        "Write a simple coherent five-line dialog where each worker contributes exactly one line in turn.\n"
        "Worker 5 appends line 5 resolving the dialog cleanly: \"Mediator: Follow the lights, and argue after breakfast.\"\n"
        "Keep the file to exactly five non-empty lines total.\n";
    wf.target_project_path = pathUtf8(fixture_dir);
    wf.active_worker_count = 5;
    wf.workers_done = 5;
    wf.workers_launched = true;
    wf.tree_agents = {
        makeAgent("erasmus", "Erasmus", "leader", "supervising"),
        makeAgent("fenrus", "Fenrus", "leader", "supervising"),
        makeAgent("worker-1", "Worker 1", "worker", "done"),
        makeAgent("worker-2", "Worker 2", "worker", "done"),
        makeAgent("worker-3", "Worker 3", "worker", "done"),
        makeAgent("worker-4", "Worker 4", "worker", "done"),
        makeAgent("worker-5", "Worker 5", "worker", "done"),
    };
    for (int index = 1; index <= 5; ++index) {
        wf.worker_finished["worker-" + std::to_string(index)] = true;
    }

    MockWorkflowDelegate delegate;
    TeamWorkflowController controller(wf);
    controller.setDelegate(&delegate);

    controller.onWorkersDone();

    EXPECT_EQ(wf.phase, Phase::Validation);
    EXPECT_NE(wf.synthesis_result.find("WORKER_COUNT: 5"), std::string::npos);
    EXPECT_NE(wf.synthesis_result.find("Mediator: Follow the lights, and argue after breakfast."),
              std::string::npos);
    ASSERT_EQ(delegate.validation_done_responses.size(), 1u);
    EXPECT_NE(delegate.validation_done_responses.front().find("VERDICT: PASS"), std::string::npos);
    EXPECT_TRUE(delegate.dispatches.empty());
}

TEST(TeamWorkflowControllerTest, SynthesisDoneAutoValidatesCompletedSerialSharedFileArtifact) {
    const auto fixture_dir = makeArtifactFixtureDir("synthesis_auto_validates_serial_shared_file");
    {
        std::ofstream output(fixture_dir / "story_dialog.txt", std::ios::binary);
        ASSERT_TRUE(output.good());
        output << "Explorer: The bridge has vanished.\n";
        output << "Skeptic: Bridges do not vanish; people hide them.\n";
        output << "Builder: Then I will build us a louder one.\n";
        output << "Witness: Quiet, the river is carrying lanterns.\n";
        output << "Mediator: Follow the lights, and argue after breakfast.\n";
    }

    TeamWorkflowState wf;
    wf.phase = Phase::Synthesis;
    wf.run_mode = TeamRunMode::Full;
    wf.current_task_utf8 =
        "Work only in: " + pathUtf8(fixture_dir) + "\n\n"
        "Create `story_dialog.txt` in the working directory.\n"
        "Write a simple coherent five-line dialog where each worker contributes exactly one line in turn.\n"
        "Worker 5 appends line 5 resolving the dialog cleanly: \"Mediator: Follow the lights, and argue after breakfast.\"\n"
        "Keep the file to exactly five non-empty lines total.\n";
    wf.target_project_path = pathUtf8(fixture_dir);
    wf.active_worker_count = 5;
    wf.tree_agents = {
        makeAgent("erasmus", "Erasmus", "leader", "synthesizing"),
        makeAgent("fenrus", "Fenrus", "leader", "supervising"),
    };

    MockWorkflowDelegate delegate;
    TeamWorkflowController controller(wf);
    controller.setDelegate(&delegate);

    controller.onSynthesisDone("The five-line dialog is assembled.");

    EXPECT_EQ(wf.phase, Phase::Validation);
    ASSERT_EQ(delegate.validation_done_responses.size(), 1u);
    EXPECT_NE(delegate.validation_done_responses.front().find("VERDICT: PASS"), std::string::npos);
    EXPECT_TRUE(delegate.dispatches.empty());
}

TEST(TeamWorkflowControllerTest, WorkersDoneAutoSynthesizesAndValidatesExactCommandArtifacts) {
    const auto fixture_dir = makeArtifactFixtureDir("workers_done_auto_validates_exact_command");
    writeTimedWorkerArtifact(fixture_dir, 1, 3);
    writeTimedWorkerArtifact(fixture_dir, 2, 3);

    TeamWorkflowState wf;
    wf.phase = Phase::Execution;
    wf.run_mode = TeamRunMode::Full;
    wf.current_task_utf8 =
        "Work only in: " + pathUtf8(fixture_dir) + "\n\n"
        "Operational coordination only. No coding, no repo exploration.\n"
        "Keep this exact mapping:\n"
        "1: worker_1_output.txt => python timed_writer.py --worker-id 1 --output worker_1_output.txt --iterations 3 --interval-seconds 3\n"
        "2: worker_2_output.txt => python timed_writer.py --worker-id 2 --output worker_2_output.txt --iterations 3 --interval-seconds 3\n";
    wf.target_project_path = pathUtf8(fixture_dir);
    wf.active_worker_count = 2;
    wf.workers_done = 2;
    wf.workers_launched = true;
    wf.tree_agents = {
        makeAgent("erasmus", "Erasmus", "leader", "supervising"),
        makeAgent("fenrus", "Fenrus", "leader", "supervising"),
        makeAgent("worker-1", "Worker 1", "worker", "done"),
        makeAgent("worker-2", "Worker 2", "worker", "done"),
    };
    for (int index = 1; index <= 2; ++index) {
        const std::string worker_id = "worker-" + std::to_string(index);
        wf.worker_finished[worker_id] = true;
        wf.worker_subplan_states[worker_id].assignment =
            "Run python timed_writer.py --worker-id " + std::to_string(index) +
            " --output worker_" + std::to_string(index) +
            "_output.txt --iterations 3 --interval-seconds 3.";
        wf.worker_subplan_states[worker_id].plan =
            "EXECUTION_MODE: DIRECT\nRun the exact command and report concrete file facts.";
        wf.worker_subplan_states[worker_id].execute_directly = true;
    }

    MockWorkflowDelegate delegate;
    TeamWorkflowController controller(wf);
    controller.setDelegate(&delegate);

    controller.onWorkersDone();

    EXPECT_EQ(wf.phase, Phase::Validation);
    EXPECT_NE(wf.synthesis_result.find("WORKER_COUNT: 2"), std::string::npos);
    EXPECT_NE(wf.synthesis_result.find("worker_1_output.txt"), std::string::npos);
    EXPECT_NE(wf.synthesis_result.find("sha256="), std::string::npos);
    ASSERT_EQ(delegate.validation_done_responses.size(), 1u);
    EXPECT_NE(delegate.validation_done_responses.front().find("VERDICT: PASS"), std::string::npos);
    EXPECT_NE(delegate.validation_done_responses.front().find("FOLLOW_UP: NONE"), std::string::npos);
    EXPECT_TRUE(delegate.dispatches.empty());
}

TEST(TeamWorkflowControllerTest, SynthesisDoneAutoValidatesExactCommandArtifacts) {
    const auto fixture_dir = makeArtifactFixtureDir("synthesis_auto_validates_exact_command");
    writeTimedWorkerArtifact(fixture_dir, 1, 3);

    TeamWorkflowState wf;
    wf.phase = Phase::Synthesis;
    wf.run_mode = TeamRunMode::Full;
    wf.current_task_utf8 =
        "Work only in: " + pathUtf8(fixture_dir) + "\n\n"
        "Operational coordination only. Keep this exact mapping:\n"
        "1: worker_1_output.txt => python timed_writer.py --worker-id 1 --output worker_1_output.txt --iterations 3 --interval-seconds 3\n";
    wf.target_project_path = pathUtf8(fixture_dir);
    wf.active_worker_count = 1;
    wf.tree_agents = {
        makeAgent("erasmus", "Erasmus", "leader", "synthesizing"),
        makeAgent("fenrus", "Fenrus", "leader", "supervising"),
    };
    wf.worker_subplan_states["worker-1"].assignment =
        "Run python timed_writer.py --worker-id 1 --output worker_1_output.txt --iterations 3 --interval-seconds 3.";

    MockWorkflowDelegate delegate;
    TeamWorkflowController controller(wf);
    controller.setDelegate(&delegate);

    controller.onSynthesisDone("All exact-command artifacts are present.");

    EXPECT_EQ(wf.phase, Phase::Validation);
    ASSERT_EQ(delegate.validation_done_responses.size(), 1u);
    EXPECT_NE(delegate.validation_done_responses.front().find("VERDICT: PASS"), std::string::npos);
    EXPECT_TRUE(delegate.dispatches.empty());
}

TEST(TeamWorkflowControllerTest, StateAuditClearsStaleNonBlockingLeaderResume) {
    TeamWorkflowState wf;
    wf.phase = Phase::Execution;
    wf.tree_agents = {
        makeAgent("erasmus", "Erasmus", "leader", "paused"),
        makeAgent("worker-1", "Worker 1", "worker", "awaiting_review"),
        makeAgent("fenrus", "Fenrus", "leader", "supervising"),
    };
    wf.pending_agent_resumes["erasmus"] = PendingResume{
        .prompt = "Review the worker progress and react if needed.",
        .tag = "oversight-erasmus-12",
        .detail = "leader supervision stalled",
        .wait_for_network = false,
        .automatic_retry = true,
        .resume_attempts = 1,
        .queued_tick = 1000,
        .next_retry_tick = 1100,
    };

    MockWorkflowDelegate delegate;
    delegate.derived_status_by_agent["erasmus"] = "supervising";
    delegate.derived_status_by_agent["worker-1"] = "awaiting_review";
    delegate.derived_status_by_agent["fenrus"] = "supervising";

    TeamWorkflowController controller(wf);
    controller.setDelegate(&delegate);

    controller.runStateConsistencyAudit(team_app::StateAuditTrigger::Periodic);

    EXPECT_FALSE(wf.pending_agent_resumes.contains("erasmus"));
    EXPECT_EQ(team_app::findTreeAgent(wf.tree_agents, "erasmus")->status, "supervising");
    ASSERT_EQ(delegate.cleared_failed_runs.size(), 1u);
    EXPECT_EQ(delegate.cleared_failed_runs.front(), "erasmus");
    ASSERT_FALSE(delegate.state_audit_reports.empty());
    EXPECT_NE(delegate.state_audit_reports.front().first.find("Cleared Non-Blocking Leader Resume"),
              std::string::npos);
}

TEST(TeamWorkflowControllerTest, RunOversightDefersWhileBlockingCompletionReviewIsPending) {
    TeamWorkflowState wf;
    wf.phase = Phase::Execution;
    wf.run_mode = TeamRunMode::Full;
    wf.active_worker_count = 2;
    wf.tree_agents = {
        makeAgent("erasmus", "Erasmus", "leader", "supervising"),
        makeAgent("fenrus", "Fenrus", "leader", "reviewing"),
        makeAgent("worker-1", "Worker 1", "worker", "awaiting_review"),
        makeAgent("worker-2", "Worker 2", "worker", "waiting"),
    };
    wf.completion_review_states["worker-1"] = CompletionReviewState{
        .primary_reviewer = "fenrus",
        .active_review_round = 1,
    };

    MockWorkflowDelegate delegate;
    delegate.now_tick = 5000;

    TeamWorkflowController controller(wf);
    controller.setDelegate(&delegate);

    EXPECT_FALSE(controller.runOversight(false));
    EXPECT_TRUE(delegate.dispatches.empty());
}

TEST(TeamWorkflowControllerTest, CompletedOversightTurnRequeuesBlockingCompletionReview) {
    TeamWorkflowState wf;
    wf.phase = Phase::Execution;
    wf.run_mode = TeamRunMode::Full;
    wf.active_worker_count = 2;
    wf.tree_agents = {
        makeAgent("erasmus", "Erasmus", "leader", "supervising"),
        makeAgent("fenrus", "Fenrus", "leader", "reviewing"),
        makeAgent("worker-1", "Worker 1", "worker", "awaiting_review"),
        makeAgent("worker-2", "Worker 2", "worker", "waiting"),
    };
    wf.worker_subplan_states["worker-1"].assignment = "Write line 1.";
    wf.worker_subplan_states["worker-1"].plan = "EXECUTION_MODE: DIRECT\nWrite one line.";
    wf.last_completed_response["worker-1"] = "story_dialog.txt now has one line.";
    wf.completion_review_states["worker-1"] = CompletionReviewState{
        .primary_reviewer = "fenrus",
        .active_review_round = 1,
    };

    MockWorkflowDelegate delegate;
    TeamWorkflowController controller(wf);
    controller.setDelegate(&delegate);

    controller.handleCompletedPrompt(
        "fenrus",
        "oversight-fenrus-5",
        "worker-1: CONTINUE\nworker-2: CONTINUE");

    ASSERT_FALSE(delegate.dispatches.empty());
    EXPECT_EQ(delegate.dispatches.back().agent_id, "fenrus");
    EXPECT_TRUE(team_app::startsWith(delegate.dispatches.back().tag,
                                     "worker-1-review-by-fenrus-round-1"));
}

TEST(TeamWorkflowControllerTest, ManualFollowUpStartsNewTaskForCompletedSession) {
    TeamWorkflowState wf;
    wf.phase = Phase::Complete;
    wf.tree_agents = {
        makeAgent("erasmus", "Erasmus", "leader", "done"),
    };

    MockWorkflowDelegate delegate;
    TeamWorkflowController controller(wf);
    controller.setDelegate(&delegate);

    controller.handleCompletedPrompt(
        "erasmus",
        "manual-followup-erasmus-1",
        "REPLY | I noted the completed delivery and will start a concrete follow-up now.\n"
        "FOLLOW_UP | START | status after restore");

    ASSERT_EQ(delegate.chat_lines.size(), 1u);
    EXPECT_EQ(delegate.chat_lines.front().first, ChatLineRole::Erasmus);
    EXPECT_EQ(delegate.chat_lines.front().second,
              "I noted the completed delivery and will start a concrete follow-up now.");
    ASSERT_EQ(delegate.started_follow_up_tasks.size(), 1u);
    EXPECT_EQ(delegate.started_follow_up_tasks.front(), "status after restore");
    EXPECT_TRUE(wf.deferred_follow_up_notes.empty());
}

TEST(TeamWorkflowControllerTest, ManualFollowUpDefersNoteDuringActiveSession) {
    TeamWorkflowState wf;
    wf.phase = Phase::Execution;
    wf.tree_agents = {
        makeAgent("erasmus", "Erasmus", "leader", "paused"),
    };

    MockWorkflowDelegate delegate;
    delegate.derived_status_by_agent["erasmus"] = "supervising";

    TeamWorkflowController controller(wf);
    controller.setDelegate(&delegate);

    controller.handleCompletedPrompt(
        "erasmus",
        "manual-followup-erasmus-2",
        "REPLY | I noted the follow-up and will carry it after the current plan completes.\n"
        "FOLLOW_UP | DEFER | status after restore");

    ASSERT_EQ(delegate.chat_lines.size(), 2u);
    EXPECT_EQ(delegate.chat_lines[0].first, ChatLineRole::Erasmus);
    EXPECT_EQ(delegate.chat_lines[0].second,
              "I noted the follow-up and will carry it after the current plan completes.");
    EXPECT_EQ(delegate.chat_lines[1].first, ChatLineRole::Dim);
    EXPECT_EQ(delegate.chat_lines[1].second,
              "Erasmus queued a deferred follow-up for after the current plan completes.");
    ASSERT_EQ(wf.deferred_follow_up_notes.size(), 1u);
    EXPECT_EQ(wf.deferred_follow_up_notes.front(), "status after restore");
    ASSERT_NE(team_app::findTreeAgent(wf.tree_agents, "erasmus"), nullptr);
    EXPECT_EQ(team_app::findTreeAgent(wf.tree_agents, "erasmus")->status, "supervising");
    EXPECT_TRUE(delegate.started_follow_up_tasks.empty());
}

// Verifies simple mode advances after one revision round instead of looping reviews.
TEST(TeamWorkflowControllerTest, SimplePlanReviewAutoAcceptsAfterRevisionLimit) {
    // TEAM_APP_MEMO.md F5: after the configured review limit Fenrus's
    // REVISE verdict is overridden and the plan is auto-accepted into
    // execution rather than cycling Erasmus revisions forever.
    TeamWorkflowState wf;
    wf.phase = Phase::Planning;
    wf.run_mode = team_app::TeamRunMode::Simple;
    wf.current_task_utf8 =
        "Add a short comment above the compile-guard test and run the relevant test.";
    wf.target_project_path = "/repo";
    wf.tree_agents = {
        makeAgent("erasmus", "Erasmus", "leader", "planning"),
        makeAgent("fenrus", "Fenrus", "leader", "waiting"),
    };

    MockWorkflowDelegate delegate;
    TeamWorkflowController controller(wf);
    controller.setDelegate(&delegate);

    controller.handleCompletedPrompt(
        "erasmus",
        "erasmus-plan-1",
        "1. Edit the test.\n2. Build and run the relevant test.");

    ASSERT_FALSE(delegate.dispatches.empty());
    EXPECT_EQ(delegate.dispatches.back().agent_id, "fenrus");
    EXPECT_TRUE(team_app::startsWith(delegate.dispatches.back().tag, "fenrus-review-"));

    controller.handleCompletedPrompt(
        "fenrus",
        "fenrus-review-2",
        "Narrow the verification to the single relevant test.\nDECISION: REVISE");

    ASSERT_GE(delegate.dispatches.size(), 2u);
    EXPECT_EQ(delegate.dispatches.back().agent_id, "erasmus");
    EXPECT_TRUE(team_app::startsWith(delegate.dispatches.back().tag, "erasmus-adjust-"));
    EXPECT_EQ(wf.review_round, 1);
    EXPECT_EQ(wf.phase, Phase::Planning);

    controller.handleCompletedPrompt(
        "erasmus",
        "erasmus-adjust-3",
        "1. Edit the test.\n2. Build wizard_tests.\n3. Run only TeamAppSharedCompileGuard.");

    ASSERT_GE(delegate.dispatches.size(), 3u);
    EXPECT_EQ(delegate.dispatches.back().agent_id, "fenrus");
    EXPECT_TRUE(team_app::startsWith(delegate.dispatches.back().tag, "fenrus-review-"));

    // review_round is now 1, kMaxSimplePlanReviewRounds is 1 → next REVISE
    // hits the limit and triggers auto-accept.
    controller.handleCompletedPrompt(
        "fenrus",
        "fenrus-review-4",
        "One last optional nit about wording.\nDECISION: REVISE");

    EXPECT_TRUE(wf.workers_launched);
    EXPECT_EQ(wf.phase, Phase::Execution);
    // The auto-accept path does NOT increment review_round, so it stays at
    // its pre-limit value.
    EXPECT_EQ(wf.review_round, 1);
    ASSERT_FALSE(delegate.dispatches.empty());
    EXPECT_TRUE(team_app::startsWith(delegate.dispatches.back().tag, "simple-execution-"));
    bool saw_auto_accept_chat = false;
    for (const auto& [role, text] : delegate.chat_lines) {
        (void)role;
        if (text.find("Plan auto-accepted") != std::string::npos) {
            saw_auto_accept_chat = true;
            break;
        }
    }
    EXPECT_TRUE(saw_auto_accept_chat);
}

TEST(TeamWorkflowControllerTest, FullPlanReviewAutoAcceptsBeyondReviewLimit) {
    // TEAM_APP_MEMO.md F5: at the configured review limit a Fenrus REVISE
    // verdict is overridden into auto-accept, the plan is dispatched into
    // execution, and the run-log entry "plan_auto_accepted" is emitted.
    TeamWorkflowState wf;
    wf.phase = Phase::Planning;
    wf.run_mode = TeamRunMode::Full;
    wf.current_task_utf8 = "Check plan review revision-limit handling.";
    wf.target_project_path = "C:/repo/team";
    wf.review_round = team_app::kMaxReviewRounds;
    wf.erasmus_plan =
        "WORKER_COUNT: 3\n\n"
        "Worker 1\n"
        "- Inspect the current boundary.\n" +
        contextContractFor(1, "src/team_app planning boundary") + "\n"
        "Worker 2\n"
        "- Implement the first safe change.\n" +
        contextContractFor(2, "src/team_app implementation lane") + "\n"
        "Worker 3\n"
        "- Verify integration risk.\n" +
        contextContractFor(3, "tests/unit/team_workflow_controller_test.cpp");
    wf.tree_agents = {
        makeAgent("erasmus", "Erasmus", "leader", "planning", {
            makeAgent("worker-1", "Worker 1", "worker", "waiting"),
            makeAgent("worker-2", "Worker 2", "worker", "waiting"),
            makeAgent("worker-3", "Worker 3", "worker", "waiting"),
        }),
        makeAgent("fenrus", "Fenrus", "leader", "reviewing"),
    };

    MockWorkflowDelegate delegate;
    TeamWorkflowController controller(wf);
    controller.setDelegate(&delegate);

    controller.handleCompletedPrompt(
        "fenrus",
        "fenrus-review-9",
        "The plan still misses a blocking detail.\nDECISION: REVISE");

    EXPECT_EQ(wf.phase, Phase::Execution);
    EXPECT_TRUE(wf.workers_launched);
    EXPECT_FALSE(wf.plan_review_pending);
    // The auto-accept path does NOT increment review_round.
    EXPECT_EQ(wf.review_round, team_app::kMaxReviewRounds);
    ASSERT_FALSE(delegate.dispatches.empty());
    bool saw_auto_accept_chat = false;
    for (const auto& [role, text] : delegate.chat_lines) {
        (void)role;
        if (text.find("Plan auto-accepted") != std::string::npos &&
            text.find("memo policy") != std::string::npos) {
            saw_auto_accept_chat = true;
            break;
        }
    }
    EXPECT_TRUE(saw_auto_accept_chat);
}

TEST(TeamWorkflowControllerTest, BareFenrusReviseOnExactCommandPlanLaunchesWorkers) {
    TeamWorkflowState wf;
    wf.phase = Phase::Planning;
    wf.run_mode = TeamRunMode::Full;
    wf.current_task_utf8 =
        "Operational coordination task. Do not inspect the repo. Use exact launch commands and preserve the worker-to-command mapping.";
    wf.target_project_path = "C:/repo/team";
    wf.plan_review_pending = true;
    wf.erasmus_plan =
        "WORKER_COUNT: 2\n\n"
        "Worker 1:\n"
        "- Owned output: worker_1_output.txt\n"
        "- Dependencies: none\n"
        "- Command: python timed_writer.py --worker-id 1 --output worker_1_output.txt --iterations 3 --interval-seconds 3\n" +
        contextContractFor(1, "worker_1_output.txt and timed_writer.py command") + "\n"
        "Worker 2:\n"
        "- Owned output: worker_2_output.txt\n"
        "- Dependencies: none\n"
        "- Command: python timed_writer.py --worker-id 2 --output worker_2_output.txt --iterations 3 --interval-seconds 3\n" +
        contextContractFor(2, "worker_2_output.txt and timed_writer.py command");
    wf.tree_agents = {
        makeAgent("erasmus", "Erasmus", "leader", "planning", {
            makeAgent("worker-1", "Worker 1", "worker", "waiting"),
            makeAgent("worker-2", "Worker 2", "worker", "waiting"),
        }),
        makeAgent("fenrus", "Fenrus", "leader", "reviewing"),
    };

    MockWorkflowDelegate delegate;
    TeamWorkflowController controller(wf);
    controller.setDelegate(&delegate);

    controller.handleCompletedPrompt(
        "fenrus",
        "fenrus-review-2",
        "DECISION: REVISE");

    EXPECT_EQ(wf.phase, Phase::Execution);
    EXPECT_TRUE(wf.workers_launched);
    EXPECT_FALSE(wf.plan_review_pending);
    ASSERT_EQ(delegate.dispatches.size(), 2u);
    EXPECT_EQ(delegate.dispatches[0].agent_id, "worker-1");
    EXPECT_EQ(delegate.dispatches[1].agent_id, "worker-2");

    bool saw_non_actionable_notice = false;
    for (const auto& [role, text] : delegate.chat_lines) {
        (void)role;
        if (text.find("without an actionable reason") != std::string::npos) {
            saw_non_actionable_notice = true;
            break;
        }
    }
    EXPECT_TRUE(saw_non_actionable_notice);
}

// Removed FullPlanReviewBeyondLimitDoesNotDuplicateQueuedRevisionPrompt:
// after F5 auto-accept the controller does not queue an Erasmus revision
// when at-or-beyond kMaxReviewRounds, so the duplicate-prevention premise
// of the prior test no longer applies.

TEST(TeamWorkflowControllerTest,
     EnsurePhaseCriticalTurnActiveRecoversRejectedPlanBeyondReviewLimitInPlanning) {
    TeamWorkflowState wf;
    wf.phase = Phase::Planning;
    wf.run_mode = TeamRunMode::Full;
    wf.current_task_utf8 = "Check plan review revision-limit handling.";
    wf.target_project_path = "C:/repo/team";
    wf.review_round = team_app::kMaxReviewRounds;
    wf.workers_launched = false;
    wf.erasmus_plan =
        "WORKER_COUNT: 3\n\n"
        "Worker 1\n"
        "- Inspect the current boundary.\n" +
        contextContractFor(1, "src/team_app planning boundary") + "\n"
        "Worker 2\n"
        "- Implement the first safe change.\n" +
        contextContractFor(2, "src/team_app implementation lane") + "\n"
        "Worker 3\n"
        "- Verify integration risk.\n" +
        contextContractFor(3, "tests/unit/team_workflow_controller_test.cpp");
    wf.fenrus_history = "The plan still misses a blocking detail.\nDECISION: REVISE";
    wf.tree_agents = {
        makeAgent("erasmus", "Erasmus", "leader", "planning", {
            makeAgent("worker-1", "Worker 1", "worker", "waiting"),
            makeAgent("worker-2", "Worker 2", "worker", "waiting"),
            makeAgent("worker-3", "Worker 3", "worker", "waiting"),
        }),
        makeAgent("fenrus", "Fenrus", "leader", "waiting"),
    };

    MockWorkflowDelegate delegate;
    TeamWorkflowController controller(wf);
    controller.setDelegate(&delegate);

    EXPECT_TRUE(controller.ensurePhaseCriticalTurnActive());
    EXPECT_EQ(wf.phase, Phase::Planning);
    EXPECT_FALSE(wf.workers_launched);
    ASSERT_FALSE(delegate.dispatches.empty());
    EXPECT_EQ(delegate.dispatches.back().agent_id, "erasmus");
    EXPECT_TRUE(team_app::startsWith(delegate.dispatches.back().tag, "erasmus-adjust-"));
    ASSERT_EQ(delegate.chat_lines.size(), 1u);
    EXPECT_EQ(delegate.chat_lines.back().first, ChatLineRole::Error);
    EXPECT_NE(delegate.chat_lines.back().second.find("keeping the run in planning"),
              std::string::npos);
    ASSERT_EQ(delegate.state_audit_reports.size(), 2u);
    EXPECT_EQ(delegate.state_audit_reports[0].first, "Recovered Plan Revision Beyond Review Limit");
    EXPECT_EQ(delegate.state_audit_reports[1].first, "Recovered Missing Plan Revision Turn");
}

TEST(TeamWorkflowControllerTest,
     EnsurePhaseCriticalTurnActiveRecoversRejectedPlanFromPrematureExecution) {
    TeamWorkflowState wf;
    wf.phase = Phase::Execution;
    wf.run_mode = TeamRunMode::Simple;
    wf.current_task_utf8 = "Continue the task.";
    wf.workers_launched = false;
    wf.erasmus_plan = "1. Tighten scope.\n2. Verify behavior.";
    wf.fenrus_history = "\nThe plan is still too broad.\nDECISION: REVISE";
    wf.tree_agents = {
        makeAgent("erasmus", "Erasmus", "leader", "working"),
        makeAgent("fenrus", "Fenrus", "leader", "waiting"),
    };

    MockWorkflowDelegate delegate;
    TeamWorkflowController controller(wf);
    controller.setDelegate(&delegate);

    EXPECT_TRUE(controller.ensurePhaseCriticalTurnActive());
    EXPECT_EQ(wf.phase, Phase::Planning);
    EXPECT_FALSE(wf.workers_launched);
    ASSERT_FALSE(delegate.dispatches.empty());
    EXPECT_EQ(delegate.dispatches.back().agent_id, "erasmus");
    EXPECT_TRUE(team_app::startsWith(delegate.dispatches.back().tag, "erasmus-adjust-"));
    ASSERT_NE(team_app::findTreeAgent(wf.tree_agents, "erasmus"), nullptr);
    ASSERT_NE(team_app::findTreeAgent(wf.tree_agents, "fenrus"), nullptr);
    EXPECT_EQ(team_app::findTreeAgent(wf.tree_agents, "erasmus")->status, "planning");
    EXPECT_EQ(team_app::findTreeAgent(wf.tree_agents, "fenrus")->status, "waiting");
}

TEST(TeamWorkflowControllerTest,
     EnsurePhaseCriticalTurnActiveDoesNotRedispatchValidationWhenReviewerStillHasUnprocessedTurn) {
    TeamWorkflowState wf;
    wf.phase = Phase::Validation;
    wf.run_mode = TeamRunMode::Simple;
    wf.current_task_utf8 = "Finish the review pass.";
    wf.simple_execution_agent = "erasmus";
    wf.simple_supervisor_agent = "fenrus";
    wf.synthesis_agent_id = "erasmus";
    wf.validation_agent_id = "fenrus";
    wf.synthesis_result = "Executor result awaiting validation.";
    wf.tree_agents = {
        makeAgent("erasmus", "Erasmus", "leader", "awaiting_review"),
        makeAgent("fenrus", "Fenrus", "leader", "reviewing"),
    };

    MockWorkflowDelegate delegate;
    TeamWorkflowController controller(wf);
    controller.setDelegate(&delegate);

    EXPECT_TRUE(controller.ensurePhaseCriticalTurnActive());
    ASSERT_EQ(delegate.dispatches.size(), 1u);
    EXPECT_EQ(delegate.dispatches.back().agent_id, "fenrus");
    EXPECT_TRUE(team_app::startsWith(delegate.dispatches.back().tag, "fenrus-validation"));

    delegate.active_turn_by_agent["fenrus"] = true;
    EXPECT_FALSE(controller.ensurePhaseCriticalTurnActive());
    EXPECT_EQ(delegate.dispatches.size(), 1u);
}

TEST(TeamWorkflowControllerTest, RecoverStalledAgentsSoftNudgesCodexExecTurnBeforeWatchdogAbort) {
    TeamWorkflowState wf;
    wf.phase = Phase::Execution;
    wf.target_project_path = "C:/repo/team";
    wf.tree_agents = {
        makeAgent("worker-1", "Worker 1", "worker", "working"),
    };

    MockWorkflowDelegate delegate;
    delegate.process_snapshot_by_agent["worker-1"] = {
        .exists = true,
        .uses_exec_transport = true,
        .awaiting_response = true,
        .waiting_for_server_reply = false,
        .has_finished_run = false,
        .completion_handled = true,
        .backend_is_legacy_pipe = false,
        .is_done = false,
        .server_wait_ms = 0,
        .idle_ms = 70000,
        .run_ms = 70000,
        .active_task_tag = "worker-1-task-1",
        .meaningful_output_size = 128,
    };

    TeamWorkflowController controller(wf);
    controller.setDelegate(&delegate);

    controller.recoverStalledAgents();

    ASSERT_EQ(delegate.nudges.size(), 1u);
    EXPECT_EQ(delegate.nudges[0].agent_id, "worker-1");
    EXPECT_EQ(delegate.nudges[0].prompt, "go on");
    EXPECT_TRUE(team_app::startsWith(delegate.nudges[0].tag, "worker-1-soft-nudge-"));
    EXPECT_TRUE(delegate.aborted_agents.empty());
    EXPECT_EQ(wf.agent_soft_nudge_count["worker-1"], 1);
}

TEST(TeamWorkflowControllerTest, RecoverStalledAgentsFallsBackToWatchdogAfterSoftNudgeWithoutProgress) {
    TeamWorkflowState wf;
    wf.phase = Phase::Execution;
    wf.target_project_path = "C:/repo/team";
    wf.tree_agents = {
        makeAgent("worker-1", "Worker 1", "worker", "working"),
    };

    MockWorkflowDelegate delegate;
    delegate.process_snapshot_by_agent["worker-1"] = {
        .exists = true,
        .uses_exec_transport = true,
        .awaiting_response = true,
        .waiting_for_server_reply = false,
        .has_finished_run = false,
        .completion_handled = true,
        .backend_is_legacy_pipe = false,
        .is_done = false,
        .server_wait_ms = 0,
        .idle_ms = 70000,
        .run_ms = 70000,
        .active_task_tag = "worker-1-task-1",
        .meaningful_output_size = 128,
    };

    TeamWorkflowController controller(wf);
    controller.setDelegate(&delegate);

    controller.recoverStalledAgents();
    delegate.now_tick += 40000;
    delegate.process_snapshot_by_agent["worker-1"].idle_ms = 130000;
    delegate.process_snapshot_by_agent["worker-1"].run_ms = 500000;
    controller.recoverStalledAgents();

    ASSERT_EQ(delegate.nudges.size(), 1u);
    ASSERT_EQ(delegate.aborted_agents.size(), 1u);
    EXPECT_EQ(delegate.aborted_agents[0].first, "worker-1");
    EXPECT_EQ(wf.agent_stall_recovery_count["worker-1"], 1);
}

TEST(TeamWorkflowControllerTest, RecoverStalledAgentsRetriesHighCpuPlanningGateTurn) {
    TeamWorkflowState wf;
    wf.phase = Phase::Planning;
    wf.target_project_path = "C:/repo/team";
    wf.tree_agents = {
        makeAgent("erasmus", "Erasmus", "leader", "waiting"),
        makeAgent("fenrus", "Fenrus", "leader", "reviewing"),
    };

    MockWorkflowDelegate delegate;
    delegate.process_snapshot_by_agent["fenrus"] = {
        .exists = true,
        .uses_exec_transport = true,
        .awaiting_response = true,
        .waiting_for_server_reply = false,
        .has_finished_run = false,
        .completion_handled = true,
        .backend_is_legacy_pipe = false,
        .is_done = false,
        .server_wait_ms = 0,
        .idle_ms = 130000,
        .run_ms = 500000,
        .active_task_tag = "fenrus-review-2",
        .meaningful_output_size = 128,
    };
    delegate.cpu_by_agent["fenrus"] = 80.0;
    wf.agent_soft_nudge_count["fenrus"] = 1;

    TeamWorkflowController controller(wf);
    controller.setDelegate(&delegate);

    controller.recoverStalledAgents();

    ASSERT_EQ(delegate.aborted_agents.size(), 1u);
    EXPECT_EQ(delegate.aborted_agents.front().first, "fenrus");
    EXPECT_NE(delegate.aborted_agents.front().second.find("no output for 130s"),
              std::string::npos);
}

TEST(TeamWorkflowControllerTest, RecoverStalledAgentsRetriesHighCpuSynthesisGateTurn) {
    TeamWorkflowState wf;
    wf.phase = Phase::Synthesis;
    wf.target_project_path = "C:/repo/team";
    wf.synthesis_agent_id = "erasmus";
    wf.tree_agents = {
        makeAgent("erasmus", "Erasmus", "leader", "synthesizing"),
        makeAgent("fenrus", "Fenrus", "leader", "supervising"),
    };

    MockWorkflowDelegate delegate;
    delegate.process_snapshot_by_agent["erasmus"] = {
        .exists = true,
        .uses_exec_transport = true,
        .awaiting_response = true,
        .waiting_for_server_reply = false,
        .has_finished_run = false,
        .completion_handled = true,
        .backend_is_legacy_pipe = false,
        .is_done = false,
        .server_wait_ms = 0,
        .idle_ms = 130000,
        .run_ms = 500000,
        .active_task_tag = "erasmus-synthesis",
        .meaningful_output_size = 128,
    };
    delegate.cpu_by_agent["erasmus"] = 80.0;
    wf.agent_soft_nudge_count["erasmus"] = 1;

    TeamWorkflowController controller(wf);
    controller.setDelegate(&delegate);

    controller.recoverStalledAgents();

    ASSERT_EQ(delegate.aborted_agents.size(), 1u);
    EXPECT_EQ(delegate.aborted_agents.front().first, "erasmus");
    EXPECT_NE(delegate.aborted_agents.front().second.find("no output for 130s"),
              std::string::npos);
}

TEST(TeamWorkflowControllerTest, RecoverStalledAgentsSoftNudgesManagedPlanModeWithoutAwaitingResponse) {
    TeamWorkflowState wf;
    wf.phase = Phase::Execution;
    wf.target_project_path = "C:/repo/team";
    wf.tree_agents = {
        makeAgent("worker-1", "Worker 1", "worker", "working"),
    };

    MockWorkflowDelegate delegate;
    delegate.process_snapshot_by_agent["worker-1"] = {
        .exists = true,
        .uses_exec_transport = true,
        .awaiting_response = false,
        .waiting_for_server_reply = false,
        .has_finished_run = false,
        .completion_handled = true,
        .backend_is_legacy_pipe = false,
        .is_done = false,
        .server_wait_ms = 0,
        .idle_ms = 70000,
        .run_ms = 70000,
        .active_task_tag = "worker-1-task-1",
        .meaningful_output_size = 128,
    };
    delegate.managed_snapshot_by_agent["worker-1"] = {
        .present = true,
        .managed_session_id = "managed-1",
        .provider = "codex",
        .semantic_state = "plan_mode",
        .state = "running",
    };

    TeamWorkflowController controller(wf);
    controller.setDelegate(&delegate);

    controller.recoverStalledAgents();

    ASSERT_EQ(delegate.nudges.size(), 1u);
    EXPECT_EQ(delegate.nudges[0].agent_id, "worker-1");
    EXPECT_EQ(delegate.nudges[0].prompt, "go on");
    EXPECT_TRUE(delegate.aborted_agents.empty());
}

TEST(TeamWorkflowControllerTest, RecoverStalledAgentsDoesNotAbortManagedPromptBlockedSession) {
    TeamWorkflowState wf;
    wf.phase = Phase::Execution;
    wf.target_project_path = "C:/repo/team";
    wf.tree_agents = {
        makeAgent("worker-1", "Worker 1", "worker", "working"),
    };

    MockWorkflowDelegate delegate;
    delegate.process_snapshot_by_agent["worker-1"] = {
        .exists = true,
        .uses_exec_transport = true,
        .awaiting_response = false,
        .waiting_for_server_reply = false,
        .has_finished_run = false,
        .completion_handled = true,
        .backend_is_legacy_pipe = false,
        .is_done = false,
        .server_wait_ms = 0,
        .idle_ms = 200000,
        .run_ms = 500000,
        .active_task_tag = "worker-1-task-1",
        .meaningful_output_size = 128,
    };
    delegate.managed_snapshot_by_agent["worker-1"] = {
        .present = true,
        .managed_session_id = "managed-1",
        .provider = "codex",
        .semantic_state = "permissions_prompt",
        .state = "running",
    };

    TeamWorkflowController controller(wf);
    controller.setDelegate(&delegate);

    controller.recoverStalledAgents();

    EXPECT_TRUE(delegate.nudges.empty());
    EXPECT_TRUE(delegate.aborted_agents.empty());
}

TEST(TeamWorkflowControllerTest, RecoverStalledAgentsRequestsTrustOncePerManagedTrustPromptEpisode) {
    TeamWorkflowState wf;
    wf.phase = Phase::Execution;
    wf.target_project_path = "C:/repo/team";
    wf.tree_agents = {
        makeAgent("worker-1", "Worker 1", "worker", "working"),
    };

    MockWorkflowDelegate delegate;
    delegate.process_snapshot_by_agent["worker-1"] = {
        .exists = true,
        .uses_exec_transport = true,
        .awaiting_response = false,
        .waiting_for_server_reply = false,
        .has_finished_run = false,
        .completion_handled = true,
        .backend_is_legacy_pipe = false,
        .is_done = false,
        .server_wait_ms = 0,
        .idle_ms = 200000,
        .run_ms = 500000,
        .active_task_tag = "worker-1-task-1",
        .meaningful_output_size = 128,
    };
    delegate.managed_snapshot_by_agent["worker-1"] = {
        .present = true,
        .managed_session_id = "managed-1",
        .provider = "codex",
        .semantic_state = "trust_prompt",
        .state = "running",
    };

    TeamWorkflowController controller(wf);
    controller.setDelegate(&delegate);

    controller.recoverStalledAgents();
    controller.recoverStalledAgents();

    ASSERT_EQ(delegate.trust_requests.size(), 1u);
    EXPECT_EQ(delegate.trust_requests.front(), "C:/repo/team");
    EXPECT_TRUE(delegate.aborted_agents.empty());
}

TEST(TeamWorkflowControllerTest, RecoverStalledAgentsClearsTrustMarkerAfterPromptStateChanges) {
    TeamWorkflowState wf;
    wf.phase = Phase::Execution;
    wf.target_project_path = "C:/repo/team";
    wf.tree_agents = {
        makeAgent("worker-1", "Worker 1", "worker", "working"),
    };

    MockWorkflowDelegate delegate;
    delegate.process_snapshot_by_agent["worker-1"] = {
        .exists = true,
        .uses_exec_transport = true,
        .awaiting_response = false,
        .waiting_for_server_reply = false,
        .has_finished_run = false,
        .completion_handled = true,
        .backend_is_legacy_pipe = false,
        .is_done = false,
        .server_wait_ms = 0,
        .idle_ms = 200000,
        .run_ms = 500000,
        .active_task_tag = "worker-1-task-1",
        .meaningful_output_size = 128,
    };
    delegate.managed_snapshot_by_agent["worker-1"] = {
        .present = true,
        .managed_session_id = "managed-1",
        .provider = "codex",
        .semantic_state = "trust_prompt",
        .state = "running",
    };

    TeamWorkflowController controller(wf);
    controller.setDelegate(&delegate);

    controller.recoverStalledAgents();
    delegate.managed_snapshot_by_agent["worker-1"].semantic_state = "permissions_prompt";
    controller.recoverStalledAgents();
    delegate.managed_snapshot_by_agent["worker-1"] = {
        .present = true,
        .managed_session_id = "managed-2",
        .provider = "codex",
        .semantic_state = "trust_prompt",
        .state = "running",
    };
    controller.recoverStalledAgents();

    ASSERT_EQ(delegate.trust_requests.size(), 2u);
    EXPECT_EQ(delegate.trust_requests[0], "C:/repo/team");
    EXPECT_EQ(delegate.trust_requests[1], "C:/repo/team");
}

} // namespace
