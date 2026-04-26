#pragma once

#include "team_workflow_state.h"

#include <cstdlib>
#include <string>
#include <vector>

namespace team_app {

inline std::vector<std::string> activeWorkerIds(const TeamWorkflowState& state) {
    return workerIdsForCount(state.active_worker_count);
}

inline WorkerSubplanState::LaneStateSnapshot makeLaneStateSnapshot(
    const std::string& worker_id,
    const std::string& section,
    const std::vector<std::string>& dependencies) {
    WorkerSubplanState::LaneStateSnapshot snapshot;
    snapshot.goal = "Deliver " + worker_id + "'s assigned lane without broad re-discovery.";
    snapshot.owned_scope = trimCopy(section);
    snapshot.dependencies = dependencies;
    snapshot.verification_target =
        "Produce one concrete artifact for this lane and run the focused verification named in the contract.";
    snapshot.strongest_evidence = "Erasmus assigned this scope in the approved team plan.";
    snapshot.open_blocker =
        dependencies.empty() ? std::string{} : "Wait for dependencies only if they block the owned lane.";
    snapshot.current_round = 1;
    snapshot.round_objective = "Bind scope and produce the first concrete artifact.";
    snapshot.convergence_status = "needs_rework";
    return snapshot;
}

inline unsigned long long envUnsignedLongLongOrDefault(const char* name,
                                                       unsigned long long fallback) {
    const char* raw = std::getenv(name);
    if (!raw || !*raw) {
        return fallback;
    }
    try {
        return std::stoull(raw);
    } catch (...) {
        return fallback;
    }
}

inline double envDoubleOrDefault(const char* name, double fallback) {
    const char* raw = std::getenv(name);
    if (!raw || !*raw) {
        return fallback;
    }
    try {
        return std::stod(raw);
    } catch (...) {
        return fallback;
    }
}

}  // namespace team_app
