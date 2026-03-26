#include "tools/analysis_tools.h"
#include "tools/tool_base.h"

#include <filesystem>
#include <fstream>
#include <sstream>
#include <regex>
#include <format>
#include <algorithm>
#include <set>
#include <map>
#include <cstdio>
#include <array>

namespace wizard::tools {

namespace fs = std::filesystem;
using ai::ToolResult;
using ai::json;

namespace {

// ── extract_symbols: lightweight ctags-like symbol extraction ──
// No external dependency — uses regex patterns per language

struct SymbolInfo {
    std::string name;
    std::string kind;       // function, class, struct, enum, method, variable, macro
    std::string signature;  // for functions: parameter list
    std::string file;
    int line = 0;
    std::string scope;      // enclosing class/namespace
};

void extractCppSymbols(const std::string& path, const std::string& content,
                       std::vector<SymbolInfo>& symbols) {
    // C/C++ patterns
    static const std::regex fn_pattern(
        R"(^\s*(?:(?:static|inline|virtual|explicit|constexpr|override|const|volatile|noexcept)\s+)*)"
        R"((?:[\w:*&<>,\s]+?)\s+(\w+)\s*\(([^)]*)\)\s*(?:const\s*)?(?:override\s*)?(?:noexcept\s*)?[{;])",
        std::regex::multiline);
    static const std::regex class_pattern(
        R"(^\s*(?:class|struct)\s+(\w+)(?:\s*:\s*(?:public|private|protected)\s+\w+)?(?:\s*\{|;))",
        std::regex::multiline);
    static const std::regex enum_pattern(
        R"(^\s*enum\s+(?:class\s+)?(\w+))",
        std::regex::multiline);
    static const std::regex ns_pattern(
        R"(^\s*namespace\s+(\w+(?:::\w+)*))",
        std::regex::multiline);
    static const std::regex define_pattern(
        R"(^\s*#define\s+(\w+)(?:\(([^)]*)\))?)",
        std::regex::multiline);
    static const std::regex typedef_pattern(
        R"(^\s*(?:typedef|using)\s+.*?(\w+)\s*[;=])",
        std::regex::multiline);

    // Line-by-line for accurate line numbers
    std::istringstream iss(content);
    std::string line;
    int line_num = 0;
    std::string current_ns;

    while (std::getline(iss, line)) {
        line_num++;
        std::smatch m;

        if (std::regex_search(line, m, class_pattern)) {
            symbols.push_back({m[1].str(), "class", "", path, line_num, current_ns});
        } else if (std::regex_search(line, m, enum_pattern)) {
            symbols.push_back({m[1].str(), "enum", "", path, line_num, current_ns});
        } else if (std::regex_search(line, m, ns_pattern)) {
            current_ns = m[1].str();
        } else if (std::regex_search(line, m, define_pattern)) {
            std::string sig = m[2].matched ? "(" + m[2].str() + ")" : "";
            symbols.push_back({m[1].str(), "macro", sig, path, line_num, ""});
        } else if (std::regex_search(line, m, fn_pattern)) {
            // Skip if it looks like a control flow statement
            auto name = m[1].str();
            static const std::set<std::string> skip = {
                "if", "for", "while", "switch", "catch", "return", "sizeof", "typeof"
            };
            if (!skip.contains(name)) {
                symbols.push_back({name, "function", "(" + m[2].str() + ")", path, line_num, current_ns});
            }
        }
    }
}

void extractPythonSymbols(const std::string& path, const std::string& content,
                          std::vector<SymbolInfo>& symbols) {
    static const std::regex fn_pattern(R"(^\s*(?:async\s+)?def\s+(\w+)\s*\(([^)]*)\))");
    static const std::regex class_pattern(R"(^\s*class\s+(\w+)(?:\s*\(([^)]*)\))?\s*:)");

    std::istringstream iss(content);
    std::string line;
    int line_num = 0;
    std::string current_class;

    while (std::getline(iss, line)) {
        line_num++;
        std::smatch m;

        if (std::regex_search(line, m, class_pattern)) {
            current_class = m[1].str();
            symbols.push_back({m[1].str(), "class",
                               m[2].matched ? "(" + m[2].str() + ")" : "",
                               path, line_num, ""});
        } else if (std::regex_search(line, m, fn_pattern)) {
            std::string kind = current_class.empty() ? "function" : "method";
            symbols.push_back({m[1].str(), kind, "(" + m[2].str() + ")",
                               path, line_num, current_class});
        }
    }
}

ToolResult extractSymbols(const json& input) {
    auto path = input.value("path", ".");
    auto file_pattern = input.value("file_pattern", "");
    int max_files = input.value("max_files", 200);

    fs::path root(path);
    if (!fs::exists(root)) {
        return {false, std::format("Path does not exist: {}", path), {}};
    }

    static const std::set<std::string> cpp_exts = {".cpp", ".h", ".hpp", ".cc", ".cxx", ".c", ".hh"};
    static const std::set<std::string> py_exts = {".py"};

    std::vector<SymbolInfo> all_symbols;
    int files_indexed = 0;

    auto process_file = [&](const fs::path& fp) {
        if (files_indexed >= max_files) return;
        if (!fs::is_regular_file(fp)) return;
        if (fs::file_size(fp) > 1'048'576) return;  // Skip >1MB

        auto ext = fp.extension().string();
        std::transform(ext.begin(), ext.end(), ext.begin(), ::tolower);

        // Apply file pattern filter
        if (!file_pattern.empty()) {
            std::string name = fp.filename().string();
            if (name.find(file_pattern) == std::string::npos &&
                ext != ("." + file_pattern)) return;
        }

        bool is_cpp = cpp_exts.contains(ext);
        bool is_py = py_exts.contains(ext);
        if (!is_cpp && !is_py) return;

        std::ifstream file(fp);
        if (!file.is_open()) return;
        std::string content((std::istreambuf_iterator<char>(file)), {});
        file.close();

        files_indexed++;
        auto rel_path = fs::relative(fp, root).string();

        if (is_cpp) extractCppSymbols(rel_path, content, all_symbols);
        if (is_py) extractPythonSymbols(rel_path, content, all_symbols);
    };

    if (fs::is_directory(root)) {
        for (const auto& e : fs::recursive_directory_iterator(
                 root, fs::directory_options::skip_permission_denied)) {
            auto name = e.path().filename().string();
            if (name.starts_with(".") || name == "node_modules" ||
                name == "build" || name == "__pycache__" || name == "vcpkg_installed") continue;
            process_file(e.path());
        }
    } else {
        process_file(root);
    }

    // Build JSON result
    json result = json::array();
    for (const auto& sym : all_symbols) {
        json s = {
            {"name", sym.name},
            {"kind", sym.kind},
            {"file", sym.file},
            {"line", sym.line}
        };
        if (!sym.signature.empty()) s["signature"] = sym.signature;
        if (!sym.scope.empty()) s["scope"] = sym.scope;
        result.push_back(s);
    }

    // Build summary by kind
    std::map<std::string, int> kind_counts;
    for (const auto& sym : all_symbols) kind_counts[sym.kind]++;

    json summary = json::object();
    for (const auto& [kind, count] : kind_counts) summary[kind] = count;

    return {true,
            std::format("Indexed {} symbols from {} files", all_symbols.size(), files_indexed),
            {{"symbols", result}, {"summary", summary}, {"files_indexed", files_indexed}}};
}

// ── analyze_includes: build include/import dependency graph ──

ToolResult analyzeIncludes(const json& input) {
    auto path = input.value("path", ".");
    int max_files = input.value("max_files", 200);

    fs::path root(path);
    if (!fs::exists(root) || !fs::is_directory(root)) {
        return {false, std::format("Not a directory: {}", path), {}};
    }

    static const std::regex cpp_include(R"(^\s*#include\s*[<"]([^>"]+)[>"])");
    static const std::regex py_import(R"(^\s*(?:import|from)\s+([\w.]+))");

    // file -> list of includes
    std::map<std::string, std::vector<std::string>> graph;
    // include -> list of files that include it
    std::map<std::string, std::vector<std::string>> reverse_graph;
    int files_scanned = 0;

    for (const auto& e : fs::recursive_directory_iterator(
             root, fs::directory_options::skip_permission_denied)) {
        if (files_scanned >= max_files) break;
        if (!e.is_regular_file()) continue;

        auto ext = e.path().extension().string();
        std::transform(ext.begin(), ext.end(), ext.begin(), ::tolower);

        bool is_cpp = (ext == ".cpp" || ext == ".h" || ext == ".hpp" || ext == ".c" || ext == ".cc");
        bool is_py = (ext == ".py");
        if (!is_cpp && !is_py) continue;

        auto name = e.path().filename().string();
        if (name.starts_with(".")) continue;

        std::ifstream file(e.path());
        if (!file.is_open()) continue;

        files_scanned++;
        auto rel = fs::relative(e.path(), root).string();
        std::replace(rel.begin(), rel.end(), '\\', '/');

        std::string line;
        while (std::getline(file, line)) {
            std::smatch m;
            if (is_cpp && std::regex_search(line, m, cpp_include)) {
                auto inc = m[1].str();
                graph[rel].push_back(inc);
                reverse_graph[inc].push_back(rel);
            } else if (is_py && std::regex_search(line, m, py_import)) {
                auto imp = m[1].str();
                graph[rel].push_back(imp);
                reverse_graph[imp].push_back(rel);
            }
        }
    }

    // Find most-included files (hub files)
    std::vector<std::pair<std::string, int>> hubs;
    for (const auto& [inc, files] : reverse_graph) {
        hubs.emplace_back(inc, static_cast<int>(files.size()));
    }
    std::sort(hubs.begin(), hubs.end(),
              [](const auto& a, const auto& b) { return a.second > b.second; });

    json hub_list = json::array();
    for (int i = 0; i < std::min(20, static_cast<int>(hubs.size())); i++) {
        hub_list.push_back({{"name", hubs[i].first}, {"included_by", hubs[i].second}});
    }

    // Build text summary
    std::string text;
    text += std::format("Dependency graph: {} files, {} unique includes\n\n",
                        graph.size(), reverse_graph.size());
    text += "Most-included files (hubs):\n";
    for (int i = 0; i < std::min(15, static_cast<int>(hubs.size())); i++) {
        text += std::format("  {} (included by {} files)\n", hubs[i].first, hubs[i].second);
    }

    return {true, text,
            {{"graph", graph}, {"hubs", hub_list}, {"files_scanned", files_scanned}}};
}

// ── parse_build_errors: structured compiler error extraction ──

ToolResult parseBuildErrors(const json& input) {
    auto output = input.value("build_output", "");
    auto format = input.value("format", "auto");  // auto, msvc, gcc, cmake

    if (output.empty()) {
        return {false, "build_output is required", {}};
    }

    json errors = json::array();
    json warnings = json::array();

    // MSVC pattern: file(line): error C1234: message
    // Also: file(line,col): error C1234: message
    static const std::regex msvc_pattern(
        R"((.+?)\((\d+)(?:,(\d+))?\)\s*:\s*(error|warning|note)\s+(\w+)\s*:\s*(.+))");

    // GCC/Clang pattern: file:line:col: error: message
    static const std::regex gcc_pattern(
        R"((.+?):(\d+):(\d+):\s*(error|warning|note):\s*(.+))");

    // CMake pattern: CMake Error at file:line
    static const std::regex cmake_pattern(
        R"(CMake (Error|Warning)(?:\s+at\s+(.+?):(\d+))?\s*(?:\(message\))?\s*:?\s*(.*))");

    std::istringstream iss(output);
    std::string line;
    while (std::getline(iss, line)) {
        std::smatch m;
        json entry;

        if (std::regex_search(line, m, msvc_pattern)) {
            entry = {
                {"file", m[1].str()},
                {"line", std::stoi(m[2].str())},
                {"column", m[3].matched ? std::stoi(m[3].str()) : 0},
                {"severity", m[4].str()},
                {"code", m[5].str()},
                {"message", m[6].str()}
            };
        } else if (std::regex_search(line, m, gcc_pattern)) {
            entry = {
                {"file", m[1].str()},
                {"line", std::stoi(m[2].str())},
                {"column", std::stoi(m[3].str())},
                {"severity", m[4].str()},
                {"code", ""},
                {"message", m[5].str()}
            };
        } else if (std::regex_search(line, m, cmake_pattern)) {
            entry = {
                {"file", m[2].matched ? m[2].str() : ""},
                {"line", m[3].matched ? std::stoi(m[3].str()) : 0},
                {"column", 0},
                {"severity", m[1].str() == "Error" ? "error" : "warning"},
                {"code", "cmake"},
                {"message", m[4].str()}
            };
        } else {
            continue;
        }

        if (entry["severity"] == "error") {
            errors.push_back(entry);
        } else {
            warnings.push_back(entry);
        }
    }

    std::string summary = std::format("{} errors, {} warnings", errors.size(), warnings.size());
    if (!errors.empty()) {
        summary += "\n\nFirst error: " + errors[0].value("file", "") + ":" +
                   std::to_string(errors[0].value("line", 0)) + " - " +
                   errors[0].value("message", "");
    }

    return {!errors.empty() ? false : true, summary,
            {{"errors", errors}, {"warnings", warnings},
             {"error_count", errors.size()}, {"warning_count", warnings.size()}}};
}

// ── suggest_context: rank files by relevance to a task ──

ToolResult suggestContext(const json& input) {
    auto query = input.value("query", "");
    auto path = input.value("path", ".");
    int max_results = input.value("max_results", 10);

    if (query.empty()) {
        return {false, "query is required (describe what you're working on)", {}};
    }

    fs::path root(path);
    if (!fs::exists(root) || !fs::is_directory(root)) {
        return {false, std::format("Not a directory: {}", path), {}};
    }

    // Tokenize query
    std::vector<std::string> tokens;
    std::istringstream iss(query);
    std::string word;
    while (iss >> word) {
        std::transform(word.begin(), word.end(), word.begin(), ::tolower);
        if (word.size() > 2) tokens.push_back(word);
    }

    // Score each file
    struct FileScore {
        std::string path;
        double score = 0;
        int line_count = 0;
        std::vector<std::string> evidence;
    };

    std::vector<FileScore> scores;

    static const std::set<std::string> code_exts = {
        ".cpp", ".h", ".hpp", ".c", ".cc", ".py", ".rs", ".go", ".java",
        ".ts", ".js", ".jsx", ".tsx", ".cs", ".rb", ".kt", ".swift",
        ".cmake", ".yaml", ".yml", ".json", ".toml"
    };

    for (const auto& e : fs::recursive_directory_iterator(
             root, fs::directory_options::skip_permission_denied)) {
        if (!e.is_regular_file()) continue;
        if (e.file_size() > 1'048'576) continue;

        auto ext = e.path().extension().string();
        std::transform(ext.begin(), ext.end(), ext.begin(), ::tolower);
        if (!code_exts.contains(ext)) continue;

        auto name = e.path().filename().string();
        if (name.starts_with(".")) continue;

        auto rel = fs::relative(e.path(), root).string();
        std::replace(rel.begin(), rel.end(), '\\', '/');

        // Skip build/vendor directories
        if (rel.find("build/") != std::string::npos ||
            rel.find("node_modules/") != std::string::npos ||
            rel.find("vcpkg_installed/") != std::string::npos ||
            rel.find("__pycache__/") != std::string::npos) continue;

        FileScore fs_entry;
        fs_entry.path = rel;

        // Score 1: filename match (high value)
        std::string lower_name = name;
        std::transform(lower_name.begin(), lower_name.end(), lower_name.begin(), ::tolower);
        for (const auto& token : tokens) {
            if (lower_name.find(token) != std::string::npos) {
                fs_entry.score += 5.0;
                fs_entry.evidence.push_back("filename:" + token);
            }
        }

        // Score 2: path component match
        std::string lower_path = rel;
        std::transform(lower_path.begin(), lower_path.end(), lower_path.begin(), ::tolower);
        for (const auto& token : tokens) {
            if (lower_path.find(token) != std::string::npos && lower_name.find(token) == std::string::npos) {
                fs_entry.score += 2.0;
                fs_entry.evidence.push_back("path:" + token);
            }
        }

        // Score 3: content match (sample first 200 lines)
        if (fs_entry.score > 0 || tokens.size() <= 3) {
            std::ifstream file(e.path());
            if (file.is_open()) {
                std::string line;
                int ln = 0;
                while (std::getline(file, line) && ln < 200) {
                    ln++;
                    std::string lower_line = line;
                    std::transform(lower_line.begin(), lower_line.end(), lower_line.begin(), ::tolower);
                    for (const auto& token : tokens) {
                        if (lower_line.find(token) != std::string::npos) {
                            fs_entry.score += 1.0;
                            break;  // One point per line max
                        }
                    }
                }
                fs_entry.line_count = ln;
            }
        }

        if (fs_entry.score > 0) {
            scores.push_back(fs_entry);
        }
    }

    // Sort by score descending
    std::sort(scores.begin(), scores.end(),
              [](const auto& a, const auto& b) { return a.score > b.score; });

    // Limit results
    if (static_cast<int>(scores.size()) > max_results) {
        scores.resize(max_results);
    }

    json results = json::array();
    std::string text = std::format("Top {} files for task: \"{}\"\n\n", scores.size(), query);
    for (const auto& s : scores) {
        json item = {
            {"path", s.path},
            {"score", s.score},
            {"line_count", s.line_count},
            {"evidence", s.evidence}
        };
        results.push_back(item);
        text += std::format("  {:.1f}  {}  ({})\n", s.score, s.path,
                            s.evidence.empty() ? "" : s.evidence[0]);
    }

    return {true, text, results};
}

} // anonymous namespace

void registerAnalysisTools(
    ai::ToolRegistry& registry,
    std::shared_ptr<security::Governor> governor) {

    registry.registerTool(makeGovernedTool(
        "extract_symbols",
        "Extract function, class, struct, enum, and macro definitions from source files. "
        "Like ctags but built-in. Returns symbols with name, kind, file, line, signature, scope.",
        json{
            {"type", "object"},
            {"properties", {
                {"path", {{"type", "string"}, {"description", "Directory or file to index"}}},
                {"file_pattern", {{"type", "string"}, {"description", "Filter to specific file names/extensions"}}},
                {"max_files", {{"type", "integer"}, {"description", "Maximum files to index (default: 200)"}}}
            }},
            {"required", json::array({"path"})}
        },
        governor, extractSymbols
    ));

    registry.registerTool(makeGovernedTool(
        "analyze_includes",
        "Build an include/import dependency graph for the project. Shows which files include what, "
        "and identifies 'hub' files (most-included). Helps understand architecture and change impact.",
        json{
            {"type", "object"},
            {"properties", {
                {"path", {{"type", "string"}, {"description", "Project root directory"}}},
                {"max_files", {{"type", "integer"}, {"description", "Maximum files to scan (default: 200)"}}}
            }},
            {"required", json::array({"path"})}
        },
        governor, analyzeIncludes
    ));

    registry.registerTool(makeGovernedTool(
        "parse_build_errors",
        "Parse compiler/build output into structured errors and warnings. Supports MSVC, GCC/Clang, "
        "and CMake error formats. Returns file, line, column, severity, code, message for each.",
        json{
            {"type", "object"},
            {"properties", {
                {"build_output", {{"type", "string"}, {"description", "Raw build output text to parse"}}},
                {"format", {{"type", "string"}, {"description", "Parser format: auto, msvc, gcc, cmake (default: auto)"}}}
            }},
            {"required", json::array({"build_output"})}
        },
        governor, parseBuildErrors
    ));

    registry.registerTool(makeGovernedTool(
        "suggest_context",
        "Given a task description, rank project files by relevance. Scores by filename, path, and content "
        "matches. Use BEFORE reading files to know where to start. Like an AI-powered 'go to definition'.",
        json{
            {"type", "object"},
            {"properties", {
                {"query", {{"type", "string"}, {"description", "Describe what you're working on (e.g., 'fix timeout in packet parser')"}}},
                {"path", {{"type", "string"}, {"description", "Project root directory"}}},
                {"max_results", {{"type", "integer"}, {"description", "Maximum files to return (default: 10)"}}}
            }},
            {"required", json::array({"query"})}
        },
        governor, suggestContext
    ));
}

} // namespace wizard::tools
