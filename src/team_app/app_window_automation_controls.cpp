#include "app_window.h"

#include "document_view.h"
#include "resources.h"
#include "terminal_control.h"

#include <windows.h>
#include <windowsx.h>
#include <commctrl.h>

#include <algorithm>
#include <cstddef>
#include <filesystem>
#include <fstream>
#include <sstream>
#include <string>
#include <vector>

#include <nlohmann/json.hpp>

using namespace team_app;

namespace {

bool saveBitmapToFileLocal(const std::filesystem::path& path, HBITMAP bitmap) {
    if (!bitmap) {
        return false;
    }

    BITMAP bm{};
    if (GetObjectW(bitmap, sizeof(bm), &bm) != sizeof(bm) || bm.bmWidth <= 0 || bm.bmHeight <= 0) {
        return false;
    }

    BITMAPINFO bi{};
    bi.bmiHeader.biSize = sizeof(BITMAPINFOHEADER);
    bi.bmiHeader.biWidth = bm.bmWidth;
    bi.bmiHeader.biHeight = -bm.bmHeight;
    bi.bmiHeader.biPlanes = 1;
    bi.bmiHeader.biBitCount = 32;
    bi.bmiHeader.biCompression = BI_RGB;

    const DWORD image_bytes = static_cast<DWORD>(bm.bmWidth * bm.bmHeight * 4);
    std::vector<std::byte> pixels(image_bytes);

    HDC screen = GetDC(nullptr);
    bool ok = false;
    if (screen) {
        ok = GetDIBits(screen,
                       bitmap,
                       0,
                       static_cast<UINT>(bm.bmHeight),
                       pixels.data(),
                       &bi,
                       DIB_RGB_COLORS) != 0;
        ReleaseDC(nullptr, screen);
    }
    if (!ok) {
        return false;
    }

    BITMAPFILEHEADER file_header{};
    file_header.bfType = 0x4D42;
    file_header.bfOffBits = sizeof(BITMAPFILEHEADER) + sizeof(BITMAPINFOHEADER);
    file_header.bfSize = file_header.bfOffBits + image_bytes;

    std::error_code ec;
    std::filesystem::create_directories(path.parent_path(), ec);
    std::ofstream out(path, std::ios::binary | std::ios::trunc);
    if (!out) {
        return false;
    }
    out.write(reinterpret_cast<const char*>(&file_header), sizeof(file_header));
    out.write(reinterpret_cast<const char*>(&bi.bmiHeader), sizeof(bi.bmiHeader));
    out.write(reinterpret_cast<const char*>(pixels.data()), static_cast<std::streamsize>(pixels.size()));
    return out.good();
}

std::wstring controlTextLocal(HWND hwnd) {
    int len = GetWindowTextLengthW(hwnd);
    if (len <= 0) {
        return {};
    }
    std::wstring text(static_cast<size_t>(len + 1), L'\0');
    int written = GetWindowTextW(hwnd, text.data(), len + 1);
    text.resize(static_cast<size_t>(std::max(written, 0)));
    return text;
}

} // namespace

HWND AppWindow::automationControl(const std::string& name) const {
    std::string key = toLowerCopy(trimCopy(name));
    if (key == "prompt") return chat_input_;
    if (key == "go") return chat_send_;
    if (key == "restore" || key == "restore_button") return restore_button_;
    if (key == "team_mode" || key == "mode" || key == "mode_combo") return team_mode_combo_;
    if (key == "launcher" || key == "launcher_combo") return launcher_combo_;
    if (key == "fenrus_launcher" || key == "fenrus_combo" || key == "fenrus_launcher_combo") return fenrus_combo_;
    if (key == "danger" || key == "danger_check") return danger_check_;
    if (key == "command" || key == "command_edit") return command_edit_;
    if (key == "tree" || key == "tree_view") return tree_view_;
    if (key == "tab" || key == "tab_ctrl" || key == "main_tab") return tab_ctrl_;
    if (key == "agent_tab" || key == "agent_tab_ctrl" || key == "terminal_tab") return agent_tab_ctrl_;
    if (key == "chat_display") return chat_display_;
    if (key == "chat_input") return chat_input_;
    if (key == "chat_send") return chat_send_;
    if (key == "terminal_mode" || key == "terminal_mode_combo") return terminal_mode_combo_;
    if (key == "terminal_trace" || key == "terminal_trace_check") return terminal_trace_check_;
    if (key == "terminal_meta") return terminal_meta_label_;
    if (key == "terminal_rich" || key == "terminal_readable") return terminal_rich_;
    if (key == "terminal_input") return terminal_input_;
    if (key == "terminal_send") return terminal_send_;
    if (key == "summary" || key == "summary_text") return summary_text_;
    if (key == "status" || key == "status_bar") return status_bar_;
    if (key == "terminal_view") return terminal_view_->hwnd();
    return nullptr;
}

