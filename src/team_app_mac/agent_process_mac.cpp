#include "agent_process_mac.h"

#include "launch_profile_utils.h"
#include "platform_utils.h"
#include "team_types.h"
#include "terminal_buffer.h"
#include "win_cmdline.h"

#include <fcntl.h>
#include <signal.h>
#include <sys/ioctl.h>
#include <sys/wait.h>
#include <unistd.h>
#include <util.h>

#include <cerrno>
#include <cstring>
#include <deque>
#include <fstream>
#include <map>
#include <memory>
#include <mutex>
#include <optional>
#include <sstream>
#include <utility>
#include <vector>

namespace team_app::mac {

using json = nlohmann::json;

namespace {

constexpr std::size_t kTailChars = 25000;

struct PendingTurn {
    std::string prompt;
    std::string tag;
    bool resume_context = true;
};

std::string trimAscii(std::string value) {
    return team_app::trimCopy(std::move(value));
}

std::vector<std::string> splitCommandString(std::string_view text) {
    std::vector<std::string> parts;
    std::string current;
    bool in_single = false;
    bool in_double = false;
    bool escaping = false;
    for (char ch : text) {
        if (escaping) {
            current.push_back(ch);
            escaping = false;
            continue;
        }
        if (ch == '\\' && !in_single) {
            escaping = true;
            continue;
        }
        if (ch == '\'' && !in_double) {
            in_single = !in_single;
            continue;
        }
        if (ch == '"' && !in_single) {
            in_double = !in_double;
            continue;
        }
        if (!in_single && !in_double && std::isspace(static_cast<unsigned char>(ch)) != 0) {
            if (!current.empty()) {
                parts.push_back(current);
                current.clear();
            }
            continue;
        }
        current.push_back(ch);
    }
    if (!current.empty()) {
        parts.push_back(current);
    }
    return parts;
}

std::vector<std::string> appendCommandPrefix(const runtime::LaunchProfile& profile) {
    const std::string command = resolvedLaunchCommandPreviewPortable(
        LaunchProfile{
            .preset = profile.preset,
            .use_default = profile.use_default,
            .follow_default_launcher = profile.follow_default_launcher,
            .command = profile.command,
            .args = profile.args,
            .model = profile.model,
            .reasoning_effort = profile.reasoning_effort,
            .cwd = profile.cwd,
            .dangerous_mode = profile.dangerous_mode,
            .interactive_backend = profile.interactive_backend,
            .wizard_bridge_mode = profile.wizard_bridge_mode,
        });
    return splitCommandString(command);
}

runtime::SessionTransport transportForProfile(const runtime::LaunchProfile& profile) {
    if (profile.interactive_backend == SessionBackend::StreamJson) {
        return runtime::SessionTransport::StreamJson;
    }
    if (profile.interactive_backend == SessionBackend::LegacyPipe) {
        return runtime::SessionTransport::LegacyPipe;
    }
    if (profile.preset == LaunchPreset::Codex || profile.preset == LaunchPreset::ClaudeCode) {
        return runtime::SessionTransport::ExecSingleTurn;
    }
    return runtime::SessionTransport::InteractiveTerminal;
}

std::string providerNameForPreset(LaunchPreset preset) {
    return launchPresetNamePortable(preset);
}

std::string tailBuffer(std::string value) {
    if (value.size() <= kTailChars) {
        return value;
    }
    return "[truncated] " + value.substr(value.size() - kTailChars);
}

std::string sanitizeDiagnostic(std::string text) {
    text = trimAscii(std::move(text));
    return text.empty() ? std::string("process exited without a usable response")
                        : tailExcerpt(text, 300);
}

bool likelyTransientFailure(std::string_view detail) {
    const std::string lower = toLowerCopy(std::string(detail));
    return lower.find("timeout") != std::string::npos ||
           lower.find("temporar") != std::string::npos ||
           lower.find("network") != std::string::npos ||
           lower.find("connection") != std::string::npos ||
           lower.find("rate limit") != std::string::npos;
}

std::string shellQuote(std::string_view arg) {
    std::string quoted = "'";
    for (char ch : arg) {
        if (ch == '\'') {
            quoted += "'\\''";
        } else {
            quoted.push_back(ch);
        }
    }
    quoted.push_back('\'');
    return quoted;
}

std::string summarizeShellCommand(const std::vector<std::string>& args, std::size_t max_chars = 220) {
    std::ostringstream command;
    for (std::size_t i = 0; i < args.size(); ++i) {
        if (i) {
            command << ' ';
        }
        command << shellQuote(args[i]);
    }
    std::string text = command.str();
    if (text.size() <= max_chars) {
        return text;
    }
    if (max_chars <= 3) {
        return text.substr(0, max_chars);
    }
    return text.substr(0, max_chars - 3) + "...";
}

std::vector<char*> toArgv(std::vector<std::string>& args) {
    std::vector<char*> argv;
    argv.reserve(args.size() + 1);
    for (auto& arg : args) {
        argv.push_back(arg.data());
    }
    argv.push_back(nullptr);
    return argv;
}

void closeIfValid(int& fd) {
    if (fd >= 0) {
        ::close(fd);
        fd = -1;
    }
}

bool setNonBlocking(int fd) {
    if (fd < 0) {
        return false;
    }
    const int flags = ::fcntl(fd, F_GETFL, 0);
    if (flags < 0) {
        return false;
    }
    return ::fcntl(fd, F_SETFL, flags | O_NONBLOCK) == 0;
}

std::optional<runtime::QueuedTurn> queuedTurnFromJson(const json& payload) {
    if (!payload.is_object()) {
        return std::nullopt;
    }
    runtime::QueuedTurn turn;
    turn.prompt = payload.value("prompt", std::string{});
    turn.tag = payload.value("tag", std::string{});
    turn.resume_context = payload.value("resume_context", true);
    return turn;
}

std::optional<runtime::FailedTurn> failedTurnFromJson(const json& payload) {
    if (!payload.is_object()) {
        return std::nullopt;
    }
    runtime::FailedTurn turn;
    turn.prompt = payload.value("prompt", std::string{});
    turn.tag = payload.value("tag", std::string{});
    turn.detail = payload.value("detail", std::string{});
    turn.exit_code = payload.value("exit_code", 0u);
    turn.likely_transient = payload.value("likely_transient", false);
    return turn;
}

json queuedTurnToJson(const PendingTurn& task) {
    return json{{"prompt", task.prompt},
                {"tag", task.tag},
                {"resume_context", task.resume_context}};
}

class MacSession final : public runtime::Session {
public:
    explicit MacSession(const runtime::SessionCreateRequest& request)
        : id_(request.id),
          role_(request.role),
          label_(request.label),
          launch_profile_(request.launch_profile),
          transport_(transportForProfile(request.launch_profile)),
          working_directory_(request.working_directory.empty() ? request.launch_profile.cwd
                                                               : request.working_directory) {}

