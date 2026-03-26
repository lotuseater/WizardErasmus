#pragma once

#include <string>
#include <vector>
#include <expected>
#include <functional>
#include <mutex>
#include <atomic>
#include <thread>
#include <unordered_map>
#include <filesystem>

#include <nlohmann/json.hpp>

namespace wizard::lsp {

using json = nlohmann::json;

// LSP Location
struct Location {
    std::string uri;
    int line = 0;       // 0-based
    int character = 0;  // 0-based
};

// LSP Diagnostic
struct Diagnostic {
    std::string file;
    int line = 0;
    int character = 0;
    std::string severity;  // "error", "warning", "info", "hint"
    std::string message;
    std::string source;    // "clangd", "pyright", etc.
    std::string code;
};

// LSP Hover result
struct HoverInfo {
    std::string contents;  // Markdown or plaintext
    int line = 0;
    int character = 0;
};

// LSP Symbol
struct SymbolInfo {
    std::string name;
    std::string kind;      // "Function", "Class", "Variable", etc.
    std::string file;
    int line = 0;
    std::string container;
};

// Generic LSP client that speaks JSON-RPC over stdin/stdout of a child process.
// Works with clangd, pyright-langserver, or any LSP server.
class LspClient {
public:
    // server_cmd: e.g., "clangd" or "pyright-langserver --stdio"
    explicit LspClient(const std::string& server_cmd, const std::string& language_id);
    ~LspClient();

    // Non-copyable
    LspClient(const LspClient&) = delete;
    LspClient& operator=(const LspClient&) = delete;

    // Start the server process and initialize LSP
    bool start(const std::filesystem::path& root_path);
    void stop();
    bool isRunning() const { return running_; }

    std::string languageId() const { return language_id_; }

    // ── LSP Requests ──

    // Notify server about a file being opened
    void didOpen(const std::string& uri, const std::string& content);

    // Notify server about a file change
    void didChange(const std::string& uri, const std::string& content);

    // Go to definition
    std::expected<std::vector<Location>, std::string> definition(
        const std::string& uri, int line, int character);

    // Find all references
    std::expected<std::vector<Location>, std::string> references(
        const std::string& uri, int line, int character);

    // Get hover information
    std::expected<HoverInfo, std::string> hover(
        const std::string& uri, int line, int character);

    // Get diagnostics for a file (from last published diagnostics)
    std::vector<Diagnostic> getDiagnostics(const std::string& uri) const;

    // Workspace symbol search
    std::expected<std::vector<SymbolInfo>, std::string> workspaceSymbol(
        const std::string& query);

    // Document symbols (outline)
    std::expected<std::vector<SymbolInfo>, std::string> documentSymbol(
        const std::string& uri);

private:
    // JSON-RPC layer
    json sendRequest(const std::string& method, const json& params);
    void sendNotification(const std::string& method, const json& params);
    void readResponses();
    json waitForResponse(int id, int timeout_ms = 30000);

    // Process management
    bool spawnProcess();

    std::string server_cmd_;
    std::string language_id_;
    std::filesystem::path root_path_;

    // Process handles
#ifdef _WIN32
    void* process_handle_ = nullptr;
    void* stdin_write_ = nullptr;
    void* stdout_read_ = nullptr;
#else
    int stdin_fd_ = -1;
    int stdout_fd_ = -1;
    pid_t pid_ = 0;
#endif

    std::atomic<bool> running_{false};
    std::atomic<int> next_id_{1};

    // Response tracking
    mutable std::mutex response_mutex_;
    std::unordered_map<int, json> responses_;

    // Published diagnostics (uri -> diagnostics)
    mutable std::mutex diag_mutex_;
    std::unordered_map<std::string, std::vector<Diagnostic>> diagnostics_;

    // Reader thread
    std::thread reader_thread_;
};

// Convert file path to LSP URI
std::string pathToUri(const std::filesystem::path& path);

// Convert LSP URI to file path
std::string uriToPath(const std::string& uri);

} // namespace wizard::lsp
