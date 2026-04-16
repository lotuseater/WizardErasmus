#include "core/instance_manager.h"
#include "automation/dab_contract.h"
#include "tools/subprocess_runner.h"

#include <spdlog/spdlog.h>
#include <nlohmann/json.hpp>

#include <algorithm>
#include <chrono>
#include <cstdlib>
#include <filesystem>
#include <format>
#include <fstream>
#include <random>
#include <sstream>
#include <thread>

namespace wizard::core {

using json = nlohmann::json;

// ── State helpers ────────────────────────────────────────────────────

std::string instanceStateToString(InstanceState state) {
    switch (state) {
        case InstanceState::Starting:     return "starting";
        case InstanceState::Idle:         return "idle";
        case InstanceState::Working:      return "working";
        case InstanceState::WaitingInput: return "waiting_input";
        case InstanceState::Completed:    return "completed";
        case InstanceState::Error:        return "error";
        case InstanceState::Stopped:      return "stopped";
    }
    return "unknown";
}

InstanceState instanceStateFromString(const std::string& s) {
    if (s == "starting")      return InstanceState::Starting;
    if (s == "idle")          return InstanceState::Idle;
    if (s == "working")       return InstanceState::Working;
    if (s == "waiting_input") return InstanceState::WaitingInput;
    if (s == "completed")     return InstanceState::Completed;
    if (s == "error")         return InstanceState::Error;
    if (s == "stopped")       return InstanceState::Stopped;
    return InstanceState::Starting;
}

json ClaudeInstance::toJson() const {
    auto now_ms = std::chrono::duration_cast<std::chrono::milliseconds>(
        last_checked.time_since_epoch()).count();
    auto created_ms = std::chrono::duration_cast<std::chrono::milliseconds>(
        created_at.time_since_epoch()).count();
    return {
        {"id", id},
        {"project_path", project_path},
        {"project_name", project_name},
        {"vscode_hwnd", vscode_hwnd},
        {"state", instanceStateToString(state)},
        {"current_task", current_task},
        {"last_output", last_output},
        {"screenshot_path", screenshot_path},
        {"created_at", created_ms},
        {"last_checked", now_ms}
    };
}

// ── Subprocess helper ────────────────────────────────────────────────

static json runPythonScript(const std::string& python_cmd,
                             const std::string& script,
                             const std::vector<std::string>& args,
                             int timeout_ms = 30000) {
    std::vector<std::string> full_args;
    full_args.reserve(args.size() + 1);
    full_args.push_back(script);
    full_args.insert(full_args.end(), args.begin(), args.end());

    const int timeout_seconds = std::max(1, (timeout_ms + 999) / 1000);
    auto run = tools::runSubprocess(
        python_cmd,
        full_args,
        {},
        timeout_seconds);
    if (!run) {
        return {{"status", "error"}, {"msg", run.error()}};
    }

    const auto& proc = *run;
    if (proc.timed_out) {
        return {
            {"status", "error"},
            {"msg", std::format("Command timed out after {}ms", timeout_ms)},
        };
    }
    if (proc.exit_code != 0) {
        return {
            {"status", "error"},
            {"msg", std::format("Command exited with code {}", proc.exit_code)},
        };
    }

    auto parsed = automation::parseAndValidateDabResponse(proc.output, "Python automation command");
    if (!parsed) {
        return {{"status", "error"}, {"msg", parsed.error()}};
    }

    return *parsed;
}

// ── InstanceManager ──────────────────────────────────────────────────

InstanceManager::InstanceManager(InstanceConfig config,
                                  std::shared_ptr<automation::AutomationBridge> bridge,
                                  std::shared_ptr<security::AuditLog> audit_log,
                                  const std::string& dab_vscode_script)
    : config_(std::move(config))
    , bridge_(std::move(bridge))
    , audit_log_(std::move(audit_log))
    , dab_vscode_script_(dab_vscode_script) {

    spdlog::info("InstanceManager initialized (max_instances={}, poll={}s)",
                 config_.max_instances, config_.poll_interval_seconds);

    // Auto-detect dab_vscode script path if not provided
    if (dab_vscode_script_.empty() && !config_.wizard_project_path.empty()) {
        auto candidate = std::filesystem::path(config_.wizard_project_path)
            / "src" / "automation" / "python" / "dab_vscode.py";
        if (std::filesystem::exists(candidate)) {
            dab_vscode_script_ = candidate.string();
        }
    }

    initDb();
}

InstanceManager::~InstanceManager() {
    stopPolling();
    closeDb();
}

// ── Database ─────────────────────────────────────────────────────────

void InstanceManager::initDb() {
    int rc = sqlite3_open(config_.shared_db_path.c_str(), &db_);
    if (rc != SQLITE_OK) {
        spdlog::error("Failed to open shared DB: {}", sqlite3_errmsg(db_));
        db_ = nullptr;
        return;
    }

    sqlite3_exec(db_, "PRAGMA journal_mode=WAL", nullptr, nullptr, nullptr);
    sqlite3_exec(db_, "PRAGMA busy_timeout=5000", nullptr, nullptr, nullptr);

    const char* schema = R"SQL(
        CREATE TABLE IF NOT EXISTS instances (
            id TEXT PRIMARY KEY,
            project_path TEXT NOT NULL,
            project_name TEXT NOT NULL,
            vscode_hwnd INTEGER,
            state TEXT DEFAULT 'starting',
            current_task TEXT,
            last_output TEXT,
            created_at INTEGER,
            last_checked INTEGER
        );
        CREATE TABLE IF NOT EXISTS magichat_messages (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            direction TEXT NOT NULL,
            content TEXT NOT NULL,
            target_instance_id TEXT,
            sender TEXT,
            timestamp INTEGER NOT NULL,
            read INTEGER DEFAULT 0
        );
        CREATE TABLE IF NOT EXISTS progress_snapshots (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            instance_id TEXT NOT NULL,
            terminal_text TEXT,
            state TEXT,
            timestamp INTEGER NOT NULL,
            FOREIGN KEY (instance_id) REFERENCES instances(id)
        );
        CREATE TABLE IF NOT EXISTS instance_tasks (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            instance_id TEXT NOT NULL,
            instruction TEXT NOT NULL,
            status TEXT DEFAULT 'queued',
            created_at INTEGER,
            completed_at INTEGER,
            FOREIGN KEY (instance_id) REFERENCES instances(id)
        );
    )SQL";

