#include "index/htn_planner.h"

#include <sqlite3.h>
#include <spdlog/spdlog.h>

#include <chrono>
#include <format>
#include <algorithm>

namespace wizard::index {

namespace fs = std::filesystem;

// ═══════════════════════════════════════════════════════════════════════
//  WorldState
// ═══════════════════════════════════════════════════════════════════════

bool WorldState::holds(const std::string& predicate) const {
    return std::find(predicates.begin(), predicates.end(), predicate) != predicates.end();
}

void WorldState::add(const std::string& predicate) {
    if (!holds(predicate)) {
        predicates.push_back(predicate);
    }
}

void WorldState::remove(const std::string& predicate) {
    predicates.erase(
        std::remove(predicates.begin(), predicates.end(), predicate),
        predicates.end());
}

// ═══════════════════════════════════════════════════════════════════════
//  Construction / Schema
// ═══════════════════════════════════════════════════════════════════════

HtnPlanner::HtnPlanner(const fs::path& db_path) : db_path_(db_path) {
    int rc = sqlite3_open(db_path.string().c_str(), &db_);
    if (rc != SQLITE_OK) {
        spdlog::error("HtnPlanner: failed to open DB: {}", sqlite3_errmsg(db_));
        db_ = nullptr;
        return;
    }

    sqlite3_exec(db_, "PRAGMA journal_mode=WAL", nullptr, nullptr, nullptr);
    sqlite3_exec(db_, "PRAGMA synchronous=NORMAL", nullptr, nullptr, nullptr);
    sqlite3_exec(db_, "PRAGMA foreign_keys=ON", nullptr, nullptr, nullptr);

    createSchema();
    spdlog::info("HtnPlanner: opened {}", db_path.string());
}

HtnPlanner::~HtnPlanner() {
    if (db_) {
        sqlite3_close(db_);
    }
}

void HtnPlanner::createSchema() {
    const char* sql = R"(
        CREATE TABLE IF NOT EXISTS htn_tasks (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            name TEXT NOT NULL UNIQUE,
            is_primitive INTEGER NOT NULL DEFAULT 0,
            domain TEXT DEFAULT 'general',
            description TEXT DEFAULT '',
            created_at INTEGER NOT NULL
        );
        CREATE INDEX IF NOT EXISTS idx_htn_tasks_name ON htn_tasks(name);
        CREATE INDEX IF NOT EXISTS idx_htn_tasks_domain ON htn_tasks(domain);

        CREATE TABLE IF NOT EXISTS htn_methods (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            task_name TEXT NOT NULL,
            method_name TEXT NOT NULL UNIQUE,
            preconditions TEXT DEFAULT '[]',
            subtasks TEXT NOT NULL DEFAULT '[]',
            postconditions TEXT DEFAULT '[]',
            priority REAL DEFAULT 0.0,
            success_count INTEGER DEFAULT 0,
            fail_count INTEGER DEFAULT 0,
            created_at INTEGER NOT NULL,
            FOREIGN KEY (task_name) REFERENCES htn_tasks(name)
        );
        CREATE INDEX IF NOT EXISTS idx_htn_methods_task ON htn_methods(task_name);

        CREATE TABLE IF NOT EXISTS htn_plans (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            goal TEXT NOT NULL,
            plan_json TEXT DEFAULT '[]',
            methods_used TEXT DEFAULT '[]',
            status TEXT DEFAULT 'created',
            steps_completed INTEGER DEFAULT 0,
            steps_total INTEGER DEFAULT 0,
            current_step TEXT DEFAULT '',
            failure_reason TEXT DEFAULT '',
            created_at INTEGER NOT NULL,
            completed_at INTEGER
        );
        CREATE INDEX IF NOT EXISTS idx_htn_plans_status ON htn_plans(status);
    )";

    char* err = nullptr;
    if (sqlite3_exec(db_, sql, nullptr, nullptr, &err) != SQLITE_OK) {
        spdlog::error("HtnPlanner schema error: {}", err ? err : "unknown");
        sqlite3_free(err);
    }
}

int64_t HtnPlanner::nowMs() const {
    using namespace std::chrono;
    return duration_cast<milliseconds>(
        system_clock::now().time_since_epoch()).count();
}

