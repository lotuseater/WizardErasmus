#import <AppKit/AppKit.h>

#import "AppDelegate.h"

#include "launch_args.h"

#include <string_view>
#include <vector>

int main(int argc, const char* argv[]) {
    @autoreleasepool {
        std::vector<std::string_view> args;
        args.reserve(static_cast<std::size_t>(argc > 0 ? argc - 1 : 0));
        for (int index = 1; index < argc; ++index) {
            args.emplace_back(argv[index] ? argv[index] : "");
        }
        const auto launch_args = team_app::parseTeamAppLaunchArguments(args);

        NSApplication* app = [NSApplication sharedApplication];
        [app setActivationPolicy:NSApplicationActivationPolicyRegular];

        AppDelegate* delegate = [[AppDelegate alloc] init];
        if (!launch_args.restore_run_path.empty()) {
            const std::string restore_path = launch_args.restore_run_path.string();
            [delegate setLaunchRestorePath:[NSString stringWithUTF8String:restore_path.c_str()]];
        }
        [app setDelegate:delegate];
        [app run];
        [delegate release];
    }

    return 0;
}
