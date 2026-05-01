#include <gtest/gtest.h>

#include "team_app/runtime_api.h"
#include "team_app/team_types.h"
#include "team_app/team_workflow_controller.h"

#define private public
#include "team_app/console_shell.h"
#undef private

#include <fstream>
#include <cstdlib>
#include <deque>
#include <optional>
#include <set>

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

class RecordingRestoreSession final : public team_app::runtime::Session {
public:
    explicit RecordingRestoreSession(nlohmann::json state)
        : state_(std::move(state)) {
        snapshot_.id = state_.value("id", std::string{});
        snapshot_.role = state_.value("role", std::string{});
        snapshot_.working_directory = state_.value("working_directory", std::string{});
        snapshot_.status = team_app::runtime::SessionStatus::Running;
        snapshot_.has_live_process = true;
        snapshot_.awaiting_response = state_.contains("current_run_task");
        snapshot_.has_finished_run = state_.value("has_finished_run", false);
        snapshot_.completion_handled = state_.value("completion_handled", false);
        snapshot_.server_turn_started = state_.value("server_turn_started", false);
    }

    [[nodiscard]] std::string_view id() const override { return snapshot_.id; }
    [[nodiscard]] std::string_view role() const override { return snapshot_.role; }
    [[nodiscard]] const std::wstring& label() const override { return label_; }
    [[nodiscard]] const team_app::runtime::LaunchProfile& launchProfile() const override {
        return snapshot_.launch_profile;
    }
    [[nodiscard]] team_app::runtime::SessionTransport transport() const override {
        return transport_;
    }
    [[nodiscard]] team_app::runtime::SessionStatus status() const override { return snapshot_.status; }
    [[nodiscard]] std::uint32_t exitCode() const override { return snapshot_.exit_code; }
    [[nodiscard]] bool isDone() const override {
        return snapshot_.status == team_app::runtime::SessionStatus::Done;
    }
      [[nodiscard]] bool awaitingResponse() const override { return snapshot_.awaiting_response; }
      [[nodiscard]] bool hasFinishedRun() const override { return snapshot_.has_finished_run; }
      [[nodiscard]] bool completionHandled() const override { return snapshot_.completion_handled; }
      [[nodiscard]] bool hasLiveProcess() const override { return snapshot_.has_live_process; }
      [[nodiscard]] bool hasActiveOrQueuedTurn() const override {
          return snapshot_.awaiting_response
              || snapshot_.server_turn_started
              || !snapshot_.queued_turns.empty()
              || snapshot_.current_run_turn.has_value();
      }
      [[nodiscard]] bool serverTurnStarted() const override { return snapshot_.server_turn_started; }
      [[nodiscard]] std::string providerName() const override { return "codex"; }
    [[nodiscard]] std::uint64_t runDurationMs() const override { return 0; }
    [[nodiscard]] std::uint64_t idleDurationMs() const override { return 0; }
    [[nodiscard]] std::uint64_t serverWaitDurationMs() const override { return 0; }
    [[nodiscard]] double sampleCpuUsagePercent() const override { return 0.0; }
    [[nodiscard]] std::string activeTaskTag() const override {
        if (auto it = state_.find("current_run_task"); it != state_.end() && it->is_object()) {
            return it->value("tag", std::string{});
        }
        return {};
    }

    [[nodiscard]] team_app::TerminalBuffer* terminalBuffer() override { return nullptr; }
    [[nodiscard]] const team_app::TerminalBuffer* terminalBuffer() const override { return nullptr; }

    [[nodiscard]] team_app::runtime::OperationResult queuePrompt(
        const team_app::runtime::PromptRequest& request) override {
        ++queue_prompt_calls_;
        last_queued_prompt_ = request.prompt;
        if (!queue_prompt_result_) {
            return team_app::runtime::OperationResult::failure("forced queue failure");
        }
        state_["queued_tasks"] = nlohmann::json::array({
            {
                {"prompt", request.prompt},
                {"tag", request.tag},
                {"resume_context", request.resume_context},
            }
        });
        snapshot_.queued_turns = {
            team_app::runtime::QueuedTurn{
                .prompt = request.prompt,
                .tag = request.tag,
                .resume_context = request.resume_context,
            }
        };
        snapshot_.awaiting_response = true;
        return team_app::runtime::OperationResult::success();
    }
    [[nodiscard]] team_app::runtime::OperationResult sendInput(std::string_view text, bool) override {
        ++send_input_calls_;
        last_sent_input_ = std::string(text);
        return team_app::runtime::OperationResult::success();
    }
    [[nodiscard]] team_app::runtime::OperationResult resizeTerminal(int, int) override {
        return team_app::runtime::OperationResult::success();
    }
    [[nodiscard]] team_app::runtime::OperationResult interruptActiveRun(std::string_view, bool) override {
        return team_app::runtime::OperationResult::success();
    }
    [[nodiscard]] team_app::runtime::OperationResult abortStalledRun(std::string_view) override {
        return team_app::runtime::OperationResult::success();
    }
    [[nodiscard]] team_app::runtime::OperationResult applyLaunchProfile(
        const team_app::runtime::LaunchProfile&) override {
        return team_app::runtime::OperationResult::success();
    }

    [[nodiscard]] std::string drainOutput() override { return {}; }
    [[nodiscard]] std::optional<team_app::runtime::CompletedPrompt> drainCompletedPrompt() override {
        if (completed_prompts_.empty()) {
            return std::nullopt;
        }
        auto prompt = completed_prompts_.front();
        completed_prompts_.pop_front();
        return prompt;
    }
    [[nodiscard]] std::optional<team_app::runtime::FailedTurn> failureState() const override {
        return std::nullopt;
    }
    void clearFailureState() override {}
    [[nodiscard]] bool finalizeFinishedRun() override {
        while (!completed_prompts_after_finalize_.empty()) {
            completed_prompts_.push_back(completed_prompts_after_finalize_.front());
            completed_prompts_after_finalize_.pop_front();
        }
        return true;
    }
    [[nodiscard]] bool resumeRestoredQueue() override {
        if (resume_restored_queue_result_) {
            snapshot_.has_live_process = true;
            snapshot_.awaiting_response = true;
        }
        return resume_restored_queue_result_;
    }
    void markCompletionHandled(bool handled) override { snapshot_.completion_handled = handled; }
    void markStatus(team_app::runtime::SessionStatus status) override { snapshot_.status = status; }
    void setAwaitingResponse(bool awaiting) { snapshot_.awaiting_response = awaiting; }
    void setHasFinishedRun(bool finished) { snapshot_.has_finished_run = finished; }
    void setServerTurnStarted(bool started) { snapshot_.server_turn_started = started; }
    void setHasLiveProcess(bool has_live_process) { snapshot_.has_live_process = has_live_process; }
    void setProcessPid(std::uint32_t pid) { snapshot_.process_pid = pid; }
    void setTransport(team_app::runtime::SessionTransport transport) { transport_ = transport; }
    void setOutputBuffer(std::string output) { snapshot_.output_buffer = std::move(output); }
    void setRawOutputBuffer(std::string output) { snapshot_.raw_output_buffer = std::move(output); }
    void setQueuePromptResult(bool ok) { queue_prompt_result_ = ok; }
    void setResumeRestoredQueueResult(bool ok) { resume_restored_queue_result_ = ok; }
    [[nodiscard]] int sendInputCalls() const { return send_input_calls_; }
    [[nodiscard]] int queuePromptCalls() const { return queue_prompt_calls_; }
    [[nodiscard]] const std::string& lastSentInput() const { return last_sent_input_; }
    [[nodiscard]] const std::string& lastQueuedPrompt() const { return last_queued_prompt_; }
    void pushCompletedPrompt(team_app::runtime::CompletedPrompt prompt) {
        completed_prompts_.push_back(std::move(prompt));
    }
    void pushCompletedPromptAfterFinalize(team_app::runtime::CompletedPrompt prompt) {
        completed_prompts_after_finalize_.push_back(std::move(prompt));
    }

    [[nodiscard]] team_app::runtime::SessionSnapshot snapshot() const override { return snapshot_; }
    [[nodiscard]] nlohmann::json snapshotState() const override { return state_; }

private:
    nlohmann::json state_;
    team_app::runtime::SessionSnapshot snapshot_{};
    team_app::runtime::SessionTransport transport_ =
        team_app::runtime::SessionTransport::StreamJson;
    std::wstring label_;
    std::deque<team_app::runtime::CompletedPrompt> completed_prompts_;
    std::deque<team_app::runtime::CompletedPrompt> completed_prompts_after_finalize_;
    bool queue_prompt_result_ = true;
    bool resume_restored_queue_result_ = true;
    int send_input_calls_ = 0;
    int queue_prompt_calls_ = 0;
    std::string last_sent_input_;
    std::string last_queued_prompt_;
};

