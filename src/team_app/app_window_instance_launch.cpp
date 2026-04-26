#include "app_window.h"

#include "platform_utils.h"
#include "win_cmdline.h"

#include <windows.h>

#include <filesystem>
#include <string>
#include <string_view>
#include <vector>

using namespace team_app;

namespace {

using team_app::trimCopy;

std::string jsonStringFieldLocal(const nlohmann::json& payload,
                                 std::initializer_list<std::string_view> keys) {
    if (!payload.is_object()) {
        return {};
    }
    for (std::string_view key : keys) {
        auto it = payload.find(std::string(key));
        if (it != payload.end() && it->is_string()) {
            return trimCopy(it->get<std::string>());
        }
    }
    return {};
}

bool launchTeamAppInstanceProcessLocal(const std::filesystem::path& executable_path,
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

} // namespace

bool AppWindow::launchInstanceForAutomation(const nlohmann::json& request,
                                            nlohmann::json& response_payload,
                                            std::string& error_code,
                                            std::string& error_message) {
    response_payload = nlohmann::json::object();
    error_code.clear();
    error_message.clear();

    std::string restore_utf8 =
        jsonStringFieldLocal(request, {"restore_path", "path", "restore"});
    std::string startup_task =
        jsonStringFieldLocal(request, {"startup_task", "initial_prompt", "task"});
    std::string startup_follow_up =
        jsonStringFieldLocal(request, {"startup_follow_up", "follow_up"});
    std::string startup_follow_up_agent = jsonStringFieldLocal(
        request,
        {"startup_follow_up_agent", "follow_up_agent", "target_agent_id", "agent_id"});

    if (request.contains("args")) {
        const auto& args = request["args"];
        if (args.is_object()) {
            if (restore_utf8.empty()) {
                restore_utf8 =
                    jsonStringFieldLocal(args, {"restore_path", "path", "restore"});
            }
            if (startup_task.empty()) {
                startup_task =
                    jsonStringFieldLocal(args, {"startup_task", "initial_prompt", "task"});
            }
            if (startup_follow_up.empty()) {
                startup_follow_up =
                    jsonStringFieldLocal(args, {"startup_follow_up", "follow_up"});
            }
            if (startup_follow_up_agent.empty()) {
                startup_follow_up_agent =
                    jsonStringFieldLocal(args,
                                         {"startup_follow_up_agent",
                                          "follow_up_agent",
                                          "target_agent_id",
                                          "agent_id"});
            }
        } else if (args.is_array()) {
            const auto consume_arg_value = [&](std::size_t& index) -> std::string {
                if (index + 1 >= args.size() || !args[index + 1].is_string()) {
                    return {};
                }
                ++index;
                return trimCopy(args[index].get<std::string>());
            };
            for (std::size_t i = 0; i < args.size(); ++i) {
                if (!args[i].is_string()) {
                    continue;
                }
                const std::string token = trimCopy(args[i].get<std::string>());
                if (token == "--restore-run" && restore_utf8.empty()) {
                    restore_utf8 = consume_arg_value(i);
                } else if (token == "--startup-task" && startup_task.empty()) {
                    startup_task = consume_arg_value(i);
                } else if (token == "--startup-follow-up" &&
                           startup_follow_up.empty()) {
                    startup_follow_up = consume_arg_value(i);
                } else if (token == "--startup-follow-up-agent" &&
                           startup_follow_up_agent.empty()) {
                    startup_follow_up_agent = consume_arg_value(i);
                }
            }
        } else {
            error_code = "invalid_request";
            error_message = "args must be an object or array";
            return false;
        }
    }

    const std::filesystem::path restore_path =
        trimCopy(restore_utf8).empty()
            ? std::filesystem::path{}
            : std::filesystem::u8path(trimCopy(restore_utf8));

    unsigned int launched_pid = 0;
    std::string launch_error;
    if (!launchTeamAppInstanceProcessLocal(teamAppConsoleBinaryPathPortable(),
                                           restore_path,
                                           startup_task,
                                           startup_follow_up,
                                           startup_follow_up_agent,
                                           &launched_pid,
                                           launch_error)) {
        error_code = "launch_failed";
        error_message =
            launch_error.empty() ? "failed to launch Team App instance" : launch_error;
        return false;
    }

    appendRunLogEvent(
        "instance_launch_requested",
        "pid=" + std::to_string(launched_pid) +
            (restore_path.empty() ? std::string{}
                                  : " | restore=" + wideToUtf8Portable(restore_path.wstring())));

    response_payload["pid"] = launched_pid;
    response_payload["launched"] = true;
    if (!restore_path.empty()) {
        response_payload["restore_path"] = wideToUtf8Portable(restore_path.wstring());
    }
    if (!trimCopy(startup_task).empty()) {
        response_payload["startup_task_chars"] = startup_task.size();
    }
    if (!trimCopy(startup_follow_up).empty()) {
        response_payload["startup_follow_up_chars"] = startup_follow_up.size();
    }
    if (!trimCopy(startup_follow_up_agent).empty()) {
        response_payload["startup_follow_up_agent"] = startup_follow_up_agent;
    }
    const std::string requested_prefix =
        jsonStringFieldLocal(request, {"automation_prefix"});
    if (!requested_prefix.empty()) {
        response_payload["automation_prefix_applied"] = false;
        response_payload["automation_prefix_note"] =
            "runtime launch path does not override automation prefix via request";
    }
    return true;
}
