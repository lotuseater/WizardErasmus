#include <gtest/gtest.h>

#include "ai/conversation.h"

namespace wizard {
namespace {

using ai::Conversation;
using ai::json;

TEST(ConversationTest, AddsUserMessage) {
    Conversation conv(100);
    conv.addUserMessage("Hello wizard");

    ASSERT_EQ(conv.size(), 1u);
    EXPECT_EQ(conv.messages()[0].role, "user");
    EXPECT_EQ(conv.messages()[0].content.get<std::string>(), "Hello wizard");
}

TEST(ConversationTest, AddsAssistantMessage) {
    Conversation conv(100);
    json content = json::array();
    content.push_back({{"type", "text"}, {"text", "Greetings!"}});
    conv.addAssistantMessage(content);

    ASSERT_EQ(conv.size(), 1u);
    EXPECT_EQ(conv.messages()[0].role, "assistant");
    EXPECT_TRUE(conv.messages()[0].content.is_array());
}

TEST(ConversationTest, AddsToolResult) {
    Conversation conv(100);
    conv.addToolResult("tool_123", "file contents here");

    ASSERT_EQ(conv.size(), 1u);
    EXPECT_EQ(conv.messages()[0].role, "user");
    EXPECT_TRUE(conv.messages()[0].content.is_array());

    auto& block = conv.messages()[0].content[0];
    EXPECT_EQ(block["type"], "tool_result");
    EXPECT_EQ(block["tool_use_id"], "tool_123");
    EXPECT_EQ(block["content"], "file contents here");
}

TEST(ConversationTest, TrimsOldMessagesKeepingFirst) {
    Conversation conv(5);

    // Add 7 messages — should trim to 5, keeping the first
    conv.addUserMessage("first");
    conv.addUserMessage("second");
    conv.addUserMessage("third");
    conv.addUserMessage("fourth");
    conv.addUserMessage("fifth");
    conv.addUserMessage("sixth");
    conv.addUserMessage("seventh");

    EXPECT_EQ(conv.size(), 5u);

    // First message should still be "first" (preserved)
    EXPECT_EQ(conv.messages()[0].content.get<std::string>(), "first");
    // Last message should be "seventh"
    EXPECT_EQ(conv.messages()[4].content.get<std::string>(), "seventh");
}

TEST(ConversationTest, ClearRemovesAll) {
    Conversation conv(100);
    conv.addUserMessage("hello");
    conv.addUserMessage("world");
    ASSERT_EQ(conv.size(), 2u);

    conv.clear();
    EXPECT_EQ(conv.size(), 0u);
}

TEST(ConversationTest, MixedMessageTypes) {
    Conversation conv(100);
    conv.addUserMessage("read file.txt");

    json assistant = json::array();
    assistant.push_back({{"type", "text"}, {"text", "Reading..."}});
    assistant.push_back({
        {"type", "tool_use"},
        {"id", "tu_1"},
        {"name", "read_file"},
        {"input", {{"path", "file.txt"}}}
    });
    conv.addAssistantMessage(assistant);

    conv.addToolResult("tu_1", "file contents");

    ASSERT_EQ(conv.size(), 3u);
    EXPECT_EQ(conv.messages()[0].role, "user");
    EXPECT_EQ(conv.messages()[1].role, "assistant");
    EXPECT_EQ(conv.messages()[2].role, "user");
}

TEST(ConversationTest, TrimWithOnlyTwoMessages) {
    Conversation conv(1);  // Max 1 message

    conv.addUserMessage("first");
    ASSERT_EQ(conv.size(), 1u);

    conv.addUserMessage("second");
    ASSERT_EQ(conv.size(), 1u);
    // When only 2 messages and we need to trim to 1, oldest is removed
    EXPECT_EQ(conv.messages()[0].content.get<std::string>(), "second");
}

} // namespace
} // namespace wizard
