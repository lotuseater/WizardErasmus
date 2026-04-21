#include <gtest/gtest.h>

#include "team_app/runtime_api.h"
#include "team_app/team_types.h"

#define private public
#include "team_app/console_shell.h"
#undef private

#include <fstream>
#include <cstdlib>
#include <optional>

namespace {

void setEnvForConsoleTest(const char* name, const std::string& value) {
#ifdef _WIN32
    _putenv_s(name, value.c_str());
#else
    ::setenv(name, value.c_str(), 1);
#endif
}

void unsetEnvForConsoleTest(const char* name) {
#ifdef _WIN32
    _putenv_s(name, "");
#else
    ::unsetenv(name);
#endif
}

class ScopedEnvVar {
public:
    ScopedEnvVar(const char* name, std::string value)
        : name_(name) {
        if (const char* existing = std::getenv(name_)) {
            original_ = existing;
        }
        setEnvForConsoleTest(name_, value);
    }

    ~ScopedEnvVar() {
        if (original_.has_value()) {
            setEnvForConsoleTest(name_, *original_);
        } else {
            unsetEnvForConsoleTest(name_);
        }
    }

private:
    const char* name_;
    std::optional<std::string> original_;
};
 

class NullRuntimeHost final : public team_app::runtime::Host {
public:
    [[nodiscard]] team_app::runtime::SessionOpenResult createSession(
        const team_app::runtime::SessionCreateRequest&) override {
        return {};
    }

    [[nodiscard]] team_app::runtime::SessionOpenResult restoreSession(
        const nlohmann::json&) override {
        return {};
    }

    [[nodiscard]] team_app::runtime::Session* findSession(std::string_view) override {
        return nullptr;
    }

    [[nodiscard]] team_app::runtime::Session* findLatestSessionByPrefix(std::string_view) override {
        return nullptr;
    }

    [[nodiscard]] std::vector<team_app::runtime::Session*> allSessions() override {
        return {};
    }

