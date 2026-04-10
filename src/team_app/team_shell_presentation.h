#pragma once

#include "team_workflow_state.h"

#include <functional>
#include <string>
#include <string_view>

namespace team_app {

struct SummaryPresentationOptions {
    std::function<std::string(const std::string&)> provider_label_for_agent;
};

[[nodiscard]] std::string buildReadableTerminalText(std::string_view transcript,
                                                    bool show_low_signal);
[[nodiscard]] std::size_t countTranscriptLines(std::string_view transcript);
[[nodiscard]] std::string buildTerminalMetaText(const TeamWorkflowState& wf,
                                                const std::string& agent_id,
                                                std::string_view agent_title,
                                                std::string_view backend_label,
                                                std::string_view status,
                                                std::size_t transcript_lines);
[[nodiscard]] std::string buildStructuredSummaryText(const TeamWorkflowState& wf,
                                                     const SummaryPresentationOptions& options = {});

} // namespace team_app
