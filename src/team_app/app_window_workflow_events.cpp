#include "app_window.h"

#include "resources.h"
#include "team_workflow_state.h"

#include <windows.h>
#include <windowsx.h>

#include <filesystem>
#include <fstream>
#include <iomanip>
#include <sstream>
#include <string>

using namespace team_app;

namespace {

using team_app::findTreeAgent;

HTREEITEM findTreeItemByIdLocal(HWND tree, HTREEITEM item, const std::string& id) {
    while (item) {
        TVITEMW tv{};
        tv.mask = TVIF_PARAM;
        tv.hItem = item;
        if (TreeView_GetItem(tree, &tv)) {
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

bool updateTreeItemTextLocal(HWND tree, const std::string& id, const std::wstring& text) {
    if (!tree) {
        return false;
    }
    HTREEITEM item = findTreeItemByIdLocal(tree, TreeView_GetRoot(tree), id);
    if (!item) {
        return false;
    }
    TVITEMW tv{};
    tv.mask = TVIF_TEXT;
    tv.hItem = item;
    tv.pszText = const_cast<wchar_t*>(text.c_str());
    return TreeView_SetItem(tree, &tv) != FALSE;
}

std::string markdownTimestampNowLocal() {
    SYSTEMTIME st{};
    GetLocalTime(&st);
    std::ostringstream out;
    out << std::setfill('0')
        << std::setw(4) << st.wYear << '-'
        << std::setw(2) << st.wMonth << '-'
        << std::setw(2) << st.wDay << ' '
        << std::setw(2) << st.wHour << ':'
        << std::setw(2) << st.wMinute << ':'
        << std::setw(2) << st.wSecond;
    return out.str();
}

void appendStateAuditIssueMarkdownLocal(const std::filesystem::path& run_dir,
                                        const std::string& title,
                                        const std::string& detail) {
    if (run_dir.empty() || title.empty() || detail.empty()) {
        return;
    }

    std::error_code ec;
    std::filesystem::create_directories(run_dir, ec);
    std::filesystem::path path = run_dir / "state_audit_issues.md";
    bool new_file = !std::filesystem::exists(path, ec);
    std::ofstream out(path, std::ios::binary | std::ios::app);
    if (!out) {
        return;
    }
    if (new_file) {
        out << "# Team App State Audit Issues\n\n";
    }
    out << "## " << markdownTimestampNowLocal() << " - " << title << "\n\n";
    out << detail << "\n\n";
}

} // namespace

void AppWindow::onChatLine(team_app::ChatLineRole role,
                           const std::string& sender_utf8,
                           const std::string& text_utf8,
                           bool plan_related) {
    COLORREF color = kDimText;
    switch (role) {
    case team_app::ChatLineRole::System:  color = kTextColor;    break;
    case team_app::ChatLineRole::Erasmus: color = kErasmusColor; break;
    case team_app::ChatLineRole::Fenrus:  color = kFenrusColor;  break;
    case team_app::ChatLineRole::Erana:   color = kEranaColor;   break;
    case team_app::ChatLineRole::Worker:  color = kWorkerColor;  break;
    case team_app::ChatLineRole::Error:   color = kErrorColor;   break;
    case team_app::ChatLineRole::User:    color = kTextColor;    break;
    case team_app::ChatLineRole::Dim:     color = kDimText;      break;
    }
    addChatLine(toWide(sender_utf8), toWide(text_utf8), color, plan_related);
}

void AppWindow::onRunLogEvent(const std::string& event, const std::string& detail) {
    appendRunLogEvent(event, detail);
}

void AppWindow::onStateAuditIssue(const std::string& title,
                                  const std::string& detail) {
    appendStateAuditIssueMarkdownLocal(run_artifact_dir_, title, detail);
}

void AppWindow::onAgentStatusChanged(const std::string& agent_id,
                                     const std::string& new_status) {
    // Sidebar portrait refresh for leaders
    if ((agent_id == "erasmus" || agent_id == "fenrus") && sidebar_art_) {
        InvalidateRect(sidebar_art_, nullptr, FALSE);
    }
    // Update tree view text
    const TreeAgent* agent = findTreeAgent(wf_->tree_agents, agent_id);
    if (agent) {
        std::wstring tree_text = agent->label + L" [" + toWide(new_status) + L"]";
        if (!updateTreeItemTextLocal(tree_view_, agent_id, tree_text)) {
            refreshTree();
        }
    }
}
