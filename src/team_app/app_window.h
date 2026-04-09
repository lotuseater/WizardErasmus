#pragma once

#include <windows.h>
#include <commctrl.h>

#include <atomic>
#include <filesystem>
#include <map>
#include <mutex>
#include <optional>
#include <string>
#include <thread>
#include <vector>

#include "agent_process.h"
#include "terminal_control.h"

struct ChatLine {
    std::wstring sender;
    std::wstring text;
    COLORREF color;
    bool plan_related = false;
};

struct TreeAgent {
    std::string id;
    std::wstring label;
    std::string role;
    std::string status;
    std::vector<TreeAgent> children;
};

struct WorkerSubplanState {
    std::string assignment;
    std::string plan;
    std::string erasmus_review;
    std::string fenrus_review;
    int review_round = 0;
    bool erasmus_review_complete = false;
    bool fenrus_review_complete = false;
    bool erasmus_wants_revision = false;
    bool fenrus_wants_revision = false;
    bool subworkers_launched = false;
    bool synthesis_started = false;
};

struct CompletionReviewState {
    std::string primary_reviewer;
    std::string secondary_reviewer;
    std::string primary_review;
    std::string secondary_review;
    int review_round = 0;
    bool primary_review_complete = false;
    bool secondary_review_complete = false;
    bool primary_wants_revision = false;
    bool secondary_wants_revision = false;
};

class AppWindow {
public:
    void setRestoreRequestPath(const std::filesystem::path& path) { requested_restore_path_ = path; }
    void setBuildFailedLogPath(const std::filesystem::path& path) { build_failed_log_path_ = path; }
    int run(HINSTANCE hInstance, int nCmdShow);

private:
    enum class Phase { Idle, Planning, Execution, Synthesis, Validation, Complete };
    enum class WorkerMode { Direct, Preprocessed, Tips };
    enum class TerminalPresentationMode { Raw, Mixed, Readable };
    enum class TeamRunMode { Simple, Full };
    enum class StateAuditTrigger { Transition, Periodic };

    static LRESULT CALLBACK wndProc(HWND, UINT, WPARAM, LPARAM);
    LRESULT handleMessage(HWND, UINT, WPARAM, LPARAM);

    void onCreate(HWND hwnd);
    void onSize(int w, int h);
    void onCommand(WORD id, WORD code);
    LRESULT onNotify(NMHDR* nmhdr);
    void onTimer(UINT_PTR id);
    void onDestroy();
    void flushDeferredUiWorkAfterMoveSize();

    void createToolbar(HWND parent, HINSTANCE hInst);
    void createTreeView(HWND parent, HINSTANCE hInst);
    void createSidebarArtStrip(HWND parent, HINSTANCE hInst);
    void createTabPanel(HWND parent, HINSTANCE hInst);
    void createStatusBar(HWND parent, HINSTANCE hInst);
    void refreshContentZOrder();
    void setStatusText(int part, const std::wstring& text);
    void reloadChatDisplay();
    void refreshSessionTitleUi();
    void startProjectScan(const std::string& reason = {});
    void abandonProjectScanThread();

    void showTab(int index);
    void refreshTree();
    void syncTerminalTabs();
    void selectAgent(const std::string& agent_id, bool switch_to_terminal = false);
    void updateTerminalSelection();
    void refreshDefaultLauncherUi();
    void refreshFenrusLauncherUi();
    LaunchProfile buildProfileFromToolbar(bool use_default) const;
    LaunchProfile buildProfileFromToolbarPreset(LaunchPreset preset, bool use_default) const;
    LaunchProfile profileForAgent(const std::string& agent_id) const;
    void syncOverridesWithDefaultLauncher(const LaunchProfile& previous_default);
    void handleSharedLauncherChange(const LaunchProfile& previous_default);
    void applyProfileToAgent(const std::string& agent_id, const LaunchProfile& profile, bool use_default);
    void setFenrusLauncherSelection(std::optional<LaunchPreset> preset,
                                    bool sync_with_shared_profile,
                                    bool announce);
    void syncManagedFenrusLauncherOverride();

