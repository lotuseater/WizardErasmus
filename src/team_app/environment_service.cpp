#include "environment_service.h"

#include <algorithm>
#include <array>
#include <cctype>
#include <fstream>
#include <map>
#include <mutex>
#include <sstream>

#include "launch_profile_utils.h"
#include <nlohmann/json.hpp>

#include "platform_utils.h"
#include "team_types.h"

#ifdef _WIN32
#include <windows.h>
#endif

using json = nlohmann::json;

namespace team_app {

namespace {

std::mutex& projectTrustFlowMutex() {
    static std::mutex mutex;
    return mutex;
}

std::mutex& codexConfigMutationMutex() {
    static std::mutex mutex;
    return mutex;
}

class ScopedCodexConfigMutationLock {
public:
    ScopedCodexConfigMutationLock()
        : local_lock_(codexConfigMutationMutex()) {
#ifdef _WIN32
        mutex_handle_ = ::CreateMutexW(nullptr, FALSE, L"Local\\WizardErasmusCodexConfigMutationLock");
        if (mutex_handle_ != nullptr) {
            ::WaitForSingleObject(mutex_handle_, INFINITE);
        }
#endif
    }

    ~ScopedCodexConfigMutationLock() {
#ifdef _WIN32
        if (mutex_handle_ != nullptr) {
            ::ReleaseMutex(mutex_handle_);
            ::CloseHandle(mutex_handle_);
        }
#endif
    }

