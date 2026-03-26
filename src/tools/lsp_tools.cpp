#include "tools/lsp_tools.h"
#include "tools/tool_base.h"

#include <spdlog/spdlog.h>

#include <format>
#include <fstream>
#include <filesystem>
#include <map>

namespace wizard::tools {

using ai::ToolResult;
using ai::json;
namespace fs = std::filesystem;

namespace {

// Lazy-initialized LSP clients (one per language)
std::map<std::string, std::shared_ptr<lsp::LspClient>> g_clients;
std::string g_root_path;

std::shared_ptr<lsp::LspClient> getClient(const std::string& language) {
    auto it = g_clients.find(language);
    if (it != g_clients.end() && it->second->isRunning()) {
        return it->second;
    }

    // Try to start the appropriate LSP server
    std::string cmd;
    std::string lang_id;

    if (language == "cpp" || language == "c") {
        cmd = "clangd";
        lang_id = "cpp";
    } else if (language == "python") {
        cmd = "pyright-langserver --stdio";
        lang_id = "python";
    } else {
        return nullptr;
    }

    auto client = std::make_shared<lsp::LspClient>(cmd, lang_id);
    if (client->start(g_root_path)) {
        g_clients[language] = client;
        spdlog::info("LSP: Started {} for {}", cmd, language);
        return client;
    }

    spdlog::warn("LSP: Failed to start {} — is it installed?", cmd);
    return nullptr;
}

// Detect language from file extension
std::string langFromFile(const std::string& path) {
    auto ext = fs::path(path).extension().string();
    std::transform(ext.begin(), ext.end(), ext.begin(), ::tolower);
    if (ext == ".cpp" || ext == ".cc" || ext == ".cxx" || ext == ".c" ||
        ext == ".h" || ext == ".hpp" || ext == ".hh") return "cpp";
    if (ext == ".py" || ext == ".pyw") return "python";
    return "";
}

// Open file in LSP if not already open
void ensureFileOpen(std::shared_ptr<lsp::LspClient>& client, const std::string& path) {
    auto uri = lsp::pathToUri(fs::path(path));
    std::ifstream f(path);
    if (f.is_open()) {
        std::string content((std::istreambuf_iterator<char>(f)), {});
        client->didOpen(uri, content);
    }
}

ToolResult goToDefinition(const json& input) {
    auto file = input.value("file", "");
    int line = input.value("line", 0);
    int character = input.value("character", 0);

    if (file.empty()) return {false, "file is required", {}};

    auto lang = langFromFile(file);
    if (lang.empty()) return {false, std::format("Unsupported language for: {}", file), {}};

    auto client = getClient(lang);
    if (!client) {
        return {false, std::format("LSP server not available for {}. Install clangd or pyright-langserver.", lang), {}};
    }

    ensureFileOpen(client, file);
    auto uri = lsp::pathToUri(fs::path(file));

    auto result = client->definition(uri, line, character);
    if (!result) return {false, result.error(), {}};

    json locations = json::array();
    std::string text;
    for (const auto& loc : *result) {
        auto path = lsp::uriToPath(loc.uri);
        locations.push_back({
            {"file", path},
            {"line", loc.line + 1},  // Convert to 1-based for display
            {"character", loc.character}
        });
        text += std::format("  {}:{}\n", path, loc.line + 1);
    }

    if (locations.empty()) {
        return {true, "No definition found at this location", json::array()};
    }

    return {true,
            std::format("Definition found:\n{}", text),
            locations};
}

ToolResult findReferences(const json& input) {
    auto file = input.value("file", "");
    int line = input.value("line", 0);
    int character = input.value("character", 0);

    if (file.empty()) return {false, "file is required", {}};

    auto lang = langFromFile(file);
    auto client = getClient(lang);
    if (!client) return {false, "LSP server not available", {}};

    ensureFileOpen(client, file);
    auto uri = lsp::pathToUri(fs::path(file));

    auto result = client->references(uri, line, character);
    if (!result) return {false, result.error(), {}};

    json locations = json::array();
    std::string text;
    for (const auto& loc : *result) {
        auto path = lsp::uriToPath(loc.uri);
        locations.push_back({
            {"file", path}, {"line", loc.line + 1}, {"character", loc.character}
        });
        text += std::format("  {}:{}\n", path, loc.line + 1);
    }

    return {true,
            std::format("{} references found:\n{}", locations.size(), text),
            locations};
}

ToolResult getHover(const json& input) {
    auto file = input.value("file", "");
    int line = input.value("line", 0);
    int character = input.value("character", 0);

    if (file.empty()) return {false, "file is required", {}};

    auto lang = langFromFile(file);
    auto client = getClient(lang);
    if (!client) return {false, "LSP server not available", {}};

    ensureFileOpen(client, file);
    auto uri = lsp::pathToUri(fs::path(file));

    auto result = client->hover(uri, line, character);
    if (!result) return {false, result.error(), {}};

    return {true, result->contents, {{"line", line}, {"character", character}}};
}

ToolResult getDiagnostics(const json& input) {
    auto file = input.value("file", "");

    if (file.empty()) return {false, "file is required", {}};

    auto lang = langFromFile(file);
    auto client = getClient(lang);
    if (!client) return {false, "LSP server not available", {}};

    ensureFileOpen(client, file);
    auto uri = lsp::pathToUri(fs::path(file));

    // Wait a moment for diagnostics to arrive
    std::this_thread::sleep_for(std::chrono::milliseconds(500));

    auto diags = client->getDiagnostics(uri);

    json results = json::array();
    std::string text;
    int errors = 0, warnings = 0;

    for (const auto& d : diags) {
        results.push_back({
            {"file", d.file}, {"line", d.line + 1}, {"character", d.character},
            {"severity", d.severity}, {"message", d.message},
            {"source", d.source}, {"code", d.code}
        });

        text += std::format("  {}:{} [{}] {}\n", d.file, d.line + 1, d.severity, d.message);
        if (d.severity == "error") errors++;
        else if (d.severity == "warning") warnings++;
    }

    return {errors == 0,
            std::format("{} errors, {} warnings:\n{}", errors, warnings, text),
            {{"diagnostics", results}, {"errors", errors}, {"warnings", warnings}}};
}

ToolResult lspWorkspaceSymbols(const json& input) {
    auto query = input.value("query", "");
    auto language = input.value("language", "cpp");

    if (query.empty()) return {false, "query is required", {}};

    auto client = getClient(language);
    if (!client) return {false, "LSP server not available", {}};

    auto result = client->workspaceSymbol(query);
    if (!result) return {false, result.error(), {}};

    json symbols = json::array();
    std::string text;
    for (const auto& sym : *result) {
        symbols.push_back({
            {"name", sym.name}, {"kind", sym.kind},
            {"file", sym.file}, {"line", sym.line + 1},
            {"container", sym.container}
        });
        text += std::format("  {} [{}] {}:{}\n", sym.name, sym.container, sym.file, sym.line + 1);
    }

    return {true,
            std::format("{} symbols matching '{}':\n{}", symbols.size(), query, text),
            symbols};
}

ToolResult startLsp(const json& input) {
    auto path = input.value("path", ".");
    auto language = input.value("language", "cpp");

    g_root_path = std::filesystem::absolute(path).string();

    auto client = getClient(language);
    if (!client) {
        return {false, std::format("Failed to start LSP for {}. Install clangd (C++) or pyright-langserver (Python).", language), {}};
    }

    return {true,
            std::format("LSP server started for {} at {}", language, g_root_path),
            {{"language", language}, {"root", g_root_path}}};
}

} // anonymous namespace

void registerLspTools(
    ai::ToolRegistry& registry,
    std::shared_ptr<security::Governor> governor) {

    registry.registerTool(makeGovernedTool(
        "start_lsp",
        "Start an LSP language server (clangd for C++, pyright for Python) for deep semantic analysis. "
        "Call this once per session before using go_to_definition, find_references, etc.",
        json{
            {"type", "object"},
            {"properties", {
                {"path", {{"type", "string"}, {"description", "Project root directory"}}},
                {"language", {{"type", "string"}, {"enum", {"cpp", "python"}},
                              {"description", "Language: cpp or python (default: cpp)"}}}
            }},
            {"required", json::array({"path"})}
        },
        governor, startLsp
    ));

    registry.registerTool(makeGovernedTool(
        "go_to_definition",
        "Jump to where a symbol is defined. Uses clangd (C++) or Pyright (Python) for true semantic "
        "go-to-definition — not just text search. Requires start_lsp first.",
        json{
            {"type", "object"},
            {"properties", {
                {"file", {{"type", "string"}, {"description", "Source file path"}}},
                {"line", {{"type", "integer"}, {"description", "Line number (0-based)"}}},
                {"character", {{"type", "integer"}, {"description", "Column number (0-based)"}}}
            }},
            {"required", json::array({"file", "line", "character"})}
        },
        governor, goToDefinition
    ));

    registry.registerTool(makeGovernedTool(
        "find_references",
        "Find all references to a symbol across the project. Uses LSP semantic analysis — "
        "more accurate than text search. Shows every file and line where the symbol is used.",
        json{
            {"type", "object"},
            {"properties", {
                {"file", {{"type", "string"}, {"description", "Source file with the symbol"}}},
                {"line", {{"type", "integer"}, {"description", "Line number (0-based)"}}},
                {"character", {{"type", "integer"}, {"description", "Column number (0-based)"}}}
            }},
            {"required", json::array({"file", "line", "character"})}
        },
        governor, findReferences
    ));

    registry.registerTool(makeGovernedTool(
        "get_hover",
        "Get type information and documentation for a symbol. Like hovering in an IDE — shows "
        "function signatures, type definitions, doc comments. Uses LSP semantic analysis.",
        json{
            {"type", "object"},
            {"properties", {
                {"file", {{"type", "string"}, {"description", "Source file"}}},
                {"line", {{"type", "integer"}, {"description", "Line number (0-based)"}}},
                {"character", {{"type", "integer"}, {"description", "Column number (0-based)"}}}
            }},
            {"required", json::array({"file", "line", "character"})}
        },
        governor, getHover
    ));

    registry.registerTool(makeGovernedTool(
        "get_diagnostics",
        "Get compiler errors and warnings for a file from the LSP server. "
        "Returns structured diagnostics with file, line, severity, message. "
        "More accurate than parsing build output — detects errors in real-time.",
        json{
            {"type", "object"},
            {"properties", {
                {"file", {{"type", "string"}, {"description", "Source file to check"}}}
            }},
            {"required", json::array({"file"})}
        },
        governor, getDiagnostics
    ));

    registry.registerTool(makeGovernedTool(
        "lsp_workspace_symbols",
        "Search for symbols across the entire project using the LSP server's index. "
        "Faster and more accurate than regex-based search for finding functions, classes, etc.",
        json{
            {"type", "object"},
            {"properties", {
                {"query", {{"type", "string"}, {"description", "Symbol name to search for (fuzzy matching)"}}},
                {"language", {{"type", "string"}, {"description", "Language: cpp or python (default: cpp)"}}}
            }},
            {"required", json::array({"query"})}
        },
        governor, lspWorkspaceSymbols
    ));
}

} // namespace wizard::tools
