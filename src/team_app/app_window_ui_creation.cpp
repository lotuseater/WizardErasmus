#include "app_window.h"

#include "resources.h"
#include "darktheme.h"
#include "document_view.h"     // chat_view_, summary_view_, readable_terminal_view_ (D2 unique_ptrs)
#include "terminal_control.h"  // terminal_view_ (D1 unique_ptr)

#include <commctrl.h>
#include <uxtheme.h>
#include <windowsx.h>

using namespace team_app;

extern AppWindow* g_app;

namespace {

// Helpers copied from app_window.cpp's anonymous namespace. Anonymous namespace
// gives them per-TU linkage, so the duplication does not cause ODR conflicts.
// Phase E1 follow-up: lift to a shared app_window_internal.h once all four
// E1 partials have landed.

std::wstring defaultSessionTitleLabel() {
    return L"New Team Session";
}

void enableDarkChrome(HWND hwnd, const wchar_t* theme = nullptr) {
    if (!hwnd) {
        return;
    }
    AllowDarkModeForWindow(hwnd);
    if (theme) {
        SetWindowTheme(hwnd, theme, nullptr);
    }
}

void enableDarkEditChrome(HWND hwnd) {
    if (!hwnd) {
        return;
    }
    enableDarkChrome(hwnd, L"");
    SetWindowTheme(hwnd, L"", L"");
}

void repaintEditChrome(HWND hwnd) {
    if (!hwnd) {
        return;
    }
    RedrawWindow(hwnd, nullptr, nullptr, RDW_INVALIDATE | RDW_NOERASE | RDW_FRAME);
    if (HWND parent = GetParent(hwnd)) {
        InvalidateRect(parent, nullptr, FALSE);
    }
}

void configureDropDownListCombo(HWND hwnd) {
    if (!hwnd) {
        return;
    }
    HDC hdc = GetDC(hwnd);
    HFONT font = reinterpret_cast<HFONT>(SendMessageW(hwnd, WM_GETFONT, 0, 0));
    HFONT old_font = nullptr;
    TEXTMETRICW tm{};
    if (hdc && font) {
        old_font = static_cast<HFONT>(SelectObject(hdc, font));
    }
    if (hdc) {
        GetTextMetricsW(hdc, &tm);
        if (old_font) {
            SelectObject(hdc, old_font);
        }
        ReleaseDC(hwnd, hdc);
    }
    int item_height = std::max<int>(tm.tmHeight + 10, 24);
    SendMessageW(hwnd, CB_SETITEMHEIGHT, static_cast<WPARAM>(-1), item_height);
    SendMessageW(hwnd, CB_SETITEMHEIGHT, 0, item_height);
    int count = ComboBox_GetCount(hwnd);
    if (count > 0) {
        SendMessageW(hwnd, CB_SETMINVISIBLE, static_cast<WPARAM>(count), 0);
    }
}

}  // namespace

// =============================================================================
// AppWindow UI control creation methods (extracted from app_window.cpp 3965-4280)
// =============================================================================