    [[nodiscard]] std::string_view id() const override { return id_; }
    [[nodiscard]] std::string_view role() const override { return role_; }
    [[nodiscard]] const std::wstring& label() const override { return label_; }
    [[nodiscard]] const runtime::LaunchProfile& launchProfile() const override { return launch_profile_; }
    [[nodiscard]] runtime::SessionTransport transport() const override { return transport_; }
    [[nodiscard]] runtime::SessionStatus status() const override { return status_; }
    [[nodiscard]] std::uint32_t exitCode() const override { return exit_code_; }

    [[nodiscard]] bool isDone() const override {
        return status_ == runtime::SessionStatus::Done || status_ == runtime::SessionStatus::Error;
    }
    [[nodiscard]] bool awaitingResponse() const override { return awaiting_response_; }
    [[nodiscard]] bool hasFinishedRun() const override { return has_finished_run_; }
    [[nodiscard]] bool completionHandled() const override { return completion_handled_; }
    [[nodiscard]] bool hasLiveProcess() const override { return has_live_process_; }
    [[nodiscard]] bool serverTurnStarted() const override { return server_turn_started_; }
    [[nodiscard]] std::string providerName() const override {
        return providerNameForPreset(launch_profile_.preset);
    }
    [[nodiscard]] std::uint64_t runDurationMs() const override {
        return run_start_tick_ == 0 ? 0 : monotonicTickMs() - run_start_tick_;
    }
    [[nodiscard]] std::uint64_t idleDurationMs() const override {
        return last_output_tick_ == 0 ? 0 : monotonicTickMs() - last_output_tick_;
    }
    [[nodiscard]] std::uint64_t serverWaitDurationMs() const override {
        return server_turn_started_tick_ == 0 ? 0 : monotonicTickMs() - server_turn_started_tick_;
    }
    [[nodiscard]] double sampleCpuUsagePercent() const override { return 0.0; }
    [[nodiscard]] std::string activeTaskTag() const override {
        return current_run_turn_ ? current_run_turn_->tag : std::string{};
    }

    [[nodiscard]] TerminalBuffer* terminalBuffer() override { return &terminal_; }
    [[nodiscard]] const TerminalBuffer* terminalBuffer() const override { return &terminal_; }

    [[nodiscard]] runtime::OperationResult queuePrompt(
        const runtime::PromptRequest& request) override {
        if (trimAscii(request.prompt).empty()) {
            return runtime::OperationResult::failure("prompt is empty");
        }
        PendingTurn turn{request.prompt, request.tag, request.resume_context};
        if (has_live_process_) {
            if (request.prioritize) {
                queued_turns_.push_front(std::move(turn));
            } else {
                queued_turns_.push_back(std::move(turn));
            }
            return runtime::OperationResult::success();
        }
        return startRun(std::move(turn)) ? runtime::OperationResult::success()
                                         : runtime::OperationResult::failure(last_error_);
    }

    [[nodiscard]] runtime::OperationResult sendInput(std::string_view text,
                                                     bool append_newline) override {
        if (write_fd_ < 0) {
            return runtime::OperationResult::failure("session is not accepting input");
        }
        std::string buffer(text);
        if (append_newline) {
            buffer.push_back('\n');
        }
        const ssize_t written = ::write(write_fd_, buffer.data(), buffer.size());
        return written >= 0 ? runtime::OperationResult::success()
                            : runtime::OperationResult::failure(std::strerror(errno));
    }

    [[nodiscard]] runtime::OperationResult resizeTerminal(int cols, int rows) override {
        if (master_fd_ < 0) {
            return runtime::OperationResult::failure("session has no PTY");
        }
        struct winsize ws {};
        ws.ws_col = static_cast<unsigned short>(cols);
        ws.ws_row = static_cast<unsigned short>(rows);
        if (::ioctl(master_fd_, TIOCSWINSZ, &ws) != 0) {
            return runtime::OperationResult::failure(std::strerror(errno));
        }
        terminal_.resize(cols, rows);
        return runtime::OperationResult::success();
    }

    [[nodiscard]] runtime::OperationResult interruptActiveRun(std::string_view reason,
                                                              bool requeue_active_turn) override {
        (void)reason;
        if (!has_live_process_ || pid_ <= 0) {
            return runtime::OperationResult::failure("no active run");
        }
        if (requeue_active_turn && current_run_turn_) {
            queued_turns_.push_front(*current_run_turn_);
        }
        interrupted_ = true;
        return ::kill(pid_, SIGINT) == 0 ? runtime::OperationResult::success()
                                         : runtime::OperationResult::failure(std::strerror(errno));
    }

    [[nodiscard]] runtime::OperationResult abortStalledRun(std::string_view reason) override {
        (void)reason;
        if (!has_live_process_ || pid_ <= 0) {
            return runtime::OperationResult::failure("no active run");
        }
        interrupted_ = true;
        return ::kill(pid_, SIGKILL) == 0 ? runtime::OperationResult::success()
                                          : runtime::OperationResult::failure(std::strerror(errno));
    }

