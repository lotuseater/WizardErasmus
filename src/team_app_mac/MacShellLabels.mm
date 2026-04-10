#import "MacShellLabels.h"

namespace {

constexpr NSUInteger kWindowCaptionSessionChars = 72;

NSString* EllipsizeWindowCaptionTitle(NSString* title) {
    if (title.length <= kWindowCaptionSessionChars) {
        return title;
    }
    return [[title substringToIndex:kWindowCaptionSessionChars - 3] stringByAppendingString:@"..."];
}

}  // namespace

@implementation MacShellLabels

+ (NSString*)defaultWindowTitle {
    return @"Wizard Erasmus - Team Orchestrator";
}

+ (NSString*)defaultSessionTitle {
    return @"New Team Session";
}

+ (NSString*)windowTitleForSessionTitle:(nullable NSString*)sessionTitle {
    NSString* title = sessionTitle ?: @"";
    if (title.length == 0) {
        return [self defaultWindowTitle];
    }
    return [NSString stringWithFormat:@"%@ - Wizard Erasmus", EllipsizeWindowCaptionTitle(title)];
}

+ (NSString*)taskPromptLabel {
    return @"Task Prompt";
}

+ (NSString*)taskPromptHint {
    return @"Enter sends. Shift+Enter adds a newline.";
}

+ (NSString*)goButtonLabel {
    return @"Go";
}

+ (NSString*)restoreButtonLabel {
    return @"Restore...";
}

+ (NSString*)restoreDialogTitle {
    return @"Restore Session";
}

+ (NSString*)launcherLabel {
    return @"Launcher";
}

+ (NSString*)teamModeLabel {
    return @"Team Mode";
}

+ (NSArray<NSString*>*)teamModeOptions {
    return @[ @"Simple", @"Full" ];
}

+ (NSArray<NSString*>*)launcherOptions {
    return @[
        @"Claude Code",
        @"Codex",
        @"Claude (legacy)",
        @"Custom (legacy)",
        @"Gemini"
    ];
}

+ (NSString*)fenrusLabel {
    return @"Fenrus";
}

+ (NSArray<NSString*>*)fenrusLauncherOptions {
    return @[
        @"Default",
        @"Claude Code",
        @"Codex",
        @"Claude (legacy)",
        @"Custom (legacy)",
        @"Gemini"
    ];
}

+ (NSString*)dangerousModeLabel {
    return @"Dangerous mode";
}

+ (NSString*)commandOverrideLabel {
    return @"Command Override";
}

+ (NSString*)commandOverridePlaceholder {
    return @"Optional launch command override, e.g. codex.exe or python wrapper";
}

+ (NSString*)sidebarTitleLabel {
    return @"Team Tree";
}

+ (NSString*)sidebarAgentsLabel {
    return @"Select an agent to inspect terminals and live state.";
}

+ (NSString*)chatTabLabel {
    return @"Chat";
}

+ (NSString*)terminalsTabLabel {
    return @"Terminals";
}

+ (NSString*)summaryTabLabel {
    return @"Summary";
}

+ (NSString*)chatHintLabel {
    return @"Chat  Enter sends. Shift+Enter adds a newline.";
}

+ (NSString*)chatSendLabel {
    return @"Send";
}

+ (NSString*)terminalMetaPlaceholder {
    return @"Select an agent to open a richer terminal view.";
}

+ (NSArray<NSString*>*)terminalModeOptions {
    return @[ @"Raw", @"Mixed", @"Readable" ];
}

+ (NSString*)terminalTraceLabel {
    return @"Show Trace";
}

+ (NSString*)terminalHintLabel {
    return @"Terminals  Enter sends. Shift+Enter adds a newline.";
}

+ (NSString*)terminalSendLabel {
    return @"Send";
}

+ (NSString*)summaryBodyTitle {
    return @"Summary";
}

+ (NSString*)summaryWaitingText {
    return @"Waiting for the current team run to finish. Start a task or restore a session to populate the structured summary.";
}

+ (NSString*)readyStatusText {
    return @"Ready";
}

+ (NSString*)planningStatusText {
    return @"Planning phase";
}

+ (NSString*)executionStatusText {
    return @"Execution phase";
}

+ (NSString*)synthesisStatusText {
    return @"Synthesis phase";
}

+ (NSString*)validationStatusText {
    return @"Validation phase";
}

+ (NSString*)completeStatusText {
    return @"Complete";
}

+ (NSString*)defaultAgentStatusText {
    return @"0 agents";
}

+ (NSString*)defaultMetaStatusText {
    return @"MCP: not_checked  Trust: not_checked";
}

+ (NSArray<NSString*>*)defaultStatusStripTexts {
    return @[
        [self readyStatusText],
        [self defaultAgentStatusText],
        [self defaultMetaStatusText]
    ];
}

@end
