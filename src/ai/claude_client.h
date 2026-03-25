#pragma once

#include <string>
#include <vector>
#include <expected>
#include <functional>

#include <nlohmann/json.hpp>

namespace wizard::ai {

using json = nlohmann::json;

struct Message {
    std::string role;   // "user", "assistant"
    json content;       // string or array of content blocks
};

struct ToolUseBlock {
    std::string id;
    std::string name;
    json input;
};

struct TextBlock {
    std::string text;
};

enum class StopReason {
    EndTurn,
    ToolUse,
    MaxTokens,
    Error
};

struct ClaudeResponse {
    std::string id;
    std::string model;
    StopReason stop_reason;
    std::vector<TextBlock> text_blocks;
    std::vector<ToolUseBlock> tool_use_blocks;
    int input_tokens = 0;
    int output_tokens = 0;
};

struct ClaudeConfig {
    std::string api_key;
    std::string model = "claude-sonnet-4-6-20250514";
    int max_tokens = 8192;
    std::string system_prompt;
};

class ClaudeClient {
public:
    explicit ClaudeClient(ClaudeConfig config);

    // Send messages with registered tools and get response
    std::expected<ClaudeResponse, std::string> sendMessages(
        const std::vector<Message>& messages,
        const json& tools = json::array()) const;

    // Send a single user message (convenience)
    std::expected<ClaudeResponse, std::string> chat(
        const std::string& user_message,
        const std::vector<Message>& history = {},
        const json& tools = json::array()) const;

    const ClaudeConfig& config() const { return config_; }

private:
    json buildRequestBody(const std::vector<Message>& messages,
                          const json& tools) const;
    std::expected<ClaudeResponse, std::string> parseResponse(
        const std::string& body) const;

    ClaudeConfig config_;
};

} // namespace wizard::ai
