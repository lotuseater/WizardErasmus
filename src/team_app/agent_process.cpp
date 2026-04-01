#include "agent_process.h"

#include <shellapi.h>

#include <algorithm>
#include <cctype>
#include <cstring>
#include <cstdio>
#include <cstdlib>
#include <filesystem>
#include <fstream>
#include <optional>
#include <sstream>

#include <nlohmann/json.hpp>

#ifndef PROC_THREAD_ATTRIBUTE_PSEUDOCONSOLE
#define PROC_THREAD_ATTRIBUTE_PSEUDOCONSOLE 0x00020016
#endif

using json = nlohmann::json;

namespace {

using HPCON_HANDLE = HANDLE;
using CreatePseudoConsoleFn = HRESULT(WINAPI*)(COORD, HANDLE, HANDLE, DWORD, HPCON_HANDLE*);
using ResizePseudoConsoleFn = HRESULT(WINAPI*)(HPCON_HANDLE, COORD);
using ClosePseudoConsoleFn = void(WINAPI*)(HPCON_HANDLE);

CreatePseudoConsoleFn loadCreatePseudoConsole() {
    static auto fn = reinterpret_cast<CreatePseudoConsoleFn>(
        GetProcAddress(GetModuleHandleW(L"kernel32.dll"), "CreatePseudoConsole"));
    return fn;
}

ResizePseudoConsoleFn loadResizePseudoConsole() {
    static auto fn = reinterpret_cast<ResizePseudoConsoleFn>(
        GetProcAddress(GetModuleHandleW(L"kernel32.dll"), "ResizePseudoConsole"));
    return fn;
}

ClosePseudoConsoleFn loadClosePseudoConsole() {
    static auto fn = reinterpret_cast<ClosePseudoConsoleFn>(
        GetProcAddress(GetModuleHandleW(L"kernel32.dll"), "ClosePseudoConsole"));
    return fn;
}

std::string trim(std::string value) {
    auto not_space = [](unsigned char ch) { return !std::isspace(ch); };
    while (!value.empty() && !not_space(static_cast<unsigned char>(value.front()))) {
        value.erase(value.begin());
    }
    while (!value.empty() && !not_space(static_cast<unsigned char>(value.back()))) {
        value.pop_back();
    }
    return value;
}

std::wstring utf8ToWide(const std::string& text) {
    if (text.empty()) {
        return {};
    }
    int len = MultiByteToWideChar(CP_UTF8, 0, text.c_str(), -1, nullptr, 0);
    if (len <= 0) {
        return {};
    }
    std::wstring buffer(static_cast<size_t>(len), L'\0');
    MultiByteToWideChar(CP_UTF8, 0, text.c_str(), -1, buffer.data(), len);
    buffer.resize(static_cast<size_t>(len - 1));
    return buffer;
}

std::string wideToUtf8(const std::wstring& text) {
    if (text.empty()) {
        return {};
    }
    int len = WideCharToMultiByte(CP_UTF8, 0, text.c_str(), -1, nullptr, 0, nullptr, nullptr);
    if (len <= 0) {
        return {};
    }
    std::string buffer(static_cast<size_t>(len), '\0');
    WideCharToMultiByte(CP_UTF8, 0, text.c_str(), -1, buffer.data(), len, nullptr, nullptr);
    buffer.resize(static_cast<size_t>(len - 1));
    return buffer;
}

std::filesystem::path teamAppArtifactRoot() {
    for (const char* key : { "WIZARD_TEAM_APP_TEMP_DIR", "WIZARD_TEAM_APP_ARTIFACT_DIR" }) {
        if (const char* env = std::getenv(key)) {
            std::string value = trim(std::string(env));
            if (!value.empty()) {
                std::filesystem::path path = std::filesystem::u8path(value);
                std::error_code ec;
                std::filesystem::create_directories(path, ec);
                return path;
            }
        }
    }
    std::error_code ec;
    std::filesystem::path path = std::filesystem::temp_directory_path(ec) / "wizard_team_app" / "transient";
    std::filesystem::create_directories(path, ec);
    return path;
}

std::vector<std::string> splitCommandArgs(const std::string& raw) {
    if (raw.empty()) {
        return {};
    }
    std::wstring wide = utf8ToWide("x " + raw);
    int argc = 0;
    LPWSTR* argv = CommandLineToArgvW(wide.c_str(), &argc);
    if (!argv) {
        return { raw };
    }

    std::vector<std::string> args;
    args.reserve(static_cast<size_t>(std::max(argc - 1, 0)));
    for (int i = 1; i < argc; ++i) {
        int bytes = WideCharToMultiByte(CP_UTF8, 0, argv[i], -1, nullptr, 0, nullptr, nullptr);
        if (bytes <= 0) {
            continue;
        }
        std::string value(static_cast<size_t>(bytes), '\0');
        WideCharToMultiByte(CP_UTF8, 0, argv[i], -1, value.data(), bytes, nullptr, nullptr);
        value.resize(static_cast<size_t>(bytes - 1));
        args.push_back(std::move(value));
    }
    LocalFree(argv);
    return args;
}

std::optional<std::filesystem::path> searchPathForExecutable(const wchar_t* name) {
    DWORD len = SearchPathW(nullptr, name, nullptr, 0, nullptr, nullptr);
    if (len == 0) {
        return std::nullopt;
    }
    std::wstring buffer(static_cast<size_t>(len), L'\0');
    DWORD written = SearchPathW(nullptr, name, nullptr, len, buffer.data(), nullptr);
    if (written == 0 || written >= len) {
        return std::nullopt;
    }
    buffer.resize(static_cast<size_t>(written));
    return std::filesystem::path(buffer);
}

std::optional<std::filesystem::path> discoverVsCodeCodexExecutable() {
    std::vector<std::filesystem::path> roots;
    if (const char* user_profile = std::getenv("USERPROFILE")) {
        roots.push_back(std::filesystem::path(user_profile) / ".vscode" / "extensions");
    }
    if (const char* home = std::getenv("HOME")) {
        std::filesystem::path root = std::filesystem::path(home) / ".vscode" / "extensions";
        if (std::find(roots.begin(), roots.end(), root) == roots.end()) {
            roots.push_back(root);
        }
    }

    std::optional<std::filesystem::path> best;
    std::filesystem::file_time_type best_time{};
    for (const auto& root : roots) {
        std::error_code ec;
        if (!std::filesystem::exists(root, ec) || ec) {
            continue;
        }
        for (const auto& entry : std::filesystem::directory_iterator(root, ec)) {
            if (ec || !entry.is_directory()) {
                continue;
            }
            std::string name = entry.path().filename().string();
            if (name.rfind("openai.chatgpt-", 0) != 0) {
                continue;
            }
            std::filesystem::path candidate = entry.path() / "bin" / "windows-x86_64" / "codex.exe";
            if (!std::filesystem::exists(candidate, ec) || ec) {
                continue;
            }
            auto modified = std::filesystem::last_write_time(candidate, ec);
            if (ec) {
                modified = std::filesystem::file_time_type::min();
            }
            if (!best || modified > best_time) {
                best = candidate;
                best_time = modified;
            }
        }
    }
    return best;
}

std::optional<std::filesystem::path> discoverDotnetCodexWrapper() {
    std::vector<std::filesystem::path> roots;
    if (const char* user_profile = std::getenv("USERPROFILE")) {
        roots.push_back(std::filesystem::path(user_profile) / ".dotnet" / "tools" / "codex.cmd");
    }
    if (const char* home = std::getenv("HOME")) {
        std::filesystem::path root = std::filesystem::path(home) / ".dotnet" / "tools" / "codex.cmd";
        if (std::find(roots.begin(), roots.end(), root) == roots.end()) {
            roots.push_back(root);
        }
    }
    for (const auto& candidate : roots) {
        std::error_code ec;
        if (std::filesystem::exists(candidate, ec) && !ec) {
            return candidate;
        }
    }
    return std::nullopt;
}

std::optional<std::filesystem::path> discoverCodexCliPathImpl() {
    if (auto direct = searchPathForExecutable(L"codex.exe")) {
        return direct;
    }
    if (auto vscode = discoverVsCodeCodexExecutable()) {
        return vscode;
    }
    if (auto wrapper = searchPathForExecutable(L"codex.cmd")) {
        return wrapper;
    }
    if (auto dotnet = discoverDotnetCodexWrapper()) {
        return dotnet;
    }
    return std::nullopt;
}

bool needsCmdWrapper(const std::string& command) {
    std::filesystem::path path(command);
    std::string ext = path.extension().string();
    std::transform(ext.begin(), ext.end(), ext.begin(), [](unsigned char ch) {
        return static_cast<char>(std::tolower(ch));
    });
    return ext == ".cmd" || ext == ".bat";
}

std::string quoteCmdArg(const std::string& arg) {
    if (arg.empty()) {
        return "\"\"";
    }
    if (arg.find_first_of(" \t\"") == std::string::npos) {
        return arg;
    }
    std::string result = "\"";
    for (char ch : arg) {
        if (ch == '"') {
            result += "\\\"";
        } else {
            result.push_back(ch);
        }
    }
    result += '"';
    return result;
}

std::string flattenPrompt(const std::string& prompt) {
    std::string flat;
    flat.reserve(prompt.size());
    bool last_space = false;
    for (char ch : prompt) {
        if (ch == '\r' || ch == '\n' || ch == '\t') {
            if (!last_space) {
                flat += " | ";
                last_space = true;
            }
        } else if (std::isspace(static_cast<unsigned char>(ch))) {
            if (!last_space) {
                flat.push_back(' ');
                last_space = true;
            }
        } else {
            flat.push_back(ch);
            last_space = false;
        }
    }
    return flat;
}

std::filesystem::path resolveWorkingDir(const std::string& cwd) {
    if (cwd.empty() || cwd == ".") {
        return std::filesystem::current_path();
    }
    return std::filesystem::absolute(std::filesystem::path(cwd));
}

void appendCommandPrefix(std::vector<std::string>& args, const std::string& raw_command) {
    std::vector<std::string> parts = splitCommandArgs(raw_command);
    if (parts.empty()) {
        args.push_back(raw_command);
        return;
    }
    args.insert(args.end(), parts.begin(), parts.end());
}

std::string tailForDiagnostic(const std::string& text, size_t max_chars = 2000) {
    if (text.size() <= max_chars) {
        return text;
    }
    return text.substr(text.size() - max_chars);
}

bool looksTransientCodexFailure(const std::string& diagnostic) {
    std::string lower = diagnostic;
    std::transform(lower.begin(), lower.end(), lower.begin(), [](unsigned char ch) {
        return static_cast<char>(std::tolower(ch));
    });
    for (const char* needle : {
             "network",
             "connection",
             "timed out",
             "timeout",
             "transport",
             "temporarily",
             "temporary",
             "service unavailable",
             "connection reset",
             "connection refused",
             "could not resolve",
             "dns",
             "429",
             "rate limit",
             "too many requests",
             "502",
             "503",
             "504",
             "bad gateway",
             "gateway timeout",
             "unavailable",
         }) {
        if (lower.find(needle) != std::string::npos) {
            return true;
        }
    }
    return false;
}

} // namespace

