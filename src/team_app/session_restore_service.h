#pragma once

#include "launch_profile.h"
#include "runtime_api.h"
#include "team_workflow_state.h"

#include <cstdint>
#include <filesystem>
#include <functional>
#include <map>
#include <mutex>
#include <optional>
#include <string>
#include <string_view>
#include <vector>

#include <nlohmann/json.hpp>

namespace team_app {

class SessionRestoreService {
public:
    struct SnapshotContext {
        const TeamWorkflowState& wf;
        runtime::Host& host;
        uintptr_t hwnd_value = 0;
        int current_tab = 0;
        std::string phase_label;
        std::string prompt_text;
        std::string window_title;
        bool background_launch_mode = false;
        std::filesystem::path team_plan_path;
        std::string selected_agent_id;
        std::string selected_terminal_id;
        size_t terminal_tab_count = 0;
        bool terminal_show_low_signal = false;
        std::string automation_prefix;
        std::filesystem::path artifact_dir;
        std::filesystem::path automation_cmd_path;
        std::filesystem::path automation_resp_path;
        std::filesystem::path run_artifact_dir;
        std::filesystem::path run_log_path;
        std::filesystem::path restore_state_path;
        LaunchProfile default_profile;
        std::optional<LaunchPreset> fenrus_launcher_override;
        bool fenrus_launcher_follows_shared_profile = false;
        bool codex_cli_available = false;
        std::string codex_cli_path;
        int open_incident_count = 0;
        bool sidebar_art_enabled = false;
        unsigned long long sidebar_art_frame = 0;
        std::function<std::string(const std::string&, const std::string&)> status_for_agent;
        std::function<LaunchProfile(const std::string&)> profile_for_agent;
        std::function<std::string(const std::string&, const LaunchProfile&)> provider_for_agent;
        std::function<std::string(const std::string&)> status_reason_for_agent;
        std::function<bool(const std::string&)> recovery_attention_for_agent;
        std::function<std::string(const std::string&)> attention_summary_for_agent;
        std::function<std::string(const std::string&)> approval_state_for_agent;
        std::function<nlohmann::json(const LaunchProfile&)> launch_profile_to_json;
    };

    struct RefreshContext {
        TeamWorkflowState& wf;
        bool& recent_restore_fallback_scanned;
        std::function<std::string(const std::string&, const std::string&)> derive_session_title;
    };

    struct PersistContext {
        const TeamWorkflowState& wf;
        runtime::Host& host;
        std::mutex& chat_mutex;
        const std::map<std::string, LaunchProfile>& agent_overrides;
        const std::optional<LaunchPreset>& fenrus_launcher_override;
        bool fenrus_launcher_follows_shared_profile = false;
        const std::filesystem::path& run_artifact_dir;
        const std::filesystem::path& restore_state_path;
        const LaunchProfile& default_profile;
        int current_tab = 0;
        size_t current_session_chat_start_index = 0;
        std::string selected_agent_id;
        std::string selected_terminal_agent_id;
        bool terminal_show_low_signal = false;
        std::string chat_input_text;
        std::string terminal_input_text;
        std::function<std::string()> current_phase_label;
        std::function<nlohmann::json(const LaunchProfile&)> launch_profile_to_json;
        std::function<std::string(std::string_view)> resolve_agent_id_for_session;
    };

    struct PersistWriteContext {
        TeamWorkflowState wf;
        std::filesystem::path run_artifact_dir;
        std::filesystem::path restore_state_path;
        std::string phase_label;
    };

    struct LoadRestoreContext {
        std::filesystem::path state_path;
        std::string fallback_session_id;
        unsigned long long current_tick_ms = 0;
        bool erana_enabled = false;
        std::function<std::string(const std::string&, const std::string&)> derive_session_title;
        std::function<LaunchProfile(const nlohmann::json&)> launch_profile_from_json;
        std::function<bool(std::string_view)> is_recoverable_failed_turn;
    };

    struct RestoreData {
        TeamWorkflowState wf;
        int current_tab = 0;
        std::string selected_agent_id;
        std::string selected_terminal_agent_id;
        bool terminal_show_low_signal = false;
        size_t current_session_chat_start_index = 0;
        LaunchProfile default_profile;
        std::map<std::string, LaunchProfile> agent_overrides;
        std::optional<LaunchPreset> fenrus_launcher_override;
        bool fenrus_launcher_follows_shared_profile = false;
        std::string chat_input_text;
        std::string terminal_input_text;
        std::vector<nlohmann::json> session_states;
        std::string restored_shutdown_state;
    };

    struct ReplayRestoreContext {
        RestoreData& data;
        unsigned long long current_tick_ms = 0;
        std::function<std::string(const nlohmann::json&)> restore_runtime_session;
        std::function<std::string(std::string_view)> resolve_agent_id_for_session;
        std::function<bool(std::string_view)> is_recoverable_failed_turn;
        std::function<std::string(std::string_view)> parse_validation_follow_up_task;
        std::function<std::string(std::string, std::string_view)>
            ensure_validation_follow_up_indicator;
    };

    struct ReplayRestoreResult {
        bool normalized_phase_on_restore = false;
        std::string restored_follow_up_task;
    };

    struct RestoreRepairContext {
        TeamWorkflowState& wf;
        runtime::Host& host;
        std::function<std::string(std::string_view)> resolve_agent_id_for_session;
        std::function<std::string(const std::string&)> leader_baseline_status;
    };

    struct RestoreRepairResult {
        std::string recovered_erasmus_plan;
        int normalized_stale_sessions = 0;
    };

    [[nodiscard]] std::string buildSnapshot(const SnapshotContext& context) const;
    [[nodiscard]] std::optional<RestoreData> loadRestoreState(
        const LoadRestoreContext& context) const;
    [[nodiscard]] ReplayRestoreResult replayRestoreSessions(
        const ReplayRestoreContext& context) const;
    [[nodiscard]] RestoreRepairResult repairRestoredRuntimeState(
        const RestoreRepairContext& context) const;
    [[nodiscard]] std::optional<RecentRestoreEntry> findRestoreEntry(
        std::string_view selector) const;
    [[nodiscard]] std::filesystem::path resolveRestoreStatePath(
        std::string_view selector) const;
    void refreshRecentRestoreEntries(RefreshContext context) const;
    [[nodiscard]] nlohmann::json buildRestorableSessionState(
        const PersistContext& context,
        bool shutdown_snapshot) const;
    void writeRestorableSessionState(const PersistWriteContext& context,
                                     const nlohmann::json& state,
                                     bool shutdown_snapshot) const;
    void persistRestorableSessionState(const PersistContext& context,
                                       bool shutdown_snapshot) const;
};

} // namespace team_app
