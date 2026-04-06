
#ifndef UNICODE
#define UNICODE
#endif

#include <windows.h>
#include <commctrl.h>
#include <string>
#include <vector>
#include <thread>
#include <sstream>

#pragma comment(lib, "comctl32.lib")
#pragma comment(lib, "user32.lib")
#pragma comment(lib, "gdi32.lib")

// Control IDs
#define IDC_PROMPT_EDIT 101
#define IDC_SEND_BUTTON 102
#define IDC_OUTPUT_EDIT 103

HWND g_hPromptEdit = NULL;
HWND g_hOutputEdit = NULL;
HWND g_hSendButton = NULL;
HFONT g_hFont = NULL;

void AppendText(HWND hEdit, const std::wstring& text) {
    int len = GetWindowTextLengthW(hEdit);
    SendMessageW(hEdit, EM_SETSEL, len, len);
    SendMessageW(hEdit, EM_REPLACESEL, 0, (LPARAM)text.c_str());
    SendMessageW(hEdit, WM_VSCROLL, SB_BOTTOM, 0);
}

void RunGemini(std::wstring prompt) {
    // Disable send button while running
    EnableWindow(g_hSendButton, FALSE);
    
    AppendText(g_hOutputEdit, L"\r\n[User]: " + prompt + L"\r\n");
    AppendText(g_hOutputEdit, L"[Gemini]: Thinking...\r\n");

    // Convert wstring to string for the process
    std::string utf8_prompt;
    int size_needed = WideCharToMultiByte(CP_UTF8, 0, prompt.c_str(), (int)prompt.size(), NULL, 0, NULL, NULL);
    utf8_prompt.resize(size_needed);
    WideCharToMultiByte(CP_UTF8, 0, prompt.c_str(), (int)prompt.size(), &utf8_prompt[0], size_needed, NULL, NULL);

    std::string wrapped_input = 
        "Respond to the following message. "
        "Please start your answer with <<gui:BEGIN>> and end your answer with <<gui:END>>. "
        "Do not use those tokens anywhere else.\n\n" + utf8_prompt;

    SECURITY_ATTRIBUTES sa = { sizeof(sa), nullptr, TRUE };
    HANDLE hStdInRead, hStdInWrite;
    HANDLE hStdOutRead, hStdOutWrite;

    if (CreatePipe(&hStdInRead, &hStdInWrite, &sa, 0)) {
        SetHandleInformation(hStdInWrite, HANDLE_FLAG_INHERIT, 0);
        if (CreatePipe(&hStdOutRead, &hStdOutWrite, &sa, 0)) {
            SetHandleInformation(hStdOutRead, HANDLE_FLAG_INHERIT, 0);

            STARTUPINFOA si = { sizeof(si) };
            si.dwFlags = STARTF_USESTDHANDLES;
            si.hStdInput = hStdInRead;
            si.hStdOutput = hStdOutWrite;
            si.hStdError = hStdOutWrite;

            PROCESS_INFORMATION pi = { 0 };
            std::string command = "python ..\\src\\team_app\\gemini_headless.py";

            if (CreateProcessA(nullptr, const_cast<char*>(command.c_str()), nullptr, nullptr, TRUE, CREATE_NO_WINDOW, nullptr, nullptr, &si, &pi)) {
                DWORD written;
                WriteFile(hStdInWrite, wrapped_input.c_str(), (DWORD)wrapped_input.size(), &written, nullptr);
                CloseHandle(hStdInWrite);

                char buffer[4096];
                DWORD bytesRead;
                std::string full_output;
                while (ReadFile(hStdOutRead, buffer, sizeof(buffer) - 1, &bytesRead, nullptr) && bytesRead > 0) {
                    buffer[bytesRead] = '\0';
                    full_output += buffer;
                    
                    // Convert chunk to wide and show partially if needed, 
                    // but for a prototype we can just collect and show at the end or in chunks
                    int wsize = MultiByteToWideChar(CP_UTF8, 0, buffer, bytesRead, NULL, 0);
                    std::wstring wchunk(wsize, 0);
                    MultiByteToWideChar(CP_UTF8, 0, buffer, bytesRead, &wchunk[0], wsize);
                    AppendText(g_hOutputEdit, wchunk);
                }

                WaitForSingleObject(pi.hProcess, INFINITE);
                CloseHandle(pi.hProcess);
                CloseHandle(pi.hThread);
            } else {
                AppendText(g_hOutputEdit, L"\r\n[ERROR]: Failed to launch gemini_headless.py\r\n");
            }
            CloseHandle(hStdOutRead);
            CloseHandle(hStdOutWrite);
        }
        CloseHandle(hStdInRead);
    }

    EnableWindow(g_hSendButton, TRUE);
}

