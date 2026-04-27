#include "app_window.h"

#include "resources.h"

#include <windows.h>

#include <filesystem>
#include <fstream>
#include <string>

using namespace team_app;

void AppWindow::scheduleSelfRebuild() {
    std::filesystem::path repo_root = resolveRepoRoot();
    if (repo_root.empty()) {
        addChatLine(L"System", L"Self-rebuild failed: could not locate the Wizard Erasmus repo root.", kErrorColor);
        return;
    }

    // Persist session state so the relaunched app can resume the current run.
    persistRestorableSessionState(true);
    std::filesystem::path state_path = restore_state_path_;
    if (state_path.empty() || !std::filesystem::exists(state_path)) {
        addChatLine(L"System", L"Self-rebuild failed: could not save session state.", kErrorColor);
        return;
    }

    std::filesystem::path exe_path = std::filesystem::path(repo_root) / "build" / "wizard_team_app.exe";
    std::filesystem::path prev_exe = exe_path;
    prev_exe.replace_extension(".prev.exe");
    std::filesystem::path build_log = repo_root / "build" / "self_rebuild.log";
    std::filesystem::path script_path = repo_root / "build" / "self_rebuild.cmd";

    DWORD our_pid = GetCurrentProcessId();
    std::ofstream script(script_path, std::ios::binary | std::ios::trunc);
    if (!script) {
        addChatLine(L"System", L"Self-rebuild failed: could not write rebuild script.", kErrorColor);
        return;
    }
    script
        << "@echo off\r\n"
        << "echo Wizard Team App self-rebuild starting...\r\n"
        << "echo Waiting for PID " << our_pid << " to exit...\r\n"
        << ":wait\r\n"
        << "tasklist /FI \"PID eq " << our_pid << "\" 2>NUL | find /I \"" << our_pid << "\" >NUL\r\n"
        << "if not errorlevel 1 (\r\n"
        << "    timeout /t 1 /nobreak >NUL\r\n"
        << "    goto wait\r\n"
        << ")\r\n"
        << "echo Process exited. Backing up current exe...\r\n"
        << "if exist \"" << exe_path.string() << "\" (\r\n"
        << "    copy /Y \"" << exe_path.string() << "\" \"" << prev_exe.string() << "\" >NUL 2>&1\r\n"
        << ")\r\n"
        << "echo Building...\r\n"
        << "cd /d \"" << repo_root.string() << "\"\r\n"
        << "cmake --build build --target wizard_team_app_console > \"" << build_log.string() << "\" 2>&1\r\n"
        << "if errorlevel 1 goto build_failed\r\n"
        << "cmake --build build --target wizard_team_app >> \"" << build_log.string() << "\" 2>&1\r\n"
        << "if errorlevel 1 goto build_failed\r\n"
        << "goto build_ok\r\n"
        << ":build_failed\r\n"
        << "if errorlevel 1 (\r\n"
        << "    echo Build FAILED. Relaunching previous build...\r\n"
        << "    if exist \"" << prev_exe.string() << "\" (\r\n"
        << "        start \"\" \"" << prev_exe.string() << "\" --restore-run \"" << state_path.string() << "\" --build-failed \"" << build_log.string() << "\"\r\n"
        << "    ) else (\r\n"
        << "        start \"\" \"" << exe_path.string() << "\" --restore-run \"" << state_path.string() << "\" --build-failed \"" << build_log.string() << "\"\r\n"
        << "    )\r\n"
        << "    exit /b 1\r\n"
        << ")\r\n"
        << ":build_ok\r\n"
        << "echo Build succeeded. Launching new build...\r\n"
        << "start \"\" \"" << exe_path.string() << "\" --restore-run \"" << state_path.string() << "\"\r\n";
    script.close();

    addChatLine(L"System", L"Self-rebuild scheduled. Saving session and exiting for rebuild...", kAccent);
    appendRunLogEvent("self_rebuild", "script=" + script_path.string());

    STARTUPINFOW si{};
    si.cb = sizeof(si);
    si.dwFlags = STARTF_USESHOWWINDOW;
    si.wShowWindow = SW_MINIMIZE;
    PROCESS_INFORMATION pi{};
    std::wstring cmd = L"cmd.exe /c \"" + script_path.wstring() + L"\"";
    if (CreateProcessW(nullptr, cmd.data(), nullptr, nullptr, FALSE,
                       CREATE_NEW_PROCESS_GROUP | DETACHED_PROCESS,
                       nullptr, repo_root.wstring().c_str(), &si, &pi)) {
        CloseHandle(pi.hThread);
        CloseHandle(pi.hProcess);
    } else {
        addChatLine(L"System", L"Self-rebuild failed: could not launch rebuild script.", kErrorColor);
        return;
    }

    noteShutdownReason("self_rebuild");
    PostMessageW(hwnd_, WM_CLOSE, 0, 0);
}

void AppWindow::scheduleRebuildAllInstances() {
    std::filesystem::path repo_root = resolveRepoRoot();
    if (repo_root.empty()) {
        addChatLine(L"System", L"Rebuild-all failed: could not locate the Wizard Erasmus repo root.", kErrorColor);
        return;
    }

    const std::filesystem::path script_path = repo_root / "build_team_app.bat";
    if (!std::filesystem::exists(script_path)) {
        addChatLine(L"System", L"Rebuild-all failed: build_team_app.bat is missing.", kErrorColor);
        return;
    }

    addChatLine(
        L"System",
        L"Rebuild-all scheduled. Running Team App windows will close, rebuild, and restore automatically.",
        kAccent);
    appendRunLogEvent("rebuild_all_instances", "script=" + script_path.string());

    STARTUPINFOW si{};
    si.cb = sizeof(si);
    si.dwFlags = STARTF_USESHOWWINDOW;
    si.wShowWindow = SW_MINIMIZE;
    PROCESS_INFORMATION pi{};
    std::wstring cmd = L"cmd.exe /c \"" + script_path.wstring() + L" --startup-delay-ms 750\"";
    if (CreateProcessW(nullptr, cmd.data(), nullptr, nullptr, FALSE,
                       CREATE_NEW_PROCESS_GROUP | DETACHED_PROCESS,
                       nullptr, repo_root.wstring().c_str(), &si, &pi)) {
        CloseHandle(pi.hThread);
        CloseHandle(pi.hProcess);
        return;
    }

    addChatLine(L"System", L"Rebuild-all failed: could not launch rebuild script.", kErrorColor);
}
