#include "app_window.h"
#include "app_window_followup_internal.h"
#include "team_prompt_builder.h"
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

using namespace team_app;

namespace {

using json = nlohmann::json;
using team_app::startsWith;
using team_app::endsWith;
using team_app::trimCopy;
using team_app::toLowerCopy;
using team_app::normalizeWhitespace;
using team_app::flattenTreeAgents;
using team_app::countTreeAgents;
using team_app::findTreeAgent;
using team_app::findTreeAgentMutable;
using team_app::isPrimaryWorkerId;
using team_app::isSubworkerId;
using team_app::isLeaderId;
using team_app::isEranaId;
using team_app::parentWorkerIdForSubworker;
using team_app::subworkerIdFor;
using team_app::primaryWorkerIdFromTag;
using team_app::peerLeaderId;
using team_app::baseAgentIdFromProcess;
using team_app::extractWorkerSection;
using team_app::extractSubworkerSection;
using team_app::promptIdentityForAgent;

#ifndef CB_SETMINVISIBLE
#define CB_SETMINVISIBLE 0x1701
#endif

// sanitizeUtf8 — moved to team_types.h (Step 5c)

AppWindow* g_app = nullptr;
constexpr wchar_t kClassName[] = L"WizardTeamApp";
constexpr size_t kMeaningfulSupervisorProgressBytes = 200;
// kEranaId — now in team_types.h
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

// trimCopy, trimCopyW, toLowerCopy, normalizeWhitespace — now in team_types.h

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

// displayNameForAgentId stays here (uses utf8ToWideLocal which is Win32-specific)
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

// promptIdentityForAgent, isEranaId — now in team_types.h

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

// startsWith, endsWith (string_view) — now in team_types.h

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

bool setWindowTextIfChanged(HWND hwnd, const std::wstring& text) {
    if (!hwnd) {
        return false;
    }
    if (controlText(hwnd) == text) {
        return false;
    }
    SetWindowTextW(hwnd, text.c_str());
    return true;
}

bool showWindowIfNeeded(HWND hwnd, bool visible) {
    if (!hwnd) {
        return false;
    }
    bool currently_visible = IsWindowVisible(hwnd) != FALSE;
    if (currently_visible == visible) {
        return false;
    }
    ShowWindow(hwnd, visible ? SW_SHOW : SW_HIDE);
    return true;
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

void replaceAllWide(std::wstring& target, std::wstring_view from, std::wstring_view to) {
    if (from.empty()) {
        return;
    }
    size_t pos = 0;
    while ((pos = target.find(from, pos)) != std::wstring::npos) {
        target.replace(pos, from.size(), to);
        pos += to.size();
    }
}

std::wstring normalizeReadableTerminalLine(std::wstring line) {
    line = normalizeRichLine(trimCopy(std::move(line)));
    replaceAllWide(line, L"erasmus", L"Erasmus");
    replaceAllWide(line, L"fenrus", L"Fenrus");
    replaceAllWide(line, L"erana", L"Erana");
    return line;
}

bool isLowSignalReadableLine(std::wstring_view line) {
    return startsWithWide(line, L"[Team App] queued") ||
        startsWithWide(line, L"[Team App] turn started") ||
        startsWithWide(line, L"[Team App] turn completed") ||
        startsWithWide(line, L"[Team App] thread:") ||
        startsWithWide(line, L"[Team App] prompt:");
}

size_t countTranscriptLines(std::string_view transcript) {
    if (transcript.empty()) {
        return 0;
    }
    size_t lines = static_cast<size_t>(std::count(transcript.begin(), transcript.end(), '\n'));
    if (transcript.back() != '\n') {
        ++lines;
    }
    return std::max<size_t>(lines, 1);
}

std::wstring buildReadableTerminalSegment(std::string_view transcript, bool show_low_signal) {
    if (transcript.empty()) {
        return {};
    }

    std::wistringstream in(utf8ToWideLocal(std::string(transcript)));
    std::wstring line;
    int hidden_lines = 0;
    std::wostringstream out;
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

    while (std::getline(in, line)) {
        line = normalizeReadableTerminalLine(std::move(line));
        if (!show_low_signal && isLowSignalReadableLine(line)) {
            ++hidden_lines;
            continue;
        }
        flush_hidden();
        out << line << L"\n";
    }

    flush_hidden();
    return out.str();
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

// baseAgentIdFromProcess, findTreeAgent, findTreeAgentMutable, flattenTreeAgents,
// countTreeAgents, isPrimaryWorkerId, isSubworkerId, parentWorkerIdForSubworker,
// subworkerIdFor, primaryWorkerIdFromTag — now in team_types.h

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

// extractIndexedSection — now in team_types.h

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

bool updateTreeItemText(HWND tree, const std::string& id, const std::wstring& text) {
    if (!tree) {
        return false;
    }
    HTREEITEM item = findTreeItemById(tree, TreeView_GetRoot(tree), id);
    if (!item) {
        return false;
    }
    TVITEMW tv{};
    tv.mask = TVIF_TEXT;
    tv.hItem = item;
    tv.pszText = const_cast<wchar_t*>(text.c_str());
    return TreeView_SetItem(tree, &tv) != FALSE;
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

// extractWorkerSection, extractSubworkerSection — now in team_types.h

constexpr unsigned long long kWorkerSoftRuntimeMs = 180000;
constexpr unsigned long long kWorkerIdleRuntimeMs = 60000;
// kAutoResumeRetryBaseMs, kAutoResumeRetryMaxMs — now in team_types.h
constexpr int kProjectScanTimeoutMs = 15000;
constexpr int kMaxAutomaticProjectScanRetries = 1;
constexpr int kNetworkFailureConfirmationCount = 2;
// kStalledRunRecovery* constants — moved to team_workflow_controller.cpp (Step 5g)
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

// envDoubleOrDefault — moved to team_workflow_controller.cpp (Step 5g)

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

// automaticResumeRetryDelayMs, tailExcerpt — now in team_types.h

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

// usesFreshReviewContext — now in team_types.h

// readOnlyReviewRules — moved to team_prompt_builder.cpp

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

// reviewSubjectIdFromTag — now in team_types.h

// stripTrailingNumericSuffix — now in team_types.h

// eranaScopesFromCommentTag — now in team_types.h

// eranaScopeLabel — now in team_prompt_builder.cpp

// responseRequestsRevision — now in team_types.h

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

// normalizeSupervisorInstruction — moved to team_types.h (Step 5f).

// SupervisorDirectiveMode, SupervisorDirective, parseSupervisorDirectives,
// parsePeerLeaderNote, FollowUpActionMode, FollowUpDecision, parseFollowUpDecision,
// ReviewDecision, parseReviewDecision, supervisorInstructionRequestsSubworkerLaunch
// — all moved to team_types.h (Step 5c).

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
    ctrl_.setDelegate(this);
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
    wc.style = 0;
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

    int show_cmd = nCmdShow;
    if (background_launch_mode_) {
        show_cmd = SW_SHOWNOACTIVATE;
    } else if (show_cmd == SW_HIDE || show_cmd == 0) {
        // Detached/script-driven launches often arrive with SW_HIDE even
        // though Team App is expected to show a real interactive window.
        show_cmd = SW_SHOWNORMAL;
    }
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
    case WM_ENTERSIZEMOVE:
        in_move_size_loop_ = true;
        return 0;
    case WM_EXITSIZEMOVE:
        in_move_size_loop_ = false;
        flushDeferredUiWorkAfterMoveSize();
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
                    wf_.project_scan_status = "ok";
                    wf_.project_scan_error.clear();
                    wf_.project_scan_retry_count = 0;
                    wf_.retry_project_scan_after_trust_approval = false;
                    wf_.project_summary = result->summary;
                    ++wf_.token_metrics.local_llm_calls;
                    addChatLine(L"System", L"Indexed project: " + toWide(wf_.project_summary), kDimText);
                } else if (!result->error.empty()) {
                    if (wf_.retry_project_scan_after_trust_approval) {
                        wf_.retry_project_scan_after_trust_approval = false;
                        wf_.project_scan_retry_count = 0;
                        startProjectScan("trust approved");
                    } else if (result->error == "project scan timed out" &&
                        wf_.project_scan_retry_count < kMaxAutomaticProjectScanRetries) {
                        ++wf_.project_scan_retry_count;
                        addChatLine(L"System", L"Project indexing timed out. Retrying automatically.", kDimText);
                        startProjectScan("timeout");
                    } else {
                        wf_.project_scan_status = "error";
                        wf_.project_scan_error = result->error;
                        addChatLine(L"System", L"Project indexing failed: " + toWide(wf_.project_scan_error), kErrorColor);
                    }
                }
            }
        }
        return 0;
    case WM_NETWORK_RESULT: {
        network_probe_in_flight_ = false;
        bool was_online = wf_.network_available;
        bool raw_online = (wp != 0);
        bool now_online = applyNetworkProbeResult(was_online, raw_online, wf_.network_probe_failures);
        wf_.network_available = now_online;
        if (now_online != was_online) {
            addChatLine(L"System",
                now_online ? L"Network connectivity restored." : L"Network connectivity lost.",
                kDimText);
        }
        if (now_online && !wf_.pending_agent_resumes.empty()) {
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
        wf_.erana_enabled = (value == "1" || value == "true" || value == "yes" || value == "on");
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
    wf_.network_available = InternetGetConnectedState(&conn_flags, 0) != FALSE;
    wf_.network_probe_failures = wf_.network_available ? 0 : kNetworkFailureConfirmationCount;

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
        setWindowTextIfChanged(status_primary_, text);
        break;
    case 1:
        setWindowTextIfChanged(status_agents_, text);
        break;
    case 2:
        setWindowTextIfChanged(status_meta_, text);
        break;
    default:
        break;
    }
}

void AppWindow::refreshSessionTitleUi() {
    std::wstring session_title = wf_.session_title.empty()
        ? defaultSessionTitleLabel()
        : ellipsizeWide(utf8ToWideLocal(wf_.session_title), 96);
    setWindowTextIfChanged(session_title_label_, session_title);

    std::wstring caption = defaultWindowCaption();
    if (!wf_.session_title.empty()) {
        caption = ellipsizeWide(utf8ToWideLocal(wf_.session_title), 72) + L" - Wizard Erasmus";
    }
    setWindowTextIfChanged(hwnd_, caption);
}

void AppWindow::abandonProjectScanThread() {
    if (!project_scan_thread_.joinable()) {
        return;
    }

    // Discard the old result and let the worker finish in the background.
    // Joining here can block the message loop for the scanner timeout window.
    ++project_scan_generation_;
    project_scan_thread_.detach();
}

void AppWindow::startProjectScan(const std::string& reason) {
    if (wf_.target_project_path.empty()) {
        wf_.project_scan_status = "idle";
        return;
    }

    abandonProjectScanThread();

    std::filesystem::path repo_root = resolveRepoRoot();
    std::filesystem::path scanner_script = repo_root / "src" / "team_app" / "project_scanner.py";
    if (repo_root.empty() || !std::filesystem::exists(scanner_script)) {
        wf_.project_scan_status = "error";
        wf_.project_scan_error = "project scanner script not found";
        addChatLine(L"System", L"Project indexing failed: " + toWide(wf_.project_scan_error), kErrorColor);
        return;
    }

    wf_.project_scan_status = "running";
    wf_.project_scan_error.clear();
    unsigned long long project_scan_generation = ++project_scan_generation_;
    HWND notify = hwnd_;
    std::string project_path = wf_.target_project_path;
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

LaunchProfile AppWindow::buildProfileFromToolbar(bool use_default) const {
    return buildProfileFromToolbarPreset(
        presetFromComboIndex(ComboBox_GetCurSel(launcher_combo_)),
        use_default);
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
            wf_.run_mode = teamRunModeFromComboIndex(ComboBox_GetCurSel(team_mode_combo_));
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
            if (index < wf_.recent_restore_entries.size()) {
                restoreSessionFromPath(wf_.recent_restore_entries[index].state_path, true);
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
    if (in_move_size_loop_) {
        switch (id) {
        case IDT_OUTPUT_POLL:
            deferred_output_poll_ = true;
            return;
        case IDT_AUTOMATION:
            deferred_automation_poll_ = true;
            return;
        case IDT_TREE_REFRESH:
            deferred_tree_refresh_ = true;
            return;
        case IDT_OVERSIGHT:
            deferred_oversight_poll_ = true;
            return;
        case IDT_NETWORK:
            deferred_network_poll_ = true;
            return;
        case IDT_DEFERRED_RESUME:
            deferred_resume_poll_ = true;
            KillTimer(hwnd_, IDT_DEFERRED_RESUME);
            return;
        case IDT_SIDEBAR_ART:
            return;
        default:
            break;
        }
    }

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
            ctrl_.runStateConsistencyAudit(StateAuditTrigger::Transition);
            ctrl_.runOversight(false);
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
        std::wstring status = std::to_wstring(countTreeAgents(wf_.tree_agents)) + L" agents";
        if (alive > 0) {
            status += L"  " + std::to_wstring(alive) + L" active sessions";
        }
        setStatusText(1, status);
        std::wstring mcp = L"MCP: " + toWide(wf_.mcp_status) + L"  Trust: " + toWide(wf_.trust_status);
        setStatusText(2, mcp);
        ensureSummaryVisibleContent();
        unsigned long long now_tick = static_cast<unsigned long long>(GetTickCount64());
        if (wf_.last_restore_state_persist_tick == 0 ||
            now_tick <= wf_.last_restore_state_persist_tick ||
            now_tick - wf_.last_restore_state_persist_tick >=
                envUnsignedLongLongOrDefault(
                    "WIZARD_TEAM_APP_PERSIST_INTERVAL_MS",
                    kRestoreStatePersistIntervalMs)) {
            persistRestorableSessionState(false);
            wf_.last_restore_state_persist_tick = now_tick;
        }
        break;
    }
    case IDT_OVERSIGHT: {
        ctrl_.runOversight(false);
        maybeRunEranaAdvisoryPass();
        break;
    }
    case IDT_NETWORK:
        monitorConnectivityAndResume();
        ctrl_.recoverStalledAgents();
        ctrl_.runStateConsistencyAudit(StateAuditTrigger::Periodic);
        break;
    case IDT_DEFERRED_RESUME: {
        KillTimer(hwnd_, IDT_DEFERRED_RESUME);
        // Resume one agent per tick to keep the UI responsive.  If there are
        // more agents left, re-arm the timer for another 50ms tick.
        bool did_work = false;
        for (auto* proc : runtimeSessions()) {
            if (!proc) continue;
            std::string base_id = resolveAgentIdForProcess(proc->id);
            if (!wf_.pending_agent_resumes.contains(base_id) && !proc->isDone() &&
                !proc->hProcess && !proc->awaitingResponse()) {
                did_work = resumeRuntimeSession(proc->id);
                break;
            }
        }
        if (!did_work && !wf_.pending_agent_resumes.empty()) {
            // Resume one pending agent prompt per tick.
            auto it = wf_.pending_agent_resumes.begin();
            if (it != wf_.pending_agent_resumes.end() && it->second.automatic_retry) {
                std::string pending_agent_id = it->first;
                std::vector<std::string> single = { pending_agent_id };
                const TreeAgent* agent = findTreeAgent(wf_.tree_agents, pending_agent_id);
                std::wstring label = agent ? agent->label : displayNameForAgentId(pending_agent_id);
                std::string role = agent ? agent->role : "worker";
                std::string cwd = wf_.target_project_path.empty() ? "." : wf_.target_project_path;
                PendingResume pending = it->second;
                if (!trimCopy(pending.prompt).empty()) {
                    std::string process_id = ensureAgentSession(pending_agent_id, label, role, cwd);
                    if (!process_id.empty() && queueRuntimePrompt(process_id, pending.prompt, pending.tag)) {
                        ++wf_.token_metrics.total_agent_calls;
                        addChatLine(L"System",
                            L"Resuming " + label + L" after session restore.", kDimText);
                        wf_.pending_agent_resumes.erase(pending_agent_id);
                        did_work = true;
                    }
                }
            }
        }
        if (!did_work) {
            // All agents resumed.  Run deferred post-restore work.
            if (!wf_.target_project_path.empty() &&
                wf_.project_scan_status == "error" &&
                wf_.project_scan_error == "project scan timed out") {
                wf_.project_scan_retry_count = 0;
                startProjectScan("restored session");
            }
            ctrl_.runStateConsistencyAudit(StateAuditTrigger::Transition);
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

void AppWindow::flushDeferredUiWorkAfterMoveSize() {
    // Post deferred work back to the message queue instead of executing
    // synchronously.  This spreads the work across multiple message-loop
    // iterations so paint and input messages are processed in between,
    // keeping the UI responsive after a move/resize.
    if (deferred_automation_poll_) {
        deferred_automation_poll_ = false;
        PostMessage(hwnd_, WM_TIMER, IDT_AUTOMATION, 0);
    }
    if (deferred_output_poll_) {
        deferred_output_poll_ = false;
        PostMessage(hwnd_, WM_TIMER, IDT_OUTPUT_POLL, 0);
    }
    if (deferred_tree_refresh_) {
        deferred_tree_refresh_ = false;
        PostMessage(hwnd_, WM_TIMER, IDT_TREE_REFRESH, 0);
    }
    if (deferred_oversight_poll_) {
        deferred_oversight_poll_ = false;
        PostMessage(hwnd_, WM_TIMER, IDT_OVERSIGHT, 0);
    }
    if (deferred_network_poll_) {
        deferred_network_poll_ = false;
        PostMessage(hwnd_, WM_TIMER, IDT_NETWORK, 0);
    }
    if (deferred_resume_poll_) {
        deferred_resume_poll_ = false;
        PostMessage(hwnd_, WM_TIMER, IDT_DEFERRED_RESUME, 0);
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

void AppWindow::sendTerminalInputToSelectedAgent() {
    if (selected_terminal_agent_id_.empty()) {
        return;
    }
    std::wstring text = controlText(terminal_input_);
    if (text.empty()) {
        return;
    }
    SetWindowTextW(terminal_input_, L"");

    const TreeAgent* agent = findTreeAgent(wf_.tree_agents, selected_terminal_agent_id_);
    std::wstring label = agent ? agent->label : displayNameForAgentId(selected_terminal_agent_id_);
    bool plan_related = wf_.phase == Phase::Planning || (agent && agent->status == "planning");
    addChatLine(L"User", L"[To " + label + L"] " + text, kUserColor, plan_related);
    if (isResumeCommand(text)) {
        if (resumePendingAgentPrompts(L"User", false) > 0) {
            return;
        }
    }
    ctrl_.routePromptToAgent(selected_terminal_agent_id_, toUtf8(text), false,
        "manual-" + selected_terminal_agent_id_);
}

std::string AppWindow::nextTag(const std::string& prefix) {
    return ctrl_.nextTag(prefix);
}

std::string AppWindow::resolveAgentIdForProcess(const std::string& process_id) const {
    return ctrl_.resolveAgentIdForProcess(process_id);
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
    return ctrl_.hasPendingResume(agent_id);
}

std::vector<std::string> AppWindow::pendingReviewSubjectsForReviewer(const std::string& reviewer_id) const {
    return ctrl_.pendingReviewSubjectsForReviewer(reviewer_id);
}

std::string AppWindow::buildApprovalState(const std::string& agent_id) const {
    return ctrl_.buildApprovalState(agent_id);
}

bool AppWindow::completionReviewReachedLimit(const std::string& subject_id) const {
    return ctrl_.completionReviewReachedLimit(subject_id);
}

std::string AppWindow::derivedVisibleStatus(const std::string& agent_id) const {
    if (agent_id.empty()) {
        return "waiting";
    }
    if (hasPendingResume(agent_id)) {
        return "paused";
    }
    if (isEranaId(agent_id)) {
        const TreeAgent* agent = findTreeAgent(wf_.tree_agents, agent_id);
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
    if (wf_.completion_review_states.contains(agent_id) && !wf_.worker_finished.contains(agent_id)) {
        return "awaiting_review";
    }
    if (wf_.completion_review_states.contains(agent_id) &&
        wf_.worker_finished.contains(agent_id) && !wf_.worker_finished.at(agent_id)) {
        return "awaiting_review";
    }
    if (isPrimaryWorkerId(agent_id)) {
        if (!wf_.workers_launched) {
            return "waiting";
        }
        if (!pendingReviewSubjectsForReviewer(agent_id).empty()) {
            return "reviewing_subworkers";
        }
        auto state_it = wf_.worker_subplan_states.find(agent_id);
        if (wf_.worker_finished.contains(agent_id) && wf_.worker_finished.at(agent_id)) {
            return "done";
        }
        if (state_it != wf_.worker_subplan_states.end()) {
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
        if (wf_.completion_review_states.contains(agent_id) &&
            wf_.worker_finished.contains(agent_id) &&
            !wf_.worker_finished.at(agent_id)) {
            return "awaiting_review";
        }
        if (wf_.worker_finished.contains(agent_id) && wf_.worker_finished.at(agent_id)) {
            return "done";
        }
        return "working";
    }
    if (wf_.worker_finished.contains(agent_id) && wf_.worker_finished.at(agent_id)) {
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

    const TreeAgent* agent = findTreeAgent(wf_.tree_agents, agent_id);
    if (agent && (agent->status == "paused" || agent->status == "error")) {
        return true;
    }

    auto* proc = latestProcessForAgent(agent_id);
    if (proc && (proc->runDurationMs() >= kWorkerSoftRuntimeMs ||
                 proc->idleDurationMs() >= kWorkerIdleRuntimeMs)) {
        return true;
    }

    if (auto review_it = wf_.completion_review_states.find(agent_id);
        review_it != wf_.completion_review_states.end()) {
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

    if (wf_.phase == Phase::Execution && isPrimaryWorkerId(agent_id)) {
        auto finished_it = wf_.worker_finished.find(agent_id);
        bool is_finished = finished_it != wf_.worker_finished.end() && finished_it->second;
        auto state_it = wf_.worker_subplan_states.find(agent_id);
        if (state_it != wf_.worker_subplan_states.end() &&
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
    auto review_it = wf_.completion_review_states.find(agent_id);
    if (approval_state == "awaiting_primary_review" && review_it != wf_.completion_review_states.end()) {
        return "waiting for " + review_it->second.primary_reviewer + " to approve the completed result";
    }
    if (approval_state == "awaiting_secondary_review" && review_it != wf_.completion_review_states.end()) {
        return "waiting for " + review_it->second.secondary_reviewer + " to approve the completed result";
    }
    if (approval_state == "revision_requested") {
        return "review requested more concrete work before acceptance";
    }
    if (approval_state == "approved" &&
        wf_.worker_finished.contains(agent_id) &&
        wf_.worker_finished.at(agent_id)) {
        return "completed work was reviewed and approved";
    }

    if (isLeaderId(agent_id)) {
        switch (wf_.phase) {
        case Phase::Planning:
            if (agent_id == "erasmus") {
                return "drafting the current team plan";
            }
            return wf_.plan_review_pending
                ? "reviewing Erasmus's current plan before execution"
                : "waiting for the next planning step";
        case Phase::Execution:
            if (wf_.run_mode == TeamRunMode::Simple && agent_id == wf_.simple_execution_agent) {
                return "executing the task directly while the other leader supervises";
            }
            if (wf_.run_mode == TeamRunMode::Simple && agent_id == wf_.simple_supervisor_agent) {
                return "supervising the simple-mode executor";
            }
            return "supervising workers and reacting to incidents or follow-up changes";
        case Phase::Synthesis:
            return agent_id == synthesisAgentId()
                ? "combining the approved worker outputs into the final synthesis"
                : "supervising the synthesis pass";
        case Phase::Validation:
            if (wf_.run_mode == TeamRunMode::Simple && agent_id == wf_.simple_execution_agent) {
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
        auto state_it = wf_.worker_subplan_states.find(agent_id);
        if (state_it != wf_.worker_subplan_states.end()) {
            if (state_it->second.synthesis_started) {
                return "synthesizing approved subworker outputs for Erasmus";
            }
            if (state_it->second.subworkers_launched) {
                std::vector<std::string> unfinished;
                for (const auto& child_id : directChildAgentIds(agent_id)) {
                    if (!wf_.worker_finished.contains(child_id) || !wf_.worker_finished.at(child_id)) {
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
        if (wf_.last_completed_response.contains(agent_id) && approval_state != "approved") {
            return "waiting for " + parent_worker + " to approve the completed result";
        }
        return "executing the assigned task slice for " + parent_worker;
    }

    return wf_.worker_finished.contains(agent_id) && wf_.worker_finished.at(agent_id)
        ? "completed work was approved"
        : "executing the current task";
}

std::string AppWindow::buildAgentAttentionSummary(const std::string& agent_id) const {
    std::vector<std::string> notes;
    auto pending_it = wf_.pending_agent_resumes.find(agent_id);
    if (pending_it != wf_.pending_agent_resumes.end()) {
        const PendingResume& pending = pending_it->second;
        std::ostringstream note;
        note << "paused after a CLI exec failure";
        if (pending.wait_for_network && !wf_.network_available) {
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

    if (auto review_it = wf_.completion_review_states.find(agent_id);
        review_it != wf_.completion_review_states.end()) {
        auto finished_it = wf_.worker_finished.find(agent_id);
        bool is_finished = finished_it != wf_.worker_finished.end() && finished_it->second;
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

    if (wf_.phase == Phase::Execution && isPrimaryWorkerId(agent_id)) {
        auto state_it = wf_.worker_subplan_states.find(agent_id);
        if (state_it != wf_.worker_subplan_states.end()) {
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
    return ctrl_.directChildAgentIds(parent_id);
}

void AppWindow::markSupervisorDirty(const std::string& supervisor_id) {
    ctrl_.markSupervisorDirty(supervisor_id);
}

void AppWindow::markRelevantSupervisorsDirty(const std::string& agent_id) {
    ctrl_.markRelevantSupervisorsDirty(agent_id);
}

std::vector<std::string> AppWindow::teamChatDirectiveTargetIds() const {
    return ctrl_.teamChatDirectiveTargetIds();
}

std::vector<std::string> AppWindow::leaderExecutionWorkerIds() const {
    return ctrl_.leaderExecutionWorkerIds();
}

std::vector<std::string> AppWindow::executionSupervisorIds() const {
    return ctrl_.executionSupervisorIds();
}

std::vector<std::string> AppWindow::superviseeIds(const std::string& supervisor_id) const {
    return ctrl_.superviseeIds(supervisor_id);
}

std::string AppWindow::currentPhaseLabel() const {
    return ctrl_.currentPhaseLabel();
}

std::string AppWindow::leaderBaselineStatus(const std::string& leader_id) const {
    return ctrl_.leaderBaselineStatus(leader_id);
}

std::string AppWindow::synthesisAgentId() const {
    return ctrl_.synthesisAgentId();
}

std::string AppWindow::validationAgentId() const {
    return ctrl_.validationAgentId();
}

// buildFenrusPlanReviewPrompt — moved to team_prompt_builder.cpp

// buildPlanRecoveryPrompt, buildWorkerSubplanReviewPrompt, buildCompletionReviewPrompt,
// buildWorkerResultsSummary, buildFinalSynthesisPrompt, buildFinalValidationPrompt
// — moved to team_prompt_builder.cpp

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
    if (wf_.trust_status == "prompt_required") {
        return cli + " startup is blocked until project trust is approved.";
    }
    if (wf_.trust_status == "denied") {
        return cli + " startup is blocked because project trust was denied.";
    }
    if (wf_.trust_status == "write_failed") {
        return cli + " startup is blocked because Team App could not write the trusted project entry.";
    }
    if (wf_.mcp_status == "missing_codex" || wf_.mcp_status == "missing_claude") {
        return cli + " startup is blocked because the " + cli + " CLI was not found.";
    }
    if (wf_.mcp_status == "missing_bridge") {
        return cli + " startup is blocked because the MCP bridge was not found.";
    }
    if (wf_.mcp_status == "query_timeout" ||
        wf_.mcp_status == "repair_failed" ||
        wf_.mcp_status == "repair_timeout" ||
        wf_.mcp_status == "add_failed" ||
        wf_.mcp_status == "add_timeout") {
        if (!wf_.mcp_detail.empty()) {
            return cli + " startup is blocked because MCP setup failed: " + wf_.mcp_detail;
        }
        return cli + " startup is blocked because MCP setup failed.";
    }
    if (!wf_.mcp_detail.empty()) {
        return cli + " startup is blocked: " + wf_.mcp_detail;
    }
    return cli + " startup failed before the prompt could run.";
}

std::wstring AppWindow::codexStartupPauseMessage(const std::wstring& label) const {
    std::wstring cli = toWide(cliPresetLabel());
    std::wstring message = label + L" paused before " + cli + L" could start. ";
    if (wf_.trust_status == "prompt_required") {
        message += L"Project trust approval is still required.";
    } else if (wf_.trust_status == "denied") {
        message += L"Project trust was denied.";
    } else if (wf_.trust_status == "write_failed") {
        message += L"Team App could not write the trusted-project entry.";
    } else if (wf_.mcp_status == "missing_codex" || wf_.mcp_status == "missing_claude") {
        message += L"The " + cli + L" CLI was not found.";
    } else if (wf_.mcp_status == "missing_bridge") {
        message += L"The MCP bridge was not found.";
    } else if (wf_.mcp_status == "query_timeout" ||
               wf_.mcp_status == "repair_failed" ||
               wf_.mcp_status == "repair_timeout" ||
               wf_.mcp_status == "add_failed" ||
               wf_.mcp_status == "add_timeout") {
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
    if (auto it = wf_.pending_agent_resumes.find(agent_id); it != wf_.pending_agent_resumes.end()) {
        pending.resume_attempts = it->second.resume_attempts;
        pending.queued_tick = it->second.queued_tick;
    }
    wf_.pending_agent_resumes[agent_id] = std::move(pending);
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
    if (wf_.network_available &&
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
    if (automatic_only && !wf_.network_available) {
        return 0;
    }

    unsigned long long now_tick = static_cast<unsigned long long>(GetTickCount64());
    std::vector<std::string> resumable_ids;
    for (const auto& [agent_id, pending] : wf_.pending_agent_resumes) {
        if (!automatic_only) {
            resumable_ids.push_back(agent_id);
            continue;
        }
        if (!pending.automatic_retry) {
            continue;
        }
        if (pending.wait_for_network && !wf_.network_available) {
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
        auto it = wf_.pending_agent_resumes.find(agent_id);
        if (it == wf_.pending_agent_resumes.end()) {
            continue;
        }
        if (completionReviewReachedLimit(agent_id)) {
            wf_.pending_agent_resumes.erase(agent_id);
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

        const TreeAgent* agent = findTreeAgent(wf_.tree_agents, agent_id);
        std::wstring label = agent ? agent->label : displayNameForAgentId(agent_id);
        std::string role = agent ? agent->role : "worker";
        std::string cwd = wf_.target_project_path.empty() ? "." : wf_.target_project_path;
        std::string process_id = ensureAgentSession(agent_id, label, role, cwd);
        if (process_id.empty()) {
            if (automatic_only) {
                it->second.resume_attempts += 1;
                it->second.wait_for_network = !wf_.network_available;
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
                it->second.wait_for_network = !wf_.network_available;
                it->second.next_retry_tick =
                    now_tick + automaticResumeRetryDelayMs(it->second.resume_attempts);
                updateAgentStatus(agent_id, "paused");
            } else {
                preserveCodexPromptForRetry(agent_id, label, pending.prompt, pending.tag);
            }
            continue;
        }

        ++wf_.token_metrics.total_agent_calls;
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
            auto state_it = wf_.worker_subplan_states.find(agent_id);
            if (state_it != wf_.worker_subplan_states.end()) {
                if (wf_.worker_finished[agent_id]) {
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

        wf_.pending_agent_resumes.erase(agent_id);
        ++resumed;
    }
    return resumed;
}

void AppWindow::monitorConnectivityAndResume() {
    // Only probe when there's a reason to: either we think the network is down,
    // or there are agents waiting for connectivity.  When the network is healthy
    // and nothing is waiting, skip the (expensive) HTTP probe entirely.
    bool have_waiting_resumes = false;
    for (const auto& [id, pending] : wf_.pending_agent_resumes) {
        if (pending.wait_for_network) {
            have_waiting_resumes = true;
            break;
        }
    }
    if (wf_.network_available && !have_waiting_resumes) {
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

// maybeRecoverStalledAgents — moved to TeamWorkflowController::recoverStalledAgents (Step 5g)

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

// buildLeaderSupervisionProgressMarker — moved to TeamWorkflowController (Step 5g)


std::string AppWindow::buildOversightPromptFor(const std::string& supervisor_id) const {
    std::vector<std::string> children = superviseeIds(supervisor_id);
    std::ostringstream prompt;
    prompt
        << "You are " << promptIdentityForAgent(supervisor_id) << " supervising a live Wizard Team App run.\n"
        << "Current phase: " << currentPhaseLabel() << ".\n"
        << strictSupervisionRules() << "\n";

    if (wf_.phase == Phase::Execution) {
        if (isLeaderId(supervisor_id)) {
            if (wf_.run_mode == TeamRunMode::Simple) {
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
                const TreeAgent* peer_agent = findTreeAgent(wf_.tree_agents, peer_id);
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
            if (auto it = wf_.worker_subplan_states.find(supervisor_id); it != wf_.worker_subplan_states.end()) {
                prompt << "Your assignment from Erasmus:\n" << it->second.assignment << "\n\n";
                prompt << "Your approved sub-plan:\n" << it->second.plan << "\n\n";
            }
        }

        prompt << "Original task:\n" << wf_.current_task_utf8 << "\n\n";
        prompt << "Current supervisee state:\n";
        for (const auto& child_id : children) {
            auto* proc = latestProcessForAgent(child_id);
            unsigned long long run_ms = proc ? proc->runDurationMs() : 0;
            unsigned long long idle_ms = proc ? proc->idleDurationMs() : 0;
            bool done = wf_.worker_finished.contains(child_id) && wf_.worker_finished.at(child_id);
            const TreeAgent* child = findTreeAgent(wf_.tree_agents, child_id);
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
            auto retry_it = wf_.worker_redirects_without_progress.find(child_id);
            int retries = retry_it == wf_.worker_redirects_without_progress.end() ? 0 : retry_it->second;
            prompt << "redirects_without_progress: " << retries << "\n";
            prompt << "attention: " << buildAgentAttentionSummary(child_id) << "\n";
            if (isPrimaryWorkerId(child_id)) {
                if (auto state_it = wf_.worker_subplan_states.find(child_id); state_it != wf_.worker_subplan_states.end()) {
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
    const TreeAgent* peer_agent = findTreeAgent(wf_.tree_agents, peer_id);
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
        << "Original task:\n" << wf_.current_task_utf8 << "\n\n"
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
    if (!wf_.erana_enabled) return;
    if (trimCopy(wf_.current_task_utf8).empty()) {
        return;
    }
    std::string context;
    if (!trimCopy(wf_.target_project_path).empty()) {
        context += "Target project path:\n" + wf_.target_project_path;
    }
    if (!trimCopy(wf_.project_summary).empty()) {
        if (!context.empty()) {
            context += "\n\n";
        }
        context += "Known project summary:\n" + wf_.project_summary;
    }
    maybeRequestEranaCommentary(
        "warmup-task",
        "Initial task warm-up before Erasmus plans",
        wf_.current_task_utf8,
        context);
}

void AppWindow::dispatchInitialErasmusPlanIfReady(bool force) {
    if (!wf_.initial_erasmus_plan_pending || trimCopy(wf_.pending_initial_erasmus_plan_prompt).empty()) {
        return;
    }

    const TreeAgent* erana_agent = findTreeAgent(wf_.tree_agents, kEranaId);
    bool erana_unavailable = erana_agent && erana_agent->status == "unavailable";
    bool has_task_advice = wf_.erana_advice_by_scope.contains("task");
    unsigned long long now_tick = static_cast<unsigned long long>(GetTickCount64());
    if (!force && !has_task_advice && !erana_unavailable && wf_.initial_erana_warmup_deadline_tick != 0) {
        if (now_tick <= wf_.initial_erana_warmup_deadline_tick) {
            return;
        }
    }

    std::string prompt = wf_.pending_initial_erasmus_plan_prompt +
        team_app::buildOptionalEranaAdvisory(wf_, { "task", "plan" });
    wf_.pending_initial_erasmus_plan_prompt.clear();
    wf_.initial_erasmus_plan_pending = false;
    wf_.initial_erana_warmup_deadline_tick = 0;
    ctrl_.routePromptToAgent("erasmus", prompt, false, "erasmus-plan");
}

// buildOptionalEranaAdvisory — moved to team_prompt_builder.cpp

void AppWindow::maybeRequestEranaCommentary(const std::string& stage_tag,
                                            const std::string& subject_label,
                                            const std::string& plan_text,
                                            const std::string& extra_context) {
    if (!wf_.erana_enabled) return;
    if (trimCopy(plan_text).empty()) {
        return;
    }
    const TreeAgent* EranaAgent = findTreeAgent(wf_.tree_agents, kEranaId);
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
        << "Original task:\n" << wf_.current_task_utf8 << "\n\n"
        << "Stage label:\n" << subject_label << "\n\n"
        << "Stage artifact text:\n" << plan_text;
    if (!trimCopy(extra_context).empty()) {
        prompt << "\n\nSupporting context:\n" << extra_context;
    }
    ctrl_.routePromptToAgent(kEranaId, prompt.str(), false, "Erana-comment-" + stage_tag);
}

bool AppWindow::maybeRunEranaAdvisoryPass() {
    if (!wf_.erana_enabled) return false;
    if (wf_.run_mode != TeamRunMode::Full || wf_.phase != Phase::Execution) {
        return false;
    }
    const TreeAgent* EranaAgent = findTreeAgent(wf_.tree_agents, kEranaId);
    if (!EranaAgent) {
        return false;
    }
    if (auto* proc = latestProcessForAgent(kEranaId); proc && proc->awaitingResponse()) {
        return false;
    }

    unsigned long long now_tick = static_cast<unsigned long long>(GetTickCount64());
    const unsigned long long interval_ms =
        envUnsignedLongLongOrDefault("WIZARD_TEAM_APP_ERANA_PERIODIC_MS", 600000ULL);
    if (wf_.last_erana_periodic_comment_tick != 0 &&
        now_tick > wf_.last_erana_periodic_comment_tick &&
        now_tick - wf_.last_erana_periodic_comment_tick < interval_ms) {
        return false;
    }

    for (int worker_index = 1; worker_index <= kWorkerCount; ++worker_index) {
        std::string worker_id = "worker-" + std::to_string(worker_index);
        for (int subworker_index = 1; subworker_index <= 3; ++subworker_index) {
            std::string subworker_id = worker_id + "-subworker-" + std::to_string(subworker_index);
            if (wf_.worker_finished[subworker_id]) {
                continue;
            }
            std::string transcript = tailExcerpt(buildAgentTranscript(subworker_id), 1600);
            if (trimCopy(transcript).empty()) {
                continue;
            }
            auto plan_it = wf_.worker_subplan_states.find(worker_id);
            std::string assignment =
                plan_it == wf_.worker_subplan_states.end() ? std::string{} : extractSubworkerSection(plan_it->second.plan, subworker_index);
            maybeRequestEranaCommentary(
                "periodic-" + subworker_id,
                promptIdentityForAgent(subworker_id) + " active work",
                transcript,
                "This is a sparse periodic advisory glance at an active subworker. Offer only optional optimization, code-quality, or verification suggestions.\n\nAssigned slice:\n" + assignment);
            wf_.last_erana_periodic_comment_tick = now_tick;
            return true;
        }
    }
    return false;
}

// maybeRunOversight, applySupervisorDirectives — moved to TeamWorkflowController (Step 5f).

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
    if (auto it = wf_.leader_transcript_size_at_note.find(leader_id); it != wf_.leader_transcript_size_at_note.end()) {
        last_size = it->second;
    }

    bool made_meaningful_progress =
        transcript_size >= last_size + kMeaningfulSupervisorProgressBytes;
    bool note_changed = wf_.leader_last_peer_note[leader_id] != normalized_note;
    if (!made_meaningful_progress && !note_changed) {
        return false;
    }

    std::string peer_prompt =
        "Peer supervision note from " + promptIdentityForAgent(leader_id) + " inside Wizard Team App.\n\n"
        "Do not stop your current work. Adjust your next step to account for this note if it is valid:\n" +
        *note + "\n\n"
        "Current phase: " + currentPhaseLabel() + "\n"
        "Original task:\n" + wf_.current_task_utf8 +
        "\n\nAcknowledge the note briefly, then continue the work appropriate for your current phase.";

    ctrl_.routePromptToAgent(target_id, peer_prompt, false,
        "leader-note-" + leader_id + "-to-" + target_id);
    wf_.leader_transcript_size_at_note[leader_id] = transcript_size;
    wf_.leader_last_peer_note[leader_id] = normalized_note;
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
        ++wf_.token_metrics.interactive_sessions;
    }
    return process_id;
}

bool AppWindow::dispatchPromptToRuntime(const std::string& agent_id,
                                        const std::string& prompt,
                                        const std::string& tag,
                                        const std::string& role,
                                        const std::string& cwd,
                                        bool fresh_context,
                                        bool prioritize) {
    const TreeAgent* agent = findTreeAgent(wf_.tree_agents, agent_id);
    std::wstring label = agent ? agent->label : displayNameForAgentId(agent_id);
    LaunchProfile profile = profileForAgent(agent_id);

    if (usesInteractiveAgentSession(profile)) {
        std::string process_id = ensureAgentSession(agent_id, label, role, cwd);
        if (process_id.empty()) {
            return false;
        }
        bool resume_context = !fresh_context;
        if (!queueRuntimePrompt(process_id, prompt, tag, resume_context, prioritize)) {
            return false;
        }
    } else {
        std::string proc_id = agent_id + "-" + tag;
        wf_.legacy_prompt_tags[proc_id] = tag;
        wf_.legacy_prompt_agents[proc_id] = agent_id;
        wf_.legacy_prompt_bodies[proc_id] = prompt;
        spawnRuntimeSession(proc_id, role, label, profile, wrapPromptForMarkers(prompt, tag), cwd);
    }
    return true;
}

void AppWindow::onTerminalAgentRouted(const std::string& agent_id) {
    if (selected_terminal_agent_id_.empty()) {
        selected_terminal_agent_id_ = agent_id;
    }
    syncTerminalTabs();
    updateTerminalSelection();
}
void AppWindow::spawnWorkers(const std::string& erasmusPlan) {
    ctrl_.spawnWorkers(erasmusPlan);
}

void AppWindow::launchWorkerPlanning(const std::string& worker_id) {
    ctrl_.launchWorkerPlanning(worker_id);
}

void AppWindow::startWorkerSubplanReview(const std::string& worker_id) {
    ctrl_.startWorkerSubplanReview(worker_id);
}

void AppWindow::startCompletionReview(const std::string& subject_id) {
    ctrl_.startCompletionReview(subject_id);
}

bool AppWindow::areAllSubworkersDone(const std::string& worker_id) const {
    return ctrl_.areAllSubworkersDone(worker_id);
}

void AppWindow::onSubworkersDone(const std::string& worker_id) {
    ctrl_.onSubworkersDone(worker_id);
}

void AppWindow::onWorkersDone() {
    ctrl_.onWorkersDone();
}

bool AppWindow::demoteToExecutionPhase(const std::string& reason, const std::wstring& message) {
    return ctrl_.demoteToExecutionPhase(reason, team_app::toUtf8(message));
}

void AppWindow::onSynthesisDone(const std::string& synthesis) {
    ctrl_.onSynthesisDone(synthesis);
}

void AppWindow::updateAgentStatus(const std::string& idPrefix, const std::string& newStatus) {
    ctrl_.updateAgentStatus(idPrefix, newStatus);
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
    proc->clearFailedRun();
    terminal_view_.invalidate();

    // Delegate all tag-based dispatch to the platform-neutral controller.
    ctrl_.handleCompletedPrompt(base_id, prompt.tag, prompt.response);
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
        if (proc->status == AgentStatus::Error && wf_.phase != Phase::Complete) {
            std::wstring label = proc->label.empty() ? displayNameForAgentId(base_id) : proc->label;
            bool online_now = applyNetworkProbeResult(
                wf_.network_available,
                probeNetworkAvailability(),
                wf_.network_probe_failures);
            unsigned long long now_tick = static_cast<unsigned long long>(GetTickCount64());
            wf_.network_available = online_now;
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
                wf_.pending_agent_resumes[base_id] = pending;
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
        auto tag_it = wf_.legacy_prompt_tags.find(proc->id);
        if (tag_it != wf_.legacy_prompt_tags.end()) {
            std::string legacy_proc_id = proc->id;
            std::string tag = tag_it->second;
            std::string agent_id_for_proc;
            auto agent_it = wf_.legacy_prompt_agents.find(proc->id);
            if (agent_it != wf_.legacy_prompt_agents.end()) {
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
                if (!agent_id_for_proc.empty() && wf_.phase != Phase::Complete) {
                    unsigned long long now_tick = static_cast<unsigned long long>(GetTickCount64());
                    PendingResume pending{
                        .prompt = wf_.legacy_prompt_bodies[proc->id],
                        .tag = tag,
                        .detail = detail,
                        .wait_for_network = !wf_.network_available,
                        .automatic_retry = false,
                        .resume_attempts = 0,
                        .queued_tick = now_tick,
                        .next_retry_tick = 0,
                    };
                    wf_.pending_agent_resumes[agent_id_for_proc] = pending;
                    updateAgentStatus(agent_id_for_proc, "paused");
                    markRelevantSupervisorsDirty(agent_id_for_proc);
                }
                wf_.legacy_prompt_tags.erase(legacy_proc_id);
                wf_.legacy_prompt_agents.erase(legacy_proc_id);
                wf_.legacy_prompt_bodies.erase(legacy_proc_id);
                return;
            }

            std::string response = output;
            if (auto tagged = extractTaggedText(output, tag)) {
                response = *tagged;
            }
            handleCompletedPrompt(legacy_proc_id, CompletedPrompt{ tag, response });
            wf_.legacy_prompt_tags.erase(legacy_proc_id);
            wf_.legacy_prompt_agents.erase(legacy_proc_id);
            wf_.legacy_prompt_bodies.erase(legacy_proc_id);
            return;
        }
    }

    if (proc->backend == SessionBackend::ConPty && wf_.phase != Phase::Complete && proc->status == AgentStatus::Error) {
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
    std::filesystem::path exe_path = std::filesystem::path(repo_root) / "build" / "wizard_team_app.exe";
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
    std::string agent_id = wf_.simple_execution_agent.empty() ? "erasmus" : wf_.simple_execution_agent;
    ctrl_.routePromptToAgent(agent_id, prompt, true, "build-failure-investigation");
}

void AppWindow::launchSimpleExecution() {
    ctrl_.launchSimpleExecution();
}

void AppWindow::onSimpleExecutionDone(const std::string& executor_id, const std::string& result) {
    ctrl_.onSimpleExecutionDone(executor_id, result);
}

void AppWindow::onGoClicked(const std::wstring& taskOverride) {
    abandonProjectScanThread();

    std::wstring task = taskOverride.empty() ? controlText(prompt_edit_) : taskOverride;
    if (task.empty()) {
        return;
    }
    SetWindowTextW(prompt_edit_, L"");

    if (taskOverride.empty()) {
        std::lock_guard lock(chat_mutex_);
        current_session_chat_start_index_ = wf_.chat_lines.size();
    }

    wf_.current_task_utf8 = toUtf8(task);
    sidebar_art_frame_ = 0;
    wf_.target_project_path = detectProjectPath(wf_.current_task_utf8);
    wf_.session_title = deriveSessionTitle(wf_.current_task_utf8, wf_.target_project_path);
    refreshSessionTitleUi();
    wf_.project_scan_retry_count = 0;
    wf_.retry_project_scan_after_trust_approval = false;
    wf_.erasmus_plan.clear();
    wf_.erasmus_history.clear();
    wf_.fenrus_history.clear();
    wf_.project_scan_status = wf_.target_project_path.empty() ? "idle" : "running";
    wf_.project_scan_error.clear();
    wf_.project_summary.clear();
    wf_.synthesis_result.clear();
    wf_.validation_result.clear();
    wf_.worker_finished.clear();
    wf_.worker_subplan_states.clear();
    wf_.completion_review_states.clear();
    wf_.last_completed_response.clear();
    selected_agent_id_.clear();
    selected_terminal_agent_id_.clear();
    terminal_tab_order_.clear();
    wf_.last_restore_state_persist_tick = 0;
    clearRich(summary_text_);
    richAppend(summary_text_, L"SUMMARY\r\n", kAccent, true);
    richAppend(summary_text_, L"Waiting for the current team run to finish.\r\n", kDimText, false);
    finishRich(summary_text_);
    renderSelectedTerminalReadable();
    wf_.legacy_prompt_tags.clear();
    wf_.legacy_prompt_agents.clear();
    wf_.legacy_prompt_bodies.clear();
    wf_.pending_agent_resumes.clear();
    wf_.agent_last_stall_recovery_tick.clear();
    wf_.agent_stall_output_size.clear();
    wf_.agent_stall_recovery_count.clear();
    wf_.agent_stall_recovery_scope.clear();
    wf_.agent_stall_progress_marker.clear();
    wf_.supervisor_dirty_since_tick.clear();
    wf_.erana_advice_by_scope.clear();
    wf_.subworker_escalation_count.clear();
    wf_.subworker_assigned_complexity.clear();
    wf_.deferred_follow_up_notes.clear();
    wf_.last_erana_periodic_comment_tick = 0;
    wf_.initial_erana_warmup_deadline_tick = 0;
    wf_.initial_erasmus_plan_pending = false;
    wf_.pending_initial_erasmus_plan_prompt.clear();
    wf_.workers_done = 0;
    wf_.workers_errored = 0;
    wf_.workers_launched = false;
    wf_.oversight_round = 0;
    wf_.review_round = 0;
    wf_.plan_recovery_attempts = 0;
    wf_.simple_execution_agent.clear();
    wf_.simple_supervisor_agent.clear();
    wf_.synthesis_agent_id = "erasmus";
    wf_.validation_agent_id = "fenrus";
    wf_.cli_preset_label = cliPresetLabel();
    setPhase(Phase::Planning, "task_started");
    wf_.plan_review_pending = false;
    wf_.leader_transcript_size_at_note.clear();
    wf_.leader_last_peer_note.clear();

    wf_.run_mode = teamRunModeFromComboIndex(ComboBox_GetCurSel(team_mode_combo_));
    default_profile_ = buildProfileFromToolbar(false);

    wf_.tree_agents.clear();
    TreeAgent erasmus{ "erasmus", L"Erasmus", "leader", "planning", {} };
    if (wf_.run_mode == TeamRunMode::Full) {
        erasmus.children.push_back({ "worker-1", L"Worker 1", "worker", "waiting", {} });
        erasmus.children.push_back({ "worker-2", L"Worker 2", "worker", "waiting", {} });
        erasmus.children.push_back({ "worker-3", L"Worker 3", "worker", "waiting", {} });
    }
    wf_.tree_agents.push_back(std::move(erasmus));
    wf_.tree_agents.push_back({ "fenrus", L"Fenrus", "leader", "waiting", {} });
    if (wf_.erana_enabled) {
        wf_.tree_agents.push_back({ kEranaId, L"Erana", "overseer", "waiting", {} });
    }

    selected_agent_id_ = "erasmus";
    selected_terminal_agent_id_ = "erasmus";
    refreshTree();
    syncTerminalTabs();
    updateTerminalSelection();

    addChatLine(L"System", L"Creating team for: " + task, kDimText, true);
    if (wf_.erana_enabled) {
        addChatLine(L"System", L"Erana will add optional Gemini commentary on planning and review stages when available.", kDimText, true);
    }
    if (!wf_.target_project_path.empty()) {
        addChatLine(L"System", L"Target project: " + toWide(wf_.target_project_path), kDimText, true);
        startProjectScan();
    }
    appendRunLogEvent("task_started",
        "project=" + (wf_.target_project_path.empty() ? std::string("<none>") : wf_.target_project_path) +
        " | prompt_chars=" + std::to_string(wf_.current_task_utf8.size()));

    std::string project_note;
    if (!wf_.target_project_path.empty()) {
        project_note =
            "\n\nProject path: " + wf_.target_project_path +
            "\nWork inside this directory. Use relative file paths from there.";
    }

    std::string erasmus_prompt;
    if (wf_.run_mode == TeamRunMode::Simple) {
        erasmus_prompt =
            "You are Wizard Erasmus, working with Fenrus in Team App simple mode. "
            "Create a concrete plan for the task without splitting it into worker or subworker assignments. "
            "Do not divide the plan for future delegation. Keep it directly actionable for one executor to carry out. "
            "Timebox reconnaissance aggressively: inspect only the minimum needed to produce a safe, workable plan in this response. "
            "Do not ask for permission; proceed directly. "
            "This is the planning stage only: do not execute the task yet and do not claim the work is already complete.\n\n"
            "Task:\n" + wf_.current_task_utf8 + project_note;
    } else {
        erasmus_prompt =
            "You are Wizard Erasmus, leading a small software team in Team App. "
            "Create a concrete plan and break it into exactly three non-overlapping worker assignments. "
            "Use headings for Worker 1, Worker 2, and Worker 3. "
            "Timebox reconnaissance aggressively: inspect only the minimum needed to split the work safely, then produce the first workable plan in this response. "
            "Do not keep exploring once you can name the three workstreams; push deeper investigation into the workers. "
            "Do not ask for permission; proceed directly. "
            "This is the planning stage only: do not execute the task yet and do not claim the work is already complete.\n\n"
            "Task:\n" + wf_.current_task_utf8 + project_note;
    }

    addChatLine(L"System", L"Erasmus is creating the initial plan.", kDimText, true);
    setStatusText(0, L"Planning phase");
    requestEranaWarmup();
    wf_.pending_initial_erasmus_plan_prompt = std::move(erasmus_prompt);
    wf_.initial_erasmus_plan_pending = true;
    wf_.initial_erana_warmup_deadline_tick =
        static_cast<unsigned long long>(GetTickCount64()) +
        envUnsignedLongLongOrDefault("WIZARD_TEAM_APP_ERANA_WARMUP_WAIT_MS", 1000ULL);
    dispatchInitialErasmusPlanIfReady(false);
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
    wf_.session_id =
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
            std::filesystem::u8path(wf_.session_id);
    }
    if (run_artifact_dir_.empty()) {
        run_artifact_dir_ = defaultRunArtifactRoot() / std::filesystem::u8path(wf_.session_id);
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
        {"shutdown_reason", wf_.shutdown_reason},
        {"session_title", wf_.session_title}
    };
    if (!detail.empty()) {
        payload["detail"] = detail;
    }
    appendFile(run_log_path_, payload.dump());
}

void AppWindow::cleanupAutomationArtifactsOnExit() {
    const bool keep_for_debug =
        keep_automation_artifacts_ ||
        wf_.had_agent_errors ||
        !wf_.pending_agent_resumes.empty() ||
        (wf_.phase != Phase::Idle && wf_.phase != Phase::Complete) ||
        (wf_.shutdown_reason != "wm_close" && wf_.shutdown_reason != "destroy");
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
    ctrl_.setPhase(phase, reason);
}

void AppWindow::noteShutdownReason(const std::string& reason) {
    ctrl_.noteShutdownReason(reason);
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
        ctrl_.runOversight(true);
        return true;
    }
    else if (key == "health_check" || key == "trigger_health_check") {
        monitorConnectivityAndResume();
        ctrl_.recoverStalledAgents();
        ctrl_.runStateConsistencyAudit(StateAuditTrigger::Periodic);
        return true;
    }
    else if (key == "flush_snapshot") {
        persistRestorableSessionState(false);
        return true;
    }
    else if (key == "restore_latest_session") {
        refreshRecentRestoreEntries();
        if (wf_.recent_restore_entries.empty()) {
            error = "no recent sessions";
            return false;
        }
        return restoreSessionFromPath(wf_.recent_restore_entries.front().state_path, false);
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
                    for (const auto& line : wf_.chat_lines) {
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
                append_terminals(wf_.tree_agents);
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
            for (const auto& line : wf_.chat_lines) {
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
            if (automation_trust_decision_.value_or(false) && !wf_.pending_trust_project.empty()) {
                ensureProjectTrust(wf_.pending_trust_project);
            }
            resp["status"] = "ok";
            resp["trust_status"] = wf_.trust_status;
            resp["pending_trust_project"] = wf_.pending_trust_project;
        } else if (name == "request_project_trust") {
            resp["status"] = ensureProjectTrust(cmd.value("cwd", ".")) ? "ok" : "blocked";
            resp["trust_status"] = wf_.trust_status;
            resp["pending_trust_project"] = wf_.pending_trust_project;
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
    snap["team_mode"] = wf_.run_mode == TeamRunMode::Simple ? "simple" : "full";
    snap["agents"] = countTreeAgents(wf_.tree_agents);
    snap["chat_lines"] = wf_.chat_lines.size();
    snap["prompt"] = toUtf8(controlText(prompt_edit_));
    snap["task"] = wf_.current_task_utf8;
    snap["project_scan_status"] = wf_.project_scan_status;
    snap["project_scan_error"] = wf_.project_scan_error;
    snap["project_summary"] = wf_.project_summary;
    snap["session_title"] = wf_.session_title;
    snap["window_title"] = toUtf8(controlText(hwnd_));
    snap["team_plan_path"] = teamPlanPath().u8string();
    snap["selected_agent"] = selected_agent_id_;
    snap["selected_terminal_id"] = selected_terminal_agent_id_;
    snap["terminal_tab_count"] = terminal_tab_order_.size();
    snap["terminal_mode"] = "readable";
    snap["terminal_show_low_signal"] = terminal_show_low_signal_;
    snap["mcp_status"] = wf_.mcp_status;
    snap["mcp_detail"] = wf_.mcp_detail;
    snap["trust_status"] = wf_.trust_status;
    snap["pending_trust_project"] = wf_.pending_trust_project;
    snap["headless_prompts"] = headless_prompts_;
    snap["background_launch_mode"] = background_launch_mode_;
    snap["network_available"] = wf_.network_available;
    snap["pending_resumes"] = wf_.pending_agent_resumes.size();
    snap["simple_execution_agent"] = wf_.simple_execution_agent;
    snap["simple_supervisor_agent"] = wf_.simple_supervisor_agent;
    json pending_resume_agents = json::array();
    for (const auto& [agent_id, pending] : wf_.pending_agent_resumes) {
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
    snap["session_id"] = wf_.session_id;
    snap["shutdown_reason"] = wf_.shutdown_reason;
    snap["shutdown_state"] = "running";
    snap["default_provider"] = launchPresetName(default_profile_.preset);
    snap["fenrus_launcher_selection"] = fenrus_launcher_override_
        ? launchPresetName(*fenrus_launcher_override_)
        : "default";
    snap["fenrus_launcher_follows_shared_profile"] = fenrus_launcher_sync_with_shared_profile_;
    snap["codex_cli_available"] = codexCliAvailable();
    snap["codex_cli_path"] = resolveCodexCliPath();
    snap["open_incident_count"] = ctrl_.countOpenStateAuditIssues();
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
                } else if (wf_.pending_agent_resumes.contains(agent.id)) {
                    protocol_states[agent.id] = "paused";
                } else {
                    protocol_states[agent.id] = "idle";
                }
                waiting_for_server[agent.id] = proc->waitingForServerReply();
                server_wait_ms[agent.id] = proc->serverWaitDurationMs();
            } else {
                session_profiles[agent.id] = nullptr;
                protocol_states[agent.id] = wf_.pending_agent_resumes.contains(agent.id) ? "paused" : "idle";
                waiting_for_server[agent.id] = false;
                server_wait_ms[agent.id] = 0;
            }
            for (const auto& child : agent.children) {
                children[agent.id].push_back(child.id);
            }
            append(agent.children);
        }
    };
    append(wf_.tree_agents);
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
    for (const auto& entry : wf_.recent_restore_entries) {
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
        {"total_agent_calls", wf_.token_metrics.total_agent_calls},
        {"preprocessed_calls", wf_.token_metrics.preprocessed_calls},
        {"local_llm_calls", wf_.token_metrics.local_llm_calls},
        {"fallback_count", wf_.token_metrics.fallback_count},
        {"estimated_tokens_saved", wf_.token_metrics.estimated_tokens_saved},
        {"interactive_sessions", wf_.token_metrics.interactive_sessions},
        {"subworker_light_model_launches", wf_.token_metrics.subworker_light_model_launches},
        {"subworker_strong_model_launches", wf_.token_metrics.subworker_strong_model_launches},
        {"subworker_escalations", wf_.token_metrics.subworker_escalations},
    };
    json completion_reviews = json::object();
    for (const auto& [agent_id, review] : wf_.completion_review_states) {
        completion_reviews[agent_id] = completionReviewStateToJson(review);
    }
    snap["completion_review_states"] = completion_reviews;
    return snap.dump();
}

void AppWindow::refreshRecentRestoreEntries() {
    wf_.recent_restore_entries.clear();
    wf_.recent_restore_entries_refresh_tick = static_cast<unsigned long long>(GetTickCount64());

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
                if (entry.saved_at > wf_.recent_restore_entries[it->second].saved_at) {
                    wf_.recent_restore_entries[it->second] = std::move(entry);
                }
                return;
            }
        }
        size_t index = wf_.recent_restore_entries.size();
        wf_.recent_restore_entries.push_back(std::move(entry));
        if (!wf_.recent_restore_entries.back().session_id.empty()) {
            seen_sessions[wf_.recent_restore_entries.back().session_id] = index;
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

    if (!index_loaded && wf_.recent_restore_entries.empty() && !recent_restore_fallback_scanned_) {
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

    std::sort(wf_.recent_restore_entries.begin(), wf_.recent_restore_entries.end(),
        [](const RecentRestoreEntry& lhs, const RecentRestoreEntry& rhs) {
            return lhs.saved_at > rhs.saved_at;
        });
    if (wf_.recent_restore_entries.size() > kMaxRecentRestoreSessions) {
        wf_.recent_restore_entries.resize(kMaxRecentRestoreSessions);
    }
}

void AppWindow::showRecentRestoreMenu() {
    constexpr unsigned long long kRestoreEntryCacheMs = 5000;
    unsigned long long now = static_cast<unsigned long long>(GetTickCount64());
    if (wf_.recent_restore_entries.empty() ||
        wf_.recent_restore_entries_refresh_tick == 0 ||
        now < wf_.recent_restore_entries_refresh_tick ||
        now - wf_.recent_restore_entries_refresh_tick >= kRestoreEntryCacheMs) {
        refreshRecentRestoreEntries();
    }

    HMENU menu = CreatePopupMenu();
    if (!menu) {
        return;
    }

    if (wf_.recent_restore_entries.empty()) {
        AppendMenuW(menu, MF_GRAYED | MF_STRING, IDM_RECENT_RESTORE_BASE, L"No recent sessions");
    } else {
        for (size_t i = 0; i < wf_.recent_restore_entries.size() && i < kMaxRecentRestoreSessions; ++i) {
            const auto& entry = wf_.recent_restore_entries[i];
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

    const bool has_meaningful_state = !wf_.current_task_utf8.empty() || !wf_.tree_agents.empty();
    if (!has_meaningful_state) {
        std::error_code ec;
        std::filesystem::remove(restore_state_path_, ec);
        json entries = load_recent_index();
        json kept = json::array();
        for (const auto& item : entries) {
            if (item.value("session_id", std::string{}) == wf_.session_id) {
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
        {"session_id", wf_.session_id},
        {"session_pid", static_cast<unsigned int>(GetCurrentProcessId())},
        {"saved_at", timestampForFilename()},
        {"shutdown_state", shutdown_snapshot ? "clean" : "running"},
        {"shutdown_snapshot", shutdown_snapshot},
        {"shutdown_reason", wf_.shutdown_reason},
        {"phase", currentPhaseLabel()},
        {"team_mode", wf_.run_mode == TeamRunMode::Simple ? "simple" : "full"},
        {"current_task", wf_.current_task_utf8},
        {"session_title", wf_.session_title},
        {"target_project_path", wf_.target_project_path},
        {"prompt_edit", toUtf8(controlText(prompt_edit_))},
        {"chat_input", toUtf8(controlText(chat_input_))},
        {"terminal_input", toUtf8(controlText(terminal_input_))},
        {"current_tab", current_tab_},
        {"current_session_chat_start_index", current_session_chat_start_index_},
        {"selected_agent_id", selected_agent_id_},
        {"selected_terminal_agent_id", selected_terminal_agent_id_},
        {"terminal_show_low_signal", terminal_show_low_signal_},
        {"workers_launched", wf_.workers_launched},
        {"review_round", wf_.review_round},
        {"plan_recovery_attempts", wf_.plan_recovery_attempts},
        {"oversight_round", wf_.oversight_round},
        {"workers_done", wf_.workers_done},
        {"workers_errored", wf_.workers_errored},
        {"plan_review_pending", wf_.plan_review_pending},
        {"erasmus_plan", sanitizeUtf8(wf_.erasmus_plan)},
        {"erasmus_history", sanitizeUtf8(wf_.erasmus_history)},
        {"fenrus_history", sanitizeUtf8(wf_.fenrus_history)},
        {"deferred_follow_up_notes", wf_.deferred_follow_up_notes},
        {"simple_execution_agent", wf_.simple_execution_agent},
        {"simple_supervisor_agent", wf_.simple_supervisor_agent},
        {"project_scan_status", wf_.project_scan_status},
        {"project_scan_error", wf_.project_scan_error},
        {"project_summary", sanitizeUtf8(wf_.project_summary)},
        {"synthesis_result", sanitizeUtf8(wf_.synthesis_result)},
        {"validation_result", sanitizeUtf8(wf_.validation_result)},
        {"synthesis_agent_id", wf_.synthesis_agent_id},
        {"validation_agent_id", wf_.validation_agent_id},
        {"mcp_status", wf_.mcp_status},
        {"mcp_detail", wf_.mcp_detail},
        {"trust_status", wf_.trust_status},
        {"pending_trust_project", wf_.pending_trust_project},
        {"codex_mcp_ready", wf_.codex_mcp_ready},
        {"network_available", wf_.network_available},
        {"network_probe_failures", wf_.network_probe_failures},
        {"default_profile", launchProfileToJson(default_profile_)},
        {"fenrus_launcher_selection", fenrus_launcher_override_
            ? launchPresetName(*fenrus_launcher_override_)
            : std::string("default")},
        {"fenrus_launcher_follows_shared_profile", fenrus_launcher_sync_with_shared_profile_},
        {"run_artifact_dir", run_artifact_dir_.u8string()},
        {"restore_state_path", restore_state_path_.u8string()},
        {"token_metrics", json{
            {"total_agent_calls", wf_.token_metrics.total_agent_calls},
            {"preprocessed_calls", wf_.token_metrics.preprocessed_calls},
            {"local_llm_calls", wf_.token_metrics.local_llm_calls},
            {"fallback_count", wf_.token_metrics.fallback_count},
            {"estimated_tokens_saved", wf_.token_metrics.estimated_tokens_saved},
            {"interactive_sessions", wf_.token_metrics.interactive_sessions},
            {"subworker_light_model_launches", wf_.token_metrics.subworker_light_model_launches},
            {"subworker_strong_model_launches", wf_.token_metrics.subworker_strong_model_launches},
            {"subworker_escalations", wf_.token_metrics.subworker_escalations},
        }},
    };

    {
        std::lock_guard lock(chat_mutex_);
        json chat = json::array();
        for (const auto& line : wf_.chat_lines) {
            chat.push_back(chatLineToJson(line));
        }
        state["chat_lines"] = chat;
    }

    json tree = json::array();
    for (const auto& agent : wf_.tree_agents) {
        tree.push_back(treeAgentToJson(agent));
    }
    state["tree_agents"] = tree;

    json overrides = json::object();
    for (const auto& [agent_id, profile] : agent_overrides_) {
        overrides[agent_id] = launchProfileToJson(profile);
    }
    state["agent_overrides"] = overrides;

    json worker_finished = json::object();
    for (const auto& [agent_id, done] : wf_.worker_finished) {
        worker_finished[agent_id] = done;
    }
    state["worker_finished"] = worker_finished;

    json last_completed = json::object();
    for (const auto& [agent_id, response] : wf_.last_completed_response) {
        last_completed[agent_id] = response;
    }
    state["last_completed_response"] = last_completed;

    json worker_subplans = json::object();
    for (const auto& [agent_id, subplan] : wf_.worker_subplan_states) {
        worker_subplans[agent_id] = workerSubplanStateToJson(subplan);
    }
    state["worker_subplan_states"] = worker_subplans;

    json completion_reviews = json::object();
    for (const auto& [agent_id, review] : wf_.completion_review_states) {
        completion_reviews[agent_id] = completionReviewStateToJson(review);
    }
    state["completion_review_states"] = completion_reviews;

    json redirects_without_progress = json::object();
    for (const auto& [agent_id, count] : wf_.worker_redirects_without_progress) {
        redirects_without_progress[agent_id] = count;
    }
    state["worker_redirects_without_progress"] = redirects_without_progress;

    json transcript_sizes = json::object();
    for (const auto& [agent_id, size] : wf_.worker_transcript_size_at_redirect) {
        transcript_sizes[agent_id] = size;
    }
    state["worker_transcript_size_at_redirect"] = transcript_sizes;

    json last_redirects = json::object();
    for (const auto& [agent_id, text] : wf_.worker_last_redirect_instruction) {
        last_redirects[agent_id] = text;
    }
    state["worker_last_redirect_instruction"] = last_redirects;

    json leader_sizes = json::object();
    for (const auto& [agent_id, size] : wf_.leader_transcript_size_at_note) {
        leader_sizes[agent_id] = size;
    }
    state["leader_transcript_size_at_note"] = leader_sizes;

    json leader_notes = json::object();
    for (const auto& [agent_id, text] : wf_.leader_last_peer_note) {
        leader_notes[agent_id] = text;
    }
    state["leader_last_peer_note"] = leader_notes;

    json erana_advice = json::object();
    for (const auto& [scope, text] : wf_.erana_advice_by_scope) {
        erana_advice[scope] = text;
    }
    state["erana_advice_by_scope"] = erana_advice;

    json pending = json::object();
    for (const auto& [agent_id, item] : wf_.pending_agent_resumes) {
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
    for (const auto& [proc_id, tag] : wf_.legacy_prompt_tags) {
        auto agent_it = wf_.legacy_prompt_agents.find(proc_id);
        auto prompt_it = wf_.legacy_prompt_bodies.find(proc_id);
        if (agent_it == wf_.legacy_prompt_agents.end() || prompt_it == wf_.legacy_prompt_bodies.end()) {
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
                auto tag_it = wf_.legacy_prompt_tags.find(proc->id);
                auto agent_it = wf_.legacy_prompt_agents.find(proc->id);
                auto prompt_it = wf_.legacy_prompt_bodies.find(proc->id);
                if (tag_it != wf_.legacy_prompt_tags.end() &&
                    agent_it != wf_.legacy_prompt_agents.end() &&
                    prompt_it != wf_.legacy_prompt_bodies.end() &&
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
        if (item.value("session_id", std::string{}) == wf_.session_id) {
            continue;
        }
        std::filesystem::path item_state = std::filesystem::u8path(item.value("state_path", std::string{}));
        if (!item_state.empty() && std::filesystem::exists(item_state, ec)) {
            kept.push_back(item);
        }
    }

    kept.push_back(json{
        {"session_id", wf_.session_id},
        {"state_path", restore_state_path_.u8string()},
        {"run_dir", run_artifact_dir_.u8string()},
        {"session_title", wf_.session_title},
        {"task_excerpt", tailExcerpt(wf_.current_task_utf8, 180)},
        {"phase", currentPhaseLabel()},
        {"saved_at", state.value("saved_at", std::string{})},
        {"project_path", wf_.target_project_path},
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
    wf_.last_restore_state_persist_tick = static_cast<unsigned long long>(GetTickCount64());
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

    if (interactive_request && (!wf_.tree_agents.empty() || !wf_.current_task_utf8.empty())) {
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

    abandonProjectScanThread();
    agents_.clearAll();
    wf_.legacy_prompt_tags.clear();
    wf_.legacy_prompt_agents.clear();
    wf_.legacy_prompt_bodies.clear();
    wf_.agent_last_stall_recovery_tick.clear();
    wf_.agent_stall_output_size.clear();
    wf_.agent_stall_recovery_count.clear();
    wf_.agent_stall_recovery_scope.clear();
    wf_.agent_stall_progress_marker.clear();
    wf_.supervisor_dirty_since_tick.clear();
    wf_.erana_advice_by_scope.clear();
    wf_.subworker_escalation_count.clear();
    wf_.subworker_assigned_complexity.clear();
    wf_.last_erana_periodic_comment_tick = 0;
    wf_.initial_erana_warmup_deadline_tick = 0;
    wf_.initial_erasmus_plan_pending = false;
    wf_.pending_initial_erasmus_plan_prompt.clear();
    wf_.had_agent_errors = false;
    automation_trust_decision_.reset();

    std::string restored_session_id = payload.value("session_id", wf_.session_id);
    if (!trimCopy(restored_session_id).empty()) {
        wf_.session_id = restored_session_id;
    }
    wf_.current_task_utf8 = payload.value("current_task", std::string{});
    wf_.target_project_path = payload.value("target_project_path", std::string{});
    wf_.session_title = payload.value("session_title", deriveSessionTitle(wf_.current_task_utf8, wf_.target_project_path));
    wf_.run_mode = toLowerCopy(payload.value("team_mode", std::string{"full"})) == "full"
        ? TeamRunMode::Full
        : TeamRunMode::Simple;
    wf_.erasmus_plan = payload.value("erasmus_plan", std::string{});
    wf_.erasmus_history = payload.value("erasmus_history", std::string{});
    wf_.fenrus_history = payload.value("fenrus_history", std::string{});
    wf_.erana_advice_by_scope.clear();
    if (payload.contains("erana_advice_by_scope") && payload["erana_advice_by_scope"].is_object()) {
        for (auto it = payload["erana_advice_by_scope"].begin(); it != payload["erana_advice_by_scope"].end(); ++it) {
            if (it.value().is_string()) {
                wf_.erana_advice_by_scope[it.key()] = it.value().get<std::string>();
            }
        }
    }
    wf_.deferred_follow_up_notes.clear();
    if (payload.contains("deferred_follow_up_notes") && payload["deferred_follow_up_notes"].is_array()) {
        for (const auto& item : payload["deferred_follow_up_notes"]) {
            if (item.is_string()) {
                wf_.deferred_follow_up_notes.push_back(item.get<std::string>());
            }
        }
    }
    wf_.simple_execution_agent = payload.value("simple_execution_agent", std::string{});
    wf_.simple_supervisor_agent = payload.value("simple_supervisor_agent", std::string{});
    wf_.project_summary = payload.value("project_summary", std::string{});
    wf_.project_scan_status = payload.value("project_scan_status", wf_.project_summary.empty() ? "idle" : "ok");
    wf_.project_scan_error = payload.value("project_scan_error", std::string{});
    wf_.synthesis_result = payload.value("synthesis_result", std::string{});
    wf_.validation_result = payload.value("validation_result", std::string{});
    wf_.synthesis_agent_id = payload.value("synthesis_agent_id", std::string{"erasmus"});
    wf_.validation_agent_id = payload.value("validation_agent_id", std::string{"fenrus"});
    wf_.workers_launched = payload.value("workers_launched", false);
    wf_.review_round = payload.value("review_round", 0);
    wf_.plan_recovery_attempts = payload.value("plan_recovery_attempts", 0);
    wf_.oversight_round = payload.value("oversight_round", 0);
    wf_.workers_done = payload.value("workers_done", 0);
    wf_.workers_errored = payload.value("workers_errored", 0);
    wf_.plan_review_pending = payload.value("plan_review_pending", false);
    wf_.mcp_status = payload.value("mcp_status", std::string{"not_checked"});
    wf_.mcp_detail = payload.value("mcp_detail", std::string{});
    wf_.trust_status = payload.value("trust_status", std::string{"not_checked"});
    wf_.pending_trust_project = payload.value("pending_trust_project", std::string{});
    wf_.codex_mcp_ready = payload.value("codex_mcp_ready", false);
    wf_.network_available = payload.value("network_available", true);
    wf_.network_probe_failures = payload.value("network_probe_failures", wf_.network_available ? 0 : kNetworkFailureConfirmationCount);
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
    wf_.phase = phase_from_label(payload.value("phase", std::string{"idle"}));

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

    wf_.tree_agents.clear();
    if (payload.contains("tree_agents") && payload["tree_agents"].is_array()) {
        for (const auto& item : payload["tree_agents"]) {
            wf_.tree_agents.push_back(treeAgentFromJson(item));
        }
    }
    if (wf_.erana_enabled && !findTreeAgent(wf_.tree_agents, kEranaId)) {
        wf_.tree_agents.push_back({ kEranaId, L"Erana", "overseer", "waiting", {} });
    }

    {
        std::lock_guard lock(chat_mutex_);
        wf_.chat_lines.clear();
        if (payload.contains("chat_lines") && payload["chat_lines"].is_array()) {
            for (const auto& line : payload["chat_lines"]) {
                wf_.chat_lines.push_back(chatLineFromJson(line));
            }
        }
        current_session_chat_start_index_ = std::min(
            payload.value("current_session_chat_start_index", static_cast<size_t>(0)),
            wf_.chat_lines.size());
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

    wf_.worker_finished.clear();
    if (payload.contains("worker_finished") && payload["worker_finished"].is_object()) {
        for (auto it = payload["worker_finished"].begin(); it != payload["worker_finished"].end(); ++it) {
            wf_.worker_finished[it.key()] = it.value().get<bool>();
        }
    }

    wf_.last_completed_response.clear();
    if (payload.contains("last_completed_response") && payload["last_completed_response"].is_object()) {
        for (auto it = payload["last_completed_response"].begin(); it != payload["last_completed_response"].end(); ++it) {
            wf_.last_completed_response[it.key()] = it.value().get<std::string>();
        }
    }

    wf_.worker_subplan_states.clear();
    if (payload.contains("worker_subplan_states") && payload["worker_subplan_states"].is_object()) {
        for (auto it = payload["worker_subplan_states"].begin(); it != payload["worker_subplan_states"].end(); ++it) {
            wf_.worker_subplan_states[it.key()] = workerSubplanStateFromJson(it.value());
        }
    }

    wf_.completion_review_states.clear();
    if (payload.contains("completion_review_states") && payload["completion_review_states"].is_object()) {
        for (auto it = payload["completion_review_states"].begin(); it != payload["completion_review_states"].end(); ++it) {
            wf_.completion_review_states[it.key()] = completionReviewStateFromJson(it.value());
        }
    }

    wf_.worker_redirects_without_progress.clear();
    if (payload.contains("worker_redirects_without_progress") && payload["worker_redirects_without_progress"].is_object()) {
        for (auto it = payload["worker_redirects_without_progress"].begin(); it != payload["worker_redirects_without_progress"].end(); ++it) {
            wf_.worker_redirects_without_progress[it.key()] = it.value().get<int>();
        }
    }

    wf_.worker_transcript_size_at_redirect.clear();
    if (payload.contains("worker_transcript_size_at_redirect") && payload["worker_transcript_size_at_redirect"].is_object()) {
        for (auto it = payload["worker_transcript_size_at_redirect"].begin(); it != payload["worker_transcript_size_at_redirect"].end(); ++it) {
            wf_.worker_transcript_size_at_redirect[it.key()] = it.value().get<size_t>();
        }
    }

    wf_.worker_last_redirect_instruction.clear();
    if (payload.contains("worker_last_redirect_instruction") && payload["worker_last_redirect_instruction"].is_object()) {
        for (auto it = payload["worker_last_redirect_instruction"].begin(); it != payload["worker_last_redirect_instruction"].end(); ++it) {
            wf_.worker_last_redirect_instruction[it.key()] = it.value().get<std::string>();
        }
    }

    wf_.leader_transcript_size_at_note.clear();
    if (payload.contains("leader_transcript_size_at_note") && payload["leader_transcript_size_at_note"].is_object()) {
        for (auto it = payload["leader_transcript_size_at_note"].begin(); it != payload["leader_transcript_size_at_note"].end(); ++it) {
            wf_.leader_transcript_size_at_note[it.key()] = it.value().get<size_t>();
        }
    }

    wf_.leader_last_peer_note.clear();
    if (payload.contains("leader_last_peer_note") && payload["leader_last_peer_note"].is_object()) {
        for (auto it = payload["leader_last_peer_note"].begin(); it != payload["leader_last_peer_note"].end(); ++it) {
            wf_.leader_last_peer_note[it.key()] = it.value().get<std::string>();
        }
    }

    wf_.subworker_escalation_count.clear();
    wf_.subworker_assigned_complexity.clear();

    wf_.token_metrics = {};
    if (payload.contains("token_metrics") && payload["token_metrics"].is_object()) {
        const auto& metrics = payload["token_metrics"];
        wf_.token_metrics.total_agent_calls = metrics.value("total_agent_calls", 0);
        wf_.token_metrics.preprocessed_calls = metrics.value("preprocessed_calls", 0);
        wf_.token_metrics.local_llm_calls = metrics.value("local_llm_calls", 0);
        wf_.token_metrics.fallback_count = metrics.value("fallback_count", 0);
        wf_.token_metrics.estimated_tokens_saved = metrics.value("estimated_tokens_saved", 0);
        wf_.token_metrics.interactive_sessions = metrics.value("interactive_sessions", 0);
        wf_.token_metrics.subworker_light_model_launches = metrics.value("subworker_light_model_launches", 0);
        wf_.token_metrics.subworker_strong_model_launches = metrics.value("subworker_strong_model_launches", 0);
        wf_.token_metrics.subworker_escalations = metrics.value("subworker_escalations", 0);
    }

    wf_.pending_agent_resumes.clear();
    wf_.legacy_prompt_tags.clear();
    wf_.legacy_prompt_agents.clear();
    wf_.legacy_prompt_bodies.clear();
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
            wf_.pending_agent_resumes[it.key()] = std::move(resume);
        }
    }
    if (payload.contains("legacy_prompt_processes") && payload["legacy_prompt_processes"].is_object()) {
        for (auto it = payload["legacy_prompt_processes"].begin();
             it != payload["legacy_prompt_processes"].end();
             ++it) {
            wf_.legacy_prompt_tags[it.key()] = it.value().value("tag", std::string{});
            wf_.legacy_prompt_agents[it.key()] = it.value().value("agent_id", std::string{});
            wf_.legacy_prompt_bodies[it.key()] = it.value().value("prompt", std::string{});
        }
    }

    if (payload.contains("processes") && payload["processes"].is_array()) {
        for (const auto& item : payload["processes"]) {
            AgentProcess* proc = agents_.restore(item);
            if (!proc) {
                continue;
            }
            std::string base_id = resolveAgentIdForProcess(proc->id);
            if (!wf_.pending_agent_resumes.contains(base_id)) {
                if (item.contains("current_run_task") && item["current_run_task"].is_object()) {
                    PendingResume resume;
                    resume.prompt = item["current_run_task"].value("prompt", std::string{});
                    resume.tag = item["current_run_task"].value("tag", std::string{});
                    resume.detail = "This Codex turn was interrupted when Team App closed. Continue to rerun this step.";
                    resume.automatic_retry = true;
                    resume.queued_tick = static_cast<unsigned long long>(GetTickCount64());
                    wf_.pending_agent_resumes[base_id] = std::move(resume);
                } else if (item.contains("failed_run") && item["failed_run"].is_object()) {
                    PendingResume resume;
                    resume.prompt = item["failed_run"].value("prompt", std::string{});
                    resume.tag = item["failed_run"].value("tag", std::string{});
                    resume.detail = item["failed_run"].value("detail", std::string{});
                    resume.automatic_retry =
                        item["failed_run"].value("likely_transient", false) ||
                        looksLikeRecoverableCodexExecArgvBug(resume.detail);
                    resume.queued_tick = static_cast<unsigned long long>(GetTickCount64());
                    wf_.pending_agent_resumes[base_id] = std::move(resume);
                }
            }
        }
    }

    for (const auto& [agent_id, _] : wf_.pending_agent_resumes) {
        if (TreeAgent* agent = findTreeAgentMutable(wf_.tree_agents, agent_id)) {
            if (agent->status != "done" && agent->status != "complete") {
                agent->status = "paused";
            }
        }
    }

    bool normalized_phase_on_restore = false;
    if (wf_.run_mode == TeamRunMode::Full &&
        wf_.workers_launched &&
        (wf_.phase == Phase::Synthesis || wf_.phase == Phase::Validation)) {
        int completed_workers = 0;
        for (const auto& worker_id : { std::string("worker-1"), std::string("worker-2"), std::string("worker-3") }) {
            if (wf_.worker_finished[worker_id]) {
                ++completed_workers;
            }
        }
        wf_.workers_done = completed_workers;

        bool has_open_execution_work = wf_.workers_done < kWorkerCount;
        if (!has_open_execution_work) {
            for (const auto& [subject_id, _] : wf_.completion_review_states) {
                if (!wf_.worker_finished[subject_id]) {
                    has_open_execution_work = true;
                    break;
                }
            }
        }
        if (has_open_execution_work) {
            wf_.synthesis_result.clear();
            wf_.validation_result.clear();
            wf_.phase = Phase::Execution;
            wf_.oversight_round = 0;
            normalized_phase_on_restore = true;
        }
    }

    std::string restored_follow_up_task;
    if (wf_.phase == Phase::Complete && !wf_.validation_result.empty()) {
        restored_follow_up_task = parseValidationFollowUpTask(wf_.validation_result);
        wf_.validation_result = ensureValidationFollowUpIndicator(wf_.validation_result, restored_follow_up_task);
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
    if (wf_.phase == Phase::Complete) {
        renderSummaryView();
    } else {
        clearRich(summary_text_);
        richAppend(summary_text_, L"SUMMARY\r\n", kAccent, true);
        richAppend(summary_text_, L"Restored session. Final summary will refresh when the resumed run settles.\r\n", kDimText, false);
        finishRich(summary_text_);
    }
    switch (wf_.phase) {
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

    // Post-restore repair: recover wf_.erasmus_plan from process output buffers
    // if it's empty but a plan process produced substantial output.  This handles
    // sessions where the stream-json result field only captured the last turn
    // (e.g. "Memory saved...") instead of the full multi-turn plan.
    if (trimCopy(wf_.erasmus_plan).empty() && wf_.phase == Phase::Planning) {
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
            wf_.erasmus_plan = best_plan;
            wf_.erasmus_history = best_plan;
            addChatLine(L"Erasmus", toWide(best_plan), kErasmusColor, true);
            addChatLine(L"System", L"Recovered Erasmus plan from process output ("
                + std::to_wstring(best_plan.size()) + L" chars).", kDimText);
            wf_.plan_review_pending = true;
            // Clear any stale erasmus pending resume — the plan is now available,
            // so the state audit will dispatch Fenrus for review instead.
            wf_.pending_agent_resumes.erase("erasmus");
            if (TreeAgent* agent = findTreeAgentMutable(wf_.tree_agents, "erasmus")) {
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

    if (!restored_follow_up_task.empty()) {
        startAutomaticFollowUpTask(restored_follow_up_task, wf_.validation_result);
    }

    // Defer process spawning so the UI can paint the restored state first.
    // Without this, launching CLI sessions (which may run `claude mcp get`
    // etc. with 15-second timeouts) blocks the message loop and causes the
    // "Not Responding" ghost window.  Each tick spawns ONE process (which
    // takes 100-500ms due to CreateProcessW), so 500ms spacing keeps the
    // UI responsive between spawns.
    SetTimer(hwnd_, IDT_DEFERRED_RESUME, 500, nullptr);

    // Let the next regular tree-refresh tick persist the restored session.
    // Writing the full restore snapshot synchronously here can stall the UI
    // while the window is still painting its first post-restore frame.
    wf_.last_restore_state_persist_tick = 0;
    return true;
}

void AppWindow::shutdownAutomation() {
    appendFile(automation_events_path_,
        json{
            {"ts", static_cast<unsigned long long>(GetTickCount64())},
            {"type", "session_end"},
            {"pid", static_cast<unsigned int>(GetCurrentProcessId())},
            {"automation_prefix", automation_prefix_},
            {"shutdown_reason", wf_.shutdown_reason},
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
    my_entry["session_id"] = wf_.session_id;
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
            wf_.mcp_status = "missing_claude";
            wf_.mcp_detail = "Claude Code CLI was not found in PATH and no override command resolved to claude.";
            return false;
        }
    } else {
        if (!codexCliAvailable()) {
            wf_.mcp_status = "missing_codex";
            wf_.mcp_detail = "Codex CLI was not found in PATH and no override command resolved to codex.";
            return false;
        }
    }
    if (!ensureCodexMcpServer()) {
        return false;
    }
    return ensureProjectTrust(cwd);
}

bool AppWindow::ensureCodexMcpServer() {
    if (wf_.codex_mcp_ready) {
        return true;
    }
    wf_.mcp_detail.clear();
    bool use_claude = isExecPreset(default_profile_.preset) &&
                      default_profile_.preset == LaunchPreset::ClaudeCode;
    std::string codex_cli = use_claude ? resolveClaudeCliPath() : resolveCodexCliPath();
    std::string mcp_name = use_claude ? "wizard-claude" : "wizard-codex";
    std::string env_key = use_claude ? "WIZARD_CLAUDE_BINARY" : "WIZARD_CODEX_BINARY";
    if (codex_cli.empty()) {
        wf_.mcp_status = use_claude ? "missing_claude" : "missing_codex";
        wf_.mcp_detail = use_claude
            ? "resolveClaudeCliPath returned an empty path."
            : "resolveCodexCliPath returned an empty path.";
        return false;
    }

    std::filesystem::path repo_root = resolveRepoRoot();
    std::filesystem::path bridge_binary = repo_root / "build" / "wizard_erasmus.exe";
    std::filesystem::path bridge_script = repo_root / "src" / "mcp" / "codex_bridge_server.py";

    if (repo_root.empty() || !std::filesystem::exists(bridge_binary) || !std::filesystem::exists(bridge_script)) {
        wf_.mcp_status = "missing_bridge";
        wf_.mcp_detail = "Could not find build/wizard_erasmus.exe and src/mcp/codex_bridge_server.py from the Team App repo root.";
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
            wf_.mcp_detail = mcp_name + " MCP bridge verified";
        } else {
            auto remove = agents_.runCommand(
                std::vector<std::string>{ codex_cli, "mcp", "remove", mcp_name },
                repo_root.string(),
                15000);
            if (!remove.success) {
                wf_.mcp_status = remove.timed_out ? "repair_timeout" : "repair_failed";
                wf_.mcp_detail = describeCommandResult("mcp remove " + mcp_name, remove);
                return false;
            }
            wf_.mcp_status = "repaired";
            wf_.mcp_detail = mcp_name + " MCP bridge config changed and was removed before reinstall";
        }
    } else if (get.timed_out) {
        wf_.mcp_status = "query_timeout";
        wf_.mcp_detail = describeCommandResult("mcp get " + mcp_name, get);
        return false;
    } else if (!get.stdout_output.empty() || !get.stderr_output.empty()) {
        wf_.mcp_detail = describeCommandResult("mcp get " + mcp_name, get);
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
            wf_.mcp_status = add.timed_out ? "add_timeout" : "add_failed";
            wf_.mcp_detail = describeCommandResult("mcp add " + mcp_name, add);
            return false;
        }
        if (wf_.mcp_status == "repaired") {
            wf_.mcp_detail = mcp_name + " MCP bridge repaired";
        } else {
            wf_.mcp_detail = mcp_name + " MCP bridge installed";
        }
    }

    wf_.codex_mcp_ready = true;
    wf_.mcp_status = (wf_.mcp_status == "repaired") ? "ready_repaired" : "ready";
    return true;
}

bool AppWindow::ensureProjectTrust(const std::string& cwd) {
    auto same_project_path = [this](const std::filesystem::path& path) {
        if (wf_.target_project_path.empty()) {
            return false;
        }
        auto lhs = std::filesystem::absolute(path).lexically_normal().wstring();
        auto rhs = std::filesystem::absolute(std::filesystem::u8path(wf_.target_project_path)).lexically_normal().wstring();
        std::replace(lhs.begin(), lhs.end(), L'/', L'\\');
        std::replace(rhs.begin(), rhs.end(), L'/', L'\\');
        return _wcsicmp(lhs.c_str(), rhs.c_str()) == 0;
    };

    std::filesystem::path path = cwd.empty() ? std::filesystem::current_path() : std::filesystem::absolute(cwd);
    if (isProjectTrusted(path)) {
        wf_.trust_status = "trusted";
        wf_.pending_trust_project.clear();
        return true;
    }

    wf_.pending_trust_project = path.string();

    if (headless_prompts_) {
        if (!automation_trust_decision_.has_value()) {
            wf_.trust_status = "prompt_required";
            return false;
        }
        bool approved = *automation_trust_decision_;
        automation_trust_decision_.reset();
        if (!approved) {
            wf_.trust_status = "denied";
            return false;
        }
        if (!writeProjectTrust(path)) {
            wf_.trust_status = "write_failed";
            return false;
        }
        wf_.trust_status = "trusted";
        wf_.pending_trust_project.clear();
        if (same_project_path(path)) {
            if (wf_.project_scan_status == "running") {
                wf_.retry_project_scan_after_trust_approval = true;
            } else if (wf_.project_scan_status == "error" || wf_.project_scan_status == "idle") {
                wf_.retry_project_scan_after_trust_approval = false;
                wf_.project_scan_retry_count = 0;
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
        wf_.trust_status = "denied";
        return false;
    }

    if (!writeProjectTrust(path)) {
        wf_.trust_status = "write_failed";
        return false;
    }

    wf_.trust_status = "trusted";
    wf_.pending_trust_project.clear();
    if (same_project_path(path)) {
        if (wf_.project_scan_status == "running") {
            wf_.retry_project_scan_after_trust_approval = true;
        } else if (wf_.project_scan_status == "error" || wf_.project_scan_status == "idle") {
            wf_.retry_project_scan_after_trust_approval = false;
            wf_.project_scan_retry_count = 0;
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

// ── WorkflowDelegate implementation ─────────────────────────────

void AppWindow::onChatLine(team_app::ChatLineRole role,
                           const std::string& sender_utf8,
                           const std::string& text_utf8,
                           bool plan_related) {
    COLORREF color = kDimText;
    switch (role) {
    case team_app::ChatLineRole::System:  color = kTextColor;    break;
    case team_app::ChatLineRole::Erasmus: color = kErasmusColor; break;
    case team_app::ChatLineRole::Fenrus:  color = kFenrusColor;  break;
    case team_app::ChatLineRole::Erana:   color = kEranaColor;   break;
    case team_app::ChatLineRole::Worker:  color = kWorkerColor;  break;
    case team_app::ChatLineRole::Error:   color = kErrorColor;   break;
    case team_app::ChatLineRole::User:    color = kTextColor;    break;
    case team_app::ChatLineRole::Dim:     color = kDimText;      break;
    }
    addChatLine(toWide(sender_utf8), toWide(text_utf8), color, plan_related);
}

void AppWindow::onRunLogEvent(const std::string& event, const std::string& detail) {
    appendRunLogEvent(event, detail);
}

bool AppWindow::agentHasTagActiveOrQueued(const std::string& agent_id,
                                          const std::string& tag) const {
    AgentProcess* proc = latestProcessForAgent(agent_id);
    return proc && proc->hasTagActiveOrQueued(tag);
}

void AppWindow::onStateAuditIssue(const std::string& title,
                                  const std::string& detail) {
    appendStateAuditIssueMarkdown(run_artifact_dir_, title, detail);
}

// ── Step 5e delegate overrides ────────────────────────────────────

std::vector<std::string> AppWindow::activeExecAgentIds() const {
    std::vector<std::string> ids;
    std::set<std::string> seen;
    for (auto* proc : const_cast<AgentManager&>(agents_).getAll()) {
        if (!proc || !proc->usesExecTransport()) {
            continue;
        }
        std::string agent_id = resolveAgentIdForProcess(proc->id);
        if (agent_id.empty()) {
            continue;
        }
        if (latestProcessForAgent(agent_id) != proc) {
            continue;
        }
        if (seen.insert(agent_id).second) {
            ids.push_back(agent_id);
        }
    }
    return ids;
}

bool AppWindow::legacyProcessNeedsRecovery(const std::string& proc_id,
                                           const std::string& agent_id) const {
    AgentProcess* proc = const_cast<AgentManager&>(agents_).get(proc_id);
    if (!proc || proc->backend != SessionBackend::LegacyPipe) {
        return false;
    }
    if (latestProcessForAgent(agent_id) != proc) {
        return false;
    }
    if (proc->status == AgentStatus::Running && proc->hProcess) {
        return false;
    }
    return true;
}

WorkflowDelegate::AgentProcessSnapshot
AppWindow::agentProcessSnapshot(const std::string& agent_id) const {
    WorkflowDelegate::AgentProcessSnapshot snap;
    AgentProcess* proc = latestProcessForAgent(agent_id);
    if (!proc) {
        return snap;
    }
    snap.exists = true;
    snap.uses_exec_transport = proc->usesExecTransport();
    snap.awaiting_response = proc->awaitingResponse();
    snap.waiting_for_server_reply = proc->waitingForServerReply();
    snap.has_finished_run = proc->hasFinishedRun();
    snap.completion_handled = proc->completionHandled;
    snap.backend_is_legacy_pipe = (proc->backend == SessionBackend::LegacyPipe);
    snap.is_done = proc->isDone();
    snap.server_wait_ms = proc->serverWaitDurationMs();
    snap.idle_ms = proc->idleDurationMs();
    snap.run_ms = proc->runDurationMs();
    snap.active_task_tag = proc->activeTaskTag();
    snap.meaningful_output_size = meaningfulOutputSize(proc);
    return snap;
}

WorkflowDelegate::AgentFailedRunSnapshot
AppWindow::agentFailedRunSnapshot(const std::string& agent_id) const {
    WorkflowDelegate::AgentFailedRunSnapshot snap;
    AgentProcess* proc = latestProcessForAgent(agent_id);
    if (!proc) {
        return snap;
    }
    if (auto failed = proc->failedRun()) {
        snap.present = true;
        snap.prompt = failed->prompt;
        snap.tag = failed->tag;
        snap.detail = failed->detail;
        snap.likely_transient = failed->likely_transient;
    }
    return snap;
}

void AppWindow::clearAgentFailedRun(const std::string& agent_id) {
    if (AgentProcess* proc = latestProcessForAgent(agent_id)) {
        proc->clearFailedRun();
    }
}

bool AppWindow::abortStalledAgent(const std::string& agent_id,
                                  const std::string& reason) {
    AgentProcess* proc = latestProcessForAgent(agent_id);
    return proc && proc->abortStalledRun(reason);
}

void AppWindow::markAgentTerminationHandled(const std::string& agent_id) {
    if (AgentProcess* proc = latestProcessForAgent(agent_id)) {
        handleAgentTermination(proc->id);
        markRuntimeSessionCompletionHandled(proc->id);
    }
}

std::string AppWindow::agentDerivedVisibleStatus(const std::string& agent_id) const {
    return derivedVisibleStatus(agent_id);
}

std::string AppWindow::agentVisibleStatusReason(const std::string& agent_id) const {
    return buildAgentStatusReason(agent_id);
}

void AppWindow::requestResumePendingAgentPrompts(const std::string& sender_utf8,
                                                 bool force_resume) {
    std::wstring sender(sender_utf8.begin(), sender_utf8.end());
    resumePendingAgentPrompts(sender, force_resume);
}

// ── Step 5f delegate overrides ───────────────────────────────────

std::size_t AppWindow::agentTranscriptSize(const std::string& agent_id) const {
    return buildAgentTranscript(agent_id).size();
}

bool AppWindow::interruptActiveAgentRun(const std::string& agent_id,
                                        const std::string& reason) {
    AgentProcess* proc = latestProcessForAgent(agent_id);
    if (!proc) return false;
    proc->interruptActiveRun(reason);
    return true;
}

// ── Step 5g delegate overrides ───────────────────────────────────

double AppWindow::agentCpuUsagePercent(const std::string& agent_id) const {
    AgentProcess* proc = latestProcessForAgent(agent_id);
    if (!proc) {
        return 0.0;
    }
    return proc->sampleCpuUsagePercent();
}

std::string AppWindow::agentCurrentModel(const std::string& agent_id) const {
    return profileForAgent(agent_id).model;
}

void AppWindow::setAgentModelOverride(const std::string& agent_id,
                                      const std::string& model) {
    LaunchProfile profile = profileForAgent(agent_id);
    profile.model = model;
    profile.follow_default_launcher = true;
    applyProfileToAgent(agent_id, profile, false);
}

void AppWindow::onAgentStatusChanged(const std::string& agent_id,
                                     const std::string& new_status) {
    // Sidebar portrait refresh for leaders
    if ((agent_id == "erasmus" || agent_id == "fenrus") && sidebar_art_) {
        InvalidateRect(sidebar_art_, nullptr, FALSE);
    }
    // Update tree view text
    const TreeAgent* agent = findTreeAgent(wf_.tree_agents, agent_id);
    if (agent) {
        std::wstring tree_text = agent->label + L" [" + toWide(new_status) + L"]";
        if (!updateTreeItemText(tree_view_, agent_id, tree_text)) {
            refreshTree();
        }
    }
}

void AppWindow::onPhaseChanged(team_app::Phase /*old_phase*/, team_app::Phase /*new_phase*/,
                               const std::string& /*reason*/) {
    // Currently handled inline by callers; this hook exists for future use.
}

void AppWindow::onStatusBarUpdate(int part, const std::string& text_utf8) {
    setStatusText(part, toWide(text_utf8));
}

void AppWindow::onTreeRefreshNeeded() {
    refreshTree();
}

void AppWindow::onTerminalTabsChanged() {
    syncTerminalTabs();
}

void AppWindow::onTeamPlanRefreshNeeded() {
    refreshTeamPlanFile();
}

std::string AppWindow::requestAgentSession(const std::string& id,
                                           const std::string& label_utf8,
                                           const std::string& /*role*/,
                                           const team_app::LaunchProfileRef& /*profile*/,
                                           const std::string& /*prompt*/,
                                           const std::string& /*cwd*/) {
    // Stub — will be wired when routePromptToAgent moves to controller (Step 5c)
    (void)id; (void)label_utf8;
    return {};
}

bool AppWindow::requestPromptQueue(const std::string& /*process_id*/,
                                   const std::string& /*prompt*/,
                                   const std::string& /*tag*/,
                                   bool /*resume_context*/,
                                   bool /*prioritize*/) {
    // Stub — will be wired when routePromptToAgent moves to controller (Step 5c)
    return false;
}

bool AppWindow::requestProjectTrust(const std::string& /*cwd*/) {
    // Stub — will be wired in Step 6
    return false;
}

std::string AppWindow::requestAgentTranscript(const std::string& agent_id) const {
    // Stub — will be fully wired when oversight moves to controller (Step 5f)
    (void)agent_id;
    return {};
}

unsigned long long AppWindow::currentTickMs() const {
    return static_cast<unsigned long long>(GetTickCount64());
}

// ── Delegate bridge methods (Step 5c) ────────────────────────────

void AppWindow::requestEranaCommentary(const std::string& stage_tag,
                                       const std::string& subject_label,
                                       const std::string& content,
                                       const std::string& extra_context) {
    maybeRequestEranaCommentary(stage_tag, subject_label, content, extra_context);
}

int AppWindow::applySupervisorDirectivesFromResponse(
    const std::string& supervisor_id,
    const std::string& response,
    std::vector<std::string>* targets) {
    return ctrl_.applySupervisorDirectives(supervisor_id, response, targets);
}

