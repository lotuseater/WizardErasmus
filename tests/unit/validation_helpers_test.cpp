#include <gtest/gtest.h>

#include "team_app/app_window_followup_internal.h"

namespace {

TEST(ValidationHelpersTest, ParseValidationFollowUpTaskExtractsRestoreStatusDirective) {
    const std::string validation =
        "Validation approved the delivery.\n"
        "FOLLOW_UP: status after restore";

    EXPECT_EQ(parseValidationFollowUpTask(validation), "status after restore");
}

TEST(ValidationHelpersTest, ParseValidationFollowUpTaskAcceptsPipeDelimitedDirective) {
    const std::string validation =
        "VERDICT: PASS\n"
        "FOLLOW_UP | status after restore";

    EXPECT_EQ(parseValidationFollowUpTask(validation), "status after restore");
}

TEST(ValidationHelpersTest, ParseValidationFollowUpTaskTreatsNoneDirectiveAsEmpty) {
    const std::string validation =
        "Validation approved the delivery.\n"
        "FOLLOW_UP: NONE";

    EXPECT_TRUE(parseValidationFollowUpTask(validation).empty());
}

TEST(ValidationHelpersTest, EnsureValidationFollowUpIndicatorAppendsRestoreStatusWhenMissing) {
    const std::string normalized = ensureValidationFollowUpIndicator(
        "Validation approved the delivery.",
        "status after restore");

    EXPECT_EQ(normalized,
              "Validation approved the delivery.\n"
              "FOLLOW_UP: status after restore");
}

TEST(ValidationHelpersTest, EnsureValidationFollowUpIndicatorPreservesExistingDirective) {
    const std::string validation =
        "Validation approved the delivery.\n"
        "FOLLOW_UP: status after restore";

    EXPECT_EQ(ensureValidationFollowUpIndicator(validation, "different task"), validation);
}

TEST(ValidationHelpersTest, EnsureValidationFollowUpIndicatorNormalizesMissingTaskToNone) {
    const std::string normalized =
        ensureValidationFollowUpIndicator("Validation approved the delivery.", "");

    EXPECT_EQ(normalized,
              "Validation approved the delivery.\n"
              "FOLLOW_UP: NONE");
}

} // namespace
