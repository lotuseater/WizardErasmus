#include "environment_service.h"

#include <windows.h>

#include <algorithm>
#include <fstream>
#include <sstream>

#include <nlohmann/json.hpp>

#include "agent_process.h"
#include "team_types.h"

using json = nlohmann::json;

namespace team_app {

namespace {

bool isExecPresetLocal(LaunchPreset preset) {
    return preset == LaunchPreset::ClaudeCode || preset == LaunchPreset::Codex;
}

bool startsWithWide(const std::wstring& text, const wchar_t* prefix) {
    const size_t prefix_len = wcslen(prefix);
    return text.size() >= prefix_len && text.compare(0, prefix_len, prefix) == 0;
}

std::string wideToUtf8Local(const std::wstring& text) {
    if (text.empty()) {
        return {};
    }
    const int len = WideCharToMultiByte(CP_UTF8, 0, text.c_str(), -1, nullptr, 0, nullptr, nullptr);
    if (len <= 0) {
        return {};
    }
    std::string buffer(static_cast<size_t>(len), '\0');
    WideCharToMultiByte(CP_UTF8, 0, text.c_str(), -1, buffer.data(), len, nullptr, nullptr);
    buffer.resize(static_cast<size_t>(std::max(len - 1, 0)));
    return buffer;
}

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

} // namespace

EnvironmentService::EnvironmentCheckResult EnvironmentService::ensureCodexEnvironment(
    TeamWorkflowState& wf,
    const LaunchProfile& default_profile,
    const LaunchProfile& profile,
    const std::string& cwd,
    const std::string& cli_preset_label,
    bool headless_prompts,
    std::optional<bool>& automation_trust_decision,
    const std::string& target_project_path) const {
    EnvironmentCheckResult result;
    if (!isExecPresetLocal(profile.preset)) {
        result.ok = true;
        return result;
    }
    if (profile.preset == LaunchPreset::ClaudeCode) {
        if (!claudeCliAvailable()) {
            wf.mcp_status = "missing_claude";
            wf.mcp_detail =
                "Claude Code CLI was not found in PATH and no override command resolved to claude.";
            return result;
        }
    } else if (!codexCliAvailable()) {
        wf.mcp_status = "missing_codex";
        wf.mcp_detail =
            "Codex CLI was not found in PATH and no override command resolved to codex.";
        return result;
    }
    if (!ensureCodexMcpServer(wf, default_profile)) {
        return result;
    }
    TrustOutcome trust = ensureProjectTrust(wf,
                                            cwd,
                                            cli_preset_label,
                                            headless_prompts,
                                            automation_trust_decision,
                                            target_project_path);
    result.ok = trust.ok;
    result.restart_project_scan_now = trust.restart_project_scan_now;
    return result;
}

bool EnvironmentService::ensureCodexMcpServer(TeamWorkflowState& wf,
                                              const LaunchProfile& default_profile) const {
    if (wf.codex_mcp_ready) {
        return true;
    }
    wf.mcp_detail.clear();
    const bool use_claude =
        isExecPresetLocal(default_profile.preset) && default_profile.preset == LaunchPreset::ClaudeCode;
    const std::string codex_cli = use_claude ? resolveClaudeCliPath() : resolveCodexCliPath();
    const std::string mcp_name = use_claude ? "wizard-claude" : "wizard-codex";
    const std::string env_key = use_claude ? "WIZARD_CLAUDE_BINARY" : "WIZARD_CODEX_BINARY";
    if (codex_cli.empty()) {
        wf.mcp_status = use_claude ? "missing_claude" : "missing_codex";
        wf.mcp_detail = use_claude ? "resolveClaudeCliPath returned an empty path."
                                   : "resolveCodexCliPath returned an empty path.";
        return false;
    }

    const std::filesystem::path repo_root = resolveRepoRoot();
    const std::filesystem::path bridge_binary = repo_root / "build" / "wizard_erasmus.exe";
    const std::filesystem::path bridge_script =
        repo_root / "src" / "mcp" / "codex_bridge_server.py";

    if (repo_root.empty() || !std::filesystem::exists(bridge_binary) ||
        !std::filesystem::exists(bridge_script)) {
        wf.mcp_status = "missing_bridge";
        wf.mcp_detail =
            "Could not find build/wizard_erasmus.exe and src/mcp/codex_bridge_server.py from the Team App repo root.";
        return false;
    }

    const auto mcp_entry_matches = [&](const CommandResult& get_result) {
        try {
            json payload = json::parse(get_result.stdout_output);
            if (!payload.is_object() || !payload.contains("transport") ||
                !payload["transport"].is_object()) {
                return false;
            }
            const json& transport = payload["transport"];
            const std::string command = toLowerCopy(transport.value("command", std::string{}));
            if (command.find("python") == std::string::npos) {
                return false;
            }
            bool script_match = false;
            if (transport.contains("args") && transport["args"].is_array()) {
                for (const auto& arg : transport["args"]) {
                    if (arg.is_string() && normalizedPathKey(std::filesystem::u8path(arg.get<std::string>())) ==
                                               normalizedPathKey(bridge_script)) {
                        script_match = true;
                        break;
                    }
                }
            }
            if (!script_match || !transport.contains("env") || !transport["env"].is_object()) {
                return false;
            }
            return normalizedPathKey(
                       std::filesystem::u8path(transport["env"].value(env_key, std::string{}))) ==
                   normalizedPathKey(bridge_binary);
        } catch (...) {
            return false;
        }
    };

    std::vector<std::string> get_args = {codex_cli, "mcp", "get", mcp_name};
    if (!use_claude) {
        get_args.push_back("--json");
    }
    const CommandResult get = delegate_.runCommand(get_args, repo_root.string(), 15000);
    bool needs_update = true;
    const auto text_output_matches = [&](const CommandResult& command_result) {
        const std::string combined =
            command_result.stdout_output + command_result.stderr_output;
        return combined.find(bridge_script.filename().string()) != std::string::npos &&
               combined.find(bridge_binary.filename().string()) != std::string::npos;
    };
    if (get.success) {
        const bool matches = use_claude ? text_output_matches(get) : mcp_entry_matches(get);
        if (matches) {
            needs_update = false;
            wf.mcp_detail = mcp_name + " MCP bridge verified";
        } else {
            const CommandResult remove = delegate_.runCommand(
                std::vector<std::string>{codex_cli, "mcp", "remove", mcp_name},
                repo_root.string(),
                15000);
            if (!remove.success) {
                wf.mcp_status = remove.timed_out ? "repair_timeout" : "repair_failed";
                wf.mcp_detail = describeCommandResult("mcp remove " + mcp_name, remove);
                return false;
            }
            wf.mcp_status = "repaired";
            wf.mcp_detail =
                mcp_name + " MCP bridge config changed and was removed before reinstall";
        }
    } else if (get.timed_out) {
        wf.mcp_status = "query_timeout";
        wf.mcp_detail = describeCommandResult("mcp get " + mcp_name, get);
        return false;
    } else if (!get.stdout_output.empty() || !get.stderr_output.empty()) {
        wf.mcp_detail = describeCommandResult("mcp get " + mcp_name, get);
    }

    if (needs_update) {
        std::vector<std::string> add_args;
        if (use_claude) {
            add_args = {codex_cli,
                        "mcp",
                        "add",
                        "-e",
                        env_key + "=" + bridge_binary.string(),
                        mcp_name,
                        "--",
                        "python",
                        bridge_script.string()};
        } else {
            add_args = {codex_cli,
                        "mcp",
                        "add",
                        mcp_name,
                        "--env",
                        env_key + "=" + bridge_binary.string(),
                        "--",
                        "python",
                        bridge_script.string()};
        }
        const CommandResult add = delegate_.runCommand(add_args, repo_root.string(), 20000);
        if (!add.success) {
            wf.mcp_status = add.timed_out ? "add_timeout" : "add_failed";
            wf.mcp_detail = describeCommandResult("mcp add " + mcp_name, add);
            return false;
        }
        wf.mcp_detail = wf.mcp_status == "repaired" ? mcp_name + " MCP bridge repaired"
                                                    : mcp_name + " MCP bridge installed";
    }

    wf.codex_mcp_ready = true;
    wf.mcp_status = wf.mcp_status == "repaired" ? "ready_repaired" : "ready";
    return true;
}

EnvironmentService::TrustOutcome EnvironmentService::ensureProjectTrust(
    TeamWorkflowState& wf,
    const std::string& cwd,
    const std::string& cli_preset_label,
    bool headless_prompts,
    std::optional<bool>& automation_trust_decision,
    const std::string& target_project_path) const {
    TrustOutcome outcome;
    const auto same_project_path = [&](const std::filesystem::path& path) {
        if (target_project_path.empty()) {
            return false;
        }
        std::wstring lhs = std::filesystem::absolute(path).lexically_normal().wstring();
        std::wstring rhs =
            std::filesystem::absolute(std::filesystem::u8path(target_project_path))
                .lexically_normal()
                .wstring();
        std::replace(lhs.begin(), lhs.end(), L'/', L'\\');
        std::replace(rhs.begin(), rhs.end(), L'/', L'\\');
        return _wcsicmp(lhs.c_str(), rhs.c_str()) == 0;
    };

    const std::filesystem::path path =
        cwd.empty() ? std::filesystem::current_path() : std::filesystem::absolute(cwd);
    if (isProjectTrusted(path)) {
        wf.trust_status = "trusted";
        wf.pending_trust_project.clear();
        outcome.ok = true;
        return outcome;
    }

    wf.pending_trust_project = path.string();

    const auto mark_approved = [&] {
        wf.trust_status = "trusted";
        wf.pending_trust_project.clear();
        if (same_project_path(path)) {
            if (wf.project_scan_status == "running") {
                wf.retry_project_scan_after_trust_approval = true;
            } else if (wf.project_scan_status == "error" || wf.project_scan_status == "idle") {
                wf.retry_project_scan_after_trust_approval = false;
                wf.project_scan_retry_count = 0;
                outcome.restart_project_scan_now = true;
            }
        }
        outcome.ok = true;
    };

    if (headless_prompts) {
        if (!automation_trust_decision.has_value()) {
            wf.trust_status = "prompt_required";
            return outcome;
        }
        const bool approved = *automation_trust_decision;
        automation_trust_decision.reset();
        if (!approved) {
            wf.trust_status = "denied";
            return outcome;
        }
        if (!writeProjectTrust(path)) {
            wf.trust_status = "write_failed";
            return outcome;
        }
        mark_approved();
        return outcome;
    }

    const std::wstring cli_label = delegate_.toWideText(cli_preset_label);
    const std::wstring message =
        cli_label + L" is about to run in this project:\n\n" + path.wstring() +
        L"\n\nTeam App needs to register it as a trusted project. Continue?";
    if (!delegate_.confirmProjectTrust(message, L"Trust Project For " + cli_label)) {
        wf.trust_status = "denied";
        return outcome;
    }

    if (!writeProjectTrust(path)) {
        wf.trust_status = "write_failed";
        return outcome;
    }

    mark_approved();
    return outcome;
}

bool EnvironmentService::isProjectTrusted(const std::filesystem::path& path) const {
    std::filesystem::path config_path;
    if (const char* user_profile = std::getenv("USERPROFILE")) {
        config_path = std::filesystem::path(user_profile) / ".codex" / "config.toml";
    } else if (const char* home = std::getenv("HOME")) {
        config_path = std::filesystem::path(home) / ".codex" / "config.toml";
    } else {
        return false;
    }

    std::ifstream in(config_path);
    if (!in) {
        return false;
    }
    const std::string content((std::istreambuf_iterator<char>(in)),
                              std::istreambuf_iterator<char>());

    std::wstring full = std::filesystem::absolute(path).wstring();
    std::replace(full.begin(), full.end(), L'/', L'\\');
    if (!startsWithWide(full, L"\\\\?\\")) {
        full = L"\\\\?\\" + full;
    }
    const std::string header = "[projects.'" + wideToUtf8Local(full) + "']";
    const size_t start = content.find(header);
    if (start == std::string::npos) {
        return false;
    }
    const size_t next = content.find("\n[", start + header.size());
    const std::string section =
        content.substr(start, next == std::string::npos ? std::string::npos : next - start);
    return section.find("trust_level = \"trusted\"") != std::string::npos;
}

bool EnvironmentService::writeProjectTrust(const std::filesystem::path& path) const {
    std::filesystem::path config_path;
    if (const char* user_profile = std::getenv("USERPROFILE")) {
        config_path = std::filesystem::path(user_profile) / ".codex" / "config.toml";
    } else if (const char* home = std::getenv("HOME")) {
        config_path = std::filesystem::path(home) / ".codex" / "config.toml";
    } else {
        return false;
    }
    std::filesystem::create_directories(config_path.parent_path());

    std::vector<std::string> lines;
    {
        std::ifstream in(config_path);
        std::string line;
        while (std::getline(in, line)) {
            lines.push_back(line);
        }
    }

    std::wstring full = std::filesystem::absolute(path).wstring();
    std::replace(full.begin(), full.end(), L'/', L'\\');
    if (!startsWithWide(full, L"\\\\?\\")) {
        full = L"\\\\?\\" + full;
    }
    const std::string header = "[projects.'" + wideToUtf8Local(full) + "']";

    bool found_section = false;
    bool wrote_trust = false;
    for (size_t i = 0; i < lines.size(); ++i) {
        if (trimCopy(lines[i]) == header) {
            found_section = true;
            for (size_t j = i + 1; j < lines.size(); ++j) {
                const std::string trimmed = trimCopy(lines[j]);
                if (!trimmed.empty() && trimmed.front() == '[') {
                    lines.insert(lines.begin() + static_cast<std::ptrdiff_t>(j),
                                 "trust_level = \"trusted\"");
                    wrote_trust = true;
                    break;
                }
                if (startsWith(trimmed, "trust_level")) {
                    lines[j] = "trust_level = \"trusted\"";
                    wrote_trust = true;
                    break;
                }
            }
            if (!wrote_trust) {
                lines.push_back("trust_level = \"trusted\"");
                wrote_trust = true;
            }
            break;
        }
    }

    if (!found_section) {
        if (!lines.empty() && !lines.back().empty()) {
            lines.push_back("");
        }
        lines.push_back(header);
        lines.push_back("trust_level = \"trusted\"");
    }

    std::ofstream out(config_path, std::ios::binary | std::ios::trunc);
    if (!out) {
        return false;
    }
    for (const auto& line : lines) {
        out << line << "\n";
    }
    return true;
}

std::filesystem::path EnvironmentService::resolveRepoRoot() const {
    const auto search_from = [](std::filesystem::path start) -> std::filesystem::path {
        for (std::filesystem::path probe = std::move(start); !probe.empty();
             probe = probe.parent_path()) {
            if (std::filesystem::exists(probe / "src" / "mcp" / "codex_bridge_server.py") &&
                std::filesystem::exists(probe / "src" / "team_app" / "project_scanner.py")) {
                return probe;
            }
            if (probe == probe.root_path()) {
                break;
            }
        }
        return {};
    };

    if (std::filesystem::path current = search_from(std::filesystem::current_path());
        !current.empty()) {
        return current;
    }

    std::wstring module_path(MAX_PATH, L'\0');
    DWORD len =
        GetModuleFileNameW(nullptr, module_path.data(), static_cast<DWORD>(module_path.size()));
    while (len != 0 && len >= module_path.size()) {
        module_path.resize(module_path.size() * 2, L'\0');
        len = GetModuleFileNameW(nullptr,
                                 module_path.data(),
                                 static_cast<DWORD>(module_path.size()));
    }
    if (len != 0) {
        module_path.resize(len);
        if (std::filesystem::path module_root =
                search_from(std::filesystem::path(module_path).parent_path());
            !module_root.empty()) {
            return module_root;
        }
    }
    return {};
}

} // namespace team_app
