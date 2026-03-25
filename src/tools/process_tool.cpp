#include "tools/process_tool.h"
#include "tools/tool_base.h"

#include <cstdio>
#include <array>
#include <format>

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

    // Build full command line
    std::string cmd_line = command;
    for (const auto& arg : args) {
        if (arg.find(' ') != std::string::npos) {
            cmd_line += std::format(" \"{}\"", arg);
        } else {
            cmd_line += " " + arg;
        }
    }

    // Change to working directory if specified
    if (!working_dir.empty()) {
        cmd_line = std::format("cd \"{}\" && {}", working_dir, cmd_line);
    }

    // Redirect stderr to stdout
    cmd_line += " 2>&1";

    std::array<char, 4096> buffer;
    std::string output;

#ifdef _WIN32
    FILE* pipe = _popen(cmd_line.c_str(), "r");
#else
    FILE* pipe = popen(cmd_line.c_str(), "r");
#endif

    if (!pipe) {
        return {false, "Failed to run process", {}};
    }

    while (fgets(buffer.data(), static_cast<int>(buffer.size()), pipe) != nullptr) {
        output += buffer.data();
        if (output.size() > 1'048'576) {  // 1MB limit
            output += "\n... [output truncated at 1MB]";
            break;
        }
    }

#ifdef _WIN32
    int status = _pclose(pipe);
#else
    int status = pclose(pipe);
#endif

    return {status == 0, output,
            {{"exit_code", status}, {"command", cmd_line}}};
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
