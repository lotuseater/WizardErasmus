#include "team_shell_presentation.h"

#include <algorithm>
#include <sstream>

namespace team_app {

namespace {

std::string phaseLabel(Phase phase) {
    switch (phase) {
    case Phase::Idle: return "Idle";
    case Phase::Planning: return "Planning";
    case Phase::Execution: return "Execution";
    case Phase::Synthesis: return "Synthesis";
    case Phase::Validation: return "Validation";
    case Phase::Complete: return "Complete";
    }
    return "Unknown";
}

std::string runModeLabel(TeamRunMode mode) {
    return teamRunModeLabel(mode);
}

bool isLowSignalReadableLine(std::string_view line) {
    return startsWith(line, "[Team App] queued") ||
           startsWith(line, "[Team App] turn started") ||
           startsWith(line, "[Team App] turn completed") ||
           startsWith(line, "[Team App] thread:") ||
           startsWith(line, "[Team App] prompt:") ||
           startsWith(line, "[Team App] cwd:") ||
           startsWith(line, "[Team App] command:") ||
           startsWith(line, "[Codex] command_execution:") ||
           startsWith(line, "[Codex] mcp_tool_call");
}

std::string normalizeReadableTerminalLine(std::string line) {
    while (!line.empty() && (line.back() == '\r' || line.back() == '\n')) {
        line.pop_back();
    }
    return line;
}

std::string resolveSynthesisAgentId(const TeamWorkflowState& wf) {
    if (wf.run_mode != TeamRunMode::Full && !trimCopy(wf.simple_execution_agent).empty()) {
        return wf.simple_execution_agent;
    }
    if (!trimCopy(wf.synthesis_agent_id).empty()) {
        return wf.synthesis_agent_id;
    }
    return "erasmus";
}

std::string resolveValidationAgentId(const TeamWorkflowState& wf) {
    if (!trimCopy(wf.validation_agent_id).empty()) {
        return wf.validation_agent_id;
    }
    return "fenrus";
}

std::string providerLabelForAgent(const SummaryPresentationOptions& options,
                                  const std::string& agent_id) {
    if (options.provider_label_for_agent) {
        std::string label = trimCopy(options.provider_label_for_agent(agent_id));
        if (!label.empty()) {
            return label;
        }
    }
    return "default";
}

std::string summaryBodyOrFallback(const std::string& text,
                                  std::string_view fallback) {
    std::string trimmed = trimCopy(text);
    return trimmed.empty() ? std::string(fallback) : text;
}

const TreeAgent* findAgentById(const std::vector<TreeAgent>& agents,
                               const std::string& agent_id) {
    for (const auto& agent : agents) {
        if (agent.id == agent_id) {
            return &agent;
        }
        if (const TreeAgent* child = findAgentById(agent.children, agent_id)) {
            return child;
        }
    }
    return nullptr;
}

const Workstream* findWorkstreamForAgent(const TeamWorkflowState& wf,
                                         const std::string& agent_id) {
    for (const auto& [_, workstream] : wf.workstreams) {
        if (workstream.agent_id == agent_id) {
            return &workstream;
        }
    }
    return nullptr;
}

std::string workerLaneFallbackSummary(const TeamWorkflowState& wf,
                                      const std::string& worker_id) {
    std::ostringstream out;
    out << "Worker completion text was not captured as a standalone final message.";

    const auto finished_it = wf.worker_finished.find(worker_id);
    if (finished_it != wf.worker_finished.end()) {
        out << " finished=" << (finished_it->second ? "yes" : "no") << ".";
    }

    if (const TreeAgent* agent = findAgentById(wf.tree_agents, worker_id)) {
        if (!trimCopy(agent->status).empty()) {
            out << " status=" << agent->status << ".";
        }
    }

    if (const Workstream* workstream = findWorkstreamForAgent(wf, worker_id)) {
        if (workstream->accepted) {
            out << " lane=accepted.";
        }
        if (!trimCopy(workstream->meta.status).empty()) {
            out << " workstream_status=" << workstream->meta.status << ".";
        }
        const std::string assignment = trimCopy(workstream->assignment.empty()
                                                    ? workstream->execution_contract
                                                    : workstream->assignment);
        if (!assignment.empty()) {
            out << "\nAssignment/contract:\n" << assignment;
        }
    }

    if (!trimCopy(wf.synthesis_result).empty()) {
        out << "\nSee the Erasmus synthesis below for the reconstructed final result.";
    }
    return out.str();
}

void appendHeading(std::ostringstream& out, std::string_view text) {
    out << text << "\n";
}

void appendBlankLine(std::ostringstream& out) {
    if (out.tellp() > 0) {
        out << "\n";
    }
}

} // namespace

std::string buildReadableTerminalText(std::string_view transcript,
                                      bool show_low_signal) {
    if (transcript.empty()) {
        return {};
    }

    std::istringstream in{std::string(transcript)};
    std::string line;
    int hidden_lines = 0;
    std::ostringstream out;
    auto flush_hidden = [&]() {
        if (hidden_lines <= 0) {
            return;
        }
        out << "... " << hidden_lines << " low-signal session line";
        if (hidden_lines != 1) {
            out << "s";
        }
        out << " hidden. Enable Show Trace to reveal them.\n";
        hidden_lines = 0;
    };

    while (std::getline(in, line)) {
        line = normalizeReadableTerminalLine(std::move(line));
        if (!show_low_signal && isLowSignalReadableLine(line)) {
            ++hidden_lines;
            continue;
        }
        flush_hidden();
        out << line << "\n";
    }

    flush_hidden();
    return out.str();
}

std::size_t countTranscriptLines(std::string_view transcript) {
    if (transcript.empty()) {
        return 0;
    }
    std::size_t lines = static_cast<std::size_t>(std::count(transcript.begin(), transcript.end(), '\n'));
    if (transcript.back() != '\n') {
        ++lines;
    }
    return std::max<std::size_t>(lines, 1);
}

std::string buildTerminalMetaText(const TeamWorkflowState& wf,
                                  const std::string& agent_id,
                                  std::string_view agent_title,
                                  std::string_view backend_label,
                                  std::string_view status,
                                  std::size_t transcript_lines) {
    std::ostringstream out;
    out << (trimCopy(std::string(agent_title)).empty()
                ? displayNameForAgentIdUtf8(agent_id)
                : std::string(agent_title))
        << "  |  backend: "
        << (trimCopy(std::string(backend_label)).empty() ? "unknown" : std::string(backend_label))
        << "  |  phase: " << phaseLabel(wf.phase)
        << "  |  status: " << (trimCopy(std::string(status)).empty() ? "waiting" : std::string(status))
        << "  |  lines: " << transcript_lines;
    return out.str();
}

std::string buildStructuredSummaryText(const TeamWorkflowState& wf,
                                       const SummaryPresentationOptions& options) {
    std::ostringstream out;
    appendHeading(out, "SUMMARY");
    if (wf.run_mode != TeamRunMode::Full) {
        out << "Outcome, executor result, validation, and run metrics.\n";
    } else {
        out << "Outcome, worker results, validation, and run metrics.\n";
    }

    appendBlankLine(out);
    appendHeading(out, "## Task");
    out << (trimCopy(wf.current_task_utf8).empty()
                ? "No task has been staged yet."
                : wf.current_task_utf8)
        << "\n";

    if (!trimCopy(wf.target_project_path).empty()) {
        appendBlankLine(out);
        appendHeading(out, "## Target Project");
        out << wf.target_project_path << "\n";
    }

    if (!trimCopy(wf.project_summary).empty() || wf.project_scan_status == "running" ||
        !trimCopy(wf.project_scan_error).empty()) {
        appendBlankLine(out);
        appendHeading(out, "## Project Snapshot");
        if (!trimCopy(wf.project_summary).empty()) {
            out << wf.project_summary << "\n";
        } else if (wf.project_scan_status == "running") {
            out << "Project indexing is still running.\n";
        } else {
            out << "Project indexing failed: " << wf.project_scan_error << "\n";
        }
    }

    if (wf.run_mode == TeamRunMode::Full &&
        (!wf.workstreams.empty() || wf.active_plan_draft.has_value())) {
        appendBlankLine(out);
        appendHeading(out, "## Workflow Graph");
        if (wf.active_plan_draft.has_value()) {
            out << "- active plan: " << wf.active_plan_draft->id
                << "  [" << wf.active_plan_draft->meta.status << "]"
                << "  worker_count=" << wf.active_plan_draft->worker_count << "\n";
        }
        for (const auto& [workstream_id, workstream] : wf.workstreams) {
            out << "- " << workstream_id << " -> " << workstream.agent_id
                << "  [" << workstream.meta.status << "]";
            if (!workstream.meta.dependencies.empty()) {
                out << "  deps=";
                for (size_t index = 0; index < workstream.meta.dependencies.size(); ++index) {
                    if (index > 0) {
                        out << ",";
                    }
                    out << workstream.meta.dependencies[index];
                }
            }
            if (workstream.accepted) {
                out << "  accepted";
            }
            out << "\n";
        }
        if (!trimCopy(wf.inspection_state.last_wait_reason).empty()) {
            out << "- wait_reason: " << wf.inspection_state.last_wait_reason << "\n";
        }
    }

    appendBlankLine(out);
    appendHeading(out, "## Providers");
    std::vector<const TreeAgent*> flat_agents;
    flattenTreeAgents(wf.tree_agents, flat_agents);
    for (const TreeAgent* agent : flat_agents) {
        if (!agent) {
            continue;
        }
        out << agent->id << ": " << providerLabelForAgent(options, agent->id);
        if (!agent->status.empty()) {
            out << "  [" << agent->status << "]";
        }
        out << "\n";
    }
    if (flat_agents.empty()) {
        out << "No active agents yet.\n";
    }

    const std::string synthesis_agent_id = resolveSynthesisAgentId(wf);
    const std::string validation_agent_id = resolveValidationAgentId(wf);

    if (wf.run_mode != TeamRunMode::Full) {
        appendBlankLine(out);
        appendHeading(out, "## Executor Result");
        out << "### " << synthesis_agent_id << "\n";
        out << summaryBodyOrFallback(
                   wf.last_completed_response.contains(synthesis_agent_id)
                       ? wf.last_completed_response.at(synthesis_agent_id)
                       : std::string{},
                   "No executor completion summary was captured.")
            << "\n";
    } else {
        appendBlankLine(out);
        appendHeading(out, "## Worker Results");
        for (const auto& worker_id : workerIdsForCount(wf.active_worker_count)) {
            out << "### " << worker_id << "\n";
            const std::string worker_result =
                wf.last_completed_response.contains(worker_id)
                    ? wf.last_completed_response.at(worker_id)
                    : std::string{};
            out << summaryBodyOrFallback(worker_result,
                                         workerLaneFallbackSummary(wf, worker_id))
                << "\n\n";
        }
    }

    appendHeading(out,
                  "## " + synthesis_agent_id +
                      (wf.run_mode == TeamRunMode::Full ? " Synthesis" : " Execution Summary"));
    out << summaryBodyOrFallback(
               wf.synthesis_result,
               "No synthesis summary was captured. The app reconstructed this summary from the available agent outputs.")
        << "\n";

    appendBlankLine(out);
    appendHeading(out, "## " + validation_agent_id + " Validation");
    out << summaryBodyOrFallback(
               wf.validation_result,
               "No validation summary was captured. The app reconstructed this summary from the available agent outputs.")
        << "\n";

    appendBlankLine(out);
    appendHeading(out, "## Metrics");
    out << "- phase: " << phaseLabel(wf.phase) << "\n"
        << "- mode: " << runModeLabel(wf.run_mode) << "\n"
        << "- agent launches: " << wf.token_metrics.total_agent_calls << "\n"
        << "- interactive sessions: " << wf.token_metrics.interactive_sessions << "\n"
        << "- local preprocessing: " << wf.token_metrics.local_llm_calls << "\n"
        << "- fallbacks: " << wf.token_metrics.fallback_count << "\n";
    if (wf.token_metrics.subworker_light_model_launches + wf.token_metrics.subworker_strong_model_launches > 0) {
        out << "- subworker light model: " << wf.token_metrics.subworker_light_model_launches << "\n"
            << "- subworker strong model: " << wf.token_metrics.subworker_strong_model_launches << "\n";
        if (wf.token_metrics.subworker_escalations > 0) {
            out << "- model escalations: " << wf.token_metrics.subworker_escalations << "\n";
        }
    }
    if (!trimCopy(wf.shutdown_reason).empty() && wf.shutdown_reason != "destroy") {
        out << "- last shutdown reason: " << wf.shutdown_reason << "\n";
    }
    if (!wf.follow_up_items.empty()) {
        out << "- queued follow-ups: " << wf.follow_up_items.size() << "\n";
    }
    if (!wf.interventions.empty()) {
        out << "- recorded interventions: " << wf.interventions.size() << "\n";
    }

    return out.str();
}

} // namespace team_app
