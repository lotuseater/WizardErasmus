#pragma once

#import <AppKit/AppKit.h>

NS_ASSUME_NONNULL_BEGIN

// Shared public controller contract for the macOS Team App shell.
// Keep the concrete implementation in the build-wired AppKit source so the
// target owns exactly one TeamAppWindowController definition.
@interface TeamAppWindowController : NSWindowController

- (instancetype)init NS_DESIGNATED_INITIALIZER;
- (instancetype)initWithWindow:(nullable NSWindow*)window NS_UNAVAILABLE;
- (instancetype)initWithCoder:(NSCoder*)coder NS_UNAVAILABLE;

- (void)prepareForApplicationTermination;
- (void)restoreFromLaunchPath:(NSString*)path;

@end

NS_ASSUME_NONNULL_END
