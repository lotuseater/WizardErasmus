#include <gtest/gtest.h>

#ifdef _WIN32

#define private public
#include "team_app/agent_process.h"
#undef private

TEST(TeamAppAgentProcessTest, FinalizeFinishedExecRunWithoutQueuedWorkMarksDone) {
    AgentProcess process;
    process.status = AgentStatus::Running;
    process.codexExecTransport_ = true;
    process.runFinished_ = true;

    EXPECT_FALSE(process.finalizeFinishedRun());
    EXPECT_EQ(process.status, AgentStatus::Done);
    EXPECT_TRUE(process.isDone());
    EXPECT_FALSE(process.hasFinishedRun());
}

TEST(TeamAppAgentProcessTest, RestoreStateRequeuesCurrentRunTaskForResume) {
    AgentProcess process;
    process.codexExecTransport_ = true;

    nlohmann::json state = {
        {"id", "worker-2"},
        {"role", "worker"},
        {"status", "running"},
        {"current_run_task",
         {
             {"prompt", "continue this task"},
             {"tag", "worker-2-task-5"},
             {"resume_context", true},
         }},
    };

    ASSERT_TRUE(process.restoreState(state));
    ASSERT_FALSE(process.currentRunTask_.has_value());
    ASSERT_EQ(process.queuedTasks_.size(), 1u);
    EXPECT_EQ(process.queuedTasks_.front().tag, "worker-2-task-5");
    EXPECT_EQ(process.queuedTasks_.front().prompt, "continue this task");
}

#else

TEST(TeamAppAgentProcessTest, SkippedOnNonWindows) {
    GTEST_SKIP() << "Windows-only agent process coverage";
}

#endif
