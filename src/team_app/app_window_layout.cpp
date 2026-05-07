#include "app_window.h"

#include "resources.h"
#include "terminal_control.h"  // Phase D1: app_window.h fwd-decls TerminalControl.
#include "document_view.h"     // Phase D2: app_window.h fwd-decls DocumentView.

#include <algorithm>
#include <functional>
#include <windowsx.h>

namespace {

using team_app::flattenTreeAgents;
using team_app::trimCopy;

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
    const LONG_PTR style = GetWindowLongPtrW(hwnd, GWL_STYLE);
    bool currently_visible = (style & WS_VISIBLE) != 0;
    if (currently_visible == visible) {
        return false;
    }
    ShowWindow(hwnd, visible ? SW_SHOW : SW_HIDE);
    return true;
}

int terminalModeComboIndex(team_app::TerminalPresentationMode mode) {
    switch (mode) {
    case team_app::TerminalPresentationMode::Mixed:
        return 1;
    case team_app::TerminalPresentationMode::Readable:
        return 2;
    case team_app::TerminalPresentationMode::Raw:
    default:
        return 0;
    }
}

void moveDropDownListCombo(HWND hwnd, int x, int y, int width, int closed_height) {
    if (!hwnd) {
        return;
    }
    const int item_count = std::max(ComboBox_GetCount(hwnd), 1);
    const int field_height = std::max<int>(
        closed_height,
        static_cast<int>(SendMessageW(hwnd, CB_GETITEMHEIGHT, static_cast<WPARAM>(-1), 0)));
    const int item_height = std::max<int>(
        20,
        static_cast<int>(SendMessageW(hwnd, CB_GETITEMHEIGHT, 0, 0)));
    const int popup_border = std::max(2, GetSystemMetrics(SM_CYEDGE) * 2 + 2);
    const int total_height = field_height + item_height * item_count + popup_border;
    MoveWindow(hwnd, x, y, width, total_height, TRUE);
}

void invalidateParentRect(HWND hwnd, const RECT& child_rect) {
    if (!hwnd || IsRectEmpty(&child_rect)) {
        return;
    }
    if (HWND parent = GetParent(hwnd)) {
        RECT parent_rect = child_rect;
        MapWindowPoints(nullptr, parent, reinterpret_cast<POINT*>(&parent_rect), 2);
        RedrawWindow(parent, &parent_rect, nullptr,
            RDW_INVALIDATE | RDW_ERASE | RDW_FRAME);
    }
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

std::wstring utf8ToWideLayout(const std::string& text) {
    if (text.empty()) {
        return {};
    }
    int len = MultiByteToWideChar(CP_UTF8, 0, text.c_str(), -1, nullptr, 0);
    if (len <= 0) {
        return {};
    }
    std::wstring buffer(static_cast<size_t>(len), L'\0');
    MultiByteToWideChar(CP_UTF8, 0, text.c_str(), -1, buffer.data(), len);
    buffer.resize(static_cast<size_t>(std::max(len - 1, 0)));
    return buffer;
}

std::wstring shortStatusBadge(const std::string& status) {
    const std::string normalized = trimCopy(status);
    if (normalized == "planning") return L"[Plan]";
    if (normalized == "working" || normalized == "execution") return L"[Work]";
    if (normalized == "reviewing" || normalized == "awaiting_review") return L"[Review]";
    if (normalized == "supervising") return L"[Lead]";
    if (normalized == "waiting") return L"[Wait]";
    if (normalized == "complete") return L"[Done]";
    if (normalized == "error") return L"[Err]";
    if (normalized == "paused") return L"[Pause]";
    return normalized.empty() ? L"[Idle]" : L"[Run]";
}

}  // namespace

