#pragma once

#include "session_restore_service.h"
#include "team_types.h"

#include <filesystem>
#include <optional>
#include <string>
#include <vector>

struct RestoreLoadCompletion {
    unsigned long long request_id = 0;
    std::filesystem::path state_path;
    bool erana_enabled = false;
    std::string cli_preset_label;
    std::vector<team_app::RecentRestoreEntry> recent_restore_entries;
    unsigned long long recent_restore_entries_refresh_tick = 0;
    unsigned long long last_team_plan_refresh_tick = 0;
    unsigned long long load_elapsed_ms = 0;
    std::optional<team_app::SessionRestoreService::RestoreData> restored;
};

struct ConsoleRestoreCompletion {
    unsigned long long request_id = 0;
    std::filesystem::path state_path;
    unsigned long long elapsed_ms = 0;
    bool restored = false;
    std::string error;
};
