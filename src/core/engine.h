#pragma once

#include "core/config.h"
#include "core/session.h"
#include "ai/claude_client.h"
#include "ai/tool_registry.h"
#include "ai/conversation.h"
#include "security/governor.h"
#include "automation/bridge.h"

#include <memory>
#include <string>

namespace wizard::core {

class Engine {
public:
    explicit Engine(const AppConfig& config);

    // Process a user message and return the assistant's response
    std::string processMessage(const std::string& user_message);

    // Get current session info
    const Session& session() const { return session_; }

    // Access components
    ai::ToolRegistry& toolRegistry() { return tool_registry_; }
    const ai::ToolRegistry& toolRegistry() const { return tool_registry_; }

private:
    // Handle tool use in Claude's response (may loop for multi-step)
    std::string handleToolLoop(const ai::ClaudeResponse& response);

    AppConfig config_;
    Session session_;

    std::unique_ptr<ai::ClaudeClient> claude_;
    ai::ToolRegistry tool_registry_;
    ai::Conversation conversation_;

    std::shared_ptr<security::Allowlist> allowlist_;
    std::shared_ptr<security::AuditLog> audit_log_;
    std::shared_ptr<security::Governor> governor_;
    std::shared_ptr<automation::AutomationBridge> bridge_;

    static constexpr int kMaxToolLoops = 10;
};

} // namespace wizard::core