std::string launchPresetName(LaunchPreset preset) {
    switch (preset) {
    case LaunchPreset::Codex: return "codex";
    case LaunchPreset::ClaudeLegacy: return "claude-legacy";
    case LaunchPreset::CustomLegacy: return "custom-legacy";
    }
    return "unknown";
}

std::string resolveCodexCliPath() {
    static const std::string cached = []() -> std::string {
        if (auto path = discoverCodexCliPathImpl()) {
            return wideToUtf8(path->wstring());
        }
        return {};
    }();
    return cached;
}

bool codexCliAvailable() {
    return !resolveCodexCliPath().empty();
}

std::string AgentProcess::resolvedCommand() const {
    if (!launch_profile.command.empty()) {
        return launch_profile.command;
    }
    switch (launch_profile.preset) {
    case LaunchPreset::Codex:
        if (std::string cli = resolveCodexCliPath(); !cli.empty()) {
            return cli;
        }
        return "codex";
    case LaunchPreset::ClaudeLegacy:
        return "claude";
    case LaunchPreset::CustomLegacy:
        return "cmd.exe";
    }
    return "cmd.exe";
}

std::string AgentProcess::providerName() const {
    return launchPresetName(launch_profile.preset);
}

std::wstring AgentProcess::buildCodexExecCommandLine(const QueuedTask& task) const {
    std::vector<std::string> args;
    appendCommandPrefix(args, resolvedCommand());
    args.push_back("exec");
    if (task.resume_context && !sessionThreadId_.empty()) {
        args.push_back("resume");
    }
    args.push_back("--json");
    args.push_back("--skip-git-repo-check");
    if (launch_profile.dangerous_mode) {
        args.push_back("--dangerously-bypass-approvals-and-sandbox");
    }
    if (!launch_profile.model.empty()) {
        args.push_back("-m");
        args.push_back(launch_profile.model);
    }
    for (const auto& extra : splitCommandArgs(launch_profile.args)) {
        args.push_back(extra);
    }
    if (!task.resume_context || sessionThreadId_.empty()) {
        args.push_back("-C");
        args.push_back(workingDirectory_);
    } else {
        args.push_back(sessionThreadId_);
    }
    args.push_back(task.prompt);

    std::ostringstream cmd;
    if (!args.empty() && needsCmdWrapper(args.front())) {
        cmd << "cmd.exe /d /c ";
    }
    for (size_t i = 0; i < args.size(); ++i) {
        if (i) cmd << ' ';
        cmd << quoteCmdArg(args[i]);
    }
    return utf8ToWide(cmd.str());
}

