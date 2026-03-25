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
    std::string api_key;       // Not needed for CLI mode
    std::string model = "claude-sonnet-4-5-20250514";
    int max_tokens = 8192;
    std::string system_prompt;
    std::string claude_cli = "claude";  // Path to claude CLI
    bool use_cli = true;                // Use CLI subprocess (default: true)
};

class ClaudeClient {
public:
    explicit ClaudeClient(ClaudeConfig config);

    // Send a single prompt and get response (CLI mode: spawns `claude -p`)
    std::expected<ClaudeResponse, std::string> sendPrompt(
        const std::string& prompt) const;

    // Send messages with registered tools and get response
    // In CLI mode, this flattens the conversation to a single prompt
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
    // CLI mode: spawn claude subprocess
    std::expected<ClaudeResponse, std::string> sendViaCli(
        const std::string& prompt) const;

    // HTTP API mode: POST to api.anthropic.com (fallback)
    std::expected<ClaudeResponse, std::string> sendViaApi(
        const std::vector<Message>& messages,
        const json& tools) const;

    json buildRequestBody(const std::vector<Message>& messages,
                          const json& tools) const;
    std::expected<ClaudeResponse, std::string> parseApiResponse(
        const std::string& body) const;
    ClaudeResponse parseCliResponse(const json& j) const;

    // Flatten conversation history to a single prompt string
    std::string flattenMessages(const std::vector<Message>& messages) const;

    ClaudeConfig config_;
};

} // namespace wizard::ai
