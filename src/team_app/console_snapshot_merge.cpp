#include "console_snapshot_merge.h"

#include <algorithm>
#include <array>
#include <string_view>

namespace team_app {

namespace {

bool usesReplaceSemantics(std::string_view key) {
    static constexpr std::array<std::string_view, 19> kReplaceKeys = {
        "agent_status_by_agent",
        "agent_status_reason_by_agent",
        "managed_terminal_by_agent",
        "agent_approval_state_by_agent",
        "active_provider_by_agent",
        "recent_restore_sessions",
        "restore_refs",
        "task_state",
        "health",
        "result_summary",
        "tree_agents",
        "tree_children_by_agent",
        "desired_launch_profile_by_agent",
        "session_launch_profile_by_agent",
        "selected_agent",
        "selected_terminal_id",
        "terminal_show_low_signal",
        "inspection_state",
        "pending_resume_agents",
    };
    return std::find(kReplaceKeys.begin(), kReplaceKeys.end(), key) !=
           kReplaceKeys.end();
}

bool hasActiveAgentStates(const nlohmann::json& snapshot) {
    if (!snapshot.is_object()) {
        return false;
    }
    const nlohmann::json* statuses = nullptr;
    if (const auto it = snapshot.find("agent_status_by_agent");
        it != snapshot.end() && it->is_object()) {
        statuses = &(*it);
    }
    if (statuses == nullptr) {
        return false;
    }
    static constexpr std::array<std::string_view, 8> kActiveStates = {
        "planning",
        "reviewing",
        "working",
        "awaiting_review",
        "supervising",
        "synthesizing",
        "validation",
        "validating",
    };
    for (auto it = statuses->begin(); it != statuses->end(); ++it) {
        if (!it.value().is_string()) {
            continue;
        }
        const std::string state = it.value().get<std::string>();
        if (std::find(kActiveStates.begin(), kActiveStates.end(), state) !=
            kActiveStates.end()) {
            return true;
        }
    }
    return false;
}

bool hasNonEmptyTree(const nlohmann::json& snapshot) {
    if (!snapshot.is_object()) {
        return false;
    }
    const auto it = snapshot.find("tree_agents");
    return it != snapshot.end() && it->is_array() && !it->empty();
}

bool isEmptyStringField(const nlohmann::json& snapshot, std::string_view key) {
    const auto it = snapshot.find(std::string(key));
    return it != snapshot.end() && it->is_string() && it->get<std::string>().empty();
}

bool isIncoherentActiveRegression(const nlohmann::json& incoming,
                                  const nlohmann::json& previous) {
    if (!incoming.is_object() || !previous.is_object()) {
        return false;
    }
    const bool looksActiveNow = hasActiveAgentStates(incoming) || hasNonEmptyTree(incoming);
    if (!looksActiveNow) {
        return false;
    }
    const bool hadPriorSessionIdentity =
        (previous.contains("phase") && previous["phase"].is_string() &&
         !previous["phase"].get<std::string>().empty()) ||
        (previous.contains("task") && previous["task"].is_string() &&
         !previous["task"].get<std::string>().empty()) ||
        (previous.contains("session_title") && previous["session_title"].is_string() &&
         !previous["session_title"].get<std::string>().empty());
    if (!hadPriorSessionIdentity) {
        return false;
    }
    const bool phaseRegressedToIdle =
        incoming.value("phase", std::string{}) == "idle";
    const bool taskCleared = isEmptyStringField(incoming, "task");
    const bool titleCleared = isEmptyStringField(incoming, "session_title");
    return phaseRegressedToIdle || taskCleared || titleCleared;
}

void preservePriorField(const nlohmann::json& previous,
                        nlohmann::json& merged,
                        std::string_view key) {
    if (!previous.contains(std::string(key))) {
        return;
    }
    merged[std::string(key)] = previous.at(std::string(key));
}

}  // namespace

nlohmann::json mergeConsoleSnapshotForUi(const nlohmann::json& incoming,
                                        const nlohmann::json& previous) {
    if (!incoming.is_object()) {
        return previous.is_object() ? previous : nlohmann::json::object();
    }

    nlohmann::json merged = incoming;
    if (!previous.is_object()) {
        return merged;
    }

    for (auto it = previous.begin(); it != previous.end(); ++it) {
        if (usesReplaceSemantics(it.key())) {
            continue;
        }
        if (!merged.contains(it.key())) {
            merged[it.key()] = it.value();
        }
    }
    if (isIncoherentActiveRegression(incoming, previous)) {
        preservePriorField(previous, merged, "phase");
        preservePriorField(previous, merged, "task");
        preservePriorField(previous, merged, "session_title");
        preservePriorField(previous, merged, "session_id");
        preservePriorField(previous, merged, "project_path");
    }
    return merged;
}

}  // namespace team_app
