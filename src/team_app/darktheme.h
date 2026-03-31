#pragma once
// Dark mode initialization for Windows 10/11
// Uses undocumented uxtheme.dll APIs

#include <windows.h>

enum PreferredAppMode { Default, AllowDark, ForceDark, ForceLight, Max };

using fnSetPreferredAppMode = PreferredAppMode(WINAPI*)(PreferredAppMode);
using fnAllowDarkModeForWindow = bool(WINAPI*)(HWND, bool);
using fnFlushMenuThemes = void(WINAPI*)();

inline void InitDarkMode() {
    HMODULE hUxTheme = LoadLibraryExW(L"uxtheme.dll", nullptr, LOAD_LIBRARY_SEARCH_SYSTEM32);
    if (!hUxTheme) return;

    auto SetPreferredAppMode = reinterpret_cast<fnSetPreferredAppMode>(
        GetProcAddress(hUxTheme, MAKEINTRESOURCEA(135)));
    auto FlushMenuThemes = reinterpret_cast<fnFlushMenuThemes>(
        GetProcAddress(hUxTheme, MAKEINTRESOURCEA(136)));

    if (SetPreferredAppMode) SetPreferredAppMode(ForceDark);
    if (FlushMenuThemes) FlushMenuThemes();
}

inline void AllowDarkModeForWindow(HWND hwnd) {
    HMODULE hUxTheme = GetModuleHandleW(L"uxtheme.dll");
    if (!hUxTheme) return;

    auto AllowDark = reinterpret_cast<fnAllowDarkModeForWindow>(
        GetProcAddress(hUxTheme, MAKEINTRESOURCEA(133)));
    if (AllowDark) AllowDark(hwnd, true);
}
