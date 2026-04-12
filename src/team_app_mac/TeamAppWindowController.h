#pragma once

#import <AppKit/AppKit.h>

NS_ASSUME_NONNULL_BEGIN

// Launch-time team mode override.  Maps to the C++ team_app::TeamMode enum
// without requiring callers to include any C++ headers.
//
//   None   — no CLI override; the controller uses its built-in default (Full).
//   Simple — force Simple mode at startup (--team-mode=simple).
//   Full   — force Full mode at startup  (--team-mode=full).
typedef NS_ENUM(NSInteger, TeamAppLaunchTeamMode) {
    TeamAppLaunchTeamModeNone   = 0,
    TeamAppLaunchTeamModeSimple = 1,
    TeamAppLaunchTeamModeFull   = 2,
};

// Shared public controller contract for the macOS Team App shell.
// Keep the concrete implementation in the build-wired AppKit source so the
// target owns exactly one TeamAppWindowController definition.
@interface TeamAppWindowController : NSWindowController

- (instancetype)init NS_DESIGNATED_INITIALIZER;
- (instancetype)initWithWindow:(nullable NSWindow*)window NS_UNAVAILABLE;
- (instancetype)initWithCoder:(NSCoder*)coder NS_UNAVAILABLE;

- (void)prepareForApplicationTermination;
- (void)restoreFromLaunchPath:(NSString*)path;

// Apply a CLI team-mode override parsed from --team-mode=simple|full.
//
// Contract:
//   • Call BEFORE the window is presented (before -showWindow: / -makeKeyAndOrderFront:).
//   • One-shot: the override is consumed during the first startup layout pass.
//     After consumption the user's manual combo-box selection is authoritative.
//   • Passing TeamAppLaunchTeamModeNone is a no-op (equivalent to not calling).
//   • Synchronises both internal shell state (selected_run_mode_) and the
//     visible popup selection so UI and logic agree from the first frame.
- (void)setLaunchTeamModeOverride:(TeamAppLaunchTeamMode)mode;

@end

NS_ASSUME_NONNULL_END
