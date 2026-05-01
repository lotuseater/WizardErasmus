#pragma once

// Platform-neutral callback interface for the workflow controller.
// The platform shell (Win32 AppWindow or macOS TeamAppWindowController)
// implements this to receive notifications from TeamWorkflowController.
// Must not include <windows.h> or any platform-specific headers.

#include "team_types.h"

#include <string>
#include <vector>

namespace team_app {

struct LaunchProfileRef;  // forward declared from team_workflow_state.h

class WorkflowDelegate {
public:
    virtual ~WorkflowDelegate() = default;

    // ── Chat / logging ───────────────────────────────────────────
    virtual void onChatLine(ChatLineRole role,
                            const std::string& sender_utf8,
                            const std::string& text_utf8,
                            bool plan_related = false) = 0;
    virtual void onRunLogEvent(const std::string& event,
                               const std::string& detail = {}) = 0;

    // ── Agent status ─────────────────────────────────────────────
    virtual void onAgentStatusChanged(const std::string& agent_id,
                                      const std::string& new_status) = 0;
    virtual void onPhaseChanged(Phase old_phase, Phase new_phase,
                                const std::string& reason) = 0;

    // ── UI refresh requests ──────────────────────────────────────
    virtual void onStatusBarUpdate(int part, const std::string& text_utf8) = 0;
    virtual void onTreeRefreshNeeded() = 0;
    virtual void onTerminalTabsChanged() = 0;
    virtual void onTeamPlanRefreshNeeded() = 0;

    // ── Session management ───────────────────────────────────────
    // Controller asks the shell to create/restore runtime sessions.
    // Returns the process_id assigned to the new session.
    virtual std::string requestAgentSession(const std::string& id,
                                            const std::string& label_utf8,
                                            const std::string& role,
                                            const LaunchProfileRef& profile,
                                            const std::string& prompt,
                                            const std::string& cwd) = 0;

    // Queue a prompt into an existing runtime session.
    virtual bool requestPromptQueue(const std::string& process_id,
                                    const std::string& prompt,
                                    const std::string& tag,
                                    bool resume_context = true,
                                    bool prioritize = false) = 0;

    // Request the shell to approve project trust for a given working directory.
    virtual bool requestProjectTrust(const std::string& cwd) = 0;

    // Retrieve the transcript for an agent (controller needs this for oversight).
    virtual std::string requestAgentTranscript(const std::string& agent_id) const = 0;

    // Platform time source (milliseconds, monotonic).
    virtual unsigned long long currentTickMs() const = 0;

    // ── Prompt dispatch (platform session management) ──────────────
    // Dispatch a prompt to a runtime session for the given agent.
    // Returns true if the prompt was successfully queued.
    // On failure the delegate should NOT store PendingResume — the controller does that.
    virtual bool dispatchPromptToRuntime(const std::string& agent_id,
                                         const std::string& prompt,
                                         const std::string& tag,
                                         const std::string& role,
                                         const std::string& cwd,
                                         bool fresh_context,
                                         bool prioritize) = 0;

    // Optional diagnostic detail for the last runtime dispatch failure on an agent.
    [[nodiscard]] virtual std::string lastRuntimeDispatchFailureDetail(
        const std::string&) const {
        return {};
    }

    // Called after a prompt is routed to update terminal tab state.
    virtual void onTerminalAgentRouted(const std::string& agent_id) = 0;

    // ── Callbacks for methods still on platform shell (temporary) ──
    // These delegate back to AppWindow for logic not yet extracted.

    // Called when a completed prompt triggers Erana commentary.
    virtual void requestEranaCommentary(const std::string& stage_tag,
                                        const std::string& subject_label,
                                        const std::string& content,
                                        const std::string& extra_context = {}) = 0;

    // Called when a validation response is received.
    virtual void onValidationDone(const std::string& response) = 0;

    // Called when the initial Erasmus plan should be dispatched (Erana warmup done).
    virtual void dispatchInitialErasmusPlanIfReady(bool force) = 0;