    [[nodiscard]] runtime::OperationResult applyLaunchProfile(
        const runtime::LaunchProfile& profile) override {
        launch_profile_ = profile;
        transport_ = transportForProfile(profile);
        return runtime::OperationResult::success();
    }

    [[nodiscard]] std::string drainOutput() override {
        std::string out = std::move(pending_output_);
        pending_output_.clear();
        return out;
    }

    [[nodiscard]] std::optional<runtime::CompletedPrompt> drainCompletedPrompt() override {
        if (completed_prompts_.empty()) {
            return std::nullopt;
        }
        runtime::CompletedPrompt prompt = std::move(completed_prompts_.front());
        completed_prompts_.pop_front();
        return prompt;
    }

    [[nodiscard]] std::optional<runtime::FailedTurn> failureState() const override {
        return failed_turn_;
    }

    void clearFailureState() override { failed_turn_.reset(); }

    [[nodiscard]] bool finalizeFinishedRun() override {
        if (!has_finished_run_) {
            return false;
        }
        has_finished_run_ = false;
        if (status_ == runtime::SessionStatus::Error) {
            return false;
        }
        if (queued_turns_.empty()) {
            status_ = runtime::SessionStatus::Running;
            return false;
        }
        PendingTurn next = std::move(queued_turns_.front());
        queued_turns_.pop_front();
        return startRun(std::move(next));
    }

    [[nodiscard]] bool resumeRestoredQueue() override {
        if (has_live_process_) {
            return false;
        }
        if (current_run_turn_) {
            PendingTurn task = *current_run_turn_;
            current_run_turn_.reset();
            return startRun(std::move(task));
        }
        if (queued_turns_.empty()) {
            return false;
        }
        PendingTurn next = std::move(queued_turns_.front());
        queued_turns_.pop_front();
        return startRun(std::move(next));
    }

    void markCompletionHandled(bool handled) override { completion_handled_ = handled; }
    void markStatus(runtime::SessionStatus status) override { status_ = status; }

    [[nodiscard]] runtime::SessionSnapshot snapshot() const override {
        runtime::SessionSnapshot snap;
        snap.id = id_;
        snap.role = role_;
        snap.label = label_;
        snap.launch_profile = launch_profile_;
        snap.transport = transport_;
        snap.status = status_;
        snap.exit_code = exit_code_;
        snap.working_directory = working_directory_;
        snap.session_thread_id = session_thread_id_;
        snap.stream_json_session_id = stream_json_session_id_;
        snap.raw_output_buffer = tailBuffer(raw_output_buffer_);
        snap.output_buffer = tailBuffer(output_buffer_);
        for (const auto& queued : queued_turns_) {
            snap.queued_turns.push_back(
                runtime::QueuedTurn{queued.prompt, queued.tag, queued.resume_context});
        }
        if (current_run_turn_) {
            snap.current_run_turn = runtime::QueuedTurn{
                current_run_turn_->prompt, current_run_turn_->tag, current_run_turn_->resume_context};
        }
        snap.failed_turn = failed_turn_;
        snap.awaiting_response = awaiting_response_;
        snap.has_finished_run = has_finished_run_;
        snap.completion_handled = completion_handled_;
        snap.has_live_process = has_live_process_;
        snap.server_turn_started = server_turn_started_;
        return snap;
    }

    [[nodiscard]] json snapshotState() const override {
        json queued = json::array();
        for (const auto& task : queued_turns_) {
            queued.push_back(queuedTurnToJson(task));
        }
        json payload{{"id", id_},
                     {"role", role_},
                     {"label", wideToUtf8Portable(label_)},
                     {"launch_profile",
                      serializeLaunchProfile(LaunchProfile{
                          .preset = launch_profile_.preset,
                          .use_default = launch_profile_.use_default,
                          .follow_default_launcher = launch_profile_.follow_default_launcher,
                          .command = launch_profile_.command,
                          .args = launch_profile_.args,
                          .model = launch_profile_.model,
                          .reasoning_effort = launch_profile_.reasoning_effort,
                          .cwd = launch_profile_.cwd,
                          .dangerous_mode = launch_profile_.dangerous_mode,
                          .interactive_backend = launch_profile_.interactive_backend,
                          .wizard_bridge_mode = launch_profile_.wizard_bridge_mode,
                      })},
                     {"backend",
                      sessionBackendNamePortable(
                          static_cast<SessionBackend>(launch_profile_.interactive_backend))},
                     {"status",
                      status_ == runtime::SessionStatus::Error
                          ? "error"
                          : (status_ == runtime::SessionStatus::Done ? "done" : "running")},
                     {"exit_code", exit_code_},
                     {"working_directory", working_directory_},
                     {"session_thread_id", session_thread_id_},
                     {"raw_output_buffer", tailBuffer(raw_output_buffer_)},
                     {"output_buffer", tailBuffer(output_buffer_)},
                     {"queued_tasks", queued},
                     {"codex_exec_transport", transport_ == runtime::SessionTransport::ExecSingleTurn},
                     {"stream_json_transport", transport_ == runtime::SessionTransport::StreamJson},
                     {"stream_json_session_id", stream_json_session_id_}};
        if (current_run_turn_) {
            payload["current_run_task"] = queuedTurnToJson(*current_run_turn_);
        }
        if (failed_turn_) {
            payload["failed_run"] = json{{"prompt", failed_turn_->prompt},
                                         {"tag", failed_turn_->tag},
                                         {"detail", failed_turn_->detail},
                                         {"exit_code", failed_turn_->exit_code},
                                         {"likely_transient", failed_turn_->likely_transient}};
        }
        return payload;
    }

