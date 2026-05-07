#include "app_window.h"

#include "app_window_instance_automation_internal.h"
#include "platform_utils.h"

#include <windows.h>

#include <chrono>
#include <cstdlib>
#include <exception>
#include <future>
#include <memory>
#include <string>
#include <string_view>
#include <thread>

#include <nlohmann/json.hpp>

using namespace team_app;

namespace {

using json = nlohmann::json;
using team_app::instance_automation::ActiveTeamAppInstance;
using team_app::instance_automation::sendAutomationCommandToInstance;

constexpr UINT WM_DEFERRED_TERMINAL_REFRESH = WM_APP + 0x33;
constexpr unsigned long long kDefaultConsoleInspectTimeoutMs = 20000ULL;
constexpr unsigned long long kPostRestoreConsoleInspectTimeoutMs = 10000ULL;

std::string describeCurrentExceptionLocal() {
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

unsigned long long envUnsignedLongLongOrDefaultLocal(const char* name,
                                                     unsigned long long fallback) {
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

std::string jsonStringValueOrLocal(const json& payload,
                                   std::string_view key,
                                   const std::string& fallback = std::string()) {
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

nlohmann::json jsonObjectValueOrLocal(const json& payload,
                                      std::string_view key) {
    const auto it = payload.find(std::string(key));
    if (it != payload.end() && it->is_object()) {
        return *it;
    }
    return nlohmann::json::object();
}

struct ConsoleRuntimeInspectResult {
    bool ok = false;
    bool target_running = true;
    nlohmann::json response = nlohmann::json::object();
    std::string error;
};

} // namespace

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
    console_last_selected_agent_id_ = resolved_agent;
    console_last_selected_switch_to_terminal_ = switch_to_terminal;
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
                {"error", "console selection sync thread exception: " + describeCurrentExceptionLocal()},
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
        const std::string agent_id = jsonStringValueOrLocal(result, "agent_id");
        const bool switch_to_terminal = result.value("switch_to_terminal", true);
        const nlohmann::json response = jsonObjectValueOrLocal(result, "response");
        if (result.value("ok", false) &&
            jsonStringValueOrLocal(response, "status") == "ok") {
            console_last_selected_agent_id_ = agent_id;
            console_last_selected_switch_to_terminal_ = switch_to_terminal;
        } else if (!result.value("target_running", true) ||
                   (console_runtime_pid_ != 0 && !isProcessRunningPortable(console_runtime_pid_))) {
            console_runtime_connected_ = false;
        } else if (jsonStringValueOrLocal(result, "error") ==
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
    if (console_task_dispatch_inflight_) {
        return;
    }
    const bool pending_task_ready =
        !trimCopy(pending_console_runtime_task_).empty() &&
        console_runtime_connected_ &&
        !console_profile_sync_pending_ &&
        !console_profile_sync_needed_on_connect_ &&
        !console_task_dispatch_inflight_;
    if (pending_task_ready) {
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
    if (console_next_inspect_allowed_tick_ != 0 &&
        now < console_next_inspect_allowed_tick_) {
        return;
    }

    const bool include_chat = current_tab_ == 0 || console_last_chat_payload_.empty();
    const unsigned long long summary_sync_interval_ms =
        envUnsignedLongLongOrDefaultLocal(
            "WIZARD_TEAM_APP_CONSOLE_SUMMARY_SYNC_MS",
            5000ULL);
    const bool summary_sync_due =
        console_last_summary_sync_request_tick_ == 0 ||
        now <= console_last_summary_sync_request_tick_ ||
        now - console_last_summary_sync_request_tick_ >= summary_sync_interval_ms;
    const bool include_summary =
        current_tab_ == 2 ||
        trimCopy(console_last_summary_text_).empty() ||
        ((wf_->phase == Phase::Synthesis ||
          wf_->phase == Phase::Validation ||
          wf_->phase == Phase::Complete) &&
         summary_sync_due);
    const std::string selected_terminal_id = trimCopy(selected_terminal_agent_id_);
    const bool terminal_tab_active = current_tab_ == 1;
    const bool terminal_cache_empty = remote_terminal_snapshots_.empty();
    const bool agent_mirror_needs_terminal =
        wf_->run_mode == TeamRunMode::Agent &&
        terminal_cache_empty;
    const bool terminal_selection_changed =
        selected_terminal_id != console_last_terminal_sync_agent_id_;
    const unsigned long long terminal_sync_interval_ms =
        envUnsignedLongLongOrDefaultLocal("WIZARD_TEAM_APP_CONSOLE_TERMINAL_SYNC_MS",
                                          750ULL);
    bool include_terminals = false;
    if (terminal_tab_active && !selected_terminal_id.empty()) {
        include_terminals =
            terminal_cache_empty ||
            terminal_selection_changed ||
            console_last_terminal_sync_request_tick_ == 0 ||
            now <= console_last_terminal_sync_request_tick_ ||
            now - console_last_terminal_sync_request_tick_ >= terminal_sync_interval_ms;
    } else if (agent_mirror_needs_terminal) {
        include_terminals = true;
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
    if (include_terminals) {
        const std::string terminal_agent_id =
            !selected_terminal_id.empty() ? selected_terminal_id : std::string("erasmus");
        inspect_request["terminal_agent_id"] = terminal_agent_id;
    }

    console_inspect_inflight_ = true;
    console_last_inspect_start_tick_ = now;
    if (include_summary) {
        console_last_summary_sync_request_tick_ = now;
    }
    if (include_terminals) {
        console_last_terminal_sync_request_tick_ = now;
        console_last_terminal_sync_agent_id_ =
            !selected_terminal_id.empty() ? selected_terminal_id : std::string("erasmus");
    }
    const bool in_post_restore_grace =
        console_post_restore_inspect_grace_until_tick_ != 0 &&
        now < console_post_restore_inspect_grace_until_tick_;
    const bool in_post_task_grace =
        console_post_task_inspect_grace_until_tick_ != 0 &&
        now < console_post_task_inspect_grace_until_tick_;
    const unsigned long long inspect_timeout_ms =
        in_post_restore_grace
            ? kPostRestoreConsoleInspectTimeoutMs
            : (in_post_task_grace
                   ? envUnsignedLongLongOrDefaultLocal(
                         "WIZARD_TEAM_APP_CONSOLE_POST_TASK_INSPECT_TIMEOUT_MS",
                         45000ULL)
                   : kDefaultConsoleInspectTimeoutMs);
    auto promise = std::make_shared<std::promise<nlohmann::json>>();
    console_inspect_future_ = promise->get_future();
    std::thread([promise,
                 instance = std::move(instance),
                 inspect_request,
                 inspect_timeout_ms]() mutable {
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
                static_cast<unsigned long>(envUnsignedLongLongOrDefaultLocal(
                    "WIZARD_TEAM_APP_CONSOLE_INSPECT_TIMEOUT_MS",
                    inspect_timeout_ms)),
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
                {"error", "console inspect thread exception: " + describeCurrentExceptionLocal()},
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

    if (restore_in_progress_) {
        return;
    }

    const unsigned long long now = static_cast<unsigned long long>(GetTickCount64());
    const bool in_post_restore_grace =
        console_post_restore_inspect_grace_until_tick_ != 0 &&
        now < console_post_restore_inspect_grace_until_tick_;
    const bool in_post_task_grace =
        console_post_task_inspect_grace_until_tick_ != 0 &&
        now < console_post_task_inspect_grace_until_tick_;
    const unsigned long long inspect_timeout_ms =
        in_post_restore_grace
            ? kPostRestoreConsoleInspectTimeoutMs
            : (in_post_task_grace
                   ? envUnsignedLongLongOrDefaultLocal(
                         "WIZARD_TEAM_APP_CONSOLE_POST_TASK_INSPECT_TIMEOUT_MS",
                         45000ULL)
                   : kDefaultConsoleInspectTimeoutMs);

    pollConsoleSelectionSync();

    if (console_inspect_inflight_) {
        if (!console_inspect_future_.valid() ||
            console_inspect_future_.wait_for(std::chrono::milliseconds(0)) !=
                std::future_status::ready) {
            const unsigned long long now =
                static_cast<unsigned long long>(GetTickCount64());
            const unsigned long long stale_ms =
                envUnsignedLongLongOrDefaultLocal(
                    "WIZARD_TEAM_APP_CONSOLE_INSPECT_STALE_MS",
                    inspect_timeout_ms);
            if (console_last_inspect_start_tick_ != 0 &&
                now >= console_last_inspect_start_tick_ &&
                now - console_last_inspect_start_tick_ >= stale_ms) {
                // A startup-profile push monopolizes the console runtime's
                // automation poller for several seconds (see
                // syncConsoleStartupProfileFromUi which holds a 30s budget).
                // Don't disconnect on stale during that window — the runtime
                // is busy, not dead. The next tick re-evaluates after the
                // sync completes.
                if (console_profile_sync_pending_ &&
                    trimCopy(pending_console_runtime_task_).empty()) {
                    return;
                }
                console_inspect_inflight_ = false;
                console_last_inspect_result_tick_ = now;
                console_last_inspect_status_ = "stale";
                console_last_inspect_error_ =
                    "console inspect request exceeded stale watchdog";
                console_snapshot_stale_ = true;
                setStatusText(0, L"Console runtime syncing...");
                appendRunLogEvent(
                    "console_inspect_stale",
                    "ms=" + std::to_string(now - console_last_inspect_start_tick_) +
                        " selected_terminal=" + selected_terminal_agent_id_);
                const unsigned long long backoff_ms =
                    envUnsignedLongLongOrDefaultLocal(
                        "WIZARD_TEAM_APP_CONSOLE_INSPECT_BACKOFF_MS",
                        3000ULL);
                console_next_inspect_allowed_tick_ = now + backoff_ms;
                if (!trimCopy(pending_console_runtime_task_).empty()) {
                    console_next_task_dispatch_allowed_tick_ =
                        now + backoff_ms;
                }
                console_last_inspect_start_tick_ = 0;
            }
            return;
        }

        console_inspect_inflight_ = false;
        console_next_inspect_allowed_tick_ = 0;
        console_last_inspect_start_tick_ = 0;
        const nlohmann::json result = console_inspect_future_.get();
        console_last_inspect_result_tick_ =
            static_cast<unsigned long long>(GetTickCount64());
        if (!result.value("ok", false)) {
            console_last_inspect_status_ = "transport_error";
            console_last_inspect_error_ = jsonStringValueOrLocal(result, "error");
            const bool timed_out =
                console_last_inspect_error_ == "timed out waiting for target instance response";
            if (!result.value("target_running", true) ||
                (console_runtime_pid_ != 0 && !isProcessRunningPortable(console_runtime_pid_))) {
                setStatusText(0, L"Console runtime disconnected");
                console_runtime_connected_ = false;
            } else {
                setStatusText(0, L"Console runtime syncing...");
                console_runtime_connected_ = timed_out ? true : false;
                if (timed_out) {
                    const unsigned long long backoff_ms =
                        envUnsignedLongLongOrDefaultLocal(
                            "WIZARD_TEAM_APP_CONSOLE_INSPECT_BACKOFF_MS",
                            3000ULL);
                    console_next_inspect_allowed_tick_ =
                        console_last_inspect_result_tick_ + backoff_ms;
                    if (!trimCopy(pending_console_runtime_task_).empty()) {
                        console_next_task_dispatch_allowed_tick_ =
                            console_last_inspect_result_tick_ + backoff_ms;
                    }
                }
            }
            console_snapshot_stale_ = true;
            return;
        }

        const nlohmann::json response =
            result.value("response", nlohmann::json::object());
        const std::string response_status = jsonStringValueOrLocal(response, "status");
        if (response_status != "ok") {
            console_last_inspect_status_ = response_status;
            console_last_inspect_error_ = jsonStringValueOrLocal(response, "msg");
            setStatusText(0, L"Console runtime error");
            console_runtime_connected_ = false;
            console_snapshot_stale_ = true;
            return;
        }
        console_last_inspect_status_ = "ok";
        console_last_inspect_error_.clear();
        applyConsoleInspectPayload(response);
        if (console_post_restore_inspect_grace_until_tick_ != 0) {
            console_post_restore_inspect_grace_until_tick_ = 0;
        }
        if (console_post_task_inspect_grace_until_tick_ != 0 &&
            !console_snapshot_stale_) {
            console_post_task_inspect_grace_until_tick_ = 0;
        }
    } else {
        startConsoleInspectRequest();
    }

    if (!console_inspect_inflight_ && console_runtime_pid_ != 0 &&
        !isProcessRunningPortable(console_runtime_pid_)) {
        setStatusText(0, L"Console runtime disconnected");
        console_runtime_connected_ = false;
        console_snapshot_stale_ = true;
        if (!trimCopy(pending_console_runtime_task_).empty()) {
            reconnectConsoleRuntime("pending_task_after_console_exit");
        }
    } else if (!console_inspect_inflight_) {
        // Keep the next fetch in flight without blocking the UI thread.
        startConsoleInspectRequest();
    }
}
