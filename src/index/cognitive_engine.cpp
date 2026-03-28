#include "index/cognitive_engine.h"

#include <sqlite3.h>
#include <spdlog/spdlog.h>

#include <chrono>
#include <format>
#include <algorithm>
#include <sstream>

namespace wizard::index {

namespace fs = std::filesystem;

// ═══════════════════════════════════════════════════════════════════════
//  Construction / Schema
// ═══════════════════════════════════════════════════════════════════════

CognitiveEngine::CognitiveEngine(const fs::path& db_path) : db_path_(db_path) {
    int rc = sqlite3_open(db_path.string().c_str(), &db_);
    if (rc != SQLITE_OK) {
        spdlog::error("CognitiveEngine: failed to open DB: {}", sqlite3_errmsg(db_));
        db_ = nullptr;
        return;
    }

    sqlite3_exec(db_, "PRAGMA journal_mode=WAL", nullptr, nullptr, nullptr);
    sqlite3_exec(db_, "PRAGMA synchronous=NORMAL", nullptr, nullptr, nullptr);
    sqlite3_exec(db_, "PRAGMA foreign_keys=ON", nullptr, nullptr, nullptr);

    createSchema();
    spdlog::info("CognitiveEngine: opened {}", db_path.string());
}

CognitiveEngine::~CognitiveEngine() {
    if (db_) {
        sqlite3_close(db_);
    }
}

void CognitiveEngine::createSchema() {
    // Same schema as Python wizard_db.py — interoperable with shared wizard_state.db
    const char* sql = R"(
        CREATE TABLE IF NOT EXISTS bayesian_hypotheses (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            session_id TEXT NOT NULL,
            task_context TEXT NOT NULL,
            hypothesis TEXT NOT NULL,
            prior_db REAL DEFAULT 0.0,
            current_db REAL DEFAULT 0.0,
            evidence_log TEXT DEFAULT '[]',
            status TEXT DEFAULT 'active',
            outcome TEXT,
            created_at INTEGER NOT NULL,
            resolved_at INTEGER
        );
        CREATE INDEX IF NOT EXISTS idx_bayes_session ON bayesian_hypotheses(session_id);
        CREATE INDEX IF NOT EXISTS idx_bayes_status ON bayesian_hypotheses(status);

        CREATE TABLE IF NOT EXISTS calibration_log (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            predicted_db REAL NOT NULL,
            predicted_level TEXT NOT NULL,
            actual_outcome TEXT,
            action_description TEXT,
            domain TEXT,
            created_at INTEGER NOT NULL,
            resolved_at INTEGER
        );
        CREATE INDEX IF NOT EXISTS idx_calibration_domain ON calibration_log(domain);

        CREATE TABLE IF NOT EXISTS production_patterns (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            pattern_name TEXT NOT NULL UNIQUE,
            steps TEXT NOT NULL,
            preconditions TEXT,
            postconditions TEXT,
            success_count INTEGER DEFAULT 0,
            fail_count INTEGER DEFAULT 0,
            avg_duration_ms INTEGER,
            last_used INTEGER,
            compiled_from TEXT,
            created_at INTEGER NOT NULL
        );
        CREATE INDEX IF NOT EXISTS idx_patterns_name ON production_patterns(pattern_name);

        CREATE TABLE IF NOT EXISTS impasse_log (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            original_goal TEXT NOT NULL,
            stuck_description TEXT NOT NULL,
            attempts INTEGER DEFAULT 0,
            subgoal TEXT,
            resolution TEXT,
            status TEXT DEFAULT 'open',
            created_at INTEGER NOT NULL,
            resolved_at INTEGER
        );
        CREATE INDEX IF NOT EXISTS idx_impasse_status ON impasse_log(status);
    )";

    char* err = nullptr;
    if (sqlite3_exec(db_, sql, nullptr, nullptr, &err) != SQLITE_OK) {
        spdlog::error("CognitiveEngine schema error: {}", err ? err : "unknown");
        sqlite3_free(err);
    }
}

