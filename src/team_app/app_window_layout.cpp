#include "app_window.h"

#include "resources.h"

#include <algorithm>
#include <functional>
#include <windowsx.h>

namespace {

using team_app::flattenTreeAgents;

std::wstring controlText(HWND hwnd) {
    int len = GetWindowTextLengthW(hwnd);
    if (len <= 0) {
        return {};
    }
    std::wstring text(static_cast<size_t>(len + 1), L'\0');
    int written = GetWindowTextW(hwnd, text.data(), len + 1);
    text.resize(static_cast<size_t>(std::max(written, 0)));
    return text;
}

bool setWindowTextIfChanged(HWND hwnd, const std::wstring& text) {
    if (!hwnd) {
        return false;
    }
    if (controlText(hwnd) == text) {
        return false;
    }
    SetWindowTextW(hwnd, text.c_str());
    return true;
}

bool showWindowIfNeeded(HWND hwnd, bool visible) {
    if (!hwnd) {
        return false;
    }
    bool currently_visible = IsWindowVisible(hwnd) != FALSE;
    if (currently_visible == visible) {
        return false;
    }
    ShowWindow(hwnd, visible ? SW_SHOW : SW_HIDE);
    return true;
}

void moveDropDownListCombo(HWND hwnd, int x, int y, int width, int closed_height) {
    if (!hwnd) {
        return;
    }
    RECT rc{};
    int total_height = closed_height;
    if (GetWindowRect(hwnd, &rc)) {
        total_height = std::max(total_height, static_cast<int>(rc.bottom - rc.top));
    }
    MoveWindow(hwnd, x, y, width, total_height, FALSE);
}

// flattenTreeAgents — now in team_types.h

HTREEITEM findTreeItemById(HWND tree, HTREEITEM item, const std::string& id) {
    while (item) {
        TVITEMW tvi{};
        tvi.mask = TVIF_PARAM;
        tvi.hItem = item;
        if (TreeView_GetItem(tree, &tvi)) {
            const char* item_id = reinterpret_cast<const char*>(tvi.lParam);
            if (item_id && id == item_id) {
                return item;
            }
        }
        if (HTREEITEM child = TreeView_GetChild(tree, item)) {
            if (HTREEITEM found = findTreeItemById(tree, child, id)) {
                return found;
            }
        }
        item = TreeView_GetNextSibling(tree, item);
    }
    return nullptr;
}

}  // namespace

void AppWindow::refreshContentZOrder() {
    auto raise = [](HWND hwnd) {
        if (hwnd) {
            SetWindowPos(hwnd, HWND_TOP, 0, 0, 0, 0,
                SWP_NOMOVE | SWP_NOSIZE | SWP_NOACTIVATE | SWP_NOOWNERZORDER);
        }
    };

    raise(session_title_label_);
    raise(team_mode_label_);
    raise(team_mode_combo_);
    raise(launcher_label_);
    raise(launcher_combo_);
    raise(fenrus_label_);
    raise(fenrus_combo_);
    raise(danger_check_);
    raise(command_label_);
    raise(command_edit_);
    raise(sidebar_art_);
    raise(tree_view_);
    raise(tab_ctrl_);
    raise(chat_display_);
    raise(chat_hint_label_);
    raise(chat_input_);
    raise(chat_send_);

    raise(agent_tab_ctrl_);
    raise(terminal_meta_label_);
    raise(terminal_mode_combo_);
    raise(terminal_trace_check_);
    raise(terminal_view_.hwnd());
    raise(terminal_rich_);
    raise(terminal_hint_label_);
    raise(terminal_input_);
    raise(terminal_send_);

    raise(summary_text_);
    raise(status_bar_);
    raise(status_top_glow_);
    raise(status_divider_1_);
    raise(status_divider_2_);
    raise(status_primary_);
    raise(status_agents_);
    raise(status_meta_);
}

