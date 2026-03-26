#include "server/protocol.h"

#include <cstring>

namespace wizard::server {

std::vector<uint8_t> MhpEnvelope::serialize() const {
    // Wire format (matches MagicHat core/protocol.cpp):
    // [1] version  [1] type  [4] sequence_BE  [4] payload_len_BE  [N] payload  [M] auth_tag
    std::vector<uint8_t> data;
    data.reserve(1 + 1 + 4 + 4 + payload.size() + auth_tag.size());

    data.push_back(version);
    data.push_back(static_cast<uint8_t>(type));

    // sequence (big-endian)
    data.push_back(static_cast<uint8_t>((sequence >> 24) & 0xFF));
    data.push_back(static_cast<uint8_t>((sequence >> 16) & 0xFF));
    data.push_back(static_cast<uint8_t>((sequence >> 8) & 0xFF));
    data.push_back(static_cast<uint8_t>(sequence & 0xFF));

    // payload length (big-endian)
    uint32_t len = static_cast<uint32_t>(payload.size());
    data.push_back(static_cast<uint8_t>((len >> 24) & 0xFF));
    data.push_back(static_cast<uint8_t>((len >> 16) & 0xFF));
    data.push_back(static_cast<uint8_t>((len >> 8) & 0xFF));
    data.push_back(static_cast<uint8_t>(len & 0xFF));

    // payload
    data.insert(data.end(), payload.begin(), payload.end());

    // auth tag
    data.insert(data.end(), auth_tag.begin(), auth_tag.end());

    return data;
}

std::expected<MhpEnvelope, std::string> MhpEnvelope::deserialize(
    const std::vector<uint8_t>& data) {

    if (data.size() < 10) {  // minimum: 1+1+4+4
        return std::unexpected("MHP frame too short");
    }

    MhpEnvelope env;
    env.version = data[0];
    env.type = static_cast<MhpMessageType>(data[1]);

    env.sequence = (static_cast<uint32_t>(data[2]) << 24) |
                   (static_cast<uint32_t>(data[3]) << 16) |
                   (static_cast<uint32_t>(data[4]) << 8) |
                    static_cast<uint32_t>(data[5]);

    uint32_t payload_len = (static_cast<uint32_t>(data[6]) << 24) |
                           (static_cast<uint32_t>(data[7]) << 16) |
                           (static_cast<uint32_t>(data[8]) << 8) |
                            static_cast<uint32_t>(data[9]);

    if (data.size() < 10 + payload_len) {
        return std::unexpected("MHP frame truncated");
    }

    env.payload.assign(data.begin() + 10, data.begin() + 10 + payload_len);

    // Auth tag is everything after the payload
    if (data.size() > 10 + payload_len) {
        env.auth_tag.assign(data.begin() + 10 + payload_len, data.end());
    }

    return env;
}

} // namespace wizard::server
