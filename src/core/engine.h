#pragma once

#include "core/config.h"
#include "core/session.h"
#include "ai/claude_client.h"
#include "ai/tool_registry.h"
#include "ai/conversation.h"
#include "security/governor.h"
#include "automation/bridge.h"
#include "index/knowledge_base.h"
#include "index/cognitive_engine.h"
#include "index/htn_planner.h"

#include <memory>
#include <string>
#include <functional>
#include <mutex>
#include <unordered_map>

namespace wizard::core {

// Callback for tool execution events (called from background thread)
struct ToolEvent {
    std::string tool_name;
    std::string target;
    std::string verdict;    // "ALLOW", "DENY", "ASK_USER"
    std::string reason;
    std::string result;     // tool output (truncated)
    bool success = false;
};

using ToolEventCallback = std::function<void(const ToolEvent&)>;

// Callback for user approval requests (returns true=approve, false=deny)
// Called from background thread — GUI must post to UI thread and wait.
using UserApprovalCallback = std::function<bool(const std::string& tool_name,
                                                 const std::string& target,
                                                 const std::string& reason)>;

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

    // Add an observer for tool execution events (thread-safe, supports multiple)
    int addToolEventListener(ToolEventCallback cb);
    void removeToolEventListener(int id);

    // Legacy single-callback setter (for backwards compat — sets listener id 0)
    void setToolEventCallback(ToolEventCallback cb);

    // Set callback for user approval prompts (AskUser verdicts)
    void setUserApprovalCallback(UserApprovalCallback cb) {
        user_approval_cb_ = std::move(cb);
    }

    // When true, ALL tool calls require user approval (for remote MagicHat clients)
    void setRequireAllApprovals(bool require) { require_all_approvals_ = require; }

    // Access the audit log path for GUI display
    std::string auditLogPath() const { return config_.audit.path; }

    // Access governor for direct approval checks
    std::shared_ptr<security::Governor> governor() { return governor_; }

private:
    // Handle tool use in Claude's response (may loop for multi-step)
    std::string handleToolLoop(const ai::ClaudeResponse& response);

    void emitToolEvent(const ToolEvent& event);

    AppConfig config_;
    Session session_;

    std::unique_ptr<ai::ClaudeClient> claude_;
    ai::ToolRegistry tool_registry_;
    ai::Conversation conversation_;

    std::shared_ptr<security::Allowlist> allowlist_;
    std::shared_ptr<security::AuditLog> audit_log_;
    std::shared_ptr<security::Governor> governor_;
    std::shared_ptr<automation::AutomationBridge> bridge_;
    std::shared_ptr<index::KnowledgeBase> knowledge_base_;
    std::shared_ptr<index::CognitiveEngine> cognitive_engine_;
    std::shared_ptr<index::HtnPlanner> htn_planner_;

    std::mutex listeners_mutex_;
    std::unordered_map<int, ToolEventCallback> tool_listeners_;
    int next_listener_id_ = 1;

    UserApprovalCallback user_approval_cb_;
    bool require_all_approvals_ = false;

    static constexpr int kMaxToolLoops = 10;
};

} // namespace wizard::core