    char* err = nullptr;
    sqlite3_exec(db_, schema, nullptr, nullptr, &err);
    if (err) {
        spdlog::error("DB schema error: {}", err);
        sqlite3_free(err);
    }
}

void InstanceManager::closeDb() {
    if (db_) {
        sqlite3_close(db_);
        db_ = nullptr;
    }
}

// ── Run dab_vscode.py ────────────────────────────────────────────────

json InstanceManager::runDabVscode(const std::string& cmd,
                                    const std::vector<std::string>& args) {
    if (dab_vscode_script_.empty()) {
        spdlog::warn("dab_vscode script not configured");
        return {{"status", "error"}, {"msg", "dab_vscode script not configured"}};
    }

    spdlog::debug("runDabVscode: {} script={}", cmd, dab_vscode_script_);

    std::vector<std::string> full_args = {cmd};
    full_args.insert(full_args.end(), args.begin(), args.end());

    // Use the same Python from DabConfig (or fallback to "python")
    auto result = runPythonScript("python", dab_vscode_script_, full_args);
    spdlog::debug("runDabVscode result: {}", result.dump().substr(0, 200));
    return result;
}

// ── Instance lifecycle ───────────────────────────────────────────────

static std::string generateId() {
    static std::mt19937 rng(std::random_device{}());
    static const char chars[] = "0123456789abcdef";
    std::string id;
    for (int i = 0; i < 8; ++i) {
        id += chars[rng() % 16];
    }
    return id;
}

std::string InstanceManager::createInstance(const std::string& project_path,
                                             const std::string& initial_instruction) {
    {
        std::lock_guard lock(instances_mutex_);
        int active = 0;
        for (const auto& [_, inst] : instances_) {
            if (inst.state != InstanceState::Stopped) active++;
        }
        if (active >= config_.max_instances) {
            spdlog::warn("Max instances ({}) reached", config_.max_instances);
            return "";
        }
    }

    auto id = generateId();
    auto project_name = std::filesystem::path(project_path).filename().string();
    auto now = std::chrono::system_clock::now();

    ClaudeInstance inst;
    inst.id = id;
    inst.project_path = project_path;
    inst.project_name = project_name;
    inst.state = InstanceState::Starting;
    inst.created_at = now;
    inst.last_checked = now;

    {
        std::lock_guard lock(instances_mutex_);
        instances_[id] = inst;
    }

    spdlog::info("Creating instance {} for {}", id, project_name);

    // Open VS Code window
    auto result = runDabVscode("open_project", {project_path});
    if (result.contains("error") && result["error"].is_string()) {
        spdlog::error("Failed to open VS Code: {}", result.dump());
        std::lock_guard lock(instances_mutex_);
        instances_[id].state = InstanceState::Error;
        return id;
    }

    std::this_thread::sleep_for(std::chrono::seconds(3));

    // Find VS Code window
    auto find_result = runDabVscode("find_vscode", {project_name});
    int hwnd = 0;
    auto windows = find_result.value("windows", json::array());
    if (windows.empty()) windows = find_result.value("matches", json::array());
    if (!windows.empty()) hwnd = windows[0].value("hwnd", 0);

    {
        std::lock_guard lock(instances_mutex_);
        instances_[id].vscode_hwnd = hwnd;
    }

    if (hwnd != 0) {
        runDabVscode("launch_claude", {std::to_string(hwnd)});
        std::this_thread::sleep_for(std::chrono::seconds(5));
    } else {
        spdlog::warn("Could not find VS Code window for {}", project_name);
    }

    {
        std::lock_guard lock(instances_mutex_);
        if (initial_instruction.empty()) {
            instances_[id].state = InstanceState::Idle;
        } else {
            instances_[id].current_task = initial_instruction;
            instances_[id].state = InstanceState::Working;
        }
    }

    if (!initial_instruction.empty() && hwnd != 0) {
        typeIntoTerminal(hwnd, initial_instruction);
    }

    syncToDb();

    ClaudeInstance updated;
    {
        std::lock_guard lock(instances_mutex_);
        updated = instances_[id];
    }
    emitStateChange(updated);

    return id;
}

bool InstanceManager::stopInstance(const std::string& instance_id) {
    int hwnd = 0;
    {
        std::lock_guard lock(instances_mutex_);
        auto it = instances_.find(instance_id);
        if (it == instances_.end()) return false;
        hwnd = it->second.vscode_hwnd;
        it->second.state = InstanceState::Stopped;
    }

    if (hwnd != 0) {
        typeIntoTerminal(hwnd, "/exit");
    }

    spdlog::info("Stopped instance {}", instance_id);

    ClaudeInstance updated;
    {
        std::lock_guard lock(instances_mutex_);
        updated = instances_[instance_id];
    }
    emitStateChange(updated);
    syncToDb();
    return true;
}

bool InstanceManager::sendInstruction(const std::string& instance_id,
                                       const std::string& instruction) {
    int hwnd = 0;
    {
        std::lock_guard lock(instances_mutex_);
        auto it = instances_.find(instance_id);
        if (it == instances_.end()) return false;
        hwnd = it->second.vscode_hwnd;
        if (hwnd == 0) return false;
        it->second.current_task = instruction;
        it->second.state = InstanceState::Working;
        it->second.last_checked = std::chrono::system_clock::now();
    }

    bool ok = typeIntoTerminal(hwnd, instruction);
    if (ok) {
        ClaudeInstance updated;
        {
            std::lock_guard lock(instances_mutex_);
            updated = instances_[instance_id];
        }
        emitStateChange(updated);
        syncToDb();
    }
    return ok;
}

// ── Type into Claude Code input via DAB ──────────────────────────────

