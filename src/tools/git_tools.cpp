#include "tools/git_tools.h"
#include "tools/subprocess_runner.h"
#include "tools/tool_base.h"

#include <filesystem>
#include <format>

namespace wizard::tools {

using ai::ToolResult;
using ai::json;

namespace {

// Run a git command and capture output
ToolResult runGit(const std::vector<std::string>& args,
                  const std::string& working_dir = "",
                  int timeout_seconds = 60) {
    auto result = runSubprocess(
        "git",
        args,
        std::filesystem::path(working_dir),
        timeout_seconds,
        524'288);
    if (!result) {
        return {false, result.error(), {}};
    }

    return {result->exit_code == 0 && !result->timed_out,
            result->timed_out ? result->output + "\n[git command timed out]" : result->output,
            {{"exit_code", result->exit_code},
             {"command", result->command_line},
             {"timed_out", result->timed_out}}};
}

ToolResult gitStatus(const json& input) {
    auto path = input.value("path", ".");
    return runGit({"status", "--short", "--branch"}, path);
}

ToolResult gitDiff(const json& input) {
    auto path = input.value("path", ".");
    auto staged = input.value("staged", false);
    auto file = input.value("file", "");
    int context = input.value("context_lines", 3);

    std::vector<std::string> args = {"diff", std::format("-U{}", context)};
    if (staged) args.push_back("--cached");
    if (!file.empty()) {
        args.push_back("--");
        args.push_back(file);
    }

    return runGit(args, path);
}

ToolResult gitLog(const json& input) {
    auto path = input.value("path", ".");
    int count = input.value("count", 20);
    auto file = input.value("file", "");
    bool oneline = input.value("oneline", true);

    std::vector<std::string> args = {"log", "-n", std::to_string(count)};
    if (oneline) {
        args.push_back("--oneline");
        args.push_back("--decorate");
    } else {
        args.push_back("--format=medium");
    }
    if (!file.empty()) {
        args.push_back("--");
        args.push_back(file);
    }

    return runGit(args, path);
}

ToolResult gitCommit(const json& input) {
    auto path = input.value("path", ".");
    auto message = input.value("message", "");
    auto files = input.value("files", std::vector<std::string>{});
    bool all = input.value("all", false);

    if (message.empty()) {
        return {false, "message is required", {}};
    }

    // Stage files
    if (all) {
        auto stage = runGit({"add", "-A"}, path);
        if (!stage.success) return stage;
    } else if (!files.empty()) {
        for (const auto& f : files) {
            auto stage = runGit({"add", f}, path);
            if (!stage.success) return stage;
        }
    }

    return runGit({"commit", "-m", message}, path);
}

ToolResult gitBranch(const json& input) {
    auto path = input.value("path", ".");
    auto action = input.value("action", "list");  // list, create, switch, delete
    auto name = input.value("name", "");

    if (action == "list") {
        return runGit({"branch", "-a", "--no-color"}, path);
    }
    if (action == "current") {
        return runGit({"branch", "--show-current"}, path);
    }
    if (name.empty()) {
        return {false, "name is required for create/switch/delete", {}};
    }
    if (action == "create") {
        return runGit({"branch", name}, path);
    }
    if (action == "switch") {
        return runGit({"switch", name}, path);
    }
    if (action == "delete") {
        return runGit({"branch", "-d", name}, path);
    }

    return {false, std::format("Unknown action: {}", action), {}};
}

ToolResult gitBlame(const json& input) {
    auto path = input.value("path", ".");
    auto file = input.value("file", "");
    int start_line = input.value("start_line", 0);
    int end_line = input.value("end_line", 0);

    if (file.empty()) {
        return {false, "file is required", {}};
    }

    std::vector<std::string> args = {"blame", "--no-color"};
    if (start_line > 0 && end_line > 0) {
        args.push_back("-L");
        args.push_back(std::format("{},{}", start_line, end_line));
    }
    args.push_back("--");
    args.push_back(file);

    return runGit(args, path);
}

} // anonymous namespace

void registerGitTools(
    ai::ToolRegistry& registry,
    std::shared_ptr<security::Governor> governor) {

    registry.registerTool(makeGovernedTool(
        "git_status",
        "Show git status: modified, added, deleted, untracked files and current branch.",
        json{
            {"type", "object"},
            {"properties", {
                {"path", {{"type", "string"}, {"description", "Repository path (default: current dir)"}}}
            }},
            {"required", json::array()}
        },
        governor, gitStatus
    ));

    registry.registerTool(makeGovernedTool(
        "git_diff",
        "Show git diff of changes. Use staged=true for staged changes, file to diff a specific file.",
        json{
            {"type", "object"},
            {"properties", {
                {"path", {{"type", "string"}, {"description", "Repository path"}}},
                {"staged", {{"type", "boolean"}, {"description", "Show staged changes (default: false)"}}},
                {"file", {{"type", "string"}, {"description", "Specific file to diff"}}},
                {"context_lines", {{"type", "integer"}, {"description", "Context lines (default: 3)"}}}
            }},
            {"required", json::array()}
        },
        governor, gitDiff
    ));

    registry.registerTool(makeGovernedTool(
        "git_log",
        "Show git commit history. Use file parameter to see history of a specific file.",
        json{
            {"type", "object"},
            {"properties", {
                {"path", {{"type", "string"}, {"description", "Repository path"}}},
                {"count", {{"type", "integer"}, {"description", "Number of commits (default: 20)"}}},
                {"file", {{"type", "string"}, {"description", "Show history for specific file"}}},
                {"oneline", {{"type", "boolean"}, {"description", "Compact one-line format (default: true)"}}}
            }},
            {"required", json::array()}
        },
        governor, gitLog
    ));

    registry.registerTool(makeGovernedTool(
        "git_commit",
        "Create a git commit. Specify files to stage, or all=true to stage everything.",
        json{
            {"type", "object"},
            {"properties", {
                {"path", {{"type", "string"}, {"description", "Repository path"}}},
                {"message", {{"type", "string"}, {"description", "Commit message"}}},
                {"files", {{"type", "array"}, {"items", {{"type", "string"}}}, {"description", "Files to stage"}}},
                {"all", {{"type", "boolean"}, {"description", "Stage all changes (git add -A)"}}}
            }},
            {"required", json::array({"message"})}
        },
        governor, gitCommit
    ));

    registry.registerTool(makeGovernedTool(
        "git_branch",
        "Manage git branches: list, create, switch, or delete. Use action parameter.",
        json{
            {"type", "object"},
            {"properties", {
                {"path", {{"type", "string"}, {"description", "Repository path"}}},
                {"action", {{"type", "string"}, {"enum", {"list", "current", "create", "switch", "delete"}}, {"description", "Branch action (default: list)"}}},
                {"name", {{"type", "string"}, {"description", "Branch name (for create/switch/delete)"}}}
            }},
            {"required", json::array()}
        },
        governor, gitBranch
    ));

    registry.registerTool(makeGovernedTool(
        "git_blame",
        "Show who changed each line of a file and when. Optionally limit to a line range.",
        json{
            {"type", "object"},
            {"properties", {
                {"path", {{"type", "string"}, {"description", "Repository path"}}},
                {"file", {{"type", "string"}, {"description", "File to blame"}}},
                {"start_line", {{"type", "integer"}, {"description", "Start line (optional)"}}},
                {"end_line", {{"type", "integer"}, {"description", "End line (optional)"}}}
            }},
            {"required", json::array({"file"})}
        },
        governor, gitBlame
    ));
}

} // namespace wizard::tools
