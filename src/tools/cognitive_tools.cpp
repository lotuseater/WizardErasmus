#include "tools/cognitive_tools.h"
#include "tools/tool_base.h"

#include <nlohmann/json.hpp>
#include <spdlog/spdlog.h>

#include <format>
#include <algorithm>
#include <cmath>

namespace wizard::tools {

using ai::ToolResult;
using ai::json;
using index::CognitiveEngine;

namespace {

std::shared_ptr<CognitiveEngine> g_cog;

// ═══════════════════════════════════════════════════════════════════════
//  BAYESIAN CONFIDENCE (Jaynes Ch. 4)
// ═══════════════════════════════════════════════════════════════════════

ToolResult bayesianConfidence(const json& input) {
    if (!g_cog || !g_cog->isOpen()) return {false, "Cognitive engine not initialized", {}};

    auto task = input.value("task", "");
    auto session_id = input.value("session_id", "default");
    auto hypotheses_arr = input.value("hypotheses", json::array());

    if (task.empty()) return {false, "task is required", {}};

    // Parse hypotheses: [{name, prior_db}, ...]
    std::vector<std::pair<std::string, double>> hyps;
    for (const auto& h : hypotheses_arr) {
        hyps.emplace_back(h.value("name", ""), h.value("prior_db", 0.0));
    }

    // Jaynes: always enumerate at least 2 hypotheses
    if (hyps.size() < 2) {
        std::string h_name = hyps.empty() ? task : hyps[0].first;
        double h_prior = hyps.empty() ? 0.0 : hyps[0].second;
        hyps.clear();
        hyps.emplace_back(h_name, h_prior);
        hyps.emplace_back("Not: " + h_name, -h_prior);
    }

    // Create in DB
    auto ids = g_cog->createHypothesisSet(session_id, task, hyps);

    // Apply evidence
    auto evidence_arr = input.value("evidence", json::array());
    json results = json::array();

    for (size_t i = 0; i < hyps.size() && i < ids.size(); ++i) {
        double current_db = hyps[i].second;

        for (const auto& ev : evidence_arr) {
            std::string target = ev.value("supports_hypothesis", hyps[0].first);
            double strength = ev.value("strength_db", 3.0);
            double likelihood = (target == hyps[i].first)
                ? strength
                : -strength / std::max(static_cast<int>(hyps.size()) - 1, 1);

            auto updated = g_cog->updateHypothesisEvidence(
                ids[i], ev.value("description", "evidence"), likelihood);
            current_db = updated.current_db;
        }

        const char* level = CognitiveEngine::dbToLevel(current_db);
        results.push_back({
            {"hypothesis", hyps[i].first},
            {"prior_db", std::round(hyps[i].second * 10) / 10},
            {"posterior_db", std::round(current_db * 10) / 10},
            {"level", level},
            {"id", ids[i]},
        });
    }

    // Sort by posterior_db descending
    std::sort(results.begin(), results.end(),
              [](const json& a, const json& b) {
                  return a["posterior_db"].get<double>() > b["posterior_db"].get<double>();
              });

    // Recommendation based on separation
    double best_db = results[0]["posterior_db"].get<double>();
    double second_db = results.size() > 1 ? results[1]["posterior_db"].get<double>() : -999.0;
    double separation = best_db - second_db;
    std::string best_name = results[0]["hypothesis"].get<std::string>();
    std::string second_name = results.size() > 1
        ? results[1]["hypothesis"].get<std::string>() : "?";

    std::string recommendation;
    if (best_db < 0) {
        recommendation = "STOP -- no hypothesis has positive evidence. Gather more information.";
    } else if (separation < 6) {
        recommendation = std::format(
            "UNCERTAIN -- top hypotheses within {:.0f} db. "
            "Seek evidence to distinguish '{}' from '{}'.",
            separation, best_name, second_name);
    } else if (best_db > 10) {
        recommendation = std::format(
            "PROCEED -- '{}' strongly supported ({:.0f} db).", best_name, best_db);
    } else {
        recommendation = std::format(
            "CAUTION -- '{}' moderately supported ({:.0f} db).", best_name, best_db);
    }

    // Log for calibration
    g_cog->logCalibration(best_db, CognitiveEngine::dbToLevel(best_db), task);

    std::string text = std::format(
        "Bayesian analysis for '{}':\n"
        "  Best: {} ({:.1f} db)\n"
        "  Separation: {:.1f} db\n"
        "  {}\n",
        task, best_name, best_db, separation, recommendation);

    return {true, text, {
        {"hypotheses", results},
        {"best", best_name},
        {"separation_db", std::round(separation * 10) / 10},
        {"recommendation", recommendation},
        {"jaynes_note", "Evidence in decibels: +10db=10:1 odds, +20db=100:1, +30db=1000:1"},
    }};
}

// ═══════════════════════════════════════════════════════════════════════
//  UPDATE EVIDENCE
// ═══════════════════════════════════════════════════════════════════════

ToolResult updateEvidence(const json& input) {
    if (!g_cog || !g_cog->isOpen()) return {false, "Cognitive engine not initialized", {}};

    int h_id = input.value("hypothesis_id", 0);
    auto evidence = input.value("evidence", "");
    double strength = input.value("strength_db", 3.0);

    if (h_id <= 0) return {false, "hypothesis_id is required", {}};
    if (evidence.empty()) return {false, "evidence is required", {}};

    auto h = g_cog->updateHypothesisEvidence(h_id, evidence, strength);
    if (h.id == 0) return {false, "Hypothesis not found", {}};

    return {true,
            std::format("Updated '{}': {:.1f} db -> {:.1f} db ({})",
                        h.hypothesis, h.prior_db, h.current_db,
                        CognitiveEngine::dbToLevel(h.current_db)),
            {{"hypothesis", h.hypothesis},
             {"prior_db", h.prior_db},
             {"current_db", std::round(h.current_db * 100) / 100},
             {"level", CognitiveEngine::dbToLevel(h.current_db)}}};
}

// ═══════════════════════════════════════════════════════════════════════
//  RESOLVE HYPOTHESIS
// ═══════════════════════════════════════════════════════════════════════

ToolResult resolveHypothesis(const json& input) {
    if (!g_cog || !g_cog->isOpen()) return {false, "Cognitive engine not initialized", {}};

    int h_id = input.value("hypothesis_id", 0);
    auto outcome = input.value("outcome", "");

    if (h_id <= 0) return {false, "hypothesis_id is required", {}};
    if (outcome.empty()) return {false, "outcome is required (correct/incorrect/partial)", {}};

    g_cog->resolveHypothesis(h_id, outcome);
    return {true,
            std::format("Hypothesis #{} resolved as {}", h_id, outcome),
            {{"hypothesis_id", h_id}, {"outcome", outcome}}};
}

// ═══════════════════════════════════════════════════════════════════════
//  MULTI-HYPOTHESIS (GoT + Jaynes + CISC)
// ═══════════════════════════════════════════════════════════════════════

ToolResult multiHypothesis(const json& input) {
    if (!g_cog || !g_cog->isOpen()) return {false, "Cognitive engine not initialized", {}};

    auto problem = input.value("problem", "");
    auto hypotheses_arr = input.value("hypotheses", json::array());

    if (hypotheses_arr.size() < 2) {
        return {false,
                "Jaynes principle: ALWAYS enumerate at least 2 hypotheses. "
                "What alternative explanations exist?", {}};
    }

    json scored = json::array();
    for (const auto& h : hypotheses_arr) {
        double prior = h.value("prior_db", 0.0);
        double total_db = prior;
        json evidence_log = json::array();

        // Evidence for
        auto ev_for = h.value("evidence_for", json::array());
        if (ev_for.is_array()) {
            for (const auto& e : ev_for) {
                double strength = 3.0;
                std::string desc;
                if (e.is_object()) {
                    strength = e.value("strength_db", 3.0);
                    desc = e.value("description", "");
                } else if (e.is_string()) {
                    desc = e.get<std::string>();
                }
                total_db += strength;
                evidence_log.push_back(std::format("+{:.0f}db: {}", strength, desc));
            }
        }

        // Evidence against
        auto ev_against = h.value("evidence_against", json::array());
        if (ev_against.is_array()) {
            for (const auto& e : ev_against) {
                double strength = 3.0;
                std::string desc;
                if (e.is_object()) {
                    strength = e.value("strength_db", 3.0);
                    desc = e.value("description", "");
                } else if (e.is_string()) {
                    desc = e.get<std::string>();
                }
                total_db -= strength;
                evidence_log.push_back(std::format("-{:.0f}db: {}", strength, desc));
            }
        }

        double probability = CognitiveEngine::dbToProbability(total_db);

        scored.push_back({
            {"hypothesis", h.value("name", "unnamed")},
            {"reasoning", h.value("reasoning", "")},
            {"prior_db", std::round(prior * 10) / 10},
            {"posterior_db", std::round(total_db * 10) / 10},
            {"probability", std::round(probability * 1000) / 1000},
            {"evidence_log", evidence_log},
            {"level", CognitiveEngine::dbToLevel(total_db)},
        });
    }

    // Sort by posterior descending
    std::sort(scored.begin(), scored.end(),
              [](const json& a, const json& b) {
                  return a["posterior_db"].get<double>() > b["posterior_db"].get<double>();
              });

    auto& best = scored[0];
    double best_db = best["posterior_db"].get<double>();
    double second_db = scored.size() > 1 ? scored[1]["posterior_db"].get<double>() : -999.0;
    double separation = best_db - second_db;

    // CISC: Confidence-Informed Self-Consistency (ACL 2025)
    double total_weight = 0;
    for (auto& h : scored) {
        total_weight += h["probability"].get<double>();
    }
    if (total_weight > 0) {
        for (auto& h : scored) {
            h["cisc_weight"] = std::round(h["probability"].get<double>() / total_weight * 1000) / 1000;
        }
    }
    double agreement = total_weight > 0
        ? best["probability"].get<double>() / total_weight : 0.0;

    // Action recommendation
    std::string action;
    std::string best_name = best["hypothesis"].get<std::string>();
    std::string second_name = scored.size() > 1
        ? scored[1]["hypothesis"].get<std::string>() : "?";

    json result = {
        {"status", "ok"},
        {"problem", problem},
        {"hypotheses", scored},
        {"best", best_name},
        {"separation_db", std::round(separation * 10) / 10},
        {"cisc_agreement", std::round(agreement * 1000) / 1000},
    };

    if (separation < 3) {
        action = "INVESTIGATE -- hypotheses too close. Find distinguishing evidence.";
        result["distinguishing_question"] = std::format(
            "What test would distinguish '{}' from '{}'?", best_name, second_name);
    } else if (separation < 10) {
        action = std::format("LEAN TOWARD '{}' but verify before committing.", best_name);
    } else {
        action = std::format("COMMIT to '{}' -- strong separation ({:.0f} db).",
                             best_name, separation);
    }

    // Jaynes deception check: all hypotheses unlikely?
    bool all_unlikely = true;
    for (const auto& h : scored) {
        if (h["posterior_db"].get<double>() >= -3) { all_unlikely = false; break; }
    }
    if (all_unlikely) {
        action = "ALL hypotheses unlikely (< -3 db). You may be missing the real explanation. "
                 "Step back and reconsider the problem from scratch.";
    }

    result["action"] = action;

    if (agreement < 0.4) {
        result["cisc_action"] = "LOW AGREEMENT -- hypotheses are split. Need more evidence.";
    } else if (agreement > 0.7) {
        result["cisc_action"] = "HIGH AGREEMENT -- strong consensus on best hypothesis.";
    }

    std::string text = std::format(
        "Multi-hypothesis analysis:\n"
        "  Problem: {}\n"
        "  Best: {} ({:.1f} db, {:.1f}%)\n"
        "  Separation: {:.1f} db | CISC agreement: {:.1f}%\n"
        "  Action: {}\n",
        problem, best_name, best_db,
        CognitiveEngine::dbToProbability(best_db) * 100,
        separation, agreement * 100, action);

    return {true, text, result};
}

// ═══════════════════════════════════════════════════════════════════════
//  RECORD PROCEDURE (ACT-R production compilation)
// ═══════════════════════════════════════════════════════════════════════

ToolResult recordProcedure(const json& input) {
    if (!g_cog || !g_cog->isOpen()) return {false, "Cognitive engine not initialized", {}};

    auto pattern_name = input.value("pattern_name", "");
    auto steps = input.value("steps", json::array());
    bool success = input.value("success", true);
    int duration = input.value("duration_ms", 0);

    if (pattern_name.empty()) return {false, "pattern_name is required", {}};
    if (steps.empty()) return {false, "steps are required", {}};

    if (!success) {
        g_cog->recordPatternFailure(pattern_name);
        return {true,
                std::format("Recorded failure for pattern '{}'", pattern_name),
                {{"pattern", pattern_name}, {"recorded", "failure"}}};
    }

    // Serialize steps to JSON string
    auto steps_json = steps.dump();

    auto pre = input.value("preconditions", json::array());
    auto post = input.value("postconditions", json::array());

    auto result = g_cog->recordPatternStep(
        pattern_name, steps_json, duration,
        pre.empty() ? "" : pre.dump(),
        post.empty() ? "" : post.dump());

    return {true, result.message,
            {{"pattern", result.pattern},
             {"count", result.count},
             {"compiled", result.compiled}}};
}

// ═══════════════════════════════════════════════════════════════════════
//  RECALL PROCEDURE
// ═══════════════════════════════════════════════════════════════════════

ToolResult recallProcedure(const json& input) {
    if (!g_cog || !g_cog->isOpen()) return {false, "Cognitive engine not initialized", {}};

    auto query = input.value("query", "");
    if (query.empty()) return {false, "query is required", {}};

    // Try exact name match
    auto exact = g_cog->getPattern(query);
    if (exact && exact->isCompiled()) {
        return {true,
                std::format("Compiled procedure '{}' found ({} successes). Follow these steps.",
                            exact->pattern_name, exact->success_count),
                {{"found", true},
                 {"pattern", exact->pattern_name},
                 {"steps", json::parse(exact->steps)},
                 {"success_count", exact->success_count},
                 {"fail_count", exact->fail_count}}};
    }

    // Try prefix match
    auto prefix_matches = g_cog->findMatchingPattern(query);
    if (!prefix_matches.empty()) {
        json matches = json::array();
        for (const auto& p : prefix_matches) {
            matches.push_back({
                {"pattern", p.pattern_name},
                {"steps", json::parse(p.steps)},
                {"success_count", p.success_count},
            });
        }
        return {true,
                std::format("Found {} matching procedures", prefix_matches.size()),
                {{"found", true}, {"matches", matches}}};
    }

    return {true,
            std::format("No compiled procedure found for '{}'. Proceed manually and record steps.",
                        query),
            {{"found", false}}};
}

// ═══════════════════════════════════════════════════════════════════════
//  DETECT IMPASSE (SOAR)
// ═══════════════════════════════════════════════════════════════════════

ToolResult detectImpasse(const json& input) {
    if (!g_cog || !g_cog->isOpen()) return {false, "Cognitive engine not initialized", {}};

    auto goal = input.value("original_goal", "");
    auto stuck = input.value("stuck_on", "");
    int attempts = input.value("attempts", 3);
    auto approaches = input.value("approaches_tried", json::array());

    if (goal.empty()) return {false, "original_goal is required", {}};
    if (stuck.empty()) return {false, "stuck_on is required", {}};

    // Check for similar past impasses
    auto past = g_cog->findSimilarImpasse(goal);
    json past_resolutions = json::array();
    for (const auto& p : past) {
        if (!p.resolution.empty()) {
            past_resolutions.push_back({
                {"past_goal", p.original_goal},
                {"past_stuck", p.stuck_description},
                {"resolution", p.resolution},
            });
        }
    }

    // Create the impasse record
    int impasse_id = g_cog->createImpasse(goal, stuck, attempts);

    // Generate subgoal suggestions by domain
    json subgoals = json::array();
    std::string stuck_lower = stuck;
    std::transform(stuck_lower.begin(), stuck_lower.end(), stuck_lower.begin(), ::tolower);

    auto contains = [&](const std::vector<std::string>& keywords) {
        for (const auto& k : keywords) {
            if (stuck_lower.find(k) != std::string::npos) return true;
        }
        return false;
    };

    if (contains({"compile", "build", "link", "cmake"})) {
        subgoals = {"Isolate the exact error: which file, which line?",
                    "Check if dependencies are installed and correct version",
                    "Try building with verbose output to see full error chain",
                    "Search project memories for similar build issues"};
    } else if (contains({"test", "assert", "fail", "expect"})) {
        subgoals = {"Run the single failing test in isolation with verbose output",
                    "Check what the test actually expects vs what it gets",
                    "Verify test fixtures/setup are correct",
                    "Check if the test worked before and what changed"};
    } else if (contains({"crash", "segfault", "exception", "error"})) {
        subgoals = {"Get the exact error message and stack trace",
                    "Reproduce with minimal input",
                    "Check if the error is in our code or a dependency",
                    "Search memories for this exact error"};
    } else {
        subgoals = {
            std::format("Break '{}' into smaller testable steps", stuck),
            "Identify the FIRST step that fails and focus only on that",
            "Search for similar solved problems in memories",
            "Try the simplest possible version of the solution",
        };
    }

    // Past resolutions get top priority
    if (!past_resolutions.empty()) {
        auto first = past_resolutions[0];
        subgoals.insert(subgoals.begin(), std::format(
            "PAST RESOLUTION FOUND: '{}' (for similar problem: '{}')",
            first["resolution"].get<std::string>(),
            first["past_stuck"].get<std::string>()));
    }

    std::string action_msg = std::format(
        "STOP RETRYING after {} attempts. "
        "Create a subgoal to investigate WHY '{}' is happening. "
        "Resolve the subgoal first, then return to the original goal.",
        attempts, stuck);

    std::string text = std::format(
        "Impasse detected (#{}):\n"
        "  Goal: {}\n"
        "  Stuck on: {}\n"
        "  Attempts: {}\n"
        "  Past resolutions: {}\n"
        "  Action: {}\n",
        impasse_id, goal, stuck, attempts,
        past_resolutions.size(), action_msg);

    return {true, text, {
        {"impasse_id", impasse_id},
        {"attempts", attempts},
        {"approaches_tried", approaches},
        {"past_resolutions", past_resolutions},
        {"subgoal_suggestions", subgoals},
        {"action", action_msg},
    }};
}

// ═══════════════════════════════════════════════════════════════════════
//  RESOLVE IMPASSE
// ═══════════════════════════════════════════════════════════════════════

ToolResult resolveImpasseTool(const json& input) {
    if (!g_cog || !g_cog->isOpen()) return {false, "Cognitive engine not initialized", {}};

    int impasse_id = input.value("impasse_id", 0);
    auto resolution = input.value("resolution", "");
    auto subgoal = input.value("subgoal_used", "");

    if (impasse_id <= 0) return {false, "impasse_id is required", {}};
    if (resolution.empty()) return {false, "resolution is required", {}};

    if (!subgoal.empty()) {
        g_cog->setImpasseSubgoal(impasse_id, subgoal);
    }
    g_cog->resolveImpasse(impasse_id, resolution);

    return {true,
            std::format("Impasse #{} resolved. Solution saved.", impasse_id),
            {{"impasse_id", impasse_id}, {"resolution", resolution}}};
}

// ═══════════════════════════════════════════════════════════════════════
//  CALIBRATION STATS
// ═══════════════════════════════════════════════════════════════════════

ToolResult calibrationStats(const json& input) {
    if (!g_cog || !g_cog->isOpen()) return {false, "Cognitive engine not initialized", {}};

    auto domain = input.value("domain", "");
    auto stats = g_cog->getCalibrationStats(domain);

    if (stats.total == 0) {
        return {true, "No resolved calibration entries yet.",
                {{"total", 0}}};
    }

    json by_level = json::object();
    auto addLevel = [&](const std::string& name, const index::CalibrationStats::LevelStats& ls) {
        if (ls.total > 0) {
            by_level[name] = {
                {"total", ls.total},
                {"correct", ls.correct},
                {"accuracy", std::round(ls.accuracy * 1000) / 1000},
            };
        }
    };
    addLevel("HIGH", stats.high);
    addLevel("MEDIUM", stats.medium);
    addLevel("LOW", stats.low);

    std::string text = std::format(
        "Calibration stats ({} predictions):\n", stats.total);
    if (stats.high.total > 0)
        text += std::format("  HIGH:   {}/{} ({:.0f}%)\n",
                            stats.high.correct, stats.high.total, stats.high.accuracy * 100);
    if (stats.medium.total > 0)
        text += std::format("  MEDIUM: {}/{} ({:.0f}%)\n",
                            stats.medium.correct, stats.medium.total, stats.medium.accuracy * 100);
    if (stats.low.total > 0)
        text += std::format("  LOW:    {}/{} ({:.0f}%)\n",
                            stats.low.correct, stats.low.total, stats.low.accuracy * 100);

    return {true, text,
            {{"total", stats.total}, {"by_level", by_level}}};
}

} // anonymous namespace

// ═══════════════════════════════════════════════════════════════════════
//  TOOL REGISTRATION
// ═══════════════════════════════════════════════════════════════════════

void registerCognitiveTools(
    ai::ToolRegistry& registry,
    std::shared_ptr<security::Governor> governor,
    std::shared_ptr<index::CognitiveEngine> engine) {

    g_cog = std::move(engine);

    // ── bayesian_confidence ────────────────────────────────────────
    registry.registerTool(makeGovernedTool(
        "bayesian_confidence",
        "Evaluate competing hypotheses using Bayesian reasoning (Jaynes Ch. 4). "
        "Evidence measured in decibels: +10db = 10:1 odds, +20db = 100:1. "
        "AUTO-INVOKE when: choosing between approaches, uncertain about cause/solution.",
        json{
            {"type", "object"},
            {"properties", {
                {"task", {{"type", "string"}, {"description", "What decision/diagnosis is being evaluated"}}},
                {"hypotheses", {{"type", "array"}, {"items", {{"type", "object"}}},
                                {"description", "List of {name, prior_db} — at least 2 required (Jaynes)"}}},
                {"evidence", {{"type", "array"}, {"items", {{"type", "object"}}},
                              {"description", "List of {description, supports_hypothesis, strength_db}"}}},
                {"session_id", {{"type", "string"}, {"description", "Session ID for tracking"}}},
            }},
            {"required", json::array({"task", "hypotheses"})},
        },
        governor, bayesianConfidence
    ));

    // ── update_evidence ────────────────────────────────────────────
    registry.registerTool(makeGovernedTool(
        "update_evidence",
        "Update a running Bayesian hypothesis with new evidence. "
        "AUTO-INVOKE when: new information arrives relevant to an active hypothesis.",
        json{
            {"type", "object"},
            {"properties", {
                {"hypothesis_id", {{"type", "integer"}, {"description", "ID of hypothesis to update"}}},
                {"evidence", {{"type", "string"}, {"description", "What was observed"}}},
                {"strength_db", {{"type", "number"}, {"description", "Strength: 3=weak, 6=moderate, 10=strong, 20=decisive"}}},
            }},
            {"required", json::array({"hypothesis_id", "evidence", "strength_db"})},
        },
        governor, updateEvidence
    ));

    // ── resolve_hypothesis ─────────────────────────────────────────
    registry.registerTool(makeGovernedTool(
        "resolve_hypothesis",
        "Mark a hypothesis as resolved with its actual outcome. Critical for calibration tracking. "
        "AUTO-INVOKE when: the actual cause/solution is discovered.",
        json{
            {"type", "object"},
            {"properties", {
                {"hypothesis_id", {{"type", "integer"}, {"description", "ID to resolve"}}},
                {"outcome", {{"type", "string"}, {"enum", {"correct", "incorrect", "partial"}},
                             {"description", "Was the hypothesis correct?"}}},
            }},
            {"required", json::array({"hypothesis_id", "outcome"})},
        },
        governor, resolveHypothesis
    ));

    // ── multi_hypothesis ───────────────────────────────────────────
    registry.registerTool(makeGovernedTool(
        "multi_hypothesis",
        "Generate and evaluate multiple hypotheses (GoT + Jaynes + CISC). "
        "NEVER commit to a single explanation without this. "
        "AUTO-INVOKE when: debugging unclear cause, test failures, surprising results.",
        json{
            {"type", "object"},
            {"properties", {
                {"problem", {{"type", "string"}, {"description", "The problem or decision"}}},
                {"hypotheses", {{"type", "array"}, {"items", {{"type", "object"}}},
                                {"description", "List of {name, reasoning, prior_db, evidence_for, evidence_against}"}}},
                {"context", {{"type", "string"}, {"description", "Error messages, code snippets, etc."}}},
            }},
            {"required", json::array({"problem", "hypotheses"})},
        },
        governor, multiHypothesis
    ));

    // ── record_procedure ───────────────────────────────────────────
    registry.registerTool(makeGovernedTool(
        "record_procedure",
        "Record a successful multi-step procedure for ACT-R production compilation. "
        "After 3+ successes, becomes a compiled procedure recalled instantly. "
        "AUTO-INVOKE when: completing a recurring multi-step task.",
        json{
            {"type", "object"},
            {"properties", {
                {"pattern_name", {{"type", "string"}, {"description", "Short name (e.g. 'fix_cmake_build')"}}},
                {"steps", {{"type", "array"}, {"items", {{"type", "string"}}},
                           {"description", "Ordered list of steps taken"}}},
                {"success", {{"type", "boolean"}, {"description", "Did the procedure succeed?"}}},
                {"duration_ms", {{"type", "integer"}, {"description", "How long it took (optional)"}}},
                {"preconditions", {{"type", "array"}, {"items", {{"type", "string"}}},
                                   {"description", "What must be true for this procedure to work"}}},
                {"postconditions", {{"type", "array"}, {"items", {{"type", "string"}}},
                                    {"description", "What is true after successful execution"}}},
            }},
            {"required", json::array({"pattern_name", "steps"})},
        },
        governor, recordProcedure
    ));

    // ── recall_procedure ───────────────────────────────────────────
    registry.registerTool(makeGovernedTool(
        "recall_procedure",
        "Look up a compiled procedure by name or step prefix. "
        "AUTO-INVOKE when: starting a task that might have a known procedure.",
        json{
            {"type", "object"},
            {"properties", {
                {"query", {{"type", "string"}, {"description", "Pattern name or first step to search for"}}},
            }},
            {"required", json::array({"query"})},
        },
        governor, recallProcedure
    ));

    // ── detect_impasse ─────────────────────────────────────────────
    registry.registerTool(makeGovernedTool(
        "detect_impasse",
        "Detect and manage an impasse (SOAR). When stuck 3+ times, STOP retrying and "
        "decompose into a solvable subgoal. Searches past resolutions for learning. "
        "AUTO-INVOKE when: 3+ failed attempts, circular reasoning detected.",
        json{
            {"type", "object"},
            {"properties", {
                {"original_goal", {{"type", "string"}, {"description", "What you were trying to achieve"}}},
                {"stuck_on", {{"type", "string"}, {"description", "What specifically is blocking"}}},
                {"attempts", {{"type", "integer"}, {"description", "How many times you've tried"}}},
                {"approaches_tried", {{"type", "array"}, {"items", {{"type", "string"}}},
                                      {"description", "List of approaches already attempted"}}},
            }},
            {"required", json::array({"original_goal", "stuck_on", "attempts"})},
        },
        governor, detectImpasse
    ));

    // ── resolve_impasse ────────────────────────────────────────────
    registry.registerTool(makeGovernedTool(
        "resolve_impasse",
        "Record the resolution of an impasse. Saves the solution as procedural memory. "
        "AUTO-INVOKE when: a previously-stuck problem is solved.",
        json{
            {"type", "object"},
            {"properties", {
                {"impasse_id", {{"type", "integer"}, {"description", "ID from detect_impasse"}}},
                {"resolution", {{"type", "string"}, {"description", "How the impasse was resolved"}}},
                {"subgoal_used", {{"type", "string"}, {"description", "What subgoal led to resolution"}}},
            }},
            {"required", json::array({"impasse_id", "resolution"})},
        },
        governor, resolveImpasseTool
    ));

    // ── calibration_stats ──────────────────────────────────────────
    registry.registerTool(makeGovernedTool(
        "calibration_stats",
        "Compute calibration statistics: how accurate are confidence predictions? "
        "Shows accuracy per confidence level (HIGH/MEDIUM/LOW).",
        json{
            {"type", "object"},
            {"properties", {
                {"domain", {{"type", "string"}, {"description", "Filter by domain (optional)"}}},
            }},
            {"required", json::array()},
        },
        governor, calibrationStats
    ));

    spdlog::info("Registered 9 cognitive tools (Bayesian, ACT-R, SOAR, Calibration)");
}

} // namespace wizard::tools
