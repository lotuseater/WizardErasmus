#pragma once

#include <filesystem>
#include <optional>
#include <string>
#include <string_view>
#include <type_traits>
#include <vector>

namespace team_app {

enum class TeamMode { Agent, Simple, Full };

struct LaunchArguments {
    std::filesystem::path restore_run_path;
    std::filesystem::path build_failed_log_path;
    std::optional<TeamMode> team_mode;
};

namespace detail {

template <typename CharT>
constexpr std::basic_string_view<CharT> restoreRunFlag();

template <>
constexpr std::string_view restoreRunFlag<char>() {
    return "--restore-run";
}

template <>
constexpr std::wstring_view restoreRunFlag<wchar_t>() {
    return L"--restore-run";
}

template <typename CharT>
constexpr std::basic_string_view<CharT> restoreSessionIdFlag();

template <>
constexpr std::string_view restoreSessionIdFlag<char>() {
    return "--restore-session-id";
}

template <>
constexpr std::wstring_view restoreSessionIdFlag<wchar_t>() {
    return L"--restore-session-id";
}

template <typename CharT>
constexpr std::basic_string_view<CharT> buildFailedFlag();

template <>
constexpr std::string_view buildFailedFlag<char>() {
    return "--build-failed";
}

template <>
constexpr std::wstring_view buildFailedFlag<wchar_t>() {
    return L"--build-failed";
}

template <typename CharT>
constexpr std::basic_string_view<CharT> teamModeFlagPrefix();

template <>
constexpr std::string_view teamModeFlagPrefix<char>() {
    return "--team-mode=";
}

template <>
constexpr std::wstring_view teamModeFlagPrefix<wchar_t>() {
    return L"--team-mode=";
}

template <typename CharT>
constexpr std::basic_string_view<CharT> teamModeSimpleValue();

template <typename CharT>
constexpr std::basic_string_view<CharT> teamModeAgentValue();

template <>
constexpr std::string_view teamModeAgentValue<char>() {
    return "agent";
}

template <>
constexpr std::wstring_view teamModeAgentValue<wchar_t>() {
    return L"agent";
}

template <>
constexpr std::string_view teamModeSimpleValue<char>() {
    return "simple";
}

template <>
constexpr std::wstring_view teamModeSimpleValue<wchar_t>() {
    return L"simple";
}

template <typename CharT>
constexpr std::basic_string_view<CharT> teamModeFullValue();

template <>
constexpr std::string_view teamModeFullValue<char>() {
    return "full";
}

template <>
constexpr std::wstring_view teamModeFullValue<wchar_t>() {
    return L"full";
}

} // namespace detail

template <typename StringView>
LaunchArguments parseTeamAppLaunchArguments(const std::vector<StringView>& args) {
    using CharT = typename StringView::value_type;
    const auto is_flag = [](StringView value) {
        return value == detail::restoreRunFlag<CharT>() ||
               value == detail::restoreSessionIdFlag<CharT>() ||
               value == detail::buildFailedFlag<CharT>() ||
               value.starts_with(detail::teamModeFlagPrefix<CharT>());
    };

    LaunchArguments parsed;
    for (std::size_t index = 0; index < args.size(); ++index) {
        const auto current = args[index];
        if (current == detail::restoreRunFlag<CharT>() ||
            current == detail::restoreSessionIdFlag<CharT>()) {
            if (index + 1 < args.size() && !is_flag(args[index + 1])) {
                parsed.restore_run_path = std::filesystem::path(
                    std::basic_string<CharT>(args[++index]));
            }
            continue;
        }
        if (current == detail::buildFailedFlag<CharT>()) {
            if (index + 1 < args.size() && !is_flag(args[index + 1])) {
                parsed.build_failed_log_path = std::filesystem::path(
                    std::basic_string<CharT>(args[++index]));
            }
            continue;
        }
        if (current.starts_with(detail::teamModeFlagPrefix<CharT>())) {
            const auto value = current.substr(
                detail::teamModeFlagPrefix<CharT>().size());
            if (value == detail::teamModeAgentValue<CharT>()) {
                parsed.team_mode = TeamMode::Agent;
            } else if (value == detail::teamModeSimpleValue<CharT>()) {
                parsed.team_mode = TeamMode::Simple;
            } else if (value == detail::teamModeFullValue<CharT>()) {
                parsed.team_mode = TeamMode::Full;
            }
        }
    }
    return parsed;
}

} // namespace team_app
