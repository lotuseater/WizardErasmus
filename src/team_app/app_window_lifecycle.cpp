#include "app_window.h"

#include "automation_controller.h"
#include "darktheme.h"
#include "document_model.h"
#include "document_view.h"        // chat_view_, summary_view_, readable_terminal_view_
#include "environment_service.h"
#include "console_wrapper_cleanup.h"
#include "launch_profile_utils.h"
#include "platform_utils.h"
#include "resources.h"
#include "runtime_api.h"          // runtime::Host / createRuntimeHost
#include "session_restore_service.h"
#include "team_app_core_terminal.h"
#include "team_workflow_controller.h"
#include "team_workflow_state.h"  // wf_->* fields
#include "terminal_control.h"

#include <commctrl.h>
#include <uxtheme.h>
#include <wininet.h>
#include <windowsx.h>

#include <algorithm>
#include <array>
#include <chrono>
#include <cstdlib>
#include <filesystem>
#include <fstream>
#include <future>
#include <string>
#include <string_view>
#include <thread>

#include <nlohmann/json.hpp>

using namespace team_app;

// =============================================================================
// Phase E1.3: AppWindow lifecycle methods (run, paintChrome, onCreate,
// finishDeferredStartup, paintSidebarArt, onDestroy, beginShutdown).
//
// IMPORTANT — cross-TU symbols:
//   * `g_app` is declared `extern` here. The companion cut in app_window.cpp
//     MUST move `AppWindow* g_app = nullptr;` OUT of the anonymous namespace
//     (lines 60-3220) and into the global namespace at file scope, so the
//     definition has external linkage and can be reached from this TU.
//     `wndProc` (still in app_window.cpp) reads `g_app`; `run` (now here)
//     writes it.
//   * `kClassName`, `WM_DEFERRED_STARTUP`, `kSidebarArtFrameMs`, and
//     `kNetworkFailureConfirmationCount` are TU-local copies. They are only
//     touched by methods in this TU, so the duplication is benign.
//   * Helper functions (`appendStartupTraceLine`, `defaultSessionTitleLabel`,
//     `defaultWindowCaption`, `preferredMonospaceFace`, `drawFrame`,
//     `fillSolidRect`, `normalizeLaunchProfileForTeamApp`, the font-search
//     helpers, and the JSON `using`-aliases) are duplicated in the anonymous
//     namespace below. Phase E1 follow-up is to lift them into a shared
//     `app_window_internal.h` once the four E1 partials have landed.
// =============================================================================

extern AppWindow* g_app;

