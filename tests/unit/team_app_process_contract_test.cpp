#include <gtest/gtest.h>

#include <nlohmann/json.hpp>

#include <chrono>
#include <cstdlib>
#include <filesystem>
#include <fstream>
#include <optional>
#include <sstream>
#include <stdexcept>
#include <string>
#include <thread>
#include <utility>
#include <vector>

#if defined(__APPLE__) || defined(__linux__)
#include <csignal>
#include <sys/wait.h>
#include <unistd.h>
#endif

namespace {

using json = nlohmann::json;

std::filesystem::path repoRoot() {
    if (const char* env = std::getenv("WIZARD_TEAM_APP_TEST_REPO_ROOT")) {
        if (*env) {
            return std::filesystem::path(env);
        }
    }
#ifdef WIZARD_REPO_ROOT
    return std::filesystem::path(WIZARD_REPO_ROOT);
#else
    return std::filesystem::current_path();
#endif
}

std::filesystem::path defaultConsoleBinaryPath() {
#ifdef WIZARD_TEAM_APP_CONSOLE_BINARY
    return std::filesystem::path(WIZARD_TEAM_APP_CONSOLE_BINARY);
#else
    return {};
#endif
}

std::filesystem::path resolveConsoleBinaryPath() {
    if (const char* env = std::getenv("WIZARD_TEAM_APP_TEST_CONSOLE_BINARY")) {
        if (*env) {
            return std::filesystem::path(env);
        }
    }
    return defaultConsoleBinaryPath();
}

std::vector<json> loadJsonLines(const std::filesystem::path& path) {
    std::vector<json> lines;
    std::ifstream in(path, std::ios::binary);
    std::string line;
    while (std::getline(in, line)) {
        if (line.empty()) {
            continue;
        }
        lines.push_back(json::parse(line));
    }
    return lines;
}

#if defined(__APPLE__) || defined(__linux__)

struct ExecResult {
    int exit_code = -1;
    std::string output;
};

int decodeExitCode(int status) {
    if (WIFEXITED(status)) {
        return WEXITSTATUS(status);
    }
    if (WIFSIGNALED(status)) {
        return 128 + WTERMSIG(status);
    }
    return -1;
}

std::string readFromFd(int fd) {
    std::string output;
    char buffer[4096];
    while (true) {
        const ssize_t n = ::read(fd, buffer, sizeof(buffer));
        if (n > 0) {
            output.append(buffer, static_cast<size_t>(n));
            continue;
        }
        break;
    }
    return output;
}

ExecResult runScriptedConsole(
    const std::filesystem::path& binary,
    const std::vector<std::string>& commands,
    const std::vector<std::string>& extra_args = {},
    const std::vector<std::pair<std::string, std::string>>& env_overrides = {}) {
    int pipefd[2] = {-1, -1};
    if (::pipe(pipefd) != 0) {
        return {-1, "pipe() failed"};
    }

    pid_t pid = ::fork();
    if (pid < 0) {
        ::close(pipefd[0]);
        ::close(pipefd[1]);
        return {-1, "fork() failed"};
    }

    if (pid == 0) {
        ::close(pipefd[0]);
        ::dup2(pipefd[1], STDOUT_FILENO);
        ::dup2(pipefd[1], STDERR_FILENO);
        ::close(pipefd[1]);

        const std::filesystem::path root = repoRoot();
        if (!root.empty()) {
            (void)::chdir(root.c_str());
        }

        for (const auto& [key, value] : env_overrides) {
            ::setenv(key.c_str(), value.c_str(), 1);
        }

        std::vector<std::string> argv_storage;
        argv_storage.push_back(binary.string());
        for (const auto& arg : extra_args) {
            argv_storage.push_back(arg);
        }
        for (const auto& cmd : commands) {
            argv_storage.emplace_back("--cmd");
            argv_storage.push_back(cmd);
        }

        std::vector<char*> argv;
        argv.reserve(argv_storage.size() + 1);
        for (auto& arg : argv_storage) {
            argv.push_back(const_cast<char*>(arg.c_str()));
        }
        argv.push_back(nullptr);

        ::execv(binary.c_str(), argv.data());
        _exit(127);
    }

    ::close(pipefd[1]);
    const std::string output = readFromFd(pipefd[0]);
    ::close(pipefd[0]);

    int status = 0;
    (void)::waitpid(pid, &status, 0);
    return {decodeExitCode(status), output};
}

bool isProcessAlive(pid_t pid) {
    if (pid <= 0) {
        return false;
    }
    return ::kill(pid, 0) == 0;
}

class RunningConsoleInstance {
public:
    RunningConsoleInstance() = default;

