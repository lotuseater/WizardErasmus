#include <gtest/gtest.h>

#include "core/config.h"

#include <chrono>
#include <cctype>
#include <cstdlib>
#include <filesystem>
#include <fstream>
#include <optional>
#include <stdexcept>
#include <string>

namespace wizard::core {
namespace {

class ScopedEnvVar {
public:
    ScopedEnvVar(const char* key, std::optional<std::string> value)
        : key_(key) {
        if (const char* existing = std::getenv(key)) {
            original_ = std::string(existing);
        }
        set(std::move(value));
    }

    ~ScopedEnvVar() { restore(); }

private:
    void set(std::optional<std::string> value) {
#ifdef _WIN32
        _putenv_s(key_.c_str(), value.has_value() ? value->c_str() : "");
#else
        if (value.has_value()) {
            setenv(key_.c_str(), value->c_str(), 1);
        } else {
            unsetenv(key_.c_str());
        }
#endif
    }

    void restore() {
#ifdef _WIN32
        _putenv_s(key_.c_str(), original_.has_value() ? original_->c_str() : "");
#else
        if (original_.has_value()) {
            setenv(key_.c_str(), original_->c_str(), 1);
        } else {
            unsetenv(key_.c_str());
        }
#endif
    }

    std::string key_;
    std::optional<std::string> original_;
};

class ScopedTempHome {
public:
    ScopedTempHome()
        : path_(std::filesystem::temp_directory_path() /
                ("wizard_config_test_" +
                 std::to_string(std::chrono::steady_clock::now().time_since_epoch().count()))),
          home_("HOME", path_.string()),
          userprofile_("USERPROFILE", path_.string()) {
        std::filesystem::create_directories(path_);
    }

    ~ScopedTempHome() {
        std::error_code ec;
        std::filesystem::remove_all(path_, ec);
    }

