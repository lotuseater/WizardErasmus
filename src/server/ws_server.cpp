#include "server/ws_server.h"

#include <spdlog/spdlog.h>

namespace wizard::server {

WsServer::WsServer(ServerConfig config, std::shared_ptr<core::Engine> engine)
    : config_(std::move(config))
    , engine_(std::move(engine)) {}

WsServer::~WsServer() {
    stop();
}

void WsServer::start() {
    if (running_) return;
    running_ = true;
    spdlog::info("Server listening on {}:{} (WebSocket server placeholder)",
                 config_.bind_address, config_.port);
    // Phase 3: Implement WebSocket server with MHP protocol
    // For now, this is a placeholder that marks the server as "running"
}

void WsServer::stop() {
    if (!running_) return;
    running_ = false;
    spdlog::info("Server stopped");
}

bool WsServer::isRunning() const {
    return running_;
}

} // namespace wizard::server