    void onGoClicked(const std::wstring& taskOverride = {});
    void launchSimpleExecution();
    void onSimpleExecutionDone(const std::string& executor_id, const std::string& result);
    void spawnWorkers(const std::string& erasmusPlan);
    void onWorkersDone();
    bool demoteToExecutionPhase(const std::string& reason, const std::wstring& message = {});
    void onSynthesisDone(const std::string& synthesis);
    void startAutomaticFollowUpTask(const std::string& task, const std::string& validation);
    void startCompletedSessionFollowUpTask(const std::string& task);
    void onValidationDone(const std::string& validation);
    void updateAgentStatus(const std::string& idPrefix, const std::string& newStatus);
    void addChatLine(const std::wstring& sender, const std::wstring& text, COLORREF color, bool plan_related = false);
    void renderChatLine(const ChatLine& line);
    void renderSummaryView();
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
    std::string derivedVisibleStatus(const std::string& agent_id) const;
    std::string buildAgentStatusReason(const std::string& agent_id) const;
    std::string buildApprovalState(const std::string& agent_id) const;
    bool completionReviewReachedLimit(const std::string& subject_id) const;
    std::vector<std::string> pendingReviewSubjectsForReviewer(const std::string& reviewer_id) const;
    void restoreAgentVisibleStatus(const std::string& agent_id);
    void sendChatToErasmus();
    void markSupervisorDirty(const std::string& supervisor_id);
    void markRelevantSupervisorsDirty(const std::string& agent_id);
    std::vector<std::string> teamChatDirectiveTargetIds() const;
    void sendTerminalInputToSelectedAgent();
    void routePromptToAgent(const std::string& agent_id, const std::string& prompt,
                            const std::wstring& sender, bool add_chat_notice = false,
                            const std::string& tag_prefix = {});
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
    void clearRuntimeSessions();
    bool queueRuntimePrompt(const std::string& process_id, const std::string& prompt,
                            const std::string& tag, bool resume_context = true,
                            bool prioritize = false);
    bool sendRuntimeInput(const std::string& agent_id, const std::string& text,
                          bool append_newline = true);
    void resizeRuntimeSession(const std::string& agent_id, short cols, short rows);
    void pollRuntimeOutput();
    std::optional<nlohmann::json> snapshotRuntimeSession(const std::string& process_id) const;
    bool resumeRuntimeSession(const std::string& process_id);
    bool interruptRuntimeSession(const std::string& agent_id, const std::string& reason,
                                 bool requeue_active_task = false);
    bool abortRuntimeSession(const std::string& agent_id, const std::string& reason);
    void markRuntimeSessionCompletionHandled(const std::string& process_id);
    bool hasPendingResume(const std::string& agent_id) const;
    bool agentNeedsRecoveryAttention(const std::string& agent_id) const;
    std::string buildAgentAttentionSummary(const std::string& agent_id) const;
    std::vector<std::string> directChildAgentIds(const std::string& parent_id) const;
    std::vector<std::string> leaderExecutionWorkerIds() const;
    std::vector<std::string> executionSupervisorIds() const;
    std::vector<std::string> superviseeIds(const std::string& supervisor_id) const;
    std::string currentPhaseLabel() const;
    std::string leaderBaselineStatus(const std::string& leader_id) const;
    std::string synthesisAgentId() const;
    std::string validationAgentId() const;
    std::string buildFenrusPlanReviewPrompt() const;
    std::string buildPlanRecoveryPrompt() const;
    std::string buildWorkerSubplanReviewPrompt(const std::string& worker_id,
                                               const std::string& reviewer_id) const;
    std::string buildCompletionReviewPrompt(const std::string& subject_id,
                                            const std::string& reviewer_id,
                                            const CompletionReviewState* state = nullptr) const;
    std::string buildWorkerResultsSummary() const;
    std::string buildFinalSynthesisPrompt() const;
    std::string buildFinalValidationPrompt(const std::string& synthesis) const;
    std::string buildOversightPrompt(const std::string& supervisor_id);
    void requestEranaWarmup();
    void dispatchInitialErasmusPlanIfReady(bool force = false);
    void maybeRequestEranaCommentary(const std::string& stage_tag,
                                     const std::string& subject_label,
                                     const std::string& plan_text,
                                     const std::string& extra_context = {});
    std::string buildOptionalEranaAdvisory(const std::vector<std::string>& scopes) const;
    bool maybeRunOversight(bool forced = false);
    bool maybeRunEranaAdvisoryPass();
    void maybeRecoverStalledAgents();
    void runStateConsistencyAudit(StateAuditTrigger trigger);
    bool repairInconsistentAgentStates(StateAuditTrigger trigger);
    int countOpenStateAuditIssues() const;
    bool restoreMissingPendingResumeState();
    bool ensureCriticalReviewTurnsActive();
    bool ensureSubplanReviewActive(const std::string& worker_id);
    bool ensureCompletionReviewActive(const std::string& subject_id);
    bool ensurePhaseCriticalTurnActive();
    bool forceRecoverBlockedState(StateAuditTrigger trigger);
    bool agentHasActiveOrPendingTurn(const std::string& agent_id) const;
    std::string buildLeaderSupervisionProgressMarker(const std::string& leader_id) const;
    int applySupervisorDirectives(const std::string& supervisor_id, const std::string& response,
                                  const std::vector<std::string>* allowed_targets = nullptr);
    bool applyPeerLeaderNote(const std::string& leader_id, const std::string& response);
    bool isResumeCommand(const std::wstring& text) const;
    std::string cliPresetLabel() const;
    std::string codexStartupPauseDetail() const;
    std::wstring codexStartupPauseMessage(const std::wstring& label) const;
    void preserveCodexPromptForRetry(const std::string& agent_id, const std::wstring& label,
                                     const std::string& prompt, const std::string& tag);
    bool probeNetworkAvailability() const;
    void monitorConnectivityAndResume();
    int resumePendingAgentPrompts(const std::wstring& trigger_source, bool automatic_only);
    void showRecentRestoreMenu();
    bool restoreSessionFromPath(const std::filesystem::path& path, bool interactive_request);
    void persistRestorableSessionState(bool shutdown_snapshot);
    void refreshRecentRestoreEntries();
    void launchWorkerPlanning(const std::string& worker_id);
    void startWorkerSubplanReview(const std::string& worker_id);
    void finishWorkerSubplanReview(const std::string& worker_id);
    void launchSubworkersFor(const std::string& worker_id);
    void startCompletionReview(const std::string& subject_id);
    void recordCompletionReview(const std::string& subject_id, const std::string& reviewer_id,
                                const std::string& response);
    void handleValidationFailure(const std::string& validation);
    bool areAllSubworkersDone(const std::string& worker_id) const;
    void onSubworkersDone(const std::string& worker_id);
    std::string ensureAgentSession(const std::string& id, const std::wstring& label,
                                   const std::string& role, const std::string& cwd);
    void handleCompletedPrompt(const std::string& process_id, const CompletedPrompt& prompt);
    void handleAgentTermination(const std::string& process_id);
    void scheduleSelfRebuild();
    std::string classifySubworkerComplexity(const std::string& section,
                                               const std::string& worker_assignment);
    bool maybeEscalateSubworkerModel(const std::string& agent_id,
                                     const std::string& trigger,
                                     int failure_count);
    void handleBuildFailedOnStartup();

