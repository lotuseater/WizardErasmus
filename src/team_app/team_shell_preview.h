#pragma once

#include "team_workflow_state.h"

#include <nlohmann/json.hpp>

#include <functional>
#include <string>
#include <vector>

namespace team_app {

struct AgentPreview {
    std::string id;
    std::string title;
    std::string role;
    std::string status;
    std::vector<AgentPreview> children;
};

struct SessionPreview {
    std::string session_title;
    std::string prompt_text;
    std::string backend;
    std::string primary_status;
    std::string secondary_status;
    std::vector<AgentPreview> agents;
    std::string chat_transcript;
    std::string summary;
    std::string summary_detail;
    std::string terminal_title;
    std::string terminal_meta;
    std::string terminal_body;
    std::string selected_agent_id;
    std::string selected_terminal_agent_id;
};

struct SessionPreviewContext {
    const TeamWorkflowState& wf;
    std::string prompt_text;
    std::string backend_label;
    std::string summary_text;
    std::string selected_agent_id;
    std::string selected_terminal_agent_id;
    bool terminal_show_low_signal = false;
    std::function<std::string(const std::string&)> transcript_for_agent;
    std::function<std::string(const std::string&)> provider_label_for_agent;
};

[[nodiscard]] SessionPreview buildSessionPreview(const SessionPreviewContext& context);
[[nodiscard]] nlohmann::json sessionPreviewToJson(const SessionPreview& preview);

} // namespace team_app
