#pragma once

#include "team_workflow_state.h"

#include <cstdint>
#include <filesystem>
#include <optional>
#include <string>

#include <nlohmann/json.hpp>

namespace team_app {

class AutomationController {
public:
    [[nodiscard]] static constexpr const char* contractVersion() {
        return "1.0.0";
    }

    [[nodiscard]] static constexpr const char* beaconSchemaVersion() {
        return "1.0.0";
    }

    struct State {
        std::string& automation_prefix;
        std::filesystem::path& automation_cmd_path;
        std::filesystem::path& automation_resp_path;
        std::filesystem::path& automation_events_path;
        std::filesystem::path& run_log_path;
        std::filesystem::path& artifact_dir;
        std::filesystem::path& run_artifact_dir;
        std::filesystem::path& restore_state_path;
        long long& auto_last_seq;
        bool& keep_automation_artifacts;
        bool& headless_prompts;
        std::optional<bool>& automation_trust_decision;
    };

    class Delegate {
    public:
        virtual ~Delegate() = default;

        [[nodiscard]] virtual unsigned long long currentTickMs() const = 0;
        [[nodiscard]] virtual std::string runtimeModeLabel() const {
            return "standalone";
        }
        [[nodiscard]] virtual std::string currentPhaseLabel() const = 0;
        [[nodiscard]] virtual std::string buildSnapshotJson() = 0;
        [[nodiscard]] virtual std::string buildLightweightSnapshotJson() {
            return buildSnapshotJson();
        }
        [[nodiscard]] virtual nlohmann::json buildChatSnapshot() const = 0;
        [[nodiscard]] virtual std::string summaryTextUtf8() const = 0;
        [[nodiscard]] virtual nlohmann::json buildSessionPreviewSnapshot() const = 0;
        [[nodiscard]] virtual nlohmann::json buildTerminalSnapshots() const = 0;
        [[nodiscard]] virtual nlohmann::json buildManagedTerminalSnapshot() const {
            return nlohmann::json::array();
        }
        virtual void queueTeamCreation(const std::string& task) = 0;
        virtual void selectAgentForAutomation(const std::string& agent_id,
                                              bool switch_to_terminal) = 0;
        virtual void sendTerminalForAutomation(const std::string& agent_id,
                                               const std::string& text) = 0;
        [[nodiscard]] virtual bool setAgentModelOverrideForAutomation(
            const std::string& agent_id,
            const std::string& model,
            std::string& error) = 0;
        [[nodiscard]] virtual bool setControlTextForAutomation(const std::string& control,
                                                               const std::wstring& text,
                                                               std::string& error) = 0;
        [[nodiscard]] virtual bool clickControlForAutomation(const std::string& control,
                                                             std::string& error) = 0;
        [[nodiscard]] virtual bool sendKeyForAutomation(const std::string& control,
                                                        const std::string& key,
                                                        bool shift,
                                                        bool ctrl,
                                                        bool alt,
                                                        std::string& error) = 0;
        [[nodiscard]] virtual bool selectComboForAutomation(const std::string& control,
                                                            int index,
                                                            std::string& error) = 0;
        [[nodiscard]] virtual bool setCheckForAutomation(const std::string& control,
                                                         bool checked,
                                                         std::string& error) = 0;
        [[nodiscard]] virtual bool selectTabForAutomation(const std::string& control,
                                                          int index,
                                                          std::string& error) = 0;
        [[nodiscard]] virtual bool invokeAutomationAction(const std::string& action,
                                                          std::string& error) = 0;
        [[nodiscard]] virtual std::string controlTextForAutomation(const std::string& control,
                                                                   std::string& error) = 0;
        [[nodiscard]] virtual nlohmann::json viewMetricsForAutomation(const std::string& control,
                                                                      std::string& error) = 0;
        [[nodiscard]] virtual bool captureWindowForAutomation(const std::filesystem::path& path,
                                                              std::string& error) = 0;
        [[nodiscard]] virtual std::string selectedAgentId() const = 0;
        [[nodiscard]] virtual std::string selectedTerminalAgentId() const = 0;
        [[nodiscard]] virtual bool ensureProjectTrust(const std::string& cwd) = 0;
        [[nodiscard]] virtual bool restoreSessionFromPath(const std::filesystem::path& path,
                                                          bool interactive_request) = 0;
        [[nodiscard]] virtual bool launchInstanceForAutomation(const nlohmann::json& request,
                                                               nlohmann::json& response_payload,
                                                               std::string& error_code,
                                                               std::string& error_message) {
            (void)request;
            response_payload = nlohmann::json::object();
            error_code = "not_supported";
            error_message = "launch_instance is not implemented";
            return false;
        }
        [[nodiscard]] virtual bool closeInstanceForAutomation(const nlohmann::json& request,
                                                              nlohmann::json& response_payload,
                                                              std::string& error_code,
                                                              std::string& error_message) {
            (void)request;
            response_payload = nlohmann::json::object();
            error_code = "not_supported";
            error_message = "close_instance is not implemented";
            return false;
        }
        [[nodiscard]] virtual bool submitInitialPromptForAutomation(
            const nlohmann::json& request,
            nlohmann::json& response_payload,
            std::string& error_code,
            std::string& error_message) {
            (void)request;
            response_payload = nlohmann::json::object();
            error_code = "not_supported";
            error_message = "submit_initial_prompt is not implemented";
            return false;
        }
        [[nodiscard]] virtual bool submitFollowUpForAutomation(const nlohmann::json& request,
                                                               nlohmann::json& response_payload,
                                                               std::string& error_code,
                                                               std::string& error_message) {
            (void)request;
            response_payload = nlohmann::json::object();
            error_code = "not_supported";
            error_message = "submit_follow_up is not implemented";
            return false;
        }
        [[nodiscard]] virtual bool setStartupProfileForAutomation(
            const nlohmann::json& request,
            nlohmann::json& response_payload,
            std::string& error_code,
            std::string& error_message) {
            (void)request;
            response_payload = nlohmann::json::object();
            error_code = "not_supported";
            error_message = "set_startup_profile is not implemented";
            return false;
        }
        [[nodiscard]] virtual nlohmann::json startupProfileSnapshotForAutomation() const {
            return nlohmann::json::object();
        }
        [[nodiscard]] virtual bool restoreSessionForAutomation(const nlohmann::json& request,
                                                               nlohmann::json& response_payload,
                                                               std::string& error_code,
                                                               std::string& error_message) {
            const auto utf8PathString = [](const std::filesystem::path& value) {
                const std::u8string utf8 = value.u8string();
                return std::string(reinterpret_cast<const char*>(utf8.c_str()),
                                   utf8.size());
            };
            const std::filesystem::path path =
                std::filesystem::u8path(request.value("path", std::string{}));
            if (path.empty()) {
                response_payload = nlohmann::json::object();
                error_code = "invalid_request";
                error_message = "missing path";
                return false;
            }
            const bool interactive_request = request.value("interactive_request", false);
            if (!restoreSessionFromPath(path, interactive_request)) {
                response_payload = nlohmann::json::object();
                error_code = "restore_failed";
                error_message = "restore failed";
                return false;
            }
            response_payload = nlohmann::json{
                {"path", utf8PathString(path)},
                {"interactive_request", interactive_request},
            };
            return true;
        }
        virtual void refreshRecentRestoreEntries() = 0;
        [[nodiscard]] virtual std::wstring toWideText(const std::string& text) const = 0;
    };

