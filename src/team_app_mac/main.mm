#import <AppKit/AppKit.h>

#import "AppDelegate.h"
#import "TeamAppWindowController.h"

#include "launch_args.h"
#include "platform_utils.h"

#include <atomic>
#include <exception>
#include <filesystem>
#include <fstream>
#include <nlohmann/json.hpp>
#include <string_view>
#include <vector>

namespace {

using json = nlohmann::json;

constexpr const char* kCrashRunArtifactDirEnv = "WIZARD_TEAM_APP_RUN_ARTIFACT_DIR";
constexpr const char* kCrashRestoreStatePathEnv = "WIZARD_TEAM_APP_RESTORE_STATE_PATH";
constexpr const char* kCrashRunLogPathEnv = "WIZARD_TEAM_APP_RUN_LOG_PATH";
constexpr const char* kCrashEventsPathEnv = "WIZARD_TEAM_APP_EVENTS_PATH";
constexpr const char* kCrashSessionIdEnv = "WIZARD_TEAM_APP_SESSION_ID";
constexpr const char* kCrashSessionTitleEnv = "WIZARD_TEAM_APP_SESSION_TITLE";
constexpr const char* kCrashPhaseEnv = "WIZARD_TEAM_APP_PHASE";
constexpr const char* kCrashCurrentTabEnv = "WIZARD_TEAM_APP_CURRENT_TAB";
constexpr const char* kCrashSelectedAgentEnv = "WIZARD_TEAM_APP_SELECTED_AGENT_ID";
constexpr const char* kCrashSelectedTerminalAgentEnv = "WIZARD_TEAM_APP_SELECTED_TERMINAL_AGENT_ID";

std::atomic_flag gCrashDiagnosticsWritten = ATOMIC_FLAG_INIT;

std::string ReadEnv(const char* key) {
    if (key == nullptr) {
        return {};
    }
    if (const char* value = std::getenv(key)) {
        return value;
    }
    return {};
}

std::string ToStdString(NSString* value) {
    if (value == nil) {
        return {};
    }
    const char* utf8 = [value UTF8String];
    return utf8 ? std::string(utf8) : std::string{};
}

std::filesystem::path PathFromEnv(const char* key) {
    const std::string value = ReadEnv(key);
    if (value.empty()) {
        return {};
    }
    return std::filesystem::u8path(value);
}

void AppendJsonLine(const std::filesystem::path& path, const json& payload) {
    if (path.empty()) {
        return;
    }
    std::error_code ec;
    std::filesystem::create_directories(path.parent_path(), ec);
    std::ofstream out(path, std::ios::binary | std::ios::app);
    if (!out) {
        return;
    }
    out << payload.dump() << '\n';
}

void AppendTextLine(const std::filesystem::path& path, const std::string& text) {
    if (path.empty()) {
        return;
    }
    std::error_code ec;
    std::filesystem::create_directories(path.parent_path(), ec);
    std::ofstream out(path, std::ios::binary | std::ios::app);
    if (!out) {
        return;
    }
    out << text << '\n';
}

json BuildCallStackJson(NSArray<NSString*>* symbols) {
    json stack = json::array();
    if (symbols == nil) {
        return stack;
    }
    for (NSString* symbol in symbols) {
        stack.push_back(ToStdString(symbol));
    }
    return stack;
}

json BuildCrashContextJson() {
    json context{
        {"session_id", ReadEnv(kCrashSessionIdEnv)},
        {"session_title", ReadEnv(kCrashSessionTitleEnv)},
        {"phase", ReadEnv(kCrashPhaseEnv)},
        {"run_artifact_dir", ReadEnv(kCrashRunArtifactDirEnv)},
        {"restore_state_path", ReadEnv(kCrashRestoreStatePathEnv)},
        {"run_log_path", ReadEnv(kCrashRunLogPathEnv)},
        {"events_path", ReadEnv(kCrashEventsPathEnv)},
        {"selected_agent_id", ReadEnv(kCrashSelectedAgentEnv)},
        {"selected_terminal_agent_id", ReadEnv(kCrashSelectedTerminalAgentEnv)},
        {"bundle_path", ToStdString([[NSBundle mainBundle] bundlePath])},
        {"executable_path", team_app::currentExecutablePathPortable().string()},
    };
    const std::string current_tab = ReadEnv(kCrashCurrentTabEnv);
    if (!current_tab.empty()) {
        context["current_tab"] = current_tab;
    }
    return context;
}

std::string ProblemSummary(const json& payload) {
    std::string summary = payload.value("exception_kind", std::string("unknown"));
    if (payload.contains("exception_name")) {
        summary += " name=" + payload.value("exception_name", std::string{});
    }
    if (payload.contains("exception_reason")) {
        summary += " reason=" + payload.value("exception_reason", std::string{});
    } else if (payload.contains("exception_message")) {
        summary += " reason=" + payload.value("exception_message", std::string{});
    }
    return summary;
}

void WriteCrashDiagnostics(json payload) {
    if (gCrashDiagnosticsWritten.test_and_set()) {
        return;
    }

    payload["timestamp"] = team_app::localTimestampForFilenamePortable(true);
    payload["pid"] = team_app::currentProcessIdPortable();
    payload["monotonic_tick_ms"] = team_app::monotonicTickMs();
    payload["context"] = BuildCrashContextJson();

    const std::filesystem::path run_artifact_dir = PathFromEnv(kCrashRunArtifactDirEnv);
    if (run_artifact_dir.empty()) {
        return;
    }

    std::error_code ec;
    std::filesystem::create_directories(run_artifact_dir, ec);

    const std::filesystem::path exception_path = run_artifact_dir / "uncaught_exception.json";
    {
        std::ofstream out(exception_path, std::ios::binary | std::ios::trunc);
        if (out) {
            out << payload.dump(2) << '\n';
        }
    }

    AppendTextLine(run_artifact_dir / "problems.log",
                   payload.value("timestamp", std::string{}) + " " + ProblemSummary(payload));

    json run_event{
        {"ts", team_app::monotonicTickMs()},
        {"event", "uncaught_exception"},
        {"pid", team_app::currentProcessIdPortable()},
        {"phase", ReadEnv(kCrashPhaseEnv)},
        {"session_id", ReadEnv(kCrashSessionIdEnv)},
        {"detail", ProblemSummary(payload)},
    };
    AppendJsonLine(PathFromEnv(kCrashRunLogPathEnv), run_event);

    json transient_event{
        {"ts", team_app::monotonicTickMs()},
        {"type", "uncaught_exception"},
        {"pid", team_app::currentProcessIdPortable()},
        {"session_id", ReadEnv(kCrashSessionIdEnv)},
        {"phase", ReadEnv(kCrashPhaseEnv)},
        {"detail", ProblemSummary(payload)},
    };
    AppendJsonLine(PathFromEnv(kCrashEventsPathEnv), transient_event);
}

[[noreturn]] void TeamAppTerminateHandler() {
    @autoreleasepool {
        json payload{
            {"exception_kind", "std_terminate"},
            {"call_stack_symbols", BuildCallStackJson([NSThread callStackSymbols])},
        };
        if (std::exception_ptr current = std::current_exception()) {
            try {
                std::rethrow_exception(current);
            } catch (const std::exception& exception) {
                payload["exception_message"] = exception.what();
            } catch (...) {
                payload["exception_message"] = "non-std exception";
            }
        } else {
            payload["exception_message"] = "terminate called without active exception";
        }
        WriteCrashDiagnostics(std::move(payload));
    }
    std::abort();
}

}  // namespace

