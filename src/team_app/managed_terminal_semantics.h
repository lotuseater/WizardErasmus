#pragma once

#include "team_workflow_delegate.h"

#include <map>
#include <nlohmann/json.hpp>

#include <sstream>
#include <string>
#include <vector>

namespace team_app {

struct TerminalControlAction {
    std::string actor;
    std::string mode;
    std::string text;
    std::string result;
    unsigned long long tick_ms = 0;
};

inline WorkflowDelegate::ManagedTerminalSnapshot managedTerminalSnapshotForAgent(
    const nlohmann::json& managed,
    const std::string& agent_id) {
    WorkflowDelegate::ManagedTerminalSnapshot snapshot;
    if (agent_id.empty() || !managed.is_array()) {
        return snapshot;
    }
    int best_score = -1;
    for (const auto& entry : managed) {
        if (!entry.is_object() || entry.value("agent_id", std::string{}) != agent_id) {
            continue;
        }
        int score = 0;
        if (entry.value("terminal_live", false)) {
            score += 4;
        }
        if (entry.value("terminal_writable", false)) {
            score += 4;
        }
        if (entry.value("runtime_status", std::string{}) == "running") {
            score += 2;
        }
        if (!entry.value("managed_session_id", std::string{}).empty()) {
            score += 1;
        }
        if (!entry.value("pwsh_pipe", std::string{}).empty()) {
            score += 2;
        }
        if (score < best_score) {
            continue;
        }
        best_score = score;
        snapshot.present = true;
        snapshot.managed_session_id = entry.value("managed_session_id", std::string{});
        snapshot.provider = entry.value("provider", std::string{});
        snapshot.semantic_state = entry.value("semantic_state", std::string{});
        snapshot.state = entry.value("state", std::string{});
        snapshot.last_text_source = entry.value("last_text_source", std::string{});
        snapshot.last_delivery_mode = entry.value("last_delivery_mode", std::string{});
        snapshot.last_no_focus_failure = entry.value("last_no_focus_failure", std::string{});
        snapshot.pwsh_pipe = entry.value("pwsh_pipe", std::string{});
        snapshot.driver_pwsh_pipe = entry.value("driver_pwsh_pipe", std::string{});
        snapshot.spawn_via = entry.value("spawn_via", std::string{});
        snapshot.terminal_display_host =
            entry.value("terminal_display_host", std::string{});
        snapshot.pwsh_exe = entry.value("pwsh_exe", std::string{});
        snapshot.wt_exe = entry.value("wt_exe", std::string{});
        snapshot.wt_window_target =
            entry.value("wt_window_target", std::string{});
        snapshot.wt_tab_title = entry.value("wt_tab_title", std::string{});
        snapshot.wt_tab_color = entry.value("wt_tab_color", std::string{});
        snapshot.powershell_analysis_cache_path =
            entry.value("powershell_analysis_cache_path", std::string{});
        snapshot.powershell_analysis_cache_source =
            entry.value("powershell_analysis_cache_source", std::string{});
        snapshot.analysis_cache_isolated =
            entry.value("analysis_cache_isolated", false);
        snapshot.terminal_live = entry.value("terminal_live", false);
        snapshot.terminal_writable = entry.value("terminal_writable", false);
        snapshot.terminal_control_mode =
            entry.value("terminal_control_mode", std::string{});
        snapshot.terminal_view_mode =
            entry.value("terminal_view_mode", std::string{});
    }
    return snapshot;
}

inline WorkflowDelegate::ManagedTerminalSnapshot mergeTerminalControlSnapshot(
    WorkflowDelegate::ManagedTerminalSnapshot snapshot,
    const std::string& provider,
    bool runtime_present,
    bool runtime_done,
    bool runtime_uses_exec_transport) {
    if (snapshot.present) {
        return snapshot;
    }

    snapshot.present = true;
    snapshot.provider = provider;
    snapshot.terminal_view_mode = "transcript_only";
    snapshot.terminal_control_mode = "none";
    snapshot.terminal_live = false;
    snapshot.terminal_writable = false;
    if (!runtime_present) {
        return snapshot;
    }

    snapshot.terminal_live = !runtime_done;
    snapshot.terminal_writable = !runtime_done;
    snapshot.terminal_view_mode = runtime_done ? "transcript_only" : "live_terminal";
    snapshot.terminal_control_mode = runtime_uses_exec_transport ? "queued_turn" : "stdin";
    return snapshot;
}

inline bool managedTerminalIsPromptBlocked(
    const WorkflowDelegate::ManagedTerminalSnapshot& snapshot) {
    return snapshot.present &&
           (snapshot.semantic_state == "trust_prompt" ||
            snapshot.semantic_state == "sandbox_setup" ||
            snapshot.semantic_state == "permissions_prompt" ||
            snapshot.semantic_state == "generic_question");
}

inline bool managedTerminalIsPlanMode(
    const WorkflowDelegate::ManagedTerminalSnapshot& snapshot) {
    return snapshot.present && snapshot.semantic_state == "plan_mode";
}

inline bool managedTerminalNeedsRecoveryAttention(
    const WorkflowDelegate::ManagedTerminalSnapshot& snapshot) {
    return managedTerminalIsPromptBlocked(snapshot) ||
           managedTerminalIsPlanMode(snapshot) ||
           (snapshot.present && !snapshot.last_no_focus_failure.empty());
}

inline bool managedTerminalTrustRecoveryEligible(
    const WorkflowDelegate::ManagedTerminalSnapshot& snapshot) {
    return snapshot.present && snapshot.semantic_state == "trust_prompt";
}

// Pick a soft-nudge prompt that matches the agent's stuck reason.
// Returns "go on" for the generic "stalled, just keep going" case, a plan-mode
// answer when Claude is parked in the "Implement this plan?" prompt, and the
// "think on your own" override for visible question/menu states. Other
// providers (Codex, unknown) fall through to "go on" so the existing behavior
// is preserved.
inline std::string chooseClaudeStuckNudge(
    const WorkflowDelegate::ManagedTerminalSnapshot& snapshot) {
    if (!snapshot.present || snapshot.provider != "claude") {
        return "go on";
    }
    if (snapshot.semantic_state == "plan_mode") {
        return "Yes, implement the plan as proposed.";
    }
    if (snapshot.semantic_state == "generic_question") {
        return "think on your own what is best in longer perspective and proceed";
    }
    return "go on";
}

inline std::string managedTerminalModeLabel(
    const WorkflowDelegate::ManagedTerminalSnapshot& snapshot) {
    if (snapshot.terminal_control_mode == "wizard_pwsh_pipe") {
        return "PowerShell pipe";
    }
    if (snapshot.terminal_control_mode == "stdin") {
        return "Live terminal";
    }
    if (snapshot.terminal_control_mode == "queued_turn") {
        return "Queued turn control";
    }
    if (snapshot.terminal_view_mode == "transcript_only" || !snapshot.terminal_writable) {
        return "Transcript only";
    }
    if (snapshot.terminal_live) {
        return "Live terminal";
    }
    return {};
}

inline std::string managedTerminalReasonText(
    const WorkflowDelegate::ManagedTerminalSnapshot& snapshot) {
    const std::string provider = snapshot.provider.empty() ? "agent" : snapshot.provider;
    const std::string provider_label =
        provider == "codex" ? "Codex" : (provider == "claude" ? "Claude" : provider);
    if (snapshot.semantic_state == "trust_prompt") {
        return "waiting at " + provider_label + " trust prompt";
    }
    if (snapshot.semantic_state == "sandbox_setup") {
        return "waiting at " + provider_label + " sandbox setup prompt";
    }
    if (snapshot.semantic_state == "permissions_prompt") {
        return "waiting at " + provider_label + " permissions prompt";
    }
    if (snapshot.semantic_state == "generic_question") {
        return "awaiting " + provider_label + " terminal question/approval";
    }
    if (snapshot.semantic_state == "plan_mode") {
        return "stuck in " + provider_label + " plan mode";
    }
    return {};
}

inline nlohmann::json managedTerminalJson(
    const WorkflowDelegate::ManagedTerminalSnapshot& snapshot) {
    return nlohmann::json{
        {"present", snapshot.present},
        {"managed_session_id", snapshot.managed_session_id},
        {"provider", snapshot.provider},
        {"semantic_state", snapshot.semantic_state},
        {"state", snapshot.state},
        {"last_text_source", snapshot.last_text_source},
        {"last_delivery_mode", snapshot.last_delivery_mode},
        {"last_no_focus_failure", snapshot.last_no_focus_failure},
        {"pwsh_pipe", snapshot.pwsh_pipe},
        {"driver_pwsh_pipe", snapshot.driver_pwsh_pipe},
        {"spawn_via", snapshot.spawn_via},
        {"terminal_display_host", snapshot.terminal_display_host},
        {"pwsh_exe", snapshot.pwsh_exe},
        {"wt_exe", snapshot.wt_exe},
        {"wt_window_target", snapshot.wt_window_target},
        {"wt_tab_title", snapshot.wt_tab_title},
        {"wt_tab_color", snapshot.wt_tab_color},
        {"powershell_analysis_cache_path", snapshot.powershell_analysis_cache_path},
        {"powershell_analysis_cache_source", snapshot.powershell_analysis_cache_source},
        {"analysis_cache_isolated", snapshot.analysis_cache_isolated},
        {"terminal_live", snapshot.terminal_live},
        {"terminal_writable", snapshot.terminal_writable},
        {"terminal_control_mode", snapshot.terminal_control_mode},
        {"terminal_view_mode", snapshot.terminal_view_mode},
        {"needs_recovery_attention", managedTerminalNeedsRecoveryAttention(snapshot)},
        {"reason", managedTerminalReasonText(snapshot)},
    };
}

inline nlohmann::json terminalControlActionJson(const TerminalControlAction& action) {
    return nlohmann::json{
        {"actor", action.actor},
        {"mode", action.mode},
        {"text", action.text},
        {"result", action.result},
        {"tick_ms", action.tick_ms},
    };
}

inline std::string terminalControlActionSummary(const TerminalControlAction& action) {
    std::ostringstream out;
    out << (action.actor.empty() ? "unknown" : action.actor)
        << " via "
        << (action.mode.empty() ? "unknown" : action.mode)
        << " => "
        << (action.result.empty() ? "unknown" : action.result);
    if (!action.text.empty()) {
        out << " | " << action.text;
    }
    return out.str();
}

inline nlohmann::json buildManagedTerminalByAgent(
    const nlohmann::json& managed,
    const std::vector<std::string>& agent_ids) {
    nlohmann::json normalized = nlohmann::json::object();
    for (const auto& agent_id : agent_ids) {
        if (agent_id.empty() || normalized.contains(agent_id)) {
            continue;
        }
        normalized[agent_id] = managedTerminalJson(
            managedTerminalSnapshotForAgent(managed, agent_id));
    }
    return normalized;
}

inline void overwriteManagedTerminalByAgentEntry(
    nlohmann::json& normalized,
    const std::string& agent_id,
    const WorkflowDelegate::ManagedTerminalSnapshot& snapshot) {
    if (agent_id.empty()) {
        return;
    }
    if (!normalized.is_object()) {
        normalized = nlohmann::json::object();
    }
    normalized[agent_id] = managedTerminalJson(snapshot);
}

inline void attachManagedTerminalActions(
    nlohmann::json& normalized,
    const std::map<std::string, TerminalControlAction>& actions) {
    if (!normalized.is_object()) {
        return;
    }
    for (auto it = normalized.begin(); it != normalized.end(); ++it) {
        if (!it.value().is_object()) {
            continue;
        }
        if (const auto action_it = actions.find(it.key()); action_it != actions.end()) {
            it.value()["last_terminal_action"] = terminalControlActionJson(action_it->second);
            it.value()["last_terminal_action_summary"] =
                terminalControlActionSummary(action_it->second);
        }
    }
}

inline std::vector<std::string> managedTerminalPromptLines(
    const WorkflowDelegate::ManagedTerminalSnapshot& snapshot,
    const TerminalControlAction* action = nullptr) {
    if (!snapshot.present) {
        return {};
    }
    std::vector<std::string> lines;
    lines.push_back("managed_terminal_provider: " +
                    (snapshot.provider.empty() ? std::string("unknown") : snapshot.provider));
    lines.push_back("managed_terminal_state: " +
                    (snapshot.semantic_state.empty() ? std::string("unknown")
                                                     : snapshot.semantic_state));
    lines.push_back(std::string("managed_terminal_attention: ") +
                    (managedTerminalNeedsRecoveryAttention(snapshot) ? "yes" : "no"));
    if (!snapshot.state.empty()) {
        lines.push_back("managed_terminal_runtime_state: " + snapshot.state);
    }
    lines.push_back(std::string("managed_terminal_live: ") +
                    (snapshot.terminal_live ? "yes" : "no"));
    lines.push_back(std::string("managed_terminal_writable: ") +
                    (snapshot.terminal_writable ? "yes" : "no"));
    if (const std::string mode = managedTerminalModeLabel(snapshot); !mode.empty()) {
        lines.push_back("managed_terminal_mode: " + mode);
    }
    if (!snapshot.terminal_control_mode.empty()) {
        lines.push_back("managed_terminal_control_mode: " +
                        snapshot.terminal_control_mode);
    }
    if (!snapshot.terminal_view_mode.empty()) {
        lines.push_back("managed_terminal_view_mode: " +
                        snapshot.terminal_view_mode);
    }
    if (!snapshot.last_text_source.empty()) {
        lines.push_back("managed_terminal_text_source: " + snapshot.last_text_source);
    }
    if (!snapshot.pwsh_pipe.empty()) {
        lines.push_back("managed_terminal_control_pipe: " + snapshot.pwsh_pipe);
    }
    if (!snapshot.driver_pwsh_pipe.empty()) {
        lines.push_back("managed_terminal_driver_pipe: " + snapshot.driver_pwsh_pipe);
    }
    if (!snapshot.spawn_via.empty()) {
        lines.push_back("managed_terminal_spawn_via: " + snapshot.spawn_via);
    }
    if (!snapshot.terminal_display_host.empty()) {
        lines.push_back("managed_terminal_display_host: " +
                        snapshot.terminal_display_host);
    }
    if (!snapshot.pwsh_exe.empty()) {
        lines.push_back("managed_terminal_pwsh_exe: " + snapshot.pwsh_exe);
    }
    if (!snapshot.wt_window_target.empty()) {
        lines.push_back("managed_terminal_wt_window: " +
                        snapshot.wt_window_target);
    }
    if (!snapshot.wt_tab_title.empty()) {
        lines.push_back("managed_terminal_wt_tab: " + snapshot.wt_tab_title);
    }
    if (!snapshot.wt_tab_color.empty()) {
        lines.push_back("managed_terminal_wt_tab_color: " + snapshot.wt_tab_color);
    }
    if (!snapshot.wt_exe.empty()) {
        lines.push_back("managed_terminal_wt_exe: " + snapshot.wt_exe);
    }
    if (!snapshot.powershell_analysis_cache_path.empty()) {
        lines.push_back(
            "managed_terminal_powershell_analysis_cache: " +
            snapshot.powershell_analysis_cache_path);
    }
    if (const std::string reason = managedTerminalReasonText(snapshot); !reason.empty()) {
        lines.push_back("managed_terminal_reason: " + reason);
    }
    if (!snapshot.last_no_focus_failure.empty()) {
        lines.push_back("managed_terminal_delivery_issue: " + snapshot.last_no_focus_failure);
    }
    if (action != nullptr && (!action->actor.empty() || !action->result.empty() ||
                              !action->text.empty() || !action->mode.empty())) {
        lines.push_back("managed_terminal_last_action: " +
                        terminalControlActionSummary(*action));
    }
    return lines;
}

inline std::string managedTerminalUiHint(
    const WorkflowDelegate::ManagedTerminalSnapshot& snapshot,
    const TerminalControlAction* action = nullptr) {
    if (!snapshot.present) {
        return {};
    }
    std::ostringstream out;
    out << "terminal: "
        << (snapshot.provider.empty() ? std::string("agent") : snapshot.provider);
    if (const std::string mode = managedTerminalModeLabel(snapshot); !mode.empty()) {
        out << " [" << mode << "]";
    }
    out << (snapshot.terminal_writable ? " writable" : " read-only");
    if (!snapshot.terminal_control_mode.empty()) {
        out << " mode=" << snapshot.terminal_control_mode;
    }
    if (!snapshot.spawn_via.empty()) {
        out << " spawn=" << snapshot.spawn_via;
    }
    if (!snapshot.terminal_display_host.empty()) {
        out << " display=" << snapshot.terminal_display_host;
    }
    if (!snapshot.pwsh_exe.empty()) {
        out << " pwsh=" << snapshot.pwsh_exe;
    }
    if (!snapshot.wt_window_target.empty()) {
        out << " wt_window=" << snapshot.wt_window_target;
    }
    if (!snapshot.wt_tab_color.empty()) {
        out << " tab_color=" << snapshot.wt_tab_color;
    }
    if (!snapshot.semantic_state.empty()) {
        out << " " << snapshot.semantic_state;
    }
    if (const std::string reason = managedTerminalReasonText(snapshot); !reason.empty()) {
        out << " (" << reason << ")";
    }
    if (!snapshot.last_no_focus_failure.empty()) {
        out << "; delivery issue=" << snapshot.last_no_focus_failure;
    }
    if (action != nullptr && (!action->actor.empty() || !action->result.empty() ||
                              !action->text.empty() || !action->mode.empty())) {
        out << "; last action=" << terminalControlActionSummary(*action);
    }
    return out.str();
}

inline std::wstring managedTerminalComposerCue(
    const WorkflowDelegate::ManagedTerminalSnapshot& snapshot) {
    if (!snapshot.present) {
        return L"Select an agent to enable input";
    }
    if (!snapshot.terminal_writable ||
        snapshot.terminal_view_mode == "transcript_only") {
        return L"Selected session is transcript-only";
    }
    if (snapshot.terminal_control_mode == "queued_turn") {
        return L"Queue an instruction for the selected agent session";
    }
    return L"Send to the selected live terminal";
}

inline std::wstring managedTerminalSendButtonLabel(
    const WorkflowDelegate::ManagedTerminalSnapshot& snapshot) {
    if (!snapshot.present) {
        return L"Send";
    }
    if (!snapshot.terminal_writable ||
        snapshot.terminal_view_mode == "transcript_only") {
        return L"Read Only";
    }
    if (snapshot.terminal_control_mode == "queued_turn") {
        return L"Queue Turn";
    }
    return L"Send to Live";
}

inline std::wstring managedTerminalPresetButtonLabel(
    const WorkflowDelegate::ManagedTerminalSnapshot& snapshot) {
    if (!snapshot.present) {
        return L"Run Preset";
    }
    if (!snapshot.terminal_writable ||
        snapshot.terminal_view_mode == "transcript_only") {
        return L"Read Only";
    }
    if (snapshot.terminal_control_mode == "queued_turn") {
        return L"Queue Preset";
    }
    return L"Send Preset";
}

} // namespace team_app
