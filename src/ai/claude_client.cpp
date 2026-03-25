#include "ai/claude_client.h"

#include <httplib.h>
#include <spdlog/spdlog.h>

namespace wizard::ai {

ClaudeClient::ClaudeClient(ClaudeConfig config)
    : config_(std::move(config)) {}

std::expected<ClaudeResponse, std::string> ClaudeClient::sendMessages(
    const std::vector<Message>& messages,
    const json& tools) const {

    httplib::SSLClient client("api.anthropic.com", 443);
    client.set_read_timeout(120);  // Claude can take time to respond
    client.set_connection_timeout(10);

    auto body = buildRequestBody(messages, tools);
    auto body_str = body.dump();

    httplib::Headers headers = {
        {"x-api-key", config_.api_key},
        {"anthropic-version", "2023-06-01"},
        {"content-type", "application/json"}
    };

    spdlog::debug("Sending request to Claude API ({} messages, {} tools)",
                  messages.size(), tools.size());

    auto res = client.Post("/v1/messages", headers, body_str, "application/json");

    if (!res) {
        return std::unexpected(
            std::string("HTTP request failed: ") + httplib::to_string(res.error()));
    }

    if (res->status != 200) {
        return std::unexpected(
            std::format("API error {}: {}", res->status, res->body));
    }

    return parseResponse(res->body);
}

std::expected<ClaudeResponse, std::string> ClaudeClient::chat(
    const std::string& user_message,
    const std::vector<Message>& history,
    const json& tools) const {

    auto messages = history;
    messages.push_back(Message{
        .role = "user",
        .content = user_message
    });

    return sendMessages(messages, tools);
}

json ClaudeClient::buildRequestBody(
    const std::vector<Message>& messages,
    const json& tools) const {

    json body = {
        {"model", config_.model},
        {"max_tokens", config_.max_tokens}
    };

    if (!config_.system_prompt.empty()) {
        body["system"] = config_.system_prompt;
    }

    json msgs = json::array();
    for (const auto& msg : messages) {
        msgs.push_back({
            {"role", msg.role},
            {"content", msg.content}
        });
    }
    body["messages"] = msgs;

    if (!tools.empty()) {
        body["tools"] = tools;
    }

    return body;
}

std::expected<ClaudeResponse, std::string> ClaudeClient::parseResponse(
    const std::string& body) const {

    try {
        auto j = json::parse(body);

        ClaudeResponse resp;
        resp.id = j.value("id", "");
        resp.model = j.value("model", "");

        auto stop = j.value("stop_reason", "end_turn");
        if (stop == "tool_use") resp.stop_reason = StopReason::ToolUse;
        else if (stop == "max_tokens") resp.stop_reason = StopReason::MaxTokens;
        else resp.stop_reason = StopReason::EndTurn;

        if (j.contains("usage")) {
            resp.input_tokens = j["usage"].value("input_tokens", 0);
            resp.output_tokens = j["usage"].value("output_tokens", 0);
        }

        if (j.contains("content") && j["content"].is_array()) {
            for (const auto& block : j["content"]) {
                auto type = block.value("type", "");
                if (type == "text") {
                    resp.text_blocks.push_back({block.value("text", "")});
                } else if (type == "tool_use") {
                    resp.tool_use_blocks.push_back({
                        .id = block.value("id", ""),
                        .name = block.value("name", ""),
                        .input = block.value("input", json::object())
                    });
                }
            }
        }

        return resp;

    } catch (const json::exception& e) {
        return std::unexpected(
            std::string("Failed to parse API response: ") + e.what());
    }
}

} // namespace wizard::ai
