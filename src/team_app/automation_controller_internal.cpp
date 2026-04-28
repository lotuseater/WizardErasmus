#include "automation_controller_internal.h"

#include <chrono>
#include <fstream>
#include <functional>
#include <set>
#include <thread>

#include "platform_utils.h"

namespace team_app::automation_controller_internal {
namespace {

using json = nlohmann::json;

std::size_t snapshotTerminalTabCountImpl(const json& snapshot) {
    if (!snapshot.is_object()) {
        return 0;
    }
    const auto it = snapshot.find("terminal_tab_count");
    if (it == snapshot.end()) {
        return 0;
    }
    if (it->is_number_unsigned()) {
        return static_cast<std::size_t>(it->get<std::uint64_t>());
    }
    if (it->is_number_integer()) {
        const auto value = it->get<std::int64_t>();
        return value > 0 ? static_cast<std::size_t>(value) : 0;
    }
    return 0;
}

bool isPrimaryWorkerIdForSnapshot(const std::string& agent_id) {
    return agent_id.rfind("worker-", 0) == 0;
}

std::size_t visiblePrimaryWorkerCountFromTree(const json& tree_agents) {
    if (!tree_agents.is_array()) {
        return 0;
    }
    for (const auto& root : tree_agents) {
        if (!root.is_object() || trimCopy(root.value("id", std::string{})) != "erasmus") {
            continue;
        }
        const auto children_it = root.find("children");
        if (children_it == root.end() || !children_it->is_array()) {
            continue;
        }
        std::size_t count = 0;
        for (const auto& child : *children_it) {
            if (!child.is_object()) {
                continue;
            }
            if (isPrimaryWorkerIdForSnapshot(trimCopy(child.value("id", std::string{})))) {
                ++count;
            }
        }
        if (count > 0) {
            return count;
        }
    }
    return 0;
}

std::size_t visibleCompletedWorkerCountFromStatuses(const json& statuses) {
    if (!statuses.is_object()) {
        return 0;
    }
    std::size_t count = 0;
    for (auto it = statuses.begin(); it != statuses.end(); ++it) {
        if (!isPrimaryWorkerIdForSnapshot(trimCopy(it.key())) || !it.value().is_string()) {
            continue;
        }
        const std::string status = trimCopy(it.value().get<std::string>());
        if (status == "done" || status == "complete") {
            ++count;
        }
    }
    return count;
}

std::string firstSnapshotAgentCandidate(const json& snapshot) {
    if (!snapshot.is_object()) {
        return {};
    }
    if (const auto tree_it = snapshot.find("tree_agents");
        tree_it != snapshot.end() && tree_it->is_array()) {
        std::function<std::string(const json&)> walk = [&](const json& node) -> std::string {
            if (!node.is_object()) {
                return {};
            }
            const std::string id = trimCopy(node.value("id", std::string{}));
            if (!id.empty()) {
                return id;
            }
            if (const auto child_it = node.find("children");
                child_it != node.end() && child_it->is_array()) {
                for (const auto& child : *child_it) {
                    const std::string child_id = walk(child);
                    if (!child_id.empty()) {
                        return child_id;
                    }
                }
            }
            return {};
        };
        for (const auto& node : *tree_it) {
            const std::string id = walk(node);
            if (!id.empty()) {
                return id;
            }
        }
    }
    if (const auto status_it = snapshot.find("agent_status_by_agent");
        status_it != snapshot.end() && status_it->is_object()) {
        for (auto it = status_it->begin(); it != status_it->end(); ++it) {
            if (it.value().is_string()) {
                const std::string id = trimCopy(it.key());
                if (!id.empty()) {
                    return id;
                }
            }
        }
    }
    return {};
}

void appendAutomationSkipEvent(const std::filesystem::path& events_path,
                               unsigned long long now_ms,
                               const std::string& kind,
                               long long seq,
                               const std::string& detail = {}) {
    std::error_code create_ec;
    std::filesystem::create_directories(events_path.parent_path(), create_ec);
    std::ofstream output(events_path, std::ios::app | std::ios::binary);
    if (!output) {
        return;
    }

    json payload{
        {"ts_ms", now_ms},
        {"kind", kind},
        {"seq", seq},
        {"pid", currentProcessIdPortable()},
    };
    if (!detail.empty()) {
        payload["detail"] = detail;
    }
    output << payload.dump() << '\n';
}

} // namespace

std::size_t snapshotTerminalTabCount(const json& snapshot) {
    return snapshotTerminalTabCountImpl(snapshot);
}

const json* findManagedTerminalEntryForAgent(const json& managed_terminals,
                                             const std::string& agent_id) {
    if (!managed_terminals.is_array() || trimCopy(agent_id).empty()) {
        return nullptr;
    }
    for (const auto& entry : managed_terminals) {
        if (!entry.is_object()) {
            continue;
        }
        if (trimCopy(entry.value("agent_id", std::string{})) == agent_id) {
            return &entry;
        }
    }
    return nullptr;
}

void repairTaskStateWorkerCounts(json& snapshot, json& task_state, const TeamWorkflowState& wf) {
    if (!task_state.is_object()) {
        task_state = json::object();
    }
    const std::size_t visible_worker_count =
        visiblePrimaryWorkerCountFromTree(snapshot.value("tree_agents", json::array()));
    const std::size_t visible_workers_done =
        visibleCompletedWorkerCountFromStatuses(snapshot.value("agent_status_by_agent", json::object()));
    if (!task_state.contains("active_worker_count") ||
        !task_state["active_worker_count"].is_number_integer() ||
        (visible_worker_count > 0 &&
         static_cast<std::size_t>(task_state.value("active_worker_count", 0)) != visible_worker_count)) {
        task_state["active_worker_count"] =
            visible_worker_count > 0 ? visible_worker_count : wf.active_worker_count;
    }
    if (!task_state.contains("workers_done") ||
        !task_state["workers_done"].is_number_integer() ||
        (visible_workers_done > 0 &&
         static_cast<std::size_t>(task_state.value("workers_done", 0)) < visible_workers_done)) {
        task_state["workers_done"] =
            visible_workers_done > 0 ? visible_workers_done : wf.workers_done;
    }
}

json repairSnapshotSelection(json snapshot) {
    if (!snapshot.is_object()) {
        return snapshot;
    }
    if (snapshotTerminalTabCountImpl(snapshot) == 0) {
        return snapshot;
    }
    std::string selected_agent = trimCopy(snapshot.value("selected_agent", std::string{}));
    std::string selected_terminal =
        trimCopy(snapshot.value("selected_terminal_id", std::string{}));
    const std::string fallback = firstSnapshotAgentCandidate(snapshot);
    if (selected_agent.empty()) {
        selected_agent = !selected_terminal.empty() ? selected_terminal : fallback;
    }
    if (selected_terminal.empty()) {
        selected_terminal = !selected_agent.empty() ? selected_agent : fallback;
    }
    if (!selected_agent.empty()) {
        snapshot["selected_agent"] = selected_agent;
    }
    if (!selected_terminal.empty()) {
        snapshot["selected_terminal_id"] = selected_terminal;
    }
    return snapshot;
}

std::filesystem::path claimedAutomationCommandPath(const std::filesystem::path& command_path) {
    return command_path.parent_path() /
           (command_path.filename().string() + ".processing." +
            std::to_string(currentProcessIdPortable()));
}

std::optional<std::filesystem::path> tryClaimAutomationCommand(
    const std::filesystem::path& command_path,
    const std::filesystem::path& events_path,
    unsigned long long now_ms) {
    if (command_path.empty()) {
        return std::nullopt;
    }

    const std::filesystem::path claimed_path = claimedAutomationCommandPath(command_path);
    {
        std::error_code stale_ec;
        std::filesystem::remove(claimed_path, stale_ec);
    }

    constexpr int kClaimAttempts = 8;
    for (int attempt = 0; attempt < kClaimAttempts; ++attempt) {
        std::error_code rename_ec;
        std::filesystem::rename(command_path, claimed_path, rename_ec);
        if (!rename_ec) {
            return claimed_path;
        }

        if (rename_ec == std::errc::no_such_file_or_directory) {
            return std::nullopt;
        }

        std::error_code exists_ec;
        const bool still_exists = std::filesystem::exists(command_path, exists_ec);
        if (!still_exists || exists_ec) {
            return std::nullopt;
        }

        if (attempt + 1 < kClaimAttempts) {
            std::this_thread::sleep_for(std::chrono::milliseconds(15));
            continue;
        }

        // Why: command_path.u8string() returns a temporary std::u8string;
        // calling .begin() and .end() on TWO separate temporaries gave
        // iterators into different objects, tripping MSVC debug-STL
        // _Verify_range and crashing the GUI's automation poll-tick (Apr 28
        // user report: GUI crashed inside readAutomationCommandDirect during
        // gemini-paused soak). Save the u8string to a local first, then
        // convert via a single iterator pair from the same container.
        const std::u8string command_path_u8 = command_path.u8string();
        appendAutomationSkipEvent(events_path,
                                  now_ms,
                                  "claim_failed",
                                  -1,
                                  command_path_u8.empty()
                                      ? rename_ec.message()
                                      : (std::string(command_path_u8.begin(),
                                                     command_path_u8.end()) +
                                         " | " + rename_ec.message()));
        return std::nullopt;
    }

    return std::nullopt;
}

std::optional<std::string> readClaimedAutomationCommand(
    const std::filesystem::path& claimed_path,
    const std::filesystem::path& events_path,
    unsigned long long now_ms) {
    constexpr int kReadAttempts = 8;
    for (int attempt = 0; attempt < kReadAttempts; ++attempt) {
        std::ifstream input(claimed_path, std::ios::binary);
        if (input) {
            return std::string((std::istreambuf_iterator<char>(input)),
                               std::istreambuf_iterator<char>());
        }

        if (attempt + 1 < kReadAttempts) {
            std::this_thread::sleep_for(std::chrono::milliseconds(15));
            continue;
        }

        std::error_code exists_ec;
        if (std::filesystem::exists(claimed_path, exists_ec) && !exists_ec) {
            // See `claim_failed` branch above — same temporary-iterator
            // hazard, same fix.
            const std::u8string claimed_path_u8 = claimed_path.u8string();
            appendAutomationSkipEvent(events_path,
                                      now_ms,
                                      "open_failed",
                                      -1,
                                      std::string(claimed_path_u8.begin(),
                                                  claimed_path_u8.end()));
        }
        return std::nullopt;
    }

    return std::nullopt;
}

std::optional<std::string> readAutomationCommandDirect(
    const std::filesystem::path& command_path,
    const std::filesystem::path& events_path,
    unsigned long long now_ms) {
    constexpr int kReadAttempts = 8;
    for (int attempt = 0; attempt < kReadAttempts; ++attempt) {
        std::ifstream input(command_path, std::ios::binary);
        if (input) {
            return std::string((std::istreambuf_iterator<char>(input)),
                               std::istreambuf_iterator<char>());
        }

        if (attempt + 1 < kReadAttempts) {
            std::this_thread::sleep_for(std::chrono::milliseconds(15));
            continue;
        }

        std::error_code exists_ec;
        if (std::filesystem::exists(command_path, exists_ec) && !exists_ec) {
            // See `claim_failed` branch above — same temporary-iterator
            // hazard, same fix.
            const std::u8string command_path_u8 = command_path.u8string();
            appendAutomationSkipEvent(events_path,
                                      now_ms,
                                      "open_failed",
                                      -1,
                                      std::string(command_path_u8.begin(),
                                                  command_path_u8.end()));
        }
        return std::nullopt;
    }

    return std::nullopt;
}

} // namespace team_app::automation_controller_internal
