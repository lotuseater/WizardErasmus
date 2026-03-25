#pragma once

#include <string>
#include <vector>
#include <functional>
#include <unordered_map>
#include <expected>

#include <nlohmann/json.hpp>

namespace wizard::ai {

using json = nlohmann::json;

// Result of executing a tool
struct ToolResult {
    bool success;
    std::string content;       // Text result or error message
    json structured_data;      // Optional structured data
};

// A registered tool definition
struct ToolDefinition {
    std::string name;
    std::string description;
    json input_schema;         // JSON Schema for parameters

    // Executor function: takes input JSON, returns result
    std::function<ToolResult(const json& input)> execute;
};

class ToolRegistry {
public:
    void registerTool(ToolDefinition tool);
    void unregisterTool(const std::string& name);

    // Get all tool definitions in Claude API format
    json toClaudeToolsJson() const;

    // Execute a tool by name
    std::expected<ToolResult, std::string> execute(
        const std::string& name, const json& input) const;

    bool hasTool(const std::string& name) const;
    const ToolDefinition* getTool(const std::string& name) const;

    size_t size() const { return tools_.size(); }

private:
    std::unordered_map<std::string, ToolDefinition> tools_;
    std::vector<std::string> order_;  // preserve registration order
};

} // namespace wizard::ai