void AppWindow::refreshContentZOrder() {
    auto raise = [](HWND hwnd) {
        if (hwnd) {
            SetWindowPos(hwnd, HWND_TOP, 0, 0, 0, 0,
                SWP_NOMOVE | SWP_NOSIZE | SWP_NOACTIVATE | SWP_NOOWNERZORDER);
        }
    };

    raise(app_icon_badge_);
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
    raise(terminal_preset_combo_);
    raise(terminal_preset_send_);
    raise(terminal_trace_check_);
    raise(terminal_view_->hwnd());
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

void AppWindow::invalidateVisibleControl(HWND hwnd, bool erase) {
    if (!hwnd || !IsWindow(hwnd) || !IsWindowVisible(hwnd)) {
        return;
    }
    RedrawWindow(hwnd, nullptr, nullptr,
        RDW_INVALIDATE | RDW_FRAME | (erase ? RDW_ERASE : RDW_NOERASE));
}

void AppWindow::invalidateCurrentTabControls() {
    invalidateVisibleControl(tab_ctrl_);
    if (current_tab_ == 0) {
        invalidateVisibleControl(chat_display_);
        invalidateVisibleControl(chat_input_);
        invalidateVisibleControl(chat_send_);
        invalidateVisibleControl(chat_hint_label_);
        return;
    }
    if (current_tab_ == 1) {
        invalidateVisibleControl(agent_tab_ctrl_);
        invalidateVisibleControl(terminal_meta_label_);
        invalidateVisibleControl(terminal_mode_combo_);
        invalidateVisibleControl(terminal_preset_combo_);
        invalidateVisibleControl(terminal_preset_send_);
        invalidateVisibleControl(terminal_trace_check_);
        invalidateVisibleControl(terminal_rich_);
        invalidateVisibleControl(terminal_input_);
        invalidateVisibleControl(terminal_send_);
        invalidateVisibleControl(terminal_hint_label_);
        return;
    }
    if (current_tab_ == 2) {
        invalidateVisibleControl(summary_text_);
    }
}

void AppWindow::onSize(int w, int h) {
    if (w <= 0 || h <= 0) {
        return;
    }

    const int outer = 12;
    const int gutter = 12;
    const int toolbar_left = outer;
    const int toolbar_right = std::max(toolbar_left + 180, w - outer);
    const int content_top = kToolbarHeight + 8;
    const int status_y = std::max(content_top + 140, h - kStatusHeight - 8);
    const int content_h = std::max(120, status_y - content_top);
    const int left_x = outer;
    const int left_w = std::min(kTreeWidth, std::max(220, (w - outer * 2 - gutter) / 3));
    const int right_x = left_x + left_w + gutter;
    const int right_w = std::max(200, toolbar_right - right_x);

    // Suppress redraws while repositioning all controls, then do a single
    // batched redraw at the end to eliminate flicker.
    SendMessageW(hwnd_, WM_SETREDRAW, FALSE, 0);

    const int restore_w = 124;
    const int restore_x = toolbar_right - restore_w;
    const int title_x = toolbar_left + 40;
    const int title_w = std::max(240, restore_x - title_x - 14);
    MoveWindow(app_icon_badge_, toolbar_left, 14, 28, 28, FALSE);
    MoveWindow(session_title_label_, title_x, 14, title_w, 28, FALSE);
    MoveWindow(restore_button_, restore_x, 10, restore_w, 36, FALSE);

    const int label_y = 54;
    const int control_y = 74;
    const int control_h = 32;
    const int team_w = 128;
    const int launcher_w = 148;
    const int fenrus_w = 148;
    const int danger_w = 130;
    const int danger_x = toolbar_left + team_w + launcher_w + fenrus_w + 36;
    const int command_x = danger_x + danger_w + 20;
    const int command_w = std::max(180, toolbar_right - command_x);
    MoveWindow(team_mode_label_, toolbar_left, label_y, team_w, 18, FALSE);
    MoveWindow(launcher_label_, toolbar_left + team_w + 12, label_y, launcher_w, 18, FALSE);
    MoveWindow(fenrus_label_, toolbar_left + team_w + launcher_w + 24, label_y, fenrus_w, 18, FALSE);
    MoveWindow(command_label_, command_x, label_y, command_w, 18, FALSE);
    moveDropDownListCombo(team_mode_combo_, toolbar_left, control_y, team_w, control_h);
    moveDropDownListCombo(launcher_combo_, toolbar_left + team_w + 12, control_y, launcher_w, control_h);
    moveDropDownListCombo(fenrus_combo_, toolbar_left + team_w + launcher_w + 24, control_y, fenrus_w, control_h);
    MoveWindow(danger_check_, danger_x, control_y + 4, danger_w, 24, FALSE);
    MoveWindow(command_edit_, command_x, control_y, command_w, control_h, FALSE);

    RECT old_sidebar_rect{};
    bool had_sidebar_rect = sidebar_art_ && GetWindowRect(sidebar_art_, &old_sidebar_rect);
    int tree_h = content_h;
    if (sidebar_art_) {
        int art_h = std::min(kSidebarArtHeight, std::max(112, content_h / 3));
        tree_h = std::max(96, content_h - art_h);
        MoveWindow(sidebar_art_, left_x, content_top + tree_h, left_w, art_h, TRUE);
    }

    MoveWindow(tree_view_, left_x, content_top, left_w, tree_h, FALSE);
    MoveWindow(tab_ctrl_, right_x, content_top, right_w, content_h, FALSE);
    SendMessageW(tab_ctrl_, TCM_SETITEMSIZE, 0, MAKELPARAM(144, 32));

    RECT tab_rc{};
    GetClientRect(tab_ctrl_, &tab_rc);
    TabCtrl_AdjustRect(tab_ctrl_, FALSE, &tab_rc);
    int cx = right_x + tab_rc.left;
    int cy = content_top + tab_rc.top;
    int cw = tab_rc.right - tab_rc.left;
    int ch = tab_rc.bottom - tab_rc.top;
    int hint_h = 22;
    int input_h = 76;
    int send_w = 88;
    int terminal_header_h = 28;

    MoveWindow(chat_display_, cx, cy, cw, std::max(50, ch - input_h - hint_h - 10), FALSE);
    MoveWindow(chat_hint_label_, cx, cy + ch - input_h - hint_h - 6, std::max(80, cw - send_w - 6), hint_h, FALSE);
    MoveWindow(chat_input_, cx, cy + ch - input_h, std::max(50, cw - send_w - 4), input_h, FALSE);
    MoveWindow(chat_send_, cx + cw - send_w, cy + ch - input_h, send_w, input_h, FALSE);

    MoveWindow(agent_tab_ctrl_, cx, cy, cw, ch, FALSE);
    SendMessageW(agent_tab_ctrl_, TCM_SETITEMSIZE, 0, MAKELPARAM(132, 30));
    RECT agent_rc{};
    GetClientRect(agent_tab_ctrl_, &agent_rc);
    TabCtrl_AdjustRect(agent_tab_ctrl_, FALSE, &agent_rc);
    int tcx = cx + agent_rc.left;
    int tcy = cy + agent_rc.top;
    int tcw = agent_rc.right - agent_rc.left;
    int tch = agent_rc.bottom - agent_rc.top;
    constexpr int terminal_mode_w = 110;
    constexpr int terminal_preset_w = 188;
    constexpr int terminal_preset_send_w = 100;
    constexpr int terminal_trace_w = 116;
    const int terminal_meta_w = std::max(
        120,
        tcw - terminal_mode_w - terminal_preset_w - terminal_preset_send_w - terminal_trace_w - 28);
    MoveWindow(terminal_meta_label_, tcx, tcy + 2, terminal_meta_w, terminal_header_h, FALSE);
    moveDropDownListCombo(terminal_mode_combo_, tcx + terminal_meta_w + 8, tcy, terminal_mode_w, 28);
    moveDropDownListCombo(terminal_preset_combo_,
        tcx + terminal_meta_w + terminal_mode_w + 16, tcy, terminal_preset_w, 28);
    MoveWindow(terminal_preset_send_,
        tcx + terminal_meta_w + terminal_mode_w + terminal_preset_w + 24,
        tcy,
        terminal_preset_send_w,
        28,
        FALSE);
    MoveWindow(terminal_trace_check_, tcx + tcw - terminal_trace_w, tcy + 4, terminal_trace_w, 22, FALSE);

    int terminal_body_y = tcy + terminal_header_h + 6;
    int terminal_body_h = std::max(50, tch - input_h - hint_h - terminal_header_h - 16);
    MoveWindow(terminal_view_->hwnd(), tcx, terminal_body_y, tcw, terminal_body_h, FALSE);
    MoveWindow(terminal_rich_, tcx, terminal_body_y, tcw, terminal_body_h, FALSE);
    MoveWindow(terminal_hint_label_, tcx, tcy + tch - input_h - hint_h - 6, std::max(80, tcw - send_w - 6), hint_h, FALSE);
    MoveWindow(terminal_input_, tcx, tcy + tch - input_h, std::max(50, tcw - send_w - 4), input_h, FALSE);
    MoveWindow(terminal_send_, tcx + tcw - send_w, tcy + tch - input_h, send_w, input_h, FALSE);

    MoveWindow(summary_text_, cx, cy, cw, ch, FALSE);
    const int status_x = outer;
    const int status_w = std::max(220, w - outer * 2);
    const int divider_h = std::max(10, kStatusHeight - 14);
    const int primary_w = std::clamp(status_w / 3, 220, 360);
    const int agents_w = std::clamp(status_w / 4, 180, 260);
    const int divider1_x = status_x + primary_w + 12;
    const int divider2_x = divider1_x + 1 + agents_w + 12;
    MoveWindow(status_bar_, status_x, status_y, status_w, kStatusHeight, FALSE);
    MoveWindow(status_top_glow_, status_x, status_y, status_w, 2, FALSE);
    MoveWindow(status_divider_1_, divider1_x, status_y + 7, 1, divider_h, FALSE);
    MoveWindow(status_divider_2_, divider2_x, status_y + 7, 1, divider_h, FALSE);
    MoveWindow(status_primary_, status_x + 12, status_y + 6, primary_w - 8, kStatusHeight - 12, FALSE);
    MoveWindow(status_agents_, divider1_x + 12, status_y + 6, agents_w - 8, kStatusHeight - 12, FALSE);
    MoveWindow(status_meta_, divider2_x + 12, status_y + 6,
        std::max(140, status_x + status_w - (divider2_x + 20)), kStatusHeight - 12, FALSE);
    refreshContentZOrder();
    if (had_sidebar_rect) {
        invalidateParentRect(sidebar_art_, old_sidebar_rect);
    }
    if (current_tab_ == 1) {
        queueTerminalSelectionRefresh(true);
    }

    // Re-enable drawing and repaint only the controls that are actually
    // visible. A full parent + all-children redraw fixes stale regions but
    // also makes edit controls flicker.
    SendMessageW(hwnd_, WM_SETREDRAW, TRUE, 0);
    InvalidateRect(hwnd_, nullptr, FALSE);
    invalidateVisibleControl(app_icon_badge_);
    invalidateVisibleControl(session_title_label_);
    invalidateVisibleControl(restore_button_);
    invalidateVisibleControl(team_mode_label_);
    invalidateVisibleControl(team_mode_combo_);
    invalidateVisibleControl(launcher_label_);
    invalidateVisibleControl(launcher_combo_);
    invalidateVisibleControl(fenrus_label_);
    invalidateVisibleControl(fenrus_combo_);
    invalidateVisibleControl(danger_check_);
    invalidateVisibleControl(command_label_);
    invalidateVisibleControl(command_edit_);
    invalidateVisibleControl(tree_view_);
    invalidateVisibleControl(sidebar_art_);
    invalidateVisibleControl(status_bar_);
    invalidateVisibleControl(status_primary_);
    invalidateVisibleControl(status_agents_);
    invalidateVisibleControl(status_meta_);
    invalidateCurrentTabControls();
    invalidateVisibleControl(agent_tab_ctrl_, true);
    invalidateVisibleControl(sidebar_art_, true);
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

    SendMessageW(hwnd_, WM_SETREDRAW, FALSE, 0);
    SendMessageW(tab_ctrl_, WM_SETREDRAW, FALSE, 0);
    if (agent_tab_ctrl_) {
        SendMessageW(agent_tab_ctrl_, WM_SETREDRAW, FALSE, 0);
    }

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
    show(terminal_mode_combo_, terminals);
    show(terminal_preset_combo_, terminals);
    show(terminal_preset_send_, terminals);
    show(terminal_trace_check_, terminals &&
        terminal_mode_ != TerminalPresentationMode::Raw);
    show(terminal_view_->hwnd(), terminals &&
        terminal_mode_ != TerminalPresentationMode::Readable);
    show(terminal_rich_, terminals &&
        terminal_mode_ != TerminalPresentationMode::Raw);
    show(terminal_hint_label_, terminals);
    show(terminal_input_, terminals);
    show(terminal_send_, terminals);

    show(summary_text_, summary);

    if (summary) {
        if (console_wrapper_mode_ && console_runtime_connected_ &&
            wf_->phase != Phase::Complete && wf_->phase != Phase::Idle) {
            if (summaryNeedsRefresh()) {
                setSummaryPlaceholderText(
                    L"Summary is live-updating in the console runtime and will render here when the active run settles.");
            }
        } else {
            ensureSummaryVisibleContent();
        }
    }

    if (terminals) {
        syncTerminalTabs();
        updateTerminalSelection(true);
        RedrawWindow(agent_tab_ctrl_, nullptr, nullptr,
            RDW_INVALIDATE | RDW_ERASE | RDW_FRAME | RDW_UPDATENOW);
    }

    SendMessageW(tab_ctrl_, WM_SETREDRAW, TRUE, 0);
    if (agent_tab_ctrl_) {
        SendMessageW(agent_tab_ctrl_, WM_SETREDRAW, TRUE, 0);
    }
    SendMessageW(hwnd_, WM_SETREDRAW, TRUE, 0);

    InvalidateRect(hwnd_, nullptr, FALSE);
    invalidateVisibleControl(status_bar_);
    invalidateCurrentTabControls();
    refreshContentZOrder();
    appendUiTraceTiming("tab_switch", GetTickCount64() - start_tick,
        "tab=" + std::to_string(index));
}

void AppWindow::refreshTerminalPresentationVisibility() {
    bool terminals = (current_tab_ == 1);
    bool raw_terminal_available = false;
    bool transcript_fallback_available = false;
    if (terminals && !selected_terminal_agent_id_.empty()) {
        if (AgentProcess* proc = latestProcessForAgent(selected_terminal_agent_id_)) {
            raw_terminal_available = !proc->isDone();
        }
        transcript_fallback_available = !trimCopy(buildAgentTranscript(selected_terminal_agent_id_)).empty();
    }
    const bool raw_mode_uses_transcript_fallback =
        terminal_mode_ == TerminalPresentationMode::Raw &&
        !raw_terminal_available &&
        transcript_fallback_available;

    showWindowIfNeeded(terminal_meta_label_, terminals);
    showWindowIfNeeded(terminal_mode_combo_, terminals);
    showWindowIfNeeded(terminal_preset_combo_, terminals);
    showWindowIfNeeded(terminal_preset_send_, terminals);
    showWindowIfNeeded(terminal_trace_check_, terminals &&
        (terminal_mode_ != TerminalPresentationMode::Raw || raw_mode_uses_transcript_fallback));
    showWindowIfNeeded(terminal_view_->hwnd(), terminals &&
        terminal_mode_ != TerminalPresentationMode::Readable &&
        !raw_mode_uses_transcript_fallback);
    showWindowIfNeeded(terminal_rich_, terminals &&
        (terminal_mode_ != TerminalPresentationMode::Raw || raw_mode_uses_transcript_fallback));
}

void AppWindow::setTerminalPresentationMode(TerminalPresentationMode mode) {
    terminal_mode_ = mode;
    if (terminal_mode_combo_) {
        const int desired_index = terminalModeComboIndex(terminal_mode_);
        if (ComboBox_GetCurSel(terminal_mode_combo_) != desired_index) {
            ComboBox_SetCurSel(terminal_mode_combo_, desired_index);
        }
    }
    RECT rc{};
    GetClientRect(hwnd_, &rc);
    onSize(rc.right - rc.left, rc.bottom - rc.top);
    if (terminal_mode_ != TerminalPresentationMode::Raw) {
        renderSelectedTerminalReadable();
    }
    refreshTerminalPresentationVisibility();
}

void AppWindow::syncTerminalTabs() {
    std::vector<const TreeAgent*> flat;
    flattenTreeAgents(wf_->tree_agents, flat);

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
            std::wstring caption = agent.label + L" " + shortStatusBadge(derivedVisibleStatus(agent.id));
            TCITEMW item{};
            item.mask = TCIF_TEXT;
            item.pszText = caption.data();
            TabCtrl_InsertItem(agent_tab_ctrl_, static_cast<int>(i), &item);
        }
        SendMessageW(agent_tab_ctrl_, WM_SETREDRAW, TRUE, 0);
        InvalidateRect(agent_tab_ctrl_, nullptr, FALSE);
    }

    for (size_t i = 0; i < flat.size() && i < terminal_tab_order_.size(); ++i) {
        const auto& agent = *flat[i];
        std::wstring caption = agent.label + L" " + shortStatusBadge(derivedVisibleStatus(agent.id));
        TCITEMW item{};
        item.mask = TCIF_TEXT;
        item.pszText = caption.data();
        TabCtrl_SetItem(agent_tab_ctrl_, static_cast<int>(i), &item);
    }

    if (selected_terminal_agent_id_.empty() && !terminal_tab_order_.empty()) {
        selected_terminal_agent_id_ = terminal_tab_order_.front();
    }
}

