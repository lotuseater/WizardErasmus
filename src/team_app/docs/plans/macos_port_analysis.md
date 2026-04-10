# macOS Port Analysis — Fenrus Review

Date: 2026-04-08

## Overview

Read-only supervision analysis of the macOS Team App port plan. Every source file
in `src/team_app/` has been inspected. No code was changed.

## File Disposition

| File | Lines | Disposition |
|------|-------|-------------|
| app_window.cpp | 11,882 | Split: ~5k shared orchestrator + ~6.8k Win32 UI (stays) |
| app_window.h | ~460 | Split: shared types/orchestrator + Win32 UI header |
| agent_process.cpp | 2,755 | Split: ~1.95k shared logic + ~800 Win32 process + ~500 new POSIX |
| agent_process.h | 247 | Split: shared types + platform-specific process header |
| terminal_buffer.cpp | 539 | Shared (fix COLORREF to uint32_t) |
| terminal_buffer.h | 96 | Shared (fix COLORREF to uint32_t) |
| terminal_control.cpp | 544 | Windows-only. macOS gets new AppKit terminal view |
| terminal_control.h | 63 | Windows-only |
| vtparse.h | 166 | Shared as-is (zero Win32 deps) |
| win_cmdline.h | 96 | Windows-only. buildCodexExecArgs partially reusable |
| main.cpp | 104 | Windows-only. macOS gets new main.mm |
| darktheme.h | 34 | Windows-only. macOS uses system dark mode |
| resources.h | 78 | Split: geometry/color constants shared, control IDs Win-only |

Python helpers (all platform-neutral, no changes needed):
- project_scanner.py, subworker_classifier.py, director_preprocessor.py
- local_llm.py, gemini_headless.py
- fake_agent.py, fake_codex_exec.py (test mocks)

## Win32 API Replacement Map

### Process Management
| Win32 | macOS |
|-------|-------|
| CreateProcessW | posix_spawn or fork/exec |
| WaitForSingleObject(hProcess) | waitpid(pid, &status, WNOHANG) |
| GetExitCodeProcess | WEXITSTATUS from waitpid |
| TerminateProcess | kill(pid, SIGTERM) then SIGKILL |
| GetCurrentProcessId | getpid() |

### Pseudo-Terminal
| Win32 | macOS |
|-------|-------|
| CreatePseudoConsole (ConPTY) | forkpty() from util.h |
| ResizePseudoConsole | ioctl(fd, TIOCSWINSZ, &ws) |

### Pipes and I/O
| Win32 | macOS |
|-------|-------|
| CreatePipe | pipe() |
| SetHandleInformation(HANDLE_FLAG_INHERIT) | fcntl(fd, F_SETFD, FD_CLOEXEC) |
| CreateFileW (redirection) | open() |
| ReadFile / WriteFile | read() / write() |
| CloseHandle | close() |

### Timing
| Win32 | macOS |
|-------|-------|
| GetTickCount64 (~30 calls) | clock_gettime(CLOCK_MONOTONIC) or mach_absolute_time() |

### Shell
| Win32 | macOS |
|-------|-------|
| cmd.exe /d /c wrapping | Direct execvp (no shell) or /bin/sh -c |
| quoteWindowsArgForCreateProcess | Not needed — POSIX execvp takes argv directly |

### Notification
| Win32 | macOS |
|-------|-------|
| PostMessage(notifyHwnd, WM_AGENT_OUTPUT) | dispatch_async(dispatch_get_main_queue()) |

## Architecture Split

### AppWindow Method Classification (81 total)

Pure UI (Win32-specific, Worker 3 rewrites): 22 methods
- onCreate, onSize, onCommand, onNotify, onTimer, onDestroy
- createToolbar, createTreeView, createSidebarArtStrip, createTabPanel, createStatusBar
- paintSidebarArt (339 lines of procedural pixel art), refreshContentZOrder
- showTab, refreshTree, syncTerminalTabs
- renderChatLine, reloadChatDisplay, renderSummaryView, ensureSummaryVisibleContent
- renderSelectedTerminalReadable, refreshTerminalPresentationVisibility

Pure Orchestration (platform-neutral, shareable): ~40 methods
- Phase management, worker lifecycle, completion reviews, oversight
- Prompt building (8+ methods), state queries (6+ methods)
- Directive parsing, recovery, state audit

Mixed (needs delegate extraction): ~19 methods

### Recommended Shared Interface