void AppWindow::createToolbar(HWND parent, HINSTANCE hInst) {
    app_icon_badge_ = CreateWindowExW(0, L"STATIC", L"",
        WS_CHILD | WS_VISIBLE | SS_ICON | SS_CENTERIMAGE,
        0, 0, 0, 0, parent, nullptr, hInst, nullptr);
    if (app_icon_small_) {
        SendMessageW(app_icon_badge_, STM_SETIMAGE, IMAGE_ICON, reinterpret_cast<LPARAM>(app_icon_small_));
    }

    session_title_label_ = CreateWindowExW(0, L"STATIC", defaultSessionTitleLabel().c_str(),
        WS_CHILD | WS_VISIBLE | SS_LEFTNOWORDWRAP,
        0, 0, 0, 0, parent, nullptr, hInst, nullptr);
    SendMessageW(session_title_label_, WM_SETFONT, reinterpret_cast<WPARAM>(font_title_ ? font_title_ : font_bold_), TRUE);

    restore_button_ = CreateWindowExW(0, L"BUTTON", L"Restore...",
        WS_CHILD | WS_VISIBLE | WS_TABSTOP,
        0, 0, 0, 0, parent, reinterpret_cast<HMENU>(IDC_RESTORE_BUTTON), hInst, nullptr);
    SendMessageW(restore_button_, WM_SETFONT, reinterpret_cast<WPARAM>(font_ui_), TRUE);

    launcher_label_ = CreateWindowExW(0, L"STATIC", L"Launcher",
        WS_CHILD | WS_VISIBLE,
        0, 0, 0, 0, parent, nullptr, hInst, nullptr);
    SendMessageW(launcher_label_, WM_SETFONT, reinterpret_cast<WPARAM>(font_bold_), TRUE);

    team_mode_label_ = CreateWindowExW(0, L"STATIC", L"Team Mode",
        WS_CHILD | WS_VISIBLE,
        0, 0, 0, 0, parent, nullptr, hInst, nullptr);
    SendMessageW(team_mode_label_, WM_SETFONT, reinterpret_cast<WPARAM>(font_bold_), TRUE);

    team_mode_combo_ = CreateWindowExW(0, WC_COMBOBOXW, L"",
        WS_CHILD | WS_VISIBLE | CBS_DROPDOWNLIST | CBS_HASSTRINGS | WS_TABSTOP,
        0, 0, 0, 200, parent, reinterpret_cast<HMENU>(IDC_TEAM_MODE), hInst, nullptr);
    enableDarkChrome(team_mode_combo_);
    SendMessageW(team_mode_combo_, WM_SETFONT, reinterpret_cast<WPARAM>(font_ui_), TRUE);
    ComboBox_AddString(team_mode_combo_, L"Agent");
    ComboBox_AddString(team_mode_combo_, L"Simple");
    ComboBox_AddString(team_mode_combo_, L"Full");
    ComboBox_SetCurSel(team_mode_combo_, 2);
    configureDropDownListCombo(team_mode_combo_);

    launcher_combo_ = CreateWindowExW(0, WC_COMBOBOXW, L"",
        WS_CHILD | WS_VISIBLE | CBS_DROPDOWNLIST | CBS_HASSTRINGS | WS_TABSTOP,
        0, 0, 0, 200, parent, reinterpret_cast<HMENU>(IDC_LAUNCHER_COMBO), hInst, nullptr);
    enableDarkChrome(launcher_combo_);
    SendMessageW(launcher_combo_, WM_SETFONT, reinterpret_cast<WPARAM>(font_ui_), TRUE);
    ComboBox_AddString(launcher_combo_, L"Claude Code");
    ComboBox_AddString(launcher_combo_, L"Codex");
    ComboBox_AddString(launcher_combo_, L"Claude (legacy)");
    ComboBox_AddString(launcher_combo_, L"Custom (legacy)");
    ComboBox_AddString(launcher_combo_, L"Gemini");
    configureDropDownListCombo(launcher_combo_);

    fenrus_label_ = CreateWindowExW(0, L"STATIC", L"Fenrus",
        WS_CHILD | WS_VISIBLE,
        0, 0, 0, 0, parent, nullptr, hInst, nullptr);
    SendMessageW(fenrus_label_, WM_SETFONT, reinterpret_cast<WPARAM>(font_bold_), TRUE);

    fenrus_combo_ = CreateWindowExW(0, WC_COMBOBOXW, L"",
        WS_CHILD | WS_VISIBLE | CBS_DROPDOWNLIST | CBS_HASSTRINGS | WS_TABSTOP,
        0, 0, 0, 200, parent, reinterpret_cast<HMENU>(IDC_FENRUS_LAUNCHER_COMBO), hInst, nullptr);
    enableDarkChrome(fenrus_combo_);
    SendMessageW(fenrus_combo_, WM_SETFONT, reinterpret_cast<WPARAM>(font_ui_), TRUE);
    ComboBox_AddString(fenrus_combo_, L"Default");
    ComboBox_AddString(fenrus_combo_, L"Claude Code");
    ComboBox_AddString(fenrus_combo_, L"Codex");
    ComboBox_AddString(fenrus_combo_, L"Claude (legacy)");
    ComboBox_AddString(fenrus_combo_, L"Custom (legacy)");
    ComboBox_AddString(fenrus_combo_, L"Gemini");
    ComboBox_SetCurSel(fenrus_combo_, 0);
    configureDropDownListCombo(fenrus_combo_);

    danger_check_ = CreateWindowExW(0, L"BUTTON", L"Dangerous mode",
        WS_CHILD | WS_VISIBLE | BS_AUTOCHECKBOX | WS_TABSTOP,
        0, 0, 0, 0, parent, reinterpret_cast<HMENU>(IDC_DANGER_CHECK), hInst, nullptr);
    SendMessageW(danger_check_, WM_SETFONT, reinterpret_cast<WPARAM>(font_ui_), TRUE);

    command_label_ = CreateWindowExW(0, L"STATIC", L"Command Override",
        WS_CHILD | WS_VISIBLE,
        0, 0, 0, 0, parent, nullptr, hInst, nullptr);
    SendMessageW(command_label_, WM_SETFONT, reinterpret_cast<WPARAM>(font_bold_), TRUE);

    command_edit_ = CreateWindowExW(0, L"EDIT", L"",
        WS_CHILD | WS_VISIBLE | ES_AUTOHSCROLL | WS_TABSTOP,
        0, 0, 0, 0, parent, reinterpret_cast<HMENU>(IDC_COMMAND_EDIT), hInst, nullptr);
    enableDarkEditChrome(command_edit_);
    SendMessageW(command_edit_, WM_SETFONT, reinterpret_cast<WPARAM>(font_ui_), TRUE);
    SendMessageW(command_edit_, EM_SETMARGINS, EC_LEFTMARGIN | EC_RIGHTMARGIN, MAKELPARAM(8, 8));
    SendMessageW(command_edit_, EM_SETCUEBANNER, TRUE, reinterpret_cast<LPARAM>(L"Optional launch command override, e.g. codex.exe or python wrapper"));

}

