#include "agent_process.h"
#include <cstdio>

// ── AgentProcess ───────────────────────────────────────────────────

void AgentProcess::spawn(const std::string& cli, const std::string& prompt, const std::string& cwd) {
    // Create pipes for stdout and stdin
    SECURITY_ATTRIBUTES sa = { sizeof(sa), nullptr, TRUE };

    HANDLE hStdoutWrite = nullptr;
    HANDLE hStdinRead = nullptr;

    CreatePipe(&hStdoutRead, &hStdoutWrite, &sa, 0);
    SetHandleInformation(hStdoutRead, HANDLE_FLAG_INHERIT, 0);

    CreatePipe(&hStdinRead, &hStdinWrite, &sa, 0);
    SetHandleInformation(hStdinWrite, HANDLE_FLAG_INHERIT, 0);

    // Resolve absolute working directory
    char absCwd[MAX_PATH] = {};
    if (cwd.empty() || cwd == ".") {
        GetCurrentDirectoryA(MAX_PATH, absCwd);
    } else {
        GetFullPathNameA(cwd.c_str(), MAX_PATH, absCwd, nullptr);
    }
    std::string resolvedCwd(absCwd);

    // Write prompt to temp file (absolute paths)
    std::string tmpPrompt = resolvedCwd + "\\_wp_" + id + ".tmp";
    std::string tmpBat = resolvedCwd + "\\_wr_" + id + ".bat";
    {
        FILE* f = fopen(tmpPrompt.c_str(), "wb");
        if (f) { fwrite(prompt.c_str(), 1, prompt.size(), f); fclose(f); }
    }
    // Write a batch file that pipes the prompt to claude
    {
        FILE* f = fopen(tmpBat.c_str(), "w");
        if (f) {
            fprintf(f, "@echo off\ntype \"%s\" | %s -p\n", tmpPrompt.c_str(), cli.c_str());
            fclose(f);
        }
    }

    // Run the batch file
    std::wstring wtmpBat;
    int len = MultiByteToWideChar(CP_UTF8, 0, tmpBat.c_str(), -1, nullptr, 0);
    wtmpBat.resize(len - 1);
    MultiByteToWideChar(CP_UTF8, 0, tmpBat.c_str(), -1, wtmpBat.data(), len);
    std::wstring cmdLine = L"cmd.exe /c \"" + wtmpBat + L"\"";

    std::wstring wcwd;
    {
        int cwdLen = MultiByteToWideChar(CP_ACP, 0, absCwd, -1, nullptr, 0);
        wcwd.resize(cwdLen - 1);
        MultiByteToWideChar(CP_ACP, 0, absCwd, -1, wcwd.data(), cwdLen);
    }

    STARTUPINFOW si = { sizeof(si) };
    si.dwFlags = STARTF_USESTDHANDLES | STARTF_USESHOWWINDOW;
    si.hStdOutput = hStdoutWrite;
    si.hStdError = hStdoutWrite;
    si.hStdInput = hStdinRead;
    si.wShowWindow = SW_HIDE;

    PROCESS_INFORMATION pi = {};
    BOOL ok = CreateProcessW(
        nullptr,
        cmdLine.data(),
        nullptr, nullptr, TRUE,
        CREATE_NO_WINDOW | CREATE_NEW_PROCESS_GROUP,
        nullptr,
        wcwd.empty() ? nullptr : wcwd.c_str(),
        &si, &pi
    );

    // Close pipe ends we don't use
    CloseHandle(hStdoutWrite);
    CloseHandle(hStdinRead);

    if (!ok) {
        status = AgentStatus::Error;
        CloseHandle(hStdoutRead);
        CloseHandle(hStdinWrite);
        hStdoutRead = nullptr;
        hStdinWrite = nullptr;
        return;
    }

    hProcess = pi.hProcess;
    CloseHandle(pi.hThread);
    status = AgentStatus::Running;

    // Close stdin — prompt is provided via file redirect in command line
    CloseHandle(hStdinWrite);
    hStdinWrite = nullptr;

    // Start reader thread
    readerThread = std::thread([this]() {
        char buf[4096];
        DWORD bytesRead = 0;
        while (ReadFile(hStdoutRead, buf, sizeof(buf) - 1, &bytesRead, nullptr) && bytesRead > 0) {
            buf[bytesRead] = '\0';
            {
                std::lock_guard lk(outputMutex);
                outputBuffer.append(buf, bytesRead);
                pendingOutput.append(buf, bytesRead);
                hasNewOutput = true;
            }
            // Notify UI thread
            if (notifyHwnd) {
                PostMessage(notifyHwnd, WM_APP + 1, 0, 0);
            }
        }
        // Process ended
        DWORD code = 0;
        GetExitCodeProcess(hProcess, &code);
        exitCode = code;
        status = (code == 0) ? AgentStatus::Done : AgentStatus::Error;
        if (notifyHwnd) {
            PostMessage(notifyHwnd, WM_APP + 2, 0, 0);
        }
    });
}

