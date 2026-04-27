#include "app_window.h"

#include "terminal_control.h"
#include "team_workflow_state.h"

#include <windows.h>

#include <algorithm>
#include <cstdlib>
#include <filesystem>
#include <string>
#include <string_view>
#include <utility>

using namespace team_app;

namespace {

unsigned long long envUnsignedLongLongOrDefaultLocal(const char* name,
                                                     unsigned long long fallback) {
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

} // namespace

bool AppWindow::automationCommandPending() const {
    if (automation_cmd_path_.empty()) {
        return false;
    }
    std::error_code ec;
    if (!std::filesystem::exists(automation_cmd_path_, ec) || ec) {
        return false;
    }
    const auto size = std::filesystem::file_size(automation_cmd_path_, ec);
    return !ec && size > 0;
}

void AppWindow::flushDeferredUiRefreshes(bool force_summary) {
    const bool automation_pending = automationCommandPending();
    const bool slice_refreshes =
        automation_pending || (console_wrapper_mode_ && console_runtime_connected_);
    if (automation_pending) {
        return;
    }
    if (console_wrapper_mode_ && console_runtime_connected_) {
        pollConsoleSelectionSync();
    }
    if (tree_refresh_dirty_) {
        refreshTree();
        tree_refresh_dirty_ = false;
        if (slice_refreshes || automationCommandPending()) {
            return;
        }
    }
    if (terminal_tabs_dirty_) {
        syncTerminalTabs();
        terminal_tabs_dirty_ = false;
        if (slice_refreshes || automationCommandPending()) {
            return;
        }
    }
    if (terminal_selection_dirty_) {
        flushDeferredTerminalSelectionRefresh();
        if ((slice_refreshes && !terminal_selection_dirty_) || automationCommandPending()) {
            return;
        }
    }
    if ((summary_dirty_ || (force_summary && summaryNeedsRefresh())) &&
        (!console_wrapper_mode_ ||
         wf_->phase == Phase::Complete ||
         wf_->phase == Phase::Idle)) {
        ensureSummaryVisibleContent();
        summary_dirty_ = false;
    }
}

void AppWindow::flushDeferredTerminalSelectionRefresh() {
    if (!terminal_selection_dirty_) {
        return;
    }
    if (automationCommandPending()) {
        return;
    }
    if (current_tab_ != 1 && !terminal_runtime_resize_dirty_) {
        return;
    }

    const std::string target_agent = selected_terminal_agent_id_;
    const bool should_resize = terminal_runtime_resize_dirty_;
    const unsigned long long now = static_cast<unsigned long long>(GetTickCount64());
    if (console_wrapper_mode_ && current_tab_ == 1 && !should_resize) {
        const unsigned long long refresh_interval_ms =
            envUnsignedLongLongOrDefaultLocal("WIZARD_TEAM_APP_TERMINAL_REFRESH_MS", 250ULL);
        if (terminal_last_refresh_tick_ != 0 &&
            now >= terminal_last_refresh_tick_ &&
            now - terminal_last_refresh_tick_ < refresh_interval_ms) {
            return;
        }
    }
    terminal_selection_dirty_ = false;
    terminal_runtime_resize_dirty_ = false;

    if (current_tab_ == 1) {
        const bool defer_wrapper_render_for_automation =
            console_wrapper_mode_ &&
            now < automation_terminal_render_cooldown_until_tick_;
        if (!defer_wrapper_render_for_automation) {
            renderSelectedTerminalReadable();
        }
        terminal_last_refresh_tick_ = now;
    }

    if (!should_resize || target_agent.empty()) {
        return;
    }

    AgentProcess* proc = latestProcessForAgent(target_agent);
    if (!proc || !proc->isInteractive() || !terminal_view_->hwnd()) {
        return;
    }

    const short cols = static_cast<short>(std::max(40, terminal_view_->visibleCols()));
    const short rows = static_cast<short>(std::max(10, terminal_view_->visibleRows()));
    const auto requested = std::make_pair(cols, rows);
    auto it = terminal_last_requested_size_by_agent_.find(target_agent);
    if (it != terminal_last_requested_size_by_agent_.end() && it->second == requested) {
        return;
    }
    terminal_last_requested_size_by_agent_[target_agent] = requested;
    resizeRuntimeSession(target_agent, cols, rows);
}