void AppWindow::onSize(int w, int h) {
    if (w <= 0 || h <= 0) {
        return;
    }

    // Suppress redraws while repositioning all controls, then do a single
    // batched redraw at the end to eliminate flicker.
    SendMessageW(hwnd_, WM_SETREDRAW, FALSE, 0);

    MoveWindow(session_title_label_, 12, 8, std::max(220, w - 24), 24, FALSE);
    MoveWindow(task_label_, 12, 38, 180, 20, FALSE);
    MoveWindow(task_hint_label_, std::max(220, w - 392), 38, 380, 20, FALSE);
    MoveWindow(prompt_edit_, 12, 60, std::max(200, w - 224), 68, FALSE);
    MoveWindow(restore_button_, w - 196, 60, 104, 68, FALSE);
    MoveWindow(go_button_, w - 84, 60, 72, 68, FALSE);
    MoveWindow(team_mode_label_, 12, 136, 120, 20, FALSE);
    MoveWindow(launcher_label_, 146, 136, 120, 20, FALSE);
    MoveWindow(fenrus_label_, 290, 136, 120, 20, FALSE);
    MoveWindow(command_label_, 566, 136, 190, 20, FALSE);
    moveDropDownListCombo(team_mode_combo_, 12, 158, 120, 32);
    moveDropDownListCombo(launcher_combo_, 146, 158, 130, 32);
    moveDropDownListCombo(fenrus_combo_, 290, 158, 130, 32);
    MoveWindow(danger_check_, 434, 160, 118, 28, FALSE);
    MoveWindow(command_edit_, 566, 158, std::max(120, w - 578), 32, FALSE);

    int content_top = kToolbarHeight;
    int content_h = h - kToolbarHeight - kStatusHeight;
    int right_x = kTreeWidth;
    int right_w = std::max(100, w - kTreeWidth);
    int tree_h = content_h;
    if (sidebar_art_) {
        int art_h = std::min(kSidebarArtHeight, std::max(112, content_h / 3));
        tree_h = std::max(96, content_h - art_h);
        MoveWindow(sidebar_art_, 0, content_top + tree_h, kTreeWidth, art_h, FALSE);
    }

    MoveWindow(tree_view_, 0, content_top, kTreeWidth, tree_h, FALSE);
    MoveWindow(tab_ctrl_, right_x, content_top, right_w, content_h, FALSE);

    RECT tab_rc{};
    GetClientRect(tab_ctrl_, &tab_rc);
    TabCtrl_AdjustRect(tab_ctrl_, FALSE, &tab_rc);
    int cx = right_x + tab_rc.left;
    int cy = content_top + tab_rc.top;
    int cw = tab_rc.right - tab_rc.left;
    int ch = tab_rc.bottom - tab_rc.top;
    int hint_h = 24;
    int input_h = 74;
    int send_w = 76;
    int terminal_header_h = 28;

    MoveWindow(chat_display_, cx, cy, cw, std::max(50, ch - input_h - hint_h - 10), FALSE);
    MoveWindow(chat_hint_label_, cx, cy + ch - input_h - hint_h - 6, std::max(80, cw - send_w - 6), hint_h, FALSE);
    MoveWindow(chat_input_, cx, cy + ch - input_h, std::max(50, cw - send_w - 4), input_h, FALSE);
    MoveWindow(chat_send_, cx + cw - send_w, cy + ch - input_h, send_w, input_h, FALSE);

    MoveWindow(agent_tab_ctrl_, cx, cy, cw, ch, FALSE);
    RECT agent_rc{};
    GetClientRect(agent_tab_ctrl_, &agent_rc);
    TabCtrl_AdjustRect(agent_tab_ctrl_, FALSE, &agent_rc);
    int tcx = cx + agent_rc.left;
    int tcy = cy + agent_rc.top;
    int tcw = agent_rc.right - agent_rc.left;
    int tch = agent_rc.bottom - agent_rc.top;
    MoveWindow(terminal_meta_label_, tcx, tcy + 2, std::max(120, tcw - 128), terminal_header_h, FALSE);
    MoveWindow(terminal_mode_combo_, tcx, tcy, 0, 0, FALSE);
    MoveWindow(terminal_trace_check_, tcx + std::max(120, tcw - 120), tcy + 4, 116, 22, FALSE);

    int terminal_body_y = tcy + terminal_header_h + 6;
    int terminal_body_h = std::max(50, tch - input_h - hint_h - terminal_header_h - 16);
    MoveWindow(terminal_view_.hwnd(), tcx, terminal_body_y, tcw, terminal_body_h, FALSE);
    MoveWindow(terminal_rich_, tcx, terminal_body_y, tcw, terminal_body_h, FALSE);
    MoveWindow(terminal_hint_label_, tcx, tcy + tch - input_h - hint_h - 6, std::max(80, tcw - send_w - 6), hint_h, FALSE);
    MoveWindow(terminal_input_, tcx, tcy + tch - input_h, std::max(50, tcw - send_w - 4), input_h, FALSE);
    MoveWindow(terminal_send_, tcx + tcw - send_w, tcy + tch - input_h, send_w, input_h, FALSE);

    MoveWindow(summary_text_, cx, cy, cw, ch, FALSE);
    int status_y = std::max(0, h - kStatusHeight);
    MoveWindow(status_bar_, 0, status_y, w, kStatusHeight, FALSE);
    MoveWindow(status_top_glow_, 0, status_y, w, 2, FALSE);
    MoveWindow(status_divider_1_, 330, status_y + 6, 1, std::max(8, kStatusHeight - 12), FALSE);
    MoveWindow(status_divider_2_, 570, status_y + 6, 1, std::max(8, kStatusHeight - 12), FALSE);
    MoveWindow(status_primary_, 12, status_y + 6, 306, kStatusHeight - 10, FALSE);
    MoveWindow(status_agents_, 344, status_y + 6, 214, kStatusHeight - 10, FALSE);
    MoveWindow(status_meta_, 584, status_y + 6, std::max(120, w - 596), kStatusHeight - 10, FALSE);
    SendMessageW(tab_ctrl_, TCM_SETITEMSIZE, 0, MAKELPARAM(144, 32));
    SendMessageW(agent_tab_ctrl_, TCM_SETITEMSIZE, 0, MAKELPARAM(132, 30));
    refreshContentZOrder();
    updateTerminalSelection();

    // Re-enable drawing and do a single full redraw pass for all children.
    SendMessageW(hwnd_, WM_SETREDRAW, TRUE, 0);
    RedrawWindow(hwnd_, nullptr, nullptr, RDW_INVALIDATE | RDW_ALLCHILDREN | RDW_UPDATENOW);
}

