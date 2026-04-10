#include <gtest/gtest.h>

#include "tools/codex_profile.h"
#include "tools/python_proxy_tools.h"

namespace wizard::tools {
namespace {

TEST(PythonProxyToolsTest, AllowlistAcceptsApprovedPythonTools) {
    EXPECT_TRUE(isPythonProxyToolAllowed("cognitive_pulse"));
    EXPECT_TRUE(isPythonProxyToolAllowed("prepare_context"));
    EXPECT_TRUE(isPythonProxyToolAllowed("codex_preflight"));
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
    EXPECT_TRUE(isCodexApprovedTool("record_procedure"));
    EXPECT_FALSE(isCodexApprovedTool("take_screenshot"));
    EXPECT_FALSE(isCodexApprovedTool("run_process"));
}

} // anonymous namespace
} // namespace wizard::tools