namespace {

using json = nlohmann::json;
using team_app::trimCopy;
using team_app::toLowerCopy;

// TU-local class-name / message / timing / threshold constants used by the
// lifecycle methods. Mirrors of constants currently defined inside
// app_window.cpp's anonymous namespace; safe to copy because nothing else in
// this partial cares about identity.
constexpr wchar_t kClassName[] = L"WizardTeamApp";
constexpr UINT WM_DEFERRED_STARTUP = WM_APP + 0x31;
constexpr unsigned long long kSidebarArtFrameMs = 1400ULL;
constexpr int kNetworkFailureConfirmationCount = 2;

// ----- Startup trace logger (post commit 8e97cf8 crash-fix shape) -----
//
// Verbatim copy of the appendStartupTraceLine in app_window.cpp. Do NOT
// regress this to a "bail if path empty" form: when the path is empty we still
// fall back to WIZARD_TEAM_APP_RUN_ARTIFACT_DIR/startup_trace.jsonl. The empty
// path is what the AppWindow ctor passes for "ctor_complete" before run_log_
// is set up, and was the trigger for the GUI startup crash fixed in 8e97cf8.
void appendStartupTraceLine(const std::filesystem::path& run_log_path,
                            const std::string& stage) {
    try {
        std::filesystem::path effective_path = run_log_path;
        if (effective_path.empty()) {
            if (const char* run_dir = std::getenv("WIZARD_TEAM_APP_RUN_ARTIFACT_DIR");
                run_dir && *run_dir) {
                effective_path = std::filesystem::u8path(run_dir) / "startup_trace.jsonl";
            }
        }
        if (effective_path.empty()) {
            return;
        }
        std::error_code ec;
        std::filesystem::create_directories(effective_path.parent_path(), ec);
        std::ofstream output(effective_path, std::ios::binary | std::ios::app);
        if (!output) {
            return;
        }
        output << json{
            {"event", "startup_trace"},
            {"stage", stage},
            {"pid", currentProcessIdPortable()},
            {"ts", static_cast<unsigned long long>(GetTickCount64())},
        }.dump() << "\n";
    } catch (...) {
    }
}

// ----- Default labels (used elsewhere in app_window.cpp; kept for parity) -----
std::wstring defaultSessionTitleLabel() {
    return L"New Team Session";
}

std::wstring defaultWindowCaption() {
    return L"Wizard Erasmus - Team Orchestrator";
}

// ----- Font enumeration helpers used by preferredMonospaceFace -----
struct FontSearchState {
    const wchar_t* target = L"";
    bool found = false;
};

int CALLBACK enumFontFamilyProc(const LOGFONTW* logfont, const TEXTMETRICW*, DWORD, LPARAM lparam) {
    auto* state = reinterpret_cast<FontSearchState*>(lparam);
    if (!state || !state->target) {
        return 0;
    }
    if (_wcsicmp(logfont->lfFaceName, state->target) == 0) {
        state->found = true;
        return 0;
    }
    return 1;
}

bool fontFaceAvailable(const wchar_t* face_name) {
    if (!face_name || !*face_name) {
        return false;
    }
    HDC hdc = GetDC(nullptr);
    if (!hdc) {
        return false;
    }

    LOGFONTW logfont{};
    logfont.lfCharSet = DEFAULT_CHARSET;
    lstrcpynW(logfont.lfFaceName, face_name, LF_FACESIZE);

    FontSearchState state{ face_name, false };
    EnumFontFamiliesExW(hdc, &logfont, enumFontFamilyProc, reinterpret_cast<LPARAM>(&state), 0);
    ReleaseDC(nullptr, hdc);
    return state.found;
}

std::wstring preferredMonospaceFace() {
    for (const wchar_t* candidate : { L"Cascadia Mono", L"Consolas", L"Lucida Console" }) {
        if (fontFaceAvailable(candidate)) {
            return candidate;
        }
    }
    return L"Consolas";
}

// ----- GDI fill / frame primitives (used by paintChrome) -----
void drawFrame(HDC hdc, const RECT& rc, COLORREF fill, COLORREF border) {
    HBRUSH fill_br = CreateSolidBrush(fill);
    FillRect(hdc, &rc, fill_br);
    DeleteObject(fill_br);
    HBRUSH border_br = CreateSolidBrush(border);
    FrameRect(hdc, &rc, border_br);
    DeleteObject(border_br);
}

void fillSolidRect(HDC hdc, const RECT& rc, COLORREF color) {
    HBRUSH brush = CreateSolidBrush(color);
    FillRect(hdc, &rc, brush);
    DeleteObject(brush);
}

// ----- LaunchProfile normalization wrapper (used by onCreate) -----
LaunchProfile normalizeLaunchProfileForTeamApp(LaunchProfile profile) {
    return normalizeLaunchProfileDefaultsPortable(std::move(profile));
}

}  // namespace

// =============================================================================
// AppWindow::run — message loop entry point.
// =============================================================================