void AppWindow::selectAgent(const std::string& agent_id, bool switch_to_terminal) {
    applyAgentSelection(agent_id, switch_to_terminal, true);
}

void AppWindow::applyAgentSelection(const std::string& agent_id,
                                    bool switch_to_terminal,
                                    bool sync_tree_selection) {
    if (agent_id.empty()) {
        return;
    }

    markTerminalSelectionManual();
    selected_agent_id_ = agent_id;
    selected_terminal_agent_id_ = agent_id;
    automation_terminal_selection_lock_ = agent_id;
    automation_terminal_selection_lock_until_tick_ =
        static_cast<unsigned long long>(GetTickCount64()) + 10000ULL;
    terminal_last_rendered_size_ = 0;
    terminal_last_rendered_agent_id_.clear();
    terminal_last_rendered_transcript_.clear();
    terminal_last_rendered_meta_text_.clear();
    terminal_last_rendered_truncated_ = false;

    if (sync_tree_selection) {
        if (HTREEITEM item = findTreeItemById(tree_view_, TreeView_GetRoot(tree_view_), agent_id)) {
            if (TreeView_GetSelection(tree_view_) != item) {
                suppress_tree_selection_ = true;
                TreeView_SelectItem(tree_view_, item);
                suppress_tree_selection_ = false;
            }
        }
    }

    if (switch_to_terminal) {
        showTab(1);
    } else {
        syncTerminalTabs();
        updateTerminalSelection(true);
    }

    requestConsoleSelectionSync(agent_id, true);
}