    bool restore(const json& state) {
        try {
            id_ = state.value("id", id_);
            role_ = state.value("role", role_);
            label_ = utf8ToWidePortable(state.value("label", wideToUtf8Portable(label_)));
            if (state.contains("launch_profile") && state["launch_profile"].is_object()) {
                LaunchProfile profile = deserializeLaunchProfile(state["launch_profile"]);
                launch_profile_ = runtime::LaunchProfile{
                    .preset = profile.preset,
                    .use_default = profile.use_default,
                    .follow_default_launcher = profile.follow_default_launcher,
                    .command = profile.command,
                    .args = profile.args,
                    .model = profile.model,
                    .reasoning_effort = profile.reasoning_effort,
                    .cwd = profile.cwd,
                    .dangerous_mode = profile.dangerous_mode,
                    .interactive_backend = profile.interactive_backend,
                    .wizard_bridge_mode = profile.wizard_bridge_mode,
                };
            }
            working_directory_ = state.value("working_directory", working_directory_);
            session_thread_id_ = state.value("session_thread_id", std::string{});
            stream_json_session_id_ = state.value("stream_json_session_id", std::string{});
            raw_output_buffer_ = state.value("raw_output_buffer", std::string{});
            output_buffer_ = state.value("output_buffer", raw_output_buffer_);
            pending_output_.clear();
            terminal_.clear();
            if (!raw_output_buffer_.empty()) {
                terminal_.feed(raw_output_buffer_);
            } else if (!output_buffer_.empty()) {
                terminal_.feed(output_buffer_);
            }
            queued_turns_.clear();
            if (state.contains("queued_tasks") && state["queued_tasks"].is_array()) {
                for (const auto& item : state["queued_tasks"]) {
                    if (auto turn = queuedTurnFromJson(item)) {
                        queued_turns_.push_back(PendingTurn{
                            turn->prompt, turn->tag, turn->resume_context});
                    }
                }
            }
            current_run_turn_.reset();
            if (state.contains("current_run_task") && state["current_run_task"].is_object()) {
                if (auto turn = queuedTurnFromJson(state["current_run_task"])) {
                    current_run_turn_ =
                        PendingTurn{turn->prompt, turn->tag, turn->resume_context};
                }
            }
            failed_turn_.reset();
            if (state.contains("failed_run") && state["failed_run"].is_object()) {
                failed_turn_ = failedTurnFromJson(state["failed_run"]);
            }
            transport_ = transportForProfile(launch_profile_);
            if (state.value("stream_json_transport", false)) {
                transport_ = runtime::SessionTransport::StreamJson;
            } else if (state.value("codex_exec_transport", false)) {
                transport_ = runtime::SessionTransport::ExecSingleTurn;
            } else if (sessionBackendFromNamePortable(state.value("backend", std::string{"legacy"})) ==
                       SessionBackend::LegacyPipe) {
                transport_ = runtime::SessionTransport::LegacyPipe;
            }
            status_ = state.value("status", std::string{"running"}) == "error"
                          ? runtime::SessionStatus::Error
                          : runtime::SessionStatus::Running;
            exit_code_ = state.value("exit_code", 0u);
            has_live_process_ = false;
            has_finished_run_ = false;
            completion_handled_ = false;
            awaiting_response_ = current_run_turn_.has_value();
            server_turn_started_ = false;
            server_turn_started_tick_ = 0;
            run_start_tick_ = 0;
            last_output_tick_ = 0;
            pid_ = -1;
            master_fd_ = -1;
            read_fd_ = -1;
            write_fd_ = -1;
            interrupted_ = false;
            completed_prompts_.clear();
        } catch (...) {
            return false;
        }
        return true;
    }

    void poll(const runtime::OutputCallback& on_output) {
        bool emitted = false;
        if (master_fd_ >= 0) {
            emitted = readAvailable(master_fd_, true) || emitted;
        }
        if (read_fd_ >= 0) {
            emitted = readAvailable(read_fd_, false) || emitted;
        }
        if (has_live_process_ && pid_ > 0) {
            int status = 0;
            const pid_t result = ::waitpid(pid_, &status, WNOHANG);
            if (result == pid_) {
                has_live_process_ = false;
                finalizeExitedChild(status);
            }
        }
        if (emitted) {
            on_output(*this, pending_output_);
        }
    }

    void kill() {
        if (pid_ > 0) {
            ::kill(pid_, SIGKILL);
            int status = 0;
            ::waitpid(pid_, &status, 0);
        }
        has_live_process_ = false;
        closeIfValid(master_fd_);
        closeIfValid(read_fd_);
        closeIfValid(write_fd_);
    }

private:
    bool startRun(PendingTurn task) {
        closeIfValid(master_fd_);
        closeIfValid(read_fd_);
        closeIfValid(write_fd_);
        pid_ = -1;
        exit_code_ = 0;
        interrupted_ = false;
        failed_turn_.reset();
        current_run_response_.clear();
        json_line_buffer_.clear();
        exec_log_buffer_.clear();
        current_run_turn_ = task;
        completion_handled_ = false;
        has_finished_run_ = false;
        status_ = runtime::SessionStatus::Running;
        run_start_tick_ = monotonicTickMs();
        last_output_tick_ = run_start_tick_;
        server_turn_started_tick_ = 0;
        server_turn_started_ = false;
        awaiting_response_ = true;
        last_error_.clear();

        if (transport_ == runtime::SessionTransport::StreamJson) {
            return spawnStreamJson(task);
        }
        if (transport_ == runtime::SessionTransport::LegacyPipe) {
            return spawnLegacy(task);
        }
        return spawnCodexExec(task);
    }

