#include <gtest/gtest.h>

#include "team_workflow_controller_test_support.h"

namespace {

using namespace team_workflow_controller_test_support;

TEST(TeamWorkflowControllerResumeTest, RestoreMissingPendingResumeStateRecoversExecAndLegacyTurns) {
    TeamWorkflowState wf;
    wf.tree_agents = {
        makeAgent("worker-1", "Worker 1", "worker", "working"),
        makeAgent("fenrus", "Fenrus", "leader", "reviewing"),
    };
    wf.legacy_prompt_tags["fenrus-proc"] = "fenrus-review-5";
    wf.legacy_prompt_agents["fenrus-proc"] = "fenrus";
    wf.legacy_prompt_bodies["fenrus-proc"] = "Resume the plan review.";

    MockWorkflowDelegate delegate;
    delegate.now_tick = 7000;
    delegate.active_exec_agents = {"worker-1"};
    delegate.failed_run_by_agent["worker-1"] = WorkflowDelegate::AgentFailedRunSnapshot{
        .present = true,
        .prompt = "Retry the review turn.",
        .tag = "worker-1-review-by-erasmus-9",
        .detail = "error: unexpected argument\nUsage: codex exec",
        .likely_transient = false,
    };
    delegate.legacy_recovery_pairs.insert("fenrus-proc|fenrus");

    TeamWorkflowController controller(wf);
    controller.setDelegate(&delegate);

    const bool recovered = controller.restoreMissingPendingResumeState();

    EXPECT_TRUE(recovered);
    ASSERT_EQ(wf.pending_agent_resumes.size(), 2u);
    EXPECT_TRUE(wf.pending_agent_resumes.at("worker-1").automatic_retry);
    EXPECT_FALSE(wf.pending_agent_resumes.at("fenrus").automatic_retry);
    EXPECT_EQ(wf.pending_agent_resumes.at("worker-1").next_retry_tick,
              7000u + team_app::automaticResumeRetryDelayMs(0));
    EXPECT_EQ(team_app::findTreeAgent(wf.tree_agents, "worker-1")->status, "paused");
    EXPECT_EQ(team_app::findTreeAgent(wf.tree_agents, "fenrus")->status, "paused");
    ASSERT_EQ(delegate.cleared_failed_runs.size(), 1u);
    EXPECT_EQ(delegate.cleared_failed_runs.front(), "worker-1");
    EXPECT_EQ(delegate.state_audit_reports.size(), 2u);
}

TEST(TeamWorkflowControllerResumeTest, RestoreMissingPendingResumeStateAutoRetriesRecoverableCliCrash) {
    TeamWorkflowState wf;
    wf.tree_agents = {
        makeAgent("worker-3", "Worker 3", "worker", "working"),
    };

    MockWorkflowDelegate delegate;
    delegate.now_tick = 9000;
    delegate.active_exec_agents = {"worker-3"};
    delegate.failed_run_by_agent["worker-3"] = WorkflowDelegate::AgentFailedRunSnapshot{
        .present = true,
        .prompt = "Continue the sub-plan.",
        .tag = "worker-3-plan-7",
        .detail = "FATAL ERROR: Zone Allocation failed - process out of memory\n----- Native stack trace -----",
        .likely_transient = false,
    };

    TeamWorkflowController controller(wf);
    controller.setDelegate(&delegate);

    const bool recovered = controller.restoreMissingPendingResumeState();

    EXPECT_TRUE(recovered);
    ASSERT_TRUE(wf.pending_agent_resumes.contains("worker-3"));
    EXPECT_TRUE(wf.pending_agent_resumes.at("worker-3").automatic_retry);
    EXPECT_EQ(wf.pending_agent_resumes.at("worker-3").next_retry_tick,
              9000u + team_app::automaticResumeRetryDelayMs(0));
    EXPECT_EQ(team_app::findTreeAgent(wf.tree_agents, "worker-3")->status, "paused");
}

TEST(TeamWorkflowControllerResumeTest, RestoreMissingPendingResumeStateAutoRetriesNonCapacityExecFailure) {
    TeamWorkflowState wf;
    wf.tree_agents = {
        makeAgent("worker-2", "Worker 2", "worker", "working"),
    };

    MockWorkflowDelegate delegate;
    delegate.now_tick = 9050;
    delegate.active_exec_agents = {"worker-2"};
    delegate.failed_run_by_agent["worker-2"] = WorkflowDelegate::AgentFailedRunSnapshot{
        .present = true,
        .prompt = "Continue the interrupted implementation.",
        .tag = "worker-2-plan-3",
        .detail = "Codex returned no final response.",
        .likely_transient = false,
    };

    TeamWorkflowController controller(wf);
    controller.setDelegate(&delegate);

    const bool recovered = controller.restoreMissingPendingResumeState();

    EXPECT_TRUE(recovered);
    ASSERT_TRUE(wf.pending_agent_resumes.contains("worker-2"));
    EXPECT_TRUE(wf.pending_agent_resumes.at("worker-2").automatic_retry);
    EXPECT_EQ(wf.pending_agent_resumes.at("worker-2").next_retry_tick,
              9050u + team_app::automaticResumeRetryDelayMs(0));
    EXPECT_EQ(team_app::findTreeAgent(wf.tree_agents, "worker-2")->status, "paused");
}

TEST(TeamWorkflowControllerResumeTest, RestoreMissingPendingResumeStateDoesNotAutoRetryCapacityPause) {
    TeamWorkflowState wf;
    wf.tree_agents = {
        makeAgent("erasmus", "Erasmus", "leader", "working"),
    };

    MockWorkflowDelegate delegate;
    delegate.now_tick = 9100;
    delegate.active_exec_agents = {"erasmus"};
    delegate.failed_run_by_agent["erasmus"] = WorkflowDelegate::AgentFailedRunSnapshot{
        .present = true,
        .prompt = "Continue the restored task.",
        .tag = "manual-followup-erasmus-restored",
        .detail = "You've hit your limit · switch launchers to continue.",
        .likely_transient = true,
    };

    TeamWorkflowController controller(wf);
    controller.setDelegate(&delegate);

    const bool recovered = controller.restoreMissingPendingResumeState();

    EXPECT_TRUE(recovered);
    ASSERT_TRUE(wf.pending_agent_resumes.contains("erasmus"));
    EXPECT_FALSE(wf.pending_agent_resumes.at("erasmus").automatic_retry);
    EXPECT_EQ(wf.pending_agent_resumes.at("erasmus").next_retry_tick, 0u);
    EXPECT_EQ(team_app::findTreeAgent(wf.tree_agents, "erasmus")->status, "paused");
}

TEST(TeamWorkflowControllerResumeTest, RestoreMissingPendingResumeStateWaitsForNetworkOnRecoverableExecBug) {
    TeamWorkflowState wf;
    wf.network_available = false;
    wf.tree_agents = {
        makeAgent("worker-1", "Worker 1", "worker", "working"),
    };

    MockWorkflowDelegate delegate;
    delegate.now_tick = 9100;
    delegate.active_exec_agents = {"worker-1"};
    delegate.failed_run_by_agent["worker-1"] = WorkflowDelegate::AgentFailedRunSnapshot{
        .present = true,
        .prompt = "Retry the interrupted follow-up.",
        .tag = "worker-1-review-by-erasmus-11",
        .detail = "error: unexpected argument\nUsage: codex exec",
        .likely_transient = false,
    };

    TeamWorkflowController controller(wf);
    controller.setDelegate(&delegate);

    const bool recovered = controller.restoreMissingPendingResumeState();

    EXPECT_TRUE(recovered);
    ASSERT_TRUE(wf.pending_agent_resumes.contains("worker-1"));
    const PendingResume& pending = wf.pending_agent_resumes.at("worker-1");
    EXPECT_TRUE(pending.automatic_retry);
    EXPECT_TRUE(pending.wait_for_network);
    EXPECT_EQ(pending.queued_tick, 9100u);
    EXPECT_EQ(pending.next_retry_tick, 0u);
    EXPECT_EQ(team_app::findTreeAgent(wf.tree_agents, "worker-1")->status, "paused");
    ASSERT_EQ(delegate.cleared_failed_runs.size(), 1u);
    EXPECT_EQ(delegate.cleared_failed_runs.front(), "worker-1");
    ASSERT_EQ(delegate.state_audit_reports.size(), 1u);
    EXPECT_NE(delegate.state_audit_reports.front().second.find("worker-1-review-by-erasmus-11"),
              std::string::npos);
}

TEST(TeamWorkflowControllerResumeTest, RestoreMissingPendingResumeStateSkipsQueueAndClearsFailedRunAtReviewLimit) {
    TeamWorkflowState wf;
    wf.tree_agents = {
        makeAgent("worker-1", "Worker 1", "worker", "working"),
    };
    wf.completion_review_states["worker-1"] = CompletionReviewState{
        .primary_reviewer = "erasmus",
        .review_round = team_app::kMaxReviewRounds,
        .primary_review_complete = true,
        .primary_wants_revision = true,
    };

    MockWorkflowDelegate delegate;
    delegate.active_exec_agents = {"worker-1"};
    delegate.failed_run_by_agent["worker-1"] = WorkflowDelegate::AgentFailedRunSnapshot{
        .present = true,
        .prompt = "Retry the completion review.",
        .tag = "worker-1-review-by-erasmus-12",
        .detail = "runtime aborted",
        .likely_transient = true,
    };

    TeamWorkflowController controller(wf);
    controller.setDelegate(&delegate);

    const bool recovered = controller.restoreMissingPendingResumeState();

    EXPECT_FALSE(recovered);
    EXPECT_FALSE(wf.pending_agent_resumes.contains("worker-1"));
    EXPECT_EQ(team_app::findTreeAgent(wf.tree_agents, "worker-1")->status, "working");
    ASSERT_EQ(delegate.cleared_failed_runs.size(), 1u);
    EXPECT_EQ(delegate.cleared_failed_runs.front(), "worker-1");
    EXPECT_TRUE(delegate.state_audit_reports.empty());
}

TEST(TeamWorkflowControllerResumeTest, RestoreMissingPendingResumeStateSkipsLegacyRecoveryAtReviewLimit) {
    TeamWorkflowState wf;
    wf.tree_agents = {
        makeAgent("fenrus", "Fenrus", "leader", "reviewing"),
    };
    wf.legacy_prompt_tags["fenrus-proc"] = "fenrus-review-6";
    wf.legacy_prompt_agents["fenrus-proc"] = "fenrus";
    wf.legacy_prompt_bodies["fenrus-proc"] = "Resume the restored review.";
    wf.completion_review_states["fenrus"] = CompletionReviewState{
        .primary_reviewer = "erasmus",
        .review_round = team_app::kMaxReviewRounds,
        .primary_review_complete = true,
        .primary_wants_revision = true,
    };

    MockWorkflowDelegate delegate;
    delegate.legacy_recovery_pairs.insert("fenrus-proc|fenrus");

    TeamWorkflowController controller(wf);
    controller.setDelegate(&delegate);

    const bool recovered = controller.restoreMissingPendingResumeState();

    EXPECT_FALSE(recovered);
    EXPECT_FALSE(wf.pending_agent_resumes.contains("fenrus"));
    EXPECT_EQ(team_app::findTreeAgent(wf.tree_agents, "fenrus")->status, "reviewing");
    EXPECT_TRUE(delegate.cleared_failed_runs.empty());
    EXPECT_TRUE(delegate.state_audit_reports.empty());
}

TEST(TeamWorkflowControllerResumeTest, RestoreMissingPendingResumeStateSkipsLowPriorityLeaderSupervisionFailure) {
    TeamWorkflowState wf;
    wf.phase = Phase::Execution;
    wf.tree_agents = {
        makeAgent("erasmus", "Erasmus", "leader", "paused"),
        makeAgent("fenrus", "Fenrus", "leader", "supervising"),
    };

    MockWorkflowDelegate delegate;
    delegate.active_exec_agents = {"erasmus"};
    delegate.failed_run_by_agent["erasmus"] = WorkflowDelegate::AgentFailedRunSnapshot{
        .present = true,
        .prompt = "Review the worker progress and react if needed.",
        .tag = "oversight-erasmus-11",
        .detail = "state audit recovered a blocked critical turn after 182s of server wait",
        .likely_transient = true,
    };

    TeamWorkflowController controller(wf);
    controller.setDelegate(&delegate);

    const bool recovered = controller.restoreMissingPendingResumeState();

    EXPECT_FALSE(recovered);
    EXPECT_FALSE(wf.pending_agent_resumes.contains("erasmus"));
    EXPECT_EQ(team_app::findTreeAgent(wf.tree_agents, "erasmus")->status, "supervising");
    ASSERT_EQ(delegate.cleared_failed_runs.size(), 1u);
    EXPECT_EQ(delegate.cleared_failed_runs.front(), "erasmus");
    EXPECT_TRUE(delegate.state_audit_reports.empty());
}

} // namespace
