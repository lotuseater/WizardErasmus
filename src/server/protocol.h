#pragma once

#include <cstdint>
#include <string>
#include <vector>

namespace wizard::server {

// MagicHat Protocol (MHP) message types — mirrors MagicHat core/protocol.h
enum class MhpMessageType : uint8_t {
    TextMessage     = 0x01,
    TextResponse    = 0x02,
    ImageAttachment = 0x03,
    ToolStatus      = 0x04,
    AuthHandshake   = 0x05,
    AuthChallenge   = 0x06,
    AuthResponse    = 0x07,
    Ping            = 0x08,
    Pong            = 0x09,
    SessionSync     = 0x0A,
    Error           = 0x0B
};

// Phase 3: Full MHP message handling
// For now, defines the protocol constants

} // namespace wizard::server
