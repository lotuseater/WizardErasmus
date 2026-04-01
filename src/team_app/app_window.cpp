#include "app_window.h"

#include "darktheme.h"
#include "resources.h"

#include <shellapi.h>
#include <windowsx.h>
#include <richedit.h>

#include <algorithm>
#include <cctype>
#include <cwctype>
#include <cstdio>
#include <cstdlib>
#include <filesystem>
#include <fstream>
#include <optional>
#include <sstream>
#include <string_view>
#include <thread>

#include <nlohmann/json.hpp>

#pragma comment(lib, "comctl32.lib")
#pragma comment(lib, "uxtheme.lib")
#pragma comment(lib, "shlwapi.lib")

namespace {

using json = nlohmann::json;

AppWindow* g_app = nullptr;
constexpr wchar_t kClassName[] = L"WizardTeamApp";

std::string trimCopy(std::string value) {
    auto is_space = [](unsigned char ch) { return std::isspace(ch) != 0; };
    while (!value.empty() && is_space(static_cast<unsigned char>(value.front()))) {
        value.erase(value.begin());
    }
    while (!value.empty() && is_space(static_cast<unsigned char>(value.back()))) {
        value.pop_back();
    }
    return value;
}

std::wstring trimCopy(std::wstring value) {
    auto is_space = [](wchar_t ch) { return std::iswspace(ch) != 0; };
    while (!value.empty() && is_space(value.front())) {
        value.erase(value.begin());
    }
    while (!value.empty() && is_space(value.back())) {
        value.pop_back();
    }
    return value;
}

std::string toLowerCopy(std::string value) {
    std::transform(value.begin(), value.end(), value.begin(), [](unsigned char ch) {
        return static_cast<char>(std::tolower(ch));
    });
    return value;
}

bool startsWith(std::string_view text, std::string_view prefix) {
    return text.size() >= prefix.size() && text.substr(0, prefix.size()) == prefix;
}

bool startsWith(const std::wstring& text, const wchar_t* prefix) {
    size_t prefix_len = wcslen(prefix);
    return text.size() >= prefix_len && text.compare(0, prefix_len, prefix) == 0;
}

std::wstring controlText(HWND hwnd) {
    int len = GetWindowTextLengthW(hwnd);
    if (len <= 0) {
        return {};
    }
    std::wstring text(static_cast<size_t>(len + 1), L'\0');
    int written = GetWindowTextW(hwnd, text.data(), len + 1);
    text.resize(static_cast<size_t>(std::max(written, 0)));
    return text;
}

std::vector<std::wstring> splitCommandLineWindows(const std::wstring& raw) {
    std::wstring trimmed = trimCopy(raw);
    if (trimmed.empty()) {
        return {};
    }
    int argc = 0;
    LPWSTR* argv = CommandLineToArgvW(trimmed.c_str(), &argc);
    if (!argv) {
        return { trimmed };
    }

    std::vector<std::wstring> parts;
    parts.reserve(static_cast<size_t>(argc));
    for (int i = 0; i < argc; ++i) {
        parts.emplace_back(argv[i]);
    }
    LocalFree(argv);
    return parts;
}

void appendFile(const char* path, const std::string& line) {
    FILE* f = fopen(path, "a");
    if (!f) {
        return;
    }
    fputs(line.c_str(), f);
    fputc('\n', f);
    fclose(f);
}

void logEvent(const std::string& payload) {
    appendFile("_auto_events.jsonl", payload);
}

void richAppend(HWND rich, const std::wstring& text, COLORREF color, bool bold = false) {
    CHARRANGE range{ -1, -1 };
    SendMessageW(rich, EM_EXSETSEL, 0, reinterpret_cast<LPARAM>(&range));

    CHARFORMAT2W fmt{};
    fmt.cbSize = sizeof(fmt);
    fmt.dwMask = CFM_COLOR | CFM_BOLD;
    fmt.crTextColor = color;
    fmt.dwEffects = bold ? CFE_BOLD : 0;
    SendMessageW(rich, EM_SETCHARFORMAT, SCF_SELECTION, reinterpret_cast<LPARAM>(&fmt));
    SendMessageW(rich, EM_REPLACESEL, FALSE, reinterpret_cast<LPARAM>(text.c_str()));
}

std::string flattenPrompt(const std::string& prompt) {
    std::string flat;
    flat.reserve(prompt.size());
    bool last_space = false;
    for (char ch : prompt) {
        if (ch == '\r' || ch == '\n' || ch == '\t') {
            if (!last_space) {
                flat += " | ";
                last_space = true;
            }
            continue;
        }
        if (std::isspace(static_cast<unsigned char>(ch))) {
            if (!last_space) {
                flat.push_back(' ');
                last_space = true;
            }
            continue;
        }
        flat.push_back(ch);
        last_space = false;
    }
    return trimCopy(flat);
}

std::string wrapPromptForMarkers(const std::string& prompt, const std::string& tag) {
    if (tag.empty()) {
        return flattenPrompt(prompt);
    }
    const std::string begin = "<<" + tag + ":BEGIN>>";
    const std::string end = "<<" + tag + ":END>>";
    return "Wizard Team App protocol: start your answer with " + begin +
        " and end your answer with " + end +
        ". Do not use those tokens anywhere else. " + flattenPrompt(prompt);
}

std::optional<std::string> extractTaggedText(const std::string& text, const std::string& tag) {
    const std::string begin = "<<" + tag + ":BEGIN>>";
    const std::string end = "<<" + tag + ":END>>";
    size_t begin_pos = text.find(begin);
    if (begin_pos == std::string::npos) {
        return std::nullopt;
    }
    begin_pos += begin.size();
    size_t end_pos = text.find(end, begin_pos);
    if (end_pos == std::string::npos) {
        return std::nullopt;
    }
    return trimCopy(text.substr(begin_pos, end_pos - begin_pos));
}

std::string baseAgentIdFromProcess(const std::string& id) {
    if (startsWith(id, "erasmus")) return "erasmus";
    if (startsWith(id, "fenrus")) return "fenrus";
    if (startsWith(id, "worker-1")) return "worker-1";
    if (startsWith(id, "worker-2")) return "worker-2";
    if (startsWith(id, "worker-3")) return "worker-3";
    size_t dash = id.find('-');
    return dash == std::string::npos ? id : id.substr(0, dash);
}

const TreeAgent* findTreeAgent(const std::vector<TreeAgent>& agents, const std::string& id) {
    for (const auto& agent : agents) {
        if (agent.id == id) {
            return &agent;
        }
        if (const TreeAgent* child = findTreeAgent(agent.children, id)) {
            return child;
        }
    }
    return nullptr;
}

HTREEITEM findTreeItemById(HWND tree, HTREEITEM item, const std::string& id) {
    while (item) {
        TVITEMW tv{};
        tv.mask = TVIF_PARAM;
        tv.hItem = item;
        if (TreeView_GetItem(tree, &tv)) {
            auto* current = reinterpret_cast<const char*>(tv.lParam);
            if (current && id == current) {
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

std::string detectProjectPath(const std::string& text) {
    auto findPath = [&](const std::string& prefix) -> std::string {
        size_t pos = text.find(prefix);
        if (pos == std::string::npos) {
            return {};
        }
        size_t end = pos;
        while (end < text.size()) {
            char ch = text[end];
            if (ch == ' ' || ch == '"' || ch == '\'' || ch == '\r' || ch == '\n' || ch == ',' || ch == ')') {
                break;
            }
            ++end;
        }
        while (end > pos && (text[end - 1] == '.' || text[end - 1] == '!' || text[end - 1] == ';')) {
            --end;
        }
        return text.substr(pos, end - pos);
    };

    for (char drive = 'A'; drive <= 'Z'; ++drive) {
        std::string path = findPath(std::string() + drive + ":\\");
        if (!path.empty() && path.size() > 5) {
            return path;
        }
        path = findPath(std::string() + drive + ":/");
        if (!path.empty() && path.size() > 5) {
            return path;
        }
    }
    return findPath("/home/");
}

std::string extractWorkerSection(const std::string& plan, int worker_index) {
    std::string lower = toLowerCopy(plan);
    std::vector<std::string> patterns = {
        "worker " + std::to_string(worker_index),
        "worker #" + std::to_string(worker_index),
        "worker-" + std::to_string(worker_index),
    };

    size_t begin = std::string::npos;
    for (const auto& pattern : patterns) {
        begin = lower.find(pattern);
        if (begin != std::string::npos) {
            break;
        }
    }
    if (begin == std::string::npos) {
        return {};
    }

    size_t end = plan.size();
    for (int next = worker_index + 1; next <= 3; ++next) {
        for (const auto& pattern : {
            std::string("worker " + std::to_string(next)),
            std::string("worker #" + std::to_string(next)),
            std::string("worker-" + std::to_string(next))
        }) {
            size_t pos = lower.find(pattern, begin + 1);
            if (pos != std::string::npos) {
                end = std::min(end, pos);
            }
        }
    }
    return trimCopy(plan.substr(begin, end - begin));
}

} // namespace

int AppWindow::run(HINSTANCE hInstance, int nCmdShow) {
    SetProcessDpiAwarenessContext(DPI_AWARENESS_CONTEXT_PER_MONITOR_AWARE_V2);
    InitDarkMode();
    LoadLibraryW(L"msftedit.dll");

    INITCOMMONCONTROLSEX icc{ sizeof(icc), ICC_TAB_CLASSES | ICC_TREEVIEW_CLASSES | ICC_BAR_CLASSES };
    InitCommonControlsEx(&icc);

    WNDCLASSEXW wc{};
    wc.cbSize = sizeof(wc);
    wc.style = CS_HREDRAW | CS_VREDRAW;
    wc.lpfnWndProc = wndProc;
    wc.hInstance = hInstance;
    wc.hCursor = LoadCursor(nullptr, IDC_ARROW);
    wc.hbrBackground = nullptr;
    wc.lpszClassName = kClassName;
    wc.hIcon = LoadIcon(nullptr, IDI_APPLICATION);
    RegisterClassExW(&wc);

    g_app = this;

    HWND hwnd = CreateWindowExW(
        0, kClassName, L"Wizard Erasmus - Team Orchestrator",
        WS_OVERLAPPEDWINDOW,
        CW_USEDEFAULT, CW_USEDEFAULT, kWindowWidth, kWindowHeight,
        nullptr, nullptr, hInstance, nullptr);

    ShowWindow(hwnd, nCmdShow);
    UpdateWindow(hwnd);

    MSG msg{};
    while (GetMessageW(&msg, nullptr, 0, 0)) {
        if (!IsDialogMessageW(hwnd, &msg)) {
            TranslateMessage(&msg);
            DispatchMessageW(&msg);
        }
    }
    return static_cast<int>(msg.wParam);
}

LRESULT CALLBACK AppWindow::wndProc(HWND hwnd, UINT msg, WPARAM wp, LPARAM lp) {
    if (g_app) {
        return g_app->handleMessage(hwnd, msg, wp, lp);
    }
    return DefWindowProcW(hwnd, msg, wp, lp);
}

LRESULT AppWindow::handleMessage(HWND hwnd, UINT msg, WPARAM wp, LPARAM lp) {
    switch (msg) {
    case WM_CREATE:
        onCreate(hwnd);
        return 0;
    case WM_SIZE:
        onSize(LOWORD(lp), HIWORD(lp));
        return 0;
    case WM_COMMAND:
        onCommand(LOWORD(wp), HIWORD(wp));
        return 0;
    case WM_NOTIFY:
        return onNotify(reinterpret_cast<NMHDR*>(lp));
    case WM_TIMER:
        onTimer(static_cast<UINT_PTR>(wp));
        return 0;
    case WM_AGENT_OUTPUT:
    case WM_AGENT_DONE:
        onTimer(IDT_OUTPUT_POLL);
        return 0;
    case WM_TEAM_CREATED:
        if (lp) {
            std::unique_ptr<std::string> summary(reinterpret_cast<std::string*>(lp));
            if (!summary->empty()) {
                project_summary_ = *summary;
                ++token_metrics_.local_llm_calls;
                addChatLine(L"System", L"Indexed project: " + toWide(project_summary_), kDimText);
            }
        }
        return 0;
    case WM_CTLCOLOREDIT:
    case WM_CTLCOLORSTATIC: {
        HDC hdc = reinterpret_cast<HDC>(wp);
        SetTextColor(hdc, kTextColor);
        SetBkColor(hdc, kEditBg);
        return reinterpret_cast<LRESULT>(edit_brush_);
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
    case WM_DESTROY:
        onDestroy();
        PostQuitMessage(0);
        return 0;
    }
    return DefWindowProcW(hwnd, msg, wp, lp);
}

void AppWindow::onCreate(HWND hwnd) {
    hwnd_ = hwnd;
    AllowDarkModeForWindow(hwnd);

    HDC hdc = GetDC(hwnd);
    int dpi = GetDeviceCaps(hdc, LOGPIXELSY);
    ReleaseDC(hwnd, hdc);

    int ui_size = -MulDiv(10, dpi, 72);
    int mono_size = -MulDiv(10, dpi, 72);
    int bold_size = -MulDiv(10, dpi, 72);

    font_ui_ = CreateFontW(ui_size, 0, 0, 0, FW_NORMAL, FALSE, FALSE, FALSE,
        DEFAULT_CHARSET, 0, 0, CLEARTYPE_QUALITY, 0, L"Segoe UI");
    font_mono_ = CreateFontW(mono_size, 0, 0, 0, FW_NORMAL, FALSE, FALSE, FALSE,
        DEFAULT_CHARSET, 0, 0, CLEARTYPE_QUALITY, 0, L"Consolas");
    font_bold_ = CreateFontW(bold_size, 0, 0, 0, FW_BOLD, FALSE, FALSE, FALSE,
        DEFAULT_CHARSET, 0, 0, CLEARTYPE_QUALITY, 0, L"Segoe UI");

    bg_brush_ = CreateSolidBrush(kBgColor);
    panel_brush_ = CreateSolidBrush(kPanelBg);
    edit_brush_ = CreateSolidBrush(kEditBg);

    default_profile_.preset = LaunchPreset::Codex;
    default_profile_.use_default = false;
    default_profile_.interactive_backend = SessionBackend::ConPty;
    default_profile_.dangerous_mode = true;
    if (const char* env = std::getenv("WIZARD_TEAM_APP_HEADLESS_PROMPTS")) {
        headless_prompts_ = std::string_view(env) == "1";
    }

    HINSTANCE hinst = reinterpret_cast<HINSTANCE>(GetWindowLongPtrW(hwnd, GWLP_HINSTANCE));
    createToolbar(hwnd, hinst);
    createTreeView(hwnd, hinst);
    createTabPanel(hwnd, hinst);
    createStatusBar(hwnd, hinst);

    agents_.setNotifyHwnd(hwnd_);
    initAutomation();

    SetTimer(hwnd_, IDT_OUTPUT_POLL, 100, nullptr);
    SetTimer(hwnd_, IDT_AUTOMATION, 100, nullptr);
    SetTimer(hwnd_, IDT_TREE_REFRESH, 1000, nullptr);
    SetTimer(hwnd_, IDT_OVERSIGHT, 30000, nullptr);

    addChatLine(L"Erasmus", L"Wizard Erasmus online. Codex is now the shared default launcher, and each agent can keep a live terminal session.", kErasmusColor);
    addChatLine(L"Fenrus", L"Fenrus online. I will review the plan, challenge weak assumptions, and validate the final result.", kFenrusColor);

    refreshDefaultLauncherUi();

    RECT rc{};
    GetClientRect(hwnd_, &rc);
    onSize(rc.right, rc.bottom);
}

void AppWindow::createToolbar(HWND parent, HINSTANCE hInst) {
    prompt_edit_ = CreateWindowExW(0, L"EDIT", L"",
        WS_CHILD | WS_VISIBLE | ES_AUTOHSCROLL | WS_TABSTOP,
        0, 0, 0, 0, parent, reinterpret_cast<HMENU>(IDC_PROMPT_EDIT), hInst, nullptr);
    SendMessageW(prompt_edit_, WM_SETFONT, reinterpret_cast<WPARAM>(font_ui_), TRUE);
    SendMessageW(prompt_edit_, EM_SETCUEBANNER, TRUE, reinterpret_cast<LPARAM>(L"Describe the task for the team..."));

    go_button_ = CreateWindowExW(0, L"BUTTON", L"Go",
        WS_CHILD | WS_VISIBLE | BS_PUSHBUTTON | WS_TABSTOP,
        0, 0, 0, 0, parent, reinterpret_cast<HMENU>(IDC_GO_BUTTON), hInst, nullptr);
    SendMessageW(go_button_, WM_SETFONT, reinterpret_cast<WPARAM>(font_bold_), TRUE);

    launcher_combo_ = CreateWindowExW(0, WC_COMBOBOXW, L"",
        WS_CHILD | WS_VISIBLE | CBS_DROPDOWNLIST | WS_TABSTOP,
        0, 0, 0, 200, parent, reinterpret_cast<HMENU>(IDC_LAUNCHER_COMBO), hInst, nullptr);
    SendMessageW(launcher_combo_, WM_SETFONT, reinterpret_cast<WPARAM>(font_ui_), TRUE);
    ComboBox_AddString(launcher_combo_, L"Codex");
    ComboBox_AddString(launcher_combo_, L"Claude (legacy)");
    ComboBox_AddString(launcher_combo_, L"Custom (legacy)");

    model_edit_ = CreateWindowExW(0, L"EDIT", L"",
        WS_CHILD | WS_VISIBLE | ES_AUTOHSCROLL | WS_TABSTOP,
        0, 0, 0, 0, parent, reinterpret_cast<HMENU>(IDC_MODEL_EDIT), hInst, nullptr);
    SendMessageW(model_edit_, WM_SETFONT, reinterpret_cast<WPARAM>(font_ui_), TRUE);
    SendMessageW(model_edit_, EM_SETCUEBANNER, TRUE, reinterpret_cast<LPARAM>(L"Model override (optional)"));

    danger_check_ = CreateWindowExW(0, L"BUTTON", L"Dangerous mode",
        WS_CHILD | WS_VISIBLE | BS_AUTOCHECKBOX | WS_TABSTOP,
        0, 0, 0, 0, parent, reinterpret_cast<HMENU>(IDC_DANGER_CHECK), hInst, nullptr);
    SendMessageW(danger_check_, WM_SETFONT, reinterpret_cast<WPARAM>(font_ui_), TRUE);

    command_edit_ = CreateWindowExW(0, L"EDIT", L"",
        WS_CHILD | WS_VISIBLE | ES_AUTOHSCROLL | WS_TABSTOP,
        0, 0, 0, 0, parent, reinterpret_cast<HMENU>(IDC_COMMAND_EDIT), hInst, nullptr);
    SendMessageW(command_edit_, WM_SETFONT, reinterpret_cast<WPARAM>(font_ui_), TRUE);
    SendMessageW(command_edit_, EM_SETCUEBANNER, TRUE, reinterpret_cast<LPARAM>(L"Advanced command override: executable [args...]"));

    orig_prompt_proc_ = reinterpret_cast<WNDPROC>(
        SetWindowLongPtrW(prompt_edit_, GWLP_WNDPROC, reinterpret_cast<LONG_PTR>(promptSubclass)));
}

void AppWindow::createTreeView(HWND parent, HINSTANCE hInst) {
    tree_view_ = CreateWindowExW(0, WC_TREEVIEWW, L"",
        WS_CHILD | WS_VISIBLE | TVS_HASLINES | TVS_HASBUTTONS | TVS_LINESATROOT |
        TVS_SHOWSELALWAYS | WS_TABSTOP,
        0, 0, 0, 0, parent, reinterpret_cast<HMENU>(IDC_TEAM_TREE), hInst, nullptr);
    SendMessageW(tree_view_, WM_SETFONT, reinterpret_cast<WPARAM>(font_ui_), TRUE);
    TreeView_SetBkColor(tree_view_, kPanelBg);
    TreeView_SetTextColor(tree_view_, kTextColor);
    TreeView_SetLineColor(tree_view_, RGB(80, 80, 90));
}

void AppWindow::createTabPanel(HWND parent, HINSTANCE hInst) {
    tab_ctrl_ = CreateWindowExW(0, WC_TABCONTROLW, L"",
        WS_CHILD | WS_VISIBLE | WS_CLIPSIBLINGS,
        0, 0, 0, 0, parent, reinterpret_cast<HMENU>(IDC_TAB_CTRL), hInst, nullptr);
    SendMessageW(tab_ctrl_, WM_SETFONT, reinterpret_cast<WPARAM>(font_ui_), TRUE);

    TCITEMW ti{};
    ti.mask = TCIF_TEXT;
    ti.pszText = const_cast<wchar_t*>(L"Leaders Chat");
    TabCtrl_InsertItem(tab_ctrl_, 0, &ti);
    ti.pszText = const_cast<wchar_t*>(L"Agent Terminals");
    TabCtrl_InsertItem(tab_ctrl_, 1, &ti);
    ti.pszText = const_cast<wchar_t*>(L"Summary");
    TabCtrl_InsertItem(tab_ctrl_, 2, &ti);

    chat_display_ = CreateWindowExW(WS_EX_CLIENTEDGE, MSFTEDIT_CLASS, L"",
        WS_CHILD | WS_VISIBLE | ES_MULTILINE | ES_READONLY | ES_AUTOVSCROLL | WS_VSCROLL,
        0, 0, 0, 0, parent, reinterpret_cast<HMENU>(IDC_CHAT_DISPLAY), hInst, nullptr);
    SendMessageW(chat_display_, WM_SETFONT, reinterpret_cast<WPARAM>(font_mono_), TRUE);
    SendMessageW(chat_display_, EM_SETBKGNDCOLOR, 0, static_cast<LPARAM>(kEditBg));

    chat_input_ = CreateWindowExW(0, L"EDIT", L"",
        WS_CHILD | WS_VISIBLE | ES_AUTOHSCROLL | WS_TABSTOP,
        0, 0, 0, 0, parent, reinterpret_cast<HMENU>(IDC_CHAT_INPUT), hInst, nullptr);
    SendMessageW(chat_input_, WM_SETFONT, reinterpret_cast<WPARAM>(font_ui_), TRUE);
    SendMessageW(chat_input_, EM_SETCUEBANNER, TRUE, reinterpret_cast<LPARAM>(L"Message Erasmus..."));

    chat_send_ = CreateWindowExW(0, L"BUTTON", L"Send",
        WS_CHILD | WS_VISIBLE | BS_PUSHBUTTON | WS_TABSTOP,
        0, 0, 0, 0, parent, reinterpret_cast<HMENU>(IDC_CHAT_SEND), hInst, nullptr);
    SendMessageW(chat_send_, WM_SETFONT, reinterpret_cast<WPARAM>(font_bold_), TRUE);

    agent_tab_ctrl_ = CreateWindowExW(0, WC_TABCONTROLW, L"",
        WS_CHILD | WS_VISIBLE | WS_CLIPSIBLINGS | WS_TABSTOP,
        0, 0, 0, 0, parent, reinterpret_cast<HMENU>(IDC_AGENT_TAB_CTRL), hInst, nullptr);
    SendMessageW(agent_tab_ctrl_, WM_SETFONT, reinterpret_cast<WPARAM>(font_ui_), TRUE);

    terminal_view_.create(parent, hInst, IDC_TERMINAL_VIEW);
    terminal_view_.setUiFont(font_mono_);
    terminal_view_.setInputSink([this](const std::string& text) {
        if (selected_terminal_agent_id_.empty()) {
            return;
        }
        if (auto* proc = agents_.getLatestByPrefix(selected_terminal_agent_id_)) {
            if (!proc->isDone()) {
                proc->sendInput(text, false);
            }
        }
    });

    terminal_input_ = CreateWindowExW(0, L"EDIT", L"",
        WS_CHILD | WS_VISIBLE | ES_AUTOHSCROLL | WS_TABSTOP,
        0, 0, 0, 0, parent, reinterpret_cast<HMENU>(IDC_TERMINAL_INPUT), hInst, nullptr);
    SendMessageW(terminal_input_, WM_SETFONT, reinterpret_cast<WPARAM>(font_ui_), TRUE);
    SendMessageW(terminal_input_, EM_SETCUEBANNER, TRUE, reinterpret_cast<LPARAM>(L"Send a message to the selected agent terminal..."));

    terminal_send_ = CreateWindowExW(0, L"BUTTON", L"Send",
        WS_CHILD | WS_VISIBLE | BS_PUSHBUTTON | WS_TABSTOP,
        0, 0, 0, 0, parent, reinterpret_cast<HMENU>(IDC_TERMINAL_SEND), hInst, nullptr);
    SendMessageW(terminal_send_, WM_SETFONT, reinterpret_cast<WPARAM>(font_bold_), TRUE);

    summary_text_ = CreateWindowExW(0, L"EDIT", L"",
        WS_CHILD | WS_VISIBLE | ES_MULTILINE | ES_READONLY | ES_AUTOVSCROLL | WS_VSCROLL,
        0, 0, 0, 0, parent, reinterpret_cast<HMENU>(IDC_SUMMARY_TEXT), hInst, nullptr);
    SendMessageW(summary_text_, WM_SETFONT, reinterpret_cast<WPARAM>(font_mono_), TRUE);

    orig_chat_proc_ = reinterpret_cast<WNDPROC>(
        SetWindowLongPtrW(chat_input_, GWLP_WNDPROC, reinterpret_cast<LONG_PTR>(chatSubclass)));

    showTab(0);
}

void AppWindow::createStatusBar(HWND parent, HINSTANCE hInst) {
    status_bar_ = CreateWindowExW(0, STATUSCLASSNAMEW, L"",
        WS_CHILD | WS_VISIBLE | SBARS_SIZEGRIP,
        0, 0, 0, 0, parent, reinterpret_cast<HMENU>(IDC_STATUS_BAR), hInst, nullptr);
    SendMessageW(status_bar_, WM_SETFONT, reinterpret_cast<WPARAM>(font_ui_), TRUE);

    int parts[] = { 330, 570, -1 };
    SendMessageW(status_bar_, SB_SETPARTS, 3, reinterpret_cast<LPARAM>(parts));
    SendMessageW(status_bar_, SB_SETTEXTW, 0, reinterpret_cast<LPARAM>(L"Ready"));
    SendMessageW(status_bar_, SB_SETTEXTW, 1, reinterpret_cast<LPARAM>(L"0 agents"));
    SendMessageW(status_bar_, SB_SETTEXTW, 2, reinterpret_cast<LPARAM>(L"MCP: not_checked  Trust: not_checked"));
}

// ── Layout ─────────────────────────────────────────────────────────

void AppWindow::onSize(int w, int h) {
    if (w <= 0 || h <= 0) {
        return;
    }

    MoveWindow(prompt_edit_, 8, 8, w - 84, 28, TRUE);
    MoveWindow(go_button_, w - 68, 8, 60, 28, TRUE);
    MoveWindow(launcher_combo_, 8, 42, 170, 28, TRUE);
    MoveWindow(model_edit_, 186, 42, 180, 28, TRUE);
    MoveWindow(danger_check_, 374, 44, 130, 24, TRUE);
    MoveWindow(command_edit_, 512, 42, std::max(120, w - 520), 28, TRUE);

    int content_top = kToolbarHeight;
    int content_h = h - kToolbarHeight - kStatusHeight;
    int right_x = kTreeWidth;
    int right_w = std::max(100, w - kTreeWidth);

    MoveWindow(tree_view_, 0, content_top, kTreeWidth, content_h, TRUE);
    MoveWindow(tab_ctrl_, right_x, content_top, right_w, content_h, TRUE);

    RECT tab_rc{};
    GetClientRect(tab_ctrl_, &tab_rc);
    TabCtrl_AdjustRect(tab_ctrl_, FALSE, &tab_rc);
    int cx = right_x + tab_rc.left;
    int cy = content_top + tab_rc.top;
    int cw = tab_rc.right - tab_rc.left;
    int ch = tab_rc.bottom - tab_rc.top;
    int input_h = 28;
    int send_w = 60;

    MoveWindow(chat_display_, cx, cy, cw, std::max(50, ch - input_h - 6), TRUE);
    MoveWindow(chat_input_, cx, cy + ch - input_h, std::max(50, cw - send_w - 4), input_h, TRUE);
    MoveWindow(chat_send_, cx + cw - send_w, cy + ch - input_h, send_w, input_h, TRUE);

    MoveWindow(agent_tab_ctrl_, cx, cy, cw, ch, TRUE);
    RECT agent_rc{};
    GetClientRect(agent_tab_ctrl_, &agent_rc);
    TabCtrl_AdjustRect(agent_tab_ctrl_, FALSE, &agent_rc);
    int tcx = cx + agent_rc.left;
    int tcy = cy + agent_rc.top;
    int tcw = agent_rc.right - agent_rc.left;
    int tch = agent_rc.bottom - agent_rc.top;
    MoveWindow(terminal_view_.hwnd(), tcx, tcy, tcw, std::max(50, tch - input_h - 6), TRUE);
    MoveWindow(terminal_input_, tcx, tcy + tch - input_h, std::max(50, tcw - send_w - 4), input_h, TRUE);
    MoveWindow(terminal_send_, tcx + tcw - send_w, tcy + tch - input_h, send_w, input_h, TRUE);

    MoveWindow(summary_text_, cx, cy, cw, ch, TRUE);
    SendMessageW(status_bar_, WM_SIZE, 0, 0);
    updateTerminalSelection();
}

void AppWindow::showTab(int index) {
    current_tab_ = index;
    if (TabCtrl_GetCurSel(tab_ctrl_) != index) {
        TabCtrl_SetCurSel(tab_ctrl_, index);
    }

    auto show = [](HWND hwnd, bool visible) {
        ShowWindow(hwnd, visible ? SW_SHOW : SW_HIDE);
    };

    bool chat = (index == 0);
    bool terminals = (index == 1);
    bool summary = (index == 2);

    show(chat_display_, chat);
    show(chat_input_, chat);
    show(chat_send_, chat);

    show(agent_tab_ctrl_, terminals);
    show(terminal_view_.hwnd(), terminals);
    show(terminal_input_, terminals);
    show(terminal_send_, terminals);

    show(summary_text_, summary);

    if (terminals) {
        syncTerminalTabs();
        updateTerminalSelection();
    }
}

void AppWindow::syncTerminalTabs() {
    terminal_tab_order_.clear();
    TabCtrl_DeleteAllItems(agent_tab_ctrl_);

    for (size_t i = 0; i < tree_agents_.size(); ++i) {
        const auto& agent = tree_agents_[i];
        terminal_tab_order_.push_back(agent.id);
        TCITEMW item{};
        item.mask = TCIF_TEXT;
        item.pszText = const_cast<wchar_t*>(agent.label.c_str());
        TabCtrl_InsertItem(agent_tab_ctrl_, static_cast<int>(i), &item);
    }

    if (selected_terminal_agent_id_.empty() && !terminal_tab_order_.empty()) {
        selected_terminal_agent_id_ = terminal_tab_order_.front();
    }
    updateTerminalSelection();
}

void AppWindow::selectAgent(const std::string& agent_id, bool switch_to_terminal) {
    if (agent_id.empty()) {
        return;
    }

    selected_agent_id_ = agent_id;
    selected_terminal_agent_id_ = agent_id;

    if (HTREEITEM item = findTreeItemById(tree_view_, TreeView_GetRoot(tree_view_), agent_id)) {
        suppress_tree_selection_ = true;
        TreeView_SelectItem(tree_view_, item);
        suppress_tree_selection_ = false;
    }

    if (switch_to_terminal) {
        showTab(1);
    } else {
        syncTerminalTabs();
        updateTerminalSelection();
    }
}

void AppWindow::updateTerminalSelection() {
    if (!agent_tab_ctrl_) {
        return;
    }

    if (selected_terminal_agent_id_.empty() && !terminal_tab_order_.empty()) {
        selected_terminal_agent_id_ = terminal_tab_order_.front();
    }

    AgentProcess* proc = nullptr;
    if (!selected_terminal_agent_id_.empty()) {
        proc = agents_.getLatestByPrefix(selected_terminal_agent_id_);
        auto it = std::find(terminal_tab_order_.begin(), terminal_tab_order_.end(), selected_terminal_agent_id_);
        if (it != terminal_tab_order_.end()) {
            suppress_terminal_tab_selection_ = true;
            TabCtrl_SetCurSel(agent_tab_ctrl_, static_cast<int>(std::distance(terminal_tab_order_.begin(), it)));
            suppress_terminal_tab_selection_ = false;
        }
    }

    terminal_view_.setBuffer(proc ? &proc->terminal : nullptr);
    terminal_view_.invalidate();
    EnableWindow(terminal_input_, !selected_terminal_agent_id_.empty());
    EnableWindow(terminal_send_, !selected_terminal_agent_id_.empty());

    if (proc && proc->isInteractive() && terminal_view_.hwnd()) {
        RECT rc{};
        GetClientRect(terminal_view_.hwnd(), &rc);
        HDC hdc = GetDC(terminal_view_.hwnd());
        HFONT old_font = font_mono_ ? static_cast<HFONT>(SelectObject(hdc, font_mono_)) : nullptr;
        TEXTMETRICW tm{};
        GetTextMetricsW(hdc, &tm);
        if (old_font) {
            SelectObject(hdc, old_font);
        }
        ReleaseDC(terminal_view_.hwnd(), hdc);
        short cols = static_cast<short>(std::max(40, static_cast<int>(rc.right - rc.left) / std::max(static_cast<int>(tm.tmAveCharWidth), 1)));
        short rows = static_cast<short>(std::max(10, static_cast<int>(rc.bottom - rc.top) / std::max(static_cast<int>(tm.tmHeight + tm.tmExternalLeading), 1)));
        proc->resizeTerminal(cols, rows);
    }
}

void AppWindow::refreshDefaultLauncherUi() {
    ComboBox_SetCurSel(launcher_combo_, comboIndexForPreset(default_profile_.preset));
    SetWindowTextW(model_edit_, toWide(default_profile_.model).c_str());
    Button_SetCheck(danger_check_, default_profile_.dangerous_mode ? BST_CHECKED : BST_UNCHECKED);

    std::string command_line = default_profile_.command;
    if (!default_profile_.args.empty()) {
        if (!command_line.empty()) {
            command_line.push_back(' ');
        }
        command_line += default_profile_.args;
    }
    SetWindowTextW(command_edit_, toWide(command_line).c_str());
}

LaunchProfile AppWindow::buildProfileFromToolbar(bool use_default) const {
    LaunchProfile profile;
    profile.use_default = use_default;
    profile.preset = presetFromComboIndex(ComboBox_GetCurSel(launcher_combo_));
    profile.interactive_backend = (profile.preset == LaunchPreset::Codex)
        ? SessionBackend::ConPty
        : SessionBackend::LegacyPipe;
    profile.model = trimCopy(toUtf8(controlText(model_edit_)));
    profile.dangerous_mode = Button_GetCheck(danger_check_) == BST_CHECKED;

    for (const auto& part : splitCommandLineWindows(controlText(command_edit_))) {
        if (profile.command.empty()) {
            profile.command = toUtf8(part);
            continue;
        }
        if (!profile.args.empty()) {
            profile.args.push_back(' ');
        }
        profile.args += quoteCmdArg(toUtf8(part));
    }

    if (profile.preset == LaunchPreset::CustomLegacy && profile.command.empty()) {
        profile.command = "cmd.exe";
    }
    return profile;
}

LaunchProfile AppWindow::profileForAgent(const std::string& agent_id) const {
    auto it = agent_overrides_.find(agent_id);
    if (it != agent_overrides_.end() && !it->second.use_default) {
        return it->second;
    }
    LaunchProfile profile = default_profile_;
    profile.use_default = true;
    return profile;
}

void AppWindow::applyProfileToAgent(const std::string& agent_id, const LaunchProfile& profile, bool use_default) {
    if (agent_id.empty()) {
        return;
    }
    if (use_default) {
        agent_overrides_.erase(agent_id);
        addChatLine(L"System", L"Agent launcher reset to inherit the shared default for " + toWide(agent_id) + L".", kDimText);
        return;
    }

    LaunchProfile resolved = profile;
    resolved.use_default = false;
    agent_overrides_[agent_id] = resolved;
    addChatLine(L"System", L"Updated launcher override for " + toWide(agent_id) + L" to " + toWide(launchPresetName(resolved.preset)) + L".", kDimText);
}

// ── Commands ───────────────────────────────────────────────────────

void AppWindow::onCommand(WORD id, WORD code) {
    switch (id) {
    case IDC_GO_BUTTON:
        if (code == BN_CLICKED) {
            onGoClicked();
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
    case IDC_LAUNCHER_COMBO:
        if (code == CBN_SELCHANGE) {
            default_profile_ = buildProfileFromToolbar(false);
        }
        break;
    case IDC_MODEL_EDIT:
    case IDC_COMMAND_EDIT:
        if (code == EN_CHANGE) {
            default_profile_ = buildProfileFromToolbar(false);
        }
        break;
    case IDC_DANGER_CHECK:
        if (code == BN_CLICKED) {
            default_profile_ = buildProfileFromToolbar(false);
        }
        break;
    case IDM_AGENT_USE_DEFAULT:
        applyProfileToAgent(selected_agent_id_, LaunchProfile{}, true);
        break;
    case IDM_AGENT_OVERRIDE_CURRENT:
        applyProfileToAgent(selected_agent_id_, buildProfileFromToolbar(false), false);
        break;
    case IDM_AGENT_FORCE_CODEX: {
        LaunchProfile profile = buildProfileFromToolbar(false);
        profile.preset = LaunchPreset::Codex;
        profile.interactive_backend = SessionBackend::ConPty;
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
        applyProfileToAgent(selected_agent_id_, profile, false);
        break;
    }
    default:
        break;
    }
}

LRESULT AppWindow::onNotify(NMHDR* nmhdr) {
    if (!nmhdr) {
        return 0;
    }

    if (nmhdr->idFrom == IDC_TAB_CTRL && nmhdr->code == TCN_SELCHANGE) {
        showTab(TabCtrl_GetCurSel(tab_ctrl_));
    }

    if (nmhdr->idFrom == IDC_AGENT_TAB_CTRL && nmhdr->code == TCN_SELCHANGE && !suppress_terminal_tab_selection_) {
        int index = TabCtrl_GetCurSel(agent_tab_ctrl_);
        if (index >= 0 && index < static_cast<int>(terminal_tab_order_.size())) {
            selected_terminal_agent_id_ = terminal_tab_order_[static_cast<size_t>(index)];
            selected_agent_id_ = selected_terminal_agent_id_;
            updateTerminalSelection();
            if (HTREEITEM item = findTreeItemById(tree_view_, TreeView_GetRoot(tree_view_), selected_agent_id_)) {
                suppress_tree_selection_ = true;
                TreeView_SelectItem(tree_view_, item);
                suppress_tree_selection_ = false;
            }
        }
    }

    if (nmhdr->idFrom == IDC_TEAM_TREE && nmhdr->code == TVN_SELCHANGEDW && !suppress_tree_selection_) {
        auto* view = reinterpret_cast<NMTREEVIEWW*>(nmhdr);
        auto* current = reinterpret_cast<const char*>(view->itemNew.lParam);
        if (current) {
            selectAgent(current, true);
        }
    }

    if (nmhdr->idFrom == IDC_TEAM_TREE && nmhdr->code == NM_RCLICK) {
        HTREEITEM item = TreeView_GetSelection(tree_view_);
        if (item) {
            TVITEMW tv{};
            tv.mask = TVIF_PARAM;
            tv.hItem = item;
            if (TreeView_GetItem(tree_view_, &tv)) {
                auto* current = reinterpret_cast<const char*>(tv.lParam);
                if (current) {
                    selected_agent_id_ = current;
                }
            }
        }
        POINT pt{};
        GetCursorPos(&pt);
        HMENU menu = CreatePopupMenu();
        AppendMenuW(menu, MF_STRING, IDM_AGENT_USE_DEFAULT, L"Inherit Shared Default");
        AppendMenuW(menu, MF_STRING, IDM_AGENT_OVERRIDE_CURRENT, L"Override With Toolbar");
        AppendMenuW(menu, MF_SEPARATOR, 0, nullptr);
        AppendMenuW(menu, MF_STRING, IDM_AGENT_FORCE_CODEX, L"Force Codex");
        AppendMenuW(menu, MF_STRING, IDM_AGENT_FORCE_CLAUDE, L"Force Claude (legacy)");
        TrackPopupMenu(menu, TPM_RIGHTBUTTON, pt.x, pt.y, 0, hwnd_, nullptr);
        DestroyMenu(menu);
        return 0;
    }

    if (nmhdr->idFrom == IDC_TEAM_TREE && nmhdr->code == NM_CUSTOMDRAW) {
        auto* cd = reinterpret_cast<NMTVCUSTOMDRAW*>(nmhdr);
        switch (cd->nmcd.dwDrawStage) {
        case CDDS_PREPAINT:
            return CDRF_NOTIFYITEMDRAW;
        case CDDS_ITEMPREPAINT:
            cd->clrText = (cd->nmcd.uItemState & CDIS_SELECTED) ? RGB(255, 255, 255) : kTextColor;
            cd->clrTextBk = (cd->nmcd.uItemState & CDIS_SELECTED) ? RGB(50, 80, 130) : kPanelBg;
            return CDRF_NEWFONT;
        default:
            break;
        }
    }

    return 0;
}

void AppWindow::onTimer(UINT_PTR id) {
    switch (id) {
    case IDT_OUTPUT_POLL: {
        agents_.pollOutput([this](AgentProcess* proc, const std::string&) {
            if (proc && selected_terminal_agent_id_ == baseAgentIdFromProcess(proc->id)) {
                terminal_view_.invalidate();
            }
        });

        for (auto* proc : agents_.getAll()) {
            while (auto completed = proc->drainCompletedPrompt()) {
                handleCompletedPrompt(proc, *completed);
            }
            if (proc->hasFinishedRun() && !proc->completionHandled) {
                handleAgentTermination(proc);
                proc->completionHandled = true;
            }
        }
        break;
    }
    case IDT_AUTOMATION:
        pollAutomation();
        break;
    case IDT_TREE_REFRESH: {
        int alive = 0;
        for (auto* proc : agents_.getAll()) {
            if (!proc->isDone()) {
                ++alive;
            }
        }
        std::wstring status = std::to_wstring(tree_agents_.size()) + L" agents";
        if (alive > 0) {
            status += L"  " + std::to_wstring(alive) + L" active sessions";
        }
        SendMessageW(status_bar_, SB_SETTEXTW, 1, reinterpret_cast<LPARAM>(status.c_str()));
        std::wstring mcp = L"MCP: " + toWide(mcp_status_) + L"  Trust: " + toWide(trust_status_);
        SendMessageW(status_bar_, SB_SETTEXTW, 2, reinterpret_cast<LPARAM>(mcp.c_str()));
        break;
    }
    case IDT_OVERSIGHT: {
        if (phase_ != Phase::Execution || workers_done_ >= kWorkerCount) {
            break;
        }
        std::ostringstream progress;
        for (const auto& worker : { std::string("worker-1"), std::string("worker-2"), std::string("worker-3") }) {
            progress << worker << ": " << (worker_finished_[worker] ? "done" : "running") << "\n";
        }
        std::string leader = (oversight_round_ % 2 == 0) ? "erasmus" : "fenrus";
        auto* proc = agents_.getLatestByPrefix(leader);
        if (proc && proc->awaitingResponse()) {
            break;
        }
        std::string prompt =
            "Provide a short oversight note for the current team run. "
            "Comment on progress and any visible risks.\n\n" + progress.str();
        routePromptToAgent(leader, prompt, L"System", false, "oversight-" + leader);
        ++oversight_round_;
        break;
    }
    default:
        break;
    }
}

void AppWindow::onDestroy() {
    KillTimer(hwnd_, IDT_OUTPUT_POLL);
    KillTimer(hwnd_, IDT_AUTOMATION);
    KillTimer(hwnd_, IDT_TREE_REFRESH);
    KillTimer(hwnd_, IDT_OVERSIGHT);

    shutdownAutomation();
    agents_.killAll();

    if (font_ui_) DeleteObject(font_ui_);
    if (font_mono_) DeleteObject(font_mono_);
    if (font_bold_) DeleteObject(font_bold_);
    if (bg_brush_) DeleteObject(bg_brush_);
    if (panel_brush_) DeleteObject(panel_brush_);
    if (edit_brush_) DeleteObject(edit_brush_);
}

void AppWindow::sendChatToErasmus() {
    std::wstring text = controlText(chat_input_);
    if (text.empty()) {
        return;
    }
    SetWindowTextW(chat_input_, L"");
    addChatLine(L"User", text, kUserColor);

    std::string prompt =
        "You are Wizard Erasmus, continuing the leaders chat inside Team App. "
        "Respond directly to the user's latest message. Keep the reply concise and actionable.\n\n"
        "User message:\n" + toUtf8(text);
    routePromptToAgent("erasmus", prompt, L"User", false, "manual-erasmus");
}

void AppWindow::sendTerminalInputToSelectedAgent() {
    if (selected_terminal_agent_id_.empty()) {
        return;
    }
    std::wstring text = controlText(terminal_input_);
    if (text.empty()) {
        return;
    }
    SetWindowTextW(terminal_input_, L"");

    const TreeAgent* agent = findTreeAgent(tree_agents_, selected_terminal_agent_id_);
    std::wstring label = agent ? agent->label : toWide(selected_terminal_agent_id_);
    addChatLine(L"User", L"[To " + label + L"] " + text, kUserColor);
    routePromptToAgent(selected_terminal_agent_id_, toUtf8(text), L"User", false,
        "manual-" + selected_terminal_agent_id_);
}

std::string AppWindow::nextTag(const std::string& prefix) {
    ++task_counter_;
    std::ostringstream tag;
    tag << prefix << "-" << task_counter_;
    return tag.str();
}

AgentProcess* AppWindow::ensureAgentSession(const std::string& id, const std::wstring& label,
                                            const std::string& role, const std::string& cwd) {
    LaunchProfile profile = profileForAgent(id);
    if (profile.preset != LaunchPreset::Codex || profile.interactive_backend != SessionBackend::ConPty) {
        return nullptr;
    }
    if (!ensureCodexEnvironment(profile, cwd)) {
        return nullptr;
    }

    if (auto* current = agents_.getLatestByPrefix(id)) {
        if (!current->isDone()) {
            return current;
        }
    }

    std::string spawn_id = agents_.getLatestByPrefix(id) ? nextTag(id + "-session") : id;
    AgentProcess* proc = agents_.spawn(spawn_id, role, label, profile, "", cwd);
    if (proc && proc->status != AgentStatus::Error && proc->isInteractive()) {
        ++token_metrics_.interactive_sessions;
        updateAgentStatus(id, "working");
    }
    return proc;
}

void AppWindow::routePromptToAgent(const std::string& agent_id, const std::string& prompt,
                                   const std::wstring&, bool add_chat_notice,
                                   const std::string& tag_prefix) {
    if (agent_id.empty() || trimCopy(prompt).empty()) {
        return;
    }

    const TreeAgent* agent = findTreeAgent(tree_agents_, agent_id);
    std::wstring label = agent ? agent->label : toWide(agent_id);
    std::string role = agent ? agent->role : "worker";
    std::string cwd = target_project_path_.empty() ? "." : target_project_path_;
    LaunchProfile profile = profileForAgent(agent_id);
    std::string tag = nextTag(tag_prefix.empty() ? agent_id : tag_prefix);

    ++token_metrics_.total_agent_calls;

    if (profile.preset == LaunchPreset::Codex && profile.interactive_backend == SessionBackend::ConPty) {
        AgentProcess* proc = ensureAgentSession(agent_id, label, role, cwd);
        if (!proc) {
            if (mcp_status_ == "missing_codex") {
                addChatLine(L"System", L"Codex CLI was not found. Install Codex or point the launcher override at codex.exe before starting " + label + L".", kErrorColor);
            } else {
                addChatLine(L"System", L"Failed to start Codex session for " + label + L".", kErrorColor);
            }
            return;
        }
        if (!proc->queuePrompt(prompt, tag)) {
            if (proc->status == AgentStatus::Error) {
                addChatLine(L"System", label + L" could not accept the new prompt because the Codex session is in an error state.", kErrorColor);
            } else {
                addChatLine(L"System", label + L" is still handling the previous prompt.", kErrorColor);
            }
            return;
        }
    } else {
        std::string proc_id = agent_id + "-" + tag;
        legacy_prompt_tags_[proc_id] = tag;
        legacy_prompt_agents_[proc_id] = agent_id;
        agents_.spawn(proc_id, role, label, profile, wrapPromptForMarkers(prompt, tag), cwd);
    }

    selected_terminal_agent_id_ = agent_id;
    syncTerminalTabs();
    updateTerminalSelection();

    if (add_chat_notice) {
        addChatLine(L"System", L"Routed prompt to " + label + L".", kDimText);
    }
}
void AppWindow::spawnWorkers(const std::string& erasmusPlan) {
    workers_launched_ = true;
    phase_ = Phase::Execution;
    workers_done_ = 0;
    workers_errored_ = 0;
    worker_finished_.clear();

    addChatLine(L"System", L"Workers are launching in live terminal sessions.", kDimText);
    addChatLine(L"Erasmus", L"Dispatching the approved subtasks to Worker 1, Worker 2, and Worker 3.", kErasmusColor);
    SendMessageW(status_bar_, SB_SETTEXTW, 0, reinterpret_cast<LPARAM>(L"Execution phase"));

    for (int index = 1; index <= 3; ++index) {
        std::string worker_id = "worker-" + std::to_string(index);
        std::string section = extractWorkerSection(erasmusPlan, index);
        if (section.empty()) {
            section =
                "Follow the team plan and take ownership of the part that best fits " + worker_id + ". "
                "Use the current project as your working directory.";
        }
        std::string worker_prompt =
            "You are " + worker_id + " inside Wizard Team App. "
            "Carry out the assigned subtask directly in the target project. "
            "Do the work, verify the result with a direct check, then summarize the concrete changes you made. "
            "Only claim exact whitespace, byte-level properties, or completion details if you explicitly verified them, "
            "and do not add extra requirements the original task did not ask for.\n\n"
            "Original task:\n" + current_task_utf8_ + "\n\n"
            "Erasmus plan section:\n" + section;
        routePromptToAgent(worker_id, worker_prompt, L"Erasmus", false, worker_id + "-task");
        updateAgentStatus(worker_id, "working");
    }
}

void AppWindow::onWorkersDone() {
    phase_ = Phase::Synthesis;
    addChatLine(L"System", L"All worker task prompts completed. Erasmus is synthesizing the results.", kDimText);
    SendMessageW(status_bar_, SB_SETTEXTW, 0, reinterpret_cast<LPARAM>(L"Synthesis phase"));
    updateAgentStatus("erasmus", "working");
    updateAgentStatus("fenrus", "waiting");

    std::ostringstream outputs;
    for (const auto& worker : { std::string("worker-1"), std::string("worker-2"), std::string("worker-3") }) {
        outputs << "=== " << worker << " ===\n"
                << last_completed_response_[worker] << "\n\n";
    }

    std::string prompt =
        "You are Wizard Erasmus. Synthesize the worker results into one concise delivery summary.\n\n"
        "Original task:\n" + current_task_utf8_ + "\n\n"
        "Worker results:\n" + outputs.str() +
        "\nState what was completed, what remains risky, and what the user should know next. "
        "Only claim facts supported by the worker outputs. Do not introduce extra requirements or unsupported verification claims.";
    routePromptToAgent("erasmus", prompt, L"System", false, "erasmus-synthesis");
}

void AppWindow::onSynthesisDone(const std::string& synthesis) {
    phase_ = Phase::Validation;
    updateAgentStatus("erasmus", "done");
    updateAgentStatus("fenrus", "working");
    addChatLine(L"System", L"Fenrus is validating Erasmus's synthesis against the worker output.", kDimText);
    SendMessageW(status_bar_, SB_SETTEXTW, 0, reinterpret_cast<LPARAM>(L"Validation phase"));

    std::ostringstream outputs;
    for (const auto& worker : { std::string("worker-1"), std::string("worker-2"), std::string("worker-3") }) {
        outputs << "=== " << worker << " ===\n"
                << last_completed_response_[worker] << "\n\n";
    }

    std::string prompt =
        "You are Fenrus. Validate the final result against the original task and the worker outputs.\n\n"
        "Original task:\n" + current_task_utf8_ + "\n\n"
        "Erasmus synthesis:\n" + synthesis + "\n\n"
        "Worker outputs:\n" + outputs.str() +
        "\nWhen the task involves files or code in the target project, independently inspect the relevant artifacts before deciding. "
        "Say what you directly checked. Rate the result, note real risks, and end with VERDICT: PASS, PASS WITH NOTES, or FAIL.";
    routePromptToAgent("fenrus", prompt, L"System", false, "fenrus-validation");
}

void AppWindow::onValidationDone(const std::string& validation) {
    phase_ = Phase::Complete;
    updateAgentStatus("fenrus", "done");
    addChatLine(L"System", L"Task complete. Summary is available in the Summary tab.", kDimText);
    SendMessageW(status_bar_, SB_SETTEXTW, 0, reinterpret_cast<LPARAM>(L"Complete"));

    std::ostringstream summary;
    summary << "=== TASK ===\r\n" << current_task_utf8_ << "\r\n\r\n";
    summary << "=== ACTIVE PROVIDER ===\r\n";
    for (const auto& agent : tree_agents_) {
        summary << agent.id << ": " << launchPresetName(profileForAgent(agent.id).preset) << "\r\n";
    }
    summary << "\r\n=== WORKER RESULTS ===\r\n";
    for (const auto& worker : { std::string("worker-1"), std::string("worker-2"), std::string("worker-3") }) {
        summary << "\r\n--- " << worker << " ---\r\n"
                << last_completed_response_[worker] << "\r\n";
    }
    summary << "\r\n=== ERASMUS SYNTHESIS ===\r\n" << last_completed_response_["erasmus"] << "\r\n";
    summary << "\r\n=== FENRUS VALIDATION ===\r\n" << validation << "\r\n";
    summary << "\r\n=== METRICS ===\r\n";
    summary << "agent launches: " << token_metrics_.total_agent_calls << "\r\n";
    summary << "interactive sessions: " << token_metrics_.interactive_sessions << "\r\n";
    summary << "local preprocessing: " << token_metrics_.local_llm_calls << "\r\n";
    summary << "fallbacks: " << token_metrics_.fallback_count << "\r\n";

    SetWindowTextW(summary_text_, toWide(summary.str()).c_str());
    showTab(2);
}

void AppWindow::updateAgentStatus(const std::string& idPrefix, const std::string& newStatus) {
    std::function<void(std::vector<TreeAgent>&)> apply = [&](std::vector<TreeAgent>& agents) {
        for (auto& agent : agents) {
            if (startsWith(agent.id, idPrefix) || startsWith(idPrefix, agent.id)) {
                agent.status = newStatus;
            }
            apply(agent.children);
        }
    };
    apply(tree_agents_);
    refreshTree();
}

void AppWindow::handleCompletedPrompt(AgentProcess* proc, const CompletedPrompt& prompt) {
    if (!proc) {
        return;
    }

    const std::string base_id = baseAgentIdFromProcess(proc->id);
    last_completed_response_[base_id] = prompt.response;
    terminal_view_.invalidate();

    COLORREF color = kWorkerColor;
    if (base_id == "erasmus") {
        color = kErasmusColor;
    } else if (base_id == "fenrus") {
        color = kFenrusColor;
    }

    const TreeAgent* agent = findTreeAgent(tree_agents_, base_id);
    std::wstring label = agent ? agent->label : proc->label;

    if (startsWith(prompt.tag, "erasmus-plan") || startsWith(prompt.tag, "erasmus-adjust")) {
        erasmus_plan_ = prompt.response;
        erasmus_history_ += "\n" + prompt.response;
        addChatLine(L"Erasmus", toWide(prompt.response), color);
        updateAgentStatus("erasmus", "done");

        std::string review_prompt =
            "You are Fenrus, reviewing Erasmus's team plan. "
            "Call out concrete flaws. Decide whether the plan should execute now or must be revised first. "
            "End with exactly one line: DECISION: EXECUTE or DECISION: REVISE.\n\n"
            "Original task:\n" + current_task_utf8_ + "\n\n"
            "Plan:\n" + prompt.response;
        routePromptToAgent("fenrus", review_prompt, L"System", false, "fenrus-review");
        updateAgentStatus("fenrus", "working");
        return;
    }

    if (startsWith(prompt.tag, "fenrus-review")) {
        fenrus_history_ += "\n" + prompt.response;
        addChatLine(L"Fenrus", toWide(prompt.response), color);
        updateAgentStatus("fenrus", "done");

        std::string lower = toLowerCopy(prompt.response);
        bool wants_revision = lower.find("decision: revise") != std::string::npos;
        if (!wants_revision && lower.find("decision: execute") == std::string::npos) {
            wants_revision = lower.find("revise") != std::string::npos;
        }
        wants_revision = wants_revision && review_round_ < kMaxReviewRounds;
        if (wants_revision) {
            ++review_round_;
            std::string revise_prompt =
                "Fenrus reviewed your plan and requested revisions. "
                "Adjust the plan accordingly, keep exactly three worker assignments, and be concrete.\n\n"
                "Fenrus review:\n" + prompt.response + "\n\nCurrent plan:\n" + erasmus_plan_;
            routePromptToAgent("erasmus", revise_prompt, L"System", false, "erasmus-adjust");
            updateAgentStatus("erasmus", "working");
        } else if (!workers_launched_) {
            spawnWorkers(erasmus_plan_);
        }
        return;
    }

    if (startsWith(prompt.tag, "worker-")) {
        addChatLine(label, toWide(prompt.response), color);
        if (!worker_finished_[base_id]) {
            worker_finished_[base_id] = true;
            ++workers_done_;
        }
        updateAgentStatus(base_id, "done");
        if (workers_done_ >= kWorkerCount) {
            onWorkersDone();
        }
        return;
    }

    if (startsWith(prompt.tag, "erasmus-synthesis")) {
        addChatLine(L"Erasmus", toWide(prompt.response), color);
        onSynthesisDone(prompt.response);
        return;
    }

    if (startsWith(prompt.tag, "fenrus-validation")) {
        addChatLine(L"Fenrus", toWide(prompt.response), color);
        onValidationDone(prompt.response);
        return;
    }

    if (startsWith(prompt.tag, "manual-") || startsWith(prompt.tag, "oversight-")) {
        addChatLine(label, toWide(prompt.response), color);
        updateAgentStatus(base_id, "done");
        return;
    }

    addChatLine(label, toWide(prompt.response), color);
}

void AppWindow::handleAgentTermination(AgentProcess* proc) {
    if (!proc) {
        return;
    }

    const std::string base_id = baseAgentIdFromProcess(proc->id);
    if (proc->usesCodexExecTransport()) {
        proc->finalizeFinishedRun();
        if (proc->status == AgentStatus::Error && phase_ != Phase::Complete) {
            std::wstring label = proc->label.empty() ? toWide(base_id) : proc->label;
            addChatLine(L"System", label + L" Codex session failed.", kErrorColor);
            updateAgentStatus(base_id, "error");
        }
        return;
    }

    if (proc->backend == SessionBackend::LegacyPipe) {
        auto tag_it = legacy_prompt_tags_.find(proc->id);
        if (tag_it != legacy_prompt_tags_.end()) {
            std::string output;
            {
                std::lock_guard lock(proc->outputMutex);
                output = proc->outputBuffer;
            }
            std::string response = output;
            if (auto tagged = extractTaggedText(output, tag_it->second)) {
                response = *tagged;
            }
            handleCompletedPrompt(proc, CompletedPrompt{ tag_it->second, response });
            legacy_prompt_tags_.erase(tag_it);
            legacy_prompt_agents_.erase(proc->id);
            return;
        }
    }

    if (proc->backend == SessionBackend::ConPty && phase_ != Phase::Complete && proc->status == AgentStatus::Error) {
        std::wstring label = proc->label.empty() ? toWide(base_id) : proc->label;
        addChatLine(L"System", label + L" terminal session exited unexpectedly.", kErrorColor);
        updateAgentStatus(base_id, "error");
    }
}

void AppWindow::addChatLine(const std::wstring& sender, const std::wstring& text, COLORREF color) {
    std::lock_guard lock(chat_mutex_);
    chat_lines_.push_back({ sender, text, color });
    richAppend(chat_display_, L"[" + sender + L"] ", color, true);
    richAppend(chat_display_, text + L"\r\n", color, false);
    SendMessageW(chat_display_, WM_VSCROLL, SB_BOTTOM, 0);
}

void AppWindow::onGoClicked(const std::wstring& taskOverride) {
    std::wstring task = taskOverride.empty() ? controlText(prompt_edit_) : taskOverride;
    if (task.empty()) {
        return;
    }
    SetWindowTextW(prompt_edit_, L"");

    current_task_utf8_ = toUtf8(task);
    target_project_path_ = detectProjectPath(current_task_utf8_);
    erasmus_plan_.clear();
    erasmus_history_.clear();
    fenrus_history_.clear();
    project_summary_.clear();
    worker_finished_.clear();
    last_completed_response_.clear();
    legacy_prompt_tags_.clear();
    legacy_prompt_agents_.clear();
    workers_done_ = 0;
    workers_errored_ = 0;
    workers_launched_ = false;
    oversight_round_ = 0;
    review_round_ = 0;
    phase_ = Phase::Planning;

    default_profile_ = buildProfileFromToolbar(false);

    tree_agents_.clear();
    tree_agents_.push_back({ "erasmus", L"Erasmus", "leader", "working", {} });
    tree_agents_.push_back({ "fenrus", L"Fenrus", "leader", "waiting", {} });
    tree_agents_.push_back({ "worker-1", L"Worker 1", "worker", "waiting", {} });
    tree_agents_.push_back({ "worker-2", L"Worker 2", "worker", "waiting", {} });
    tree_agents_.push_back({ "worker-3", L"Worker 3", "worker", "waiting", {} });

    selected_agent_id_ = "erasmus";
    selected_terminal_agent_id_ = "erasmus";
    refreshTree();
    syncTerminalTabs();
    updateTerminalSelection();

    addChatLine(L"System", L"Creating team for: " + task, kDimText);
    if (!target_project_path_.empty()) {
        addChatLine(L"System", L"Target project: " + toWide(target_project_path_), kDimText);
        HWND notify = hwnd_;
        std::string project_path = target_project_path_;
        std::thread([this, notify, project_path]() {
            json input;
            input["action"] = "scan";
            input["project_path"] = project_path;
            auto scan = agents_.runPythonScript("src/team_app/project_scanner.py", input.dump(), 15000);
            if (!scan.success) {
                return;
            }
            try {
                auto parsed = json::parse(scan.json_output);
                if (!parsed.contains("structure_summary")) {
                    return;
                }
                auto summary = std::make_unique<std::string>(parsed["structure_summary"].get<std::string>());
                if (notify && IsWindow(notify)) {
                    PostMessageW(notify, WM_TEAM_CREATED, 0, reinterpret_cast<LPARAM>(summary.release()));
                }
            } catch (...) {
                return;
            }
        }).detach();
    }

    std::string project_note;
    if (!target_project_path_.empty()) {
        project_note =
            "\n\nProject path: " + target_project_path_ +
            "\nWork inside this directory. Use relative file paths from there.";
    }

    std::string erasmus_prompt =
        "You are Wizard Erasmus, leading a small software team in Team App. "
        "Create a concrete plan and break it into exactly three non-overlapping worker assignments. "
        "Use headings for Worker 1, Worker 2, and Worker 3. "
        "Do not ask for permission; proceed directly. "
        "This is the planning stage only: do not execute the task yet and do not claim the work is already complete.\n\n"
        "Task:\n" + current_task_utf8_ + project_note;

    addChatLine(L"System", L"Erasmus is creating the initial plan.", kDimText);
    SendMessageW(status_bar_, SB_SETTEXTW, 0, reinterpret_cast<LPARAM>(L"Planning phase"));
    routePromptToAgent("erasmus", erasmus_prompt, L"System", false, "erasmus-plan");
}

void AppWindow::refreshTree() {
    TreeView_DeleteAllItems(tree_view_);

    std::function<void(HTREEITEM, const TreeAgent&)> insert_node = [&](HTREEITEM parent, const TreeAgent& agent) {
        std::wstring text = agent.label + L" [" + toWide(agent.status) + L"]";
        TVINSERTSTRUCTW tvis{};
        tvis.hParent = parent;
        tvis.hInsertAfter = TVI_LAST;
        tvis.item.mask = TVIF_TEXT | TVIF_PARAM;
        tvis.item.pszText = const_cast<wchar_t*>(text.c_str());
        tvis.item.lParam = reinterpret_cast<LPARAM>(agent.id.c_str());
        HTREEITEM item = TreeView_InsertItem(tree_view_, &tvis);
        for (const auto& child : agent.children) {
            insert_node(item, child);
        }
        TreeView_Expand(tree_view_, item, TVE_EXPAND);
    };

    for (const auto& agent : tree_agents_) {
        insert_node(TVI_ROOT, agent);
    }

    if (!selected_agent_id_.empty()) {
        if (HTREEITEM item = findTreeItemById(tree_view_, TreeView_GetRoot(tree_view_), selected_agent_id_)) {
            suppress_tree_selection_ = true;
            TreeView_SelectItem(tree_view_, item);
            suppress_tree_selection_ = false;
        }
    }
}

void AppWindow::initAutomation() {
    { FILE* f = fopen("_auto_events.jsonl", "w"); if (f) fclose(f); }
    { FILE* f = fopen("_auto_resp.jsonl", "w"); if (f) fclose(f); }
    logEvent(json{{"ts", static_cast<unsigned long long>(GetTickCount64())}, {"type", "session_start"}}.dump());
}

HWND AppWindow::automationControl(const std::string& name) const {
    std::string key = toLowerCopy(trimCopy(name));
    if (key == "prompt" || key == "prompt_edit") return prompt_edit_;
    if (key == "go" || key == "go_button") return go_button_;
    if (key == "launcher" || key == "launcher_combo") return launcher_combo_;
    if (key == "model" || key == "model_edit") return model_edit_;
    if (key == "danger" || key == "danger_check") return danger_check_;
    if (key == "command" || key == "command_edit") return command_edit_;
    if (key == "tree" || key == "tree_view") return tree_view_;
    if (key == "tab" || key == "tab_ctrl" || key == "main_tab") return tab_ctrl_;
    if (key == "agent_tab" || key == "agent_tab_ctrl" || key == "terminal_tab") return agent_tab_ctrl_;
    if (key == "chat_display") return chat_display_;
    if (key == "chat_input") return chat_input_;
    if (key == "chat_send") return chat_send_;
    if (key == "terminal_input") return terminal_input_;
    if (key == "terminal_send") return terminal_send_;
    if (key == "summary" || key == "summary_text") return summary_text_;
    if (key == "status" || key == "status_bar") return status_bar_;
    if (key == "terminal_view") return terminal_view_.hwnd();
    return nullptr;
}

bool AppWindow::automationSetText(const std::string& control, const std::wstring& text, std::string& error) {
    HWND hwnd = automationControl(control);
    if (!hwnd) {
        error = "unknown control";
        return false;
    }
    SetWindowTextW(hwnd, text.c_str());
    WORD id = static_cast<WORD>(GetDlgCtrlID(hwnd));
    if (id == IDC_MODEL_EDIT || id == IDC_COMMAND_EDIT) {
        SendMessageW(hwnd_, WM_COMMAND, MAKEWPARAM(id, EN_CHANGE), reinterpret_cast<LPARAM>(hwnd));
    }
    return true;
}

bool AppWindow::automationClick(const std::string& control, std::string& error) {
    HWND hwnd = automationControl(control);
    if (!hwnd) {
        error = "unknown control";
        return false;
    }
    wchar_t class_name[32] = {};
    GetClassNameW(hwnd, class_name, 32);
    if (_wcsicmp(class_name, L"Button") == 0) {
        PostMessageW(hwnd, BM_CLICK, 0, 0);
        return true;
    }
    WORD id = static_cast<WORD>(GetDlgCtrlID(hwnd));
    onCommand(id, BN_CLICKED);
    return true;
}

bool AppWindow::automationSelectCombo(const std::string& control, int index, std::string& error) {
    HWND hwnd = automationControl(control);
    if (!hwnd) {
        error = "unknown control";
        return false;
    }
    int count = ComboBox_GetCount(hwnd);
    if (index < 0 || index >= count) {
        error = "combo index out of range";
        return false;
    }
    ComboBox_SetCurSel(hwnd, index);
    SendMessageW(hwnd_, WM_COMMAND, MAKEWPARAM(GetDlgCtrlID(hwnd), CBN_SELCHANGE), reinterpret_cast<LPARAM>(hwnd));
    return true;
}

bool AppWindow::automationSetCheck(const std::string& control, bool checked, std::string& error) {
    HWND hwnd = automationControl(control);
    if (!hwnd) {
        error = "unknown control";
        return false;
    }
    Button_SetCheck(hwnd, checked ? BST_CHECKED : BST_UNCHECKED);
    SendMessageW(hwnd_, WM_COMMAND, MAKEWPARAM(GetDlgCtrlID(hwnd), BN_CLICKED), reinterpret_cast<LPARAM>(hwnd));
    return true;
}

bool AppWindow::automationSelectTab(const std::string& control, int index, std::string& error) {
    HWND hwnd = automationControl(control);
    if (!hwnd) {
        error = "unknown control";
        return false;
    }
    int count = TabCtrl_GetItemCount(hwnd);
    if (index < 0 || index >= count) {
        error = "tab index out of range";
        return false;
    }
    TabCtrl_SetCurSel(hwnd, index);
    NMHDR hdr{};
    hdr.hwndFrom = hwnd;
    hdr.idFrom = static_cast<UINT_PTR>(GetDlgCtrlID(hwnd));
    hdr.code = TCN_SELCHANGE;
    onNotify(&hdr);
    return true;
}

bool AppWindow::automationInvoke(const std::string& action, std::string& error) {
    std::string key = toLowerCopy(trimCopy(action));
    WORD id = 0;
    if (key == "agent_use_default") id = IDM_AGENT_USE_DEFAULT;
    else if (key == "agent_override_current") id = IDM_AGENT_OVERRIDE_CURRENT;
    else if (key == "agent_force_codex") id = IDM_AGENT_FORCE_CODEX;
    else if (key == "agent_force_claude") id = IDM_AGENT_FORCE_CLAUDE;

    if (!id) {
        error = "unknown action";
        return false;
    }
    onCommand(id, 0);
    return true;
}

std::string AppWindow::automationControlText(const std::string& control, std::string& error) {
    HWND hwnd = automationControl(control);
    if (!hwnd) {
        error = "unknown control";
        return {};
    }
    if (hwnd == terminal_view_.hwnd()) {
        return buildAgentTranscript(selected_terminal_agent_id_);
    }
    return toUtf8(controlText(hwnd));
}

std::string AppWindow::buildAgentTranscript(const std::string& agent_id) {
    if (agent_id.empty()) {
        return {};
    }
    if (auto* proc = agents_.getLatestByPrefix(agent_id)) {
        std::lock_guard lock(proc->outputMutex);
        return proc->outputBuffer;
    }
    return {};
}

void AppWindow::pollAutomation() {
    std::ifstream input("_auto_cmd.json", std::ios::binary);
    if (!input) {
        return;
    }

    std::string data((std::istreambuf_iterator<char>(input)), std::istreambuf_iterator<char>());
    if (data.empty()) {
        return;
    }

    json cmd;
    try {
        cmd = json::parse(data);
    } catch (...) {
        return;
    }

    int seq = cmd.value("seq", -1);
    if (seq <= auto_last_seq_) {
        return;
    }
    auto_last_seq_ = seq;

    json resp;
    resp["seq"] = seq;
    resp["ts"] = static_cast<unsigned long long>(GetTickCount64());

    try {
        std::string name = cmd.value("cmd", "");
        if (name == "snapshot") {
            resp.update(json::parse(buildSnapshot()));
        } else if (name == "create_team") {
            SetWindowTextW(prompt_edit_, toWide(cmd.value("task", "")).c_str());
            PostMessageW(go_button_, BM_CLICK, 0, 0);
            resp["status"] = "ok";
            resp["queued"] = true;
        } else if (name == "get_chat") {
            resp["status"] = "ok";
            resp["lines"] = json::array();
            std::lock_guard lock(chat_mutex_);
            for (const auto& line : chat_lines_) {
                resp["lines"].push_back({
                    {"sender", toUtf8(line.sender)},
                    {"text", toUtf8(line.text)}
                });
            }
        } else if (name == "select_agent") {
            std::string agent_id = cmd.value("agent_id", "");
            bool switch_to_terminal = cmd.value("switch_to_terminal", true);
            selectAgent(agent_id, switch_to_terminal);
            resp["status"] = "ok";
            resp["selected_agent"] = selected_agent_id_;
            resp["selected_terminal_id"] = selected_terminal_agent_id_;
        } else if (name == "send_terminal") {
            std::string agent_id = cmd.value("agent_id", selected_terminal_agent_id_);
            std::string text = cmd.value("text", "");
            if (!agent_id.empty() && !text.empty()) {
                selected_terminal_agent_id_ = agent_id;
                SetWindowTextW(terminal_input_, toWide(text).c_str());
                PostMessageW(terminal_send_, BM_CLICK, 0, 0);
            }
            resp["status"] = "ok";
        } else if (name == "ui_set_text") {
            std::string error;
            resp["status"] = automationSetText(cmd.value("control", ""), toWide(cmd.value("text", "")), error) ? "ok" : "error";
            if (!error.empty()) resp["msg"] = error;
        } else if (name == "ui_click") {
            std::string error;
            resp["status"] = automationClick(cmd.value("control", ""), error) ? "ok" : "error";
            if (!error.empty()) resp["msg"] = error;
        } else if (name == "ui_select_combo") {
            std::string error;
            resp["status"] = automationSelectCombo(cmd.value("control", ""), cmd.value("index", -1), error) ? "ok" : "error";
            if (!error.empty()) resp["msg"] = error;
        } else if (name == "ui_set_check") {
            std::string error;
            resp["status"] = automationSetCheck(cmd.value("control", ""), cmd.value("checked", false), error) ? "ok" : "error";
            if (!error.empty()) resp["msg"] = error;
        } else if (name == "ui_select_tab") {
            std::string error;
            resp["status"] = automationSelectTab(cmd.value("control", ""), cmd.value("index", -1), error) ? "ok" : "error";
            if (!error.empty()) resp["msg"] = error;
        } else if (name == "ui_invoke") {
            std::string error;
            resp["status"] = automationInvoke(cmd.value("action", ""), error) ? "ok" : "error";
            if (!error.empty()) resp["msg"] = error;
        } else if (name == "get_control_text") {
            std::string error;
            std::string text = automationControlText(cmd.value("control", ""), error);
            resp["status"] = error.empty() ? "ok" : "error";
            if (!error.empty()) resp["msg"] = error;
            resp["text"] = text;
        } else if (name == "get_terminal_text") {
            std::string agent_id = cmd.value("agent_id", selected_terminal_agent_id_);
            resp["status"] = "ok";
            resp["agent_id"] = agent_id;
            resp["text"] = buildAgentTranscript(agent_id);
        } else if (name == "set_headless_prompts") {
            headless_prompts_ = cmd.value("enabled", false);
            resp["status"] = "ok";
            resp["enabled"] = headless_prompts_;
        } else if (name == "answer_trust_prompt") {
            automation_trust_decision_ = cmd.value("approved", false);
            resp["status"] = "ok";
            resp["pending_trust_project"] = pending_trust_project_;
        } else if (name == "request_project_trust") {
            resp["status"] = ensureProjectTrust(cmd.value("cwd", ".")) ? "ok" : "blocked";
            resp["trust_status"] = trust_status_;
            resp["pending_trust_project"] = pending_trust_project_;
        } else {
            resp["status"] = "error";
            resp["msg"] = "unknown cmd";
        }
    } catch (const std::exception& ex) {
        resp["status"] = "error";
        resp["msg"] = ex.what();
    }

    appendFile("_auto_resp.jsonl", resp.dump());
}

std::string AppWindow::buildSnapshot() {
    json snap;
    snap["status"] = "ok";
    snap["tab"] = current_tab_;
    snap["agents"] = tree_agents_.size();
    snap["chat_lines"] = chat_lines_.size();
    snap["prompt"] = toUtf8(controlText(prompt_edit_));
    snap["selected_agent"] = selected_agent_id_;
    snap["selected_terminal_id"] = selected_terminal_agent_id_;
    snap["terminal_tab_count"] = terminal_tab_order_.size();
    snap["mcp_status"] = mcp_status_;
    snap["trust_status"] = trust_status_;
    snap["pending_trust_project"] = pending_trust_project_;
    snap["headless_prompts"] = headless_prompts_;
    snap["default_provider"] = launchPresetName(default_profile_.preset);
    snap["codex_cli_available"] = codexCliAvailable();
    snap["codex_cli_path"] = resolveCodexCliPath();

    json providers = json::object();
    json backends = json::object();
    for (const auto& agent : tree_agents_) {
        LaunchProfile profile = profileForAgent(agent.id);
        providers[agent.id] = launchPresetName(profile.preset);
        backends[agent.id] = (profile.preset == LaunchPreset::Codex && profile.interactive_backend == SessionBackend::ConPty)
            ? "pty"
            : "legacy";
    }
    snap["active_provider_by_agent"] = providers;
    snap["session_backend_by_agent"] = backends;
    return snap.dump();
}
void AppWindow::shutdownAutomation() {
    logEvent(json{{"ts", static_cast<unsigned long long>(GetTickCount64())}, {"type", "session_end"}}.dump());
}

bool AppWindow::ensureCodexEnvironment(const LaunchProfile& profile, const std::string& cwd) {
    if (profile.preset != LaunchPreset::Codex) {
        return true;
    }
    if (!codexCliAvailable()) {
        mcp_status_ = "missing_codex";
        return false;
    }
    if (!ensureCodexMcpServer()) {
        return false;
    }
    return ensureProjectTrust(cwd);
}

bool AppWindow::ensureCodexMcpServer() {
    if (codex_mcp_ready_) {
        return true;
    }
    std::string codex_cli = resolveCodexCliPath();
    if (codex_cli.empty()) {
        mcp_status_ = "missing_codex";
        return false;
    }

    std::filesystem::path repo_root = resolveRepoRoot();
    std::filesystem::path bridge_binary = repo_root / "build" / "wizard_erasmus.exe";
    std::filesystem::path bridge_script = repo_root / "src" / "mcp" / "codex_bridge_server.py";

    if (repo_root.empty() || !std::filesystem::exists(bridge_binary) || !std::filesystem::exists(bridge_script)) {
        mcp_status_ = "missing_bridge";
        return false;
    }

    auto get = agents_.runCommand(quoteCmdArg(codex_cli) + " mcp get wizard-codex --json", repo_root.string(), 15000);
    bool needs_update = true;
    if (get.success) {
        if (get.output.find(bridge_binary.string()) != std::string::npos &&
            get.output.find(bridge_script.string()) != std::string::npos) {
            needs_update = false;
        } else {
            agents_.runCommand(quoteCmdArg(codex_cli) + " mcp remove wizard-codex", repo_root.string(), 15000);
            mcp_status_ = "repaired";
        }
    }

    if (needs_update) {
        std::string cmd =
            quoteCmdArg(codex_cli) + " mcp add wizard-codex --env " +
            quoteCmdArg("WIZARD_CODEX_BINARY=" + bridge_binary.string()) +
            " -- python " + quoteCmdArg(bridge_script.string());
        auto add = agents_.runCommand(cmd, repo_root.string(), 20000);
        if (!add.success) {
            mcp_status_ = "add_failed";
            return false;
        }
    }

    codex_mcp_ready_ = true;
    mcp_status_ = (mcp_status_ == "repaired") ? "ready_repaired" : "ready";
    return true;
}

bool AppWindow::ensureProjectTrust(const std::string& cwd) {
    std::filesystem::path path = cwd.empty() ? std::filesystem::current_path() : std::filesystem::absolute(cwd);
    if (isProjectTrusted(path)) {
        trust_status_ = "trusted";
        pending_trust_project_.clear();
        return true;
    }

    pending_trust_project_ = path.string();

    if (headless_prompts_) {
        if (!automation_trust_decision_.has_value()) {
            trust_status_ = "prompt_required";
            return false;
        }
        bool approved = *automation_trust_decision_;
        automation_trust_decision_.reset();
        if (!approved) {
            trust_status_ = "denied";
            return false;
        }
        if (!writeProjectTrust(path)) {
            trust_status_ = "write_failed";
            return false;
        }
        trust_status_ = "trusted";
        pending_trust_project_.clear();
        return true;
    }

    std::wstring message =
        L"Codex is about to run in this project:\n\n" + path.wstring() +
        L"\n\nTeam App needs to add it to ~/.codex/config.toml as a trusted project. Continue?";
    int choice = MessageBoxW(hwnd_, message.c_str(), L"Trust Project For Codex", MB_ICONQUESTION | MB_YESNO);
    if (choice != IDYES) {
        trust_status_ = "denied";
        return false;
    }

    if (!writeProjectTrust(path)) {
        trust_status_ = "write_failed";
        return false;
    }

    trust_status_ = "trusted";
    pending_trust_project_.clear();
    return true;
}

bool AppWindow::isProjectTrusted(const std::filesystem::path& path) const {
    std::filesystem::path config_path;
    if (const char* user_profile = std::getenv("USERPROFILE")) {
        config_path = std::filesystem::path(user_profile) / ".codex" / "config.toml";
    } else if (const char* home = std::getenv("HOME")) {
        config_path = std::filesystem::path(home) / ".codex" / "config.toml";
    } else {
        return false;
    }

    std::ifstream in(config_path);
    if (!in) {
        return false;
    }
    std::string content((std::istreambuf_iterator<char>(in)), std::istreambuf_iterator<char>());

    std::wstring full = std::filesystem::absolute(path).wstring();
    std::replace(full.begin(), full.end(), L'/', L'\\');
    if (!startsWith(full, L"\\\\?\\")) {
        full = L"\\\\?\\" + full;
    }
    std::string header = "[projects.'" + toUtf8(full) + "']";
    size_t start = content.find(header);
    if (start == std::string::npos) {
        return false;
    }
    size_t next = content.find("\n[", start + header.size());
    std::string section = content.substr(start, next == std::string::npos ? std::string::npos : next - start);
    return section.find("trust_level = \"trusted\"") != std::string::npos;
}

bool AppWindow::writeProjectTrust(const std::filesystem::path& path) {
    std::filesystem::path config_path;
    if (const char* user_profile = std::getenv("USERPROFILE")) {
        config_path = std::filesystem::path(user_profile) / ".codex" / "config.toml";
    } else if (const char* home = std::getenv("HOME")) {
        config_path = std::filesystem::path(home) / ".codex" / "config.toml";
    } else {
        return false;
    }
    std::filesystem::create_directories(config_path.parent_path());

    std::vector<std::string> lines;
    {
        std::ifstream in(config_path);
        std::string line;
        while (std::getline(in, line)) {
            lines.push_back(line);
        }
    }

    std::wstring full = std::filesystem::absolute(path).wstring();
    std::replace(full.begin(), full.end(), L'/', L'\\');
    if (!startsWith(full, L"\\\\?\\")) {
        full = L"\\\\?\\" + full;
    }
    std::string header = "[projects.'" + toUtf8(full) + "']";

    bool found_section = false;
    bool wrote_trust = false;
    for (size_t i = 0; i < lines.size(); ++i) {
        if (trimCopy(lines[i]) == header) {
            found_section = true;
            for (size_t j = i + 1; j < lines.size(); ++j) {
                std::string trimmed = trimCopy(lines[j]);
                if (!trimmed.empty() && trimmed.front() == '[') {
                    lines.insert(lines.begin() + static_cast<std::ptrdiff_t>(j), "trust_level = \"trusted\"");
                    wrote_trust = true;
                    break;
                }
                if (startsWith(trimmed, "trust_level")) {
                    lines[j] = "trust_level = \"trusted\"";
                    wrote_trust = true;
                    break;
                }
            }
            if (!wrote_trust) {
                lines.push_back("trust_level = \"trusted\"");
                wrote_trust = true;
            }
            break;
        }
    }

    if (!found_section) {
        if (!lines.empty() && !lines.back().empty()) {
            lines.push_back("");
        }
        lines.push_back(header);
        lines.push_back("trust_level = \"trusted\"");
    }

    std::ofstream out(config_path, std::ios::binary | std::ios::trunc);
    if (!out) {
        return false;
    }
    for (const auto& line : lines) {
        out << line << "\n";
    }
    return true;
}

std::filesystem::path AppWindow::resolveRepoRoot() const {
    std::filesystem::path current = std::filesystem::current_path();
    for (std::filesystem::path probe = current; !probe.empty(); probe = probe.parent_path()) {
        if (std::filesystem::exists(probe / "src" / "mcp" / "codex_bridge_server.py")) {
            return probe;
        }
        if (probe == probe.root_path()) {
            break;
        }
    }
    return {};
}

std::wstring AppWindow::toWide(const std::string& s) {
    if (s.empty()) {
        return {};
    }
    int len = MultiByteToWideChar(CP_UTF8, 0, s.c_str(), -1, nullptr, 0);
    if (len <= 0) {
        return {};
    }
    std::wstring ws(static_cast<size_t>(len), L'\0');
    MultiByteToWideChar(CP_UTF8, 0, s.c_str(), -1, ws.data(), len);
    ws.resize(static_cast<size_t>(len - 1));
    return ws;
}

std::string AppWindow::toUtf8(const std::wstring& s) {
    if (s.empty()) {
        return {};
    }
    int len = WideCharToMultiByte(CP_UTF8, 0, s.c_str(), -1, nullptr, 0, nullptr, nullptr);
    if (len <= 0) {
        return {};
    }
    std::string out(static_cast<size_t>(len), '\0');
    WideCharToMultiByte(CP_UTF8, 0, s.c_str(), -1, out.data(), len, nullptr, nullptr);
    out.resize(static_cast<size_t>(len - 1));
    return out;
}

std::string AppWindow::jsonEscape(const std::string& s) {
    std::string out;
    out.reserve(s.size() + 8);
    for (char ch : s) {
        switch (ch) {
        case '"': out += "\\\""; break;
        case '\\': out += "\\\\"; break;
        case '\n': out += "\\n"; break;
        case '\r': out += "\\r"; break;
        case '\t': out += "\\t"; break;
        default: out.push_back(ch); break;
        }
    }
    return out;
}

std::string AppWindow::quoteCmdArg(const std::string& arg) {
    if (arg.empty()) {
        return "\"\"";
    }
    if (arg.find_first_of(" \t\"") == std::string::npos) {
        return arg;
    }
    std::string quoted = "\"";
    for (char ch : arg) {
        if (ch == '"') {
            quoted += "\\\"";
        } else {
            quoted.push_back(ch);
        }
    }
    quoted.push_back('"');
    return quoted;
}

LaunchPreset AppWindow::presetFromComboIndex(int idx) {
    switch (idx) {
    case 1:
        return LaunchPreset::ClaudeLegacy;
    case 2:
        return LaunchPreset::CustomLegacy;
    default:
        return LaunchPreset::Codex;
    }
}

int AppWindow::comboIndexForPreset(LaunchPreset preset) {
    switch (preset) {
    case LaunchPreset::ClaudeLegacy:
        return 1;
    case LaunchPreset::CustomLegacy:
        return 2;
    case LaunchPreset::Codex:
    default:
        return 0;
    }
}

LRESULT CALLBACK AppWindow::promptSubclass(HWND hwnd, UINT msg, WPARAM wp, LPARAM lp) {
    if (msg == WM_KEYDOWN && wp == VK_RETURN) {
        PostMessageW(GetParent(hwnd), WM_COMMAND, MAKEWPARAM(IDC_GO_BUTTON, BN_CLICKED), 0);
        return 0;
    }
    return CallWindowProcW(g_app->orig_prompt_proc_, hwnd, msg, wp, lp);
}

LRESULT CALLBACK AppWindow::chatSubclass(HWND hwnd, UINT msg, WPARAM wp, LPARAM lp) {
    if (msg == WM_KEYDOWN && wp == VK_RETURN) {
        PostMessageW(GetParent(hwnd), WM_COMMAND, MAKEWPARAM(IDC_CHAT_SEND, BN_CLICKED), 0);
        return 0;
    }
    return CallWindowProcW(g_app->orig_chat_proc_, hwnd, msg, wp, lp);
}