void AppWindow::applyAutomationAgentSelection(const std::string& agent_id,
                                              bool switch_to_terminal) {
    if (agent_id.empty()) {
        return;
    }

    automation_terminal_render_cooldown_until_tick_ =
        static_cast<unsigned long long>(GetTickCount64()) + 1500ULL;

    markTerminalSelectionManual();
    selected_agent_id_ = agent_id;
    selected_terminal_agent_id_ = agent_id;
    automation_terminal_selection_lock_ = agent_id;
    automation_terminal_selection_lock_until_tick_ =
        static_cast<unsigned long long>(GetTickCount64()) + 10000ULL;
    terminal_last_rendered_size_ = 0;
    terminal_last_rendered_agent_id_.clear();
    terminal_last_rendered_transcript_.clear();
    terminal_last_rendered_meta_text_.clear();
    terminal_last_rendered_truncated_ = false;

    if (switch_to_terminal) {
        if (current_tab_ != 1) {
            deferred_automation_tab_index_ = 1;
            if (!deferred_automation_tab_select_posted_) {
                deferred_automation_tab_select_posted_ = true;
                PostMessageW(hwnd_, kDeferredAutomationTabSelectMessage, 0, 0);
            }
        } else {
            syncTerminalTabs();
            updateTerminalSelection(true);
        }
    } else {
        terminal_tabs_dirty_ = true;
        queueTerminalSelectionRefresh(false);
    }

    requestConsoleSelectionSync(agent_id, switch_to_terminal);
    queueTreeRefresh();
}