bool AppWindow::automationSetText(const std::string& control, const std::wstring& text, std::string& error) {
    HWND hwnd = automationControl(control);
    if (!hwnd) {
        error = "unknown control";
        return false;
    }
    SetWindowTextW(hwnd, text.c_str());
    SendMessageW(hwnd, EM_SETSEL, static_cast<WPARAM>(text.size()), static_cast<LPARAM>(text.size()));
    SendMessageW(hwnd, EM_SCROLLCARET, 0, 0);
    WORD id = static_cast<WORD>(GetDlgCtrlID(hwnd));
    if (id == IDC_COMMAND_EDIT) {
        SendMessageW(hwnd_, WM_COMMAND, MAKEWPARAM(id, EN_CHANGE), reinterpret_cast<LPARAM>(hwnd));
    }
    return true;
}

bool AppWindow::automationClick(const std::string& control, std::string& error) {
    HWND hwnd = automationControl(control);
    if (!hwnd) {
        error = "unknown control";
        return false;
    }
    WORD id = static_cast<WORD>(GetDlgCtrlID(hwnd));
    wchar_t class_name[32] = {};
    GetClassNameW(hwnd, class_name, 32);
    if (_wcsicmp(class_name, WC_COMBOBOXW) == 0 || _wcsicmp(class_name, L"ComboBox") == 0) {
        SetFocus(hwnd);
        SendMessageW(hwnd, CB_SHOWDROPDOWN,
            ComboBox_GetDroppedState(hwnd) ? FALSE : TRUE, 0);
        return true;
    }
    if (_wcsicmp(class_name, L"Button") == 0) {
        onCommand(id, BN_CLICKED);
        return true;
    }
    onCommand(id, BN_CLICKED);
    return true;
}