    ScopedCodexConfigMutationLock(const ScopedCodexConfigMutationLock&) = delete;
    ScopedCodexConfigMutationLock& operator=(const ScopedCodexConfigMutationLock&) = delete;

private:
    std::lock_guard<std::mutex> local_lock_;
#ifdef _WIN32
    HANDLE mutex_handle_ = nullptr;
#endif
};

bool isExecPresetLocal(LaunchPreset preset) {
    return preset == LaunchPreset::ClaudeCode || preset == LaunchPreset::Codex;
}

struct ConfigSection {
    std::string header;
    std::vector<std::string> body;
    std::optional<std::string> project_key;
};

bool headerMatchesManagedMcpSection(std::string_view header, std::string_view mcp_name) {
    const std::string trimmed = trimCopy(std::string(header));
    if (trimmed.empty() || mcp_name.empty()) {
        return false;
    }
    const std::string prefix = "[mcp_servers." + std::string(mcp_name);
    return trimmed == prefix + "]" || trimmed == prefix + ".env]";
}

std::string wizardBridgeBinaryName() {
#ifdef _WIN32
    return "wizard_erasmus.exe";
#else
    return "wizard_erasmus";
#endif
}

bool validateWizardBridgeBinaryCandidate(const std::filesystem::path& candidate,
                                         std::string* detail) {
    std::error_code ec;
    if (candidate.empty() || !std::filesystem::exists(candidate, ec) ||
        std::filesystem::is_directory(candidate, ec)) {
        if (detail) {
            *detail = "missing bridge binary candidate: " + candidate.string();
        }
        return false;
    }
#ifdef _WIN32
    const std::string extension = toLowerCopy(candidate.extension().string());
    if (extension == ".exe") {
        std::ifstream input(candidate, std::ios::binary);
        std::array<unsigned char, 64> dos_header{};
        input.read(reinterpret_cast<char*>(dos_header.data()),
                   static_cast<std::streamsize>(dos_header.size()));
        if (!input || dos_header[0] != 'M' || dos_header[1] != 'Z') {
            if (detail) {
                *detail = "invalid_pe_header: missing DOS header in " + candidate.string();
            }
            return false;
        }

        const std::uint32_t pe_offset =
            static_cast<std::uint32_t>(dos_header[0x3C]) |
            (static_cast<std::uint32_t>(dos_header[0x3D]) << 8) |
            (static_cast<std::uint32_t>(dos_header[0x3E]) << 16) |
            (static_cast<std::uint32_t>(dos_header[0x3F]) << 24);
        input.clear();
        input.seekg(static_cast<std::streamoff>(pe_offset), std::ios::beg);
        std::array<unsigned char, 4> pe_signature{};
        input.read(reinterpret_cast<char*>(pe_signature.data()),
                   static_cast<std::streamsize>(pe_signature.size()));
        if (!input || pe_signature[0] != 'P' || pe_signature[1] != 'E' ||
            pe_signature[2] != 0 || pe_signature[3] != 0) {
            if (detail) {
                *detail = "invalid_pe_header: missing PE signature in " + candidate.string();
            }
            return false;
        }
    }
#endif
    return true;
}

std::vector<std::filesystem::path> wizardBridgeBinaryCandidates(const std::filesystem::path& repo_root) {
    std::vector<std::filesystem::path> candidates;
    if (const char* env = std::getenv("WIZARD_TEAM_APP_BRIDGE_BINARY")) {
        std::string value = trimCopy(std::string(env));
        if (!value.empty()) {
            candidates.emplace_back(std::filesystem::u8path(value));
        }
    }
    if (!repo_root.empty()) {
#ifdef _WIN32
        candidates.push_back(repo_root / "build" / wizardBridgeBinaryName());
        candidates.push_back(repo_root / "build-host" / wizardBridgeBinaryName());
#else
        candidates.push_back(repo_root / "build-host" / wizardBridgeBinaryName());
        candidates.push_back(repo_root / "build" / wizardBridgeBinaryName());
        candidates.push_back(repo_root / "build-mac" / wizardBridgeBinaryName());
#endif
        return candidates;
    }
    if (std::filesystem::path executable = currentExecutablePathPortable(); !executable.empty()) {
        for (std::filesystem::path probe = executable.parent_path(); !probe.empty();
             probe = probe.parent_path()) {
            candidates.push_back(probe / wizardBridgeBinaryName());
            if (probe == probe.root_path()) {
                break;
            }
        }
    }
    return candidates;
}

std::filesystem::path resolveWizardBridgeBinary(const std::filesystem::path& repo_root,
                                                std::string* detail = nullptr) {
    std::string first_problem;
    for (const auto& candidate : wizardBridgeBinaryCandidates(repo_root)) {
        std::string candidate_detail;
        if (validateWizardBridgeBinaryCandidate(candidate, &candidate_detail)) {
            return candidate;
        }
        if (first_problem.empty() && !candidate_detail.empty()) {
            first_problem = candidate_detail;
        }
    }
    if (detail) {
        *detail = first_problem;
    }
    return {};
}

std::string normalizedPathKey(const std::filesystem::path& path) {
    return normalizedPathKeyPortable(path);
}

std::filesystem::path normalizedPortablePathForLocalState(const std::filesystem::path& path) {
    if (path.empty()) {
        return {};
    }
    std::error_code ec;
    std::filesystem::path normalized = std::filesystem::weakly_canonical(path, ec);
    if (ec) {
        ec.clear();
        normalized = std::filesystem::absolute(path, ec);
        if (ec) {
            normalized = path.lexically_normal();
        }
    }
    return normalized;
}

constexpr std::string_view kFallbackSafeFilteredCodexTools =
    "kb_status,search_symbols,smart_context,recall_lessons,get_project_notes,"
    "recall_procedure,cognitive_pulse,prepare_context,error_diagnosis,tool_usage_stats,"
    "project_detect,codex_history_report,memory_hygiene_report,cache_hotspots,cache_stats,"
    "first_moves_predict,first_moves_logic_advice,first_moves_stats";

std::string safeFilteredCodexToolsCsv(const std::filesystem::path& repo_root) {
    if (repo_root.empty()) {
        return std::string(kFallbackSafeFilteredCodexTools);
    }

    const std::filesystem::path ladder_path =
        repo_root / "config" / "tool_rollout" / "ladder.json";
    std::ifstream input(ladder_path, std::ios::binary);
    if (!input.good()) {
        return std::string(kFallbackSafeFilteredCodexTools);
    }

    try {
        json payload = json::parse(input, nullptr, false);
        if (!payload.is_object()) {
            return std::string(kFallbackSafeFilteredCodexTools);
        }
        const auto it = payload.find("safe_filtered_default_tools");
        if (it == payload.end() || !it->is_array()) {
            return std::string(kFallbackSafeFilteredCodexTools);
        }

        std::vector<std::string> tools;
        for (const auto& item : *it) {
            if (!item.is_string()) {
                continue;
            }
            std::string value = trimCopy(item.get<std::string>());
            if (!value.empty()) {
                tools.push_back(std::move(value));
            }
        }
        if (tools.empty()) {
            return std::string(kFallbackSafeFilteredCodexTools);
        }

        std::ostringstream joined;
        for (size_t i = 0; i < tools.size(); ++i) {
            if (i > 0) {
                joined << ',';
            }
            joined << tools[i];
        }
        return joined.str();
    } catch (...) {
        return std::string(kFallbackSafeFilteredCodexTools);
    }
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

std::vector<std::filesystem::path> rolloutWorkspaceRoots(const std::filesystem::path& repo_root,
                                                         const std::string& target_project_path) {
    std::vector<std::filesystem::path> roots;
    auto add_root = [&](std::filesystem::path root) {
        if (root.empty()) {
            return;
        }
        std::error_code ec;
        root = std::filesystem::weakly_canonical(root, ec);
        if (ec) {
            ec.clear();
            root = root.lexically_normal();
        }
        const std::string key = normalizedPathKey(root);
        for (const auto& existing : roots) {
            if (normalizedPathKey(existing) == key) {
                return;
            }
        }
        roots.push_back(std::move(root));
    };

    add_root(repo_root);
    if (!target_project_path.empty()) {
        add_root(std::filesystem::u8path(target_project_path));
    }
    return roots;
}

std::string yamlListBlock(const char* key, const std::vector<std::filesystem::path>& values) {
    std::ostringstream out;
    if (values.empty()) {
        out << key << ": []\n";
        return out.str();
    }
    out << key << ":\n";
    for (const auto& value : values) {
        out << "  - " << json(value.string()).dump() << '\n';
    }
    return out.str();
}

std::string teamAppRolloutConfigText(const std::vector<std::filesystem::path>& workspace_roots,
                                     const std::filesystem::path& repo_root,
                                     const std::filesystem::path& audit_path) {
    std::ostringstream out;
    out << "# Generated safe rollout config for Team App managed Wizard Codex bridge.\n"
        << "# Keep the workspace list tight and machine-local.\n\n"
        << yamlListBlock("workspaces", workspace_roots)
        << "audit:\n"
        << "  path: " << json(audit_path.string()).dump() << "\n"
        << "dab:\n"
        << "  python: \"python\"\n"
        << "  script: " << json((repo_root / "src" / "automation" / "python" / "dab.py").string()).dump()
        << "\n";
    return out.str();
}

bool writeTextIfChanged(const std::filesystem::path& path,
                        const std::string& content,
                        bool* changed) {
    if (changed != nullptr) {
        *changed = false;
    }
    std::error_code ec;
    std::filesystem::create_directories(path.parent_path(), ec);
    if (ec) {
        return false;
    }

    std::ifstream in(path, std::ios::binary);
    if (in) {
        const std::string existing((std::istreambuf_iterator<char>(in)),
                                   std::istreambuf_iterator<char>());
        if (existing == content) {
            return true;
        }
    }

    std::ofstream out(path, std::ios::binary | std::ios::trunc);
    if (!out.good()) {
        return false;
    }
    out << content;
    if (!out.good()) {
        return false;
    }
    if (changed != nullptr) {
        *changed = true;
    }
    return true;
}

std::filesystem::path teamAppRolloutConfigPath() {
    if (const std::filesystem::path config_path = codexConfigPathPortable(); !config_path.empty()) {
        return config_path.parent_path() / "wizard-team-app-rollout.yaml";
    }
    return {};
}

bool isTomlSectionHeader(std::string_view line) {
    const std::string trimmed = trimCopy(std::string(line));
    return trimmed.size() >= 2 && trimmed.front() == '[' && trimmed.back() == ']';
}

std::string unescapeTomlBasicString(std::string value) {
    std::string out;
    out.reserve(value.size());
    bool escaping = false;
    for (char ch : value) {
        if (escaping) {
            switch (ch) {
            case '\\':
            case '"':
                out.push_back(ch);
                break;
            case 'n':
                out.push_back('\n');
                break;
            case 'r':
                out.push_back('\r');
                break;
            case 't':
                out.push_back('\t');
                break;
            default:
                out.push_back(ch);
                break;
            }
            escaping = false;
            continue;
        }
        if (ch == '\\') {
            escaping = true;
            continue;
        }
        out.push_back(ch);
    }
    if (escaping) {
        out.push_back('\\');
    }
    return out;
}

std::optional<std::string> parseProjectSectionKey(std::string_view line) {
    const std::string trimmed = trimCopy(std::string(line));
    constexpr std::string_view kPrefix = "[projects.";
    if (!trimmed.starts_with(kPrefix) || trimmed.size() <= kPrefix.size() + 2 ||
        trimmed.back() != ']') {
        return std::nullopt;
    }
    const char quote = trimmed[kPrefix.size()];
    if (quote != '\'' && quote != '"') {
        return std::nullopt;
    }
    const std::size_t close = trimmed.rfind(quote);
    if (close == std::string::npos || close <= kPrefix.size() || close + 2 != trimmed.size()) {
        return std::nullopt;
    }
    std::string raw_path =
        trimmed.substr(kPrefix.size() + 1, close - (kPrefix.size() + 1));
    if (quote == '"') {
        raw_path = unescapeTomlBasicString(std::move(raw_path));
    }
    return normalizedPathKey(std::filesystem::path(raw_path));
}

std::filesystem::path trustedProjectsRegistryPath() {
    const std::filesystem::path runs_root = defaultRunArtifactRootPortable();
    if (!runs_root.empty()) {
        return runs_root.parent_path() / "trusted_projects.json";
    }
    return {};
}

json loadTrustedProjectsRegistry() {
    const std::filesystem::path path = trustedProjectsRegistryPath();
    std::ifstream input(path, std::ios::binary);
    if (!input) {
        return json::array();
    }
    try {
        json payload = json::parse(
            std::string((std::istreambuf_iterator<char>(input)), std::istreambuf_iterator<char>()));
        if (payload.is_array()) {
            return payload;
        }
    } catch (...) {
    }
    return json::array();
}

bool writeTrustedProjectsRegistry(const json& payload) {
    const std::filesystem::path path = trustedProjectsRegistryPath();
    if (path.empty()) {
        return false;
    }
    std::error_code ec;
    std::filesystem::create_directories(path.parent_path(), ec);
    if (ec) {
        return false;
    }
    std::ofstream output(path, std::ios::binary | std::ios::trunc);
    if (!output) {
        return false;
    }
    output << payload.dump(2);
    return output.good();
}

bool localTrustedProjectRegistryContains(const std::filesystem::path& path) {
    const std::string target_key = normalizedPathKey(path);
    if (target_key.empty()) {
        return false;
    }
    const json payload = loadTrustedProjectsRegistry();
    if (!payload.is_array()) {
        return false;
    }
    for (const auto& item : payload) {
        if (!item.is_string()) {
            continue;
        }
        if (normalizedPathKey(std::filesystem::u8path(item.get<std::string>())) == target_key) {
            return true;
        }
    }
    return false;
}

bool recordTrustedProjectLocally(const std::filesystem::path& path) {
    const std::string target_key = normalizedPathKey(path);
    if (target_key.empty()) {
        return false;
    }
    json payload = loadTrustedProjectsRegistry();
    if (!payload.is_array()) {
        payload = json::array();
    }
    for (const auto& item : payload) {
        if (!item.is_string()) {
            continue;
        }
        if (normalizedPathKey(std::filesystem::u8path(item.get<std::string>())) == target_key) {
            return true;
        }
    }
    payload.push_back(normalizedPortablePathForLocalState(path).string());
    return writeTrustedProjectsRegistry(payload);
}

std::optional<std::string> parseTomlStringAssignment(std::string_view line,
                                                     std::string_view key) {
    const std::string trimmed = trimCopy(std::string(line));
    if (!startsWith(trimmed, std::string(key))) {
        return std::nullopt;
    }
    const std::size_t equals = trimmed.find('=');
    if (equals == std::string::npos) {
        return std::nullopt;
    }

    std::string value = trimCopy(trimmed.substr(equals + 1));
    const std::size_t comment = value.find('#');
    if (comment != std::string::npos) {
        value = trimCopy(value.substr(0, comment));
    }
    if (value.size() < 2) {
        return std::nullopt;
    }

    const char quote = value.front();
    if ((quote != '"' && quote != '\'') || value.back() != quote) {
        return std::nullopt;
    }

    value = value.substr(1, value.size() - 2);
    if (quote == '"') {
        value = unescapeTomlBasicString(std::move(value));
    }
    return value;
}

std::vector<std::string> readConfigLines(const std::filesystem::path& config_path) {
    std::vector<std::string> lines;
    std::ifstream in(config_path);
    std::string line;
    while (std::getline(in, line)) {
        lines.push_back(line);
    }
    return lines;
}

std::vector<ConfigSection> splitConfigSections(const std::vector<std::string>& lines) {
    std::vector<ConfigSection> sections;
    ConfigSection current;
    bool have_current = false;
    for (const auto& line : lines) {
        if (isTomlSectionHeader(line)) {
            if (have_current || !current.body.empty() || !current.header.empty()) {
                current.project_key = parseProjectSectionKey(current.header);
                sections.push_back(std::move(current));
                current = ConfigSection{};
            }
            current.header = line;
            have_current = true;
            continue;
        }
        current.body.push_back(line);
    }
    if (have_current || !current.body.empty() || !current.header.empty()) {
        current.project_key = parseProjectSectionKey(current.header);
        sections.push_back(std::move(current));
    }
    return sections;
}

std::vector<std::string> flattenConfigSections(const std::vector<ConfigSection>& sections) {
    std::vector<std::string> lines;
    for (const auto& section : sections) {
        if (!section.header.empty()) {
            lines.push_back(section.header);
        }
        lines.insert(lines.end(), section.body.begin(), section.body.end());
    }
    return lines;
}

bool sectionHasTrustedTrustLevel(const ConfigSection& section) {
    for (const auto& line : section.body) {
        const auto value = parseTomlStringAssignment(line, "trust_level");
        if (value.has_value() && *value == "trusted") {
            return true;
        }
    }
    return false;
}

void ensureSectionTrustedTrustLevel(ConfigSection& section) {
    for (auto& line : section.body) {
        const std::string trimmed = trimCopy(line);
        if (startsWith(trimmed, "trust_level")) {
            line = "trust_level = \"trusted\"";
            return;
        }
    }
    section.body.push_back("trust_level = \"trusted\"");
}

bool normalizeTrustedProjectSections(std::vector<ConfigSection>& sections) {
    std::map<std::string, std::size_t> first_section_by_key;
    std::vector<ConfigSection> normalized;
    normalized.reserve(sections.size());
    bool changed = false;

    for (auto& section : sections) {
        if (!section.project_key.has_value()) {
            normalized.push_back(std::move(section));
            continue;
        }

        const std::string& key = *section.project_key;
        if (auto it = first_section_by_key.find(key); it != first_section_by_key.end()) {
            changed = true;
            if (sectionHasTrustedTrustLevel(section)) {
                ensureSectionTrustedTrustLevel(normalized[it->second]);
            }
            continue;
        }

        first_section_by_key[key] = normalized.size();
        normalized.push_back(std::move(section));
    }

    if (changed) {
        sections = std::move(normalized);
    }
    return changed;
}

bool writeConfigSections(const std::filesystem::path& config_path,
                         const std::vector<ConfigSection>& sections) {
    std::ofstream out(config_path, std::ios::binary | std::ios::trunc);
    if (!out) {
        return false;
    }
    for (const auto& line : flattenConfigSections(sections)) {
        out << line << "\n";
    }
    return true;
}

bool restorePreservedConfigSections(const std::filesystem::path& config_path,
                                    const std::vector<ConfigSection>& preserved_sections,
                                    std::string_view managed_mcp_name) {
    if (config_path.empty() || preserved_sections.empty()) {
        return true;
    }

    std::vector<ConfigSection> current = splitConfigSections(readConfigLines(config_path));
    bool changed = false;
    for (const auto& preserved : preserved_sections) {
        if (preserved.header.empty() ||
            headerMatchesManagedMcpSection(preserved.header, managed_mcp_name)) {
            continue;
        }

        const bool exists = std::any_of(current.begin(), current.end(), [&](const ConfigSection& section) {
            return trimCopy(section.header) == trimCopy(preserved.header);
        });
        if (exists) {
            continue;
        }
        current.push_back(preserved);
        changed = true;
    }

    if (!changed) {
        return true;
    }
    return writeConfigSections(config_path, current);
}

bool repairDuplicateTrustedProjectEntries(const std::filesystem::path& config_path,
                                          bool* changed = nullptr) {
    if (changed) {
        *changed = false;
    }
    if (config_path.empty()) {
        return true;
    }
    std::ifstream probe(config_path);
    if (!probe) {
        return true;
    }
    std::vector<ConfigSection> sections = splitConfigSections(readConfigLines(config_path));
    const bool normalized = normalizeTrustedProjectSections(sections);
    if (!normalized) {
        return true;
    }
    if (!writeConfigSections(config_path, sections)) {
        return false;
    }
    if (changed) {
        *changed = true;
    }
    return true;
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
        if (!claudeCliAvailablePortable()) {
            wf.mcp_status = "missing_claude";
            wf.mcp_detail =
                "Claude Code CLI was not found in PATH and no override command resolved to claude.";
            return result;
        }
    } else if (!codexCliAvailablePortable()) {
        wf.mcp_status = "missing_codex";
        wf.mcp_detail =
            "Codex CLI was not found in PATH and no override command resolved to codex.";
        return result;
    }
    if (!ensureCodexMcpServer(wf, profile, target_project_path)) {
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
                                              const LaunchProfile& profile,
                                              const std::string& target_project_path) const {
    ScopedCodexConfigMutationLock config_lock;
    if (wf.codex_mcp_ready) {
        return true;
    }
    wf.mcp_detail.clear();
    const bool use_claude =
        isExecPresetLocal(profile.preset) && profile.preset == LaunchPreset::ClaudeCode;
    const bool safe_filtered =
        !use_claude && profile.preset == LaunchPreset::Codex &&
        profile.wizard_bridge_mode == WizardBridgeMode::SafeFiltered;
    const std::string codex_cli =
        use_claude ? resolveClaudeCliPathPortable() : resolveCodexCliPathPortable();
    const std::string mcp_name = use_claude ? "wizard-claude" : "wizard-codex";
    const std::string env_key = use_claude ? "WIZARD_CLAUDE_BINARY" : "WIZARD_CODEX_BINARY";
    if (codex_cli.empty()) {
        wf.mcp_status = use_claude ? "missing_claude" : "missing_codex";
        wf.mcp_detail = use_claude ? "resolveClaudeCliPathPortable returned an empty path."
                                   : "resolveCodexCliPathPortable returned an empty path.";
        return false;
    }

    bool repaired_project_entries = false;
    const std::filesystem::path config_path = codexConfigPathPortable();
    const std::vector<ConfigSection> preserved_config_sections =
        splitConfigSections(readConfigLines(config_path));
    if (!repairDuplicateTrustedProjectEntries(config_path, &repaired_project_entries)) {
        wf.mcp_status = "config_repair_failed";
        wf.mcp_detail =
            "Team App could not repair duplicate trusted-project entries in " + config_path.string();
        return false;
    }

    const std::filesystem::path repo_root = resolveRepoRoot();
    const std::filesystem::path bridge_script =
        repo_root / "src" / "mcp" / "codex_bridge_server.py";
    const std::filesystem::path rollout_config_path =
        safe_filtered ? teamAppRolloutConfigPath() : std::filesystem::path{};
    const std::string safe_filtered_tools_csv =
        safe_filtered ? safeFilteredCodexToolsCsv(repo_root) : std::string{};

    if (repo_root.empty() || !std::filesystem::exists(bridge_script)) {
        wf.mcp_status = "missing_bridge";
        wf.mcp_detail =
            "Could not find a usable Wizard bridge binary or src/mcp/codex_bridge_server.py from the Team App repo root.";
        return false;
    }

    std::string bridge_probe_detail;
    std::filesystem::path bridge_binary = resolveWizardBridgeBinary(repo_root, &bridge_probe_detail);
    if (bridge_binary.empty()) {
        const CommandResult rebuild = delegate_.runCommand(
            {"cmake", "--build", "build", "--target", "wizard_erasmus"},
            repo_root.string(),
            180000);
        if (!rebuild.success) {
            wf.mcp_status = "bridge_rebuild_failed";
            wf.mcp_detail = describeCommandResult("cmake --build build --target wizard_erasmus", rebuild);
            if (!bridge_probe_detail.empty()) {
                wf.mcp_detail += " | bridge_probe=" + bridge_probe_detail;
            }
            return false;
        }

        bridge_binary = resolveWizardBridgeBinary(repo_root, &bridge_probe_detail);
        if (bridge_binary.empty()) {
            wf.mcp_status = "bridge_rebuild_failed";
            wf.mcp_detail = bridge_probe_detail.empty()
                ? "Wizard bridge rebuild succeeded but no valid bridge binary was found."
                : "Wizard bridge rebuild succeeded but the bridge binary is still invalid: " +
                      bridge_probe_detail;
            return false;
        }
        wf.mcp_detail = "Wizard bridge binary rebuilt automatically.";
    }

    bool rollout_config_changed = false;
    if (safe_filtered) {
        if (rollout_config_path.empty()) {
            wf.mcp_status = "config_write_failed";
            wf.mcp_detail =
                "Could not resolve the Team App Wizard rollout config path under the Codex config directory.";
            return false;
        }
        const std::vector<std::filesystem::path> workspace_roots =
            rolloutWorkspaceRoots(repo_root, target_project_path);
        const std::string config_text = teamAppRolloutConfigText(
            workspace_roots,
            repo_root,
            rollout_config_path.parent_path() / "wizard-team-app-rollout.audit.log");
        if (!writeTextIfChanged(rollout_config_path, config_text, &rollout_config_changed)) {
            wf.mcp_status = "config_write_failed";
            wf.mcp_detail =
                "Team App could not write the safe Wizard rollout config at " + rollout_config_path.string();
            return false;
        }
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
            const json& env = transport["env"];
            if (normalizedPathKey(std::filesystem::u8path(env.value(env_key, std::string{}))) !=
                normalizedPathKey(bridge_binary)) {
                return false;
            }
            if (safe_filtered) {
                if (trimCopy(env.value("WIZARD_CODEX_ALLOWED_TOOLS", std::string{})) !=
                    safe_filtered_tools_csv) {
                    return false;
                }
                return normalizedPathKey(
                           std::filesystem::u8path(env.value("WIZARD_CODEX_CONFIG", std::string{}))) ==
                       normalizedPathKey(rollout_config_path);
            }
            return !env.contains("WIZARD_CODEX_ALLOWED_TOOLS") &&
                   !env.contains("WIZARD_CODEX_CONFIG");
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
        if (matches && !rollout_config_changed) {
            needs_update = false;
            wf.mcp_detail = repaired_project_entries
                                ? "Repaired duplicate trusted-project entries; " + mcp_name +
                                      (safe_filtered ? " safe MCP bridge verified" : " MCP bridge verified")
                                : mcp_name + (safe_filtered ? " safe MCP bridge verified"
                                                            : " MCP bridge verified");
        } else {
            const CommandResult remove = delegate_.runCommand(
                std::vector<std::string>{codex_cli, "mcp", "remove", mcp_name},
                repo_root.string(),
                15000);
            if (!remove.success) {
                (void)restorePreservedConfigSections(config_path, preserved_config_sections, mcp_name);
                wf.mcp_status = remove.timed_out ? "repair_timeout" : "repair_failed";
                wf.mcp_detail = describeCommandResult("mcp remove " + mcp_name, remove);
                return false;
            }
            if (!restorePreservedConfigSections(config_path, preserved_config_sections, mcp_name)) {
                wf.mcp_status = "config_write_failed";
                wf.mcp_detail =
                    "Team App could not restore unrelated Codex config sections after removing " +
                    mcp_name + ".";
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
                        mcp_name,
                        "-e",
                        env_key + "=" + bridge_binary.string(),
                        "--",
                        "python",
                        bridge_script.string()};
        } else {
            add_args = {codex_cli,
                        "mcp",
                        "add",
                        mcp_name,
                        "--env",
                        env_key + "=" + bridge_binary.string()};
            if (safe_filtered) {
                add_args.insert(add_args.end(),
                                {"--env",
                                 "WIZARD_CODEX_ALLOWED_TOOLS=" + safe_filtered_tools_csv,
                                 "--env",
                                 "WIZARD_CODEX_CONFIG=" + rollout_config_path.string()});
            }
            add_args.insert(add_args.end(),
                            {"--",
                             "python",
                             bridge_script.string()});
        }
        const CommandResult add = delegate_.runCommand(add_args, repo_root.string(), 20000);
        if (!add.success) {
            (void)restorePreservedConfigSections(config_path, preserved_config_sections, mcp_name);
            wf.mcp_status = add.timed_out ? "add_timeout" : "add_failed";
            wf.mcp_detail = describeCommandResult("mcp add " + mcp_name, add);
            return false;
        }
        if (!restorePreservedConfigSections(config_path, preserved_config_sections, mcp_name)) {
            wf.mcp_status = "config_write_failed";
            wf.mcp_detail =
                "Team App could not restore unrelated Codex config sections after installing " +
                mcp_name + ".";
            return false;
        }
        wf.mcp_detail = wf.mcp_status == "repaired"
                            ? mcp_name + (safe_filtered ? " safe MCP bridge repaired"
                                                        : " MCP bridge repaired")
                            : mcp_name + (safe_filtered ? " safe MCP bridge installed"
                                                        : " MCP bridge installed");
        if (repaired_project_entries) {
            wf.mcp_detail = "Repaired duplicate trusted-project entries; " + wf.mcp_detail;
        }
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
    std::lock_guard<std::mutex> lock(projectTrustFlowMutex());
    ScopedCodexConfigMutationLock config_lock;
    TrustOutcome outcome;
    const auto same_project_path = [&](const std::filesystem::path& path) {
        if (target_project_path.empty()) {
            return false;
        }
        return normalizedPathKey(path) ==
               normalizedPathKey(std::filesystem::u8path(target_project_path));
    };

    const std::filesystem::path path =
        cwd.empty() ? std::filesystem::current_path() : std::filesystem::absolute(cwd);
    if (isProjectTrusted(path)) {
        (void)recordTrustedProjectLocally(path);
        wf.trust_status = "trusted";
        wf.pending_trust_project.clear();
        outcome.ok = true;
        return outcome;
    }

    if (localTrustedProjectRegistryContains(path)) {
        if (writeProjectTrust(path)) {
            wf.trust_status = "trusted";
            wf.pending_trust_project.clear();
            outcome.ok = true;
            return outcome;
        }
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
        (void)recordTrustedProjectLocally(path);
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

    (void)recordTrustedProjectLocally(path);
    mark_approved();
    return outcome;
}

void EnvironmentService::reconcileProjectTrustState(TeamWorkflowState& wf) const {
    std::filesystem::path candidate;
    if (!trimCopy(wf.pending_trust_project).empty()) {
        candidate = std::filesystem::u8path(wf.pending_trust_project);
    } else if (!trimCopy(wf.target_project_path).empty()) {
        candidate = std::filesystem::u8path(wf.target_project_path);
    }
    if (candidate.empty()) {
        return;
    }

    if (isProjectTrusted(candidate)) {
        (void)recordTrustedProjectLocally(candidate);
    } else if (localTrustedProjectRegistryContains(candidate)) {
        if (!writeProjectTrust(candidate)) {
            return;
        }
    } else {
        return;
    }

    wf.trust_status = "trusted";
    wf.pending_trust_project.clear();
}

bool EnvironmentService::isProjectTrusted(const std::filesystem::path& path) const {
    const std::filesystem::path config_path = codexConfigPathPortable();
    if (config_path.empty()) {
        return false;
    }

    const std::string target_key = normalizedPathKey(path);
    std::ifstream probe(config_path);
    if (!probe) {
        return false;
    }

    for (const auto& section : splitConfigSections(readConfigLines(config_path))) {
        if (section.project_key == target_key && sectionHasTrustedTrustLevel(section)) {
            return true;
        }
    }
    return false;
}

bool EnvironmentService::writeProjectTrust(const std::filesystem::path& path) const {
    const std::filesystem::path config_path = codexConfigPathPortable();
    if (config_path.empty()) {
        return false;
    }
    std::filesystem::create_directories(config_path.parent_path());

    std::vector<ConfigSection> sections = splitConfigSections(readConfigLines(config_path));
    normalizeTrustedProjectSections(sections);
    const std::string target_key = normalizedPathKey(path);
    bool found_section = false;
    for (auto& section : sections) {
        if (section.project_key == target_key) {
            ensureSectionTrustedTrustLevel(section);
            found_section = true;
            break;
        }
    }

    if (!found_section) {
        if (!sections.empty()) {
            ConfigSection& last = sections.back();
            if ((!last.header.empty() || !last.body.empty()) &&
                (last.body.empty() || !last.body.back().empty())) {
                last.body.push_back("");
            }
        }
        sections.push_back(ConfigSection{
            .header = trustedProjectHeaderPortable(path),
            .body = {"trust_level = \"trusted\""},
            .project_key = target_key,
        });
    }

    if (!writeConfigSections(config_path, sections)) {
        return false;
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

    if (std::filesystem::path executable = currentExecutablePathPortable(); !executable.empty()) {
        if (std::filesystem::path module_root = search_from(executable.parent_path());
            !module_root.empty()) {
            return module_root;
        }
    }
    return {};
}

} // namespace team_app