void AppWindow::updateTerminalSelection(bool defer_expensive_refresh) {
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

    terminal_view_->setBuffer(proc ? &proc->terminal : nullptr);
    terminal_view_->invalidate();
    setWindowTextIfChanged(terminal_meta_label_, buildTerminalMetaText(selected_terminal_agent_id_));
    if (defer_expensive_refresh && current_tab_ == 1) {
        if (trimCopy(selected_terminal_agent_id_).empty()) {
            renderSelectedTerminalReadable();
            refreshTerminalPresentationVisibility();
            EnableWindow(terminal_mode_combo_, FALSE);
            EnableWindow(terminal_trace_check_, FALSE);
            return;
        }
        const bool selected_agent_changed =
            terminal_last_rendered_agent_id_ != selected_terminal_agent_id_;
        const bool selected_cache_missing =
            terminal_readable_cache_.find(selected_terminal_agent_id_) == terminal_readable_cache_.end();
        const bool readable_mode_changed =
            terminal_last_rendered_show_low_signal_ != terminal_show_low_signal_;
        if (selected_agent_changed || selected_cache_missing || readable_mode_changed) {
            std::wstring label = utf8ToWideLayout(selected_terminal_agent_id_);
            if (const TreeAgent* agent = findTreeAgent(wf_->tree_agents, selected_terminal_agent_id_)) {
                label = agent->label;
            }
            terminal_placeholder_document_->clear();
            terminal_placeholder_document_->appendLine(L"READABLE TERMINAL VIEW", kAccent, true);
            terminal_placeholder_document_->appendLine(
                L"Loading " + label + L" terminal timeline...",
                kDimText,
                false);
            readable_terminal_view_->setModel(terminal_placeholder_document_.get());
        }
        queueTerminalSelectionRefresh(true);
    } else if (current_tab_ == 1) {
        renderSelectedTerminalReadable();
    }
    refreshTerminalPresentationVisibility();
    EnableWindow(terminal_mode_combo_, !selected_terminal_agent_id_.empty());
    EnableWindow(terminal_trace_check_, !selected_terminal_agent_id_.empty());
    const ManagedTerminalSnapshot control_snapshot = selectedTerminalControlSnapshot();
    refreshTerminalPresetOptions();
    EnableWindow(terminal_preset_combo_, control_snapshot.terminal_writable);
    EnableWindow(terminal_preset_send_, control_snapshot.terminal_writable);
    if (terminal_preset_send_) {
        SetWindowTextW(terminal_preset_send_,
                       managedTerminalPresetButtonLabel(control_snapshot).c_str());
    }
    if (terminal_input_) {
        const bool has_terminal_target = control_snapshot.terminal_writable;
        const std::wstring cue = managedTerminalComposerCue(control_snapshot);
        if ((IsWindowEnabled(terminal_input_) != FALSE) == false) {
            EnableWindow(terminal_input_, TRUE);
        }
        if (terminal_input_target_enabled_ != has_terminal_target) {
            SendMessageW(terminal_input_, EM_SETREADONLY, has_terminal_target ? FALSE : TRUE, 0);
            terminal_input_target_enabled_ = has_terminal_target;
        }
        SendMessageW(terminal_input_,
                     EM_SETCUEBANNER,
                     TRUE,
                     reinterpret_cast<LPARAM>(cue.c_str()));
    }
    EnableWindow(terminal_send_, control_snapshot.terminal_writable);
    if (terminal_send_) {
        SetWindowTextW(terminal_send_,
                       managedTerminalSendButtonLabel(control_snapshot).c_str());
    }

    requestConsoleSelectionSync(selected_terminal_agent_id_, true);

    if (proc && proc->isInteractive() && terminal_view_->hwnd()) {
        if (defer_expensive_refresh || current_tab_ != 1) {
            queueTerminalSelectionRefresh(true);
        } else {
            short cols = static_cast<short>(std::max(40, terminal_view_->visibleCols()));
            short rows = static_cast<short>(std::max(10, terminal_view_->visibleRows()));
            const auto requested = std::make_pair(cols, rows);
            auto it = terminal_last_requested_size_by_agent_.find(selected_terminal_agent_id_);
            if (it == terminal_last_requested_size_by_agent_.end() || it->second != requested) {
                terminal_last_requested_size_by_agent_[selected_terminal_agent_id_] = requested;
                resizeRuntimeSession(selected_terminal_agent_id_, cols, rows);
            }
        }
    }
}

