#pragma once

#include <windows.h>

#include <atomic>
#include <deque>
#include <filesystem>
#include <functional>
#include <mutex>
#include <optional>
#include <string>
#include <thread>
#include <vector>

#include <nlohmann/json.hpp>

#include "terminal_buffer.h"
#include "vtparse.h"

enum class AgentStatus { Starting, Running, Done, Error };

enum class LaunchPreset {
    ClaudeCode,
    Codex,
    ClaudeLegacy,
    CustomLegacy,
    Gemini,
};

enum class SessionBackend {
    ConPty,
    LegacyPipe,
    StreamJson,
};

struct LaunchProfile {
    LaunchPreset preset = LaunchPreset::ClaudeCode;
    bool use_default = true;
    bool follow_default_launcher = false;
    std::string command;
    std::string args;
    std::string model;
    std::string cwd;
    bool dangerous_mode = true;
    SessionBackend interactive_backend = SessionBackend::ConPty;
};

struct CompletedPrompt {
    std::string tag;
    std::string response;
};

struct FailedRun {
    std::string prompt;
    std::string tag;
    std::string detail;
    DWORD exit_code = 0;
    bool likely_transient = false;
};

struct CommandResult {
    bool success = false;
    std::string output;
    std::string stdout_output;
    std::string stderr_output;
    int exit_code = -1;
    bool timed_out = false;
    std::string command_preview;
};

struct AgentProcess {
    std::string id;
    std::string role;
    std::wstring label;
    LaunchProfile launch_profile;
    SessionBackend backend = SessionBackend::LegacyPipe;
    AgentStatus status = AgentStatus::Starting;
    DWORD exitCode = 0;

    HANDLE hProcess = nullptr;
    HANDLE hOutputRead = nullptr;
    HANDLE hInputWrite = nullptr;
    HANDLE hPseudoConsole = nullptr;

    mutable std::mutex outputMutex;
    std::string rawOutputBuffer;
    std::string outputBuffer;
    std::string pendingOutput;
    bool hasNewOutput = false;
    bool completionHandled = false;

    team_app::TerminalBuffer terminal;
    std::thread readerThread;
    HWND notifyHwnd = nullptr;

    bool spawn(const LaunchProfile& profile, const std::string& initialPrompt, const std::string& cwd);
    bool queuePrompt(const std::string& prompt, const std::string& tag, bool resume_context = true,
                     bool prioritize = false);
    void sendInput(const std::string& text, bool append_newline = true);
    void resizeTerminal(short cols, short rows);
    void kill();
    std::string drainOutput();
    std::optional<CompletedPrompt> drainCompletedPrompt();
    bool awaitingResponse() const;
    bool hasFinishedRun() const { return runFinished_.load(); }
    bool usesCodexExecTransport() const { return codexExecTransport_; }
    bool usesStreamJsonTransport() const { return streamJsonTransport_; }
    bool usesExecTransport() const { return codexExecTransport_ || streamJsonTransport_; }
    bool finalizeFinishedRun();
    std::optional<FailedRun> failedRun() const;
    void clearFailedRun();
    bool interruptActiveRun(const std::string& reason = {}, bool requeue_active_task = false);
    bool abortStalledRun(const std::string& reason);
    double sampleCpuUsagePercent() const;
    nlohmann::json snapshotState() const;
    bool restoreState(const nlohmann::json& state);
    bool resumeRestoredQueue();
    void applyLaunchProfile(const LaunchProfile& profile);
    bool isDone() const { return status == AgentStatus::Done || status == AgentStatus::Error; }
    bool isInteractive() const { return backend == SessionBackend::ConPty; }
    std::string providerName() const;
    unsigned long long runDurationMs() const;
    unsigned long long idleDurationMs() const;
    bool waitingForServerReply() const { return awaitingServerReply_.load(); }
    bool serverTurnStarted() const { return serverTurnStarted_.load(); }
    unsigned long long serverWaitDurationMs() const;
    std::string activeTaskTag() const;
    bool hasTagActiveOrQueued(const std::string& tag_prefix) const;

    ~AgentProcess();

private:
    struct ActiveTask {
        std::string tag;
        size_t search_pos = 0;
        bool skip_echo_pair = true;
        bool resume_context = true;
    };
    struct QueuedTask {
        std::string prompt;
        std::string tag;
        bool resume_context = true;
    };