bool InstanceManager::typeIntoTerminal(int hwnd, const std::string& text) {
    auto dab_path = std::filesystem::path(dab_vscode_script_).parent_path() / "dab.py";
    // Use generic_string (forward slashes) to avoid _popen/cmd.exe path issues on Windows
    auto dab_script = dab_path.generic_string();
    auto hwnd_str = std::to_string(hwnd);

    spdlog::info("typeIntoTerminal hwnd={} dab='{}' text='{}'", hwnd, dab_script, text.substr(0, 80));

    // Focus the VS Code window
    auto r = runPythonScript("python", dab_script, {"focus", hwnd_str});
    if (r.value("status", "") != "ok") {
        spdlog::error("Failed to focus window {}: {}", hwnd, r.dump());
        return false;
    }
    std::this_thread::sleep_for(std::chrono::milliseconds(400));

    // Close any open menus/popups first
    runPythonScript("python", dab_script,
                    {"send_keys", hwnd_str, "{ESC}", "--force"});
    std::this_thread::sleep_for(std::chrono::milliseconds(200));

    // Focus Claude Code input (Ctrl+Esc)
    r = runPythonScript("python", dab_script,
                    {"send_keys", hwnd_str, "^{ESC}", "--force"});
    spdlog::debug("Ctrl+Esc result: {}", r.dump().substr(0, 100));
    std::this_thread::sleep_for(std::chrono::milliseconds(600));

    // Set clipboard and paste the instruction
    r = runPythonScript("python", dab_script, {"clipboard_set", text});
    if (r.value("status", "") != "ok") {
        spdlog::error("Failed to set clipboard: {}", r.dump());
        return false;
    }
    std::this_thread::sleep_for(std::chrono::milliseconds(200));

    r = runPythonScript("python", dab_script,
                    {"send_keys", hwnd_str, "^v", "--force"});
    spdlog::debug("Paste result: {}", r.dump().substr(0, 100));
    std::this_thread::sleep_for(std::chrono::milliseconds(300));

    // Submit with Enter
    r = runPythonScript("python", dab_script,
                    {"send_keys", hwnd_str, "{ENTER}", "--force"});
    spdlog::debug("Enter result: {}", r.dump().substr(0, 100));

    spdlog::info("Instruction sent to hwnd={}", hwnd);
    return true;
}

// ── Discovery ────────────────────────────────────────────────────────

std::vector<ClaudeInstance> InstanceManager::listInstances() const {
    std::lock_guard lock(instances_mutex_);
    std::vector<ClaudeInstance> result;
    for (const auto& [_, inst] : instances_) {
        if (inst.state != InstanceState::Stopped) {
            result.push_back(inst);
        }
    }
    return result;
}

std::optional<ClaudeInstance> InstanceManager::getInstance(const std::string& id) const {
    std::lock_guard lock(instances_mutex_);
    auto it = instances_.find(id);
    if (it != instances_.end()) return it->second;
    return std::nullopt;
}

void InstanceManager::discoverExistingInstances() {
    spdlog::info("Discovering existing Claude Code instances...");

    // Use the C++ AutomationBridge to find VS Code windows (more reliable than subprocess)
    auto result = bridge_->findWindow("Visual Studio Code");
    if (!result) {
        spdlog::warn("findWindow failed: {}", result.error());
        // Fallback: try dab_vscode subprocess
        auto fallback = runDabVscode("find_vscode");
        auto windows_fb = fallback.value("matches", fallback.value("windows", json::array()));
        spdlog::info("dab_vscode fallback found {} windows", windows_fb.size());
    }

    json windows;
    if (result) {
        windows = result->value("matches", result->value("windows", json::array()));
    } else {
        auto fallback = runDabVscode("find_vscode");
        windows = fallback.value("matches", fallback.value("windows", json::array()));
    }

    for (const auto& w : windows) {
        int hwnd = w.value("hwnd", 0);
        std::string title = w.value("title", "");

        bool found = false;
        {
            std::lock_guard lock(instances_mutex_);
            for (const auto& [_, inst] : instances_) {
                if (inst.vscode_hwnd == hwnd) { found = true; break; }
            }
        }
        if (found) continue;

        // Register any VS Code window as a potential Claude Code instance.
        // We skip OCR at discovery time (it may not be available).
        // Polling will later determine the actual state.
        auto id = generateId();

        // Extract project name from title: "task... - project_name - Visual Studio Code"
        std::string name = title;
        auto vscode_suffix = title.rfind(" - Visual Studio Code");
        if (vscode_suffix != std::string::npos) {
            name = title.substr(0, vscode_suffix);
            auto last_dash = name.rfind(" - ");
            if (last_dash != std::string::npos) {
                name = name.substr(last_dash + 3);
            }
        }
        // Trim any truncation markers
        while (!name.empty() && (name.back() == '\xe2' || name.back() == '\x80'
                || name.back() == '\xa6' || name.back() == ' '))
            name.pop_back();

        ClaudeInstance inst;
        inst.id = id;
        inst.project_name = name;
        inst.vscode_hwnd = hwnd;
        inst.state = InstanceState::Working;  // Assume working until proven otherwise
        inst.current_task = "Discovered running session";
        inst.created_at = std::chrono::system_clock::now();
        inst.last_checked = std::chrono::system_clock::now();

        {
            std::lock_guard lock(instances_mutex_);
            instances_[id] = inst;
        }
        spdlog::info("Discovered instance: {} (hwnd={})", name, hwnd);
        emitStateChange(inst);
    }
}

// ── Polling ──────────────────────────────────────────────────────────

void InstanceManager::startPolling() {
    if (polling_) return;
    polling_ = true;

    poll_thread_ = std::jthread([this](std::stop_token token) {
        while (!token.stop_requested() && polling_) {
            try {
                pollAll();
                processDbQueue();
                syncToDb();
            } catch (const std::exception& e) {
                spdlog::error("Polling error: {}", e.what());
            }

            for (int i = 0; i < config_.poll_interval_seconds * 10; ++i) {
                if (token.stop_requested() || !polling_) break;
                std::this_thread::sleep_for(std::chrono::milliseconds(100));
            }
        }
    });

    spdlog::info("Instance polling started (every {}s)", config_.poll_interval_seconds);
}

void InstanceManager::stopPolling() {
    polling_ = false;
    if (poll_thread_.joinable()) {
        poll_thread_.request_stop();
        poll_thread_.join();
    }
}

void InstanceManager::pollAll() {
    // First, check for NEW VS Code windows that appeared since last poll
    discoverExistingInstances();

    // Then poll known instances
    std::vector<std::pair<std::string, int>> to_poll;
    {
        std::lock_guard lock(instances_mutex_);
        for (const auto& [id, inst] : instances_) {
            if (inst.state != InstanceState::Stopped &&
                inst.state != InstanceState::Completed &&
                inst.vscode_hwnd != 0) {
                to_poll.emplace_back(id, inst.vscode_hwnd);
            }
        }
    }

    for (const auto& [id, hwnd] : to_poll) {
        pollInstance(id);
    }
}

