#include "team_app/managed_terminal_semantics.h"

#include <gtest/gtest.h>
#include <algorithm>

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
              {"last_no_focus_failure", "arrow_keys_ignored"},
              {"pwsh_pipe", "wizard-loop-target-4242"},
              {"driver_pwsh_pipe", "wizard-loop-driver-4242"},
              {"spawn_via", "start_wizard_managed_terminal"},
              {"terminal_display_host", "windows_terminal"},
              {"pwsh_exe", "C:/Wizard/pwsh.exe"},
              {"wt_exe", "C:/Tools/wt.exe"},
              {"wt_window_target", "wizard-loops"},
              {"wt_tab_title", "Codex Loop 4242"},
              {"wt_tab_color", "#2563EB"},
              {"powershell_analysis_cache_path", "C:/Cache/codex-4242.cache"},
              {"powershell_analysis_cache_source", "default"},
              {"analysis_cache_isolated", true},
              {"terminal_live", true},
              {"terminal_writable", true},
              {"terminal_control_mode", "wizard_pwsh_pipe"},
              {"terminal_view_mode", "live_terminal"}}});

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
    EXPECT_EQ(entry.value("pwsh_pipe", std::string{}), "wizard-loop-target-4242");
    EXPECT_EQ(entry.value("driver_pwsh_pipe", std::string{}), "wizard-loop-driver-4242");
    EXPECT_EQ(entry.value("spawn_via", std::string{}), "start_wizard_managed_terminal");
    EXPECT_EQ(entry.value("terminal_display_host", std::string{}), "windows_terminal");
    EXPECT_EQ(entry.value("pwsh_exe", std::string{}), "C:/Wizard/pwsh.exe");
    EXPECT_EQ(entry.value("wt_exe", std::string{}), "C:/Tools/wt.exe");
    EXPECT_EQ(entry.value("wt_window_target", std::string{}), "wizard-loops");
    EXPECT_EQ(entry.value("wt_tab_title", std::string{}), "Codex Loop 4242");
    EXPECT_EQ(entry.value("wt_tab_color", std::string{}), "#2563EB");
    EXPECT_EQ(entry.value("powershell_analysis_cache_path", std::string{}),
              "C:/Cache/codex-4242.cache");
    EXPECT_EQ(entry.value("powershell_analysis_cache_source", std::string{}), "default");
    EXPECT_TRUE(entry.value("analysis_cache_isolated", false));
    EXPECT_TRUE(entry.value("terminal_live", false));
    EXPECT_TRUE(entry.value("terminal_writable", false));
    EXPECT_EQ(entry.value("terminal_control_mode", std::string{}), "wizard_pwsh_pipe");
    EXPECT_EQ(entry.value("terminal_view_mode", std::string{}), "live_terminal");
    EXPECT_TRUE(entry.value("needs_recovery_attention", false));
    EXPECT_EQ(entry.value("reason", std::string{}), "waiting at Codex permissions prompt");
}

TEST(ManagedTerminalSemanticsTest, RuntimeOnlySessionStaysOutOfUserFacingReason) {
    const json managed = json::array(
        {json{{"agent_id", "worker-1"},
              {"provider", "codex"},
              {"state", "runtime_only"},
              {"terminal_live", true},
              {"terminal_writable", true},
              {"terminal_control_mode", "queued_turn"},
              {"terminal_view_mode", "live_terminal"}}});

    const json normalized = buildManagedTerminalByAgent(managed, {"worker-1"});

    ASSERT_TRUE(normalized.is_object());
    ASSERT_TRUE(normalized.contains("worker-1"));
    EXPECT_EQ(normalized["worker-1"].value("state", std::string{}), "runtime_only");
    EXPECT_EQ(normalized["worker-1"].value("reason", std::string{}), "");
}

