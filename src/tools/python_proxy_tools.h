#pragma once

#include "ai/tool_registry.h"
#include "security/governor.h"

#include <memory>
#include <string_view>

namespace wizard::tools {

bool isPythonProxyToolAllowed(std::string_view tool_name);

void registerPythonProxyTools(
    ai::ToolRegistry& registry,
    std::shared_ptr<security::Governor> governor,
    const std::string& python_executable);

} // namespace wizard::tools
