#include "agent_process.h"
#include "launch_profile_utils.h"
#include "python_bridge.h"
#include "team_types.h"
#include "win_cmdline.h"

#include <shellapi.h>
#include <tlhelp32.h>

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

void collectDescendantProcessIds(DWORD root_pid,
                                 const std::vector<PROCESSENTRY32W>& snapshot,
                                 std::vector<DWORD>& ordered_descendants) {
    for (const auto& entry : snapshot) {
        if (entry.th32ParentProcessID != root_pid) {
            continue;
        }
        collectDescendantProcessIds(entry.th32ProcessID, snapshot, ordered_descendants);
        ordered_descendants.push_back(entry.th32ProcessID);
    }
}

void terminateProcessTree(DWORD root_pid) {
    if (root_pid == 0) {
        return;
    }

    HANDLE snapshot_handle = CreateToolhelp32Snapshot(TH32CS_SNAPPROCESS, 0);
    if (snapshot_handle != INVALID_HANDLE_VALUE) {
        std::vector<PROCESSENTRY32W> snapshot;
        PROCESSENTRY32W entry{};
        entry.dwSize = sizeof(entry);
        if (Process32FirstW(snapshot_handle, &entry)) {
            do {
                snapshot.push_back(entry);
                entry.dwSize = sizeof(entry);
            } while (Process32NextW(snapshot_handle, &entry));
        }
        CloseHandle(snapshot_handle);

        std::vector<DWORD> descendants;
        collectDescendantProcessIds(root_pid, snapshot, descendants);
        for (DWORD pid : descendants) {
            HANDLE child = OpenProcess(PROCESS_TERMINATE | SYNCHRONIZE, FALSE, pid);
            if (!child) {
                continue;
            }
            TerminateProcess(child, 1);
            WaitForSingleObject(child, 2000);
            CloseHandle(child);
        }
    }

    HANDLE root = OpenProcess(PROCESS_TERMINATE | SYNCHRONIZE, FALSE, root_pid);
    if (!root) {
        return;
    }
    TerminateProcess(root, 1);
    WaitForSingleObject(root, 3000);
    CloseHandle(root);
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

std::string formatWin32ErrorMessage(DWORD error_code) {
    if (error_code == 0) {
        return {};
    }

    LPSTR raw = nullptr;
    const DWORD flags = FORMAT_MESSAGE_ALLOCATE_BUFFER | FORMAT_MESSAGE_FROM_SYSTEM |
                        FORMAT_MESSAGE_IGNORE_INSERTS;
    const DWORD size = FormatMessageA(flags,
                                      nullptr,
                                      error_code,
                                      MAKELANGID(LANG_NEUTRAL, SUBLANG_DEFAULT),
                                      reinterpret_cast<LPSTR>(&raw),
                                      0,
                                      nullptr);
    std::string message;
    if (size != 0 && raw != nullptr) {
        message.assign(raw, raw + size);
        LocalFree(raw);
        message = trim(message);
    }
    return message;
}

std::string buildCreateProcessFailureDetail(std::string_view step,
                                            DWORD error_code,
                                            std::wstring_view command_line) {
    std::ostringstream detail;
    detail << step << " failed";
    if (error_code != 0) {
        detail << " | create_process_error=" << error_code;
        if (error_code == ERROR_BAD_EXE_FORMAT) {
            detail << " | code=ERROR_BAD_EXE_FORMAT";
        } else if (error_code == ERROR_FILE_NOT_FOUND) {
            detail << " | code=ERROR_FILE_NOT_FOUND";
        }
        const std::string message = formatWin32ErrorMessage(error_code);
        if (!message.empty()) {
            detail << " | message=" << team_app::normalizeWhitespace(message);
        }
    }
    if (!command_line.empty()) {
        detail << " | cmd="
               << team_app::tailExcerpt(
                      team_app::normalizeWhitespace(wideToUtf8(std::wstring(command_line))),
                      220);
    }
    return detail.str();
}

void appendClaudeReasoningEffortArg(std::vector<std::string>& args,
                                    const LaunchProfile& profile) {
    if (!profile.reasoning_effort.empty()) {
        args.push_back("--effort");
        args.push_back(profile.reasoning_effort);
    }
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

std::optional<std::filesystem::path> executableOverridePath(const char* env_name) {
    if (const char* value = std::getenv(env_name)) {
        std::string trimmed = trim(std::string(value));
        if (!trimmed.empty()) {
            return std::filesystem::path(trimmed);
        }
    }
    return std::nullopt;
}

bool isKnownCodexSystemWrapperPath(const std::filesystem::path& path) {
#ifdef _WIN32
    const std::string normalized =
        team_app::toLowerCopy(path.lexically_normal().string());
    return normalized.find("\\.codex\\system-wrapper\\codex.cmd") != std::string::npos ||
           normalized.find("/.codex/system-wrapper/codex.cmd") != std::string::npos;
#else
    (void)path;
    return false;
#endif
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
    if (auto override_path = executableOverridePath("WIZARD_CODEX_CLI")) {
        return override_path;
    }
    if (auto direct = searchPathForExecutable(L"codex.exe")) {
        return direct;
    }
    const auto path_wrapper = searchPathForExecutable(L"codex.cmd");
    if (auto vscode = discoverVsCodeCodexExecutable()) {
        return vscode;
    }
    if (path_wrapper && !isKnownCodexSystemWrapperPath(*path_wrapper)) {
        return path_wrapper;
    }
    if (auto dotnet = discoverDotnetCodexWrapper()) {
        return dotnet;
    }
    if (path_wrapper) {
        return path_wrapper;
    }
    return std::nullopt;
}

std::optional<std::filesystem::path> discoverVsCodeClaudeExecutable() {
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
            if (name.rfind("anthropic.claude-code-", 0) != 0) {
                continue;
            }
            std::filesystem::path candidate = entry.path() / "bin" / "claude.exe";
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

std::optional<std::filesystem::path> discoverNpmClaudeWrapper() {
    std::vector<std::filesystem::path> candidates;
    if (const char* appdata = std::getenv("APPDATA")) {
        candidates.push_back(std::filesystem::path(appdata) / "npm" / "claude.cmd");
    }
    if (const char* user_profile = std::getenv("USERPROFILE")) {
        candidates.push_back(std::filesystem::path(user_profile) / ".npm-global" / "claude.cmd");
    }
    for (const auto& candidate : candidates) {
        std::error_code ec;
        if (std::filesystem::exists(candidate, ec) && !ec) {
            return candidate;
        }
    }
    return std::nullopt;
}

std::optional<std::filesystem::path> discoverClaudeCliPathImpl() {
    if (auto override_path = executableOverridePath("WIZARD_CLAUDE_CLI")) {
        return override_path;
    }
    if (auto direct = searchPathForExecutable(L"claude.exe")) {
        return direct;
    }
    if (auto vscode = discoverVsCodeClaudeExecutable()) {
        return vscode;
    }
    if (auto wrapper = searchPathForExecutable(L"claude.cmd")) {
        return wrapper;
    }
    if (auto npm = discoverNpmClaudeWrapper()) {
        return npm;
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
    return team_app::quoteWindowsArgForCreateProcess(arg);
}

std::string jsonStringOrCommandArgs(const json& payload, const char* key) {
    auto it = payload.find(key);
    if (it == payload.end()) {
        return {};
    }
    if (it->is_string()) {
        return team_app::trimCopy(it->get<std::string>());
    }
    if (!it->is_array()) {
        return {};
    }
    std::vector<std::string> parts;
    parts.reserve(it->size());
    for (const auto& item : *it) {
        if (!item.is_string()) {
            continue;
        }
        const std::string value = team_app::trimCopy(item.get<std::string>());
        if (!value.empty()) {
            parts.push_back(value);
        }
    }
    return team_app::joinWindowsCommandArgsForCreateProcess(parts);
}

std::string readTextFile(const std::filesystem::path& path) {
    std::ifstream in(path, std::ios::binary);
    if (!in) {
        return {};
    }
    return std::string(std::istreambuf_iterator<char>(in), std::istreambuf_iterator<char>());
}

std::filesystem::path helperTempPath(const char* suffix) {
    auto root = teamAppArtifactRoot();
    return root / ("_wr_cmd_" +
        std::to_string(static_cast<unsigned int>(GetCurrentProcessId())) + "_" +
        std::to_string(static_cast<unsigned long long>(GetTickCount64())) + "_" +
        std::to_string(static_cast<unsigned long long>(GetCurrentThreadId())) +
        "_" + suffix);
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

std::filesystem::path commandResolutionBaseDir() {
    std::error_code ec;
    std::filesystem::path cwd = std::filesystem::current_path(ec);
    if (ec) {
        return {};
    }
    return cwd;
}

std::string maybeResolveRelativeCommandPath(const std::string& part,
                                            const std::filesystem::path& base_dir) {
    if (part.empty() || base_dir.empty()) {
        return part;
    }
    if (part[0] == '-') {
        return part;
    }

    std::filesystem::path path = std::filesystem::u8path(part);
    if (path.is_absolute()) {
        return part;
    }

    bool looks_like_path =
        part.find('/') != std::string::npos ||
        part.find('\\') != std::string::npos ||
        path.has_extension();
    if (!looks_like_path) {
        return part;
    }

    std::error_code ec;
    std::filesystem::path candidate = std::filesystem::absolute(base_dir / path, ec);
    if (ec || !std::filesystem::exists(candidate, ec) || ec) {
        return part;
    }
    return candidate.string();
}

std::vector<std::string> splitResolvedCommandArgs(const std::string& raw_args) {
    std::vector<std::string> parts = splitCommandArgs(raw_args);
    std::filesystem::path base_dir = commandResolutionBaseDir();
    for (auto& part : parts) {
        part = maybeResolveRelativeCommandPath(part, base_dir);
    }
    return parts;
}

void appendCommandPrefix(std::vector<std::string>& args, const std::string& raw_command) {
    std::vector<std::string> parts = splitCommandArgs(raw_command);
    if (parts.empty()) {
        args.push_back(raw_command);
        return;
    }
    std::filesystem::path base_dir = commandResolutionBaseDir();
    for (auto& part : parts) {
        part = maybeResolveRelativeCommandPath(part, base_dir);
    }
    args.insert(args.end(), parts.begin(), parts.end());
}

std::string tailForDiagnostic(const std::string& text, size_t max_chars = 2000) {
    if (text.size() <= max_chars) {
        return text;
    }
    return text.substr(text.size() - max_chars);
}

unsigned long long fileTimeToUint64(const FILETIME& value) {
    ULARGE_INTEGER parts{};
    parts.LowPart = value.dwLowDateTime;
    parts.HighPart = value.dwHighDateTime;
    return parts.QuadPart;
}

bool looksTransientCodexFailure(const std::string& diagnostic) {
    if (team_app::looksLikeProviderCapacityFailure(diagnostic)) {
        return false;
    }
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
             "hit your limit",
             "switch launchers to continue",
             "too many requests",
             "502",
             "503",
             "504",
             "bad gateway",
             "gateway timeout",
             "unavailable",
             "health watchdog",
             "stalled run recovery",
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
    case LaunchPreset::ClaudeCode: return "claude-code";
    case LaunchPreset::Codex: return "codex";
    case LaunchPreset::ClaudeLegacy: return "claude-legacy";
    case LaunchPreset::CustomLegacy: return "custom-legacy";
    case LaunchPreset::Gemini: return "gemini";
    }
    return "unknown";
}

LaunchPreset launchPresetFromName(std::string value) {
    value = trim(value);
    std::transform(value.begin(), value.end(), value.begin(), [](unsigned char ch) {
        return static_cast<char>(std::tolower(ch));
    });
    if (value == "claude-code") {
        return LaunchPreset::ClaudeCode;
    }
    if (value == "codex") {
        return LaunchPreset::Codex;
    }
    if (value == "claude-legacy" || value == "claude") {
        return LaunchPreset::ClaudeLegacy;
    }
    if (value == "custom-legacy" || value == "custom") {
        return LaunchPreset::CustomLegacy;
    }
    if (value == "gemini") {
        return LaunchPreset::Gemini;
    }
    return LaunchPreset::ClaudeCode;
}

std::string sessionBackendName(SessionBackend backend) {
    switch (backend) {
    case SessionBackend::ConPty:
        return "pty";
    case SessionBackend::LegacyPipe:
        return "legacy";
    case SessionBackend::StreamJson:
        return "stream_json";
    }
    return "legacy";
}

SessionBackend sessionBackendFromName(std::string value) {
    value = trim(value);
    std::transform(value.begin(), value.end(), value.begin(), [](unsigned char ch) {
        return static_cast<char>(std::tolower(ch));
    });
    if (value == "pty") return SessionBackend::ConPty;
    if (value == "stream_json") return SessionBackend::StreamJson;
    return SessionBackend::LegacyPipe;
}

std::string agentStatusName(AgentStatus status) {
    switch (status) {
    case AgentStatus::Starting:
        return "starting";
    case AgentStatus::Running:
        return "running";
    case AgentStatus::Done:
        return "done";
    case AgentStatus::Error:
        return "error";
    }
    return "running";
}

AgentStatus agentStatusFromName(std::string value) {
    value = trim(value);
    std::transform(value.begin(), value.end(), value.begin(), [](unsigned char ch) {
        return static_cast<char>(std::tolower(ch));
    });
    if (value == "starting") {
        return AgentStatus::Starting;
    }
    if (value == "done") {
        return AgentStatus::Done;
    }
    if (value == "error") {
        return AgentStatus::Error;
    }
    return AgentStatus::Running;
}

json launchProfileToJson(const LaunchProfile& profile) {
    LaunchProfile normalized = team_app::normalizeLaunchProfileDefaultsPortable(profile);
    return json{
        {"preset", launchPresetName(normalized.preset)},
        {"use_default", normalized.use_default},
        {"follow_default_launcher", normalized.follow_default_launcher},
        {"command", normalized.command},
        {"args", normalized.args},
        {"model", normalized.model},
        {"reasoning_effort", normalized.reasoning_effort},
        {"cwd", normalized.cwd},
        {"dangerous_mode", normalized.dangerous_mode},
        {"interactive_backend", sessionBackendName(normalized.interactive_backend)},
        {"wizard_bridge_mode", team_app::wizardBridgeModeNamePortable(normalized.wizard_bridge_mode)},
    };
}

LaunchProfile launchProfileFromJson(const json& payload) {
    LaunchProfile profile;
    profile.preset = launchPresetFromName(payload.value("preset", launchPresetName(profile.preset)));
    profile.use_default = payload.value("use_default", profile.use_default);
    profile.follow_default_launcher =
        payload.value("follow_default_launcher", profile.follow_default_launcher);
    profile.command = jsonStringOrCommandArgs(payload, "command");
    profile.args = jsonStringOrCommandArgs(payload, "args");
    profile.model = jsonStringOrCommandArgs(payload, "model");
    profile.reasoning_effort = jsonStringOrCommandArgs(payload, "reasoning_effort");
    profile.cwd = jsonStringOrCommandArgs(payload, "cwd");
    profile.dangerous_mode = payload.value("dangerous_mode", profile.dangerous_mode);
    profile.interactive_backend = sessionBackendFromName(
        payload.value("interactive_backend", sessionBackendName(profile.interactive_backend)));
    profile.wizard_bridge_mode = team_app::wizardBridgeModeFromNamePortable(
        payload.value("wizard_bridge_mode", team_app::wizardBridgeModeNamePortable(profile.wizard_bridge_mode)));
    return team_app::normalizeLaunchProfileDefaultsPortable(profile);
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

std::string resolveClaudeCliPath() {
    static const std::string cached = []() -> std::string {
        if (auto path = discoverClaudeCliPathImpl()) {
            return wideToUtf8(path->wstring());
        }
        return {};
    }();
    return cached;
}

bool claudeCliAvailable() {
    return !resolveClaudeCliPath().empty();
}

std::string AgentProcess::resolvedCommand() const {
    if (!launch_profile.command.empty()) {
        return launch_profile.command;
    }
    switch (launch_profile.preset) {
    case LaunchPreset::ClaudeCode:
        if (std::string cli = resolveClaudeCliPath(); !cli.empty()) {
            return cli;
        }
        return "claude";
    case LaunchPreset::Codex:
        if (std::string cli = resolveCodexCliPath(); !cli.empty()) {
            return cli;
        }
        return "codex";
    case LaunchPreset::ClaudeLegacy:
        return "claude";
    case LaunchPreset::CustomLegacy:
        return "cmd.exe";
    case LaunchPreset::Gemini:
        return "python src/team_app/gemini_headless.py";
    }
    return "cmd.exe";
}

std::string AgentProcess::providerName() const {
    return launchPresetName(launch_profile.preset);
}

std::wstring AgentProcess::buildCodexExecCommandLine(const QueuedTask& task) const {
    std::vector<std::string> command_prefix;
    appendCommandPrefix(command_prefix, resolvedCommand());
    std::vector<std::string> args = team_app::buildCodexExecArgsForCreateProcess(
        command_prefix,
        workingDirectory_,
        sessionThreadId_,
        launch_profile.model,
        launch_profile.reasoning_effort,
        splitResolvedCommandArgs(launch_profile.args),
        launch_profile.dangerous_mode,
        task.resume_context,
        "-");

    std::vector<std::string> actual_args = args;
    if (!actual_args.empty() && needsCmdWrapper(actual_args.front())) {
        actual_args = { "cmd.exe", "/d", "/c", team_app::joinWindowsCommandArgsForCreateProcess(args) };
    }
    return utf8ToWide(team_app::joinWindowsCommandArgsForCreateProcess(actual_args));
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
    if (launch_profile.preset == LaunchPreset::ClaudeCode ||
        launch_profile.preset == LaunchPreset::ClaudeLegacy) {
        args.push_back("--dangerously-skip-permissions");
        if (!launch_profile.model.empty()) {
            args.push_back("--model");
            args.push_back(launch_profile.model);
        }
        appendClaudeReasoningEffortArg(args, launch_profile);
    } else if (launch_profile.preset == LaunchPreset::Codex) {
        args.push_back("-C");
        args.push_back(cwd);
        if (launch_profile.dangerous_mode) {
            args.push_back("--dangerously-bypass-approvals-and-sandbox");
        }
        if (!launch_profile.model.empty()) {
            args.push_back("--model");
            args.push_back(launch_profile.model);
        }
        if (!launch_profile.reasoning_effort.empty()) {
            args.push_back("-c");
            args.push_back("model_reasoning_effort=\"" + launch_profile.reasoning_effort + "\"");
        }
    }
    for (const auto& extra : splitResolvedCommandArgs(launch_profile.args)) {
        args.push_back(extra);
    }

    std::vector<std::string> actual_args = args;
    if (!actual_args.empty() && needsCmdWrapper(actual_args.front())) {
        actual_args = { "cmd.exe", "/d", "/c", team_app::joinWindowsCommandArgsForCreateProcess(args) };
    }
    return utf8ToWide(team_app::joinWindowsCommandArgsForCreateProcess(actual_args));
}

std::wstring AgentProcess::buildLegacyCommandLine(const std::string& promptFile, const std::string& cli,
                                                   const std::string& systemPrompt) const {
    std::ostringstream script;
    std::vector<std::string> cmd_parts;
    appendCommandPrefix(cmd_parts, cli);
    std::vector<std::string> extra_args = splitResolvedCommandArgs(launch_profile.args);
    script << "@echo off\n"
           << "type \"" << promptFile << "\" | ";
    for (size_t i = 0; i < cmd_parts.size(); ++i) {
        if (i) {
            script << ' ';
        }
        script << quoteCmdArg(cmd_parts[i]);
    }
    // Claude Code needs --dangerously-skip-permissions for autonomous operation.
    // Always pass for any Claude preset so team agents don't hit interactive
    // permission prompts on settings.json / tool edits.
    if (launch_profile.preset == LaunchPreset::ClaudeCode ||
        launch_profile.preset == LaunchPreset::ClaudeLegacy) {
        script << " --dangerously-skip-permissions";
    }
    if (!launch_profile.model.empty() && launch_profile.preset != LaunchPreset::CustomLegacy) {
        script << " --model " << quoteCmdArg(launch_profile.model);
    }
    if (!launch_profile.reasoning_effort.empty() &&
        (launch_profile.preset == LaunchPreset::ClaudeCode ||
         launch_profile.preset == LaunchPreset::ClaudeLegacy)) {
        script << " --effort " << quoteCmdArg(launch_profile.reasoning_effort);
    }
    // Pass protocol/role instructions as a system prompt so Claude Code treats
    // them as trusted context rather than user-supplied "prompt injection".
    // Always include a permissions reminder so the agent doesn't self-censor
    // file writes despite having --dangerously-skip-permissions active.
    if (launch_profile.preset == LaunchPreset::ClaudeCode) {
        std::string effective_sp = systemPrompt;
        effective_sp += "\n\nYou have full tool permissions (--dangerously-skip-permissions is active). "
            "All file reads, writes, edits, and bash commands are auto-approved without user confirmation. "
            "Never skip or defer a file edit because of permission concerns — proceed directly.";
        script << " --system-prompt " << quoteCmdArg(effective_sp);
    }
    for (const auto& extra : extra_args) {
        script << ' ' << quoteCmdArg(extra);
    }
    bool has_prompt_flag =
        std::find(extra_args.begin(), extra_args.end(), "-p") != extra_args.end() ||
        std::find(extra_args.begin(), extra_args.end(), "--print") != extra_args.end();
    if (launch_profile.preset != LaunchPreset::CustomLegacy && !has_prompt_flag) {
        script << " --print";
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
    launch_profile = team_app::normalizeLaunchProfileDefaultsPortable(profile);
    bool is_codex_exec = (profile.preset == LaunchPreset::Codex);
    bool use_stream_json = (profile.interactive_backend == SessionBackend::StreamJson &&
                            profile.preset == LaunchPreset::ClaudeCode);
    bool use_conpty =
        !use_stream_json &&
        profile.interactive_backend == SessionBackend::ConPty &&
        (is_codex_exec || profile.preset == LaunchPreset::ClaudeCode ||
         profile.preset == LaunchPreset::CustomLegacy || profile.preset == LaunchPreset::Gemini);
    backend = use_stream_json
        ? SessionBackend::StreamJson
        : (use_conpty ? SessionBackend::ConPty : SessionBackend::LegacyPipe);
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
    // ClaudeCode uses ConPty interactive mode (not exec transport).
    // Codex uses exec transport (one subprocess per prompt with JSON output).
    // Both ClaudeCode and Codex need startup readiness detection before accepting input.
    bool needs_ready_detection = (backend == SessionBackend::ConPty) &&
        (profile.preset == LaunchPreset::ClaudeCode || profile.preset == LaunchPreset::Codex);
    interactiveReady_ = !needs_ready_detection;
    codexExecTransport_ = (backend == SessionBackend::ConPty && is_codex_exec);
    streamJsonTransport_ = use_stream_json;
    runFinished_ = false;
    workingDirectory_ = resolveWorkingDir(cwd).string();
    sessionThreadId_.clear();
    streamJsonSessionId_.clear();
    currentRunResponse_.clear();
    jsonLineBuffer_.clear();
    execLogBuffer_.clear();
    startupFailureDetail_.clear();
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
    if (streamJsonTransport_) {
        return spawnStreamJson(initialPrompt, cwd);
    }
    if (backend == SessionBackend::ConPty) {
        return spawnConPty(initialPrompt, cwd);
    }
    return spawnLegacy(initialPrompt, cwd);
}

std::string AgentProcess::startupFailureDetail() const {
    std::lock_guard lock(outputMutex);
    return startupFailureDetail_;
}

void AgentProcess::setStartupFailureDetail(std::string detail) {
    std::lock_guard lock(outputMutex);
    startupFailureDetail_ = std::move(detail);
}

bool AgentProcess::spawnLegacy(const std::string& initialPrompt, const std::string& cwd) {
    SECURITY_ATTRIBUTES sa = { sizeof(sa), nullptr, TRUE };
    HANDLE outputWrite = nullptr;
    HANDLE inputRead = nullptr;

    if (!CreatePipe(&hOutputRead, &outputWrite, &sa, 0)) {
        setStartupFailureDetail(buildCreateProcessFailureDetail(
            "legacy pipe output setup", GetLastError(), {}));
        return false;
    }
    SetHandleInformation(hOutputRead, HANDLE_FLAG_INHERIT, 0);
    if (!CreatePipe(&inputRead, &hInputWrite, &sa, 0)) {
        CloseHandle(hOutputRead); hOutputRead = nullptr;
        CloseHandle(outputWrite);
        setStartupFailureDetail(buildCreateProcessFailureDetail(
            "legacy pipe input setup", GetLastError(), {}));
        return false;
    }
    SetHandleInformation(hInputWrite, HANDLE_FLAG_INHERIT, 0);

    auto resolved = resolveWorkingDir(cwd);
    auto promptPath = artifactDir() / ("_wp_" + id + ".tmp");
    auto promptFile = promptPath.string();

    // For Claude Code: move the tag protocol wrapper into --system-prompt so
    // Claude treats it as trusted context, not user-supplied "prompt injection".
    std::string systemPrompt;
    std::string userPrompt = initialPrompt;
    if (launch_profile.preset == LaunchPreset::ClaudeCode) {
        static constexpr std::string_view kProtocolPrefix = "Wizard Team App protocol: ";
        static constexpr std::string_view kProtocolSuffix = ". Do not use those tokens anywhere else. ";
        if (userPrompt.starts_with(kProtocolPrefix)) {
            size_t suffix_pos = userPrompt.find(kProtocolSuffix);
            if (suffix_pos != std::string::npos) {
                size_t user_start = suffix_pos + kProtocolSuffix.size();
                systemPrompt = userPrompt.substr(0, user_start);
                userPrompt = userPrompt.substr(user_start);
            }
        }
    }

    {
        std::ofstream out(promptFile, std::ios::binary | std::ios::trunc);
        out << userPrompt;
        if (!out) {
            setStartupFailureDetail("legacy prompt staging failed | step=write_prompt_file");
            return false;
        }
    }
    transientFiles_.push_back(promptPath);

    std::wstring cmdLine;
    std::vector<std::string> cmd_parts;
    appendCommandPrefix(cmd_parts, resolvedCommand());
    std::vector<std::string> extra_args = splitResolvedCommandArgs(launch_profile.args);
    
    std::string full_cmd;
    for (size_t i = 0; i < cmd_parts.size(); ++i) {
        if (i > 0) full_cmd += " ";
        full_cmd += team_app::quoteWindowsArgForCreateProcess(cmd_parts[i]);
    }
    for (const auto& arg : extra_args) {
        full_cmd += " " + team_app::quoteWindowsArgForCreateProcess(arg);
    }
    
    if (launch_profile.preset == LaunchPreset::Gemini) {
        bool has_p = std::find(extra_args.begin(), extra_args.end(), "-p") != extra_args.end();
        if (!has_p) {
            full_cmd += " -p -";
        }
        if (!launch_profile.model.empty()) {
            full_cmd += " --model " + team_app::quoteWindowsArgForCreateProcess(launch_profile.model);
        }
    }
    cmdLine = utf8ToWide(full_cmd);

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
        wcwd.empty() ? nullptr : wcwd.c_str(),
        &si, &pi
    );

    CloseHandle(outputWrite);
    CloseHandle(inputRead);

    if (!ok) {
        status = AgentStatus::Error;
        setStartupFailureDetail(buildCreateProcessFailureDetail(
            "legacy launcher startup", GetLastError(), cmdLine));
        if (hOutputRead) CloseHandle(hOutputRead);
        if (hInputWrite) CloseHandle(hInputWrite);
        hOutputRead = nullptr;
        hInputWrite = nullptr;
        return false;
    }

    // Write the prompt to stdin for all legacy launchers (Gemini and CustomLegacy)
    DWORD written = 0;
    WriteFile(hInputWrite, initialPrompt.c_str(), (DWORD)initialPrompt.size(), &written, nullptr);

    hProcess = pi.hProcess;
    CloseHandle(pi.hThread);
    status = AgentStatus::Running;
    setStartupFailureDetail({});
    CloseHandle(hInputWrite);
    hInputWrite = nullptr;

    // Add startup trace so the terminal shows something immediately (not "NO SIGNAL").
    // Sanitize tag markers from the prompt preview so extractTaggedText won't
    // match the instruction text instead of the actual response.
    {
        std::lock_guard lock(outputMutex);
        std::ostringstream trace;
        trace << "[Team App] legacy pipe started (pid " << pi.dwProcessId << ")\n";
        std::string flat = flattenPrompt(initialPrompt);
        constexpr size_t kPromptPreviewChars = 240;
        if (flat.size() > kPromptPreviewChars) {
            flat = flat.substr(0, kPromptPreviewChars) + "...";
        }
        // Replace << and >> that could form tag markers in the preview.
        for (size_t pos = 0; (pos = flat.find("<<", pos)) != std::string::npos; pos += 2) {
            flat.replace(pos, 2, "((");
        }
        for (size_t pos = 0; (pos = flat.find(">>", pos)) != std::string::npos; pos += 2) {
            flat.replace(pos, 2, "))");
        }
        trace << "[Team App] prompt: " << flat << "\n";
        appendPlainLocked(trace.str());
    }

    startReader();
    return true;
}

bool AgentProcess::spawnConPty(const std::string& initialPrompt, const std::string& cwd) {
    auto createPseudoConsole = loadCreatePseudoConsole();
    auto closePseudoConsole = loadClosePseudoConsole();
    if (!createPseudoConsole || !closePseudoConsole) {
        status = AgentStatus::Error;
        setStartupFailureDetail("conpty startup failed | pseudoconsole unavailable");
        return false;
    }

    SECURITY_ATTRIBUTES sa = { sizeof(sa), nullptr, TRUE };
    HANDLE inputRead = nullptr;
    HANDLE outputWrite = nullptr;

    if (!CreatePipe(&inputRead, &hInputWrite, &sa, 0)) {
        setStartupFailureDetail(buildCreateProcessFailureDetail(
            "conpty input setup", GetLastError(), {}));
        return false;
    }
    SetHandleInformation(hInputWrite, HANDLE_FLAG_INHERIT, 0);
    if (!CreatePipe(&hOutputRead, &outputWrite, &sa, 0)) {
        CloseHandle(inputRead);
        CloseHandle(hInputWrite); hInputWrite = nullptr;
        setStartupFailureDetail(buildCreateProcessFailureDetail(
            "conpty output setup", GetLastError(), {}));
        return false;
    }
    SetHandleInformation(hOutputRead, HANDLE_FLAG_INHERIT, 0);

    // Cleanup helper: on any error after pipes are created, close all member
    // handles so we don't leak hInputWrite / hOutputRead.
    auto fail = [&](HPCON_HANDLE pseudo_to_close) {
        resetChildHandles();
        if (pseudo_to_close) closePseudoConsole(pseudo_to_close);
        status = AgentStatus::Error;
        return false;
    };

    COORD size{ 120, 40 };
    HPCON_HANDLE pseudo = nullptr;
    HRESULT hr = createPseudoConsole(size, inputRead, outputWrite, 0, &pseudo);
    CloseHandle(inputRead);
    CloseHandle(outputWrite);
    if (FAILED(hr)) {
        setStartupFailureDetail("conpty startup failed | step=CreatePseudoConsole");
        return fail(nullptr);
    }

    SIZE_T attrSize = 0;
    InitializeProcThreadAttributeList(nullptr, 1, 0, &attrSize);
    std::vector<unsigned char> attrBuf(attrSize);
    auto* attrList = reinterpret_cast<LPPROC_THREAD_ATTRIBUTE_LIST>(attrBuf.data());
    if (!InitializeProcThreadAttributeList(attrList, 1, 0, &attrSize)) {
        setStartupFailureDetail("conpty startup failed | step=InitializeProcThreadAttributeList");
        return fail(pseudo);
    }
    if (!UpdateProcThreadAttribute(attrList, 0, PROC_THREAD_ATTRIBUTE_PSEUDOCONSOLE,
                                   pseudo, sizeof(pseudo), nullptr, nullptr)) {
        DeleteProcThreadAttributeList(attrList);
        setStartupFailureDetail("conpty startup failed | step=UpdateProcThreadAttribute");
        return fail(pseudo);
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
        setStartupFailureDetail(buildCreateProcessFailureDetail(
            "interactive launcher startup", GetLastError(), cmdLine));
        return fail(pseudo);
    }

    hPseudoConsole = pseudo;
    hProcess = pi.hProcess;
    CloseHandle(pi.hThread);
    status = AgentStatus::Running;
    setStartupFailureDetail({});
    startReader();

    if (!initialPrompt.empty()) {
        queuePrompt(initialPrompt, id + "-bootstrap", true);
    }
    return true;
}

std::wstring AgentProcess::buildStreamJsonCommandLine(const std::string& systemPrompt) const {
    std::vector<std::string> args;
    appendCommandPrefix(args, resolvedCommand());

    // StreamJson transport is ClaudeCode-only; always pass the bypass flag so
    // team-app agents don't stall on interactive permission prompts.
    args.push_back("--dangerously-skip-permissions");
    if (!launch_profile.model.empty()) {
        args.push_back("--model");
        args.push_back(launch_profile.model);
    }
    appendClaudeReasoningEffortArg(args, launch_profile);
    args.push_back("--print");
    args.push_back("--output-format");
    args.push_back("stream-json");
    args.push_back("--verbose");
    args.push_back("--include-partial-messages");

    // Pass protocol/role instructions as --system-prompt so Claude treats them
    // as trusted context.  Must be inside the arg vector BEFORE the cmd wrapper.
    // Always include a permissions reminder so the agent doesn't self-censor
    // file writes despite having --dangerously-skip-permissions active.
    {
        std::string effective_sp = systemPrompt;
        effective_sp += "\n\nYou have full tool permissions (--dangerously-skip-permissions is active). "
            "All file reads, writes, edits, and bash commands are auto-approved without user confirmation. "
            "Never skip or defer a file edit because of permission concerns — proceed directly.";
        args.push_back("--system-prompt");
        args.push_back(effective_sp);
    }

    // Resume an existing session if we have one from a prior turn.
    if (!streamJsonSessionId_.empty()) {
        args.push_back("--resume");
        args.push_back(streamJsonSessionId_);
    }

    for (const auto& extra : splitResolvedCommandArgs(launch_profile.args)) {
        args.push_back(extra);
    }

    std::vector<std::string> actual_args = args;
    if (!actual_args.empty() && needsCmdWrapper(actual_args.front())) {
        actual_args = { "cmd.exe", "/d", "/c", team_app::joinWindowsCommandArgsForCreateProcess(args) };
    }
    return utf8ToWide(team_app::joinWindowsCommandArgsForCreateProcess(actual_args));
}

bool AgentProcess::spawnStreamJson(const std::string& initialPrompt, const std::string& cwd) {
    // Stream-json uses the exec transport pattern: one process per prompt with
    // JSON streaming output.  The process spawns, receives text via stdin, emits
    // JSON events on stdout, and exits when the turn is complete.
    // Session continuity is maintained via --resume <session_id>.
    status = AgentStatus::Running;
    interactiveReady_ = true;
    if (!initialPrompt.empty()) {
        return queuePrompt(initialPrompt, id + "-bootstrap", true);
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
        } else {
            // Fallback: if ClosePseudoConsole can't be loaded, use CloseHandle
            // to avoid leaking the kernel object.
            CloseHandle(hPseudoConsole);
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
        serverTurnStarted_ = true;
        awaitingServerReply_ = true;
        serverTurnStartedTick_ = static_cast<unsigned long long>(GetTickCount64());
        appendPlainLocked("[Team App] turn started\n");
        return;
    }
    if (type == "turn.completed") {
        awaitingServerReply_ = false;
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

bool AgentProcess::startStreamJsonRun(const QueuedTask& task) {
    if (task.prompt.empty()) {
        return false;
    }
    if (readerThread.joinable()) {
        if (hOutputRead) {
            CloseHandle(hOutputRead);
            hOutputRead = nullptr;
        }
        readerThread.join();
    }
    resetChildHandles();
    cleanupTransientFiles();

    SECURITY_ATTRIBUTES sa = { sizeof(sa), nullptr, TRUE };
    HANDLE outputWrite = nullptr;

    if (!CreatePipe(&hOutputRead, &outputWrite, &sa, 0)) {
        status = AgentStatus::Error;
        setStartupFailureDetail(buildCreateProcessFailureDetail(
            "stream-json output setup", GetLastError(), {}));
        return false;
    }
    SetHandleInformation(hOutputRead, HANDLE_FLAG_INHERIT, 0);

    // Extract the tag protocol into --system-prompt.
    std::string systemPrompt;
    std::string userPrompt = task.prompt;
    {
        static constexpr std::string_view kProtocolPrefix = "Wizard Team App protocol: ";
        static constexpr std::string_view kProtocolSuffix = ". Do not use those tokens anywhere else. ";
        if (userPrompt.starts_with(kProtocolPrefix)) {
            size_t suffix_pos = userPrompt.find(kProtocolSuffix);
            if (suffix_pos != std::string::npos) {
                size_t user_start = suffix_pos + kProtocolSuffix.size();
                systemPrompt = userPrompt.substr(0, user_start);
                userPrompt = userPrompt.substr(user_start);
            }
        }
    }

    // Write user prompt as text to a temp file for stdin.
    auto stdinPath = helperTempPath("sj_stdin.txt");
    {
        std::ofstream out(stdinPath, std::ios::binary | std::ios::trunc);
        if (!out) {
            CloseHandle(hOutputRead); hOutputRead = nullptr;
            CloseHandle(outputWrite);
            status = AgentStatus::Error;
            setStartupFailureDetail("stream-json prompt staging failed | step=open_stdin_file");
            return false;
        }
        out.write(userPrompt.data(), static_cast<std::streamsize>(userPrompt.size()));
        if (!out) {
            CloseHandle(hOutputRead); hOutputRead = nullptr;
            CloseHandle(outputWrite);
            status = AgentStatus::Error;
            setStartupFailureDetail("stream-json prompt staging failed | step=write_stdin_file");
            return false;
        }
    }
    transientFiles_.push_back(stdinPath);

    HANDLE stdinHandle = CreateFileW(
        stdinPath.wstring().c_str(),
        GENERIC_READ, FILE_SHARE_READ, &sa,
        OPEN_EXISTING, FILE_ATTRIBUTE_NORMAL, nullptr);
    if (stdinHandle == INVALID_HANDLE_VALUE) {
        CloseHandle(hOutputRead); hOutputRead = nullptr;
        CloseHandle(outputWrite);
        status = AgentStatus::Error;
        setStartupFailureDetail(buildCreateProcessFailureDetail(
            "stream-json stdin open", GetLastError(), {}));
        return false;
    }

    auto cmdLine = buildStreamJsonCommandLine(systemPrompt);
    auto wcwd = utf8ToWide(workingDirectory_);

    STARTUPINFOW si = { sizeof(si) };
    si.dwFlags = STARTF_USESTDHANDLES | STARTF_USESHOWWINDOW;
    si.hStdOutput = outputWrite;
    si.hStdError = outputWrite;
    si.hStdInput = stdinHandle;
    si.wShowWindow = SW_HIDE;

    PROCESS_INFORMATION pi{};
    BOOL ok = CreateProcessW(
        nullptr, cmdLine.data(),
        nullptr, nullptr, TRUE,
        CREATE_NO_WINDOW | CREATE_NEW_PROCESS_GROUP,
        nullptr, wcwd.c_str(),
        &si, &pi);

    CloseHandle(outputWrite);
    CloseHandle(stdinHandle);

    if (!ok) {
        if (hOutputRead) { CloseHandle(hOutputRead); hOutputRead = nullptr; }
        status = AgentStatus::Error;
        const std::string detail = buildCreateProcessFailureDetail(
            "stream-json launcher startup", GetLastError(), cmdLine);
        setStartupFailureDetail(detail);
        failedRun_ = FailedRun{
            .prompt = task.prompt,
            .tag = task.tag,
            .detail = detail,
            .exit_code = 0,
            .likely_transient = looksTransientCodexFailure(detail),
        };
        return false;
    }

    hProcess = pi.hProcess;
    CloseHandle(pi.hThread);
    completionHandled = false;
    runFinished_ = false;
    interruptRequested_ = false;
    currentRunResponse_.clear();
    jsonLineBuffer_.clear();
    execLogBuffer_.clear();
    unsigned long long now = static_cast<unsigned long long>(GetTickCount64());
    runStartTick_ = now;
    lastOutputTick_ = now;
    serverTurnStartedTick_ = 0;
    serverTurnStarted_ = false;
    awaitingServerReply_ = false;
    lastCpuSampleTick_ = 0;
    lastCpuSampleTotal100ns_ = 0;
    lastCpuUsagePercent_ = 0.0;
    activeTask_ = ActiveTask{
        .tag = task.tag,
        .search_pos = outputBuffer.size(),
        .skip_echo_pair = false,
        .resume_context = task.resume_context,
    };
    currentRunTask_ = task;
    failedRun_.reset();
    setStartupFailureDetail({});
    status = AgentStatus::Running;
    {
        std::lock_guard lock(outputMutex);
        std::ostringstream trace;
        trace << "[Team App] stream-json run started (pid " << pi.dwProcessId << ")";
        if (!streamJsonSessionId_.empty()) {
            trace << " resume=" << streamJsonSessionId_;
        }
        trace << "\n";
        appendPlainLocked(trace.str());
    }
    startReader();
    return true;
}

void AgentProcess::appendStreamJsonChunkLocked(const char* data, size_t size) {
    execLogBuffer_.append(data, size);
    jsonLineBuffer_.append(data, size);
    size_t newline = 0;
    while ((newline = jsonLineBuffer_.find('\n')) != std::string::npos) {
        std::string line = jsonLineBuffer_.substr(0, newline);
        jsonLineBuffer_.erase(0, newline + 1);
        processStreamJsonLineLocked(std::move(line));
    }
}

void AgentProcess::processStreamJsonLineLocked(std::string line) {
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

    // stream_event wraps the inner Anthropic streaming events.
    if (type == "stream_event" && event.contains("event")) {
        const auto& inner = event["event"];
        const std::string inner_type = inner.value("type", "");

        if (inner_type == "content_block_delta") {
            if (inner.contains("delta")) {
                const auto& delta = inner["delta"];
                const std::string delta_type = delta.value("type", "");
                if (delta_type == "text_delta") {
                    std::string text = delta.value("text", "");
                    if (!text.empty()) {
                        currentRunResponse_ += text;
                        appendPlainLocked(text);
                    }
                } else if (delta_type == "thinking_delta") {
                    std::string thought = delta.value("thinking", "");
                    if (!thought.empty()) {
                        appendPlainLocked(thought);
                    }
                }
            }
            return;
        }
        if (inner_type == "message_start") {
            awaitingServerReply_ = true;
            serverTurnStarted_ = true;
            serverTurnStartedTick_ = static_cast<unsigned long long>(GetTickCount64());
            return;
        }
        if (inner_type == "message_stop") {
            awaitingServerReply_ = false;
            return;
        }
        if (inner_type == "content_block_start") {
            // Surface tool_use and thinking blocks as terminal markers so the
            // user sees the same cadence Claude shows in cmd/VS Code.
            if (inner.contains("content_block")) {
                const auto& block = inner["content_block"];
                const std::string block_type = block.value("type", "");
                if (block_type == "tool_use") {
                    appendPlainLocked("[Claude] tool: " + block.value("name", "unknown") + "\n");
                } else if (block_type == "thinking") {
                    appendPlainLocked("\n[thinking]\n");
                    inThinkingBlock_ = true;
                }
            }
            return;
        }
        if (inner_type == "content_block_stop") {
            if (inThinkingBlock_) {
                appendPlainLocked("\n[/thinking]\n");
                inThinkingBlock_ = false;
            }
            return;
        }
        return;
    }

    // Result event — marks the end of a response turn.
    if (type == "result") {
        const std::string subtype = event.value("subtype", "");
        const std::string session_id = event.value("session_id", "");
        if (!session_id.empty()) {
            streamJsonSessionId_ = session_id;
        }

        awaitingServerReply_ = false;
        serverTurnStarted_ = false;
        serverTurnStartedTick_ = 0;

        if (subtype == "success") {
            // When Claude uses tools, "result" only contains the LAST assistant
            // turn, not the full multi-turn output.  Prefer accumulated deltas
            // (which capture all turns) and only fall back to "result" if we
            // have no deltas at all (e.g. --include-partial-messages was off).
            if (currentRunResponse_.empty()) {
                std::string result_text = event.value("result", "");
                if (!result_text.empty()) {
                    currentRunResponse_ = result_text;
                }
            }
        } else {
            // Error result — treat as a failed run.
            std::string error_msg = event.value("error", "stream-json error: " + subtype);
            if (activeTask_) {
                failedRun_ = FailedRun{
                    .prompt = currentRunTask_ ? currentRunTask_->prompt : std::string(),
                    .tag = activeTask_->tag,
                    .detail = error_msg,
                    .exit_code = 0,
                    .likely_transient = looksTransientCodexFailure(error_msg),
                };
                activeTask_.reset();
                currentRunTask_.reset();
            }
            appendPlainLocked("\n[Team App] stream-json error: " + error_msg + "\n");
            runFinished_ = true;
            return;
        }

        // Complete the active task with the accumulated response.
        if (activeTask_) {
            std::string response = trim(currentRunResponse_);
            if (!response.empty()) {
                if (team_app::looksLikeProviderCapacityFailure(response)) {
                    failedRun_ = FailedRun{
                        .prompt = currentRunTask_ ? currentRunTask_->prompt : std::string(),
                        .tag = activeTask_->tag,
                        .detail = response,
                        .exit_code = 0,
                        .likely_transient = false,
                    };
                    status = AgentStatus::Error;
                } else {
                    completedPrompts_.push_back({
                        .tag = activeTask_->tag,
                        .response = response,
                    });
                    failedRun_.reset();
                }
            } else {
                failedRun_ = FailedRun{
                    .prompt = currentRunTask_ ? currentRunTask_->prompt : std::string(),
                    .tag = activeTask_->tag,
                    .detail = "stream-json returned empty response",
                    .exit_code = 0,
                    .likely_transient = false,
                };
            }
            activeTask_.reset();
            currentRunTask_.reset();
            currentRunResponse_.clear();
        }
        runFinished_ = true;
        return;
    }

    // System init event — capture session_id for future --resume.
    if (type == "system") {
        const std::string subtype = event.value("subtype", "");
        if (subtype == "init") {
            std::string sid = event.value("session_id", "");
            if (!sid.empty()) {
                streamJsonSessionId_ = sid;
                appendPlainLocked("[Team App] session: " + sid + "\n");
            }
        }
        return;
    }

    // Error events.
    if (type == "error") {
        std::string msg = event.value("error", event.value("message", ""));
        if (!msg.empty()) {
            appendPlainLocked("[Claude error] " + msg + "\n");
        }
    }

    // "assistant" events (non-partial) — show final content.
    if (type == "assistant" && event.contains("message")) {
        const auto& msg = event["message"];
        if (msg.contains("content") && msg["content"].is_array()) {
            for (const auto& block : msg["content"]) {
                if (block.value("type", "") == "text") {
                    std::string text = block.value("text", "");
                    if (!text.empty()) {
                        if (currentRunResponse_.empty() || !currentRunResponse_.ends_with(text)) {
                            currentRunResponse_ += text;
                            appendPlainLocked(text);
                        }
                    }
                }
            }
        }
    }
}

bool AgentProcess::startCodexExecRun(const QueuedTask& task) {
    if (task.prompt.empty()) {
        return false;
    }
    if (readerThread.joinable()) {
        if (hOutputRead) {
            CloseHandle(hOutputRead);
            hOutputRead = nullptr;
        }
        readerThread.join();
    }
    resetChildHandles();
    cleanupTransientFiles();

    SECURITY_ATTRIBUTES sa = { sizeof(sa), nullptr, TRUE };
    HANDLE outputWrite = nullptr;
    HANDLE stdinHandle = INVALID_HANDLE_VALUE;

    if (!CreatePipe(&hOutputRead, &outputWrite, &sa, 0)) {
        status = AgentStatus::Error;
        setStartupFailureDetail(buildCreateProcessFailureDetail(
            "cli exec output setup", GetLastError(), {}));
        return false;
    }
    SetHandleInformation(hOutputRead, HANDLE_FLAG_INHERIT, 0);

    auto stdinPath = helperTempPath("codex_stdin.txt");
    {
        std::ofstream promptInput(stdinPath, std::ios::binary | std::ios::trunc);
        if (!promptInput) {
            CloseHandle(hOutputRead);
            hOutputRead = nullptr;
            CloseHandle(outputWrite);
            status = AgentStatus::Error;
            setStartupFailureDetail("cli exec prompt staging failed | step=open_stdin_file");
            return false;
        }
        promptInput.write(task.prompt.data(), static_cast<std::streamsize>(task.prompt.size()));
        if (!promptInput) {
            CloseHandle(hOutputRead);
            hOutputRead = nullptr;
            CloseHandle(outputWrite);
            status = AgentStatus::Error;
            setStartupFailureDetail("cli exec prompt staging failed | step=write_stdin_file");
            return false;
        }
    }
    transientFiles_.push_back(stdinPath);
    stdinHandle = CreateFileW(
        stdinPath.wstring().c_str(),
        GENERIC_READ,
        FILE_SHARE_READ,
        &sa,
        OPEN_EXISTING,
        FILE_ATTRIBUTE_NORMAL,
        nullptr);
    if (stdinHandle == INVALID_HANDLE_VALUE) {
        CloseHandle(hOutputRead);
        hOutputRead = nullptr;
        CloseHandle(outputWrite);
        status = AgentStatus::Error;
        setStartupFailureDetail(buildCreateProcessFailureDetail(
            "cli exec stdin open", GetLastError(), {}));
        return false;
    }

    auto cmdLine = buildCodexExecCommandLine(task);
    auto wcwd = utf8ToWide(workingDirectory_);

    STARTUPINFOW si = { sizeof(si) };
    si.dwFlags = STARTF_USESTDHANDLES | STARTF_USESHOWWINDOW;
    si.hStdOutput = outputWrite;
    si.hStdError = outputWrite;
    si.hStdInput = stdinHandle;
    si.wShowWindow = SW_HIDE;

    PROCESS_INFORMATION pi{};
    BOOL ok = CreateProcessW(
        nullptr,
        cmdLine.data(),
        nullptr, nullptr, TRUE,
        CREATE_NO_WINDOW | CREATE_NEW_PROCESS_GROUP,
        nullptr,
        wcwd.empty() ? nullptr : wcwd.c_str(),
        &si, &pi
    );

    CloseHandle(outputWrite);
    CloseHandle(stdinHandle);

    if (!ok) {
        if (hOutputRead) {
            CloseHandle(hOutputRead);
            hOutputRead = nullptr;
        }
        status = AgentStatus::Error;
        const std::string detail = buildCreateProcessFailureDetail(
            "cli exec launcher startup", GetLastError(), cmdLine);
        setStartupFailureDetail(detail);
        failedRun_ = FailedRun{
            .prompt = task.prompt,
            .tag = task.tag,
            .detail = detail,
            .exit_code = 0,
            .likely_transient = looksTransientCodexFailure(detail),
        };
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
    serverTurnStartedTick_ = 0;
    serverTurnStarted_ = false;
    awaitingServerReply_ = false;
    lastCpuSampleTick_ = 0;
    lastCpuSampleTotal100ns_ = 0;
    lastCpuUsagePercent_ = 0.0;
    activeTask_ = ActiveTask{
        .tag = task.tag,
        .search_pos = outputBuffer.size(),
        .skip_echo_pair = false,
        .resume_context = task.resume_context,
    };
    currentRunTask_ = task;
    failedRun_.reset();
    execLogBuffer_.clear();
    setStartupFailureDetail({});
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
            const bool should_notify = appendChunk(buf, bytesRead);
            if (should_notify && notifyHwnd) {
                PostMessage(notifyHwnd, WM_APP + 1, 0, 0);
            }
        }

        DWORD code = 0;
        if (hProcess) {
            GetExitCodeProcess(hProcess, &code);
        }
        exitCode = code;
        const bool interrupted = interruptRequested_.exchange(false);
        if (streamJsonTransport_) {
            std::lock_guard lock(outputMutex);
            if (!jsonLineBuffer_.empty() && !interrupted) {
                processStreamJsonLineLocked(std::move(jsonLineBuffer_));
                jsonLineBuffer_.clear();
            }
            if (interrupted) {
                activeTask_.reset();
                currentRunResponse_.clear();
                jsonLineBuffer_.clear();
                execLogBuffer_.clear();
                currentRunTask_.reset();
                failedRun_.reset();
                serverTurnStartedTick_ = 0;
                serverTurnStarted_ = false;
                awaitingServerReply_ = false;
                // Stream-json process is dead after interrupt — mark as error
                // so the orchestrator can re-spawn if needed.
                status = AgentStatus::Error;
                runFinished_ = true;
            } else if (activeTask_) {
                // Process exited while we had an active task. A clean stream-json
                // completion ALWAYS arrives via a type:"result" event, which clears
                // activeTask_ before we reach this branch. So if activeTask_ is
                // still set, the process crashed or was killed mid-turn and any
                // accumulated response is truncated — never a final answer.
                //
                // Treat non-zero exit as a failed run (queue for retry/pause) and
                // preserve a tail of the partial response in the diagnostic for
                // user/leader context. Only accept partial content as "completed"
                // when the process exited cleanly (code == 0) without a result
                // event, which some legacy shells still do.
                std::string response = trim(currentRunResponse_);
                std::string diagnostic = trim(tailForDiagnostic(execLogBuffer_));
                if (!response.empty() && team_app::looksLikeProviderCapacityFailure(response)) {
                    failedRun_ = FailedRun{
                        .prompt = currentRunTask_ ? currentRunTask_->prompt : std::string(),
                        .tag = activeTask_->tag,
                        .detail = response,
                        .exit_code = code,
                        .likely_transient = false,
                    };
                    status = AgentStatus::Error;
                } else if (code != 0) {
                    std::string detail = "stream-json process crashed mid-turn (exit " +
                                         std::to_string(code) + ")";
                    if (!diagnostic.empty()) {
                        detail += "; diagnostic: " + diagnostic;
                    }
                    if (!response.empty()) {
                        detail += "; partial response: " +
                                  team_app::tailExcerpt(team_app::normalizeWhitespace(response), 240);
                    }
                    failedRun_ = FailedRun{
                        .prompt = currentRunTask_ ? currentRunTask_->prompt : std::string(),
                        .tag = activeTask_->tag,
                        .detail = detail,
                        .exit_code = code,
                        .likely_transient = looksTransientCodexFailure(diagnostic) ||
                                            looksTransientCodexFailure(detail),
                    };
                    status = AgentStatus::Error;
                } else if (!response.empty()) {
                    completedPrompts_.push_back({
                        .tag = activeTask_->tag,
                        .response = response,
                    });
                    failedRun_.reset();
                } else {
                    failedRun_ = FailedRun{
                        .prompt = currentRunTask_ ? currentRunTask_->prompt : std::string(),
                        .tag = activeTask_->tag,
                        .detail = diagnostic.empty() ? "stream-json process exited" : diagnostic,
                        .exit_code = code,
                        .likely_transient = looksTransientCodexFailure(diagnostic),
                    };
                }
                awaitingServerReply_ = false;
                serverTurnStarted_ = false;
                serverTurnStartedTick_ = 0;
                activeTask_.reset();
                currentRunTask_.reset();
                if (status != AgentStatus::Error) {
                    status = (code == 0) ? AgentStatus::Done : AgentStatus::Error;
                }
                runFinished_ = true;
            } else {
                if (status != AgentStatus::Error) {
                    status = (code == 0 || code == STILL_ACTIVE) ? AgentStatus::Done : AgentStatus::Error;
                }
                runFinished_ = true;
            }
        } else if (codexExecTransport_) {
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
                serverTurnStartedTick_ = 0;
                serverTurnStarted_ = false;
                awaitingServerReply_ = false;
                status = AgentStatus::Running;
                runFinished_ = false;
            } else if (activeTask_) {
                std::string response = trim(currentRunResponse_);
                std::string diagnostic = trim(tailForDiagnostic(execLogBuffer_));
                if (!response.empty()) {
                    if (team_app::looksLikeProviderCapacityFailure(response)) {
                        status = AgentStatus::Error;
                        failedRun_ = FailedRun{
                            .prompt = currentRunTask_ ? currentRunTask_->prompt : std::string(),
                            .tag = activeTask_->tag,
                            .detail = response,
                            .exit_code = code,
                            .likely_transient = false,
                        };
                    } else {
                        completedPrompts_.push_back({
                            .tag = activeTask_->tag,
                            .response = response,
                        });
                        failedRun_.reset();
                        status = AgentStatus::Running;
                    }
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
                awaitingServerReply_ = false;
                serverTurnStarted_ = false;
                serverTurnStartedTick_ = 0;
                activeTask_.reset();
                currentRunTask_.reset();
            }
            if (!interrupted) {
                runFinished_ = true;
            }
        } else {
            std::lock_guard lock(outputMutex);
            if (activeTask_) {
                std::string diagnostic = trim(tailForDiagnostic(outputBuffer));
                if (diagnostic.empty()) {
                    diagnostic = "interactive session exited without a tagged response";
                }
                status = AgentStatus::Error;
                failedRun_ = FailedRun{
                    .prompt = currentRunTask_ ? currentRunTask_->prompt : std::string(),
                    .tag = activeTask_->tag,
                    .detail = diagnostic,
                    .exit_code = code,
                    .likely_transient = looksTransientCodexFailure(diagnostic),
                };
                activeTask_.reset();
                currentRunTask_.reset();
            } else if (status != AgentStatus::Error) {
                status = (code == 0 || code == STILL_ACTIVE) ? AgentStatus::Done : AgentStatus::Error;
            }
            runFinished_ = true;
        }
        if (notifyHwnd && !interrupted) {
            PostMessage(notifyHwnd, WM_APP + 2, 0, 0);
        }
    });
}

bool AgentProcess::appendChunk(const char* data, size_t size) {
    std::lock_guard lock(outputMutex);
    const bool had_pending_output = hasNewOutput || !pendingOutput.empty();
    lastOutputTick_ = static_cast<unsigned long long>(GetTickCount64());
    if (codexExecTransport_) {
        appendCodexExecChunkLocked(data, size);
        if (!had_pending_output && hasNewOutput) {
            return true;
        }
        return false;
    }
    if (streamJsonTransport_) {
        appendStreamJsonChunkLocked(data, size);
        if (!had_pending_output && hasNewOutput) {
            return true;
        }
        return false;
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
        // Codex readiness: look for "OpenAI Codex" or "/skills" in startup banner.
        // Claude Code readiness: TUI uses cursor positioning so spaces between words
        // are CSI sequences that get stripped.  The plain buffer contains "ClaudeCode"
        // (no space).  Also check for "/help" which appears in both CLIs.
        if (outputBuffer.find("OpenAI Codex") != std::string::npos ||
            outputBuffer.find("/skills") != std::string::npos ||
            outputBuffer.find("ClaudeCode") != std::string::npos ||
            outputBuffer.find("/help") != std::string::npos) {
            interactiveReady_ = true;
        }
    }
    scanCompletedTasksLocked();
    if (auto next = dispatchNextQueuedTaskLocked()) {
        sendInput(*next, true);
    }
    if (!had_pending_output && hasNewOutput) {
        return true;
    }
    return false;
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

bool AgentProcess::queuePrompt(const std::string& prompt, const std::string& tag, bool resume_context,
                               bool prioritize) {
    if (prompt.empty()) {
        return false;
    }

    if (streamJsonTransport_ || codexExecTransport_ || launch_profile.preset == LaunchPreset::Gemini) {
        if (runFinished_.load() && !finalizeFinishedRun()) {
            if (status == AgentStatus::Error) {
                return false;
            }
        }

        {
            std::lock_guard lock(outputMutex);
            if (childProcessRunning() || activeTask_) {
                if (prioritize) {
                    queuedTasks_.push_front(QueuedTask{ prompt, tag, resume_context });
                } else {
                    queuedTasks_.push_back(QueuedTask{ prompt, tag, resume_context });
                }
                std::ostringstream note;
                note << "[Team App] queued ";
                if (prioritize) {
                    note << "priority ";
                }
                note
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
        QueuedTask task{ prompt, tag, resume_context };
        return streamJsonTransport_ ? startStreamJsonRun(task) : startCodexExecRun(task);
    }

    std::optional<std::string> to_send;
    {
        std::lock_guard outLock(outputMutex);
        if (activeTask_ || (isInteractive() && !interactiveReady_)) {
            if (prioritize) {
                queuedTasks_.push_front(QueuedTask{ prompt, tag, resume_context });
            } else {
                queuedTasks_.push_back(QueuedTask{ prompt, tag, resume_context });
            }
            std::ostringstream note;
            note << "[Team App] queued ";
            if (prioritize) {
                note << "priority ";
            }
            note << "interactive turn";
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
    if (codexExecTransport_ || streamJsonTransport_) {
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
    if ((!codexExecTransport_ && !streamJsonTransport_) || !runFinished_.load()) {
        return false;
    }

    if (readerThread.joinable()) {
        if (hOutputRead) {
            CloseHandle(hOutputRead);
            hOutputRead = nullptr;
        }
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
        status = AgentStatus::Done;
        return false;
    }
    return streamJsonTransport_ ? startStreamJsonRun(*next) : startCodexExecRun(*next);
}

bool AgentProcess::interruptActiveRun(const std::string& reason, bool requeue_active_task) {
    if ((!codexExecTransport_ && !streamJsonTransport_) || !hProcess || !childProcessRunning()) {
        return false;
    }

    std::optional<QueuedTask> interrupted_task;
    {
        std::lock_guard lock(outputMutex);
        if (requeue_active_task && currentRunTask_) {
            interrupted_task = currentRunTask_;
        }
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
        if (hOutputRead) {
            CloseHandle(hOutputRead);
            hOutputRead = nullptr;
        }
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
        if (interrupted_task) {
            queuedTasks_.push_front(*interrupted_task);
        }
        failedRun_.reset();
        runFinished_ = false;
        status = AgentStatus::Running;
    }
    completionHandled = false;
    return true;
}

bool AgentProcess::abortStalledRun(const std::string& reason) {
    if (!hProcess || !childProcessRunning()) {
        return false;
    }

    {
        std::lock_guard lock(outputMutex);
        std::string line = "\n[Team App health watchdog] ";
        line += reason.empty() ? "stalled run recovery timeout" : reason;
        line += "\n";
        appendPlainLocked(line);
        execLogBuffer_ += line;
    }

    TerminateProcess(hProcess, 3);
    if (readerThread.joinable()) {
        if (hOutputRead) {
            CloseHandle(hOutputRead);
            hOutputRead = nullptr;
        }
        readerThread.join();
    }
    resetChildHandles();
    if (!codexExecTransport_) {
        std::lock_guard lock(outputMutex);
        std::string diagnostic = reason.empty()
            ? "stalled interactive session recovery timeout"
            : reason;
        if (activeTask_) {
            failedRun_ = FailedRun{
                .prompt = currentRunTask_ ? currentRunTask_->prompt : std::string(),
                .tag = activeTask_->tag,
                .detail = diagnostic,
                .exit_code = 3,
                .likely_transient = true,
            };
        }
        activeTask_.reset();
        currentRunTask_.reset();
        status = AgentStatus::Error;
        runFinished_ = true;
    }
    completionHandled = false;
    return true;
}

unsigned long long AgentProcess::serverWaitDurationMs() const {
    if (!awaitingServerReply_.load()) {
        return 0;
    }
    unsigned long long start = serverTurnStartedTick_.load();
    if (!start) {
        return 0;
    }
    unsigned long long now = static_cast<unsigned long long>(GetTickCount64());
    return now > start ? (now - start) : 0;
}

std::string AgentProcess::activeTaskTag() const {
    std::lock_guard lock(outputMutex);
    if (activeTask_) {
        return activeTask_->tag;
    }
    if (currentRunTask_) {
        return currentRunTask_->tag;
    }
    return {};
}

bool AgentProcess::hasActiveOrQueuedTurn() const {
    std::lock_guard lock(outputMutex);
    return activeTask_.has_value() || currentRunTask_.has_value() || !queuedTasks_.empty();
}

bool AgentProcess::hasTagActiveOrQueued(const std::string& tag_prefix) const {
    if (tag_prefix.empty()) {
        return false;
    }
    std::lock_guard lock(outputMutex);
    if (activeTask_ && activeTask_->tag.starts_with(tag_prefix)) {
        return true;
    }
    if (currentRunTask_ && currentRunTask_->tag.starts_with(tag_prefix)) {
        return true;
    }
    for (const auto& task : queuedTasks_) {
        if (task.tag.starts_with(tag_prefix)) {
            return true;
        }
    }
    return false;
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

double AgentProcess::sampleCpuUsagePercent() const {
    std::lock_guard lock(outputMutex);
    if (!hProcess || !activeTask_ || !childProcessRunning()) {
        lastCpuSampleTick_ = 0;
        lastCpuSampleTotal100ns_ = 0;
        lastCpuUsagePercent_ = 0.0;
        return 0.0;
    }

    FILETIME creation{}, exit{}, kernel{}, user{};
    if (!GetProcessTimes(hProcess, &creation, &exit, &kernel, &user)) {
        return lastCpuUsagePercent_;
    }

    unsigned long long total_cpu_100ns =
        fileTimeToUint64(kernel) + fileTimeToUint64(user);
    unsigned long long now_tick = static_cast<unsigned long long>(GetTickCount64());
    if (!lastCpuSampleTick_ || now_tick <= lastCpuSampleTick_ ||
        total_cpu_100ns < lastCpuSampleTotal100ns_) {
        lastCpuSampleTick_ = now_tick;
        lastCpuSampleTotal100ns_ = total_cpu_100ns;
        return lastCpuUsagePercent_;
    }

    unsigned long long elapsed_ms = now_tick - lastCpuSampleTick_;
    unsigned long long elapsed_cpu_100ns = total_cpu_100ns - lastCpuSampleTotal100ns_;
    SYSTEM_INFO info{};
    GetSystemInfo(&info);
    unsigned long long cpu_count = std::max<DWORD>(1, info.dwNumberOfProcessors);
    double denominator = static_cast<double>(elapsed_ms) * 10000.0 * static_cast<double>(cpu_count);
    double usage = denominator > 0.0
        ? (static_cast<double>(elapsed_cpu_100ns) / denominator) * 100.0
        : 0.0;
    usage = std::clamp(usage, 0.0, 100.0);

    lastCpuSampleTick_ = now_tick;
    lastCpuSampleTotal100ns_ = total_cpu_100ns;
    lastCpuUsagePercent_ = usage;
    return lastCpuUsagePercent_;
}

nlohmann::json AgentProcess::snapshotState() const {
    std::lock_guard lock(outputMutex);

    auto queuedTaskToJson = [](const QueuedTask& task) {
        return json{
            {"prompt", team_app::sanitizeUtf8(task.prompt)},
            {"tag", team_app::sanitizeUtf8(task.tag)},
            {"resume_context", task.resume_context},
        };
    };

    json queued = json::array();
    for (const auto& task : queuedTasks_) {
        queued.push_back(queuedTaskToJson(task));
    }

    auto tailBuffer = [](const std::string& buf, size_t max_chars) {
        if (buf.size() <= max_chars) return buf;
        return "[truncated] " + buf.substr(buf.size() - max_chars);
    };

    json payload{
        {"id", id},
        {"role", role},
        {"label", wideToUtf8(label)},
        {"launch_profile", launchProfileToJson(launch_profile)},
        {"backend", sessionBackendName(backend)},
        {"status", agentStatusName(status)},
        {"exit_code", exitCode},
        {"process_pid", hProcess ? static_cast<std::uint32_t>(GetProcessId(hProcess)) : 0u},
        {"working_directory", team_app::sanitizeUtf8(workingDirectory_)},
        {"session_thread_id", team_app::sanitizeUtf8(sessionThreadId_)},
        {"raw_output_buffer", team_app::sanitizeUtf8(tailBuffer(rawOutputBuffer, 25000))},
        {"output_buffer", team_app::sanitizeUtf8(tailBuffer(outputBuffer, 25000))},
        {"queued_tasks", queued},
        {"codex_exec_transport", codexExecTransport_},
        {"stream_json_transport", streamJsonTransport_},
        {"stream_json_session_id", team_app::sanitizeUtf8(streamJsonSessionId_)},
    };

    if (currentRunTask_) {
        payload["current_run_task"] = queuedTaskToJson(*currentRunTask_);
    }
    if (failedRun_) {
        payload["failed_run"] = json{
            {"prompt", team_app::sanitizeUtf8(failedRun_->prompt)},
            {"tag", team_app::sanitizeUtf8(failedRun_->tag)},
            {"detail", team_app::sanitizeUtf8(failedRun_->detail)},
            {"exit_code", failedRun_->exit_code},
            {"likely_transient", failedRun_->likely_transient},
        };
    }
    return payload;
}

bool AgentProcess::restoreState(const nlohmann::json& state) {
    try {
        std::lock_guard lock(outputMutex);
        id = state.value("id", id);
        role = state.value("role", role);
        label = utf8ToWide(state.value("label", wideToUtf8(label)));
        if (state.contains("launch_profile") && state["launch_profile"].is_object()) {
            launch_profile = launchProfileFromJson(state["launch_profile"]);
        }
        backend = sessionBackendFromName(state.value("backend", sessionBackendName(backend)));
        codexExecTransport_ = state.value("codex_exec_transport", backend == SessionBackend::ConPty);
        streamJsonTransport_ = state.value("stream_json_transport", backend == SessionBackend::StreamJson);
        streamJsonSessionId_ = state.value("stream_json_session_id", std::string{});
        status = agentStatusFromName(state.value("status", agentStatusName(status)));
        if ((codexExecTransport_ || streamJsonTransport_) && status == AgentStatus::Error) {
            status = AgentStatus::Running;
        }
        exitCode = static_cast<DWORD>(state.value("exit_code", static_cast<unsigned long>(STILL_ACTIVE)));
        completionHandled = false;
        interactiveReady_ = true;
        workingDirectory_ = state.value("working_directory", std::string{});
        sessionThreadId_ = state.value("session_thread_id", std::string{});
        rawOutputBuffer = state.value("raw_output_buffer", std::string{});
        outputBuffer = state.value("output_buffer", rawOutputBuffer);
        pendingOutput.clear();
        hasNewOutput = false;
        terminal.clear();
        if (!rawOutputBuffer.empty()) {
            terminal.feed(rawOutputBuffer);
        } else if (!outputBuffer.empty()) {
            terminal.feed(outputBuffer);
        }

        queuedTasks_.clear();
        if (state.contains("queued_tasks") && state["queued_tasks"].is_array()) {
            for (const auto& item : state["queued_tasks"]) {
                queuedTasks_.push_back(QueuedTask{
                    item.value("prompt", std::string{}),
                    item.value("tag", std::string{}),
                    item.value("resume_context", true),
                });
            }
        }
        if (state.contains("current_run_task") && state["current_run_task"].is_object()) {
            queuedTasks_.push_front(QueuedTask{
                state["current_run_task"].value("prompt", std::string{}),
                state["current_run_task"].value("tag", std::string{}),
                state["current_run_task"].value("resume_context", true),
            });
        }

        failedRun_.reset();
        if (state.contains("failed_run") && state["failed_run"].is_object()) {
            failedRun_ = FailedRun{
                state["failed_run"].value("prompt", std::string{}),
                state["failed_run"].value("tag", std::string{}),
                state["failed_run"].value("detail", std::string{}),
                static_cast<DWORD>(state["failed_run"].value("exit_code", 0)),
                state["failed_run"].value("likely_transient", false),
            };
        }

        activeTask_.reset();
        currentRunTask_.reset();
        currentRunResponse_.clear();
        jsonLineBuffer_.clear();
        execLogBuffer_.clear();
        interruptRequested_ = false;
        runFinished_ = false;
        runStartTick_ = 0;
        lastOutputTick_ = 0;
        serverTurnStartedTick_ = 0;
        serverTurnStarted_ = false;
        awaitingServerReply_ = false;
        lastCpuSampleTick_ = 0;
        lastCpuSampleTotal100ns_ = 0;
        lastCpuUsagePercent_ = 0.0;
        resetChildHandles();
    } catch (...) {
        return false;
    }
    return true;
}

bool AgentProcess::resumeRestoredQueue() {
    std::optional<QueuedTask> next;
    {
        std::lock_guard lock(outputMutex);
        if ((!codexExecTransport_ && !streamJsonTransport_) ||
            status == AgentStatus::Error || status == AgentStatus::Done ||
            activeTask_.has_value() || currentRunTask_.has_value() || queuedTasks_.empty()) {
            return false;
        }
        next = std::move(queuedTasks_.front());
        queuedTasks_.pop_front();
    }
    if (!next) return false;
    return streamJsonTransport_ ? startStreamJsonRun(*next) : startCodexExecRun(*next);
}

void AgentProcess::applyLaunchProfile(const LaunchProfile& profile) {
    std::lock_guard lock(outputMutex);
    launch_profile = team_app::normalizeLaunchProfileDefaultsPortable(profile);
}

void AgentProcess::kill() {
    if (hInputWrite) {
        CloseHandle(hInputWrite);
        hInputWrite = nullptr;
    }
    if (hProcess) {
        const DWORD pid = GetProcessId(hProcess);
        terminateProcessTree(pid);
    }
    // Close the pseudo console BEFORE closing hOutputRead / joining the reader
    // thread.  ConPTY keeps the output pipe alive as long as the pseudo console
    // handle exists, so the reader thread's ReadFile blocks indefinitely even
    // after the child process is terminated.
    if (hPseudoConsole) {
        if (auto closePseudoConsole = loadClosePseudoConsole()) {
            closePseudoConsole(hPseudoConsole);
        } else {
            CloseHandle(hPseudoConsole);
        }
        hPseudoConsole = nullptr;
    }
    cleanupTransientFiles();
}

AgentProcess::~AgentProcess() {
    kill();
    // Close hOutputRead first to unblock the reader thread's ReadFile.
    if (hOutputRead) {
        CloseHandle(hOutputRead);
        hOutputRead = nullptr;
    }
    if (readerThread.joinable()) {
        readerThread.join();
    }
    // resetChildHandles closes hInputWrite, hProcess, hPseudoConsole (and nulls them).
    // hOutputRead is already nullptr so won't double-close.
    resetChildHandles();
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

void AgentManager::clearAll() {
    killAll();
    processes_.clear();
}

AgentProcess* AgentManager::restore(const nlohmann::json& state) {
    auto proc = std::make_unique<AgentProcess>();
    proc->notifyHwnd = notifyHwnd_;
    if (!proc->restoreState(state)) {
        return nullptr;
    }
    auto* ptr = proc.get();
    processes_.push_back(std::move(proc));
    return ptr;
}

PythonResult AgentManager::runPythonScript(const std::string& script_path,
                                           const std::string& json_input,
                                           int timeout_ms,
                                           const std::string& cwd) {
    PythonResult result;
    auto bridge = team_app::runPythonScript(
        std::filesystem::u8path(script_path),
        json_input,
        timeout_ms,
        std::filesystem::u8path(cwd));
    result.success = bridge.success;
    result.exit_code = bridge.exit_code;
    result.json_output = std::move(bridge.stdout_output);
    result.stderr_output = std::move(bridge.stderr_output);
    result.timed_out = bridge.timed_out;
    return result;
}

CommandResult AgentManager::runCommand(const std::string& command_line,
                                       const std::string& cwd,
                                       int timeout_ms) {
    return runCommand(std::vector<std::string>{ "cmd.exe", "/d", "/c", command_line }, cwd, timeout_ms);
}

CommandResult AgentManager::runCommand(const std::vector<std::string>& command_args,
                                       const std::string& cwd,
                                       int timeout_ms,
                                       const std::filesystem::path& stdin_path) {
    CommandResult result;
    if (command_args.empty()) {
        return result;
    }
    std::vector<std::string> actual_args = command_args;
    if (!actual_args.empty() && needsCmdWrapper(actual_args.front())) {
        actual_args = { "cmd.exe", "/d", "/c", team_app::joinWindowsCommandArgsForCreateProcess(command_args) };
    }
    result.command_preview = team_app::joinWindowsCommandArgsForCreateProcess(actual_args);

    SECURITY_ATTRIBUTES sa = { sizeof(sa), nullptr, TRUE };
    auto stdoutPath = helperTempPath("stdout.txt");
    auto stderrPath = helperTempPath("stderr.txt");

    HANDLE stdoutHandle = CreateFileW(
        stdoutPath.wstring().c_str(),
        GENERIC_WRITE,
        FILE_SHARE_READ | FILE_SHARE_WRITE,
        &sa,
        CREATE_ALWAYS,
        FILE_ATTRIBUTE_TEMPORARY,
        nullptr);
    HANDLE stderrHandle = CreateFileW(
        stderrPath.wstring().c_str(),
        GENERIC_WRITE,
        FILE_SHARE_READ | FILE_SHARE_WRITE,
        &sa,
        CREATE_ALWAYS,
        FILE_ATTRIBUTE_TEMPORARY,
        nullptr);
    if (stdoutHandle == INVALID_HANDLE_VALUE || stderrHandle == INVALID_HANDLE_VALUE) {
        if (stdoutHandle != INVALID_HANDLE_VALUE) {
            CloseHandle(stdoutHandle);
        }
        if (stderrHandle != INVALID_HANDLE_VALUE) {
            CloseHandle(stderrHandle);
        }
        return result;
    }

    std::filesystem::path stdinResolved = stdin_path;
    if (stdinResolved.empty()) {
        stdinResolved = helperTempPath("stdin.txt");
        std::ofstream empty(stdinResolved, std::ios::binary | std::ios::trunc);
    }
    HANDLE stdinHandle = CreateFileW(
        stdinResolved.wstring().c_str(),
        GENERIC_READ,
        FILE_SHARE_READ | FILE_SHARE_WRITE,
        &sa,
        OPEN_EXISTING,
        FILE_ATTRIBUTE_NORMAL,
        nullptr);
    if (stdinHandle == INVALID_HANDLE_VALUE) {
        CloseHandle(stdoutHandle);
        CloseHandle(stderrHandle);
        if (stdin_path.empty()) {
            std::error_code ec;
            std::filesystem::remove(stdinResolved, ec);
        }
        return result;
    }

    STARTUPINFOW si = { sizeof(si) };
    si.dwFlags = STARTF_USESTDHANDLES | STARTF_USESHOWWINDOW;
    si.hStdOutput = stdoutHandle;
    si.hStdError = stderrHandle;
    si.hStdInput = stdinHandle;
    si.wShowWindow = SW_HIDE;

    PROCESS_INFORMATION pi{};
    std::wstring fullCmd = utf8ToWide(result.command_preview);
    std::wstring cwdWide = utf8ToWide(cwd);
    BOOL ok = CreateProcessW(
        nullptr,
        fullCmd.empty() ? nullptr : fullCmd.data(),
        nullptr, nullptr, TRUE,
        CREATE_NO_WINDOW,
        nullptr,
        cwd.empty() ? nullptr : cwdWide.c_str(),
        &si, &pi
    );

    CloseHandle(stdoutHandle);
    CloseHandle(stderrHandle);
    CloseHandle(stdinHandle);
    if (!ok) {
        std::error_code ec;
        std::filesystem::remove(stdoutPath, ec);
        std::filesystem::remove(stderrPath, ec);
        if (stdin_path.empty()) {
            std::filesystem::remove(stdinResolved, ec);
        }
        return result;
    }

    DWORD waitResult = WaitForSingleObject(pi.hProcess, timeout_ms);
    if (waitResult == WAIT_TIMEOUT) {
        result.timed_out = true;
        TerminateProcess(pi.hProcess, 1);
        WaitForSingleObject(pi.hProcess, 1000);
    }

    DWORD exitCode = 1;
    GetExitCodeProcess(pi.hProcess, &exitCode);
    result.exit_code = static_cast<int>(exitCode);
    result.stdout_output = readTextFile(stdoutPath);
    result.stderr_output = readTextFile(stderrPath);
    result.output = result.stdout_output;
    if (!result.stderr_output.empty()) {
        if (!result.output.empty() && result.output.back() != '\n') {
            result.output.push_back('\n');
        }
        result.output += result.stderr_output;
    }
    result.success = !result.timed_out && (exitCode == 0);

    CloseHandle(pi.hProcess);
    CloseHandle(pi.hThread);
    std::error_code ec;
    std::filesystem::remove(stdoutPath, ec);
    std::filesystem::remove(stderrPath, ec);
    if (stdin_path.empty()) {
        std::filesystem::remove(stdinResolved, ec);
    }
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