void AgentProcess::appendExecTraceLocked(const QueuedTask& task, const std::wstring& cmdLine) {
    std::ostringstream trace;
    trace << "[Team App] " << (task.resume_context ? "resume" : "fresh") << " turn";
    if (!task.tag.empty()) {
        trace << " tag=" << task.tag;
    }
    trace << "\n";
    trace << "[Team App] cwd: " << workingDirectory_ << "\n";
    std::string command_preview = wideToUtf8(cmdLine);
    constexpr size_t kCommandPreviewChars = 220;
    if (command_preview.size() > kCommandPreviewChars) {
        command_preview = command_preview.substr(0, kCommandPreviewChars) + "...";
    }
    trace << "[Team App] command: " << command_preview << "\n";
    std::string flat = flattenPrompt(task.prompt);
    constexpr size_t kPromptPreviewChars = 240;
    if (flat.size() > kPromptPreviewChars) {
        flat = flat.substr(0, kPromptPreviewChars) + "...";
    }
    trace << "[Team App] prompt: " << flat << "\n";
    appendPlainLocked(trace.str());
}

std::wstring AgentProcess::buildConPtyCommandLine(const std::string& cwd) const {
    std::vector<std::string> args;
    appendCommandPrefix(args, resolvedCommand());
    args.push_back("-C");
    args.push_back(cwd);
    if (launch_profile.dangerous_mode) {
        args.push_back("--dangerously-bypass-approvals-and-sandbox");
    }
    if (!launch_profile.model.empty()) {
        args.push_back("-m");
        args.push_back(launch_profile.model);
    }
    for (const auto& extra : splitCommandArgs(launch_profile.args)) {
        args.push_back(extra);
    }

    std::ostringstream cmd;
    if (!args.empty() && needsCmdWrapper(args.front())) {
        cmd << "cmd.exe /d /c ";
    }
    for (size_t i = 0; i < args.size(); ++i) {
        if (i) cmd << ' ';
        cmd << quoteCmdArg(args[i]);
    }
    return utf8ToWide(cmd.str());
}

std::wstring AgentProcess::buildLegacyCommandLine(const std::string& promptFile, const std::string& cli) const {
    std::ostringstream script;
    std::vector<std::string> cmd_parts;
    appendCommandPrefix(cmd_parts, cli);
    script << "@echo off\n"
           << "type \"" << promptFile << "\" | ";
    for (size_t i = 0; i < cmd_parts.size(); ++i) {
        if (i) {
            script << ' ';
        }
        script << quoteCmdArg(cmd_parts[i]);
    }
    if (!launch_profile.args.empty()) {
        script << ' ' << launch_profile.args;
    }
    if (launch_profile.preset != LaunchPreset::CustomLegacy && launch_profile.args.find("-p") == std::string::npos) {
        script << " -p";
    }
    script << "\n";

    auto promptPath = std::filesystem::path(promptFile);
    auto batPath = promptPath.parent_path() / (promptPath.stem().string() + ".bat");
    std::ofstream out(batPath, std::ios::binary | std::ios::trunc);
    out << script.str();
    out.close();

    std::ostringstream cmd;
    cmd << "cmd.exe /d /c " << quoteCmdArg(batPath.string());
    return utf8ToWide(cmd.str());
}

bool AgentProcess::spawn(const LaunchProfile& profile, const std::string& initialPrompt, const std::string& cwd) {
    launch_profile = profile;
    backend = (profile.preset == LaunchPreset::Codex && profile.interactive_backend == SessionBackend::ConPty)
        ? SessionBackend::ConPty
        : SessionBackend::LegacyPipe;
    status = AgentStatus::Starting;
    completionHandled = false;
    exitCode = STILL_ACTIVE;
    outputBuffer.clear();
    pendingOutput.clear();
    rawOutputBuffer.clear();
    hasNewOutput = false;
    terminal.clear();
    activeTask_.reset();
    queuedTasks_.clear();
    interactiveReady_ = (backend != SessionBackend::ConPty);
    codexExecTransport_ = (backend == SessionBackend::ConPty);
    runFinished_ = false;
    workingDirectory_ = resolveWorkingDir(cwd).string();
    sessionThreadId_.clear();
    currentRunResponse_.clear();
    jsonLineBuffer_.clear();
    execLogBuffer_.clear();
    failedRun_.reset();
    currentRunTask_.reset();
    cleanupTransientFiles();

    if (codexExecTransport_) {
        status = AgentStatus::Running;
        interactiveReady_ = true;
        if (!initialPrompt.empty()) {
            return queuePrompt(initialPrompt, id + "-bootstrap", true);
        }
        return true;
    }
    if (backend == SessionBackend::ConPty) {
        return spawnConPty(initialPrompt, cwd);
    }
    return spawnLegacy(initialPrompt, cwd);
}