void InstanceManager::pollInstance(const std::string& id) {
    int hwnd = 0;
    {
        std::lock_guard lock(instances_mutex_);
        auto it = instances_.find(id);
        if (it == instances_.end()) return;
        hwnd = it->second.vscode_hwnd;
    }
    if (hwnd == 0) return;

    // Get window dimensions for region OCR
    auto rect_result = bridge_->runCommand("get_window_rect", {std::to_string(hwnd)});
    int win_w = 1920, win_h = 1000;
    if (rect_result) {
        auto r = rect_result->value("rect", json::object());
        win_w = r.value("width", 1920);
        win_h = r.value("height", 1000);
    }

    // OCR the bottom half of the window (terminal area in VS Code)
    // VS Code: top ~40% is editor, bottom ~60% often has terminal
    int ocr_y = win_h / 2;       // Start from middle
    int ocr_h = win_h - ocr_y;   // To the bottom
    int ocr_w = win_w;            // Full width

    // 1. Take a screenshot for visual reference
    auto screenshot_dir = std::filesystem::path(config_.shared_db_path).parent_path() / "screenshots";
    std::filesystem::create_directories(screenshot_dir);
    auto ss_path = screenshot_dir / (id + "_terminal.png");
    auto screenshot_result = bridge_->screenshot("", hwnd, ss_path.string());
    if (!screenshot_result) {
        spdlog::debug("pollInstance screenshot failed for hwnd {}: {}", hwnd, screenshot_result.error());
    }
    {
        std::lock_guard lock(instances_mutex_);
        auto it = instances_.find(id);
        if (it != instances_.end()) it->second.screenshot_path = ss_path.string();
    }

    // 2. OCR the full window for text content
    std::string text;
    auto full_ocr = bridge_->ocrWindow(hwnd);
    if (full_ocr) {
        text = full_ocr->value("text", "");
    }

    // 3. Update current_task from the VS Code window title
    //    Claude Code shows the active task in the title bar
    auto find_result = bridge_->findWindow("Visual Studio Code");
    if (find_result) {
        for (const auto& w : find_result->value("matches", json::array())) {
            if (w.value("hwnd", 0) == hwnd) {
                std::string title = w.value("title", "");
                // Title format: "task description… - project_name - Visual Studio Code"
                auto vscode_pos = title.rfind(" - Visual Studio Code");
                if (vscode_pos != std::string::npos) {
                    auto task_part = title.substr(0, vscode_pos);
                    auto proj_dash = task_part.rfind(" - ");
                    if (proj_dash != std::string::npos) {
                        auto task_desc = task_part.substr(0, proj_dash);
                        // Clean up UTF-8 truncation markers (ellipsis)
                        while (!task_desc.empty() && (unsigned char)task_desc.back() > 127)
                            task_desc.pop_back();
                        while (!task_desc.empty() && task_desc.back() == ' ')
                            task_desc.pop_back();
                        if (!task_desc.empty()) {
                            std::lock_guard lock(instances_mutex_);
                            auto it = instances_.find(id);
                            if (it != instances_.end()) {
                                it->second.current_task = task_desc;
                            }
                        }
                    }
                }
                break;
            }
        }
    }

    auto new_state = inferStateFromOcr(text);

    {
        std::lock_guard lock(instances_mutex_);
        auto it = instances_.find(id);
        if (it == instances_.end()) return;
        auto old_state = it->second.state;
        it->second.last_output = text;
        it->second.state = new_state;
        it->second.last_checked = std::chrono::system_clock::now();
        if (old_state != new_state) {
            spdlog::info("Instance {} state: {} -> {}", id,
                         instanceStateToString(old_state),
                         instanceStateToString(new_state));
            emitStateChange(it->second);
        }
    }
}

// ── State inference ──────────────────────────────────────────────────

InstanceState InstanceManager::inferStateFromOcr(const std::string& ocr_text) const {
    if (ocr_text.empty()) return InstanceState::Starting;

    std::vector<std::string> lines;
    std::istringstream iss(ocr_text);
    std::string line;
    while (std::getline(iss, line)) lines.push_back(line);

    std::string last_lines;
    for (size_t i = lines.size() > 5 ? lines.size() - 5 : 0; i < lines.size(); ++i) {
        last_lines += lines[i] + "\n";
    }

    auto lower = last_lines;
    std::transform(lower.begin(), lower.end(), lower.begin(), ::tolower);

    // Idle: ends with >
    if (!lines.empty()) {
        auto trimmed = lines.back();
        while (!trimmed.empty() && (trimmed.back() == ' ' || trimmed.back() == '\r'))
            trimmed.pop_back();
        if (!trimmed.empty() && trimmed.back() == '>') return InstanceState::Idle;
    }

    if (lower.find("allow") != std::string::npos ||
        lower.find("yes/no") != std::string::npos ||
        lower.find("do you want") != std::string::npos)
        return InstanceState::WaitingInput;

    if (lower.find("error:") != std::string::npos ||
        lower.find("traceback") != std::string::npos)
        return InstanceState::Error;

    return InstanceState::Working;
}

// ── MagicHat messages ────────────────────────────────────────────────

void InstanceManager::queueIncomingMessage(const std::string& content,
                                            const std::string& target_instance_id) {
    if (!db_) return;
    auto now_ms = std::chrono::duration_cast<std::chrono::milliseconds>(
        std::chrono::system_clock::now().time_since_epoch()).count();

    const char* sql = "INSERT INTO magichat_messages (direction, content, target_instance_id, sender, timestamp) "
                      "VALUES ('incoming', ?, ?, 'user', ?)";
    sqlite3_stmt* stmt = nullptr;
    sqlite3_prepare_v2(db_, sql, -1, &stmt, nullptr);
    sqlite3_bind_text(stmt, 1, content.c_str(), -1, SQLITE_TRANSIENT);
    sqlite3_bind_text(stmt, 2, target_instance_id.empty() ? nullptr : target_instance_id.c_str(), -1, SQLITE_TRANSIENT);
    sqlite3_bind_int64(stmt, 3, now_ms);
    sqlite3_step(stmt);
    sqlite3_finalize(stmt);
}

