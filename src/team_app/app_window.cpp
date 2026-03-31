#include "app_window.h"
#include "resources.h"
#include "darktheme.h"

#include <windowsx.h>
#include <uxtheme.h>
#include <shlwapi.h>
#include <richedit.h>
#include <textserv.h>
#include <cstdio>
#include <cstring>
#include <sstream>

#pragma comment(lib, "comctl32.lib")
#pragma comment(lib, "uxtheme.lib")
#pragma comment(lib, "shlwapi.lib")

static AppWindow* g_app = nullptr;
static const wchar_t* kClassName = L"WizardTeamApp";

// ── Entry ──────────────────────────────────────────────────────────

int AppWindow::run(HINSTANCE hInstance, int nCmdShow) {
    SetProcessDpiAwarenessContext(DPI_AWARENESS_CONTEXT_PER_MONITOR_AWARE_V2);
    InitDarkMode();
    LoadLibraryW(L"msftedit.dll");  // RichEdit 4.1

    INITCOMMONCONTROLSEX icc = { sizeof(icc), ICC_TAB_CLASSES | ICC_TREEVIEW_CLASSES | ICC_BAR_CLASSES };
    InitCommonControlsEx(&icc);

    WNDCLASSEXW wc = {};
    wc.cbSize        = sizeof(wc);
    wc.style         = CS_HREDRAW | CS_VREDRAW;
    wc.lpfnWndProc   = wndProc;
    wc.hInstance      = hInstance;
    wc.hCursor       = LoadCursor(nullptr, IDC_ARROW);
    wc.hbrBackground = nullptr;
    wc.lpszClassName = kClassName;
    wc.hIcon         = LoadIcon(nullptr, IDI_APPLICATION);
    RegisterClassExW(&wc);

    g_app = this;

    HWND hwnd = CreateWindowExW(
        0, kClassName, L"Wizard Erasmus \u2014 Team Orchestrator",
        WS_OVERLAPPEDWINDOW,
        CW_USEDEFAULT, CW_USEDEFAULT, kWindowWidth, kWindowHeight,
        nullptr, nullptr, hInstance, nullptr);

    ShowWindow(hwnd, nCmdShow);
    UpdateWindow(hwnd);

    MSG msg;
    while (GetMessage(&msg, nullptr, 0, 0)) {
        if (!IsDialogMessage(hwnd, &msg)) {
            TranslateMessage(&msg);
            DispatchMessage(&msg);
        }
    }
    return static_cast<int>(msg.wParam);
}

// ── WndProc ────────────────────────────────────────────────────────

