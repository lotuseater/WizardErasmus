#include <windows.h>
#include <shellapi.h>
#include <dbghelp.h>
#include "app_window.h"
#include "launch_args.h"
#include "platform_utils.h"

#include <cstdlib>
#include <filesystem>
#include <fstream>
#include <string>
#include <exception>
#include <vector>

#pragma comment(lib, "dbghelp.lib")

namespace {

void writeFatalLog(const std::string& message) {
    const char* run_dir = std::getenv("WIZARD_TEAM_APP_RUN_ARTIFACT_DIR");
    if (!run_dir || !*run_dir) {
        return;
    }
    std::error_code ec;
    const std::filesystem::path root = std::filesystem::u8path(run_dir);
    std::filesystem::create_directories(root, ec);
    std::ofstream out(root / "fatal_error.txt", std::ios::out | std::ios::trunc);
    if (!out) {
        return;
    }
    out << message << "\n";
}

} // namespace

// Write a minidump so post-mortem debugging is possible.
static LONG WINAPI unhandledExceptionFilter(EXCEPTION_POINTERS* ep) {
    wchar_t dump_path[MAX_PATH]{};
    GetTempPathW(MAX_PATH, dump_path);
    wcscat_s(dump_path, L"wizard_team_app_crash.dmp");

    HANDLE file = CreateFileW(dump_path, GENERIC_WRITE, 0, nullptr,
                              CREATE_ALWAYS, FILE_ATTRIBUTE_NORMAL, nullptr);
    if (file != INVALID_HANDLE_VALUE) {
        MINIDUMP_EXCEPTION_INFORMATION mei{};
        mei.ThreadId = GetCurrentThreadId();
        mei.ExceptionPointers = ep;
        mei.ClientPointers = FALSE;
        MiniDumpWriteDump(GetCurrentProcess(), GetCurrentProcessId(), file,
                          MiniDumpWithDataSegs, &mei, nullptr, nullptr);
        CloseHandle(file);
    }

    std::wstring msg = L"Wizard Team App crashed unexpectedly.\n\n";
    if (ep && ep->ExceptionRecord) {
        wchar_t buf[256];
        _snwprintf_s(buf, _countof(buf), _TRUNCATE,
                     L"Exception code: 0x%08X\nAddress: 0x%p",
                     ep->ExceptionRecord->ExceptionCode,
                     ep->ExceptionRecord->ExceptionAddress);
        msg += buf;
    }
    msg += L"\n\nA crash dump was written to:\n";
    msg += dump_path;
    msg += L"\n\nPlease report this.";

    writeFatalLog("Unhandled exception filter triggered");
    MessageBoxW(nullptr, msg.c_str(), L"Wizard Team App - Crash", MB_OK | MB_ICONERROR);
    return EXCEPTION_EXECUTE_HANDLER;
}

// Called by std::terminate when a C++ exception escapes (the abort() the user saw).
static void terminateHandler() {
    // Try to get the current exception info for the message box.
    std::string what = "(no exception info)";
    try {
        auto eptr = std::current_exception();
        if (eptr) {
            std::rethrow_exception(eptr);
        }
    } catch (const std::exception& e) {
        what = e.what();
    } catch (...) {
        what = "(unknown non-std exception)";
    }

    std::wstring msg = L"Wizard Team App: std::terminate called.\n\n";
    msg += L"Exception: ";
    msg += std::wstring(what.begin(), what.end());
    msg += L"\n\nThis is the abort() crash. Please report this with the message above.";

    writeFatalLog(std::string("std::terminate: ") + what);
    MessageBoxW(nullptr, msg.c_str(), L"Wizard Team App - terminate()", MB_OK | MB_ICONERROR);

    // Fall through to the OS default (will generate the crash dump via SEH filter above).
    abort();
}

int WINAPI wWinMain(HINSTANCE hInstance, HINSTANCE, LPWSTR, int nCmdShow) {
    SetUnhandledExceptionFilter(unhandledExceptionFilter);
    std::set_terminate(terminateHandler);

    try {
        AppWindow app;
        int argc = 0;
        LPWSTR* argv = CommandLineToArgvW(GetCommandLineW(), &argc);
        if (argv) {
            std::vector<std::wstring_view> args;
            args.reserve(static_cast<std::size_t>(argc > 0 ? argc - 1 : 0));
            for (int i = 1; i < argc; ++i) {
                args.emplace_back(argv[i] ? argv[i] : L"");
            }
            const auto launch_args = team_app::parseTeamAppLaunchArguments(args);
            if (!launch_args.restore_run_path.empty()) {
                app.setRestoreRequestPath(launch_args.restore_run_path);
            }
            if (!launch_args.build_failed_log_path.empty()) {
                app.setBuildFailedLogPath(launch_args.build_failed_log_path);
            }

            std::wstring startup_task;
            std::wstring startup_follow_up;
            std::wstring startup_follow_up_agent;
            const auto consume_value = [&](std::size_t& index,
                                           std::wstring& out) {
                if (index + 1 >= args.size()) {
                    return;
                }
                std::wstring_view candidate = args[index + 1];
                if (candidate.rfind(L"--", 0) == 0) {
                    return;
                }
                out.assign(candidate);
                ++index;
            };
            for (std::size_t i = 0; i < args.size(); ++i) {
                const std::wstring_view current = args[i];
                if (current == L"--startup-task") {
                    consume_value(i, startup_task);
                    continue;
                }
                if (current == L"--startup-follow-up") {
                    consume_value(i, startup_follow_up);
                    continue;
                }
                if (current == L"--startup-follow-up-agent") {
                    consume_value(i, startup_follow_up_agent);
                    continue;
                }
            }
            if (!startup_task.empty()) {
                app.setStartupTask(team_app::wideToUtf8Portable(startup_task));
            }
            if (!startup_follow_up.empty()) {
                app.setStartupFollowUp(team_app::wideToUtf8Portable(startup_follow_up));
            }
            if (!startup_follow_up_agent.empty()) {
                app.setStartupFollowUpAgent(
                    team_app::wideToUtf8Portable(startup_follow_up_agent));
            }
            LocalFree(argv);
        }
        return app.run(hInstance, nCmdShow);
    } catch (const std::exception& e) {
        writeFatalLog(std::string("Unhandled exception: ") + e.what());
        std::wstring msg = L"Wizard Team App caught unhandled exception:\n\n";
        std::string what = e.what();
        msg += std::wstring(what.begin(), what.end());
        MessageBoxW(nullptr, msg.c_str(), L"Wizard Team App - Fatal Error",
                     MB_OK | MB_ICONERROR);
        return 1;
    } catch (...) {
        writeFatalLog("Unhandled unknown exception");
        MessageBoxW(nullptr, L"Wizard Team App caught unknown exception.",
                     L"Wizard Team App - Fatal Error", MB_OK | MB_ICONERROR);
        return 1;
    }
}