void AppWindow::refreshDefaultLauncherUi() {
    suppress_profile_ui_sync_ = true;
    ComboBox_SetCurSel(team_mode_combo_, comboIndexForTeamRunMode(wf_->run_mode));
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
    suppress_tree_selection_ = true;
    TreeView_DeleteAllItems(tree_view_);
    tree_item_agent_ids_.clear();

    std::function<void(HTREEITEM, const TreeAgent&)> insert_node = [&](HTREEITEM parent, const TreeAgent& agent) {
        std::wstring text = agent.label + L" [" + toWide(agent.status) + L"]";
        tree_item_agent_ids_.push_back(agent.id);
        TVINSERTSTRUCTW tvis{};
        tvis.hParent = parent;
        tvis.hInsertAfter = TVI_LAST;
        tvis.item.mask = TVIF_TEXT | TVIF_PARAM;
        tvis.item.pszText = const_cast<wchar_t*>(text.c_str());
        tvis.item.lParam = reinterpret_cast<LPARAM>(tree_item_agent_ids_.back().c_str());
        HTREEITEM item = TreeView_InsertItem(tree_view_, &tvis);
        for (const auto& child : agent.children) {
            insert_node(item, child);
        }
        TreeView_Expand(tree_view_, item, TVE_EXPAND);
    };

    for (const auto& agent : wf_->tree_agents) {
        insert_node(TVI_ROOT, agent);
    }

    if (!selected_agent_id_.empty()) {
        if (HTREEITEM item = findTreeItemById(tree_view_, TreeView_GetRoot(tree_view_), selected_agent_id_)) {
            TreeView_SelectItem(tree_view_, item);
        }
    }
    suppress_tree_selection_ = false;
    SendMessageW(tree_view_, WM_SETREDRAW, TRUE, 0);
    InvalidateRect(tree_view_, nullptr, FALSE);
}
