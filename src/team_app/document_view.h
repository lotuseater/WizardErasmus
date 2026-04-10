#pragma once

#include <windows.h>

#include <cstddef>
#include <vector>

#include "document_model.h"

namespace team_app {

class DocumentView {
public:
    struct Position {
        size_t line = 0;
        size_t col = 0;
    };

    struct Metrics {
        int first_visible_line = 0;
        int total_lines = 0;
        bool pinned_to_bottom = true;
    };

    bool registerClass(HINSTANCE hinst);
    HWND create(HWND parent, HINSTANCE hinst, int control_id);

    void setModel(const DocumentModel* model);
    void setUiFont(HFONT font);
    void setBoldFont(HFONT font);
    void invalidate();
    void scrollToTop();
    void scrollToBottom();
    int visibleCols() const;
    int visibleRows() const;
    Metrics metrics();

    HWND hwnd() const { return hwnd_; }

private:
    struct VisualLine {
        size_t source_line = 0;
        size_t start_col = 0;
        size_t end_col = 0;
    };

    static LRESULT CALLBACK wndProc(HWND hwnd, UINT msg, WPARAM wp, LPARAM lp);
    LRESULT handleMessage(HWND hwnd, UINT msg, WPARAM wp, LPARAM lp);

    void onPaint();
    void onSize();
    void onMouseDown(int x, int y);
    void onMouseMove(int x, int y, WPARAM flags);
    void onMouseUp();
    void onMouseWheel(short delta);
    void onKeyDown(WPARAM vk);
    void rebuildLayoutIfNeeded();
    Position hitTest(int x, int y);
    void copySelection();
    int maxScrollOffset() const;
    int firstVisibleLineIndex() const;

    HWND hwnd_ = nullptr;
    HFONT font_ = nullptr;
    HFONT bold_font_ = nullptr;
    const DocumentModel* model_ = nullptr;
    int line_height_ = 16;
    int char_width_ = 8;
    int scroll_offset_ = 0;
    bool has_focus_ = false;
    bool selecting_ = false;
    bool has_selection_ = false;
    Position sel_anchor_{};
    Position sel_focus_{};
    int layout_cols_ = -1;
    size_t layout_model_version_ = 0;
    std::vector<VisualLine> visual_lines_;

    static constexpr int kPaddingX = 16;
    static constexpr int kPaddingY = 14;
};

}  // namespace team_app
