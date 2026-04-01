#pragma once

#include <windows.h>

#include <functional>

#include "terminal_buffer.h"

namespace team_app {

class TerminalControl {
public:
    bool registerClass(HINSTANCE hinst);
    HWND create(HWND parent, HINSTANCE hinst, int control_id);

    void setBuffer(TerminalBuffer* buffer);
    void setInputSink(std::function<void(const std::string&)> sink);
    void setUiFont(HFONT font);
    void invalidate();
    HWND hwnd() const { return hwnd_; }

private:
    struct Position {
        size_t line = 0;
        size_t col = 0;
    };

    static LRESULT CALLBACK wndProc(HWND hwnd, UINT msg, WPARAM wp, LPARAM lp);
    LRESULT handleMessage(HWND hwnd, UINT msg, WPARAM wp, LPARAM lp);

    void onPaint();
    void onSize();
    void onMouseDown(int x, int y);
    void onMouseMove(int x, int y, WPARAM flags);
    void onMouseUp();
    void onMouseWheel(short delta);
    void onChar(wchar_t ch);
    void onKeyDown(WPARAM vk);
    Position hitTest(int x, int y) const;
    void copySelection();

    HWND hwnd_ = nullptr;
    HFONT font_ = nullptr;
    TerminalBuffer* buffer_ = nullptr;
    std::function<void(const std::string&)> input_sink_;
    int line_height_ = 16;
    int char_width_ = 8;
    int scroll_offset_ = 0;
    bool selecting_ = false;
    bool has_selection_ = false;
    Position sel_anchor_{};
    Position sel_focus_{};
};

} // namespace team_app
