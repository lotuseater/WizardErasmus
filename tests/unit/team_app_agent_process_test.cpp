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

#else

TEST(TeamAppAgentProcessTest, SkippedOnNonWindows) {
    GTEST_SKIP() << "Windows-only agent process coverage";
}

#endif
