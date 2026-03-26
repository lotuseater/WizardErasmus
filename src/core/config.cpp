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
        config.server.psk_hex = node["psk_hex"].as<std::string>(config.server.psk_hex);
        config.server.tls = node["tls"].as<bool>(config.server.tls);
        config.server.tls_cert = node["tls_cert"].as<std::string>(config.server.tls_cert);
        config.server.tls_key = node["tls_key"].as<std::string>(config.server.tls_key);
        config.server.tls_auto_cert = node["tls_auto_cert"].as<bool>(config.server.tls_auto_cert);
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

    validateConfig(config);
    return config;
}

void validateConfig(const AppConfig& config) {
    // Check workspaces exist
    if (config.workspaces.empty()) {
        spdlog::warn("No workspaces configured — filesystem tools will deny all access");
    }
    for (const auto& ws : config.workspaces) {
        if (!std::filesystem::exists(ws)) {
            spdlog::warn("Workspace path does not exist: {}", ws.string());
        }
    }

    // Check DAB python
    std::string py_check = config.dab.python + " --version";
#ifdef _WIN32
    FILE* pipe = _popen(py_check.c_str(), "r");
#else
    FILE* pipe = popen(py_check.c_str(), "r");
#endif
    if (pipe) {
        char buf[128];
        std::string ver;
        if (fgets(buf, sizeof(buf), pipe)) ver = buf;
#ifdef _WIN32
        int rc = _pclose(pipe);
#else
        int rc = pclose(pipe);
#endif
        if (rc != 0 || ver.empty()) {
            spdlog::warn("Python not found at '{}' — DAB automation will not work", config.dab.python);
        }
    } else {
        spdlog::warn("Could not verify Python availability at '{}'", config.dab.python);
    }

    // Check DAB script exists
    if (!std::filesystem::exists(config.dab.script)) {
        spdlog::warn("DAB script not found: {} — desktop automation unavailable", config.dab.script);
    }

    // Check server port
    if (config.server.port < 1 || config.server.port > 65535) {
        spdlog::warn("Invalid server port: {} — using default 19750", config.server.port);
    }

    if (config.server.psk_hex.empty()) {
        spdlog::info("No PSK configured — MagicHat connections will not require authentication");
    }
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
    // 1. Try environment variable first (standard API key: sk-ant-api03-*)
    const char* key = std::getenv(config.api_key_env.c_str());
    if (key && std::string(key).length() > 10) {
        std::string k(key);
        if (k.find("not-set") != std::string::npos) {
            // Placeholder from GUI offline mode
        } else {
            return k;
        }
    }

    // 2. Try Claude Code OAuth token as fallback
    // NOTE: OAuth tokens (sk-ant-oat01-*) may have limited API access.
    // A proper API key (sk-ant-api03-*) from console.anthropic.com is preferred.
    auto oauth = tryClaudeCodeOAuth();
    if (!oauth.empty()) {
        spdlog::warn("Using Claude Code OAuth token. If API calls fail, "
                     "get an API key from https://console.anthropic.com/settings/keys "
                     "and set ANTHROPIC_API_KEY.");
        return oauth;
    }

    throw std::runtime_error(
        "API key not found. Get one from https://console.anthropic.com/settings/keys "
        "and run: setx " + config.api_key_env + " \"sk-ant-api03-...\"");
}

bool hasApiKey(const AnthropicConfig& config) {
    const char* key = std::getenv(config.api_key_env.c_str());
    if (key) {
        std::string k(key);
        if (k.length() > 10 && k.find("not-set") == std::string::npos) return true;
    }

    return !tryClaudeCodeOAuth().empty();
}

} // namespace wizard::core
