// Mechanical slice from agent_process.cpp — command-line construction methods.

#include "agent_process.h"
#include "agent_process_internal.h"
#include "team_types.h"
#include "win_cmdline.h"

#include <Windows.h>

#include <algorithm>
#include <cctype>
#include <filesystem>
#include <fstream>
#include <sstream>
#include <string>
#include <system_error>
#include <vector>

using namespace team_app_internal;

std::wstring AgentProcess::buildCodexExecCommandLine(const QueuedTask& task) const {
    std::vector<std::string> command_prefix;
    appendCommandPrefix(command_prefix, resolvedCommand());
    std::vector<std::string> args = team_app::buildCodexExecArgsForCreateProcess(
        command_prefix,
        workingDirectory_,
        sessionThreadId_,
        launch_profile.model,
        launch_profile.reasoning_effort,
        splitResolvedCommandArgs(launch_profile.args),
        launch_profile.dangerous_mode,
        task.resume_context,
        "-");

    std::vector<std::string> actual_args = args;
    if (!actual_args.empty() && needsCmdWrapper(actual_args.front())) {
        actual_args = { "cmd.exe", "/d", "/c", team_app::joinWindowsCommandArgsForCreateProcess(args) };
    }
    return utf8ToWide(team_app::joinWindowsCommandArgsForCreateProcess(actual_args));
}

std::wstring AgentProcess::buildConPtyCommandLine(const std::string& cwd) const {
    std::vector<std::string> args;
    appendCommandPrefix(args, resolvedCommand());
    if (launch_profile.preset == LaunchPreset::ClaudeCode ||
        launch_profile.preset == LaunchPreset::ClaudeLegacy) {
        args.push_back("--dangerously-skip-permissions");
        if (!launch_profile.model.empty()) {
            args.push_back("--model");
            args.push_back(launch_profile.model);
        }
        appendClaudeReasoningEffortArg(args, launch_profile);
    } else if (launch_profile.preset == LaunchPreset::Codex) {
        args.push_back("-C");
        args.push_back(cwd);
        if (launch_profile.dangerous_mode) {
            args.push_back("--dangerously-bypass-approvals-and-sandbox");
        }
        if (!launch_profile.model.empty()) {
            args.push_back("--model");
            args.push_back(launch_profile.model);
        }
        if (!launch_profile.reasoning_effort.empty()) {
            args.push_back("-c");
            args.push_back("model_reasoning_effort=\"" + launch_profile.reasoning_effort + "\"");
        }
    }
    for (const auto& extra : splitResolvedCommandArgs(launch_profile.args)) {
        args.push_back(extra);
    }

    std::vector<std::string> actual_args = args;
    if (!actual_args.empty() && needsCmdWrapper(actual_args.front())) {
        actual_args = { "cmd.exe", "/d", "/c", team_app::joinWindowsCommandArgsForCreateProcess(args) };
    }
    return utf8ToWide(team_app::joinWindowsCommandArgsForCreateProcess(actual_args));
}

