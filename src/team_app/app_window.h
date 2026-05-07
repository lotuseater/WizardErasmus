#pragma once

#include <windows.h>
#include <commctrl.h>

#include <atomic>
#include <deque>
#include <filesystem>
#include <map>
#include <memory>
#include <mutex>
#include <optional>
#include <future>
#include <string>
#include <string_view>
#include <thread>
#include <utility>
#include <vector>

#include "agent_process.h"
#include "automation_controller.h"
#include "environment_service.h"
// Phase F2: runtime_api.h removed; runtime::Host held by unique_ptr below.
#include "session_restore_service.h"
// Phase D2: document_view.h removed; the 3 chat/summary/readable_terminal
// DocumentView members are unique_ptr'd. document_model.h stays — two
// nested struct fields below still hold DocumentModel by value.
#include "document_model.h"
#include "managed_terminal_semantics.h"
// Phase F4: team_app_core_terminal.h removed; its free helpers are only
// referenced from .cpp partials, not from any declaration in this header.
// Phase D1: terminal_control.h removed; TerminalControl held by unique_ptr.
#include "team_shell_preview.h"
#include "team_types.h"
#include "team_workflow_delegate.h"
// Phase D3: team_workflow_state.h removed; wf_ held by unique_ptr below.

// Pull shared types into global scope for backward compatibility with existing code.
using team_app::ChatLine;
using team_app::ChatLineRole;
using team_app::TreeAgent;
using team_app::WorkerSubplanState;
using team_app::CompletionReviewState;
using team_app::PendingResume;
using team_app::RecentRestoreEntry;
using team_app::SessionPreview;
using team_app::TokenMetrics;

namespace team_app {
class TeamWorkflowController;
class TerminalControl;
class DocumentView;
struct TeamWorkflowState;
namespace runtime { class Host; }
}

class AppWindow : public team_app::WorkflowDelegate,
                  public team_app::EnvironmentService::Delegate,
                  public team_app::AutomationController::Delegate {
public:
    AppWindow();
    ~AppWindow();  // Defined in app_window.cpp where TerminalControl is complete.
    static constexpr UINT kDeferredAutomationSelectMessage = WM_APP + 0x34;
    static constexpr UINT kDeferredAutomationTabSelectMessage = WM_APP + 0x35;

    void setRestoreRequestPath(const std::filesystem::path& path) { requested_restore_path_ = path; }
    void setBuildFailedLogPath(const std::filesystem::path& path) { build_failed_log_path_ = path; }
    void setStartupTask(std::string task_utf8) {
        startup_initial_prompt_ = std::move(task_utf8);
        startup_requests_completed_ = false;
    }
    void setStartupFollowUp(std::string prompt_utf8) {
        startup_follow_up_prompt_ = std::move(prompt_utf8);
        startup_requests_completed_ = false;
    }
    void setStartupFollowUpAgent(std::string agent_id) {
        startup_follow_up_agent_id_ = std::move(agent_id);
        startup_requests_completed_ = false;
    }
    int run(HINSTANCE hInstance, int nCmdShow);

    // ── WorkflowDelegate overrides ──────────────────────────────
    void onChatLine(team_app::ChatLineRole role,
                    const std::string& sender_utf8,
                    const std::string& text_utf8,
                    bool plan_related = false) override;
    void onRunLogEvent(const std::string& event,
                       const std::string& detail = {}) override;
    void onAgentStatusChanged(const std::string& agent_id,
                              const std::string& new_status) override;
    void onPhaseChanged(team_app::Phase old_phase, team_app::Phase new_phase,
                        const std::string& reason) override;
    void onStatusBarUpdate(int part, const std::string& text_utf8) override;
    void onTreeRefreshNeeded() override;
    void onTerminalTabsChanged() override;
    void onTeamPlanRefreshNeeded() override;
    std::string requestAgentSession(const std::string& id,
                                    const std::string& label_utf8,
                                    const std::string& role,
                                    const team_app::LaunchProfileRef& profile,
                                    const std::string& prompt,
                                    const std::string& cwd) override;
    bool requestPromptQueue(const std::string& process_id,
                            const std::string& prompt,
                            const std::string& tag,
                            bool resume_context = true,
                            bool prioritize = false) override;
    bool requestProjectTrust(const std::string& cwd) override;
    std::string requestAgentTranscript(const std::string& agent_id) const override;
    unsigned long long currentTickMs() const override;
    CommandResult runCommand(const std::vector<std::string>& command_args,
                             const std::string& cwd,
                             int timeout_ms) override;
    bool confirmProjectTrust(const std::wstring& message,
                             const std::wstring& title) override;
    std::wstring toWideText(const std::string& text) const override;
    std::string buildSnapshotJson() override;
    std::string buildLightweightSnapshotJson() override;
    nlohmann::json buildChatSnapshot() const override;
    std::string summaryTextUtf8() const override;
    nlohmann::json buildSessionPreviewSnapshot() const override;
    nlohmann::json buildTerminalSnapshots() const override;
    nlohmann::json buildManagedTerminalSnapshot() const override;
    [[nodiscard]] std::string runtimeModeLabel() const override;
    void queueTeamCreation(const std::string& task) override;
    void selectAgentForAutomation(const std::string& agent_id,
                                  bool switch_to_terminal) override;
    void sendTerminalForAutomation(const std::string& agent_id,
                                   const std::string& text) override;
    bool setAgentModelOverrideForAutomation(const std::string& agent_id,
                                            const std::string& model,
                                            std::string& error) override;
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
    bool restoreSessionForAutomation(const nlohmann::json& request,
                                     nlohmann::json& response_payload,
                                     std::string& error_code,
                                     std::string& error_message) override;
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
                                const std::string& extra_context = {}) override;
    void onValidationDone(const std::string& response) override;
    void dispatchInitialErasmusPlanIfReady(bool force) override;
    void startCompletedSessionFollowUpTask(const std::string& detail) override;
    int applySupervisorDirectivesFromResponse(
        const std::string& supervisor_id,
        const std::string& response,
        std::vector<std::string>* targets = nullptr) override;
    bool applyPeerLeaderNote(const std::string& leader_id,
                             const std::string& response) override;
    void restoreAgentVisibleStatus(const std::string& agent_id) override;
    bool agentHasActiveOrPendingTurn(const std::string& agent_id) const override;
    bool agentHasTagActiveOrQueued(const std::string& agent_id,
                                   const std::string& tag) const override;
    void onStateAuditIssue(const std::string& title,
                           const std::string& detail) override;

    // Step 5e delegate overrides
    std::vector<std::string> activeExecAgentIds() const override;
    bool legacyProcessNeedsRecovery(const std::string& proc_id,
                                    const std::string& agent_id) const override;
    AgentProcessSnapshot agentProcessSnapshot(const std::string& agent_id) const override;
    AgentFailedRunSnapshot agentFailedRunSnapshot(const std::string& agent_id) const override;
    ManagedTerminalSnapshot agentManagedTerminalSnapshot(
        const std::string& agent_id) const override;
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

    // Step 5f delegate overrides
    bool agentNeedsRecoveryAttention(const std::string& agent_id) const override;
    std::string buildOversightPromptFor(const std::string& supervisor_id) const override;
    std::size_t agentTranscriptSize(const std::string& agent_id) const override;
    bool interruptActiveAgentRun(const std::string& agent_id,
                                 const std::string& reason) override;

    // Step 5g delegate overrides
    double agentCpuUsagePercent(const std::string& agent_id) const override;

    // Phase A delegate overrides (profile/model management bridges)
    std::string agentCurrentModel(const std::string& agent_id) const override;
    void setAgentModelOverride(const std::string& agent_id,
                               const std::string& model) override;
    void setAgentReasoningEffortOverride(const std::string& agent_id,
                                         const std::string& effort) override;
    std::string lastRuntimeDispatchFailureDetail(const std::string& agent_id) const override;

