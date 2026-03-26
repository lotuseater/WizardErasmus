#include "tools/git_tools.h"
#include "tools/tool_base.h"

#include <cstdio>
#include <array>
#include <format>
#include <filesystem>

namespace wizard::tools {

using ai::ToolResult;
using ai::json;

namespace {

// Run a git command and capture output
ToolResult runGit(const std::string& args, const std::string& working_dir = "") {
    std::string cmd = "git";
    if (!working_dir.empty()) {
        cmd = std::format("git -C \"{}\"", working_dir);
    }
    cmd += " " + args + " 2>&1";

    std::array<char, 4096> buffer;
    std::string output;

#ifdef _WIN32
    FILE* pipe = _popen(cmd.c_str(), "r");
#else
    FILE* pipe = popen(cmd.c_str(), "r");
#endif
    if (!pipe) {
        return {false, "Failed to run git command", {}};
    }

    while (fgets(buffer.data(), static_cast<int>(buffer.size()), pipe) != nullptr) {
        output += buffer.data();
        if (output.size() > 524'288) {  // 512KB limit for git output
            output += "\n... [output truncated]";
            break;
        }
    }

#ifdef _WIN32
    int status = _pclose(pipe);
#else
    int status = pclose(pipe);
#endif

    return {status == 0, output, {{"exit_code", status}}};
}

ToolResult gitStatus(const json& input) {
    auto path = input.value("path", ".");
    return runGit("status --short --branch", path);
}

ToolResult gitDiff(const json& input) {
    auto path = input.value("path", ".");
    auto staged = input.value("staged", false);
    auto file = input.value("file", "");
    int context = input.value("context_lines", 3);

    std::string args = std::format("diff -U{}", context);
    if (staged) args += " --cached";
    if (!file.empty()) args += std::format(" -- \"{}\"", file);

    return runGit(args, path);
}

ToolResult gitLog(const json& input) {
    auto path = input.value("path", ".");
    int count = input.value("count", 20);
    auto file = input.value("file", "");
    bool oneline = input.value("oneline", true);

    std::string args = std::format("log -n {}", count);
    if (oneline) {
        args += " --oneline --decorate";
    } else {
        args += " --format=medium";
    }
    if (!file.empty()) args += std::format(" -- \"{}\"", file);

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
        auto stage = runGit("add -A", path);
        if (!stage.success) return stage;
    } else if (!files.empty()) {
        for (const auto& f : files) {
            auto stage = runGit(std::format("add \"{}\"", f), path);
            if (!stage.success) return stage;
        }
    }

    // Escape double quotes in message
    std::string escaped_msg = message;
    size_t pos = 0;
    while ((pos = escaped_msg.find('"', pos)) != std::string::npos) {
        escaped_msg.replace(pos, 1, "\\\"");
        pos += 2;
    }

    return runGit(std::format("commit -m \"{}\"", escaped_msg), path);
}

ToolResult gitBranch(const json& input) {
    auto path = input.value("path", ".");
    auto action = input.value("action", "list");  // list, create, switch, delete
    auto name = input.value("name", "");

    if (action == "list") {
        return runGit("branch -a --no-color", path);
    }
    if (action == "current") {
        return runGit("branch --show-current", path);
    }
    if (name.empty()) {
        return {false, "name is required for create/switch/delete", {}};
    }
    if (action == "create") {
        return runGit(std::format("branch \"{}\"", name), path);
    }
    if (action == "switch") {
        return runGit(std::format("switch \"{}\"", name), path);
    }
    if (action == "delete") {
        return runGit(std::format("branch -d \"{}\"", name), path);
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

    std::string args = "blame --no-color";
    if (start_line > 0 && end_line > 0) {
        args += std::format(" -L {},{}", start_line, end_line);
    }
    args += std::format(" -- \"{}\"", file);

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