void AgentProcess::spawnPersistent(const std::string& cli, const std::string& systemPrompt, const std::string& cwd) {
    persistent_ = true;

    SECURITY_ATTRIBUTES sa = { sizeof(sa), nullptr, TRUE };
    HANDLE hStdoutWrite = nullptr;
    HANDLE hStdinRead = nullptr;

    CreatePipe(&hStdoutRead, &hStdoutWrite, &sa, 0);
    SetHandleInformation(hStdoutRead, HANDLE_FLAG_INHERIT, 0);
    CreatePipe(&hStdinRead, &hStdinWrite, &sa, 0);
    SetHandleInformation(hStdinWrite, HANDLE_FLAG_INHERIT, 0);

    char absCwd[MAX_PATH] = {};
    if (cwd.empty() || cwd == ".") {
        GetCurrentDirectoryA(MAX_PATH, absCwd);
    } else {
        GetFullPathNameA(cwd.c_str(), MAX_PATH, absCwd, nullptr);
    }
    std::string resolvedCwd(absCwd);

    // Write system prompt to file
    std::string sysFile = resolvedCwd + "\\_wp_" + id + ".tmp";
    {
        FILE* f = fopen(sysFile.c_str(), "wb");
        if (f) { fwrite(systemPrompt.c_str(), 1, systemPrompt.size(), f); fclose(f); }
    }

    // Launch: type system_prompt | claude -p  (first prompt piped)
    // Then for follow-ups, we'll spawn new "claude -p --continue" processes
    // For now: spawn ONE process per prompt, but track the session via --continue
    std::string tmpBat = resolvedCwd + "\\_wr_" + id + ".bat";
    {
        FILE* f = fopen(tmpBat.c_str(), "w");
        if (f) {
            fprintf(f, "@echo off\ntype \"%s\" | %s -p\n", sysFile.c_str(), cli.c_str());
            fclose(f);
        }
    }

    std::wstring wtmpBat;
    {
        int len = MultiByteToWideChar(CP_UTF8, 0, tmpBat.c_str(), -1, nullptr, 0);
        wtmpBat.resize(len - 1);
        MultiByteToWideChar(CP_UTF8, 0, tmpBat.c_str(), -1, wtmpBat.data(), len);
    }
    std::wstring cmdLine = L"cmd.exe /c \"" + wtmpBat + L"\"";

    std::wstring wcwd;
    {
        int cwdLen = MultiByteToWideChar(CP_ACP, 0, absCwd, -1, nullptr, 0);
        wcwd.resize(cwdLen - 1);
        MultiByteToWideChar(CP_ACP, 0, absCwd, -1, wcwd.data(), cwdLen);
    }

    STARTUPINFOW si = { sizeof(si) };
    si.dwFlags = STARTF_USESTDHANDLES | STARTF_USESHOWWINDOW;
    si.hStdOutput = hStdoutWrite;
    si.hStdError = hStdoutWrite;
    si.hStdInput = hStdinRead;
    si.wShowWindow = SW_HIDE;

    PROCESS_INFORMATION pi = {};
    BOOL ok = CreateProcessW(
        nullptr, cmdLine.data(),
        nullptr, nullptr, TRUE,
        CREATE_NO_WINDOW | CREATE_NEW_PROCESS_GROUP,
        nullptr,
        wcwd.empty() ? nullptr : wcwd.c_str(),
        &si, &pi
    );

    CloseHandle(hStdoutWrite);
    CloseHandle(hStdinRead);

    if (!ok) {
        status = AgentStatus::Error;
        CloseHandle(hStdoutRead);
        CloseHandle(hStdinWrite);
        hStdoutRead = nullptr;
        hStdinWrite = nullptr;
        return;
    }

    hProcess = pi.hProcess;
    CloseHandle(pi.hThread);
    status = AgentStatus::Running;

    // Close stdin for this round — prompt is piped via file
    CloseHandle(hStdinWrite);
    hStdinWrite = nullptr;

    // Reader thread
    readerThread = std::thread([this]() {
        char buf[4096];
        DWORD bytesRead = 0;
        while (ReadFile(hStdoutRead, buf, sizeof(buf) - 1, &bytesRead, nullptr) && bytesRead > 0) {
            buf[bytesRead] = '\0';
            {
                std::lock_guard lk(outputMutex);
                outputBuffer.append(buf, bytesRead);
                pendingOutput.append(buf, bytesRead);
                hasNewOutput = true;
            }
            if (notifyHwnd) {
                PostMessage(notifyHwnd, WM_APP + 1, 0, 0);
            }
        }
        DWORD code = 0;
        GetExitCodeProcess(hProcess, &code);
        exitCode = code;
        status = (code == 0) ? AgentStatus::Done : AgentStatus::Error;
        if (notifyHwnd) {
            PostMessage(notifyHwnd, WM_APP + 2, 0, 0);
        }
    });
}

