#define NOMINMAX
#define WIN32_LEAN_AND_MEAN

#include "tools/subprocess_runner.h"

#include <algorithm>
#include <array>
#include <cctype>
#include <chrono>
#include <format>
#include <string_view>

#ifdef _WIN32
#include <windows.h>
#else
#include <cstdio>
#endif

namespace wizard::tools {

namespace {

std::string quoteArgument(std::string_view arg) {
    if (arg.empty()) return "\"\"";

    bool needs_quotes = false;
    for (char c : arg) {
        if (std::isspace(static_cast<unsigned char>(c)) || c == '"') {
            needs_quotes = true;
            break;
        }
    }
    if (!needs_quotes) return std::string(arg);

    std::string quoted;
    quoted.push_back('"');

    size_t backslashes = 0;
    for (char c : arg) {
        if (c == '\\') {
            backslashes++;
            continue;
        }
        if (c == '"') {
            quoted.append(backslashes * 2 + 1, '\\');
            quoted.push_back('"');
            backslashes = 0;
            continue;
        }
        quoted.append(backslashes, '\\');
        backslashes = 0;
        quoted.push_back(c);
    }

    quoted.append(backslashes * 2, '\\');
    quoted.push_back('"');
    return quoted;
}

std::string renderCommandLine(const std::string& command,
                              const std::vector<std::string>& args) {
    std::string command_line = quoteArgument(command);
    for (const auto& arg : args) {
        command_line += ' ';
        command_line += quoteArgument(arg);
    }
    return command_line;
}

void appendOutput(std::string& output,
                  std::string_view chunk,
                  size_t max_output_bytes,
                  bool& truncated) {
    if (truncated || max_output_bytes == 0) return;

    if (output.size() + chunk.size() <= max_output_bytes) {
        output.append(chunk);
        return;
    }

    size_t remaining = max_output_bytes > output.size()
        ? max_output_bytes - output.size()
        : 0;
    output.append(chunk.substr(0, remaining));
    output += "\n... [output truncated]";
    truncated = true;
}

} // anonymous namespace

std::expected<SubprocessResult, std::string> runSubprocess(
    const std::string& command,
    const std::vector<std::string>& args,
    const std::filesystem::path& working_directory,
    int timeout_seconds,
    size_t max_output_bytes) {

    if (command.empty()) {
        return std::unexpected("command is required");
    }

    SubprocessResult result;
    result.command_line = renderCommandLine(command, args);

#ifdef _WIN32
    SECURITY_ATTRIBUTES sa = {};
    sa.nLength = sizeof(sa);
    sa.bInheritHandle = TRUE;

    HANDLE read_pipe = nullptr;
    HANDLE write_pipe = nullptr;
    if (!CreatePipe(&read_pipe, &write_pipe, &sa, 0)) {
        return std::unexpected("Failed to create subprocess pipe");
    }
    SetHandleInformation(read_pipe, HANDLE_FLAG_INHERIT, 0);

    HANDLE stdin_handle = CreateFileA(
        "NUL",
        GENERIC_READ,
        FILE_SHARE_READ | FILE_SHARE_WRITE,
        &sa,
        OPEN_EXISTING,
        FILE_ATTRIBUTE_NORMAL,
        nullptr);
    if (stdin_handle == INVALID_HANDLE_VALUE) {
        CloseHandle(read_pipe);
        CloseHandle(write_pipe);
        return std::unexpected("Failed to open NUL for subprocess stdin");
    }

    STARTUPINFOA si = {};
    si.cb = sizeof(si);
    si.dwFlags = STARTF_USESTDHANDLES;
    si.hStdInput = stdin_handle;
    si.hStdOutput = write_pipe;
    si.hStdError = write_pipe;

    PROCESS_INFORMATION pi = {};
    std::string working_dir_str = working_directory.empty()
        ? std::string()
        : working_directory.string();
    std::string command_line = result.command_line;

    BOOL ok = CreateProcessA(
        nullptr,
        command_line.data(),
        nullptr,
        nullptr,
        TRUE,
        CREATE_NO_WINDOW,
        nullptr,
        working_dir_str.empty() ? nullptr : working_dir_str.c_str(),
        &si,
        &pi
    );

    CloseHandle(write_pipe);
    write_pipe = nullptr;

    if (!ok) {
        CloseHandle(stdin_handle);
        CloseHandle(read_pipe);
        return std::unexpected(std::format(
            "Failed to spawn process '{}' (error={})",
            command, GetLastError()));
    }

    bool timed_out = false;
    bool truncated = false;
    auto deadline = std::chrono::steady_clock::now() +
        std::chrono::seconds(std::max(timeout_seconds, 1));
    std::array<char, 4096> buffer = {};

    for (;;) {
        DWORD available = 0;
        if (PeekNamedPipe(read_pipe, nullptr, 0, nullptr, &available, nullptr) && available > 0) {
            while (available > 0) {
                DWORD to_read = std::min<DWORD>(available, static_cast<DWORD>(buffer.size()));
                DWORD bytes_read = 0;
                if (!ReadFile(read_pipe, buffer.data(), to_read, &bytes_read, nullptr) ||
                    bytes_read == 0) {
                    break;
                }
                appendOutput(result.output,
                             std::string_view(buffer.data(), bytes_read),
                             max_output_bytes,
                             truncated);
                available -= bytes_read;
            }
        }

        DWORD wait_result = WaitForSingleObject(pi.hProcess, 20);
        if (wait_result == WAIT_OBJECT_0) {
            DWORD trailing = 0;
            while (PeekNamedPipe(read_pipe, nullptr, 0, nullptr, &trailing, nullptr) &&
                   trailing > 0) {
                DWORD to_read = std::min<DWORD>(trailing, static_cast<DWORD>(buffer.size()));
                DWORD bytes_read = 0;
                if (!ReadFile(read_pipe, buffer.data(), to_read, &bytes_read, nullptr) ||
                    bytes_read == 0) {
                    break;
                }
                appendOutput(result.output,
                             std::string_view(buffer.data(), bytes_read),
                             max_output_bytes,
                             truncated);
                trailing -= bytes_read;
            }
            break;
        }

        if (!timed_out && std::chrono::steady_clock::now() >= deadline) {
            TerminateProcess(pi.hProcess, 124);
            timed_out = true;
        }
    }

    DWORD exit_code = 0;
    GetExitCodeProcess(pi.hProcess, &exit_code);
    result.exit_code = static_cast<int>(exit_code);
    result.timed_out = timed_out;

    CloseHandle(pi.hProcess);
    CloseHandle(pi.hThread);
    CloseHandle(stdin_handle);
    CloseHandle(read_pipe);
    return result;
#else
    std::string shell_command = result.command_line + " 2>&1";
    if (!working_directory.empty()) {
        shell_command = std::format("cd {} && {}", quoteArgument(working_directory.string()), shell_command);
    }

    FILE* pipe = popen(shell_command.c_str(), "r");
    if (!pipe) {
        return std::unexpected("Failed to spawn process");
    }

    bool truncated = false;
    std::array<char, 4096> buffer = {};
    while (fgets(buffer.data(), static_cast<int>(buffer.size()), pipe) != nullptr) {
        appendOutput(result.output, buffer.data(), max_output_bytes, truncated);
    }

    int status = pclose(pipe);
    result.exit_code = status;
    return result;
#endif
}

} // namespace wizard::tools
