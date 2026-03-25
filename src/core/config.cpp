#include "core/config.h"

#include <yaml-cpp/yaml.h>
#include <spdlog/spdlog.h>
#include <cstdlib>
#include <fstream>
#include <stdexcept>

namespace wizard::core {

AppConfig loadConfig(const std::filesystem::path& config_path) {
    if (!std::filesystem::exists(config_path)) {
        spdlog::warn("Config file not found: {}, using defaults", config_path.string());
        return {};
    }

    spdlog::info("Loading config from: {}", config_path.string());
    auto yaml = YAML::LoadFile(config_path.string());

    AppConfig config;

    // Anthropic
    if (auto node = yaml["anthropic"]) {
        config.anthropic.api_key_env = node["api_key_env"].as<std::string>(config.anthropic.api_key_env);
        config.anthropic.model = node["model"].as<std::string>(config.anthropic.model);
        config.anthropic.max_tokens = node["max_tokens"].as<int>(config.anthropic.max_tokens);
    }

    // Workspaces
    if (auto node = yaml["workspaces"]) {
        for (const auto& ws : node) {
            config.workspaces.emplace_back(ws.as<std::string>());
        }
    }

    // Allowed apps
    if (auto node = yaml["allowed_apps"]) {
        for (const auto& app : node) {
            config.allowed_apps.push_back(app.as<std::string>());
        }
    }

    // Allowed domains
    if (auto node = yaml["allowed_domains"]) {
        for (const auto& domain : node) {
            config.allowed_domains.push_back(domain.as<std::string>());
        }
    }

    // Allowed commands
    if (auto node = yaml["allowed_commands"]) {
        for (const auto& cmd : node) {
            config.allowed_commands.push_back(cmd.as<std::string>());
        }
    }

    // Server
    if (auto node = yaml["server"]) {
        config.server.port = node["port"].as<int>(config.server.port);
        config.server.bind = node["bind"].as<std::string>(config.server.bind);
    }

    // Audit
    if (auto node = yaml["audit"]) {
        config.audit.path = node["path"].as<std::string>(config.audit.path);
        config.audit.max_size_mb = node["max_size_mb"].as<int>(config.audit.max_size_mb);
    }

    // DAB
    if (auto node = yaml["dab"]) {
        config.dab.python = node["python"].as<std::string>(config.dab.python);
        config.dab.script = node["script"].as<std::string>(config.dab.script);
    }

    return config;
}

namespace {

// Try to read Claude Code's OAuth token from ~/.claude/.credentials.json
std::string tryClaudeCodeOAuth() {
    // Find home directory
    const char* home = std::getenv("USERPROFILE");
    if (!home) home = std::getenv("HOME");
    if (!home) return "";

    auto cred_path = std::filesystem::path(home) / ".claude" / ".credentials.json";
    if (!std::filesystem::exists(cred_path)) return "";

    try {
        std::ifstream file(cred_path);
        if (!file.is_open()) return "";

        // Parse JSON manually with yaml-cpp or read as string
        std::string content((std::istreambuf_iterator<char>(file)),
                             std::istreambuf_iterator<char>());

        // Simple JSON extraction — find accessToken value
        // Format: {"claudeAiOauth":{"accessToken":"sk-ant-oat01-..."},...}
        auto pos = content.find("\"accessToken\"");
        if (pos == std::string::npos) return "";

        pos = content.find('\"', pos + 14);  // skip to opening quote of value
        if (pos == std::string::npos) return "";
        pos++;  // skip opening quote

        auto end = content.find('\"', pos);
        if (end == std::string::npos) return "";

        auto token = content.substr(pos, end - pos);
        if (token.size() > 20 && token.substr(0, 6) == "sk-ant") {
            spdlog::info("Using Claude Code OAuth token from ~/.claude/.credentials.json");
            return token;
        }
    } catch (...) {
        // Silently fail — fall through to env var
    }
    return "";
}

} // anonymous namespace

std::string resolveApiKey(const AnthropicConfig& config) {
    // 1. Try environment variable first
    const char* key = std::getenv(config.api_key_env.c_str());
    if (key && std::string(key).length() > 10) {
        return std::string(key);
    }

    // 2. Try Claude Code OAuth token
    auto oauth = tryClaudeCodeOAuth();
    if (!oauth.empty()) {
        return oauth;
    }

    throw std::runtime_error(
        "API key not found. Set " + config.api_key_env +
        " or sign in to Claude Code (the OAuth token will be used automatically).");
}

bool hasApiKey(const AnthropicConfig& config) {
    const char* key = std::getenv(config.api_key_env.c_str());
    if (key && std::string(key).length() > 10) return true;

    // Also check Claude Code OAuth
    return !tryClaudeCodeOAuth().empty();
}

} // namespace wizard::core
