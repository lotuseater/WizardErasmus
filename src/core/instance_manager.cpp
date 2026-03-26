#include "core/instance_manager.h"

#include <spdlog/spdlog.h>
#include <nlohmann/json.hpp>

#include <algorithm>
#include <chrono>
#include <format>
#include <random>
#include <subprocess.h>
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
        {"created_at", created_ms},
        {"last_checked", now_ms}
    };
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

    // Enable WAL mode for concurrent access with Python MCP server
    sqlite3_exec(db_, "PRAGMA journal_mode=WAL", nullptr, nullptr, nullptr);
    sqlite3_exec(db_, "PRAGMA busy_timeout=5000", nullptr, nullptr, nullptr);

    // Create tables (same schema as wizard_db.py)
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
    std::vector<std::string> full_args = {"python", dab_vscode_script_, cmd};
    full_args.insert(full_args.end(), args.begin(), args.end());

    try {
        // Use bridge's underlying DAB to run dab_vscode command
        // For now, use subprocess directly
        std::string command = "python \"" + dab_vscode_script_ + "\" " + cmd;
        for (const auto& a : args) {
            command += " \"" + a + "\"";
        }

        // Simple subprocess execution
        auto result = std::system(("cd /d \"" + config_.wizard_project_path + "\" && " +
                                   command + " > __dab_vscode_out.json 2>&1").c_str());

        // Read output file
        std::ifstream f(config_.wizard_project_path + "/__dab_vscode_out.json");
        if (f) {
            std::string content((std::istreambuf_iterator<char>(f)),
                                 std::istreambuf_iterator<char>());
            f.close();
            std::filesystem::remove(config_.wizard_project_path + "/__dab_vscode_out.json");
            try {
                return json::parse(content);
            } catch (...) {
                return {{"status", "ok"}, {"raw_output", content}};
            }
        }
        return {{"status", "error"}, {"msg", "No output"}};
    } catch (const std::exception& e) {
        return {{"status", "error"}, {"msg", e.what()}};
    }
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
    // Check capacity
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

    ClaudeInstance inst{
        .id = id,
        .project_path = project_path,
        .project_name = project_name,
        .state = InstanceState::Starting,
        .created_at = now,
        .last_checked = now
    };

    {
        std::lock_guard lock(instances_mutex_);
        instances_[id] = inst;
    }

    spdlog::info("Creating instance {} for {}", id, project_name);

    // Open VS Code window for the project
    auto result = runDabVscode("open_project", {project_path});
    if (result.contains("error")) {
        spdlog::error("Failed to open VS Code: {}", result.dump());
        std::lock_guard lock(instances_mutex_);
        instances_[id].state = InstanceState::Error;
        return id;
    }

    // Wait for window to appear
    std::this_thread::sleep_for(std::chrono::seconds(3));

    // Find the VS Code window
    auto find_result = runDabVscode("find_vscode", {project_name});
    auto windows = find_result.value("windows", json::array());
    if (windows.empty()) {
        windows = find_result.value("matches", json::array());
    }

    int hwnd = 0;
    if (!windows.empty()) {
        hwnd = windows[0].value("hwnd", 0);
    }

    {
        std::lock_guard lock(instances_mutex_);
        instances_[id].vscode_hwnd = hwnd;
    }

    if (hwnd == 0) {
        spdlog::warn("Could not find VS Code window for {}", project_name);
    } else {
        // Launch Claude Code in the terminal
        auto launch = runDabVscode("launch_claude", {std::to_string(hwnd)});
        spdlog::info("Claude Code launch result: {}", launch.dump().substr(0, 200));
    }

    // Wait for Claude Code to initialize
    std::this_thread::sleep_for(std::chrono::seconds(5));

    {
        std::lock_guard lock(instances_mutex_);
        if (initial_instruction.empty()) {
            instances_[id].state = InstanceState::Idle;
        } else {
            instances_[id].current_task = initial_instruction;
            instances_[id].state = InstanceState::Working;
        }
    }

    // Send initial instruction if provided
    if (!initial_instruction.empty() && hwnd != 0) {
        typeIntoTerminal(hwnd, initial_instruction);
    }

    syncToDb();
    emitStateChange(instances_[id]);

    return id;
}

