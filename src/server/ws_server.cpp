#include "server/ws_server.h"
#include "server/tool_dispatch_temp.h"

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

using json = nlohmann::json;

WsServer::WsServer(ServerConfig config, std::shared_ptr<core::InstanceManager> instance_mgr)
    : config_(std::move(config))
    , instance_mgr_(std::move(instance_mgr))
    , auth_(config_.psk_hex) {

    // Register as state change listener to push updates to all clients
    instance_mgr_->addStateChangeListener([this](const core::ClaudeInstance& inst) {
        broadcastInstanceUpdate(inst);
    });
}

WsServer::~WsServer() {
    stop();
}

void WsServer::start() {
    if (running_) return;

    server_ = std::make_unique<ix::WebSocketServer>(
        config_.port, config_.bind_address);

    server_->disablePerMessageDeflate();

    // Configure TLS if enabled
    if (config_.tls && !config_.tls_cert.empty() && !config_.tls_key.empty()) {
        ix::SocketTLSOptions tlsOptions;
        tlsOptions.tls = true;
        tlsOptions.certFile = config_.tls_cert;
        tlsOptions.keyFile = config_.tls_key;
        tlsOptions.caFile = "NONE";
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
    {
        std::lock_guard lock(ws_mutex_);
        ws_ptrs_.clear();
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
        {
            std::lock_guard lock(ws_mutex_);
            ws_ptrs_[conn_id] = &ws;
        }

        sendJson(ws, session, "auth_status", {
            {"authenticated", session.authenticated},
            {"session_id", conn_id},
            {"server", "Wizard Erasmus Bridge"},
            {"version", "2.0.0"}
        });

        // Send current instance list on connect
        if (session.authenticated) {
            sendInstanceList(ws, session);
        }
        break;
    }

    case ix::WebSocketMessageType::Close: {
        spdlog::info("Client disconnected: {} (code={})",
                     conn_id, msg->closeInfo.code);
        {
            std::lock_guard lock(sessions_mutex_);
            sessions_.erase(conn_id);
        }
        {
            std::lock_guard lock(ws_mutex_);
            ws_ptrs_.erase(conn_id);
        }
        break;
    }

    case ix::WebSocketMessageType::Message: {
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
    // conn_id is the connection identifier — same as session.id (set on connect)
    const auto& conn_id = session.id;
    try {
        auto j = json::parse(text);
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
                    sendInstanceList(ws, session);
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

        // ── Instance management messages ─────────────────────────────

        if (type == "create_instance") {
            std::string project_path = j.value("project_path", "");
            std::string instruction = j.value("initial_instruction", "");

            if (project_path.empty()) {
                sendJson(ws, session, "error", {{"code", 400}, {"message", "project_path required"}});
                return;
            }

            spdlog::info("Create instance request from {}: {}", session.id, project_path);

            // Run on background thread. Use conn_id to look up WS safely
            // (raw &ws reference would dangle if connection closes before thread runs)
            auto session_copy = session;
            std::thread([this, session_copy, conn_id, project_path, instruction]() mutable {
                auto id = instance_mgr_->createInstance(project_path, instruction);
                auto inst = instance_mgr_->getInstance(id);

                try {
                    if (inst) {
                        safeSend(conn_id, session_copy, "instance_created", inst->toJson());
                    } else {
                        safeSend(conn_id, session_copy, "error", {
                            {"code", 500}, {"message", "Failed to create instance"}
                        });
                    }
                } catch (...) {}

                {
                    std::lock_guard lock(sessions_mutex_);
                    auto it = sessions_.find(session_copy.id);
                    if (it != sessions_.end()) it->second.next_sequence = session_copy.next_sequence;
                }
            }).detach();

        } else if (type == "stop_instance") {
            std::string instance_id = j.value("instance_id", "");
            if (instance_id.empty()) {
                sendJson(ws, session, "error", {{"code", 400}, {"message", "instance_id required"}});
                return;
            }

            bool ok = instance_mgr_->stopInstance(instance_id);
            if (ok) {
                sendJson(ws, session, "instance_stopped", {{"instance_id", instance_id}});
            } else {
                sendJson(ws, session, "error", {{"code", 404}, {"message", "Instance not found"}});
            }

        } else if (type == "send_instruction") {
            std::string instance_id = j.value("instance_id", "");
            std::string instruction = j.value("instruction", "");

            if (instance_id.empty() || instruction.empty()) {
                sendJson(ws, session, "error", {
                    {"code", 400}, {"message", "instance_id and instruction required"}
                });
                return;
            }

            spdlog::info("Instruction for {}: {}", instance_id, instruction.substr(0, 80));

            // Run on background thread with conn_id (safe, no dangling &ws)
            auto session_copy = session;
            std::thread([this, session_copy, conn_id, instance_id, instruction]() mutable {
                bool ok = instance_mgr_->sendInstruction(instance_id, instruction);
                try {
                    if (ok) {
                        auto inst = instance_mgr_->getInstance(instance_id);
                        if (inst) {
                            safeSend(conn_id, session_copy, "instance_update", inst->toJson());
                        }
                    } else {
                        safeSend(conn_id, session_copy, "error", {
                            {"code", 500}, {"message", "Failed to send instruction"}
                        });
                    }
                } catch (...) {}

                {
                    std::lock_guard lock(sessions_mutex_);
                    auto it = sessions_.find(session_copy.id);
                    if (it != sessions_.end()) it->second.next_sequence = session_copy.next_sequence;
                }
            }).detach();

        } else if (type == "request_instance_list") {
            sendInstanceList(ws, session);

        } else if (type == "discover_instances") {
            // Re-run instance discovery and return updated list
            spdlog::info("Discover instances requested by {}", session.id);
            auto session_copy = session;
            std::thread([this, session_copy, conn_id]() mutable {
                instance_mgr_->discoverExistingInstances();
                safeSendInstanceList(conn_id, session_copy);
                {
                    std::lock_guard lock(sessions_mutex_);
                    auto it = sessions_.find(session_copy.id);
                    if (it != sessions_.end()) it->second.next_sequence = session_copy.next_sequence;
                }
            }).detach();

        } else if (type == "list_projects") {
            // List all project folders in the workspace directory
            json projects = json::array();
            try {
                std::string workspace = "C:/Users/Oleh/Documents/GitHub";
                for (const auto& entry : std::filesystem::directory_iterator(workspace)) {
                    if (entry.is_directory()) {
                        auto name = entry.path().filename().string();
                        // Skip hidden dirs and common non-project dirs
                        if (name.empty() || name[0] == '.') continue;
                        projects.push_back({
                            {"name", name},
                            {"path", entry.path().string()}
                        });
                    }
                }
                // Sort alphabetically
                std::sort(projects.begin(), projects.end(),
                    [](const json& a, const json& b) {
                        return a["name"].get<std::string>() < b["name"].get<std::string>();
                    });
            } catch (const std::exception& e) {
                spdlog::error("list_projects error: {}", e.what());
            }
            sendJson(ws, session, "project_list", {{"projects", projects}});

        } else if (type == "set_instance_config") {
            // Control instance settings: effort, model, permission_mode
            std::string instance_id = j.value("instance_id", "");
            std::string effort = j.value("effort", "");
            std::string model = j.value("model", "");
            std::string permission_mode = j.value("permission_mode", "");

            if (instance_id.empty()) {
                sendJson(ws, session, "error", {{"code", 400}, {"message", "instance_id required"}});
                return;
            }

            spdlog::info("Config change for {}: effort={} model={} perm={}",
                         instance_id, effort, model, permission_mode);

            auto session_copy = session;
            std::thread([this, session_copy, &ws, instance_id, effort, model, permission_mode]() mutable {
                bool ok = true;
                if (!effort.empty()) {
                    ok = instance_mgr_->setInstanceEffort(instance_id, effort) && ok;
                    std::this_thread::sleep_for(std::chrono::seconds(2));
                }
                if (!model.empty()) {
                    ok = instance_mgr_->setInstanceModel(instance_id, model) && ok;
                    std::this_thread::sleep_for(std::chrono::seconds(2));
                }
                if (!permission_mode.empty()) {
                    ok = instance_mgr_->setInstancePermissionMode(instance_id, permission_mode) && ok;
                }

                try {
                    sendJson(ws, session_copy, "instance_config_updated", {
                        {"instance_id", instance_id},
                        {"success", ok},
                        {"effort", effort},
                        {"model", model},
                        {"permission_mode", permission_mode}
                    });
                } catch (...) {}

                {
                    std::lock_guard lock(sessions_mutex_);
                    auto it = sessions_.find(session_copy.id);
                    if (it != sessions_.end()) it->second.next_sequence = session_copy.next_sequence;
                }
            }).detach();

        } else if (type == "configure_all_instances") {
            // Apply settings to ALL active instances
            std::string effort = j.value("effort", "");
            std::string model = j.value("model", "");
            std::string permission_mode = j.value("permission_mode", "");

            spdlog::info("Configure all instances: effort={} model={} perm={}",
                         effort, model, permission_mode);

            auto session_copy = session;
            std::thread([this, session_copy, &ws, effort, model, permission_mode]() mutable {
                auto instances = instance_mgr_->listInstances();
                for (const auto& inst : instances) {
                    if (!effort.empty()) {
                        instance_mgr_->setInstanceEffort(inst.id, effort);
                        std::this_thread::sleep_for(std::chrono::seconds(2));
                    }
                    if (!model.empty()) {
                        instance_mgr_->setInstanceModel(inst.id, model);
                        std::this_thread::sleep_for(std::chrono::seconds(2));
                    }
                    if (!permission_mode.empty()) {
                        instance_mgr_->setInstancePermissionMode(inst.id, permission_mode);
                        std::this_thread::sleep_for(std::chrono::seconds(1));
                    }
                }

                try {
                    sendJson(ws, session_copy, "all_instances_configured", {
                        {"count", (int)instances.size()},
                        {"effort", effort},
                        {"model", model},
                        {"permission_mode", permission_mode}
                    });
                } catch (...) {}

                {
                    std::lock_guard lock(sessions_mutex_);
                    auto it = sessions_.find(session_copy.id);
                    if (it != sessions_.end()) it->second.next_sequence = session_copy.next_sequence;
                }
            }).detach();

        } else if (type == "get_session_history") {
            // Read recent conversation from Claude Code session files
            // Helper: strip invalid UTF-8 bytes to prevent json::dump() crash
            auto sanitize_utf8 = [](const std::string& s) -> std::string {
                std::string out;
                out.reserve(s.size());
                size_t i = 0;
                while (i < s.size()) {
                    unsigned char c = s[i];
                    int len = 0;
                    if (c < 0x80) len = 1;
                    else if ((c & 0xE0) == 0xC0) len = 2;
                    else if ((c & 0xF0) == 0xE0) len = 3;
                    else if ((c & 0xF8) == 0xF0) len = 4;
                    else { i++; continue; }  // invalid lead byte, skip
                    if (i + len > s.size()) break;  // truncated
                    bool valid = true;
                    for (int j = 1; j < len; j++) {
                        if ((s[i+j] & 0xC0) != 0x80) { valid = false; break; }
                    }
                    if (valid) out.append(s, i, len);
                    i += valid ? len : 1;
                }
                return out;
            };

            std::string instance_id = j.value("instance_id", "");
            int max_lines = j.value("max_lines", 200);
            spdlog::info("get_session_history from client {}: instance={}, max_lines={}",
                         session.id, instance_id, max_lines);

            auto inst = instance_mgr_->getInstance(instance_id);
            if (!inst) {
                sendJson(ws, session, "error", {{"code", 404}, {"message", "Instance not found"}});
                return;
            }

            // Find session files for this project
            std::string project_name = inst->project_name;
            json history = json::array();
            std::string session_content;

            try {
                // Claude Code stores sessions in ~/.claude/projects/<project-path-hash>/sessions/
                const char* user_profile = std::getenv("USERPROFILE");
                if (!user_profile) {
                    spdlog::warn("USERPROFILE env var not set, cannot find Claude sessions");
                    sendJson(ws, session, "session_history", {{"history", json::array()}});
                    return;
                }
                auto claude_dir = std::filesystem::path(user_profile) / ".claude" / "projects";

                if (std::filesystem::exists(claude_dir)) {
                    // Find the most recent session file across project dirs
                    std::filesystem::path latest_session;
                    std::filesystem::file_time_type latest_time;

                    for (const auto& proj_dir : std::filesystem::directory_iterator(claude_dir)) {
                        if (!proj_dir.is_directory()) continue;
                        // Check if dir name contains project name
                        auto dir_name = proj_dir.path().filename().string();
                        // Project dirs are encoded, check for partial match
                        auto lower_dir = dir_name;
                        std::transform(lower_dir.begin(), lower_dir.end(), lower_dir.begin(), ::tolower);
                        auto lower_proj = project_name;
                        std::transform(lower_proj.begin(), lower_proj.end(), lower_proj.begin(), ::tolower);

                        if (lower_dir.find(lower_proj) == std::string::npos &&
                            lower_proj.find(lower_dir) == std::string::npos) {
                            // Also try with hyphens/underscores normalized
                            auto norm_dir = lower_dir;
                            auto norm_proj = lower_proj;
                            std::replace(norm_dir.begin(), norm_dir.end(), '_', '-');
                            std::replace(norm_proj.begin(), norm_proj.end(), '_', '-');
                            if (norm_dir.find(norm_proj) == std::string::npos) continue;
                        }

                        // Look for session JSONL files directly in the project dir
                        // Claude Code stores them as <project-dir>/<uuid>.jsonl
                        for (const auto& sf : std::filesystem::directory_iterator(proj_dir.path())) {
                            if (sf.is_regular_file() &&
                                sf.path().extension() == ".jsonl" &&
                                sf.last_write_time() > latest_time) {
                                latest_time = sf.last_write_time();
                                latest_session = sf.path();
                            }
                        }
                    }

                    if (!latest_session.empty()) {
                        // Read last portion of file (tail) to avoid parsing huge files
                        // Most conversation messages are near the end
                        std::ifstream f(latest_session, std::ios::ate | std::ios::binary);
                        if (f.is_open()) {
                            auto file_size = f.tellg();
                            // Read last 512KB max — enough for ~50 messages
                            const std::streamoff tail_size = (std::min)((std::streamoff)file_size,
                                                                        (std::streamoff)(512 * 1024));
                            f.seekg(-tail_size, std::ios::end);

                            // Skip partial first line
                            if (f.tellg() > 0) {
                                std::string skip;
                                std::getline(f, skip);
                            }

                            std::vector<std::pair<std::string, std::string>> all_msgs;
                            std::string line;
                            while (std::getline(f, line)) {
                                if (line.empty()) continue;
                                try {
                                    auto obj = json::parse(line);
                                    auto ltype = obj.value("type", "");
                                    if (ltype != "user" && ltype != "assistant") continue;
                                    if (!obj.contains("message")) continue;

                                    auto& msg = obj["message"];
                                    std::string role = msg.value("role", ltype);
                                    std::string text;
                                    std::string tool_summary;

                                    bool has_user_text = false;
                                    bool has_tool_result = false;
                                    int tool_count = 0;
                                    if (msg.contains("content")) {
                                        if (msg["content"].is_string()) {
                                            text = msg["content"].get<std::string>();
                                            if (role == "user") has_user_text = true;
                                        } else if (msg["content"].is_array()) {
                                            for (auto& block : msg["content"]) {
                                                auto btype = block.value("type", "");
                                                if (btype == "text") {
                                                    auto t = block.value("text", "");
                                                    if (!t.empty()) {
                                                        text += t;
                                                        if (role == "user") has_user_text = true;
                                                    }
                                                } else if (btype == "tool_use") {
                                                    tool_count++;
                                                } else if (btype == "tool_result") {
                                                    has_tool_result = true;
                                                }
                                            }
                                        }
                                    }
                                    // Tool results come as "user" role but aren't user messages
                                    // Skip them entirely — they're noisy in the UI
                                    if (role == "user" && has_tool_result && !has_user_text) {
                                        continue;
                                    }
                                    // For assistant msgs with only tool calls and no text, show brief summary
                                    if (text.empty() && tool_count > 0) {
                                        text = "Working... (" + std::to_string(tool_count) + " tool call" + (tool_count > 1 ? "s" : "") + ")";
                                    }

                                    if (!text.empty()) {
                                        text = sanitize_utf8(text);
                                        if (text.size() > 800) text = text.substr(0, 800) + "...";
                                        all_msgs.emplace_back(role, text);
                                    }
                                } catch (...) {
                                    // Skip unparseable lines
                                }
                            }
                            f.close();

                            // Take last max_lines messages
                            int start = (std::max)(0, (int)all_msgs.size() - max_lines);
                            for (size_t i = start; i < all_msgs.size(); i++) {
                                history.push_back({
                                    {"role", all_msgs[i].first},
                                    {"text", all_msgs[i].second}
                                });
                            }
                        }
                        spdlog::info("Read session history: {} msgs from {}",
                                     history.size(), latest_session.filename().string());
                    }
                }
            } catch (const std::exception& e) {
                spdlog::error("Error reading session history: {}", e.what());
            }

            try {
                json response = {
                    {"instance_id", instance_id},
                    {"project_name", project_name},
                    {"messages", history},
                    {"count", (int)history.size()}
                };
                // Verify it can be serialized before sending
                auto dumped = response.dump();
                spdlog::info("Session history response: {} bytes", dumped.size());
                sendJson(ws, session, "session_history", response);
            } catch (const std::exception& e) {
                spdlog::error("Failed to serialize session history: {}", e.what());
                sendJson(ws, session, "error", {
                    {"code", 500},
                    {"message", std::string("Session history serialization error: ") + e.what()}
                });
            }

        } else if (type == "text_message" || type == "text") {
            // Legacy text message: route to wizard instance terminal via DAB
            // Also queue in DB for the MCP server to pick up
            std::string user_text = j.value("text", "");
            std::string target = j.value("instance_id", "");

            if (user_text.empty()) {
                sendJson(ws, session, "error", {{"code", 400}, {"message", "Empty message"}});
                return;
            }

            spdlog::info("Text message from {}: {}", session.id, user_text.substr(0, 80));

            // Queue for MCP server
            instance_mgr_->queueIncomingMessage(user_text, target);

            // If targeting specific instance, type into its terminal
            if (!target.empty()) {
                instance_mgr_->sendInstruction(target, user_text);
            } else {
                // Route to wizard instance
                auto wizard = instance_mgr_->wizardInstance();
                if (wizard && wizard->vscode_hwnd != 0) {
                    instance_mgr_->typeIntoTerminal(wizard->vscode_hwnd, user_text);
                } else {
                    spdlog::warn("No wizard instance found to route message to");
                }
            }

            sendJson(ws, session, "text_response", {
                {"text", "Message received and routed."},
                {"sender", "bridge"},
                {"timestamp", std::chrono::duration_cast<std::chrono::milliseconds>(
                    std::chrono::system_clock::now().time_since_epoch()).count()}
            });

        } else if (type == "tool_call") {
            // Direct tool execution via Python MCP subprocess
            // Allows VS Code extension to call cognitive tools (save_memory, recall_memories, etc.)
            std::string tool_name = j.value("tool", "");
            json tool_input = j.value("input", json::object());

            if (tool_name.empty()) {
                sendJson(ws, session, "tool_error", {
                    {"tool", tool_name}, {"error", "tool name required"}
                });
                return;
            }

            spdlog::info("Tool call from {}: {}", session.id, tool_name);

            // Execute via Python subprocess on background thread
            auto session_copy = session;
            std::thread([this, session_copy, &ws, tool_name, tool_input]() mutable {
                try {
                    auto script = std::filesystem::current_path() / "src" / "mcp" / "call_tool.py";
                    ScopedTempJsonFile tmp_args;
                    if (!tmp_args.write(tool_input.dump())) {
                        sendJson(ws, session_copy, "tool_error", {
                            {"tool", tool_name}, {"error", "Failed to write temp tool arguments"}
                        });
                        return;
                    }

                    std::string cmd = std::format(
                        "python \"{}\" \"{}\" < \"{}\"",
                        script.string(), tool_name, tmp_args.path().string()
                    );

                    auto pipe = _popen(cmd.c_str(), "r");
                    if (!pipe) {
                        sendJson(ws, session_copy, "tool_error", {
                            {"tool", tool_name}, {"error", "Failed to spawn Python"}
                        });
                        return;
                    }

                    std::string output;
                    char buf[4096];
                    while (fgets(buf, sizeof(buf), pipe)) {
                        output += buf;
                    }
                    int exit_code = _pclose(pipe);

                    if (exit_code == 0 && !output.empty()) {
                        auto result = json::parse(output, nullptr, false);
                        if (result.is_discarded()) {
                            sendJson(ws, session_copy, "tool_result", {
                                {"tool", tool_name},
                                {"success", true},
                                {"data", {{"raw", output}}}
                            });
                        } else {
                            sendJson(ws, session_copy, "tool_result", {
                                {"tool", tool_name},
                                {"success", !result.contains("error")},
                                {"data", result}
                            });
                        }
                    } else {
                        sendJson(ws, session_copy, "tool_error", {
                            {"tool", tool_name},
                            {"error", output.empty() ? "Tool execution failed" : output}
                        });
                    }
                } catch (const std::exception& e) {
                    sendJson(ws, session_copy, "tool_error", {
                        {"tool", tool_name}, {"error", e.what()}
                    });
                }

                {
                    std::lock_guard lock(sessions_mutex_);
                    auto it = sessions_.find(session_copy.id);
                    if (it != sessions_.end()) it->second.next_sequence = session_copy.next_sequence;
                }
            }).detach();

        // ── Agent Team Management ────────────────────────────────────
        } else if (type == "create_team") {
            std::string name = j.value("name", "");
            std::string task = j.value("task", "");
            if (name.empty() || task.empty()) {
                sendJson(ws, session, "error", {{"code", 400}, {"message", "name and task required"}});
                return;
            }
            auto subtasks = j.value("subtasks", json::array());
            auto team_id = instance_mgr_->createTeam(name, task);

            // Add overseer
            instance_mgr_->addTeamMember(team_id, "wizard-main", "overseer", "Monitor and coordinate");

            // Store subtasks as context
            for (size_t i = 0; i < subtasks.size(); i++) {
                instance_mgr_->setTeamContext(team_id,
                    std::format("subtask_{}", i), subtasks[i].get<std::string>(), "high");
            }

            auto team = instance_mgr_->getTeam(team_id);
            sendJson(ws, session, "team_created", team.toJson());

        } else if (type == "list_teams") {
            auto teams = instance_mgr_->listActiveTeams();
            json arr = json::array();
            for (const auto& t : teams) arr.push_back(t.toJson());
            sendJson(ws, session, "team_list", {{"teams", arr}});

        } else if (type == "team_status") {
            std::string team_id = j.value("team_id", "");
            if (team_id.empty()) {
                sendJson(ws, session, "error", {{"code", 400}, {"message", "team_id required"}});
                return;
            }
            auto team = instance_mgr_->getTeam(team_id);
            if (team.id.empty()) {
                sendJson(ws, session, "error", {{"code", 404}, {"message", "Team not found"}});
                return;
            }
            sendJson(ws, session, "team_status", team.toJson());

        } else if (type == "add_team_member") {
            std::string team_id = j.value("team_id", "");
            std::string instance_id = j.value("instance_id", "");
            if (team_id.empty() || instance_id.empty()) {
                sendJson(ws, session, "error", {{"code", 400}, {"message", "team_id and instance_id required"}});
                return;
            }
            instance_mgr_->addTeamMember(team_id, instance_id,
                j.value("role", "worker"), j.value("subtask", ""));
            sendJson(ws, session, "team_member_added", {{"team_id", team_id}, {"instance_id", instance_id}});

        } else if (type == "update_team_member") {
            std::string team_id = j.value("team_id", "");
            std::string instance_id = j.value("instance_id", "");
            instance_mgr_->updateTeamMember(team_id, instance_id,
                j.value("status", "working"), j.value("progress", ""));
            sendJson(ws, session, "team_member_updated", {{"team_id", team_id}, {"instance_id", instance_id}});

        } else if (type == "start_team") {
            std::string team_id = j.value("team_id", "");
            instance_mgr_->updateTeamStatus(team_id, "active");
            auto team = instance_mgr_->getTeam(team_id);
            sendJson(ws, session, "team_started", team.toJson());

        } else if (type == "complete_team") {
            std::string team_id = j.value("team_id", "");
            instance_mgr_->updateTeamStatus(team_id, "completed", j.value("result_summary", ""));
            sendJson(ws, session, "team_completed", {{"team_id", team_id}});

        } else if (type == "team_context_update") {
            std::string team_id = j.value("team_id", "");
            std::string key = j.value("key", "");
            std::string value = j.value("value", "");
            instance_mgr_->setTeamContext(team_id, key, value, j.value("priority", "normal"));
            sendJson(ws, session, "team_context_updated", {{"team_id", team_id}, {"key", key}});

        } else if (type == "team_context_get") {
            std::string team_id = j.value("team_id", "");
            auto ctx = instance_mgr_->getTeamContext(team_id);
            json arr = json::array();
            for (const auto& c : ctx) {
                arr.push_back({{"key", c.key}, {"value", c.value},
                               {"priority", c.priority}, {"updated_at", c.updated_at}});
            }
            sendJson(ws, session, "team_context", {{"team_id", team_id}, {"context", arr}});

        } else if (type == "team_remind") {
            std::string team_id = j.value("team_id", "");
            std::string message = j.value("message", "");
            int count = instance_mgr_->teamRemindAll(team_id, message);
            sendJson(ws, session, "team_reminded", {{"team_id", team_id}, {"workers_notified", count}});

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
    } catch (const json::exception& e) {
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
            auto j = json::from_msgpack(envelope->payload);
            user_text = j.value("text", "");
        } catch (...) {
            user_text.assign(envelope->payload.begin(), envelope->payload.end());
        }

        if (user_text.empty()) break;

        spdlog::info("MHP text from {}: {}", session.id, user_text.substr(0, 80));

        // Queue for MCP server and route to wizard
        instance_mgr_->queueIncomingMessage(user_text);

        auto wizard = instance_mgr_->wizardInstance();
        if (wizard && wizard->vscode_hwnd != 0) {
            instance_mgr_->typeIntoTerminal(wizard->vscode_hwnd, user_text);
        }

        json resp = {
            {"text", "Message received and routed."},
            {"sender", "bridge"},
            {"timestamp", std::chrono::duration_cast<std::chrono::milliseconds>(
                std::chrono::system_clock::now().time_since_epoch()).count()}
        };
        sendMhp(ws, session, MhpMessageType::TextResponse,
                json::to_msgpack(resp));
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

// ── Instance list ────────────────────────────────────────────────────

void WsServer::sendInstanceList(ix::WebSocket& ws, ClientSession& session) {
    auto instances = instance_mgr_->listInstances();
    json arr = json::array();
    for (const auto& inst : instances) {
        arr.push_back(inst.toJson());
    }
    sendJson(ws, session, "instance_list", {{"instances", arr}});
}

// ── Broadcasting ─────────────────────────────────────────────────────

void WsServer::broadcastInstanceUpdate(const core::ClaudeInstance& instance) {
    std::lock_guard lock(ws_mutex_);
    for (auto& [conn_id, ws_ptr] : ws_ptrs_) {
        // Get session for sequence number
        ClientSession session_copy;
        {
            std::lock_guard slock(sessions_mutex_);
            auto it = sessions_.find(conn_id);
            if (it == sessions_.end() || !it->second.authenticated) continue;
            session_copy = it->second;
        }

        try {
            sendJson(*ws_ptr, session_copy, "instance_update", instance.toJson());
        } catch (...) {}

        // Update sequence
        {
            std::lock_guard slock(sessions_mutex_);
            auto it = sessions_.find(conn_id);
            if (it != sessions_.end()) it->second.next_sequence = session_copy.next_sequence;
        }
    }
}

void WsServer::broadcastOutgoingMessages() {
    auto messages = instance_mgr_->getOutgoingMessages();
    if (messages.empty()) return;

    std::lock_guard lock(ws_mutex_);
    for (auto& [conn_id, ws_ptr] : ws_ptrs_) {
        ClientSession session_copy;
        {
            std::lock_guard slock(sessions_mutex_);
            auto it = sessions_.find(conn_id);
            if (it == sessions_.end() || !it->second.authenticated) continue;
            session_copy = it->second;
        }

        for (const auto& msg : messages) {
            try {
                sendJson(*ws_ptr, session_copy, "text_response", {
                    {"text", msg.value("content", "")},
                    {"sender", "wizard"},
                    {"instance_id", msg.value("target_instance_id", "")},
                    {"timestamp", msg.value("timestamp", 0)}
                });
            } catch (...) {}
        }

        {
            std::lock_guard slock(sessions_mutex_);
            auto it = sessions_.find(conn_id);
            if (it != sessions_.end()) it->second.next_sequence = session_copy.next_sequence;
        }
    }
}

// ── Send helpers ─────────────────────────────────────────────────────

void WsServer::safeSend(const std::string& conn_id, ClientSession& session,
                         const std::string& type, const json& payload) {
    // Thread-safe send: look up WS pointer under mutex.
    // If the connection closed before the thread runs, this is a no-op instead of UB.
    std::lock_guard lock(ws_mutex_);
    auto it = ws_ptrs_.find(conn_id);
    if (it == ws_ptrs_.end() || !it->second) return;
    sendJson(*it->second, session, type, payload);
}

void WsServer::safeSendInstanceList(const std::string& conn_id, ClientSession& session) {
    ix::WebSocket* ws = nullptr;
    {
        std::lock_guard lock(ws_mutex_);
        auto it = ws_ptrs_.find(conn_id);
        if (it == ws_ptrs_.end() || !it->second) return;
        ws = it->second;
    }
    // ws_ptrs_ only modified on Open/Close events which are serialized by ixwebsocket.
    // Safe to use ws after releasing ws_mutex_ as long as we're in a background thread
    // that was spawned during the same connection's message handler.
    sendInstanceList(*ws, session);
}

void WsServer::sendJson(ix::WebSocket& ws, ClientSession& session,
                          const std::string& type, const json& payload) {
    json msg = payload;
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

// ── TLS cert generation (unchanged from original) ────────────────────

bool generateSelfSignedCert(const std::string& cert_path, const std::string& key_path) {
    spdlog::info("Generating self-signed TLS certificate...");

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

    X509* x509 = X509_new();
    if (!x509) {
        EVP_PKEY_free(pkey);
        return false;
    }

    ASN1_INTEGER_set(X509_get_serialNumber(x509), 1);
    X509_gmtime_adj(X509_get_notBefore(x509), 0);
    X509_gmtime_adj(X509_get_notAfter(x509), 10L * 365 * 24 * 3600);

    X509_set_pubkey(x509, pkey);
    X509_NAME* name = X509_get_subject_name(x509);
    X509_NAME_add_entry_by_txt(name, "CN", MBSTRING_ASC,
        reinterpret_cast<const unsigned char*>("Wizard Erasmus"), -1, -1, 0);
    X509_NAME_add_entry_by_txt(name, "O", MBSTRING_ASC,
        reinterpret_cast<const unsigned char*>("MagicHat"), -1, -1, 0);
    X509_set_issuer_name(x509, name);

    X509V3_CTX v3ctx;
    X509V3_set_ctx_nodb(&v3ctx);
    X509V3_set_ctx(&v3ctx, x509, x509, nullptr, nullptr, 0);
    X509_EXTENSION* san_ext = X509V3_EXT_conf_nid(nullptr, &v3ctx, NID_subject_alt_name,
        const_cast<char*>("DNS:localhost,IP:127.0.0.1,IP:0.0.0.0"));
    if (san_ext) {
        X509_add_ext(x509, san_ext, -1);
        X509_EXTENSION_free(san_ext);
    }

    if (!X509_sign(x509, pkey, EVP_sha256())) {
        spdlog::error("Failed to sign certificate");
        X509_free(x509);
        EVP_PKEY_free(pkey);
        return false;
    }

    auto cert_dir = std::filesystem::path(cert_path).parent_path();
    if (!cert_dir.empty()) {
        std::filesystem::create_directories(cert_dir);
    }

    BIO* cert_bio = BIO_new_file(cert_path.c_str(), "wb");
    if (!cert_bio || !PEM_write_bio_X509(cert_bio, x509)) {
        spdlog::error("Failed to write certificate to {}", cert_path);
        if (cert_bio) BIO_free(cert_bio);
        X509_free(x509);
        EVP_PKEY_free(pkey);
        return false;
    }
    BIO_free(cert_bio);

    BIO* key_bio = BIO_new_file(key_path.c_str(), "wb");
    if (!key_bio || !PEM_write_bio_PrivateKey(key_bio, pkey, nullptr, nullptr, 0, nullptr, nullptr)) {
        spdlog::error("Failed to write key to {}", key_path);
        if (key_bio) BIO_free(key_bio);
        X509_free(x509);
        EVP_PKEY_free(pkey);
        return false;
    }
    BIO_free(key_bio);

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
