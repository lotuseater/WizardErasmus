#pragma once

#include "ai/tool_registry.h"
#include "security/governor.h"
#include "index/htn_planner.h"

#include <memory>

namespace wizard::tools {

// Register HTN planning tools: htn_plan, htn_register_method,
// htn_check_preconditions, htn_execute_step, htn_verify_plan
void registerHtnTools(
    ai::ToolRegistry& registry,
    std::shared_ptr<security::Governor> governor,
    std::shared_ptr<index::HtnPlanner> planner);

} // namespace wizard::tools
