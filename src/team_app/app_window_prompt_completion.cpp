#include "app_window.h"

#include "agent_process.h"
#include "resources.h"
#include "terminal_control.h"
#include "team_types.h"
#include "team_workflow_controller.h"
#include "team_workflow_state.h"

#include <filesystem>
#include <fstream>
#include <iterator>
#include <string>

using namespace team_app;

void AppWindow::handleCompletedPrompt(const std::string& process_id,
                                      const CompletedPrompt& raw_prompt) {
    AgentProcess* proc = runtimeSessionByProcessId(process_id);
    if (!proc) {
        return;
    }

    // Sanitize response so non-UTF-8 bytes cannot enter JSON-serialized state.
    CompletedPrompt prompt{raw_prompt.tag, sanitizeUtf8(raw_prompt.response)};
    if (!trimCopy(prompt.response).empty()) {
        wf_->recent_result_summary = tailExcerpt(normalizeWhitespace(prompt.response), 360);
    }
    noteWorkflowActivity("prompt_completed", prompt.tag);

    const std::string base_id = resolveAgentIdForProcess(proc->id);
    proc->clearFailedRun();
    terminal_view_->invalidate();

    ctrl_.handleCompletedPrompt(base_id, prompt.tag, prompt.response);
}

void AppWindow::handleBuildFailedOnStartup() {
    if (build_failed_log_path_.empty() || !std::filesystem::exists(build_failed_log_path_)) {
        return;
    }

    std::ifstream log_file(build_failed_log_path_, std::ios::binary);
    std::string log_text((std::istreambuf_iterator<char>(log_file)),
                          std::istreambuf_iterator<char>());
    log_file.close();

    if (log_text.empty()) {
        addChatLine(L"System", L"Self-rebuild failed but the build log is empty.", kErrorColor);
        return;
    }

    constexpr size_t kMaxLogSize = 8000;
    std::string truncated = log_text.size() > kMaxLogSize
        ? "... (truncated)\n" + log_text.substr(log_text.size() - kMaxLogSize)
        : log_text;

    addChatLine(L"System",
        L"SELF-REBUILD FAILED. The app was relaunched from the previous build. "
        L"Build log follows -- please investigate and fix the compilation errors.",
        kErrorColor);
    addChatLine(L"System", toWide(truncated), kErrorColor);

    std::string prompt =
        "URGENT: The Wizard Team App attempted a self-rebuild but the build failed. "
        "You are running inside the previous (working) build. "
        "Please investigate the build errors below, fix the source code, and then "
        "trigger another self-rebuild by typing '/rebuild' in chat when ready.\n\n"
        "Build log:\n```\n" + truncated + "\n```\n\n"
        "The build commands were: cmake --build build --target wizard_team_app_console && cmake --build build --target wizard_team_app\n"
        "Fix the errors and reply with what you changed.";

    const std::string agent_id =
        wf_->simple_execution_agent.empty() ? "erasmus" : wf_->simple_execution_agent;
    ctrl_.routePromptToAgent(agent_id, prompt, true, "build-failure-investigation");
}
