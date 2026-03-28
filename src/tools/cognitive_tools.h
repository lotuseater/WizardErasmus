#pragma once

#include "ai/tool_registry.h"
#include "security/governor.h"
#include "index/cognitive_engine.h"

#include <memory>

namespace wizard::tools {

// Register cognitive tools: bayesian_confidence, update_evidence,
// resolve_hypothesis, multi_hypothesis, record_procedure, recall_procedure,
// detect_impasse, resolve_impasse, calibration_stats
void registerCognitiveTools(
    ai::ToolRegistry& registry,
    std::shared_ptr<security::Governor> governor,
    std::shared_ptr<index::CognitiveEngine> engine);

} // namespace wizard::tools
