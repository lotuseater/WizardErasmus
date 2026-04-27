#pragma once

#include "launch_profile.h"
#include "win_cmdline.h"

#include <Windows.h>
#include <shellapi.h>

#include <algorithm>
#include <cctype>
#include <filesystem>
#include <string>
#include <vector>

namespace team_app_internal {

inline std::wstring utf8ToWide(const std::string& text) {
    if (text.empty()) {
        return {};
    }
    int len = MultiByteToWideChar(CP_UTF8, 0, text.c_str(), -1, nullptr, 0);
    if (len <= 0) {
        return {};
    }
    std::wstring buffer(static_cast<size_t>(len), L'\0');
    MultiByteToWideChar(CP_UTF8, 0, text.c_str(), -1, buffer.data(), len);
    buffer.resize(static_cast<size_t>(len - 1));
    return buffer;
}

inline void appendClaudeReasoningEffortArg(std::vector<std::string>& args,
                                    const LaunchProfile& profile) {
    if (!profile.reasoning_effort.empty()) {
        args.push_back("--effort");
        args.push_back(profile.reasoning_effort);
    }
}

inline std::vector<std::string> splitCommandArgs(const std::string& raw) {
    if (raw.empty()) {
        return {};
    }
    std::wstring wide = utf8ToWide("x " + raw);
    int argc = 0;
    LPWSTR* argv = CommandLineToArgvW(wide.c_str(), &argc);
    if (!argv) {
        return { raw };
    }

    std::vector<std::string> args;
    args.reserve(static_cast<size_t>(std::max(argc - 1, 0)));
    for (int i = 1; i < argc; ++i) {
        int bytes = WideCharToMultiByte(CP_UTF8, 0, argv[i], -1, nullptr, 0, nullptr, nullptr);
        if (bytes <= 0) {
            continue;
        }
        std::string value(static_cast<size_t>(bytes), '\0');
        WideCharToMultiByte(CP_UTF8, 0, argv[i], -1, value.data(), bytes, nullptr, nullptr);
        value.resize(static_cast<size_t>(bytes - 1));
        args.push_back(std::move(value));
    }
    LocalFree(argv);
    return args;
}

inline bool needsCmdWrapper(const std::string& command) {
    std::filesystem::path path(command);
    std::string ext = path.extension().string();
    std::transform(ext.begin(), ext.end(), ext.begin(), [](unsigned char ch) {
        return static_cast<char>(std::tolower(ch));
    });
    return ext == ".cmd" || ext == ".bat";
}

inline std::string quoteCmdArg(const std::string& arg) {
    return team_app::quoteWindowsArgForCreateProcess(arg);
}

inline std::filesystem::path commandResolutionBaseDir() {
    std::error_code ec;
    std::filesystem::path cwd = std::filesystem::current_path(ec);
    if (ec) {
        return {};
    }
    return cwd;
}

inline std::string maybeResolveRelativeCommandPath(const std::string& part,
                                            const std::filesystem::path& base_dir) {
    if (part.empty() || base_dir.empty()) {
        return part;
    }
    if (part[0] == '-') {
        return part;
    }

    std::filesystem::path path = std::filesystem::u8path(part);
    if (path.is_absolute()) {
        return part;
    }

    bool looks_like_path =
        part.find('/') != std::string::npos ||
        part.find('\\') != std::string::npos ||
        path.has_extension();
    if (!looks_like_path) {
        return part;
    }

    std::error_code ec;
    std::filesystem::path candidate = std::filesystem::absolute(base_dir / path, ec);
    if (ec || !std::filesystem::exists(candidate, ec) || ec) {
        return part;
    }
    return candidate.string();
}

inline std::vector<std::string> splitResolvedCommandArgs(const std::string& raw_args) {
    std::vector<std::string> parts = splitCommandArgs(raw_args);
    std::filesystem::path base_dir = commandResolutionBaseDir();
    for (auto& part : parts) {
        part = maybeResolveRelativeCommandPath(part, base_dir);
    }
    return parts;
}

inline void appendCommandPrefix(std::vector<std::string>& args, const std::string& raw_command) {
    std::vector<std::string> parts = splitCommandArgs(raw_command);
    if (parts.empty()) {
        args.push_back(raw_command);
        return;
    }
    std::filesystem::path base_dir = commandResolutionBaseDir();
    for (auto& part : parts) {
        part = maybeResolveRelativeCommandPath(part, base_dir);
    }
    args.insert(args.end(), parts.begin(), parts.end());
}

} // namespace team_app_internal
