#pragma once

#include <nlohmann/json.hpp>

namespace team_app {

nlohmann::json mergeConsoleSnapshotForUi(const nlohmann::json& incoming,
                                        const nlohmann::json& previous);

}  // namespace team_app
