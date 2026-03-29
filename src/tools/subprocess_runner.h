#pragma once

#include <expected>
#include <filesystem>
#include <string>
#include <vector>

namespace wizard::tools {

struct SubprocessResult {
    int exit_code = -1;
    std::string output;
    std::string command_line;
    bool timed_out = false;
};

std::expected<SubprocessResult, std::string> runSubprocess(
    const std::string& command,
    const std::vector<std::string>& args = {},
    const std::filesystem::path& working_directory = {},
    int timeout_seconds = 60,
    size_t max_output_bytes = 1'048'576);

} // namespace wizard::tools