bool AppWindow::automationSendKey(const std::string& control, const std::string& key,
                                  bool shift, bool ctrl, bool alt, std::string& error) {
    HWND hwnd = automationControl(control);
    if (!hwnd) {
        error = "unknown control";
        return false;
    }

    std::string raw = trimCopy(key);
    std::string normalized = toLowerCopy(raw);
    if (normalized.empty()) {
        error = "missing key";
        return false;
    }

    if ((normalized == "enter" || normalized == "return") && !ctrl && !alt) {
        if (shift) {
            if (hwnd == chat_input_ || hwnd == terminal_input_) {
                SendMessageW(hwnd, EM_REPLACESEL, TRUE, reinterpret_cast<LPARAM>(L"\r\n"));
                SendMessageW(hwnd, EM_SCROLLCARET, 0, 0);
                return true;
            }
            error = "shift+enter is only supported for multiline edit controls";
            return false;
        }

        if (hwnd == chat_input_) {
            onCommand(IDC_CHAT_SEND, BN_CLICKED);
            return true;
        }
        if (hwnd == terminal_input_) {
            onCommand(IDC_TERMINAL_SEND, BN_CLICKED);
            return true;
        }
        SendMessageW(hwnd, WM_KEYDOWN, VK_RETURN, 0);
        return true;
    }

    if ((hwnd == chat_input_ || hwnd == terminal_input_) && !shift && !ctrl && !alt) {
        if (hwnd == chat_input_ && (normalized == "up" || normalized == "down")) {
            SendMessageW(hwnd, WM_KEYDOWN, normalized == "up" ? VK_UP : VK_DOWN, 0);
            return true;
        }
        if (raw.size() == 1) {
            std::wstring text = toWide(raw);
            SendMessageW(hwnd, EM_REPLACESEL, TRUE, reinterpret_cast<LPARAM>(text.c_str()));
            SendMessageW(hwnd, EM_SCROLLCARET, 0, 0);
            return true;
        }
        if (normalized == "backspace") {
            SendMessageW(hwnd, WM_KEYDOWN, VK_BACK, 0);
            return true;
        }
    }

    if (hwnd == chat_display_ || hwnd == terminal_rich_ || hwnd == summary_text_) {
        if (ctrl && !shift && !alt && normalized == "c") {
            SendMessageW(hwnd, WM_COPY, 0, 0);
            return true;
        }

        WPARAM vk = 0;
        if (normalized == "up") vk = VK_UP;
        else if (normalized == "down") vk = VK_DOWN;
        else if (normalized == "pageup" || normalized == "prior") vk = VK_PRIOR;
        else if (normalized == "pagedown" || normalized == "next") vk = VK_NEXT;
        else if (normalized == "home") vk = VK_HOME;
        else if (normalized == "end") vk = VK_END;
        if (vk != 0) {
            SendMessageW(hwnd, WM_KEYDOWN, vk, 0);
            return true;
        }
    }

    if (hwnd == terminal_view_->hwnd()) {
        WPARAM vk = 0;
        if (normalized == "backspace") vk = VK_BACK;
        else if (normalized == "escape") vk = VK_ESCAPE;
        else if (normalized == "up") vk = VK_UP;
        else if (normalized == "down") vk = VK_DOWN;
        else if (normalized == "left") vk = VK_LEFT;
        else if (normalized == "right") vk = VK_RIGHT;

        if (vk != 0) {
            SendMessageW(hwnd, WM_KEYDOWN, vk, 0);
            return true;
        }
        if (!shift && !ctrl && !alt && normalized.size() == 1) {
            SendMessageW(hwnd, WM_CHAR, static_cast<WPARAM>(static_cast<unsigned char>(normalized[0])), 0);
            return true;
        }
    }

    error = "unsupported key";
    return false;
}

bool AppWindow::automationSelectCombo(const std::string& control, int index, std::string& error) {
    HWND hwnd = automationControl(control);
    if (!hwnd) {
        error = "unknown control";
        return false;
    }
    int count = ComboBox_GetCount(hwnd);
    if (index < 0 || index >= count) {
        error = "combo index out of range";
        return false;
    }
    ComboBox_SetCurSel(hwnd, index);
    SendMessageW(hwnd_, WM_COMMAND, MAKEWPARAM(GetDlgCtrlID(hwnd), CBN_SELCHANGE), reinterpret_cast<LPARAM>(hwnd));
    return true;
}

bool AppWindow::automationSetCheck(const std::string& control, bool checked, std::string& error) {
    HWND hwnd = automationControl(control);
    if (!hwnd) {
        error = "unknown control";
        return false;
    }
    Button_SetCheck(hwnd, checked ? BST_CHECKED : BST_UNCHECKED);
    SendMessageW(hwnd_, WM_COMMAND, MAKEWPARAM(GetDlgCtrlID(hwnd), BN_CLICKED), reinterpret_cast<LPARAM>(hwnd));
    return true;
}

bool AppWindow::automationSelectTab(const std::string& control, int index, std::string& error) {
    HWND hwnd = automationControl(control);
    if (!hwnd) {
        error = "unknown control";
        return false;
    }
    int count = TabCtrl_GetItemCount(hwnd);
    if (index < 0 || index >= count) {
        error = "tab index out of range";
        return false;
    }
    TabCtrl_SetCurSel(hwnd, index);
    automation_terminal_render_cooldown_until_tick_ =
        static_cast<unsigned long long>(GetTickCount64()) + 1500ULL;
    NMHDR hdr{};
    hdr.hwndFrom = hwnd;
    hdr.idFrom = static_cast<UINT_PTR>(GetDlgCtrlID(hwnd));
    hdr.code = TCN_SELCHANGE;
    onNotify(&hdr);
    return true;
}

