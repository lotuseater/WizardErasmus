#pragma once

#include "launch_profile.h"

#include <cstdint>
#include <functional>
#include <memory>
#include <optional>
#include <string>
#include <string_view>
#include <vector>

#include <nlohmann/json.hpp>

namespace team_app {
class TerminalBuffer;
}

class AgentManager;

namespace team_app::runtime {

using LaunchPreset = ::LaunchPreset;
using InteractiveBackend = ::SessionBackend;
using BridgeMode = ::WizardBridgeMode;

enum class SessionTransport {
    InteractiveTerminal,
    LegacyPipe,
    ExecSingleTurn,
    StreamJson,
};

enum class SessionStatus {
    Starting,
    Running,
    Done,
    Error,
};

enum class Operation {
    CreateSession,
    RestoreSession,
    QueuePrompt,
    SendInput,
    ResizeTerminal,
    DrainOutput,
    DrainCompletedPrompt,
    SnapshotState,
    ResumeRestoredQueue,
    FinalizeFinishedRun,
    InterruptActiveRun,
    AbortStalledRun,
    ApplyLaunchProfile,
};

enum class GovernorVerdict {
    Allow,
    AllowLogged,
    DenySilent,
    DenyExplain,
    AskUser,
};

struct LaunchProfile {
    LaunchPreset preset = LaunchPreset::Gemini;
    bool use_default = true;
    bool follow_default_launcher = false;
    std::string command;
    std::string args;
    std::string model;
    std::string reasoning_effort;
    std::string cwd;
    bool dangerous_mode = true;
    InteractiveBackend interactive_backend = InteractiveBackend::ConPty;
    BridgeMode wizard_bridge_mode = BridgeMode::SafeFiltered;
};

struct PromptRequest {
    std::string prompt;
    std::string tag;
    bool resume_context = true;
    bool prioritize = false;
};

struct QueuedTurn {
    std::string prompt;
    std::string tag;
    bool resume_context = true;
};

struct CompletedPrompt {
    std::string tag;
    std::string response;
};

struct FailedTurn {
    std::string prompt;
    std::string tag;
    std::string detail;
    std::uint32_t exit_code = 0;
    bool likely_transient = false;
};

struct GovernorOutcome {
    GovernorVerdict verdict = GovernorVerdict::Allow;
    std::string category;
    std::string reason;
    std::string tool_name;
    std::string target;
    bool hard_block = false;
};

// Structured status for unsupported capabilities or governor-mediated denials.
struct UnsupportedOrGovernedResult {
    Operation operation = Operation::CreateSession;
    std::string code;
    std::string feature;
    std::string platform;
    std::string summary;
    std::string detail;
    bool retryable = false;
    bool requires_user_action = false;
    std::optional<GovernorOutcome> governor;
};

struct OperationResult {
    enum class Kind {
        Ok,
        Unsupported,
        Governed,
        Failed,
    };

    Kind kind = Kind::Ok;
    std::string failure_detail;
    std::optional<UnsupportedOrGovernedResult> issue;

    [[nodiscard]] bool ok() const noexcept { return kind == Kind::Ok; }
    [[nodiscard]] bool unsupported() const noexcept { return kind == Kind::Unsupported; }
    [[nodiscard]] bool governed() const noexcept { return kind == Kind::Governed; }
    [[nodiscard]] bool failed() const noexcept { return kind == Kind::Failed; }
    [[nodiscard]] bool constrained() const noexcept {
        return kind == Kind::Unsupported || kind == Kind::Governed;
    }

    [[nodiscard]] static OperationResult success() noexcept { return {}; }

    [[nodiscard]] static OperationResult failure(std::string detail) {
        OperationResult result;
        result.kind = Kind::Failed;
        result.failure_detail = std::move(detail);
        return result;
    }

    [[nodiscard]] static OperationResult unsupported(UnsupportedOrGovernedResult issue) {
        OperationResult result;
        result.kind = Kind::Unsupported;
        result.issue = std::move(issue);
        return result;
    }

    [[nodiscard]] static OperationResult governed(UnsupportedOrGovernedResult issue) {
        OperationResult result;
        result.kind = Kind::Governed;
        result.issue = std::move(issue);
        return result;
    }
};

struct SessionCreateRequest {
    std::string id;
    std::string role;
    std::wstring label;
    LaunchProfile launch_profile;
    std::string initial_prompt;
    std::string working_directory;
};

struct SessionSnapshot {
    std::string id;
    std::string role;
    std::wstring label;
    LaunchProfile launch_profile;
    SessionTransport transport = SessionTransport::LegacyPipe;
    SessionStatus status = SessionStatus::Starting;
    std::uint32_t exit_code = 0;
    std::uint32_t process_pid = 0;
    std::string working_directory;
    std::string session_thread_id;
    std::string stream_json_session_id;
    std::string raw_output_buffer;
    std::string output_buffer;
    std::vector<QueuedTurn> queued_turns;
    std::optional<QueuedTurn> current_run_turn;
    std::optional<FailedTurn> failed_turn;
    bool awaiting_response = false;
    bool has_finished_run = false;
    bool completion_handled = false;
    bool has_live_process = false;
    bool server_turn_started = false;
};

class Session {
public:
    virtual ~Session() = default;