LRESULT CALLBACK AppWindow::wndProc(HWND hwnd, UINT msg, WPARAM wp, LPARAM lp) {
    if (g_app) return g_app->handleMessage(hwnd, msg, wp, lp);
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
        break;
    case WM_NOTIFY:
        return onNotify(reinterpret_cast<NMHDR*>(lp));
    case WM_TIMER:
        onTimer(static_cast<UINT_PTR>(wp));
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
        RECT rc;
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

// ── Creation ───────────────────────────────────────────────────────

void AppWindow::onCreate(HWND hwnd) {
    hwnd_ = hwnd;
    AllowDarkModeForWindow(hwnd);

    // DPI-aware font sizes
    HDC hdc = GetDC(hwnd);
    int dpi = GetDeviceCaps(hdc, LOGPIXELSY);
    ReleaseDC(hwnd, hdc);
    int uiSize  = -MulDiv(11, dpi, 72);
    int monoSize = -MulDiv(10, dpi, 72);
    int boldSize = -MulDiv(11, dpi, 72);

    font_ui_ = CreateFontW(uiSize, 0, 0, 0, FW_NORMAL, 0, 0, 0,
        DEFAULT_CHARSET, 0, 0, CLEARTYPE_QUALITY, 0, L"Segoe UI");
    font_mono_ = CreateFontW(monoSize, 0, 0, 0, FW_NORMAL, 0, 0, 0,
        DEFAULT_CHARSET, 0, 0, CLEARTYPE_QUALITY, 0, L"Consolas");
    font_bold_ = CreateFontW(boldSize, 0, 0, 0, FW_BOLD, 0, 0, 0,
        DEFAULT_CHARSET, 0, 0, CLEARTYPE_QUALITY, 0, L"Segoe UI");

    // Brushes
    bg_brush_    = CreateSolidBrush(kBgColor);
    panel_brush_ = CreateSolidBrush(kPanelBg);
    edit_brush_  = CreateSolidBrush(kEditBg);

    HINSTANCE hInst = reinterpret_cast<HINSTANCE>(GetWindowLongPtr(hwnd, GWLP_HINSTANCE));
    createToolbar(hwnd, hInst);
    createTreeView(hwnd, hInst);
    createTabPanel(hwnd, hInst);
    createStatusBar(hwnd, hInst);

    initAutomation();

    // Timers
    SetTimer(hwnd, IDT_OUTPUT_POLL, 100, nullptr);
    SetTimer(hwnd, IDT_AUTOMATION, 100, nullptr);
    SetTimer(hwnd, IDT_TREE_REFRESH, 2000, nullptr);

    // Initial welcome
    addChatLine(L"Erasmus", L"Greetings! I am Wizard Erasmus. Describe your task above and click Go.", kErasmusColor);
    addChatLine(L"Fenrus", L"And I am Fenrus, the co-director. I'll challenge weak plans and patch gaps.", kFenrusColor);

    RECT rc;
    GetClientRect(hwnd, &rc);
    onSize(rc.right, rc.bottom);
}

void AppWindow::createToolbar(HWND parent, HINSTANCE hInst) {
    prompt_edit_ = CreateWindowExW(0, L"EDIT", L"",
        WS_CHILD | WS_VISIBLE | ES_AUTOHSCROLL | WS_TABSTOP,
        0, 0, 0, 0, parent, reinterpret_cast<HMENU>(IDC_PROMPT_EDIT), hInst, nullptr);
    SendMessage(prompt_edit_, WM_SETFONT, reinterpret_cast<WPARAM>(font_ui_), TRUE);
    SendMessage(prompt_edit_, EM_SETCUEBANNER, TRUE, reinterpret_cast<LPARAM>(L"Describe your task..."));

    go_button_ = CreateWindowExW(0, L"BUTTON", L"Go",
        WS_CHILD | WS_VISIBLE | BS_PUSHBUTTON | WS_TABSTOP,
        0, 0, 0, 0, parent, reinterpret_cast<HMENU>(IDC_GO_BUTTON), hInst, nullptr);
    SendMessage(go_button_, WM_SETFONT, reinterpret_cast<WPARAM>(font_bold_), TRUE);

    // Subclass prompt for Enter key
    orig_prompt_proc_ = reinterpret_cast<WNDPROC>(
        SetWindowLongPtr(prompt_edit_, GWLP_WNDPROC, reinterpret_cast<LONG_PTR>(promptSubclass)));
}

void AppWindow::createTreeView(HWND parent, HINSTANCE hInst) {
    tree_view_ = CreateWindowExW(0, WC_TREEVIEWW, L"",
        WS_CHILD | WS_VISIBLE | TVS_HASLINES | TVS_HASBUTTONS | TVS_LINESATROOT
        | TVS_SHOWSELALWAYS | WS_TABSTOP,
        0, 0, 0, 0, parent, reinterpret_cast<HMENU>(IDC_TEAM_TREE), hInst, nullptr);
    SendMessage(tree_view_, WM_SETFONT, reinterpret_cast<WPARAM>(font_ui_), TRUE);
    SetWindowTheme(tree_view_, L"", L"");  // Disable visual styles — use classic rendering with our colors
    TreeView_SetBkColor(tree_view_, kPanelBg);
    TreeView_SetTextColor(tree_view_, kTextColor);
    TreeView_SetLineColor(tree_view_, RGB(80, 80, 90));
}

void AppWindow::createTabPanel(HWND parent, HINSTANCE hInst) {
    tab_ctrl_ = CreateWindowExW(0, WC_TABCONTROLW, L"",
        WS_CHILD | WS_VISIBLE | WS_CLIPSIBLINGS,
        0, 0, 0, 0, parent, reinterpret_cast<HMENU>(IDC_TAB_CTRL), hInst, nullptr);
    SendMessage(tab_ctrl_, WM_SETFONT, reinterpret_cast<WPARAM>(font_ui_), TRUE);
    SetWindowTheme(tab_ctrl_, L"DarkMode_Explorer", nullptr);
    AllowDarkModeForWindow(tab_ctrl_);

    TCITEMW ti = {};
    ti.mask = TCIF_TEXT;
    ti.pszText = const_cast<wchar_t*>(L"Leaders Chat");
    TabCtrl_InsertItem(tab_ctrl_, 0, &ti);
    ti.pszText = const_cast<wchar_t*>(L"Worker Output");
    TabCtrl_InsertItem(tab_ctrl_, 1, &ti);
    ti.pszText = const_cast<wchar_t*>(L"Summary");
    TabCtrl_InsertItem(tab_ctrl_, 2, &ti);

    // Chat display — RichEdit for colored per-speaker text
    chat_display_ = CreateWindowExW(WS_EX_CLIENTEDGE, MSFTEDIT_CLASS, L"",
        WS_CHILD | WS_VISIBLE | ES_MULTILINE | ES_READONLY | ES_AUTOVSCROLL | WS_VSCROLL,
        0, 0, 0, 0, parent, reinterpret_cast<HMENU>(IDC_CHAT_DISPLAY), hInst, nullptr);
    SendMessage(chat_display_, WM_SETFONT, reinterpret_cast<WPARAM>(font_mono_), TRUE);
    SendMessage(chat_display_, EM_SETLIMITTEXT, 1024 * 1024, 0);
    // Dark background
    SendMessage(chat_display_, EM_SETBKGNDCOLOR, 0, static_cast<LPARAM>(kEditBg));

    // Chat input
    chat_input_ = CreateWindowExW(0, L"EDIT", L"",
        WS_CHILD | WS_VISIBLE | ES_AUTOHSCROLL | WS_TABSTOP,
        0, 0, 0, 0, parent, reinterpret_cast<HMENU>(IDC_CHAT_INPUT), hInst, nullptr);
    SendMessage(chat_input_, WM_SETFONT, reinterpret_cast<WPARAM>(font_ui_), TRUE);
    SendMessage(chat_input_, EM_SETCUEBANNER, TRUE, reinterpret_cast<LPARAM>(L"Reply to leaders..."));

    chat_send_ = CreateWindowExW(0, L"BUTTON", L"Send",
        WS_CHILD | WS_VISIBLE | BS_PUSHBUTTON | WS_TABSTOP,
        0, 0, 0, 0, parent, reinterpret_cast<HMENU>(IDC_CHAT_SEND), hInst, nullptr);
    SendMessage(chat_send_, WM_SETFONT, reinterpret_cast<WPARAM>(font_bold_), TRUE);

    // Worker output (read-only)
    worker_output_ = CreateWindowExW(0, L"EDIT", L"",
        WS_CHILD | ES_MULTILINE | ES_READONLY | ES_AUTOVSCROLL | WS_VSCROLL,
        0, 0, 0, 0, parent, reinterpret_cast<HMENU>(IDC_WORKER_OUTPUT), hInst, nullptr);
    SendMessage(worker_output_, WM_SETFONT, reinterpret_cast<WPARAM>(font_mono_), TRUE);

    // Summary (read-only)
    summary_text_ = CreateWindowExW(0, L"EDIT", L"",
        WS_CHILD | ES_MULTILINE | ES_READONLY | ES_AUTOVSCROLL | WS_VSCROLL,
        0, 0, 0, 0, parent, reinterpret_cast<HMENU>(IDC_SUMMARY_TEXT), hInst, nullptr);
    SendMessage(summary_text_, WM_SETFONT, reinterpret_cast<WPARAM>(font_mono_), TRUE);

    // Subclass chat input for Enter key
    orig_chat_proc_ = reinterpret_cast<WNDPROC>(
        SetWindowLongPtr(chat_input_, GWLP_WNDPROC, reinterpret_cast<LONG_PTR>(chatSubclass)));

    showTab(0);
}

void AppWindow::createStatusBar(HWND parent, HINSTANCE hInst) {
    status_bar_ = CreateWindowExW(0, STATUSCLASSNAMEW, L"Ready",
        WS_CHILD | WS_VISIBLE | SBARS_SIZEGRIP,
        0, 0, 0, 0, parent, reinterpret_cast<HMENU>(IDC_STATUS_BAR), hInst, nullptr);
    SendMessage(status_bar_, WM_SETFONT, reinterpret_cast<WPARAM>(font_ui_), TRUE);

    int parts[] = { 300, 500, -1 };
    SendMessage(status_bar_, SB_SETPARTS, 3, reinterpret_cast<LPARAM>(parts));
    SendMessage(status_bar_, SB_SETTEXTW, 0, reinterpret_cast<LPARAM>(L"No active team"));
    SendMessage(status_bar_, SB_SETTEXTW, 1, reinterpret_cast<LPARAM>(L"0 agents"));
    SendMessage(status_bar_, SB_SETTEXTW, 2, reinterpret_cast<LPARAM>(L"Automation: ready"));
}

// ── Layout ─────────────────────────────────────────────────────────

void AppWindow::onSize(int w, int h) {
    if (w == 0 || h == 0) return;

    int contentTop = kToolbarHeight;
    int contentH   = h - kToolbarHeight - kStatusHeight;
    int rightX     = kTreeWidth;
    int rightW     = w - kTreeWidth;
    int tabH       = 28;  // tab header height

    // Toolbar
    MoveWindow(prompt_edit_, 8, 6, w - 80, 28, TRUE);
    MoveWindow(go_button_, w - 66, 6, 58, 28, TRUE);

    // Tree
    MoveWindow(tree_view_, 0, contentTop, kTreeWidth, contentH, TRUE);

    // Tab control
    MoveWindow(tab_ctrl_, rightX, contentTop, rightW, contentH, TRUE);

    // Tab content area
    RECT tabRc;
    GetClientRect(tab_ctrl_, &tabRc);
    TabCtrl_AdjustRect(tab_ctrl_, FALSE, &tabRc);
    int cx = rightX + tabRc.left;
    int cy = contentTop + tabRc.top;
    int cw = tabRc.right - tabRc.left;
    int ch = tabRc.bottom - tabRc.top;

    int inputH = 30;
    int sendW  = 58;

    // Chat tab
    MoveWindow(chat_display_, cx, cy, cw, ch - inputH - 4, TRUE);
    MoveWindow(chat_input_, cx, cy + ch - inputH, cw - sendW - 4, inputH, TRUE);
    MoveWindow(chat_send_, cx + cw - sendW, cy + ch - inputH, sendW, inputH, TRUE);

    // Worker output
    MoveWindow(worker_output_, cx, cy, cw, ch, TRUE);

    // Summary
    MoveWindow(summary_text_, cx, cy, cw, ch, TRUE);

    // Status bar
    SendMessage(status_bar_, WM_SIZE, 0, 0);
}

// ── Commands ───────────────────────────────────────────────────────

void AppWindow::onCommand(WORD id, WORD code) {
    switch (id) {
    case IDC_GO_BUTTON:
        onGoClicked();
        break;
    case IDC_CHAT_SEND:
        if (code == BN_CLICKED) {
            wchar_t buf[4096] = {};
            GetWindowTextW(chat_input_, buf, 4096);
            if (buf[0]) {
                addChatLine(L"User", buf, kUserColor);
                SetWindowTextW(chat_input_, L"");

                // Build conversation context and spawn continuation
                std::string context;
                {
                    std::lock_guard lk(chat_mutex_);
                    for (auto& cl : chat_lines_) {
                        char sender8[256], text8[8192];
                        WideCharToMultiByte(CP_UTF8, 0, cl.sender.c_str(), -1, sender8, sizeof(sender8), nullptr, nullptr);
                        WideCharToMultiByte(CP_UTF8, 0, cl.text.c_str(), -1, text8, sizeof(text8), nullptr, nullptr);
                        context += "[";
                        context += sender8;
                        context += "] ";
                        context += text8;
                        context += "\n";
                    }
                }

                std::string prompt =
                    "You are Wizard Erasmus, a wise coding wizard and team leader. "
                    "Continue this conversation. The user just replied. "
                    "If they want you to proceed, do so. If they ask questions, answer them. "
                    "Keep responses concise (under 200 words).\n\n"
                    "Conversation so far:\n" + context + "\n"
                    "Respond as Erasmus:";

                agents_.spawn("erasmus-reply", "leader", L"Erasmus", "claude", prompt, ".");
                addChatLine(L"System", L"Erasmus is responding...", kDimText);
            }
        }
        break;
    }
}

LRESULT AppWindow::onNotify(NMHDR* nmhdr) {
    if (nmhdr->idFrom == IDC_TAB_CTRL && nmhdr->code == TCN_SELCHANGE) {
        showTab(TabCtrl_GetCurSel(tab_ctrl_));
    }
    if (nmhdr->idFrom == IDC_TEAM_TREE && nmhdr->code == TVN_SELCHANGEDW) {
        auto* sel = reinterpret_cast<NMTREEVIEWW*>(nmhdr);
        if (sel->itemNew.lParam) {
            // Get the agent ID from lParam (pointer to id string in tree_agents_)
            const char* agentId = reinterpret_cast<const char*>(sel->itemNew.lParam);
            selected_agent_id_ = agentId;

            // Show worker output tab and populate with agent's full output
            // Use prefix match: tree has "fenrus" but spawned agent is "fenrus-r1"
            auto* proc = agents_.get(selected_agent_id_);
            if (!proc) proc = agents_.getLatestByPrefix(selected_agent_id_);
            if (proc) {
                std::lock_guard lk(proc->outputMutex);
                // Show accumulated output — note drainOutput clears it, so we read directly
                SetWindowTextW(worker_output_, toWide(proc->outputBuffer).c_str());
            } else {
                SetWindowTextW(worker_output_, L"(Agent not yet started)");
            }
            showTab(1);
        }
    }
    // Custom draw for tree — force our colors in dark mode
    if (nmhdr->idFrom == IDC_TEAM_TREE && nmhdr->code == NM_CUSTOMDRAW) {
        auto* cd = reinterpret_cast<NMTVCUSTOMDRAW*>(nmhdr);
        switch (cd->nmcd.dwDrawStage) {
        case CDDS_PREPAINT:
            return CDRF_NOTIFYITEMDRAW;
        case CDDS_ITEMPREPAINT:
            cd->clrText = (cd->nmcd.uItemState & CDIS_SELECTED) ? RGB(255, 255, 255) : kTextColor;
            cd->clrTextBk = (cd->nmcd.uItemState & CDIS_SELECTED) ? RGB(50, 80, 130) : kPanelBg;
            return CDRF_NEWFONT;
        }
    }
    return 0;
}

void AppWindow::onTimer(UINT_PTR id) {
    switch (id) {
    case IDT_AUTOMATION:
        pollAutomation();
        break;
    case IDT_TREE_REFRESH: {
        // Update running agent count in status bar
        int running = 0;
        for (auto* p : agents_.getAll()) { if (!p->isDone()) ++running; }
        if (running > 0) {
            wchar_t buf[64];
            swprintf_s(buf, L"%d agents running", running);
            SendMessage(status_bar_, SB_SETTEXTW, 1, reinterpret_cast<LPARAM>(buf));
        }
        break;
    }
    case IDT_OVERSIGHT: {
        // Periodic director oversight during worker execution
        if (phase_ != Phase::Execution) break;

        // Collect current worker progress
        std::string progress;
        int active = 0;
        for (auto* p : agents_.getAll()) {
            if (p->id.find("worker") == 0) {
                std::lock_guard lk(p->outputMutex);
                std::string tag = p->isDone() ? (p->status == AgentStatus::Done ? "DONE" : "ERROR") : "WORKING";
                progress += "--- " + p->id + " [" + tag + "] ---\n";
                // Last 500 chars of output as progress snapshot
                if (p->outputBuffer.size() > 500) {
                    progress += "...\n" + p->outputBuffer.substr(p->outputBuffer.size() - 500) + "\n\n";
                } else {
                    progress += p->outputBuffer + "\n\n";
                }
                if (!p->isDone()) active++;
            }
        }

        if (active == 0) break;  // All done, onWorkersDone will handle it

        // Try to preprocess worker output via local LLM to save tokens
        std::string compactProgress = progress;
        {
            // Build JSON for preprocessor
            std::string ppInput = "{\"action\":\"preprocess\",\"workers\":[";
            bool first = true;
            for (auto* p : agents_.getAll()) {
                if (p->id.find("worker") == 0) {
                    if (!first) ppInput += ",";
                    first = false;
                    std::lock_guard lk(p->outputMutex);
                    std::string lastChunk = p->outputBuffer.size() > 500 ?
                        p->outputBuffer.substr(p->outputBuffer.size() - 500) : p->outputBuffer;
                    ppInput += "{\"id\":\"" + p->id + "\",\"output\":\"";
                    // Escape JSON
                    for (char c : lastChunk) {
                        if (c == '"') ppInput += "\\\"";
                        else if (c == '\\') ppInput += "\\\\";
                        else if (c == '\n') ppInput += "\\n";
                        else if (c == '\r') ppInput += "\\r";
                        else if (static_cast<unsigned char>(c) >= 0x20) ppInput += c;
                    }
                    ppInput += "\"}";
                }
            }
            ppInput += "]}";

            auto ppResult = agents_.runPythonScript("src/team_app/director_preprocessor.py", ppInput, 8000);
            if (ppResult.success) {
                // Extract "summary" field
                auto pos = ppResult.json_output.find("\"summary\"");
                if (pos != std::string::npos) {
                    pos = ppResult.json_output.find('"', ppResult.json_output.find(':', pos) + 1);
                    auto end = ppResult.json_output.find('"', pos + 1);
                    if (pos != std::string::npos && end != std::string::npos) {
                        compactProgress = ppResult.json_output.substr(pos + 1, end - pos - 1);
                        token_metrics_.preprocessed_calls++;
                        token_metrics_.local_llm_calls++;
                        token_metrics_.estimated_tokens_saved += (int)(progress.size() - compactProgress.size()) / 4;
                    }
                }
            } else {
                token_metrics_.fallback_count++;
            }
        }

        oversight_round_++;
        bool fenrusTurn = (oversight_round_ % 2 == 0);
        token_metrics_.total_claude_calls++;

        if (!fenrusTurn) {
            std::string oversightPrompt =
                "You are Wizard Erasmus monitoring your workers. Give a BRIEF status update (under 60 words).\n\n"
                "Task: " + current_task_utf8_ + "\n\n"
                "Worker status:\n" + compactProgress + "\n"
                "Comment on: Are workers on track? Any concerns? "
                "If a worker seems stuck or doing the wrong thing, say so clearly.";
            agents_.spawn("erasmus-oversight-" + std::to_string(oversight_round_), "leader", L"Erasmus", "claude", oversightPrompt, ".");
            addChatLine(L"System", L"Erasmus checking worker progress...", kDimText);
            erasmus_history_ += "Oversight " + std::to_string(oversight_round_) + ": " + compactProgress + "\n";
        } else {
            std::string lastOversight;
            for (auto* p : agents_.getAll()) {
                if (p->id.find("erasmus-oversight") == 0) {
                    std::lock_guard lk(p->outputMutex);
                    lastOversight = p->outputBuffer;
                }
            }
            std::string fenrusPrompt =
                "You are Fenrus, the sharp co-director. Erasmus is monitoring workers. "
                "Give your OWN brief assessment (under 60 words).\n\n"
                "Task: " + current_task_utf8_ + "\n\n"
                "Erasmus's take:\n" + lastOversight + "\n\n"
                "Worker status:\n" + compactProgress + "\n"
                "Do you agree with Erasmus? Spot anything he missed? "
                "Any worker that needs redirection? Be direct.";
            agents_.spawn("fenrus-oversight-" + std::to_string(oversight_round_), "leader", L"Fenrus", "claude", fenrusPrompt, ".");
            addChatLine(L"System", L"Fenrus reviewing worker progress...", kDimText);
            fenrus_history_ += "Oversight " + std::to_string(oversight_round_) + ": " + compactProgress + "\n";
        }
        break;
    }
    case IDT_OUTPUT_POLL:
        agents_.pollOutput([this](AgentProcess* proc, const std::string& output) {
            // Determine color based on role
            COLORREF color = kWorkerColor;
            std::wstring sender = L"Agent";
            if (proc->id.find("erasmus") == 0) { color = kErasmusColor; sender = L"Erasmus"; }
            else if (proc->id.find("fenrus") == 0) { color = kFenrusColor; sender = L"Fenrus"; }
            else { sender = proc->label; }

            // Split output into lines and add each as a chat line
            std::string line;
            for (char c : output) {
                if (c == '\n') {
                    if (!line.empty()) {
                        addChatLine(sender, toWide(line), color);
                    }
                    line.clear();
                } else if (c != '\r') {
                    line += c;
                }
            }
            if (!line.empty()) {
                addChatLine(sender, toWide(line), color);
            }

            // Also update worker output panel if this agent is selected (prefix match)
            if (proc->id == selected_agent_id_ ||
                (!selected_agent_id_.empty() && proc->id.compare(0, selected_agent_id_.size(), selected_agent_id_) == 0)) {
                std::wstring wout = toWide(output);
                int len = GetWindowTextLengthW(worker_output_);
                SendMessage(worker_output_, EM_SETSEL, len, len);
                SendMessage(worker_output_, EM_REPLACESEL, FALSE, reinterpret_cast<LPARAM>(wout.c_str()));
            }

            // ── Lifecycle state machine ──────────────────────────────
            if (proc->isDone() && !proc->completionHandled) {
                proc->completionHandled = true;
                bool ok = (proc->status == AgentStatus::Done);
                std::string statusStr = ok ? "done" : "error";

                // Update tree status for this agent
                updateAgentStatus(proc->id, statusStr);

                if (phase_ == Phase::Planning) {
                    // ── Planning: Erasmus/Fenrus review loop ──
                    if (ok && proc->id.find("erasmus") == 0 && !workers_launched_) {
                        std::string plan;
                        { std::lock_guard planLk(proc->outputMutex); plan = proc->outputBuffer; }

                        if (review_round_ < kMaxReviewRounds) {
                            review_round_++;
                            std::string reviewPrompt =
                                "You are Fenrus, a sharp co-director wizard. Review round " + std::to_string(review_round_) + " of " + std::to_string(kMaxReviewRounds) + ".\n\n"
                                "Task: " + current_task_utf8_ + "\n\n"
                                "Erasmus's current plan:\n" + plan + "\n\n"
                                "Give a brief (under 80 words) critique. "
                                "Point out 1-2 specific issues: missing edge cases, wrong approach, unclear assignments. "
                                "If the plan is solid, say 'Plan approved' and suggest minor improvements. "
                                "Be direct and specific.";
                            agents_.spawn("fenrus-r" + std::to_string(review_round_), "leader", L"Fenrus", "claude", reviewPrompt, ".");
                            addChatLine(L"System", L"Fenrus reviewing plan (round " + std::to_wstring(review_round_) + L"/" + std::to_wstring(kMaxReviewRounds) + L")...", kDimText);
                        } else {
                            spawnWorkers(plan);
                        }
                    } else if (ok && proc->id.find("fenrus") == 0 && !workers_launched_) {
                        std::string review;
                        { std::lock_guard lk(proc->outputMutex); review = proc->outputBuffer; }
                        std::string lastPlan;
                        for (auto* p : agents_.getAll()) {
                            if (p->id.find("erasmus") == 0) {
                                std::lock_guard lk(p->outputMutex);
                                lastPlan = p->outputBuffer;
                            }
                        }
                        if (review_round_ < kMaxReviewRounds) {
                            std::string adjustPrompt =
                                "You are Wizard Erasmus. Fenrus reviewed your plan (round " + std::to_string(review_round_) + ").\n\n"
                                "Your previous plan:\n" + lastPlan + "\n\n"
                                "Fenrus's feedback:\n" + review + "\n\n"
                                "Adjust your plan based on the feedback. Keep the same 3-worker structure. "
                                "Address Fenrus's specific concerns. Be concise (under 200 words). "
                                "Do NOT ask questions. End with 'Workers, begin your assigned tasks now!'";
                            agents_.spawn("erasmus-r" + std::to_string(review_round_), "leader", L"Erasmus", "claude", adjustPrompt, ".");
                            addChatLine(L"System", L"Erasmus adjusting plan based on Fenrus feedback...", kDimText);
                        } else {
                            spawnWorkers(lastPlan);
                        }
                    } else if (!ok) {
                        addChatLine(L"System", sender + L" failed during planning (error)", kDimText);
                    }
                } else if (phase_ == Phase::Execution) {
                    // ── Execution: track worker completion ──
                    if (proc->id.find("worker") == 0) {
                        if (ok) {
                            workers_done_++;
                            addChatLine(L"System", sender + L" finished successfully (" +
                                std::to_wstring(workers_done_) + L"/" + std::to_wstring(kWorkerCount) + L")", kDimText);
                            updateAgentStatus(proc->id, "done");
                        } else {
                            // Worker failed — try to retry with revised instructions
                            std::string errOutput;
                            { std::lock_guard lk(proc->outputMutex); errOutput = proc->outputBuffer; }

                            if (worker_retry_count_[proc->id] < kMaxRetriesPerWorker) {
                                worker_retry_count_[proc->id]++;
                                addChatLine(L"Erasmus", sender + L" failed. Retrying with revised instructions (" +
                                    std::to_wstring(worker_retry_count_[proc->id]) + L"/" + std::to_wstring(kMaxRetriesPerWorker) + L")...", kErasmusColor);
                                updateAgentStatus(proc->id, "retrying");

                                // Respawn with error context
                                std::string retryPrompt =
                                    "You are " + proc->id + " on a coding team. Your previous attempt FAILED.\n\n"
                                    "Error output from previous attempt:\n" + errOutput.substr(0, 1000) + "\n\n"
                                    "Original task: " + current_task_utf8_ + "\n\n"
                                    "Fix the issues and complete your subtask. Be careful about the error above.";

                                std::string workerCwd = target_project_path_.empty() ? "." : target_project_path_;
                                agents_.spawn(proc->id + "-retry", "worker", sender, "claude", retryPrompt, workerCwd);
                            } else {
                                workers_errored_++;
                                addChatLine(L"System", sender + L" FAILED after retries (" +
                                    std::to_wstring(workers_errored_) + L" error(s))", kDimText);
                                updateAgentStatus(proc->id, "error");
                            }
                        }
                        if (workers_done_ + workers_errored_ >= kWorkerCount) {
                            onWorkersDone();
                        }
                    }
                    // Handle retry completions
                    if (proc->id.find("-retry") != std::string::npos) {
                        std::string baseId = proc->id.substr(0, proc->id.find("-retry"));
                        if (ok) {
                            workers_done_++;
                            addChatLine(L"System", toWide(baseId) + L" retry succeeded (" +
                                std::to_wstring(workers_done_) + L"/" + std::to_wstring(kWorkerCount) + L")", kDimText);
                            updateAgentStatus(baseId, "done");
                        } else {
                            workers_errored_++;
                            addChatLine(L"System", toWide(baseId) + L" retry also FAILED", kDimText);
                            updateAgentStatus(baseId, "error");
                        }
                        if (workers_done_ + workers_errored_ >= kWorkerCount) {
                            onWorkersDone();
                        }
                    }
                } else if (phase_ == Phase::Synthesis) {
                    // ── Synthesis: Erasmus reviewed worker output ──
                    if (proc->id == "erasmus-synthesis") {
                        std::string synthesis;
                        { std::lock_guard lk(proc->outputMutex); synthesis = proc->outputBuffer; }
                        onSynthesisDone(synthesis);
                    }
                } else if (phase_ == Phase::Validation) {
                    // ── Validation: Fenrus validated final results ──
                    if (proc->id == "fenrus-validation") {
                        std::string validation;
                        { std::lock_guard lk(proc->outputMutex); validation = proc->outputBuffer; }
                        onValidationDone(validation);
                    }
                } else {
                    addChatLine(L"System", sender + L" finished", kDimText);
                }
            }
        });
        break;
    }
}

void AppWindow::onDestroy() {
    KillTimer(hwnd_, IDT_OUTPUT_POLL);
    KillTimer(hwnd_, IDT_AUTOMATION);
    KillTimer(hwnd_, IDT_TREE_REFRESH);
    KillTimer(hwnd_, IDT_OVERSIGHT);
    agents_.killAll();
    shutdownAutomation();

    if (font_ui_) DeleteObject(font_ui_);
    if (font_mono_) DeleteObject(font_mono_);
    if (font_bold_) DeleteObject(font_bold_);
    if (bg_brush_) DeleteObject(bg_brush_);
    if (panel_brush_) DeleteObject(panel_brush_);
    if (edit_brush_) DeleteObject(edit_brush_);
}

// ── Tabs ───────────────────────────────────────────────────────────

void AppWindow::showTab(int index) {
    current_tab_ = index;
    ShowWindow(chat_display_, index == 0 ? SW_SHOW : SW_HIDE);
    ShowWindow(chat_input_,   index == 0 ? SW_SHOW : SW_HIDE);
    ShowWindow(chat_send_,    index == 0 ? SW_SHOW : SW_HIDE);
    ShowWindow(worker_output_, index == 1 ? SW_SHOW : SW_HIDE);
    ShowWindow(summary_text_,  index == 2 ? SW_SHOW : SW_HIDE);
    TabCtrl_SetCurSel(tab_ctrl_, index);
}

// ── Worker spawning ────────────────────────────────────────────────

void AppWindow::spawnWorkers(const std::string& erasmusPlan) {
    workers_launched_ = true;
    phase_ = Phase::Execution;
    erasmus_plan_ = erasmusPlan;
    addChatLine(L"System", L"Erasmus finished planning. Launching workers...", kDimText);
    SendMessage(status_bar_, SB_SETTEXTW, 0, reinterpret_cast<LPARAM>(L"Execution phase"));

    // Extract subtask sections from Erasmus's plan for each worker
    // Look for "Worker 1:", "Worker 2:", "Worker 3:" or "### Worker 1" patterns
    auto extractSection = [&](const std::string& marker) -> std::string {
        auto pos = erasmusPlan.find(marker);
        if (pos == std::string::npos) return "";
        auto start = pos;
        auto next = erasmusPlan.find("\n###", start + marker.size());
        if (next == std::string::npos) next = erasmusPlan.find("\nWorker", start + marker.size());
        if (next == std::string::npos) next = erasmusPlan.find("\n---", start + marker.size());
        if (next == std::string::npos) next = erasmusPlan.size();
        return erasmusPlan.substr(start, next - start);
    };

    std::string w1task = extractSection("Worker 1");
    std::string w2task = extractSection("Worker 2");
    std::string w3task = extractSection("Worker 3");

    // If extraction failed, give generic subtasks
    if (w1task.empty()) w1task = "Implement the core functionality for: " + current_task_utf8_;
    if (w2task.empty()) w2task = "Write tests for: " + current_task_utf8_;
    if (w3task.empty()) w3task = "Review and integrate: " + current_task_utf8_;

    // Parse MODE tags from plan (director's preprocessing decision per worker)
    auto parseMode = [](const std::string& section) -> WorkerMode {
        // Look for "MODE: direct", "MODE: preprocessed", "MODE: tips"
        auto pos = section.find("MODE:");
        if (pos == std::string::npos) pos = section.find("mode:");
        if (pos == std::string::npos) return WorkerMode::Preprocessed; // default
        std::string modeStr = section.substr(pos + 5, 20);
        if (modeStr.find("direct") != std::string::npos) return WorkerMode::Direct;
        if (modeStr.find("tips") != std::string::npos) return WorkerMode::Tips;
        return WorkerMode::Preprocessed;
    };
    WorkerMode modes[3] = { parseMode(w1task), parseMode(w2task), parseMode(w3task) };
    std::string modeNames[3];
    for (int i = 0; i < 3; i++) {
        switch (modes[i]) {
            case WorkerMode::Direct: modeNames[i] = "direct"; break;
            case WorkerMode::Tips: modeNames[i] = "tips"; break;
            default: modeNames[i] = "preprocessed"; break;
        }
    }

    std::string projectCtx;
    if (!target_project_path_.empty()) {
        projectCtx = "\nYou MUST work in: " + target_project_path_ + "\n";
    }

    std::string workerCwd = target_project_path_.empty() ? "." : target_project_path_;
    std::string tasks[3] = { w1task, w2task, w3task };

    // Build team coordination context so workers know what others are doing
    std::string teamCtx =
        "=== TEAM COORDINATION ===\n"
        "Worker 1 assignment: " + w1task.substr(0, 200) + "\n"
        "Worker 2 assignment: " + w2task.substr(0, 200) + "\n"
        "Worker 3 assignment: " + w3task.substr(0, 200) + "\n"
        "=== END COORDINATION ===\n"
        "Do NOT duplicate another worker's work. If your task depends on another worker's output, "
        "write your code to work with the expected interfaces.\n\n";

    for (int i = 0; i < 3; i++) {
        std::string prompt = "You are Worker " + std::to_string(i + 1) +
            " on a coding team led by Wizard Erasmus.\n" + projectCtx +
            "\nYour task assignment:\n\n" + tasks[i] + "\n\n"
            "The overall project task is: " + current_task_utf8_ + "\n\n" + teamCtx;

        // Apply director-chosen preprocessing mode
        if (modes[i] == WorkerMode::Preprocessed && !target_project_path_.empty()) {
            // Full context injection: find relevant files for this subtask
            std::string findInput = "{\"action\":\"find_relevant\",\"task\":\"";
            for (char c : tasks[i].substr(0, 300)) {
                if (c == '"') findInput += "\\\"";
                else if (c == '\\') findInput += "\\\\";
                else if (c == '\n') findInput += " ";
                else if (static_cast<unsigned char>(c) >= 0x20) findInput += c;
            }
            findInput += "\",\"project_path\":\"";
            for (char c : target_project_path_) {
                if (c == '"') findInput += "\\\"";
                else if (c == '\\') findInput += "\\\\";
                else findInput += c;
            }
            findInput += "\",\"top_k\":8}";

            auto result = agents_.runPythonScript("src/team_app/project_scanner.py", findInput, 10000);
            if (result.success) {
                // Extract file list from JSON — simple extraction
                prompt += "=== RELEVANT PROJECT FILES ===\n" + result.json_output.substr(0, 600) + "\n===\n\n";
                token_metrics_.local_llm_calls++;
            }
            addChatLine(L"System", toWide("Worker " + std::to_string(i+1) + " [preprocessed mode]"), kDimText);

        } else if (modes[i] == WorkerMode::Tips) {
            // Tips mode: local LLM pre-analyzes, output appended as advisory
            std::string tipsInput = "{\"action\":\"summarize\",\"text\":\"";
            std::string taskSnippet = tasks[i].substr(0, 500);
            for (char c : taskSnippet) {
                if (c == '"') tipsInput += "\\\"";
                else if (c == '\\') tipsInput += "\\\\";
                else if (c == '\n') tipsInput += " ";
                else if (static_cast<unsigned char>(c) >= 0x20) tipsInput += c;
            }
            tipsInput += "\",\"max_words\":80}";

            auto result = agents_.runPythonScript("src/team_app/local_llm.py", tipsInput, 10000);
            if (result.success) {
                // Extract summary from JSON
                auto pos = result.json_output.find("\"summary\"");
                if (pos != std::string::npos) {
                    pos = result.json_output.find('"', result.json_output.find(':', pos) + 1);
                    auto end = result.json_output.find('"', pos + 1);
                    if (pos != std::string::npos && end != std::string::npos) {
                        std::string tips = result.json_output.substr(pos + 1, end - pos - 1);
                        prompt += "=== LOCAL AI ANALYSIS (advisory hints) ===\n" + tips +
                                  "\n=== END HINTS (use your own judgment) ===\n\n";
                        token_metrics_.local_llm_calls++;
                    }
                }
            }
            addChatLine(L"System", toWide("Worker " + std::to_string(i+1) + " [tips mode]"), kDimText);

        } else {
            // Direct mode: no preprocessing
            addChatLine(L"System", toWide("Worker " + std::to_string(i+1) + " [direct mode]"), kDimText);
        }

        prompt += "Execute your assigned subtask thoroughly. Read existing files first, then make changes. "
                  "Be concrete — write actual code, modify actual files. Don't just describe what to do. "
                  "When done, state: 'DONE: [brief summary of what you did]'";

        std::string workerId = "worker-" + std::to_string(i + 1);
        agents_.spawn(workerId, "worker", toWide("Worker " + std::to_string(i + 1)), "claude", prompt, workerCwd);
        token_metrics_.total_claude_calls++;
    }

    // Update tree labels
    for (auto& agent : tree_agents_) {
        if (agent.id == "worker-1") agent.status = "working";
        if (agent.id == "worker-2") agent.status = "working";
        if (agent.id == "worker-3") agent.status = "working";
    }
    refreshTree();

    addChatLine(L"Erasmus", L"Workers have been dispatched. I'll monitor their progress.", kErasmusColor);

    wchar_t statusBuf[64];
    int running = 0;
    for (auto* p : agents_.getAll()) { if (!p->isDone()) ++running; }
    swprintf_s(statusBuf, L"%d agents running", running);
    SendMessage(status_bar_, SB_SETTEXTW, 1, reinterpret_cast<LPARAM>(statusBuf));

    // Start periodic oversight timer (30s)
    SetTimer(hwnd_, IDT_OVERSIGHT, 30000, nullptr);
}

// ── Post-worker lifecycle ─────────────────────────────────────────

void AppWindow::onWorkersDone() {
    KillTimer(hwnd_, IDT_OVERSIGHT);
    phase_ = Phase::Synthesis;

    addChatLine(L"System", L"All workers finished. Erasmus is reviewing results...", kDimText);
    SendMessage(status_bar_, SB_SETTEXTW, 0, reinterpret_cast<LPARAM>(L"Synthesis phase"));

    // Collect all worker outputs
    std::string allOutputs;
    for (auto* p : agents_.getAll()) {
        if (p->id.find("worker") == 0) {
            std::lock_guard lk(p->outputMutex);
            std::string statusTag = (p->status == AgentStatus::Done) ? "COMPLETED" : "FAILED";
            allOutputs += "=== " + p->id + " [" + statusTag + "] ===\n";
            allOutputs += p->outputBuffer + "\n\n";
        }
    }

    std::string synthesisPrompt =
        "You are Wizard Erasmus. Your workers have finished their tasks.\n\n"
        "Original task: " + current_task_utf8_ + "\n\n"
        "Your plan was:\n" + erasmus_plan_.substr(0, 1500) + "\n\n"
        "Worker results (" + std::to_string(workers_done_) + " succeeded, " +
        std::to_string(workers_errored_) + " failed):\n" + allOutputs + "\n\n"
        "Review all worker outputs. For EACH worker:\n"
        "1. Did they follow the plan? What did they actually do?\n"
        "2. What files did they create/modify?\n"
        "3. Any issues, mistakes, or missed requirements?\n\n"
        "Then provide an overall assessment: is the task ACTUALLY complete? "
        "What's missing or needs fixing? Rate quality 1-10. Be specific (under 300 words).";

    std::string synthCwd = target_project_path_.empty() ? "." : target_project_path_;
    agents_.spawn("erasmus-synthesis", "leader", L"Erasmus", "claude", synthesisPrompt, synthCwd);
    updateAgentStatus("erasmus", "working");
}

void AppWindow::onSynthesisDone(const std::string& synthesis) {
    phase_ = Phase::Validation;

    addChatLine(L"System", L"Fenrus is validating the final results...", kDimText);
    SendMessage(status_bar_, SB_SETTEXTW, 0, reinterpret_cast<LPARAM>(L"Validation phase"));
    updateAgentStatus("erasmus", "done");
    updateAgentStatus("fenrus", "working");

    // Collect worker outputs for Fenrus too
    std::string allOutputs;
    for (auto* p : agents_.getAll()) {
        if (p->id.find("worker") == 0) {
            std::lock_guard lk(p->outputMutex);
            allOutputs += "=== " + p->id + " ===\n" + p->outputBuffer + "\n\n";
        }
    }

    std::string validationPrompt =
        "You are Fenrus, the sharp co-director. Erasmus's workers have completed their tasks.\n\n"
        "Original task: " + current_task_utf8_ + "\n\n"
        "Erasmus's assessment:\n" + synthesis + "\n\n"
        "Worker outputs:\n" + allOutputs + "\n\n"
        "Your job is QUALITY CONTROL. Check:\n"
        "1. Did workers actually do what was asked? (not just claim they did)\n"
        "2. Any bugs, missing edge cases, or sloppy work?\n"
        "3. Does the combined output satisfy the original task?\n"
        "4. What specific improvements would you demand before shipping?\n\n"
        "Be ruthlessly honest. Rate each worker 1-10. "
        "End with VERDICT: PASS, PASS WITH NOTES, or FAIL. "
        "Keep under 200 words.";

    std::string valCwd = target_project_path_.empty() ? "." : target_project_path_;
    agents_.spawn("fenrus-validation", "leader", L"Fenrus", "claude", validationPrompt, valCwd);
}

void AppWindow::onValidationDone(const std::string& validation) {
    phase_ = Phase::Complete;
    updateAgentStatus("fenrus", "done");

    addChatLine(L"System", L"Task complete! Summary available in the Summary tab.", kDimText);
    SendMessage(status_bar_, SB_SETTEXTW, 0, reinterpret_cast<LPARAM>(L"COMPLETE"));
    SendMessage(status_bar_, SB_SETTEXTW, 1, reinterpret_cast<LPARAM>(L"See Summary tab"));

    // Get Erasmus synthesis for summary
    std::string synthesis;
    auto* synthProc = agents_.get("erasmus-synthesis");
    if (synthProc) {
        std::lock_guard lk(synthProc->outputMutex);
        synthesis = synthProc->outputBuffer;
    }

    // Build summary report
    std::string summary;
    summary += "=== TASK ===\n" + current_task_utf8_ + "\n\n";
    summary += "=== WORKERS (" + std::to_string(workers_done_) + " ok, " +
               std::to_string(workers_errored_) + " errors) ===\n";
    for (auto* p : agents_.getAll()) {
        if (p->id.find("worker") == 0) {
            std::lock_guard lk(p->outputMutex);
            std::string tag = (p->status == AgentStatus::Done) ? "OK" : "ERROR";
            summary += "\n--- " + p->id + " [" + tag + "] ---\n";
            // Truncate very long output for summary
            if (p->outputBuffer.size() > 2000) {
                summary += p->outputBuffer.substr(0, 2000) + "\n...(truncated)\n";
            } else {
                summary += p->outputBuffer + "\n";
            }
        }
    }
    summary += "\n=== ERASMUS ASSESSMENT ===\n" + synthesis + "\n";
    summary += "\n=== FENRUS VALIDATION ===\n" + validation + "\n";

    // Token savings metrics
    summary += "\n=== TOKEN SAVINGS ===\n";
    summary += "Claude API calls: " + std::to_string(token_metrics_.total_claude_calls) + "\n";
    summary += "Local LLM preprocessed: " + std::to_string(token_metrics_.preprocessed_calls) + "\n";
    summary += "Estimated tokens saved: ~" + std::to_string(token_metrics_.estimated_tokens_saved) + "\n";
    summary += "Fallbacks (local unavailable): " + std::to_string(token_metrics_.fallback_count) + "\n";

    // Populate Summary tab
    SetWindowTextW(summary_text_, toWide(summary).c_str());

    // Auto-switch to Summary tab
    TabCtrl_SetCurSel(tab_ctrl_, 2);
    showTab(2);
}

void AppWindow::updateAgentStatus(const std::string& idPrefix, const std::string& newStatus) {
    for (auto& agent : tree_agents_) {
        if (agent.id.compare(0, idPrefix.size(), idPrefix) == 0 ||
            idPrefix.compare(0, agent.id.size(), agent.id) == 0) {
            agent.status = newStatus;
        }
        for (auto& child : agent.children) {
            if (child.id.compare(0, idPrefix.size(), idPrefix) == 0 ||
                idPrefix.compare(0, child.id.size(), child.id) == 0) {
                child.status = newStatus;
            }
        }
    }
    refreshTree();
}

// ── Chat ───────────────────────────────────────────────────────────

// Append colored text to RichEdit
static void richAppend(HWND hRich, const std::wstring& text, COLORREF color, bool bold = false) {
    // Move caret to end
    CHARRANGE cr = { -1, -1 };
    SendMessage(hRich, EM_EXSETSEL, 0, reinterpret_cast<LPARAM>(&cr));

    // Set character format
    CHARFORMAT2W cf = {};
    cf.cbSize = sizeof(cf);
    cf.dwMask = CFM_COLOR | CFM_BOLD;
    cf.crTextColor = color;
    if (bold) cf.dwEffects = CFE_BOLD;
    SendMessage(hRich, EM_SETCHARFORMAT, SCF_SELECTION, reinterpret_cast<LPARAM>(&cf));

    // Insert text
    SendMessage(hRich, EM_REPLACESEL, FALSE, reinterpret_cast<LPARAM>(text.c_str()));
}

void AppWindow::addChatLine(const std::wstring& sender, const std::wstring& text, COLORREF color) {
    std::lock_guard lk(chat_mutex_);
    chat_lines_.push_back({ sender, text, color });

    // Colored sender tag (bold)
    richAppend(chat_display_, L"[" + sender + L"] ", color, true);
    // Text in slightly dimmer version of the same color
    richAppend(chat_display_, text + L"\r\n", color, false);

    // Scroll to bottom
    SendMessage(chat_display_, WM_VSCROLL, SB_BOTTOM, 0);
}

// ── Go button ──────────────────────────────────────────────────────

void AppWindow::onGoClicked(const std::wstring& taskOverride) {
    std::wstring task;
    if (!taskOverride.empty()) {
        task = taskOverride;
    } else {
        wchar_t buf[4096] = {};
        GetWindowTextW(prompt_edit_, buf, 4096);
        if (!buf[0]) return;
        task = buf;
    }
    SetWindowTextW(prompt_edit_, L"");

    // Convert task to UTF-8 for CLI
    char taskUtf8[8192] = {};
    WideCharToMultiByte(CP_UTF8, 0, task.c_str(), -1, taskUtf8, sizeof(taskUtf8), nullptr, nullptr);

    addChatLine(L"System", L"Creating team for: " + task, kDimText);

    current_task_utf8_ = taskUtf8;

    // Extract project path from task (look for absolute path patterns)
    target_project_path_.clear();
    {
        std::string t(taskUtf8);
        // Match Windows path: C:\..., D:\... or Unix path: /home/...
        auto findPath = [](const std::string& s, const std::string& prefix) -> std::string {
            auto pos = s.find(prefix);
            if (pos == std::string::npos) return "";
            auto end = pos;
            while (end < s.size() && s[end] != ' ' && s[end] != '"' && s[end] != '\'' &&
                   s[end] != '\n' && s[end] != '\r' && s[end] != ',') end++;
            // Trim trailing punctuation
            while (end > pos && (s[end-1] == '.' || s[end-1] == '!' || s[end-1] == ';')) end--;
            return s.substr(pos, end - pos);
        };
        for (char drive = 'A'; drive <= 'Z'; ++drive) {
            std::string prefix = {drive, ':', '\\'};
            std::string path = findPath(t, prefix);
            if (!path.empty() && path.size() > 5) { target_project_path_ = path; break; }
            prefix = {drive, ':', '/'};
            path = findPath(t, prefix);
            if (!path.empty() && path.size() > 5) { target_project_path_ = path; break; }
        }
        if (target_project_path_.empty()) {
            std::string path = findPath(t, "/home/");
            if (!path.empty()) target_project_path_ = path;
        }
    }

    std::string projectNote;
    if (!target_project_path_.empty()) {
        projectNote = "\n\nProject path: " + target_project_path_ +
            "\nWorkers MUST work in this directory. All file operations are relative to it.";
        addChatLine(L"System", L"Target project: " + toWide(target_project_path_), kDimText);
    }

    // Populate tree
    tree_agents_.clear();
    TreeAgent erasmus { "erasmus", L"Erasmus (Leader)", "leader", "working", {} };
    TreeAgent fenrus  { "fenrus",  L"Fenrus (Co-director)", "leader", "waiting", {} };
    TreeAgent w1 { "worker-1", L"Worker 1", "worker", "waiting", {} };
    TreeAgent w2 { "worker-2", L"Worker 2", "worker", "waiting", {} };
    TreeAgent w3 { "worker-3", L"Worker 3", "worker", "waiting", {} };
    tree_agents_ = { erasmus, fenrus, w1, w2, w3 };
    refreshTree();

    // Scan project for semantic graph (background-friendly, ~3s)
    project_summary_.clear();
    if (!target_project_path_.empty()) {
        std::string scanInput = "{\"action\":\"scan\",\"project_path\":\"";
        for (char c : target_project_path_) {
            if (c == '\\') scanInput += "\\\\";
            else if (c == '"') scanInput += "\\\"";
            else scanInput += c;
        }
        scanInput += "\"}";
        auto scanResult = agents_.runPythonScript("src/team_app/project_scanner.py", scanInput, 20000);
        if (scanResult.success) {
            // Extract structure_summary from JSON
            auto pos = scanResult.json_output.find("\"structure_summary\"");
            if (pos != std::string::npos) {
                pos = scanResult.json_output.find('"', scanResult.json_output.find(':', pos) + 1);
                auto end = scanResult.json_output.find('"', pos + 1);
                if (pos != std::string::npos && end != std::string::npos) {
                    project_summary_ = scanResult.json_output.substr(pos + 1, end - pos - 1);
                    addChatLine(L"System", L"Indexed project: " + toWide(project_summary_), kDimText);
                    token_metrics_.local_llm_calls++;
                }
            }
        }
    }

    // Get project summary for Erasmus prompt
    std::string projectContext;
    if (!project_summary_.empty()) {
        projectContext = "\n\nProject structure: " + project_summary_;
    }

    // Spawn Erasmus — he plans and assigns, no questions asked
    agents_.setNotifyHwnd(hwnd_);
    std::string erasmusPrompt =
        "You are Wizard Erasmus, a wise coding wizard and team leader from Quest for Glory. "
        "You speak with authority but warmth.\n\n"
        "The user has given you this task:\n" + std::string(taskUtf8) + projectNote + projectContext + "\n\n"
        "Create a concrete plan and break it into exactly 3 subtasks for Worker 1, Worker 2, Worker 3. "
        "Each worker subtask must be SPECIFIC: list exact files to create/modify, exact changes to make. "
        "Workers work INDEPENDENTLY and IN PARALLEL, so assign non-overlapping work.\n\n"
        "For EACH worker, also choose a MODE (how much AI preprocessing they get):\n"
        "- MODE: direct — Worker gets the raw task only. Best for simple, clear subtasks.\n"
        "- MODE: preprocessed — Worker gets project context + relevant files injected. Best for tasks needing project understanding.\n"
        "- MODE: tips — A small local AI pre-analyzes the subtask and appends hints. Best for complex tasks where a quick analysis helps.\n"
        "Put the MODE tag on a line by itself under each Worker heading.\n\n"
        "Do NOT ask questions. Do NOT ask 'shall I proceed'. Do NOT wait for approval. "
        "Just make the plan, assign the subtasks, and end with: 'Workers, begin your assigned tasks now!' "
        "Format with markdown headers. Be concise (under 350 words).";

    std::string planCwd = target_project_path_.empty() ? "." : target_project_path_;
    agents_.spawn("erasmus", "leader", L"Erasmus", "claude", erasmusPrompt, planCwd);

    workers_launched_ = false;
    review_round_ = 0;
    workers_done_ = 0;
    workers_errored_ = 0;
    worker_retry_count_.clear();
    phase_ = Phase::Planning;

    addChatLine(L"System", L"Erasmus is creating the initial plan...", kDimText);

    SendMessage(status_bar_, SB_SETTEXTW, 0, reinterpret_cast<LPARAM>(L"Planning phase"));
    SendMessage(status_bar_, SB_SETTEXTW, 1, reinterpret_cast<LPARAM>(L"Erasmus planning"));
}

// ── Tree ───────────────────────────────────────────────────────────

void AppWindow::refreshTree() {
    TreeView_DeleteAllItems(tree_view_);
    for (auto& agent : tree_agents_) {
        TVINSERTSTRUCTW tvis = {};
        tvis.hParent = TVI_ROOT;
        tvis.hInsertAfter = TVI_LAST;
        tvis.item.mask = TVIF_TEXT | TVIF_PARAM;
        tvis.item.pszText = const_cast<wchar_t*>(agent.label.c_str());
        tvis.item.lParam = reinterpret_cast<LPARAM>(agent.id.c_str());
        HTREEITEM hParent = TreeView_InsertItem(tree_view_, &tvis);

        for (auto& child : agent.children) {
            TVINSERTSTRUCTW chvis = {};
            chvis.hParent = hParent;
            chvis.hInsertAfter = TVI_LAST;
            chvis.item.mask = TVIF_TEXT | TVIF_PARAM;
            chvis.item.pszText = const_cast<wchar_t*>(child.label.c_str());
            chvis.item.lParam = reinterpret_cast<LPARAM>(child.id.c_str());
            TreeView_InsertItem(tree_view_, &chvis);
        }

        TreeView_Expand(tree_view_, hParent, TVE_EXPAND);
    }
}

// ── Automation ─────────────────────────────────────────────────────

static std::string jsonEscape(const char* s) {
    std::string out;
    out.reserve(strlen(s) + 16);
    for (; *s; ++s) {
        unsigned char c = static_cast<unsigned char>(*s);
        switch (c) {
        case '"':  out += "\\\""; break;
        case '\\': out += "\\\\"; break;
        case '\n': out += "\\n";  break;
        case '\r': out += "\\r";  break;
        case '\t': out += "\\t";  break;
        default:
            if (c < 0x20) {
                char buf[8];
                snprintf(buf, sizeof(buf), "\\u%04x", c);
                out += buf;
            } else {
                out += static_cast<char>(c);
            }
        }
    }
    return out;
}

static void appendFile(const char* path, const std::string& line) {
    FILE* f = fopen(path, "a");
    if (!f) return;
    fputs(line.c_str(), f);
    fputc('\n', f);
    fclose(f);
}

static void logEvent(const std::string& json) {
    appendFile("_auto_events.jsonl", json);
}

void AppWindow::initAutomation() {
    // Truncate old files
    { FILE* f = fopen("_auto_events.jsonl", "w"); if (f) fclose(f); }
    { FILE* f = fopen("_auto_resp.jsonl", "w"); if (f) fclose(f); }

    char buf[256];
    snprintf(buf, sizeof(buf), "{\"ts\":%llu,\"type\":\"session_start\"}",
        static_cast<unsigned long long>(GetTickCount64()));
    logEvent(buf);
}

void AppWindow::pollAutomation() {
    // Always try to read — check seq number instead of mtime
    FILE* f = fopen("_auto_cmd.json", "rb");
    if (!f) return;
    fseek(f, 0, SEEK_END);
    long sz = ftell(f);
    fseek(f, 0, SEEK_SET);
    std::string data(sz, '\0');
    fread(data.data(), 1, sz, f);
    fclose(f);

    // Quick JSON parse — find "seq" and "cmd"
    auto findInt = [&](const char* key) -> int {
        auto pos = data.find(std::string("\"") + key + "\"");
        if (pos == std::string::npos) return -1;
        pos = data.find(':', pos);
        if (pos == std::string::npos) return -1;
        return atoi(data.c_str() + pos + 1);
    };
    auto findStr = [&](const char* key) -> std::string {
        auto pos = data.find(std::string("\"") + key + "\"");
        if (pos == std::string::npos) return "";
        pos = data.find('"', data.find(':', pos) + 1);
        if (pos == std::string::npos) return "";
        auto end = data.find('"', pos + 1);
        return data.substr(pos + 1, end - pos - 1);
    };

    int seq = findInt("seq");
    std::string cmd = findStr("cmd");
    if (seq <= auto_last_seq_ || cmd.empty()) return;
    auto_last_seq_ = seq;

    // Dispatch
    std::string resp;
    if (cmd == "snapshot") {
        resp = buildSnapshot();
    } else if (cmd == "create_team") {
        std::string task = findStr("task");
        onGoClicked(toWide(task));
        resp = "\"status\":\"ok\",\"agents\":" + std::to_string(tree_agents_.size());
    } else if (cmd == "get_chat") {
        std::lock_guard lk(chat_mutex_);
        std::ostringstream ss;
        ss << "\"status\":\"ok\",\"lines\":[";
        for (size_t i = 0; i < chat_lines_.size(); ++i) {
            if (i) ss << ",";
            // Convert wide strings to UTF-8 with dynamic buffers
            auto toUtf8 = [](const std::wstring& ws) -> std::string {
                if (ws.empty()) return "";
                int sz = WideCharToMultiByte(CP_UTF8, 0, ws.c_str(), -1, nullptr, 0, nullptr, nullptr);
                if (sz <= 0) return "";
                std::string s(sz - 1, '\0');
                WideCharToMultiByte(CP_UTF8, 0, ws.c_str(), -1, s.data(), sz, nullptr, nullptr);
                return s;
            };
            std::string sender8 = toUtf8(chat_lines_[i].sender);
            std::string text8 = toUtf8(chat_lines_[i].text);
            ss << "{\"sender\":\"" << jsonEscape(sender8.c_str())
               << "\",\"text\":\"" << jsonEscape(text8.c_str()) << "\"}";
        }
        ss << "]";
        resp = ss.str();
    } else {
        resp = "\"status\":\"error\",\"msg\":\"unknown cmd\"";
    }

    // Write response (open/close per write — no file locking)
    char header[128];
    snprintf(header, sizeof(header), "{\"seq\":%d,\"ts\":%llu,",
        seq, static_cast<unsigned long long>(GetTickCount64()));
    appendFile("_auto_resp.jsonl", std::string(header) + resp + "}");
}

std::string AppWindow::buildSnapshot() {
    std::ostringstream ss;
    ss << "\"status\":\"ok\",\"tab\":" << current_tab_
       << ",\"agents\":" << tree_agents_.size()
       << ",\"chat_lines\":" << chat_lines_.size();

    // Prompt text
    char prompt[4096] = {};
    GetWindowTextA(prompt_edit_, prompt, sizeof(prompt));
    ss << ",\"prompt\":\"" << prompt << "\"";

    return ss.str();
}

void AppWindow::shutdownAutomation() {
    char buf[256];
    snprintf(buf, sizeof(buf), "{\"ts\":%llu,\"type\":\"session_end\"}",
        static_cast<unsigned long long>(GetTickCount64()));
    logEvent(buf);
}

// ── Subclass procs (Enter → action) ───────────────────────────────

LRESULT CALLBACK AppWindow::promptSubclass(HWND hwnd, UINT msg, WPARAM wp, LPARAM lp) {
    if (msg == WM_KEYDOWN && wp == VK_RETURN) {
        PostMessage(GetParent(hwnd), WM_COMMAND, MAKEWPARAM(IDC_GO_BUTTON, BN_CLICKED), 0);
        return 0;
    }
    return CallWindowProcW(g_app->orig_prompt_proc_, hwnd, msg, wp, lp);
}

LRESULT CALLBACK AppWindow::chatSubclass(HWND hwnd, UINT msg, WPARAM wp, LPARAM lp) {
    if (msg == WM_KEYDOWN && wp == VK_RETURN) {
        PostMessage(GetParent(hwnd), WM_COMMAND, MAKEWPARAM(IDC_CHAT_SEND, BN_CLICKED), 0);
        return 0;
    }
    return CallWindowProcW(g_app->orig_chat_proc_, hwnd, msg, wp, lp);
}

// ── Helpers ────────────────────────────────────────────────────────

std::wstring AppWindow::toWide(const std::string& s) {
    if (s.empty()) return {};
    int len = MultiByteToWideChar(CP_UTF8, 0, s.c_str(), -1, nullptr, 0);
    std::wstring ws(len - 1, 0);
    MultiByteToWideChar(CP_UTF8, 0, s.c_str(), -1, ws.data(), len);
    return ws;
}