// ═══════════════════════════════════════════════════════════════════════
//  JSON array parser (lightweight — no nlohmann dependency in engine)
// ═══════════════════════════════════════════════════════════════════════

std::vector<std::string> HtnPlanner::parseJsonArray(const std::string& json) {
    std::vector<std::string> result;
    if (json.size() < 2 || json.front() != '[') return result;

    bool in_string = false;
    bool escaped = false;
    std::string current;

    for (size_t i = 1; i < json.size() - 1; ++i) {
        char c = json[i];
        if (escaped) {
            current += c;
            escaped = false;
            continue;
        }
        if (c == '\\') {
            escaped = true;
            continue;
        }
        if (c == '"') {
            in_string = !in_string;
            continue;
        }
        if (!in_string && c == ',') {
            if (!current.empty()) {
                result.push_back(current);
                current.clear();
            }
            continue;
        }
        if (in_string) {
            current += c;
        }
    }
    if (!current.empty()) {
        result.push_back(current);
    }
    return result;
}

// ═══════════════════════════════════════════════════════════════════════
//  Row readers
// ═══════════════════════════════════════════════════════════════════════

static std::string colText(sqlite3_stmt* stmt, int col, const char* fallback = "") {
    auto* p = sqlite3_column_text(stmt, col);
    return p ? reinterpret_cast<const char*>(p) : fallback;
}

HtnTask HtnPlanner::readTask(sqlite3_stmt* stmt) const {
    HtnTask t;
    t.id           = sqlite3_column_int(stmt, 0);
    t.name         = colText(stmt, 1);
    t.is_primitive = sqlite3_column_int(stmt, 2) != 0;
    t.domain       = colText(stmt, 3, "general");
    t.description  = colText(stmt, 4);
    t.created_at   = sqlite3_column_int64(stmt, 5);
    return t;
}

HtnMethod HtnPlanner::readMethod(sqlite3_stmt* stmt) const {
    HtnMethod m;
    m.id              = sqlite3_column_int(stmt, 0);
    m.task_name       = colText(stmt, 1);
    m.method_name     = colText(stmt, 2);
    m.preconditions   = colText(stmt, 3, "[]");
    m.subtasks        = colText(stmt, 4, "[]");
    m.postconditions  = colText(stmt, 5, "[]");
    m.priority        = sqlite3_column_double(stmt, 6);
    m.success_count   = sqlite3_column_int(stmt, 7);
    m.fail_count      = sqlite3_column_int(stmt, 8);
    m.created_at      = sqlite3_column_int64(stmt, 9);
    return m;
}

HtnPlan HtnPlanner::readPlan(sqlite3_stmt* stmt) const {
    HtnPlan p;
    p.id              = sqlite3_column_int(stmt, 0);
    p.goal            = colText(stmt, 1);
    p.plan_json       = colText(stmt, 2, "[]");
    p.methods_used    = colText(stmt, 3, "[]");
    p.status          = colText(stmt, 4, "created");
    p.steps_completed = sqlite3_column_int(stmt, 5);
    p.steps_total     = sqlite3_column_int(stmt, 6);
    p.current_step    = colText(stmt, 7);
    p.failure_reason  = colText(stmt, 8);
    p.created_at      = sqlite3_column_int64(stmt, 9);
    p.completed_at    = sqlite3_column_int64(stmt, 10);
    return p;
}

// ═══════════════════════════════════════════════════════════════════════
//  Task Management
// ═══════════════════════════════════════════════════════════════════════

int HtnPlanner::registerTask(const std::string& name, bool is_primitive,
                              const std::string& domain, const std::string& description) {
    // Upsert: if exists, return existing ID
    auto existing = getTask(name);
    if (existing) return existing->id;

    auto now = nowMs();
    const char* sql =
        "INSERT INTO htn_tasks (name, is_primitive, domain, description, created_at) "
        "VALUES (?, ?, ?, ?, ?)";
    sqlite3_stmt* stmt = nullptr;
    sqlite3_prepare_v2(db_, sql, -1, &stmt, nullptr);
    sqlite3_bind_text(stmt, 1, name.c_str(), -1, SQLITE_TRANSIENT);
    sqlite3_bind_int(stmt, 2, is_primitive ? 1 : 0);
    sqlite3_bind_text(stmt, 3, domain.c_str(), -1, SQLITE_TRANSIENT);
    sqlite3_bind_text(stmt, 4, description.c_str(), -1, SQLITE_TRANSIENT);
    sqlite3_bind_int64(stmt, 5, now);
    sqlite3_step(stmt);
    int id = static_cast<int>(sqlite3_last_insert_rowid(db_));
    sqlite3_finalize(stmt);
    return id;
}