bool InstanceManager::stopInstance(const std::string& instance_id) {
    std::lock_guard lock(instances_mutex_);
    auto it = instances_.find(instance_id);
    if (it == instances_.end()) return false;

    int hwnd = it->second.vscode_hwnd;
    if (hwnd != 0) {
        // Send /exit to Claude Code
        typeIntoTerminal(hwnd, "/exit");
    }

    it->second.state = InstanceState::Stopped;
    spdlog::info("Stopped instance {}", instance_id);
    emitStateChange(it->second);
    syncToDb();
    return true;
}

bool InstanceManager::sendInstruction(const std::string& instance_id,
                                       const std::string& instruction) {
    std::lock_guard lock(instances_mutex_);
    auto it = instances_.find(instance_id);
    if (it == instances_.end()) return false;

    int hwnd = it->second.vscode_hwnd;
    if (hwnd == 0) return false;

    if (typeIntoTerminal(hwnd, instruction)) {
        it->second.current_task = instruction;
        it->second.state = InstanceState::Working;
        it->second.last_checked = std::chrono::system_clock::now();
        emitStateChange(it->second);
        syncToDb();
        return true;
    }
    return false;
}

// ── Type into terminal via DAB ───────────────────────────────────────

bool InstanceManager::typeIntoTerminal(int hwnd, const std::string& text) {
    // Focus window
    bridge_->sendKeys("", hwnd, "");  // Just focus via dab
    std::this_thread::sleep_for(std::chrono::milliseconds(300));

    // Use clipboard paste for reliability
    auto clip_result = bridge_->typeText("clipboard", 0, text);  // Set clipboard
    if (!clip_result) {
        spdlog::error("Failed to set clipboard: {}", clip_result.error());
        return false;
    }

    // Ctrl+V to paste, then Enter
    bridge_->sendKeys("", hwnd, "^v");
    std::this_thread::sleep_for(std::chrono::milliseconds(200));
    bridge_->sendKeys("", hwnd, "{ENTER}");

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

    auto result = runDabVscode("find_vscode");
    auto windows = result.value("windows", json::array());
    if (windows.empty()) {
        windows = result.value("matches", json::array());
    }

    for (const auto& w : windows) {
        int hwnd = w.value("hwnd", 0);
        std::string title = w.value("title", "");

        // Check if we already track this window
        bool found = false;
        {
            std::lock_guard lock(instances_mutex_);
            for (const auto& [_, inst] : instances_) {
                if (inst.vscode_hwnd == hwnd) {
                    found = true;
                    break;
                }
            }
        }
        if (found) continue;

        // OCR the terminal to check if Claude Code is running
        auto ocr = runDabVscode("ocr_terminal", {std::to_string(hwnd)});
        std::string terminal_text = ocr.value("text", ocr.value("raw_output", ""));

        // Look for Claude Code signatures
        bool has_claude = terminal_text.find(">") != std::string::npos ||
                          terminal_text.find("claude") != std::string::npos ||
                          terminal_text.find("Claude") != std::string::npos;

        if (has_claude) {
            auto id = generateId();
            // Extract project name from title (format: "folder - Visual Studio Code")
            auto dash_pos = title.find(" - ");
            std::string name = dash_pos != std::string::npos ? title.substr(0, dash_pos) : title;

            ClaudeInstance inst{
                .id = id,
                .project_path = "",  // Unknown for discovered instances
                .project_name = name,
                .vscode_hwnd = hwnd,
                .state = inferStateFromOcr(terminal_text),
                .last_output = terminal_text,
                .created_at = std::chrono::system_clock::now(),
                .last_checked = std::chrono::system_clock::now()
            };

            {
                std::lock_guard lock(instances_mutex_);
                instances_[id] = inst;
            }

            spdlog::info("Discovered instance: {} (hwnd={}, state={})",
                         name, hwnd, instanceStateToString(inst.state));
        }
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

            // Sleep in small increments so we can stop quickly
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

    // OCR the terminal
    auto ocr = runDabVscode("ocr_terminal", {std::to_string(hwnd)});
    std::string text = ocr.value("text", ocr.value("raw_output", ""));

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

// ── State inference from OCR ─────────────────────────────────────────

InstanceState InstanceManager::inferStateFromOcr(const std::string& ocr_text) const {
    if (ocr_text.empty()) return InstanceState::Starting;

    // Get last few lines
    auto lines = std::vector<std::string>{};
    std::istringstream iss(ocr_text);
    std::string line;
    while (std::getline(iss, line)) lines.push_back(line);

    std::string last_lines;
    for (size_t i = lines.size() > 5 ? lines.size() - 5 : 0; i < lines.size(); ++i) {
        last_lines += lines[i] + "\n";
    }

    // Convert to lowercase for matching
    auto lower = last_lines;
    std::transform(lower.begin(), lower.end(), lower.begin(), ::tolower);

    // Check for idle prompt (> at end)
    if (!lines.empty()) {
        auto& last = lines.back();
        auto trimmed = last;
        while (!trimmed.empty() && (trimmed.back() == ' ' || trimmed.back() == '\r'))
            trimmed.pop_back();
        if (trimmed.ends_with(">") || trimmed.ends_with("> ")) {
            return InstanceState::Idle;
        }
    }

    // Check for permission/approval prompts
    if (lower.find("allow") != std::string::npos ||
        lower.find("deny") != std::string::npos ||
        lower.find("yes/no") != std::string::npos ||
        lower.find("do you want") != std::string::npos ||
        lower.find("permission") != std::string::npos) {
        return InstanceState::WaitingInput;
    }

    // Check for errors
    if (lower.find("error:") != std::string::npos ||
        lower.find("traceback") != std::string::npos ||
        lower.find("failed") != std::string::npos) {
        return InstanceState::Error;
    }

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
    sqlite3_bind_text(stmt, 2, target_instance_id.c_str(), -1, SQLITE_TRANSIENT);
    sqlite3_bind_int64(stmt, 3, now_ms);
    sqlite3_step(stmt);
    sqlite3_finalize(stmt);
}

json InstanceManager::getOutgoingMessages() {
    if (!db_) return json::array();

    json messages = json::array();
    const char* sql = "SELECT * FROM magichat_messages WHERE direction = 'outgoing' AND read = 0 ORDER BY timestamp ASC";
    sqlite3_stmt* stmt = nullptr;
    sqlite3_prepare_v2(db_, sql, -1, &stmt, nullptr);

    while (sqlite3_step(stmt) == SQLITE_ROW) {
        json msg;
        msg["id"] = sqlite3_column_int(stmt, 0);
        msg["content"] = reinterpret_cast<const char*>(sqlite3_column_text(stmt, 2));
        msg["target_instance_id"] = sqlite3_column_text(stmt, 3) ?
            reinterpret_cast<const char*>(sqlite3_column_text(stmt, 3)) : "";
        msg["timestamp"] = sqlite3_column_int64(stmt, 5);
        messages.push_back(msg);
    }
    sqlite3_finalize(stmt);

    // Mark as read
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

    // Check for queued tasks from the MCP server
    const char* sql = "SELECT id, instance_id, instruction FROM instance_tasks WHERE status = 'queued' ORDER BY created_at ASC";
    sqlite3_stmt* stmt = nullptr;
    sqlite3_prepare_v2(db_, sql, -1, &stmt, nullptr);

    while (sqlite3_step(stmt) == SQLITE_ROW) {
        int task_id = sqlite3_column_int(stmt, 0);
        std::string instance_id = reinterpret_cast<const char*>(sqlite3_column_text(stmt, 1));
        std::string instruction = reinterpret_cast<const char*>(sqlite3_column_text(stmt, 2));

        spdlog::info("Processing queued task {} for instance {}", task_id, instance_id);

        // Send instruction to instance
        sendInstruction(instance_id, instruction);

        // Mark task as sent
        std::string update = "UPDATE instance_tasks SET status = 'sent' WHERE id = " + std::to_string(task_id);
        sqlite3_exec(db_, update.c_str(), nullptr, nullptr, nullptr);
    }
    sqlite3_finalize(stmt);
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
        try {
            cb(instance);
        } catch (const std::exception& e) {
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
    auto result = runDabVscode("ocr_terminal", {std::to_string(hwnd)});
    return result.value("text", result.value("raw_output", ""));
}

} // namespace wizard::core
