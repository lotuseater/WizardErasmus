#define NOMINMAX
#define WIN32_LEAN_AND_MEAN

#include "lsp/lsp_client.h"

#include <spdlog/spdlog.h>

#ifdef _WIN32
#include <windows.h>
#else
#include <unistd.h>
#include <signal.h>
#include <sys/wait.h>
#include <fcntl.h>
#include <poll.h>
#include <wordexp.h>
#endif

#include <sstream>
#include <format>
#include <chrono>
#include <algorithm>

namespace wizard::lsp {

// ── URI conversion ──

std::string pathToUri(const std::filesystem::path& path) {
    auto abs = std::filesystem::absolute(path).string();
    std::replace(abs.begin(), abs.end(), '\\', '/');
    // Ensure starts with /
    if (!abs.empty() && abs[0] != '/') {
        abs = "/" + abs;
    }
    return "file://" + abs;
}

std::string uriToPath(const std::string& uri) {
    std::string path = uri;
    if (path.starts_with("file:///")) {
        path = path.substr(8);  // Remove "file:///"
    } else if (path.starts_with("file://")) {
        path = path.substr(7);  // Remove "file://"
    }
    // URL decode (basic: %20 -> space, etc.)
    std::string decoded;
    for (size_t i = 0; i < path.size(); i++) {
        if (path[i] == '%' && i + 2 < path.size()) {
            int val = 0;
            std::sscanf(path.substr(i + 1, 2).c_str(), "%x", &val);
            decoded += static_cast<char>(val);
            i += 2;
        } else {
            decoded += path[i];
        }
    }
    return decoded;
}

// ── Construction ──

LspClient::LspClient(const std::string& server_cmd, const std::string& language_id)
    : server_cmd_(server_cmd), language_id_(language_id) {}

LspClient::~LspClient() {
    stop();
}

// ── Process Management (Windows) ──

#ifdef _WIN32

bool LspClient::spawnProcess() {
    SECURITY_ATTRIBUTES sa = {};
    sa.nLength = sizeof(sa);
    sa.bInheritHandle = TRUE;

    HANDLE stdin_read, stdout_write;

    // Create pipes
    if (!CreatePipe(&stdin_read, &stdin_write_, &sa, 0) ||
        !CreatePipe(&stdout_read_, &stdout_write, &sa, 0)) {
        spdlog::error("LSP: Failed to create pipes");
        return false;
    }

    // Don't inherit our end of the pipes
    SetHandleInformation(stdin_write_, HANDLE_FLAG_INHERIT, 0);
    SetHandleInformation(stdout_read_, HANDLE_FLAG_INHERIT, 0);

    STARTUPINFOA si = {};
    si.cb = sizeof(si);
    si.dwFlags = STARTF_USESTDHANDLES;
    si.hStdInput = stdin_read;
    si.hStdOutput = stdout_write;
    si.hStdError = GetStdHandle(STD_ERROR_HANDLE);

    PROCESS_INFORMATION pi = {};

    std::string cmd = server_cmd_;
    if (!CreateProcessA(nullptr, cmd.data(), nullptr, nullptr, TRUE,
                        CREATE_NO_WINDOW, nullptr, root_path_.string().c_str(),
                        &si, &pi)) {
        spdlog::error("LSP: Failed to spawn '{}' (error={})", server_cmd_, GetLastError());
        CloseHandle(stdin_read);
        CloseHandle(stdout_write);
        return false;
    }

    process_handle_ = pi.hProcess;
    CloseHandle(pi.hThread);
    CloseHandle(stdin_read);
    CloseHandle(stdout_write);

    return true;
}

#else

bool LspClient::spawnProcess() {
    int stdin_pipe[2];
    int stdout_pipe[2];

    if (pipe(stdin_pipe) != 0 || pipe(stdout_pipe) != 0) {
        spdlog::error("LSP: Failed to create pipes");
        return false;
    }

    wordexp_t words{};
    if (wordexp(server_cmd_.c_str(), &words, WRDE_NOCMD | WRDE_SHOWERR) != 0 ||
        words.we_wordc == 0) {
        spdlog::error("LSP: Failed to parse command '{}'", server_cmd_);
        wordfree(&words);
        close(stdin_pipe[0]); close(stdin_pipe[1]);
        close(stdout_pipe[0]); close(stdout_pipe[1]);
        return false;
    }

    pid_t child = fork();
    if (child < 0) {
        spdlog::error("LSP: fork() failed: {}", strerror(errno));
        wordfree(&words);
        close(stdin_pipe[0]); close(stdin_pipe[1]);
        close(stdout_pipe[0]); close(stdout_pipe[1]);
        return false;
    }

    if (child == 0) {
        dup2(stdin_pipe[0], STDIN_FILENO);
        dup2(stdout_pipe[1], STDOUT_FILENO);
        close(stdin_pipe[0]); close(stdin_pipe[1]);
        close(stdout_pipe[0]); close(stdout_pipe[1]);

        if (!root_path_.empty()) {
            (void)chdir(root_path_.string().c_str());
        }

        std::vector<char*> argv;
        for (size_t i = 0; i < words.we_wordc; ++i)
            argv.push_back(words.we_wordv[i]);
        argv.push_back(nullptr);

        execvp(argv[0], argv.data());
        _exit(127);
    }

    wordfree(&words);
    close(stdin_pipe[0]);
    close(stdout_pipe[1]);

    stdin_fd_ = stdin_pipe[1];
    stdout_fd_ = stdout_pipe[0];
    pid_ = child;

    fcntl(stdout_fd_, F_SETFL, fcntl(stdout_fd_, F_GETFL) | O_NONBLOCK);

    return true;
}

#endif

// ── Start/Stop ──

bool LspClient::start(const std::filesystem::path& root_path) {
    root_path_ = std::filesystem::absolute(root_path);

    if (!spawnProcess()) return false;
    running_ = true;

    // Start reader thread
    reader_thread_ = std::thread([this]() { readResponses(); });

    // Send initialize request
    json init_params = {
        {"processId", static_cast<int>(
#ifdef _WIN32
            GetCurrentProcessId()
#else
            getpid()
#endif
        )},
        {"rootUri", pathToUri(root_path_)},
        {"capabilities", {
            {"textDocument", {
                {"synchronization", {{"dynamicRegistration", false}, {"didSave", true}}},
                {"completion", {{"completionItem", {{"snippetSupport", false}}}}},
                {"hover", {{"contentFormat", json::array({"plaintext", "markdown"})}}},
                {"definition", {{"dynamicRegistration", false}}},
                {"references", {{"dynamicRegistration", false}}},
                {"documentSymbol", {{"dynamicRegistration", false}}},
                {"publishDiagnostics", {{"relatedInformation", true}}}
            }},
            {"workspace", {
                {"symbol", {{"dynamicRegistration", false}}},
                {"workspaceFolders", true}
            }}
        }},
        {"workspaceFolders", json::array({
            {{"uri", pathToUri(root_path_)}, {"name", root_path_.filename().string()}}
        })}
    };

    auto result = sendRequest("initialize", init_params);
    if (result.is_null() || result.contains("error")) {
        spdlog::error("LSP: initialize failed");
        stop();
        return false;
    }

    // Send initialized notification
    sendNotification("initialized", json::object());

    spdlog::info("LSP: {} started for {}", server_cmd_, root_path_.string());
    return true;
}

void LspClient::stop() {
    if (!running_) return;
    running_ = false;

    // Send shutdown request
    try {
        sendRequest("shutdown", json::object());
        sendNotification("exit", json::object());
    } catch (...) {}

#ifdef _WIN32
    if (stdin_write_) { CloseHandle(stdin_write_); stdin_write_ = nullptr; }
    if (stdout_read_) { CloseHandle(stdout_read_); stdout_read_ = nullptr; }
    if (process_handle_) {
        TerminateProcess(process_handle_, 0);
        CloseHandle(process_handle_);
        process_handle_ = nullptr;
    }
#else
    if (stdin_fd_ >= 0) { close(stdin_fd_); stdin_fd_ = -1; }
    if (stdout_fd_ >= 0) { close(stdout_fd_); stdout_fd_ = -1; }
    if (pid_ > 0) {
        kill(pid_, SIGTERM);
        int status = 0;
        int ret = waitpid(pid_, &status, WNOHANG);
        if (ret == 0) {
            std::this_thread::sleep_for(std::chrono::milliseconds(100));
            ret = waitpid(pid_, &status, WNOHANG);
            if (ret == 0) {
                kill(pid_, SIGKILL);
                waitpid(pid_, &status, 0);
            }
        }
        pid_ = 0;
    }
#endif

    if (reader_thread_.joinable()) {
        reader_thread_.join();
    }

    spdlog::info("LSP: {} stopped", server_cmd_);
}

// ── JSON-RPC Layer ──

json LspClient::sendRequest(const std::string& method, const json& params) {
    int id = next_id_++;
    json msg = {
        {"jsonrpc", "2.0"},
        {"id", id},
        {"method", method},
        {"params", params}
    };

    auto body = msg.dump();
    auto header = std::format("Content-Length: {}\r\n\r\n", body.size());
    auto full = header + body;

#ifdef _WIN32
    DWORD written;
    WriteFile(stdin_write_, full.c_str(), static_cast<DWORD>(full.size()), &written, nullptr);
#else
    const char* ptr = full.c_str();
    size_t remaining = full.size();
    while (remaining > 0) {
        ssize_t n = write(stdin_fd_, ptr, remaining);
        if (n <= 0) break;
        ptr += n;
        remaining -= static_cast<size_t>(n);
    }
#endif

    return waitForResponse(id);
}

void LspClient::sendNotification(const std::string& method, const json& params) {
    json msg = {
        {"jsonrpc", "2.0"},
        {"method", method},
        {"params", params}
    };

    auto body = msg.dump();
    auto header = std::format("Content-Length: {}\r\n\r\n", body.size());
    auto full = header + body;

#ifdef _WIN32
    DWORD written;
    WriteFile(stdin_write_, full.c_str(), static_cast<DWORD>(full.size()), &written, nullptr);
#else
    const char* ptr = full.c_str();
    size_t remaining = full.size();
    while (remaining > 0) {
        ssize_t n = write(stdin_fd_, ptr, remaining);
        if (n <= 0) break;
        ptr += n;
        remaining -= static_cast<size_t>(n);
    }
#endif
}

void LspClient::readResponses() {
    std::string buffer;
    char chunk[4096];

    while (running_) {
#ifdef _WIN32
        DWORD available = 0;
        if (!PeekNamedPipe(stdout_read_, nullptr, 0, nullptr, &available, nullptr) || available == 0) {
            std::this_thread::sleep_for(std::chrono::milliseconds(10));
            continue;
        }

        DWORD bytes_read;
        if (!ReadFile(stdout_read_, chunk, std::min(available, DWORD(sizeof(chunk))),
                      &bytes_read, nullptr) || bytes_read == 0) {
            break;
        }
        buffer.append(chunk, bytes_read);
#else
        struct pollfd pfd = {stdout_fd_, POLLIN, 0};
        int ret = poll(&pfd, 1, 50);
        if (ret <= 0 || !(pfd.revents & POLLIN)) {
            if (ret == 0) continue;
            break;
        }

        ssize_t bytes_read = read(stdout_fd_, chunk, sizeof(chunk));
        if (bytes_read <= 0) break;
        buffer.append(chunk, static_cast<size_t>(bytes_read));
#endif

        // Parse messages from buffer
        while (true) {
            // Find Content-Length header
            auto header_end = buffer.find("\r\n\r\n");
            if (header_end == std::string::npos) break;

            auto header = buffer.substr(0, header_end);
            auto cl_pos = header.find("Content-Length: ");
            if (cl_pos == std::string::npos) {
                buffer.erase(0, header_end + 4);
                continue;
            }

            int content_length = std::stoi(header.substr(cl_pos + 16));
            size_t msg_start = header_end + 4;
            size_t msg_end = msg_start + content_length;

            if (buffer.size() < msg_end) break;  // Incomplete message

            std::string body = buffer.substr(msg_start, content_length);
            buffer.erase(0, msg_end);

            try {
                auto msg = json::parse(body);

                // Handle response (has "id")
                if (msg.contains("id") && !msg["id"].is_null()) {
                    std::lock_guard lock(response_mutex_);
                    responses_[msg["id"].get<int>()] = msg;
                }

                // Handle notification (e.g., publishDiagnostics)
                if (msg.contains("method") && msg["method"] == "textDocument/publishDiagnostics") {
                    auto uri = msg["params"].value("uri", "");
                    std::vector<Diagnostic> diags;
                    for (const auto& d : msg["params"]["diagnostics"]) {
                        Diagnostic diag;
                        diag.file = uriToPath(uri);
                        diag.line = d["range"]["start"].value("line", 0);
                        diag.character = d["range"]["start"].value("character", 0);
                        int sev = d.value("severity", 1);
                        diag.severity = sev == 1 ? "error" : sev == 2 ? "warning" : sev == 3 ? "info" : "hint";
                        diag.message = d.value("message", "");
                        diag.source = d.value("source", "");
                        diag.code = d.contains("code") ? d["code"].dump() : "";
                        diags.push_back(diag);
                    }
                    std::lock_guard lock(diag_mutex_);
                    diagnostics_[uri] = diags;
                }
            } catch (const json::exception& e) {
                spdlog::warn("LSP: JSON parse error: {}", e.what());
            }
        }
    }
}

json LspClient::waitForResponse(int id, int timeout_ms) {
    auto deadline = std::chrono::steady_clock::now() + std::chrono::milliseconds(timeout_ms);

    while (std::chrono::steady_clock::now() < deadline) {
        {
            std::lock_guard lock(response_mutex_);
            auto it = responses_.find(id);
            if (it != responses_.end()) {
                auto result = it->second;
                responses_.erase(it);
                if (result.contains("result")) return result["result"];
                if (result.contains("error")) return result;
                return result;
            }
        }
        std::this_thread::sleep_for(std::chrono::milliseconds(10));
    }

    spdlog::warn("LSP: Timeout waiting for response id={}", id);
    return json();
}

// ── LSP Operations ──

void LspClient::didOpen(const std::string& uri, const std::string& content) {
    sendNotification("textDocument/didOpen", {
        {"textDocument", {
            {"uri", uri},
            {"languageId", language_id_},
            {"version", 1},
            {"text", content}
        }}
    });
}

void LspClient::didChange(const std::string& uri, const std::string& content) {
    static int version = 2;
    sendNotification("textDocument/didChange", {
        {"textDocument", {{"uri", uri}, {"version", version++}}},
        {"contentChanges", json::array({{{"text", content}}})}
    });
}

std::expected<std::vector<Location>, std::string> LspClient::definition(
    const std::string& uri, int line, int character) {

    auto result = sendRequest("textDocument/definition", {
        {"textDocument", {{"uri", uri}}},
        {"position", {{"line", line}, {"character", character}}}
    });

    if (result.is_null()) return std::unexpected("No response");

    std::vector<Location> locations;

    // Result can be a single Location, array of Location, or null
    auto parse_loc = [](const json& j) -> Location {
        Location loc;
        loc.uri = j.value("uri", "");
        if (j.contains("range")) {
            loc.line = j["range"]["start"].value("line", 0);
            loc.character = j["range"]["start"].value("character", 0);
        }
        return loc;
    };

    if (result.is_array()) {
        for (const auto& item : result) locations.push_back(parse_loc(item));
    } else if (result.is_object() && result.contains("uri")) {
        locations.push_back(parse_loc(result));
    }

    return locations;
}

std::expected<std::vector<Location>, std::string> LspClient::references(
    const std::string& uri, int line, int character) {

    auto result = sendRequest("textDocument/references", {
        {"textDocument", {{"uri", uri}}},
        {"position", {{"line", line}, {"character", character}}},
        {"context", {{"includeDeclaration", true}}}
    });

    if (result.is_null()) return std::unexpected("No response");

    std::vector<Location> locations;
    if (result.is_array()) {
        for (const auto& item : result) {
            Location loc;
            loc.uri = item.value("uri", "");
            if (item.contains("range")) {
                loc.line = item["range"]["start"].value("line", 0);
                loc.character = item["range"]["start"].value("character", 0);
            }
            locations.push_back(loc);
        }
    }

    return locations;
}

std::expected<HoverInfo, std::string> LspClient::hover(
    const std::string& uri, int line, int character) {

    auto result = sendRequest("textDocument/hover", {
        {"textDocument", {{"uri", uri}}},
        {"position", {{"line", line}, {"character", character}}}
    });

    if (result.is_null()) return std::unexpected("No response");

    HoverInfo info;
    info.line = line;
    info.character = character;

    if (result.contains("contents")) {
        auto& contents = result["contents"];
        if (contents.is_string()) {
            info.contents = contents.get<std::string>();
        } else if (contents.is_object() && contents.contains("value")) {
            info.contents = contents["value"].get<std::string>();
        } else if (contents.is_array()) {
            for (const auto& item : contents) {
                if (item.is_string()) info.contents += item.get<std::string>() + "\n";
                else if (item.contains("value")) info.contents += item["value"].get<std::string>() + "\n";
            }
        }
    }

    return info;
}

std::vector<Diagnostic> LspClient::getDiagnostics(const std::string& uri) const {
    std::lock_guard lock(diag_mutex_);
    auto it = diagnostics_.find(uri);
    if (it != diagnostics_.end()) return it->second;
    return {};
}

std::expected<std::vector<SymbolInfo>, std::string> LspClient::workspaceSymbol(
    const std::string& query) {

    auto result = sendRequest("workspace/symbol", {{"query", query}});
    if (result.is_null()) return std::unexpected("No response");

    std::vector<SymbolInfo> symbols;
    if (result.is_array()) {
        for (const auto& item : result) {
            SymbolInfo sym;
            sym.name = item.value("name", "");
            sym.kind = std::to_string(item.value("kind", 0));  // LSP SymbolKind enum
            if (item.contains("location")) {
                sym.file = uriToPath(item["location"].value("uri", ""));
                if (item["location"].contains("range")) {
                    sym.line = item["location"]["range"]["start"].value("line", 0);
                }
            }
            sym.container = item.value("containerName", "");
            symbols.push_back(sym);
        }
    }

    return symbols;
}

std::expected<std::vector<SymbolInfo>, std::string> LspClient::documentSymbol(
    const std::string& uri) {

    auto result = sendRequest("textDocument/documentSymbol", {
        {"textDocument", {{"uri", uri}}}
    });

    if (result.is_null()) return std::unexpected("No response");

    std::vector<SymbolInfo> symbols;

    std::function<void(const json&, const std::string&)> extract =
        [&](const json& items, const std::string& container) {
        if (!items.is_array()) return;
        for (const auto& item : items) {
            SymbolInfo sym;
            sym.name = item.value("name", "");
            sym.kind = std::to_string(item.value("kind", 0));
            sym.file = uriToPath(uri);
            sym.container = container;
            if (item.contains("range")) {
                sym.line = item["range"]["start"].value("line", 0);
            } else if (item.contains("selectionRange")) {
                sym.line = item["selectionRange"]["start"].value("line", 0);
            }
            symbols.push_back(sym);

            // Recurse into children (DocumentSymbol has nested children)
            if (item.contains("children")) {
                extract(item["children"], sym.name);
            }
        }
    };

    extract(result, "");
    return symbols;
}

} // namespace wizard::lsp