int AppWindow::run(HINSTANCE hInstance, int nCmdShow) {
    ctrl_.setDelegate(this);
    SetProcessDpiAwarenessContext(DPI_AWARENESS_CONTEXT_PER_MONITOR_AWARE_V2);
    InitDarkMode();
    LoadLibraryW(L"msftedit.dll");
    if (const char* env = std::getenv("WIZARD_TEAM_APP_NO_ACTIVATE")) {
        background_launch_mode_ = std::string_view(env) == "1";
    }

    INITCOMMONCONTROLSEX icc{ sizeof(icc), ICC_TAB_CLASSES | ICC_TREEVIEW_CLASSES | ICC_BAR_CLASSES };
    InitCommonControlsEx(&icc);

    WNDCLASSEXW wc{};
    wc.cbSize = sizeof(wc);
    wc.style = 0;
    wc.lpfnWndProc = wndProc;
    wc.hInstance = hInstance;
    wc.hCursor = LoadCursor(nullptr, IDC_ARROW);
    wc.hbrBackground = nullptr;
    wc.lpszClassName = kClassName;
    wc.hIcon = static_cast<HICON>(LoadImageW(
        hInstance, MAKEINTRESOURCEW(IDI_TEAM_APP_ICON), IMAGE_ICON, 32, 32, LR_DEFAULTCOLOR));
    if (!wc.hIcon) {
        wc.hIcon = LoadIcon(nullptr, IDI_APPLICATION);
    }
    RegisterClassExW(&wc);

    g_app = this;

    HWND hwnd = CreateWindowExW(
        0, kClassName, L"Wizard Erasmus - Team Orchestrator",
        WS_OVERLAPPEDWINDOW | WS_CLIPCHILDREN | WS_CLIPSIBLINGS,
        CW_USEDEFAULT, CW_USEDEFAULT, kWindowWidth, kWindowHeight,
        nullptr, nullptr, hInstance, nullptr);

    int show_cmd = nCmdShow;
    if (background_launch_mode_) {
        show_cmd = SW_SHOWNOACTIVATE;
    } else if (show_cmd == SW_HIDE || show_cmd == 0) {
        // Detached/script-driven launches often arrive with SW_HIDE even
        // though Team App is expected to show a real interactive window.
        show_cmd = SW_SHOWNORMAL;
    }
    ShowWindow(hwnd, show_cmd);
    if (background_launch_mode_) {
        SetWindowPos(hwnd, HWND_BOTTOM, 0, 0, 0, 0,
            SWP_NOMOVE | SWP_NOSIZE | SWP_NOACTIVATE | SWP_NOSENDCHANGING);
    }
    UpdateWindow(hwnd);

    MSG msg{};
    while (GetMessageW(&msg, nullptr, 0, 0)) {
        const bool dialog_navigation_message =
            msg.hwnd != nullptr &&
            (msg.message == WM_KEYDOWN ||
             msg.message == WM_KEYUP ||
             msg.message == WM_CHAR ||
             msg.message == WM_SYSKEYDOWN ||
             msg.message == WM_SYSKEYUP ||
             msg.message == WM_SYSCHAR);
        if (!(dialog_navigation_message && IsDialogMessageW(hwnd, &msg))) {
            TranslateMessage(&msg);
            DispatchMessageW(&msg);
        }
    }
    return static_cast<int>(msg.wParam);
}

// =============================================================================
// AppWindow::paintChrome — main window background / panel decoration.
// =============================================================================

void AppWindow::paintChrome(HDC hdc, const RECT& rc) const {
    const int outer = 12;
    const int gutter = 12;
    const int content_top = kToolbarHeight + 8;
    const int status_y = std::max(content_top + 140, static_cast<int>(rc.bottom) - kStatusHeight - 8);
    const int left_x = outer;
    const int left_w = std::min(kTreeWidth, std::max(220, (static_cast<int>(rc.right) - outer * 2 - gutter) / 3));
    const int right_x = left_x + left_w + gutter;
    const int right_w = std::max(200, static_cast<int>(rc.right) - outer - right_x);

    fillSolidRect(hdc, rc, kBgColor);

    RECT header{ outer, 10, std::max(outer + 240, static_cast<int>(rc.right) - outer), kToolbarHeight - 4 };
    drawFrame(hdc, header, kToolbarBg, RGB(34, 42, 58));

    RECT toolbar_strip = header;
    toolbar_strip.bottom = toolbar_strip.top + 3;
    fillSolidRect(hdc, toolbar_strip, RGB(70, 126, 198));

    RECT left_panel{ left_x, content_top, left_x + left_w, status_y - 6 };
    drawFrame(hdc, left_panel, kPanelBg, RGB(40, 48, 64));

    RECT right_panel{ right_x, content_top, right_x + right_w, status_y - 6 };
    drawFrame(hdc, right_panel, RGB(15, 19, 29), RGB(40, 48, 64));

    RECT center_glow{ right_panel.left, right_panel.top, right_panel.right, std::min(right_panel.bottom, right_panel.top + 3) };
    fillSolidRect(hdc, center_glow, RGB(74, 94, 126));
}

