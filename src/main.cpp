#include "core/engine.h"
#include "core/instance_manager.h"
#include "core/config.h"
#include "cli/repl.h"
#include "server/ws_server.h"
#include "server/upnp.h"
#include "server/qrcodegen.hpp"
#include "automation/dab_subprocess.h"
#include "tools/codex_profile.h"

#include <httplib.h>
#include <nlohmann/json.hpp>
#include <spdlog/spdlog.h>
#include <spdlog/sinks/stdout_color_sinks.h>

#include <openssl/rand.h>

#include <filesystem>
#include <fstream>
#include <iostream>
#include <string>
#include <memory>
#include <mutex>
#include <condition_variable>
#include <atomic>
#include <csignal>

#ifdef _WIN32
#include <windows.h>
#endif

// Global shutdown flag for signal handlers
static std::atomic<bool> g_shutdown_requested{false};
static std::condition_variable g_shutdown_cv;
static std::mutex g_shutdown_mutex;

static void request_shutdown() {
    g_shutdown_requested.store(true);
    g_shutdown_cv.notify_all();
}

#ifdef _WIN32
static BOOL WINAPI console_ctrl_handler(DWORD ctrl_type) {
    switch (ctrl_type) {
    case CTRL_C_EVENT:
    case CTRL_BREAK_EVENT:
    case CTRL_CLOSE_EVENT:
    case CTRL_LOGOFF_EVENT:
    case CTRL_SHUTDOWN_EVENT:
        spdlog::info("Shutdown signal received (type={})", ctrl_type);
        request_shutdown();
        return TRUE;
    }
    return FALSE;
}
#else
static void signal_handler(int sig) {
    spdlog::info("Shutdown signal received (sig={})", sig);
    request_shutdown();
}
#endif

// Detect public IP via a simple HTTP GET
static std::string detectPublicIp() {
    try {
        httplib::Client cli("http://checkip.amazonaws.com");
        cli.set_connection_timeout(3);
        cli.set_read_timeout(3);
        auto res = cli.Get("/");
        if (res && res->status == 200) {
            auto ip = res->body;
            while (!ip.empty() && (ip.back() == '\n' || ip.back() == '\r' || ip.back() == ' '))
                ip.pop_back();
            return ip;
        }
    } catch (...) {}
    return "";
}

// Get local LAN IP
static std::string detectLocalIp() {
#ifdef _WIN32
    FILE* pipe = _popen("powershell -NoProfile -Command \"(Get-NetIPAddress -AddressFamily IPv4 | Where-Object { $_.PrefixOrigin -eq 'Dhcp' -or $_.PrefixOrigin -eq 'Manual' } | Select-Object -First 1).IPAddress\" 2>NUL", "r");
#else
    FILE* pipe = popen("hostname -I 2>/dev/null | awk '{print $1}'", "r");
#endif
    if (!pipe) return "";
    char buf[64] = {};
    if (fgets(buf, sizeof(buf), pipe)) {
        std::string ip(buf);
        while (!ip.empty() && (ip.back() == '\n' || ip.back() == '\r' || ip.back() == ' '))
            ip.pop_back();
#ifdef _WIN32
        _pclose(pipe);
#else
        pclose(pipe);
#endif
        return ip;
    }
#ifdef _WIN32
    _pclose(pipe);
#else
    pclose(pipe);
#endif
    return "";
}

static std::string generatePsk() {
    unsigned char buf[32];
    RAND_bytes(buf, sizeof(buf));
    std::string hex;
    hex.reserve(64);
    for (auto b : buf)
        hex += std::format("{:02x}", b);
    return hex;
}

