#pragma once

#include "runtime_api.h"

#include <nlohmann/json.hpp>

#include <vector>

namespace team_app {

[[nodiscard]] nlohmann::json buildManagedTerminalSnapshot(
    const std::vector<runtime::SessionSnapshot>& sessions);

} // namespace team_app