int64_t CognitiveEngine::nowMs() const {
    using namespace std::chrono;
    return duration_cast<milliseconds>(
        system_clock::now().time_since_epoch()).count();
}

// ═══════════════════════════════════════════════════════════════════════
//  Row readers
// ═══════════════════════════════════════════════════════════════════════

// Helper for safe text extraction from sqlite3 columns
static std::string colText(sqlite3_stmt* stmt, int col, const char* fallback = "") {
    auto* p = sqlite3_column_text(stmt, col);
    return p ? reinterpret_cast<const char*>(p) : fallback;
}

Hypothesis CognitiveEngine::readHypothesis(sqlite3_stmt* stmt) const {
    Hypothesis h;
    h.id            = sqlite3_column_int(stmt, 0);
    h.session_id    = colText(stmt, 1);
    h.task_context  = colText(stmt, 2);
    h.hypothesis    = colText(stmt, 3);
    h.prior_db      = sqlite3_column_double(stmt, 4);
    h.current_db    = sqlite3_column_double(stmt, 5);
    h.evidence_log  = colText(stmt, 6, "[]");
    h.status        = colText(stmt, 7, "active");
    h.outcome       = colText(stmt, 8);
    h.created_at    = sqlite3_column_int64(stmt, 9);
    h.resolved_at   = sqlite3_column_int64(stmt, 10);
    return h;
}

ProductionPattern CognitiveEngine::readPattern(sqlite3_stmt* stmt) const {
    ProductionPattern p;
    p.id              = sqlite3_column_int(stmt, 0);
    p.pattern_name    = colText(stmt, 1);
    p.steps           = colText(stmt, 2, "[]");
    p.preconditions   = colText(stmt, 3);
    p.postconditions  = colText(stmt, 4);
    p.success_count   = sqlite3_column_int(stmt, 5);
    p.fail_count      = sqlite3_column_int(stmt, 6);
    p.avg_duration_ms = sqlite3_column_int(stmt, 7);
    p.last_used       = sqlite3_column_int64(stmt, 8);
    p.compiled_from   = colText(stmt, 9);
    p.created_at      = sqlite3_column_int64(stmt, 10);
    return p;
}

Impasse CognitiveEngine::readImpasse(sqlite3_stmt* stmt) const {
    Impasse imp;
    imp.id                = sqlite3_column_int(stmt, 0);
    imp.original_goal     = colText(stmt, 1);
    imp.stuck_description = colText(stmt, 2);
    imp.attempts          = sqlite3_column_int(stmt, 3);
    imp.subgoal           = colText(stmt, 4);
    imp.resolution        = colText(stmt, 5);
    imp.status            = colText(stmt, 6, "open");
    imp.created_at        = sqlite3_column_int64(stmt, 7);
    imp.resolved_at       = sqlite3_column_int64(stmt, 8);
    return imp;
}

// ═══════════════════════════════════════════════════════════════════════
//  Bayesian Confidence (Jaynes Ch. 4)
// ═══════════════════════════════════════════════════════════════════════

std::vector<int> CognitiveEngine::createHypothesisSet(
    const std::string& session_id,
    const std::string& task_context,
    const std::vector<std::pair<std::string, double>>& hypotheses) {

    auto now = nowMs();
    std::vector<int> ids;
    ids.reserve(hypotheses.size());

    const char* sql =
        "INSERT INTO bayesian_hypotheses "
        "(session_id, task_context, hypothesis, prior_db, current_db, created_at) "
        "VALUES (?, ?, ?, ?, ?, ?)";

    sqlite3_stmt* stmt = nullptr;
    sqlite3_prepare_v2(db_, sql, -1, &stmt, nullptr);

    for (const auto& [name, prior] : hypotheses) {
        sqlite3_reset(stmt);
        sqlite3_bind_text(stmt, 1, session_id.c_str(), -1, SQLITE_TRANSIENT);
        sqlite3_bind_text(stmt, 2, task_context.c_str(), -1, SQLITE_TRANSIENT);
        sqlite3_bind_text(stmt, 3, name.c_str(), -1, SQLITE_TRANSIENT);
        sqlite3_bind_double(stmt, 4, prior);
        sqlite3_bind_double(stmt, 5, prior);  // current starts at prior
        sqlite3_bind_int64(stmt, 6, now);

        if (sqlite3_step(stmt) == SQLITE_DONE) {
            ids.push_back(static_cast<int>(sqlite3_last_insert_rowid(db_)));
        } else {
            spdlog::warn("CognitiveEngine: failed to insert hypothesis '{}'", name);
        }
    }
    sqlite3_finalize(stmt);
    return ids;
}

