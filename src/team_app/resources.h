#pragma once

// ── Control IDs ────────────────────────────────────────────────────
#define IDC_PROMPT_EDIT     1001
#define IDC_GO_BUTTON       1002
#define IDC_TEAM_TREE       1003
#define IDC_TAB_CTRL        1004
#define IDC_CHAT_DISPLAY    1005
#define IDC_CHAT_INPUT      1006
#define IDC_CHAT_SEND       1007
#define IDC_WORKER_OUTPUT   1008
#define IDC_SUMMARY_TEXT    1009
#define IDC_STATUS_BAR      1010
#define IDC_LAUNCHER_COMBO  1011
#define IDC_DANGER_CHECK    1013
#define IDC_COMMAND_EDIT    1014
#define IDC_AGENT_TAB_CTRL  1015
#define IDC_TERMINAL_INPUT  1016
#define IDC_TERMINAL_SEND   1017
#define IDC_TERMINAL_VIEW   1018
#define IDC_TERMINAL_MODE   1019
#define IDC_TERMINAL_RICH   1020
#define IDC_TERMINAL_META   1021
#define IDC_TERMINAL_TRACE  1022
#define IDC_RESTORE_BUTTON  1023
#define IDC_TEAM_MODE       1024
#define IDC_FENRUS_LAUNCHER_COMBO 1025

#define IDM_AGENT_USE_DEFAULT      2001
#define IDM_AGENT_OVERRIDE_CURRENT 2002
#define IDM_AGENT_FORCE_CODEX      2003
#define IDM_AGENT_FORCE_CLAUDE     2004
#define IDM_AGENT_FORCE_CLAUDE_CODE 2005
#define IDM_SELF_REBUILD           2006
#define IDM_RECENT_RESTORE_BASE    2100

// ── Timer IDs ──────────────────────────────────────────────────────
#define IDT_OUTPUT_POLL     1       // 100ms — pump agent stdout
#define IDT_AUTOMATION      2       // 100ms — file-based IPC
#define IDT_TREE_REFRESH    3       // 2000ms — refresh tree from DB
#define IDT_OVERSIGHT       4       // 30000ms — periodic director oversight during execution
#define IDT_NETWORK         5       // 5000ms — connectivity probe for resumable CLI exec failures
#define IDT_SIDEBAR_ART     6       // 450ms — lightweight left-bar pixel art animation
#define IDT_DEFERRED_RESUME 7       // one-shot — resume agents after restore without blocking UI

// ── Custom messages ────────────────────────────────────────────────
#define WM_AGENT_OUTPUT     (WM_APP + 1)
#define WM_AGENT_DONE       (WM_APP + 2)
#define WM_TEAM_CREATED     (WM_APP + 3)
#define WM_AUTO_CMD         (WM_APP + 4)
#define WM_NETWORK_RESULT   (WM_APP + 5)
#define WM_RESTORE_READY    (WM_APP + 6)

// ── Window geometry ────────────────────────────────────────────────
constexpr int kWindowWidth  = 1100;
constexpr int kWindowHeight = 864;
constexpr int kToolbarHeight = 196;
constexpr int kTreeWidth     = 260;
constexpr int kSidebarArtWidth = 92;
constexpr int kSidebarArtHeight = 184;
constexpr int kStatusHeight  = 30;

// ── Colors ─────────────────────────────────────────────────────────
constexpr COLORREF kBgColor       = RGB(0, 0, 0);
constexpr COLORREF kPanelBg       = RGB(10, 10, 14);
constexpr COLORREF kToolbarBg     = RGB(0, 0, 0);
constexpr COLORREF kEditBg        = RGB(18, 18, 18);
constexpr COLORREF kTextColor     = RGB(0, 232, 232);
constexpr COLORREF kDimText       = RGB(150, 150, 118);
constexpr COLORREF kAccent        = RGB(255, 253, 85);
constexpr COLORREF kLabelColor    = RGB(255, 0, 255);
constexpr COLORREF kBorderColor   = RGB(76, 76, 76);
constexpr COLORREF kErasmusColor  = RGB(0, 232, 255);
constexpr COLORREF kFenrusColor   = RGB(255, 208, 70);
constexpr COLORREF kEranaColor    = RGB(255, 110, 220);
constexpr COLORREF kWorkerColor   = RGB(160, 220, 160);
constexpr COLORREF kErrorColor    = RGB(255, 90, 90);
constexpr COLORREF kUserColor     = RGB(190, 196, 255);
