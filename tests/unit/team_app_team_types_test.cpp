#include <gtest/gtest.h>

#include "team_app/team_types.h"

namespace {

TEST(TeamAppTeamTypesTest, IsAnyWorkerIdMatchesWorkerPrefixes) {
    EXPECT_TRUE(team_app::isAnyWorkerId("worker-1"));
    EXPECT_TRUE(team_app::isAnyWorkerId("worker-2"));
    EXPECT_TRUE(team_app::isAnyWorkerId("worker-3"));
    EXPECT_TRUE(team_app::isAnyWorkerId("worker-1-subworker-1"));
    EXPECT_TRUE(team_app::isAnyWorkerId("worker-3-subworker-99"));
    EXPECT_TRUE(team_app::isAnyWorkerId("worker-abc"));
    EXPECT_TRUE(team_app::isAnyWorkerId("worker-"));
}

TEST(TeamAppTeamTypesTest, IsAnyWorkerIdRejectsNonWorkerIds) {
    EXPECT_FALSE(team_app::isAnyWorkerId("erasmus"));
    EXPECT_FALSE(team_app::isAnyWorkerId("fenrus"));
    EXPECT_FALSE(team_app::isAnyWorkerId("subworker-1"));
    EXPECT_FALSE(team_app::isAnyWorkerId("team-worker-1"));
    EXPECT_FALSE(team_app::isAnyWorkerId(""));
}

TEST(TeamAppTeamTypesTest, ParseFollowUpDecisionParsesCompletedSessionStartDirective) {
    const auto parsed = team_app::parseFollowUpDecision(
        "REPLY | I noted the completed delivery and will start a concrete follow-up now.\n"
        "FOLLOW_UP | START | status after restore");

    ASSERT_TRUE(parsed.has_value());
    EXPECT_EQ(parsed->reply,
              "I noted the completed delivery and will start a concrete follow-up now.");
    EXPECT_EQ(parsed->mode, team_app::FollowUpActionMode::Start);
    EXPECT_EQ(parsed->detail, "status after restore");
}

TEST(TeamAppTeamTypesTest, ParseFollowUpDecisionParsesDeferredFollowUpDirective) {
    const auto parsed = team_app::parseFollowUpDecision(
        "REPLY | I noted the follow-up and will carry it after the current plan completes.\n"
        "FOLLOW_UP | DEFER | status after restore");

    ASSERT_TRUE(parsed.has_value());
    EXPECT_EQ(parsed->reply,
              "I noted the follow-up and will carry it after the current plan completes.");
    EXPECT_EQ(parsed->mode, team_app::FollowUpActionMode::Defer);
    EXPECT_EQ(parsed->detail, "status after restore");
}

TEST(TeamAppTeamTypesTest, ParseFollowUpDecisionAcceptsColonDelimitedBeginDirective) {
    const auto parsed = team_app::parseFollowUpDecision(
        "REPLY: Resume the restored work.\n"
        "FOLLOW_UP: begin | status after restore");

    ASSERT_TRUE(parsed.has_value());
    EXPECT_EQ(parsed->reply, "Resume the restored work.");
    EXPECT_EQ(parsed->mode, team_app::FollowUpActionMode::Start);
    EXPECT_EQ(parsed->detail, "status after restore");
}

TEST(TeamAppTeamTypesTest, ParseFollowUpDecisionReturnsNulloptWhenNoReplyOrActionExists) {
    EXPECT_FALSE(team_app::parseFollowUpDecision("Plain output without directives").has_value());
}

} // namespace
