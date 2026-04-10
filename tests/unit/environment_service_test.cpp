#include <gtest/gtest.h>

#include "team_app/environment_service.h"

#include <chrono>
#include <cstdlib>
#include <filesystem>
#include <fstream>
#include <optional>
#include <string>
#include <vector>

namespace {

class ScopedEnvVar {
public:
    ScopedEnvVar(const char* key, std::string value)
        : key_(key) {
        if (const char* existing = std::getenv(key)) {
            old_value_ = std::string(existing);
        }
        set(std::move(value));
    }

    ~ScopedEnvVar() { restore(); }

private:
    void set(std::string value) {
#ifdef _WIN32
        _putenv_s(key_.c_str(), value.c_str());
#else
        setenv(key_.c_str(), value.c_str(), 1);
#endif
    }

    void restore() {
        if (old_value_.has_value()) {
#ifdef _WIN32
            _putenv_s(key_.c_str(), old_value_->c_str());
#else
            setenv(key_.c_str(), old_value_->c_str(), 1);
#endif
            return;
        }
#ifdef _WIN32
        _putenv_s(key_.c_str(), "");
#else
        unsetenv(key_.c_str());
#endif
    }

    std::string key_;
    std::optional<std::string> old_value_;
};

class ScopedTempHome {
public:
    ScopedTempHome()
        : path_(std::filesystem::temp_directory_path() /
                ("wizard_env_service_test_" +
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

class TestEnvironmentDelegate final : public team_app::EnvironmentService::Delegate {
public:
    [[nodiscard]] CommandResult runCommand(const std::vector<std::string>&,
                                           const std::string&,
                                           int) override {
        return {};
    }

    [[nodiscard]] bool confirmProjectTrust(const std::wstring&,
                                           const std::wstring&) override {
        confirm_called = true;
        return confirm_result;
    }

    [[nodiscard]] std::wstring toWideText(const std::string& text) const override {
        return std::wstring(text.begin(), text.end());
    }

    bool confirm_called = false;
    bool confirm_result = true;
};

std::filesystem::path configPathFor(const std::filesystem::path& home) {
    return home / ".codex" / "config.toml";
}

void writeText(const std::filesystem::path& path, const std::string& text) {
    std::filesystem::create_directories(path.parent_path());
    std::ofstream out(path, std::ios::binary | std::ios::trunc);
    ASSERT_TRUE(out.good());
    out << text;
}

std::string readText(const std::filesystem::path& path) {
    std::ifstream in(path, std::ios::binary);
    return std::string((std::istreambuf_iterator<char>(in)),
                       std::istreambuf_iterator<char>());
}

int countProjectHeaders(const std::string& content, const std::string& project_path) {
    int count = 0;
    std::istringstream stream(content);
    std::string line;
    while (std::getline(stream, line)) {
        if (line.find("[projects.") != std::string::npos &&
            line.find(project_path) != std::string::npos) {
            ++count;
        }
    }
    return count;
}

TEST(EnvironmentServiceTest, TreatsDoubleQuotedTrustedProjectAsAlreadyTrusted) {
    ScopedTempHome temp_home;
    const std::filesystem::path project = temp_home.path() / "repo";
    std::filesystem::create_directories(project);
    const std::filesystem::path config_path = configPathFor(temp_home.path());
    const std::string normalized = std::filesystem::absolute(project).generic_string();
    writeText(config_path,
              "model = \"gpt-5.4\"\n\n"
              "[projects.\"" + normalized + "\"]\n"
              "trust_level = \"trusted\"\n");

    TestEnvironmentDelegate delegate;
    team_app::EnvironmentService service(delegate);
    team_app::TeamWorkflowState wf;
    std::optional<bool> automation_decision = true;

    const auto outcome = service.ensureProjectTrust(
        wf,
        project.string(),
        "Codex",
        true,
        automation_decision,
        project.string());

    EXPECT_TRUE(outcome.ok);
    EXPECT_EQ(wf.trust_status, "trusted");
    EXPECT_FALSE(delegate.confirm_called);
    const std::string content = readText(config_path);
    EXPECT_EQ(countProjectHeaders(content, normalized), 1);
}

TEST(EnvironmentServiceTest, DeduplicatesMixedQuoteProjectSectionsWhenWritingTrust) {
    ScopedTempHome temp_home;
    const std::filesystem::path project = temp_home.path() / "repo";
    std::filesystem::create_directories(project);
    const std::filesystem::path config_path = configPathFor(temp_home.path());
    const std::string normalized = std::filesystem::absolute(project).generic_string();
    writeText(config_path,
              "model = \"gpt-5.4\"\n\n"
              "[projects.\"" + normalized + "\"]\n"
              "sandbox_mode = \"workspace-write\"\n\n"
              "[projects.'" + normalized + "']\n"
              "approval_policy = \"never\"\n");

    TestEnvironmentDelegate delegate;
    team_app::EnvironmentService service(delegate);
    team_app::TeamWorkflowState wf;
    std::optional<bool> automation_decision = true;

    const auto outcome = service.ensureProjectTrust(
        wf,
        project.string(),
        "Codex",
        true,
        automation_decision,
        project.string());

    EXPECT_TRUE(outcome.ok);
    EXPECT_EQ(wf.trust_status, "trusted");

    const std::string content = readText(config_path);
    EXPECT_EQ(countProjectHeaders(content, normalized), 1);
    EXPECT_NE(content.find("sandbox_mode = \"workspace-write\""), std::string::npos);
    EXPECT_NE(content.find("trust_level = \"trusted\""), std::string::npos);
}

} // namespace
