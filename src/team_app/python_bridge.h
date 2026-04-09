#pragma once

#include <chrono>
#include <filesystem>
#include <string>
#include <string_view>
#include <thread>
#include <vector>

#ifdef _WIN32
#include <windows.h>

#include "win_cmdline.h"
#else
#include <cerrno>
#include <csignal>
#include <cstring>
#include <sys/types.h>
#include <sys/wait.h>
#include <unistd.h>
#endif

namespace team_app {

struct PythonBridgeResult {
    bool success = false;
    std::string stdout_output;
    std::string stderr_output;
    int exit_code = -1;
    bool timed_out = false;
    std::string command_preview;
};

namespace python_bridge_detail {

inline std::filesystem::path resolveWorkingDir(const std::filesystem::path& cwd) {
    if (cwd.empty() || cwd == std::filesystem::path(".")) {
        return std::filesystem::current_path();
    }
    return std::filesystem::absolute(cwd);
}

inline std::string quotePreviewArg(std::string_view text) {
    if (text.empty()) {
        return "\"\"";
    }
    if (text.find_first_of(" \t\n\r\"") == std::string_view::npos) {
        return std::string(text);
    }
    std::string quoted;
    quoted.reserve(text.size() + 8);
    quoted.push_back('"');
    for (char ch : text) {
        if (ch == '\\' || ch == '"') {
            quoted.push_back('\\');
        }
        quoted.push_back(ch);
    }
    quoted.push_back('"');
    return quoted;
}

inline std::string joinPreviewArgs(const std::vector<std::string>& args) {
    std::string joined;
    for (size_t i = 0; i < args.size(); ++i) {
        if (i != 0) {
            joined.push_back(' ');
        }
        joined += quotePreviewArg(args[i]);
    }
    return joined;
}

#ifdef _WIN32

inline std::wstring utf8ToWide(const std::string& text) {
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

inline void closeHandleIfValid(HANDLE handle) {
    if (handle) {
        CloseHandle(handle);
    }
}

inline bool writeAll(HANDLE handle, std::string_view data) {
    const char* cursor = data.data();
    size_t remaining = data.size();
    while (remaining > 0) {
        DWORD chunk = remaining > static_cast<size_t>(0x7fffffff)
            ? static_cast<DWORD>(0x7fffffff)
            : static_cast<DWORD>(remaining);
        DWORD written = 0;
        if (!WriteFile(handle, cursor, chunk, &written, nullptr)) {
            return false;
        }
        cursor += written;
        remaining -= written;
    }
    return true;
}

inline void readPipeFully(HANDLE handle, std::string& sink) {
    char buffer[4096];
    DWORD read = 0;
    while (ReadFile(handle, buffer, static_cast<DWORD>(sizeof(buffer)), &read, nullptr) && read != 0) {
        sink.append(buffer, buffer + read);
    }
    CloseHandle(handle);
}

#else

inline bool writeAll(int fd, std::string_view data) {
    const char* cursor = data.data();
    size_t remaining = data.size();
    while (remaining > 0) {
        ssize_t written = write(fd, cursor, remaining);
        if (written < 0) {
            if (errno == EINTR) {
                continue;
            }
            return false;
        }
        cursor += written;
        remaining -= static_cast<size_t>(written);
    }
    return true;
}

inline void readPipeFully(int fd, std::string& sink) {
    char buffer[4096];
    while (true) {
        ssize_t read_count = read(fd, buffer, sizeof(buffer));
        if (read_count > 0) {
            sink.append(buffer, buffer + read_count);
            continue;
        }
        if (read_count < 0 && errno == EINTR) {
            continue;
        }
        break;
    }
    close(fd);
}

#endif

} // namespace python_bridge_detail

inline PythonBridgeResult runPythonScript(const std::filesystem::path& script_path,
                                          std::string_view json_input,
                                          int timeout_ms,
                                          const std::filesystem::path& cwd = {}) {
    PythonBridgeResult result;

    try {
        const auto working_dir = python_bridge_detail::resolveWorkingDir(cwd);
        auto resolved_script = script_path;
        if (resolved_script.is_relative()) {
            resolved_script = std::filesystem::absolute(working_dir / resolved_script);
        }

        const std::vector<std::string> command_args = {
            "python",
            resolved_script.string(),
        };

#ifdef _WIN32
        result.command_preview = joinWindowsCommandArgsForCreateProcess(command_args);

        SECURITY_ATTRIBUTES sa{ sizeof(sa), nullptr, TRUE };
        HANDLE stdin_read = nullptr;
        HANDLE stdin_write = nullptr;
        HANDLE stdout_read = nullptr;
        HANDLE stdout_write = nullptr;
        HANDLE stderr_read = nullptr;
        HANDLE stderr_write = nullptr;

        if (!CreatePipe(&stdin_read, &stdin_write, &sa, 0) ||
            !CreatePipe(&stdout_read, &stdout_write, &sa, 0) ||
            !CreatePipe(&stderr_read, &stderr_write, &sa, 0)) {
            python_bridge_detail::closeHandleIfValid(stdin_read);
            python_bridge_detail::closeHandleIfValid(stdin_write);
            python_bridge_detail::closeHandleIfValid(stdout_read);
            python_bridge_detail::closeHandleIfValid(stdout_write);
            python_bridge_detail::closeHandleIfValid(stderr_read);
            python_bridge_detail::closeHandleIfValid(stderr_write);
            return result;
        }

        SetHandleInformation(stdin_write, HANDLE_FLAG_INHERIT, 0);
        SetHandleInformation(stdout_read, HANDLE_FLAG_INHERIT, 0);
        SetHandleInformation(stderr_read, HANDLE_FLAG_INHERIT, 0);

        STARTUPINFOW si{};
        si.cb = sizeof(si);
        si.dwFlags = STARTF_USESTDHANDLES | STARTF_USESHOWWINDOW;
        si.hStdInput = stdin_read;
        si.hStdOutput = stdout_write;
        si.hStdError = stderr_write;
        si.wShowWindow = SW_HIDE;

        PROCESS_INFORMATION pi{};
        std::wstring command_line = python_bridge_detail::utf8ToWide(result.command_preview);
        std::wstring cwd_wide = python_bridge_detail::utf8ToWide(working_dir.string());
        BOOL created = CreateProcessW(
            nullptr,
            command_line.empty() ? nullptr : command_line.data(),
            nullptr,
            nullptr,
            TRUE,
            CREATE_NO_WINDOW,
            nullptr,
            cwd_wide.empty() ? nullptr : cwd_wide.c_str(),
            &si,
            &pi);

        CloseHandle(stdin_read);
        CloseHandle(stdout_write);
        CloseHandle(stderr_write);

        if (!created) {
            CloseHandle(stdin_write);
            CloseHandle(stdout_read);
            CloseHandle(stderr_read);
            return result;
        }

        std::thread stdout_thread(python_bridge_detail::readPipeFully, stdout_read, std::ref(result.stdout_output));
        std::thread stderr_thread(python_bridge_detail::readPipeFully, stderr_read, std::ref(result.stderr_output));

        python_bridge_detail::writeAll(stdin_write, json_input);
        CloseHandle(stdin_write);

        DWORD wait_result = WaitForSingleObject(pi.hProcess, timeout_ms > 0 ? static_cast<DWORD>(timeout_ms) : INFINITE);
        if (wait_result == WAIT_TIMEOUT) {
            result.timed_out = true;
            TerminateProcess(pi.hProcess, 1);
            WaitForSingleObject(pi.hProcess, 1000);
        }

        DWORD exit_code = 1;
        GetExitCodeProcess(pi.hProcess, &exit_code);
        result.exit_code = static_cast<int>(exit_code);

        CloseHandle(pi.hProcess);
        CloseHandle(pi.hThread);

        stdout_thread.join();
        stderr_thread.join();
#else
        result.command_preview = python_bridge_detail::joinPreviewArgs(command_args);

        int stdin_pipe[2]{ -1, -1 };
        int stdout_pipe[2]{ -1, -1 };
        int stderr_pipe[2]{ -1, -1 };
        if (pipe(stdin_pipe) != 0 || pipe(stdout_pipe) != 0 || pipe(stderr_pipe) != 0) {
            if (stdin_pipe[0] != -1) close(stdin_pipe[0]);
            if (stdin_pipe[1] != -1) close(stdin_pipe[1]);
            if (stdout_pipe[0] != -1) close(stdout_pipe[0]);
            if (stdout_pipe[1] != -1) close(stdout_pipe[1]);
            if (stderr_pipe[0] != -1) close(stderr_pipe[0]);
            if (stderr_pipe[1] != -1) close(stderr_pipe[1]);
            return result;
        }

        pid_t child = fork();
        if (child == -1) {
            close(stdin_pipe[0]);
            close(stdin_pipe[1]);
            close(stdout_pipe[0]);
            close(stdout_pipe[1]);
            close(stderr_pipe[0]);
            close(stderr_pipe[1]);
            return result;
        }

        if (child == 0) {
            dup2(stdin_pipe[0], STDIN_FILENO);
            dup2(stdout_pipe[1], STDOUT_FILENO);
            dup2(stderr_pipe[1], STDERR_FILENO);

            close(stdin_pipe[0]);
            close(stdin_pipe[1]);
            close(stdout_pipe[0]);
            close(stdout_pipe[1]);
            close(stderr_pipe[0]);
            close(stderr_pipe[1]);

            if (!working_dir.empty()) {
                chdir(working_dir.c_str());
            }

            const std::string python_exec = "python";
            const std::string script_utf8 = resolved_script.string();
            char* argv[] = {
                const_cast<char*>(python_exec.c_str()),
                const_cast<char*>(script_utf8.c_str()),
                nullptr,
            };
            execvp(python_exec.c_str(), argv);
            _exit(127);
        }

        close(stdin_pipe[0]);
        close(stdout_pipe[1]);
        close(stderr_pipe[1]);

        std::thread stdout_thread(python_bridge_detail::readPipeFully, stdout_pipe[0], std::ref(result.stdout_output));
        std::thread stderr_thread(python_bridge_detail::readPipeFully, stderr_pipe[0], std::ref(result.stderr_output));

        python_bridge_detail::writeAll(stdin_pipe[1], json_input);
        close(stdin_pipe[1]);

        int wait_status = 0;
        const auto deadline = std::chrono::steady_clock::now() + std::chrono::milliseconds(timeout_ms > 0 ? timeout_ms : 0);
        while (true) {
            pid_t wait_result = waitpid(child, &wait_status, WNOHANG);
            if (wait_result == child) {
                break;
            }
            if (wait_result == -1) {
                wait_status = 1;
                break;
            }
            if (timeout_ms > 0 && std::chrono::steady_clock::now() >= deadline) {
                result.timed_out = true;
                kill(child, SIGKILL);
                waitpid(child, &wait_status, 0);
                break;
            }
            std::this_thread::sleep_for(std::chrono::milliseconds(10));
        }

        if (WIFEXITED(wait_status)) {
            result.exit_code = WEXITSTATUS(wait_status);
        } else if (WIFSIGNALED(wait_status)) {
            result.exit_code = 128 + WTERMSIG(wait_status);
        } else {
            result.exit_code = 1;
        }

        stdout_thread.join();
        stderr_thread.join();
#endif

        result.success = !result.timed_out && result.exit_code == 0;
        return result;
    } catch (const std::exception& ex) {
        result.stderr_output = ex.what();
        return result;
    }
}

} // namespace team_app
