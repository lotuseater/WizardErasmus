// Phase E1.4: input / message-dispatch slice extracted from app_window.cpp.
// Houses the WndProc + WM_* dispatch methods of AppWindow:
//   * AppWindow::wndProc                 (static window proc trampoline)
//   * AppWindow::handleMessage           (main WM_* switch)
//   * AppWindow::onCommand               (WM_COMMAND — toolbar/menu/button)
//   * AppWindow::onNotify                (WM_NOTIFY — tree/tab/status custom-draw)
//   * AppWindow::onTimer                 (WM_TIMER — periodic UI refresh)
//   * AppWindow::flushDeferredUiWorkAfterMoveSize  (WM_EXITSIZEMOVE flush)
//
// All non-trivial work is delegated back to AppWindow members; this slice
// only contains the dispatch fan-out plus a small set of anonymous-namespace
// helpers (owner-draw painters) duplicated from app_window.cpp.

#include "app_window.h"

#include "app_window_restore_internal.h"   // RestoreLoadCompletion
#include "launch_profile_utils.h"          // normalizeLaunchProfileDefaultsPortable
#include "resources.h"                     // IDC_*, IDM_*, IDT_*, WM_*, color constants
#include "team_workflow_controller.h"      // ctrl_.* members (StateAuditTrigger etc.)
#include "team_workflow_state.h"           // wf_->* fields used by handleMessage

#include <commctrl.h>
#include <windowsx.h>

#include <algorithm>
#include <chrono>
#include <future>
#include <memory>
#include <string>

#include <nlohmann/json.hpp>

using namespace team_app;

// =============================================================================
// CROSS-TU LINKAGE NOTE — read before adding this file to the build:
//
//   `g_app` currently lives inside app_window.cpp's anonymous namespace
//   (TU-local linkage) at line ~108. wndProc() reads it. When the user
//   performs the corresponding cut in app_window.cpp, `g_app` must be
//   promoted to external linkage so this TU can link against it. The
//   minimal change is:
//     - In app_window.cpp, move `AppWindow* g_app = nullptr;` OUT of the
//       anonymous namespace (top-level, file-scope external definition).
//     - Other files that reference g_app (subclassedChatProc /
//       subclassedTerminalProc, both still in app_window.cpp at lines
//       ~11148+) keep working unchanged because they still see the same
//       symbol in the same TU.
//   The forward declaration below mirrors that promoted definition.
// =============================================================================
extern AppWindow* g_app;

