#include "runtime_host_win.h"

#include "agent_process.h"

#include <set>
#include <unordered_map>
#include <utility>

namespace team_app::runtime {

namespace {

LaunchProfile toRuntimeLaunchProfile(const ::LaunchProfile& profile) {
    LaunchProfile converted;
    converted.preset = profile.preset;
    converted.use_default = profile.use_default;
    converted.follow_default_launcher = profile.follow_default_launcher;
    converted.command = profile.command;
    converted.args = profile.args;
    converted.model = profile.model;
    converted.reasoning_effort = profile.reasoning_effort;
    converted.cwd = profile.cwd;
    converted.dangerous_mode = profile.dangerous_mode;
    converted.interactive_backend = profile.interactive_backend;
    converted.wizard_bridge_mode = profile.wizard_bridge_mode;
    return converted;
}

::LaunchProfile fromRuntimeLaunchProfile(const LaunchProfile& profile) {
    ::LaunchProfile converted;
    converted.preset = profile.preset;
    converted.use_default = profile.use_default;
    converted.follow_default_launcher = profile.follow_default_launcher;
    converted.command = profile.command;
    converted.args = profile.args;
    converted.model = profile.model;
    converted.reasoning_effort = profile.reasoning_effort;
    converted.cwd = profile.cwd;
    converted.dangerous_mode = profile.dangerous_mode;
    converted.interactive_backend = profile.interactive_backend;
    converted.wizard_bridge_mode = profile.wizard_bridge_mode;
    return converted;
}

SessionStatus toRuntimeStatus(::AgentStatus status) {
    switch (status) {
    case ::AgentStatus::Running:
        return SessionStatus::Running;
    case ::AgentStatus::Done:
        return SessionStatus::Done;
    case ::AgentStatus::Error:
        return SessionStatus::Error;
    case ::AgentStatus::Starting:
    default:
        return SessionStatus::Starting;
    }
}

::AgentStatus fromRuntimeStatus(SessionStatus status) {
    switch (status) {
    case SessionStatus::Running:
        return ::AgentStatus::Running;
    case SessionStatus::Done:
        return ::AgentStatus::Done;
    case SessionStatus::Error:
        return ::AgentStatus::Error;
    case SessionStatus::Starting:
    default:
        return ::AgentStatus::Starting;
    }
}

SessionTransport detectTransport(const ::AgentProcess& process) {
    if (process.usesStreamJsonTransport()) {
        return SessionTransport::StreamJson;
    }
    if (process.usesExecTransport()) {
        return SessionTransport::ExecSingleTurn;
    }
    if (process.backend == ::SessionBackend::LegacyPipe) {
        return SessionTransport::LegacyPipe;
    }
    return SessionTransport::InteractiveTerminal;
}

std::optional<QueuedTurn> queuedTurnFromJson(const nlohmann::json& payload) {
    if (!payload.is_object()) {
        return std::nullopt;
    }
    QueuedTurn turn;
    turn.prompt = payload.value("prompt", std::string{});
    turn.tag = payload.value("tag", std::string{});
    turn.resume_context = payload.value("resume_context", true);
    return turn;
}

std::optional<FailedTurn> failedTurnFromJson(const nlohmann::json& payload) {
    if (!payload.is_object()) {
        return std::nullopt;
    }
    FailedTurn turn;
    turn.prompt = payload.value("prompt", std::string{});
    turn.tag = payload.value("tag", std::string{});
    turn.detail = payload.value("detail", std::string{});
    turn.exit_code = payload.value("exit_code", 0u);
    turn.likely_transient = payload.value("likely_transient", false);
    return turn;
}

class WinRuntimeSession final : public Session {
public:
    explicit WinRuntimeSession(::AgentProcess* process)
        : process_(process) {}

    void bind(::AgentProcess* process) { process_ = process; }