class RecordingRestoreHost final : public team_app::runtime::Host {
public:
    [[nodiscard]] team_app::runtime::SessionOpenResult createSession(
        const team_app::runtime::SessionCreateRequest& request) override {
        nlohmann::json state = {
            {"id", request.id},
            {"role", request.role},
            {"working_directory", request.working_directory},
        };
        created_states.push_back(state);
        if (failing_create_ids.contains(request.id)) {
            return {nullptr, team_app::runtime::OperationResult::failure("forced create failure")};
        }
        sessions_.push_back(std::make_unique<RecordingRestoreSession>(state));
        return {sessions_.back().get(), team_app::runtime::OperationResult::success()};
    }

    [[nodiscard]] team_app::runtime::SessionOpenResult restoreSession(
        const nlohmann::json& state) override {
        restored_states.push_back(state);
        sessions_.push_back(std::make_unique<RecordingRestoreSession>(state));
        return {sessions_.back().get(), team_app::runtime::OperationResult::success()};
    }

    [[nodiscard]] team_app::runtime::Session* findSession(std::string_view id) override {
        for (auto& session : sessions_) {
            if (session->id() == id) {
                return session.get();
            }
        }
        return nullptr;
    }

    [[nodiscard]] team_app::runtime::Session* findLatestSessionByPrefix(std::string_view prefix) override {
        for (auto it = sessions_.rbegin(); it != sessions_.rend(); ++it) {
            if (team_app::startsWith(std::string((*it)->id()), std::string(prefix))) {
                return it->get();
            }
        }
        return nullptr;
    }

    [[nodiscard]] std::vector<team_app::runtime::Session*> allSessions() override {
        std::vector<team_app::runtime::Session*> result;
        result.reserve(sessions_.size());
        for (auto& session : sessions_) {
            result.push_back(session.get());
        }
        return result;
    }

    void pollOutput(const team_app::runtime::OutputCallback&) override {}
    void killAll() override {}
    void clearAll() override { sessions_.clear(); }

    RecordingRestoreSession* findRecordingSessionByPrefix(std::string_view prefix) {
        for (auto it = sessions_.rbegin(); it != sessions_.rend(); ++it) {
            if (team_app::startsWith(std::string((*it)->id()), std::string(prefix))) {
                return it->get();
            }
        }
        return nullptr;
    }

    std::vector<nlohmann::json> restored_states;
    std::vector<nlohmann::json> created_states;
    std::set<std::string> failing_create_ids;

private:
    std::vector<std::unique_ptr<RecordingRestoreSession>> sessions_;
};


TEST(ConsoleShellTest, ResetStateForFreshTaskClearsStaleWorkflowArtifacts) {
    team_app::ConsoleShell shell(std::make_unique<NullRuntimeHost>());

    shell.wf_->session_id = "session-123";
    shell.wf_->session_title = "Old title";
    shell.wf_->recent_restore_entries.push_back(team_app::RecentRestoreEntry{
        .state_path = std::filesystem::path("C:/tmp/session_restore.json"),
        .run_dir = std::filesystem::path("C:/tmp"),
        .session_id = "older-session",
        .session_title = "Old title",
        .task_excerpt = "Old task",
    });
    shell.wf_->current_task_utf8 = "Old task";
    shell.wf_->tree_agents.push_back({"erasmus", L"Erasmus", "leader", "done", {}});
    shell.wf_->chat_lines.push_back({.sender = L"System", .text = L"stale", .color = 0, .plan_related = true});
    shell.wf_->synthesis_result = "stale synthesis";
    shell.wf_->validation_result = "stale validation";
    shell.wf_->recent_result_summary = "stale summary";
    shell.wf_->erasmus_plan = "WORKER_COUNT: 2";
    shell.wf_->erasmus_history = "old erasmus";
    shell.wf_->fenrus_history = "old fenrus";
    shell.wf_->project_summary = "stale project";
    shell.wf_->project_scan_error = "stale error";
    shell.wf_->project_scan_retry_count = 3;
    shell.wf_->retry_project_scan_after_trust_approval = true;
    shell.wf_->plan_review_pending = true;
    shell.wf_->workers_launched = true;
    shell.wf_->workers_done = 2;
    shell.wf_->workers_errored = 1;
    shell.wf_->review_round = 4;
    shell.wf_->plan_recovery_attempts = 2;
    shell.wf_->oversight_round = 5;
    shell.wf_->task_counter = 9;
    shell.wf_->simple_execution_agent = "worker-1";
    shell.wf_->simple_supervisor_agent = "fenrus";
    shell.wf_->worker_subplan_states["worker-1"].assignment = "stale assignment";
    shell.wf_->completion_review_states["worker-1"].primary_reviewer = "fenrus";
    shell.wf_->worker_redirects_without_progress["worker-1"] = 2;
    shell.wf_->worker_transcript_size_at_redirect["worker-1"] = 128;
    shell.wf_->worker_progress_marker_at_redirect["worker-1"] = "marker";
    shell.wf_->worker_last_redirect_instruction["worker-1"] = "redirect";
    shell.wf_->leader_transcript_size_at_note["erasmus"] = 64;
    shell.wf_->leader_last_peer_note["erasmus"] = "note";
    shell.wf_->subworker_escalation_count["worker-1"] = 1;
    shell.wf_->subworker_assigned_complexity["worker-1"] = "high";
    shell.wf_->deferred_follow_up_notes.push_back("later");
    shell.wf_->follow_up_items["f1"].detail = "follow up";
    shell.wf_->interventions["i1"].instruction = "intervention";
    team_app::PlanDraft draft;
    draft.id = "plan-1";
    draft.plan_text = "draft";
    shell.wf_->active_plan_draft = draft;
    shell.wf_->workstreams["worker-1"].agent_id = "worker-1";
    shell.wf_->task_nodes["task-1"].id = "task-1";
    shell.wf_->review_gates["gate-1"].id = "gate-1";
    shell.wf_->next_workflow_object_id = 12;
    shell.wf_->worker_finished["worker-1"] = true;
    shell.wf_->last_completed_response["worker-1"] = "done";
    shell.wf_->legacy_prompt_tags["proc"] = "tag";
    shell.wf_->legacy_prompt_agents["proc"] = "worker-1";
    shell.wf_->legacy_prompt_bodies["proc"] = "body";
    shell.wf_->pending_agent_resumes["worker-1"].prompt = "resume";
    shell.wf_->agent_last_stall_recovery_tick["worker-1"] = 1;
    shell.wf_->agent_stall_output_size["worker-1"] = 2;
    shell.wf_->agent_stall_recovery_count["worker-1"] = 3;
    shell.wf_->agent_stall_recovery_scope["worker-1"] = "scope";
    shell.wf_->agent_stall_progress_marker["worker-1"] = "progress";
    shell.wf_->agent_last_state_audit_recovery_tick["worker-1"] = 4;
    shell.wf_->agent_state_audit_output_size["worker-1"] = 5;
    shell.wf_->review_recovery_next_tick["worker-1"] = 6;
    shell.wf_->review_recovery_attempts["worker-1"] = 7;
    shell.wf_->state_audit_running = true;
    shell.wf_->had_agent_errors = true;
    shell.selected_agent_id_ = "worker-1";
    shell.selected_terminal_agent_id_ = "worker-1";
    shell.terminal_mode_active_ = true;

    shell.resetStateForFreshTask();

    EXPECT_EQ(shell.wf_->session_id, "session-123");
    ASSERT_EQ(shell.wf_->recent_restore_entries.size(), 1u);
    EXPECT_EQ(shell.wf_->recent_restore_entries.front().session_id, "older-session");
    EXPECT_TRUE(shell.wf_->tree_agents.empty());
    EXPECT_TRUE(shell.wf_->chat_lines.empty());
    EXPECT_TRUE(shell.wf_->synthesis_result.empty());
    EXPECT_TRUE(shell.wf_->validation_result.empty());
    EXPECT_TRUE(shell.wf_->recent_result_summary.empty());
    EXPECT_TRUE(shell.wf_->erasmus_plan.empty());
    EXPECT_TRUE(shell.wf_->erasmus_history.empty());
    EXPECT_TRUE(shell.wf_->fenrus_history.empty());
    EXPECT_TRUE(shell.wf_->project_summary.empty());
    EXPECT_TRUE(shell.wf_->project_scan_error.empty());
    EXPECT_EQ(shell.wf_->project_scan_status, "idle");
    EXPECT_EQ(shell.wf_->project_scan_retry_count, 0);
    EXPECT_FALSE(shell.wf_->retry_project_scan_after_trust_approval);
    EXPECT_FALSE(shell.wf_->plan_review_pending);
    EXPECT_FALSE(shell.wf_->workers_launched);
    EXPECT_EQ(shell.wf_->active_worker_count, team_app::kWorkerCount);
    EXPECT_EQ(shell.wf_->workers_done, 0);
    EXPECT_EQ(shell.wf_->workers_errored, 0);
    EXPECT_EQ(shell.wf_->review_round, 0);
    EXPECT_EQ(shell.wf_->plan_recovery_attempts, 0);
    EXPECT_EQ(shell.wf_->oversight_round, 0);
    EXPECT_EQ(shell.wf_->task_counter, 0);
    EXPECT_TRUE(shell.wf_->simple_execution_agent.empty());
    EXPECT_TRUE(shell.wf_->simple_supervisor_agent.empty());
    EXPECT_TRUE(shell.wf_->worker_subplan_states.empty());
    EXPECT_TRUE(shell.wf_->completion_review_states.empty());
    EXPECT_TRUE(shell.wf_->workstreams.empty());
    EXPECT_TRUE(shell.wf_->task_nodes.empty());
    EXPECT_TRUE(shell.wf_->review_gates.empty());
    EXPECT_FALSE(shell.wf_->active_plan_draft.has_value());
    EXPECT_TRUE(shell.wf_->follow_up_items.empty());
    EXPECT_TRUE(shell.wf_->interventions.empty());
    EXPECT_TRUE(shell.wf_->worker_finished.empty());
    EXPECT_TRUE(shell.wf_->last_completed_response.empty());
    EXPECT_TRUE(shell.wf_->pending_agent_resumes.empty());
    EXPECT_TRUE(shell.wf_->legacy_prompt_tags.empty());
    EXPECT_TRUE(shell.wf_->legacy_prompt_agents.empty());
    EXPECT_TRUE(shell.wf_->legacy_prompt_bodies.empty());
    EXPECT_TRUE(shell.wf_->agent_last_stall_recovery_tick.empty());
    EXPECT_TRUE(shell.wf_->review_recovery_attempts.empty());
    EXPECT_FALSE(shell.wf_->state_audit_running);
    EXPECT_FALSE(shell.wf_->had_agent_errors);
    EXPECT_TRUE(shell.selected_agent_id_.empty());
    EXPECT_TRUE(shell.selected_terminal_agent_id_.empty());
    EXPECT_FALSE(shell.terminal_mode_active_);
}

