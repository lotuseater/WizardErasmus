#include <gtest/gtest.h>

#include "team_app/win_cmdline.h"

#include <windows.h>
#include <shellapi.h>
#include <string>
#include <vector>

namespace {

std::wstring utf8ToWideForTest(const std::string& text) {
    if (text.empty()) {
        return {};
    }
    int len = MultiByteToWideChar(CP_UTF8, 0, text.c_str(), -1, nullptr, 0);
    if (len <= 0) {
        return {};
    }
    std::wstring buffer(static_cast<size_t>(len), L'\0');
    MultiByteToWideChar(CP_UTF8, 0, text.c_str(), -1, buffer.data(), len);
    buffer.resize(static_cast<size_t>(len - 1));
    return buffer;
}

std::string wideToUtf8ForTest(const std::wstring& text) {
    if (text.empty()) {
        return {};
    }
    int len = WideCharToMultiByte(CP_UTF8, 0, text.c_str(), -1, nullptr, 0, nullptr, nullptr);
    if (len <= 0) {
        return {};
    }
    std::string buffer(static_cast<size_t>(len), '\0');
    WideCharToMultiByte(CP_UTF8, 0, text.c_str(), -1, buffer.data(), len, nullptr, nullptr);
    buffer.resize(static_cast<size_t>(len - 1));
    return buffer;
}

std::vector<std::string> parseWindowsCommandLine(const std::string& command_line) {
    std::wstring wide = utf8ToWideForTest(command_line);
    int argc = 0;
    LPWSTR* argv = CommandLineToArgvW(wide.c_str(), &argc);
    if (!argv) {
        return {};
    }

    std::vector<std::string> args;
    args.reserve(static_cast<size_t>(argc));
    for (int i = 0; i < argc; ++i) {
        args.push_back(wideToUtf8ForTest(argv[i]));
    }
    LocalFree(argv);
    return args;
}

}  // namespace

TEST(TeamAppWinCmdlineTest, QuotesLargePromptWithEmbeddedQuotesRoundTrips) {
    const std::string prompt =
        "You are fenrus supervising a live Wizard Team App run.\n"
        "recent_transcript:\n"
        "[Codex] command_execution: \"C:\\Program Files\\PowerShell\\7\\pwsh.exe\" -Command "
        "\"rg -n \\\"ChatViewModel|ChatScreen\\\" android/app/src/main/java\"\n"
        "error: unexpected argument 'android/app/src/main/java' found\n"
        "Path: C:\\Users\\Oleh\\Documents\\GitHub\\MagicHat\\android\\app\\src\\main\\java";

    std::string command_line =
        "codex exec --json --skip-git-repo-check -C C:\\Users\\Oleh\\Documents\\GitHub\\MagicHat " +
        team_app::quoteWindowsArgForCreateProcess(prompt);

    std::vector<std::string> args = parseWindowsCommandLine(command_line);
    ASSERT_GE(args.size(), 7u);
    EXPECT_EQ(args.front(), "codex");
    EXPECT_EQ(args.back(), prompt);
}

TEST(TeamAppWinCmdlineTest, FreshCodexExecUsesDashPromptMarker) {
    std::vector<std::string> args = team_app::buildCodexExecArgsForCreateProcess(
        { "codex" },
        "C:\\Users\\Oleh\\Documents\\GitHub\\MagicHat",
        "",
        "",
        "",
        {},
        true,
        true,
        "-");

    ASSERT_GE(args.size(), 7u);
    EXPECT_EQ(args[0], "codex");
    EXPECT_EQ(args[1], "exec");
    EXPECT_EQ(args[2], "--json");
    EXPECT_EQ(args[3], "--skip-git-repo-check");
    EXPECT_EQ(args[4], "--dangerously-bypass-approvals-and-sandbox");
    EXPECT_EQ(args[5], "-C");
    EXPECT_EQ(args[6], "C:\\Users\\Oleh\\Documents\\GitHub\\MagicHat");
    EXPECT_EQ(args.back(), "-");
    EXPECT_EQ(std::count(args.begin(), args.end(), "-"), 1);
}

TEST(TeamAppWinCmdlineTest, ResumeCodexExecUsesSessionIdAndDashPromptMarker) {
    std::vector<std::string> args = team_app::buildCodexExecArgsForCreateProcess(
        { "codex" },
        "C:\\Users\\Oleh\\Documents\\GitHub\\DonutGame",
        "thread-123",
        "gpt-5.4",
        "xhigh",
        { "--foo", "bar" },
        true,
        true,
        "-");

    ASSERT_GE(args.size(), 12u);
    EXPECT_EQ(args[0], "codex");
    EXPECT_EQ(args[1], "exec");
    EXPECT_EQ(args[2], "resume");
    EXPECT_EQ(args[3], "--json");
    EXPECT_EQ(args[4], "--skip-git-repo-check");
    EXPECT_EQ(args[5], "--dangerously-bypass-approvals-and-sandbox");
    EXPECT_EQ(args[6], "-m");
    EXPECT_EQ(args[7], "gpt-5.4");
    EXPECT_EQ(args[8], "-c");
    EXPECT_EQ(args[9], "model_reasoning_effort=\"xhigh\"");
    EXPECT_EQ(args[10], "--foo");
    EXPECT_EQ(args[11], "bar");
    EXPECT_EQ(args[12], "thread-123");
    EXPECT_EQ(args.back(), "-");
    EXPECT_EQ(std::count(args.begin(), args.end(), "-C"), 0);
}