static bool savePskToConfig(const std::string& config_path, const std::string& psk) {
    std::ifstream in(config_path);
    if (!in.is_open()) return false;
    std::string content((std::istreambuf_iterator<char>(in)),
                         std::istreambuf_iterator<char>());
    in.close();

    std::string indent = "  ";
    auto bind_pos = content.find("bind:");
    if (bind_pos != std::string::npos) {
        auto line_start = content.rfind('\n', bind_pos);
        if (line_start != std::string::npos)
            indent = content.substr(line_start + 1, bind_pos - line_start - 1);
    }
    std::string new_line = indent + "psk_hex: \"" + psk + "\"";
    bool replaced = false;

    auto pos = content.find("# psk_hex:");
    if (pos != std::string::npos) {
        auto line_start = content.rfind('\n', pos);
        line_start = (line_start == std::string::npos) ? 0 : line_start + 1;
        auto eol = content.find('\n', pos);
        content.replace(line_start, (eol != std::string::npos ? eol : content.size()) - line_start, new_line);
        replaced = true;
    }
    if (!replaced) {
        pos = content.find("psk_hex:");
        if (pos != std::string::npos) {
            auto line_start = content.rfind('\n', pos);
            line_start = (line_start == std::string::npos) ? 0 : line_start + 1;
            auto eol = content.find('\n', pos);
            content.replace(line_start, (eol != std::string::npos ? eol : content.size()) - line_start, new_line);
            replaced = true;
        }
    }
    if (!replaced) {
        if (bind_pos != std::string::npos) {
            auto eol = content.find('\n', bind_pos);
            if (eol != std::string::npos) {
                content.insert(eol + 1, new_line + "\n");
                replaced = true;
            }
        }
    }
    if (!replaced) return false;

    std::ofstream out(config_path);
    if (!out.is_open()) return false;
    out << content;
    return true;
}

static void printQrToTerminal(const std::string& data) {
    using namespace qrcodegen;
    auto qr = QrCode::encodeText(data.c_str(), QrCode::Ecc::LOW);
    int sz = qr.getSize();
    for (int y = -1; y < sz + 1; y += 2) {
        std::cout << "  ";
        for (int x = -1; x < sz + 1; x++) {
            bool top = (y >= 0 && y < sz) ? qr.getModule(x, y) : false;
            bool bot = (y + 1 >= 0 && y + 1 < sz) ? qr.getModule(x, y + 1) : false;
            if (top && bot) std::cout << "\xe2\x96\x88";
            else if (top) std::cout << "\xe2\x96\x80";
            else if (bot) std::cout << "\xe2\x96\x84";
            else std::cout << " ";
        }
        std::cout << "\n";
    }
}

static std::string buildConnectionUri(const std::string& host, int port,
                                       const std::string& psk, bool tls) {
    std::string uri = "magichat://" + host + ":" + std::to_string(port);
    std::string params;
    if (!psk.empty()) params += "psk=" + psk;
    if (tls) params += (params.empty() ? "" : "&") + std::string("tls=1");
    if (!params.empty()) uri += "?" + params;
    return uri;
}