TEST(ConsoleShellTest, TerminalRoutingAutoFocusesFirstWorkerFromLeaderSelection) {
    team_app::ConsoleShell shell(std::make_unique<NullRuntimeHost>());

    shell.wf_->tree_agents = {
        {"erasmus", L"Erasmus", "leader", "reviewing", {
            {"worker-1", L"Worker 1", "worker", "working", {}},
            {"worker-2", L"Worker 2", "worker", "waiting", {}},
        }},
        {"fenrus", L"Fenrus", "leader", "reviewing", {}},
    };
    shell.selected_agent_id_ = "fenrus";
    shell.selected_terminal_agent_id_ = "fenrus";
    shell.terminal_selection_source_ = team_app::ConsoleShell::TerminalSelectionSource::Auto;
    shell.terminal_execution_autofocus_done_ = false;

    team_app::WorkflowDelegate& delegate = shell;
    delegate.onTerminalAgentRouted("worker-1");

    EXPECT_EQ(shell.selected_agent_id_, "worker-1");
    EXPECT_EQ(shell.selected_terminal_agent_id_, "worker-1");
    EXPECT_TRUE(shell.terminal_execution_autofocus_done_);
}

TEST(ConsoleShellTest, TerminalRoutingPreservesManualSelectionAfterUserOverride) {
    team_app::ConsoleShell shell(std::make_unique<NullRuntimeHost>());

    shell.wf_->tree_agents = {
        {"erasmus", L"Erasmus", "leader", "reviewing", {
            {"worker-1", L"Worker 1", "worker", "working", {}},
            {"worker-2", L"Worker 2", "worker", "waiting", {}},
        }},
        {"fenrus", L"Fenrus", "leader", "reviewing", {}},
    };
    shell.selected_agent_id_ = "worker-2";
    shell.selected_terminal_agent_id_ = "worker-2";
    shell.processCommand("select worker-2");

    team_app::WorkflowDelegate& delegate = shell;
    delegate.onTerminalAgentRouted("worker-1");

    EXPECT_EQ(shell.selected_agent_id_, "worker-2");
    EXPECT_EQ(shell.selected_terminal_agent_id_, "worker-2");
    EXPECT_EQ(shell.terminal_selection_source_,
              team_app::ConsoleShell::TerminalSelectionSource::Manual);
}

TEST(ConsoleShellTest, DispatchTerminalInputUsesSendInputForLegacyPipeSessions) {
    auto host = std::make_unique<RecordingRestoreHost>();
    RecordingRestoreHost* host_ptr = host.get();
    team_app::ConsoleShell shell(std::move(host));

    auto opened = host_ptr->createSession({
        .id = "worker-1-session",
        .role = "worker",
        .label = L"Worker 1",
        .launch_profile = {},
        .initial_prompt = {},
        .working_directory = "C:\\repo",
    });
    ASSERT_NE(opened.session, nullptr);
    auto* session = dynamic_cast<RecordingRestoreSession*>(opened.session);
    ASSERT_NE(session, nullptr);
    session->setTransport(team_app::runtime::SessionTransport::LegacyPipe);

    EXPECT_TRUE(shell.dispatchTerminalInputForTesting("worker-1", "/plan"));
    EXPECT_EQ(session->sendInputCalls(), 1);
    EXPECT_EQ(session->lastSentInput(), "/plan");
    EXPECT_EQ(session->queuePromptCalls(), 0);
}

TEST(ConsoleShellTest, DispatchTerminalInputQueuesPromptForExecSessions) {
    auto host = std::make_unique<RecordingRestoreHost>();
    RecordingRestoreHost* host_ptr = host.get();
    team_app::ConsoleShell shell(std::move(host));

    auto opened = host_ptr->createSession({
        .id = "worker-1-session",
        .role = "worker",
        .label = L"Worker 1",
        .launch_profile = {},
        .initial_prompt = {},
        .working_directory = "C:\\repo",
    });
    ASSERT_NE(opened.session, nullptr);
    auto* session = dynamic_cast<RecordingRestoreSession*>(opened.session);
    ASSERT_NE(session, nullptr);
    session->setTransport(team_app::runtime::SessionTransport::StreamJson);

    EXPECT_TRUE(shell.dispatchTerminalInputForTesting("worker-1", "go on"));
    EXPECT_EQ(session->sendInputCalls(), 0);
    EXPECT_EQ(session->queuePromptCalls(), 1);
    EXPECT_EQ(session->lastQueuedPrompt(), "go on");
}

TEST(ConsoleShellTest, SendTerminalForAutomationRecordsLastActionInSnapshot) {
    auto host = std::make_unique<RecordingRestoreHost>();
    RecordingRestoreHost* host_ptr = host.get();
    team_app::ConsoleShell shell(std::move(host));

    shell.wf_->tree_agents = {
        {"worker-1", L"Worker 1", "worker", "working", {}},
    };
    auto opened = host_ptr->createSession({
        .id = "worker-1-session",
        .role = "worker",
        .label = L"Worker 1",
        .launch_profile = {},
        .initial_prompt = {},
        .working_directory = "C:\\repo",
    });
    ASSERT_NE(opened.session, nullptr);
    auto* session = dynamic_cast<RecordingRestoreSession*>(opened.session);
    ASSERT_NE(session, nullptr);
    session->setTransport(team_app::runtime::SessionTransport::StreamJson);

    team_app::AutomationController::Delegate& automation_delegate = shell;
    automation_delegate.sendTerminalForAutomation("worker-1", "go on");

    const auto snapshot = nlohmann::json::parse(automation_delegate.buildSnapshotJson());
    ASSERT_TRUE(snapshot.contains("managed_terminal_by_agent"));
    ASSERT_TRUE(snapshot["managed_terminal_by_agent"].contains("worker-1"));
    const auto& entry = snapshot["managed_terminal_by_agent"]["worker-1"];
    ASSERT_TRUE(entry.contains("last_terminal_action"));
    EXPECT_EQ(entry["last_terminal_action"].value("actor", std::string{}), "automation");
    EXPECT_EQ(entry["last_terminal_action"].value("mode", std::string{}), "queued_turn");
    EXPECT_EQ(entry["last_terminal_action"].value("text", std::string{}), "go on");
    EXPECT_EQ(entry["last_terminal_action"].value("result", std::string{}), "queued");
    EXPECT_EQ(entry.value("last_terminal_action_summary", std::string{}),
              "automation via queued_turn => queued | go on");
}

