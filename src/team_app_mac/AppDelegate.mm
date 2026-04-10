#import "AppDelegate.h"
#import "TeamAppWindowController.h"

@implementation AppDelegate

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
    [mainWindowController_ showWindow:self];
    [[mainWindowController_ window] makeKeyAndOrderFront:self];
    [NSApp activateIgnoringOtherApps:YES];
}

- (BOOL)applicationShouldHandleReopen:(NSApplication*)sender hasVisibleWindows:(BOOL)flag {
    (void)sender;
    [self ensureMainWindowController];
    if (!flag) {
        [mainWindowController_ showWindow:self];
        [[mainWindowController_ window] makeKeyAndOrderFront:self];
    }
    return YES;
}

- (BOOL)applicationShouldTerminateAfterLastWindowClosed:(NSApplication*)sender {
    (void)sender;
    return YES;
}

@end