    void initAutomation();
    void pollAutomation();
    void shutdownAutomation();
    void writeBeaconFile();
    void removeBeaconEntry();
    void cleanupAutomationArtifactsOnExit();
    void pruneStaleArtifactDirectories();
    void initRunLog();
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
    bool automationInvoke(const std::string& action, std::string& error);
    std::string automationControlText(const std::string& control, std::string& error);
    std::string buildAgentTranscript(const std::string& agent_id) const;

    bool ensureCodexEnvironment(const LaunchProfile& profile, const std::string& cwd);
    bool ensureCodexMcpServer();
    bool ensureProjectTrust(const std::string& cwd);
    bool isProjectTrusted(const std::filesystem::path& path) const;
    bool writeProjectTrust(const std::filesystem::path& path);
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
    HWND session_title_label_ = nullptr;
    HWND task_label_ = nullptr;
    HWND task_hint_label_ = nullptr;
    HWND prompt_edit_ = nullptr;
    HWND go_button_ = nullptr;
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

    team_app::TerminalControl terminal_view_;

    HFONT font_ui_ = nullptr;
    HFONT font_title_ = nullptr;
    HFONT font_mono_ = nullptr;
    HFONT font_mono_bold_ = nullptr;
    HFONT font_bold_ = nullptr;
    HBRUSH bg_brush_ = nullptr;
    HBRUSH panel_brush_ = nullptr;
    HBRUSH edit_brush_ = nullptr;
    HBRUSH status_brush_ = nullptr;
    HBRUSH status_divider_brush_ = nullptr;