TEST(ConsoleShellTest, OversightPromptIncludesManagedTerminalLastActionSummary) {
    auto host = std::make_unique<RecordingRestoreHost>();
    RecordingRestoreHost* host_ptr = host.get();
    team_app::ConsoleShell shell(std::move(host));

    shell.wf_->phase = team_app::Phase::Execution;
    shell.wf_->run_mode = team_app::TeamRunMode::Full;
    shell.wf_->current_task_utf8 = "Inspect worker execution and redirect drift quickly.";
    shell.wf_->tree_agents = {
        {
            .id = "erasmus",
            .label = L"Erasmus",
            .role = "leader",
            .status = "supervising",
            .children = {{
                .id = "worker-1",
                .label = L"Worker 1",
                .role = "worker",
                .status = "working",
            }},
        },
        {
            .id = "fenrus",
            .label = L"Fenrus",
            .role = "leader",
            .status = "supervising",
        },
    };
    shell.wf_->worker_subplan_states["worker-1"] = team_app::WorkerSubplanState{};
    auto opened = host_ptr->createSession({
        .id = "worker-1-session",
        .role = "worker",
        .label = L"Worker 1",
        .launch_profile = {},
        .initial_prompt = {},
        .working_directory = "C:\\repo",
    });
    ASSERT_NE(opened.session, nullptr);
    auto* session = dynamic_cast<RecordingRestoreSession*>(opened.session);
    ASSERT_NE(session, nullptr);
    session->setTransport(team_app::runtime::SessionTransport::LegacyPipe);

    team_app::AutomationController::Delegate& automation_delegate = shell;
    team_app::WorkflowDelegate& workflow_delegate = shell;
    automation_delegate.sendTerminalForAutomation("worker-1", "/plan");

    const std::string prompt = workflow_delegate.buildOversightPromptFor("erasmus");
    EXPECT_NE(prompt.find("managed_terminal_mode: Live terminal"), std::string::npos);
    EXPECT_NE(prompt.find("managed_terminal_last_action: automation via stdin => sent | /plan"),
              std::string::npos);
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
    EXPECT_EQ(shell.wf_->current_task_utf8, "Improve Team App task processing.");
    EXPECT_EQ(shell.wf_->target_project_path, "C:\\Users\\Oleh\\Documents\\GitHub\\OpenMythos");
    EXPECT_TRUE(shell.wf_->active_plan_draft.has_value());
    EXPECT_FALSE(shell.wf_->review_gates.empty());
    EXPECT_EQ(shell.wf_->phase, team_app::Phase::Planning);
    ASSERT_NE(team_app::findTreeAgent(shell.wf_->tree_agents, "erasmus"), nullptr);
    EXPECT_EQ(team_app::findTreeAgent(shell.wf_->tree_agents, "erasmus")->status, "paused");

    std::filesystem::remove_all(temp_root, ec);
}

TEST(ConsoleShellTest, RestoreSessionFromPathReplaysSavedRuntimeSessions) {
    auto host = std::make_unique<RecordingRestoreHost>();
    RecordingRestoreHost* host_ptr = host.get();
    team_app::ConsoleShell shell(std::move(host));

    std::filesystem::path temp_root =
        std::filesystem::temp_directory_path() / "wizard_team_app_console_restore_runtime_test";
    std::error_code ec;
    std::filesystem::remove_all(temp_root, ec);
    std::filesystem::create_directories(temp_root, ec);
    ASSERT_FALSE(ec);

    const std::filesystem::path state_path = temp_root / "session_restore.json";
    const nlohmann::json state = {
        {"session_id", "archived-runtime-session"},
        {"session_title", "Archived runtime session"},
        {"current_task", "Review OpenMythos in two worker lanes."},
        {"target_project_path", "C:\\Users\\Oleh\\Documents\\GitHub\\OpenMythos"},
        {"phase", "execution"},
        {"team_mode", "full"},
        {"workers_launched", true},
        {"active_worker_count", 2},
        {"tree_agents", nlohmann::json::array({
            {
                {"id", "erasmus"},
                {"label", "Erasmus"},
                {"role", "leader"},
                {"status", "supervising"},
                {"children", nlohmann::json::array({
                    {
                        {"id", "worker-1"},
                        {"label", "Worker 1"},
                        {"role", "worker"},
                        {"status", "working"},
                        {"children", nlohmann::json::array()},
                    },
                    {
                        {"id", "worker-2"},
                        {"label", "Worker 2"},
                        {"role", "worker"},
                        {"status", "working"},
                        {"children", nlohmann::json::array()},
                    }
                })}
            },
            {
                {"id", "fenrus"},
                {"label", "Fenrus"},
                {"role", "leader"},
                {"status", "supervising"},
                {"children", nlohmann::json::array()},
            }
        })},
        {"processes", nlohmann::json::array({
            {
                {"id", "worker-1-session"},
                {"role", "worker"},
                {"label", "Worker 1"},
                {"working_directory", "C:\\Users\\Oleh\\Documents\\GitHub\\OpenMythos"},
                {"current_run_task", {
                    {"prompt", "Do worker 1 work"},
                    {"tag", "worker-1-task-1"}
                }}
            },
            {
                {"id", "worker-2-session"},
                {"role", "worker"},
                {"label", "Worker 2"},
                {"working_directory", "C:\\Users\\Oleh\\Documents\\GitHub\\OpenMythos"},
                {"current_run_task", {
                    {"prompt", "Do worker 2 work"},
                    {"tag", "worker-2-task-1"}
                }}
            }
        })}
    };
    std::ofstream out(state_path);
    out << state.dump(2);
    out.close();

    shell.processCommand("restore " + state_path.string());
    ASSERT_EQ(host_ptr->restored_states.size(), 2u);
    EXPECT_EQ(host_ptr->restored_states[0].value("id", std::string{}), "worker-1-session");
    EXPECT_EQ(host_ptr->restored_states[1].value("id", std::string{}), "worker-2-session");

    std::filesystem::remove_all(temp_root, ec);
}

