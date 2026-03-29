#pragma once

#include <filesystem>
#include <string>

namespace wizard::server {

class ScopedTempJsonFile {
public:
    explicit ScopedTempJsonFile(std::string prefix = "wizard_tool_args");
    ~ScopedTempJsonFile();

    ScopedTempJsonFile(const ScopedTempJsonFile&) = delete;
    ScopedTempJsonFile& operator=(const ScopedTempJsonFile&) = delete;

    ScopedTempJsonFile(ScopedTempJsonFile&& other) noexcept;
    ScopedTempJsonFile& operator=(ScopedTempJsonFile&& other) noexcept;

    const std::filesystem::path& path() const;
    bool write(const std::string& content) const;

private:
    std::filesystem::path path_;
};

} // namespace wizard::server