std::optional<HtnTask> HtnPlanner::getTask(const std::string& name) const {
    const char* sql = "SELECT * FROM htn_tasks WHERE name = ?";
    sqlite3_stmt* stmt = nullptr;
    sqlite3_prepare_v2(db_, sql, -1, &stmt, nullptr);
    sqlite3_bind_text(stmt, 1, name.c_str(), -1, SQLITE_TRANSIENT);

    std::optional<HtnTask> result;
    if (sqlite3_step(stmt) == SQLITE_ROW) {
        result = readTask(stmt);
    }
    sqlite3_finalize(stmt);
    return result;
}

std::vector<HtnTask> HtnPlanner::getTasks(const std::string& domain) const {
    std::string sql = "SELECT * FROM htn_tasks";
    if (!domain.empty()) sql += " WHERE domain = ?";
    sql += " ORDER BY name";

    sqlite3_stmt* stmt = nullptr;
    sqlite3_prepare_v2(db_, sql.c_str(), -1, &stmt, nullptr);
    if (!domain.empty()) {
        sqlite3_bind_text(stmt, 1, domain.c_str(), -1, SQLITE_TRANSIENT);
    }

    std::vector<HtnTask> results;
    while (sqlite3_step(stmt) == SQLITE_ROW) {
        results.push_back(readTask(stmt));
    }
    sqlite3_finalize(stmt);
    return results;
}

// ═══════════════════════════════════════════════════════════════════════
//  Method Management
// ═══════════════════════════════════════════════════════════════════════

int HtnPlanner::registerMethod(const std::string& task_name,
                                const std::string& method_name,
                                const std::string& preconditions_json,
                                const std::string& subtasks_json,
                                const std::string& postconditions_json,
                                double priority) {
    auto existing = getMethod(method_name);
    if (existing) return existing->id;

    auto now = nowMs();
    const char* sql =
        "INSERT INTO htn_methods "
        "(task_name, method_name, preconditions, subtasks, postconditions, priority, created_at) "
        "VALUES (?, ?, ?, ?, ?, ?, ?)";
    sqlite3_stmt* stmt = nullptr;
    sqlite3_prepare_v2(db_, sql, -1, &stmt, nullptr);
    sqlite3_bind_text(stmt, 1, task_name.c_str(), -1, SQLITE_TRANSIENT);
    sqlite3_bind_text(stmt, 2, method_name.c_str(), -1, SQLITE_TRANSIENT);
    sqlite3_bind_text(stmt, 3, preconditions_json.c_str(), -1, SQLITE_TRANSIENT);
    sqlite3_bind_text(stmt, 4, subtasks_json.c_str(), -1, SQLITE_TRANSIENT);
    sqlite3_bind_text(stmt, 5, postconditions_json.c_str(), -1, SQLITE_TRANSIENT);
    sqlite3_bind_double(stmt, 6, priority);
    sqlite3_bind_int64(stmt, 7, now);
    sqlite3_step(stmt);
    int id = static_cast<int>(sqlite3_last_insert_rowid(db_));
    sqlite3_finalize(stmt);
    return id;
}

std::vector<HtnMethod> HtnPlanner::getMethodsForTask(const std::string& task_name) const {
    // Order by: priority * success_rate descending (best method first)
    const char* sql =
        "SELECT * FROM htn_methods WHERE task_name = ? "
        "ORDER BY priority * (CAST(success_count + 1 AS REAL) / (success_count + fail_count + 2)) DESC";
    sqlite3_stmt* stmt = nullptr;
    sqlite3_prepare_v2(db_, sql, -1, &stmt, nullptr);
    sqlite3_bind_text(stmt, 1, task_name.c_str(), -1, SQLITE_TRANSIENT);

    std::vector<HtnMethod> results;
    while (sqlite3_step(stmt) == SQLITE_ROW) {
        results.push_back(readMethod(stmt));
    }
    sqlite3_finalize(stmt);
    return results;
}

