#define NOMINMAX
#define WIN32_LEAN_AND_MEAN

#include "gui/gui_main.h"
#include "gui/gui_resources.h"
#include "gui/darktheme.h"

#include <commctrl.h>
#include <windowsx.h>
#include <shellapi.h>
#include <spdlog/spdlog.h>
#include <nlohmann/json.hpp>

#include <algorithm>
#include <thread>
#include <fstream>
#include <chrono>
#include <ctime>
#include <sstream>
#include <iomanip>

#pragma comment(lib, "comctl32.lib")
#pragma comment(lib, "uxtheme.lib")

namespace wizard::gui {

// Wizard ASCII art frames — Quest for Glory Erasmus style
// Pointy hat, bushy beard, star-topped staff, robes
static const wchar_t* kWizardIdle[] = {
    L"        *",
    L"       /|\\",
    L"      / | \\",
    L"     /  |  \\",
    L"    /  \\*/  \\",
    L"   /___/\\____\\",
    L"      (oo)",
    L"    /{|||||}\\",
    L"   | {|||||} |",
    L"    \\{|||||}/",
    L"   __|/  \\|__",
    L"  /  |    |  \\",
    L"     | ++ |",
    L"     |/  \\|",
    L"    _/    \\_",
    L"   /________\\",
    L"",
    L"  ~ Erasmus ~",
};

static const wchar_t* kWizardCasting[] = {
    L"        *",
    L"       /|\\  . *",
    L"      / | \\  * .",
    L"     /  |  \\ . *",
    L"    /  \\*/  \\",
    L"   /___/\\____\\",
    L"      (oo)  *",
    L"    /{|||||}-->*",
    L"   | {|||||} * .",
    L"    \\{|||||}/  *",
    L"   __|/  \\|__",
    L"  /  |    |  \\",
    L"     | ++ |",
    L"     |/  \\|",
    L"    _/    \\_",
    L"   /________\\",
    L"",
    L"  ~ casting ~",
};

static constexpr int kWizardLines = 18;

MainWindow::MainWindow(std::shared_ptr<core::Engine> engine)
    : engine_(std::move(engine)) {}

int MainWindow::run(HINSTANCE hInstance, int nCmdShow) {
    // Init common controls
    INITCOMMONCONTROLSEX icc = {sizeof(icc), ICC_TAB_CLASSES | ICC_LISTVIEW_CLASSES};
    InitCommonControlsEx(&icc);

    // Enable dark controls
    enableDarkControls();

    // Register window class
    WNDCLASSEXW wc = {};
    wc.cbSize = sizeof(wc);
    wc.style = CS_HREDRAW | CS_VREDRAW;
    wc.lpfnWndProc = wndProc;
    wc.hInstance = hInstance;
    wc.hCursor = LoadCursorW(nullptr, reinterpret_cast<LPCWSTR>(IDC_ARROW));
    wc.hbrBackground = nullptr;
    wc.lpszMenuName = MAKEINTRESOURCEW(IDR_MAINMENU);
    wc.lpszClassName = L"WizardErasmusMain";
    wc.hIcon = LoadIconW(hInstance, MAKEINTRESOURCEW(IDI_WIZARD_ICON));
    if (!wc.hIcon) wc.hIcon = LoadIconW(nullptr, reinterpret_cast<LPCWSTR>(IDI_APPLICATION));

    RegisterClassExW(&wc);

    // Create window
    hwnd_ = CreateWindowExW(
        0, L"WizardErasmusMain", L"Wizard Erasmus",
        WS_OVERLAPPEDWINDOW,
        CW_USEDEFAULT, CW_USEDEFAULT, kWindowWidth, kWindowHeight,
        nullptr, nullptr, hInstance, this);

    if (!hwnd_) return 1;

    ShowWindow(hwnd_, nCmdShow);
    UpdateWindow(hwnd_);

    // Simple message loop — Enter is handled by Edit subclass proc
    MSG msg;
    while (GetMessageW(&msg, nullptr, 0, 0)) {
        TranslateMessage(&msg);
        DispatchMessageW(&msg);
    }

    return static_cast<int>(msg.wParam);
}

LRESULT CALLBACK MainWindow::wndProc(HWND hwnd, UINT msg, WPARAM wParam, LPARAM lParam) {
    MainWindow* self = nullptr;

    if (msg == WM_CREATE) {
        auto cs = reinterpret_cast<CREATESTRUCTW*>(lParam);
        self = static_cast<MainWindow*>(cs->lpCreateParams);
        SetWindowLongPtrW(hwnd, GWLP_USERDATA, reinterpret_cast<LONG_PTR>(self));
    } else {
        self = reinterpret_cast<MainWindow*>(GetWindowLongPtrW(hwnd, GWLP_USERDATA));
    }

    if (self) {
        return self->handleMessage(hwnd, msg, wParam, lParam);
    }
    return DefWindowProcW(hwnd, msg, wParam, lParam);
}

// Edit control subclass — intercepts Enter key to trigger Send
LRESULT CALLBACK MainWindow::editSubclassProc(HWND hwnd, UINT msg, WPARAM wParam, LPARAM lParam) {
    auto* self = reinterpret_cast<MainWindow*>(GetWindowLongPtrW(hwnd, GWLP_USERDATA));
    if (!self) return DefWindowProcW(hwnd, msg, wParam, lParam);

    if (msg == WM_KEYDOWN && wParam == VK_RETURN) {
        self->onSend();
        return 0;  // Consume the Enter key
    }

    // Pass everything else to the original Edit proc
    return CallWindowProcW(self->orig_edit_proc_, hwnd, msg, wParam, lParam);
}

LRESULT MainWindow::handleMessage(HWND hwnd, UINT msg, WPARAM wParam, LPARAM lParam) {
    switch (msg) {
    case WM_CREATE:
        onCreate(hwnd);
        return 0;

    case WM_SIZE: {
        int w = LOWORD(lParam);
        int h = HIWORD(lParam);
        onSize(w, h);
        return 0;
    }

    case WM_PAINT: {
        PAINTSTRUCT ps;
        HDC hdc = BeginPaint(hwnd, &ps);
        onPaint(hdc);
        EndPaint(hwnd, &ps);
        return 0;
    }

    case WM_CTLCOLORSTATIC:
    case WM_CTLCOLOREDIT: {
        HDC hdc = reinterpret_cast<HDC>(wParam);
        SetTextColor(hdc, colors::TEXT_DEFAULT);
        SetBkColor(hdc, colors::BG_INPUT);
        if (!bg_brush_) bg_brush_ = CreateSolidBrush(colors::BG_INPUT);
        return reinterpret_cast<LRESULT>(bg_brush_);
    }

    case WM_CTLCOLORBTN: {
        HDC hdc = reinterpret_cast<HDC>(wParam);
        SetTextColor(hdc, colors::TEXT_YELLOW);
        SetBkColor(hdc, colors::BG_BUTTON);
        static HBRUSH btn_brush = CreateSolidBrush(colors::BG_BUTTON);
        return reinterpret_cast<LRESULT>(btn_brush);
    }

    case WM_ERASEBKGND: {
        HDC hdc = reinterpret_cast<HDC>(wParam);
        RECT rc;
        GetClientRect(hwnd, &rc);
        HBRUSH brush = CreateSolidBrush(colors::BG_BLACK);
        FillRect(hdc, &rc, brush);
        DeleteObject(brush);
        return 1;
    }

    case WM_COMMAND:
        switch (LOWORD(wParam)) {
        case IDC_SEND_BUTTON:
            onSend();
            return 0;
        case IDM_FILE_QUIT:
            PostQuitMessage(0);
            return 0;
        case IDM_VIEW_CLEAR:
            onClear();
            return 0;
        case IDM_TRAY_RESTORE:
            ShowWindow(hwnd, SW_SHOW);
            ShowWindow(hwnd, SW_RESTORE);
            SetForegroundWindow(hwnd);
            minimized_to_tray_ = false;
            return 0;
        case IDM_TRAY_QUIT:
            DestroyWindow(hwnd);
            return 0;
        case IDM_HELP_ABOUT:
            MessageBoxW(hwnd,
                L"Wizard Erasmus v0.1.0\n\n"
                L"Secure AI-powered coding assistant.\n"
                L"Security Governor protects your data.\n\n"
                L"No mail. No messages. No passwords.\n"
                L"Only code.",
                L"About Wizard Erasmus", MB_OK | MB_ICONINFORMATION);
            return 0;
        }
        // Handle Enter key in input
        if (LOWORD(wParam) == IDC_CHAT_INPUT && HIWORD(wParam) == EN_CHANGE) {
            return 0;
        }
        break;

    case WM_DRAWITEM: {
        auto* dis = reinterpret_cast<DRAWITEMSTRUCT*>(lParam);
        if (dis->CtlID == IDC_TAB_CONTROL) {
            // Owner-draw tab for dark theme
            bool selected = (dis->itemState & ODS_SELECTED) != 0;
            HBRUSH bg = CreateSolidBrush(selected ? colors::BG_PANEL : colors::BG_BLACK);
            FillRect(dis->hDC, &dis->rcItem, bg);
            DeleteObject(bg);

            // Bottom highlight for selected tab
            if (selected) {
                HPEN pen = CreatePen(PS_SOLID, 2, colors::TEXT_YELLOW);
                HPEN old = static_cast<HPEN>(SelectObject(dis->hDC, pen));
                MoveToEx(dis->hDC, dis->rcItem.left, dis->rcItem.bottom - 1, nullptr);
                LineTo(dis->hDC, dis->rcItem.right, dis->rcItem.bottom - 1);
                SelectObject(dis->hDC, old);
                DeleteObject(pen);
            }

            // Draw tab text
            wchar_t text[64] = {};
            TCITEMW tci = {};
            tci.mask = TCIF_TEXT;
            tci.pszText = text;
            tci.cchTextMax = 64;
            TabCtrl_GetItem(tab_ctrl_, dis->itemID, &tci);

            SetBkMode(dis->hDC, TRANSPARENT);
            SetTextColor(dis->hDC, selected ? colors::TEXT_YELLOW : colors::TAB_INACTIVE);
            SelectObject(dis->hDC, font_ui_);
            DrawTextW(dis->hDC, text, -1, &dis->rcItem,
                      DT_CENTER | DT_VCENTER | DT_SINGLELINE);
            return TRUE;
        }
        break;
    }

    case WM_NOTIFY: {
        auto nmhdr = reinterpret_cast<NMHDR*>(lParam);
        if (nmhdr->idFrom == IDC_TAB_CONTROL && nmhdr->code == TCN_SELCHANGE) {
            int tab = TabCtrl_GetCurSel(tab_ctrl_);
            onTab(tab);
        }
        return 0;
    }

    case WM_MOUSEWHEEL: {
        int delta = GET_WHEEL_DELTA_WPARAM(wParam);
        chat_scroll_offset_ -= delta / 2;  // Scroll speed
        if (chat_scroll_offset_ < 0) chat_scroll_offset_ = 0;
        InvalidateRect(hwnd, nullptr, TRUE);
        return 0;
    }

    case WM_KEYDOWN:
        if (wParam == VK_RETURN) {
            onSend();
            return 0;
        }
        break;

    case WM_APP + 1: {
        // Response from Claude CLI background thread
        auto* resp = reinterpret_cast<std::wstring*>(wParam);
        if (resp) {
            addChatLine(L"Wizard", *resp, colors::WIZARD_MSG);
            delete resp;
        }
        wizard_casting_ = false;
        SetWindowTextW(status_label_, L"Ready.");
        saveConversation();
        InvalidateRect(hwnd, nullptr, TRUE);
        return 0;
    }

    case WM_APP + 2: {
        // Tool event from background thread — add to tool log ListView
        auto* entry = reinterpret_cast<ToolLogEntry*>(wParam);
        if (entry) {
            // Add to ListView using wide-char messages
            int idx = ListView_GetItemCount(tool_log_);
            LVITEMW item = {};
            item.mask = LVIF_TEXT;
            item.iItem = idx;
            item.pszText = const_cast<LPWSTR>(entry->time.c_str());
            SendMessageW(tool_log_, LVM_INSERTITEMW, 0, reinterpret_cast<LPARAM>(&item));

            LVITEMW sub = {};
            sub.mask = LVIF_TEXT;
            sub.iItem = idx;
            sub.iSubItem = 1;
            sub.pszText = const_cast<LPWSTR>(entry->tool.c_str());
            SendMessageW(tool_log_, LVM_SETITEMTEXTW, idx, reinterpret_cast<LPARAM>(&sub));
            sub.iSubItem = 2;
            sub.pszText = const_cast<LPWSTR>(entry->verdict.c_str());
            SendMessageW(tool_log_, LVM_SETITEMTEXTW, idx, reinterpret_cast<LPARAM>(&sub));
            sub.iSubItem = 3;
            sub.pszText = const_cast<LPWSTR>(entry->target.c_str());
            SendMessageW(tool_log_, LVM_SETITEMTEXTW, idx, reinterpret_cast<LPARAM>(&sub));

            // Also add a status line in chat
            COLORREF clr = entry->verdict == L"ALLOW" ? colors::SECURITY_OK :
                           entry->verdict == L"DENY"  ? colors::SECURITY_DENY :
                                                         colors::TOOL_STATUS;
            addChatLine(L"Tool", entry->tool + L" -> " + entry->verdict +
                        (entry->target.empty() ? L"" : L" (" + entry->target + L")"),
                        clr, true);

            // Auto-scroll tool log to bottom
            ListView_EnsureVisible(tool_log_, idx, FALSE);
            delete entry;
        }
        return 0;
    }

    case WM_TIMER:
        onTimer(wParam);
        return 0;

    case WM_SYSCOMMAND:
        // Minimize to tray instead of taskbar
        if (wParam == SC_MINIMIZE) {
            ShowWindow(hwnd, SW_HIDE);
            minimized_to_tray_ = true;
            return 0;
        }
        break;

    case WM_TRAYICON:
        if (lParam == WM_LBUTTONDBLCLK) {
            // Double-click tray icon: restore window
            ShowWindow(hwnd, SW_SHOW);
            ShowWindow(hwnd, SW_RESTORE);
            SetForegroundWindow(hwnd);
            minimized_to_tray_ = false;
        } else if (lParam == WM_RBUTTONUP) {
            showTrayMenu();
        }
        return 0;

    case WM_DESTROY:
        saveConversation();
        removeTrayIcon();
        if (font_mono_) DeleteObject(font_mono_);
        if (font_mono_bold_) DeleteObject(font_mono_bold_);
        if (font_ui_) DeleteObject(font_ui_);
        if (font_input_) DeleteObject(font_input_);
        if (bg_brush_) DeleteObject(bg_brush_);
        KillTimer(hwnd, IDT_ANIMATION);
        KillTimer(hwnd, IDT_AUDIT_REFRESH);
        KillTimer(hwnd, IDT_STATUS_UPDATE);
        PostQuitMessage(0);
        return 0;
    }

    return DefWindowProcW(hwnd, msg, wParam, lParam);
}

void MainWindow::onCreate(HWND hwnd) {
    enableDarkTitleBar(hwnd);

    // Create fonts
    font_mono_ = CreateFontW(
        -fonts::CHAT_SIZE, 0, 0, 0, FW_NORMAL, FALSE, FALSE, FALSE,
        DEFAULT_CHARSET, OUT_DEFAULT_PRECIS, CLIP_DEFAULT_PRECIS,
        CLEARTYPE_QUALITY, FIXED_PITCH | FF_MODERN, fonts::MONOSPACE);

    font_mono_bold_ = CreateFontW(
        -fonts::CHAT_SIZE, 0, 0, 0, FW_BOLD, FALSE, FALSE, FALSE,
        DEFAULT_CHARSET, OUT_DEFAULT_PRECIS, CLIP_DEFAULT_PRECIS,
        CLEARTYPE_QUALITY, FIXED_PITCH | FF_MODERN, fonts::MONOSPACE);

    font_ui_ = CreateFontW(
        -fonts::LABEL_SIZE, 0, 0, 0, FW_NORMAL, FALSE, FALSE, FALSE,
        DEFAULT_CHARSET, OUT_DEFAULT_PRECIS, CLIP_DEFAULT_PRECIS,
        CLEARTYPE_QUALITY, DEFAULT_PITCH | FF_SWISS, fonts::UI_FONT);

    font_input_ = CreateFontW(
        -fonts::INPUT_SIZE, 0, 0, 0, FW_NORMAL, FALSE, FALSE, FALSE,
        DEFAULT_CHARSET, OUT_DEFAULT_PRECIS, CLIP_DEFAULT_PRECIS,
        CLEARTYPE_QUALITY, FIXED_PITCH | FF_MODERN, fonts::MONOSPACE);

    HINSTANCE hInst = reinterpret_cast<HINSTANCE>(GetWindowLongPtrW(hwnd, GWLP_HINSTANCE));

    // Tab control (owner-drawn for dark theme)
    tab_ctrl_ = CreateWindowExW(0, WC_TABCONTROLW, L"",
        WS_CHILD | WS_VISIBLE | TCS_OWNERDRAWFIXED,
        10, 10, 700, 30,
        hwnd, reinterpret_cast<HMENU>(IDC_TAB_CONTROL), hInst, nullptr);
    SendMessageW(tab_ctrl_, WM_SETFONT, reinterpret_cast<WPARAM>(font_ui_), TRUE);

    TCITEMW tab_item = {};
    tab_item.mask = TCIF_TEXT;

    tab_item.pszText = const_cast<LPWSTR>(L"Chat");
    TabCtrl_InsertItem(tab_ctrl_, 0, &tab_item);

    tab_item.pszText = const_cast<LPWSTR>(L"Tools");
    TabCtrl_InsertItem(tab_ctrl_, 1, &tab_item);

    tab_item.pszText = const_cast<LPWSTR>(L"Audit");
    TabCtrl_InsertItem(tab_ctrl_, 2, &tab_item);

    // Status label
    status_label_ = CreateWindowExW(0, L"STATIC",
        L"Ready.",
        WS_CHILD | WS_VISIBLE | SS_LEFT,
        10, 650, 700, 20,
        hwnd, reinterpret_cast<HMENU>(IDC_STATUS_LABEL), hInst, nullptr);
    SendMessageW(status_label_, WM_SETFONT, reinterpret_cast<WPARAM>(font_ui_), TRUE);

    // Chat input
    chat_input_ = CreateWindowExW(WS_EX_CLIENTEDGE, L"EDIT", L"",
        WS_CHILD | WS_VISIBLE | ES_AUTOHSCROLL,
        10, 610, 780, 28,
        hwnd, reinterpret_cast<HMENU>(IDC_CHAT_INPUT), hInst, nullptr);
    SendMessageW(chat_input_, WM_SETFONT, reinterpret_cast<WPARAM>(font_input_), TRUE);

    // Subclass the edit control to intercept Enter key
    SetWindowLongPtrW(chat_input_, GWLP_USERDATA, reinterpret_cast<LONG_PTR>(this));
    orig_edit_proc_ = reinterpret_cast<WNDPROC>(
        SetWindowLongPtrW(chat_input_, GWLP_WNDPROC,
                          reinterpret_cast<LONG_PTR>(editSubclassProc)));

    // Send button
    send_button_ = CreateWindowExW(0, L"BUTTON", L"Send",
        WS_CHILD | WS_VISIBLE | BS_PUSHBUTTON,
        800, 610, 80, 28,
        hwnd, reinterpret_cast<HMENU>(IDC_SEND_BUTTON), hInst, nullptr);
    SendMessageW(send_button_, WM_SETFONT, reinterpret_cast<WPARAM>(font_mono_bold_), TRUE);

    // Tool log (hidden initially, shown on Tools tab)
    setupToolLog(hwnd, hInst);

    // Audit log (hidden initially, shown on Audit tab)
    setupAuditLog(hwnd, hInst);

    // Animation timer
    SetTimer(hwnd, IDT_ANIMATION, 500, nullptr);

    // Audit refresh timer (every 2 seconds)
    SetTimer(hwnd, IDT_AUDIT_REFRESH, 2000, nullptr);

    // Wire up tool event callback from engine
    engine_->setToolEventCallback([this](const core::ToolEvent& event) {
        addToolLogEntry(event);
    });

    // System tray icon
    createTrayIcon();

    // Status update timer (every 5 seconds)
    SetTimer(hwnd, IDT_STATUS_UPDATE, 5000, nullptr);

    // Load previous conversation or show welcome
    loadConversation();
    if (chat_lines_.empty()) {
        addChatLine(L"Wizard", L"Greetings! I am Wizard Erasmus, your secure coding assistant.",
                    colors::WIZARD_MSG);
        addChatLine(L"Wizard",
            L"I can browse files, take screenshots, interact with IDEs, and run builds.",
            colors::WIZARD_MSG);
        addChatLine(L"Wizard",
            L"I will NEVER access your mail, messages, passwords, or make purchases.",
            colors::SECURITY_OK);
    }

    // Load existing audit log entries
    refreshAuditLog();

    // Trigger initial layout
    RECT rc;
    GetClientRect(hwnd, &rc);
    onSize(rc.right, rc.bottom);
}

void MainWindow::onSize(int width, int height) {
    if (!tab_ctrl_) return;

    int margin = 10;
    int tab_h = 35;
    int input_h = 28;
    int status_h = 20;
    int wizard_w = 160;  // Width for wizard canvas on the right

    // Tab control
    MoveWindow(tab_ctrl_, margin, margin, width - wizard_w - margin * 2, tab_h, TRUE);

    int list_h = height - tab_h - input_h - status_h - margin * 5;
    int list_w = width - wizard_w - margin * 2;

    // Tool log (for Tools tab)
    MoveWindow(tool_log_, margin, margin + tab_h + 5, list_w, list_h, TRUE);

    // Audit log (for Audit tab)
    MoveWindow(audit_log_, margin, margin + tab_h + 5, list_w, list_h, TRUE);

    // Chat input
    MoveWindow(chat_input_, margin, height - input_h - status_h - margin * 2,
               width - wizard_w - 100 - margin * 2, input_h, TRUE);

    // Send button
    MoveWindow(send_button_,
               width - wizard_w - 90 - margin,
               height - input_h - status_h - margin * 2,
               80, input_h, TRUE);

    // Status
    MoveWindow(status_label_, margin, height - status_h - margin,
               width - margin * 2, status_h, TRUE);

    InvalidateRect(hwnd_, nullptr, TRUE);
}

void MainWindow::onPaint(HDC hdc) {
    RECT rc;
    GetClientRect(hwnd_, &rc);

    // Draw chat area (custom painted, not a control)
    if (current_tab_ == 0) {
        int wizard_w = 160;
        int tab_h = 45;
        int input_area = 70;
        RECT chat_rc = {
            10,
            tab_h + 10,
            rc.right - wizard_w - 10,
            rc.bottom - input_area
        };
        paintChat(hdc, chat_rc);

        // Wizard canvas on the right
        RECT wizard_rc = {
            rc.right - wizard_w,
            10,
            rc.right - 5,
            rc.bottom - input_area
        };
        paintWizardCanvas(hdc, wizard_rc);
    }
}

void MainWindow::paintChat(HDC hdc, RECT rc) {
    // Dark background for chat area
    HBRUSH bg = CreateSolidBrush(colors::BG_DARK);
    FillRect(hdc, &rc, bg);
    DeleteObject(bg);

    // Border
    HPEN pen = CreatePen(PS_SOLID, 1, colors::BORDER);
    HPEN old_pen = static_cast<HPEN>(SelectObject(hdc, pen));
    MoveToEx(hdc, rc.left, rc.top, nullptr);
    LineTo(hdc, rc.right, rc.top);
    LineTo(hdc, rc.right, rc.bottom);
    LineTo(hdc, rc.left, rc.bottom);
    LineTo(hdc, rc.left, rc.top);
    SelectObject(hdc, old_pen);
    DeleteObject(pen);

    // Clip to chat area
    HRGN clip = CreateRectRgn(rc.left + 1, rc.top + 1, rc.right - 1, rc.bottom - 1);
    SelectClipRgn(hdc, clip);

    SetBkMode(hdc, TRANSPARENT);
    HFONT old_font = static_cast<HFONT>(SelectObject(hdc, font_mono_));

    std::lock_guard lock(chat_mutex_);

    int line_height = fonts::CHAT_SIZE + 6;
    int content_width = rc.right - rc.left - 20;
    int prefix_width = 10 * (fonts::CHAT_SIZE * 2 / 3);  // approx width of "Wizard> "

    // Calculate total height for all messages (for scroll)
    int total_height = 0;
    for (const auto& line : chat_lines_) {
        // Measure text height with word wrap
        SelectObject(hdc, font_mono_);
        RECT measure_rc = {0, 0, content_width - prefix_width, 0};
        int text_h = DrawTextW(hdc, line.text.c_str(), static_cast<int>(line.text.size()),
                               &measure_rc, DT_CALCRECT | DT_WORDBREAK | DT_LEFT);
        total_height += std::max(line_height, text_h + 4);
    }

    // Auto-scroll to bottom unless user scrolled up
    int visible_height = rc.bottom - rc.top - 10;
    int max_scroll = std::max(0, total_height - visible_height);
    if (chat_scroll_offset_ < 0) chat_scroll_offset_ = 0;
    if (chat_scroll_offset_ > max_scroll) chat_scroll_offset_ = max_scroll;

    // If not manually scrolled, auto-scroll to bottom
    if (total_height > visible_height && chat_scroll_offset_ >= max_scroll - line_height * 2) {
        chat_scroll_offset_ = max_scroll;
    }

    int y = rc.top + 5 - chat_scroll_offset_;

    for (const auto& line : chat_lines_) {
        // Measure text with word wrap
        SelectObject(hdc, font_mono_);
        RECT measure_rc = {0, 0, content_width - prefix_width, 0};
        int text_h = DrawTextW(hdc, line.text.c_str(), static_cast<int>(line.text.size()),
                               &measure_rc, DT_CALCRECT | DT_WORDBREAK | DT_LEFT);
        int block_h = std::max(line_height, text_h + 4);

        // Skip if above viewport
        if (y + block_h < rc.top) {
            y += block_h;
            continue;
        }
        // Stop if below viewport
        if (y > rc.bottom) break;

        // Draw sender prefix in bold with color
        SelectObject(hdc, font_mono_bold_);
        SetTextColor(hdc, line.color);
        std::wstring prefix = line.sender + L"> ";
        TextOutW(hdc, rc.left + 8, y, prefix.c_str(), static_cast<int>(prefix.size()));

        // Measure prefix width
        SIZE sz;
        GetTextExtentPoint32W(hdc, prefix.c_str(), static_cast<int>(prefix.size()), &sz);

        // Draw text with word wrap
        SelectObject(hdc, font_mono_);
        SetTextColor(hdc, line.is_tool_status ? colors::TOOL_STATUS : colors::TEXT_DEFAULT);

        RECT text_rc = {rc.left + 8 + sz.cx, y, rc.right - 8, y + block_h};
        DrawTextW(hdc, line.text.c_str(), static_cast<int>(line.text.size()),
                  &text_rc, DT_LEFT | DT_WORDBREAK);

        y += block_h;
    }

    // Typing indicator
    if (wizard_casting_) {
        SelectObject(hdc, font_mono_);
        SetTextColor(hdc, colors::TOOL_STATUS);
        // Blinking dots
        const wchar_t* dots[] = {L".", L"..", L"..."};
        std::wstring indicator = L"Wizard is thinking" + std::wstring(dots[wizard_frame_ % 3]);
        TextOutW(hdc, rc.left + 8, y, indicator.c_str(), static_cast<int>(indicator.size()));
    }

    SelectClipRgn(hdc, nullptr);
    DeleteObject(clip);
    SelectObject(hdc, old_font);
}

void MainWindow::paintWizardCanvas(HDC hdc, RECT rc) {
    // Dark panel
    HBRUSH bg = CreateSolidBrush(colors::BG_PANEL);
    FillRect(hdc, &rc, bg);
    DeleteObject(bg);

    // Border
    HPEN pen = CreatePen(PS_SOLID, 1, colors::BORDER);
    HPEN old_pen = static_cast<HPEN>(SelectObject(hdc, pen));
    MoveToEx(hdc, rc.left, rc.top, nullptr);
    LineTo(hdc, rc.right, rc.top);
    LineTo(hdc, rc.right, rc.bottom);
    LineTo(hdc, rc.left, rc.bottom);
    LineTo(hdc, rc.left, rc.top);
    SelectObject(hdc, old_pen);
    DeleteObject(pen);

    // Draw wizard ASCII art
    SetBkMode(hdc, TRANSPARENT);
    HFONT old_font = static_cast<HFONT>(SelectObject(hdc, font_mono_));
    SetTextColor(hdc, wizard_casting_ ? colors::TEXT_YELLOW : colors::TEXT_CYAN);

    const wchar_t** frames = wizard_casting_ ? kWizardCasting : kWizardIdle;
    int y = rc.top + 20;
    int line_height = fonts::CHAT_SIZE + 2;

    for (int i = 0; i < kWizardLines; i++) {
        TextOutW(hdc, rc.left + 10, y, frames[i],
                 static_cast<int>(wcslen(frames[i])));
        y += line_height;
    }

    // Draw Fenrus the rat (Erasmus's familiar) below the wizard
    // Only show if there's enough vertical space
    y += line_height;
    static const wchar_t* kFenrus[] = {
        L"    /\\",
        L"   / /\\",
        L"  (o.o )",
        L"  > ^ <~",
        L"  /| |\\",
        L" (_| |_)",
        L"  Fenrus",
    };
    static constexpr int kFenrusLines = 7;

    if (y + kFenrusLines * line_height < rc.bottom - 10) {
        SetTextColor(hdc, colors::TEXT_ORANGE);
        for (int i = 0; i < kFenrusLines; i++) {
            TextOutW(hdc, rc.left + 30, y, kFenrus[i],
                     static_cast<int>(wcslen(kFenrus[i])));
            y += line_height;
        }
    }

    SelectObject(hdc, old_font);
}

void MainWindow::onSend() {
    wchar_t buffer[4096] = {};
    GetWindowTextW(chat_input_, buffer, 4096);

    std::wstring input(buffer);
    if (input.empty()) return;

    // Clear input
    SetWindowTextW(chat_input_, L"");

    // Add user message to chat
    addChatLine(L"You", input, colors::USER_MSG);

    // Update status
    SetWindowTextW(status_label_, L"Thinking...");
    wizard_casting_ = true;
    InvalidateRect(hwnd_, nullptr, TRUE);

    // Handle slash commands locally
    auto text_utf8 = toUtf8(input);
    if (text_utf8.starts_with("/")) {
        if (text_utf8 == "/help") {
            addChatLine(L"System",
                L"/help - Show commands  |  /tools - List tools  |  "
                L"/status - Session info  |  /clear - Clear chat",
                colors::TOOL_STATUS);
            return;
        }
        if (text_utf8 == "/tools") {
            auto tools_json = engine_->toolRegistry().toClaudeToolsJson();
            for (const auto& tool : tools_json) {
                auto name = toWide(tool.value("name", "?"));
                auto desc = toWide(tool.value("description", "").substr(0, 80));
                addChatLine(L"Tool", name + L" - " + desc, colors::TEXT_CYAN, true);
            }
            return;
        }
        if (text_utf8 == "/status") {
            const auto& s = engine_->session();
            auto status = toWide(std::format(
                "Session: {}  |  Messages: {}  |  Tool calls: {}  |  Tokens: {}",
                s.id.substr(0, 8), s.message_count, s.tool_calls, s.tokens_used));
            addChatLine(L"System", status, colors::TOOL_STATUS);
            return;
        }
        if (text_utf8 == "/clear") {
            onClear();
            return;
        }
        // Unknown slash command — send to wizard anyway
    }

    // Send to engine in background thread
    std::thread([this, text_utf8]() {
        auto response = engine_->processMessage(text_utf8);

        // Post result back to UI thread
        auto* resp_copy = new std::wstring(toWide(response));
        PostMessageW(hwnd_, WM_APP + 1, reinterpret_cast<WPARAM>(resp_copy), 0);
    }).detach();
}

void MainWindow::onClear() {
    {
        std::lock_guard lock(chat_mutex_);
        chat_lines_.clear();
        chat_scroll_offset_ = 0;
    }
    // Delete saved conversation file
    try {
        auto path = conversationPath();
        if (std::filesystem::exists(path))
            std::filesystem::remove(path);
    } catch (...) {}

    // Show fresh welcome
    addChatLine(L"Wizard", L"Chat cleared. How can I help you?", colors::WIZARD_MSG);
    InvalidateRect(hwnd_, nullptr, TRUE);
}

void MainWindow::onTab(int tab_index) {
    current_tab_ = tab_index;

    // Show/hide controls based on tab
    ShowWindow(tool_log_, (tab_index == 1) ? SW_SHOW : SW_HIDE);
    ShowWindow(audit_log_, (tab_index == 2) ? SW_SHOW : SW_HIDE);

    // Show input controls only on Chat tab
    ShowWindow(chat_input_, (tab_index == 0) ? SW_SHOW : SW_HIDE);
    ShowWindow(send_button_, (tab_index == 0) ? SW_SHOW : SW_HIDE);

    // Refresh audit log when switching to Audit tab
    if (tab_index == 2) {
        refreshAuditLog();
    }

    InvalidateRect(hwnd_, nullptr, TRUE);
}

void MainWindow::onTimer(UINT_PTR timer_id) {
    if (timer_id == IDT_ANIMATION) {
        wizard_frame_ = (wizard_frame_ + 1) % 4;

        // Repaint wizard canvas + typing indicator
        InvalidateRect(hwnd_, nullptr, FALSE);
    }
    else if (timer_id == IDT_AUDIT_REFRESH) {
        // Refresh audit log if on Audit tab
        if (current_tab_ == 2) {
            refreshAuditLog();
        }
    }
    else if (timer_id == IDT_STATUS_UPDATE) {
        if (!wizard_casting_) {
            updateStatusBar();
        }
    }
}

void MainWindow::addChatLine(const std::wstring& sender, const std::wstring& text,
                             COLORREF color, bool tool_status) {
    std::lock_guard lock(chat_mutex_);
    chat_lines_.push_back({sender, text, color, tool_status});
    InvalidateRect(hwnd_, nullptr, TRUE);
}

void MainWindow::addToolStatus(const std::wstring& tool, const std::wstring& status) {
    addChatLine(L"Tool", tool + L": " + status, colors::TOOL_STATUS, true);
}

std::wstring MainWindow::toWide(const std::string& s) {
    if (s.empty()) return {};
    int len = MultiByteToWideChar(CP_UTF8, 0, s.c_str(), static_cast<int>(s.size()), nullptr, 0);
    std::wstring result(len, 0);
    MultiByteToWideChar(CP_UTF8, 0, s.c_str(), static_cast<int>(s.size()), result.data(), len);
    return result;
}

std::string MainWindow::toUtf8(const std::wstring& s) {
    if (s.empty()) return {};
    int len = WideCharToMultiByte(CP_UTF8, 0, s.c_str(), static_cast<int>(s.size()),
                                   nullptr, 0, nullptr, nullptr);
    std::string result(len, 0);
    WideCharToMultiByte(CP_UTF8, 0, s.c_str(), static_cast<int>(s.size()),
                         result.data(), len, nullptr, nullptr);
    return result;
}

// ── Tools tab setup ──

void MainWindow::setupToolLog(HWND hwnd, HINSTANCE hInst) {
    tool_log_ = CreateWindowExW(WS_EX_CLIENTEDGE, WC_LISTVIEWW, L"",
        WS_CHILD | LVS_REPORT | LVS_SINGLESEL | LVS_NOSORTHEADER,
        10, 50, 870, 550,
        hwnd, reinterpret_cast<HMENU>(IDC_TOOL_LOG), hInst, nullptr);
    SendMessageW(tool_log_, WM_SETFONT, reinterpret_cast<WPARAM>(font_mono_), TRUE);
    ListView_SetExtendedListViewStyle(tool_log_, LVS_EX_FULLROWSELECT | LVS_EX_GRIDLINES);

    // Set dark background
    ListView_SetBkColor(tool_log_, colors::BG_DARK);
    ListView_SetTextBkColor(tool_log_, colors::BG_DARK);
    ListView_SetTextColor(tool_log_, colors::TEXT_DEFAULT);

    LVCOLUMNW col = {};
    col.mask = LVCF_TEXT | LVCF_WIDTH;
    col.pszText = const_cast<LPWSTR>(L"Time");
    col.cx = 90;
    SendMessageW(tool_log_, LVM_INSERTCOLUMNW, 0, reinterpret_cast<LPARAM>(&col));
    col.pszText = const_cast<LPWSTR>(L"Tool");
    col.cx = 160;
    SendMessageW(tool_log_, LVM_INSERTCOLUMNW, 1, reinterpret_cast<LPARAM>(&col));
    col.pszText = const_cast<LPWSTR>(L"Verdict");
    col.cx = 80;
    SendMessageW(tool_log_, LVM_INSERTCOLUMNW, 2, reinterpret_cast<LPARAM>(&col));
    col.pszText = const_cast<LPWSTR>(L"Target");
    col.cx = 470;
    SendMessageW(tool_log_, LVM_INSERTCOLUMNW, 3, reinterpret_cast<LPARAM>(&col));
}

void MainWindow::addToolLogEntry(const core::ToolEvent& event) {
    // Get current time as HH:MM:SS
    auto now = std::chrono::system_clock::now();
    auto time_t = std::chrono::system_clock::to_time_t(now);
    std::tm tm_buf{};
    localtime_s(&tm_buf, &time_t);
    std::ostringstream oss;
    oss << std::put_time(&tm_buf, "%H:%M:%S");

    auto* entry = new ToolLogEntry{
        .time = toWide(oss.str()),
        .tool = toWide(event.tool_name),
        .verdict = toWide(event.verdict),
        .target = toWide(event.target),
        .result = toWide(event.result),
        .verdict_color = (event.verdict == "ALLOW") ? colors::SECURITY_OK :
                         (event.verdict == "DENY")  ? colors::SECURITY_DENY :
                                                       colors::TOOL_STATUS
    };

    // Post to UI thread
    PostMessageW(hwnd_, WM_APP + 2, reinterpret_cast<WPARAM>(entry), 0);
}

// ── Audit tab setup ──

void MainWindow::setupAuditLog(HWND hwnd, HINSTANCE hInst) {
    audit_log_ = CreateWindowExW(WS_EX_CLIENTEDGE, WC_LISTVIEWW, L"",
        WS_CHILD | LVS_REPORT | LVS_SINGLESEL | LVS_NOSORTHEADER,
        10, 50, 870, 550,
        hwnd, reinterpret_cast<HMENU>(IDC_AUDIT_LOG), hInst, nullptr);
    SendMessageW(audit_log_, WM_SETFONT, reinterpret_cast<WPARAM>(font_mono_), TRUE);
    ListView_SetExtendedListViewStyle(audit_log_, LVS_EX_FULLROWSELECT | LVS_EX_GRIDLINES);

    // Dark background
    ListView_SetBkColor(audit_log_, colors::BG_DARK);
    ListView_SetTextBkColor(audit_log_, colors::BG_DARK);
    ListView_SetTextColor(audit_log_, colors::TEXT_DEFAULT);

    LVCOLUMNW col = {};
    col.mask = LVCF_TEXT | LVCF_WIDTH;
    col.pszText = const_cast<LPWSTR>(L"Timestamp");
    col.cx = 170;
    SendMessageW(audit_log_, LVM_INSERTCOLUMNW, 0, reinterpret_cast<LPARAM>(&col));
    col.pszText = const_cast<LPWSTR>(L"Verdict");
    col.cx = 80;
    SendMessageW(audit_log_, LVM_INSERTCOLUMNW, 1, reinterpret_cast<LPARAM>(&col));
    col.pszText = const_cast<LPWSTR>(L"Tool");
    col.cx = 140;
    SendMessageW(audit_log_, LVM_INSERTCOLUMNW, 2, reinterpret_cast<LPARAM>(&col));
    col.pszText = const_cast<LPWSTR>(L"Details");
    col.cx = 410;
    SendMessageW(audit_log_, LVM_INSERTCOLUMNW, 3, reinterpret_cast<LPARAM>(&col));
}

void MainWindow::refreshAuditLog() {
    // Read audit.log file incrementally from last position
    std::string path = engine_->auditLogPath();
    std::ifstream file(path);
    if (!file.is_open()) return;

    file.seekg(audit_file_pos_);
    std::string line;
    bool added = false;

    while (std::getline(file, line)) {
        if (line.empty()) continue;

        // Parse: [2026-03-26T12:00:00Z] ALLOW    tool_name target="..." details
        std::wstring wline = toWide(line);

        // Extract timestamp (between [ and ])
        std::wstring ts, verdict, tool, details;
        auto bracket_start = wline.find(L'[');
        auto bracket_end = wline.find(L']');
        if (bracket_start != std::wstring::npos && bracket_end != std::wstring::npos) {
            ts = wline.substr(bracket_start + 1, bracket_end - bracket_start - 1);
        }

        // Parse rest: "VERDICT  tool_name target=..."
        std::wstring rest = (bracket_end != std::wstring::npos)
            ? wline.substr(bracket_end + 2)  // skip "] "
            : wline;

        // Split on first spaces
        std::wistringstream iss(rest);
        iss >> verdict >> tool;
        // remainder is details
        std::wstring remaining;
        std::getline(iss, remaining);
        if (!remaining.empty() && remaining[0] == L' ')
            remaining = remaining.substr(1);
        details = remaining;

        int idx = ListView_GetItemCount(audit_log_);
        LVITEMW item = {};
        item.mask = LVIF_TEXT;
        item.iItem = idx;
        item.pszText = const_cast<LPWSTR>(ts.c_str());
        SendMessageW(audit_log_, LVM_INSERTITEMW, 0, reinterpret_cast<LPARAM>(&item));

        LVITEMW sub = {};
        sub.mask = LVIF_TEXT;
        sub.iItem = idx;
        sub.iSubItem = 1;
        sub.pszText = const_cast<LPWSTR>(verdict.c_str());
        SendMessageW(audit_log_, LVM_SETITEMTEXTW, idx, reinterpret_cast<LPARAM>(&sub));
        sub.iSubItem = 2;
        sub.pszText = const_cast<LPWSTR>(tool.c_str());
        SendMessageW(audit_log_, LVM_SETITEMTEXTW, idx, reinterpret_cast<LPARAM>(&sub));
        sub.iSubItem = 3;
        sub.pszText = const_cast<LPWSTR>(details.c_str());
        SendMessageW(audit_log_, LVM_SETITEMTEXTW, idx, reinterpret_cast<LPARAM>(&sub));

        added = true;
    }

    audit_file_pos_ = file.tellg();
    if (audit_file_pos_ < 0) audit_file_pos_ = 0;

    // Auto-scroll to bottom
    if (added) {
        int count = ListView_GetItemCount(audit_log_);
        if (count > 0) {
            ListView_EnsureVisible(audit_log_, count - 1, FALSE);
        }
    }
}

// ── Conversation persistence ──

std::filesystem::path MainWindow::conversationPath() const {
    // Store next to the executable
    wchar_t buf[MAX_PATH];
    GetModuleFileNameW(nullptr, buf, MAX_PATH);
    return std::filesystem::path(buf).parent_path() / "conversation.json";
}

void MainWindow::saveConversation() {
    std::lock_guard lock(chat_mutex_);
    if (chat_lines_.empty()) return;

    try {
        nlohmann::json j = nlohmann::json::array();
        for (const auto& line : chat_lines_) {
            j.push_back({
                {"sender", toUtf8(line.sender)},
                {"text", toUtf8(line.text)},
                {"color", line.color},
                {"tool_status", line.is_tool_status}
            });
        }

        std::ofstream file(conversationPath());
        if (file.is_open()) {
            file << j.dump(2);
        }
    } catch (const std::exception& e) {
        spdlog::warn("Failed to save conversation: {}", e.what());
    }
}

void MainWindow::loadConversation() {
    try {
        auto path = conversationPath();
        if (!std::filesystem::exists(path)) return;

        std::ifstream file(path);
        if (!file.is_open()) return;

        auto j = nlohmann::json::parse(file);
        if (!j.is_array()) return;

        std::lock_guard lock(chat_mutex_);
        for (const auto& entry : j) {
            ChatLine line;
            line.sender = toWide(entry.value("sender", ""));
            line.text = toWide(entry.value("text", ""));
            line.color = entry.value("color", static_cast<DWORD>(colors::TEXT_DEFAULT));
            line.is_tool_status = entry.value("tool_status", false);
            chat_lines_.push_back(std::move(line));
        }

        // Auto-scroll to bottom
        chat_scroll_offset_ = 999999;  // Will be clamped in paintChat
    } catch (const std::exception& e) {
        spdlog::warn("Failed to load conversation: {}", e.what());
    }
}

// ── System tray ──

void MainWindow::createTrayIcon() {
    nid_ = {};
    nid_.cbSize = sizeof(NOTIFYICONDATAW);
    nid_.hWnd = hwnd_;
    nid_.uID = 1;
    nid_.uFlags = NIF_ICON | NIF_MESSAGE | NIF_TIP;
    nid_.uCallbackMessage = WM_TRAYICON;

    // Use the window icon, fall back to default app icon
    HINSTANCE hInst = reinterpret_cast<HINSTANCE>(GetWindowLongPtrW(hwnd_, GWLP_HINSTANCE));
    nid_.hIcon = LoadIconW(hInst, MAKEINTRESOURCEW(IDI_WIZARD_ICON));
    if (!nid_.hIcon) {
        nid_.hIcon = LoadIconW(nullptr, reinterpret_cast<LPCWSTR>(IDI_APPLICATION));
    }

    wcscpy_s(nid_.szTip, L"Wizard Erasmus - Secure AI Assistant");

    Shell_NotifyIconW(NIM_ADD, &nid_);
    tray_icon_created_ = true;
}

void MainWindow::removeTrayIcon() {
    if (tray_icon_created_) {
        Shell_NotifyIconW(NIM_DELETE, &nid_);
        tray_icon_created_ = false;
    }
}

void MainWindow::showTrayMenu() {
    POINT pt;
    GetCursorPos(&pt);

    HMENU menu = CreatePopupMenu();
    AppendMenuW(menu, MF_STRING, IDM_TRAY_RESTORE, L"Restore Wizard Erasmus");
    AppendMenuW(menu, MF_SEPARATOR, 0, nullptr);
    AppendMenuW(menu, MF_STRING, IDM_TRAY_QUIT, L"Quit");

    // Required for tray popup menus to work correctly
    SetForegroundWindow(hwnd_);
    TrackPopupMenu(menu, TPM_RIGHTBUTTON, pt.x, pt.y, 0, hwnd_, nullptr);
    PostMessageW(hwnd_, WM_NULL, 0, 0);

    DestroyMenu(menu);
}

void MainWindow::updateStatusBar() {
    const auto& session = engine_->session();
    std::wstring status = L"Ready  |  Messages: " + std::to_wstring(session.message_count) +
                          L"  |  Tool calls: " + std::to_wstring(session.tool_calls) +
                          L"  |  Session: " + toWide(session.id.substr(0, 8));
    SetWindowTextW(status_label_, status.c_str());
}

} // namespace wizard::gui