json InstanceManager::getOutgoingMessages() {
    if (!db_) return json::array();

    json messages = json::array();
    const char* sql = "SELECT id, content, target_instance_id, timestamp FROM magichat_messages "
                      "WHERE direction = 'outgoing' AND read = 0 ORDER BY timestamp ASC";
    sqlite3_stmt* stmt = nullptr;
    sqlite3_prepare_v2(db_, sql, -1, &stmt, nullptr);

    while (sqlite3_step(stmt) == SQLITE_ROW) {
        json msg;
        msg["id"] = sqlite3_column_int(stmt, 0);
        msg["content"] = reinterpret_cast<const char*>(sqlite3_column_text(stmt, 1));
        auto target = sqlite3_column_text(stmt, 2);
        msg["target_instance_id"] = target ? reinterpret_cast<const char*>(target) : "";
        msg["timestamp"] = sqlite3_column_int64(stmt, 3);
        messages.push_back(msg);
    }
    sqlite3_finalize(stmt);

    if (!messages.empty()) {
        sqlite3_exec(db_, "UPDATE magichat_messages SET read = 1 WHERE direction = 'outgoing' AND read = 0",
                     nullptr, nullptr, nullptr);
    }
    return messages;
}

// ── DB sync ──────────────────────────────────────────────────────────

void InstanceManager::syncToDb() {
    if (!db_) return;

    std::lock_guard lock(instances_mutex_);
    for (const auto& [id, inst] : instances_) {
        auto now_ms = std::chrono::duration_cast<std::chrono::milliseconds>(
            inst.last_checked.time_since_epoch()).count();
        auto created_ms = std::chrono::duration_cast<std::chrono::milliseconds>(
            inst.created_at.time_since_epoch()).count();

        const char* sql = "INSERT OR REPLACE INTO instances "
                          "(id, project_path, project_name, vscode_hwnd, state, current_task, last_output, created_at, last_checked) "
                          "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)";
        sqlite3_stmt* stmt = nullptr;
        sqlite3_prepare_v2(db_, sql, -1, &stmt, nullptr);
        sqlite3_bind_text(stmt, 1, id.c_str(), -1, SQLITE_TRANSIENT);
        sqlite3_bind_text(stmt, 2, inst.project_path.c_str(), -1, SQLITE_TRANSIENT);
        sqlite3_bind_text(stmt, 3, inst.project_name.c_str(), -1, SQLITE_TRANSIENT);
        sqlite3_bind_int(stmt, 4, inst.vscode_hwnd);
        sqlite3_bind_text(stmt, 5, instanceStateToString(inst.state).c_str(), -1, SQLITE_TRANSIENT);
        sqlite3_bind_text(stmt, 6, inst.current_task.c_str(), -1, SQLITE_TRANSIENT);
        sqlite3_bind_text(stmt, 7, inst.last_output.c_str(), -1, SQLITE_TRANSIENT);
        sqlite3_bind_int64(stmt, 8, created_ms);
        sqlite3_bind_int64(stmt, 9, now_ms);
        sqlite3_step(stmt);
        sqlite3_finalize(stmt);
    }
}

void InstanceManager::processDbQueue() {
    if (!db_) return;

    const char* sql = "SELECT id, instance_id, instruction FROM instance_tasks WHERE status = 'queued' ORDER BY created_at ASC";
    sqlite3_stmt* stmt = nullptr;
    sqlite3_prepare_v2(db_, sql, -1, &stmt, nullptr);

    std::vector<std::tuple<int, std::string, std::string>> tasks;
    while (sqlite3_step(stmt) == SQLITE_ROW) {
        tasks.emplace_back(
            sqlite3_column_int(stmt, 0),
            reinterpret_cast<const char*>(sqlite3_column_text(stmt, 1)),
            reinterpret_cast<const char*>(sqlite3_column_text(stmt, 2))
        );
    }
    sqlite3_finalize(stmt);

    for (const auto& [task_id, instance_id, instruction] : tasks) {
        spdlog::info("Processing queued task {} for instance {}", task_id, instance_id);
        sendInstruction(instance_id, instruction);
        std::string update = "UPDATE instance_tasks SET status = 'sent' WHERE id = " + std::to_string(task_id);
        sqlite3_exec(db_, update.c_str(), nullptr, nullptr, nullptr);
    }
}

// ── State change listeners ───────────────────────────────────────────

int InstanceManager::addStateChangeListener(InstanceStateCallback cb) {
    std::lock_guard lock(listeners_mutex_);
    int id = next_listener_id_++;
    listeners_[id] = std::move(cb);
    return id;
}

void InstanceManager::removeStateChangeListener(int id) {
    std::lock_guard lock(listeners_mutex_);
    listeners_.erase(id);
}

void InstanceManager::emitStateChange(const ClaudeInstance& instance) {
    std::lock_guard lock(listeners_mutex_);
    for (auto& [id, cb] : listeners_) {
        try { cb(instance); }
        catch (const std::exception& e) {
            spdlog::warn("State change listener {} threw: {}", id, e.what());
        }
    }
}

std::optional<ClaudeInstance> InstanceManager::wizardInstance() const {
    std::lock_guard lock(instances_mutex_);
    for (const auto& [_, inst] : instances_) {
        if (inst.project_name == "Wizard_Erasmus" || inst.project_name == "wizard") {
            return inst;
        }
    }
    return std::nullopt;
}

std::string InstanceManager::readTerminalOutput(int hwnd) {
    auto ocr = bridge_->ocrWindow(hwnd);
    if (ocr) return ocr->value("text", "");
    return "";
}

// ── Instance control ─────────────────────────────────────────────────

bool InstanceManager::setInstanceEffort(const std::string& instance_id, const std::string& level) {
    // Claude Code: type /effort <level> in the prompt
    auto inst = getInstance(instance_id);
    if (!inst || inst->vscode_hwnd == 0) return false;

    // Type the slash command
    return typeIntoTerminal(inst->vscode_hwnd, "/effort " + level);
}

bool InstanceManager::setInstanceModel(const std::string& instance_id, const std::string& model) {
    // Claude Code: type /model <name> to change model
    auto inst = getInstance(instance_id);
    if (!inst || inst->vscode_hwnd == 0) return false;

    return typeIntoTerminal(inst->vscode_hwnd, "/model " + model);
}