std::wstring AgentProcess::buildLegacyCommandLine(const std::string& promptFile, const std::string& cli,
                                                   const std::string& systemPrompt) const {
    std::ostringstream script;
    std::vector<std::string> cmd_parts;
    appendCommandPrefix(cmd_parts, cli);
    std::vector<std::string> extra_args = splitResolvedCommandArgs(launch_profile.args);
    script << "@echo off\n"
           << "type \"" << promptFile << "\" | ";
    for (size_t i = 0; i < cmd_parts.size(); ++i) {
        if (i) {
            script << ' ';
        }
        script << quoteCmdArg(cmd_parts[i]);
    }
    // Claude Code needs --dangerously-skip-permissions for autonomous operation.
    // Always pass for any Claude preset so team agents don't hit interactive
    // permission prompts on settings.json / tool edits.
    if (launch_profile.preset == LaunchPreset::ClaudeCode ||
        launch_profile.preset == LaunchPreset::ClaudeLegacy) {
        script << " --dangerously-skip-permissions";
    }
    if (!launch_profile.model.empty() && launch_profile.preset != LaunchPreset::CustomLegacy) {
        script << " --model " << quoteCmdArg(launch_profile.model);
    }
    if (!launch_profile.reasoning_effort.empty() &&
        (launch_profile.preset == LaunchPreset::ClaudeCode ||
         launch_profile.preset == LaunchPreset::ClaudeLegacy)) {
        script << " --effort " << quoteCmdArg(launch_profile.reasoning_effort);
    }
    // Pass protocol/role instructions as a system prompt so Claude Code treats
    // them as trusted context rather than user-supplied "prompt injection".
    // Always include a permissions reminder so the agent doesn't self-censor
    // file writes despite having --dangerously-skip-permissions active.
    if (launch_profile.preset == LaunchPreset::ClaudeCode) {
        std::string effective_sp = systemPrompt;
        effective_sp += "\n\nYou have full tool permissions (--dangerously-skip-permissions is active). "
            "All file reads, writes, edits, and bash commands are auto-approved without user confirmation. "
            "Never skip or defer a file edit because of permission concerns \xE2\x80\x94 proceed directly.";
        script << " --system-prompt " << quoteCmdArg(effective_sp);
    }
    for (const auto& extra : extra_args) {
        script << ' ' << quoteCmdArg(extra);
    }
    bool has_prompt_flag =
        std::find(extra_args.begin(), extra_args.end(), "-p") != extra_args.end() ||
        std::find(extra_args.begin(), extra_args.end(), "--print") != extra_args.end();
    if (launch_profile.preset != LaunchPreset::CustomLegacy && !has_prompt_flag) {
        script << " --print";
    }
    script << "\n";

    auto promptPath = std::filesystem::path(promptFile);
    auto batPath = promptPath.parent_path() / (promptPath.stem().string() + ".bat");
    std::ofstream out(batPath, std::ios::binary | std::ios::trunc);
    out << script.str();
    out.close();

    std::ostringstream cmd;
    cmd << "cmd.exe /d /c " << quoteCmdArg(batPath.string());
    return utf8ToWide(cmd.str());
}

std::wstring AgentProcess::buildStreamJsonCommandLine(const std::string& systemPrompt) const {
    std::vector<std::string> args;
    appendCommandPrefix(args, resolvedCommand());

    // StreamJson transport is ClaudeCode-only; always pass the bypass flag so
    // team-app agents don't stall on interactive permission prompts.
    args.push_back("--dangerously-skip-permissions");
    if (!launch_profile.model.empty()) {
        args.push_back("--model");
        args.push_back(launch_profile.model);
    }
    appendClaudeReasoningEffortArg(args, launch_profile);
    args.push_back("--print");
    args.push_back("--output-format");
    args.push_back("stream-json");
    args.push_back("--verbose");
    args.push_back("--include-partial-messages");

    // Pass protocol/role instructions as --system-prompt so Claude treats them
    // as trusted context.  Must be inside the arg vector BEFORE the cmd wrapper.
    // Always include a permissions reminder so the agent doesn't self-censor
    // file writes despite having --dangerously-skip-permissions active.
    {
        std::string effective_sp = systemPrompt;
        effective_sp += "\n\nYou have full tool permissions (--dangerously-skip-permissions is active). "
            "All file reads, writes, edits, and bash commands are auto-approved without user confirmation. "
            "Never skip or defer a file edit because of permission concerns \xE2\x80\x94 proceed directly.";
        args.push_back("--system-prompt");
        args.push_back(effective_sp);
    }

    // Resume an existing session if we have one from a prior turn.
    if (!streamJsonSessionId_.empty()) {
        args.push_back("--resume");
        args.push_back(streamJsonSessionId_);
    }

    for (const auto& extra : splitResolvedCommandArgs(launch_profile.args)) {
        args.push_back(extra);
    }

    std::vector<std::string> actual_args = args;
    if (!actual_args.empty() && needsCmdWrapper(actual_args.front())) {
        actual_args = { "cmd.exe", "/d", "/c", team_app::joinWindowsCommandArgsForCreateProcess(args) };
    }
    return utf8ToWide(team_app::joinWindowsCommandArgsForCreateProcess(actual_args));
}
