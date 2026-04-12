#pragma once

#import <AppKit/AppKit.h>
#import "TeamAppWindowController.h"

@interface AppDelegate : NSObject <NSApplicationDelegate> {
@private
    TeamAppWindowController* mainWindowController_;
    BOOL backgroundLaunchMode_;
    NSString* launchRestorePath_;
    TeamAppLaunchTeamMode launchTeamModeOverride_;
}

- (void)setLaunchRestorePath:(nullable NSString*)path;

// Launch-time team mode override.  Call before -applicationDidFinishLaunching:.
// Passing TeamAppLaunchTeamModeNone (or calling -clearLaunchTeamModeOverride)
// means no override — the controller uses its built-in default.
- (void)setLaunchTeamModeOverride:(TeamAppLaunchTeamMode)mode;
- (void)clearLaunchTeamModeOverride;

@end
