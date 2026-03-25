#pragma once

#include <string>
#include <chrono>

namespace wizard::core {

struct Session {
    std::string id;
    std::chrono::system_clock::time_point created_at;
    std::chrono::system_clock::time_point last_active;
    int message_count = 0;
    int tool_calls = 0;
    int tokens_used = 0;

    static Session create();
    void touch();
};

} // namespace wizard::core
