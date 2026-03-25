#pragma once

// Dark theme support for Windows 10/11
// Uses undocumented uxtheme.dll APIs (same approach as DistanceMeasure/RangingAnalyzer)

#include <windows.h>

namespace wizard::gui {

// Color palette — matching the existing app aesthetic
namespace colors {
    constexpr COLORREF BG_BLACK      = RGB(0, 0, 0);
    constexpr COLORREF BG_DARK       = RGB(20, 20, 20);
    constexpr COLORREF BG_PANEL      = RGB(30, 30, 30);
    constexpr COLORREF BG_INPUT      = RGB(15, 15, 15);
    constexpr COLORREF BG_BUTTON     = RGB(50, 50, 50);

    constexpr COLORREF TEXT_DEFAULT   = RGB(200, 200, 200);
    constexpr COLORREF TEXT_BRIGHT    = RGB(255, 255, 255);
    constexpr COLORREF TEXT_CYAN      = RGB(0, 255, 255);
    constexpr COLORREF TEXT_MAGENTA   = RGB(255, 0, 255);
    constexpr COLORREF TEXT_YELLOW    = RGB(255, 255, 0);
    constexpr COLORREF TEXT_GREEN     = RGB(0, 255, 0);
    constexpr COLORREF TEXT_RED       = RGB(255, 80, 80);
    constexpr COLORREF TEXT_ORANGE    = RGB(255, 165, 0);
    constexpr COLORREF TEXT_BLUE      = RGB(100, 149, 237);  // Cornflower blue

    constexpr COLORREF USER_MSG      = RGB(0, 200, 255);     // Cyan-ish
    constexpr COLORREF WIZARD_MSG    = RGB(180, 130, 255);   // Purple-ish (wizard!)
    constexpr COLORREF TOOL_STATUS   = RGB(255, 200, 50);    // Amber
    constexpr COLORREF SECURITY_DENY = RGB(255, 60, 60);     // Red
    constexpr COLORREF SECURITY_OK   = RGB(60, 255, 60);     // Green

    constexpr COLORREF TAB_ACTIVE    = RGB(255, 255, 0);
    constexpr COLORREF TAB_INACTIVE  = RGB(100, 100, 100);
    constexpr COLORREF BORDER        = RGB(60, 60, 60);
}

// Font names
namespace fonts {
    constexpr const wchar_t* MONOSPACE = L"Consolas";
    constexpr const wchar_t* UI_FONT  = L"Segoe UI";
    constexpr int CHAT_SIZE           = 14;
    constexpr int LABEL_SIZE          = 12;
    constexpr int TITLE_SIZE          = 16;
    constexpr int INPUT_SIZE          = 14;
}

// Enable dark title bar on Windows 10+
inline void enableDarkTitleBar(HWND hwnd) {
    // DWMWA_USE_IMMERSIVE_DARK_MODE = 20
    BOOL dark = TRUE;
    using DwmSetWindowAttributeFn = HRESULT(WINAPI*)(HWND, DWORD, LPCVOID, DWORD);
    HMODULE dwmapi = LoadLibraryW(L"dwmapi.dll");
    if (dwmapi) {
        auto fn = reinterpret_cast<DwmSetWindowAttributeFn>(
            GetProcAddress(dwmapi, "DwmSetWindowAttribute"));
        if (fn) {
            fn(hwnd, 20, &dark, sizeof(dark));
        }
        FreeLibrary(dwmapi);
    }
}

// Enable dark mode for common controls
inline void enableDarkControls() {
    // SetPreferredAppMode = ordinal 135
    using SetPreferredAppModeFn = int(WINAPI*)(int);
    HMODULE uxtheme = LoadLibraryW(L"uxtheme.dll");
    if (uxtheme) {
        auto fn = reinterpret_cast<SetPreferredAppModeFn>(
            GetProcAddress(uxtheme, MAKEINTRESOURCEA(135)));
        if (fn) {
            fn(2);  // ForceDark
        }
        FreeLibrary(uxtheme);
    }
}

} // namespace wizard::gui