    // Called for completed-session follow-up tasks.
    virtual void startCompletedSessionFollowUpTask(const std::string& detail) = 0;

    // Apply supervisor directives from a response — returns intervention count.
    virtual int applySupervisorDirectivesFromResponse(
        const std::string& supervisor_id,
        const std::string& response,
        std::vector<std::string>* targets = nullptr) = 0;

    // Apply a peer leader note from a response — returns true if note was sent.
    virtual bool applyPeerLeaderNote(const std::string& leader_id,
                                     const std::string& response) = 0;

    // Restore an agent's visible status based on current workflow state.
    virtual void restoreAgentVisibleStatus(const std::string& agent_id) = 0;

    // ── Agent process queries (Step 5d) ────────────────────────────
    // True if the agent currently has an active or queued prompt turn.
    virtual bool agentHasActiveOrPendingTurn(const std::string& agent_id) const = 0;

    // True if the agent's latest process has the given tag active or queued.
    virtual bool agentHasTagActiveOrQueued(const std::string& agent_id,
                                           const std::string& tag) const = 0;

    // ── State audit reporting (Step 5d) ────────────────────────────
    // Append a structured audit issue to the run artifact directory.
    virtual void onStateAuditIssue(const std::string& title,
                                   const std::string& detail) = 0;

    // ── Agent process inspection (Step 5e) ─────────────────────────
    // Snapshot of an agent's latest process state for state audit checks.
    struct AgentProcessSnapshot {
        bool exists = false;
        bool uses_exec_transport = false;
        bool awaiting_response = false;
        bool waiting_for_server_reply = false;
        bool has_finished_run = false;
        bool completion_handled = true;
        bool backend_is_legacy_pipe = false;
        bool is_done = false;
        unsigned long long server_wait_ms = 0;
        unsigned long long idle_ms = 0;
        unsigned long long run_ms = 0;
        std::string active_task_tag;
        std::size_t meaningful_output_size = 0;
    };

    // Snapshot of an agent's failed run, if present.
    struct AgentFailedRunSnapshot {
        bool present = false;
        std::string prompt;
        std::string tag;
        std::string detail;
        bool likely_transient = false;
    };

    // Snapshot of the managed terminal sidecar, when the latest runtime session
    // can be joined to one. Used to distinguish semantic terminal states such as
    // plan mode or trust/permissions prompts from ordinary stalled execution.
    struct ManagedTerminalSnapshot {
        bool present = false;
        std::string managed_session_id;
        std::string provider;
        std::string semantic_state;
        std::string state;
        std::string last_text_source;
        std::string last_delivery_mode;
        std::string last_no_focus_failure;
        std::string pwsh_pipe;
        std::string driver_pwsh_pipe;
        std::string spawn_via;
        std::string terminal_display_host;
        std::string pwsh_exe;
        std::string wt_exe;
        std::string wt_window_target;
        std::string wt_tab_title;
        std::string wt_tab_color;
        std::string powershell_analysis_cache_path;
        std::string powershell_analysis_cache_source;
        bool analysis_cache_isolated = false;
        bool terminal_live = false;
        bool terminal_writable = false;
        std::string terminal_control_mode;
        std::string terminal_view_mode;
    };

    // Returns the agent ids whose latest process uses exec transport.
    // Used by restoreMissingPendingResumeState to scan for failed runs.
    virtual std::vector<std::string> activeExecAgentIds() const = 0;

    // True if the legacy process for proc_id is still the latest for agent_id
    // and is NOT currently running (i.e. needs to be resumed). Used by the
    // legacy-prompt recovery loop.
    virtual bool legacyProcessNeedsRecovery(const std::string& proc_id,
                                            const std::string& agent_id) const = 0;

    // Inspect the latest process for an agent. exists=false if no process.
    virtual AgentProcessSnapshot agentProcessSnapshot(const std::string& agent_id) const = 0;

    // Inspect the failed run record for an agent's latest process.
    virtual AgentFailedRunSnapshot agentFailedRunSnapshot(const std::string& agent_id) const = 0;

