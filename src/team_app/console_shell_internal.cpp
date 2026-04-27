#include "console_shell_internal.h"

#include "launch_profile_utils.h"
#include "team_types_helpers.h"

namespace team_app_internal {

std::size_t visiblePrimaryWorkerCountFromTree(const nlohmann::json& tree_agents) {
    if (!tree_agents.is_array()) {
        return 0;
    }
    for (const auto& root : tree_agents) {
        if (!root.is_object() || root.value("id", std::string{}) != "erasmus") {
            continue;
        }
        const auto children_it = root.find("children");
        if (children_it == root.end() || !children_it->is_array()) {
            continue;
        }
        std::size_t count = 0;
        for (const auto& child : *children_it) {
            if (child.is_object() && team_app::isPrimaryWorkerId(child.value("id", std::string{}))) {
                ++count;
            }
        }
        if (count > 0) {
            return count;
        }
    }
    return 0;
}

std::size_t visibleCompletedWorkerCountFromStatuses(const nlohmann::json& statuses) {
    if (!statuses.is_object()) {
        return 0;
    }
    std::size_t count = 0;
    for (auto it = statuses.begin(); it != statuses.end(); ++it) {
        if (!team_app::isPrimaryWorkerId(it.key()) || !it.value().is_string()) {
            continue;
        }
        const std::string status = team_app::trimCopy(it.value().get<std::string>());
        if (status == "done" || status == "complete") {
            ++count;
        }
    }
    return count;
}

std::string providerNameForAgent(const std::string& agent_id, const LaunchProfile& profile) {
    (void)agent_id;
    return team_app::launchPresetNamePortable(profile.preset);
}

} // namespace team_app_internal
