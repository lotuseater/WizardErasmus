#pragma once

#include "index/knowledge_base.h"

#include <memory>

namespace wizard::index {

// Populate the knowledge base with essential patterns, techniques, and principles
// from foundational software engineering books. Only runs if the "seeded" meta key
// is not set — safe to call on every startup.
void seedKnowledgeBase(KnowledgeBase& kb);

} // namespace wizard::index