private:
    using Phase = team_app::Phase;
    using WorkerMode = team_app::WorkerMode;
    using TerminalPresentationMode = team_app::TerminalPresentationMode;
    using TeamRunMode = team_app::TeamRunMode;
    using StateAuditTrigger = team_app::StateAuditTrigger;

    static LRESULT CALLBACK wndProc(HWND, UINT, WPARAM, LPARAM);
    LRESULT handleMessage(HWND, UINT, WPARAM, LPARAM);

    void onCreate(HWND hwnd);
    void onSize(int w, int h);
    void onCommand(WORD id, WORD code);
    LRESULT onNotify(NMHDR* nmhdr);
    void onTimer(UINT_PTR id);
    void beginShutdown();
    void onDestroy();
    void flushDeferredUiWorkAfterMoveSize();

    void createToolbar(HWND parent, HINSTANCE hInst);
    void createTreeView(HWND parent, HINSTANCE hInst);
    void createSidebarArtStrip(HWND parent, HINSTANCE hInst);
    void createTabPanel(HWND parent, HINSTANCE hInst);
    void createStatusBar(HWND parent, HINSTANCE hInst);
    void refreshContentZOrder();
    void invalidateVisibleControl(HWND hwnd, bool erase = false);
    void invalidateCurrentTabControls();
    void setStatusText(int part, const std::wstring& text);
    void paintChrome(HDC hdc, const RECT& rc) const;
    void reloadChatDisplay();
    void refreshSessionTitleUi();
    void startProjectScan(const std::string& reason = {});
    void abandonProjectScanThread();

    void showTab(int index);
    void refreshTree();
    void syncTerminalTabs();
    void selectAgent(const std::string& agent_id, bool switch_to_terminal = false);
    void applyAgentSelection(const std::string& agent_id,
                             bool switch_to_terminal,
                             bool sync_tree_selection);
    void applyAutomationAgentSelection(const std::string& agent_id,
                                       bool switch_to_terminal);
    void updateTerminalSelection(bool defer_expensive_refresh = false);
    void queueTerminalSelectionRefresh(bool include_runtime_resize = true);
    void flushDeferredTerminalSelectionRefresh();
    void refreshDefaultLauncherUi();
    void refreshFenrusLauncherUi();
    LaunchProfile buildProfileFromToolbar(bool use_default) const;
    LaunchProfile buildProfileFromToolbarPreset(LaunchPreset preset, bool use_default) const;
    std::string currentToolbarProfilePayload() const;
    LaunchProfile profileForAgent(const std::string& agent_id) const;
    void syncOverridesWithDefaultLauncher(const LaunchProfile& previous_default);
    void handleSharedLauncherChange(const LaunchProfile& previous_default);
    void applyProfileToAgent(const std::string& agent_id, const LaunchProfile& profile, bool use_default);
    void setFenrusLauncherSelection(std::optional<LaunchPreset> preset,
                                    bool sync_with_shared_profile,
                                    bool announce);
    void syncManagedFenrusLauncherOverride();
    bool applyStartupProfileForAutomation(const nlohmann::json& request,
                                          std::string& error_code,
                                          std::string& error_message);

    void onGoClicked(const std::wstring& taskOverride = {});
    void launchSimpleExecution();
    void onSimpleExecutionDone(const std::string& executor_id, const std::string& result);
    void spawnWorkers(const std::string& erasmusPlan);
    void onWorkersDone();
    bool demoteToExecutionPhase(const std::string& reason, const std::wstring& message = {});
    void onSynthesisDone(const std::string& synthesis);
    void startAutomaticFollowUpTask(const std::string& task, const std::string& validation);
    void updateAgentStatus(const std::string& idPrefix, const std::string& newStatus);
    void addChatLine(const std::wstring& sender, const std::wstring& text, COLORREF color, bool plan_related = false);
    void renderChatLine(const ChatLine& line);
    void renderSummaryView();
    void setSummaryPlaceholderText(const std::wstring& detail);
    void ensureSummaryVisibleContent();
    bool areAllTreeAgentsSettled() const;
    bool summaryNeedsRefresh() const;
    std::filesystem::path teamPlanPath() const;
    std::string buildTeamPlanMarkdown() const;
    void refreshTeamPlanFile();
    void renderSelectedTerminalReadable();
    void refreshTerminalPresentationVisibility();
    void setTerminalPresentationMode(TerminalPresentationMode mode);
    std::wstring buildReadableTerminalTranscript(const std::string& agent_id, bool show_low_signal) const;
    std::wstring buildTerminalMetaText(const std::string& agent_id) const;
    WorkflowDelegate::ManagedTerminalSnapshot terminalControlSnapshotForAgent(
        const std::string& agent_id) const;
    WorkflowDelegate::ManagedTerminalSnapshot terminalControlSnapshotForAgent(
        const std::string& agent_id,
        const nlohmann::json& managed_snapshot) const;
    void recordTerminalControlAction(const std::string& agent_id,
                                     const std::string& actor,
                                     const std::string& text,
                                     const std::string& result);
    WorkflowDelegate::ManagedTerminalSnapshot selectedTerminalControlSnapshot() const;
    std::string derivedVisibleStatus(const std::string& agent_id) const;
    std::string buildAgentStatusReason(const std::string& agent_id) const;
    std::string buildApprovalState(const std::string& agent_id) const;
    bool completionReviewReachedLimit(const std::string& subject_id) const;
    std::vector<std::string> pendingReviewSubjectsForReviewer(const std::string& reviewer_id) const;
    void sendChatToErasmus();
    void recordUserMessageHistory(const std::wstring& text);
    void loadUserMessageHistory();
    void persistUserMessageHistory() const;
    bool navigateUserMessageHistory(bool older);
    bool canUseHistoryNavigation(HWND hwnd, bool older) const;
    std::filesystem::path userMessageHistoryPath() const;
    std::filesystem::path userMessageHistoryProjectPath(
        std::wstring_view text = {}) const;
    void markSupervisorDirty(const std::string& supervisor_id);
    void markRelevantSupervisorsDirty(const std::string& agent_id);
    std::vector<std::string> teamChatDirectiveTargetIds() const;
    void sendTerminalInputToSelectedAgent();
    void sendTerminalPresetToSelectedAgent();
    std::string nextTag(const std::string& prefix);
    std::string resolveAgentIdForProcess(const std::string& process_id) const;
    AgentProcess* latestProcessForAgent(const std::string& agent_id) const;
    std::vector<AgentProcess*> runtimeSessions() const;
    AgentProcess* runtimeSessionByProcessId(const std::string& process_id) const;
    std::string spawnRuntimeSession(const std::string& process_id,
                                    const std::string& role,
                                    const std::wstring& label,
                                    const LaunchProfile& profile,
                                    const std::string& prompt,
                                    const std::string& cwd);
    std::string restoreRuntimeSession(const nlohmann::json& state);
    void restoreDeferredRuntimeSessionsForAgent(const std::string& agent_id);
    void clearRuntimeSessions();
    bool queueRuntimePrompt(const std::string& process_id, const std::string& prompt,
                            const std::string& tag, bool resume_context = true,
                            bool prioritize = false);
    bool sendRuntimeInput(const std::string& agent_id, const std::string& text,
                          bool append_newline = true);
    void resizeRuntimeSession(const std::string& agent_id, short cols, short rows);
    bool pollRuntimeOutput();
    bool pumpRuntimeSessions(bool flush_ui_on_output);
    std::optional<nlohmann::json> snapshotRuntimeSession(const std::string& process_id) const;
    bool resumeRuntimeSession(const std::string& process_id);
    bool interruptRuntimeSession(const std::string& agent_id, const std::string& reason,
                                 bool requeue_active_task = false);
    bool abortRuntimeSession(const std::string& agent_id, const std::string& reason);
    void markRuntimeSessionCompletionHandled(const std::string& process_id);
    bool hasPendingResume(const std::string& agent_id) const;
    std::string buildAgentAttentionSummary(const std::string& agent_id) const;
    void refreshTerminalPresetOptions();
    [[nodiscard]] std::string selectedTerminalPresetCommand() const;
    [[nodiscard]] bool selectedTerminalSessionWritable() const;
    std::vector<std::string> directChildAgentIds(const std::string& parent_id) const;
    std::vector<std::string> leaderExecutionWorkerIds() const;
    std::vector<std::string> executionSupervisorIds() const;
    std::vector<std::string> superviseeIds(const std::string& supervisor_id) const;
    std::string currentPhaseLabel() const;
    std::string leaderBaselineStatus(const std::string& leader_id) const;
    std::string synthesisAgentId() const;
    std::string validationAgentId() const;
    void requestEranaWarmup();
    void maybeRequestEranaCommentary(const std::string& stage_tag,
                                     const std::string& subject_label,
                                     const std::string& plan_text,
                                     const std::string& extra_context = {});
    bool maybeRunEranaAdvisoryPass();
    bool isResumeCommand(const std::wstring& text) const;
    std::string cliPresetLabel() const;
    std::string codexStartupPauseDetail(const std::string& agent_id) const;
    std::wstring codexStartupPauseMessage(const std::wstring& label,
                                          const std::string& agent_id) const;
    bool switchAgentToCodexOverride(const std::string& agent_id);
    bool autoFailoverPendingResumeToCodex(const std::string& agent_id,
                                          PendingResume& pending,
                                          unsigned long long now_tick);
    void preserveCodexPromptForRetry(const std::string& agent_id, const std::wstring& label,
                                     const std::string& prompt, const std::string& tag);
    bool probeNetworkAvailability() const;
    void monitorConnectivityAndResume();
    void recoverCompletedOperationalWorkersFromArtifacts();
    int resumePendingAgentPrompts(const std::wstring& trigger_source, bool automatic_only);
    void showRecentRestoreMenu();
    bool restoreSessionFromPath(const std::filesystem::path& path, bool interactive_request);
    bool applyLoadedRestoreState(team_app::SessionRestoreService::RestoreData restored,
                                 const std::filesystem::path& state_path,
                                 bool erana_enabled,
                                 std::string cli_preset_label,
                                 std::vector<RecentRestoreEntry> recent_restore_entries,
                                 unsigned long long recent_restore_entries_refresh_tick,
                                 unsigned long long last_team_plan_refresh_tick);
    void applyDeferredRestoreRepair();
    void persistRestorableSessionState(bool shutdown_snapshot);
    void startQueuedPersistWrite();
    void startQueuedTeamPlanWrite();
    void flushDeferredUiRefreshes(bool force_summary);
    void queueTreeRefresh();
    void queueTerminalTabsRefresh();
    void markSummaryDirty();
    void processStartupAutomationRequests();
    void noteWorkflowActivity(const std::string& event, const std::string& detail = {});
    void launchWorkerPlanning(const std::string& worker_id);
    void startWorkerSubplanReview(const std::string& worker_id);
    void startCompletionReview(const std::string& subject_id);
    void handleValidationFailure(const std::string& validation);
    bool areAllSubworkersDone(const std::string& worker_id) const;
    void onSubworkersDone(const std::string& worker_id);
    std::string ensureAgentSession(const std::string& id, const std::wstring& label,
                                   const std::string& role, const std::string& cwd);
    void handleCompletedPrompt(const std::string& process_id, const CompletedPrompt& prompt);
    void handleAgentTermination(const std::string& process_id);
    void scheduleSelfRebuild();
    void scheduleRebuildAllInstances();
    void handleBuildFailedOnStartup();
    void initializeConsoleWrapperMode();
    void pollConsoleRuntimeLaunch();
    void finishDeferredStartup();
    void startConsoleInspectRequest();
    void requestConsoleSelectionSync(const std::string& agent_id,
                                     bool switch_to_terminal);
    void startConsoleSelectionSyncRequest();
    void pollConsoleSelectionSync();
    void reconnectConsoleRuntime(const std::string& reason);
    bool launchOwnedConsoleRuntime(std::string& error);
    bool attachConsoleRuntimeByPid(unsigned int pid,
                                   unsigned long timeout_ms,
                                   std::string& error);
    bool sendCommandToConsoleRuntime(const nlohmann::json& command_without_seq,
                                     unsigned long timeout_ms,
                                     nlohmann::json& response,
                                     std::string& error) const;
    void pollConsoleRuntime();
    void applyConsoleInspectPayload(const nlohmann::json& payload);
    void flushPendingConsoleUiState(bool force);
    void applyConsoleSnapshot(const nlohmann::json& snapshot);
    void applyConsoleChatSnapshot(const nlohmann::json& chat);
    void applyConsoleTerminalSnapshots(const nlohmann::json& terminals);
    void applyConsoleSummaryText(const std::string& summary_text);
    void syncSingleAgentTerminalMirror();
    void stopSingleAgentTerminalMirror();
    [[nodiscard]] std::string buildWrapperShellSnapshot() const;
    [[nodiscard]] SessionPreview buildSharedSessionPreview() const;
    enum class TerminalSelectionSource { Auto, Manual, Restored };
    void resetTerminalSelectionTracking();
    void markTerminalSelectionManual();
    void markTerminalSelectionRestored(const std::string& agent_id);
    [[nodiscard]] bool shouldAutoFocusTerminalRoute(const std::string& agent_id) const;
    void syncConsoleStartupProfileFromUi();
    void closeOwnedConsoleRuntime();

    void initAutomation();
    void pollAutomation();
    bool automationCommandPending() const;
    void shutdownAutomation();
    void writeBeaconFile();
    void cleanupAutomationArtifactsOnExit();
    void appendRunLogEvent(const std::string& event, const std::string& detail = {});
    void setPhase(Phase phase, const std::string& reason = {});
    void noteShutdownReason(const std::string& reason);
    std::string buildSnapshot();
    HWND automationControl(const std::string& name) const;
    bool automationSetText(const std::string& control, const std::wstring& text, std::string& error);
    bool automationClick(const std::string& control, std::string& error);
    bool automationSendKey(const std::string& control, const std::string& key,
                           bool shift, bool ctrl, bool alt, std::string& error);
    bool automationSelectCombo(const std::string& control, int index, std::string& error);
    bool automationSetCheck(const std::string& control, bool checked, std::string& error);
    bool automationSelectTab(const std::string& control, int index, std::string& error);
    bool automationSelectTreeAgent(const std::string& agent_id, std::string& error);
    bool automationInvoke(const std::string& action, std::string& error);
    std::string automationControlText(const std::string& control, std::string& error);
    nlohmann::json automationViewMetrics(const std::string& control, std::string& error);
    std::string buildAgentTranscript(const std::string& agent_id) const;
    void updateReadableTerminalCache(const std::string& agent_id);
    void rebuildReadableTerminalCache(const std::string& agent_id,
                                      const std::string& transcript,
                                      const std::wstring& meta_text,
                                      bool truncated);
    void appendReadableTerminalDelta(const std::string& agent_id,
                                     std::string_view delta);
    void refreshSelectedReadableTerminalView();
    const team_app::DocumentModel* selectedReadableTerminalDocument() const;
    std::string readableTerminalTextForSelectedAgent() const;
    void appendUiTraceTiming(const std::string& section,
                             unsigned long long elapsed_ms,
                             const std::string& detail = {});

    bool ensureCodexEnvironment(const LaunchProfile& profile, const std::string& cwd);
    bool ensureCodexMcpServer();
    bool ensureProjectTrust(const std::string& cwd);
    std::filesystem::path resolveRepoRoot() const;
    void paintSidebarArt(HDC hdc, const RECT& rc) const;

    static std::wstring toWide(const std::string& s);
    static std::string toUtf8(const std::wstring& s);
    static std::string jsonEscape(const std::string& s);
    static std::string quoteCmdArg(const std::string& arg);
    static LaunchPreset presetFromComboIndex(int idx);
    static int comboIndexForPreset(LaunchPreset preset);
    static TeamRunMode teamRunModeFromComboIndex(int idx);
    static int comboIndexForTeamRunMode(TeamRunMode mode);
    static LRESULT CALLBACK sidebarArtSubclass(HWND, UINT, WPARAM, LPARAM);

    HWND hwnd_ = nullptr;
    HWND app_icon_badge_ = nullptr;
    HWND session_title_label_ = nullptr;
    HWND restore_button_ = nullptr;
    HWND launcher_label_ = nullptr;
    HWND launcher_combo_ = nullptr;
    HWND fenrus_label_ = nullptr;
    HWND fenrus_combo_ = nullptr;
    HWND team_mode_label_ = nullptr;
    HWND team_mode_combo_ = nullptr;
    HWND danger_check_ = nullptr;
    HWND command_label_ = nullptr;
    HWND command_edit_ = nullptr;
    HWND sidebar_art_ = nullptr;
    HWND tree_view_ = nullptr;
    HWND tab_ctrl_ = nullptr;
    HWND agent_tab_ctrl_ = nullptr;
    HWND chat_display_ = nullptr;
    HWND chat_hint_label_ = nullptr;
    HWND chat_input_ = nullptr;
    HWND chat_send_ = nullptr;
    HWND terminal_meta_label_ = nullptr;
    HWND terminal_mode_combo_ = nullptr;
    HWND terminal_trace_check_ = nullptr;
    HWND terminal_preset_combo_ = nullptr;
    HWND terminal_preset_send_ = nullptr;
    HWND terminal_hint_label_ = nullptr;
    HWND terminal_rich_ = nullptr;
    HWND terminal_input_ = nullptr;
    HWND terminal_send_ = nullptr;
    HWND summary_text_ = nullptr;
    HWND status_bar_ = nullptr;
    HWND status_primary_ = nullptr;
    HWND status_agents_ = nullptr;
    HWND status_meta_ = nullptr;
    HWND status_divider_1_ = nullptr;
    HWND status_divider_2_ = nullptr;
    HWND status_top_glow_ = nullptr;

    // Phase D1+D2 pImpl: held by unique_ptr so app_window.h does not need
    // terminal_control.h or document_view.h. document_model.h still pulled
    // in (above) because nested filtered/trace_document members hold by value.
    std::unique_ptr<team_app::DocumentView> chat_view_;
    std::unique_ptr<team_app::DocumentView> readable_terminal_view_;
    std::unique_ptr<team_app::DocumentView> summary_view_;
    std::unique_ptr<team_app::TerminalControl> terminal_view_;
    std::unique_ptr<team_app::DocumentModel> chat_document_;
    std::unique_ptr<team_app::DocumentModel> terminal_placeholder_document_;
    std::unique_ptr<team_app::DocumentModel> summary_document_;
    HICON app_icon_small_ = nullptr;
    HICON app_icon_large_ = nullptr;

    HFONT font_ui_ = nullptr;
    HFONT font_title_ = nullptr;
    HFONT font_mono_ = nullptr;
    HFONT font_mono_bold_ = nullptr;
    HFONT font_bold_ = nullptr;
    HBRUSH bg_brush_ = nullptr;
    HBRUSH toolbar_brush_ = nullptr;
    HBRUSH panel_brush_ = nullptr;
    HBRUSH edit_brush_ = nullptr;
    HBRUSH status_brush_ = nullptr;
    HBRUSH status_divider_brush_ = nullptr;

    int current_tab_ = 0;
    TerminalPresentationMode terminal_mode_ = TerminalPresentationMode::Raw;
    size_t terminal_last_rendered_size_ = 0;  // output buffer size at last render
    std::string terminal_last_rendered_agent_id_;
    std::string terminal_last_rendered_transcript_;
    std::wstring terminal_last_rendered_meta_text_;
    bool terminal_last_rendered_truncated_ = false;
    bool terminal_last_rendered_show_low_signal_ = false;
    unsigned long long terminal_last_refresh_tick_ = 0;
    bool chat_display_dirty_ = false;         // deferred rebuild after restore
    bool terminal_show_low_signal_ = false;
    bool ui_trace_enabled_ = false;
    bool restore_in_progress_ = false;
    std::vector<std::wstring> user_message_history_;
    int user_message_history_index_ = -1;
    std::wstring user_message_history_draft_;
    mutable std::mutex chat_mutex_;
    unsigned long long chat_generation_ = 0;
    size_t current_session_chat_start_index_ = 0;
    std::string selected_agent_id_;
    std::string selected_terminal_agent_id_;
    std::string deferred_automation_select_agent_id_;
    bool deferred_automation_select_switch_to_terminal_ = true;
    bool deferred_automation_select_posted_ = false;
    int deferred_automation_tab_index_ = 0;
    bool deferred_automation_tab_select_posted_ = false;
    std::string restored_terminal_selection_lock_;
    std::string automation_terminal_selection_lock_;
    unsigned long long automation_terminal_selection_lock_until_tick_ = 0;
    TerminalSelectionSource terminal_selection_source_ = TerminalSelectionSource::Auto;
    bool terminal_execution_autofocus_done_ = false;

    // ── Workflow state (platform-neutral) ────────────────────────
    // Phase D3 pImpl: held by unique_ptr so app_window.h does not need
    // team_workflow_state.h. Initialized in the AppWindow ctor body.
    std::unique_ptr<team_app::TeamWorkflowState> wf_;
    std::shared_ptr<team_app::TeamWorkflowController> ctrl_storage_;
    team_app::TeamWorkflowController& ctrl_;

    // ── Win32-specific state ─────────────────────────────────────
    std::map<std::string, LaunchProfile> agent_overrides_;
    std::optional<LaunchPreset> fenrus_launcher_override_;
    std::vector<std::string> terminal_tab_order_;
    LaunchProfile default_profile_;
    std::string automation_prefix_ = "_auto";
    std::filesystem::path automation_cmd_path_;
    std::filesystem::path automation_resp_path_;
    std::filesystem::path automation_events_path_;
    std::filesystem::path run_log_path_;
    std::filesystem::path artifact_dir_;
    std::filesystem::path run_artifact_dir_;
    std::filesystem::path requested_restore_path_;
    std::filesystem::path build_failed_log_path_;
    std::filesystem::path restore_state_path_;
    std::string startup_initial_prompt_;
    std::string startup_follow_up_prompt_;
    std::string startup_follow_up_agent_id_;
    std::string pending_console_runtime_task_;
    unsigned long long console_next_task_dispatch_allowed_tick_ = 0;
    bool console_task_dispatch_inflight_ = false;
    std::future<nlohmann::json> console_task_dispatch_future_;
    std::string console_task_dispatch_task_;

    AgentManager agents_;
    std::unique_ptr<team_app::runtime::Host> runtime_host_;
    std::unique_ptr<team_app::AutomationController> automation_controller_;
    std::unique_ptr<team_app::EnvironmentService> environment_service_;
    std::unique_ptr<team_app::SessionRestoreService> session_restore_service_;
    std::vector<nlohmann::json> deferred_restore_session_states_;
    std::thread project_scan_thread_;
    std::atomic<bool> shutting_down_{ false };
    bool shutdown_started_ = false;
    bool output_poll_in_progress_{ false };
    std::atomic<unsigned long long> project_scan_generation_{ 0 };
    std::atomic<bool> network_probe_in_flight_{ false };

    long long auto_last_seq_ = 0;
    bool suppress_tree_selection_ = false;
    bool suppress_terminal_tab_selection_ = false;
    bool suppress_profile_ui_sync_ = false;
    bool fenrus_launcher_sync_with_shared_profile_ = false;
    bool recent_restore_fallback_scanned_ = false;
    bool headless_prompts_ = false;
    bool background_launch_mode_ = false;
    bool in_move_size_loop_ = false;
    bool deferred_output_poll_ = false;
    bool deferred_automation_poll_ = false;
    bool suppress_next_automation_poll_stall_ = false;
    bool deferred_tree_refresh_ = false;
    bool deferred_oversight_poll_ = false;
    bool deferred_network_poll_ = false;
    bool deferred_resume_poll_ = false;
    mutable std::atomic<unsigned long long> last_full_network_probe_tick_{ 0 };
    unsigned long long sidebar_art_frame_ = 0;
    bool sidebar_art_enabled_ = true;
    bool keep_automation_artifacts_ = false;
    bool deferred_restore_repair_pending_ = false;
    bool startup_requests_completed_ = true;
    bool startup_automation_after_paint_pending_ = false;
    bool console_wrapper_mode_ = true;
    bool console_runtime_connected_ = false;
    bool console_runtime_launch_failed_ = false;
    bool owns_console_runtime_ = false;
    bool suppress_console_selection_sync_ = false;
    bool console_selection_sync_dirty_ = false;
    bool console_pending_snapshot_dirty_ = false;
    bool console_pending_chat_dirty_ = false;
    bool console_pending_terminals_dirty_ = false;
    bool console_pending_managed_terminals_dirty_ = false;
    bool console_pending_summary_dirty_ = false;
    bool console_force_ui_apply_ = false;
    bool console_runtime_launch_inflight_ = false;
    bool console_inspect_inflight_ = false;
    bool console_selection_sync_inflight_ = false;
    bool console_profile_sync_inflight_ = false;
    bool console_profile_sync_pending_ = false;
    bool console_profile_sync_needed_on_connect_ = false;
    unsigned long long console_last_profile_sync_retry_tick_ = 0;
    unsigned long long console_post_restore_inspect_grace_until_tick_ = 0;
    bool console_ui_apply_deferred_for_move_size_ = false;
    bool deferred_startup_complete_ = false;
    std::optional<bool> automation_trust_decision_;
    unsigned long long restore_request_generation_ = 0;
    bool terminal_input_target_enabled_ = false;
    std::string pending_terminal_action_actor_ = "operator";
    bool tree_refresh_dirty_ = false;
    bool terminal_tabs_dirty_ = false;
    bool terminal_selection_dirty_ = false;
    bool terminal_runtime_resize_dirty_ = false;
    bool terminal_refresh_posted_ = false;
    unsigned long long automation_terminal_render_cooldown_until_tick_ = 0;
    bool summary_dirty_ = true;
    bool workflow_state_follow_up_pending_ = false;
    unsigned long long persist_generation_ = 0;
    unsigned long long team_plan_write_generation_ = 0;
    unsigned long long last_artifact_recovery_tick_ = 0;

    struct PendingPersistWrite {
        unsigned long long generation = 0;
        bool shutdown_snapshot = false;
        nlohmann::json state;
        team_app::TeamWorkflowState wf;
        std::filesystem::path run_artifact_dir;
        std::filesystem::path restore_state_path;
        std::string phase_label;
    };

    struct PendingTeamPlanWrite {
        unsigned long long generation = 0;
        std::filesystem::path path;
        std::string markdown;
    };

    std::mutex background_write_mutex_;
    bool persist_write_in_flight_ = false;
    bool team_plan_write_in_flight_ = false;
    std::optional<PendingPersistWrite> queued_persist_write_;
    std::optional<PendingTeamPlanWrite> queued_team_plan_write_;
    std::future<nlohmann::json> console_runtime_launch_future_;
    std::future<nlohmann::json> console_selection_sync_future_;
    std::future<nlohmann::json> console_inspect_future_;
    std::future<nlohmann::json> console_profile_sync_future_;
    std::string console_profile_sync_payload_;
    std::string console_selection_sync_agent_id_;
    std::string console_last_selected_agent_id_;
    bool console_selection_sync_switch_to_terminal_ = true;
    bool console_last_selected_switch_to_terminal_ = true;

    struct TerminalReadableCache {
        std::string transcript;
        std::wstring meta_text;
        team_app::DocumentModel filtered_document;
        team_app::DocumentModel trace_document;
        bool truncated = false;
        bool filtered_placeholder_pending = false;
        int filtered_hidden_lines = 0;
    };
    std::map<std::string, TerminalReadableCache> terminal_readable_cache_;
    std::map<std::string, team_app::TerminalControlAction> last_terminal_control_action_by_agent_;
    std::map<std::string, std::pair<short, short>> terminal_last_requested_size_by_agent_;
    std::deque<std::string> tree_item_agent_ids_;
    std::map<std::string, std::string> runtime_dispatch_failure_details_;
    std::map<std::string, std::string> remote_terminal_snapshots_;
    std::map<std::string, std::string> remote_status_by_agent_;
    std::map<std::string, std::string> remote_status_reason_by_agent_;
    unsigned int console_runtime_pid_ = 0;
    std::string console_runtime_instance_id_;
    std::string console_runtime_session_id_;
    std::string console_runtime_child_prefix_;
    std::string console_wrapper_instance_id_;
    std::filesystem::path console_runtime_cmd_path_;
    std::filesystem::path console_runtime_resp_path_;
    std::filesystem::path console_runtime_events_path_;
    HANDLE console_runtime_process_handle_ = nullptr;
    HANDLE console_runtime_job_handle_ = nullptr;
    std::string console_summary_text_;
    std::string console_last_snapshot_payload_;
    std::string console_last_chat_payload_;
    std::string console_last_terminals_payload_;
    std::string console_last_managed_terminals_payload_;
    std::string console_last_summary_text_;
    std::string console_snapshot_rev_;
    std::string console_chat_rev_;
    std::string console_terminals_rev_;
    std::string console_managed_terminals_rev_;
    std::string console_summary_rev_;
    std::string console_last_inspect_error_;
    std::string console_last_inspect_status_;
    unsigned long long console_last_inspect_result_tick_ = 0;
    unsigned long long console_last_inspect_start_tick_ = 0;
    unsigned long long console_next_inspect_allowed_tick_ = 0;
    unsigned long long console_post_task_inspect_grace_until_tick_ = 0;
    unsigned long long console_last_summary_sync_request_tick_ = 0;
    unsigned long long console_last_terminal_sync_request_tick_ = 0;
    std::string console_last_terminal_sync_agent_id_;
    std::string console_last_applied_profile_payload_;
    std::string console_last_applied_tree_payload_;
    std::string console_last_applied_selection_payload_;
    mutable unsigned long long chat_snapshot_generation_seen_ = 0;
    mutable nlohmann::json chat_snapshot_cache_ = nlohmann::json::array();
    mutable std::string shared_session_preview_cache_key_;
    mutable SessionPreview shared_session_preview_cache_;
    mutable nlohmann::json shared_session_preview_json_cache_ = nlohmann::json::object();
    nlohmann::json console_last_snapshot_state_;
    nlohmann::json console_pending_snapshot_;
    nlohmann::json console_pending_chat_;
    nlohmann::json console_pending_terminals_;
    nlohmann::json console_pending_managed_terminals_;
    std::string console_pending_summary_text_;
    unsigned long long console_last_ui_apply_tick_ = 0;
    unsigned long long console_last_successful_sync_tick_ = 0;
    bool console_snapshot_stale_ = true;
    HANDLE single_agent_terminal_mirror_process_ = nullptr;
    unsigned int single_agent_terminal_mirror_pid_ = 0;
    bool single_agent_terminal_mirror_managed_ = false;
    std::filesystem::path single_agent_terminal_mirror_log_path_;
    std::filesystem::path single_agent_terminal_mirror_capture_path_;
    std::string single_agent_terminal_mirror_title_;
    std::string single_agent_terminal_mirror_agent_id_;
    std::string single_agent_terminal_mirror_last_text_;
    bool single_agent_terminal_mirror_capture_only_ = false;

    WNDPROC orig_chat_proc_ = nullptr;
    WNDPROC orig_terminal_proc_ = nullptr;
    static LRESULT CALLBACK chatSubclass(HWND, UINT, WPARAM, LPARAM);
    static LRESULT CALLBACK terminalSubclass(HWND, UINT, WPARAM, LPARAM);
};