    explicit AutomationController(Delegate& delegate)
        : delegate_(delegate) {}

    void init(State state, TeamWorkflowState& wf, uintptr_t hwnd_value) const;
    void appendRunLogEvent(State state,
                           const TeamWorkflowState& wf,
                           const std::string& event,
                           const std::string& detail = {}) const;
    void cleanupArtifacts(State state, const TeamWorkflowState& wf) const;
    void poll(State state, TeamWorkflowState& wf) const;
    void shutdown(State state, const TeamWorkflowState& wf) const;
    void writeBeaconFile(State state, const TeamWorkflowState& wf, uintptr_t hwnd_value) const;

private:
    [[nodiscard]] nlohmann::json buildV1Snapshot(State state, const TeamWorkflowState& wf) const;
    [[nodiscard]] nlohmann::json buildLightweightV1Snapshot(State state,
                                                            const TeamWorkflowState& wf) const;
    void attachResponseEnvelope(nlohmann::json& payload, const TeamWorkflowState& wf) const;
    void markActivity() const;
    void initRunLog(State state, const TeamWorkflowState& wf) const;
    void refreshBeaconLifecycle(State state,
                                const TeamWorkflowState& wf,
                                uintptr_t hwnd_value,
                                bool force_write) const;
    [[nodiscard]] nlohmann::json buildBeaconEntry(State state,
                                                  const TeamWorkflowState& wf,
                                                  uintptr_t hwnd_value,
                                                  unsigned long long now_ms) const;
    void pruneStaleArtifactDirectories() const;
    void removeBeaconEntry() const;

    Delegate& delegate_;
    mutable uintptr_t hwnd_value_ = 0;
    mutable unsigned long long started_at_ms_ = 0;
    mutable unsigned long long last_activity_ms_ = 0;
    mutable unsigned long long last_beacon_write_ms_ = 0;
    mutable std::string instance_id_;
};

} // namespace team_app
