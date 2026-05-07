#pragma once

#include "platform_utils.h"
#include "team_types.h"
#include "win_cmdline.h"

#include <windows.h>

#include <algorithm>
#include <chrono>
#include <filesystem>
#include <fstream>
#include <iterator>
#include <limits>
#include <map>
#include <memory>
#include <mutex>
#include <optional>
#include <string>
#include <string_view>
#include <vector>

#include <nlohmann/json.hpp>

namespace team_app::instance_automation {

using json = nlohmann::json;

struct ActiveTeamAppInstance {
    unsigned int pid = 0;
    unsigned long long hwnd = 0;
    unsigned long long started_at = 0;
    std::string instance_id;
    std::string session_id;
    std::string automation_prefix;
    unsigned int wrapper_parent_pid = 0;
    std::string wrapper_instance_id;
    std::filesystem::path cmd_path;
    std::filesystem::path resp_path;
    std::filesystem::path events_path;
    std::filesystem::path artifact_dir;
    std::filesystem::path run_artifact_dir;
};

inline std::string jsonStringValueOr(const json& payload,
                                     std::string_view key,
                                     const std::string& fallback = std::string()) {
    const auto it = payload.find(std::string(key));
    if (it == payload.end()) {
        return fallback;
    }
    if (it->is_string()) {
        return team_app::trimCopy(it->get<std::string>());
    }
    if (it->is_boolean()) {
        return it->get<bool>() ? "true" : "false";
    }
    if (it->is_number()) {
        return it->dump();
    }
    return fallback;
}

inline std::string jsonStringField(const json& payload,
                                   std::initializer_list<const char*> keys) {
    for (const char* key : keys) {
        if (!payload.contains(key) || !payload[key].is_string()) {
            continue;
        }
        std::string value = team_app::trimCopy(payload[key].get<std::string>());
        if (!value.empty()) {
            return value;
        }
    }
    return {};
}

inline std::optional<unsigned int> jsonUIntField(const json& payload,
                                                 std::initializer_list<const char*> keys) {
    for (const char* key : keys) {
        if (!payload.contains(key)) {
            continue;
        }
        const auto& value = payload[key];
        if (value.is_number_unsigned()) {
            const auto raw = value.get<unsigned long long>();
            if (raw > 0 && raw <= std::numeric_limits<unsigned int>::max()) {
                return static_cast<unsigned int>(raw);
            }
            continue;
        }
        if (value.is_number_integer()) {
            const auto raw = value.get<long long>();
            if (raw > 0 &&
                raw <= static_cast<long long>(std::numeric_limits<unsigned int>::max())) {
                return static_cast<unsigned int>(raw);
            }
            continue;
        }
        if (value.is_string()) {
            try {
                unsigned long long parsed =
                    std::stoull(team_app::trimCopy(value.get<std::string>()));
                if (parsed > 0 && parsed <= std::numeric_limits<unsigned int>::max()) {
                    return static_cast<unsigned int>(parsed);
                }
            } catch (...) {
            }
        }
    }
    return std::nullopt;
}

inline std::optional<ActiveTeamAppInstance> parseActiveInstance(const json& entry) {
    if (!entry.is_object()) {
        return std::nullopt;
    }
    ActiveTeamAppInstance out;
    out.pid = entry.value("pid", 0u);
    out.hwnd = entry.value("hwnd", 0ULL);
    out.started_at = entry.value("started_at", 0ULL);
    out.instance_id = jsonStringValueOr(entry, "instance_id");
    out.session_id = jsonStringValueOr(entry, "session_id");
    out.automation_prefix = jsonStringValueOr(entry, "automation_prefix");
    out.wrapper_parent_pid = entry.value("wrapper_parent_pid", 0u);
    out.wrapper_instance_id = jsonStringValueOr(entry, "wrapper_instance_id");
    out.cmd_path = std::filesystem::u8path(jsonStringValueOr(entry, "cmd_path"));
    out.resp_path = std::filesystem::u8path(jsonStringValueOr(entry, "resp_path"));
    out.events_path = std::filesystem::u8path(jsonStringValueOr(entry, "events_path"));
    out.artifact_dir = std::filesystem::u8path(jsonStringValueOr(entry, "artifact_dir"));
    out.run_artifact_dir = std::filesystem::u8path(jsonStringValueOr(entry, "run_artifact_dir"));
    if (out.pid == 0 || out.cmd_path.empty() || out.resp_path.empty()) {
        return std::nullopt;
    }
    if (!team_app::isProcessRunningPortable(out.pid)) {
        return std::nullopt;
    }
    return out;
}

inline std::string effectiveInstanceId(const ActiveTeamAppInstance& instance) {
    const std::string instance_id = team_app::trimCopy(instance.instance_id);
    if (!instance_id.empty()) {
        return instance_id;
    }
    return team_app::trimCopy(instance.session_id);
}

inline std::vector<ActiveTeamAppInstance> readActiveTeamAppInstances() {
    std::vector<ActiveTeamAppInstance> instances;
    std::ifstream input(team_app::beaconPathPortable(), std::ios::binary);
    if (!input) {
        return instances;
    }
    try {
        const json payload = json::parse(
            std::string((std::istreambuf_iterator<char>(input)),
                        std::istreambuf_iterator<char>()));
        if (!payload.is_array()) {
            return instances;
        }
        for (const auto& entry : payload) {
            if (auto parsed = parseActiveInstance(entry)) {
                instances.push_back(*parsed);
            }
        }
        std::sort(instances.begin(),
                  instances.end(),
                  [](const ActiveTeamAppInstance& lhs, const ActiveTeamAppInstance& rhs) {
                      if (lhs.started_at == rhs.started_at) {
                          return lhs.pid > rhs.pid;
                      }
                      return lhs.started_at > rhs.started_at;
                  });
    } catch (...) {
    }
    return instances;
}

inline void ensureSelfInstanceInList(std::vector<ActiveTeamAppInstance>& instances,
                                     unsigned int self_pid,
                                     const std::string& instance_id,
                                     const std::string& session_id,
                                     const std::filesystem::path& cmd_path,
                                     const std::filesystem::path& resp_path) {
    auto it = std::find_if(instances.begin(),
                           instances.end(),
                           [&](const ActiveTeamAppInstance& instance) {
                               return instance.pid == self_pid;
                           });
    if (it != instances.end()) {
        if (it->instance_id.empty()) {
            it->instance_id = instance_id;
        }
        if (it->session_id.empty()) {
            it->session_id = session_id;
        }
        if (it->cmd_path.empty()) {
            it->cmd_path = cmd_path;
        }
        if (it->resp_path.empty()) {
            it->resp_path = resp_path;
        }
        return;
    }
    ActiveTeamAppInstance self;
    self.pid = self_pid;
    self.instance_id = instance_id;
    self.session_id = session_id;
    self.cmd_path = cmd_path;
    self.resp_path = resp_path;
    instances.push_back(std::move(self));
}

inline std::string resolveSelfInstanceIdForResponse(
    const std::vector<ActiveTeamAppInstance>& instances,
    unsigned int self_pid,
    const std::string& fallback_session_id) {
    auto it = std::find_if(instances.begin(),
                           instances.end(),
                           [&](const ActiveTeamAppInstance& instance) {
                               return instance.pid == self_pid;
                           });
    if (it != instances.end()) {
        return effectiveInstanceId(*it);
    }
    return fallback_session_id;
}

inline std::optional<ActiveTeamAppInstance> resolveTargetInstance(
    const std::vector<ActiveTeamAppInstance>& instances,
    unsigned int self_pid,
    const json& payload,
    std::string& error) {
    if (instances.empty()) {
        error = "no active Team App instances found";
        return std::nullopt;
    }

    if (std::optional<unsigned int> target_pid = jsonUIntField(payload, {"pid", "target_pid"})) {
        auto it = std::find_if(instances.begin(),
                               instances.end(),
                               [&](const ActiveTeamAppInstance& instance) {
                                   return instance.pid == *target_pid;
                               });
        if (it != instances.end()) {
            return *it;
        }
        error = "target pid not found";
        return std::nullopt;
    }

    const std::string instance_id =
        jsonStringField(payload, {"instance_id", "target_instance_id"});
    if (!instance_id.empty()) {
        auto it = std::find_if(instances.begin(),
                               instances.end(),
                               [&](const ActiveTeamAppInstance& instance) {
                                   return effectiveInstanceId(instance) == instance_id ||
                                          instance.session_id == instance_id;
                               });
        if (it != instances.end()) {
            return *it;
        }
        error = "target instance_id not found";
        return std::nullopt;
    }

    const std::string session_id =
        jsonStringField(payload, {"session_id", "target_session_id"});
    if (!session_id.empty()) {
        auto it = std::find_if(instances.begin(),
                               instances.end(),
                               [&](const ActiveTeamAppInstance& instance) {
                                   return instance.session_id == session_id;
                               });
        if (it != instances.end()) {
            return *it;
        }
        error = "target session_id not found";
        return std::nullopt;
    }

    std::string target_hint = team_app::toLowerCopy(jsonStringField(payload, {"target"}));
    if (target_hint == "latest") {
        return instances.front();
    }

    if (target_hint.empty() || target_hint == "self" || target_hint == "current") {
        auto it = std::find_if(instances.begin(),
                               instances.end(),
                               [&](const ActiveTeamAppInstance& instance) {
                                   return instance.pid == self_pid;
                               });
        if (it != instances.end()) {
            return *it;
        }
    }

    if (payload.contains("index") && payload["index"].is_number_integer()) {
        const long long index = payload["index"].get<long long>();
        if (index >= 0 && static_cast<size_t>(index) < instances.size()) {
            return instances[static_cast<size_t>(index)];
        }
        error = "target index out of range";
        return std::nullopt;
    }

    return instances.front();
}

inline long long maxResponseSeq(const std::filesystem::path& response_path) {
    long long max_seq = 0;
    std::ifstream input(response_path, std::ios::binary);
    if (!input) {
        return max_seq;
    }
    std::string line;
    while (std::getline(input, line)) {
        if (line.empty()) {
            continue;
        }
        try {
            const json payload = json::parse(line);
            max_seq = std::max(max_seq, payload.value("seq", 0LL));
        } catch (...) {
        }
    }
    return max_seq;
}

inline long long maxCommandSeq(const std::filesystem::path& command_path) {
    std::ifstream input(command_path, std::ios::binary);
    if (!input) {
        return 0;
    }
    try {
        const json payload = json::parse(
            std::string((std::istreambuf_iterator<char>(input)),
                        std::istreambuf_iterator<char>()));
        return payload.value("seq", 0LL);
    } catch (...) {
        return 0;
    }
}

inline long long maxAutomationEventSeq(const std::filesystem::path& events_path) {
    long long max_seq = 0;
    std::ifstream input(events_path, std::ios::binary);
    if (!input) {
        return max_seq;
    }
    std::string line;
    while (std::getline(input, line)) {
        if (line.empty()) {
            continue;
        }
        try {
            const json payload = json::parse(line);
            if (payload.value("type", std::string()) != "automation_command_start") {
                continue;
            }
            max_seq = std::max(max_seq, payload.value("seq", 0LL));
        } catch (...) {
        }
    }
    return max_seq;
}

inline long long automationSequenceFloor() {
    const auto now = std::chrono::system_clock::now().time_since_epoch();
    return static_cast<long long>(
        std::chrono::duration_cast<std::chrono::microseconds>(now).count());
}

class AutomationCommandFileLock {
public:
    AutomationCommandFileLock() = default;
    AutomationCommandFileLock(const AutomationCommandFileLock&) = delete;
    AutomationCommandFileLock& operator=(const AutomationCommandFileLock&) = delete;
    ~AutomationCommandFileLock() {
        if (handle_ != INVALID_HANDLE_VALUE) {
            if (locked_) {
                OVERLAPPED overlapped{};
                UnlockFileEx(handle_, 0, 1, 0, &overlapped);
            }
            CloseHandle(handle_);
        }
    }

