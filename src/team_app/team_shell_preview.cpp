#include "team_shell_preview.h"

#include "team_shell_presentation.h"
#include "team_types.h"

#include <sstream>

namespace team_app {

namespace {

std::string phaseLabel(Phase phase) {
    switch (phase) {
    case Phase::Idle:
        return "Idle";
    case Phase::Planning:
        return "Planning";
    case Phase::Execution:
        return "Execution";
    case Phase::Synthesis:
        return "Synthesis";
    case Phase::Validation:
        return "Validation";
    case Phase::Complete:
        return "Complete";
    }
    return "Unknown";
}

std::string runModeLabel(TeamRunMode mode) {
    return teamRunModeLabel(mode);
}

std::string defaultSessionTitle(const TeamWorkflowState& wf) {
    if (!trimCopy(wf.session_title).empty()) {
        return wf.session_title;
    }
    if (!trimCopy(wf.current_task_utf8).empty()) {
        return tailExcerpt(normalizeWhitespace(wf.current_task_utf8), 80);
    }
    return "Wizard Team App";
}

AgentPreview buildAgentPreview(const TreeAgent& agent) {
    AgentPreview preview;
    preview.id = agent.id;
    preview.title = toUtf8(agent.label).empty() ? displayNameForAgentIdUtf8(agent.id) : toUtf8(agent.label);
    preview.role = agent.role;
    preview.status = agent.status;
    preview.children.reserve(agent.children.size());
    for (const auto& child : agent.children) {
        preview.children.push_back(buildAgentPreview(child));
    }
    return preview;
}

struct PreviewStats {
    int total = 0;
    int active = 0;
    int paused = 0;
    int done = 0;
    int reviewing = 0;
};

void collectPreviewStats(const TreeAgent& agent, PreviewStats& stats) {
    ++stats.total;
    const std::string normalized = toLowerCopy(agent.status);
    if (normalized == "done" || normalized == "complete") {
        ++stats.done;
    } else if (normalized == "paused" || normalized == "error" ||
               normalized.find("blocked") != std::string::npos) {
        ++stats.paused;
    } else if (normalized.find("review") != std::string::npos) {
        ++stats.reviewing;
        ++stats.active;
    } else if (normalized != "waiting" && normalized != "idle") {
        ++stats.active;
    }
    for (const auto& child : agent.children) {
        collectPreviewStats(child, stats);
    }
}

std::string formatChatTranscript(const TeamWorkflowState& wf) {
    std::ostringstream out;
    bool first = true;
    for (const auto& line : wf.chat_lines) {
        if (!first) {
            out << "\n\n";
        }
        first = false;
        std::string sender = trimCopy(toUtf8(line.sender));
        if (sender.empty()) {
            sender = "System";
        }
        out << sender << ": " << trimCopy(toUtf8(line.text));
    }
    return out.str();
}

std::string findPreviewTitle(const std::vector<AgentPreview>& agents, const std::string& id) {
    for (const auto& agent : agents) {
        if (agent.id == id) {
            return agent.title;
        }
        const std::string child = findPreviewTitle(agent.children, id);
        if (!child.empty()) {
            return child;
        }
    }
    return {};
}

std::string buildSummaryText(const SessionPreviewContext& context,
                             const PreviewStats& stats,
                             const std::string& session_title) {
    if (!trimCopy(context.summary_text).empty()) {
        return context.summary_text;
    }
    (void)stats;
    (void)session_title;
    return buildStructuredSummaryText(
        context.wf,
        {.provider_label_for_agent = context.provider_label_for_agent});
}

std::string buildTerminalBody(const SessionPreviewContext& context,
                              const std::string& terminal_agent_id,
                              const std::string& terminal_title) {
    if (context.transcript_for_agent) {
        std::string transcript = trimCopy(context.transcript_for_agent(terminal_agent_id));
        if (!transcript.empty()) {
            return buildReadableTerminalText(transcript, context.terminal_show_low_signal);
        }
    }

    const TreeAgent* agent = findTreeAgent(context.wf.tree_agents, terminal_agent_id);
    const std::string status = agent ? agent->status : std::string("waiting");
    std::ostringstream out;
    out << "[Team App] " << terminal_title << "\n";
    out << "[Team App] backend: " << context.backend_label << "\n";
    out << "[Team App] phase: " << phaseLabel(context.wf.phase) << "\n";
    out << "[Team App] status: " << status << "\n\n";
    out << "No runtime transcript is available for this agent yet.";
    return out.str();
}

nlohmann::json agentPreviewToJson(const AgentPreview& agent) {
    nlohmann::json payload = {
        {"id", agent.id},
        {"title", agent.title},
        {"role", agent.role},
        {"status", agent.status},
        {"children", nlohmann::json::array()},
    };
    for (const auto& child : agent.children) {
        payload["children"].push_back(agentPreviewToJson(child));
    }
    return payload;
}

} // namespace

SessionPreview buildSessionPreview(const SessionPreviewContext& context) {
    SessionPreview preview;
    preview.session_title = defaultSessionTitle(context.wf);
    preview.prompt_text = trimCopy(context.prompt_text).empty()
        ? context.wf.current_task_utf8
        : context.prompt_text;
    preview.backend = trimCopy(context.backend_label).empty()
        ? "shared-preview"
        : context.backend_label;
    preview.selected_agent_id = context.selected_agent_id;
    preview.selected_terminal_agent_id = context.selected_terminal_agent_id;

    PreviewStats stats;
    preview.agents.reserve(context.wf.tree_agents.size());
    for (const auto& agent : context.wf.tree_agents) {
        collectPreviewStats(agent, stats);
        preview.agents.push_back(buildAgentPreview(agent));
    }

    preview.primary_status = "Phase: " + phaseLabel(context.wf.phase);
    std::ostringstream secondary;
    secondary << "Mode: " << runModeLabel(context.wf.run_mode)
              << " | Agents: " << stats.total
              << " | Active: " << stats.active
              << " | Paused: " << stats.paused + static_cast<int>(context.wf.pending_agent_resumes.size());
    preview.secondary_status = secondary.str();

    preview.chat_transcript = formatChatTranscript(context.wf);

    preview.summary = buildSummaryText(context, stats, preview.session_title);
    preview.summary_detail = preview.primary_status + " | " + preview.secondary_status;

    if (preview.selected_terminal_agent_id.empty()) {
        if (!preview.agents.empty()) {
            preview.selected_terminal_agent_id = preview.agents.front().id;
        } else {
            preview.selected_terminal_agent_id = "terminal";
        }
    }
    if (preview.selected_agent_id.empty()) {
        preview.selected_agent_id = preview.selected_terminal_agent_id;
    }

    preview.terminal_title = findPreviewTitle(preview.agents, preview.selected_terminal_agent_id);
    if (preview.terminal_title.empty()) {
        preview.terminal_title = displayNameForAgentIdUtf8(preview.selected_terminal_agent_id);
    }
    const TreeAgent* terminal_agent = findTreeAgent(context.wf.tree_agents, preview.selected_terminal_agent_id);
    const std::string transcript =
        context.transcript_for_agent ? context.transcript_for_agent(preview.selected_terminal_agent_id)
                                     : std::string{};
    preview.terminal_meta = buildTerminalMetaText(
        context.wf,
        preview.selected_terminal_agent_id,
        preview.terminal_title,
        trimCopy(context.backend_label).empty() ? std::string("shared-preview") : context.backend_label,
        terminal_agent ? terminal_agent->status : std::string("waiting"),
        countTranscriptLines(transcript));
    preview.terminal_body = buildTerminalBody(
        context,
        preview.selected_terminal_agent_id,
        preview.terminal_title.empty() ? std::string("Terminal") : preview.terminal_title);
    return preview;
}

nlohmann::json sessionPreviewToJson(const SessionPreview& preview) {
    nlohmann::json agents = nlohmann::json::array();
    for (const auto& agent : preview.agents) {
        agents.push_back(agentPreviewToJson(agent));
    }
    return nlohmann::json{
        {"session_title", preview.session_title},
        {"prompt_text", preview.prompt_text},
        {"backend", preview.backend},
        {"primary_status", preview.primary_status},
        {"secondary_status", preview.secondary_status},
        {"agents", std::move(agents)},
        {"chat_transcript", preview.chat_transcript},
        {"summary", preview.summary},
        {"summary_detail", preview.summary_detail},
        {"terminal_title", preview.terminal_title},
        {"terminal_meta", preview.terminal_meta},
        {"terminal_body", preview.terminal_body},
        {"selected_agent_id", preview.selected_agent_id},
        {"selected_terminal_agent_id", preview.selected_terminal_agent_id},
    };
}

} // namespace team_app