TEST(ConsoleShellTest, RestoreSessionFromPathClearsPreviouslyLiveRuntimeSessionsBeforeReplay) {
    auto host = std::make_unique<RecordingRestoreHost>();
    RecordingRestoreHost* host_ptr = host.get();
    team_app::ConsoleShell shell(std::move(host));

    team_app::runtime::SessionCreateRequest stale_request;
    stale_request.id = "worker-2";
    stale_request.role = "worker";
    stale_request.working_directory = "C:\\Users\\Oleh\\Documents\\GitHub\\SlavaTask";
    auto stale_opened = host_ptr->createSession(stale_request);
    ASSERT_NE(stale_opened.session, nullptr);
    ASSERT_NE(host_ptr->findLatestSessionByPrefix("worker-2"), nullptr);

    std::filesystem::path temp_root =
        std::filesystem::temp_directory_path() / "wizard_team_app_console_restore_clears_stale_sessions_test";
    std::error_code ec;
    std::filesystem::remove_all(temp_root, ec);
    std::filesystem::create_directories(temp_root, ec);
    ASSERT_FALSE(ec);

    const std::filesystem::path state_path = temp_root / "session_restore.json";
    const nlohmann::json state = {
        {"session_id", "serial-runtime-session"},
        {"session_title", "Serial runtime session"},
        {"current_task", "Review Serial GUI behavior."},
        {"target_project_path", "C:\\Users\\Oleh\\Documents\\GitHub\\Serial_to_Google_Doc_topdown"},
        {"phase", "execution"},
        {"team_mode", "full"},
        {"workers_launched", true},
        {"active_worker_count", 1},
        {"tree_agents", nlohmann::json::array({
            {
                {"id", "erasmus"},
                {"label", "Erasmus"},
                {"role", "leader"},
                {"status", "supervising"},
                {"children", nlohmann::json::array({
                    {
                        {"id", "worker-1"},
                        {"label", "Worker 1"},
                        {"role", "worker"},
                        {"status", "working"},
                        {"children", nlohmann::json::array()},
                    }
                })}
            },
            {
                {"id", "fenrus"},
                {"label", "Fenrus"},
                {"role", "leader"},
                {"status", "supervising"},
                {"children", nlohmann::json::array()},
            }
        })},
        {"processes", nlohmann::json::array({
            {
                {"id", "worker-1-session"},
                {"role", "worker"},
                {"label", "Worker 1"},
                {"working_directory", "C:\\Users\\Oleh\\Documents\\GitHub\\Serial_to_Google_Doc_topdown"},
                {"current_run_task", {
                    {"prompt", "Do Serial worker work"},
                    {"tag", "worker-1-task-1"}
                }}
            }
        })}
    };
    std::ofstream out(state_path);
    out << state.dump(2);
    out.close();

    shell.processCommand("restore " + state_path.string());

    ASSERT_EQ(host_ptr->restored_states.size(), 1u);
    EXPECT_EQ(host_ptr->restored_states[0].value("id", std::string{}), "worker-1-session");
    EXPECT_EQ(host_ptr->allSessions().size(), 1u);
    EXPECT_EQ(host_ptr->findLatestSessionByPrefix("worker-2"), nullptr);
    auto* serial_session = host_ptr->findLatestSessionByPrefix("worker-1");
    ASSERT_NE(serial_session, nullptr);
    EXPECT_EQ(serial_session->snapshot().working_directory,
              "C:\\Users\\Oleh\\Documents\\GitHub\\Serial_to_Google_Doc_topdown");

    std::filesystem::remove_all(temp_root, ec);
}

TEST(ConsoleShellTest, RestoreSessionFromPathResumesPendingAgentsWithTreeRoles) {
    auto host = std::make_unique<RecordingRestoreHost>();
    RecordingRestoreHost* host_ptr = host.get();
    team_app::ConsoleShell shell(std::move(host));

    std::filesystem::path temp_root =
        std::filesystem::temp_directory_path() / "wizard_team_app_console_restore_resume_roles_test";
    std::error_code ec;
    std::filesystem::remove_all(temp_root, ec);
    std::filesystem::create_directories(temp_root, ec);
    ASSERT_FALSE(ec);

    const std::filesystem::path state_path = temp_root / "session_restore.json";
    const nlohmann::json state = {
        {"session_id", "archived-resume-roles"},
        {"session_title", "Archived resume roles"},
        {"current_task", "Resume leader and worker turns."},
        {"target_project_path", "C:\\Users\\Oleh\\Documents\\GitHub\\OpenMythos"},
        {"phase", "execution"},
        {"team_mode", "full"},
        {"workers_launched", true},
        {"active_worker_count", 1},
        {"tree_agents", nlohmann::json::array({
            {
                {"id", "erasmus"},
                {"label", "Erasmus"},
                {"role", "leader"},
                {"status", "supervising"},
                {"children", nlohmann::json::array({
                    {
                        {"id", "worker-1"},
                        {"label", "Worker 1"},
                        {"role", "worker"},
                        {"status", "paused"},
                        {"children", nlohmann::json::array()},
                    }
                })},
            },
            {
                {"id", "fenrus"},
                {"label", "Fenrus"},
                {"role", "leader"},
                {"status", "supervising"},
                {"children", nlohmann::json::array()},
            }
        })},
        {"pending_agent_resumes", {
            {"erasmus", {
                {"prompt", "Resume Erasmus review"},
                {"tag", "oversight-1"},
                {"automatic_retry", true},
            }},
            {"worker-1", {
                {"prompt", "Resume worker task"},
                {"tag", "worker-1-task-1"},
                {"automatic_retry", true},
            }},
        }},
    };
    std::ofstream out(state_path);
    out << state.dump(2);
    out.close();

    shell.processCommand("restore " + state_path.string());

    ASSERT_EQ(host_ptr->created_states.size(), 1u);
    EXPECT_EQ(host_ptr->created_states[0].value("id", std::string{}), "worker-1");
    EXPECT_EQ(host_ptr->created_states[0].value("role", std::string{}), "worker");
    EXPECT_TRUE(shell.wf_->pending_agent_resumes.empty());

    std::filesystem::remove_all(temp_root, ec);
}

TEST(ConsoleShellTest, RunCommandExecutesRealCommandForEnvironmentService) {
    team_app::ConsoleShell shell(std::make_unique<NullRuntimeHost>());
    team_app::EnvironmentService::Delegate& delegate = shell;

    const CommandResult result = delegate.runCommand(
        {"cmd.exe", "/d", "/c", "echo console-shell-command-ok"},
        std::filesystem::temp_directory_path().string(),
        5000);

    EXPECT_TRUE(result.success);
    EXPECT_FALSE(result.timed_out);
    EXPECT_EQ(result.exit_code, 0);
    EXPECT_NE(result.stdout_output.find("console-shell-command-ok"), std::string::npos);
    EXPECT_TRUE(result.stderr_output.empty());
}

TEST(ConsoleShellTest, RunOversightDispatchesNonEmptyLeaderPromptInExecution) {
    auto host = std::make_unique<RecordingRestoreHost>();
    RecordingRestoreHost* host_ptr = host.get();
    team_app::ConsoleShell shell(std::move(host));

    shell.wf_->phase = team_app::Phase::Execution;
    shell.wf_->run_mode = team_app::TeamRunMode::Full;
    shell.wf_->current_task_utf8 = "Inspect worker execution and redirect drift quickly.";
    shell.wf_->target_project_path = "C:\\repo\\team";
    shell.wf_->tree_agents = {
        {
            .id = "erasmus",
            .label = L"Erasmus",
            .role = "leader",
            .status = "supervising",
            .children = {
                {
                    .id = "worker-1",
                    .label = L"Worker 1",
                    .role = "worker",
                    .status = "working",
                },
                {
                    .id = "worker-2",
                    .label = L"Worker 2",
                    .role = "worker",
                    .status = "planning",
                },
            },
        },
        {
            .id = "fenrus",
            .label = L"Fenrus",
            .role = "leader",
            .status = "supervising",
        },
    };
    shell.wf_->worker_subplan_states["worker-1"].plan = "Implement the runtime checkpoint writer.";
    shell.wf_->worker_subplan_states["worker-1"].subworkers_launched = false;
    shell.wf_->worker_subplan_states["worker-1"].review_round = 2;
    shell.wf_->last_completed_response["worker-1"] = "Worker progress transcript";
    shell.wf_->fenrus_history = "Fenrus peer review notes";
    shell.ctrl_.markRelevantSupervisorsDirty("worker-1");

    EXPECT_TRUE(shell.ctrl_.runOversight(true));

    ASSERT_FALSE(host_ptr->created_states.empty());
    const std::string supervisor_id = host_ptr->created_states.front().value("id", std::string{});
    EXPECT_TRUE(supervisor_id == "erasmus" || supervisor_id == "fenrus");
    auto sessions = host_ptr->allSessions();
    ASSERT_FALSE(sessions.empty());
    auto* session = dynamic_cast<RecordingRestoreSession*>(sessions.front());
    ASSERT_NE(session, nullptr);
    const nlohmann::json state = session->snapshotState();
    ASSERT_TRUE(state.contains("queued_tasks"));
    ASSERT_TRUE(state["queued_tasks"].is_array());
    ASSERT_FALSE(state["queued_tasks"].empty());
    const std::string prompt = state["queued_tasks"][0].value("prompt", std::string{});
    const std::string tag = state["queued_tasks"][0].value("tag", std::string{});

    EXPECT_FALSE(prompt.empty());
    EXPECT_TRUE(team_app::startsWith(tag, "oversight-erasmus"));
    EXPECT_NE(prompt.find("You are Erasmus supervising a live Wizard Team App run."), std::string::npos);
    EXPECT_NE(prompt.find("worker-1: CONTINUE"), std::string::npos);
    EXPECT_NE(prompt.find("worker-2: REDIRECT | <replacement instruction>"), std::string::npos);
    EXPECT_NE(prompt.find("LEADER_NOTE | <short corrective note for Fenrus>"), std::string::npos);
    EXPECT_NE(prompt.find("Current supervisee state:"), std::string::npos);
    EXPECT_NE(prompt.find("recent_transcript:\nWorker progress transcript"), std::string::npos);
    EXPECT_NE(prompt.find("Fenrus peer review notes"), std::string::npos);
}