Hypothesis CognitiveEngine::updateHypothesisEvidence(
    int hypothesis_id, const std::string& evidence_desc, double likelihood_db) {

    auto now = nowMs();

    // Read current state
    auto h_opt = getHypothesis(hypothesis_id);
    if (!h_opt) {
        spdlog::warn("CognitiveEngine: hypothesis {} not found", hypothesis_id);
        return {};
    }
    auto h = *h_opt;

    // Append to evidence log (JSON array)
    // Simple JSON append without a full parser
    std::string entry = std::format(
        R"({{"description":"{}","db":{},"timestamp":{}}})",
        evidence_desc, likelihood_db, now);

    std::string log = h.evidence_log;
    if (log.size() <= 2 || log == "[]") {
        log = "[" + entry + "]";
    } else {
        // Insert before closing ]
        log.pop_back();  // remove ]
        log += "," + entry + "]";
    }

    double new_db = h.current_db + likelihood_db;

    const char* sql =
        "UPDATE bayesian_hypotheses SET current_db = ?, evidence_log = ? WHERE id = ?";
    sqlite3_stmt* stmt = nullptr;
    sqlite3_prepare_v2(db_, sql, -1, &stmt, nullptr);
    sqlite3_bind_double(stmt, 1, new_db);
    sqlite3_bind_text(stmt, 2, log.c_str(), -1, SQLITE_TRANSIENT);
    sqlite3_bind_int(stmt, 3, hypothesis_id);
    sqlite3_step(stmt);
    sqlite3_finalize(stmt);

    h.current_db = new_db;
    h.evidence_log = log;
    return h;
}

void CognitiveEngine::resolveHypothesis(int hypothesis_id, const std::string& outcome) {
    auto now = nowMs();
    const char* sql =
        "UPDATE bayesian_hypotheses SET status = 'resolved', outcome = ?, resolved_at = ? "
        "WHERE id = ?";
    sqlite3_stmt* stmt = nullptr;
    sqlite3_prepare_v2(db_, sql, -1, &stmt, nullptr);
    sqlite3_bind_text(stmt, 1, outcome.c_str(), -1, SQLITE_TRANSIENT);
    sqlite3_bind_int64(stmt, 2, now);
    sqlite3_bind_int(stmt, 3, hypothesis_id);
    sqlite3_step(stmt);
    sqlite3_finalize(stmt);
}

std::vector<Hypothesis> CognitiveEngine::getHypotheses(
    const std::string& session_id,
    const std::string& task_context,
    const std::string& status) const {

    std::string sql = "SELECT * FROM bayesian_hypotheses WHERE 1=1";
    std::vector<std::string> params;

    if (!session_id.empty()) {
        sql += " AND session_id = ?";
        params.push_back(session_id);
    }
    if (!task_context.empty()) {
        sql += " AND task_context LIKE ?";
        params.push_back("%" + task_context + "%");
    }
    if (!status.empty()) {
        sql += " AND status = ?";
        params.push_back(status);
    }
    sql += " ORDER BY current_db DESC";

    sqlite3_stmt* stmt = nullptr;
    sqlite3_prepare_v2(db_, sql.c_str(), -1, &stmt, nullptr);
    for (int i = 0; i < static_cast<int>(params.size()); ++i) {
        sqlite3_bind_text(stmt, i + 1, params[i].c_str(), -1, SQLITE_TRANSIENT);
    }

    std::vector<Hypothesis> results;
    while (sqlite3_step(stmt) == SQLITE_ROW) {
        results.push_back(readHypothesis(stmt));
    }
    sqlite3_finalize(stmt);
    return results;
}

