#pragma once

#include <cstdint>
#include <mutex>
#include <string>
#include <string_view>
#include <vector>

#include "vtparse.h"

namespace team_app {

using TerminalColor = std::uint32_t;

constexpr TerminalColor rgbColor(std::uint8_t red, std::uint8_t green, std::uint8_t blue) {
    return static_cast<TerminalColor>(red) |
        (static_cast<TerminalColor>(green) << 8) |
        (static_cast<TerminalColor>(blue) << 16);
}

struct TerminalStyle {
    TerminalColor fg = rgbColor(0, 255, 170);
    TerminalColor bg = rgbColor(0, 0, 0);
    bool bold = false;
};

struct TerminalCell {
    wchar_t ch = L' ';
    TerminalStyle style;
};

using TerminalLine = std::vector<TerminalCell>;

struct TerminalSnapshot {
    std::vector<TerminalLine> lines;
    int cols = 0;
    int rows = 0;
    int cursor_row = 0;
    int cursor_col = 0;
    bool cursor_visible = true;
    bool using_alt_screen = false;
};

class TerminalBuffer {
public:
    TerminalBuffer(int cols = 120, int rows = 40);

    void resize(int cols, int rows);
    void clear();
    void feed(std::string_view bytes);

    TerminalSnapshot snapshot() const;
    std::wstring copyRange(size_t start_line, size_t start_col,
                           size_t end_line, size_t end_col) const;

private:
    void resetPrimaryScreenLocked();
    void resetAlternateScreenLocked();
    void clearScreenLocked(std::vector<TerminalLine>& screen);
    void ensureCursorVisibleLocked();
    void putCharLocked(wchar_t ch);
    void putCodePointLocked(uint32_t codepoint);
    void newlineLocked();
    void reverseIndexLocked();
    void scrollUpLocked(int lines = 1);
    void scrollDownLocked(int lines = 1);
    void eraseDisplayLocked(int mode);
    void eraseLineLocked(int mode);
    void setCursorLocked(int row, int col);
    void setSgrLocked(const std::vector<int>& params);
    void handleEscapeLocked(char final_char);
    void handleCsiLocked(bool private_mode, char final_char, const std::vector<int>& params);
    void flushPendingUtf8Locked(bool emit_replacement);
    void processPrintByteLocked(unsigned char byte);
    std::vector<TerminalLine>& activeScreenLocked();
    const std::vector<TerminalLine>& activeScreenLocked() const;
    int clampRowLocked(int row) const;
    int clampColLocked(int col) const;
    void snapshotScrollbackLineLocked();

    mutable std::mutex mutex_;
    int cols_ = 120;
    int rows_ = 40;
    int cursor_row_ = 0;
    int cursor_col_ = 0;
    int saved_cursor_row_ = 0;
    int saved_cursor_col_ = 0;
    int scroll_top_ = 0;
    int scroll_bottom_ = 39;
    bool cursor_visible_ = true;
    bool using_alt_screen_ = false;
    TerminalStyle style_;
    vtparse::Parser parser_;
    std::vector<TerminalLine> primary_;
    std::vector<TerminalLine> alternate_;
    std::vector<TerminalLine> scrollback_;
    uint32_t utf8_codepoint_ = 0;
    int utf8_expected_ = 0;
    int utf8_seen_ = 0;
};

} // namespace team_app
