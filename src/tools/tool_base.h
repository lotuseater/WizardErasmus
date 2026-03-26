#pragma once

#include "ai/tool_registry.h"
#include "security/governor.h"

#include <memory>
#include <functional>

namespace wizard::tools {

using ai::ToolDefinition;
using ai::ToolResult;
using ai::json;

// Approval callback type — returns true to allow, false to deny.
// Called from background thread. GUI implementations should use
// SendMessage to show a MessageBox on the UI thread.
using ApprovalFunc = std::function<bool(const std::string& tool,
                                         const std::string& target,
                                         const std::string& reason)>;

// Helper to create a tool that checks the governor before executing.
// If approval_fn is provided, AskUser verdicts will prompt the user.
inline ToolDefinition makeGovernedTool(
    std::string name,
    std::string description,
    json input_schema,
    std::shared_ptr<security::Governor> governor,
    std::function<ToolResult(const json& input)> raw_execute,
    std::shared_ptr<ApprovalFunc> approval_fn = nullptr) {

    return ToolDefinition{
        .name = name,
        .description = description,
        .input_schema = std::move(input_schema),
        .execute = [name, gov = std::move(governor),
                    exec = std::move(raw_execute),
                    afn = std::move(approval_fn)](const json& input) -> ToolResult {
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

                case security::ActionVerdict::AskUser: {
                    // Prompt user for approval if callback is available
                    if (afn && *afn) {
                        bool approved = (*afn)(name, call.target, verdict.reason);
                        if (approved) {
                            return exec(input);
                        }
                    }
                    return {false,
                            "Action denied by user: " + verdict.reason,
                            {}};
                }
            }
            return {false, "Unknown verdict", {}};
        }
    };
}

} // namespace wizard::tools
