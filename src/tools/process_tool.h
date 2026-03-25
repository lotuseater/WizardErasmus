#pragma once

#include "ai/tool_registry.h"
#include "security/governor.h"

#include <memory>

namespace wizard::tools {

void registerProcessTools(
    ai::ToolRegistry& registry,
    std::shared_ptr<security::Governor> governor);

} // namespace wizard::tools
