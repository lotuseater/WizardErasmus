// Mechanical slice from automation_controller.cpp — snapshot builders.

#include "automation_controller.h"
#include "automation_controller_internal.h"
#include "platform_utils.h"
#include "team_workflow_state.h"

#include <nlohmann/json.hpp>

using json = nlohmann::json;
using namespace team_app::automation_controller_internal;

namespace team_app {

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
    snapshot = automation_controller_internal::repairSnapshotSelection(std::move(snapshot));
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
    automation_controller_internal::repairTaskStateWorkerCounts(snapshot, task_state, wf);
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
    snapshot = automation_controller_internal::repairSnapshotSelection(std::move(snapshot));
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
    automation_controller_internal::repairTaskStateWorkerCounts(snapshot, task_state, wf);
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
    snapshot["trust_status"] = wf.trust_status;
    snapshot["pending_trust_project"] = wf.pending_trust_project;
    if (!snapshot.contains("session_id")) {
        snapshot["session_id"] = wf.session_id;
    }
    return snapshot;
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

    json lightweight_snapshot = json::object();
    try {
        lightweight_snapshot = json::parse(delegate_.buildLightweightSnapshotJson());
    } catch (...) {
        lightweight_snapshot = json::object();
    }
    if (!lightweight_snapshot.is_object()) {
        lightweight_snapshot = json::object();
    }

    const std::string phase_label = trimCopy(lightweight_snapshot.value("phase", std::string{})).empty()
        ? delegate_.currentPhaseLabel()
        : trimCopy(lightweight_snapshot.value("phase", std::string{}));
    const std::string run_mode = trimCopy(lightweight_snapshot.value("team_mode", std::string{})).empty()
        ? teamRunModeWireValue(wf.run_mode)
        : trimCopy(lightweight_snapshot.value("team_mode", std::string{}));
    const std::string task = trimCopy(lightweight_snapshot.value("task", std::string{})).empty()
        ? wf.current_task_utf8
        : lightweight_snapshot.value("task", std::string{});
    const std::string session_id = trimCopy(lightweight_snapshot.value("session_id", std::string{})).empty()
        ? wf.session_id
        : lightweight_snapshot.value("session_id", std::string{});
    const std::string session_title = trimCopy(lightweight_snapshot.value("session_title", std::string{})).empty()
        ? wf.session_title
        : lightweight_snapshot.value("session_title", std::string{});
    json task_state = lightweight_snapshot.value("task_state", json::object());
    if (!task_state.is_object()) {
        task_state = json::object();
    }
    task_state["phase"] = phase_label;
    task_state["run_mode"] = run_mode;
    task_state["task"] = task;
    automation_controller_internal::repairTaskStateWorkerCounts(lightweight_snapshot, task_state, wf);
    task_state["workers_errored"] = wf.workers_errored;
    task_state["pending_resumes"] = wf.pending_agent_resumes.size();

    return json{
        {"contract_version", contractVersion()},
        {"beacon_schema_version", beaconSchemaVersion()},
        {"runtime_mode", delegate_.runtimeModeLabel()},
        {"instance_id", instance_id_},
        {"automation_prefix", state.automation_prefix},
        {"pid", currentProcessIdPortable()},
        {"hwnd", static_cast<unsigned long long>(hwnd_value)},
        {"session_id", session_id},
        {"session_title", session_title},
        {"wrapper_parent_pid", wrapper_parent_pid},
        {"wrapper_instance_id", wrapper_instance_id},
        {"phase", phase_label},
        {"current_task_state", std::move(task_state)},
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

} // namespace team_app