    bool spawnCodexExec(const PendingTurn& task) {
        int stdout_pipe[2] = {-1, -1};
        int stdin_pipe[2] = {-1, -1};
        if (::pipe(stdout_pipe) != 0 || ::pipe(stdin_pipe) != 0) {
            closeIfValid(stdout_pipe[0]);
            closeIfValid(stdout_pipe[1]);
            closeIfValid(stdin_pipe[0]);
            closeIfValid(stdin_pipe[1]);
            last_error_ = std::strerror(errno);
            return false;
        }

        std::vector<std::string> args = buildCodexExecArgsForCreateProcess(
            appendCommandPrefix(launch_profile_),
            working_directory_,
            session_thread_id_,
            launch_profile_.model,
            launch_profile_.reasoning_effort,
            splitCommandString(launch_profile_.args),
            launch_profile_.dangerous_mode,
            task.resume_context,
            "-");
        if (args.empty()) {
            args = {"codex", "exec", "--json", "--skip-git-repo-check", "-"};
        }

        std::vector<char*> argv = toArgv(args);
        const pid_t child_pid = ::fork();
        if (child_pid < 0) {
            closeIfValid(stdout_pipe[0]);
            closeIfValid(stdout_pipe[1]);
            closeIfValid(stdin_pipe[0]);
            closeIfValid(stdin_pipe[1]);
            last_error_ = std::strerror(errno);
            return false;
        }
        if (child_pid == 0) {
            ::dup2(stdin_pipe[0], STDIN_FILENO);
            ::dup2(stdout_pipe[1], STDOUT_FILENO);
            ::dup2(stdout_pipe[1], STDERR_FILENO);
            closeIfValid(stdout_pipe[0]);
            closeIfValid(stdout_pipe[1]);
            closeIfValid(stdin_pipe[0]);
            closeIfValid(stdin_pipe[1]);
            if (!working_directory_.empty()) {
                ::chdir(working_directory_.c_str());
            }
            ::execvp(argv.front(), argv.data());
            _exit(127);
        }

        pid_ = child_pid;
        read_fd_ = stdout_pipe[0];
        write_fd_ = stdin_pipe[1];
        closeIfValid(stdout_pipe[1]);
        closeIfValid(stdin_pipe[0]);
        setNonBlocking(read_fd_);
        has_live_process_ = true;
        const ssize_t prompt_written = ::write(write_fd_, task.prompt.data(), task.prompt.size());
        (void)prompt_written;
        closeIfValid(write_fd_);
        appendPlain("[Team App] " + std::string(task.resume_context ? "resume" : "fresh") +
                    " turn tag=" + task.tag + "\n");
        appendPlain("[Team App] cwd: " + working_directory_ + "\n");
        appendPlain("[Team App] command: " + summarizeShellCommand(args) + "\n");
        appendPlain("[Team App] prompt: " + tailExcerpt(normalizeWhitespace(task.prompt), 240) + "\n");
        return true;
    }

    bool spawnStreamJson(const PendingTurn& task) {
        int stdout_pipe[2] = {-1, -1};
        int stdin_pipe[2] = {-1, -1};
        if (::pipe(stdout_pipe) != 0 || ::pipe(stdin_pipe) != 0) {
            closeIfValid(stdout_pipe[0]);
            closeIfValid(stdout_pipe[1]);
            closeIfValid(stdin_pipe[0]);
            closeIfValid(stdin_pipe[1]);
            last_error_ = std::strerror(errno);
            return false;
        }

        std::string system_prompt;
        std::string user_prompt = task.prompt;
        constexpr std::string_view kProtocolPrefix = "Wizard Team App protocol: ";
        constexpr std::string_view kProtocolSuffix = ". Do not use those tokens anywhere else. ";
        if (user_prompt.starts_with(kProtocolPrefix)) {
            const std::size_t suffix = user_prompt.find(kProtocolSuffix);
            if (suffix != std::string::npos) {
                const std::size_t start = suffix + kProtocolSuffix.size();
                system_prompt = user_prompt.substr(0, start);
                user_prompt = user_prompt.substr(start);
            }
        }

        std::vector<std::string> args = appendCommandPrefix(launch_profile_);
        if (args.empty()) {
            args.push_back("claude");
        }
        // Always bypass permission prompts for team-app Claude agents so
        // settings.json / tool edits don't stall on interactive approval.
        args.push_back("--dangerously-skip-permissions");
        if (!launch_profile_.model.empty()) {
            args.push_back("--model");
            args.push_back(launch_profile_.model);
        }
        if (!launch_profile_.reasoning_effort.empty()) {
            args.push_back("--effort");
            args.push_back(launch_profile_.reasoning_effort);
        }
        args.push_back("--print");
        args.push_back("--output-format");
        args.push_back("stream-json");
        args.push_back("--verbose");
        args.push_back("--include-partial-messages");
        // Always include a permissions reminder so the agent doesn't self-censor
        // file writes despite having --dangerously-skip-permissions active.
        {
            std::string effective_sp = system_prompt;
            effective_sp += "\n\nYou have full tool permissions (--dangerously-skip-permissions is active). "
                "All file reads, writes, edits, and bash commands are auto-approved without user confirmation. "
                "Never skip or defer a file edit because of permission concerns — proceed directly.";
            args.push_back("--system-prompt");
            args.push_back(effective_sp);
        }
        if (task.resume_context && !stream_json_session_id_.empty()) {
            args.push_back("--resume");
            args.push_back(stream_json_session_id_);
        }
        for (const auto& extra : splitCommandString(launch_profile_.args)) {
            args.push_back(extra);
        }
        std::vector<char*> argv = toArgv(args);

        const pid_t child_pid = ::fork();
        if (child_pid < 0) {
            closeIfValid(stdout_pipe[0]);
            closeIfValid(stdout_pipe[1]);
            closeIfValid(stdin_pipe[0]);
            closeIfValid(stdin_pipe[1]);
            last_error_ = std::strerror(errno);
            return false;
        }
        if (child_pid == 0) {
            ::dup2(stdin_pipe[0], STDIN_FILENO);
            ::dup2(stdout_pipe[1], STDOUT_FILENO);
            ::dup2(stdout_pipe[1], STDERR_FILENO);
            closeIfValid(stdout_pipe[0]);
            closeIfValid(stdout_pipe[1]);
            closeIfValid(stdin_pipe[0]);
            closeIfValid(stdin_pipe[1]);
            if (!working_directory_.empty()) {
                ::chdir(working_directory_.c_str());
            }
            ::execvp(argv.front(), argv.data());
            _exit(127);
        }

        pid_ = child_pid;
        read_fd_ = stdout_pipe[0];
        write_fd_ = stdin_pipe[1];
        closeIfValid(stdout_pipe[1]);
        closeIfValid(stdin_pipe[0]);
        setNonBlocking(read_fd_);
        has_live_process_ = true;
        std::string payload = user_prompt;
        const ssize_t ignored = ::write(write_fd_, payload.data(), payload.size());
        (void)ignored;
        closeIfValid(write_fd_);
        appendPlain("[Team App] stream-json run started\n");
        return true;
    }