std::optional<Hypothesis> CognitiveEngine::getHypothesis(int id) const {
    const char* sql = "SELECT * FROM bayesian_hypotheses WHERE id = ?";
    sqlite3_stmt* stmt = nullptr;
    sqlite3_prepare_v2(db_, sql, -1, &stmt, nullptr);
    sqlite3_bind_int(stmt, 1, id);

    std::optional<Hypothesis> result;
    if (sqlite3_step(stmt) == SQLITE_ROW) {
        result = readHypothesis(stmt);
    }
    sqlite3_finalize(stmt);
    return result;
}

// ═══════════════════════════════════════════════════════════════════════
//  Calibration Tracking
// ═══════════════════════════════════════════════════════════════════════

int CognitiveEngine::logCalibration(double predicted_db, const std::string& predicted_level,
                                     const std::string& action, const std::string& domain) {
    auto now = nowMs();
    const char* sql =
        "INSERT INTO calibration_log "
        "(predicted_db, predicted_level, action_description, domain, created_at) "
        "VALUES (?, ?, ?, ?, ?)";
    sqlite3_stmt* stmt = nullptr;
    sqlite3_prepare_v2(db_, sql, -1, &stmt, nullptr);
    sqlite3_bind_double(stmt, 1, predicted_db);
    sqlite3_bind_text(stmt, 2, predicted_level.c_str(), -1, SQLITE_TRANSIENT);
    sqlite3_bind_text(stmt, 3, action.c_str(), -1, SQLITE_TRANSIENT);
    sqlite3_bind_text(stmt, 4, domain.empty() ? nullptr : domain.c_str(), -1, SQLITE_TRANSIENT);
    sqlite3_bind_int64(stmt, 5, now);
    sqlite3_step(stmt);
    int id = static_cast<int>(sqlite3_last_insert_rowid(db_));
    sqlite3_finalize(stmt);
    return id;
}

void CognitiveEngine::resolveCalibration(int cal_id, const std::string& actual_outcome) {
    auto now = nowMs();
    const char* sql =
        "UPDATE calibration_log SET actual_outcome = ?, resolved_at = ? WHERE id = ?";
    sqlite3_stmt* stmt = nullptr;
    sqlite3_prepare_v2(db_, sql, -1, &stmt, nullptr);
    sqlite3_bind_text(stmt, 1, actual_outcome.c_str(), -1, SQLITE_TRANSIENT);
    sqlite3_bind_int64(stmt, 2, now);
    sqlite3_bind_int(stmt, 3, cal_id);
    sqlite3_step(stmt);
    sqlite3_finalize(stmt);
}

CalibrationStats CognitiveEngine::getCalibrationStats(const std::string& domain) const {
    std::string sql =
        "SELECT predicted_level, actual_outcome FROM calibration_log "
        "WHERE actual_outcome IS NOT NULL";
    if (!domain.empty()) {
        sql += " AND domain = ?";
    }

    sqlite3_stmt* stmt = nullptr;
    sqlite3_prepare_v2(db_, sql.c_str(), -1, &stmt, nullptr);
    if (!domain.empty()) {
        sqlite3_bind_text(stmt, 1, domain.c_str(), -1, SQLITE_TRANSIENT);
    }

    CalibrationStats stats{};
    while (sqlite3_step(stmt) == SQLITE_ROW) {
        std::string level = colText(stmt, 0);
        std::string outcome = colText(stmt, 1);
        bool correct = (outcome == "success");

        CalibrationStats::LevelStats* ls = nullptr;
        if (level == "HIGH")        ls = &stats.high;
        else if (level == "MEDIUM") ls = &stats.medium;
        else if (level == "LOW")    ls = &stats.low;

        if (ls) {
            ls->total++;
            if (correct) ls->correct++;
        }
        stats.total++;
    }
    sqlite3_finalize(stmt);

    // Compute accuracy ratios
    auto computeAccuracy = [](CalibrationStats::LevelStats& ls) {
        if (ls.total > 0) ls.accuracy = static_cast<double>(ls.correct) / ls.total;
    };
    computeAccuracy(stats.high);
    computeAccuracy(stats.medium);
    computeAccuracy(stats.low);

    return stats;
}

