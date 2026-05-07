#include "platform_utils.h"

#include <algorithm>
#include <array>
#include <chrono>
#include <codecvt>
#include <cctype>
#include <cstdlib>
#include <ctime>
#include <locale>
#include <system_error>

#ifdef _WIN32
#include <windows.h>
#else
#include <cerrno>
#include <climits>
#include <csignal>
#include <sys/stat.h>
#include <unistd.h>
#ifdef __APPLE__
#include <mach-o/dyld.h>
#endif
#endif

namespace team_app {

namespace {

std::filesystem::path localAppDataRootPortable() {
    if (const char* env = std::getenv("LOCALAPPDATA")) {
        if (*env) {
            return std::filesystem::u8path(env);
        }
    }
#ifdef __APPLE__
    if (std::filesystem::path home = homeDirectoryPortable(); !home.empty()) {
        return home / "Library" / "Application Support";
    }
#endif
    if (std::filesystem::path home = homeDirectoryPortable(); !home.empty()) {
        return home / ".local" / "share";
    }
    std::error_code ec;
    return std::filesystem::temp_directory_path(ec);
}

bool executableExistsPortable(const std::filesystem::path& path) {
    if (path.empty()) {
        return false;
    }
    std::error_code ec;
    if (!std::filesystem::exists(path, ec) || ec || std::filesystem::is_directory(path, ec)) {
        return false;
    }
#ifdef _WIN32
    return true;
#else
    return ::access(path.c_str(), X_OK) == 0;
#endif
}

std::filesystem::path stripWindowsLongPathPrefix(std::filesystem::path path) {
#ifdef _WIN32
    std::wstring value = path.native();
    constexpr std::wstring_view kLongPathPrefix = L"\\\\?\\";
    constexpr std::wstring_view kUncLongPathPrefix = L"\\\\?\\UNC\\";
    if (value.rfind(kUncLongPathPrefix, 0) == 0) {
        return std::filesystem::path(L"\\\\" + value.substr(kUncLongPathPrefix.size()));
    }
    if (value.rfind(kLongPathPrefix, 0) == 0) {
        return std::filesystem::path(value.substr(kLongPathPrefix.size()));
    }
#endif
    return path;
}

std::vector<std::filesystem::path> pathSearchRootsPortable() {
    std::vector<std::filesystem::path> roots;
    if (const char* raw_path = std::getenv("PATH")) {
#ifdef _WIN32
        constexpr char kSep = ';';
#else
        constexpr char kSep = ':';
#endif
        std::string current;
        for (char ch : std::string(raw_path)) {
            if (ch == kSep) {
                if (!current.empty()) {
                    roots.push_back(std::filesystem::u8path(current));
                }
                current.clear();
                continue;
            }
            current.push_back(ch);
        }
        if (!current.empty()) {
            roots.push_back(std::filesystem::u8path(current));
        }
    }
    return roots;
}

std::filesystem::path normalizePathPortable(const std::filesystem::path& path) {
    if (path.empty()) {
        return {};
    }
    const std::filesystem::path de_prefixed = stripWindowsLongPathPrefix(path);
    std::error_code ec;
    std::filesystem::path normalized = std::filesystem::weakly_canonical(de_prefixed, ec);
    if (ec) {
        ec.clear();
        normalized = std::filesystem::absolute(de_prefixed, ec);
        if (ec) {
            ec.clear();
            normalized = de_prefixed.lexically_normal();
        }
    }
    return normalized;
}

} // namespace

std::string wideToUtf8Portable(const std::wstring& text) {
    if (text.empty()) {
        return {};
    }
#ifdef _WIN32
    const int len =
        WideCharToMultiByte(CP_UTF8, 0, text.c_str(), -1, nullptr, 0, nullptr, nullptr);
    if (len <= 0) {
        return {};
    }
    std::string buffer(static_cast<std::size_t>(len), '\0');
    WideCharToMultiByte(CP_UTF8, 0, text.c_str(), -1, buffer.data(), len, nullptr, nullptr);
    buffer.resize(static_cast<std::size_t>(std::max(len - 1, 0)));
    return buffer;
#else
    try {
        std::wstring_convert<std::codecvt_utf8<wchar_t>> converter;
        return converter.to_bytes(text);
    } catch (...) {
        std::string fallback;
        fallback.reserve(text.size());
        for (wchar_t ch : text) {
            fallback.push_back(ch >= 0 && ch < 128 ? static_cast<char>(ch) : '?');
        }
        return fallback;
    }
#endif
}

std::wstring utf8ToWidePortable(const std::string& text) {
    if (text.empty()) {
        return {};
    }
#ifdef _WIN32
    const int len = MultiByteToWideChar(CP_UTF8, 0, text.c_str(), -1, nullptr, 0);
    if (len <= 0) {
        return {};
    }
    std::wstring buffer(static_cast<std::size_t>(len), L'\0');
    MultiByteToWideChar(CP_UTF8, 0, text.c_str(), -1, buffer.data(), len);
    buffer.resize(static_cast<std::size_t>(std::max(len - 1, 0)));
    return buffer;
#else
    try {
        std::wstring_convert<std::codecvt_utf8<wchar_t>> converter;
        return converter.from_bytes(text);
    } catch (...) {
        return std::wstring(text.begin(), text.end());
    }
#endif
}

unsigned long long monotonicTickMs() {
    return static_cast<unsigned long long>(
        std::chrono::duration_cast<std::chrono::milliseconds>(
            std::chrono::steady_clock::now().time_since_epoch())
            .count());
}

unsigned int currentProcessIdPortable() {
#ifdef _WIN32
    return static_cast<unsigned int>(::GetCurrentProcessId());
#else
    return static_cast<unsigned int>(::getpid());
#endif
}

bool isProcessRunningPortable(unsigned int pid) {
    if (pid == 0) {
        return false;
    }
#ifdef _WIN32
    HANDLE process = ::OpenProcess(SYNCHRONIZE, FALSE, static_cast<DWORD>(pid));
    if (!process) {
        return false;
    }
    const DWORD wait = ::WaitForSingleObject(process, 0);
    ::CloseHandle(process);
    return wait == WAIT_TIMEOUT;
#else
    if (::kill(static_cast<pid_t>(pid), 0) == 0) {
        return true;
    }
    return errno == EPERM;
#endif
}

std::string localTimestampForFilenamePortable(bool include_millis) {
    const auto now = std::chrono::system_clock::now();
    const std::time_t now_time = std::chrono::system_clock::to_time_t(now);
    std::tm local_tm{};
#ifdef _WIN32
    localtime_s(&local_tm, &now_time);
#else
    localtime_r(&now_time, &local_tm);
#endif
    char buffer[64];
    if (include_millis) {
        const auto millis =
            std::chrono::duration_cast<std::chrono::milliseconds>(now.time_since_epoch()).count() %
            1000;
        std::snprintf(buffer,
                      sizeof(buffer),
                      "%04d%02d%02d_%02d%02d%02d_%03lld",
                      local_tm.tm_year + 1900,
                      local_tm.tm_mon + 1,
                      local_tm.tm_mday,
                      local_tm.tm_hour,
                      local_tm.tm_min,
                      local_tm.tm_sec,
                      static_cast<long long>(millis));
    } else {
        std::snprintf(buffer,
                      sizeof(buffer),
                      "%04d%02d%02d_%02d%02d%02d",
                      local_tm.tm_year + 1900,
                      local_tm.tm_mon + 1,
                      local_tm.tm_mday,
                      local_tm.tm_hour,
                      local_tm.tm_min,
                      local_tm.tm_sec);
    }
    return buffer;
}

std::filesystem::path currentExecutablePathPortable() {
#ifdef _WIN32
    std::wstring buffer(MAX_PATH, L'\0');
    DWORD len = GetModuleFileNameW(nullptr, buffer.data(), static_cast<DWORD>(buffer.size()));
    while (len != 0 && len >= buffer.size()) {
        buffer.resize(buffer.size() * 2, L'\0');
        len = GetModuleFileNameW(nullptr, buffer.data(), static_cast<DWORD>(buffer.size()));
    }
    if (len == 0) {
        return {};
    }
    buffer.resize(len);
    return std::filesystem::path(buffer);
#elif defined(__APPLE__)
    uint32_t size = 0;
    _NSGetExecutablePath(nullptr, &size);
    std::string buffer(size, '\0');
    if (_NSGetExecutablePath(buffer.data(), &size) != 0) {
        return {};
    }
    return normalizePathPortable(std::filesystem::u8path(buffer.c_str()));
#else
    std::array<char, PATH_MAX> buffer{};
    const ssize_t len = ::readlink("/proc/self/exe", buffer.data(), buffer.size());
    if (len <= 0) {
        return {};
    }
    return normalizePathPortable(std::filesystem::u8path(std::string(buffer.data(), static_cast<std::size_t>(len))));
#endif
}

std::filesystem::path teamAppConsoleBinaryPathPortable() {
    if (const char* env = std::getenv("WIZARD_TEAM_APP_CONSOLE_BINARY")) {
        if (*env) {
            const std::filesystem::path path = std::filesystem::u8path(env);
            if (executableExistsPortable(path)) {
                return normalizePathPortable(path);
            }
        }
    }

    const std::filesystem::path current = currentExecutablePathPortable();
    if (!current.empty()) {
        const std::filesystem::path sibling =
#ifdef _WIN32
            current.parent_path() / L"wizard_team_app_console.exe";
#else
            current.parent_path() / "wizard_team_app_console";
#endif
        if (executableExistsPortable(sibling)) {
            return normalizePathPortable(sibling);
        }
    }

#ifdef _WIN32
    const std::vector<std::string> candidates = {"wizard_team_app_console.exe", "wizard_team_app_console"};
#else
    const std::vector<std::string> candidates = {"wizard_team_app_console"};
#endif
    const std::string resolved = searchPathForExecutablePortable(candidates);
    if (!resolved.empty()) {
        return normalizePathPortable(std::filesystem::u8path(resolved));
    }

    if (!current.empty()) {
        std::string filename = wideToUtf8Portable(current.filename().wstring());
        std::transform(filename.begin(), filename.end(), filename.begin(), [](unsigned char ch) {
            return static_cast<char>(std::tolower(ch));
        });
        if (filename.find("wizard_team_app_console") != std::string::npos) {
            return current;
        }
    }

    return {};
}

std::filesystem::path homeDirectoryPortable() {
    if (const char* env = std::getenv("HOME")) {
        if (*env) {
            return std::filesystem::u8path(env);
        }
    }
#ifdef _WIN32
    if (const char* env = std::getenv("USERPROFILE")) {
        if (*env) {
            return std::filesystem::u8path(env);
        }
    }
#endif
    return {};
}

std::filesystem::path codexConfigPathPortable() {
    if (std::filesystem::path home = homeDirectoryPortable(); !home.empty()) {
        return home / ".codex" / "config.toml";
    }
    return {};
}

std::filesystem::path defaultRunArtifactRootPortable() {
    if (const char* env = std::getenv("WIZARD_TEAM_APP_RUN_ARTIFACT_ROOT")) {
        if (*env) {
            return std::filesystem::u8path(env);
        }
    }
    return localAppDataRootPortable() / "wizard_team_app" / "runs";
}

std::filesystem::path transientArtifactRootPortable() {
    std::error_code ec;
    return std::filesystem::temp_directory_path(ec) / "wizard_team_app" / "transient";
}

std::filesystem::path beaconPathPortable() {
    std::error_code ec;
    return std::filesystem::temp_directory_path(ec) / "wizard_team_app" / "active_instances.json";
}

std::string normalizedPathKeyPortable(const std::filesystem::path& path) {
    if (path.empty()) {
        return {};
    }
    std::string key = normalizePathPortable(path).generic_string();
#ifdef _WIN32
    std::transform(key.begin(), key.end(), key.begin(), [](unsigned char ch) {
        return static_cast<char>(std::tolower(ch));
    });
#endif
    return key;
}

std::string trustedProjectHeaderPortable(const std::filesystem::path& path) {
    const std::filesystem::path normalized = normalizePathPortable(path);
#ifdef _WIN32
    std::wstring full = normalized.wstring();
    std::replace(full.begin(), full.end(), L'/', L'\\');
    if (full.rfind(L"\\\\?\\", 0) != 0) {
        full = L"\\\\?\\" + full;
    }
    return "[projects.'" + wideToUtf8Portable(full) + "']";
#else
    return "[projects.'" + normalized.generic_string() + "']";
#endif
}

bool setEnvVarPortable(const std::string& key, const std::string& value) {
#ifdef _WIN32
    return _putenv_s(key.c_str(), value.c_str()) == 0;
#else
    return ::setenv(key.c_str(), value.c_str(), 1) == 0;
#endif
}

std::string searchPathForExecutablePortable(const std::vector<std::string>& candidate_names) {
    for (const auto& candidate_name : candidate_names) {
        if (candidate_name.empty()) {
            continue;
        }
        std::filesystem::path direct = std::filesystem::u8path(candidate_name);
        if (direct.has_parent_path() && executableExistsPortable(direct)) {
            return direct.string();
        }
        for (const auto& root : pathSearchRootsPortable()) {
            const std::filesystem::path candidate = root / direct;
            if (executableExistsPortable(candidate)) {
                return candidate.string();
            }
        }
    }
    return {};
}

} // namespace team_app
