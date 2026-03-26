#include "ai/claude_client.h"

#include <httplib.h>
#include <spdlog/spdlog.h>

#include <cstdio>
#include <array>

namespace wizard::ai {

ClaudeClient::ClaudeClient(ClaudeConfig config)
    : config_(std::move(config)) {}

std::expected<ClaudeResponse, std::string> ClaudeClient::sendPrompt(
    const std::string& prompt) const {
    if (config_.use_cli) {
        return sendViaCli(prompt);
    }

    // Wrap as a single user message for API mode
    std::vector<Message> msgs;
    msgs.push_back(Message{.role = "user", .content = prompt});
    return sendViaApi(msgs, json::array());
}

std::expected<ClaudeResponse, std::string> ClaudeClient::sendMessages(
    const std::vector<Message>& messages,
    const json& tools) const {
    if (config_.use_cli) {
        // Flatten conversation to a single prompt for CLI
        auto prompt = flattenMessages(messages);
        return sendViaCli(prompt);
    }
    return sendViaApi(messages, tools);
}

std::expected<ClaudeResponse, std::string> ClaudeClient::chat(
    const std::string& user_message,
    const std::vector<Message>& history,
    const json& tools) const {

    auto messages = history;
    messages.push_back(Message{.role = "user", .content = user_message});
    return sendMessages(messages, tools);
}

// --- CLI Mode ---

std::expected<ClaudeResponse, std::string> ClaudeClient::sendViaCli(
    const std::string& prompt) const {

    // Write prompt to temp file, then use cmd /c to pipe it to claude
    auto temp_dir = std::filesystem::temp_directory_path();
    auto prompt_file = temp_dir / "wizard_prompt.txt";

    // Write system prompt to a separate temp file
    auto sys_prompt_file = temp_dir / "wizard_system.txt";
    {
        std::ofstream sf(sys_prompt_file);
        if (sf.is_open() && !config_.system_prompt.empty()) {
            sf << config_.system_prompt;
            sf.close();
        }
    }

    {
        std::ofstream f(prompt_file);
        if (!f.is_open()) {
            return std::unexpected("Failed to create temp prompt file");
        }
        f << prompt;
        f.close();
    }

    // Convert paths to Windows backslashes for cmd.exe
    auto prompt_path = prompt_file.string();
    std::replace(prompt_path.begin(), prompt_path.end(), '/', '\\');
    auto sys_path = sys_prompt_file.string();
    std::replace(sys_path.begin(), sys_path.end(), '/', '\\');

    // Use Claude Code CLI with FULL tool access (Option B):
    // - --append-system-prompt-file adds wizard identity ON TOP of Claude Code's tools
    // - Claude Code keeps Bash, Read, Write, Edit, Glob, Grep, Agent — full power
    // - The wizard personality guides how those tools are used
    // - Security governor still logs all actions via audit trail
    std::string full_cmd = "cmd /c \"type \"" + prompt_path +
                           "\" | claude -p --output-format json"
                           " --append-system-prompt-file \"" + sys_path + "\""
                           " --model opus\"";

    spdlog::info("Sending prompt to Claude CLI ({} chars)", prompt.size());
    spdlog::debug("CLI command: {}", full_cmd);

    // Run subprocess and capture output
    std::array<char, 8192> buffer;
    std::string output;

#ifdef _WIN32
    FILE* pipe = _popen(full_cmd.c_str(), "r");
#else
    FILE* pipe = popen(full_cmd.c_str(), "r");
#endif

    if (!pipe) {
        std::filesystem::remove(prompt_file);
        return std::unexpected("Failed to spawn claude CLI subprocess");
    }

    while (fgets(buffer.data(), static_cast<int>(buffer.size()), pipe) != nullptr) {
        output += buffer.data();
        // Safety limit: 1MB
        if (output.size() > 1'048'576) break;
    }

#ifdef _WIN32
    int status = _pclose(pipe);
#else
    int status = pclose(pipe);
#endif

    // Clean up temp files
    std::filesystem::remove(prompt_file);
    std::filesystem::remove(sys_prompt_file);

    if (output.empty()) {
        return std::unexpected("Claude CLI returned empty output (exit code: " +
                               std::to_string(status) + ")");
    }

    spdlog::debug("Claude CLI output: {}...", output.substr(0, 200));

    // Parse JSON response
    try {
        auto j = json::parse(output);
        return parseCliResponse(j);
    } catch (const json::exception& e) {
        // Maybe the output is plain text (non-JSON mode)
        ClaudeResponse resp;
        resp.stop_reason = StopReason::EndTurn;
        resp.text_blocks.push_back({output});
        return resp;
    }
}

ClaudeResponse ClaudeClient::parseCliResponse(const json& j) const {
    ClaudeResponse resp;

    resp.id = j.value("session_id", "");
    resp.stop_reason = StopReason::EndTurn;

    auto stop = j.value("stop_reason", "end_turn");
    if (stop == "tool_use") resp.stop_reason = StopReason::ToolUse;
    else if (stop == "max_tokens") resp.stop_reason = StopReason::MaxTokens;

    // Extract result text
    auto result = j.value("result", "");
    if (!result.empty()) {
        resp.text_blocks.push_back({result});
    }

    // Extract usage
    if (j.contains("usage")) {
        resp.input_tokens = j["usage"].value("input_tokens", 0);
        resp.output_tokens = j["usage"].value("output_tokens", 0);
    }

    // Check for errors
    if (j.value("is_error", false)) {
        resp.stop_reason = StopReason::Error;
        if (resp.text_blocks.empty()) {
            resp.text_blocks.push_back({"Error from Claude CLI"});
        }
    }

    return resp;
}

std::string ClaudeClient::flattenMessages(
    const std::vector<Message>& messages) const {

    std::string prompt;
    for (const auto& msg : messages) {
        if (msg.content.is_string()) {
            if (msg.role == "user") {
                prompt += msg.content.get<std::string>() + "\n";
            } else if (msg.role == "assistant") {
                prompt += "[Assistant: " +
                          msg.content.get<std::string>() + "]\n";
            }
        } else if (msg.content.is_array()) {
            // Handle content blocks (tool results, tool_use, etc.)
            for (const auto& block : msg.content) {
                auto type = block.value("type", "");
                if (type == "text") {
                    auto text = block.value("text", "");
                    if (msg.role == "assistant") {
                        prompt += "[Assistant: " + text + "]\n";
                    } else {
                        prompt += text + "\n";
                    }
                } else if (type == "tool_use") {
                    // Preserve tool calls so Claude can see what it previously requested
                    prompt += "[Tool call: " + block.value("name", "?") +
                              "(" + block.value("input", json::object()).dump() + ")]\n";
                } else if (type == "tool_result") {
                    prompt += "[Tool result for " +
                              block.value("tool_use_id", "?") + ": " +
                              block.value("content", "") + "]\n";
                }
            }
        }
    }
    return prompt;
}

// --- HTTP API Mode (fallback) ---

std::expected<ClaudeResponse, std::string> ClaudeClient::sendViaApi(
    const std::vector<Message>& messages,
    const json& tools) const {

    httplib::SSLClient client("api.anthropic.com", 443);
    client.set_read_timeout(120);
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
            std::string("HTTP request failed (connection error)"));
    }

    if (res->status != 200) {
        return std::unexpected(
            "API error " + std::to_string(res->status) + ": " + res->body);
    }

    return parseApiResponse(res->body);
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
        msgs.push_back({{"role", msg.role}, {"content", msg.content}});
    }
    body["messages"] = msgs;

    if (!tools.empty()) {
        body["tools"] = tools;
    }

    return body;
}

std::expected<ClaudeResponse, std::string> ClaudeClient::parseApiResponse(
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