    [[nodiscard]] std::string_view id() const override { return process_->id; }
    [[nodiscard]] std::string_view role() const override { return process_->role; }
    [[nodiscard]] const std::wstring& label() const override { return process_->label; }
    [[nodiscard]] const LaunchProfile& launchProfile() const override {
        launch_profile_cache_ = toRuntimeLaunchProfile(process_->launch_profile);
        return launch_profile_cache_;
    }
    [[nodiscard]] SessionTransport transport() const override { return detectTransport(*process_); }
    [[nodiscard]] SessionStatus status() const override { return toRuntimeStatus(process_->status); }
    [[nodiscard]] std::uint32_t exitCode() const override { return process_->exitCode; }

    [[nodiscard]] bool isDone() const override { return process_->isDone(); }
    [[nodiscard]] bool awaitingResponse() const override { return process_->awaitingResponse(); }
    [[nodiscard]] bool hasFinishedRun() const override { return process_->hasFinishedRun(); }
    [[nodiscard]] bool completionHandled() const override { return process_->completionHandled; }
    [[nodiscard]] bool hasLiveProcess() const override { return process_->hProcess != nullptr; }
    [[nodiscard]] bool hasActiveOrQueuedTurn() const override {
        return process_->hasActiveOrQueuedTurn();
    }
    [[nodiscard]] bool serverTurnStarted() const override { return process_->serverTurnStarted(); }
    [[nodiscard]] std::string providerName() const override { return process_->providerName(); }
    [[nodiscard]] std::uint64_t runDurationMs() const override { return process_->runDurationMs(); }
    [[nodiscard]] std::uint64_t idleDurationMs() const override { return process_->idleDurationMs(); }
    [[nodiscard]] std::uint64_t serverWaitDurationMs() const override {
        return process_->serverWaitDurationMs();
    }
    [[nodiscard]] double sampleCpuUsagePercent() const override {
        return process_->sampleCpuUsagePercent();
    }
    [[nodiscard]] std::string activeTaskTag() const override { return process_->activeTaskTag(); }

    [[nodiscard]] team_app::TerminalBuffer* terminalBuffer() override { return &process_->terminal; }
    [[nodiscard]] const team_app::TerminalBuffer* terminalBuffer() const override {
        return &process_->terminal;
    }

    [[nodiscard]] OperationResult queuePrompt(const PromptRequest& request) override {
        const auto best_failure = [this]() {
            if (const std::optional<::FailedRun> failed = process_->failedRun(); failed &&
                !failed->detail.empty()) {
                return failed->detail;
            }
            if (const std::string detail = process_->startupFailureDetail(); !detail.empty()) {
                return detail;
            }
            return std::string("queuePrompt failed");
        };
        return process_->queuePrompt(request.prompt, request.tag, request.resume_context, request.prioritize)
            ? OperationResult::success()
            : OperationResult::failure(best_failure());
    }

    [[nodiscard]] OperationResult sendInput(std::string_view text, bool append_newline) override {
        if (process_->isDone()) {
            return OperationResult::failure("cannot send input to finished session");
        }
        process_->sendInput(std::string(text), append_newline);
        return OperationResult::success();
    }

    [[nodiscard]] OperationResult resizeTerminal(int cols, int rows) override {
        if (!process_->isInteractive()) {
            return OperationResult::failure("session does not use an interactive terminal");
        }
        process_->resizeTerminal(static_cast<short>(cols), static_cast<short>(rows));
        return OperationResult::success();
    }

    [[nodiscard]] OperationResult interruptActiveRun(std::string_view reason,
                                                     bool requeue_active_turn) override {
        return process_->interruptActiveRun(std::string(reason), requeue_active_turn)
            ? OperationResult::success()
            : OperationResult::failure("interruptActiveRun failed");
    }

    [[nodiscard]] OperationResult abortStalledRun(std::string_view reason) override {
        return process_->abortStalledRun(std::string(reason))
            ? OperationResult::success()
            : OperationResult::failure("abortStalledRun failed");
    }