    // Inspect the managed terminal sidecar joined to the agent's latest process.
    [[nodiscard]] virtual ManagedTerminalSnapshot agentManagedTerminalSnapshot(
        const std::string&) const {
        return {};
    }

    // Clear the failed-run record for an agent's latest process.
    virtual std::string getAgentLatestError(const std::string& agent_id) const = 0;
    virtual void clearAgentFailedRun(const std::string& agent_id) = 0;

    // Abort a stalled run on an agent. Returns true on success.
    virtual bool abortStalledAgent(const std::string& agent_id,
                                   const std::string& reason) = 0;

    // Insert a high-priority nudger turn ahead of the active run while
    // preserving that active run for resumption afterward. Used as a softer
    // recovery step before the hard stall watchdog aborts work.
    virtual bool nudgeStalledAgent(const std::string& agent_id,
                                   const std::string& prompt,
                                   const std::string& tag,
                                   const std::string& reason) = 0;

    // Mark agent termination as handled (wraps handleAgentTermination +
    // markRuntimeSessionCompletionHandled). Used after force-recovering a
    // blocked-but-finished critical turn.
    virtual void markAgentTerminationHandled(const std::string& agent_id) = 0;

    // Compute the visible status an agent should have based on workflow state.
    virtual std::string agentDerivedVisibleStatus(const std::string& agent_id) const = 0;

    // Build a human-readable reason describing why an agent is in its state.
    virtual std::string agentVisibleStatusReason(const std::string& agent_id) const = 0;

    // Refresh the recent-restore-entries list (called after duplicate lineage detection).
    virtual void refreshRecentRestoreEntries() = 0;

    // Resume any pending agent prompts (controller calls this after a state audit
    // recovers something). Implementation lives on AppWindow until Step 5g.
    virtual void requestResumePendingAgentPrompts(const std::string& sender_utf8,
                                                  bool force_resume) = 0;

    // ── Oversight bridges (Step 5f) ────────────────────────────────
    // True if the agent shows signs that supervision should look at it.
    // Bridges to AppWindow's existing implementation that inspects stall
    // timers, completion-review pending state, and pending resumes.
    virtual bool agentNeedsRecoveryAttention(const std::string& agent_id) const = 0;

    // Build the platform-shell-side oversight prompt for a supervisor.
    // Bridges to AppWindow::buildOversightPrompt which depends on transcript
    // helpers that still live on the platform shell.
    virtual std::string buildOversightPromptFor(const std::string& supervisor_id) const = 0;

    // Return the size in bytes of the agent's full transcript. Used by the
    // controller's redirect-progress detector.
    virtual std::size_t agentTranscriptSize(const std::string& agent_id) const = 0;

    // Interrupt the agent's currently active run with the given reason.
    // Returns true if an interrupt was issued.
    virtual bool interruptActiveAgentRun(const std::string& agent_id,
                                         const std::string& reason) = 0;

    // ── Stall recovery bridges (Step 5g) ───────────────────────────
    // Sample the CPU usage percentage of the agent's latest process.
    // Returns 0.0 if there is no live process. Used by stall detection
    // to skip agents that are still actively executing.
    virtual double agentCpuUsagePercent(const std::string& agent_id) const = 0;

    // ── Launch profile bridges (Phase A) ───────────────────────────
    // Return the current model string for an agent's resolved launch profile.
    // Used by maybeEscalateSubworkerModel to decide if escalation is needed.
    virtual std::string agentCurrentModel(const std::string& agent_id) const = 0;

    // Override the model for an agent's launch profile. Triggers any
    // platform-specific side effects (UI refresh, applying to live process).
    virtual void setAgentModelOverride(const std::string& agent_id,
                                       const std::string& model) = 0;

    // Override the reasoning effort for an agent's launch profile.
    virtual void setAgentReasoningEffortOverride(const std::string& agent_id,
                                                 const std::string& effort) = 0;
};

} // namespace team_app
