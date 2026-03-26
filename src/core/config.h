#pragma once

#include <string>
#include <vector>
#include <filesystem>

namespace wizard::core {

struct AnthropicConfig {
    std::string api_key_env = "ANTHROPIC_API_KEY";
    std::string model = "claude-opus-4-6-20250514";  // Use best available model
    int max_tokens = 16384;
    std::string effort = "max";  // "min", "normal", "max" — controls analysis thoroughness
};

struct ServerConfig {
    int port = 19750;
    std::string bind = "0.0.0.0";
    std::string psk_hex;  // Pre-shared key for MagicHat authentication (hex string)

    // TLS settings
    bool tls = false;            // Enable TLS (wss://)
    std::string tls_cert;        // Path to PEM certificate file
    std::string tls_key;         // Path to PEM private key file
    bool tls_auto_cert = true;   // Auto-generate self-signed cert if cert/key missing
};

struct AuditConfig {
    std::string path = "audit.log";
    int max_size_mb = 100;
};

struct DabConfig {
    std::string python = "python";
    std::string script = "src/automation/python/dab.py";
};

struct InstanceConfig {
    int poll_interval_seconds = 10;
    int max_instances = 5;
    std::string claude_code_cmd = "claude";
    std::string wizard_project_path;
    std::string shared_db_path = "wizard_state.db";
    bool auto_start_wizard = true;
    bool start_wizard_in_vscode = true;
};

struct AppConfig {
    AnthropicConfig anthropic;
    std::vector<std::filesystem::path> workspaces;
    std::vector<std::string> allowed_apps;
    std::vector<std::string> allowed_domains;
    std::vector<std::string> allowed_commands;
    ServerConfig server;
    AuditConfig audit;
    DabConfig dab;
    InstanceConfig instances;
};

// Load config from YAML file
AppConfig loadConfig(const std::filesystem::path& config_path);

// Validate config and log warnings for missing/invalid settings
void validateConfig(const AppConfig& config);

// Get the API key from environment (throws if not set)
std::string resolveApiKey(const AnthropicConfig& config);

// Check if API key is available without throwing
bool hasApiKey(const AnthropicConfig& config);

} // namespace wizard::core