    [[nodiscard]] OperationResult applyLaunchProfile(const LaunchProfile& profile) override {
        process_->applyLaunchProfile(fromRuntimeLaunchProfile(profile));
        return OperationResult::success();
    }

    [[nodiscard]] std::string drainOutput() override { return process_->drainOutput(); }

    [[nodiscard]] std::optional<CompletedPrompt> drainCompletedPrompt() override {
        std::optional<::CompletedPrompt> prompt = process_->drainCompletedPrompt();
        if (!prompt) {
            return std::nullopt;
        }
        return CompletedPrompt{prompt->tag, prompt->response};
    }

    [[nodiscard]] std::optional<FailedTurn> failureState() const override {
        std::optional<::FailedRun> failed = process_->failedRun();
        if (!failed) {
            return std::nullopt;
        }
        FailedTurn turn;
        turn.prompt = failed->prompt;
        turn.tag = failed->tag;
        turn.detail = failed->detail;
        turn.exit_code = failed->exit_code;
        turn.likely_transient = failed->likely_transient;
        return turn;
    }

    void clearFailureState() override { process_->clearFailedRun(); }

    [[nodiscard]] bool finalizeFinishedRun() override { return process_->finalizeFinishedRun(); }
    [[nodiscard]] bool resumeRestoredQueue() override { return process_->resumeRestoredQueue(); }
    void markCompletionHandled(bool handled) override { process_->completionHandled = handled; }
    void markStatus(SessionStatus status) override { process_->status = fromRuntimeStatus(status); }

    [[nodiscard]] SessionSnapshot snapshot() const override {
        SessionSnapshot snap;
        const nlohmann::json payload = process_->snapshotState();
        snap.id = process_->id;
        snap.role = process_->role;
        snap.label = process_->label;
        snap.launch_profile = toRuntimeLaunchProfile(process_->launch_profile);
        snap.transport = detectTransport(*process_);
        snap.status = toRuntimeStatus(process_->status);
        snap.exit_code = process_->exitCode;
        snap.process_pid = payload.value("process_pid", 0u);
        snap.working_directory = payload.value("working_directory", std::string{});
        snap.session_thread_id = payload.value("session_thread_id", std::string{});
        snap.stream_json_session_id = payload.value("stream_json_session_id", std::string{});
        snap.raw_output_buffer = payload.value("raw_output_buffer", std::string{});
        snap.output_buffer = payload.value("output_buffer", std::string{});
        if (payload.contains("queued_tasks") && payload["queued_tasks"].is_array()) {
            for (const auto& item : payload["queued_tasks"]) {
                if (auto turn = queuedTurnFromJson(item)) {
                    snap.queued_turns.push_back(*turn);
                }
            }
        }
        if (payload.contains("current_run_task")) {
            snap.current_run_turn = queuedTurnFromJson(payload["current_run_task"]);
        }
        if (payload.contains("failed_run")) {
            snap.failed_turn = failedTurnFromJson(payload["failed_run"]);
        }
        snap.awaiting_response = process_->awaitingResponse();
        snap.has_finished_run = process_->hasFinishedRun();
        snap.completion_handled = process_->completionHandled;
        snap.has_live_process = process_->hProcess != nullptr;
        snap.server_turn_started = process_->serverTurnStarted();
        return snap;
    }

    [[nodiscard]] nlohmann::json snapshotState() const override {
        return process_->snapshotState();
    }

private:
    ::AgentProcess* process_ = nullptr;
    mutable LaunchProfile launch_profile_cache_;
};

class WinRuntimeHost final : public Host {
public:
    explicit WinRuntimeHost(std::unique_ptr<::AgentManager> owned_manager)
        : owned_manager_(std::move(owned_manager)),
          manager_(owned_manager_.get()) {}

    explicit WinRuntimeHost(::AgentManager& manager)
        : manager_(&manager) {}

