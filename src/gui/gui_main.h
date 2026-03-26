#pragma once

#include "core/engine.h"

#include <windows.h>
#include <shellapi.h>
#include <memory>
#include <string>
#include <vector>
#include <mutex>
#include <filesystem>

namespace wizard::gui {

struct ChatLine {
    std::wstring sender;   // L"You" or L"Wizard"
    std::wstring text;
    COLORREF color;
    bool is_tool_status = false;
};

// Tool event entry for the Tools tab
struct ToolLogEntry {
    std::wstring time;
    std::wstring tool;
    std::wstring verdict;
    std::wstring target;
    std::wstring result;
    COLORREF verdict_color;
};

class MainWindow {
public:
    explicit MainWindow(std::shared_ptr<core::Engine> engine);

    // Create and show the window, run message loop
    int run(HINSTANCE hInstance, int nCmdShow);

private:
    static LRESULT CALLBACK wndProc(HWND, UINT, WPARAM, LPARAM);
    LRESULT handleMessage(HWND, UINT, WPARAM, LPARAM);

    void onCreate(HWND hwnd);
    void onSize(int width, int height);
    void onPaint(HDC hdc);
    void onSend();
    void onClear();
    void onTab(int tab_index);
    void onTimer(UINT_PTR timer_id);

    void addChatLine(const std::wstring& sender, const std::wstring& text,
                     COLORREF color, bool tool_status = false);
    void addToolStatus(const std::wstring& tool, const std::wstring& status);
    void paintChat(HDC hdc, RECT rc);
    void paintWizardCanvas(HDC hdc, RECT rc);

    // Tools tab
    void addToolLogEntry(const core::ToolEvent& event);
    void setupToolLog(HWND hwnd, HINSTANCE hInst);

    // Audit tab
    void setupAuditLog(HWND hwnd, HINSTANCE hInst);
    void refreshAuditLog();

    // Conversation persistence
    void saveConversation();
    void loadConversation();
    std::filesystem::path conversationPath() const;

    // System tray
    void createTrayIcon();
    void removeTrayIcon();
    void showTrayMenu();
    void updateStatusBar();

    // Convert UTF-8 to wide string
    static std::wstring toWide(const std::string& s);
    static std::string toUtf8(const std::wstring& s);

    std::shared_ptr<core::Engine> engine_;

    HWND hwnd_ = nullptr;
    HWND tab_ctrl_ = nullptr;
    HWND chat_log_ = nullptr;
    HWND chat_input_ = nullptr;
    HWND send_button_ = nullptr;
    HWND status_label_ = nullptr;
    HWND tool_log_ = nullptr;
    HWND audit_log_ = nullptr;

    HFONT font_mono_ = nullptr;
    HFONT font_mono_bold_ = nullptr;
    HFONT font_ui_ = nullptr;
    HFONT font_input_ = nullptr;
    HBRUSH bg_brush_ = nullptr;

    std::vector<ChatLine> chat_lines_;
    std::mutex chat_mutex_;
    int chat_scroll_offset_ = 0;
    int current_tab_ = 0;  // 0=Chat, 1=Tools, 2=Audit

    // Tools tab entries
    std::vector<ToolLogEntry> tool_entries_;
    std::mutex tool_mutex_;

    // Audit tab
    std::vector<std::wstring> audit_lines_;
    std::mutex audit_mutex_;
    int audit_scroll_offset_ = 0;
    std::streamoff audit_file_pos_ = 0;  // track read position for incremental reads

    // Wizard ASCII art animation
    int wizard_frame_ = 0;
    bool wizard_casting_ = false;

    // Edit control subclass for Enter key
    WNDPROC orig_edit_proc_ = nullptr;
    static LRESULT CALLBACK editSubclassProc(HWND, UINT, WPARAM, LPARAM);

    // System tray
    NOTIFYICONDATAW nid_ = {};
    bool tray_icon_created_ = false;
    bool minimized_to_tray_ = false;

    static constexpr int kWindowWidth = 1000;
    static constexpr int kWindowHeight = 720;
};

} // namespace wizard::gui
