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

TEST(ValidationHelpersTest, ParseValidationVerdictRequiresExplicitDirective) {
    const std::string validation =
        "I reviewed the result and found it incomplete.\n"
        "This quoted fixture text is not my verdict: Validation approved the delivery.\n"
        "FOLLOW_UP: NONE";

    EXPECT_EQ(parseValidationVerdict(validation), ValidationVerdict::Unknown);
}

TEST(ValidationHelpersTest, ParseValidationVerdictAcceptsPipeDelimitedDirective) {
    const std::string validation =
        "Checks completed.\n"
        "VERDICT | PASS WITH NOTES\n"
        "FOLLOW_UP: NONE";

    EXPECT_EQ(parseValidationVerdict(validation), ValidationVerdict::PassWithNotes);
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
