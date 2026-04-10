#pragma once

#include <sstream>
#include <string>
#include <vector>

namespace team_app {

inline std::string quoteWindowsArgForCreateProcess(const std::string& arg) {
    if (arg.empty()) {
        return "\"\"";
    }
    if (arg.find_first_of(" \t\n\v\"") == std::string::npos) {
        return arg;
    }

    std::string quoted;
    quoted.reserve(arg.size() + 8);
    quoted.push_back('"');

    size_t backslash_count = 0;
    for (char ch : arg) {
        if (ch == '\\') {
            ++backslash_count;
            continue;
        }

        if (ch == '"') {
            quoted.append(backslash_count * 2 + 1, '\\');
            quoted.push_back('"');
            backslash_count = 0;
            continue;
        }

        if (backslash_count != 0) {
            quoted.append(backslash_count, '\\');
            backslash_count = 0;
        }
        quoted.push_back(ch);
    }

    if (backslash_count != 0) {
        quoted.append(backslash_count * 2, '\\');
    }
    quoted.push_back('"');
    return quoted;
}

inline std::string joinWindowsCommandArgsForCreateProcess(const std::vector<std::string>& args) {
    std::ostringstream command;
    for (size_t i = 0; i < args.size(); ++i) {
        if (i) {
            command << ' ';
        }
        command << quoteWindowsArgForCreateProcess(args[i]);
    }
    return command.str();
}

inline std::vector<std::string> buildCodexExecArgsForCreateProcess(
    const std::vector<std::string>& command_prefix,
    const std::string& working_directory,
    const std::string& session_thread_id,
    const std::string& model,
    const std::string& reasoning_effort,
    const std::vector<std::string>& extra_args,
    bool dangerous_mode,
    bool resume_context,
    const std::string& prompt_arg) {
    std::vector<std::string> args = command_prefix;
    args.push_back("exec");
    if (resume_context && !session_thread_id.empty()) {
        args.push_back("resume");
    }
    args.push_back("--json");
    args.push_back("--skip-git-repo-check");
    if (dangerous_mode) {
        args.push_back("--dangerously-bypass-approvals-and-sandbox");
    }
    if (!model.empty()) {
        args.push_back("-m");
        args.push_back(model);
    }
    if (!reasoning_effort.empty()) {
        args.push_back("-c");
        args.push_back("model_reasoning_effort=\"" + reasoning_effort + "\"");
    }
    args.insert(args.end(), extra_args.begin(), extra_args.end());
    if (!resume_context || session_thread_id.empty()) {
        args.push_back("-C");
        args.push_back(working_directory);
    } else {
        args.push_back(session_thread_id);
    }
    if (!prompt_arg.empty()) {
        args.push_back(prompt_arg);
    }
    return args;
}

}  // namespace team_app