    [[nodiscard]] virtual std::string_view id() const = 0;
    [[nodiscard]] virtual std::string_view role() const = 0;
    [[nodiscard]] virtual const std::wstring& label() const = 0;
    [[nodiscard]] virtual const LaunchProfile& launchProfile() const = 0;
    [[nodiscard]] virtual SessionTransport transport() const = 0;
    [[nodiscard]] virtual SessionStatus status() const = 0;
    [[nodiscard]] virtual std::uint32_t exitCode() const = 0;

    [[nodiscard]] virtual bool isDone() const = 0;
    [[nodiscard]] virtual bool awaitingResponse() const = 0;
    [[nodiscard]] virtual bool hasFinishedRun() const = 0;
    [[nodiscard]] virtual bool completionHandled() const = 0;
    [[nodiscard]] virtual bool hasLiveProcess() const = 0;
    [[nodiscard]] virtual bool hasActiveOrQueuedTurn() const = 0;
    [[nodiscard]] virtual bool serverTurnStarted() const = 0;
    [[nodiscard]] virtual std::string providerName() const = 0;
    [[nodiscard]] virtual std::uint64_t runDurationMs() const = 0;
    [[nodiscard]] virtual std::uint64_t idleDurationMs() const = 0;
    [[nodiscard]] virtual std::uint64_t serverWaitDurationMs() const = 0;
    [[nodiscard]] virtual double sampleCpuUsagePercent() const = 0;
    [[nodiscard]] virtual std::string activeTaskTag() const = 0;

    [[nodiscard]] bool isInteractive() const noexcept {
        return transport() == SessionTransport::InteractiveTerminal;
    }

    [[nodiscard]] bool usesExecTransport() const noexcept {
        return transport() == SessionTransport::ExecSingleTurn ||
               transport() == SessionTransport::StreamJson;
    }

    [[nodiscard]] bool usesStreamJsonTransport() const noexcept {
        return transport() == SessionTransport::StreamJson;
    }

    [[nodiscard]] virtual team_app::TerminalBuffer* terminalBuffer() = 0;
    [[nodiscard]] virtual const team_app::TerminalBuffer* terminalBuffer() const = 0;

    [[nodiscard]] virtual OperationResult queuePrompt(const PromptRequest& request) = 0;
    [[nodiscard]] virtual OperationResult sendInput(std::string_view text,
                                                    bool append_newline = true) = 0;
    [[nodiscard]] virtual OperationResult resizeTerminal(int cols, int rows) = 0;
    [[nodiscard]] virtual OperationResult interruptActiveRun(
        std::string_view reason = {},
        bool requeue_active_turn = false) = 0;
    [[nodiscard]] virtual OperationResult abortStalledRun(std::string_view reason) = 0;
    [[nodiscard]] virtual OperationResult applyLaunchProfile(const LaunchProfile& profile) = 0;

    [[nodiscard]] virtual std::string drainOutput() = 0;
    [[nodiscard]] virtual std::optional<CompletedPrompt> drainCompletedPrompt() = 0;
    [[nodiscard]] virtual std::optional<FailedTurn> failureState() const = 0;
    virtual void clearFailureState() = 0;
    [[nodiscard]] virtual bool finalizeFinishedRun() = 0;
    [[nodiscard]] virtual bool resumeRestoredQueue() = 0;
    virtual void markCompletionHandled(bool handled) = 0;
    virtual void markStatus(SessionStatus status) = 0;

    [[nodiscard]] virtual SessionSnapshot snapshot() const = 0;
    [[nodiscard]] virtual nlohmann::json snapshotState() const = 0;
};

struct SessionOpenResult {
    Session* session = nullptr;
    OperationResult result;

    [[nodiscard]] bool ok() const noexcept {
        return session != nullptr && result.ok();
    }
};

using OutputCallback = std::function<void(Session&, const std::string&)>;

class Host {
public:
    virtual ~Host() = default;

    [[nodiscard]] virtual SessionOpenResult createSession(const SessionCreateRequest& request) = 0;
    [[nodiscard]] virtual SessionOpenResult restoreSession(const nlohmann::json& session_state) = 0;
    [[nodiscard]] virtual Session* findSession(std::string_view id) = 0;
    [[nodiscard]] virtual Session* findLatestSessionByPrefix(std::string_view prefix) = 0;
    [[nodiscard]] virtual std::vector<Session*> allSessions() = 0;
    virtual void pollOutput(const OutputCallback& on_output) = 0;
    virtual void killAll() = 0;
    virtual void clearAll() = 0;
};

[[nodiscard]] std::unique_ptr<Host> createRuntimeHost();
[[nodiscard]] std::unique_ptr<Host> createRuntimeHost(::AgentManager& manager);

} // namespace team_app::runtime