bool AgentProcess::spawnLegacy(const std::string& initialPrompt, const std::string& cwd) {
    SECURITY_ATTRIBUTES sa = { sizeof(sa), nullptr, TRUE };
    HANDLE outputWrite = nullptr;
    HANDLE inputRead = nullptr;

    if (!CreatePipe(&hOutputRead, &outputWrite, &sa, 0)) return false;
    SetHandleInformation(hOutputRead, HANDLE_FLAG_INHERIT, 0);
    if (!CreatePipe(&inputRead, &hInputWrite, &sa, 0)) return false;
    SetHandleInformation(hInputWrite, HANDLE_FLAG_INHERIT, 0);

    auto resolved = resolveWorkingDir(cwd);
    auto promptPath = artifactDir() / ("_wp_" + id + ".tmp");
    auto batPath = promptPath.parent_path() / (promptPath.stem().string() + ".bat");
    auto promptFile = promptPath.string();
    {
        std::ofstream out(promptFile, std::ios::binary | std::ios::trunc);
        out << initialPrompt;
    }
    transientFiles_.push_back(promptPath);
    transientFiles_.push_back(batPath);

    auto cmdLine = buildLegacyCommandLine(promptFile, resolvedCommand());
    auto wcwd = resolved.wstring();

    STARTUPINFOW si = { sizeof(si) };
    si.dwFlags = STARTF_USESTDHANDLES | STARTF_USESHOWWINDOW;
    si.hStdOutput = outputWrite;
    si.hStdError = outputWrite;
    si.hStdInput = inputRead;
    si.wShowWindow = SW_HIDE;

    PROCESS_INFORMATION pi{};
    BOOL ok = CreateProcessW(
        nullptr,
        cmdLine.data(),
        nullptr, nullptr, TRUE,
        CREATE_NO_WINDOW | CREATE_NEW_PROCESS_GROUP,
        nullptr,
        wcwd.c_str(),
        &si, &pi
    );

    CloseHandle(outputWrite);
    CloseHandle(inputRead);

    if (!ok) {
        status = AgentStatus::Error;
        if (hOutputRead) CloseHandle(hOutputRead);
        if (hInputWrite) CloseHandle(hInputWrite);
        hOutputRead = nullptr;
        hInputWrite = nullptr;
        return false;
    }

    hProcess = pi.hProcess;
    CloseHandle(pi.hThread);
    status = AgentStatus::Running;
    CloseHandle(hInputWrite);
    hInputWrite = nullptr;
    startReader();
    return true;
}

bool AgentProcess::spawnConPty(const std::string& initialPrompt, const std::string& cwd) {
    auto createPseudoConsole = loadCreatePseudoConsole();
    auto closePseudoConsole = loadClosePseudoConsole();
    if (!createPseudoConsole || !closePseudoConsole) {
        status = AgentStatus::Error;
        return false;
    }

    SECURITY_ATTRIBUTES sa = { sizeof(sa), nullptr, TRUE };
    HANDLE inputRead = nullptr;
    HANDLE outputWrite = nullptr;

    if (!CreatePipe(&inputRead, &hInputWrite, &sa, 0)) return false;
    SetHandleInformation(hInputWrite, HANDLE_FLAG_INHERIT, 0);
    if (!CreatePipe(&hOutputRead, &outputWrite, &sa, 0)) return false;
    SetHandleInformation(hOutputRead, HANDLE_FLAG_INHERIT, 0);

    COORD size{ 120, 40 };
    HPCON_HANDLE pseudo = nullptr;
    HRESULT hr = createPseudoConsole(size, inputRead, outputWrite, 0, &pseudo);
    CloseHandle(inputRead);
    CloseHandle(outputWrite);
    if (FAILED(hr)) {
        status = AgentStatus::Error;
        if (hInputWrite) CloseHandle(hInputWrite);
        if (hOutputRead) CloseHandle(hOutputRead);
        hInputWrite = nullptr;
        hOutputRead = nullptr;
        return false;
    }

    SIZE_T attrSize = 0;
    InitializeProcThreadAttributeList(nullptr, 1, 0, &attrSize);
    std::vector<unsigned char> attrBuf(attrSize);
    auto* attrList = reinterpret_cast<LPPROC_THREAD_ATTRIBUTE_LIST>(attrBuf.data());
    if (!InitializeProcThreadAttributeList(attrList, 1, 0, &attrSize)) {
        closePseudoConsole(pseudo);
        status = AgentStatus::Error;
        return false;
    }
    if (!UpdateProcThreadAttribute(attrList, 0, PROC_THREAD_ATTRIBUTE_PSEUDOCONSOLE,
                                   pseudo, sizeof(pseudo), nullptr, nullptr)) {
        DeleteProcThreadAttributeList(attrList);
        closePseudoConsole(pseudo);
        status = AgentStatus::Error;
        return false;
    }

    auto resolved = resolveWorkingDir(cwd);
    auto cmdLine = buildConPtyCommandLine(resolved.string());
    auto wcwd = resolved.wstring();

    STARTUPINFOEXW si{};
    si.StartupInfo.cb = sizeof(si);
    si.lpAttributeList = attrList;

    PROCESS_INFORMATION pi{};
    BOOL ok = CreateProcessW(
        nullptr,
        cmdLine.data(),
        nullptr, nullptr, FALSE,
        EXTENDED_STARTUPINFO_PRESENT,
        nullptr,
        wcwd.c_str(),
        &si.StartupInfo,
        &pi
    );

    DeleteProcThreadAttributeList(attrList);

    if (!ok) {
        closePseudoConsole(pseudo);
        status = AgentStatus::Error;
        return false;
    }

    hPseudoConsole = pseudo;
    hProcess = pi.hProcess;
    CloseHandle(pi.hThread);
    status = AgentStatus::Running;
    startReader();

    if (!initialPrompt.empty()) {
        queuePrompt(initialPrompt, id + "-bootstrap", true);
    }
    return true;
}