    bool spawnLegacy(const PendingTurn& task) {
        int stdout_pipe[2] = {-1, -1};
        if (::pipe(stdout_pipe) != 0) {
            last_error_ = std::strerror(errno);
            return false;
        }
        std::string command = resolvedLaunchCommandPreviewPortable(
            LaunchProfile{
                .preset = launch_profile_.preset,
                .use_default = launch_profile_.use_default,
                .follow_default_launcher = launch_profile_.follow_default_launcher,
                .command = launch_profile_.command,
                .args = launch_profile_.args,
                .model = launch_profile_.model,
                .reasoning_effort = launch_profile_.reasoning_effort,
                .cwd = launch_profile_.cwd,
                .dangerous_mode = launch_profile_.dangerous_mode,
                .interactive_backend = launch_profile_.interactive_backend,
                .wizard_bridge_mode = launch_profile_.wizard_bridge_mode,
            });
        if (command.empty()) {
            command = "/bin/sh";
        }
        std::ostringstream shell;
        shell << "printf %s " << shellQuote(task.prompt) << " | " << command;
        if (!launch_profile_.args.empty()) {
            shell << ' ' << launch_profile_.args;
        }
        if (!launch_profile_.model.empty()) {
            shell << " --model " << shellQuote(launch_profile_.model);
        }
        if (!launch_profile_.reasoning_effort.empty() &&
            (launch_profile_.preset == LaunchPreset::ClaudeCode ||
             launch_profile_.preset == LaunchPreset::ClaudeLegacy)) {
            shell << " --effort " << shellQuote(launch_profile_.reasoning_effort);
        }

        const pid_t child_pid = ::fork();
        if (child_pid < 0) {
            closeIfValid(stdout_pipe[0]);
            closeIfValid(stdout_pipe[1]);
            last_error_ = std::strerror(errno);
            return false;
        }
        if (child_pid == 0) {
            ::dup2(stdout_pipe[1], STDOUT_FILENO);
            ::dup2(stdout_pipe[1], STDERR_FILENO);
            closeIfValid(stdout_pipe[0]);
            closeIfValid(stdout_pipe[1]);
            if (!working_directory_.empty()) {
                ::chdir(working_directory_.c_str());
            }
            ::execl("/bin/sh", "sh", "-lc", shell.str().c_str(), static_cast<char*>(nullptr));
            _exit(127);
        }

        pid_ = child_pid;
        read_fd_ = stdout_pipe[0];
        closeIfValid(stdout_pipe[1]);
        setNonBlocking(read_fd_);
        has_live_process_ = true;
        appendPlain("[Team App] legacy run started\n");
        return true;
    }

    bool readAvailable(int fd, bool feed_terminal) {
        bool emitted = false;
        char buffer[4096];
        // Read a bounded number of chunks per tick to avoid starving the main
        // run loop when multiple agents produce output simultaneously. The fd
        // is non-blocking, so ::read returns EAGAIN when exhausted.  Remaining
        // data will be picked up on the next 250ms tick.
        constexpr int kMaxChunksPerTick = 8;  // up to 32 KB per tick per fd
        for (int chunks = 0; chunks < kMaxChunksPerTick; ++chunks) {
            const ssize_t count = ::read(fd, buffer, sizeof(buffer));
            if (count > 0) {
                emitted = true;
                last_output_tick_ = monotonicTickMs();
                raw_output_buffer_.append(buffer, static_cast<std::size_t>(count));
                if (feed_terminal) {
                    terminal_.feed(std::string_view(buffer, static_cast<std::size_t>(count)));
                }
                if (transport_ == runtime::SessionTransport::ExecSingleTurn) {
                    appendCodexExecChunk(buffer, static_cast<std::size_t>(count));
                } else if (transport_ == runtime::SessionTransport::StreamJson) {
                    appendStreamJsonChunk(buffer, static_cast<std::size_t>(count));
                } else {
                    appendPlain(std::string(buffer, static_cast<std::size_t>(count)));
                }
                continue;
            }
            if (count == 0 || (count < 0 && errno != EAGAIN && errno != EWOULDBLOCK)) {
                closeIfValid(fd == master_fd_ ? master_fd_ : read_fd_);
            }
            break;
        }
        return emitted;
    }

    void appendPlain(const std::string& text) {
        if (text.empty()) {
            return;
        }
        output_buffer_ += text;
        pending_output_ += text;
        terminal_.feed(text);
    }