    bool spawnLegacy(const std::string& initialPrompt, const std::string& cwd);
    bool spawnConPty(const std::string& initialPrompt, const std::string& cwd);
    bool spawnStreamJson(const std::string& initialPrompt, const std::string& cwd);
    void startReader();
    void appendChunk(const char* data, size_t size);
    void scanCompletedTasksLocked();
    std::optional<std::string> dispatchNextQueuedTaskLocked();
    std::string composeWrappedPrompt(const std::string& prompt, const std::string& tag) const;
    bool startCodexExecRun(const QueuedTask& task);
    bool startStreamJsonRun(const QueuedTask& task);
    void resetChildHandles();
    bool childProcessRunning() const;
    void appendPlainLocked(const std::string& text);
    void appendCodexExecChunkLocked(const char* data, size_t size);
    void processCodexExecLineLocked(std::string line);
    void appendStreamJsonChunkLocked(const char* data, size_t size);
    void processStreamJsonLineLocked(std::string line);
    std::wstring buildStreamJsonCommandLine(const std::string& systemPrompt = {}) const;
    std::wstring buildCodexExecCommandLine(const QueuedTask& task) const;
    std::wstring buildConPtyCommandLine(const std::string& cwd) const;
    std::wstring buildLegacyCommandLine(const std::string& promptFile, const std::string& cli,
                                        const std::string& systemPrompt = {}) const;
    std::string resolvedCommand() const;
    void appendExecTraceLocked(const QueuedTask& task, const std::wstring& cmdLine);
    std::filesystem::path artifactDir() const;
    void cleanupTransientFiles();

    std::optional<ActiveTask> activeTask_;
    std::deque<QueuedTask> queuedTasks_;
    std::deque<CompletedPrompt> completedPrompts_;
    std::optional<QueuedTask> currentRunTask_;
    std::optional<FailedRun> failedRun_;
    team_app::vtparse::Parser transcriptParser_;
    bool interactiveReady_ = false;
    bool codexExecTransport_ = false;
    bool streamJsonTransport_ = false;
    std::atomic<bool> runFinished_{ false };
    std::atomic<bool> interruptRequested_{ false };
    std::string workingDirectory_;
    std::string sessionThreadId_;
    std::string streamJsonSessionId_;
    std::string currentRunResponse_;
    std::string jsonLineBuffer_;
    std::string execLogBuffer_;
    std::vector<std::filesystem::path> transientFiles_;
    std::atomic<unsigned long long> runStartTick_{ 0 };
    std::atomic<unsigned long long> lastOutputTick_{ 0 };
    std::atomic<unsigned long long> serverTurnStartedTick_{ 0 };
    std::atomic<bool> serverTurnStarted_{ false };
    std::atomic<bool> awaitingServerReply_{ false };
    mutable unsigned long long lastCpuSampleTick_ = 0;
    mutable unsigned long long lastCpuSampleTotal100ns_ = 0;
    mutable double lastCpuUsagePercent_ = 0.0;
};

struct PythonResult {
    bool success = false;
    std::string json_output;
    std::string stderr_output;
    int exit_code = -1;
    bool timed_out = false;
};

class AgentManager {
public:
    void setNotifyHwnd(HWND hwnd) { notifyHwnd_ = hwnd; }

    AgentProcess* spawn(const std::string& id, const std::string& role,
                        const std::wstring& label, const LaunchProfile& profile,
                        const std::string& prompt, const std::string& cwd);

    AgentProcess* get(const std::string& id);
    AgentProcess* getLatestByPrefix(const std::string& prefix);
    std::vector<AgentProcess*> getAll();
    void killAll();
    void clearAll();
    AgentProcess* restore(const nlohmann::json& state);
    void pollOutput(std::function<void(AgentProcess*, const std::string&)> onOutput);

    PythonResult runPythonScript(const std::string& script_path,
                                 const std::string& json_input,
                                 int timeout_ms = 10000,
                                 const std::string& cwd = {});

    CommandResult runCommand(const std::string& command_line,
                             const std::string& cwd = {},
                             int timeout_ms = 15000);

    CommandResult runCommand(const std::vector<std::string>& command_args,
                             const std::string& cwd = {},
                             int timeout_ms = 15000,
                             const std::filesystem::path& stdin_path = {});

private:
    std::vector<std::unique_ptr<AgentProcess>> processes_;
    HWND notifyHwnd_ = nullptr;
};

std::string launchPresetName(LaunchPreset preset);
std::string resolveCodexCliPath();
bool codexCliAvailable();
std::string resolveClaudeCliPath();
bool claudeCliAvailable();
