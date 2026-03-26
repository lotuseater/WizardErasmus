#include "tools/index_tools.h"
#include "tools/tool_base.h"

#include <format>

namespace wizard::tools {

using ai::ToolResult;
using ai::json;

namespace {

std::shared_ptr<index::KnowledgeBase> g_kb;  // Shared with all tool closures

ToolResult indexProject(const json& input) {
    auto path = input.value("path", ".");
    int max_files = input.value("max_files", 5000);

    if (!g_kb || !g_kb->isOpen()) {
        return {false, "Knowledge base not initialized", {}};
    }

    auto stats = g_kb->indexProject(std::filesystem::path(path), max_files);

    return {true,
            std::format("Indexed project: {} files scanned, {} re-indexed, {} symbols found ({:.1f}s)",
                        stats.files_scanned, stats.files_indexed,
                        stats.symbols_found, stats.elapsed_seconds),
            {{"files_scanned", stats.files_scanned},
             {"files_indexed", stats.files_indexed},
             {"symbols_found", stats.symbols_found},
             {"elapsed_seconds", stats.elapsed_seconds},
             {"total_files_in_db", g_kb->fileCount()},
             {"total_symbols_in_db", g_kb->symbolCount()}}};
}

ToolResult searchSymbols(const json& input) {
    auto pattern = input.value("pattern", "");
    int limit = input.value("limit", 50);

    if (pattern.empty()) {
        return {false, "pattern is required", {}};
    }

    if (!g_kb || !g_kb->isOpen()) {
        return {false, "Knowledge base not initialized. Run index_project first.", {}};
    }

    auto symbols = g_kb->searchSymbols(pattern, limit);

    json results = json::array();
    std::string text;
    for (const auto& sym : symbols) {
        json s = {
            {"name", sym.name},
            {"kind", index::symbolKindStr(sym.kind)},
            {"file", sym.file},
            {"line", sym.line}
        };
        if (!sym.qualified_name.empty()) s["qualified_name"] = sym.qualified_name;
        if (!sym.signature.empty()) s["signature"] = sym.signature;
        if (!sym.scope.empty()) s["scope"] = sym.scope;
        results.push_back(s);

        text += std::format("  {} {} {}:{}{}\n",
                            index::symbolKindStr(sym.kind), sym.name,
                            sym.file, sym.line,
                            sym.signature.empty() ? "" : " " + sym.signature);
    }

    return {true,
            std::format("Found {} symbols matching '{}'\n{}", symbols.size(), pattern, text),
            results};
}

ToolResult queryIncludes(const json& input) {
    auto name = input.value("name", "");

    if (name.empty()) {
        return {false, "name is required (header name or module)", {}};
    }

    if (!g_kb || !g_kb->isOpen()) {
        return {false, "Knowledge base not initialized. Run index_project first.", {}};
    }

    auto files = g_kb->includedBy(name);

    json results = json::array();
    for (const auto& f : files) results.push_back(f);

    return {true,
            std::format("{} files include/import '{}'", files.size(), name),
            results};
}

ToolResult smartContext(const json& input) {
    auto query = input.value("query", "");
    auto path = input.value("path", ".");
    int max_results = input.value("max_results", 10);

    if (query.empty()) {
        return {false, "query is required (describe your task)", {}};
    }

    if (!g_kb || !g_kb->isOpen()) {
        return {false, "Knowledge base not initialized. Run index_project first.", {}};
    }

    // Re-index if needed (quick incremental)
    g_kb->indexProject(std::filesystem::path(path), 5000);

    auto suggestions = g_kb->suggestContext(query, max_results);

    json results = json::array();
    std::string text = std::format("Top {} files for: \"{}\"\n\n", suggestions.size(), query);

    for (const auto& s : suggestions) {
        json item = {
            {"path", s.path},
            {"score", s.score},
            {"line_count", s.line_count},
            {"evidence", s.evidence}
        };
        results.push_back(item);

        std::string ev_str;
        for (size_t i = 0; i < std::min(size_t(3), s.evidence.size()); i++) {
            if (i > 0) ev_str += ", ";
            ev_str += s.evidence[i];
        }
        text += std::format("  {:5.1f}  {}  [{}]\n", s.score, s.path, ev_str);
    }

    return {true, text, results};
}

ToolResult kbStatus(const json& /*input*/) {
    if (!g_kb || !g_kb->isOpen()) {
        return {false, "Knowledge base not initialized", {}};
    }

    return {true,
            std::format("Knowledge base: {} files, {} symbols ({})",
                        g_kb->fileCount(), g_kb->symbolCount(),
                        g_kb->dbPath().string()),
            {{"file_count", g_kb->fileCount()},
             {"symbol_count", g_kb->symbolCount()},
             {"db_path", g_kb->dbPath().string()}}};
}

} // anonymous namespace

void registerIndexTools(
    ai::ToolRegistry& registry,
    std::shared_ptr<security::Governor> governor,
    std::shared_ptr<index::KnowledgeBase> kb) {

    g_kb = std::move(kb);

    registry.registerTool(makeGovernedTool(
        "index_project",
        "Build or update the project knowledge base (SQLite). Indexes symbols, includes, relations. "
        "Incremental — only re-indexes changed files. Run this first for deep code understanding.",
        json{
            {"type", "object"},
            {"properties", {
                {"path", {{"type", "string"}, {"description", "Project root directory"}}},
                {"max_files", {{"type", "integer"}, {"description", "Maximum files to scan (default: 5000)"}}}
            }},
            {"required", json::array({"path"})}
        },
        governor, indexProject
    ));

    registry.registerTool(makeGovernedTool(
        "search_symbols",
        "Search the knowledge base for function, class, struct, enum, or macro definitions. "
        "Returns name, kind, file, line, signature. Much faster than grep for finding definitions.",
        json{
            {"type", "object"},
            {"properties", {
                {"pattern", {{"type", "string"}, {"description", "Symbol name pattern (supports SQL LIKE: % = wildcard)"}}},
                {"limit", {{"type", "integer"}, {"description", "Maximum results (default: 50)"}}}
            }},
            {"required", json::array({"pattern"})}
        },
        governor, searchSymbols
    ));

    registry.registerTool(makeGovernedTool(
        "query_includes",
        "Find which files include/import a given header or module. "
        "Useful for understanding change impact — 'if I change this header, what breaks?'",
        json{
            {"type", "object"},
            {"properties", {
                {"name", {{"type", "string"}, {"description", "Header or module name to search for"}}}
            }},
            {"required", json::array({"name"})}
        },
        governor, queryIncludes
    ));

    registry.registerTool(makeGovernedTool(
        "smart_context",
        "AI-powered file ranking: describe what you're working on, get the most relevant files ranked by "
        "symbol matches, path relevance, and dependency graph. Uses the SQLite knowledge base. "
        "Better than suggest_context — uses indexed data instead of scanning each time.",
        json{
            {"type", "object"},
            {"properties", {
                {"query", {{"type", "string"}, {"description", "Describe your task (e.g., 'fix timeout in packet parser')"}}},
                {"path", {{"type", "string"}, {"description", "Project root directory"}}},
                {"max_results", {{"type", "integer"}, {"description", "Max files to return (default: 10)"}}}
            }},
            {"required", json::array({"query"})}
        },
        governor, smartContext
    ));

    registry.registerTool(makeGovernedTool(
        "kb_status",
        "Show knowledge base status: file count, symbol count, database location.",
        json{
            {"type", "object"},
            {"properties", {}},
            {"required", json::array()}
        },
        governor, kbStatus
    ));
}

} // namespace wizard::tools
