#include "app_window.h"
#include "win_cmdline.h"

#include "darktheme.h"
#include "resources.h"

#include <shellapi.h>
#include <uxtheme.h>
#include <wininet.h>
#include <windowsx.h>
#include <richedit.h>

#include <algorithm>
#include <array>
#include <cctype>
#include <cwctype>
#include <cstdio>
#include <cstdlib>
#include <filesystem>
#include <fstream>
#include <future>
#include <iomanip>
#include <optional>
#include <random>
#include <set>
#include <sstream>
#include <string_view>
#include <thread>

#include <nlohmann/json.hpp>

#pragma comment(lib, "comctl32.lib")
#pragma comment(lib, "uxtheme.lib")
#pragma comment(lib, "shlwapi.lib")
#pragma comment(lib, "wininet.lib")

namespace {

using json = nlohmann::json;

#ifndef CB_SETMINVISIBLE
#define CB_SETMINVISIBLE 0x1701
#endif

// Replace invalid UTF-8 bytes with U+FFFD so nlohmann::json won't throw
// type_error.316 when serializing strings from ConPTY/Codex output.
std::string sanitizeUtf8(const std::string& s) {
    std::string out;
    out.reserve(s.size());
    size_t i = 0;
    while (i < s.size()) {
        unsigned char c = static_cast<unsigned char>(s[i]);
        if (c < 0x80) {
            out.push_back(static_cast<char>(c));
            ++i;
        } else if ((c & 0xE0) == 0xC0) {
            if (i + 1 < s.size() && (static_cast<unsigned char>(s[i + 1]) & 0xC0) == 0x80) {
                out.push_back(s[i]);
                out.push_back(s[i + 1]);
                i += 2;
            } else {
                out += "\xEF\xBF\xBD"; // U+FFFD
                ++i;
            }
        } else if ((c & 0xF0) == 0xE0) {
            if (i + 2 < s.size() &&
                (static_cast<unsigned char>(s[i + 1]) & 0xC0) == 0x80 &&
                (static_cast<unsigned char>(s[i + 2]) & 0xC0) == 0x80) {
                out.push_back(s[i]);
                out.push_back(s[i + 1]);
                out.push_back(s[i + 2]);
                i += 3;
            } else {
                out += "\xEF\xBF\xBD";
                ++i;
            }
        } else if ((c & 0xF8) == 0xF0) {
            if (i + 3 < s.size() &&
                (static_cast<unsigned char>(s[i + 1]) & 0xC0) == 0x80 &&
                (static_cast<unsigned char>(s[i + 2]) & 0xC0) == 0x80 &&
                (static_cast<unsigned char>(s[i + 3]) & 0xC0) == 0x80) {
                out.push_back(s[i]);
                out.push_back(s[i + 1]);
                out.push_back(s[i + 2]);
                out.push_back(s[i + 3]);
                i += 4;
            } else {
                out += "\xEF\xBF\xBD";
                ++i;
            }
        } else {
            out += "\xEF\xBF\xBD";
            ++i;
        }
    }
    return out;
}

AppWindow* g_app = nullptr;
constexpr wchar_t kClassName[] = L"WizardTeamApp";
constexpr size_t kMeaningfulSupervisorProgressBytes = 200;
constexpr char kEranaId[] = "Erana";
constexpr unsigned long long kSidebarArtFrameMs = 1400ULL;

enum class StateAuditRuleId {
    VisibleStatusMismatch,
    StaleCompletionReview,
    MissingReviewerTurn,
    DuplicateRestoreLineage,
};

struct StateAuditIssue {
    StateAuditRuleId id;
    std::string subject_id;
    std::string title;
    std::string detail;
};

std::string stateAuditRuleCode(StateAuditRuleId id) {
    switch (id) {
    case StateAuditRuleId::VisibleStatusMismatch:
        return "SA-STATUS-001";
    case StateAuditRuleId::StaleCompletionReview:
        return "SA-REVIEW-001";
    case StateAuditRuleId::MissingReviewerTurn:
        return "SA-REVIEW-002";
    case StateAuditRuleId::DuplicateRestoreLineage:
        return "SA-RESTORE-001";
    }
    return "SA-UNKNOWN";
}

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

std::string normalizeWhitespace(std::string value) {
    std::string normalized;
    normalized.reserve(value.size());
    bool in_space = false;
    for (unsigned char ch : value) {
        if (std::isspace(ch) != 0) {
            if (!in_space && !normalized.empty()) {
                normalized.push_back(' ');
            }
            in_space = true;
            continue;
        }
        normalized.push_back(static_cast<char>(ch));
        in_space = false;
    }
    return trimCopy(normalized);
}

std::wstring utf8ToWideLocal(const std::string& text) {
    if (text.empty()) {
        return {};
    }
    int len = MultiByteToWideChar(CP_UTF8, 0, text.c_str(), -1, nullptr, 0);
    if (len <= 0) {
        return {};
    }
    std::wstring buffer(static_cast<size_t>(len), L'\0');
    MultiByteToWideChar(CP_UTF8, 0, text.c_str(), -1, buffer.data(), len);
    buffer.resize(static_cast<size_t>(std::max(len - 1, 0)));
    return buffer;
}

std::wstring displayNameForAgentId(std::string_view agent_id) {
    if (agent_id == "erasmus") {
        return L"Erasmus";
    }
    if (agent_id == "fenrus") {
        return L"Fenrus";
    }
    if (agent_id == kEranaId) {
        return L"Erana";
    }
    if (agent_id.find("worker-") == 0) {
        size_t worker_num_pos = std::string_view("worker-").size();
        size_t subworker_pos = agent_id.find("-subworker-");
        if (subworker_pos == std::string_view::npos) {
            return L"Worker " + utf8ToWideLocal(std::string(agent_id.substr(worker_num_pos)));
        }
        std::wstring worker_num = utf8ToWideLocal(std::string(agent_id.substr(worker_num_pos, subworker_pos - worker_num_pos)));
        std::wstring subworker_num = utf8ToWideLocal(std::string(agent_id.substr(subworker_pos + std::string_view("-subworker-").size())));
        return L"Subworker " + worker_num + L"." + subworker_num;
    }
    return utf8ToWideLocal(std::string(agent_id));
}

std::string promptIdentityForAgent(std::string_view agent_id) {
    if (agent_id == "erasmus") {
        return "Erasmus";
    }
    if (agent_id == "fenrus") {
        return "Fenrus";
    }
    if (agent_id == kEranaId) {
        return "Erana";
    }
    return std::string(agent_id);
}

bool isEranaId(std::string_view id) {
    return id == kEranaId;
}

bool isProcessStillRunning(unsigned int pid) {
    if (pid == 0) {
        return false;
    }
    HANDLE process = OpenProcess(SYNCHRONIZE, FALSE, static_cast<DWORD>(pid));
    if (!process) {
        return false;
    }
    DWORD wait = WaitForSingleObject(process, 0);
    CloseHandle(process);
    return wait == WAIT_TIMEOUT;
}

std::string classifyPersistedShutdownState(std::string state, bool shutdown_snapshot, unsigned int session_pid) {
    state = toLowerCopy(trimCopy(std::move(state)));
    if (shutdown_snapshot || state == "clean") {
        return "clean";
    }
    if (state == "abrupt") {
        return "abrupt";
    }
    if (state.empty() || state == "running") {
        return isProcessStillRunning(session_pid) ? "running" : "abrupt";
    }
    return state;
}

std::wstring shutdownStateBadge(std::string_view shutdown_state) {
    if (shutdown_state == "clean") {
        return L"[clean exit] ";
    }
    if (shutdown_state == "abrupt") {
        return L"[abrupt exit] ";
    }
    if (shutdown_state == "running") {
        return L"[running] ";
    }
    return {};
}

std::string wideToUtf8Local(const std::wstring& text) {
    if (text.empty()) {
        return {};
    }
    int len = WideCharToMultiByte(CP_UTF8, 0, text.c_str(), -1, nullptr, 0, nullptr, nullptr);
    if (len <= 0) {
        return {};
    }
    std::string buffer(static_cast<size_t>(len), '\0');
    WideCharToMultiByte(CP_UTF8, 0, text.c_str(), -1, buffer.data(), len, nullptr, nullptr);
    buffer.resize(static_cast<size_t>(std::max(len - 1, 0)));
    return buffer;
}

std::filesystem::path defaultRunArtifactRoot() {
    if (const char* env = std::getenv("WIZARD_TEAM_APP_RUN_ARTIFACT_ROOT")) {
        std::string value = trimCopy(std::string(env));
        if (!value.empty()) {
            return std::filesystem::u8path(value);
        }
    }
    if (const char* env = std::getenv("LOCALAPPDATA")) {
        std::string value = trimCopy(std::string(env));
        if (!value.empty()) {
            return std::filesystem::u8path(value) / "wizard_team_app" / "runs";
        }
    }
    std::error_code ec;
    return std::filesystem::temp_directory_path(ec) / "wizard_team_app" / "runs";
}

std::filesystem::path sharedRecentSessionIndexPath() {
    return defaultRunArtifactRoot() / "recent_sessions.json";
}

std::vector<std::filesystem::path> recentSessionDiscoveryRoots() {
    std::vector<std::filesystem::path> roots;
    roots.push_back(defaultRunArtifactRoot());
    std::error_code ec;
    if (const char* automation_prefix = std::getenv("WIZARD_TEAM_APP_AUTOMATION_PREFIX")) {
        if (!trimCopy(std::string(automation_prefix)).empty()) {
            roots.push_back(std::filesystem::temp_directory_path(ec) / "wizard_team_app_tests");
        }
    }
    roots.push_back(std::filesystem::temp_directory_path(ec) / "wizard_team_app" / "runs");

    std::vector<std::filesystem::path> unique;
    std::set<std::wstring> seen;
    for (const auto& root : roots) {
        if (root.empty()) {
            continue;
        }
        auto key = root.native();
        if (seen.insert(key).second) {
            unique.push_back(root);
        }
    }
    return unique;
}

bool startsWith(std::string_view text, std::string_view prefix) {
    return text.size() >= prefix.size() && text.substr(0, prefix.size()) == prefix;
}

bool endsWith(std::string_view text, std::string_view suffix) {
    return text.size() >= suffix.size() &&
        text.substr(text.size() - suffix.size(), suffix.size()) == suffix;
}

bool startsWith(const std::wstring& text, const wchar_t* prefix) {
    size_t prefix_len = wcslen(prefix);
    return text.size() >= prefix_len && text.compare(0, prefix_len, prefix) == 0;
}

bool looksLikeRecoverableCodexExecArgvBug(std::string_view detail) {
    return detail.find("error: unexpected argument") != std::string_view::npos &&
        (detail.find("Usage: codex exec") != std::string_view::npos ||
         detail.find("Usage: claude exec") != std::string_view::npos);
}

struct FontSearchState {
    const wchar_t* target = L"";
    bool found = false;
};

int CALLBACK enumFontFamilyProc(const LOGFONTW* logfont, const TEXTMETRICW*, DWORD, LPARAM lparam) {
    auto* state = reinterpret_cast<FontSearchState*>(lparam);
    if (!state || !state->target) {
        return 0;
    }
    if (_wcsicmp(logfont->lfFaceName, state->target) == 0) {
        state->found = true;
        return 0;
    }
    return 1;
}

bool fontFaceAvailable(const wchar_t* face_name) {
    if (!face_name || !*face_name) {
        return false;
    }
    HDC hdc = GetDC(nullptr);
    if (!hdc) {
        return false;
    }

    LOGFONTW logfont{};
    logfont.lfCharSet = DEFAULT_CHARSET;
    lstrcpynW(logfont.lfFaceName, face_name, LF_FACESIZE);

    FontSearchState state{ face_name, false };
    EnumFontFamiliesExW(hdc, &logfont, enumFontFamilyProc, reinterpret_cast<LPARAM>(&state), 0);
    ReleaseDC(nullptr, hdc);
    return state.found;
}

std::wstring preferredMonospaceFace() {
    for (const wchar_t* candidate : { L"Cascadia Mono", L"Consolas", L"Lucida Console" }) {
        if (fontFaceAvailable(candidate)) {
            return candidate;
        }
    }
    return L"Consolas";
}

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
    const COLORREF fill = primary ? RGB(8, 16, 18) : RGB(14, 14, 18);
    const COLORREF border = primary ? RGB(0, 176, 190) : RGB(92, 82, 34);
    const COLORREF text_color = primary ? kAccent : kTextColor;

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

void enableDarkChrome(HWND hwnd, const wchar_t* theme = nullptr) {
    if (!hwnd) {
        return;
    }
    AllowDarkModeForWindow(hwnd);
    if (theme) {
        SetWindowTheme(hwnd, theme, nullptr);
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

void moveDropDownListCombo(HWND hwnd, int x, int y, int width, int closed_height) {
    if (!hwnd) {
        return;
    }
    RECT rc{};
    int total_height = closed_height;
    if (GetWindowRect(hwnd, &rc)) {
        total_height = std::max(total_height, static_cast<int>(rc.bottom - rc.top));
    }
    MoveWindow(hwnd, x, y, width, total_height, TRUE);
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
    COLORREF text = disabled ? kDimText : kTextColor;
    if (selected && !combo_field) {
        fill = RGB(42, 32, 0);
        text = RGB(255, 248, 170);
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
    COLORREF fill = RGB(34, 31, 18);
    COLORREF border = RGB(176, 162, 66);
    COLORREF text = kAccent;
    if (disabled) {
        fill = RGB(24, 24, 24);
        border = kBorderColor;
        text = kDimText;
    } else if (pressed) {
        fill = RGB(48, 43, 20);
        border = RGB(214, 200, 92);
        text = RGB(255, 255, 170);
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
    COLORREF fill = selected ? RGB(34, 30, 16) : RGB(8, 8, 12);
    COLORREF border = selected ? RGB(184, 170, 82) : RGB(54, 54, 62);
    COLORREF text = selected ? kAccent : RGB(170, 170, 136);
    if ((dis->itemState & ODS_DISABLED) != 0) {
        text = RGB(100, 100, 100);
    }

    RECT rc = dis->rcItem;
    drawFrame(dis->hDC, rc, fill, border);
    if (selected) {
        RECT glow = rc;
        glow.bottom = glow.top + 3;
        HBRUSH glow_br = CreateSolidBrush(kAccent);
        FillRect(dis->hDC, &glow, glow_br);
        DeleteObject(glow_br);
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
    DrawTextW(dis->hDC, caption, -1, &rc, DT_CENTER | DT_VCENTER | DT_SINGLELINE | DT_END_ELLIPSIS);
    if (old_font) {
        SelectObject(dis->hDC, old_font);
    }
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

void appendFile(const std::filesystem::path& path, const std::string& line) {
    FILE* f = _wfopen(path.c_str(), L"a");
    if (!f) {
        return;
    }
    fputs(line.c_str(), f);
    fputc('\n', f);
    fclose(f);
}

std::string sanitizeFilePart(std::string value) {
    for (char& ch : value) {
        unsigned char byte = static_cast<unsigned char>(ch);
        if (std::isalnum(byte) == 0 && ch != '-' && ch != '_') {
            ch = '_';
        }
    }
    return trimCopy(value);
}

std::string timestampForFilename() {
    SYSTEMTIME st{};
    GetLocalTime(&st);
    char buf[64] = {};
    std::snprintf(buf, sizeof(buf), "%04u%02u%02u_%02u%02u%02u_%03u",
        static_cast<unsigned>(st.wYear),
        static_cast<unsigned>(st.wMonth),
        static_cast<unsigned>(st.wDay),
        static_cast<unsigned>(st.wHour),
        static_cast<unsigned>(st.wMinute),
        static_cast<unsigned>(st.wSecond),
        static_cast<unsigned>(st.wMilliseconds));
    return buf;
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

void clearRich(HWND rich) {
    if (!rich) {
        return;
    }
    SendMessageW(rich, WM_SETREDRAW, FALSE, 0);
    SetWindowTextW(rich, L"");
}

void finishRich(HWND rich) {
    if (!rich) {
        return;
    }
    SendMessageW(rich, WM_SETREDRAW, TRUE, 0);
    InvalidateRect(rich, nullptr, TRUE);
}

bool startsWithWide(std::wstring_view value, std::wstring_view prefix) {
    return value.substr(0, prefix.size()) == prefix;
}

std::wstring toUpperCopy(std::wstring_view value) {
    std::wstring out(value);
    std::transform(out.begin(), out.end(), out.begin(), [](wchar_t ch) {
        return static_cast<wchar_t>(std::towupper(ch));
    });
    return out;
}

std::wstring normalizeRichLine(std::wstring line) {
    std::replace(line.begin(), line.end(), L'\t', L' ');
    return line;
}

bool isLowSignalReadableLine(std::wstring_view line) {
    return startsWithWide(line, L"[Team App] queued") ||
        startsWithWide(line, L"[Team App] turn started") ||
        startsWithWide(line, L"[Team App] turn completed") ||
        startsWithWide(line, L"[Team App] thread:") ||
        startsWithWide(line, L"[Team App] prompt:");
}

enum class StructuredLineKind {
    Plain,
    Heading,
    Subheading,
    Bullet,
    Directive,
    Verdict,
    Command,
    Tool,
    Error,
    Dim,
};

StructuredLineKind classifyStructuredLine(std::wstring_view line) {
    if (line.empty()) {
        return StructuredLineKind::Plain;
    }
    if (startsWithWide(line, L"###") || startsWithWide(line, L"**")) {
        return StructuredLineKind::Subheading;
    }
    if (startsWithWide(line, L"##") || startsWithWide(line, L"===") || startsWithWide(line, L"---")) {
        return StructuredLineKind::Heading;
    }
    if (startsWithWide(line, L"- ") || startsWithWide(line, L"* ")) {
        return StructuredLineKind::Bullet;
    }
    if (startsWithWide(line, L"[Team App] command:")) {
        return StructuredLineKind::Command;
    }
    if (startsWithWide(line, L"[Codex]")) {
        return StructuredLineKind::Tool;
    }
    if (startsWithWide(line, L"[Team App] cwd:") || startsWithWide(line, L"[Team App]")) {
        return StructuredLineKind::Dim;
    }
    if (line.find(L"DECISION:") != std::wstring::npos || line.find(L"VERDICT:") != std::wstring::npos) {
        return StructuredLineKind::Verdict;
    }
    if (line.find(L": CONTINUE") != std::wstring::npos ||
        line.find(L"REDIRECT |") != std::wstring::npos ||
        line.find(L"STOP |") != std::wstring::npos ||
        line.find(L"LEADER_NOTE |") != std::wstring::npos) {
        return StructuredLineKind::Directive;
    }

    std::wstring lower = toUpperCopy(line);
    if (lower.find(L"ERROR") != std::wstring::npos ||
        lower.find(L"FAILED") != std::wstring::npos ||
        lower.find(L"BLOCKED") != std::wstring::npos ||
        lower.find(L"TIMEOUT") != std::wstring::npos) {
        return StructuredLineKind::Error;
    }
    return StructuredLineKind::Plain;
}

void appendStructuredRichText(HWND rich,
                              const std::wstring& text,
                              COLORREF base_color,
                              bool collapse_low_signal = false,
                              bool show_low_signal = true) {
    std::wistringstream in(text);
    std::wstring line;
    int hidden_lines = 0;
    auto flush_hidden = [&]() {
        if (hidden_lines <= 0) {
            return;
        }
        std::wostringstream msg;
        msg << L"... " << hidden_lines << L" low-signal session line";
        if (hidden_lines != 1) {
            msg << L"s";
        }
        msg << L" hidden. Enable Show Trace to reveal them.\r\n";
        richAppend(rich, msg.str(), kDimText, false);
        hidden_lines = 0;
    };

    while (std::getline(in, line)) {
        line = normalizeRichLine(trimCopy(line));
        if (collapse_low_signal && !show_low_signal && isLowSignalReadableLine(line)) {
            ++hidden_lines;
            continue;
        }
        flush_hidden();
        if (line.empty()) {
            richAppend(rich, L"\r\n", base_color, false);
            continue;
        }

        StructuredLineKind kind = classifyStructuredLine(line);
        COLORREF color = base_color;
        bool bold = false;
        switch (kind) {
        case StructuredLineKind::Heading:
            color = kAccent;
            bold = true;
            break;
        case StructuredLineKind::Subheading:
            color = RGB(255, 110, 220);
            bold = true;
            break;
        case StructuredLineKind::Bullet:
            color = RGB(150, 255, 225);
            break;
        case StructuredLineKind::Directive:
            color = RGB(255, 213, 72);
            bold = true;
            break;
        case StructuredLineKind::Verdict:
            color = RGB(255, 244, 120);
            bold = true;
            break;
        case StructuredLineKind::Command:
            color = RGB(255, 168, 72);
            bold = true;
            break;
        case StructuredLineKind::Tool:
            color = RGB(124, 201, 255);
            break;
        case StructuredLineKind::Error:
            color = kErrorColor;
            bold = true;
            break;
        case StructuredLineKind::Dim:
            color = kDimText;
            break;
        case StructuredLineKind::Plain:
            break;
        }
        richAppend(rich, line + L"\r\n", color, bold);
    }

    flush_hidden();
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
    if (startsWith(id, "Erana")) return kEranaId;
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

TreeAgent* findTreeAgentMutable(std::vector<TreeAgent>& agents, const std::string& id) {
    for (auto& agent : agents) {
        if (agent.id == id) {
            return &agent;
        }
        if (TreeAgent* child = findTreeAgentMutable(agent.children, id)) {
            return child;
        }
    }
    return nullptr;
}

void flattenTreeAgents(const std::vector<TreeAgent>& agents, std::vector<const TreeAgent*>& flat) {
    for (const auto& agent : agents) {
        flat.push_back(&agent);
        flattenTreeAgents(agent.children, flat);
    }
}

size_t countTreeAgents(const std::vector<TreeAgent>& agents) {
    size_t count = 0;
    for (const auto& agent : agents) {
        ++count;
        count += countTreeAgents(agent.children);
    }
    return count;
}

bool isPrimaryWorkerId(std::string_view id) {
    return id == "worker-1" || id == "worker-2" || id == "worker-3";
}

bool isSubworkerId(std::string_view id) {
    return id.find("-subworker-") != std::string_view::npos;
}

std::string parentWorkerIdForSubworker(std::string_view id) {
    size_t pos = id.find("-subworker-");
    if (pos == std::string_view::npos) {
        return {};
    }
    return std::string(id.substr(0, pos));
}

std::string subworkerIdFor(const std::string& worker_id, int sub_index) {
    return worker_id + "-subworker-" + std::to_string(sub_index);
}

std::string primaryWorkerIdFromTag(const std::string& tag) {
    for (const auto& worker_id : { std::string("worker-1"), std::string("worker-2"), std::string("worker-3") }) {
        if (tag.find(worker_id) != std::string::npos) {
            return worker_id;
        }
    }
    return {};
}

std::wstring subworkerLabelFor(const std::string& worker_id, int sub_index) {
    std::wstring base = L"Subworker ";
    if (worker_id == "worker-1") {
        return base + L"1." + std::to_wstring(sub_index);
    }
    if (worker_id == "worker-2") {
        return base + L"2." + std::to_wstring(sub_index);
    }
    if (worker_id == "worker-3") {
        return base + L"3." + std::to_wstring(sub_index);
    }
    return base + std::wstring(worker_id.begin(), worker_id.end()) + L"." + std::to_wstring(sub_index);
}

std::string extractIndexedSection(const std::string& plan, const std::string& noun, int index, int max_index) {
    std::string lower = toLowerCopy(plan);
    std::vector<std::string> patterns = {
        noun + " " + std::to_string(index),
        noun + " #" + std::to_string(index),
        noun + "-" + std::to_string(index),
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
    for (int next = index + 1; next <= max_index; ++next) {
        for (const auto& pattern : {
            std::string(noun + " " + std::to_string(next)),
            std::string(noun + " #" + std::to_string(next)),
            std::string(noun + "-" + std::to_string(next))
        }) {
            size_t pos = lower.find(pattern, begin + 1);
            if (pos != std::string::npos) {
                end = std::min(end, pos);
            }
        }
    }
    return trimCopy(plan.substr(begin, end - begin));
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
    auto normalizePath = [](std::string raw) -> std::string {
        raw = trimCopy(raw);
        if (raw.empty()) {
            return {};
        }

        std::error_code ec;
        std::filesystem::path path = std::filesystem::path(raw).lexically_normal();
        if (std::filesystem::exists(path, ec)) {
            if (std::filesystem::is_regular_file(path, ec)) {
                path = path.parent_path();
            }
        } else if (path.has_extension()) {
            std::filesystem::path parent = path.parent_path();
            if (!parent.empty()) {
                path = parent;
            }
        }
        return path.string();
    };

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
        return normalizePath(text.substr(pos, end - pos));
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

std::filesystem::path resolvePlanFileProjectRoot(std::filesystem::path start) {
    if (start.empty()) {
        return {};
    }

    std::error_code ec;
    if (!std::filesystem::exists(start, ec)) {
        return {};
    }
    if (std::filesystem::is_regular_file(start, ec)) {
        start = start.parent_path();
    }
    start = std::filesystem::absolute(start, ec).lexically_normal();
    if (start.empty()) {
        return {};
    }

    for (std::filesystem::path probe = start; !probe.empty(); probe = probe.parent_path()) {
        if (std::filesystem::exists(probe / ".git", ec)) {
            return probe;
        }
        if (probe == probe.root_path()) {
            break;
        }
    }
    return start;
}

std::string extractWorkerSection(const std::string& plan, int worker_index) {
    return extractIndexedSection(plan, "worker", worker_index, 3);
}

std::string extractSubworkerSection(const std::string& plan, int subworker_index) {
    return extractIndexedSection(plan, "subworker", subworker_index, 3);
}

constexpr unsigned long long kWorkerSoftRuntimeMs = 180000;
constexpr unsigned long long kWorkerIdleRuntimeMs = 60000;
constexpr unsigned long long kAutoResumeRetryBaseMs = 5000;
constexpr unsigned long long kAutoResumeRetryMaxMs = 30000;
constexpr int kProjectScanTimeoutMs = 15000;
constexpr int kMaxAutomaticProjectScanRetries = 1;
constexpr int kNetworkFailureConfirmationCount = 2;
constexpr unsigned long long kStalledRunRecoveryIdleMs = 120000;
constexpr unsigned long long kStalledRunRecoveryRuntimeMs = 480000;
constexpr unsigned long long kServerWaitRecoveryMs = 1800000;
constexpr unsigned long long kLeaderServerWaitRecoveryMs = 600000;
constexpr unsigned long long kStalledRunRecoveryCooldownMs = 30000;
constexpr int kMaxStallRecoveriesWithoutProgress = 1;
constexpr unsigned long long kStateAuditIdleMs = 60000;
constexpr unsigned long long kStateAuditRuntimeMs = 180000;
constexpr unsigned long long kStateAuditServerWaitMs = 180000;
constexpr unsigned long long kStateAuditRecoveryCooldownMs = 30000;
constexpr unsigned long long kNetworkFullProbeIntervalMs = 60000;
constexpr unsigned long long kRestoreStatePersistIntervalMs = 30000;
constexpr wchar_t kRestoreStateFileName[] = L"session_restore.json";
constexpr size_t kMaxRecentRestoreSessions = 5;

std::string markdownFence(std::string text) {
    text = trimCopy(text);
    if (text.empty()) {
        return {};
    }

    std::ostringstream out;
    out << "~~~~text\n" << text;
    if (text.back() != '\n') {
        out << '\n';
    }
    out << "~~~~\n";
    return out.str();
}

struct ProjectScanResult {
    unsigned long long generation = 0;
    bool ok = false;
    std::string summary;
    std::string error;
};

std::optional<bool> connectivityOverrideFromEnv() {
    const char* raw = std::getenv("WIZARD_TEAM_APP_CONNECTIVITY_OVERRIDE");
    if (!raw) {
        return std::nullopt;
    }

    std::string value = toLowerCopy(trimCopy(std::string(raw)));
    if (value == "1" || value == "true" || value == "online" || value == "up") {
        return true;
    }
    if (value == "0" || value == "false" || value == "offline" || value == "down") {
        return false;
    }
    return std::nullopt;
}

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

double envDoubleOrDefault(const char* name, double fallback) {
    const char* raw = std::getenv(name);
    if (!raw || !*raw) {
        return fallback;
    }
    try {
        return std::stod(raw);
    } catch (...) {
        return fallback;
    }
}

bool probeReachableHttpUrl(HINTERNET session, const wchar_t* url) {
    constexpr DWORD kFlags =
        INTERNET_FLAG_RELOAD |
        INTERNET_FLAG_NO_CACHE_WRITE |
        INTERNET_FLAG_NO_COOKIES |
        INTERNET_FLAG_NO_UI |
        INTERNET_FLAG_KEEP_CONNECTION;

    HINTERNET request = InternetOpenUrlW(session, url, nullptr, 0, kFlags, 0);
    if (!request) {
        return false;
    }

    DWORD status_code = 0;
    DWORD status_size = sizeof(status_code);
    bool reachable = true;
    if (HttpQueryInfoW(request, HTTP_QUERY_STATUS_CODE | HTTP_QUERY_FLAG_NUMBER,
        &status_code, &status_size, nullptr)) {
        reachable = status_code >= 100 && status_code < 600;
    }

    InternetCloseHandle(request);
    return reachable;
}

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

unsigned long long automaticResumeRetryDelayMs(int resume_attempts) {
    unsigned long long multiplier = static_cast<unsigned long long>(std::max(1, resume_attempts + 1));
    return std::min(kAutoResumeRetryMaxMs, kAutoResumeRetryBaseMs * multiplier);
}

std::string tailExcerpt(const std::string& text, size_t max_chars) {
    if (text.size() <= max_chars) {
        return text;
    }
    return text.substr(text.size() - max_chars);
}

std::string normalizedPathKey(const std::filesystem::path& path) {
    if (path.empty()) {
        return {};
    }
    std::error_code ec;
    std::filesystem::path normalized = std::filesystem::weakly_canonical(path, ec);
    if (ec) {
        ec.clear();
        normalized = path.lexically_normal();
    }
    return toLowerCopy(normalized.generic_string());
}

std::string resolvedLaunchCommandPreview(const LaunchProfile& profile) {
    if (!profile.command.empty()) {
        return profile.command;
    }
    switch (profile.preset) {
    case LaunchPreset::ClaudeCode:
        return resolveClaudeCliPath();
    case LaunchPreset::Codex:
        return resolveCodexCliPath();
    case LaunchPreset::ClaudeLegacy:
        return "claude";
    case LaunchPreset::CustomLegacy:
        return "cmd.exe";
    case LaunchPreset::Gemini:
        return "gemini";
    }
    return {};
}

std::wstring ellipsizeWide(const std::wstring& text, size_t max_chars);
std::string ellipsizeUtf8(const std::string& text, size_t max_chars);

std::string describeCommandResult(const std::string& step, const CommandResult& result) {
    std::ostringstream detail;
    detail << step;
    if (!result.command_preview.empty()) {
        detail << " | cmd=" << tailExcerpt(result.command_preview, 180);
    }
    detail << " | exit=" << result.exit_code;
    if (result.timed_out) {
        detail << " | timed_out=true";
    }
    if (!result.stderr_output.empty()) {
        detail << " | stderr=" << tailExcerpt(normalizeWhitespace(result.stderr_output), 240);
    } else if (!result.stdout_output.empty()) {
        detail << " | stdout=" << tailExcerpt(normalizeWhitespace(result.stdout_output), 240);
    }
    return detail.str();
}

bool usesFreshReviewContext(std::string_view tag_prefix) {
    return startsWith(tag_prefix, "fenrus-review") ||
        startsWith(tag_prefix, "erasmus-review-") ||
        tag_prefix.find("-review-by-") != std::string_view::npos ||
        startsWith(tag_prefix, "oversight-") ||
        startsWith(tag_prefix, "fenrus-validation");
}

std::string readOnlyReviewRules() {
    return
        "This is a read-only review turn. Do not edit files, do not run build/test commands, "
        "do not change plans directly, and do not claim execution work happened in this turn. "
        "If a quick check is necessary, keep it read-only and minimal.";
}

LaunchPreset launchPresetFromName(std::string value) {
    value = toLowerCopy(trimCopy(value));
    if (value == "claude-code") {
        return LaunchPreset::ClaudeCode;
    }
    if (value == "codex") {
        return LaunchPreset::Codex;
    }
    if (value == "claude" || value == "claude-legacy") {
        return LaunchPreset::ClaudeLegacy;
    }
    if (value == "custom" || value == "custom-legacy") {
        return LaunchPreset::CustomLegacy;
    }
    if (value == "gemini") {
        return LaunchPreset::Gemini;
    }
    return LaunchPreset::ClaudeCode;
}

std::string sessionBackendName(SessionBackend backend) {
    switch (backend) {
    case SessionBackend::ConPty:
        return "pty";
    case SessionBackend::StreamJson:
        return "stream_json";
    case SessionBackend::LegacyPipe:
    default:
        return "legacy";
    }
}

SessionBackend sessionBackendFromName(std::string value) {
    value = toLowerCopy(trimCopy(value));
    if (value == "pty") {
        return SessionBackend::ConPty;
    }
    if (value == "stream_json") {
        return SessionBackend::StreamJson;
    }
    return SessionBackend::LegacyPipe;
}

LaunchProfile normalizeLaunchProfileForTeamApp(LaunchProfile profile) {
    return profile;
}

bool isExecPreset(LaunchPreset preset) {
    return preset == LaunchPreset::ClaudeCode || preset == LaunchPreset::Codex;
}

bool isClaudeFamilyPreset(LaunchPreset preset) {
    return preset == LaunchPreset::ClaudeCode || preset == LaunchPreset::ClaudeLegacy;
}

bool launchProfileSharesLauncherIdentity(const LaunchProfile& lhs, const LaunchProfile& rhs) {
    return lhs.preset == rhs.preset &&
        lhs.command == rhs.command &&
        lhs.args == rhs.args &&
        lhs.dangerous_mode == rhs.dangerous_mode &&
        lhs.interactive_backend == rhs.interactive_backend;
}

std::string normalizeModelForPreset(std::string model, LaunchPreset preset) {
    model = trimCopy(model);
    if (model.empty()) {
        return model;
    }
    if (isClaudeFamilyPreset(preset) || preset == LaunchPreset::CustomLegacy) {
        return model;
    }
    std::string lower = toLowerCopy(model);
    if (startsWith(lower, "claude-") ||
        lower.find("sonnet") != std::string::npos ||
        lower.find("opus") != std::string::npos) {
        return {};
    }
    return model;
}

bool shouldFollowDefaultLauncherHeuristic(const std::string& agent_id,
                                          const LaunchProfile& override,
                                          const LaunchProfile& reference_default) {
    return isSubworkerId(agent_id) &&
        !override.use_default &&
        !override.follow_default_launcher &&
        launchProfileSharesLauncherIdentity(override, reference_default);
}

bool launchProfileNeedsFreshSession(const LaunchProfile& current, const LaunchProfile& desired) {
    if (!launchProfileSharesLauncherIdentity(current, desired)) {
        return true;
    }
    if (current.interactive_backend == SessionBackend::StreamJson) {
        return current.model != desired.model ||
            current.dangerous_mode != desired.dangerous_mode;
    }
    return false;
}

LaunchProfile mergedLaunchProfileWithDefaultLauncher(const LaunchProfile& shared_default,
                                                     const LaunchProfile& override) {
    LaunchProfile merged = shared_default;
    merged.use_default = false;
    merged.follow_default_launcher = true;
    merged.model = normalizeModelForPreset(override.model, merged.preset);
    if (!override.cwd.empty()) {
        merged.cwd = override.cwd;
    }
    return normalizeLaunchProfileForTeamApp(merged);
}

bool usesInteractiveAgentSession(const LaunchProfile& profile) {
    if (profile.interactive_backend == SessionBackend::StreamJson && isExecPreset(profile.preset)) {
        return true;
    }
    return profile.interactive_backend == SessionBackend::ConPty &&
           (isExecPreset(profile.preset) || profile.preset == LaunchPreset::CustomLegacy);
}

std::string eranaLaunchCommand() {
    if (const char* env = std::getenv("WIZARD_TEAM_APP_GEMINI_COMMAND")) {
        std::string value = trimCopy(std::string(env));
        if (!value.empty()) {
            return value;
        }
    }
#ifdef _WIN32
    return "gemini.cmd";
#else
    return "gemini";
#endif
}

std::string eranaLaunchArgs() {
    if (const char* env = std::getenv("WIZARD_TEAM_APP_GEMINI_ARGS")) {
        std::string value = trimCopy(std::string(env));
        if (!value.empty()) {
            return value;
        }
    }
    std::string args = "--approval-mode plan";
    if (const char* env = std::getenv("WIZARD_TEAM_APP_GEMINI_MODEL")) {
        std::string model = trimCopy(std::string(env));
        if (!model.empty()) {
            args += " --model " + model;
        }
    } else {
        args += " --model flash";
    }
    return args;
}

LaunchProfile eranaLaunchProfile() {
    LaunchProfile profile;
    profile.preset = LaunchPreset::CustomLegacy;
    profile.use_default = false;
    profile.command = eranaLaunchCommand();
    profile.args = eranaLaunchArgs();
    profile.dangerous_mode = false;
    profile.interactive_backend = SessionBackend::ConPty;
    return normalizeLaunchProfileForTeamApp(profile);
}

std::string providerNameForAgent(std::string_view agent_id, const LaunchProfile& profile) {
    if (isEranaId(agent_id)) {
        return "gemini";
    }
    return launchPresetName(profile.preset);
}

json launchProfileToJson(const LaunchProfile& profile) {
    LaunchProfile normalized = normalizeLaunchProfileForTeamApp(profile);
    return json{
        {"preset", launchPresetName(normalized.preset)},
        {"use_default", normalized.use_default},
        {"follow_default_launcher", normalized.follow_default_launcher},
        {"command", normalized.command},
        {"args", normalized.args},
        {"model", normalized.model},
        {"cwd", normalized.cwd},
        {"dangerous_mode", normalized.dangerous_mode},
        {"interactive_backend", sessionBackendName(normalized.interactive_backend)},
    };
}

LaunchProfile launchProfileFromJson(const json& payload) {
    LaunchProfile profile;
    profile.preset = launchPresetFromName(payload.value("preset", launchPresetName(profile.preset)));
    profile.use_default = payload.value("use_default", profile.use_default);
    profile.follow_default_launcher =
        payload.value("follow_default_launcher", profile.follow_default_launcher);
    profile.command = payload.value("command", std::string{});
    profile.args = payload.value("args", std::string{});
    profile.model = payload.value("model", std::string{});
    profile.cwd = payload.value("cwd", std::string{});
    profile.dangerous_mode = payload.value("dangerous_mode", profile.dangerous_mode);
    profile.interactive_backend = sessionBackendFromName(
        payload.value("interactive_backend", sessionBackendName(profile.interactive_backend)));
    return normalizeLaunchProfileForTeamApp(profile);
}

json chatLineToJson(const ChatLine& line) {
    return json{
        {"sender", wideToUtf8Local(line.sender)},
        {"text", wideToUtf8Local(line.text)},
        {"color", static_cast<unsigned int>(line.color)},
        {"plan_related", line.plan_related},
    };
}

ChatLine chatLineFromJson(const json& payload) {
    return ChatLine{
        utf8ToWideLocal(payload.value("sender", std::string{})),
        utf8ToWideLocal(payload.value("text", std::string{})),
        static_cast<COLORREF>(payload.value("color", 0u)),
        payload.value("plan_related", false),
    };
}

json treeAgentToJson(const TreeAgent& agent) {
    json children = json::array();
    for (const auto& child : agent.children) {
        children.push_back(treeAgentToJson(child));
    }
    return json{
        {"id", agent.id},
        {"label", wideToUtf8Local(agent.label)},
        {"role", agent.role},
        {"status", agent.status},
        {"children", children},
    };
}

TreeAgent treeAgentFromJson(const json& payload) {
    TreeAgent agent;
    agent.id = payload.value("id", std::string{});
    agent.label = utf8ToWideLocal(payload.value("label", std::string{}));
    agent.role = payload.value("role", std::string{});
    agent.status = payload.value("status", std::string{});
    if (payload.contains("children") && payload["children"].is_array()) {
        for (const auto& child : payload["children"]) {
            agent.children.push_back(treeAgentFromJson(child));
        }
    }
    return agent;
}

json workerSubplanStateToJson(const WorkerSubplanState& state) {
    return json{
        {"assignment", sanitizeUtf8(state.assignment)},
        {"plan", sanitizeUtf8(state.plan)},
        {"erasmus_review", sanitizeUtf8(state.erasmus_review)},
        {"fenrus_review", sanitizeUtf8(state.fenrus_review)},
        {"review_round", state.review_round},
        {"erasmus_review_complete", state.erasmus_review_complete},
        {"fenrus_review_complete", state.fenrus_review_complete},
        {"erasmus_wants_revision", state.erasmus_wants_revision},
        {"fenrus_wants_revision", state.fenrus_wants_revision},
        {"subworkers_launched", state.subworkers_launched},
        {"synthesis_started", state.synthesis_started},
    };
}

WorkerSubplanState workerSubplanStateFromJson(const json& payload) {
    WorkerSubplanState state;
    state.assignment = payload.value("assignment", std::string{});
    state.plan = payload.value("plan", std::string{});
    state.erasmus_review = payload.value("erasmus_review", std::string{});
    state.fenrus_review = payload.value("fenrus_review", std::string{});
    state.review_round = payload.value("review_round", 0);
    state.erasmus_review_complete = payload.value("erasmus_review_complete", false);
    state.fenrus_review_complete = payload.value("fenrus_review_complete", false);
    state.erasmus_wants_revision = payload.value("erasmus_wants_revision", false);
    state.fenrus_wants_revision = payload.value("fenrus_wants_revision", false);
    state.subworkers_launched = payload.value("subworkers_launched", false);
    state.synthesis_started = payload.value("synthesis_started", false);
    return state;
}

json completionReviewStateToJson(const CompletionReviewState& state) {
    return json{
        {"primary_reviewer", state.primary_reviewer},
        {"secondary_reviewer", state.secondary_reviewer},
        {"primary_review", sanitizeUtf8(state.primary_review)},
        {"secondary_review", sanitizeUtf8(state.secondary_review)},
        {"review_round", state.review_round},
        {"primary_review_complete", state.primary_review_complete},
        {"secondary_review_complete", state.secondary_review_complete},
        {"primary_wants_revision", state.primary_wants_revision},
        {"secondary_wants_revision", state.secondary_wants_revision},
    };
}

CompletionReviewState completionReviewStateFromJson(const json& payload) {
    CompletionReviewState state;
    state.primary_reviewer = payload.value("primary_reviewer", std::string{});
    state.secondary_reviewer = payload.value("secondary_reviewer", std::string{});
    state.primary_review = payload.value("primary_review", std::string{});
    state.secondary_review = payload.value("secondary_review", std::string{});
    state.review_round = payload.value("review_round", 0);
    state.primary_review_complete = payload.value("primary_review_complete", false);
    state.secondary_review_complete = payload.value("secondary_review_complete", false);
    state.primary_wants_revision = payload.value("primary_wants_revision", false);
    state.secondary_wants_revision = payload.value("secondary_wants_revision", false);
    return state;
}

std::string reviewSubjectIdFromTag(const std::string& tag) {
    static constexpr std::string_view kMarker = "-review-by-";
    size_t pos = tag.find(kMarker);
    if (pos == std::string::npos) {
        return {};
    }
    return tag.substr(0, pos);
}

std::string stripTrailingNumericSuffix(std::string value) {
    size_t dash = value.rfind('-');
    if (dash == std::string::npos || dash + 1 >= value.size()) {
        return value;
    }
    if (std::all_of(value.begin() + static_cast<std::ptrdiff_t>(dash + 1), value.end(),
            [](unsigned char ch) { return std::isdigit(ch) != 0; })) {
        value.erase(dash);
    }
    return value;
}

void appendUniqueScope(std::vector<std::string>& scopes, const std::string& scope) {
    if (trimCopy(scope).empty()) {
        return;
    }
    if (std::find(scopes.begin(), scopes.end(), scope) == scopes.end()) {
        scopes.push_back(scope);
    }
}

std::vector<std::string> eranaScopesFromCommentTag(const std::string& tag) {
    if (!startsWith(tag, "Erana-comment-")) {
        return {};
    }

    std::string base = stripTrailingNumericSuffix(tag.substr(std::string("Erana-comment-").size()));
    std::vector<std::string> scopes;
    if (base == "warmup-task") {
        appendUniqueScope(scopes, "task");
        return scopes;
    }
    if (base == "initial-plan" || base == "revised-plan") {
        appendUniqueScope(scopes, "plan");
        return scopes;
    }

    if (startsWith(base, "periodic-")) {
        base = base.substr(std::string("periodic-").size());
    }

    if (endsWith(base, "-revised-subplan") || endsWith(base, "-subplan")) {
        appendUniqueScope(scopes, primaryWorkerIdFromTag(base));
        return scopes;
    }
    if (endsWith(base, "-review")) {
        std::string subject = base.substr(0, base.size() - std::string("-review").size());
        if (isSubworkerId(subject)) {
            appendUniqueScope(scopes, parentWorkerIdForSubworker(subject));
            appendUniqueScope(scopes, subject);
            return scopes;
        }
        appendUniqueScope(scopes, subject);
        return scopes;
    }
    if (isSubworkerId(base)) {
        appendUniqueScope(scopes, parentWorkerIdForSubworker(base));
        appendUniqueScope(scopes, base);
        return scopes;
    }
    appendUniqueScope(scopes, primaryWorkerIdFromTag(base));
    return scopes;
}

std::string eranaScopeLabel(const std::string& scope) {
    if (scope == "task") {
        return "Task warm-up";
    }
    if (scope == "plan") {
        return "Plan";
    }
    if (scope == "synthesis") {
        return "Synthesis";
    }
    return wideToUtf8Local(displayNameForAgentId(scope));
}

bool responseRequestsRevision(std::string text,
                              std::string_view approve_decision,
                              std::string_view revise_decision) {
    text = toLowerCopy(std::move(text));
    std::string approve = toLowerCopy(std::string(approve_decision));
    std::string revise = toLowerCopy(std::string(revise_decision));
    bool wants_revision = text.find(revise) != std::string::npos;
    if (!wants_revision && text.find(approve) == std::string::npos) {
        wants_revision = text.find("revise") != std::string::npos ||
            text.find("fail") != std::string::npos;
    }
    return wants_revision;
}

enum class ValidationVerdict {
    Unknown,
    Pass,
    PassWithNotes,
    Fail,
};

ValidationVerdict parseValidationVerdict(std::string text) {
    text = toLowerCopy(std::move(text));
    if (text.find("verdict: pass with notes") != std::string::npos) {
        return ValidationVerdict::PassWithNotes;
    }
    if (text.find("verdict: fail") != std::string::npos) {
        return ValidationVerdict::Fail;
    }
    if (text.find("verdict: pass") != std::string::npos) {
        return ValidationVerdict::Pass;
    }
    // Look for "fail" as a standalone word — not inside "failure",
    // "--output-on-failure", etc. which are common in test output.
    // Also accept "passed" and "pass" as positive signals.
    auto has_word = [&](const std::string& word) {
        size_t pos = 0;
        while ((pos = text.find(word, pos)) != std::string::npos) {
            bool left_ok = (pos == 0) || !std::isalnum(static_cast<unsigned char>(text[pos - 1]));
            size_t end = pos + word.size();
            bool right_ok = (end >= text.size()) || !std::isalnum(static_cast<unsigned char>(text[end]));
            if (left_ok && right_ok) {
                return true;
            }
            pos = end;
        }
        return false;
    };
    if (has_word("passed") || has_word("pass") || has_word("approved") || has_word("validated")) {
        return ValidationVerdict::Pass;
    }
    if (has_word("fail") || has_word("failed") || has_word("rejected")) {
        return ValidationVerdict::Fail;
    }
    return ValidationVerdict::Unknown;
}

std::filesystem::path normalizedRestoreStatePath(std::filesystem::path path) {
    if (path.empty()) {
        return {};
    }
    std::error_code ec;
    path = path.lexically_normal();
    if (std::filesystem::is_directory(path, ec)) {
        return path / kRestoreStateFileName;
    }
    return path;
}

std::wstring ellipsizeWide(const std::wstring& text, size_t max_chars) {
    if (text.size() <= max_chars) {
        return text;
    }
    if (max_chars <= 3) {
        return text.substr(0, max_chars);
    }
    return text.substr(0, max_chars - 3) + L"...";
}

std::string ellipsizeUtf8(const std::string& text, size_t max_chars) {
    return wideToUtf8Local(ellipsizeWide(utf8ToWideLocal(text), max_chars));
}

void replaceAll(std::string& text, const std::string& from, const std::string& to) {
    if (from.empty()) {
        return;
    }
    size_t pos = 0;
    while ((pos = text.find(from, pos)) != std::string::npos) {
        text.replace(pos, from.size(), to);
        pos += to.size();
    }
}

std::string stripLeadingPoliteness(std::string text) {
    static constexpr std::string_view kPrefixes[] = {
        "please ", "please, ", "please: ",
        "can you ", "could you ", "would you ", "kindly ",
    };

    bool changed = true;
    while (changed) {
        changed = false;
        std::string lower = toLowerCopy(text);
        for (std::string_view prefix : kPrefixes) {
            if (startsWith(lower, prefix)) {
                text = trimCopy(text.substr(prefix.size()));
                changed = true;
                break;
            }
        }
    }
    return text;
}

std::string shortenTitlePhrase(std::string text, size_t max_chars) {
    text = normalizeWhitespace(text);
    if (text.empty()) {
        return {};
    }

    for (char marker : {'.', '!', '?', ';', '\n', '\r'}) {
        size_t pos = text.find(marker);
        if (pos != std::string::npos && pos >= 18) {
            text = trimCopy(text.substr(0, pos));
            break;
        }
    }

    if (text.size() <= max_chars) {
        return text;
    }

    size_t cut = text.rfind(' ', max_chars - 3);
    if (cut == std::string::npos || cut < max_chars / 2) {
        cut = max_chars - 3;
    }
    return trimCopy(text.substr(0, cut)) + "...";
}

std::wstring defaultSessionTitleLabel() {
    return L"New Team Session";
}

std::wstring defaultWindowCaption() {
    return L"Wizard Erasmus - Team Orchestrator";
}

std::string deriveSessionTitle(const std::string& task, const std::string& project_path) {
    std::string normalized = stripLeadingPoliteness(normalizeWhitespace(task));
    if (normalized.empty()) {
        return {};
    }

    std::string project_name;
    if (!project_path.empty()) {
        std::filesystem::path project = std::filesystem::u8path(project_path);
        project_name = project.filename().string();
        if (project_name.empty()) {
            project_name = project.stem().string();
        }
        if (!project_name.empty()) {
            replaceAll(normalized, project_path, project_name);
            std::string alt = std::filesystem::path(project_path).generic_string();
            replaceAll(normalized, alt, project_name);
        }
    }

    std::string phrase = shortenTitlePhrase(normalized, 72);
    if (phrase.empty()) {
        phrase = ellipsizeUtf8(normalized, 72);
    }

    if (!project_name.empty()) {
        std::string lower_phrase = toLowerCopy(phrase);
        std::string lower_project = toLowerCopy(project_name);
        if (lower_phrase.find(lower_project) == std::string::npos) {
            phrase = project_name + ": " + phrase;
        }
    }

    return ellipsizeUtf8(phrase, 72);
}

std::string strictSupervisionRules() {
    return
        "This is a supervision-only turn. Do not do the work yourself. Do not edit files, do not run builds/tests, "
        "and do not write code in this turn. Use only the transcripts and the smallest necessary read-only checks. "
        "Return only the requested directive lines. No headings, bullets, code fences, or extra narrative.";
}

std::string normalizeSupervisorInstruction(const std::string& instruction) {
    return toLowerCopy(normalizeWhitespace(instruction));
}

enum class SupervisorDirectiveMode {
    Continue,
    Redirect,
    Stop,
};

struct SupervisorDirective {
    std::string worker_id;
    SupervisorDirectiveMode mode = SupervisorDirectiveMode::Continue;
    std::string instruction;
};

std::string matchDirectiveTarget(std::string token, const std::vector<std::string>& allowed_ids) {
    token = toLowerCopy(trimCopy(token));
    if (token.empty()) {
        return {};
    }

    for (const auto& allowed_id : allowed_ids) {
        if (token == toLowerCopy(allowed_id)) {
            return allowed_id;
        }

        if (isPrimaryWorkerId(allowed_id)) {
            std::string suffix = allowed_id.substr(std::string("worker-").size());
            if (token == "worker " + suffix || token == "worker #" + suffix) {
                return allowed_id;
            }
        }

        if (isSubworkerId(allowed_id)) {
            size_t marker = allowed_id.rfind("-subworker-");
            if (marker != std::string::npos) {
                std::string suffix = allowed_id.substr(marker + std::string("-subworker-").size());
                if (token == "subworker-" + suffix || token == "subworker " + suffix ||
                    token == "subworker #" + suffix) {
                    return allowed_id;
                }
            }
        }
    }
    return {};
}

std::optional<SupervisorDirective> parseSupervisorDirectiveLine(
    const std::string& line,
    const std::vector<std::string>& allowed_ids) {
    std::string trimmed = trimCopy(line);
    if (trimmed.empty()) {
        return std::nullopt;
    }

    size_t colon = trimmed.find(':');
    if (colon == std::string::npos) {
        return std::nullopt;
    }

    std::string worker = matchDirectiveTarget(trimCopy(trimmed.substr(0, colon)), allowed_ids);
    if (worker.empty()) {
        return std::nullopt;
    }

    std::string command = trimCopy(trimmed.substr(colon + 1));
    std::string lower_command = toLowerCopy(command);
    SupervisorDirective directive;
    directive.worker_id = worker;

    if (startsWith(lower_command, "continue")) {
        directive.mode = SupervisorDirectiveMode::Continue;
        return directive;
    }

    size_t pipe = command.find('|');
    std::string action = toLowerCopy(trimCopy(command.substr(0, pipe)));
    std::string instruction = pipe == std::string::npos ? std::string() : trimCopy(command.substr(pipe + 1));

    if (action == "redirect" || action == "revise") {
        directive.mode = SupervisorDirectiveMode::Redirect;
        directive.instruction = instruction;
        return directive;
    }
    if (action == "stop" || action == "cancel") {
        directive.mode = SupervisorDirectiveMode::Stop;
        directive.instruction = instruction;
        return directive;
    }
    return std::nullopt;
}

std::vector<SupervisorDirective> parseSupervisorDirectives(
    const std::string& response,
    const std::vector<std::string>& allowed_ids) {
    std::vector<SupervisorDirective> directives;
    std::istringstream in(response);
    std::string line;
    while (std::getline(in, line)) {
        if (auto directive = parseSupervisorDirectiveLine(line, allowed_ids)) {
            directives.push_back(*directive);
        }
    }
    return directives;
}

bool isLeaderId(std::string_view id) {
    return id == "erasmus" || id == "fenrus";
}

std::string peerLeaderId(std::string_view leader_id) {
    if (leader_id == "erasmus") {
        return "fenrus";
    }
    if (leader_id == "fenrus") {
        return "erasmus";
    }
    return {};
}

std::optional<std::string> parsePeerLeaderNote(const std::string& response) {
    std::istringstream in(response);
    std::string line;
    while (std::getline(in, line)) {
        std::string trimmed = trimCopy(line);
        if (trimmed.empty()) {
            continue;
        }

        size_t split = trimmed.find('|');
        if (split == std::string::npos) {
            split = trimmed.find(':');
        }
        if (split == std::string::npos) {
            continue;
        }

        std::string key = toLowerCopy(trimCopy(trimmed.substr(0, split)));
        if (key != "leader_note" && key != "leader note" && key != "leader-note") {
            continue;
        }

        std::string note = trimCopy(trimmed.substr(split + 1));
        std::string lower_note = toLowerCopy(note);
        if (note.empty() || lower_note == "none" || lower_note == "no note") {
            return std::nullopt;
        }
        return note;
    }
    return std::nullopt;
}

enum class FollowUpActionMode {
    None,
    Defer,
    Adjust,
};

struct FollowUpDecision {
    std::string reply;
    FollowUpActionMode mode = FollowUpActionMode::None;
    std::string detail;
};

std::optional<FollowUpDecision> parseFollowUpDecision(const std::string& response) {
    FollowUpDecision decision;
    bool saw_reply = false;
    bool saw_action = false;

    std::istringstream in(response);
    std::string line;
    while (std::getline(in, line)) {
        std::string trimmed = trimCopy(line);
        if (trimmed.empty()) {
            continue;
        }

        size_t split = trimmed.find('|');
        if (split == std::string::npos) {
            split = trimmed.find(':');
        }
        if (split == std::string::npos) {
            continue;
        }

        std::string key = toLowerCopy(trimCopy(trimmed.substr(0, split)));
        std::string rest = trimCopy(trimmed.substr(split + 1));
        if (key == "reply") {
            decision.reply = rest;
            saw_reply = !decision.reply.empty();
            continue;
        }
        if (key != "follow_up" && key != "follow up" && key != "follow-up") {
            continue;
        }

        saw_action = true;
        std::string action = rest;
        std::string detail;
        size_t action_split = rest.find('|');
        if (action_split != std::string::npos) {
            action = trimCopy(rest.substr(0, action_split));
            detail = trimCopy(rest.substr(action_split + 1));
        }
        std::string lower_action = toLowerCopy(action);
        if (lower_action == "defer") {
            decision.mode = FollowUpActionMode::Defer;
            decision.detail = detail;
        } else if (lower_action == "adjust" || lower_action == "redirect") {
            decision.mode = FollowUpActionMode::Adjust;
            decision.detail = detail;
        } else {
            decision.mode = FollowUpActionMode::None;
            decision.detail.clear();
        }
    }

    if (!saw_reply && !saw_action) {
        return std::nullopt;
    }
    return decision;
}

enum class ReviewDecision {
    Unknown,
    Approve,
    Revise,
};

ReviewDecision parseReviewDecision(std::string_view text,
                                   std::string_view approve_token,
                                   std::string_view revise_token) {
    std::string lower = toLowerCopy(std::string(text));
    if (lower.find(revise_token) != std::string::npos) {
        return ReviewDecision::Revise;
    }
    if (lower.find(approve_token) != std::string::npos) {
        return ReviewDecision::Approve;
    }
    if (lower.find("decision:") == std::string::npos &&
        lower.find("revise") != std::string::npos) {
        return ReviewDecision::Revise;
    }
    return ReviewDecision::Unknown;
}

bool supervisorInstructionRequestsSubworkerLaunch(std::string_view instruction) {
    std::string lower = toLowerCopy(normalizeWhitespace(std::string(instruction)));
    if (lower.empty()) {
        return false;
    }
    return lower.find("launch subworker") != std::string::npos ||
        lower.find("launch all three subworkers") != std::string::npos ||
        lower.find("launch the three subworkers") != std::string::npos ||
        lower.find("stop planning") != std::string::npos ||
        (lower.find("execute it") != std::string::npos &&
         lower.find("sub-plan") != std::string::npos) ||
        (lower.find("sub-plan") != std::string::npos &&
         lower.find("accepted") != std::string::npos &&
         lower.find("launch") != std::string::npos);
}

bool isUserFollowUpPreemptibleLeaderTurn(const std::string& tag) {
    return startsWith(tag, "leader-note-") || startsWith(tag, "oversight-");
}

size_t meaningfulOutputSize(AgentProcess* proc) {
    if (!proc) {
        return 0;
    }
    std::lock_guard lock(proc->outputMutex);
    std::istringstream input(proc->outputBuffer);
    std::string line;
    size_t total = 0;
    while (std::getline(input, line)) {
        if (startsWith(line, "[Team App]")) {
            continue;
        }
        total += trimCopy(line).size();
    }
    return total;
}

std::string markdownTimestampNow() {
    SYSTEMTIME st{};
    GetLocalTime(&st);
    std::ostringstream out;
    out << std::setfill('0')
        << std::setw(4) << st.wYear << '-'
        << std::setw(2) << st.wMonth << '-'
        << std::setw(2) << st.wDay << ' '
        << std::setw(2) << st.wHour << ':'
        << std::setw(2) << st.wMinute << ':'
        << std::setw(2) << st.wSecond;
    return out.str();
}

void appendStateAuditIssueMarkdown(const std::filesystem::path& run_dir,
                                   const std::string& title,
                                   const std::string& detail) {
    if (run_dir.empty() || title.empty() || detail.empty()) {
        return;
    }

    std::error_code ec;
    std::filesystem::create_directories(run_dir, ec);
    std::filesystem::path path = run_dir / "state_audit_issues.md";
    bool new_file = !std::filesystem::exists(path, ec);
    std::ofstream out(path, std::ios::binary | std::ios::app);
    if (!out) {
        return;
    }
    if (new_file) {
        out << "# Team App State Audit Issues\n\n";
    }
    out << "## " << markdownTimestampNow() << " - " << title << "\n\n";
    out << detail << "\n\n";
}

} // namespace

int AppWindow::run(HINSTANCE hInstance, int nCmdShow) {
    SetProcessDpiAwarenessContext(DPI_AWARENESS_CONTEXT_PER_MONITOR_AWARE_V2);
    InitDarkMode();
    LoadLibraryW(L"msftedit.dll");
    if (const char* env = std::getenv("WIZARD_TEAM_APP_NO_ACTIVATE")) {
        background_launch_mode_ = std::string_view(env) == "1";
    }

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

    int show_cmd = background_launch_mode_ ? SW_SHOWNOACTIVATE : nCmdShow;
    ShowWindow(hwnd, show_cmd);
    if (background_launch_mode_) {
        SetWindowPos(hwnd, HWND_BOTTOM, 0, 0, 0, 0,
            SWP_NOMOVE | SWP_NOSIZE | SWP_NOACTIVATE | SWP_NOSENDCHANGING);
    }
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
    try {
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
    case WM_DRAWITEM: {
        auto* dis = reinterpret_cast<const DRAWITEMSTRUCT*>(lp);
        if (dis && dis->CtlType == ODT_BUTTON) {
            drawOwnerButton(dis);
            return TRUE;
        }
        if (dis && dis->CtlType == ODT_COMBOBOX) {
            drawOwnerCombo(dis);
            return TRUE;
        }
        if (dis && dis->CtlType == ODT_TAB) {
            drawOwnerTab(dis);
            return TRUE;
        }
        break;
    }
    case WM_MEASUREITEM: {
        auto* mis = reinterpret_cast<MEASUREITEMSTRUCT*>(lp);
        if (mis && mis->CtlType == ODT_COMBOBOX) {
            mis->itemHeight = 24;
            return TRUE;
        }
        break;
    }
    case WM_TIMER:
        onTimer(static_cast<UINT_PTR>(wp));
        return 0;
    case WM_AGENT_OUTPUT:
    case WM_AGENT_DONE:
        onTimer(IDT_OUTPUT_POLL);
        return 0;
    case WM_TEAM_CREATED:
        if (lp) {
            std::unique_ptr<ProjectScanResult> result(reinterpret_cast<ProjectScanResult*>(lp));
            if (!shutting_down_ && result->generation == project_scan_generation_.load()) {
                if (result->ok && !result->summary.empty()) {
                    project_scan_status_ = "ok";
                    project_scan_error_.clear();
                    project_scan_retry_count_ = 0;
                    retry_project_scan_after_trust_approval_ = false;
                    project_summary_ = result->summary;
                    ++token_metrics_.local_llm_calls;
                    addChatLine(L"System", L"Indexed project: " + toWide(project_summary_), kDimText);
                } else if (!result->error.empty()) {
                    if (retry_project_scan_after_trust_approval_) {
                        retry_project_scan_after_trust_approval_ = false;
                        project_scan_retry_count_ = 0;
                        startProjectScan("trust approved");
                    } else if (result->error == "project scan timed out" &&
                        project_scan_retry_count_ < kMaxAutomaticProjectScanRetries) {
                        ++project_scan_retry_count_;
                        addChatLine(L"System", L"Project indexing timed out. Retrying automatically.", kDimText);
                        startProjectScan("timeout");
                    } else {
                        project_scan_status_ = "error";
                        project_scan_error_ = result->error;
                        addChatLine(L"System", L"Project indexing failed: " + toWide(project_scan_error_), kErrorColor);
                    }
                }
            }
        }
        return 0;
    case WM_NETWORK_RESULT: {
        network_probe_in_flight_ = false;
        bool was_online = network_available_;
        bool raw_online = (wp != 0);
        bool now_online = applyNetworkProbeResult(was_online, raw_online, network_probe_failures_);
        network_available_ = now_online;
        if (now_online != was_online) {
            addChatLine(L"System",
                now_online ? L"Network connectivity restored." : L"Network connectivity lost.",
                kDimText);
        }
        if (now_online && !pending_agent_resumes_.empty()) {
            resumePendingAgentPrompts(L"System", true);
        }
        return 0;
    }
    case WM_CTLCOLOREDIT:
    case WM_CTLCOLORSTATIC: {
        HDC hdc = reinterpret_cast<HDC>(wp);
        HWND target = reinterpret_cast<HWND>(lp);
        if (target == status_bar_) {
            SetTextColor(hdc, kTextColor);
            SetBkColor(hdc, RGB(8, 16, 18));
            return reinterpret_cast<LRESULT>(status_brush_);
        }
        if (target == status_top_glow_ || target == status_divider_1_ || target == status_divider_2_) {
            SetTextColor(hdc, RGB(0, 176, 190));
            SetBkColor(hdc, RGB(0, 176, 190));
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
            return reinterpret_cast<LRESULT>(bg_brush_);
        }
        if (target == task_label_ || target == launcher_label_ ||
            target == command_label_ || target == chat_hint_label_ || target == terminal_hint_label_) {
            SetTextColor(hdc, kLabelColor);
            SetBkMode(hdc, TRANSPARENT);
            return reinterpret_cast<LRESULT>(bg_brush_);
        }
        if (target == task_hint_label_ || target == danger_check_) {
            SetTextColor(hdc, kDimText);
            SetBkMode(hdc, TRANSPARENT);
            return reinterpret_cast<LRESULT>(bg_brush_);
        }
        SetTextColor(hdc, kTextColor);
        SetBkColor(hdc, kEditBg);
        return reinterpret_cast<LRESULT>(edit_brush_);
    }
    case WM_CTLCOLORBTN: {
        HDC hdc = reinterpret_cast<HDC>(wp);
        HWND target = reinterpret_cast<HWND>(lp);
        if (target == danger_check_) {
            SetTextColor(hdc, kDimText);
            SetBkMode(hdc, TRANSPARENT);
            return reinterpret_cast<LRESULT>(bg_brush_);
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

void AppWindow::onCreate(HWND hwnd) {
    hwnd_ = hwnd;
    AllowDarkModeForWindow(hwnd);

    HDC hdc = GetDC(hwnd);
    int dpi = GetDeviceCaps(hdc, LOGPIXELSY);
    ReleaseDC(hwnd, hdc);

    int title_size = -MulDiv(12, dpi, 72);
    int ui_size = -MulDiv(10, dpi, 72);
    int mono_size = -MulDiv(10, dpi, 72);
    int bold_size = -MulDiv(10, dpi, 72);
    std::wstring mono_face = preferredMonospaceFace();

    font_ui_ = CreateFontW(ui_size, 0, 0, 0, FW_NORMAL, FALSE, FALSE, FALSE,
        DEFAULT_CHARSET, 0, 0, CLEARTYPE_QUALITY, 0, L"Segoe UI");
    font_title_ = CreateFontW(title_size, 0, 0, 0, FW_BOLD, FALSE, FALSE, FALSE,
        DEFAULT_CHARSET, 0, 0, CLEARTYPE_QUALITY, 0, L"Segoe UI");
    font_mono_ = CreateFontW(mono_size, 0, 0, 0, FW_NORMAL, FALSE, FALSE, FALSE,
        DEFAULT_CHARSET, 0, 0, CLEARTYPE_QUALITY, FIXED_PITCH | FF_MODERN, mono_face.c_str());
    font_mono_bold_ = CreateFontW(mono_size, 0, 0, 0, FW_BOLD, FALSE, FALSE, FALSE,
        DEFAULT_CHARSET, 0, 0, CLEARTYPE_QUALITY, FIXED_PITCH | FF_MODERN, mono_face.c_str());
    font_bold_ = CreateFontW(bold_size, 0, 0, 0, FW_BOLD, FALSE, FALSE, FALSE,
        DEFAULT_CHARSET, 0, 0, CLEARTYPE_QUALITY, 0, L"Segoe UI");

    bg_brush_ = CreateSolidBrush(kBgColor);
    panel_brush_ = CreateSolidBrush(kPanelBg);
    edit_brush_ = CreateSolidBrush(kEditBg);
    status_brush_ = CreateSolidBrush(RGB(8, 16, 18));
    status_divider_brush_ = CreateSolidBrush(RGB(0, 176, 190));

    default_profile_.preset = LaunchPreset::ClaudeCode;
    default_profile_.use_default = false;
    default_profile_.interactive_backend = SessionBackend::StreamJson;
    default_profile_.dangerous_mode = true;
    default_profile_.model = "claude-opus-4-6";
    shutting_down_ = false;
    if (const char* env = std::getenv("WIZARD_TEAM_APP_HEADLESS_PROMPTS")) {
        headless_prompts_ = std::string_view(env) == "1";
    }
    if (const char* env = std::getenv("WIZARD_TEAM_APP_ENABLE_ERANA")) {
        std::string value = toLowerCopy(trimCopy(std::string(env)));
        erana_enabled_ = (value == "1" || value == "true" || value == "yes" || value == "on");
    }

    HINSTANCE hinst = reinterpret_cast<HINSTANCE>(GetWindowLongPtrW(hwnd, GWLP_HINSTANCE));
    createToolbar(hwnd, hinst);
    createSidebarArtStrip(hwnd, hinst);
    createTreeView(hwnd, hinst);
    createTabPanel(hwnd, hinst);
    createStatusBar(hwnd, hinst);
    refreshSessionTitleUi();

    agents_.setNotifyHwnd(hwnd_);
    initAutomation();
    // Fast non-blocking check; the full HTTP probe runs async on the first
    // IDT_NETWORK timer tick (5 seconds later) to avoid blocking the UI thread.
    DWORD conn_flags = 0;
    network_available_ = InternetGetConnectedState(&conn_flags, 0) != FALSE;
    network_probe_failures_ = network_available_ ? 0 : kNetworkFailureConfirmationCount;

    SetTimer(hwnd_, IDT_OUTPUT_POLL, 250, nullptr);
    SetTimer(hwnd_, IDT_AUTOMATION, 250, nullptr);
    SetTimer(hwnd_, IDT_TREE_REFRESH, 1000, nullptr);
    SetTimer(hwnd_, IDT_OVERSIGHT, 60000, nullptr);
    SetTimer(hwnd_, IDT_NETWORK, 5000, nullptr);
    SetTimer(hwnd_, IDT_SIDEBAR_ART, static_cast<UINT>(kSidebarArtFrameMs), nullptr);

    refreshDefaultLauncherUi();

    bool restored = false;
    if (!requested_restore_path_.empty()) {
        restored = restoreSessionFromPath(requested_restore_path_, false);
        if (!restored) {
            addChatLine(L"System",
                L"Restore request failed: " + requested_restore_path_.wstring(),
                kErrorColor);
        }
    }
    if (!restored) {
        addChatLine(L"Erasmus", L"Wizard Erasmus online. Codex is now the shared default launcher, and each agent can keep a live terminal session.", kErasmusColor);
        addChatLine(L"Fenrus", L"Fenrus online. I will review the plan, challenge weak assumptions, and validate the final result.", kFenrusColor);
    }

    handleBuildFailedOnStartup();

    RECT rc{};
    GetClientRect(hwnd_, &rc);
    onSize(rc.right, rc.bottom);
}

void AppWindow::createToolbar(HWND parent, HINSTANCE hInst) {
    session_title_label_ = CreateWindowExW(0, L"STATIC", defaultSessionTitleLabel().c_str(),
        WS_CHILD | WS_VISIBLE | SS_LEFTNOWORDWRAP,
        0, 0, 0, 0, parent, nullptr, hInst, nullptr);
    SendMessageW(session_title_label_, WM_SETFONT, reinterpret_cast<WPARAM>(font_title_ ? font_title_ : font_bold_), TRUE);

    task_label_ = CreateWindowExW(0, L"STATIC", L"Task Prompt",
        WS_CHILD | WS_VISIBLE,
        0, 0, 0, 0, parent, nullptr, hInst, nullptr);
    SendMessageW(task_label_, WM_SETFONT, reinterpret_cast<WPARAM>(font_bold_), TRUE);

    task_hint_label_ = CreateWindowExW(0, L"STATIC", L"Enter sends. Shift+Enter adds a newline.",
        WS_CHILD | WS_VISIBLE,
        0, 0, 0, 0, parent, nullptr, hInst, nullptr);
    SendMessageW(task_hint_label_, WM_SETFONT, reinterpret_cast<WPARAM>(font_ui_), TRUE);

    prompt_edit_ = CreateWindowExW(WS_EX_CLIENTEDGE, L"EDIT", L"",
        WS_CHILD | WS_VISIBLE | WS_TABSTOP | WS_VSCROLL |
        ES_MULTILINE | ES_AUTOVSCROLL | ES_WANTRETURN,
        0, 0, 0, 0, parent, reinterpret_cast<HMENU>(IDC_PROMPT_EDIT), hInst, nullptr);
    enableDarkChrome(prompt_edit_);
    SendMessageW(prompt_edit_, WM_SETFONT, reinterpret_cast<WPARAM>(font_ui_), TRUE);
    SendMessageW(prompt_edit_, EM_SETMARGINS, EC_LEFTMARGIN | EC_RIGHTMARGIN, MAKELPARAM(8, 8));

    go_button_ = CreateWindowExW(0, L"BUTTON", L"Go",
        WS_CHILD | WS_VISIBLE | BS_OWNERDRAW | WS_TABSTOP,
        0, 0, 0, 0, parent, reinterpret_cast<HMENU>(IDC_GO_BUTTON), hInst, nullptr);
    SendMessageW(go_button_, WM_SETFONT, reinterpret_cast<WPARAM>(font_bold_), TRUE);

    restore_button_ = CreateWindowExW(0, L"BUTTON", L"Restore...",
        WS_CHILD | WS_VISIBLE | BS_OWNERDRAW | WS_TABSTOP,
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
        WS_CHILD | WS_VISIBLE | CBS_DROPDOWNLIST | CBS_OWNERDRAWFIXED | CBS_HASSTRINGS | WS_TABSTOP,
        0, 0, 0, 200, parent, reinterpret_cast<HMENU>(IDC_TEAM_MODE), hInst, nullptr);
    enableDarkChrome(team_mode_combo_);
    SendMessageW(team_mode_combo_, WM_SETFONT, reinterpret_cast<WPARAM>(font_ui_), TRUE);
    ComboBox_AddString(team_mode_combo_, L"Simple");
    ComboBox_AddString(team_mode_combo_, L"Full");
    ComboBox_SetCurSel(team_mode_combo_, 1);
    configureDropDownListCombo(team_mode_combo_);

    launcher_combo_ = CreateWindowExW(0, WC_COMBOBOXW, L"",
        WS_CHILD | WS_VISIBLE | CBS_DROPDOWNLIST | CBS_OWNERDRAWFIXED | CBS_HASSTRINGS | WS_TABSTOP,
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
        WS_CHILD | WS_VISIBLE | CBS_DROPDOWNLIST | CBS_OWNERDRAWFIXED | CBS_HASSTRINGS | WS_TABSTOP,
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
    enableDarkChrome(command_edit_);
    SendMessageW(command_edit_, WM_SETFONT, reinterpret_cast<WPARAM>(font_ui_), TRUE);
    SendMessageW(command_edit_, EM_SETMARGINS, EC_LEFTMARGIN | EC_RIGHTMARGIN, MAKELPARAM(8, 8));
    SendMessageW(command_edit_, EM_SETCUEBANNER, TRUE, reinterpret_cast<LPARAM>(L"Optional launch command override, e.g. codex.exe or python wrapper"));

    orig_prompt_proc_ = reinterpret_cast<WNDPROC>(
        SetWindowLongPtrW(prompt_edit_, GWLP_WNDPROC, reinterpret_cast<LONG_PTR>(promptSubclass)));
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

    chat_display_ = CreateWindowExW(WS_EX_CLIENTEDGE, MSFTEDIT_CLASS, L"",
        WS_CHILD | WS_VISIBLE | ES_MULTILINE | ES_READONLY | ES_AUTOVSCROLL | WS_VSCROLL,
        0, 0, 0, 0, parent, reinterpret_cast<HMENU>(IDC_CHAT_DISPLAY), hInst, nullptr);
    SendMessageW(chat_display_, WM_SETFONT, reinterpret_cast<WPARAM>(font_mono_), TRUE);
    SendMessageW(chat_display_, EM_SETBKGNDCOLOR, 0, static_cast<LPARAM>(kEditBg));

    chat_hint_label_ = CreateWindowExW(0, L"STATIC", L"Chat  Enter sends. Shift+Enter adds a newline.",
        WS_CHILD | WS_VISIBLE,
        0, 0, 0, 0, parent, nullptr, hInst, nullptr);
    SendMessageW(chat_hint_label_, WM_SETFONT, reinterpret_cast<WPARAM>(font_ui_), TRUE);

    chat_input_ = CreateWindowExW(WS_EX_CLIENTEDGE, L"EDIT", L"",
        WS_CHILD | WS_VISIBLE | WS_TABSTOP | WS_VSCROLL |
        ES_MULTILINE | ES_AUTOVSCROLL | ES_WANTRETURN,
        0, 0, 0, 0, parent, reinterpret_cast<HMENU>(IDC_CHAT_INPUT), hInst, nullptr);
    enableDarkChrome(chat_input_);
    SendMessageW(chat_input_, WM_SETFONT, reinterpret_cast<WPARAM>(font_ui_), TRUE);
    SendMessageW(chat_input_, EM_SETMARGINS, EC_LEFTMARGIN | EC_RIGHTMARGIN, MAKELPARAM(8, 8));

    chat_send_ = CreateWindowExW(0, L"BUTTON", L"Send",
        WS_CHILD | WS_VISIBLE | BS_OWNERDRAW | WS_TABSTOP,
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
        WS_CHILD | WS_VISIBLE | CBS_DROPDOWNLIST | CBS_OWNERDRAWFIXED | CBS_HASSTRINGS | WS_TABSTOP,
        0, 0, 0, 0, parent, reinterpret_cast<HMENU>(IDC_TERMINAL_MODE), hInst, nullptr);
    enableDarkChrome(terminal_mode_combo_);
    SendMessageW(terminal_mode_combo_, WM_SETFONT, reinterpret_cast<WPARAM>(font_ui_), TRUE);
    ComboBox_AddString(terminal_mode_combo_, L"Raw");
    ComboBox_AddString(terminal_mode_combo_, L"Mixed");
    ComboBox_AddString(terminal_mode_combo_, L"Readable");
    ComboBox_SetCurSel(terminal_mode_combo_, 2);
    configureDropDownListCombo(terminal_mode_combo_);

    terminal_trace_check_ = CreateWindowExW(0, L"BUTTON", L"Show Trace",
        WS_CHILD | WS_VISIBLE | BS_AUTOCHECKBOX | WS_TABSTOP,
        0, 0, 0, 0, parent, reinterpret_cast<HMENU>(IDC_TERMINAL_TRACE), hInst, nullptr);
    SendMessageW(terminal_trace_check_, WM_SETFONT, reinterpret_cast<WPARAM>(font_ui_), TRUE);
    Button_SetCheck(terminal_trace_check_, terminal_show_low_signal_ ? BST_CHECKED : BST_UNCHECKED);

    terminal_view_.create(parent, hInst, IDC_TERMINAL_VIEW);
    terminal_view_.setUiFont(font_mono_);
    terminal_view_.setBoldFont(font_mono_bold_);
    terminal_view_.setInputSink([this](const std::string& text) {
        if (selected_terminal_agent_id_.empty()) {
            return;
        }
        sendRuntimeInput(selected_terminal_agent_id_, text, false);
    });

    terminal_rich_ = CreateWindowExW(WS_EX_CLIENTEDGE, MSFTEDIT_CLASS, L"",
        WS_CHILD | WS_VISIBLE | ES_MULTILINE | ES_READONLY | ES_AUTOVSCROLL | WS_VSCROLL,
        0, 0, 0, 0, parent, reinterpret_cast<HMENU>(IDC_TERMINAL_RICH), hInst, nullptr);
    SendMessageW(terminal_rich_, WM_SETFONT, reinterpret_cast<WPARAM>(font_mono_), TRUE);
    SendMessageW(terminal_rich_, EM_SETBKGNDCOLOR, 0, static_cast<LPARAM>(kEditBg));

    terminal_hint_label_ = CreateWindowExW(0, L"STATIC", L"Selected Agent Input  Enter sends. Shift+Enter adds a newline.",
        WS_CHILD | WS_VISIBLE,
        0, 0, 0, 0, parent, nullptr, hInst, nullptr);
    SendMessageW(terminal_hint_label_, WM_SETFONT, reinterpret_cast<WPARAM>(font_ui_), TRUE);

    terminal_input_ = CreateWindowExW(WS_EX_CLIENTEDGE, L"EDIT", L"",
        WS_CHILD | WS_VISIBLE | WS_TABSTOP | WS_VSCROLL |
        ES_MULTILINE | ES_AUTOVSCROLL | ES_WANTRETURN,
        0, 0, 0, 0, parent, reinterpret_cast<HMENU>(IDC_TERMINAL_INPUT), hInst, nullptr);
    enableDarkChrome(terminal_input_);
    SendMessageW(terminal_input_, WM_SETFONT, reinterpret_cast<WPARAM>(font_ui_), TRUE);
    SendMessageW(terminal_input_, EM_SETMARGINS, EC_LEFTMARGIN | EC_RIGHTMARGIN, MAKELPARAM(8, 8));

    terminal_send_ = CreateWindowExW(0, L"BUTTON", L"Send",
        WS_CHILD | WS_VISIBLE | BS_OWNERDRAW | WS_TABSTOP,
        0, 0, 0, 0, parent, reinterpret_cast<HMENU>(IDC_TERMINAL_SEND), hInst, nullptr);
    SendMessageW(terminal_send_, WM_SETFONT, reinterpret_cast<WPARAM>(font_bold_), TRUE);

    summary_text_ = CreateWindowExW(WS_EX_CLIENTEDGE, MSFTEDIT_CLASS, L"",
        WS_CHILD | WS_VISIBLE | ES_MULTILINE | ES_READONLY | ES_AUTOVSCROLL | WS_VSCROLL,
        0, 0, 0, 0, parent, reinterpret_cast<HMENU>(IDC_SUMMARY_TEXT), hInst, nullptr);
    enableDarkChrome(summary_text_);
    SendMessageW(summary_text_, WM_SETFONT, reinterpret_cast<WPARAM>(font_mono_), TRUE);
    SendMessageW(summary_text_, EM_SETBKGNDCOLOR, 0, static_cast<LPARAM>(kEditBg));

    orig_chat_proc_ = reinterpret_cast<WNDPROC>(
        SetWindowLongPtrW(chat_input_, GWLP_WNDPROC, reinterpret_cast<LONG_PTR>(chatSubclass)));
    orig_terminal_proc_ = reinterpret_cast<WNDPROC>(
        SetWindowLongPtrW(terminal_input_, GWLP_WNDPROC, reinterpret_cast<LONG_PTR>(terminalSubclass)));

    clearRich(summary_text_);
    richAppend(summary_text_, L"Summary\r\n", kAccent, true);
    richAppend(summary_text_, L"Waiting for the current team run to finish.\r\n", kDimText, false);
    finishRich(summary_text_);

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

void AppWindow::paintSidebarArt(HDC hdc, const RECT& rc) const {
    int width = std::max<int>(1, static_cast<int>(rc.right - rc.left));
    int height = std::max<int>(1, static_cast<int>(rc.bottom - rc.top));
    HDC mem = CreateCompatibleDC(hdc);
    HBITMAP bitmap = CreateCompatibleBitmap(hdc, width, height);
    HGDIOBJ old_bitmap = SelectObject(mem, bitmap);

    auto fill_rect = [&](int left, int top, int right, int bottom, COLORREF color) {
        RECT box{ left, top, right, bottom };
        HBRUSH brush = CreateSolidBrush(color);
        FillRect(mem, &box, brush);
        DeleteObject(brush);
    };
    auto draw_block = [&](int ox, int oy, int cell, int gx, int gy, int gw, int gh, COLORREF color) {
        fill_rect(
            ox + gx * cell,
            oy + gy * cell,
            ox + (gx + gw) * cell,
            oy + (gy + gh) * cell,
            color);
    };

    fill_rect(0, 0, width, height, RGB(8, 8, 14));
    for (int y = 0; y < height; y += 4) {
        int tint = 10 + (y * 18 / std::max(1, height));
        fill_rect(0, y, width, std::min(height, y + 4), RGB(12, tint, 24));
    }
    for (int star = 0; star < 14; ++star) {
        int sx = 8 + ((star * 17) % std::max(12, width - 10));
        int sy = 12 + ((star * 29) % std::max(18, height - 18));
        COLORREF color = (star % 2 == 0) ? RGB(255, 232, 138) : RGB(135, 244, 255);
        fill_rect(sx, sy, std::min(width, sx + 2), std::min(height, sy + 2), color);
    }

    std::string erasmus_status = derivedVisibleStatus("erasmus");
    std::string fenrus_status = derivedVisibleStatus("fenrus");
    int frame = static_cast<int>((sidebar_art_frame_ / 18ULL) % 3ULL);
    RECT stage{ 8, 8, std::max(24, width - 8), std::max(24, height - 8) };
    fill_rect(stage.left, stage.top, stage.right, stage.bottom, RGB(12, 12, 18));
    fill_rect(stage.left, stage.top, stage.right, stage.top + 2, RGB(54, 54, 72));
    fill_rect(stage.left, stage.bottom - 2, stage.right, stage.bottom, RGB(44, 44, 58));
    fill_rect(stage.left, stage.top, stage.left + 2, stage.bottom, RGB(38, 38, 52));
    fill_rect(stage.right - 2, stage.top, stage.right, stage.bottom, RGB(38, 38, 52));

    int floor_y = stage.bottom - 24;
    fill_rect(stage.left + 6, floor_y, stage.right - 6, floor_y + 8, RGB(48, 34, 22));
    fill_rect(stage.left + 6, floor_y + 8, stage.right - 6, stage.bottom - 6, RGB(24, 20, 16));

    RECT erasmus_box{ stage.left + 8, stage.top + 18, stage.left + width / 2 + 12, stage.bottom - 12 };
    RECT fenrus_box{ std::max(stage.left + width / 2 - 18, erasmus_box.right - 12), stage.top + 18, stage.right - 8, stage.bottom - 12 };

    auto draw_erasmus = [&](const RECT& box) {
        int cell = 3;
        int cx = box.left + 58;
        int base_y = floor_y - 3;
        auto put = [&](int px, int py, COLORREF color) {
            int sx = cx + px * cell;
            int sy = base_y - (py + 1) * cell;
            fill_rect(sx, sy, sx + cell, sy + cell, color);
        };
        auto put_r = [&](int px1, int px2, int py, COLORREF color) {
            for (int px = px1; px <= px2; ++px) {
                put(px, py, color);
            }
        };

        COLORREF bk = RGB(6, 6, 10);
        COLORREF chair_dark = RGB(78, 34, 18);
        COLORREF chair = RGB(112, 58, 28);
        COLORREF chair_light = RGB(160, 98, 52);
        COLORREF robe_dark = RGB(48, 26, 74);
        COLORREF robe = RGB(98, 56, 128);
        COLORREF robe_light = RGB(176, 130, 210);
        COLORREF hat_dark = robe_dark;
        COLORREF hat = robe;
        COLORREF hat_light = robe_light;
        COLORREF band = RGB(246, 210, 86);
        COLORREF skin = RGB(246, 212, 172);
        COLORREF eyebrow = RGB(214, 214, 220);
        COLORREF beard_dark = RGB(170, 176, 194);
        COLORREF beard = RGB(236, 240, 246);
        COLORREF beard_light = RGB(252, 252, 255);
        COLORREF tea = RGB(255, 224, 110);
        COLORREF steam = RGB(210, 248, 255);
        COLORREF bubble = RGB(176, 236, 255);
        COLORREF spark = RGB(255, 132, 228);

        put_r(-9, 9, 0, chair_dark);
        put_r(-8, 8, 1, chair);
        put_r(-7, 7, 2, chair_light);
        for (int py = 3; py <= 9; ++py) {
            put_r(-10, -8, py, chair_dark);
            put_r(8, 10, py, chair_dark);
        }
        put_r(-7, -5, 8, chair);
        put_r(5, 7, 8, chair);
        put_r(-6, 6, 9, chair_light);
        put_r(-5, 5, 10, chair_light);

        put(2, 22, bk);
        put(1, 21, bk); put(2, 21, hat_dark); put(3, 21, bk);
        put_r(0, 4, 20, bk); put(1, 20, hat_dark); put(2, 20, hat); put(3, 20, hat_dark);
        put_r(-1, 5, 19, bk); put_r(0, 4, 19, hat_dark); put(2, 19, hat_light);
        put_r(-2, 6, 18, bk); put_r(-1, 5, 18, hat); put(2, 18, hat_light);
        put_r(-3, 7, 17, bk); put_r(-2, 6, 17, hat); put(1, 17, hat_light); put(2, 17, hat_light);
        put_r(-4, 8, 16, bk); put_r(-3, 7, 16, hat); put(1, 16, hat_light); put(2, 16, hat_light);
        put_r(-5, 9, 15, bk); put(-5, 15, hat_dark); put_r(-4, 8, 15, hat); put_r(1, 2, 15, hat_light); put(9, 15, hat_dark);
        put_r(-6, 8, 14, bk); put(-6, 14, hat_dark); put_r(-5, 7, 14, hat); put_r(0, 2, 14, hat_light); put(8, 14, hat_dark);
        put_r(-7, 8, 13, bk); put_r(-5, 6, 13, band);
        put_r(-6, 7, 12, bk); put(-5, 12, beard_dark); put(-4, 12, beard); put(4, 12, beard); put(5, 12, beard_dark);

        put_r(-4, 5, 11, bk); put_r(-3, 4, 11, skin);
        put(0, 11, eyebrow); put(1, 11, bk); put(3, 11, eyebrow); put(4, 11, bk);
        put_r(-4, 5, 10, bk); put_r(-3, 4, 10, skin); put(2, 10, bk); put(5, 10, skin);
        put_r(-5, 6, 9, bk); put(-4, 9, beard_dark); put(-3, 9, beard); put(-2, 9, beard);
        put(-1, 9, beard_light); put(0, 9, beard_light); put(1, 9, skin); put(2, 9, skin);
        put(3, 9, beard_light); put(4, 9, beard); put(5, 9, beard_dark); put(6, 9, skin);
        put_r(-5, 6, 8, bk); put(-4, 8, beard_dark); put(-3, 8, beard); put(-2, 8, beard);
        put_r(-1, 2, 8, beard_light); put(3, 8, beard); put(4, 8, beard); put(5, 8, beard_dark);
        put_r(-5, 5, 7, bk); put(-4, 7, beard_dark); put_r(-3, 2, 7, beard); put(-1, 7, beard_light); put(0, 7, beard_light); put(1, 7, beard_light); put(3, 7, beard_dark);
        put_r(-4, 4, 6, bk); put(-3, 6, beard_dark); put_r(-2, 1, 6, beard); put(0, 6, beard_light); put(2, 6, beard_dark);
        put_r(-3, 3, 5, bk); put(-1, 5, beard); put(0, 5, beard_light); put(1, 5, beard_dark);
        put_r(-5, 5, 4, robe_dark); put_r(-4, 4, 4, robe); put_r(0, 1, 4, robe_light);
        put_r(-6, 5, 3, robe_dark); put_r(-5, 4, 3, robe); put_r(0, 1, 3, robe_light);
        put_r(-7, 6, 2, robe_dark); put_r(-6, 5, 2, robe); put_r(0, 1, 2, robe_light);
        put_r(-7, 6, 1, robe_dark); put_r(-6, 5, 1, robe); put_r(0, 1, 1, robe_light);
        put_r(-8, 7, 0, bk); put_r(-7, 6, 0, robe_dark);
        put(-3, -1, bk); put(-2, -1, bk); put(3, -1, bk); put(4, -1, bk);

        put(-8, 5, skin); put(-7, 5, skin);
        put(7, 5, skin); put(8, 5, skin);
        bool tea_pose = true;
        bool bubble_pose = (erasmus_status == "awaiting_review");
        bool spark_pose = (erasmus_status == "planning" || erasmus_status == "reviewing");
        if (spark_pose) {
            tea_pose = false;
        }
        if (bubble_pose) {
            tea_pose = false;
            spark_pose = false;
        }

        if (tea_pose) {
            put(9, 5, tea); put(10, 5, tea); put(11, 5, RGB(240, 236, 228));
            put(10, 6, tea); put(11, 6, RGB(255, 246, 190));
            put(10, 8, steam); put(11, 9, steam);
        } else if (bubble_pose) {
            put(9, 10, bubble); put(10, 11, bubble); put(11, 12, bubble);
            put(12, 13, bubble); put(10, 9, bubble); put(12, 11, steam);
        } else {
            put(9, 5, spark); put(10, 6, RGB(255, 244, 120));
            put(11, 7, spark); put(12, 6, RGB(255, 244, 120));
            put(11, 5, spark); put(10, 4, spark);
        }
    };

    auto draw_fenrus = [&](const RECT& box) {
        int cell = 2;
        int cx = box.left + 32;
        int base_y = floor_y - 3;
        auto put = [&](int px, int py, COLORREF color) {
            int sx = cx + px * cell;
            int sy = base_y - (py + 1) * cell;
            fill_rect(sx, sy, sx + cell, sy + cell, color);
        };
        auto put_r = [&](int px1, int px2, int py, COLORREF color) {
            for (int px = px1; px <= px2; ++px) {
                put(px, py, color);
            }
        };

        bool holding_book = (fenrus_status == "reviewing" || fenrus_status == "planning");
        bool holding_cheese = (!holding_book && fenrus_status == "supervising");
        bool casting = !holding_book && !holding_cheese;

        COLORREF bk = RGB(0, 0, 0);
        COLORREF db = RGB(25, 35, 90);
        COLORREF bl = RGB(50, 65, 150);
        COLORREF lb = RGB(80, 105, 195);
        COLORREF ys = RGB(255, 255, 80);
        COLORREF gr = RGB(145, 135, 125);
        COLORREF gl = RGB(185, 175, 165);
        COLORREF gw = RGB(210, 200, 190);
        COLORREF gd = RGB(90, 80, 75);
        COLORREF pk = RGB(225, 150, 150);
        COLORREF pd = RGB(190, 120, 120);
        COLORREF ey = RGB(15, 15, 15);
        COLORREF es = RGB(255, 255, 255);
        COLORREF wh = RGB(160, 150, 145);
        COLORREF tl = RGB(175, 155, 145);
        COLORREF gb = RGB(200, 170, 40);
        COLORREF page = RGB(238, 232, 198);
        COLORREF book = RGB(88, 48, 18);
        COLORREF book_clasp = RGB(212, 176, 72);
        COLORREF cheese_dark = RGB(185, 145, 20);
        COLORREF cheese = RGB(250, 205, 40);
        COLORREF cheese_light = RGB(255, 230, 90);
        COLORREF cheese_hole = RGB(210, 165, 15);
        COLORREF magic = RGB(160, 96, 220);

        put(0, 25, bk);
        put(-1, 24, bk); put(0, 24, db); put(1, 24, bk);
        put_r(-2, 2, 23, bk); put(-1, 23, bl); put(0, 23, ys); put(1, 23, bl);
        put_r(-3, 3, 22, bk); put_r(-2, 2, 22, bl); put(0, 22, lb);
        put_r(-4, 4, 21, bk); put_r(-3, 3, 21, bl); put(0, 21, lb);
        put_r(-4, 4, 20, bk); put(-4, 20, db); put_r(-3, 3, 20, bl); put(0, 20, lb); put(-1, 20, lb);
        put_r(-4, 4, 19, bk); put(-4, 19, db); put_r(-3, 3, 19, bl); put(0, 19, lb); put(-1, 19, lb);
        put_r(-5, 5, 18, bk); put(-5, 18, db); put_r(-4, 4, 18, bl); put(0, 18, lb); put(-1, 18, lb); put(5, 18, db);
        put(-6, 18, bk); put(6, 18, bk);
        put_r(-6, 6, 17, bk); put(-6, 17, db); put_r(-5, 5, 17, bl); put(6, 17, db);
        put(-7, 17, bk); put(-6, 17, pk); put(-5, 17, pd);
        put(5, 17, pd); put(6, 17, pk); put(7, 17, bk);

        put_r(-5, 5, 16, bk); put_r(-4, 4, 16, gr); put_r(-2, 2, 16, gl);
        put_r(-5, 5, 15, bk); put(-4, 15, gr);
        put(-3, 15, gl); put(-2, 15, gl); put(-1, 15, ey); put(0, 15, es);
        put(1, 15, gl); put(2, 15, gl); put(3, 15, ey); put(4, 15, es);
        put(-6, 14, wh); put_r(-5, 5, 14, bk); put(-4, 14, gr); put(-3, 14, gl);
        put(-2, 14, gr); put_r(-1, 1, 14, gl); put_r(0, 1, 14, gw);
        put(2, 14, gr); put(3, 14, gl); put(4, 14, gr); put(6, 14, wh);
        put(-7, 13, wh); put(-6, 13, wh);
        put_r(-5, 5, 13, bk); put(-4, 13, gr); put(-3, 13, gl);
        put_r(-2, 2, 13, gw); put(0, 13, pk); put(1, 13, pk);
        put(3, 13, gw); put(4, 13, gr); put(6, 13, wh); put(7, 13, wh);
        put_r(-5, 5, 12, bk); put(-4, 12, bk);
        put(-3, 12, gr); put(-2, 12, gr); put_r(-1, 1, 12, gw);
        put(0, 12, gd); put(1, 12, gd); put(2, 12, gw); put(3, 12, gr);
        put(4, 12, bk); put(5, 12, bk);

        put_r(-5, 5, 11, bk); put(-5, 11, db); put_r(-4, 4, 11, bl); put(0, 11, lb); put(-1, 11, lb); put(5, 11, db);
        put_r(-6, 6, 10, bk); put(-6, 10, db); put_r(-5, 5, 10, bl); put(0, 10, lb); put(-1, 10, lb); put(6, 10, db);
        put_r(-6, 6, 9, bk); put(-6, 9, db); put_r(-5, 5, 9, bl); put(0, 9, lb); put(-1, 9, lb); put(6, 9, db);
        put_r(-6, 6, 8, bk); put(-6, 8, db); put_r(-5, 5, 8, gb); put(0, 8, ys); put(-1, 8, ys); put(6, 8, db);
        put_r(-7, 7, 7, bk); put(-7, 7, db); put_r(-6, 6, 7, bl); put(0, 7, lb); put(-1, 7, lb); put(7, 7, db);
        put_r(-7, 7, 6, bk); put(-7, 6, db); put_r(-6, 6, 6, bl); put(0, 6, lb); put(-1, 6, lb); put(7, 6, db);
        put_r(-8, 8, 5, bk); put(-8, 5, db); put_r(-7, 7, 5, bl); put(0, 5, lb); put(-1, 5, lb); put(8, 5, db);
        put_r(-8, 8, 4, bk); put(-8, 4, db); put_r(-7, 7, 4, bl); put(0, 4, lb); put(-1, 4, lb); put(8, 4, db);
        put_r(-8, 8, 3, bk); put(-8, 3, db); put_r(-7, 7, 3, bl); put(0, 3, lb); put(-1, 3, lb); put(8, 3, db);
        put_r(-8, 8, 2, bk); put_r(-7, 7, 2, db);
        put_r(-4, -3, 1, bk); put(-3, 1, gr); put(-4, 1, gr);
        put_r(3, 4, 1, bk); put(3, 1, gr); put(4, 1, gr);
        put_r(-4, -3, 0, bk); put_r(3, 4, 0, bk);

        put(-8, 10, bk); put(-7, 10, bl); put(-6, 10, bk);
        put(-9, 9, bk); put(-8, 9, bl); put(-7, 9, db);
        put(-9, 8, bk); put(-8, 8, bl); put(-7, 8, db);
        put(-9, 7, bk); put(-8, 7, gl); put(-7, 7, gr);

        if (casting) {
            put(6, 10, bk); put(7, 10, bl); put(8, 10, bk);
            put(7, 11, bk); put(8, 11, bl); put(9, 11, bk);
            put(7, 12, bk); put(8, 12, bl); put(9, 12, bk);
            put(7, 13, bk); put(8, 13, gl); put(9, 13, gr);
        } else {
            put(6, 10, bk); put(7, 10, bl); put(8, 10, bk);
            put(7, 9, db); put(8, 9, bl); put(9, 9, bk);
            put(7, 8, db); put(8, 8, bl); put(9, 8, bk);
            put(7, 7, gr); put(8, 7, gl); put(9, 7, bk);
        }

        if (holding_book) {
            put(10, 10, book); put(11, 10, book); put(12, 10, book);
            put(10, 9, page); put(11, 9, page); put(12, 9, book_clasp);
            put(10, 8, page); put(11, 8, page); put(12, 8, book);
            put(9, 9, book); put(9, 8, book);
        } else if (holding_cheese) {
            put(10, 8, cheese_light); put(11, 8, cheese); put(12, 8, cheese_light);
            put(10, 7, cheese_dark); put(11, 7, cheese_hole); put(12, 7, cheese);
            put(11, 6, cheese_dark);
        } else {
            put(10, 13, magic); put(11, 14, ys); put(12, 13, magic);
            put(11, 12, ys); put(10, 12, magic); put(12, 12, magic);
        }

        put(-9, 3, bk); put(-8, 3, tl);
        put(-10, 4, bk); put(-9, 4, tl);
        put(-11, 5, bk); put(-10, 5, tl);
        put(-11, 6, tl); put(-10, 6, bk);
        put(-11, 7, bk); put(-10, 7, tl);
    };

    draw_erasmus(erasmus_box);
    draw_fenrus(fenrus_box);

    auto draw_bubble = [&](const RECT& anchor, bool left_side, COLORREF accent, const std::wstring& text) {
        RECT bubble{};
        if (left_side) {
            bubble.left = std::max(stage.left + 10, anchor.left + 4);
            bubble.right = std::min(stage.right - 18, bubble.left + 116);
        } else {
            bubble.right = std::min(stage.right - 10, anchor.right - 2);
            bubble.left = std::max(stage.left + 18, bubble.right - 120);
        }
        bubble.top = stage.top + 10;
        int bubble_width = static_cast<int>(bubble.right - bubble.left);
        RECT measure{ 0, 0, std::max(24, bubble_width - 12), 0 };
        DrawTextW(mem, text.c_str(), -1, &measure, DT_CENTER | DT_WORDBREAK | DT_CALCRECT | DT_NOPREFIX);
        int text_h = std::max(16, static_cast<int>(measure.bottom - measure.top));
        int bubble_h = std::clamp(text_h + 12, 28, 54);
        bubble.bottom = bubble.top + bubble_h;
        fill_rect(bubble.left, bubble.top, bubble.right, bubble.bottom, RGB(18, 18, 24));
        fill_rect(bubble.left, bubble.top, bubble.right, bubble.top + 2, accent);
        fill_rect(bubble.left, bubble.bottom - 2, bubble.right, bubble.bottom, RGB(42, 42, 56));
        fill_rect(bubble.left, bubble.top, bubble.left + 2, bubble.bottom, RGB(42, 42, 56));
        fill_rect(bubble.right - 2, bubble.top, bubble.right, bubble.bottom, RGB(42, 42, 56));
        if (left_side) {
            fill_rect(bubble.left + 16, bubble.bottom, bubble.left + 24, bubble.bottom + 6, accent);
        } else {
            fill_rect(bubble.right - 24, bubble.bottom, bubble.right - 16, bubble.bottom + 6, accent);
        }
        SetBkMode(mem, TRANSPARENT);
        SetTextColor(mem, RGB(240, 240, 240));
        RECT text_rc{ bubble.left + 6, bubble.top + 6, bubble.right - 6, bubble.bottom - 4 };
        DrawTextW(mem, text.c_str(), -1, &text_rc, DT_CENTER | DT_VCENTER | DT_WORDBREAK | DT_NOPREFIX);
    };

    unsigned long long bubble_cycle = (sidebar_art_frame_ / 16ULL) % 20ULL;
    if (bubble_cycle == 2ULL) {
        static const std::array<std::wstring, 3> jokes{
            L"Tea first, then transmute.",
            L"Riddle: what compiles thrice?",
            L"Bubbles expose weak logic."
        };
        draw_bubble(erasmus_box, true, kErasmusColor, jokes[(sidebar_art_frame_ / 24ULL) % jokes.size()]);
    } else if (bubble_cycle == 11ULL) {
        static const std::array<std::wstring, 3> jokes{
            L"Cheese counts as research.",
            L"Verify twice, whiskers once.",
            L"Riddle me the flaky test."
        };
        draw_bubble(fenrus_box, false, kFenrusColor, jokes[(sidebar_art_frame_ / 24ULL) % jokes.size()]);
    }

    BitBlt(hdc, rc.left, rc.top, width, height, mem, 0, 0, SRCCOPY);
    SelectObject(mem, old_bitmap);
    DeleteObject(bitmap);
    DeleteDC(mem);
}

void AppWindow::setStatusText(int part, const std::wstring& text) {
    switch (part) {
    case 0:
        if (status_primary_) SetWindowTextW(status_primary_, text.c_str());
        break;
    case 1:
        if (status_agents_) SetWindowTextW(status_agents_, text.c_str());
        break;
    case 2:
        if (status_meta_) SetWindowTextW(status_meta_, text.c_str());
        break;
    default:
        break;
    }
}

void AppWindow::refreshSessionTitleUi() {
    std::wstring session_title = session_title_.empty()
        ? defaultSessionTitleLabel()
        : ellipsizeWide(utf8ToWideLocal(session_title_), 96);
    if (session_title_label_) {
        SetWindowTextW(session_title_label_, session_title.c_str());
    }

    std::wstring caption = defaultWindowCaption();
    if (!session_title_.empty()) {
        caption = ellipsizeWide(utf8ToWideLocal(session_title_), 72) + L" - Wizard Erasmus";
    }
    if (hwnd_) {
        SetWindowTextW(hwnd_, caption.c_str());
    }
}

void AppWindow::startProjectScan(const std::string& reason) {
    if (target_project_path_.empty()) {
        project_scan_status_ = "idle";
        return;
    }

    if (project_scan_thread_.joinable()) {
        // Bump the generation so the old thread's result is discarded, then
        // detach instead of join — the old scan may block for its full timeout
        // (up to 15 seconds) and joining here freezes the message pump.
        ++project_scan_generation_;
        project_scan_thread_.detach();
    }

    std::filesystem::path repo_root = resolveRepoRoot();
    std::filesystem::path scanner_script = repo_root / "src" / "team_app" / "project_scanner.py";
    if (repo_root.empty() || !std::filesystem::exists(scanner_script)) {
        project_scan_status_ = "error";
        project_scan_error_ = "project scanner script not found";
        addChatLine(L"System", L"Project indexing failed: " + toWide(project_scan_error_), kErrorColor);
        return;
    }

    project_scan_status_ = "running";
    project_scan_error_.clear();
    unsigned long long project_scan_generation = ++project_scan_generation_;
    HWND notify = hwnd_;
    std::string project_path = target_project_path_;
    std::string scanner_path = scanner_script.string();
    std::string repo_cwd = repo_root.string();
    unsigned long long scan_timeout_ms = envUnsignedLongLongOrDefault(
        "WIZARD_TEAM_APP_PROJECT_SCAN_TIMEOUT_MS",
        static_cast<unsigned long long>(kProjectScanTimeoutMs));

    if (!reason.empty()) {
        addChatLine(L"System", L"Retrying project indexing automatically.", kDimText);
    }

    project_scan_thread_ = std::thread([this, notify, project_path, scanner_path, repo_cwd, project_scan_generation, scan_timeout_ms]() {
        json input;
        input["action"] = "scan";
        input["project_path"] = project_path;
        auto scan = agents_.runPythonScript(scanner_path, input.dump(), static_cast<int>(scan_timeout_ms), repo_cwd);
        if (shutting_down_ || project_scan_generation != project_scan_generation_.load()) {
            return;
        }
        auto summary = std::make_unique<ProjectScanResult>();
        summary->generation = project_scan_generation;
        if (!scan.success) {
            if (scan.timed_out) {
                summary->error = "project scan timed out";
            } else if (!scan.stderr_output.empty()) {
                summary->error = tailExcerpt(normalizeWhitespace(scan.stderr_output), 240);
            } else if (scan.exit_code >= 0) {
                summary->error = "project scan exited with code " + std::to_string(scan.exit_code);
            } else {
                summary->error = "project scan failed to launch";
            }
        } else {
            try {
                auto parsed = json::parse(scan.json_output);
                json payload = parsed;
                std::string status = parsed.value("status", std::string{});
                if (status == "error") {
                    summary->error = parsed.value("msg", std::string{});
                    if (summary->error.empty()) {
                        summary->error = parsed.value("error", std::string{});
                    }
                    if (summary->error.empty()) {
                        summary->error = "project scan returned an error";
                    }
                } else if (status == "ok" && parsed.contains("data") && parsed["data"].is_object()) {
                    payload = parsed["data"];
                } else if (parsed.contains("ok") && parsed["ok"].is_boolean()) {
                    if (!parsed.value("ok", false)) {
                        if (parsed.contains("error") && parsed["error"].is_object()) {
                            summary->error = parsed["error"].value("message", std::string{});
                        }
                        if (summary->error.empty()) {
                            summary->error = "project scan returned an error";
                        }
                    } else if (parsed.contains("data") && parsed["data"].is_object()) {
                        payload = parsed["data"];
                    }
                }
                if (summary->error.empty()) {
                    if (!payload.contains("structure_summary") || !payload["structure_summary"].is_string()) {
                        summary->error = "project scan returned no structure summary";
                        if (!payload.empty()) {
                            summary->error += " | payload=" + tailExcerpt(normalizeWhitespace(payload.dump()), 180);
                        }
                    } else {
                        summary->ok = true;
                        summary->summary = payload["structure_summary"].get<std::string>();
                    }
                }
            } catch (const std::exception&) {
                summary->error = "project scan returned invalid JSON";
                std::string stdout_excerpt = tailExcerpt(normalizeWhitespace(scan.json_output), 180);
                if (!stdout_excerpt.empty()) {
                    summary->error += " | stdout=" + stdout_excerpt;
                }
                if (!scan.stderr_output.empty()) {
                    summary->error += " | stderr=" + tailExcerpt(normalizeWhitespace(scan.stderr_output), 180);
                }
            }
        }
        if (notify && IsWindow(notify)) {
            PostMessageW(notify, WM_TEAM_CREATED, 0, reinterpret_cast<LPARAM>(summary.release()));
        }
    });
}

void AppWindow::refreshContentZOrder() {
    auto raise = [](HWND hwnd) {
        if (hwnd) {
            SetWindowPos(hwnd, HWND_TOP, 0, 0, 0, 0,
                SWP_NOMOVE | SWP_NOSIZE | SWP_NOACTIVATE | SWP_NOOWNERZORDER);
        }
    };

    raise(session_title_label_);
    raise(team_mode_label_);
    raise(team_mode_combo_);
    raise(launcher_label_);
    raise(launcher_combo_);
    raise(fenrus_label_);
    raise(fenrus_combo_);
    raise(danger_check_);
    raise(command_label_);
    raise(command_edit_);
    raise(sidebar_art_);
    raise(tree_view_);
    raise(tab_ctrl_);
    raise(chat_display_);
    raise(chat_hint_label_);
    raise(chat_input_);
    raise(chat_send_);

    raise(agent_tab_ctrl_);
    raise(terminal_meta_label_);
    raise(terminal_mode_combo_);
    raise(terminal_trace_check_);
    raise(terminal_view_.hwnd());
    raise(terminal_rich_);
    raise(terminal_hint_label_);
    raise(terminal_input_);
    raise(terminal_send_);

    raise(summary_text_);
    raise(status_bar_);
    raise(status_top_glow_);
    raise(status_divider_1_);
    raise(status_divider_2_);
    raise(status_primary_);
    raise(status_agents_);
    raise(status_meta_);
}

// ── Layout ─────────────────────────────────────────────────────────

void AppWindow::onSize(int w, int h) {
    if (w <= 0 || h <= 0) {
        return;
    }

    MoveWindow(session_title_label_, 12, 8, std::max(220, w - 24), 24, TRUE);
    MoveWindow(task_label_, 12, 38, 180, 20, TRUE);
    MoveWindow(task_hint_label_, std::max(220, w - 392), 38, 380, 20, TRUE);
    MoveWindow(prompt_edit_, 12, 60, std::max(200, w - 224), 68, TRUE);
    MoveWindow(restore_button_, w - 196, 60, 104, 68, TRUE);
    MoveWindow(go_button_, w - 84, 60, 72, 68, TRUE);
    MoveWindow(team_mode_label_, 12, 136, 120, 20, TRUE);
    MoveWindow(launcher_label_, 146, 136, 120, 20, TRUE);
    MoveWindow(fenrus_label_, 290, 136, 120, 20, TRUE);
    MoveWindow(command_label_, 566, 136, 190, 20, TRUE);
    moveDropDownListCombo(team_mode_combo_, 12, 158, 120, 32);
    moveDropDownListCombo(launcher_combo_, 146, 158, 130, 32);
    moveDropDownListCombo(fenrus_combo_, 290, 158, 130, 32);
    MoveWindow(danger_check_, 434, 160, 118, 28, TRUE);
    MoveWindow(command_edit_, 566, 158, std::max(120, w - 578), 32, TRUE);

    int content_top = kToolbarHeight;
    int content_h = h - kToolbarHeight - kStatusHeight;
    int right_x = kTreeWidth;
    int right_w = std::max(100, w - kTreeWidth);
    int tree_h = content_h;
    if (sidebar_art_) {
        int art_h = std::min(kSidebarArtHeight, std::max(112, content_h / 3));
        tree_h = std::max(96, content_h - art_h);
        MoveWindow(sidebar_art_, 0, content_top + tree_h, kTreeWidth, art_h, TRUE);
    }

    MoveWindow(tree_view_, 0, content_top, kTreeWidth, tree_h, TRUE);
    MoveWindow(tab_ctrl_, right_x, content_top, right_w, content_h, TRUE);

    RECT tab_rc{};
    GetClientRect(tab_ctrl_, &tab_rc);
    TabCtrl_AdjustRect(tab_ctrl_, FALSE, &tab_rc);
    int cx = right_x + tab_rc.left;
    int cy = content_top + tab_rc.top;
    int cw = tab_rc.right - tab_rc.left;
    int ch = tab_rc.bottom - tab_rc.top;
    int hint_h = 24;
    int input_h = 74;
    int send_w = 76;
    int terminal_header_h = 28;

    MoveWindow(chat_display_, cx, cy, cw, std::max(50, ch - input_h - hint_h - 10), TRUE);
    MoveWindow(chat_hint_label_, cx, cy + ch - input_h - hint_h - 6, std::max(80, cw - send_w - 6), hint_h, TRUE);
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
    MoveWindow(terminal_meta_label_, tcx, tcy + 2, std::max(120, tcw - 128), terminal_header_h, TRUE);
    MoveWindow(terminal_mode_combo_, tcx, tcy, 0, 0, TRUE);
    MoveWindow(terminal_trace_check_, tcx + std::max(120, tcw - 120), tcy + 4, 116, 22, TRUE);

    int terminal_body_y = tcy + terminal_header_h + 6;
    int terminal_body_h = std::max(50, tch - input_h - hint_h - terminal_header_h - 16);
    MoveWindow(terminal_view_.hwnd(), tcx, terminal_body_y, tcw, terminal_body_h, TRUE);
    MoveWindow(terminal_rich_, tcx, terminal_body_y, tcw, terminal_body_h, TRUE);
    MoveWindow(terminal_hint_label_, tcx, tcy + tch - input_h - hint_h - 6, std::max(80, tcw - send_w - 6), hint_h, TRUE);
    MoveWindow(terminal_input_, tcx, tcy + tch - input_h, std::max(50, tcw - send_w - 4), input_h, TRUE);
    MoveWindow(terminal_send_, tcx + tcw - send_w, tcy + tch - input_h, send_w, input_h, TRUE);

    MoveWindow(summary_text_, cx, cy, cw, ch, TRUE);
    int status_y = std::max(0, h - kStatusHeight);
    MoveWindow(status_bar_, 0, status_y, w, kStatusHeight, TRUE);
    MoveWindow(status_top_glow_, 0, status_y, w, 2, TRUE);
    MoveWindow(status_divider_1_, 330, status_y + 6, 1, std::max(8, kStatusHeight - 12), TRUE);
    MoveWindow(status_divider_2_, 570, status_y + 6, 1, std::max(8, kStatusHeight - 12), TRUE);
    MoveWindow(status_primary_, 12, status_y + 6, 306, kStatusHeight - 10, TRUE);
    MoveWindow(status_agents_, 344, status_y + 6, 214, kStatusHeight - 10, TRUE);
    MoveWindow(status_meta_, 584, status_y + 6, std::max(120, w - 596), kStatusHeight - 10, TRUE);
    SendMessageW(tab_ctrl_, TCM_SETITEMSIZE, 0, MAKELPARAM(144, 32));
    SendMessageW(agent_tab_ctrl_, TCM_SETITEMSIZE, 0, MAKELPARAM(132, 30));
    refreshContentZOrder();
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
    show(chat_hint_label_, chat);
    show(chat_input_, chat);
    show(chat_send_, chat);

    if (chat && chat_display_dirty_) {
        reloadChatDisplay();
        chat_display_dirty_ = false;
    }

    show(agent_tab_ctrl_, terminals);
    show(terminal_meta_label_, terminals);
    show(terminal_mode_combo_, false);
    show(terminal_trace_check_, terminals);
    show(terminal_view_.hwnd(), false);
    show(terminal_rich_, terminals);
    show(terminal_hint_label_, terminals);
    show(terminal_input_, terminals);
    show(terminal_send_, terminals);

    show(summary_text_, summary);

    if (summary) {
        ensureSummaryVisibleContent();
        if (summary_text_) {
            RedrawWindow(summary_text_, nullptr, nullptr,
                RDW_INVALIDATE | RDW_UPDATENOW | RDW_ERASE | RDW_FRAME);
        }
    }

    if (terminals) {
        syncTerminalTabs();
        updateTerminalSelection();
    }
    InvalidateRect(tab_ctrl_, nullptr, TRUE);
    InvalidateRect(agent_tab_ctrl_, nullptr, TRUE);
    InvalidateRect(status_bar_, nullptr, TRUE);
    refreshContentZOrder();
}

void AppWindow::refreshTerminalPresentationVisibility() {
    bool terminals = (current_tab_ == 1);
    ShowWindow(terminal_meta_label_, terminals ? SW_SHOW : SW_HIDE);
    ShowWindow(terminal_mode_combo_, SW_HIDE);
    ShowWindow(terminal_trace_check_, terminals ? SW_SHOW : SW_HIDE);
    ShowWindow(terminal_view_.hwnd(), SW_HIDE);
    ShowWindow(terminal_rich_, terminals ? SW_SHOW : SW_HIDE);
    refreshContentZOrder();
}

void AppWindow::setTerminalPresentationMode(TerminalPresentationMode mode) {
    (void)mode;
    terminal_mode_ = TerminalPresentationMode::Readable;
    if (terminal_mode_combo_) {
        if (ComboBox_GetCurSel(terminal_mode_combo_) != 2) {
            ComboBox_SetCurSel(terminal_mode_combo_, 2);
        }
    }
    RECT rc{};
    GetClientRect(hwnd_, &rc);
    onSize(rc.right - rc.left, rc.bottom - rc.top);
    renderSelectedTerminalReadable();
    refreshTerminalPresentationVisibility();
}

void AppWindow::syncTerminalTabs() {
    terminal_tab_order_.clear();
    TabCtrl_DeleteAllItems(agent_tab_ctrl_);

    std::vector<const TreeAgent*> flat;
    flattenTreeAgents(tree_agents_, flat);

    for (size_t i = 0; i < flat.size(); ++i) {
        const auto& agent = *flat[i];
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
    terminal_last_rendered_size_ = 0;  // force re-render on agent change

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
        proc = latestProcessForAgent(selected_terminal_agent_id_);
        auto it = std::find(terminal_tab_order_.begin(), terminal_tab_order_.end(), selected_terminal_agent_id_);
        if (it != terminal_tab_order_.end()) {
            suppress_terminal_tab_selection_ = true;
            TabCtrl_SetCurSel(agent_tab_ctrl_, static_cast<int>(std::distance(terminal_tab_order_.begin(), it)));
            suppress_terminal_tab_selection_ = false;
        }
    }

    terminal_view_.setBuffer(proc ? &proc->terminal : nullptr);
    terminal_view_.invalidate();
    if (terminal_meta_label_) {
        SetWindowTextW(terminal_meta_label_, buildTerminalMetaText(selected_terminal_agent_id_).c_str());
    }
    renderSelectedTerminalReadable();
    refreshTerminalPresentationVisibility();
    EnableWindow(terminal_mode_combo_, !selected_terminal_agent_id_.empty());
    EnableWindow(terminal_trace_check_, !selected_terminal_agent_id_.empty());
    EnableWindow(terminal_input_, !selected_terminal_agent_id_.empty());
    EnableWindow(terminal_send_, !selected_terminal_agent_id_.empty());
    refreshContentZOrder();

    if (proc && proc->isInteractive() && terminal_view_.hwnd()) {
        short cols = static_cast<short>(std::max(40, terminal_view_.visibleCols()));
        short rows = static_cast<short>(std::max(10, terminal_view_.visibleRows()));
        resizeRuntimeSession(selected_terminal_agent_id_, cols, rows);
    }
}

void AppWindow::refreshDefaultLauncherUi() {
    suppress_profile_ui_sync_ = true;
    ComboBox_SetCurSel(team_mode_combo_, comboIndexForTeamRunMode(run_mode_));
    ComboBox_SetCurSel(launcher_combo_, comboIndexForPreset(default_profile_.preset));
    Button_SetCheck(danger_check_, default_profile_.dangerous_mode ? BST_CHECKED : BST_UNCHECKED);

    std::string command_line = default_profile_.command;
    if (!default_profile_.args.empty()) {
        if (!command_line.empty()) {
            command_line.push_back(' ');
        }
        command_line += default_profile_.args;
    }
    SetWindowTextW(command_edit_, toWide(command_line).c_str());
    suppress_profile_ui_sync_ = false;
    refreshFenrusLauncherUi();
}

LaunchProfile AppWindow::buildProfileFromToolbar(bool use_default) const {
    return buildProfileFromToolbarPreset(
        presetFromComboIndex(ComboBox_GetCurSel(launcher_combo_)),
        use_default);
}

void AppWindow::refreshFenrusLauncherUi() {
    if (!fenrus_combo_) {
        return;
    }
    ComboBox_SetCurSel(
        fenrus_combo_,
        fenrus_launcher_override_ ? comboIndexForPreset(*fenrus_launcher_override_) + 1 : 0);
}

LaunchProfile AppWindow::buildProfileFromToolbarPreset(LaunchPreset preset, bool use_default) const {
    LaunchProfile profile;
    profile.use_default = use_default;
    profile.preset = preset;
    // Codex uses ConPty (exec transport with per-prompt subprocesses).
    // ClaudeCode uses StreamJson (bidirectional JSON streaming: persistent process,
    // real-time output, session persistence).  Fallback: LegacyPipe for custom/Gemini.
    if (profile.preset == LaunchPreset::Codex) {
        profile.interactive_backend = SessionBackend::ConPty;
    } else if (profile.preset == LaunchPreset::ClaudeCode) {
        profile.interactive_backend = SessionBackend::StreamJson;
    } else {
        profile.interactive_backend = SessionBackend::LegacyPipe;
    }
    profile.dangerous_mode = Button_GetCheck(danger_check_) == BST_CHECKED;

    std::wstring raw_command = trimCopy(controlText(command_edit_));
    if (isExecPreset(profile.preset)) {
        profile.command = toUtf8(raw_command);
    } else {
        for (const auto& part : splitCommandLineWindows(raw_command)) {
            if (profile.command.empty()) {
                profile.command = toUtf8(part);
                continue;
            }
            if (!profile.args.empty()) {
                profile.args.push_back(' ');
            }
            profile.args += quoteCmdArg(toUtf8(part));
        }
    }

    if (profile.preset == LaunchPreset::CustomLegacy && profile.command.empty()) {
        profile.command = "cmd.exe";
    }
    return normalizeLaunchProfileForTeamApp(profile);
}

void AppWindow::setFenrusLauncherSelection(std::optional<LaunchPreset> preset,
                                           bool sync_with_shared_profile,
                                           bool announce) {
    bool changed = fenrus_launcher_override_ != preset ||
                   fenrus_launcher_sync_with_shared_profile_ != sync_with_shared_profile;
    fenrus_launcher_override_ = preset;
    fenrus_launcher_sync_with_shared_profile_ = sync_with_shared_profile;
    refreshFenrusLauncherUi();

    if (!preset) {
        agent_overrides_.erase("fenrus");
        if (auto* current = latestProcessForAgent("fenrus"); current && !current->isDone()) {
            current->applyLaunchProfile(profileForAgent("fenrus"));
        }
        if (announce && changed) {
            addChatLine(L"System",
                L"Fenrus launcher reset to Default and now follows the shared launcher.",
                kDimText);
        }
        return;
    }

    LaunchProfile profile = buildProfileFromToolbarPreset(*preset, false);
    agent_overrides_["fenrus"] = profile;
    if (auto* current = latestProcessForAgent("fenrus"); current && !current->isDone()) {
        current->applyLaunchProfile(profile);
    }
    if (announce && changed) {
        addChatLine(L"System",
            L"Fenrus launcher set to " + toWide(launchPresetName(*preset)) + L".",
            kDimText);
    }
}

void AppWindow::syncManagedFenrusLauncherOverride() {
    if (!fenrus_launcher_sync_with_shared_profile_ || !fenrus_launcher_override_) {
        return;
    }
    LaunchProfile profile = buildProfileFromToolbarPreset(*fenrus_launcher_override_, false);
    agent_overrides_["fenrus"] = profile;
    if (auto* current = latestProcessForAgent("fenrus"); current && !current->isDone()) {
        current->applyLaunchProfile(profile);
    }
}

LaunchProfile AppWindow::profileForAgent(const std::string& agent_id) const {
    auto it = agent_overrides_.find(agent_id);
    if (it != agent_overrides_.end() && !it->second.use_default) {
        if (it->second.follow_default_launcher) {
            return mergedLaunchProfileWithDefaultLauncher(default_profile_, it->second);
        }
        return it->second;
    }
    if (isEranaId(agent_id)) {
        return eranaLaunchProfile();
    }
    LaunchProfile profile = default_profile_;
    profile.use_default = true;
    return profile;
}

void AppWindow::syncOverridesWithDefaultLauncher(const LaunchProfile& previous_default) {
    for (auto& [agent_id, profile] : agent_overrides_) {
        if (shouldFollowDefaultLauncherHeuristic(agent_id, profile, previous_default)) {
            profile.follow_default_launcher = true;
        }
    }
}

void AppWindow::handleSharedLauncherChange(const LaunchProfile& previous_default) {
    syncOverridesWithDefaultLauncher(previous_default);
    if (!launchProfileSharesLauncherIdentity(previous_default, default_profile_) ||
        previous_default.model != default_profile_.model) {
        resumePendingAgentPrompts(L"Launcher change", false);
    }
}

void AppWindow::applyProfileToAgent(const std::string& agent_id, const LaunchProfile& profile, bool use_default) {
    if (agent_id.empty()) {
        return;
    }
    if (use_default) {
        agent_overrides_.erase(agent_id);
        if (agent_id == "fenrus") {
            fenrus_launcher_override_.reset();
            fenrus_launcher_sync_with_shared_profile_ = false;
            refreshFenrusLauncherUi();
        }
        if (auto* current = latestProcessForAgent(agent_id); current && !current->isDone()) {
            current->applyLaunchProfile(profileForAgent(agent_id));
        }
        addChatLine(L"System", L"Agent launcher reset to inherit the shared default for " + displayNameForAgentId(agent_id) + L".", kDimText);
        return;
    }

    LaunchProfile resolved = profile;
    resolved.use_default = false;
    if (resolved.follow_default_launcher) {
        resolved.model = normalizeModelForPreset(resolved.model, default_profile_.preset);
    }
    agent_overrides_[agent_id] = resolved;
    if (agent_id == "fenrus") {
        fenrus_launcher_override_ = resolved.preset;
        fenrus_launcher_sync_with_shared_profile_ = false;
        refreshFenrusLauncherUi();
    }
    if (auto* current = latestProcessForAgent(agent_id); current && !current->isDone()) {
        current->applyLaunchProfile(resolved);
    }
    addChatLine(L"System", L"Updated launcher override for " + displayNameForAgentId(agent_id) + L" to " + toWide(launchPresetName(resolved.preset)) + L".", kDimText);
}

// ── Commands ───────────────────────────────────────────────────────

void AppWindow::onCommand(WORD id, WORD code) {
    switch (id) {
    case IDC_GO_BUTTON:
        if (code == BN_CLICKED) {
            onGoClicked();
        }
        break;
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
    case IDC_TERMINAL_MODE:
        if (code == CBN_SELCHANGE) {
            setTerminalPresentationMode(TerminalPresentationMode::Readable);
        }
        break;
    case IDC_TERMINAL_TRACE:
        if (code == BN_CLICKED) {
            terminal_show_low_signal_ = Button_GetCheck(terminal_trace_check_) == BST_CHECKED;
            renderSelectedTerminalReadable();
            refreshTerminalPresentationVisibility();
        }
        break;
    case IDC_LAUNCHER_COMBO:
        if (code == CBN_SELCHANGE && !suppress_profile_ui_sync_) {
            LaunchProfile previous_default = default_profile_;
            default_profile_ = buildProfileFromToolbar(false);
            syncManagedFenrusLauncherOverride();
            handleSharedLauncherChange(previous_default);
        }
        break;
    case IDC_FENRUS_LAUNCHER_COMBO:
        if (code == CBN_SELCHANGE && !suppress_profile_ui_sync_) {
            int index = ComboBox_GetCurSel(fenrus_combo_);
            if (index <= 0) {
                setFenrusLauncherSelection(std::nullopt, false, true);
            } else {
                setFenrusLauncherSelection(presetFromComboIndex(index - 1), true, true);
            }
        }
        break;
    case IDC_TEAM_MODE:
        if (code == CBN_SELCHANGE) {
            run_mode_ = teamRunModeFromComboIndex(ComboBox_GetCurSel(team_mode_combo_));
        }
        break;
    case IDC_COMMAND_EDIT:
        if (code == EN_CHANGE && !suppress_profile_ui_sync_) {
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
        applyProfileToAgent(selected_agent_id_, profile, false);
        break;
    }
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
    case IDM_SELF_REBUILD:
        scheduleSelfRebuild();
        break;
    default:
        if (id >= IDM_RECENT_RESTORE_BASE &&
            id < IDM_RECENT_RESTORE_BASE + static_cast<WORD>(kMaxRecentRestoreSessions)) {
            size_t index = static_cast<size_t>(id - IDM_RECENT_RESTORE_BASE);
            if (index < recent_restore_entries_.size()) {
                restoreSessionFromPath(recent_restore_entries_[index].state_path, true);
            }
            break;
        }
        break;
    }
}

LRESULT AppWindow::onNotify(NMHDR* nmhdr) {
    if (!nmhdr) {
        return 0;
    }

    if ((nmhdr->idFrom == IDC_TAB_CTRL || nmhdr->idFrom == IDC_AGENT_TAB_CTRL) &&
        nmhdr->code == NM_CUSTOMDRAW) {
        auto* custom = reinterpret_cast<NMCUSTOMDRAW*>(nmhdr);
        if (custom->dwDrawStage == CDDS_PREPAINT) {
            fillSolidRect(custom->hdc, custom->rc,
                nmhdr->idFrom == IDC_TAB_CTRL ? RGB(6, 6, 10) : RGB(4, 4, 8));
            return CDRF_NOTIFYITEMDRAW;
        }
        return CDRF_DODEFAULT;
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
        AppendMenuW(menu, MF_STRING, IDM_AGENT_FORCE_CLAUDE_CODE, L"Force Claude Code");
        AppendMenuW(menu, MF_STRING, IDM_AGENT_FORCE_CODEX, L"Force Codex");
        AppendMenuW(menu, MF_STRING, IDM_AGENT_FORCE_CLAUDE, L"Force Claude (legacy)");
        AppendMenuW(menu, MF_SEPARATOR, 0, nullptr);
        AppendMenuW(menu, MF_STRING, IDM_SELF_REBUILD, L"Self-Rebuild (exit, build, relaunch)");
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
            cd->clrText = (cd->nmcd.uItemState & CDIS_SELECTED) ? RGB(255, 248, 170) : kTextColor;
            cd->clrTextBk = (cd->nmcd.uItemState & CDIS_SELECTED) ? RGB(42, 32, 0) : kPanelBg;
            return CDRF_NEWFONT;
        default:
            break;
        }
    }

    if (nmhdr->idFrom == IDC_STATUS_BAR && nmhdr->code == NM_CUSTOMDRAW) {
        auto* cd = reinterpret_cast<NMCUSTOMDRAW*>(nmhdr);
        switch (cd->dwDrawStage) {
        case CDDS_PREPAINT:
            return CDRF_NOTIFYITEMDRAW;
        case CDDS_ITEMPREPAINT: {
            int part = static_cast<int>(cd->dwItemSpec);
            RECT rc{};
            SendMessageW(status_bar_, SB_GETRECT, static_cast<WPARAM>(part), reinterpret_cast<LPARAM>(&rc));

            wchar_t text[256] = {};
            SendMessageW(status_bar_, SB_GETTEXTW, static_cast<WPARAM>(part), reinterpret_cast<LPARAM>(text));

            HFONT old_font = font_ui_ ? static_cast<HFONT>(SelectObject(cd->hdc, font_ui_)) : nullptr;
            drawStatusBarPart(cd->hdc, rc, text, part == 0);
            if (old_font) {
                SelectObject(cd->hdc, old_font);
            }
            return CDRF_SKIPDEFAULT;
        }
        default:
            break;
        }
    }

    return 0;
}

void AppWindow::onTimer(UINT_PTR id) {
    switch (id) {
    case IDT_OUTPUT_POLL: {
        // Re-entrancy guard: handleCompletedPrompt and pollAutomation can
        // post messages that recurse back into this poll case while we still
        // hold raw pointers from runtimeSessions().
        if (output_poll_in_progress_) break;
        output_poll_in_progress_ = true;
        struct PollGuard { bool& flag; ~PollGuard() { flag = false; } } guard{ output_poll_in_progress_ };

        pollAutomation();
        bool state_transition = false;
        pollRuntimeOutput();

        for (auto* proc : runtimeSessions()) {
            while (auto completed = proc->drainCompletedPrompt()) {
                handleCompletedPrompt(proc->id, *completed);
                state_transition = true;
                pollAutomation();
            }
            if (proc->hasFinishedRun() && !proc->completionHandled) {
                handleAgentTermination(proc->id);
                markRuntimeSessionCompletionHandled(proc->id);
                state_transition = true;
                pollAutomation();
            }
        }
        if (state_transition) {
            runStateConsistencyAudit(StateAuditTrigger::Transition);
            maybeRunOversight(false);
            maybeRunEranaAdvisoryPass();
        }
        dispatchInitialErasmusPlanIfReady(false);
        break;
    }
    case IDT_AUTOMATION:
        pollAutomation();
        break;
    case IDT_TREE_REFRESH: {
        int alive = 0;
        for (auto* proc : runtimeSessions()) {
            if (!proc->isDone()) {
                ++alive;
            }
        }
        std::wstring status = std::to_wstring(countTreeAgents(tree_agents_)) + L" agents";
        if (alive > 0) {
            status += L"  " + std::to_wstring(alive) + L" active sessions";
        }
        setStatusText(1, status);
        std::wstring mcp = L"MCP: " + toWide(mcp_status_) + L"  Trust: " + toWide(trust_status_);
        setStatusText(2, mcp);
        ensureSummaryVisibleContent();
        unsigned long long now_tick = static_cast<unsigned long long>(GetTickCount64());
        if (last_restore_state_persist_tick_ == 0 ||
            now_tick <= last_restore_state_persist_tick_ ||
            now_tick - last_restore_state_persist_tick_ >=
                envUnsignedLongLongOrDefault(
                    "WIZARD_TEAM_APP_PERSIST_INTERVAL_MS",
                    kRestoreStatePersistIntervalMs)) {
            persistRestorableSessionState(false);
            last_restore_state_persist_tick_ = now_tick;
        }
        break;
    }
    case IDT_OVERSIGHT: {
        maybeRunOversight(false);
        maybeRunEranaAdvisoryPass();
        break;
    }
    case IDT_NETWORK:
        monitorConnectivityAndResume();
        maybeRecoverStalledAgents();
        runStateConsistencyAudit(StateAuditTrigger::Periodic);
        break;
    case IDT_DEFERRED_RESUME: {
        KillTimer(hwnd_, IDT_DEFERRED_RESUME);
        // Resume one agent per tick to keep the UI responsive.  If there are
        // more agents left, re-arm the timer for another 50ms tick.
        bool did_work = false;
        for (auto* proc : runtimeSessions()) {
            if (!proc) continue;
            std::string base_id = resolveAgentIdForProcess(proc->id);
            if (!pending_agent_resumes_.contains(base_id) && !proc->isDone() &&
                !proc->hProcess && !proc->awaitingResponse()) {
                did_work = resumeRuntimeSession(proc->id);
                break;
            }
        }
        if (!did_work && !pending_agent_resumes_.empty()) {
            // Resume one pending agent prompt per tick.
            auto it = pending_agent_resumes_.begin();
            if (it != pending_agent_resumes_.end() && it->second.automatic_retry) {
                std::vector<std::string> single = { it->first };
                const TreeAgent* agent = findTreeAgent(tree_agents_, it->first);
                std::wstring label = agent ? agent->label : displayNameForAgentId(it->first);
                std::string role = agent ? agent->role : "worker";
                std::string cwd = target_project_path_.empty() ? "." : target_project_path_;
                PendingResume pending = it->second;
                if (!trimCopy(pending.prompt).empty()) {
                    std::string process_id = ensureAgentSession(it->first, label, role, cwd);
                    if (!process_id.empty() && queueRuntimePrompt(process_id, pending.prompt, pending.tag)) {
                        ++token_metrics_.total_agent_calls;
                        addChatLine(L"System",
                            L"Resuming " + label + L" after session restore.", kDimText);
                        pending_agent_resumes_.erase(it);
                        did_work = true;
                    }
                }
            }
        }
        if (!did_work) {
            // All agents resumed.  Run deferred post-restore work.
            if (!target_project_path_.empty() &&
                project_scan_status_ == "error" &&
                project_scan_error_ == "project scan timed out") {
                project_scan_retry_count_ = 0;
                startProjectScan("restored session");
            }
            runStateConsistencyAudit(StateAuditTrigger::Transition);
        } else {
            SetTimer(hwnd_, IDT_DEFERRED_RESUME, 500, nullptr);
        }
        break;
    }
    case IDT_SIDEBAR_ART:
        if (sidebar_art_ && IsWindow(sidebar_art_)) {
            bool active = GetForegroundWindow() == hwnd_ && !IsIconic(hwnd_);
            if (active || (sidebar_art_frame_ % 3ULL) == 0ULL) {
                ++sidebar_art_frame_;
                InvalidateRect(sidebar_art_, nullptr, FALSE);
            } else {
                ++sidebar_art_frame_;
            }
        }
        break;
    default:
        break;
    }
}

void AppWindow::onDestroy() {
    KillTimer(hwnd_, IDT_OUTPUT_POLL);
    KillTimer(hwnd_, IDT_AUTOMATION);
    KillTimer(hwnd_, IDT_TREE_REFRESH);
    KillTimer(hwnd_, IDT_OVERSIGHT);
    KillTimer(hwnd_, IDT_NETWORK);
    KillTimer(hwnd_, IDT_SIDEBAR_ART);
    KillTimer(hwnd_, IDT_DEFERRED_RESUME);
    shutting_down_ = true;
    ++project_scan_generation_;

    // Kill agents first — they're the time-critical path for clean exit.
    appendRunLogEvent("run_end");
    persistRestorableSessionState(true);
    shutdownAutomation();
    clearRuntimeSessions();

    // Bounded wait for the project scan thread — it may be blocked on a
    // subprocess with a 15-second timeout, so we give it at most 3 seconds
    // before detaching (it will finish on its own after the script exits).
    if (project_scan_thread_.joinable()) {
        auto future = std::async(std::launch::async, [this]() {
            project_scan_thread_.join();
        });
        if (future.wait_for(std::chrono::seconds(3)) == std::future_status::timeout) {
            project_scan_thread_.detach();
        }
    }

    cleanupAutomationArtifactsOnExit();

    if (font_ui_) DeleteObject(font_ui_);
    if (font_title_) DeleteObject(font_title_);
    if (font_mono_) DeleteObject(font_mono_);
    if (font_mono_bold_) DeleteObject(font_mono_bold_);
    if (font_bold_) DeleteObject(font_bold_);
    if (bg_brush_) DeleteObject(bg_brush_);
    if (panel_brush_) DeleteObject(panel_brush_);
    if (edit_brush_) DeleteObject(edit_brush_);
    if (status_brush_) DeleteObject(status_brush_);
    if (status_divider_brush_) DeleteObject(status_divider_brush_);
}

void AppWindow::sendChatToErasmus() {
    std::wstring text = controlText(chat_input_);
    if (text.empty()) {
        return;
    }
    SetWindowTextW(chat_input_, L"");
    bool plan_related = phase_ == Phase::Planning;

    if (tree_agents_.empty()) {
        {
            std::lock_guard lock(chat_mutex_);
            current_session_chat_start_index_ = chat_lines_.size();
        }
        addChatLine(L"User", text, kUserColor, true);
        addChatLine(L"System", L"Chat bootstrapped a new team run.", kDimText, true);
        onGoClicked(text);
        return;
    }

    // /rebuild chat command triggers self-rebuild.
    {
        std::string utf8 = toLowerCopy(trimCopy(toUtf8(text)));
        if (utf8 == "/rebuild" || utf8 == "/self-rebuild") {
            addChatLine(L"User", text, kUserColor);
            scheduleSelfRebuild();
            return;
        }
    }

    addChatLine(L"User", text, kUserColor, plan_related);
    if (isResumeCommand(text)) {
        if (resumePendingAgentPrompts(L"User", false) > 0) {
            return;
        }
    }

    bool preempted_leader_turn = false;
    if (phase_ != Phase::Planning) {
        if (auto* proc = latestProcessForAgent("erasmus")) {
            std::string active_tag = proc->activeTaskTag();
            if (isUserFollowUpPreemptibleLeaderTurn(active_tag) &&
                proc->interruptActiveRun(
                    "User follow-up took priority over the current low-priority leader supervision turn.",
                    true)) {
                preempted_leader_turn = true;
                markSupervisorDirty("erasmus");
            }
        }
    }
    if (preempted_leader_turn) {
        addChatLine(
            L"System",
            L"Erasmus paused a low-priority supervision turn so your follow-up can run immediately.",
            kDimText);
    }

    std::vector<std::string> directive_targets = teamChatDirectiveTargetIds();
    std::ostringstream prompt;
    prompt
        << "You are Wizard Erasmus, handling a live follow-up from the user inside Team App while the run is already active.\n"
        << "Respond directly to the user, then decide whether the current approved work should stay as-is, be deferred for after the current plan completes, or be adjusted now.\n\n"
        << "Return exactly these structured lines:\n"
        << "REPLY | <concise reply to the user>\n"
        << "FOLLOW_UP | NONE\n"
        << "or FOLLOW_UP | DEFER | <short note to carry after the current plan completes>\n"
        << "or FOLLOW_UP | ADJUST | <short reason>\n";
    if (!directive_targets.empty()) {
        prompt
            << "\nIf you choose ADJUST, you may then add directive lines using only these active targets:\n";
        for (const auto& target_id : directive_targets) {
            prompt << target_id << ": CONTINUE\n";
        }
        prompt
            << "\nYou may also add one peer-note line if Fenrus should adjust his supervision:\n"
            << "LEADER_NOTE | <short corrective note for Fenrus>\n";
    }
    prompt
        << "\nUse DEFER when the user message is valid but should wait until the current plan finishes.\n"
        << "Use ADJUST only when the user message materially changes the implementation or priority right now.\n"
        << "Return only the structured lines above. No extra prose.\n\n"
        << "Current phase: " << currentPhaseLabel() << "\n"
        << "Original task:\n" << current_task_utf8_ << "\n\n";
    if (!trimCopy(erasmus_plan_).empty()) {
        prompt << "Latest Erasmus plan:\n" << erasmus_plan_ << "\n\n";
    }
    prompt << "Current team state:\n";
    for (const auto& target_id : directive_targets) {
        const TreeAgent* agent = findTreeAgent(tree_agents_, target_id);
        prompt << "=== " << target_id << " ===\n"
               << "status: " << (agent ? agent->status : "unknown") << "\n"
               << "status_reason: " << buildAgentStatusReason(target_id) << "\n"
               << "attention: " << buildAgentAttentionSummary(target_id) << "\n"
               << "recent_transcript:\n" << tailExcerpt(buildAgentTranscript(target_id), 1200) << "\n\n";
    }
    prompt << "User follow-up:\n" << toUtf8(text);
    routePromptToAgent("erasmus", prompt.str(), L"User", false, "manual-followup-erasmus");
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
    std::wstring label = agent ? agent->label : displayNameForAgentId(selected_terminal_agent_id_);
    bool plan_related = phase_ == Phase::Planning || (agent && agent->status == "planning");
    addChatLine(L"User", L"[To " + label + L"] " + text, kUserColor, plan_related);
    if (isResumeCommand(text)) {
        if (resumePendingAgentPrompts(L"User", false) > 0) {
            return;
        }
    }
    routePromptToAgent(selected_terminal_agent_id_, toUtf8(text), L"User", false,
        "manual-" + selected_terminal_agent_id_);
}

std::string AppWindow::nextTag(const std::string& prefix) {
    ++task_counter_;
    std::ostringstream tag;
    tag << prefix << "-" << task_counter_;
    return tag.str();
}

std::string AppWindow::resolveAgentIdForProcess(const std::string& process_id) const {
    if (auto it = legacy_prompt_agents_.find(process_id); it != legacy_prompt_agents_.end()) {
        return it->second;
    }

    std::vector<const TreeAgent*> flat;
    flattenTreeAgents(tree_agents_, flat);

    std::string best;
    for (const TreeAgent* agent : flat) {
        if (!agent) {
            continue;
        }
        if (process_id == agent->id ||
            startsWith(process_id, agent->id + "-") ||
            startsWith(process_id, agent->id + " ")) {
            if (agent->id.size() > best.size()) {
                best = agent->id;
            }
        }
    }
    if (!best.empty()) {
        return best;
    }
    return baseAgentIdFromProcess(process_id);
}

AgentProcess* AppWindow::latestProcessForAgent(const std::string& agent_id) const {
    AgentProcess* latest = nullptr;
    for (auto* proc : runtimeSessions()) {
        if (proc && resolveAgentIdForProcess(proc->id) == agent_id) {
            latest = proc;
        }
    }
    return latest;
}

std::vector<AgentProcess*> AppWindow::runtimeSessions() const {
    return const_cast<AgentManager&>(agents_).getAll();
}

AgentProcess* AppWindow::runtimeSessionByProcessId(const std::string& process_id) const {
    if (process_id.empty()) {
        return nullptr;
    }
    for (auto* proc : runtimeSessions()) {
        if (proc && proc->id == process_id) {
            return proc;
        }
    }
    return nullptr;
}

std::string AppWindow::spawnRuntimeSession(const std::string& process_id,
                                           const std::string& role,
                                           const std::wstring& label,
                                           const LaunchProfile& profile,
                                           const std::string& prompt,
                                           const std::string& cwd) {
    AgentProcess* proc = agents_.spawn(process_id, role, label, profile, prompt, cwd);
    return proc ? proc->id : std::string{};
}

std::string AppWindow::restoreRuntimeSession(const nlohmann::json& state) {
    AgentProcess* proc = agents_.restore(state);
    return proc ? proc->id : std::string{};
}

void AppWindow::clearRuntimeSessions() {
    agents_.clearAll();
}

bool AppWindow::queueRuntimePrompt(const std::string& process_id, const std::string& prompt,
                                   const std::string& tag, bool resume_context,
                                   bool prioritize) {
    AgentProcess* proc = runtimeSessionByProcessId(process_id);
    return proc ? proc->queuePrompt(prompt, tag, resume_context, prioritize) : false;
}

bool AppWindow::sendRuntimeInput(const std::string& agent_id, const std::string& text,
                                 bool append_newline) {
    AgentProcess* proc = latestProcessForAgent(agent_id);
    if (!proc || proc->isDone()) {
        return false;
    }
    proc->sendInput(text, append_newline);
    return true;
}

void AppWindow::resizeRuntimeSession(const std::string& agent_id, short cols, short rows) {
    AgentProcess* proc = latestProcessForAgent(agent_id);
    if (proc && proc->isInteractive()) {
        proc->resizeTerminal(cols, rows);
    }
}

void AppWindow::pollRuntimeOutput() {
    agents_.pollOutput([this](AgentProcess* proc, const std::string&) {
        if (proc && selected_terminal_agent_id_ == resolveAgentIdForProcess(proc->id) &&
            current_tab_ == 1) {
            renderSelectedTerminalReadable();
        }
    });
}

std::optional<nlohmann::json> AppWindow::snapshotRuntimeSession(const std::string& process_id) const {
    AgentProcess* proc = runtimeSessionByProcessId(process_id);
    if (!proc) {
        return std::nullopt;
    }
    return proc->snapshotState();
}

bool AppWindow::resumeRuntimeSession(const std::string& process_id) {
    AgentProcess* proc = runtimeSessionByProcessId(process_id);
    return proc ? proc->resumeRestoredQueue() : false;
}

bool AppWindow::interruptRuntimeSession(const std::string& agent_id, const std::string& reason,
                                        bool requeue_active_task) {
    AgentProcess* proc = latestProcessForAgent(agent_id);
    if (!proc || !proc->usesExecTransport() || !proc->awaitingResponse()) {
        return false;
    }
    return proc->interruptActiveRun(reason, requeue_active_task);
}

bool AppWindow::abortRuntimeSession(const std::string& agent_id, const std::string& reason) {
    AgentProcess* proc = latestProcessForAgent(agent_id);
    return proc ? proc->abortStalledRun(reason) : false;
}

void AppWindow::markRuntimeSessionCompletionHandled(const std::string& process_id) {
    if (AgentProcess* proc = runtimeSessionByProcessId(process_id)) {
        proc->completionHandled = proc->hasFinishedRun();
    }
}

bool AppWindow::hasPendingResume(const std::string& agent_id) const {
    return pending_agent_resumes_.find(agent_id) != pending_agent_resumes_.end();
}

std::vector<std::string> AppWindow::pendingReviewSubjectsForReviewer(const std::string& reviewer_id) const {
    std::vector<std::string> subjects;
    if (reviewer_id.empty()) {
        return subjects;
    }
    for (const auto& [subject_id, state] : completion_review_states_) {
        auto finished_it = worker_finished_.find(subject_id);
        bool is_finished = finished_it != worker_finished_.end() && finished_it->second;
        if (is_finished) {
            continue;
        }
        if (state.primary_reviewer == reviewer_id && !state.primary_review_complete) {
            subjects.push_back(subject_id);
            continue;
        }
        if (state.secondary_reviewer == reviewer_id &&
            state.primary_review_complete &&
            !state.primary_wants_revision &&
            !state.secondary_review_complete) {
            subjects.push_back(subject_id);
        }
    }
    return subjects;
}

std::string AppWindow::buildApprovalState(const std::string& agent_id) const {
    auto review_it = completion_review_states_.find(agent_id);
    if (review_it == completion_review_states_.end()) {
        auto finished_it = worker_finished_.find(agent_id);
        return (finished_it != worker_finished_.end() && finished_it->second) ? "approved" : "none";
    }

    const CompletionReviewState& state = review_it->second;
    if (!state.primary_review_complete) {
        return "awaiting_primary_review";
    }
    if (state.primary_wants_revision) {
        return "revision_requested";
    }
    if (!state.secondary_reviewer.empty() && !state.secondary_review_complete) {
        return "awaiting_secondary_review";
    }
    if (state.secondary_wants_revision) {
        return "revision_requested";
    }
    return "approved";
}

bool AppWindow::completionReviewReachedLimit(const std::string& subject_id) const {
    auto review_it = completion_review_states_.find(subject_id);
    if (review_it == completion_review_states_.end()) {
        return false;
    }

    const CompletionReviewState& state = review_it->second;
    if (state.review_round < kMaxReviewRounds) {
        return false;
    }

    auto finished_it = worker_finished_.find(subject_id);
    if (finished_it != worker_finished_.end() && finished_it->second) {
        return false;
    }

    return (state.primary_review_complete && state.primary_wants_revision) ||
        (state.secondary_review_complete && state.secondary_wants_revision);
}

std::string AppWindow::derivedVisibleStatus(const std::string& agent_id) const {
    if (agent_id.empty()) {
        return "waiting";
    }
    if (hasPendingResume(agent_id)) {
        return "paused";
    }
    if (isEranaId(agent_id)) {
        const TreeAgent* agent = findTreeAgent(tree_agents_, agent_id);
        if (agent && agent->status == "unavailable") {
            return "unavailable";
        }
        if (auto* proc = latestProcessForAgent(agent_id); proc && proc->awaitingResponse()) {
            return "commenting";
        }
        return "waiting";
    }
    if (isLeaderId(agent_id)) {
        return leaderBaselineStatus(agent_id);
    }
    if (completion_review_states_.contains(agent_id) && !worker_finished_.contains(agent_id)) {
        return "awaiting_review";
    }
    if (completion_review_states_.contains(agent_id) &&
        worker_finished_.contains(agent_id) && !worker_finished_.at(agent_id)) {
        return "awaiting_review";
    }
    if (isPrimaryWorkerId(agent_id)) {
        if (!workers_launched_) {
            return "waiting";
        }
        if (!pendingReviewSubjectsForReviewer(agent_id).empty()) {
            return "reviewing_subworkers";
        }
        auto state_it = worker_subplan_states_.find(agent_id);
        if (worker_finished_.contains(agent_id) && worker_finished_.at(agent_id)) {
            return "done";
        }
        if (state_it != worker_subplan_states_.end()) {
            if (state_it->second.synthesis_started) {
                return "synthesizing";
            }
            if (state_it->second.subworkers_launched) {
                return "supervising";
            }
            return "planning";
        }
        return "working";
    }
    if (isSubworkerId(agent_id)) {
        if (completion_review_states_.contains(agent_id) &&
            worker_finished_.contains(agent_id) &&
            !worker_finished_.at(agent_id)) {
            return "awaiting_review";
        }
        if (worker_finished_.contains(agent_id) && worker_finished_.at(agent_id)) {
            return "done";
        }
        return "working";
    }
    if (worker_finished_.contains(agent_id) && worker_finished_.at(agent_id)) {
        return "done";
    }
    return "working";
}

void AppWindow::restoreAgentVisibleStatus(const std::string& agent_id) {
    updateAgentStatus(agent_id, derivedVisibleStatus(agent_id));
}

bool AppWindow::agentNeedsRecoveryAttention(const std::string& agent_id) const {
    if (agent_id.empty()) {
        return false;
    }
    if (hasPendingResume(agent_id)) {
        return true;
    }

    const TreeAgent* agent = findTreeAgent(tree_agents_, agent_id);
    if (agent && (agent->status == "paused" || agent->status == "error")) {
        return true;
    }

    auto* proc = latestProcessForAgent(agent_id);
    if (proc && (proc->runDurationMs() >= kWorkerSoftRuntimeMs ||
                 proc->idleDurationMs() >= kWorkerIdleRuntimeMs)) {
        return true;
    }

    if (auto review_it = completion_review_states_.find(agent_id);
        review_it != completion_review_states_.end()) {
        const CompletionReviewState& state = review_it->second;
        if (!state.primary_review_complete &&
            (!agentHasActiveOrPendingTurn(state.primary_reviewer) || state.primary_reviewer.empty())) {
            return true;
        }
        if (!state.secondary_reviewer.empty() &&
            state.primary_review_complete &&
            !state.primary_wants_revision &&
            !state.secondary_review_complete &&
            !agentHasActiveOrPendingTurn(state.secondary_reviewer)) {
            return true;
        }
    }

    if (phase_ == Phase::Execution && isPrimaryWorkerId(agent_id)) {
        auto finished_it = worker_finished_.find(agent_id);
        bool is_finished = finished_it != worker_finished_.end() && finished_it->second;
        auto state_it = worker_subplan_states_.find(agent_id);
        if (state_it != worker_subplan_states_.end() &&
            !state_it->second.subworkers_launched &&
            !is_finished) {
            if (proc && (proc->runDurationMs() >= kWorkerSoftRuntimeMs ||
                         proc->idleDurationMs() >= kWorkerIdleRuntimeMs)) {
                return true;
            }
        }
    }

    return false;
}

std::string AppWindow::buildAgentStatusReason(const std::string& agent_id) const {
    if (agent_id.empty()) {
        return "no agent selected";
    }
    if (hasPendingResume(agent_id)) {
        return buildAgentAttentionSummary(agent_id);
    }

    std::string approval_state = buildApprovalState(agent_id);
    auto review_it = completion_review_states_.find(agent_id);
    if (approval_state == "awaiting_primary_review" && review_it != completion_review_states_.end()) {
        return "waiting for " + review_it->second.primary_reviewer + " to approve the completed result";
    }
    if (approval_state == "awaiting_secondary_review" && review_it != completion_review_states_.end()) {
        return "waiting for " + review_it->second.secondary_reviewer + " to approve the completed result";
    }
    if (approval_state == "revision_requested") {
        return "review requested more concrete work before acceptance";
    }
    if (approval_state == "approved" &&
        worker_finished_.contains(agent_id) &&
        worker_finished_.at(agent_id)) {
        return "completed work was reviewed and approved";
    }

    if (isLeaderId(agent_id)) {
        switch (phase_) {
        case Phase::Planning:
            if (agent_id == "erasmus") {
                return "drafting the current team plan";
            }
            return plan_review_pending_
                ? "reviewing Erasmus's current plan before execution"
                : "waiting for the next planning step";
        case Phase::Execution:
            if (run_mode_ == TeamRunMode::Simple && agent_id == simple_execution_agent_) {
                return "executing the task directly while the other leader supervises";
            }
            if (run_mode_ == TeamRunMode::Simple && agent_id == simple_supervisor_agent_) {
                return "supervising the simple-mode executor";
            }
            return "supervising workers and reacting to incidents or follow-up changes";
        case Phase::Synthesis:
            return agent_id == synthesisAgentId()
                ? "combining the approved worker outputs into the final synthesis"
                : "supervising the synthesis pass";
        case Phase::Validation:
            if (run_mode_ == TeamRunMode::Simple && agent_id == simple_execution_agent_) {
                return "waiting for final validation of the simple-mode execution result";
            }
            return agent_id == validationAgentId()
                ? "reviewing the final synthesis before completion"
                : "supervising the final validation step";
        case Phase::Complete:
            return "final run state is complete";
        case Phase::Idle:
        default:
            return "waiting for a new task";
        }
    }

    if (isPrimaryWorkerId(agent_id)) {
        std::vector<std::string> pending_reviews = pendingReviewSubjectsForReviewer(agent_id);
        if (!pending_reviews.empty()) {
            std::ostringstream out;
            out << "reviewing completed subworker output";
            if (pending_reviews.size() > 1) {
                out << "s";
            }
            out << " from ";
            for (size_t index = 0; index < pending_reviews.size(); ++index) {
                if (index > 0) {
                    out << ", ";
                }
                out << pending_reviews[index];
            }
            return out.str();
        }
        auto state_it = worker_subplan_states_.find(agent_id);
        if (state_it != worker_subplan_states_.end()) {
            if (state_it->second.synthesis_started) {
                return "synthesizing approved subworker outputs for Erasmus";
            }
            if (state_it->second.subworkers_launched) {
                std::vector<std::string> unfinished;
                for (const auto& child_id : directChildAgentIds(agent_id)) {
                    if (!worker_finished_.contains(child_id) || !worker_finished_.at(child_id)) {
                        unfinished.push_back(child_id);
                    }
                }
                if (unfinished.empty()) {
                    return "waiting for the synthesis handoff to start";
                }
                std::ostringstream out;
                out << "supervising ";
                for (size_t index = 0; index < unfinished.size(); ++index) {
                    if (index > 0) {
                        out << ", ";
                    }
                    out << unfinished[index];
                }
                return out.str();
            }
            return "drafting or revising the worker's three-way sub-plan";
        }
        return "executing worker-owned task work";
    }

    if (isSubworkerId(agent_id)) {
        std::string parent_worker = parentWorkerIdForSubworker(agent_id);
        if (last_completed_response_.contains(agent_id) && approval_state != "approved") {
            return "waiting for " + parent_worker + " to approve the completed result";
        }
        return "executing the assigned task slice for " + parent_worker;
    }

    return worker_finished_.contains(agent_id) && worker_finished_.at(agent_id)
        ? "completed work was approved"
        : "executing the current task";
}

std::string AppWindow::buildAgentAttentionSummary(const std::string& agent_id) const {
    std::vector<std::string> notes;
    auto pending_it = pending_agent_resumes_.find(agent_id);
    if (pending_it != pending_agent_resumes_.end()) {
        const PendingResume& pending = pending_it->second;
        std::ostringstream note;
        note << "paused after a CLI exec failure";
        if (pending.wait_for_network && !network_available_) {
            note << "; waiting for network before automatic retry";
        } else if (pending.automatic_retry) {
            note << "; automatic retry";
            unsigned long long now_tick = static_cast<unsigned long long>(GetTickCount64());
            if (pending.next_retry_tick > now_tick) {
                note << " in " << ((pending.next_retry_tick - now_tick + 999ULL) / 1000ULL) << "s";
            } else {
                note << " due now";
            }
        } else {
            note << "; waiting for manual resume or leader redirection";
        }
        if (pending.resume_attempts > 0) {
            note << " (resume attempts=" << pending.resume_attempts << ")";
        }
        notes.push_back(note.str());
        if (!pending.detail.empty()) {
            notes.push_back("failure_detail: " + tailExcerpt(pending.detail, 240));
        }
    }

    if (auto* proc = latestProcessForAgent(agent_id)) {
        if (proc->waitingForServerReply()) {
            notes.push_back("request accepted by agent CLI; waiting_for_server_reply_seconds=" +
                std::to_string(proc->serverWaitDurationMs() / 1000ULL));
        } else if (proc->serverTurnStarted() && proc->awaitingResponse()) {
            notes.push_back("agent CLI accepted this turn and response output has started");
        }
        if (proc->runDurationMs() >= kWorkerSoftRuntimeMs) {
            notes.push_back("run_seconds=" + std::to_string(proc->runDurationMs() / 1000ULL));
        }
        if (proc->idleDurationMs() >= kWorkerIdleRuntimeMs) {
            notes.push_back("idle_seconds=" + std::to_string(proc->idleDurationMs() / 1000ULL));
        }
        double cpu_percent = proc->sampleCpuUsagePercent();
        if (cpu_percent > 0.0) {
            std::ostringstream cpu_note;
            cpu_note << "cpu_percent=" << std::fixed << std::setprecision(1) << cpu_percent;
            notes.push_back(cpu_note.str());
        }
    }

    if (auto review_it = completion_review_states_.find(agent_id);
        review_it != completion_review_states_.end()) {
        auto finished_it = worker_finished_.find(agent_id);
        bool is_finished = finished_it != worker_finished_.end() && finished_it->second;
        if (!is_finished) {
            notes.push_back("approval_state=" + buildApprovalState(agent_id));
        }
    }

    if (isPrimaryWorkerId(agent_id)) {
        std::vector<std::string> pending_reviews = pendingReviewSubjectsForReviewer(agent_id);
        if (!pending_reviews.empty()) {
            std::ostringstream review_note;
            review_note << "reviewing_subworkers=";
            for (size_t index = 0; index < pending_reviews.size(); ++index) {
                if (index > 0) {
                    review_note << ",";
                }
                review_note << pending_reviews[index];
            }
            notes.push_back(review_note.str());
        }
    }

    if (phase_ == Phase::Execution && isPrimaryWorkerId(agent_id)) {
        auto state_it = worker_subplan_states_.find(agent_id);
        if (state_it != worker_subplan_states_.end()) {
            if (!state_it->second.subworkers_launched && !state_it->second.plan.empty()) {
                notes.push_back("sub-plan exists but subworkers are not launched yet");
            } else if (!state_it->second.subworkers_launched) {
                notes.push_back("worker is still in sub-planning and has not delegated yet");
            }
        }
    }

    if (notes.empty()) {
        return "none";
    }

    std::ostringstream joined;
    for (size_t index = 0; index < notes.size(); ++index) {
        if (index > 0) {
            joined << "; ";
        }
        joined << notes[index];
    }
    return joined.str();
}

std::vector<std::string> AppWindow::directChildAgentIds(const std::string& parent_id) const {
    std::vector<std::string> ids;
    if (const TreeAgent* parent = findTreeAgent(tree_agents_, parent_id)) {
        ids.reserve(parent->children.size());
        for (const auto& child : parent->children) {
            ids.push_back(child.id);
        }
    }
    return ids;
}

void AppWindow::markSupervisorDirty(const std::string& supervisor_id) {
    if (supervisor_id.empty()) {
        return;
    }
    supervisor_dirty_since_tick_[supervisor_id] = static_cast<unsigned long long>(GetTickCount64());
}

void AppWindow::markRelevantSupervisorsDirty(const std::string& agent_id) {
    if (agent_id.empty()) {
        return;
    }
    if (isLeaderId(agent_id)) {
        std::string peer_id = peerLeaderId(agent_id);
        if (!peer_id.empty()) {
            markSupervisorDirty(peer_id);
        }
        return;
    }
    if (isPrimaryWorkerId(agent_id)) {
        markSupervisorDirty("erasmus");
        markSupervisorDirty("fenrus");
        return;
    }
    if (isSubworkerId(agent_id)) {
        std::string parent_id = parentWorkerIdForSubworker(agent_id);
        if (!parent_id.empty()) {
            markSupervisorDirty(parent_id);
        }
        markSupervisorDirty("erasmus");
        markSupervisorDirty("fenrus");
    }
}

std::vector<std::string> AppWindow::teamChatDirectiveTargetIds() const {
    std::vector<std::string> ids;
    std::vector<const TreeAgent*> flat;
    flattenTreeAgents(tree_agents_, flat);
    ids.reserve(flat.size());
    for (const TreeAgent* agent : flat) {
        if (!agent || isLeaderId(agent->id) || isEranaId(agent->id)) {
            continue;
        }
        ids.push_back(agent->id);
    }
    return ids;
}

std::vector<std::string> AppWindow::leaderExecutionWorkerIds() const {
    std::vector<std::string> ids;
    if (run_mode_ == TeamRunMode::Simple) {
        if (!simple_execution_agent_.empty()) {
            auto finished_it = worker_finished_.find(simple_execution_agent_);
            if (finished_it == worker_finished_.end() || !finished_it->second) {
                ids.push_back(simple_execution_agent_);
            }
        }
        return ids;
    }
    for (const std::string& worker_id : { std::string("worker-1"), std::string("worker-2"), std::string("worker-3") }) {
        auto plan_it = worker_subplan_states_.find(worker_id);
        if (plan_it == worker_subplan_states_.end()) {
            continue;
        }
        auto finished_it = worker_finished_.find(worker_id);
        if (finished_it != worker_finished_.end() && finished_it->second) {
            continue;
        }
        ids.push_back(worker_id);
    }
    return ids;
}

std::vector<std::string> AppWindow::executionSupervisorIds() const {
    std::vector<std::string> ids;
    if (run_mode_ == TeamRunMode::Simple) {
        if (!simple_supervisor_agent_.empty() && !leaderExecutionWorkerIds().empty()) {
            ids.push_back(simple_supervisor_agent_);
        }
        return ids;
    }
    std::vector<std::string> leader_workers = leaderExecutionWorkerIds();
    if (!leader_workers.empty()) {
        ids.push_back("erasmus");
        ids.push_back("fenrus");
    }
    for (const auto& worker_id : leader_workers) {
        auto plan_it = worker_subplan_states_.find(worker_id);
        if (plan_it != worker_subplan_states_.end() && plan_it->second.subworkers_launched) {
            ids.push_back(worker_id);
        }
    }
    return ids;
}

std::vector<std::string> AppWindow::superviseeIds(const std::string& supervisor_id) const {
    if (isLeaderId(supervisor_id)) {
        if (run_mode_ == TeamRunMode::Simple) {
            if (supervisor_id == simple_supervisor_agent_ && !simple_execution_agent_.empty()) {
                return { simple_execution_agent_ };
            }
            return {};
        }
        return leaderExecutionWorkerIds();
    }
    return directChildAgentIds(supervisor_id);
}

std::string AppWindow::currentPhaseLabel() const {
    switch (phase_) {
    case Phase::Idle:
        return "idle";
    case Phase::Planning:
        return "planning";
    case Phase::Execution:
        return "execution";
    case Phase::Synthesis:
        return "synthesis";
    case Phase::Validation:
        return "validation";
    case Phase::Complete:
        return "complete";
    }
    return "unknown";
}

std::string AppWindow::leaderBaselineStatus(const std::string& leader_id) const {
    if (!isLeaderId(leader_id)) {
        return "waiting";
    }

    switch (phase_) {
    case Phase::Planning:
        if (leader_id == "erasmus") {
            return "planning";
        }
        return plan_review_pending_ ? "reviewing" : "waiting";
    case Phase::Execution:
        if (run_mode_ == TeamRunMode::Simple) {
            if (leader_id == simple_execution_agent_) {
                auto finished_it = worker_finished_.find(leader_id);
                return (finished_it != worker_finished_.end() && finished_it->second) ? "done" : "working";
            }
            if (leader_id == simple_supervisor_agent_) {
                return "supervising";
            }
        }
        return "supervising";
    case Phase::Synthesis:
        return leader_id == synthesisAgentId() ? "synthesizing" : "supervising";
    case Phase::Validation:
        if (run_mode_ == TeamRunMode::Simple && leader_id == simple_execution_agent_) {
            auto finished_it = worker_finished_.find(leader_id);
            return (finished_it != worker_finished_.end() && finished_it->second) ? "done" : "awaiting_review";
        }
        return leader_id == validationAgentId() ? "reviewing" : "supervising";
    case Phase::Complete:
        return "complete";
    case Phase::Idle:
    default:
        return "waiting";
    }
}

std::string AppWindow::synthesisAgentId() const {
    return synthesis_agent_id_.empty() ? std::string("erasmus") : synthesis_agent_id_;
}

std::string AppWindow::validationAgentId() const {
    return validation_agent_id_.empty() ? std::string("fenrus") : validation_agent_id_;
}

std::string AppWindow::buildFenrusPlanReviewPrompt() const {
    std::string erana_advisory = buildOptionalEranaAdvisory({ "task", "plan" });
    if (run_mode_ == TeamRunMode::Simple) {
        return
            "You are Fenrus, reviewing Erasmus's simple-mode plan. "
            "Call out concrete flaws. Decide whether the plan should execute now or must be revised first. "
            "Do not ask for worker or subworker breakdowns; the plan should stay directly executable by one person. "
            "Start with the highest-risk assumptions you can verify quickly. If that is not enough for a clear decision, do one more narrow read-only check, then decide. Do not re-audit the whole repository before answering. "
            + readOnlyReviewRules() + " "
            "End with exactly one line: DECISION: EXECUTE or DECISION: REVISE.\n\n"
            "Original task:\n" + current_task_utf8_ + "\n\n"
            "Plan:\n" + erasmus_plan_ +
            erana_advisory;
    }

    return
        "You are Fenrus, reviewing Erasmus's team plan. "
        "Call out concrete flaws. Decide whether the plan should execute now or must be revised first. "
        "Start with the highest-risk assumptions you can verify quickly. If that is not enough for a clear decision, do one more narrow read-only check, then decide. Do not re-audit the whole repository before answering. "
        + readOnlyReviewRules() + " "
        "End with exactly one line: DECISION: EXECUTE or DECISION: REVISE.\n\n"
        "Original task:\n" + current_task_utf8_ + "\n\n"
        "Plan:\n" + erasmus_plan_ +
        erana_advisory;
}

std::string AppWindow::buildPlanRecoveryPrompt() const {
    std::string erana_advisory = buildOptionalEranaAdvisory({ "task", "plan" });
    if (run_mode_ == TeamRunMode::Simple) {
        return
            "Fenrus reviewed your plan and requested revisions. "
            "Previous revision rounds did not resolve the concerns, so rewrite the plan from scratch instead of patching the last draft. "
            "Keep it directly executable by one person, explicitly name the highest-risk assumptions that were underdefined, "
            "and replace the prior plan with a tighter version that addresses them directly.\n\n"
            "Return the replacement plan in this response; do not continue broad repo exploration here.\n\n"
            "Fenrus review history:\n" + fenrus_history_ + "\n\nCurrent plan:\n" + erasmus_plan_ +
            erana_advisory;
    }

    return
        "Fenrus reviewed your plan and requested revisions. "
        "Previous revision rounds did not resolve the concerns, so rewrite the team plan from scratch instead of patching the last draft. "
        "Keep exactly three worker assignments, start with a short 'Highest-risk seams' section naming the boundaries or dependencies that were underdefined, "
        "then give a full replacement split that resolves them concretely.\n\n"
        "Return the replacement plan in this response; do not continue broad repo exploration here.\n\n"
        "Fenrus review history:\n" + fenrus_history_ + "\n\nCurrent plan:\n" + erasmus_plan_ +
        erana_advisory;
}

std::string AppWindow::buildWorkerSubplanReviewPrompt(const std::string& worker_id,
                                                      const std::string& reviewer_id) const {
    auto it = worker_subplan_states_.find(worker_id);
    if (it == worker_subplan_states_.end()) {
        return {};
    }
    std::string erana_advisory = buildOptionalEranaAdvisory({ "task", worker_id });

    if (reviewer_id == "erasmus") {
        return
            "You are Wizard Erasmus, reviewing " + worker_id + "'s sub-plan. "
            "Decide whether the worker's three-way delegation is concrete enough to execute. "
            "Start with the highest-risk gap you can verify quickly. If that is not enough for a clear decision, do one more narrow read-only check, then decide. Do not re-research the whole repository here. "
            "Call out missing coverage, overlap, or weak verification. " + readOnlyReviewRules() + " "
            "End with exactly one line: DECISION: APPROVE or DECISION: REVISE.\n\n"
            "Original task:\n" + current_task_utf8_ + "\n\n"
            "Worker assignment:\n" + it->second.assignment + "\n\n"
            "Worker sub-plan:\n" + it->second.plan +
            erana_advisory;
    }

    if (reviewer_id == "fenrus") {
        return
            "You are Fenrus, reviewing " + worker_id + "'s sub-plan. "
            "Decide whether the worker's three-way delegation is concrete enough to execute. "
            "Start with the highest-risk implementation gap you can verify quickly. If that is not enough for a clear decision, do one more narrow read-only check, then decide. Do not re-research the whole repository here. "
            "Call out missing coverage, overlap, or weak verification. " + readOnlyReviewRules() + " "
            "End with exactly one line: DECISION: APPROVE or DECISION: REVISE.\n\n"
            "Original task:\n" + current_task_utf8_ + "\n\n"
            "Worker assignment:\n" + it->second.assignment + "\n\n"
            "Worker sub-plan:\n" + it->second.plan + "\n\n"
            "Erasmus review:\n" + it->second.erasmus_review +
            erana_advisory;
    }

    return {};
}

std::string AppWindow::buildCompletionReviewPrompt(const std::string& subject_id,
                                                   const std::string& reviewer_id,
                                                   const CompletionReviewState* review_state) const {
    auto result_it = last_completed_response_.find(subject_id);
    if (result_it == last_completed_response_.end()) {
        return {};
    }

    if (isSubworkerId(subject_id)) {
        std::string primary_reviewer = review_state ? review_state->primary_reviewer : parentWorkerIdForSubworker(subject_id);
        if (reviewer_id != primary_reviewer || primary_reviewer.empty()) {
            return {};
        }

        auto plan_it = worker_subplan_states_.find(primary_reviewer);
        std::string assignment = plan_it == worker_subplan_states_.end() ? std::string{} : plan_it->second.assignment;
        std::string plan = plan_it == worker_subplan_states_.end() ? std::string{} : plan_it->second.plan;
        int subworker_index = 0;
        if (size_t dash = subject_id.rfind('-'); dash != std::string::npos) {
            subworker_index = std::max(0, std::atoi(subject_id.substr(dash + 1).c_str()));
        }
        std::string section = (plan_it == worker_subplan_states_.end() || subworker_index <= 0)
            ? std::string{}
            : extractSubworkerSection(plan_it->second.plan, subworker_index);
        std::string erana_advisory =
            buildOptionalEranaAdvisory({ "task", primary_reviewer, subject_id });

        return
            "You are " + promptIdentityForAgent(primary_reviewer) + " inside Wizard Team App. "
            "Review the completed result from " + subject_id + ". "
            "Decide whether it is ready to accept or must be improved before you continue. "
            "Start with the single highest-risk gap you can verify quickly. "
            "Do not approve it merely because the subworker returned text; require a concrete completed artifact or a direct verification you can defend. "
            + readOnlyReviewRules() + " "
            "End with exactly one line: DECISION: APPROVE or DECISION: REVISE.\n\n"
            "Original task:\n" + current_task_utf8_ + "\n\n"
            "Your assignment from Erasmus:\n" + assignment + "\n\n"
            "Approved worker sub-plan:\n" + plan + "\n\n"
            "Subworker section:\n" + section + "\n\n"
            "Completed result from " + subject_id + ":\n" + result_it->second +
            erana_advisory;
    }

    if (!isPrimaryWorkerId(subject_id)) {
        return {};
    }

    auto plan_it = worker_subplan_states_.find(subject_id);
    std::string assignment = plan_it == worker_subplan_states_.end() ? std::string{} : plan_it->second.assignment;
    std::string plan = plan_it == worker_subplan_states_.end() ? std::string{} : plan_it->second.plan;
    std::string erana_advisory = buildOptionalEranaAdvisory({ "task", subject_id });

    if (reviewer_id == "erasmus") {
        return
            "You are Wizard Erasmus, reviewing " + subject_id + "'s completed execution result. "
            "Decide whether it is ready to accept or must be improved before the team can move on. "
            "Start with the highest-risk gap you can verify quickly. "
            "Do not approve it merely because the worker returned text; require a concrete completed artifact or a direct verification you can defend. "
            + readOnlyReviewRules() + " "
            "End with exactly one line: DECISION: APPROVE or DECISION: REVISE.\n\n"
            "Original task:\n" + current_task_utf8_ + "\n\n"
            "Worker assignment:\n" + assignment + "\n\n"
            "Approved worker sub-plan:\n" + plan + "\n\n"
            "Completed worker result:\n" + result_it->second +
            erana_advisory;
    }

    if (reviewer_id == "fenrus" && review_state) {
        return
            "You are Fenrus, reviewing " + subject_id + "'s completed execution result. "
            "Decide whether it is ready to accept or must be improved before the team can move on. "
            "Start with the highest-risk gap you can verify quickly. "
            "Do not approve it merely because the worker returned text; require a concrete completed artifact or a direct verification you can defend. "
            + readOnlyReviewRules() + " "
            "End with exactly one line: DECISION: APPROVE or DECISION: REVISE.\n\n"
            "Original task:\n" + current_task_utf8_ + "\n\n"
            "Worker assignment:\n" + assignment + "\n\n"
            "Approved worker sub-plan:\n" + plan + "\n\n"
            "Completed worker result:\n" + result_it->second + "\n\n"
            "Erasmus review:\n" + review_state->primary_review +
            erana_advisory;
    }

    return {};
}

std::string AppWindow::buildWorkerResultsSummary() const {
    std::ostringstream outputs;
    for (const auto& worker : { std::string("worker-1"), std::string("worker-2"), std::string("worker-3") }) {
        auto it = last_completed_response_.find(worker);
        outputs << "=== " << worker << " ===\n"
                << (it != last_completed_response_.end() ? it->second : std::string{}) << "\n\n";
    }
    return outputs.str();
}

std::string AppWindow::buildFinalSynthesisPrompt() const {
    std::string erana_advisory = buildOptionalEranaAdvisory({ "task", "synthesis" });
    return
        "You are Wizard Erasmus. Synthesize the worker results into one concise delivery summary.\n\n"
        "Original task:\n" + current_task_utf8_ + "\n\n"
        "Worker results:\n" + buildWorkerResultsSummary() +
        "\nState what was completed, what remains risky, and what the user should know next. "
        "Only claim facts supported by the worker outputs. Do not introduce extra requirements or unsupported verification claims." +
        erana_advisory;
}

std::string AppWindow::buildFinalValidationPrompt(const std::string& synthesis) const {
    std::string erana_advisory = buildOptionalEranaAdvisory({ "task", "synthesis" });
    return
        "You are Fenrus. Validate the final result against the original task and the worker outputs.\n\n"
        "Original task:\n" + current_task_utf8_ + "\n\n"
        "Erasmus synthesis:\n" + synthesis + "\n\n"
        "Worker outputs:\n" + buildWorkerResultsSummary() +
        "\nWhen the task involves files or code in the target project, independently inspect the relevant artifacts before deciding. "
        "Say what you directly checked. Rate the result, note real risks, and end with VERDICT: PASS, PASS WITH NOTES, or FAIL." +
        erana_advisory;
}

bool AppWindow::isResumeCommand(const std::wstring& text) const {
    std::string normalized = toLowerCopy(normalizeWhitespace(toUtf8(text)));
    return normalized == "go on" ||
        normalized == "continue" ||
        normalized == "resume" ||
        normalized == "go ahead" ||
        normalized == "carry on";
}

std::string AppWindow::cliPresetLabel() const {
    return isExecPreset(default_profile_.preset) &&
           default_profile_.preset == LaunchPreset::ClaudeCode
        ? "Claude Code" : "Codex";
}

std::string AppWindow::codexStartupPauseDetail() const {
    std::string cli = cliPresetLabel();
    if (trust_status_ == "prompt_required") {
        return cli + " startup is blocked until project trust is approved.";
    }
    if (trust_status_ == "denied") {
        return cli + " startup is blocked because project trust was denied.";
    }
    if (trust_status_ == "write_failed") {
        return cli + " startup is blocked because Team App could not write the trusted project entry.";
    }
    if (mcp_status_ == "missing_codex" || mcp_status_ == "missing_claude") {
        return cli + " startup is blocked because the " + cli + " CLI was not found.";
    }
    if (mcp_status_ == "missing_bridge") {
        return cli + " startup is blocked because the MCP bridge was not found.";
    }
    if (mcp_status_ == "query_timeout" ||
        mcp_status_ == "repair_failed" ||
        mcp_status_ == "repair_timeout" ||
        mcp_status_ == "add_failed" ||
        mcp_status_ == "add_timeout") {
        if (!mcp_detail_.empty()) {
            return cli + " startup is blocked because MCP setup failed: " + mcp_detail_;
        }
        return cli + " startup is blocked because MCP setup failed.";
    }
    if (!mcp_detail_.empty()) {
        return cli + " startup is blocked: " + mcp_detail_;
    }
    return cli + " startup failed before the prompt could run.";
}

std::wstring AppWindow::codexStartupPauseMessage(const std::wstring& label) const {
    std::wstring cli = toWide(cliPresetLabel());
    std::wstring message = label + L" paused before " + cli + L" could start. ";
    if (trust_status_ == "prompt_required") {
        message += L"Project trust approval is still required.";
    } else if (trust_status_ == "denied") {
        message += L"Project trust was denied.";
    } else if (trust_status_ == "write_failed") {
        message += L"Team App could not write the trusted-project entry.";
    } else if (mcp_status_ == "missing_codex" || mcp_status_ == "missing_claude") {
        message += L"The " + cli + L" CLI was not found.";
    } else if (mcp_status_ == "missing_bridge") {
        message += L"The MCP bridge was not found.";
    } else if (mcp_status_ == "query_timeout" ||
               mcp_status_ == "repair_failed" ||
               mcp_status_ == "repair_timeout" ||
               mcp_status_ == "add_failed" ||
               mcp_status_ == "add_timeout") {
        message += cli + L" startup requirements are not ready yet.";
    } else {
        message += cli + L" startup failed.";
    }
    message += L" The original prompt was kept. Resolve the startup issue, then type 'go on' in Chat or any terminal input to continue.";
    return message;
}

void AppWindow::preserveCodexPromptForRetry(const std::string& agent_id, const std::wstring& label,
                                            const std::string& prompt, const std::string& tag) {
    if (agent_id.empty() || prompt.empty() || tag.empty()) {
        return;
    }

    // Review and rework prompts should auto-retry so they do not stall the
    // completion flow on transient launcher failures.
    bool is_review_critical = tag.find("-review-by-") != std::string::npos ||
        tag.find("-rework") != std::string::npos;
    unsigned long long now_tick = static_cast<unsigned long long>(GetTickCount64());

    PendingResume pending{
        .prompt = prompt,
        .tag = tag,
        .detail = codexStartupPauseDetail(),
        .wait_for_network = false,
        .automatic_retry = is_review_critical,
        .resume_attempts = 0,
        .queued_tick = now_tick,
        .next_retry_tick = is_review_critical ? (now_tick + automaticResumeRetryDelayMs(0)) : 0,
    };
    if (auto it = pending_agent_resumes_.find(agent_id); it != pending_agent_resumes_.end()) {
        pending.resume_attempts = it->second.resume_attempts;
        pending.queued_tick = it->second.queued_tick;
    }
    pending_agent_resumes_[agent_id] = std::move(pending);
    updateAgentStatus(agent_id, "paused");
    addChatLine(L"System", codexStartupPauseMessage(label), kErrorColor);
}

bool AppWindow::probeNetworkAvailability() const {
    if (auto override = connectivityOverrideFromEnv()) {
        return *override;
    }

    DWORD flags = 0;
    if (!InternetGetConnectedState(&flags, 0)) {
        return false;
    }

    unsigned long long now_tick = static_cast<unsigned long long>(GetTickCount64());
    if (network_available_ &&
        last_full_network_probe_tick_ != 0 &&
        now_tick > last_full_network_probe_tick_ &&
        now_tick - last_full_network_probe_tick_ < kNetworkFullProbeIntervalMs) {
        return true;
    }

    HINTERNET session = InternetOpenW(L"WizardTeamApp/1.0", INTERNET_OPEN_TYPE_PRECONFIG, nullptr, nullptr, 0);
    if (!session) {
        return true;
    }

    DWORD timeout_ms = static_cast<DWORD>(
        envUnsignedLongLongOrDefault("WIZARD_TEAM_APP_NETWORK_PROBE_TIMEOUT_MS", 750));
    InternetSetOptionW(session, INTERNET_OPTION_CONNECT_TIMEOUT, &timeout_ms, sizeof(timeout_ms));
    InternetSetOptionW(session, INTERNET_OPTION_RECEIVE_TIMEOUT, &timeout_ms, sizeof(timeout_ms));
    InternetSetOptionW(session, INTERNET_OPTION_SEND_TIMEOUT, &timeout_ms, sizeof(timeout_ms));

    static constexpr const wchar_t* kConnectivityUrls[] = {
        L"https://api.openai.com/v1/models",
        L"https://chatgpt.com",
        L"https://www.google.com/generate_204",
        L"http://www.msftconnecttest.com/connecttest.txt",
    };

    bool reachable = false;
    for (const auto* url : kConnectivityUrls) {
        if (probeReachableHttpUrl(session, url)) {
            reachable = true;
            break;
        }
    }
    InternetCloseHandle(session);
    if (reachable) {
        last_full_network_probe_tick_ = now_tick;
    }
    return reachable;
}

int AppWindow::resumePendingAgentPrompts(const std::wstring& trigger_source, bool automatic_only) {
    if (automatic_only && !network_available_) {
        return 0;
    }

    unsigned long long now_tick = static_cast<unsigned long long>(GetTickCount64());
    std::vector<std::string> resumable_ids;
    for (const auto& [agent_id, pending] : pending_agent_resumes_) {
        if (!automatic_only) {
            resumable_ids.push_back(agent_id);
            continue;
        }
        if (!pending.automatic_retry) {
            continue;
        }
        if (pending.wait_for_network && !network_available_) {
            continue;
        }
        if (pending.next_retry_tick != 0 && pending.next_retry_tick > now_tick) {
            continue;
        }
        resumable_ids.push_back(agent_id);
    }
    if (resumable_ids.empty()) {
        if (!automatic_only) {
            addChatLine(L"System", L"No paused agent task was available to resume.", kDimText);
        }
        return 0;
    }

    int resumed = 0;
    for (const auto& agent_id : resumable_ids) {
        auto it = pending_agent_resumes_.find(agent_id);
        if (it == pending_agent_resumes_.end()) {
            continue;
        }
        if (completionReviewReachedLimit(agent_id)) {
            pending_agent_resumes_.erase(it);
            continue;
        }
        PendingResume pending = it->second;
        if (trimCopy(pending.prompt).empty()) {
            it->second.automatic_retry = false;
            it->second.wait_for_network = false;
            it->second.next_retry_tick = 0;
            updateAgentStatus(agent_id, "paused");
            continue;
        }

        const TreeAgent* agent = findTreeAgent(tree_agents_, agent_id);
        std::wstring label = agent ? agent->label : displayNameForAgentId(agent_id);
        std::string role = agent ? agent->role : "worker";
        std::string cwd = target_project_path_.empty() ? "." : target_project_path_;
        std::string process_id = ensureAgentSession(agent_id, label, role, cwd);
        if (process_id.empty()) {
            if (automatic_only) {
                it->second.resume_attempts += 1;
                it->second.wait_for_network = !network_available_;
                it->second.next_retry_tick =
                    now_tick + automaticResumeRetryDelayMs(it->second.resume_attempts);
                updateAgentStatus(agent_id, "paused");
            } else {
                preserveCodexPromptForRetry(agent_id, label, pending.prompt, pending.tag);
            }
            continue;
        }
        if (!queueRuntimePrompt(process_id, pending.prompt, pending.tag)) {
            if (automatic_only) {
                it->second.resume_attempts += 1;
                it->second.wait_for_network = !network_available_;
                it->second.next_retry_tick =
                    now_tick + automaticResumeRetryDelayMs(it->second.resume_attempts);
                updateAgentStatus(agent_id, "paused");
            } else {
                preserveCodexPromptForRetry(agent_id, label, pending.prompt, pending.tag);
            }
            continue;
        }

        ++token_metrics_.total_agent_calls;
        std::wstring notice = L"Resuming " + label + L" after ";
        if (automatic_only) {
            if (pending.wait_for_network) {
                notice += L"network connectivity recovered.";
            } else {
                notice += L"a transient CLI exec failure.";
            }
        } else {
            notice += trigger_source + L" requested continuation.";
        }
        addChatLine(L"System", notice, kDimText);

        if (isLeaderId(agent_id)) {
            updateAgentStatus(agent_id, leaderBaselineStatus(agent_id));
        } else if (isPrimaryWorkerId(agent_id)) {
            auto state_it = worker_subplan_states_.find(agent_id);
            if (state_it != worker_subplan_states_.end()) {
                if (worker_finished_[agent_id]) {
                    updateAgentStatus(agent_id, "done");
                } else if (state_it->second.synthesis_started) {
                    updateAgentStatus(agent_id, "synthesizing");
                } else if (state_it->second.subworkers_launched) {
                    updateAgentStatus(agent_id, "supervising");
                } else {
                    updateAgentStatus(agent_id, "planning");
                }
            } else {
                updateAgentStatus(agent_id, "working");
            }
        } else if (isSubworkerId(agent_id)) {
            updateAgentStatus(agent_id, "working");
        } else {
            updateAgentStatus(agent_id, "working");
        }

        pending_agent_resumes_.erase(it);
        ++resumed;
    }
    return resumed;
}

void AppWindow::monitorConnectivityAndResume() {
    // Only probe when there's a reason to: either we think the network is down,
    // or there are agents waiting for connectivity.  When the network is healthy
    // and nothing is waiting, skip the (expensive) HTTP probe entirely.
    bool have_waiting_resumes = false;
    for (const auto& [id, pending] : pending_agent_resumes_) {
        if (pending.wait_for_network) {
            have_waiting_resumes = true;
            break;
        }
    }
    if (network_available_ && !have_waiting_resumes) {
        return;
    }

    // Skip if a background probe is already in flight.
    if (network_probe_in_flight_.exchange(true)) {
        return;
    }

    HWND hwnd = hwnd_;
    std::thread([this, hwnd]() {
        bool raw_online = probeNetworkAvailability();
        // Post result back to the UI thread — WPARAM carries the probe result.
        PostMessageW(hwnd, WM_NETWORK_RESULT, raw_online ? 1 : 0, 0);
    }).detach();
}

void AppWindow::maybeRecoverStalledAgents() {
    if (phase_ == Phase::Idle || phase_ == Phase::Complete) {
        return;
    }

    const unsigned long long idle_threshold_ms =
        envUnsignedLongLongOrDefault("WIZARD_TEAM_APP_STALLED_IDLE_MS", kStalledRunRecoveryIdleMs);
    const unsigned long long runtime_threshold_ms =
        envUnsignedLongLongOrDefault("WIZARD_TEAM_APP_STALLED_RUNTIME_MS", kStalledRunRecoveryRuntimeMs);
    const unsigned long long server_wait_threshold_ms =
        envUnsignedLongLongOrDefault("WIZARD_TEAM_APP_SERVER_WAIT_RECOVERY_MS", kServerWaitRecoveryMs);
    const unsigned long long leader_server_wait_threshold_ms =
        envUnsignedLongLongOrDefault("WIZARD_TEAM_APP_LEADER_SERVER_WAIT_RECOVERY_MS", kLeaderServerWaitRecoveryMs);
    const unsigned long long cooldown_ms =
        envUnsignedLongLongOrDefault("WIZARD_TEAM_APP_STALLED_COOLDOWN_MS", kStalledRunRecoveryCooldownMs);
    const double max_cpu_percent =
        envDoubleOrDefault("WIZARD_TEAM_APP_STALLED_CPU_MAX_PERCENT", 1.0);
    const int max_recoveries_without_progress = std::max(
        0, static_cast<int>(envUnsignedLongLongOrDefault(
            "WIZARD_TEAM_APP_MAX_STALL_RECOVERIES_WITHOUT_PROGRESS",
            static_cast<unsigned long long>(kMaxStallRecoveriesWithoutProgress))));

    unsigned long long now_tick = static_cast<unsigned long long>(GetTickCount64());
    bool recovered_any = false;

    std::vector<const TreeAgent*> flat;
    flattenTreeAgents(tree_agents_, flat);
    for (const TreeAgent* agent : flat) {
        if (!agent) {
            continue;
        }

        const std::string& agent_id = agent->id;
        AgentProcess* proc = latestProcessForAgent(agent_id);
        if (!proc || proc->isDone()) {
            agent_last_stall_recovery_tick_.erase(agent_id);
            agent_stall_output_size_.erase(agent_id);
            agent_stall_recovery_count_.erase(agent_id);
            agent_stall_recovery_scope_.erase(agent_id);
            agent_stall_progress_marker_.erase(agent_id);
            continue;
        }
        // Legacy pipe processes don't use the exec transport mechanisms
        // (awaitingResponse, serverWait, etc.).  Apply a simple runtime-based
        // stall check: if the process has been running longer than the runtime
        // threshold with no output growth, consider it stalled.
        if (!proc->usesExecTransport() && proc->backend == SessionBackend::LegacyPipe) {
            unsigned long long run_ms = proc->runDurationMs();
            unsigned long long idle_ms = proc->idleDurationMs();
            if (run_ms >= runtime_threshold_ms && idle_ms >= idle_threshold_ms) {
                auto last_tick_it = agent_last_stall_recovery_tick_.find(agent_id);
                if (last_tick_it != agent_last_stall_recovery_tick_.end() &&
                    (now_tick - last_tick_it->second) < cooldown_ms) {
                    continue;
                }
                int recovery_count = 0;
                if (auto it = agent_stall_recovery_count_.find(agent_id);
                    it != agent_stall_recovery_count_.end()) {
                    recovery_count = it->second;
                }
                if (recovery_count >= max_recoveries_without_progress) {
                    continue;
                }
                if (proc->abortStalledRun("legacy pipe stalled: no output for " +
                        std::to_string(idle_ms / 1000) + "s, runtime " +
                        std::to_string(run_ms / 1000) + "s")) {
                    agent_last_stall_recovery_tick_[agent_id] = now_tick;
                    agent_stall_recovery_count_[agent_id] = recovery_count + 1;
                    std::wstring label = agent->label.empty()
                        ? displayNameForAgentId(agent_id) : agent->label;
                    addChatLine(L"System",
                        L"Health watchdog killed stalled legacy pipe process for " + label + L".",
                        kErrorColor);
                    recovered_any = true;
                }
            }
            continue;
        }
        if (!proc->usesExecTransport()) {
            agent_last_stall_recovery_tick_.erase(agent_id);
            agent_stall_output_size_.erase(agent_id);
            agent_stall_recovery_count_.erase(agent_id);
            agent_stall_recovery_scope_.erase(agent_id);
            agent_stall_progress_marker_.erase(agent_id);
            continue;
        }

        if (hasPendingResume(agent_id)) {
            continue;
        }

        const bool leader_oversight_scope =
            isLeaderId(agent_id) && startsWith(proc->activeTaskTag(), "oversight-");
        const std::string progress_marker =
            leader_oversight_scope ? buildLeaderSupervisionProgressMarker(agent_id) : std::string{};
        const bool tracked_leader_scope =
            agent_stall_recovery_scope_.find(agent_id) != agent_stall_recovery_scope_.end() &&
            agent_stall_recovery_scope_[agent_id] == "leader-oversight";
        bool recovered_progress = false;
        if (tracked_leader_scope) {
            auto marker_it = agent_stall_progress_marker_.find(agent_id);
            if (marker_it != agent_stall_progress_marker_.end()) {
                std::string current_marker =
                    progress_marker.empty() ? buildLeaderSupervisionProgressMarker(agent_id) : progress_marker;
                recovered_progress = marker_it->second != current_marker;
            }
        }

        if (!proc->awaitingResponse()) {
            size_t output_size = meaningfulOutputSize(proc);
            auto size_it = agent_stall_output_size_.find(agent_id);
            if (recovered_progress ||
                (size_it != agent_stall_output_size_.end() && output_size > size_it->second &&
                 !tracked_leader_scope)) {
                agent_stall_output_size_.erase(size_it);
                agent_stall_recovery_count_.erase(agent_id);
                agent_stall_recovery_scope_.erase(agent_id);
                agent_stall_progress_marker_.erase(agent_id);
            }
            agent_last_stall_recovery_tick_.erase(agent_id);
            continue;
        }

        unsigned long long idle_ms = proc->idleDurationMs();
        unsigned long long run_ms = proc->runDurationMs();
        unsigned long long server_wait_ms = proc->serverWaitDurationMs();
        bool server_waiting = proc->waitingForServerReply();
        unsigned long long effective_server_wait_threshold_ms = server_wait_threshold_ms;
        if (isLeaderId(agent_id)) {
            effective_server_wait_threshold_ms =
                std::min(effective_server_wait_threshold_ms, leader_server_wait_threshold_ms);
        }
        double cpu_percent = proc->sampleCpuUsagePercent();
        bool stalled = false;
        if (server_waiting) {
            stalled = idle_ms >= idle_threshold_ms &&
                server_wait_ms >= effective_server_wait_threshold_ms;
        } else {
            stalled = idle_ms >= idle_threshold_ms &&
                run_ms >= runtime_threshold_ms &&
                cpu_percent <= max_cpu_percent;
        }
        if (!stalled) {
            size_t output_size = meaningfulOutputSize(proc);
            auto size_it = agent_stall_output_size_.find(agent_id);
            if (recovered_progress ||
                (size_it != agent_stall_output_size_.end() && output_size > size_it->second &&
                 !tracked_leader_scope)) {
                agent_stall_output_size_.erase(size_it);
                agent_stall_recovery_count_.erase(agent_id);
                agent_stall_recovery_scope_.erase(agent_id);
                agent_stall_progress_marker_.erase(agent_id);
            }
            agent_last_stall_recovery_tick_.erase(agent_id);
            continue;
        }

        size_t output_size = meaningfulOutputSize(proc);
        auto size_it = agent_stall_output_size_.find(agent_id);
        if (size_it != agent_stall_output_size_.end() && output_size > size_it->second && !tracked_leader_scope) {
            size_it->second = output_size;
            agent_stall_recovery_count_[agent_id] = 0;
        }

        int recovery_count = agent_stall_recovery_count_[agent_id];
        if (recovery_count >= max_recoveries_without_progress) {
            agent_last_stall_recovery_tick_[agent_id] = now_tick;
            continue;
        }

        auto cooldown_it = agent_last_stall_recovery_tick_.find(agent_id);
        if (cooldown_it != agent_last_stall_recovery_tick_.end() &&
            now_tick > cooldown_it->second &&
            now_tick - cooldown_it->second < cooldown_ms) {
            continue;
        }

        std::ostringstream reason;
        if (server_waiting) {
            reason << "request already accepted by Codex; waiting for server reply for "
                   << (server_wait_ms / 1000ULL) << "s with no new protocol output";
            if (isLeaderId(agent_id) && effective_server_wait_threshold_ms < server_wait_threshold_ms) {
                reason << " on a leader supervision turn";
            }
        } else if (idle_ms >= idle_threshold_ms) {
            reason << "no output for " << (idle_ms / 1000ULL)
                   << "s with low CPU (" << std::fixed << std::setprecision(1)
                   << cpu_percent << "%)";
        } else {
            reason << "run timeout after " << (run_ms / 1000ULL)
                   << "s with low CPU (" << std::fixed << std::setprecision(1)
                   << cpu_percent << "%)";
        }

        if (!proc->abortStalledRun(reason.str())) {
            continue;
        }

        agent_last_stall_recovery_tick_[agent_id] = now_tick;
        agent_stall_output_size_[agent_id] = output_size;
        agent_stall_recovery_count_[agent_id] = recovery_count + 1;
        agent_stall_recovery_scope_[agent_id] = leader_oversight_scope ? "leader-oversight" : "";
        if (leader_oversight_scope) {
            agent_stall_progress_marker_[agent_id] = progress_marker;
        } else {
            agent_stall_progress_marker_.erase(agent_id);
        }
        std::wstring label = agent->label.empty() ? displayNameForAgentId(agent_id) : agent->label;
        addChatLine(L"System",
            L"Health watchdog restarted stalled work for " + label + L".",
            kErrorColor);

        // Escalate subworker model if repeatedly stalled on a weaker model
        if (isSubworkerId(agent_id)) {
            maybeEscalateSubworkerModel(agent_id, "stalled", recovery_count + 1);
        }

        if (proc->hasFinishedRun() && !proc->completionHandled) {
            handleAgentTermination(proc->id);
            markRuntimeSessionCompletionHandled(proc->id);
        }
        recovered_any = true;
    }

    if (recovered_any) {
        if (network_available_ && !pending_agent_resumes_.empty()) {
            resumePendingAgentPrompts(L"System", true);
        }
    }
}

bool AppWindow::agentHasActiveOrPendingTurn(const std::string& agent_id) const {
    if (agent_id.empty()) {
        return false;
    }
    if (hasPendingResume(agent_id)) {
        return true;
    }

    AgentProcess* proc = latestProcessForAgent(agent_id);
    if (!proc) {
        return false;
    }
    if (proc->usesExecTransport()) {
        return proc->awaitingResponse() || (proc->hasFinishedRun() && !proc->completionHandled);
    }
    // Legacy processes: also count finished-but-unhandled as active to prevent
    // the state audit from re-triggering work before the response is processed.
    return !proc->isDone() || (proc->hasFinishedRun() && !proc->completionHandled);
}

std::string AppWindow::buildLeaderSupervisionProgressMarker(const std::string& leader_id) const {
    if (!isLeaderId(leader_id)) {
        return {};
    }

    std::ostringstream marker;
    marker << "phase=" << currentPhaseLabel()
           << ";workers_done=" << workers_done_
           << ";plan_pending=" << (plan_review_pending_ ? 1 : 0)
           << ";synthesis=" << synthesis_result_.size()
           << ";validation=" << validation_result_.size();

    auto append_subject = [&](const std::string& subject_id) {
        bool finished = false;
        if (auto finished_it = worker_finished_.find(subject_id); finished_it != worker_finished_.end()) {
            finished = finished_it->second;
        }
        marker << ";" << subject_id
               << ":done=" << (finished ? 1 : 0)
               << ":resume=" << (hasPendingResume(subject_id) ? 1 : 0)
               << ":transcript=" << buildAgentTranscript(subject_id).size();
        if (auto completed_it = last_completed_response_.find(subject_id);
            completed_it != last_completed_response_.end()) {
            marker << ":result=" << completed_it->second.size();
        }
        if (auto review_it = completion_review_states_.find(subject_id);
            review_it != completion_review_states_.end()) {
            const auto& review = review_it->second;
            marker << ":primary=" << (review.primary_review_complete ? 1 : 0)
                   << ":primary_revise=" << (review.primary_wants_revision ? 1 : 0)
                   << ":secondary=" << (review.secondary_review_complete ? 1 : 0)
                   << ":secondary_revise=" << (review.secondary_wants_revision ? 1 : 0);
        }
        if (auto subplan_it = worker_subplan_states_.find(subject_id);
            subplan_it != worker_subplan_states_.end()) {
            const auto& subplan = subplan_it->second;
            marker << ":plan=" << subplan.plan.size()
                   << ":launch=" << (subplan.subworkers_launched ? 1 : 0)
                   << ":synth=" << (subplan.synthesis_started ? 1 : 0)
                   << ":er=" << (subplan.erasmus_review_complete ? 1 : 0)
                   << ":fr=" << (subplan.fenrus_review_complete ? 1 : 0)
                   << ":er_revise=" << (subplan.erasmus_wants_revision ? 1 : 0)
                   << ":fr_revise=" << (subplan.fenrus_wants_revision ? 1 : 0);
        }
    };

    for (const auto& subject_id : superviseeIds(leader_id)) {
        append_subject(subject_id);
    }
    if (phase_ == Phase::Planning || phase_ == Phase::Synthesis || phase_ == Phase::Validation) {
        marker << ";erasmus_history=" << erasmus_history_.size()
               << ";fenrus_history=" << fenrus_history_.size();
    }
    return marker.str();
}

bool AppWindow::restoreMissingPendingResumeState() {
    unsigned long long now_tick = static_cast<unsigned long long>(GetTickCount64());
    bool changed = false;

    auto queue_pending = [&](const std::string& agent_id,
                             const std::string& prompt,
                             const std::string& tag,
                             const std::string& detail,
                             bool automatic_retry) {
        if (agent_id.empty() || prompt.empty() || tag.empty() || hasPendingResume(agent_id) ||
            completionReviewReachedLimit(agent_id)) {
            return;
        }

        PendingResume pending{
            .prompt = prompt,
            .tag = tag,
            .detail = detail,
            .wait_for_network = automatic_retry && !network_available_,
            .automatic_retry = automatic_retry,
            .resume_attempts = 0,
            .queued_tick = now_tick,
            .next_retry_tick = (automatic_retry && network_available_)
                ? (now_tick + automaticResumeRetryDelayMs(0))
                : 0,
        };
        pending_agent_resumes_[agent_id] = std::move(pending);
        updateAgentStatus(agent_id, "paused");
        appendStateAuditIssueMarkdown(
            run_artifact_dir_,
            "Reconstructed Missing Pending Resume",
            "Recovered a missing pending-resume record for `" + agent_id + "`.\n\n"
            "Detail: " + detail + "\n"
            "Tag: `" + tag + "`");
        changed = true;
    };

    for (auto* proc : agents_.getAll()) {
        if (!proc || !proc->usesExecTransport()) {
            continue;
        }

        std::string agent_id = resolveAgentIdForProcess(proc->id);
        if (agent_id.empty() || hasPendingResume(agent_id)) {
            continue;
        }
        if (completionReviewReachedLimit(agent_id)) {
            proc->clearFailedRun();
            continue;
        }
        if (latestProcessForAgent(agent_id) != proc) {
            continue;
        }

        if (auto failed = proc->failedRun()) {
            queue_pending(
                agent_id,
                failed->prompt,
                failed->tag,
                failed->detail,
                failed->likely_transient ||
                    looksLikeRecoverableCodexExecArgvBug(failed->detail));
            proc->clearFailedRun();
            continue;
        }

        if (proc->awaitingResponse()) {
            continue;
        }
    }

    for (const auto& [proc_id, tag] : legacy_prompt_tags_) {
        auto agent_it = legacy_prompt_agents_.find(proc_id);
        auto prompt_it = legacy_prompt_bodies_.find(proc_id);
        if (agent_it == legacy_prompt_agents_.end() || prompt_it == legacy_prompt_bodies_.end()) {
            continue;
        }
        AgentProcess* proc = agents_.get(proc_id);
        if (!proc || proc->backend != SessionBackend::LegacyPipe) {
            continue;
        }
        const std::string& agent_id = agent_it->second;
        if (agent_id.empty() || tag.empty() || hasPendingResume(agent_id)) {
            continue;
        }
        if (completionReviewReachedLimit(agent_id)) {
            continue;
        }
        if (latestProcessForAgent(agent_id) != proc) {
            continue;
        }
        queue_pending(
            agent_id,
            prompt_it->second,
            tag,
            "This legacy turn was interrupted when Team App closed. Continue to rerun this step.",
            false);
    }

    return changed;
}

bool AppWindow::ensureSubplanReviewActive(const std::string& worker_id) {
    auto it = worker_subplan_states_.find(worker_id);
    if (it == worker_subplan_states_.end()) {
        return false;
    }

    WorkerSubplanState& state = it->second;
    if (worker_finished_[worker_id] || state.subworkers_launched || state.synthesis_started) {
        return false;
    }

    ReviewDecision erasmus_decision = parseReviewDecision(
        state.erasmus_review, "decision: approve", "decision: revise");
    ReviewDecision fenrus_decision = parseReviewDecision(
        state.fenrus_review, "decision: approve", "decision: revise");
    if (state.erasmus_review_complete && erasmus_decision == ReviewDecision::Unknown) {
        state.erasmus_review_complete = false;
        state.erasmus_wants_revision = false;
        appendStateAuditIssueMarkdown(
            run_artifact_dir_,
            "Recovered Non-Actionable Worker Subplan Review",
            "Discarded Erasmus's saved sub-plan review for `" + worker_id + "` because it did not contain `DECISION: APPROVE` or `DECISION: REVISE`.");
    }
    if (state.fenrus_review_complete && fenrus_decision == ReviewDecision::Unknown) {
        state.fenrus_review_complete = false;
        state.fenrus_wants_revision = false;
        appendStateAuditIssueMarkdown(
            run_artifact_dir_,
            "Recovered Non-Actionable Worker Subplan Review",
            "Discarded Fenrus's saved sub-plan review for `" + worker_id + "` because it did not contain `DECISION: APPROVE` or `DECISION: REVISE`.");
    }

    if (state.plan.empty()) {
        if (!agentHasActiveOrPendingTurn(worker_id)) {
            launchWorkerPlanning(worker_id);
            appendStateAuditIssueMarkdown(
                run_artifact_dir_,
                "Recovered Missing Worker Planning Turn",
                "Re-launched the missing planning turn for `" + worker_id + "` because execution state existed without an active or pending planning prompt.");
            return true;
        }
        return false;
    }

    if (!state.erasmus_review_complete) {
        if (!agentHasActiveOrPendingTurn("erasmus")) {
            std::string prompt = buildWorkerSubplanReviewPrompt(worker_id, "erasmus");
            if (!prompt.empty()) {
                routePromptToAgent(
                    "erasmus",
                    prompt,
                    L"System",
                    false,
                    "erasmus-review-" + worker_id + "-subplan");
                updateAgentStatus(worker_id, "planning");
                appendStateAuditIssueMarkdown(
                    run_artifact_dir_,
                    "Recovered Missing Worker Subplan Review",
                    "Reconstructed the Erasmus sub-plan review turn for `" + worker_id + "` because the worker sub-plan existed without a live review prompt.");
                return true;
            }
        }
        return false;
    }

    if (!state.fenrus_review_complete) {
        if (!agentHasActiveOrPendingTurn("fenrus")) {
            std::string prompt = buildWorkerSubplanReviewPrompt(worker_id, "fenrus");
            if (!prompt.empty()) {
                routePromptToAgent(
                    "fenrus",
                    prompt,
                    L"System",
                    false,
                    "fenrus-review-" + worker_id + "-subplan");
                updateAgentStatus(worker_id, "planning");
                appendStateAuditIssueMarkdown(
                    run_artifact_dir_,
                    "Recovered Missing Worker Subplan Review",
                    "Reconstructed the Fenrus sub-plan review turn for `" + worker_id + "` because Erasmus review was complete but the second review turn was missing.");
                return true;
            }
        }
        return false;
    }

    erasmus_decision = parseReviewDecision(
        state.erasmus_review, "decision: approve", "decision: revise");
    fenrus_decision = parseReviewDecision(
        state.fenrus_review, "decision: approve", "decision: revise");
    if ((erasmus_decision == ReviewDecision::Revise ||
         fenrus_decision == ReviewDecision::Revise) &&
        agentHasActiveOrPendingTurn(worker_id)) {
        return false;
    }

    finishWorkerSubplanReview(worker_id);
    appendStateAuditIssueMarkdown(
        run_artifact_dir_,
        "Recovered Worker Subplan Transition",
        "Completed the missing sub-plan transition for `" + worker_id + "` after both review states were already present.");
    return true;
}

bool AppWindow::ensureCompletionReviewActive(const std::string& subject_id) {
    auto it = completion_review_states_.find(subject_id);
    if (it == completion_review_states_.end()) {
        return false;
    }
    if (worker_finished_[subject_id]) {
        completion_review_states_.erase(it);
        review_recovery_next_tick_.erase(subject_id);
        review_recovery_attempts_.erase(subject_id);
        return true;
    }
    if (!last_completed_response_.contains(subject_id)) {
        return false;
    }

    // Exponential cooldown to avoid burning tokens on repeated recovery dispatches.
    // Backoff: 5s → 15s → 30s → 60s → 120s (capped).
    {
        unsigned long long now_tick = static_cast<unsigned long long>(GetTickCount64());
        auto next_it = review_recovery_next_tick_.find(subject_id);
        if (next_it != review_recovery_next_tick_.end() && now_tick < next_it->second) {
            return false;
        }
        // Cooldown will be updated when the recovery actually dispatches (below).
    }

    auto queue_rework = [&](const std::string& review_text) {
        CompletionReviewState& state = it->second;
        if (agentHasActiveOrPendingTurn(subject_id)) {
            return false;
        }

        std::string prompt;
        if (isSubworkerId(subject_id)) {
            std::string parent_worker = parentWorkerIdForSubworker(subject_id);
            auto plan_it = worker_subplan_states_.find(parent_worker);
            std::string assignment = plan_it == worker_subplan_states_.end() ? std::string{} : plan_it->second.assignment;
            std::string plan = plan_it == worker_subplan_states_.end() ? std::string{} : plan_it->second.plan;
            int subworker_index = 0;
            if (size_t dash = subject_id.rfind('-'); dash != std::string::npos) {
                subworker_index = std::max(0, std::atoi(subject_id.substr(dash + 1).c_str()));
            }
            std::string section = (plan_it == worker_subplan_states_.end() || subworker_index <= 0)
                ? std::string{}
                : extractSubworkerSection(plan_it->second.plan, subworker_index);

            prompt =
                "You are " + promptIdentityForAgent(subject_id) + " inside Wizard Team App. "
                "Execute your subtask directly in the target project again. "
                "Your previous result was not approved. Improve the work accordingly, verify the corrected result, "
                "and summarize only what you directly completed.\n\n"
                "Original task:\n" + current_task_utf8_ + "\n\n"
                "Your parent worker assignment:\n" + assignment + "\n\n"
                "Approved worker sub-plan:\n" + plan + "\n\n"
                "Your subworker section:\n" + section + "\n\n"
                "Previous result:\n" + last_completed_response_[subject_id] + "\n\n"
                "Review feedback:\n" + review_text;
        } else if (isPrimaryWorkerId(subject_id)) {
            auto plan_it = worker_subplan_states_.find(subject_id);
            std::string assignment = plan_it == worker_subplan_states_.end() ? std::string{} : plan_it->second.assignment;
            std::string plan = plan_it == worker_subplan_states_.end() ? std::string{} : plan_it->second.plan;

            prompt =
                "You are " + promptIdentityForAgent(subject_id) + " inside Wizard Team App. "
                "Your current result for your worker assignment was not approved before acceptance. "
                "Improve the work for your assignment directly as needed, verify the corrected result, "
                "and return one concise updated result for Erasmus.\n\n"
                "Original task:\n" + current_task_utf8_ + "\n\n"
                "Your assignment from Erasmus:\n" + assignment + "\n\n"
                "Approved worker sub-plan:\n" + plan + "\n\n"
                "Previous result:\n" + last_completed_response_[subject_id] + "\n\n"
                "Review feedback:\n" + review_text;
        } else {
            return false;
        }

        routePromptToAgent(subject_id, prompt, L"System", false, subject_id + "-rework");
        updateAgentStatus(subject_id, "working");
        markRelevantSupervisorsDirty(subject_id);
        appendStateAuditIssueMarkdown(
            run_artifact_dir_,
            "Recovered Missing Rework Turn",
            "Reconstructed the missing revision turn for `" + subject_id + "` because review feedback requested changes but no active or pending rework prompt existed.");
        return true;
    };

    auto finalize_approved = [&]() {
        worker_finished_[subject_id] = true;
        completion_review_states_.erase(subject_id);
        review_recovery_next_tick_.erase(subject_id);
        review_recovery_attempts_.erase(subject_id);
        updateAgentStatus(subject_id, "done");
        if (isSubworkerId(subject_id)) {
            std::string parent_worker = parentWorkerIdForSubworker(subject_id);
            if (!parent_worker.empty() && areAllSubworkersDone(parent_worker)) {
                onSubworkersDone(parent_worker);
            }
            return;
        }

        int completed_workers = 0;
        for (const auto& worker_id : { std::string("worker-1"), std::string("worker-2"), std::string("worker-3") }) {
            if (worker_finished_[worker_id]) {
                ++completed_workers;
            }
        }
        workers_done_ = completed_workers;
        if (workers_done_ >= kWorkerCount && phase_ == Phase::Execution) {
            onWorkersDone();
        }
        appendStateAuditIssueMarkdown(
            run_artifact_dir_,
            "Recovered Completion Approval",
            "Finalized the already-approved result for `" + subject_id + "` because the review state had completed but the acceptance transition was missing.");
    };

    auto pass_through_limit = [&](const std::string& reviewer_id, const std::string& review_text) {
        pending_agent_resumes_.erase(subject_id);
        addChatLine(
            L"System",
            displayNameForAgentId(reviewer_id) + L" still requested revisions for " +
                displayNameForAgentId(subject_id) + L" after " +
                std::to_wstring(kMaxReviewRounds) +
                L" review rounds. Team App is proceeding with the latest result so supervisors can redirect later.",
            kErrorColor);
        appendStateAuditIssueMarkdown(
            run_artifact_dir_,
            "Passed Through Completion Review Limit",
            "Accepted `" + subject_id + "` after reviewer `" + reviewer_id +
                "` still requested revisions at the review limit.\n\nLatest review:\n" + review_text +
                "\n\nThe result now proceeds automatically, and supervisors may still redirect later.");
        finalize_approved();
        return true;
    };

    CompletionReviewState& state = it->second;
    if (state.primary_reviewer.empty()) {
        startCompletionReview(subject_id);
        appendStateAuditIssueMarkdown(
            run_artifact_dir_,
            "Recovered Missing Completion Review State",
            "Rebuilt the completion-review state for `" + subject_id + "` because a completed result existed without reviewer ownership.");
        return true;
    }

    if (!state.primary_review_complete) {
        std::string review_tag = subject_id + "-review-by-" + state.primary_reviewer;
        // Check if the review is already active or queued on the reviewer's process.
        AgentProcess* reviewer_proc = latestProcessForAgent(state.primary_reviewer);
        bool review_already_dispatched = reviewer_proc &&
            reviewer_proc->hasTagActiveOrQueued(review_tag);
        if (!review_already_dispatched && !hasPendingResume(state.primary_reviewer)) {
            std::string prompt = buildCompletionReviewPrompt(subject_id, state.primary_reviewer, &state);
            if (!prompt.empty()) {
                routePromptToAgent(
                    state.primary_reviewer,
                    prompt,
                    L"System",
                    false,
                    review_tag);
                updateAgentStatus(subject_id, "reviewing");
                appendStateAuditIssueMarkdown(
                    run_artifact_dir_,
                    "Recovered Missing Completion Review Turn",
                    "Reconstructed the primary completion review turn for `" + subject_id + "` on reviewer `" + state.primary_reviewer + "`.");
                // Update exponential cooldown timer.
                {
                    int attempts = ++review_recovery_attempts_[subject_id];
                    constexpr unsigned long long delays[] = {5000, 15000, 30000, 60000, 120000};
                    unsigned long long delay = delays[std::min(attempts - 1, 4)];
                    review_recovery_next_tick_[subject_id] = static_cast<unsigned long long>(GetTickCount64()) + delay;
                }
                return true;
            }
        }
        return false;
    }

    if (state.primary_wants_revision) {
        if (state.review_round >= kMaxReviewRounds) {
            return pass_through_limit(state.primary_reviewer, state.primary_review);
        }
        bool reworked = queue_rework(state.primary_review);
        if (reworked) {
            int attempts = ++review_recovery_attempts_[subject_id];
            constexpr unsigned long long delays[] = {5000, 15000, 30000, 60000, 120000};
            unsigned long long delay = delays[std::min(attempts - 1, 4)];
            review_recovery_next_tick_[subject_id] = static_cast<unsigned long long>(GetTickCount64()) + delay;
        }
        return reworked;
    }

    if (!state.secondary_reviewer.empty()) {
        if (!state.secondary_review_complete) {
            std::string review_tag = subject_id + "-review-by-" + state.secondary_reviewer;
            AgentProcess* reviewer_proc = latestProcessForAgent(state.secondary_reviewer);
            bool review_already_dispatched = reviewer_proc &&
                reviewer_proc->hasTagActiveOrQueued(review_tag);
            if (!review_already_dispatched && !hasPendingResume(state.secondary_reviewer)) {
                std::string prompt = buildCompletionReviewPrompt(subject_id, state.secondary_reviewer, &state);
                if (!prompt.empty()) {
                    routePromptToAgent(
                        state.secondary_reviewer,
                        prompt,
                        L"System",
                        false,
                        review_tag);
                    updateAgentStatus(subject_id, "reviewing");
                    appendStateAuditIssueMarkdown(
                        run_artifact_dir_,
                        "Recovered Missing Completion Review Turn",
                        "Reconstructed the secondary completion review turn for `" + subject_id + "` on reviewer `" + state.secondary_reviewer + "`.");
                    // Update exponential cooldown timer.
                    {
                        int attempts = ++review_recovery_attempts_[subject_id];
                        constexpr unsigned long long delays[] = {5000, 15000, 30000, 60000, 120000};
                        unsigned long long delay = delays[std::min(attempts - 1, 4)];
                        review_recovery_next_tick_[subject_id] = static_cast<unsigned long long>(GetTickCount64()) + delay;
                    }
                    return true;
                }
            }
            return false;
        }

        if (state.secondary_wants_revision) {
            if (state.review_round >= kMaxReviewRounds) {
                return pass_through_limit(state.secondary_reviewer, state.secondary_review);
            }
            bool reworked = queue_rework(state.secondary_review);
            if (reworked) {
                int attempts = ++review_recovery_attempts_[subject_id];
                constexpr unsigned long long delays[] = {5000, 15000, 30000, 60000, 120000};
                unsigned long long delay = delays[std::min(attempts - 1, 4)];
                review_recovery_next_tick_[subject_id] = static_cast<unsigned long long>(GetTickCount64()) + delay;
            }
            return reworked;
        }
    }

    finalize_approved();
    return true;
}

bool AppWindow::ensureCriticalReviewTurnsActive() {
    bool changed = false;

    if (run_mode_ == TeamRunMode::Full && phase_ == Phase::Execution) {
        for (const auto& worker_id : { std::string("worker-1"), std::string("worker-2"), std::string("worker-3") }) {
            changed = ensureSubplanReviewActive(worker_id) || changed;
        }

        // Detect workers whose subworkers all finished but synthesis was never started.
        for (const auto& worker_id : { std::string("worker-1"), std::string("worker-2"), std::string("worker-3") }) {
            if (worker_finished_[worker_id]) {
                continue;
            }
            auto sp_it = worker_subplan_states_.find(worker_id);
            if (sp_it == worker_subplan_states_.end() ||
                !sp_it->second.subworkers_launched ||
                sp_it->second.synthesis_started) {
                continue;
            }
            if (areAllSubworkersDone(worker_id) && !agentHasActiveOrPendingTurn(worker_id)) {
                onSubworkersDone(worker_id);
                appendStateAuditIssueMarkdown(
                    run_artifact_dir_,
                    "Recovered Missing Worker Synthesis",
                    "Triggered synthesis for `" + worker_id + "` because all its subworkers "
                    "finished but synthesis was never started.");
                changed = true;
            }
        }
    }

    std::vector<std::string> stale_reviews;
    std::vector<std::string> missing_reviews;
    std::vector<std::string> review_subjects;
    review_subjects.reserve(completion_review_states_.size());
    for (const auto& [subject_id, _] : completion_review_states_) {
        review_subjects.push_back(subject_id);
        if (worker_finished_[subject_id]) {
            stale_reviews.push_back(subject_id);
        }
    }
    for (const auto& subject_id : stale_reviews) {
        completion_review_states_.erase(subject_id);
        review_recovery_next_tick_.erase(subject_id);
        review_recovery_attempts_.erase(subject_id);
        changed = true;
    }

    // Detect workers marked "done" while a subworker still has a pending review.
    // This can happen when a subworker's rework completes after the parent's synthesis
    // was already approved — the subworker re-enters review but the parent stays "done".
    if (run_mode_ == TeamRunMode::Full) {
        for (const auto& worker_id : { std::string("worker-1"), std::string("worker-2"), std::string("worker-3") }) {
            if (!worker_finished_[worker_id]) {
                continue;
            }
            for (const auto& child_id : directChildAgentIds(worker_id)) {
                if (completion_review_states_.contains(child_id) && !worker_finished_[child_id]) {
                    worker_finished_[worker_id] = false;
                    updateAgentStatus(worker_id, "reviewing_subworkers");
                    appendStateAuditIssueMarkdown(
                        run_artifact_dir_,
                        "Recovered Worker-Done-But-Subworker-In-Review",
                        "`" + worker_id + "` was marked done but `" + child_id +
                        "` still has a pending completion review. Reset worker to reviewing_subworkers.");
                    changed = true;
                    break;
                }
            }
        }
    }

    for (const auto& [subject_id, _] : last_completed_response_) {
        if ((!isSubworkerId(subject_id) && !isPrimaryWorkerId(subject_id)) ||
            worker_finished_[subject_id] ||
            completion_review_states_.contains(subject_id) ||
            agentHasActiveOrPendingTurn(subject_id)) {
            continue;
        }
        // Skip workers that are still in the subplan review flow — their
        // last_completed_response_ holds the subplan text, not a final result.
        if (isPrimaryWorkerId(subject_id)) {
            auto sp_it = worker_subplan_states_.find(subject_id);
            if (sp_it != worker_subplan_states_.end() && !sp_it->second.subworkers_launched) {
                continue;
            }
        }
        missing_reviews.push_back(subject_id);
    }
    for (const auto& subject_id : missing_reviews) {
        startCompletionReview(subject_id);
        appendStateAuditIssueMarkdown(
            run_artifact_dir_,
            "Recovered Missing Approval Flow",
            "Started a missing completion review for `" + subject_id + "` because a completed result existed but no acceptance flow was active.");
        changed = true;
    }

    review_subjects.clear();
    for (const auto& [subject_id, _] : completion_review_states_) {
        review_subjects.push_back(subject_id);
    }
    for (const auto& subject_id : review_subjects) {
        changed = ensureCompletionReviewActive(subject_id) || changed;
    }

    return changed;
}

bool AppWindow::ensurePhaseCriticalTurnActive() {
    if (phase_ == Phase::Idle || phase_ == Phase::Complete || current_task_utf8_.empty()) {
        return false;
    }

    auto build_initial_plan_prompt = [&]() {
        std::string project_note;
        if (!target_project_path_.empty()) {
            project_note =
                "\n\nProject path: " + target_project_path_ +
                "\nWork inside this directory. Use relative file paths from there.";
        }
        if (run_mode_ == TeamRunMode::Simple) {
            return
                "You are Wizard Erasmus, working with Fenrus in Team App simple mode. "
                "Create a concrete plan for the task without splitting it into worker or subworker assignments. "
                "Do not divide the plan for future delegation. Keep it directly actionable for one executor to carry out. "
                "Timebox reconnaissance aggressively: inspect only the minimum needed to produce a safe, workable plan in this response. "
                "Do not ask for permission; proceed directly. "
                "This is the planning stage only: do not execute the task yet and do not claim the work is already complete.\n\n"
                "Task:\n" + current_task_utf8_ + project_note;
        }
        return
            "You are Wizard Erasmus, leading a small software team in Team App. "
            "Create a concrete plan and break it into exactly three non-overlapping worker assignments. "
            "Use headings for Worker 1, Worker 2, and Worker 3. "
            "Timebox reconnaissance aggressively: inspect only the minimum needed to split the work safely, then produce the first workable plan in this response. "
            "Do not keep exploring once you can name the three workstreams; push deeper investigation into the workers. "
            "Do not ask for permission; proceed directly. "
            "This is the planning stage only: do not execute the task yet and do not claim the work is already complete.\n\n"
            "Task:\n" + current_task_utf8_ + project_note;
    };

    auto latest_plan_review_decision = [&]() {
        std::string history = toLowerCopy(fenrus_history_);
        size_t execute_pos = history.rfind("decision: execute");
        size_t revise_pos = history.rfind("decision: revise");
        if (execute_pos == std::string::npos && revise_pos == std::string::npos) {
            return 0;
        }
        if (execute_pos != std::string::npos &&
            (revise_pos == std::string::npos || execute_pos > revise_pos)) {
            return 1;
        }
        return -1;
    };

    auto build_plan_revise_prompt = [&]() {
        if (run_mode_ == TeamRunMode::Simple) {
            return
                "Fenrus reviewed your plan and requested revisions. "
                "Adjust the plan accordingly, keep it directly executable by one person, and do not split it into worker or subworker assignments.\n\n"
                "Return the revised plan in this response; do not continue broad repo exploration here.\n\n"
                "Fenrus review:\n" + fenrus_history_ + "\n\nCurrent plan:\n" + erasmus_plan_;
        }
        return
            "Fenrus reviewed your plan and requested revisions. "
            "Adjust the plan accordingly, keep exactly three worker assignments, and be concrete.\n\n"
            "Return the revised plan in this response; do not continue broad repo exploration here.\n\n"
            "Fenrus review:\n" + fenrus_history_ + "\n\nCurrent plan:\n" + erasmus_plan_;
    };

    if (run_mode_ == TeamRunMode::Full) {
        int completed_workers = 0;
        for (const auto& worker_id : { std::string("worker-1"), std::string("worker-2"), std::string("worker-3") }) {
            if (worker_finished_[worker_id]) {
                ++completed_workers;
            }
        }
        workers_done_ = completed_workers;

        if (workers_launched_ && (phase_ == Phase::Synthesis || phase_ == Phase::Validation)) {
            bool has_open_execution_work = workers_done_ < kWorkerCount;
            if (!has_open_execution_work) {
                for (const auto& [subject_id, _] : completion_review_states_) {
                    if (!worker_finished_[subject_id]) {
                        has_open_execution_work = true;
                        break;
                    }
                }
            }
            if (has_open_execution_work) {
                const std::string previous_phase = currentPhaseLabel();
                demoteToExecutionPhase(
                    "phase_recovered_to_execution",
                    L"Returned to execution because worker review reopened before completion.");
                appendStateAuditIssueMarkdown(
                    run_artifact_dir_,
                    "Recovered Premature Synthesis Or Validation Phase",
                    "Returned the run from `" + previous_phase +
                        "` to execution because worker review was still open.");
                return true;
            }
        }
    }

    switch (phase_) {
    case Phase::Planning:
        if (erasmus_plan_.empty()) {
            if (!agentHasActiveOrPendingTurn("erasmus")) {
                routePromptToAgent("erasmus", build_initial_plan_prompt(), L"System", false, "erasmus-plan");
                appendStateAuditIssueMarkdown(
                    run_artifact_dir_,
                    "Recovered Missing Initial Planning Turn",
                    "Reconstructed Erasmus's initial planning turn because the run was in planning phase with no saved plan and no active planning prompt.");
                return true;
            }
            return false;
        }
        if (plan_review_pending_) {
            if (!agentHasActiveOrPendingTurn("fenrus")) {
                std::string prompt = buildFenrusPlanReviewPrompt();
                if (!prompt.empty()) {
                    routePromptToAgent("fenrus", prompt, L"System", false, "fenrus-review");
                    appendStateAuditIssueMarkdown(
                        run_artifact_dir_,
                        "Recovered Missing Plan Review Turn",
                        "Reconstructed Fenrus's plan review turn because planning state indicated an outstanding review with no active or pending reviewer prompt.");
                    return true;
                }
            }
            return false;
        }
        if (!workers_launched_) {
            int decision = latest_plan_review_decision();
            if (decision < 0) {
                if (review_round_ >= kMaxReviewRounds) {
                    addChatLine(
                        L"System",
                        L"Fenrus still requested revisions after " +
                            std::to_wstring(kMaxReviewRounds) +
                            L" plan review rounds. Team App is proceeding with the current plan so supervisors can redirect execution later.",
                        kErrorColor,
                        true);
                    if (run_mode_ == TeamRunMode::Simple) {
                        launchSimpleExecution();
                    } else {
                        spawnWorkers(erasmus_plan_);
                    }
                    appendStateAuditIssueMarkdown(
                        run_artifact_dir_,
                        "Passed Through Plan Review Limit",
                        "Advanced planning into execution after Fenrus still requested revisions at the plan review limit.");
                    updateAgentStatus("fenrus", leaderBaselineStatus("fenrus"));
                    updateAgentStatus("erasmus", leaderBaselineStatus("erasmus"));
                    return true;
                }
                if (!agentHasActiveOrPendingTurn("erasmus")) {
                    routePromptToAgent("erasmus", build_plan_revise_prompt(), L"System", false, "erasmus-adjust");
                    appendStateAuditIssueMarkdown(
                        run_artifact_dir_,
                        "Recovered Missing Plan Revision Turn",
                        "Reconstructed Erasmus's plan-revision turn because Fenrus had already requested revisions but no follow-up revision prompt was active.");
                    return true;
                }
                return false;
            }
            if (decision > 0) {
                if (run_mode_ == TeamRunMode::Simple) {
                    launchSimpleExecution();
                } else {
                    spawnWorkers(erasmus_plan_);
                }
                appendStateAuditIssueMarkdown(
                    run_artifact_dir_,
                    "Recovered Missing Planning Transition",
                    "Advanced planning into execution because approval was already recorded but the launch transition had not run.");
                return true;
            }
        }
        return false;
    case Phase::Execution:
        if (run_mode_ == TeamRunMode::Simple) {
            if (!simple_execution_agent_.empty() &&
                !worker_finished_[simple_execution_agent_] &&
                synthesis_result_.empty() &&
                !agentHasActiveOrPendingTurn(simple_execution_agent_)) {
                launchSimpleExecution();
                appendStateAuditIssueMarkdown(
                    run_artifact_dir_,
                    "Recovered Missing Simple Execution Turn",
                    "Re-launched the simple execution turn because execution phase existed without an active executor turn.");
                return true;
            }
            return false;
        }
        if (workers_done_ >= kWorkerCount &&
            completion_review_states_.empty() &&
            synthesis_result_.empty() &&
            !agentHasActiveOrPendingTurn(synthesisAgentId())) {
            onWorkersDone();
            appendStateAuditIssueMarkdown(
                run_artifact_dir_,
                "Recovered Missing Synthesis Transition",
                "Entered synthesis because all workers were already accepted but the synthesis transition had not executed.");
            return true;
        }
        return false;
    case Phase::Synthesis:
        if (run_mode_ == TeamRunMode::Full &&
            synthesis_result_.empty() &&
            workers_done_ >= kWorkerCount &&
            !agentHasActiveOrPendingTurn(synthesisAgentId())) {
            routePromptToAgent(
                synthesisAgentId(),
                buildFinalSynthesisPrompt(),
                L"System",
                false,
                "erasmus-synthesis");
            appendStateAuditIssueMarkdown(
                run_artifact_dir_,
                "Recovered Missing Synthesis Turn",
                "Reconstructed the final synthesis turn because synthesis phase existed without an active synthesis prompt.");
            return true;
        }
        return false;
    case Phase::Validation:
        if (!synthesis_result_.empty() &&
            validation_result_.empty() &&
            !agentHasActiveOrPendingTurn(validationAgentId())) {
            routePromptToAgent(
                validationAgentId(),
                buildFinalValidationPrompt(synthesis_result_),
                L"System",
                false,
                validationAgentId() + "-validation");
            appendStateAuditIssueMarkdown(
                run_artifact_dir_,
                "Recovered Missing Validation Turn",
                "Reconstructed the final validation turn because validation phase existed without an active validation prompt.");
            return true;
        }
        return false;
    case Phase::Idle:
    case Phase::Complete:
    default:
        return false;
    }
}

bool AppWindow::repairInconsistentAgentStates(StateAuditTrigger) {
    std::vector<StateAuditIssue> issues;
    std::vector<std::pair<std::string, std::string>> status_fixes;
    std::vector<const TreeAgent*> flat;
    flattenTreeAgents(tree_agents_, flat);
    for (const TreeAgent* agent : flat) {
        if (!agent) {
            continue;
        }
        std::string expected = derivedVisibleStatus(agent->id);
        if (agent->status != expected) {
            std::ostringstream detail;
            detail << "Rule: `" << stateAuditRuleCode(StateAuditRuleId::VisibleStatusMismatch) << "`\n\n"
                   << "- Agent: `" << agent->id << "`\n"
                   << "- Previous status: `" << agent->status << "`\n"
                   << "- Expected status: `" << expected << "`\n"
                   << "- Reason: " << buildAgentStatusReason(agent->id) << "\n";
            issues.push_back({
                StateAuditRuleId::VisibleStatusMismatch,
                agent->id,
                "Corrected visible agent state",
                detail.str(),
            });
            status_fixes.push_back({ agent->id, expected });
        }
    }

    for (const auto& [subject_id, state] : completion_review_states_) {
        if (worker_finished_.contains(subject_id) && worker_finished_.at(subject_id)) {
            std::ostringstream detail;
            detail << "Rule: `" << stateAuditRuleCode(StateAuditRuleId::StaleCompletionReview) << "`\n\n"
                   << "- Subject: `" << subject_id << "`\n"
                   << "- Review state persisted even though the subject was already marked approved.\n";
            issues.push_back({
                StateAuditRuleId::StaleCompletionReview,
                subject_id,
                "Cleared stale completion review state",
                detail.str(),
            });
            continue;
        }
        if (!state.primary_reviewer.empty() &&
            !state.primary_review_complete &&
            !agentHasActiveOrPendingTurn(state.primary_reviewer)) {
            std::ostringstream detail;
            detail << "Rule: `" << stateAuditRuleCode(StateAuditRuleId::MissingReviewerTurn) << "`\n\n"
                   << "- Subject: `" << subject_id << "`\n"
                   << "- Missing reviewer turn for `" << state.primary_reviewer << "` while approval is still pending.\n";
            issues.push_back({
                StateAuditRuleId::MissingReviewerTurn,
                subject_id,
                "Recovered missing reviewer turn",
                detail.str(),
            });
        } else if (!state.secondary_reviewer.empty() &&
                   state.primary_review_complete &&
                   !state.primary_wants_revision &&
                   !state.secondary_review_complete &&
                   !agentHasActiveOrPendingTurn(state.secondary_reviewer)) {
            std::ostringstream detail;
            detail << "Rule: `" << stateAuditRuleCode(StateAuditRuleId::MissingReviewerTurn) << "`\n\n"
                   << "- Subject: `" << subject_id << "`\n"
                   << "- Missing reviewer turn for `" << state.secondary_reviewer << "` while secondary approval is still pending.\n";
            issues.push_back({
                StateAuditRuleId::MissingReviewerTurn,
                subject_id,
                "Recovered missing secondary reviewer turn",
                detail.str(),
            });
        }
    }

    {
        std::set<std::string> session_ids;
        for (const auto& entry : recent_restore_entries_) {
            if (entry.session_id.empty()) {
                continue;
            }
            if (!session_ids.insert(entry.session_id).second) {
                std::ostringstream detail;
                detail << "Rule: `" << stateAuditRuleCode(StateAuditRuleId::DuplicateRestoreLineage) << "`\n\n"
                       << "- Duplicate recent-session lineage detected for session id `" << entry.session_id << "`.\n";
                issues.push_back({
                    StateAuditRuleId::DuplicateRestoreLineage,
                    entry.session_id,
                    "Refreshed recent restore entries after duplicate lineage detection",
                    detail.str(),
                });
                break;
            }
        }
    }

    bool recovered = false;
    for (const auto& [agent_id, expected] : status_fixes) {
        updateAgentStatus(agent_id, expected);
        recovered = true;
    }

    std::vector<std::string> stale_review_subjects;
    for (const auto& [subject_id, _] : completion_review_states_) {
        if (worker_finished_.contains(subject_id) && worker_finished_.at(subject_id)) {
            stale_review_subjects.push_back(subject_id);
        }
    }
    for (const auto& subject_id : stale_review_subjects) {
        completion_review_states_.erase(subject_id);
        review_recovery_next_tick_.erase(subject_id);
        review_recovery_attempts_.erase(subject_id);
        recovered = true;
    }

    bool has_duplicate_lineage = false;
    {
        std::set<std::string> session_ids;
        for (const auto& entry : recent_restore_entries_) {
            if (entry.session_id.empty()) {
                continue;
            }
            if (!session_ids.insert(entry.session_id).second) {
                has_duplicate_lineage = true;
                break;
            }
        }
    }
    if (has_duplicate_lineage) {
        refreshRecentRestoreEntries();
        recovered = true;
    }

    for (const auto& issue : issues) {
        appendStateAuditIssueMarkdown(
            run_artifact_dir_,
            "[" + stateAuditRuleCode(issue.id) + "] " + issue.title,
            issue.detail);
    }
    return recovered;
}

int AppWindow::countOpenStateAuditIssues() const {
    int count = 0;
    std::vector<const TreeAgent*> flat;
    flattenTreeAgents(tree_agents_, flat);
    for (const TreeAgent* agent : flat) {
        if (!agent) {
            continue;
        }
        if (agent->status != derivedVisibleStatus(agent->id)) {
            ++count;
        }
    }
    for (const auto& [subject_id, state] : completion_review_states_) {
        auto finished_it = worker_finished_.find(subject_id);
        bool finished = finished_it != worker_finished_.end() && finished_it->second;
        if (finished) {
            ++count;
            continue;
        }
        if (!state.primary_reviewer.empty() &&
            !state.primary_review_complete &&
            !agentHasActiveOrPendingTurn(state.primary_reviewer)) {
            ++count;
            continue;
        }
        if (!state.secondary_reviewer.empty() &&
            state.primary_review_complete &&
            !state.primary_wants_revision &&
            !state.secondary_review_complete &&
            !agentHasActiveOrPendingTurn(state.secondary_reviewer)) {
            ++count;
        }
    }
    std::set<std::string> session_ids;
    for (const auto& entry : recent_restore_entries_) {
        if (entry.session_id.empty()) {
            continue;
        }
        if (!session_ids.insert(entry.session_id).second) {
            ++count;
        }
    }
    return count;
}

bool AppWindow::forceRecoverBlockedState(StateAuditTrigger trigger) {
    if (trigger != StateAuditTrigger::Periodic || phase_ == Phase::Idle || phase_ == Phase::Complete) {
        return false;
    }

    const unsigned long long idle_threshold_ms =
        envUnsignedLongLongOrDefault("WIZARD_TEAM_APP_STATE_AUDIT_IDLE_MS", kStateAuditIdleMs);
    const unsigned long long runtime_threshold_ms =
        envUnsignedLongLongOrDefault("WIZARD_TEAM_APP_STATE_AUDIT_RUNTIME_MS", kStateAuditRuntimeMs);
    const unsigned long long server_wait_threshold_ms =
        envUnsignedLongLongOrDefault("WIZARD_TEAM_APP_STATE_AUDIT_SERVER_WAIT_MS", kStateAuditServerWaitMs);
    const unsigned long long cooldown_ms =
        envUnsignedLongLongOrDefault("WIZARD_TEAM_APP_STATE_AUDIT_COOLDOWN_MS", kStateAuditRecoveryCooldownMs);
    unsigned long long now_tick = static_cast<unsigned long long>(GetTickCount64());

    std::vector<std::string> critical_agents;
    auto push_critical = [&](const std::string& agent_id) {
        if (agent_id.empty() ||
            std::find(critical_agents.begin(), critical_agents.end(), agent_id) != critical_agents.end()) {
            return;
        }
        critical_agents.push_back(agent_id);
    };

    if (phase_ == Phase::Planning) {
        if (erasmus_plan_.empty()) {
            push_critical("erasmus");
        } else if (plan_review_pending_) {
            push_critical("fenrus");
        }
    }

    if (phase_ == Phase::Execution && run_mode_ == TeamRunMode::Full) {
        for (const auto& worker_id : { std::string("worker-1"), std::string("worker-2"), std::string("worker-3") }) {
            auto state_it = worker_subplan_states_.find(worker_id);
            if (worker_finished_[worker_id] || state_it == worker_subplan_states_.end()) {
                continue;
            }
            if (state_it->second.plan.empty()) {
                push_critical(worker_id);
            } else if (!state_it->second.erasmus_review_complete) {
                push_critical("erasmus");
            } else if (!state_it->second.fenrus_review_complete) {
                push_critical("fenrus");
            }
        }
        for (const auto& leader_id : executionSupervisorIds()) {
            AgentProcess* proc = latestProcessForAgent(leader_id);
            if (proc && proc->usesExecTransport() && startsWith(proc->activeTaskTag(), "oversight-")) {
                push_critical(leader_id);
            }
        }
    } else if (phase_ == Phase::Execution && run_mode_ == TeamRunMode::Simple) {
        push_critical(simple_execution_agent_);
        for (const auto& leader_id : executionSupervisorIds()) {
            AgentProcess* proc = latestProcessForAgent(leader_id);
            if (proc && proc->usesExecTransport() && startsWith(proc->activeTaskTag(), "oversight-")) {
                push_critical(leader_id);
            }
        }
    }

    for (const auto& [subject_id, state] : completion_review_states_) {
        if (worker_finished_[subject_id]) {
            continue;
        }
        if (!state.primary_review_complete) {
            push_critical(state.primary_reviewer);
        } else if (state.primary_wants_revision) {
            push_critical(subject_id);
        } else if (!state.secondary_reviewer.empty() && !state.secondary_review_complete) {
            push_critical(state.secondary_reviewer);
        } else if (state.secondary_wants_revision) {
            push_critical(subject_id);
        }
    }

    if ((phase_ == Phase::Execution || phase_ == Phase::Synthesis) &&
        run_mode_ == TeamRunMode::Full &&
        workers_done_ >= kWorkerCount &&
        synthesis_result_.empty()) {
        push_critical(synthesisAgentId());
    }
    if (phase_ == Phase::Validation && validation_result_.empty()) {
        push_critical(validationAgentId());
    }

    bool recovered_any = false;
    for (const auto& agent_id : critical_agents) {
        AgentProcess* proc = latestProcessForAgent(agent_id);
        if (!proc || !proc->usesExecTransport()) {
            agent_last_state_audit_recovery_tick_.erase(agent_id);
            agent_state_audit_output_size_.erase(agent_id);
            continue;
        }
        if (hasPendingResume(agent_id) || !proc->awaitingResponse()) {
            continue;
        }

        size_t output_size = meaningfulOutputSize(proc);
        auto size_it = agent_state_audit_output_size_.find(agent_id);
        if (size_it != agent_state_audit_output_size_.end() && output_size > size_it->second) {
            size_it->second = output_size;
            agent_last_state_audit_recovery_tick_.erase(agent_id);
        }

        bool blocked = false;
        if (proc->waitingForServerReply()) {
            blocked = proc->serverWaitDurationMs() >= server_wait_threshold_ms;
        } else {
            blocked = proc->idleDurationMs() >= idle_threshold_ms &&
                proc->runDurationMs() >= runtime_threshold_ms;
        }
        if (!blocked) {
            continue;
        }

        auto cooldown_it = agent_last_state_audit_recovery_tick_.find(agent_id);
        if (cooldown_it != agent_last_state_audit_recovery_tick_.end() &&
            now_tick > cooldown_it->second &&
            now_tick - cooldown_it->second < cooldown_ms) {
            continue;
        }

        std::ostringstream reason;
        reason << "state audit recovered a blocked critical turn after ";
        if (proc->waitingForServerReply()) {
            reason << (proc->serverWaitDurationMs() / 1000ULL) << "s of server wait";
        } else {
            reason << (proc->idleDurationMs() / 1000ULL) << "s of idle time";
        }
        if (!proc->abortStalledRun(reason.str())) {
            continue;
        }

        agent_last_state_audit_recovery_tick_[agent_id] = now_tick;
        agent_state_audit_output_size_[agent_id] = output_size;
        std::wstring label = displayNameForAgentId(agent_id);
        addChatLine(
            L"System",
            L"State audit restarted blocked work for " + label + L".",
            kErrorColor);
        appendStateAuditIssueMarkdown(
            run_artifact_dir_,
            "Recovered Blocked Critical Turn",
            "Restarted blocked critical work for `" + agent_id + "` after the periodic state audit detected an unresolved critical turn.\n\n"
            "Reason: " + reason.str());

        if (proc->hasFinishedRun() && !proc->completionHandled) {
            handleAgentTermination(proc->id);
            markRuntimeSessionCompletionHandled(proc->id);
        }
        recovered_any = true;
    }

    return recovered_any;
}

void AppWindow::runStateConsistencyAudit(StateAuditTrigger trigger) {
    if (state_audit_running_ || phase_ == Phase::Idle || phase_ == Phase::Complete) {
        return;
    }

    state_audit_running_ = true;
    bool recovered = repairInconsistentAgentStates(trigger);
    bool should_resume = false;

    if (restoreMissingPendingResumeState()) {
        should_resume = true;
    }
    if (ensurePhaseCriticalTurnActive()) {
        should_resume = true;
    }
    if (ensureCriticalReviewTurnsActive()) {
        should_resume = true;
    }
    recovered = forceRecoverBlockedState(trigger) || recovered;

    if (network_available_ && should_resume && !pending_agent_resumes_.empty()) {
        resumePendingAgentPrompts(L"System", true);
    }
    if (recovered && network_available_ && !pending_agent_resumes_.empty()) {
        resumePendingAgentPrompts(L"System", true);
    }

    state_audit_running_ = false;
}

std::string AppWindow::buildOversightPrompt(const std::string& supervisor_id) {
    std::vector<std::string> children = superviseeIds(supervisor_id);
    std::ostringstream prompt;
    prompt
        << "You are " << promptIdentityForAgent(supervisor_id) << " supervising a live Wizard Team App run.\n"
        << "Current phase: " << currentPhaseLabel() << ".\n"
        << strictSupervisionRules() << "\n";

    if (phase_ == Phase::Execution) {
        if (isLeaderId(supervisor_id)) {
            if (run_mode_ == TeamRunMode::Simple) {
                prompt
                    << "Simple mode is active. Review the executor progress below and decide whether they should keep going, be redirected, or be stopped and restarted with a better instruction.\n\n";
                if (!children.empty()) {
                    prompt
                        << "Return exactly one line in one of these formats:\n"
                        << children.front() << ": CONTINUE\n"
                        << children.front() << ": REDIRECT | <replacement instruction>\n"
                        << children.front() << ": STOP | <replacement instruction>\n\n";
                }
                prompt
                    << "Use REDIRECT or STOP when the executor is drifting, blocked, over-researching, or taking too long without producing the concrete requested artifact. "
                    << "Treat paused CLI failures as blocked. The app will retry transient CLI failures automatically when possible, so only redirect or stop when the work itself should change. "
                    << "Return only the executor directive line. No extra prose.\n\n";
            } else {
                std::string peer_id = peerLeaderId(supervisor_id);
                const TreeAgent* peer_agent = findTreeAgent(tree_agents_, peer_id);
                auto* peer_proc = peer_id.empty() ? nullptr : latestProcessForAgent(peer_id);
                std::string peer_transcript = tailExcerpt(buildAgentTranscript(peer_id), 2000);
                std::string peer_status = peer_agent ? peer_agent->status : "unknown";
                std::string peer_attention = buildAgentAttentionSummary(peer_id);
                if (peer_proc && peer_proc->awaitingResponse()) {
                    peer_status += " (active)";
                }

                prompt
                    << "Review the worker progress below and decide whether each worker should keep going, be redirected, or be stopped and restarted with a better instruction.\n\n"
                    << "For each worker output exactly one line in one of these formats:\n"
                    << "worker-1: CONTINUE\n"
                    << "worker-2: REDIRECT | <replacement instruction>\n"
                    << "worker-3: STOP | <replacement instruction>\n\n"
                    << "After the worker lines you may optionally add one line in this format:\n"
                    << "LEADER_NOTE | <short corrective note for " << promptIdentityForAgent(peer_id) << ">\n\n"
                    << "Use REDIRECT or STOP when a worker is drifting, over-researching, blocked, or taking too long without producing the concrete requested artifact. "
                    << "Treat paused CLI failures and workers stuck in sub-planning without launching subworkers as blocked. "
                    << "The app will retry transient CLI failures automatically when possible, so only redirect or stop when the work itself should change. "
                    << "Use LEADER_NOTE when the other leader is missing a concrete risk, overcomplicating the work, or should change emphasis. "
                    << "Do not tell the other leader to stop. "
                    << "Return only the worker lines and an optional LEADER_NOTE line. No extra prose.\n\n";

                prompt << "Peer leader state:\n";
                prompt << "=== " << promptIdentityForAgent(peer_id) << " ===\n";
                prompt << "status: " << peer_status << "\n";
                prompt << "status_reason: " << buildAgentStatusReason(peer_id) << "\n";
                prompt << "attention: " << peer_attention << "\n";
                prompt << "recent_transcript:\n";
                prompt << (peer_transcript.empty() ? "<no transcript yet>" : peer_transcript) << "\n\n";
            }
        } else {
            prompt
                << "Review the subworker progress below and decide whether each subworker should keep going, be redirected, or be stopped and restarted with a better instruction.\n\n"
                << "Use the exact child ids shown below when you answer, for example:\n";
            for (const auto& child_id : children) {
                prompt << child_id << ": CONTINUE\n";
            }
            prompt << "\nUse REDIRECT or STOP when a subworker is drifting, blocked, or taking too long without producing the requested artifact. "
                   << "Treat paused CLI failures as blocked. The app retries transient CLI failures automatically when possible, so only redirect or stop when the work itself should change. "
                   << "Return only the subworker directive lines. No extra prose.\n\n";
            if (auto it = worker_subplan_states_.find(supervisor_id); it != worker_subplan_states_.end()) {
                prompt << "Your assignment from Erasmus:\n" << it->second.assignment << "\n\n";
                prompt << "Your approved sub-plan:\n" << it->second.plan << "\n\n";
            }
        }

        prompt << "Original task:\n" << current_task_utf8_ << "\n\n";
        prompt << "Current supervisee state:\n";
        for (const auto& child_id : children) {
            auto* proc = latestProcessForAgent(child_id);
            unsigned long long run_ms = proc ? proc->runDurationMs() : 0;
            unsigned long long idle_ms = proc ? proc->idleDurationMs() : 0;
            bool done = worker_finished_.contains(child_id) && worker_finished_.at(child_id);
            const TreeAgent* child = findTreeAgent(tree_agents_, child_id);
            std::string transcript = tailExcerpt(buildAgentTranscript(child_id), 2000);

            prompt << "=== " << child_id << " ===\n";
            prompt << "status: " << (done ? "done" : (child ? child->status : (proc && proc->awaitingResponse() ? "running" : "idle"))) << "\n";
            prompt << "status_reason: " << buildAgentStatusReason(child_id) << "\n";
            if (run_ms > 0) {
                prompt << "run_seconds: " << (run_ms / 1000) << "\n";
            }
            if (idle_ms > 0) {
                prompt << "idle_seconds: " << (idle_ms / 1000) << "\n";
            }
            auto retry_it = worker_redirects_without_progress_.find(child_id);
            int retries = retry_it == worker_redirects_without_progress_.end() ? 0 : retry_it->second;
            prompt << "redirects_without_progress: " << retries << "\n";
            prompt << "attention: " << buildAgentAttentionSummary(child_id) << "\n";
            if (isPrimaryWorkerId(child_id)) {
                if (auto state_it = worker_subplan_states_.find(child_id); state_it != worker_subplan_states_.end()) {
                    prompt << "subplan_present: " << (!state_it->second.plan.empty() ? "yes" : "no") << "\n";
                    prompt << "subworkers_launched: " << (state_it->second.subworkers_launched ? "yes" : "no") << "\n";
                    prompt << "worker_review_round: " << state_it->second.review_round << "\n";
                }
            }
            prompt << "recent_transcript:\n";
            prompt << (transcript.empty() ? "<no transcript yet>" : transcript) << "\n\n";
        }
        return prompt.str();
    }

    std::string peer_id = peerLeaderId(supervisor_id);
    const TreeAgent* peer_agent = findTreeAgent(tree_agents_, peer_id);
    auto* peer_proc = peer_id.empty() ? nullptr : latestProcessForAgent(peer_id);
    std::string peer_transcript = tailExcerpt(buildAgentTranscript(peer_id), 2000);
    std::string peer_status = peer_agent ? peer_agent->status : "unknown";
    std::string peer_attention = buildAgentAttentionSummary(peer_id);
    if (peer_proc && peer_proc->awaitingResponse()) {
        peer_status += " (active)";
    }

    prompt
        << "Focus on the other leader's current work and decide whether they need a non-blocking corrective note.\n"
        << strictSupervisionRules() << "\n"
        << "Output exactly one line in one of these formats:\n"
        << "LEADER_NOTE | <short corrective note for " << promptIdentityForAgent(peer_id) << ">\n"
        << "LEADER_NOTE | NONE\n\n"
        << "Do not tell the other leader to stop; give a concise adjustment they can incorporate on their next step.\n\n"
        << "Original task:\n" << current_task_utf8_ << "\n\n"
        << "Peer leader state:\n"
        << "=== " << promptIdentityForAgent(peer_id) << " ===\n"
        << "status: " << peer_status << "\n"
        << "status_reason: " << buildAgentStatusReason(peer_id) << "\n"
        << "attention: " << peer_attention << "\n"
        << "recent_transcript:\n"
        << (peer_transcript.empty() ? "<no transcript yet>" : peer_transcript) << "\n";
    return prompt.str();
}

void AppWindow::requestEranaWarmup() {
    if (!erana_enabled_) return;
    if (trimCopy(current_task_utf8_).empty()) {
        return;
    }
    std::string context;
    if (!trimCopy(target_project_path_).empty()) {
        context += "Target project path:\n" + target_project_path_;
    }
    if (!trimCopy(project_summary_).empty()) {
        if (!context.empty()) {
            context += "\n\n";
        }
        context += "Known project summary:\n" + project_summary_;
    }
    maybeRequestEranaCommentary(
        "warmup-task",
        "Initial task warm-up before Erasmus plans",
        current_task_utf8_,
        context);
}

void AppWindow::dispatchInitialErasmusPlanIfReady(bool force) {
    if (!initial_erasmus_plan_pending_ || trimCopy(pending_initial_erasmus_plan_prompt_).empty()) {
        return;
    }

    const TreeAgent* erana_agent = findTreeAgent(tree_agents_, kEranaId);
    bool erana_unavailable = erana_agent && erana_agent->status == "unavailable";
    bool has_task_advice = erana_advice_by_scope_.contains("task");
    unsigned long long now_tick = static_cast<unsigned long long>(GetTickCount64());
    if (!force && !has_task_advice && !erana_unavailable && initial_erana_warmup_deadline_tick_ != 0) {
        if (now_tick <= initial_erana_warmup_deadline_tick_) {
            return;
        }
    }

    std::string prompt = pending_initial_erasmus_plan_prompt_ +
        buildOptionalEranaAdvisory({ "task", "plan" });
    pending_initial_erasmus_plan_prompt_.clear();
    initial_erasmus_plan_pending_ = false;
    initial_erana_warmup_deadline_tick_ = 0;
    routePromptToAgent("erasmus", prompt, L"System", false, "erasmus-plan");
}

std::string AppWindow::buildOptionalEranaAdvisory(const std::vector<std::string>& scopes) const {
    if (!erana_enabled_) return {};
    std::vector<std::string> ordered_scopes;
    for (const auto& scope : scopes) {
        appendUniqueScope(ordered_scopes, scope);
    }

    std::ostringstream out;
    bool wrote_any = false;
    for (const auto& scope : ordered_scopes) {
        auto it = erana_advice_by_scope_.find(scope);
        if (it == erana_advice_by_scope_.end()) {
            continue;
        }
        std::string text = trimCopy(it->second);
        if (text.empty()) {
            continue;
        }
        if (!wrote_any) {
            out << "\n\nOptional Erana advisory:\n";
            wrote_any = true;
        }
        out << "- " << eranaScopeLabel(scope) << ": " << text << "\n";
    }
    if (wrote_any) {
        out << "Treat this as optional context, not a blocking directive. "
               "Adopt it only if it improves the work; if you do adopt it, mention that briefly in your next response.";
    }
    return out.str();
}

void AppWindow::maybeRequestEranaCommentary(const std::string& stage_tag,
                                            const std::string& subject_label,
                                            const std::string& plan_text,
                                            const std::string& extra_context) {
    if (!erana_enabled_) return;
    if (trimCopy(plan_text).empty()) {
        return;
    }
    const TreeAgent* EranaAgent = findTreeAgent(tree_agents_, kEranaId);
    if (!EranaAgent) {
        return;
    }
    if (auto* proc = latestProcessForAgent(kEranaId); proc && proc->awaitingResponse()) {
        return;
    }

    std::ostringstream prompt;
    prompt
        << "You are Erana, a good witch in Wizard Team App.\n"
        << "You are an optional advisory overseer only. Do not block the work, do not ask the team to stop, and do not issue hard directives.\n"
        << "Comment on the planning or review stage below with concise optional suggestions the team may adopt or ignore.\n"
        << "Keep the answer short: at most three bullets, or one short paragraph if the plan is already sound.\n"
        << "Focus on code quality, optimization, verification quality, or safer implementation details.\n"
        << "If Gemini is unavailable, say so plainly in one line.\n\n"
        << "Original task:\n" << current_task_utf8_ << "\n\n"
        << "Stage label:\n" << subject_label << "\n\n"
        << "Stage artifact text:\n" << plan_text;
    if (!trimCopy(extra_context).empty()) {
        prompt << "\n\nSupporting context:\n" << extra_context;
    }
    routePromptToAgent(kEranaId, prompt.str(), L"System", false, "Erana-comment-" + stage_tag);
}

bool AppWindow::maybeRunEranaAdvisoryPass() {
    if (!erana_enabled_) return false;
    if (run_mode_ != TeamRunMode::Full || phase_ != Phase::Execution) {
        return false;
    }
    const TreeAgent* EranaAgent = findTreeAgent(tree_agents_, kEranaId);
    if (!EranaAgent) {
        return false;
    }
    if (auto* proc = latestProcessForAgent(kEranaId); proc && proc->awaitingResponse()) {
        return false;
    }

    unsigned long long now_tick = static_cast<unsigned long long>(GetTickCount64());
    const unsigned long long interval_ms =
        envUnsignedLongLongOrDefault("WIZARD_TEAM_APP_ERANA_PERIODIC_MS", 600000ULL);
    if (last_erana_periodic_comment_tick_ != 0 &&
        now_tick > last_erana_periodic_comment_tick_ &&
        now_tick - last_erana_periodic_comment_tick_ < interval_ms) {
        return false;
    }

    for (int worker_index = 1; worker_index <= kWorkerCount; ++worker_index) {
        std::string worker_id = "worker-" + std::to_string(worker_index);
        for (int subworker_index = 1; subworker_index <= 3; ++subworker_index) {
            std::string subworker_id = worker_id + "-subworker-" + std::to_string(subworker_index);
            if (worker_finished_[subworker_id]) {
                continue;
            }
            std::string transcript = tailExcerpt(buildAgentTranscript(subworker_id), 1600);
            if (trimCopy(transcript).empty()) {
                continue;
            }
            auto plan_it = worker_subplan_states_.find(worker_id);
            std::string assignment =
                plan_it == worker_subplan_states_.end() ? std::string{} : extractSubworkerSection(plan_it->second.plan, subworker_index);
            maybeRequestEranaCommentary(
                "periodic-" + subworker_id,
                promptIdentityForAgent(subworker_id) + " active work",
                transcript,
                "This is a sparse periodic advisory glance at an active subworker. Offer only optional optimization, code-quality, or verification suggestions.\n\nAssigned slice:\n" + assignment);
            last_erana_periodic_comment_tick_ = now_tick;
            return true;
        }
    }
    return false;
}

bool AppWindow::maybeRunOversight(bool forced) {
    std::string supervisor_id;
    bool needs_supervision = forced;
    unsigned long long now_tick = static_cast<unsigned long long>(GetTickCount64());
    const unsigned long long dirty_debounce_ms =
        envUnsignedLongLongOrDefault("WIZARD_TEAM_APP_SUPERVISION_DEBOUNCE_MS", 2500ULL);
    auto supervisor_available = [&](const std::string& candidate_id) {
        if (candidate_id.empty() || hasPendingResume(candidate_id)) {
            return false;
        }
        if (auto* proc = latestProcessForAgent(candidate_id); proc && proc->awaitingResponse()) {
            return false;
        }
        return true;
    };
    auto dirty_ready = [&](const std::string& candidate_id) {
        auto it = supervisor_dirty_since_tick_.find(candidate_id);
        if (it == supervisor_dirty_since_tick_.end()) {
            return false;
        }
        return now_tick <= it->second || now_tick - it->second >= dirty_debounce_ms;
    };
    auto dirty_tick = [&](const std::string& candidate_id) {
        auto it = supervisor_dirty_since_tick_.find(candidate_id);
        return it == supervisor_dirty_since_tick_.end() ? 0ULL : it->second;
    };

    if (phase_ == Phase::Execution) {
        if (!forced && workers_done_ >= kWorkerCount) {
            return false;
        }

        std::vector<std::string> supervisors = executionSupervisorIds();
        if (supervisors.empty()) {
            return false;
        }

        if (!needs_supervision) {
            needs_supervision = (oversight_round_ == 0);
            for (const auto& current_supervisor : supervisors) {
                for (const auto& child_id : superviseeIds(current_supervisor)) {
                    auto finished_it = worker_finished_.find(child_id);
                    if (finished_it != worker_finished_.end() && finished_it->second) {
                        continue;
                    }
                    if (agentNeedsRecoveryAttention(child_id)) {
                        needs_supervision = true;
                        break;
                    }
                }
                if (needs_supervision) {
                    break;
                }
            }
        }
        if (!needs_supervision) {
            for (const auto& candidate : supervisors) {
                if (dirty_ready(candidate)) {
                    needs_supervision = true;
                    break;
                }
            }
        }
        std::vector<std::string> ordered_supervisors = supervisors;
        if (forced) {
            std::stable_sort(
                ordered_supervisors.begin(),
                ordered_supervisors.end(),
                [this](const std::string& lhs, const std::string& rhs) {
                    int lhs_recoveries = 0;
                    if (auto it = agent_stall_recovery_count_.find(lhs); it != agent_stall_recovery_count_.end()) {
                        lhs_recoveries = it->second;
                    }
                    int rhs_recoveries = 0;
                    if (auto it = agent_stall_recovery_count_.find(rhs); it != agent_stall_recovery_count_.end()) {
                        rhs_recoveries = it->second;
                    }
                    return lhs_recoveries > rhs_recoveries;
                });
        } else if (std::any_of(ordered_supervisors.begin(), ordered_supervisors.end(), dirty_ready)) {
            std::stable_sort(
                ordered_supervisors.begin(),
                ordered_supervisors.end(),
                [&](const std::string& lhs, const std::string& rhs) {
                    bool lhs_dirty = dirty_ready(lhs);
                    bool rhs_dirty = dirty_ready(rhs);
                    if (lhs_dirty != rhs_dirty) {
                        return lhs_dirty;
                    }
                    unsigned long long lhs_tick = dirty_tick(lhs);
                    unsigned long long rhs_tick = dirty_tick(rhs);
                    if (lhs_tick != rhs_tick) {
                        return lhs_tick < rhs_tick;
                    }
                    return false;
                });
        } else {
            size_t start_index =
                static_cast<size_t>(oversight_round_ % static_cast<int>(ordered_supervisors.size()));
            std::rotate(
                ordered_supervisors.begin(),
                ordered_supervisors.begin() + static_cast<std::ptrdiff_t>(start_index),
                ordered_supervisors.end());
        }
        for (const auto& candidate : ordered_supervisors) {
            if (supervisor_available(candidate)) {
                supervisor_id = candidate;
                break;
            }
        }
    } else if (phase_ == Phase::Synthesis) {
        std::string synth_id = synthesisAgentId();
        std::string reviewer_id = peerLeaderId(synth_id);
        if (!needs_supervision) {
            needs_supervision =
                oversight_round_ == 0 || agentNeedsRecoveryAttention(synth_id) || dirty_ready(reviewer_id);
        }
        if (supervisor_available(reviewer_id)) {
            supervisor_id = reviewer_id;
        }
    } else if (phase_ == Phase::Validation) {
        std::string validation_id = validationAgentId();
        std::string reviewer_id = peerLeaderId(validation_id);
        if (!needs_supervision) {
            needs_supervision =
                oversight_round_ == 0 || agentNeedsRecoveryAttention(validation_id) || dirty_ready(reviewer_id);
        }
        if (supervisor_available(reviewer_id)) {
            supervisor_id = reviewer_id;
        }
    } else {
        return false;
    }

    if (!needs_supervision || supervisor_id.empty()) {
        return false;
    }

    routePromptToAgent(supervisor_id, buildOversightPrompt(supervisor_id), L"System", false,
        "oversight-" + supervisor_id);
    supervisor_dirty_since_tick_.erase(supervisor_id);
    updateAgentStatus(supervisor_id,
        isLeaderId(supervisor_id) ? leaderBaselineStatus(supervisor_id) : "supervising");
    ++oversight_round_;
    return true;
}

int AppWindow::applySupervisorDirectives(const std::string& supervisor_id, const std::string& response,
                                         const std::vector<std::string>* allowed_targets) {
    int applied = 0;
    const std::vector<std::string> default_targets = superviseeIds(supervisor_id);
    const std::vector<std::string>& targets = allowed_targets ? *allowed_targets : default_targets;
    for (const auto& directive : parseSupervisorDirectives(response, targets)) {
        if (directive.mode == SupervisorDirectiveMode::Continue) {
            continue;
        }
        if (worker_finished_[directive.worker_id]) {
            continue;
        }
        if (completion_review_states_.contains(directive.worker_id) &&
            !agentHasActiveOrPendingTurn(directive.worker_id)) {
            addChatLine(L"System",
                displayNameForAgentId(supervisor_id) + L" wanted to redirect " +
                    displayNameForAgentId(directive.worker_id) +
                    L" but it is awaiting completion review.",
                kDimText, true);
            continue;
        }

        std::wstring label = toWide(directive.worker_id);
        if (const TreeAgent* agent = findTreeAgent(tree_agents_, directive.worker_id)) {
            label = agent->label;
        }

        std::string instruction = directive.instruction;
        if (instruction.empty()) {
            instruction =
                "Stop the current line of work, summarize the concrete progress so far, and finish the smallest useful deliverable for your assignment now.";
        }
        std::string normalized_instruction = normalizeSupervisorInstruction(instruction);
        size_t transcript_size = buildAgentTranscript(directive.worker_id).size();
        size_t last_size = 0;
        if (auto it = worker_transcript_size_at_redirect_.find(directive.worker_id);
            it != worker_transcript_size_at_redirect_.end()) {
            last_size = it->second;
        }
        bool made_meaningful_progress =
            transcript_size >= last_size + kMeaningfulSupervisorProgressBytes;
        bool instruction_changed =
            worker_last_redirect_instruction_[directive.worker_id] != normalized_instruction;
        if (made_meaningful_progress || instruction_changed) {
            worker_redirects_without_progress_[directive.worker_id] = 0;
        }
        if (worker_redirects_without_progress_[directive.worker_id] >= kMaxRedirectsWithoutProgress) {
            addChatLine(L"System",
                displayNameForAgentId(supervisor_id) + L" wanted to redirect " + label +
                L" again, but it has not shown meaningful new output since the last "
                + std::to_wstring(kMaxRedirectsWithoutProgress) + L" redirects.",
                kErrorColor);
            continue;
        }

        auto* proc = latestProcessForAgent(directive.worker_id);
        if (proc && proc->usesExecTransport() && proc->awaitingResponse()) {
            proc->interruptActiveRun("Supervisor " + supervisor_id + " redirected this worker.");
        }

        bool needs_subplan_revision = false;
        if (isPrimaryWorkerId(directive.worker_id)) {
            auto state_it = worker_subplan_states_.find(directive.worker_id);
            needs_subplan_revision = state_it != worker_subplan_states_.end() &&
                !state_it->second.subworkers_launched &&
                !state_it->second.synthesis_started &&
                !worker_finished_[directive.worker_id];
            if (needs_subplan_revision && supervisorInstructionRequestsSubworkerLaunch(instruction)) {
                ReviewDecision erasmus_decision = parseReviewDecision(
                    state_it->second.erasmus_review, "decision: approve", "decision: revise");
                ReviewDecision fenrus_decision = parseReviewDecision(
                    state_it->second.fenrus_review, "decision: approve", "decision: revise");
                if (erasmus_decision == ReviewDecision::Approve &&
                    fenrus_decision == ReviewDecision::Approve) {
                    launchSubworkersFor(directive.worker_id);
                    addChatLine(
                        L"System",
                        displayNameForAgentId(supervisor_id) + L" launched the approved subworkers for " +
                            label + L".",
                        kDimText,
                        true);
                    ++applied;
                    continue;
                }
            }
        }

        if (needs_subplan_revision) {
            auto& state = worker_subplan_states_[directive.worker_id];
            std::string revise_prompt =
                "Supervisor correction from " + supervisor_id + " inside Wizard Team App.\n\n"
                "Your current worker split is not approved for execution yet. Revise the delegation plan instead of executing the task.\n"
                "Keep exactly three concrete, non-overlapping subworker assignments with headings Subworker 1, Subworker 2, and Subworker 3.\n"
                "Apply this corrective instruction exactly:\n" + instruction + "\n\n"
                "Original task:\n" + current_task_utf8_ + "\n\n"
                "Your assignment from Erasmus:\n" + state.assignment + "\n\n"
                "Current sub-plan:\n" + state.plan +
                "\n\nReturn only the revised three-way split in this response. Do not execute the task yet.";
            routePromptToAgent(directive.worker_id, revise_prompt, toWide(supervisor_id), true,
                               directive.worker_id + "-plan-revise-supervisor");
            updateAgentStatus(directive.worker_id, "planning");
        } else {
            std::string corrective_prompt =
                "Supervisor correction from " + supervisor_id + " inside Wizard Team App.\n\n"
                "Your previous run was interrupted because the team lead wants a more direct course.\n"
                "Follow this replacement instruction exactly:\n" + instruction + "\n\n"
                "Original task:\n" + current_task_utf8_ +
                "\n\nReport only the concrete result you directly completed and verified after following this corrected direction.";

            routePromptToAgent(directive.worker_id, corrective_prompt, toWide(supervisor_id), true,
                               directive.worker_id + "-redirect");
            if (isPrimaryWorkerId(directive.worker_id)) {
                updateAgentStatus(directive.worker_id, "supervising");
            } else {
                updateAgentStatus(directive.worker_id, "working");
            }
        }
        ++worker_redirects_without_progress_[directive.worker_id];
        worker_transcript_size_at_redirect_[directive.worker_id] = transcript_size;
        worker_last_redirect_instruction_[directive.worker_id] = normalized_instruction;
        ++applied;

        std::wstring message;
        if (needs_subplan_revision) {
            if (directive.mode == SupervisorDirectiveMode::Stop) {
                message = displayNameForAgentId(supervisor_id) + L" sent " + label + L" back for sub-plan revision.";
            } else {
                message = displayNameForAgentId(supervisor_id) + L" redirected " + label + L"'s sub-plan.";
            }
        } else {
            std::wstring action = directive.mode == SupervisorDirectiveMode::Stop ? L"stopped and restarted" : L"redirected";
            message = displayNameForAgentId(supervisor_id) + L" " + action + L" " + label + L".";
        }
        addChatLine(L"System", message, kDimText, needs_subplan_revision);
    }
    return applied;
}

bool AppWindow::applyPeerLeaderNote(const std::string& leader_id, const std::string& response) {
    std::optional<std::string> note = parsePeerLeaderNote(response);
    if (!note || note->empty()) {
        return false;
    }

    std::string target_id = peerLeaderId(leader_id);
    if (target_id.empty()) {
        return false;
    }

    std::string normalized_note = normalizeSupervisorInstruction(*note);
    size_t transcript_size = buildAgentTranscript(target_id).size();
    size_t last_size = 0;
    if (auto it = leader_transcript_size_at_note_.find(leader_id); it != leader_transcript_size_at_note_.end()) {
        last_size = it->second;
    }

    bool made_meaningful_progress =
        transcript_size >= last_size + kMeaningfulSupervisorProgressBytes;
    bool note_changed = leader_last_peer_note_[leader_id] != normalized_note;
    if (!made_meaningful_progress && !note_changed) {
        return false;
    }

    std::string peer_prompt =
        "Peer supervision note from " + promptIdentityForAgent(leader_id) + " inside Wizard Team App.\n\n"
        "Do not stop your current work. Adjust your next step to account for this note if it is valid:\n" +
        *note + "\n\n"
        "Current phase: " + currentPhaseLabel() + "\n"
        "Original task:\n" + current_task_utf8_ +
        "\n\nAcknowledge the note briefly, then continue the work appropriate for your current phase.";

    routePromptToAgent(target_id, peer_prompt, toWide(leader_id), false,
        "leader-note-" + leader_id + "-to-" + target_id);
    leader_transcript_size_at_note_[leader_id] = transcript_size;
    leader_last_peer_note_[leader_id] = normalized_note;
    addChatLine(L"System",
        displayNameForAgentId(leader_id) + L" sent a supervision note to " + displayNameForAgentId(target_id) + L".",
        kDimText);
    return true;
}

std::string AppWindow::ensureAgentSession(const std::string& id, const std::wstring& label,
                                          const std::string& role, const std::string& cwd) {
    LaunchProfile profile = profileForAgent(id);
    if (!usesInteractiveAgentSession(profile)) {
        return {};
    }
    if (isExecPreset(profile.preset) && !ensureCodexEnvironment(profile, cwd)) {
        return {};
    }

    if (auto* current = latestProcessForAgent(id)) {
        if (!current->isDone()) {
            if (launchProfileNeedsFreshSession(current->launch_profile, profile) &&
                !current->awaitingResponse()) {
                current->kill();
                {
                    std::lock_guard lock(current->outputMutex);
                    current->status = AgentStatus::Done;
                    current->completionHandled = true;
                }
            } else {
                current->applyLaunchProfile(profile);
                return current->id;
            }
        }
    }

    std::string spawn_id = latestProcessForAgent(id) ? nextTag(id + "-session") : id;
    std::string process_id = spawnRuntimeSession(spawn_id, role, label, profile, "", cwd);
    AgentProcess* proc = runtimeSessionByProcessId(process_id);
    if (proc && proc->status != AgentStatus::Error && proc->isInteractive()) {
        ++token_metrics_.interactive_sessions;
    }
    return process_id;
}

void AppWindow::routePromptToAgent(const std::string& agent_id, const std::string& prompt,
                                   const std::wstring&, bool add_chat_notice,
                                   const std::string& tag_prefix) {
    if (agent_id.empty() || trimCopy(prompt).empty()) {
        return;
    }

    const TreeAgent* agent = findTreeAgent(tree_agents_, agent_id);
    std::wstring label = agent ? agent->label : displayNameForAgentId(agent_id);
    std::string role = agent ? agent->role : "worker";
    std::string cwd = target_project_path_.empty() ? "." : target_project_path_;
    LaunchProfile profile = profileForAgent(agent_id);
    std::string tag = nextTag(tag_prefix.empty() ? agent_id : tag_prefix);

    ++token_metrics_.total_agent_calls;

    if (usesInteractiveAgentSession(profile)) {
        std::string process_id = ensureAgentSession(agent_id, label, role, cwd);
        if (process_id.empty()) {
            if (isEranaId(agent_id)) {
                addChatLine(L"Erana", L"Gemini unavailable: failed to start the Gemini CLI session.", kDimText, true);
                updateAgentStatus(agent_id, "waiting");
            } else {
                preserveCodexPromptForRetry(agent_id, label, prompt, tag);
            }
            return;
        }
        bool resume_context = !usesFreshReviewContext(tag);
        bool prioritize = startsWith(tag, "manual-");
        if (!queueRuntimePrompt(process_id, prompt, tag, resume_context, prioritize)) {
            if (isEranaId(agent_id)) {
                addChatLine(L"Erana", L"Gemini unavailable: the Gemini CLI session rejected the advisory request.", kDimText, true);
                updateAgentStatus(agent_id, "waiting");
            } else {
                preserveCodexPromptForRetry(agent_id, label, prompt, tag);
            }
            return;
        }
    } else {
        std::string proc_id = agent_id + "-" + tag;
        legacy_prompt_tags_[proc_id] = tag;
        legacy_prompt_agents_[proc_id] = agent_id;
        legacy_prompt_bodies_[proc_id] = prompt;
        spawnRuntimeSession(proc_id, role, label, profile, wrapPromptForMarkers(prompt, tag), cwd);
    }
    pending_agent_resumes_.erase(agent_id);

    if (isEranaId(agent_id)) {
        updateAgentStatus(agent_id, "commenting");
    } else if (isLeaderId(agent_id)) {
        updateAgentStatus(agent_id, leaderBaselineStatus(agent_id));
    } else if (isPrimaryWorkerId(agent_id)) {
        auto state_it = worker_subplan_states_.find(agent_id);
        if (state_it != worker_subplan_states_.end()) {
            if (worker_finished_[agent_id]) {
                updateAgentStatus(agent_id, "done");
            } else if (state_it->second.synthesis_started) {
                updateAgentStatus(agent_id, "synthesizing");
            } else if (state_it->second.subworkers_launched) {
                updateAgentStatus(agent_id, "supervising");
            } else {
                updateAgentStatus(agent_id, "planning");
            }
        } else {
            updateAgentStatus(agent_id, "working");
        }
    } else {
        updateAgentStatus(agent_id, "working");
    }

    if (selected_terminal_agent_id_.empty()) {
        selected_terminal_agent_id_ = agent_id;
    }
    syncTerminalTabs();
    updateTerminalSelection();

    if (add_chat_notice) {
        addChatLine(L"System", L"Routed prompt to " + label + L".", kDimText);
    }
}
void AppWindow::spawnWorkers(const std::string& erasmusPlan) {
    workers_launched_ = true;
    plan_recovery_attempts_ = 0;
    setPhase(Phase::Execution, "workers_launched");
    workers_done_ = 0;
    workers_errored_ = 0;
    oversight_round_ = 0;
    worker_finished_.clear();
    worker_redirects_without_progress_.clear();
    worker_transcript_size_at_redirect_.clear();
    worker_last_redirect_instruction_.clear();
    leader_transcript_size_at_note_.clear();
    leader_last_peer_note_.clear();
    completion_review_states_.clear();
    worker_subplan_states_.clear();
    subworker_escalation_count_.clear();
    subworker_assigned_complexity_.clear();

    addChatLine(L"System", L"Workers are launching in live terminal sessions and planning their own sub-teams.", kDimText, true);
    addChatLine(L"Erasmus", L"Dispatching the approved subtasks to Worker 1, Worker 2, and Worker 3.", kErasmusColor, true);
    setStatusText(0, L"Execution phase");
    updateAgentStatus("erasmus", leaderBaselineStatus("erasmus"));
    updateAgentStatus("fenrus", leaderBaselineStatus("fenrus"));

    for (int index = 1; index <= 3; ++index) {
        std::string worker_id = "worker-" + std::to_string(index);
        std::string section = extractWorkerSection(erasmusPlan, index);
        if (section.empty()) {
            section =
                "Follow the team plan and take ownership of the part that best fits " + worker_id + ". "
                "Use the current project as your working directory.";
        }
        worker_subplan_states_[worker_id].assignment = section;
        launchWorkerPlanning(worker_id);
    }
}

void AppWindow::launchWorkerPlanning(const std::string& worker_id) {
    auto it = worker_subplan_states_.find(worker_id);
    if (it == worker_subplan_states_.end()) {
        return;
    }

    std::string erana_advisory = buildOptionalEranaAdvisory({ "task", worker_id });
    std::string prompt =
        "You are " + promptIdentityForAgent(worker_id) + " inside Wizard Team App. "
        "Plan your assigned work before execution. Break your assignment into exactly three concrete subworker tasks with headings "
        "Subworker 1, Subworker 2, and Subworker 3. "
        "Timebox reconnaissance aggressively: inspect only the minimum needed to delegate safely, then return the first workable three-way split in this response. "
        "Push deeper repo investigation into the subworkers instead of continuing to explore here. "
        "Do not execute the task yet. Keep the three subworker assignments non-overlapping and focused on directly finishing your assignment.\n\n"
        "Original task:\n" + current_task_utf8_ + "\n\n"
        "Your assignment from Erasmus:\n" + it->second.assignment +
        erana_advisory;
    routePromptToAgent(worker_id, prompt, L"Erasmus", false, worker_id + "-plan");
    updateAgentStatus(worker_id, "planning");
}

void AppWindow::startWorkerSubplanReview(const std::string& worker_id) {
    auto it = worker_subplan_states_.find(worker_id);
    if (it == worker_subplan_states_.end()) {
        return;
    }

    std::string prompt = buildWorkerSubplanReviewPrompt(worker_id, "erasmus");
    routePromptToAgent("erasmus", prompt, L"System", false, "erasmus-review-" + worker_id + "-subplan");
}

void AppWindow::finishWorkerSubplanReview(const std::string& worker_id) {
    auto it = worker_subplan_states_.find(worker_id);
    if (it == worker_subplan_states_.end()) {
        return;
    }

    if (!it->second.erasmus_review_complete || !it->second.fenrus_review_complete) {
        updateAgentStatus(worker_id, "planning");
        return;
    }

    ReviewDecision erasmus_decision = parseReviewDecision(
        it->second.erasmus_review, "decision: approve", "decision: revise");
    ReviewDecision fenrus_decision = parseReviewDecision(
        it->second.fenrus_review, "decision: approve", "decision: revise");
    if (erasmus_decision == ReviewDecision::Unknown ||
        fenrus_decision == ReviewDecision::Unknown) {
        updateAgentStatus(worker_id, "planning");
        return;
    }

    bool wants_revision =
        erasmus_decision == ReviewDecision::Revise ||
        fenrus_decision == ReviewDecision::Revise;
    if (wants_revision && it->second.review_round < kMaxReviewRounds) {
        ++it->second.review_round;
        it->second.erasmus_review_complete = false;
        it->second.fenrus_review_complete = false;
        it->second.erasmus_wants_revision = false;
        it->second.fenrus_wants_revision = false;

        std::string revise_prompt =
            "Erasmus and Fenrus reviewed your sub-plan and want a stronger delegation structure. "
            "Revise the plan accordingly, keep exactly three subworker assignments, and stay concrete.\n\n"
            "Return the revised three-way split in this response; do not continue repo exploration here.\n\n"
            "Original task:\n" + current_task_utf8_ + "\n\n"
            "Your assignment from Erasmus:\n" + it->second.assignment + "\n\n"
            "Erasmus review:\n" + it->second.erasmus_review + "\n\n"
            "Fenrus review:\n" + it->second.fenrus_review + "\n\n"
            "Current sub-plan:\n" + it->second.plan +
            buildOptionalEranaAdvisory({ "task", worker_id });
        routePromptToAgent(worker_id, revise_prompt, L"System", false, worker_id + "-plan-revise");
        updateAgentStatus(worker_id, "planning");
        return;
    }

    launchSubworkersFor(worker_id);
}

void AppWindow::startCompletionReview(const std::string& subject_id) {
    if (subject_id.empty()) {
        return;
    }
    auto result_it = last_completed_response_.find(subject_id);
    if (result_it == last_completed_response_.end()) {
        return;
    }

    std::wstring subject_label = displayNameForAgentId(subject_id);
    if (const TreeAgent* agent = findTreeAgent(tree_agents_, subject_id)) {
        subject_label = agent->label;
    }
    demoteToExecutionPhase(
        "completion_review_reopened",
        subject_label + L" re-entered completion review before the run finished. Returned to execution.");

    CompletionReviewState& state = completion_review_states_[subject_id];
    state.primary_review.clear();
    state.secondary_review.clear();
    state.primary_review_complete = false;
    state.secondary_review_complete = false;
    state.primary_wants_revision = false;
    state.secondary_wants_revision = false;

    std::string prompt;
    if (isSubworkerId(subject_id)) {
        state.primary_reviewer = parentWorkerIdForSubworker(subject_id);
        state.secondary_reviewer.clear();
        if (state.primary_reviewer.empty()) {
            completion_review_states_.erase(subject_id);
            return;
        }
    } else if (isPrimaryWorkerId(subject_id)) {
        state.primary_reviewer = "erasmus";
        state.secondary_reviewer = "fenrus";
    } else {
        completion_review_states_.erase(subject_id);
        return;
    }

    prompt = buildCompletionReviewPrompt(subject_id, state.primary_reviewer, &state);
    routePromptToAgent(state.primary_reviewer, prompt, L"System", false,
        subject_id + "-review-by-" + state.primary_reviewer);
    updateAgentStatus(subject_id, "awaiting_review");
    if (isSubworkerId(subject_id)) {
        updateAgentStatus(state.primary_reviewer, "reviewing_subworkers");
    } else if (isLeaderId(state.primary_reviewer)) {
        updateAgentStatus(state.primary_reviewer, "reviewing");
    }
    markRelevantSupervisorsDirty(subject_id);
}

void AppWindow::recordCompletionReview(const std::string& subject_id,
                                       const std::string& reviewer_id,
                                       const std::string& response) {
    auto it = completion_review_states_.find(subject_id);
    if (it == completion_review_states_.end()) {
        return;
    }

    // Clear exponential cooldown — a real review response arrived.
    review_recovery_next_tick_.erase(subject_id);
    review_recovery_attempts_.erase(subject_id);

    auto subject_label = [&]() {
        if (const TreeAgent* agent = findTreeAgent(tree_agents_, subject_id)) {
            return agent->label;
        }
        return displayNameForAgentId(subject_id);
    };

    auto finalize_approved = [&]() {
        worker_finished_[subject_id] = true;
        completion_review_states_.erase(subject_id);
        review_recovery_next_tick_.erase(subject_id);
        review_recovery_attempts_.erase(subject_id);
        updateAgentStatus(subject_id, "done");
        restoreAgentVisibleStatus(reviewer_id);
        markRelevantSupervisorsDirty(subject_id);
        if (isSubworkerId(subject_id)) {
            std::string parent_worker = parentWorkerIdForSubworker(subject_id);
            if (!parent_worker.empty() && areAllSubworkersDone(parent_worker)) {
                onSubworkersDone(parent_worker);
            }
            return;
        }

        if (!worker_finished_[subject_id]) {
            return;
        }
        ++workers_done_;
        if (workers_done_ >= kWorkerCount) {
            onWorkersDone();
        }
    };

    auto request_rework = [&](const std::wstring& requester_label, const std::string& review_text) {
        CompletionReviewState& state = it->second;
        if (state.review_round >= kMaxReviewRounds) {
            pending_agent_resumes_.erase(subject_id);
            addChatLine(L"System",
                requester_label + L" still requested revisions for " + subject_label() +
                    L" after " + std::to_wstring(kMaxReviewRounds) +
                    L" review rounds. Team App is proceeding with the latest result so supervisors can redirect later.",
                kErrorColor);
            finalize_approved();
            return;
        }

        ++state.review_round;
        std::string prompt;
        if (isSubworkerId(subject_id)) {
            std::string parent_worker = parentWorkerIdForSubworker(subject_id);
            auto plan_it = worker_subplan_states_.find(parent_worker);
            std::string assignment = plan_it == worker_subplan_states_.end() ? std::string{} : plan_it->second.assignment;
            std::string plan = plan_it == worker_subplan_states_.end() ? std::string{} : plan_it->second.plan;
            int subworker_index = 0;
            if (size_t dash = subject_id.rfind('-'); dash != std::string::npos) {
                subworker_index = std::max(0, std::atoi(subject_id.substr(dash + 1).c_str()));
            }
            std::string section = (plan_it == worker_subplan_states_.end() || subworker_index <= 0)
                ? std::string{}
                : extractSubworkerSection(plan_it->second.plan, subworker_index);

            prompt =
                "You are " + promptIdentityForAgent(subject_id) + " inside Wizard Team App. "
                "Execute your subtask directly in the target project again. "
                "Your previous result was not approved. Improve the work accordingly, verify the corrected result, "
                "and summarize only what you directly completed.\n\n"
                "Original task:\n" + current_task_utf8_ + "\n\n"
                "Your parent worker assignment:\n" + assignment + "\n\n"
                "Approved worker sub-plan:\n" + plan + "\n\n"
                "Your subworker section:\n" + section + "\n\n"
                "Previous result:\n" + last_completed_response_[subject_id] + "\n\n"
                "Review feedback:\n" + review_text +
                buildOptionalEranaAdvisory({ "task", parent_worker, subject_id });
        } else {
            auto plan_it = worker_subplan_states_.find(subject_id);
            std::string assignment = plan_it == worker_subplan_states_.end() ? std::string{} : plan_it->second.assignment;
            std::string plan = plan_it == worker_subplan_states_.end() ? std::string{} : plan_it->second.plan;

            prompt =
                "You are " + promptIdentityForAgent(subject_id) + " inside Wizard Team App. "
                "Your current result for your worker assignment was not approved before acceptance. "
                "Improve the work for your assignment directly as needed, verify the corrected result, "
                "and return one concise updated result for Erasmus.\n\n"
                "Original task:\n" + current_task_utf8_ + "\n\n"
                "Your assignment from Erasmus:\n" + assignment + "\n\n"
                "Approved worker sub-plan:\n" + plan + "\n\n"
                "Previous result:\n" + last_completed_response_[subject_id] + "\n\n"
                "Review feedback:\n" + review_text +
                buildOptionalEranaAdvisory({ "task", subject_id });
        }

        routePromptToAgent(subject_id, prompt, L"System", false,
            subject_id + "-rework");
        updateAgentStatus(subject_id, "working");
        restoreAgentVisibleStatus(reviewer_id);
        markRelevantSupervisorsDirty(subject_id);
        addChatLine(L"System",
            requester_label + L" requested revisions before accepting " + subject_label() + L".",
            kErrorColor);

        // Escalate subworker model if review was rejected
        if (isSubworkerId(subject_id)) {
            maybeEscalateSubworkerModel(subject_id, "review_rejected", state.review_round);
        }
    };

    CompletionReviewState& state = it->second;
    if (reviewer_id == state.primary_reviewer) {
        state.primary_review = response;
        state.primary_review_complete = true;
        state.primary_wants_revision = responseRequestsRevision(
            response, "decision: approve", "decision: revise");
        if (state.primary_wants_revision) {
            request_rework(displayNameForAgentId(reviewer_id), response);
            return;
        }
        if (!state.secondary_reviewer.empty()) {
            std::string prompt = buildCompletionReviewPrompt(subject_id, state.secondary_reviewer, &state);
            routePromptToAgent(state.secondary_reviewer, prompt, L"System", false,
                subject_id + "-review-by-" + state.secondary_reviewer);
            updateAgentStatus(subject_id, "awaiting_review");
            updateAgentStatus(state.secondary_reviewer, "reviewing");
            restoreAgentVisibleStatus(state.primary_reviewer);
            markRelevantSupervisorsDirty(subject_id);
            return;
        }
        finalize_approved();
        return;
    }

    if (reviewer_id != state.secondary_reviewer) {
        return;
    }

    state.secondary_review = response;
    state.secondary_review_complete = true;
    state.secondary_wants_revision = responseRequestsRevision(
        response, "decision: approve", "decision: revise");
    if (state.secondary_wants_revision) {
        request_rework(displayNameForAgentId(reviewer_id), response);
        return;
    }
    finalize_approved();
}

namespace {
// Keyword sets for inline task complexity classification.
// Mirrors subworker_classifier.py but avoids blocking the UI thread with a subprocess.
const std::vector<std::string> kSimpleKeywords = {
    "review", "format", "formatting", "docs", "documentation",
    "rename", "lint", "linting", "typo", "comment", "comments",
    "verify", "check", "checking", "move", "copy", "list", "count",
    "cleanup", "clean up", "spelling", "whitespace", "style",
    "readme", "changelog", "license", "trivial", "simple",
    "log", "logging", "print", "cosmetic",
};
const std::vector<std::string> kComplexKeywords = {
    "implement", "implementation", "debug", "debugging",
    "security", "vulnerability", "architect", "architecture",
    "refactor", "refactoring", "create", "build", "building",
    "fix", "fixing", "diagnose", "diagnosis", "design",
    "optimize", "optimization", "performance", "concurrency",
    "threading", "async", "integration", "migrate", "migration",
    "rewrite", "restructure", "algorithm", "cryptograph",
    "authentication", "authorization", "injection", "exploit",
};
const std::string kStrongModel = "claude-opus-4-6";
const std::string kLightModel = "claude-sonnet-4-5";
} // namespace

std::string AppWindow::classifySubworkerComplexity(
    const std::string& section, const std::string& worker_assignment)
{
    // Inline keyword matching — no subprocess, no UI thread blocking.
    std::string text = section + " " + worker_assignment;
    for (auto& ch : text) {
        ch = static_cast<char>(std::tolower(static_cast<unsigned char>(ch)));
    }

    int simple_hits = 0;
    int complex_hits = 0;
    for (const auto& kw : kSimpleKeywords) {
        if (text.find(kw) != std::string::npos) {
            ++simple_hits;
        }
    }
    for (const auto& kw : kComplexKeywords) {
        if (text.find(kw) != std::string::npos) {
            ++complex_hits;
        }
    }

    if (complex_hits > 0 && complex_hits >= simple_hits) {
        return kStrongModel;
    }
    if (simple_hits > 0 && complex_hits == 0) {
        return kLightModel;
    }
    // Mixed or no signal — use default (strong model)
    return kStrongModel;
}

bool AppWindow::maybeEscalateSubworkerModel(
    const std::string& agent_id, const std::string& trigger, int failure_count)
{
    if (subworker_escalation_count_[agent_id] >= 1) {
        return false;
    }

    LaunchProfile current = profileForAgent(agent_id);

    // Already on strongest model — nowhere to escalate
    if (current.model == kStrongModel || current.model.find("opus") != std::string::npos) {
        return false;
    }

    // Inline escalation decision — mirrors subworker_classifier.py's should_escalate()
    bool should_escalate = false;
    std::string reason;
    if (trigger == "review_rejected") {
        should_escalate = true;
        reason = "review rejected";
    } else if (trigger == "stuck" || trigger == "needs_help") {
        should_escalate = true;
        reason = trigger;
    } else if (trigger == "stalled" && failure_count >= 2) {
        should_escalate = true;
        reason = "stalled " + std::to_string(failure_count) + " times";
    }

    if (!should_escalate) {
        return false;
    }

    std::string old_model = current.model;
    LaunchProfile escalated = current;
    escalated.model = kStrongModel;
    escalated.follow_default_launcher = true;
    applyProfileToAgent(agent_id, escalated, false);

    ++subworker_escalation_count_[agent_id];
    ++token_metrics_.subworker_escalations;

    std::wstring label = displayNameForAgentId(agent_id);
    addChatLine(L"System",
        L"Escalated " + label + L" from " + toWide(old_model) +
            L" to " + toWide(kStrongModel) + L" (" + toWide(reason) + L").",
        kAccent);
    return true;
}

void AppWindow::launchSubworkersFor(const std::string& worker_id) {
    auto it = worker_subplan_states_.find(worker_id);
    if (it == worker_subplan_states_.end()) {
        return;
    }

    TreeAgent* worker = findTreeAgentMutable(tree_agents_, worker_id);
    if (worker) {
        worker->children.clear();
        for (int index = 1; index <= 3; ++index) {
            worker->children.push_back({
                subworkerIdFor(worker_id, index),
                subworkerLabelFor(worker_id, index),
                "subworker",
                "waiting",
                {}
            });
        }
    }

    it->second.subworkers_launched = true;
    refreshTree();
    syncTerminalTabs();
    updateAgentStatus(worker_id, "supervising");

    for (int index = 1; index <= 3; ++index) {
        std::string child_id = subworkerIdFor(worker_id, index);
        std::string section = extractSubworkerSection(it->second.plan, index);
        if (section.empty()) {
            section =
                "Take ownership of the concrete part of " + worker_id +
                "'s assignment that best matches " + child_id + ".";
        }

        // Classify task complexity and assign per-subworker model
        std::string recommended = classifySubworkerComplexity(section, it->second.assignment);
        if (!recommended.empty()) {
            LaunchProfile child_profile = profileForAgent(child_id);
            if (child_profile.model != recommended) {
                child_profile.model = recommended;
                child_profile.follow_default_launcher = true;
                applyProfileToAgent(child_id, child_profile, false);
            }
            bool is_light = (recommended.find("sonnet") != std::string::npos);
            if (is_light) {
                ++token_metrics_.subworker_light_model_launches;
            } else {
                ++token_metrics_.subworker_strong_model_launches;
            }
        }

        std::string prompt =
            "You are " + promptIdentityForAgent(child_id) + " inside Wizard Team App. "
            "Execute your subtask directly in the target project. "
            "Do the work, verify the result with a direct check, then summarize the concrete changes you made. "
            "Only claim exact properties if you explicitly verified them.\n\n"
            "Original task:\n" + current_task_utf8_ + "\n\n"
            "Your parent worker assignment:\n" + it->second.assignment + "\n\n"
            "Approved worker sub-plan:\n" + it->second.plan + "\n\n"
            "Your subworker section:\n" + section +
            buildOptionalEranaAdvisory({ "task", worker_id, child_id });
        routePromptToAgent(child_id, prompt, L"System", false, child_id + "-task");
        updateAgentStatus(child_id, "working");
    }
}

bool AppWindow::areAllSubworkersDone(const std::string& worker_id) const {
    std::vector<std::string> children = directChildAgentIds(worker_id);
    if (children.empty()) {
        return false;
    }
    for (const auto& child_id : children) {
        auto it = worker_finished_.find(child_id);
        if (it == worker_finished_.end() || !it->second) {
            return false;
        }
        // A subworker with a pending completion review is not truly done —
        // it may receive a revision request that resets worker_finished_.
        if (completion_review_states_.contains(child_id)) {
            return false;
        }
    }
    return true;
}

void AppWindow::onSubworkersDone(const std::string& worker_id) {
    auto it = worker_subplan_states_.find(worker_id);
    if (it == worker_subplan_states_.end() || it->second.synthesis_started) {
        return;
    }

    it->second.synthesis_started = true;
    updateAgentStatus(worker_id, "synthesizing");

    std::ostringstream outputs;
    for (const auto& child_id : directChildAgentIds(worker_id)) {
        outputs << "=== " << child_id << " ===\n"
                << last_completed_response_[child_id] << "\n\n";
    }

    std::string prompt =
        "You are " + promptIdentityForAgent(worker_id) + " inside Wizard Team App. "
        "Synthesize your subworker results into one concise report for Erasmus. "
        "State what was completed for your assignment, what you directly verified, and any remaining risk. "
        "Only claim facts supported by the subworker outputs.\n\n"
        "Original task:\n" + current_task_utf8_ + "\n\n"
        "Your assignment from Erasmus:\n" + it->second.assignment + "\n\n"
        "Subworker outputs:\n" + outputs.str() +
        buildOptionalEranaAdvisory({ "task", worker_id });
    routePromptToAgent(worker_id, prompt, L"System", false, worker_id + "-synthesis");
    updateAgentStatus(worker_id, "synthesizing");
}

void AppWindow::onWorkersDone() {
    if (phase_ != Phase::Execution || run_mode_ != TeamRunMode::Full || !synthesis_result_.empty()) {
        return;
    }

    // Do not advance to synthesis if any worker or subworker still has a pending completion review.
    for (const auto& [subject_id, state] : completion_review_states_) {
        if (!worker_finished_[subject_id]) {
            return;
        }
    }

    setPhase(Phase::Synthesis, "workers_done");
    oversight_round_ = 0;
    addChatLine(L"System", L"All worker task prompts completed. Erasmus is synthesizing the results.", kDimText);
    setStatusText(0, L"Synthesis phase");
    updateAgentStatus("erasmus", leaderBaselineStatus("erasmus"));
    updateAgentStatus("fenrus", leaderBaselineStatus("fenrus"));

    std::string prompt = buildFinalSynthesisPrompt();
    routePromptToAgent("erasmus", prompt, L"System", false, "erasmus-synthesis");
}

bool AppWindow::demoteToExecutionPhase(const std::string& reason, const std::wstring& message) {
    if (run_mode_ != TeamRunMode::Full ||
        (phase_ != Phase::Synthesis && phase_ != Phase::Validation)) {
        return false;
    }

    synthesis_result_.clear();
    validation_result_.clear();
    oversight_round_ = 0;
    setPhase(Phase::Execution, reason);
    setStatusText(0, L"Execution phase");
    updateAgentStatus("erasmus", leaderBaselineStatus("erasmus"));
    updateAgentStatus("fenrus", leaderBaselineStatus("fenrus"));
    if (!message.empty()) {
        addChatLine(L"System", message, kErrorColor);
    }
    return true;
}

void AppWindow::onSynthesisDone(const std::string& synthesis) {
    if (phase_ != Phase::Synthesis) {
        return;
    }

    setPhase(Phase::Validation, "synthesis_done");
    oversight_round_ = 0;
    synthesis_result_ = synthesis;
    synthesis_agent_id_ = "erasmus";
    validation_agent_id_ = "fenrus";
    updateAgentStatus("erasmus", leaderBaselineStatus("erasmus"));
    updateAgentStatus("fenrus", leaderBaselineStatus("fenrus"));
    addChatLine(L"System", L"Fenrus is validating Erasmus's synthesis against the worker output.", kDimText);
    setStatusText(0, L"Validation phase");

    std::string prompt = buildFinalValidationPrompt(synthesis);
    routePromptToAgent("fenrus", prompt, L"System", false, "fenrus-validation");
}

void AppWindow::handleValidationFailure(const std::string& validation) {
    validation_result_ = validation;
    oversight_round_ = 0;

    if (run_mode_ == TeamRunMode::Simple) {
        worker_finished_[simple_execution_agent_] = false;
        setPhase(Phase::Execution, "simple_validation_failed");
        updateAgentStatus("erasmus", leaderBaselineStatus("erasmus"));
        updateAgentStatus("fenrus", leaderBaselineStatus("fenrus"));
        addChatLine(L"System",
            displayNameForAgentId(simple_supervisor_agent_) + L" requested execution revisions before completion.",
            kErrorColor);
        setStatusText(0, L"Execution phase");

        std::string prompt =
            "You are " + promptIdentityForAgent(simple_execution_agent_) + " inside Wizard Team App simple mode. "
            "Execute the task directly using the agreed plan again. "
            "The supervisor did not approve the current result. Improve the work accordingly, "
            "verify the corrected result, and report only the concrete completed result.\n\n"
            "Original task:\n" + current_task_utf8_ + "\n\n"
            "Agreed plan:\n" + erasmus_plan_ + "\n\n"
            "Previous result:\n" + synthesis_result_ + "\n\n"
            "Validation feedback from " + simple_supervisor_agent_ + ":\n" + validation +
            buildOptionalEranaAdvisory({ "task", "plan" });
        routePromptToAgent(simple_execution_agent_, prompt, L"System", false,
            "simple-execution-" + simple_execution_agent_ + "-rework");
        updateAgentStatus(simple_execution_agent_, "working");
        return;
    }

    setPhase(Phase::Synthesis, "validation_failed");
    updateAgentStatus("erasmus", leaderBaselineStatus("erasmus"));
    updateAgentStatus("fenrus", leaderBaselineStatus("fenrus"));
    addChatLine(L"System",
        displayNameForAgentId(validationAgentId()) + L" requested synthesis revisions before completion.",
        kErrorColor);
    setStatusText(0, L"Synthesis phase");

    std::ostringstream outputs;
    for (const auto& worker : { std::string("worker-1"), std::string("worker-2"), std::string("worker-3") }) {
        outputs << "=== " << worker << " ===\n"
                << last_completed_response_[worker] << "\n\n";
    }

    std::string prompt =
        "You are Wizard Erasmus. Revise the final synthesis because validation did not approve it. "
        "Correct unsupported claims, address the validation findings, and return one revised final summary. "
        "Only claim checks you directly performed or that are explicitly supported by the worker outputs.\n\n"
        "Original task:\n" + current_task_utf8_ + "\n\n"
        "Current synthesis:\n" + synthesis_result_ + "\n\n"
        "Validation feedback:\n" + validation + "\n\n"
        "Worker outputs:\n" + outputs.str() +
        buildOptionalEranaAdvisory({ "task", "synthesis" });
    routePromptToAgent("erasmus", prompt, L"System", false, "erasmus-synthesis-revise");
}

void AppWindow::onValidationDone(const std::string& validation) {
    if (phase_ != Phase::Validation) {
        return;
    }

    ValidationVerdict verdict = parseValidationVerdict(validation);
    if (verdict == ValidationVerdict::Fail || verdict == ValidationVerdict::Unknown) {
        handleValidationFailure(validation);
        return;
    }

    setPhase(Phase::Complete, "validation_done");
    validation_result_ = validation;
    if (run_mode_ == TeamRunMode::Simple && !simple_execution_agent_.empty()) {
        worker_finished_[simple_execution_agent_] = true;
        updateAgentStatus(simple_execution_agent_, "done");
    }
    updateAgentStatus("erasmus", leaderBaselineStatus("erasmus"));
    updateAgentStatus("fenrus", leaderBaselineStatus("fenrus"));
    addChatLine(L"System", L"Task complete. Summary is available in the Summary tab.", kDimText);
    if (!deferred_follow_up_notes_.empty()) {
        addChatLine(
            L"System",
            L"Deferred follow-up notes are queued in TEAM_PLAN.md for the next run.",
            kDimText,
            true);
    }
    setStatusText(0, L"Complete");
    renderSummaryView();
    showTab(2);
}

void AppWindow::updateAgentStatus(const std::string& idPrefix, const std::string& newStatus) {
    bool changed = false;
    std::function<void(std::vector<TreeAgent>&)> apply = [&](std::vector<TreeAgent>& agents) {
        for (auto& agent : agents) {
            if (agent.id == idPrefix) {
                if (agent.status != newStatus) {
                    agent.status = newStatus;
                    changed = true;
                }
            }
            apply(agent.children);
        }
    };
    apply(tree_agents_);
    if (newStatus == "error" || newStatus == "paused") {
        had_agent_errors_ = true;
    }
    if (changed) {
        appendRunLogEvent("agent_status", idPrefix + " -> " + newStatus);
        markRelevantSupervisorsDirty(idPrefix);
        if ((idPrefix == "erasmus" || idPrefix == "fenrus") && sidebar_art_) {
            InvalidateRect(sidebar_art_, nullptr, FALSE);
        }
    }
    refreshTree();
}

void AppWindow::handleCompletedPrompt(const std::string& process_id, const CompletedPrompt& raw_prompt) {
    AgentProcess* proc = runtimeSessionByProcessId(process_id);
    if (!proc) {
        return;
    }

    // Sanitize response so that any non-UTF-8 bytes (e.g. Windows-1252 from
    // ConPTY) are replaced before the string enters JSON-serialized state.
    CompletedPrompt prompt{ raw_prompt.tag, sanitizeUtf8(raw_prompt.response) };

    const std::string base_id = resolveAgentIdForProcess(proc->id);
    last_completed_response_[base_id] = prompt.response;
    pending_agent_resumes_.erase(base_id);
    if (proc) {
        proc->clearFailedRun();
    }
    terminal_view_.invalidate();

    COLORREF color = kWorkerColor;
    if (base_id == "erasmus") {
        color = kErasmusColor;
    } else if (base_id == "fenrus") {
        color = kFenrusColor;
    } else if (isEranaId(base_id)) {
        color = kEranaColor;
    }

    const TreeAgent* agent = findTreeAgent(tree_agents_, base_id);
    std::wstring label = agent ? agent->label : proc->label;
    auto restoreNonLeaderStatus = [&](const std::string& agent_id) {
        restoreAgentVisibleStatus(agent_id);
    };

    if (startsWith(prompt.tag, "erasmus-plan") || startsWith(prompt.tag, "erasmus-adjust")) {
        erasmus_plan_ = prompt.response;
        erasmus_history_ += "\n" + prompt.response;
        addChatLine(L"Erasmus", toWide(prompt.response), color, true);
        plan_review_pending_ = true;
        updateAgentStatus("erasmus", leaderBaselineStatus("erasmus"));
        maybeRequestEranaCommentary(
            startsWith(prompt.tag, "erasmus-adjust") ? "revised-plan" : "initial-plan",
            startsWith(prompt.tag, "erasmus-adjust") ? "Erasmus revised plan" : "Erasmus initial plan",
            prompt.response);
        std::string review_prompt = buildFenrusPlanReviewPrompt();
        routePromptToAgent("fenrus", review_prompt, L"System", false, "fenrus-review");
        updateAgentStatus("fenrus", leaderBaselineStatus("fenrus"));
        return;
    }

    if ((startsWith(prompt.tag, "worker-") && prompt.tag.find("-plan") != std::string::npos) ||
        (startsWith(prompt.tag, "worker-") && prompt.tag.find("-plan-revise") != std::string::npos)) {
        std::string worker_id = primaryWorkerIdFromTag(prompt.tag);
        if (!worker_id.empty()) {
            auto& state = worker_subplan_states_[worker_id];
            state.plan = prompt.response;
            state.erasmus_review.clear();
            state.fenrus_review.clear();
            state.erasmus_review_complete = false;
            state.fenrus_review_complete = false;
            state.erasmus_wants_revision = false;
            state.fenrus_wants_revision = false;
            addChatLine(label, toWide(prompt.response), color, true);
            updateAgentStatus(worker_id, "planning");
            maybeRequestEranaCommentary(
                worker_id + (prompt.tag.find("-plan-revise") != std::string::npos ? "-revised-subplan" : "-subplan"),
                promptIdentityForAgent(worker_id) +
                    (prompt.tag.find("-plan-revise") != std::string::npos ? " revised sub-plan" : " sub-plan"),
                prompt.response,
                "Worker assignment:\n" + state.assignment);
            startWorkerSubplanReview(worker_id);
            return;
        }
    }

    if (startsWith(prompt.tag, "erasmus-review-") && prompt.tag.find("-subplan") != std::string::npos) {
        std::string worker_id = primaryWorkerIdFromTag(prompt.tag);
        if (!worker_id.empty()) {
            auto& state = worker_subplan_states_[worker_id];
            state.erasmus_review = prompt.response;
            ReviewDecision decision = parseReviewDecision(
                prompt.response, "decision: approve", "decision: revise");
            state.erasmus_review_complete = decision != ReviewDecision::Unknown;
            state.erasmus_wants_revision = decision == ReviewDecision::Revise;
            addChatLine(L"Erasmus", toWide(prompt.response), color, true);
            updateAgentStatus("erasmus", leaderBaselineStatus("erasmus"));
            if (decision == ReviewDecision::Unknown) {
                updateAgentStatus(worker_id, "planning");
                addChatLine(
                    L"System",
                    L"Erasmus review for " + displayNameForAgentId(worker_id) +
                        L" was not actionable. Keeping the worker in planning until the review returns DECISION: APPROVE or DECISION: REVISE.",
                    kErrorColor,
                    true);
                return;
            }
            std::string review_prompt = buildWorkerSubplanReviewPrompt(worker_id, "fenrus");
            routePromptToAgent("fenrus", review_prompt, L"System", false, "fenrus-review-" + worker_id + "-subplan");
            updateAgentStatus("fenrus", leaderBaselineStatus("fenrus"));
            return;
        }
    }

    if (startsWith(prompt.tag, "fenrus-review-") && prompt.tag.find("-subplan") != std::string::npos) {
        std::string worker_id = primaryWorkerIdFromTag(prompt.tag);
        if (!worker_id.empty()) {
            auto& state = worker_subplan_states_[worker_id];
            state.fenrus_review = prompt.response;
            ReviewDecision decision = parseReviewDecision(
                prompt.response, "decision: approve", "decision: revise");
            state.fenrus_review_complete = decision != ReviewDecision::Unknown;
            state.fenrus_wants_revision = decision == ReviewDecision::Revise;
            addChatLine(L"Fenrus", toWide(prompt.response), color, true);
            updateAgentStatus("fenrus", leaderBaselineStatus("fenrus"));
            if (decision == ReviewDecision::Unknown) {
                updateAgentStatus(worker_id, "planning");
                addChatLine(
                    L"System",
                    L"Fenrus review for " + displayNameForAgentId(worker_id) +
                        L" was not actionable. Keeping the worker in planning until the review returns DECISION: APPROVE or DECISION: REVISE.",
                    kErrorColor,
                    true);
                return;
            }
            finishWorkerSubplanReview(worker_id);
            return;
        }
    }

    if (std::string review_subject = reviewSubjectIdFromTag(prompt.tag); !review_subject.empty()) {
        addChatLine(label, toWide(prompt.response), color);
        if (isLeaderId(base_id)) {
            updateAgentStatus(base_id, leaderBaselineStatus(base_id));
        } else {
            restoreNonLeaderStatus(base_id);
        }
        recordCompletionReview(review_subject, base_id, prompt.response);
        return;
    }

    if (startsWith(prompt.tag, "fenrus-review")) {
        fenrus_history_ += "\n" + prompt.response;
        addChatLine(L"Fenrus", toWide(prompt.response), color, true);
        plan_review_pending_ = false;
        updateAgentStatus("fenrus", leaderBaselineStatus("fenrus"));

        std::string lower = toLowerCopy(prompt.response);
        bool wants_revision = lower.find("decision: revise") != std::string::npos;
        if (!wants_revision && lower.find("decision: execute") == std::string::npos) {
            wants_revision = lower.find("revise") != std::string::npos;
        }
        if (wants_revision) {
            if (review_round_ >= kMaxReviewRounds) {
                addChatLine(
                    L"System",
                    L"Fenrus still requested revisions after " +
                        std::to_wstring(kMaxReviewRounds) +
                        L" plan review rounds. Team App is proceeding with the current plan so supervisors can redirect execution later.",
                    kErrorColor);
                if (run_mode_ == TeamRunMode::Simple) {
                    launchSimpleExecution();
                } else {
                    spawnWorkers(erasmus_plan_);
                }
                return;
            }
            ++review_round_;
            std::string revise_prompt;
            if (run_mode_ == TeamRunMode::Simple) {
                revise_prompt =
                    "Fenrus reviewed your plan and requested revisions. "
                    "Adjust the plan accordingly, keep it directly executable by one person, and do not split it into worker or subworker assignments.\n\n"
                    "Return the revised plan in this response; do not continue broad repo exploration here.\n\n"
                    "Fenrus review:\n" + prompt.response + "\n\nCurrent plan:\n" + erasmus_plan_ +
                    buildOptionalEranaAdvisory({ "task", "plan" });
            } else {
                revise_prompt =
                    "Fenrus reviewed your plan and requested revisions. "
                    "Adjust the plan accordingly, keep exactly three worker assignments, and be concrete.\n\n"
                    "Return the revised plan in this response; do not continue broad repo exploration here.\n\n"
                    "Fenrus review:\n" + prompt.response + "\n\nCurrent plan:\n" + erasmus_plan_ +
                    buildOptionalEranaAdvisory({ "task", "plan" });
            }
            routePromptToAgent("erasmus", revise_prompt, L"System", false, "erasmus-adjust");
            updateAgentStatus("erasmus", leaderBaselineStatus("erasmus"));
        } else if (!workers_launched_) {
            if (run_mode_ == TeamRunMode::Simple) {
                launchSimpleExecution();
            } else {
                spawnWorkers(erasmus_plan_);
            }
        }
        return;
    }

    if (startsWith(prompt.tag, "simple-execution-")) {
        addChatLine(label, toWide(prompt.response), color);
        onSimpleExecutionDone(base_id, prompt.response);
        return;
    }

    if (isSubworkerId(base_id) && startsWith(prompt.tag, base_id + "-")) {
        addChatLine(label, toWide(prompt.response), color);
        maybeRequestEranaCommentary(
            base_id + "-review",
            promptIdentityForAgent(base_id) + " completed result under worker review",
            prompt.response,
            "This subworker result is entering worker review. Offer only optional optimization, code-quality, or verification suggestions.");
        worker_finished_[base_id] = false;
        startCompletionReview(base_id);
        return;
    }

    if (isPrimaryWorkerId(base_id) &&
        (startsWith(prompt.tag, base_id + "-synthesis") || startsWith(prompt.tag, base_id + "-rework") ||
         startsWith(prompt.tag, base_id + "-redirect"))) {
        addChatLine(label, toWide(prompt.response), color);
        maybeRequestEranaCommentary(
            base_id + "-review",
            promptIdentityForAgent(base_id) + " completed result under leader review",
            prompt.response,
            "This worker result is entering leader review. Offer only optional optimization, code-quality, or verification suggestions.");
        worker_finished_[base_id] = false;
        startCompletionReview(base_id);
        return;
    }

    if (startsWith(prompt.tag, "erasmus-synthesis")) {
        addChatLine(L"Erasmus", toWide(prompt.response), color);
        onSynthesisDone(prompt.response);
        return;
    }

    if (startsWith(prompt.tag, "fenrus-validation") || startsWith(prompt.tag, "erasmus-validation")) {
        addChatLine(label, toWide(prompt.response), color);
        validation_agent_id_ = base_id;
        onValidationDone(prompt.response);
        return;
    }

    if (startsWith(prompt.tag, "Erana-comment-")) {
        std::string response = trimCopy(prompt.response);
        std::vector<std::string> scopes = eranaScopesFromCommentTag(prompt.tag);
        bool unavailable = startsWith(toLowerCopy(response), "gemini unavailable:");
        if (!response.empty() && !unavailable) {
            for (const auto& scope : scopes) {
                erana_advice_by_scope_[scope] = response;
                if (scope == "task" || scope == "plan" || scope == "synthesis") {
                    markSupervisorDirty("erasmus");
                    markSupervisorDirty("fenrus");
                } else if (isPrimaryWorkerId(scope) || isSubworkerId(scope)) {
                    markRelevantSupervisorsDirty(scope);
                }
            }
        }
        if (!response.empty()) {
            addChatLine(L"Erana", toWide(response), unavailable ? kDimText : kEranaColor, true);
            updateAgentStatus(kEranaId, "waiting");
        } else {
            updateAgentStatus(kEranaId, "waiting");
        }
        dispatchInitialErasmusPlanIfReady(true);
        return;
    }

    if (startsWith(prompt.tag, "manual-followup-erasmus")) {
        auto decision = parseFollowUpDecision(prompt.response);
        std::string reply = decision && !trimCopy(decision->reply).empty()
            ? decision->reply
            : trimCopy(prompt.response);
        if (!reply.empty()) {
            addChatLine(L"Erasmus", toWide(reply), color, phase_ == Phase::Planning);
        }

        bool peer_note_sent = false;
        int interventions = 0;
        if (decision) {
            if (decision->mode == FollowUpActionMode::Defer && !trimCopy(decision->detail).empty()) {
                deferred_follow_up_notes_.push_back(decision->detail);
                addChatLine(
                    L"System",
                    L"Erasmus queued a deferred follow-up for after the current plan completes.",
                    kDimText,
                    true);
            } else if (decision->mode == FollowUpActionMode::Adjust) {
                std::vector<std::string> targets = teamChatDirectiveTargetIds();
                interventions = applySupervisorDirectives(base_id, prompt.response, &targets);
                peer_note_sent = applyPeerLeaderNote(base_id, prompt.response);
                if (interventions > 0) {
                    addChatLine(
                        L"System",
                        L"Erasmus adjusted the active implementation in response to the user follow-up.",
                        kDimText);
                }
                if (!targets.empty()) {
                    for (const auto& target_id : targets) {
                        markRelevantSupervisorsDirty(target_id);
                    }
                }
            }
        }

        if (isLeaderId(base_id)) {
            updateAgentStatus(base_id, leaderBaselineStatus(base_id));
        }
        if (decision && decision->mode == FollowUpActionMode::Adjust && interventions == 0 && !peer_note_sent) {
            addChatLine(
                L"System",
                L"Erasmus kept the current implementation after reviewing the follow-up.",
                kDimText);
        }
        return;
    }

    if (startsWith(prompt.tag, "manual-") || startsWith(prompt.tag, "oversight-") ||
        startsWith(prompt.tag, "leader-note-")) {
        bool is_oversight_turn =
            startsWith(prompt.tag, "oversight-") &&
            (phase_ == Phase::Execution || phase_ == Phase::Synthesis || phase_ == Phase::Validation);
        std::vector<SupervisorDirective> oversight_directives;
        if (is_oversight_turn) {
            oversight_directives = parseSupervisorDirectives(prompt.response, superviseeIds(base_id));
        }
        bool plan_related =
            phase_ == Phase::Planning ||
            (isPrimaryWorkerId(base_id) &&
             worker_subplan_states_.contains(base_id) &&
             !worker_subplan_states_[base_id].subworkers_launched &&
             !worker_subplan_states_[base_id].synthesis_started);
        if (!plan_related && is_oversight_turn) {
            for (const auto& directive : oversight_directives) {
                auto state_it = worker_subplan_states_.find(directive.worker_id);
                if (directive.mode != SupervisorDirectiveMode::Continue &&
                    isPrimaryWorkerId(directive.worker_id) &&
                    state_it != worker_subplan_states_.end() &&
                    !state_it->second.subworkers_launched &&
                    !state_it->second.synthesis_started &&
                    !worker_finished_[directive.worker_id]) {
                    plan_related = true;
                    break;
                }
            }
        }
        addChatLine(label, toWide(prompt.response), color, plan_related);
        if (is_oversight_turn) {
            int interventions = 0;
            if (phase_ == Phase::Execution) {
                interventions = applySupervisorDirectives(base_id, prompt.response);
            }
            bool peer_note_sent = isLeaderId(base_id) && applyPeerLeaderNote(base_id, prompt.response);
            if (interventions > 0) {
                addChatLine(L"System",
                    displayNameForAgentId(base_id) + L" issued " + std::to_wstring(interventions) + L" supervisory correction(s).",
                    kDimText);
            }
            if (peer_note_sent) {
                addChatLine(L"System",
                    displayNameForAgentId(base_id) + L" also reviewed the other leader's work.",
                    kDimText);
            }
            if (!oversight_directives.empty() && interventions == 0 && !peer_note_sent) {
                addChatLine(L"System",
                    displayNameForAgentId(base_id) + L" supervised the run and kept all current supervisees on CONTINUE.",
                    kDimText);
            } else if (oversight_directives.empty() && !peer_note_sent) {
                addChatLine(L"System",
                    displayNameForAgentId(base_id) + L" supervision response was not actionable.",
                    kErrorColor);
            }
            if (isLeaderId(base_id)) {
                updateAgentStatus(base_id, leaderBaselineStatus(base_id));
            } else {
                restoreNonLeaderStatus(base_id);
            }
        } else {
            if (isLeaderId(base_id)) {
                updateAgentStatus(base_id, leaderBaselineStatus(base_id));
            } else {
                restoreNonLeaderStatus(base_id);
            }
        }
        return;
    }

    addChatLine(label, toWide(prompt.response), color);
}

void AppWindow::handleAgentTermination(const std::string& process_id) {
    AgentProcess* proc = runtimeSessionByProcessId(process_id);
    if (!proc) {
        return;
    }

    const std::string base_id = resolveAgentIdForProcess(proc->id);
    if (proc->usesExecTransport()) {
        std::optional<FailedRun> failed = proc->failedRun();
        if (proc->usesExecTransport()) {
            proc->finalizeFinishedRun();
        }
        if (proc->status == AgentStatus::Error && phase_ != Phase::Complete) {
            std::wstring label = proc->label.empty() ? displayNameForAgentId(base_id) : proc->label;
            bool online_now = applyNetworkProbeResult(
                network_available_,
                probeNetworkAvailability(),
                network_probe_failures_);
            unsigned long long now_tick = static_cast<unsigned long long>(GetTickCount64());
            network_available_ = online_now;
            if (failed && !failed->prompt.empty() && !failed->tag.empty()) {
                bool automatic_retry =
                    failed->likely_transient ||
                    !online_now ||
                    looksLikeRecoverableCodexExecArgvBug(failed->detail);
                PendingResume pending{
                    .prompt = failed->prompt,
                    .tag = failed->tag,
                    .detail = failed->detail,
                    .wait_for_network = !online_now,
                    .automatic_retry = automatic_retry,
                    .resume_attempts = 0,
                    .queued_tick = now_tick,
                    .next_retry_tick =
                        (automatic_retry && online_now) ? (now_tick + automaticResumeRetryDelayMs(0)) : 0,
                };
                pending_agent_resumes_[base_id] = pending;
                proc->clearFailedRun();
                std::wstring msg = label + L" paused after a CLI exec failure";
                if (pending.automatic_retry && pending.wait_for_network) {
                    msg += L". The app will retry automatically when network connectivity returns. Leaders will also see the pause during supervision, or you can type 'go on' in Chat or any terminal input.";
                } else if (pending.automatic_retry) {
                    msg += L". The app will retry automatically shortly. Leaders will also see the pause during supervision, or you can type 'go on' in Chat or any terminal input.";
                } else {
                    msg += L". Type 'go on' in Chat or any terminal input to retry this step, or let a leader redirect the work.";
                }
                updateAgentStatus(base_id, "paused");
                markRelevantSupervisorsDirty(base_id);
                addChatLine(L"System", msg, kErrorColor);
            } else {
                addChatLine(L"System", label + L" session failed.", kErrorColor);
                updateAgentStatus(base_id, "error");
            }
        }
        return;
    }

    if (proc->backend == SessionBackend::ConPty && isEranaId(base_id)) {
        std::optional<FailedRun> failed = proc->failedRun();
        if (failed && !trimCopy(failed->detail).empty()) {
            std::string detail = tailExcerpt(trimCopy(failed->detail), 220);
            addChatLine(L"Erana",
                L"Gemini unavailable: " + toWide(detail),
                kDimText,
                true);
            proc->clearFailedRun();
        } else if (proc->status == AgentStatus::Error) {
            addChatLine(L"Erana",
                L"Gemini unavailable: the Gemini CLI session exited unexpectedly.",
                kDimText,
                true);
        }
        updateAgentStatus(base_id, "waiting");
        return;
    }

    if (proc->backend == SessionBackend::LegacyPipe) {
        auto tag_it = legacy_prompt_tags_.find(proc->id);
        if (tag_it != legacy_prompt_tags_.end()) {
            std::string tag = tag_it->second;
            std::string agent_id_for_proc;
            auto agent_it = legacy_prompt_agents_.find(proc->id);
            if (agent_it != legacy_prompt_agents_.end()) {
                agent_id_for_proc = agent_it->second;
            }
            std::string output;
            {
                std::lock_guard lock(proc->outputMutex);
                output = proc->outputBuffer;
            }

            // Detect error exits: non-zero exit code and no valid tag markers.
            bool has_tags = output.find("<<" + tag + ":BEGIN>>") != std::string::npos &&
                            output.find("<<" + tag + ":END>>") != std::string::npos;
            if (proc->status == AgentStatus::Error && !has_tags) {
                std::wstring label = proc->label.empty()
                    ? displayNameForAgentId(base_id) : proc->label;
                std::string detail = tailExcerpt(trimCopy(output), 300);
                addChatLine(L"System",
                    label + L" legacy pipe process failed (exit " +
                    std::to_wstring(proc->exitCode) + L")." +
                    (detail.empty() ? L"" : L" Output: " + toWide(detail)),
                    kErrorColor);

                // Queue for retry via the same pending-resume mechanism as exec transport.
                if (!agent_id_for_proc.empty() && phase_ != Phase::Complete) {
                    unsigned long long now_tick = static_cast<unsigned long long>(GetTickCount64());
                    PendingResume pending{
                        .prompt = legacy_prompt_bodies_[proc->id],
                        .tag = tag,
                        .detail = detail,
                        .wait_for_network = !network_available_,
                        .automatic_retry = false,
                        .resume_attempts = 0,
                        .queued_tick = now_tick,
                        .next_retry_tick = 0,
                    };
                    pending_agent_resumes_[agent_id_for_proc] = pending;
                    updateAgentStatus(agent_id_for_proc, "paused");
                    markRelevantSupervisorsDirty(agent_id_for_proc);
                }
                legacy_prompt_tags_.erase(tag_it);
                legacy_prompt_agents_.erase(proc->id);
                legacy_prompt_bodies_.erase(proc->id);
                return;
            }

            std::string response = output;
            if (auto tagged = extractTaggedText(output, tag)) {
                response = *tagged;
            }
            handleCompletedPrompt(proc->id, CompletedPrompt{ tag, response });
            legacy_prompt_tags_.erase(tag_it);
            legacy_prompt_agents_.erase(proc->id);
            legacy_prompt_bodies_.erase(proc->id);
            return;
        }
    }

    if (proc->backend == SessionBackend::ConPty && phase_ != Phase::Complete && proc->status == AgentStatus::Error) {
        std::wstring label = proc->label.empty() ? displayNameForAgentId(base_id) : proc->label;
        addChatLine(L"System", label + L" terminal session exited unexpectedly.", kErrorColor);
        updateAgentStatus(base_id, "error");
    }
}

// ── Self-rebuild: exit → build → relaunch ─────────────────────────
void AppWindow::scheduleSelfRebuild() {
    std::filesystem::path repo_root = resolveRepoRoot();
    if (repo_root.empty()) {
        addChatLine(L"System", L"Self-rebuild failed: could not locate the Wizard Erasmus repo root.", kErrorColor);
        return;
    }

    // 1. Persist session state so we can resume after relaunch.
    persistRestorableSessionState(true);
    std::filesystem::path state_path = restore_state_path_;
    if (state_path.empty() || !std::filesystem::exists(state_path)) {
        addChatLine(L"System", L"Self-rebuild failed: could not save session state.", kErrorColor);
        return;
    }

    // 2. Resolve paths.
    std::filesystem::path exe_path = std::filesystem::path(repo_root) / "build" / "src" / "team_app" / "wizard_team_app.exe";
    std::filesystem::path prev_exe = exe_path;
    prev_exe.replace_extension(".prev.exe");
    std::filesystem::path build_log = repo_root / "build" / "self_rebuild.log";
    std::filesystem::path script_path = repo_root / "build" / "self_rebuild.cmd";

    // 3. Write the rebuild batch script.
    //    It waits for us to exit, backs up the exe, builds, and relaunches.
    DWORD our_pid = GetCurrentProcessId();
    std::ofstream script(script_path, std::ios::binary | std::ios::trunc);
    if (!script) {
        addChatLine(L"System", L"Self-rebuild failed: could not write rebuild script.", kErrorColor);
        return;
    }
    script
        << "@echo off\r\n"
        << "echo Wizard Team App self-rebuild starting...\r\n"
        << "echo Waiting for PID " << our_pid << " to exit...\r\n"
        << ":wait\r\n"
        << "tasklist /FI \"PID eq " << our_pid << "\" 2>NUL | find /I \"" << our_pid << "\" >NUL\r\n"
        << "if not errorlevel 1 (\r\n"
        << "    timeout /t 1 /nobreak >NUL\r\n"
        << "    goto wait\r\n"
        << ")\r\n"
        << "echo Process exited. Backing up current exe...\r\n"
        << "if exist \"" << exe_path.string() << "\" (\r\n"
        << "    copy /Y \"" << exe_path.string() << "\" \"" << prev_exe.string() << "\" >NUL 2>&1\r\n"
        << ")\r\n"
        << "echo Building...\r\n"
        << "cd /d \"" << repo_root.string() << "\"\r\n"
        << "cmake --build build --target wizard_team_app > \"" << build_log.string() << "\" 2>&1\r\n"
        << "if errorlevel 1 (\r\n"
        << "    echo Build FAILED. Relaunching previous build...\r\n"
        << "    if exist \"" << prev_exe.string() << "\" (\r\n"
        << "        start \"\" \"" << prev_exe.string() << "\" --restore-run \"" << state_path.string() << "\" --build-failed \"" << build_log.string() << "\"\r\n"
        << "    ) else (\r\n"
        << "        start \"\" \"" << exe_path.string() << "\" --restore-run \"" << state_path.string() << "\" --build-failed \"" << build_log.string() << "\"\r\n"
        << "    )\r\n"
        << "    exit /b 1\r\n"
        << ")\r\n"
        << "echo Build succeeded. Launching new build...\r\n"
        << "start \"\" \"" << exe_path.string() << "\" --restore-run \"" << state_path.string() << "\"\r\n";
    script.close();

    // 4. Launch the script detached and exit.
    addChatLine(L"System", L"Self-rebuild scheduled. Saving session and exiting for rebuild...", kAccent);
    appendRunLogEvent("self_rebuild", "script=" + script_path.string());

    STARTUPINFOW si{};
    si.cb = sizeof(si);
    si.dwFlags = STARTF_USESHOWWINDOW;
    si.wShowWindow = SW_MINIMIZE;
    PROCESS_INFORMATION pi{};
    std::wstring cmd = L"cmd.exe /c \"" + script_path.wstring() + L"\"";
    if (CreateProcessW(nullptr, cmd.data(), nullptr, nullptr, FALSE,
                       CREATE_NEW_PROCESS_GROUP | DETACHED_PROCESS,
                       nullptr, repo_root.wstring().c_str(), &si, &pi)) {
        CloseHandle(pi.hThread);
        CloseHandle(pi.hProcess);
    } else {
        addChatLine(L"System", L"Self-rebuild failed: could not launch rebuild script.", kErrorColor);
        return;
    }

    noteShutdownReason("self_rebuild");
    PostMessageW(hwnd_, WM_CLOSE, 0, 0);
}

void AppWindow::handleBuildFailedOnStartup() {
    if (build_failed_log_path_.empty() || !std::filesystem::exists(build_failed_log_path_)) {
        return;
    }

    std::ifstream log_file(build_failed_log_path_, std::ios::binary);
    std::string log_text((std::istreambuf_iterator<char>(log_file)),
                          std::istreambuf_iterator<char>());
    log_file.close();

    if (log_text.empty()) {
        addChatLine(L"System", L"Self-rebuild failed but the build log is empty.", kErrorColor);
        return;
    }

    // Truncate to a reasonable size for display and agent consumption.
    constexpr size_t kMaxLogSize = 8000;
    std::string truncated = log_text.size() > kMaxLogSize
        ? "... (truncated)\n" + log_text.substr(log_text.size() - kMaxLogSize)
        : log_text;

    addChatLine(L"System",
        L"SELF-REBUILD FAILED. The app was relaunched from the previous build. "
        L"Build log follows — please investigate and fix the compilation errors.",
        kErrorColor);
    addChatLine(L"System", toWide(truncated), kErrorColor);

    // Route the build failure to the current executor agent for investigation.
    std::string prompt =
        "URGENT: The Wizard Team App attempted a self-rebuild but the build failed. "
        "You are running inside the previous (working) build. "
        "Please investigate the build errors below, fix the source code, and then "
        "trigger another self-rebuild by typing '/rebuild' in chat when ready.\n\n"
        "Build log:\n```\n" + truncated + "\n```\n\n"
        "The build command was: cmake --build build --target wizard_team_app\n"
        "Fix the errors and reply with what you changed.";

    // Route to whichever leader is available.
    std::string agent_id = simple_execution_agent_.empty() ? "erasmus" : simple_execution_agent_;
    routePromptToAgent(agent_id, prompt, L"System", true, "build-failure-investigation");
}

void AppWindow::launchSimpleExecution() {
    workers_launched_ = true;
    plan_recovery_attempts_ = 0;
    setPhase(Phase::Execution, "simple_execution_started");
    oversight_round_ = 0;

    static thread_local std::mt19937 rng(std::random_device{}());
    std::uniform_int_distribution<int> toss(0, 1);
    bool erasmus_executes = toss(rng) == 0;
    simple_execution_agent_ = erasmus_executes ? "erasmus" : "fenrus";
    simple_supervisor_agent_ = erasmus_executes ? "fenrus" : "erasmus";
    synthesis_agent_id_ = simple_execution_agent_;
    validation_agent_id_ = simple_supervisor_agent_;
    worker_finished_[simple_execution_agent_] = false;
    worker_finished_[simple_supervisor_agent_] = false;

    updateAgentStatus("erasmus", leaderBaselineStatus("erasmus"));
    updateAgentStatus("fenrus", leaderBaselineStatus("fenrus"));

    std::wstring executor_label = simple_execution_agent_ == "erasmus" ? L"Erasmus" : L"Fenrus";
    std::wstring supervisor_label = simple_supervisor_agent_ == "erasmus" ? L"Erasmus" : L"Fenrus";
    addChatLine(L"System",
        L"Simple mode coin flip: " + executor_label + L" executes the task while " + supervisor_label + L" supervises.",
        kDimText);
    setStatusText(0, L"Execution phase");

    std::string execution_prompt =
        "You are " + promptIdentityForAgent(simple_execution_agent_) + " inside Wizard Team App simple mode. "
        "Execute the task directly using the agreed plan. "
        "Work end-to-end, make the necessary changes, and report only concrete completed results and direct verification. "
        "Do not invent extra delegation. Expect supervision notes from " + simple_supervisor_agent_ + " if adjustments are needed.\n\n"
        "Original task:\n" + current_task_utf8_ + "\n\n"
        "Agreed plan:\n" + erasmus_plan_ +
        buildOptionalEranaAdvisory({ "task", "plan" });
    routePromptToAgent(simple_execution_agent_, execution_prompt, L"System", false,
        "simple-execution-" + simple_execution_agent_);
}

void AppWindow::onSimpleExecutionDone(const std::string& executor_id, const std::string& result) {
    synthesis_result_ = result;
    synthesis_agent_id_ = executor_id;
    worker_finished_[executor_id] = false;
    updateAgentStatus(executor_id, "awaiting_review");

    setPhase(Phase::Validation, "simple_execution_done");
    oversight_round_ = 0;
    validation_agent_id_ = simple_supervisor_agent_;
    updateAgentStatus("erasmus", leaderBaselineStatus("erasmus"));
    updateAgentStatus("fenrus", leaderBaselineStatus("fenrus"));
    addChatLine(L"System",
        displayNameForAgentId(simple_supervisor_agent_) + L" is validating the executor's result in simple mode.",
        kDimText);
    setStatusText(0, L"Validation phase");

    std::string prompt =
        "You are " + promptIdentityForAgent(simple_supervisor_agent_) + " in Wizard Team App simple mode. "
        "Validate the executor's result against the original task and the agreed plan.\n\n"
        "Original task:\n" + current_task_utf8_ + "\n\n"
        "Agreed plan:\n" + erasmus_plan_ + "\n\n"
        "Executor result from " + executor_id + ":\n" + result +
        "\n\nWhen the task involves files or code in the target project, independently inspect the relevant artifacts before deciding. "
        "Say what you directly checked. Rate the result, note real risks, and end with VERDICT: PASS, PASS WITH NOTES, or FAIL." +
        buildOptionalEranaAdvisory({ "task", "plan" });
    routePromptToAgent(simple_supervisor_agent_, prompt, L"System", false,
        simple_supervisor_agent_ + "-validation");
}

void AppWindow::renderChatLine(const ChatLine& line) {
    if (!chat_display_) {
        return;
    }
    if (SendMessageW(chat_display_, WM_GETTEXTLENGTH, 0, 0) > 0) {
        richAppend(chat_display_, L"\r\n", kDimText, false);
    }

    std::wstring sender = toUpperCopy(line.sender);
    richAppend(chat_display_, L"[" + sender + L"]\r\n", line.color, true);
    appendStructuredRichText(chat_display_, line.text, line.color, false, true);
}

void AppWindow::reloadChatDisplay() {
    if (!chat_display_) {
        return;
    }
    clearRich(chat_display_);
    {
        std::lock_guard lock(chat_mutex_);
        for (const auto& line : chat_lines_) {
            renderChatLine(line);
        }
    }
    finishRich(chat_display_);
    SendMessageW(chat_display_, WM_VSCROLL, SB_BOTTOM, 0);
}

std::filesystem::path AppWindow::teamPlanPath() const {
    if (target_project_path_.empty()) {
        return {};
    }
    std::error_code ec;
    std::filesystem::path project_root = std::filesystem::u8path(target_project_path_);
    if (std::filesystem::is_regular_file(project_root, ec)) {
        project_root = project_root.parent_path();
    }
    project_root = std::filesystem::absolute(project_root, ec).lexically_normal();
    if (project_root.empty()) {
        return {};
    }
    return project_root / "TEAM_PLAN.md";
}

std::string AppWindow::buildTeamPlanMarkdown() const {
    std::vector<ChatLine> plan_lines;
    {
        std::lock_guard lock(chat_mutex_);
        size_t begin = std::min(current_session_chat_start_index_, chat_lines_.size());
        for (size_t index = begin; index < chat_lines_.size(); ++index) {
            const auto& line = chat_lines_[index];
            if (line.plan_related) {
                plan_lines.push_back(line);
            }
        }
    }

    std::ostringstream out;
    out << "# TEAM_PLAN\n\n";
    out << "Generated by Wizard Team App. This file captures the planning conversation and the latest planning state for the active run.\n\n";
    out << "- Session: " << (session_title_.empty() ? "(untitled session)" : session_title_) << "\n";
    out << "- Phase: " << currentPhaseLabel() << "\n";
    out << "- Mode: " << (run_mode_ == TeamRunMode::Simple ? "simple" : "full") << "\n";
    out << "- Updated: " << timestampForFilename() << "\n";
    out << "- Project: " << teamPlanPath().parent_path().generic_string() << "\n\n";

    out << "## Task\n\n";
    if (trimCopy(current_task_utf8_).empty()) {
        out << "_No task is recorded for this session yet._\n\n";
    } else {
        out << markdownFence(current_task_utf8_) << "\n";
    }

    out << "## Deferred Follow-ups\n\n";
    if (deferred_follow_up_notes_.empty()) {
        out << "_No deferred follow-ups are currently queued._\n\n";
    } else {
        for (const auto& note : deferred_follow_up_notes_) {
            out << "- " << note << "\n";
        }
        out << "\n";
    }

    out << "## Current Planning Snapshot\n\n";
    bool wrote_snapshot = false;
    if (!trimCopy(erasmus_plan_).empty()) {
        out << "### Erasmus Latest Plan\n\n";
        out << markdownFence(erasmus_plan_) << "\n";
        wrote_snapshot = true;
    }

    for (const auto& worker_id : { std::string("worker-1"), std::string("worker-2"), std::string("worker-3") }) {
        auto it = worker_subplan_states_.find(worker_id);
        if (it == worker_subplan_states_.end()) {
            continue;
        }

        if (!trimCopy(it->second.assignment).empty()) {
            out << "### " << worker_id << " Current Assignment\n\n";
            out << markdownFence(it->second.assignment) << "\n";
            wrote_snapshot = true;
        }
        if (!trimCopy(it->second.plan).empty()) {
            out << "### " << worker_id << " Current Sub-plan\n\n";
            out << markdownFence(it->second.plan) << "\n";
            wrote_snapshot = true;
        }
        if (!trimCopy(it->second.erasmus_review).empty()) {
            out << "### " << worker_id << " Latest Erasmus Review\n\n";
            out << markdownFence(it->second.erasmus_review) << "\n";
            wrote_snapshot = true;
        }
        if (!trimCopy(it->second.fenrus_review).empty()) {
            out << "### " << worker_id << " Latest Fenrus Review\n\n";
            out << markdownFence(it->second.fenrus_review) << "\n";
            wrote_snapshot = true;
        }
    }

    if (!wrote_snapshot) {
        out << "_No planning state has been captured yet._\n\n";
    }

    out << "## Planning Transcript\n\n";
    if (plan_lines.empty()) {
        out << "_No planning transcript has been captured yet._\n";
        return out.str();
    }

    size_t entry_index = 0;
    for (const auto& line : plan_lines) {
        ++entry_index;
        std::string sender = wideToUtf8Local(line.sender);
        if (trimCopy(sender).empty()) {
            sender = "Unknown";
        }
        out << "### " << entry_index << ". " << sender << "\n\n";
        out << markdownFence(wideToUtf8Local(line.text)) << "\n";
    }
    return out.str();
}

void AppWindow::refreshTeamPlanFile() {
    // Throttle: skip if less than 5 seconds since last write.
    // Prevents disk thrashing when addChatLine fires rapidly.
    auto now = GetTickCount64();
    if (now - last_team_plan_refresh_tick_ < 5000) {
        return;
    }
    last_team_plan_refresh_tick_ = now;

    std::filesystem::path path = teamPlanPath();
    if (path.empty()) {
        return;
    }

    std::error_code ec;
    std::filesystem::create_directories(path.parent_path(), ec);
    if (ec) {
        return;
    }

    std::string markdown = buildTeamPlanMarkdown();
    if (markdown.empty()) {
        return;
    }

    std::filesystem::path tmp = path;
    tmp += ".tmp";
    {
        std::ofstream out(tmp, std::ios::binary | std::ios::trunc);
        if (!out) {
            return;
        }
        out << markdown;
        if (!out) {
            return;
        }
    }

    std::filesystem::rename(tmp, path, ec);
    if (ec) {
        std::filesystem::remove(path, ec);
        ec.clear();
        std::filesystem::rename(tmp, path, ec);
    }
}

void AppWindow::renderSummaryView() {
    if (!summary_text_) {
        return;
    }

    clearRich(summary_text_);
    richAppend(summary_text_, L"SUMMARY\r\n", kAccent, true);
    if (run_mode_ == TeamRunMode::Simple) {
        richAppend(summary_text_, L"Outcome, executor result, validation, and run metrics.\r\n\r\n", kDimText, false);
    } else {
        richAppend(summary_text_, L"Outcome, worker results, validation, and run metrics.\r\n\r\n", kDimText, false);
    }

    richAppend(summary_text_, L"## Task\r\n", kAccent, true);
    appendStructuredRichText(summary_text_, toWide(current_task_utf8_) + L"\r\n", kTextColor, false, true);
    if (!target_project_path_.empty()) {
        richAppend(summary_text_, L"\r\n## Target Project\r\n", kAccent, true);
        appendStructuredRichText(summary_text_, toWide(target_project_path_) + L"\r\n", kDimText, false, true);
        std::filesystem::path planning_path = teamPlanPath();
        appendStructuredRichText(summary_text_, L"Planning transcript: " + planning_path.wstring() + L"\r\n", kDimText, false, true);
        std::filesystem::path plan_path = std::filesystem::u8path(target_project_path_) / "FINAL_TEAM_PLAN.md";
        appendStructuredRichText(summary_text_, L"Plan path: " + plan_path.wstring() + L"\r\n", kDimText, false, true);
    }
    if (!project_summary_.empty()) {
        richAppend(summary_text_, L"\r\n## Project Snapshot\r\n", RGB(255, 110, 220), true);
        appendStructuredRichText(summary_text_, toWide(project_summary_) + L"\r\n", kTextColor, false, true);
    }

    richAppend(summary_text_, L"\r\n## Providers\r\n", kAccent, true);
    std::vector<const TreeAgent*> flat_agents;
    flattenTreeAgents(tree_agents_, flat_agents);
    for (const TreeAgent* agent : flat_agents) {
        if (!agent) {
            continue;
        }
        std::wstring line = toWide(agent->id) + L": " + toWide(launchPresetName(profileForAgent(agent->id).preset));
        if (!agent->status.empty()) {
            line += L"  [" + toWide(agent->status) + L"]";
        }
        richAppend(summary_text_, line + L"\r\n", kTextColor, false);
    }

    if (run_mode_ == TeamRunMode::Simple) {
        std::string executor_id = synthesisAgentId();
        richAppend(summary_text_, L"\r\n## Executor Result\r\n", kAccent, true);
        richAppend(summary_text_, L"### " + toWide(executor_id) + L"\r\n", RGB(255, 110, 220), true);
        std::wstring executor_text = toWide(last_completed_response_[executor_id]);
        if (trimCopy(executor_text).empty()) {
            executor_text = L"No executor completion summary was captured.";
        }
        appendStructuredRichText(summary_text_, executor_text + L"\r\n\r\n", kTextColor, false, true);
    } else {
        richAppend(summary_text_, L"\r\n## Worker Results\r\n", kAccent, true);
        for (const auto& worker : { std::string("worker-1"), std::string("worker-2"), std::string("worker-3") }) {
            richAppend(summary_text_, L"### " + toWide(worker) + L"\r\n", RGB(255, 110, 220), true);
            std::wstring worker_text = toWide(last_completed_response_[worker]);
            if (trimCopy(worker_text).empty()) {
                worker_text = L"No worker completion summary was captured for this lane.";
            }
            appendStructuredRichText(summary_text_, worker_text + L"\r\n", kTextColor, false, true);
            richAppend(summary_text_, L"\r\n", kTextColor, false);
        }
    }

    richAppend(summary_text_, L"## " + toWide(synthesisAgentId()) +
        (run_mode_ == TeamRunMode::Simple ? L" Execution Summary\r\n" : L" Synthesis\r\n"), kAccent, true);
    std::wstring synthesis_text = toWide(synthesis_result_);
    if (trimCopy(synthesis_text).empty()) {
        synthesis_text = L"No synthesis summary was captured. The app reconstructed this summary from the available agent outputs.";
    }
    appendStructuredRichText(summary_text_, synthesis_text + L"\r\n",
        synthesisAgentId() == "fenrus" ? kFenrusColor : kErasmusColor, false, true);

    richAppend(summary_text_, L"\r\n## " + toWide(validationAgentId()) + L" Validation\r\n", kAccent, true);
    std::wstring validation_text = toWide(validation_result_);
    if (trimCopy(validation_text).empty()) {
        validation_text = L"No validation summary was captured. The app reconstructed this summary from the available agent outputs.";
    }
    appendStructuredRichText(summary_text_, validation_text + L"\r\n",
        validationAgentId() == "erasmus" ? kErasmusColor : kFenrusColor, false, true);

    richAppend(summary_text_, L"\r\n## Metrics\r\n", kAccent, true);
    std::wostringstream metrics;
    metrics << L"- agent launches: " << token_metrics_.total_agent_calls << L"\r\n"
            << L"- interactive sessions: " << token_metrics_.interactive_sessions << L"\r\n"
            << L"- local preprocessing: " << token_metrics_.local_llm_calls << L"\r\n"
            << L"- fallbacks: " << token_metrics_.fallback_count << L"\r\n";
    if (token_metrics_.subworker_light_model_launches + token_metrics_.subworker_strong_model_launches > 0) {
        metrics << L"- subworker light model: " << token_metrics_.subworker_light_model_launches << L"\r\n"
                << L"- subworker strong model: " << token_metrics_.subworker_strong_model_launches << L"\r\n";
        if (token_metrics_.subworker_escalations > 0) {
            metrics << L"- model escalations: " << token_metrics_.subworker_escalations << L"\r\n";
        }
    }
    appendStructuredRichText(summary_text_, metrics.str(), kTextColor, false, true);

    finishRich(summary_text_);
    SendMessageW(summary_text_, WM_VSCROLL, SB_TOP, 0);
}

bool AppWindow::areAllTreeAgentsSettled() const {
    std::vector<const TreeAgent*> flat;
    flattenTreeAgents(tree_agents_, flat);
    if (flat.empty()) {
        return false;
    }
    for (const TreeAgent* agent : flat) {
        if (!agent) {
            continue;
        }
        if (isEranaId(agent->id)) {
            continue;
        }
        if (agent->status != "done" && agent->status != "complete") {
            return false;
        }
    }
    return true;
}

bool AppWindow::summaryNeedsRefresh() const {
    if (!summary_text_) {
        return false;
    }
    std::wstring text = trimCopy(controlText(summary_text_));
    if (text.empty()) {
        return true;
    }
    std::wstring upper = toUpperCopy(text);
    return upper == L"SUMMARY" ||
        upper.find(L"WAITING FOR THE CURRENT TEAM RUN TO FINISH") != std::wstring::npos;
}

void AppWindow::ensureSummaryVisibleContent() {
    if (!summary_text_) {
        return;
    }

    bool settled = areAllTreeAgentsSettled();
    // Also treat the run as settled when all processes are idle and there is
    // no pending work — this recovers from stuck Synthesis/Validation phases
    // where leader statuses never transitioned to "done" (e.g. a validation
    // verdict false positive caused an infinite loop that exhausted agents).
    if (!settled && phase_ != Phase::Complete && phase_ != Phase::Idle) {
        bool all_idle = pending_agent_resumes_.empty();
        for (auto* proc : agents_.getAll()) {
            if (proc && (proc->awaitingResponse() || proc->hProcess)) {
                all_idle = false;
                break;
            }
        }
        if (all_idle && !last_completed_response_.empty()) {
            settled = true;
        }
    }
    if (phase_ != Phase::Complete && !settled) {
        return;
    }
    if (!summaryNeedsRefresh() && phase_ == Phase::Complete &&
        (!trimCopy(toWide(synthesis_result_)).empty() || !trimCopy(toWide(validation_result_)).empty())) {
        return;
    }

    if (synthesis_result_.empty()) {
        if (auto it = last_completed_response_.find(synthesisAgentId()); it != last_completed_response_.end()) {
            synthesis_result_ = it->second;
        }
    }
    if (validation_result_.empty()) {
        if (auto it = last_completed_response_.find(validationAgentId()); it != last_completed_response_.end()) {
            validation_result_ = it->second;
        }
    }

    if (phase_ != Phase::Complete && settled) {
        setPhase(Phase::Complete, "summary_recovered");
        setStatusText(0, L"Complete");
        updateAgentStatus("erasmus", leaderBaselineStatus("erasmus"));
        updateAgentStatus("fenrus", leaderBaselineStatus("fenrus"));
        addChatLine(L"System",
            L"Recovered the final summary from the completed agent outputs after the run settled.",
            kDimText);
    }

    renderSummaryView();
}

std::wstring AppWindow::buildReadableTerminalTranscript(const std::string& agent_id, bool show_low_signal) const {
    std::string transcript = buildAgentTranscript(agent_id);
    std::wstring readable = toWide(transcript);
    if (readable.empty()) {
        return L"NO SIGNAL\nSelect an agent terminal to watch the live session or wait for output.";
    }

    std::wistringstream in(readable);
    std::vector<std::wstring> lines;
    std::wstring line;
    while (std::getline(in, line)) {
        lines.push_back(std::move(line));
    }

    constexpr size_t kMaxLines = 2000;
    size_t start_idx = 0;
    if (lines.size() > kMaxLines) {
        start_idx = lines.size() - kMaxLines;
    }

    int hidden_lines = 0;
    std::wostringstream out;
    if (start_idx > 0) {
        out << L"... [earlier session output truncated (" << start_idx << L" lines)] ...\n";
    }

    auto flush_hidden = [&]() {
        if (hidden_lines <= 0) {
            return;
        }
        out << L"... " << hidden_lines << L" low-signal session line";
        if (hidden_lines != 1) {
            out << L"s";
        }
        out << L" hidden. Enable Show Trace to reveal them.\n";
        hidden_lines = 0;
    };

    for (size_t i = start_idx; i < lines.size(); ++i) {
        std::wstring& current = lines[i];
        current = normalizeRichLine(trimCopy(current));
        if (!show_low_signal && isLowSignalReadableLine(current)) {
            ++hidden_lines;
            continue;
        }
        auto replace_all = [](std::wstring& target, const std::wstring& from, const std::wstring& to) {
            if (from.empty()) {
                return;
            }
            size_t pos = 0;
            while ((pos = target.find(from, pos)) != std::wstring::npos) {
                target.replace(pos, from.size(), to);
                pos += to.size();
            }
        };
        replace_all(current, L"erasmus", L"Erasmus");
        replace_all(current, L"fenrus", L"Fenrus");
        replace_all(current, L"erana", L"Erana");
        flush_hidden();
        out << current << L"\n";
    }
    flush_hidden();
    return out.str();
}

std::wstring AppWindow::buildTerminalMetaText(const std::string& agent_id) const {
    if (agent_id.empty()) {
        return L"No agent selected.";
    }
    std::wstring label = displayNameForAgentId(agent_id);
    std::wstring provider = L"none";
    std::wstring status = L"idle";
    std::wstring backend = L"n/a";
    LaunchProfile active_profile = profileForAgent(agent_id);
    if (const TreeAgent* agent = findTreeAgent(tree_agents_, agent_id)) {
        label = agent->label;
        if (!agent->status.empty()) {
            status = toWide(agent->status);
        }
    }
    if (auto* proc = latestProcessForAgent(agent_id)) {
        backend = proc->usesStreamJsonTransport() ? L"stream-json" :
            (proc->usesCodexExecTransport() ? L"CLI exec" :
            (proc->isInteractive() ? L"PTY" : L"legacy pipe"));
        active_profile = proc->launch_profile;
        if (proc->status == AgentStatus::Error) {
            status = L"error";
        }
    } else {
        backend = (isExecPreset(active_profile.preset) &&
            active_profile.interactive_backend == SessionBackend::ConPty)
            ? L"CLI exec"
            : L"legacy pipe";
    }
    provider = toWide(providerNameForAgent(agent_id, active_profile));

    std::wstring meta = label + L"  |  provider: " + provider +
        L"  |  backend: " + backend + L"  |  status: " + status +
        L"  |  source: " + std::wstring(active_profile.use_default ? L"default" : L"override") +
        L"  |  danger: " + std::wstring(active_profile.dangerous_mode ? L"on" : L"off");
    std::string status_reason = buildAgentStatusReason(agent_id);
    if (!trimCopy(status_reason).empty() && status_reason != "none") {
        meta += L"  |  reason: " + utf8ToWideLocal(ellipsizeUtf8(status_reason, 120));
    }
    std::string command_preview = resolvedLaunchCommandPreview(active_profile);
    if (!command_preview.empty()) {
        meta += L"  |  command: " + utf8ToWideLocal(ellipsizeUtf8(command_preview, 84));
    }
    return meta;
}

void AppWindow::renderSelectedTerminalReadable() {
    if (!terminal_rich_) {
        return;
    }

    // Skip the full rebuild if the output buffer hasn't changed since last render.
    // buildAgentTranscript copies and locks all process buffers, and the rich-text
    // insertion does ~3 SendMessage calls per line — very expensive for 2000 lines.
    if (!selected_terminal_agent_id_.empty()) {
        size_t current_size = 0;
        for (auto* proc : agents_.getAll()) {
            if (proc && resolveAgentIdForProcess(proc->id) == selected_terminal_agent_id_) {
                std::lock_guard lock(proc->outputMutex);
                current_size += proc->outputBuffer.size();
            }
        }
        if (current_size == terminal_last_rendered_size_ && current_size > 0) {
            return;
        }
        terminal_last_rendered_size_ = current_size;
    }

    clearRich(terminal_rich_);
    richAppend(terminal_rich_, L"READABLE TERMINAL VIEW\r\n", kAccent, true);
    if (selected_terminal_agent_id_.empty()) {
        terminal_last_rendered_size_ = 0;
        richAppend(terminal_rich_, L"Select an agent to see the readable terminal timeline.\r\n", kDimText, false);
        finishRich(terminal_rich_);
        return;
    }

    appendStructuredRichText(
        terminal_rich_,
        buildTerminalMetaText(selected_terminal_agent_id_) + L"\r\n\r\n",
        kDimText,
        false,
        true);
    appendStructuredRichText(
        terminal_rich_,
        buildReadableTerminalTranscript(selected_terminal_agent_id_, terminal_show_low_signal_),
        kTextColor,
        true,
        terminal_show_low_signal_);
    finishRich(terminal_rich_);
    SendMessageW(terminal_rich_, WM_VSCROLL, SB_BOTTOM, 0);
}

void AppWindow::addChatLine(const std::wstring& sender, const std::wstring& text, COLORREF color, bool plan_related) {
    {
        std::lock_guard lock(chat_mutex_);
        chat_lines_.push_back({ sender, text, color, plan_related });
        renderChatLine(chat_lines_.back());
    }
    SendMessageW(chat_display_, WM_VSCROLL, SB_BOTTOM, 0);
    refreshTeamPlanFile();
}

void AppWindow::onGoClicked(const std::wstring& taskOverride) {
    if (project_scan_thread_.joinable()) {
        project_scan_thread_.join();
    }

    std::wstring task = taskOverride.empty() ? controlText(prompt_edit_) : taskOverride;
    if (task.empty()) {
        return;
    }
    SetWindowTextW(prompt_edit_, L"");

    if (taskOverride.empty()) {
        std::lock_guard lock(chat_mutex_);
        current_session_chat_start_index_ = chat_lines_.size();
    }

    current_task_utf8_ = toUtf8(task);
    sidebar_art_frame_ = 0;
    target_project_path_ = detectProjectPath(current_task_utf8_);
    session_title_ = deriveSessionTitle(current_task_utf8_, target_project_path_);
    refreshSessionTitleUi();
    project_scan_retry_count_ = 0;
    retry_project_scan_after_trust_approval_ = false;
    erasmus_plan_.clear();
    erasmus_history_.clear();
    fenrus_history_.clear();
    project_scan_status_ = target_project_path_.empty() ? "idle" : "running";
    project_scan_error_.clear();
    project_summary_.clear();
    synthesis_result_.clear();
    validation_result_.clear();
    worker_finished_.clear();
    worker_subplan_states_.clear();
    completion_review_states_.clear();
    last_completed_response_.clear();
    selected_agent_id_.clear();
    selected_terminal_agent_id_.clear();
    terminal_tab_order_.clear();
    last_restore_state_persist_tick_ = 0;
    clearRich(summary_text_);
    richAppend(summary_text_, L"SUMMARY\r\n", kAccent, true);
    richAppend(summary_text_, L"Waiting for the current team run to finish.\r\n", kDimText, false);
    finishRich(summary_text_);
    renderSelectedTerminalReadable();
    legacy_prompt_tags_.clear();
    legacy_prompt_agents_.clear();
    legacy_prompt_bodies_.clear();
    pending_agent_resumes_.clear();
    agent_last_stall_recovery_tick_.clear();
    agent_stall_output_size_.clear();
    agent_stall_recovery_count_.clear();
    agent_stall_recovery_scope_.clear();
    agent_stall_progress_marker_.clear();
    supervisor_dirty_since_tick_.clear();
    erana_advice_by_scope_.clear();
    subworker_escalation_count_.clear();
    subworker_assigned_complexity_.clear();
    deferred_follow_up_notes_.clear();
    last_erana_periodic_comment_tick_ = 0;
    initial_erana_warmup_deadline_tick_ = 0;
    initial_erasmus_plan_pending_ = false;
    pending_initial_erasmus_plan_prompt_.clear();
    workers_done_ = 0;
    workers_errored_ = 0;
    workers_launched_ = false;
    oversight_round_ = 0;
    review_round_ = 0;
    plan_recovery_attempts_ = 0;
    simple_execution_agent_.clear();
    simple_supervisor_agent_.clear();
    synthesis_agent_id_ = "erasmus";
    validation_agent_id_ = "fenrus";
    setPhase(Phase::Planning, "task_started");
    plan_review_pending_ = false;
    leader_transcript_size_at_note_.clear();
    leader_last_peer_note_.clear();

    run_mode_ = teamRunModeFromComboIndex(ComboBox_GetCurSel(team_mode_combo_));
    default_profile_ = buildProfileFromToolbar(false);

    tree_agents_.clear();
    TreeAgent erasmus{ "erasmus", L"Erasmus", "leader", "planning", {} };
    if (run_mode_ == TeamRunMode::Full) {
        erasmus.children.push_back({ "worker-1", L"Worker 1", "worker", "waiting", {} });
        erasmus.children.push_back({ "worker-2", L"Worker 2", "worker", "waiting", {} });
        erasmus.children.push_back({ "worker-3", L"Worker 3", "worker", "waiting", {} });
    }
    tree_agents_.push_back(std::move(erasmus));
    tree_agents_.push_back({ "fenrus", L"Fenrus", "leader", "waiting", {} });
    if (erana_enabled_) {
        tree_agents_.push_back({ kEranaId, L"Erana", "overseer", "waiting", {} });
    }

    selected_agent_id_ = "erasmus";
    selected_terminal_agent_id_ = "erasmus";
    refreshTree();
    syncTerminalTabs();
    updateTerminalSelection();

    addChatLine(L"System", L"Creating team for: " + task, kDimText, true);
    if (erana_enabled_) {
        addChatLine(L"System", L"Erana will add optional Gemini commentary on planning and review stages when available.", kDimText, true);
    }
    if (!target_project_path_.empty()) {
        addChatLine(L"System", L"Target project: " + toWide(target_project_path_), kDimText, true);
        startProjectScan();
    }
    appendRunLogEvent("task_started",
        "project=" + (target_project_path_.empty() ? std::string("<none>") : target_project_path_) +
        " | prompt_chars=" + std::to_string(current_task_utf8_.size()));

    std::string project_note;
    if (!target_project_path_.empty()) {
        project_note =
            "\n\nProject path: " + target_project_path_ +
            "\nWork inside this directory. Use relative file paths from there.";
    }

    std::string erasmus_prompt;
    if (run_mode_ == TeamRunMode::Simple) {
        erasmus_prompt =
            "You are Wizard Erasmus, working with Fenrus in Team App simple mode. "
            "Create a concrete plan for the task without splitting it into worker or subworker assignments. "
            "Do not divide the plan for future delegation. Keep it directly actionable for one executor to carry out. "
            "Timebox reconnaissance aggressively: inspect only the minimum needed to produce a safe, workable plan in this response. "
            "Do not ask for permission; proceed directly. "
            "This is the planning stage only: do not execute the task yet and do not claim the work is already complete.\n\n"
            "Task:\n" + current_task_utf8_ + project_note;
    } else {
        erasmus_prompt =
            "You are Wizard Erasmus, leading a small software team in Team App. "
            "Create a concrete plan and break it into exactly three non-overlapping worker assignments. "
            "Use headings for Worker 1, Worker 2, and Worker 3. "
            "Timebox reconnaissance aggressively: inspect only the minimum needed to split the work safely, then produce the first workable plan in this response. "
            "Do not keep exploring once you can name the three workstreams; push deeper investigation into the workers. "
            "Do not ask for permission; proceed directly. "
            "This is the planning stage only: do not execute the task yet and do not claim the work is already complete.\n\n"
            "Task:\n" + current_task_utf8_ + project_note;
    }

    addChatLine(L"System", L"Erasmus is creating the initial plan.", kDimText, true);
    setStatusText(0, L"Planning phase");
    requestEranaWarmup();
    pending_initial_erasmus_plan_prompt_ = std::move(erasmus_prompt);
    initial_erasmus_plan_pending_ = true;
    initial_erana_warmup_deadline_tick_ =
        static_cast<unsigned long long>(GetTickCount64()) +
        envUnsignedLongLongOrDefault("WIZARD_TEAM_APP_ERANA_WARMUP_WAIT_MS", 1000ULL);
    dispatchInitialErasmusPlanIfReady(false);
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
    if (const char* env = std::getenv("WIZARD_TEAM_APP_AUTOMATION_PREFIX")) {
        std::string value = trimCopy(std::string(env));
        if (!value.empty()) {
            automation_prefix_ = value;
        }
    }
    if (const char* env = std::getenv("WIZARD_TEAM_APP_KEEP_AUTOMATION_ARTIFACTS")) {
        keep_automation_artifacts_ = std::string_view(env) == "1";
    }
    session_id_ =
        automation_prefix_ + "_" + std::to_string(static_cast<unsigned int>(GetCurrentProcessId())) + "_" + timestampForFilename();
    pruneStaleArtifactDirectories();

    if (const char* env = std::getenv("WIZARD_TEAM_APP_TEMP_DIR")) {
        std::string value = trimCopy(std::string(env));
        if (!value.empty()) {
            artifact_dir_ = std::filesystem::u8path(value);
        }
    }
    if (artifact_dir_.empty()) {
        if (const char* env = std::getenv("WIZARD_TEAM_APP_ARTIFACT_DIR")) {
            std::string value = trimCopy(std::string(env));
            if (!value.empty()) {
                artifact_dir_ = std::filesystem::u8path(value);
            }
        }
    }
    if (const char* env = std::getenv("WIZARD_TEAM_APP_RUN_ARTIFACT_DIR")) {
        std::string value = trimCopy(std::string(env));
        if (!value.empty()) {
            run_artifact_dir_ = std::filesystem::u8path(value);
        }
    }
    if (artifact_dir_.empty()) {
        std::error_code ec;
        artifact_dir_ = std::filesystem::temp_directory_path(ec) /
            "wizard_team_app" /
            "transient" /
            std::filesystem::u8path(session_id_);
    }
    if (run_artifact_dir_.empty()) {
        run_artifact_dir_ = defaultRunArtifactRoot() / std::filesystem::u8path(session_id_);
    }
    std::error_code ec;
    std::filesystem::create_directories(artifact_dir_, ec);
    std::filesystem::create_directories(run_artifact_dir_, ec);
    std::string artifact_env = artifact_dir_.string();
    std::string run_artifact_env = run_artifact_dir_.string();
    _putenv_s("WIZARD_TEAM_APP_TEMP_DIR", artifact_env.c_str());
    _putenv_s("WIZARD_TEAM_APP_RUN_ARTIFACT_DIR", run_artifact_env.c_str());
    restore_state_path_ = run_artifact_dir_ / kRestoreStateFileName;
    automation_cmd_path_ = artifact_dir_ / (automation_prefix_ + "_cmd.json");
    automation_resp_path_ = artifact_dir_ / (automation_prefix_ + "_resp.jsonl");
    automation_events_path_ = artifact_dir_ / (automation_prefix_ + "_events.jsonl");
    initRunLog();

    { FILE* f = _wfopen(automation_events_path_.c_str(), L"w"); if (f) fclose(f); }
    { FILE* f = _wfopen(automation_resp_path_.c_str(), L"w"); if (f) fclose(f); }
    appendFile(automation_events_path_,
        json{
            {"ts", static_cast<unsigned long long>(GetTickCount64())},
            {"type", "session_start"},
            {"pid", static_cast<unsigned int>(GetCurrentProcessId())},
            {"automation_prefix", automation_prefix_},
            {"run_log_path", run_log_path_.u8string()}
        }.dump());
    appendRunLogEvent("session_start");
    writeBeaconFile();
    refreshRecentRestoreEntries();
}

void AppWindow::initRunLog() {
    std::string base = "team_app_run_" + timestampForFilename() +
        "_pid" + std::to_string(static_cast<unsigned int>(GetCurrentProcessId())) +
        "_" + sanitizeFilePart(automation_prefix_) + ".jsonl";
    run_log_path_ = run_artifact_dir_ / base;
    { FILE* f = _wfopen(run_log_path_.c_str(), L"w"); if (f) fclose(f); }
    appendRunLogEvent("run_start");
}

void AppWindow::appendRunLogEvent(const std::string& event, const std::string& detail) {
    if (run_log_path_.empty()) {
        return;
    }
    json payload{
        {"ts", static_cast<unsigned long long>(GetTickCount64())},
        {"event", event},
        {"pid", static_cast<unsigned int>(GetCurrentProcessId())},
        {"automation_prefix", automation_prefix_},
        {"phase", currentPhaseLabel()},
        {"shutdown_reason", shutdown_reason_},
        {"session_title", session_title_}
    };
    if (!detail.empty()) {
        payload["detail"] = detail;
    }
    appendFile(run_log_path_, payload.dump());
}

void AppWindow::cleanupAutomationArtifactsOnExit() {
    const bool keep_for_debug =
        keep_automation_artifacts_ ||
        had_agent_errors_ ||
        !pending_agent_resumes_.empty() ||
        (phase_ != Phase::Idle && phase_ != Phase::Complete) ||
        (shutdown_reason_ != "wm_close" && shutdown_reason_ != "destroy");
    if (keep_for_debug) {
        return;
    }

    std::error_code ec;
    if (!artifact_dir_.empty()) {
        std::filesystem::remove_all(artifact_dir_, ec);
    }
    if (!run_artifact_dir_.empty() && std::filesystem::is_directory(run_artifact_dir_, ec)) {
        std::error_code empty_ec;
        if (std::filesystem::is_empty(run_artifact_dir_, empty_ec)) {
            std::filesystem::remove(run_artifact_dir_, empty_ec);
        }
    }
}

void AppWindow::pruneStaleArtifactDirectories() {
    auto prune_children = [](const std::filesystem::path& root, bool remove_closed_sessions) {
        if (root.empty()) {
            return;
        }
        std::error_code ec;
        if (!std::filesystem::exists(root, ec) || !std::filesystem::is_directory(root, ec)) {
            return;
        }
        auto now = std::filesystem::file_time_type::clock::now();
        constexpr auto kMaxAge = std::chrono::hours(24);

        for (const auto& entry : std::filesystem::directory_iterator(root, ec)) {
            if (ec || !entry.is_directory(ec)) {
                continue;
            }
            std::error_code child_ec;
            // Always remove empty directories
            if (std::filesystem::is_empty(entry.path(), child_ec)) {
                std::filesystem::remove(entry.path(), child_ec);
                continue;
            }
            if (!remove_closed_sessions) continue;

            // Check if this directory has a session_end event and is old enough to prune
            auto last_write = entry.last_write_time(child_ec);
            if (child_ec) continue;
            auto age = now - last_write;
            if (age < kMaxAge) continue;

            // Check if the owning process is still alive by extracting PID from dir name
            // Format: _auto_<PID>_<timestamp>
            std::string dirname = entry.path().filename().string();
            DWORD dir_pid = 0;
            if (auto first_underscore = dirname.find('_', 1); first_underscore != std::string::npos) {
                if (auto second_underscore = dirname.find('_', first_underscore + 1); second_underscore != std::string::npos) {
                    std::string pid_str = dirname.substr(first_underscore + 1, second_underscore - first_underscore - 1);
                    try { dir_pid = static_cast<DWORD>(std::stoul(pid_str)); } catch (...) {}
                }
            }
            // If we can't parse the PID or the process is dead, check for session_end
            bool process_alive = false;
            if (dir_pid > 0) {
                HANDLE hProc = OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, FALSE, dir_pid);
                if (hProc) {
                    DWORD exit_code = 0;
                    process_alive = GetExitCodeProcess(hProc, &exit_code) && exit_code == STILL_ACTIVE;
                    CloseHandle(hProc);
                }
            }
            if (process_alive) continue;

            // Process is dead and dir is old — safe to remove
            std::filesystem::remove_all(entry.path(), child_ec);
        }
    };

    prune_children(defaultRunArtifactRoot(), false);
    std::error_code temp_ec;
    std::filesystem::path transient_root = std::filesystem::temp_directory_path(temp_ec) / "wizard_team_app" / "transient";
    prune_children(transient_root, true);
}

void AppWindow::setPhase(Phase phase, const std::string& reason) {
    if (phase_ == phase) {
        return;
    }
    phase_ = phase;
    appendRunLogEvent("phase_change", currentPhaseLabel() + (reason.empty() ? "" : " | " + reason));
    refreshTeamPlanFile();
}

void AppWindow::noteShutdownReason(const std::string& reason) {
    if (!reason.empty()) {
        shutdown_reason_ = reason;
    }
}

HWND AppWindow::automationControl(const std::string& name) const {
    std::string key = toLowerCopy(trimCopy(name));
    if (key == "prompt" || key == "prompt_edit") return prompt_edit_;
    if (key == "go" || key == "go_button") return go_button_;
    if (key == "restore" || key == "restore_button") return restore_button_;
    if (key == "team_mode" || key == "mode" || key == "mode_combo") return team_mode_combo_;
    if (key == "launcher" || key == "launcher_combo") return launcher_combo_;
    if (key == "fenrus_launcher" || key == "fenrus_combo" || key == "fenrus_launcher_combo") return fenrus_combo_;
    if (key == "danger" || key == "danger_check") return danger_check_;
    if (key == "command" || key == "command_edit") return command_edit_;
    if (key == "tree" || key == "tree_view") return tree_view_;
    if (key == "tab" || key == "tab_ctrl" || key == "main_tab") return tab_ctrl_;
    if (key == "agent_tab" || key == "agent_tab_ctrl" || key == "terminal_tab") return agent_tab_ctrl_;
    if (key == "chat_display") return chat_display_;
    if (key == "chat_input") return chat_input_;
    if (key == "chat_send") return chat_send_;
    if (key == "terminal_mode" || key == "terminal_mode_combo") return terminal_mode_combo_;
    if (key == "terminal_trace" || key == "terminal_trace_check") return terminal_trace_check_;
    if (key == "terminal_meta") return terminal_meta_label_;
    if (key == "terminal_rich" || key == "terminal_readable") return terminal_rich_;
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
    SendMessageW(hwnd, EM_SETSEL, static_cast<WPARAM>(text.size()), static_cast<LPARAM>(text.size()));
    SendMessageW(hwnd, EM_SCROLLCARET, 0, 0);
    WORD id = static_cast<WORD>(GetDlgCtrlID(hwnd));
    if (id == IDC_COMMAND_EDIT) {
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

bool AppWindow::automationSendKey(const std::string& control, const std::string& key,
                                  bool shift, bool ctrl, bool alt, std::string& error) {
    HWND hwnd = automationControl(control);
    if (!hwnd) {
        error = "unknown control";
        return false;
    }

    std::string raw = trimCopy(key);
    std::string normalized = toLowerCopy(raw);
    if (normalized.empty()) {
        error = "missing key";
        return false;
    }

    if ((normalized == "enter" || normalized == "return") && !ctrl && !alt) {
        if (shift) {
            if (hwnd == prompt_edit_ || hwnd == chat_input_ || hwnd == terminal_input_) {
                SendMessageW(hwnd, EM_REPLACESEL, TRUE, reinterpret_cast<LPARAM>(L"\r\n"));
                SendMessageW(hwnd, EM_SCROLLCARET, 0, 0);
                return true;
            }
            error = "shift+enter is only supported for multiline edit controls";
            return false;
        }

        if (hwnd == prompt_edit_) {
            onCommand(IDC_GO_BUTTON, BN_CLICKED);
            return true;
        }
        if (hwnd == chat_input_) {
            onCommand(IDC_CHAT_SEND, BN_CLICKED);
            return true;
        }
        if (hwnd == terminal_input_) {
            onCommand(IDC_TERMINAL_SEND, BN_CLICKED);
            return true;
        }
        SendMessageW(hwnd, WM_KEYDOWN, VK_RETURN, 0);
        return true;
    }

    if ((hwnd == prompt_edit_ || hwnd == chat_input_ || hwnd == terminal_input_) && !shift && !ctrl && !alt) {
        if (raw.size() == 1) {
            std::wstring text = toWide(raw);
            SendMessageW(hwnd, EM_REPLACESEL, TRUE, reinterpret_cast<LPARAM>(text.c_str()));
            SendMessageW(hwnd, EM_SCROLLCARET, 0, 0);
            return true;
        }
        if (normalized == "backspace") {
            SendMessageW(hwnd, WM_KEYDOWN, VK_BACK, 0);
            return true;
        }
    }

    if (hwnd == terminal_view_.hwnd()) {
        WPARAM vk = 0;
        if (normalized == "backspace") vk = VK_BACK;
        else if (normalized == "escape") vk = VK_ESCAPE;
        else if (normalized == "up") vk = VK_UP;
        else if (normalized == "down") vk = VK_DOWN;
        else if (normalized == "left") vk = VK_LEFT;
        else if (normalized == "right") vk = VK_RIGHT;

        if (vk != 0) {
            SendMessageW(hwnd, WM_KEYDOWN, vk, 0);
            return true;
        }
        if (!shift && !ctrl && !alt && normalized.size() == 1) {
            SendMessageW(hwnd, WM_CHAR, static_cast<WPARAM>(static_cast<unsigned char>(normalized[0])), 0);
            return true;
        }
    }

    error = "unsupported key";
    return false;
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
    else if (key == "agent_force_claude_code") id = IDM_AGENT_FORCE_CLAUDE_CODE;
    else if (key == "agent_force_codex") id = IDM_AGENT_FORCE_CODEX;
    else if (key == "agent_force_claude") id = IDM_AGENT_FORCE_CLAUDE;
    else if (key == "close_app") {
        PostMessageW(hwnd_, WM_CLOSE, 0, 0);
        return true;
    }
    else if (key == "self_rebuild" || key == "rebuild") {
        scheduleSelfRebuild();
        return true;
    }
    else if (key == "force_oversight" || key == "trigger_oversight") {
        maybeRunOversight(true);
        return true;
    }
    else if (key == "health_check" || key == "trigger_health_check") {
        monitorConnectivityAndResume();
        maybeRecoverStalledAgents();
        runStateConsistencyAudit(StateAuditTrigger::Periodic);
        return true;
    }
    else if (key == "flush_snapshot") {
        persistRestorableSessionState(false);
        return true;
    }
    else if (key == "restore_latest_session") {
        refreshRecentRestoreEntries();
        if (recent_restore_entries_.empty()) {
            error = "no recent sessions";
            return false;
        }
        return restoreSessionFromPath(recent_restore_entries_.front().state_path, false);
    }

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

std::string AppWindow::buildAgentTranscript(const std::string& agent_id) const {
    if (agent_id.empty()) {
        return {};
    }
    // Concatenate output from ALL processes for this agent (not just the latest).
    // Legacy pipe creates a separate process per prompt, and oversight prompts can
    // push the synthesis/work process out of the "latest" slot.  Showing the full
    // history is both more correct and more useful for the terminal viewer.
    std::string combined;
    for (auto* proc : const_cast<AgentManager&>(agents_).getAll()) {
        if (!proc || resolveAgentIdForProcess(proc->id) != agent_id) {
            continue;
        }
        std::lock_guard lock(proc->outputMutex);
        if (proc->outputBuffer.empty()) {
            continue;
        }
        if (!combined.empty()) {
            combined += "\n";
        }
        combined += proc->outputBuffer;
    }
    return combined;
}

void AppWindow::pollAutomation() {
    std::ifstream input(automation_cmd_path_, std::ios::binary);
    if (!input) {
        return;
    }

    std::string data((std::istreambuf_iterator<char>(input)), std::istreambuf_iterator<char>());
    input.close();
    if (data.empty()) {
        return;
    }

    json cmd;
    try {
        cmd = json::parse(data);
    } catch (...) {
        return;
    }

    long long seq = cmd.value("seq", -1LL);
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
        } else if (name == "inspect") {
            bool include_chat = cmd.value("include_chat", true);
            bool include_summary = cmd.value("include_summary", true);
            bool include_terminals = cmd.value("include_terminals", true);
            resp["status"] = "ok";
            resp["snapshot"] = json::parse(buildSnapshot());
            if (include_chat) {
                resp["chat"] = json::array();
                {
                    std::lock_guard lock(chat_mutex_);
                    for (const auto& line : chat_lines_) {
                        resp["chat"].push_back({
                            {"sender", toUtf8(line.sender)},
                            {"text", toUtf8(line.text)},
                            {"plan_related", line.plan_related},
                        });
                    }
                }
            }
            if (include_summary) {
                resp["summary_text"] = toUtf8(controlText(summary_text_));
            }
            if (include_terminals) {
                json terminals = json::object();
                std::function<void(const std::vector<TreeAgent>&)> append_terminals =
                    [&](const std::vector<TreeAgent>& agents) {
                        for (const auto& agent : agents) {
                            terminals[agent.id] = buildAgentTranscript(agent.id);
                            append_terminals(agent.children);
                        }
                    };
                append_terminals(tree_agents_);
                resp["terminals_by_agent"] = std::move(terminals);
            }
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
                    {"text", toUtf8(line.text)},
                    {"plan_related", line.plan_related},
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
        } else if (name == "ui_send_key") {
            std::string error;
            resp["status"] = automationSendKey(
                cmd.value("control", ""),
                cmd.value("key", ""),
                cmd.value("shift", false),
                cmd.value("ctrl", false),
                cmd.value("alt", false),
                error) ? "ok" : "error";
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
            if (automation_trust_decision_.value_or(false) && !pending_trust_project_.empty()) {
                ensureProjectTrust(pending_trust_project_);
            }
            resp["status"] = "ok";
            resp["trust_status"] = trust_status_;
            resp["pending_trust_project"] = pending_trust_project_;
        } else if (name == "request_project_trust") {
            resp["status"] = ensureProjectTrust(cmd.value("cwd", ".")) ? "ok" : "blocked";
            resp["trust_status"] = trust_status_;
            resp["pending_trust_project"] = pending_trust_project_;
        } else if (name == "restore_session") {
            std::filesystem::path path = std::filesystem::u8path(cmd.value("path", std::string{}));
            bool ok = restoreSessionFromPath(path, false);
            resp["status"] = ok ? "ok" : "error";
            if (!ok) {
                resp["msg"] = "restore failed";
            }
        } else if (name == "get_automation_paths") {
            resp["status"] = "ok";
            resp["cmd_path"] = automation_cmd_path_.u8string();
            resp["resp_path"] = automation_resp_path_.u8string();
            resp["events_path"] = automation_events_path_.u8string();
            resp["artifact_dir"] = artifact_dir_.u8string();
            resp["run_artifact_dir"] = run_artifact_dir_.u8string();
            std::error_code bec;
            resp["beacon_path"] = (std::filesystem::temp_directory_path(bec) / "wizard_team_app" / "active_instances.json").u8string();
        } else {
            resp["status"] = "error";
            resp["msg"] = "unknown cmd";
        }
    } catch (const std::exception& ex) {
        resp["status"] = "error";
        resp["msg"] = ex.what();
    }

    appendFile(automation_resp_path_, resp.dump());
}

std::string AppWindow::buildSnapshot() {
    json snap;
    snap["status"] = "ok";
    snap["hwnd"] = static_cast<unsigned long long>(reinterpret_cast<uintptr_t>(hwnd_));
    snap["tab"] = current_tab_;
    snap["phase"] = currentPhaseLabel();
    snap["team_mode"] = run_mode_ == TeamRunMode::Simple ? "simple" : "full";
    snap["agents"] = countTreeAgents(tree_agents_);
    snap["chat_lines"] = chat_lines_.size();
    snap["prompt"] = toUtf8(controlText(prompt_edit_));
    snap["task"] = current_task_utf8_;
    snap["project_scan_status"] = project_scan_status_;
    snap["project_scan_error"] = project_scan_error_;
    snap["project_summary"] = project_summary_;
    snap["session_title"] = session_title_;
    snap["window_title"] = toUtf8(controlText(hwnd_));
    snap["team_plan_path"] = teamPlanPath().u8string();
    snap["selected_agent"] = selected_agent_id_;
    snap["selected_terminal_id"] = selected_terminal_agent_id_;
    snap["terminal_tab_count"] = terminal_tab_order_.size();
    snap["terminal_mode"] = "readable";
    snap["terminal_show_low_signal"] = terminal_show_low_signal_;
    snap["mcp_status"] = mcp_status_;
    snap["mcp_detail"] = mcp_detail_;
    snap["trust_status"] = trust_status_;
    snap["pending_trust_project"] = pending_trust_project_;
    snap["headless_prompts"] = headless_prompts_;
    snap["background_launch_mode"] = background_launch_mode_;
    snap["network_available"] = network_available_;
    snap["pending_resumes"] = pending_agent_resumes_.size();
    snap["simple_execution_agent"] = simple_execution_agent_;
    snap["simple_supervisor_agent"] = simple_supervisor_agent_;
    json pending_resume_agents = json::array();
    for (const auto& [agent_id, pending] : pending_agent_resumes_) {
        pending_resume_agents.push_back({
            {"agent_id", agent_id},
            {"wait_for_network", pending.wait_for_network},
            {"automatic_retry", pending.automatic_retry},
            {"resume_attempts", pending.resume_attempts},
            {"next_retry_tick", pending.next_retry_tick},
            {"detail", tailExcerpt(pending.detail, 240)}
        });
    }
    snap["pending_resume_agents"] = pending_resume_agents;
    snap["automation_prefix"] = automation_prefix_;
    snap["artifact_dir"] = artifact_dir_.u8string();
    snap["cmd_path"] = automation_cmd_path_.u8string();
    snap["resp_path"] = automation_resp_path_.u8string();
    {
        std::error_code bec;
        snap["beacon_path"] = (std::filesystem::temp_directory_path(bec) / "wizard_team_app" / "active_instances.json").u8string();
    }
    snap["run_artifact_dir"] = run_artifact_dir_.u8string();
    snap["run_log_path"] = run_log_path_.u8string();
    snap["restore_state_path"] = restore_state_path_.u8string();
    snap["session_id"] = session_id_;
    snap["shutdown_reason"] = shutdown_reason_;
    snap["shutdown_state"] = "running";
    snap["default_provider"] = launchPresetName(default_profile_.preset);
    snap["fenrus_launcher_selection"] = fenrus_launcher_override_
        ? launchPresetName(*fenrus_launcher_override_)
        : "default";
    snap["fenrus_launcher_follows_shared_profile"] = fenrus_launcher_sync_with_shared_profile_;
    snap["codex_cli_available"] = codexCliAvailable();
    snap["codex_cli_path"] = resolveCodexCliPath();
    snap["open_incident_count"] = countOpenStateAuditIssues();
    snap["sidebar_art_enabled"] = sidebar_art_ != nullptr;
    snap["sidebar_art_frame"] = sidebar_art_frame_;

    json providers = json::object();
    json backends = json::object();
    json statuses = json::object();
    json status_reasons = json::object();
    json approval_states = json::object();
    json children = json::object();
    json protocol_states = json::object();
    json waiting_for_server = json::object();
    json server_wait_ms = json::object();
    json desired_profiles = json::object();
    json session_profiles = json::object();
    std::function<void(const std::vector<TreeAgent>&)> append = [&](const std::vector<TreeAgent>& agents) {
        for (const auto& agent : agents) {
            LaunchProfile desired_profile = profileForAgent(agent.id);
            LaunchProfile active_profile = desired_profile;
            desired_profiles[agent.id] = launchProfileToJson(desired_profile);
            if (auto* proc = latestProcessForAgent(agent.id)) {
                active_profile = proc->launch_profile;
            }
            providers[agent.id] = providerNameForAgent(agent.id, active_profile);
            backends[agent.id] = (active_profile.interactive_backend == SessionBackend::StreamJson)
                ? "stream_json"
                : (isExecPreset(active_profile.preset) && active_profile.interactive_backend == SessionBackend::ConPty)
                    ? "pty"
                    : "legacy";
            statuses[agent.id] = agent.status;
            status_reasons[agent.id] = buildAgentStatusReason(agent.id);
            approval_states[agent.id] = buildApprovalState(agent.id);
            children[agent.id] = json::array();
            if (auto* proc = latestProcessForAgent(agent.id)) {
                session_profiles[agent.id] = launchProfileToJson(proc->launch_profile);
                if (proc->waitingForServerReply()) {
                    protocol_states[agent.id] = "waiting_server_reply";
                } else if (proc->awaitingResponse()) {
                    protocol_states[agent.id] = proc->serverTurnStarted()
                        ? "response_in_progress"
                        : "launching_request";
                } else if (pending_agent_resumes_.contains(agent.id)) {
                    protocol_states[agent.id] = "paused";
                } else {
                    protocol_states[agent.id] = "idle";
                }
                waiting_for_server[agent.id] = proc->waitingForServerReply();
                server_wait_ms[agent.id] = proc->serverWaitDurationMs();
            } else {
                session_profiles[agent.id] = nullptr;
                protocol_states[agent.id] = pending_agent_resumes_.contains(agent.id) ? "paused" : "idle";
                waiting_for_server[agent.id] = false;
                server_wait_ms[agent.id] = 0;
            }
            for (const auto& child : agent.children) {
                children[agent.id].push_back(child.id);
            }
            append(agent.children);
        }
    };
    append(tree_agents_);
    snap["active_provider_by_agent"] = providers;
    snap["session_backend_by_agent"] = backends;
    snap["agent_status_by_agent"] = statuses;
    snap["agent_status_reason_by_agent"] = status_reasons;
    snap["agent_approval_state_by_agent"] = approval_states;
    snap["tree_children_by_agent"] = children;
    snap["agent_protocol_state_by_agent"] = protocol_states;
    snap["agent_waiting_for_server_by_agent"] = waiting_for_server;
    snap["agent_server_wait_ms_by_agent"] = server_wait_ms;
    snap["desired_launch_profile_by_agent"] = desired_profiles;
    snap["session_launch_profile_by_agent"] = session_profiles;
    json recent = json::array();
    for (const auto& entry : recent_restore_entries_) {
        recent.push_back({
            {"state_path", entry.state_path.u8string()},
            {"run_dir", entry.run_dir.u8string()},
            {"session_id", entry.session_id},
            {"session_title", entry.session_title},
            {"task_excerpt", entry.task_excerpt},
            {"phase", entry.phase},
            {"saved_at", entry.saved_at},
            {"project_path", entry.project_path},
            {"session_pid", entry.session_pid},
            {"shutdown_state", entry.shutdown_state},
        });
    }
    snap["recent_restore_sessions"] = recent;
    snap["token_metrics"] = json{
        {"total_agent_calls", token_metrics_.total_agent_calls},
        {"preprocessed_calls", token_metrics_.preprocessed_calls},
        {"local_llm_calls", token_metrics_.local_llm_calls},
        {"fallback_count", token_metrics_.fallback_count},
        {"estimated_tokens_saved", token_metrics_.estimated_tokens_saved},
        {"interactive_sessions", token_metrics_.interactive_sessions},
        {"subworker_light_model_launches", token_metrics_.subworker_light_model_launches},
        {"subworker_strong_model_launches", token_metrics_.subworker_strong_model_launches},
        {"subworker_escalations", token_metrics_.subworker_escalations},
    };
    json completion_reviews = json::object();
    for (const auto& [agent_id, review] : completion_review_states_) {
        completion_reviews[agent_id] = completionReviewStateToJson(review);
    }
    snap["completion_review_states"] = completion_reviews;
    return snap.dump();
}

void AppWindow::refreshRecentRestoreEntries() {
    recent_restore_entries_.clear();

    auto entry_from_state_file = [&](const std::filesystem::path& state_path) -> std::optional<RecentRestoreEntry> {
        std::ifstream input(state_path, std::ios::binary);
        if (!input) {
            return std::nullopt;
        }
        try {
            json state = json::parse(std::string((std::istreambuf_iterator<char>(input)), std::istreambuf_iterator<char>()));
            RecentRestoreEntry entry;
            entry.state_path = state_path;
            entry.run_dir = std::filesystem::u8path(state.value("run_artifact_dir", state_path.parent_path().u8string()));
            entry.session_id = state.value("session_id", std::string{});
            entry.session_title = state.value("session_title", std::string{});
            entry.task_excerpt = tailExcerpt(state.value("current_task", std::string{}), 180);
            entry.phase = state.value("phase", std::string{});
            entry.saved_at = state.value("saved_at", std::string{});
            entry.project_path = state.value("target_project_path", std::string{});
            entry.session_pid = state.value("session_pid", static_cast<unsigned int>(0));
            entry.shutdown_state = classifyPersistedShutdownState(
                state.value("shutdown_state", std::string{}),
                state.value("shutdown_snapshot", false),
                entry.session_pid);
            return entry;
        } catch (...) {
            return std::nullopt;
        }
    };

    auto entry_from_json = [&](const json& item) -> std::optional<RecentRestoreEntry> {
        if (!item.is_object()) {
            return std::nullopt;
        }
        RecentRestoreEntry entry;
        entry.state_path = std::filesystem::u8path(item.value("state_path", std::string{}));
        entry.run_dir = std::filesystem::u8path(item.value("run_dir", std::string{}));
        entry.session_id = item.value("session_id", std::string{});
        entry.session_title = item.value("session_title", std::string{});
        entry.task_excerpt = item.value("task_excerpt", std::string{});
        entry.phase = item.value("phase", std::string{});
        entry.saved_at = item.value("saved_at", std::string{});
        entry.project_path = item.value("project_path", std::string{});
        entry.session_pid = item.value("session_pid", static_cast<unsigned int>(0));
        entry.shutdown_state = classifyPersistedShutdownState(
            item.value("shutdown_state", std::string{}),
            item.value("shutdown_snapshot", false),
            entry.session_pid);
        if (entry.state_path.empty()) {
            return std::nullopt;
        }
        if (auto refreshed = entry_from_state_file(entry.state_path)) {
            if (refreshed->session_title.empty()) {
                refreshed->session_title = entry.session_title;
            }
            if (refreshed->task_excerpt.empty()) {
                refreshed->task_excerpt = entry.task_excerpt;
            }
            if (refreshed->phase.empty()) {
                refreshed->phase = entry.phase;
            }
            if (refreshed->saved_at.empty()) {
                refreshed->saved_at = entry.saved_at;
            }
            if (refreshed->project_path.empty()) {
                refreshed->project_path = entry.project_path;
            }
            if (refreshed->run_dir.empty()) {
                refreshed->run_dir = entry.run_dir;
            }
            if (refreshed->session_id.empty()) {
                refreshed->session_id = entry.session_id;
            }
            return refreshed;
        }
        return entry;
    };

    auto append_if_valid = [&](const RecentRestoreEntry& candidate,
                               std::set<std::wstring>& seen_paths,
                               std::map<std::string, size_t>& seen_sessions) {
        std::error_code ec;
        if (candidate.state_path.empty() || !std::filesystem::exists(candidate.state_path, ec)) {
            return;
        }
        std::wstring key = candidate.state_path.native();
        if (!seen_paths.insert(key).second) {
            return;
        }
        RecentRestoreEntry entry = candidate;
        if (entry.session_title.empty()) {
            entry.session_title = deriveSessionTitle(entry.task_excerpt, entry.project_path);
        }
        if (entry.run_dir.empty()) {
            entry.run_dir = entry.state_path.parent_path();
        }
        if (!entry.session_id.empty()) {
            if (auto it = seen_sessions.find(entry.session_id); it != seen_sessions.end()) {
                if (entry.saved_at > recent_restore_entries_[it->second].saved_at) {
                    recent_restore_entries_[it->second] = std::move(entry);
                }
                return;
            }
        }
        size_t index = recent_restore_entries_.size();
        recent_restore_entries_.push_back(std::move(entry));
        if (!recent_restore_entries_.back().session_id.empty()) {
            seen_sessions[recent_restore_entries_.back().session_id] = index;
        }
    };

    std::set<std::wstring> seen_paths;
    std::map<std::string, size_t> seen_sessions;
    bool index_loaded = false;
    std::filesystem::path index_path = sharedRecentSessionIndexPath();
    std::ifstream input(index_path, std::ios::binary);
    if (input) {
        try {
            json entries = json::parse(std::string((std::istreambuf_iterator<char>(input)), std::istreambuf_iterator<char>()));
            if (entries.is_array()) {
                index_loaded = true;
                for (const auto& item : entries) {
                    if (auto entry = entry_from_json(item)) {
                        append_if_valid(*entry, seen_paths, seen_sessions);
                    }
                }
            }
        } catch (...) {
        }
    }

    if (!index_loaded && recent_restore_entries_.empty() && !recent_restore_fallback_scanned_) {
        recent_restore_fallback_scanned_ = true;
        for (const auto& root : recentSessionDiscoveryRoots()) {
            std::error_code ec;
            if (root.empty() || !std::filesystem::exists(root, ec)) {
                continue;
            }
            for (std::filesystem::directory_iterator it(
                     root,
                     std::filesystem::directory_options::skip_permission_denied,
                     ec), end;
                 it != end;
                 it.increment(ec)) {
                if (ec) {
                    ec.clear();
                    continue;
                }
                if (!it->is_directory(ec)) {
                    if (ec) {
                        ec.clear();
                    }
                    continue;
                }

                std::filesystem::path direct_state = it->path() / kRestoreStateFileName;
                std::filesystem::path nested_runs_state = it->path() / "runs" / kRestoreStateFileName;
                for (const auto& candidate : { direct_state, nested_runs_state }) {
                    std::error_code candidate_ec;
                    if (!std::filesystem::exists(candidate, candidate_ec)) {
                        continue;
                    }
                    if (auto entry = entry_from_state_file(candidate)) {
                        append_if_valid(*entry, seen_paths, seen_sessions);
                    }
                }
            }
        }
    }

    std::sort(recent_restore_entries_.begin(), recent_restore_entries_.end(),
        [](const RecentRestoreEntry& lhs, const RecentRestoreEntry& rhs) {
            return lhs.saved_at > rhs.saved_at;
        });
    if (recent_restore_entries_.size() > kMaxRecentRestoreSessions) {
        recent_restore_entries_.resize(kMaxRecentRestoreSessions);
    }
}

void AppWindow::showRecentRestoreMenu() {
    refreshRecentRestoreEntries();

    HMENU menu = CreatePopupMenu();
    if (!menu) {
        return;
    }

    if (recent_restore_entries_.empty()) {
        AppendMenuW(menu, MF_GRAYED | MF_STRING, IDM_RECENT_RESTORE_BASE, L"No recent sessions");
    } else {
        for (size_t i = 0; i < recent_restore_entries_.size() && i < kMaxRecentRestoreSessions; ++i) {
            const auto& entry = recent_restore_entries_[i];
            std::wstring line;
            if (!entry.saved_at.empty()) {
                line += utf8ToWideLocal(entry.saved_at) + L"  ";
            }
            line += shutdownStateBadge(entry.shutdown_state);
            if (!entry.phase.empty()) {
                line += L"[" + utf8ToWideLocal(entry.phase) + L"] ";
            }
            if (!entry.project_path.empty()) {
                std::filesystem::path project = std::filesystem::u8path(entry.project_path);
                line += L"[" + project.filename().wstring() + L"] ";
            }
            if (!entry.session_title.empty()) {
                line += ellipsizeWide(utf8ToWideLocal(entry.session_title), 72);
            } else if (!entry.task_excerpt.empty()) {
                line += ellipsizeWide(utf8ToWideLocal(entry.task_excerpt), 72);
            } else {
                line += L"(untitled session)";
            }
            AppendMenuW(menu, MF_STRING, IDM_RECENT_RESTORE_BASE + static_cast<UINT>(i), line.c_str());
        }
    }

    RECT rc{};
    GetWindowRect(restore_button_, &rc);
    TrackPopupMenu(menu, TPM_LEFTALIGN | TPM_TOPALIGN | TPM_RIGHTBUTTON, rc.left, rc.bottom, 0, hwnd_, nullptr);
    DestroyMenu(menu);
}

void AppWindow::persistRestorableSessionState(bool shutdown_snapshot) {
    if (restore_state_path_.empty()) {
        return;
    }

    auto recent_index_path = sharedRecentSessionIndexPath();
    auto write_recent_index = [&](const json& entries) {
        std::error_code ec;
        std::filesystem::create_directories(recent_index_path.parent_path(), ec);
        auto tmp = recent_index_path;
        tmp += L".tmp";
        std::ofstream out(tmp, std::ios::binary | std::ios::trunc);
        out << entries.dump(2);
        out.close();
        std::filesystem::rename(tmp, recent_index_path, ec);
        if (ec) {
            std::filesystem::remove(recent_index_path, ec);
            ec.clear();
            std::filesystem::rename(tmp, recent_index_path, ec);
        }
    };

    auto load_recent_index = [&]() -> json {
        std::ifstream input(recent_index_path, std::ios::binary);
        if (!input) {
            return json::array();
        }
        try {
            json parsed = json::parse(std::string((std::istreambuf_iterator<char>(input)), std::istreambuf_iterator<char>()));
            return parsed.is_array() ? parsed : json::array();
        } catch (...) {
            return json::array();
        }
    };

    const bool has_meaningful_state = !current_task_utf8_.empty() || !tree_agents_.empty();
    if (!has_meaningful_state) {
        std::error_code ec;
        std::filesystem::remove(restore_state_path_, ec);
        json entries = load_recent_index();
        json kept = json::array();
        for (const auto& item : entries) {
            if (item.value("session_id", std::string{}) == session_id_) {
                continue;
            }
            kept.push_back(item);
        }
        write_recent_index(kept);
        refreshRecentRestoreEntries();
        return;
    }

    json state{
        {"version", 1},
        {"session_id", session_id_},
        {"session_pid", static_cast<unsigned int>(GetCurrentProcessId())},
        {"saved_at", timestampForFilename()},
        {"shutdown_state", shutdown_snapshot ? "clean" : "running"},
        {"shutdown_snapshot", shutdown_snapshot},
        {"shutdown_reason", shutdown_reason_},
        {"phase", currentPhaseLabel()},
        {"team_mode", run_mode_ == TeamRunMode::Simple ? "simple" : "full"},
        {"current_task", current_task_utf8_},
        {"session_title", session_title_},
        {"target_project_path", target_project_path_},
        {"prompt_edit", toUtf8(controlText(prompt_edit_))},
        {"chat_input", toUtf8(controlText(chat_input_))},
        {"terminal_input", toUtf8(controlText(terminal_input_))},
        {"current_tab", current_tab_},
        {"current_session_chat_start_index", current_session_chat_start_index_},
        {"selected_agent_id", selected_agent_id_},
        {"selected_terminal_agent_id", selected_terminal_agent_id_},
        {"terminal_show_low_signal", terminal_show_low_signal_},
        {"workers_launched", workers_launched_},
        {"review_round", review_round_},
        {"plan_recovery_attempts", plan_recovery_attempts_},
        {"oversight_round", oversight_round_},
        {"workers_done", workers_done_},
        {"workers_errored", workers_errored_},
        {"plan_review_pending", plan_review_pending_},
        {"erasmus_plan", sanitizeUtf8(erasmus_plan_)},
        {"erasmus_history", sanitizeUtf8(erasmus_history_)},
        {"fenrus_history", sanitizeUtf8(fenrus_history_)},
        {"deferred_follow_up_notes", deferred_follow_up_notes_},
        {"simple_execution_agent", simple_execution_agent_},
        {"simple_supervisor_agent", simple_supervisor_agent_},
        {"project_scan_status", project_scan_status_},
        {"project_scan_error", project_scan_error_},
        {"project_summary", sanitizeUtf8(project_summary_)},
        {"synthesis_result", sanitizeUtf8(synthesis_result_)},
        {"validation_result", sanitizeUtf8(validation_result_)},
        {"synthesis_agent_id", synthesis_agent_id_},
        {"validation_agent_id", validation_agent_id_},
        {"mcp_status", mcp_status_},
        {"mcp_detail", mcp_detail_},
        {"trust_status", trust_status_},
        {"pending_trust_project", pending_trust_project_},
        {"codex_mcp_ready", codex_mcp_ready_},
        {"network_available", network_available_},
        {"network_probe_failures", network_probe_failures_},
        {"default_profile", launchProfileToJson(default_profile_)},
        {"fenrus_launcher_selection", fenrus_launcher_override_
            ? launchPresetName(*fenrus_launcher_override_)
            : std::string("default")},
        {"fenrus_launcher_follows_shared_profile", fenrus_launcher_sync_with_shared_profile_},
        {"run_artifact_dir", run_artifact_dir_.u8string()},
        {"restore_state_path", restore_state_path_.u8string()},
        {"token_metrics", json{
            {"total_agent_calls", token_metrics_.total_agent_calls},
            {"preprocessed_calls", token_metrics_.preprocessed_calls},
            {"local_llm_calls", token_metrics_.local_llm_calls},
            {"fallback_count", token_metrics_.fallback_count},
            {"estimated_tokens_saved", token_metrics_.estimated_tokens_saved},
            {"interactive_sessions", token_metrics_.interactive_sessions},
            {"subworker_light_model_launches", token_metrics_.subworker_light_model_launches},
            {"subworker_strong_model_launches", token_metrics_.subworker_strong_model_launches},
            {"subworker_escalations", token_metrics_.subworker_escalations},
        }},
    };

    {
        std::lock_guard lock(chat_mutex_);
        json chat = json::array();
        for (const auto& line : chat_lines_) {
            chat.push_back(chatLineToJson(line));
        }
        state["chat_lines"] = chat;
    }

    json tree = json::array();
    for (const auto& agent : tree_agents_) {
        tree.push_back(treeAgentToJson(agent));
    }
    state["tree_agents"] = tree;

    json overrides = json::object();
    for (const auto& [agent_id, profile] : agent_overrides_) {
        overrides[agent_id] = launchProfileToJson(profile);
    }
    state["agent_overrides"] = overrides;

    json worker_finished = json::object();
    for (const auto& [agent_id, done] : worker_finished_) {
        worker_finished[agent_id] = done;
    }
    state["worker_finished"] = worker_finished;

    json last_completed = json::object();
    for (const auto& [agent_id, response] : last_completed_response_) {
        last_completed[agent_id] = response;
    }
    state["last_completed_response"] = last_completed;

    json worker_subplans = json::object();
    for (const auto& [agent_id, subplan] : worker_subplan_states_) {
        worker_subplans[agent_id] = workerSubplanStateToJson(subplan);
    }
    state["worker_subplan_states"] = worker_subplans;

    json completion_reviews = json::object();
    for (const auto& [agent_id, review] : completion_review_states_) {
        completion_reviews[agent_id] = completionReviewStateToJson(review);
    }
    state["completion_review_states"] = completion_reviews;

    json redirects_without_progress = json::object();
    for (const auto& [agent_id, count] : worker_redirects_without_progress_) {
        redirects_without_progress[agent_id] = count;
    }
    state["worker_redirects_without_progress"] = redirects_without_progress;

    json transcript_sizes = json::object();
    for (const auto& [agent_id, size] : worker_transcript_size_at_redirect_) {
        transcript_sizes[agent_id] = size;
    }
    state["worker_transcript_size_at_redirect"] = transcript_sizes;

    json last_redirects = json::object();
    for (const auto& [agent_id, text] : worker_last_redirect_instruction_) {
        last_redirects[agent_id] = text;
    }
    state["worker_last_redirect_instruction"] = last_redirects;

    json leader_sizes = json::object();
    for (const auto& [agent_id, size] : leader_transcript_size_at_note_) {
        leader_sizes[agent_id] = size;
    }
    state["leader_transcript_size_at_note"] = leader_sizes;

    json leader_notes = json::object();
    for (const auto& [agent_id, text] : leader_last_peer_note_) {
        leader_notes[agent_id] = text;
    }
    state["leader_last_peer_note"] = leader_notes;

    json erana_advice = json::object();
    for (const auto& [scope, text] : erana_advice_by_scope_) {
        erana_advice[scope] = text;
    }
    state["erana_advice_by_scope"] = erana_advice;

    json pending = json::object();
    for (const auto& [agent_id, item] : pending_agent_resumes_) {
        pending[agent_id] = json{
            {"prompt", item.prompt},
            {"tag", item.tag},
            {"detail", item.detail},
            {"wait_for_network", item.wait_for_network},
            {"automatic_retry", item.automatic_retry},
            {"resume_attempts", item.resume_attempts},
            {"queued_tick", item.queued_tick},
            {"next_retry_tick", item.next_retry_tick},
        };
    }
    json legacy_prompt_processes = json::object();
    for (const auto& [proc_id, tag] : legacy_prompt_tags_) {
        auto agent_it = legacy_prompt_agents_.find(proc_id);
        auto prompt_it = legacy_prompt_bodies_.find(proc_id);
        if (agent_it == legacy_prompt_agents_.end() || prompt_it == legacy_prompt_bodies_.end()) {
            continue;
        }
        if (tag.empty() || agent_it->second.empty() || prompt_it->second.empty()) {
            continue;
        }
        legacy_prompt_processes[proc_id] = json{
            {"agent_id", agent_it->second},
            {"tag", tag},
            {"prompt", prompt_it->second},
        };
    }
    state["legacy_prompt_processes"] = legacy_prompt_processes;

    json processes = json::array();
    for (auto* proc : agents_.getAll()) {
        if (!proc) {
            continue;
        }
        json proc_state = proc->snapshotState();
        std::string base_id = resolveAgentIdForProcess(proc->id);
        if (!pending.contains(base_id)) {
            if (proc_state.contains("current_run_task") && proc_state["current_run_task"].is_object()) {
                const auto& task = proc_state["current_run_task"];
                pending[base_id] = json{
                    {"prompt", task.value("prompt", std::string{})},
                    {"tag", task.value("tag", std::string{})},
                    {"detail", "This Codex turn was interrupted when Team App closed. Restore and continue this step."},
                    {"wait_for_network", false},
                    {"automatic_retry", true},
                    {"resume_attempts", 0},
                    {"queued_tick", static_cast<unsigned long long>(GetTickCount64())},
                    {"next_retry_tick", 0},
                };
            } else if (proc_state.contains("failed_run") && proc_state["failed_run"].is_object()) {
                const auto& failed = proc_state["failed_run"];
                pending[base_id] = json{
                    {"prompt", failed.value("prompt", std::string{})},
                    {"tag", failed.value("tag", std::string{})},
                    {"detail", failed.value("detail", std::string{})},
                    {"wait_for_network", false},
                    {"automatic_retry", failed.value("likely_transient", false)},
                    {"resume_attempts", 0},
                    {"queued_tick", static_cast<unsigned long long>(GetTickCount64())},
                    {"next_retry_tick", 0},
                };
            } else if (proc->backend == SessionBackend::LegacyPipe) {
                auto tag_it = legacy_prompt_tags_.find(proc->id);
                auto agent_it = legacy_prompt_agents_.find(proc->id);
                auto prompt_it = legacy_prompt_bodies_.find(proc->id);
                if (tag_it != legacy_prompt_tags_.end() &&
                    agent_it != legacy_prompt_agents_.end() &&
                    prompt_it != legacy_prompt_bodies_.end() &&
                    !tag_it->second.empty() &&
                    !prompt_it->second.empty() &&
                    agent_it->second == base_id) {
                    pending[base_id] = json{
                        {"prompt", prompt_it->second},
                        {"tag", tag_it->second},
                        {"detail", "This legacy turn was interrupted when Team App closed. Continue to rerun this step."},
                        {"wait_for_network", false},
                        {"automatic_retry", false},
                        {"resume_attempts", 0},
                        {"queued_tick", static_cast<unsigned long long>(GetTickCount64())},
                        {"next_retry_tick", 0},
                    };
                }
            }
        }
        processes.push_back(std::move(proc_state));
    }
    state["pending_agent_resumes"] = pending;
    state["processes"] = processes;

    std::error_code ec;
    std::filesystem::create_directories(restore_state_path_.parent_path(), ec);
    auto tmp = restore_state_path_;
    tmp += L".tmp";
    {
        std::ofstream out(tmp, std::ios::binary | std::ios::trunc);
        out << state.dump(2);
    }
    std::filesystem::rename(tmp, restore_state_path_, ec);
    if (ec) {
        std::filesystem::remove(restore_state_path_, ec);
        ec.clear();
        std::filesystem::rename(tmp, restore_state_path_, ec);
    }

    json entries = load_recent_index();
    json kept = json::array();
    for (const auto& item : entries) {
        if (item.value("session_id", std::string{}) == session_id_) {
            continue;
        }
        std::filesystem::path item_state = std::filesystem::u8path(item.value("state_path", std::string{}));
        if (!item_state.empty() && std::filesystem::exists(item_state, ec)) {
            kept.push_back(item);
        }
    }

    kept.push_back(json{
        {"session_id", session_id_},
        {"state_path", restore_state_path_.u8string()},
        {"run_dir", run_artifact_dir_.u8string()},
        {"session_title", session_title_},
        {"task_excerpt", tailExcerpt(current_task_utf8_, 180)},
        {"phase", currentPhaseLabel()},
        {"saved_at", state.value("saved_at", std::string{})},
        {"project_path", target_project_path_},
        {"session_pid", static_cast<unsigned int>(GetCurrentProcessId())},
        {"shutdown_state", state.value("shutdown_state", std::string{"running"})},
    });

    std::sort(kept.begin(), kept.end(), [](const json& lhs, const json& rhs) {
        return lhs.value("saved_at", std::string{}) > rhs.value("saved_at", std::string{});
    });

    while (kept.size() > kMaxRecentRestoreSessions) {
        json removed = kept.back();
        kept.erase(kept.end() - 1);
        std::filesystem::path old_run_dir = std::filesystem::u8path(removed.value("run_dir", std::string{}));
        std::error_code remove_ec;
        std::filesystem::path old_state = std::filesystem::u8path(removed.value("state_path", std::string{}));
        bool safe_to_delete = false;
        if (!old_state.empty() && std::filesystem::exists(old_state, remove_ec)) {
            try {
                std::ifstream old_input(old_state, std::ios::binary);
                json old_payload = json::parse(std::string((std::istreambuf_iterator<char>(old_input)), std::istreambuf_iterator<char>()));
                safe_to_delete = old_payload.value("shutdown_snapshot", false);
            } catch (...) {
                safe_to_delete = false;
            }
        } else {
            safe_to_delete = true;
        }
        if (shutdown_snapshot && safe_to_delete && !old_run_dir.empty() && old_run_dir != run_artifact_dir_) {
            std::filesystem::remove_all(old_run_dir, remove_ec);
        }
    }

    write_recent_index(kept);
    refreshRecentRestoreEntries();
    last_restore_state_persist_tick_ = static_cast<unsigned long long>(GetTickCount64());
}

bool AppWindow::restoreSessionFromPath(const std::filesystem::path& requested_path, bool interactive_request) {
    std::filesystem::path state_path = normalizedRestoreStatePath(requested_path);
    if (state_path.empty()) {
        return false;
    }

    std::error_code ec;
    if (!std::filesystem::exists(state_path, ec)) {
        return false;
    }

    if (interactive_request && (!tree_agents_.empty() || !current_task_utf8_.empty())) {
        int choice = MessageBoxW(
            hwnd_,
            L"Replace the current Team App session with the selected restored session?",
            L"Restore Session",
            MB_ICONQUESTION | MB_YESNO);
        if (choice != IDYES) {
            return false;
        }
    }

    std::ifstream input(state_path, std::ios::binary);
    if (!input) {
        return false;
    }

    json payload;
    try {
        payload = json::parse(std::string((std::istreambuf_iterator<char>(input)), std::istreambuf_iterator<char>()));
    } catch (...) {
        return false;
    }
    std::string restored_shutdown_state = classifyPersistedShutdownState(
        payload.value("shutdown_state", std::string{}),
        payload.value("shutdown_snapshot", false),
        payload.value("session_pid", static_cast<unsigned int>(0)));

    if (project_scan_thread_.joinable()) {
        ++project_scan_generation_;
        project_scan_thread_.detach();
    }
    agents_.clearAll();
    legacy_prompt_tags_.clear();
    legacy_prompt_agents_.clear();
    legacy_prompt_bodies_.clear();
    agent_last_stall_recovery_tick_.clear();
    agent_stall_output_size_.clear();
    agent_stall_recovery_count_.clear();
    agent_stall_recovery_scope_.clear();
    agent_stall_progress_marker_.clear();
    supervisor_dirty_since_tick_.clear();
    erana_advice_by_scope_.clear();
    subworker_escalation_count_.clear();
    subworker_assigned_complexity_.clear();
    last_erana_periodic_comment_tick_ = 0;
    initial_erana_warmup_deadline_tick_ = 0;
    initial_erasmus_plan_pending_ = false;
    pending_initial_erasmus_plan_prompt_.clear();
    had_agent_errors_ = false;
    automation_trust_decision_.reset();

    std::string restored_session_id = payload.value("session_id", session_id_);
    if (!trimCopy(restored_session_id).empty()) {
        session_id_ = restored_session_id;
    }
    current_task_utf8_ = payload.value("current_task", std::string{});
    target_project_path_ = payload.value("target_project_path", std::string{});
    session_title_ = payload.value("session_title", deriveSessionTitle(current_task_utf8_, target_project_path_));
    run_mode_ = toLowerCopy(payload.value("team_mode", std::string{"full"})) == "full"
        ? TeamRunMode::Full
        : TeamRunMode::Simple;
    erasmus_plan_ = payload.value("erasmus_plan", std::string{});
    erasmus_history_ = payload.value("erasmus_history", std::string{});
    fenrus_history_ = payload.value("fenrus_history", std::string{});
    erana_advice_by_scope_.clear();
    if (payload.contains("erana_advice_by_scope") && payload["erana_advice_by_scope"].is_object()) {
        for (auto it = payload["erana_advice_by_scope"].begin(); it != payload["erana_advice_by_scope"].end(); ++it) {
            if (it.value().is_string()) {
                erana_advice_by_scope_[it.key()] = it.value().get<std::string>();
            }
        }
    }
    deferred_follow_up_notes_.clear();
    if (payload.contains("deferred_follow_up_notes") && payload["deferred_follow_up_notes"].is_array()) {
        for (const auto& item : payload["deferred_follow_up_notes"]) {
            if (item.is_string()) {
                deferred_follow_up_notes_.push_back(item.get<std::string>());
            }
        }
    }
    simple_execution_agent_ = payload.value("simple_execution_agent", std::string{});
    simple_supervisor_agent_ = payload.value("simple_supervisor_agent", std::string{});
    project_summary_ = payload.value("project_summary", std::string{});
    project_scan_status_ = payload.value("project_scan_status", project_summary_.empty() ? "idle" : "ok");
    project_scan_error_ = payload.value("project_scan_error", std::string{});
    synthesis_result_ = payload.value("synthesis_result", std::string{});
    validation_result_ = payload.value("validation_result", std::string{});
    synthesis_agent_id_ = payload.value("synthesis_agent_id", std::string{"erasmus"});
    validation_agent_id_ = payload.value("validation_agent_id", std::string{"fenrus"});
    workers_launched_ = payload.value("workers_launched", false);
    review_round_ = payload.value("review_round", 0);
    plan_recovery_attempts_ = payload.value("plan_recovery_attempts", 0);
    oversight_round_ = payload.value("oversight_round", 0);
    workers_done_ = payload.value("workers_done", 0);
    workers_errored_ = payload.value("workers_errored", 0);
    plan_review_pending_ = payload.value("plan_review_pending", false);
    mcp_status_ = payload.value("mcp_status", std::string{"not_checked"});
    mcp_detail_ = payload.value("mcp_detail", std::string{});
    trust_status_ = payload.value("trust_status", std::string{"not_checked"});
    pending_trust_project_ = payload.value("pending_trust_project", std::string{});
    codex_mcp_ready_ = payload.value("codex_mcp_ready", false);
    network_available_ = payload.value("network_available", true);
    network_probe_failures_ = payload.value("network_probe_failures", network_available_ ? 0 : kNetworkFailureConfirmationCount);
    current_tab_ = payload.value("current_tab", 0);
    selected_agent_id_ = payload.value("selected_agent_id", std::string{});
    selected_terminal_agent_id_ = payload.value("selected_terminal_agent_id", std::string{});
    terminal_show_low_signal_ = payload.value("terminal_show_low_signal", false);
    Button_SetCheck(terminal_trace_check_, terminal_show_low_signal_ ? BST_CHECKED : BST_UNCHECKED);

    auto phase_from_label = [](std::string value) {
        value = toLowerCopy(trimCopy(value));
        if (value == "planning") return Phase::Planning;
        if (value == "execution") return Phase::Execution;
        if (value == "synthesis") return Phase::Synthesis;
        if (value == "validation") return Phase::Validation;
        if (value == "complete") return Phase::Complete;
        return Phase::Idle;
    };
    phase_ = phase_from_label(payload.value("phase", std::string{"idle"}));

    default_profile_ = payload.contains("default_profile") && payload["default_profile"].is_object()
        ? launchProfileFromJson(payload["default_profile"])
        : LaunchProfile{};
    refreshDefaultLauncherUi();

    agent_overrides_.clear();
    if (payload.contains("agent_overrides") && payload["agent_overrides"].is_object()) {
        for (auto it = payload["agent_overrides"].begin(); it != payload["agent_overrides"].end(); ++it) {
            if (it.value().is_object()) {
                agent_overrides_[it.key()] = launchProfileFromJson(it.value());
            }
        }
    }
    syncOverridesWithDefaultLauncher(default_profile_);

    fenrus_launcher_override_.reset();
    fenrus_launcher_sync_with_shared_profile_ = false;
    std::string fenrus_selection = toLowerCopy(trimCopy(
        payload.value("fenrus_launcher_selection", std::string{})));
    if (!fenrus_selection.empty() && fenrus_selection != "default") {
        fenrus_launcher_override_ = launchPresetFromName(fenrus_selection);
        fenrus_launcher_sync_with_shared_profile_ =
            payload.value("fenrus_launcher_follows_shared_profile", false);
    } else if (auto it = agent_overrides_.find("fenrus");
               it != agent_overrides_.end() && !it->second.use_default) {
        fenrus_launcher_override_ = it->second.preset;
    }
    refreshFenrusLauncherUi();
    syncManagedFenrusLauncherOverride();

    tree_agents_.clear();
    if (payload.contains("tree_agents") && payload["tree_agents"].is_array()) {
        for (const auto& item : payload["tree_agents"]) {
            tree_agents_.push_back(treeAgentFromJson(item));
        }
    }
    if (erana_enabled_ && !findTreeAgent(tree_agents_, kEranaId)) {
        tree_agents_.push_back({ kEranaId, L"Erana", "overseer", "waiting", {} });
    }

    {
        std::lock_guard lock(chat_mutex_);
        chat_lines_.clear();
        if (payload.contains("chat_lines") && payload["chat_lines"].is_array()) {
            for (const auto& line : payload["chat_lines"]) {
                chat_lines_.push_back(chatLineFromJson(line));
            }
        }
        current_session_chat_start_index_ = std::min(
            payload.value("current_session_chat_start_index", static_cast<size_t>(0)),
            chat_lines_.size());
    }
    // Defer the expensive chat display rebuild — with hundreds of chat lines,
    // the rich-text append loop blocks the UI thread for seconds.  Rebuild
    // lazily the first time the Chat tab becomes visible.
    chat_display_dirty_ = true;
    if (current_tab_ == 0) {
        reloadChatDisplay();
        chat_display_dirty_ = false;
    }
    refreshTeamPlanFile();

    worker_finished_.clear();
    if (payload.contains("worker_finished") && payload["worker_finished"].is_object()) {
        for (auto it = payload["worker_finished"].begin(); it != payload["worker_finished"].end(); ++it) {
            worker_finished_[it.key()] = it.value().get<bool>();
        }
    }

    last_completed_response_.clear();
    if (payload.contains("last_completed_response") && payload["last_completed_response"].is_object()) {
        for (auto it = payload["last_completed_response"].begin(); it != payload["last_completed_response"].end(); ++it) {
            last_completed_response_[it.key()] = it.value().get<std::string>();
        }
    }

    worker_subplan_states_.clear();
    if (payload.contains("worker_subplan_states") && payload["worker_subplan_states"].is_object()) {
        for (auto it = payload["worker_subplan_states"].begin(); it != payload["worker_subplan_states"].end(); ++it) {
            worker_subplan_states_[it.key()] = workerSubplanStateFromJson(it.value());
        }
    }

    completion_review_states_.clear();
    if (payload.contains("completion_review_states") && payload["completion_review_states"].is_object()) {
        for (auto it = payload["completion_review_states"].begin(); it != payload["completion_review_states"].end(); ++it) {
            completion_review_states_[it.key()] = completionReviewStateFromJson(it.value());
        }
    }

    worker_redirects_without_progress_.clear();
    if (payload.contains("worker_redirects_without_progress") && payload["worker_redirects_without_progress"].is_object()) {
        for (auto it = payload["worker_redirects_without_progress"].begin(); it != payload["worker_redirects_without_progress"].end(); ++it) {
            worker_redirects_without_progress_[it.key()] = it.value().get<int>();
        }
    }

    worker_transcript_size_at_redirect_.clear();
    if (payload.contains("worker_transcript_size_at_redirect") && payload["worker_transcript_size_at_redirect"].is_object()) {
        for (auto it = payload["worker_transcript_size_at_redirect"].begin(); it != payload["worker_transcript_size_at_redirect"].end(); ++it) {
            worker_transcript_size_at_redirect_[it.key()] = it.value().get<size_t>();
        }
    }

    worker_last_redirect_instruction_.clear();
    if (payload.contains("worker_last_redirect_instruction") && payload["worker_last_redirect_instruction"].is_object()) {
        for (auto it = payload["worker_last_redirect_instruction"].begin(); it != payload["worker_last_redirect_instruction"].end(); ++it) {
            worker_last_redirect_instruction_[it.key()] = it.value().get<std::string>();
        }
    }

    leader_transcript_size_at_note_.clear();
    if (payload.contains("leader_transcript_size_at_note") && payload["leader_transcript_size_at_note"].is_object()) {
        for (auto it = payload["leader_transcript_size_at_note"].begin(); it != payload["leader_transcript_size_at_note"].end(); ++it) {
            leader_transcript_size_at_note_[it.key()] = it.value().get<size_t>();
        }
    }

    leader_last_peer_note_.clear();
    if (payload.contains("leader_last_peer_note") && payload["leader_last_peer_note"].is_object()) {
        for (auto it = payload["leader_last_peer_note"].begin(); it != payload["leader_last_peer_note"].end(); ++it) {
            leader_last_peer_note_[it.key()] = it.value().get<std::string>();
        }
    }

    subworker_escalation_count_.clear();
    subworker_assigned_complexity_.clear();

    token_metrics_ = {};
    if (payload.contains("token_metrics") && payload["token_metrics"].is_object()) {
        const auto& metrics = payload["token_metrics"];
        token_metrics_.total_agent_calls = metrics.value("total_agent_calls", 0);
        token_metrics_.preprocessed_calls = metrics.value("preprocessed_calls", 0);
        token_metrics_.local_llm_calls = metrics.value("local_llm_calls", 0);
        token_metrics_.fallback_count = metrics.value("fallback_count", 0);
        token_metrics_.estimated_tokens_saved = metrics.value("estimated_tokens_saved", 0);
        token_metrics_.interactive_sessions = metrics.value("interactive_sessions", 0);
        token_metrics_.subworker_light_model_launches = metrics.value("subworker_light_model_launches", 0);
        token_metrics_.subworker_strong_model_launches = metrics.value("subworker_strong_model_launches", 0);
        token_metrics_.subworker_escalations = metrics.value("subworker_escalations", 0);
    }

    pending_agent_resumes_.clear();
    legacy_prompt_tags_.clear();
    legacy_prompt_agents_.clear();
    legacy_prompt_bodies_.clear();
    if (payload.contains("pending_agent_resumes") && payload["pending_agent_resumes"].is_object()) {
        for (auto it = payload["pending_agent_resumes"].begin(); it != payload["pending_agent_resumes"].end(); ++it) {
            PendingResume resume;
            resume.prompt = it.value().value("prompt", std::string{});
            resume.tag = it.value().value("tag", std::string{});
            resume.detail = it.value().value("detail", std::string{});
            resume.wait_for_network = it.value().value("wait_for_network", false);
            resume.automatic_retry =
                it.value().value("automatic_retry", true) ||
                looksLikeRecoverableCodexExecArgvBug(resume.detail);
            resume.resume_attempts = it.value().value("resume_attempts", 0);
            resume.queued_tick = it.value().value("queued_tick", static_cast<unsigned long long>(GetTickCount64()));
            resume.next_retry_tick = 0;
            pending_agent_resumes_[it.key()] = std::move(resume);
        }
    }
    if (payload.contains("legacy_prompt_processes") && payload["legacy_prompt_processes"].is_object()) {
        for (auto it = payload["legacy_prompt_processes"].begin();
             it != payload["legacy_prompt_processes"].end();
             ++it) {
            legacy_prompt_tags_[it.key()] = it.value().value("tag", std::string{});
            legacy_prompt_agents_[it.key()] = it.value().value("agent_id", std::string{});
            legacy_prompt_bodies_[it.key()] = it.value().value("prompt", std::string{});
        }
    }

    if (payload.contains("processes") && payload["processes"].is_array()) {
        for (const auto& item : payload["processes"]) {
            AgentProcess* proc = agents_.restore(item);
            if (!proc) {
                continue;
            }
            std::string base_id = resolveAgentIdForProcess(proc->id);
            if (!pending_agent_resumes_.contains(base_id)) {
                if (item.contains("current_run_task") && item["current_run_task"].is_object()) {
                    PendingResume resume;
                    resume.prompt = item["current_run_task"].value("prompt", std::string{});
                    resume.tag = item["current_run_task"].value("tag", std::string{});
                    resume.detail = "This Codex turn was interrupted when Team App closed. Continue to rerun this step.";
                    resume.automatic_retry = true;
                    resume.queued_tick = static_cast<unsigned long long>(GetTickCount64());
                    pending_agent_resumes_[base_id] = std::move(resume);
                } else if (item.contains("failed_run") && item["failed_run"].is_object()) {
                    PendingResume resume;
                    resume.prompt = item["failed_run"].value("prompt", std::string{});
                    resume.tag = item["failed_run"].value("tag", std::string{});
                    resume.detail = item["failed_run"].value("detail", std::string{});
                    resume.automatic_retry =
                        item["failed_run"].value("likely_transient", false) ||
                        looksLikeRecoverableCodexExecArgvBug(resume.detail);
                    resume.queued_tick = static_cast<unsigned long long>(GetTickCount64());
                    pending_agent_resumes_[base_id] = std::move(resume);
                }
            }
        }
    }

    for (const auto& [agent_id, _] : pending_agent_resumes_) {
        if (TreeAgent* agent = findTreeAgentMutable(tree_agents_, agent_id)) {
            if (agent->status != "done" && agent->status != "complete") {
                agent->status = "paused";
            }
        }
    }

    bool normalized_phase_on_restore = false;
    if (run_mode_ == TeamRunMode::Full &&
        workers_launched_ &&
        (phase_ == Phase::Synthesis || phase_ == Phase::Validation)) {
        int completed_workers = 0;
        for (const auto& worker_id : { std::string("worker-1"), std::string("worker-2"), std::string("worker-3") }) {
            if (worker_finished_[worker_id]) {
                ++completed_workers;
            }
        }
        workers_done_ = completed_workers;

        bool has_open_execution_work = workers_done_ < kWorkerCount;
        if (!has_open_execution_work) {
            for (const auto& [subject_id, _] : completion_review_states_) {
                if (!worker_finished_[subject_id]) {
                    has_open_execution_work = true;
                    break;
                }
            }
        }
        if (has_open_execution_work) {
            synthesis_result_.clear();
            validation_result_.clear();
            phase_ = Phase::Execution;
            oversight_round_ = 0;
            normalized_phase_on_restore = true;
        }
    }

    SetWindowTextW(prompt_edit_, toWide(payload.value("prompt_edit", std::string{})).c_str());
    SetWindowTextW(chat_input_, toWide(payload.value("chat_input", std::string{})).c_str());
    SetWindowTextW(terminal_input_, toWide(payload.value("terminal_input", std::string{})).c_str());
    refreshSessionTitleUi();

    refreshTree();
    syncTerminalTabs();
    updateTerminalSelection();
    if (current_tab_ < 0 || current_tab_ > 2) {
        current_tab_ = 0;
    }
    showTab(current_tab_);
    renderSelectedTerminalReadable();
    if (phase_ == Phase::Complete) {
        renderSummaryView();
    } else {
        clearRich(summary_text_);
        richAppend(summary_text_, L"SUMMARY\r\n", kAccent, true);
        richAppend(summary_text_, L"Restored session. Final summary will refresh when the resumed run settles.\r\n", kDimText, false);
        finishRich(summary_text_);
    }
    switch (phase_) {
    case Phase::Planning:
        setStatusText(0, L"Planning phase");
        break;
    case Phase::Execution:
        setStatusText(0, L"Execution phase");
        break;
    case Phase::Synthesis:
        setStatusText(0, L"Synthesis phase");
        break;
    case Phase::Validation:
        setStatusText(0, L"Validation phase");
        break;
    case Phase::Complete:
        setStatusText(0, L"Complete");
        break;
    case Phase::Idle:
    default:
        setStatusText(0, L"Ready");
        break;
    }

    std::wstring restore_message = L"Restored Team App session from " + state_path.wstring() + L".";
    COLORREF restore_color = kDimText;
    if (restored_shutdown_state == "abrupt") {
        restore_message += L" Previous exit appears abrupt.";
        restore_color = kErrorColor;
    } else if (restored_shutdown_state == "clean") {
        restore_message += L" Previous exit was clean.";
    }
    addChatLine(L"System", restore_message, restore_color);
    if (normalized_phase_on_restore) {
        addChatLine(
            L"System",
            L"Restore reopened worker review, so the session was returned to execution before resuming.",
            kErrorColor);
    }
    appendRunLogEvent("session_restored", state_path.string());

    // Post-restore repair: recover erasmus_plan_ from process output buffers
    // if it's empty but a plan process produced substantial output.  This handles
    // sessions where the stream-json result field only captured the last turn
    // (e.g. "Memory saved...") instead of the full multi-turn plan.
    if (trimCopy(erasmus_plan_).empty() && phase_ == Phase::Planning) {
        std::string best_plan;
        for (auto* proc : agents_.getAll()) {
            if (!proc || proc->outputBuffer.size() < 200) {
                continue;
            }
            std::string base = resolveAgentIdForProcess(proc->id);
            if (base != "erasmus") {
                continue;
            }
            // Extract the longest block of non-trace text from the output.
            std::string current_block;
            std::istringstream stream(proc->outputBuffer);
            std::string line;
            while (std::getline(stream, line)) {
                if (startsWith(line, "[Claude] tool:") ||
                    startsWith(line, "[Team App]")) {
                    if (current_block.size() > best_plan.size()) {
                        best_plan = current_block;
                    }
                    current_block.clear();
                } else {
                    if (!current_block.empty()) {
                        current_block += '\n';
                    }
                    current_block += line;
                }
            }
            if (current_block.size() > best_plan.size()) {
                best_plan = current_block;
            }
        }
        // Strip any trailing [Claude] tool traces that leaked into the block.
        while (true) {
            auto pos = best_plan.rfind("[Claude] tool:");
            if (pos == std::string::npos) break;
            best_plan.erase(pos);
        }
        best_plan = trimCopy(best_plan);
        if (best_plan.size() > 200) {
            erasmus_plan_ = best_plan;
            erasmus_history_ = best_plan;
            addChatLine(L"Erasmus", toWide(best_plan), kErasmusColor, true);
            addChatLine(L"System", L"Recovered Erasmus plan from process output ("
                + std::to_wstring(best_plan.size()) + L" chars).", kDimText);
            plan_review_pending_ = true;
            // Clear any stale erasmus pending resume — the plan is now available,
            // so the state audit will dispatch Fenrus for review instead.
            pending_agent_resumes_.erase("erasmus");
            if (TreeAgent* agent = findTreeAgentMutable(tree_agents_, "erasmus")) {
                agent->status = leaderBaselineStatus("erasmus");
            }
        }
    }

    // Mark restored processes as Done if they have no real OS process,
    // no active task, and no queued work.  These are zombies from a prior
    // session that finished but didn't get their status updated before shutdown.
    for (auto* proc : agents_.getAll()) {
        if (!proc) {
            continue;
        }
        if (proc->status == AgentStatus::Running && !proc->hProcess &&
            !proc->awaitingResponse() && !proc->hasFinishedRun()) {
            std::lock_guard lock(proc->outputMutex);
            proc->status = AgentStatus::Done;
            proc->completionHandled = true;
        }
    }

    // Defer process spawning so the UI can paint the restored state first.
    // Without this, launching CLI sessions (which may run `claude mcp get`
    // etc. with 15-second timeouts) blocks the message loop and causes the
    // "Not Responding" ghost window.  Each tick spawns ONE process (which
    // takes 100-500ms due to CreateProcessW), so 500ms spacing keeps the
    // UI responsive between spawns.
    SetTimer(hwnd_, IDT_DEFERRED_RESUME, 500, nullptr);

    persistRestorableSessionState(false);
    last_restore_state_persist_tick_ = static_cast<unsigned long long>(GetTickCount64());
    return true;
}

void AppWindow::shutdownAutomation() {
    appendFile(automation_events_path_,
        json{
            {"ts", static_cast<unsigned long long>(GetTickCount64())},
            {"type", "session_end"},
            {"pid", static_cast<unsigned int>(GetCurrentProcessId())},
            {"automation_prefix", automation_prefix_},
            {"shutdown_reason", shutdown_reason_},
            {"run_log_path", run_log_path_.u8string()}
        }.dump());
    removeBeaconEntry();
}

void AppWindow::writeBeaconFile() {
    std::error_code ec;
    std::filesystem::path beacon_dir = std::filesystem::temp_directory_path(ec) / "wizard_team_app";
    std::filesystem::create_directories(beacon_dir, ec);
    std::filesystem::path beacon_path = beacon_dir / "active_instances.json";

    json instances = json::array();
    // Read existing entries (other running instances)
    {
        std::ifstream input(beacon_path, std::ios::binary);
        if (input) {
            std::string data((std::istreambuf_iterator<char>(input)), std::istreambuf_iterator<char>());
            input.close();
            try {
                json existing = json::parse(data);
                if (existing.is_array()) {
                    DWORD my_pid = GetCurrentProcessId();
                    for (const auto& entry : existing) {
                        DWORD pid = entry.value("pid", 0u);
                        if (pid == my_pid) continue;
                        // Check if the process is still alive
                        HANDLE hProc = OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, FALSE, pid);
                        if (hProc) {
                            DWORD exit_code = 0;
                            if (GetExitCodeProcess(hProc, &exit_code) && exit_code == STILL_ACTIVE) {
                                instances.push_back(entry);
                            }
                            CloseHandle(hProc);
                        }
                    }
                }
            } catch (...) {}
        }
    }

    // Add our entry
    json my_entry;
    my_entry["pid"] = static_cast<unsigned int>(GetCurrentProcessId());
    my_entry["hwnd"] = static_cast<unsigned long long>(reinterpret_cast<uintptr_t>(hwnd_));
    my_entry["session_id"] = session_id_;
    my_entry["artifact_dir"] = artifact_dir_.u8string();
    my_entry["cmd_path"] = automation_cmd_path_.u8string();
    my_entry["resp_path"] = automation_resp_path_.u8string();
    my_entry["events_path"] = automation_events_path_.u8string();
    my_entry["run_artifact_dir"] = run_artifact_dir_.u8string();
    my_entry["started_at"] = static_cast<unsigned long long>(GetTickCount64());
    instances.push_back(my_entry);

    std::ofstream out(beacon_path, std::ios::binary | std::ios::trunc);
    if (out) {
        out << instances.dump(2);
    }
}

void AppWindow::removeBeaconEntry() {
    std::error_code ec;
    std::filesystem::path beacon_path = std::filesystem::temp_directory_path(ec) / "wizard_team_app" / "active_instances.json";
    if (!std::filesystem::exists(beacon_path, ec)) return;

    std::ifstream input(beacon_path, std::ios::binary);
    if (!input) return;
    std::string data((std::istreambuf_iterator<char>(input)), std::istreambuf_iterator<char>());
    input.close();

    try {
        json existing = json::parse(data);
        if (!existing.is_array()) return;

        json remaining = json::array();
        DWORD my_pid = GetCurrentProcessId();
        for (const auto& entry : existing) {
            if (entry.value("pid", 0u) != my_pid) {
                remaining.push_back(entry);
            }
        }

        std::ofstream out(beacon_path, std::ios::binary | std::ios::trunc);
        if (out) {
            out << remaining.dump(2);
        }
    } catch (...) {}
}

bool AppWindow::ensureCodexEnvironment(const LaunchProfile& profile, const std::string& cwd) {
    if (!isExecPreset(profile.preset)) {
        return true;
    }
    if (profile.preset == LaunchPreset::ClaudeCode) {
        if (!claudeCliAvailable()) {
            mcp_status_ = "missing_claude";
            mcp_detail_ = "Claude Code CLI was not found in PATH and no override command resolved to claude.";
            return false;
        }
    } else {
        if (!codexCliAvailable()) {
            mcp_status_ = "missing_codex";
            mcp_detail_ = "Codex CLI was not found in PATH and no override command resolved to codex.";
            return false;
        }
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
    mcp_detail_.clear();
    bool use_claude = isExecPreset(default_profile_.preset) &&
                      default_profile_.preset == LaunchPreset::ClaudeCode;
    std::string codex_cli = use_claude ? resolveClaudeCliPath() : resolveCodexCliPath();
    std::string mcp_name = use_claude ? "wizard-claude" : "wizard-codex";
    std::string env_key = use_claude ? "WIZARD_CLAUDE_BINARY" : "WIZARD_CODEX_BINARY";
    if (codex_cli.empty()) {
        mcp_status_ = use_claude ? "missing_claude" : "missing_codex";
        mcp_detail_ = use_claude
            ? "resolveClaudeCliPath returned an empty path."
            : "resolveCodexCliPath returned an empty path.";
        return false;
    }

    std::filesystem::path repo_root = resolveRepoRoot();
    std::filesystem::path bridge_binary = repo_root / "build" / "wizard_erasmus.exe";
    std::filesystem::path bridge_script = repo_root / "src" / "mcp" / "codex_bridge_server.py";

    if (repo_root.empty() || !std::filesystem::exists(bridge_binary) || !std::filesystem::exists(bridge_script)) {
        mcp_status_ = "missing_bridge";
        mcp_detail_ = "Could not find build/wizard_erasmus.exe and src/mcp/codex_bridge_server.py from the Team App repo root.";
        return false;
    }

    auto mcp_entry_matches = [&](const CommandResult& get_result) {
        try {
            json payload = json::parse(get_result.stdout_output);
            if (!payload.is_object() || !payload.contains("transport") || !payload["transport"].is_object()) {
                return false;
            }
            const json& transport = payload["transport"];
            std::string command = toLowerCopy(transport.value("command", std::string{}));
            if (command.find("python") == std::string::npos) {
                return false;
            }
            bool script_match = false;
            if (transport.contains("args") && transport["args"].is_array()) {
                for (const auto& arg : transport["args"]) {
                    if (arg.is_string() &&
                        normalizedPathKey(std::filesystem::u8path(arg.get<std::string>())) ==
                            normalizedPathKey(bridge_script)) {
                        script_match = true;
                        break;
                    }
                }
            }
            if (!script_match || !transport.contains("env") || !transport["env"].is_object()) {
                return false;
            }
            return normalizedPathKey(std::filesystem::u8path(
                       transport["env"].value(env_key, std::string{}))) ==
                normalizedPathKey(bridge_binary);
        } catch (...) {
            return false;
        }
    };

    std::vector<std::string> get_args = { codex_cli, "mcp", "get", mcp_name };
    if (!use_claude) {
        get_args.push_back("--json");
    }
    auto get = agents_.runCommand(get_args, repo_root.string(), 15000);
    bool needs_update = true;
    auto text_output_matches = [&](const CommandResult& result) {
        std::string combined = result.stdout_output + result.stderr_output;
        return combined.find(bridge_script.filename().string()) != std::string::npos &&
               combined.find(bridge_binary.filename().string()) != std::string::npos;
    };
    if (get.success) {
        bool matches = use_claude ? text_output_matches(get) : mcp_entry_matches(get);
        if (matches) {
            needs_update = false;
            mcp_detail_ = mcp_name + " MCP bridge verified";
        } else {
            auto remove = agents_.runCommand(
                std::vector<std::string>{ codex_cli, "mcp", "remove", mcp_name },
                repo_root.string(),
                15000);
            if (!remove.success) {
                mcp_status_ = remove.timed_out ? "repair_timeout" : "repair_failed";
                mcp_detail_ = describeCommandResult("mcp remove " + mcp_name, remove);
                return false;
            }
            mcp_status_ = "repaired";
            mcp_detail_ = mcp_name + " MCP bridge config changed and was removed before reinstall";
        }
    } else if (get.timed_out) {
        mcp_status_ = "query_timeout";
        mcp_detail_ = describeCommandResult("mcp get " + mcp_name, get);
        return false;
    } else if (!get.stdout_output.empty() || !get.stderr_output.empty()) {
        mcp_detail_ = describeCommandResult("mcp get " + mcp_name, get);
    }

    if (needs_update) {
        std::vector<std::string> add_args;
        if (use_claude) {
            // claude mcp add -e KEY=VALUE name -- python script.py
            add_args = {
                codex_cli, "mcp", "add",
                "-e", env_key + "=" + bridge_binary.string(),
                mcp_name, "--", "python", bridge_script.string(),
            };
        } else {
            // codex mcp add name --env KEY=VALUE -- python script.py
            add_args = {
                codex_cli, "mcp", "add",
                mcp_name, "--env", env_key + "=" + bridge_binary.string(),
                "--", "python", bridge_script.string(),
            };
        }
        auto add = agents_.runCommand(add_args, repo_root.string(), 20000);
        if (!add.success) {
            mcp_status_ = add.timed_out ? "add_timeout" : "add_failed";
            mcp_detail_ = describeCommandResult("mcp add " + mcp_name, add);
            return false;
        }
        if (mcp_status_ == "repaired") {
            mcp_detail_ = mcp_name + " MCP bridge repaired";
        } else {
            mcp_detail_ = mcp_name + " MCP bridge installed";
        }
    }

    codex_mcp_ready_ = true;
    mcp_status_ = (mcp_status_ == "repaired") ? "ready_repaired" : "ready";
    return true;
}

bool AppWindow::ensureProjectTrust(const std::string& cwd) {
    auto same_project_path = [this](const std::filesystem::path& path) {
        if (target_project_path_.empty()) {
            return false;
        }
        auto lhs = std::filesystem::absolute(path).lexically_normal().wstring();
        auto rhs = std::filesystem::absolute(std::filesystem::u8path(target_project_path_)).lexically_normal().wstring();
        std::replace(lhs.begin(), lhs.end(), L'/', L'\\');
        std::replace(rhs.begin(), rhs.end(), L'/', L'\\');
        return _wcsicmp(lhs.c_str(), rhs.c_str()) == 0;
    };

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
        if (same_project_path(path)) {
            if (project_scan_status_ == "running") {
                retry_project_scan_after_trust_approval_ = true;
            } else if (project_scan_status_ == "error" || project_scan_status_ == "idle") {
                retry_project_scan_after_trust_approval_ = false;
                project_scan_retry_count_ = 0;
                startProjectScan("trust approved");
            }
        }
        return true;
    }

    std::wstring cli_label = toWide(cliPresetLabel());
    std::wstring message =
        cli_label + L" is about to run in this project:\n\n" + path.wstring() +
        L"\n\nTeam App needs to register it as a trusted project. Continue?";
    int choice = MessageBoxW(hwnd_, message.c_str(), (L"Trust Project For " + cli_label).c_str(), MB_ICONQUESTION | MB_YESNO);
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
    if (same_project_path(path)) {
        if (project_scan_status_ == "running") {
            retry_project_scan_after_trust_approval_ = true;
        } else if (project_scan_status_ == "error" || project_scan_status_ == "idle") {
            retry_project_scan_after_trust_approval_ = false;
            project_scan_retry_count_ = 0;
            startProjectScan("trust approved");
        }
    }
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
    auto searchFrom = [](std::filesystem::path start) -> std::filesystem::path {
        for (std::filesystem::path probe = start; !probe.empty(); probe = probe.parent_path()) {
            if (std::filesystem::exists(probe / "src" / "mcp" / "codex_bridge_server.py") &&
                std::filesystem::exists(probe / "src" / "team_app" / "project_scanner.py")) {
                return probe;
            }
            if (probe == probe.root_path()) {
                break;
            }
        }
        return {};
    };

    if (std::filesystem::path current = searchFrom(std::filesystem::current_path()); !current.empty()) {
        return current;
    }

    std::wstring module_path(MAX_PATH, L'\0');
    DWORD len = GetModuleFileNameW(nullptr, module_path.data(), static_cast<DWORD>(module_path.size()));
    while (len != 0 && len >= module_path.size()) {
        module_path.resize(module_path.size() * 2, L'\0');
        len = GetModuleFileNameW(nullptr, module_path.data(), static_cast<DWORD>(module_path.size()));
    }
    if (len != 0) {
        module_path.resize(len);
        if (std::filesystem::path module_root = searchFrom(std::filesystem::path(module_path).parent_path());
            !module_root.empty()) {
            return module_root;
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
    return team_app::quoteWindowsArgForCreateProcess(arg);
}

LaunchPreset AppWindow::presetFromComboIndex(int idx) {
    switch (idx) {
    case 1:
        return LaunchPreset::Codex;
    case 2:
        return LaunchPreset::ClaudeLegacy;
    case 3:
        return LaunchPreset::CustomLegacy;
    case 4:
        return LaunchPreset::Gemini;
    default:
        return LaunchPreset::ClaudeCode;
    }
}

int AppWindow::comboIndexForPreset(LaunchPreset preset) {
    switch (preset) {
    case LaunchPreset::Codex:
        return 1;
    case LaunchPreset::ClaudeLegacy:
        return 2;
    case LaunchPreset::CustomLegacy:
        return 3;
    case LaunchPreset::Gemini:
        return 4;
    case LaunchPreset::ClaudeCode:
    default:
        return 0;
    }
}

AppWindow::TeamRunMode AppWindow::teamRunModeFromComboIndex(int idx) {
    switch (idx) {
    case 1:
        return TeamRunMode::Full;
    case 0:
    default:
        return TeamRunMode::Simple;
    }
}

int AppWindow::comboIndexForTeamRunMode(TeamRunMode mode) {
    switch (mode) {
    case TeamRunMode::Full:
        return 1;
    case TeamRunMode::Simple:
    default:
        return 0;
    }
}

LRESULT CALLBACK AppWindow::promptSubclass(HWND hwnd, UINT msg, WPARAM wp, LPARAM lp) {
    if (msg == WM_KEYDOWN && wp == VK_RETURN) {
        if ((GetKeyState(VK_SHIFT) & 0x8000) != 0) {
            return CallWindowProcW(g_app->orig_prompt_proc_, hwnd, msg, wp, lp);
        }
        PostMessageW(GetParent(hwnd), WM_COMMAND, MAKEWPARAM(IDC_GO_BUTTON, BN_CLICKED), 0);
        return 0;
    }
    if (msg == WM_CHAR && wp == VK_RETURN && (GetKeyState(VK_SHIFT) & 0x8000) == 0) {
        return 0;
    }
    if (msg == WM_GETDLGCODE) {
        return DLGC_WANTALLKEYS | CallWindowProcW(g_app->orig_prompt_proc_, hwnd, msg, wp, lp);
    }
    LRESULT result = CallWindowProcW(g_app->orig_prompt_proc_, hwnd, msg, wp, lp);
    if (msg == WM_PASTE || msg == WM_SETTEXT) {
        SendMessageW(hwnd, EM_SCROLLCARET, 0, 0);
    }
    return result;
}

LRESULT CALLBACK AppWindow::chatSubclass(HWND hwnd, UINT msg, WPARAM wp, LPARAM lp) {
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
