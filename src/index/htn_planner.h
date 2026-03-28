#pragma once

#include <string>
#include <vector>
#include <optional>
#include <cstdint>
#include <filesystem>
struct sqlite3;
struct sqlite3_stmt;

namespace wizard::index {

// ═══════════════════════════════════════════════════════════════════════
//  HTN Data Structures — ChatHTN-inspired (ICML 2025)
//
//  Hierarchical Task Network planning with:
//  - Compound tasks (decomposable) and primitive tasks (directly executable)
//  - Methods: ways to decompose a compound task into subtasks
//  - Preconditions/postconditions per method (soundness guarantee)
//  - Domain-specific method libraries (build, test, deploy, debug)
// ═══════════════════════════════════════════════════════════════════════

// A task in the HTN: either primitive (directly executable) or compound (needs decomposition)
struct HtnTask {
    int id = 0;
    std::string name;           // unique identifier (e.g., "build_project", "run_tests")
    bool is_primitive = false;  // true = directly executable, false = needs decomposition
    std::string domain;         // build | test | deploy | debug | security | general
    std::string description;
    int64_t created_at = 0;
};

// A method: one way to decompose a compound task into an ordered list of subtasks.
// Multiple methods can apply to the same task — the planner picks the best applicable one.
struct HtnMethod {
    int id = 0;
    std::string task_name;         // which compound task this decomposes
    std::string method_name;       // unique name (e.g., "build_cmake_release")
    std::string preconditions;     // JSON array: ["cmake_installed", "vcpkg_available"]
    std::string subtasks;          // JSON array: ["configure_cmake", "compile", "run_tests"]
    std::string postconditions;    // JSON array: ["binary_exists", "tests_passed"]
    double priority = 0.0;         // higher = preferred when multiple methods apply
    int success_count = 0;
    int fail_count = 0;
    int64_t created_at = 0;

    double successRate() const {
        int total = success_count + fail_count;
        return total > 0 ? static_cast<double>(success_count) / total : 0.5;
    }
};

// A plan: the result of HTN decomposition — a fully ordered sequence of primitive tasks
struct HtnPlan {
    int id = 0;
    std::string goal;              // original high-level goal
    std::string plan_json;         // JSON array of primitive task names in execution order
    std::string methods_used;      // JSON array of method names used for decomposition
    std::string status = "created"; // created | executing | success | failed | abandoned
    int steps_completed = 0;
    int steps_total = 0;
    std::string current_step;
    std::string failure_reason;
    int64_t created_at = 0;
    int64_t completed_at = 0;
};

// World state: a set of predicates that are currently true
// Used for precondition/postcondition checking
struct WorldState {
    std::vector<std::string> predicates;  // e.g., ["cmake_installed", "tests_passing"]

    bool holds(const std::string& predicate) const;
    void add(const std::string& predicate);
    void remove(const std::string& predicate);
};

// Result of a decomposition attempt
struct DecompositionResult {
    bool success = false;
    std::vector<std::string> primitive_tasks;  // ordered execution sequence
    std::vector<std::string> methods_used;     // which methods were chosen
    std::string failure_reason;                // why decomposition failed (if !success)
};

// Result of a plan step
struct StepResult {
    bool success = false;
    std::string step_name;
    std::string outcome;       // description of what happened
    std::vector<std::string> new_predicates;     // predicates that became true
    std::vector<std::string> removed_predicates; // predicates that became false
};

// ═══════════════════════════════════════════════════════════════════════
//  HtnPlanner — Hierarchical Task Network planner
//
//  ChatHTN-inspired: symbolic HTN decomposition with method selection.
//  Interoperates with CognitiveEngine (impasse -> HTN, compiled procedures).
//  Uses same wizard_state.db for storage.
// ═══════════════════════════════════════════════════════════════════════

class HtnPlanner {
public:
    explicit HtnPlanner(const std::filesystem::path& db_path);
    ~HtnPlanner();

    HtnPlanner(const HtnPlanner&) = delete;
    HtnPlanner& operator=(const HtnPlanner&) = delete;

    bool isOpen() const { return db_ != nullptr; }

    // ── Task Management ─────────────────────────────────────────────

    // Register a task (compound or primitive)
    int registerTask(const std::string& name, bool is_primitive,
                     const std::string& domain = "general",
                     const std::string& description = "");

    // Look up a task by name
    std::optional<HtnTask> getTask(const std::string& name) const;

    // Get all tasks, optionally filtered by domain
    std::vector<HtnTask> getTasks(const std::string& domain = "") const;

    // ── Method Management ───────────────────────────────────────────

    // Register a decomposition method for a compound task
    int registerMethod(const std::string& task_name,
                       const std::string& method_name,
                       const std::string& preconditions_json,
                       const std::string& subtasks_json,
                       const std::string& postconditions_json,
                       double priority = 0.0);

    // Get methods for a task (ordered by priority * success_rate)
    std::vector<HtnMethod> getMethodsForTask(const std::string& task_name) const;

    // Get a specific method by name
    std::optional<HtnMethod> getMethod(const std::string& method_name) const;

    // Record method success/failure (updates success_rate for future selection)
    void recordMethodOutcome(const std::string& method_name, bool success);

    // ── HTN Decomposition (Core Algorithm) ──────────────────────────

    // Decompose a compound task into a plan of primitive tasks.
    // Uses recursive decomposition with precondition checking.
    // Returns ordered list of primitive tasks (the plan).
    DecompositionResult decompose(const std::string& task_name,
                                  const WorldState& initial_state,
                                  int max_depth = 10) const;

    // ── Plan Management ─────────────────────────────────────────────

    // Create a plan from a decomposition result
    int createPlan(const std::string& goal,
                   const DecompositionResult& decomposition);

    // Get a plan by ID
    std::optional<HtnPlan> getPlan(int plan_id) const;

    // Mark a plan step as completed
    void advancePlan(int plan_id, const StepResult& result);

    // Mark a plan as failed
    void failPlan(int plan_id, const std::string& reason);

    // Mark a plan as completed successfully
    void completePlan(int plan_id);

    // Get active (executing) plans
    std::vector<HtnPlan> getActivePlans() const;

    // ── Precondition Checking ───────────────────────────────────────

    // Check if a method's preconditions are satisfied by the current state
    bool checkPreconditions(const HtnMethod& method,
                            const WorldState& state) const;

    // Verify postconditions after plan execution
    bool checkPostconditions(const HtnMethod& method,
                             const WorldState& state) const;

    // ── Domain Seeding ──────────────────────────────────────────────

    // Seed the planner with common development methods
    void seedDevelopmentDomain();

    // ── Utility ─────────────────────────────────────────────────────

    int taskCount() const;
    int methodCount() const;
    int planCount() const;

    std::filesystem::path dbPath() const { return db_path_; }

    // Parse JSON array of strings (lightweight, no full JSON parser needed)
    static std::vector<std::string> parseJsonArray(const std::string& json);

private:
    void createSchema();
    int64_t nowMs() const;

    HtnTask readTask(sqlite3_stmt* stmt) const;
    HtnMethod readMethod(sqlite3_stmt* stmt) const;
    HtnPlan readPlan(sqlite3_stmt* stmt) const;

    // Recursive decomposition helper
    bool decomposeRecursive(const std::string& task_name,
                            const WorldState& state,
                            int depth, int max_depth,
                            std::vector<std::string>& plan,
                            std::vector<std::string>& methods_used) const;

    sqlite3* db_ = nullptr;
    std::filesystem::path db_path_;
};

} // namespace wizard::index
