#pragma once

#include "ai/tool_registry.h"
#include "security/governor.h"

#include <memory>
#include <vector>

namespace wizard::tools {

// Register all filesystem tools into the registry
void registerFilesystemTools(
    ai::ToolRegistry& registry,
    std::shared_ptr<security::Governor> governor);

} // namespace wizard::tools