void AgentProcess::resetChildHandles() {
    if (hInputWrite) {
        CloseHandle(hInputWrite);
        hInputWrite = nullptr;
    }
    if (hOutputRead) {
        CloseHandle(hOutputRead);
        hOutputRead = nullptr;
    }
    if (hProcess) {
        CloseHandle(hProcess);
        hProcess = nullptr;
    }
    if (hPseudoConsole) {
        if (auto closePseudoConsole = loadClosePseudoConsole()) {
            closePseudoConsole(hPseudoConsole);
        }
        hPseudoConsole = nullptr;
    }
}

bool AgentProcess::childProcessRunning() const {
    if (!hProcess) {
        return false;
    }
    return WaitForSingleObject(hProcess, 0) == WAIT_TIMEOUT;
}

void AgentProcess::appendPlainLocked(const std::string& text) {
    if (text.empty()) {
        return;
    }
    rawOutputBuffer += text;
    outputBuffer += text;
    pendingOutput += text;
    hasNewOutput = !pendingOutput.empty();
    terminal.feed(text);
}

void AgentProcess::processCodexExecLineLocked(std::string line) {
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
        std::string thread_id = event.value("thread_id", "");
        if (currentRunTask_ && currentRunTask_->resume_context && !thread_id.empty()) {
            sessionThreadId_ = thread_id;
        }
        if (!thread_id.empty()) {
            appendPlainLocked("[Team App] thread: " + thread_id + "\n");
        }
        return;
    }
    if (type == "turn.started") {
        appendPlainLocked("[Team App] turn started\n");
        return;
    }
    if (type == "turn.completed") {
        if (event.contains("usage")) {
            const auto& usage = event["usage"];
            std::ostringstream line;
            line << "[Team App] turn completed";
            if (usage.contains("input_tokens")) {
                line << " input_tokens=" << usage["input_tokens"].get<int>();
            }
            if (usage.contains("output_tokens")) {
                line << " output_tokens=" << usage["output_tokens"].get<int>();
            }
            line << "\n";
            appendPlainLocked(line.str());
        } else {
            appendPlainLocked("[Team App] turn completed\n");
        }
        return;
    }
    if (type != "item.completed" || !event.contains("item")) {
        return;
    }

    const auto& item = event["item"];
    const std::string item_type = item.value("type", "");
    if (item_type != "agent_message") {
        std::ostringstream line;
        line << "[Codex] " << (item_type.empty() ? "item.completed" : item_type);
        if (item.contains("name") && item["name"].is_string()) {
            line << ": " << item["name"].get<std::string>();
        } else if (item.contains("tool_name") && item["tool_name"].is_string()) {
            line << ": " << item["tool_name"].get<std::string>();
        } else if (item.contains("command") && item["command"].is_string()) {
            line << ": " << item["command"].get<std::string>();
        }
        line << "\n";
        appendPlainLocked(line.str());
        return;
    }

    std::string text = item.value("text", "");
    if (text.empty()) {
        return;
    }
    if (!currentRunResponse_.empty()) {
        currentRunResponse_ += "\n";
    }
    currentRunResponse_ += text;
    appendPlainLocked(text + "\n");
}

void AgentProcess::appendCodexExecChunkLocked(const char* data, size_t size) {
    execLogBuffer_.append(data, size);
    jsonLineBuffer_.append(data, size);
    size_t newline = 0;
    while ((newline = jsonLineBuffer_.find('\n')) != std::string::npos) {
        std::string line = jsonLineBuffer_.substr(0, newline);
        jsonLineBuffer_.erase(0, newline + 1);
        processCodexExecLineLocked(std::move(line));
    }
}

bool AgentProcess::startCodexExecRun(const QueuedTask& task) {
    if (task.prompt.empty()) {
        return false;
    }
    if (readerThread.joinable()) {
        readerThread.join();
    }
    resetChildHandles();

    SECURITY_ATTRIBUTES sa = { sizeof(sa), nullptr, TRUE };
    HANDLE outputWrite = nullptr;
    HANDLE inputRead = nullptr;

    if (!CreatePipe(&hOutputRead, &outputWrite, &sa, 0)) {
        status = AgentStatus::Error;
        return false;
    }
    SetHandleInformation(hOutputRead, HANDLE_FLAG_INHERIT, 0);
    if (!CreatePipe(&inputRead, &hInputWrite, &sa, 0)) {
        CloseHandle(hOutputRead);
        hOutputRead = nullptr;
        CloseHandle(outputWrite);
        status = AgentStatus::Error;
        return false;
    }
    SetHandleInformation(hInputWrite, HANDLE_FLAG_INHERIT, 0);

    auto cmdLine = buildCodexExecCommandLine(task);
    auto wcwd = utf8ToWide(workingDirectory_);

    STARTUPINFOW si = { sizeof(si) };
    si.dwFlags = STARTF_USESTDHANDLES | STARTF_USESHOWWINDOW;
    si.hStdOutput = outputWrite;
    si.hStdError = outputWrite;
    si.hStdInput = inputRead;
    si.wShowWindow = SW_HIDE;

    PROCESS_INFORMATION pi{};
    BOOL ok = CreateProcessW(
        nullptr,
        cmdLine.data(),
        nullptr, nullptr, TRUE,
        CREATE_NO_WINDOW | CREATE_NEW_PROCESS_GROUP,
        nullptr,
        wcwd.c_str(),
        &si, &pi
    );

    CloseHandle(outputWrite);
    CloseHandle(inputRead);
    CloseHandle(hInputWrite);
    hInputWrite = nullptr;

    if (!ok) {
        if (hOutputRead) {
            CloseHandle(hOutputRead);
            hOutputRead = nullptr;
        }
        status = AgentStatus::Error;
        return false;
    }

    hProcess = pi.hProcess;
    CloseHandle(pi.hThread);
    completionHandled = false;
    runFinished_ = false;
    interruptRequested_ = false;
    currentRunResponse_.clear();
    jsonLineBuffer_.clear();
    unsigned long long now = static_cast<unsigned long long>(GetTickCount64());
    runStartTick_ = now;
    lastOutputTick_ = now;
    activeTask_ = ActiveTask{
        .tag = task.tag,
        .search_pos = outputBuffer.size(),
        .skip_echo_pair = false,
        .resume_context = task.resume_context,
    };
    currentRunTask_ = task;
    failedRun_.reset();
    execLogBuffer_.clear();
    status = AgentStatus::Running;
    {
        std::lock_guard lock(outputMutex);
        appendExecTraceLocked(task, cmdLine);
    }
    startReader();
    return true;
}

