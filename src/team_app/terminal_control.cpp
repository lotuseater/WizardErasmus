#include "terminal_control.h"

#include <windowsx.h>

#include <algorithm>
#include <cstring>
#include <string>

namespace team_app {

namespace {

constexpr wchar_t kTerminalClassName[] = L"WizardTeamTerminal";
constexpr COLORREF kTerminalBg = RGB(0, 0, 0);
constexpr COLORREF kTerminalInnerBg = RGB(0, 8, 10);
constexpr COLORREF kTerminalRowGlow = RGB(0, 14, 16);
constexpr COLORREF kTerminalBorder = RGB(0, 168, 180);
constexpr COLORREF kTerminalInnerBorder = RGB(255, 224, 96);
constexpr COLORREF kTerminalFocusBorder = RGB(255, 0, 255);
constexpr COLORREF kTerminalHint = RGB(120, 236, 220);
constexpr COLORREF kSelectionBg = RGB(92, 22, 84);
constexpr COLORREF kSelectionFg = RGB(255, 255, 190);
constexpr COLORREF kCursorBg = RGB(255, 224, 96);
constexpr COLORREF kCursorFg = RGB(0, 0, 0);
constexpr COLORREF kScrollbarTrack = RGB(0, 18, 24);
constexpr COLORREF kScrollbarTrackHover = RGB(0, 28, 36);
constexpr COLORREF kScrollbarTrackEdge = RGB(0, 58, 72);
constexpr COLORREF kScrollbarThumb = RGB(0, 176, 190);
constexpr COLORREF kScrollbarThumbHover = RGB(42, 212, 226);
constexpr COLORREF kScrollbarThumbGlow = RGB(255, 228, 112);
constexpr COLORREF kScrollbarGrip = RGB(0, 22, 28);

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

COLORREF brightenColor(COLORREF color, int delta) {
    return RGB(
        std::min(255, static_cast<int>(GetRValue(color)) + delta),
        std::min(255, static_cast<int>(GetGValue(color)) + delta),
        std::min(255, static_cast<int>(GetBValue(color)) + delta));
}

COLORREF dimColor(COLORREF color, int delta) {
    return RGB(
        std::max(0, static_cast<int>(GetRValue(color)) - delta),
        std::max(0, static_cast<int>(GetGValue(color)) - delta),
        std::max(0, static_cast<int>(GetBValue(color)) - delta));
}

void fillSolidRect(HDC hdc, const RECT& rc, COLORREF color) {
    HBRUSH brush = CreateSolidBrush(color);
    FillRect(hdc, &rc, brush);
    DeleteObject(brush);
}

void frameSolidRect(HDC hdc, const RECT& rc, COLORREF color) {
    HBRUSH brush = CreateSolidBrush(color);
    FrameRect(hdc, &rc, brush);
    DeleteObject(brush);
}

bool pointInRect(const RECT& rc, int x, int y) {
    return x >= rc.left && x < rc.right && y >= rc.top && y < rc.bottom;
}

void drawScrollbarGrip(HDC hdc, const RECT& thumb, COLORREF color) {
    const int thumb_height = static_cast<int>(thumb.bottom - thumb.top);
    if (thumb_height < 24) {
        return;
    }
    const int grip_width = std::max(2, static_cast<int>(thumb.right - thumb.left) - 6);
    const int grip_left =
        thumb.left + ((static_cast<int>(thumb.right - thumb.left) - grip_width) / 2);
    const int center_y = thumb.top + (thumb_height / 2);
    for (int offset : {-4, 0, 4}) {
        RECT grip{
            grip_left,
            center_y + offset,
            grip_left + grip_width,
            center_y + offset + 1,
        };
        fillSolidRect(hdc, grip, color);
    }
}

bool isBefore(const TerminalControl::Position& lhs, const TerminalControl::Position& rhs) {
    return lhs.line < rhs.line || (lhs.line == rhs.line && lhs.col < rhs.col);
}

bool isSelectedCell(const TerminalControl::Position& start,
                    const TerminalControl::Position& end,
                    size_t line,
                    size_t col) {
    const TerminalControl::Position current{ line, col };
    return !isBefore(current, start) && isBefore(current, end);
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
    hwnd_ = CreateWindowExW(0, kTerminalClassName, L"",
        WS_CHILD | WS_VISIBLE | WS_TABSTOP | WS_CLIPSIBLINGS,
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

void TerminalControl::setBoldFont(HFONT font) {
    bold_font_ = font;
    invalidate();
}

void TerminalControl::invalidate() {
    if (hwnd_) {
        InvalidateRect(hwnd_, nullptr, FALSE);
    }
}

int TerminalControl::visibleCols() const {
    if (!hwnd_) {
        return 1;
    }
    RECT rc{};
    GetClientRect(hwnd_, &rc);
    const int scrollbar_width = isScrollbarVisible() ? (kScrollbarWidth + kScrollbarMargin) : 0;
    const int width = static_cast<int>(rc.right - rc.left) - scrollbar_width;
    return std::max(1, (width - (kPaddingX * 2)) / std::max(char_width_, 1));
}

int TerminalControl::visibleRows() const {
    if (!hwnd_) {
        return 1;
    }
    RECT rc{};
    GetClientRect(hwnd_, &rc);
    const int height = static_cast<int>(rc.bottom - rc.top);
    return std::max(1, (height - (kPaddingY * 2)) / std::max(line_height_, 1));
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
    case WM_ERASEBKGND:
        return 1;
    case WM_SETFOCUS:
        has_focus_ = true;
        invalidate();
        return 0;
    case WM_KILLFOCUS:
        has_focus_ = false;
        invalidate();
        return 0;
    case WM_GETDLGCODE:
        return DLGC_WANTARROWS | DLGC_WANTCHARS | DLGC_WANTTAB;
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
    case WM_MOUSELEAVE:
        onMouseLeave();
        return 0;
    case WM_MOUSEWHEEL:
        onMouseWheel(GET_WHEEL_DELTA_WPARAM(wp));
        return 0;
    case WM_SETCURSOR:
        if (LOWORD(lp) == HTCLIENT) {
            POINT cursor{};
            GetCursorPos(&cursor);
            ScreenToClient(hwnd, &cursor);
            if (isPointInScrollbar(cursor.x, cursor.y)) {
                SetCursor(LoadCursor(nullptr, IDC_HAND));
                return TRUE;
            }
        }
        break;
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
    SIZE sample{};
    constexpr wchar_t kMeasure[] = L"MMMMMMMMMM";
    constexpr int kMeasureLen = 10;
    if (GetTextExtentPoint32W(hdc, kMeasure, kMeasureLen, &sample) && sample.cx > 0) {
        char_width_ = std::max(1, static_cast<int>(sample.cx) / kMeasureLen);
    } else {
        char_width_ = std::max(1, static_cast<int>(tm.tmAveCharWidth));
    }
    if (old) {
        SelectObject(hdc, old);
    }
    ReleaseDC(hwnd_, hdc);
}

bool TerminalControl::isScrollbarVisible() const {
    if (!buffer_) {
        return false;
    }
    auto snap = buffer_->snapshot();
    return static_cast<int>(snap.lines.size()) > visibleRows();
}

RECT TerminalControl::scrollbarTrackRect() const {
    RECT rc{};
    if (!hwnd_) {
        return rc;
    }
    GetClientRect(hwnd_, &rc);
    rc.left = std::max(rc.left, rc.right - kScrollbarWidth - kScrollbarMargin);
    rc.right = std::max(rc.left + kScrollbarWidth, rc.right - kScrollbarMargin);
    rc.top += kPaddingY;
    rc.bottom -= kPaddingY;
    return rc;
}

RECT TerminalControl::scrollbarThumbRect() const {
    RECT track = scrollbarTrackRect();
    if (!buffer_ || !isScrollbarVisible()) {
        return track;
    }
    auto snap = buffer_->snapshot();
    const int track_height = std::max(1, static_cast<int>(track.bottom - track.top));
    const int visible_rows = std::max(1, visibleRows());
    const int total_lines = std::max(1, static_cast<int>(snap.lines.size()));
    const int thumb_height = std::clamp(
        (track_height * visible_rows) / total_lines,
        kScrollbarMinThumbHeight,
        track_height);
    const int thumb_top = thumbTopForScrollOffset(scroll_offset_);
    return RECT{ track.left, thumb_top, track.right, thumb_top + thumb_height };
}

int TerminalControl::thumbTopForScrollOffset(int scroll_offset) const {
    RECT track = scrollbarTrackRect();
    if (!buffer_ || !isScrollbarVisible()) {
        return static_cast<int>(track.top);
    }

    auto snap = buffer_->snapshot();
    const int track_height = std::max(1, static_cast<int>(track.bottom - track.top));
    const int visible_rows = std::max(1, visibleRows());
    const int total_lines = std::max(1, static_cast<int>(snap.lines.size()));
    const int thumb_height = std::clamp(
        (track_height * visible_rows) / total_lines,
        kScrollbarMinThumbHeight,
        track_height);
    const int max_offset = std::max(0, static_cast<int>(snap.lines.size()) - visible_rows);
    if (max_offset <= 0) {
        return static_cast<int>(track.top);
    }

    const int travel = std::max(0, static_cast<int>(track_height - thumb_height));
    const int scroll_from_top = max_offset - std::clamp(scroll_offset, 0, max_offset);
    return static_cast<int>(track.top + ((travel * scroll_from_top) / max_offset));
}

bool TerminalControl::isPointInScrollbar(int x, int y) const {
    if (!isScrollbarVisible()) {
        return false;
    }
    const RECT track = scrollbarTrackRect();
    return x >= track.left && x < track.right && y >= track.top && y < track.bottom;
}

void TerminalControl::syncScrollOffsetFromThumbTop(int thumb_top) {
    if (!buffer_) {
        return;
    }
    auto snap = buffer_->snapshot();
    const int visible_rows = std::max(1, visibleRows());
    const int max_offset = std::max(0, static_cast<int>(snap.lines.size()) - visible_rows);
    if (max_offset <= 0) {
        scroll_offset_ = 0;
        return;
    }
    const RECT track = scrollbarTrackRect();
    const RECT thumb = scrollbarThumbRect();
    const int travel = std::max(1, static_cast<int>((track.bottom - track.top) - (thumb.bottom - thumb.top)));
    const int clamped_top = std::clamp(
        thumb_top,
        static_cast<int>(track.top),
        static_cast<int>(track.bottom - (thumb.bottom - thumb.top)));
    const int scroll_from_top = ((clamped_top - static_cast<int>(track.top)) * max_offset) / travel;
    scroll_offset_ = std::clamp(max_offset - scroll_from_top, 0, max_offset);
}

TerminalControl::Position TerminalControl::hitTest(int x, int y) const {
    Position pos{};
    if (!buffer_) {
        return pos;
    }
    auto snap = buffer_->snapshot();
    RECT rc{};
    GetClientRect(hwnd_, &rc);
    int visible_rows = visibleRows();
    int first_line = std::max(0, static_cast<int>(snap.lines.size()) - visible_rows - scroll_offset_);
    int local_y = std::max(0, y - kPaddingY);
    int local_x = std::max(0, x - kPaddingX);
    pos.line = static_cast<size_t>(std::clamp(first_line + (local_y / std::max(line_height_, 1)),
        0, std::max(0, static_cast<int>(snap.lines.size()) - 1)));
    pos.col = static_cast<size_t>(std::max(0, local_x / std::max(char_width_, 1)));
    if (!snap.lines.empty()) {
        pos.col = std::min(pos.col, snap.lines[pos.line].size());
    }
    return pos;
}

void TerminalControl::onMouseDown(int x, int y) {
    if (isPointInScrollbar(x, y)) {
        SetFocus(hwnd_);
        const RECT thumb = scrollbarThumbRect();
        if (pointInRect(thumb, x, y)) {
            dragging_scrollbar_ = true;
            drag_scroll_anchor_y_ = y;
            drag_scroll_anchor_offset_ = scroll_offset_;
            SetCapture(hwnd_);
        } else if (buffer_) {
            const int thumb_height = std::max(1, static_cast<int>(thumb.bottom - thumb.top));
            syncScrollOffsetFromThumbTop(y - (thumb_height / 2));
            invalidate();
        }
        return;
    }
    selecting_ = true;
    has_selection_ = true;
    sel_anchor_ = hitTest(x, y);
    sel_focus_ = sel_anchor_;
    SetCapture(hwnd_);
    invalidate();
}

void TerminalControl::onMouseMove(int x, int y, WPARAM flags) {
    if (!tracking_mouse_leave_ && hwnd_) {
        TRACKMOUSEEVENT track_mouse{};
        track_mouse.cbSize = sizeof(track_mouse);
        track_mouse.dwFlags = TME_LEAVE;
        track_mouse.hwndTrack = hwnd_;
        tracking_mouse_leave_ = TrackMouseEvent(&track_mouse) != FALSE;
    }

    const bool was_hover = scrollbar_hover_;
    const bool was_thumb_hover = scrollbar_thumb_hover_;
    if (isScrollbarVisible()) {
        scrollbar_hover_ = isPointInScrollbar(x, y);
        scrollbar_thumb_hover_ = scrollbar_hover_ && pointInRect(scrollbarThumbRect(), x, y);
    } else {
        scrollbar_hover_ = false;
        scrollbar_thumb_hover_ = false;
    }
    if (was_hover != scrollbar_hover_ || was_thumb_hover != scrollbar_thumb_hover_) {
        invalidate();
    }

    if (dragging_scrollbar_) {
        const int anchor_thumb_top = thumbTopForScrollOffset(drag_scroll_anchor_offset_);
        syncScrollOffsetFromThumbTop(anchor_thumb_top + (y - drag_scroll_anchor_y_));
        invalidate();
        return;
    }
    if (!selecting_ || !(flags & MK_LBUTTON)) {
        return;
    }
    sel_focus_ = hitTest(x, y);
    invalidate();
}

void TerminalControl::onMouseUp() {
    if (dragging_scrollbar_) {
        dragging_scrollbar_ = false;
        ReleaseCapture();
        invalidate();
        return;
    }
    if (selecting_) {
        selecting_ = false;
        ReleaseCapture();
        invalidate();
    }
}

void TerminalControl::onMouseLeave() {
    tracking_mouse_leave_ = false;
    if (!scrollbar_hover_ && !scrollbar_thumb_hover_) {
        return;
    }
    scrollbar_hover_ = false;
    scrollbar_thumb_hover_ = false;
    invalidate();
}

void TerminalControl::onMouseWheel(short delta) {
    if (!buffer_) {
        return;
    }
    auto snap = buffer_->snapshot();
    RECT rc{};
    GetClientRect(hwnd_, &rc);
    int visible_rows = visibleRows();
    int max_offset = std::max(0, static_cast<int>(snap.lines.size()) - visible_rows);
    scroll_offset_ = std::clamp(scroll_offset_ + (delta / WHEEL_DELTA) * 3, 0, max_offset);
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
    const int width = std::max(1, static_cast<int>(rc.right - rc.left));
    const int height = std::max(1, static_cast<int>(rc.bottom - rc.top));
    HDC mem_dc = CreateCompatibleDC(hdc);
    HBITMAP mem_bmp = CreateCompatibleBitmap(hdc, width, height);
    HBITMAP old_bmp = static_cast<HBITMAP>(SelectObject(mem_dc, mem_bmp));

    fillSolidRect(mem_dc, rc, kTerminalBg);
    frameSolidRect(mem_dc, rc, kTerminalBorder);

    RECT inner_frame{ rc.left + 1, rc.top + 1, rc.right - 1, rc.bottom - 1 };
    frameSolidRect(mem_dc, inner_frame, has_focus_ ? kTerminalFocusBorder : kTerminalInnerBorder);

    RECT inner{
        rc.left + 2,
        rc.top + 2,
        rc.right - 2,
        rc.bottom - 2,
    };
    fillSolidRect(mem_dc, inner, kTerminalInnerBg);

    RECT top_glow{ inner.left, inner.top, inner.right, std::min(inner.bottom, inner.top + 3) };
    fillSolidRect(mem_dc, top_glow, has_focus_ ? kTerminalFocusBorder : kTerminalBorder);

    SetBkMode(mem_dc, OPAQUE);
    HFONT active_font = font_;
    HFONT old_font = active_font ? static_cast<HFONT>(SelectObject(mem_dc, active_font)) : nullptr;

    if (!buffer_) {
        SetBkMode(mem_dc, TRANSPARENT);
        SetTextColor(mem_dc, kTerminalHint);
        RECT hint_rect{
            rc.left + kPaddingX,
            rc.top + kPaddingY,
            rc.right - kPaddingX,
            rc.bottom - kPaddingY,
        };
        DrawTextW(mem_dc,
            L"NO SIGNAL  //  Select an agent terminal to watch the live PTY session.",
            -1,
            &hint_rect,
            DT_CENTER | DT_VCENTER | DT_SINGLELINE | DT_END_ELLIPSIS);
    } else {
        auto snap = buffer_->snapshot();
        const int visible_rows = visibleRows();
        const int visible_cols = visibleCols();
        const int first_line = std::max(0, static_cast<int>(snap.lines.size()) - visible_rows - scroll_offset_);
        const int scrollback_offset = snap.using_alt_screen ? 0 : std::max(0, static_cast<int>(snap.lines.size()) - snap.rows);

        Position start = sel_anchor_;
        Position end = sel_focus_;
        if (has_selection_ && isBefore(end, start)) {
            std::swap(start, end);
        }
        const bool has_selection = has_selection_ && isBefore(start, end);

        for (int row = 0; row < visible_rows; ++row) {
            const int line_index = first_line + row;
            const int y = kPaddingY + (row * line_height_);
            const COLORREF row_fill = (row % 2 == 0) ? kTerminalInnerBg : kTerminalRowGlow;
            RECT row_rect{
                kPaddingX,
                y,
                isScrollbarVisible()
                    ? std::max(kPaddingX, static_cast<int>(scrollbarTrackRect().left - kScrollbarMargin))
                    : std::max(kPaddingX, static_cast<int>(rc.right) - kPaddingX),
                y + line_height_,
            };
            fillSolidRect(mem_dc, row_rect, row_fill);

            if (line_index < 0 || line_index >= static_cast<int>(snap.lines.size())) {
                continue;
            }

            const auto& line = snap.lines[static_cast<size_t>(line_index)];
            for (int col = 0; col < visible_cols; ++col) {
                const int x = kPaddingX + (col * char_width_);
                RECT cell_rect{
                    x,
                    y,
                    x + char_width_,
                    y + line_height_,
                };

                TerminalCell cell{};
                if (col < static_cast<int>(line.size())) {
                    cell = line[static_cast<size_t>(col)];
                } else {
                    cell.style = TerminalStyle{};
                }

                const bool selected = has_selection &&
                    isSelectedCell(start, end, static_cast<size_t>(line_index), static_cast<size_t>(col));
                COLORREF base_bg = cell.style.bg == RGB(0, 0, 0) ? row_fill : cell.style.bg;
                COLORREF bg_color = selected ? kSelectionBg : base_bg;
                COLORREF fg_color = selected ? kSelectionFg : cell.style.fg;
                if (cell.style.bold) {
                    fg_color = brightenColor(fg_color, 24);
                } else if (!selected && fg_color == RGB(0, 255, 170)) {
                    fg_color = brightenColor(fg_color, 8);
                }

                HFONT desired_font = (cell.style.bold && bold_font_) ? bold_font_ : font_;
                if (desired_font && desired_font != active_font) {
                    SelectObject(mem_dc, desired_font);
                    active_font = desired_font;
                }

                wchar_t ch = cell.ch == L'\0' ? L' ' : cell.ch;
                SetBkColor(mem_dc, bg_color);
                SetTextColor(mem_dc, fg_color);
                ExtTextOutW(mem_dc, cell_rect.left, cell_rect.top, ETO_OPAQUE | ETO_CLIPPED, &cell_rect, &ch, 1, nullptr);
            }
        }

        if (has_focus_ && snap.cursor_visible) {
            const int cursor_line = scrollback_offset + snap.cursor_row;
            if (cursor_line >= first_line && cursor_line < first_line + visible_rows &&
                snap.cursor_col >= 0 && snap.cursor_col < visible_cols) {
                const int view_row = cursor_line - first_line;
                RECT cursor_rect{
                    kPaddingX + (snap.cursor_col * char_width_),
                    kPaddingY + (view_row * line_height_),
                    kPaddingX + ((snap.cursor_col + 1) * char_width_),
                    kPaddingY + ((view_row + 1) * line_height_),
                };

                wchar_t cursor_char = L' ';
                if (cursor_line >= 0 && cursor_line < static_cast<int>(snap.lines.size())) {
                    const auto& line = snap.lines[static_cast<size_t>(cursor_line)];
                    if (snap.cursor_col < static_cast<int>(line.size()) && line[static_cast<size_t>(snap.cursor_col)].ch != L'\0') {
                        cursor_char = line[static_cast<size_t>(snap.cursor_col)].ch;
                    }
                }

                RECT glow_rect = cursor_rect;
                InflateRect(&glow_rect, 1, 1);
                fillSolidRect(mem_dc, glow_rect, dimColor(kCursorBg, 80));
                if (font_ && active_font != font_) {
                    SelectObject(mem_dc, font_);
                    active_font = font_;
                }
                SetBkColor(mem_dc, kCursorBg);
                SetTextColor(mem_dc, kCursorFg);
                ExtTextOutW(mem_dc, cursor_rect.left, cursor_rect.top, ETO_OPAQUE | ETO_CLIPPED, &cursor_rect, &cursor_char, 1, nullptr);
            }
        }

        if (isScrollbarVisible()) {
            const RECT track = scrollbarTrackRect();
            const RECT thumb = scrollbarThumbRect();
            fillSolidRect(mem_dc, track, scrollbar_hover_ ? kScrollbarTrackHover : kScrollbarTrack);
            frameSolidRect(mem_dc, track, scrollbar_hover_ ? kScrollbarThumb : kScrollbarTrackEdge);
            fillSolidRect(mem_dc, thumb,
                dragging_scrollbar_ ? kScrollbarThumbGlow :
                (scrollbar_thumb_hover_ ? kScrollbarThumbHover : kScrollbarThumb));
            frameSolidRect(mem_dc, thumb, has_focus_ ? kTerminalFocusBorder : kTerminalInnerBorder);
            drawScrollbarGrip(mem_dc, thumb, dragging_scrollbar_ ? kScrollbarGrip : kTerminalInnerBg);
        }
    }

    if (old_font) {
        SelectObject(mem_dc, old_font);
    }

    BitBlt(hdc, 0, 0, width, height, mem_dc, 0, 0, SRCCOPY);
    SelectObject(mem_dc, old_bmp);
    DeleteObject(mem_bmp);
    DeleteDC(mem_dc);
    EndPaint(hwnd_, &ps);
}

} // namespace team_app
