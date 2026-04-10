#pragma once

#import <AppKit/AppKit.h>

@class TeamAppWindowController;

@interface AppDelegate : NSObject <NSApplicationDelegate> {
@private
    TeamAppWindowController* mainWindowController_;
    BOOL backgroundLaunchMode_;
}

@end
