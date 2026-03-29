#pragma once

#include <span>
#include <string_view>

namespace wizard::tools {

std::span<const std::string_view> codexApprovedToolNames();
bool isCodexApprovedTool(std::string_view tool_name);

} // namespace wizard::tools
