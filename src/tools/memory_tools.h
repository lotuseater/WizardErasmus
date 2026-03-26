#pragma once

#include "ai/tool_registry.h"
#include "security/governor.h"
#include "index/knowledge_base.h"

#include <memory>

namespace wizard::tools {

// Register memory/learning tools: save_lesson, recall_lessons,
// save_project_note, get_project_notes, save_knowledge, search_knowledge
void registerMemoryTools(
    ai::ToolRegistry& registry,
    std::shared_ptr<security::Governor> governor,
    std::shared_ptr<index::KnowledgeBase> kb);

} // namespace wizard::tools
