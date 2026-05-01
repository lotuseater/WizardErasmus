#include "app_window.h"

#include "resources.h"
#include "team_workflow_controller.h"
#include "team_workflow_state.h"

#include <algorithm>
#include <cstdlib>

using namespace team_app;

namespace {

constexpr unsigned long long kRestoreStatePersistIntervalMs = 60000;
constexpr UINT WM_DEFERRED_CONSOLE_UI_APPLY = WM_APP + 0x32;
constexpr UINT WM_DEFERRED_TERMINAL_REFRESH = WM_APP + 0x33;

unsigned long long envUnsignedLongLongOrDefault(const char* name, unsigned long long fallback) {
    const char* raw = std::getenv(name);
    if (!raw || !*raw) {
        return fallback;
    }
    try {
        return std::stoull(raw);
    } catch (...) {
        return fallback;
    }
}

}  // namespace

void AppWindow::onTimer(UINT_PTR id) {
    if (in_move_size_loop_) {
        switch (id) {
        case IDT_OUTPUT_POLL:
            deferred_output_poll_ = true;
            return;
        case IDT_AUTOMATION:
            deferred_automation_poll_ = true;
            return;
        case IDT_TREE_REFRESH:
            deferred_tree_refresh_ = true;
            return;
        case IDT_OVERSIGHT:
            deferred_oversight_poll_ = true;
            return;
        case IDT_NETWORK:
            deferred_network_poll_ = true;
            return;
        case IDT_DEFERRED_RESUME:
            deferred_resume_poll_ = true;
            KillTimer(hwnd_, IDT_DEFERRED_RESUME);
            return;
        case IDT_SIDEBAR_ART:
            return;
        default:
            break;
        }
    }

    switch (id) {
    case IDT_OUTPUT_POLL: {
        if (console_wrapper_mode_) {
            static bool logged_first_wrapper_output_poll = false;
            const bool trace_this_poll = !logged_first_wrapper_output_poll;
            if (trace_this_poll) {
                logged_first_wrapper_output_poll = true;
                appendRunLogEvent("wrapper_output_poll_start");
            }
            if (automationCommandPending()) {
                pollAutomation();
            }
            pollConsoleRuntimeLaunch();
            if (trace_this_poll) {
                appendRunLogEvent("wrapper_output_poll_after_launch");
            }
            pollAutomation();
            processStartupAutomationRequests();
            if (automationCommandPending()) {
                // Automation can keep the wrapper permanently "busy" while the
                // hidden console continues planning/executing. Keep polling the
                // child anyway so snapshot/phase state stays truthful instead
                // of freezing at the last pre-command view.
                pollConsoleRuntime();
                flushPendingConsoleUiState(false);
                pollAutomation();
                break;
            }
            pollConsoleRuntime();
            if (trace_this_poll) {
                appendRunLogEvent("wrapper_output_poll_after_console");
            }
            if (automationCommandPending()) {
                pollAutomation();
                break;
            }
            flushPendingConsoleUiState(false);
            if (trace_this_poll) {
                appendRunLogEvent("wrapper_output_poll_after_flush");
            }
            flushDeferredUiRefreshes(current_tab_ == 2);
            if (trace_this_poll) {
                appendRunLogEvent("wrapper_output_poll_after_refresh");
            }
            pollAutomation();
            break;
        }
        pollAutomation();
        pumpRuntimeSessions(false);
        if (automationCommandPending()) {
            pollAutomation();
        }
        dispatchInitialErasmusPlanIfReady(false);
        if (automationCommandPending()) {
            pollAutomation();
        }
        processStartupAutomationRequests();
        if (automationCommandPending()) {
            pollAutomation();
        }
        break;
    }
    case IDT_AUTOMATION:
        if (console_wrapper_mode_) {
            static bool logged_first_wrapper_automation_poll = false;
            const bool trace_this_poll = !logged_first_wrapper_automation_poll;
            if (trace_this_poll) {
                logged_first_wrapper_automation_poll = true;
                appendRunLogEvent("wrapper_automation_poll_start");
            }
            if (automationCommandPending()) {
                pollAutomation();
            }
            pollConsoleRuntimeLaunch();
            if (trace_this_poll) {
                appendRunLogEvent("wrapper_automation_poll_after_launch");
            }
            processStartupAutomationRequests();
            pollAutomation();
            if (trace_this_poll) {
                appendRunLogEvent("wrapper_automation_poll_after_automation");
            }
            break;
        }
        pollAutomation();
        break;
    case IDT_TREE_REFRESH: {
        if (console_wrapper_mode_) {
            std::wstring status =
                std::to_wstring(countTreeAgents(wf_->tree_agents)) + L" agents";
            setStatusText(1, status);
            std::wstring mcp = L"MCP: " + toWide(wf_->mcp_status) + L"  Trust: " + toWide(wf_->trust_status);
            setStatusText(2, mcp);
            flushDeferredUiRefreshes(current_tab_ == 2);
            break;
        }
        int alive = 0;
        for (auto* proc : runtimeSessions()) {
            if (!proc->isDone()) {
                ++alive;
            }
        }
        std::wstring status = std::to_wstring(countTreeAgents(wf_->tree_agents)) + L" agents";
        if (alive > 0) {
            status += L"  " + std::to_wstring(alive) + L" active sessions";
        }
        setStatusText(1, status);
        std::wstring mcp = L"MCP: " + toWide(wf_->mcp_status) + L"  Trust: " + toWide(wf_->trust_status);
        setStatusText(2, mcp);
        flushDeferredUiRefreshes(current_tab_ == 2);
        recoverCompletedOperationalWorkersFromArtifacts();
        unsigned long long now_tick = static_cast<unsigned long long>(GetTickCount64());
        if (wf_->last_restore_state_persist_tick == 0 ||
            now_tick <= wf_->last_restore_state_persist_tick ||
            now_tick - wf_->last_restore_state_persist_tick >=
                envUnsignedLongLongOrDefault(
                    "WIZARD_TEAM_APP_PERSIST_INTERVAL_MS",
                    kRestoreStatePersistIntervalMs)) {
            persistRestorableSessionState(false);
            wf_->last_restore_state_persist_tick = now_tick;
        }
        break;
    }
    case IDT_OVERSIGHT: {
        ctrl_.runOversight(false);
        maybeRunEranaAdvisoryPass();
        break;
    }
    case IDT_NETWORK:
        monitorConnectivityAndResume();
        // Paused agents whose cooldown has elapsed need a periodic poke — the
        // only other automatic triggers (network recovery, deferred-restore
        // timer, manual "go on") don't fire during normal operation, so
        // without this call a paused agent sits forever until the user types
        // "go on". monitorConnectivityAndResume's WM_NETWORK_RESULT path only
        // runs when the HTTP probe is actually issued.
        if (!wf_->pending_agent_resumes.empty()) {
            resumePendingAgentPrompts(L"Periodic", true);
        }
        recoverCompletedOperationalWorkersFromArtifacts();
        ctrl_.recoverStalledAgents();
        ctrl_.runStateConsistencyAudit(StateAuditTrigger::Periodic);
        break;
    case IDT_DEFERRED_RESUME: {
        KillTimer(hwnd_, IDT_DEFERRED_RESUME);
        // Keep post-restore work sliced into short timer ticks so restore can
        // paint promptly even when a session saved many runtime sessions.
        bool did_work = false;
        UINT_PTR next_delay_ms = 500;
        const auto has_more_restore_work = [&]() {
            for (auto* proc : runtimeSessions()) {
                if (!proc) {
                    continue;
                }
                const std::string base_id = resolveAgentIdForProcess(proc->id);
                if (!wf_->pending_agent_resumes.contains(base_id) && !proc->isDone() &&
                    !proc->hProcess && !proc->awaitingResponse()) {
                    return true;
                }
            }
            for (const auto& [agent_id, pending] : wf_->pending_agent_resumes) {
                if (!pending.automatic_retry || trimCopy(pending.prompt).empty()) {
                    continue;
                }
                return true;
            }
            return false;
        };
        for (auto* proc : runtimeSessions()) {
            if (!proc) continue;
            std::string base_id = resolveAgentIdForProcess(proc->id);
            if (!wf_->pending_agent_resumes.contains(base_id) && !proc->isDone() &&
                !proc->hProcess && !proc->awaitingResponse()) {
                did_work = resumeRuntimeSession(proc->id);
                break;
            }
        }
        if (!did_work && !wf_->pending_agent_resumes.empty()) {
            did_work = resumePendingAgentPrompts(L"Restore", true) > 0;
        }
        if (!did_work) {
            if (deferred_restore_repair_pending_) {
                deferred_restore_repair_pending_ = false;
                const unsigned long long repair_start_tick = GetTickCount64();
                applyDeferredRestoreRepair();
                appendUiTraceTiming("restore_repair", GetTickCount64() - repair_start_tick);
            }
            // All agents resumed.  Run deferred post-restore work.
            if (!wf_->target_project_path.empty() &&
                wf_->project_scan_status == "error" &&
                wf_->project_scan_error == "project scan timed out") {
                wf_->project_scan_retry_count = 0;
                startProjectScan("restored session");
            }
            ctrl_.runStateConsistencyAudit(StateAuditTrigger::Transition);
        }
        if (did_work || has_more_restore_work()) {
            SetTimer(hwnd_, IDT_DEFERRED_RESUME, next_delay_ms, nullptr);
        }
        break;
    }
    case IDT_SIDEBAR_ART:
        if (sidebar_art_ && IsWindow(sidebar_art_)) {
            bool active = GetForegroundWindow() == hwnd_ && !IsIconic(hwnd_);
            if ((active || (sidebar_art_frame_ % 3ULL) == 0ULL) && !output_poll_in_progress_) {
                ++sidebar_art_frame_;
                InvalidateRect(sidebar_art_, nullptr, FALSE);
            } else {
                ++sidebar_art_frame_;
            }
        }
        break;
    default:
        break;
    }
}