void AgentProcess::startReader() {
    readerThread = std::thread([this]() {
        char buf[4096];
        DWORD bytesRead = 0;
        while (hOutputRead && ReadFile(hOutputRead, buf, sizeof(buf), &bytesRead, nullptr) && bytesRead > 0) {
            appendChunk(buf, bytesRead);
            if (notifyHwnd) {
                PostMessage(notifyHwnd, WM_APP + 1, 0, 0);
            }
        }

        DWORD code = 0;
        if (hProcess) {
            GetExitCodeProcess(hProcess, &code);
        }
        exitCode = code;
        const bool interrupted = interruptRequested_.exchange(false);
        if (codexExecTransport_) {
            std::lock_guard lock(outputMutex);
            if (!jsonLineBuffer_.empty() && !interrupted) {
                processCodexExecLineLocked(std::move(jsonLineBuffer_));
                jsonLineBuffer_.clear();
            }
            if (interrupted) {
                activeTask_.reset();
                currentRunResponse_.clear();
                jsonLineBuffer_.clear();
                execLogBuffer_.clear();
                currentRunTask_.reset();
                failedRun_.reset();
                status = AgentStatus::Running;
                runFinished_ = false;
            } else if (activeTask_) {
                std::string response = trim(currentRunResponse_);
                std::string diagnostic = trim(tailForDiagnostic(execLogBuffer_));
                if (!response.empty()) {
                    completedPrompts_.push_back({
                        .tag = activeTask_->tag,
                        .response = response,
                    });
                    failedRun_.reset();
                    status = AgentStatus::Running;
                } else {
                    status = AgentStatus::Error;
                    failedRun_ = FailedRun{
                        .prompt = currentRunTask_ ? currentRunTask_->prompt : std::string(),
                        .tag = activeTask_->tag,
                        .detail = diagnostic,
                        .exit_code = code,
                        .likely_transient = looksTransientCodexFailure(diagnostic),
                    };
                    appendPlainLocked("Codex returned no final response.\n");
                }
                activeTask_.reset();
                currentRunTask_.reset();
            }
            if (!interrupted) {
                runFinished_ = true;
            }
        } else if (status != AgentStatus::Error) {
            status = (code == 0 || code == STILL_ACTIVE) ? AgentStatus::Done : AgentStatus::Error;
            runFinished_ = true;
        }
        if (notifyHwnd && !interrupted) {
            PostMessage(notifyHwnd, WM_APP + 2, 0, 0);
        }
    });
}

void AgentProcess::appendChunk(const char* data, size_t size) {
    std::lock_guard lock(outputMutex);
    lastOutputTick_ = static_cast<unsigned long long>(GetTickCount64());
    if (codexExecTransport_) {
        appendCodexExecChunkLocked(data, size);
        return;
    }

    rawOutputBuffer.append(data, size);
    terminal.feed(std::string_view(data, size));

    std::string plainDelta;
    transcriptParser_.feed(std::string_view(data, size), [&plainDelta](const team_app::vtparse::Sequence& seq) {
        switch (seq.kind) {
        case team_app::vtparse::Sequence::Kind::Print:
            plainDelta.push_back(seq.ch);
            break;
        case team_app::vtparse::Sequence::Kind::Control:
            if (seq.ch == '\n') plainDelta.push_back('\n');
            else if (seq.ch == '\t') plainDelta.push_back('\t');
            else if (seq.ch == '\r') plainDelta.push_back('\n');
            break;
        case team_app::vtparse::Sequence::Kind::Escape:
        case team_app::vtparse::Sequence::Kind::Csi:
        case team_app::vtparse::Sequence::Kind::Osc:
            break;
        }
    });

    outputBuffer += plainDelta;
    pendingOutput += plainDelta;
    hasNewOutput = !pendingOutput.empty();
    if (isInteractive() && !interactiveReady_) {
        if (outputBuffer.find("OpenAI Codex") != std::string::npos ||
            outputBuffer.find("/skills") != std::string::npos) {
            interactiveReady_ = true;
        }
    }
    scanCompletedTasksLocked();
    if (auto next = dispatchNextQueuedTaskLocked()) {
        sendInput(*next, true);
    }
}

std::string AgentProcess::composeWrappedPrompt(const std::string& prompt, const std::string& tag) const {
    if (tag.empty()) {
        return flattenPrompt(prompt);
    }
    const std::string begin = "<<" + tag + ":BEGIN>>";
    const std::string end = "<<" + tag + ":END>>";
    return "Wizard Team App protocol: start your answer with " + begin +
        " and end your answer with " + end +
        ". Do not use those tokens anywhere else. " + flattenPrompt(prompt);
}

bool AgentProcess::queuePrompt(const std::string& prompt, const std::string& tag, bool resume_context) {
    if (prompt.empty()) {
        return false;
    }

    if (codexExecTransport_) {
        if (runFinished_.load() && !finalizeFinishedRun()) {
            if (status == AgentStatus::Error) {
                return false;
            }
        }

        {
            std::lock_guard lock(outputMutex);
            if (childProcessRunning() || activeTask_) {
                queuedTasks_.push_back(QueuedTask{ prompt, tag, resume_context });
                std::ostringstream note;
                note << "[Team App] queued "
                     << (resume_context ? "resume" : "fresh")
                     << " turn";
                if (!tag.empty()) {
                    note << " tag=" << tag;
                }
                note << "\n";
                appendPlainLocked(note.str());
                return true;
            }
        }
        return startCodexExecRun(QueuedTask{ prompt, tag, resume_context });
    }

    std::optional<std::string> to_send;
    {
        std::lock_guard outLock(outputMutex);
        if (activeTask_ || (isInteractive() && !interactiveReady_)) {
            queuedTasks_.push_back(QueuedTask{ prompt, tag, resume_context });
            std::ostringstream note;
            note << "[Team App] queued interactive turn";
            if (!tag.empty()) {
                note << " tag=" << tag;
            }
            note << "\n";
            appendPlainLocked(note.str());
            return true;
        }
        if (!tag.empty()) {
            activeTask_ = ActiveTask{
                .tag = tag,
                .search_pos = outputBuffer.size(),
                .skip_echo_pair = isInteractive(),
                .resume_context = resume_context,
            };
        }
        to_send = composeWrappedPrompt(prompt, tag);
    }

    sendInput(*to_send, true);
    return true;
}

