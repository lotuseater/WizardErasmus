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
    return self;
}

- (void)dealloc {
    [mainWindowController_ release];
    [super dealloc];
}

- (void)ensureMainWindowController {
    if (mainWindowController_ == nil) {
        mainWindowController_ = [[TeamAppWindowController alloc] init];
    }
}

- (void)applicationDidFinishLaunching:(NSNotification*)notification {
    (void)notification;

    [self ensureMainWindowController];
    NSWindow* window = [mainWindowController_ window];
    if (backgroundLaunchMode_) {
        [window orderFront:self];
    } else {
        [mainWindowController_ showWindow:self];
        [window makeKeyAndOrderFront:self];
        [NSApp activateIgnoringOtherApps:YES];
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

@end
