#pragma once

#include "runtime_api.h"

#include <nlohmann/json.hpp>

#include <functional>
#include <string_view>
#include <vector>

namespace team_app {

using ManagedTerminalAgentResolver =
    std::function<std::string(std::string_view session_id)>;

[[nodiscard]] nlohmann::json buildManagedTerminalSnapshot(
    const std::vector<runtime::SessionSnapshot>& sessions);

[[nodiscard]] nlohmann::json buildManagedTerminalSnapshot(
    const std::vector<runtime::SessionSnapshot>& sessions,
    ManagedTerminalAgentResolver resolve_agent_id);

} // namespace team_app
