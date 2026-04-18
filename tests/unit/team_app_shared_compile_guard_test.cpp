#include <gtest/gtest.h>

#ifdef _WINDOWS_
#error "windows.h leaked into the compile guard before shared team app headers."
#endif

#include "team_app/automation_controller.h"
#include "team_app/command_result.h"
#include "team_app/environment_service.h"
#include "team_app/launch_profile.h"
#include "team_app/launch_profile_utils.h"
#include "team_app/platform_utils.h"
#include "team_app/runtime_api.h"
#include "team_app/session_restore_service.h"
#include "team_app/team_shell_presentation.h"
#include "team_app/team_shell_preview.h"
#include "team_app/team_prompt_builder.h"
#include "team_app/team_types.h"
#include "team_app/team_workflow_controller.h"
#include "team_app/team_workflow_delegate.h"
#include "team_app/team_workflow_state.h"

#ifdef _WINDOWS_
#error "Shared team app headers must not include windows.h."
#endif

// The _WINDOWS_ checks above catch any shared header that leaks windows.h.
TEST(TeamAppSharedCompileGuard, SharedHeadersStayPlatformNeutral) {
    SUCCEED();
}

TEST(TeamAppSharedCompileGuard, RecoverableCliExecFailureIncludesCrashAndBootstrapShapes) {
    EXPECT_TRUE(team_app::looksLikeRecoverableCliExecFailure(
        "error: unexpected argument\nUsage: codex exec"));
    EXPECT_TRUE(team_app::looksLikeRecoverableCliExecFailure(
        "FATAL ERROR: Zone Allocation failed - process out of memory\n----- Native stack trace -----"));
    EXPECT_FALSE(team_app::looksLikeRecoverableCliExecFailure(
        "project trust was denied"));
}

TEST(TeamAppSharedCompileGuard, CapacityFailuresRequireManualOrLauncherFailoverInsteadOfRetryLoop) {
    EXPECT_TRUE(team_app::looksLikeProviderCapacityFailure(
        "You've hit your limit · switch launchers to continue."));
    EXPECT_TRUE(team_app::looksLikeLauncherSwitchRequiredFailure(
        "You've hit your limit · switch launchers to continue."));
    EXPECT_FALSE(team_app::shouldAutoRetryRecoverableCliExecFailure(
        "You've hit your limit · switch launchers to continue."));
    EXPECT_TRUE(team_app::shouldAutoRetryRecoverableCliExecFailure(
        "error: unexpected argument\nUsage: codex exec"));
}

TEST(TeamAppSharedCompileGuard, LauncherStartupAutoRetryOnlySkipsHardBlocks) {
    EXPECT_TRUE(team_app::shouldAutoRetryLauncherStartupFailure("trusted", "add_failed"));
    EXPECT_TRUE(team_app::shouldAutoRetryLauncherStartupFailure("trusted", "ready"));
    EXPECT_TRUE(team_app::shouldAutoRetryLauncherStartupFailure("prompt_required", "ready"));
    EXPECT_TRUE(team_app::shouldAutoRetryLauncherStartupFailure("trusted", "missing_codex"));
    EXPECT_TRUE(team_app::shouldAutoRetryLauncherStartupFailure(
        "trusted", "ready", "create_process_error=193 | code=ERROR_BAD_EXE_FORMAT"));
    EXPECT_TRUE(team_app::shouldAutoRetryLauncherStartupFailure("trusted", "bridge_rebuild_failed"));
    EXPECT_FALSE(team_app::shouldAutoRetryLauncherStartupFailure("denied", "ready"));
    EXPECT_FALSE(team_app::shouldAutoRetryLauncherStartupFailure(
        "trusted", "ready", "You've hit your limit · switch launchers to continue."));
}

TEST(TeamAppSharedCompileGuard, StartupBlocksDoNotBurnAutomaticResumeAttemptsUntilFixed) {
    EXPECT_FALSE(team_app::shouldConsumeAutomaticResumeAttempt("prompt_required", "ready"));
    EXPECT_FALSE(team_app::shouldConsumeAutomaticResumeAttempt("trusted", "missing_codex"));
    EXPECT_FALSE(team_app::shouldConsumeAutomaticResumeAttempt(
        "trusted", "ready", "create_process_error=2 | message=The system cannot find the file specified"));
    EXPECT_TRUE(team_app::shouldConsumeAutomaticResumeAttempt(
        "trusted", "ready", "network timeout while contacting Codex service"));
}

TEST(TeamAppSharedCompileGuard, TeamPlanParsingSupportsDynamicWorkersAndDirectExecution) {
    EXPECT_EQ(team_app::parsePlannedWorkerCount("WORKER_COUNT: 2\n\nWorker 1: Fix runtime.\nWorker 2: Add tests."), 2);
    EXPECT_EQ(team_app::parsePlannedWorkerCount("Worker 1: Fix runtime.\nWorker 2: Add tests."), 2);
    EXPECT_TRUE(team_app::workerPlanExecutesDirectly("EXECUTION_MODE: DIRECT\n- Fix the bug.\n- Run the focused test."));
    EXPECT_EQ(team_app::parsePlannedSubworkerCount("SUBWORKER_COUNT: 2\nSubworker 1: Fix runtime.\nSubworker 2: Add tests."), 2);
}

TEST(TeamAppSharedCompileGuard, ReviewDecisionParsingAcceptsExplicitVerdictsAndSynonyms) {
    EXPECT_EQ(team_app::parseReviewDecision("DECISION: APPROVE", "decision: approve", "decision: revise"),
              team_app::ReviewDecision::Approve);
    EXPECT_EQ(team_app::parseReviewDecision("VERDICT: FAIL", "decision: approve", "decision: revise"),
              team_app::ReviewDecision::Revise);
    EXPECT_EQ(team_app::parseReviewDecision("This result should be accepted.", "decision: approve", "decision: revise"),
              team_app::ReviewDecision::Approve);
}