std::optional<HtnMethod> HtnPlanner::getMethod(const std::string& method_name) const {
    const char* sql = "SELECT * FROM htn_methods WHERE method_name = ?";
    sqlite3_stmt* stmt = nullptr;
    sqlite3_prepare_v2(db_, sql, -1, &stmt, nullptr);
    sqlite3_bind_text(stmt, 1, method_name.c_str(), -1, SQLITE_TRANSIENT);

    std::optional<HtnMethod> result;
    if (sqlite3_step(stmt) == SQLITE_ROW) {
        result = readMethod(stmt);
    }
    sqlite3_finalize(stmt);
    return result;
}

void HtnPlanner::recordMethodOutcome(const std::string& method_name, bool success) {
    const char* sql = success
        ? "UPDATE htn_methods SET success_count = success_count + 1 WHERE method_name = ?"
        : "UPDATE htn_methods SET fail_count = fail_count + 1 WHERE method_name = ?";
    sqlite3_stmt* stmt = nullptr;
    sqlite3_prepare_v2(db_, sql, -1, &stmt, nullptr);
    sqlite3_bind_text(stmt, 1, method_name.c_str(), -1, SQLITE_TRANSIENT);
    sqlite3_step(stmt);
    sqlite3_finalize(stmt);
}

// ═══════════════════════════════════════════════════════════════════════
//  HTN Decomposition (Core Algorithm)
//
//  ChatHTN-style: recursive decomposition with precondition checking.
//  For each compound task:
//    1. Find methods that decompose it
//    2. For each method (ordered by priority * success_rate):
//       a. Check preconditions against world state
//       b. Recursively decompose subtasks
//       c. If all subtasks decompose → success, return plan
//    3. If no method works → failure
//  Primitive tasks are added directly to the plan.
// ═══════════════════════════════════════════════════════════════════════

bool HtnPlanner::checkPreconditions(const HtnMethod& method,
                                     const WorldState& state) const {
    auto preconds = parseJsonArray(method.preconditions);
    for (const auto& p : preconds) {
        if (!state.holds(p)) return false;
    }
    return true;
}

bool HtnPlanner::checkPostconditions(const HtnMethod& method,
                                      const WorldState& state) const {
    auto postconds = parseJsonArray(method.postconditions);
    for (const auto& p : postconds) {
        if (!state.holds(p)) return false;
    }
    return true;
}

DecompositionResult HtnPlanner::decompose(const std::string& task_name,
                                           const WorldState& initial_state,
                                           int max_depth) const {
    DecompositionResult result;
    result.success = decomposeRecursive(task_name, initial_state, 0, max_depth,
                                         result.primitive_tasks, result.methods_used);
    if (!result.success && result.failure_reason.empty()) {
        result.failure_reason = std::format(
            "No applicable method found for task '{}'", task_name);
    }
    return result;
}

bool HtnPlanner::decomposeRecursive(
    const std::string& task_name,
    const WorldState& state,
    int depth, int max_depth,
    std::vector<std::string>& plan,
    std::vector<std::string>& methods_used) const {

    if (depth > max_depth) return false;

    // Check if task exists
    auto task = getTask(task_name);
    if (!task) {
        // Unknown task — treat as primitive (allows ad-hoc tasks)
        plan.push_back(task_name);
        return true;
    }

    // Primitive task: directly add to plan
    if (task->is_primitive) {
        plan.push_back(task_name);
        return true;
    }

    // Compound task: try each method
    auto methods = getMethodsForTask(task_name);
    if (methods.empty()) {
        return false;  // No methods available
    }

    for (const auto& method : methods) {
        // Check preconditions
        if (!checkPreconditions(method, state)) {
            continue;  // Try next method
        }

        // Decompose subtasks
        auto subtasks = parseJsonArray(method.subtasks);
        std::vector<std::string> sub_plan;
        std::vector<std::string> sub_methods;
        bool all_ok = true;

        WorldState projected_state = state;

        for (const auto& subtask : subtasks) {
            if (!decomposeRecursive(subtask, projected_state, depth + 1, max_depth,
                                     sub_plan, sub_methods)) {
                all_ok = false;
                break;
            }
            // Project postconditions of the subtask's method into state
            // so subsequent subtasks can use them as preconditions
            auto sub_methods_for_task = getMethodsForTask(subtask);
            for (const auto& sm : sub_methods_for_task) {
                if (checkPreconditions(sm, projected_state)) {
                    auto postconds = parseJsonArray(sm.postconditions);
                    for (const auto& pc : postconds) {
                        projected_state.add(pc);
                    }
                    break;  // Use the first applicable method's postconditions
                }
            }
        }

        if (all_ok) {
            plan.insert(plan.end(), sub_plan.begin(), sub_plan.end());
            methods_used.push_back(method.method_name);
            methods_used.insert(methods_used.end(), sub_methods.begin(), sub_methods.end());
            return true;
        }
        // This method failed — try next
    }

    return false;  // No method worked
}

