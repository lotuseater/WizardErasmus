#pragma once

#ifdef __OBJC__
#import <AppKit/AppKit.h>

@interface WizardTeamTerminalView : NSView
- (void)configureWithTitle:(NSString*)titleText bodyText:(NSString*)bodyText;
- (NSDictionary<NSString*, NSNumber*>*)automationMetrics;
@end

#endif
