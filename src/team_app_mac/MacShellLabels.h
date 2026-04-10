#pragma once

#import <Foundation/Foundation.h>

NS_ASSUME_NONNULL_BEGIN

@interface MacShellLabels : NSObject

+ (NSString*)defaultWindowTitle;
+ (NSString*)defaultSessionTitle;
// Mirrors Win32 caption behavior:
// default caption uses "Wizard Erasmus - Team Orchestrator"
// active session caption uses "<session> - Wizard Erasmus"
+ (NSString*)windowTitleForSessionTitle:(nullable NSString*)sessionTitle;

+ (NSString*)taskPromptLabel;
+ (NSString*)taskPromptHint;
+ (NSString*)goButtonLabel;
+ (NSString*)restoreButtonLabel;
+ (NSString*)restoreDialogTitle;
+ (NSString*)launcherLabel;
+ (NSString*)teamModeLabel;
+ (NSArray<NSString*>*)teamModeOptions;
+ (NSArray<NSString*>*)launcherOptions;
+ (NSString*)fenrusLabel;
+ (NSArray<NSString*>*)fenrusLauncherOptions;
+ (NSString*)dangerousModeLabel;
+ (NSString*)commandOverrideLabel;
+ (NSString*)commandOverridePlaceholder;

// The Win32 tree view has no dedicated static caption, so the placeholder
// shell uses the existing session-title and agent-count strings instead.
+ (NSString*)sidebarTitleLabel;
+ (NSString*)sidebarAgentsLabel;

+ (NSString*)chatTabLabel;
+ (NSString*)terminalsTabLabel;
+ (NSString*)summaryTabLabel;
+ (NSString*)chatHintLabel;
+ (NSString*)chatSendLabel;
+ (NSString*)terminalMetaPlaceholder;
+ (NSArray<NSString*>*)terminalModeOptions;
+ (NSString*)terminalTraceLabel;
+ (NSString*)terminalHintLabel;
+ (NSString*)terminalSendLabel;
+ (NSString*)summaryBodyTitle;
+ (NSString*)summaryWaitingText;

+ (NSString*)readyStatusText;
+ (NSString*)planningStatusText;
+ (NSString*)executionStatusText;
+ (NSString*)synthesisStatusText;
+ (NSString*)validationStatusText;
+ (NSString*)completeStatusText;
+ (NSString*)defaultAgentStatusText;
+ (NSString*)defaultMetaStatusText;
+ (NSArray<NSString*>*)defaultStatusStripTexts;

@end

NS_ASSUME_NONNULL_END
