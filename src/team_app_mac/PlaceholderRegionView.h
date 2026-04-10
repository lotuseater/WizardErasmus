#pragma once

#import <AppKit/AppKit.h>

NS_ASSUME_NONNULL_BEGIN

@interface PlaceholderRegionView : NSView

@property(nonatomic, copy) NSString* titleText;
@property(nonatomic, copy, nullable) NSString* detailText;
@property(nonatomic, strong, readonly) NSTextField* titleLabel;
@property(nonatomic, strong, readonly) NSTextField* detailLabel;
@property(nonatomic, strong, readonly) NSView* contentView;

- (instancetype)initWithTitle:(NSString*)title
                   detailText:(nullable NSString*)detailText NS_DESIGNATED_INITIALIZER;
- (instancetype)initWithFrame:(NSRect)frameRect NS_UNAVAILABLE;
- (instancetype)initWithCoder:(NSCoder*)coder NS_UNAVAILABLE;

@end

NS_ASSUME_NONNULL_END