std::string AppWindow::automationControlText(const std::string& control, std::string& error) {
    HWND hwnd = automationControl(control);
    if (!hwnd) {
        error = "unknown control";
        return {};
    }
    if (hwnd == chat_display_) {
        return toUtf8(chat_document_->plainText());
    }
    if (hwnd == terminal_rich_) {
        return readableTerminalTextForSelectedAgent();
    }
    if (hwnd == summary_text_) {
        if (console_wrapper_mode_) {
            nlohmann::json response;
            std::string inspect_error;
            if (sendCommandToConsoleRuntime(
                    nlohmann::json{
                        {"cmd", "inspect"},
                        {"include_chat", false},
                        {"include_summary", true},
                        {"include_session_preview", false},
                        {"include_terminals", false},
                        {"include_managed_terminals", false},
                        {"snapshot_rev", console_snapshot_rev_},
                        {"summary_rev", console_summary_rev_},
                    },
                    10000,
                    response,
                    inspect_error)) {
                applyConsoleInspectPayload(response);
                flushPendingConsoleUiState(true);
            }
            const std::string summary = trimCopy(console_summary_text_);
            if (!summary.empty()) {
                if (current_tab_ == 2) {
                    ensureSummaryVisibleContent();
                }
                return console_summary_text_;
            }
        }
        return toUtf8(summary_document_->plainText());
    }
    if (hwnd == terminal_view_->hwnd()) {
        if (console_wrapper_mode_) {
            const std::string agent_id = trimCopy(selected_terminal_agent_id_);
            if (const auto it = remote_terminal_snapshots_.find(agent_id);
                it != remote_terminal_snapshots_.end() &&
                !trimCopy(it->second).empty()) {
                return it->second;
            }
            std::ostringstream out;
            out << "Agent " << agent_id << " is ";
            if (const auto status = remote_status_by_agent_.find(agent_id);
                status != remote_status_by_agent_.end() &&
                !trimCopy(status->second).empty()) {
                out << status->second;
            } else {
                out << "working";
            }
            out << ".\n";
            if (const auto reason = remote_status_reason_by_agent_.find(agent_id);
                reason != remote_status_reason_by_agent_.end() &&
                !trimCopy(reason->second).empty()) {
                out << "Reason: " << reason->second << "\n";
            }
            out << "Waiting for first terminal output from the live worker.";
            return out.str();
        }
        return buildAgentTranscript(selected_terminal_agent_id_);
    }
    return toUtf8(controlTextLocal(hwnd));
}

