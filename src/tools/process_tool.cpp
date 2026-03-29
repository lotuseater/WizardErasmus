#include "tools/process_tool.h"
#include "tools/subprocess_runner.h"
#include "tools/tool_base.h"

#include <filesystem>

namespace wizard::tools {

using ai::ToolResult;
using ai::json;

namespace {

ToolResult runProcess(const json& input) {
    auto command = input.value("command", "");
    auto args = input.value("args", std::vector<std::string>{});
    auto working_dir = input.value("working_directory", "");
    int timeout = input.value("timeout_seconds", 60);

    if (command.empty()) {
        return {false, "command is required", {}};
    }

    auto result = runSubprocess(command, args, std::filesystem::path(working_dir), timeout);
    if (!result) {
        return {false, result.error(), {}};
    }

    return {result->exit_code == 0 && !result->timed_out,
            result->timed_out ? result->output + "\n[process timed out]" : result->output,
            {{"exit_code", result->exit_code},
             {"command", result->command_line},
             {"timed_out", result->timed_out}}};
}

} // anonymous namespace

void registerProcessTools(
    ai::ToolRegistry& registry,
    std::shared_ptr<security::Governor> governor) {

    registry.registerTool(makeGovernedTool(
        "run_process",
        "Run a command-line process. Only allowed commands (build tools, git, etc.) are permitted.",
        json{
            {"type", "object"},
            {"properties", {
                {"command", {{"type", "string"}, {"description", "Command to run (e.g., 'npm', 'git', 'cmake')"}}},
                {"args", {{"type", "array"}, {"items", {{"type", "string"}}}, {"description", "Command arguments"}}},
                {"working_directory", {{"type", "string"}, {"description", "Working directory (optional)"}}},
                {"timeout_seconds", {{"type", "integer"}, {"description", "Timeout in seconds (default: 60)"}}}
            }},
            {"required", json::array({"command"})}
        },
        governor, runProcess
    ));
}

} // namespace wizard::tools
