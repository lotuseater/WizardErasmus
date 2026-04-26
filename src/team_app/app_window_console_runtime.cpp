#include "app_window.h"

#include "console_wrapper_cleanup.h"
#include "launch_profile_utils.h"
#include "platform_utils.h"
#include "resources.h"
#include "win_cmdline.h"

#include <windows.h>
#include <windowsx.h>

#include <algorithm>
#include <chrono>
#include <cstdlib>
#include <filesystem>
#include <fstream>
#include <future>
#include <map>
#include <memory>
#include <mutex>
#include <optional>
#include <string>
#include <string_view>
#include <thread>
#include <vector>

#include <nlohmann/json.hpp>

using namespace team_app;

namespace {

using json = nlohmann::json;

constexpr unsigned long long kDefaultConsoleInspectTimeoutMs = 5000ULL;

std::string describeCurrentException() {
    try {
        auto eptr = std::current_exception();
        if (eptr) {
            std::rethrow_exception(eptr);
        }
    } catch (const std::exception& ex) {
        return ex.what();
    } catch (...) {
        return "unknown non-std exception";
    }
    return "no active exception";
}

std::string utf8PathStringLocal(const std::filesystem::path& path) {
    const std::u8string value = path.u8string();
    return std::string(value.begin(), value.end());
}

std::filesystem::path defaultRunArtifactRootLocal() {
    return defaultRunArtifactRootPortable();
}

std::string jsonStringValueOr(const json& payload,
                              std::string_view key,
                              const std::string& fallback = std::string()) {
    if (!payload.is_object()) {
        return fallback;
    }
    const auto it = payload.find(std::string(key));
    if (it == payload.end() || !it->is_string()) {
        return fallback;
    }
    return it->get<std::string>();
}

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

struct ConsoleRuntimeLaunchResult {
    bool ok = false;
    unsigned int launched_pid = 0;
    ActiveTeamAppInstance instance;
    std::string error;
};

struct HiddenConsoleLaunchHandles {
    HANDLE process = nullptr;
    HANDLE job = nullptr;
};

std::optional<ActiveTeamAppInstance> parseActiveInstance(const json& entry) {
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
    if (!isProcessRunningPortable(out.pid)) {
        return std::nullopt;
    }
    return out;
}

std::string effectiveInstanceId(const ActiveTeamAppInstance& instance) {
    const std::string instance_id = trimCopy(instance.instance_id);
    if (!instance_id.empty()) {
        return instance_id;
    }
    return trimCopy(instance.session_id);
}

std::vector<ActiveTeamAppInstance> readActiveTeamAppInstances() {
    std::vector<ActiveTeamAppInstance> instances;
    std::ifstream input(beaconPathPortable(), std::ios::binary);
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

unsigned long envDelayMs(const char* name) {
    if (!name) {
        return 0;
    }
    const char* raw = std::getenv(name);
    if (!raw) {
        return 0;
    }
    try {
        const unsigned long parsed = std::stoul(trimCopy(std::string(raw)));
        return parsed;
    } catch (...) {
        return 0;
    }
}

bool terminateProcessByPidLocal(unsigned int pid, DWORD timeout_ms) {
    if (pid == 0) {
        return true;
    }
    HANDLE process = OpenProcess(PROCESS_TERMINATE | SYNCHRONIZE, FALSE, pid);
    if (!process) {
        return !isProcessRunningPortable(pid);
    }
    TerminateProcess(process, 0);
    WaitForSingleObject(process, timeout_ms);
    CloseHandle(process);
    return !isProcessRunningPortable(pid);
}

bool configureKillOnCloseJob(HANDLE job, std::string& error) {
    if (!job) {
        error = "failed to create job object";
        return false;
    }
    JOBOBJECT_EXTENDED_LIMIT_INFORMATION info{};
    info.BasicLimitInformation.LimitFlags = JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE;
    if (!SetInformationJobObject(job,
                                 JobObjectExtendedLimitInformation,
                                 &info,
                                 sizeof(info))) {
        error = "failed to configure kill-on-close job, win32=" +
                std::to_string(static_cast<unsigned long>(GetLastError()));
        return false;
    }
    return true;
}

void closeHiddenConsoleLaunchHandlesLocal(HiddenConsoleLaunchHandles& handles) {
    if (handles.process) {
        CloseHandle(handles.process);
        handles.process = nullptr;
    }
    if (handles.job) {
        CloseHandle(handles.job);
        handles.job = nullptr;
    }
}

long long maxResponseSeq(const std::filesystem::path& response_path) {
    std::ifstream input(response_path, std::ios::binary);
    long long max_seq = 0;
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

long long maxCommandSeq(const std::filesystem::path& command_path) {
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

bool writeCommandAtomically(const std::filesystem::path& command_path,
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

bool waitForResponseSeq(const std::filesystem::path& response_path,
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

bool sendAutomationCommandToInstance(const ActiveTeamAppInstance& instance,
                                     const json& command_without_seq,
                                     DWORD timeout_ms,
                                     json& response,
                                     std::string& error) {
    static std::mutex automation_command_registry_mutex;
    static std::map<std::string, std::weak_ptr<std::mutex>> automation_command_mutex_by_instance;
    const auto path_key = [](const std::filesystem::path& path) {
        const std::u8string value = path.u8string();
        return std::string(value.begin(), value.end());
    };
    const std::string cmd_key = path_key(instance.cmd_path);
    const std::string resp_key = path_key(instance.resp_path);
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
    const long long next_seq =
        std::max(maxResponseSeq(instance.resp_path), maxCommandSeq(instance.cmd_path)) + 1LL;
    json command = command_without_seq;
    command["seq"] = next_seq;
    if (!writeCommandAtomically(instance.cmd_path, command, error)) {
        return false;
    }
    return waitForResponseSeq(instance.resp_path, next_seq, timeout_ms, response, error);
}

bool launchHiddenTeamAppInstanceProcess(const std::filesystem::path& executable_path,
                                        const std::filesystem::path& restore_path,
                                        const std::string& startup_task,
                                        const std::string& startup_follow_up,
                                        const std::string& startup_follow_up_agent,
                                        const std::string& automation_prefix,
                                        const std::string& wrapper_instance_id,
                                        unsigned int wrapper_parent_pid,
                                        const std::filesystem::path& artifact_dir,
                                        const std::filesystem::path& run_artifact_dir,
                                        const std::filesystem::path& run_artifact_root,
                                        HiddenConsoleLaunchHandles* launch_handles,
                                        unsigned int* launched_pid,
                                        std::string& error) {
    static std::mutex launch_env_mutex;
    if (executable_path.empty()) {
        error = "unable to resolve Team App executable path";
        return false;
    }

    if (const unsigned long delay_ms =
            envDelayMs("WIZARD_TEAM_APP_GUI_WRAPPER_CHILD_DELAY_MS");
        delay_ms > 0) {
        Sleep(delay_ms);
    }

    std::vector<std::string> args;
    args.push_back(wideToUtf8Portable(executable_path.wstring()));
    if (!restore_path.empty()) {
        args.push_back("--restore-run");
        args.push_back(wideToUtf8Portable(restore_path.wstring()));
    }
    if (!trimCopy(startup_task).empty()) {
        args.push_back("--startup-task");
        args.push_back(startup_task);
    }
    if (!trimCopy(startup_follow_up).empty()) {
        args.push_back("--startup-follow-up");
        args.push_back(startup_follow_up);
    }
    if (!trimCopy(startup_follow_up_agent).empty()) {
        args.push_back("--startup-follow-up-agent");
        args.push_back(startup_follow_up_agent);
    }

    std::wstring command_line =
        utf8ToWidePortable(team_app::joinWindowsCommandArgsForCreateProcess(args));
    std::vector<wchar_t> mutable_cmd(command_line.begin(), command_line.end());
    mutable_cmd.push_back(L'\0');

    std::map<std::wstring, std::wstring> env_overrides;
    const std::string child_prefix = trimCopy(automation_prefix).empty()
        ? std::string("_auto_gui_wrapper_console")
        : trimCopy(automation_prefix) + "_console";
    const std::filesystem::path child_dir_name =
        std::filesystem::u8path("wrapper_console_" +
                                std::to_string(wrapper_parent_pid));
    env_overrides.emplace(L"WIZARD_TEAM_APP_AUTOMATION_PREFIX", utf8ToWidePortable(child_prefix));
    if (!artifact_dir.empty()) {
        env_overrides.emplace(
            L"WIZARD_TEAM_APP_TEMP_DIR",
            (artifact_dir.parent_path().parent_path() / child_dir_name / "transient").wstring());
    }
    if (!run_artifact_dir.empty()) {
        env_overrides.emplace(
            L"WIZARD_TEAM_APP_RUN_ARTIFACT_DIR",
            (run_artifact_dir.parent_path().parent_path() / child_dir_name / "runs").wstring());
    }
    if (!run_artifact_root.empty()) {
        env_overrides.emplace(
            L"WIZARD_TEAM_APP_RUN_ARTIFACT_ROOT",
            run_artifact_root.wstring());
    }
    env_overrides.emplace(L"WIZARD_TEAM_APP_GUI_WRAPPER_CHILD", L"1");
    env_overrides.emplace(L"WIZARD_TEAM_APP_GUI_WRAPPER_PARENT_PID",
                          std::to_wstring(wrapper_parent_pid));
    env_overrides.emplace(L"WIZARD_TEAM_APP_GUI_WRAPPER_INSTANCE_ID",
                          utf8ToWidePortable(wrapper_instance_id));
    STARTUPINFOW si{};
    si.cb = sizeof(si);
    si.dwFlags = STARTF_USESHOWWINDOW;
    si.wShowWindow = SW_HIDE;
    PROCESS_INFORMATION pi{};
    BOOL created = FALSE;
    {
        std::lock_guard<std::mutex> lock(launch_env_mutex);
        std::map<std::wstring, std::optional<std::wstring>> previous_env_values;
        for (const auto& [key, value] : env_overrides) {
            DWORD len = GetEnvironmentVariableW(key.c_str(), nullptr, 0);
            if (len > 0) {
                std::wstring existing(static_cast<size_t>(len), L'\0');
                GetEnvironmentVariableW(key.c_str(), existing.data(), len);
                existing.resize(existing.find(L'\0'));
                previous_env_values.emplace(key, existing);
            } else {
                previous_env_values.emplace(key, std::nullopt);
            }
            SetEnvironmentVariableW(key.c_str(), value.c_str());
        }

        created = CreateProcessW(nullptr,
                                 mutable_cmd.data(),
                                 nullptr,
                                 nullptr,
                                 FALSE,
                                 CREATE_NEW_PROCESS_GROUP | DETACHED_PROCESS | CREATE_NO_WINDOW,
                                 nullptr,
                                 nullptr,
                                 &si,
                                 &pi);
        for (const auto& [key, value] : previous_env_values) {
            SetEnvironmentVariableW(key.c_str(), value ? value->c_str() : nullptr);
        }
    }
    if (!created) {
        error = "failed to launch hidden Team App console process, win32=" +
                std::to_string(static_cast<unsigned long>(GetLastError()));
        return false;
    }

    HANDLE job = CreateJobObjectW(nullptr, nullptr);
    if (!configureKillOnCloseJob(job, error)) {
        TerminateProcess(pi.hProcess, 0);
        WaitForSingleObject(pi.hProcess, 1000);
        CloseHandle(pi.hThread);
        CloseHandle(pi.hProcess);
        if (job) {
            CloseHandle(job);
        }
        return false;
    }
    if (!AssignProcessToJobObject(job, pi.hProcess)) {
        error = "failed to assign hidden console to job object, win32=" +
                std::to_string(static_cast<unsigned long>(GetLastError()));
        TerminateProcess(pi.hProcess, 0);
        WaitForSingleObject(pi.hProcess, 1000);
        CloseHandle(pi.hThread);
        CloseHandle(pi.hProcess);
        CloseHandle(job);
        return false;
    }

    if (launched_pid) {
        *launched_pid = static_cast<unsigned int>(pi.dwProcessId);
    }
    CloseHandle(pi.hThread);
    if (launch_handles) {
        launch_handles->process = pi.hProcess;
        launch_handles->job = job;
    } else {
        CloseHandle(pi.hProcess);
        CloseHandle(job);
    }
    return true;
}

ConsoleRuntimeLaunchResult launchAndAttachHiddenConsoleRuntime(
    const std::filesystem::path& executable_path,
    const std::filesystem::path& restore_path,
    const std::string& startup_task,
    const std::string& startup_follow_up,
    const std::string& startup_follow_up_agent,
    const std::string& automation_prefix,
    const std::string& wrapper_instance_id,
    unsigned int wrapper_parent_pid,
    const std::filesystem::path& artifact_dir,
    const std::filesystem::path& run_artifact_dir,
    const std::filesystem::path& run_artifact_root,
    HiddenConsoleLaunchHandles* launch_handles,
    unsigned long timeout_ms) {
    ConsoleRuntimeLaunchResult result;
    if (!launchHiddenTeamAppInstanceProcess(executable_path,
                                            restore_path,
                                            startup_task,
                                            startup_follow_up,
                                            startup_follow_up_agent,
                                            automation_prefix,
                                            wrapper_instance_id,
                                            wrapper_parent_pid,
                                            artifact_dir,
                                            run_artifact_dir,
                                            run_artifact_root,
                                            launch_handles,
                                            &result.launched_pid,
                                            result.error)) {
        return result;
    }

    const unsigned long long deadline = GetTickCount64() + timeout_ms;
    while (GetTickCount64() < deadline) {
        for (const auto& instance : readActiveTeamAppInstances()) {
            if (instance.pid != result.launched_pid) {
                continue;
            }
            result.instance = instance;
            result.ok = true;
            return result;
        }
        if (result.launched_pid != 0 && !isProcessRunningPortable(result.launched_pid)) {
            result.error = "hidden console runtime exited before publishing automation endpoints";
            return result;
        }
        Sleep(50);
    }

    result.error = "timed out waiting for the console runtime to publish automation endpoints";
    return result;
}

}  // namespace

void AppWindow::initializeConsoleWrapperMode() {
    console_runtime_launch_failed_ = false;
    console_runtime_launch_inflight_ = true;
    startup_requests_completed_ = false;
    console_last_snapshot_state_ = nlohmann::json::object();
    console_last_snapshot_payload_.clear();
    console_last_chat_payload_.clear();
    console_last_terminals_payload_.clear();
    console_last_managed_terminals_payload_.clear();
    console_last_summary_text_.clear();
    console_last_applied_profile_payload_.clear();
    console_profile_sync_payload_.clear();
    console_profile_sync_pending_ = false;
    console_last_profile_sync_retry_tick_ = 0;
    console_last_applied_tree_payload_.clear();
    console_last_applied_selection_payload_.clear();
    console_last_successful_sync_tick_ = 0;
    console_snapshot_stale_ = true;
    console_last_inspect_error_.clear();
    console_last_inspect_status_.clear();
    console_last_inspect_result_tick_ = 0;
    console_pending_snapshot_ = nlohmann::json::object();
    console_pending_chat_ = nlohmann::json::array();
    console_pending_terminals_ = nlohmann::json::object();
    console_pending_managed_terminals_ = nlohmann::json::array();
    console_pending_summary_text_.clear();
    console_pending_snapshot_dirty_ = false;
    console_pending_chat_dirty_ = false;
    console_pending_terminals_dirty_ = false;
    console_pending_managed_terminals_dirty_ = false;
    console_pending_summary_dirty_ = false;
    console_wrapper_instance_id_ =
        automation_prefix_ + "_" + std::to_string(currentProcessIdPortable()) + "_" +
        std::to_string(static_cast<unsigned long long>(GetTickCount64()));
    console_runtime_child_prefix_ = team_app::buildWrapperConsoleAutomationPrefix(
        automation_prefix_, currentProcessIdPortable());
    setStatusText(0, L"Starting hidden console runtime...");
    appendRunLogEvent("console_wrapper_launch_started");

    for (const auto& instance : readActiveTeamAppInstances()) {
        if (!team_app::shouldTerminateWrapperConsoleChild(
                currentProcessIdPortable(),
                console_runtime_child_prefix_,
                instance.pid,
                instance.automation_prefix,
                instance.wrapper_parent_pid,
                instance.wrapper_parent_pid != 0 &&
                    isProcessRunningPortable(instance.wrapper_parent_pid))) {
            continue;
        }
        appendRunLogEvent("console_wrapper_stale_child_cleanup",
                          "pid=" + std::to_string(instance.pid));
        terminateProcessByPidLocal(instance.pid, 1000);
    }

    const std::filesystem::path console_path = teamAppConsoleBinaryPathPortable();
    const std::filesystem::path restore_path = requested_restore_path_;
    const std::string startup_task = startup_initial_prompt_;
    const std::string startup_follow_up = startup_follow_up_prompt_;
    const std::string startup_follow_up_agent = startup_follow_up_agent_id_;
    const std::string automation_prefix = console_runtime_child_prefix_;
    const std::string wrapper_instance_id = console_wrapper_instance_id_;
    const unsigned int wrapper_parent_pid = currentProcessIdPortable();
    const std::filesystem::path artifact_dir = artifact_dir_;
    const std::filesystem::path run_artifact_dir = run_artifact_dir_;
    const std::filesystem::path run_artifact_root = defaultRunArtifactRootLocal();

    auto promise = std::make_shared<std::promise<nlohmann::json>>();
    console_runtime_launch_future_ = promise->get_future();
    std::thread([promise,
                 console_path,
                 restore_path,
                 startup_task,
                 startup_follow_up,
                 startup_follow_up_agent,
                 automation_prefix,
                 wrapper_instance_id,
                 wrapper_parent_pid,
                 artifact_dir,
                 run_artifact_dir,
                 run_artifact_root]() {
        try {
            HiddenConsoleLaunchHandles handles;
            const ConsoleRuntimeLaunchResult result = launchAndAttachHiddenConsoleRuntime(
                console_path,
                restore_path,
                startup_task,
                startup_follow_up,
                startup_follow_up_agent,
                automation_prefix,
                wrapper_instance_id,
                wrapper_parent_pid,
                artifact_dir,
                run_artifact_dir,
                run_artifact_root,
                &handles,
                15000);
            nlohmann::json payload{
                {"ok", result.ok},
                {"launched_pid", result.launched_pid},
                {"error", result.error},
                {"process_handle", static_cast<unsigned long long>(
                    reinterpret_cast<uintptr_t>(handles.process))},
                {"job_handle", static_cast<unsigned long long>(
                    reinterpret_cast<uintptr_t>(handles.job))},
            };
            if (result.ok) {
                payload["instance_id"] = effectiveInstanceId(result.instance);
                payload["session_id"] = result.instance.session_id;
                payload["cmd_path"] = utf8PathStringLocal(result.instance.cmd_path);
                payload["resp_path"] = utf8PathStringLocal(result.instance.resp_path);
                payload["events_path"] = utf8PathStringLocal(result.instance.events_path);
                payload["pid"] = result.instance.pid;
            }
            promise->set_value(std::move(payload));
        } catch (...) {
            promise->set_value(nlohmann::json{
                {"ok", false},
                {"launched_pid", 0},
                {"error", "console runtime launch thread exception: " + describeCurrentException()},
                {"process_handle", 0ULL},
                {"job_handle", 0ULL},
            });
        }
    }).detach();
}

void AppWindow::pollConsoleRuntimeLaunch() {
    if (!console_wrapper_mode_ || !console_runtime_launch_inflight_ ||
        !console_runtime_launch_future_.valid()) {
        return;
    }

    if (console_runtime_launch_future_.wait_for(std::chrono::milliseconds(0)) !=
        std::future_status::ready) {
        return;
    }

    console_runtime_launch_inflight_ = false;
    const nlohmann::json result = console_runtime_launch_future_.get();
    if (!result.value("ok", false)) {
        HiddenConsoleLaunchHandles handles{
            reinterpret_cast<HANDLE>(static_cast<uintptr_t>(
                result.value("process_handle", 0ULL))),
            reinterpret_cast<HANDLE>(static_cast<uintptr_t>(
                result.value("job_handle", 0ULL))),
        };
        closeHiddenConsoleLaunchHandlesLocal(handles);
        console_runtime_launch_failed_ = true;
        const std::string error = result.value("error", std::string("unknown launch failure"));
        addChatLine(L"System",
                    L"Console runtime launch failed. The GUI stays in wrapper mode and cannot continue until the hidden runtime starts.\n" +
                        toWide(error),
                    kErrorColor);
        setStatusText(0, L"Console runtime launch failed");
        appendRunLogEvent("console_wrapper_launch_failed", error);
        startup_requests_completed_ = true;
        return;
    }

    console_runtime_pid_ = result.value("pid", 0u);
    console_runtime_process_handle_ = reinterpret_cast<HANDLE>(
        static_cast<uintptr_t>(result.value("process_handle", 0ULL)));
    console_runtime_job_handle_ = reinterpret_cast<HANDLE>(
        static_cast<uintptr_t>(result.value("job_handle", 0ULL)));
    console_runtime_instance_id_ = result.value("instance_id", std::string{});
    console_runtime_session_id_ = result.value("session_id", std::string{});
    console_runtime_cmd_path_ = std::filesystem::u8path(result.value("cmd_path", std::string{}));
    console_runtime_resp_path_ = std::filesystem::u8path(result.value("resp_path", std::string{}));
    console_runtime_events_path_ = std::filesystem::u8path(result.value("events_path", std::string{}));
    owns_console_runtime_ = true;
    console_runtime_connected_ = false;
    startup_initial_prompt_.clear();
    startup_follow_up_prompt_.clear();
    startup_follow_up_agent_id_.clear();
    setStatusText(0, L"Connecting to console runtime...");
    addChatLine(L"System",
                L"GUI connected to a hidden Team App console runtime.",
                kDimText);
    appendRunLogEvent("console_wrapper_launch_connected",
                      "pid=" + std::to_string(console_runtime_pid_));
    if (console_profile_sync_needed_on_connect_) {
        syncConsoleStartupProfileFromUi();
    }
    startup_requests_completed_ = trimCopy(pending_console_runtime_task_).empty();
    console_force_ui_apply_ = true;
    startConsoleInspectRequest();
    PostMessageW(hwnd_, WM_TIMER, IDT_OUTPUT_POLL, 0);
}

void AppWindow::reconnectConsoleRuntime(const std::string& reason) {
    if (!console_wrapper_mode_ || console_runtime_launch_inflight_) {
        return;
    }
    appendRunLogEvent("console_wrapper_reconnect_requested", reason);
    closeOwnedConsoleRuntime();
    console_runtime_launch_failed_ = false;
    initializeConsoleWrapperMode();
}

bool AppWindow::launchOwnedConsoleRuntime(std::string& error) {
    error.clear();
    const std::filesystem::path console_path = teamAppConsoleBinaryPathPortable();
    unsigned int launched_pid = 0;
    HiddenConsoleLaunchHandles handles;
    if (!launchHiddenTeamAppInstanceProcess(console_path,
                                            requested_restore_path_,
                                            startup_initial_prompt_,
                                            startup_follow_up_prompt_,
                                            startup_follow_up_agent_id_,
                                            console_runtime_child_prefix_,
                                            console_wrapper_instance_id_,
                                            currentProcessIdPortable(),
                                            artifact_dir_,
                                            run_artifact_dir_,
                                            defaultRunArtifactRootLocal(),
                                            &handles,
                                            &launched_pid,
                                            error)) {
        return false;
    }

    if (!attachConsoleRuntimeByPid(launched_pid, 15000, error)) {
        terminateProcessByPidLocal(launched_pid, 1000);
        closeHiddenConsoleLaunchHandlesLocal(handles);
        return false;
    }

    owns_console_runtime_ = true;
    console_runtime_connected_ = false;
    console_runtime_pid_ = launched_pid;
    console_runtime_process_handle_ = handles.process;
    console_runtime_job_handle_ = handles.job;
    startup_initial_prompt_.clear();
    startup_follow_up_prompt_.clear();
    startup_follow_up_agent_id_.clear();
    startup_requests_completed_ = trimCopy(pending_console_runtime_task_).empty();
    return true;
}

bool AppWindow::attachConsoleRuntimeByPid(unsigned int pid,
                                          unsigned long timeout_ms,
                                          std::string& error) {
    const unsigned long long deadline = GetTickCount64() + timeout_ms;
    while (GetTickCount64() < deadline) {
        for (const auto& instance : readActiveTeamAppInstances()) {
            if (instance.pid != pid) {
                continue;
            }
            console_runtime_pid_ = instance.pid;
            console_runtime_instance_id_ = effectiveInstanceId(instance);
            console_runtime_session_id_ = instance.session_id;
            console_runtime_cmd_path_ = instance.cmd_path;
            console_runtime_resp_path_ = instance.resp_path;
            console_runtime_events_path_ = instance.events_path;
            console_runtime_connected_ = false;
            return !console_runtime_cmd_path_.empty() &&
                   !console_runtime_resp_path_.empty();
        }
        Sleep(50);
    }

    error = "timed out waiting for the console runtime to publish automation endpoints";
    return false;
}

bool AppWindow::sendCommandToConsoleRuntime(const nlohmann::json& command_without_seq,
                                            unsigned long timeout_ms,
                                            nlohmann::json& response,
                                            std::string& error) const {
    if (!console_runtime_connected_ ||
        console_runtime_cmd_path_.empty() ||
        console_runtime_resp_path_.empty()) {
        error = "console runtime is not connected";
        return false;
    }
    if (console_runtime_pid_ != 0 && !isProcessRunningPortable(console_runtime_pid_)) {
        error = "console runtime is not connected";
        return false;
    }

    ActiveTeamAppInstance instance;
    instance.pid = console_runtime_pid_;
    instance.instance_id = console_runtime_instance_id_;
    instance.session_id = console_runtime_session_id_;
    instance.cmd_path = console_runtime_cmd_path_;
    instance.resp_path = console_runtime_resp_path_;
    instance.events_path = console_runtime_events_path_;
    if (!sendAutomationCommandToInstance(
            instance, command_without_seq, timeout_ms, response, error)) {
        if (console_runtime_pid_ != 0 && !isProcessRunningPortable(console_runtime_pid_)) {
            error = "console runtime is not connected";
        }
        return false;
    }
    return true;
}

void AppWindow::syncConsoleStartupProfileFromUi() {
    if (!console_wrapper_mode_) {
        return;
    }

    if (!console_runtime_connected_) {
        console_profile_sync_payload_ = currentToolbarProfilePayload();
        console_profile_sync_pending_ = true;
        console_profile_sync_needed_on_connect_ = true;
        return;
    }

    TeamRunMode run_mode = teamRunModeFromComboIndex(ComboBox_GetCurSel(team_mode_combo_));
    LaunchProfile profile = buildProfileFromToolbar(false);
    const std::string desired_profile_payload = currentToolbarProfilePayload();
    nlohmann::json command{
        {"cmd", "set_startup_profile"},
        {"team_mode", team_app::teamRunModeWireValue(run_mode)},
        {"launcher_preset", launchPresetName(profile.preset)},
        {"dangerous_mode", profile.dangerous_mode},
    };
    if (!trimCopy(profile.command).empty()) {
        command["command"] = profile.command;
    }
    if (!trimCopy(profile.model).empty()) {
        command["model"] = profile.model;
    }
    if (!trimCopy(profile.reasoning_effort).empty()) {
        command["reasoning_effort"] = profile.reasoning_effort;
    }

    int fenrus_index = fenrus_combo_ ? ComboBox_GetCurSel(fenrus_combo_) : 0;
    if (fenrus_index <= 0) {
        command["fenrus_launcher"] = "default";
    } else {
        command["fenrus_launcher"] = launchPresetName(presetFromComboIndex(fenrus_index - 1));
    }

    nlohmann::json response;
    std::string error;
    console_profile_sync_payload_ = desired_profile_payload;
    console_profile_sync_pending_ = true;
    console_profile_sync_needed_on_connect_ = false;
    console_last_profile_sync_retry_tick_ = static_cast<unsigned long long>(GetTickCount64());
    if (!sendCommandToConsoleRuntime(command, 5000, response, error) ||
        response.value("status", std::string{}) != "ok") {
        const bool transient_write_failure =
            error == "failed to write temp command file" ||
            error == "console runtime is not connected";
        if (transient_write_failure) {
            console_profile_sync_needed_on_connect_ = true;
            return;
        }
        console_profile_sync_pending_ = false;
        console_profile_sync_payload_.clear();
        console_last_profile_sync_retry_tick_ = 0;
        addChatLine(L"System",
                    L"Failed to update console runtime startup profile.\n" +
                        toWide(error.empty() ? response.value("msg", std::string("unknown error")) : error),
                    kErrorColor);
    } else {
        console_last_profile_sync_retry_tick_ = 0;
        console_force_ui_apply_ = true;
    }
}

void AppWindow::closeOwnedConsoleRuntime() {
    stopSingleAgentTerminalMirror();
    if (!owns_console_runtime_ || console_runtime_pid_ == 0) {
        HiddenConsoleLaunchHandles handles{
            console_runtime_process_handle_,
            console_runtime_job_handle_,
        };
        closeHiddenConsoleLaunchHandlesLocal(handles);
        console_runtime_process_handle_ = nullptr;
        console_runtime_job_handle_ = nullptr;
        return;
    }

    nlohmann::json response;
    std::string error;
    (void)sendCommandToConsoleRuntime(
        nlohmann::json{{"cmd", "ui_invoke"}, {"action", "close_app"}},
        3000,
        response,
        error);

    const unsigned long long deadline = GetTickCount64() + 3000;
    while (GetTickCount64() < deadline) {
        if (!isProcessRunningPortable(console_runtime_pid_)) {
            break;
        }
        Sleep(50);
    }

    if (isProcessRunningPortable(console_runtime_pid_)) {
        if (console_runtime_process_handle_) {
            TerminateProcess(console_runtime_process_handle_, 0);
            WaitForSingleObject(console_runtime_process_handle_, 1000);
        } else {
            terminateProcessByPidLocal(console_runtime_pid_, 1000);
        }
    }

    HiddenConsoleLaunchHandles handles{
        console_runtime_process_handle_,
        console_runtime_job_handle_,
    };
    closeHiddenConsoleLaunchHandlesLocal(handles);
    console_runtime_process_handle_ = nullptr;
    console_runtime_job_handle_ = nullptr;

    owns_console_runtime_ = false;
    console_runtime_connected_ = false;
    console_runtime_pid_ = 0;
}
