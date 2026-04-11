#pragma once

#include <filesystem>
#include <string>
#include <string_view>
#include <type_traits>
#include <vector>

namespace team_app {

struct LaunchArguments {
    std::filesystem::path restore_run_path;
    std::filesystem::path build_failed_log_path;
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
constexpr std::basic_string_view<CharT> buildFailedFlag();

template <>
constexpr std::string_view buildFailedFlag<char>() {
    return "--build-failed";
}

template <>
constexpr std::wstring_view buildFailedFlag<wchar_t>() {
    return L"--build-failed";
}

} // namespace detail

template <typename StringView>
LaunchArguments parseTeamAppLaunchArguments(const std::vector<StringView>& args) {
    using CharT = typename StringView::value_type;
    const auto is_flag = [](StringView value) {
        return value == detail::restoreRunFlag<CharT>() ||
               value == detail::buildFailedFlag<CharT>();
    };

    LaunchArguments parsed;
    for (std::size_t index = 0; index < args.size(); ++index) {
        const auto current = args[index];
        if (current == detail::restoreRunFlag<CharT>()) {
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
        }
    }
    return parsed;
}

} // namespace team_app
