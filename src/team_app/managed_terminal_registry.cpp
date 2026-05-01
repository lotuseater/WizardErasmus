#include "managed_terminal_registry.h"

#include "platform_utils.h"
#include "team_types.h"

#include <algorithm>
#include <cstdlib>
#include <fstream>
#include <tuple>
#include <unordered_map>

namespace team_app {

namespace {

using json = nlohmann::json;

std::filesystem::path managedTerminalSidecarDir() {
    if (const char* env = std::getenv("WIZARD_MANAGED_TERMINAL_SIDECAR_DIR")) {
        const std::string value = trimCopy(std::string(env));
        if (!value.empty()) {
            return std::filesystem::u8path(value);
        }
    }
    const std::filesystem::path home = homeDirectoryPortable();
    if (home.empty()) {
        return {};
    }
    return home / ".codex" / "wizard_sidecars" / "managed_terminals";
}

std::string runtimeTransportName(runtime::SessionTransport transport) {
    switch (transport) {
    case runtime::SessionTransport::InteractiveTerminal:
        return "interactive_terminal";
    case runtime::SessionTransport::LegacyPipe:
        return "legacy_pipe";
    case runtime::SessionTransport::ExecSingleTurn:
        return "exec_single_turn";
    case runtime::SessionTransport::StreamJson:
        return "stream_json";
    }
    return "unknown";
}

std::string runtimeStatusName(runtime::SessionStatus status) {
    switch (status) {
    case runtime::SessionStatus::Starting:
        return "starting";
    case runtime::SessionStatus::Running:
        return "running";
    case runtime::SessionStatus::Done:
        return "done";
    case runtime::SessionStatus::Error:
        return "error";
    }
    return "unknown";
}

bool terminalLive(const runtime::SessionSnapshot& session) {
    return session.has_live_process &&
        session.status != runtime::SessionStatus::Done &&
        session.status != runtime::SessionStatus::Error;
}

bool terminalWritable(const runtime::SessionSnapshot& session) {
    return terminalLive(session);
}

std::string terminalControlMode(const runtime::SessionSnapshot& session,
                                const json& sidecar) {
    if (!terminalWritable(session)) {
        return "none";
    }
    if (!sanitizeUtf8(sidecar.value("loop_target_pwsh_pipe", std::string{})).empty()) {
        return "wizard_pwsh_pipe";
    }
    switch (session.transport) {
    case runtime::SessionTransport::InteractiveTerminal:
    case runtime::SessionTransport::LegacyPipe:
        return "stdin";
    case runtime::SessionTransport::ExecSingleTurn:
    case runtime::SessionTransport::StreamJson:
        return terminalWritable(session) ? "queued_turn" : "none";
    }
    return "none";
}

std::string terminalViewMode(const runtime::SessionSnapshot& session) {
    return session.has_live_process ? "live_terminal" : "transcript_only";
}

std::string providerNameForSession(const runtime::SessionSnapshot& session,
                                   const json& sidecar) {
    const std::string sidecar_provider =
        sanitizeUtf8(sidecar.value("provider", std::string{}));
    if (!sidecar_provider.empty()) {
        return sidecar_provider;
    }

    switch (session.launch_profile.preset) {
    case runtime::LaunchPreset::Codex:
        return "codex";
    case runtime::LaunchPreset::ClaudeCode:
    case runtime::LaunchPreset::ClaudeLegacy:
        return "claude";
    case runtime::LaunchPreset::Gemini:
        return "gemini";
    case runtime::LaunchPreset::CustomLegacy:
        return "custom";
    }
    return {};
}

std::uint32_t jsonUint32OrZero(const json& value, std::string_view key) {
    const auto it = value.find(std::string(key));
    if (it == value.end()) {
        return 0u;
    }
    if (it->is_number_unsigned()) {
        return static_cast<std::uint32_t>(it->get<std::uint64_t>());
    }
    if (it->is_number_integer()) {
        const auto signed_value = it->get<std::int64_t>();
        return signed_value > 0 ? static_cast<std::uint32_t>(signed_value) : 0u;
    }
    return 0u;
}

std::vector<json> loadManagedTerminalSidecars() {
    std::vector<json> sidecars;
    const std::filesystem::path dir = managedTerminalSidecarDir();
    if (dir.empty()) {
        return sidecars;
    }
    std::error_code ec;
    if (!std::filesystem::exists(dir, ec) || ec) {
        return sidecars;
    }

    std::vector<std::filesystem::directory_entry> entries;
    for (const auto& entry : std::filesystem::directory_iterator(dir, ec)) {
        if (ec) {
            break;
        }
        if (entry.is_regular_file() && entry.path().extension() == ".json") {
            entries.push_back(entry);
        }
    }
    std::sort(entries.begin(),
              entries.end(),
              [](const auto& lhs, const auto& rhs) {
                  return lhs.path().filename().native() < rhs.path().filename().native();
              });

    for (const auto& entry : entries) {
        std::ifstream input(entry.path(), std::ios::binary);
        if (!input) {
            continue;
        }
        try {
            json payload = json::parse(
                std::string((std::istreambuf_iterator<char>(input)),
                            std::istreambuf_iterator<char>()));
            if (!payload.is_object()) {
                continue;
            }
            payload["_sidecar_path"] = entry.path().string();
            sidecars.push_back(std::move(payload));
        } catch (...) {
        }
    }
    return sidecars;
}

json buildManagedEntry(const runtime::SessionSnapshot& session,
                       const json& sidecar,
                       const std::string& agent_id) {
    const bool has_sidecar = sidecar.is_object() && !sidecar.empty();
    json entry{
        {"agent_id", sanitizeUtf8(agent_id)},
        {"runtime_role", sanitizeUtf8(session.role)},
        {"runtime_transport", runtimeTransportName(session.transport)},
        {"runtime_status", runtimeStatusName(session.status)},
        {"runtime_process_pid", session.process_pid},
        {"runtime_exit_code", session.exit_code},
        {"runtime_working_directory", sanitizeUtf8(session.working_directory)},
        {"runtime_session_thread_id", sanitizeUtf8(session.session_thread_id)},
        {"runtime_stream_json_session_id", sanitizeUtf8(session.stream_json_session_id)},
        {"matched_by", has_sidecar
            ? (session.process_pid == 0u ? "runtime_only" : "process_pid")
            : (session.process_pid == 0u ? "runtime_only" : "runtime_process_only")},
        {"managed_session_id", sanitizeUtf8(sidecar.value("session_id", std::string{}))},
        {"provider", providerNameForSession(session, sidecar)},
        {"command_name", sanitizeUtf8(sidecar.value("command_name", std::string{}))},
        {"window_title", sanitizeUtf8(sidecar.value("window_title", std::string{}))},
        {"transport", sanitizeUtf8(sidecar.value("transport", std::string{}))},
        {"state", sanitizeUtf8(sidecar.value("state", has_sidecar ? std::string{} : "runtime_only"))},
        {"semantic_adapter", sanitizeUtf8(sidecar.value("semantic_adapter", std::string{}))},
        {"semantic_state", sanitizeUtf8(sidecar.value("semantic_state", std::string{}))},
        {"cwd", sanitizeUtf8(sidecar.value("cwd", std::string{}))},
        {"last_text_source", sanitizeUtf8(sidecar.value("last_text_source", std::string{}))},
        {"last_delivery_mode", sanitizeUtf8(sidecar.value("last_delivery_mode", std::string{}))},
        {"last_no_focus_failure", sanitizeUtf8(sidecar.value("last_no_focus_failure", std::string{}))},
        {"pwsh_pipe", sanitizeUtf8(sidecar.value("loop_target_pwsh_pipe", std::string{}))},
        {"driver_pwsh_pipe", sanitizeUtf8(sidecar.value("loop_driver_pwsh_pipe", std::string{}))},
        {"loop_target_pwsh_pid", jsonUint32OrZero(sidecar, "loop_target_pwsh_pid")},
        {"spawn_via", sanitizeUtf8(sidecar.value("spawn_via", std::string{}))},
        {"terminal_display_host", sanitizeUtf8(sidecar.value("terminal_display_host", std::string{}))},
        {"pwsh_exe", sanitizeUtf8(sidecar.value("pwsh_exe", std::string{}))},
        {"wt_exe", sanitizeUtf8(sidecar.value("wt_exe", std::string{}))},
        {"wt_window_target", sanitizeUtf8(sidecar.value("wt_window_target", std::string{}))},
        {"wt_tab_title", sanitizeUtf8(sidecar.value("wt_tab_title", std::string{}))},
        {"wt_tab_color", sanitizeUtf8(sidecar.value("wt_tab_color", std::string{}))},
        {"powershell_analysis_cache_path",
            sanitizeUtf8(sidecar.value("powershell_analysis_cache_path", std::string{}))},
        {"powershell_analysis_cache_source",
            sanitizeUtf8(sidecar.value("powershell_analysis_cache_source", std::string{}))},
        {"analysis_cache_isolated", sidecar.value("analysis_cache_isolated", false)},
        {"terminal_live", terminalLive(session)},
        {"terminal_writable", terminalWritable(session)},
        {"terminal_control_mode", terminalControlMode(session, sidecar)},
        {"terminal_view_mode", terminalViewMode(session)},
        {"_sidecar_path", sanitizeUtf8(sidecar.value("_sidecar_path", std::string{}))},
    };
    if (sidecar.contains("hwnd")) {
        entry["hwnd"] = sidecar["hwnd"];
    }
    if (sidecar.contains("capabilities")) {
        entry["capabilities"] = sidecar["capabilities"];
    }
    if (sidecar.contains("child_args")) {
        entry["child_args"] = sidecar["child_args"];
    }
    if (sidecar.contains("checkpoint_path")) {
        entry["checkpoint_path"] = sidecar["checkpoint_path"];
    }
    if (sidecar.contains("last_checkpoint_path")) {
        entry["last_checkpoint_path"] = sidecar["last_checkpoint_path"];
    }
    if (sidecar.contains("last_checkpoint_image_path")) {
        entry["last_checkpoint_image_path"] = sidecar["last_checkpoint_image_path"];
    }
    if (sidecar.contains("last_checkpoint_json_path")) {
        entry["last_checkpoint_json_path"] = sidecar["last_checkpoint_json_path"];
    }
    return entry;
}

} // namespace

nlohmann::json buildManagedTerminalSnapshot(
    const std::vector<runtime::SessionSnapshot>& sessions) {
    return buildManagedTerminalSnapshot(sessions, {});
}

nlohmann::json buildManagedTerminalSnapshot(
    const std::vector<runtime::SessionSnapshot>& sessions,
    ManagedTerminalAgentResolver resolve_agent_id) {
    json managed = json::array();
    if (sessions.empty()) {
        return managed;
    }

    std::unordered_multimap<std::uint32_t, json> sidecars_by_pid;
    for (const auto& sidecar : loadManagedTerminalSidecars()) {
        const std::uint32_t pid = jsonUint32OrZero(sidecar, "process_pid");
        if (pid == 0u) {
            continue;
        }
        sidecars_by_pid.emplace(pid, sidecar);
    }

    for (const auto& session : sessions) {
        std::string agent_id = sanitizeUtf8(session.id);
        if (resolve_agent_id) {
            const std::string resolved =
                trimCopy(resolve_agent_id(std::string_view(session.id)));
            if (!resolved.empty()) {
                agent_id = resolved;
            }
        }
        bool matched = false;
        if (session.process_pid != 0u) {
            const auto [begin, end] = sidecars_by_pid.equal_range(session.process_pid);
            for (auto it = begin; it != end; ++it) {
                managed.push_back(buildManagedEntry(session, it->second, agent_id));
                matched = true;
            }
        }
        if (!matched) {
            managed.push_back(buildManagedEntry(session, json::object(), agent_id));
        }
    }

    std::sort(managed.begin(),
              managed.end(),
              [](const json& lhs, const json& rhs) {
                  const auto lhs_key = std::tuple<std::string, std::uint32_t, std::string>{
                      lhs.value("agent_id", std::string{}),
                      lhs.value("runtime_process_pid", 0u),
                      lhs.value("managed_session_id", std::string{}),
                  };
                  const auto rhs_key = std::tuple<std::string, std::uint32_t, std::string>{
                      rhs.value("agent_id", std::string{}),
                      rhs.value("runtime_process_pid", 0u),
                      rhs.value("managed_session_id", std::string{}),
                  };
                  return lhs_key < rhs_key;
              });
    return managed;
}

} // namespace team_app
