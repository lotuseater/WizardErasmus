#pragma once
#include <windows.h>
#include <string>
#include <mutex>
#include <thread>
#include <vector>
#include <functional>

enum class AgentStatus { Starting, Running, Done, Error };

struct AgentProcess {
    std::string id;
    std::string role;       // "leader", "worker"
    std::wstring label;
    AgentStatus status = AgentStatus::Starting;
    DWORD exitCode = 0;

    // Pipes
    HANDLE hProcess    = nullptr;
    HANDLE hStdoutRead = nullptr;
    HANDLE hStdinWrite = nullptr;

    // Output buffer (thread-safe)
    std::mutex outputMutex;
    std::string outputBuffer;     // Full accumulated output (never cleared)
    std::string pendingOutput;    // New output since last drain
    bool hasNewOutput = false;
    bool completionHandled = false;  // Set after done-state callback fires

    // Reader thread
    std::thread readerThread;

    // Callback for new output (called from reader thread — post to UI)
    HWND notifyHwnd = nullptr;

    void spawn(const std::string& cli, const std::string& prompt, const std::string& cwd);
    void spawnPersistent(const std::string& cli, const std::string& systemPrompt, const std::string& cwd);
    void sendInput(const std::string& text);
    void closeStdin();
    void kill();
    std::string drainOutput();
    bool isDone() const { return status == AgentStatus::Done || status == AgentStatus::Error; }
    bool isPersistent() const { return persistent_; }
    bool persistent_ = false;

    ~AgentProcess();
};

// Result from running a Python script synchronously
struct PythonResult {
    bool success = false;
    std::string json_output;
    int exit_code = -1;
};

class AgentManager {
public:
    void setNotifyHwnd(HWND hwnd) { notifyHwnd_ = hwnd; }

    AgentProcess* spawn(const std::string& id, const std::string& role,
                        const std::wstring& label, const std::string& cli,
                        const std::string& prompt, const std::string& cwd);

    AgentProcess* get(const std::string& id);
    AgentProcess* getLatestByPrefix(const std::string& prefix);
    std::vector<AgentProcess*> getAll();
    void killAll();
    void pollOutput(std::function<void(AgentProcess*, const std::string&)> onOutput);

    // Run a Python script synchronously, piping json_input to stdin, capturing stdout
    PythonResult runPythonScript(const std::string& script_path,
                                const std::string& json_input,
                                int timeout_ms = 10000);

private:
    std::vector<std::unique_ptr<AgentProcess>> processes_;
    HWND notifyHwnd_ = nullptr;
};
