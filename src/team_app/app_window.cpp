#include "app_window.h"
#include "app_window_followup_internal.h"
#include "app_window_restore_internal.h"
#include "terminal_control.h"  // Phase D1: needed here since app_window.h fwd-decls TerminalControl.
#include "document_view.h"        // Phase D2: needed since app_window.h fwd-decls DocumentView.
#include "team_workflow_state.h"  // Phase D3: needed since app_window.h fwd-decls TeamWorkflowState.
#include "runtime_api.h"          // Phase F2: needed since app_window.h fwd-decls runtime::Host.
#include "team_app_core_terminal.h"  // Phase F4: free helpers used by .cpp partials.
#include "console_wrapper_cleanup.h"
#include "console_snapshot_merge.h"
#include "launch_profile_utils.h"
#include "local_environment_note.h"
#include "managed_terminal_registry.h"
#include "managed_terminal_semantics.h"
#include "platform_utils.h"
#include "review_attention_utils.h"
#include "task_project_path.h"
#include "team_prompt_builder.h"
#include "team_workflow_controller.h"
#include "win_cmdline.h"

#include "darktheme.h"
#include "resources.h"

#include <shellapi.h>
#include <uxtheme.h>
#include <wininet.h>
#include <windowsx.h>
#include <richedit.h>

#include <algorithm>
#include <array>
#include <cctype>
#include <chrono>
#include <cstddef>
#include <cwctype>
#include <cstdio>
#include <cstdlib>
#include <filesystem>
#include <fstream>
#include <future>
#include <iomanip>
#include <limits>
#include <optional>
#include <random>
#include <set>
#include <sstream>
#include <string_view>
#include <thread>

#include <nlohmann/json.hpp>

#pragma comment(lib, "comctl32.lib")
#pragma comment(lib, "uxtheme.lib")
#pragma comment(lib, "shlwapi.lib")
#pragma comment(lib, "wininet.lib")

using namespace team_app;

// Phase E1: g_app promoted to external linkage so partials can write to it.
// Defined here, declared `extern` in app_window_lifecycle.cpp / app_window_input.cpp.
AppWindow* g_app = nullptr;

namespace {

using json = nlohmann::json;
using team_app::startsWith;
using team_app::endsWith;
using team_app::trimCopy;
using team_app::toLowerCopy;
using team_app::normalizeWhitespace;
using team_app::flattenTreeAgents;
using team_app::countTreeAgents;
using team_app::findTreeAgent;
using team_app::findTreeAgentMutable;
using team_app::isPrimaryWorkerId;
using team_app::isSubworkerId;
using team_app::isLeaderId;
using team_app::isEranaId;
using team_app::parentWorkerIdForSubworker;
using team_app::subworkerIdFor;
using team_app::primaryWorkerIdFromTag;
using team_app::peerLeaderId;
using team_app::baseAgentIdFromProcess;

std::string describeCurrentException() {
    try {
        auto eptr = std::current_exception();
        if (eptr) {
            std::rethrow_exception(eptr);
        }
    } catch (const std::exception& ex) {
        return ex.what();
    } catch (...) {
        return "unknown non-std exception";
    }
    return "no active exception";
}
using team_app::extractWorkerSection;
using team_app::extractSubworkerSection;
using team_app::promptIdentityForAgent;
using team_app::SessionPreview;
using team_app::buildSessionPreview;
using team_app::sessionPreviewToJson;

#ifndef CB_SETMINVISIBLE
#define CB_SETMINVISIBLE 0x1701
#endif

// sanitizeUtf8 вЂ” moved to team_types.h (Step 5c)
// AppWindow* g_app moved to file scope above (Phase E1 вЂ” external linkage for partials).
constexpr wchar_t kClassName[] = L"WizardTeamApp";
constexpr size_t kMeaningfulSupervisorProgressBytes = 200;
constexpr UINT WM_DEFERRED_STARTUP = WM_APP + 0x31;
constexpr UINT WM_DEFERRED_CONSOLE_UI_APPLY = WM_APP + 0x32;
constexpr UINT WM_DEFERRED_TERMINAL_REFRESH = WM_APP + 0x33;
// kEranaId вЂ” now in team_types.h
constexpr unsigned long long kSidebarArtFrameMs = 1400ULL;
constexpr unsigned long long kDefaultConsoleInspectTimeoutMs = 5000ULL;
constexpr std::string_view kActiveAwaitingResponseReason =
    "executing current turn; waiting on agent response";

std::string utf8PathString(const std::filesystem::path& path) {
    const std::u8string value = path.u8string();
    return std::string(value.begin(), value.end());
}

enum class StateAuditRuleId {
    VisibleStatusMismatch,
    StaleCompletionReview,
    MissingReviewerTurn,
    DuplicateRestoreLineage,
    SuspiciousWorkerCompletion,
};

struct StateAuditIssue {
    StateAuditRuleId id;
    std::string subject_id;
    std::string title;
    std::string detail;
};

std::vector<std::string> staleFailoverCandidateAgentIds(const TeamWorkflowState& wf) {
    std::vector<std::string> candidates;
    for (const auto& [agent_id, pending] : wf.pending_agent_resumes) {
        if (pending.detail.find("automatically switched this agent to Codex") != std::string::npos) {
            candidates.push_back(agent_id);
        }
    }
    return candidates;
}

std::string persistedTranscriptForAgent(const TeamWorkflowState& wf, const std::string& agent_id) {
    if (agent_id.empty()) {
        return {};
    }

    if (auto it = wf.last_completed_response.find(agent_id);
        it != wf.last_completed_response.end() && !trimCopy(it->second).empty()) {
        return it->second;
    }

    if (agent_id == "erasmus" && !trimCopy(wf.erasmus_history).empty()) {
        return wf.erasmus_history;
    }
    if (agent_id == "fenrus" && !trimCopy(wf.fenrus_history).empty()) {
        return wf.fenrus_history;
    }

    return {};
}

bool transcriptHasMeaningfulAgentOutput(const std::string& transcript) {
    std::istringstream lines(transcript);
    for (std::string line; std::getline(lines, line);) {
        line = trimCopy(line);
        if (line.empty()) {
            continue;
        }
        if (startsWith(line, "[Team App]") || startsWith(line, "[Codex]")) {
            continue;
        }
        return true;
    }
    return false;
}

std::string stateAuditRuleCode(StateAuditRuleId id) {
    switch (id) {
    case StateAuditRuleId::VisibleStatusMismatch:
        return "SA-STATUS-001";
    case StateAuditRuleId::StaleCompletionReview:
        return "SA-REVIEW-001";
    case StateAuditRuleId::MissingReviewerTurn:
        return "SA-REVIEW-002";
    case StateAuditRuleId::DuplicateRestoreLineage:
        return "SA-RESTORE-001";
    case StateAuditRuleId::SuspiciousWorkerCompletion:
        return "SA-COMPLETION-001";
    }
    return "SA-UNKNOWN";
}

// trimCopy, trimCopyW, toLowerCopy, normalizeWhitespace вЂ” now in team_types.h

std::wstring utf8ToWideLocal(const std::string& text) {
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

// displayNameForAgentId stays here (uses utf8ToWideLocal which is Win32-specific)
std::wstring displayNameForAgentId(std::string_view agent_id) {
    if (agent_id == "erasmus") {
        return L"Erasmus";
    }
    if (agent_id == "fenrus") {
        return L"Fenrus";
    }
    if (agent_id == kEranaId) {
        return L"Erana";
    }
    if (agent_id.find("worker-") == 0) {
        size_t worker_num_pos = std::string_view("worker-").size();
        size_t subworker_pos = agent_id.find("-subworker-");
        if (subworker_pos == std::string_view::npos) {
            return L"Worker " + utf8ToWideLocal(std::string(agent_id.substr(worker_num_pos)));
        }
        std::wstring worker_num = utf8ToWideLocal(std::string(agent_id.substr(worker_num_pos, subworker_pos - worker_num_pos)));
        std::wstring subworker_num = utf8ToWideLocal(std::string(agent_id.substr(subworker_pos + std::string_view("-subworker-").size())));
        return L"Subworker " + worker_num + L"." + subworker_num;
    }
    return utf8ToWideLocal(std::string(agent_id));
}

// promptIdentityForAgent, isEranaId вЂ” now in team_types.h

std::wstring shutdownStateBadge(std::string_view shutdown_state) {
    if (shutdown_state == "clean") {
        return L"[clean exit] ";
    }
    if (shutdown_state == "abrupt") {
        return L"[abrupt exit] ";
    }
    if (shutdown_state == "running") {
        return L"[running] ";
    }
    return {};
}

std::string wideToUtf8Local(const std::wstring& text) {
    if (text.empty()) {
        return {};
    }
    int len = WideCharToMultiByte(CP_UTF8, 0, text.c_str(), -1, nullptr, 0, nullptr, nullptr);
    if (len <= 0) {
        return {};
    }
    std::string buffer(static_cast<size_t>(len), '\0');
    WideCharToMultiByte(CP_UTF8, 0, text.c_str(), -1, buffer.data(), len, nullptr, nullptr);
    buffer.resize(static_cast<size_t>(std::max(len - 1, 0)));
    return buffer;
}

std::filesystem::path defaultRunArtifactRoot() {
    if (const char* env = std::getenv("WIZARD_TEAM_APP_RUN_ARTIFACT_ROOT")) {
        std::string value = trimCopy(std::string(env));
        if (!value.empty()) {
            return std::filesystem::u8path(value);
        }
    }
    if (const char* env = std::getenv("LOCALAPPDATA")) {
        std::string value = trimCopy(std::string(env));
        if (!value.empty()) {
            return std::filesystem::u8path(value) / "wizard_team_app" / "runs";
        }
    }
    std::error_code ec;
    return std::filesystem::temp_directory_path(ec) / "wizard_team_app" / "runs";
}

std::filesystem::path sharedRecentSessionIndexPath() {
    return defaultRunArtifactRoot() / "recent_sessions.json";
}

std::vector<std::filesystem::path> recentSessionDiscoveryRoots() {
    std::vector<std::filesystem::path> roots;
    roots.push_back(defaultRunArtifactRoot());
    std::error_code ec;
    if (const char* automation_prefix = std::getenv("WIZARD_TEAM_APP_AUTOMATION_PREFIX")) {
        if (!trimCopy(std::string(automation_prefix)).empty()) {
            roots.push_back(std::filesystem::temp_directory_path(ec) / "wizard_team_app_tests");
        }
    }
    roots.push_back(std::filesystem::temp_directory_path(ec) / "wizard_team_app" / "runs");

    std::vector<std::filesystem::path> unique;
    std::set<std::wstring> seen;
    for (const auto& root : roots) {
        if (root.empty()) {
            continue;
        }
        auto key = root.native();
        if (seen.insert(key).second) {
            unique.push_back(root);
        }
    }
    return unique;
}

struct ActiveTeamAppInstance {
    unsigned int pid = 0;
    unsigned long long hwnd = 0;
    unsigned long long started_at = 0;
    std::string instance_id;
    std::string session_id;
    std::string automation_prefix;
    unsigned int wrapper_parent_pid = 0;
    std::string wrapper_instance_id;
    std::filesystem::path cmd_path;
    std::filesystem::path resp_path;
    std::filesystem::path events_path;
    std::filesystem::path artifact_dir;
    std::filesystem::path run_artifact_dir;
};

struct ConsoleRuntimeLaunchResult {
    bool ok = false;
    unsigned int launched_pid = 0;
    ActiveTeamAppInstance instance;
    std::string error;
};

struct ConsoleRuntimeInspectResult {
    bool ok = false;
    bool target_running = true;
    nlohmann::json response = nlohmann::json::object();
    std::string error;
};

struct HiddenConsoleLaunchHandles {
    HANDLE process = nullptr;
    HANDLE job = nullptr;
};

struct ParsedAutomationInvokeAction {
    std::string key;
    json params = json::object();
};

std::string jsonStringValueOr(const json& payload,
                              std::string_view key,
                              const std::string& fallback = std::string());
bool jsonBoolValueOr(const json& payload,
                     std::string_view key,
                     bool fallback = false);
nlohmann::json jsonObjectValueOr(const json& payload,
                                 std::string_view key);

std::optional<ActiveTeamAppInstance> parseActiveInstance(const json& entry) {
    if (!entry.is_object()) {
        return std::nullopt;
    }
    ActiveTeamAppInstance out;
    out.pid = entry.value("pid", 0u);
    out.hwnd = entry.value("hwnd", 0ULL);
    out.started_at = entry.value("started_at", 0ULL);
    out.instance_id = jsonStringValueOr(entry, "instance_id");
    out.session_id = jsonStringValueOr(entry, "session_id");
    out.automation_prefix = jsonStringValueOr(entry, "automation_prefix");
    out.wrapper_parent_pid = entry.value("wrapper_parent_pid", 0u);
    out.wrapper_instance_id = jsonStringValueOr(entry, "wrapper_instance_id");
    out.cmd_path = std::filesystem::u8path(jsonStringValueOr(entry, "cmd_path"));
    out.resp_path = std::filesystem::u8path(jsonStringValueOr(entry, "resp_path"));
    out.events_path = std::filesystem::u8path(jsonStringValueOr(entry, "events_path"));
    out.artifact_dir = std::filesystem::u8path(jsonStringValueOr(entry, "artifact_dir"));
    out.run_artifact_dir = std::filesystem::u8path(jsonStringValueOr(entry, "run_artifact_dir"));
    if (out.pid == 0 || out.cmd_path.empty() || out.resp_path.empty()) {
        return std::nullopt;
    }
    if (!isProcessRunningPortable(out.pid)) {
        return std::nullopt;
    }
    return out;
}

std::string effectiveInstanceId(const ActiveTeamAppInstance& instance) {
    const std::string instance_id = trimCopy(instance.instance_id);
    if (!instance_id.empty()) {
        return instance_id;
    }
    return trimCopy(instance.session_id);
}

std::vector<ActiveTeamAppInstance> readActiveTeamAppInstances() {
    std::vector<ActiveTeamAppInstance> instances;
    std::ifstream input(beaconPathPortable(), std::ios::binary);
    if (!input) {
        return instances;
    }
    try {
        const json payload = json::parse(
            std::string((std::istreambuf_iterator<char>(input)),
                        std::istreambuf_iterator<char>()));
        if (!payload.is_array()) {
            return instances;
        }
        for (const auto& entry : payload) {
            if (auto parsed = parseActiveInstance(entry)) {
                instances.push_back(*parsed);
            }
        }
        std::sort(instances.begin(),
                  instances.end(),
                  [](const ActiveTeamAppInstance& lhs, const ActiveTeamAppInstance& rhs) {
                      if (lhs.started_at == rhs.started_at) {
                          return lhs.pid > rhs.pid;
                      }
                      return lhs.started_at > rhs.started_at;
                  });
    } catch (...) {
    }
    return instances;
}

json normalizeConsoleSnapshotForUi(const json& snapshot) {
    if (!snapshot.is_object()) {
        return json::object();
    }

    json normalized = json::object();
    const std::initializer_list<const char*> passthrough_keys = {
        "phase",
        "team_mode",
        "task",
        "project_scan_status",
        "project_scan_error",
        "project_summary",
        "local_environment_note",
        "session_title",
        "project_path",
        "mcp_status",
        "mcp_detail",
        "trust_status",
        "pending_trust_project",
        "network_available",
        "simple_execution_agent",
        "simple_supervisor_agent",
        "session_id",
        "default_provider",
        "active_provider_by_agent",
        "last_completed_response_by_agent",
        "default_profile",
        "fenrus_launcher_selection",
        "fenrus_launcher_follows_shared_profile",
        "open_incident_count",
        "agent_status_reason_by_agent",
        "agent_status_by_agent",
        "agent_approval_state_by_agent",
        "recent_restore_sessions",
        "restore_refs",
        "task_state",
        "health",
        "result_summary",
        "tree_agents",
        "tree_children_by_agent",
        "desired_launch_profile_by_agent",
        "session_launch_profile_by_agent",
        "selected_agent",
        "selected_terminal_id",
        "terminal_show_low_signal",
    };
    for (const char* key : passthrough_keys) {
        if (const auto it = snapshot.find(key); it != snapshot.end()) {
            normalized[key] = *it;
        }
    }
    return normalized;
}

void appendStartupTraceLine(const std::filesystem::path& run_log_path,
                            const std::string& stage) {
    try {
        std::filesystem::path effective_path = run_log_path;
        if (effective_path.empty()) {
            if (const char* run_dir = std::getenv("WIZARD_TEAM_APP_RUN_ARTIFACT_DIR");
                run_dir && *run_dir) {
                effective_path = std::filesystem::u8path(run_dir) / "startup_trace.jsonl";
            }
        }
        if (effective_path.empty()) {
            return;
        }
        std::error_code ec;
        std::filesystem::create_directories(effective_path.parent_path(), ec);
        std::ofstream output(effective_path, std::ios::binary | std::ios::app);
        if (!output) {
            return;
        }
        output << json{
            {"event", "startup_trace"},
            {"stage", stage},
            {"pid", currentProcessIdPortable()},
            {"ts", static_cast<unsigned long long>(GetTickCount64())},
        }.dump() << "\n";
    } catch (...) {
    }
}

void ensureSelfInstanceInList(std::vector<ActiveTeamAppInstance>& instances,
                              unsigned int self_pid,
                              const std::string& instance_id,
                              const std::string& session_id,
                              const std::filesystem::path& cmd_path,
                              const std::filesystem::path& resp_path) {
    auto it = std::find_if(instances.begin(),
                           instances.end(),
                           [&](const ActiveTeamAppInstance& instance) {
                               return instance.pid == self_pid;
                           });
    if (it != instances.end()) {
        if (it->instance_id.empty()) {
            it->instance_id = instance_id;
        }
        if (it->session_id.empty()) {
            it->session_id = session_id;
        }
        if (it->cmd_path.empty()) {
            it->cmd_path = cmd_path;
        }
        if (it->resp_path.empty()) {
            it->resp_path = resp_path;
        }
        return;
    }
    ActiveTeamAppInstance self;
    self.pid = self_pid;
    self.instance_id = instance_id;
    self.session_id = session_id;
    self.cmd_path = cmd_path;
    self.resp_path = resp_path;
    instances.push_back(std::move(self));
}

std::string jsonStringField(const json& payload,
                            std::initializer_list<const char*> keys) {
    for (const char* key : keys) {
        if (!payload.contains(key) || !payload[key].is_string()) {
            continue;
        }
        std::string value = trimCopy(payload[key].get<std::string>());
        if (!value.empty()) {
            return value;
        }
    }
    return {};
}

std::string jsonStringValueOr(const json& payload,
                              std::string_view key,
                              const std::string& fallback) {
    const auto it = payload.find(std::string(key));
    if (it == payload.end()) {
        return fallback;
    }
    if (it->is_string()) {
        return trimCopy(it->get<std::string>());
    }
    if (it->is_boolean()) {
        return it->get<bool>() ? "true" : "false";
    }
    if (it->is_number()) {
        return it->dump();
    }
    return fallback;
}

bool jsonBoolValueOr(const json& payload,
                     std::string_view key,
                     bool fallback) {
    const auto it = payload.find(std::string(key));
    if (it == payload.end()) {
        return fallback;
    }
    if (it->is_boolean()) {
        return it->get<bool>();
    }
    if (it->is_number_integer() || it->is_number_unsigned()) {
        return it->get<long long>() != 0;
    }
    if (it->is_string()) {
        const std::string lowered = toLowerCopy(trimCopy(it->get<std::string>()));
        if (lowered == "1" || lowered == "true" || lowered == "yes" || lowered == "on") {
            return true;
        }
        if (lowered == "0" || lowered == "false" || lowered == "no" || lowered == "off") {
            return false;
        }
    }
    return fallback;
}

nlohmann::json jsonObjectValueOr(const json& payload,
                                 std::string_view key) {
    const auto it = payload.find(std::string(key));
    if (it != payload.end() && it->is_object()) {
        return *it;
    }
    return nlohmann::json::object();
}

nlohmann::json jsonArrayValueOr(const json& payload,
                                std::string_view key) {
    const auto it = payload.find(std::string(key));
    if (it != payload.end() && it->is_array()) {
        return *it;
    }
    return nlohmann::json::array();
}

std::optional<std::string> optionalJsonStringField(const json& payload,
                                                   std::initializer_list<const char*> keys) {
    for (const char* key : keys) {
        if (!payload.contains(key) || !payload[key].is_string()) {
            continue;
        }
        return trimCopy(payload[key].get<std::string>());
    }
    return std::nullopt;
}

bool parseTeamRunModeField(const json& payload,
                           team_app::TeamRunMode& mode,
                           std::string& error_message) {
    const std::optional<std::string> raw =
        optionalJsonStringField(payload, {"team_mode", "mode"});
    if (!raw.has_value()) {
        return false;
    }
    const std::string lower = toLowerCopy(*raw);
    if (lower == "agent") {
        mode = team_app::TeamRunMode::Agent;
        return true;
    }
    if (lower == "simple") {
        mode = team_app::TeamRunMode::Simple;
        return true;
    }
    if (lower == "full") {
        mode = team_app::TeamRunMode::Full;
        return true;
    }
    error_message = "team_mode must be agent, simple, or full";
    return false;
}

bool parseLaunchPresetField(const std::string& value,
                            LaunchPreset& preset,
                            std::string& error_message) {
    const std::string lower = toLowerCopy(trimCopy(value));
    if (lower == "claude-code" || lower == "claude" || lower == "claudecode") {
        preset = LaunchPreset::ClaudeCode;
        return true;
    }
    if (lower == "codex") {
        preset = LaunchPreset::Codex;
        return true;
    }
    if (lower == "claude-legacy" || lower == "claudelegacy") {
        preset = LaunchPreset::ClaudeLegacy;
        return true;
    }
    if (lower == "custom-legacy" || lower == "customlegacy" || lower == "custom") {
        preset = LaunchPreset::CustomLegacy;
        return true;
    }
    if (lower == "gemini") {
        preset = LaunchPreset::Gemini;
        return true;
    }
    error_message =
        "launcher preset must be one of claude-code, codex, claude-legacy, custom-legacy, or gemini";
    return false;
}

std::optional<unsigned int> jsonUIntField(const json& payload,
                                          std::initializer_list<const char*> keys) {
    for (const char* key : keys) {
        if (!payload.contains(key)) {
            continue;
        }
        const auto& value = payload[key];
        if (value.is_number_unsigned()) {
            const auto raw = value.get<unsigned long long>();
            if (raw > 0 && raw <= std::numeric_limits<unsigned int>::max()) {
                return static_cast<unsigned int>(raw);
            }
            continue;
        }
        if (value.is_number_integer()) {
            const auto raw = value.get<long long>();
            if (raw > 0 &&
                raw <= static_cast<long long>(std::numeric_limits<unsigned int>::max())) {
                return static_cast<unsigned int>(raw);
            }
            continue;
        }
        if (value.is_string()) {
            try {
                unsigned long long parsed =
                    std::stoull(trimCopy(value.get<std::string>()));
                if (parsed > 0 &&
                    parsed <= std::numeric_limits<unsigned int>::max()) {
                    return static_cast<unsigned int>(parsed);
                }
            } catch (...) {
            }
        }
    }
    return std::nullopt;
}

std::string jsonStringOrCommandArgs(const json& payload, const char* key) {
    auto it = payload.find(key);
    if (it == payload.end()) {
        return {};
    }
    if (it->is_string()) {
        return trimCopy(it->get<std::string>());
    }
    if (!it->is_array()) {
        return {};
    }
    std::vector<std::string> parts;
    parts.reserve(it->size());
    for (const auto& item : *it) {
        if (!item.is_string()) {
            continue;
        }
        const std::string value = trimCopy(item.get<std::string>());
        if (!value.empty()) {
            parts.push_back(value);
        }
    }
    return team_app::joinWindowsCommandArgsForCreateProcess(parts);
}

std::string stripCommandTokenDecorations(std::string value) {
    value = trimCopy(std::move(value));
    while (!value.empty() &&
           (value.front() == '`' || value.front() == '\'' || value.front() == '"' ||
            value.front() == '<')) {
        value.erase(value.begin());
        value = trimCopy(std::move(value));
    }
    while (!value.empty() &&
           (value.back() == '`' || value.back() == '\'' || value.back() == '"' ||
            value.back() == '>' || value.back() == '.' || value.back() == ';' ||
            value.back() == ',')) {
        value.pop_back();
        value = trimCopy(std::move(value));
    }
    return value;
}

std::string extractCommandOptionValue(const std::string& text, std::string_view option) {
    const std::string opt(option);
    const std::size_t pos = text.find(opt);
    if (pos == std::string::npos) {
        return {};
    }
    std::size_t i = pos + opt.size();
    while (i < text.size() && std::isspace(static_cast<unsigned char>(text[i])) != 0) {
        ++i;
    }
    if (i >= text.size()) {
        return {};
    }
    char quote = 0;
    if (text[i] == '"' || text[i] == '\'' || text[i] == '`') {
        quote = text[i++];
    }
    std::size_t end = i;
    while (end < text.size()) {
        const char ch = text[end];
        if (quote != 0) {
            if (ch == quote) {
                break;
            }
        } else if (std::isspace(static_cast<unsigned char>(ch)) != 0 ||
                   ch == '`' || ch == ';' || ch == ',') {
            break;
        }
        ++end;
    }
    return stripCommandTokenDecorations(text.substr(i, end - i));
}

std::optional<int> extractCommandOptionInt(const std::string& text,
                                           std::string_view option) {
    const std::string value = extractCommandOptionValue(text, option);
    if (value.empty()) {
        return std::nullopt;
    }
    try {
        return std::stoi(value);
    } catch (...) {
        return std::nullopt;
    }
}

std::optional<std::filesystem::path> extractWorkOnlyInPath(const std::string& task) {
    constexpr std::string_view marker = "Work only in:";
    const std::size_t pos = task.find(marker);
    if (pos == std::string::npos) {
        return std::nullopt;
    }
    std::size_t begin = pos + marker.size();
    std::size_t end = task.find_first_of("\r\n", begin);
    std::string value = stripCommandTokenDecorations(
        task.substr(begin, end == std::string::npos ? std::string::npos : end - begin));
    if (value.empty()) {
        return std::nullopt;
    }
    return std::filesystem::u8path(value);
}

unsigned long envDelayMs(const char* name) {
    if (!name) {
        return 0;
    }
    const char* raw = std::getenv(name);
    if (!raw) {
        return 0;
    }
    try {
        const unsigned long parsed = std::stoul(trimCopy(std::string(raw)));
        return parsed;
    } catch (...) {
        return 0;
    }
}

std::string envString(const char* name) {
    if (!name) {
        return {};
    }
    const char* raw = std::getenv(name);
    if (!raw) {
        return {};
    }
    return trimCopy(std::string(raw));
}

bool envFlagEnabled(const char* name, bool default_value = true) {
    const std::string value = toLowerCopy(envString(name));
    if (value.empty()) {
        return default_value;
    }
    if (value == "0" || value == "false" || value == "off" || value == "no") {
        return false;
    }
    if (value == "1" || value == "true" || value == "on" || value == "yes") {
        return true;
    }
    return default_value;
}

std::filesystem::path envPath(const char* name) {
    const std::string value = envString(name);
    if (value.empty()) {
        return {};
    }
    return std::filesystem::u8path(value);
}

std::wstring quoteForPowerShellSingleQuoted(std::wstring value) {
    size_t pos = 0;
    while ((pos = value.find(L'\'', pos)) != std::wstring::npos) {
        value.insert(pos, 1, L'\'');
        pos += 2;
    }
    return value;
}

bool terminateProcessByPid(unsigned int pid, DWORD timeout_ms) {
    if (pid == 0) {
        return true;
    }
    HANDLE process = OpenProcess(PROCESS_TERMINATE | SYNCHRONIZE, FALSE, pid);
    if (!process) {
        return !isProcessRunningPortable(pid);
    }
    TerminateProcess(process, 0);
    WaitForSingleObject(process, timeout_ms);
    CloseHandle(process);
    return !isProcessRunningPortable(pid);
}

bool configureKillOnCloseJob(HANDLE job, std::string& error) {
    if (!job) {
        error = "failed to create job object";
        return false;
    }
    JOBOBJECT_EXTENDED_LIMIT_INFORMATION info{};
    info.BasicLimitInformation.LimitFlags = JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE;
    if (!SetInformationJobObject(job,
                                 JobObjectExtendedLimitInformation,
                                 &info,
                                 sizeof(info))) {
        error = "failed to configure kill-on-close job, win32=" +
                std::to_string(static_cast<unsigned long>(GetLastError()));
        return false;
    }
    return true;
}

void closeHiddenConsoleLaunchHandles(HiddenConsoleLaunchHandles& handles) {
    if (handles.process) {
        CloseHandle(handles.process);
        handles.process = nullptr;
    }
    if (handles.job) {
        CloseHandle(handles.job);
        handles.job = nullptr;
    }
}

bool parseAutomationInvokeAction(const std::string& action,
                                 ParsedAutomationInvokeAction& parsed,
                                 std::string& error) {
    const std::string raw = trimCopy(action);
    if (raw.empty()) {
        error = "missing action";
        return false;
    }

    parsed.params = json::object();
    const auto separator = raw.find(':');
    if (separator == std::string::npos) {
        parsed.key = toLowerCopy(raw);
        return true;
    }

    parsed.key = toLowerCopy(trimCopy(raw.substr(0, separator)));
    std::string payload_text = trimCopy(raw.substr(separator + 1));
    if (payload_text.empty()) {
        return true;
    }

    if (!payload_text.empty() && payload_text.front() == '{') {
        try {
            parsed.params = json::parse(payload_text);
            if (!parsed.params.is_object()) {
                error = "action payload must be a JSON object";
                return false;
            }
            return true;
        } catch (const std::exception& ex) {
            error = std::string("invalid action payload: ") + ex.what();
            return false;
        }
    }

    parsed.params["value"] = payload_text;
    return true;
}

std::optional<ActiveTeamAppInstance> resolveTargetInstance(
    const std::vector<ActiveTeamAppInstance>& instances,
    unsigned int self_pid,
    const json& payload,
    std::string& error) {
    if (instances.empty()) {
        error = "no active Team App instances found";
        return std::nullopt;
    }

    if (std::optional<unsigned int> target_pid = jsonUIntField(
            payload, {"pid", "target_pid"})) {
        auto it = std::find_if(instances.begin(),
                               instances.end(),
                               [&](const ActiveTeamAppInstance& instance) {
                                   return instance.pid == *target_pid;
                               });
        if (it != instances.end()) {
            return *it;
        }
        error = "target pid not found";
        return std::nullopt;
    }

    const std::string instance_id = jsonStringField(
        payload,
        {"instance_id", "target_instance_id"});
    if (!instance_id.empty()) {
        auto it = std::find_if(instances.begin(),
                               instances.end(),
                               [&](const ActiveTeamAppInstance& instance) {
                                   return effectiveInstanceId(instance) == instance_id ||
                                          instance.session_id == instance_id;
                               });
        if (it != instances.end()) {
            return *it;
        }
        error = "target instance_id not found";
        return std::nullopt;
    }

    const std::string session_id = jsonStringField(
        payload,
        {"session_id", "target_session_id"});
    if (!session_id.empty()) {
        auto it = std::find_if(instances.begin(),
                               instances.end(),
                               [&](const ActiveTeamAppInstance& instance) {
                                   return instance.session_id == session_id;
                               });
        if (it != instances.end()) {
            return *it;
        }
        error = "target session_id not found";
        return std::nullopt;
    }

    std::string target_hint = toLowerCopy(jsonStringField(payload, {"target"}));
    if (target_hint == "latest") {
        return instances.front();
    }

    if (target_hint.empty() || target_hint == "self" || target_hint == "current") {
        auto it = std::find_if(instances.begin(),
                               instances.end(),
                               [&](const ActiveTeamAppInstance& instance) {
                                   return instance.pid == self_pid;
                               });
        if (it != instances.end()) {
            return *it;
        }
    }

    if (payload.contains("index") && payload["index"].is_number_integer()) {
        const long long index = payload["index"].get<long long>();
        if (index >= 0 && static_cast<size_t>(index) < instances.size()) {
            return instances[static_cast<size_t>(index)];
        }
        error = "target index out of range";
        return std::nullopt;
    }

    return instances.front();
}

long long maxResponseSeq(const std::filesystem::path& response_path) {
    long long max_seq = 0;
    std::ifstream input(response_path, std::ios::binary);
    if (!input) {
        return max_seq;
    }
    std::string line;
    while (std::getline(input, line)) {
        if (line.empty()) {
            continue;
        }
        try {
            const json payload = json::parse(line);
            max_seq = std::max(max_seq, payload.value("seq", 0LL));
        } catch (...) {
        }
    }
    return max_seq;
}

long long maxCommandSeq(const std::filesystem::path& command_path) {
    std::ifstream input(command_path, std::ios::binary);
    if (!input) {
        return 0;
    }
    try {
        const json payload = json::parse(
            std::string((std::istreambuf_iterator<char>(input)),
                        std::istreambuf_iterator<char>()));
        return payload.value("seq", 0LL);
    } catch (...) {
        return 0;
    }
}

bool writeCommandAtomically(const std::filesystem::path& command_path,
                            const json& payload,
                            std::string& error) {
    std::error_code ec;
    std::filesystem::create_directories(command_path.parent_path(), ec);

    std::filesystem::path tmp = command_path;
    tmp += ".tmp";
    for (int attempt = 0; attempt < 20; ++attempt) {
        std::ofstream out(tmp, std::ios::binary | std::ios::trunc);
        if (!out) {
            Sleep(25);
            continue;
        }
        out << payload.dump();
        if (out.good()) {
            break;
        }
        out.close();
        std::filesystem::remove(tmp, ec);
        Sleep(25);
        if (attempt == 19) {
            error = "failed to write temp command file";
            return false;
        }
    }
    if (!std::filesystem::exists(tmp, ec)) {
        if (error.empty()) {
            error = "failed to write temp command file";
        }
        return false;
    }

    for (int attempt = 0; attempt < 40; ++attempt) {
        ec.clear();
        std::filesystem::rename(tmp, command_path, ec);
        if (!ec) {
            return true;
        }
        Sleep(25);
    }

    error = "failed to publish command file";
    std::filesystem::remove(tmp, ec);
    return false;
}

bool waitForResponseSeq(const std::filesystem::path& response_path,
                        long long seq,
                        DWORD timeout_ms,
                        json& out,
                        std::string& error) {
    const unsigned long long deadline = GetTickCount64() + timeout_ms;
    while (GetTickCount64() < deadline) {
        std::ifstream input(response_path, std::ios::binary);
        if (input) {
            std::string line;
            while (std::getline(input, line)) {
                if (line.empty()) {
                    continue;
                }
                try {
                    const json payload = json::parse(line);
                    if (payload.value("seq", -1LL) == seq) {
                        out = payload;
                        return true;
                    }
                } catch (...) {
                }
            }
        }
        Sleep(40);
    }

    error = "timed out waiting for target instance response";
    return false;
}

bool sendAutomationCommandToInstance(const ActiveTeamAppInstance& instance,
                                     const json& command_without_seq,
                                     DWORD timeout_ms,
                                     json& response,
                                     std::string& error) {
    static std::mutex automation_command_registry_mutex;
    static std::map<std::string, std::weak_ptr<std::mutex>> automation_command_mutex_by_instance;
    const auto pathKey = [](const std::filesystem::path& path) {
        const std::u8string value = path.u8string();
        return std::string(value.begin(), value.end());
    };
    const std::string cmd_key = pathKey(instance.cmd_path);
    const std::string resp_key = pathKey(instance.resp_path);
    const std::string lock_key = cmd_key + "|" + resp_key;
    std::shared_ptr<std::mutex> instance_mutex;
    {
        std::lock_guard<std::mutex> registry_lock(automation_command_registry_mutex);
        instance_mutex = automation_command_mutex_by_instance[lock_key].lock();
        if (!instance_mutex) {
            instance_mutex = std::make_shared<std::mutex>();
            automation_command_mutex_by_instance[lock_key] = instance_mutex;
        }
    }
    std::lock_guard<std::mutex> lock(*instance_mutex);
    const long long next_seq =
        std::max(maxResponseSeq(instance.resp_path), maxCommandSeq(instance.cmd_path)) + 1LL;
    json command = command_without_seq;
    command["seq"] = next_seq;
    if (!writeCommandAtomically(instance.cmd_path, command, error)) {
        return false;
    }
    return waitForResponseSeq(instance.resp_path, next_seq, timeout_ms, response, error);
}

bool launchTeamAppInstanceProcess(const std::filesystem::path& executable_path,
                                  const std::filesystem::path& restore_path,
                                  const std::string& startup_task,
                                  const std::string& startup_follow_up,
                                  const std::string& startup_follow_up_agent,
                                  unsigned int* launched_pid,
                                  std::string& error) {
    if (executable_path.empty()) {
        error = "unable to resolve Team App executable path";
        return false;
    }

    std::vector<std::string> args;
    args.push_back(wideToUtf8Local(executable_path.wstring()));
    if (!restore_path.empty()) {
        args.push_back("--restore-run");
        args.push_back(wideToUtf8Local(restore_path.wstring()));
    }
    if (!trimCopy(startup_task).empty()) {
        args.push_back("--startup-task");
        args.push_back(startup_task);
    }
    if (!trimCopy(startup_follow_up).empty()) {
        args.push_back("--startup-follow-up");
        args.push_back(startup_follow_up);
    }
    if (!trimCopy(startup_follow_up_agent).empty()) {
        args.push_back("--startup-follow-up-agent");
        args.push_back(startup_follow_up_agent);
    }

    std::wstring command_line =
        utf8ToWideLocal(team_app::joinWindowsCommandArgsForCreateProcess(args));
    std::vector<wchar_t> mutable_cmd(command_line.begin(), command_line.end());
    mutable_cmd.push_back(L'\0');

    STARTUPINFOW si{};
    si.cb = sizeof(si);
    PROCESS_INFORMATION pi{};
    if (!CreateProcessW(nullptr,
                        mutable_cmd.data(),
                        nullptr,
                        nullptr,
                        FALSE,
                        0,
                        nullptr,
                        nullptr,
                        &si,
                        &pi)) {
        error = "failed to launch Team App process, win32=" +
                std::to_string(static_cast<unsigned long>(GetLastError()));
        return false;
    }

    if (launched_pid) {
        *launched_pid = static_cast<unsigned int>(pi.dwProcessId);
    }
    CloseHandle(pi.hThread);
    CloseHandle(pi.hProcess);
    return true;
}

bool launchHiddenTeamAppInstanceProcess(const std::filesystem::path& executable_path,
                                        const std::filesystem::path& restore_path,
                                        const std::string& startup_task,
                                        const std::string& startup_follow_up,
                                        const std::string& startup_follow_up_agent,
                                        const std::string& automation_prefix,
                                        const std::string& wrapper_instance_id,
                                        unsigned int wrapper_parent_pid,
                                        const std::filesystem::path& artifact_dir,
                                        const std::filesystem::path& run_artifact_dir,
                                        const std::filesystem::path& run_artifact_root,
                                        HiddenConsoleLaunchHandles* launch_handles,
                                        unsigned int* launched_pid,
                                        std::string& error) {
    static std::mutex launch_env_mutex;
    if (executable_path.empty()) {
        error = "unable to resolve Team App executable path";
        return false;
    }

    if (const unsigned long delay_ms =
            envDelayMs("WIZARD_TEAM_APP_GUI_WRAPPER_CHILD_DELAY_MS");
        delay_ms > 0) {
        Sleep(delay_ms);
    }

    std::vector<std::string> args;
    args.push_back(wideToUtf8Local(executable_path.wstring()));
    if (!restore_path.empty()) {
        args.push_back("--restore-run");
        args.push_back(wideToUtf8Local(restore_path.wstring()));
    }
    if (!trimCopy(startup_task).empty()) {
        args.push_back("--startup-task");
        args.push_back(startup_task);
    }
    if (!trimCopy(startup_follow_up).empty()) {
        args.push_back("--startup-follow-up");
        args.push_back(startup_follow_up);
    }
    if (!trimCopy(startup_follow_up_agent).empty()) {
        args.push_back("--startup-follow-up-agent");
        args.push_back(startup_follow_up_agent);
    }

    std::wstring command_line =
        utf8ToWideLocal(team_app::joinWindowsCommandArgsForCreateProcess(args));
    std::vector<wchar_t> mutable_cmd(command_line.begin(), command_line.end());
    mutable_cmd.push_back(L'\0');

    std::map<std::wstring, std::wstring> env_overrides;
    const std::string child_prefix = trimCopy(automation_prefix).empty()
        ? std::string("_auto_gui_wrapper_console")
        : trimCopy(automation_prefix) + "_console";
    const std::filesystem::path child_dir_name =
        std::filesystem::u8path("wrapper_console_" +
                                std::to_string(wrapper_parent_pid));
    env_overrides.emplace(L"WIZARD_TEAM_APP_AUTOMATION_PREFIX", utf8ToWideLocal(child_prefix));
    if (!artifact_dir.empty()) {
        env_overrides.emplace(
            L"WIZARD_TEAM_APP_TEMP_DIR",
            (artifact_dir.parent_path().parent_path() / child_dir_name / "transient").wstring());
    }
    if (!run_artifact_dir.empty()) {
        env_overrides.emplace(
            L"WIZARD_TEAM_APP_RUN_ARTIFACT_DIR",
            (run_artifact_dir.parent_path().parent_path() / child_dir_name / "runs").wstring());
    }
    if (!run_artifact_root.empty()) {
        env_overrides.emplace(
            L"WIZARD_TEAM_APP_RUN_ARTIFACT_ROOT",
            run_artifact_root.wstring());
    }
    env_overrides.emplace(L"WIZARD_TEAM_APP_GUI_WRAPPER_CHILD", L"1");
    env_overrides.emplace(L"WIZARD_TEAM_APP_GUI_WRAPPER_PARENT_PID",
                          std::to_wstring(wrapper_parent_pid));
    env_overrides.emplace(L"WIZARD_TEAM_APP_GUI_WRAPPER_INSTANCE_ID",
                          utf8ToWideLocal(wrapper_instance_id));
    STARTUPINFOW si{};
    si.cb = sizeof(si);
    si.dwFlags = STARTF_USESHOWWINDOW;
    si.wShowWindow = SW_HIDE;
    PROCESS_INFORMATION pi{};
    BOOL created = FALSE;
    {
        std::lock_guard<std::mutex> lock(launch_env_mutex);
        std::map<std::wstring, std::optional<std::wstring>> previous_env_values;
        for (const auto& [key, value] : env_overrides) {
            DWORD len = GetEnvironmentVariableW(key.c_str(), nullptr, 0);
            if (len > 0) {
                std::wstring existing(static_cast<size_t>(len), L'\0');
                GetEnvironmentVariableW(key.c_str(), existing.data(), len);
                existing.resize(existing.find(L'\0'));
                previous_env_values.emplace(key, existing);
            } else {
                previous_env_values.emplace(key, std::nullopt);
            }
            SetEnvironmentVariableW(key.c_str(), value.c_str());
        }

        created = CreateProcessW(nullptr,
                                 mutable_cmd.data(),
                                 nullptr,
                                 nullptr,
                                 FALSE,
                                 CREATE_NEW_PROCESS_GROUP | DETACHED_PROCESS | CREATE_NO_WINDOW,
                                 nullptr,
                                 nullptr,
                                 &si,
                                 &pi);
        for (const auto& [key, value] : previous_env_values) {
            SetEnvironmentVariableW(key.c_str(), value ? value->c_str() : nullptr);
        }
    }
    if (!created) {
        error = "failed to launch hidden Team App console process, win32=" +
                std::to_string(static_cast<unsigned long>(GetLastError()));
        return false;
    }

    HANDLE job = CreateJobObjectW(nullptr, nullptr);
    if (!configureKillOnCloseJob(job, error)) {
        TerminateProcess(pi.hProcess, 0);
        WaitForSingleObject(pi.hProcess, 1000);
        CloseHandle(pi.hThread);
        CloseHandle(pi.hProcess);
        if (job) {
            CloseHandle(job);
        }
        return false;
    }
    if (!AssignProcessToJobObject(job, pi.hProcess)) {
        error = "failed to assign hidden console to job object, win32=" +
                std::to_string(static_cast<unsigned long>(GetLastError()));
        TerminateProcess(pi.hProcess, 0);
        WaitForSingleObject(pi.hProcess, 1000);
        CloseHandle(pi.hThread);
        CloseHandle(pi.hProcess);
        CloseHandle(job);
        return false;
    }

    if (launched_pid) {
        *launched_pid = static_cast<unsigned int>(pi.dwProcessId);
    }
    CloseHandle(pi.hThread);
    if (launch_handles) {
        launch_handles->process = pi.hProcess;
        launch_handles->job = job;
    } else {
        CloseHandle(pi.hProcess);
        CloseHandle(job);
    }
    return true;
}

ConsoleRuntimeLaunchResult launchAndAttachHiddenConsoleRuntime(
    const std::filesystem::path& executable_path,
    const std::filesystem::path& restore_path,
    const std::string& startup_task,
    const std::string& startup_follow_up,
    const std::string& startup_follow_up_agent,
    const std::string& automation_prefix,
    const std::string& wrapper_instance_id,
    unsigned int wrapper_parent_pid,
    const std::filesystem::path& artifact_dir,
    const std::filesystem::path& run_artifact_dir,
    const std::filesystem::path& run_artifact_root,
    HiddenConsoleLaunchHandles* launch_handles,
    unsigned long timeout_ms) {
    ConsoleRuntimeLaunchResult result;
    if (!launchHiddenTeamAppInstanceProcess(executable_path,
                                            restore_path,
                                            startup_task,
                                            startup_follow_up,
                                            startup_follow_up_agent,
                                            automation_prefix,
                                            wrapper_instance_id,
                                            wrapper_parent_pid,
                                            artifact_dir,
                                            run_artifact_dir,
                                            run_artifact_root,
                                            launch_handles,
                                            &result.launched_pid,
                                            result.error)) {
        return result;
    }

    const unsigned long long deadline = GetTickCount64() + timeout_ms;
    while (GetTickCount64() < deadline) {
        for (const auto& instance : readActiveTeamAppInstances()) {
            if (instance.pid != result.launched_pid) {
                continue;
            }
            result.instance = instance;
            result.ok = true;
            return result;
        }
        if (result.launched_pid != 0 && !isProcessRunningPortable(result.launched_pid)) {
            result.error = "hidden console runtime exited before publishing automation endpoints";
            return result;
        }
        Sleep(50);
    }

    result.error = "timed out waiting for the console runtime to publish automation endpoints";
    return result;
}

Phase phaseFromLabel(std::string value) {
    value = toLowerCopy(trimCopy(std::move(value)));
    if (value == "planning") {
        return Phase::Planning;
    }
    if (value == "execution") {
        return Phase::Execution;
    }
    if (value == "synthesis") {
        return Phase::Synthesis;
    }
    if (value == "validation") {
        return Phase::Validation;
    }
    if (value == "complete") {
        return Phase::Complete;
    }
    return Phase::Idle;
}

ChatLine chatLineFromAutomationJson(const json& payload) {
    ChatLine line;
    const std::string sender = jsonStringValueOr(payload, "sender");
    const std::string text = jsonStringValueOr(payload, "text");
    line.sender = utf8ToWideLocal(sender);
    line.text = utf8ToWideLocal(text);
    line.plan_related = jsonBoolValueOr(payload, "plan_related", false);

    const std::string lower = toLowerCopy(trimCopy(sender));
    if (lower == "erasmus") {
        line.color = kErasmusColor;
    } else if (lower == "fenrus") {
        line.color = kFenrusColor;
    } else if (lower == "erana") {
        line.color = kEranaColor;
    } else if (lower == "system") {
        line.color = kDimText;
    } else if (lower == "user") {
        line.color = kUserColor;
    } else if (startsWith(lower, "worker") || startsWith(lower, "subworker")) {
        line.color = kWorkerColor;
    } else {
        line.color = kTextColor;
    }
    return line;
}

TreeAgent treeAgentFromAutomationJson(const json& payload) {
    TreeAgent agent;
    agent.id = jsonStringValueOr(payload, "id");
    agent.label = utf8ToWideLocal(jsonStringValueOr(payload, "label"));
    agent.role = jsonStringValueOr(payload, "role");
    agent.status = jsonStringValueOr(payload, "status");
    if (const auto it = payload.find("children");
        it != payload.end() && it->is_array()) {
        for (const auto& child : *it) {
            agent.children.push_back(treeAgentFromAutomationJson(child));
        }
    }
    return agent;
}

json treeAgentToAutomationJson(const TreeAgent& agent) {
    json payload = {
        {"id", agent.id},
        {"label", wideToUtf8Local(agent.label)},
        {"role", agent.role},
        {"status", agent.status},
        {"children", json::array()},
    };
    for (const auto& child : agent.children) {
        payload["children"].push_back(treeAgentToAutomationJson(child));
    }
    return payload;
}

void appendTreeChildrenByAgent(const TreeAgent& agent, json& children_by_agent) {
    json child_ids = json::array();
    for (const auto& child : agent.children) {
        child_ids.push_back(child.id);
        appendTreeChildrenByAgent(child, children_by_agent);
    }
    children_by_agent[agent.id] = std::move(child_ids);
}

std::string roleForAgentId(std::string_view agent_id) {
    if (agent_id == "erasmus" || agent_id == "fenrus") {
        return "leader";
    }
    if (agent_id == kEranaId) {
        return "overseer";
    }
    if (agent_id.find("-subworker-") != std::string_view::npos) {
        return "subworker";
    }
    if (agent_id.find("worker-") == 0) {
        return "worker";
    }
    return "agent";
}

TreeAgent buildTreeAgentFromSnapshotMaps(
    const std::string& agent_id,
    const std::map<std::string, std::vector<std::string>>& children_by_agent,
    const std::map<std::string, std::string>& status_by_agent) {
    TreeAgent agent;
    agent.id = agent_id;
    agent.label = displayNameForAgentId(agent_id);
    agent.role = roleForAgentId(agent_id);
    if (const auto it = status_by_agent.find(agent_id); it != status_by_agent.end()) {
        agent.status = it->second;
    }
    if (const auto it = children_by_agent.find(agent_id); it != children_by_agent.end()) {
        for (const auto& child_id : it->second) {
            agent.children.push_back(
                buildTreeAgentFromSnapshotMaps(child_id, children_by_agent, status_by_agent));
        }
    }
    return agent;
}

RecentRestoreEntry recentRestoreEntryFromAutomationJson(const json& payload) {
    RecentRestoreEntry entry;
    entry.state_path = std::filesystem::u8path(jsonStringValueOr(payload, "state_path"));
    entry.run_dir = std::filesystem::u8path(jsonStringValueOr(payload, "run_dir"));
    entry.session_id = jsonStringValueOr(payload, "session_id");
    entry.session_title = jsonStringValueOr(payload, "session_title");
    entry.task_excerpt = jsonStringValueOr(payload, "task_excerpt");
    entry.phase = jsonStringValueOr(payload, "phase");
    entry.saved_at = jsonStringValueOr(payload, "saved_at");
    entry.project_path = jsonStringValueOr(payload, "project_path");
    entry.session_pid = payload.value("session_pid", 0u);
    entry.shutdown_state = jsonStringValueOr(payload, "shutdown_state");
    return entry;
}

// startsWith, endsWith (string_view) вЂ” now in team_types.h

bool startsWith(const std::wstring& text, const wchar_t* prefix) {
    size_t prefix_len = wcslen(prefix);
    return text.size() >= prefix_len && text.compare(0, prefix_len, prefix) == 0;
}

bool looksLikeRecoverableCodexExecArgvBug(std::string_view detail) {
    return team_app::shouldAutoRetryRecoverableCliExecFailure(detail);
}

struct FontSearchState {
    const wchar_t* target = L"";
    bool found = false;
};

int CALLBACK enumFontFamilyProc(const LOGFONTW* logfont, const TEXTMETRICW*, DWORD, LPARAM lparam) {
    auto* state = reinterpret_cast<FontSearchState*>(lparam);
    if (!state || !state->target) {
        return 0;
    }
    if (_wcsicmp(logfont->lfFaceName, state->target) == 0) {
        state->found = true;
        return 0;
    }
    return 1;
}

bool fontFaceAvailable(const wchar_t* face_name) {
    if (!face_name || !*face_name) {
        return false;
    }
    HDC hdc = GetDC(nullptr);
    if (!hdc) {
        return false;
    }

    LOGFONTW logfont{};
    logfont.lfCharSet = DEFAULT_CHARSET;
    lstrcpynW(logfont.lfFaceName, face_name, LF_FACESIZE);

    FontSearchState state{ face_name, false };
    EnumFontFamiliesExW(hdc, &logfont, enumFontFamilyProc, reinterpret_cast<LPARAM>(&state), 0);
    ReleaseDC(nullptr, hdc);
    return state.found;
}

std::wstring preferredMonospaceFace() {
    for (const wchar_t* candidate : { L"Cascadia Mono", L"Consolas", L"Lucida Console" }) {
        if (fontFaceAvailable(candidate)) {
            return candidate;
        }
    }
    return L"Consolas";
}

void drawFrame(HDC hdc, const RECT& rc, COLORREF fill, COLORREF border) {
    HBRUSH fill_br = CreateSolidBrush(fill);
    FillRect(hdc, &rc, fill_br);
    DeleteObject(fill_br);
    HBRUSH border_br = CreateSolidBrush(border);
    FrameRect(hdc, &rc, border_br);
    DeleteObject(border_br);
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

void enableDarkChrome(HWND hwnd, const wchar_t* theme = nullptr) {
    if (!hwnd) {
        return;
    }
    AllowDarkModeForWindow(hwnd);
    if (theme) {
        SetWindowTheme(hwnd, theme, nullptr);
    }
}

void enableDarkEditChrome(HWND hwnd) {
    if (!hwnd) {
        return;
    }
    enableDarkChrome(hwnd, L"");
    SetWindowTheme(hwnd, L"", L"");
}

void repaintEditChrome(HWND hwnd) {
    if (!hwnd) {
        return;
    }
    RedrawWindow(hwnd, nullptr, nullptr, RDW_INVALIDATE | RDW_NOERASE | RDW_FRAME);
    if (HWND parent = GetParent(hwnd)) {
        InvalidateRect(parent, nullptr, FALSE);
    }
}

void configureDropDownListCombo(HWND hwnd) {
    if (!hwnd) {
        return;
    }
    HDC hdc = GetDC(hwnd);
    HFONT font = reinterpret_cast<HFONT>(SendMessageW(hwnd, WM_GETFONT, 0, 0));
    HFONT old_font = nullptr;
    TEXTMETRICW tm{};
    if (hdc && font) {
        old_font = static_cast<HFONT>(SelectObject(hdc, font));
    }
    if (hdc) {
        GetTextMetricsW(hdc, &tm);
        if (old_font) {
            SelectObject(hdc, old_font);
        }
        ReleaseDC(hwnd, hdc);
    }
    int item_height = std::max<int>(tm.tmHeight + 10, 24);
    SendMessageW(hwnd, CB_SETITEMHEIGHT, static_cast<WPARAM>(-1), item_height);
    SendMessageW(hwnd, CB_SETITEMHEIGHT, 0, item_height);
    int count = ComboBox_GetCount(hwnd);
    if (count > 0) {
        SendMessageW(hwnd, CB_SETMINVISIBLE, static_cast<WPARAM>(count), 0);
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

std::wstring comboItemText(HWND hwnd, UINT item_id) {
    if (!hwnd) {
        return {};
    }
    if (item_id == static_cast<UINT>(-1)) {
        int current = ComboBox_GetCurSel(hwnd);
        if (current < 0) {
            int text_len = GetWindowTextLengthW(hwnd);
            if (text_len <= 0) {
                return {};
            }
            std::wstring current_text(static_cast<size_t>(text_len + 1), L'\0');
            int written = GetWindowTextW(hwnd, current_text.data(), text_len + 1);
            current_text.resize(static_cast<size_t>(std::max(written, 0)));
            return current_text;
        }
        item_id = static_cast<UINT>(current);
    }
    int len = ComboBox_GetLBTextLen(hwnd, static_cast<int>(item_id));
    if (len <= 0) {
        return {};
    }
    std::wstring text(static_cast<size_t>(len + 1), L'\0');
    int written = ComboBox_GetLBText(hwnd, static_cast<int>(item_id), text.data());
    text.resize(static_cast<size_t>(std::max(written, 0)));
    return text;
}

void drawOwnerCombo(const DRAWITEMSTRUCT* dis) {
    if (!dis || dis->CtlType != ODT_COMBOBOX || !dis->hDC) {
        return;
    }

    RECT rc = dis->rcItem;
    const bool disabled = (dis->itemState & ODS_DISABLED) != 0;
    const bool selected = (dis->itemState & ODS_SELECTED) != 0;
    const bool focus = (dis->itemState & ODS_FOCUS) != 0;
    const bool combo_field = (dis->itemState & ODS_COMBOBOXEDIT) != 0 || dis->itemID == static_cast<UINT>(-1);

    COLORREF fill = kEditBg;
    COLORREF text = disabled ? kDimText : RGB(214, 232, 244);
    if (selected && !combo_field) {
        fill = RGB(35, 46, 62);
        text = RGB(255, 236, 170);
    }

    fillSolidRect(dis->hDC, rc, fill);
    InflateRect(&rc, -6, -1);
    SetBkMode(dis->hDC, TRANSPARENT);
    SetTextColor(dis->hDC, text);

    HFONT font = reinterpret_cast<HFONT>(SendMessageW(dis->hwndItem, WM_GETFONT, 0, 0));
    HFONT old_font = nullptr;
    if (!font) {
        font = static_cast<HFONT>(GetStockObject(DEFAULT_GUI_FONT));
    }
    if (font) {
        old_font = static_cast<HFONT>(SelectObject(dis->hDC, font));
    }

    std::wstring text_value = comboItemText(dis->hwndItem, dis->itemID);
    DrawTextW(dis->hDC, text_value.c_str(), -1, &rc, DT_LEFT | DT_VCENTER | DT_SINGLELINE | DT_END_ELLIPSIS);

    if (old_font) {
        SelectObject(dis->hDC, old_font);
    }
    if (focus) {
        RECT focus_rc = dis->rcItem;
        InflateRect(&focus_rc, -3, -3);
        DrawFocusRect(dis->hDC, &focus_rc);
    }
}

void drawOwnerButton(const DRAWITEMSTRUCT* dis) {
    if (!dis) {
        return;
    }
    const bool disabled = (dis->itemState & ODS_DISABLED) != 0;
    const bool pressed = (dis->itemState & ODS_SELECTED) != 0;
    COLORREF fill = RGB(32, 40, 58);
    COLORREF border = RGB(82, 116, 164);
    COLORREF text = RGB(225, 236, 248);
    if (disabled) {
        fill = RGB(26, 28, 34);
        border = kBorderColor;
        text = kDimText;
    } else if (pressed) {
        fill = RGB(40, 52, 76);
        border = RGB(110, 150, 208);
        text = RGB(255, 247, 204);
    }

    drawFrame(dis->hDC, dis->rcItem, fill, border);
    RECT text_rc = dis->rcItem;
    SetBkMode(dis->hDC, TRANSPARENT);
    SetTextColor(dis->hDC, text);
    HFONT old_font = nullptr;
    HFONT control_font = reinterpret_cast<HFONT>(SendMessageW(dis->hwndItem, WM_GETFONT, 0, 0));
    if (!control_font) {
        control_font = static_cast<HFONT>(GetStockObject(DEFAULT_GUI_FONT));
    }
    if (control_font) {
        old_font = static_cast<HFONT>(SelectObject(dis->hDC, control_font));
    }

    wchar_t caption[64] = {};
    GetWindowTextW(dis->hwndItem, caption, 64);
    DrawTextW(dis->hDC, caption, -1, &text_rc, DT_CENTER | DT_VCENTER | DT_SINGLELINE);
    if (old_font) {
        SelectObject(dis->hDC, old_font);
    }

    if ((dis->itemState & ODS_FOCUS) != 0) {
        RECT focus = dis->rcItem;
        InflateRect(&focus, -4, -4);
        DrawFocusRect(dis->hDC, &focus);
    }
}

void drawOwnerTab(const DRAWITEMSTRUCT* dis) {
    if (!dis || dis->CtlType != ODT_TAB) {
        return;
    }
    wchar_t caption[96] = {};
    TCITEMW item{};
    item.mask = TCIF_TEXT;
    item.pszText = caption;
    item.cchTextMax = 96;
    TabCtrl_GetItem(dis->hwndItem, dis->itemID, &item);

    const bool selected = (dis->itemState & ODS_SELECTED) != 0;
    COLORREF fill = selected ? RGB(42, 56, 82) : RGB(16, 20, 30);
    COLORREF border = selected ? RGB(255, 196, 88) : RGB(50, 58, 74);
    COLORREF text = selected ? RGB(255, 250, 228) : RGB(156, 170, 194);
    if ((dis->itemState & ODS_DISABLED) != 0) {
        text = RGB(100, 100, 100);
    }

    RECT rc = dis->rcItem;
    drawFrame(dis->hDC, rc, fill, border);
    if (selected) {
        RECT glow = rc;
        glow.bottom = glow.top + 4;
        HBRUSH glow_br = CreateSolidBrush(RGB(255, 196, 88));
        FillRect(dis->hDC, &glow, glow_br);
        DeleteObject(glow_br);
        RECT accent = rc;
        accent.right = accent.left + 5;
        HBRUSH accent_br = CreateSolidBrush(RGB(86, 168, 255));
        FillRect(dis->hDC, &accent, accent_br);
        DeleteObject(accent_br);
    }
    SetBkMode(dis->hDC, TRANSPARENT);
    SetTextColor(dis->hDC, text);
    HFONT old_font = nullptr;
    HFONT control_font = reinterpret_cast<HFONT>(SendMessageW(dis->hwndItem, WM_GETFONT, 0, 0));
    if (!control_font) {
        control_font = static_cast<HFONT>(GetStockObject(DEFAULT_GUI_FONT));
    }
    if (control_font) {
        old_font = static_cast<HFONT>(SelectObject(dis->hDC, control_font));
    }
    InflateRect(&rc, -8, 0);
    DrawTextW(dis->hDC, caption, -1, &rc, DT_LEFT | DT_VCENTER | DT_SINGLELINE | DT_END_ELLIPSIS);
    if (old_font) {
        SelectObject(dis->hDC, old_font);
    }
}

bool saveBitmapToFile(const std::filesystem::path& path, HBITMAP bitmap) {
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

std::vector<std::wstring> splitCommandLineWindows(const std::wstring& raw) {
    std::wstring trimmed = trimCopy(raw);
    if (trimmed.empty()) {
        return {};
    }
    int argc = 0;
    LPWSTR* argv = CommandLineToArgvW(trimmed.c_str(), &argc);
    if (!argv) {
        return { trimmed };
    }

    std::vector<std::wstring> parts;
    parts.reserve(static_cast<size_t>(argc));
    for (int i = 0; i < argc; ++i) {
        parts.emplace_back(argv[i]);
    }
    LocalFree(argv);
    return parts;
}

void appendFile(const std::filesystem::path& path, const std::string& line) {
    FILE* f = _wfopen(path.c_str(), L"a");
    if (!f) {
        return;
    }
    fputs(line.c_str(), f);
    fputc('\n', f);
    fclose(f);
}

std::string sanitizeFilePart(std::string value) {
    for (char& ch : value) {
        unsigned char byte = static_cast<unsigned char>(ch);
        if (std::isalnum(byte) == 0 && ch != '-' && ch != '_') {
            ch = '_';
        }
    }
    return trimCopy(value);
}

std::string timestampForFilename() {
    SYSTEMTIME st{};
    GetLocalTime(&st);
    char buf[64] = {};
    std::snprintf(buf, sizeof(buf), "%04u%02u%02u_%02u%02u%02u_%03u",
        static_cast<unsigned>(st.wYear),
        static_cast<unsigned>(st.wMonth),
        static_cast<unsigned>(st.wDay),
        static_cast<unsigned>(st.wHour),
        static_cast<unsigned>(st.wMinute),
        static_cast<unsigned>(st.wSecond),
        static_cast<unsigned>(st.wMilliseconds));
    return buf;
}

void richAppend(HWND rich, const std::wstring& text, COLORREF color, bool bold = false) {
    CHARRANGE range{ -1, -1 };
    SendMessageW(rich, EM_EXSETSEL, 0, reinterpret_cast<LPARAM>(&range));

    CHARFORMAT2W fmt{};
    fmt.cbSize = sizeof(fmt);
    fmt.dwMask = CFM_COLOR | CFM_BOLD;
    fmt.crTextColor = color;
    fmt.dwEffects = bold ? CFE_BOLD : 0;
    SendMessageW(rich, EM_SETCHARFORMAT, SCF_SELECTION, reinterpret_cast<LPARAM>(&fmt));
    SendMessageW(rich, EM_REPLACESEL, FALSE, reinterpret_cast<LPARAM>(text.c_str()));
}

void clearRich(HWND rich) {
    if (!rich) {
        return;
    }
    SendMessageW(rich, WM_SETREDRAW, FALSE, 0);
    SetWindowTextW(rich, L"");
}

void finishRich(HWND rich) {
    if (!rich) {
        return;
    }
    SendMessageW(rich, WM_SETREDRAW, TRUE, 0);
    InvalidateRect(rich, nullptr, FALSE);
}

bool startsWithWide(std::wstring_view value, std::wstring_view prefix) {
    return value.substr(0, prefix.size()) == prefix;
}

std::wstring toUpperCopy(std::wstring_view value) {
    std::wstring out(value);
    std::transform(out.begin(), out.end(), out.begin(), [](wchar_t ch) {
        return static_cast<wchar_t>(std::towupper(ch));
    });
    return out;
}

std::wstring normalizeRichLine(std::wstring line) {
    std::replace(line.begin(), line.end(), L'\t', L' ');
    return line;
}

void replaceAllWide(std::wstring& target, std::wstring_view from, std::wstring_view to) {
    if (from.empty()) {
        return;
    }
    size_t pos = 0;
    while ((pos = target.find(from, pos)) != std::wstring::npos) {
        target.replace(pos, from.size(), to);
        pos += to.size();
    }
}

std::wstring normalizeReadableTerminalLine(std::wstring line) {
    line = normalizeRichLine(trimCopy(std::move(line)));
    replaceAllWide(line, L"erasmus", L"Erasmus");
    replaceAllWide(line, L"fenrus", L"Fenrus");
    replaceAllWide(line, L"erana", L"Erana");
    return line;
}

bool isLowSignalReadableLine(std::wstring_view line) {
    return startsWithWide(line, L"[Team App] queued") ||
        startsWithWide(line, L"[Team App] turn started") ||
        startsWithWide(line, L"[Team App] turn completed") ||
        startsWithWide(line, L"[Team App] thread:") ||
        startsWithWide(line, L"[Team App] prompt:") ||
        startsWithWide(line, L"[Team App] cwd:") ||
        startsWithWide(line, L"[Team App] command:") ||
        startsWithWide(line, L"[Codex] command_execution:") ||
        startsWithWide(line, L"[Codex] mcp_tool_call");
}

size_t countTranscriptLines(std::string_view transcript) {
    if (transcript.empty()) {
        return 0;
    }
    size_t lines = static_cast<size_t>(std::count(transcript.begin(), transcript.end(), '\n'));
    if (transcript.back() != '\n') {
        ++lines;
    }
    return std::max<size_t>(lines, 1);
}

std::wstring buildReadableTerminalSegment(std::string_view transcript, bool show_low_signal) {
    if (transcript.empty()) {
        return {};
    }

    std::wistringstream in(utf8ToWideLocal(std::string(transcript)));
    std::wstring line;
    int hidden_lines = 0;
    std::wostringstream out;
    auto flush_hidden = [&]() {
        if (hidden_lines <= 0) {
            return;
        }
        out << L"... " << hidden_lines << L" low-signal session line";
        if (hidden_lines != 1) {
            out << L"s";
        }
        out << L" hidden. Enable Show Trace to reveal them.\n";
        hidden_lines = 0;
    };

    while (std::getline(in, line)) {
        line = normalizeReadableTerminalLine(std::move(line));
        if (!show_low_signal && isLowSignalReadableLine(line)) {
            ++hidden_lines;
            continue;
        }
        flush_hidden();
        out << line << L"\n";
    }

    flush_hidden();
    return out.str();
}

enum class StructuredLineKind {
    Plain,
    Heading,
    Subheading,
    Bullet,
    Directive,
    Verdict,
    Command,
    Tool,
    Error,
    Dim,
};

StructuredLineKind classifyStructuredLine(std::wstring_view line) {
    if (line.empty()) {
        return StructuredLineKind::Plain;
    }
    if (startsWithWide(line, L"###") || startsWithWide(line, L"**")) {
        return StructuredLineKind::Subheading;
    }
    if (startsWithWide(line, L"##") || startsWithWide(line, L"===") || startsWithWide(line, L"---")) {
        return StructuredLineKind::Heading;
    }
    if (startsWithWide(line, L"- ") || startsWithWide(line, L"* ")) {
        return StructuredLineKind::Bullet;
    }
    if (startsWithWide(line, L"[Team App] command:")) {
        return StructuredLineKind::Command;
    }
    if (startsWithWide(line, L"[Codex]")) {
        return StructuredLineKind::Tool;
    }
    if (startsWithWide(line, L"[Team App] cwd:") || startsWithWide(line, L"[Team App]")) {
        return StructuredLineKind::Dim;
    }
    if (line.find(L"DECISION:") != std::wstring::npos || line.find(L"VERDICT:") != std::wstring::npos) {
        return StructuredLineKind::Verdict;
    }
    if (line.find(L": CONTINUE") != std::wstring::npos ||
        line.find(L"REDIRECT |") != std::wstring::npos ||
        line.find(L"STOP |") != std::wstring::npos ||
        line.find(L"LEADER_NOTE |") != std::wstring::npos) {
        return StructuredLineKind::Directive;
    }

    std::wstring lower = toUpperCopy(line);
    if (lower.find(L"ERROR") != std::wstring::npos ||
        lower.find(L"FAILED") != std::wstring::npos ||
        lower.find(L"BLOCKED") != std::wstring::npos ||
        lower.find(L"TIMEOUT") != std::wstring::npos) {
        return StructuredLineKind::Error;
    }
    return StructuredLineKind::Plain;
}

void appendStructuredRichText(HWND rich,
                              const std::wstring& text,
                              COLORREF base_color,
                              bool collapse_low_signal = false,
                              bool show_low_signal = true) {
    std::wistringstream in(text);
    std::wstring line;
    int hidden_lines = 0;
    auto flush_hidden = [&]() {
        if (hidden_lines <= 0) {
            return;
        }
        std::wostringstream msg;
        msg << L"... " << hidden_lines << L" low-signal session line";
        if (hidden_lines != 1) {
            msg << L"s";
        }
        msg << L" hidden. Enable Show Trace to reveal them.\r\n";
        richAppend(rich, msg.str(), kDimText, false);
        hidden_lines = 0;
    };

    while (std::getline(in, line)) {
        line = normalizeRichLine(trimCopy(line));
        if (collapse_low_signal && !show_low_signal && isLowSignalReadableLine(line)) {
            ++hidden_lines;
            continue;
        }
        flush_hidden();
        if (line.empty()) {
            richAppend(rich, L"\r\n", base_color, false);
            continue;
        }

        StructuredLineKind kind = classifyStructuredLine(line);
        COLORREF color = base_color;
        bool bold = false;
        switch (kind) {
        case StructuredLineKind::Heading:
            color = kAccent;
            bold = true;
            break;
        case StructuredLineKind::Subheading:
            color = RGB(255, 110, 220);
            bold = true;
            break;
        case StructuredLineKind::Bullet:
            color = RGB(150, 255, 225);
            break;
        case StructuredLineKind::Directive:
            color = RGB(255, 213, 72);
            bold = true;
            break;
        case StructuredLineKind::Verdict:
            color = RGB(255, 244, 120);
            bold = true;
            break;
        case StructuredLineKind::Command:
            color = RGB(255, 168, 72);
            bold = true;
            break;
        case StructuredLineKind::Tool:
            color = RGB(124, 201, 255);
            break;
        case StructuredLineKind::Error:
            color = kErrorColor;
            bold = true;
            break;
        case StructuredLineKind::Dim:
            color = kDimText;
            break;
        case StructuredLineKind::Plain:
            break;
        }
        richAppend(rich, line + L"\r\n", color, bold);
    }

    flush_hidden();
}

std::string flattenPrompt(const std::string& prompt) {
    std::string flat;
    flat.reserve(prompt.size());
    bool last_space = false;
    for (char ch : prompt) {
        if (ch == '\r' || ch == '\n' || ch == '\t') {
            if (!last_space) {
                flat += " | ";
                last_space = true;
            }
            continue;
        }
        if (std::isspace(static_cast<unsigned char>(ch))) {
            if (!last_space) {
                flat.push_back(' ');
                last_space = true;
            }
            continue;
        }
        flat.push_back(ch);
        last_space = false;
    }
    return trimCopy(flat);
}

std::string wrapPromptForMarkers(const std::string& prompt, const std::string& tag) {
    if (tag.empty()) {
        return flattenPrompt(prompt);
    }
    const std::string begin = "<<" + tag + ":BEGIN>>";
    const std::string end = "<<" + tag + ":END>>";
    return "Wizard Team App protocol: start your answer with " + begin +
        " and end your answer with " + end +
        ". Do not use those tokens anywhere else. " + flattenPrompt(prompt);
}

std::optional<std::string> extractTaggedText(const std::string& text, const std::string& tag) {
    const std::string begin = "<<" + tag + ":BEGIN>>";
    const std::string end = "<<" + tag + ":END>>";
    size_t begin_pos = text.find(begin);
    if (begin_pos == std::string::npos) {
        return std::nullopt;
    }
    begin_pos += begin.size();
    size_t end_pos = text.find(end, begin_pos);
    if (end_pos == std::string::npos) {
        return std::nullopt;
    }
    return trimCopy(text.substr(begin_pos, end_pos - begin_pos));
}

// baseAgentIdFromProcess, findTreeAgent, findTreeAgentMutable, flattenTreeAgents,
// countTreeAgents, isPrimaryWorkerId, isSubworkerId, parentWorkerIdForSubworker,
// subworkerIdFor, primaryWorkerIdFromTag вЂ” now in team_types.h

std::wstring subworkerLabelFor(const std::string& worker_id, int sub_index) {
    std::wstring base = L"Subworker ";
    if (worker_id == "worker-1") {
        return base + L"1." + std::to_wstring(sub_index);
    }
    if (worker_id == "worker-2") {
        return base + L"2." + std::to_wstring(sub_index);
    }
    if (worker_id == "worker-3") {
        return base + L"3." + std::to_wstring(sub_index);
    }
    return base + std::wstring(worker_id.begin(), worker_id.end()) + L"." + std::to_wstring(sub_index);
}

// extractIndexedSection вЂ” now in team_types.h

HTREEITEM findTreeItemById(HWND tree, HTREEITEM item, const std::string& id) {
    while (item) {
        TVITEMW tv{};
        tv.mask = TVIF_PARAM;
        tv.hItem = item;
        if (TreeView_GetItem(tree, &tv)) {
            auto* current = reinterpret_cast<const char*>(tv.lParam);
            if (current && id == current) {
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

bool updateTreeItemText(HWND tree, const std::string& id, const std::wstring& text) {
    if (!tree) {
        return false;
    }
    HTREEITEM item = findTreeItemById(tree, TreeView_GetRoot(tree), id);
    if (!item) {
        return false;
    }
    TVITEMW tv{};
    tv.mask = TVIF_TEXT;
    tv.hItem = item;
    tv.pszText = const_cast<wchar_t*>(text.c_str());
    return TreeView_SetItem(tree, &tv) != FALSE;
}

std::string detectProjectPath(const std::string& text) {
    return team_app::inferTaskProjectPath(text);
}

std::filesystem::path resolvePlanFileProjectRoot(std::filesystem::path start) {
    if (start.empty()) {
        return {};
    }

    std::error_code ec;
    if (!std::filesystem::exists(start, ec)) {
        return {};
    }
    if (std::filesystem::is_regular_file(start, ec)) {
        start = start.parent_path();
    }
    start = std::filesystem::absolute(start, ec).lexically_normal();
    if (start.empty()) {
        return {};
    }

    for (std::filesystem::path probe = start; !probe.empty(); probe = probe.parent_path()) {
        if (std::filesystem::exists(probe / ".git", ec)) {
            return probe;
        }
        if (probe == probe.root_path()) {
            break;
        }
    }
    return start;
}

// extractWorkerSection, extractSubworkerSection вЂ” now in team_types.h

constexpr unsigned long long kWorkerSoftRuntimeMs = 180000;
constexpr unsigned long long kWorkerIdleRuntimeMs = 60000;
// kAutoResumeRetryBaseMs, kAutoResumeRetryMaxMs вЂ” now in team_types.h
constexpr int kProjectScanTimeoutMs = 15000;
constexpr int kMaxAutomaticProjectScanRetries = 1;
constexpr int kNetworkFailureConfirmationCount = 2;
// kStalledRunRecovery* constants вЂ” moved to team_workflow_controller.cpp (Step 5g)
constexpr unsigned long long kStateAuditIdleMs = 60000;
constexpr unsigned long long kStateAuditRuntimeMs = 180000;
constexpr unsigned long long kStateAuditServerWaitMs = 180000;
constexpr unsigned long long kStateAuditRecoveryCooldownMs = 30000;
constexpr unsigned long long kNetworkFullProbeIntervalMs = 60000;
// Restore snapshots are useful for crash recovery, but rewriting them too
// often adds avoidable disk churn while the UI is active. Keep runtime
// checkpointing fairly infrequent and rely on explicit shutdown snapshots for
// the final state.
constexpr unsigned long long kRestoreStatePersistIntervalMs = 60000;
constexpr wchar_t kRestoreStateFileName[] = L"session_restore.json";
constexpr size_t kMaxRecentRestoreSessions = 5;

std::string markdownFence(std::string text) {
    text = trimCopy(text);
    if (text.empty()) {
        return {};
    }

    std::ostringstream out;
    out << "~~~~text\n" << text;
    if (text.back() != '\n') {
        out << '\n';
    }
    out << "~~~~\n";
    return out.str();
}

struct ProjectScanResult {
    unsigned long long generation = 0;
    bool ok = false;
    std::string summary;
    std::string error;
    std::string stderr_output;
};

std::optional<bool> connectivityOverrideFromEnv() {
    const char* raw = std::getenv("WIZARD_TEAM_APP_CONNECTIVITY_OVERRIDE");
    if (!raw) {
        return std::nullopt;
    }

    std::string value = toLowerCopy(trimCopy(std::string(raw)));
    if (value == "1" || value == "true" || value == "online" || value == "up") {
        return true;
    }
    if (value == "0" || value == "false" || value == "offline" || value == "down") {
        return false;
    }
    return std::nullopt;
}

std::string resolveSelfInstanceIdForResponse(const std::vector<ActiveTeamAppInstance>& instances,
                                             unsigned int self_pid,
                                             const std::string& fallback_session_id) {
    auto it = std::find_if(instances.begin(),
                           instances.end(),
                           [&](const ActiveTeamAppInstance& instance) {
                               return instance.pid == self_pid;
                           });
    if (it != instances.end()) {
        return effectiveInstanceId(*it);
    }
    return fallback_session_id;
}

unsigned long long envUnsignedLongLongOrDefault(const char* name, unsigned long long fallback) {
    const char* raw = std::getenv(name);
    if (!raw || !*raw) {
        return fallback;
    }
    try {
        return std::stoull(raw);
    } catch (...) {
        return fallback;
    }
}

// envDoubleOrDefault вЂ” moved to team_workflow_controller.cpp (Step 5g)

bool probeReachableHttpUrl(HINTERNET session, const wchar_t* url) {
    constexpr DWORD kFlags =
        INTERNET_FLAG_RELOAD |
        INTERNET_FLAG_NO_CACHE_WRITE |
        INTERNET_FLAG_NO_COOKIES |
        INTERNET_FLAG_NO_UI |
        INTERNET_FLAG_KEEP_CONNECTION;

    HINTERNET request = InternetOpenUrlW(session, url, nullptr, 0, kFlags, 0);
    if (!request) {
        return false;
    }

    DWORD status_code = 0;
    DWORD status_size = sizeof(status_code);
    bool reachable = true;
    if (HttpQueryInfoW(request, HTTP_QUERY_STATUS_CODE | HTTP_QUERY_FLAG_NUMBER,
        &status_code, &status_size, nullptr)) {
        reachable = status_code >= 100 && status_code < 600;
    }

    InternetCloseHandle(request);
    return reachable;
}

bool applyNetworkProbeResult(bool previous_online, bool raw_online, int& failure_count) {
    if (raw_online) {
        failure_count = 0;
        return true;
    }

    failure_count = std::min(kNetworkFailureConfirmationCount, failure_count + 1);
    if (!previous_online) {
        return false;
    }
    return failure_count < kNetworkFailureConfirmationCount;
}

// automaticResumeRetryDelayMs, tailExcerpt вЂ” now in team_types.h

std::string normalizedPathKey(const std::filesystem::path& path) {
    if (path.empty()) {
        return {};
    }
    std::error_code ec;
    std::filesystem::path normalized = std::filesystem::weakly_canonical(path, ec);
    if (ec) {
        ec.clear();
        normalized = path.lexically_normal();
    }
    return toLowerCopy(normalized.generic_string());
}

std::string resolvedLaunchCommandPreview(const LaunchProfile& profile) {
    if (!profile.command.empty()) {
        return profile.command;
    }
    switch (profile.preset) {
    case LaunchPreset::ClaudeCode:
        return resolveClaudeCliPath();
    case LaunchPreset::Codex:
        return resolveCodexCliPath();
    case LaunchPreset::ClaudeLegacy:
        return "claude";
    case LaunchPreset::CustomLegacy:
        return "cmd.exe";
    case LaunchPreset::Gemini:
        return "gemini";
    }
    return {};
}

std::wstring ellipsizeWide(const std::wstring& text, size_t max_chars);
std::string ellipsizeUtf8(const std::string& text, size_t max_chars);

std::string describeCommandResult(const std::string& step, const CommandResult& result) {
    std::ostringstream detail;
    detail << step;
    if (!result.command_preview.empty()) {
        detail << " | cmd=" << tailExcerpt(result.command_preview, 180);
    }
    detail << " | exit=" << result.exit_code;
    if (result.timed_out) {
        detail << " | timed_out=true";
    }
    if (!result.stderr_output.empty()) {
        detail << " | stderr=" << tailExcerpt(normalizeWhitespace(result.stderr_output), 240);
    } else if (!result.stdout_output.empty()) {
        detail << " | stdout=" << tailExcerpt(normalizeWhitespace(result.stdout_output), 240);
    }
    return detail.str();
}

// usesFreshReviewContext вЂ” now in team_types.h

// readOnlyReviewRules вЂ” moved to team_prompt_builder.cpp

LaunchPreset launchPresetFromName(std::string value) {
    value = toLowerCopy(trimCopy(value));
    if (value == "claude-code") {
        return LaunchPreset::ClaudeCode;
    }
    if (value == "codex") {
        return LaunchPreset::Codex;
    }
    if (value == "claude" || value == "claude-legacy") {
        return LaunchPreset::ClaudeLegacy;
    }
    if (value == "custom" || value == "custom-legacy") {
        return LaunchPreset::CustomLegacy;
    }
    if (value == "gemini") {
        return LaunchPreset::Gemini;
    }
    return LaunchPreset::ClaudeCode;
}

std::string sessionBackendName(SessionBackend backend) {
    switch (backend) {
    case SessionBackend::ConPty:
        return "pty";
    case SessionBackend::StreamJson:
        return "stream_json";
    case SessionBackend::LegacyPipe:
    default:
        return "legacy";
    }
}

SessionBackend sessionBackendFromName(std::string value) {
    value = toLowerCopy(trimCopy(value));
    if (value == "pty") {
        return SessionBackend::ConPty;
    }
    if (value == "stream_json") {
        return SessionBackend::StreamJson;
    }
    return SessionBackend::LegacyPipe;
}

LaunchProfile normalizeLaunchProfileForTeamApp(LaunchProfile profile) {
    return normalizeLaunchProfileDefaultsPortable(std::move(profile));
}

bool isExecPreset(LaunchPreset preset) {
    return preset == LaunchPreset::ClaudeCode || preset == LaunchPreset::Codex;
}

bool isClaudeFamilyPreset(LaunchPreset preset) {
    return preset == LaunchPreset::ClaudeCode || preset == LaunchPreset::ClaudeLegacy;
}

bool launchProfileSharesLauncherIdentity(const LaunchProfile& lhs, const LaunchProfile& rhs) {
    return team_app::launchProfileSharesLauncherIdentityPortable(lhs, rhs);
}

std::string normalizeModelForPreset(std::string model, LaunchPreset preset) {
    model = trimCopy(std::move(model));
    if (model.empty()) {
        return {};
    }

    const std::string lower = toLowerCopy(model);
    if (preset == LaunchPreset::Codex) {
        if (startsWith(lower, "claude-") || lower == "best" || lower == "default" ||
            lower == "opus" || lower == "sonnet" || lower == "haiku" ||
            lower.find("opus") != std::string::npos ||
            lower.find("sonnet") != std::string::npos ||
            lower.find("haiku") != std::string::npos) {
            return {};
        }
        return model;
    }

    if (isClaudeFamilyPreset(preset)) {
        if (startsWith(lower, "gpt-") ||
            lower.find("codex") != std::string::npos ||
            startsWith(lower, "o1") ||
            startsWith(lower, "o3") ||
            startsWith(lower, "o4")) {
            return {};
        }
    }
    return model;
}

bool shouldFollowDefaultLauncherHeuristic(const std::string& agent_id,
                                          const LaunchProfile& override,
                                          const LaunchProfile& reference_default) {
    return team_app::shouldFollowDefaultLauncherHeuristicPortable(
        agent_id, override, reference_default);
}

bool launchProfileNeedsFreshSession(const LaunchProfile& current, const LaunchProfile& desired) {
    if (!launchProfileSharesLauncherIdentity(current, desired)) {
        return true;
    }
    if (current.interactive_backend == SessionBackend::StreamJson) {
        return current.model != desired.model ||
            current.reasoning_effort != desired.reasoning_effort ||
            current.dangerous_mode != desired.dangerous_mode;
    }
    return false;
}

LaunchProfile mergedLaunchProfileWithDefaultLauncher(const LaunchProfile& shared_default,
                                                     const LaunchProfile& override) {
    LaunchProfile merged = shared_default;
    merged.use_default = false;
    merged.follow_default_launcher = true;
    merged.model = normalizeModelForPreset(override.model, merged.preset);
    if (!override.cwd.empty()) {
        merged.cwd = override.cwd;
    }
    return normalizeLaunchProfileForTeamApp(merged);
}

bool usesInteractiveAgentSession(const LaunchProfile& profile) {
    if (profile.interactive_backend == SessionBackend::StreamJson && isExecPreset(profile.preset)) {
        return true;
    }
    return profile.interactive_backend == SessionBackend::ConPty &&
           (isExecPreset(profile.preset) || profile.preset == LaunchPreset::CustomLegacy);
}

std::string eranaLaunchCommand() {
    if (const char* env = std::getenv("WIZARD_TEAM_APP_GEMINI_COMMAND")) {
        std::string value = trimCopy(std::string(env));
        if (!value.empty()) {
            return value;
        }
    }
#ifdef _WIN32
    return "gemini.cmd";
#else
    return "gemini";
#endif
}

std::string eranaLaunchArgs() {
    if (const char* env = std::getenv("WIZARD_TEAM_APP_GEMINI_ARGS")) {
        std::string value = trimCopy(std::string(env));
        if (!value.empty()) {
            return value;
        }
    }
    std::string args = "--approval-mode plan";
    if (const char* env = std::getenv("WIZARD_TEAM_APP_GEMINI_MODEL")) {
        std::string model = trimCopy(std::string(env));
        if (!model.empty()) {
            args += " --model " + model;
        }
    } else {
        args += " --model flash";
    }
    return args;
}

LaunchProfile eranaLaunchProfile() {
    LaunchProfile profile;
    profile.preset = LaunchPreset::CustomLegacy;
    profile.use_default = false;
    profile.command = eranaLaunchCommand();
    profile.args = eranaLaunchArgs();
    profile.dangerous_mode = false;
    profile.interactive_backend = SessionBackend::ConPty;
    return normalizeLaunchProfileForTeamApp(profile);
}

std::string providerNameForAgent(std::string_view agent_id, const LaunchProfile& profile) {
    if (isEranaId(agent_id)) {
        return "gemini";
    }
    return launchPresetName(profile.preset);
}

json launchProfileToJson(const LaunchProfile& profile) {
    LaunchProfile normalized = normalizeLaunchProfileForTeamApp(profile);
    return json{
        {"preset", launchPresetName(normalized.preset)},
        {"use_default", normalized.use_default},
        {"follow_default_launcher", normalized.follow_default_launcher},
        {"command", normalized.command},
        {"args", normalized.args},
        {"model", normalized.model},
        {"reasoning_effort", normalized.reasoning_effort},
        {"cwd", normalized.cwd},
        {"dangerous_mode", normalized.dangerous_mode},
        {"interactive_backend", sessionBackendName(normalized.interactive_backend)},
        {"wizard_bridge_mode", wizardBridgeModeNamePortable(normalized.wizard_bridge_mode)},
    };
}

LaunchProfile launchProfileFromJson(const json& payload) {
    LaunchProfile profile;
    profile.preset = launchPresetFromName(payload.value("preset", launchPresetName(profile.preset)));
    profile.use_default = payload.value("use_default", profile.use_default);
    profile.follow_default_launcher =
        payload.value("follow_default_launcher", profile.follow_default_launcher);
    profile.command = jsonStringOrCommandArgs(payload, "command");
    profile.args = jsonStringOrCommandArgs(payload, "args");
    profile.model = jsonStringOrCommandArgs(payload, "model");
    profile.reasoning_effort = jsonStringOrCommandArgs(payload, "reasoning_effort");
    profile.cwd = jsonStringOrCommandArgs(payload, "cwd");
    profile.dangerous_mode = payload.value("dangerous_mode", profile.dangerous_mode);
    profile.interactive_backend = sessionBackendFromName(
        payload.value("interactive_backend", sessionBackendName(profile.interactive_backend)));
    profile.wizard_bridge_mode = wizardBridgeModeFromNamePortable(
        payload.value("wizard_bridge_mode", wizardBridgeModeNamePortable(profile.wizard_bridge_mode)));
    return normalizeLaunchProfileForTeamApp(profile);
}

json chatLineToJson(const ChatLine& line) {
    return json{
        {"sender", wideToUtf8Local(line.sender)},
        {"text", wideToUtf8Local(line.text)},
        {"color", static_cast<unsigned int>(line.color)},
        {"plan_related", line.plan_related},
    };
}

json treeAgentToJson(const TreeAgent& agent) {
    json children = json::array();
    for (const auto& child : agent.children) {
        children.push_back(treeAgentToJson(child));
    }
    return json{
        {"id", agent.id},
        {"label", wideToUtf8Local(agent.label)},
        {"role", agent.role},
        {"status", agent.status},
        {"children", children},
    };
}

json workerSubplanStateToJson(const WorkerSubplanState& state) {
    return json{
        {"assignment", sanitizeUtf8(state.assignment)},
        {"plan", sanitizeUtf8(state.plan)},
        {"erasmus_review", sanitizeUtf8(state.erasmus_review)},
        {"fenrus_review", sanitizeUtf8(state.fenrus_review)},
        {"review_round", state.review_round},
        {"erasmus_review_complete", state.erasmus_review_complete},
        {"fenrus_review_complete", state.fenrus_review_complete},
        {"erasmus_wants_revision", state.erasmus_wants_revision},
        {"fenrus_wants_revision", state.fenrus_wants_revision},
        {"subworkers_launched", state.subworkers_launched},
        {"synthesis_started", state.synthesis_started},
    };
}

json completionReviewStateToJson(const CompletionReviewState& state) {
    return json{
        {"primary_reviewer", state.primary_reviewer},
        {"secondary_reviewer", state.secondary_reviewer},
        {"primary_review", sanitizeUtf8(state.primary_review)},
        {"secondary_review", sanitizeUtf8(state.secondary_review)},
        {"review_round", state.review_round},
        {"primary_review_complete", state.primary_review_complete},
        {"secondary_review_complete", state.secondary_review_complete},
        {"primary_wants_revision", state.primary_wants_revision},
        {"secondary_wants_revision", state.secondary_wants_revision},
    };
}

// reviewSubjectIdFromTag вЂ” now in team_types.h

// stripTrailingNumericSuffix вЂ” now in team_types.h

// eranaScopesFromCommentTag вЂ” now in team_types.h

// eranaScopeLabel вЂ” now in team_prompt_builder.cpp

// responseRequestsRevision вЂ” now in team_types.h

std::filesystem::path normalizedRestoreStatePath(std::filesystem::path path) {
    if (path.empty()) {
        return {};
    }
    std::error_code ec;
    path = path.lexically_normal();
    if (std::filesystem::is_directory(path, ec)) {
        return path / kRestoreStateFileName;
    }
    return path;
}

std::wstring ellipsizeWide(const std::wstring& text, size_t max_chars) {
    if (text.size() <= max_chars) {
        return text;
    }
    if (max_chars <= 3) {
        return text.substr(0, max_chars);
    }
    return text.substr(0, max_chars - 3) + L"...";
}

std::string ellipsizeUtf8(const std::string& text, size_t max_chars) {
    return wideToUtf8Local(ellipsizeWide(utf8ToWideLocal(text), max_chars));
}

void replaceAll(std::string& text, const std::string& from, const std::string& to) {
    if (from.empty()) {
        return;
    }
    size_t pos = 0;
    while ((pos = text.find(from, pos)) != std::string::npos) {
        text.replace(pos, from.size(), to);
        pos += to.size();
    }
}

std::string stripLeadingPoliteness(std::string text) {
    static constexpr std::string_view kPrefixes[] = {
        "please ", "please, ", "please: ",
        "can you ", "could you ", "would you ", "kindly ",
    };

    bool changed = true;
    while (changed) {
        changed = false;
        std::string lower = toLowerCopy(text);
        for (std::string_view prefix : kPrefixes) {
            if (startsWith(lower, prefix)) {
                text = trimCopy(text.substr(prefix.size()));
                changed = true;
                break;
            }
        }
    }
    return text;
}

std::string shortenTitlePhrase(std::string text, size_t max_chars) {
    text = normalizeWhitespace(text);
    if (text.empty()) {
        return {};
    }

    for (char marker : {'.', '!', '?', ';', '\n', '\r'}) {
        size_t pos = text.find(marker);
        if (pos != std::string::npos && pos >= 18) {
            text = trimCopy(text.substr(0, pos));
            break;
        }
    }

    if (text.size() <= max_chars) {
        return text;
    }

    size_t cut = text.rfind(' ', max_chars - 3);
    if (cut == std::string::npos || cut < max_chars / 2) {
        cut = max_chars - 3;
    }
    return trimCopy(text.substr(0, cut)) + "...";
}

std::wstring defaultSessionTitleLabel() {
    return L"New Team Session";
}

std::wstring defaultWindowCaption() {
    return L"Wizard Erasmus - Team Orchestrator";
}

std::string compactSessionIdDisplayUtf8(const std::string& session_id) {
    const std::string trimmed = trimCopy(session_id);
    if (trimmed.empty()) {
        return {};
    }

    std::vector<std::string> tokens;
    std::string current;
    for (char ch : trimmed) {
        if (ch == '_') {
            if (!current.empty()) {
                tokens.push_back(current);
                current.clear();
            }
            continue;
        }
        current.push_back(ch);
    }
    if (!current.empty()) {
        tokens.push_back(current);
    }
    if (tokens.empty()) {
        return trimmed;
    }

    auto is_digits = [](std::string_view value) {
        return !value.empty() &&
            std::all_of(value.begin(), value.end(),
                [](char ch) { return ch >= '0' && ch <= '9'; });
    };

    const bool has_trailing_date_time =
        tokens.size() >= 2 &&
        tokens.back().size() == 6 &&
        tokens[tokens.size() - 2].size() == 8 &&
        is_digits(tokens.back()) &&
        is_digits(tokens[tokens.size() - 2]);

    size_t search_end = has_trailing_date_time ? tokens.size() - 2 : tokens.size();
    for (size_t i = search_end; i > 0; --i) {
        const std::string& token = tokens[i - 1];
        if (is_digits(token)) {
            return token;
        }
    }

    if (has_trailing_date_time) {
        return tokens[tokens.size() - 2] + "_" + tokens.back();
    }
    return tokens.back();
}

std::wstring compactSessionIdDisplayWide(const std::string& session_id) {
    return utf8ToWideLocal(compactSessionIdDisplayUtf8(session_id));
}

std::wstring sessionIdTitlePrefix(const std::string& session_id) {
    if (trimCopy(session_id).empty()) {
        return L"";
    }
    return L"[#" + compactSessionIdDisplayWide(session_id) + L"] ";
}

std::string deriveSessionTitle(const std::string& task, const std::string& project_path) {
    std::string normalized = stripLeadingPoliteness(normalizeWhitespace(task));
    if (normalized.empty()) {
        return {};
    }

    std::string project_name;
    if (!project_path.empty()) {
        std::filesystem::path project = std::filesystem::u8path(project_path);
        project_name = project.filename().string();
        if (project_name.empty()) {
            project_name = project.stem().string();
        }
        if (!project_name.empty()) {
            replaceAll(normalized, project_path, project_name);
            std::string alt = std::filesystem::path(project_path).generic_string();
            replaceAll(normalized, alt, project_name);
        }
    }

    std::string phrase = shortenTitlePhrase(normalized, 72);
    if (phrase.empty()) {
        phrase = ellipsizeUtf8(normalized, 72);
    }

    if (!project_name.empty()) {
        std::string lower_phrase = toLowerCopy(phrase);
        std::string lower_project = toLowerCopy(project_name);
        if (lower_phrase.find(lower_project) == std::string::npos) {
            phrase = project_name + ": " + phrase;
        }
    }

    return ellipsizeUtf8(phrase, 72);
}

std::string strictSupervisionRules() {
    return
        "This is a supervision-only turn. Do not do the work yourself. Do not edit files, do not run builds/tests, "
        "and do not write code in this turn. Use only the transcripts and the smallest necessary read-only checks. "
        "Return only the requested directive lines. No headings, bullets, code fences, or extra narrative.";
}

// normalizeSupervisorInstruction вЂ” moved to team_types.h (Step 5f).

// SupervisorDirectiveMode, SupervisorDirective, parseSupervisorDirectives,
// parsePeerLeaderNote, FollowUpActionMode, FollowUpDecision, parseFollowUpDecision,
// ReviewDecision, parseReviewDecision, supervisorInstructionRequestsSubworkerLaunch
// вЂ” all moved to team_types.h (Step 5c).

bool isUserFollowUpPreemptibleLeaderTurn(const std::string& tag) {
    return startsWith(tag, "leader-note-") || startsWith(tag, "oversight-");
}

bool isNonBlockingLeaderSupervisionTag(const std::string& agent_id, const std::string& tag) {
    if (!isLeaderId(agent_id)) {
        return false;
    }
    return startsWith(tag, "leader-note-") || startsWith(tag, "oversight-");
}

size_t meaningfulOutputSize(AgentProcess* proc) {
    if (!proc) {
        return 0;
    }
    std::lock_guard lock(proc->outputMutex);
    std::istringstream input(proc->outputBuffer);
    std::string line;
    size_t total = 0;
    while (std::getline(input, line)) {
        if (startsWith(line, "[Team App]")) {
            continue;
        }
        total += trimCopy(line).size();
    }
    return total;
}

std::string markdownTimestampNow() {
    SYSTEMTIME st{};
    GetLocalTime(&st);
    std::ostringstream out;
    out << std::setfill('0')
        << std::setw(4) << st.wYear << '-'
        << std::setw(2) << st.wMonth << '-'
        << std::setw(2) << st.wDay << ' '
        << std::setw(2) << st.wHour << ':'
        << std::setw(2) << st.wMinute << ':'
        << std::setw(2) << st.wSecond;
    return out.str();
}

void appendStateAuditIssueMarkdown(const std::filesystem::path& run_dir,
                                   const std::string& title,
                                   const std::string& detail) {
    if (run_dir.empty() || title.empty() || detail.empty()) {
        return;
    }

    std::error_code ec;
    std::filesystem::create_directories(run_dir, ec);
    std::filesystem::path path = run_dir / "state_audit_issues.md";
    bool new_file = !std::filesystem::exists(path, ec);
    std::ofstream out(path, std::ios::binary | std::ios::app);
    if (!out) {
        return;
    }
    if (new_file) {
        out << "# Team App State Audit Issues\n\n";
    }
    out << "## " << markdownTimestampNow() << " - " << title << "\n\n";
    out << detail << "\n\n";
}

} // namespace

AppWindow::AppWindow()
    : wf_(std::make_unique<team_app::TeamWorkflowState>()),
      ctrl_storage_(std::make_shared<team_app::TeamWorkflowController>(*wf_)),
      ctrl_(*ctrl_storage_),
      terminal_view_(std::make_unique<team_app::TerminalControl>()) {
    chat_view_ = std::make_unique<team_app::DocumentView>();
    readable_terminal_view_ = std::make_unique<team_app::DocumentView>();
    summary_view_ = std::make_unique<team_app::DocumentView>();
    chat_document_ = std::make_unique<team_app::DocumentModel>();
    terminal_placeholder_document_ = std::make_unique<team_app::DocumentModel>();
    summary_document_ = std::make_unique<team_app::DocumentModel>();
    appendStartupTraceLine({}, "ctor_complete");
}

AppWindow::~AppWindow() = default;

void AppWindow::setStatusText(int part, const std::wstring& text) {
    switch (part) {
    case 0:
        setWindowTextIfChanged(status_primary_, text);
        break;
    case 1:
        setWindowTextIfChanged(status_agents_, text);
        break;
    case 2:
        setWindowTextIfChanged(status_meta_, text);
        break;
    default:
        break;
    }
}

void AppWindow::refreshSessionTitleUi() {
    const std::wstring id_prefix = sessionIdTitlePrefix(wf_->session_id);
    std::wstring session_title = wf_->session_title.empty()
        ? defaultSessionTitleLabel()
        : ellipsizeWide(utf8ToWideLocal(wf_->session_title), 96);
    session_title = id_prefix + session_title;
    setWindowTextIfChanged(session_title_label_, session_title);

    std::wstring caption = defaultWindowCaption();
    if (!wf_->session_title.empty()) {
        caption = id_prefix + ellipsizeWide(utf8ToWideLocal(wf_->session_title), 72) +
            L" - Wizard Erasmus";
    } else if (!id_prefix.empty()) {
        caption = id_prefix + defaultWindowCaption();
    }
    setWindowTextIfChanged(hwnd_, caption);
}

void AppWindow::abandonProjectScanThread() {
    if (!project_scan_thread_.joinable()) {
        return;
    }

    // Discard the old result and let the worker finish in the background.
    // Joining here can block the message loop for the scanner timeout window.
    ++project_scan_generation_;
    project_scan_thread_.detach();
}

void AppWindow::startProjectScan(const std::string& reason) {
    if (wf_->target_project_path.empty()) {
        wf_->project_scan_status = "idle";
        return;
    }

    abandonProjectScanThread();

    std::filesystem::path repo_root = resolveRepoRoot();
    std::filesystem::path scanner_script = repo_root / "src" / "team_app" / "project_scanner.py";
    if (repo_root.empty() || !std::filesystem::exists(scanner_script)) {
        wf_->project_scan_status = "error";
        wf_->project_scan_error = "project scanner script not found";
        addChatLine(L"System", L"Project indexing failed: " + toWide(wf_->project_scan_error), kErrorColor);
        return;
    }

    wf_->project_scan_status = "running";
    wf_->project_scan_error.clear();
    unsigned long long project_scan_generation = ++project_scan_generation_;
    HWND notify = hwnd_;
    std::string project_path = wf_->target_project_path;
    std::string scanner_path = scanner_script.string();
    std::string repo_cwd = repo_root.string();
    unsigned long long scan_timeout_ms = envUnsignedLongLongOrDefault(
        "WIZARD_TEAM_APP_PROJECT_SCAN_TIMEOUT_MS",
        static_cast<unsigned long long>(kProjectScanTimeoutMs));

    if (!reason.empty()) {
        addChatLine(L"System", L"Retrying project indexing automatically.", kDimText);
    }

    project_scan_thread_ = std::thread([this, notify, project_path, scanner_path, repo_cwd, project_scan_generation, scan_timeout_ms]() {
        json input;
        input["action"] = "scan";
        input["project_path"] = project_path;
        auto scan = agents_.runPythonScript(scanner_path, input.dump(), static_cast<int>(scan_timeout_ms), repo_cwd);
        if (shutting_down_ || project_scan_generation != project_scan_generation_.load()) {
            return;
        }
        auto summary = std::make_unique<ProjectScanResult>();
        summary->generation = project_scan_generation;
        if (!scan.success) {
            if (scan.timed_out) {
                summary->error = "project scan timed out";
            } else if (!scan.stderr_output.empty()) {
                summary->error = tailExcerpt(normalizeWhitespace(scan.stderr_output), 240);
            } else if (scan.exit_code >= 0) {
                summary->error = "project scan exited with code " + std::to_string(scan.exit_code);
            } else {
                summary->error = "project scan failed to launch";
            }
        } else {
            try {
                auto parsed = json::parse(scan.json_output);
                json payload = parsed;
                std::string status = parsed.value("status", std::string{});
                if (status == "error") {
                    summary->error = parsed.value("msg", std::string{});
                    if (summary->error.empty()) {
                        summary->error = parsed.value("error", std::string{});
                    }
                    if (summary->error.empty()) {
                        summary->error = "project scan returned an error";
                    }
                } else if (status == "ok" && parsed.contains("data") && parsed["data"].is_object()) {
                    payload = parsed["data"];
                } else if (parsed.contains("ok") && parsed["ok"].is_boolean()) {
                    if (!parsed.value("ok", false)) {
                        if (parsed.contains("error") && parsed["error"].is_object()) {
                            summary->error = parsed["error"].value("message", std::string{});
                        }
                        if (summary->error.empty()) {
                            summary->error = "project scan returned an error";
                        }
                    } else if (parsed.contains("data") && parsed["data"].is_object()) {
                        payload = parsed["data"];
                    }
                }
                if (summary->error.empty()) {
                    if (!payload.contains("structure_summary") || !payload["structure_summary"].is_string()) {
                        summary->error = "project scan returned no structure summary";
                        if (!payload.empty()) {
                            summary->error += " | payload=" + tailExcerpt(normalizeWhitespace(payload.dump()), 180);
                        }
                    } else {
                        summary->ok = true;
                        summary->summary = payload["structure_summary"].get<std::string>();
                    }
                }
            } catch (const std::exception&) {
                summary->error = "project scan returned invalid JSON";
                std::string stdout_excerpt = tailExcerpt(normalizeWhitespace(scan.json_output), 180);
                if (!stdout_excerpt.empty()) {
                    summary->error += " | stdout=" + stdout_excerpt;
                }
                if (!scan.stderr_output.empty()) {
                    summary->error += " | stderr=" + tailExcerpt(normalizeWhitespace(scan.stderr_output), 180);
                }
            }
        }
        summary->stderr_output = scan.stderr_output;
        if (notify && IsWindow(notify)) {
            PostMessageW(notify, WM_TEAM_CREATED, 0, reinterpret_cast<LPARAM>(summary.release()));
        }
    });
}


// в”Ђв”Ђ Commands в”Ђв”Ђв”Ђв”Ђв”Ђв”Ђв”Ђв”Ђв”Ђв”Ђв”Ђв”Ђв”Ђв”Ђв”Ђв”Ђв”Ђв”Ђв”Ђв”Ђв”Ђв”Ђв”Ђв”Ђв”Ђв”Ђв”Ђв”Ђв”Ђв”Ђв”Ђв”Ђв”Ђв”Ђв”Ђв”Ђв”Ђв”Ђв”Ђв”Ђв”Ђв”Ђв”Ђв”Ђв”Ђв”Ђв”Ђв”Ђв”Ђв”Ђв”Ђв”Ђв”Ђв”Ђв”Ђ

bool AppWindow::isResumeCommand(const std::wstring& text) const {
    std::string normalized = toLowerCopy(normalizeWhitespace(toUtf8(text)));
    return normalized == "go on" ||
        normalized == "continue" ||
        normalized == "resume" ||
        normalized == "go ahead" ||
        normalized == "carry on";
}

std::string AppWindow::cliPresetLabel() const {
    return isExecPreset(default_profile_.preset) &&
           default_profile_.preset == LaunchPreset::ClaudeCode
        ? "Claude Code" : "Codex";
}

std::string AppWindow::codexStartupPauseDetail(const std::string& agent_id) const {
    if (const std::string detail = lastRuntimeDispatchFailureDetail(agent_id); !detail.empty()) {
        return detail;
    }
    std::string cli = cliPresetLabel();
    if (wf_->trust_status == "prompt_required") {
        return cli + " startup is blocked until project trust is approved.";
    }
    if (wf_->trust_status == "denied") {
        return cli + " startup is blocked because project trust was denied.";
    }
    if (wf_->trust_status == "write_failed") {
        return cli + " startup is blocked because Team App could not write the trusted project entry.";
    }
    if (wf_->mcp_status == "missing_codex" || wf_->mcp_status == "missing_claude") {
        return cli + " startup is blocked because the " + cli + " CLI was not found.";
    }
    if (wf_->mcp_status == "missing_bridge") {
        return cli + " startup is blocked because the MCP bridge was not found.";
    }
    if (wf_->mcp_status == "bridge_rebuild_failed") {
        if (!wf_->mcp_detail.empty()) {
            return cli + " startup is blocked because Wizard bridge repair failed: " + wf_->mcp_detail;
        }
        return cli + " startup is blocked because Wizard bridge repair failed.";
    }
    if (wf_->mcp_status == "query_timeout" ||
        wf_->mcp_status == "config_write_failed" ||
        wf_->mcp_status == "config_repair_failed" ||
        wf_->mcp_status == "repair_failed" ||
        wf_->mcp_status == "repair_timeout" ||
        wf_->mcp_status == "add_failed" ||
        wf_->mcp_status == "add_timeout") {
        if (!wf_->mcp_detail.empty()) {
            return cli + " startup is blocked because MCP setup failed: " + wf_->mcp_detail;
        }
        return cli + " startup is blocked because MCP setup failed.";
    }
    if (!wf_->mcp_detail.empty()) {
        return cli + " startup is blocked: " + wf_->mcp_detail;
    }
    return cli + " startup failed before the prompt could run.";
}

std::wstring AppWindow::codexStartupPauseMessage(const std::wstring& label,
                                                 const std::string& agent_id) const {
    std::wstring cli = toWide(cliPresetLabel());
    std::wstring message = label + L" paused before " + cli + L" could start. ";
    const std::string failure_detail = codexStartupPauseDetail(agent_id);
    const bool automatic_retry =
        shouldAutoRetryLauncherStartupFailure(wf_->trust_status, wf_->mcp_status, failure_detail);
    const bool consume_attempt =
        shouldConsumeAutomaticResumeAttempt(wf_->trust_status, wf_->mcp_status, failure_detail);
    if (wf_->trust_status == "prompt_required") {
        message += L"Project trust approval is still required.";
    } else if (wf_->trust_status == "denied") {
        message += L"Project trust was denied.";
    } else if (wf_->trust_status == "write_failed") {
        message += L"Team App could not write the trusted-project entry.";
    } else if (wf_->mcp_status == "missing_codex" || wf_->mcp_status == "missing_claude") {
        message += L"The " + cli + L" CLI was not found.";
    } else if (wf_->mcp_status == "missing_bridge") {
        message += L"The MCP bridge was not found.";
    } else if (wf_->mcp_status == "bridge_rebuild_failed") {
        message += L"Wizard bridge repair failed.";
    } else if (wf_->mcp_status == "query_timeout" ||
               wf_->mcp_status == "config_repair_failed" ||
               wf_->mcp_status == "config_write_failed" ||
               wf_->mcp_status == "repair_failed" ||
               wf_->mcp_status == "repair_timeout" ||
               wf_->mcp_status == "add_failed" ||
               wf_->mcp_status == "add_timeout") {
        message += cli + L" startup requirements are not ready yet.";
    } else if (!failure_detail.empty()) {
        message += toWide(tailExcerpt(failure_detail, 220));
    } else {
        message += cli + L" startup failed.";
    }
    if (automatic_retry) {
        message += consume_attempt
            ? L" The original prompt was kept and Team App will retry automatically shortly."
            : L" The original prompt was kept and Team App will retry automatically when the startup issue clears.";
    } else {
        message +=
            L" The original prompt was kept. Resolve the startup issue, then type 'go on' in Chat or any terminal input to continue.";
    }
    return message;
}

void AppWindow::preserveCodexPromptForRetry(const std::string& agent_id, const std::wstring& label,
                                            const std::string& prompt, const std::string& tag) {
    if (agent_id.empty() || prompt.empty() || tag.empty()) {
        return;
    }

    // Review and rework prompts should auto-retry so they do not stall the
    // completion flow on transient launcher failures.
    bool is_review_critical = tag.find("-review-by-") != std::string::npos ||
        tag.find("-rework") != std::string::npos;
    const std::string failure_detail = codexStartupPauseDetail(agent_id);
    const bool retry_allowed =
        shouldAutoRetryLauncherStartupFailure(wf_->trust_status, wf_->mcp_status, failure_detail);
    const bool automatic_retry = retry_allowed && (is_review_critical || retry_allowed);
    unsigned long long now_tick = static_cast<unsigned long long>(GetTickCount64());

    PendingResume pending{
        .prompt = prompt,
        .tag = tag,
        .detail = failure_detail,
        .wait_for_network = false,
        .automatic_retry = automatic_retry,
        .resume_attempts = 0,
        .queued_tick = now_tick,
        .next_retry_tick = automatic_retry ? (now_tick + automaticResumeRetryDelayMs(0)) : 0,
    };
    if (auto it = wf_->pending_agent_resumes.find(agent_id); it != wf_->pending_agent_resumes.end()) {
        pending.resume_attempts = it->second.resume_attempts;
        pending.queued_tick = it->second.queued_tick;
    }
    wf_->pending_agent_resumes[agent_id] = std::move(pending);
    updateAgentStatus(agent_id, "paused");
    addChatLine(L"System", codexStartupPauseMessage(label, agent_id), kErrorColor);
}

bool AppWindow::probeNetworkAvailability() const {
    if (auto override = connectivityOverrideFromEnv()) {
        return *override;
    }

    DWORD flags = 0;
    if (!InternetGetConnectedState(&flags, 0)) {
        return false;
    }

    unsigned long long now_tick = static_cast<unsigned long long>(GetTickCount64());
    if (wf_->network_available &&
        last_full_network_probe_tick_ != 0 &&
        now_tick > last_full_network_probe_tick_ &&
        now_tick - last_full_network_probe_tick_ < kNetworkFullProbeIntervalMs) {
        return true;
    }

    HINTERNET session = InternetOpenW(L"WizardTeamApp/1.0", INTERNET_OPEN_TYPE_PRECONFIG, nullptr, nullptr, 0);
    if (!session) {
        return true;
    }

    DWORD timeout_ms = static_cast<DWORD>(
        envUnsignedLongLongOrDefault("WIZARD_TEAM_APP_NETWORK_PROBE_TIMEOUT_MS", 750));
    InternetSetOptionW(session, INTERNET_OPTION_CONNECT_TIMEOUT, &timeout_ms, sizeof(timeout_ms));
    InternetSetOptionW(session, INTERNET_OPTION_RECEIVE_TIMEOUT, &timeout_ms, sizeof(timeout_ms));
    InternetSetOptionW(session, INTERNET_OPTION_SEND_TIMEOUT, &timeout_ms, sizeof(timeout_ms));

    static constexpr const wchar_t* kConnectivityUrls[] = {
        L"https://api.openai.com/v1/models",
        L"https://chatgpt.com",
        L"https://www.google.com/generate_204",
        L"http://www.msftconnecttest.com/connecttest.txt",
    };

    bool reachable = false;
    for (const auto* url : kConnectivityUrls) {
        if (probeReachableHttpUrl(session, url)) {
            reachable = true;
            break;
        }
    }
    InternetCloseHandle(session);
    if (reachable) {
        last_full_network_probe_tick_ = now_tick;
    }
    return reachable;
}

int AppWindow::resumePendingAgentPrompts(const std::wstring& trigger_source, bool automatic_only) {
    if (automatic_only && !wf_->network_available) {
        return 0;
    }

    // Manual resume is the natural point to drop stale failover overrides so
    // the next launch picks the user's current default launcher instead of
    // looping on an old failover preset. Automatic retries must keep the
    // fresh restore-time failover override intact.
    if (!automatic_only) {
        const auto stale_failover_candidates = staleFailoverCandidateAgentIds(*wf_);
        const auto reset_ids = team_app::clearStaleFailoverOverridesPortable(
            agent_overrides_, default_profile_, stale_failover_candidates);
        for (const auto& agent_id : reset_ids) {
            addChatLine(L"System",
                displayNameForAgentId(agent_id) +
                    L" reverted to the default " +
                    toWide(launchPresetName(default_profile_.preset)) +
                    L" launcher before retrying.",
                kDimText);
        }
        if (!reset_ids.empty()) {
            syncTerminalTabs();
        }
    }

    unsigned long long now_tick = static_cast<unsigned long long>(GetTickCount64());
    std::vector<std::string> resumable_ids;
    for (const auto& [agent_id, pending] : wf_->pending_agent_resumes) {
        if (!automatic_only) {
            resumable_ids.push_back(agent_id);
            continue;
        }
        if (!pending.automatic_retry) {
            continue;
        }
        if (pending.wait_for_network && !wf_->network_available) {
            continue;
        }
        if (pending.next_retry_tick != 0 && pending.next_retry_tick > now_tick) {
            continue;
        }
        resumable_ids.push_back(agent_id);
    }
    if (resumable_ids.empty()) {
        if (!automatic_only) {
            if (wf_->phase == Phase::Complete && wf_->pending_agent_resumes.empty()) {
                addChatLine(
                    L"System",
                    L"No paused agent task is waiting. This restored session is already complete; describe the next follow-up task instead of typing 'go on'.",
                    kDimText);
            } else {
                addChatLine(L"System", L"No paused agent task was available to resume.", kDimText);
            }
        }
        return 0;
    }

    int resumed = 0;
    for (const auto& agent_id : resumable_ids) {
        auto it = wf_->pending_agent_resumes.find(agent_id);
        if (it == wf_->pending_agent_resumes.end()) {
            continue;
        }
        auto exhaust_retry = [&](const std::wstring& label) {
            it->second.automatic_retry = false;
            it->second.wait_for_network = false;
            it->second.next_retry_tick = 0;
            if (it->second.resume_attempts < kMaxAutomaticResumeAttempts) {
                it->second.resume_attempts = kMaxAutomaticResumeAttempts;
            }
            const std::string suffix =
                " Automatic retry exhausted after " +
                std::to_string(it->second.resume_attempts) +
                " attempts; waiting for manual resume or leader redirection.";
            if (it->second.detail.find("Automatic retry exhausted") == std::string::npos) {
                it->second.detail = trimCopy(it->second.detail + suffix);
            }
            updateAgentStatus(agent_id, "paused");
            addChatLine(L"System",
                        label + L" automatic retry exhausted. Type 'go on' or let a leader redirect the work.",
                        kErrorColor);
        };
        if (completionReviewReachedLimit(agent_id)) {
            wf_->pending_agent_resumes.erase(agent_id);
            continue;
        }
        PendingResume pending = it->second;
        if (trimCopy(pending.prompt).empty()) {
            it->second.automatic_retry = false;
            it->second.wait_for_network = false;
            it->second.next_retry_tick = 0;
            updateAgentStatus(agent_id, "paused");
            continue;
        }

        const TreeAgent* agent = findTreeAgent(wf_->tree_agents, agent_id);
        std::wstring label = agent ? agent->label : displayNameForAgentId(agent_id);
        std::string role = agent ? agent->role : "worker";
        std::string cwd = wf_->target_project_path.empty() ? "." : wf_->target_project_path;
        std::string process_id = ensureAgentSession(agent_id, label, role, cwd);
        if (process_id.empty()) {
            if (automatic_only) {
                const std::string failure_detail = codexStartupPauseDetail(agent_id);
                it->second.detail = failure_detail;
                it->second.wait_for_network = !wf_->network_available;
                if (shouldConsumeAutomaticResumeAttempt(
                        wf_->trust_status, wf_->mcp_status, failure_detail)) {
                    it->second.resume_attempts += 1;
                    if (it->second.resume_attempts >= kMaxAutomaticResumeAttempts) {
                        exhaust_retry(label);
                    } else {
                        it->second.next_retry_tick =
                            now_tick + automaticResumeRetryDelayMs(it->second.resume_attempts);
                        updateAgentStatus(agent_id, "paused");
                    }
                } else {
                    it->second.next_retry_tick =
                        now_tick + automaticResumeRetryDelayMs(it->second.resume_attempts);
                    updateAgentStatus(agent_id, "paused");
                }
            } else {
                preserveCodexPromptForRetry(agent_id, label, pending.prompt, pending.tag);
            }
            continue;
        }
        if (!queueRuntimePrompt(process_id, pending.prompt, pending.tag)) {
            if (automatic_only) {
                const std::string failure_detail = codexStartupPauseDetail(agent_id);
                it->second.detail = failure_detail;
                it->second.wait_for_network = !wf_->network_available;
                if (shouldConsumeAutomaticResumeAttempt(
                        wf_->trust_status, wf_->mcp_status, failure_detail)) {
                    it->second.resume_attempts += 1;
                    if (it->second.resume_attempts >= kMaxAutomaticResumeAttempts) {
                        exhaust_retry(label);
                    } else {
                        it->second.next_retry_tick =
                            now_tick + automaticResumeRetryDelayMs(it->second.resume_attempts);
                        updateAgentStatus(agent_id, "paused");
                    }
                } else {
                    it->second.next_retry_tick =
                        now_tick + automaticResumeRetryDelayMs(it->second.resume_attempts);
                    updateAgentStatus(agent_id, "paused");
                }
            } else {
                preserveCodexPromptForRetry(agent_id, label, pending.prompt, pending.tag);
            }
            continue;
        }

        ++wf_->token_metrics.total_agent_calls;
        std::wstring notice = L"Resuming " + label + L" after ";
        if (automatic_only) {
            if (pending.wait_for_network) {
                notice += L"network connectivity recovered.";
            } else {
                notice += L"a transient CLI exec failure.";
            }
        } else {
            notice += trigger_source + L" requested continuation.";
        }
        addChatLine(L"System", notice, kDimText);

        if (isLeaderId(agent_id)) {
            updateAgentStatus(agent_id, leaderBaselineStatus(agent_id));
        } else if (isPrimaryWorkerId(agent_id)) {
            auto state_it = wf_->worker_subplan_states.find(agent_id);
            if (state_it != wf_->worker_subplan_states.end()) {
                if (wf_->worker_finished[agent_id]) {
                    updateAgentStatus(agent_id, "done");
                } else if (state_it->second.synthesis_started) {
                    updateAgentStatus(agent_id, "synthesizing");
                } else if (state_it->second.subworkers_launched) {
                    updateAgentStatus(agent_id, "supervising");
                } else {
                    updateAgentStatus(agent_id, "planning");
                }
            } else {
                updateAgentStatus(agent_id, "working");
            }
        } else if (isSubworkerId(agent_id)) {
            updateAgentStatus(agent_id, "working");
        } else {
            updateAgentStatus(agent_id, "working");
        }

        wf_->pending_agent_resumes.erase(agent_id);
        ++resumed;
    }
    return resumed;
}

void AppWindow::monitorConnectivityAndResume() {
    // Only probe when there's a reason to: either we think the network is down,
    // or there are agents waiting for connectivity.  When the network is healthy
    // and nothing is waiting, skip the (expensive) HTTP probe entirely.
    bool have_waiting_resumes = false;
    for (const auto& [id, pending] : wf_->pending_agent_resumes) {
        if (pending.wait_for_network) {
            have_waiting_resumes = true;
            break;
        }
    }
    if (wf_->network_available && !have_waiting_resumes) {
        return;
    }

    // Skip if a background probe is already in flight.
    if (network_probe_in_flight_.exchange(true)) {
        return;
    }

    HWND hwnd = hwnd_;
    std::thread([this, hwnd]() {
        try {
            bool raw_online = probeNetworkAvailability();
            // Post result back to the UI thread вЂ” WPARAM carries the probe result.
            PostMessageW(hwnd, WM_NETWORK_RESULT, raw_online ? 1 : 0, 0);
        } catch (...) {
            appendRunLogEvent("network_probe_thread_exception", describeCurrentException());
        }
    }).detach();
}

void AppWindow::recoverCompletedOperationalWorkersFromArtifacts() {
    if (wf_->phase != Phase::Execution || wf_->worker_subplan_states.empty()) {
        return;
    }

    const unsigned long long now = static_cast<unsigned long long>(GetTickCount64());
    const unsigned long long interval_ms = envUnsignedLongLongOrDefault(
        "WIZARD_TEAM_APP_ARTIFACT_RECOVERY_POLL_MS",
        5000ULL);
    if (last_artifact_recovery_tick_ != 0 &&
        now > last_artifact_recovery_tick_ &&
        now - last_artifact_recovery_tick_ < interval_ms) {
        return;
    }
    last_artifact_recovery_tick_ = now;

    const unsigned long long wait_threshold_ms = envUnsignedLongLongOrDefault(
        "WIZARD_TEAM_APP_ARTIFACT_RECOVERY_SERVER_WAIT_MS",
        60000ULL);

    std::vector<std::filesystem::path> candidate_dirs;
    if (auto work_only_in = extractWorkOnlyInPath(wf_->current_task_utf8)) {
        candidate_dirs.push_back(*work_only_in);
    }
    if (!trimCopy(wf_->target_project_path).empty()) {
        candidate_dirs.push_back(std::filesystem::u8path(wf_->target_project_path));
    }
    std::error_code cwd_ec;
    candidate_dirs.push_back(std::filesystem::current_path(cwd_ec));

    for (const auto& [worker_id, subplan] : wf_->worker_subplan_states) {
        if (!isPrimaryWorkerId(worker_id) ||
            !subplan.execute_directly ||
            subplan.subworkers_launched ||
            subplan.synthesis_started ||
            wf_->worker_finished[worker_id] ||
            wf_->last_completed_response.contains(worker_id) ||
            wf_->completion_review_states.contains(worker_id)) {
            continue;
        }

        const auto snap = agentProcessSnapshot(worker_id);
        if (!snap.exists || !snap.awaiting_response || !snap.waiting_for_server_reply ||
            snap.server_wait_ms < wait_threshold_ms) {
            continue;
        }

        const std::string contract = subplan.assignment + "\n" + subplan.plan;
        const std::string output_value = extractCommandOptionValue(contract, "--output");
        if (output_value.empty()) {
            continue;
        }
        const int expected_lines = std::max(
            1,
            extractCommandOptionInt(contract, "--iterations").value_or(1));
        std::filesystem::path output_path = std::filesystem::u8path(output_value);
        if (output_path.is_relative()) {
            std::filesystem::path resolved;
            for (const auto& dir : candidate_dirs) {
                if (dir.empty()) {
                    continue;
                }
                std::error_code exists_ec;
                const std::filesystem::path candidate = dir / output_path;
                if (std::filesystem::exists(candidate, exists_ec) && !exists_ec) {
                    resolved = candidate;
                    break;
                }
            }
            if (resolved.empty()) {
                continue;
            }
            output_path = resolved;
        }

        std::ifstream input(output_path, std::ios::binary);
        if (!input) {
            continue;
        }
        std::string line;
        std::string last_line;
        int line_count = 0;
        while (std::getline(input, line)) {
            if (!line.empty() && line.back() == '\r') {
                line.pop_back();
            }
            last_line = line;
            ++line_count;
        }
        if (line_count < expected_lines || trimCopy(last_line).empty()) {
            continue;
        }

        std::error_code ec;
        const std::uintmax_t byte_size = std::filesystem::file_size(output_path, ec);
        const auto write_time = std::filesystem::last_write_time(output_path, ec);
        std::ostringstream summary;
        summary << "Recovered completed exact-command worker lane from the owned artifact after "
                << (snap.server_wait_ms / 1000ULL)
                << "s waiting for the Codex server reply.\n\n"
                << "`" << utf8PathString(output_path.filename()) << "`\n"
                << "- Line count: " << line_count << "\n"
                << "- Expected line count: " << expected_lines << "\n"
                << "- Last line: `" << last_line << "`\n";
        if (!ec) {
            summary << "- Byte size: " << byte_size << "\n"
                    << "- Last write tick: " << write_time.time_since_epoch().count() << "\n";
        }
        summary << "\nThe assigned command had already produced the required output file, so Team App used the artifact evidence instead of leaving the lane stuck in `working`.";

        (void)abortStalledAgent(worker_id, "completed artifact recovered while Codex reply was stalled");
        ctrl_.handleCompletedPrompt(
            worker_id,
            worker_id + "-task-artifact-recovery",
            summary.str());
        appendRunLogEvent("artifact_worker_recovered", worker_id);
    }
}

// maybeRecoverStalledAgents вЂ” moved to TeamWorkflowController::recoverStalledAgents (Step 5g)

bool AppWindow::agentHasActiveOrPendingTurn(const std::string& agent_id) const {
    if (agent_id.empty()) {
        return false;
    }
    if (hasPendingResume(agent_id)) {
        return true;
    }

    AgentProcess* proc = latestProcessForAgent(agent_id);
    if (!proc) {
        return false;
    }
    if (proc->hasFinishedRun() && !proc->completionHandled) {
        return true;
    }
    return proc->hasActiveOrQueuedTurn();
}

// buildLeaderSupervisionProgressMarker вЂ” moved to TeamWorkflowController (Step 5g)


std::string AppWindow::buildOversightPromptFor(const std::string& supervisor_id) const {
    std::vector<std::string> children = superviseeIds(supervisor_id);
    std::ostringstream prompt;
    prompt
        << "You are " << promptIdentityForAgent(supervisor_id) << " supervising a live Wizard Team App run.\n"
        << "Current phase: " << currentPhaseLabel() << ".\n"
        << strictSupervisionRules() << "\n";

    if (wf_->phase == Phase::Execution) {
        if (isLeaderId(supervisor_id)) {
            if (wf_->run_mode == TeamRunMode::Simple) {
                prompt
                    << "Simple mode is active. Review the executor progress below and decide whether they should keep going, be redirected, or be stopped and restarted with a better instruction.\n\n";
                if (!children.empty()) {
                    prompt
                        << "Return exactly one line in one of these formats:\n"
                        << children.front() << ": CONTINUE\n"
                        << children.front() << ": REDIRECT | <replacement instruction>\n"
                        << children.front() << ": STOP | <replacement instruction>\n\n";
                }
                prompt
                    << "Use REDIRECT or STOP when the executor is drifting, blocked, over-researching, or taking too long without producing the concrete requested artifact. "
                    << "Treat paused CLI failures as blocked. The app will retry transient CLI failures automatically when possible, so only redirect or stop when the work itself should change. "
                    << "Return only the executor directive line. No extra prose.\n\n";
            } else {
                std::string peer_id = peerLeaderId(supervisor_id);
                const TreeAgent* peer_agent = findTreeAgent(wf_->tree_agents, peer_id);
                auto* peer_proc = peer_id.empty() ? nullptr : latestProcessForAgent(peer_id);
                std::string peer_transcript = tailExcerpt(buildAgentTranscript(peer_id), 2000);
                std::string peer_status = peer_agent ? peer_agent->status : "unknown";
                std::string peer_attention = buildAgentAttentionSummary(peer_id);
                if (peer_proc && peer_proc->awaitingResponse()) {
                    peer_status += " (active)";
                }

                prompt
                    << "Review the worker progress below and decide whether each worker should keep going, be redirected, or be stopped and restarted with a better instruction.\n\n"
                    << "For each worker output exactly one line in one of these formats:\n"
                    << "worker-1: CONTINUE\n"
                    << "worker-2: REDIRECT | <replacement instruction>\n"
                    << "worker-3: STOP | <replacement instruction>\n\n"
                    << "After the worker lines you may optionally add one line in this format:\n"
                    << "LEADER_NOTE | <short corrective note for " << promptIdentityForAgent(peer_id) << ">\n\n"
                    << "Use REDIRECT or STOP when a worker is drifting, over-researching, blocked, or taking too long without producing the concrete requested artifact. "
                    << "Treat paused CLI failures and workers stuck in sub-planning without launching subworkers as blocked. "
                    << "The app will retry transient CLI failures automatically when possible, so only redirect or stop when the work itself should change. "
                    << "Use LEADER_NOTE when the other leader is missing a concrete risk, overcomplicating the work, or should change emphasis. "
                    << "Do not tell the other leader to stop. "
                    << "Return only the worker lines and an optional LEADER_NOTE line. No extra prose.\n\n";

                prompt << "Peer leader state:\n";
                prompt << "=== " << promptIdentityForAgent(peer_id) << " ===\n";
                prompt << "status: " << peer_status << "\n";
                prompt << "status_reason: " << buildAgentStatusReason(peer_id) << "\n";
                appendManagedTerminalPromptBlock(
                    prompt,
                    peer_id,
                    [&](const std::string& agent_id) {
                        return terminalControlSnapshotForAgent(agent_id);
                    },
                    last_terminal_control_action_by_agent_);
                prompt << "attention: " << peer_attention << "\n";
                prompt << "recent_transcript:\n";
                prompt << (peer_transcript.empty() ? "<no transcript yet>" : peer_transcript) << "\n\n";
            }
        } else {
            prompt
                << "Review the subworker progress below and decide whether each subworker should keep going, be redirected, or be stopped and restarted with a better instruction.\n\n"
                << "Use the exact child ids shown below when you answer, for example:\n";
            for (const auto& child_id : children) {
                prompt << child_id << ": CONTINUE\n";
            }
            prompt << "\nUse REDIRECT or STOP when a subworker is drifting, blocked, or taking too long without producing the requested artifact. "
                   << "Treat paused CLI failures as blocked. The app retries transient CLI failures automatically when possible, so only redirect or stop when the work itself should change. "
                   << "Return only the subworker directive lines. No extra prose.\n\n";
            if (auto it = wf_->worker_subplan_states.find(supervisor_id); it != wf_->worker_subplan_states.end()) {
                prompt << "Your assignment from Erasmus:\n" << it->second.assignment << "\n\n";
                prompt << "Your approved sub-plan:\n" << it->second.plan << "\n\n";
            }
        }

        prompt << buildOriginalTaskBlock(*wf_) << "\n\n";
        prompt << "Current supervisee state:\n";
        for (const auto& child_id : children) {
            auto* proc = latestProcessForAgent(child_id);
            unsigned long long run_ms = proc ? proc->runDurationMs() : 0;
            unsigned long long idle_ms = proc ? proc->idleDurationMs() : 0;
            bool done = wf_->worker_finished.contains(child_id) && wf_->worker_finished.at(child_id);
            const TreeAgent* child = findTreeAgent(wf_->tree_agents, child_id);
            std::string transcript = tailExcerpt(buildAgentTranscript(child_id), 2000);

            prompt << "=== " << child_id << " ===\n";
            prompt << "status: " << (done ? "done" : (child ? child->status : (proc && proc->awaitingResponse() ? "running" : "idle"))) << "\n";
            prompt << "status_reason: " << buildAgentStatusReason(child_id) << "\n";
            appendManagedTerminalPromptBlock(
                prompt,
                child_id,
                [&](const std::string& agent_id) {
                    return terminalControlSnapshotForAgent(agent_id);
                },
                last_terminal_control_action_by_agent_);
            if (run_ms > 0) {
                prompt << "run_seconds: " << (run_ms / 1000) << "\n";
            }
            if (idle_ms > 0) {
                prompt << "idle_seconds: " << (idle_ms / 1000) << "\n";
            }
            auto retry_it = wf_->worker_redirects_without_progress.find(child_id);
            int retries = retry_it == wf_->worker_redirects_without_progress.end() ? 0 : retry_it->second;
            prompt << "redirects_without_progress: " << retries << "\n";
            prompt << "attention: " << buildAgentAttentionSummary(child_id) << "\n";
            if (isPrimaryWorkerId(child_id)) {
                if (auto state_it = wf_->worker_subplan_states.find(child_id); state_it != wf_->worker_subplan_states.end()) {
                    prompt << "subplan_present: " << (!state_it->second.plan.empty() ? "yes" : "no") << "\n";
                    prompt << "subworkers_launched: " << (state_it->second.subworkers_launched ? "yes" : "no") << "\n";
                    prompt << "worker_review_round: " << state_it->second.review_round << "\n";
                }
            }
            prompt << "recent_transcript:\n";
            prompt << (transcript.empty() ? "<no transcript yet>" : transcript) << "\n\n";
        }
        return prompt.str();
    }

    std::string peer_id = peerLeaderId(supervisor_id);
    const TreeAgent* peer_agent = findTreeAgent(wf_->tree_agents, peer_id);
    auto* peer_proc = peer_id.empty() ? nullptr : latestProcessForAgent(peer_id);
    std::string peer_transcript = tailExcerpt(buildAgentTranscript(peer_id), 2000);
    std::string peer_status = peer_agent ? peer_agent->status : "unknown";
    std::string peer_attention = buildAgentAttentionSummary(peer_id);
    if (peer_proc && peer_proc->awaitingResponse()) {
        peer_status += " (active)";
    }

    prompt
        << "Focus on the other leader's current work and decide whether they need a non-blocking corrective note.\n"
        << strictSupervisionRules() << "\n"
        << "Output exactly one line in one of these formats:\n"
        << "LEADER_NOTE | <short corrective note for " << promptIdentityForAgent(peer_id) << ">\n"
        << "LEADER_NOTE | NONE\n\n"
        << "Do not tell the other leader to stop; give a concise adjustment they can incorporate on their next step.\n\n"
        << buildOriginalTaskBlock(*wf_) << "\n\n"
        << "Peer leader state:\n"
        << "=== " << promptIdentityForAgent(peer_id) << " ===\n"
        << "status: " << peer_status << "\n"
        << "status_reason: " << buildAgentStatusReason(peer_id) << "\n";
    appendManagedTerminalPromptBlock(
        prompt,
        peer_id,
        [&](const std::string& agent_id) {
            return terminalControlSnapshotForAgent(agent_id);
        },
        last_terminal_control_action_by_agent_);
    prompt
        << "attention: " << peer_attention << "\n"
        << "recent_transcript:\n"
        << (peer_transcript.empty() ? "<no transcript yet>" : peer_transcript) << "\n";
    return prompt.str();
}

void AppWindow::requestEranaWarmup() {
    if (!wf_->erana_enabled) return;
    if (trimCopy(wf_->current_task_utf8).empty()) {
        return;
    }
    std::string context;
    if (!trimCopy(wf_->target_project_path).empty()) {
        context += "Target project path:\n" + wf_->target_project_path;
    }
    if (!trimCopy(wf_->project_summary).empty()) {
        if (!context.empty()) {
            context += "\n\n";
        }
        context += "Known project summary:\n" + wf_->project_summary;
    }
    maybeRequestEranaCommentary(
        "warmup-task",
        "Initial task warm-up before Erasmus plans",
        wf_->current_task_utf8,
        context);
}

void AppWindow::dispatchInitialErasmusPlanIfReady(bool force) {
    if (!wf_->initial_erasmus_plan_pending || trimCopy(wf_->pending_initial_erasmus_plan_prompt).empty()) {
        return;
    }

    const TreeAgent* erana_agent = findTreeAgent(wf_->tree_agents, kEranaId);
    bool erana_unavailable = erana_agent && erana_agent->status == "unavailable";
    bool has_task_advice = wf_->erana_advice_by_scope.contains("task");
    unsigned long long now_tick = static_cast<unsigned long long>(GetTickCount64());
    if (!force && !has_task_advice && !erana_unavailable && wf_->initial_erana_warmup_deadline_tick != 0) {
        if (now_tick <= wf_->initial_erana_warmup_deadline_tick) {
            return;
        }
    }

    std::string prompt = wf_->pending_initial_erasmus_plan_prompt +
        team_app::buildOptionalEranaAdvisory(*wf_, { "task", "plan" });
    wf_->pending_initial_erasmus_plan_prompt.clear();
    wf_->initial_erasmus_plan_pending = false;
    wf_->initial_erana_warmup_deadline_tick = 0;
    ctrl_.routePromptToAgent("erasmus", prompt, false, "erasmus-plan");
}

// buildOptionalEranaAdvisory вЂ” moved to team_prompt_builder.cpp

void AppWindow::maybeRequestEranaCommentary(const std::string& stage_tag,
                                            const std::string& subject_label,
                                            const std::string& plan_text,
                                            const std::string& extra_context) {
    if (!wf_->erana_enabled) return;
    if (trimCopy(plan_text).empty()) {
        return;
    }
    const TreeAgent* EranaAgent = findTreeAgent(wf_->tree_agents, kEranaId);
    if (!EranaAgent) {
        return;
    }
    if (auto* proc = latestProcessForAgent(kEranaId); proc && proc->awaitingResponse()) {
        return;
    }

    std::ostringstream prompt;
    prompt
        << "You are Erana, a good witch in Wizard Team App.\n"
        << "You are an optional advisory overseer only. Do not block the work, do not ask the team to stop, and do not issue hard directives.\n"
        << "Comment on the planning or review stage below with concise optional suggestions the team may adopt or ignore.\n"
        << "Keep the answer short: at most three bullets, or one short paragraph if the plan is already sound.\n"
        << "Focus on code quality, optimization, verification quality, or safer implementation details.\n"
        << "If Gemini is unavailable, say so plainly in one line.\n\n"
        << buildOriginalTaskBlock(*wf_) << "\n\n"
        << "Stage label:\n" << subject_label << "\n\n"
        << "Stage artifact text:\n" << plan_text;
    if (!trimCopy(extra_context).empty()) {
        prompt << "\n\nSupporting context:\n" << extra_context;
    }
    ctrl_.routePromptToAgent(kEranaId, prompt.str(), false, "Erana-comment-" + stage_tag);
}

bool AppWindow::maybeRunEranaAdvisoryPass() {
    if (!wf_->erana_enabled) return false;
    if (wf_->run_mode != TeamRunMode::Full || wf_->phase != Phase::Execution) {
        return false;
    }
    const TreeAgent* EranaAgent = findTreeAgent(wf_->tree_agents, kEranaId);
    if (!EranaAgent) {
        return false;
    }
    if (auto* proc = latestProcessForAgent(kEranaId); proc && proc->awaitingResponse()) {
        return false;
    }

    unsigned long long now_tick = static_cast<unsigned long long>(GetTickCount64());
    const unsigned long long interval_ms =
        envUnsignedLongLongOrDefault("WIZARD_TEAM_APP_ERANA_PERIODIC_MS", 600000ULL);
    if (wf_->last_erana_periodic_comment_tick != 0 &&
        now_tick > wf_->last_erana_periodic_comment_tick &&
        now_tick - wf_->last_erana_periodic_comment_tick < interval_ms) {
        return false;
    }

    for (int worker_index = 1; worker_index <= kWorkerCount; ++worker_index) {
        std::string worker_id = "worker-" + std::to_string(worker_index);
        for (int subworker_index = 1; subworker_index <= 3; ++subworker_index) {
            std::string subworker_id = worker_id + "-subworker-" + std::to_string(subworker_index);
            if (wf_->worker_finished[subworker_id]) {
                continue;
            }
            std::string transcript = tailExcerpt(buildAgentTranscript(subworker_id), 1600);
            if (trimCopy(transcript).empty()) {
                continue;
            }
            auto plan_it = wf_->worker_subplan_states.find(worker_id);
            std::string assignment =
                plan_it == wf_->worker_subplan_states.end() ? std::string{} : extractSubworkerSection(plan_it->second.plan, subworker_index);
            maybeRequestEranaCommentary(
                "periodic-" + subworker_id,
                promptIdentityForAgent(subworker_id) + " active work",
                transcript,
                "This is a sparse periodic advisory glance at an active subworker. Offer only optional optimization, code-quality, or verification suggestions.\n\nAssigned slice:\n" + assignment);
            wf_->last_erana_periodic_comment_tick = now_tick;
            return true;
        }
    }
    return false;
}

// maybeRunOversight, applySupervisorDirectives вЂ” moved to TeamWorkflowController (Step 5f).

bool AppWindow::applyPeerLeaderNote(const std::string& leader_id, const std::string& response) {
    std::optional<std::string> note = parsePeerLeaderNote(response);
    if (!note || note->empty()) {
        return false;
    }

    std::string target_id = peerLeaderId(leader_id);
    if (target_id.empty()) {
        return false;
    }

    std::string normalized_note = normalizeSupervisorInstruction(*note);
    size_t transcript_size = buildAgentTranscript(target_id).size();
    size_t last_size = 0;
    if (auto it = wf_->leader_transcript_size_at_note.find(leader_id); it != wf_->leader_transcript_size_at_note.end()) {
        last_size = it->second;
    }

    bool made_meaningful_progress =
        transcript_size >= last_size + kMeaningfulSupervisorProgressBytes;
    bool note_changed = wf_->leader_last_peer_note[leader_id] != normalized_note;
    if (!made_meaningful_progress && !note_changed) {
        return false;
    }

    std::string peer_prompt =
        "Peer supervision note from " + promptIdentityForAgent(leader_id) + " inside Wizard Team App.\n\n"
        "Do not stop your current work. Adjust your next step to account for this note if it is valid:\n" +
        *note + "\n\n"
        "Current phase: " + currentPhaseLabel() + "\n"
        "Original task:\n" + wf_->current_task_utf8 +
        "\n\nAcknowledge the note briefly, then continue the work appropriate for your current phase.";

    ctrl_.routePromptToAgent(target_id, peer_prompt, false,
        "leader-note-" + leader_id + "-to-" + target_id);
    wf_->leader_transcript_size_at_note[leader_id] = transcript_size;
    wf_->leader_last_peer_note[leader_id] = normalized_note;
    addChatLine(L"System",
        displayNameForAgentId(leader_id) + L" sent a supervision note to " + displayNameForAgentId(target_id) + L".",
        kDimText);
    return true;
}

std::string AppWindow::ensureAgentSession(const std::string& id, const std::wstring& label,
                                          const std::string& role, const std::string& cwd) {
    LaunchProfile profile = profileForAgent(id);
    if (!usesInteractiveAgentSession(profile)) {
        return {};
    }
    if (isExecPreset(profile.preset) && !ensureCodexEnvironment(profile, cwd)) {
        return {};
    }

    if (auto* current = latestProcessForAgent(id)) {
        if (!current->isDone()) {
            if (launchProfileNeedsFreshSession(current->launch_profile, profile) &&
                !current->awaitingResponse()) {
                current->kill();
                {
                    std::lock_guard lock(current->outputMutex);
                    current->status = AgentStatus::Done;
                    current->completionHandled = true;
                }
            } else {
                current->applyLaunchProfile(profile);
                return current->id;
            }
        }
    }

    std::string spawn_id = latestProcessForAgent(id) ? nextTag(id + "-session") : id;
    std::string process_id = spawnRuntimeSession(spawn_id, role, label, profile, "", cwd);
    if (process_id.empty()) {
        if (AgentProcess* failed = latestProcessForAgent(id)) {
            std::string detail = failed->startupFailureDetail();
            if (detail.empty()) {
                if (std::optional<FailedRun> failed_run = failed->failedRun();
                    failed_run && !failed_run->detail.empty()) {
                    detail = failed_run->detail;
                }
            }
            if (!detail.empty()) {
                runtime_dispatch_failure_details_[id] = std::move(detail);
            }
        }
        return {};
    }
    runtime_dispatch_failure_details_.erase(id);
    AgentProcess* proc = runtimeSessionByProcessId(process_id);
    if (proc && proc->status != AgentStatus::Error && proc->isInteractive()) {
        ++wf_->token_metrics.interactive_sessions;
    }
    return process_id;
}

bool AppWindow::dispatchPromptToRuntime(const std::string& agent_id,
                                        const std::string& prompt,
                                        const std::string& tag,
                                        const std::string& role,
                                        const std::string& cwd,
                                        bool fresh_context,
                                        bool prioritize) {
    const TreeAgent* agent = findTreeAgent(wf_->tree_agents, agent_id);
    std::wstring label = agent ? agent->label : displayNameForAgentId(agent_id);
    LaunchProfile profile = profileForAgent(agent_id);
    runtime_dispatch_failure_details_.erase(agent_id);

    if (usesInteractiveAgentSession(profile)) {
        std::string process_id = ensureAgentSession(agent_id, label, role, cwd);
        if (process_id.empty()) {
            return false;
        }
        bool resume_context = !fresh_context;
        if (!queueRuntimePrompt(process_id, prompt, tag, resume_context, prioritize)) {
            if (AgentProcess* proc = runtimeSessionByProcessId(process_id)) {
                std::string detail = proc->startupFailureDetail();
                if (detail.empty()) {
                    if (std::optional<FailedRun> failed = proc->failedRun();
                        failed && !failed->detail.empty()) {
                        detail = failed->detail;
                    }
                }
                if (!detail.empty()) {
                    runtime_dispatch_failure_details_[agent_id] = std::move(detail);
                }
            }
            return false;
        }
        runtime_dispatch_failure_details_.erase(agent_id);
    } else {
        std::string proc_id = agent_id + "-" + tag;
        wf_->legacy_prompt_tags[proc_id] = tag;
        wf_->legacy_prompt_agents[proc_id] = agent_id;
        wf_->legacy_prompt_bodies[proc_id] = prompt;
        spawnRuntimeSession(proc_id, role, label, profile, wrapPromptForMarkers(prompt, tag), cwd);
    }
    return true;
}

void AppWindow::resetTerminalSelectionTracking() {
    terminal_selection_source_ = TerminalSelectionSource::Auto;
    terminal_execution_autofocus_done_ = false;
}

void AppWindow::markTerminalSelectionManual() {
    restored_terminal_selection_lock_.clear();
    terminal_selection_source_ = TerminalSelectionSource::Manual;
    terminal_execution_autofocus_done_ = true;
}

void AppWindow::markTerminalSelectionRestored(const std::string& agent_id) {
    const std::string trimmed = trimCopy(agent_id);
    restored_terminal_selection_lock_ = trimmed;
    terminal_selection_source_ = trimmed.empty()
        ? TerminalSelectionSource::Auto
        : TerminalSelectionSource::Restored;
    terminal_execution_autofocus_done_ = !trimmed.empty();
}

bool AppWindow::shouldAutoFocusTerminalRoute(const std::string& agent_id) const {
    const std::string routed = trimCopy(agent_id);
    if (routed.empty()) {
        return false;
    }
    if (terminal_selection_source_ != TerminalSelectionSource::Auto ||
        terminal_execution_autofocus_done_) {
        return false;
    }
    if (selected_terminal_agent_id_.empty() || selected_terminal_agent_id_ == routed) {
        return true;
    }
    if (!findTreeAgent(wf_->tree_agents, selected_terminal_agent_id_)) {
        return true;
    }
    return !isLeaderId(routed) && isLeaderId(selected_terminal_agent_id_);
}

void AppWindow::onTerminalAgentRouted(const std::string& agent_id) {
    if (!restored_terminal_selection_lock_.empty() &&
        !findTreeAgent(wf_->tree_agents, restored_terminal_selection_lock_)) {
        restored_terminal_selection_lock_.clear();
        if (terminal_selection_source_ == TerminalSelectionSource::Restored) {
            resetTerminalSelectionTracking();
        }
    }

    bool sync_tree_selection = false;
    if (!restored_terminal_selection_lock_.empty() &&
        findTreeAgent(wf_->tree_agents, restored_terminal_selection_lock_)) {
        selected_terminal_agent_id_ = restored_terminal_selection_lock_;
    } else if (shouldAutoFocusTerminalRoute(agent_id)) {
        selected_terminal_agent_id_ = agent_id;
        selected_agent_id_ = agent_id;
        terminal_execution_autofocus_done_ = true;
        sync_tree_selection = true;
    } else if (selected_terminal_agent_id_.empty()) {
        selected_terminal_agent_id_ = agent_id;
        selected_agent_id_ = agent_id;
        terminal_execution_autofocus_done_ = !isLeaderId(agent_id);
        sync_tree_selection = true;
    }
    syncTerminalTabs();
    if (sync_tree_selection) {
        if (HTREEITEM item = findTreeItemById(tree_view_, TreeView_GetRoot(tree_view_), agent_id)) {
            suppress_tree_selection_ = true;
            TreeView_SelectItem(tree_view_, item);
            suppress_tree_selection_ = false;
        }
    }
    updateTerminalSelection(current_tab_ == 1);
}
void AppWindow::spawnWorkers(const std::string& erasmusPlan) {
    ctrl_.spawnWorkers(erasmusPlan);
}

void AppWindow::launchWorkerPlanning(const std::string& worker_id) {
    ctrl_.launchWorkerPlanning(worker_id);
}

void AppWindow::startWorkerSubplanReview(const std::string& worker_id) {
    ctrl_.startWorkerSubplanReview(worker_id);
}

void AppWindow::startCompletionReview(const std::string& subject_id) {
    ctrl_.startCompletionReview(subject_id);
}

bool AppWindow::areAllSubworkersDone(const std::string& worker_id) const {
    return ctrl_.areAllSubworkersDone(worker_id);
}

void AppWindow::onSubworkersDone(const std::string& worker_id) {
    ctrl_.onSubworkersDone(worker_id);
}

void AppWindow::onWorkersDone() {
    ctrl_.onWorkersDone();
}

bool AppWindow::demoteToExecutionPhase(const std::string& reason, const std::wstring& message) {
    return ctrl_.demoteToExecutionPhase(reason, team_app::toUtf8(message));
}

void AppWindow::onSynthesisDone(const std::string& synthesis) {
    ctrl_.onSynthesisDone(synthesis);
}

void AppWindow::updateAgentStatus(const std::string& idPrefix, const std::string& newStatus) {
    ctrl_.updateAgentStatus(idPrefix, newStatus);
}

void AppWindow::handleCompletedPrompt(const std::string& process_id, const CompletedPrompt& raw_prompt) {
    AgentProcess* proc = runtimeSessionByProcessId(process_id);
    if (!proc) {
        return;
    }

    // Sanitize response so that any non-UTF-8 bytes (e.g. Windows-1252 from
    // ConPTY) are replaced before the string enters JSON-serialized state.
    CompletedPrompt prompt{ raw_prompt.tag, sanitizeUtf8(raw_prompt.response) };
    if (!trimCopy(prompt.response).empty()) {
        wf_->recent_result_summary = tailExcerpt(normalizeWhitespace(prompt.response), 360);
    }
    noteWorkflowActivity("prompt_completed", prompt.tag);

    const std::string base_id = resolveAgentIdForProcess(proc->id);
    proc->clearFailedRun();
    terminal_view_->invalidate();

    // Delegate all tag-based dispatch to the platform-neutral controller.
    ctrl_.handleCompletedPrompt(base_id, prompt.tag, prompt.response);
}

void AppWindow::handleAgentTermination(const std::string& process_id) {
    AgentProcess* proc = runtimeSessionByProcessId(process_id);
    if (!proc) {
        return;
    }

    const std::string base_id = resolveAgentIdForProcess(proc->id);
    if (proc->usesExecTransport()) {
        std::optional<FailedRun> failed = proc->failedRun();
        if (proc->usesExecTransport()) {
            proc->finalizeFinishedRun();
        }
        // Previously suppressed in Phase::Complete вЂ” but user follow-ups dispatch
        // during Complete, and swallowing CLI errors here leaves the user with no
        // signal that the follow-up actually failed. Surface the pause always.
        if (proc->status == AgentStatus::Error) {
            std::wstring label = proc->label.empty() ? displayNameForAgentId(base_id) : proc->label;
            bool online_now = applyNetworkProbeResult(
                wf_->network_available,
                probeNetworkAvailability(),
                wf_->network_probe_failures);
            unsigned long long now_tick = static_cast<unsigned long long>(GetTickCount64());
            wf_->network_available = online_now;
            if (failed && !failed->prompt.empty() && !failed->tag.empty()) {
                if (isNonBlockingLeaderSupervisionTag(base_id, failed->tag)) {
                    proc->clearFailedRun();
                    updateAgentStatus(base_id, leaderBaselineStatus(base_id));
                    if (startsWith(failed->tag, "leader-note-")) {
                        markSupervisorDirty("erasmus");
                        markSupervisorDirty("fenrus");
                    } else {
                        markSupervisorDirty(base_id);
                    }
                    addChatLine(
                        L"System",
                        label +
                            L" supervision turn was interrupted, but it was non-blocking. Team App will rerun leader supervision automatically if it is still needed.",
                        kDimText);
                    return;
                }
                const bool provider_capacity = team_app::looksLikeProviderCapacityFailure(failed->detail);
                bool automatic_retry =
                    !provider_capacity &&
                    (!trimCopy(failed->detail).empty() ||
                     failed->likely_transient ||
                     !online_now ||
                     looksLikeRecoverableCodexExecArgvBug(failed->detail));
                PendingResume pending{
                    .prompt = failed->prompt,
                    .tag = failed->tag,
                    .detail = failed->detail,
                    .wait_for_network = !online_now,
                    .automatic_retry = automatic_retry,
                    .resume_attempts = 0,
                    .queued_tick = now_tick,
                    .next_retry_tick =
                        (automatic_retry && online_now) ? (now_tick + automaticResumeRetryDelayMs(0)) : 0,
                };
                autoFailoverPendingResumeToCodex(base_id, pending, now_tick);
                wf_->pending_agent_resumes[base_id] = pending;
                proc->clearFailedRun();
                std::wstring msg = label + L" paused after a CLI exec failure";
                if (pending.automatic_retry && pending.wait_for_network) {
                    msg += L". The app will retry automatically when network connectivity returns. Leaders will also see the pause during supervision, or you can type 'go on' in Chat or any terminal input.";
                } else if (pending.automatic_retry) {
                    msg += L". The app will retry automatically shortly. Leaders will also see the pause during supervision, or you can type 'go on' in Chat or any terminal input.";
                } else {
                    msg += L". Type 'go on' in Chat or any terminal input to retry this step, or let a leader redirect the work.";
                }
                updateAgentStatus(base_id, "paused");
                markRelevantSupervisorsDirty(base_id);
                addChatLine(L"System", msg, kErrorColor);
            } else {
                addChatLine(L"System", label + L" session failed.", kErrorColor);
                updateAgentStatus(base_id, "error");
            }
        }
        return;
    }

    if (proc->backend == SessionBackend::ConPty && isEranaId(base_id)) {
        std::optional<FailedRun> failed = proc->failedRun();
        if (failed && !trimCopy(failed->detail).empty()) {
            std::string detail = tailExcerpt(trimCopy(failed->detail), 220);
            addChatLine(L"Erana",
                L"Gemini unavailable: " + toWide(detail),
                kDimText,
                true);
            proc->clearFailedRun();
        } else if (proc->status == AgentStatus::Error) {
            addChatLine(L"Erana",
                L"Gemini unavailable: the Gemini CLI session exited unexpectedly.",
                kDimText,
                true);
        }
        updateAgentStatus(base_id, "waiting");
        return;
    }

    if (proc->backend == SessionBackend::LegacyPipe) {
        auto tag_it = wf_->legacy_prompt_tags.find(proc->id);
        if (tag_it != wf_->legacy_prompt_tags.end()) {
            std::string legacy_proc_id = proc->id;
            std::string tag = tag_it->second;
            std::string agent_id_for_proc;
            auto agent_it = wf_->legacy_prompt_agents.find(proc->id);
            if (agent_it != wf_->legacy_prompt_agents.end()) {
                agent_id_for_proc = agent_it->second;
            }
            std::string output;
            {
                std::lock_guard lock(proc->outputMutex);
                output = proc->outputBuffer;
            }

            // Detect error exits: non-zero exit code and no valid tag markers.
            bool has_tags = output.find("<<" + tag + ":BEGIN>>") != std::string::npos &&
                            output.find("<<" + tag + ":END>>") != std::string::npos;
            if (proc->status == AgentStatus::Error && !has_tags) {
                std::wstring label = proc->label.empty()
                    ? displayNameForAgentId(base_id) : proc->label;
                std::string detail = tailExcerpt(trimCopy(output), 300);
                addChatLine(L"System",
                    label + L" legacy pipe process failed (exit " +
                    std::to_wstring(proc->exitCode) + L")." +
                    (detail.empty() ? L"" : L" Output: " + toWide(detail)),
                    kErrorColor);

                // Queue for retry via the same pending-resume mechanism as exec transport.
                // Surfacing errors in Phase::Complete matters for user follow-ups that
                // dispatch after the main run finished.
                if (!agent_id_for_proc.empty()) {
                    unsigned long long now_tick = static_cast<unsigned long long>(GetTickCount64());
                    PendingResume pending{
                        .prompt = wf_->legacy_prompt_bodies[proc->id],
                        .tag = tag,
                        .detail = detail,
                        .wait_for_network = !wf_->network_available,
                        .automatic_retry = false,
                        .resume_attempts = 0,
                        .queued_tick = now_tick,
                        .next_retry_tick = 0,
                    };
                    wf_->pending_agent_resumes[agent_id_for_proc] = pending;
                    updateAgentStatus(agent_id_for_proc, "paused");
                    markRelevantSupervisorsDirty(agent_id_for_proc);
                }
                wf_->legacy_prompt_tags.erase(legacy_proc_id);
                wf_->legacy_prompt_agents.erase(legacy_proc_id);
                wf_->legacy_prompt_bodies.erase(legacy_proc_id);
                return;
            }

            std::string response = output;
            if (auto tagged = extractTaggedText(output, tag)) {
                response = *tagged;
            }
            handleCompletedPrompt(legacy_proc_id, CompletedPrompt{ tag, response });
            wf_->legacy_prompt_tags.erase(legacy_proc_id);
            wf_->legacy_prompt_agents.erase(legacy_proc_id);
            wf_->legacy_prompt_bodies.erase(legacy_proc_id);
            return;
        }
    }

    if (proc->backend == SessionBackend::ConPty && proc->status == AgentStatus::Error) {
        std::wstring label = proc->label.empty() ? displayNameForAgentId(base_id) : proc->label;
        if (std::optional<FailedRun> failed = proc->failedRun();
            failed && !failed->prompt.empty() && !failed->tag.empty()) {
            if (isNonBlockingLeaderSupervisionTag(base_id, failed->tag)) {
                proc->clearFailedRun();
                updateAgentStatus(base_id, leaderBaselineStatus(base_id));
                if (startsWith(failed->tag, "leader-note-")) {
                    markSupervisorDirty("erasmus");
                    markSupervisorDirty("fenrus");
                } else {
                    markSupervisorDirty(base_id);
                }
                addChatLine(
                    L"System",
                    label +
                        L" supervision turn was interrupted, but it was non-blocking. Team App will rerun leader supervision automatically if it is still needed.",
                    kDimText);
                return;
            }
            if (!failed->detail.empty()) {
                runtime_dispatch_failure_details_[base_id] = failed->detail;
            }
            preserveCodexPromptForRetry(base_id, label, failed->prompt, failed->tag);
            proc->clearFailedRun();
            markRelevantSupervisorsDirty(base_id);
        } else {
            addChatLine(L"System", label + L" terminal session exited unexpectedly.", kErrorColor);
            updateAgentStatus(base_id, "error");
        }
    }
}

// в”Ђв”Ђ Self-rebuild: exit в†’ build в†’ relaunch в”Ђв”Ђв”Ђв”Ђв”Ђв”Ђв”Ђв”Ђв”Ђв”Ђв”Ђв”Ђв”Ђв”Ђв”Ђв”Ђв”Ђв”Ђв”Ђв”Ђв”Ђв”Ђв”Ђв”Ђв”Ђ
void AppWindow::scheduleSelfRebuild() {
    std::filesystem::path repo_root = resolveRepoRoot();
    if (repo_root.empty()) {
        addChatLine(L"System", L"Self-rebuild failed: could not locate the Wizard Erasmus repo root.", kErrorColor);
        return;
    }

    // 1. Persist session state so we can resume after relaunch.
    persistRestorableSessionState(true);
    std::filesystem::path state_path = restore_state_path_;
    if (state_path.empty() || !std::filesystem::exists(state_path)) {
        addChatLine(L"System", L"Self-rebuild failed: could not save session state.", kErrorColor);
        return;
    }

    // 2. Resolve paths.
    std::filesystem::path exe_path = std::filesystem::path(repo_root) / "build" / "wizard_team_app.exe";
    std::filesystem::path prev_exe = exe_path;
    prev_exe.replace_extension(".prev.exe");
    std::filesystem::path build_log = repo_root / "build" / "self_rebuild.log";
    std::filesystem::path script_path = repo_root / "build" / "self_rebuild.cmd";

    // 3. Write the rebuild batch script.
    //    It waits for us to exit, backs up the exe, builds, and relaunches.
    DWORD our_pid = GetCurrentProcessId();
    std::ofstream script(script_path, std::ios::binary | std::ios::trunc);
    if (!script) {
        addChatLine(L"System", L"Self-rebuild failed: could not write rebuild script.", kErrorColor);
        return;
    }
    script
        << "@echo off\r\n"
        << "echo Wizard Team App self-rebuild starting...\r\n"
        << "echo Waiting for PID " << our_pid << " to exit...\r\n"
        << ":wait\r\n"
        << "tasklist /FI \"PID eq " << our_pid << "\" 2>NUL | find /I \"" << our_pid << "\" >NUL\r\n"
        << "if not errorlevel 1 (\r\n"
        << "    timeout /t 1 /nobreak >NUL\r\n"
        << "    goto wait\r\n"
        << ")\r\n"
        << "echo Process exited. Backing up current exe...\r\n"
        << "if exist \"" << exe_path.string() << "\" (\r\n"
        << "    copy /Y \"" << exe_path.string() << "\" \"" << prev_exe.string() << "\" >NUL 2>&1\r\n"
        << ")\r\n"
        << "echo Building...\r\n"
        << "cd /d \"" << repo_root.string() << "\"\r\n"
        << "cmake --build build --target wizard_team_app_console > \"" << build_log.string() << "\" 2>&1\r\n"
        << "if errorlevel 1 goto build_failed\r\n"
        << "cmake --build build --target wizard_team_app >> \"" << build_log.string() << "\" 2>&1\r\n"
        << "if errorlevel 1 goto build_failed\r\n"
        << "goto build_ok\r\n"
        << ":build_failed\r\n"
        << "if errorlevel 1 (\r\n"
        << "    echo Build FAILED. Relaunching previous build...\r\n"
        << "    if exist \"" << prev_exe.string() << "\" (\r\n"
        << "        start \"\" \"" << prev_exe.string() << "\" --restore-run \"" << state_path.string() << "\" --build-failed \"" << build_log.string() << "\"\r\n"
        << "    ) else (\r\n"
        << "        start \"\" \"" << exe_path.string() << "\" --restore-run \"" << state_path.string() << "\" --build-failed \"" << build_log.string() << "\"\r\n"
        << "    )\r\n"
        << "    exit /b 1\r\n"
        << ")\r\n"
        << ":build_ok\r\n"
        << "echo Build succeeded. Launching new build...\r\n"
        << "start \"\" \"" << exe_path.string() << "\" --restore-run \"" << state_path.string() << "\"\r\n";
    script.close();

    // 4. Launch the script detached and exit.
    addChatLine(L"System", L"Self-rebuild scheduled. Saving session and exiting for rebuild...", kAccent);
    appendRunLogEvent("self_rebuild", "script=" + script_path.string());

    STARTUPINFOW si{};
    si.cb = sizeof(si);
    si.dwFlags = STARTF_USESHOWWINDOW;
    si.wShowWindow = SW_MINIMIZE;
    PROCESS_INFORMATION pi{};
    std::wstring cmd = L"cmd.exe /c \"" + script_path.wstring() + L"\"";
    if (CreateProcessW(nullptr, cmd.data(), nullptr, nullptr, FALSE,
                       CREATE_NEW_PROCESS_GROUP | DETACHED_PROCESS,
                       nullptr, repo_root.wstring().c_str(), &si, &pi)) {
        CloseHandle(pi.hThread);
        CloseHandle(pi.hProcess);
    } else {
        addChatLine(L"System", L"Self-rebuild failed: could not launch rebuild script.", kErrorColor);
        return;
    }

    noteShutdownReason("self_rebuild");
    PostMessageW(hwnd_, WM_CLOSE, 0, 0);
}

void AppWindow::scheduleRebuildAllInstances() {
    std::filesystem::path repo_root = resolveRepoRoot();
    if (repo_root.empty()) {
        addChatLine(L"System", L"Rebuild-all failed: could not locate the Wizard Erasmus repo root.", kErrorColor);
        return;
    }

    const std::filesystem::path script_path = repo_root / "build_team_app.bat";
    if (!std::filesystem::exists(script_path)) {
        addChatLine(L"System", L"Rebuild-all failed: build_team_app.bat is missing.", kErrorColor);
        return;
    }

    addChatLine(
        L"System",
        L"Rebuild-all scheduled. Running Team App windows will close, rebuild, and restore automatically.",
        kAccent);
    appendRunLogEvent("rebuild_all_instances", "script=" + script_path.string());

    STARTUPINFOW si{};
    si.cb = sizeof(si);
    si.dwFlags = STARTF_USESHOWWINDOW;
    si.wShowWindow = SW_MINIMIZE;
    PROCESS_INFORMATION pi{};
    std::wstring cmd = L"cmd.exe /c \"" + script_path.wstring() + L" --startup-delay-ms 750\"";
    if (CreateProcessW(nullptr, cmd.data(), nullptr, nullptr, FALSE,
                       CREATE_NEW_PROCESS_GROUP | DETACHED_PROCESS,
                       nullptr, repo_root.wstring().c_str(), &si, &pi)) {
        CloseHandle(pi.hThread);
        CloseHandle(pi.hProcess);
        return;
    }

    addChatLine(L"System", L"Rebuild-all failed: could not launch rebuild script.", kErrorColor);
}

void AppWindow::handleBuildFailedOnStartup() {
    if (build_failed_log_path_.empty() || !std::filesystem::exists(build_failed_log_path_)) {
        return;
    }

    std::ifstream log_file(build_failed_log_path_, std::ios::binary);
    std::string log_text((std::istreambuf_iterator<char>(log_file)),
                          std::istreambuf_iterator<char>());
    log_file.close();

    if (log_text.empty()) {
        addChatLine(L"System", L"Self-rebuild failed but the build log is empty.", kErrorColor);
        return;
    }

    // Truncate to a reasonable size for display and agent consumption.
    constexpr size_t kMaxLogSize = 8000;
    std::string truncated = log_text.size() > kMaxLogSize
        ? "... (truncated)\n" + log_text.substr(log_text.size() - kMaxLogSize)
        : log_text;

    addChatLine(L"System",
        L"SELF-REBUILD FAILED. The app was relaunched from the previous build. "
        L"Build log follows вЂ” please investigate and fix the compilation errors.",
        kErrorColor);
    addChatLine(L"System", toWide(truncated), kErrorColor);

    // Route the build failure to the current executor agent for investigation.
    std::string prompt =
        "URGENT: The Wizard Team App attempted a self-rebuild but the build failed. "
        "You are running inside the previous (working) build. "
        "Please investigate the build errors below, fix the source code, and then "
        "trigger another self-rebuild by typing '/rebuild' in chat when ready.\n\n"
        "Build log:\n```\n" + truncated + "\n```\n\n"
        "The build commands were: cmake --build build --target wizard_team_app_console && cmake --build build --target wizard_team_app\n"
        "Fix the errors and reply with what you changed.";

    // Route to whichever leader is available.
    std::string agent_id = wf_->simple_execution_agent.empty() ? "erasmus" : wf_->simple_execution_agent;
    ctrl_.routePromptToAgent(agent_id, prompt, true, "build-failure-investigation");
}

void AppWindow::launchSimpleExecution() {
    ctrl_.launchSimpleExecution();
}

void AppWindow::onSimpleExecutionDone(const std::string& executor_id, const std::string& result) {
    ctrl_.onSimpleExecutionDone(executor_id, result);
}

void AppWindow::onGoClicked(const std::wstring& taskOverride) {
    if (console_wrapper_mode_) {
        std::wstring task = taskOverride.empty() ? controlText(chat_input_) : taskOverride;
        if (task.empty()) {
            return;
        }
        SetWindowTextW(chat_input_, L"");
        const std::string task_utf8 = toUtf8(task);
        nlohmann::json response;
        std::string error;
        if (!sendCommandToConsoleRuntime(
                nlohmann::json{{"cmd", "create_team"},
                               {"task", task_utf8}},
                10000,
                response,
                error)) {
            if (error == "console runtime is not connected") {
                pending_console_runtime_task_ = task_utf8;
                startup_requests_completed_ = false;
                setStatusText(0, L"Waiting for console runtime...");
                appendRunLogEvent("console_task_buffered",
                                  "go_click_disconnected | prompt=" +
                                      tailExcerpt(task_utf8, 220));
                reconnectConsoleRuntime("go_click_create_team_disconnected");
                return;
            }
            addChatLine(L"System",
                        L"Failed to create the team in the console runtime.\n" +
                            toWide(error),
                        kErrorColor);
        } else {
            console_force_ui_apply_ = true;
        }
        return;
    }
    if (restore_in_progress_) {
        addChatLine(L"System", L"Wait for the current restore to finish before starting a new task.", kDimText);
        return;
    }

    abandonProjectScanThread();

    std::wstring task = taskOverride.empty() ? controlText(chat_input_) : taskOverride;
    if (task.empty()) {
        return;
    }
    SetWindowTextW(chat_input_, L"");

    if (taskOverride.empty()) {
        std::lock_guard lock(chat_mutex_);
        current_session_chat_start_index_ = wf_->chat_lines.size();
    }

    wf_->current_task_utf8 = toUtf8(task);
    sidebar_art_frame_ = 0;
    wf_->target_project_path = detectProjectPath(wf_->current_task_utf8);
    wf_->local_environment_note = wf_->target_project_path.empty()
        ? std::string{}
        : team_app::detectLocalEnvironmentNote(std::filesystem::path(wf_->target_project_path));
    wf_->session_title = deriveSessionTitle(wf_->current_task_utf8, wf_->target_project_path);
    loadUserMessageHistory();
    refreshSessionTitleUi();
    wf_->project_scan_retry_count = 0;
    wf_->retry_project_scan_after_trust_approval = false;
    wf_->erasmus_plan.clear();
    wf_->erasmus_history.clear();
    wf_->fenrus_history.clear();
    wf_->project_scan_status = "idle";
    wf_->project_scan_error.clear();
    wf_->project_summary.clear();
    wf_->synthesis_result.clear();
    wf_->validation_result.clear();
    wf_->worker_finished.clear();
    wf_->worker_subplan_states.clear();
    wf_->completion_review_states.clear();
    wf_->last_completed_response.clear();
    selected_agent_id_.clear();
    selected_terminal_agent_id_.clear();
    resetTerminalSelectionTracking();
    restored_terminal_selection_lock_.clear();
    terminal_tab_order_.clear();
    terminal_readable_cache_.clear();
    terminal_last_requested_size_by_agent_.clear();
    wf_->last_restore_state_persist_tick = 0;
    setSummaryPlaceholderText(L"Waiting for the current team run to finish.");
    renderSelectedTerminalReadable();
    wf_->legacy_prompt_tags.clear();
    wf_->legacy_prompt_agents.clear();
    wf_->legacy_prompt_bodies.clear();
    wf_->pending_agent_resumes.clear();
    wf_->agent_last_stall_recovery_tick.clear();
    wf_->agent_stall_output_size.clear();
    wf_->agent_stall_recovery_count.clear();
    wf_->agent_stall_recovery_scope.clear();
    wf_->agent_stall_progress_marker.clear();
    wf_->agent_last_soft_nudge_tick.clear();
    wf_->agent_soft_nudge_output_size.clear();
    wf_->agent_soft_nudge_count.clear();
    wf_->agent_soft_nudge_scope.clear();
    wf_->agent_soft_nudge_progress_marker.clear();
    wf_->worker_progress_marker_at_redirect.clear();
    wf_->supervisor_dirty_since_tick.clear();
    wf_->erana_advice_by_scope.clear();
    wf_->subworker_escalation_count.clear();
    wf_->subworker_assigned_complexity.clear();
    wf_->deferred_follow_up_notes.clear();
    wf_->last_erana_periodic_comment_tick = 0;
    wf_->initial_erana_warmup_deadline_tick = 0;
    wf_->initial_erasmus_plan_pending = false;
    wf_->pending_initial_erasmus_plan_prompt.clear();
    wf_->active_worker_count = kWorkerCount;
    wf_->workers_done = 0;
    wf_->workers_errored = 0;
    wf_->workers_launched = false;
    wf_->oversight_round = 0;
    wf_->review_round = 0;
    wf_->plan_recovery_attempts = 0;
    wf_->simple_execution_agent.clear();
    wf_->simple_supervisor_agent.clear();
    wf_->synthesis_agent_id = "erasmus";
    wf_->validation_agent_id = "fenrus";
    wf_->cli_preset_label = cliPresetLabel();
    setPhase(Phase::Planning, "task_started");
    wf_->plan_review_pending = false;
    wf_->leader_transcript_size_at_note.clear();
    wf_->leader_last_peer_note.clear();

    wf_->run_mode = teamRunModeFromComboIndex(ComboBox_GetCurSel(team_mode_combo_));
    if (team_app::isTinyConversationalTask(wf_->current_task_utf8)) {
        wf_->run_mode = TeamRunMode::Agent;
    }
    default_profile_ = buildProfileFromToolbar(false);

    wf_->tree_agents.clear();
    TreeAgent erasmus{ "erasmus", L"Erasmus", "leader", "planning", {} };
    if (wf_->run_mode == TeamRunMode::Full) {
        for (const auto& worker_id : team_app::workerIdsForCount(team_app::kWorkerCount)) {
            const std::string label_utf8 = team_app::displayNameForAgentIdUtf8(worker_id);
            erasmus.children.push_back({
                worker_id,
                std::wstring(label_utf8.begin(), label_utf8.end()),
                "worker",
                "waiting",
                {}
            });
        }
    }
    wf_->tree_agents.push_back(std::move(erasmus));
    if (wf_->run_mode != TeamRunMode::Agent) {
        wf_->tree_agents.push_back({ "fenrus", L"Fenrus", "leader", "waiting", {} });
    }
    if (wf_->erana_enabled) {
        wf_->tree_agents.push_back({ kEranaId, L"Erana", "overseer", "waiting", {} });
    }

    selected_agent_id_ = "erasmus";
    selected_terminal_agent_id_ = "erasmus";
    resetTerminalSelectionTracking();
    refreshTree();
    syncTerminalTabs();
    updateTerminalSelection(false);

    addChatLine(L"System", L"Creating team for: " + task, kDimText, true);
    if (wf_->erana_enabled) {
        addChatLine(L"System", L"Erana will add optional Gemini commentary on planning and review stages when available.", kDimText, true);
    }
    if (!wf_->target_project_path.empty()) {
        addChatLine(L"System", L"Target project: " + toWide(wf_->target_project_path), kDimText, true);
    }
    if (!trimCopy(wf_->local_environment_note).empty()) {
        addChatLine(L"System",
                    L"Local environment note: " + toWide(wf_->local_environment_note),
                    kDimText,
                    true);
    }
    appendRunLogEvent("task_started",
        "project=" + (wf_->target_project_path.empty() ? std::string("<none>") : wf_->target_project_path) +
        " | prompt_chars=" + std::to_string(wf_->current_task_utf8.size()));

    addChatLine(L"System", L"Erasmus is creating the initial plan.", kDimText, true);
    setStatusText(0, L"Planning phase");
    requestEranaWarmup();
    wf_->pending_initial_erasmus_plan_prompt = buildInitialPlanningPrompt(*wf_);
    wf_->initial_erasmus_plan_pending = true;
    wf_->initial_erana_warmup_deadline_tick =
        static_cast<unsigned long long>(GetTickCount64()) +
        envUnsignedLongLongOrDefault("WIZARD_TEAM_APP_ERANA_WARMUP_WAIT_MS", 1000ULL);
    dispatchInitialErasmusPlanIfReady(false);
}

void AppWindow::initAutomation() {
    if (!automation_controller_) {
        return;
    }
    automation_controller_->init(
        {automation_prefix_,
         automation_cmd_path_,
         automation_resp_path_,
         automation_events_path_,
         run_log_path_,
         artifact_dir_,
         run_artifact_dir_,
         restore_state_path_,
         auto_last_seq_,
         keep_automation_artifacts_,
         headless_prompts_,
         automation_trust_decision_},
        *wf_,
        reinterpret_cast<uintptr_t>(hwnd_));
}

void AppWindow::initializeConsoleWrapperMode() {
    console_runtime_launch_failed_ = false;
    console_runtime_launch_inflight_ = true;
    startup_requests_completed_ = false;
    console_last_snapshot_state_ = nlohmann::json::object();
    console_last_snapshot_payload_.clear();
    console_last_chat_payload_.clear();
    console_last_terminals_payload_.clear();
    console_last_managed_terminals_payload_.clear();
    console_last_summary_text_.clear();
    console_last_applied_profile_payload_.clear();
    console_profile_sync_payload_.clear();
    console_profile_sync_pending_ = false;
    console_last_profile_sync_retry_tick_ = 0;
    console_last_applied_tree_payload_.clear();
    console_last_applied_selection_payload_.clear();
    console_last_successful_sync_tick_ = 0;
    console_snapshot_stale_ = true;
    console_last_inspect_error_.clear();
    console_last_inspect_status_.clear();
    console_last_inspect_result_tick_ = 0;
    console_pending_snapshot_ = nlohmann::json::object();
    console_pending_chat_ = nlohmann::json::array();
    console_pending_terminals_ = nlohmann::json::object();
    console_pending_managed_terminals_ = nlohmann::json::array();
    console_pending_summary_text_.clear();
    console_pending_snapshot_dirty_ = false;
    console_pending_chat_dirty_ = false;
    console_pending_terminals_dirty_ = false;
    console_pending_managed_terminals_dirty_ = false;
    console_pending_summary_dirty_ = false;
    console_wrapper_instance_id_ =
        automation_prefix_ + "_" + std::to_string(currentProcessIdPortable()) + "_" +
        std::to_string(static_cast<unsigned long long>(GetTickCount64()));
    console_runtime_child_prefix_ = team_app::buildWrapperConsoleAutomationPrefix(
        automation_prefix_, currentProcessIdPortable());
    setStatusText(0, L"Starting hidden console runtime...");
    appendRunLogEvent("console_wrapper_launch_started");

    for (const auto& instance : readActiveTeamAppInstances()) {
        if (!team_app::shouldTerminateWrapperConsoleChild(
                currentProcessIdPortable(),
                console_runtime_child_prefix_,
                instance.pid,
                instance.automation_prefix,
                instance.wrapper_parent_pid,
                instance.wrapper_parent_pid != 0 &&
                    isProcessRunningPortable(instance.wrapper_parent_pid))) {
            continue;
        }
        appendRunLogEvent("console_wrapper_stale_child_cleanup",
                          "pid=" + std::to_string(instance.pid));
        terminateProcessByPid(instance.pid, 1000);
    }

    const std::filesystem::path console_path = teamAppConsoleBinaryPathPortable();
    const std::filesystem::path restore_path = requested_restore_path_;
    const std::string startup_task = startup_initial_prompt_;
    const std::string startup_follow_up = startup_follow_up_prompt_;
    const std::string startup_follow_up_agent = startup_follow_up_agent_id_;
    const std::string automation_prefix = console_runtime_child_prefix_;
    const std::string wrapper_instance_id = console_wrapper_instance_id_;
    const unsigned int wrapper_parent_pid = currentProcessIdPortable();
    const std::filesystem::path artifact_dir = artifact_dir_;
    const std::filesystem::path run_artifact_dir = run_artifact_dir_;
    const std::filesystem::path run_artifact_root = defaultRunArtifactRoot();

    auto promise = std::make_shared<std::promise<nlohmann::json>>();
    console_runtime_launch_future_ = promise->get_future();
    std::thread([promise,
                 console_path,
                 restore_path,
                 startup_task,
                 startup_follow_up,
                 startup_follow_up_agent,
                 automation_prefix,
                 wrapper_instance_id,
                 wrapper_parent_pid,
                 artifact_dir,
                 run_artifact_dir,
                 run_artifact_root]() {
        try {
            HiddenConsoleLaunchHandles handles;
            const ConsoleRuntimeLaunchResult result = launchAndAttachHiddenConsoleRuntime(
                console_path,
                restore_path,
                startup_task,
                startup_follow_up,
                startup_follow_up_agent,
                automation_prefix,
                wrapper_instance_id,
                wrapper_parent_pid,
                artifact_dir,
                run_artifact_dir,
                run_artifact_root,
                &handles,
                15000);
            nlohmann::json payload{
                {"ok", result.ok},
                {"launched_pid", result.launched_pid},
                {"error", result.error},
                {"process_handle", static_cast<unsigned long long>(
                    reinterpret_cast<uintptr_t>(handles.process))},
                {"job_handle", static_cast<unsigned long long>(
                    reinterpret_cast<uintptr_t>(handles.job))},
            };
            if (result.ok) {
                payload["instance_id"] = effectiveInstanceId(result.instance);
                payload["session_id"] = result.instance.session_id;
                payload["cmd_path"] = utf8PathString(result.instance.cmd_path);
                payload["resp_path"] = utf8PathString(result.instance.resp_path);
                payload["events_path"] = utf8PathString(result.instance.events_path);
                payload["pid"] = result.instance.pid;
            }
            promise->set_value(std::move(payload));
        } catch (...) {
            promise->set_value(nlohmann::json{
                {"ok", false},
                {"launched_pid", 0},
                {"error", "console runtime launch thread exception: " + describeCurrentException()},
                {"process_handle", 0ULL},
                {"job_handle", 0ULL},
            });
        }
    }).detach();
}

void AppWindow::pollConsoleRuntimeLaunch() {
    if (!console_wrapper_mode_ || !console_runtime_launch_inflight_ ||
        !console_runtime_launch_future_.valid()) {
        return;
    }

    if (console_runtime_launch_future_.wait_for(std::chrono::milliseconds(0)) !=
        std::future_status::ready) {
        return;
    }

    console_runtime_launch_inflight_ = false;
    const nlohmann::json result = console_runtime_launch_future_.get();
    if (!result.value("ok", false)) {
        HiddenConsoleLaunchHandles handles{
            reinterpret_cast<HANDLE>(static_cast<uintptr_t>(
                result.value("process_handle", 0ULL))),
            reinterpret_cast<HANDLE>(static_cast<uintptr_t>(
                result.value("job_handle", 0ULL))),
        };
        closeHiddenConsoleLaunchHandles(handles);
        console_runtime_launch_failed_ = true;
        const std::string error = result.value("error", std::string("unknown launch failure"));
        addChatLine(L"System",
                    L"Console runtime launch failed. The GUI stays in wrapper mode and cannot continue until the hidden runtime starts.\n" +
                        toWide(error),
                    kErrorColor);
        setStatusText(0, L"Console runtime launch failed");
        appendRunLogEvent("console_wrapper_launch_failed", error);
        startup_requests_completed_ = true;
        return;
    }

    console_runtime_pid_ = result.value("pid", 0u);
    console_runtime_process_handle_ = reinterpret_cast<HANDLE>(
        static_cast<uintptr_t>(result.value("process_handle", 0ULL)));
    console_runtime_job_handle_ = reinterpret_cast<HANDLE>(
        static_cast<uintptr_t>(result.value("job_handle", 0ULL)));
    console_runtime_instance_id_ = result.value("instance_id", std::string{});
    console_runtime_session_id_ = result.value("session_id", std::string{});
    console_runtime_cmd_path_ = std::filesystem::u8path(result.value("cmd_path", std::string{}));
    console_runtime_resp_path_ = std::filesystem::u8path(result.value("resp_path", std::string{}));
    console_runtime_events_path_ = std::filesystem::u8path(result.value("events_path", std::string{}));
    owns_console_runtime_ = true;
    console_runtime_connected_ = false;
    startup_initial_prompt_.clear();
    startup_follow_up_prompt_.clear();
    startup_follow_up_agent_id_.clear();
    setStatusText(0, L"Connecting to console runtime...");
    addChatLine(L"System",
                L"GUI connected to a hidden Team App console runtime.",
                kDimText);
    appendRunLogEvent("console_wrapper_launch_connected",
                      "pid=" + std::to_string(console_runtime_pid_));
    if (console_profile_sync_needed_on_connect_) {
        syncConsoleStartupProfileFromUi();
    }
    startup_requests_completed_ = trimCopy(pending_console_runtime_task_).empty();
    console_force_ui_apply_ = true;
    startConsoleInspectRequest();
    PostMessageW(hwnd_, WM_TIMER, IDT_OUTPUT_POLL, 0);
}

void AppWindow::reconnectConsoleRuntime(const std::string& reason) {
    if (!console_wrapper_mode_ || console_runtime_launch_inflight_) {
        return;
    }
    appendRunLogEvent("console_wrapper_reconnect_requested", reason);
    closeOwnedConsoleRuntime();
    console_runtime_launch_failed_ = false;
    initializeConsoleWrapperMode();
}

bool AppWindow::launchOwnedConsoleRuntime(std::string& error) {
    error.clear();
    const std::filesystem::path console_path = teamAppConsoleBinaryPathPortable();
    unsigned int launched_pid = 0;
    HiddenConsoleLaunchHandles handles;
    if (!launchHiddenTeamAppInstanceProcess(console_path,
                                            requested_restore_path_,
                                            startup_initial_prompt_,
                                            startup_follow_up_prompt_,
                                            startup_follow_up_agent_id_,
                                            console_runtime_child_prefix_,
                                            console_wrapper_instance_id_,
                                            currentProcessIdPortable(),
                                            artifact_dir_,
                                            run_artifact_dir_,
                                            defaultRunArtifactRoot(),
                                            &handles,
                                            &launched_pid,
                                            error)) {
        return false;
    }

    if (!attachConsoleRuntimeByPid(launched_pid, 15000, error)) {
        terminateProcessByPid(launched_pid, 1000);
        closeHiddenConsoleLaunchHandles(handles);
        return false;
    }

    owns_console_runtime_ = true;
    console_runtime_connected_ = false;
    console_runtime_pid_ = launched_pid;
    console_runtime_process_handle_ = handles.process;
    console_runtime_job_handle_ = handles.job;
    startup_initial_prompt_.clear();
    startup_follow_up_prompt_.clear();
    startup_follow_up_agent_id_.clear();
    startup_requests_completed_ = trimCopy(pending_console_runtime_task_).empty();
    return true;
}

bool AppWindow::attachConsoleRuntimeByPid(unsigned int pid,
                                          unsigned long timeout_ms,
                                          std::string& error) {
    const unsigned long long deadline = GetTickCount64() + timeout_ms;
    while (GetTickCount64() < deadline) {
        for (const auto& instance : readActiveTeamAppInstances()) {
            if (instance.pid != pid) {
                continue;
            }
            console_runtime_pid_ = instance.pid;
            console_runtime_instance_id_ = effectiveInstanceId(instance);
            console_runtime_session_id_ = instance.session_id;
            console_runtime_cmd_path_ = instance.cmd_path;
            console_runtime_resp_path_ = instance.resp_path;
            console_runtime_events_path_ = instance.events_path;
            console_runtime_connected_ = false;
            return !console_runtime_cmd_path_.empty() &&
                   !console_runtime_resp_path_.empty();
        }
        Sleep(50);
    }

    error = "timed out waiting for the console runtime to publish automation endpoints";
    return false;
}

bool AppWindow::sendCommandToConsoleRuntime(const nlohmann::json& command_without_seq,
                                            unsigned long timeout_ms,
                                            nlohmann::json& response,
                                            std::string& error) const {
    if (!console_runtime_connected_ ||
        console_runtime_cmd_path_.empty() ||
        console_runtime_resp_path_.empty()) {
        error = "console runtime is not connected";
        return false;
    }
    if (console_runtime_pid_ != 0 && !isProcessRunningPortable(console_runtime_pid_)) {
        error = "console runtime is not connected";
        return false;
    }

    ActiveTeamAppInstance instance;
    instance.pid = console_runtime_pid_;
    instance.instance_id = console_runtime_instance_id_;
    instance.session_id = console_runtime_session_id_;
    instance.cmd_path = console_runtime_cmd_path_;
    instance.resp_path = console_runtime_resp_path_;
    instance.events_path = console_runtime_events_path_;
    if (!sendAutomationCommandToInstance(
            instance, command_without_seq, timeout_ms, response, error)) {
        if (console_runtime_pid_ != 0 && !isProcessRunningPortable(console_runtime_pid_)) {
            error = "console runtime is not connected";
        }
        return false;
    }
    return true;
}

void AppWindow::requestConsoleSelectionSync(const std::string& agent_id,
                                            bool switch_to_terminal) {
    const std::string resolved_agent = trimCopy(agent_id);
    if (!console_wrapper_mode_ || !console_runtime_connected_ ||
        suppress_console_selection_sync_ || resolved_agent.empty()) {
        return;
    }

    if (!console_selection_sync_dirty_ && !console_selection_sync_inflight_ &&
        console_last_selected_agent_id_ == resolved_agent &&
        console_last_selected_switch_to_terminal_ == switch_to_terminal) {
        return;
    }

    console_selection_sync_agent_id_ = resolved_agent;
    console_selection_sync_switch_to_terminal_ = switch_to_terminal;
    console_selection_sync_dirty_ = true;
    if (!terminal_refresh_posted_) {
        terminal_refresh_posted_ = true;
        PostMessageW(hwnd_, WM_DEFERRED_TERMINAL_REFRESH, 0, 0);
    }
}

void AppWindow::startConsoleSelectionSyncRequest() {
    if (!console_wrapper_mode_ || !console_runtime_connected_ ||
        console_selection_sync_inflight_ || !console_selection_sync_dirty_) {
        return;
    }

    ActiveTeamAppInstance instance;
    instance.pid = console_runtime_pid_;
    instance.instance_id = console_runtime_instance_id_;
    instance.session_id = console_runtime_session_id_;
    instance.cmd_path = console_runtime_cmd_path_;
    instance.resp_path = console_runtime_resp_path_;
    instance.events_path = console_runtime_events_path_;
    if (instance.cmd_path.empty() || instance.resp_path.empty()) {
        return;
    }

    const std::string agent_id = console_selection_sync_agent_id_;
    const bool switch_to_terminal = console_selection_sync_switch_to_terminal_;
    console_selection_sync_dirty_ = false;
    console_selection_sync_inflight_ = true;

    auto promise = std::make_shared<std::promise<nlohmann::json>>();
    console_selection_sync_future_ = promise->get_future();
    std::thread([promise,
                 instance = std::move(instance),
                 agent_id,
                 switch_to_terminal]() mutable {
        try {
            nlohmann::json response;
            std::string error;
            const bool ok = sendAutomationCommandToInstance(
                instance,
                nlohmann::json{{"cmd", "select_agent"},
                               {"agent_id", agent_id},
                               {"switch_to_terminal", switch_to_terminal}},
                1000,
                response,
                error);
            promise->set_value(nlohmann::json{
                {"ok", ok},
                {"target_running", instance.pid == 0 || isProcessRunningPortable(instance.pid)},
                {"agent_id", agent_id},
                {"switch_to_terminal", switch_to_terminal},
                {"response", response},
                {"error", error},
            });
        } catch (...) {
            promise->set_value(nlohmann::json{
                {"ok", false},
                {"target_running", instance.pid == 0 || isProcessRunningPortable(instance.pid)},
                {"agent_id", agent_id},
                {"switch_to_terminal", switch_to_terminal},
                {"response", nlohmann::json::object()},
                {"error", "console selection sync thread exception: " + describeCurrentException()},
            });
        }
    }).detach();
}

void AppWindow::pollConsoleSelectionSync() {
    if (console_selection_sync_inflight_) {
        if (!console_selection_sync_future_.valid() ||
            console_selection_sync_future_.wait_for(std::chrono::milliseconds(0)) !=
                std::future_status::ready) {
            return;
        }

        console_selection_sync_inflight_ = false;
        const nlohmann::json result = console_selection_sync_future_.get();
        const std::string agent_id = jsonStringValueOr(result, "agent_id");
        const bool switch_to_terminal = result.value("switch_to_terminal", true);
        const nlohmann::json response = jsonObjectValueOr(result, "response");
        if (result.value("ok", false) &&
            jsonStringValueOr(response, "status") == "ok") {
            console_last_selected_agent_id_ = agent_id;
            console_last_selected_switch_to_terminal_ = switch_to_terminal;
        } else if (!result.value("target_running", true) ||
                   (console_runtime_pid_ != 0 && !isProcessRunningPortable(console_runtime_pid_))) {
            console_runtime_connected_ = false;
        } else if (jsonStringValueOr(result, "error") ==
                   "timed out waiting for target instance response") {
            console_selection_sync_dirty_ = true;
        }
    }

    if (console_selection_sync_dirty_ && !console_selection_sync_inflight_) {
        if (console_last_selected_agent_id_ == console_selection_sync_agent_id_ &&
            console_last_selected_switch_to_terminal_ ==
                console_selection_sync_switch_to_terminal_) {
            console_selection_sync_dirty_ = false;
            return;
        }
        startConsoleSelectionSyncRequest();
    }
}

void AppWindow::startConsoleInspectRequest() {
    if (!console_wrapper_mode_ || console_inspect_inflight_) {
        return;
    }

    ActiveTeamAppInstance instance;
    instance.pid = console_runtime_pid_;
    instance.instance_id = console_runtime_instance_id_;
    instance.session_id = console_runtime_session_id_;
    instance.cmd_path = console_runtime_cmd_path_;
    instance.resp_path = console_runtime_resp_path_;
    instance.events_path = console_runtime_events_path_;
    if (instance.cmd_path.empty() || instance.resp_path.empty()) {
        return;
    }
    if (instance.pid != 0 && !isProcessRunningPortable(instance.pid)) {
        return;
    }

    const unsigned long long now =
        static_cast<unsigned long long>(GetTickCount64());
    const bool include_chat = current_tab_ == 0 || console_last_chat_payload_.empty();
    const bool include_summary =
        current_tab_ == 2 || trimCopy(console_last_summary_text_).empty();
    const std::string selected_terminal_id = trimCopy(selected_terminal_agent_id_);
    const bool terminal_tab_active = current_tab_ == 1;
    const bool terminal_cache_empty = remote_terminal_snapshots_.empty();
    const bool terminal_selection_changed =
        selected_terminal_id != console_last_terminal_sync_agent_id_;
    const unsigned long long terminal_sync_interval_ms =
        envUnsignedLongLongOrDefault("WIZARD_TEAM_APP_CONSOLE_TERMINAL_SYNC_MS",
                                     750ULL);
    bool include_terminals = terminal_cache_empty;
    if (terminal_tab_active && !selected_terminal_id.empty()) {
        include_terminals =
            terminal_cache_empty ||
            terminal_selection_changed ||
            console_last_terminal_sync_request_tick_ == 0 ||
            now <= console_last_terminal_sync_request_tick_ ||
            now - console_last_terminal_sync_request_tick_ >= terminal_sync_interval_ms;
    } else if (terminal_tab_active) {
        include_terminals = terminal_cache_empty;
    }

    nlohmann::json inspect_request{
        {"cmd", "inspect"},
        {"include_chat", include_chat},
        {"include_summary", include_summary},
        {"include_session_preview", false},
        {"include_terminals", include_terminals},
        {"snapshot_rev", console_snapshot_rev_},
        {"chat_rev", console_chat_rev_},
        {"summary_rev", console_summary_rev_},
        {"terminals_rev", console_terminals_rev_},
        {"managed_terminals_rev", console_managed_terminals_rev_},
    };
    if (include_terminals && !selected_terminal_id.empty()) {
        inspect_request["terminal_agent_id"] = selected_terminal_id;
    }

    console_inspect_inflight_ = true;
    console_last_inspect_start_tick_ = now;
    if (include_terminals) {
        console_last_terminal_sync_request_tick_ = now;
        console_last_terminal_sync_agent_id_ = selected_terminal_id;
    }
    auto promise = std::make_shared<std::promise<nlohmann::json>>();
    console_inspect_future_ = promise->get_future();
    std::thread([promise,
                 instance = std::move(instance),
                 inspect_request]() mutable {
        try {
            ConsoleRuntimeInspectResult result;
            result.target_running = instance.pid == 0 || isProcessRunningPortable(instance.pid);
            if (!result.target_running) {
                result.error = "console runtime process exited";
                promise->set_value(nlohmann::json{
                    {"ok", false},
                    {"target_running", false},
                    {"error", result.error},
                });
                return;
            }

            result.ok = sendAutomationCommandToInstance(
                instance,
                inspect_request,
                static_cast<unsigned long>(
                    envUnsignedLongLongOrDefault(
                        "WIZARD_TEAM_APP_CONSOLE_INSPECT_TIMEOUT_MS",
                        kDefaultConsoleInspectTimeoutMs)),
                result.response,
                result.error);
            promise->set_value(nlohmann::json{
                {"ok", result.ok},
                {"target_running", result.target_running},
                {"error", result.error},
                {"response", result.response},
            });
        } catch (...) {
            promise->set_value(nlohmann::json{
                {"ok", false},
                {"target_running", instance.pid == 0 || isProcessRunningPortable(instance.pid)},
                {"error", "console inspect thread exception: " + describeCurrentException()},
                {"response", nlohmann::json::object()},
            });
        }
    }).detach();
}

void AppWindow::pollConsoleRuntime() {
    if (!console_wrapper_mode_ ||
        console_runtime_cmd_path_.empty() ||
        console_runtime_resp_path_.empty()) {
        return;
    }

    pollConsoleSelectionSync();

    if (console_inspect_inflight_) {
        if (!console_inspect_future_.valid() ||
            console_inspect_future_.wait_for(std::chrono::milliseconds(0)) !=
                std::future_status::ready) {
            const unsigned long long now =
                static_cast<unsigned long long>(GetTickCount64());
            const unsigned long long stale_ms =
                envUnsignedLongLongOrDefault(
                    "WIZARD_TEAM_APP_CONSOLE_INSPECT_STALE_MS",
                    5000ULL);
            if (console_last_inspect_start_tick_ != 0 &&
                now >= console_last_inspect_start_tick_ &&
                now - console_last_inspect_start_tick_ >= stale_ms) {
                console_inspect_inflight_ = false;
                console_last_inspect_result_tick_ = now;
                console_last_inspect_status_ = "stale";
                console_last_inspect_error_ =
                    "console inspect request exceeded stale watchdog";
                console_snapshot_stale_ = true;
                console_runtime_connected_ = false;
                setStatusText(0, L"Console runtime syncing...");
                appendRunLogEvent(
                    "console_inspect_stale",
                    "ms=" + std::to_string(now - console_last_inspect_start_tick_) +
                        " selected_terminal=" + selected_terminal_agent_id_);
                console_last_inspect_start_tick_ = 0;
            }
            return;
        }

        console_inspect_inflight_ = false;
        console_last_inspect_start_tick_ = 0;
        const nlohmann::json result = console_inspect_future_.get();
        console_last_inspect_result_tick_ =
            static_cast<unsigned long long>(GetTickCount64());
        if (!result.value("ok", false)) {
            console_last_inspect_status_ = "transport_error";
            console_last_inspect_error_ = jsonStringValueOr(result, "error");
            const bool timed_out =
                console_last_inspect_error_ == "timed out waiting for target instance response";
            if (!result.value("target_running", true) ||
                (console_runtime_pid_ != 0 && !isProcessRunningPortable(console_runtime_pid_))) {
                setStatusText(0, L"Console runtime disconnected");
                console_runtime_connected_ = false;
            } else {
                setStatusText(0, L"Console runtime syncing...");
                console_runtime_connected_ = timed_out ? true : false;
            }
            console_snapshot_stale_ = true;
            return;
        }

        const nlohmann::json response =
            result.value("response", nlohmann::json::object());
        const std::string response_status = jsonStringValueOr(response, "status");
        if (response_status != "ok") {
            console_last_inspect_status_ = response_status;
            console_last_inspect_error_ = jsonStringValueOr(response, "msg");
            setStatusText(0, L"Console runtime error");
            console_runtime_connected_ = false;
            console_snapshot_stale_ = true;
            return;
        }
        console_last_inspect_status_ = "ok";
        console_last_inspect_error_.clear();
        applyConsoleInspectPayload(response);
    } else {
        startConsoleInspectRequest();
    }

    if (!console_inspect_inflight_ && console_runtime_pid_ != 0 &&
        !isProcessRunningPortable(console_runtime_pid_)) {
        setStatusText(0, L"Console runtime disconnected");
        console_runtime_connected_ = false;
        console_snapshot_stale_ = true;
    } else if (!console_inspect_inflight_) {
        // Keep the next fetch in flight without blocking the UI thread.
        startConsoleInspectRequest();
    }
}

void AppWindow::applyConsoleInspectPayload(const nlohmann::json& payload) {
    console_runtime_connected_ = true;
    console_snapshot_stale_ = false;
    console_last_successful_sync_tick_ =
        static_cast<unsigned long long>(GetTickCount64());
    if (const auto it = payload.find("snapshot_rev");
        it != payload.end() && it->is_string()) {
        console_snapshot_rev_ = it->get<std::string>();
    }
    const auto snapshot_it = payload.find("snapshot");
    if (snapshot_it != payload.end() && snapshot_it->is_object()) {
        const json normalized_snapshot = mergeConsoleSnapshotForUi(
            normalizeConsoleSnapshotForUi(*snapshot_it),
            console_last_snapshot_state_);
        const std::string snapshot_payload = normalized_snapshot.dump();
        if (snapshot_payload != console_last_snapshot_payload_) {
            console_last_snapshot_state_ = normalized_snapshot;
            console_last_snapshot_payload_ = snapshot_payload;
            console_pending_snapshot_ = normalized_snapshot;
            console_pending_snapshot_dirty_ = true;
        }
    }

    if (const auto it = payload.find("chat_rev");
        it != payload.end() && it->is_string()) {
        console_chat_rev_ = it->get<std::string>();
    }
    const auto chat_it = payload.find("chat");
    if (chat_it != payload.end() && chat_it->is_array()) {
        const std::string chat_payload = chat_it->dump();
        if (chat_payload != console_last_chat_payload_) {
            console_last_chat_payload_ = chat_payload;
            console_pending_chat_ = *chat_it;
            console_pending_chat_dirty_ = true;
        }
    }

    if (const auto it = payload.find("terminals_rev");
        it != payload.end() && it->is_string()) {
        console_terminals_rev_ = it->get<std::string>();
    }
    const auto terminals_it = payload.find("terminals_by_agent");
    if (terminals_it != payload.end() && terminals_it->is_object()) {
        const std::string terminals_payload = terminals_it->dump();
        if (terminals_payload != console_last_terminals_payload_) {
            console_last_terminals_payload_ = terminals_payload;
            console_pending_terminals_ = *terminals_it;
            console_pending_terminals_dirty_ = true;
        }
    }

    if (const auto it = payload.find("managed_terminals_rev");
        it != payload.end() && it->is_string()) {
        console_managed_terminals_rev_ = it->get<std::string>();
    }
    const auto managed_it = payload.find("managed_terminals");
    if (managed_it != payload.end() && managed_it->is_array()) {
        const std::string managed_payload = managed_it->dump();
        if (managed_payload != console_last_managed_terminals_payload_) {
            console_last_managed_terminals_payload_ = managed_payload;
            console_pending_managed_terminals_ = *managed_it;
            console_pending_managed_terminals_dirty_ = true;
        }
    }

    if (const auto it = payload.find("summary_rev");
        it != payload.end() && it->is_string()) {
        console_summary_rev_ = it->get<std::string>();
    }
    if (const auto it = payload.find("summary_text");
        it != payload.end() && it->is_string()) {
        const std::string summary_text = it->get<std::string>();
        if (summary_text != console_last_summary_text_) {
            console_last_summary_text_ = summary_text;
            console_pending_summary_text_ = summary_text;
            console_pending_summary_dirty_ = true;
        }
    }
}

void AppWindow::flushPendingConsoleUiState(bool force) {
    if (!console_wrapper_mode_) {
        return;
    }
    if (in_move_size_loop_) {
        console_ui_apply_deferred_for_move_size_ = true;
        return;
    }
    const bool automation_pending = !force && automationCommandPending();

    const bool has_pending =
        console_pending_snapshot_dirty_ ||
        console_pending_chat_dirty_ ||
        console_pending_terminals_dirty_ ||
        console_pending_managed_terminals_dirty_ ||
        console_pending_summary_dirty_;
    if (!has_pending) {
        return;
    }
    if (automation_pending) {
        return;
    }

    const unsigned long long now = static_cast<unsigned long long>(GetTickCount64());
    const unsigned long long min_interval_ms =
        envUnsignedLongLongOrDefault("WIZARD_TEAM_APP_CONSOLE_UI_APPLY_MS", 125);
    const bool allow_apply =
        force ||
        console_force_ui_apply_ ||
        console_last_ui_apply_tick_ == 0 ||
        now <= console_last_ui_apply_tick_ ||
        now - console_last_ui_apply_tick_ >= min_interval_ms;
    if (!allow_apply) {
        return;
    }

    const bool slice_console_updates =
        console_wrapper_mode_ && console_runtime_connected_ && !force;
    if (console_pending_snapshot_dirty_) {
        applyConsoleSnapshot(console_pending_snapshot_);
        console_pending_snapshot_dirty_ = false;
        if (slice_console_updates || automationCommandPending()) {
            return;
        }
    }
    if (console_pending_chat_dirty_) {
        applyConsoleChatSnapshot(console_pending_chat_);
        console_pending_chat_dirty_ = false;
        if (slice_console_updates || automationCommandPending()) {
            return;
        }
    }
    if (console_pending_terminals_dirty_) {
        applyConsoleTerminalSnapshots(console_pending_terminals_);
        console_pending_terminals_dirty_ = false;
        if (slice_console_updates || automationCommandPending()) {
            return;
        }
    }
    if (console_pending_managed_terminals_dirty_) {
        console_pending_managed_terminals_dirty_ = false;
        if (slice_console_updates || automationCommandPending()) {
            return;
        }
    }
    if (console_pending_summary_dirty_) {
        applyConsoleSummaryText(console_pending_summary_text_);
        console_pending_summary_dirty_ = false;
        if (slice_console_updates || automationCommandPending()) {
            return;
        }
    }

    console_force_ui_apply_ = false;
    console_ui_apply_deferred_for_move_size_ = false;
    console_last_ui_apply_tick_ = now;
}

void AppWindow::applyConsoleSnapshot(const nlohmann::json& snapshot) {
    wf_->phase = phaseFromLabel(jsonStringValueOr(snapshot, "phase"));
    wf_->run_mode = teamRunModeFromComboIndex(comboIndexForTeamRunMode(wf_->run_mode));
    const std::string remote_team_mode =
        toLowerCopy(jsonStringValueOr(snapshot, "team_mode"));
    if (remote_team_mode == "agent") {
        wf_->run_mode = TeamRunMode::Agent;
    } else if (remote_team_mode == "simple") {
        wf_->run_mode = TeamRunMode::Simple;
    } else if (remote_team_mode == "full") {
        wf_->run_mode = TeamRunMode::Full;
    }
    wf_->current_task_utf8 = jsonStringValueOr(snapshot, "task");
    wf_->project_scan_status = jsonStringValueOr(snapshot, "project_scan_status");
    wf_->project_scan_error = jsonStringValueOr(snapshot, "project_scan_error");
    wf_->project_summary = jsonStringValueOr(snapshot, "project_summary");
    wf_->local_environment_note = jsonStringValueOr(snapshot, "local_environment_note");
    wf_->session_title = jsonStringValueOr(snapshot, "session_title");
    wf_->target_project_path =
        jsonStringValueOr(snapshot, "project_path", wf_->target_project_path);
    wf_->mcp_status = jsonStringValueOr(snapshot, "mcp_status");
    wf_->mcp_detail = jsonStringValueOr(snapshot, "mcp_detail");
    wf_->trust_status = jsonStringValueOr(snapshot, "trust_status");
    wf_->pending_trust_project = jsonStringValueOr(snapshot, "pending_trust_project");
    wf_->network_available =
        jsonBoolValueOr(snapshot, "network_available", wf_->network_available);
    wf_->simple_execution_agent = jsonStringValueOr(snapshot, "simple_execution_agent");
    wf_->simple_supervisor_agent = jsonStringValueOr(snapshot, "simple_supervisor_agent");
    wf_->session_id = jsonStringValueOr(snapshot, "session_id", wf_->session_id);
    console_runtime_session_id_ = wf_->session_id;

    if (const auto it = snapshot.find("default_profile");
        it != snapshot.end() && it->is_object()) {
        default_profile_ = launchProfileFromJson(*it);
    }
    const std::string fenrus_value =
        toLowerCopy(jsonStringValueOr(snapshot, "fenrus_launcher_selection", "default"));
    if (fenrus_value.empty() || fenrus_value == "default") {
        fenrus_launcher_override_.reset();
    } else {
        fenrus_launcher_override_ = launchPresetFromName(fenrus_value);
    }
    fenrus_launcher_sync_with_shared_profile_ =
        jsonBoolValueOr(snapshot, "fenrus_launcher_follows_shared_profile", false);

    remote_status_reason_by_agent_.clear();
    remote_status_by_agent_.clear();
    if (const auto it = snapshot.find("agent_status_reason_by_agent");
        it != snapshot.end() && it->is_object()) {
        for (auto iter = it->begin(); iter != it->end(); ++iter) {
            if (iter.value().is_string()) {
                remote_status_reason_by_agent_[iter.key()] = iter.value().get<std::string>();
            }
        }
    }
    if (const auto it = snapshot.find("agent_status_by_agent");
        it != snapshot.end() && it->is_object()) {
        for (auto iter = it->begin(); iter != it->end(); ++iter) {
            if (iter.value().is_string()) {
                remote_status_by_agent_[iter.key()] = iter.value().get<std::string>();
            }
        }
    }
    if (const auto it = snapshot.find("last_completed_response_by_agent");
        it != snapshot.end() && it->is_object()) {
        wf_->last_completed_response.clear();
        for (auto iter = it->begin(); iter != it->end(); ++iter) {
            if (iter.value().is_string()) {
                wf_->last_completed_response[iter.key()] = iter.value().get<std::string>();
            }
        }
    }

    wf_->recent_restore_entries.clear();
    if (const auto it = snapshot.find("recent_restore_sessions");
        it != snapshot.end() && it->is_array()) {
        for (const auto& entry : *it) {
            wf_->recent_restore_entries.push_back(recentRestoreEntryFromAutomationJson(entry));
        }
    }

    wf_->tree_agents.clear();
    if (const auto it = snapshot.find("tree_agents");
        it != snapshot.end() && it->is_array()) {
        for (const auto& item : *it) {
            wf_->tree_agents.push_back(treeAgentFromAutomationJson(item));
        }
    } else if (const auto children_it = snapshot.find("tree_children_by_agent");
               children_it != snapshot.end() && children_it->is_object()) {
        std::map<std::string, std::vector<std::string>> children_by_agent;
        std::set<std::string> child_ids;
        for (auto iter = children_it->begin(); iter != children_it->end(); ++iter) {
            if (!iter.value().is_array()) {
                continue;
            }
            auto& children = children_by_agent[iter.key()];
            for (const auto& child_value : iter.value()) {
                if (!child_value.is_string()) {
                    continue;
                }
                const std::string child_id = child_value.get<std::string>();
                children.push_back(child_id);
                child_ids.insert(child_id);
            }
        }

        std::vector<std::string> roots;
        for (const auto& [agent_id, _] : children_by_agent) {
            if (!child_ids.contains(agent_id)) {
                roots.push_back(agent_id);
            }
        }
        for (const auto& [agent_id, _] : remote_status_by_agent_) {
            if (!children_by_agent.contains(agent_id) && !child_ids.contains(agent_id)) {
                roots.push_back(agent_id);
            }
        }
        if (std::find(roots.begin(), roots.end(), "erasmus") != roots.end()) {
            std::stable_sort(
                roots.begin(),
                roots.end(),
                [](const std::string& left, const std::string& right) {
                    if (left == "erasmus") {
                        return true;
                    }
                    if (right == "erasmus") {
                        return false;
                    }
                    if (left == "fenrus") {
                        return true;
                    }
                    if (right == "fenrus") {
                        return false;
                    }
                    return left < right;
                });
        }
        for (const auto& root_id : roots) {
            wf_->tree_agents.push_back(
                buildTreeAgentFromSnapshotMaps(root_id, children_by_agent, remote_status_by_agent_));
        }
    }

    agent_overrides_.clear();
    if (const auto it = snapshot.find("desired_launch_profile_by_agent");
        it != snapshot.end() && it->is_object()) {
        for (auto iter = it->begin(); iter != it->end(); ++iter) {
            if (!iter.value().is_object()) {
                continue;
            }
            LaunchProfile profile = launchProfileFromJson(iter.value());
            if (!profile.use_default) {
                agent_overrides_[iter.key()] = std::move(profile);
            }
        }
    }

    nlohmann::json profile_state = {
        {"team_mode", jsonStringValueOr(snapshot, "team_mode")},
        {"default_profile", jsonObjectValueOr(snapshot, "default_profile")},
        {"fenrus_launcher_selection",
         jsonStringValueOr(snapshot, "fenrus_launcher_selection", "default")},
        {"fenrus_launcher_follows_shared_profile",
         jsonBoolValueOr(snapshot, "fenrus_launcher_follows_shared_profile", false)},
    };
    const std::string profile_payload = profile_state.dump();
    const bool profile_sync_satisfied =
        console_profile_sync_pending_ &&
        profile_payload == console_profile_sync_payload_;
    if (profile_sync_satisfied) {
        console_profile_sync_pending_ = false;
        console_profile_sync_payload_.clear();
        console_last_profile_sync_retry_tick_ = 0;
    } else if (console_profile_sync_pending_ &&
               !console_profile_sync_payload_.empty() &&
               currentToolbarProfilePayload() == console_profile_sync_payload_) {
        const unsigned long long now = static_cast<unsigned long long>(GetTickCount64());
        if (console_last_profile_sync_retry_tick_ == 0 ||
            now <= console_last_profile_sync_retry_tick_ ||
            now - console_last_profile_sync_retry_tick_ >= 500ULL) {
            console_last_profile_sync_retry_tick_ = now;
            syncConsoleStartupProfileFromUi();
        }
    }
    if (!console_profile_sync_pending_ &&
        profile_payload != console_last_applied_profile_payload_) {
        console_last_applied_profile_payload_ = profile_payload;
        refreshDefaultLauncherUi();
    }
    refreshSessionTitleUi();

    suppress_console_selection_sync_ = true;
    const auto first_tree_agent_id = [&](const nlohmann::json& tree_agents) -> std::string {
        if (!tree_agents.is_array()) {
            return {};
        }
        std::function<std::string(const nlohmann::json&)> walk =
            [&](const nlohmann::json& node) -> std::string {
            if (!node.is_object()) {
                return {};
            }
            const std::string id = jsonStringValueOr(node, "id");
            if (!trimCopy(id).empty()) {
                return id;
            }
            const auto it = node.find("children");
            if (it != node.end() && it->is_array()) {
                for (const auto& child : *it) {
                    const std::string child_id = walk(child);
                    if (!trimCopy(child_id).empty()) {
                        return child_id;
                    }
                }
            }
            return {};
        };
        for (const auto& node : tree_agents) {
            const std::string id = walk(node);
            if (!trimCopy(id).empty()) {
                return id;
            }
        }
        return {};
    };
    std::string next_selected_agent =
        jsonStringValueOr(snapshot, "selected_agent", selected_agent_id_);
    std::string next_selected_terminal =
        jsonStringValueOr(snapshot, "selected_terminal_id", selected_terminal_agent_id_);
    bool next_show_low_signal = terminal_show_low_signal_;
    if (!console_wrapper_mode_) {
        next_show_low_signal =
            jsonBoolValueOr(snapshot,
                            "terminal_show_low_signal",
                            terminal_show_low_signal_);
    }
    const std::string desired_remote_selection =
        console_selection_sync_dirty_ || console_selection_sync_inflight_
            ? console_selection_sync_agent_id_
            : console_last_selected_agent_id_;
    const bool remote_matches_desired_selection =
        !desired_remote_selection.empty() &&
        trimCopy(next_selected_agent) == desired_remote_selection &&
        trimCopy(next_selected_terminal) == desired_remote_selection;
    const bool allow_remote_selection_apply =
        trimCopy(selected_agent_id_).empty() ||
        (console_force_ui_apply_ &&
         (desired_remote_selection.empty() || remote_matches_desired_selection));
    if (!allow_remote_selection_apply) {
        next_selected_agent = selected_agent_id_;
        next_selected_terminal = selected_terminal_agent_id_;
    }
    const bool selection_sync_pending =
        console_selection_sync_dirty_ || console_selection_sync_inflight_;
    const bool remote_matches_pending_selection =
        !console_selection_sync_agent_id_.empty() &&
        trimCopy(next_selected_agent) == console_selection_sync_agent_id_ &&
        (!console_selection_sync_switch_to_terminal_ ||
         trimCopy(next_selected_terminal) == console_selection_sync_agent_id_);
    if (selection_sync_pending && !remote_matches_pending_selection) {
        if (!trimCopy(selected_agent_id_).empty()) {
            next_selected_agent = selected_agent_id_;
        } else if (!console_selection_sync_agent_id_.empty()) {
            next_selected_agent = console_selection_sync_agent_id_;
        }
        if (console_selection_sync_switch_to_terminal_ &&
            !console_selection_sync_agent_id_.empty()) {
            next_selected_terminal = console_selection_sync_agent_id_;
        } else if (!trimCopy(selected_terminal_agent_id_).empty()) {
            next_selected_terminal = selected_terminal_agent_id_;
        }
    }
    if (console_wrapper_mode_ &&
        terminal_selection_source_ == TerminalSelectionSource::Manual) {
        if (!trimCopy(selected_agent_id_).empty()) {
            next_selected_agent = selected_agent_id_;
        }
        if (!trimCopy(selected_terminal_agent_id_).empty()) {
            next_selected_terminal = selected_terminal_agent_id_;
        }
    }
    if (trimCopy(next_selected_terminal).empty()) {
        if (!trimCopy(next_selected_agent).empty()) {
            next_selected_terminal = next_selected_agent;
        } else {
            next_selected_terminal =
                first_tree_agent_id(jsonArrayValueOr(snapshot, "tree_agents"));
        }
    }
    if (trimCopy(next_selected_agent).empty()) {
        next_selected_agent = next_selected_terminal;
    }
    const std::string selection_payload = nlohmann::json{
        {"selected_agent", next_selected_agent},
        {"selected_terminal_id", next_selected_terminal},
        {"terminal_show_low_signal", next_show_low_signal},
    }.dump();
    const std::string tree_payload = nlohmann::json{
        {"tree_agents", jsonArrayValueOr(snapshot, "tree_agents")},
        {"agent_status_by_agent", jsonObjectValueOr(snapshot, "agent_status_by_agent")},
        {"agent_status_reason_by_agent",
         jsonObjectValueOr(snapshot, "agent_status_reason_by_agent")},
    }.dump();

    selected_agent_id_ = next_selected_agent;
    selected_terminal_agent_id_ = next_selected_terminal;
    terminal_show_low_signal_ = next_show_low_signal;
    Button_SetCheck(terminal_trace_check_, terminal_show_low_signal_ ? BST_CHECKED : BST_UNCHECKED);
    if (tree_payload != console_last_applied_tree_payload_) {
        console_last_applied_tree_payload_ = tree_payload;
        tree_refresh_dirty_ = true;
        terminal_tabs_dirty_ = true;
        if (current_tab_ == 1) {
            // Apply terminal updates incrementally so wrapper automation stays responsive
            // while the live run is still publishing tree/status changes.
            queueTerminalSelectionRefresh(false);
        }
    }
    if (selection_payload != console_last_applied_selection_payload_) {
        console_last_applied_selection_payload_ = selection_payload;
        queueTerminalSelectionRefresh(current_tab_ == 1);
    }
    suppress_console_selection_sync_ = false;
    syncSingleAgentTerminalMirror();

    const std::wstring phase_label = toWide(jsonStringValueOr(snapshot, "phase", "idle"));
    setStatusText(0, phase_label.empty() ? L"Console runtime connected" : phase_label);
}

void AppWindow::applyConsoleChatSnapshot(const nlohmann::json& chat) {
    std::vector<ChatLine> lines;
    lines.reserve(chat.size());
    for (const auto& item : chat) {
        lines.push_back(chatLineFromAutomationJson(item));
    }
    {
        std::lock_guard lock(chat_mutex_);
        wf_->chat_lines = std::move(lines);
        ++chat_generation_;
    }
    if (current_tab_ == 0) {
        reloadChatDisplay();
    } else {
        chat_display_dirty_ = true;
    }
}

void AppWindow::applyConsoleTerminalSnapshots(const nlohmann::json& terminals) {
    for (auto it = terminals.begin(); it != terminals.end(); ++it) {
        if (it.value().is_string()) {
            remote_terminal_snapshots_[it.key()] = it.value().get<std::string>();
        }
    }
    syncSingleAgentTerminalMirror();
    if (current_tab_ == 1) {
        queueTerminalSelectionRefresh(false);
    }
}

void AppWindow::syncSingleAgentTerminalMirror() {
    if (!console_wrapper_mode_ ||
        wf_->run_mode != TeamRunMode::Agent ||
        !envFlagEnabled("WIZARD_TEAM_APP_AGENT_MIRROR_ENABLED", true)) {
        stopSingleAgentTerminalMirror();
        return;
    }

    std::string agent_id;
    std::string transcript;
    const auto try_agent = [&](const std::string& candidate) -> bool {
        if (trimCopy(candidate).empty()) {
            return false;
        }
        auto it = remote_terminal_snapshots_.find(candidate);
        if (it == remote_terminal_snapshots_.end()) {
            return false;
        }
        if (trimCopy(it->second).empty()) {
            return false;
        }
        agent_id = candidate;
        transcript = it->second;
        return true;
    };

    if (!try_agent(selected_terminal_agent_id_) &&
        !try_agent(selected_agent_id_) &&
        !try_agent("erasmus")) {
        for (const auto& [candidate_id, candidate_text] : remote_terminal_snapshots_) {
            if (!trimCopy(candidate_text).empty()) {
                agent_id = candidate_id;
                transcript = candidate_text;
                break;
            }
        }
    }

    if (trimCopy(agent_id).empty() || transcript.empty()) {
        return;
    }

    if (single_agent_terminal_mirror_log_path_.empty()) {
        const std::filesystem::path base_dir =
            !run_artifact_dir_.empty() ? run_artifact_dir_ : artifact_dir_;
        single_agent_terminal_mirror_log_path_ = base_dir / "single_agent_terminal.log";
    }
    if (single_agent_terminal_mirror_capture_path_.empty()) {
        single_agent_terminal_mirror_capture_path_ =
            envPath("WIZARD_TEAM_APP_AGENT_MIRROR_CAPTURE_PATH");
    }

    const std::string title_suffix = trimCopy(
        wf_->session_title.empty() ? wf_->current_task_utf8 : wf_->session_title);
    const std::string title =
        title_suffix.empty() ? "Team App Single Agent" : "Team App Single Agent - " + title_suffix;

    const auto write_full_log = [&](const std::string& text) {
        try {
            std::filesystem::create_directories(single_agent_terminal_mirror_log_path_.parent_path());
            std::ofstream output(single_agent_terminal_mirror_log_path_, std::ios::binary | std::ios::trunc);
            if (!output) {
                return false;
            }
            output << "[Team App] visible single-agent terminal mirror\n"
                   << "[Team App] title: " << title << "\n"
                   << "[Team App] agent: " << agent_id << "\n\n"
                   << text;
            return true;
        } catch (...) {
            return false;
        }
    };

    const auto append_log_delta = [&](std::string_view delta) {
        try {
            std::ofstream output(single_agent_terminal_mirror_log_path_, std::ios::binary | std::ios::app);
            if (!output) {
                return false;
            }
            output.write(delta.data(), static_cast<std::streamsize>(delta.size()));
            return true;
        } catch (...) {
            return false;
        }
    };

    const bool needs_full_refresh =
        single_agent_terminal_mirror_title_ != title ||
        single_agent_terminal_mirror_agent_id_ != agent_id ||
        !startsWith(transcript, single_agent_terminal_mirror_last_text_);
    if (needs_full_refresh) {
        if (!write_full_log(transcript)) {
            return;
        }
    } else if (transcript.size() > single_agent_terminal_mirror_last_text_.size()) {
        const std::string_view delta =
            std::string_view(transcript).substr(single_agent_terminal_mirror_last_text_.size());
        if (!append_log_delta(delta)) {
            return;
        }
    }

    if (single_agent_terminal_mirror_capture_path_ != std::filesystem::path{} &&
        (needs_full_refresh || !single_agent_terminal_mirror_capture_only_)) {
        try {
            std::filesystem::create_directories(single_agent_terminal_mirror_capture_path_.parent_path());
            std::ofstream capture(single_agent_terminal_mirror_capture_path_, std::ios::binary | std::ios::trunc);
            if (capture) {
                capture << nlohmann::json{
                    {"title", title},
                    {"agent_id", agent_id},
                    {"log_path", utf8PathString(single_agent_terminal_mirror_log_path_)},
                    {"mode", "capture"},
                }.dump(2);
            }
            single_agent_terminal_mirror_capture_only_ = true;
        } catch (...) {
        }
    }

    if (!single_agent_terminal_mirror_capture_only_ &&
        (single_agent_terminal_mirror_process_ == nullptr || single_agent_terminal_mirror_title_ != title)) {
        stopSingleAgentTerminalMirror();
        write_full_log(transcript);

        const std::wstring powershell = []() {
            if (const char* system_root = std::getenv("SystemRoot")) {
                std::filesystem::path candidate = std::filesystem::u8path(system_root) /
                    "System32" / "WindowsPowerShell" / "v1.0" / "powershell.exe";
                if (std::filesystem::exists(candidate)) {
                    return candidate.wstring();
                }
            }
            return std::wstring(L"powershell.exe");
        }();
        const std::wstring escaped_title = quoteForPowerShellSingleQuoted(toWide(title));
        const std::wstring escaped_path =
            quoteForPowerShellSingleQuoted(single_agent_terminal_mirror_log_path_.wstring());
        const std::wstring script =
            L"$Host.UI.RawUI.WindowTitle = '" + escaped_title +
            L"'; $path = '" + escaped_path +
            L"'; if (!(Test-Path -LiteralPath $path)) { New-Item -ItemType File -Path $path -Force | Out-Null }; "
            L"Get-Content -LiteralPath $path -Wait -Encoding UTF8";
        std::wstring command_line =
            L"\"" + powershell + L"\" -NoLogo -NoExit -ExecutionPolicy Bypass -Command \"" +
            script + L"\"";
        STARTUPINFOW startup_info{};
        startup_info.cb = sizeof(startup_info);
        PROCESS_INFORMATION process_info{};
        if (CreateProcessW(nullptr,
                           command_line.data(),
                           nullptr,
                           nullptr,
                           FALSE,
                           CREATE_NEW_CONSOLE | CREATE_NEW_PROCESS_GROUP,
                           nullptr,
                           nullptr,
                           &startup_info,
                           &process_info)) {
            single_agent_terminal_mirror_process_ = process_info.hProcess;
            single_agent_terminal_mirror_pid_ = process_info.dwProcessId;
            CloseHandle(process_info.hThread);
            appendRunLogEvent("single_agent_terminal_visible",
                              "pid=" + std::to_string(single_agent_terminal_mirror_pid_) +
                                  " | title=" + title);
        } else {
            appendRunLogEvent("single_agent_terminal_visible_failed",
                              "title=" + title + " | error=" + std::to_string(GetLastError()));
        }
    }

    single_agent_terminal_mirror_title_ = title;
    single_agent_terminal_mirror_agent_id_ = agent_id;
    single_agent_terminal_mirror_last_text_ = std::move(transcript);
}

void AppWindow::stopSingleAgentTerminalMirror() {
    if (single_agent_terminal_mirror_process_) {
        TerminateProcess(single_agent_terminal_mirror_process_, 0);
        WaitForSingleObject(single_agent_terminal_mirror_process_, 1000);
        CloseHandle(single_agent_terminal_mirror_process_);
        single_agent_terminal_mirror_process_ = nullptr;
    } else if (single_agent_terminal_mirror_pid_ != 0) {
        terminateProcessByPid(single_agent_terminal_mirror_pid_, 1000);
    }
    single_agent_terminal_mirror_pid_ = 0;
    single_agent_terminal_mirror_title_.clear();
    single_agent_terminal_mirror_agent_id_.clear();
    single_agent_terminal_mirror_last_text_.clear();
    single_agent_terminal_mirror_capture_only_ = false;
}

void AppWindow::applyConsoleSummaryText(const std::string& summary_text) {
    console_summary_text_ = summary_text;
    markSummaryDirty();
    if (current_tab_ == 2 &&
        (!console_wrapper_mode_ ||
         wf_->phase == Phase::Complete ||
         wf_->phase == Phase::Idle)) {
        ensureSummaryVisibleContent();
    }
}

void AppWindow::syncConsoleStartupProfileFromUi() {
    if (!console_wrapper_mode_) {
        return;
    }

    if (!console_runtime_connected_) {
        console_profile_sync_payload_ = currentToolbarProfilePayload();
        console_profile_sync_pending_ = true;
        console_profile_sync_needed_on_connect_ = true;
        return;
    }

    TeamRunMode run_mode = teamRunModeFromComboIndex(ComboBox_GetCurSel(team_mode_combo_));
    LaunchProfile profile = buildProfileFromToolbar(false);
    const std::string desired_profile_payload = currentToolbarProfilePayload();
    nlohmann::json command{
        {"cmd", "set_startup_profile"},
        {"team_mode", team_app::teamRunModeWireValue(run_mode)},
        {"launcher_preset", launchPresetName(profile.preset)},
        {"dangerous_mode", profile.dangerous_mode},
    };
    if (!trimCopy(profile.command).empty()) {
        command["command"] = profile.command;
    }
    if (!trimCopy(profile.model).empty()) {
        command["model"] = profile.model;
    }
    if (!trimCopy(profile.reasoning_effort).empty()) {
        command["reasoning_effort"] = profile.reasoning_effort;
    }

    int fenrus_index = fenrus_combo_ ? ComboBox_GetCurSel(fenrus_combo_) : 0;
    if (fenrus_index <= 0) {
        command["fenrus_launcher"] = "default";
    } else {
        command["fenrus_launcher"] = launchPresetName(presetFromComboIndex(fenrus_index - 1));
    }

    nlohmann::json response;
    std::string error;
    console_profile_sync_payload_ = desired_profile_payload;
    console_profile_sync_pending_ = true;
    console_profile_sync_needed_on_connect_ = false;
    console_last_profile_sync_retry_tick_ = static_cast<unsigned long long>(GetTickCount64());
    if (!sendCommandToConsoleRuntime(command, 5000, response, error) ||
        response.value("status", std::string{}) != "ok") {
        const bool transient_write_failure =
            error == "failed to write temp command file" ||
            error == "console runtime is not connected";
        if (transient_write_failure) {
            console_profile_sync_needed_on_connect_ = true;
            return;
        }
        console_profile_sync_pending_ = false;
        console_profile_sync_payload_.clear();
        console_last_profile_sync_retry_tick_ = 0;
        addChatLine(L"System",
                    L"Failed to update console runtime startup profile.\n" +
                        toWide(error.empty() ? response.value("msg", std::string("unknown error")) : error),
                    kErrorColor);
    } else {
        console_last_profile_sync_retry_tick_ = 0;
        console_force_ui_apply_ = true;
    }
}

void AppWindow::closeOwnedConsoleRuntime() {
    stopSingleAgentTerminalMirror();
    if (!owns_console_runtime_ || console_runtime_pid_ == 0) {
        HiddenConsoleLaunchHandles handles{
            console_runtime_process_handle_,
            console_runtime_job_handle_,
        };
        closeHiddenConsoleLaunchHandles(handles);
        console_runtime_process_handle_ = nullptr;
        console_runtime_job_handle_ = nullptr;
        return;
    }

    nlohmann::json response;
    std::string error;
    (void)sendCommandToConsoleRuntime(
        nlohmann::json{{"cmd", "ui_invoke"}, {"action", "close_app"}},
        3000,
        response,
        error);

    const unsigned long long deadline = GetTickCount64() + 3000;
    while (GetTickCount64() < deadline) {
        if (!isProcessRunningPortable(console_runtime_pid_)) {
            break;
        }
        Sleep(50);
    }

    if (isProcessRunningPortable(console_runtime_pid_)) {
        if (console_runtime_process_handle_) {
            TerminateProcess(console_runtime_process_handle_, 0);
            WaitForSingleObject(console_runtime_process_handle_, 1000);
        } else {
            terminateProcessByPid(console_runtime_pid_, 1000);
        }
    }

    HiddenConsoleLaunchHandles handles{
        console_runtime_process_handle_,
        console_runtime_job_handle_,
    };
    closeHiddenConsoleLaunchHandles(handles);
    console_runtime_process_handle_ = nullptr;
    console_runtime_job_handle_ = nullptr;

    owns_console_runtime_ = false;
    console_runtime_connected_ = false;
    console_runtime_pid_ = 0;
}

void AppWindow::noteWorkflowActivity(const std::string& event, const std::string& detail) {
    const unsigned long long now = static_cast<unsigned long long>(GetTickCount64());
    if (wf_->startup_tick == 0) {
        wf_->startup_tick = now;
    }
    wf_->last_activity_tick = now;
    if (!trimCopy(event).empty()) {
        wf_->last_activity_event = trimCopy(event);
    }
    if (!trimCopy(detail).empty()) {
        wf_->last_activity_detail = tailExcerpt(detail, 320);
    } else if (!trimCopy(event).empty()) {
        wf_->last_activity_detail.clear();
    }
}

void AppWindow::processStartupAutomationRequests() {
    if (startup_requests_completed_) {
        return;
    }

    if (!trimCopy(startup_initial_prompt_).empty()) {
        const std::string task = trimCopy(startup_initial_prompt_);
        startup_initial_prompt_.clear();
        queueTeamCreation(task);
        appendRunLogEvent("startup_task_queued", tailExcerpt(task, 220));
    }

    if (!trimCopy(startup_follow_up_prompt_).empty()) {
        if (wf_->tree_agents.empty()) {
            return;
        }

        std::string target_agent = trimCopy(startup_follow_up_agent_id_);
        if (target_agent.empty()) {
            if (!trimCopy(selected_terminal_agent_id_).empty()) {
                target_agent = selected_terminal_agent_id_;
            } else if (!trimCopy(selected_agent_id_).empty()) {
                target_agent = selected_agent_id_;
            } else {
                target_agent = "erasmus";
            }
        }

        const std::string prompt = startup_follow_up_prompt_;
        startup_follow_up_prompt_.clear();
        startup_follow_up_agent_id_.clear();
        ctrl_.routePromptToAgent(target_agent,
                                 prompt,
                                 false,
                                 "startup-follow-up");
        appendRunLogEvent(
            "startup_follow_up_queued",
            "agent=" + target_agent + " | prompt=" + tailExcerpt(prompt, 220));
    }

    if (console_wrapper_mode_ &&
        !trimCopy(pending_console_runtime_task_).empty()) {
        const std::string task = trimCopy(pending_console_runtime_task_);
        pending_console_runtime_task_.clear();
        queueTeamCreation(task);
        appendRunLogEvent("buffered_console_task_queued", tailExcerpt(task, 220));
    }

    startup_requests_completed_ =
        trimCopy(startup_initial_prompt_).empty() &&
        trimCopy(startup_follow_up_prompt_).empty() &&
        trimCopy(pending_console_runtime_task_).empty();
}

void AppWindow::appendRunLogEvent(const std::string& event, const std::string& detail) {
    if (!automation_controller_) {
        return;
    }
    noteWorkflowActivity(event, detail);
    automation_controller_->appendRunLogEvent(
        {automation_prefix_,
         automation_cmd_path_,
         automation_resp_path_,
         automation_events_path_,
         run_log_path_,
         artifact_dir_,
         run_artifact_dir_,
         restore_state_path_,
         auto_last_seq_,
         keep_automation_artifacts_,
         headless_prompts_,
         automation_trust_decision_},
        *wf_,
        event,
        detail);
}

void AppWindow::appendUiTraceTiming(const std::string& section,
                                    unsigned long long elapsed_ms,
                                    const std::string& detail) {
    // Always surface UI-thread stalls >= 2s so freeze diagnosis does not
    // require the user to have enabled ui_trace beforehand. Normal timings
    // remain behind ui_trace_enabled_.
    constexpr unsigned long long kUiStallThresholdMs = 2000;
    const bool slow = elapsed_ms >= kUiStallThresholdMs;
    if (!ui_trace_enabled_ && !slow) {
        return;
    }
    std::ostringstream trace;
    trace << "section=" << section << " | ms=" << elapsed_ms;
    if (!detail.empty()) {
        trace << " | " << detail;
    }
    appendRunLogEvent(slow ? "ui_stall" : "ui_timing", trace.str());
}

void AppWindow::cleanupAutomationArtifactsOnExit() {
    if (!automation_controller_) {
        return;
    }
    automation_controller_->cleanupArtifacts(
        {automation_prefix_,
         automation_cmd_path_,
         automation_resp_path_,
         automation_events_path_,
         run_log_path_,
         artifact_dir_,
         run_artifact_dir_,
         restore_state_path_,
         auto_last_seq_,
         keep_automation_artifacts_,
         headless_prompts_,
         automation_trust_decision_},
        *wf_);
}

void AppWindow::setPhase(Phase phase, const std::string& reason) {
    ctrl_.setPhase(phase, reason);
}

void AppWindow::noteShutdownReason(const std::string& reason) {
    ctrl_.noteShutdownReason(reason);
}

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
    wchar_t class_name[32] = {};
    GetClassNameW(hwnd, class_name, 32);
    if (_wcsicmp(class_name, WC_COMBOBOXW) == 0 || _wcsicmp(class_name, L"ComboBox") == 0) {
        SetFocus(hwnd);
        SendMessageW(hwnd, CB_SHOWDROPDOWN,
            ComboBox_GetDroppedState(hwnd) ? FALSE : TRUE, 0);
        return true;
    }
    if (_wcsicmp(class_name, L"Button") == 0) {
        PostMessageW(hwnd, BM_CLICK, 0, 0);
        return true;
    }
    WORD id = static_cast<WORD>(GetDlgCtrlID(hwnd));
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

bool AppWindow::automationSelectTreeAgent(const std::string& agent_id, std::string& error) {
    const std::string trimmed_id = trimCopy(agent_id);
    if (trimmed_id.empty()) {
        error = "missing agent_id";
        return false;
    }
    if (!tree_view_) {
        error = "tree view unavailable";
        return false;
    }
    HTREEITEM item = findTreeItemById(tree_view_, TreeView_GetRoot(tree_view_), trimmed_id);
    if (!item) {
        error = "agent not found in tree";
        return false;
    }
    TreeView_SelectItem(tree_view_, item);
    return true;
}

bool AppWindow::automationInvoke(const std::string& action, std::string& error) {
    ParsedAutomationInvokeAction parsed;
    if (!parseAutomationInvokeAction(action, parsed, error)) {
        return false;
    }

    const std::string& key = parsed.key;
    const json& payload = parsed.params;
    WORD id = 0;
    if (key == "agent_use_default") id = IDM_AGENT_USE_DEFAULT;
    else if (key == "agent_override_current") id = IDM_AGENT_OVERRIDE_CURRENT;
    else if (key == "agent_force_claude_code") id = IDM_AGENT_FORCE_CLAUDE_CODE;
    else if (key == "agent_force_codex") id = IDM_AGENT_FORCE_CODEX;
    else if (key == "agent_force_claude") id = IDM_AGENT_FORCE_CLAUDE;
    else if (key == "launch_instance" || key == "open_instance" || key == "new_instance") {
        json request = payload;
        if (!request.contains("cmd")) {
            request["cmd"] = "launch_instance";
        }
        json response_payload = json::object();
        std::string error_code;
        std::string error_message;
        if (!launchInstanceForAutomation(request,
                                         response_payload,
                                         error_code,
                                         error_message)) {
            error = error_message.empty() ? "launch_instance failed" : error_message;
            return false;
        }
        return true;
    }
    else if (key == "close_instance") {
        json request = payload;
        if (!request.contains("cmd")) {
            request["cmd"] = "close_instance";
        }
        json response_payload = json::object();
        std::string error_code;
        std::string error_message;
        if (!closeInstanceForAutomation(request,
                                        response_payload,
                                        error_code,
                                        error_message)) {
            error = error_message.empty() ? "close_instance failed" : error_message;
            return false;
        }
        return true;
    }
    else if (key == "submit_initial_prompt" || key == "submit_prompt") {
        json request = payload;
        if (!request.contains("cmd")) {
            request["cmd"] = "submit_initial_prompt";
        }
        if (!request.contains("instance_id") &&
            !request.contains("target_instance_id") &&
            !request.contains("session_id") &&
            !request.contains("target_session_id") &&
            !request.contains("pid") &&
            !request.contains("target_pid") &&
            !request.contains("target") &&
            !request.contains("index")) {
            request["target"] = "self";
        }
        json response_payload = json::object();
        std::string error_code;
        std::string error_message;
        if (!submitInitialPromptForAutomation(request,
                                              response_payload,
                                              error_code,
                                              error_message)) {
            error = error_message.empty() ? "submit_initial_prompt failed" : error_message;
            return false;
        }
        return true;
    }
    else if (key == "submit_follow_up" || key == "follow_up") {
        json request = payload;
        if (!request.contains("cmd")) {
            request["cmd"] = "submit_follow_up";
        }
        if (!request.contains("target_agent_id") && payload.contains("agent_id")) {
            request["target_agent_id"] = payload["agent_id"];
        }
        if (!request.contains("instance_id") &&
            !request.contains("target_instance_id") &&
            !request.contains("session_id") &&
            !request.contains("target_session_id") &&
            !request.contains("pid") &&
            !request.contains("target_pid") &&
            !request.contains("target") &&
            !request.contains("index")) {
            request["target"] = "self";
        }
        json response_payload = json::object();
        std::string error_code;
        std::string error_message;
        if (!submitFollowUpForAutomation(request,
                                         response_payload,
                                         error_code,
                                         error_message)) {
            error = error_message.empty() ? "submit_follow_up failed" : error_message;
            return false;
        }
        return true;
    }
    else if (key == "tree_select_agent" || key == "select_tree_agent") {
        std::string agent_id = jsonStringField(payload, {"agent_id", "id", "value"});
        return automationSelectTreeAgent(agent_id, error);
    }
    else if (key == "restore_session_targeted" || key == "restore_instance" ||
             key == "restore_session_to_instance") {
        json request = payload;
        if (!request.contains("cmd")) {
            request["cmd"] = "restore_session";
        }
        if (!request.contains("launch_if_missing")) {
            request["launch_if_missing"] =
                payload.value("launch_new_instance", false) ||
                payload.value("new_instance", false);
        }
        json response_payload = json::object();
        std::string error_code;
        std::string error_message;
        if (!restoreSessionForAutomation(request,
                                         response_payload,
                                         error_code,
                                         error_message)) {
            error = error_message.empty() ? "restore_session failed" : error_message;
            return false;
        }
        return true;
    }
    else if (key == "close_app") {
        PostMessageW(hwnd_, WM_CLOSE, 0, 0);
        return true;
    }
    else if (key == "rebuild_all_instances" || key == "rebuild_all") {
        scheduleRebuildAllInstances();
        return true;
    }
    else if (key == "self_rebuild" || key == "rebuild") {
        scheduleSelfRebuild();
        return true;
    }
    else if (key == "force_oversight" || key == "trigger_oversight") {
        ctrl_.runOversight(true);
        return true;
    }
    else if (key == "health_check" || key == "trigger_health_check") {
        monitorConnectivityAndResume();
        recoverCompletedOperationalWorkersFromArtifacts();
        ctrl_.recoverStalledAgents();
        ctrl_.runStateConsistencyAudit(StateAuditTrigger::Periodic);
        return true;
    }
    else if (key == "flush_snapshot") {
        persistRestorableSessionState(false);
        return true;
    }
    else if (key == "resume_pending_agents" || key == "resume_paused_agents") {
        requestResumePendingAgentPrompts("System", true);
        return true;
    }
    else if (key == "interrupt_selected_agent" || key == "interrupt_current_agent" || key == "interrupt_agent") {
        if (trimCopy(selected_agent_id_).empty()) {
            error = "no selected agent";
            return false;
        }
        if (!interruptActiveAgentRun(selected_agent_id_,
                                     "Manual interruption requested from the VS Code Wizard shell.")) {
            error = "selected agent has no active run to interrupt";
            return false;
        }
        return true;
    }
    else if (key == "restore_latest_session") {
        if (console_wrapper_mode_) {
            const unsigned long long started = currentTickMs();
            nlohmann::json response;
            std::string command_error;
            if (!sendCommandToConsoleRuntime(
                    nlohmann::json{{"cmd", "ui_invoke"}, {"action", "restore_latest_session"}},
                    15000,
                    response,
                    command_error)) {
                error = command_error.empty() ? "restore latest session failed" : command_error;
                return false;
            }
            const unsigned long long elapsed = currentTickMs() - started;
            appendUiTraceTiming("restore_index_refresh", elapsed, "wrapper proxy");
            if (response.value("status", std::string{}) != "ok") {
                error = response.value("msg", std::string("no recent sessions"));
                return false;
            }
            appendUiTraceTiming("restore_load", elapsed, "wrapper latest");
            appendUiTraceTiming("restore_apply", elapsed, "wrapper latest");
            console_force_ui_apply_ = true;
            return true;
        }
        else {
            refreshRecentRestoreEntries();
        }
        if (wf_->recent_restore_entries.empty()) {
            error = "no recent sessions";
            return false;
        }
        return restoreSessionFromPath(wf_->recent_restore_entries.front().state_path, false);
    }

    if (!id) {
        error = "unknown action";
        return false;
    }
    onCommand(id, 0);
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
    return toUtf8(controlText(hwnd));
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
            ok = saveBitmapToFile(path, bitmap);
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

std::string AppWindow::buildAgentTranscript(const std::string& agent_id) const {
    if (agent_id.empty()) {
        return {};
    }
    const std::string persisted = persistedTranscriptForAgent(*wf_, agent_id);
    if (console_wrapper_mode_) {
        auto remote_it = remote_terminal_snapshots_.find(agent_id);
        if (remote_it != remote_terminal_snapshots_.end() && !trimCopy(remote_it->second).empty()) {
            if (!trimCopy(persisted).empty() &&
                !transcriptHasMeaningfulAgentOutput(remote_it->second)) {
                return persisted;
            }
            return remote_it->second;
        }
        std::string snapshot_status;
        std::string snapshot_reason;
        if (trimCopy(persisted).empty() && !console_last_snapshot_payload_.empty()) {
            const auto remote_snapshot =
                nlohmann::json::parse(console_last_snapshot_payload_, nullptr, false);
            if (remote_snapshot.is_object()) {
                if (const auto it = remote_snapshot.find("last_completed_response_by_agent");
                    it != remote_snapshot.end() && it->is_object()) {
                    if (const auto completed_it = it->find(agent_id);
                        completed_it != it->end() && completed_it->is_string()) {
                        const std::string completed = completed_it->get<std::string>();
                        if (!trimCopy(completed).empty()) {
                            return completed;
                        }
                    }
                }
                if (const auto it = remote_snapshot.find("agent_status_by_agent");
                    it != remote_snapshot.end() && it->is_object()) {
                    if (const auto status = it->find(agent_id);
                        status != it->end() && status->is_string()) {
                        snapshot_status = status->get<std::string>();
                    }
                }
                if (const auto it = remote_snapshot.find("agent_status_reason_by_agent");
                    it != remote_snapshot.end() && it->is_object()) {
                    if (const auto reason = it->find(agent_id);
                        reason != it->end() && reason->is_string()) {
                        snapshot_reason = reason->get<std::string>();
                    }
                }
            }
        }
        const auto status_it = remote_status_by_agent_.find(agent_id);
        if (trimCopy(persisted).empty() &&
            (status_it != remote_status_by_agent_.end() || !trimCopy(snapshot_status).empty())) {
            const std::string status =
                status_it != remote_status_by_agent_.end() ? status_it->second : snapshot_status;
            std::ostringstream out;
            out << "Agent " << agent_id << " is " << status << ".\n";
            if (const auto reason_it = remote_status_reason_by_agent_.find(agent_id);
                reason_it != remote_status_reason_by_agent_.end() &&
                !trimCopy(reason_it->second).empty()) {
                out << "Reason: " << reason_it->second << "\n";
            } else if (!trimCopy(snapshot_reason).empty()) {
                out << "Reason: " << snapshot_reason << "\n";
            }
            out << "Waiting for first terminal output from the live worker.";
            return out.str();
        }
        return persisted;
    }
    // Concatenate output from ALL processes for this agent (not just the latest).
    // Legacy pipe creates a separate process per prompt, and oversight prompts can
    // push the synthesis/work process out of the "latest" slot.  Showing the full
    // history is both more correct and more useful for the terminal viewer.
    std::string combined;
    for (auto* proc : const_cast<AgentManager&>(agents_).getAll()) {
        if (!proc || resolveAgentIdForProcess(proc->id) != agent_id) {
            continue;
        }
        std::lock_guard lock(proc->outputMutex);
        if (proc->outputBuffer.empty()) {
            continue;
        }
        if (!combined.empty()) {
            combined += "\n";
        }
        combined += proc->outputBuffer;
    }
    if (!trimCopy(combined).empty()) {
        if (!trimCopy(persisted).empty() &&
            !transcriptHasMeaningfulAgentOutput(combined)) {
            return persisted;
        }
        return combined;
    }
    return persisted;
}

void AppWindow::pollAutomation() {
    if (!automation_controller_) {
        return;
    }
    if (console_wrapper_mode_ && automation_cmd_path_.empty()) {
        return;
    }
    unsigned long long start_tick = GetTickCount64();
    automation_controller_->poll(
        {automation_prefix_,
         automation_cmd_path_,
         automation_resp_path_,
         automation_events_path_,
         run_log_path_,
         artifact_dir_,
         run_artifact_dir_,
         restore_state_path_,
         auto_last_seq_,
         keep_automation_artifacts_,
         headless_prompts_,
         automation_trust_decision_},
        *wf_);
    appendUiTraceTiming("automation_poll", GetTickCount64() - start_tick);
}

bool AppWindow::automationCommandPending() const {
    if (automation_cmd_path_.empty()) {
        return false;
    }
    std::error_code ec;
    if (!std::filesystem::exists(automation_cmd_path_, ec) || ec) {
        return false;
    }
    const auto size = std::filesystem::file_size(automation_cmd_path_, ec);
    return !ec && size > 0;
}

std::string AppWindow::buildWrapperShellSnapshot() const {
    nlohmann::json snapshot = nlohmann::json::object();
    if (console_pending_snapshot_dirty_ && console_pending_snapshot_.is_object()) {
        snapshot = console_pending_snapshot_;
    } else {
        try {
            if (!trimCopy(console_last_snapshot_payload_).empty()) {
                snapshot = nlohmann::json::parse(console_last_snapshot_payload_);
            }
        } catch (...) {
            snapshot = nlohmann::json::object();
        }
    }
    if (!snapshot.is_object()) {
        snapshot = nlohmann::json::object();
    }

    const auto nested_string = [&](std::string_view object_key,
                                   std::string_view field_key,
                                   const std::string& fallback = std::string()) {
        const auto outer_it = snapshot.find(std::string(object_key));
        if (outer_it != snapshot.end() && outer_it->is_object()) {
            const auto inner_it = outer_it->find(std::string(field_key));
            if (inner_it != outer_it->end() && inner_it->is_string()) {
                return inner_it->get<std::string>();
            }
        }
        return fallback;
    };
    const auto first_tree_agent_id = [&](const nlohmann::json& tree_agents) -> std::string {
        if (!tree_agents.is_array()) {
            return {};
        }
        std::function<std::string(const nlohmann::json&)> walk =
            [&](const nlohmann::json& node) -> std::string {
            if (!node.is_object()) {
                return {};
            }
            const std::string id = jsonStringValueOr(node, "id");
            if (!trimCopy(id).empty()) {
                return id;
            }
            const auto child_it = node.find("children");
            if (child_it != node.end() && child_it->is_array()) {
                for (const auto& child : *child_it) {
                    const std::string child_id = walk(child);
                    if (!trimCopy(child_id).empty()) {
                        return child_id;
                    }
                }
            }
            return {};
        };
        for (const auto& node : tree_agents) {
            const std::string id = walk(node);
            if (!trimCopy(id).empty()) {
                return id;
            }
        }
        return {};
    };
    const auto remote_string = [&](std::string_view key,
                                   const std::string& fallback = std::string()) {
        const auto it = snapshot.find(std::string(key));
        if (it != snapshot.end() && it->is_string()) {
            const std::string value = trimCopy(it->get<std::string>());
            if (!value.empty()) {
                return value;
            }
        }
        return fallback;
    };
    const auto number_or = [&](std::string_view key, std::size_t fallback) {
        const auto it = snapshot.find(std::string(key));
        if (it == snapshot.end()) {
            return fallback;
        }
        if (it->is_number_unsigned()) {
            return static_cast<std::size_t>(it->get<std::uint64_t>());
        }
        if (it->is_number_integer()) {
            const auto value = it->get<std::int64_t>();
            return value >= 0 ? static_cast<std::size_t>(value) : fallback;
        }
        return fallback;
    };

    nlohmann::json statuses = jsonObjectValueOr(snapshot, "agent_status_by_agent");
    nlohmann::json reasons = jsonObjectValueOr(snapshot, "agent_status_reason_by_agent");
    nlohmann::json approvals = jsonObjectValueOr(snapshot, "agent_approval_state_by_agent");
    nlohmann::json desired_profiles =
        jsonObjectValueOr(snapshot, "desired_launch_profile_by_agent");
    nlohmann::json tree_agents = jsonArrayValueOr(snapshot, "tree_agents");
    nlohmann::json tree_children_by_agent =
        jsonObjectValueOr(snapshot, "tree_children_by_agent");
    const bool remote_has_live_tree = tree_agents.is_array() && !tree_agents.empty();
    const bool remote_has_live_statuses = statuses.is_object() && !statuses.empty();
    const bool prefer_remote_runtime_state = remote_has_live_tree || remote_has_live_statuses;
    const auto visible_primary_worker_count = [&](const nlohmann::json& status_map,
                                                  const nlohmann::json& children_by_agent) {
        std::size_t count = 0;
        if (children_by_agent.is_object()) {
            const auto erasmus_it = children_by_agent.find("erasmus");
            if (erasmus_it != children_by_agent.end() && erasmus_it->is_array()) {
                for (const auto& child : *erasmus_it) {
                    if (child.is_string() && isPrimaryWorkerId(child.get<std::string>())) {
                        ++count;
                    }
                }
            }
        }
        if (count > 0) {
            return count;
        }
        if (status_map.is_object()) {
            for (auto it = status_map.begin(); it != status_map.end(); ++it) {
                if (isPrimaryWorkerId(it.key())) {
                    ++count;
                }
            }
        }
        return count;
    };
    const auto visible_workers_done = [&](const nlohmann::json& status_map) {
        std::size_t done = 0;
        if (!status_map.is_object()) {
            return done;
        }
        for (auto it = status_map.begin(); it != status_map.end(); ++it) {
            if (!isPrimaryWorkerId(it.key()) || !it.value().is_string()) {
                continue;
            }
            const std::string status = trimCopy(it.value().get<std::string>());
            if (status == "done" || status == "complete") {
                ++done;
            }
        }
        return done;
    };

    std::vector<const TreeAgent*> flat_agents;
    flattenTreeAgents(wf_->tree_agents, flat_agents);
    std::vector<std::string> agent_ids;
    agent_ids.reserve(flat_agents.size());
    for (const TreeAgent* agent : flat_agents) {
        if (!agent) {
            continue;
        }
        agent_ids.push_back(agent->id);
        if (!prefer_remote_runtime_state || !statuses.contains(agent->id)) {
            statuses[agent->id] = derivedVisibleStatus(agent->id);
        }
        if (!prefer_remote_runtime_state || !reasons.contains(agent->id)) {
            reasons[agent->id] = buildAgentStatusReason(agent->id);
        }
        if (!prefer_remote_runtime_state || !approvals.contains(agent->id)) {
            approvals[agent->id] = buildApprovalState(agent->id);
        }
        if (!prefer_remote_runtime_state || !desired_profiles.contains(agent->id)) {
            desired_profiles[agent->id] = launchProfileToJson(profileForAgent(agent->id));
        }
    }
    std::function<json(const TreeAgent&)> snapshot_tree_json =
        [&](const TreeAgent& agent) -> json {
        const auto remote_it = remote_status_by_agent_.find(agent.id);
        json payload = {
            {"id", agent.id},
            {"label", wideToUtf8Local(agent.label)},
            {"role", agent.role},
            {"status",
             remote_it != remote_status_by_agent_.end() &&
                     !trimCopy(remote_it->second).empty()
                 ? remote_it->second
                 : agent.status},
            {"children", json::array()},
        };
        for (const auto& child : agent.children) {
            payload["children"].push_back(snapshot_tree_json(child));
        }
        return payload;
    };
    if (!prefer_remote_runtime_state) {
        for (const auto& root : wf_->tree_agents) {
            tree_agents.push_back(snapshot_tree_json(root));
            appendTreeChildrenByAgent(root, tree_children_by_agent);
        }
    }

    snapshot["status"] = "ok";
    snapshot["tab"] = current_tab_;
    snapshot["prompt"] = toUtf8(controlText(chat_input_));
    snapshot["window_title"] = toUtf8(controlText(hwnd_));
    snapshot["background_launch_mode"] = background_launch_mode_;
    const std::string first_terminal_candidate =
        !terminal_tab_order_.empty()
            ? terminal_tab_order_.front()
            : (!trimCopy(first_tree_agent_id(tree_agents)).empty()
                   ? first_tree_agent_id(tree_agents)
                   : (!statuses.empty() && statuses.begin().value().is_string()
                          ? statuses.begin().key()
                          : std::string{}));
    const std::string effective_selected_agent =
        !trimCopy(selected_agent_id_).empty()
            ? selected_agent_id_
            : first_terminal_candidate;
    const std::string effective_selected_terminal =
        !trimCopy(selected_terminal_agent_id_).empty()
            ? selected_terminal_agent_id_
            : (!effective_selected_agent.empty()
                   ? effective_selected_agent
                   : first_terminal_candidate);
    snapshot["selected_agent"] = effective_selected_agent;
    snapshot["selected_terminal_id"] = effective_selected_terminal;
    snapshot["terminal_tab_count"] = number_or(
        "terminal_tab_count",
        terminal_tab_order_.empty() ? statuses.size() : terminal_tab_order_.size());
    snapshot["terminal_show_low_signal"] = terminal_show_low_signal_;
    snapshot["automation_prefix"] = automation_prefix_;
    snapshot["artifact_dir"] = utf8PathString(artifact_dir_);
    snapshot["cmd_path"] = utf8PathString(automation_cmd_path_);
    snapshot["resp_path"] = utf8PathString(automation_resp_path_);
    const std::string run_artifact_u8 = utf8PathString(run_artifact_dir_);
    snapshot["run_artifact_dir"] = nested_string(
        "restore_refs",
        "run_artifact_dir",
        run_artifact_u8);
    const std::string run_log_u8 = utf8PathString(run_log_path_);
    snapshot["run_log_path"] = nested_string(
        "restore_refs",
        "run_log_path",
        run_log_u8);
    const std::string restore_state_u8 = utf8PathString(restore_state_path_);
    snapshot["restore_state_path"] = nested_string(
        "restore_refs",
        "restore_state_path",
        restore_state_u8);
    snapshot["session_title"] = remote_string("session_title", wf_->session_title);
    snapshot["task"] = remote_string("task", wf_->current_task_utf8);
    snapshot["phase"] = remote_string("phase", currentPhaseLabel());
    snapshot["team_mode"] = remote_string("team_mode", teamRunModeWireValue(wf_->run_mode));
    snapshot["session_id"] = remote_string("session_id", wf_->session_id);
    snapshot["project_path"] = remote_string("project_path", wf_->target_project_path);
    snapshot["agents"] = number_or(
        "agents",
        countTreeAgents(wf_->tree_agents) == 0 ? statuses.size() : countTreeAgents(wf_->tree_agents));
    snapshot["sidebar_art_enabled"] = sidebar_art_ != nullptr;
    snapshot["sidebar_art_frame"] = sidebar_art_frame_;
    snapshot["pending_resume_agents"] = nlohmann::json::array();
    snapshot["agent_status_by_agent"] = std::move(statuses);
    snapshot["agent_status_reason_by_agent"] = std::move(reasons);
    const nlohmann::json managed_terminals = buildManagedTerminalSnapshot();
    nlohmann::json managed_terminal_by_agent = buildManagedTerminalByAgentPayload(
        agent_ids,
        managed_terminals,
        [&](const std::string& agent_id) {
            return terminalControlSnapshotForAgent(agent_id, managed_terminals);
        },
        last_terminal_control_action_by_agent_);
    snapshot["managed_terminal_by_agent"] = std::move(managed_terminal_by_agent);
    snapshot["agent_approval_state_by_agent"] = std::move(approvals);
    snapshot["desired_launch_profile_by_agent"] = std::move(desired_profiles);
    snapshot["tree_agents"] = std::move(tree_agents);
    snapshot["tree_children_by_agent"] = std::move(tree_children_by_agent);

    nlohmann::json inspection_state = jsonObjectValueOr(snapshot, "inspection_state");
    inspection_state["snapshot_stale"] =
        console_snapshot_stale_ || !console_runtime_connected_;
    inspection_state["last_snapshot_tick"] = console_last_successful_sync_tick_;
    snapshot["inspection_state"] = inspection_state;

    nlohmann::json health = jsonObjectValueOr(snapshot, "health");
    const std::size_t pending_resumes = wf_->pending_agent_resumes.size();
    for (const auto& [agent_id, _] : wf_->pending_agent_resumes) {
        snapshot["pending_resume_agents"].push_back(agent_id);
    }
    health["pending_resumes"] = pending_resumes;
    health["console_runtime_connected"] = console_runtime_connected_;
    health["console_snapshot_stale"] =
        console_snapshot_stale_ || !console_runtime_connected_;
    health["console_transport_paths_ready"] =
        !console_runtime_cmd_path_.empty() && !console_runtime_resp_path_.empty();
    health["console_inspect_inflight"] = console_inspect_inflight_;
    health["console_last_inspect_status"] = console_last_inspect_status_;
    health["console_last_inspect_error"] = console_last_inspect_error_;
    health["console_last_inspect_result_tick"] = console_last_inspect_result_tick_;
    health["console_runtime_pid"] = console_runtime_pid_;
    snapshot["health"] = health;

    nlohmann::json task_state = jsonObjectValueOr(snapshot, "task_state");
    task_state["phase"] = remote_string("phase", currentPhaseLabel());
    task_state["run_mode"] = remote_string("team_mode", teamRunModeWireValue(wf_->run_mode));
    task_state["task"] = remote_string("task", wf_->current_task_utf8);
    const std::size_t visible_worker_count =
        visible_primary_worker_count(snapshot["agent_status_by_agent"], snapshot["tree_children_by_agent"]);
    const std::size_t visible_done_count = visible_workers_done(snapshot["agent_status_by_agent"]);
    if (!task_state.contains("active_worker_count") || !task_state["active_worker_count"].is_number_integer() ||
        (visible_worker_count > 0 && static_cast<std::size_t>(task_state.value("active_worker_count", 0)) != visible_worker_count)) {
        task_state["active_worker_count"] = visible_worker_count > 0 ? visible_worker_count : wf_->active_worker_count;
    }
    if (!task_state.contains("workers_done") || !task_state["workers_done"].is_number_integer() ||
        (visible_done_count > 0 && static_cast<std::size_t>(task_state.value("workers_done", 0)) < visible_done_count)) {
        task_state["workers_done"] = visible_done_count > 0 ? visible_done_count : wf_->workers_done;
    }
    if (!task_state.contains("workers_errored") || !task_state["workers_errored"].is_number_integer()) {
        task_state["workers_errored"] = wf_->workers_errored;
    }
    task_state["pending_resumes"] = pending_resumes;
    snapshot["task_state"] = task_state;
    snapshot["pending_resumes"] = pending_resumes;
    return snapshot.dump();
}

std::string AppWindow::buildSnapshot() {
    if (console_wrapper_mode_) {
        return buildWrapperShellSnapshot();
    }
    if (!session_restore_service_ || !runtime_host_) {
        return "{}";
    }
    unsigned long long start_tick = GetTickCount64();
    std::string snapshot = session_restore_service_->buildSnapshot({
        .wf = *wf_,
        .host = *runtime_host_,
        .hwnd_value = reinterpret_cast<uintptr_t>(hwnd_),
        .current_tab = current_tab_,
        .phase_label = currentPhaseLabel(),
        .prompt_text = toUtf8(controlText(chat_input_)),
        .window_title = toUtf8(controlText(hwnd_)),
        .background_launch_mode = background_launch_mode_,
        .team_plan_path = teamPlanPath(),
        .selected_agent_id = selected_agent_id_,
        .selected_terminal_id = selected_terminal_agent_id_,
        .terminal_tab_count = terminal_tab_order_.size(),
        .terminal_show_low_signal = terminal_show_low_signal_,
        .automation_prefix = automation_prefix_,
        .artifact_dir = artifact_dir_,
        .automation_cmd_path = automation_cmd_path_,
        .automation_resp_path = automation_resp_path_,
        .run_artifact_dir = run_artifact_dir_,
        .run_log_path = run_log_path_,
        .restore_state_path = restore_state_path_,
        .default_profile = default_profile_,
        .fenrus_launcher_override = fenrus_launcher_override_,
        .fenrus_launcher_follows_shared_profile = fenrus_launcher_sync_with_shared_profile_,
        .codex_cli_available = codexCliAvailable(),
        .codex_cli_path = resolveCodexCliPath(),
        .open_incident_count = ctrl_.countOpenStateAuditIssues(),
        .sidebar_art_enabled = sidebar_art_ != nullptr,
        .sidebar_art_frame = sidebar_art_frame_,
        .status_for_agent = [this](const std::string& agent_id, const std::string&) {
            return derivedVisibleStatus(agent_id);
        },
        .profile_for_agent = [this](const std::string& agent_id) { return profileForAgent(agent_id); },
        .provider_for_agent = [](const std::string& agent_id, const LaunchProfile& profile) {
            return providerNameForAgent(agent_id, profile);
        },
        .status_reason_for_agent = [this](const std::string& agent_id) {
            return buildAgentStatusReason(agent_id);
        },
        .recovery_attention_for_agent = [this](const std::string& agent_id) {
            return agentNeedsRecoveryAttention(agent_id);
        },
        .attention_summary_for_agent = [this](const std::string& agent_id) {
            return buildAgentAttentionSummary(agent_id);
        },
        .approval_state_for_agent = [this](const std::string& agent_id) {
            return buildApprovalState(agent_id);
        },
        .launch_profile_to_json = [](const LaunchProfile& profile) {
            return launchProfileToJson(profile);
        },
    });
    nlohmann::json parsed = nlohmann::json::parse(snapshot, nullptr, false);
    if (parsed.is_object()) {
        std::vector<const TreeAgent*> flat_agents;
        flattenTreeAgents(wf_->tree_agents, flat_agents);
        std::vector<std::string> agent_ids;
        agent_ids.reserve(flat_agents.size());
        for (const TreeAgent* agent : flat_agents) {
            if (agent) {
                agent_ids.push_back(agent->id);
            }
        }
        const nlohmann::json managed_terminals = buildManagedTerminalSnapshot();
        nlohmann::json managed_terminal_by_agent = buildManagedTerminalByAgentPayload(
            agent_ids,
            managed_terminals,
            [&](const std::string& agent_id) {
                return terminalControlSnapshotForAgent(agent_id, managed_terminals);
            },
            last_terminal_control_action_by_agent_);
        parsed["managed_terminal_by_agent"] = std::move(managed_terminal_by_agent);
        snapshot = parsed.dump();
    }
    appendUiTraceTiming("snapshot_build", GetTickCount64() - start_tick);
    return snapshot;
}

void AppWindow::showRecentRestoreMenu() {
    constexpr unsigned long long kRestoreEntryCacheMs = 5000;
    unsigned long long now = static_cast<unsigned long long>(GetTickCount64());
    if (!console_wrapper_mode_ && (wf_->recent_restore_entries.empty() ||
        wf_->recent_restore_entries_refresh_tick == 0 ||
        now < wf_->recent_restore_entries_refresh_tick ||
        now - wf_->recent_restore_entries_refresh_tick >= kRestoreEntryCacheMs)) {
        refreshRecentRestoreEntries();
    }

    HMENU menu = CreatePopupMenu();
    if (!menu) {
        return;
    }

    if (wf_->recent_restore_entries.empty()) {
        AppendMenuW(menu, MF_GRAYED | MF_STRING, IDM_RECENT_RESTORE_BASE, L"No recent sessions");
    } else {
        for (size_t i = 0; i < wf_->recent_restore_entries.size() && i < kMaxRecentRestoreSessions; ++i) {
            const auto& entry = wf_->recent_restore_entries[i];
            std::wstring line;
            if (!entry.saved_at.empty()) {
                line += utf8ToWideLocal(entry.saved_at) + L"  ";
            }
            line += shutdownStateBadge(entry.shutdown_state);
            if (!entry.phase.empty()) {
                line += L"[" + utf8ToWideLocal(entry.phase) + L"] ";
            }
            if (!entry.project_path.empty()) {
                std::filesystem::path project = std::filesystem::u8path(entry.project_path);
                line += L"[" + project.filename().wstring() + L"] ";
            }
            if (!entry.session_id.empty()) {
                line += L"[#" + compactSessionIdDisplayWide(entry.session_id) + L"] ";
            }
            if (!entry.session_title.empty()) {
                line += ellipsizeWide(utf8ToWideLocal(entry.session_title), 72);
            } else if (!entry.task_excerpt.empty()) {
                line += ellipsizeWide(utf8ToWideLocal(entry.task_excerpt), 72);
            } else {
                line += L"(untitled session)";
            }
            AppendMenuW(menu, MF_STRING, IDM_RECENT_RESTORE_BASE + static_cast<UINT>(i), line.c_str());
        }
    }

    RECT rc{};
    GetWindowRect(restore_button_, &rc);
    TrackPopupMenu(menu, TPM_LEFTALIGN | TPM_TOPALIGN | TPM_RIGHTBUTTON, rc.left, rc.bottom, 0, hwnd_, nullptr);
    DestroyMenu(menu);
}

void AppWindow::startQueuedTeamPlanWrite() {
    PendingTeamPlanWrite request;
    {
        std::lock_guard lock(background_write_mutex_);
        if (team_plan_write_in_flight_ || !queued_team_plan_write_.has_value()) {
            return;
        }
        team_plan_write_in_flight_ = true;
        request = std::move(*queued_team_plan_write_);
        queued_team_plan_write_.reset();
    }

    HWND notify = hwnd_;
    std::thread([notify, request = std::move(request)]() mutable {
        try {
            std::error_code ec;
            if (!request.path.empty() && !request.markdown.empty()) {
                std::filesystem::create_directories(request.path.parent_path(), ec);
                if (!ec) {
                    std::filesystem::path tmp = request.path;
                    tmp += ".tmp";
                    {
                        std::ofstream out(tmp, std::ios::binary | std::ios::trunc);
                        if (out) {
                            out << request.markdown;
                        }
                    }
                    ec.clear();
                    std::filesystem::rename(tmp, request.path, ec);
                    if (ec) {
                        std::filesystem::remove(request.path, ec);
                        ec.clear();
                        std::filesystem::rename(tmp, request.path, ec);
                    }
                }
            }
        } catch (...) {
        }
        if (notify && IsWindow(notify)) {
            auto* generation = new unsigned long long(request.generation);
            PostMessageW(notify, WM_TEAM_PLAN_WRITE_COMPLETE, 0, reinterpret_cast<LPARAM>(generation));
        }
    }).detach();
}

void AppWindow::queueTreeRefresh() {
    tree_refresh_dirty_ = true;
}

void AppWindow::queueTerminalTabsRefresh() {
    terminal_tabs_dirty_ = true;
}

void AppWindow::queueTerminalSelectionRefresh(bool include_runtime_resize) {
    terminal_selection_dirty_ = true;
    terminal_runtime_resize_dirty_ = terminal_runtime_resize_dirty_ || include_runtime_resize;
    if (in_move_size_loop_ || terminal_refresh_posted_) {
        return;
    }
    terminal_refresh_posted_ = true;
    PostMessageW(hwnd_, WM_DEFERRED_TERMINAL_REFRESH, 0, 0);
}

void AppWindow::markSummaryDirty() {
    summary_dirty_ = true;
}

void AppWindow::flushDeferredUiRefreshes(bool force_summary) {
    const bool automation_pending = automationCommandPending();
    const bool slice_refreshes =
        automation_pending || (console_wrapper_mode_ && console_runtime_connected_);
    if (automation_pending) {
        return;
    }
    if (console_wrapper_mode_ && console_runtime_connected_) {
        pollConsoleSelectionSync();
    }
    if (tree_refresh_dirty_) {
        refreshTree();
        tree_refresh_dirty_ = false;
        if (slice_refreshes || automationCommandPending()) {
            return;
        }
    }
    if (terminal_tabs_dirty_) {
        syncTerminalTabs();
        terminal_tabs_dirty_ = false;
        if (slice_refreshes || automationCommandPending()) {
            return;
        }
    }
    if (terminal_selection_dirty_) {
        flushDeferredTerminalSelectionRefresh();
        if ((slice_refreshes && !terminal_selection_dirty_) || automationCommandPending()) {
            return;
        }
    }
    if ((summary_dirty_ || (force_summary && summaryNeedsRefresh())) &&
        (!console_wrapper_mode_ ||
         wf_->phase == Phase::Complete ||
         wf_->phase == Phase::Idle)) {
        ensureSummaryVisibleContent();
        summary_dirty_ = false;
    }
}

void AppWindow::flushDeferredTerminalSelectionRefresh() {
    if (!terminal_selection_dirty_) {
        return;
    }
    if (automationCommandPending()) {
        return;
    }
    if (current_tab_ != 1 && !terminal_runtime_resize_dirty_) {
        return;
    }

    const std::string target_agent = selected_terminal_agent_id_;
    const bool should_resize = terminal_runtime_resize_dirty_;
    const unsigned long long now = static_cast<unsigned long long>(GetTickCount64());
    if (console_wrapper_mode_ && current_tab_ == 1 && !should_resize) {
        const unsigned long long refresh_interval_ms =
            envUnsignedLongLongOrDefault("WIZARD_TEAM_APP_TERMINAL_REFRESH_MS", 250ULL);
        if (terminal_last_refresh_tick_ != 0 &&
            now >= terminal_last_refresh_tick_ &&
            now - terminal_last_refresh_tick_ < refresh_interval_ms) {
            return;
        }
    }
    terminal_selection_dirty_ = false;
    terminal_runtime_resize_dirty_ = false;

    if (current_tab_ == 1) {
        const bool defer_wrapper_render_for_automation =
            console_wrapper_mode_ &&
            now < automation_terminal_render_cooldown_until_tick_;
        if (!defer_wrapper_render_for_automation) {
            renderSelectedTerminalReadable();
        }
        terminal_last_refresh_tick_ = now;
    }

    if (!should_resize || target_agent.empty()) {
        return;
    }

    AgentProcess* proc = latestProcessForAgent(target_agent);
    if (!proc || !proc->isInteractive() || !terminal_view_->hwnd()) {
        return;
    }

    const short cols = static_cast<short>(std::max(40, terminal_view_->visibleCols()));
    const short rows = static_cast<short>(std::max(10, terminal_view_->visibleRows()));
    const auto requested = std::make_pair(cols, rows);
    auto it = terminal_last_requested_size_by_agent_.find(target_agent);
    if (it != terminal_last_requested_size_by_agent_.end() && it->second == requested) {
        return;
    }
    terminal_last_requested_size_by_agent_[target_agent] = requested;
    resizeRuntimeSession(target_agent, cols, rows);
}

void AppWindow::applyDeferredRestoreRepair() {
    if (!session_restore_service_ || !runtime_host_) {
        return;
    }

    const auto restore_repair = session_restore_service_->repairRestoredRuntimeState({
        .wf = *wf_,
        .host = *runtime_host_,
        .resolve_agent_id_for_session = [this](std::string_view process_id) {
            return resolveAgentIdForProcess(std::string(process_id));
        },
        .leader_baseline_status = [this](const std::string& agent_id) {
            return leaderBaselineStatus(agent_id);
        },
    });
    if (!restore_repair.recovered_erasmus_plan.empty()) {
        addChatLine(
            L"Erasmus",
            toWide(restore_repair.recovered_erasmus_plan),
            kErasmusColor,
            true);
        addChatLine(
            L"System",
            L"Recovered Erasmus plan from process output (" +
                std::to_wstring(restore_repair.recovered_erasmus_plan.size()) + L" chars).",
            kDimText);
    }
    if (restore_repair.normalized_stale_sessions > 0) {
        appendRunLogEvent(
            "restore_normalized_stale_sessions",
            std::to_string(restore_repair.normalized_stale_sessions));
    }
}

void AppWindow::shutdownAutomation() {
    if (!automation_controller_) {
        return;
    }
    automation_controller_->shutdown(
        {automation_prefix_,
         automation_cmd_path_,
         automation_resp_path_,
         automation_events_path_,
         run_log_path_,
         artifact_dir_,
         run_artifact_dir_,
         restore_state_path_,
         auto_last_seq_,
         keep_automation_artifacts_,
         headless_prompts_,
         automation_trust_decision_},
        *wf_);
}

void AppWindow::writeBeaconFile() {
    if (!automation_controller_) {
        return;
    }
    automation_controller_->writeBeaconFile(
        {automation_prefix_,
         automation_cmd_path_,
         automation_resp_path_,
         automation_events_path_,
         run_log_path_,
         artifact_dir_,
         run_artifact_dir_,
         restore_state_path_,
         auto_last_seq_,
         keep_automation_artifacts_,
         headless_prompts_,
         automation_trust_decision_},
        *wf_,
        reinterpret_cast<uintptr_t>(hwnd_));
}

bool AppWindow::ensureCodexEnvironment(const LaunchProfile& profile, const std::string& cwd) {
    if (!environment_service_) {
        return false;
    }
    const auto result = environment_service_->ensureCodexEnvironment(
        *wf_,
        default_profile_,
        profile,
        cwd,
        cliPresetLabel(),
        headless_prompts_,
        automation_trust_decision_,
        wf_->target_project_path);
    if (result.restart_project_scan_now) {
        startProjectScan("trust approved");
    }
    return result.ok;
}

bool AppWindow::ensureCodexMcpServer() {
    return environment_service_ &&
           environment_service_->ensureCodexMcpServer(*wf_, default_profile_, wf_->target_project_path);
}

bool AppWindow::ensureProjectTrust(const std::string& cwd) {
    if (console_wrapper_mode_ && console_runtime_connected_) {
        nlohmann::json response;
        std::string error;
        nlohmann::json command = {
            {"cmd", "request_project_trust"},
            {"cwd", cwd},
        };
        if (automation_trust_decision_.has_value()) {
            command = {
                {"cmd", "answer_trust_prompt"},
                {"approved", automation_trust_decision_.value()},
            };
        }
        if (sendCommandToConsoleRuntime(
                command,
                5000,
                response,
                error) &&
            response.value("status", std::string{}) == "ok") {
            automation_trust_decision_.reset();
            wf_->trust_status = jsonStringValueOr(response, "trust_status");
            wf_->pending_trust_project = jsonStringValueOr(response, "pending_trust_project");
            if (!wf_->pending_agent_resumes.empty()) {
                resumePendingAgentPrompts(L"Trust", true);
            }
            return true;
        }
    }
    if (!environment_service_) {
        return false;
    }
    const auto outcome = environment_service_->ensureProjectTrust(
        *wf_,
        cwd,
        cliPresetLabel(),
        headless_prompts_ || automation_trust_decision_.has_value(),
        automation_trust_decision_,
        wf_->target_project_path);
    if (outcome.restart_project_scan_now) {
        startProjectScan("trust approved");
    }
    if (outcome.ok && !wf_->pending_agent_resumes.empty()) {
        resumePendingAgentPrompts(L"Trust", true);
    }
    return outcome.ok;
}

std::filesystem::path AppWindow::resolveRepoRoot() const {
    return environment_service_ ? environment_service_->resolveRepoRoot() : std::filesystem::path{};
}

std::wstring AppWindow::toWide(const std::string& s) {
    if (s.empty()) {
        return {};
    }
    int len = MultiByteToWideChar(CP_UTF8, 0, s.c_str(), -1, nullptr, 0);
    if (len <= 0) {
        return {};
    }
    std::wstring ws(static_cast<size_t>(len), L'\0');
    MultiByteToWideChar(CP_UTF8, 0, s.c_str(), -1, ws.data(), len);
    ws.resize(static_cast<size_t>(len - 1));
    return ws;
}

std::string AppWindow::toUtf8(const std::wstring& s) {
    if (s.empty()) {
        return {};
    }
    int len = WideCharToMultiByte(CP_UTF8, 0, s.c_str(), -1, nullptr, 0, nullptr, nullptr);
    if (len <= 0) {
        return {};
    }
    std::string out(static_cast<size_t>(len), '\0');
    WideCharToMultiByte(CP_UTF8, 0, s.c_str(), -1, out.data(), len, nullptr, nullptr);
    out.resize(static_cast<size_t>(len - 1));
    return out;
}

std::string AppWindow::jsonEscape(const std::string& s) {
    std::string out;
    out.reserve(s.size() + 8);
    for (char ch : s) {
        switch (ch) {
        case '"': out += "\\\""; break;
        case '\\': out += "\\\\"; break;
        case '\n': out += "\\n"; break;
        case '\r': out += "\\r"; break;
        case '\t': out += "\\t"; break;
        default: out.push_back(ch); break;
        }
    }
    return out;
}

std::string AppWindow::quoteCmdArg(const std::string& arg) {
    return team_app::quoteWindowsArgForCreateProcess(arg);
}

LaunchPreset AppWindow::presetFromComboIndex(int idx) {
    switch (idx) {
    case 1:
        return LaunchPreset::Codex;
    case 2:
        return LaunchPreset::ClaudeLegacy;
    case 3:
        return LaunchPreset::CustomLegacy;
    case 4:
        return LaunchPreset::Gemini;
    default:
        return LaunchPreset::ClaudeCode;
    }
}

int AppWindow::comboIndexForPreset(LaunchPreset preset) {
    switch (preset) {
    case LaunchPreset::Codex:
        return 1;
    case LaunchPreset::ClaudeLegacy:
        return 2;
    case LaunchPreset::CustomLegacy:
        return 3;
    case LaunchPreset::Gemini:
        return 4;
    case LaunchPreset::ClaudeCode:
    default:
        return 0;
    }
}

AppWindow::TeamRunMode AppWindow::teamRunModeFromComboIndex(int idx) {
    switch (idx) {
    case 2:
        return TeamRunMode::Full;
    case 1:
        return TeamRunMode::Simple;
    case 0:
    default:
        return TeamRunMode::Agent;
    }
}

int AppWindow::comboIndexForTeamRunMode(TeamRunMode mode) {
    switch (mode) {
    case TeamRunMode::Full:
        return 2;
    case TeamRunMode::Simple:
        return 1;
    case TeamRunMode::Agent:
    default:
        return 0;
    }
}

LRESULT CALLBACK AppWindow::chatSubclass(HWND hwnd, UINT msg, WPARAM wp, LPARAM lp) {
    if (msg == WM_SETFOCUS || msg == WM_KILLFOCUS || msg == WM_ENABLE ||
        msg == WM_THEMECHANGED || msg == WM_STYLECHANGED) {
        repaintEditChrome(hwnd);
    }
    if (msg == WM_KEYDOWN && (wp == VK_UP || wp == VK_DOWN) &&
        g_app->canUseHistoryNavigation(hwnd, wp == VK_UP)) {
        if (g_app->navigateUserMessageHistory(wp == VK_UP)) {
            return 0;
        }
    }
    if (msg == WM_KEYDOWN && wp == VK_RETURN) {
        if ((GetKeyState(VK_SHIFT) & 0x8000) != 0) {
            return CallWindowProcW(g_app->orig_chat_proc_, hwnd, msg, wp, lp);
        }
        PostMessageW(GetParent(hwnd), WM_COMMAND, MAKEWPARAM(IDC_CHAT_SEND, BN_CLICKED), 0);
        return 0;
    }
    if (msg == WM_CHAR && wp == VK_RETURN && (GetKeyState(VK_SHIFT) & 0x8000) == 0) {
        return 0;
    }
    if (msg == WM_GETDLGCODE) {
        return DLGC_WANTALLKEYS | CallWindowProcW(g_app->orig_chat_proc_, hwnd, msg, wp, lp);
    }
    LRESULT result = CallWindowProcW(g_app->orig_chat_proc_, hwnd, msg, wp, lp);
    if (msg == WM_PASTE || msg == WM_SETTEXT) {
        SendMessageW(hwnd, EM_SCROLLCARET, 0, 0);
    }
    return result;
}

LRESULT CALLBACK AppWindow::terminalSubclass(HWND hwnd, UINT msg, WPARAM wp, LPARAM lp) {
    if (msg == WM_SETFOCUS || msg == WM_KILLFOCUS || msg == WM_ENABLE ||
        msg == WM_THEMECHANGED || msg == WM_STYLECHANGED) {
        repaintEditChrome(hwnd);
    }
    if (msg == WM_KEYDOWN && wp == VK_RETURN) {
        if ((GetKeyState(VK_SHIFT) & 0x8000) != 0) {
            return CallWindowProcW(g_app->orig_terminal_proc_, hwnd, msg, wp, lp);
        }
        PostMessageW(GetParent(hwnd), WM_COMMAND, MAKEWPARAM(IDC_TERMINAL_SEND, BN_CLICKED), 0);
        return 0;
    }
    if (msg == WM_CHAR && wp == VK_RETURN && (GetKeyState(VK_SHIFT) & 0x8000) == 0) {
        return 0;
    }
    if (msg == WM_GETDLGCODE) {
        return DLGC_WANTALLKEYS | CallWindowProcW(g_app->orig_terminal_proc_, hwnd, msg, wp, lp);
    }
    LRESULT result = CallWindowProcW(g_app->orig_terminal_proc_, hwnd, msg, wp, lp);
    if (msg == WM_PASTE || msg == WM_SETTEXT) {
        SendMessageW(hwnd, EM_SCROLLCARET, 0, 0);
    }
    return result;
}

// в”Ђв”Ђ WorkflowDelegate implementation в”Ђв”Ђв”Ђв”Ђв”Ђв”Ђв”Ђв”Ђв”Ђв”Ђв”Ђв”Ђв”Ђв”Ђв”Ђв”Ђв”Ђв”Ђв”Ђв”Ђв”Ђв”Ђв”Ђв”Ђв”Ђв”Ђв”Ђв”Ђв”Ђ

void AppWindow::onChatLine(team_app::ChatLineRole role,
                           const std::string& sender_utf8,
                           const std::string& text_utf8,
                           bool plan_related) {
    COLORREF color = kDimText;
    switch (role) {
    case team_app::ChatLineRole::System:  color = kTextColor;    break;
    case team_app::ChatLineRole::Erasmus: color = kErasmusColor; break;
    case team_app::ChatLineRole::Fenrus:  color = kFenrusColor;  break;
    case team_app::ChatLineRole::Erana:   color = kEranaColor;   break;
    case team_app::ChatLineRole::Worker:  color = kWorkerColor;  break;
    case team_app::ChatLineRole::Error:   color = kErrorColor;   break;
    case team_app::ChatLineRole::User:    color = kTextColor;    break;
    case team_app::ChatLineRole::Dim:     color = kDimText;      break;
    }
    addChatLine(toWide(sender_utf8), toWide(text_utf8), color, plan_related);
}

void AppWindow::onRunLogEvent(const std::string& event, const std::string& detail) {
    appendRunLogEvent(event, detail);
}

bool AppWindow::agentHasTagActiveOrQueued(const std::string& agent_id,
                                          const std::string& tag) const {
    AgentProcess* proc = latestProcessForAgent(agent_id);
    return proc && proc->hasTagActiveOrQueued(tag);
}

void AppWindow::onStateAuditIssue(const std::string& title,
                                  const std::string& detail) {
    appendStateAuditIssueMarkdown(run_artifact_dir_, title, detail);
}

// в”Ђв”Ђ Step 5e delegate overrides в”Ђв”Ђв”Ђв”Ђв”Ђв”Ђв”Ђв”Ђв”Ђв”Ђв”Ђв”Ђв”Ђв”Ђв”Ђв”Ђв”Ђв”Ђв”Ђв”Ђв”Ђв”Ђв”Ђв”Ђв”Ђв”Ђв”Ђв”Ђв”Ђв”Ђв”Ђв”Ђв”Ђв”Ђв”Ђв”Ђ

std::vector<std::string> AppWindow::activeExecAgentIds() const {
    std::vector<std::string> ids;
    std::set<std::string> seen;
    for (auto* proc : const_cast<AgentManager&>(agents_).getAll()) {
        if (!proc || !proc->usesExecTransport()) {
            continue;
        }
        std::string agent_id = resolveAgentIdForProcess(proc->id);
        if (agent_id.empty()) {
            continue;
        }
        if (latestProcessForAgent(agent_id) != proc) {
            continue;
        }
        if (seen.insert(agent_id).second) {
            ids.push_back(agent_id);
        }
    }
    return ids;
}

bool AppWindow::legacyProcessNeedsRecovery(const std::string& proc_id,
                                           const std::string& agent_id) const {
    AgentProcess* proc = const_cast<AgentManager&>(agents_).get(proc_id);
    if (!proc) {
        return false;
    }
    if (proc->backend != SessionBackend::LegacyPipe) {
        return false;
    }
    if (latestProcessForAgent(agent_id) != proc) {
        return false;
    }
    if (proc->status == AgentStatus::Starting) {
        return false;
    }
    if (proc->status == AgentStatus::Running && proc->hProcess) {
        return false;
    }
    if (proc->status == AgentStatus::Done) {
        return false;
    }
    if (proc->hasFinishedRun() && !proc->completionHandled) {
        return false;
    }

    return true;
}

WorkflowDelegate::AgentProcessSnapshot
AppWindow::agentProcessSnapshot(const std::string& agent_id) const {
    WorkflowDelegate::AgentProcessSnapshot snap;
    AgentProcess* proc = latestProcessForAgent(agent_id);
    if (!proc) {
        return snap;
    }
    snap.exists = true;
    snap.uses_exec_transport = proc->usesExecTransport();
    snap.awaiting_response = proc->awaitingResponse();
    snap.waiting_for_server_reply = proc->waitingForServerReply();
    snap.has_finished_run = proc->hasFinishedRun();
    snap.completion_handled = proc->completionHandled;
    snap.backend_is_legacy_pipe = (proc->backend == SessionBackend::LegacyPipe);
    snap.is_done = proc->isDone();
    snap.server_wait_ms = proc->serverWaitDurationMs();
    snap.idle_ms = proc->idleDurationMs();
    snap.run_ms = proc->runDurationMs();
    snap.active_task_tag = proc->activeTaskTag();
    snap.meaningful_output_size = meaningfulOutputSize(proc);
    return snap;
}

WorkflowDelegate::AgentFailedRunSnapshot
AppWindow::agentFailedRunSnapshot(const std::string& agent_id) const {
    WorkflowDelegate::AgentFailedRunSnapshot snap;
    AgentProcess* proc = latestProcessForAgent(agent_id);
    if (!proc) {
        return snap;
    }
    if (auto failed = proc->failedRun()) {
        snap.present = true;
        snap.prompt = failed->prompt;
        snap.tag = failed->tag;
        snap.detail = failed->detail;
        snap.likely_transient = failed->likely_transient;
    }
    return snap;
}

WorkflowDelegate::ManagedTerminalSnapshot
AppWindow::agentManagedTerminalSnapshot(const std::string& agent_id) const {
    return managedTerminalSnapshotForAgent(buildManagedTerminalSnapshot(), agent_id);
}

std::string AppWindow::getAgentLatestError(const std::string& agent_id) const {
    AgentProcess* proc = latestProcessForAgent(agent_id);
    if (!proc) {
        return {};
    }
    if (proc->status == AgentStatus::Error) {
        std::string detail = proc->startupFailureDetail();
        if (detail.empty()) {
            auto failed = proc->failedRun();
            if (failed.has_value()) {
                detail = failed->detail;
            }
        }
        return detail;
    }
    return {};
}

void AppWindow::clearAgentFailedRun(const std::string& agent_id) {
    if (AgentProcess* proc = latestProcessForAgent(agent_id)) {
        proc->clearFailedRun();
    }
}

bool AppWindow::abortStalledAgent(const std::string& agent_id,
                                  const std::string& reason) {
    AgentProcess* proc = latestProcessForAgent(agent_id);
    return proc && proc->abortStalledRun(reason);
}

bool AppWindow::nudgeStalledAgent(const std::string& agent_id,
                                  const std::string& prompt,
                                  const std::string& tag,
                                  const std::string& reason) {
    AgentProcess* proc = latestProcessForAgent(agent_id);
    if (!proc || proc->isDone() || trimCopy(prompt).empty() || tag.empty()) {
        return false;
    }
    if (proc->usesExecTransport()) {
        if (!proc->interruptActiveRun(reason, true)) {
            return false;
        }
        return queueRuntimePrompt(proc->id, prompt, tag, true, true);
    }
    proc->sendInput(prompt, true);
    return true;
}

void AppWindow::markAgentTerminationHandled(const std::string& agent_id) {
    if (AgentProcess* proc = latestProcessForAgent(agent_id)) {
        handleAgentTermination(proc->id);
        markRuntimeSessionCompletionHandled(proc->id);
    }
}

std::string AppWindow::agentDerivedVisibleStatus(const std::string& agent_id) const {
    return derivedVisibleStatus(agent_id);
}

std::string AppWindow::agentVisibleStatusReason(const std::string& agent_id) const {
    return buildAgentStatusReason(agent_id);
}

void AppWindow::requestResumePendingAgentPrompts(const std::string& sender_utf8,
                                                 bool force_resume) {
    std::wstring sender(sender_utf8.begin(), sender_utf8.end());
    resumePendingAgentPrompts(sender, force_resume);
}

// в”Ђв”Ђ Step 5f delegate overrides в”Ђв”Ђв”Ђв”Ђв”Ђв”Ђв”Ђв”Ђв”Ђв”Ђв”Ђв”Ђв”Ђв”Ђв”Ђв”Ђв”Ђв”Ђв”Ђв”Ђв”Ђв”Ђв”Ђв”Ђв”Ђв”Ђв”Ђв”Ђв”Ђв”Ђв”Ђв”Ђв”Ђв”Ђв”Ђ

std::size_t AppWindow::agentTranscriptSize(const std::string& agent_id) const {
    return buildAgentTranscript(agent_id).size();
}

bool AppWindow::interruptActiveAgentRun(const std::string& agent_id,
                                        const std::string& reason) {
    AgentProcess* proc = latestProcessForAgent(agent_id);
    if (!proc) return false;
    proc->interruptActiveRun(reason);
    return true;
}

// в”Ђв”Ђ Step 5g delegate overrides в”Ђв”Ђв”Ђв”Ђв”Ђв”Ђв”Ђв”Ђв”Ђв”Ђв”Ђв”Ђв”Ђв”Ђв”Ђв”Ђв”Ђв”Ђв”Ђв”Ђв”Ђв”Ђв”Ђв”Ђв”Ђв”Ђв”Ђв”Ђв”Ђв”Ђв”Ђв”Ђв”Ђв”Ђв”Ђ

double AppWindow::agentCpuUsagePercent(const std::string& agent_id) const {
    AgentProcess* proc = latestProcessForAgent(agent_id);
    if (!proc) {
        return 0.0;
    }
    return proc->sampleCpuUsagePercent();
}

std::string AppWindow::agentCurrentModel(const std::string& agent_id) const {
    return profileForAgent(agent_id).model;
}

std::string AppWindow::lastRuntimeDispatchFailureDetail(const std::string& agent_id) const {
    if (const auto it = runtime_dispatch_failure_details_.find(agent_id);
        it != runtime_dispatch_failure_details_.end()) {
        return it->second;
    }
    return {};
}

void AppWindow::setAgentModelOverride(const std::string& agent_id,
                                      const std::string& model) {
    LaunchProfile profile = profileForAgent(agent_id);
    const LaunchPreset previous_preset = profile.preset;
    const LaunchPreset target_preset =
        inferredPresetForModelOverridePortable(model, profile.preset);
    profile.preset = target_preset;
    profile.interactive_backend = defaultSessionBackendForPresetPortable(target_preset);
    profile.model = model;
    profile.follow_default_launcher = target_preset == default_profile_.preset;
    if (target_preset != previous_preset) {
        profile.command.clear();
        profile.args.clear();
        profile.reasoning_effort = defaultReasoningEffortForPresetPortable(target_preset);
    }
    applyProfileToAgent(agent_id, profile, false);
}

void AppWindow::setAgentReasoningEffortOverride(const std::string& agent_id,
                                                const std::string& effort) {
    LaunchProfile profile = profileForAgent(agent_id);
    profile.reasoning_effort = effort;
    applyProfileToAgent(agent_id, profile, false);
}

void AppWindow::onAgentStatusChanged(const std::string& agent_id,
                                     const std::string& new_status) {
    // Sidebar portrait refresh for leaders
    if ((agent_id == "erasmus" || agent_id == "fenrus") && sidebar_art_) {
        InvalidateRect(sidebar_art_, nullptr, FALSE);
    }
    // Update tree view text
    const TreeAgent* agent = findTreeAgent(wf_->tree_agents, agent_id);
    if (agent) {
        std::wstring tree_text = agent->label + L" [" + toWide(new_status) + L"]";
        if (!updateTreeItemText(tree_view_, agent_id, tree_text)) {
            refreshTree();
        }
    }
}

void AppWindow::onPhaseChanged(team_app::Phase /*old_phase*/, team_app::Phase /*new_phase*/,
                               const std::string& /*reason*/) {
    // Currently handled inline by callers; this hook exists for future use.
}

void AppWindow::onStatusBarUpdate(int part, const std::string& text_utf8) {
    setStatusText(part, toWide(text_utf8));
}

void AppWindow::onTreeRefreshNeeded() {
    queueTreeRefresh();
}

void AppWindow::onTerminalTabsChanged() {
    queueTerminalTabsRefresh();
}

void AppWindow::onTeamPlanRefreshNeeded() {
    refreshTeamPlanFile();
}

std::string AppWindow::requestAgentSession(const std::string& id,
                                           const std::string& label_utf8,
                                           const std::string& role,
                                           const team_app::LaunchProfileRef& /*profile*/,
                                           const std::string& /*prompt*/,
                                           const std::string& cwd) {
    return ensureAgentSession(id, toWide(label_utf8), role, cwd);
}

bool AppWindow::requestPromptQueue(const std::string& process_id,
                                   const std::string& prompt,
                                   const std::string& tag,
                                   bool resume_context,
                                   bool prioritize) {
    return queueRuntimePrompt(process_id, prompt, tag, resume_context, prioritize);
}

bool AppWindow::requestProjectTrust(const std::string& cwd) {
    return ensureProjectTrust(cwd);
}

std::string AppWindow::requestAgentTranscript(const std::string& agent_id) const {
    return buildAgentTranscript(agent_id);
}

unsigned long long AppWindow::currentTickMs() const {
    return static_cast<unsigned long long>(GetTickCount64());
}

CommandResult AppWindow::runCommand(const std::vector<std::string>& command_args,
                                    const std::string& cwd,
                                    int timeout_ms) {
    return agents_.runCommand(command_args, cwd, timeout_ms);
}

bool AppWindow::confirmProjectTrust(const std::wstring& message,
                                    const std::wstring& title) {
    return MessageBoxW(hwnd_, message.c_str(), title.c_str(), MB_ICONQUESTION | MB_YESNO) == IDYES;
}

std::wstring AppWindow::toWideText(const std::string& text) const {
    return toWide(text);
}

std::string AppWindow::buildSnapshotJson() {
    return buildSnapshot();
}

std::string AppWindow::buildLightweightSnapshotJson() {
    nlohmann::json snapshot = nlohmann::json::object();
    std::vector<std::string> agent_ids;

    if (console_wrapper_mode_) {
        const auto nested_string = [&](std::string_view object_key,
                                       std::string_view field_key,
                                       const std::string& fallback = std::string()) {
            const auto outer_it = snapshot.find(std::string(object_key));
            if (outer_it != snapshot.end() && outer_it->is_object()) {
                const auto inner_it = outer_it->find(std::string(field_key));
                if (inner_it != outer_it->end() && inner_it->is_string()) {
                    return inner_it->get<std::string>();
                }
            }
            return fallback;
        };
        const auto first_tree_agent_id = [&](const nlohmann::json& tree_agents) -> std::string {
            if (!tree_agents.is_array()) {
                return {};
            }
            std::function<std::string(const nlohmann::json&)> walk =
                [&](const nlohmann::json& node) -> std::string {
                if (!node.is_object()) {
                    return {};
                }
                const std::string id = jsonStringValueOr(node, "id");
                if (!trimCopy(id).empty()) {
                    return id;
                }
                const auto child_it = node.find("children");
                if (child_it != node.end() && child_it->is_array()) {
                    for (const auto& child : *child_it) {
                        const std::string child_id = walk(child);
                        if (!trimCopy(child_id).empty()) {
                            return child_id;
                        }
                    }
                }
                return {};
            };
            for (const auto& node : tree_agents) {
                const std::string id = walk(node);
                if (!trimCopy(id).empty()) {
                    return id;
                }
            }
            return {};
        };
        const auto remote_string = [&](std::string_view key,
                                       const std::string& fallback = std::string()) {
            const auto it = snapshot.find(std::string(key));
            if (it != snapshot.end() && it->is_string()) {
                const std::string value = trimCopy(it->get<std::string>());
                if (!value.empty()) {
                    return value;
                }
            }
            return fallback;
        };
        const auto number_or = [&](std::string_view key, std::size_t fallback) {
            const auto it = snapshot.find(std::string(key));
            if (it == snapshot.end()) {
                return fallback;
            }
            if (it->is_number_unsigned()) {
                return static_cast<std::size_t>(it->get<std::uint64_t>());
            }
            if (it->is_number_integer()) {
                const auto value = it->get<std::int64_t>();
                return value >= 0 ? static_cast<std::size_t>(value) : fallback;
            }
            return fallback;
        };
        if (console_pending_snapshot_dirty_ && console_pending_snapshot_.is_object()) {
            snapshot = console_pending_snapshot_;
        } else {
            try {
                if (!trimCopy(console_last_snapshot_payload_).empty()) {
                    snapshot = nlohmann::json::parse(console_last_snapshot_payload_);
                }
            } catch (...) {
                snapshot = nlohmann::json::object();
            }
        }
        if (!snapshot.is_object()) {
            snapshot = nlohmann::json::object();
        }
        snapshot = normalizeConsoleSnapshotForUi(snapshot);
        std::function<void(const std::vector<TreeAgent>&)> append_agent_ids =
            [&](const std::vector<TreeAgent>& agents) {
                for (const auto& agent : agents) {
                    agent_ids.push_back(agent.id);
                    append_agent_ids(agent.children);
                }
            };
        append_agent_ids(wf_->tree_agents);
        const nlohmann::json remote_statuses =
            jsonObjectValueOr(snapshot, "agent_status_by_agent");
        const auto visible_primary_worker_count = [&](const nlohmann::json& status_map,
                                                      const nlohmann::json& tree_agents_payload) {
            std::size_t count = 0;
            if (tree_agents_payload.is_array()) {
                for (const auto& root : tree_agents_payload) {
                    if (!root.is_object() || root.value("id", std::string{}) != "erasmus") {
                        continue;
                    }
                    const auto children_it = root.find("children");
                    if (children_it == root.end() || !children_it->is_array()) {
                        continue;
                    }
                    for (const auto& child : *children_it) {
                        if (child.is_object() && isPrimaryWorkerId(child.value("id", std::string{}))) {
                            ++count;
                        }
                    }
                }
            }
            if (count > 0) {
                return count;
            }
            if (status_map.is_object()) {
                for (auto it = status_map.begin(); it != status_map.end(); ++it) {
                    if (isPrimaryWorkerId(it.key())) {
                        ++count;
                    }
                }
            }
            return count;
        };
        const auto visible_workers_done = [&](const nlohmann::json& status_map) {
            std::size_t done = 0;
            if (!status_map.is_object()) {
                return done;
            }
            for (auto it = status_map.begin(); it != status_map.end(); ++it) {
                if (!isPrimaryWorkerId(it.key()) || !it.value().is_string()) {
                    continue;
                }
                const std::string status = trimCopy(it.value().get<std::string>());
                if (status == "done" || status == "complete") {
                    ++done;
                }
            }
            return done;
        };
        snapshot["status"] = "ok";
        snapshot["tab"] = current_tab_;
        const nlohmann::json remote_tree_agents = jsonArrayValueOr(snapshot, "tree_agents");
        const std::string first_terminal_candidate =
            !terminal_tab_order_.empty()
                ? terminal_tab_order_.front()
                : (!trimCopy(first_tree_agent_id(remote_tree_agents)).empty()
                       ? first_tree_agent_id(remote_tree_agents)
                       : (!remote_statuses.empty() && remote_statuses.begin().value().is_string()
                              ? remote_statuses.begin().key()
                              : std::string{}));
        const std::string effective_selected_agent =
            !trimCopy(selected_agent_id_).empty()
                ? selected_agent_id_
                : first_terminal_candidate;
        const std::string effective_selected_terminal =
            !trimCopy(selected_terminal_agent_id_).empty()
                ? selected_terminal_agent_id_
                : (!effective_selected_agent.empty()
                       ? effective_selected_agent
                       : first_terminal_candidate);
        snapshot["selected_agent"] = effective_selected_agent;
        snapshot["selected_terminal_id"] = effective_selected_terminal;
        snapshot["terminal_tab_count"] = number_or(
            "terminal_tab_count",
            terminal_tab_order_.empty() ? remote_statuses.size() : terminal_tab_order_.size());
        snapshot["automation_prefix"] = automation_prefix_;
        snapshot["artifact_dir"] = utf8PathString(artifact_dir_);
        snapshot["cmd_path"] = utf8PathString(automation_cmd_path_);
        snapshot["resp_path"] = utf8PathString(automation_resp_path_);
        const std::string run_artifact_u8 = utf8PathString(run_artifact_dir_);
        snapshot["run_artifact_dir"] = nested_string(
            "restore_refs",
            "run_artifact_dir",
            run_artifact_u8);
        const std::string run_log_u8 = utf8PathString(run_log_path_);
        snapshot["run_log_path"] = nested_string(
            "restore_refs",
            "run_log_path",
            run_log_u8);
        const std::string restore_state_u8 = utf8PathString(restore_state_path_);
        snapshot["restore_state_path"] = nested_string(
            "restore_refs",
            "restore_state_path",
            restore_state_u8);
        snapshot["phase"] = remote_string("phase", currentPhaseLabel());
        snapshot["team_mode"] = remote_string("team_mode", teamRunModeWireValue(wf_->run_mode));
        snapshot["agents"] = number_or(
            "agents",
            countTreeAgents(wf_->tree_agents) == 0
                ? remote_statuses.size()
                : countTreeAgents(wf_->tree_agents));
        snapshot["session_title"] = remote_string("session_title", wf_->session_title);
        snapshot["task"] = remote_string("task", wf_->current_task_utf8);
        snapshot["session_id"] = remote_string("session_id", wf_->session_id);
        snapshot["project_path"] = remote_string("project_path", wf_->target_project_path);
        snapshot["pending_resume_agents"] = nlohmann::json::array();
        for (const auto& [agent_id, _] : wf_->pending_agent_resumes) {
            snapshot["pending_resume_agents"].push_back(agent_id);
        }
        nlohmann::json health = jsonObjectValueOr(snapshot, "health");
        health["pending_resumes"] = wf_->pending_agent_resumes.size();
        health["console_runtime_connected"] = console_runtime_connected_;
        health["console_snapshot_stale"] =
            console_snapshot_stale_ || !console_runtime_connected_;
        health["console_inspect_inflight"] = console_inspect_inflight_;
        health["console_last_inspect_status"] = console_last_inspect_status_;
        health["console_last_inspect_error"] = console_last_inspect_error_;
        health["console_last_inspect_result_tick"] = console_last_inspect_result_tick_;
        snapshot["health"] = std::move(health);
        nlohmann::json task_state = jsonObjectValueOr(snapshot, "task_state");
        task_state["phase"] = remote_string("phase", currentPhaseLabel());
        task_state["run_mode"] = remote_string("team_mode", teamRunModeWireValue(wf_->run_mode));
        task_state["task"] = remote_string("task", wf_->current_task_utf8);
        const std::size_t visible_worker_count =
            visible_primary_worker_count(remote_statuses, remote_tree_agents);
        const std::size_t visible_done_count = visible_workers_done(remote_statuses);
        if (!task_state.contains("active_worker_count") || !task_state["active_worker_count"].is_number_integer() ||
            (visible_worker_count > 0 && static_cast<std::size_t>(task_state.value("active_worker_count", 0)) != visible_worker_count)) {
            task_state["active_worker_count"] = visible_worker_count > 0 ? visible_worker_count : wf_->active_worker_count;
        }
        if (!task_state.contains("workers_done") || !task_state["workers_done"].is_number_integer() ||
            (visible_done_count > 0 && static_cast<std::size_t>(task_state.value("workers_done", 0)) < visible_done_count)) {
            task_state["workers_done"] = visible_done_count > 0 ? visible_done_count : wf_->workers_done;
        }
        if (!task_state.contains("workers_errored") || !task_state["workers_errored"].is_number_integer()) {
            task_state["workers_errored"] = wf_->workers_errored;
        }
        task_state["pending_resumes"] = wf_->pending_agent_resumes.size();
        snapshot["task_state"] = std::move(task_state);
        snapshot["pending_resumes"] = wf_->pending_agent_resumes.size();
        snapshot["background_launch_mode"] = background_launch_mode_;
        snapshot["default_profile"] = launchProfileToJson(default_profile_);
        snapshot["default_provider"] = providerNameForAgent("erasmus", default_profile_);
        snapshot["fenrus_launcher_selection"] =
            fenrus_launcher_override_
                ? launchPresetName(*fenrus_launcher_override_)
                : std::string("default");
        snapshot["fenrus_launcher_follows_shared_profile"] =
            fenrus_launcher_sync_with_shared_profile_;
        const nlohmann::json managed_terminals = buildManagedTerminalSnapshot();
        nlohmann::json managed_terminal_by_agent = buildManagedTerminalByAgentPayload(
            agent_ids,
            managed_terminals,
            [&](const std::string& agent_id) {
                return terminalControlSnapshotForAgent(agent_id, managed_terminals);
            },
            last_terminal_control_action_by_agent_);
        snapshot["managed_terminal_by_agent"] = std::move(managed_terminal_by_agent);
        return snapshot.dump();
    }

    nlohmann::json statuses = nlohmann::json::object();
    nlohmann::json reasons = nlohmann::json::object();
    nlohmann::json pending_resume_agents = nlohmann::json::array();
    nlohmann::json recent_restore_sessions = nlohmann::json::array();
    nlohmann::json tree_agents = nlohmann::json::array();
    nlohmann::json tree_children_by_agent = nlohmann::json::object();
    std::vector<const TreeAgent*> flat_agents;
    flattenTreeAgents(wf_->tree_agents, flat_agents);
    for (const TreeAgent* agent : flat_agents) {
        if (!agent) {
            continue;
        }
        agent_ids.push_back(agent->id);
        statuses[agent->id] = derivedVisibleStatus(agent->id);
        reasons[agent->id] = buildAgentStatusReason(agent->id);
    }
        std::function<json(const TreeAgent&)> snapshot_tree_json =
            [&](const TreeAgent& agent) -> json {
        json payload = {
            {"id", agent.id},
            {"label", wideToUtf8Local(agent.label)},
            {"role", agent.role},
            {"status", derivedVisibleStatus(agent.id)},
            {"children", json::array()},
        };
        for (const auto& child : agent.children) {
            payload["children"].push_back(snapshot_tree_json(child));
        }
        return payload;
    };
        for (const auto& root : wf_->tree_agents) {
            tree_agents.push_back(snapshot_tree_json(root));
            appendTreeChildrenByAgent(root, tree_children_by_agent);
        }
    for (const auto& [agent_id, _] : wf_->pending_agent_resumes) {
        pending_resume_agents.push_back(agent_id);
    }
    for (const auto& entry : wf_->recent_restore_entries) {
        recent_restore_sessions.push_back({
            {"session_title", entry.session_title},
            {"path", utf8PathString(entry.state_path)},
            {"saved_at", entry.saved_at},
        });
    }

    snapshot["status"] = "ok";
    snapshot["tab"] = current_tab_;
    snapshot["selected_agent"] = selected_agent_id_;
    snapshot["selected_terminal_id"] = selected_terminal_agent_id_;
    snapshot["terminal_tab_count"] = terminal_tab_order_.size();
    snapshot["automation_prefix"] = automation_prefix_;
    snapshot["artifact_dir"] = utf8PathString(artifact_dir_);
    snapshot["cmd_path"] = utf8PathString(automation_cmd_path_);
    snapshot["resp_path"] = utf8PathString(automation_resp_path_);
    snapshot["run_artifact_dir"] = utf8PathString(run_artifact_dir_);
    snapshot["run_log_path"] = utf8PathString(run_log_path_);
    snapshot["restore_state_path"] = utf8PathString(restore_state_path_);
    snapshot["phase"] = currentPhaseLabel();
    snapshot["team_mode"] = teamRunModeWireValue(wf_->run_mode);
    snapshot["agents"] = countTreeAgents(wf_->tree_agents);
    snapshot["background_launch_mode"] = background_launch_mode_;
    snapshot["session_title"] = wf_->session_title;
    snapshot["task"] = wf_->current_task_utf8;
    snapshot["session_id"] = wf_->session_id;
    snapshot["project_path"] = wf_->target_project_path;
    snapshot["default_profile"] = launchProfileToJson(default_profile_);
    snapshot["default_provider"] = providerNameForAgent("erasmus", default_profile_);
    snapshot["fenrus_launcher_selection"] =
        fenrus_launcher_override_
            ? launchPresetName(*fenrus_launcher_override_)
            : std::string("default");
    snapshot["fenrus_launcher_follows_shared_profile"] =
        fenrus_launcher_sync_with_shared_profile_;
    snapshot["recent_restore_sessions"] = std::move(recent_restore_sessions);
    snapshot["pending_resume_agents"] = std::move(pending_resume_agents);
    snapshot["agent_status_by_agent"] = std::move(statuses);
    snapshot["agent_status_reason_by_agent"] = std::move(reasons);
    const nlohmann::json managed_terminals = buildManagedTerminalSnapshot();
    nlohmann::json managed_terminal_by_agent = buildManagedTerminalByAgentPayload(
        agent_ids,
        managed_terminals,
        [&](const std::string& agent_id) {
            return terminalControlSnapshotForAgent(agent_id, managed_terminals);
        },
        last_terminal_control_action_by_agent_);
    snapshot["managed_terminal_by_agent"] = std::move(managed_terminal_by_agent);
    snapshot["tree_agents"] = std::move(tree_agents);
    snapshot["tree_children_by_agent"] = std::move(tree_children_by_agent);
    snapshot["pending_resumes"] = wf_->pending_agent_resumes.size();
    snapshot["task_state"] = {
        {"phase", currentPhaseLabel()},
        {"run_mode", teamRunModeWireValue(wf_->run_mode)},
        {"task", wf_->current_task_utf8},
        {"active_worker_count", wf_->active_worker_count},
        {"workers_done", wf_->workers_done},
        {"workers_errored", wf_->workers_errored},
        {"pending_resumes", wf_->pending_agent_resumes.size()},
    };
    snapshot["health"] = {
        {"network_available", wf_->network_available},
        {"network_probe_failures", wf_->network_probe_failures},
        {"had_agent_errors", wf_->had_agent_errors},
        {"pending_resumes", wf_->pending_agent_resumes.size()},
        {"control_plane_heartbeat_ts", wf_->inspection_state.last_control_plane_heartbeat_tick},
        {"control_plane_wait_reason", wf_->inspection_state.last_wait_reason},
    };
    return snapshot.dump();
}

nlohmann::json AppWindow::buildChatSnapshot() const {
    nlohmann::json chat = nlohmann::json::array();
    std::unique_lock lock(chat_mutex_, std::try_to_lock);
    if (!lock.owns_lock()) {
        return chat_snapshot_cache_.is_array() ? chat_snapshot_cache_ : chat;
    }
    if (chat_snapshot_generation_seen_ == chat_generation_ &&
        chat_snapshot_cache_.is_array()) {
        return chat_snapshot_cache_;
    }
    for (const auto& line : wf_->chat_lines) {
        chat.push_back({
            {"sender", toUtf8(line.sender)},
            {"text", toUtf8(line.text)},
            {"plan_related", line.plan_related},
        });
    }
    chat_snapshot_cache_ = chat;
    chat_snapshot_generation_seen_ = chat_generation_;
    return chat;
}

SessionPreview AppWindow::buildSharedSessionPreview() const {
    if (console_wrapper_mode_) {
        const std::string cache_key = nlohmann::json{
            {"snapshot", console_last_snapshot_payload_},
            {"chat", console_last_chat_payload_},
            {"terminals", console_last_terminals_payload_},
            {"summary", console_summary_text_},
            {"selected_agent_id", selected_agent_id_},
            {"selected_terminal_agent_id", selected_terminal_agent_id_},
            {"terminal_show_low_signal", terminal_show_low_signal_},
        }.dump();
        if (cache_key == shared_session_preview_cache_key_) {
            return shared_session_preview_cache_;
        }
        shared_session_preview_cache_key_ = cache_key;
        shared_session_preview_cache_ = buildSessionPreview({
            .wf = *wf_,
            .prompt_text = wf_->current_task_utf8,
            .backend_label = std::string("gui-wrapper"),
            .summary_text = console_summary_text_,
            .selected_agent_id = selected_agent_id_,
            .selected_terminal_agent_id = selected_terminal_agent_id_,
            .terminal_show_low_signal = terminal_show_low_signal_,
            .transcript_for_agent = [this](const std::string& agent_id) -> std::string {
                if (const auto it = remote_terminal_snapshots_.find(agent_id);
                    it != remote_terminal_snapshots_.end()) {
                    return it->second;
                }
                return {};
            },
            .provider_label_for_agent = [this](const std::string& agent_id) -> std::string {
                return providerNameForAgent(agent_id, profileForAgent(agent_id));
            },
        });
        shared_session_preview_json_cache_ = sessionPreviewToJson(shared_session_preview_cache_);
        return shared_session_preview_cache_;
    }
    const std::string summary_text =
        trimCopy(wf_->recent_result_summary).empty() ? std::string{} : wf_->recent_result_summary;
    return buildSessionPreview({
        .wf = *wf_,
        .prompt_text = wf_->current_task_utf8,
        .backend_label = std::string("gui"),
        .summary_text = summary_text,
        .selected_agent_id = selected_agent_id_,
        .selected_terminal_agent_id = selected_terminal_agent_id_,
        .terminal_show_low_signal = terminal_show_low_signal_,
        .transcript_for_agent = [this](const std::string& agent_id) -> std::string {
            return buildAgentTranscript(agent_id);
        },
        .provider_label_for_agent = [this](const std::string& agent_id) -> std::string {
            return providerNameForAgent(agent_id, profileForAgent(agent_id));
        },
    });
}

std::string AppWindow::summaryTextUtf8() const {
    return buildSharedSessionPreview().summary;
}

nlohmann::json AppWindow::buildSessionPreviewSnapshot() const {
    if (console_wrapper_mode_) {
        (void)buildSharedSessionPreview();
        return shared_session_preview_json_cache_;
    }
    return sessionPreviewToJson(buildSharedSessionPreview());
}

nlohmann::json AppWindow::buildTerminalSnapshots() const {
    if (console_wrapper_mode_) {
        nlohmann::json terminals = nlohmann::json::object();
        std::function<void(const std::vector<TreeAgent>&)> append =
            [&](const std::vector<TreeAgent>& agents) {
                for (const auto& agent : agents) {
                    terminals[agent.id] = buildAgentTranscript(agent.id);
                    append(agent.children);
                }
            };
        append(wf_->tree_agents);
        for (const auto& [agent_id, transcript] : remote_terminal_snapshots_) {
            if (!terminals.contains(agent_id)) {
                terminals[agent_id] = transcript;
            }
        }
        return terminals;
    }
    nlohmann::json terminals = nlohmann::json::object();
    std::function<void(const std::vector<TreeAgent>&)> append =
        [&](const std::vector<TreeAgent>& agents) {
            for (const auto& agent : agents) {
                terminals[agent.id] = buildAgentTranscript(agent.id);
                append(agent.children);
            }
        };
    append(wf_->tree_agents);
    return terminals;
}

nlohmann::json AppWindow::buildManagedTerminalSnapshot() const {
    if (console_wrapper_mode_) {
        return console_pending_managed_terminals_dirty_ || console_last_managed_terminals_payload_.empty()
            ? console_pending_managed_terminals_
            : nlohmann::json::parse(console_last_managed_terminals_payload_, nullptr, false);
    }
    if (!runtime_host_) {
        return nlohmann::json::array();
    }
    std::vector<team_app::runtime::SessionSnapshot> sessions;
    for (auto* session : runtime_host_->allSessions()) {
        if (!session) {
            continue;
        }
        sessions.push_back(session->snapshot());
    }
    return team_app::buildManagedTerminalSnapshot(
        sessions,
        [this](std::string_view session_id) {
            return resolveAgentIdForProcess(std::string(session_id));
        });
}

void AppWindow::queueTeamCreation(const std::string& task) {
    const std::string trimmed_task = trimCopy(task);
    if (trimmed_task.empty()) {
        return;
    }

    if (console_wrapper_mode_) {
        auto bufferForConsoleConnect = [&](const std::string& reason) {
            pending_console_runtime_task_ = trimmed_task;
            startup_requests_completed_ = false;
            setStatusText(0, L"Waiting for console runtime...");
            appendRunLogEvent("console_task_buffered",
                              reason + " | prompt=" + tailExcerpt(trimmed_task, 220));
        };

        if (!console_runtime_connected_) {
            bufferForConsoleConnect("console runtime not connected");
            reconnectConsoleRuntime("queue_team_creation_disconnected");
            return;
        }

        nlohmann::json response;
        std::string error;
        if (!sendCommandToConsoleRuntime(
                nlohmann::json{{"cmd", "create_team"},
                               {"task", trimmed_task}},
                10000,
                response,
                error)) {
            if (error == "console runtime is not connected") {
                bufferForConsoleConnect(error);
                reconnectConsoleRuntime("queue_team_creation_send_failed");
                return;
            }
            if (console_runtime_pid_ != 0 && !isProcessRunningPortable(console_runtime_pid_)) {
                bufferForConsoleConnect("console runtime process exited");
                reconnectConsoleRuntime("queue_team_creation_process_exited");
                return;
            }
            addChatLine(L"System",
                        L"Failed to queue a task in the console runtime.\n" +
                            toWide(error),
                        kErrorColor);
        } else {
            console_force_ui_apply_ = true;
        }
        return;
    }
    onGoClicked(toWide(trimmed_task));
}

void AppWindow::selectAgentForAutomation(const std::string& agent_id,
                                         bool switch_to_terminal) {
    if (agent_id.empty()) {
        return;
    }
    // Keep the automation command handler cheap. When the terminal tab is busy,
    // a full synchronous selection refresh can stall automation polling long
    // enough for subsequent commands to time out.
    markTerminalSelectionManual();
    selected_agent_id_ = agent_id;
    selected_terminal_agent_id_ = agent_id;
    deferred_automation_select_agent_id_ = agent_id;
    deferred_automation_select_switch_to_terminal_ = switch_to_terminal;
    if (!deferred_automation_select_posted_) {
        deferred_automation_select_posted_ = true;
        PostMessageW(hwnd_, kDeferredAutomationSelectMessage, 0, 0);
    }
}

void AppWindow::sendTerminalForAutomation(const std::string& agent_id,
                                          const std::string& text) {
    if (agent_id.empty() || text.empty()) {
        return;
    }
    if (console_wrapper_mode_) {
        nlohmann::json response;
        std::string error;
        const bool ok = sendCommandToConsoleRuntime(
            nlohmann::json{{"cmd", "send_terminal"},
                           {"agent_id", agent_id},
                           {"text", text}},
            10000,
            response,
            error);
        console_force_ui_apply_ = true;
        recordTerminalControlAction(agent_id,
                                    "automation",
                                    text,
                                    ok ? (trimCopy(response.value("terminal_control_mode", std::string{})) ==
                                                  "queued_turn"
                                              ? "queued"
                                              : "sent")
                                       : "console_dispatch_failed");
        return;
    }
    markTerminalSelectionManual();
    selected_terminal_agent_id_ = agent_id;
    selected_agent_id_ = agent_id;
    pending_terminal_action_actor_ = "automation";
    SetWindowTextW(terminal_input_, toWide(text).c_str());
    PostMessageW(terminal_send_, BM_CLICK, 0, 0);
}

bool AppWindow::setAgentModelOverrideForAutomation(const std::string& agent_id,
                                                   const std::string& model,
                                                   std::string& error) {
    const std::string resolved_agent = trimCopy(agent_id).empty()
        ? trimCopy(selected_agent_id_)
        : trimCopy(agent_id);
    const std::string resolved_model = trimCopy(model);
    if (resolved_agent.empty()) {
        error = "no selected agent";
        return false;
    }
    if (resolved_model.empty()) {
        error = "missing model";
        return false;
    }
    setAgentModelOverride(resolved_agent, resolved_model);
    return true;
}

bool AppWindow::setControlTextForAutomation(const std::string& control,
                                            const std::wstring& text,
                                            std::string& error) {
    return automationSetText(control, text, error);
}

bool AppWindow::clickControlForAutomation(const std::string& control,
                                          std::string& error) {
    return automationClick(control, error);
}

bool AppWindow::sendKeyForAutomation(const std::string& control,
                                     const std::string& key,
                                     bool shift,
                                     bool ctrl,
                                     bool alt,
                                     std::string& error) {
    return automationSendKey(control, key, shift, ctrl, alt, error);
}

bool AppWindow::selectComboForAutomation(const std::string& control,
                                         int index,
                                         std::string& error) {
    return automationSelectCombo(control, index, error);
}

bool AppWindow::setCheckForAutomation(const std::string& control,
                                      bool checked,
                                      std::string& error) {
    return automationSetCheck(control, checked, error);
}

bool AppWindow::selectTabForAutomation(const std::string& control,
                                       int index,
                                       std::string& error) {
    return automationSelectTab(control, index, error);
}

bool AppWindow::invokeAutomationAction(const std::string& action,
                                       std::string& error) {
    return automationInvoke(action, error);
}

std::string AppWindow::controlTextForAutomation(const std::string& control,
                                                std::string& error) {
    return automationControlText(control, error);
}

nlohmann::json AppWindow::viewMetricsForAutomation(const std::string& control,
                                                   std::string& error) {
    return automationViewMetrics(control, error);
}

std::string AppWindow::selectedAgentId() const {
    return selected_agent_id_;
}

std::string AppWindow::selectedTerminalAgentId() const {
    return selected_terminal_agent_id_;
}

bool AppWindow::launchInstanceForAutomation(const nlohmann::json& request,
                                            nlohmann::json& response_payload,
                                            std::string& error_code,
                                            std::string& error_message) {
    response_payload = nlohmann::json::object();
    error_code.clear();
    error_message.clear();

    std::string restore_utf8 =
        jsonStringField(request, {"restore_path", "path", "restore"});
    std::string startup_task =
        jsonStringField(request, {"startup_task", "initial_prompt", "task"});
    std::string startup_follow_up =
        jsonStringField(request, {"startup_follow_up", "follow_up"});
    std::string startup_follow_up_agent = jsonStringField(
        request,
        {"startup_follow_up_agent", "follow_up_agent", "target_agent_id", "agent_id"});

    if (request.contains("args")) {
        const auto& args = request["args"];
        if (args.is_object()) {
            if (restore_utf8.empty()) {
                restore_utf8 =
                    jsonStringField(args, {"restore_path", "path", "restore"});
            }
            if (startup_task.empty()) {
                startup_task =
                    jsonStringField(args, {"startup_task", "initial_prompt", "task"});
            }
            if (startup_follow_up.empty()) {
                startup_follow_up =
                    jsonStringField(args, {"startup_follow_up", "follow_up"});
            }
            if (startup_follow_up_agent.empty()) {
                startup_follow_up_agent =
                    jsonStringField(args,
                                    {"startup_follow_up_agent",
                                     "follow_up_agent",
                                     "target_agent_id",
                                     "agent_id"});
            }
        } else if (args.is_array()) {
            const auto consume_arg_value = [&](std::size_t& index) -> std::string {
                if (index + 1 >= args.size() || !args[index + 1].is_string()) {
                    return {};
                }
                ++index;
                return trimCopy(args[index].get<std::string>());
            };
            for (std::size_t i = 0; i < args.size(); ++i) {
                if (!args[i].is_string()) {
                    continue;
                }
                const std::string token = trimCopy(args[i].get<std::string>());
                if (token == "--restore-run" && restore_utf8.empty()) {
                    restore_utf8 = consume_arg_value(i);
                } else if (token == "--startup-task" && startup_task.empty()) {
                    startup_task = consume_arg_value(i);
                } else if (token == "--startup-follow-up" &&
                           startup_follow_up.empty()) {
                    startup_follow_up = consume_arg_value(i);
                } else if (token == "--startup-follow-up-agent" &&
                           startup_follow_up_agent.empty()) {
                    startup_follow_up_agent = consume_arg_value(i);
                }
            }
        } else {
            error_code = "invalid_request";
            error_message = "args must be an object or array";
            return false;
        }
    }

    const std::filesystem::path restore_path =
        trimCopy(restore_utf8).empty()
            ? std::filesystem::path{}
            : std::filesystem::u8path(trimCopy(restore_utf8));

    unsigned int launched_pid = 0;
    std::string launch_error;
    if (!launchTeamAppInstanceProcess(teamAppConsoleBinaryPathPortable(),
                                      restore_path,
                                      startup_task,
                                      startup_follow_up,
                                      startup_follow_up_agent,
                                      &launched_pid,
                                      launch_error)) {
        error_code = "launch_failed";
        error_message =
            launch_error.empty() ? "failed to launch Team App instance" : launch_error;
        return false;
    }

    appendRunLogEvent(
        "instance_launch_requested",
        "pid=" + std::to_string(launched_pid) +
            (restore_path.empty() ? std::string{}
                                  : " | restore=" + wideToUtf8Local(restore_path.wstring())));

    response_payload["pid"] = launched_pid;
    response_payload["launched"] = true;
    if (!restore_path.empty()) {
        response_payload["restore_path"] = wideToUtf8Local(restore_path.wstring());
    }
    if (!trimCopy(startup_task).empty()) {
        response_payload["startup_task_chars"] = startup_task.size();
    }
    if (!trimCopy(startup_follow_up).empty()) {
        response_payload["startup_follow_up_chars"] = startup_follow_up.size();
    }
    if (!trimCopy(startup_follow_up_agent).empty()) {
        response_payload["startup_follow_up_agent"] = startup_follow_up_agent;
    }
    const std::string requested_prefix =
        jsonStringField(request, {"automation_prefix"});
    if (!requested_prefix.empty()) {
        response_payload["automation_prefix_applied"] = false;
        response_payload["automation_prefix_note"] =
            "runtime launch path does not override automation prefix via request";
    }
    return true;
}

bool AppWindow::closeInstanceForAutomation(const nlohmann::json& request,
                                           nlohmann::json& response_payload,
                                           std::string& error_code,
                                           std::string& error_message) {
    response_payload = nlohmann::json::object();
    error_code.clear();
    error_message.clear();

    std::vector<ActiveTeamAppInstance> instances = readActiveTeamAppInstances();
    const unsigned int self_pid = currentProcessIdPortable();
    ensureSelfInstanceInList(
        instances, self_pid, {}, wf_->session_id, automation_cmd_path_, automation_resp_path_);
    const std::string self_instance_id =
        resolveSelfInstanceIdForResponse(instances, self_pid, wf_->session_id);

    std::string resolve_error;
    auto target = resolveTargetInstance(instances, self_pid, request, resolve_error);
    if (!target) {
        error_code = "invalid_request";
        error_message = resolve_error.empty() ? "target instance not found" : resolve_error;
        return false;
    }

    const bool force = request.value("force", false);
    if (target->pid == self_pid) {
        PostMessageW(hwnd_, WM_CLOSE, 0, 0);
        appendRunLogEvent("instance_close_requested", "pid=self");
        response_payload = nlohmann::json{
            {"pid", self_pid},
            {"instance_id", self_instance_id},
            {"session_id", wf_->session_id},
            {"requested_force", force},
            {"queued_close", true},
        };
        return true;
    }

    nlohmann::json response;
    std::string command_error;
    if (!sendAutomationCommandToInstance(*target,
                                         nlohmann::json{{"cmd", "ui_invoke"},
                                                        {"action", "close_app"}},
                                         8000,
                                         response,
                                         command_error)) {
        error_code = "command_failed";
        error_message =
            command_error.empty() ? "close command failed" : command_error;
        return false;
    }
    if (response.value("status", std::string{}) != "ok") {
        error_code =
            response.value("error", nlohmann::json::object()).value("code", "close_failed");
        error_message = response.value(
            "msg",
            response.value("error", nlohmann::json::object())
                .value("message", std::string("close command failed")));
        return false;
    }

    appendRunLogEvent("instance_close_requested",
                      "pid=" + std::to_string(target->pid));
    response_payload = nlohmann::json{
        {"pid", target->pid},
        {"instance_id", effectiveInstanceId(*target)},
        {"session_id", target->session_id},
        {"requested_force", force},
        {"queued_close", true},
    };
    return true;
}

bool AppWindow::submitInitialPromptForAutomation(const nlohmann::json& request,
                                                 nlohmann::json& response_payload,
                                                 std::string& error_code,
                                                 std::string& error_message) {
    response_payload = nlohmann::json::object();
    error_code.clear();
    error_message.clear();

    const std::string prompt =
        jsonStringField(request, {"prompt", "task", "text", "value"});
    if (trimCopy(prompt).empty()) {
        error_code = "invalid_request";
        error_message = "missing prompt";
        return false;
    }

    const bool has_target_selector =
        request.contains("instance_id") || request.contains("target_instance_id") ||
        request.contains("session_id") || request.contains("target_session_id") ||
        request.contains("pid") || request.contains("target_pid") ||
        request.contains("target") || request.contains("index");
    if (!has_target_selector) {
        error_code = "invalid_request";
        error_message = "missing target instance selector";
        return false;
    }

    std::vector<ActiveTeamAppInstance> instances = readActiveTeamAppInstances();
    const unsigned int self_pid = currentProcessIdPortable();
    ensureSelfInstanceInList(
        instances, self_pid, {}, wf_->session_id, automation_cmd_path_, automation_resp_path_);

    std::string resolve_error;
    auto target = resolveTargetInstance(instances, self_pid, request, resolve_error);
    if (!target) {
        error_code = "invalid_request";
        error_message = resolve_error.empty() ? "target instance not found" : resolve_error;
        return false;
    }

    if (target->pid == self_pid) {
        queueTeamCreation(prompt);
    } else {
        nlohmann::json response;
        std::string command_error;
        if (!sendAutomationCommandToInstance(*target,
                                             nlohmann::json{{"cmd", "create_team"},
                                                            {"task", prompt}},
                                             10000,
                                             response,
                                             command_error)) {
            error_code = "command_failed";
            error_message =
                command_error.empty() ? "create_team command failed" : command_error;
            return false;
        }
        if (response.value("status", std::string{}) != "ok") {
            error_code =
                response.value("error", nlohmann::json::object())
                    .value("code", "dispatch_failed");
            error_message = response.value(
                "msg",
                response.value("error", nlohmann::json::object())
                    .value("message", std::string("create_team failed")));
            return false;
        }
    }

    appendRunLogEvent(
        "initial_prompt_dispatched",
        "target_pid=" + std::to_string(target->pid) +
            " | chars=" + std::to_string(prompt.size()));

    response_payload = nlohmann::json{
        {"instance_id", effectiveInstanceId(*target)},
        {"session_id", target->session_id},
        {"pid", target->pid},
        {"prompt_chars", prompt.size()},
        {"queued", true},
    };
    return true;
}

bool AppWindow::submitFollowUpForAutomation(const nlohmann::json& request,
                                            nlohmann::json& response_payload,
                                            std::string& error_code,
                                            std::string& error_message) {
    response_payload = nlohmann::json::object();
    error_code.clear();
    error_message.clear();

    const std::string prompt = jsonStringField(request, {"prompt", "text", "value"});
    if (trimCopy(prompt).empty()) {
        error_code = "invalid_request";
        error_message = "missing prompt";
        return false;
    }

    const bool has_target_selector =
        request.contains("instance_id") || request.contains("target_instance_id") ||
        request.contains("session_id") || request.contains("target_session_id") ||
        request.contains("pid") || request.contains("target_pid") ||
        request.contains("target") || request.contains("index");
    if (!has_target_selector) {
        error_code = "invalid_request";
        error_message = "missing target instance selector";
        return false;
    }

    std::string agent_id = jsonStringField(
        request, {"target_agent_id", "agent_id", "target_agent", "agent"});

    std::vector<ActiveTeamAppInstance> instances = readActiveTeamAppInstances();
    const unsigned int self_pid = currentProcessIdPortable();
    ensureSelfInstanceInList(
        instances, self_pid, {}, wf_->session_id, automation_cmd_path_, automation_resp_path_);

    std::string resolve_error;
    auto target = resolveTargetInstance(instances, self_pid, request, resolve_error);
    if (!target) {
        error_code = "invalid_request";
        error_message = resolve_error.empty() ? "target instance not found" : resolve_error;
        return false;
    }

    if (target->pid == self_pid) {
        std::string resolved_agent = trimCopy(agent_id);
        if (resolved_agent.empty()) {
            resolved_agent = selectedTerminalAgentId();
        }
        if (resolved_agent.empty()) {
            resolved_agent = selectedAgentId();
        }
        if (resolved_agent.empty()) {
            error_code = "invalid_request";
            error_message = "no target agent selected for follow-up";
            return false;
        }
        sendTerminalForAutomation(resolved_agent, prompt);
        agent_id = resolved_agent;
    } else {
        nlohmann::json command{{"cmd", "submit_follow_up"},
                               {"prompt", prompt},
                               {"target", "self"}};
        if (!trimCopy(agent_id).empty()) {
            command["target_agent_id"] = agent_id;
        }
        nlohmann::json response;
        std::string command_error;
        if (!sendAutomationCommandToInstance(
                *target, command, 10000, response, command_error)) {
            error_code = "command_failed";
            error_message =
                command_error.empty() ? "submit_follow_up command failed" : command_error;
            return false;
        }
        if (response.value("status", std::string{}) != "ok") {
            error_code =
                response.value("error", nlohmann::json::object())
                    .value("code", "dispatch_failed");
            error_message = response.value(
                "msg",
                response.value("error", nlohmann::json::object())
                    .value("message", std::string("submit_follow_up failed")));
            return false;
        }
    }

    appendRunLogEvent(
        "follow_up_dispatched",
        "target_pid=" + std::to_string(target->pid) +
            " | chars=" + std::to_string(prompt.size()));

    response_payload = nlohmann::json{
        {"instance_id", effectiveInstanceId(*target)},
        {"session_id", target->session_id},
        {"pid", target->pid},
        {"prompt_chars", prompt.size()},
        {"queued", true},
    };
    if (!trimCopy(agent_id).empty()) {
        response_payload["target_agent_id"] = agent_id;
    }
    return true;
}

bool AppWindow::applyStartupProfileForAutomation(const nlohmann::json& request,
                                                 std::string& error_code,
                                                 std::string& error_message) {
    error_code.clear();
    error_message.clear();

    const LaunchProfile previous_default = default_profile_;
    bool changed_default_profile = false;
    bool changed_team_mode = false;
    bool changed_fenrus_launcher = false;

    TeamRunMode parsed_mode = wf_->run_mode;
    std::string mode_error;
    if (parseTeamRunModeField(request, parsed_mode, mode_error)) {
        changed_team_mode = wf_->run_mode != parsed_mode;
        wf_->run_mode = parsed_mode;
    } else if (!mode_error.empty()) {
        error_code = "invalid_request";
        error_message = mode_error;
        return false;
    }

    if (const std::optional<std::string> launcher =
            optionalJsonStringField(request, {"launcher_preset", "launcher", "preset"})) {
        LaunchPreset preset = LaunchPreset::Gemini;
        std::string preset_error;
        if (!parseLaunchPresetField(*launcher, preset, preset_error)) {
            error_code = "invalid_request";
            error_message = preset_error;
            return false;
        }
        default_profile_.preset = preset;
        default_profile_.interactive_backend =
            defaultSessionBackendForPresetPortable(default_profile_.preset);
        changed_default_profile = true;
    }

    if (request.contains("dangerous_mode")) {
        if (!request["dangerous_mode"].is_boolean()) {
            error_code = "invalid_request";
            error_message = "dangerous_mode must be a boolean";
            return false;
        }
        default_profile_.dangerous_mode = request["dangerous_mode"].get<bool>();
        changed_default_profile = true;
    }

    if (const std::optional<std::string> command =
            optionalJsonStringField(request, {"command"})) {
        default_profile_.command = *command;
        default_profile_.args.clear();
        changed_default_profile = true;
    }

    if (const std::optional<std::string> model =
            optionalJsonStringField(request, {"model"})) {
        default_profile_.model = *model;
        changed_default_profile = true;
    }

    if (const std::optional<std::string> effort =
            optionalJsonStringField(request, {"reasoning_effort"})) {
        default_profile_.reasoning_effort = *effort;
        changed_default_profile = true;
    }

    if (const std::optional<std::string> fenrus =
            optionalJsonStringField(request, {"fenrus_launcher", "fenrus",
                                              "fenrus_launcher_selection"})) {
        const std::string lower = toLowerCopy(*fenrus);
        if (lower.empty() || lower == "default" || lower == "shared" || lower == "inherit") {
            changed_fenrus_launcher = fenrus_launcher_override_.has_value() ||
                                      !fenrus_launcher_sync_with_shared_profile_;
            setFenrusLauncherSelection(std::nullopt, false, false);
        } else {
            LaunchPreset preset = LaunchPreset::Gemini;
            std::string preset_error;
            if (!parseLaunchPresetField(lower, preset, preset_error)) {
                error_code = "invalid_request";
                error_message = "fenrus_launcher " + preset_error;
                return false;
            }
            changed_fenrus_launcher = !fenrus_launcher_override_.has_value() ||
                                      fenrus_launcher_override_.value() != preset ||
                                      !fenrus_launcher_sync_with_shared_profile_;
            setFenrusLauncherSelection(preset, true, false);
        }
    }

    if (!changed_team_mode && !changed_default_profile && !changed_fenrus_launcher) {
        error_code = "invalid_request";
        error_message = "set_startup_profile requires at least one supported field";
        return false;
    }

    if (changed_default_profile) {
        default_profile_ = normalizeLaunchProfileForTeamApp(default_profile_);
        syncManagedFenrusLauncherOverride();
        const bool preset_changed = default_profile_.preset != previous_default.preset;
        const bool model_changed = default_profile_.model != previous_default.model;
        const bool effort_changed =
            default_profile_.reasoning_effort != previous_default.reasoning_effort;
        const bool command_or_risk_changed =
            default_profile_.command != previous_default.command ||
            default_profile_.args != previous_default.args ||
            default_profile_.dangerous_mode != previous_default.dangerous_mode;
        if (preset_changed || model_changed || effort_changed ||
            (command_or_risk_changed && default_profile_.preset == LaunchPreset::Codex &&
             previous_default.preset == LaunchPreset::Codex)) {
            handleSharedLauncherChange(previous_default);
        } else {
            syncOverridesWithDefaultLauncher(previous_default);
        }
    }

    refreshDefaultLauncherUi();
    refreshSessionTitleUi();
    return true;
}

bool AppWindow::setStartupProfileForAutomation(const nlohmann::json& request,
                                               nlohmann::json& response_payload,
                                               std::string& error_code,
                                               std::string& error_message) {
    response_payload = nlohmann::json::object();
    if (console_wrapper_mode_) {
        nlohmann::json command = request;
        command["cmd"] = "set_startup_profile";
        nlohmann::json response;
        if (!sendCommandToConsoleRuntime(command, 5000, response, error_message)) {
            error_code = "command_failed";
            if (error_message.empty()) {
                error_message = "set_startup_profile failed";
            }
            return false;
        }
        if (response.value("status", std::string{}) != "ok") {
            error_code =
                response.value("error", nlohmann::json::object()).value("code", "command_failed");
            error_message = response.value(
                "msg",
                response.value("error", nlohmann::json::object())
                    .value("message", std::string("set_startup_profile failed")));
            return false;
        }
        response_payload = response;
        console_force_ui_apply_ = true;
        return true;
    }
    if (!applyStartupProfileForAutomation(request, error_code, error_message)) {
        return false;
    }

    const unsigned int self_pid = currentProcessIdPortable();
    std::vector<ActiveTeamAppInstance> instances = readActiveTeamAppInstances();
    ensureSelfInstanceInList(
        instances, self_pid, {}, wf_->session_id, automation_cmd_path_, automation_resp_path_);
    response_payload = nlohmann::json{
        {"instance_id", resolveSelfInstanceIdForResponse(instances, self_pid, wf_->session_id)},
        {"session_id", wf_->session_id},
        {"pid", self_pid},
        {"team_mode", team_app::teamRunModeWireValue(wf_->run_mode)},
        {"default_profile", launchProfileToJson(default_profile_)},
        {"fenrus_launcher_selection",
         fenrus_launcher_override_ ? launchPresetName(*fenrus_launcher_override_) : std::string("default")},
        {"fenrus_launcher_follows_shared_profile", fenrus_launcher_sync_with_shared_profile_},
    };
    return true;
}

json AppWindow::startupProfileSnapshotForAutomation() const {
    return json{
        {"team_mode", team_app::teamRunModeWireValue(wf_->run_mode)},
        {"default_profile", launchProfileToJson(default_profile_)},
        {"fenrus_launcher_selection",
         fenrus_launcher_override_ ? launchPresetName(*fenrus_launcher_override_) : std::string("default")},
        {"fenrus_launcher_follows_shared_profile", fenrus_launcher_sync_with_shared_profile_},
    };
}

bool AppWindow::restoreSessionForAutomation(const nlohmann::json& request,
                                            nlohmann::json& response_payload,
                                            std::string& error_code,
                                            std::string& error_message) {
    response_payload = nlohmann::json::object();
    error_code.clear();
    error_message.clear();

    const std::string restore_utf8 =
        jsonStringField(request, {"path", "restore_path", "value", "restore_session_id"});
    if (trimCopy(restore_utf8).empty()) {
        error_code = "invalid_request";
        error_message = "missing path or restore_session_id";
        return false;
    }
    const std::filesystem::path restore_path = std::filesystem::u8path(restore_utf8);
    const bool interactive_request = request.value("interactive_request", false);
    const bool launch_if_missing = request.value("launch_if_missing", false);

    const bool has_target_selector =
        request.contains("instance_id") || request.contains("target_instance_id") ||
        request.contains("session_id") || request.contains("target_session_id") ||
        request.contains("pid") || request.contains("target_pid") ||
        request.contains("target") || request.contains("index");

    const auto launch_new_instance = [&]() -> bool {
        unsigned int launched_pid = 0;
        std::string launch_error;
        if (!launchTeamAppInstanceProcess(teamAppConsoleBinaryPathPortable(),
                                          restore_path,
                                          {},
                                          {},
                                          {},
                                          &launched_pid,
                                          launch_error)) {
            error_code = "launch_failed";
            error_message = launch_error.empty() ? "failed to launch Team App instance"
                                                 : launch_error;
            return false;
        }
        appendRunLogEvent("restore_launch_requested",
                          "pid=" + std::to_string(launched_pid) +
                              " | path=" + restore_utf8);
        response_payload = nlohmann::json{
            {"path", restore_utf8},
            {"interactive_request", interactive_request},
            {"launched", true},
            {"pid", launched_pid},
        };
        return true;
    };

    if (!has_target_selector) {
        if (!restoreSessionFromPath(restore_path, interactive_request)) {
            error_code = "restore_failed";
            error_message = "restore failed";
            return false;
        }
        response_payload = nlohmann::json{
            {"path", restore_utf8},
            {"interactive_request", interactive_request},
            {"instance_id", resolveSelfInstanceIdForResponse(
                                readActiveTeamAppInstances(),
                                currentProcessIdPortable(),
                                wf_->session_id)},
            {"session_id", wf_->session_id},
            {"pid", currentProcessIdPortable()},
        };
        return true;
    }

    std::vector<ActiveTeamAppInstance> instances = readActiveTeamAppInstances();
    const unsigned int self_pid = currentProcessIdPortable();
    ensureSelfInstanceInList(
        instances, self_pid, {}, wf_->session_id, automation_cmd_path_, automation_resp_path_);
    const std::string self_instance_id =
        resolveSelfInstanceIdForResponse(instances, self_pid, wf_->session_id);

    std::string resolve_error;
    auto target = resolveTargetInstance(instances, self_pid, request, resolve_error);
    if (!target) {
        if (launch_if_missing) {
            return launch_new_instance();
        }
        error_code = "invalid_request";
        error_message = resolve_error.empty() ? "target instance not found" : resolve_error;
        return false;
    }

    if (target->pid == self_pid) {
        if (!restoreSessionFromPath(restore_path, interactive_request)) {
            error_code = "restore_failed";
            error_message = "restore failed";
            return false;
        }
        response_payload = nlohmann::json{
            {"path", restore_utf8},
            {"interactive_request", interactive_request},
            {"instance_id", self_instance_id},
            {"session_id", wf_->session_id},
            {"pid", self_pid},
        };
        return true;
    }

    nlohmann::json response;
    std::string command_error;
    if (!sendAutomationCommandToInstance(*target,
                                         nlohmann::json{
                                             {"cmd", "restore_session"},
                                             {"path", restore_utf8},
                                             {"interactive_request", interactive_request},
                                         },
                                         15000,
                                         response,
                                         command_error)) {
        error_code = "command_failed";
        error_message =
            command_error.empty() ? "restore command failed" : command_error;
        return false;
    }
    if (response.value("status", std::string{}) != "ok") {
        error_code =
            response.value("error", nlohmann::json::object()).value("code", "restore_failed");
        error_message = response.value(
            "msg",
            response.value("error", nlohmann::json::object())
                .value("message", std::string("restore command failed")));
        return false;
    }

    appendRunLogEvent("restore_dispatched",
                      "target_pid=" + std::to_string(target->pid) +
                          " | path=" + restore_utf8);
    response_payload = nlohmann::json{
        {"path", restore_utf8},
        {"interactive_request", interactive_request},
        {"instance_id", effectiveInstanceId(*target)},
        {"session_id", target->session_id},
        {"pid", target->pid},
    };
    return true;
}

// в”Ђв”Ђ Delegate bridge methods (Step 5c) в”Ђв”Ђв”Ђв”Ђв”Ђв”Ђв”Ђв”Ђв”Ђв”Ђв”Ђв”Ђв”Ђв”Ђв”Ђв”Ђв”Ђв”Ђв”Ђв”Ђв”Ђв”Ђв”Ђв”Ђв”Ђв”Ђв”Ђв”Ђ

void AppWindow::requestEranaCommentary(const std::string& stage_tag,
                                       const std::string& subject_label,
                                       const std::string& content,
                                       const std::string& extra_context) {
    maybeRequestEranaCommentary(stage_tag, subject_label, content, extra_context);
}

int AppWindow::applySupervisorDirectivesFromResponse(
    const std::string& supervisor_id,
    const std::string& response,
    std::vector<std::string>* targets) {
    return ctrl_.applySupervisorDirectives(supervisor_id, response, targets);
}