TEST(ManagedTerminalSemanticsTest, SnapshotForAgentPrefersLiveWritableEntry) {
    const nlohmann::json managed = nlohmann::json::array({
        {
            {"agent_id", "worker-1"},
            {"provider", "codex"},
            {"semantic_state", "generic_question"},
            {"state", "running"},
            {"terminal_live", false},
            {"terminal_writable", false},
            {"terminal_control_mode", "none"},
            {"terminal_view_mode", "transcript_only"},
        },
        {
            {"agent_id", "worker-1"},
            {"provider", "codex"},
            {"semantic_state", "plan_mode"},
            {"state", "running"},
            {"managed_session_id", "managed-1"},
            {"terminal_live", true},
            {"terminal_writable", true},
            {"terminal_control_mode", "stdin"},
            {"terminal_view_mode", "live_terminal"},
        }});

    const auto snapshot = managedTerminalSnapshotForAgent(managed, "worker-1");

    EXPECT_TRUE(snapshot.present);
    EXPECT_EQ(snapshot.managed_session_id, "managed-1");
    EXPECT_EQ(snapshot.semantic_state, "plan_mode");
    EXPECT_TRUE(snapshot.terminal_live);
    EXPECT_TRUE(snapshot.terminal_writable);
    EXPECT_EQ(snapshot.terminal_control_mode, "stdin");
    EXPECT_EQ(snapshot.terminal_view_mode, "live_terminal");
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
        .terminal_live = true,
        .terminal_writable = true,
        .terminal_control_mode = "stdin",
        .terminal_view_mode = "live_terminal",
    };

    EXPECT_TRUE(managedTerminalTrustRecoveryEligible(snapshot));

    const auto lines = managedTerminalPromptLines(snapshot);
    ASSERT_EQ(lines.size(), 11u);
    EXPECT_EQ(lines[0], "managed_terminal_provider: codex");
    EXPECT_EQ(lines[1], "managed_terminal_state: trust_prompt");
    EXPECT_EQ(lines[2], "managed_terminal_attention: yes");
    EXPECT_EQ(lines[3], "managed_terminal_runtime_state: running");
    EXPECT_EQ(lines[4], "managed_terminal_live: yes");
    EXPECT_EQ(lines[5], "managed_terminal_writable: yes");
    EXPECT_EQ(lines[6], "managed_terminal_mode: Live terminal");
    EXPECT_EQ(lines[7], "managed_terminal_control_mode: stdin");
    EXPECT_EQ(lines[8], "managed_terminal_view_mode: live_terminal");
    EXPECT_EQ(lines[9], "managed_terminal_text_source: uia");
    EXPECT_EQ(lines[10], "managed_terminal_reason: waiting at Codex trust prompt");

    const std::string ui_hint = managedTerminalUiHint(snapshot);
    EXPECT_NE(ui_hint.find("writable"), std::string::npos);
    EXPECT_NE(ui_hint.find("Live terminal"), std::string::npos);
    EXPECT_NE(ui_hint.find("mode=stdin"), std::string::npos);
    EXPECT_NE(ui_hint.find("codex"), std::string::npos);
    EXPECT_NE(ui_hint.find("trust_prompt"), std::string::npos);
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

TEST(ManagedTerminalSemanticsTest, ModeLabelsAndComposerTextReflectControlMode) {
    WorkflowDelegate::ManagedTerminalSnapshot stdin_snapshot{
        .present = true,
        .provider = "codex",
        .terminal_live = true,
        .terminal_writable = true,
        .terminal_control_mode = "stdin",
        .terminal_view_mode = "live_terminal",
    };
    WorkflowDelegate::ManagedTerminalSnapshot queued_snapshot = stdin_snapshot;
    queued_snapshot.provider = "claude";
    queued_snapshot.terminal_control_mode = "queued_turn";
    WorkflowDelegate::ManagedTerminalSnapshot pwsh_snapshot = stdin_snapshot;
    pwsh_snapshot.terminal_control_mode = "wizard_pwsh_pipe";
    WorkflowDelegate::ManagedTerminalSnapshot transcript_snapshot = stdin_snapshot;
    transcript_snapshot.terminal_live = false;
    transcript_snapshot.terminal_writable = false;
    transcript_snapshot.terminal_control_mode = "none";
    transcript_snapshot.terminal_view_mode = "transcript_only";

    EXPECT_EQ(managedTerminalModeLabel(stdin_snapshot), "Live terminal");
    EXPECT_EQ(managedTerminalModeLabel(queued_snapshot), "Queued turn control");
    EXPECT_EQ(managedTerminalModeLabel(pwsh_snapshot), "PowerShell pipe");
    EXPECT_EQ(managedTerminalModeLabel(transcript_snapshot), "Transcript only");
    EXPECT_EQ(managedTerminalComposerCue(stdin_snapshot), L"Send to the selected live terminal");
    EXPECT_EQ(managedTerminalComposerCue(queued_snapshot),
              L"Queue an instruction for the selected agent session");
    EXPECT_EQ(managedTerminalComposerCue(transcript_snapshot),
              L"Selected session is transcript-only");
    EXPECT_EQ(managedTerminalSendButtonLabel(stdin_snapshot), L"Send to Live");
    EXPECT_EQ(managedTerminalSendButtonLabel(queued_snapshot), L"Queue Turn");
    EXPECT_EQ(managedTerminalSendButtonLabel(transcript_snapshot), L"Read Only");
}