nlohmann::json AppWindow::automationViewMetrics(const std::string& control, std::string& error) {
    HWND hwnd = automationControl(control);
    if (!hwnd) {
        error = "unknown control";
        return nlohmann::json::object();
    }

    nlohmann::json metrics = {
        {"visible", IsWindowVisible(hwnd) != FALSE},
        {"enabled", IsWindowEnabled(hwnd) != FALSE},
    };
    RECT screen_rect{};
    if (GetWindowRect(hwnd, &screen_rect)) {
        RECT window_rect{};
        if (hwnd_ && GetWindowRect(hwnd_, &window_rect)) {
            const int left = screen_rect.left - window_rect.left;
            const int top = screen_rect.top - window_rect.top;
            const int right = screen_rect.right - window_rect.left;
            const int bottom = screen_rect.bottom - window_rect.top;
            metrics["rect"] = {
                {"left", left},
                {"top", top},
                {"right", right},
                {"bottom", bottom},
                {"width", right - left},
                {"height", bottom - top},
            };
        }
    }

    wchar_t class_name[32] = {};
    GetClassNameW(hwnd, class_name, 32);
    if (_wcsicmp(class_name, WC_COMBOBOXW) == 0 || _wcsicmp(class_name, L"ComboBox") == 0) {
        metrics["dropped"] = ComboBox_GetDroppedState(hwnd) != FALSE;
        COMBOBOXINFO info{};
        info.cbSize = sizeof(info);
        if (GetComboBoxInfo(hwnd, &info) && hwnd_ && info.hwndList) {
            RECT window_rect{};
            RECT list_rect{};
            if (GetWindowRect(hwnd_, &window_rect) && GetWindowRect(info.hwndList, &list_rect)) {
                metrics["list_rect"] = {
                    {"left", list_rect.left - window_rect.left},
                    {"top", list_rect.top - window_rect.top},
                    {"right", list_rect.right - window_rect.left},
                    {"bottom", list_rect.bottom - window_rect.top},
                    {"width", list_rect.right - list_rect.left},
                    {"height", list_rect.bottom - list_rect.top},
                };
            }
        }
    }

    if (hwnd == chat_display_) {
        auto view_metrics = chat_view_->metrics();
        metrics["first_visible_line"] = view_metrics.first_visible_line;
        metrics["total_lines"] = view_metrics.total_lines;
        metrics["pinned_to_bottom"] = view_metrics.pinned_to_bottom;
        return metrics;
    }
    if (hwnd == terminal_rich_) {
        auto view_metrics = readable_terminal_view_->metrics();
        metrics["first_visible_line"] = view_metrics.first_visible_line;
        metrics["total_lines"] = view_metrics.total_lines;
        metrics["pinned_to_bottom"] = view_metrics.pinned_to_bottom;
        return metrics;
    }
    if (hwnd == summary_text_) {
        auto view_metrics = summary_view_->metrics();
        metrics["first_visible_line"] = view_metrics.first_visible_line;
        metrics["total_lines"] = view_metrics.total_lines;
        metrics["pinned_to_bottom"] = view_metrics.pinned_to_bottom;
        return metrics;
    }

    return metrics;
}

bool AppWindow::captureWindowForAutomation(const std::filesystem::path& path,
                                           std::string& error) {
    RECT rc{};
    if (!hwnd_ || !GetWindowRect(hwnd_, &rc)) {
        error = "window rect unavailable";
        return false;
    }
    const int width = std::max(1, static_cast<int>(rc.right - rc.left));
    const int height = std::max(1, static_cast<int>(rc.bottom - rc.top));

    HDC screen = GetDC(nullptr);
    if (!screen) {
        error = "failed to acquire screen dc";
        return false;
    }
    HDC mem = CreateCompatibleDC(screen);
    HBITMAP bitmap = CreateCompatibleBitmap(screen, width, height);
    HGDIOBJ old_bitmap = mem && bitmap ? SelectObject(mem, bitmap) : nullptr;
    bool ok = false;
    if (mem && bitmap) {
        // Prefer a screen blit for the visible automation window so screenshot
        // capture does not stall the UI thread on PrintWindow while workers are active.
        ok = BitBlt(mem,
                    0,
                    0,
                    width,
                    height,
                    screen,
                    rc.left,
                    rc.top,
                    SRCCOPY | CAPTUREBLT) != FALSE;
        if (!ok) {
            constexpr UINT kPrintWindowRenderFullContent = 0x00000002;
            ok = PrintWindow(hwnd_, mem, kPrintWindowRenderFullContent) != FALSE;
            if (!ok) {
                ok = PrintWindow(hwnd_, mem, 0) != FALSE;
            }
        }
        if (ok) {
            ok = saveBitmapToFileLocal(path, bitmap);
        }
    }

    if (old_bitmap) {
        SelectObject(mem, old_bitmap);
    }
    if (bitmap) {
        DeleteObject(bitmap);
    }
    if (mem) {
        DeleteDC(mem);
    }
    ReleaseDC(nullptr, screen);

    if (!ok) {
        error = "failed to capture window bitmap";
    }
    return ok;
}