namespace {

using json = nlohmann::json;

// Helpers copied from app_window.cpp's anonymous namespace.
// Anonymous-namespace linkage prevents ODR conflict with the originals while
// the source file still hosts copies of these symbols (Phase E1 follow-up
// will lift these to a shared app_window_internal.h once all E1 partials
// have landed and the master file has dropped them).

constexpr unsigned long long kSidebarArtFrameMs = 1400ULL;
constexpr int kMaxAutomaticProjectScanRetries = 1;
constexpr int kNetworkFailureConfirmationCount = 2;
constexpr unsigned long long kRestoreStatePersistIntervalMs = 60000;
constexpr size_t kMaxRecentRestoreSessions = 5;
constexpr UINT WM_DEFERRED_STARTUP = WM_APP + 0x31;
constexpr UINT WM_DEFERRED_CONSOLE_UI_APPLY = WM_APP + 0x32;
constexpr UINT WM_DEFERRED_TERMINAL_REFRESH = WM_APP + 0x33;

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

// ProjectScanResult — passed via lparam in WM_TEAM_CREATED.
struct ProjectScanResult {
    unsigned long long generation = 0;
    bool ok = false;
    std::string summary;
    std::string error;
    std::string stderr_output;
};

// findTreeItemById — used by onNotify (IDC_AGENT_TAB_CTRL TCN_SELCHANGE).
// Duplicated from app_window.cpp / app_window_layout.cpp per the existing
// anonymous-namespace-per-TU pattern.
HTREEITEM findTreeItemById(HWND tree, HTREEITEM item, const std::string& id) {
    while (item) {
        TVITEMW tvi{};
        tvi.mask = TVIF_PARAM;
        tvi.hItem = item;
        if (TreeView_GetItem(tree, &tvi)) {
            const char* item_id = reinterpret_cast<const char*>(tvi.lParam);
            if (item_id && id == item_id) {
                return item;
            }
        }
        if (HTREEITEM child = TreeView_GetChild(tree, item)) {
            if (HTREEITEM found = findTreeItemById(tree, child, id)) {
                return found;
            }
        }
        item = TreeView_GetNextSibling(tree, item);
    }
    return nullptr;
}

// envUnsignedLongLongOrDefault — used by IDT_TREE_REFRESH.
unsigned long long envUnsignedLongLongOrDefault(const char* name, unsigned long long fallback) {
    const char* raw = std::getenv(name);
    if (!raw || !*raw) {
        return fallback;
    }
    try {
        return std::stoull(raw);
    } catch (...) {
        return fallback;
    }
}

// applyNetworkProbeResult — called from WM_NETWORK_RESULT.
bool applyNetworkProbeResult(bool previous_online, bool raw_online, int& failure_count) {
    if (raw_online) {
        failure_count = 0;
        return true;
    }
    failure_count = std::min(kNetworkFailureConfirmationCount, failure_count + 1);
    if (!previous_online) {
        return false;
    }
    return failure_count < kNetworkFailureConfirmationCount;
}

// normalizeLaunchProfileForTeamApp — used by IDM_AGENT_FORCE_* command branches.
LaunchProfile normalizeLaunchProfileForTeamApp(LaunchProfile profile) {
    return normalizeLaunchProfileDefaultsPortable(std::move(profile));
}

// --- Owner-draw painters used by handleMessage WM_DRAWITEM / WM_MEASUREITEM
// and by onNotify NM_CUSTOMDRAW. These are pure GDI helpers with no shared
// state, safe to duplicate per-TU under anonymous namespace.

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

void drawStatusBarPart(HDC hdc, const RECT& rc, const std::wstring& text, bool primary) {
    const COLORREF fill = primary ? RGB(18, 28, 32) : RGB(16, 20, 30);
    const COLORREF border = primary ? RGB(62, 146, 166) : RGB(68, 84, 104);
    const COLORREF text_color = primary ? kAccent : RGB(190, 214, 232);

    fillSolidRect(hdc, rc, fill);

    RECT top_line = rc;
    top_line.bottom = std::min(rc.bottom, rc.top + 2);
    fillSolidRect(hdc, top_line, primary ? RGB(255, 0, 255) : border);

    RECT left_divider = rc;
    left_divider.right = std::min(rc.right, rc.left + 1);
    fillSolidRect(hdc, left_divider, border);

    RECT text_rc = rc;
    text_rc.left += 10;
    text_rc.right -= 8;
    SetBkMode(hdc, TRANSPARENT);
    SetTextColor(hdc, text_color);
    DrawTextW(hdc, text.c_str(), -1, &text_rc, DT_LEFT | DT_VCENTER | DT_SINGLELINE | DT_END_ELLIPSIS);
}

std::wstring comboItemText(HWND hwnd, UINT item_id) {
    if (!hwnd) {
        return {};
    }
    if (item_id == static_cast<UINT>(-1)) {
        int current = ComboBox_GetCurSel(hwnd);
        if (current < 0) {
            int text_len = GetWindowTextLengthW(hwnd);
            if (text_len <= 0) {
                return {};
            }
            std::wstring current_text(static_cast<size_t>(text_len + 1), L'\0');
            int written = GetWindowTextW(hwnd, current_text.data(), text_len + 1);
            current_text.resize(static_cast<size_t>(std::max(written, 0)));
            return current_text;
        }
        item_id = static_cast<UINT>(current);
    }
    int len = ComboBox_GetLBTextLen(hwnd, static_cast<int>(item_id));
    if (len <= 0) {
        return {};
    }
    std::wstring text(static_cast<size_t>(len + 1), L'\0');
    int written = ComboBox_GetLBText(hwnd, static_cast<int>(item_id), text.data());
    text.resize(static_cast<size_t>(std::max(written, 0)));
    return text;
}

void drawOwnerCombo(const DRAWITEMSTRUCT* dis) {
    if (!dis || dis->CtlType != ODT_COMBOBOX || !dis->hDC) {
        return;
    }

    RECT rc = dis->rcItem;
    const bool disabled = (dis->itemState & ODS_DISABLED) != 0;
    const bool selected = (dis->itemState & ODS_SELECTED) != 0;
    const bool focus = (dis->itemState & ODS_FOCUS) != 0;
    const bool combo_field = (dis->itemState & ODS_COMBOBOXEDIT) != 0 || dis->itemID == static_cast<UINT>(-1);

    COLORREF fill = kEditBg;
    COLORREF text = disabled ? kDimText : RGB(214, 232, 244);
    if (selected && !combo_field) {
        fill = RGB(35, 46, 62);
        text = RGB(255, 236, 170);
    }

    fillSolidRect(dis->hDC, rc, fill);
    InflateRect(&rc, -6, -1);
    SetBkMode(dis->hDC, TRANSPARENT);
    SetTextColor(dis->hDC, text);

    HFONT font = reinterpret_cast<HFONT>(SendMessageW(dis->hwndItem, WM_GETFONT, 0, 0));
    HFONT old_font = nullptr;
    if (!font) {
        font = static_cast<HFONT>(GetStockObject(DEFAULT_GUI_FONT));
    }
    if (font) {
        old_font = static_cast<HFONT>(SelectObject(dis->hDC, font));
    }

    std::wstring text_value = comboItemText(dis->hwndItem, dis->itemID);
    DrawTextW(dis->hDC, text_value.c_str(), -1, &rc, DT_LEFT | DT_VCENTER | DT_SINGLELINE | DT_END_ELLIPSIS);

    if (old_font) {
        SelectObject(dis->hDC, old_font);
    }
    if (focus) {
        RECT focus_rc = dis->rcItem;
        InflateRect(&focus_rc, -3, -3);
        DrawFocusRect(dis->hDC, &focus_rc);
    }
}

void drawOwnerButton(const DRAWITEMSTRUCT* dis) {
    if (!dis) {
        return;
    }
    const bool disabled = (dis->itemState & ODS_DISABLED) != 0;
    const bool pressed = (dis->itemState & ODS_SELECTED) != 0;
    COLORREF fill = RGB(32, 40, 58);
    COLORREF border = RGB(82, 116, 164);
    COLORREF text = RGB(225, 236, 248);
    if (disabled) {
        fill = RGB(26, 28, 34);
        border = kBorderColor;
        text = kDimText;
    } else if (pressed) {
        fill = RGB(40, 52, 76);
        border = RGB(110, 150, 208);
        text = RGB(255, 247, 204);
    }

    drawFrame(dis->hDC, dis->rcItem, fill, border);
    RECT text_rc = dis->rcItem;
    SetBkMode(dis->hDC, TRANSPARENT);
    SetTextColor(dis->hDC, text);
    HFONT old_font = nullptr;
    HFONT control_font = reinterpret_cast<HFONT>(SendMessageW(dis->hwndItem, WM_GETFONT, 0, 0));
    if (!control_font) {
        control_font = static_cast<HFONT>(GetStockObject(DEFAULT_GUI_FONT));
    }
    if (control_font) {
        old_font = static_cast<HFONT>(SelectObject(dis->hDC, control_font));
    }

    wchar_t caption[64] = {};
    GetWindowTextW(dis->hwndItem, caption, 64);
    DrawTextW(dis->hDC, caption, -1, &text_rc, DT_CENTER | DT_VCENTER | DT_SINGLELINE);
    if (old_font) {
        SelectObject(dis->hDC, old_font);
    }

    if ((dis->itemState & ODS_FOCUS) != 0) {
        RECT focus = dis->rcItem;
        InflateRect(&focus, -4, -4);
        DrawFocusRect(dis->hDC, &focus);
    }
}

void drawOwnerTab(const DRAWITEMSTRUCT* dis) {
    if (!dis || dis->CtlType != ODT_TAB) {
        return;
    }
    wchar_t caption[96] = {};
    TCITEMW item{};
    item.mask = TCIF_TEXT;
    item.pszText = caption;
    item.cchTextMax = 96;
    TabCtrl_GetItem(dis->hwndItem, dis->itemID, &item);

    const bool selected = (dis->itemState & ODS_SELECTED) != 0;
    COLORREF fill = selected ? RGB(42, 56, 82) : RGB(16, 20, 30);
    COLORREF border = selected ? RGB(255, 196, 88) : RGB(50, 58, 74);
    COLORREF text = selected ? RGB(255, 250, 228) : RGB(156, 170, 194);
    if ((dis->itemState & ODS_DISABLED) != 0) {
        text = RGB(100, 100, 100);
    }

    RECT rc = dis->rcItem;
    drawFrame(dis->hDC, rc, fill, border);
    if (selected) {
        RECT glow = rc;
        glow.bottom = glow.top + 4;
        HBRUSH glow_br = CreateSolidBrush(RGB(255, 196, 88));
        FillRect(dis->hDC, &glow, glow_br);
        DeleteObject(glow_br);
        RECT accent = rc;
        accent.right = accent.left + 5;
        HBRUSH accent_br = CreateSolidBrush(RGB(86, 168, 255));
        FillRect(dis->hDC, &accent, accent_br);
        DeleteObject(accent_br);
    }
    SetBkMode(dis->hDC, TRANSPARENT);
    SetTextColor(dis->hDC, text);
    HFONT old_font = nullptr;
    HFONT control_font = reinterpret_cast<HFONT>(SendMessageW(dis->hwndItem, WM_GETFONT, 0, 0));
    if (!control_font) {
        control_font = static_cast<HFONT>(GetStockObject(DEFAULT_GUI_FONT));
    }
    if (control_font) {
        old_font = static_cast<HFONT>(SelectObject(dis->hDC, control_font));
    }
    InflateRect(&rc, -8, 0);
    DrawTextW(dis->hDC, caption, -1, &rc, DT_LEFT | DT_VCENTER | DT_SINGLELINE | DT_END_ELLIPSIS);
    if (old_font) {
        SelectObject(dis->hDC, old_font);
    }
}

}  // namespace