// ═══════════════════════════════════════════════════════════════════════
//  Production Compilation (ACT-R)
// ═══════════════════════════════════════════════════════════════════════

PatternRecordResult CognitiveEngine::recordPatternStep(
    const std::string& pattern_name,
    const std::string& steps_json,
    int duration_ms,
    const std::string& preconditions_json,
    const std::string& postconditions_json) {

    auto now = nowMs();

    // Check if pattern already exists
    auto existing = getPattern(pattern_name);
    if (existing) {
        auto& p = *existing;
        int new_count = p.success_count + 1;

        // Running average duration
        int avg = duration_ms;
        if (duration_ms > 0 && p.avg_duration_ms > 0) {
            avg = static_cast<int>(
                (static_cast<int64_t>(p.avg_duration_ms) * p.success_count + duration_ms) /
                new_count);
        } else if (duration_ms == 0) {
            avg = p.avg_duration_ms;
        }

        // Merge pre/postconditions (COALESCE — keep existing if new is empty)
        const char* sql =
            "UPDATE production_patterns SET success_count = ?, avg_duration_ms = ?, "
            "preconditions = COALESCE(NULLIF(?, ''), preconditions), "
            "postconditions = COALESCE(NULLIF(?, ''), postconditions), "
            "last_used = ? WHERE id = ?";

        sqlite3_stmt* stmt = nullptr;
        sqlite3_prepare_v2(db_, sql, -1, &stmt, nullptr);
        sqlite3_bind_int(stmt, 1, new_count);
        sqlite3_bind_int(stmt, 2, avg);
        sqlite3_bind_text(stmt, 3, preconditions_json.c_str(), -1, SQLITE_TRANSIENT);
        sqlite3_bind_text(stmt, 4, postconditions_json.c_str(), -1, SQLITE_TRANSIENT);
        sqlite3_bind_int64(stmt, 5, now);
        sqlite3_bind_int(stmt, 6, p.id);
        sqlite3_step(stmt);
        sqlite3_finalize(stmt);

        bool compiled = new_count >= 3;
        return {
            pattern_name, new_count, compiled,
            std::format("Pattern '{}' seen {} times{}",
                        pattern_name, new_count,
                        compiled ? " -- COMPILED as procedure" : "")
        };
    }

    // New pattern — first occurrence
    const char* sql =
        "INSERT INTO production_patterns "
        "(pattern_name, steps, preconditions, postconditions, "
        "success_count, avg_duration_ms, last_used, created_at) "
        "VALUES (?, ?, ?, ?, 1, ?, ?, ?)";

    sqlite3_stmt* stmt = nullptr;
    sqlite3_prepare_v2(db_, sql, -1, &stmt, nullptr);
    sqlite3_bind_text(stmt, 1, pattern_name.c_str(), -1, SQLITE_TRANSIENT);
    sqlite3_bind_text(stmt, 2, steps_json.c_str(), -1, SQLITE_TRANSIENT);
    sqlite3_bind_text(stmt, 3, preconditions_json.empty() ? nullptr : preconditions_json.c_str(),
                      -1, SQLITE_TRANSIENT);
    sqlite3_bind_text(stmt, 4, postconditions_json.empty() ? nullptr : postconditions_json.c_str(),
                      -1, SQLITE_TRANSIENT);
    sqlite3_bind_int(stmt, 5, duration_ms > 0 ? duration_ms : 0);
    sqlite3_bind_int64(stmt, 6, now);
    sqlite3_bind_int64(stmt, 7, now);
    sqlite3_step(stmt);
    sqlite3_finalize(stmt);

    return {
        pattern_name, 1, false,
        std::format("New pattern '{}' recorded (1/3 for compilation)", pattern_name)
    };
}