void AppWindow::showTab(int index) {
    unsigned long long start_tick = GetTickCount64();
    current_tab_ = index;
    if (TabCtrl_GetCurSel(tab_ctrl_) != index) {
        TabCtrl_SetCurSel(tab_ctrl_, index);
    }

    auto show = [](HWND hwnd, bool visible) {
        showWindowIfNeeded(hwnd, visible);
    };

    bool chat = (index == 0);
    bool terminals = (index == 1);
    bool summary = (index == 2);

    show(chat_display_, chat);
    show(chat_hint_label_, chat);
    show(chat_input_, chat);
    show(chat_send_, chat);

    if (chat && chat_display_dirty_) {
        reloadChatDisplay();
        chat_display_dirty_ = false;
    }

    show(agent_tab_ctrl_, terminals);
    show(terminal_meta_label_, terminals);
    show(terminal_mode_combo_, false);
    show(terminal_trace_check_, terminals);
    show(terminal_view_.hwnd(), false);
    show(terminal_rich_, terminals);
    show(terminal_hint_label_, terminals);
    show(terminal_input_, terminals);
    show(terminal_send_, terminals);

    show(summary_text_, summary);

    if (summary) {
        ensureSummaryVisibleContent();
        if (summary_text_) {
            RedrawWindow(summary_text_, nullptr, nullptr,
                RDW_INVALIDATE | RDW_UPDATENOW | RDW_ERASE | RDW_FRAME);
        }
    }

    if (terminals) {
        syncTerminalTabs();
        updateTerminalSelection();
    }
    InvalidateRect(tab_ctrl_, nullptr, TRUE);
    InvalidateRect(agent_tab_ctrl_, nullptr, TRUE);
    InvalidateRect(status_bar_, nullptr, TRUE);
    refreshContentZOrder();
    appendUiTraceTiming("tab_switch", GetTickCount64() - start_tick,
        "tab=" + std::to_string(index));
}

