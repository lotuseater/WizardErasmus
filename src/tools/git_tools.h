#pragma once

#include "ai/tool_registry.h"
#include "security/governor.h"

#include <memory>

namespace wizard::tools {

// Register git-related tools: status, diff, log, commit, branch
void registerGitTools(
    ai::ToolRegistry& registry,
    std::shared_ptr<security::Governor> governor);

} // namespace wizard::tools
