#include "console_snapshot_merge.h"

#include <algorithm>
#include <array>
#include <string_view>

namespace team_app {

namespace {

bool usesReplaceSemantics(std::string_view key) {
    static constexpr std::array<std::string_view, 18> kReplaceKeys = {
        "agent_status_by_agent",
        "agent_status_reason_by_agent",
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
    return merged;
}

}  // namespace team_app
