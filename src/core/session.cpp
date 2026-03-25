#include "core/session.h"

#include <random>
#include <format>

namespace wizard::core {

Session Session::create() {
    // Generate a simple session ID
    std::random_device rd;
    std::mt19937 gen(rd());
    std::uniform_int_distribution<uint64_t> dist;

    return Session{
        .id = std::format("{:016x}", dist(gen)),
        .created_at = std::chrono::system_clock::now(),
        .last_active = std::chrono::system_clock::now()
    };
}

void Session::touch() {
    last_active = std::chrono::system_clock::now();
}

} // namespace wizard::core
