#include "agent_process_mac.h"

#include "team_types.h"

namespace team_app::mac {

SessionPreview makeInitialSessionPreview() {
    TeamWorkflowState wf;
    wf.phase = Phase::Planning;
    wf.run_mode = TeamRunMode::Full;
    wf.session_title = "macOS Port Preview";
    wf.current_task_utf8 =
        "please port team app for mac - create separate build folder and build script.\n"
        "make both functionality and visual look as close as possible to the Windows version";
    wf.target_project_path = ".";
    wf.project_summary =
        "Shared workflow extraction is in place on the Windows shell. "
        "The AppKit shell still needs the runtime host and controller delegate binding.";
    wf.pending_agent_resumes["worker-2"] = PendingResume{
        .detail = "runtime wiring pending",
        .automatic_retry = false,
    };
    wf.tree_agents = {
        TreeAgent{
            .id = "erasmus",
            .label = L"Erasmus",
            .role = "leader",
            .status = "supervising",
            .children = {
                TreeAgent{.id = "worker-1", .label = L"Worker 1", .role = "worker", .status = "build lane"},
                TreeAgent{.id = "worker-2", .label = L"Worker 2", .role = "worker", .status = "runtime blocked"},
                TreeAgent{
                    .id = "worker-3",
                    .label = L"Worker 3",
                    .role = "worker",
                    .status = "active",
                    .children = {
                        TreeAgent{.id = "worker-3-subworker-1", .label = L"Subworker 3.1", .role = "subworker", .status = "shell"},
                        TreeAgent{.id = "worker-3-subworker-2", .label = L"Subworker 3.2", .role = "subworker", .status = "labels"},
                        TreeAgent{.id = "worker-3-subworker-3", .label = L"Subworker 3.3", .role = "subworker", .status = "tabs"},
                    },
                },
            },
        },
        TreeAgent{.id = "fenrus", .label = L"Fenrus", .role = "leader", .status = "reviewing"},
    };
    wf.chat_lines = {
        ChatLine{.sender = L"Erasmus",
                 .text = L"macOS shell scaffold is ready for shared workflow wiring.",
                 .color = 0,
                 .plan_related = true},
        ChatLine{.sender = L"Fenrus",
                 .text = L"Keep the AppKit shell close to the Windows layout cues, but do not call parity done until the shared runtime path is in.",
                 .color = 0,
                 .plan_related = false},
        ChatLine{.sender = L"System",
                 .text = L"This AppKit window now renders a shared preview model instead of hardcoded sidebar data.",
                 .color = 0,
                 .plan_related = false},
    };

    return buildSessionPreview({
        .wf = wf,
        .prompt_text = wf.current_task_utf8,
        .backend_label = "appkit-shell",
        .summary_text = {},
        .selected_agent_id = "fenrus",
        .selected_terminal_agent_id = "worker-3-subworker-1",
        .transcript_for_agent =
            [](const std::string& agent_id) {
                if (agent_id == "worker-3-subworker-1") {
                    return std::string(
                        "[Team App] AppKit shell preview\n"
                        "[Team App] backend: appkit-shell\n"
                        "[Team App] shared workflow preview is active\n"
                        "[Team App] runtime host binding remains pending\n\n"
                        "This terminal pane is now sourced from the shared preview builder.");
                }
                return std::string{};
            },
    });
}

} // namespace team_app::mac
