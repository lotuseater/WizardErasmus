#include "ai/conversation.h"

namespace wizard::ai {

Conversation::Conversation(int max_messages)
    : max_messages_(max_messages) {}

void Conversation::addUserMessage(const std::string& text) {
    messages_.push_back(Message{
        .role = "user",
        .content = text
    });
    trimIfNeeded();
}

void Conversation::addAssistantMessage(const json& content) {
    messages_.push_back(Message{
        .role = "assistant",
        .content = content
    });
    trimIfNeeded();
}

void Conversation::addToolResult(const std::string& tool_use_id,
                                  const std::string& result) {
    json content = json::array();
    content.push_back({
        {"type", "tool_result"},
        {"tool_use_id", tool_use_id},
        {"content", result}
    });

    messages_.push_back(Message{
        .role = "user",
        .content = content
    });
    trimIfNeeded();
}

void Conversation::clear() {
    messages_.clear();
}

void Conversation::trimIfNeeded() {
    while (static_cast<int>(messages_.size()) > max_messages_) {
        // Always keep the first message (system context) if present
        // Remove the second-oldest message
        if (messages_.size() > 2) {
            messages_.erase(messages_.begin() + 1);
        } else {
            messages_.erase(messages_.begin());
        }
    }
}

} // namespace wizard::ai
