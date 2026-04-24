#pragma once

#include "team_workflow_delegate.h"

#include <nlohmann/json.hpp>

#include <sstream>
#include <string>
#include <vector>

namespace team_app {

inline WorkflowDelegate::ManagedTerminalSnapshot managedTerminalSnapshotForAgent(
    const nlohmann::json& managed,
    const std::string& agent_id) {
    WorkflowDelegate::ManagedTerminalSnapshot snapshot;
    if (agent_id.empty() || !managed.is_array()) {
        return snapshot;
    }
    for (const auto& entry : managed) {
        if (!entry.is_object() || entry.value("agent_id", std::string{}) != agent_id) {
            continue;
        }
        snapshot.present = true;
        snapshot.managed_session_id = entry.value("managed_session_id", std::string{});
        snapshot.provider = entry.value("provider", std::string{});
        snapshot.semantic_state = entry.value("semantic_state", std::string{});
        snapshot.state = entry.value("state", std::string{});
        snapshot.last_text_source = entry.value("last_text_source", std::string{});
        snapshot.last_delivery_mode = entry.value("last_delivery_mode", std::string{});
        snapshot.last_no_focus_failure = entry.value("last_no_focus_failure", std::string{});
        break;
    }
    return snapshot;
}

inline bool managedTerminalIsPromptBlocked(
    const WorkflowDelegate::ManagedTerminalSnapshot& snapshot) {
    return snapshot.present &&
           (snapshot.semantic_state == "trust_prompt" ||
            snapshot.semantic_state == "sandbox_setup" ||
            snapshot.semantic_state == "permissions_prompt" ||
            snapshot.semantic_state == "generic_question");
}

inline bool managedTerminalIsPlanMode(
    const WorkflowDelegate::ManagedTerminalSnapshot& snapshot) {
    return snapshot.present && snapshot.semantic_state == "plan_mode";
}

inline bool managedTerminalNeedsRecoveryAttention(
    const WorkflowDelegate::ManagedTerminalSnapshot& snapshot) {
    return managedTerminalIsPromptBlocked(snapshot) ||
           managedTerminalIsPlanMode(snapshot) ||
           (snapshot.present && !snapshot.last_no_focus_failure.empty());
}

inline bool managedTerminalTrustRecoveryEligible(
    const WorkflowDelegate::ManagedTerminalSnapshot& snapshot) {
    return snapshot.present && snapshot.semantic_state == "trust_prompt";
}

inline std::string managedTerminalReasonText(
    const WorkflowDelegate::ManagedTerminalSnapshot& snapshot) {
    const std::string provider = snapshot.provider.empty() ? "agent" : snapshot.provider;
    const std::string provider_label =
        provider == "codex" ? "Codex" : (provider == "claude" ? "Claude" : provider);
    if (snapshot.semantic_state == "trust_prompt") {
        return "waiting at " + provider_label + " trust prompt";
    }
    if (snapshot.semantic_state == "sandbox_setup") {
        return "waiting at " + provider_label + " sandbox setup prompt";
    }
    if (snapshot.semantic_state == "permissions_prompt") {
        return "waiting at " + provider_label + " permissions prompt";
    }
    if (snapshot.semantic_state == "generic_question") {
        return "awaiting " + provider_label + " terminal question/approval";
    }
    if (snapshot.semantic_state == "plan_mode") {
        return "stuck in " + provider_label + " plan mode";
    }
    return {};
}

inline nlohmann::json managedTerminalJson(
    const WorkflowDelegate::ManagedTerminalSnapshot& snapshot) {
    return nlohmann::json{
        {"present", snapshot.present},
        {"managed_session_id", snapshot.managed_session_id},
        {"provider", snapshot.provider},
        {"semantic_state", snapshot.semantic_state},
        {"state", snapshot.state},
        {"last_text_source", snapshot.last_text_source},
        {"last_delivery_mode", snapshot.last_delivery_mode},
        {"last_no_focus_failure", snapshot.last_no_focus_failure},
        {"needs_recovery_attention", managedTerminalNeedsRecoveryAttention(snapshot)},
        {"reason", managedTerminalReasonText(snapshot)},
    };
}

inline nlohmann::json buildManagedTerminalByAgent(
    const nlohmann::json& managed,
    const std::vector<std::string>& agent_ids) {
    nlohmann::json normalized = nlohmann::json::object();
    for (const auto& agent_id : agent_ids) {
        if (agent_id.empty() || normalized.contains(agent_id)) {
            continue;
        }
        normalized[agent_id] = managedTerminalJson(
            managedTerminalSnapshotForAgent(managed, agent_id));
    }
    return normalized;
}

inline std::vector<std::string> managedTerminalPromptLines(
    const WorkflowDelegate::ManagedTerminalSnapshot& snapshot) {
    if (!snapshot.present) {
        return {};
    }
    std::vector<std::string> lines;
    lines.push_back("managed_terminal_provider: " +
                    (snapshot.provider.empty() ? std::string("unknown") : snapshot.provider));
    lines.push_back("managed_terminal_state: " +
                    (snapshot.semantic_state.empty() ? std::string("unknown")
                                                     : snapshot.semantic_state));
    lines.push_back(std::string("managed_terminal_attention: ") +
                    (managedTerminalNeedsRecoveryAttention(snapshot) ? "yes" : "no"));
    if (!snapshot.state.empty()) {
        lines.push_back("managed_terminal_runtime_state: " + snapshot.state);
    }
    if (!snapshot.last_text_source.empty()) {
        lines.push_back("managed_terminal_text_source: " + snapshot.last_text_source);
    }
    if (const std::string reason = managedTerminalReasonText(snapshot); !reason.empty()) {
        lines.push_back("managed_terminal_reason: " + reason);
    }
    if (!snapshot.last_no_focus_failure.empty()) {
        lines.push_back("managed_terminal_delivery_issue: " + snapshot.last_no_focus_failure);
    }
    return lines;
}

inline std::string managedTerminalUiHint(
    const WorkflowDelegate::ManagedTerminalSnapshot& snapshot) {
    if (!snapshot.present) {
        return {};
    }
    std::ostringstream out;
    out << "terminal: "
        << (snapshot.provider.empty() ? std::string("agent") : snapshot.provider);
    if (!snapshot.semantic_state.empty()) {
        out << " " << snapshot.semantic_state;
    }
    if (const std::string reason = managedTerminalReasonText(snapshot); !reason.empty()) {
        out << " (" << reason << ")";
    }
    if (!snapshot.last_no_focus_failure.empty()) {
        out << "; delivery issue=" << snapshot.last_no_focus_failure;
    }
    return out.str();
}

} // namespace team_app