void AppWindow::refreshTerminalPresentationVisibility() {
    bool terminals = (current_tab_ == 1);
    showWindowIfNeeded(terminal_meta_label_, terminals);
    showWindowIfNeeded(terminal_mode_combo_, false);
    showWindowIfNeeded(terminal_trace_check_, terminals);
    showWindowIfNeeded(terminal_view_.hwnd(), false);
    showWindowIfNeeded(terminal_rich_, terminals);
    refreshContentZOrder();
}

void AppWindow::setTerminalPresentationMode(TerminalPresentationMode mode) {
    (void)mode;
    terminal_mode_ = TerminalPresentationMode::Readable;
    if (terminal_mode_combo_) {
        if (ComboBox_GetCurSel(terminal_mode_combo_) != 2) {
            ComboBox_SetCurSel(terminal_mode_combo_, 2);
        }
    }
    RECT rc{};
    GetClientRect(hwnd_, &rc);
    onSize(rc.right - rc.left, rc.bottom - rc.top);
    renderSelectedTerminalReadable();
    refreshTerminalPresentationVisibility();
}

void AppWindow::syncTerminalTabs() {
    std::vector<const TreeAgent*> flat;
    flattenTreeAgents(wf_.tree_agents, flat);

    std::vector<std::string> desired_order;
    desired_order.reserve(flat.size());
    for (const auto* agent : flat) {
        desired_order.push_back(agent->id);
    }

    bool rebuild_tabs = desired_order != terminal_tab_order_;
    if (rebuild_tabs) {
        SendMessageW(agent_tab_ctrl_, WM_SETREDRAW, FALSE, 0);
        terminal_tab_order_.clear();
        TabCtrl_DeleteAllItems(agent_tab_ctrl_);
        for (size_t i = 0; i < flat.size(); ++i) {
            const auto& agent = *flat[i];
            terminal_tab_order_.push_back(agent.id);
            TCITEMW item{};
            item.mask = TCIF_TEXT;
            item.pszText = const_cast<wchar_t*>(agent.label.c_str());
            TabCtrl_InsertItem(agent_tab_ctrl_, static_cast<int>(i), &item);
        }
        SendMessageW(agent_tab_ctrl_, WM_SETREDRAW, TRUE, 0);
        InvalidateRect(agent_tab_ctrl_, nullptr, TRUE);
    }

    if (selected_terminal_agent_id_.empty() && !terminal_tab_order_.empty()) {
        selected_terminal_agent_id_ = terminal_tab_order_.front();
    }
    updateTerminalSelection();
}

void AppWindow::selectAgent(const std::string& agent_id, bool switch_to_terminal) {
    if (agent_id.empty()) {
        return;
    }

    selected_agent_id_ = agent_id;
    selected_terminal_agent_id_ = agent_id;
    terminal_last_rendered_size_ = 0;
    terminal_last_rendered_agent_id_.clear();
    terminal_last_rendered_transcript_.clear();
    terminal_last_rendered_meta_text_.clear();
    terminal_last_rendered_truncated_ = false;

    if (HTREEITEM item = findTreeItemById(tree_view_, TreeView_GetRoot(tree_view_), agent_id)) {
        suppress_tree_selection_ = true;
        TreeView_SelectItem(tree_view_, item);
        suppress_tree_selection_ = false;
    }

    if (switch_to_terminal) {
        showTab(1);
    } else {
        syncTerminalTabs();
        updateTerminalSelection();
    }
}