bool InstanceManager::setInstancePermissionMode(const std::string& instance_id, const std::string& mode) {
    auto inst = getInstance(instance_id);
    if (!inst || inst->vscode_hwnd == 0) return false;

    int hwnd = inst->vscode_hwnd;

    if (mode == "bypass" || mode == "auto") {
        // Use Shift+Tab to toggle permission mode, or type the command
        // Shift+Tab cycles through modes in Claude Code
        (void)bridge_->sendKeys("", hwnd, "+{TAB}");
        std::this_thread::sleep_for(std::chrono::milliseconds(500));
        // May need multiple presses to reach bypass mode
        (void)bridge_->sendKeys("", hwnd, "+{TAB}");
        return true;
    } else if (mode == "plan") {
        return typeIntoTerminal(hwnd, "/plan");
    } else {
        // Default mode -- toggle back
        (void)bridge_->sendKeys("", hwnd, "+{TAB}");
        return true;
    }
}

// ═══════════════════════════════════════════════════════════════════════
//  Agent Team Management
// ═══════════════════════════════════════════════════════════════════════

nlohmann::json TeamInfo::toJson() const {
    json j;
    j["id"] = id;
    j["name"] = name;
    j["task"] = task;
    j["status"] = status;
    j["overseer_instance_id"] = overseer_instance_id;
    j["created_at"] = created_at;
    j["started_at"] = started_at;
    j["completed_at"] = completed_at;
    j["result_summary"] = result_summary;

    j["members"] = json::array();
    for (const auto& m : members) {
        j["members"].push_back({
            {"instance_id", m.instance_id},
            {"role", m.role},
            {"subtask", m.subtask},
            {"status", m.status},
            {"progress", m.progress},
            {"last_checked", m.last_checked}
        });
    }

    j["context"] = json::array();
    for (const auto& c : context) {
        j["context"].push_back({
            {"key", c.key},
            {"value", c.value},
            {"priority", c.priority},
            {"source_instance_id", c.source_instance_id},
            {"updated_at", c.updated_at}
        });
    }

    return j;
}

std::string InstanceManager::createTeam(const std::string& name,
                                         const std::string& task,
                                         const std::string& overseer) {
    if (!db_) return "";

    // Generate short ID
    auto now = std::chrono::system_clock::now().time_since_epoch();
    auto ms = std::chrono::duration_cast<std::chrono::milliseconds>(now).count();
    std::string team_id = std::format("t{:x}", ms & 0xFFFFFFFF);

    const char* sql =
        "INSERT INTO agent_teams (id, name, task, status, overseer_instance_id, created_at) "
        "VALUES (?, ?, ?, 'forming', ?, ?)";
    sqlite3_stmt* stmt = nullptr;
    if (sqlite3_prepare_v2(db_, sql, -1, &stmt, nullptr) == SQLITE_OK) {
        sqlite3_bind_text(stmt, 1, team_id.c_str(), -1, SQLITE_TRANSIENT);
        sqlite3_bind_text(stmt, 2, name.c_str(), -1, SQLITE_TRANSIENT);
        sqlite3_bind_text(stmt, 3, task.c_str(), -1, SQLITE_TRANSIENT);
        sqlite3_bind_text(stmt, 4, overseer.c_str(), -1, SQLITE_TRANSIENT);
        sqlite3_bind_int64(stmt, 5, ms);
        sqlite3_step(stmt);
        sqlite3_finalize(stmt);
    }

    spdlog::info("Created team {} '{}' with overseer {}", team_id, name, overseer);
    return team_id;
}

void InstanceManager::addTeamMember(const std::string& team_id,
                                     const std::string& instance_id,
                                     const std::string& role,
                                     const std::string& subtask) {
    if (!db_) return;

    auto ms = std::chrono::duration_cast<std::chrono::milliseconds>(
        std::chrono::system_clock::now().time_since_epoch()).count();

    const char* sql =
        "INSERT OR REPLACE INTO team_members "
        "(team_id, instance_id, role, subtask, status, last_checked) "
        "VALUES (?, ?, ?, ?, 'assigned', ?)";
    sqlite3_stmt* stmt = nullptr;
    if (sqlite3_prepare_v2(db_, sql, -1, &stmt, nullptr) == SQLITE_OK) {
        sqlite3_bind_text(stmt, 1, team_id.c_str(), -1, SQLITE_TRANSIENT);
        sqlite3_bind_text(stmt, 2, instance_id.c_str(), -1, SQLITE_TRANSIENT);
        sqlite3_bind_text(stmt, 3, role.c_str(), -1, SQLITE_TRANSIENT);
        sqlite3_bind_text(stmt, 4, subtask.c_str(), -1, SQLITE_TRANSIENT);
        sqlite3_bind_int64(stmt, 5, ms);
        sqlite3_step(stmt);
        sqlite3_finalize(stmt);
    }
}

void InstanceManager::updateTeamMember(const std::string& team_id,
                                        const std::string& instance_id,
                                        const std::string& status,
                                        const std::string& progress) {
    if (!db_) return;

    auto ms = std::chrono::duration_cast<std::chrono::milliseconds>(
        std::chrono::system_clock::now().time_since_epoch()).count();

    const char* sql =
        "UPDATE team_members SET status = ?, progress = ?, last_checked = ? "
        "WHERE team_id = ? AND instance_id = ?";
    sqlite3_stmt* stmt = nullptr;
    if (sqlite3_prepare_v2(db_, sql, -1, &stmt, nullptr) == SQLITE_OK) {
        sqlite3_bind_text(stmt, 1, status.c_str(), -1, SQLITE_TRANSIENT);
        sqlite3_bind_text(stmt, 2, progress.c_str(), -1, SQLITE_TRANSIENT);
        sqlite3_bind_int64(stmt, 3, ms);
        sqlite3_bind_text(stmt, 4, team_id.c_str(), -1, SQLITE_TRANSIENT);
        sqlite3_bind_text(stmt, 5, instance_id.c_str(), -1, SQLITE_TRANSIENT);
        sqlite3_step(stmt);
        sqlite3_finalize(stmt);
    }
}

