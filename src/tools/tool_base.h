#pragma once

#include "ai/tool_registry.h"
#include "security/governor.h"

#include <memory>

namespace wizard::tools {

using ai::ToolDefinition;
using ai::ToolResult;
using ai::json;

// Helper to create a tool that checks the governor before executing
inline ToolDefinition makeGovernedTool(
    std::string name,
    std::string description,
    json input_schema,
    std::shared_ptr<security::Governor> governor,
    std::function<ToolResult(const json& input)> raw_execute) {

    return ToolDefinition{
        .name = name,
        .description = description,
        .input_schema = std::move(input_schema),
        .execute = [name, gov = std::move(governor),
                    exec = std::move(raw_execute)](const json& input) -> ToolResult {
            // Build a ToolCall for the governor
            security::ToolCall call{
                .tool_name = name,
                .target = input.value("path",
                          input.value("window_title",
                          input.value("command",
                          input.value("url", "")))),
                .raw_json = input.dump()
            };

            auto verdict = gov->checkAndLog(call);

            switch (verdict.verdict) {
                case security::ActionVerdict::Allow:
                case security::ActionVerdict::AllowLogged:
                    return exec(input);

                case security::ActionVerdict::DenySilent:
                    return {false, "Action not permitted.", {}};

                case security::ActionVerdict::DenyExplain:
                    return {false,
                            "Action blocked by security policy: " + verdict.reason,
                            {}};

                case security::ActionVerdict::AskUser:
                    // For now, deny with explanation. Later: prompt user via MagicHat.
                    return {false,
                            "Action requires user approval: " + verdict.reason,
                            {}};
            }
            return {false, "Unknown verdict", {}};
        }
    };
}

} // namespace wizard::tools