// ═══════════════════════════════════════════════════════════════════════
//  Plan Management
// ═══════════════════════════════════════════════════════════════════════

int HtnPlanner::createPlan(const std::string& goal,
                            const DecompositionResult& decomposition) {
    auto now = nowMs();

    // Serialize arrays to JSON
    std::string plan_json = "[";
    for (size_t i = 0; i < decomposition.primitive_tasks.size(); ++i) {
        if (i > 0) plan_json += ",";
        plan_json += "\"" + decomposition.primitive_tasks[i] + "\"";
    }
    plan_json += "]";

    std::string methods_json = "[";
    for (size_t i = 0; i < decomposition.methods_used.size(); ++i) {
        if (i > 0) methods_json += ",";
        methods_json += "\"" + decomposition.methods_used[i] + "\"";
    }
    methods_json += "]";

    const char* sql =
        "INSERT INTO htn_plans "
        "(goal, plan_json, methods_used, status, steps_total, created_at) "
        "VALUES (?, ?, ?, 'created', ?, ?)";
    sqlite3_stmt* stmt = nullptr;
    sqlite3_prepare_v2(db_, sql, -1, &stmt, nullptr);
    sqlite3_bind_text(stmt, 1, goal.c_str(), -1, SQLITE_TRANSIENT);
    sqlite3_bind_text(stmt, 2, plan_json.c_str(), -1, SQLITE_TRANSIENT);
    sqlite3_bind_text(stmt, 3, methods_json.c_str(), -1, SQLITE_TRANSIENT);
    sqlite3_bind_int(stmt, 4, static_cast<int>(decomposition.primitive_tasks.size()));
    sqlite3_bind_int64(stmt, 5, now);
    sqlite3_step(stmt);
    int id = static_cast<int>(sqlite3_last_insert_rowid(db_));
    sqlite3_finalize(stmt);
    return id;
}

std::optional<HtnPlan> HtnPlanner::getPlan(int plan_id) const {
    const char* sql = "SELECT * FROM htn_plans WHERE id = ?";
    sqlite3_stmt* stmt = nullptr;
    sqlite3_prepare_v2(db_, sql, -1, &stmt, nullptr);
    sqlite3_bind_int(stmt, 1, plan_id);

    std::optional<HtnPlan> result;
    if (sqlite3_step(stmt) == SQLITE_ROW) {
        result = readPlan(stmt);
    }
    sqlite3_finalize(stmt);
    return result;
}

void HtnPlanner::advancePlan(int plan_id, const StepResult& result) {
    auto plan = getPlan(plan_id);
    if (!plan) return;

    int new_completed = plan->steps_completed + 1;
    std::string new_status = (new_completed >= plan->steps_total) ? "success" : "executing";

    const char* sql =
        "UPDATE htn_plans SET steps_completed = ?, current_step = ?, status = ? WHERE id = ?";
    sqlite3_stmt* stmt = nullptr;
    sqlite3_prepare_v2(db_, sql, -1, &stmt, nullptr);
    sqlite3_bind_int(stmt, 1, new_completed);
    sqlite3_bind_text(stmt, 2, result.step_name.c_str(), -1, SQLITE_TRANSIENT);
    sqlite3_bind_text(stmt, 3, new_status.c_str(), -1, SQLITE_TRANSIENT);
    sqlite3_bind_int(stmt, 4, plan_id);
    sqlite3_step(stmt);
    sqlite3_finalize(stmt);

    if (new_status == "success") {
        completePlan(plan_id);
    }
}

