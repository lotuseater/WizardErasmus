#include "automation_controller.h"

#include <chrono>
#include <cstdio>
#include <cstdlib>
#include <deque>
#include <fstream>
#include <set>
#include <string_view>

#include "platform_utils.h"
#include "team_types.h"

using json = nlohmann::json;

namespace team_app {

namespace {

constexpr char kRestoreStateFileName[] = "session_restore.json";
constexpr char kContractSchemaName[] = "automation_contract_v1";
constexpr unsigned long long kDefaultBeaconHeartbeatMs = 2000ULL;
constexpr unsigned long long kDefaultBeaconStaleMs = 15000ULL;
constexpr unsigned long long kDefaultBeaconWriteThrottleMs = 750ULL;
constexpr std::size_t kSummaryExcerptMaxChars = 280U;

std::string utf8PathString(const std::filesystem::path& path) {
    const std::u8string value = path.u8string();
    return std::string(value.begin(), value.end());
}

json sanitizeJsonForDump(const json& value);

std::string fnv1a64Hex(std::string_view text) {
    std::uint64_t hash = 1469598103934665603ULL;
    for (const unsigned char ch : text) {
        hash ^= static_cast<std::uint64_t>(ch);
        hash *= 1099511628211ULL;
    }
    char buffer[17];
    std::snprintf(buffer, sizeof(buffer), "%016llx",
                  static_cast<unsigned long long>(hash));
    return std::string(buffer);
}

std::string revisionForJsonPayload(const json& payload) {
    return fnv1a64Hex(sanitizeJsonForDump(payload).dump(-1));
}

std::string revisionForTextPayload(std::string_view text) {
    return fnv1a64Hex(text);
}

std::size_t snapshotTerminalTabCount(const json& snapshot) {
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

json repairSnapshotSelection(json snapshot) {
    if (!snapshot.is_object()) {
        return snapshot;
    }
    if (snapshotTerminalTabCount(snapshot) == 0) {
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

bool snapshotSelectionIncoherent(const json& snapshot) {
    if (!snapshot.is_object()) {
        return false;
    }
    return snapshotTerminalTabCount(snapshot) > 0 &&
           trimCopy(snapshot.value("selected_terminal_id", std::string{})).empty();
}

json normalizeSnapshotForInspectRevision(json snapshot) {
    if (!snapshot.is_object()) {
        return snapshot;
    }
    if (auto it = snapshot.find("instance"); it != snapshot.end() && it->is_object()) {
        it->erase("heartbeat_ts");
        it->erase("last_activity_ts");
    }
    if (auto it = snapshot.find("health"); it != snapshot.end() && it->is_object()) {
        it->erase("control_plane_heartbeat_ts");
        if (auto watchdog = it->find("watchdog");
            watchdog != it->end() && watchdog->is_object()) {
            watchdog->erase("network_probe_failures");
        }
    }
    if (auto it = snapshot.find("active_instances");
        it != snapshot.end() && it->is_array()) {
        for (auto& entry : *it) {
            if (!entry.is_object()) {
                continue;
            }
            entry.erase("heartbeat_ts");
            entry.erase("last_activity_ts");
            entry.erase("started_at");
        }
    }
    return snapshot;
}

json sanitizeJsonForDump(const json& value) {
    if (value.is_string()) {
        return sanitizeUtf8(value.get_ref<const std::string&>());
    }
    if (value.is_array()) {
        json sanitized = json::array();
        for (const auto& item : value) {
            sanitized.push_back(sanitizeJsonForDump(item));
        }
        return sanitized;
    }
    if (value.is_object()) {
        json sanitized = json::object();
        for (auto it = value.begin(); it != value.end(); ++it) {
            sanitized[sanitizeUtf8(it.key())] = sanitizeJsonForDump(it.value());
        }
        return sanitized;
    }
    return value;
}

std::filesystem::path defaultRunArtifactRoot() {
    return defaultRunArtifactRootPortable();
}

void appendFile(const std::filesystem::path& path, const std::string& line) {
    if (path.empty()) {
        return;
    }
    std::ofstream out(path, std::ios::binary | std::ios::app);
    if (!out) {
        return;
    }
    out << line << '\n';
}

std::string sanitizeFilePart(std::string value) {
    for (char& ch : value) {
        if (!(std::isalnum(static_cast<unsigned char>(ch)) != 0) &&
            ch != '-' && ch != '_' && ch != '.') {
            ch = '_';
        }
    }
    value = trimCopy(std::move(value));
    return value.empty() ? std::string("run") : value;
}

std::string timestampForFilename() {
    return localTimestampForFilenamePortable();
}

unsigned long long envUnsignedLongLongOrDefault(const char* name,
                                                unsigned long long fallback) {
    if (const char* env = std::getenv(name)) {
        std::string value = trimCopy(std::string(env));
        if (!value.empty()) {
            try {
                return static_cast<unsigned long long>(std::stoull(value));
            } catch (...) {
            }
        }
    }
    return fallback;
}

std::string headExcerpt(const std::string& text, std::size_t max_chars, bool& truncated) {
    if (text.size() <= max_chars) {
        truncated = false;
        return text;
    }
    truncated = true;
    return text.substr(0, max_chars);
}

json parseBeaconInstancesPayload(const std::string& data) {
    if (trimCopy(data).empty()) {
        return json::array();
    }
    try {
        json parsed = json::parse(data);
        if (parsed.is_array()) {
            return parsed;
        }
        if (parsed.is_object()) {
            const auto it = parsed.find("instances");
            if (it != parsed.end() && it->is_array()) {
                return *it;
            }
        }
    } catch (...) {
    }
    return json::array();
}

unsigned long long readBeaconTick(const json& entry, std::string_view field) {
    const auto it = entry.find(std::string(field));
    if (it == entry.end()) {
        return 0ULL;
    }
    if (it->is_number_unsigned()) {
        return it->get<unsigned long long>();
    }
    if (it->is_number_integer()) {
        const auto signed_value = it->get<long long>();
        return signed_value > 0 ? static_cast<unsigned long long>(signed_value) : 0ULL;
    }
    return 0ULL;
}

std::filesystem::path beaconPath() {
    return beaconPathPortable();
}

void touchFile(const std::filesystem::path& path) {
    if (path.empty()) {
        return;
    }
    std::ofstream out(path, std::ios::binary | std::ios::trunc);
}

void compactJsonLinesTail(const std::filesystem::path& path) {
    if (path.empty()) {
        return;
    }
    std::error_code ec;
    const auto size = std::filesystem::file_size(path, ec);
    constexpr std::uintmax_t kMaxResponseLogBytes = 256 * 1024;
    constexpr std::size_t kMaxResponseLogLines = 128;
    if (ec || size <= kMaxResponseLogBytes) {
        return;
    }

    std::ifstream input(path, std::ios::binary);
    if (!input) {
        return;
    }

    std::deque<std::string> tail_lines;
    std::size_t tail_bytes = 0;
    std::string line;
    while (std::getline(input, line)) {
        if (line.empty()) {
            continue;
        }
        tail_bytes += line.size() + 1;
        tail_lines.push_back(std::move(line));
        while (!tail_lines.empty() &&
               (tail_lines.size() > kMaxResponseLogLines ||
                tail_bytes > static_cast<std::size_t>(kMaxResponseLogBytes))) {
            tail_bytes -= tail_lines.front().size() + 1;
            tail_lines.pop_front();
        }
    }
    input.close();

    if (tail_lines.empty()) {
        touchFile(path);
        return;
    }

    std::ofstream output(path, std::ios::binary | std::ios::trunc);
    if (!output) {
        return;
    }
    for (const auto& tail_line : tail_lines) {
        output << tail_line << '\n';
    }
}

bool responseFileHasSeq(const std::filesystem::path& response_path, long long seq) {
    if (seq < 0) {
        return false;
    }
    std::ifstream input(response_path, std::ios::binary);
    if (!input) {
        return false;
    }
    std::string line;
    while (std::getline(input, line)) {
        if (line.empty()) {
            continue;
        }
        try {
            const json payload = json::parse(line);
            if (payload.value("seq", -1LL) == seq) {
                return true;
            }
        } catch (...) {
        }
    }
    return false;
}

void appendAutomationSkipEvent(const std::filesystem::path& events_path,
                               unsigned long long now_ms,
                               const std::string& reason,
                               long long seq,
                               const std::string& detail = {}) {
    appendFile(events_path,
               sanitizeJsonForDump(
                   json{{"ts", now_ms},
                        {"type", "automation_command_skip"},
                        {"reason", reason},
                        {"seq", seq},
                        {"detail", detail},
                        {"pid", currentProcessIdPortable()}})
                   .dump());
}

} // namespace

void AutomationController::init(State state,
                                TeamWorkflowState& wf,
                                uintptr_t hwnd_value) const {
    hwnd_value_ = hwnd_value != 0 ? hwnd_value : hwnd_value_;
    if (const char* env = std::getenv("WIZARD_TEAM_APP_AUTOMATION_PREFIX")) {
        std::string value = trimCopy(std::string(env));
        if (!value.empty()) {
            state.automation_prefix = value;
        }
    }
    if (const char* env = std::getenv("WIZARD_TEAM_APP_KEEP_AUTOMATION_ARTIFACTS")) {
        state.keep_automation_artifacts = std::string_view(env) == "1";
    }
    started_at_ms_ = delegate_.currentTickMs();
    last_activity_ms_ = started_at_ms_;
    last_beacon_write_ms_ = 0;
    instance_id_ = state.automation_prefix + "_" +
                   std::to_string(currentProcessIdPortable()) + "_" +
                   std::to_string(started_at_ms_);
    wf.session_id = state.automation_prefix + "_" +
                    std::to_string(currentProcessIdPortable()) + "_" +
                    timestampForFilename();
    pruneStaleArtifactDirectories();

    if (const char* env = std::getenv("WIZARD_TEAM_APP_TEMP_DIR")) {
        std::string value = trimCopy(std::string(env));
        if (!value.empty()) {
            state.artifact_dir = std::filesystem::u8path(value);
        }
    }
    if (state.artifact_dir.empty()) {
        if (const char* env = std::getenv("WIZARD_TEAM_APP_ARTIFACT_DIR")) {
            std::string value = trimCopy(std::string(env));
            if (!value.empty()) {
                state.artifact_dir = std::filesystem::u8path(value);
            }
        }
    }
    if (const char* env = std::getenv("WIZARD_TEAM_APP_RUN_ARTIFACT_DIR")) {
        std::string value = trimCopy(std::string(env));
        if (!value.empty()) {
            state.run_artifact_dir = std::filesystem::u8path(value);
        }
    }
    if (state.artifact_dir.empty()) {
        std::error_code ec;
        state.artifact_dir = std::filesystem::temp_directory_path(ec) /
                             "wizard_team_app" /
                             "transient" /
                             std::filesystem::u8path(wf.session_id);
    }
    if (state.run_artifact_dir.empty()) {
        state.run_artifact_dir = defaultRunArtifactRoot() / std::filesystem::u8path(wf.session_id);
    }
    std::error_code ec;
    std::filesystem::create_directories(state.artifact_dir, ec);
    std::filesystem::create_directories(state.run_artifact_dir, ec);
    setEnvVarPortable("WIZARD_TEAM_APP_TEMP_DIR", state.artifact_dir.string());
    setEnvVarPortable("WIZARD_TEAM_APP_RUN_ARTIFACT_DIR", state.run_artifact_dir.string());
    state.restore_state_path = state.run_artifact_dir / kRestoreStateFileName;
    state.automation_cmd_path = state.artifact_dir / (state.automation_prefix + "_cmd.json");
    state.automation_resp_path = state.artifact_dir / (state.automation_prefix + "_resp.jsonl");
    state.automation_events_path = state.artifact_dir / (state.automation_prefix + "_events.jsonl");
    initRunLog(state, wf);

    touchFile(state.automation_events_path);
    touchFile(state.automation_resp_path);
    appendFile(state.automation_events_path,
               json{{"ts", delegate_.currentTickMs()},
                    {"type", "session_start"},
                    {"pid", currentProcessIdPortable()},
                    {"instance_id", instance_id_},
                    {"contract_version", contractVersion()},
                   {"automation_prefix", state.automation_prefix},
                   {"run_log_path", utf8PathString(state.run_log_path)}}
                   .dump());
    appendRunLogEvent(state, wf, "session_start");
    // Avoid blocking the GUI's WM_CREATE path on beacon file maintenance.
    // The first regular poll will publish the GUI beacon shortly after the
    // window becomes responsive. Headless/console runtimes still register
    // immediately because wrapper attach depends on their beacon entry.
    if (hwnd_value_ == 0) {
        refreshBeaconLifecycle(state, wf, hwnd_value_, true);
    }
    // Do not refresh recent restore entries during startup. The fallback scan
    // can be expensive on large artifact trees and block the first paint,
    // which makes the GUI appear white and hung. Restore surfaces refresh on
    // demand after startup instead.
}

void AutomationController::initRunLog(State state, const TeamWorkflowState& wf) const {
    std::string base = "team_app_run_" + timestampForFilename() + "_pid" +
                       std::to_string(currentProcessIdPortable()) + "_" +
                       sanitizeFilePart(state.automation_prefix) + ".jsonl";
    state.run_log_path = state.run_artifact_dir / base;
    touchFile(state.run_log_path);
    appendRunLogEvent(state, wf, "run_start");
}

void AutomationController::appendRunLogEvent(State state,
                                             const TeamWorkflowState& wf,
                                             const std::string& event,
                                             const std::string& detail) const {
    if (state.run_log_path.empty()) {
        return;
    }
    json payload{{"ts", delegate_.currentTickMs()},
                 {"event", event},
                 {"pid", currentProcessIdPortable()},
                 {"instance_id", instance_id_},
                 {"contract_version", contractVersion()},
                 {"automation_prefix", state.automation_prefix},
                 {"phase", delegate_.currentPhaseLabel()},
                 {"shutdown_reason", wf.shutdown_reason},
                 {"session_title", wf.session_title}};
    if (!detail.empty()) {
        payload["detail"] = detail;
    }
    appendFile(state.run_log_path, sanitizeJsonForDump(payload).dump());
}

void AutomationController::cleanupArtifacts(State state, const TeamWorkflowState& wf) const {
    const bool keep_for_debug =
        state.keep_automation_artifacts || wf.had_agent_errors ||
        !wf.pending_agent_resumes.empty() ||
        (wf.phase != Phase::Idle && wf.phase != Phase::Complete) ||
        (wf.shutdown_reason != "wm_close" && wf.shutdown_reason != "destroy");
    if (keep_for_debug) {
        return;
    }

    std::error_code ec;
    if (!state.artifact_dir.empty()) {
        std::filesystem::remove_all(state.artifact_dir, ec);
    }
    if (!state.run_artifact_dir.empty() &&
        std::filesystem::is_directory(state.run_artifact_dir, ec)) {
        std::error_code empty_ec;
        if (std::filesystem::is_empty(state.run_artifact_dir, empty_ec)) {
            std::filesystem::remove(state.run_artifact_dir, empty_ec);
        }
    }
}

json AutomationController::buildV1Snapshot(State state, const TeamWorkflowState& wf) const {
    json snapshot = json::object();
    try {
        snapshot = json::parse(delegate_.buildSnapshotJson());
    } catch (...) {
        snapshot = json::object();
    }
    if (!snapshot.is_object()) {
        snapshot = json::object();
    }
    snapshot = repairSnapshotSelection(std::move(snapshot));
    if (!snapshot.contains("status")) {
        snapshot["status"] = "ok";
    }

    const unsigned long long now_ms = delegate_.currentTickMs();
    if (started_at_ms_ == 0) {
        started_at_ms_ = now_ms;
    }
    if (last_activity_ms_ == 0) {
        last_activity_ms_ = now_ms;
    }
    if (instance_id_.empty()) {
        instance_id_ = state.automation_prefix + "_" +
                       std::to_string(currentProcessIdPortable()) + "_" +
                       std::to_string(started_at_ms_);
    }

    std::string summary_source = "summary_text";
    std::string summary_text = trimCopy(delegate_.summaryTextUtf8());
    if (summary_text.empty()) {
        summary_text = trimCopy(wf.validation_result);
        summary_source = "validation_result";
    }
    if (summary_text.empty()) {
        summary_text = trimCopy(wf.synthesis_result);
        summary_source = "synthesis_result";
    }
    if (summary_text.empty()) {
        for (const auto& [agent_id, text] : wf.last_completed_response) {
            if (!trimCopy(text).empty()) {
                summary_text = trimCopy(text);
                summary_source = "last_completed_response:" + agent_id;
                break;
            }
        }
    }
    summary_text = normalizeWhitespace(std::move(summary_text));
    bool summary_truncated = false;
    const std::string summary_excerpt =
        headExcerpt(summary_text, kSummaryExcerptMaxChars, summary_truncated);

    std::string latest_recent_restore_path;
    if (!wf.recent_restore_entries.empty()) {
        latest_recent_restore_path = wf.recent_restore_entries.front().state_path.string();
    }

    const std::string phase_label = snapshot.value("phase", delegate_.currentPhaseLabel());
    const std::string team_mode = teamRunModeWireValue(wf.run_mode);
    const auto pid_value = currentProcessIdPortable();
    const auto hwnd_snapshot_value = static_cast<unsigned long long>(hwnd_value_);

    snapshot["contract_version"] = contractVersion();
    snapshot["contract_schema"] = kContractSchemaName;
    snapshot["instance_id"] = instance_id_;
    snapshot["pid"] = pid_value;
    snapshot["hwnd"] = hwnd_snapshot_value;
    snapshot["instance"] = json{
        {"instance_id", instance_id_},
        {"session_id", wf.session_id},
        {"automation_prefix", state.automation_prefix},
        {"runtime_mode", delegate_.runtimeModeLabel()},
        {"pid", pid_value},
        {"hwnd", hwnd_snapshot_value},
        {"started_at", started_at_ms_},
        {"heartbeat_ts", last_beacon_write_ms_},
        {"last_activity_ts", last_activity_ms_},
    };
    snapshot["window_process"] = json{
        {"pid", pid_value},
        {"hwnd", hwnd_snapshot_value},
    };
    json task_state = snapshot.value("task_state", json::object());
    if (!task_state.is_object()) {
        task_state = json::object();
    }
    task_state["phase"] = phase_label;
    task_state["run_mode"] = team_mode;
    task_state["task"] = wf.current_task_utf8;
    repairTaskStateWorkerCounts(snapshot, task_state, wf);
    task_state["workers_errored"] = wf.workers_errored;
    task_state["pending_resumes"] = wf.pending_agent_resumes.size();
    task_state["review_round"] = wf.review_round;
    task_state["oversight_round"] = wf.oversight_round;
    task_state["ready_workstreams"] = wf.inspection_state.ready_workstream_ids.size();
    task_state["waiting_workstreams"] = wf.inspection_state.waiting_workstream_ids.size();
    task_state["blocked_workstreams"] = wf.inspection_state.blocked_workstream_ids.size();
    snapshot["task_state"] = std::move(task_state);
    snapshot["restore_refs"] = json{
        {"restore_state_path", utf8PathString(state.restore_state_path)},
        {"run_artifact_dir", utf8PathString(state.run_artifact_dir)},
        {"run_log_path", utf8PathString(state.run_log_path)},
        {"recent_restore_count", wf.recent_restore_entries.size()},
        {"latest_recent_restore_state_path", latest_recent_restore_path},
    };
    snapshot["result_summary"] = json{
        {"short_text", summary_excerpt},
        {"source", summary_source},
        {"truncated", summary_truncated},
    };
    json health = snapshot.value("health", json::object());
    if (!health.is_object()) {
        health = json::object();
    }
    health["network_available"] = wf.network_available;
    health["network_probe_failures"] = wf.network_probe_failures;
    health["had_agent_errors"] = wf.had_agent_errors;
    health["pending_resumes"] = wf.pending_agent_resumes.size();
    health["control_plane_heartbeat_ts"] =
        wf.inspection_state.last_control_plane_heartbeat_tick;
    health["control_plane_wait_reason"] = wf.inspection_state.last_wait_reason;
    health["watchdog"] = json{
        {"state", wf.network_available ? "healthy" : "degraded"},
        {"pending_resume_count", wf.pending_agent_resumes.size()},
        {"network_probe_failures", wf.network_probe_failures},
    };
    snapshot["health"] = std::move(health);
    snapshot["beacon"] = json{
        {"path", utf8PathString(beaconPath())},
        {"schema_version", beaconSchemaVersion()},
        {"heartbeat_interval_ms",
         envUnsignedLongLongOrDefault("WIZARD_TEAM_APP_BEACON_HEARTBEAT_MS",
                                      kDefaultBeaconHeartbeatMs)},
        {"stale_timeout_ms",
         envUnsignedLongLongOrDefault("WIZARD_TEAM_APP_BEACON_STALE_MS",
                                      kDefaultBeaconStaleMs)},
    };
    const json startup_snapshot = delegate_.startupProfileSnapshotForAutomation();
    if (startup_snapshot.is_object() && !startup_snapshot.empty()) {
        snapshot.update(startup_snapshot);
    }
    return snapshot;
}

json AutomationController::buildLightweightV1Snapshot(State state,
                                                      const TeamWorkflowState& wf) const {
    json snapshot = json::object();
    try {
        snapshot = json::parse(delegate_.buildLightweightSnapshotJson());
    } catch (...) {
        snapshot = json::object();
    }
    if (!snapshot.is_object()) {
        snapshot = json::object();
    }
    snapshot = repairSnapshotSelection(std::move(snapshot));
    if (!snapshot.contains("status")) {
        snapshot["status"] = "ok";
    }

    const unsigned long long now_ms = delegate_.currentTickMs();
    if (started_at_ms_ == 0) {
        started_at_ms_ = now_ms;
    }
    if (last_activity_ms_ == 0) {
        last_activity_ms_ = now_ms;
    }
    if (instance_id_.empty()) {
        instance_id_ = state.automation_prefix + "_" +
                       std::to_string(currentProcessIdPortable()) + "_" +
                       std::to_string(started_at_ms_);
    }

    const std::string phase_label = snapshot.value("phase", delegate_.currentPhaseLabel());
    const std::string team_mode = teamRunModeWireValue(wf.run_mode);
    const auto pid_value = currentProcessIdPortable();
    const auto hwnd_snapshot_value = static_cast<unsigned long long>(hwnd_value_);

    snapshot["contract_version"] = contractVersion();
    snapshot["contract_schema"] = kContractSchemaName;
    snapshot["instance_id"] = instance_id_;
    snapshot["pid"] = pid_value;
    snapshot["hwnd"] = hwnd_snapshot_value;
    snapshot["phase"] = phase_label;
    snapshot["team_mode"] = team_mode;
    snapshot["instance"] = json{
        {"instance_id", instance_id_},
        {"session_id", wf.session_id},
        {"automation_prefix", state.automation_prefix},
        {"runtime_mode", delegate_.runtimeModeLabel()},
        {"pid", pid_value},
        {"hwnd", hwnd_snapshot_value},
        {"started_at", started_at_ms_},
        {"heartbeat_ts", last_beacon_write_ms_},
        {"last_activity_ts", last_activity_ms_},
    };
    snapshot["window_process"] = json{
        {"pid", pid_value},
        {"hwnd", hwnd_snapshot_value},
    };

    json task_state = snapshot.value("task_state", json::object());
    if (!task_state.is_object()) {
        task_state = json::object();
    }
    task_state["phase"] = phase_label;
    task_state["run_mode"] = team_mode;
    task_state["task"] = wf.current_task_utf8;
    repairTaskStateWorkerCounts(snapshot, task_state, wf);
    task_state["workers_errored"] = wf.workers_errored;
    task_state["pending_resumes"] = wf.pending_agent_resumes.size();
    snapshot["task_state"] = std::move(task_state);

    json health = snapshot.value("health", json::object());
    if (!health.is_object()) {
        health = json::object();
    }
    health["network_available"] = wf.network_available;
    health["network_probe_failures"] = wf.network_probe_failures;
    health["had_agent_errors"] = wf.had_agent_errors;
    health["pending_resumes"] = wf.pending_agent_resumes.size();
    health["control_plane_heartbeat_ts"] =
        wf.inspection_state.last_control_plane_heartbeat_tick;
    health["control_plane_wait_reason"] = wf.inspection_state.last_wait_reason;
    snapshot["health"] = std::move(health);

    snapshot["pending_resumes"] = wf.pending_agent_resumes.size();
    if (!snapshot.contains("session_id")) {
        snapshot["session_id"] = wf.session_id;
    }
    return snapshot;
}

void AutomationController::attachResponseEnvelope(json& payload,
                                                  const TeamWorkflowState& wf) const {
    if (!payload.is_object()) {
        return;
    }

    payload["contract_version"] = contractVersion();
    payload["contract_schema"] = kContractSchemaName;
    payload["instance_id"] = instance_id_;
    payload["session_id"] = wf.session_id;
    payload["pid"] = currentProcessIdPortable();
    payload["hwnd"] = static_cast<unsigned long long>(hwnd_value_);
    if (!payload.contains("beacon_path")) {
        payload["beacon_path"] = utf8PathString(beaconPath());
    }

    if (payload.value("status", std::string{}) == "error" &&
        !payload.contains("error")) {
        std::string message = trimCopy(payload.value("msg", std::string{}));
        if (message.empty()) {
            message = "command failed";
        }
        payload["error"] = json{
            {"code", "command_failed"},
            {"message", message},
        };
    }
}

void AutomationController::markActivity() const {
    const unsigned long long now_ms = delegate_.currentTickMs();
    if (started_at_ms_ == 0) {
        started_at_ms_ = now_ms;
    }
    last_activity_ms_ = now_ms;
}

void AutomationController::refreshBeaconLifecycle(State state,
                                                  const TeamWorkflowState& wf,
                                                  uintptr_t hwnd_value,
                                                  bool force_write) const {
    if (hwnd_value != 0) {
        hwnd_value_ = hwnd_value;
    }

    const unsigned long long now_ms = delegate_.currentTickMs();
    if (started_at_ms_ == 0) {
        started_at_ms_ = now_ms;
    }
    if (last_activity_ms_ == 0) {
        last_activity_ms_ = now_ms;
    }
    if (instance_id_.empty()) {
        instance_id_ = state.automation_prefix + "_" +
                       std::to_string(currentProcessIdPortable()) + "_" +
                       std::to_string(started_at_ms_);
    }

    const unsigned long long heartbeat_ms =
        envUnsignedLongLongOrDefault("WIZARD_TEAM_APP_BEACON_HEARTBEAT_MS",
                                     kDefaultBeaconHeartbeatMs);
    const unsigned long long throttle_ms =
        envUnsignedLongLongOrDefault("WIZARD_TEAM_APP_BEACON_WRITE_THROTTLE_MS",
                                     kDefaultBeaconWriteThrottleMs);
    const unsigned long long cadence_ms =
        heartbeat_ms > throttle_ms ? heartbeat_ms : throttle_ms;
    if (!force_write &&
        last_beacon_write_ms_ != 0 &&
        now_ms >= last_beacon_write_ms_ &&
        now_ms - last_beacon_write_ms_ < cadence_ms) {
        return;
    }

    std::error_code ec;
    const std::filesystem::path path = beaconPath();
    std::filesystem::create_directories(path.parent_path(), ec);

    json remaining = json::array();
    std::set<std::string> dedupe_keys;
    const unsigned int my_pid = currentProcessIdPortable();
    const unsigned long long stale_ms =
        envUnsignedLongLongOrDefault("WIZARD_TEAM_APP_BEACON_STALE_MS",
                                     kDefaultBeaconStaleMs);
    std::size_t stale_removed = 0;

    {
        std::ifstream input(path, std::ios::binary);
        if (input) {
            const std::string data((std::istreambuf_iterator<char>(input)),
                                   std::istreambuf_iterator<char>());
            const json existing = parseBeaconInstancesPayload(data);
            for (const auto& entry : existing) {
                if (!entry.is_object()) {
                    continue;
                }
                const unsigned int pid = entry.value("pid", 0u);
                if (pid == 0u) {
                    continue;
                }
                const std::string other_instance_id =
                    trimCopy(entry.value("instance_id", std::string{}));
                if (pid == my_pid ||
                    (!instance_id_.empty() && other_instance_id == instance_id_)) {
                    continue;
                }

                unsigned long long heartbeat_tick = readBeaconTick(entry, "heartbeat_ts");
                if (heartbeat_tick == 0ULL) {
                    heartbeat_tick = readBeaconTick(entry, "started_at");
                }
                const bool stale = heartbeat_tick != 0ULL &&
                                   now_ms > heartbeat_tick &&
                                   now_ms - heartbeat_tick > stale_ms;
                if (!isProcessRunningPortable(pid) || stale) {
                    ++stale_removed;
                    continue;
                }

                std::string dedupe_key = other_instance_id;
                if (dedupe_key.empty()) {
                    dedupe_key = std::to_string(pid) + "|" +
                                 entry.value("automation_prefix", std::string{}) + "|" +
                                 entry.value("cmd_path", std::string{});
                }
                if (!dedupe_keys.insert(dedupe_key).second) {
                    continue;
                }
                remaining.push_back(entry);
            }
        }
    }

    remaining.push_back(buildBeaconEntry(state, wf, hwnd_value_, now_ms));

    const bool first_registration = last_beacon_write_ms_ == 0;
    std::ofstream out(path, std::ios::binary | std::ios::trunc);
    if (out) {
        out << sanitizeJsonForDump(remaining).dump(2);
        last_beacon_write_ms_ = now_ms;
        appendFile(state.automation_events_path,
                   sanitizeJsonForDump(
                       json{{"ts", now_ms},
                            {"type", first_registration ? "beacon_register" : "beacon_heartbeat"},
                            {"pid", my_pid},
                            {"instance_id", instance_id_},
                            {"contract_version", contractVersion()},
                            {"stale_entries_removed", stale_removed}})
                       .dump());
    }
}

json AutomationController::buildBeaconEntry(State state,
                                            const TeamWorkflowState& wf,
                                            uintptr_t hwnd_value,
                                            unsigned long long now_ms) const {
    std::string summary = trimCopy(wf.validation_result);
    if (summary.empty()) {
        summary = trimCopy(wf.synthesis_result);
    }
    if (summary.empty()) {
        for (const auto& [agent_id, response] : wf.last_completed_response) {
            if (!trimCopy(response).empty()) {
                summary = trimCopy(response);
                if (summary.empty()) {
                    continue;
                }
                break;
            }
        }
    }
    summary = normalizeWhitespace(std::move(summary));
    bool summary_truncated = false;
    const std::string summary_excerpt =
        headExcerpt(summary, kSummaryExcerptMaxChars, summary_truncated);

    std::string latest_recent_restore_path;
    if (!wf.recent_restore_entries.empty()) {
        latest_recent_restore_path = wf.recent_restore_entries.front().state_path.string();
    }

    unsigned int wrapper_parent_pid = 0;
    if (const char* env = std::getenv("WIZARD_TEAM_APP_GUI_WRAPPER_PARENT_PID")) {
        try {
            wrapper_parent_pid = static_cast<unsigned int>(std::stoul(trimCopy(std::string(env))));
        } catch (...) {
        }
    }
    const std::string wrapper_instance_id = trimCopy(
        std::getenv("WIZARD_TEAM_APP_GUI_WRAPPER_INSTANCE_ID")
            ? std::string(std::getenv("WIZARD_TEAM_APP_GUI_WRAPPER_INSTANCE_ID"))
            : std::string{});

    return json{
        {"contract_version", contractVersion()},
        {"beacon_schema_version", beaconSchemaVersion()},
        {"runtime_mode", delegate_.runtimeModeLabel()},
        {"instance_id", instance_id_},
        {"automation_prefix", state.automation_prefix},
        {"pid", currentProcessIdPortable()},
        {"hwnd", static_cast<unsigned long long>(hwnd_value)},
        {"session_id", wf.session_id},
        {"session_title", wf.session_title},
        {"wrapper_parent_pid", wrapper_parent_pid},
        {"wrapper_instance_id", wrapper_instance_id},
        {"phase", delegate_.currentPhaseLabel()},
        {"current_task_state", json{
             {"phase", delegate_.currentPhaseLabel()},
             {"run_mode", teamRunModeWireValue(wf.run_mode)},
             {"task", wf.current_task_utf8},
             {"active_worker_count", wf.active_worker_count},
             {"pending_resumes", wf.pending_agent_resumes.size()},
         }},
        {"artifact_dir", utf8PathString(state.artifact_dir)},
        {"cmd_path", utf8PathString(state.automation_cmd_path)},
        {"resp_path", utf8PathString(state.automation_resp_path)},
        {"events_path", utf8PathString(state.automation_events_path)},
        {"run_artifact_dir", utf8PathString(state.run_artifact_dir)},
        {"run_log_path", utf8PathString(state.run_log_path)},
        {"restore_state_path", utf8PathString(state.restore_state_path)},
        {"latest_recent_restore_state_path", latest_recent_restore_path},
        {"started_at", started_at_ms_},
        {"heartbeat_ts", now_ms},
        {"last_activity_ts", last_activity_ms_},
        {"result_summary", json{
             {"short_text", summary_excerpt},
             {"truncated", summary_truncated},
         }},
        {"health", json{
             {"network_available", wf.network_available},
             {"network_probe_failures", wf.network_probe_failures},
             {"had_agent_errors", wf.had_agent_errors},
             {"pending_resumes", wf.pending_agent_resumes.size()},
             {"watchdog_state", wf.network_available ? "healthy" : "degraded"},
         }},
    };
}

void AutomationController::pruneStaleArtifactDirectories() const {
    const auto prune_children = [](const std::filesystem::path& root, bool remove_closed_sessions) {
        if (root.empty()) {
            return;
        }
        std::error_code ec;
        if (!std::filesystem::exists(root, ec) || !std::filesystem::is_directory(root, ec)) {
            return;
        }
        const auto now = std::filesystem::file_time_type::clock::now();
        constexpr auto kMaxAge = std::chrono::hours(24);

        for (const auto& entry : std::filesystem::directory_iterator(root, ec)) {
            if (ec || !entry.is_directory(ec)) {
                continue;
            }
            std::error_code child_ec;
            if (std::filesystem::is_empty(entry.path(), child_ec)) {
                std::filesystem::remove(entry.path(), child_ec);
                continue;
            }
            if (!remove_closed_sessions) {
                continue;
            }

            const auto last_write = entry.last_write_time(child_ec);
            if (child_ec) {
                continue;
            }
            if (now - last_write < kMaxAge) {
                continue;
            }

            const std::string dirname = entry.path().filename().string();
            unsigned int dir_pid = 0;
            if (auto first_underscore = dirname.find('_', 1);
                first_underscore != std::string::npos) {
                if (auto second_underscore =
                        dirname.find('_', first_underscore + 1);
                    second_underscore != std::string::npos) {
                    const std::string pid_str = dirname.substr(first_underscore + 1,
                                                               second_underscore -
                                                                   first_underscore - 1);
                    try {
                        dir_pid = static_cast<unsigned int>(std::stoul(pid_str));
                    } catch (...) {
                    }
                }
            }

            if (dir_pid == 0 || !isProcessRunningPortable(dir_pid)) {
                std::filesystem::remove_all(entry.path(), child_ec);
            }
        }
    };

    prune_children(defaultRunArtifactRoot(), false);
    std::error_code temp_ec;
    const std::filesystem::path transient_root =
        std::filesystem::temp_directory_path(temp_ec) / "wizard_team_app" / "transient";
    prune_children(transient_root, true);
}

void AutomationController::poll(State state, TeamWorkflowState& wf) const {
    refreshBeaconLifecycle(state, wf, hwnd_value_, false);

    std::error_code cmd_ec;
    const bool cmd_exists = std::filesystem::exists(state.automation_cmd_path, cmd_ec);
    const auto cmd_size = cmd_exists && !cmd_ec
        ? std::filesystem::file_size(state.automation_cmd_path, cmd_ec)
        : 0;
    if (cmd_ec || !cmd_exists || cmd_size == 0) {
        return;
    }

    std::ifstream input(state.automation_cmd_path, std::ios::binary);
    if (!input) {
        appendAutomationSkipEvent(state.automation_events_path,
                                  delegate_.currentTickMs(),
                                  "open_failed",
                                  -1,
                                  utf8PathString(state.automation_cmd_path));
        return;
    }

    const std::string data((std::istreambuf_iterator<char>(input)),
                           std::istreambuf_iterator<char>());
    input.close();
    if (data.empty()) {
        appendAutomationSkipEvent(state.automation_events_path,
                                  delegate_.currentTickMs(),
                                  "empty_payload",
                                  -1);
        return;
    }

    json cmd;
    try {
        cmd = json::parse(data);
    } catch (...) {
        bool truncated = false;
        appendAutomationSkipEvent(state.automation_events_path,
                                  delegate_.currentTickMs(),
                                  "parse_failed",
                                  -1,
                                  headExcerpt(data, 160, truncated));
        return;
    }

    if (!cmd.is_object()) {
        appendAutomationSkipEvent(state.automation_events_path,
                                  delegate_.currentTickMs(),
                                  "invalid_shape",
                                  -1,
                                  "json command payload must be an object");
        return;
    }

    const long long seq = cmd.value("seq", -1LL);
    if (seq <= state.auto_last_seq) {
        const bool response_already_recorded =
            responseFileHasSeq(state.automation_resp_path, seq);
        if (!response_already_recorded && seq >= 0) {
            appendAutomationSkipEvent(state.automation_events_path,
                                      delegate_.currentTickMs(),
                                      "stale_seq",
                                      seq,
                                      "last_seq=" + std::to_string(state.auto_last_seq) +
                                          " responded=false");
            json resp = json::object();
            resp["seq"] = seq;
            resp["ts"] = delegate_.currentTickMs();
            resp["cmd"] = cmd.value("cmd", std::string{});
            resp["status"] = "error";
            resp["msg"] = "command sequence was already observed without a matching response";
            resp["error"] = json{
                {"code", "stale_seq_without_response"},
                {"message", "command sequence was already observed without a matching response"},
            };
            attachResponseEnvelope(resp, wf);
            appendFile(state.automation_resp_path, sanitizeJsonForDump(resp).dump());
            compactJsonLinesTail(state.automation_resp_path);
        }
        return;
    }
    state.auto_last_seq = seq;
    markActivity();

    json resp;
    resp["seq"] = seq;
    resp["ts"] = delegate_.currentTickMs();

    try {
        const std::string name = cmd.value("cmd", "");
        resp["cmd"] = name;
        appendFile(state.automation_events_path,
                   sanitizeJsonForDump(
                       json{{"ts", delegate_.currentTickMs()},
                            {"type", "automation_command_start"},
                            {"seq", seq},
                            {"cmd", name},
                            {"pid", currentProcessIdPortable()}})
                       .dump());
        const auto trace_step = [&](const std::string& step) {
            if (name != "inspect") {
                return;
            }
            appendFile(state.automation_events_path,
                       sanitizeJsonForDump(
                           json{{"ts", delegate_.currentTickMs()},
                                {"type", "automation_inspect_step"},
                                {"seq", seq},
                                {"step", step},
                                {"pid", currentProcessIdPortable()}})
                           .dump());
        };
        const auto handle_delegate_action =
            [&](const auto& action,
                const char* fallback_code,
                const char* fallback_message) {
                json result = json::object();
                std::string error_code;
                std::string error_message;
                const bool ok = action(result, error_code, error_message);
                resp["status"] = ok ? "ok" : "error";
                if (ok) {
                    resp["result"] = std::move(result);
                    return;
                }
                if (error_code.empty()) {
                    error_code = fallback_code;
                }
                if (error_message.empty()) {
                    error_message = fallback_message;
                }
                resp["msg"] = error_message;
                resp["error"] = json{
                    {"code", error_code},
                    {"message", error_message},
                };
            };

        if (name == "snapshot") {
            resp.update(buildV1Snapshot(state, wf));
        } else if (name == "snapshot_light") {
            resp.update(buildLightweightV1Snapshot(state, wf));
        } else if (name == "inspect") {
            const bool include_chat = cmd.value("include_chat", true);
            const bool include_summary = cmd.value("include_summary", true);
            const bool include_session_preview = cmd.value("include_session_preview", true);
            const bool include_terminals = cmd.value("include_terminals", true);
            const std::string terminal_agent_id = cmd.value("terminal_agent_id", std::string{});
            resp["status"] = "ok";
            const bool needs_full_snapshot =
                include_summary || include_session_preview || include_terminals ||
                cmd.value("force_full_snapshot", false);
            trace_step(needs_full_snapshot ? "snapshot_full_start" : "snapshot_light_start");
            const json snapshot = needs_full_snapshot
                ? buildV1Snapshot(state, wf)
                : buildLightweightV1Snapshot(state, wf);
            trace_step("snapshot_done");
            const std::string snapshot_rev =
                revisionForJsonPayload(normalizeSnapshotForInspectRevision(snapshot));
            trace_step("snapshot_rev_done");
            resp["snapshot_rev"] = snapshot_rev;
            if (snapshotSelectionIncoherent(snapshot) ||
                cmd.value("snapshot_rev", std::string{}) != snapshot_rev) {
                resp["snapshot"] = snapshot;
            }
            if (include_chat) {
                trace_step("chat_start");
                const json chat = delegate_.buildChatSnapshot();
                const std::string chat_rev = revisionForJsonPayload(chat);
                resp["chat_rev"] = chat_rev;
                if (cmd.value("chat_rev", std::string{}) != chat_rev) {
                    resp["chat"] = chat;
                }
                trace_step("chat_done");
            }
            if (include_summary) {
                trace_step("summary_start");
                const std::string summary_text = delegate_.summaryTextUtf8();
                const std::string summary_rev = revisionForTextPayload(summary_text);
                resp["summary_rev"] = summary_rev;
                if (cmd.value("summary_rev", std::string{}) != summary_rev) {
                    resp["summary_text"] = summary_text;
                }
                trace_step("summary_done");
            }
            if (include_session_preview) {
                trace_step("session_preview_start");
                const json session_preview = delegate_.buildSessionPreviewSnapshot();
                const std::string session_preview_rev = revisionForJsonPayload(session_preview);
                resp["session_preview_rev"] = session_preview_rev;
                if (cmd.value("session_preview_rev", std::string{}) != session_preview_rev) {
                    resp["session_preview"] = session_preview;
                }
                trace_step("session_preview_done");
            }
            if (include_terminals) {
                trace_step("terminals_start");
                json terminals = json::object();
                if (!terminal_agent_id.empty() &&
                    terminal_agent_id == delegate_.selectedTerminalAgentId()) {
                    std::string terminal_error;
                    const std::string selected_terminal_text =
                        delegate_.controlTextForAutomation("terminal_view", terminal_error);
                    if (!terminal_error.empty() ||
                        trimCopy(selected_terminal_text).empty()) {
                        terminals = delegate_.buildTerminalSnapshots();
                    } else {
                        terminals[terminal_agent_id] = selected_terminal_text;
                    }
                } else {
                    terminals = delegate_.buildTerminalSnapshots();
                }
                const std::string terminals_rev = revisionForJsonPayload(terminals);
                resp["terminals_rev"] = terminals_rev;
                if (cmd.value("terminals_rev", std::string{}) != terminals_rev) {
                    resp["terminals_by_agent"] = terminals;
                }
                trace_step("terminals_done");
            }
        } else if (name == "launch_instance") {
            handle_delegate_action(
                [&](json& result,
                    std::string& error_code,
                    std::string& error_message) {
                    return delegate_.launchInstanceForAutomation(
                        cmd, result, error_code, error_message);
                },
                "launch_failed",
                "launch_instance failed");
        } else if (name == "close_instance") {
            handle_delegate_action(
                [&](json& result,
                    std::string& error_code,
                    std::string& error_message) {
                    return delegate_.closeInstanceForAutomation(
                        cmd, result, error_code, error_message);
                },
                "close_failed",
                "close_instance failed");
        } else if (name == "submit_initial_prompt") {
            handle_delegate_action(
                [&](json& result,
                    std::string& error_code,
                    std::string& error_message) {
                    return delegate_.submitInitialPromptForAutomation(
                        cmd, result, error_code, error_message);
                },
                "dispatch_failed",
                "submit_initial_prompt failed");
        } else if (name == "submit_follow_up") {
            handle_delegate_action(
                [&](json& result,
                    std::string& error_code,
                    std::string& error_message) {
                    return delegate_.submitFollowUpForAutomation(
                        cmd, result, error_code, error_message);
                },
                "dispatch_failed",
                "submit_follow_up failed");
        } else if (name == "set_startup_profile" || name == "set_runtime_defaults") {
            json result = json::object();
            std::string error_code;
            std::string error_message;
            const bool ok = delegate_.setStartupProfileForAutomation(
                cmd, result, error_code, error_message);
            resp["status"] = ok ? "ok" : "error";
            if (ok) {
                resp.update(result);
            } else {
                if (error_code.empty()) {
                    error_code = "command_failed";
                }
                if (error_message.empty()) {
                    error_message = "set_startup_profile failed";
                }
                resp["msg"] = error_message;
                resp["error"] = json{
                    {"code", error_code},
                    {"message", error_message},
                };
            }
        } else if (name == "create_team") {
            delegate_.queueTeamCreation(cmd.value("task", ""));
            resp["status"] = "ok";
            resp["queued"] = true;
        } else if (name == "get_chat") {
            resp["status"] = "ok";
            resp["lines"] = delegate_.buildChatSnapshot();
        } else if (name == "select_agent") {
            delegate_.selectAgentForAutomation(cmd.value("agent_id", ""),
                                               cmd.value("switch_to_terminal", true));
            resp["status"] = "ok";
            resp["selected_agent"] = delegate_.selectedAgentId();
            resp["selected_terminal_id"] = delegate_.selectedTerminalAgentId();
        } else if (name == "send_terminal") {
            const std::string agent_id =
                cmd.value("agent_id", delegate_.selectedTerminalAgentId());
            const std::string text = cmd.value("text", "");
            if (!agent_id.empty() && !text.empty()) {
                delegate_.sendTerminalForAutomation(agent_id, text);
            }
            resp["status"] = "ok";
        } else if (name == "set_agent_model_override" || name == "set_agent_model") {
            const std::string agent_id =
                cmd.value("agent_id", delegate_.selectedAgentId());
            const std::string model = cmd.value("model", "");
            std::string error;
            resp["status"] = delegate_.setAgentModelOverrideForAutomation(agent_id, model, error)
                ? "ok"
                : "error";
            if (!error.empty()) {
                resp["msg"] = error;
            }
            resp["agent_id"] = agent_id;
            resp["model"] = model;
        } else if (name == "set_terminal_low_signal") {
            std::string error;
            const bool enabled = cmd.value("enabled", false);
            resp["status"] =
                delegate_.setCheckForAutomation("terminal_trace", enabled, error) ? "ok"
                                                                                  : "error";
            if (!error.empty()) {
                resp["msg"] = error;
            }
            resp["enabled"] = enabled;
        } else if (name == "ui_set_text") {
            std::string error;
            resp["status"] =
                delegate_.setControlTextForAutomation(cmd.value("control", ""),
                                                      delegate_.toWideText(cmd.value("text", "")),
                                                      error)
                    ? "ok"
                    : "error";
            if (!error.empty()) {
                resp["msg"] = error;
            }
        } else if (name == "ui_click") {
            std::string error;
            resp["status"] =
                delegate_.clickControlForAutomation(cmd.value("control", ""), error) ? "ok"
                                                                                     : "error";
            if (!error.empty()) {
                resp["msg"] = error;
            }
        } else if (name == "ui_send_key") {
            std::string error;
            resp["status"] =
                delegate_.sendKeyForAutomation(cmd.value("control", ""),
                                               cmd.value("key", ""),
                                               cmd.value("shift", false),
                                               cmd.value("ctrl", false),
                                               cmd.value("alt", false),
                                               error)
                    ? "ok"
                    : "error";
            if (!error.empty()) {
                resp["msg"] = error;
            }
        } else if (name == "ui_select_combo") {
            std::string error;
            resp["status"] =
                delegate_.selectComboForAutomation(cmd.value("control", ""),
                                                   cmd.value("index", -1),
                                                   error)
                    ? "ok"
                    : "error";
            if (!error.empty()) {
                resp["msg"] = error;
            }
        } else if (name == "ui_set_check") {
            std::string error;
            resp["status"] =
                delegate_.setCheckForAutomation(cmd.value("control", ""),
                                                cmd.value("checked", false),
                                                error)
                    ? "ok"
                    : "error";
            if (!error.empty()) {
                resp["msg"] = error;
            }
        } else if (name == "ui_select_tab") {
            std::string error;
            resp["status"] =
                delegate_.selectTabForAutomation(cmd.value("control", ""),
                                                 cmd.value("index", -1),
                                                 error)
                    ? "ok"
                    : "error";
            if (!error.empty()) {
                resp["msg"] = error;
            }
        } else if (name == "ui_invoke") {
            std::string error;
            resp["status"] =
                delegate_.invokeAutomationAction(cmd.value("action", ""), error) ? "ok"
                                                                                : "error";
            if (!error.empty()) {
                resp["msg"] = error;
            }
        } else if (name == "get_control_text") {
            std::string error;
            const std::string text =
                delegate_.controlTextForAutomation(cmd.value("control", ""), error);
            resp["status"] = error.empty() ? "ok" : "error";
            if (!error.empty()) {
                resp["msg"] = error;
            }
            resp["text"] = text;
        } else if (name == "get_view_metrics") {
            std::string error;
            resp["metrics"] = delegate_.viewMetricsForAutomation(cmd.value("control", ""), error);
            resp["status"] = error.empty() ? "ok" : "error";
            if (!error.empty()) {
                resp["msg"] = error;
            }
        } else if (name == "capture_window") {
            const std::filesystem::path path =
                std::filesystem::u8path(cmd.value("path", std::string{}));
            std::string error;
            if (path.empty()) {
                error = "missing path";
                resp["status"] = "error";
            } else {
                resp["status"] = delegate_.captureWindowForAutomation(path, error) ? "ok" : "error";
                resp["path"] = utf8PathString(path);
            }
            if (!error.empty()) {
                resp["msg"] = error;
            }
        } else if (name == "get_terminal_text") {
            const std::string agent_id =
                cmd.value("agent_id", delegate_.selectedTerminalAgentId());
            std::string error;
            resp["status"] = "ok";
            resp["agent_id"] = agent_id;
            resp["text"] = delegate_.controlTextForAutomation("terminal_view", error);
            if (!agent_id.empty() && agent_id != delegate_.selectedTerminalAgentId()) {
                resp["text"] = delegate_.buildTerminalSnapshots().value(agent_id, "");
            }
        } else if (name == "set_headless_prompts") {
            state.headless_prompts = cmd.value("enabled", false);
            resp["status"] = "ok";
            resp["enabled"] = state.headless_prompts;
        } else if (name == "answer_trust_prompt") {
            state.automation_trust_decision = cmd.value("approved", false);
            if (state.automation_trust_decision.value_or(false) &&
                !wf.pending_trust_project.empty()) {
                (void)delegate_.ensureProjectTrust(wf.pending_trust_project);
            }
            resp["status"] = "ok";
            resp["trust_status"] = wf.trust_status;
            resp["pending_trust_project"] = wf.pending_trust_project;
        } else if (name == "request_project_trust") {
            resp["status"] =
                delegate_.ensureProjectTrust(cmd.value("cwd", ".")) ? "ok" : "blocked";
            resp["trust_status"] = wf.trust_status;
            resp["pending_trust_project"] = wf.pending_trust_project;
        } else if (name == "restore_session") {
            handle_delegate_action(
                [&](json& result,
                    std::string& error_code,
                    std::string& error_message) {
                    return delegate_.restoreSessionForAutomation(
                        cmd, result, error_code, error_message);
                },
                "restore_failed",
                "restore failed");
        } else if (name == "get_automation_paths") {
            resp["status"] = "ok";
            resp["cmd_path"] = utf8PathString(state.automation_cmd_path);
            resp["resp_path"] = utf8PathString(state.automation_resp_path);
            resp["events_path"] = utf8PathString(state.automation_events_path);
            resp["artifact_dir"] = utf8PathString(state.artifact_dir);
            resp["run_artifact_dir"] = utf8PathString(state.run_artifact_dir);
            resp["beacon_path"] = utf8PathString(beaconPath());
        } else {
            resp["status"] = "error";
            resp["msg"] = "unknown cmd";
        }
    } catch (const std::exception& ex) {
        resp["status"] = "error";
        resp["msg"] = ex.what();
        resp["error"] = json{
            {"code", "exception"},
            {"message", ex.what()},
        };
    }

    attachResponseEnvelope(resp, wf);
    appendFile(state.automation_resp_path, sanitizeJsonForDump(resp).dump());
    compactJsonLinesTail(state.automation_resp_path);
    appendFile(state.automation_events_path,
               sanitizeJsonForDump(
                   json{{"ts", delegate_.currentTickMs()},
                        {"type", "automation_command_end"},
                        {"seq", seq},
                        {"cmd", resp.value("cmd", std::string{})},
                        {"status", resp.value("status", std::string{})},
                        {"pid", currentProcessIdPortable()}})
                   .dump());
    refreshBeaconLifecycle(state, wf, hwnd_value_, true);
}

void AutomationController::shutdown(State state, const TeamWorkflowState& wf) const {
    refreshBeaconLifecycle(state, wf, hwnd_value_, true);
    appendFile(state.automation_events_path,
               sanitizeJsonForDump(
                   json{{"ts", delegate_.currentTickMs()},
                        {"type", "session_end"},
                        {"pid", currentProcessIdPortable()},
                        {"instance_id", instance_id_},
                        {"contract_version", contractVersion()},
                        {"automation_prefix", state.automation_prefix},
                        {"shutdown_reason", wf.shutdown_reason},
                        {"run_log_path", utf8PathString(state.run_log_path)}})
                   .dump());
    removeBeaconEntry();
}

void AutomationController::writeBeaconFile(State state,
                                           const TeamWorkflowState& wf,
                                           uintptr_t hwnd_value) const {
    refreshBeaconLifecycle(state, wf, hwnd_value, true);
}

void AutomationController::removeBeaconEntry() const {
    std::error_code ec;
    const std::filesystem::path path = beaconPath();
    if (!std::filesystem::exists(path, ec)) {
        return;
    }

    std::ifstream input(path, std::ios::binary);
    if (!input) {
        return;
    }
    const std::string data((std::istreambuf_iterator<char>(input)),
                           std::istreambuf_iterator<char>());

    try {
        const json existing = parseBeaconInstancesPayload(data);
        json remaining = json::array();
        const unsigned int my_pid = currentProcessIdPortable();
        const unsigned long long now_ms = delegate_.currentTickMs();
        const unsigned long long stale_ms =
            envUnsignedLongLongOrDefault("WIZARD_TEAM_APP_BEACON_STALE_MS",
                                         kDefaultBeaconStaleMs);
        for (const auto& entry : existing) {
            if (!entry.is_object()) {
                continue;
            }
            const unsigned int pid = entry.value("pid", 0u);
            const std::string other_instance_id =
                trimCopy(entry.value("instance_id", std::string{}));
            if (pid == my_pid ||
                (!instance_id_.empty() && other_instance_id == instance_id_)) {
                continue;
            }

            unsigned long long heartbeat_tick = readBeaconTick(entry, "heartbeat_ts");
            if (heartbeat_tick == 0ULL) {
                heartbeat_tick = readBeaconTick(entry, "started_at");
            }
            const bool stale = heartbeat_tick != 0ULL &&
                               now_ms > heartbeat_tick &&
                               now_ms - heartbeat_tick > stale_ms;
            if (pid == 0u || !isProcessRunningPortable(pid) || stale) {
                continue;
            }
            remaining.push_back(entry);
        }
        std::ofstream out(path, std::ios::binary | std::ios::trunc);
        if (out) {
            out << remaining.dump(2);
        }
    } catch (...) {
    }
}

} // namespace team_app
