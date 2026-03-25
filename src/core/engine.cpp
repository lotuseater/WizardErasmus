#include "core/engine.h"
#include "automation/dab_subprocess.h"
#include "tools/filesystem_tool.h"
#include "tools/screenshot_tool.h"
#include "tools/ui_interaction_tool.h"
#include "tools/process_tool.h"

#include <spdlog/spdlog.h>
#include <format>

namespace wizard::core {

Engine::Engine(const AppConfig& config)
    : config_(config)
    , session_(Session::create())
    , conversation_(100) {

    spdlog::info("Initializing Wizard Erasmus engine (session: {})", session_.id);

    // Set up security
    allowlist_ = std::make_shared<security::Allowlist>();
    for (const auto& ws : config_.workspaces) {
        allowlist_->addWorkspace(ws);
    }
    for (const auto& app : config_.allowed_apps) {
        allowlist_->addAllowedApp(app);
    }
    for (const auto& domain : config_.allowed_domains) {
        allowlist_->addAllowedDomain(domain);
    }
    for (const auto& cmd : config_.allowed_commands) {
        allowlist_->addAllowedCommand(cmd);
    }

    audit_log_ = std::make_shared<security::AuditLog>(config_.audit.path);
    governor_ = std::make_shared<security::Governor>(allowlist_, audit_log_);

    // Set up automation bridge
    bridge_ = std::make_shared<automation::DabSubprocess>(
        config_.dab.python,
        config_.dab.script);

    // Register tools
    tools::registerFilesystemTools(tool_registry_, governor_);
    tools::registerScreenshotTools(tool_registry_, governor_, bridge_);
    tools::registerUiInteractionTools(tool_registry_, governor_, bridge_);
    tools::registerProcessTools(tool_registry_, governor_);

    spdlog::info("Registered {} tools", tool_registry_.size());

    // Set up Claude client — prefer CLI mode (uses existing Claude Code subscription)
    std::string api_key;
    bool use_cli = true;

    // Only use API mode if ANTHROPIC_API_KEY env var is explicitly set
    // (not the OAuth fallback from Claude Code credentials)
    const char* env_key = std::getenv("ANTHROPIC_API_KEY");
    if (env_key && std::string(env_key).size() > 10 &&
        std::string(env_key).find("not-set") == std::string::npos) {
        api_key = env_key;
        use_cli = false;
        spdlog::info("Using Anthropic API with ANTHROPIC_API_KEY env var");
    } else {
        spdlog::info("Using Claude CLI subprocess (no API key needed)");
    }

    claude_ = std::make_unique<ai::ClaudeClient>(ai::ClaudeConfig{
        .api_key = api_key,
        .model = config_.anthropic.model,
        .max_tokens = config_.anthropic.max_tokens,
        .system_prompt =
            "You are Wizard Erasmus, a secure AI assistant specialized in coding tasks. "
            "You can browse files, read code, take screenshots, interact with IDE windows, "
            "and run build/test commands. You operate under strict security policies:\n"
            "- You CANNOT access email, social messaging apps, or password managers.\n"
            "- You CANNOT make purchases or interact with payment forms.\n"
            "- You CAN ONLY interact with approved applications (IDEs, terminals, browsers on dev sites).\n"
            "- You CAN ONLY access files within configured workspace directories.\n"
            "- All your actions are logged in an audit trail.\n\n"
            "Be helpful, precise, and security-conscious. When a tool call is denied, "
            "explain to the user what happened and suggest alternatives.",
        .claude_cli = "claude",
        .use_cli = use_cli
    });
}

std::string Engine::processMessage(const std::string& user_message) {
    session_.touch();
    session_.message_count++;

    conversation_.addUserMessage(user_message);

    auto tools_json = tool_registry_.toClaudeToolsJson();
    auto response = claude_->sendMessages(conversation_.messages(), tools_json);

    if (!response) {
        return "Error communicating with Claude: " + response.error();
    }

    session_.tokens_used += response->input_tokens + response->output_tokens;

    // If Claude wants to use tools, enter the tool loop
    if (response->stop_reason == ai::StopReason::ToolUse) {
        return handleToolLoop(*response);
    }

    // Otherwise, return the text response
    std::string text;
    for (const auto& block : response->text_blocks) {
        text += block.text;
    }

    // Store assistant response in conversation
    nlohmann::json content = nlohmann::json::array();
    for (const auto& block : response->text_blocks) {
        content.push_back({{"type", "text"}, {"text", block.text}});
    }
    conversation_.addAssistantMessage(content);

    return text;
}

std::string Engine::handleToolLoop(const ai::ClaudeResponse& response) {
    auto current = response;
    int loops = 0;

    while (current.stop_reason == ai::StopReason::ToolUse && loops < kMaxToolLoops) {
        loops++;
        session_.tool_calls += static_cast<int>(current.tool_use_blocks.size());

        // Store assistant's response (including tool_use blocks) in conversation
        nlohmann::json assistant_content = nlohmann::json::array();
        for (const auto& tb : current.text_blocks) {
            assistant_content.push_back({{"type", "text"}, {"text", tb.text}});
        }
        for (const auto& tu : current.tool_use_blocks) {
            assistant_content.push_back({
                {"type", "tool_use"},
                {"id", tu.id},
                {"name", tu.name},
                {"input", tu.input}
            });
        }
        conversation_.addAssistantMessage(assistant_content);

        // Execute each tool call
        nlohmann::json tool_results = nlohmann::json::array();
        for (const auto& tu : current.tool_use_blocks) {
            spdlog::info("Tool call: {} ({})", tu.name, tu.id);

            auto result = tool_registry_.execute(tu.name, tu.input);
            std::string result_text;
            if (result) {
                result_text = result->content;
                if (!result->structured_data.is_null()) {
                    result_text += "\n" + result->structured_data.dump(2);
                }
            } else {
                result_text = "Tool error: " + result.error();
            }

            tool_results.push_back({
                {"type", "tool_result"},
                {"tool_use_id", tu.id},
                {"content", result_text}
            });
        }

        // Add tool results as user message
        conversation_.messages().push_back(ai::Message{
            .role = "user",
            .content = tool_results
        });

        // Send back to Claude
        auto tools_json = tool_registry_.toClaudeToolsJson();
        auto next = claude_->sendMessages(conversation_.messages(), tools_json);

        if (!next) {
            return "Error in tool loop: " + next.error();
        }

        session_.tokens_used += next->input_tokens + next->output_tokens;
        current = *next;
    }

    // Collect final text response
    std::string text;
    for (const auto& block : current.text_blocks) {
        text += block.text;
    }

    // Store final assistant response
    nlohmann::json content = nlohmann::json::array();
    for (const auto& block : current.text_blocks) {
        content.push_back({{"type", "text"}, {"text", block.text}});
    }
    conversation_.addAssistantMessage(content);

    if (loops >= kMaxToolLoops) {
        text += "\n[Warning: reached maximum tool call limit]";
    }

    return text;
}

} // namespace wizard::core
