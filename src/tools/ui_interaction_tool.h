#pragma once

#include "ai/tool_registry.h"
#include "security/governor.h"
#include "automation/bridge.h"

#include <memory>

namespace wizard::tools {

void registerUiInteractionTools(
    ai::ToolRegistry& registry,
    std::shared_ptr<security::Governor> governor,
    std::shared_ptr<automation::AutomationBridge> bridge);

} // namespace wizard::tools