void AgentProcess::sendInput(const std::string& text, bool append_newline) {
    if (codexExecTransport_) {
        return;
    }
    if (!hInputWrite) {
        return;
    }
    DWORD written = 0;
    WriteFile(hInputWrite, text.data(), static_cast<DWORD>(text.size()), &written, nullptr);
    if (append_newline) {
        const char* newline = isInteractive() ? "\r" : "\n";
        if (isInteractive()) {
            Sleep(50);
        }
        WriteFile(hInputWrite, newline, static_cast<DWORD>(strlen(newline)), &written, nullptr);
    }
}

void AgentProcess::scanCompletedTasksLocked() {
    if (!activeTask_) {
        return;
    }

    const std::string beginToken = "<<" + activeTask_->tag + ":BEGIN>>";
    const std::string endToken = "<<" + activeTask_->tag + ":END>>";
    size_t searchPos = activeTask_->search_pos;

    while (true) {
        size_t begin = outputBuffer.find(beginToken, searchPos);
        if (begin == std::string::npos) {
            activeTask_->search_pos = searchPos;
            return;
        }
        size_t contentStart = begin + beginToken.size();
        size_t end = outputBuffer.find(endToken, contentStart);
        if (end == std::string::npos) {
            activeTask_->search_pos = begin;
            return;
        }
        if (activeTask_->skip_echo_pair) {
            activeTask_->skip_echo_pair = false;
            searchPos = end + endToken.size();
            continue;
        }

        completedPrompts_.push_back({
            .tag = activeTask_->tag,
            .response = trim(outputBuffer.substr(contentStart, end - contentStart)),
        });
        activeTask_.reset();
        return;
    }
}

std::optional<std::string> AgentProcess::dispatchNextQueuedTaskLocked() {
    if (activeTask_ || queuedTasks_.empty()) {
        return std::nullopt;
    }
    if (isInteractive() && !interactiveReady_) {
        return std::nullopt;
    }

    QueuedTask next = std::move(queuedTasks_.front());
    queuedTasks_.pop_front();
    if (!next.tag.empty()) {
        activeTask_ = ActiveTask{
            .tag = next.tag,
            .search_pos = outputBuffer.size(),
            .skip_echo_pair = isInteractive(),
            .resume_context = next.resume_context,
        };
    }
    return composeWrappedPrompt(next.prompt, next.tag);
}

void AgentProcess::resizeTerminal(short cols, short rows) {
    if (codexExecTransport_) {
        terminal.resize(cols, rows);
        return;
    }
    auto resizePseudoConsole = loadResizePseudoConsole();
    if (hPseudoConsole && resizePseudoConsole) {
        COORD size{ cols, rows };
        resizePseudoConsole(hPseudoConsole, size);
        terminal.resize(cols, rows);
    }
}

std::string AgentProcess::drainOutput() {
    std::lock_guard lock(outputMutex);
    std::string result;
    if (hasNewOutput) {
        result = std::move(pendingOutput);
        pendingOutput.clear();
        hasNewOutput = false;
    }
    return result;
}

std::optional<CompletedPrompt> AgentProcess::drainCompletedPrompt() {
    std::lock_guard lock(outputMutex);
    if (completedPrompts_.empty()) {
        return std::nullopt;
    }
    CompletedPrompt prompt = std::move(completedPrompts_.front());
    completedPrompts_.pop_front();
    return prompt;
}

bool AgentProcess::awaitingResponse() const {
    std::lock_guard lock(outputMutex);
    return activeTask_.has_value();
}

std::optional<FailedRun> AgentProcess::failedRun() const {
    std::lock_guard lock(outputMutex);
    return failedRun_;
}

void AgentProcess::clearFailedRun() {
    std::lock_guard lock(outputMutex);
    failedRun_.reset();
}

bool AgentProcess::finalizeFinishedRun() {
    if (!codexExecTransport_ || !runFinished_.load()) {
        return false;
    }

    if (readerThread.joinable()) {
        readerThread.join();
    }
    resetChildHandles();

    std::optional<QueuedTask> next;
    {
        std::lock_guard lock(outputMutex);
        runFinished_ = false;
        if (status != AgentStatus::Error && !queuedTasks_.empty()) {
            next = std::move(queuedTasks_.front());
            queuedTasks_.pop_front();
        }
    }

    if (status == AgentStatus::Error) {
        return false;
    }
    if (!next) {
        status = AgentStatus::Running;
        return false;
    }
    return startCodexExecRun(*next);
}

bool AgentProcess::interruptActiveRun(const std::string& reason) {
    if (!codexExecTransport_ || !hProcess || !childProcessRunning()) {
        return false;
    }

    {
        std::lock_guard lock(outputMutex);
        if (!reason.empty()) {
            appendPlainLocked("\n[Team App supervisor redirect] " + reason + "\n");
        } else {
            appendPlainLocked("\n[Team App supervisor redirect]\n");
        }
    }

    interruptRequested_ = true;
    TerminateProcess(hProcess, 2);
    if (readerThread.joinable()) {
        readerThread.join();
    }
    resetChildHandles();

    {
        std::lock_guard lock(outputMutex);
        activeTask_.reset();
        currentRunResponse_.clear();
        jsonLineBuffer_.clear();
        execLogBuffer_.clear();
        currentRunTask_.reset();
        failedRun_.reset();
        runFinished_ = false;
        status = AgentStatus::Running;
    }
    completionHandled = false;
    return true;
}

