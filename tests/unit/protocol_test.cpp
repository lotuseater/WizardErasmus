#include <gtest/gtest.h>

#include "server/protocol.h"

namespace wizard {
namespace {

TEST(MhpProtocolTest, SerializeDeserializeRoundTrip) {
    server::MhpEnvelope env;
    env.version = 1;
    env.type = server::MhpMessageType::TextMessage;
    env.sequence = 42;
    env.payload = {0x48, 0x65, 0x6C, 0x6C, 0x6F};  // "Hello"

    auto data = env.serialize();
    ASSERT_GE(data.size(), 10u + 5u);

    auto result = server::MhpEnvelope::deserialize(data);
    ASSERT_TRUE(result.has_value());

    EXPECT_EQ(result->version, 1);
    EXPECT_EQ(result->type, server::MhpMessageType::TextMessage);
    EXPECT_EQ(result->sequence, 42u);
    EXPECT_EQ(result->payload, env.payload);
    EXPECT_TRUE(result->auth_tag.empty());
}

TEST(MhpProtocolTest, SerializeWithAuthTag) {
    server::MhpEnvelope env;
    env.version = 1;
    env.type = server::MhpMessageType::AuthResponse;
    env.sequence = 1;
    env.payload = {0x01};
    env.auth_tag = {0xAA, 0xBB, 0xCC, 0xDD};

    auto data = env.serialize();
    auto result = server::MhpEnvelope::deserialize(data);
    ASSERT_TRUE(result.has_value());

    EXPECT_EQ(result->payload.size(), 1u);
    EXPECT_EQ(result->auth_tag.size(), 4u);
    EXPECT_EQ(result->auth_tag[0], 0xAA);
}

TEST(MhpProtocolTest, DeserializeTooShort) {
    std::vector<uint8_t> data = {0x01, 0x02, 0x03};
    auto result = server::MhpEnvelope::deserialize(data);
    EXPECT_FALSE(result.has_value());
    EXPECT_EQ(result.error(), "MHP frame too short");
}

TEST(MhpProtocolTest, DeserializeTruncatedPayload) {
    // Header says 100 bytes payload, but data is only 10+2 bytes
    std::vector<uint8_t> data = {
        0x01,   // version
        0x01,   // type: TextMessage
        0x00, 0x00, 0x00, 0x01,   // sequence: 1
        0x00, 0x00, 0x00, 0x64,   // payload_len: 100
        0xAA, 0xBB                 // only 2 bytes of payload
    };
    auto result = server::MhpEnvelope::deserialize(data);
    EXPECT_FALSE(result.has_value());
    EXPECT_EQ(result.error(), "MHP frame truncated");
}

TEST(MhpProtocolTest, EmptyPayload) {
    server::MhpEnvelope env;
    env.version = 1;
    env.type = server::MhpMessageType::Ping;
    env.sequence = 0;
    // Empty payload

    auto data = env.serialize();
    EXPECT_EQ(data.size(), 10u);  // Just header

    auto result = server::MhpEnvelope::deserialize(data);
    ASSERT_TRUE(result.has_value());
    EXPECT_EQ(result->type, server::MhpMessageType::Ping);
    EXPECT_TRUE(result->payload.empty());
}

TEST(MhpProtocolTest, BigEndianSequence) {
    server::MhpEnvelope env;
    env.version = 1;
    env.type = server::MhpMessageType::TextMessage;
    env.sequence = 0x01020304;
    env.payload = {};

    auto data = env.serialize();
    // Check big-endian sequence bytes at offset 2-5
    EXPECT_EQ(data[2], 0x01);
    EXPECT_EQ(data[3], 0x02);
    EXPECT_EQ(data[4], 0x03);
    EXPECT_EQ(data[5], 0x04);
}

TEST(MhpProtocolTest, AllMessageTypes) {
    // Verify all message types can be serialized/deserialized
    std::vector<server::MhpMessageType> types = {
        server::MhpMessageType::TextMessage,
        server::MhpMessageType::TextResponse,
        server::MhpMessageType::ImageAttachment,
        server::MhpMessageType::ToolStatus,
        server::MhpMessageType::AuthHandshake,
        server::MhpMessageType::AuthChallenge,
        server::MhpMessageType::AuthResponse,
        server::MhpMessageType::Ping,
        server::MhpMessageType::Pong,
        server::MhpMessageType::SessionSync,
        server::MhpMessageType::Error,
    };

    for (auto type : types) {
        server::MhpEnvelope env;
        env.version = 1;
        env.type = type;
        env.sequence = 1;
        env.payload = {0x42};

        auto data = env.serialize();
        auto result = server::MhpEnvelope::deserialize(data);
        ASSERT_TRUE(result.has_value())
            << "Failed to round-trip type 0x" << std::hex
            << static_cast<int>(type);
        EXPECT_EQ(result->type, type);
    }
}

} // namespace
} // namespace wizard