TEST(ManagedTerminalSemanticsTest, PromptLinesAndUiHintIncludeLastActionSummary) {
    WorkflowDelegate::ManagedTerminalSnapshot snapshot{
        .present = true,
        .provider = "codex",
        .semantic_state = "plan_mode",
        .pwsh_pipe = "wizard-loop-target",
        .driver_pwsh_pipe = "wizard-loop-driver",
        .spawn_via = "start_wizard_managed_terminal",
        .terminal_display_host = "windows_terminal",
        .pwsh_exe = "C:/Wizard/pwsh.exe",
        .wt_exe = "C:/Tools/wt.exe",
        .wt_window_target = "wizard-loops",
        .wt_tab_title = "Codex Loop Test",
        .wt_tab_color = "#059669",
        .powershell_analysis_cache_path = "C:/Cache/codex-loop.cache",
        .powershell_analysis_cache_source = "default",
        .analysis_cache_isolated = true,
        .terminal_live = true,
        .terminal_writable = true,
        .terminal_control_mode = "queued_turn",
        .terminal_view_mode = "live_terminal",
    };
    const TerminalControlAction action{
        .actor = "automation",
        .mode = "queued_turn",
        .text = "go on",
        .result = "queued",
        .tick_ms = 1234,
    };

    const auto lines = managedTerminalPromptLines(snapshot, &action);
    EXPECT_NE(std::find(lines.begin(),
                        lines.end(),
                        "managed_terminal_mode: Queued turn control"),
              lines.end());
    EXPECT_NE(std::find(lines.begin(),
                        lines.end(),
                        "managed_terminal_last_action: automation via queued_turn => queued | go on"),
              lines.end());
    EXPECT_NE(std::find(lines.begin(),
                        lines.end(),
                        "managed_terminal_control_pipe: wizard-loop-target"),
              lines.end());
    EXPECT_NE(std::find(lines.begin(),
                        lines.end(),
                        "managed_terminal_driver_pipe: wizard-loop-driver"),
              lines.end());
    EXPECT_NE(std::find(lines.begin(),
                        lines.end(),
                        "managed_terminal_spawn_via: start_wizard_managed_terminal"),
              lines.end());
    EXPECT_NE(std::find(lines.begin(),
                        lines.end(),
                        "managed_terminal_display_host: windows_terminal"),
              lines.end());
    EXPECT_NE(std::find(lines.begin(),
                        lines.end(),
                        "managed_terminal_pwsh_exe: C:/Wizard/pwsh.exe"),
              lines.end());
    EXPECT_NE(std::find(lines.begin(),
                        lines.end(),
                        "managed_terminal_wt_window: wizard-loops"),
              lines.end());
    EXPECT_NE(std::find(lines.begin(),
                        lines.end(),
                        "managed_terminal_wt_tab: Codex Loop Test"),
              lines.end());
    EXPECT_NE(std::find(lines.begin(),
                        lines.end(),
                        "managed_terminal_wt_tab_color: #059669"),
              lines.end());
    EXPECT_NE(std::find(lines.begin(),
                        lines.end(),
                        "managed_terminal_powershell_analysis_cache: C:/Cache/codex-loop.cache"),
              lines.end());
    EXPECT_NE(std::find(lines.begin(),
                        lines.end(),
                        "managed_terminal_wt_exe: C:/Tools/wt.exe"),
              lines.end());
    const std::string hint = managedTerminalUiHint(snapshot, &action);
    EXPECT_NE(hint.find("Queued turn control"), std::string::npos);
    EXPECT_NE(hint.find("last action=automation via queued_turn => queued | go on"),
              std::string::npos);
    EXPECT_NE(hint.find("spawn=start_wizard_managed_terminal"), std::string::npos);
    EXPECT_NE(hint.find("display=windows_terminal"), std::string::npos);
    EXPECT_NE(hint.find("pwsh=C:/Wizard/pwsh.exe"), std::string::npos);
    EXPECT_NE(hint.find("wt_window=wizard-loops"), std::string::npos);
}

TEST(ManagedTerminalSemanticsTest, ChooseClaudeStuckNudgeFallsBackForNonClaudeProvider) {
    WorkflowDelegate::ManagedTerminalSnapshot snapshot;
    EXPECT_EQ(chooseClaudeStuckNudge(snapshot), "go on");

    snapshot.present = true;
    snapshot.provider = "codex";
    snapshot.semantic_state = "plan_mode";
    EXPECT_EQ(chooseClaudeStuckNudge(snapshot), "go on");

    snapshot.provider = "";
    EXPECT_EQ(chooseClaudeStuckNudge(snapshot), "go on");
}

TEST(ManagedTerminalSemanticsTest, ChooseClaudeStuckNudgePicksPlanModeAcceptForClaude) {
    WorkflowDelegate::ManagedTerminalSnapshot snapshot;
    snapshot.present = true;
    snapshot.provider = "claude";
    snapshot.semantic_state = "plan_mode";
    EXPECT_EQ(chooseClaudeStuckNudge(snapshot),
              "Yes, implement the plan as proposed.");
}

TEST(ManagedTerminalSemanticsTest, ChooseClaudeStuckNudgeUsesGenericOverrideForQuestion) {
    WorkflowDelegate::ManagedTerminalSnapshot snapshot;
    snapshot.present = true;
    snapshot.provider = "claude";
    snapshot.semantic_state = "generic_question";
    EXPECT_EQ(chooseClaudeStuckNudge(snapshot),
              "think on your own what is best in longer perspective and proceed");
}

TEST(ManagedTerminalSemanticsTest, ChooseClaudeStuckNudgeFallsBackOnUnknownClaudeState) {
    WorkflowDelegate::ManagedTerminalSnapshot snapshot;
    snapshot.present = true;
    snapshot.provider = "claude";
    snapshot.semantic_state = "running";
    EXPECT_EQ(chooseClaudeStuckNudge(snapshot), "go on");

    snapshot.semantic_state = "";
    EXPECT_EQ(chooseClaudeStuckNudge(snapshot), "go on");
}

}  // namespace
}  // namespace team_app
