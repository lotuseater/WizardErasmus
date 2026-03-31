#pragma once
#include <windows.h>
#include <commctrl.h>

#include <string>
#include <vector>
#include <map>
#include <mutex>

#include "agent_process.h"

// ── Chat line for Leaders Chat panel ───────────────────────────────
struct ChatLine {
    std::wstring sender;  // L"Erasmus", L"Fenrus", L"User", L"System"
    std::wstring text;
    COLORREF color;
};

// ── Tree node for team hierarchy ───────────────────────────────────
struct TreeAgent {
    std::string id;
    std::wstring label;
    std::string role;       // "leader", "worker", "overseer"
    std::string status;     // "starting", "working", "done", "error", "stuck"
    std::vector<TreeAgent> children;
};

// ── Main application window ────────────────────────────────────────
class AppWindow {
public:
    int run(HINSTANCE hInstance, int nCmdShow);

private:
    static LRESULT CALLBACK wndProc(HWND, UINT, WPARAM, LPARAM);
    LRESULT handleMessage(HWND, UINT, WPARAM, LPARAM);

    void onCreate(HWND hwnd);
    void onSize(int w, int h);
    void onCommand(WORD id, WORD code);
    LRESULT onNotify(NMHDR* nmhdr);
    void onTimer(UINT_PTR id);
    void onDestroy();

    // UI creation
    void createToolbar(HWND parent, HINSTANCE hInst);
    void createTreeView(HWND parent, HINSTANCE hInst);
    void createTabPanel(HWND parent, HINSTANCE hInst);
    void createStatusBar(HWND parent, HINSTANCE hInst);

    // Tab panels
    void showTab(int index);
    void paintChatPanel(HDC hdc, RECT rc);

    // Team tree
    void refreshTree();
    void populateTree(const std::vector<TreeAgent>& agents);

    // Actions
    void onGoClicked(const std::wstring& taskOverride = {});
    void spawnWorkers(const std::string& erasmusPlan);
    void onWorkersDone();
    void onSynthesisDone(const std::string& synthesis);
    void onValidationDone(const std::string& validation);
    void updateAgentStatus(const std::string& idPrefix, const std::string& newStatus);
    void addChatLine(const std::wstring& sender, const std::wstring& text, COLORREF color);

    // Automation
    void initAutomation();
    void pollAutomation();
    void shutdownAutomation();
    std::string buildSnapshot();

    // Helpers
    static std::wstring toWide(const std::string& s);

    // Window handles
    HWND hwnd_          = nullptr;
    HWND prompt_edit_   = nullptr;
    HWND go_button_     = nullptr;
    HWND tree_view_     = nullptr;
    HWND tab_ctrl_      = nullptr;
    HWND chat_display_  = nullptr;
    HWND chat_input_    = nullptr;
    HWND chat_send_     = nullptr;
    HWND worker_output_ = nullptr;
    HWND summary_text_  = nullptr;
    HWND status_bar_    = nullptr;

    // Fonts & brushes
    HFONT font_ui_      = nullptr;
    HFONT font_mono_    = nullptr;
    HFONT font_bold_    = nullptr;
    HBRUSH bg_brush_    = nullptr;
    HBRUSH panel_brush_ = nullptr;
    HBRUSH edit_brush_  = nullptr;

    // Task lifecycle phases
    enum class Phase { Idle, Planning, Execution, Synthesis, Validation, Complete };

    // Worker preprocessing modes (director chooses per worker)
    enum class WorkerMode {
        Direct,       // No local LLM — raw task to Claude (fastest, for simple/clear tasks)
        Preprocessed, // Full context injection — project scan + relevant files in prompt
        Tips,         // Local LLM pre-analyzes subtask, output appended as advisory hints
    };

    // State
    int current_tab_ = 0;  // 0=Chat, 1=Worker, 2=Summary
    std::vector<ChatLine> chat_lines_;
    std::mutex chat_mutex_;
    int chat_scroll_ = 0;
    std::string selected_agent_id_;
    std::string current_task_utf8_;   // task for worker prompts
    bool workers_launched_ = false;
    int review_round_ = 0;           // 0=initial plan, 1-3=review rounds
    static constexpr int kMaxReviewRounds = 3;
    Phase phase_ = Phase::Idle;
    int workers_done_ = 0;           // count of completed workers
    int workers_errored_ = 0;        // count of errored workers
    static constexpr int kWorkerCount = 3;
    int oversight_round_ = 0;        // alternates Erasmus/Fenrus oversight

    // Director conversation history (gives continuity across one-shot spawns)
    std::string erasmus_history_;     // Accumulated Erasmus exchanges
    std::string fenrus_history_;      // Accumulated Fenrus exchanges
    std::string target_project_path_; // Extracted from task (e.g., C:\...\DonutGame)
    std::string erasmus_plan_;        // Final approved plan for reference
    std::string project_summary_;     // Cached from project scanner
    std::map<std::string, int> worker_retry_count_;  // Per-worker retry counter
    static constexpr int kMaxRetriesPerWorker = 2;

    // Token savings tracking
    struct TokenMetrics {
        int total_claude_calls = 0;
        int preprocessed_calls = 0;
        int local_llm_calls = 0;
        int fallback_count = 0;
        int estimated_tokens_saved = 0;
    };
    TokenMetrics token_metrics_;

    // Tree data
    std::vector<TreeAgent> tree_agents_;

    // Agent processes
    AgentManager agents_;

    // Automation
    int auto_last_seq_  = 0;
    FILETIME auto_cmd_mtime_ = {};

    // Edit subclass for Enter key
    WNDPROC orig_prompt_proc_ = nullptr;
    WNDPROC orig_chat_proc_   = nullptr;
    static LRESULT CALLBACK promptSubclass(HWND, UINT, WPARAM, LPARAM);
    static LRESULT CALLBACK chatSubclass(HWND, UINT, WPARAM, LPARAM);
};
