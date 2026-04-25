#include "terminal_buffer.h"

#include <algorithm>

namespace team_app {

namespace {

TerminalLine makeBlankLine(int cols, const TerminalStyle& style) {
    return TerminalLine(static_cast<size_t>(std::max(cols, 1)), TerminalCell{L' ', style});
}

TerminalColor colorForAnsi(int code, bool bright) {
    static constexpr TerminalColor base[8] = {
        rgbColor(0, 0, 0),      rgbColor(255, 70, 70),  rgbColor(0, 255, 120),  rgbColor(255, 220, 70),
        rgbColor(0, 190, 255),  rgbColor(255, 0, 255),  rgbColor(0, 255, 255),  rgbColor(170, 255, 255),
    };
    static constexpr TerminalColor bright_colors[8] = {
        rgbColor(88, 88, 88),    rgbColor(255, 120, 120), rgbColor(110, 255, 170), rgbColor(255, 240, 120),
        rgbColor(110, 220, 255), rgbColor(255, 110, 255), rgbColor(110, 255, 255), rgbColor(230, 255, 255),
    };
    int idx = std::clamp(code, 0, 7);
    return bright ? bright_colors[idx] : base[idx];
}

} // namespace

TerminalBuffer::TerminalBuffer(int cols, int rows)
    : cols_(std::max(cols, 1))
    , rows_(std::max(rows, 1))
    , scroll_bottom_(std::max(rows, 1) - 1) {
    primary_.assign(static_cast<size_t>(rows_), makeBlankLine(cols_, style_));
    alternate_.assign(static_cast<size_t>(rows_), makeBlankLine(cols_, style_));
}

void TerminalBuffer::resize(int cols, int rows) {
    std::lock_guard lock(mutex_);
    cols_ = std::max(cols, 1);
    rows_ = std::max(rows, 1);
    scroll_top_ = 0;
    scroll_bottom_ = rows_ - 1;

    auto resizeScreen = [this](std::vector<TerminalLine>& screen) {
        screen.resize(static_cast<size_t>(rows_), makeBlankLine(cols_, style_));
        for (auto& line : screen) {
            line.resize(static_cast<size_t>(cols_), TerminalCell{L' ', style_});
        }
    };

    resizeScreen(primary_);
    resizeScreen(alternate_);
    cursor_row_ = clampRowLocked(cursor_row_);
    cursor_col_ = clampColLocked(cursor_col_);
}

void TerminalBuffer::clear() {
    std::lock_guard lock(mutex_);
    scrollback_.clear();
    resetPrimaryScreenLocked();
    resetAlternateScreenLocked();
    using_alt_screen_ = false;
    cursor_row_ = 0;
    cursor_col_ = 0;
    saved_cursor_row_ = 0;
    saved_cursor_col_ = 0;
    scroll_top_ = 0;
    scroll_bottom_ = rows_ - 1;
    cursor_visible_ = true;
    style_ = {};
    flushPendingUtf8Locked(false);
}

void TerminalBuffer::resetPrimaryScreenLocked() {
    primary_.assign(static_cast<size_t>(rows_), makeBlankLine(cols_, style_));
}

void TerminalBuffer::resetAlternateScreenLocked() {
    alternate_.assign(static_cast<size_t>(rows_), makeBlankLine(cols_, style_));
}

void TerminalBuffer::clearScreenLocked(std::vector<TerminalLine>& screen) {
    for (auto& line : screen) {
        std::fill(line.begin(), line.end(), TerminalCell{L' ', style_});
    }
}

std::vector<TerminalLine>& TerminalBuffer::activeScreenLocked() {
    return using_alt_screen_ ? alternate_ : primary_;
}

const std::vector<TerminalLine>& TerminalBuffer::activeScreenLocked() const {
    return using_alt_screen_ ? alternate_ : primary_;
}

int TerminalBuffer::clampRowLocked(int row) const {
    return std::clamp(row, 0, rows_ - 1);
}

int TerminalBuffer::clampColLocked(int col) const {
    return std::clamp(col, 0, cols_ - 1);
}

void TerminalBuffer::snapshotScrollbackLineLocked() {
    if (using_alt_screen_ || primary_.empty()) {
        return;
    }
    scrollback_.push_back(primary_.front());
    if (scrollback_.size() > 20000) {
        scrollback_.erase(scrollback_.begin(), scrollback_.begin() + 4000);
    }
}

void TerminalBuffer::scrollUpLocked(int lines) {
    auto& screen = activeScreenLocked();
    lines = std::max(lines, 1);
    for (int n = 0; n < lines; ++n) {
        if (scroll_top_ == 0) {
            snapshotScrollbackLineLocked();
        }
        for (int row = scroll_top_; row < scroll_bottom_; ++row) {
            screen[static_cast<size_t>(row)] = screen[static_cast<size_t>(row + 1)];
        }
        screen[static_cast<size_t>(scroll_bottom_)] = makeBlankLine(cols_, style_);
    }
}

void TerminalBuffer::scrollDownLocked(int lines) {
    auto& screen = activeScreenLocked();
    lines = std::max(lines, 1);
    for (int n = 0; n < lines; ++n) {
        for (int row = scroll_bottom_; row > scroll_top_; --row) {
            screen[static_cast<size_t>(row)] = screen[static_cast<size_t>(row - 1)];
        }
        screen[static_cast<size_t>(scroll_top_)] = makeBlankLine(cols_, style_);
    }
}

void TerminalBuffer::newlineLocked() {
    if (cursor_row_ == scroll_bottom_) {
        scrollUpLocked(1);
    } else {
        cursor_row_ = clampRowLocked(cursor_row_ + 1);
    }
}

void TerminalBuffer::reverseIndexLocked() {
    if (cursor_row_ == scroll_top_) {
        scrollDownLocked(1);
    } else {
        cursor_row_ = clampRowLocked(cursor_row_ - 1);
    }
}

void TerminalBuffer::ensureCursorVisibleLocked() {
    cursor_row_ = clampRowLocked(cursor_row_);
    cursor_col_ = clampColLocked(cursor_col_);
}

void TerminalBuffer::putCharLocked(wchar_t ch) {
    auto& screen = activeScreenLocked();
    ensureCursorVisibleLocked();
    screen[static_cast<size_t>(cursor_row_)][static_cast<size_t>(cursor_col_)] = TerminalCell{ch, style_};
    if (cursor_col_ == cols_ - 1) {
        cursor_col_ = 0;
        newlineLocked();
    } else {
        ++cursor_col_;
    }
}

void TerminalBuffer::putCodePointLocked(uint32_t codepoint) {
    if (codepoint > 0x10FFFF || (codepoint >= 0xD800 && codepoint <= 0xDFFF)) {
        putCharLocked(L'\xFFFD');
        return;
    }
    if (codepoint > 0xFFFF) {
        putCharLocked(L'\xFFFD');
        return;
    }
    putCharLocked(static_cast<wchar_t>(codepoint));
}

void TerminalBuffer::eraseDisplayLocked(int mode) {
    auto& screen = activeScreenLocked();
    switch (mode) {
    case 0:
        eraseLineLocked(0);
        for (int row = cursor_row_ + 1; row < rows_; ++row) {
            std::fill(screen[static_cast<size_t>(row)].begin(), screen[static_cast<size_t>(row)].end(),
                      TerminalCell{L' ', style_});
        }
        break;
    case 1:
        eraseLineLocked(1);
        for (int row = 0; row < cursor_row_; ++row) {
            std::fill(screen[static_cast<size_t>(row)].begin(), screen[static_cast<size_t>(row)].end(),
                      TerminalCell{L' ', style_});
        }
        break;
    default:
        clearScreenLocked(screen);
        cursor_row_ = 0;
        cursor_col_ = 0;
        break;
    }
}

void TerminalBuffer::eraseLineLocked(int mode) {
    auto& line = activeScreenLocked()[static_cast<size_t>(cursor_row_)];
    switch (mode) {
    case 0:
        std::fill(line.begin() + cursor_col_, line.end(), TerminalCell{L' ', style_});
        break;
    case 1:
        std::fill(line.begin(), line.begin() + std::min(cursor_col_ + 1, cols_), TerminalCell{L' ', style_});
        break;
    default:
        std::fill(line.begin(), line.end(), TerminalCell{L' ', style_});
        break;
    }
}

void TerminalBuffer::setCursorLocked(int row, int col) {
    cursor_row_ = clampRowLocked(row);
    cursor_col_ = clampColLocked(col);
}

void TerminalBuffer::setSgrLocked(const std::vector<int>& params) {
    if (params.empty()) {
        style_ = {};
        return;
    }
    for (int value : params) {
        switch (value) {
        case 0:
            style_ = {};
            break;
        case 1:
            style_.bold = true;
            break;
        case 22:
            style_.bold = false;
            break;
        case 39:
            style_.fg = TerminalStyle{}.fg;
            break;
        case 49:
            style_.bg = TerminalStyle{}.bg;
            break;
        default:
            if (value >= 30 && value <= 37) {
                style_.fg = colorForAnsi(value - 30, false);
            } else if (value >= 90 && value <= 97) {
                style_.fg = colorForAnsi(value - 90, true);
            } else if (value >= 40 && value <= 47) {
                style_.bg = colorForAnsi(value - 40, false);
            } else if (value >= 100 && value <= 107) {
                style_.bg = colorForAnsi(value - 100, true);
            }
            break;
        }
    }
}

void TerminalBuffer::handleEscapeLocked(char final_char) {
    switch (final_char) {
    case '7':
        saved_cursor_row_ = cursor_row_;
        saved_cursor_col_ = cursor_col_;
        break;
    case '8':
        cursor_row_ = saved_cursor_row_;
        cursor_col_ = saved_cursor_col_;
        ensureCursorVisibleLocked();
        break;
    case 'D':
        newlineLocked();
        break;
    case 'E':
        cursor_col_ = 0;
        newlineLocked();
        break;
    case 'M':
        reverseIndexLocked();
        break;
    case 'c':
        clearScreenLocked(activeScreenLocked());
        cursor_row_ = 0;
        cursor_col_ = 0;
        break;
    default:
        break;
    }
}

void TerminalBuffer::handleCsiLocked(bool private_mode, char final_char, const std::vector<int>& params) {
    auto value = [&](size_t index, int fallback) {
        if (index >= params.size() || params[index] == 0) {
            return fallback;
        }
        return params[index];
    };

    if (private_mode && (final_char == 'h' || final_char == 'l')) {
        for (int p : params) {
            if (p == 1049) {
                using_alt_screen_ = (final_char == 'h');
                if (using_alt_screen_) {
                    resetAlternateScreenLocked();
                    cursor_row_ = 0;
                    cursor_col_ = 0;
                } else {
                    cursor_row_ = saved_cursor_row_;
                    cursor_col_ = saved_cursor_col_;
                    ensureCursorVisibleLocked();
                }
            } else if (p == 25) {
                cursor_visible_ = (final_char == 'h');
            }
        }
        return;
    }

    switch (final_char) {
    case 'A':
        cursor_row_ = clampRowLocked(cursor_row_ - value(0, 1));
        break;
    case 'B':
        cursor_row_ = clampRowLocked(cursor_row_ + value(0, 1));
        break;
    case 'C':
        cursor_col_ = clampColLocked(cursor_col_ + value(0, 1));
        break;
    case 'D':
        cursor_col_ = clampColLocked(cursor_col_ - value(0, 1));
        break;
    case 'H':
    case 'f':
        setCursorLocked(value(0, 1) - 1, value(1, 1) - 1);
        break;
    case 'J':
        eraseDisplayLocked(value(0, 0));
        break;
    case 'K':
        eraseLineLocked(value(0, 0));
        break;
    case 'm':
        setSgrLocked(params);
        break;
    case 'r':
        scroll_top_ = clampRowLocked(value(0, 1) - 1);
        scroll_bottom_ = clampRowLocked(value(1, rows_) - 1);
        if (scroll_bottom_ < scroll_top_) {
            scroll_top_ = 0;
            scroll_bottom_ = rows_ - 1;
        }
        setCursorLocked(0, 0);
        break;
    case 'S':
        scrollUpLocked(value(0, 1));
        break;
    case 'T':
        scrollDownLocked(value(0, 1));
        break;
    case 's':
        saved_cursor_row_ = cursor_row_;
        saved_cursor_col_ = cursor_col_;
        break;
    case 'u':
        cursor_row_ = saved_cursor_row_;
        cursor_col_ = saved_cursor_col_;
        ensureCursorVisibleLocked();
        break;
    default:
        break;
    }
}

void TerminalBuffer::flushPendingUtf8Locked(bool emit_replacement) {
    if (utf8_expected_ != 0 && emit_replacement) {
        putCharLocked(L'\xFFFD');
    }
    utf8_codepoint_ = 0;
    utf8_expected_ = 0;
    utf8_seen_ = 0;
}

void TerminalBuffer::processPrintByteLocked(unsigned char byte) {
    if (utf8_expected_ == 0) {
        if (byte < 0x80) {
            putCodePointLocked(byte);
            return;
        }
        if ((byte & 0xE0) == 0xC0) {
            utf8_codepoint_ = byte & 0x1F;
            utf8_expected_ = 1;
            utf8_seen_ = 0;
            return;
        }
        if ((byte & 0xF0) == 0xE0) {
            utf8_codepoint_ = byte & 0x0F;
            utf8_expected_ = 2;
            utf8_seen_ = 0;
            return;
        }
        if ((byte & 0xF8) == 0xF0) {
            utf8_codepoint_ = byte & 0x07;
            utf8_expected_ = 3;
            utf8_seen_ = 0;
            return;
        }
        putCharLocked(L'\xFFFD');
        return;
    }

    if ((byte & 0xC0) != 0x80) {
        flushPendingUtf8Locked(true);
        processPrintByteLocked(byte);
        return;
    }

    utf8_codepoint_ = (utf8_codepoint_ << 6) | static_cast<uint32_t>(byte & 0x3F);
    ++utf8_seen_;

    if (utf8_seen_ != utf8_expected_) {
        return;
    }

    const int total_bytes = utf8_expected_ + 1;
    const uint32_t codepoint = utf8_codepoint_;
    const bool overlong =
        (total_bytes == 2 && codepoint < 0x80) ||
        (total_bytes == 3 && codepoint < 0x800) ||
        (total_bytes == 4 && codepoint < 0x10000);
    const bool valid =
        !overlong &&
        codepoint <= 0x10FFFF &&
        !(codepoint >= 0xD800 && codepoint <= 0xDFFF);

    if (valid) {
        putCodePointLocked(codepoint);
    } else {
        putCharLocked(L'\xFFFD');
    }
    utf8_codepoint_ = 0;
    utf8_expected_ = 0;
    utf8_seen_ = 0;
}

void TerminalBuffer::feed(std::string_view bytes) {
    std::lock_guard lock(mutex_);
    parser_.feed(bytes, [this](const vtparse::Sequence& seq) {
        switch (seq.kind) {
        case vtparse::Sequence::Kind::Print:
            processPrintByteLocked(static_cast<unsigned char>(seq.ch));
            break;
        case vtparse::Sequence::Kind::Control:
            flushPendingUtf8Locked(true);
            switch (seq.ch) {
            case '\r':
                cursor_col_ = 0;
                break;
            case '\n':
                newlineLocked();
                break;
            case '\b':
                cursor_col_ = clampColLocked(cursor_col_ - 1);
                break;
            case '\t':
                cursor_col_ = clampColLocked(((cursor_col_ / 8) + 1) * 8);
                break;
            default:
                break;
            }
            break;
        case vtparse::Sequence::Kind::Escape:
            flushPendingUtf8Locked(true);
            handleEscapeLocked(seq.final_char);
            break;
        case vtparse::Sequence::Kind::Csi:
            flushPendingUtf8Locked(true);
            handleCsiLocked(seq.private_mode, seq.final_char, seq.params);
            break;
        case vtparse::Sequence::Kind::Osc:
            flushPendingUtf8Locked(true);
            break;
        }
    });
}

TerminalSnapshot TerminalBuffer::snapshot() const {
    std::lock_guard lock(mutex_);
    TerminalSnapshot snap;
    snap.cols = cols_;
    snap.rows = rows_;
    snap.cursor_row = cursor_row_;
    snap.cursor_col = cursor_col_;
    snap.cursor_visible = cursor_visible_;
    snap.using_alt_screen = using_alt_screen_;
    snap.lines = using_alt_screen_ ? alternate_ : primary_;
    if (!using_alt_screen_) {
        snap.lines.insert(snap.lines.begin(), scrollback_.begin(), scrollback_.end());
    }
    return snap;
}

std::wstring TerminalBuffer::copyRange(size_t start_line, size_t start_col,
                                       size_t end_line, size_t end_col) const {
    auto snap = snapshot();
    if (snap.lines.empty()) {
        return {};
    }
    if (start_line > end_line || (start_line == end_line && start_col > end_col)) {
        std::swap(start_line, end_line);
        std::swap(start_col, end_col);
    }

    start_line = std::min(start_line, snap.lines.size() - 1);
    end_line = std::min(end_line, snap.lines.size() - 1);

    std::wstring result;
    for (size_t line_idx = start_line; line_idx <= end_line; ++line_idx) {
        const auto& line = snap.lines[line_idx];
        size_t line_start = (line_idx == start_line) ? std::min(start_col, line.size()) : 0;
        size_t line_end = (line_idx == end_line) ? std::min(end_col, line.size()) : line.size();
        while (line_end > line_start && line[line_end - 1].ch == L' ') {
            --line_end;
        }
        for (size_t col = line_start; col < line_end; ++col) {
            result.push_back(line[col].ch);
        }
        if (line_idx != end_line) {
            result.append(L"\r\n");
        }
    }
    return result;
}

} // namespace team_app