    int current_tab_ = 0;
    TerminalPresentationMode terminal_mode_ = TerminalPresentationMode::Readable;
    size_t terminal_last_rendered_size_ = 0;  // output buffer size at last render
    std::string terminal_last_rendered_agent_id_;
    std::string terminal_last_rendered_transcript_;
    std::wstring terminal_last_rendered_meta_text_;
    bool terminal_last_rendered_truncated_ = false;
    bool terminal_last_rendered_show_low_signal_ = false;
    bool chat_display_dirty_ = false;         // deferred rebuild after restore
    TeamRunMode run_mode_ = TeamRunMode::Full;
    bool terminal_show_low_signal_ = false;
    std::vector<ChatLine> chat_lines_;
    mutable std::mutex chat_mutex_;
    size_t current_session_chat_start_index_ = 0;
    std::string selected_agent_id_;
    std::string selected_terminal_agent_id_;
    std::string current_task_utf8_;
    bool workers_launched_ = false;
    int review_round_ = 0;
    static constexpr int kMaxReviewRounds = 3;
    int plan_recovery_attempts_ = 0;
    static constexpr int kMaxPlanRecoveryAttempts = 1;
    Phase phase_ = Phase::Idle;
    int workers_done_ = 0;
    int workers_errored_ = 0;
    static constexpr int kWorkerCount = 3;
    int oversight_round_ = 0;
    int task_counter_ = 0;

    struct PendingResume {
        std::string prompt;
        std::string tag;
        std::string detail;
        bool wait_for_network = false;
        bool automatic_retry = false;
        int resume_attempts = 0;
        unsigned long long queued_tick = 0;
        unsigned long long next_retry_tick = 0;
    };

    struct RecentRestoreEntry {
        std::filesystem::path state_path;
        std::filesystem::path run_dir;
        std::string session_id;
        std::string session_title;
        std::string task_excerpt;
        std::string phase;
        std::string saved_at;
        std::string project_path;
        unsigned int session_pid = 0;
        std::string shutdown_state;
    };

    std::string erasmus_history_;
    std::string fenrus_history_;
    std::string target_project_path_;
    std::string erasmus_plan_;
    std::string simple_execution_agent_;
    std::string simple_supervisor_agent_;
    std::string project_scan_status_ = "idle";
    std::string project_scan_error_;
    std::string project_summary_;
    std::string synthesis_result_;
    std::string validation_result_;
    std::string synthesis_agent_id_ = "erasmus";
    std::string validation_agent_id_ = "fenrus";
    int project_scan_retry_count_ = 0;
    bool retry_project_scan_after_trust_approval_ = false;
    bool plan_review_pending_ = false;
    std::map<std::string, WorkerSubplanState> worker_subplan_states_;
    std::map<std::string, CompletionReviewState> completion_review_states_;
    std::map<std::string, int> worker_redirects_without_progress_;
    std::map<std::string, size_t> worker_transcript_size_at_redirect_;
    std::map<std::string, std::string> worker_last_redirect_instruction_;
    std::map<std::string, size_t> leader_transcript_size_at_note_;
    std::map<std::string, std::string> leader_last_peer_note_;
    std::map<std::string, int> subworker_escalation_count_;
    std::map<std::string, std::string> subworker_assigned_complexity_;
    static constexpr int kMaxRedirectsWithoutProgress = 2;
    std::vector<std::string> deferred_follow_up_notes_;
    std::map<std::string, unsigned long long> supervisor_dirty_since_tick_;
    std::map<std::string, std::string> erana_advice_by_scope_;