    RunningConsoleInstance(pid_t pid, int stdin_fd, int stdout_fd)
        : pid_(pid), stdin_fd_(stdin_fd), stdout_fd_(stdout_fd) {}

    RunningConsoleInstance(const RunningConsoleInstance&) = delete;
    RunningConsoleInstance& operator=(const RunningConsoleInstance&) = delete;

    RunningConsoleInstance(RunningConsoleInstance&& other) noexcept {
        *this = std::move(other);
    }

    RunningConsoleInstance& operator=(RunningConsoleInstance&& other) noexcept {
        if (this == &other) {
            return *this;
        }
        cleanup();
        pid_ = other.pid_;
        stdin_fd_ = other.stdin_fd_;
        stdout_fd_ = other.stdout_fd_;
        other.pid_ = -1;
        other.stdin_fd_ = -1;
        other.stdout_fd_ = -1;
        return *this;
    }

    ~RunningConsoleInstance() { cleanup(); }

    [[nodiscard]] bool valid() const { return pid_ > 0; }
    [[nodiscard]] bool alive() const { return isProcessAlive(pid_); }

    void sendLine(const std::string& line) const {
        if (stdin_fd_ < 0) {
            return;
        }
        const std::string data = line + "\n";
        (void)::write(stdin_fd_, data.data(), data.size());
    }

    void closeStdin() {
        if (stdin_fd_ >= 0) {
            ::close(stdin_fd_);
            stdin_fd_ = -1;
        }
    }

    bool terminate(int signal_number) const {
        if (pid_ <= 0) {
            return false;
        }
        return ::kill(pid_, signal_number) == 0;
    }

    std::optional<int> waitForExit(int timeout_ms) {
        if (pid_ <= 0) {
            return std::nullopt;
        }

        const auto deadline = std::chrono::steady_clock::now() +
            std::chrono::milliseconds(timeout_ms);
        int status = 0;
        while (std::chrono::steady_clock::now() < deadline) {
            const pid_t waited = ::waitpid(pid_, &status, WNOHANG);
            if (waited == pid_) {
                pid_ = -1;
                closeStdin();
                if (stdout_fd_ >= 0) {
                    ::close(stdout_fd_);
                    stdout_fd_ = -1;
                }
                return decodeExitCode(status);
            }
            std::this_thread::sleep_for(std::chrono::milliseconds(20));
        }
        return std::nullopt;
    }

    static std::optional<RunningConsoleInstance> launch(
        const std::filesystem::path& binary,
        const std::vector<std::pair<std::string, std::string>>& env_overrides = {}) {
        int stdin_pipe[2] = {-1, -1};
        int stdout_pipe[2] = {-1, -1};
        if (::pipe(stdin_pipe) != 0 || ::pipe(stdout_pipe) != 0) {
            if (stdin_pipe[0] >= 0) {
                ::close(stdin_pipe[0]);
            }
            if (stdin_pipe[1] >= 0) {
                ::close(stdin_pipe[1]);
            }
            if (stdout_pipe[0] >= 0) {
                ::close(stdout_pipe[0]);
            }
            if (stdout_pipe[1] >= 0) {
                ::close(stdout_pipe[1]);
            }
            return std::nullopt;
        }

        const pid_t pid = ::fork();
        if (pid < 0) {
            ::close(stdin_pipe[0]);
            ::close(stdin_pipe[1]);
            ::close(stdout_pipe[0]);
            ::close(stdout_pipe[1]);
            return std::nullopt;
        }

        if (pid == 0) {
            ::close(stdin_pipe[1]);
            ::close(stdout_pipe[0]);

            ::dup2(stdin_pipe[0], STDIN_FILENO);
            ::dup2(stdout_pipe[1], STDOUT_FILENO);
            ::dup2(stdout_pipe[1], STDERR_FILENO);

            ::close(stdin_pipe[0]);
            ::close(stdout_pipe[1]);

            const std::filesystem::path root = repoRoot();
            if (!root.empty()) {
                (void)::chdir(root.c_str());
            }

            for (const auto& [key, value] : env_overrides) {
                ::setenv(key.c_str(), value.c_str(), 1);
            }

            std::vector<std::string> argv_storage{binary.string()};
            std::vector<char*> argv;
            argv.reserve(argv_storage.size() + 1);
            for (auto& arg : argv_storage) {
                argv.push_back(const_cast<char*>(arg.c_str()));
            }
            argv.push_back(nullptr);

            ::execv(binary.c_str(), argv.data());
            _exit(127);
        }

        ::close(stdin_pipe[0]);
        ::close(stdout_pipe[1]);

        return RunningConsoleInstance(pid, stdin_pipe[1], stdout_pipe[0]);
    }

private:
    void cleanup() {
        if (pid_ > 0 && alive()) {
            (void)::kill(pid_, SIGTERM);
            (void)waitForExit(2000);
        }
        closeStdin();
        if (stdout_fd_ >= 0) {
            ::close(stdout_fd_);
            stdout_fd_ = -1;
        }
    }

