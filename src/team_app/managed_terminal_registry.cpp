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

json buildManagedEntry(const runtime::SessionSnapshot& session, const json& sidecar) {
    json entry{
        {"agent_id", sanitizeUtf8(session.id)},
        {"runtime_role", sanitizeUtf8(session.role)},
        {"runtime_transport", runtimeTransportName(session.transport)},
        {"runtime_status", runtimeStatusName(session.status)},
        {"runtime_process_pid", session.process_pid},
        {"runtime_exit_code", session.exit_code},
        {"runtime_working_directory", sanitizeUtf8(session.working_directory)},
        {"runtime_session_thread_id", sanitizeUtf8(session.session_thread_id)},
        {"runtime_stream_json_session_id", sanitizeUtf8(session.stream_json_session_id)},
        {"matched_by", "process_pid"},
        {"managed_session_id", sanitizeUtf8(sidecar.value("session_id", std::string{}))},
        {"provider", sanitizeUtf8(sidecar.value("provider", std::string{}))},
        {"command_name", sanitizeUtf8(sidecar.value("command_name", std::string{}))},
        {"window_title", sanitizeUtf8(sidecar.value("window_title", std::string{}))},
        {"transport", sanitizeUtf8(sidecar.value("transport", std::string{}))},
        {"state", sanitizeUtf8(sidecar.value("state", std::string{}))},
        {"semantic_adapter", sanitizeUtf8(sidecar.value("semantic_adapter", std::string{}))},
        {"semantic_state", sanitizeUtf8(sidecar.value("semantic_state", std::string{}))},
        {"cwd", sanitizeUtf8(sidecar.value("cwd", std::string{}))},
        {"last_text_source", sanitizeUtf8(sidecar.value("last_text_source", std::string{}))},
        {"last_delivery_mode", sanitizeUtf8(sidecar.value("last_delivery_mode", std::string{}))},
        {"last_no_focus_failure", sanitizeUtf8(sidecar.value("last_no_focus_failure", std::string{}))},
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
    json managed = json::array();
    if (sessions.empty()) {
        return managed;
    }

    std::unordered_multimap<std::uint32_t, json> sidecars_by_pid;
    for (const auto& sidecar : loadManagedTerminalSidecars()) {
        const std::uint32_t pid = sidecar.value("process_pid", 0u);
        if (pid == 0u) {
            continue;
        }
        sidecars_by_pid.emplace(pid, sidecar);
    }

    for (const auto& session : sessions) {
        if (session.process_pid == 0u) {
            continue;
        }
        const auto [begin, end] = sidecars_by_pid.equal_range(session.process_pid);
        for (auto it = begin; it != end; ++it) {
            managed.push_back(buildManagedEntry(session, it->second));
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
