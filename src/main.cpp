#include "core/engine.h"
#include "core/config.h"
#include "cli/repl.h"
#include "server/ws_server.h"
#include "server/upnp.h"
#include "server/qrcodegen.hpp"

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

// Detect public IP via a simple HTTP GET (no external tools needed)
static std::string detectPublicIp() {
    try {
        httplib::Client cli("http://checkip.amazonaws.com");
        cli.set_connection_timeout(3);
        cli.set_read_timeout(3);
        auto res = cli.Get("/");
        if (res && res->status == 200) {
            auto ip = res->body;
            // Trim whitespace
            while (!ip.empty() && (ip.back() == '\n' || ip.back() == '\r' || ip.back() == ' '))
                ip.pop_back();
            return ip;
        }
    } catch (...) {}
    return "";
}

// Get local LAN IP (best-effort, works on Windows & Linux)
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

// Generate a random 32-byte PSK as hex string
// Print a QR code to the terminal using Unicode half-block characters.
// Each character encodes 2 vertical modules: top=upper half, bottom=lower half.
static void printQrToTerminal(const std::string& data) {
    using namespace qrcodegen;
    auto qr = QrCode::encodeText(data.c_str(), QrCode::Ecc::LOW);
    int sz = qr.getSize();

    // Use ANSI: black module = white text block (inverted for dark terminals)
    // Unicode: U+2580 = upper half block, U+2584 = lower half block, U+2588 = full block
    for (int y = -1; y < sz + 1; y += 2) {
        std::cout << "  "; // indent
        for (int x = -1; x < sz + 1; x++) {
            bool top = (y >= 0 && y < sz) ? qr.getModule(x, y) : false;
            bool bot = (y + 1 >= 0 && y + 1 < sz) ? qr.getModule(x, y + 1) : false;
            if (top && bot) {
                std::cout << "\xe2\x96\x88"; // full block
            } else if (top) {
                std::cout << "\xe2\x96\x80"; // upper half
            } else if (bot) {
                std::cout << "\xe2\x96\x84"; // lower half
            } else {
                std::cout << " ";
            }
        }
        std::cout << "\n";
    }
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

// Inject psk_hex into the YAML config file (preserves rest of file)
static bool savePskToConfig(const std::string& config_path, const std::string& psk) {
    std::ifstream in(config_path);
    if (!in.is_open()) return false;

    std::string content((std::istreambuf_iterator<char>(in)),
                         std::istreambuf_iterator<char>());
    in.close();

    // Look for existing psk_hex line (commented or not) and replace it
    // Detect indent from the "bind:" line (usually 2 spaces under server:)
    std::string indent = "  ";
    auto bind_pos = content.find("bind:");
    if (bind_pos != std::string::npos) {
        auto line_start = content.rfind('\n', bind_pos);
        if (line_start != std::string::npos) {
            indent = content.substr(line_start + 1, bind_pos - line_start - 1);
        }
    }
    std::string new_line = indent + "psk_hex: \"" + psk + "\"";
    bool replaced = false;

    // Try to replace commented-out psk_hex line
    auto pos = content.find("# psk_hex:");
    if (pos != std::string::npos) {
        auto line_start = content.rfind('\n', pos);
        line_start = (line_start == std::string::npos) ? 0 : line_start + 1;
        auto eol = content.find('\n', pos);
        content.replace(line_start, (eol != std::string::npos ? eol : content.size()) - line_start, new_line);
        replaced = true;
    }

    if (!replaced) {
        // Try to replace existing psk_hex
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
        // Append after "bind:" line in server section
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

// Build a magichat:// connection URI for easy phone setup
static std::string buildConnectionUri(const std::string& host, int port,
                                       const std::string& psk, bool tls) {
    // Format: magichat://HOST:PORT?psk=HEX&tls=1
    std::string uri = "magichat://" + host + ":" + std::to_string(port);
    std::string params;
    if (!psk.empty()) params += "psk=" + psk;
    if (tls) params += (params.empty() ? "" : "&") + std::string("tls=1");
    if (!params.empty()) uri += "?" + params;
    return uri;
}

int main(int argc, char* argv[]) {
    // Set up logging
    auto console = spdlog::stdout_color_mt("wizard");
    spdlog::set_default_logger(console);
    spdlog::set_level(spdlog::level::info);

    // Parse command line
    std::string config_path = "config/default.yaml";
    bool verbose = false;
    bool no_server = false;
    bool launch_gui = false;
    bool generate_cert = false;
    bool enable_tls = false;
    bool internet_mode = false;
    bool server_only = false;
    std::string tool_name;
    std::string tool_input_json = "{}";

    for (int i = 1; i < argc; i++) {
        std::string arg = argv[i];
        if (arg == "--tool" || arg == "-t") {
            if (i + 1 < argc) tool_name = argv[++i];
        } else if (arg == "--input") {
            if (i + 1 < argc) tool_input_json = argv[++i];
        } else if (arg == "--path") {
            // Shorthand: --path X is equivalent to --input {"path":"X"}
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
            enable_tls = true;  // Internet mode implies TLS
        } else if (arg == "--generate-cert") {
            generate_cert = true;
        } else if (arg == "--help" || arg == "-h") {
            std::cout << "Wizard Erasmus - Secure AI Coding Assistant\n\n"
                      << "Usage: wizard_erasmus [options]\n\n"
                      << "Options:\n"
                      << "  -c, --config <path>  Config file (default: config/default.yaml)\n"
                      << "  -v, --verbose        Verbose logging\n"
                      << "  -g, --gui            Launch the GUI instead of CLI REPL\n"
                      << "  --no-server          Disable WebSocket server\n"
                      << "  --server-only        Run server without REPL (for VS Code extension)\n"
                      << "  --tls                Enable TLS (auto-generates cert if needed)\n"
                      << "  --internet           Enable TLS + auto-generate PSK + show connection string\n"
                      << "  --generate-cert      Generate self-signed TLS certificate and exit\n"
                      << "  -h, --help           Show this help\n";
            return 0;
        }
    }

    if (verbose) {
        spdlog::set_level(spdlog::level::debug);
    }

    // Suppress logging in --tool mode (output should be clean for piping)
    if (!tool_name.empty() && !verbose) {
        spdlog::set_level(spdlog::level::off);
    }

    try {
        // Load config
        auto config = wizard::core::loadConfig(config_path);

        // Default TLS cert/key paths (relative to config dir)
        auto config_dir = std::filesystem::path(config_path).parent_path();
        std::string default_cert = (config_dir / "tls" / "cert.pem").string();
        std::string default_key = (config_dir / "tls" / "key.pem").string();

        // --generate-cert: create cert and exit
        if (generate_cert) {
            std::string cert = config.server.tls_cert.empty() ? default_cert : config.server.tls_cert;
            std::string key = config.server.tls_key.empty() ? default_key : config.server.tls_key;
            if (wizard::server::generateSelfSignedCert(cert, key)) {
                std::cout << "Certificate: " << cert << "\n"
                          << "Private key: " << key << "\n"
                          << "Add to config or use: wizard_erasmus --tls\n";
                return 0;
            }
            return 1;
        }

        // --tls flag overrides config
        if (enable_tls) {
            config.server.tls = true;
        }

        // Auto-generate cert if TLS enabled but no cert exists
        if (config.server.tls) {
            if (config.server.tls_cert.empty()) config.server.tls_cert = default_cert;
            if (config.server.tls_key.empty()) config.server.tls_key = default_key;

            bool cert_exists = std::filesystem::exists(config.server.tls_cert);
            bool key_exists = std::filesystem::exists(config.server.tls_key);

            if (!cert_exists || !key_exists) {
                if (config.server.tls_auto_cert) {
                    spdlog::info("TLS cert not found, auto-generating...");
                    if (!wizard::server::generateSelfSignedCert(
                            config.server.tls_cert, config.server.tls_key)) {
                        spdlog::error("Failed to generate TLS certificate. Falling back to ws://");
                        config.server.tls = false;
                    }
                } else {
                    spdlog::error("TLS enabled but cert/key not found: {}, {}",
                                  config.server.tls_cert, config.server.tls_key);
                    config.server.tls = false;
                }
            }
        }

        // --internet: auto-generate PSK if none configured
        if (internet_mode && config.server.psk_hex.empty()) {
            config.server.psk_hex = generatePsk();
            spdlog::info("Auto-generated PSK for internet mode");

            // Save to config file so it persists across restarts
            if (savePskToConfig(config_path, config.server.psk_hex)) {
                spdlog::info("PSK saved to {}", config_path);
            } else {
                spdlog::warn("Could not save PSK to config — it will be lost on restart");
            }
        }

        // Create engine (shared between REPL and server)
        auto engine = std::make_shared<wizard::core::Engine>(config);

        // --tool mode: execute a single tool and exit (for CLI integration)
        if (!tool_name.empty()) {
            auto input = nlohmann::json::parse(tool_input_json);
            auto result = engine->toolRegistry().execute(tool_name, input);
            if (result) {
                std::cout << result->content << std::endl;
                if (!result->structured_data.is_null()) {
                    std::cout << result->structured_data.dump(2) << std::endl;
                }
                return 0;
            } else {
                std::cerr << "Error: " << result.error() << std::endl;
                return 1;
            }
        }

        // Start MHP WebSocket server for MagicHat connections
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
            ws_server = std::make_unique<wizard::server::WsServer>(srv_config, engine);
            ws_server->start();

            if (!ws_server->pairingCode().empty()) {
                spdlog::info("MagicHat pairing code: {}", ws_server->pairingCode());
            }

            // UPnP port forwarding (--internet mode)
            if (internet_mode) {
                upnp_mapping = wizard::server::upnpAddPortMapping(
                    config.server.port, "Wizard Erasmus MHP");
            }

            // Display connection info
            std::string scheme = config.server.tls ? "wss" : "ws";
            auto local_ip = detectLocalIp();
            auto public_ip = detectPublicIp();

            // Prefer UPnP-reported IPs if available
            if (upnp_mapping.active) {
                if (!upnp_mapping.internal_ip.empty()) local_ip = upnp_mapping.internal_ip;
                if (!upnp_mapping.external_ip.empty()) public_ip = upnp_mapping.external_ip;
            }

            std::cout << "\n"
                      << "=== MagicHat Connection Info ===\n"
                      << "Port:       " << config.server.port << "\n"
                      << "Auth:       " << (config.server.psk_hex.empty() ? "OFF (dev mode)" : "PSK enabled") << "\n"
                      << "TLS:        " << (config.server.tls ? "ON" : "OFF") << "\n"
                      << "UPnP:       " << (upnp_mapping.active ? "port forwarded" : "off") << "\n";
            if (!local_ip.empty())
                std::cout << "LAN:        " << scheme << "://" << local_ip << ":" << config.server.port << "/mhp\n";
            if (!public_ip.empty())
                std::cout << "Internet:   " << scheme << "://" << public_ip << ":" << config.server.port << "/mhp\n";
            std::cout << "================================\n";

            // Show easy connection URIs for MagicHat app
            if (!local_ip.empty()) {
                auto lan_uri = buildConnectionUri(local_ip, config.server.port,
                                                   config.server.psk_hex, config.server.tls);
                std::cout << "\nLAN quick connect (paste in MagicHat app):\n  " << lan_uri << "\n";
            }
            if (!public_ip.empty()) {
                auto inet_uri = buildConnectionUri(public_ip, config.server.port,
                                                    config.server.psk_hex, config.server.tls);
                std::cout << "\nInternet quick connect (paste in MagicHat app):\n  " << inet_uri << "\n";
                if (!config.server.tls)
                    std::cout << "  (Warning: no TLS — use --internet for encrypted connections)\n";
            }

            // Print QR code for the best available connection URI
            std::string qr_uri;
            if (!public_ip.empty()) {
                qr_uri = buildConnectionUri(public_ip, config.server.port,
                                             config.server.psk_hex, config.server.tls);
            } else if (!local_ip.empty()) {
                qr_uri = buildConnectionUri(local_ip, config.server.port,
                                             config.server.psk_hex, config.server.tls);
            }
            if (!qr_uri.empty()) {
                std::cout << "\nScan with MagicHat app:\n";
                printQrToTerminal(qr_uri);
            }
            std::cout << "\n";
        }

        // Launch GUI or REPL
        if (launch_gui) {
            // Launch the GUI executable (wizard_erasmus_gui) as a detached process
            auto exe_dir = std::filesystem::path(argv[0]).parent_path();
            auto gui_exe = exe_dir / "wizard_erasmus_gui.exe";
            if (!std::filesystem::exists(gui_exe)) {
                gui_exe = "wizard_erasmus_gui.exe";  // Try PATH
            }
            spdlog::info("Launching GUI: {}", gui_exe.string());
            std::string cmd = "start \"\" \"" + gui_exe.string() + "\"";
            std::system(cmd.c_str());
            return 0;
        }

        // Server-only mode: just wait (no REPL, for VS Code extension)
        if (server_only) {
            spdlog::info("Running in server-only mode (no REPL). Press Ctrl+C to stop.");
            // Block until process is killed
            std::mutex m;
            std::unique_lock lock(m);
            std::condition_variable cv;
            cv.wait(lock, []{ return false; });  // Wait forever
        }

        // Run REPL (blocks until user exits)
        wizard::cli::runRepl(*engine);

        // Clean shutdown
        if (ws_server) {
            ws_server->stop();
        }

        // Remove UPnP port mapping
        if (upnp_mapping.active) {
            wizard::server::upnpRemovePortMapping(upnp_mapping.external_port);
        }

    } catch (const std::exception& e) {
        spdlog::error("Fatal error: {}", e.what());
        return 1;
    }

    return 0;
}
