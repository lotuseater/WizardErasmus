#include "team_app/managed_terminal_semantics.h"

#include <gtest/gtest.h>

using nlohmann::json;

namespace team_app {
namespace {

TEST(ManagedTerminalSemanticsTest, BuildManagedTerminalByAgentIncludesDefaultEntryForMissingSidecar) {
    const json normalized =
        buildManagedTerminalByAgent(json::array(), {"erasmus", "worker-1"});

    ASSERT_TRUE(normalized.is_object());
    ASSERT_TRUE(normalized.contains("erasmus"));
    ASSERT_TRUE(normalized.contains("worker-1"));
    EXPECT_FALSE(normalized["erasmus"].value("present", true));
    EXPECT_FALSE(normalized["erasmus"].value("needs_recovery_attention", true));
    EXPECT_EQ(normalized["erasmus"].value("reason", std::string{"x"}), "");
    EXPECT_EQ(normalized["worker-1"].value("managed_session_id", std::string{"x"}), "");
}

TEST(ManagedTerminalSemanticsTest, BuildManagedTerminalByAgentCarriesSemanticStateAndAttention) {
    const json managed = json::array(
        {json{{"agent_id", "worker-1"},
              {"managed_session_id", "codex-4242"},
              {"provider", "codex"},
              {"semantic_state", "permissions_prompt"},
              {"state", "running"},
              {"last_text_source", "uia"},
              {"last_delivery_mode", "background_success"},
              {"last_no_focus_failure", "arrow_keys_ignored"}}});

    const json normalized = buildManagedTerminalByAgent(managed, {"worker-1"});

    ASSERT_TRUE(normalized.is_object());
    ASSERT_TRUE(normalized.contains("worker-1"));
    const json& entry = normalized["worker-1"];
    EXPECT_TRUE(entry.value("present", false));
    EXPECT_EQ(entry.value("managed_session_id", std::string{}), "codex-4242");
    EXPECT_EQ(entry.value("provider", std::string{}), "codex");
    EXPECT_EQ(entry.value("semantic_state", std::string{}), "permissions_prompt");
    EXPECT_EQ(entry.value("state", std::string{}), "running");
    EXPECT_EQ(entry.value("last_text_source", std::string{}), "uia");
    EXPECT_EQ(entry.value("last_delivery_mode", std::string{}), "background_success");
    EXPECT_EQ(entry.value("last_no_focus_failure", std::string{}), "arrow_keys_ignored");
    EXPECT_TRUE(entry.value("needs_recovery_attention", false));
    EXPECT_EQ(entry.value("reason", std::string{}), "waiting at Codex permissions prompt");
}

TEST(ManagedTerminalSemanticsTest, TrustPromptIsTrustRecoveryEligibleAndExposesPromptLines) {
    WorkflowDelegate::ManagedTerminalSnapshot snapshot{
        .present = true,
        .managed_session_id = "codex-777",
        .provider = "codex",
        .semantic_state = "trust_prompt",
        .state = "running",
        .last_text_source = "uia",
        .last_delivery_mode = "background_success",
    };

    EXPECT_TRUE(managedTerminalTrustRecoveryEligible(snapshot));

    const auto lines = managedTerminalPromptLines(snapshot);
    ASSERT_EQ(lines.size(), 6u);
    EXPECT_EQ(lines[0], "managed_terminal_provider: codex");
    EXPECT_EQ(lines[1], "managed_terminal_state: trust_prompt");
    EXPECT_EQ(lines[2], "managed_terminal_attention: yes");
    EXPECT_EQ(lines[3], "managed_terminal_runtime_state: running");
    EXPECT_EQ(lines[4], "managed_terminal_text_source: uia");
    EXPECT_EQ(lines[5], "managed_terminal_reason: waiting at Codex trust prompt");

    const std::string ui_hint = managedTerminalUiHint(snapshot);
    EXPECT_NE(ui_hint.find("codex trust_prompt"), std::string::npos);
    EXPECT_NE(ui_hint.find("waiting at Codex trust prompt"), std::string::npos);
}

TEST(ManagedTerminalSemanticsTest, PermissionsPromptNeedsAttentionButNotTrustRecovery) {
    WorkflowDelegate::ManagedTerminalSnapshot snapshot{
        .present = true,
        .managed_session_id = "codex-888",
        .provider = "codex",
        .semantic_state = "permissions_prompt",
        .state = "running",
    };

    EXPECT_TRUE(managedTerminalNeedsRecoveryAttention(snapshot));
    EXPECT_FALSE(managedTerminalTrustRecoveryEligible(snapshot));
}

}  // namespace
}  // namespace team_app