    bool acquire(const std::filesystem::path& command_path,
                 DWORD timeout_ms,
                 std::string& error) {
        std::error_code ec;
        std::filesystem::create_directories(command_path.parent_path(), ec);
        std::filesystem::path lock_path = command_path;
        lock_path += ".lock";
        const unsigned long long deadline = GetTickCount64() + timeout_ms;
        while (GetTickCount64() < deadline) {
            if (handle_ == INVALID_HANDLE_VALUE) {
                handle_ = CreateFileW(lock_path.wstring().c_str(),
                                      GENERIC_READ | GENERIC_WRITE,
                                      FILE_SHARE_READ | FILE_SHARE_WRITE | FILE_SHARE_DELETE,
                                      nullptr,
                                      OPEN_ALWAYS,
                                      FILE_ATTRIBUTE_TEMPORARY,
                                      nullptr);
            }
            if (handle_ != INVALID_HANDLE_VALUE) {
                OVERLAPPED overlapped{};
                if (LockFileEx(handle_,
                               LOCKFILE_EXCLUSIVE_LOCK | LOCKFILE_FAIL_IMMEDIATELY,
                               0,
                               1,
                               0,
                               &overlapped)) {
                    locked_ = true;
                    return true;
                }
            }
            Sleep(25);
        }
        error = "timed out waiting for automation command lock";
        return false;
    }

private:
    HANDLE handle_ = INVALID_HANDLE_VALUE;
    bool locked_ = false;
};

inline bool writeCommandAtomically(const std::filesystem::path& command_path,
                                   const json& payload,
                                   std::string& error) {
    std::error_code ec;
    std::filesystem::create_directories(command_path.parent_path(), ec);

    std::filesystem::path tmp = command_path;
    tmp += ".tmp";
    for (int attempt = 0; attempt < 20; ++attempt) {
        std::ofstream out(tmp, std::ios::binary | std::ios::trunc);
        if (!out) {
            Sleep(25);
            continue;
        }
        out << payload.dump();
        if (out.good()) {
            break;
        }
        out.close();
        std::filesystem::remove(tmp, ec);
        Sleep(25);
        if (attempt == 19) {
            error = "failed to write temp command file";
            return false;
        }
    }
    if (!std::filesystem::exists(tmp, ec)) {
        if (error.empty()) {
            error = "failed to write temp command file";
        }
        return false;
    }

    for (int attempt = 0; attempt < 40; ++attempt) {
        ec.clear();
        std::filesystem::rename(tmp, command_path, ec);
        if (!ec) {
            return true;
        }
        Sleep(25);
    }

    error = "failed to publish command file";
    std::filesystem::remove(tmp, ec);
    return false;
}

inline bool waitForResponseSeq(const std::filesystem::path& response_path,
                               long long seq,
                               DWORD timeout_ms,
                               json& out,
                               std::string& error) {
    const unsigned long long deadline = GetTickCount64() + timeout_ms;
    while (GetTickCount64() < deadline) {
        std::ifstream input(response_path, std::ios::binary);
        if (input) {
            std::string line;
            while (std::getline(input, line)) {
                if (line.empty()) {
                    continue;
                }
                try {
                    const json payload = json::parse(line);
                    if (payload.value("seq", -1LL) == seq) {
                        out = payload;
                        return true;
                    }
                } catch (...) {
                }
            }
        }
        Sleep(40);
    }

    error = "timed out waiting for target instance response";
    return false;
}

inline bool sendAutomationCommandToInstance(const ActiveTeamAppInstance& instance,
                                            const json& command_without_seq,
                                            DWORD timeout_ms,
                                            json& response,
                                            std::string& error) {
    static std::mutex automation_command_registry_mutex;
    static std::map<std::string, std::weak_ptr<std::mutex>> automation_command_mutex_by_instance;
    const auto pathKey = [](const std::filesystem::path& path) {
        const std::u8string value = path.u8string();
        return std::string(value.begin(), value.end());
    };
    const std::string cmd_key = pathKey(instance.cmd_path);
    const std::string resp_key = pathKey(instance.resp_path);
    const std::string lock_key = cmd_key + "|" + resp_key;
    std::shared_ptr<std::mutex> instance_mutex;
    {
        std::lock_guard<std::mutex> registry_lock(automation_command_registry_mutex);
        instance_mutex = automation_command_mutex_by_instance[lock_key].lock();
        if (!instance_mutex) {
            instance_mutex = std::make_shared<std::mutex>();
            automation_command_mutex_by_instance[lock_key] = instance_mutex;
        }
    }
    std::lock_guard<std::mutex> lock(*instance_mutex);
    AutomationCommandFileLock file_lock;
    if (!file_lock.acquire(instance.cmd_path, timeout_ms, error)) {
        return false;
    }
    const long long previous_seq = std::max(
        std::max(maxResponseSeq(instance.resp_path), maxCommandSeq(instance.cmd_path)),
        maxAutomationEventSeq(instance.events_path));
    const long long next_seq =
        std::max(previous_seq + 1LL, automationSequenceFloor());
    json command = command_without_seq;
    command["seq"] = next_seq;
    if (!writeCommandAtomically(instance.cmd_path, command, error)) {
        return false;
    }
    return waitForResponseSeq(instance.resp_path, next_seq, timeout_ms, response, error);
}

inline bool launchTeamAppInstanceProcess(const std::filesystem::path& executable_path,
                                         const std::filesystem::path& restore_path,
                                         const std::string& startup_task,
                                         const std::string& startup_follow_up,
                                         const std::string& startup_follow_up_agent,
                                         unsigned int* launched_pid,
                                         std::string& error) {
    if (executable_path.empty()) {
        error = "unable to resolve Team App executable path";
        return false;
    }

    std::vector<std::string> args;
    args.push_back(team_app::wideToUtf8Portable(executable_path.wstring()));
    if (!restore_path.empty()) {
        args.push_back("--restore-run");
        args.push_back(team_app::wideToUtf8Portable(restore_path.wstring()));
    }
    if (!team_app::trimCopy(startup_task).empty()) {
        args.push_back("--startup-task");
        args.push_back(startup_task);
    }
    if (!team_app::trimCopy(startup_follow_up).empty()) {
        args.push_back("--startup-follow-up");
        args.push_back(startup_follow_up);
    }
    if (!team_app::trimCopy(startup_follow_up_agent).empty()) {
        args.push_back("--startup-follow-up-agent");
        args.push_back(startup_follow_up_agent);
    }

    std::wstring command_line =
        team_app::utf8ToWidePortable(team_app::joinWindowsCommandArgsForCreateProcess(args));
    std::vector<wchar_t> mutable_cmd(command_line.begin(), command_line.end());
    mutable_cmd.push_back(L'\0');

    STARTUPINFOW si{};
    si.cb = sizeof(si);
    PROCESS_INFORMATION pi{};
    if (!CreateProcessW(nullptr,
                        mutable_cmd.data(),
                        nullptr,
                        nullptr,
                        FALSE,
                        0,
                        nullptr,
                        nullptr,
                        &si,
                        &pi)) {
        error = "failed to launch Team App process, win32=" +
                std::to_string(static_cast<unsigned long>(GetLastError()));
        return false;
    }

    if (launched_pid) {
        *launched_pid = static_cast<unsigned int>(pi.dwProcessId);
    }
    CloseHandle(pi.hThread);
    CloseHandle(pi.hProcess);
    return true;
}

}  // namespace team_app::instance_automation
