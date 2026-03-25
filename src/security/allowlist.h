#pragma once

#include <string>
#include <string_view>
#include <vector>
#include <filesystem>

namespace wizard::security {

class Allowlist {
public:
    void addWorkspace(const std::filesystem::path& path);
    void addAllowedApp(const std::string& app_name);
    void addAllowedDomain(const std::string& domain);
    void addAllowedCommand(const std::string& command);
    void addAllowedFileExtension(const std::string& ext);

    bool isPathAllowed(const std::filesystem::path& path) const;
    bool isAppAllowed(std::string_view app_name) const;
    bool isDomainAllowed(std::string_view domain) const;
    bool isCommandAllowed(std::string_view command) const;
    bool isFileExtensionAllowed(std::string_view ext) const;

    // Code file extensions that are allowed by default
    static const std::vector<std::string>& defaultCodeExtensions();

private:
    std::vector<std::filesystem::path> workspaces_;
    std::vector<std::string> allowed_apps_;
    std::vector<std::string> allowed_domains_;
    std::vector<std::string> allowed_commands_;
    std::vector<std::string> allowed_extensions_;
};

} // namespace wizard::security
