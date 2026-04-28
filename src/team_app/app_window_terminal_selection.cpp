#include "app_window.h"

#include "team_workflow_state.h"

#include <windows.h>
#include <windowsx.h>

#include <string>

using namespace team_app;

namespace {

using team_app::findTreeAgent;
using team_app::isLeaderId;
using team_app::trimCopy;

HTREEITEM findTreeItemByIdLocal(HWND tree, HTREEITEM item, const std::string& id) {
    while (item) {
        TVITEMW tv{};
        tv.mask = TVIF_PARAM;
        tv.hItem = item;
        if (TreeView_GetItem(tree, &tv)) {
            // Why: app_window_layout.cpp::refreshTree stores lParam as
            // tree_item_agent_ids_.back().c_str() — a const char*, not a
            // std::string*. Reinterpreting as std::string* hits an AV in
            // string::compare when MSVC's SSO layout is read out of sync
            // with the underlying char buffer (Apr 27 Hi-prompt crash dump:
            // findTreeItemByIdLocal+0xe8 → memcmp(NULL, "erasmus", 7)).
            auto* current = reinterpret_cast<const char*>(tv.lParam);
            if (current && id == current) {
                return item;
            }
        }
        if (HTREEITEM child = TreeView_GetChild(tree, item)) {
            if (HTREEITEM found = findTreeItemByIdLocal(tree, child, id)) {
                return found;
            }
        }
        item = TreeView_GetNextSibling(tree, item);
    }
    return nullptr;
}

} // namespace
void AppWindow::resetTerminalSelectionTracking() {
    terminal_selection_source_ = TerminalSelectionSource::Auto;
    terminal_execution_autofocus_done_ = false;
}

bool AppWindow::shouldAutoFocusTerminalRoute(const std::string& agent_id) const {
    const std::string routed = trimCopy(agent_id);
    if (routed.empty()) {
        return false;
    }
    if (terminal_selection_source_ != TerminalSelectionSource::Auto ||
        terminal_execution_autofocus_done_) {
        return false;
    }
    if (selected_terminal_agent_id_.empty() || selected_terminal_agent_id_ == routed) {
        return true;
    }
    if (!findTreeAgent(wf_->tree_agents, selected_terminal_agent_id_)) {
        return true;
    }
    return !isLeaderId(routed) && isLeaderId(selected_terminal_agent_id_);
}

void AppWindow::onTerminalAgentRouted(const std::string& agent_id) {
    if (!restored_terminal_selection_lock_.empty() &&
        !findTreeAgent(wf_->tree_agents, restored_terminal_selection_lock_)) {
        restored_terminal_selection_lock_.clear();
        if (terminal_selection_source_ == TerminalSelectionSource::Restored) {
            resetTerminalSelectionTracking();
        }
    }

    bool sync_tree_selection = false;
    if (!restored_terminal_selection_lock_.empty() &&
        findTreeAgent(wf_->tree_agents, restored_terminal_selection_lock_)) {
        selected_terminal_agent_id_ = restored_terminal_selection_lock_;
    } else if (shouldAutoFocusTerminalRoute(agent_id)) {
        selected_terminal_agent_id_ = agent_id;
        selected_agent_id_ = agent_id;
        terminal_execution_autofocus_done_ = true;
        sync_tree_selection = true;
    } else if (selected_terminal_agent_id_.empty()) {
        selected_terminal_agent_id_ = agent_id;
        selected_agent_id_ = agent_id;
        terminal_execution_autofocus_done_ = !isLeaderId(agent_id);
        sync_tree_selection = true;
    }
    syncTerminalTabs();
    if (sync_tree_selection) {
        if (HTREEITEM item = findTreeItemByIdLocal(tree_view_, TreeView_GetRoot(tree_view_), agent_id)) {
            suppress_tree_selection_ = true;
            TreeView_SelectItem(tree_view_, item);
            suppress_tree_selection_ = false;
        }
    }
    updateTerminalSelection(current_tab_ == 1);
}

bool AppWindow::automationSelectTreeAgent(const std::string& agent_id, std::string& error) {
    const std::string trimmed_id = trimCopy(agent_id);
    if (trimmed_id.empty()) {
        error = "missing agent_id";
        return false;
    }
    if (!tree_view_) {
        error = "tree view unavailable";
        return false;
    }
    HTREEITEM item = findTreeItemByIdLocal(tree_view_, TreeView_GetRoot(tree_view_), trimmed_id);
    if (!item) {
        error = "agent not found in tree";
        return false;
    }
    TreeView_SelectItem(tree_view_, item);
    return true;
}