LRESULT CALLBACK AppWindow::chatSubclass(HWND hwnd, UINT msg, WPARAM wp, LPARAM lp) {
    if (msg == WM_SETFOCUS || msg == WM_KILLFOCUS || msg == WM_ENABLE ||
        msg == WM_THEMECHANGED || msg == WM_STYLECHANGED) {
        repaintEditChrome(hwnd);
    }
    if (msg == WM_KEYDOWN && (wp == VK_UP || wp == VK_DOWN) &&
        g_app->canUseHistoryNavigation(hwnd, wp == VK_UP)) {
        if (g_app->navigateUserMessageHistory(wp == VK_UP)) {
            return 0;
        }
    }
    if (msg == WM_KEYDOWN && wp == VK_RETURN) {
        if ((GetKeyState(VK_SHIFT) & 0x8000) != 0) {
            return CallWindowProcW(g_app->orig_chat_proc_, hwnd, msg, wp, lp);
        }
        PostMessageW(GetParent(hwnd), WM_COMMAND, MAKEWPARAM(IDC_CHAT_SEND, BN_CLICKED), 0);
        return 0;
    }
    if (msg == WM_CHAR && wp == VK_RETURN && (GetKeyState(VK_SHIFT) & 0x8000) == 0) {
        return 0;
    }
    if (msg == WM_GETDLGCODE) {
        return DLGC_WANTALLKEYS | CallWindowProcW(g_app->orig_chat_proc_, hwnd, msg, wp, lp);
    }
    LRESULT result = CallWindowProcW(g_app->orig_chat_proc_, hwnd, msg, wp, lp);
    if (msg == WM_PASTE || msg == WM_SETTEXT) {
        SendMessageW(hwnd, EM_SCROLLCARET, 0, 0);
    }
    return result;
}

