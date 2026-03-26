#include "tools/code_tools.h"
#include "tools/tool_base.h"

#include <filesystem>
#include <fstream>
#include <sstream>
#include <regex>
#include <format>
#include <algorithm>
#include <set>
#include <functional>

namespace wizard::tools {

namespace fs = std::filesystem;
using ai::ToolResult;
using ai::json;

namespace {

// ── search_code: grep across project files ──

ToolResult searchCode(const json& input) {
    auto pattern_str = input.value("pattern", "");
    auto path = input.value("path", ".");
    auto file_glob = input.value("file_pattern", "");
    int max_results = input.value("max_results", 50);
    bool case_insensitive = input.value("case_insensitive", false);
    int context_lines = input.value("context_lines", 0);

    if (pattern_str.empty()) {
        return {false, "pattern is required", {}};
    }

    fs::path search_path(path);
    if (!fs::exists(search_path)) {
        return {false, std::format("Path does not exist: {}", path), {}};
    }

    // Compile regex
    std::regex pattern;
    try {
        auto flags = std::regex::ECMAScript;
        if (case_insensitive) flags |= std::regex::icase;
        pattern = std::regex(pattern_str, flags);
    } catch (const std::regex_error& e) {
        return {false, std::format("Invalid regex '{}': {}", pattern_str, e.what()), {}};
    }

    // File extension filter from glob (e.g., "*.cpp" -> ".cpp")
    std::string ext_filter;
    if (!file_glob.empty() && file_glob.starts_with("*.")) {
        ext_filter = file_glob.substr(1);  // ".cpp"
    }

    // Binary file extensions to skip
    static const std::set<std::string> binary_exts = {
        ".exe", ".dll", ".obj", ".o", ".a", ".lib", ".so", ".dylib",
        ".png", ".jpg", ".jpeg", ".gif", ".bmp", ".ico", ".svg",
        ".zip", ".tar", ".gz", ".7z", ".rar",
        ".pdf", ".doc", ".docx", ".xls", ".xlsx",
        ".pdb", ".ilk", ".exp", ".pch",
    };

    json results = json::array();
    int total_matches = 0;
    int files_searched = 0;

    auto search_file = [&](const fs::path& file_path) {
        if (total_matches >= max_results) return;
        if (!fs::is_regular_file(file_path)) return;

        auto ext = file_path.extension().string();
        std::transform(ext.begin(), ext.end(), ext.begin(), ::tolower);

        // Skip binary files
        if (binary_exts.contains(ext)) return;

        // Apply file pattern filter
        if (!ext_filter.empty() && ext != ext_filter) return;

        // Skip very large files
        if (fs::file_size(file_path) > 2'097'152) return;  // 2MB

        std::ifstream file(file_path);
        if (!file.is_open()) return;

        files_searched++;

        std::vector<std::string> all_lines;
        std::string line;
        while (std::getline(file, line)) {
            all_lines.push_back(line);
        }

        for (int i = 0; i < static_cast<int>(all_lines.size()); i++) {
            if (total_matches >= max_results) break;

            if (std::regex_search(all_lines[i], pattern)) {
                total_matches++;

                json match = {
                    {"file", file_path.string()},
                    {"line", i + 1},
                    {"text", all_lines[i].substr(0, 200)}
                };

                // Add context lines if requested
                if (context_lines > 0) {
                    json ctx = json::array();
                    int start = std::max(0, i - context_lines);
                    int end = std::min(static_cast<int>(all_lines.size()), i + context_lines + 1);
                    for (int j = start; j < end; j++) {
                        ctx.push_back({
                            {"line", j + 1},
                            {"text", all_lines[j].substr(0, 200)},
                            {"is_match", j == i}
                        });
                    }
                    match["context"] = ctx;
                }

                results.push_back(match);
            }
        }
    };

    // Search recursively or single file
    if (fs::is_directory(search_path)) {
        for (const auto& entry : fs::recursive_directory_iterator(
                 search_path, fs::directory_options::skip_permission_denied)) {
            if (total_matches >= max_results) break;
            search_file(entry.path());
        }
    } else {
        search_file(search_path);
    }

    return {true,
            std::format("Found {} matches in {} files searched", total_matches, files_searched),
            {{"matches", results}, {"total", total_matches}, {"files_searched", files_searched}}};
}

// ── find_files: glob pattern search ──

ToolResult findFiles(const json& input) {
    auto glob = input.value("pattern", "");
    auto path = input.value("path", ".");
    int max_results = input.value("max_results", 100);
    bool include_dirs = input.value("include_directories", false);

    if (glob.empty()) {
        return {false, "pattern is required (e.g., '*.cpp', 'test_*.py')", {}};
    }

    fs::path search_path(path);
    if (!fs::exists(search_path)) {
        return {false, std::format("Path does not exist: {}", path), {}};
    }

    // Convert glob to regex: * -> .*, ? -> ., . -> \.
    std::string regex_str;
    for (char c : glob) {
        switch (c) {
            case '*': regex_str += ".*"; break;
            case '?': regex_str += "."; break;
            case '.': regex_str += "\\."; break;
            default: regex_str += c; break;
        }
    }

    std::regex pattern;
    try {
        pattern = std::regex(regex_str, std::regex::icase);
    } catch (const std::regex_error& e) {
        return {false, std::format("Invalid pattern '{}': {}", glob, e.what()), {}};
    }

    json results = json::array();
    int count = 0;

    for (const auto& entry : fs::recursive_directory_iterator(
             search_path, fs::directory_options::skip_permission_denied)) {
        if (count >= max_results) break;

        if (!include_dirs && entry.is_directory()) continue;

        auto name = entry.path().filename().string();
        if (std::regex_match(name, pattern)) {
            json item = {
                {"path", entry.path().string()},
                {"name", name},
                {"is_directory", entry.is_directory()}
            };
            if (entry.is_regular_file()) {
                item["size"] = entry.file_size();
            }
            results.push_back(item);
            count++;
        }
    }

    return {true,
            std::format("Found {} files matching '{}'", count, glob),
            results};
}

// ── edit_file: search-replace within a file ──

ToolResult editFile(const json& input) {
    auto path = input.value("path", "");

    if (path.empty()) {
        return {false, "path is required", {}};
    }

    fs::path file_path(path);
    if (!fs::exists(file_path)) {
        return {false, std::format("File does not exist: {}", path), {}};
    }

    // Read file
    std::ifstream in(file_path);
    if (!in.is_open()) {
        return {false, std::format("Cannot open file: {}", path), {}};
    }

    std::vector<std::string> lines;
    std::string line;
    while (std::getline(in, line)) {
        lines.push_back(line);
    }
    in.close();

    int changes = 0;

    // Mode 1: search/replace (old_text -> new_text)
    if (input.contains("old_text") && input.contains("new_text")) {
        auto old_text = input["old_text"].get<std::string>();
        auto new_text = input["new_text"].get<std::string>();
        bool replace_all = input.value("replace_all", false);

        // Join lines for multi-line search
        std::string content;
        for (size_t i = 0; i < lines.size(); i++) {
            if (i > 0) content += "\n";
            content += lines[i];
        }

        // Find and replace
        size_t pos = 0;
        while ((pos = content.find(old_text, pos)) != std::string::npos) {
            content.replace(pos, old_text.size(), new_text);
            pos += new_text.size();
            changes++;
            if (!replace_all) break;
        }

        if (changes == 0) {
            return {false, "old_text not found in file", {}};
        }

        // Write back
        std::ofstream out(file_path);
        if (!out.is_open()) {
            return {false, "Cannot write to file", {}};
        }
        out << content;
        out.close();

        return {true,
                std::format("Replaced {} occurrence(s) in {}", changes, path),
                {{"changes", changes}}};
    }

    // Mode 2: insert_after_line / delete_lines / replace_lines
    if (input.contains("insert_after_line")) {
        int after = input["insert_after_line"].get<int>();
        auto text = input.value("text", "");

        if (after < 0 || after > static_cast<int>(lines.size())) {
            return {false, std::format("Line {} out of range (file has {} lines)",
                                        after, lines.size()), {}};
        }

        // Split inserted text by newlines
        std::istringstream iss(text);
        std::string insert_line;
        std::vector<std::string> new_lines;
        while (std::getline(iss, insert_line)) {
            new_lines.push_back(insert_line);
        }

        lines.insert(lines.begin() + after, new_lines.begin(), new_lines.end());
        changes = static_cast<int>(new_lines.size());
    }
    else if (input.contains("delete_lines")) {
        auto range = input["delete_lines"];
        int start = range.value("start", 0);
        int end = range.value("end", start);

        if (start < 1 || end < start || end > static_cast<int>(lines.size())) {
            return {false, std::format("Invalid line range {}-{} (file has {} lines)",
                                        start, end, lines.size()), {}};
        }

        lines.erase(lines.begin() + start - 1, lines.begin() + end);
        changes = end - start + 1;
    }
    else {
        return {false, "Specify old_text+new_text, insert_after_line+text, or delete_lines", {}};
    }

    // Write modified file
    std::ofstream out(file_path);
    if (!out.is_open()) {
        return {false, "Cannot write to file", {}};
    }
    for (size_t i = 0; i < lines.size(); i++) {
        if (i > 0) out << "\n";
        out << lines[i];
    }
    out.close();

    return {true,
            std::format("Modified {} line(s) in {}", changes, path),
            {{"changes", changes}, {"total_lines", static_cast<int>(lines.size())}}};
}

// ── list_directory_tree: recursive structure view ──

void buildTree(const fs::path& dir, json& result, int depth, int max_depth,
               int& count, int max_entries) {
    if (depth > max_depth || count >= max_entries) return;

    std::vector<fs::directory_entry> entries;
    try {
        for (const auto& e : fs::directory_iterator(dir)) {
            entries.push_back(e);
        }
    } catch (...) { return; }

    // Sort: directories first, then by name
    std::sort(entries.begin(), entries.end(),
        [](const fs::directory_entry& a, const fs::directory_entry& b) {
            if (a.is_directory() != b.is_directory())
                return a.is_directory() > b.is_directory();
            return a.path().filename() < b.path().filename();
        });

    for (const auto& entry : entries) {
        if (count >= max_entries) break;

        auto name = entry.path().filename().string();
        // Skip hidden and build directories
        if (name.starts_with(".") || name == "node_modules" ||
            name == "build" || name == "__pycache__" ||
            name == "target" || name == ".git") continue;

        count++;
        json node = {
            {"name", name},
            {"path", entry.path().string()},
            {"is_directory", entry.is_directory()}
        };

        if (entry.is_regular_file()) {
            node["size"] = entry.file_size();
        }

        if (entry.is_directory() && depth < max_depth) {
            json children = json::array();
            buildTree(entry.path(), children, depth + 1, max_depth, count, max_entries);
            if (!children.empty()) {
                node["children"] = children;
            }
        }

        result.push_back(node);
    }
}

ToolResult listDirectoryTree(const json& input) {
    auto path = input.value("path", ".");
    int max_depth = input.value("max_depth", 3);
    int max_entries = input.value("max_entries", 500);

    fs::path dir_path(path);
    if (!fs::exists(dir_path) || !fs::is_directory(dir_path)) {
        return {false, std::format("Not a directory: {}", path), {}};
    }

    json tree = json::array();
    int count = 0;
    buildTree(dir_path, tree, 0, max_depth, count, max_entries);

    // Also build a flat text representation
    std::string text;
    std::function<void(const json&, int)> flatten = [&](const json& nodes, int indent) {
        for (const auto& node : nodes) {
            text += std::string(indent * 2, ' ');
            if (node.value("is_directory", false)) {
                text += node.value("name", "") + "/\n";
                if (node.contains("children")) {
                    flatten(node["children"], indent + 1);
                }
            } else {
                text += node.value("name", "") + "\n";
            }
        }
    };
    flatten(tree, 0);

    return {true, text, tree};
}

} // anonymous namespace

void registerCodeTools(
    ai::ToolRegistry& registry,
    std::shared_ptr<security::Governor> governor) {

    registry.registerTool(makeGovernedTool(
        "search_code",
        "Search for a regex pattern across files in a directory. Returns matching lines with file paths and line numbers. Ideal for finding function definitions, references, TODOs, error patterns.",
        json{
            {"type", "object"},
            {"properties", {
                {"pattern", {{"type", "string"}, {"description", "Regex pattern to search for"}}},
                {"path", {{"type", "string"}, {"description", "Directory or file to search (default: current dir)"}}},
                {"file_pattern", {{"type", "string"}, {"description", "File glob filter (e.g., '*.cpp', '*.py')"}}},
                {"max_results", {{"type", "integer"}, {"description", "Maximum matches to return (default: 50)"}}},
                {"case_insensitive", {{"type", "boolean"}, {"description", "Case-insensitive search (default: false)"}}},
                {"context_lines", {{"type", "integer"}, {"description", "Lines of context around each match (default: 0)"}}}
            }},
            {"required", json::array({"pattern"})}
        },
        governor, searchCode
    ));

    registry.registerTool(makeGovernedTool(
        "find_files",
        "Find files by name pattern (glob) recursively. Returns paths, sizes. Use to locate specific files like '*.rs', 'CMakeLists.txt', 'test_*.py'.",
        json{
            {"type", "object"},
            {"properties", {
                {"pattern", {{"type", "string"}, {"description", "Filename glob pattern (e.g., '*.cpp', 'Makefile*')"}}},
                {"path", {{"type", "string"}, {"description", "Directory to search in (default: current dir)"}}},
                {"max_results", {{"type", "integer"}, {"description", "Maximum files to return (default: 100)"}}},
                {"include_directories", {{"type", "boolean"}, {"description", "Include directories in results (default: false)"}}}
            }},
            {"required", json::array({"pattern"})}
        },
        governor, findFiles
    ));

    registry.registerTool(makeGovernedTool(
        "edit_file",
        "Edit a file with targeted changes. Supports: (1) search-replace: old_text->new_text, (2) insert lines after a line number, (3) delete line ranges. Much better than rewriting entire files.",
        json{
            {"type", "object"},
            {"properties", {
                {"path", {{"type", "string"}, {"description", "File to edit"}}},
                {"old_text", {{"type", "string"}, {"description", "Text to find (for search-replace mode)"}}},
                {"new_text", {{"type", "string"}, {"description", "Replacement text"}}},
                {"replace_all", {{"type", "boolean"}, {"description", "Replace all occurrences (default: false)"}}},
                {"insert_after_line", {{"type", "integer"}, {"description", "Insert text after this line number (0 = beginning)"}}},
                {"text", {{"type", "string"}, {"description", "Text to insert"}}},
                {"delete_lines", {{"type", "object"}, {"properties", {
                    {"start", {{"type", "integer"}}},
                    {"end", {{"type", "integer"}}}
                }}, {"description", "Line range to delete"}}}
            }},
            {"required", json::array({"path"})}
        },
        governor, editFile
    ));

    registry.registerTool(makeGovernedTool(
        "list_directory_tree",
        "Show recursive directory structure as a tree. Skips hidden dirs, node_modules, build, __pycache__. Use to understand project layout.",
        json{
            {"type", "object"},
            {"properties", {
                {"path", {{"type", "string"}, {"description", "Root directory (default: current dir)"}}},
                {"max_depth", {{"type", "integer"}, {"description", "Maximum depth to recurse (default: 3)"}}},
                {"max_entries", {{"type", "integer"}, {"description", "Maximum entries to show (default: 500)"}}}
            }},
            {"required", json::array({"path"})}
        },
        governor, listDirectoryTree
    ));
}

} // namespace wizard::tools
