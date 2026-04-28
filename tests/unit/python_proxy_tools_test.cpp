#include <gtest/gtest.h>

#include "tools/codex_profile.h"
#include "tools/python_proxy_tools.h"

namespace wizard::tools {
namespace {

TEST(PythonProxyToolsTest, AllowlistAcceptsApprovedPythonTools) {
    EXPECT_TRUE(isPythonProxyToolAllowed("cognitive_pulse"));
    EXPECT_TRUE(isPythonProxyToolAllowed("prepare_context"));
    EXPECT_TRUE(isPythonProxyToolAllowed("error_diagnosis"));
    EXPECT_TRUE(isPythonProxyToolAllowed("tool_usage_stats"));
    EXPECT_TRUE(isPythonProxyToolAllowed("project_detect"));
    EXPECT_TRUE(isPythonProxyToolAllowed("codex_history_report"));
    EXPECT_TRUE(isPythonProxyToolAllowed("memory_hygiene_report"));
    EXPECT_TRUE(isPythonProxyToolAllowed("cache_hotspots"));
    EXPECT_TRUE(isPythonProxyToolAllowed("cache_stats"));
    EXPECT_TRUE(isPythonProxyToolAllowed("codex_preflight"));
    EXPECT_TRUE(isPythonProxyToolAllowed("first_moves_predict"));
    EXPECT_TRUE(isPythonProxyToolAllowed("first_moves_stats"));
}

TEST(PythonProxyToolsTest, AllowlistRejectsArbitraryPythonTools) {
    EXPECT_FALSE(isPythonProxyToolAllowed("dab_list_windows"));
    EXPECT_FALSE(isPythonProxyToolAllowed("magic_hat_send"));
}

TEST(CodexProfileTest, ProfileContainsOnlyApprovedSubset) {
    EXPECT_TRUE(isCodexApprovedTool("kb_status"));
    EXPECT_TRUE(isCodexApprovedTool("search_symbols"));
    EXPECT_TRUE(isCodexApprovedTool("smart_context"));
    EXPECT_TRUE(isCodexApprovedTool("cognitive_pulse"));
    EXPECT_TRUE(isCodexApprovedTool("tool_usage_stats"));
    EXPECT_TRUE(isCodexApprovedTool("project_detect"));
    EXPECT_TRUE(isCodexApprovedTool("cache_hotspots"));
    EXPECT_TRUE(isCodexApprovedTool("cache_stats"));
    EXPECT_TRUE(isCodexApprovedTool("codex_history_report"));
    EXPECT_TRUE(isCodexApprovedTool("memory_hygiene_report"));
    EXPECT_TRUE(isCodexApprovedTool("first_moves_predict"));
    EXPECT_TRUE(isCodexApprovedTool("first_moves_stats"));
    EXPECT_TRUE(isCodexApprovedTool("dab_find_window"));
    EXPECT_TRUE(isCodexApprovedTool("dab_visual_scan"));
    EXPECT_TRUE(isCodexApprovedTool("dab_navigate"));
    EXPECT_TRUE(isCodexApprovedTool("dab_send_keys"));
    EXPECT_TRUE(isCodexApprovedTool("dab_drag"));
    EXPECT_TRUE(isCodexApprovedTool("dab_shortcut"));
    EXPECT_FALSE(isCodexApprovedTool("take_screenshot"));
    EXPECT_FALSE(isCodexApprovedTool("save_memory"));
    EXPECT_FALSE(isCodexApprovedTool("run_process"));
}

} // anonymous namespace
} // namespace wizard::tools
