#include "terminal_control.h"

#include <windowsx.h>

#include <algorithm>
#include <cstring>
#include <string>

namespace team_app {

namespace {

constexpr wchar_t kTerminalClassName[] = L"WizardTeamTerminal";

std::string toUtf8(const std::wstring& ws) {
    if (ws.empty()) {
        return {};
    }
    int size = WideCharToMultiByte(CP_UTF8, 0, ws.c_str(), static_cast<int>(ws.size()),
                                   nullptr, 0, nullptr, nullptr);
    std::string out(static_cast<size_t>(size), '\0');
    WideCharToMultiByte(CP_UTF8, 0, ws.c_str(), static_cast<int>(ws.size()),
                        out.data(), size, nullptr, nullptr);
    return out;
}

} // namespace

bool TerminalControl::registerClass(HINSTANCE hinst) {
    static bool registered = false;
    if (registered) {
        return true;
    }

    WNDCLASSEXW wc = {};
    wc.cbSize = sizeof(wc);
    wc.lpfnWndProc = &TerminalControl::wndProc;
    wc.hInstance = hinst;
    wc.lpszClassName = kTerminalClassName;
    wc.hCursor = LoadCursor(nullptr, IDC_IBEAM);
    wc.hbrBackground = reinterpret_cast<HBRUSH>(GetStockObject(BLACK_BRUSH));
    registered = RegisterClassExW(&wc) != 0;
    return registered;
}

HWND TerminalControl::create(HWND parent, HINSTANCE hinst, int control_id) {
    registerClass(hinst);
    hwnd_ = CreateWindowExW(WS_EX_CLIENTEDGE, kTerminalClassName, L"",
        WS_CHILD | WS_VISIBLE | WS_TABSTOP,
        0, 0, 0, 0, parent, reinterpret_cast<HMENU>(static_cast<INT_PTR>(control_id)), hinst, this);
    return hwnd_;
}

void TerminalControl::setBuffer(TerminalBuffer* buffer) {
    buffer_ = buffer;
    scroll_offset_ = 0;
    invalidate();
}

void TerminalControl::setInputSink(std::function<void(const std::string&)> sink) {
    input_sink_ = std::move(sink);
}

void TerminalControl::setUiFont(HFONT font) {
    font_ = font;
    if (hwnd_) {
        SendMessage(hwnd_, WM_SETFONT, reinterpret_cast<WPARAM>(font_), TRUE);
        onSize();
    }
}

void TerminalControl::invalidate() {
    if (hwnd_) {
        InvalidateRect(hwnd_, nullptr, FALSE);
    }
}

LRESULT CALLBACK TerminalControl::wndProc(HWND hwnd, UINT msg, WPARAM wp, LPARAM lp) {
    auto* self = reinterpret_cast<TerminalControl*>(GetWindowLongPtrW(hwnd, GWLP_USERDATA));
    if (msg == WM_NCCREATE) {
        auto* cs = reinterpret_cast<CREATESTRUCTW*>(lp);
        self = reinterpret_cast<TerminalControl*>(cs->lpCreateParams);
        SetWindowLongPtrW(hwnd, GWLP_USERDATA, reinterpret_cast<LONG_PTR>(self));
        if (self) {
            self->hwnd_ = hwnd;
        }
    }
    if (self) {
        return self->handleMessage(hwnd, msg, wp, lp);
    }
    return DefWindowProcW(hwnd, msg, wp, lp);
}

LRESULT TerminalControl::handleMessage(HWND hwnd, UINT msg, WPARAM wp, LPARAM lp) {
    switch (msg) {
    case WM_SIZE:
        onSize();
        return 0;
    case WM_PAINT:
        onPaint();
        return 0;
    case WM_LBUTTONDOWN:
        SetFocus(hwnd);
        onMouseDown(GET_X_LPARAM(lp), GET_Y_LPARAM(lp));
        return 0;
    case WM_MOUSEMOVE:
        onMouseMove(GET_X_LPARAM(lp), GET_Y_LPARAM(lp), wp);
        return 0;
    case WM_LBUTTONUP:
        onMouseUp();
        return 0;
    case WM_MOUSEWHEEL:
        onMouseWheel(GET_WHEEL_DELTA_WPARAM(wp));
        return 0;
    case WM_CHAR:
        onChar(static_cast<wchar_t>(wp));
        return 0;
    case WM_KEYDOWN:
        onKeyDown(wp);
        return 0;
    }
    return DefWindowProcW(hwnd, msg, wp, lp);
}

void TerminalControl::onSize() {
    if (!hwnd_) {
        return;
    }

    HDC hdc = GetDC(hwnd_);
    HFONT old = font_ ? static_cast<HFONT>(SelectObject(hdc, font_)) : nullptr;
    TEXTMETRICW tm{};
    GetTextMetricsW(hdc, &tm);
    line_height_ = tm.tmHeight + tm.tmExternalLeading;
    char_width_ = tm.tmAveCharWidth;
    if (old) {
        SelectObject(hdc, old);
    }
    ReleaseDC(hwnd_, hdc);
}

TerminalControl::Position TerminalControl::hitTest(int x, int y) const {
    Position pos{};
    if (!buffer_) {
        return pos;
    }
    auto snap = buffer_->snapshot();
    RECT rc{};
    GetClientRect(hwnd_, &rc);
    int visible_rows = std::max(1, static_cast<int>(rc.bottom - rc.top) / std::max(line_height_, 1));
    int first_line = std::max(0, static_cast<int>(snap.lines.size()) - visible_rows - scroll_offset_);
    pos.line = static_cast<size_t>(std::clamp(first_line + (y / std::max(line_height_, 1)),
        0, std::max(0, static_cast<int>(snap.lines.size()) - 1)));
    pos.col = static_cast<size_t>(std::max(0, x / std::max(char_width_, 1)));
    if (!snap.lines.empty()) {
        pos.col = std::min(pos.col, snap.lines[pos.line].size());
    }
    return pos;
}

void TerminalControl::onMouseDown(int x, int y) {
    selecting_ = true;
    has_selection_ = true;
    sel_anchor_ = hitTest(x, y);
    sel_focus_ = sel_anchor_;
    SetCapture(hwnd_);
    invalidate();
}

void TerminalControl::onMouseMove(int x, int y, WPARAM flags) {
    if (!selecting_ || !(flags & MK_LBUTTON)) {
        return;
    }
    sel_focus_ = hitTest(x, y);
    invalidate();
}

void TerminalControl::onMouseUp() {
    if (selecting_) {
        selecting_ = false;
        ReleaseCapture();
        invalidate();
    }
}

void TerminalControl::onMouseWheel(short delta) {
    if (!buffer_) {
        return;
    }
    auto snap = buffer_->snapshot();
    RECT rc{};
    GetClientRect(hwnd_, &rc);
    int visible_rows = std::max(1, static_cast<int>(rc.bottom - rc.top) / std::max(line_height_, 1));
    int max_offset = std::max(0, static_cast<int>(snap.lines.size()) - visible_rows);
    scroll_offset_ = std::clamp(scroll_offset_ - (delta / WHEEL_DELTA) * 3, 0, max_offset);
    invalidate();
}

void TerminalControl::onChar(wchar_t ch) {
    if (!input_sink_) {
        return;
    }
    if (ch == VK_RETURN) {
        return;
    }
    if (ch >= 0x20 || ch == L'\t') {
        std::wstring ws(1, ch);
        input_sink_(toUtf8(ws));
    }
}

void TerminalControl::onKeyDown(WPARAM vk) {
    if ((GetKeyState(VK_CONTROL) & 0x8000) != 0) {
        if (vk == 'C') {
            copySelection();
        } else if (vk == 'V' && input_sink_) {
            if (OpenClipboard(hwnd_)) {
                HANDLE h = GetClipboardData(CF_UNICODETEXT);
                if (h) {
                    auto* ptr = static_cast<const wchar_t*>(GlobalLock(h));
                    if (ptr) {
                        input_sink_(toUtf8(ptr));
                        GlobalUnlock(h);
                    }
                }
                CloseClipboard();
            }
        }
        return;
    }

    if (!input_sink_) {
        return;
    }

    switch (vk) {
    case VK_RETURN:
        input_sink_("\r");
        break;
    case VK_BACK:
        input_sink_("\b");
        break;
    case VK_ESCAPE:
        input_sink_("\x1b");
        break;
    case VK_UP:
        input_sink_("\x1b[A");
        break;
    case VK_DOWN:
        input_sink_("\x1b[B");
        break;
    case VK_RIGHT:
        input_sink_("\x1b[C");
        break;
    case VK_LEFT:
        input_sink_("\x1b[D");
        break;
    default:
        break;
    }
}

void TerminalControl::copySelection() {
    if (!buffer_ || !has_selection_) {
        return;
    }
    auto text = buffer_->copyRange(sel_anchor_.line, sel_anchor_.col, sel_focus_.line, sel_focus_.col);
    if (text.empty() || !OpenClipboard(hwnd_)) {
        return;
    }
    EmptyClipboard();
    size_t bytes = (text.size() + 1) * sizeof(wchar_t);
    HGLOBAL mem = GlobalAlloc(GMEM_MOVEABLE, bytes);
    if (mem) {
        auto* ptr = static_cast<wchar_t*>(GlobalLock(mem));
        if (ptr) {
            std::memcpy(ptr, text.c_str(), bytes);
            GlobalUnlock(mem);
            SetClipboardData(CF_UNICODETEXT, mem);
        } else {
            GlobalFree(mem);
        }
    }
    CloseClipboard();
}

void TerminalControl::onPaint() {
    PAINTSTRUCT ps{};
    HDC hdc = BeginPaint(hwnd_, &ps);
    RECT rc{};
    GetClientRect(hwnd_, &rc);

    HBRUSH bg = CreateSolidBrush(RGB(12, 14, 20));
    FillRect(hdc, &rc, bg);
    DeleteObject(bg);

    SetBkMode(hdc, OPAQUE);
    HFONT old_font = font_ ? static_cast<HFONT>(SelectObject(hdc, font_)) : nullptr;

    if (buffer_) {
        auto snap = buffer_->snapshot();
        int visible_rows = std::max(1, static_cast<int>(rc.bottom - rc.top) / std::max(line_height_, 1));
        int first_line = std::max(0, static_cast<int>(snap.lines.size()) - visible_rows - scroll_offset_);

        for (int row = 0; row < visible_rows; ++row) {
            int line_index = first_line + row;
            if (line_index < 0 || line_index >= static_cast<int>(snap.lines.size())) {
                continue;
            }
            const auto& line = snap.lines[static_cast<size_t>(line_index)];
            int x = 0;
            size_t col = 0;
            while (col < line.size()) {
                TerminalStyle style = line[col].style;
                std::wstring text;
                while (col < line.size() &&
                       line[col].style.fg == style.fg &&
                       line[col].style.bg == style.bg &&
                       line[col].style.bold == style.bold) {
                    text.push_back(line[col].ch);
                    ++col;
                }
                SetTextColor(hdc, style.fg);
                SetBkColor(hdc, style.bg);
                RECT fill_rc{ x, row * line_height_, rc.right, (row + 1) * line_height_ };
                HBRUSH run_bg = CreateSolidBrush(style.bg);
                FillRect(hdc, &fill_rc, run_bg);
                DeleteObject(run_bg);
                TextOutW(hdc, x, row * line_height_, text.c_str(), static_cast<int>(text.size()));
                x += static_cast<int>(text.size()) * char_width_;
            }
        }
    }

    if (old_font) {
        SelectObject(hdc, old_font);
    }

    EndPaint(hwnd_, &ps);
}

} // namespace team_app
