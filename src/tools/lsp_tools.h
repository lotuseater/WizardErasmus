#pragma once

#include "ai/tool_registry.h"
#include "security/governor.h"
#include "lsp/lsp_client.h"

#include <memory>

namespace wizard::tools {

// Register LSP-powered tools: go_to_definition, find_references,
// get_hover, get_diagnostics, workspace_symbols
// Requires clangd and/or pyright-langserver installed on the system.
void registerLspTools(
    ai::ToolRegistry& registry,
    std::shared_ptr<security::Governor> governor);

} // namespace wizard::tools