// =============================================================================
// AppWindow::onCreate — WM_CREATE handler. Sets up fonts, brushes, child
// controls, runtime host, and posts the deferred-startup message.
// =============================================================================

void AppWindow::onCreate(HWND hwnd) {
    appendStartupTraceLine(run_log_path_, "on_create_begin");
    hwnd_ = hwnd;
    if (const char* env = std::getenv("WIZARD_TEAM_APP_AUTOMATION_PREFIX")) {
        const std::string configured = trimCopy(std::string(env));
        if (!configured.empty()) {
            automation_prefix_ = configured;
        }
    } else if (trimCopy(automation_prefix_).empty() || trimCopy(automation_prefix_) == "_auto") {
        automation_prefix_ = team_app::buildDefaultGuiAutomationPrefix(
            currentProcessIdPortable());
    }
    appendStartupTraceLine(run_log_path_, "before_allow_dark_mode");
    AllowDarkModeForWindow(hwnd);
    appendStartupTraceLine(run_log_path_, "after_allow_dark_mode");
    app_icon_small_ = static_cast<HICON>(LoadImageW(
        reinterpret_cast<HINSTANCE>(GetWindowLongPtrW(hwnd, GWLP_HINSTANCE)),
        MAKEINTRESOURCEW(IDI_TEAM_APP_ICON),
        IMAGE_ICON,
        28,
        28,
        LR_DEFAULTCOLOR));
    app_icon_large_ = static_cast<HICON>(LoadImageW(
        reinterpret_cast<HINSTANCE>(GetWindowLongPtrW(hwnd, GWLP_HINSTANCE)),
        MAKEINTRESOURCEW(IDI_TEAM_APP_ICON),
        IMAGE_ICON,
        48,
        48,
        LR_DEFAULTCOLOR));
    if (app_icon_small_) {
        SendMessageW(hwnd, WM_SETICON, ICON_SMALL, reinterpret_cast<LPARAM>(app_icon_small_));
    }
    if (app_icon_large_) {
        SendMessageW(hwnd, WM_SETICON, ICON_BIG, reinterpret_cast<LPARAM>(app_icon_large_));
    }

    appendStartupTraceLine(run_log_path_, "before_get_dpi");
    HDC hdc = GetDC(hwnd);
    int dpi = GetDeviceCaps(hdc, LOGPIXELSY);
    ReleaseDC(hwnd, hdc);
    appendStartupTraceLine(run_log_path_, "after_get_dpi");

    int title_size = -MulDiv(12, dpi, 72);
    int ui_size = -MulDiv(10, dpi, 72);
    int mono_size = -MulDiv(10, dpi, 72);
    int bold_size = -MulDiv(10, dpi, 72);
    std::wstring mono_face = preferredMonospaceFace();

    font_ui_ = CreateFontW(ui_size, 0, 0, 0, FW_NORMAL, FALSE, FALSE, FALSE,
        DEFAULT_CHARSET, 0, 0, CLEARTYPE_QUALITY, 0, L"Segoe UI");
    font_title_ = CreateFontW(title_size, 0, 0, 0, FW_BOLD, FALSE, FALSE, FALSE,
        DEFAULT_CHARSET, 0, 0, CLEARTYPE_QUALITY, 0, L"Segoe UI");
    font_mono_ = CreateFontW(mono_size, 0, 0, 0, FW_NORMAL, FALSE, FALSE, FALSE,
        DEFAULT_CHARSET, 0, 0, CLEARTYPE_QUALITY, FIXED_PITCH | FF_MODERN, mono_face.c_str());
    font_mono_bold_ = CreateFontW(mono_size, 0, 0, 0, FW_BOLD, FALSE, FALSE, FALSE,
        DEFAULT_CHARSET, 0, 0, CLEARTYPE_QUALITY, FIXED_PITCH | FF_MODERN, mono_face.c_str());
    font_bold_ = CreateFontW(bold_size, 0, 0, 0, FW_BOLD, FALSE, FALSE, FALSE,
        DEFAULT_CHARSET, 0, 0, CLEARTYPE_QUALITY, 0, L"Segoe UI");
    appendStartupTraceLine(run_log_path_, "after_create_fonts");

    bg_brush_ = CreateSolidBrush(kBgColor);
    toolbar_brush_ = CreateSolidBrush(kToolbarBg);
    panel_brush_ = CreateSolidBrush(kPanelBg);
    edit_brush_ = CreateSolidBrush(kEditBg);
    status_brush_ = CreateSolidBrush(RGB(16, 20, 30));
    status_divider_brush_ = CreateSolidBrush(RGB(68, 84, 104));
    appendStartupTraceLine(run_log_path_, "after_create_brushes");

    // Default launcher: ClaudeCode. Fenrus, Erasmus, and every worker launch
    // through `claude` CLI by default. The provider-capacity auto-failover path
    // (switchAgentToCodexOverride / autoFailoverPendingResumeToCodex) remains
    // intact and will rescue a stuck lane by switching it to Codex.
    default_profile_.preset = LaunchPreset::ClaudeCode;
    default_profile_.use_default = false;
    default_profile_.interactive_backend =
        defaultSessionBackendForPresetPortable(default_profile_.preset);
    default_profile_.dangerous_mode = true;
    default_profile_ = normalizeLaunchProfileForTeamApp(default_profile_);
    appendStartupTraceLine(run_log_path_, "after_default_profile");
    shutting_down_ = false;
    appendStartupTraceLine(
        run_log_path_,
        "before_wf_startup_tick wf=" +
            std::to_string(static_cast<unsigned long long>(
                reinterpret_cast<uintptr_t>(wf_.get()))));
    wf_->startup_tick = static_cast<unsigned long long>(GetTickCount64());
    wf_->last_activity_tick = wf_->startup_tick;
    wf_->last_activity_event = "startup";
    wf_->last_activity_detail = "main window created";
    appendStartupTraceLine(run_log_path_, "after_wf_startup_tick");
    startup_requests_completed_ =
        trimCopy(startup_initial_prompt_).empty() &&
        trimCopy(startup_follow_up_prompt_).empty();
    if (const char* env = std::getenv("WIZARD_TEAM_APP_HEADLESS_PROMPTS")) {
        headless_prompts_ = std::string_view(env) == "1";
    }
    if (const char* env = std::getenv("WIZARD_TEAM_APP_UI_TRACE")) {
        ui_trace_enabled_ = std::string_view(env) == "1";
    }
    if (const char* env = std::getenv("WIZARD_TEAM_APP_ENABLE_ERANA")) {
        std::string value = toLowerCopy(trimCopy(std::string(env)));
        wf_->erana_enabled = (value == "1" || value == "true" || value == "yes" || value == "on");
    }
    appendStartupTraceLine(run_log_path_, "after_startup_env_flags");

    HINSTANCE hinst = reinterpret_cast<HINSTANCE>(GetWindowLongPtrW(hwnd, GWLP_HINSTANCE));
    appendStartupTraceLine(run_log_path_, "before_create_toolbar");
    createToolbar(hwnd, hinst);
    appendStartupTraceLine(run_log_path_, "after_create_toolbar");
    createSidebarArtStrip(hwnd, hinst);
    appendStartupTraceLine(run_log_path_, "after_create_sidebar_art");
    createTreeView(hwnd, hinst);
    appendStartupTraceLine(run_log_path_, "after_create_tree");
    createTabPanel(hwnd, hinst);
    appendStartupTraceLine(run_log_path_, "after_create_tab_panel");
    createStatusBar(hwnd, hinst);
    appendStartupTraceLine(run_log_path_, "after_create_status_bar");
    appendStartupTraceLine(run_log_path_, "after_create_controls");
    loadUserMessageHistory();
    appendStartupTraceLine(run_log_path_, "after_load_user_history");
    refreshSessionTitleUi();

    appendStartupTraceLine(run_log_path_, "before_runtime_host");
    agents_.setNotifyHwnd(hwnd_);
    runtime_host_ = team_app::runtime::createRuntimeHost(agents_);
    appendStartupTraceLine(run_log_path_, "after_runtime_host");
    automation_controller_ = std::make_unique<team_app::AutomationController>(*this);
    appendStartupTraceLine(run_log_path_, "after_automation_controller");
    environment_service_ = std::make_unique<team_app::EnvironmentService>(*this);
    appendStartupTraceLine(run_log_path_, "after_environment_service");
    session_restore_service_ = std::make_unique<team_app::SessionRestoreService>();
    appendStartupTraceLine(run_log_path_, "after_session_restore_service");
    appendStartupTraceLine(run_log_path_, "before_init_automation");
    initAutomation();
    appendStartupTraceLine(run_log_path_, "after_init_automation");
    appendStartupTraceLine(run_log_path_, "before_initialize_console_wrapper");
    initializeConsoleWrapperMode();
    appendStartupTraceLine(run_log_path_, "after_initialize_console_wrapper");
    PostMessageW(hwnd_, WM_DEFERRED_STARTUP, 0, 0);
    appendStartupTraceLine(run_log_path_, "after_deferred_startup_post");
}