void AppWindow::updateTerminalSelection() {
    if (!agent_tab_ctrl_) {
        return;
    }

    if (selected_terminal_agent_id_.empty() && !terminal_tab_order_.empty()) {
        selected_terminal_agent_id_ = terminal_tab_order_.front();
    }

    AgentProcess* proc = nullptr;
    if (!selected_terminal_agent_id_.empty()) {
        proc = latestProcessForAgent(selected_terminal_agent_id_);
        auto it = std::find(terminal_tab_order_.begin(), terminal_tab_order_.end(), selected_terminal_agent_id_);
        if (it != terminal_tab_order_.end()) {
            suppress_terminal_tab_selection_ = true;
            TabCtrl_SetCurSel(agent_tab_ctrl_, static_cast<int>(std::distance(terminal_tab_order_.begin(), it)));
            suppress_terminal_tab_selection_ = false;
        }
    }

    terminal_view_.setBuffer(proc ? &proc->terminal : nullptr);
    terminal_view_.invalidate();
    setWindowTextIfChanged(terminal_meta_label_, buildTerminalMetaText(selected_terminal_agent_id_));
    renderSelectedTerminalReadable();
    refreshTerminalPresentationVisibility();
    EnableWindow(terminal_mode_combo_, !selected_terminal_agent_id_.empty());
    EnableWindow(terminal_trace_check_, !selected_terminal_agent_id_.empty());
    EnableWindow(terminal_input_, !selected_terminal_agent_id_.empty());
    EnableWindow(terminal_send_, !selected_terminal_agent_id_.empty());
    refreshContentZOrder();

    if (proc && proc->isInteractive() && terminal_view_.hwnd()) {
        short cols = static_cast<short>(std::max(40, terminal_view_.visibleCols()));
        short rows = static_cast<short>(std::max(10, terminal_view_.visibleRows()));
        resizeRuntimeSession(selected_terminal_agent_id_, cols, rows);
    }
}

void AppWindow::refreshDefaultLauncherUi() {
    suppress_profile_ui_sync_ = true;
    ComboBox_SetCurSel(team_mode_combo_, comboIndexForTeamRunMode(wf_.run_mode));
    ComboBox_SetCurSel(launcher_combo_, comboIndexForPreset(default_profile_.preset));
    Button_SetCheck(danger_check_, default_profile_.dangerous_mode ? BST_CHECKED : BST_UNCHECKED);

    std::string command_line = default_profile_.command;
    if (!default_profile_.args.empty()) {
        if (!command_line.empty()) {
            command_line.push_back(' ');
        }
        command_line += default_profile_.args;
    }
    setWindowTextIfChanged(command_edit_, toWide(command_line));
    suppress_profile_ui_sync_ = false;
    refreshFenrusLauncherUi();
}

void AppWindow::refreshFenrusLauncherUi() {
    if (!fenrus_combo_) {
        return;
    }
    ComboBox_SetCurSel(
        fenrus_combo_,
        fenrus_launcher_override_ ? comboIndexForPreset(*fenrus_launcher_override_) + 1 : 0);
}

void AppWindow::refreshTree() {
    SendMessageW(tree_view_, WM_SETREDRAW, FALSE, 0);
    TreeView_DeleteAllItems(tree_view_);

    std::function<void(HTREEITEM, const TreeAgent&)> insert_node = [&](HTREEITEM parent, const TreeAgent& agent) {
        std::wstring text = agent.label + L" [" + toWide(agent.status) + L"]";
        TVINSERTSTRUCTW tvis{};
        tvis.hParent = parent;
        tvis.hInsertAfter = TVI_LAST;
        tvis.item.mask = TVIF_TEXT | TVIF_PARAM;
        tvis.item.pszText = const_cast<wchar_t*>(text.c_str());
        tvis.item.lParam = reinterpret_cast<LPARAM>(agent.id.c_str());
        HTREEITEM item = TreeView_InsertItem(tree_view_, &tvis);
        for (const auto& child : agent.children) {
            insert_node(item, child);
        }
        TreeView_Expand(tree_view_, item, TVE_EXPAND);
    };

    for (const auto& agent : wf_.tree_agents) {
        insert_node(TVI_ROOT, agent);
    }

    if (!selected_agent_id_.empty()) {
        if (HTREEITEM item = findTreeItemById(tree_view_, TreeView_GetRoot(tree_view_), selected_agent_id_)) {
            suppress_tree_selection_ = true;
            TreeView_SelectItem(tree_view_, item);
            suppress_tree_selection_ = false;
        }
    }
    SendMessageW(tree_view_, WM_SETREDRAW, TRUE, 0);
    InvalidateRect(tree_view_, nullptr, TRUE);
}