```cpp
struct TeamOrchestratorDelegate {
    virtual void onChatLine(const std::string& sender, const std::string& text,
                            uint32_t color, bool plan_related) = 0;
    virtual void onStatusUpdate(int part, const std::string& text) = 0;
    virtual void onAgentStatusChanged(const std::string& agent_id,
                                       const std::string& status) = 0;
    virtual void onTreeChanged() = 0;
    virtual void onTerminalTabsChanged() = 0;
    virtual void onPhaseChanged(int phase) = 0;
    virtual void onSummaryChanged() = 0;
    virtual ~TeamOrchestratorDelegate() = default;
};
```

### Shared Data Model

Only TWO shared structures use Win32 types:
1. ChatLine::color uses COLORREF -> change to uint32_t
2. TerminalStyle::fg/bg uses COLORREF -> change to uint32_t

Everything else (TreeAgent, WorkerSubplanState, CompletionReviewState, PendingResume,
RecentRestoreEntry, TokenMetrics, LaunchProfile) is already platform-neutral.

## Timer Architecture

| Timer | Interval | Purpose | macOS |
|-------|----------|---------|-------|
| IDT_OUTPUT_POLL | 100ms | Agent stdout poll, prompt drain, state transitions | NSTimer |
| IDT_AUTOMATION | 100ms | File-based IPC | NSTimer or merge with poll |
| IDT_TREE_REFRESH | 2000ms | Status bar, session persist, summary | NSTimer |
| IDT_OVERSIGHT | 30000ms | Director oversight | NSTimer |
| IDT_NETWORK | 5000ms | Connectivity, stall recovery, audit | NSTimer |
| IDT_SIDEBAR_ART | 450ms | Pixel art animation | NSTimer |
| IDT_DEFERRED_RESUME | one-shot 500ms | Post-restore agent resume | dispatch_after |

## Dependency Graph

macOS Team App depends on:
- nlohmann_json (vcpkg, cross-platform)
- AppKit/Cocoa (system framework)
- POSIX APIs (system)
- Shared team_app sources (vtparse.h, terminal_buffer, orchestrator, agent logic)

Does NOT depend on wizard_core, spdlog, yaml-cpp, httplib, OpenSSL, ixwebsocket,
sqlite3, or miniupnpc.

## Pre-Existing Plan Alignment

`src/team_app/docs/plans/02-mixed-language-and-maintainability-plan.md` Stage 4
("Split Workflow And Prompt Policy From The UI Shell") describes the exact same
orchestrator extraction needed for the macOS port. The port accelerates a
pre-existing refactoring goal.

## Visual Parity Specification

### Color Palette (from resources.h)
| Name | RGB | Usage |
|------|-----|-------|
| Background | (0, 0, 0) | Main window |
| Panel BG | (10, 10, 14) | Panels |
| Edit BG | (18, 18, 18) | Text inputs |
| Text | (0, 232, 232) | Cyan default |
| Dim text | (150, 150, 118) | Hints |
| Accent | (255, 253, 85) | Yellow headings |
| Label | (255, 0, 255) | Magenta labels |
| Border | (76, 76, 76) | Borders |
| Erasmus | (0, 232, 255) | Cyan |
| Fenrus | (255, 208, 70) | Gold |
| Erana | (255, 110, 220) | Pink |
| Worker | (160, 220, 160) | Soft green |
| Error | (255, 90, 90) | Red |
| User | (190, 196, 255) | Lavender |

### Geometry (from resources.h)
- Window: 1100 x 864
- Toolbar: 196px height
- Tree: 260px wide
- Sidebar art: 92 x 184
- Status bar: 30px height

### Font Mapping
| Windows | macOS |
|---------|-------|
| Segoe UI 10pt | SF Pro 10pt |
| Segoe UI 12pt bold | SF Pro 12pt bold |
| Cascadia Mono / Consolas 10pt | SF Mono / Menlo 10pt |

### AppKit Control Mapping
| Windows | AppKit |
|---------|--------|
| Multiline EDIT | NSTextView |
| BUTTON | NSButton |
| COMBOBOX | NSPopUpButton |
| CHECKBOX | NSButton (checkbox) |
| SysTreeView32 | NSOutlineView |
| Tab control | NSTabView or NSSegmentedControl |
| RichEdit | NSTextView with attributed strings |
| Status bar | Custom NSView (3 sections) |
| Terminal view | Custom NSView rendering TerminalSnapshot |
| Sidebar art | Custom NSView with Core Graphics |

