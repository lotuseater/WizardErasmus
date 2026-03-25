#define NOMINMAX
#define WIN32_LEAN_AND_MEAN

#include "gui/gui_main.h"
#include "gui/gui_resources.h"
#include "gui/darktheme.h"

#include <commctrl.h>
#include <windowsx.h>
#include <spdlog/spdlog.h>

#include <algorithm>
#include <thread>

#pragma comment(lib, "comctl32.lib")
#pragma comment(lib, "uxtheme.lib")

namespace wizard::gui {

// Wizard ASCII art frames (idle and casting)
static const wchar_t* kWizardIdle[] = {
    L"     /\\",
    L"    /  \\",
    L"   / ** \\",
    L"  /______\\",
    L"    |  |",
    L"   /|  |\\",
    L"  / |  | \\",
    L"    |  |",
    L"   /    \\",
    L"  /      \\",
    L" /________\\",
    L"",
    L" ~ Erasmus ~",
};

static const wchar_t* kWizardCasting[] = {
    L"     /\\     *",
    L"    /  \\   *",
    L"   / ** \\ *  *",
    L"  /______\\  *",
    L"    |  |---->*",
    L"   /|  |\\  *",
    L"  / |  | \\ *",
    L"    |  |    *",
    L"   /    \\",
    L"  /      \\",
    L" /________\\",
    L"",
    L" ~ casting ~",
};

static constexpr int kWizardLines = 13;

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
        InvalidateRect(hwnd, nullptr, TRUE);
        return 0;
    }

    case WM_TIMER:
        onTimer(wParam);
        return 0;

    case WM_DESTROY:
        if (font_mono_) DeleteObject(font_mono_);
        if (font_mono_bold_) DeleteObject(font_mono_bold_);
        if (font_ui_) DeleteObject(font_ui_);
        if (font_input_) DeleteObject(font_input_);
        if (bg_brush_) DeleteObject(bg_brush_);
        KillTimer(hwnd, IDT_ANIMATION);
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

    // Tab control
    tab_ctrl_ = CreateWindowExW(0, WC_TABCONTROLW, L"",
        WS_CHILD | WS_VISIBLE,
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
    tool_log_ = CreateWindowExW(WS_EX_CLIENTEDGE, WC_LISTVIEWW, L"",
        WS_CHILD | LVS_REPORT | LVS_SINGLESEL,
        10, 50, 870, 550,
        hwnd, reinterpret_cast<HMENU>(IDC_TOOL_LOG), hInst, nullptr);
    SendMessageW(tool_log_, WM_SETFONT, reinterpret_cast<WPARAM>(font_mono_), TRUE);
    ListView_SetExtendedListViewStyle(tool_log_, LVS_EX_FULLROWSELECT | LVS_EX_GRIDLINES);

    // Tool log columns
    LVCOLUMNW col = {};
    col.mask = LVCF_TEXT | LVCF_WIDTH;
    col.pszText = const_cast<LPWSTR>(L"Time");
    col.cx = 120;
    ListView_InsertColumn(tool_log_, 0, &col);
    col.pszText = const_cast<LPWSTR>(L"Tool");
    col.cx = 180;
    ListView_InsertColumn(tool_log_, 1, &col);
    col.pszText = const_cast<LPWSTR>(L"Verdict");
    col.cx = 100;
    ListView_InsertColumn(tool_log_, 2, &col);
    col.pszText = const_cast<LPWSTR>(L"Target");
    col.cx = 470;
    ListView_InsertColumn(tool_log_, 3, &col);

    // Animation timer
    SetTimer(hwnd, IDT_ANIMATION, 500, nullptr);

    // Welcome message
    addChatLine(L"Wizard", L"Greetings! I am Wizard Erasmus, your secure coding assistant.",
                colors::WIZARD_MSG);
    addChatLine(L"Wizard",
        L"I can browse files, take screenshots, interact with IDEs, and run builds.",
        colors::WIZARD_MSG);
    addChatLine(L"Wizard",
        L"I will NEVER access your mail, messages, passwords, or make purchases.",
        colors::SECURITY_OK);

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

    // Tool log (for Tools tab)
    MoveWindow(tool_log_, margin, margin + tab_h + 5,
               width - wizard_w - margin * 2,
               height - tab_h - input_h - status_h - margin * 5, TRUE);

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

    // Send to engine in background thread
    auto text = toUtf8(input);
    std::thread([this, text]() {
        auto response = engine_->processMessage(text);

        // Post result back to UI thread
        auto* resp_copy = new std::wstring(toWide(response));
        PostMessageW(hwnd_, WM_APP + 1, reinterpret_cast<WPARAM>(resp_copy), 0);
    }).detach();
}

void MainWindow::onClear() {
    std::lock_guard lock(chat_mutex_);
    chat_lines_.clear();
    InvalidateRect(hwnd_, nullptr, TRUE);
}

void MainWindow::onTab(int tab_index) {
    current_tab_ = tab_index;

    // Show/hide controls based on tab
    ShowWindow(tool_log_, (tab_index == 1 || tab_index == 2) ? SW_SHOW : SW_HIDE);
    // Chat is custom-painted, always drawn when tab==0

    InvalidateRect(hwnd_, nullptr, TRUE);
}

void MainWindow::onTimer(UINT_PTR timer_id) {
    if (timer_id == IDT_ANIMATION) {
        wizard_frame_ = (wizard_frame_ + 1) % 4;

        // Repaint wizard canvas + typing indicator
        RECT rc;
        GetClientRect(hwnd_, &rc);
        InvalidateRect(hwnd_, nullptr, FALSE);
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

} // namespace wizard::gui
