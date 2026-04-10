#pragma once

#include <string>

struct CommandResult {
    bool success = false;
    std::string output;
    std::string stdout_output;
    std::string stderr_output;
    int exit_code = -1;
    bool timed_out = false;
    std::string command_preview;
};