TEST(ConsoleShellTest, RestoreSessionFromPathKeepsSavedTerminalSelectionDuringAutoResume) {
    auto host = std::make_unique<RecordingRestoreHost>();
    team_app::ConsoleShell shell(std::move(host));

    std::filesystem::path temp_root =
        std::filesystem::temp_directory_path() / "wizard_team_app_console_restore_terminal_selection_test";
    std::error_code ec;
    std::filesystem::remove_all(temp_root, ec);
    std::filesystem::create_directories(temp_root, ec);
    ASSERT_FALSE(ec);

    const std::filesystem::path state_path = temp_root / "session_restore.json";
    const nlohmann::json state = {
        {"session_id", "archived-terminal-selection"},
        {"session_title", "Archived terminal selection"},
        {"current_task", "Restore execution focus without stealing the selected terminal."},
        {"target_project_path", "C:\\Users\\Oleh\\Documents\\GitHub\\OpenMythos"},
        {"phase", "execution"},
        {"team_mode", "full"},
        {"workers_launched", true},
        {"active_worker_count", 2},
        {"selected_agent_id", "fenrus"},
        {"selected_terminal_agent_id", "fenrus"},
        {"tree_agents", nlohmann::json::array({
            {
                {"id", "erasmus"},
                {"label", "Erasmus"},
                {"role", "leader"},
                {"status", "supervising"},
                {"children", nlohmann::json::array({
                    {
                        {"id", "worker-1"},
                        {"label", "Worker 1"},
                        {"role", "worker"},
                        {"status", "waiting"},
                        {"children", nlohmann::json::array()},
                    },
                    {
                        {"id", "worker-2"},
                        {"label", "Worker 2"},
                        {"role", "worker"},
                        {"status", "reviewing"},
                        {"children", nlohmann::json::array()},
                    }
                })},
            },
            {
                {"id", "fenrus"},
                {"label", "Fenrus"},
                {"role", "leader"},
                {"status", "supervising"},
                {"children", nlohmann::json::array()},
            }
        })},
        {"pending_agent_resumes", {
            {"worker-1", {
                {"prompt", "Resume worker 1 task"},
                {"tag", "worker-1-task-1"},
                {"automatic_retry", true},
            }},
            {"worker-2", {
                {"prompt", "Resume worker 2 review"},
                {"tag", "worker-2-task-1"},
                {"automatic_retry", true},
            }},
        }},
    };
    std::ofstream out(state_path);
    out << state.dump(2);
    out.close();

    shell.processCommand("restore " + state_path.string());

    EXPECT_EQ(shell.selected_agent_id_, "fenrus");
    EXPECT_EQ(shell.selected_terminal_agent_id_, "fenrus");

    std::filesystem::remove_all(temp_root, ec);
}

TEST(ConsoleShellTest, RestoreSessionFromPathReopensAmbiguousCompletedValidationIntoRework) {
    auto host = std::make_unique<RecordingRestoreHost>();
    RecordingRestoreHost* host_ptr = host.get();
    team_app::ConsoleShell shell(std::move(host));

    std::filesystem::path temp_root =
        std::filesystem::temp_directory_path() / "wizard_team_app_console_restore_reopen_validation_test";
    std::error_code ec;
    std::filesystem::remove_all(temp_root, ec);
    std::filesystem::create_directories(temp_root, ec);
    ASSERT_FALSE(ec);

    const std::filesystem::path state_path = temp_root / "session_restore.json";
    const nlohmann::json state = {
        {"session_id", "archived-ambiguous-complete"},
        {"session_title", "Archived ambiguous complete"},
        {"current_task", "Reopen the archived run when validation never returned a pass verdict."},
        {"target_project_path", "C:\\Users\\Oleh\\Documents\\GitHub\\OpenMythos"},
        {"phase", "complete"},
        {"team_mode", "simple"},
        {"simple_execution_agent", "erasmus"},
        {"simple_supervisor_agent", "fenrus"},
        {"synthesis_agent_id", "erasmus"},
        {"validation_agent_id", "fenrus"},
        {"last_completed_response", {
            {"erasmus", "Executor draft that still needs revision."},
            {"fenrus",
             "Using `review-to-findings` for this turn because the task is to validate a repo-grounded assessment.\n"
             "The produced artifacts are still incomplete and need a rework pass before the run can finish."},
        }},
        {"tree_agents", nlohmann::json::array({
            {
                {"id", "erasmus"},
                {"label", "Erasmus"},
                {"role", "leader"},
                {"status", "complete"},
                {"children", nlohmann::json::array()},
            },
            {
                {"id", "fenrus"},
                {"label", "Fenrus"},
                {"role", "leader"},
                {"status", "complete"},
                {"children", nlohmann::json::array()},
            },
        })},
    };
    std::ofstream out(state_path);
    out << state.dump(2);
    out.close();

    shell.processCommand("restore " + state_path.string());

    ASSERT_EQ(host_ptr->created_states.size(), 1u);
    EXPECT_EQ(host_ptr->created_states[0].value("id", std::string{}), "erasmus");
    EXPECT_EQ(host_ptr->created_states[0].value("role", std::string{}), "leader");
    EXPECT_EQ(shell.wf_->phase, team_app::Phase::Execution);
    EXPECT_TRUE(team_app::trimCopy(shell.wf_->validation_result).empty());
    ASSERT_TRUE(shell.wf_->pending_agent_resumes.empty());

    std::filesystem::remove_all(temp_root, ec);
}

TEST(ConsoleShellTest, RestoreSessionFromPathReopensCompletedValidationResultWithoutExplicitPassVerdict) {
    auto host = std::make_unique<RecordingRestoreHost>();
    RecordingRestoreHost* host_ptr = host.get();
    team_app::ConsoleShell shell(std::move(host));

    std::filesystem::path temp_root =
        std::filesystem::temp_directory_path() / "wizard_team_app_console_restore_validation_result_reopen_test";
    std::error_code ec;
    std::filesystem::remove_all(temp_root, ec);
    std::filesystem::create_directories(temp_root, ec);
    ASSERT_FALSE(ec);

    const std::filesystem::path state_path = temp_root / "session_restore.json";
    const nlohmann::json state = {
        {"session_id", "archived-complete-validation-result"},
        {"session_title", "Archived complete validation result"},
        {"current_task", "Reopen the archived run when stored validation text never returned an explicit pass verdict."},
        {"target_project_path", "C:\\Users\\Oleh\\Documents\\GitHub\\OpenMythos"},
        {"phase", "complete"},
        {"team_mode", "simple"},
        {"simple_execution_agent", "erasmus"},
        {"simple_supervisor_agent", "fenrus"},
        {"synthesis_agent_id", "erasmus"},
        {"validation_agent_id", "fenrus"},
        {"synthesis_result", "Executor draft that still needs revision."},
        {"validation_result",
         "Using `review-to-findings` for this turn because the task is to validate a repo-grounded assessment.\n"
         "The produced artifacts are still incomplete and need a rework pass before the run can finish.\n"
         "FOLLOW_UP: NONE"},
        {"last_completed_response", {
            {"erasmus", "Executor draft that still needs revision."},
            {"fenrus",
             "Using `review-to-findings` for this turn because the task is to validate a repo-grounded assessment.\n"
             "The produced artifacts are still incomplete and need a rework pass before the run can finish."},
        }},
        {"tree_agents", nlohmann::json::array({
            {
                {"id", "erasmus"},
                {"label", "Erasmus"},
                {"role", "leader"},
                {"status", "complete"},
                {"children", nlohmann::json::array()},
            },
            {
                {"id", "fenrus"},
                {"label", "Fenrus"},
                {"role", "leader"},
                {"status", "complete"},
                {"children", nlohmann::json::array()},
            },
        })},
    };
    std::ofstream out(state_path);
    out << state.dump(2);
    out.close();

    shell.processCommand("restore " + state_path.string());

    ASSERT_EQ(host_ptr->created_states.size(), 1u);
    EXPECT_EQ(host_ptr->created_states[0].value("id", std::string{}), "erasmus");
    EXPECT_EQ(host_ptr->created_states[0].value("role", std::string{}), "leader");
    EXPECT_EQ(shell.wf_->phase, team_app::Phase::Execution);
    EXPECT_TRUE(team_app::trimCopy(shell.wf_->validation_result).empty());
    EXPECT_TRUE(shell.wf_->pending_agent_resumes.empty());

    std::filesystem::remove_all(temp_root, ec);
}

