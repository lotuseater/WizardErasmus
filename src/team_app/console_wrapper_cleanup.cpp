#include "console_wrapper_cleanup.h"

#include "team_types.h"

namespace team_app {

std::string buildDefaultGuiAutomationPrefix(unsigned int wrapper_pid) {
    return "_auto_gui_" + std::to_string(wrapper_pid);
}

std::string buildDefaultConsoleAutomationPrefix(unsigned int console_pid) {
    return "_console_" + std::to_string(console_pid);
}

std::string buildWrapperConsoleAutomationPrefix(const std::string& wrapper_automation_prefix,
                                                unsigned int wrapper_pid) {
    const std::string trimmed = trimCopy(wrapper_automation_prefix);
    const std::string base = trimmed.empty()
        ? std::string("_auto_gui_wrapper_console")
        : trimmed + "_console";
    return base + "_" + std::to_string(wrapper_pid);
}

bool shouldTerminateWrapperConsoleChild(unsigned int current_wrapper_pid,
                                        const std::string& expected_child_prefix,
                                        unsigned int instance_pid,
                                        const std::string& instance_automation_prefix,
                                        unsigned int instance_wrapper_parent_pid,
                                        bool instance_wrapper_parent_running) {
    if (instance_pid == 0 || instance_pid == current_wrapper_pid) {
        return false;
    }
    if (trimCopy(instance_automation_prefix) != trimCopy(expected_child_prefix)) {
        return false;
    }

    // Only reap orphaned hidden-console children or a stale child that still
    // belongs to this same wrapper process. Never steal another live GUI's
    // runtime, even if it uses the same shared automation prefix.
    if (instance_wrapper_parent_pid == current_wrapper_pid) {
        return true;
    }
    if (instance_wrapper_parent_pid != 0 && instance_wrapper_parent_running) {
        return false;
    }
    return true;
}

}  // namespace team_app
