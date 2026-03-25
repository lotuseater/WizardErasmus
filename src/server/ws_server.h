#pragma once

#include "core/engine.h"

#include <string>
#include <functional>
#include <memory>
#include <thread>
#include <atomic>

namespace wizard::server {

struct ServerConfig {
    int port = 19750;
    std::string bind_address = "0.0.0.0";
    std::string psk_hex;  // Pre-shared key for MagicHat authentication
};

// Placeholder for future WebSocket server.
// Phase 3 will implement full WebSocket + MHP support.
// For now, provides a simple HTTP endpoint for health checks
// and a foundation for MagicHat connections.
class WsServer {
public:
    WsServer(ServerConfig config, std::shared_ptr<core::Engine> engine);
    ~WsServer();

    void start();
    void stop();
    bool isRunning() const;

private:
    ServerConfig config_;
    std::shared_ptr<core::Engine> engine_;
    std::atomic<bool> running_{false};
};

} // namespace wizard::server
