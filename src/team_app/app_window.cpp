#include "app_window.h"

#include "darktheme.h"
#include "resources.h"

#include <shellapi.h>
#include <uxtheme.h>
#include <wininet.h>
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
#pragma comment(lib, "wininet.lib")

namespace {

using json = nlohmann::json;

AppWindow* g_app = nullptr;
constexpr wchar_t kClassName[] = L"WizardTeamApp";
constexpr size_t kMeaningfulSupervisorProgressBytes = 200;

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

bool startsWith(std::string_view text, std::string_view prefix) {
    return text.size() >= prefix.size() && text.substr(0, prefix.size()) == prefix;
}

bool startsWith(const std::wstring& text, const wchar_t* prefix) {
    size_t prefix_len = wcslen(prefix);
    return text.size() >= prefix_len && text.compare(0, prefix_len, prefix) == 0;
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
            if (!parent.empty() &&
                std::filesystem::exists(parent, ec) &&
                std::filesystem::is_directory(parent, ec)) {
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
constexpr int kProjectScanTimeoutMs = 5000;

struct ProjectScanResult {
    unsigned long long generation = 0;
    std::string summary;
};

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

bool usesFreshReviewContext(std::string_view tag_prefix) {
    return startsWith(tag_prefix, "fenrus-review") ||
        startsWith(tag_prefix, "erasmus-review-") ||
        startsWith(tag_prefix, "oversight-") ||
        startsWith(tag_prefix, "fenrus-validation");
}

std::string readOnlyReviewRules() {
    return
        "This is a read-only review turn. Do not edit files, do not run build/test commands, "
        "do not change plans directly, and do not claim execution work happened in this turn. "
        "If a quick check is necessary, keep it read-only and minimal.";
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
        if (dis && dis->CtlType == ODT_TAB) {
            drawOwnerTab(dis);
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
            if (!shutting_down_ &&
                result->generation == project_scan_generation_.load() &&
                !result->summary.empty()) {
                project_summary_ = result->summary;
                ++token_metrics_.local_llm_calls;
                addChatLine(L"System", L"Indexed project: " + toWide(project_summary_), kDimText);
            }
        }
        return 0;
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
        if (target == task_label_ || target == launcher_label_ || target == model_label_ ||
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
    std::wstring mono_face = preferredMonospaceFace();

    font_ui_ = CreateFontW(ui_size, 0, 0, 0, FW_NORMAL, FALSE, FALSE, FALSE,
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

    default_profile_.preset = LaunchPreset::Codex;
    default_profile_.use_default = false;
    default_profile_.interactive_backend = SessionBackend::ConPty;
    default_profile_.dangerous_mode = true;
    shutting_down_ = false;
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
    network_available_ = probeNetworkAvailability();

    SetTimer(hwnd_, IDT_OUTPUT_POLL, 100, nullptr);
    SetTimer(hwnd_, IDT_AUTOMATION, 100, nullptr);
    SetTimer(hwnd_, IDT_TREE_REFRESH, 1000, nullptr);
    SetTimer(hwnd_, IDT_OVERSIGHT, 30000, nullptr);
    SetTimer(hwnd_, IDT_NETWORK, 5000, nullptr);

    addChatLine(L"Erasmus", L"Wizard Erasmus online. Codex is now the shared default launcher, and each agent can keep a live terminal session.", kErasmusColor);
    addChatLine(L"Fenrus", L"Fenrus online. I will review the plan, challenge weak assumptions, and validate the final result.", kFenrusColor);

    refreshDefaultLauncherUi();

    RECT rc{};
    GetClientRect(hwnd_, &rc);
    onSize(rc.right, rc.bottom);
}

void AppWindow::createToolbar(HWND parent, HINSTANCE hInst) {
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

    launcher_label_ = CreateWindowExW(0, L"STATIC", L"Launcher",
        WS_CHILD | WS_VISIBLE,
        0, 0, 0, 0, parent, nullptr, hInst, nullptr);
    SendMessageW(launcher_label_, WM_SETFONT, reinterpret_cast<WPARAM>(font_bold_), TRUE);

    launcher_combo_ = CreateWindowExW(0, WC_COMBOBOXW, L"",
        WS_CHILD | WS_VISIBLE | CBS_DROPDOWNLIST | WS_TABSTOP,
        0, 0, 0, 200, parent, reinterpret_cast<HMENU>(IDC_LAUNCHER_COMBO), hInst, nullptr);
    enableDarkChrome(launcher_combo_, L"DarkMode_CFD");
    SendMessageW(launcher_combo_, WM_SETFONT, reinterpret_cast<WPARAM>(font_ui_), TRUE);
    ComboBox_AddString(launcher_combo_, L"Codex");
    ComboBox_AddString(launcher_combo_, L"Claude (legacy)");
    ComboBox_AddString(launcher_combo_, L"Custom (legacy)");

    model_label_ = CreateWindowExW(0, L"STATIC", L"Model",
        WS_CHILD | WS_VISIBLE,
        0, 0, 0, 0, parent, nullptr, hInst, nullptr);
    SendMessageW(model_label_, WM_SETFONT, reinterpret_cast<WPARAM>(font_bold_), TRUE);

    model_edit_ = CreateWindowExW(0, L"EDIT", L"",
        WS_CHILD | WS_VISIBLE | ES_AUTOHSCROLL | WS_TABSTOP,
        0, 0, 0, 0, parent, reinterpret_cast<HMENU>(IDC_MODEL_EDIT), hInst, nullptr);
    enableDarkChrome(model_edit_);
    SendMessageW(model_edit_, WM_SETFONT, reinterpret_cast<WPARAM>(font_ui_), TRUE);
    SendMessageW(model_edit_, EM_SETMARGINS, EC_LEFTMARGIN | EC_RIGHTMARGIN, MAKELPARAM(8, 8));
    SendMessageW(model_edit_, EM_SETCUEBANNER, TRUE, reinterpret_cast<LPARAM>(L"Model override (optional)"));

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
        WS_CHILD | WS_VISIBLE | CBS_DROPDOWNLIST | WS_TABSTOP,
        0, 0, 0, 0, parent, reinterpret_cast<HMENU>(IDC_TERMINAL_MODE), hInst, nullptr);
    enableDarkChrome(terminal_mode_combo_);
    SendMessageW(terminal_mode_combo_, WM_SETFONT, reinterpret_cast<WPARAM>(font_ui_), TRUE);
    ComboBox_AddString(terminal_mode_combo_, L"Raw");
    ComboBox_AddString(terminal_mode_combo_, L"Mixed");
    ComboBox_AddString(terminal_mode_combo_, L"Readable");
    ComboBox_SetCurSel(terminal_mode_combo_, 2);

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
        if (auto* proc = latestProcessForAgent(selected_terminal_agent_id_)) {
            if (!proc->isDone()) {
                proc->sendInput(text, false);
            }
        }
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

void AppWindow::refreshContentZOrder() {
    auto raise = [](HWND hwnd) {
        if (hwnd) {
            SetWindowPos(hwnd, HWND_TOP, 0, 0, 0, 0,
                SWP_NOMOVE | SWP_NOSIZE | SWP_NOACTIVATE | SWP_NOOWNERZORDER);
        }
    };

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

    MoveWindow(task_label_, 12, 8, 180, 20, TRUE);
    MoveWindow(task_hint_label_, std::max(220, w - 392), 8, 380, 20, TRUE);
    MoveWindow(prompt_edit_, 12, 30, std::max(200, w - 108), 64, TRUE);
    MoveWindow(go_button_, w - 84, 30, 72, 64, TRUE);
    MoveWindow(launcher_label_, 12, 102, 120, 20, TRUE);
    MoveWindow(model_label_, 196, 102, 120, 20, TRUE);
    MoveWindow(command_label_, 544, 102, 190, 20, TRUE);
    MoveWindow(launcher_combo_, 12, 124, 170, 32, TRUE);
    MoveWindow(model_edit_, 196, 124, 164, 32, TRUE);
    MoveWindow(danger_check_, 372, 126, 160, 28, TRUE);
    MoveWindow(command_edit_, 544, 124, std::max(120, w - 556), 32, TRUE);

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

    std::wstring raw_command = trimCopy(controlText(command_edit_));
    if (profile.preset == LaunchPreset::Codex) {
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
        pollAutomation();
        agents_.pollOutput([this](AgentProcess* proc, const std::string&) {
            if (proc && selected_terminal_agent_id_ == resolveAgentIdForProcess(proc->id)) {
                if (current_tab_ == 1) {
                    renderSelectedTerminalReadable();
                }
            }
        });

        for (auto* proc : agents_.getAll()) {
            while (auto completed = proc->drainCompletedPrompt()) {
                handleCompletedPrompt(proc, *completed);
                pollAutomation();
            }
            if (proc->hasFinishedRun() && !proc->completionHandled) {
                handleAgentTermination(proc);
                proc->completionHandled = proc->hasFinishedRun();
                pollAutomation();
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
        std::wstring status = std::to_wstring(countTreeAgents(tree_agents_)) + L" agents";
        if (alive > 0) {
            status += L"  " + std::to_wstring(alive) + L" active sessions";
        }
        setStatusText(1, status);
        std::wstring mcp = L"MCP: " + toWide(mcp_status_) + L"  Trust: " + toWide(trust_status_);
        setStatusText(2, mcp);
        if (current_tab_ == 2 || phase_ == Phase::Complete || areAllTreeAgentsSettled()) {
            ensureSummaryVisibleContent();
        }
        break;
    }
    case IDT_OVERSIGHT: {
        maybeRunOversight(false);
        break;
    }
    case IDT_NETWORK:
        monitorConnectivityAndResume();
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
    shutting_down_ = true;
    ++project_scan_generation_;

    if (project_scan_thread_.joinable()) {
        project_scan_thread_.join();
    }

    appendRunLogEvent("run_end");
    shutdownAutomation();
    agents_.killAll();
    cleanupAutomationArtifactsOnExit();

    if (font_ui_) DeleteObject(font_ui_);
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

    if (tree_agents_.empty()) {
        addChatLine(L"User", text, kUserColor);
        addChatLine(L"System", L"Chat bootstrapped a new team run.", kDimText);
        onGoClicked(text);
        return;
    }

    addChatLine(L"User", text, kUserColor);
    if (isResumeCommand(text)) {
        if (resumePendingAgentPrompts(L"User", false) > 0) {
            return;
        }
    }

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
    for (auto* proc : const_cast<AgentManager&>(agents_).getAll()) {
        if (proc && resolveAgentIdForProcess(proc->id) == agent_id) {
            latest = proc;
        }
    }
    return latest;
}

bool AppWindow::hasPendingResume(const std::string& agent_id) const {
    return pending_agent_resumes_.find(agent_id) != pending_agent_resumes_.end();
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

std::string AppWindow::buildAgentAttentionSummary(const std::string& agent_id) const {
    std::vector<std::string> notes;
    auto pending_it = pending_agent_resumes_.find(agent_id);
    if (pending_it != pending_agent_resumes_.end()) {
        const PendingResume& pending = pending_it->second;
        std::ostringstream note;
        note << "paused after a Codex failure";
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
        if (proc->runDurationMs() >= kWorkerSoftRuntimeMs) {
            notes.push_back("run_seconds=" + std::to_string(proc->runDurationMs() / 1000ULL));
        }
        if (proc->idleDurationMs() >= kWorkerIdleRuntimeMs) {
            notes.push_back("idle_seconds=" + std::to_string(proc->idleDurationMs() / 1000ULL));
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

std::vector<std::string> AppWindow::leaderExecutionWorkerIds() const {
    std::vector<std::string> ids;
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
        return "supervising";
    case Phase::Synthesis:
        return leader_id == "erasmus" ? "synthesizing" : "supervising";
    case Phase::Validation:
        return leader_id == "fenrus" ? "reviewing" : "supervising";
    case Phase::Complete:
        return "complete";
    case Phase::Idle:
    default:
        return "waiting";
    }
}

bool AppWindow::isResumeCommand(const std::wstring& text) const {
    std::string normalized = toLowerCopy(normalizeWhitespace(toUtf8(text)));
    return normalized == "go on" ||
        normalized == "continue" ||
        normalized == "resume" ||
        normalized == "go ahead" ||
        normalized == "carry on";
}

bool AppWindow::probeNetworkAvailability() const {
    DWORD flags = 0;
    if (!InternetGetConnectedState(&flags, 0)) {
        return false;
    }
    return InternetCheckConnectionW(L"https://chatgpt.com", FLAG_ICC_FORCE_CONNECTION, 0) == TRUE;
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
        PendingResume pending = it->second;

        const TreeAgent* agent = findTreeAgent(tree_agents_, agent_id);
        std::wstring label = agent ? agent->label : toWide(agent_id);
        std::string role = agent ? agent->role : "worker";
        std::string cwd = target_project_path_.empty() ? "." : target_project_path_;
        AgentProcess* proc = ensureAgentSession(agent_id, label, role, cwd);
        if (!proc) {
            if (automatic_only) {
                it->second.resume_attempts += 1;
                it->second.wait_for_network = !network_available_;
                it->second.next_retry_tick =
                    now_tick + automaticResumeRetryDelayMs(it->second.resume_attempts);
                updateAgentStatus(agent_id, "paused");
            } else {
                addChatLine(L"System",
                    L"Failed to restart " + label + L" for continuation. The task remains paused.",
                    kErrorColor);
            }
            continue;
        }
        if (!proc->queuePrompt(pending.prompt, pending.tag)) {
            if (automatic_only) {
                it->second.resume_attempts += 1;
                it->second.wait_for_network = !network_available_;
                it->second.next_retry_tick =
                    now_tick + automaticResumeRetryDelayMs(it->second.resume_attempts);
                updateAgentStatus(agent_id, "paused");
            } else {
                addChatLine(L"System",
                    label + L" could not accept the resume request yet. The task remains paused.",
                    kErrorColor);
            }
            continue;
        }

        ++token_metrics_.total_agent_calls;
        std::wstring notice = L"Resuming " + label + L" after ";
        if (automatic_only) {
            if (pending.wait_for_network) {
                notice += L"network connectivity recovered.";
            } else {
                notice += L"a transient Codex failure.";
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
    bool was_online = network_available_;
    bool now_online = probeNetworkAvailability();
    network_available_ = now_online;

    if (now_online != was_online) {
        addChatLine(L"System",
            now_online ? L"Network connectivity restored." : L"Network connectivity lost.",
            kDimText);
    }
    if (now_online && !pending_agent_resumes_.empty()) {
        resumePendingAgentPrompts(L"System", true);
    }
}

std::string AppWindow::buildOversightPrompt(const std::string& supervisor_id) {
    std::vector<std::string> children = superviseeIds(supervisor_id);
    std::ostringstream prompt;
    prompt
        << "You are " << supervisor_id << " supervising a live Wizard Team App run.\n"
        << "Current phase: " << currentPhaseLabel() << ".\n"
        << strictSupervisionRules() << "\n";

    if (phase_ == Phase::Execution) {
        if (isLeaderId(supervisor_id)) {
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
                << "LEADER_NOTE | <short corrective note for " << peer_id << ">\n\n"
                << "Use REDIRECT or STOP when a worker is drifting, over-researching, blocked, or taking too long without producing the concrete requested artifact. "
                << "Treat paused Codex failures and workers stuck in sub-planning without launching subworkers as blocked. "
                << "The app will retry transient Codex failures automatically when possible, so only redirect or stop when the work itself should change. "
                << "Use LEADER_NOTE when the other leader is missing a concrete risk, overcomplicating the work, or should change emphasis. "
                << "Do not tell the other leader to stop. "
                << "Return only the worker lines and an optional LEADER_NOTE line. No extra prose.\n\n";

            prompt << "Peer leader state:\n";
            prompt << "=== " << peer_id << " ===\n";
            prompt << "status: " << peer_status << "\n";
            prompt << "attention: " << peer_attention << "\n";
            prompt << "recent_transcript:\n";
            prompt << (peer_transcript.empty() ? "<no transcript yet>" : peer_transcript) << "\n\n";
        } else {
            prompt
                << "Review the subworker progress below and decide whether each subworker should keep going, be redirected, or be stopped and restarted with a better instruction.\n\n"
                << "Use the exact child ids shown below when you answer, for example:\n";
            for (const auto& child_id : children) {
                prompt << child_id << ": CONTINUE\n";
            }
            prompt << "\nUse REDIRECT or STOP when a subworker is drifting, blocked, or taking too long without producing the requested artifact. "
                   << "Treat paused Codex failures as blocked. The app retries transient Codex failures automatically when possible, so only redirect or stop when the work itself should change. "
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
        << "LEADER_NOTE | <short corrective note for " << peer_id << ">\n"
        << "LEADER_NOTE | NONE\n\n"
        << "Do not tell the other leader to stop; give a concise adjustment they can incorporate on their next step.\n\n"
        << "Original task:\n" << current_task_utf8_ << "\n\n"
        << "Peer leader state:\n"
        << "=== " << peer_id << " ===\n"
        << "status: " << peer_status << "\n"
        << "attention: " << peer_attention << "\n"
        << "recent_transcript:\n"
        << (peer_transcript.empty() ? "<no transcript yet>" : peer_transcript) << "\n";
    return prompt.str();
}

bool AppWindow::maybeRunOversight(bool forced) {
    std::string supervisor_id;
    bool needs_supervision = forced;
    auto supervisor_available = [&](const std::string& candidate_id) {
        if (candidate_id.empty() || hasPendingResume(candidate_id)) {
            return false;
        }
        if (auto* proc = latestProcessForAgent(candidate_id); proc && proc->awaitingResponse()) {
            return false;
        }
        return true;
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
        size_t start_index = static_cast<size_t>(oversight_round_ % static_cast<int>(supervisors.size()));
        for (size_t offset = 0; offset < supervisors.size(); ++offset) {
            const std::string& candidate = supervisors[(start_index + offset) % supervisors.size()];
            if (supervisor_available(candidate)) {
                supervisor_id = candidate;
                break;
            }
        }
    } else if (phase_ == Phase::Synthesis) {
        if (!needs_supervision) {
            needs_supervision = oversight_round_ == 0 || agentNeedsRecoveryAttention("erasmus");
        }
        if (supervisor_available("fenrus")) {
            supervisor_id = "fenrus";
        }
    } else if (phase_ == Phase::Validation) {
        if (!needs_supervision) {
            needs_supervision = oversight_round_ == 0 || agentNeedsRecoveryAttention("fenrus");
        }
        if (supervisor_available("erasmus")) {
            supervisor_id = "erasmus";
        }
    } else {
        return false;
    }

    if (!needs_supervision || supervisor_id.empty()) {
        return false;
    }

    routePromptToAgent(supervisor_id, buildOversightPrompt(supervisor_id), L"System", false,
        "oversight-" + supervisor_id);
    updateAgentStatus(supervisor_id,
        isLeaderId(supervisor_id) ? leaderBaselineStatus(supervisor_id) : "supervising");
    ++oversight_round_;
    return true;
}

int AppWindow::applySupervisorDirectives(const std::string& supervisor_id, const std::string& response) {
    int applied = 0;
    for (const auto& directive : parseSupervisorDirectives(response, superviseeIds(supervisor_id))) {
        if (directive.mode == SupervisorDirectiveMode::Continue) {
            continue;
        }
        if (worker_finished_[directive.worker_id]) {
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
                toWide(supervisor_id) + L" wanted to redirect " + label +
                L" again, but it has not shown meaningful new output since the last "
                + std::to_wstring(kMaxRedirectsWithoutProgress) + L" redirects.",
                kErrorColor);
            continue;
        }

        auto* proc = latestProcessForAgent(directive.worker_id);
        if (proc && proc->usesCodexExecTransport() && proc->awaitingResponse()) {
            proc->interruptActiveRun("Supervisor " + supervisor_id + " redirected this worker.");
        }

        bool needs_subplan_revision = false;
        if (isPrimaryWorkerId(directive.worker_id)) {
            auto state_it = worker_subplan_states_.find(directive.worker_id);
            needs_subplan_revision = state_it != worker_subplan_states_.end() &&
                !state_it->second.subworkers_launched &&
                !state_it->second.synthesis_started &&
                !worker_finished_[directive.worker_id];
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
                message = toWide(supervisor_id) + L" sent " + label + L" back for sub-plan revision.";
            } else {
                message = toWide(supervisor_id) + L" redirected " + label + L"'s sub-plan.";
            }
        } else {
            std::wstring action = directive.mode == SupervisorDirectiveMode::Stop ? L"stopped and restarted" : L"redirected";
            message = toWide(supervisor_id) + L" " + action + L" " + label + L".";
        }
        addChatLine(L"System", message, kDimText);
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
        "Peer supervision note from " + leader_id + " inside Wizard Team App.\n\n"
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
        toWide(leader_id) + L" sent a supervision note to " + toWide(target_id) + L".",
        kDimText);
    return true;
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

    if (auto* current = latestProcessForAgent(id)) {
        if (!current->isDone()) {
            return current;
        }
    }

    std::string spawn_id = latestProcessForAgent(id) ? nextTag(id + "-session") : id;
    AgentProcess* proc = agents_.spawn(spawn_id, role, label, profile, "", cwd);
    if (proc && proc->status != AgentStatus::Error && proc->isInteractive()) {
        ++token_metrics_.interactive_sessions;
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
        bool resume_context = !usesFreshReviewContext(tag);
        if (!proc->queuePrompt(prompt, tag, resume_context)) {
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
    pending_agent_resumes_.erase(agent_id);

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
    } else {
        updateAgentStatus(agent_id, "working");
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
    worker_subplan_states_.clear();

    addChatLine(L"System", L"Workers are launching in live terminal sessions and planning their own sub-teams.", kDimText);
    addChatLine(L"Erasmus", L"Dispatching the approved subtasks to Worker 1, Worker 2, and Worker 3.", kErasmusColor);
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

    std::string prompt =
        "You are " + worker_id + " inside Wizard Team App. "
        "Plan your assigned work before execution. Break your assignment into exactly three concrete subworker tasks with headings "
        "Subworker 1, Subworker 2, and Subworker 3. "
        "Timebox reconnaissance aggressively: inspect only the minimum needed to delegate safely, then return the first workable three-way split in this response. "
        "Push deeper repo investigation into the subworkers instead of continuing to explore here. "
        "Do not execute the task yet. Keep the three subworker assignments non-overlapping and focused on directly finishing your assignment.\n\n"
        "Original task:\n" + current_task_utf8_ + "\n\n"
        "Your assignment from Erasmus:\n" + it->second.assignment;
    routePromptToAgent(worker_id, prompt, L"Erasmus", false, worker_id + "-plan");
    updateAgentStatus(worker_id, "planning");
}

void AppWindow::startWorkerSubplanReview(const std::string& worker_id) {
    auto it = worker_subplan_states_.find(worker_id);
    if (it == worker_subplan_states_.end()) {
        return;
    }

    std::string prompt =
        "You are Wizard Erasmus, reviewing " + worker_id + "'s sub-plan. "
        "Decide whether the worker's three-way delegation is concrete enough to execute. "
        "Start with the highest-risk gap you can verify quickly. If that is not enough for a clear decision, do one more narrow read-only check, then decide. Do not re-research the whole repository here. "
        "Call out missing coverage, overlap, or weak verification. " + readOnlyReviewRules() + " "
        "End with exactly one line: DECISION: APPROVE or DECISION: REVISE.\n\n"
        "Original task:\n" + current_task_utf8_ + "\n\n"
        "Worker assignment:\n" + it->second.assignment + "\n\n"
        "Worker sub-plan:\n" + it->second.plan;
    routePromptToAgent("erasmus", prompt, L"System", false, "erasmus-review-" + worker_id + "-subplan");
}

void AppWindow::finishWorkerSubplanReview(const std::string& worker_id) {
    auto it = worker_subplan_states_.find(worker_id);
    if (it == worker_subplan_states_.end()) {
        return;
    }

    bool wants_revision = it->second.erasmus_wants_revision || it->second.fenrus_wants_revision;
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
            "Current sub-plan:\n" + it->second.plan;
        routePromptToAgent(worker_id, revise_prompt, L"System", false, worker_id + "-plan-revise");
        updateAgentStatus(worker_id, "planning");
        return;
    }

    launchSubworkersFor(worker_id);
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

        std::string prompt =
            "You are " + child_id + " inside Wizard Team App. "
            "Execute your subtask directly in the target project. "
            "Do the work, verify the result with a direct check, then summarize the concrete changes you made. "
            "Only claim exact properties if you explicitly verified them.\n\n"
            "Original task:\n" + current_task_utf8_ + "\n\n"
            "Your parent worker assignment:\n" + it->second.assignment + "\n\n"
            "Approved worker sub-plan:\n" + it->second.plan + "\n\n"
            "Your subworker section:\n" + section;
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
        "You are " + worker_id + " inside Wizard Team App. "
        "Synthesize your subworker results into one concise report for Erasmus. "
        "State what was completed for your assignment, what you directly verified, and any remaining risk. "
        "Only claim facts supported by the subworker outputs.\n\n"
        "Original task:\n" + current_task_utf8_ + "\n\n"
        "Your assignment from Erasmus:\n" + it->second.assignment + "\n\n"
        "Subworker outputs:\n" + outputs.str();
    routePromptToAgent(worker_id, prompt, L"System", false, worker_id + "-synthesis");
    updateAgentStatus(worker_id, "synthesizing");
}

void AppWindow::onWorkersDone() {
    setPhase(Phase::Synthesis, "workers_done");
    oversight_round_ = 0;
    addChatLine(L"System", L"All worker task prompts completed. Erasmus is synthesizing the results.", kDimText);
    setStatusText(0, L"Synthesis phase");
    updateAgentStatus("erasmus", leaderBaselineStatus("erasmus"));
    updateAgentStatus("fenrus", leaderBaselineStatus("fenrus"));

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
    setPhase(Phase::Validation, "synthesis_done");
    oversight_round_ = 0;
    synthesis_result_ = synthesis;
    updateAgentStatus("erasmus", leaderBaselineStatus("erasmus"));
    updateAgentStatus("fenrus", leaderBaselineStatus("fenrus"));
    addChatLine(L"System", L"Fenrus is validating Erasmus's synthesis against the worker output.", kDimText);
    setStatusText(0, L"Validation phase");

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
    setPhase(Phase::Complete, "validation_done");
    validation_result_ = validation;
    updateAgentStatus("erasmus", leaderBaselineStatus("erasmus"));
    updateAgentStatus("fenrus", leaderBaselineStatus("fenrus"));
    addChatLine(L"System", L"Task complete. Summary is available in the Summary tab.", kDimText);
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
    }
    refreshTree();
}

void AppWindow::handleCompletedPrompt(AgentProcess* proc, const CompletedPrompt& prompt) {
    if (!proc) {
        return;
    }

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
    }

    const TreeAgent* agent = findTreeAgent(tree_agents_, base_id);
    std::wstring label = agent ? agent->label : proc->label;
    auto wants_revision = [](const std::string& text) {
        std::string lower = toLowerCopy(text);
        bool revise = lower.find("decision: revise") != std::string::npos;
        if (!revise && lower.find("decision: approve") == std::string::npos &&
            lower.find("decision: execute") == std::string::npos) {
            revise = lower.find("revise") != std::string::npos;
        }
        return revise;
    };
    auto restoreNonLeaderStatus = [&](const std::string& agent_id) {
        if (isPrimaryWorkerId(agent_id)) {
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
                return;
            }
        }
        updateAgentStatus(agent_id, worker_finished_[agent_id] ? "done" : "working");
    };

    if (startsWith(prompt.tag, "erasmus-plan") || startsWith(prompt.tag, "erasmus-adjust")) {
        erasmus_plan_ = prompt.response;
        erasmus_history_ += "\n" + prompt.response;
        addChatLine(L"Erasmus", toWide(prompt.response), color);
        plan_review_pending_ = true;
        updateAgentStatus("erasmus", leaderBaselineStatus("erasmus"));

        std::string review_prompt =
            "You are Fenrus, reviewing Erasmus's team plan. "
            "Call out concrete flaws. Decide whether the plan should execute now or must be revised first. "
            "Start with the highest-risk assumptions you can verify quickly. If that is not enough for a clear decision, do one more narrow read-only check, then decide. Do not re-audit the whole repository before answering. "
            + readOnlyReviewRules() + " "
            "End with exactly one line: DECISION: EXECUTE or DECISION: REVISE.\n\n"
            "Original task:\n" + current_task_utf8_ + "\n\n"
            "Plan:\n" + prompt.response;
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
            addChatLine(label, toWide(prompt.response), color);
            updateAgentStatus(worker_id, "planning");
            startWorkerSubplanReview(worker_id);
            return;
        }
    }

    if (startsWith(prompt.tag, "erasmus-review-") && prompt.tag.find("-subplan") != std::string::npos) {
        std::string worker_id = primaryWorkerIdFromTag(prompt.tag);
        if (!worker_id.empty()) {
            auto& state = worker_subplan_states_[worker_id];
            state.erasmus_review = prompt.response;
            state.erasmus_review_complete = true;
            state.erasmus_wants_revision = wants_revision(prompt.response);
            addChatLine(L"Erasmus", toWide(prompt.response), color);

            std::string review_prompt =
                "You are Fenrus, reviewing " + worker_id + "'s sub-plan. "
                "Decide whether the worker's three-way delegation is concrete enough to execute. "
                "Start with the highest-risk implementation gap you can verify quickly. If that is not enough for a clear decision, do one more narrow read-only check, then decide. Do not re-research the whole repository here. "
                "Call out missing coverage, overlap, or weak verification. " + readOnlyReviewRules() + " "
                "End with exactly one line: DECISION: APPROVE or DECISION: REVISE.\n\n"
                "Original task:\n" + current_task_utf8_ + "\n\n"
                "Worker assignment:\n" + state.assignment + "\n\n"
                "Worker sub-plan:\n" + state.plan + "\n\n"
                "Erasmus review:\n" + state.erasmus_review;
            routePromptToAgent("fenrus", review_prompt, L"System", false, "fenrus-review-" + worker_id + "-subplan");
            updateAgentStatus("erasmus", leaderBaselineStatus("erasmus"));
            updateAgentStatus("fenrus", leaderBaselineStatus("fenrus"));
            return;
        }
    }

    if (startsWith(prompt.tag, "fenrus-review-") && prompt.tag.find("-subplan") != std::string::npos) {
        std::string worker_id = primaryWorkerIdFromTag(prompt.tag);
        if (!worker_id.empty()) {
            auto& state = worker_subplan_states_[worker_id];
            state.fenrus_review = prompt.response;
            state.fenrus_review_complete = true;
            state.fenrus_wants_revision = wants_revision(prompt.response);
            addChatLine(L"Fenrus", toWide(prompt.response), color);
            updateAgentStatus("fenrus", leaderBaselineStatus("fenrus"));
            finishWorkerSubplanReview(worker_id);
            return;
        }
    }

    if (startsWith(prompt.tag, "fenrus-review")) {
        fenrus_history_ += "\n" + prompt.response;
        addChatLine(L"Fenrus", toWide(prompt.response), color);
        plan_review_pending_ = false;
        updateAgentStatus("fenrus", leaderBaselineStatus("fenrus"));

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
                "Return the revised plan in this response; do not continue broad repo exploration here.\n\n"
                "Fenrus review:\n" + prompt.response + "\n\nCurrent plan:\n" + erasmus_plan_;
            routePromptToAgent("erasmus", revise_prompt, L"System", false, "erasmus-adjust");
            updateAgentStatus("erasmus", leaderBaselineStatus("erasmus"));
        } else if (!workers_launched_) {
            spawnWorkers(erasmus_plan_);
        }
        return;
    }

    if (isSubworkerId(base_id) && startsWith(prompt.tag, base_id + "-")) {
        addChatLine(label, toWide(prompt.response), color);
        if (!worker_finished_[base_id]) {
            worker_finished_[base_id] = true;
        }
        updateAgentStatus(base_id, "done");
        std::string parent_worker = parentWorkerIdForSubworker(base_id);
        if (!parent_worker.empty() && areAllSubworkersDone(parent_worker)) {
            onSubworkersDone(parent_worker);
        }
        return;
    }

    if (isPrimaryWorkerId(base_id) && startsWith(prompt.tag, base_id + "-synthesis")) {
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

    if (startsWith(prompt.tag, "manual-") || startsWith(prompt.tag, "oversight-") ||
        startsWith(prompt.tag, "leader-note-")) {
        addChatLine(label, toWide(prompt.response), color);
        if (startsWith(prompt.tag, "oversight-") &&
            (phase_ == Phase::Execution || phase_ == Phase::Synthesis || phase_ == Phase::Validation)) {
            std::vector<SupervisorDirective> directives =
                parseSupervisorDirectives(prompt.response, superviseeIds(base_id));
            int interventions = 0;
            if (phase_ == Phase::Execution) {
                interventions = applySupervisorDirectives(base_id, prompt.response);
            }
            bool peer_note_sent = isLeaderId(base_id) && applyPeerLeaderNote(base_id, prompt.response);
            if (interventions > 0) {
                addChatLine(L"System",
                    toWide(base_id) + L" issued " + std::to_wstring(interventions) + L" supervisory correction(s).",
                    kDimText);
            }
            if (peer_note_sent) {
                addChatLine(L"System",
                    toWide(base_id) + L" also reviewed the other leader's work.",
                    kDimText);
            }
            if (!directives.empty() && interventions == 0 && !peer_note_sent) {
                addChatLine(L"System",
                    toWide(base_id) + L" supervised the run and kept all current supervisees on CONTINUE.",
                    kDimText);
            } else if (directives.empty() && !peer_note_sent) {
                addChatLine(L"System",
                    toWide(base_id) + L" supervision response was not actionable.",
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

void AppWindow::handleAgentTermination(AgentProcess* proc) {
    if (!proc) {
        return;
    }

    const std::string base_id = resolveAgentIdForProcess(proc->id);
    if (proc->usesCodexExecTransport()) {
        std::optional<FailedRun> failed = proc->failedRun();
        proc->finalizeFinishedRun();
        if (proc->status == AgentStatus::Error && phase_ != Phase::Complete) {
            std::wstring label = proc->label.empty() ? toWide(base_id) : proc->label;
            bool online_now = probeNetworkAvailability();
            unsigned long long now_tick = static_cast<unsigned long long>(GetTickCount64());
            network_available_ = online_now;
            if (failed && !failed->prompt.empty() && !failed->tag.empty()) {
                bool automatic_retry = failed->likely_transient || !online_now;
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
                std::wstring msg = label + L" paused after a Codex failure";
                if (pending.automatic_retry && pending.wait_for_network) {
                    msg += L". The app will retry automatically when network connectivity returns. Leaders will also see the pause during supervision, or you can type 'go on' in Chat or any terminal input.";
                } else if (pending.automatic_retry) {
                    msg += L". The app will retry automatically shortly. Leaders will also see the pause during supervision, or you can type 'go on' in Chat or any terminal input.";
                } else {
                    msg += L". Type 'go on' in Chat or any terminal input to retry this step, or let a leader redirect the work.";
                }
                updateAgentStatus(base_id, "paused");
                addChatLine(L"System", msg, kErrorColor);
            } else {
                addChatLine(L"System", label + L" Codex session failed.", kErrorColor);
                updateAgentStatus(base_id, "error");
            }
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

void AppWindow::renderSummaryView() {
    if (!summary_text_) {
        return;
    }

    clearRich(summary_text_);
    richAppend(summary_text_, L"SUMMARY\r\n", kAccent, true);
    richAppend(summary_text_, L"Outcome, worker results, validation, and run metrics.\r\n\r\n", kDimText, false);

    richAppend(summary_text_, L"## Task\r\n", kAccent, true);
    appendStructuredRichText(summary_text_, toWide(current_task_utf8_) + L"\r\n", kTextColor, false, true);
    if (!target_project_path_.empty()) {
        richAppend(summary_text_, L"\r\n## Target Project\r\n", kAccent, true);
        appendStructuredRichText(summary_text_, toWide(target_project_path_) + L"\r\n", kDimText, false, true);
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

    richAppend(summary_text_, L"## Erasmus Synthesis\r\n", kAccent, true);
    std::wstring synthesis_text = toWide(synthesis_result_);
    if (trimCopy(synthesis_text).empty()) {
        synthesis_text = L"No Erasmus synthesis was captured. The app reconstructed this summary from the available agent outputs.";
    }
    appendStructuredRichText(summary_text_, synthesis_text + L"\r\n", kErasmusColor, false, true);

    richAppend(summary_text_, L"\r\n## Fenrus Validation\r\n", kAccent, true);
    std::wstring validation_text = toWide(validation_result_);
    if (trimCopy(validation_text).empty()) {
        validation_text = L"No Fenrus validation was captured. The app reconstructed this summary from the available agent outputs.";
    }
    appendStructuredRichText(summary_text_, validation_text + L"\r\n", kFenrusColor, false, true);

    richAppend(summary_text_, L"\r\n## Metrics\r\n", kAccent, true);
    std::wostringstream metrics;
    metrics << L"- agent launches: " << token_metrics_.total_agent_calls << L"\r\n"
            << L"- interactive sessions: " << token_metrics_.interactive_sessions << L"\r\n"
            << L"- local preprocessing: " << token_metrics_.local_llm_calls << L"\r\n"
            << L"- fallbacks: " << token_metrics_.fallback_count << L"\r\n";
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
    if (phase_ != Phase::Complete && !settled) {
        return;
    }
    if (!summaryNeedsRefresh() && phase_ == Phase::Complete &&
        (!trimCopy(toWide(synthesis_result_)).empty() || !trimCopy(toWide(validation_result_)).empty())) {
        return;
    }

    if (synthesis_result_.empty()) {
        if (auto it = last_completed_response_.find("erasmus"); it != last_completed_response_.end()) {
            synthesis_result_ = it->second;
        }
    }
    if (validation_result_.empty()) {
        if (auto it = last_completed_response_.find("fenrus"); it != last_completed_response_.end()) {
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
        line = normalizeRichLine(trimCopy(line));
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

std::wstring AppWindow::buildTerminalMetaText(const std::string& agent_id) const {
    if (agent_id.empty()) {
        return L"No agent selected.";
    }
    std::wstring label = toWide(agent_id);
    std::wstring provider = L"none";
    std::wstring status = L"idle";
    std::wstring backend = L"n/a";
    if (const TreeAgent* agent = findTreeAgent(tree_agents_, agent_id)) {
        label = agent->label;
        if (!agent->status.empty()) {
            status = toWide(agent->status);
        }
    }
    if (auto* proc = latestProcessForAgent(agent_id)) {
        provider = toWide(proc->providerName());
        backend = proc->usesCodexExecTransport() ? L"Codex exec" :
            (proc->isInteractive() ? L"PTY" : L"legacy pipe");
        if (proc->status == AgentStatus::Error) {
            status = L"error";
        }
    }

    return label + L"  |  provider: " + provider +
        L"  |  backend: " + backend + L"  |  status: " + status;
}

void AppWindow::renderSelectedTerminalReadable() {
    if (!terminal_rich_) {
        return;
    }

    clearRich(terminal_rich_);
    richAppend(terminal_rich_, L"READABLE TERMINAL VIEW\r\n", kAccent, true);
    if (selected_terminal_agent_id_.empty()) {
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

void AppWindow::addChatLine(const std::wstring& sender, const std::wstring& text, COLORREF color) {
    std::lock_guard lock(chat_mutex_);
    chat_lines_.push_back({ sender, text, color });
    renderChatLine(chat_lines_.back());
    SendMessageW(chat_display_, WM_VSCROLL, SB_BOTTOM, 0);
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

    current_task_utf8_ = toUtf8(task);
    target_project_path_ = detectProjectPath(current_task_utf8_);
    erasmus_plan_.clear();
    erasmus_history_.clear();
    fenrus_history_.clear();
    project_summary_.clear();
    synthesis_result_.clear();
    validation_result_.clear();
    worker_finished_.clear();
    worker_subplan_states_.clear();
    last_completed_response_.clear();
    selected_agent_id_.clear();
    selected_terminal_agent_id_.clear();
    terminal_tab_order_.clear();
    clearRich(summary_text_);
    richAppend(summary_text_, L"SUMMARY\r\n", kAccent, true);
    richAppend(summary_text_, L"Waiting for the current team run to finish.\r\n", kDimText, false);
    finishRich(summary_text_);
    renderSelectedTerminalReadable();
    legacy_prompt_tags_.clear();
    legacy_prompt_agents_.clear();
    pending_agent_resumes_.clear();
    workers_done_ = 0;
    workers_errored_ = 0;
    workers_launched_ = false;
    oversight_round_ = 0;
    review_round_ = 0;
    setPhase(Phase::Planning, "task_started");
    plan_review_pending_ = false;
    leader_transcript_size_at_note_.clear();
    leader_last_peer_note_.clear();

    default_profile_ = buildProfileFromToolbar(false);

    tree_agents_.clear();
    TreeAgent erasmus{ "erasmus", L"Erasmus", "leader", "planning", {} };
    erasmus.children.push_back({ "worker-1", L"Worker 1", "worker", "waiting", {} });
    erasmus.children.push_back({ "worker-2", L"Worker 2", "worker", "waiting", {} });
    erasmus.children.push_back({ "worker-3", L"Worker 3", "worker", "waiting", {} });
    tree_agents_.push_back(std::move(erasmus));
    tree_agents_.push_back({ "fenrus", L"Fenrus", "leader", "waiting", {} });

    selected_agent_id_ = "erasmus";
    selected_terminal_agent_id_ = "erasmus";
    refreshTree();
    syncTerminalTabs();
    updateTerminalSelection();

    addChatLine(L"System", L"Creating team for: " + task, kDimText);
    unsigned long long project_scan_generation = ++project_scan_generation_;
    if (!target_project_path_.empty()) {
        addChatLine(L"System", L"Target project: " + toWide(target_project_path_), kDimText);
        HWND notify = hwnd_;
        std::string project_path = target_project_path_;
        project_scan_thread_ = std::thread([this, notify, project_path, project_scan_generation]() {
            json input;
            input["action"] = "scan";
            input["project_path"] = project_path;
            auto scan = agents_.runPythonScript("src/team_app/project_scanner.py", input.dump(), kProjectScanTimeoutMs);
            if (!scan.success || shutting_down_ ||
                project_scan_generation != project_scan_generation_.load()) {
                return;
            }
            try {
                auto parsed = json::parse(scan.json_output);
                if (!parsed.contains("structure_summary")) {
                    return;
                }
                auto summary = std::make_unique<ProjectScanResult>();
                summary->generation = project_scan_generation;
                summary->summary = parsed["structure_summary"].get<std::string>();
                if (notify && IsWindow(notify)) {
                    PostMessageW(notify, WM_TEAM_CREATED, 0, reinterpret_cast<LPARAM>(summary.release()));
                }
            } catch (...) {
                return;
            }
        });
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

    std::string erasmus_prompt =
        "You are Wizard Erasmus, leading a small software team in Team App. "
        "Create a concrete plan and break it into exactly three non-overlapping worker assignments. "
        "Use headings for Worker 1, Worker 2, and Worker 3. "
        "Timebox reconnaissance aggressively: inspect only the minimum needed to split the work safely, then produce the first workable plan in this response. "
        "Do not keep exploring once you can name the three workstreams; push deeper investigation into the workers. "
        "Do not ask for permission; proceed directly. "
        "This is the planning stage only: do not execute the task yet and do not claim the work is already complete.\n\n"
        "Task:\n" + current_task_utf8_ + project_note;

    addChatLine(L"System", L"Erasmus is creating the initial plan.", kDimText);
    setStatusText(0, L"Planning phase");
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
    if (const char* env = std::getenv("WIZARD_TEAM_APP_AUTOMATION_PREFIX")) {
        std::string value = trimCopy(std::string(env));
        if (!value.empty()) {
            automation_prefix_ = value;
        }
    }
    if (const char* env = std::getenv("WIZARD_TEAM_APP_KEEP_AUTOMATION_ARTIFACTS")) {
        keep_automation_artifacts_ = std::string_view(env) == "1";
    }
    const std::string session_name =
        automation_prefix_ + "_" + std::to_string(static_cast<unsigned int>(GetCurrentProcessId())) + "_" + timestampForFilename();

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
            std::filesystem::u8path(session_name);
    }
    if (run_artifact_dir_.empty()) {
        run_artifact_dir_ = defaultRunArtifactRoot() / std::filesystem::u8path(session_name);
    }
    std::error_code ec;
    std::filesystem::create_directories(artifact_dir_, ec);
    std::filesystem::create_directories(run_artifact_dir_, ec);
    std::string artifact_env = artifact_dir_.string();
    std::string run_artifact_env = run_artifact_dir_.string();
    _putenv_s("WIZARD_TEAM_APP_TEMP_DIR", artifact_env.c_str());
    _putenv_s("WIZARD_TEAM_APP_RUN_ARTIFACT_DIR", run_artifact_env.c_str());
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
        {"shutdown_reason", shutdown_reason_}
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

void AppWindow::setPhase(Phase phase, const std::string& reason) {
    if (phase_ == phase) {
        return;
    }
    phase_ = phase;
    appendRunLogEvent("phase_change", currentPhaseLabel() + (reason.empty() ? "" : " | " + reason));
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
    else if (key == "agent_force_codex") id = IDM_AGENT_FORCE_CODEX;
    else if (key == "agent_force_claude") id = IDM_AGENT_FORCE_CLAUDE;
    else if (key == "close_app") {
        PostMessageW(hwnd_, WM_CLOSE, 0, 0);
        return true;
    }
    else if (key == "force_oversight" || key == "trigger_oversight") {
        if (!maybeRunOversight(true)) {
            error = "oversight was not eligible in the current phase";
            return false;
        }
        return true;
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
    if (auto* proc = latestProcessForAgent(agent_id)) {
        std::lock_guard lock(proc->outputMutex);
        return proc->outputBuffer;
    }
    return {};
}

void AppWindow::pollAutomation() {
    std::ifstream input(automation_cmd_path_, std::ios::binary);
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

    appendFile(automation_resp_path_, resp.dump());
}

std::string AppWindow::buildSnapshot() {
    json snap;
    snap["status"] = "ok";
    snap["hwnd"] = static_cast<unsigned long long>(reinterpret_cast<uintptr_t>(hwnd_));
    snap["tab"] = current_tab_;
    snap["phase"] = currentPhaseLabel();
    snap["agents"] = countTreeAgents(tree_agents_);
    snap["chat_lines"] = chat_lines_.size();
    snap["prompt"] = toUtf8(controlText(prompt_edit_));
    snap["selected_agent"] = selected_agent_id_;
    snap["selected_terminal_id"] = selected_terminal_agent_id_;
    snap["terminal_tab_count"] = terminal_tab_order_.size();
    snap["terminal_mode"] = "readable";
    snap["terminal_show_low_signal"] = terminal_show_low_signal_;
    snap["mcp_status"] = mcp_status_;
    snap["trust_status"] = trust_status_;
    snap["pending_trust_project"] = pending_trust_project_;
    snap["headless_prompts"] = headless_prompts_;
    snap["background_launch_mode"] = background_launch_mode_;
    snap["network_available"] = network_available_;
    snap["pending_resumes"] = pending_agent_resumes_.size();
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
    snap["run_artifact_dir"] = run_artifact_dir_.u8string();
    snap["run_log_path"] = run_log_path_.u8string();
    snap["shutdown_reason"] = shutdown_reason_;
    snap["default_provider"] = launchPresetName(default_profile_.preset);
    snap["codex_cli_available"] = codexCliAvailable();
    snap["codex_cli_path"] = resolveCodexCliPath();

    json providers = json::object();
    json backends = json::object();
    json statuses = json::object();
    json children = json::object();
    std::function<void(const std::vector<TreeAgent>&)> append = [&](const std::vector<TreeAgent>& agents) {
        for (const auto& agent : agents) {
            LaunchProfile profile = profileForAgent(agent.id);
            providers[agent.id] = launchPresetName(profile.preset);
            backends[agent.id] = (profile.preset == LaunchPreset::Codex && profile.interactive_backend == SessionBackend::ConPty)
                ? "pty"
                : "legacy";
            statuses[agent.id] = agent.status;
            children[agent.id] = json::array();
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
    snap["tree_children_by_agent"] = children;
    return snap.dump();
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
