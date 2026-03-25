#pragma once

#include <string>
#include <vector>
#include <deque>

#include "ai/claude_client.h"

namespace wizard::ai {

class Conversation {
public:
    explicit Conversation(int max_messages = 100);

    void addUserMessage(const std::string& text);
    void addAssistantMessage(const json& content);
    void addToolResult(const std::string& tool_use_id, const std::string& result);

    const std::vector<Message>& messages() const { return messages_; }
    std::vector<Message>& messages() { return messages_; }

    void clear();
    size_t size() const { return messages_.size(); }

private:
    void trimIfNeeded();

    std::vector<Message> messages_;
    int max_messages_;
};

} // namespace wizard::ai
