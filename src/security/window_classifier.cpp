#include "security/window_classifier.h"

#include <algorithm>
#include <array>

namespace wizard::security {

namespace {

bool containsIgnoreCase(std::string_view haystack, std::string_view needle) {
    if (needle.size() > haystack.size()) return false;
    auto it = std::search(
        haystack.begin(), haystack.end(),
        needle.begin(), needle.end(),
        [](char a, char b) { return std::tolower(a) == std::tolower(b); }
    );
    return it != haystack.end();
}

constexpr std::array kIdePatterns = {
    "visual studio code", "code -", "- code", "vscode",
    "devenv", "visual studio", "android studio", "intellij",
    "pycharm", "webstorm", "clion", "rider", "goland",
    "xcode", "sublime text", "notepad++", "vim", "nvim", "emacs"
};

constexpr std::array kTerminalPatterns = {
    "windows terminal", "windowsterminal", "command prompt",
    "cmd.exe", "powershell", "pwsh", "mintty", "git bash",
    "terminal", "konsole", "iterm", "warp", "alacritty", "kitty"
};

constexpr std::array kBrowserPatterns = {
    "chrome", "firefox", "edge", "safari", "brave", "opera", "vivaldi"
};

} // anonymous namespace

WindowCategory WindowClassifier::classify(std::string_view window_title) const {
    for (auto pat : kIdePatterns) {
        if (containsIgnoreCase(window_title, pat)) {
            return WindowCategory::IDE;
        }
    }

    for (auto pat : kTerminalPatterns) {
        if (containsIgnoreCase(window_title, pat)) {
            return WindowCategory::Terminal;
        }
    }

    for (auto pat : kBrowserPatterns) {
        if (containsIgnoreCase(window_title, pat)) {
            return WindowCategory::Browser;
        }
    }

    return WindowCategory::Unknown;
}

std::string_view WindowClassifier::categoryName(WindowCategory cat) {
    switch (cat) {
        case WindowCategory::IDE: return "IDE";
        case WindowCategory::Terminal: return "Terminal";
        case WindowCategory::Browser: return "Browser";
        case WindowCategory::Blocked: return "Blocked";
        case WindowCategory::Unknown: return "Unknown";
    }
    return "Unknown";
}

} // namespace wizard::security