    [[nodiscard]] const std::filesystem::path& path() const { return path_; }

private:
    std::filesystem::path path_;
    ScopedEnvVar home_;
    ScopedEnvVar userprofile_;
};

TEST(ConfigTest, MissingFileUsesDefaults) {
    auto config = loadConfig(std::filesystem::temp_directory_path() / "wizard_missing_config.yaml");

    EXPECT_EQ(config.anthropic.api_key_env, "ANTHROPIC_API_KEY");
    EXPECT_EQ(config.anthropic.model, "claude-opus-4-6-20250514");
    EXPECT_EQ(config.anthropic.max_tokens, 16384);
    EXPECT_TRUE(config.workspaces.empty());
    EXPECT_TRUE(config.allowed_apps.empty());
    EXPECT_TRUE(config.allowed_domains.empty());
    EXPECT_TRUE(config.allowed_commands.empty());
    EXPECT_EQ(config.server.port, 19750);
    EXPECT_EQ(config.audit.path, "audit.log");
    EXPECT_EQ(config.dab.script, "src/automation/python/dab.py");
}

TEST(ConfigTest, LoadConfigParsesConfiguredSections) {
    const auto temp_root = std::filesystem::temp_directory_path() /
                           ("wizard_config_yaml_" +
                            std::to_string(std::chrono::steady_clock::now().time_since_epoch().count()));
    std::filesystem::create_directories(temp_root / "workspace");
    std::ofstream(temp_root / "dab.py") << "print('stub')\n";

    const auto config_path = temp_root / "app.yaml";
    std::ofstream file(config_path);
    file << "anthropic:\n";
    file << "  api_key_env: WIZARD_TEST_API_KEY\n";
    file << "  model: claude-sonnet-test\n";
    file << "  max_tokens: 2048\n";
    file << "workspaces:\n";
    file << "  - \"" << (temp_root / "workspace").generic_string() << "\"\n";
    file << "allowed_apps:\n";
    file << "  - Visual Studio Code\n";
    file << "allowed_domains:\n";
    file << "  - github.com\n";
    file << "allowed_commands:\n";
    file << "  - cmake\n";
    file << "server:\n";
    file << "  port: 24444\n";
    file << "  bind: 127.0.0.1\n";
    file << "  psk_hex: deadbeef\n";
    file << "  tls: true\n";
    file << "  tls_cert: cert.pem\n";
    file << "  tls_key: key.pem\n";
    file << "  tls_auto_cert: false\n";
    file << "audit:\n";
    file << "  path: audit-test.log\n";
    file << "  max_size_mb: 12\n";
    file << "dab:\n";
    file << "  python: python\n";
    file << "  script: \"" << (temp_root / "dab.py").generic_string() << "\"\n";
    file.close();

    const auto config = loadConfig(config_path);

    EXPECT_EQ(config.anthropic.api_key_env, "WIZARD_TEST_API_KEY");
    EXPECT_EQ(config.anthropic.model, "claude-sonnet-test");
    EXPECT_EQ(config.anthropic.max_tokens, 2048);
    ASSERT_EQ(config.workspaces.size(), 1u);
    EXPECT_EQ(config.workspaces.front(), temp_root / "workspace");
    ASSERT_EQ(config.allowed_apps.size(), 1u);
    EXPECT_EQ(config.allowed_apps.front(), "Visual Studio Code");
    ASSERT_EQ(config.allowed_domains.size(), 1u);
    EXPECT_EQ(config.allowed_domains.front(), "github.com");
    ASSERT_EQ(config.allowed_commands.size(), 1u);
    EXPECT_EQ(config.allowed_commands.front(), "cmake");
    EXPECT_EQ(config.server.port, 24444);
    EXPECT_EQ(config.server.bind, "127.0.0.1");
    EXPECT_EQ(config.server.psk_hex, "deadbeef");
    EXPECT_TRUE(config.server.tls);
    EXPECT_EQ(config.server.tls_cert, "cert.pem");
    EXPECT_EQ(config.server.tls_key, "key.pem");
    EXPECT_FALSE(config.server.tls_auto_cert);
    EXPECT_EQ(config.audit.path, "audit-test.log");
    EXPECT_EQ(config.audit.max_size_mb, 12);
    EXPECT_EQ(config.dab.python, "python");
    EXPECT_EQ(config.dab.script, (temp_root / "dab.py").generic_string());
    EXPECT_EQ(config.instances.max_instances, 5);

    std::error_code ec;
    std::filesystem::remove_all(temp_root, ec);
}

TEST(ConfigTest, ResolveApiKeyPrefersExplicitEnvVar) {
    AnthropicConfig config;
    config.api_key_env = "WIZARD_TEST_API_KEY";
    ScopedEnvVar api_key(config.api_key_env.c_str(), std::string("sk-ant-api03-env-value-12345"));
    ScopedTempHome home;

    EXPECT_EQ(resolveApiKey(config), "sk-ant-api03-env-value-12345");
    EXPECT_TRUE(hasApiKey(config));
}

TEST(ConfigTest, ResolveApiKeyFallsBackToClaudeOauthCredentials) {
    AnthropicConfig config;
    config.api_key_env = "WIZARD_TEST_API_KEY";
    ScopedEnvVar api_key(config.api_key_env.c_str(), std::string("not-set"));
    ScopedTempHome home;

    const auto credentials_dir = home.path() / ".claude";
    std::filesystem::create_directories(credentials_dir);
    std::ofstream(credentials_dir / ".credentials.json")
        << R"({"claudeAiOauth":{"accessToken":"sk-ant-oat01-test-token-1234567890"}})";

    EXPECT_EQ(resolveApiKey(config), "sk-ant-oat01-test-token-1234567890");
    EXPECT_TRUE(hasApiKey(config));
}

TEST(ConfigTest, ResolveApiKeyThrowsWhenEnvAndOauthAreMissing) {
    AnthropicConfig config;
    config.api_key_env = "WIZARD_TEST_API_KEY";
    ScopedEnvVar api_key(config.api_key_env.c_str(), std::nullopt);
    ScopedTempHome home;

    EXPECT_FALSE(hasApiKey(config));
    EXPECT_THROW(resolveApiKey(config), std::runtime_error);
}

}  // namespace
}  // namespace wizard::core