int main(int argc, const char* argv[]) {
    std::set_terminate(TeamAppTerminateHandler);
    @autoreleasepool {
        try {
            std::vector<std::string_view> args;
            args.reserve(static_cast<std::size_t>(argc > 0 ? argc - 1 : 0));
            for (int index = 1; index < argc; ++index) {
                args.emplace_back(argv[index] ? argv[index] : "");
            }
            const auto launch_args = team_app::parseTeamAppLaunchArguments(args);

            NSApplication* app = [NSApplication sharedApplication];
            [app setActivationPolicy:NSApplicationActivationPolicyRegular];

            AppDelegate* delegate = nil;
            @try {
                delegate = [[AppDelegate alloc] init];
                if (!launch_args.restore_run_path.empty()) {
                    const std::string restore_path = launch_args.restore_run_path.string();
                    [delegate setLaunchRestorePath:[NSString stringWithUTF8String:restore_path.c_str()]];
                }
                if (launch_args.team_mode.has_value()) {
                    TeamAppLaunchTeamMode mode = TeamAppLaunchTeamModeNone;
                    switch (*launch_args.team_mode) {
                        case team_app::TeamMode::Simple:
                            mode = TeamAppLaunchTeamModeSimple;
                            break;
                        case team_app::TeamMode::Full:
                            mode = TeamAppLaunchTeamModeFull;
                            break;
                    }
                    [delegate setLaunchTeamModeOverride:mode];
                }
                [app setDelegate:delegate];
                [app run];
            } @catch (NSException* exception) {
                WriteCrashDiagnostics(json{
                    {"exception_kind", "ns_exception"},
                    {"exception_name", ToStdString(exception.name)},
                    {"exception_reason", ToStdString(exception.reason)},
                    {"call_stack_symbols", BuildCallStackJson(exception.callStackSymbols)},
                });
                @throw;
            } @finally {
                [delegate release];
            }
        } catch (const std::exception& exception) {
            WriteCrashDiagnostics(json{
                {"exception_kind", "std_exception"},
                {"exception_message", exception.what()},
                {"call_stack_symbols", BuildCallStackJson([NSThread callStackSymbols])},
            });
            throw;
        } catch (...) {
            WriteCrashDiagnostics(json{
                {"exception_kind", "unknown_cpp_exception"},
                {"exception_message", "unknown non-NSException escaped main"},
                {"call_stack_symbols", BuildCallStackJson([NSThread callStackSymbols])},
            });
            throw;
        }
    }
    return 0;
}