    struct TokenMetrics {
        int total_agent_calls = 0;
        int preprocessed_calls = 0;
        int local_llm_calls = 0;
        int fallback_count = 0;
        int estimated_tokens_saved = 0;
        int interactive_sessions = 0;
        int subworker_light_model_launches = 0;
        int subworker_strong_model_launches = 0;
        int subworker_escalations = 0;
    };
    TokenMetrics token_metrics_;

    std::vector<TreeAgent> tree_agents_;
    std::map<std::string, LaunchProfile> agent_overrides_;
    std::optional<LaunchPreset> fenrus_launcher_override_;
    std::vector<std::string> terminal_tab_order_;
    std::map<std::string, bool> worker_finished_;
    std::map<std::string, std::string> last_completed_response_;
    std::map<std::string, std::string> legacy_prompt_tags_;
    std::map<std::string, std::string> legacy_prompt_agents_;
    std::map<std::string, std::string> legacy_prompt_bodies_;
    std::map<std::string, PendingResume> pending_agent_resumes_;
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
    std::string session_id_;
    std::string session_title_;
    std::vector<RecentRestoreEntry> recent_restore_entries_;

    AgentManager agents_;
    std::thread project_scan_thread_;
    std::atomic<bool> shutting_down_{ false };
    bool output_poll_in_progress_{ false };
    std::atomic<unsigned long long> project_scan_generation_{ 0 };
    std::atomic<bool> network_probe_in_flight_{ false };

    long long auto_last_seq_ = 0;
    std::string mcp_status_ = "not_checked";
    std::string mcp_detail_;
    std::string trust_status_ = "not_checked";
    std::string pending_trust_project_;
    bool codex_mcp_ready_ = false;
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
    bool deferred_tree_refresh_ = false;
    bool deferred_oversight_poll_ = false;
    bool deferred_network_poll_ = false;
    bool deferred_resume_poll_ = false;
    bool network_available_ = true;
    int network_probe_failures_ = 0;
    mutable std::atomic<unsigned long long> last_full_network_probe_tick_{ 0 };
    std::map<std::string, unsigned long long> agent_last_stall_recovery_tick_;
    std::map<std::string, size_t> agent_stall_output_size_;
    std::map<std::string, int> agent_stall_recovery_count_;
    std::map<std::string, std::string> agent_stall_recovery_scope_;
    std::map<std::string, std::string> agent_stall_progress_marker_;
    std::map<std::string, unsigned long long> agent_last_state_audit_recovery_tick_;
    std::map<std::string, size_t> agent_state_audit_output_size_;
    std::map<std::string, unsigned long long> review_recovery_next_tick_;
    std::map<std::string, int> review_recovery_attempts_;
    bool state_audit_running_ = false;
    unsigned long long last_restore_state_persist_tick_ = 0;
    unsigned long long last_team_plan_refresh_tick_ = 0;
    bool erana_enabled_ = false;
    unsigned long long last_erana_periodic_comment_tick_ = 0;
    unsigned long long initial_erana_warmup_deadline_tick_ = 0;
    unsigned long long sidebar_art_frame_ = 0;
    bool sidebar_art_enabled_ = true;
    bool initial_erasmus_plan_pending_ = false;
    bool keep_automation_artifacts_ = false;
    bool had_agent_errors_ = false;
    std::string shutdown_reason_ = "destroy";
    std::string pending_initial_erasmus_plan_prompt_;
    std::optional<bool> automation_trust_decision_;

    WNDPROC orig_prompt_proc_ = nullptr;
    WNDPROC orig_chat_proc_ = nullptr;
    WNDPROC orig_terminal_proc_ = nullptr;
    static LRESULT CALLBACK promptSubclass(HWND, UINT, WPARAM, LPARAM);
    static LRESULT CALLBACK chatSubclass(HWND, UINT, WPARAM, LPARAM);
    static LRESULT CALLBACK terminalSubclass(HWND, UINT, WPARAM, LPARAM);
};
