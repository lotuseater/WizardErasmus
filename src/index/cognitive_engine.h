#pragma once

#include <string>
#include <vector>
#include <optional>
#include <cstdint>
#include <cmath>
#include <filesystem>

struct sqlite3;
struct sqlite3_stmt;

namespace wizard::index {

// ═══════════════════════════════════════════════════════════════════════
//  Data structures — mirrors Python wizard_db.py schema
// ═══════════════════════════════════════════════════════════════════════

struct Hypothesis {
    int id = 0;
    std::string session_id;
    std::string task_context;
    std::string hypothesis;     // name
    double prior_db = 0.0;
    double current_db = 0.0;
    std::string evidence_log;   // JSON array
    std::string status = "active";  // active | resolved
    std::string outcome;        // correct | incorrect | partial
    int64_t created_at = 0;
    int64_t resolved_at = 0;
};

struct CalibrationEntry {
    int id = 0;
    double predicted_db = 0.0;
    std::string predicted_level; // HIGH | MEDIUM | LOW
    std::string actual_outcome;
    std::string action_description;
    std::string domain;
    int64_t created_at = 0;
    int64_t resolved_at = 0;
};

struct ProductionPattern {
    int id = 0;
    std::string pattern_name;
    std::string steps;           // JSON array
    std::string preconditions;   // JSON array (Curry-Howard signature)
    std::string postconditions;  // JSON array
    int success_count = 0;
    int fail_count = 0;
    int avg_duration_ms = 0;
    int64_t last_used = 0;
    std::string compiled_from;
    int64_t created_at = 0;

    bool isCompiled() const {
        return success_count >= 3 && (fail_count * 2) < success_count;
    }
};

struct Impasse {
    int id = 0;
    std::string original_goal;
    std::string stuck_description;
    int attempts = 0;
    std::string subgoal;
    std::string resolution;
    std::string status = "open";  // open | investigating | resolved
    int64_t created_at = 0;
    int64_t resolved_at = 0;
};

// Result types for tool responses
struct HypothesisResult {
    std::string hypothesis;
    double prior_db = 0.0;
    double posterior_db = 0.0;
    std::string level;  // HIGH | MEDIUM | LOW
    int id = 0;
};

struct PatternRecordResult {
    std::string pattern;
    int count = 0;
    bool compiled = false;
    std::string message;
};

struct CalibrationStats {
    int total = 0;
    struct LevelStats {
        int total = 0;
        int correct = 0;
        double accuracy = 0.0;
    };
    LevelStats high;
    LevelStats medium;
    LevelStats low;
};

// ═══════════════════════════════════════════════════════════════════════
//  CognitiveEngine — Bayesian confidence, impasse detection,
//  production compilation, calibration tracking
//
//  Ports Python wizard_db.py cognitive operations to C++.
//  Uses the same SQLite schema (wizard_state.db) for interop.
// ═══════════════════════════════════════════════════════════════════════

class CognitiveEngine {
public:
    explicit CognitiveEngine(const std::filesystem::path& db_path);
    ~CognitiveEngine();

    CognitiveEngine(const CognitiveEngine&) = delete;
    CognitiveEngine& operator=(const CognitiveEngine&) = delete;

    bool isOpen() const { return db_ != nullptr; }

    // ── Bayesian Confidence (Jaynes Ch. 4) ──────────────────────────

    // Create a set of competing hypotheses. Returns their IDs.
    std::vector<int> createHypothesisSet(
        const std::string& session_id,
        const std::string& task_context,
        const std::vector<std::pair<std::string, double>>& hypotheses);  // {name, prior_db}

    // Update a hypothesis with new evidence (decibels).
    // Positive = supports, negative = undermines.
    Hypothesis updateHypothesisEvidence(int hypothesis_id,
                                        const std::string& evidence_desc,
                                        double likelihood_db);

    // Resolve a hypothesis: correct / incorrect / partial
    void resolveHypothesis(int hypothesis_id, const std::string& outcome);

    // Get active hypotheses for a session/task
    std::vector<Hypothesis> getHypotheses(
        const std::string& session_id = "",
        const std::string& task_context = "",
        const std::string& status = "active") const;

    // Get a single hypothesis by ID
    std::optional<Hypothesis> getHypothesis(int id) const;

    // ── Calibration Tracking ────────────────────────────────────────

    // Log a confidence prediction
    int logCalibration(double predicted_db, const std::string& predicted_level,
                       const std::string& action, const std::string& domain = "");

    // Record actual outcome
    void resolveCalibration(int cal_id, const std::string& actual_outcome);

    // Compute calibration stats (accuracy per confidence level)
    CalibrationStats getCalibrationStats(const std::string& domain = "") const;

    // ── Production Compilation (ACT-R) ──────────────────────────────

    // Record a successful pattern step. Auto-compiles after 3 successes.
    PatternRecordResult recordPatternStep(
        const std::string& pattern_name,
        const std::string& steps_json,
        int duration_ms = 0,
        const std::string& preconditions_json = "",
        const std::string& postconditions_json = "");

    // Record a pattern failure
    void recordPatternFailure(const std::string& pattern_name);

    // Get all compiled patterns (success_count >= min_count)
    std::vector<ProductionPattern> getCompiledPatterns(int min_count = 3) const;

    // Find patterns matching a step prefix
    std::vector<ProductionPattern> findMatchingPattern(const std::string& step_prefix) const;

    // Get a pattern by exact name
    std::optional<ProductionPattern> getPattern(const std::string& name) const;

    // ── Impasse Detection (SOAR) ────────────────────────────────────

    // Create an impasse record
    int createImpasse(const std::string& original_goal,
                      const std::string& stuck_description,
                      int attempts = 0);

    // Set the subgoal for an impasse
    void setImpasseSubgoal(int impasse_id, const std::string& subgoal);

    // Resolve an impasse with the solution
    void resolveImpasse(int impasse_id, const std::string& resolution);

    // Find past impasses similar to current goal (for learning)
    std::vector<Impasse> findSimilarImpasse(const std::string& goal) const;

    // Get all open (unresolved) impasses
    std::vector<Impasse> getOpenImpasses() const;

    // Get a single impasse by ID
    std::optional<Impasse> getImpasse(int id) const;

    // ── Utility ─────────────────────────────────────────────────────

    // Convert decibels to probability: P = 10^(db/10) / (1 + 10^(db/10))
    static double dbToProbability(double db) {
        double odds = std::pow(10.0, db / 10.0);
        return (odds < 1e15) ? odds / (1.0 + odds) : 1.0;
    }

    // Convert probability to decibels: db = 10 * log10(P / (1 - P))
    static double probabilityToDb(double p) {
        if (p <= 0.0) return -100.0;
        if (p >= 1.0) return 100.0;
        return 10.0 * std::log10(p / (1.0 - p));
    }

    // Confidence level string from db value
    static const char* dbToLevel(double db) {
        if (db > 10.0) return "HIGH";
        if (db > 0.0) return "MEDIUM";
        return "LOW";
    }

    std::filesystem::path dbPath() const { return db_path_; }

private:
    void createSchema();
    int64_t nowMs() const;

    // Helper to read a Hypothesis from a SELECT row
    Hypothesis readHypothesis(sqlite3_stmt* stmt) const;
    ProductionPattern readPattern(sqlite3_stmt* stmt) const;
    Impasse readImpasse(sqlite3_stmt* stmt) const;

    sqlite3* db_ = nullptr;
    std::filesystem::path db_path_;
};

} // namespace wizard::index
