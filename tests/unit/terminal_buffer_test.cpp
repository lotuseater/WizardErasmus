#include <gtest/gtest.h>

#include <string>

#include "team_app/terminal_buffer.h"

namespace {

std::wstring trimLine(const team_app::TerminalLine& line) {
    std::wstring text;
    text.reserve(line.size());
    for (const auto& cell : line) {
        text.push_back(cell.ch);
    }
    while (!text.empty() && text.back() == L' ') {
        text.pop_back();
    }
    return text;
}

TEST(TerminalBufferTest, DecodesUtf8OutputIntoWideCells) {
    team_app::TerminalBuffer buffer(40, 5);

    buffer.feed("Plan \xE2\x80\xA2 check \xE2\x86\x92 done");

    const auto snap = buffer.snapshot();
    ASSERT_FALSE(snap.lines.empty());
    EXPECT_EQ(trimLine(snap.lines.front()), L"Plan • check → done");
}

TEST(TerminalBufferTest, PreservesUtf8SequencesAcrossFeedChunks) {
    team_app::TerminalBuffer buffer(40, 5);

    buffer.feed("Status ");
    buffer.feed("\xE2");
    buffer.feed("\x86\x92");
    buffer.feed(" ok");

    const auto snap = buffer.snapshot();
    ASSERT_FALSE(snap.lines.empty());
    EXPECT_EQ(trimLine(snap.lines.front()), L"Status → ok");
}

} // namespace