LRESULT CALLBACK AppWindow::terminalSubclass(HWND hwnd, UINT msg, WPARAM wp, LPARAM lp) {
    if (msg == WM_SETFOCUS || msg == WM_KILLFOCUS || msg == WM_ENABLE ||
        msg == WM_THEMECHANGED || msg == WM_STYLECHANGED) {
        repaintEditChrome(hwnd);
    }
    if (msg == WM_KEYDOWN && wp == VK_RETURN) {
        if ((GetKeyState(VK_SHIFT) & 0x8000) != 0) {
            return CallWindowProcW(g_app->orig_terminal_proc_, hwnd, msg, wp, lp);
        }
        PostMessageW(GetParent(hwnd), WM_COMMAND, MAKEWPARAM(IDC_TERMINAL_SEND, BN_CLICKED), 0);
        return 0;
    }
    if (msg == WM_CHAR && wp == VK_RETURN && (GetKeyState(VK_SHIFT) & 0x8000) == 0) {
        return 0;
    }
    if (msg == WM_GETDLGCODE) {
        return DLGC_WANTALLKEYS | CallWindowProcW(g_app->orig_terminal_proc_, hwnd, msg, wp, lp);
    }
    LRESULT result = CallWindowProcW(g_app->orig_terminal_proc_, hwnd, msg, wp, lp);
    if (msg == WM_PASTE || msg == WM_SETTEXT) {
        SendMessageW(hwnd, EM_SCROLLCARET, 0, 0);
    }
    return result;
}

LRESULT CALLBACK AppWindow::sidebarArtSubclass(HWND hwnd, UINT msg, WPARAM wp, LPARAM lp) {
    auto* self = reinterpret_cast<AppWindow*>(GetWindowLongPtrW(hwnd, GWLP_USERDATA));
    switch (msg) {
    case WM_ERASEBKGND:
        return TRUE;
    case WM_PAINT: {
        PAINTSTRUCT ps{};
        HDC hdc = BeginPaint(hwnd, &ps);
        if (self) {
            RECT rc{};
            GetClientRect(hwnd, &rc);
            self->paintSidebarArt(hdc, rc);
        }
        EndPaint(hwnd, &ps);
        return 0;
    }
    default:
        break;
    }
    return DefWindowProcW(hwnd, msg, wp, lp);
}

void AppWindow::createSidebarArtStrip(HWND parent, HINSTANCE hInst) {
    sidebar_art_enabled_ = true;
    if (const char* env = std::getenv("WIZARD_TEAM_APP_DISABLE_SIDEBAR_ART")) {
        std::string value = toLowerCopy(trimCopy(std::string(env)));
        sidebar_art_enabled_ = !(value == "1" || value == "true" || value == "yes" || value == "on");
    }
    if (!sidebar_art_enabled_) {
        return;
    }

    sidebar_art_ = CreateWindowExW(
        0,
        L"STATIC",
        L"",
        WS_CHILD | WS_VISIBLE,
        0,
        0,
        0,
        0,
        parent,
        nullptr,
        hInst,
        nullptr);
    enableDarkChrome(sidebar_art_);
    SetWindowLongPtrW(sidebar_art_, GWLP_USERDATA, reinterpret_cast<LONG_PTR>(this));
    SetWindowLongPtrW(sidebar_art_, GWLP_WNDPROC, reinterpret_cast<LONG_PTR>(sidebarArtSubclass));
}

void AppWindow::createTreeView(HWND parent, HINSTANCE hInst) {
    tree_view_ = CreateWindowExW(0, WC_TREEVIEWW, L"",
        WS_CHILD | WS_VISIBLE | TVS_HASLINES | TVS_HASBUTTONS | TVS_LINESATROOT |
        TVS_SHOWSELALWAYS | WS_TABSTOP,
        0, 0, 0, 0, parent, reinterpret_cast<HMENU>(IDC_TEAM_TREE), hInst, nullptr);
    enableDarkChrome(tree_view_, L"DarkMode_Explorer");
    SendMessageW(tree_view_, WM_SETFONT, reinterpret_cast<WPARAM>(font_ui_), TRUE);
    TreeView_SetBkColor(tree_view_, kPanelBg);
    TreeView_SetTextColor(tree_view_, kTextColor);
    TreeView_SetLineColor(tree_view_, RGB(0, 92, 104));
}