TeamInfo InstanceManager::getTeam(const std::string& team_id) {
    TeamInfo team;
    if (!db_) return team;

    // Load team record
    const char* sql = "SELECT * FROM agent_teams WHERE id = ?";
    sqlite3_stmt* stmt = nullptr;
    if (sqlite3_prepare_v2(db_, sql, -1, &stmt, nullptr) == SQLITE_OK) {
        sqlite3_bind_text(stmt, 1, team_id.c_str(), -1, SQLITE_TRANSIENT);
        if (sqlite3_step(stmt) == SQLITE_ROW) {
            team.id = reinterpret_cast<const char*>(sqlite3_column_text(stmt, 0));
            team.name = reinterpret_cast<const char*>(sqlite3_column_text(stmt, 1));
            team.task = reinterpret_cast<const char*>(sqlite3_column_text(stmt, 2));
            team.status = reinterpret_cast<const char*>(sqlite3_column_text(stmt, 3));
            auto overseer = sqlite3_column_text(stmt, 4);
            team.overseer_instance_id = overseer ? reinterpret_cast<const char*>(overseer) : "";
            team.created_at = sqlite3_column_int64(stmt, 5);
            team.started_at = sqlite3_column_int64(stmt, 6);
            team.completed_at = sqlite3_column_int64(stmt, 7);
            auto summary = sqlite3_column_text(stmt, 8);
            team.result_summary = summary ? reinterpret_cast<const char*>(summary) : "";
        }
        sqlite3_finalize(stmt);
    }

    if (team.id.empty()) return team;

    // Load members
    const char* msql = "SELECT * FROM team_members WHERE team_id = ? ORDER BY role, instance_id";
    if (sqlite3_prepare_v2(db_, msql, -1, &stmt, nullptr) == SQLITE_OK) {
        sqlite3_bind_text(stmt, 1, team_id.c_str(), -1, SQLITE_TRANSIENT);
        while (sqlite3_step(stmt) == SQLITE_ROW) {
            TeamMember m;
            m.instance_id = reinterpret_cast<const char*>(sqlite3_column_text(stmt, 2));
            m.role = reinterpret_cast<const char*>(sqlite3_column_text(stmt, 3));
            auto sub = sqlite3_column_text(stmt, 4);
            m.subtask = sub ? reinterpret_cast<const char*>(sub) : "";
            m.status = reinterpret_cast<const char*>(sqlite3_column_text(stmt, 5));
            auto prog = sqlite3_column_text(stmt, 6);
            m.progress = prog ? reinterpret_cast<const char*>(prog) : "";
            m.last_checked = sqlite3_column_int64(stmt, 7);
            team.members.push_back(std::move(m));
        }
        sqlite3_finalize(stmt);
    }

    // Load context
    const char* csql =
        "SELECT * FROM team_context WHERE team_id = ? "
        "ORDER BY CASE priority WHEN 'critical' THEN 0 WHEN 'high' THEN 1 "
        "WHEN 'normal' THEN 2 WHEN 'low' THEN 3 END, updated_at DESC";
    if (sqlite3_prepare_v2(db_, csql, -1, &stmt, nullptr) == SQLITE_OK) {
        sqlite3_bind_text(stmt, 1, team_id.c_str(), -1, SQLITE_TRANSIENT);
        while (sqlite3_step(stmt) == SQLITE_ROW) {
            TeamContextItem c;
            c.key = reinterpret_cast<const char*>(sqlite3_column_text(stmt, 2));
            c.value = reinterpret_cast<const char*>(sqlite3_column_text(stmt, 3));
            c.priority = reinterpret_cast<const char*>(sqlite3_column_text(stmt, 4));
            auto src = sqlite3_column_text(stmt, 5);
            c.source_instance_id = src ? reinterpret_cast<const char*>(src) : "";
            c.updated_at = sqlite3_column_int64(stmt, 6);
            team.context.push_back(std::move(c));
        }
        sqlite3_finalize(stmt);
    }

    return team;
}

std::vector<TeamInfo> InstanceManager::listActiveTeams() {
    std::vector<TeamInfo> result;
    if (!db_) return result;

    const char* sql =
        "SELECT id, name, task, status, overseer_instance_id, created_at "
        "FROM agent_teams WHERE status NOT IN ('completed', 'cancelled') "
        "ORDER BY created_at DESC";
    sqlite3_stmt* stmt = nullptr;
    if (sqlite3_prepare_v2(db_, sql, -1, &stmt, nullptr) == SQLITE_OK) {
        while (sqlite3_step(stmt) == SQLITE_ROW) {
            TeamInfo t;
            t.id = reinterpret_cast<const char*>(sqlite3_column_text(stmt, 0));
            t.name = reinterpret_cast<const char*>(sqlite3_column_text(stmt, 1));
            t.task = reinterpret_cast<const char*>(sqlite3_column_text(stmt, 2));
            t.status = reinterpret_cast<const char*>(sqlite3_column_text(stmt, 3));
            auto overseer = sqlite3_column_text(stmt, 4);
            t.overseer_instance_id = overseer ? reinterpret_cast<const char*>(overseer) : "";
            t.created_at = sqlite3_column_int64(stmt, 5);
            result.push_back(std::move(t));
        }
        sqlite3_finalize(stmt);
    }
    return result;
}

void InstanceManager::updateTeamStatus(const std::string& team_id,
                                        const std::string& status,
                                        const std::string& result_summary) {
    if (!db_) return;

    auto ms = std::chrono::duration_cast<std::chrono::milliseconds>(
        std::chrono::system_clock::now().time_since_epoch()).count();

    std::string sql = "UPDATE agent_teams SET status = ?";
    if (status == "active") sql += ", started_at = ?";
    else if (status == "completed" || status == "cancelled") sql += ", completed_at = ?";
    if (!result_summary.empty()) sql += ", result_summary = ?";
    sql += " WHERE id = ?";

    sqlite3_stmt* stmt = nullptr;
    if (sqlite3_prepare_v2(db_, sql.c_str(), -1, &stmt, nullptr) == SQLITE_OK) {
        int idx = 1;
        sqlite3_bind_text(stmt, idx++, status.c_str(), -1, SQLITE_TRANSIENT);
        if (status == "active" || status == "completed" || status == "cancelled")
            sqlite3_bind_int64(stmt, idx++, ms);
        if (!result_summary.empty())
            sqlite3_bind_text(stmt, idx++, result_summary.c_str(), -1, SQLITE_TRANSIENT);
        sqlite3_bind_text(stmt, idx, team_id.c_str(), -1, SQLITE_TRANSIENT);
        sqlite3_step(stmt);
        sqlite3_finalize(stmt);
    }
}