    void processCodexExecLine(std::string line) {
        while (!line.empty() && (line.back() == '\r' || line.back() == '\n')) {
            line.pop_back();
        }
        if (line.empty() || line.front() != '{') {
            return;
        }
        json event;
        try {
            event = json::parse(line);
        } catch (...) {
            return;
        }
        const std::string type = event.value("type", "");
        if (type == "thread.started") {
            const std::string thread_id = event.value("thread_id", "");
            if (current_run_turn_ && current_run_turn_->resume_context && !thread_id.empty()) {
                session_thread_id_ = thread_id;
            }
            if (!thread_id.empty()) {
                appendPlain("[Team App] thread: " + thread_id + "\n");
            }
            return;
        }
        if (type == "turn.started") {
            server_turn_started_ = true;
            awaiting_response_ = true;
            server_turn_started_tick_ = monotonicTickMs();
            appendPlain("[Team App] turn started\n");
            return;
        }
        if (type == "turn.completed") {
            awaiting_response_ = false;
            appendPlain("[Team App] turn completed\n");
            return;
        }
        if (type != "item.completed" || !event.contains("item")) {
            return;
        }
        const auto& item = event["item"];
        if (item.value("type", "") != "agent_message") {
            return;
        }
        const std::string text = item.value("text", "");
        if (text.empty()) {
            return;
        }
        if (!current_run_response_.empty()) {
            current_run_response_ += "\n";
        }
        current_run_response_ += text;
        appendPlain(text + "\n");
    }

    void appendCodexExecChunk(const char* data, std::size_t size) {
        exec_log_buffer_.append(data, size);
        json_line_buffer_.append(data, size);
        std::size_t newline = 0;
        while ((newline = json_line_buffer_.find('\n')) != std::string::npos) {
            std::string line = json_line_buffer_.substr(0, newline);
            json_line_buffer_.erase(0, newline + 1);
            processCodexExecLine(std::move(line));
        }
    }

    void processStreamJsonLine(std::string line) {
        while (!line.empty() && (line.back() == '\r' || line.back() == '\n')) {
            line.pop_back();
        }
        if (line.empty() || line.front() != '{') {
            return;
        }
        json event;
        try {
            event = json::parse(line);
        } catch (...) {
            return;
        }
        const std::string type = event.value("type", "");
        if (type == "stream_event" && event.contains("event")) {
            const auto& inner = event["event"];
            const std::string inner_type = inner.value("type", "");
            if (inner_type == "content_block_delta") {
                const std::string text =
                    inner.value("delta", json::object()).value("text", std::string{});
                if (!text.empty()) {
                    current_run_response_ += text;
                    appendPlain(text);
                }
                return;
            }
            if (inner_type == "message_start") {
                awaiting_response_ = true;
                server_turn_started_ = true;
                server_turn_started_tick_ = monotonicTickMs();
                return;
            }
            if (inner_type == "message_stop") {
                awaiting_response_ = false;
                return;
            }
            if (inner_type == "content_block_start" && inner.contains("content_block")) {
                const auto& block = inner["content_block"];
                if (block.value("type", "") == "tool_use") {
                    appendPlain("[Claude] tool: " + block.value("name", "unknown") + "\n");
                }
            }
            return;
        }
        if (type == "result") {
            const std::string session_id = event.value("session_id", "");
            if (!session_id.empty()) {
                stream_json_session_id_ = session_id;
            }
            awaiting_response_ = false;
            server_turn_started_ = false;
            server_turn_started_tick_ = 0;
            if (current_run_response_.empty()) {
                current_run_response_ = event.value("result", std::string{});
            }
        }
    }

    void appendStreamJsonChunk(const char* data, std::size_t size) {
        exec_log_buffer_.append(data, size);
        json_line_buffer_.append(data, size);
        std::size_t newline = 0;
        while ((newline = json_line_buffer_.find('\n')) != std::string::npos) {
            std::string line = json_line_buffer_.substr(0, newline);
            json_line_buffer_.erase(0, newline + 1);
            processStreamJsonLine(std::move(line));
        }
    }

    void finalizeExitedChild(int wait_status) {
        exit_code_ = WIFEXITED(wait_status) ? static_cast<std::uint32_t>(WEXITSTATUS(wait_status))
                                            : static_cast<std::uint32_t>(128 + WTERMSIG(wait_status));
        closeIfValid(master_fd_);
        closeIfValid(read_fd_);
        closeIfValid(write_fd_);
        pid_ = -1;

        if (interrupted_) {
            interrupted_ = false;
            awaiting_response_ = false;
            server_turn_started_ = false;
            server_turn_started_tick_ = 0;
            has_finished_run_ = false;
            current_run_turn_.reset();
            return;
        }

        const std::string response = trimAscii(current_run_response_);
        const std::string diagnostic = sanitizeDiagnostic(exec_log_buffer_);
        if (transport_ == runtime::SessionTransport::LegacyPipe) {
            if (current_run_turn_) {
                if (!response.empty()) {
                    completed_prompts_.push_back(
                        runtime::CompletedPrompt{current_run_turn_->tag, response});
                    status_ = runtime::SessionStatus::Done;
                } else {
                    failed_turn_ = runtime::FailedTurn{
                        current_run_turn_->prompt,
                        current_run_turn_->tag,
                        diagnostic,
                        exit_code_,
                        likelyTransientFailure(diagnostic),
                    };
                    status_ = runtime::SessionStatus::Error;
                }
            }
        } else if (!response.empty()) {
            completed_prompts_.push_back(
                runtime::CompletedPrompt{current_run_turn_ ? current_run_turn_->tag : std::string{},
                                         response});
            status_ = runtime::SessionStatus::Running;
        } else {
            failed_turn_ = runtime::FailedTurn{
                current_run_turn_ ? current_run_turn_->prompt : std::string{},
                current_run_turn_ ? current_run_turn_->tag : std::string{},
                diagnostic,
                exit_code_,
                likelyTransientFailure(diagnostic),
            };
            status_ = runtime::SessionStatus::Error;
        }

        awaiting_response_ = false;
        server_turn_started_ = false;
        server_turn_started_tick_ = 0;
        current_run_turn_.reset();
        current_run_response_.clear();
        json_line_buffer_.clear();
        has_finished_run_ = true;
    }