void AppWindow::createTabPanel(HWND parent, HINSTANCE hInst) {
    tab_ctrl_ = CreateWindowExW(0, WC_TABCONTROLW, L"",
        WS_CHILD | WS_VISIBLE | WS_CLIPSIBLINGS | TCS_OWNERDRAWFIXED,
        0, 0, 0, 0, parent, reinterpret_cast<HMENU>(IDC_TAB_CTRL), hInst, nullptr);
    enableDarkChrome(tab_ctrl_, L"");
    SendMessageW(tab_ctrl_, WM_SETFONT, reinterpret_cast<WPARAM>(font_ui_), TRUE);

    TCITEMW ti{};
    ti.mask = TCIF_TEXT;
    ti.pszText = const_cast<wchar_t*>(L"Chat");
    TabCtrl_InsertItem(tab_ctrl_, 0, &ti);
    ti.pszText = const_cast<wchar_t*>(L"Terminals");
    TabCtrl_InsertItem(tab_ctrl_, 1, &ti);
    ti.pszText = const_cast<wchar_t*>(L"Summary");
    TabCtrl_InsertItem(tab_ctrl_, 2, &ti);

    chat_display_ = chat_view_->create(parent, hInst, IDC_CHAT_DISPLAY);
    chat_view_->setUiFont(font_mono_);
    chat_view_->setBoldFont(font_mono_bold_);
    chat_view_->setModel(chat_document_.get());

    chat_hint_label_ = CreateWindowExW(0, L"STATIC", L"Message  Enter sends. Shift+Enter adds a newline. Up/Down recalls history.",
        WS_CHILD | WS_VISIBLE,
        0, 0, 0, 0, parent, nullptr, hInst, nullptr);
    SendMessageW(chat_hint_label_, WM_SETFONT, reinterpret_cast<WPARAM>(font_ui_), TRUE);

    chat_input_ = CreateWindowExW(WS_EX_CLIENTEDGE, L"EDIT", L"",
        WS_CHILD | WS_VISIBLE | WS_TABSTOP | WS_VSCROLL |
        ES_MULTILINE | ES_AUTOVSCROLL | ES_WANTRETURN,
        0, 0, 0, 0, parent, reinterpret_cast<HMENU>(IDC_CHAT_INPUT), hInst, nullptr);
    enableDarkEditChrome(chat_input_);
    SendMessageW(chat_input_, WM_SETFONT, reinterpret_cast<WPARAM>(font_ui_), TRUE);
    SendMessageW(chat_input_, EM_SETMARGINS, EC_LEFTMARGIN | EC_RIGHTMARGIN, MAKELPARAM(8, 8));
    SendMessageW(chat_input_, EM_SETCUEBANNER, TRUE, reinterpret_cast<LPARAM>(L"Start a task or send a follow-up"));

    chat_send_ = CreateWindowExW(0, L"BUTTON", L"Send",
        WS_CHILD | WS_VISIBLE | WS_TABSTOP,
        0, 0, 0, 0, parent, reinterpret_cast<HMENU>(IDC_CHAT_SEND), hInst, nullptr);
    SendMessageW(chat_send_, WM_SETFONT, reinterpret_cast<WPARAM>(font_bold_), TRUE);

    agent_tab_ctrl_ = CreateWindowExW(0, WC_TABCONTROLW, L"",
        WS_CHILD | WS_VISIBLE | WS_CLIPSIBLINGS | WS_TABSTOP | TCS_OWNERDRAWFIXED,
        0, 0, 0, 0, parent, reinterpret_cast<HMENU>(IDC_AGENT_TAB_CTRL), hInst, nullptr);
    enableDarkChrome(agent_tab_ctrl_, L"");
    SendMessageW(agent_tab_ctrl_, WM_SETFONT, reinterpret_cast<WPARAM>(font_ui_), TRUE);

    terminal_meta_label_ = CreateWindowExW(0, L"STATIC", L"Select an agent to open a richer terminal view.",
        WS_CHILD | WS_VISIBLE | SS_LEFTNOWORDWRAP,
        0, 0, 0, 0, parent, reinterpret_cast<HMENU>(IDC_TERMINAL_META), hInst, nullptr);
    SendMessageW(terminal_meta_label_, WM_SETFONT, reinterpret_cast<WPARAM>(font_ui_), TRUE);

    terminal_mode_combo_ = CreateWindowExW(0, WC_COMBOBOXW, L"",
        WS_CHILD | WS_VISIBLE | CBS_DROPDOWNLIST | CBS_HASSTRINGS | WS_TABSTOP,
        0, 0, 0, 0, parent, reinterpret_cast<HMENU>(IDC_TERMINAL_MODE), hInst, nullptr);
    enableDarkChrome(terminal_mode_combo_);
    SendMessageW(terminal_mode_combo_, WM_SETFONT, reinterpret_cast<WPARAM>(font_ui_), TRUE);
    ComboBox_AddString(terminal_mode_combo_, L"Raw");
    ComboBox_AddString(terminal_mode_combo_, L"Mixed");
    ComboBox_AddString(terminal_mode_combo_, L"Readable");
    ComboBox_SetCurSel(terminal_mode_combo_, 0);
    configureDropDownListCombo(terminal_mode_combo_);

    terminal_trace_check_ = CreateWindowExW(0, L"BUTTON", L"Show Trace",
        WS_CHILD | WS_VISIBLE | BS_AUTOCHECKBOX | WS_TABSTOP,
        0, 0, 0, 0, parent, reinterpret_cast<HMENU>(IDC_TERMINAL_TRACE), hInst, nullptr);
    SendMessageW(terminal_trace_check_, WM_SETFONT, reinterpret_cast<WPARAM>(font_ui_), TRUE);
    Button_SetCheck(terminal_trace_check_, terminal_show_low_signal_ ? BST_CHECKED : BST_UNCHECKED);

    terminal_preset_combo_ = CreateWindowExW(0, WC_COMBOBOXW, L"",
        WS_CHILD | WS_VISIBLE | CBS_DROPDOWNLIST | CBS_HASSTRINGS | WS_TABSTOP,
        0, 0, 0, 0, parent, reinterpret_cast<HMENU>(IDC_TERMINAL_PRESET), hInst, nullptr);
    enableDarkChrome(terminal_preset_combo_);
    SendMessageW(terminal_preset_combo_, WM_SETFONT, reinterpret_cast<WPARAM>(font_ui_), TRUE);
    configureDropDownListCombo(terminal_preset_combo_);

    terminal_preset_send_ = CreateWindowExW(0, L"BUTTON", L"Run Preset",
        WS_CHILD | WS_VISIBLE | WS_TABSTOP,
        0, 0, 0, 0, parent, reinterpret_cast<HMENU>(IDC_TERMINAL_PRESET_SEND), hInst, nullptr);
    SendMessageW(terminal_preset_send_, WM_SETFONT, reinterpret_cast<WPARAM>(font_ui_), TRUE);

    terminal_view_->create(parent, hInst, IDC_TERMINAL_VIEW);
    terminal_view_->setUiFont(font_mono_);
    terminal_view_->setBoldFont(font_mono_bold_);
    terminal_view_->setInputSink([this](const std::string& text) {
        if (selected_terminal_agent_id_.empty()) {
            return;
        }
        sendRuntimeInput(selected_terminal_agent_id_, text, false);
    });

    terminal_rich_ = readable_terminal_view_->create(parent, hInst, IDC_TERMINAL_RICH);
    readable_terminal_view_->setUiFont(font_mono_);
    readable_terminal_view_->setBoldFont(font_mono_bold_);

    terminal_hint_label_ = CreateWindowExW(0, L"STATIC", L"Selected Agent Input  Enter sends. Shift+Enter adds a newline.",
        WS_CHILD | WS_VISIBLE,
        0, 0, 0, 0, parent, nullptr, hInst, nullptr);
    SendMessageW(terminal_hint_label_, WM_SETFONT, reinterpret_cast<WPARAM>(font_ui_), TRUE);

    terminal_input_ = CreateWindowExW(WS_EX_CLIENTEDGE, L"EDIT", L"",
        WS_CHILD | WS_VISIBLE | WS_TABSTOP | WS_VSCROLL |
        ES_MULTILINE | ES_AUTOVSCROLL | ES_WANTRETURN,
        0, 0, 0, 0, parent, reinterpret_cast<HMENU>(IDC_TERMINAL_INPUT), hInst, nullptr);
    enableDarkEditChrome(terminal_input_);
    SendMessageW(terminal_input_, WM_SETFONT, reinterpret_cast<WPARAM>(font_ui_), TRUE);
    SendMessageW(terminal_input_, EM_SETMARGINS, EC_LEFTMARGIN | EC_RIGHTMARGIN, MAKELPARAM(8, 8));
    SendMessageW(terminal_input_, EM_SETCUEBANNER, TRUE, reinterpret_cast<LPARAM>(L"Select an agent to enable input"));

    terminal_send_ = CreateWindowExW(0, L"BUTTON", L"Send",
        WS_CHILD | WS_VISIBLE | WS_TABSTOP,
        0, 0, 0, 0, parent, reinterpret_cast<HMENU>(IDC_TERMINAL_SEND), hInst, nullptr);
    SendMessageW(terminal_send_, WM_SETFONT, reinterpret_cast<WPARAM>(font_bold_), TRUE);
    refreshTerminalPresetOptions();

    summary_text_ = summary_view_->create(parent, hInst, IDC_SUMMARY_TEXT);
    summary_view_->setUiFont(font_mono_);
    summary_view_->setBoldFont(font_mono_bold_);
    summary_view_->setModel(summary_document_.get());

    orig_chat_proc_ = reinterpret_cast<WNDPROC>(
        SetWindowLongPtrW(chat_input_, GWLP_WNDPROC, reinterpret_cast<LONG_PTR>(chatSubclass)));
    orig_terminal_proc_ = reinterpret_cast<WNDPROC>(
        SetWindowLongPtrW(terminal_input_, GWLP_WNDPROC, reinterpret_cast<LONG_PTR>(terminalSubclass)));

    setSummaryPlaceholderText(L"Waiting for the current team run to finish.");

    showTab(0);
}

