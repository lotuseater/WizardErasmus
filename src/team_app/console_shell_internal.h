#pragma once

// Declarations of helpers shared between console_shell.cpp and
// console_shell_snapshots.cpp. Definitions live in
// console_shell_internal.cpp so consumers don't pull in the helpers'
// transitive includes (launch_profile_utils, team_types_helpers).

#include "launch_profile.h"

#include <nlohmann/json.hpp>

#include <cstddef>
#include <string>

namespace team_app_internal {

std::size_t visiblePrimaryWorkerCountFromTree(const nlohmann::json& tree_agents);

std::size_t visibleCompletedWorkerCountFromStatuses(const nlohmann::json& statuses);

std::string providerNameForAgent(const std::string& agent_id, const LaunchProfile& profile);

} // namespace team_app_internal