## Quantified Scope

| Component | Lines | Effort |
|-----------|-------|--------|
| Shared TeamOrchestrator extraction | ~5,000 moved | Medium |
| Shared AgentLogic extraction | ~1,950 moved | Medium |
| New POSIX agent_process_mac.cpp | ~500 new | Medium |
| New AppKit app_window_mac.mm | ~3,000 new | Large |
| New AppKit terminal_view_mac.mm | ~800 new | Medium |
| New macOS main.mm | ~50 new | Trivial |
| Platform typedef header | ~20 new | Trivial |
| CMake + build script | ~100 new | Small |
| Total new code | ~4,470 | |
| Total refactored | ~6,950 | |

## Worker Pass/Fail Checklists

### Worker 1 (Build Lane)
1. Adds mac configure preset to CMakePresets.json
2. Adds if(APPLE) add_subdirectory alongside if(WIN32) at root CMakeLists.txt:92
3. Creates src/team_app_mac/CMakeLists.txt (does NOT modify src/team_app/CMakeLists.txt)
4. Enables OBJCXX language for .mm files
5. Links -framework Cocoa and -framework AppKit
6. Reuses nlohmann_json from vcpkg
7. Creates build_team_app_mac.sh
8. Documents macOS build environment path
9. Adds COLORREF typedef for non-Windows platforms

### Worker 2 (Runtime + Orchestrator)
1. Creates new POSIX files, does NOT ifdef existing Windows code
2. Uses posix_spawn or fork/exec, not system() or popen
3. Uses forkpty() for interactive sessions
4. runCommand uses direct execvp or /bin/sh -c, not cmd.exe
5. CLI resolution checks macOS paths
6. runPythonScript uses python3, POSIX temp paths
7. TerminalBuffer compiles without windows.h
8. Defines clean API for Worker 3 (no HWND notifyHwnd)
9. No changes to existing src/team_app/ files
10. Documents capability matrix

### Worker 3 (AppKit Frontend)
1. Uses NSWindow, NSView, NSOutlineView, NSTabView only
2. All new files in src/team_app_mac/
3. Maps all 39 HWND members to AppKit equivalents
4. Uses geometry constants from resources.h
5. Maps all 14 color constants to NSColor
6. Plans custom NSView for terminal rendering
7. Initial prototype uses mock data, not Worker 2 live API
8. Supports all 6 phases
9. Contains no process management code

## Additional Portability Issues

### CLI Discovery (agent_process.cpp:133-302)
- `SearchPathW` -> iterate `$PATH` with `access(path, X_OK)`
- Search for `claude` and `codex` (no `.exe` extension)
- VS Code extension: `~/.vscode/extensions/anthropic.claude-code-*/bin/claude`
- npm global: `/usr/local/bin/claude`, `~/.npm-global/bin/claude`
- Homebrew: `/opt/homebrew/bin/claude`

### Command Resolution (agent_process.cpp:624-647)
- `CustomLegacy` returns `"cmd.exe"` -> return `/bin/sh` on macOS
- `Gemini` returns `"python ..."` -> return `"python3 ..."` on macOS
- Default fallback returns `"cmd.exe"` -> return `/bin/sh` on macOS

### Environment and Paths
- `_putenv_s` -> `setenv` on POSIX
- `_wfopen` -> `fopen` (no wide-char file APIs on macOS)
- `LOCALAPPDATA` -> `~/Library/Application Support`
- `APPDATA` -> `~/Library/Application Support`
- `USERPROFILE` -> `HOME` (already handled as fallback in some places)
- `GetCurrentThreadId` -> `pthread_self()` or omit

### Automation IPC (app_window.cpp:9537-9606)
- File-based IPC protocol is platform-neutral (JSON files)
- Path construction uses std::filesystem (portable)
- Only Win32 calls: _putenv_s, _wfopen, GetTickCount64, GetCurrentProcessId

### needsCmdWrapper (agent_process.cpp:304-311)
- Checks for .cmd/.bat extensions -> always returns false on macOS

## Key Risks

1. No macOS build environment (user is on Windows 11)
2. Orchestrator extraction (5,000 lines) is largest single piece
3. Terminal renderer (800 lines) is custom NSView work
4. Sidebar pixel art (339 lines) needs Core Graphics port
5. COLORREF typedef (1 line) blocks all shared code compilation
6. CLI discovery is entirely Windows-specific (SearchPathW, .exe, .cmd)
7. Default command fallbacks assume cmd.exe
