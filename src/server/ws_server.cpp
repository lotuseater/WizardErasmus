#include "server/ws_server.h"

#include <ixwebsocket/IXSocketTLSOptions.h>
#include <spdlog/spdlog.h>
#include <nlohmann/json.hpp>

#include <openssl/pem.h>
#include <openssl/x509.h>
#include <openssl/x509v3.h>
#include <openssl/evp.h>
#include <openssl/rsa.h>

#include <chrono>
#include <filesystem>
#include <format>
#include <fstream>
#include <thread>

namespace wizard::server {

WsServer::WsServer(ServerConfig config, std::shared_ptr<core::Engine> engine)
    : config_(std::move(config))
    , engine_(std::move(engine))
    , auth_(config_.psk_hex) {}

WsServer::~WsServer() {
    stop();
}

void WsServer::start() {
    if (running_) return;

    server_ = std::make_unique<ix::WebSocketServer>(
        config_.port, config_.bind_address);

    // Disable per-message deflate compression.
    // OkHttp (Android) rejects ixwebsocket's extension negotiation (code 1010).
    server_->disablePerMessageDeflate();

    // Configure TLS if enabled
    if (config_.tls && !config_.tls_cert.empty() && !config_.tls_key.empty()) {
        ix::SocketTLSOptions tlsOptions;
        tlsOptions.tls = true;
        tlsOptions.certFile = config_.tls_cert;
        tlsOptions.keyFile = config_.tls_key;
        tlsOptions.caFile = "NONE";  // Self-signed: don't verify client certs
        server_->setTLSOptions(tlsOptions);
        spdlog::info("TLS enabled: cert={}, key={}", config_.tls_cert, config_.tls_key);
    }

    server_->setOnClientMessageCallback(
        [this](std::shared_ptr<ix::ConnectionState> state,
               ix::WebSocket& ws,
               const ix::WebSocketMessagePtr& msg) {
            handleConnection(state, ws, msg);
        });

    auto res = server_->listen();
    if (!res.first) {
        spdlog::error("Failed to start WebSocket server: {}", res.second);
        return;
    }

    server_->start();
    running_ = true;

    std::string scheme = config_.tls ? "wss" : "ws";
    spdlog::info("MHP WebSocket server listening on {}://{}:{}",
                 scheme, config_.bind_address, config_.port);
    if (auth_.hasPsk()) {
        spdlog::info("PSK authentication enabled");
    } else {
        spdlog::warn("No PSK configured — connections will not require authentication");
    }
}

void WsServer::stop() {
    if (!running_) return;

    if (server_) {
        server_->stop();
        server_.reset();
    }

    {
        std::lock_guard lock(sessions_mutex_);
        sessions_.clear();
    }

    running_ = false;
    spdlog::info("MHP WebSocket server stopped");
}

bool WsServer::isRunning() const {
    return running_;
}

std::string WsServer::pairingCode() const {
    return auth_.pairingCode();
}

size_t WsServer::clientCount() const {
    std::lock_guard lock(sessions_mutex_);
    return sessions_.size();
}

void WsServer::handleConnection(std::shared_ptr<ix::ConnectionState> state,
                                 ix::WebSocket& ws,
                                 const ix::WebSocketMessagePtr& msg) {
    const auto& conn_id = state->getId();

    switch (msg->type) {
    case ix::WebSocketMessageType::Open: {
        spdlog::info("Client connected: {} from {}", conn_id, msg->openInfo.uri);

        ClientSession session;
        session.id = conn_id;

        // Try PSK auth from header
        if (authenticateFromHeaders(session, msg->openInfo)) {
            spdlog::info("Client {} authenticated via header", conn_id);
        } else if (!auth_.hasPsk()) {
            session.authenticated = true;
            spdlog::warn("Client {} allowed without auth (dev mode)", conn_id);
        }

        {
            std::lock_guard lock(sessions_mutex_);
            sessions_[conn_id] = session;
        }

        sendJson(ws, session, "auth_status", {
            {"authenticated", session.authenticated},
            {"session_id", conn_id},
            {"server", "Wizard Erasmus"},
            {"version", "0.1.0"}
        });
        break;
    }

    case ix::WebSocketMessageType::Close: {
        spdlog::info("Client disconnected: {} (code={})",
                     conn_id, msg->closeInfo.code);
        std::lock_guard lock(sessions_mutex_);
        sessions_.erase(conn_id);
        break;
    }

    case ix::WebSocketMessageType::Message: {
        // Copy session data under lock, then process WITHOUT holding the mutex.
        // This is critical because processMessage() calls Claude CLI (5-60s)
        // and we must not block other WebSocket callbacks during that time.
        ClientSession session_copy;
        {
            std::lock_guard lock(sessions_mutex_);
            auto it = sessions_.find(conn_id);
            if (it == sessions_.end()) return;
            session_copy = it->second;
        }

        if (msg->binary) {
            std::vector<uint8_t> data(msg->str.begin(), msg->str.end());
            handleBinaryMessage(session_copy, ws, data);
        } else {
            handleTextMessage(session_copy, ws, msg->str);
        }

        // Update sequence number back
        {
            std::lock_guard lock(sessions_mutex_);
            auto it = sessions_.find(conn_id);
            if (it != sessions_.end()) {
                it->second.next_sequence = session_copy.next_sequence;
                it->second.authenticated = session_copy.authenticated;
            }
        }
        break;
    }

    case ix::WebSocketMessageType::Error: {
        spdlog::error("WebSocket error for {}: {}", conn_id, msg->errorInfo.reason);
        break;
    }

    default:
        break;
    }
}

bool WsServer::authenticateFromHeaders(ClientSession& session,
                                        const ix::WebSocketOpenInfo& openInfo) {
    for (const auto& [key, value] : openInfo.headers) {
        if (key == "X-MHP-Auth" || key == "x-mhp-auth") {
            if (auth_.validateChallenge(value)) {
                session.authenticated = true;
                return true;
            }
            spdlog::warn("Client {} sent invalid PSK", session.id);
            return false;
        }
    }
    return false;
}

void WsServer::handleTextMessage(ClientSession& session, ix::WebSocket& ws,
                                  const std::string& text) {
    try {
        auto j = nlohmann::json::parse(text);
        std::string type = j.value("type", "");

        // Auth flow
        if (!session.authenticated) {
            if (type == "auth" || type == "auth_handshake") {
                std::string psk = j.value("psk", "");
                if (auth_.validateChallenge(psk)) {
                    session.authenticated = true;
                    spdlog::info("Client {} authenticated via message", session.id);
                    sendJson(ws, session, "auth_status", {
                        {"authenticated", true},
                        {"session_id", session.id}
                    });
                } else {
                    sendJson(ws, session, "auth_status", {
                        {"authenticated", false},
                        {"error", "Invalid pre-shared key"}
                    });
                }
                return;
            }
            sendJson(ws, session, "error", {
                {"code", 401},
                {"message", "Authentication required"}
            });
            return;
        }

        // Authenticated message handling
        if (type == "text" || type == "text_message") {
            std::string user_text = j.value("text", "");
            if (user_text.empty()) {
                sendJson(ws, session, "error", {
                    {"code", 400}, {"message", "Empty message"}
                });
                return;
            }

            spdlog::info("Message from {}: {}", session.id, user_text.substr(0, 80));

            // Smart intent detection: if the message maps to a direct tool, execute it
            // instead of going through Claude CLI (which can't use tools)
            auto lower_text = user_text;
            std::transform(lower_text.begin(), lower_text.end(), lower_text.begin(), ::tolower);

            struct IntentMatch {
                std::vector<std::string> keywords;
                std::string tool;
                std::function<nlohmann::json()> input_fn;
            };

            // Get first workspace path for tool inputs
            std::string ws_path = "C:/Users/Oleh/Documents/GitHub";

            std::vector<IntentMatch> intents = {
                {{"index", "project", "scan"}, "index_project", [&]{ return nlohmann::json{{"path", ws_path}}; }},
                {{"git status", "status"}, "git_status", [&]{ return nlohmann::json{{"path", ws_path}}; }},
                {{"git diff", "diff", "changes"}, "git_diff", [&]{ return nlohmann::json{{"path", ws_path}}; }},
                {{"git log", "commit history", "recent commits"}, "git_log", [&]{ return nlohmann::json{{"path", ws_path}}; }},
                {{"knowledge base", "kb status"}, "kb_status", [&]{ return nlohmann::json{}; }},
                {{"list tools", "what tools", "your tools"}, "kb_status", [&]{ return nlohmann::json{}; }},
                {{"project structure", "directory tree", "list files"}, "list_directory_tree", [&]{ return nlohmann::json{{"path", ws_path}}; }},
            };

            // Compound intents: "study project", "improve project" etc.
            bool is_study = lower_text.find("study") != std::string::npos ||
                           lower_text.find("improve") != std::string::npos ||
                           lower_text.find("analyze") != std::string::npos;
            if (is_study) {
                spdlog::info("Compound intent: study/improve project");
                auto session_copy2 = session;
                std::thread([this, session_copy2, &ws, ws_path]() mutable {
                    std::string report;

                    // 1. Index project
                    auto idx = engine_->toolRegistry().execute("index_project", {{"path", ws_path}});
                    if (idx) report += "## Project Index\n" + idx->content + "\n\n";

                    // 2. Git status
                    auto gs = engine_->toolRegistry().execute("git_status", {{"path", ws_path}});
                    if (gs) report += "## Git Status\n" + gs->content + "\n\n";

                    // 3. Directory tree
                    auto tree = engine_->toolRegistry().execute("list_directory_tree", {{"path", ws_path, "max_depth", 2}});
                    if (tree) report += "## Project Structure\n" + tree->content.substr(0, 2000) + "\n\n";

                    // 4. Include analysis
                    auto inc = engine_->toolRegistry().execute("analyze_includes", {{"path", ws_path}});
                    if (inc) report += "## Dependencies\n" + inc->content + "\n\n";

                    try {
                        sendJson(ws, session_copy2, "text_response", {
                            {"text", report}, {"sender", "wizard"},
                            {"timestamp", std::chrono::duration_cast<std::chrono::milliseconds>(
                                std::chrono::system_clock::now().time_since_epoch()).count()}
                        });
                    } catch (...) {}
                    {
                        std::lock_guard lock(sessions_mutex_);
                        auto it = sessions_.find(session_copy2.id);
                        if (it != sessions_.end()) it->second.next_sequence = session_copy2.next_sequence;
                    }
                }).detach();
                return;
            }

            bool handled = false;
            for (const auto& intent : intents) {
                for (const auto& kw : intent.keywords) {
                    if (lower_text.find(kw) != std::string::npos) {
                        spdlog::info("Intent matched: {} -> {}", kw, intent.tool);
                        auto input = intent.input_fn();
                        auto session_copy2 = session;

                        // Execute tool directly
                        std::thread([this, session_copy2, &ws, tool_name = intent.tool, input]() mutable {
                            auto result = engine_->toolRegistry().execute(tool_name, input);
                            std::string text;
                            if (result) {
                                text = result->content;
                                if (!result->structured_data.is_null())
                                    text += "\n" + result->structured_data.dump(2).substr(0, 3000);
                            } else {
                                text = "Tool error: " + result.error();
                            }
                            try {
                                sendJson(ws, session_copy2, "text_response", {
                                    {"text", text}, {"sender", "wizard"}, {"tool", tool_name},
                                    {"timestamp", std::chrono::duration_cast<std::chrono::milliseconds>(
                                        std::chrono::system_clock::now().time_since_epoch()).count()}
                                });
                            } catch (...) {}
                            {
                                std::lock_guard lock(sessions_mutex_);
                                auto it = sessions_.find(session_copy2.id);
                                if (it != sessions_.end()) it->second.next_sequence = session_copy2.next_sequence;
                            }
                        }).detach();

                        handled = true;
                        break;
                    }
                }
                if (handled) break;
            }

            if (handled) return;

            // CRITICAL: Process on a separate thread to avoid blocking the
            // WebSocket I/O thread. If we block here, pings/pongs can't be
            // processed and the client will timeout and disconnect.
            auto session_copy = session;
            std::thread([this, session_copy, &ws, user_text]() mutable {
                int listener_id = engine_->addToolEventListener(
                    [this, &session_copy, &ws](const core::ToolEvent& event) {
                        try {
                            sendJson(ws, session_copy, "tool_status", {
                                {"tool_name", event.tool_name},
                                {"target", event.target},
                                {"verdict", event.verdict},
                                {"result", event.result},
                                {"success", event.success}
                            });
                        } catch (...) {}
                    });

                std::string response_text;
                try {
                    response_text = engine_->processMessage(user_text);
                } catch (const std::exception& e) {
                    response_text = std::string("Error: ") + e.what();
                }

                engine_->removeToolEventListener(listener_id);

                auto now_ms = std::chrono::duration_cast<std::chrono::milliseconds>(
                    std::chrono::system_clock::now().time_since_epoch()).count();

                try {
                    sendJson(ws, session_copy, "text_response", {
                        {"text", response_text},
                        {"sender", "wizard"},
                        {"timestamp", now_ms}
                    });
                } catch (...) {
                    spdlog::error("Failed to send response to client");
                }

                // Update sequence back
                {
                    std::lock_guard lock(sessions_mutex_);
                    auto it = sessions_.find(session_copy.id);
                    if (it != sessions_.end()) {
                        it->second.next_sequence = session_copy.next_sequence;
                    }
                }
            }).detach();
        } else if (type == "tool_call") {
            // Direct tool execution — no Claude round-trip.
            // Used for quick actions like indexing, git status, etc.
            std::string tool_name = j.value("tool", "");
            auto input = j.value("input", nlohmann::json::object());

            if (tool_name.empty()) {
                sendJson(ws, session, "error", {{"code", 400}, {"message", "tool is required"}});
                return;
            }

            spdlog::info("Direct tool call from {}: {}", session.id, tool_name);

            auto session_copy = session;
            std::thread([this, session_copy, &ws, tool_name, input]() mutable {
                auto result = engine_->toolRegistry().execute(tool_name, input);

                std::string text;
                if (result) {
                    text = result->content;
                    if (!result->structured_data.is_null()) {
                        text += "\n" + result->structured_data.dump(2).substr(0, 2000);
                    }
                } else {
                    text = "Tool error: " + result.error();
                }

                try {
                    sendJson(ws, session_copy, "text_response", {
                        {"text", text},
                        {"sender", "wizard"},
                        {"tool", tool_name},
                        {"timestamp", std::chrono::duration_cast<std::chrono::milliseconds>(
                            std::chrono::system_clock::now().time_since_epoch()).count()}
                    });
                } catch (...) {}

                {
                    std::lock_guard lock(sessions_mutex_);
                    auto it = sessions_.find(session_copy.id);
                    if (it != sessions_.end()) {
                        it->second.next_sequence = session_copy.next_sequence;
                    }
                }
            }).detach();
        } else if (type == "ping") {
            sendJson(ws, session, "pong", {{"timestamp",
                std::chrono::duration_cast<std::chrono::milliseconds>(
                    std::chrono::system_clock::now().time_since_epoch()).count()}});
        } else {
            sendJson(ws, session, "error", {
                {"code", 400},
                {"message", std::format("Unknown type: {}", type)}
            });
        }
    } catch (const nlohmann::json::exception& e) {
        spdlog::error("JSON error from {}: {}", session.id, e.what());
        sendJson(ws, session, "error", {{"code", 400}, {"message", "Invalid JSON"}});
    }
}

void WsServer::handleBinaryMessage(ClientSession& session, ix::WebSocket& ws,
                                    const std::vector<uint8_t>& data) {
    auto envelope = MhpEnvelope::deserialize(data);
    if (!envelope) {
        spdlog::error("Bad MHP frame from {}: {}", session.id, envelope.error());
        return;
    }

    // Auth via MHP handshake
    if (!session.authenticated) {
        if (envelope->type == MhpMessageType::AuthHandshake) {
            std::string psk(envelope->payload.begin(), envelope->payload.end());
            if (auth_.validateChallenge(psk)) {
                session.authenticated = true;
                spdlog::info("Client {} authenticated via MHP handshake", session.id);
                sendMhp(ws, session, MhpMessageType::AuthResponse, {0x01});
            } else {
                sendMhp(ws, session, MhpMessageType::Error, {0x00});
            }
            return;
        }
        std::string err = "Auth required";
        sendMhp(ws, session, MhpMessageType::Error,
                std::vector<uint8_t>(err.begin(), err.end()));
        return;
    }

    switch (envelope->type) {
    case MhpMessageType::TextMessage: {
        std::string user_text;
        try {
            auto j = nlohmann::json::from_msgpack(envelope->payload);
            user_text = j.value("text", "");
        } catch (...) {
            user_text.assign(envelope->payload.begin(), envelope->payload.end());
        }

        if (user_text.empty()) break;

        spdlog::info("MHP text from {}: {}", session.id, user_text.substr(0, 80));

        // Register per-request tool status listener via MHP
        int listener_id = engine_->addToolEventListener(
            [this, &session, &ws](const core::ToolEvent& event) {
                nlohmann::json j = {
                    {"tool_name", event.tool_name},
                    {"status", event.success ? "completed" : "failed"},
                    {"details", event.result.substr(0, 200)}
                };
                sendMhp(ws, session, MhpMessageType::ToolStatus,
                        nlohmann::json::to_msgpack(j));
            });

        std::string response_text = engine_->processMessage(user_text);

        // Remove this request's listener
        engine_->removeToolEventListener(listener_id);

        nlohmann::json resp = {
            {"text", response_text},
            {"sender", "wizard"},
            {"timestamp", std::chrono::duration_cast<std::chrono::milliseconds>(
                std::chrono::system_clock::now().time_since_epoch()).count()}
        };
        sendMhp(ws, session, MhpMessageType::TextResponse,
                nlohmann::json::to_msgpack(resp));
        break;
    }

    case MhpMessageType::Ping:
        sendMhp(ws, session, MhpMessageType::Pong, {});
        break;

    default:
        spdlog::warn("Unhandled MHP type 0x{:02x} from {}",
                     static_cast<uint8_t>(envelope->type), session.id);
        break;
    }
}

void WsServer::sendJson(ix::WebSocket& ws, ClientSession& session,
                          const std::string& type, const nlohmann::json& payload) {
    nlohmann::json msg = payload;
    msg["type"] = type;
    msg["sequence"] = session.next_sequence++;
    ws.send(msg.dump());
}

void WsServer::sendMhp(ix::WebSocket& ws, ClientSession& session,
                         MhpMessageType type, const std::vector<uint8_t>& payload) {
    MhpEnvelope env;
    env.version = 1;
    env.type = type;
    env.sequence = session.next_sequence++;
    env.payload = payload;

    auto data = env.serialize();
    ws.sendBinary(ix::IXWebSocketSendData(
        reinterpret_cast<const char*>(data.data()), data.size()));
}

bool generateSelfSignedCert(const std::string& cert_path, const std::string& key_path) {
    spdlog::info("Generating self-signed TLS certificate...");

    // Generate RSA key pair
    EVP_PKEY* pkey = EVP_PKEY_new();
    if (!pkey) {
        spdlog::error("Failed to create EVP_PKEY");
        return false;
    }

    EVP_PKEY_CTX* ctx = EVP_PKEY_CTX_new_id(EVP_PKEY_RSA, nullptr);
    if (!ctx || EVP_PKEY_keygen_init(ctx) <= 0 ||
        EVP_PKEY_CTX_set_rsa_keygen_bits(ctx, 2048) <= 0 ||
        EVP_PKEY_keygen(ctx, &pkey) <= 0) {
        spdlog::error("Failed to generate RSA key");
        EVP_PKEY_CTX_free(ctx);
        EVP_PKEY_free(pkey);
        return false;
    }
    EVP_PKEY_CTX_free(ctx);

    // Create X509 certificate
    X509* x509 = X509_new();
    if (!x509) {
        EVP_PKEY_free(pkey);
        return false;
    }

    // Serial number
    ASN1_INTEGER_set(X509_get_serialNumber(x509), 1);

    // Valid for 10 years
    X509_gmtime_adj(X509_get_notBefore(x509), 0);
    X509_gmtime_adj(X509_get_notAfter(x509), 10L * 365 * 24 * 3600);

    // Set subject and issuer
    X509_set_pubkey(x509, pkey);
    X509_NAME* name = X509_get_subject_name(x509);
    X509_NAME_add_entry_by_txt(name, "CN", MBSTRING_ASC,
        reinterpret_cast<const unsigned char*>("Wizard Erasmus"), -1, -1, 0);
    X509_NAME_add_entry_by_txt(name, "O", MBSTRING_ASC,
        reinterpret_cast<const unsigned char*>("MagicHat"), -1, -1, 0);
    X509_set_issuer_name(x509, name);

    // Add Subject Alternative Names for common local addresses
    X509V3_CTX v3ctx;
    X509V3_set_ctx_nodb(&v3ctx);
    X509V3_set_ctx(&v3ctx, x509, x509, nullptr, nullptr, 0);
    X509_EXTENSION* san_ext = X509V3_EXT_conf_nid(nullptr, &v3ctx, NID_subject_alt_name,
        const_cast<char*>("DNS:localhost,IP:127.0.0.1,IP:0.0.0.0"));
    if (san_ext) {
        X509_add_ext(x509, san_ext, -1);
        X509_EXTENSION_free(san_ext);
    }

    // Self-sign with SHA-256
    if (!X509_sign(x509, pkey, EVP_sha256())) {
        spdlog::error("Failed to sign certificate");
        X509_free(x509);
        EVP_PKEY_free(pkey);
        return false;
    }

    // Ensure parent directories exist
    auto cert_dir = std::filesystem::path(cert_path).parent_path();
    if (!cert_dir.empty()) {
        std::filesystem::create_directories(cert_dir);
    }

    // Write certificate using BIO (avoids OPENSSL_Applink issue on Windows)
    BIO* cert_bio = BIO_new_file(cert_path.c_str(), "wb");
    if (!cert_bio || !PEM_write_bio_X509(cert_bio, x509)) {
        spdlog::error("Failed to write certificate to {}", cert_path);
        if (cert_bio) BIO_free(cert_bio);
        X509_free(x509);
        EVP_PKEY_free(pkey);
        return false;
    }
    BIO_free(cert_bio);

    // Write private key using BIO
    BIO* key_bio = BIO_new_file(key_path.c_str(), "wb");
    if (!key_bio || !PEM_write_bio_PrivateKey(key_bio, pkey, nullptr, nullptr, 0, nullptr, nullptr)) {
        spdlog::error("Failed to write key to {}", key_path);
        if (key_bio) BIO_free(key_bio);
        X509_free(x509);
        EVP_PKEY_free(pkey);
        return false;
    }
    BIO_free(key_bio);

    // Compute SHA-256 fingerprint for cert pinning
    unsigned char md[EVP_MAX_MD_SIZE];
    unsigned int md_len = 0;
    X509_digest(x509, EVP_sha256(), md, &md_len);

    std::string fingerprint;
    for (unsigned int i = 0; i < md_len; i++) {
        if (i > 0) fingerprint += ":";
        fingerprint += std::format("{:02X}", md[i]);
    }

    X509_free(x509);
    EVP_PKEY_free(pkey);

    spdlog::info("Certificate generated: {}", cert_path);
    spdlog::info("Private key generated: {}", key_path);
    spdlog::info("Certificate SHA-256 fingerprint: {}", fingerprint);

    return true;
}

} // namespace wizard::server
