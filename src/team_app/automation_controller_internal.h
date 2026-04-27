#pragma once

#include "automation_controller.h"
#include "team_types.h"

#include <optional>

namespace team_app::automation_controller_internal {

constexpr char kContractSchemaName[] = "automation_contract_v1";
constexpr unsigned long long kDefaultBeaconHeartbeatMs = 2000ULL;
constexpr unsigned long long kDefaultBeaconStaleMs = 15000ULL;
constexpr unsigned long long kDefaultBeaconWriteThrottleMs = 750ULL;
constexpr std::size_t kSummaryExcerptMaxChars = 280U;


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

inline std::string utf8PathString(const std::filesystem::path& path) {
    const std::u8string value = path.u8string();
    return std::string(value.begin(), value.end());
}

inline unsigned long long envUnsignedLongLongOrDefault(const char* name,
                                                unsigned long long fallback) {
    if (const char* env = std::getenv(name)) {
        std::string value = team_app::trimCopy(std::string(env));
        if (!value.empty()) {
            try {
                return static_cast<unsigned long long>(std::stoull(value));
            } catch (...) {
            }
        }
    }
    return fallback;
}

inline std::string headExcerpt(const std::string& text, std::size_t max_chars, bool& truncated) {
    if (text.size() <= max_chars) {
        truncated = false;
        return text;
    }
    truncated = true;
    return text.substr(0, max_chars);
}

inline std::filesystem::path beaconPath() {
    return team_app::beaconPathPortable();
}

} // namespace team_app::automation_controller_internal
