#pragma once

#include <windows.h>

#include <cstddef>
#include <string>
#include <vector>

namespace team_app {

struct DocumentRun {
    std::wstring text;
    COLORREF color = RGB(255, 255, 255);
    bool bold = false;
};

struct DocumentSpan {
    size_t start = 0;
    size_t length = 0;
    COLORREF color = RGB(255, 255, 255);
    bool bold = false;
};

struct DocumentLine {
    std::wstring text;
    std::vector<DocumentSpan> spans;
};

class DocumentModel {
public:
    void clear();
    void appendLine(const std::vector<DocumentRun>& runs);
    void appendLine(const std::wstring& text, COLORREF color, bool bold = false);
    void appendBlankLine();
    void replaceLastLine(const std::vector<DocumentRun>& runs);

    [[nodiscard]] size_t version() const { return version_; }
    [[nodiscard]] size_t lineCount() const { return lines_.size(); }
    [[nodiscard]] const std::vector<DocumentLine>& lines() const { return lines_; }
    [[nodiscard]] const DocumentLine* lineAt(size_t index) const;
    [[nodiscard]] const std::wstring& plainText() const { return plain_text_; }
    [[nodiscard]] std::wstring copyRange(size_t start_line,
                                         size_t start_col,
                                         size_t end_line,
                                         size_t end_col) const;

private:
    static DocumentLine buildLine(const std::vector<DocumentRun>& runs);
    void rebuildPlainText();

    std::vector<DocumentLine> lines_;
    std::wstring plain_text_;
    size_t version_ = 1;
};

}  // namespace team_app
