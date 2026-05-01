#include <gtest/gtest.h>

#include "team_app/team_shell_presentation.h"

namespace {

using team_app::Phase;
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

TEST(TeamShellPresentationTest, BuildsReadableTerminalTextAndStructuredSummary) {
    TeamWorkflowState wf;
    wf.phase = Phase::Execution;
    wf.run_mode = TeamRunMode::Full;
    wf.current_task_utf8 = "Port the mac shell to the shared runtime.";
    wf.target_project_path = "/repo";
    wf.project_summary = "42 files, 3 languages: C++, Python, Objective-C++";
    wf.synthesis_result = "Synthesis ready.";
    wf.validation_result = "VERDICT: PASS";
    wf.last_completed_response["worker-1"] = "Worker 1 completed layout parity.";
    wf.last_completed_response["worker-2"] = "Worker 2 fixed restore behavior.";
    wf.last_completed_response["worker-3"] = "Worker 3 verified automation.";
    wf.tree_agents = {
        makeAgent("erasmus", "Erasmus", "leader", "supervising", {
            makeAgent("worker-1", "Worker 1", "worker", "done"),
            makeAgent("worker-2", "Worker 2", "worker", "done"),
            makeAgent("worker-3", "Worker 3", "worker", "done"),
        }),
        makeAgent("fenrus", "Fenrus", "leader", "reviewing"),
    };

    const std::string readable = team_app::buildReadableTerminalText(
        "[Team App] queued prompt\n[Team App] turn started\nreal output line\n",
        false);
    EXPECT_NE(readable.find("low-signal"), std::string::npos);
    EXPECT_NE(readable.find("real output line"), std::string::npos);

    const std::string summary = team_app::buildStructuredSummaryText(
        wf,
        {.provider_label_for_agent =
             [](const std::string& agent_id) {
                 return agent_id == "fenrus" ? "claude-code" : "codex";
             }});
    EXPECT_NE(summary.find("SUMMARY"), std::string::npos);
    EXPECT_NE(summary.find("## Providers"), std::string::npos);
    EXPECT_NE(summary.find("worker-2: codex"), std::string::npos);
    EXPECT_NE(summary.find("fenrus: claude-code"), std::string::npos);
    EXPECT_NE(summary.find("## Worker Results"), std::string::npos);
    EXPECT_NE(summary.find("VERDICT: PASS"), std::string::npos);

    const std::string meta = team_app::buildTerminalMetaText(
        wf,
        "worker-2",
        "Worker 2",
        "mac-runtime",
        "done",
        17);
    EXPECT_NE(meta.find("Worker 2"), std::string::npos);
    EXPECT_NE(meta.find("backend: mac-runtime"), std::string::npos);
    EXPECT_NE(meta.find("lines: 17"), std::string::npos);
}

TEST(TeamShellPresentationTest, WorkerResultsFallbackShowsLaneStatusInsteadOfEmptyPlaceholder) {
    TeamWorkflowState wf;
    wf.phase = Phase::Complete;
    wf.run_mode = TeamRunMode::Full;
    wf.active_worker_count = 2;
    wf.current_task_utf8 = "Create separate worker files.";
    wf.synthesis_result = "Erasmus reconstructed both worker outputs from artifacts.";
    wf.validation_result = "VERDICT: PASS";
    wf.last_completed_response["worker-1"] = "Worker 1 wrote worker_1_output.txt.";
    wf.worker_finished["worker-2"] = true;
    wf.tree_agents = {
        makeAgent("worker-1", "Worker 1", "worker", "done"),
        makeAgent("worker-2", "Worker 2", "worker", "done"),
    };

    team_app::Workstream workstream;
    workstream.id = "workstream-2";
    workstream.agent_id = "worker-2";
    workstream.assignment = "Worker 2 owns worker_2_output.txt and writes the second file.";
    workstream.accepted = true;
    workstream.meta.status = "approved";
    wf.workstreams[workstream.id] = workstream;

    const std::string summary = team_app::buildStructuredSummaryText(wf);

    EXPECT_EQ(summary.find("No worker completion summary was captured"), std::string::npos);
    EXPECT_NE(summary.find("### worker-2"), std::string::npos);
    EXPECT_NE(summary.find("Worker completion text was not captured"), std::string::npos);
    EXPECT_NE(summary.find("finished=yes"), std::string::npos);
    EXPECT_NE(summary.find("lane=accepted"), std::string::npos);
    EXPECT_NE(summary.find("worker_2_output.txt"), std::string::npos);
}

} // namespace
