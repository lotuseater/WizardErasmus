#include <gtest/gtest.h>

#include "ai/tool_registry.h"

namespace wizard::ai {
namespace {

TEST(ToolRegistryTest, RegisterAndExecuteTool) {
    ToolRegistry registry;

    registry.registerTool(ToolDefinition{
        .name = "test_tool",
        .description = "A test tool",
        .input_schema = {
            {"type", "object"},
            {"properties", {
                {"value", {{"type", "string"}}}
            }}
        },
        .execute = [](const json& input) -> ToolResult {
            return {true, "Got: " + input.value("value", ""), {}};
        }
    });

    EXPECT_TRUE(registry.hasTool("test_tool"));
    EXPECT_EQ(registry.size(), 1u);

    auto result = registry.execute("test_tool", {{"value", "hello"}});
    ASSERT_TRUE(result.has_value());
    EXPECT_TRUE(result->success);
    EXPECT_EQ(result->content, "Got: hello");
}

TEST(ToolRegistryTest, UnknownToolReturnsError) {
    ToolRegistry registry;
    auto result = registry.execute("nonexistent", {});
    ASSERT_FALSE(result.has_value());
    EXPECT_TRUE(result.error().find("Unknown tool") != std::string::npos);
}

TEST(ToolRegistryTest, ToClaudeJsonFormat) {
    ToolRegistry registry;

    registry.registerTool(ToolDefinition{
        .name = "browse_directory",
        .description = "List files",
        .input_schema = {{"type", "object"}},
        .execute = [](const json&) -> ToolResult { return {true, "", {}}; }
    });

    auto tools_json = registry.toClaudeToolsJson();
    ASSERT_EQ(tools_json.size(), 1u);
    EXPECT_EQ(tools_json[0]["name"], "browse_directory");
    EXPECT_EQ(tools_json[0]["description"], "List files");
}

TEST(ToolRegistryTest, ToolExceptionIsCaught) {
    ToolRegistry registry;

    registry.registerTool(ToolDefinition{
        .name = "crasher",
        .description = "Always throws",
        .input_schema = {{"type", "object"}},
        .execute = [](const json&) -> ToolResult {
            throw std::runtime_error("boom");
        }
    });

    auto result = registry.execute("crasher", {});
    ASSERT_FALSE(result.has_value());
    EXPECT_TRUE(result.error().find("boom") != std::string::npos);
}

TEST(ToolRegistryTest, UnregisterTool) {
    ToolRegistry registry;

    registry.registerTool(ToolDefinition{
        .name = "temp",
        .description = "Temporary",
        .input_schema = {{"type", "object"}},
        .execute = [](const json&) -> ToolResult { return {true, "", {}}; }
    });

    EXPECT_TRUE(registry.hasTool("temp"));
    registry.unregisterTool("temp");
    EXPECT_FALSE(registry.hasTool("temp"));
}

} // anonymous namespace
} // namespace wizard::ai