void InstanceManager::setTeamContext(const std::string& team_id,
                                      const std::string& key,
                                      const std::string& value,
                                      const std::string& priority) {
    if (!db_) return;

    auto ms = std::chrono::duration_cast<std::chrono::milliseconds>(
        std::chrono::system_clock::now().time_since_epoch()).count();

    const char* sql =
        "INSERT INTO team_context (team_id, key, value, priority, source_instance_id, updated_at) "
        "VALUES (?, ?, ?, ?, 'bridge', ?) "
        "ON CONFLICT(team_id, key) DO UPDATE SET value=excluded.value, "
        "priority=excluded.priority, updated_at=excluded.updated_at";
    sqlite3_stmt* stmt = nullptr;
    if (sqlite3_prepare_v2(db_, sql, -1, &stmt, nullptr) == SQLITE_OK) {
        sqlite3_bind_text(stmt, 1, team_id.c_str(), -1, SQLITE_TRANSIENT);
        sqlite3_bind_text(stmt, 2, key.c_str(), -1, SQLITE_TRANSIENT);
        sqlite3_bind_text(stmt, 3, value.c_str(), -1, SQLITE_TRANSIENT);
        sqlite3_bind_text(stmt, 4, priority.c_str(), -1, SQLITE_TRANSIENT);
        sqlite3_bind_int64(stmt, 5, ms);
        sqlite3_step(stmt);
        sqlite3_finalize(stmt);
    }
}

std::vector<TeamContextItem> InstanceManager::getTeamContext(const std::string& team_id) {
    std::vector<TeamContextItem> result;
    if (!db_) return result;

    const char* sql =
        "SELECT key, value, priority, source_instance_id, updated_at "
        "FROM team_context WHERE team_id = ? "
        "ORDER BY CASE priority WHEN 'critical' THEN 0 WHEN 'high' THEN 1 "
        "WHEN 'normal' THEN 2 WHEN 'low' THEN 3 END";
    sqlite3_stmt* stmt = nullptr;
    if (sqlite3_prepare_v2(db_, sql, -1, &stmt, nullptr) == SQLITE_OK) {
        sqlite3_bind_text(stmt, 1, team_id.c_str(), -1, SQLITE_TRANSIENT);
        while (sqlite3_step(stmt) == SQLITE_ROW) {
            TeamContextItem c;
            c.key = reinterpret_cast<const char*>(sqlite3_column_text(stmt, 0));
            c.value = reinterpret_cast<const char*>(sqlite3_column_text(stmt, 1));
            c.priority = reinterpret_cast<const char*>(sqlite3_column_text(stmt, 2));
            auto src = sqlite3_column_text(stmt, 3);
            c.source_instance_id = src ? reinterpret_cast<const char*>(src) : "";
            c.updated_at = sqlite3_column_int64(stmt, 4);
            result.push_back(std::move(c));
        }
        sqlite3_finalize(stmt);
    }
    return result;
}

int InstanceManager::teamRemindAll(const std::string& team_id,
                                    const std::string& message) {
    if (!db_) return 0;

    auto ms = std::chrono::duration_cast<std::chrono::milliseconds>(
        std::chrono::system_clock::now().time_since_epoch()).count();

    // Get worker members
    std::vector<std::string> workers;
    const char* msql =
        "SELECT instance_id FROM team_members WHERE team_id = ? AND role = 'worker'";
    sqlite3_stmt* stmt = nullptr;
    if (sqlite3_prepare_v2(db_, msql, -1, &stmt, nullptr) == SQLITE_OK) {
        sqlite3_bind_text(stmt, 1, team_id.c_str(), -1, SQLITE_TRANSIENT);
        while (sqlite3_step(stmt) == SQLITE_ROW) {
            workers.push_back(reinterpret_cast<const char*>(sqlite3_column_text(stmt, 0)));
        }
        sqlite3_finalize(stmt);
    }

    // Save reminder as shared memory
    std::string title = "Team reminder: " + message.substr(0, 60);
    const char* isql =
        "INSERT INTO structured_memory "
        "(memory_type, category, title, content, keywords, confidence, "
        "created_at, last_accessed, project_scope, source, visibility) "
        "VALUES ('episodic', 'team', ?, ?, 'team,reminder', 0.9, ?, ?, ?, 'team_remind:bridge', 'global')";
    int64_t mem_id = 0;
    if (sqlite3_prepare_v2(db_, isql, -1, &stmt, nullptr) == SQLITE_OK) {
        sqlite3_bind_text(stmt, 1, title.c_str(), -1, SQLITE_TRANSIENT);
        sqlite3_bind_text(stmt, 2, message.c_str(), -1, SQLITE_TRANSIENT);
        sqlite3_bind_int64(stmt, 3, ms);
        sqlite3_bind_int64(stmt, 4, ms);
        sqlite3_bind_text(stmt, 5, team_id.c_str(), -1, SQLITE_TRANSIENT);
        sqlite3_step(stmt);
        mem_id = sqlite3_last_insert_rowid(db_);
        sqlite3_finalize(stmt);
    }

    // Broadcast to each worker
    int count = 0;
    for (const auto& worker : workers) {
        const char* bsql =
            "INSERT INTO memory_broadcasts "
            "(memory_id, source_instance_id, target_instance_id, "
            "broadcast_type, message, status, created_at) "
            "VALUES (?, 'bridge', ?, 'reminder', ?, 'pending', ?)";
        if (sqlite3_prepare_v2(db_, bsql, -1, &stmt, nullptr) == SQLITE_OK) {
            sqlite3_bind_int64(stmt, 1, mem_id);
            sqlite3_bind_text(stmt, 2, worker.c_str(), -1, SQLITE_TRANSIENT);
            sqlite3_bind_text(stmt, 3, message.c_str(), -1, SQLITE_TRANSIENT);
            sqlite3_bind_int64(stmt, 4, ms);
            sqlite3_step(stmt);
            sqlite3_finalize(stmt);
            count++;
        }
    }

    spdlog::info("Team {} reminder sent to {} workers", team_id, count);
    return count;
}

} // namespace wizard::core
