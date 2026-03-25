#pragma once

#include <string>
#include <vector>
#include <filesystem>

namespace wizard::core {

struct AnthropicConfig {
    std::string api_key_env = "ANTHROPIC_API_KEY";
    std::string model = "claude-sonnet-4-6-20250514";
    int max_tokens = 8192;
};

struct ServerConfig {
    int port = 19750;
    std::string bind = "0.0.0.0";
};

struct AuditConfig {
    std::string path = "audit.log";
    int max_size_mb = 100;
};

struct DabConfig {
    std::string python = "python";
    std::string script = "src/automation/python/dab.py";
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
};

// Load config from YAML file
AppConfig loadConfig(const std::filesystem::path& config_path);

// Get the API key from environment (throws if not set)
std::string resolveApiKey(const AnthropicConfig& config);

// Check if API key is available without throwing
bool hasApiKey(const AnthropicConfig& config);

} // namespace wizard::core