    std::string id_;
    std::string role_;
    std::wstring label_;
    runtime::LaunchProfile launch_profile_;
    runtime::SessionTransport transport_ = runtime::SessionTransport::LegacyPipe;
    runtime::SessionStatus status_ = runtime::SessionStatus::Starting;
    std::uint32_t exit_code_ = 0;
    std::string working_directory_;
    std::string session_thread_id_;
    std::string stream_json_session_id_;
    TerminalBuffer terminal_;
    std::deque<PendingTurn> queued_turns_;
    std::optional<PendingTurn> current_run_turn_;
    std::optional<runtime::FailedTurn> failed_turn_;
    std::deque<runtime::CompletedPrompt> completed_prompts_;
    std::string raw_output_buffer_;
    std::string output_buffer_;
    std::string pending_output_;
    std::string current_run_response_;
    std::string json_line_buffer_;
    std::string exec_log_buffer_;
    std::string last_error_;
    bool awaiting_response_ = false;
    bool has_finished_run_ = false;
    bool completion_handled_ = false;
    bool has_live_process_ = false;
    bool server_turn_started_ = false;
    bool interrupted_ = false;
    unsigned long long run_start_tick_ = 0;
    unsigned long long last_output_tick_ = 0;
    unsigned long long server_turn_started_tick_ = 0;
    pid_t pid_ = -1;
    int master_fd_ = -1;
    int read_fd_ = -1;
    int write_fd_ = -1;
};

class SessionManagerImpl final : public SessionManager {
public:
    [[nodiscard]] runtime::SessionOpenResult createSession(
        const runtime::SessionCreateRequest& request) override {
        auto session = std::make_unique<MacSession>(request);
        MacSession* raw = session.get();
        sessions_[request.id] = std::move(session);
        if (!trimAscii(request.initial_prompt).empty()) {
            const auto result = raw->queuePrompt(
                runtime::PromptRequest{request.initial_prompt, request.id + "-bootstrap", true, false});
            if (!result.ok()) {
                return {nullptr, result};
            }
        }
        return {raw, runtime::OperationResult::success()};
    }

    [[nodiscard]] runtime::SessionOpenResult restoreSession(const json& session_state) override {
        const std::string id = session_state.value("id", std::string{});
        if (id.empty()) {
            return {nullptr, runtime::OperationResult::failure("restored session is missing id")};
        }
        runtime::SessionCreateRequest request;
        request.id = id;
        request.role = session_state.value("role", std::string{});
        request.label = utf8ToWidePortable(session_state.value("label", std::string{}));
        if (session_state.contains("launch_profile") && session_state["launch_profile"].is_object()) {
            LaunchProfile profile = deserializeLaunchProfile(session_state["launch_profile"]);
            request.launch_profile = runtime::LaunchProfile{
                .preset = profile.preset,
                .use_default = profile.use_default,
                .follow_default_launcher = profile.follow_default_launcher,
                .command = profile.command,
                .args = profile.args,
                .model = profile.model,
                .reasoning_effort = profile.reasoning_effort,
                .cwd = profile.cwd,
                .dangerous_mode = profile.dangerous_mode,
                .interactive_backend = profile.interactive_backend,
                .wizard_bridge_mode = profile.wizard_bridge_mode,
            };
        }
        request.working_directory = session_state.value("working_directory", std::string{});
        auto session = std::make_unique<MacSession>(request);
        MacSession* raw = session.get();
        if (!raw->restore(session_state)) {
            return {nullptr, runtime::OperationResult::failure("restoreSession failed")};
        }
        sessions_[id] = std::move(session);
        return {raw, runtime::OperationResult::success()};
    }

    [[nodiscard]] runtime::Session* findSession(std::string_view id) override {
        if (auto it = sessions_.find(std::string(id)); it != sessions_.end()) {
            return it->second.get();
        }
        return nullptr;
    }

    [[nodiscard]] runtime::Session* findLatestSessionByPrefix(std::string_view prefix) override {
        runtime::Session* best = nullptr;
        for (auto& [id, session] : sessions_) {
            if (startsWith(id, prefix)) {
                best = session.get();
            }
        }
        return best;
    }

    [[nodiscard]] std::vector<runtime::Session*> allSessions() override {
        std::vector<runtime::Session*> out;
        out.reserve(sessions_.size());
        for (auto& [_, session] : sessions_) {
            out.push_back(session.get());
        }
        return out;
    }

    void pollOutput(const runtime::OutputCallback& on_output) override {
        for (auto& [_, session] : sessions_) {
            session->poll(on_output);
        }
    }

    void killAll() override {
        for (auto& [_, session] : sessions_) {
            session->kill();
        }
    }

    void clearAll() override {
        killAll();
        sessions_.clear();
    }

private:
    std::map<std::string, std::unique_ptr<MacSession>> sessions_;
};

} // namespace

SessionPreview makeInitialSessionPreview() {
    TeamWorkflowState wf;
    wf.phase = Phase::Planning;
    wf.run_mode = TeamRunMode::Full;
    wf.session_title = "macOS Team App";
    wf.current_task_utf8 =
        "Port Team App into the macOS shell while sharing the controller/runtime path.";
    wf.project_summary = "Shared workflow services are active. The AppKit shell now needs live runtime wiring.";
    wf.tree_agents = {
        TreeAgent{.id = "erasmus", .label = L"Erasmus", .role = "leader", .status = "waiting"},
        TreeAgent{.id = "fenrus", .label = L"Fenrus", .role = "leader", .status = "waiting"},
    };
    return buildSessionPreview(
        {.wf = wf,
         .prompt_text = wf.current_task_utf8,
         .backend_label = "mac-runtime",
         .summary_text = {},
         .selected_agent_id = "erasmus",
         .selected_terminal_agent_id = "erasmus",
         .transcript_for_agent = [](const std::string&) { return std::string{}; }});
}

std::unique_ptr<SessionManager> createSessionManager() {
    return std::make_unique<SessionManagerImpl>();
}

} // namespace team_app::mac
