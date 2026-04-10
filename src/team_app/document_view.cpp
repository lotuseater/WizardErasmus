#include "document_view.h"

#include <windowsx.h>

#include <algorithm>
#include <cstring>

namespace team_app {

namespace {

constexpr wchar_t kDocumentClassName[] = L"WizardTeamDocumentView";
constexpr COLORREF kDocumentBg = RGB(7, 10, 14);
constexpr COLORREF kDocumentInnerBg = RGB(15, 18, 24);
constexpr COLORREF kDocumentRowGlow = RGB(18, 22, 28);
constexpr COLORREF kDocumentBorder = RGB(0, 168, 180);
constexpr COLORREF kDocumentInnerBorder = RGB(78, 72, 30);
constexpr COLORREF kDocumentFocusBorder = RGB(255, 0, 255);
constexpr COLORREF kSelectionBg = RGB(74, 26, 88);
constexpr COLORREF kSelectionFg = RGB(255, 248, 190);
constexpr COLORREF kDefaultText = RGB(236, 236, 236);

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

bool isBefore(const DocumentView::Position& lhs, const DocumentView::Position& rhs) {
    return lhs.line < rhs.line || (lhs.line == rhs.line && lhs.col < rhs.col);
}

bool isSelectedCell(const DocumentView::Position& start,
                    const DocumentView::Position& end,
                    size_t line,
                    size_t col) {
    const DocumentView::Position current{ line, col };
    return !isBefore(current, start) && isBefore(current, end);
}

DocumentSpan styleForColumn(const DocumentLine& line, size_t col) {
    for (const auto& span : line.spans) {
        if (col >= span.start && col < span.start + span.length) {
            return span;
        }
    }
    return DocumentSpan{ col, 1, kDefaultText, false };
}

std::wstring selectionText(const std::wstring& text) {
    if (text.empty()) {
        return {};
    }
    return text;
}

}  // namespace

bool DocumentView::registerClass(HINSTANCE hinst) {
    static bool registered = false;
    if (registered) {
        return true;
    }

    WNDCLASSEXW wc{};
    wc.cbSize = sizeof(wc);
    wc.lpfnWndProc = &DocumentView::wndProc;
    wc.hInstance = hinst;
    wc.lpszClassName = kDocumentClassName;
    wc.hCursor = LoadCursor(nullptr, IDC_IBEAM);
    wc.hbrBackground = reinterpret_cast<HBRUSH>(GetStockObject(BLACK_BRUSH));
    registered = RegisterClassExW(&wc) != 0;
    return registered;
}

HWND DocumentView::create(HWND parent, HINSTANCE hinst, int control_id) {
    registerClass(hinst);
    hwnd_ = CreateWindowExW(0,
        kDocumentClassName,
        L"",
        WS_CHILD | WS_VISIBLE | WS_TABSTOP | WS_CLIPSIBLINGS,
        0,
        0,
        0,
        0,
        parent,
        reinterpret_cast<HMENU>(static_cast<INT_PTR>(control_id)),
        hinst,
        this);
    return hwnd_;
}

void DocumentView::setModel(const DocumentModel* model) {
    const bool pinned = (scroll_offset_ == 0);
    model_ = model;
    layout_model_version_ = 0;
    rebuildLayoutIfNeeded();
    if (pinned) {
        scroll_offset_ = 0;
    } else {
        scroll_offset_ = std::clamp(scroll_offset_, 0, maxScrollOffset());
    }
    invalidate();
}

void DocumentView::setUiFont(HFONT font) {
    font_ = font;
    if (hwnd_) {
        SendMessageW(hwnd_, WM_SETFONT, reinterpret_cast<WPARAM>(font_), TRUE);
        onSize();
    }
}

void DocumentView::setBoldFont(HFONT font) {
    bold_font_ = font;
    invalidate();
}

void DocumentView::invalidate() {
    if (hwnd_) {
        InvalidateRect(hwnd_, nullptr, FALSE);
    }
}

void DocumentView::scrollToTop() {
    rebuildLayoutIfNeeded();
    scroll_offset_ = maxScrollOffset();
    invalidate();
}

void DocumentView::scrollToBottom() {
    scroll_offset_ = 0;
    invalidate();
}

int DocumentView::visibleCols() const {
    if (!hwnd_) {
        return 1;
    }
    RECT rc{};
    GetClientRect(hwnd_, &rc);
    const int width = static_cast<int>(rc.right - rc.left);
    return std::max(1, (width - (kPaddingX * 2)) / std::max(char_width_, 1));
}

int DocumentView::visibleRows() const {
    if (!hwnd_) {
        return 1;
    }
    RECT rc{};
    GetClientRect(hwnd_, &rc);
    const int height = static_cast<int>(rc.bottom - rc.top);
    return std::max(1, (height - (kPaddingY * 2)) / std::max(line_height_, 1));
}

DocumentView::Metrics DocumentView::metrics() {
    rebuildLayoutIfNeeded();
    Metrics metrics{};
    metrics.first_visible_line = firstVisibleLineIndex();
    metrics.total_lines = static_cast<int>(visual_lines_.size());
    metrics.pinned_to_bottom = (scroll_offset_ == 0);
    return metrics;
}

LRESULT CALLBACK DocumentView::wndProc(HWND hwnd, UINT msg, WPARAM wp, LPARAM lp) {
    auto* self = reinterpret_cast<DocumentView*>(GetWindowLongPtrW(hwnd, GWLP_USERDATA));
    if (msg == WM_NCCREATE) {
        auto* cs = reinterpret_cast<CREATESTRUCTW*>(lp);
        self = reinterpret_cast<DocumentView*>(cs->lpCreateParams);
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

LRESULT DocumentView::handleMessage(HWND hwnd, UINT msg, WPARAM wp, LPARAM lp) {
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
    case WM_MOUSEWHEEL:
        onMouseWheel(GET_WHEEL_DELTA_WPARAM(wp));
        return 0;
    case WM_KEYDOWN:
        onKeyDown(wp);
        return 0;
    case WM_COPY:
        copySelection();
        return 0;
    }
    return DefWindowProcW(hwnd, msg, wp, lp);
}

void DocumentView::onSize() {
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
    layout_cols_ = -1;
    rebuildLayoutIfNeeded();
}

int DocumentView::maxScrollOffset() const {
    return std::max(0, static_cast<int>(visual_lines_.size()) - visibleRows());
}

int DocumentView::firstVisibleLineIndex() const {
    return std::max(0, static_cast<int>(visual_lines_.size()) - visibleRows() - scroll_offset_);
}

void DocumentView::rebuildLayoutIfNeeded() {
    const int cols = visibleCols();
    const size_t model_version = model_ ? model_->version() : 0;
    if (cols == layout_cols_ && model_version == layout_model_version_) {
        return;
    }

    layout_cols_ = cols;
    layout_model_version_ = model_version;
    visual_lines_.clear();
    if (!model_ || cols <= 0) {
        scroll_offset_ = 0;
        return;
    }

    const auto& lines = model_->lines();
    visual_lines_.reserve(lines.size());
    for (size_t index = 0; index < lines.size(); ++index) {
        const auto& line = lines[index];
        if (line.text.empty()) {
            visual_lines_.push_back(VisualLine{ index, 0, 0 });
            continue;
        }
        size_t start = 0;
        while (start < line.text.size()) {
            const size_t end = std::min(start + static_cast<size_t>(cols), line.text.size());
            visual_lines_.push_back(VisualLine{ index, start, end });
            start = end;
        }
    }
    scroll_offset_ = std::clamp(scroll_offset_, 0, maxScrollOffset());
}

DocumentView::Position DocumentView::hitTest(int x, int y) {
    rebuildLayoutIfNeeded();
    Position pos{};
    if (visual_lines_.empty()) {
        return pos;
    }

    const int local_y = std::max(0, y - kPaddingY);
    const int row = std::max(0, local_y / std::max(line_height_, 1));
    const int visual_index = std::clamp(firstVisibleLineIndex() + row, 0, static_cast<int>(visual_lines_.size()) - 1);
    const auto& visual = visual_lines_[static_cast<size_t>(visual_index)];
    const auto* line = model_ ? model_->lineAt(visual.source_line) : nullptr;
    const size_t visual_width = visual.end_col >= visual.start_col ? (visual.end_col - visual.start_col) : 0;
    const int local_x = std::max(0, x - kPaddingX);
    const size_t col = std::min(
        visual.start_col + static_cast<size_t>(std::max(0, local_x / std::max(char_width_, 1))),
        visual.start_col + visual_width);
    pos.line = visual.source_line;
    pos.col = line ? std::min(col, line->text.size()) : 0;
    return pos;
}

void DocumentView::onMouseDown(int x, int y) {
    selecting_ = true;
    has_selection_ = true;
    sel_anchor_ = hitTest(x, y);
    sel_focus_ = sel_anchor_;
    SetCapture(hwnd_);
    invalidate();
}

void DocumentView::onMouseMove(int x, int y, WPARAM flags) {
    if (!selecting_ || !(flags & MK_LBUTTON)) {
        return;
    }
    sel_focus_ = hitTest(x, y);
    invalidate();
}

void DocumentView::onMouseUp() {
    if (!selecting_) {
        return;
    }
    selecting_ = false;
    ReleaseCapture();
    invalidate();
}

void DocumentView::onMouseWheel(short delta) {
    rebuildLayoutIfNeeded();
    const int notches = delta / WHEEL_DELTA;
    scroll_offset_ = std::clamp(scroll_offset_ + (notches * 3), 0, maxScrollOffset());
    invalidate();
}

void DocumentView::onKeyDown(WPARAM vk) {
    rebuildLayoutIfNeeded();
    if ((GetKeyState(VK_CONTROL) & 0x8000) != 0 && vk == 'C') {
        copySelection();
        return;
    }

    const int page = std::max(1, visibleRows() - 1);
    switch (vk) {
    case VK_UP:
        scroll_offset_ = std::clamp(scroll_offset_ + 1, 0, maxScrollOffset());
        invalidate();
        break;
    case VK_DOWN:
        scroll_offset_ = std::clamp(scroll_offset_ - 1, 0, maxScrollOffset());
        invalidate();
        break;
    case VK_PRIOR:
        scroll_offset_ = std::clamp(scroll_offset_ + page, 0, maxScrollOffset());
        invalidate();
        break;
    case VK_NEXT:
        scroll_offset_ = std::clamp(scroll_offset_ - page, 0, maxScrollOffset());
        invalidate();
        break;
    case VK_HOME:
        scrollToTop();
        break;
    case VK_END:
        scrollToBottom();
        break;
    default:
        break;
    }
}

void DocumentView::copySelection() {
    if (!model_ || !has_selection_) {
        return;
    }

    Position start = sel_anchor_;
    Position end = sel_focus_;
    if (isBefore(end, start)) {
        std::swap(start, end);
    }
    const std::wstring text = selectionText(model_->copyRange(start.line, start.col, end.line, end.col));
    if (text.empty() || !OpenClipboard(hwnd_)) {
        return;
    }

    EmptyClipboard();
    const size_t bytes = (text.size() + 1) * sizeof(wchar_t);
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

void DocumentView::onPaint() {
    PAINTSTRUCT ps{};
    HDC hdc = BeginPaint(hwnd_, &ps);
    RECT rc{};
    GetClientRect(hwnd_, &rc);
    const int width = std::max(1, static_cast<int>(rc.right - rc.left));
    const int height = std::max(1, static_cast<int>(rc.bottom - rc.top));
    HDC mem_dc = CreateCompatibleDC(hdc);
    HBITMAP mem_bmp = CreateCompatibleBitmap(hdc, width, height);
    HBITMAP old_bmp = static_cast<HBITMAP>(SelectObject(mem_dc, mem_bmp));

    fillSolidRect(mem_dc, rc, kDocumentBg);
    frameSolidRect(mem_dc, rc, kDocumentBorder);

    RECT inner_frame{ rc.left + 1, rc.top + 1, rc.right - 1, rc.bottom - 1 };
    frameSolidRect(mem_dc, inner_frame, has_focus_ ? kDocumentFocusBorder : kDocumentInnerBorder);

    RECT inner{ rc.left + 2, rc.top + 2, rc.right - 2, rc.bottom - 2 };
    fillSolidRect(mem_dc, inner, kDocumentInnerBg);

    RECT top_glow{ inner.left, inner.top, inner.right, std::min(inner.bottom, inner.top + 3) };
    fillSolidRect(mem_dc, top_glow, has_focus_ ? kDocumentFocusBorder : kDocumentBorder);

    rebuildLayoutIfNeeded();
    SetBkMode(mem_dc, OPAQUE);
    HFONT active_font = font_;
    HFONT old_font = active_font ? static_cast<HFONT>(SelectObject(mem_dc, active_font)) : nullptr;

    Position start = sel_anchor_;
    Position end = sel_focus_;
    if (has_selection_ && isBefore(end, start)) {
        std::swap(start, end);
    }
    const bool has_selection = has_selection_ && isBefore(start, end);
    const int visible_rows = visibleRows();
    const int first_line = firstVisibleLineIndex();

    for (int row = 0; row < visible_rows; ++row) {
        const int visual_index = first_line + row;
        const int y = kPaddingY + (row * line_height_);
        const COLORREF row_fill = (row % 2 == 0) ? kDocumentInnerBg : kDocumentRowGlow;
        RECT row_rect{
            kPaddingX,
            y,
            std::max(kPaddingX, static_cast<int>(rc.right) - kPaddingX),
            y + line_height_,
        };
        fillSolidRect(mem_dc, row_rect, row_fill);

        if (visual_index < 0 || visual_index >= static_cast<int>(visual_lines_.size()) || !model_) {
            continue;
        }

        const auto& visual = visual_lines_[static_cast<size_t>(visual_index)];
        const auto* source_line = model_->lineAt(visual.source_line);
        if (!source_line) {
            continue;
        }

        for (size_t col = visual.start_col; col < visual.end_col; ++col) {
            const size_t view_col = col - visual.start_col;
            const int x = kPaddingX + (static_cast<int>(view_col) * char_width_);
            RECT cell_rect{
                x,
                y,
                x + char_width_,
                y + line_height_,
            };

            const DocumentSpan style = styleForColumn(*source_line, col);
            const bool selected = has_selection && isSelectedCell(start, end, visual.source_line, col);
            const COLORREF bg_color = selected ? kSelectionBg : row_fill;
            const COLORREF fg_color = selected ? kSelectionFg : style.color;
            HFONT desired_font = (style.bold && bold_font_) ? bold_font_ : font_;
            if (desired_font && desired_font != active_font) {
                SelectObject(mem_dc, desired_font);
                active_font = desired_font;
            }

            const wchar_t ch = (col < source_line->text.size()) ? source_line->text[col] : L' ';
            SetBkColor(mem_dc, bg_color);
            SetTextColor(mem_dc, fg_color == 0 ? kDefaultText : fg_color);
            ExtTextOutW(mem_dc,
                cell_rect.left,
                cell_rect.top,
                ETO_OPAQUE | ETO_CLIPPED,
                &cell_rect,
                &ch,
                1,
                nullptr);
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

}  // namespace team_app
