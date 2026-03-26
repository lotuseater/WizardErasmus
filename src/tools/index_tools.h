#pragma once

#include "ai/tool_registry.h"
#include "security/governor.h"
#include "index/knowledge_base.h"

#include <memory>

namespace wizard::tools {

// Register knowledge base tools: index_project, search_symbols,
// query_includes, smart_context
void registerIndexTools(
    ai::ToolRegistry& registry,
    std::shared_ptr<security::Governor> governor,
    std::shared_ptr<index::KnowledgeBase> kb);

} // namespace wizard::tools