int main(int argc, char* argv[]) {
    auto console = spdlog::stdout_color_mt("wizard");
    spdlog::set_default_logger(console);
    spdlog::set_level(spdlog::level::info);

    std::string config_path = "config/default.yaml";
    bool verbose = false;
    bool no_server = false;
    bool launch_gui = false;
    bool generate_cert = false;
    bool enable_tls = false;
    bool internet_mode = false;
    bool server_only = false;
    bool list_tools = false;
    bool json_output = false;
    std::string tool_name;
    std::string tool_input_json = "{}";
    std::string tool_profile;

    for (int i = 1; i < argc; i++) {
        std::string arg = argv[i];
        if (arg == "--tool" || arg == "-t") {
            if (i + 1 < argc) tool_name = argv[++i];
        } else if (arg == "--list-tools") {
            list_tools = true;
        } else if (arg == "--tool-profile") {
            if (i + 1 < argc) tool_profile = argv[++i];
        } else if (arg == "--json-output") {
            json_output = true;
        } else if (arg == "--input") {
            if (i + 1 < argc) tool_input_json = argv[++i];
        } else if (arg == "--path") {
            if (i + 1 < argc) tool_input_json = "{\"path\":\"" + std::string(argv[++i]) + "\"}";
        } else if (arg == "--config" || arg == "-c") {
            if (i + 1 < argc) config_path = argv[++i];
        } else if (arg == "--verbose" || arg == "-v") {
            verbose = true;
        } else if (arg == "--no-server") {
            no_server = true;
        } else if (arg == "--server-only" || arg == "--daemon") {
            server_only = true;
        } else if (arg == "--gui" || arg == "-g") {
            launch_gui = true;
        } else if (arg == "--tls") {
            enable_tls = true;
        } else if (arg == "--internet") {
            internet_mode = true;
            enable_tls = true;
        } else if (arg == "--generate-cert") {
            generate_cert = true;
        } else if (arg == "--help" || arg == "-h") {
            std::cout << "Wizard Erasmus - Claude Code Orchestrator Bridge\n\n"
                      << "Usage: wizard_erasmus [options]\n\n"
                      << "Options:\n"
                      << "  -c, --config <path>  Config file (default: config/default.yaml)\n"
                      << "  -v, --verbose        Verbose logging\n"
                      << "  -g, --gui            Launch the GUI\n"
                      << "  --no-server          Disable WebSocket server\n"
                      << "  --server-only        Run server without REPL (for VS Code extension)\n"
                      << "  --tls                Enable TLS\n"
                      << "  --internet           Enable TLS + auto-generate PSK\n"
                      << "  --generate-cert      Generate TLS certificate and exit\n"
                      << "  --tool <name>        Execute a tool and exit\n"
                      << "  --list-tools         Print tool definitions as JSON and exit\n"
                      << "  --tool-profile NAME  Filter --list-tools to a named profile (e.g. codex)\n"
                      << "  --json-output        Print machine-readable JSON for --tool\n"
                      << "  -h, --help           Show this help\n";
            return 0;
        }
    }

    if (verbose) spdlog::set_level(spdlog::level::debug);
    if ((!tool_name.empty() || list_tools) && !verbose) spdlog::set_level(spdlog::level::off);

    try {
        auto config = wizard::core::loadConfig(config_path);

        auto config_dir = std::filesystem::path(config_path).parent_path();
        std::string default_cert = (config_dir / "tls" / "cert.pem").string();
        std::string default_key = (config_dir / "tls" / "key.pem").string();

        if (generate_cert) {
            std::string cert = config.server.tls_cert.empty() ? default_cert : config.server.tls_cert;
            std::string key = config.server.tls_key.empty() ? default_key : config.server.tls_key;
            if (wizard::server::generateSelfSignedCert(cert, key)) {
                std::cout << "Certificate: " << cert << "\nPrivate key: " << key << "\n";
                return 0;
            }
            return 1;
        }

        if (enable_tls) config.server.tls = true;

        // Auto-generate cert if TLS enabled
        if (config.server.tls) {
            if (config.server.tls_cert.empty()) config.server.tls_cert = default_cert;
            if (config.server.tls_key.empty()) config.server.tls_key = default_key;
            if (!std::filesystem::exists(config.server.tls_cert) ||
                !std::filesystem::exists(config.server.tls_key)) {
                if (config.server.tls_auto_cert) {
                    spdlog::info("Auto-generating TLS certificate...");
                    if (!wizard::server::generateSelfSignedCert(config.server.tls_cert, config.server.tls_key))
                        config.server.tls = false;
                } else {
                    config.server.tls = false;
                }
            }
        }

        if (internet_mode && config.server.psk_hex.empty()) {
            config.server.psk_hex = generatePsk();
            savePskToConfig(config_path, config.server.psk_hex);
        }

        // --tool / --list-tools modes: create Engine, execute, exit
        if (list_tools || !tool_name.empty()) {
            auto engine = std::make_shared<wizard::core::Engine>(config);

            if (list_tools) {
                auto tools_json = engine->toolRegistry().toClaudeToolsJson();

                if (!tool_profile.empty()) {
                    if (tool_profile != "codex") {
                        auto error = nlohmann::json{
                            {"success", false},
                            {"error", std::format("Unknown tool profile: {}", tool_profile)}
                        };
                        std::cout << error.dump(2) << std::endl;
                        return 1;
                    }

                    nlohmann::json filtered = nlohmann::json::array();
                    for (const auto& tool : tools_json) {
                        auto name = tool.value("name", "");
                        if (wizard::tools::isCodexApprovedTool(name)) {
                            filtered.push_back(tool);
                        }
                    }
                    tools_json = std::move(filtered);
                }

                nlohmann::json output{
                    {"success", true},
                    {"profile", tool_profile.empty() ? "all" : tool_profile},
                    {"count", tools_json.size()},
                    {"tools", tools_json}
                };
                std::cout << output.dump(2) << std::endl;
                return 0;
            }

            auto input = nlohmann::json::parse(tool_input_json);
            auto result = engine->toolRegistry().execute(tool_name, input);
            if (json_output) {
                if (result) {
                    nlohmann::json output{
                        {"success", result->success},
                        {"content", result->content},
                        {"structured_data", result->structured_data}
                    };
                    std::cout << output.dump(2) << std::endl;
                    return result->success ? 0 : 1;
                }

                nlohmann::json output{
                    {"success", false},
                    {"error", result.error()}
                };
                std::cout << output.dump(2) << std::endl;
                return 1;
            }

            if (result) {
                std::cout << result->content << std::endl;
                if (!result->structured_data.is_null())
                    std::cout << result->structured_data.dump(2) << std::endl;
                return result->success ? 0 : 1;
            }

            std::cerr << "Error: " << result.error() << std::endl;
            return 1;
        }

        // Create automation bridge (shared)
        auto bridge = std::make_shared<wizard::automation::DabSubprocess>(
            config.dab.python, config.dab.script);

        // Create audit log
        auto audit_log = std::make_shared<wizard::security::AuditLog>(config.audit.path);

        // Create InstanceManager (the new core component)
        auto cwd = std::filesystem::current_path().string();
        wizard::core::InstanceConfig inst_config{
            .poll_interval_seconds = config.instances.poll_interval_seconds,
            .max_instances = config.instances.max_instances,
            .claude_code_cmd = config.instances.claude_code_cmd,
            .wizard_project_path = config.instances.wizard_project_path.empty()
                ? cwd : config.instances.wizard_project_path,
            .shared_db_path = config.instances.shared_db_path,
            .auto_start_wizard = config.instances.auto_start_wizard,
            .start_wizard_in_vscode = config.instances.start_wizard_in_vscode,
        };

        auto dab_vscode_path = std::filesystem::path(cwd) / "src" / "automation" / "python" / "dab_vscode.py";
        auto instance_mgr = std::make_shared<wizard::core::InstanceManager>(
            inst_config, bridge, audit_log, dab_vscode_path.string());
        auto engine = std::make_shared<wizard::core::Engine>(config);

        // Start MHP WebSocket server
        std::unique_ptr<wizard::server::WsServer> ws_server;
        wizard::server::UpnpMapping upnp_mapping;
        if (!no_server) {
            wizard::server::ServerConfig srv_config{
                .port = config.server.port,
                .bind_address = config.server.bind,
                .psk_hex = config.server.psk_hex,
                .tls = config.server.tls,
                .tls_cert = config.server.tls_cert,
                .tls_key = config.server.tls_key,
            };
            ws_server = std::make_unique<wizard::server::WsServer>(srv_config, instance_mgr, engine);
            ws_server->start();

            if (!ws_server->pairingCode().empty())
                spdlog::info("MagicHat pairing code: {}", ws_server->pairingCode());

            if (internet_mode) {
                upnp_mapping = wizard::server::upnpAddPortMapping(
                    config.server.port, "Wizard Erasmus MHP");
            }

            // Display connection info
            std::string scheme = config.server.tls ? "wss" : "ws";
            auto local_ip = detectLocalIp();
            auto public_ip = detectPublicIp();
            if (upnp_mapping.active) {
                if (!upnp_mapping.internal_ip.empty()) local_ip = upnp_mapping.internal_ip;
                if (!upnp_mapping.external_ip.empty()) public_ip = upnp_mapping.external_ip;
            }

            std::cout << "\n=== Wizard Erasmus Bridge ===\n"
                      << "Port:   " << config.server.port << "\n"
                      << "Auth:   " << (config.server.psk_hex.empty() ? "OFF (dev mode)" : "PSK enabled") << "\n"
                      << "TLS:    " << (config.server.tls ? "ON" : "OFF") << "\n";
            if (!local_ip.empty())
                std::cout << "LAN:    " << scheme << "://" << local_ip << ":" << config.server.port << "/mhp\n";
            if (!public_ip.empty())
                std::cout << "Internet: " << scheme << "://" << public_ip << ":" << config.server.port << "/mhp\n";
            std::cout << "=============================\n";

            if (!local_ip.empty()) {
                auto lan_uri = buildConnectionUri(local_ip, config.server.port,
                                                   config.server.psk_hex, config.server.tls);
                std::cout << "\nLAN quick connect:\n  " << lan_uri << "\n";
            }
            if (!public_ip.empty()) {
                auto inet_uri = buildConnectionUri(public_ip, config.server.port,
                                                    config.server.psk_hex, config.server.tls);
                std::cout << "\nInternet quick connect:\n  " << inet_uri << "\n";
            }

            std::string qr_uri;
            if (!public_ip.empty())
                qr_uri = buildConnectionUri(public_ip, config.server.port, config.server.psk_hex, config.server.tls);
            else if (!local_ip.empty())
                qr_uri = buildConnectionUri(local_ip, config.server.port, config.server.psk_hex, config.server.tls);
            if (!qr_uri.empty()) {
                std::cout << "\nScan with MagicHat app:\n";
                printQrToTerminal(qr_uri);
            }
            std::cout << "\n";
        }

        // Discover existing Claude Code instances
        instance_mgr->discoverExistingInstances();

        // Start polling for instance state changes
        instance_mgr->startPolling();

        if (launch_gui) {
            auto exe_dir = std::filesystem::path(argv[0]).parent_path();
            auto gui_exe = exe_dir / "wizard_erasmus_gui.exe";
            if (!std::filesystem::exists(gui_exe)) gui_exe = "wizard_erasmus_gui.exe";
            spdlog::info("Launching GUI: {}", gui_exe.string());
            std::system(("start \"\" \"" + gui_exe.string() + "\"").c_str());
            return 0;
        }

        if (server_only) {
            spdlog::info("Running in server-only mode. Press Ctrl+C to stop.");
#ifdef _WIN32
            SetConsoleCtrlHandler(console_ctrl_handler, TRUE);
#else
            std::signal(SIGINT, signal_handler);
            std::signal(SIGTERM, signal_handler);
#endif
            // Block until shutdown is requested
            {
                std::unique_lock lock(g_shutdown_mutex);
                g_shutdown_cv.wait(lock, []{ return g_shutdown_requested.load(); });
            }
            spdlog::info("Shutting down gracefully...");
            instance_mgr->stopPolling();
            if (ws_server) ws_server->stop();
            if (upnp_mapping.active)
                wizard::server::upnpRemovePortMapping(upnp_mapping.external_port);
            return 0;
        }

        // Fallback: run REPL with Engine for interactive use
        wizard::cli::runRepl(*engine);

        // Clean shutdown
        instance_mgr->stopPolling();
        if (ws_server) ws_server->stop();
        if (upnp_mapping.active)
            wizard::server::upnpRemovePortMapping(upnp_mapping.external_port);

    } catch (const std::exception& e) {
        spdlog::error("Fatal error: {}", e.what());
        return 1;
    }

    return 0;
}
