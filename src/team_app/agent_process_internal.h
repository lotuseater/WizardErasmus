#pragma once

// Declarations of helpers shared between agent_process.cpp,
// agent_process_command_lines.cpp, and agent_process_stream_json.cpp.
// Definitions live in agent_process_internal.cpp so that body changes
// only force the one .cpp to recompile, and consumers don't pull in
// <Windows.h>/<shellapi.h>/<algorithm> just to call these helpers.

#include "launch_profile.h"

#include <filesystem>
#include <string>
#include <vector>

namespace team_app_internal {

std::string trim(std::string value);

bool looksTransientCodexFailure(const std::string& diagnostic);

std::wstring utf8ToWide(const std::string& text);

void appendClaudeReasoningEffortArg(std::vector<std::string>& args,
                                    const LaunchProfile& profile);

std::vector<std::string> splitCommandArgs(const std::string& raw);

bool needsCmdWrapper(const std::string& command);

std::string quoteCmdArg(const std::string& arg);

std::filesystem::path commandResolutionBaseDir();

std::string maybeResolveRelativeCommandPath(const std::string& part,
                                            const std::filesystem::path& base_dir);

std::vector<std::string> splitResolvedCommandArgs(const std::string& raw_args);

void appendCommandPrefix(std::vector<std::string>& args, const std::string& raw_command);

} // namespace team_app_internal