// =============================================================================
// AppWindow::finishDeferredStartup — handler invoked after WM_DEFERRED_STARTUP.
// Fires the network probe, arms the timers, restores any saved session, and
// kicks the initial repaint.
// =============================================================================

void AppWindow::finishDeferredStartup() {
    if (deferred_startup_complete_) {
        return;
    }
    deferred_startup_complete_ = true;

    appendStartupTraceLine(run_log_path_, "before_network_probe");
    // Fast non-blocking check; the full HTTP probe runs async on the first
    // IDT_NETWORK timer tick (5 seconds later) to avoid blocking the UI thread.
    DWORD conn_flags = 0;
    wf_->network_available = InternetGetConnectedState(&conn_flags, 0) != FALSE;
    wf_->network_probe_failures = wf_->network_available ? 0 : kNetworkFailureConfirmationCount;
    appendStartupTraceLine(run_log_path_, "after_network_probe");

    SetTimer(hwnd_, IDT_OUTPUT_POLL, 250, nullptr);
    SetTimer(hwnd_, IDT_AUTOMATION, 250, nullptr);
    SetTimer(hwnd_, IDT_TREE_REFRESH, 1000, nullptr);
    SetTimer(hwnd_, IDT_OVERSIGHT, 60000, nullptr);
    SetTimer(hwnd_, IDT_NETWORK, 5000, nullptr);
    SetTimer(hwnd_, IDT_SIDEBAR_ART, static_cast<UINT>(kSidebarArtFrameMs), nullptr);
    appendStartupTraceLine(run_log_path_, "after_startup_timers");

    appendStartupTraceLine(run_log_path_, "before_refresh_default_launcher_ui");
    refreshDefaultLauncherUi();
    appendStartupTraceLine(run_log_path_, "after_refresh_default_launcher_ui");

    bool restored = false;
    if (!console_wrapper_mode_ && !requested_restore_path_.empty()) {
        restored = restoreSessionFromPath(requested_restore_path_, false);
        if (!restored) {
            addChatLine(L"System",
                L"Restore request failed: " + requested_restore_path_.wstring(),
                kErrorColor);
        }
    }
    if (!restored && !console_wrapper_mode_) {
        addChatLine(L"Erasmus", L"Wizard Erasmus online. Gemini is now the shared default launcher, and each agent can keep a live terminal session.", kErasmusColor);
        addChatLine(L"Fenrus", L"Fenrus online. I am the sole blocking authority for this workflow. I will review the plan, redirect as needed, and validate the final result.", kFenrusColor);
    }
    if (!console_wrapper_mode_) {
        startup_automation_after_paint_pending_ = true;
    }

    appendStartupTraceLine(run_log_path_, "before_handle_build_failed");
    handleBuildFailedOnStartup();
    appendStartupTraceLine(run_log_path_, "after_handle_build_failed");

    RECT rc{};
    GetClientRect(hwnd_, &rc);
    appendStartupTraceLine(run_log_path_, "before_on_size");
    onSize(rc.right, rc.bottom);
    appendStartupTraceLine(run_log_path_, "after_on_size");
    // One posted repaint after startup fixes first-show child surfaces that can
    // remain visually stale until the user moves or resizes the window.
    PostMessageW(hwnd_, WM_INITIAL_REPAINT, 0, 0);
    appendStartupTraceLine(run_log_path_, "after_initial_repaint_post");
}

