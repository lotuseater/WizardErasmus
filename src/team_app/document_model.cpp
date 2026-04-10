#include "document_model.h"

#include <algorithm>

namespace team_app {

namespace {

bool sameStyle(const DocumentSpan& lhs, const DocumentSpan& rhs) {
    return lhs.color == rhs.color && lhs.bold == rhs.bold;
}

}  // namespace

void DocumentModel::clear() {
    lines_.clear();
    plain_text_.clear();
    ++version_;
}

DocumentLine DocumentModel::buildLine(const std::vector<DocumentRun>& runs) {
    DocumentLine line;
    size_t offset = 0;
    for (const auto& run : runs) {
        if (run.text.empty()) {
            continue;
        }
        DocumentSpan span{};
        span.start = offset;
        span.length = run.text.size();
        span.color = run.color;
        span.bold = run.bold;
        if (!line.spans.empty()) {
            DocumentSpan& last = line.spans.back();
            if (last.start + last.length == span.start && sameStyle(last, span)) {
                last.length += span.length;
            } else {
                line.spans.push_back(span);
            }
        } else {
            line.spans.push_back(span);
        }
        line.text += run.text;
        offset += run.text.size();
    }
    return line;
}

void DocumentModel::appendLine(const std::vector<DocumentRun>& runs) {
    lines_.push_back(buildLine(runs));
    if (!plain_text_.empty()) {
        plain_text_ += L"\r\n";
    }
    plain_text_ += lines_.back().text;
    ++version_;
}

void DocumentModel::appendLine(const std::wstring& text, COLORREF color, bool bold) {
    appendLine(std::vector<DocumentRun>{ DocumentRun{ text, color, bold } });
}

void DocumentModel::appendBlankLine() {
    appendLine(std::vector<DocumentRun>{});
}

void DocumentModel::replaceLastLine(const std::vector<DocumentRun>& runs) {
    if (lines_.empty()) {
        appendLine(runs);
        return;
    }
    lines_.back() = buildLine(runs);
    rebuildPlainText();
    ++version_;
}

const DocumentLine* DocumentModel::lineAt(size_t index) const {
    if (index >= lines_.size()) {
        return nullptr;
    }
    return &lines_[index];
}

void DocumentModel::rebuildPlainText() {
    plain_text_.clear();
    bool first = true;
    for (const auto& line : lines_) {
        if (!first) {
            plain_text_ += L"\r\n";
        }
        first = false;
        plain_text_ += line.text;
    }
}

std::wstring DocumentModel::copyRange(size_t start_line,
                                      size_t start_col,
                                      size_t end_line,
                                      size_t end_col) const {
    if (lines_.empty()) {
        return {};
    }

    auto before = [](size_t lhs_line, size_t lhs_col, size_t rhs_line, size_t rhs_col) {
        return lhs_line < rhs_line || (lhs_line == rhs_line && lhs_col < rhs_col);
    };

    start_line = std::min(start_line, lines_.size() - 1);
    end_line = std::min(end_line, lines_.size() - 1);
    if (before(end_line, end_col, start_line, start_col)) {
        std::swap(start_line, end_line);
        std::swap(start_col, end_col);
    }
    if (start_line == end_line && start_col == end_col) {
        return {};
    }

    std::wstring out;
    for (size_t line_index = start_line; line_index <= end_line; ++line_index) {
        const auto& line = lines_[line_index];
        const size_t line_start = (line_index == start_line)
            ? std::min(start_col, line.text.size())
            : 0;
        const size_t line_end = (line_index == end_line)
            ? std::min(end_col, line.text.size())
            : line.text.size();
        if (line_end > line_start) {
            out.append(line.text.substr(line_start, line_end - line_start));
        }
        if (line_index != end_line) {
            out += L"\r\n";
        }
    }
    return out;
}

}  // namespace team_app