void HtnPlanner::failPlan(int plan_id, const std::string& reason) {
    auto now = nowMs();
    const char* sql =
        "UPDATE htn_plans SET status = 'failed', failure_reason = ?, completed_at = ? WHERE id = ?";
    sqlite3_stmt* stmt = nullptr;
    sqlite3_prepare_v2(db_, sql, -1, &stmt, nullptr);
    sqlite3_bind_text(stmt, 1, reason.c_str(), -1, SQLITE_TRANSIENT);
    sqlite3_bind_int64(stmt, 2, now);
    sqlite3_bind_int(stmt, 3, plan_id);
    sqlite3_step(stmt);
    sqlite3_finalize(stmt);
}

void HtnPlanner::completePlan(int plan_id) {
    auto now = nowMs();
    const char* sql =
        "UPDATE htn_plans SET status = 'success', completed_at = ? WHERE id = ?";
    sqlite3_stmt* stmt = nullptr;
    sqlite3_prepare_v2(db_, sql, -1, &stmt, nullptr);
    sqlite3_bind_int64(stmt, 1, now);
    sqlite3_bind_int(stmt, 2, plan_id);
    sqlite3_step(stmt);
    sqlite3_finalize(stmt);
}

std::vector<HtnPlan> HtnPlanner::getActivePlans() const {
    const char* sql =
        "SELECT * FROM htn_plans WHERE status IN ('created', 'executing') ORDER BY created_at DESC";
    sqlite3_stmt* stmt = nullptr;
    sqlite3_prepare_v2(db_, sql, -1, &stmt, nullptr);

    std::vector<HtnPlan> results;
    while (sqlite3_step(stmt) == SQLITE_ROW) {
        results.push_back(readPlan(stmt));
    }
    sqlite3_finalize(stmt);
    return results;
}

// ═══════════════════════════════════════════════════════════════════════
//  Counts
// ═══════════════════════════════════════════════════════════════════════

int HtnPlanner::taskCount() const {
    const char* sql = "SELECT COUNT(*) FROM htn_tasks";
    sqlite3_stmt* stmt = nullptr;
    sqlite3_prepare_v2(db_, sql, -1, &stmt, nullptr);
    int count = 0;
    if (sqlite3_step(stmt) == SQLITE_ROW) count = sqlite3_column_int(stmt, 0);
    sqlite3_finalize(stmt);
    return count;
}

int HtnPlanner::methodCount() const {
    const char* sql = "SELECT COUNT(*) FROM htn_methods";
    sqlite3_stmt* stmt = nullptr;
    sqlite3_prepare_v2(db_, sql, -1, &stmt, nullptr);
    int count = 0;
    if (sqlite3_step(stmt) == SQLITE_ROW) count = sqlite3_column_int(stmt, 0);
    sqlite3_finalize(stmt);
    return count;
}

int HtnPlanner::planCount() const {
    const char* sql = "SELECT COUNT(*) FROM htn_plans";
    sqlite3_stmt* stmt = nullptr;
    sqlite3_prepare_v2(db_, sql, -1, &stmt, nullptr);
    int count = 0;
    if (sqlite3_step(stmt) == SQLITE_ROW) count = sqlite3_column_int(stmt, 0);
    sqlite3_finalize(stmt);
    return count;
}

// ═══════════════════════════════════════════════════════════════════════
//  Domain Seeding — common development workflow methods
// ═══════════════════════════════════════════════════════════════════════