    pid_t pid_ = -1;
    int stdin_fd_ = -1;
    int stdout_fd_ = -1;
};

bool waitForPath(const std::filesystem::path& path, int timeout_ms) {
    const auto deadline = std::chrono::steady_clock::now() +
        std::chrono::milliseconds(timeout_ms);
    std::error_code ec;
    while (std::chrono::steady_clock::now() < deadline) {
        if (std::filesystem::exists(path, ec)) {
            return true;
        }
        std::this_thread::sleep_for(std::chrono::milliseconds(25));
    }
    return std::filesystem::exists(path, ec);
}

std::optional<json> responseForSeq(const std::filesystem::path& path, int seq) {
    std::ifstream in(path, std::ios::binary);
    std::string line;
    while (std::getline(in, line)) {
        if (line.empty()) {
            continue;
        }
        try {
            const json payload = json::parse(line);
            if (payload.value("seq", 0) == seq) {
                return std::optional<json>{payload};
            }
        } catch (...) {
            continue;
        }
    }
    return std::nullopt;
}

json sendAutomationRequest(const std::filesystem::path& cmd_path,
                           const std::filesystem::path& resp_path,
                           int seq,
                           json payload,
                           int timeout_ms = 5000) {
    payload["seq"] = seq;
    const std::filesystem::path tmp_path = cmd_path.string() + ".tmp";
    std::ofstream out(tmp_path, std::ios::binary | std::ios::trunc);
    if (!out.good()) {
        throw std::runtime_error("failed to write automation request");
    }
    out << payload.dump();
    out.close();
    std::filesystem::rename(tmp_path, cmd_path);

    const auto deadline = std::chrono::steady_clock::now() +
        std::chrono::milliseconds(timeout_ms);
    while (std::chrono::steady_clock::now() < deadline) {
        if (auto response = responseForSeq(resp_path, seq)) {
            return *response;
        }
        std::this_thread::sleep_for(std::chrono::milliseconds(50));
    }
    std::ostringstream message;
    message << "timed out waiting for automation response seq=" << seq;
    throw std::runtime_error(message.str());
}

#endif // defined(__APPLE__) || defined(__linux__)

} // namespace

#if defined(__APPLE__) || defined(__linux__)

TEST(TeamAppProcessContractTest, LaunchInstanceSmokeStatusAndExit) {
    const std::filesystem::path binary = resolveConsoleBinaryPath();
    if (binary.empty() || !std::filesystem::exists(binary)) {
        GTEST_SKIP() << "console Team App binary not found: " << binary;
    }

    const ExecResult result = runScriptedConsole(binary, {"status", "exit"});
    EXPECT_EQ(result.exit_code, 0);
    EXPECT_NE(result.output.find("Wizard Team App Console"), std::string::npos);
    EXPECT_NE(result.output.find("Mode:"), std::string::npos);
}

TEST(TeamAppProcessContractTest, TargetedCloseLeavesOtherSpawnedInstanceAlive) {
    const std::filesystem::path binary = resolveConsoleBinaryPath();
    if (binary.empty() || !std::filesystem::exists(binary)) {
        GTEST_SKIP() << "console Team App binary not found: " << binary;
    }

    auto proc_a = RunningConsoleInstance::launch(binary);
    auto proc_b = RunningConsoleInstance::launch(binary);
    ASSERT_TRUE(proc_a.has_value());
    ASSERT_TRUE(proc_b.has_value());

    std::this_thread::sleep_for(std::chrono::milliseconds(300));
    ASSERT_TRUE(proc_a->alive());
    ASSERT_TRUE(proc_b->alive());

    ASSERT_TRUE(proc_a->terminate(SIGTERM));
    const auto exit_a = proc_a->waitForExit(5000);
    ASSERT_TRUE(exit_a.has_value());
    EXPECT_TRUE(proc_b->alive());

    ASSERT_TRUE(proc_b->terminate(SIGTERM));
    const auto exit_b = proc_b->waitForExit(5000);
    ASSERT_TRUE(exit_b.has_value());
    EXPECT_EQ(*exit_b, 128 + SIGTERM);
}