void AgentProcess::closeStdin() {
    if (hStdinWrite) {
        CloseHandle(hStdinWrite);
        hStdinWrite = nullptr;
    }
}

void AgentProcess::sendInput(const std::string& text) {
    if (hStdinWrite) {
        DWORD written = 0;
        WriteFile(hStdinWrite, text.c_str(), static_cast<DWORD>(text.size()), &written, nullptr);
        WriteFile(hStdinWrite, "\n", 1, &written, nullptr);
    }
}

void AgentProcess::kill() {
    if (hProcess) {
        TerminateProcess(hProcess, 1);
    }
}

std::string AgentProcess::drainOutput() {
    std::lock_guard lk(outputMutex);
    std::string result;
    if (hasNewOutput) {
        result = std::move(pendingOutput);
        pendingOutput.clear();
        hasNewOutput = false;
    }
    return result;
}

AgentProcess::~AgentProcess() {
    if (hProcess) {
        TerminateProcess(hProcess, 1);
        CloseHandle(hProcess);
    }
    if (hStdoutRead) CloseHandle(hStdoutRead);
    if (hStdinWrite) CloseHandle(hStdinWrite);
    if (readerThread.joinable()) readerThread.detach();
}

// ── AgentManager ───────────────────────────────────────────────────

AgentProcess* AgentManager::spawn(const std::string& id, const std::string& role,
                                   const std::wstring& label, const std::string& cli,
                                   const std::string& prompt, const std::string& cwd) {
    auto proc = std::make_unique<AgentProcess>();
    proc->id = id;
    proc->role = role;
    proc->label = label;
    proc->notifyHwnd = notifyHwnd_;
    proc->spawn(cli, prompt, cwd);
    auto* ptr = proc.get();
    processes_.push_back(std::move(proc));
    return ptr;
}

AgentProcess* AgentManager::get(const std::string& id) {
    for (auto& p : processes_) {
        if (p->id == id) return p.get();
    }
    return nullptr;
}