TEST(ConsoleShellTest, AutomaticResumeSkipsManualPendingResumes) {
    auto host = std::make_unique<RecordingRestoreHost>();
    RecordingRestoreHost* host_ptr = host.get();
    team_app::ConsoleShell shell(std::move(host));

    shell.wf_->target_project_path = "C:\\Users\\Oleh\\Documents\\GitHub\\OpenMythos";
    shell.wf_->network_available = true;
    shell.wf_->tree_agents = {
        {
            "erasmus",
            L"Erasmus",
            "leader",
            "paused",
            {
                {
                    "worker-1",
                    L"Worker 1",
                    "worker",
                    "paused",
                    {},
                },
            },
        },
    };
    shell.wf_->pending_agent_resumes["erasmus"] = team_app::PendingResume{
        .prompt = "Resume leader manual retry",
        .tag = "erasmus-task-1",
        .detail = "Waiting for manual resume after restore",
        .automatic_retry = false,
    };
    shell.wf_->pending_agent_resumes["worker-1"] = team_app::PendingResume{
        .prompt = "Resume worker automatic retry",
        .tag = "worker-1-task-1",
        .detail = "Retry worker task automatically",
        .automatic_retry = true,
    };

    team_app::WorkflowDelegate& delegate = shell;
    delegate.requestResumePendingAgentPrompts("System", true);

    ASSERT_EQ(host_ptr->created_states.size(), 1u);
    EXPECT_EQ(host_ptr->created_states.front().value("id", std::string{}), "worker-1");
    EXPECT_EQ(host_ptr->created_states.front().value("role", std::string{}), "worker");
    ASSERT_TRUE(shell.wf_->pending_agent_resumes.contains("erasmus"));
    EXPECT_FALSE(shell.wf_->pending_agent_resumes.at("erasmus").automatic_retry);
    EXPECT_FALSE(shell.wf_->pending_agent_resumes.contains("worker-1"));
}

TEST(ConsoleShellTest, ManualResumeDispatchUsesLeaderRoleFromWorkflowTree) {
    auto host = std::make_unique<RecordingRestoreHost>();
    RecordingRestoreHost* host_ptr = host.get();
    team_app::ConsoleShell shell(std::move(host));

    shell.wf_->target_project_path = "C:\\Users\\Oleh\\Documents\\GitHub\\OpenMythos";
    shell.wf_->network_available = true;
    shell.wf_->tree_agents = {
        {
            "erasmus",
            L"Erasmus",
            "leader",
            "paused",
            {},
        },
    };
    shell.wf_->pending_agent_resumes["erasmus"] = team_app::PendingResume{
        .prompt = "Resume leader manual retry",
        .tag = "erasmus-task-1",
        .detail = "Waiting for manual resume after restore",
        .automatic_retry = false,
    };

    team_app::WorkflowDelegate& delegate = shell;
    delegate.requestResumePendingAgentPrompts("User", false);

    ASSERT_EQ(host_ptr->created_states.size(), 1u);
    EXPECT_EQ(host_ptr->created_states.front().value("id", std::string{}), "erasmus");
    EXPECT_EQ(host_ptr->created_states.front().value("role", std::string{}), "leader");
    EXPECT_TRUE(shell.wf_->pending_agent_resumes.empty());
}

TEST(ConsoleShellTest, AutomaticResumeUsesRestoredQueueForInertSessionBeforeQueueingPrompt) {
    auto host = std::make_unique<RecordingRestoreHost>();
    RecordingRestoreHost* host_ptr = host.get();
    team_app::ConsoleShell shell(std::move(host));

    shell.wf_->target_project_path = "C:\\Users\\Oleh\\Documents\\GitHub\\OpenMythos";
    shell.wf_->network_available = true;
    shell.wf_->tree_agents = {
        {"fenrus", L"Fenrus", "leader", "paused", {}},
    };
    shell.wf_->pending_agent_resumes["fenrus"] = team_app::PendingResume{
        .prompt = "Resume restored review",
        .tag = "fenrus-review-1",
        .detail = "Restore and continue this step.",
        .automatic_retry = true,
    };

    team_app::runtime::SessionCreateRequest request;
    request.id = "fenrus";
    request.role = "leader";
    request.working_directory = shell.wf_->target_project_path;
    auto opened = host_ptr->createSession(request);
    ASSERT_NE(opened.session, nullptr);
    auto* session = host_ptr->findRecordingSessionByPrefix("fenrus");
    ASSERT_NE(session, nullptr);
    session->setHasLiveProcess(false);
    session->setAwaitingResponse(false);
    session->setQueuePromptResult(false);
    session->setResumeRestoredQueueResult(true);

    team_app::WorkflowDelegate& delegate = shell;
    delegate.requestResumePendingAgentPrompts("System", true);

    EXPECT_TRUE(shell.wf_->pending_agent_resumes.empty());
    EXPECT_TRUE(session->hasLiveProcess());
    EXPECT_TRUE(session->awaitingResponse());
}

TEST(ConsoleShellTest, PendingResumeWithoutRuntimeSessionCountsAsActiveTurn) {
    team_app::ConsoleShell shell(std::make_unique<NullRuntimeHost>());

    shell.wf_->pending_agent_resumes["erasmus"] = team_app::PendingResume{
        .prompt = "Resume failed launcher",
        .tag = "erasmus-plan",
        .detail = "Gemini startup could not complete",
        .automatic_retry = true,
    };

    const team_app::WorkflowDelegate& delegate = shell;
    EXPECT_TRUE(delegate.agentHasActiveOrPendingTurn("erasmus"));
}

TEST(ConsoleShellTest, StartupProfileSyncDoesNotDemoteActiveTinyPromptFromAgentMode) {
    team_app::ConsoleShell shell(std::make_unique<NullRuntimeHost>());

    shell.wf_->phase = team_app::Phase::Planning;
    shell.wf_->current_task_utf8 = "Hi";
    shell.wf_->run_mode = team_app::TeamRunMode::Agent;

    nlohmann::json response;
    std::string error_code;
    std::string error_message;
    team_app::AutomationController::Delegate& delegate = shell;
    ASSERT_TRUE(delegate.setStartupProfileForAutomation(
        {
            {"team_mode", "simple"},
            {"launcher_preset", "gemini"},
            {"dangerous_mode", true},
        },
        response,
        error_code,
        error_message));

    EXPECT_EQ(shell.wf_->run_mode, team_app::TeamRunMode::Agent);
}

TEST(ConsoleShellTest, RestoreSessionFromPathRepairsWorkflowEvenWithInertRestoredRuntimeSessions) {
    auto host = std::make_unique<RecordingRestoreHost>();
    RecordingRestoreHost* host_ptr = host.get();
    team_app::ConsoleShell shell(std::move(host));

    std::filesystem::path temp_root =
        std::filesystem::temp_directory_path() / "wizard_team_app_console_restore_repair_test";
    std::error_code ec;
    std::filesystem::remove_all(temp_root, ec);
    std::filesystem::create_directories(temp_root, ec);
    ASSERT_FALSE(ec);

    const std::filesystem::path state_path = temp_root / "session_restore.json";
    const nlohmann::json state = {
        {"session_id", "archived-review-session"},
        {"session_title", "Archived review session"},
        {"current_task", "Review worker output after restore."},
        {"target_project_path", "C:\\Users\\Oleh\\Documents\\GitHub\\OpenMythos"},
        {"phase", "execution"},
        {"team_mode", "full"},
        {"workers_launched", true},
        {"active_worker_count", 1},
        {"tree_agents", nlohmann::json::array({
            {
                {"id", "erasmus"},
                {"label", "Erasmus"},
                {"role", "leader"},
                {"status", "supervising"},
                {"children", nlohmann::json::array({
                    {
                        {"id", "worker-1"},
                        {"label", "Worker 1"},
                        {"role", "worker"},
                        {"status", "reviewing"},
                        {"children", nlohmann::json::array()},
                    }
                })}
            },
            {
                {"id", "fenrus"},
                {"label", "Fenrus"},
                {"role", "leader"},
                {"status", "supervising"},
                {"children", nlohmann::json::array()},
            }
        })},
        {"last_completed_response", {
            {"worker-1", "Completed worker output"}
        }},
        {"completion_review_states", {
            {"worker-1", {
                {"active_review_round", 1},
                {"primary_review", ""},
                {"primary_review_complete", false},
                {"primary_reviewer", "fenrus"},
                {"primary_wants_revision", false},
                {"review_round", 0},
                {"secondary_review", ""},
                {"secondary_review_complete", false},
                {"secondary_reviewer", ""},
                {"secondary_wants_revision", false}
            }}
        }},
        {"review_gates", {
            {"review-gate-1", {
                {"id", "review-gate-1"},
                {"scope_id", "task-1"},
                {"stage", "completion"},
                {"blocking_reviewer", "fenrus"},
                {"decision", "pending"},
                {"decision_complete", false},
                {"active", true}
            }}
        }},
        {"processes", nlohmann::json::array({
            {
                {"id", "fenrus"},
                {"role", "leader"},
                {"label", "Fenrus"},
                {"working_directory", "C:\\Users\\Oleh\\Documents\\GitHub\\OpenMythos"}
            }
        })}
    };
    std::ofstream out(state_path);
    out << state.dump(2);
    out.close();

    shell.processCommand("restore " + state_path.string());

    ASSERT_EQ(host_ptr->restored_states.size(), 0u);
    auto* fenrus = host_ptr->findLatestSessionByPrefix("fenrus");
    ASSERT_NE(fenrus, nullptr);
    const auto fenrus_state = fenrus->snapshotState();
    ASSERT_TRUE(fenrus_state.contains("queued_tasks"));
    ASSERT_TRUE(fenrus_state["queued_tasks"].is_array());
    ASSERT_EQ(fenrus_state["queued_tasks"].size(), 1u);
    EXPECT_EQ(shell.wf_->phase, team_app::Phase::Execution);
    EXPECT_TRUE(shell.wf_->completion_review_states.contains("worker-1"));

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
    EXPECT_EQ(shell.wf_->session_title, "Archived session");
    EXPECT_EQ(shell.wf_->current_task_utf8, "Recover the session by id.");
    EXPECT_EQ(shell.wf_->target_project_path, "C:\\Users\\Oleh\\Documents\\GitHub\\OpenMythos");

    std::filesystem::remove_all(temp_root, ec);
}