TEST(TeamAppProcessContractTest, PromptAndFollowUpDispatchWithFakeBackend) {
    const std::filesystem::path binary = resolveConsoleBinaryPath();
    if (binary.empty() || !std::filesystem::exists(binary)) {
        GTEST_SKIP() << "console Team App binary not found: " << binary;
    }

    const std::filesystem::path root = repoRoot();
    const std::filesystem::path fake_agent = root / "src" / "team_app" / "fake_agent.py";
    if (!std::filesystem::exists(fake_agent)) {
        GTEST_SKIP() << "fake_agent.py missing: " << fake_agent;
    }

    const std::filesystem::path temp_root = std::filesystem::temp_directory_path() /
        ("team_app_process_contract_" +
         std::to_string(std::chrono::steady_clock::now().time_since_epoch().count()));
    std::filesystem::create_directories(temp_root);

    const std::filesystem::path capture_path = temp_root / "fake_agent_capture.jsonl";
    const std::filesystem::path state_path = temp_root / "fake_agent_state.json";

    const std::vector<std::string> commands = {
        "set mode simple",
        "set launcher custom-legacy",
        "set command python3 " + fake_agent.string(),
        "prompt Build a quick smoke test task",
        "followup Add one verification follow-up",
        "exit",
    };

    const ExecResult result = runScriptedConsole(
        binary,
        commands,
        {},
        {
            {"WIZARD_FAKE_AGENT_CAPTURE_PATH", capture_path.string()},
            {"WIZARD_FAKE_AGENT_STATE", state_path.string()},
        });

    if (result.output.find("runtime host is a stub") != std::string::npos) {
        GTEST_SKIP() << "runtime host is not implemented on this platform build";
    }

    EXPECT_EQ(result.exit_code, 0);
    ASSERT_TRUE(std::filesystem::exists(capture_path))
        << "fake backend did not capture prompts. Output:\n"
        << result.output;

    const std::vector<json> entries = loadJsonLines(capture_path);
    ASSERT_FALSE(entries.empty());

    bool saw_initial_prompt = false;
    for (const auto& entry : entries) {
        const std::string prompt = entry.value("prompt", std::string{});
        if (prompt.find("Build a quick smoke test task") != std::string::npos) {
            saw_initial_prompt = true;
        }
    }

    EXPECT_TRUE(saw_initial_prompt);
    EXPECT_NE(result.output.find("Follow-up sent to Erasmus."), std::string::npos);

    std::error_code ec;
    std::filesystem::remove_all(temp_root, ec);
}

TEST(TeamAppProcessContractTest, FocusedTerminalModeRoutesUserInputToSelectedAgent) {
    const std::filesystem::path binary = resolveConsoleBinaryPath();
    if (binary.empty() || !std::filesystem::exists(binary)) {
        GTEST_SKIP() << "console Team App binary not found: " << binary;
    }

    const std::filesystem::path root = repoRoot();
    const std::filesystem::path fake_agent = root / "src" / "team_app" / "fake_agent.py";
    if (!std::filesystem::exists(fake_agent)) {
        GTEST_SKIP() << "fake_agent.py missing: " << fake_agent;
    }

    const std::filesystem::path temp_root = std::filesystem::temp_directory_path() /
        ("team_app_console_terminal_mode_" +
         std::to_string(std::chrono::steady_clock::now().time_since_epoch().count()));
    std::filesystem::create_directories(temp_root);

    const std::filesystem::path capture_path = temp_root / "fake_agent_capture.jsonl";
    const std::filesystem::path state_path = temp_root / "fake_agent_state.json";

    auto runtime = RunningConsoleInstance::launch(binary, {
        {"WIZARD_FAKE_AGENT_CAPTURE_PATH", capture_path.string()},
        {"WIZARD_FAKE_AGENT_STATE", state_path.string()},
    });
    ASSERT_TRUE(runtime.has_value());

    runtime->sendLine("set mode simple");
    runtime->sendLine("launcher custom-legacy");
    runtime->sendLine(std::string("set command python3 ") + fake_agent.string());
    runtime->sendLine("prompt Build a focused terminal routing test");
    std::this_thread::sleep_for(std::chrono::milliseconds(400));
    runtime->sendLine("terminal erasmus");
    runtime->sendLine("Send a terminal-focused follow-up");
    runtime->sendLine("/exit");
    runtime->sendLine("exit");

    const auto exit_code = runtime->waitForExit(5000);
    ASSERT_TRUE(exit_code.has_value());
    EXPECT_EQ(*exit_code, 0);

    ASSERT_TRUE(std::filesystem::exists(capture_path));
    const std::vector<json> entries = loadJsonLines(capture_path);
    ASSERT_GE(entries.size(), 2u);

    bool saw_initial_prompt = false;
    bool saw_terminal_prompt = false;
    for (const auto& entry : entries) {
        const std::string prompt = entry.value("prompt", std::string{});
        if (prompt.find("Build a focused terminal routing test") != std::string::npos) {
            saw_initial_prompt = true;
        }
        if (prompt.find("Send a terminal-focused follow-up") != std::string::npos) {
            saw_terminal_prompt = true;
        }
    }

    EXPECT_TRUE(saw_initial_prompt);
    EXPECT_TRUE(saw_terminal_prompt);

    std::error_code ec;
    std::filesystem::remove_all(temp_root, ec);
}

