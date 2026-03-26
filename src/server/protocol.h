#pragma once

#include <cstdint>
#include <string>
#include <vector>
#include <expected>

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
    Error           = 0x0B,

    // Instance management (v2)
    InstanceList    = 0x10,
    InstanceUpdate  = 0x11,
    CreateInstance  = 0x12,
    StopInstance    = 0x13,
    SendInstruction = 0x14,
    InstanceCreated = 0x15,
    InstanceStopped = 0x16,
    TaskProgress    = 0x17
};

// MHP envelope — wire format matches MagicHat core:
// [1 version][1 type][4 sequence_BE][4 payload_len_BE][N payload][M auth_tag]
struct MhpEnvelope {
    uint8_t version = 1;
    MhpMessageType type;
    uint32_t sequence = 0;
    std::vector<uint8_t> payload;
    std::vector<uint8_t> auth_tag;  // 16 bytes for AES-GCM (empty if unencrypted)

    std::vector<uint8_t> serialize() const;
    static std::expected<MhpEnvelope, std::string> deserialize(const std::vector<uint8_t>& data);
};

} // namespace wizard::server
