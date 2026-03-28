#include "tools/htn_tools.h"
#include "tools/tool_base.h"

#include <nlohmann/json.hpp>
#include <spdlog/spdlog.h>

#include <format>

namespace wizard::tools {

using ai::ToolResult;
using ai::json;
using index::HtnPlanner;
using index::WorldState;

namespace {

std::shared_ptr<HtnPlanner> g_htn;

// ═══════════════════════════════════════════════════════════════════════
//  HTN_PLAN — Decompose a goal into an executable plan
// ═══════════════════════════════════════════════════════════════════════

ToolResult htnPlan(const json& input) {
    if (!g_htn || !g_htn->isOpen()) return {false, "HTN planner not initialized", {}};

    auto goal = input.value("goal", "");
    if (goal.empty()) return {false, "goal is required", {}};

    // Build world state from predicates
    WorldState state;
    auto predicates = input.value("world_state", json::array());
    for (const auto& p : predicates) {
        if (p.is_string()) state.add(p.get<std::string>());
    }

    int max_depth = input.value("max_depth", 10);

    // Decompose
    auto result = g_htn->decompose(goal, state, max_depth);

    if (!result.success) {
        return {false,
                std::format("HTN decomposition failed for '{}': {}", goal, result.failure_reason),
                {{"goal", goal}, {"success", false}, {"reason", result.failure_reason}}};
    }

    // Create plan in DB
    int plan_id = g_htn->createPlan(goal, result);

    // Format output
    json steps = json::array();
    for (size_t i = 0; i < result.primitive_tasks.size(); ++i) {
        steps.push_back({
            {"step", i + 1},
            {"task", result.primitive_tasks[i]},
        });
    }

    std::string text = std::format("HTN plan for '{}' ({} steps):\n", goal, result.primitive_tasks.size());
    for (size_t i = 0; i < result.primitive_tasks.size(); ++i) {
        text += std::format("  {}. {}\n", i + 1, result.primitive_tasks[i]);
    }
    text += std::format("Methods used: {}\n", result.methods_used.size());
    for (const auto& m : result.methods_used) {
        text += std::format("  - {}\n", m);
    }

    return {true, text, {
        {"plan_id", plan_id},
        {"goal", goal},
        {"steps", steps},
        {"steps_total", result.primitive_tasks.size()},
        {"methods_used", result.methods_used},
        {"success", true},
    }};
}

// ═══════════════════════════════════════════════════════════════════════
//  HTN_REGISTER_METHOD — Learn a new decomposition method
// ═══════════════════════════════════════════════════════════════════════

ToolResult htnRegisterMethod(const json& input) {
    if (!g_htn || !g_htn->isOpen()) return {false, "HTN planner not initialized", {}};

    auto task_name = input.value("task_name", "");
    auto method_name = input.value("method_name", "");
    auto subtasks = input.value("subtasks", json::array());

    if (task_name.empty()) return {false, "task_name is required", {}};
    if (method_name.empty()) return {false, "method_name is required", {}};
    if (subtasks.empty()) return {false, "subtasks are required", {}};

    auto pre = input.value("preconditions", json::array());
    auto post = input.value("postconditions", json::array());
    double priority = input.value("priority", 5.0);
    bool is_primitive = input.value("is_primitive_task", false);

    // Register the task if it doesn't exist
    g_htn->registerTask(task_name, is_primitive,
                         input.value("domain", "general"),
                         input.value("description", ""));

    // Register subtasks as tasks (assume primitive unless explicitly compound)
    for (const auto& st : subtasks) {
        if (st.is_string()) {
            g_htn->registerTask(st.get<std::string>(), true);
        }
    }

    // Register the method
    int id = g_htn->registerMethod(
        task_name, method_name,
        pre.dump(), subtasks.dump(), post.dump(),
        priority);

    return {true,
            std::format("Registered method '{}' for task '{}' ({} subtasks, priority {:.1f})",
                        method_name, task_name, subtasks.size(), priority),
            {{"method_id", id},
             {"task_name", task_name},
             {"method_name", method_name},
             {"subtasks_count", subtasks.size()}}};
}

// ═══════════════════════════════════════════════════════════════════════
//  HTN_EXECUTE_STEP — Mark a plan step as completed
// ═══════════════════════════════════════════════════════════════════════

ToolResult htnExecuteStep(const json& input) {
    if (!g_htn || !g_htn->isOpen()) return {false, "HTN planner not initialized", {}};

    int plan_id = input.value("plan_id", 0);
    auto step_name = input.value("step_name", "");
    bool success = input.value("success", true);
    auto outcome = input.value("outcome", "");

    if (plan_id <= 0) return {false, "plan_id is required", {}};
    if (step_name.empty()) return {false, "step_name is required", {}};

    auto plan = g_htn->getPlan(plan_id);
    if (!plan) return {false, std::format("Plan #{} not found", plan_id), {}};

    if (!success) {
        g_htn->failPlan(plan_id, std::format("Step '{}' failed: {}", step_name, outcome));
        return {true,
                std::format("Plan #{} failed at step '{}'", plan_id, step_name),
                {{"plan_id", plan_id}, {"status", "failed"}, {"step", step_name}}};
    }

    index::StepResult step_result;
    step_result.success = true;
    step_result.step_name = step_name;
    step_result.outcome = outcome;

    // Parse new predicates
    for (const auto& p : input.value("new_predicates", json::array())) {
        if (p.is_string()) step_result.new_predicates.push_back(p.get<std::string>());
    }

    g_htn->advancePlan(plan_id, step_result);

    auto updated = g_htn->getPlan(plan_id);
    return {true,
            std::format("Plan #{}: step '{}' completed ({}/{}). Status: {}",
                        plan_id, step_name,
                        updated->steps_completed, updated->steps_total, updated->status),
            {{"plan_id", plan_id},
             {"steps_completed", updated->steps_completed},
             {"steps_total", updated->steps_total},
             {"status", updated->status}}};
}

// ═══════════════════════════════════════════════════════════════════════
//  HTN_CHECK_PRECONDITIONS — Verify method preconditions
// ═══════════════════════════════════════════════════════════════════════

ToolResult htnCheckPreconditions(const json& input) {
    if (!g_htn || !g_htn->isOpen()) return {false, "HTN planner not initialized", {}};

    auto method_name = input.value("method_name", "");
    if (method_name.empty()) return {false, "method_name is required", {}};

    auto method = g_htn->getMethod(method_name);
    if (!method) return {false, std::format("Method '{}' not found", method_name), {}};

    WorldState state;
    for (const auto& p : input.value("world_state", json::array())) {
        if (p.is_string()) state.add(p.get<std::string>());
    }

    bool satisfied = g_htn->checkPreconditions(*method, state);

    // Find which preconditions are missing
    json missing = json::array();
    if (!satisfied) {
        auto preconds = HtnPlanner::parseJsonArray(method->preconditions);
        for (const auto& p : preconds) {
            if (!state.holds(p)) missing.push_back(p);
        }
    }

    return {true,
            satisfied
                ? std::format("All preconditions satisfied for '{}'", method_name)
                : std::format("Missing preconditions for '{}': {}", method_name, missing.dump()),
            {{"method_name", method_name},
             {"satisfied", satisfied},
             {"missing", missing}}};
}

// ═══════════════════════════════════════════════════════════════════════
//  HTN_VERIFY_PLAN — Check if postconditions hold after plan execution
// ═══════════════════════════════════════════════════════════════════════

ToolResult htnVerifyPlan(const json& input) {
    if (!g_htn || !g_htn->isOpen()) return {false, "HTN planner not initialized", {}};

    int plan_id = input.value("plan_id", 0);
    if (plan_id <= 0) return {false, "plan_id is required", {}};

    auto plan = g_htn->getPlan(plan_id);
    if (!plan) return {false, std::format("Plan #{} not found", plan_id), {}};

    WorldState state;
    for (const auto& p : input.value("world_state", json::array())) {
        if (p.is_string()) state.add(p.get<std::string>());
    }

    // Check postconditions of all methods used
    auto methods_used = HtnPlanner::parseJsonArray(plan->methods_used);
    json results = json::array();
    bool all_satisfied = true;

    for (const auto& mname : methods_used) {
        auto method = g_htn->getMethod(mname);
        if (!method) continue;

        bool ok = g_htn->checkPostconditions(*method, state);
        results.push_back({
            {"method", mname},
            {"postconditions_met", ok},
        });

        // Record method outcome for future selection
        g_htn->recordMethodOutcome(mname, ok);

        if (!ok) all_satisfied = false;
    }

    std::string verdict = all_satisfied ? "VERIFIED" : "POSTCONDITIONS_FAILED";

    return {true,
            std::format("Plan #{} verification: {} ({} methods checked)",
                        plan_id, verdict, methods_used.size()),
            {{"plan_id", plan_id},
             {"verified", all_satisfied},
             {"methods_checked", results}}};
}

// ═══════════════════════════════════════════════════════════════════════
//  HTN_LIST_METHODS — Show available methods for a task
// ═══════════════════════════════════════════════════════════════════════

ToolResult htnListMethods(const json& input) {
    if (!g_htn || !g_htn->isOpen()) return {false, "HTN planner not initialized", {}};

    auto task_name = input.value("task_name", "");
    if (task_name.empty()) return {false, "task_name is required", {}};

    auto methods = g_htn->getMethodsForTask(task_name);

    json results = json::array();
    std::string text = std::format("Methods for '{}' ({} available):\n", task_name, methods.size());
    for (const auto& m : methods) {
        results.push_back({
            {"method_name", m.method_name},
            {"subtasks", json::parse(m.subtasks)},
            {"preconditions", json::parse(m.preconditions)},
            {"postconditions", json::parse(m.postconditions)},
            {"priority", m.priority},
            {"success_rate", m.successRate()},
            {"success_count", m.success_count},
            {"fail_count", m.fail_count},
        });
        text += std::format("  {} (priority {:.0f}, {:.0f}% success)\n"
                            "    pre: {} -> sub: {} -> post: {}\n",
                            m.method_name, m.priority, m.successRate() * 100,
                            m.preconditions, m.subtasks, m.postconditions);
    }

    return {true, text, {{"task_name", task_name}, {"methods", results}}};
}

} // anonymous namespace

// ═══════════════════════════════════════════════════════════════════════
//  TOOL REGISTRATION
// ═══════════════════════════════════════════════════════════════════════

void registerHtnTools(
    ai::ToolRegistry& registry,
    std::shared_ptr<security::Governor> governor,
    std::shared_ptr<index::HtnPlanner> planner) {

    g_htn = std::move(planner);

    // ── htn_plan ───────────────────────────────────────────────────
    registry.registerTool(makeGovernedTool(
        "htn_plan",
        "Decompose a complex goal into an executable plan using HTN (Hierarchical Task Network). "
        "ChatHTN-inspired: symbolic decomposition with precondition checking. "
        "AUTO-INVOKE when: facing a multi-step task that needs structured decomposition.",
        json{
            {"type", "object"},
            {"properties", {
                {"goal", {{"type", "string"}, {"description", "The compound task to decompose (e.g., 'build_and_test', 'full_ci')"}}},
                {"world_state", {{"type", "array"}, {"items", {{"type", "string"}}},
                                 {"description", "Current world predicates (e.g., ['cmake_available', 'tests_passing'])"}}},
                {"max_depth", {{"type", "integer"}, {"description", "Maximum decomposition depth (default: 10)"}}},
            }},
            {"required", json::array({"goal"})},
        },
        governor, htnPlan
    ));

    // ── htn_register_method ────────────────────────────────────────
    registry.registerTool(makeGovernedTool(
        "htn_register_method",
        "Register a new decomposition method for a task. Methods define how a compound task "
        "breaks down into subtasks, with preconditions and postconditions. "
        "AUTO-INVOKE when: you discover a new way to accomplish a complex task.",
        json{
            {"type", "object"},
            {"properties", {
                {"task_name", {{"type", "string"}, {"description", "Compound task this method decomposes"}}},
                {"method_name", {{"type", "string"}, {"description", "Unique name for this method"}}},
                {"subtasks", {{"type", "array"}, {"items", {{"type", "string"}}},
                              {"description", "Ordered list of subtask names"}}},
                {"preconditions", {{"type", "array"}, {"items", {{"type", "string"}}},
                                   {"description", "What must be true to use this method"}}},
                {"postconditions", {{"type", "array"}, {"items", {{"type", "string"}}},
                                    {"description", "What is true after successful execution"}}},
                {"priority", {{"type", "number"}, {"description", "Higher = preferred (default: 5.0)"}}},
                {"domain", {{"type", "string"}, {"description", "Domain: build, test, deploy, debug, security, general"}}},
                {"description", {{"type", "string"}, {"description", "Task description"}}},
                {"is_primitive_task", {{"type", "boolean"}, {"description", "Is the task primitive? (default: false)"}}},
            }},
            {"required", json::array({"task_name", "method_name", "subtasks"})},
        },
        governor, htnRegisterMethod
    ));

    // ── htn_execute_step ───────────────────────────────────────────
    registry.registerTool(makeGovernedTool(
        "htn_execute_step",
        "Mark a plan step as completed (success or failure). Advances the plan to the next step. "
        "AUTO-INVOKE when: completing a step in an active HTN plan.",
        json{
            {"type", "object"},
            {"properties", {
                {"plan_id", {{"type", "integer"}, {"description", "ID of the plan"}}},
                {"step_name", {{"type", "string"}, {"description", "Name of the completed step"}}},
                {"success", {{"type", "boolean"}, {"description", "Did the step succeed? (default: true)"}}},
                {"outcome", {{"type", "string"}, {"description", "What happened"}}},
                {"new_predicates", {{"type", "array"}, {"items", {{"type", "string"}}},
                                    {"description", "New world state predicates after this step"}}},
            }},
            {"required", json::array({"plan_id", "step_name"})},
        },
        governor, htnExecuteStep
    ));

    // ── htn_check_preconditions ────────────────────────────────────
    registry.registerTool(makeGovernedTool(
        "htn_check_preconditions",
        "Check if a method's preconditions are satisfied by the current world state. "
        "AUTO-INVOKE before choosing a decomposition method.",
        json{
            {"type", "object"},
            {"properties", {
                {"method_name", {{"type", "string"}, {"description", "Method to check"}}},
                {"world_state", {{"type", "array"}, {"items", {{"type", "string"}}},
                                 {"description", "Current predicates"}}},
            }},
            {"required", json::array({"method_name", "world_state"})},
        },
        governor, htnCheckPreconditions
    ));

    // ── htn_verify_plan ────────────────────────────────────────────
    registry.registerTool(makeGovernedTool(
        "htn_verify_plan",
        "Verify that a plan's postconditions hold after execution. Records method success/failure "
        "for future method selection. AUTO-INVOKE after completing a plan.",
        json{
            {"type", "object"},
            {"properties", {
                {"plan_id", {{"type", "integer"}, {"description", "Plan to verify"}}},
                {"world_state", {{"type", "array"}, {"items", {{"type", "string"}}},
                                 {"description", "Current world predicates after execution"}}},
            }},
            {"required", json::array({"plan_id", "world_state"})},
        },
        governor, htnVerifyPlan
    ));

    // ── htn_list_methods ───────────────────────────────────────────
    registry.registerTool(makeGovernedTool(
        "htn_list_methods",
        "List available decomposition methods for a task, ordered by priority and success rate.",
        json{
            {"type", "object"},
            {"properties", {
                {"task_name", {{"type", "string"}, {"description", "Task to list methods for"}}},
            }},
            {"required", json::array({"task_name"})},
        },
        governor, htnListMethods
    ));

    spdlog::info("Registered 6 HTN planning tools");
}

} // namespace wizard::tools
