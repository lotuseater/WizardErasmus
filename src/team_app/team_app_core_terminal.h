#pragma once

#include "managed_terminal_semantics.h"

#include <map>
#include <sstream>
#include <string>
#include <utility>
#include <vector>

namespace team_app {

inline const TerminalControlAction* findTerminalControlAction(
    const std::map<std::string, TerminalControlAction>& actions,
    const std::string& agent_id) {
    if (const auto it = actions.find(agent_id); it != actions.end()) {
        return &it->second;
    }
    return nullptr;
}

inline void recordTerminalControlAction(
    std::map<std::string, TerminalControlAction>& actions,
    const std::string& agent_id,
    const std::string& actor,
    const std::string& text,
    const std::string& result,
    const WorkflowDelegate::ManagedTerminalSnapshot& snapshot,
    unsigned long long tick_ms) {
    if (agent_id.empty()) {
        return;
    }
    actions[agent_id] = TerminalControlAction{
        .actor = actor.empty() ? "operator" : actor,
        .mode = snapshot.terminal_control_mode,
        .text = text,
        .result = result,
        .tick_ms = tick_ms,
    };
}

template <typename Resolver>
inline nlohmann::json buildManagedTerminalByAgentPayload(
    const std::vector<std::string>& agent_ids,
    const nlohmann::json& managed,
    Resolver&& resolve_snapshot,
    const std::map<std::string, TerminalControlAction>& actions) {
    nlohmann::json payload = buildManagedTerminalByAgent(managed, agent_ids);
    for (const auto& agent_id : agent_ids) {
        overwriteManagedTerminalByAgentEntry(payload, agent_id, resolve_snapshot(agent_id));
    }
    attachManagedTerminalActions(payload, actions);
    return payload;
}

template <typename Resolver>
inline void appendManagedTerminalPromptBlock(
    std::ostringstream& prompt,
    const std::string& agent_id,
    Resolver&& resolve_snapshot,
    const std::map<std::string, TerminalControlAction>& actions) {
    const WorkflowDelegate::ManagedTerminalSnapshot snapshot = resolve_snapshot(agent_id);
    const TerminalControlAction* action = findTerminalControlAction(actions, agent_id);
    for (const auto& line : managedTerminalPromptLines(snapshot, action)) {
        prompt << line << "\n";
    }
}

}  // namespace team_app