    void pollOutput(const team_app::runtime::OutputCallback&) override {}
    void killAll() override {}
    void clearAll() override {}
};

TEST(ConsoleShellTest, ResetStateForFreshTaskClearsStaleWorkflowArtifacts) {
    team_app::ConsoleShell shell(std::make_unique<NullRuntimeHost>());

    shell.wf_.session_id = "session-123";
    shell.wf_.session_title = "Old title";
    shell.wf_.recent_restore_entries.push_back(team_app::RecentRestoreEntry{
        .state_path = std::filesystem::path("C:/tmp/session_restore.json"),
        .run_dir = std::filesystem::path("C:/tmp"),
        .session_id = "older-session",
        .session_title = "Old title",
        .task_excerpt = "Old task",
    });
    shell.wf_.current_task_utf8 = "Old task";
    shell.wf_.tree_agents.push_back({"erasmus", L"Erasmus", "leader", "done", {}});
    shell.wf_.chat_lines.push_back({.sender = L"System", .text = L"stale", .color = 0, .plan_related = true});
    shell.wf_.synthesis_result = "stale synthesis";
    shell.wf_.validation_result = "stale validation";
    shell.wf_.recent_result_summary = "stale summary";
    shell.wf_.erasmus_plan = "WORKER_COUNT: 2";
    shell.wf_.erasmus_history = "old erasmus";
    shell.wf_.fenrus_history = "old fenrus";
    shell.wf_.project_summary = "stale project";
    shell.wf_.project_scan_error = "stale error";
    shell.wf_.project_scan_retry_count = 3;
    shell.wf_.retry_project_scan_after_trust_approval = true;
    shell.wf_.plan_review_pending = true;
    shell.wf_.workers_launched = true;
    shell.wf_.workers_done = 2;
    shell.wf_.workers_errored = 1;
    shell.wf_.review_round = 4;
    shell.wf_.plan_recovery_attempts = 2;
    shell.wf_.oversight_round = 5;
    shell.wf_.task_counter = 9;
    shell.wf_.simple_execution_agent = "worker-1";
    shell.wf_.simple_supervisor_agent = "fenrus";
    shell.wf_.worker_subplan_states["worker-1"].assignment = "stale assignment";
    shell.wf_.completion_review_states["worker-1"].primary_reviewer = "fenrus";
    shell.wf_.worker_redirects_without_progress["worker-1"] = 2;
    shell.wf_.worker_transcript_size_at_redirect["worker-1"] = 128;
    shell.wf_.worker_progress_marker_at_redirect["worker-1"] = "marker";
    shell.wf_.worker_last_redirect_instruction["worker-1"] = "redirect";
    shell.wf_.leader_transcript_size_at_note["erasmus"] = 64;
    shell.wf_.leader_last_peer_note["erasmus"] = "note";
    shell.wf_.subworker_escalation_count["worker-1"] = 1;
    shell.wf_.subworker_assigned_complexity["worker-1"] = "high";
    shell.wf_.deferred_follow_up_notes.push_back("later");
    shell.wf_.follow_up_items["f1"].detail = "follow up";
    shell.wf_.interventions["i1"].instruction = "intervention";
    team_app::PlanDraft draft;
    draft.id = "plan-1";
    draft.plan_text = "draft";
    shell.wf_.active_plan_draft = draft;
    shell.wf_.workstreams["worker-1"].agent_id = "worker-1";
    shell.wf_.task_nodes["task-1"].id = "task-1";
    shell.wf_.review_gates["gate-1"].id = "gate-1";
    shell.wf_.next_workflow_object_id = 12;
    shell.wf_.worker_finished["worker-1"] = true;
    shell.wf_.last_completed_response["worker-1"] = "done";
    shell.wf_.legacy_prompt_tags["proc"] = "tag";
    shell.wf_.legacy_prompt_agents["proc"] = "worker-1";
    shell.wf_.legacy_prompt_bodies["proc"] = "body";
    shell.wf_.pending_agent_resumes["worker-1"].prompt = "resume";
    shell.wf_.agent_last_stall_recovery_tick["worker-1"] = 1;
    shell.wf_.agent_stall_output_size["worker-1"] = 2;
    shell.wf_.agent_stall_recovery_count["worker-1"] = 3;
    shell.wf_.agent_stall_recovery_scope["worker-1"] = "scope";
    shell.wf_.agent_stall_progress_marker["worker-1"] = "progress";
    shell.wf_.agent_last_state_audit_recovery_tick["worker-1"] = 4;
    shell.wf_.agent_state_audit_output_size["worker-1"] = 5;
    shell.wf_.review_recovery_next_tick["worker-1"] = 6;
    shell.wf_.review_recovery_attempts["worker-1"] = 7;
    shell.wf_.state_audit_running = true;
    shell.wf_.had_agent_errors = true;
    shell.selected_agent_id_ = "worker-1";
    shell.selected_terminal_agent_id_ = "worker-1";
    shell.terminal_mode_active_ = true;

    shell.resetStateForFreshTask();

    EXPECT_EQ(shell.wf_.session_id, "session-123");
    ASSERT_EQ(shell.wf_.recent_restore_entries.size(), 1u);
    EXPECT_EQ(shell.wf_.recent_restore_entries.front().session_id, "older-session");
    EXPECT_TRUE(shell.wf_.tree_agents.empty());
    EXPECT_TRUE(shell.wf_.chat_lines.empty());
    EXPECT_TRUE(shell.wf_.synthesis_result.empty());
    EXPECT_TRUE(shell.wf_.validation_result.empty());
    EXPECT_TRUE(shell.wf_.recent_result_summary.empty());
    EXPECT_TRUE(shell.wf_.erasmus_plan.empty());
    EXPECT_TRUE(shell.wf_.erasmus_history.empty());
    EXPECT_TRUE(shell.wf_.fenrus_history.empty());
    EXPECT_TRUE(shell.wf_.project_summary.empty());
    EXPECT_TRUE(shell.wf_.project_scan_error.empty());
    EXPECT_EQ(shell.wf_.project_scan_status, "idle");
    EXPECT_EQ(shell.wf_.project_scan_retry_count, 0);
    EXPECT_FALSE(shell.wf_.retry_project_scan_after_trust_approval);
    EXPECT_FALSE(shell.wf_.plan_review_pending);
    EXPECT_FALSE(shell.wf_.workers_launched);
    EXPECT_EQ(shell.wf_.active_worker_count, team_app::kWorkerCount);
    EXPECT_EQ(shell.wf_.workers_done, 0);
    EXPECT_EQ(shell.wf_.workers_errored, 0);
    EXPECT_EQ(shell.wf_.review_round, 0);
    EXPECT_EQ(shell.wf_.plan_recovery_attempts, 0);
    EXPECT_EQ(shell.wf_.oversight_round, 0);
    EXPECT_EQ(shell.wf_.task_counter, 0);
    EXPECT_TRUE(shell.wf_.simple_execution_agent.empty());
    EXPECT_TRUE(shell.wf_.simple_supervisor_agent.empty());
    EXPECT_TRUE(shell.wf_.worker_subplan_states.empty());
    EXPECT_TRUE(shell.wf_.completion_review_states.empty());
    EXPECT_TRUE(shell.wf_.workstreams.empty());
    EXPECT_TRUE(shell.wf_.task_nodes.empty());
    EXPECT_TRUE(shell.wf_.review_gates.empty());
    EXPECT_FALSE(shell.wf_.active_plan_draft.has_value());
    EXPECT_TRUE(shell.wf_.follow_up_items.empty());
    EXPECT_TRUE(shell.wf_.interventions.empty());
    EXPECT_TRUE(shell.wf_.worker_finished.empty());
    EXPECT_TRUE(shell.wf_.last_completed_response.empty());
    EXPECT_TRUE(shell.wf_.pending_agent_resumes.empty());
    EXPECT_TRUE(shell.wf_.legacy_prompt_tags.empty());
    EXPECT_TRUE(shell.wf_.legacy_prompt_agents.empty());
    EXPECT_TRUE(shell.wf_.legacy_prompt_bodies.empty());
    EXPECT_TRUE(shell.wf_.agent_last_stall_recovery_tick.empty());
    EXPECT_TRUE(shell.wf_.review_recovery_attempts.empty());
    EXPECT_FALSE(shell.wf_.state_audit_running);
    EXPECT_FALSE(shell.wf_.had_agent_errors);
    EXPECT_TRUE(shell.selected_agent_id_.empty());
    EXPECT_TRUE(shell.selected_terminal_agent_id_.empty());
    EXPECT_FALSE(shell.terminal_mode_active_);
}

TEST(ConsoleShellTest, RestoreSessionFromPathKeepsSubstantiveArchivedWorkflowInsteadOfRestartingTask) {
    team_app::ConsoleShell shell(std::make_unique<NullRuntimeHost>());

    std::filesystem::path temp_root =
        std::filesystem::temp_directory_path() / "wizard_team_app_console_restore_test";
    std::error_code ec;
    std::filesystem::remove_all(temp_root, ec);
    std::filesystem::create_directories(temp_root, ec);
    ASSERT_FALSE(ec);

    const std::filesystem::path state_path = temp_root / "session_restore.json";
    const nlohmann::json state = {
        {"session_id", "archived-session"},
        {"session_title", "Archived session"},
        {"current_task", "Improve Team App task processing."},
        {"target_project_path", "C:\\Users\\Oleh\\Documents\\GitHub\\OpenMythos"},
        {"phase", "execution"},
        {"team_mode", "simple"},
        {"erasmus_plan", "1. Tighten scope.\n2. Verify the exact path."},
        {"fenrus_history", "The plan is still too broad.\nDECISION: REVISE"},
        {"simple_execution_agent", "erasmus"},
        {"simple_supervisor_agent", "fenrus"},
        {"tree_agents", nlohmann::json::array({
            {
                {"id", "erasmus"},
                {"label", "Erasmus"},
                {"role", "leader"},
                {"status", "working"},
                {"children", nlohmann::json::array()},
            },
            {
                {"id", "fenrus"},
                {"label", "Fenrus"},
                {"role", "leader"},
                {"status", "waiting"},
                {"children", nlohmann::json::array()},
            },
        })},
        {"active_plan_draft", {
            {"id", "plan-1"},
            {"plan_text", "1. Tighten scope.\n2. Verify the exact path."},
            {"worker_count", 0},
            {"workstream_ids", nlohmann::json::array()},
            {"meta", {
                {"status", "needs_rework"},
            }},
        }},
        {"review_gates", {
            {"review-gate-1", {
                {"id", "review-gate-1"},
                {"scope_id", "plan-1"},
                {"stage", "plan"},
                {"blocking_reviewer", "fenrus"},
                {"decision", "needs_rework"},
                {"decision_complete", true},
                {"active", false},
            }},
        }},
    };
    std::ofstream out(state_path);
    out << state.dump(2);
    out.close();

    shell.processCommand("restore " + state_path.string());
    EXPECT_EQ(shell.wf_.current_task_utf8, "Improve Team App task processing.");
    EXPECT_EQ(shell.wf_.target_project_path, "C:\\Users\\Oleh\\Documents\\GitHub\\OpenMythos");
    EXPECT_TRUE(shell.wf_.active_plan_draft.has_value());
    EXPECT_FALSE(shell.wf_.review_gates.empty());
    EXPECT_EQ(shell.wf_.phase, team_app::Phase::Planning);
    ASSERT_NE(team_app::findTreeAgent(shell.wf_.tree_agents, "erasmus"), nullptr);
    EXPECT_EQ(team_app::findTreeAgent(shell.wf_.tree_agents, "erasmus")->status, "paused");

    std::filesystem::remove_all(temp_root, ec);
}

TEST(ConsoleShellTest, RestoreCommandAcceptsSessionIdOutsideRecentList) {
    team_app::ConsoleShell shell(std::make_unique<NullRuntimeHost>());

    std::filesystem::path temp_root =
        std::filesystem::temp_directory_path() / "wizard_team_app_console_restore_by_id_test";
    std::error_code ec;
    std::filesystem::remove_all(temp_root, ec);
    std::filesystem::create_directories(temp_root, ec);
    ASSERT_FALSE(ec);
    const ScopedEnvVar run_root_env("WIZARD_TEAM_APP_RUN_ARTIFACT_ROOT", temp_root.string());

    const std::filesystem::path archived_dir = temp_root / "session_session-42";
    std::filesystem::create_directories(archived_dir, ec);
    ASSERT_FALSE(ec);
    const std::filesystem::path state_path = archived_dir / "session_restore.json";
    const nlohmann::json state = {
        {"session_id", "session-42"},
        {"session_title", "Archived session"},
        {"current_task", "Recover the session by id."},
        {"target_project_path", "C:\\Users\\Oleh\\Documents\\GitHub\\OpenMythos"},
        {"phase", "complete"},
        {"team_mode", "simple"},
        {"validation_result", "Validation approved the archived session.\nFOLLOW_UP: NONE"},
        {"tree_agents", nlohmann::json::array({
            {
                {"id", "erasmus"},
                {"label", "Erasmus"},
                {"role", "leader"},
                {"status", "done"},
                {"children", nlohmann::json::array()},
            },
        })},
    };
    std::ofstream out(state_path);
    out << state.dump(2);
    out.close();

    shell.processCommand("restore session-42");
    EXPECT_EQ(shell.wf_.session_title, "Archived session");
    EXPECT_EQ(shell.wf_.current_task_utf8, "Recover the session by id.");
    EXPECT_EQ(shell.wf_.target_project_path, "C:\\Users\\Oleh\\Documents\\GitHub\\OpenMythos");

    std::filesystem::remove_all(temp_root, ec);
}

} // namespace
