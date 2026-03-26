#pragma once

#include "ai/tool_registry.h"
#include "security/governor.h"

#include <memory>

namespace wizard::tools {

// Register code analysis tools: index symbols, analyze dependencies,
// parse build errors, suggest context
void registerAnalysisTools(
    ai::ToolRegistry& registry,
    std::shared_ptr<security::Governor> governor);

} // namespace wizard::tools