// =============================================================================
// AppWindow input / dispatch methods (extracted from app_window.cpp 3306-3734
// and 5063-5621 in the post-E1.1 numbering).
// =============================================================================

LRESULT CALLBACK AppWindow::wndProc(HWND hwnd, UINT msg, WPARAM wp, LPARAM lp) {
    if (g_app) {
        return g_app->handleMessage(hwnd, msg, wp, lp);
    }
    return DefWindowProcW(hwnd, msg, wp, lp);
}

LRESULT AppWindow::handleMessage(HWND hwnd, UINT msg, WPARAM wp, LPARAM lp) {
    try {
    switch (msg) {
    case WM_CREATE:
        onCreate(hwnd);
        return 0;
    case WM_ENTERSIZEMOVE:
        in_move_size_loop_ = true;
        return 0;
    case WM_EXITSIZEMOVE:
        in_move_size_loop_ = false;
        flushDeferredUiWorkAfterMoveSize();
        return 0;
    case WM_SIZE:
        onSize(LOWORD(lp), HIWORD(lp));
        return 0;
    case WM_DEFERRED_STARTUP:
        finishDeferredStartup();
        return 0;
    case WM_DEFERRED_CONSOLE_UI_APPLY:
        console_ui_apply_deferred_for_move_size_ = false;
        flushPendingConsoleUiState(true);
        flushDeferredUiRefreshes(current_tab_ == 2);
        return 0;
    case WM_DEFERRED_TERMINAL_REFRESH:
        terminal_refresh_posted_ = false;
        flushDeferredTerminalSelectionRefresh();
        return 0;
    case AppWindow::kDeferredAutomationSelectMessage: {
        deferred_automation_select_posted_ = false;
        const std::string agent_id = deferred_automation_select_agent_id_;
        const bool switch_to_terminal = deferred_automation_select_switch_to_terminal_;
        deferred_automation_select_agent_id_.clear();
        if (!agent_id.empty()) {
            applyAutomationAgentSelection(agent_id, switch_to_terminal);
        }
        return 0;
    }
    case AppWindow::kDeferredAutomationTabSelectMessage: {
        deferred_automation_tab_select_posted_ = false;
        showTab(deferred_automation_tab_index_);
        return 0;
    }
    case WM_INITIAL_REPAINT:
        RedrawWindow(hwnd_, nullptr, nullptr,
            RDW_INVALIDATE | RDW_NOERASE | RDW_FRAME | RDW_ALLCHILDREN | RDW_UPDATENOW);
        if (sidebar_art_) {
            RedrawWindow(sidebar_art_, nullptr, nullptr,
                RDW_INVALIDATE | RDW_ERASE | RDW_FRAME | RDW_UPDATENOW);
        }
        if (agent_tab_ctrl_) {
            syncTerminalTabs();
            if (current_tab_ == 1) {
                updateTerminalSelection(true);
            }
            RedrawWindow(agent_tab_ctrl_, nullptr, nullptr,
                RDW_INVALIDATE | RDW_ERASE | RDW_FRAME | RDW_UPDATENOW);
        }
        if (startup_automation_after_paint_pending_) {
            startup_automation_after_paint_pending_ = false;
            appendStartupTraceLine(run_log_path_, "before_startup_automation_after_paint");
            processStartupAutomationRequests();
            appendStartupTraceLine(run_log_path_, "after_startup_automation_after_paint");
        }
        return 0;
    case WM_PAINT: {
        static int paint_trace_count = 0;
        const bool trace_paint = paint_trace_count < 8;
        if (trace_paint) {
            ++paint_trace_count;
            appendRunLogEvent("wm_paint_start", "count=" + std::to_string(paint_trace_count));
        }
        PAINTSTRUCT ps{};
        HDC hdc = BeginPaint(hwnd, &ps);
        RECT rc{};
        GetClientRect(hwnd, &rc);
        paintChrome(hdc, rc);
        EndPaint(hwnd, &ps);
        if (trace_paint) {
            appendRunLogEvent("wm_paint_end", "count=" + std::to_string(paint_trace_count));
        }
        return 0;
    }
    case WM_PRINTCLIENT: {
        HDC hdc = reinterpret_cast<HDC>(wp);
        if (hdc) {
            RECT rc{};
            GetClientRect(hwnd, &rc);
            paintChrome(hdc, rc);
        }
        return 0;
    }
    case WM_COMMAND:
        onCommand(LOWORD(wp), HIWORD(wp));
        return 0;
    case WM_NOTIFY:
        return onNotify(reinterpret_cast<NMHDR*>(lp));
    case WM_DRAWITEM: {
        auto* dis = reinterpret_cast<const DRAWITEMSTRUCT*>(lp);
        static int drawitem_trace_count = 0;
        const bool trace_drawitem = drawitem_trace_count < 24;
        if (trace_drawitem && dis) {
            ++drawitem_trace_count;
            appendRunLogEvent(
                "wm_drawitem_start",
                "count=" + std::to_string(drawitem_trace_count) +
                    " | ctl=" + std::to_string(static_cast<unsigned long long>(dis->CtlID)) +
                    " | type=" + std::to_string(static_cast<unsigned long long>(dis->CtlType)));
        }
        if (dis && dis->CtlType == ODT_BUTTON) {
            drawOwnerButton(dis);
            if (trace_drawitem) {
                appendRunLogEvent("wm_drawitem_end", "handled=button");
            }
            return TRUE;
        }
        if (dis && dis->CtlType == ODT_COMBOBOX) {
            drawOwnerCombo(dis);
            if (trace_drawitem) {
                appendRunLogEvent("wm_drawitem_end", "handled=combo");
            }
            return TRUE;
        }
        if (dis && dis->CtlType == ODT_TAB) {
            drawOwnerTab(dis);
            if (trace_drawitem) {
                appendRunLogEvent("wm_drawitem_end", "handled=tab");
            }
            return TRUE;
        }
        if (trace_drawitem) {
            appendRunLogEvent("wm_drawitem_end", "handled=none");
        }
        break;
    }
    case WM_MEASUREITEM: {
        auto* mis = reinterpret_cast<MEASUREITEMSTRUCT*>(lp);
        static int measureitem_trace_count = 0;
        const bool trace_measureitem = measureitem_trace_count < 12;
        if (trace_measureitem && mis) {
            ++measureitem_trace_count;
            appendRunLogEvent(
                "wm_measureitem_start",
                "count=" + std::to_string(measureitem_trace_count) +
                    " | ctl=" + std::to_string(static_cast<unsigned long long>(mis->CtlID)) +
                    " | type=" + std::to_string(static_cast<unsigned long long>(mis->CtlType)));
        }
        if (mis && mis->CtlType == ODT_COMBOBOX) {
            mis->itemHeight = 24;
            if (trace_measureitem) {
                appendRunLogEvent("wm_measureitem_end", "handled=combo");
            }
            return TRUE;
        }
        if (trace_measureitem) {
            appendRunLogEvent("wm_measureitem_end", "handled=none");
        }
        break;
    }
    case WM_TIMER:
        onTimer(static_cast<UINT_PTR>(wp));
        return 0;
    case WM_AGENT_OUTPUT:
    case WM_AGENT_DONE:
        if (automationCommandPending()) {
            pollAutomation();
        }
        pumpRuntimeSessions(true);
        if (automationCommandPending()) {
            pollAutomation();
        }
        return 0;
    case WM_TEAM_CREATED:
        if (lp) {
            std::unique_ptr<ProjectScanResult> result(reinterpret_cast<ProjectScanResult*>(lp));
            if (!shutting_down_ && result->generation == project_scan_generation_.load()) {
                if (result->ok && !result->summary.empty()) {
                    wf_->project_scan_status = "ok";
                    wf_->project_scan_error.clear();
                    wf_->project_scan_retry_count = 0;
                    wf_->retry_project_scan_after_trust_approval = false;
                    wf_->project_summary = result->summary;
                    ++wf_->token_metrics.local_llm_calls;
                    addChatLine(L"System", L"Indexed project: " + toWide(wf_->project_summary), kDimText);
                } else if (!result->error.empty()) {
                    if (wf_->retry_project_scan_after_trust_approval) {
                        wf_->retry_project_scan_after_trust_approval = false;
                        wf_->project_scan_retry_count = 0;
                        startProjectScan("trust approved");
                    } else if (result->error == "project scan timed out" &&
                        wf_->project_scan_retry_count < kMaxAutomaticProjectScanRetries) {
                        ++wf_->project_scan_retry_count;
                        addChatLine(L"System", L"Project indexing timed out. Retrying automatically.", kDimText);
                        startProjectScan("timeout");
                    } else {
                        wf_->project_scan_status = "error";
                        wf_->project_scan_error = result->error;
                        addChatLine(L"System", L"Project indexing failed: " + toWide(wf_->project_scan_error), kErrorColor);
                        if (!result->stderr_output.empty()) {
                            addChatLine(L"System", L"Scanner stderr: " + toWide(result->stderr_output), kDimText);
                        }
                    }
                }
            }
        }
        return 0;
    case WM_RESTORE_READY:
        if (lp) {
            std::unique_ptr<RestoreLoadCompletion> completion(
                reinterpret_cast<RestoreLoadCompletion*>(lp));
            if (completion->request_id != restore_request_generation_) {
                return 0;
            }

            restore_in_progress_ = false;
            EnableWindow(restore_button_, TRUE);
            appendUiTraceTiming("restore_load", completion->load_elapsed_ms,
                                completion->state_path.string());

            if (!completion->restored) {
                setStatusText(0, L"Restore failed");
                addChatLine(
                    L"System",
                    L"Restore failed for " + completion->state_path.wstring() + L".",
                    kErrorColor);
                return 0;
            }

            if (!applyLoadedRestoreState(std::move(*completion->restored),
                                         completion->state_path,
                                         completion->erana_enabled,
                                         std::move(completion->cli_preset_label),
                                         std::move(completion->recent_restore_entries),
                                         completion->recent_restore_entries_refresh_tick,
                                         completion->last_team_plan_refresh_tick)) {
                setStatusText(0, L"Restore failed");
                addChatLine(
                    L"System",
                    L"Restore failed for " + completion->state_path.wstring() + L".",
                    kErrorColor);
            } else {
                // Keep startup automation off the restore-ready path so the
                // restored UI can repaint before optional startup prompts are
                // queued or routed.
                startup_automation_after_paint_pending_ = !startup_requests_completed_;
                PostMessageW(hwnd_, WM_INITIAL_REPAINT, 0, 0);
            }
        }
        return 0;
    case WM_CONSOLE_RESTORE_COMPLETE:
        if (lp) {
            std::unique_ptr<ConsoleRestoreCompletion> completion(
                reinterpret_cast<ConsoleRestoreCompletion*>(lp));
            if (completion->request_id != restore_request_generation_) {
                return 0;
            }
            restore_in_progress_ = false;
            if (completion->restored) {
                console_post_restore_inspect_grace_until_tick_ =
                    static_cast<unsigned long long>(GetTickCount64()) + 15000ULL;
            }
            const std::string restore_timing_detail =
                "section=restore_load | ms=" + std::to_string(completion->elapsed_ms) +
                " | wrapper path=" + completion->state_path.string();
            appendRunLogEvent("ui_timing", restore_timing_detail);
            if (completion->restored) {
                appendRunLogEvent(
                    "ui_timing",
                    "section=restore_apply | ms=" + std::to_string(completion->elapsed_ms) +
                        " | wrapper path=" + completion->state_path.string());
                console_force_ui_apply_ = true;
                setStatusText(0, L"Restored in console runtime");
                PostMessageW(hwnd_, WM_DEFERRED_CONSOLE_UI_APPLY, 0, 0);
            } else {
                setStatusText(0, L"Restore failed");
                addChatLine(L"System",
                            L"Restore failed in console runtime.\n" +
                                toWide(completion->error),
                            kErrorColor);
            }
        }
        return 0;
    case WM_PERSIST_COMPLETE:
        if (lp) {
            std::unique_ptr<unsigned long long> generation(
                reinterpret_cast<unsigned long long*>(lp));
            {
                std::lock_guard lock(background_write_mutex_);
                persist_write_in_flight_ = false;
            }
            appendUiTraceTiming("persist_complete", 0,
                                "generation=" + std::to_string(*generation));
            refreshRecentRestoreEntries();
            startQueuedPersistWrite();
        }
        return 0;
    case WM_TEAM_PLAN_WRITE_COMPLETE:
        if (lp) {
            std::unique_ptr<unsigned long long> generation(
                reinterpret_cast<unsigned long long*>(lp));
            {
                std::lock_guard lock(background_write_mutex_);
                team_plan_write_in_flight_ = false;
            }
            appendUiTraceTiming("team_plan_write_complete", 0,
                                "generation=" + std::to_string(*generation));
            startQueuedTeamPlanWrite();
        }
        return 0;
    case WM_NETWORK_RESULT: {
        network_probe_in_flight_ = false;
        bool was_online = wf_->network_available;
        bool raw_online = (wp != 0);
        bool now_online = applyNetworkProbeResult(was_online, raw_online, wf_->network_probe_failures);
        wf_->network_available = now_online;
        if (now_online != was_online) {
            addChatLine(L"System",
                now_online ? L"Network connectivity restored." : L"Network connectivity lost.",
                kDimText);
        }
        if (now_online && !wf_->pending_agent_resumes.empty()) {
            resumePendingAgentPrompts(L"System", true);
        }
        return 0;
    }
    case WM_CTLCOLOREDIT:
    case WM_CTLCOLORSTATIC: {
        HDC hdc = reinterpret_cast<HDC>(wp);
        HWND target = reinterpret_cast<HWND>(lp);
        if (target == chat_input_ || target == terminal_input_ || target == command_edit_) {
            SetTextColor(hdc, IsWindowEnabled(target) ? kTextColor : kDimText);
            SetBkColor(hdc, kEditBg);
            SetBkMode(hdc, OPAQUE);
            return reinterpret_cast<LRESULT>(edit_brush_);
        }
        if (target == status_bar_) {
            SetTextColor(hdc, RGB(194, 216, 232));
            SetBkColor(hdc, RGB(16, 20, 30));
            return reinterpret_cast<LRESULT>(status_brush_);
        }
        if (target == status_top_glow_ || target == status_divider_1_ || target == status_divider_2_) {
            SetTextColor(hdc, RGB(68, 84, 104));
            SetBkColor(hdc, RGB(68, 84, 104));
            return reinterpret_cast<LRESULT>(status_divider_brush_);
        }
        if (target == status_primary_) {
            SetTextColor(hdc, kAccent);
            SetBkMode(hdc, TRANSPARENT);
            return reinterpret_cast<LRESULT>(status_brush_);
        }
        if (target == status_agents_ || target == status_meta_) {
            SetTextColor(hdc, kTextColor);
            SetBkMode(hdc, TRANSPARENT);
            return reinterpret_cast<LRESULT>(status_brush_);
        }
        if (target == session_title_label_) {
            SetTextColor(hdc, kAccent);
            SetBkMode(hdc, TRANSPARENT);
            return reinterpret_cast<LRESULT>(toolbar_brush_);
        }
        if (target == app_icon_badge_) {
            SetBkMode(hdc, TRANSPARENT);
            return reinterpret_cast<LRESULT>(toolbar_brush_);
        }
        if (target == launcher_label_ ||
            target == command_label_ || target == chat_hint_label_ || target == terminal_hint_label_) {
            SetTextColor(hdc, kLabelColor);
            SetBkMode(hdc, TRANSPARENT);
            return reinterpret_cast<LRESULT>(
                (target == chat_hint_label_ || target == terminal_hint_label_) ? panel_brush_ : toolbar_brush_);
        }
        if (target == team_mode_label_) {
            SetTextColor(hdc, kErasmusColor);
            SetBkMode(hdc, TRANSPARENT);
            return reinterpret_cast<LRESULT>(toolbar_brush_);
        }
        if (target == fenrus_label_) {
            SetTextColor(hdc, kFenrusColor);
            SetBkMode(hdc, TRANSPARENT);
            return reinterpret_cast<LRESULT>(toolbar_brush_);
        }
        if (target == terminal_meta_label_) {
            SetTextColor(hdc, kDimText);
            SetBkMode(hdc, TRANSPARENT);
            return reinterpret_cast<LRESULT>(panel_brush_);
        }
        if (target == danger_check_) {
            SetTextColor(hdc, kDimText);
            SetBkMode(hdc, TRANSPARENT);
            return reinterpret_cast<LRESULT>(toolbar_brush_);
        }
        SetTextColor(hdc, kTextColor);
        SetBkColor(hdc, kEditBg);
        SetBkMode(hdc, OPAQUE);
        return reinterpret_cast<LRESULT>(edit_brush_);
    }
    case WM_CTLCOLORBTN: {
        HDC hdc = reinterpret_cast<HDC>(wp);
        HWND target = reinterpret_cast<HWND>(lp);
        if (target == danger_check_ || target == terminal_trace_check_) {
            SetTextColor(hdc, target == terminal_trace_check_ ? kTextColor : kDimText);
            SetBkMode(hdc, TRANSPARENT);
            return reinterpret_cast<LRESULT>(target == terminal_trace_check_ ? panel_brush_ : toolbar_brush_);
        }
        break;
    }
    case WM_CTLCOLORLISTBOX: {
        HDC hdc = reinterpret_cast<HDC>(wp);
        SetTextColor(hdc, kTextColor);
        SetBkColor(hdc, kEditBg);
        return reinterpret_cast<LRESULT>(edit_brush_);
    }
    case WM_ERASEBKGND: {
        HDC hdc = reinterpret_cast<HDC>(wp);
        RECT rc{};
        GetClientRect(hwnd, &rc);
        FillRect(hdc, &rc, bg_brush_);
        return 1;
    }
    case WM_CLOSE:
        noteShutdownReason("wm_close");
        appendRunLogEvent("wm_close");
        beginShutdown();
        break;
    case WM_QUERYENDSESSION:
        noteShutdownReason("query_end_session");
        appendRunLogEvent("query_end_session", std::to_string(static_cast<unsigned long long>(lp)));
        return TRUE;
    case WM_ENDSESSION:
        if (wp) {
            noteShutdownReason("end_session");
            appendRunLogEvent("end_session", std::to_string(static_cast<unsigned long long>(lp)));
        }
        return 0;
    case WM_DESTROY:
        onDestroy();
        PostQuitMessage(0);
        return 0;
    }
    return DefWindowProcW(hwnd, msg, wp, lp);
    } catch (const std::exception& e) {
        std::string what = e.what();
        std::wstring wmsg = L"Caught exception in message handler (msg=" +
            std::to_wstring(msg) + L"):\n" + std::wstring(what.begin(), what.end());
        addChatLine(L"System", wmsg, kErrorColor);
        OutputDebugStringW((wmsg + L"\n").c_str());
        return DefWindowProcW(hwnd, msg, wp, lp);
    } catch (...) {
        std::wstring wmsg = L"Caught unknown exception in message handler (msg=" +
            std::to_wstring(msg) + L")";
        addChatLine(L"System", wmsg, kErrorColor);
        OutputDebugStringW((wmsg + L"\n").c_str());
        return DefWindowProcW(hwnd, msg, wp, lp);
    }
}

