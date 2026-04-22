#pragma once

#include <string>

namespace team_app {

std::string buildDefaultGuiAutomationPrefix(unsigned int wrapper_pid);
std::string buildDefaultConsoleAutomationPrefix(unsigned int console_pid);

std::string buildWrapperConsoleAutomationPrefix(const std::string& wrapper_automation_prefix,
                                                unsigned int wrapper_pid);

bool shouldTerminateWrapperConsoleChild(unsigned int current_wrapper_pid,
                                        const std::string& expected_child_prefix,
                                        unsigned int instance_pid,
                                        const std::string& instance_automation_prefix,
                                        unsigned int instance_wrapper_parent_pid,
                                        bool instance_wrapper_parent_running);

}  // namespace team_app
