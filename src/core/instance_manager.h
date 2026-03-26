#pragma once

#include "core/config.h"
#include "automation/bridge.h"
#include "security/audit_log.h"

#include <nlohmann/json.hpp>
#include <sqlite3.h>

#include <atomic>
#include <chrono>
#include <functional>
#include <memory>
#include <mutex>
#include <string>
#include <thread>
#include <unordered_map>
#include <vector>

namespace wizard::core {

enum class InstanceState {
    Starting,
    Idle,
    Working,
    WaitingInput,
    Completed,
    Error,
    Stopped
};

std::string instanceStateToString(InstanceState state);
InstanceState instanceStateFromString(const std::string& s);

struct ClaudeInstance {
    std::string id;
    std::string project_path;
    std::string project_name;
    int vscode_hwnd = 0;
    InstanceState state = InstanceState::Starting;
    std::string current_task;
    std::string last_output;
    std::string screenshot_path;  // Path to latest terminal screenshot
    std::chrono::system_clock::time_point created_at;
    std::chrono::system_clock::time_point last_checked;

    nlohmann::json toJson() const;
};

// Callback for instance state changes (pushed to MagicHat clients)
using InstanceStateCallback = std::function<void(const ClaudeInstance&)>;

// InstanceConfig is defined in config.h

class InstanceManager {
public:
    InstanceManager(InstanceConfig config,
                    std::shared_ptr<automation::AutomationBridge> bridge,
                    std::shared_ptr<security::AuditLog> audit_log,
                    const std::string& dab_vscode_script = "");

    ~InstanceManager();

    // Instance lifecycle
    std::string createInstance(const std::string& project_path,
                               const std::string& initial_instruction = "");
    bool stopInstance(const std::string& instance_id);
    bool sendInstruction(const std::string& instance_id,
                         const std::string& instruction);

    // Discovery
    std::vector<ClaudeInstance> listInstances() const;
    std::optional<ClaudeInstance> getInstance(const std::string& id) const;
    void discoverExistingInstances();

    // Monitoring
    void startPolling();
    void stopPolling();
    void pollInstance(const std::string& id);
    void pollAll();

    // MagicHat message handling
    void queueIncomingMessage(const std::string& content,
                              const std::string& target_instance_id = "");
    nlohmann::json getOutgoingMessages();

    // State change notifications
    int addStateChangeListener(InstanceStateCallback cb);
    void removeStateChangeListener(int id);

    // Shared DB sync
    void syncToDb();
    void processDbQueue();

    // Find the wizard instance (the always-on orchestrator)
    std::optional<ClaudeInstance> wizardInstance() const;

    // Type message into a specific instance's terminal via DAB
    bool typeIntoTerminal(int hwnd, const std::string& text);

    // Instance control: change settings via Claude Code slash commands
    bool setInstanceEffort(const std::string& instance_id, const std::string& level); // "low"/"medium"/"high"/"max"
    bool setInstanceModel(const std::string& instance_id, const std::string& model);  // "opus"/"sonnet"/"haiku"
    bool setInstancePermissionMode(const std::string& instance_id, const std::string& mode); // "default"/"plan"/"bypass"

private:
    InstanceState inferStateFromOcr(const std::string& ocr_text) const;
    std::string readTerminalOutput(int hwnd);
    void emitStateChange(const ClaudeInstance& instance);

    // Run dab_vscode.py command
    nlohmann::json runDabVscode(const std::string& cmd,
                                 const std::vector<std::string>& args = {});

    InstanceConfig config_;
    std::shared_ptr<automation::AutomationBridge> bridge_;
    std::shared_ptr<security::AuditLog> audit_log_;
    std::string dab_vscode_script_;

    mutable std::mutex instances_mutex_;
    std::unordered_map<std::string, ClaudeInstance> instances_;

    // Polling thread
    std::jthread poll_thread_;
    std::atomic<bool> polling_{false};

    // State change listeners
    std::mutex listeners_mutex_;
    std::unordered_map<int, InstanceStateCallback> listeners_;
    int next_listener_id_ = 1;

    // Shared SQLite database
    sqlite3* db_ = nullptr;
    void initDb();
    void closeDb();
};

} // namespace wizard::core