LRESULT CALLBACK WindowProc(HWND hwnd, UINT uMsg, WPARAM wParam, LPARAM lParam) {
    switch (uMsg) {
    case WM_CREATE: {
        g_hFont = CreateFontW(16, 0, 0, 0, FW_NORMAL, FALSE, FALSE, FALSE, DEFAULT_CHARSET, OUT_DEFAULT_PRECIS, CLIP_DEFAULT_PRECIS, DEFAULT_QUALITY, FIXED_PITCH | FF_MODERN, L"Consolas");
        
        g_hOutputEdit = CreateWindowExW(WS_EX_CLIENTEDGE, L"EDIT", L"--- Gemini GUI Prototype ---\r\nReady.\r\n", 
            WS_CHILD | WS_VISIBLE | WS_VSCROLL | ES_MULTILINE | ES_AUTOVSCROLL | ES_READONLY, 
            10, 10, 560, 300, hwnd, (HMENU)IDC_OUTPUT_EDIT, (HINSTANCE)GetWindowLongPtr(hwnd, GWLP_HINSTANCE), NULL);
        SendMessageW(g_hOutputEdit, WM_SETFONT, (WPARAM)g_hFont, TRUE);

        g_hPromptEdit = CreateWindowExW(WS_EX_CLIENTEDGE, L"EDIT", L"", 
            WS_CHILD | WS_VISIBLE | ES_MULTILINE | ES_AUTOVSCROLL, 
            10, 320, 460, 60, hwnd, (HMENU)IDC_PROMPT_EDIT, (HINSTANCE)GetWindowLongPtr(hwnd, GWLP_HINSTANCE), NULL);
        SendMessageW(g_hPromptEdit, WM_SETFONT, (WPARAM)g_hFont, TRUE);

        g_hSendButton = CreateWindowExW(0, L"BUTTON", L"Send", 
            WS_CHILD | WS_VISIBLE | BS_DEFPUSHBUTTON, 
            480, 320, 90, 60, hwnd, (HMENU)IDC_SEND_BUTTON, (HINSTANCE)GetWindowLongPtr(hwnd, GWLP_HINSTANCE), NULL);
        SendMessageW(g_hSendButton, WM_SETFONT, (WPARAM)g_hFont, TRUE);

        return 0;
    }
    case WM_COMMAND: {
        if (LOWORD(wParam) == IDC_SEND_BUTTON) {
            wchar_t buffer[1024];
            GetWindowTextW(g_hPromptEdit, buffer, 1024);
            std::wstring prompt(buffer);
            if (!prompt.empty()) {
                SetWindowTextW(g_hPromptEdit, L"");
                std::thread(RunGemini, prompt).detach();
            }
        }
        return 0;
    }
    case WM_SIZE: {
        int width = LOWORD(lParam);
        int height = HIWORD(lParam);
        MoveWindow(g_hOutputEdit, 10, 10, width - 20, height - 100, TRUE);
        MoveWindow(g_hPromptEdit, 10, height - 80, width - 120, 70, TRUE);
        MoveWindow(g_hSendButton, width - 100, height - 80, 90, 70, TRUE);
        return 0;
    }
    case WM_DESTROY:
        PostQuitMessage(0);
        return 0;
    }
    return DefWindowProc(hwnd, uMsg, wParam, lParam);
}

int WINAPI wWinMain(HINSTANCE hInstance, HINSTANCE hPrevInstance, PWSTR pCmdLine, int nCmdShow) {
    for (int i = 1; i < __argc; ++i) {
        if (std::wstring(__wargv[i]) == L"--version") {
            if (AttachConsole(ATTACH_PARENT_PROCESS)) {
                HANDLE hOut = GetStdHandle(STD_OUTPUT_HANDLE);
                if (hOut != INVALID_HANDLE_VALUE) {
                    DWORD written;
                    WriteFile(hOut, "1.0.0\n", 6, &written, NULL);
                }
            }
            return 0;
        }
    }

    const wchar_t CLASS_NAME[] = L"GeminiGuiClass";
    WNDCLASSW wc = { };
    wc.lpfnWndProc = WindowProc;
    wc.hInstance = hInstance;
    wc.lpszClassName = CLASS_NAME;
    wc.hbrBackground = (HBRUSH)(COLOR_WINDOW + 1);
    wc.hCursor = LoadCursor(NULL, IDC_ARROW);

    RegisterClassW(&wc);

    HWND hwnd = CreateWindowExW(0, CLASS_NAME, L"Gemini Desktop Prototype", WS_OVERLAPPEDWINDOW, 
        CW_USEDEFAULT, CW_USEDEFAULT, 600, 450, NULL, NULL, hInstance, NULL);

    if (hwnd == NULL) return 0;

    ShowWindow(hwnd, nCmdShow);

    MSG msg = { };
    while (GetMessage(&msg, NULL, 0, 0)) {
        TranslateMessage(&msg);
        DispatchMessage(&msg);
    }

    return 0;
}