TEST(TeamAppProcessContractTest, RestoreRoundTripAcrossSpawnedInstances) {
    const std::filesystem::path binary = resolveConsoleBinaryPath();
    if (binary.empty() || !std::filesystem::exists(binary)) {
        GTEST_SKIP() << "console Team App binary not found: " << binary;
    }

    const ExecResult launch_result = runScriptedConsole(binary, {"status", "exit"});
    ASSERT_EQ(launch_result.exit_code, 0);

    const std::filesystem::path temp_root = std::filesystem::temp_directory_path() /
        ("team_app_restore_roundtrip_" +
         std::to_string(std::chrono::steady_clock::now().time_since_epoch().count()));
    std::filesystem::create_directories(temp_root);

    const std::filesystem::path restore_path = temp_root / "session_restore.json";
    const json restore_payload = {
        {"session_id", "roundtrip-session"},
        {"current_task", "Validate restore handoff"},
        {"team_mode", "simple"},
        {"phase", "complete"},
        {"session_title", "Roundtrip Restore"},
        {"chat_lines", json::array({json{{"sender", "System"}, {"text", "restored"}, {"plan_related", true}}})},
    };
    std::ofstream out(restore_path, std::ios::binary | std::ios::trunc);
    ASSERT_TRUE(out.good());
    out << restore_payload.dump(2);
    out.close();

    const ExecResult restore_result = runScriptedConsole(
        binary,
        {"status", "exit"},
        {"--restore-run", restore_path.string()});

    EXPECT_EQ(restore_result.exit_code, 0);
    EXPECT_NE(restore_result.output.find("Session restored."), std::string::npos)
        << restore_result.output;

    std::error_code ec;
    std::filesystem::remove_all(temp_root, ec);
}

TEST(TeamAppProcessContractTest, StartupTaskArgumentBootstrapsConsoleRun) {
    const std::filesystem::path binary = resolveConsoleBinaryPath();
    if (binary.empty() || !std::filesystem::exists(binary)) {
        GTEST_SKIP() << "console Team App binary not found: " << binary;
    }

    const ExecResult result = runScriptedConsole(
        binary,
        {"status", "exit"},
        {"--startup-task", "Bootstrap from startup argument"});

    EXPECT_EQ(result.exit_code, 0);
    EXPECT_NE(result.output.find("Task started in"), std::string::npos)
        << result.output;
    EXPECT_NE(result.output.find("Bootstrap from startup argument"), std::string::npos)
        << result.output;
}