AgentProcess* AgentManager::getLatestByPrefix(const std::string& prefix) {
    AgentProcess* latest = nullptr;
    for (auto& p : processes_) {
        if (p->id.compare(0, prefix.size(), prefix) == 0) {
            latest = p.get();  // Last match is the most recently spawned
        }
    }
    return latest;
}

std::vector<AgentProcess*> AgentManager::getAll() {
    std::vector<AgentProcess*> result;
    for (auto& p : processes_) result.push_back(p.get());
    return result;
}

void AgentManager::killAll() {
    for (auto& p : processes_) p->kill();
}

PythonResult AgentManager::runPythonScript(const std::string& script_path,
                                            const std::string& json_input,
                                            int timeout_ms) {
    PythonResult result;

    // Write JSON input to temp file
    char tmpPath[MAX_PATH];
    GetTempPathA(MAX_PATH, tmpPath);
    std::string inputFile = std::string(tmpPath) + "_wizard_py_input.json";
    {
        FILE* f = fopen(inputFile.c_str(), "wb");
        if (!f) return result;
        fwrite(json_input.c_str(), 1, json_input.size(), f);
        fclose(f);
    }

    // Build command: python script.py < input.json
    std::string cmd = "python \"" + script_path + "\" < \"" + inputFile + "\"";

    // Create pipes for stdout capture
    SECURITY_ATTRIBUTES sa = { sizeof(sa), nullptr, TRUE };
    HANDLE hReadPipe = nullptr, hWritePipe = nullptr;
    CreatePipe(&hReadPipe, &hWritePipe, &sa, 0);
    SetHandleInformation(hReadPipe, HANDLE_FLAG_INHERIT, 0);

    STARTUPINFOA si = { sizeof(si) };
    si.dwFlags = STARTF_USESTDHANDLES | STARTF_USESHOWWINDOW;
    si.hStdOutput = hWritePipe;
    si.hStdError = hWritePipe;
    si.hStdInput = INVALID_HANDLE_VALUE;
    si.wShowWindow = SW_HIDE;

    PROCESS_INFORMATION pi = {};
    std::string fullCmd = "cmd.exe /c " + cmd;

    BOOL ok = CreateProcessA(
        nullptr, fullCmd.data(),
        nullptr, nullptr, TRUE,
        CREATE_NO_WINDOW, nullptr, nullptr,
        &si, &pi
    );

    CloseHandle(hWritePipe);

    if (!ok) {
        CloseHandle(hReadPipe);
        _unlink(inputFile.c_str());
        return result;
    }

    // Read stdout with timeout
    DWORD waitResult = WaitForSingleObject(pi.hProcess, timeout_ms);
    if (waitResult == WAIT_TIMEOUT) {
        TerminateProcess(pi.hProcess, 1);
        WaitForSingleObject(pi.hProcess, 2000);
    }

    // Read all available output
    char buf[8192];
    DWORD bytesRead = 0;
    while (ReadFile(hReadPipe, buf, sizeof(buf) - 1, &bytesRead, nullptr) && bytesRead > 0) {
        buf[bytesRead] = '\0';
        result.json_output.append(buf, bytesRead);
    }

    DWORD exitCode = 1;
    GetExitCodeProcess(pi.hProcess, &exitCode);
    result.exit_code = static_cast<int>(exitCode);
    result.success = (exitCode == 0 && !result.json_output.empty());

    CloseHandle(pi.hProcess);
    CloseHandle(pi.hThread);
    CloseHandle(hReadPipe);
    _unlink(inputFile.c_str());

    return result;
}

void AgentManager::pollOutput(std::function<void(AgentProcess*, const std::string&)> onOutput) {
    for (auto& p : processes_) {
        std::string out = p->drainOutput();
        // Fire callback if there's new output OR if the process just completed
        if (!out.empty() || (p->isDone() && !p->completionHandled)) {
            onOutput(p.get(), out);
        }
    }
}
