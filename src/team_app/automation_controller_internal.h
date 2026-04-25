#pragma once

#include "automation_controller.h"
#include "team_types.h"

#include <optional>

namespace team_app::automation_controller_internal {

const nlohmann::json* findManagedTerminalEntryForAgent(
    const nlohmann::json& managed_terminals,
    const std::string& agent_id);

std::size_t snapshotTerminalTabCount(const nlohmann::json& snapshot);

void repairTaskStateWorkerCounts(nlohmann::json& snapshot,
                                 nlohmann::json& task_state,
                                 const TeamWorkflowState& wf);

nlohmann::json repairSnapshotSelection(nlohmann::json snapshot);

std::filesystem::path claimedAutomationCommandPath(
    const std::filesystem::path& command_path);

std::optional<std::filesystem::path> tryClaimAutomationCommand(
    const std::filesystem::path& command_path,
    const std::filesystem::path& events_path,
    unsigned long long now_ms);

std::optional<std::string> readClaimedAutomationCommand(
    const std::filesystem::path& claimed_path,
    const std::filesystem::path& events_path,
    unsigned long long now_ms);

std::optional<std::string> readAutomationCommandDirect(
    const std::filesystem::path& command_path,
    const std::filesystem::path& events_path,
    unsigned long long now_ms);

} // namespace team_app::automation_controller_internal