TEST(TeamAppProcessContractTest, ConsoleAutomationActionsMirrorRuntimeShellControls) {
    const std::filesystem::path binary = resolveConsoleBinaryPath();
    if (binary.empty() || !std::filesystem::exists(binary)) {
        GTEST_SKIP() << "console Team App binary not found: " << binary;
    }

    const std::filesystem::path temp_root = std::filesystem::temp_directory_path() /
        ("team_app_console_automation_" +
         std::to_string(std::chrono::steady_clock::now().time_since_epoch().count()));
    const std::filesystem::path artifact_dir = temp_root / "transient";
    const std::filesystem::path run_artifact_dir = temp_root / "runs";
    const std::filesystem::path shared_run_root = temp_root / "shared_runs";
    std::filesystem::create_directories(artifact_dir);
    std::filesystem::create_directories(run_artifact_dir);
    std::filesystem::create_directories(shared_run_root);

    constexpr const char* prefix = "_console_contract";
    const std::filesystem::path cmd_path = artifact_dir / (std::string(prefix) + "_cmd.json");
    const std::filesystem::path resp_path = artifact_dir / (std::string(prefix) + "_resp.jsonl");

    auto runtime = RunningConsoleInstance::launch(binary, {
        {"WIZARD_TEAM_APP_AUTOMATION_PREFIX", prefix},
        {"WIZARD_TEAM_APP_HEADLESS_PROMPTS", "1"},
        {"WIZARD_TEAM_APP_NO_ACTIVATE", "1"},
        {"WIZARD_TEAM_APP_KEEP_AUTOMATION_ARTIFACTS", "1"},
        {"WIZARD_TEAM_APP_TEMP_DIR", artifact_dir.string()},
        {"WIZARD_TEAM_APP_RUN_ARTIFACT_DIR", run_artifact_dir.string()},
        {"WIZARD_TEAM_APP_RUN_ARTIFACT_ROOT", shared_run_root.string()},
    });
    ASSERT_TRUE(runtime.has_value());
    ASSERT_TRUE(waitForPath(resp_path, 5000));

    const json snapshot = sendAutomationRequest(cmd_path, resp_path, 1, {{"cmd", "snapshot"}});
    ASSERT_EQ(snapshot.value("status", std::string{}), "ok");
    EXPECT_EQ(snapshot.value("default_provider", std::string{}), "codex");
    ASSERT_TRUE(snapshot.contains("default_profile"));
    EXPECT_EQ(snapshot["default_profile"].value("preset", std::string{}), "codex");
    EXPECT_EQ(snapshot["default_profile"].value("wizard_bridge_mode", std::string{}), "safe_filtered");
    const std::filesystem::path restore_state_path =
        std::filesystem::u8path(snapshot.value("restore_state_path", std::string{}));
    ASSERT_FALSE(restore_state_path.empty());

    const std::filesystem::path seed_restore_path = temp_root / "seed_restore.json";
    const json seed_restore_payload = {
        {"version", 1},
        {"session_id", "console-shell-seed"},
        {"current_task", "Validate runtime-shell restore coverage"},
        {"team_mode", "simple"},
        {"phase", "complete"},
        {"session_title", "Console Shell Seed"},
        {"selected_agent_id", "worker-1"},
        {"selected_terminal_agent_id", "worker-1"},
        {"chat_lines", json::array({json{{"sender", "System"}, {"text", "seeded"}, {"plan_related", true}}})},
        {"pending_agent_resumes", json{
            {"worker-1", json{
                {"prompt", "Retry the stalled validation step"},
                {"tag", "worker"},
                {"detail", "Waiting for manual resume after a retry loop."},
                {"wait_for_network", false},
                {"automatic_retry", false},
                {"resume_attempts", 2},
                {"queued_tick", 1},
                {"next_retry_tick", 0},
            }},
        }},
        {"tree_agents", json::array({json{
            {"id", "erasmus"},
            {"title", "Erasmus"},
            {"role", "leader"},
            {"status", "complete"},
            {"children", json::array({json{
                {"id", "worker-1"},
                {"title", "Worker 1"},
                {"role", "worker"},
                {"status", "paused"},
                {"children", json::array()},
            }})},
        }})},
    };
    {
        std::ofstream out(seed_restore_path, std::ios::binary | std::ios::trunc);
        ASSERT_TRUE(out.good());
        out << seed_restore_payload.dump(2);
    }

    const json restored = sendAutomationRequest(
        cmd_path,
        resp_path,
        2,
        {{"cmd", "restore_session"}, {"path", seed_restore_path.string()}});
    ASSERT_EQ(restored.value("status", std::string{}), "ok");

    const json select_worker = sendAutomationRequest(
        cmd_path,
        resp_path,
        3,
        {{"cmd", "select_agent"}, {"agent_id", "worker-1"}, {"switch_to_terminal", true}});
    ASSERT_EQ(select_worker.value("status", std::string{}), "ok");
    EXPECT_EQ(select_worker.value("selected_agent", std::string{}), "worker-1");

    const json inspect_attention = sendAutomationRequest(
        cmd_path,
        resp_path,
        4,
        {{"cmd", "inspect"}, {"include_chat", false}, {"include_summary", false}, {"include_terminals", false}});
    ASSERT_EQ(inspect_attention.value("status", std::string{}), "ok");
    const json attention_snapshot = inspect_attention.value("snapshot", json::object());
    ASSERT_TRUE(inspect_attention.contains("snapshot_rev"));
    ASSERT_TRUE(attention_snapshot.contains("agent_needs_attention_by_agent"));
    ASSERT_TRUE(attention_snapshot["agent_needs_attention_by_agent"].is_object());
    EXPECT_TRUE(attention_snapshot["agent_needs_attention_by_agent"].value("worker-1", false));
    ASSERT_TRUE(attention_snapshot.contains("agent_attention_summary_by_agent"));
    ASSERT_TRUE(attention_snapshot["agent_attention_summary_by_agent"].is_object());
    EXPECT_NE(
        attention_snapshot["agent_attention_summary_by_agent"].value("worker-1", std::string{}).find("manual resume"),
        std::string::npos);

    const std::string attention_snapshot_rev =
        inspect_attention.value("snapshot_rev", std::string{});
    const json inspect_attention_unchanged = sendAutomationRequest(
        cmd_path,
        resp_path,
        5,
        {{"cmd", "inspect"},
         {"include_chat", false},
         {"include_summary", false},
         {"include_terminals", false},
         {"snapshot_rev", attention_snapshot_rev}});
    ASSERT_EQ(inspect_attention_unchanged.value("status", std::string{}), "ok");
    EXPECT_EQ(inspect_attention_unchanged.value("snapshot_rev", std::string{}),
              attention_snapshot_rev);
    EXPECT_FALSE(inspect_attention_unchanged.contains("snapshot"));

    const json force_codex = sendAutomationRequest(
        cmd_path, resp_path, 6, {{"cmd", "ui_invoke"}, {"action", "agent_force_codex"}});
    EXPECT_EQ(force_codex.value("status", std::string{}), "ok");

    const json inspect_codex = sendAutomationRequest(
        cmd_path,
        resp_path,
        7,
        {{"cmd", "inspect"}, {"include_chat", false}, {"include_summary", false}, {"include_terminals", false}});
    ASSERT_EQ(inspect_codex.value("status", std::string{}), "ok");
    const json codex_snapshot = inspect_codex.value("snapshot", json::object());
    ASSERT_TRUE(codex_snapshot.contains("desired_launch_profile_by_agent"));
    ASSERT_TRUE(codex_snapshot["desired_launch_profile_by_agent"].is_object());
    ASSERT_TRUE(codex_snapshot["desired_launch_profile_by_agent"].contains("worker-1"));
    EXPECT_EQ(
        codex_snapshot["desired_launch_profile_by_agent"]["worker-1"].value("preset", std::string{}),
        "codex");
    EXPECT_FALSE(
        codex_snapshot["desired_launch_profile_by_agent"]["worker-1"].value("use_default", true));

    const json use_default = sendAutomationRequest(
        cmd_path, resp_path, 8, {{"cmd", "ui_invoke"}, {"action", "agent_use_default"}});
    EXPECT_EQ(use_default.value("status", std::string{}), "ok");

    const json inspect_default = sendAutomationRequest(
        cmd_path,
        resp_path,
        9,
        {{"cmd", "inspect"}, {"include_chat", false}, {"include_summary", false}, {"include_terminals", false}});
    ASSERT_EQ(inspect_default.value("status", std::string{}), "ok");
    const json default_snapshot = inspect_default.value("snapshot", json::object());
    ASSERT_TRUE(default_snapshot.contains("desired_launch_profile_by_agent"));
    ASSERT_TRUE(default_snapshot["desired_launch_profile_by_agent"].is_object());
    ASSERT_TRUE(default_snapshot["desired_launch_profile_by_agent"].contains("worker-1"));
    EXPECT_TRUE(
        default_snapshot["desired_launch_profile_by_agent"]["worker-1"].value("use_default", false));

    const json set_model = sendAutomationRequest(
        cmd_path,
        resp_path,
        10,
        {{"cmd", "set_agent_model_override"}, {"agent_id", "worker-1"}, {"model", "gpt-5.5"}});
    EXPECT_EQ(set_model.value("status", std::string{}), "ok");

    const json inspect_model = sendAutomationRequest(
        cmd_path,
        resp_path,
        11,
        {{"cmd", "inspect"}, {"include_chat", false}, {"include_summary", false}, {"include_terminals", false}});
    ASSERT_EQ(inspect_model.value("status", std::string{}), "ok");
    const json model_snapshot = inspect_model.value("snapshot", json::object());
    ASSERT_TRUE(model_snapshot.contains("desired_launch_profile_by_agent"));
    ASSERT_TRUE(model_snapshot["desired_launch_profile_by_agent"].is_object());
    ASSERT_TRUE(model_snapshot["desired_launch_profile_by_agent"].contains("worker-1"));
    EXPECT_EQ(
        model_snapshot["desired_launch_profile_by_agent"]["worker-1"].value("preset", std::string{}),
        "codex");
    EXPECT_EQ(
        model_snapshot["desired_launch_profile_by_agent"]["worker-1"].value("model", std::string{}),
        "gpt-5.5");

    const json set_startup_profile = sendAutomationRequest(
        cmd_path,
        resp_path,
        12,
        {{"cmd", "set_startup_profile"},
         {"team_mode", "full"},
         {"launcher_preset", "codex"},
         {"fenrus_launcher", "default"},
         {"dangerous_mode", false},
         {"command", "python"},
         {"args", "src/team_app/fake_agent.py --profile-sync-marker"},
         {"model", "gpt-5.5"},
         {"reasoning_effort", "high"}});
    EXPECT_EQ(set_startup_profile.value("status", std::string{}), "ok");
    EXPECT_EQ(set_startup_profile.value("team_mode", std::string{}), "full");
    ASSERT_TRUE(set_startup_profile.contains("default_profile"));
    EXPECT_EQ(
        set_startup_profile["default_profile"].value("preset", std::string{}),
        "codex");
    EXPECT_FALSE(
        set_startup_profile["default_profile"].value("dangerous_mode", true));
    EXPECT_EQ(
        set_startup_profile["default_profile"].value("command", std::string{}),
        "python");
    EXPECT_EQ(
        set_startup_profile["default_profile"].value("args", std::string{}),
        "src/team_app/fake_agent.py --profile-sync-marker");

    const json inspect_startup_profile = sendAutomationRequest(
        cmd_path,
        resp_path,
        13,
        {{"cmd", "inspect"}, {"include_chat", false}, {"include_summary", false}, {"include_terminals", false}});
    ASSERT_EQ(inspect_startup_profile.value("status", std::string{}), "ok");
    const json startup_snapshot = inspect_startup_profile.value("snapshot", json::object());
    EXPECT_EQ(startup_snapshot.value("team_mode", std::string{}), "full");
    ASSERT_TRUE(startup_snapshot.contains("default_profile"));
    EXPECT_EQ(startup_snapshot["default_profile"].value("preset", std::string{}), "codex");
    EXPECT_EQ(
        startup_snapshot["default_profile"].value("model", std::string{}),
        "gpt-5.5");
    EXPECT_EQ(
        startup_snapshot["default_profile"].value("reasoning_effort", std::string{}),
        "high");
    EXPECT_EQ(
        startup_snapshot["default_profile"].value("command", std::string{}),
        "python");
    EXPECT_EQ(
        startup_snapshot["default_profile"].value("args", std::string{}),
        "src/team_app/fake_agent.py --profile-sync-marker");
    EXPECT_FALSE(
        startup_snapshot["default_profile"].value("dangerous_mode", true));
    EXPECT_EQ(
        startup_snapshot.value("fenrus_launcher_selection", std::string{}),
        "default");

    const json interrupt = sendAutomationRequest(
        cmd_path, resp_path, 14, {{"cmd", "ui_invoke"}, {"action", "interrupt_selected_agent"}});
    EXPECT_EQ(interrupt.value("status", std::string{}), "ok");

    const json oversight = sendAutomationRequest(
        cmd_path, resp_path, 15, {{"cmd", "ui_invoke"}, {"action", "force_oversight"}});
    EXPECT_EQ(oversight.value("status", std::string{}), "ok");

    const json health = sendAutomationRequest(
        cmd_path, resp_path, 16, {{"cmd", "ui_invoke"}, {"action", "health_check"}});
    EXPECT_EQ(health.value("status", std::string{}), "ok");

    const json resume = sendAutomationRequest(
        cmd_path, resp_path, 17, {{"cmd", "ui_invoke"}, {"action", "resume_pending_agents"}});
    EXPECT_EQ(resume.value("status", std::string{}), "ok");

    const json flush = sendAutomationRequest(
        cmd_path, resp_path, 18, {{"cmd", "ui_invoke"}, {"action", "flush_snapshot"}});
    EXPECT_EQ(flush.value("status", std::string{}), "ok");

    bool saw_recent_restore = false;
    for (int attempt = 0; attempt < 10; ++attempt) {
        const json inspect = sendAutomationRequest(
            cmd_path,
            resp_path,
            40 + attempt,
            {{"cmd", "inspect"}, {"include_chat", false}, {"include_summary", false}, {"include_terminals", false}});
        const auto restore_refs = inspect.contains("snapshot") && inspect["snapshot"].is_object()
            ? inspect["snapshot"].value("restore_refs", json::object())
            : json::object();
        if (restore_refs.value("latest_recent_restore_state_path", std::string{}) == restore_state_path.string()) {
            saw_recent_restore = true;
            break;
        }
        std::this_thread::sleep_for(std::chrono::milliseconds(100));
    }
    EXPECT_TRUE(saw_recent_restore);

    const json restore_latest = sendAutomationRequest(
        cmd_path, resp_path, 70, {{"cmd", "ui_invoke"}, {"action", "restore_latest_session"}});
    EXPECT_EQ(restore_latest.value("status", std::string{}), "ok");

    const json close = sendAutomationRequest(
        cmd_path, resp_path, 71, {{"cmd", "ui_invoke"}, {"action", "close_app"}});
    EXPECT_EQ(close.value("status", std::string{}), "ok");

    const auto exit_code = runtime->waitForExit(5000);
    ASSERT_TRUE(exit_code.has_value());
    EXPECT_EQ(*exit_code, 0);

    std::error_code ec;
    std::filesystem::remove_all(temp_root, ec);
}

#else

TEST(TeamAppProcessContractTest, UnsupportedPlatform) {
    GTEST_SKIP() << "process-backed Team App contract tests require POSIX process primitives";
}

#endif