void CognitiveEngine::recordPatternFailure(const std::string& pattern_name) {
    const char* sql =
        "UPDATE production_patterns SET fail_count = fail_count + 1 WHERE pattern_name = ?";
    sqlite3_stmt* stmt = nullptr;
    sqlite3_prepare_v2(db_, sql, -1, &stmt, nullptr);
    sqlite3_bind_text(stmt, 1, pattern_name.c_str(), -1, SQLITE_TRANSIENT);
    sqlite3_step(stmt);
    sqlite3_finalize(stmt);
}

std::vector<ProductionPattern> CognitiveEngine::getCompiledPatterns(int min_count) const {
    const char* sql =
        "SELECT * FROM production_patterns WHERE success_count >= ? "
        "AND (fail_count * 2) < success_count "
        "ORDER BY success_count DESC";

    sqlite3_stmt* stmt = nullptr;
    sqlite3_prepare_v2(db_, sql, -1, &stmt, nullptr);
    sqlite3_bind_int(stmt, 1, min_count);

    std::vector<ProductionPattern> results;
    while (sqlite3_step(stmt) == SQLITE_ROW) {
        results.push_back(readPattern(stmt));
    }
    sqlite3_finalize(stmt);
    return results;
}

std::vector<ProductionPattern> CognitiveEngine::findMatchingPattern(
    const std::string& step_prefix) const {

    std::string like_pattern = "[\"" + step_prefix + "%";
    const char* sql =
        "SELECT * FROM production_patterns WHERE success_count >= 3 "
        "AND steps LIKE ? ORDER BY success_count DESC LIMIT 5";

    sqlite3_stmt* stmt = nullptr;
    sqlite3_prepare_v2(db_, sql, -1, &stmt, nullptr);
    sqlite3_bind_text(stmt, 1, like_pattern.c_str(), -1, SQLITE_TRANSIENT);

    std::vector<ProductionPattern> results;
    while (sqlite3_step(stmt) == SQLITE_ROW) {
        results.push_back(readPattern(stmt));
    }
    sqlite3_finalize(stmt);
    return results;
}

std::optional<ProductionPattern> CognitiveEngine::getPattern(const std::string& name) const {
    const char* sql = "SELECT * FROM production_patterns WHERE pattern_name = ?";
    sqlite3_stmt* stmt = nullptr;
    sqlite3_prepare_v2(db_, sql, -1, &stmt, nullptr);
    sqlite3_bind_text(stmt, 1, name.c_str(), -1, SQLITE_TRANSIENT);

    std::optional<ProductionPattern> result;
    if (sqlite3_step(stmt) == SQLITE_ROW) {
        result = readPattern(stmt);
    }
    sqlite3_finalize(stmt);
    return result;
}

// ═══════════════════════════════════════════════════════════════════════
//  Impasse Detection (SOAR)
// ═══════════════════════════════════════════════════════════════════════

int CognitiveEngine::createImpasse(const std::string& original_goal,
                                    const std::string& stuck_description,
                                    int attempts) {
    auto now = nowMs();
    const char* sql =
        "INSERT INTO impasse_log "
        "(original_goal, stuck_description, attempts, created_at) "
        "VALUES (?, ?, ?, ?)";

    sqlite3_stmt* stmt = nullptr;
    sqlite3_prepare_v2(db_, sql, -1, &stmt, nullptr);
    sqlite3_bind_text(stmt, 1, original_goal.c_str(), -1, SQLITE_TRANSIENT);
    sqlite3_bind_text(stmt, 2, stuck_description.c_str(), -1, SQLITE_TRANSIENT);
    sqlite3_bind_int(stmt, 3, attempts);
    sqlite3_bind_int64(stmt, 4, now);
    sqlite3_step(stmt);
    int id = static_cast<int>(sqlite3_last_insert_rowid(db_));
    sqlite3_finalize(stmt);
    return id;
}

