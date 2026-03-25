#include "core/config.h"

#include <yaml-cpp/yaml.h>
#include <spdlog/spdlog.h>
#include <cstdlib>
#include <stdexcept>
#include <format>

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

std::string resolveApiKey(const AnthropicConfig& config) {
    const char* key = std::getenv(config.api_key_env.c_str());
    if (!key || std::string(key).empty()) {
        throw std::runtime_error(
            "API key not found. Set the " + config.api_key_env + " environment variable.");
    }
    return std::string(key);
}

bool hasApiKey(const AnthropicConfig& config) {
    const char* key = std::getenv(config.api_key_env.c_str());
    return key && std::string(key).length() > 0;
}

} // namespace wizard::core
