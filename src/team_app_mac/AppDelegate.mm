#import "AppDelegate.h"
#import "TeamAppWindowController.h"

#include <cstdlib>
#include <string_view>

namespace {

BOOL BackgroundLaunchModeEnabled() {
    const char* env = std::getenv("WIZARD_TEAM_APP_NO_ACTIVATE");
    return env != nullptr && std::string_view(env) == "1";
}

}  // namespace

@implementation AppDelegate

- (instancetype)init {
    self = [super init];
    if (!self) {
        return nil;
    }
    backgroundLaunchMode_ = BackgroundLaunchModeEnabled();
    launchTeamModeOverride_ = TeamAppLaunchTeamModeNone;
    return self;
}

- (void)dealloc {
    [launchRestorePath_ release];
    [mainWindowController_ release];
    [super dealloc];
}

- (void)setLaunchRestorePath:(NSString* _Nullable)path {
    if (launchRestorePath_ == path) {
        return;
    }
    [launchRestorePath_ release];
    launchRestorePath_ = [path copy];
}

- (void)setLaunchTeamModeOverride:(TeamAppLaunchTeamMode)mode {
    launchTeamModeOverride_ = mode;
}

- (void)clearLaunchTeamModeOverride {
    launchTeamModeOverride_ = TeamAppLaunchTeamModeNone;
}

- (void)ensureMainWindowController {
    if (mainWindowController_ == nil) {
        mainWindowController_ = [[TeamAppWindowController alloc] init];
    }
}

- (void)applicationDidFinishLaunching:(NSNotification*)notification {
    (void)notification;

    [self ensureMainWindowController];

    // Apply team-mode CLI override BEFORE first presentation so the
    // controller's initial layout reflects the requested mode.
    if (launchTeamModeOverride_ != TeamAppLaunchTeamModeNone) {
        [mainWindowController_ setLaunchTeamModeOverride:launchTeamModeOverride_];
    }

    NSWindow* window = [mainWindowController_ window];
    if (backgroundLaunchMode_) {
        [window orderFront:self];
    } else {
        [mainWindowController_ showWindow:self];
        [window makeKeyAndOrderFront:self];
        [NSApp activateIgnoringOtherApps:YES];
    }
    if (launchRestorePath_ != nil && [launchRestorePath_ length] > 0) {
        [mainWindowController_ restoreFromLaunchPath:launchRestorePath_];
    }
}

- (BOOL)applicationShouldHandleReopen:(NSApplication*)sender hasVisibleWindows:(BOOL)flag {
    (void)sender;
    [self ensureMainWindowController];
    if (!flag) {
        NSWindow* window = [mainWindowController_ window];
        if (backgroundLaunchMode_) {
            [window orderFront:self];
        } else {
            [mainWindowController_ showWindow:self];
            [window makeKeyAndOrderFront:self];
        }
    }
    return YES;
}

- (BOOL)applicationShouldTerminateAfterLastWindowClosed:(NSApplication*)sender {
    (void)sender;
    return YES;
}

- (void)applicationWillTerminate:(NSNotification*)notification {
    (void)notification;
    if (mainWindowController_ != nil) {
        [mainWindowController_ prepareForApplicationTermination];
    }
}

@end
