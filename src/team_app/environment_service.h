#pragma once

#include "command_result.h"
#include "launch_profile.h"
#include "team_workflow_state.h"

#include <filesystem>
#include <optional>
#include <string>
#include <vector>

namespace team_app {

class EnvironmentService {
public:
    struct TrustOutcome {
        bool ok = false;
        bool restart_project_scan_now = false;
    };

    struct EnvironmentCheckResult {
        bool ok = false;
        bool restart_project_scan_now = false;
    };

    class Delegate {
    public:
        virtual ~Delegate() = default;
        [[nodiscard]] virtual CommandResult runCommand(const std::vector<std::string>& command_args,
                                                       const std::string& cwd,
                                                       int timeout_ms) = 0;
        [[nodiscard]] virtual bool confirmProjectTrust(const std::wstring& message,
                                                       const std::wstring& title) = 0;
        [[nodiscard]] virtual std::wstring toWideText(const std::string& text) const = 0;
    };

    explicit EnvironmentService(Delegate& delegate)
        : delegate_(delegate) {}

    [[nodiscard]] EnvironmentCheckResult ensureCodexEnvironment(
        TeamWorkflowState& wf,
        const LaunchProfile& default_profile,
        const LaunchProfile& profile,
        const std::string& cwd,
        const std::string& cli_preset_label,
        bool headless_prompts,
        std::optional<bool>& automation_trust_decision,
        const std::string& target_project_path) const;

    [[nodiscard]] bool ensureCodexMcpServer(TeamWorkflowState& wf,
                                            const LaunchProfile& profile,
                                            const std::string& target_project_path) const;

    [[nodiscard]] TrustOutcome ensureProjectTrust(
        TeamWorkflowState& wf,
        const std::string& cwd,
        const std::string& cli_preset_label,
        bool headless_prompts,
        std::optional<bool>& automation_trust_decision,
        const std::string& target_project_path) const;

    void reconcileProjectTrustState(TeamWorkflowState& wf) const;

    [[nodiscard]] std::filesystem::path resolveRepoRoot() const;

private:
    [[nodiscard]] bool isProjectTrusted(const std::filesystem::path& path) const;
    [[nodiscard]] bool writeProjectTrust(const std::filesystem::path& path) const;

    Delegate& delegate_;
};

} // namespace team_app