// =============================================================================
// AppWindow::onDestroy — WM_DESTROY handler. Joins the project-scan thread
// (with a bounded wait), tears down automation artifacts, and releases all
// owned GDI handles.
// =============================================================================

void AppWindow::onDestroy() {
    beginShutdown();

    // Bounded wait for the project scan thread — it may be blocked on a
    // subprocess with a 15-second timeout, so we give it at most 3 seconds
    // before detaching (it will finish on its own after the script exits).
    if (project_scan_thread_.joinable()) {
        auto future = std::async(std::launch::async, [this]() {
            project_scan_thread_.join();
        });
        if (future.wait_for(std::chrono::seconds(3)) == std::future_status::timeout) {
            project_scan_thread_.detach();
        }
    }

    cleanupAutomationArtifactsOnExit();

    if (font_ui_) DeleteObject(font_ui_);
    if (font_title_) DeleteObject(font_title_);
    if (font_mono_) DeleteObject(font_mono_);
    if (font_mono_bold_) DeleteObject(font_mono_bold_);
    if (font_bold_) DeleteObject(font_bold_);
    if (bg_brush_) DeleteObject(bg_brush_);
    if (toolbar_brush_) DeleteObject(toolbar_brush_);
    if (panel_brush_) DeleteObject(panel_brush_);
    if (edit_brush_) DeleteObject(edit_brush_);
    if (status_brush_) DeleteObject(status_brush_);
    if (status_divider_brush_) DeleteObject(status_divider_brush_);
    if (app_icon_small_) DestroyIcon(app_icon_small_);
    if (app_icon_large_) DestroyIcon(app_icon_large_);
}

// =============================================================================
// AppWindow::beginShutdown — idempotent first half of teardown. Kills timers,
// flushes the run log, and either drains the wrapper console or persists the
// session and shuts down automation.
// =============================================================================

void AppWindow::beginShutdown() {
    if (shutdown_started_) {
        return;
    }
    shutdown_started_ = true;

    KillTimer(hwnd_, IDT_OUTPUT_POLL);
    KillTimer(hwnd_, IDT_AUTOMATION);
    KillTimer(hwnd_, IDT_TREE_REFRESH);
    KillTimer(hwnd_, IDT_OVERSIGHT);
    KillTimer(hwnd_, IDT_NETWORK);
    KillTimer(hwnd_, IDT_SIDEBAR_ART);
    KillTimer(hwnd_, IDT_DEFERRED_RESUME);
    shutting_down_ = true;
    ++project_scan_generation_;

    // Kill agents first — they're the time-critical path for clean exit.
    appendRunLogEvent("run_end");
    if (console_wrapper_mode_) {
        closeOwnedConsoleRuntime();
    } else {
        persistRestorableSessionState(true);
        shutdownAutomation();
        clearRuntimeSessions();
    }
}