void HtnPlanner::seedDevelopmentDomain() {
    // ── Primitive tasks ──────────────────────────────────────────────
    registerTask("configure_cmake",   true, "build",    "Run cmake --preset or cmake configure");
    registerTask("compile",           true, "build",    "Run cmake --build / make / msbuild");
    registerTask("run_unit_tests",    true, "test",     "Run unit test suite");
    registerTask("run_integration_tests", true, "test", "Run integration test suite");
    registerTask("lint_code",         true, "quality",  "Run linter (clang-tidy, pylint, etc.)");
    registerTask("format_code",       true, "quality",  "Run formatter (clang-format, black, etc.)");
    registerTask("git_add_files",     true, "deploy",   "Stage files for commit");
    registerTask("git_commit",        true, "deploy",   "Create git commit");
    registerTask("git_push",          true, "deploy",   "Push to remote");
    registerTask("analyze_diff",      true, "security", "Review git diff for security issues");
    registerTask("check_dependencies",true, "security", "Scan for vulnerable dependencies");
    registerTask("read_error_log",    true, "debug",    "Read error output / stack trace");
    registerTask("identify_root_cause",true,"debug",    "Identify the root cause of an error");
    registerTask("apply_fix",         true, "debug",    "Apply code fix for identified issue");
    registerTask("verify_fix",        true, "debug",    "Run tests to verify fix works");
    registerTask("read_source_file",  true, "general",  "Read and understand source code");
    registerTask("edit_source_file",  true, "general",  "Make changes to source code");
    registerTask("search_codebase",   true, "general",  "Search for patterns in codebase");

    // ── Compound tasks ───────────────────────────────────────────────
    registerTask("build_project",     false, "build",   "Full build: configure + compile");
    registerTask("test_project",      false, "test",    "Run all tests");
    registerTask("build_and_test",    false, "build",   "Build then test");
    registerTask("fix_bug",           false, "debug",   "Diagnose and fix a bug");
    registerTask("deploy_changes",    false, "deploy",  "Stage, commit, push changes");
    registerTask("code_review",       false, "quality", "Lint, format, security check");
    registerTask("full_ci",           false, "build",   "Build, test, lint, security check");
    registerTask("debug_build_failure", false, "debug", "Diagnose and fix build errors");
    registerTask("debug_test_failure",  false, "debug", "Diagnose and fix test failures");

    // ── Methods for compound tasks ───────────────────────────────────

    // build_project: configure + compile
    registerMethod("build_project", "build_cmake",
        R"(["cmake_available"])",
        R"(["configure_cmake","compile"])",
        R"(["binary_built"])",
        10.0);

    // test_project: unit + integration tests
    registerMethod("test_project", "test_all",
        R"(["binary_built"])",
        R"(["run_unit_tests","run_integration_tests"])",
        R"(["tests_passed"])",
        10.0);

    registerMethod("test_project", "test_unit_only",
        R"(["binary_built"])",
        R"(["run_unit_tests"])",
        R"(["unit_tests_passed"])",
        5.0);

    // build_and_test
    registerMethod("build_and_test", "build_then_test",
        R"(["cmake_available"])",
        R"(["build_project","test_project"])",
        R"(["binary_built","tests_passed"])",
        10.0);

    // fix_bug: read error -> identify cause -> apply fix -> verify
    registerMethod("fix_bug", "standard_debug",
        R"([])",
        R"(["read_error_log","identify_root_cause","apply_fix","verify_fix"])",
        R"(["bug_fixed","tests_passed"])",
        10.0);

    // deploy_changes: analyze + add + commit + push
    registerMethod("deploy_changes", "safe_deploy",
        R"(["tests_passed"])",
        R"(["analyze_diff","git_add_files","git_commit","git_push"])",
        R"(["changes_deployed"])",
        10.0);

    registerMethod("deploy_changes", "quick_deploy",
        R"([])",
        R"(["git_add_files","git_commit","git_push"])",
        R"(["changes_deployed"])",
        3.0);

    // code_review
    registerMethod("code_review", "full_review",
        R"([])",
        R"(["lint_code","format_code","analyze_diff","check_dependencies"])",
        R"(["code_reviewed"])",
        10.0);

    // full_ci: build + test + review
    registerMethod("full_ci", "standard_ci",
        R"(["cmake_available"])",
        R"(["build_project","test_project","code_review"])",
        R"(["binary_built","tests_passed","code_reviewed"])",
        10.0);

    // debug_build_failure
    registerMethod("debug_build_failure", "debug_build",
        R"([])",
        R"(["read_error_log","identify_root_cause","apply_fix","build_project"])",
        R"(["binary_built"])",
        10.0);

    // debug_test_failure
    registerMethod("debug_test_failure", "debug_test",
        R"(["binary_built"])",
        R"(["read_error_log","identify_root_cause","apply_fix","test_project"])",
        R"(["tests_passed"])",
        10.0);

    spdlog::info("HtnPlanner: seeded {} tasks, {} methods",
                 taskCount(), methodCount());
}

} // namespace wizard::index
