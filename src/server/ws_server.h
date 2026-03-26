#pragma once

#include "core/engine.h"
#include "server/auth.h"
#include "server/protocol.h"

#include <ixwebsocket/IXWebSocketServer.h>

#include <string>
#include <memory>
#include <atomic>
#include <mutex>
#include <unordered_map>

namespace wizard::server {

struct ServerConfig {
    int port = 19750;
    std::string bind_address = "0.0.0.0";
    std::string psk_hex;  // Pre-shared key for MagicHat authentication

    // TLS
    bool tls = false;
    std::string tls_cert;   // PEM cert path
    std::string tls_key;    // PEM key path
};

// Generate a self-signed TLS certificate + private key using OpenSSL.
// Returns true on success. Creates cert_path and key_path files.
bool generateSelfSignedCert(const std::string& cert_path, const std::string& key_path);

// Per-connection session state
struct ClientSession {
    std::string id;
    bool authenticated = false;
    uint32_t next_sequence = 1;
};

// WebSocket server implementing MHP (MagicHat Protocol).
// Accepts MagicHat client connections, authenticates via PSK,
// routes messages to the Wizard Erasmus engine, and sends responses back.
class WsServer {
public:
    WsServer(ServerConfig config, std::shared_ptr<core::Engine> engine);
    ~WsServer();

    void start();
    void stop();
    bool isRunning() const;

    std::string pairingCode() const;
    size_t clientCount() const;

private:
    void handleConnection(std::shared_ptr<ix::ConnectionState> state,
                          ix::WebSocket& ws,
                          const ix::WebSocketMessagePtr& msg);

    void handleTextMessage(ClientSession& session, ix::WebSocket& ws,
                           const std::string& text);

    void handleBinaryMessage(ClientSession& session, ix::WebSocket& ws,
                             const std::vector<uint8_t>& data);

    bool authenticateFromHeaders(ClientSession& session,
                                 const ix::WebSocketOpenInfo& openInfo);

    void sendJson(ix::WebSocket& ws, ClientSession& session,
                  const std::string& type, const nlohmann::json& payload);

    void sendMhp(ix::WebSocket& ws, ClientSession& session,
                 MhpMessageType type, const std::vector<uint8_t>& payload);

    ServerConfig config_;
    std::shared_ptr<core::Engine> engine_;
    Auth auth_;

    std::unique_ptr<ix::WebSocketServer> server_;
    std::atomic<bool> running_{false};

    mutable std::mutex sessions_mutex_;
    std::unordered_map<std::string, ClientSession> sessions_;
};

} // namespace wizard::server
