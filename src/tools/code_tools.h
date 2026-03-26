#pragma once

#include "ai/tool_registry.h"
#include "security/governor.h"

#include <memory>

namespace wizard::tools {

// Register code-centric tools: search, find, edit, tree
void registerCodeTools(
    ai::ToolRegistry& registry,
    std::shared_ptr<security::Governor> governor);

} // namespace wizard::tools
