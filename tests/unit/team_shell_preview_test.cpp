#include <gtest/gtest.h>

#include "team_app/team_shell_preview.h"
#include "team_app/team_types.h"

namespace {

using team_app::ChatLine;
using team_app::PendingResume;
using team_app::Phase;
using team_app::SessionPreview;
using team_app::TeamRunMode;
using team_app::TeamWorkflowState;
using team_app::TreeAgent;

TreeAgent makeAgent(std::string id,
                    std::string label_utf8,
                    std::string role,
                    std::string status,
                    std::vector<TreeAgent> children = {}) {
    TreeAgent agent;
    agent.id = std::move(id);
    agent.label.assign(label_utf8.begin(), label_utf8.end());
    agent.role = std::move(role);
    agent.status = std::move(status);
    agent.children = std::move(children);
    return agent;
}

TEST(TeamShellPreviewTest, BuildsPortableSessionPreviewFromWorkflowState) {
    TeamWorkflowState wf;
    wf.phase = Phase::Execution;
    wf.run_mode = TeamRunMode::Full;
    wf.session_title = "Mac Port Session";
    wf.current_task_utf8 = "Port Team App to macOS while keeping logic shared.";
    wf.target_project_path = "C:/repo/team";
    wf.project_summary = "Shared runtime host and restore service extraction are already in place.";
    wf.pending_agent_resumes["worker-2"] = PendingResume{.detail = "runtime blocked"};
    wf.tree_agents = {
        makeAgent("erasmus", "Erasmus", "leader", "supervising", {
            makeAgent("worker-1", "Worker 1", "worker", "done"),
            makeAgent("worker-2", "Worker 2", "worker", "paused"),
            makeAgent("worker-3", "Worker 3", "worker", "supervising", {
                makeAgent("worker-3-subworker-1", "Subworker 3.1", "subworker", "working"),
            }),
        }),
        makeAgent("fenrus", "Fenrus", "leader", "reviewing"),
    };
    wf.chat_lines = {
        ChatLine{.sender = L"Erasmus", .text = L"Shared controller is live.", .color = 0, .plan_related = true},
        ChatLine{.sender = L"Fenrus", .text = L"AppKit is still a preview shell.", .color = 0, .plan_related = false},
    };

    const SessionPreview preview = team_app::buildSessionPreview({
        .wf = wf,
        .prompt_text = "please port team app for mac",
        .backend_label = "appkit-shell",
        .summary_text = {},
        .selected_agent_id = "fenrus",
        .selected_terminal_agent_id = "worker-3-subworker-1",
        .transcript_for_agent =
            [](const std::string& agent_id) {
                if (agent_id == "worker-3-subworker-1") {
                    return std::string("[Team App] Running terminal transcript");
                }
                return std::string{};
            },
    });

    EXPECT_EQ(preview.session_title, "Mac Port Session");
    EXPECT_EQ(preview.prompt_text, "please port team app for mac");
    EXPECT_EQ(preview.backend, "appkit-shell");
    EXPECT_EQ(preview.primary_status, "Phase: Execution");
    EXPECT_NE(preview.secondary_status.find("Paused: 2"), std::string::npos);
    EXPECT_EQ(preview.selected_agent_id, "fenrus");
    EXPECT_EQ(preview.selected_terminal_agent_id, "worker-3-subworker-1");
    ASSERT_EQ(preview.agents.size(), 2u);
    EXPECT_EQ(preview.agents.front().children.size(), 3u);
    EXPECT_EQ(preview.agents.front().children[2].children.front().title, "Subworker 3.1");
    EXPECT_NE(preview.chat_transcript.find("Erasmus: Shared controller is live."), std::string::npos);
    EXPECT_NE(preview.summary.find("## Project Snapshot"), std::string::npos);
    EXPECT_NE(preview.summary.find("Shared runtime host and restore service extraction are already in place."), std::string::npos);
    EXPECT_EQ(preview.terminal_title, "Subworker 3.1");
    EXPECT_NE(preview.terminal_meta.find("backend: appkit-shell"), std::string::npos);
    EXPECT_NE(preview.terminal_body.find("[Team App] Running terminal transcript"), std::string::npos);
}

TEST(TeamShellPreviewTest, LeavesChatTranscriptEmptyUntilConversationStarts) {
    TeamWorkflowState wf;
    wf.phase = Phase::Idle;
    wf.run_mode = TeamRunMode::Simple;

    const SessionPreview preview = team_app::buildSessionPreview({
        .wf = wf,
        .prompt_text = {},
        .backend_label = "appkit-shell",
    });

    EXPECT_TRUE(preview.chat_transcript.empty());
    EXPECT_FALSE(preview.summary.empty());
}

TEST(TeamShellPreviewTest, PreservesUnicodeChatInPreviewTranscript) {
    TeamWorkflowState wf;
    wf.phase = Phase::Execution;
    wf.run_mode = TeamRunMode::Simple;
    wf.chat_lines = {
        ChatLine{.sender = L"User", .text = L"Привіт, перевір будь ласка чат.", .color = 0, .plan_related = false},
        ChatLine{.sender = L"Erasmus", .text = L"Unicode має лишитися читабельним.", .color = 0, .plan_related = false},
    };

    const SessionPreview preview = team_app::buildSessionPreview({
        .wf = wf,
        .backend_label = "preview-shell",
    });

    const std::string user_line =
        team_app::wideToUtf8Portable(L"User: Привіт, перевір будь ласка чат.");
    const std::string erasmus_line =
        team_app::wideToUtf8Portable(L"Erasmus: Unicode має лишитися читабельним.");
    EXPECT_NE(preview.chat_transcript.find(user_line), std::string::npos);
    EXPECT_NE(preview.chat_transcript.find(erasmus_line), std::string::npos);
}

} // namespace