void AppWindow::onCommand(WORD id, WORD code) {
    switch (id) {
    case IDC_RESTORE_BUTTON:
        if (code == BN_CLICKED) {
            showRecentRestoreMenu();
        }
        break;
    case IDC_CHAT_SEND:
        if (code == BN_CLICKED) {
            sendChatToErasmus();
        }
        break;
    case IDC_TERMINAL_SEND:
        if (code == BN_CLICKED) {
            sendTerminalInputToSelectedAgent();
        }
        break;
    case IDC_TERMINAL_PRESET_SEND:
        if (code == BN_CLICKED) {
            sendTerminalPresetToSelectedAgent();
        }
        break;
    case IDC_TERMINAL_MODE:
        if (code == CBN_SELCHANGE) {
            TerminalPresentationMode mode = TerminalPresentationMode::Raw;
            switch (ComboBox_GetCurSel(terminal_mode_combo_)) {
            case 1:
                mode = TerminalPresentationMode::Mixed;
                break;
            case 2:
                mode = TerminalPresentationMode::Readable;
                break;
            default:
                mode = TerminalPresentationMode::Raw;
                break;
            }
            setTerminalPresentationMode(mode);
        }
        break;
    case IDC_TERMINAL_PRESET:
        if (code == CBN_DBLCLK) {
            sendTerminalPresetToSelectedAgent();
        }
        break;
    case IDC_TERMINAL_TRACE:
        if (code == BN_CLICKED) {
            unsigned long long start_tick = GetTickCount64();
            terminal_show_low_signal_ = Button_GetCheck(terminal_trace_check_) == BST_CHECKED;
            renderSelectedTerminalReadable();
            refreshTerminalPresentationVisibility();
            appendUiTraceTiming("trace_toggle", GetTickCount64() - start_tick,
                std::string("enabled=") + (terminal_show_low_signal_ ? "1" : "0"));
        }
        break;
    case IDC_LAUNCHER_COMBO:
        if (code == CBN_SELCHANGE && !suppress_profile_ui_sync_) {
            if (console_wrapper_mode_) {
                syncConsoleStartupProfileFromUi();
                break;
            }
            LaunchProfile previous_default = default_profile_;
            default_profile_ = buildProfileFromToolbar(false);
            syncManagedFenrusLauncherOverride();
            handleSharedLauncherChange(previous_default);
        }
        break;
    case IDC_FENRUS_LAUNCHER_COMBO:
        if (code == CBN_SELCHANGE && !suppress_profile_ui_sync_) {
            if (console_wrapper_mode_) {
                syncConsoleStartupProfileFromUi();
                break;
            }
            int index = ComboBox_GetCurSel(fenrus_combo_);
            if (index <= 0) {
                setFenrusLauncherSelection(std::nullopt, false, true);
            } else {
                setFenrusLauncherSelection(presetFromComboIndex(index - 1), true, true);
            }
        }
        break;
    case IDC_TEAM_MODE:
        if (code == CBN_SELCHANGE && !suppress_profile_ui_sync_) {
            if (console_wrapper_mode_) {
                syncConsoleStartupProfileFromUi();
                break;
            }
            wf_->run_mode = teamRunModeFromComboIndex(ComboBox_GetCurSel(team_mode_combo_));
        }
        break;
    case IDC_COMMAND_EDIT:
        if (code == EN_CHANGE && !suppress_profile_ui_sync_) {
            if (console_wrapper_mode_) {
                syncConsoleStartupProfileFromUi();
                break;
            }
            LaunchProfile previous_default = default_profile_;
            default_profile_ = buildProfileFromToolbar(false);
            syncManagedFenrusLauncherOverride();
            if (default_profile_.preset == LaunchPreset::Codex &&
                previous_default.preset == LaunchPreset::Codex) {
                handleSharedLauncherChange(previous_default);
            } else {
                syncOverridesWithDefaultLauncher(previous_default);
            }
        }
        break;
    case IDC_DANGER_CHECK:
        if (code == BN_CLICKED && !suppress_profile_ui_sync_) {
            if (console_wrapper_mode_) {
                syncConsoleStartupProfileFromUi();
                break;
            }
            LaunchProfile previous_default = default_profile_;
            default_profile_ = buildProfileFromToolbar(false);
            syncManagedFenrusLauncherOverride();
            if (default_profile_.preset == LaunchPreset::Codex &&
                previous_default.preset == LaunchPreset::Codex) {
                handleSharedLauncherChange(previous_default);
            } else {
                syncOverridesWithDefaultLauncher(previous_default);
            }
        }
        break;
    case IDM_AGENT_USE_DEFAULT:
        applyProfileToAgent(selected_agent_id_, LaunchProfile{}, true);
        break;
    case IDM_AGENT_OVERRIDE_CURRENT:
        applyProfileToAgent(selected_agent_id_, buildProfileFromToolbar(false), false);
        break;
    case IDM_AGENT_FORCE_CLAUDE_CODE: {
        LaunchProfile profile = buildProfileFromToolbar(false);
        profile.preset = LaunchPreset::ClaudeCode;
        profile.interactive_backend = SessionBackend::StreamJson;
        profile = normalizeLaunchProfileForTeamApp(profile);
        applyProfileToAgent(selected_agent_id_, profile, false);
        break;
    }
    case IDM_AGENT_FORCE_CODEX: {
        LaunchProfile profile = buildProfileFromToolbar(false);
        profile.preset = LaunchPreset::Codex;
        profile.interactive_backend = SessionBackend::ConPty;
        profile = normalizeLaunchProfileForTeamApp(profile);
        applyProfileToAgent(selected_agent_id_, profile, false);
        break;
    }
    case IDM_AGENT_FORCE_CLAUDE: {
        LaunchProfile profile = buildProfileFromToolbar(false);
        profile.preset = LaunchPreset::ClaudeLegacy;
        profile.interactive_backend = SessionBackend::LegacyPipe;
        if (profile.command.empty()) {
            profile.command = "claude";
        }
        profile = normalizeLaunchProfileForTeamApp(profile);
        applyProfileToAgent(selected_agent_id_, profile, false);
        break;
    }
    case IDM_SELF_REBUILD:
        scheduleSelfRebuild();
        break;
    default:
        if (id >= IDM_RECENT_RESTORE_BASE &&
            id < IDM_RECENT_RESTORE_BASE + static_cast<WORD>(kMaxRecentRestoreSessions)) {
            size_t index = static_cast<size_t>(id - IDM_RECENT_RESTORE_BASE);
            if (index < wf_->recent_restore_entries.size()) {
                restoreSessionFromPath(wf_->recent_restore_entries[index].state_path, true);
            }
            break;
        }
        break;
    }
}



