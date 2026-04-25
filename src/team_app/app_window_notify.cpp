#include "app_window.h"

#include "resources.h"

#include <algorithm>
#include <commctrl.h>

using namespace team_app;

namespace {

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

void fillSolidRect(HDC hdc, const RECT& rc, COLORREF color) {
    HBRUSH brush = CreateSolidBrush(color);
    FillRect(hdc, &rc, brush);
    DeleteObject(brush);
}

void drawStatusBarPart(HDC hdc, const RECT& rc, const std::wstring& text, bool primary) {
    const COLORREF fill = primary ? RGB(18, 28, 32) : RGB(16, 20, 30);
    const COLORREF border = primary ? RGB(62, 146, 166) : RGB(68, 84, 104);
    const COLORREF text_color = primary ? kAccent : RGB(190, 214, 232);
    fillSolidRect(hdc, rc, fill);
    RECT top_line = rc;
    top_line.bottom = std::min(rc.bottom, rc.top + 2);
    fillSolidRect(hdc, top_line, primary ? RGB(255, 0, 255) : border);
    RECT left_divider = rc;
    left_divider.right = std::min(rc.right, rc.left + 1);
    fillSolidRect(hdc, left_divider, border);
    RECT text_rc = rc;
    text_rc.left += 10;
    text_rc.right -= 8;
    SetBkMode(hdc, TRANSPARENT);
    SetTextColor(hdc, text_color);
    DrawTextW(hdc, text.c_str(), -1, &text_rc, DT_LEFT | DT_VCENTER | DT_SINGLELINE | DT_END_ELLIPSIS);
}

}  // namespace

LRESULT AppWindow::onNotify(NMHDR* nmhdr) {
    if (!nmhdr) {
        return 0;
    }

    if ((nmhdr->idFrom == IDC_TAB_CTRL || nmhdr->idFrom == IDC_AGENT_TAB_CTRL) &&
        nmhdr->code == NM_CUSTOMDRAW) {
        auto* custom = reinterpret_cast<NMCUSTOMDRAW*>(nmhdr);
        if (custom->dwDrawStage == CDDS_PREPAINT) {
            fillSolidRect(custom->hdc, custom->rc,
                nmhdr->idFrom == IDC_TAB_CTRL ? RGB(6, 6, 10) : RGB(4, 4, 8));
            return CDRF_NOTIFYITEMDRAW;
        }
        return CDRF_DODEFAULT;
    }

    if (nmhdr->idFrom == IDC_TAB_CTRL && nmhdr->code == TCN_SELCHANGE) {
        showTab(TabCtrl_GetCurSel(tab_ctrl_));
    }

    if (nmhdr->idFrom == IDC_AGENT_TAB_CTRL && nmhdr->code == TCN_SELCHANGE && !suppress_terminal_tab_selection_) {
        int index = TabCtrl_GetCurSel(agent_tab_ctrl_);
        if (index >= 0 && index < static_cast<int>(terminal_tab_order_.size())) {
            markTerminalSelectionManual();
            selected_terminal_agent_id_ = terminal_tab_order_[static_cast<size_t>(index)];
            selected_agent_id_ = selected_terminal_agent_id_;
            updateTerminalSelection(true);
            if (HTREEITEM item = findTreeItemById(tree_view_, TreeView_GetRoot(tree_view_), selected_agent_id_)) {
                suppress_tree_selection_ = true;
                TreeView_SelectItem(tree_view_, item);
                suppress_tree_selection_ = false;
            }
        }
    }

    if (nmhdr->idFrom == IDC_TEAM_TREE && nmhdr->code == TVN_SELCHANGEDW && !suppress_tree_selection_) {
        auto* view = reinterpret_cast<NMTREEVIEWW*>(nmhdr);
        auto* current = reinterpret_cast<const char*>(view->itemNew.lParam);
        if (current) {
            applyAgentSelection(std::string(current), true, false);
        }
    }

    if (nmhdr->idFrom == IDC_TEAM_TREE && nmhdr->code == NM_RCLICK) {
        HTREEITEM item = TreeView_GetSelection(tree_view_);
        if (item) {
            TVITEMW tv{};
            tv.mask = TVIF_PARAM;
            tv.hItem = item;
            if (TreeView_GetItem(tree_view_, &tv)) {
                auto* current = reinterpret_cast<const char*>(tv.lParam);
                if (current) {
                    selected_agent_id_ = std::string(current);
                }
            }
        }
        POINT pt{};
        GetCursorPos(&pt);
        HMENU menu = CreatePopupMenu();
        AppendMenuW(menu, MF_STRING, IDM_AGENT_USE_DEFAULT, L"Inherit Shared Default");
        AppendMenuW(menu, MF_STRING, IDM_AGENT_OVERRIDE_CURRENT, L"Override With Toolbar");
        AppendMenuW(menu, MF_SEPARATOR, 0, nullptr);
        AppendMenuW(menu, MF_STRING, IDM_AGENT_FORCE_CLAUDE_CODE, L"Force Claude Code");
        AppendMenuW(menu, MF_STRING, IDM_AGENT_FORCE_CODEX, L"Force Codex");
        AppendMenuW(menu, MF_STRING, IDM_AGENT_FORCE_CLAUDE, L"Force Claude (legacy)");
        AppendMenuW(menu, MF_SEPARATOR, 0, nullptr);
        AppendMenuW(menu, MF_STRING, IDM_SELF_REBUILD, L"Self-Rebuild (exit, build, relaunch)");
        TrackPopupMenu(menu, TPM_RIGHTBUTTON, pt.x, pt.y, 0, hwnd_, nullptr);
        DestroyMenu(menu);
        return 0;
    }

    if (nmhdr->idFrom == IDC_TEAM_TREE && nmhdr->code == NM_CUSTOMDRAW) {
        auto* cd = reinterpret_cast<NMTVCUSTOMDRAW*>(nmhdr);
        switch (cd->nmcd.dwDrawStage) {
        case CDDS_PREPAINT:
            return CDRF_NOTIFYITEMDRAW;
        case CDDS_ITEMPREPAINT:
            cd->clrText = (cd->nmcd.uItemState & CDIS_SELECTED) ? RGB(255, 248, 170) : kTextColor;
            cd->clrTextBk = (cd->nmcd.uItemState & CDIS_SELECTED) ? RGB(42, 32, 0) : kPanelBg;
            return CDRF_NEWFONT;
        default:
            break;
        }
    }

    if (nmhdr->idFrom == IDC_STATUS_BAR && nmhdr->code == NM_CUSTOMDRAW) {
        auto* cd = reinterpret_cast<NMCUSTOMDRAW*>(nmhdr);
        switch (cd->dwDrawStage) {
        case CDDS_PREPAINT:
            return CDRF_NOTIFYITEMDRAW;
        case CDDS_ITEMPREPAINT: {
            int part = static_cast<int>(cd->dwItemSpec);
            RECT rc{};
            SendMessageW(status_bar_, SB_GETRECT, static_cast<WPARAM>(part), reinterpret_cast<LPARAM>(&rc));

            wchar_t text[256] = {};
            SendMessageW(status_bar_, SB_GETTEXTW, static_cast<WPARAM>(part), reinterpret_cast<LPARAM>(text));

            HFONT old_font = font_ui_ ? static_cast<HFONT>(SelectObject(cd->hdc, font_ui_)) : nullptr;
            drawStatusBarPart(cd->hdc, rc, text, part == 0);
            if (old_font) {
                SelectObject(cd->hdc, old_font);
            }
            return CDRF_SKIPDEFAULT;
        }
        default:
            break;
        }
    }

    return 0;
}