void AppWindow::createStatusBar(HWND parent, HINSTANCE hInst) {
    status_bar_ = CreateWindowExW(0, L"STATIC", L"",
        WS_CHILD | WS_VISIBLE,
        0, 0, 0, 0, parent, reinterpret_cast<HMENU>(IDC_STATUS_BAR), hInst, nullptr);
    enableDarkChrome(status_bar_);
    SendMessageW(status_bar_, WM_SETFONT, reinterpret_cast<WPARAM>(font_ui_), TRUE);

    status_top_glow_ = CreateWindowExW(0, L"STATIC", L"",
        WS_CHILD | WS_VISIBLE,
        0, 0, 0, 0, parent, nullptr, hInst, nullptr);
    status_divider_1_ = CreateWindowExW(0, L"STATIC", L"",
        WS_CHILD | WS_VISIBLE,
        0, 0, 0, 0, parent, nullptr, hInst, nullptr);
    status_divider_2_ = CreateWindowExW(0, L"STATIC", L"",
        WS_CHILD | WS_VISIBLE,
        0, 0, 0, 0, parent, nullptr, hInst, nullptr);

    status_primary_ = CreateWindowExW(0, L"STATIC", L"",
        WS_CHILD | WS_VISIBLE | SS_LEFTNOWORDWRAP,
        0, 0, 0, 0, parent, nullptr, hInst, nullptr);
    status_agents_ = CreateWindowExW(0, L"STATIC", L"",
        WS_CHILD | WS_VISIBLE | SS_LEFTNOWORDWRAP,
        0, 0, 0, 0, parent, nullptr, hInst, nullptr);
    status_meta_ = CreateWindowExW(0, L"STATIC", L"",
        WS_CHILD | WS_VISIBLE | SS_LEFTNOWORDWRAP,
        0, 0, 0, 0, parent, nullptr, hInst, nullptr);

    SendMessageW(status_primary_, WM_SETFONT, reinterpret_cast<WPARAM>(font_ui_), TRUE);
    SendMessageW(status_agents_, WM_SETFONT, reinterpret_cast<WPARAM>(font_ui_), TRUE);
    SendMessageW(status_meta_, WM_SETFONT, reinterpret_cast<WPARAM>(font_ui_), TRUE);

    setStatusText(0, L"Ready");
    setStatusText(1, L"0 agents");
    setStatusText(2, L"MCP: not_checked  Trust: not_checked");
}
