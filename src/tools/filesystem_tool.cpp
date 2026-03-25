#include "tools/filesystem_tool.h"
#include "tools/tool_base.h"

#include <filesystem>
#include <fstream>
#include <sstream>
#include <format>

namespace wizard::tools {

namespace fs = std::filesystem;
using ai::ToolResult;
using ai::json;

namespace {

ToolResult browseDirectory(const json& input) {
    auto path = input.value("path", ".");
    auto show_hidden = input.value("show_hidden", false);

    fs::path dir_path(path);
    if (!fs::exists(dir_path)) {
        return {false, std::format("Directory does not exist: {}", path), {}};
    }
    if (!fs::is_directory(dir_path)) {
        return {false, std::format("Not a directory: {}", path), {}};
    }

    json entries = json::array();
    for (const auto& entry : fs::directory_iterator(dir_path)) {
        auto name = entry.path().filename().string();

        // Skip hidden files unless requested
        if (!show_hidden && !name.empty() && name[0] == '.') continue;

        json item = {
            {"name", name},
            {"is_directory", entry.is_directory()},
            {"path", entry.path().string()}
        };

        if (entry.is_regular_file()) {
            item["size"] = entry.file_size();
        }

        entries.push_back(item);
    }

    return {true,
            std::format("Directory listing of {} ({} entries)", path, entries.size()),
            entries};
}

ToolResult readFile(const json& input) {
    auto path = input.value("path", "");
    auto max_lines = input.value("max_lines", 500);
    auto offset = input.value("offset", 0);

    if (path.empty()) {
        return {false, "path is required", {}};
    }

    fs::path file_path(path);
    if (!fs::exists(file_path)) {
        return {false, std::format("File does not exist: {}", path), {}};
    }
    if (!fs::is_regular_file(file_path)) {
        return {false, std::format("Not a regular file: {}", path), {}};
    }

    // Check file size (limit to 1MB)
    auto size = fs::file_size(file_path);
    if (size > 1'048'576) {
        return {false,
                std::format("File too large ({} bytes). Max 1MB. Use offset/max_lines.", size),
                {}};
    }

    std::ifstream file(file_path);
    if (!file.is_open()) {
        return {false, std::format("Cannot open file: {}", path), {}};
    }

    std::string content;
    std::string line;
    int line_num = 0;
    int lines_read = 0;

    while (std::getline(file, line)) {
        line_num++;
        if (line_num <= offset) continue;
        if (lines_read >= max_lines) break;

        content += std::format("{:4d} | {}\n", line_num, line);
        lines_read++;
    }

    return {true, content, {{"lines_read", lines_read}, {"total_lines", line_num}}};
}

ToolResult copyFile(const json& input) {
    auto source = input.value("source", "");
    auto destination = input.value("destination", "");

    if (source.empty() || destination.empty()) {
        return {false, "source and destination are required", {}};
    }

    fs::path src(source);
    fs::path dst(destination);

    if (!fs::exists(src)) {
        return {false, std::format("Source does not exist: {}", source), {}};
    }

    try {
        fs::copy(src, dst, fs::copy_options::overwrite_existing);
        return {true, std::format("Copied {} -> {}", source, destination), {}};
    } catch (const fs::filesystem_error& e) {
        return {false, std::format("Copy failed: {}", e.what()), {}};
    }
}

ToolResult writeFile(const json& input) {
    auto path = input.value("path", "");
    auto content = input.value("content", "");

    if (path.empty()) {
        return {false, "path is required", {}};
    }

    fs::path file_path(path);

    // Ensure parent directory exists
    if (file_path.has_parent_path()) {
        fs::create_directories(file_path.parent_path());
    }

    std::ofstream file(file_path);
    if (!file.is_open()) {
        return {false, std::format("Cannot open file for writing: {}", path), {}};
    }

    file << content;
    return {true, std::format("Written {} bytes to {}", content.size(), path), {}};
}

} // anonymous namespace

void registerFilesystemTools(
    ai::ToolRegistry& registry,
    std::shared_ptr<security::Governor> governor) {

    registry.registerTool(makeGovernedTool(
        "browse_directory",
        "List files and directories at a given path. Returns names, types, and sizes.",
        json{
            {"type", "object"},
            {"properties", {
                {"path", {{"type", "string"}, {"description", "Directory path to list"}}},
                {"show_hidden", {{"type", "boolean"}, {"description", "Show hidden files (default: false)"}}}
            }},
            {"required", json::array({"path"})}
        },
        governor, browseDirectory
    ));

    registry.registerTool(makeGovernedTool(
        "read_file",
        "Read the contents of a text file. Returns numbered lines. Use offset/max_lines for large files.",
        json{
            {"type", "object"},
            {"properties", {
                {"path", {{"type", "string"}, {"description", "File path to read"}}},
                {"max_lines", {{"type", "integer"}, {"description", "Maximum lines to read (default: 500)"}}},
                {"offset", {{"type", "integer"}, {"description", "Line number to start from (default: 0)"}}}
            }},
            {"required", json::array({"path"})}
        },
        governor, readFile
    ));

    registry.registerTool(makeGovernedTool(
        "write_file",
        "Write content to a file. Creates parent directories if needed.",
        json{
            {"type", "object"},
            {"properties", {
                {"path", {{"type", "string"}, {"description", "File path to write"}}},
                {"content", {{"type", "string"}, {"description", "Content to write"}}}
            }},
            {"required", json::array({"path", "content"})}
        },
        governor, writeFile
    ));

    registry.registerTool(makeGovernedTool(
        "copy_file",
        "Copy a file from source to destination.",
        json{
            {"type", "object"},
            {"properties", {
                {"source", {{"type", "string"}, {"description", "Source file path"}}},
                {"destination", {{"type", "string"}, {"description", "Destination file path"}}}
            }},
            {"required", json::array({"source", "destination"})}
        },
        governor, copyFile
    ));
}

} // namespace wizard::tools
