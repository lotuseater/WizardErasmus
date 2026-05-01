#pragma once

#include "automation_controller.h"
#include "environment_service.h"
#include "launch_profile.h"
#include "managed_terminal_semantics.h"
// Phase G2: runtime_api.h removed; runtime::Host held only by unique_ptr below.
// Phase G2: team_app_core_terminal.h removed; helpers used only from .cpp.
#include "session_restore_service.h"
#include "team_shell_preview.h"
#include "team_workflow_delegate.h"

namespace team_app {
namespace runtime { class Host; }
}

#include <atomic>
#include <filesystem>
#include <map>
#include <memory>
#include <mutex>
#include <optional>
#include <string>
#include <thread>
#include <vector>

namespace team_app {

class TeamWorkflowController;

class ConsoleShell final : public WorkflowDelegate,
                           public EnvironmentService::Delegate,
                           public AutomationController::Delegate {
public:
    explicit ConsoleShell(std::unique_ptr<runtime::Host> host);
    ~ConsoleShell() = default;

    int run(int argc, char** argv);
    void processCommand(const std::string& line);
    void resetStateForFreshTask();
    void runPeriodicOversightIfDue(unsigned long long now_tick);
    [[nodiscard]] bool dispatchTerminalInputForTesting(const std::string& agent_id,
                                                       const std::string& text);

private:
    // ── Command handlers ─────────────────────────────────────────
    void cmdHelp();
    void cmdOptions();
    void cmdSet(const std::string& args);
    void cmdLauncher(const std::string& args);
    void cmdFenrus(const std::string& args);
    void cmdPrompt(const std::string& args);
    void cmdFollowUp(const std::string& args);
    void cmdRestore(const std::string& args);
    void cmdSessions();
    void cmdStatus();
    void cmdAgents();
    void cmdSelect(const std::string& args);
    void cmdChat(const std::string& args);
    void cmdSummary();
    void cmdTerminal(const std::string& args);

    // ── Internal helpers ─────────────────────────────────────────
    [[nodiscard]] AutomationController::State automationState();
    void startTask(const std::string& task_text);
    [[nodiscard]] bool dispatchFollowUpText(const std::string& text);
    [[nodiscard]] bool dispatchTerminalInput(const std::string& agent_id,
                                             const std::string& text);
    void persistRestorableSessionState(bool shutdown_snapshot);
    void pollUntilIdle();
    void pollRuntimeOnceLocked();
    void drainPendingWork();
    void refreshPreviewIfDirty();
    std::string buildAgentAttentionSummary(const std::string& agent_id) const;
    std::string rawAgentTranscript(const std::string& agent_id) const;
    std::string readableAgentTranscript(const std::string& agent_id,
                                        bool show_low_signal) const;
    LaunchProfile resolvedProfileForAgent(const std::string& agent_id) const;
    bool switchAgentToCodexOverride(const std::string& agent_id);
    bool autoFailoverPendingResumeToCodex(const std::string& agent_id,
                                          PendingResume& pending,
                                          unsigned long long now_tick);
    void clearSelectedAgentOverride();
    void setSelectedAgentLauncherPreset(LaunchPreset preset);
    void syncPrint(const std::string& text);
    void appendChatLine(ChatLineRole role,
                        const std::string& sender_utf8,
                        const std::string& text_utf8,
                        bool plan_related);
    void persistVisibleStateSoon(bool force = false);
    void startBackgroundPoller();
    void stopBackgroundPoller();
    std::string readMultilineInput();
    void enterTerminalMode(const std::string& agent_id);
    void exitTerminalMode();
    void processTerminalLine(const std::string& line);
    [[nodiscard]] std::string consolePrompt() const;
    SessionPreview buildPreview();
    void printAgentTree(const std::vector<AgentPreview>& agents, int indent);

    // ── WorkflowDelegate implementation ──────────────────────────
    void onChatLine(ChatLineRole role,
                    const std::string& sender_utf8,
                    const std::string& text_utf8,
                    bool plan_related) override;
    void onRunLogEvent(const std::string& event,
                       const std::string& detail) override;
    void onAgentStatusChanged(const std::string& agent_id,
                              const std::string& new_status) override;
    void onPhaseChanged(Phase old_phase, Phase new_phase,
                        const std::string& reason) override;
    void onStatusBarUpdate(int part, const std::string& text_utf8) override;
    void onTreeRefreshNeeded() override;
    void onTerminalTabsChanged() override;
    void onTeamPlanRefreshNeeded() override;

    std::string requestAgentSession(const std::string& id,
                                    const std::string& label_utf8,
                                    const std::string& role,
                                    const LaunchProfileRef& profile,
                                    const std::string& prompt,
                                    const std::string& cwd) override;
    bool requestPromptQueue(const std::string& process_id,
                            const std::string& prompt,
                            const std::string& tag,
                            bool resume_context,
                            bool prioritize) override;
    bool requestProjectTrust(const std::string& cwd) override;
    std::string requestAgentTranscript(const std::string& agent_id) const override;
    unsigned long long currentTickMs() const override;

    bool ensureProjectTrust(const std::string& cwd) override;
    bool dispatchPromptToRuntime(const std::string& agent_id,
                                 const std::string& prompt,
                                 const std::string& tag,
                                 const std::string& role,
                                 const std::string& cwd,
                                 bool fresh_context,
                                 bool prioritize) override;
    void onTerminalAgentRouted(const std::string& agent_id) override;

    void requestEranaCommentary(const std::string& stage_tag,
                                const std::string& subject_label,
                                const std::string& content,
                                const std::string& extra_context) override;
    void onValidationDone(const std::string& response) override;
    void dispatchInitialErasmusPlanIfReady(bool force) override;
    void startCompletedSessionFollowUpTask(const std::string& detail) override;
    int applySupervisorDirectivesFromResponse(
        const std::string& supervisor_id,
        const std::string& response,
        std::vector<std::string>* targets) override;
    bool applyPeerLeaderNote(const std::string& leader_id,
                             const std::string& response) override;
    void restoreAgentVisibleStatus(const std::string& agent_id) override;

    bool agentHasActiveOrPendingTurn(const std::string& agent_id) const override;
    bool agentHasTagActiveOrQueued(const std::string& agent_id,
                                   const std::string& tag) const override;
    void onStateAuditIssue(const std::string& title,
                           const std::string& detail) override;

    std::vector<std::string> activeExecAgentIds() const override;
    bool legacyProcessNeedsRecovery(const std::string& proc_id,
                                    const std::string& agent_id) const override;
    AgentProcessSnapshot agentProcessSnapshot(const std::string& agent_id) const override;
    AgentFailedRunSnapshot agentFailedRunSnapshot(const std::string& agent_id) const override;
    ManagedTerminalSnapshot agentManagedTerminalSnapshot(
        const std::string& agent_id) const override;
    ManagedTerminalSnapshot terminalControlSnapshotForAgent(
        const std::string& agent_id) const;
    ManagedTerminalSnapshot terminalControlSnapshotForAgent(
        const std::string& agent_id,
        const nlohmann::json& managed_snapshot) const;
    std::string getAgentLatestError(const std::string& agent_id) const override;
    void clearAgentFailedRun(const std::string& agent_id) override;
    bool abortStalledAgent(const std::string& agent_id,
                           const std::string& reason) override;
    bool nudgeStalledAgent(const std::string& agent_id,
                           const std::string& prompt,
                           const std::string& tag,
                           const std::string& reason) override;
    void markAgentTerminationHandled(const std::string& agent_id) override;
    std::string agentDerivedVisibleStatus(const std::string& agent_id) const override;
    std::string agentVisibleStatusReason(const std::string& agent_id) const override;
    void refreshRecentRestoreEntries() override;
    void requestResumePendingAgentPrompts(const std::string& sender_utf8,
                                          bool force_resume) override;

    bool agentNeedsRecoveryAttention(const std::string& agent_id) const override;
    std::string buildOversightPromptFor(const std::string& supervisor_id) const override;
    std::size_t agentTranscriptSize(const std::string& agent_id) const override;
    bool interruptActiveAgentRun(const std::string& agent_id,
                                 const std::string& reason) override;
    double agentCpuUsagePercent(const std::string& agent_id) const override;
    std::string agentCurrentModel(const std::string& agent_id) const override;
    void setAgentModelOverride(const std::string& agent_id,
                               const std::string& model) override;
    void setAgentReasoningEffortOverride(const std::string& agent_id,
                                         const std::string& effort) override;
    [[nodiscard]] std::string currentPhaseLabel() const override;
    [[nodiscard]] std::string runtimeModeLabel() const override;
    [[nodiscard]] std::string buildSnapshotJson() override;
    [[nodiscard]] std::string buildLightweightSnapshotJson() override;
    [[nodiscard]] nlohmann::json buildChatSnapshot() const override;
    [[nodiscard]] std::string summaryTextUtf8() const override;
    [[nodiscard]] nlohmann::json buildSessionPreviewSnapshot() const override;
    [[nodiscard]] nlohmann::json buildTerminalSnapshots() const override;
    [[nodiscard]] nlohmann::json buildManagedTerminalSnapshot() const override;
    [[nodiscard]] CommandResult runCommand(const std::vector<std::string>& command_args,
                                           const std::string& cwd,
                                           int timeout_ms) override;
    [[nodiscard]] bool confirmProjectTrust(const std::wstring& message,
                                           const std::wstring& title) override;
    void queueTeamCreation(const std::string& task) override;
    void selectAgentForAutomation(const std::string& agent_id,
                                  bool switch_to_terminal) override;
    void sendTerminalForAutomation(const std::string& agent_id,
                                   const std::string& text) override;
    bool setAgentModelOverrideForAutomation(const std::string& agent_id,
                                            const std::string& model,
                                            std::string& error) override;
    [[nodiscard]] bool restoreSessionFromPath(const std::filesystem::path& path,
                                              bool interactive_request) override;
    bool setControlTextForAutomation(const std::string& control,
                                     const std::wstring& text,
                                     std::string& error) override;
    bool clickControlForAutomation(const std::string& control,
                                   std::string& error) override;
    bool sendKeyForAutomation(const std::string& control,
                              const std::string& key,
                              bool shift,
                              bool ctrl,
                              bool alt,
                              std::string& error) override;
    bool selectComboForAutomation(const std::string& control,
                                  int index,
                                  std::string& error) override;
    bool setCheckForAutomation(const std::string& control,
                               bool checked,
                               std::string& error) override;
    bool selectTabForAutomation(const std::string& control,
                                int index,
                                std::string& error) override;
    bool invokeAutomationAction(const std::string& action,
                                std::string& error) override;
    std::string controlTextForAutomation(const std::string& control,
                                         std::string& error) override;
    nlohmann::json viewMetricsForAutomation(const std::string& control,
                                            std::string& error) override;
    bool captureWindowForAutomation(const std::filesystem::path& path,
                                    std::string& error) override;
    std::string selectedAgentId() const override;
    std::string selectedTerminalAgentId() const override;
    bool launchInstanceForAutomation(const nlohmann::json& request,
                                     nlohmann::json& response_payload,
                                     std::string& error_code,
                                     std::string& error_message) override;
    bool closeInstanceForAutomation(const nlohmann::json& request,
                                    nlohmann::json& response_payload,
                                    std::string& error_code,
                                    std::string& error_message) override;
    bool submitInitialPromptForAutomation(const nlohmann::json& request,
                                          nlohmann::json& response_payload,
                                          std::string& error_code,
                                          std::string& error_message) override;
    bool submitFollowUpForAutomation(const nlohmann::json& request,
                                     nlohmann::json& response_payload,
                                     std::string& error_code,
                                     std::string& error_message) override;
    bool setStartupProfileForAutomation(const nlohmann::json& request,
                                        nlohmann::json& response_payload,
                                        std::string& error_code,
                                        std::string& error_message) override;
    [[nodiscard]] nlohmann::json startupProfileSnapshotForAutomation() const override;
    std::wstring toWideText(const std::string& text) const override;
    enum class TerminalSelectionSource { Auto, Manual, Restored };
    void resetTerminalSelectionTracking();
    void markTerminalSelectionManual();
    void markTerminalSelectionRestored(const std::string& agent_id);
    [[nodiscard]] bool shouldAutoFocusTerminalRoute(const std::string& agent_id) const;

    // ── State ────────────────────────────────────────────────────
    // Phase G1 pImpl: held by unique_ptr for symmetry with AppWindow (Phase D3).
    std::unique_ptr<TeamWorkflowState> wf_;
    std::shared_ptr<TeamWorkflowController> ctrl_storage_;
    TeamWorkflowController& ctrl_;
    std::unique_ptr<runtime::Host> host_;
    std::unique_ptr<EnvironmentService> environment_service_;
    SessionRestoreService restore_service_;
    AutomationController automation_controller_{*this};

    LaunchProfile default_profile_;
    std::map<std::string, LaunchProfile> agent_overrides_;
    std::optional<LaunchPreset> fenrus_launcher_override_;
    std::string selected_agent_id_;
    std::string selected_terminal_agent_id_;
    std::string restored_terminal_selection_lock_;
    TerminalSelectionSource terminal_selection_source_ = TerminalSelectionSource::Auto;
    bool terminal_execution_autofocus_done_ = false;
    bool terminal_show_low_signal_ = false;
    std::string automation_prefix_ = "_console";
    std::filesystem::path automation_cmd_path_;
    std::filesystem::path automation_resp_path_;
    std::filesystem::path automation_events_path_;
    std::filesystem::path run_log_path_;
    std::filesystem::path artifact_dir_;
    std::filesystem::path run_artifact_dir_;
    std::filesystem::path restore_state_path_;
    long long auto_last_seq_ = 0;
    bool keep_automation_artifacts_ = false;
    bool headless_prompts_ = false;
    std::optional<bool> automation_trust_decision_;
    bool pending_resume_drain_active_ = false;
    mutable std::recursive_mutex state_mutex_;
    mutable std::mutex chat_mutex_;
    mutable std::mutex print_mutex_;

    bool running_ = false;
    bool preview_dirty_ = true;
    mutable bool chat_snapshot_dirty_ = true;
    mutable nlohmann::json cached_chat_snapshot_ = nlohmann::json::array();
    mutable SessionPreview cached_preview_;
    mutable nlohmann::json cached_preview_json_ = nlohmann::json::object();
    unsigned long long last_visible_state_persist_tick_ = 0;
    bool recent_restore_fallback_scanned_ = false;
    bool terminal_mode_active_ = false;
    unsigned int wrapper_parent_pid_ = 0;
    std::string wrapper_instance_id_;
    std::map<std::string, team_app::TerminalControlAction> last_terminal_control_action_by_agent_;

    std::atomic<bool> poll_stop_{false};
    std::thread poll_thread_;

    // Throttle for periodic stall-recovery sweeps inside the background
    // poller so we don't hammer agent inspection every 100 ms. Tick is
    // steady-clock ms; 0 means "hasn't run yet".
    unsigned long long last_stall_recovery_tick_ = 0;
    unsigned long long last_oversight_tick_ = 0;
};

} // namespace team_app