void CognitiveEngine::setImpasseSubgoal(int impasse_id, const std::string& subgoal) {
    const char* sql =
        "UPDATE impasse_log SET subgoal = ?, status = 'investigating' WHERE id = ?";
    sqlite3_stmt* stmt = nullptr;
    sqlite3_prepare_v2(db_, sql, -1, &stmt, nullptr);
    sqlite3_bind_text(stmt, 1, subgoal.c_str(), -1, SQLITE_TRANSIENT);
    sqlite3_bind_int(stmt, 2, impasse_id);
    sqlite3_step(stmt);
    sqlite3_finalize(stmt);
}

void CognitiveEngine::resolveImpasse(int impasse_id, const std::string& resolution) {
    auto now = nowMs();
    const char* sql =
        "UPDATE impasse_log SET resolution = ?, status = 'resolved', resolved_at = ? "
        "WHERE id = ?";
    sqlite3_stmt* stmt = nullptr;
    sqlite3_prepare_v2(db_, sql, -1, &stmt, nullptr);
    sqlite3_bind_text(stmt, 1, resolution.c_str(), -1, SQLITE_TRANSIENT);
    sqlite3_bind_int64(stmt, 2, now);
    sqlite3_bind_int(stmt, 3, impasse_id);
    sqlite3_step(stmt);
    sqlite3_finalize(stmt);
}

std::vector<Impasse> CognitiveEngine::findSimilarImpasse(const std::string& goal) const {
    // Tokenize goal into words >= 3 chars, search by keyword overlap
    std::vector<std::string> words;
    std::istringstream iss(goal);
    std::string word;
    while (iss >> word) {
        // Lowercase
        std::transform(word.begin(), word.end(), word.begin(), ::tolower);
        if (word.size() >= 3) {
            words.push_back(word);
        }
    }
    if (words.empty()) return {};

    // Build OR conditions
    std::string sql = "SELECT * FROM impasse_log WHERE status = 'resolved' AND (";
    std::vector<std::string> params;
    for (size_t i = 0; i < words.size(); ++i) {
        if (i > 0) sql += " OR ";
        sql += "(LOWER(original_goal) LIKE ? OR LOWER(stuck_description) LIKE ?)";
        std::string pattern = "%" + words[i] + "%";
        params.push_back(pattern);
        params.push_back(pattern);
    }
    sql += ") ORDER BY resolved_at DESC LIMIT 5";

    sqlite3_stmt* stmt = nullptr;
    sqlite3_prepare_v2(db_, sql.c_str(), -1, &stmt, nullptr);
    for (int i = 0; i < static_cast<int>(params.size()); ++i) {
        sqlite3_bind_text(stmt, i + 1, params[i].c_str(), -1, SQLITE_TRANSIENT);
    }

    std::vector<Impasse> results;
    while (sqlite3_step(stmt) == SQLITE_ROW) {
        results.push_back(readImpasse(stmt));
    }
    sqlite3_finalize(stmt);
    return results;
}

std::vector<Impasse> CognitiveEngine::getOpenImpasses() const {
    const char* sql =
        "SELECT * FROM impasse_log WHERE status != 'resolved' ORDER BY created_at DESC";
    sqlite3_stmt* stmt = nullptr;
    sqlite3_prepare_v2(db_, sql, -1, &stmt, nullptr);

    std::vector<Impasse> results;
    while (sqlite3_step(stmt) == SQLITE_ROW) {
        results.push_back(readImpasse(stmt));
    }
    sqlite3_finalize(stmt);
    return results;
}

std::optional<Impasse> CognitiveEngine::getImpasse(int id) const {
    const char* sql = "SELECT * FROM impasse_log WHERE id = ?";
    sqlite3_stmt* stmt = nullptr;
    sqlite3_prepare_v2(db_, sql, -1, &stmt, nullptr);
    sqlite3_bind_int(stmt, 1, id);

    std::optional<Impasse> result;
    if (sqlite3_step(stmt) == SQLITE_ROW) {
        result = readImpasse(stmt);
    }
    sqlite3_finalize(stmt);
    return result;
}

} // namespace wizard::index
