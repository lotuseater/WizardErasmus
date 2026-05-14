#include <gtest/gtest.h>

#include "ai/tool_registry.h"
#include "security/allowlist.h"
#include "security/audit_log.h"
#include "security/governor.h"
#include "tools/codex_profile.h"
#include "tools/python_proxy_tools.h"

#include <algorithm>
#include <chrono>
#include <filesystem>
#include <memory>
#include <string>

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
    EXPECT_TRUE(isPythonProxyToolAllowed("first_moves_logic_advice"));
    EXPECT_TRUE(isPythonProxyToolAllowed("first_moves_stats"));
}

TEST(PythonProxyToolsTest, AllowlistRejectsArbitraryPythonTools) {
    EXPECT_FALSE(isPythonProxyToolAllowed("dab_list_windows"));
    EXPECT_FALSE(isPythonProxyToolAllowed("magic_hat_send"));
}

TEST(PythonProxyToolsTest, FirstMovesPredictSchemaAdvertisesLogicDefaults) {
    ai::ToolRegistry registry;
    auto allowlist = std::make_shared<security::Allowlist>();
    auto audit_path = std::filesystem::temp_directory_path() /
        ("wizard_python_proxy_schema_" +
         std::to_string(std::chrono::steady_clock::now().time_since_epoch().count()) +
         ".log");
    auto audit_log = std::make_shared<security::AuditLog>(audit_path);
    auto governor = std::make_shared<security::Governor>(allowlist, audit_log);

    registerPythonProxyTools(registry, governor, "python");
    const auto* tool = registry.getTool("first_moves_predict");
    ASSERT_NE(tool, nullptr);
    const auto& props = tool->input_schema.at("properties");

    EXPECT_TRUE(props.at("use_embedding").at("default").get<bool>());
    EXPECT_TRUE(props.at("use_logic_overlay").at("default").get<bool>());
    EXPECT_EQ(props.at("logic_mode").at("default").get<std::string>(), "auto");
    EXPECT_EQ(props.at("logic_timeout_ms").at("default").get<int>(), 1500);
    EXPECT_EQ(props.at("topic_shards").at("default").get<std::string>(), "auto");
    auto enum_contains = [](const ai::json& values, const std::string& expected) {
        return std::any_of(values.begin(), values.end(), [&](const auto& value) {
            return value.is_string() && value.template get<std::string>() == expected;
        });
    };
    EXPECT_TRUE(enum_contains(props.at("logic_mode").at("enum"), "auto"));
    EXPECT_TRUE(enum_contains(props.at("topic_shards").at("enum"), "prefer"));
    const auto description =
        props.at("use_logic_overlay").at("description").get<std::string>();
    EXPECT_NE(description.find("Default: true"), std::string::npos);
    EXPECT_EQ(description.find("Compatibility flag"), std::string::npos);

    governor.reset();
    audit_log.reset();
    std::error_code ec;
    std::filesystem::remove(audit_path, ec);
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
    EXPECT_TRUE(isCodexApprovedTool("first_moves_logic_advice"));
    EXPECT_TRUE(isCodexApprovedTool("first_moves_stats"));
    EXPECT_TRUE(isCodexApprovedTool("dab_find_window"));
    EXPECT_TRUE(isCodexApprovedTool("dab_visual_scan"));
    EXPECT_TRUE(isCodexApprovedTool("dab_navigate"));
    EXPECT_TRUE(isCodexApprovedTool("dab_send_keys"));
    EXPECT_TRUE(isCodexApprovedTool("dab_select_dropdown"));
    EXPECT_TRUE(isCodexApprovedTool("dab_drag"));
    EXPECT_TRUE(isCodexApprovedTool("dab_shortcut"));
    EXPECT_FALSE(isCodexApprovedTool("take_screenshot"));
    EXPECT_FALSE(isCodexApprovedTool("save_memory"));
    EXPECT_FALSE(isCodexApprovedTool("run_process"));
}

} // anonymous namespace
} // namespace wizard::tools