    [[nodiscard]] SessionOpenResult createSession(const SessionCreateRequest& request) override {
        ::AgentProcess* process = manager_->spawn(request.id,
                                                  request.role,
                                                  request.label,
                                                  fromRuntimeLaunchProfile(request.launch_profile),
                                                  request.initial_prompt,
                                                  request.working_directory);
        if (!process) {
            return {nullptr, OperationResult::failure("createSession failed")};
        }
        Session* session = ensureSession(process);
        if (process->status == ::AgentStatus::Error) {
            const std::string detail = process->startupFailureDetail().empty()
                ? std::string("createSession failed")
                : process->startupFailureDetail();
            return {session, OperationResult::failure(detail)};
        }
        return {session, OperationResult::success()};
    }

    [[nodiscard]] SessionOpenResult restoreSession(const nlohmann::json& session_state) override {
        ::AgentProcess* process = manager_->restore(session_state);
        if (!process) {
            return {nullptr, OperationResult::failure("restoreSession failed")};
        }
        Session* session = ensureSession(process);
        if (process->status == ::AgentStatus::Error) {
            const std::string detail = process->startupFailureDetail().empty()
                ? std::string("restoreSession failed")
                : process->startupFailureDetail();
            return {session, OperationResult::failure(detail)};
        }
        return {session, OperationResult::success()};
    }

    [[nodiscard]] Session* findSession(std::string_view id) override {
        synchronizeSessions();
        return ensureSession(manager_->get(std::string(id)));
    }

    [[nodiscard]] Session* findLatestSessionByPrefix(std::string_view prefix) override {
        synchronizeSessions();
        return ensureSession(manager_->getLatestByPrefix(std::string(prefix)));
    }

    [[nodiscard]] std::vector<Session*> allSessions() override {
        synchronizeSessions();
        std::vector<Session*> sessions;
        for (auto* process : manager_->getAll()) {
            if (Session* session = ensureSession(process)) {
                sessions.push_back(session);
            }
        }
        return sessions;
    }

    void pollOutput(const OutputCallback& on_output) override {
        synchronizeSessions();
        manager_->pollOutput([this, &on_output](::AgentProcess* process, const std::string& output) {
            if (Session* session = ensureSession(process)) {
                on_output(*session, output);
            }
        });
    }

    void killAll() override {
        manager_->killAll();
        synchronizeSessions();
    }

    void clearAll() override {
        manager_->clearAll();
        sessions_.clear();
    }

private:
    Session* ensureSession(::AgentProcess* process) {
        if (!process) {
            return nullptr;
        }
        auto it = sessions_.find(process->id);
        if (it == sessions_.end()) {
            auto inserted = sessions_.emplace(process->id, std::make_unique<WinRuntimeSession>(process));
            return inserted.first->second.get();
        }
        it->second->bind(process);
        return it->second.get();
    }

    void synchronizeSessions() {
        std::set<std::string> live_ids;
        for (auto* process : manager_->getAll()) {
            if (!process) {
                continue;
            }
            live_ids.insert(process->id);
            ensureSession(process);
        }
        for (auto it = sessions_.begin(); it != sessions_.end();) {
            if (!live_ids.contains(it->first)) {
                it = sessions_.erase(it);
            } else {
                ++it;
            }
        }
    }

    std::unique_ptr<::AgentManager> owned_manager_;
    ::AgentManager* manager_ = nullptr;
    std::unordered_map<std::string, std::unique_ptr<WinRuntimeSession>> sessions_;
};

} // namespace

std::unique_ptr<Host> createRuntimeHost() {
    return std::make_unique<WinRuntimeHost>(std::make_unique<::AgentManager>());
}

std::unique_ptr<Host> createRuntimeHost(::AgentManager& manager) {
    return std::make_unique<WinRuntimeHost>(manager);
}

} // namespace team_app::runtime
