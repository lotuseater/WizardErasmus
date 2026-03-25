#include "ai/tool_registry.h"

#include <spdlog/spdlog.h>

namespace wizard::ai {

void ToolRegistry::registerTool(ToolDefinition tool) {
    auto name = tool.name;
    if (tools_.contains(name)) {
        spdlog::warn("Overwriting existing tool: {}", name);
        // Remove from order
        std::erase(order_, name);
    }
    order_.push_back(name);
    tools_[name] = std::move(tool);
    spdlog::info("Registered tool: {}", name);
}

void ToolRegistry::unregisterTool(const std::string& name) {
    tools_.erase(name);
    std::erase(order_, name);
}

json ToolRegistry::toClaudeToolsJson() const {
    json tools = json::array();
    for (const auto& name : order_) {
        auto it = tools_.find(name);
        if (it == tools_.end()) continue;

        const auto& tool = it->second;
        tools.push_back({
            {"name", tool.name},
            {"description", tool.description},
            {"input_schema", tool.input_schema}
        });
    }
    return tools;
}

std::expected<ToolResult, std::string> ToolRegistry::execute(
    const std::string& name, const json& input) const {

    auto it = tools_.find(name);
    if (it == tools_.end()) {
        return std::unexpected("Unknown tool: " + name);
    }

    try {
        return it->second.execute(input);
    } catch (const std::exception& e) {
        return std::unexpected(
            std::format("Tool '{}' threw exception: {}", name, e.what()));
    }
}

bool ToolRegistry::hasTool(const std::string& name) const {
    return tools_.contains(name);
}

const ToolDefinition* ToolRegistry::getTool(const std::string& name) const {
    auto it = tools_.find(name);
    return (it != tools_.end()) ? &it->second : nullptr;
}

} // namespace wizard::ai