void AppWindow::flushDeferredUiWorkAfterMoveSize() {
    // Do not burst deferred work immediately after WM_EXITSIZEMOVE.
    // The regular timers are already periodic, so posting every deferred poll
    // right away only creates a large catch-up spike exactly when Windows is
    // finishing move/size bookkeeping and repainting the window.
    deferred_automation_poll_ = false;
    deferred_output_poll_ = false;
    deferred_tree_refresh_ = false;
    deferred_oversight_poll_ = false;
    deferred_network_poll_ = false;
    if (console_wrapper_mode_ &&
        (console_pending_snapshot_dirty_ ||
         console_pending_chat_dirty_ ||
         console_pending_terminals_dirty_ ||
         console_pending_summary_dirty_) &&
        !console_ui_apply_deferred_for_move_size_) {
        console_ui_apply_deferred_for_move_size_ = true;
        PostMessageW(hwnd_, WM_DEFERRED_CONSOLE_UI_APPLY, 0, 0);
    }
    if (terminal_selection_dirty_ && !terminal_refresh_posted_) {
        terminal_refresh_posted_ = true;
        PostMessageW(hwnd_, WM_DEFERRED_TERMINAL_REFRESH, 0, 0);
    }
    if (deferred_resume_poll_) {
        deferred_resume_poll_ = false;
        SetTimer(hwnd_, IDT_DEFERRED_RESUME, 150, nullptr);
    }
}
