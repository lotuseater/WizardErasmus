#pragma once

#include "runtime_api.h"

namespace team_app::runtime {

[[nodiscard]] std::unique_ptr<Host> createRuntimeHost(::AgentManager& manager);

} // namespace team_app::runtime