unsigned long long AgentProcess::runDurationMs() const {
    std::lock_guard lock(outputMutex);
    unsigned long long start = runStartTick_.load();
    if (!start || !activeTask_) {
        return 0;
    }
    unsigned long long now = static_cast<unsigned long long>(GetTickCount64());
    return now > start ? (now - start) : 0;
}

unsigned long long AgentProcess::idleDurationMs() const {
    std::lock_guard lock(outputMutex);
    unsigned long long last = lastOutputTick_.load();
    if (!last || !activeTask_) {
        return 0;
    }
    unsigned long long now = static_cast<unsigned long long>(GetTickCount64());
    return now > last ? (now - last) : 0;
}

void AgentProcess::kill() {
    if (hInputWrite) {
        CloseHandle(hInputWrite);
        hInputWrite = nullptr;
    }
    if (hProcess) {
        TerminateProcess(hProcess, 1);
    }
    cleanupTransientFiles();
}

AgentProcess::~AgentProcess() {
    kill();
    if (readerThread.joinable()) {
        readerThread.join();
    }
    if (hProcess) CloseHandle(hProcess);
    if (hOutputRead) CloseHandle(hOutputRead);
    if (hPseudoConsole) {
        if (auto closePseudoConsole = loadClosePseudoConsole()) {
            closePseudoConsole(hPseudoConsole);
        }
    }
}

std::filesystem::path AgentProcess::artifactDir() const {
    std::filesystem::path path = teamAppArtifactRoot();
    std::error_code ec;
    std::filesystem::create_directories(path, ec);
    return path;
}

void AgentProcess::cleanupTransientFiles() {
    std::error_code ec;
    for (const auto& path : transientFiles_) {
        std::filesystem::remove(path, ec);
        ec.clear();
    }
    transientFiles_.clear();
}

AgentProcess* AgentManager::spawn(const std::string& id, const std::string& role,
                                  const std::wstring& label, const LaunchProfile& profile,
                                  const std::string& prompt, const std::string& cwd) {
    auto proc = std::make_unique<AgentProcess>();
    proc->id = id;
    proc->role = role;
    proc->label = label;
    proc->notifyHwnd = notifyHwnd_;
    if (!proc->spawn(profile, prompt, cwd)) {
        proc->status = AgentStatus::Error;
    }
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
            latest = p.get();
        }
    }
    return latest;
}

std::vector<AgentProcess*> AgentManager::getAll() {
    std::vector<AgentProcess*> result;
    for (auto& p : processes_) {
        result.push_back(p.get());
    }
    return result;
}

void AgentManager::killAll() {
    for (auto& p : processes_) {
        p->kill();
    }
}

PythonResult AgentManager::runPythonScript(const std::string& script_path,
                                           const std::string& json_input,
                                           int timeout_ms) {
    PythonResult result;
    auto artifactRoot = teamAppArtifactRoot();
    auto inputPath = artifactRoot / ("_wr_py_" +
        std::to_string(static_cast<unsigned int>(GetCurrentProcessId())) + "_" +
        std::to_string(static_cast<unsigned long long>(GetTickCount64())) + ".json");
    std::string inputFile = inputPath.string();
    {
        std::ofstream out(inputFile, std::ios::binary | std::ios::trunc);
        out << json_input;
    }

    std::string cmd = "python \"" + script_path + "\" < \"" + inputFile + "\"";
    auto command = runCommand(cmd, {}, timeout_ms);
    result.success = command.success;
    result.exit_code = command.exit_code;
    result.json_output = command.output;
    std::error_code ec;
    std::filesystem::remove(inputPath, ec);
    return result;
}

CommandResult AgentManager::runCommand(const std::string& command_line,
                                       const std::string& cwd,
                                       int timeout_ms) {
    CommandResult result;

    SECURITY_ATTRIBUTES sa = { sizeof(sa), nullptr, TRUE };
    HANDLE readPipe = nullptr;
    HANDLE writePipe = nullptr;
    CreatePipe(&readPipe, &writePipe, &sa, 0);
    SetHandleInformation(readPipe, HANDLE_FLAG_INHERIT, 0);

    STARTUPINFOA si = { sizeof(si) };
    si.dwFlags = STARTF_USESTDHANDLES | STARTF_USESHOWWINDOW;
    si.hStdOutput = writePipe;
    si.hStdError = writePipe;
    si.hStdInput = INVALID_HANDLE_VALUE;
    si.wShowWindow = SW_HIDE;

    PROCESS_INFORMATION pi{};
    std::string fullCmd = "cmd.exe /d /c " + command_line;
    BOOL ok = CreateProcessA(
        nullptr,
        fullCmd.data(),
        nullptr, nullptr, TRUE,
        CREATE_NO_WINDOW,
        nullptr,
        cwd.empty() ? nullptr : cwd.c_str(),
        &si, &pi
    );

    CloseHandle(writePipe);
    if (!ok) {
        CloseHandle(readPipe);
        return result;
    }

    DWORD waitResult = WaitForSingleObject(pi.hProcess, timeout_ms);
    if (waitResult == WAIT_TIMEOUT) {
        TerminateProcess(pi.hProcess, 1);
        WaitForSingleObject(pi.hProcess, 1000);
    }

    char buf[8192];
    DWORD bytesRead = 0;
    while (ReadFile(readPipe, buf, sizeof(buf), &bytesRead, nullptr) && bytesRead > 0) {
        result.output.append(buf, bytesRead);
    }

    DWORD exitCode = 1;
    GetExitCodeProcess(pi.hProcess, &exitCode);
    result.exit_code = static_cast<int>(exitCode);
    result.success = (exitCode == 0);

    CloseHandle(pi.hProcess);
    CloseHandle(pi.hThread);
    CloseHandle(readPipe);
    return result;
}

void AgentManager::pollOutput(std::function<void(AgentProcess*, const std::string&)> onOutput) {
    for (auto& p : processes_) {
        std::string out = p->drainOutput();
        if (!out.empty() || (p->hasFinishedRun() && !p->completionHandled)) {
            onOutput(p.get(), out);
        }
    }
}