TEST(ConsoleShellTest, SnapshotPathsSerializeAsStrings) {
    team_app::ConsoleShell shell(std::make_unique<NullRuntimeHost>());

    shell.artifact_dir_ = std::filesystem::path("C:/tmp/team-artifacts");
    shell.automation_cmd_path_ = shell.artifact_dir_ / "cmd.json";
    shell.automation_resp_path_ = shell.artifact_dir_ / "resp.jsonl";
    shell.run_artifact_dir_ = std::filesystem::path("C:/tmp/team-run");
    shell.run_log_path_ = shell.run_artifact_dir_ / "run.jsonl";
    shell.restore_state_path_ = shell.run_artifact_dir_ / "session_restore.json";
    shell.selected_agent_id_ = "erasmus";
    shell.selected_terminal_agent_id_ = "worker-1";
    shell.wf_->session_id = "session-123";
    shell.wf_->session_title = "Snapshot test";
    shell.wf_->current_task_utf8 = "Verify path serialization";
    shell.wf_->tree_agents.push_back({"erasmus", L"Erasmus", "leader", "working", {}});
    shell.wf_->recent_restore_entries.push_back(team_app::RecentRestoreEntry{
        .state_path = std::filesystem::path("C:/tmp/team-run/older_restore.json"),
        .run_dir = std::filesystem::path("C:/tmp/team-run"),
        .session_id = "older-session",
        .session_title = "Older session",
        .task_excerpt = "Older task",
        .phase = "complete",
        .saved_at = "2026-04-23T08:00:00Z",
        .project_path = "C:/repo",
    });

    team_app::AutomationController::Delegate& delegate = shell;

    const auto full = nlohmann::json::parse(delegate.buildSnapshotJson());
    ASSERT_TRUE(full["artifact_dir"].is_string());
    ASSERT_TRUE(full["cmd_path"].is_string());
    ASSERT_TRUE(full["resp_path"].is_string());
    ASSERT_TRUE(full["run_artifact_dir"].is_string());
    ASSERT_TRUE(full["run_log_path"].is_string());
    ASSERT_TRUE(full["restore_state_path"].is_string());
    ASSERT_TRUE(full["recent_restore_sessions"].is_array());
    ASSERT_FALSE(full["recent_restore_sessions"].empty());
    ASSERT_TRUE(full["recent_restore_sessions"][0]["state_path"].is_string());
    ASSERT_TRUE(full["recent_restore_sessions"][0]["run_dir"].is_string());
    const auto light = nlohmann::json::parse(delegate.buildLightweightSnapshotJson());
    ASSERT_TRUE(light["artifact_dir"].is_string());
    ASSERT_TRUE(light["run_artifact_dir"].is_string());
    ASSERT_TRUE(light["run_log_path"].is_string());
    ASSERT_TRUE(light["restore_state_path"].is_string());
    ASSERT_TRUE(light["recent_restore_sessions"].is_array());
    ASSERT_FALSE(light["recent_restore_sessions"].empty());
    ASSERT_TRUE(light["recent_restore_sessions"][0]["path"].is_string());
    ASSERT_TRUE(light["tree_agents"].is_array());
    ASSERT_EQ(light["tree_agents"].size(), 1u);
    ASSERT_EQ(light["tree_agents"][0].value("id", std::string{}), "erasmus");
}

TEST(ConsoleShellTest, BuildTerminalSnapshotsFallsBackToSessionOutputBufferWhenTerminalBufferIsEmpty) {
    auto host = std::make_unique<RecordingRestoreHost>();
    auto* host_ptr = host.get();
    team_app::ConsoleShell shell(std::move(host));

    shell.wf_->tree_agents = {
        {"worker-1", L"Worker 1", "worker", "working", {}},
    };

    nlohmann::json state = {
        {"id", "worker-1-run-1"},
        {"role", "worker"},
        {"working_directory", "C:/repo"},
    };
    auto restore = host_ptr->restoreSession(state);
    ASSERT_TRUE(restore.session != nullptr);
    auto* session = dynamic_cast<RecordingRestoreSession*>(restore.session);
    ASSERT_TRUE(session != nullptr);
    session->setAwaitingResponse(true);
    session->setOutputBuffer("worker-output-line-1\nworker-output-line-2\n");

    team_app::AutomationController::Delegate& delegate = shell;
    const auto terminals = delegate.buildTerminalSnapshots();
    ASSERT_TRUE(terminals.contains("worker-1"));
    const std::string transcript = terminals.value("worker-1", std::string{});
    EXPECT_NE(transcript.find("worker-output-line-1"), std::string::npos);
    EXPECT_EQ(transcript.find("NO SIGNAL"), std::string::npos);
}

TEST(ConsoleShellTest, LeaderStatusesStayRoleSpecificDuringActivePlanningTurns) {
    auto host = std::make_unique<RecordingRestoreHost>();
    auto* host_ptr = host.get();
    team_app::ConsoleShell shell(std::move(host));

    shell.wf_->phase = team_app::Phase::Planning;
    shell.wf_->run_mode = team_app::TeamRunMode::Full;
    shell.wf_->tree_agents = {
        {"erasmus", L"Erasmus", "leader", "planning", {}},
        {"fenrus", L"Fenrus", "leader", "waiting", {}},
    };

    nlohmann::json state = {
        {"id", "erasmus-plan-1"},
        {"role", "leader"},
        {"working_directory", "C:/repo"},
    };
    auto restore = host_ptr->restoreSession(state);
    ASSERT_TRUE(restore.session != nullptr);
    auto* session = dynamic_cast<RecordingRestoreSession*>(restore.session);
    ASSERT_TRUE(session != nullptr);
    session->setAwaitingResponse(true);
    team_app::AutomationController::Delegate& delegate = shell;
    const auto snapshot = nlohmann::json::parse(delegate.buildLightweightSnapshotJson());
    ASSERT_TRUE(snapshot.contains("agent_status_by_agent"));
    ASSERT_TRUE(snapshot.contains("agent_status_reason_by_agent"));
    EXPECT_EQ(snapshot["agent_status_by_agent"].value("erasmus", std::string{}), "planning");
    EXPECT_EQ(
        snapshot["agent_status_reason_by_agent"].value("erasmus", std::string{}),
        "preparing the team plan");
    EXPECT_EQ(snapshot["agent_status_by_agent"].value("fenrus", std::string{}), "supervising");
    EXPECT_EQ(
        snapshot["agent_status_reason_by_agent"].value("fenrus", std::string{}),
        "supervising Erasmus while the team plan is still taking shape");
}

} // namespace
