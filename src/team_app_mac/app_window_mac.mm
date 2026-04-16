#import <AppKit/AppKit.h>
#import <ApplicationServices/ApplicationServices.h>
#import <UniformTypeIdentifiers/UniformTypeIdentifiers.h>

#import "MacShellLabels.h"
#import "PlaceholderRegionView.h"
#import "TeamAppWindowController.h"
#import "app_window_mac.h"
#import "terminal_view_mac.h"

#include "agent_process_mac.h"
#include "automation_controller.h"
#include "command_result.h"
#include "environment_service.h"
#include "launch_profile_utils.h"
#include "local_environment_note.h"
#include "platform_utils.h"
#include "session_restore_service.h"
#include "task_project_path.h"
#include "team_prompt_builder.h"
#include "team_shell_presentation.h"
#include "team_shell_preview.h"
#include "team_types.h"
#include "team_workflow_controller.h"
#include "team_workflow_delegate.h"

#include <algorithm>
#include <cmath>
#include <cstdlib>
#include <filesystem>
#include <cstdio>
#include <fstream>
#include <future>
#include <map>
#include <memory>
#include <mutex>
#include <optional>
#include <sstream>
#include <string>
#include <vector>

@class TeamAppWindowController;

@interface TeamAppWindowController (AutomationSync)
- (void)applyAutomationText:(NSString*)text forControl:(NSString*)control;
- (void)applyAutomationComboIndex:(NSInteger)index forControl:(NSString*)control;
- (void)applyAutomationCheckState:(BOOL)checked forControl:(NSString*)control;
- (void)applyAutomationTabIndex:(NSInteger)index forControl:(NSString*)control;
- (void)applyAutomationSelectedAgentId:(NSString*)agentId;
- (BOOL)captureAutomationWindowToPath:(NSString*)path
                                error:(NSString* _Nullable * _Nullable)error;
- (NSDictionary<NSString*, NSNumber*>*)automationViewMetricsForControl:(NSString*)control
                                                                 error:(NSString* _Nullable * _Nullable)error;
@end

namespace {

using json = nlohmann::json;

std::string BuildSidebarTreeText(const std::vector<team_app::AgentPreview>& previews);

std::string jsonStringField(const json& payload,
                            std::initializer_list<const char*> keys) {
    for (const char* key : keys) {
        if (!payload.contains(key) || !payload[key].is_string()) {
            continue;
        }
        std::string value = team_app::trimCopy(payload[key].get<std::string>());
        if (!value.empty()) {
            return value;
        }
    }
    return {};
}

constexpr CGFloat kWindowWidth = 1100.0;
constexpr CGFloat kWindowHeight = 864.0;
constexpr CGFloat kMargin = 18.0;
constexpr CGFloat kToolbarHeight = 8.0;
constexpr CGFloat kSidebarWidth = 260.0;
constexpr CGFloat kSidebarArtHeight = 176.0;
constexpr CGFloat kStatusHeight = 30.0;

NSColor* WizardColor(CGFloat red, CGFloat green, CGFloat blue, CGFloat alpha = 1.0) {
    return [NSColor colorWithCalibratedRed:red / 255.0
                                     green:green / 255.0
                                      blue:blue / 255.0
                                     alpha:alpha];
}

NSColor* AppBackgroundColor() { return WizardColor(0.0, 0.0, 0.0); }
NSColor* PanelBackgroundColor() { return WizardColor(10.0, 10.0, 14.0); }
NSColor* PanelBorderColor() { return WizardColor(76.0, 76.0, 76.0); }
NSColor* EditBackgroundColor() { return WizardColor(18.0, 18.0, 18.0); }
NSColor* AccentColor() { return WizardColor(255.0, 253.0, 85.0); }
NSColor* LabelColor() { return WizardColor(255.0, 0.0, 255.0); }
NSColor* TextColor() { return WizardColor(0.0, 232.0, 232.0); }
NSColor* DimColor() { return WizardColor(150.0, 150.0, 118.0); }
NSColor* StatusBackgroundColor() { return WizardColor(8.0, 16.0, 18.0); }

std::string BuildAgentPreviewSignature(const std::vector<team_app::AgentPreview>& previews);
std::vector<std::string> FlattenTerminalAgentIds(const std::vector<team_app::AgentPreview>& previews);
NSInteger ComboIndexForLaunchPreset(LaunchPreset preset);
NSInteger ComboIndexForFenrusOverride(const std::optional<LaunchPreset>& preset);
team_app::TeamRunMode RunModeFromPopupTitle(NSString* title);
team_app::TerminalPresentationMode TerminalModeFromPopupTitle(NSString* title);
NSString* PopupTitleForTerminalMode(team_app::TerminalPresentationMode mode);

NSDictionary<NSString*, NSNumber*>* MetricsForTextView(NSTextView* textView, NSScrollView* scrollView) {
    if (textView == nil || scrollView == nil) {
        return @{
            @"first_visible_line" : @0,
            @"total_lines" : @0,
            @"pinned_to_bottom" : @YES,
        };
    }

    NSLayoutManager* layoutManager = textView.layoutManager;
    NSTextContainer* textContainer = textView.textContainer;
    NSString* content = textView.string ?: @"";
    NSUInteger totalLines = 0;
    if ([content length] != 0) {
        totalLines = 1;
        for (NSUInteger i = 0; i < [content length]; ++i) {
            if ([content characterAtIndex:i] == '\n') {
                ++totalLines;
            }
        }
    }

    NSUInteger firstVisibleLine = 0;
    if (layoutManager != nil && textContainer != nil) {
        const NSRect visibleRect = [[scrollView contentView] documentVisibleRect];
        const NSRange glyphRange =
            [layoutManager glyphRangeForBoundingRect:visibleRect inTextContainer:textContainer];
        const NSRange charRange =
            [layoutManager characterRangeForGlyphRange:glyphRange actualGlyphRange:nullptr];
        const NSUInteger prefixLength = MIN(charRange.location, [content length]);
        for (NSUInteger i = 0; i < prefixLength; ++i) {
            if ([content characterAtIndex:i] == '\n') {
                ++firstVisibleLine;
            }
        }
    }

    const NSRect visibleRect = [[scrollView contentView] documentVisibleRect];
    const CGFloat visibleBottom = NSMaxY(visibleRect);
    const CGFloat contentBottom = NSMaxY(textView.bounds);
    const BOOL pinnedToBottom = contentBottom <= 0.0 || (contentBottom - visibleBottom) <= 2.0;

    return @{
        @"first_visible_line" : @(firstVisibleLine),
        @"total_lines" : @(totalLines),
        @"pinned_to_bottom" : @(pinnedToBottom),
    };
}

void StylePanel(NSView* view, NSColor* fill, NSColor* border) {
    view.wantsLayer = YES;
    view.layer.backgroundColor = fill.CGColor;
    view.layer.borderColor = border.CGColor;
    view.layer.borderWidth = 1.0;
    view.layer.cornerRadius = 0.0;
}

NSFont* TitleFont() {
    return [NSFont fontWithName:@"Avenir Next Condensed Demi Bold" size:18.0] ?:
           [NSFont boldSystemFontOfSize:18.0];
}

NSFont* HeaderFont() {
    return [NSFont fontWithName:@"Avenir Next Demi Bold" size:14.0] ?:
           [NSFont boldSystemFontOfSize:14.0];
}

NSFont* BodyFont() { return [NSFont systemFontOfSize:13.0]; }
NSFont* MonoFont() { return [NSFont monospacedSystemFontOfSize:13.0 weight:NSFontWeightRegular]; }

NSColor* ControlFillColor() { return WizardColor(17.0, 17.0, 17.0); }
NSColor* ControlBorderColor() { return WizardColor(188.0, 188.0, 188.0, 0.9); }
NSColor* ActionFillColor() { return WizardColor(38.0, 32.0, 10.0); }
NSColor* ActionBorderColor() { return WizardColor(180.0, 152.0, 48.0); }
NSColor* PaneBorderColor() { return WizardColor(0.0, 176.0, 190.0); }
NSColor* TabHeaderBackgroundColor() { return WizardColor(12.0, 14.0, 18.0); }
NSColor* ChromePanelFillColor() { return WizardColor(18.0, 18.0, 22.0); }
NSColor* DividerColor() { return WizardColor(42.0, 84.0, 90.0); }

NSAttributedString* StyledControlTitle(NSString* text, NSColor* color, NSFont* font) {
    return [[[NSAttributedString alloc] initWithString:text ?: @""
                                            attributes:@{
                                                NSForegroundColorAttributeName : color,
                                                NSFontAttributeName : font ?: BodyFont(),
                                            }] autorelease];
}

NSTextField* MakeLabel(NSString* text, NSColor* color, NSFont* font) {
    NSTextField* label = [NSTextField labelWithString:text ?: @""];
    label.backgroundColor = [NSColor clearColor];
    label.textColor = color;
    label.font = font;
    label.lineBreakMode = NSLineBreakByTruncatingTail;
    return label;
}

NSTextField* MakeWrappedLabel(NSString* text, NSColor* color, NSFont* font) {
    NSTextField* label = [NSTextField labelWithString:text ?: @""];
    label.backgroundColor = [NSColor clearColor];
    label.textColor = color;
    label.font = font;
    label.lineBreakMode = NSLineBreakByWordWrapping;
    label.maximumNumberOfLines = 0;
    return label;
}

NSView* MakeChromePanel() {
    NSView* panel = [[[NSView alloc] initWithFrame:NSZeroRect] autorelease];
    StylePanel(panel, ChromePanelFillColor(), PaneBorderColor());
    return panel;
}

NSButton* MakeActionButton(NSString* title) {
    NSButton* button = [[[NSButton alloc] initWithFrame:NSZeroRect] autorelease];
    button.title = title ?: @"";
    button.font = HeaderFont();
    button.bezelStyle = NSBezelStyleRegularSquare;
    button.appearance = [NSAppearance appearanceNamed:NSAppearanceNameDarkAqua];
    button.bordered = NO;
    button.wantsLayer = YES;
    button.layer.backgroundColor = ActionFillColor().CGColor;
    button.layer.borderColor = ActionBorderColor().CGColor;
    button.layer.borderWidth = 1.0;
    button.layer.cornerRadius = 0.0;
    button.attributedTitle = StyledControlTitle(title, AccentColor(), HeaderFont());
    return button;
}

NSTextField* MakeInputField(NSString* placeholder) {
    NSTextField* field = [[[NSTextField alloc] initWithFrame:NSZeroRect] autorelease];
    field.placeholderString = placeholder ?: @"";
    field.drawsBackground = YES;
    field.backgroundColor = ControlFillColor();
    field.textColor = TextColor();
    field.font = BodyFont();
    field.bordered = NO;
    field.bezeled = NO;
    field.focusRingType = NSFocusRingTypeNone;
    field.appearance = [NSAppearance appearanceNamed:NSAppearanceNameDarkAqua];
    field.wantsLayer = YES;
    field.layer.backgroundColor = ControlFillColor().CGColor;
    field.layer.borderColor = ControlBorderColor().CGColor;
    field.layer.borderWidth = 1.0;
    field.layer.cornerRadius = 0.0;
    field.placeholderAttributedString = StyledControlTitle(placeholder, DimColor(), BodyFont());
    return field;
}

NSScrollView* MakeTextArea(NSTextView** outTextView, BOOL editable) {
    NSScrollView* scrollView = [[[NSScrollView alloc] initWithFrame:NSZeroRect] autorelease];
    scrollView.hasVerticalScroller = YES;
    scrollView.hasHorizontalScroller = NO;
    scrollView.borderType = NSNoBorder;
    scrollView.drawsBackground = YES;
    scrollView.backgroundColor = ControlFillColor();
    scrollView.appearance = [NSAppearance appearanceNamed:NSAppearanceNameDarkAqua];
    scrollView.wantsLayer = YES;
    scrollView.layer.backgroundColor = ControlFillColor().CGColor;
    scrollView.layer.borderColor = ControlBorderColor().CGColor;
    scrollView.layer.borderWidth = 1.0;
    scrollView.layer.cornerRadius = 0.0;

    NSTextView* textView = [[[NSTextView alloc] initWithFrame:NSZeroRect] autorelease];
    textView.editable = editable;
    textView.selectable = YES;
    textView.drawsBackground = YES;
    textView.backgroundColor = ControlFillColor();
    textView.textColor = TextColor();
    textView.font = MonoFont();
    textView.insertionPointColor = AccentColor();
    textView.verticallyResizable = YES;
    textView.horizontallyResizable = NO;
    textView.focusRingType = NSFocusRingTypeNone;
    textView.textContainerInset = NSMakeSize(8.0, 10.0);
    textView.minSize = NSMakeSize(0.0, 0.0);
    textView.maxSize = NSMakeSize(CGFLOAT_MAX, CGFLOAT_MAX);
    textView.autoresizingMask = NSViewWidthSizable;
    textView.frame = NSMakeRect(0.0, 0.0, 320.0, 120.0);
    NSTextContainer* textContainer = [textView textContainer];
    [textContainer setContainerSize:NSMakeSize(0.0, CGFLOAT_MAX)];
    [textContainer setWidthTracksTextView:YES];
    [textContainer setLineFragmentPadding:0.0];
    scrollView.documentView = textView;

    if (outTextView) {
        *outTextView = textView;
    }
    return scrollView;
}

NSScrollView* MakeOutlineArea(NSOutlineView** outOutlineView) {
    NSScrollView* scrollView = [[[NSScrollView alloc] initWithFrame:NSZeroRect] autorelease];
    scrollView.hasVerticalScroller = YES;
    scrollView.hasHorizontalScroller = NO;
    scrollView.borderType = NSNoBorder;
    scrollView.drawsBackground = YES;
    scrollView.backgroundColor = EditBackgroundColor();
    scrollView.appearance = [NSAppearance appearanceNamed:NSAppearanceNameDarkAqua];
    scrollView.wantsLayer = YES;
    scrollView.layer.backgroundColor = EditBackgroundColor().CGColor;
    scrollView.layer.borderColor = PaneBorderColor().CGColor;
    scrollView.layer.borderWidth = 1.0;
    scrollView.layer.cornerRadius = 0.0;

    NSOutlineView* outline = [[[NSOutlineView alloc] initWithFrame:NSZeroRect] autorelease];
    outline.frame = NSMakeRect(0.0, 0.0, 240.0, 240.0);
    outline.autoresizingMask = NSViewWidthSizable | NSViewHeightSizable;
    outline.headerView = nil;
    outline.rowHeight = 22.0;
    outline.indentationPerLevel = 14.0;
    outline.intercellSpacing = NSMakeSize(0.0, 2.0);
    if (@available(macOS 11.0, *)) {
        outline.style = NSTableViewStyleSourceList;
    }
    outline.focusRingType = NSFocusRingTypeNone;
    outline.backgroundColor = EditBackgroundColor();
    outline.appearance = [NSAppearance appearanceNamed:NSAppearanceNameDarkAqua];
    outline.autoresizesOutlineColumn = YES;
    outline.rowSizeStyle = NSTableViewRowSizeStyleDefault;

    NSTableColumn* column = [[[NSTableColumn alloc] initWithIdentifier:@"AgentColumn"] autorelease];
    column.resizingMask = NSTableColumnAutoresizingMask;
    column.width = 240.0;
    [outline addTableColumn:column];
    outline.outlineTableColumn = column;

    scrollView.documentView = outline;
    if (outOutlineView) {
        *outOutlineView = outline;
    }
    return scrollView;
}

void UpdateTextAreaDocumentLayout(NSScrollView* scrollView) {
    if (scrollView == nil) {
        return;
    }
    NSTextView* textView = (NSTextView*)scrollView.documentView;
    if (textView == nil) {
        return;
    }

    const NSSize contentSize = scrollView.contentSize;
    if (contentSize.width <= 1.0 || contentSize.height <= 1.0) {
        return;
    }

    NSTextContainer* textContainer = textView.textContainer;
    NSLayoutManager* layoutManager = textView.layoutManager;
    if (textContainer == nil || layoutManager == nil) {
        return;
    }

    textContainer.containerSize = NSMakeSize(contentSize.width, CGFLOAT_MAX);
    textContainer.widthTracksTextView = YES;
    [layoutManager ensureLayoutForTextContainer:textContainer];

    const NSRect usedRect = [layoutManager usedRectForTextContainer:textContainer];
    const CGFloat desiredHeight =
        MAX(contentSize.height,
            ceil(NSMaxY(usedRect) + textView.textContainerInset.height * 2.0 + 4.0));
    textView.frame = NSMakeRect(0.0, 0.0, contentSize.width, desiredHeight);
}

void RefreshPopupSelectionChrome(NSPopUpButton* popup) {
    if (popup == nil) {
        return;
    }
    for (NSMenuItem* item in popup.itemArray) {
        if (item.separatorItem) {
            continue;
        }
        item.attributedTitle = StyledControlTitle(item.title, TextColor(), BodyFont());
    }
    NSString* title = popup.selectedItem.title ?: popup.title ?: @"";
    popup.attributedTitle = StyledControlTitle(title, TextColor(), BodyFont());
}

void StylePopupButton(NSPopUpButton* popup) {
    popup.appearance = [NSAppearance appearanceNamed:NSAppearanceNameDarkAqua];
    popup.font = BodyFont();
    popup.contentTintColor = TextColor();
    popup.bezelStyle = NSBezelStyleRegularSquare;
    popup.bordered = NO;
    popup.wantsLayer = YES;
    popup.layer.backgroundColor = ControlFillColor().CGColor;
    popup.layer.borderColor = ControlBorderColor().CGColor;
    popup.layer.borderWidth = 1.0;
    popup.layer.cornerRadius = 0.0;
    RefreshPopupSelectionChrome(popup);
}

void StyleCheckButton(NSButton* button) {
    button.appearance = [NSAppearance appearanceNamed:NSAppearanceNameDarkAqua];
    button.contentTintColor = TextColor();
    button.font = BodyFont();
}

void StyleSegmentedControl(NSSegmentedControl* control, NSFont* font) {
    control.appearance = [NSAppearance appearanceNamed:NSAppearanceNameDarkAqua];
    control.trackingMode = NSSegmentSwitchTrackingSelectOne;
    control.segmentStyle = NSSegmentStyleRounded;
    control.font = font ?: BodyFont();
    control.controlSize = NSControlSizeRegular;
}

NSView* MakeDivider() {
    NSView* divider = [[[NSView alloc] initWithFrame:NSZeroRect] autorelease];
    divider.wantsLayer = YES;
    divider.layer.backgroundColor = DividerColor().CGColor;
    return divider;
}

NSString* ToNSString(const std::string& text) {
    return [NSString stringWithUTF8String:text.c_str()] ?: @"";
}

std::string ToStdString(NSString* text) {
    return text ? std::string([text UTF8String]) : std::string{};
}

NSString* ToolbarSessionTitle(const team_app::SessionPreview& preview) {
    if (preview.session_title.empty() || preview.agents.empty()) {
        return [MacShellLabels defaultSessionTitle];
    }
    NSString* primaryStatus = ToNSString(preview.primary_status);
    if ([primaryStatus localizedCaseInsensitiveContainsString:@"complete"]) {
        return @"Completed Team Session";
    }
    return @"Active Team Session";
}

NSString* ChatEmptyStateText() {
    return @"Leaders Chat will appear here after a run starts.\nPick a mode and launcher above, then press Go or restore a saved session.";
}

NSString* SidebarDetailText(const team_app::SessionPreview& preview) {
    if (preview.agents.empty()) {
        return @"Start a task or restore a session to populate the team tree.";
    }
    NSString* status = ToNSString(preview.primary_status);
    if (status.length == 0) {
        return [MacShellLabels sidebarAgentsLabel];
    }
    return status;
}

NSString* SidebarStatusBodyText(const team_app::SessionPreview& preview) {
    if (preview.agents.empty()) {
        return @"Erasmus plans and synthesizes.\nFenrus reviews and validates.\nRestore reopens live sessions.";
    }
    std::string body = team_app::trimCopy(preview.primary_status);
    const std::string detail = team_app::trimCopy(preview.secondary_status);
    if (!detail.empty()) {
        if (!body.empty()) {
            body += "\n";
        }
        body += detail;
    }
    if (!body.empty()) {
        body += "\n";
    }
    body += "Use Terminals to inspect agent output.";
    const std::string tree = team_app::trimCopy(BuildSidebarTreeText(preview.agents));
    if (!tree.empty()) {
        body += "\n\nTEAM TREE\n";
        body += tree;
    }
    return ToNSString(body);
}

std::string shellQuote(const std::string& text) {
    std::string quoted = "'";
    for (char ch : text) {
        if (ch == '\'') {
            quoted += "'\\''";
        } else {
            quoted.push_back(ch);
        }
    }
    quoted.push_back('\'');
    return quoted;
}

std::string detectLocalEnvironmentNote(const std::filesystem::path& repo_root) {
    return team_app::detectLocalEnvironmentNote(repo_root);
}

struct AutomationPermissionState {
    bool accessibility_granted = false;
    bool screen_recording_granted = true;

    bool ready() const {
        return accessibility_granted && screen_recording_granted;
    }
};

AutomationPermissionState queryAutomationPermissionState() {
    AutomationPermissionState state;
    state.accessibility_granted = AXIsProcessTrusted();
    if (@available(macOS 10.15, *)) {
        state.screen_recording_granted = CGPreflightScreenCaptureAccess();
    }
    return state;
}

std::string automationPermissionShortLabel(const AutomationPermissionState& state) {
    if (state.ready()) {
        return "ready";
    }
    if (!state.accessibility_granted && !state.screen_recording_granted) {
        return "needs Access + Screen";
    }
    if (!state.accessibility_granted) {
        return "needs Access";
    }
    return "needs Screen";
}

std::string automationPermissionGuidance(const AutomationPermissionState& state) {
    if (state.ready()) {
        return "Desktop automation permissions are ready.";
    }
    if (!state.accessibility_granted && !state.screen_recording_granted) {
        return "Desktop automation needs Accessibility and Screen Recording in System Settings > Privacy & Security.";
    }
    if (!state.accessibility_granted) {
        return "Desktop automation needs Accessibility permission in System Settings > Privacy & Security > Accessibility.";
    }
    return "Desktop automation needs Screen Recording permission in System Settings > Privacy & Security > Screen Recording.";
}

constexpr unsigned long long kAutomationPermissionRefreshIntervalMs = 5000ULL;

constexpr const char* kCrashRunArtifactDirEnv = "WIZARD_TEAM_APP_RUN_ARTIFACT_DIR";
constexpr const char* kCrashRestoreStatePathEnv = "WIZARD_TEAM_APP_RESTORE_STATE_PATH";
constexpr const char* kCrashRunLogPathEnv = "WIZARD_TEAM_APP_RUN_LOG_PATH";
constexpr const char* kCrashEventsPathEnv = "WIZARD_TEAM_APP_EVENTS_PATH";
constexpr const char* kCrashSessionIdEnv = "WIZARD_TEAM_APP_SESSION_ID";
constexpr const char* kCrashSessionTitleEnv = "WIZARD_TEAM_APP_SESSION_TITLE";
constexpr const char* kCrashPhaseEnv = "WIZARD_TEAM_APP_PHASE";
constexpr const char* kCrashCurrentTabEnv = "WIZARD_TEAM_APP_CURRENT_TAB";
constexpr const char* kCrashSelectedAgentEnv = "WIZARD_TEAM_APP_SELECTED_AGENT_ID";
constexpr const char* kCrashSelectedTerminalAgentEnv = "WIZARD_TEAM_APP_SELECTED_TERMINAL_AGENT_ID";

void AppendJsonLine(const std::filesystem::path& path, const json& payload) {
    if (path.empty()) {
        return;
    }
    std::error_code ec;
    std::filesystem::create_directories(path.parent_path(), ec);
    std::ofstream out(path, std::ios::binary | std::ios::app);
    if (!out) {
        return;
    }
    out << payload.dump() << '\n';
}

void AppendTextLine(const std::filesystem::path& path, const std::string& text) {
    if (path.empty()) {
        return;
    }
    std::error_code ec;
    std::filesystem::create_directories(path.parent_path(), ec);
    std::ofstream out(path, std::ios::binary | std::ios::app);
    if (!out) {
        return;
    }
    out << text << '\n';
}

void PublishCrashContextValue(const char* key, const std::string& value) {
    if (key == nullptr) {
        return;
    }
    (void)team_app::setEnvVarPortable(key, value);
}

} // namespace

@interface FlippedView : NSView
@end

@implementation FlippedView
- (BOOL)isFlipped { return YES; }
@end

@interface SidebarTreeNode : NSObject {
@private
    NSString* title_;
    NSString* agentId_;
    NSArray* children_;
}
- (instancetype)initWithTitle:(NSString*)title
                      agentId:(NSString*)agentId
                     children:(NSArray*)children;
- (NSString*)title;
- (NSString*)agentId;
- (NSArray*)children;
@end

@implementation SidebarTreeNode

- (instancetype)initWithTitle:(NSString*)title
                      agentId:(NSString*)agentId
                     children:(NSArray*)children {
    self = [super init];
    if (!self) {
        return nil;
    }
    title_ = [title copy];
    agentId_ = [agentId copy];
    children_ = [children copy];
    return self;
}

- (void)dealloc {
    [title_ release];
    [agentId_ release];
    [children_ release];
    [super dealloc];
}

- (NSString*)title { return title_; }
- (NSString*)agentId { return agentId_; }
- (NSArray*)children { return children_; }

@end

@interface WizardSidebarArtView : NSView

@property(nonatomic, copy) NSString* headerText;
@property(nonatomic, copy) NSString* bodyText;

@end

@implementation WizardSidebarArtView

- (BOOL)isFlipped { return YES; }

- (void)setHeaderText:(NSString*)headerText {
    if ((_headerText == headerText) || [_headerText isEqualToString:headerText]) {
        return;
    }
    _headerText = [headerText copy];
    [self setNeedsDisplay:YES];
}

- (void)setBodyText:(NSString*)bodyText {
    if ((_bodyText == bodyText) || [_bodyText isEqualToString:bodyText]) {
        return;
    }
    _bodyText = [bodyText copy];
    [self setNeedsDisplay:YES];
}

- (void)drawRect:(NSRect)dirtyRect {
    [super drawRect:dirtyRect];
    [PanelBackgroundColor() setFill];
    NSRectFill(dirtyRect);
    [[WizardColor(6.0, 14.0, 18.0) colorWithAlphaComponent:1.0] setFill];
    NSRectFill(NSInsetRect(self.bounds, 1.0, 1.0));
    [WizardColor(0.0, 176.0, 190.0) setFill];
    NSRectFill(NSMakeRect(0.0, 0.0, NSWidth(self.bounds), 2.0));

    NSDictionary* titleAttrs = @{
        NSFontAttributeName : [NSFont monospacedSystemFontOfSize:12.0 weight:NSFontWeightSemibold],
        NSForegroundColorAttributeName : AccentColor()
    };
    NSDictionary* bodyAttrs = @{
        NSFontAttributeName : [NSFont monospacedSystemFontOfSize:11.0 weight:NSFontWeightRegular],
        NSForegroundColorAttributeName : DimColor()
    };
    NSString* header = self.headerText ?: @"TEAM STATUS";
    NSString* body = self.bodyText ?: @"Erasmus plans and synthesizes.\nFenrus reviews and validates.\nRestore reopens live sessions.";
    [header drawAtPoint:NSMakePoint(12.0, 10.0) withAttributes:titleAttrs];
    [body drawInRect:NSMakeRect(12.0, 30.0, NSWidth(self.bounds) - 56.0, NSHeight(self.bounds) - 42.0)
      withAttributes:bodyAttrs];

    [WizardColor(255.0, 0.0, 255.0) setFill];
    NSRectFill(NSMakeRect(NSWidth(self.bounds) - 44.0, 20.0, 18.0, 18.0));
    [WizardColor(0.0, 176.0, 190.0) setFill];
    NSRectFill(NSMakeRect(NSWidth(self.bounds) - 24.0, 40.0, 12.0, 12.0));
}

@end

@interface WizardSidebarTreePaneView : NSView

@property(nonatomic, copy) NSString* headerText;
@property(nonatomic, copy) NSString* bodyText;

@end

@implementation WizardSidebarTreePaneView

- (BOOL)isFlipped { return YES; }

- (void)setHeaderText:(NSString*)headerText {
    if ((_headerText == headerText) || [_headerText isEqualToString:headerText]) {
        return;
    }
    _headerText = [headerText copy];
    [self setNeedsDisplay:YES];
}

- (void)setBodyText:(NSString*)bodyText {
    if ((_bodyText == bodyText) || [_bodyText isEqualToString:bodyText]) {
        return;
    }
    _bodyText = [bodyText copy];
    [self setNeedsDisplay:YES];
}

- (void)drawRect:(NSRect)dirtyRect {
    [super drawRect:dirtyRect];
    [EditBackgroundColor() setFill];
    NSRectFill(dirtyRect);
    [PaneBorderColor() setStroke];
    NSFrameRectWithWidth(self.bounds, 1.0);

    NSDictionary* headerAttrs = @{
        NSFontAttributeName : [NSFont monospacedSystemFontOfSize:12.0 weight:NSFontWeightSemibold],
        NSForegroundColorAttributeName : AccentColor()
    };
    NSDictionary* bodyAttrs = @{
        NSFontAttributeName : [NSFont monospacedSystemFontOfSize:13.0 weight:NSFontWeightRegular],
        NSForegroundColorAttributeName : TextColor()
    };

    NSString* header = self.headerText ?: @"TEAM TREE";
    NSString* body = self.bodyText ?: @"";
    [header drawInRect:NSMakeRect(12.0, 10.0, NSWidth(self.bounds) - 24.0, 20.0)
        withAttributes:headerAttrs];
    [body drawInRect:NSMakeRect(12.0, 34.0, NSWidth(self.bounds) - 24.0, NSHeight(self.bounds) - 42.0)
      withAttributes:bodyAttrs];
}

@end

namespace team_app::mac {

struct LaunchSettings {
    TeamRunMode run_mode = TeamRunMode::Full;
    LaunchProfile default_profile;
    std::optional<LaunchPreset> fenrus_override;
};

class ShellAdapter final : public WorkflowDelegate,
                           public EnvironmentService::Delegate,
                           public AutomationController::Delegate {
public:
	    explicit ShellAdapter(TeamAppWindowController* owner)
	        : owner_(owner),
	          ctrl_(wf_),
	          runtime_host_(runtime::createRuntimeHost()),
	          restore_service_(),
          environment_service_(*this),
          automation_controller_(*this) {
        ctrl_.setDelegate(this);
        default_profile_.preset = LaunchPreset::Codex;
        default_profile_.interactive_backend = SessionBackend::ConPty;
        default_profile_ = normalizeLaunchProfileDefaultsPortable(default_profile_);
        if (const char* env = std::getenv("WIZARD_TEAM_APP_NO_ACTIVATE")) {
            background_launch_mode_ = std::string_view(env) == "1";
        }
        if (const char* env = std::getenv("WIZARD_TEAM_APP_HEADLESS_PROMPTS")) {
            headless_prompts_ = std::string_view(env) == "1";
        }
        if (const char* env = std::getenv("WIZARD_TEAM_APP_ENABLE_ERANA")) {
            std::string value = toLowerCopy(trimCopy(std::string(env)));
            wf_.erana_enabled = (value == "1" || value == "true" || value == "yes" || value == "on");
	        }
	        automation_controller_.init(automationState(),
	                                    wf_,
	                                    0);
	        noteWorkflowActivity("startup", "mac shell initialized");
	        refreshRecentRestoreEntries();
	        refreshAutomationPermissionState(true);
	        maybeAnnounceAutomationPermissions();
	        refreshStatusBar();
	        publishCrashContextEnvironment();
	    }

	    ~ShellAdapter() override {
	        persistRestoreState(true);
	        automation_controller_.shutdown(automationState(), wf_);
	        runtime_host_->killAll();
	        runtime_host_->clearAll();
	    }

	    void prepareForWindowClose() {
	        appendRunLogEvent("window_will_close");
	        persistRestoreState(true);
	    }

	    void prepareForApplicationTermination() {
	        appendRunLogEvent("application_will_terminate");
	        persistRestoreState(true);
	    }

	    void recordPollStopped() { appendRunLogEvent("poll_stopped"); }

    SessionPreview preview() const {
        return buildSessionPreview(
            {.wf = wf_,
             .prompt_text = prompt_text_,
             .backend_label = "mac-runtime",
             .summary_text = {},
             .selected_agent_id = selected_agent_id_,
             .selected_terminal_agent_id = selected_terminal_agent_id_,
             .terminal_show_low_signal = terminal_show_low_signal_,
             .transcript_for_agent =
                 [this](const std::string& agent_id) { return buildAgentTranscript(agent_id); },
             .provider_label_for_agent =
                 [this](const std::string& agent_id) {
                     return launchPresetNamePortable(profileForAgent(agent_id).preset);
                 }});
    }

    const std::string& leftStatus() const { return left_status_; }
    const std::string& middleStatus() const { return middle_status_; }
    const std::string& rightStatus() const { return right_status_; }
    const std::string& promptTextValue() const { return prompt_text_; }
    const std::string& chatInputTextValue() const { return chat_input_text_; }
    const std::string& terminalInputTextValue() const { return terminal_input_text_; }
    const std::string& selectedTerminalAgentIdValue() const { return selected_terminal_agent_id_; }
    bool terminalShowLowSignal() const { return terminal_show_low_signal_; }
    int currentTabValue() const { return current_tab_; }
    TeamRunMode launchRunModeValue() const { return selected_run_mode_; }
    LaunchProfile launchProfileValue() const { return default_profile_; }
    std::optional<LaunchPreset> fenrusLauncherOverrideValue() const { return fenrus_launcher_override_; }
    TerminalPresentationMode terminalPresentationModeValue() const { return terminal_presentation_mode_; }
    const std::vector<RecentRestoreEntry>& recentRestoreEntries() const { return wf_.recent_restore_entries; }
    std::string terminalMetaTextValue() const { return buildTerminalMetaForAgent(selected_terminal_agent_id_); }
    std::string terminalRenderedTextValue() const {
        return renderAgentTerminal(selected_terminal_agent_id_, terminal_presentation_mode_);
    }

    void setPromptText(const std::string& text) { prompt_text_ = text; }
    void setChatInputText(const std::string& text) { chat_input_text_ = text; }
    void setTerminalInputText(const std::string& text) { terminal_input_text_ = text; }
    void setCurrentTab(int tab) { current_tab_ = tab; }
    void setLaunchRunMode(TeamRunMode mode) { selected_run_mode_ = mode; }
    void setLaunchProfile(LaunchProfile profile) {
        default_profile_ = normalizeLaunchProfileDefaultsPortable(std::move(profile));
    }
    void setFenrusLauncherOverride(std::optional<LaunchPreset> preset) { fenrus_launcher_override_ = preset; }
    void setTerminalPresentationMode(TerminalPresentationMode mode) { terminal_presentation_mode_ = mode; }
    void setSelectedTerminalAgentId(const std::string& agent_id) {
        const std::string trimmed = trimCopy(agent_id);
        if (trimmed.empty()) {
            selected_terminal_agent_id_.clear();
            return;
        }
        selected_terminal_agent_id_ = trimmed;
        selected_agent_id_ = trimmed;
    }
    void noteExplicitTerminalSelection() { terminal_auto_follow_ = false; }
    void setTerminalShowLowSignal(bool enabled) { terminal_show_low_signal_ = enabled; }

    bool resumeDormantRestoredRuntimeSession() {
        for (runtime::Session* session : runtime_host_->allSessions()) {
            if (!session) {
                continue;
            }
            const std::string agent_id =
                ctrl_.resolveAgentIdForProcess(std::string(session->id()));
            if (!agent_id.empty() && wf_.pending_agent_resumes.contains(agent_id)) {
                continue;
            }
            if (session->hasLiveProcess() || session->awaitingResponse() || session->isDone()) {
                continue;
            }
            if (session->resumeRestoredQueue()) {
                markRestoreDirty();
                return true;
            }
        }
        return false;
    }

    int resumePendingAgentPromptsNow(bool automatic_only) {
        if (automatic_only && !wf_.network_available) {
            return 0;
        }

        // Resume is the natural retry point for paused agents.  Drop any stale
        // failover overrides so the next launch picks the user's currently-selected
        // default launcher instead of looping on a broken failover preset (e.g.
        // a Codex Python wrapper crash repeatedly retrying Codex).
        {
            const auto reset_ids = team_app::clearStaleFailoverOverridesPortable(
                agent_overrides_, default_profile_);
            for (const auto& agent_id : reset_ids) {
                addChatLineLocal(L"System",
                    utf8ToWidePortable(displayNameForAgentIdUtf8(agent_id)) +
                        L" reverted to the default " +
                        utf8ToWidePortable(launchPresetNamePortable(default_profile_.preset)) +
                        L" launcher before retrying.",
                    0,
                    false);
            }
        }

        const unsigned long long now = monotonicTickMs();
        std::vector<std::string> resumable_ids;
        for (const auto& [agent_id, pending] : wf_.pending_agent_resumes) {
            if (!automatic_only) {
                resumable_ids.push_back(agent_id);
                continue;
            }
            if (!pending.automatic_retry) {
                continue;
            }
            if (pending.wait_for_network && !wf_.network_available) {
                continue;
            }
            if (pending.next_retry_tick != 0 && pending.next_retry_tick > now) {
                continue;
            }
            resumable_ids.push_back(agent_id);
        }

        int resumed = 0;
        for (const auto& agent_id : resumable_ids) {
            auto it = wf_.pending_agent_resumes.find(agent_id);
            if (it == wf_.pending_agent_resumes.end()) {
                continue;
            }
            if (ctrl_.completionReviewReachedLimit(agent_id)) {
                wf_.pending_agent_resumes.erase(it);
                markRestoreDirty();
                continue;
            }

            PendingResume pending = it->second;
            if (trimCopy(pending.prompt).empty()) {
                it->second.automatic_retry = false;
                it->second.wait_for_network = false;
                it->second.next_retry_tick = 0;
                if (TreeAgent* agent = findTreeAgentMutable(wf_.tree_agents, agent_id)) {
                    agent->status = "paused";
                }
                markRestoreDirty();
                continue;
            }

            const TreeAgent* agent = findTreeAgent(wf_.tree_agents, agent_id);
            const std::wstring label =
                agent ? agent->label : utf8ToWidePortable(displayNameForAgentIdUtf8(agent_id));
            const std::string role = agent ? agent->role : "worker";
            const std::string cwd = wf_.target_project_path.empty() ? "." : wf_.target_project_path;
            const std::string process_id =
                ensureAgentSession(agent_id, label, role, profileForAgent(agent_id), std::string{}, cwd);
            runtime::Session* session =
                process_id.empty() ? nullptr : runtime_host_->findSession(process_id);
            const std::string resume_tag =
                pending.tag.empty() ? ctrl_.nextTag(agent_id + "-resume") : pending.tag;
            const bool queued =
                session && session->queuePrompt({pending.prompt, resume_tag, true, true}).ok();
            if (!queued) {
                if (automatic_only) {
                    it->second.resume_attempts += 1;
                    it->second.wait_for_network = !wf_.network_available;
                    it->second.next_retry_tick =
                        now + automaticResumeRetryDelayMs(it->second.resume_attempts);
                    if (TreeAgent* mutable_agent =
                            findTreeAgentMutable(wf_.tree_agents, agent_id)) {
                        mutable_agent->status = "paused";
                    }
                    markRestoreDirty();
                }
                continue;
            }

            ++wf_.token_metrics.total_agent_calls;
            wf_.pending_agent_resumes.erase(it);
            if (isLeaderId(agent_id)) {
                ctrl_.updateAgentStatus(agent_id, ctrl_.leaderBaselineStatus(agent_id));
            } else if (TreeAgent* mutable_agent =
                           findTreeAgentMutable(wf_.tree_agents, agent_id)) {
                mutable_agent->status = "working";
            }
            addChatLineLocal(L"System",
                             L"Resuming " + label + L" after session restore.",
                             0,
                             false);
            markRestoreDirty();
            ++resumed;
            if (automatic_only) {
                break;
            }
        }

        return resumed;
    }

    void runRecoveryMaintenance(bool automatic_only) {
        bool changed = resumeDormantRestoredRuntimeSession();
        if (!changed && !wf_.pending_agent_resumes.empty()) {
            changed = resumePendingAgentPromptsNow(automatic_only) > 0;
        }
        ctrl_.recoverStalledAgents();
        ctrl_.runStateConsistencyAudit(StateAuditTrigger::Periodic);
        if (changed) {
            markRestoreDirty();
        }
    }

    void maybeRunAutomaticRecoveryMaintenance() {
        const unsigned long long now = monotonicTickMs();
        if (now - last_resume_maintenance_tick_ms_ >= 250) {
            last_resume_maintenance_tick_ms_ = now;
            bool changed = resumeDormantRestoredRuntimeSession();
            if (!changed && !wf_.pending_agent_resumes.empty()) {
                changed = resumePendingAgentPromptsNow(true) > 0;
            }
            if (changed) {
                markRestoreDirty();
            }
        }
        if (now - last_state_audit_tick_ms_ >= 1000) {
            last_state_audit_tick_ms_ = now;
            ctrl_.recoverStalledAgents();
            ctrl_.runStateConsistencyAudit(StateAuditTrigger::Periodic);
        }
    }

	    void tick() {
	        automation_controller_.poll(automationState(), wf_);
	        bool output_changed = false;
	        runtime_host_->pollOutput([&](runtime::Session&, const std::string&) {
	            output_changed = true;
        });
        for (runtime::Session* session : runtime_host_->allSessions()) {
            if (!session) {
                continue;
            }
            while (auto completed = session->drainCompletedPrompt()) {
                ctrl_.handleCompletedPrompt(
                    ctrl_.resolveAgentIdForProcess(std::string(session->id())),
                    completed->tag,
                    completed->response);
                markRestoreDirty();
            }
            if (session->hasFinishedRun() && !session->completionHandled()) {
                handleAgentTermination(std::string(session->id()));
                session->markCompletionHandled(session->hasFinishedRun());
                markRestoreDirty();
            }
        }
	        if (output_changed) {
	            markRestoreDirty();
	        }
	        maybeRunAutomaticRecoveryMaintenance();
	        refreshAutomationPermissionState(false);
	        refreshStatusBar();
	        maybePersistRestoreState();
	    }

    void startTask(const LaunchSettings& settings, std::string task) {
        if (trimCopy(task).empty()) {
            return;
        }
        selected_run_mode_ = settings.run_mode;
        default_profile_ = settings.default_profile;
        default_profile_ = normalizeLaunchProfileDefaultsPortable(default_profile_);
        fenrus_launcher_override_ = settings.fenrus_override;
        current_session_chat_start_index_ = wf_.chat_lines.size();
        wf_.current_task_utf8 = task;
        wf_.cli_preset_label = cliPresetLabel(default_profile_);
        wf_.run_mode = settings.run_mode;
        wf_.target_project_path = team_app::inferTaskProjectPath(
            task,
            std::filesystem::current_path());
        wf_.local_environment_note =
            detectLocalEnvironmentNote(std::filesystem::path(wf_.target_project_path));
        wf_.session_title = deriveSessionTitle(task, wf_.target_project_path);
        wf_.phase = Phase::Planning;
        wf_.erasmus_plan.clear();
        wf_.synthesis_result.clear();
        wf_.validation_result.clear();
        wf_.project_scan_status = "idle";
        wf_.project_scan_error.clear();
        wf_.project_summary.clear();
        wf_.worker_finished.clear();
        wf_.worker_subplan_states.clear();
        wf_.completion_review_states.clear();
        wf_.pending_agent_resumes.clear();
        wf_.last_completed_response.clear();
        wf_.chat_lines.clear();
        wf_.tree_agents.clear();
        TreeAgent erasmus{"erasmus", L"Erasmus", "leader", "planning", {}};
        if (wf_.run_mode == TeamRunMode::Full) {
            erasmus.children.push_back({"worker-1", L"Worker 1", "worker", "waiting", {}});
            erasmus.children.push_back({"worker-2", L"Worker 2", "worker", "waiting", {}});
            erasmus.children.push_back({"worker-3", L"Worker 3", "worker", "waiting", {}});
        }
        wf_.tree_agents.push_back(std::move(erasmus));
        wf_.tree_agents.push_back({"fenrus", L"Fenrus", "leader", "waiting", {}});
        selected_agent_id_ = "erasmus";
        selected_terminal_agent_id_ = "erasmus";
        terminal_auto_follow_ = true;
        left_status_ = "Planning phase";
        middle_status_ = "Team booting";
        addChatLineLocal(L"System",
                         utf8ToWidePortable("Creating team for: " + task),
                         0,
                         true);
        if (!wf_.target_project_path.empty()) {
            addChatLineLocal(L"System",
                             utf8ToWidePortable("Target project: " + wf_.target_project_path),
                             0,
                             true);
        }
        if (!trimCopy(wf_.local_environment_note).empty()) {
            addChatLineLocal(L"System",
                             utf8ToWidePortable("Local environment note: " + wf_.local_environment_note),
                             0,
                             true);
        }

	        wf_.pending_initial_erasmus_plan_prompt = buildInitialPlanningPrompt(wf_);
	        wf_.initial_erasmus_plan_pending = true;
	        addChatLineLocal(L"System", L"Erasmus is creating the initial plan.", 0, true);
	        dispatchInitialErasmusPlanIfReady(true);
	        appendRunLogEvent(
	            "task_started",
	            "project=" + (wf_.target_project_path.empty() ? std::string("<none>") : wf_.target_project_path) +
	                " | prompt_chars=" + std::to_string(wf_.current_task_utf8.size()));
	        persistRestoreState(false);
	    }

    void sendChat(const std::string& text) {
        if (trimCopy(text).empty()) {
            return;
        }
        chat_input_text_.clear();
        addChatLineLocal(L"User", utf8ToWidePortable(text), 0, false);
        ctrl_.routePromptToAgent("erasmus", text, false, "chat");
    }

    void sendTerminal(const std::string& agent_id, const std::string& text) {
        if (agent_id.empty() || trimCopy(text).empty()) {
            return;
        }
        selected_agent_id_ = agent_id;
        selected_terminal_agent_id_ = agent_id;
        terminal_auto_follow_ = false;
        terminal_input_text_.clear();
        addChatLineLocal(L"User",
                         L"[To " + utf8ToWidePortable(displayNameForAgentIdUtf8(agent_id)) + L"] " +
                             utf8ToWidePortable(text),
                         0,
                         wf_.phase == Phase::Planning);
        ctrl_.routePromptToAgent(agent_id, text, false, "manual-" + agent_id);
    }

    bool restoreFromPath(const std::filesystem::path& path, bool interactive_request = true) {
        if (path.empty()) {
            return false;
        }
        auto restored = restore_service_.loadRestoreState(
            {.state_path = path,
             .fallback_session_id = "restored-" + localTimestampForFilenamePortable(),
             .current_tick_ms = monotonicTickMs(),
             .erana_enabled = false,
             .derive_session_title =
                 [this](const std::string& task, const std::string& project) {
                     return deriveSessionTitle(task, project);
                 },
             .launch_profile_from_json = [](const json& payload) {
                 return deserializeLaunchProfile(payload);
             }});
        if (!restored) {
            if (interactive_request) {
                middle_status_ = "Restore failed";
            }
            return false;
        }

	        runtime_host_->clearAll();
	        wf_ = restored->wf;
        default_profile_ = restored->default_profile;
        default_profile_ = normalizeLaunchProfileDefaultsPortable(default_profile_);
        agent_overrides_ = restored->agent_overrides;

        // Clear stale auto-failover overrides from previous sessions.
        const auto stale_failover_reset_ids =
            team_app::clearStaleFailoverOverridesPortable(
                agent_overrides_, default_profile_);

        // Remove saved process sessions that belong to agents whose overrides
        // were just reset from stale failover.
        if (!stale_failover_reset_ids.empty()) {
            auto& ss = restored->session_states;
            ss.erase(std::remove_if(ss.begin(), ss.end(),
                [&](const json& state) {
                    const std::string pid = state.value("id", std::string{});
                    const std::string base = ctrl_.resolveAgentIdForProcess(pid);
                    return std::find(stale_failover_reset_ids.begin(),
                                     stale_failover_reset_ids.end(),
                                     base) != stale_failover_reset_ids.end();
                }), ss.end());
            // Keep pending resumes for stale-reset agents but reset retry state
            // so the next periodic tick relaunches them with the now-default
            // launcher rather than leaving them paused forever.
            for (const auto& id : stale_failover_reset_ids) {
                auto it = wf_.pending_agent_resumes.find(id);
                if (it == wf_.pending_agent_resumes.end()) {
                    continue;
                }
                it->second.resume_attempts = 0;
                it->second.next_retry_tick = 0;
                it->second.wait_for_network = !wf_.network_available;
                if (!team_app::looksLikeProviderCapacityFailure(it->second.detail)) {
                    it->second.automatic_retry = true;
                }
            }
        }

        fenrus_launcher_override_ = restored->fenrus_launcher_override;
        selected_agent_id_ = restored->selected_agent_id;
        selected_terminal_agent_id_ = restored->selected_terminal_agent_id;
        terminal_auto_follow_ = trimCopy(selected_terminal_agent_id_).empty();
        terminal_show_low_signal_ = restored->terminal_show_low_signal;
        prompt_text_ = restored->prompt_edit_text;
        chat_input_text_ = restored->chat_input_text;
        terminal_input_text_ = restored->terminal_input_text;
        current_tab_ = restored->current_tab;
        selected_run_mode_ = wf_.run_mode;

        auto replay = restore_service_.replayRestoreSessions(
            {.data = *restored,
             .current_tick_ms = monotonicTickMs(),
             .restore_runtime_session =
                 [this](const json& state) {
                     auto opened = runtime_host_->restoreSession(state);
                     return opened.ok() ? std::string(opened.session->id()) : std::string{};
                 },
             .resolve_agent_id_for_session =
                 [this](std::string_view id) { return ctrl_.resolveAgentIdForProcess(std::string(id)); }});
        (void)replay;
        (void)restore_service_.repairRestoredRuntimeState(
            {.wf = wf_,
             .host = *runtime_host_,
             .resolve_agent_id_for_session =
                 [this](std::string_view id) { return ctrl_.resolveAgentIdForProcess(std::string(id)); },
             .leader_baseline_status =
                 [this](const std::string& id) { return ctrl_.leaderBaselineStatus(id); }});
        last_resume_maintenance_tick_ms_ = 0;
	        last_state_audit_tick_ms_ = 0;
	        left_status_ = "Restore ready";
	        middle_status_ = "Session restored";
	        refreshAutomationPermissionState(true);
	        refreshStatusBar();
	        appendRunLogEvent("session_restored", path.string());
	        persistRestoreState(false);
	        return true;
	    }

    bool restoreLatestSession(bool interactive_request) {
        refreshRecentRestoreEntries();
        if (wf_.recent_restore_entries.empty()) {
            if (interactive_request) {
                middle_status_ = "No recent sessions";
            }
            return false;
        }
        return restoreFromPath(wf_.recent_restore_entries.front().state_path, interactive_request);
    }

	    void persistRestoreState(bool shutdown_snapshot) {
	        restore_service_.persistRestorableSessionState(
	            {.wf = wf_,
             .host = *runtime_host_,
             .chat_mutex = chat_mutex_,
             .agent_overrides = agent_overrides_,
             .fenrus_launcher_override = fenrus_launcher_override_,
             .fenrus_launcher_follows_shared_profile = false,
             .run_artifact_dir = run_artifact_dir_,
             .restore_state_path = restore_state_path_,
             .default_profile = default_profile_,
             .current_tab = current_tab_,
             .current_session_chat_start_index = current_session_chat_start_index_,
             .selected_agent_id = selected_agent_id_,
             .selected_terminal_agent_id = selected_terminal_agent_id_,
             .terminal_show_low_signal = terminal_show_low_signal_,
             .prompt_edit_text = prompt_text_,
             .chat_input_text = chat_input_text_,
             .terminal_input_text = terminal_input_text_,
             .current_phase_label = [this]() { return ctrl_.currentPhaseLabel(); },
             .launch_profile_to_json = [](const LaunchProfile& profile) {
                 return serializeLaunchProfile(profile);
             },
             .resolve_agent_id_for_session =
                 [this](std::string_view id) { return ctrl_.resolveAgentIdForProcess(std::string(id)); },
	             .refresh_recent_restore_entries = [this]() { refreshRecentRestoreEntries(); }},
	            shutdown_snapshot);
	        restore_dirty_ = false;
	        last_restore_persist_tick_ms_ = monotonicTickMs();
	        publishCrashContextEnvironment();
	    }

    // WorkflowDelegate
    void onChatLine(ChatLineRole role,
                    const std::string& sender_utf8,
                    const std::string& text_utf8,
                    bool plan_related) override {
        std::uint32_t color = role == ChatLineRole::Error ? 0x0000FF : 0;
        addChatLineLocal(utf8ToWidePortable(sender_utf8), utf8ToWidePortable(text_utf8), color, plan_related);
    }
    void onRunLogEvent(const std::string&, const std::string& detail) override {
        if (!detail.empty()) {
            middle_status_ = tailExcerpt(detail, 80);
            markRestoreDirty();
        }
    }
    void onAgentStatusChanged(const std::string& agent_id, const std::string& new_status) override {
        if (TreeAgent* agent = findTreeAgentMutable(wf_.tree_agents, agent_id)) {
            agent->status = new_status;
            markRestoreDirty();
        }
    }
    void onPhaseChanged(Phase, Phase new_phase, const std::string&) override {
        switch (new_phase) {
        case Phase::Planning: left_status_ = "Planning phase"; break;
        case Phase::Execution: left_status_ = "Execution phase"; break;
        case Phase::Synthesis: left_status_ = "Synthesis phase"; break;
        case Phase::Validation: left_status_ = "Validation phase"; break;
        case Phase::Complete: left_status_ = "Complete"; break;
        case Phase::Idle: default: left_status_ = "Ready"; break;
        }
        markRestoreDirty();
    }
    void onStatusBarUpdate(int part, const std::string& text_utf8) override {
        if (part == 0) left_status_ = text_utf8;
        else if (part == 1) middle_status_ = text_utf8;
        else right_status_ = text_utf8;
    }
    void onTreeRefreshNeeded() override {}
    void onTerminalTabsChanged() override {}
    void onTeamPlanRefreshNeeded() override { persistRestoreState(false); }
    std::string requestAgentSession(const std::string& id,
                                    const std::string& label_utf8,
                                    const std::string& role,
                                    const LaunchProfileRef& profile,
                                    const std::string& prompt,
                                    const std::string& cwd) override {
        return ensureAgentSession(id, utf8ToWidePortable(label_utf8), role, fromRef(profile), prompt, cwd);
    }
    bool requestPromptQueue(const std::string& process_id,
                            const std::string& prompt,
                            const std::string& tag,
                            bool resume_context,
                            bool prioritize) override {
        if (runtime::Session* session = runtime_host_->findSession(process_id)) {
            return session->queuePrompt({prompt, tag, resume_context, prioritize}).ok();
        }
        return false;
    }
    bool requestProjectTrust(const std::string& cwd) override {
        const auto result = environment_service_.ensureProjectTrust(
            wf_,
            cwd,
            cliPresetLabel(default_profile_),
            headless_prompts_,
            automation_trust_decision_,
            cwd);
        if (result.ok && !wf_.pending_agent_resumes.empty()) {
            requestResumePendingAgentPrompts("System", true);
        }
        refreshStatusBar();
        return result.ok;
    }
    bool ensureCodexEnvironmentForProfile(const LaunchProfile& profile,
                                          const std::string& cwd) {
        std::optional<bool> trust_decision = automation_trust_decision_;
        const auto result = environment_service_.ensureCodexEnvironment(
            wf_,
            default_profile_,
            profile,
            cwd,
            cliPresetLabel(profile),
            headless_prompts_,
            trust_decision,
            wf_.target_project_path);
        automation_trust_decision_ = trust_decision;
        refreshStatusBar();
        return result.ok;
    }
    std::string requestAgentTranscript(const std::string& agent_id) const override {
        return buildAgentTranscript(agent_id);
    }
    unsigned long long currentTickMs() const override { return monotonicTickMs(); }
    bool dispatchPromptToRuntime(const std::string& agent_id,
                                 const std::string& prompt,
                                 const std::string& tag,
                                 const std::string& role,
                                 const std::string& cwd,
                                 bool fresh_context,
                                 bool prioritize) override {
        const TreeAgent* agent = findTreeAgent(wf_.tree_agents, agent_id);
        const std::wstring label = agent ? agent->label : utf8ToWidePortable(displayNameForAgentIdUtf8(agent_id));
        const LaunchProfile profile = profileForAgent(agent_id);
        const std::string process_id =
            ensureAgentSession(agent_id, label, role, profile, std::string{}, cwd);
        if (process_id.empty()) {
            return false;
        }
        if (runtime::Session* session = runtime_host_->findSession(process_id)) {
            return session->queuePrompt({prompt, tag, !fresh_context, prioritize}).ok();
        }
        return false;
    }
    void onTerminalAgentRouted(const std::string& agent_id) override {
        if (terminal_auto_follow_ || trimCopy(selected_terminal_agent_id_).empty()) {
            selected_terminal_agent_id_ = agent_id;
            selected_agent_id_ = agent_id;
        }
        markRestoreDirty();
    }
    void requestEranaCommentary(const std::string&,
                                const std::string& subject_label,
                                const std::string& content,
                                const std::string& extra_context) override {
        if (!wf_.erana_enabled || trimCopy(content).empty()) {
            return;
        }
        if (!findTreeAgent(wf_.tree_agents, "erana") || agentHasActiveOrPendingTurn("erana")) {
            return;
        }
        std::ostringstream prompt;
        prompt << "You are Erana, a non-blocking optional advisor in Wizard Team App.\n"
               << "Provide concise advisory commentary only. Do not block the work and do not ask the team to stop.\n"
               << "Keep the answer to at most three short bullets.\n\n"
               << "Task:\n" << wf_.current_task_utf8 << "\n\n"
               << "Subject:\n" << subject_label << "\n\n"
               << "Content:\n" << content << "\n";
        if (!trimCopy(extra_context).empty()) {
            prompt << "\nExtra context:\n" << extra_context << "\n";
        }
        ctrl_.routePromptToAgent("erana", prompt.str(), false, "erana-commentary");
    }
    void onValidationDone(const std::string& response) override {
        wf_.validation_result = response;
        markRestoreDirty();
        ctrl_.setPhase(Phase::Complete, "validation_done");
    }
    void dispatchInitialErasmusPlanIfReady(bool) override {
        if (!wf_.initial_erasmus_plan_pending || trimCopy(wf_.pending_initial_erasmus_plan_prompt).empty()) {
            return;
        }
        std::string prompt = wf_.pending_initial_erasmus_plan_prompt +
                             buildOptionalEranaAdvisory(wf_, {"task", "plan"});
        wf_.pending_initial_erasmus_plan_prompt.clear();
        wf_.initial_erasmus_plan_pending = false;
        ctrl_.routePromptToAgent("erasmus", prompt, false, "erasmus-plan");
    }
    void startCompletedSessionFollowUpTask(const std::string& detail) override {
        if (!trimCopy(detail).empty()) {
            wf_.deferred_follow_up_notes.push_back(detail);
        }
    }
    int applySupervisorDirectivesFromResponse(const std::string& supervisor_id,
                                              const std::string& response,
                                              std::vector<std::string>* targets) override {
        return ctrl_.applySupervisorDirectives(supervisor_id, response, targets);
    }
    bool applyPeerLeaderNote(const std::string& leader_id, const std::string& response) override {
        std::optional<std::string> note = parsePeerLeaderNote(response);
        if (!note || trimCopy(*note).empty()) {
            return false;
        }
        const std::string peer_id = peerLeaderId(leader_id);
        if (peer_id.empty()) {
            return false;
        }
        ctrl_.routePromptToAgent(peer_id,
                                 "Peer supervision note from " + promptIdentityForAgent(leader_id) +
                                     ":\n\n" + *note,
                                 false,
                                 "leader-note-" + leader_id);
        return true;
    }
    void restoreAgentVisibleStatus(const std::string& agent_id) override {
        if (TreeAgent* agent = findTreeAgentMutable(wf_.tree_agents, agent_id)) {
            agent->status = agentDerivedVisibleStatus(agent_id);
        }
    }
    bool agentHasActiveOrPendingTurn(const std::string& agent_id) const override {
        if (wf_.pending_agent_resumes.contains(agent_id)) {
            return true;
        }
        if (runtime::Session* session = runtime_host_->findLatestSessionByPrefix(agent_id)) {
            return session->awaitingResponse() || session->hasLiveProcess();
        }
        return false;
    }
    bool agentHasTagActiveOrQueued(const std::string& agent_id, const std::string& tag) const override {
        if (runtime::Session* session = runtime_host_->findLatestSessionByPrefix(agent_id)) {
            const auto snap = session->snapshot();
            if (snap.current_run_turn && snap.current_run_turn->tag == tag) {
                return true;
            }
            for (const auto& queued : snap.queued_turns) {
                if (queued.tag == tag) {
                    return true;
                }
            }
        }
        return false;
    }
    void onStateAuditIssue(const std::string& title, const std::string& detail) override {
        middle_status_ = tailExcerpt(title + " " + detail, 120);
    }
    std::vector<std::string> activeExecAgentIds() const override {
        std::vector<std::string> ids;
        for (runtime::Session* session : runtime_host_->allSessions()) {
            if (session && session->usesExecTransport()) {
                ids.push_back(ctrl_.resolveAgentIdForProcess(std::string(session->id())));
            }
        }
        return ids;
    }
    bool legacyProcessNeedsRecovery(const std::string& proc_id, const std::string& agent_id) const override {
        runtime::Session* session = runtime_host_->findSession(proc_id);
        return session && session->transport() == runtime::SessionTransport::LegacyPipe &&
               ctrl_.resolveAgentIdForProcess(proc_id) == agent_id && !session->hasLiveProcess();
    }
    AgentProcessSnapshot agentProcessSnapshot(const std::string& agent_id) const override {
        AgentProcessSnapshot snapshot;
        if (runtime::Session* session = runtime_host_->findLatestSessionByPrefix(agent_id)) {
            snapshot.exists = true;
            snapshot.uses_exec_transport = session->usesExecTransport();
            snapshot.awaiting_response = session->awaitingResponse();
            snapshot.waiting_for_server_reply = session->serverTurnStarted() && session->awaitingResponse();
            snapshot.has_finished_run = session->hasFinishedRun();
            snapshot.completion_handled = session->completionHandled();
            snapshot.backend_is_legacy_pipe = session->transport() == runtime::SessionTransport::LegacyPipe;
            snapshot.is_done = session->isDone();
            snapshot.server_wait_ms = session->serverWaitDurationMs();
            snapshot.idle_ms = session->idleDurationMs();
            snapshot.run_ms = session->runDurationMs();
            snapshot.active_task_tag = session->activeTaskTag();
            snapshot.meaningful_output_size = session->snapshot().output_buffer.size();
        }
        return snapshot;
    }
    AgentFailedRunSnapshot agentFailedRunSnapshot(const std::string& agent_id) const override {
        AgentFailedRunSnapshot snapshot;
        if (runtime::Session* session = runtime_host_->findLatestSessionByPrefix(agent_id)) {
            if (auto failed = session->failureState()) {
                snapshot.present = true;
                snapshot.prompt = failed->prompt;
                snapshot.tag = failed->tag;
                snapshot.detail = failed->detail;
                snapshot.likely_transient = failed->likely_transient;
            }
        }
        return snapshot;
    }
    void clearAgentFailedRun(const std::string& agent_id) override {
        if (runtime::Session* session = runtime_host_->findLatestSessionByPrefix(agent_id)) {
            session->clearFailureState();
        }
    }
    bool abortStalledAgent(const std::string& agent_id, const std::string& reason) override {
        if (runtime::Session* session = runtime_host_->findLatestSessionByPrefix(agent_id)) {
            return session->abortStalledRun(reason).ok();
        }
        return false;
    }
    void markAgentTerminationHandled(const std::string& agent_id) override {
        if (runtime::Session* session = runtime_host_->findLatestSessionByPrefix(agent_id)) {
            session->markCompletionHandled(session->hasFinishedRun());
        }
    }
    std::string agentDerivedVisibleStatus(const std::string& agent_id) const override {
        if (wf_.pending_agent_resumes.contains(agent_id)) {
            return "paused";
        }
        if (runtime::Session* session = runtime_host_->findLatestSessionByPrefix(agent_id)) {
            if (session->awaitingResponse()) {
                return "working";
            }
            if (session->failureState()) {
                return "paused";
            }
        }
        if (isLeaderId(agent_id)) {
            return ctrl_.leaderBaselineStatus(agent_id);
        }
        if (wf_.worker_finished.contains(agent_id) && wf_.worker_finished.at(agent_id)) {
            return "done";
        }
        return "waiting";
    }
    std::string agentVisibleStatusReason(const std::string& agent_id) const override {
        if (wf_.pending_agent_resumes.contains(agent_id)) {
            return "pending resume";
        }
        if (runtime::Session* session = runtime_host_->findLatestSessionByPrefix(agent_id)) {
            if (session->awaitingResponse()) {
                return "active runtime turn";
            }
            if (session->failureState()) {
                return "last runtime turn failed";
            }
        }
        return "idle";
    }
    std::string buildAgentAttentionSummary(const std::string& agent_id) const {
        if (agent_id.empty()) {
            return {};
        }

        std::vector<std::string> notes;
        if (wf_.pending_agent_resumes.contains(agent_id)) {
            notes.push_back("paused after a failed runtime turn");
        }

        if (auto review_it = wf_.completion_review_states.find(agent_id);
            review_it != wf_.completion_review_states.end()) {
            auto finished_it = wf_.worker_finished.find(agent_id);
            const bool is_finished =
                finished_it != wf_.worker_finished.end() && finished_it->second;
            if (!is_finished) {
                notes.push_back("approval_state=" + ctrl_.buildApprovalState(agent_id));
                if (review_it->second.review_round >= 2) {
                    notes.push_back(
                        "completion_review_round=" +
                        std::to_string(review_it->second.review_round));
                    notes.push_back(
                        "review has requested multiple rework rounds; fix the concrete blocker instead of reopening broad discovery");
                }
            }
        }

        if (isPrimaryWorkerId(agent_id)) {
            auto state_it = wf_.worker_subplan_states.find(agent_id);
            auto finished_it = wf_.worker_finished.find(agent_id);
            const bool is_finished =
                finished_it != wf_.worker_finished.end() && finished_it->second;
            if (state_it != wf_.worker_subplan_states.end() &&
                !state_it->second.subworkers_launched &&
                !is_finished) {
                if (state_it->second.review_round >= 2) {
                    notes.push_back(
                        "subplan_review_round=" +
                        std::to_string(state_it->second.review_round));
                    notes.push_back(
                        "sub-plan has been revised multiple times without launching subworkers; convert repeated blockers into owned execution tasks");
                }
                if (!state_it->second.plan.empty()) {
                    notes.push_back("sub-plan exists but subworkers are not launched yet");
                } else {
                    notes.push_back("worker is still in sub-planning and has not delegated yet");
                }
            }
        }

        if (notes.empty()) {
            return agentVisibleStatusReason(agent_id);
        }

        std::ostringstream out;
        for (std::size_t i = 0; i < notes.size(); ++i) {
            if (i != 0) {
                out << "; ";
            }
            out << notes[i];
        }
        return out.str();
    }
    void refreshRecentRestoreEntries() override {
        restore_service_.refreshRecentRestoreEntries(
            {.wf = wf_,
             .recent_restore_fallback_scanned = recent_restore_fallback_scanned_,
             .derive_session_title =
                 [this](const std::string& task, const std::string& project) {
                     return deriveSessionTitle(task, project);
                 }});
    }
    void requestResumePendingAgentPrompts(const std::string&, bool force_resume) override {
        // force_resume=true means "resume everything, including non-transient
        // failures" (e.g. after trust approval unblocks a paused agent).
        // Pass automatic_only=false so resumePendingAgentPromptsNow does not
        // skip entries whose automatic_retry flag is false.
        (void)resumePendingAgentPromptsNow(force_resume ? false : true);
    }
    bool agentNeedsRecoveryAttention(const std::string& agent_id) const override {
        if (wf_.pending_agent_resumes.contains(agent_id)) {
            return true;
        }
        if (auto review_it = wf_.completion_review_states.find(agent_id);
            review_it != wf_.completion_review_states.end()) {
            auto finished_it = wf_.worker_finished.find(agent_id);
            const bool is_finished =
                finished_it != wf_.worker_finished.end() && finished_it->second;
            if (!is_finished && review_it->second.review_round >= 2) {
                return true;
            }
        }
        if (isPrimaryWorkerId(agent_id)) {
            auto state_it = wf_.worker_subplan_states.find(agent_id);
            auto finished_it = wf_.worker_finished.find(agent_id);
            const bool is_finished =
                finished_it != wf_.worker_finished.end() && finished_it->second;
            if (state_it != wf_.worker_subplan_states.end() &&
                !state_it->second.subworkers_launched &&
                !is_finished &&
                state_it->second.review_round >= 2) {
                return true;
            }
        }
        return false;
    }
    std::string buildOversightPromptFor(const std::string& supervisor_id) const override {
        std::ostringstream prompt;
        prompt << "Supervisor: " << supervisor_id << "\n";
        prompt << "Phase: " << ctrl_.currentPhaseLabel() << "\n";
        prompt << buildOriginalTaskBlock(wf_) << "\n\n";
        for (const auto& worker_id : ctrl_.superviseeIds(supervisor_id)) {
            prompt << worker_id << " status_reason: " << agentVisibleStatusReason(worker_id) << "\n";
            prompt << worker_id << " attention: " << buildAgentAttentionSummary(worker_id) << "\n";
            prompt << worker_id << " transcript:\n"
                   << tailExcerpt(buildAgentTranscript(worker_id), 1200) << "\n\n";
        }
        return prompt.str();
    }
    std::size_t agentTranscriptSize(const std::string& agent_id) const override {
        return buildAgentTranscript(agent_id).size();
    }
    bool interruptActiveAgentRun(const std::string& agent_id, const std::string& reason) override {
        if (runtime::Session* session = runtime_host_->findLatestSessionByPrefix(agent_id)) {
            return session->interruptActiveRun(reason, false).ok();
        }
        return false;
    }
    double agentCpuUsagePercent(const std::string& agent_id) const override {
        if (runtime::Session* session = runtime_host_->findLatestSessionByPrefix(agent_id)) {
            return session->sampleCpuUsagePercent();
        }
        return 0.0;
    }
    std::string agentCurrentModel(const std::string& agent_id) const override {
        return profileForAgent(agent_id).model;
    }
    void setAgentModelOverride(const std::string& agent_id, const std::string& model) override {
        LaunchProfile profile = profileForAgent(agent_id);
        const LaunchPreset target_preset =
            inferredPresetForModelOverridePortable(model, profile.preset);
        const LaunchPreset previous_preset = profile.preset;
        profile.preset = target_preset;
        profile.interactive_backend = defaultSessionBackendForPresetPortable(target_preset);
        profile.use_default = false;
        profile.follow_default_launcher = target_preset == default_profile_.preset;
        profile.model = model;
        if (target_preset != previous_preset) {
            profile.command.clear();
            profile.args.clear();
            profile.reasoning_effort = defaultReasoningEffortForPresetPortable(target_preset);
        }
        agent_overrides_[agent_id] = normalizeLaunchProfileDefaultsPortable(std::move(profile));
    }

    // EnvironmentService::Delegate
    CommandResult runCommand(const std::vector<std::string>& command_args,
                             const std::string& cwd,
                             int timeout_ms) override {
        (void)timeout_ms;
        CommandResult result;
        if (command_args.empty()) {
            return result;
        }
        std::ostringstream shell;
        if (!cwd.empty()) {
            shell << "cd " << shellQuote(cwd) << " && ";
        }
        for (std::size_t i = 0; i < command_args.size(); ++i) {
            if (i) {
                shell << ' ';
            }
            shell << shellQuote(command_args[i]);
        }
        shell << " 2>&1";
        result.command_preview = shell.str();
        FILE* pipe = ::popen(shell.str().c_str(), "r");
        if (!pipe) {
            result.stderr_output = "popen failed";
            return result;
        }
        char buffer[1024];
        std::string output;
        while (std::fgets(buffer, sizeof(buffer), pipe)) {
            output += buffer;
        }
        const int status = ::pclose(pipe);
        result.exit_code = status;
        result.success = status == 0;
        result.output = output;
        result.stdout_output = output;
        return result;
    }
    bool confirmProjectTrust(const std::wstring& message, const std::wstring& title) override;
    std::wstring toWideText(const std::string& text) const override { return utf8ToWidePortable(text); }

    // AutomationController::Delegate
    std::string buildSnapshotJson() override {
        return restore_service_.buildSnapshot(
            {.wf = wf_,
             .host = *runtime_host_,
             .hwnd_value = 0,
             .current_tab = current_tab_,
             .phase_label = ctrl_.currentPhaseLabel(),
             .prompt_text = prompt_text_,
             .window_title = wf_.session_title,
             .background_launch_mode = background_launch_mode_,
             .team_plan_path = {},
             .selected_agent_id = selected_agent_id_,
             .selected_terminal_id = selected_terminal_agent_id_,
             .terminal_tab_count = FlattenTerminalAgentIds(preview().agents).size(),
             .terminal_show_low_signal = terminal_show_low_signal_,
             .automation_prefix = automation_prefix_,
             .artifact_dir = artifact_dir_,
             .automation_cmd_path = automation_cmd_path_,
             .automation_resp_path = automation_resp_path_,
             .run_artifact_dir = run_artifact_dir_,
             .run_log_path = run_log_path_,
             .restore_state_path = restore_state_path_,
             .default_profile = default_profile_,
             .fenrus_launcher_override = fenrus_launcher_override_,
             .fenrus_launcher_follows_shared_profile = false,
             .codex_cli_available = codexCliAvailablePortable(),
             .codex_cli_path = resolveCodexCliPathPortable(),
             .open_incident_count = ctrl_.countOpenStateAuditIssues(),
             .sidebar_art_enabled = true,
             .sidebar_art_frame = 0,
             .profile_for_agent = [this](const std::string& agent_id) { return profileForAgent(agent_id); },
             .provider_for_agent = [](const std::string&, const LaunchProfile& profile) {
                 return launchPresetNamePortable(profile.preset);
             },
             .status_reason_for_agent = [this](const std::string& agent_id) {
                 return agentVisibleStatusReason(agent_id);
             },
             .recovery_attention_for_agent = [this](const std::string& agent_id) {
                 return agentNeedsRecoveryAttention(agent_id);
             },
             .attention_summary_for_agent = [this](const std::string& agent_id) {
                 return buildAgentAttentionSummary(agent_id);
             },
             .approval_state_for_agent = [this](const std::string& agent_id) {
                 return ctrl_.buildApprovalState(agent_id);
             },
             .launch_profile_to_json = [](const LaunchProfile& profile) {
                 return serializeLaunchProfile(profile);
             }});
    }
    std::string currentPhaseLabel() const override { return ctrl_.currentPhaseLabel(); }
    json buildChatSnapshot() const override {
        json lines = json::array();
        for (const auto& line : wf_.chat_lines) {
            lines.push_back(
                json{{"sender", wideToUtf8Portable(line.sender)},
                     {"text", wideToUtf8Portable(line.text)},
                     {"plan_related", line.plan_related}});
        }
        return lines;
    }
    std::string summaryTextUtf8() const override { return preview().summary; }
    json buildTerminalSnapshots() const override {
        json terminals = json::object();
        std::vector<const TreeAgent*> flat;
        flattenTreeAgents(wf_.tree_agents, flat);
        for (const TreeAgent* agent : flat) {
            if (!agent) {
                continue;
            }
            terminals[agent->id] = renderAgentTerminal(agent->id, terminal_presentation_mode_);
        }
        return terminals;
    }
    void queueTeamCreation(const std::string& task) override {
        startTask({.run_mode = selected_run_mode_,
                   .default_profile = default_profile_,
                   .fenrus_override = fenrus_launcher_override_},
                  task);
    }
	    void selectAgentForAutomation(const std::string& agent_id, bool) override {
	        selected_agent_id_ = agent_id;
	        selected_terminal_agent_id_ = agent_id;
	        terminal_auto_follow_ = false;
	        if (owner_ != nil) {
	            [owner_ applyAutomationSelectedAgentId:ToNSString(agent_id)];
	        }
	        refreshAutomationStatusAfterInteraction(true);
	    }
	    void sendTerminalForAutomation(const std::string& agent_id, const std::string& text) override {
	        sendTerminal(agent_id, text);
	        refreshAutomationStatusAfterInteraction(true);
	    }
    bool setAgentModelOverrideForAutomation(const std::string& agent_id,
                                            const std::string& model,
                                            std::string& error) override {
        const std::string resolved_agent = trimCopy(agent_id).empty()
            ? trimCopy(selected_agent_id_)
            : trimCopy(agent_id);
        const std::string resolved_model = trimCopy(model);
        if (resolved_agent.empty()) {
            error = "no selected agent";
            return false;
        }
        if (resolved_model.empty()) {
            error = "missing model";
            return false;
        }
        setAgentModelOverride(resolved_agent, resolved_model);
        refreshAutomationStatusAfterInteraction(true);
        return true;
    }
    bool setControlTextForAutomation(const std::string& control,
                                     const std::wstring& text,
                                     std::string& error) override {
        NSString* controlName = ToNSString(control);
        NSString* controlText = ToNSString(wideToUtf8Portable(text));
	        if (control == "prompt") {
	            prompt_text_ = wideToUtf8Portable(text);
	            if (owner_ != nil) {
	                [owner_ applyAutomationText:controlText forControl:controlName];
	            }
	            refreshAutomationStatusAfterInteraction(true);
	            return true;
	        }
	        if (control == "chat_input") {
	            chat_input_text_ = wideToUtf8Portable(text);
	            if (owner_ != nil) {
	                [owner_ applyAutomationText:controlText forControl:controlName];
	            }
	            refreshAutomationStatusAfterInteraction(true);
	            return true;
	        }
	        if (control == "terminal_input") {
	            terminal_input_text_ = wideToUtf8Portable(text);
	            if (owner_ != nil) {
	                [owner_ applyAutomationText:controlText forControl:controlName];
	            }
	            refreshAutomationStatusAfterInteraction(true);
	            return true;
	        }
	        if (control == "command") {
	            default_profile_.command = wideToUtf8Portable(text);
	            if (owner_ != nil) {
	                [owner_ applyAutomationText:controlText forControl:controlName];
	            }
	            refreshAutomationStatusAfterInteraction(true);
	            return true;
	        }
        error = "unsupported control";
        return false;
    }
    bool clickControlForAutomation(const std::string& control, std::string& error) override {
        const std::string key = toLowerCopy(trimCopy(control));
	        if (key == "go" || key == "go_button") {
	            startTask({.run_mode = selected_run_mode_,
	                       .default_profile = default_profile_,
	                       .fenrus_override = fenrus_launcher_override_},
	                      prompt_text_);
	            refreshAutomationStatusAfterInteraction(true);
	            return true;
	        }
	        if (key == "chat_send") {
	            const std::string text = chat_input_text_;
	            sendChat(text);
	            refreshAutomationStatusAfterInteraction(true);
	            return true;
	        }
	        if (key == "terminal_send") {
	            const std::string agent_id = selected_terminal_agent_id_;
	            const std::string text = terminal_input_text_;
	            sendTerminal(agent_id, text);
	            refreshAutomationStatusAfterInteraction(true);
	            return true;
	        }
	        if (key == "restore" || key == "restore_button") {
	            const bool restored = restoreLatestSession(false);
	            if (restored) {
	                refreshAutomationStatusAfterInteraction(true);
	            }
	            return restored;
	        }
	        if (key == "terminal_trace") {
	            terminal_show_low_signal_ = !terminal_show_low_signal_;
	            refreshAutomationStatusAfterInteraction(true);
	            return true;
	        }
        error = "unsupported control";
        return false;
	    }
	    bool sendKeyForAutomation(const std::string&, const std::string&, bool, bool, bool, std::string& error) override {
	        refreshAutomationPermissionState(true);
	        error = automationPermissionGuidance(cached_automation_permission_state_);
	        return false;
	    }
    bool selectComboForAutomation(const std::string& control, int index, std::string& error) override {
        const std::string key = toLowerCopy(trimCopy(control));
        NSString* controlName = ToNSString(control);
	        if (key == "team_mode" || key == "mode") {
            if (index < 0 || index > 1) {
                error = "combo index out of range";
                return false;
            }
            selected_run_mode_ = index == 0 ? TeamRunMode::Simple : TeamRunMode::Full;
	            if (owner_ != nil) {
	                [owner_ applyAutomationComboIndex:index forControl:controlName];
	            }
	            refreshAutomationStatusAfterInteraction(true);
	            return true;
	        }
        if (key == "launcher") {
            if (index < 0 || index > 4) {
                error = "combo index out of range";
                return false;
            }
            switch (index) {
            case 0: default_profile_.preset = LaunchPreset::ClaudeCode; break;
            case 1: default_profile_.preset = LaunchPreset::Codex; break;
            case 2: default_profile_.preset = LaunchPreset::ClaudeLegacy; break;
            case 3: default_profile_.preset = LaunchPreset::CustomLegacy; break;
            case 4: default_profile_.preset = LaunchPreset::Gemini; break;
            }
            default_profile_.interactive_backend =
                default_profile_.preset == LaunchPreset::ClaudeCode
                    ? SessionBackend::StreamJson
                    : (default_profile_.preset == LaunchPreset::Codex
                           ? SessionBackend::ConPty
                           : SessionBackend::LegacyPipe);
            default_profile_ = normalizeLaunchProfileDefaultsPortable(default_profile_);
	            if (owner_ != nil) {
	                [owner_ applyAutomationComboIndex:index forControl:controlName];
	            }
	            refreshAutomationStatusAfterInteraction(true);
	            return true;
	        }
        if (key == "fenrus_launcher" || key == "fenrus_combo") {
            if (index < 0 || index > 5) {
                error = "combo index out of range";
                return false;
            }
            if (index == 0) {
                fenrus_launcher_override_.reset();
            } else {
                switch (index - 1) {
                case 0: fenrus_launcher_override_ = LaunchPreset::ClaudeCode; break;
                case 1: fenrus_launcher_override_ = LaunchPreset::Codex; break;
                case 2: fenrus_launcher_override_ = LaunchPreset::ClaudeLegacy; break;
                case 3: fenrus_launcher_override_ = LaunchPreset::CustomLegacy; break;
                case 4: fenrus_launcher_override_ = LaunchPreset::Gemini; break;
                default:
                    error = "combo index out of range";
                    return false;
                }
            }
	            if (owner_ != nil) {
	                [owner_ applyAutomationComboIndex:index forControl:controlName];
	            }
	            refreshAutomationStatusAfterInteraction(true);
	            return true;
	        }
        if (key == "terminal_mode") {
            if (index < 0 || index > 2) {
                error = "combo index out of range";
                return false;
            }
            terminal_presentation_mode_ = index == 0 ? TerminalPresentationMode::Raw
                                                     : (index == 1 ? TerminalPresentationMode::Mixed
                                                                   : TerminalPresentationMode::Readable);
	            if (owner_ != nil) {
	                [owner_ applyAutomationComboIndex:index forControl:controlName];
	            }
	            refreshAutomationStatusAfterInteraction(true);
	            return true;
	        }
        error = "unsupported";
        return false;
    }
    bool setCheckForAutomation(const std::string& control, bool checked, std::string& error) override {
        const std::string key = toLowerCopy(trimCopy(control));
	        if (key == "terminal_trace") {
	            terminal_show_low_signal_ = checked;
	            if (owner_ != nil) {
	                [owner_ applyAutomationCheckState:checked forControl:ToNSString(control)];
	            }
	            refreshAutomationStatusAfterInteraction(true);
	            return true;
	        }
	        if (key == "danger" || key == "danger_check") {
	            default_profile_.dangerous_mode = checked;
	            if (owner_ != nil) {
	                [owner_ applyAutomationCheckState:checked forControl:ToNSString(control)];
	            }
	            refreshAutomationStatusAfterInteraction(true);
	            return true;
	        }
        error = "unsupported";
        return false;
    }
    bool selectTabForAutomation(const std::string& control, int index, std::string& error) override {
        const std::string key = toLowerCopy(trimCopy(control));
        NSString* controlName = ToNSString(control);
	        if (key == "tab" || key == "main_tab") {
            if (index < 0 || index > 2) {
                error = "tab index out of range";
                return false;
            }
            current_tab_ = index;
	            if (owner_ != nil) {
	                [owner_ applyAutomationTabIndex:index forControl:controlName];
	            }
	            refreshAutomationStatusAfterInteraction(true);
	            return true;
	        }
        if (key == "agent_tab" || key == "terminal_tab") {
            std::vector<std::string> ids = FlattenTerminalAgentIds(preview().agents);
            if (index < 0 || index >= static_cast<int>(ids.size())) {
                error = "tab index out of range";
                return false;
            }
            selected_terminal_agent_id_ = ids[static_cast<std::size_t>(index)];
            selected_agent_id_ = selected_terminal_agent_id_;
            current_tab_ = 1;
	            if (owner_ != nil) {
	                [owner_ applyAutomationTabIndex:index forControl:controlName];
	            }
	            refreshAutomationStatusAfterInteraction(true);
	            return true;
	        }
        error = "unsupported";
        return false;
    }
    bool invokeAutomationAction(const std::string& action, std::string& error) override {
        const std::string key = toLowerCopy(trimCopy(action));
	        if (key == "restore_latest_session") {
	            const bool restored = restoreLatestSession(false);
	            if (restored) {
	                refreshAutomationStatusAfterInteraction(true);
	            }
	            return restored;
	        }
	        if (key == "flush_snapshot") {
	            persistRestoreState(false);
	            refreshAutomationStatusAfterInteraction(true);
	            return true;
	        }
	        if (key == "health_check" || key == "trigger_health_check") {
	            runRecoveryMaintenance(true);
	            refreshAutomationStatusAfterInteraction(true);
	            return true;
	        }
	        if (key == "force_oversight" || key == "trigger_oversight") {
	            ctrl_.runOversight(true);
	            refreshAutomationStatusAfterInteraction(true);
	            return true;
	        }
	        refreshAutomationPermissionState(true);
	        error = automationPermissionGuidance(cached_automation_permission_state_);
	        return false;
	    }
    std::string controlTextForAutomation(const std::string& control, std::string& error) override {
        const std::string key = toLowerCopy(trimCopy(control));
        if (key == "sidebar_tree" || key == "tree" || key == "agent_tree") {
            return BuildSidebarTreeText(preview().agents);
        }
        if (key == "terminal_view" || key == "terminal_rich") {
            return renderAgentTerminal(selected_terminal_agent_id_, terminal_presentation_mode_);
        }
        if (key == "terminal_meta") {
            return buildTerminalMetaForAgent(selected_terminal_agent_id_);
        }
        if (key == "summary" || key == "summary_text") {
            return summaryTextUtf8();
        }
        if (key == "prompt") {
            return prompt_text_;
        }
        if (key == "chat_input") {
            return chat_input_text_;
        }
        if (key == "chat_display") {
            const SessionPreview current = preview();
            return current.chat_transcript.empty() ? ToStdString(ChatEmptyStateText())
                                                   : current.chat_transcript;
        }
        if (key == "terminal_input") {
            return terminal_input_text_;
        }
        if (key == "command") {
            return default_profile_.command;
        }
        error = "unsupported";
        return {};
    }
    json viewMetricsForAutomation(const std::string& control, std::string& error) override {
        if (owner_ == nil) {
            error = "window unavailable";
            return json::object();
        }
        NSString* nsError = nil;
        NSDictionary<NSString*, NSNumber*>* metrics =
            [owner_ automationViewMetricsForControl:ToNSString(control) error:&nsError];
        if (metrics == nil) {
            error = nsError != nil ? ToStdString(nsError) : std::string("unsupported");
            return json::object();
        }
        json result = {
            {"first_visible_line", [[metrics objectForKey:@"first_visible_line"] integerValue]},
            {"total_lines", [[metrics objectForKey:@"total_lines"] integerValue]},
            {"pinned_to_bottom", [[metrics objectForKey:@"pinned_to_bottom"] boolValue]},
        };
        if ([metrics objectForKey:@"hidden"] != nil) {
            result["hidden"] = [[metrics objectForKey:@"hidden"] boolValue];
        }
        if ([metrics objectForKey:@"width"] != nil) {
            result["width"] = [[metrics objectForKey:@"width"] doubleValue];
        }
        if ([metrics objectForKey:@"height"] != nil) {
            result["height"] = [[metrics objectForKey:@"height"] doubleValue];
        }
        if ([metrics objectForKey:@"x"] != nil) {
            result["x"] = [[metrics objectForKey:@"x"] doubleValue];
        }
        if ([metrics objectForKey:@"y"] != nil) {
            result["y"] = [[metrics objectForKey:@"y"] doubleValue];
        }
        if ([metrics objectForKey:@"document_width"] != nil) {
            result["document_width"] = [[metrics objectForKey:@"document_width"] doubleValue];
        }
        if ([metrics objectForKey:@"document_height"] != nil) {
            result["document_height"] = [[metrics objectForKey:@"document_height"] doubleValue];
        }
        return result;
    }
    bool captureWindowForAutomation(const std::filesystem::path& path,
                                    std::string& error) override {
        if (owner_ == nil) {
            error = "window unavailable";
            return false;
        }
        NSString* nsError = nil;
        const BOOL ok = [owner_ captureAutomationWindowToPath:ToNSString(path.string())
                                                        error:&nsError];
        if (!ok && nsError != nil) {
            error = ToStdString(nsError);
        }
        return ok;
    }
    std::string selectedAgentId() const override { return selected_agent_id_; }
    std::string selectedTerminalAgentId() const override { return selected_terminal_agent_id_; }
    bool ensureProjectTrust(const std::string& cwd) override { return requestProjectTrust(cwd); }
    bool restoreSessionFromPath(const std::filesystem::path& path, bool interactive_request) override {
        return restoreFromPath(path, interactive_request);
    }
    bool launchInstanceForAutomation(const nlohmann::json& request,
                                     nlohmann::json& response_payload,
                                     std::string& error_code,
                                     std::string& error_message) override {
        response_payload = nlohmann::json::object();
        error_code.clear();
        error_message.clear();

        const std::string startup_task =
            jsonStringField(request, {"startup_task", "initial_prompt", "task"});
        const std::string restore_utf8 =
            jsonStringField(request, {"restore_path", "path", "restore"});

        if (!trimCopy(restore_utf8).empty()) {
            if (!restoreFromPath(std::filesystem::u8path(restore_utf8), false)) {
                error_code = "restore_failed";
                error_message = "restore failed";
                return false;
            }
            refreshAutomationStatusAfterInteraction(true);
            response_payload = nlohmann::json{
                {"instance_id", wf_.session_id},
                {"session_id", wf_.session_id},
                {"pid", currentProcessIdPortable()},
                {"restore_path", restore_utf8},
                {"reused_runtime", true},
            };
            return true;
        }

        if (trimCopy(startup_task).empty()) {
            error_code = "invalid_request";
            error_message = "mac runtime requires startup_task or restore_path";
            return false;
        }

        startTask({.run_mode = selected_run_mode_,
                   .default_profile = default_profile_,
                   .fenrus_override = fenrus_launcher_override_},
                  startup_task);
        refreshAutomationStatusAfterInteraction(true);
        response_payload = nlohmann::json{
            {"instance_id", wf_.session_id},
            {"session_id", wf_.session_id},
            {"pid", currentProcessIdPortable()},
            {"startup_task_chars", startup_task.size()},
            {"reused_runtime", true},
        };
        return true;
    }
    bool closeInstanceForAutomation(const nlohmann::json&,
                                    nlohmann::json& response_payload,
                                    std::string& error_code,
                                    std::string& error_message) override {
        response_payload = nlohmann::json::object();
        error_code.clear();
        error_message.clear();

        appendRunLogEvent("instance_close_requested", "pid=self");
        if (owner_ != nil && [owner_ window] != nil) {
            [[owner_ window] performClose:nil];
        }
        response_payload = nlohmann::json{
            {"instance_id", wf_.session_id},
            {"session_id", wf_.session_id},
            {"pid", currentProcessIdPortable()},
            {"queued_close", true},
        };
        return true;
    }
    bool submitInitialPromptForAutomation(const nlohmann::json& request,
                                          nlohmann::json& response_payload,
                                          std::string& error_code,
                                          std::string& error_message) override {
        response_payload = nlohmann::json::object();
        error_code.clear();
        error_message.clear();

        const std::string prompt =
            jsonStringField(request, {"prompt", "task", "text", "value"});
        if (trimCopy(prompt).empty()) {
            error_code = "invalid_request";
            error_message = "missing prompt";
            return false;
        }

        startTask({.run_mode = selected_run_mode_,
                   .default_profile = default_profile_,
                   .fenrus_override = fenrus_launcher_override_},
                  prompt);
        refreshAutomationStatusAfterInteraction(true);
        response_payload = nlohmann::json{
            {"instance_id", wf_.session_id},
            {"session_id", wf_.session_id},
            {"pid", currentProcessIdPortable()},
            {"prompt_chars", prompt.size()},
            {"queued", true},
        };
        return true;
    }
    bool submitFollowUpForAutomation(const nlohmann::json& request,
                                     nlohmann::json& response_payload,
                                     std::string& error_code,
                                     std::string& error_message) override {
        response_payload = nlohmann::json::object();
        error_code.clear();
        error_message.clear();

        const std::string prompt = jsonStringField(request, {"prompt", "text", "value"});
        if (trimCopy(prompt).empty()) {
            error_code = "invalid_request";
            error_message = "missing prompt";
            return false;
        }
        if (trimCopy(wf_.current_task_utf8).empty()) {
            error_code = "invalid_request";
            error_message = "no active session";
            return false;
        }

        std::string agent_id = jsonStringField(
            request, {"target_agent_id", "agent_id", "target_agent", "agent"});
        agent_id = trimCopy(agent_id);
        if (agent_id.empty()) {
            agent_id = trimCopy(selected_terminal_agent_id_);
        }
        if (agent_id.empty()) {
            agent_id = trimCopy(selected_agent_id_);
        }
        if (agent_id.empty()) {
            agent_id = "erasmus";
        }

        sendTerminal(agent_id, prompt);
        refreshAutomationStatusAfterInteraction(true);
        response_payload = nlohmann::json{
            {"instance_id", wf_.session_id},
            {"session_id", wf_.session_id},
            {"pid", currentProcessIdPortable()},
            {"prompt_chars", prompt.size()},
            {"queued", true},
            {"target_agent_id", agent_id},
        };
        return true;
    }

private:
    AutomationController::State automationState() {
        return {automation_prefix_,
                automation_cmd_path_,
                automation_resp_path_,
                automation_events_path_,
                run_log_path_,
                artifact_dir_,
                run_artifact_dir_,
                restore_state_path_,
                auto_last_seq_,
                keep_automation_artifacts_,
                headless_prompts_,
                automation_trust_decision_};
    }

    void addChatLineLocal(const std::wstring& sender,
                          const std::wstring& text,
                          std::uint32_t color,
                          bool plan_related) {
        std::lock_guard lock(chat_mutex_);
        wf_.chat_lines.push_back(ChatLine{sender, text, color, plan_related});
        markRestoreDirty();
    }

    void markRestoreDirty() { restore_dirty_ = true; }

	    void maybePersistRestoreState() {
	        if (!restore_dirty_) {
	            return;
	        }
        const std::uint64_t now = monotonicTickMs();
        if (now - last_restore_persist_tick_ms_ < 250) {
            return;
        }
	        persistRestoreState(false);
	    }

	    void refreshStatusBar() {
	        middle_status_ = std::to_string(countTreeAgents(wf_.tree_agents)) + " agents";
	        right_status_ = "MCP: " + wf_.mcp_status + "  Trust: " + wf_.trust_status +
	                        "  Auto: " + automationPermissionShortLabel(cached_automation_permission_state_);
	        publishCrashContextEnvironment();
	    }

	    void maybeAnnounceAutomationPermissions() {
	        if (cached_automation_permission_state_.ready() || automation_permission_guidance_announced_) {
	            return;
	        }
	        addChatLineLocal(L"System",
	                         utf8ToWidePortable(automationPermissionGuidance(cached_automation_permission_state_)),
	                         0,
	                         false);
	        automation_permission_guidance_announced_ = true;
	    }

	    void refreshAutomationPermissionState(bool force_refresh) {
	        const std::uint64_t now = monotonicTickMs();
	        if (!force_refresh &&
	            last_automation_permission_refresh_tick_ms_ != 0 &&
	            now - last_automation_permission_refresh_tick_ms_ < kAutomationPermissionRefreshIntervalMs) {
	            return;
	        }
	        cached_automation_permission_state_ = queryAutomationPermissionState();
	        last_automation_permission_refresh_tick_ms_ = now;
	    }

	    void refreshAutomationStatusAfterInteraction(bool force_refresh) {
	        refreshAutomationPermissionState(force_refresh);
	        refreshStatusBar();
	    }

	    void noteWorkflowActivity(const std::string& event, const std::string& detail = {}) {
	        const unsigned long long now = monotonicTickMs();
	        if (wf_.startup_tick == 0) {
	            wf_.startup_tick = now;
	        }
	        wf_.last_activity_tick = now;
	        if (!trimCopy(event).empty()) {
	            wf_.last_activity_event = trimCopy(event);
	        }
	        if (!trimCopy(detail).empty()) {
	            wf_.last_activity_detail = tailExcerpt(detail, 320);
	        } else if (!trimCopy(event).empty()) {
	            wf_.last_activity_detail.clear();
	        }
	    }

	    void appendTransientEvent(const std::string& event, const std::string& detail = {}) {
	        json payload{{"ts", monotonicTickMs()},
	                     {"type", event},
	                     {"pid", currentProcessIdPortable()},
	                     {"session_id", wf_.session_id},
	                     {"phase", ctrl_.currentPhaseLabel()}};
	        if (!detail.empty()) {
	            payload["detail"] = detail;
	        }
	        AppendJsonLine(automation_events_path_, payload);
	    }

	    void appendRunLogEvent(const std::string& event, const std::string& detail = {}) {
	        noteWorkflowActivity(event, detail);
	        automation_controller_.appendRunLogEvent(automationState(), wf_, event, detail);
	        appendTransientEvent(event, detail);
	        publishCrashContextEnvironment();
	    }

	    void publishCrashContextEnvironment() {
	        PublishCrashContextValue(kCrashRunArtifactDirEnv, run_artifact_dir_.string());
	        PublishCrashContextValue(kCrashRestoreStatePathEnv, restore_state_path_.string());
	        PublishCrashContextValue(kCrashRunLogPathEnv, run_log_path_.string());
	        PublishCrashContextValue(kCrashEventsPathEnv, automation_events_path_.string());
	        PublishCrashContextValue(kCrashSessionIdEnv, wf_.session_id);
	        PublishCrashContextValue(kCrashSessionTitleEnv, wf_.session_title);
	        PublishCrashContextValue(kCrashPhaseEnv, ctrl_.currentPhaseLabel());
	        PublishCrashContextValue(kCrashCurrentTabEnv, std::to_string(current_tab_));
	        PublishCrashContextValue(kCrashSelectedAgentEnv, selected_agent_id_);
	        PublishCrashContextValue(kCrashSelectedTerminalAgentEnv, selected_terminal_agent_id_);
	    }

    std::string deriveSessionTitle(const std::string& task, const std::string&) const {
        const std::string normalized = normalizeWhitespace(task);
        return normalized.empty() ? std::string("Wizard Team App")
                                  : tailExcerpt(normalized, 80);
    }

    std::string cliPresetLabel(const LaunchProfile& profile) const {
        switch (profile.preset) {
        case LaunchPreset::ClaudeCode: return "Claude Code";
        case LaunchPreset::Codex: return "Codex";
        case LaunchPreset::ClaudeLegacy: return "Claude";
        case LaunchPreset::CustomLegacy: return "Custom";
        case LaunchPreset::Gemini: return "Gemini";
        }
        return "Codex";
    }

    LaunchProfile fromRef(const LaunchProfileRef& ref) const {
        LaunchProfile profile = default_profile_;
        if (!ref.preset_name.empty()) {
            profile.preset = launchPresetFromNamePortable(ref.preset_name);
        }
        if (!ref.command.empty()) {
            profile.command = ref.command;
        }
        if (!ref.args.empty()) {
            profile.args = ref.args;
        }
        if (!ref.model.empty()) {
            profile.model = ref.model;
        }
        if (!ref.reasoning_effort.empty()) {
            profile.reasoning_effort = ref.reasoning_effort;
        }
        if (!ref.cwd.empty()) {
            profile.cwd = ref.cwd;
        }
        profile.dangerous_mode = ref.dangerous_mode;
        profile.use_default = ref.use_default;
        profile.follow_default_launcher = ref.follow_default_launcher;
        if (profile.preset == LaunchPreset::ClaudeCode) {
            profile.interactive_backend = SessionBackend::StreamJson;
        }
        return normalizeLaunchProfileDefaultsPortable(profile);
    }

    LaunchProfile profileForAgent(const std::string& agent_id) const {
        if (auto it = agent_overrides_.find(agent_id); it != agent_overrides_.end()) {
            if (!it->second.use_default && it->second.follow_default_launcher) {
                LaunchProfile profile = default_profile_;
                profile.use_default = false;
                profile.follow_default_launcher = true;
                if (!it->second.model.empty()) {
                    profile.model = it->second.model;
                }
                if (!it->second.reasoning_effort.empty()) {
                    profile.reasoning_effort = it->second.reasoning_effort;
                }
                if (!it->second.cwd.empty()) {
                    profile.cwd = it->second.cwd;
                }
                return normalizeLaunchProfileDefaultsPortable(profile);
            }
            return normalizeLaunchProfileDefaultsPortable(it->second);
        }
        if (agent_id == "fenrus" && fenrus_launcher_override_) {
            LaunchProfile profile = default_profile_;
            profile.use_default = false;
            profile.preset = *fenrus_launcher_override_;
            if (profile.preset == LaunchPreset::ClaudeCode) {
                profile.interactive_backend = SessionBackend::StreamJson;
            } else if (profile.preset == LaunchPreset::Codex) {
                profile.interactive_backend = SessionBackend::ConPty;
            }
            return normalizeLaunchProfileDefaultsPortable(profile);
        }
        return normalizeLaunchProfileDefaultsPortable(default_profile_);
    }

    std::string ensureAgentSession(const std::string& id,
                                   const std::wstring& label,
                                   const std::string& role,
                                   const LaunchProfile& profile,
                                   const std::string& prompt,
                                   const std::string& cwd) {
        if ((profile.preset == LaunchPreset::Codex || profile.preset == LaunchPreset::ClaudeCode) &&
            !ensureCodexEnvironmentForProfile(profile, cwd)) {
            return {};
        }
        if (runtime::Session* session = runtime_host_->findLatestSessionByPrefix(id)) {
            return std::string(session->id());
        }
        runtime::SessionCreateRequest request;
        request.id = id;
        request.role = role;
        request.label = label;
        request.launch_profile = runtime::LaunchProfile{
            .preset = profile.preset,
            .use_default = profile.use_default,
            .follow_default_launcher = profile.follow_default_launcher,
            .command = profile.command,
            .args = profile.args,
            .model = profile.model,
            .reasoning_effort = profile.reasoning_effort,
            .cwd = profile.cwd,
            .dangerous_mode = profile.dangerous_mode,
            .interactive_backend = profile.interactive_backend,
            .wizard_bridge_mode = profile.wizard_bridge_mode,
        };
        request.initial_prompt = prompt;
        request.working_directory = cwd;
        auto opened = runtime_host_->createSession(request);
        return opened.ok() ? std::string(opened.session->id()) : std::string{};
    }

    std::string buildAgentTranscript(const std::string& agent_id) const {
        if (agent_id.empty()) {
            return {};
        }
        if (runtime::Session* session = runtime_host_->findLatestSessionByPrefix(agent_id)) {
            return session->snapshot().output_buffer;
        }
        return {};
    }

    std::string buildTerminalMetaForAgent(const std::string& agent_id) const {
        if (trimCopy(agent_id).empty()) {
            return buildTerminalMetaText(
                wf_,
                "terminal",
                "No agent selected",
                "mac-runtime",
                "idle",
                0);
        }
        const TreeAgent* agent = findTreeAgent(wf_.tree_agents, agent_id);
        const std::string title = agent ? toUtf8(agent->label) : displayNameForAgentIdUtf8(agent_id);
        const std::string transcript = buildAgentTranscript(agent_id);
        return buildTerminalMetaText(wf_,
                                     agent_id,
                                     title,
                                     "mac-runtime",
                                     agent ? agent->status : std::string("waiting"),
                                     countTranscriptLines(transcript));
    }

    std::string renderAgentTerminal(const std::string& agent_id,
                                    TerminalPresentationMode mode) const {
        if (trimCopy(agent_id).empty()) {
            return
                "[Team App] No agent selected.\n"
                "[Team App] Start a team run or restore a session to populate live terminals.";
        }
        const std::string transcript = buildAgentTranscript(agent_id);
        if (trimCopy(transcript).empty()) {
            return "[Team App] No terminal output yet for " +
                   displayNameForAgentIdUtf8(agent_id) + ".";
        }
        const std::string readable = buildReadableTerminalText(transcript, terminal_show_low_signal_);
        switch (mode) {
        case TerminalPresentationMode::Raw:
            return transcript;
        case TerminalPresentationMode::Mixed:
            return readable + "\n\n---- Raw Transcript ----\n" + transcript;
        case TerminalPresentationMode::Readable:
            return readable;
        }
        return readable;
    }

    void handleAgentTermination(const std::string& process_id) {
        runtime::Session* session = runtime_host_->findSession(process_id);
        if (!session) {
            return;
        }
        const std::string base_id = ctrl_.resolveAgentIdForProcess(process_id);
        if (auto failed = session->failureState()) {
            wf_.pending_agent_resumes[base_id] = PendingResume{
                .prompt = failed->prompt,
                .tag = failed->tag,
                .detail = failed->detail,
                .wait_for_network = false,
                .automatic_retry = failed->likely_transient,
                .resume_attempts = 0,
                .queued_tick = monotonicTickMs(),
                .next_retry_tick = failed->likely_transient
                    ? (monotonicTickMs() + automaticResumeRetryDelayMs(0))
                    : 0,
            };
            if (TreeAgent* agent = findTreeAgentMutable(wf_.tree_agents, base_id)) {
                agent->status = "paused";
            }
            addChatLineLocal(L"System",
                             utf8ToWidePortable(displayNameForAgentIdUtf8(base_id) + " paused after a failed run."),
                             0,
                             false);
        }
        (void)session->finalizeFinishedRun();
    }

    TeamAppWindowController* owner_ = nil;
    TeamWorkflowState wf_;
    TeamWorkflowController ctrl_;
    std::unique_ptr<runtime::Host> runtime_host_;
    SessionRestoreService restore_service_;
    EnvironmentService environment_service_;
    AutomationController automation_controller_;
    LaunchProfile default_profile_;
    std::map<std::string, LaunchProfile> agent_overrides_;
    std::optional<LaunchPreset> fenrus_launcher_override_;
    mutable std::mutex chat_mutex_;
    std::string prompt_text_;
    std::string chat_input_text_;
    std::string terminal_input_text_;
    std::string selected_agent_id_;
    std::string selected_terminal_agent_id_;
    std::string left_status_ = "Ready";
    std::string middle_status_ = "0 agents";
    std::string right_status_ = "MCP: not_checked  Trust: not_checked";
    std::filesystem::path automation_cmd_path_;
    std::filesystem::path automation_resp_path_;
    std::filesystem::path automation_events_path_;
    std::filesystem::path run_log_path_;
    std::filesystem::path artifact_dir_;
    std::filesystem::path run_artifact_dir_;
    std::filesystem::path restore_state_path_;
    std::string automation_prefix_ = "wizard_team_app_mac";
    long long auto_last_seq_ = 0;
    bool keep_automation_artifacts_ = false;
    bool background_launch_mode_ = false;
    bool headless_prompts_ = false;
    std::optional<bool> automation_trust_decision_;
    bool terminal_show_low_signal_ = false;
    bool terminal_auto_follow_ = true;
    TeamRunMode selected_run_mode_ = TeamRunMode::Full;
    TerminalPresentationMode terminal_presentation_mode_ = TerminalPresentationMode::Readable;
    int current_tab_ = 0;
    std::size_t current_session_chat_start_index_ = 0;
    bool recent_restore_fallback_scanned_ = false;
	    bool automation_permission_guidance_announced_ = false;
	    bool restore_dirty_ = true;
	    std::uint64_t last_restore_persist_tick_ms_ = 0;
	    std::uint64_t last_resume_maintenance_tick_ms_ = 0;
	    std::uint64_t last_state_audit_tick_ms_ = 0;
	    AutomationPermissionState cached_automation_permission_state_{};
	    std::uint64_t last_automation_permission_refresh_tick_ms_ = 0;
	};

} // namespace team_app::mac

@interface TeamAppWindowController () <NSWindowDelegate, NSOutlineViewDataSource, NSOutlineViewDelegate> {
	@private
	    team_app::mac::SessionPreview preview_;
	    std::unique_ptr<team_app::mac::ShellAdapter> shell_;
	    NSArray* treeItems_;
	    NSArray* terminalAgentIds_;
	    NSTimer* pollTimer_;
	    BOOL tickInFlight_;
        BOOL syncingSidebarSelection_;
	    std::string cachedSidebarSignature_;
	    std::string cachedChatTranscript_;
	    std::string cachedSummaryText_;
	    std::string cachedSummaryDetail_;
	    std::string cachedTerminalMeta_;
	    std::string cachedTerminalBody_;
	    std::string cachedSessionTitle_;
	    std::string cachedStatusLeft_;
	    std::string cachedStatusMiddle_;
	    std::string cachedStatusRight_;
        BOOL closing_;
        TeamAppLaunchTeamMode pendingLaunchTeamModeOverride_;

	    FlippedView* rootView_;
	    FlippedView* toolbarPanel_;
	    FlippedView* sidebarPanel_;
        FlippedView* mainPanel_;
	    FlippedView* statusStrip_;

	    NSTextField* sessionTitleLabel_;
	    NSTextField* taskLabel_;
	    NSTextField* taskHintLabel_;
	    NSScrollView* promptScrollView_;
	    NSTextView* promptTextView_;
	    NSTextField* teamModeLabel_;
        NSView* teamModeGroupPanel_;
	    NSPopUpButton* teamModePopup_;
	    NSTextField* launcherLabel_;
        NSView* launcherGroupPanel_;
	    NSPopUpButton* launcherPopup_;
	    NSTextField* fenrusLabel_;
        NSView* fenrusGroupPanel_;
	    NSPopUpButton* fenrusPopup_;
        NSView* dangerousGroupPanel_;
	    NSButton* dangerousModeButton_;
	    NSTextField* commandLabel_;
        NSView* commandGroupPanel_;
	    NSTextField* commandField_;
        NSView* restoreGroupPanel_;
	    NSButton* restoreButton_;
        NSView* goGroupPanel_;
	    NSButton* goButton_;

    NSScrollView* sidebarScrollView_;
    NSOutlineView* sidebarTreeView_;
    FlippedView* sidebarTreeContentView_;
    NSTextView* sidebarTreeTextView_;
    WizardSidebarArtView* sidebarTreePaneView_;
    WizardSidebarArtView* sidebarArtView_;
        NSTextField* sidebarHeaderLabel_;
        NSTextField* sidebarDetailLabel_;
        NSTextField* sidebarEmptyStateLabel_;

        NSSegmentedControl* mainTabSelector_;
	    NSTabView* mainTabs_;
	    NSScrollView* chatTranscriptScrollView_;
	    NSTextView* chatTranscriptView_;
        NSTextField* chatEmptyStateLabel_;
	    NSTextField* chatHintLabel_;
	    NSTextField* chatInputField_;
	    NSButton* chatSendButton_;

    FlippedView* terminalViewContainer_;
    NSSegmentedControl* terminalTabs_;
    NSTextField* terminalMetaLabel_;
	    NSPopUpButton* terminalModePopup_;
	    NSButton* terminalTraceButton_;
	    WizardTeamTerminalView* terminalView_;
	    NSTextField* terminalHintLabel_;
	    NSTextField* terminalInputField_;
	    NSButton* terminalSendButton_;

    PlaceholderRegionView* summaryRegion_;
    NSScrollView* summaryScrollView_;
    NSTextView* summaryTextView_;
        NSTextField* summaryEmptyStateLabel_;

    NSTextField* leftStatusLabel_;
    NSTextField* middleStatusLabel_;
    NSTextField* rightStatusLabel_;
        NSView* leftStatusDivider_;
        NSView* rightStatusDivider_;
}
- (void)buildInterface;
- (void)layoutShell;
- (void)refreshFromShell;
- (void)syncInputsToShell;
- (void)stopPolling;
- (void)selectMainTabIndex:(NSInteger)index;
- (void)rebuildSidebarTreeButtons;
- (void)handleSidebarAgentClick:(id)sender;
- (nullable NSString*)agentIdForSelectedTerminalSegment;
- (BOOL)confirmProjectTrustMessage:(NSString*)message title:(NSString*)title;
- (void)tickShell:(id)sender;
@end

namespace {

SidebarTreeNode* BuildSidebarNode(const team_app::AgentPreview& preview) {
    NSMutableArray* children = [NSMutableArray arrayWithCapacity:preview.children.size()];
    for (const auto& child : preview.children) {
        [children addObject:BuildSidebarNode(child)];
    }
    NSString* title = ToNSString(preview.title + "  [" + preview.status + "]");
    return [[[SidebarTreeNode alloc] initWithTitle:title
                                           agentId:ToNSString(preview.id)
                                          children:children] autorelease];
}

NSArray* BuildSidebarTree(const std::vector<team_app::AgentPreview>& previews) {
    NSMutableArray* items = [NSMutableArray arrayWithCapacity:previews.size()];
    for (const auto& preview : previews) {
        [items addObject:BuildSidebarNode(preview)];
    }
    return [[NSArray alloc] initWithArray:items];
}

struct SidebarFlatItem {
    std::string id;
    std::string title;
    std::string status;
    int depth = 0;
};

std::vector<SidebarFlatItem> FlattenSidebarItems(const std::vector<team_app::AgentPreview>& previews) {
    std::vector<SidebarFlatItem> items;
    std::function<void(const std::vector<team_app::AgentPreview>&, int)> append =
        [&](const std::vector<team_app::AgentPreview>& nodes, int depth) {
            for (const auto& node : nodes) {
                items.push_back({node.id, node.title, node.status, depth});
                append(node.children, depth + 1);
            }
        };
    append(previews, 0);
    return items;
}

void CollectTerminalTabLabels(const std::vector<team_app::AgentPreview>& previews,
                              NSMutableArray<NSString*>* labels,
                              NSMutableArray<NSString*>* ids) {
    for (const auto& preview : previews) {
        [labels addObject:ToNSString(preview.title)];
        [ids addObject:ToNSString(preview.id)];
        CollectTerminalTabLabels(preview.children, labels, ids);
    }
}

std::string BuildAgentPreviewSignature(const std::vector<team_app::AgentPreview>& previews) {
    std::ostringstream out;
    std::function<void(const std::vector<team_app::AgentPreview>&, int)> append =
        [&](const std::vector<team_app::AgentPreview>& nodes, int depth) {
            for (const auto& node : nodes) {
                out << depth << "|" << node.id << "|" << node.title << "|" << node.status << "\n";
                append(node.children, depth + 1);
            }
        };
    append(previews, 0);
    return out.str();
}

std::vector<std::string> FlattenTerminalAgentIds(const std::vector<team_app::AgentPreview>& previews) {
    std::vector<std::string> ids;
    std::function<void(const std::vector<team_app::AgentPreview>&)> append =
        [&](const std::vector<team_app::AgentPreview>& nodes) {
            for (const auto& node : nodes) {
                ids.push_back(node.id);
                append(node.children);
            }
        };
    append(previews);
    return ids;
}

std::string BuildSidebarTreeText(const std::vector<team_app::AgentPreview>& previews) {
    std::ostringstream out;
    for (const auto& item : FlattenSidebarItems(previews)) {
        out << std::string(static_cast<std::size_t>(item.depth) * 2U, ' ')
            << "- " << item.title << " [" << item.status << "]\n";
    }
    return out.str();
}

NSInteger ComboIndexForLaunchPreset(LaunchPreset preset) {
    switch (preset) {
    case LaunchPreset::ClaudeCode: return 0;
    case LaunchPreset::Codex: return 1;
    case LaunchPreset::ClaudeLegacy: return 2;
    case LaunchPreset::CustomLegacy: return 3;
    case LaunchPreset::Gemini: return 4;
    }
    return 1;
}

NSInteger ComboIndexForFenrusOverride(const std::optional<LaunchPreset>& preset) {
    return preset ? ComboIndexForLaunchPreset(*preset) + 1 : 0;
}

team_app::TeamRunMode RunModeFromPopupTitle(NSString* title) {
    return [title isEqualToString:@"Simple"] ? team_app::TeamRunMode::Simple
                                             : team_app::TeamRunMode::Full;
}

team_app::TerminalPresentationMode TerminalModeFromPopupTitle(NSString* title) {
    const std::string text = ToStdString(title);
    if (text == "Raw") {
        return team_app::TerminalPresentationMode::Raw;
    }
    if (text == "Mixed") {
        return team_app::TerminalPresentationMode::Mixed;
    }
    return team_app::TerminalPresentationMode::Readable;
}

NSString* PopupTitleForTerminalMode(team_app::TerminalPresentationMode mode) {
    switch (mode) {
    case team_app::TerminalPresentationMode::Raw: return @"Raw";
    case team_app::TerminalPresentationMode::Mixed: return @"Mixed";
    case team_app::TerminalPresentationMode::Readable: return @"Readable";
    }
    return @"Readable";
}

LaunchPreset LaunchPresetFromPopupTitle(NSString* title) {
    const std::string text = ToStdString(title);
    if (text == "Claude Code") return LaunchPreset::ClaudeCode;
    if (text == "Codex") return LaunchPreset::Codex;
    if (text == "Claude (legacy)") return LaunchPreset::ClaudeLegacy;
    if (text == "Custom (legacy)") return LaunchPreset::CustomLegacy;
    if (text == "Gemini") return LaunchPreset::Gemini;
    return LaunchPreset::Codex;
}

LaunchProfile LaunchProfileFromUi(NSString* launcherTitle,
                                  NSString* commandOverride,
                                  BOOL dangerousMode) {
    LaunchProfile profile;
    profile.preset = LaunchPresetFromPopupTitle(launcherTitle);
    profile.command = ToStdString(commandOverride);
    profile.dangerous_mode = dangerousMode;
    profile.interactive_backend =
        profile.preset == LaunchPreset::ClaudeCode ? SessionBackend::StreamJson
                                                   : (profile.preset == LaunchPreset::Codex
                                                          ? SessionBackend::ConPty
                                                          : SessionBackend::LegacyPipe);
    return profile;
}

} // namespace

@implementation TeamAppWindowController

- (instancetype)init {
    NSWindow* window = [[NSWindow alloc] initWithContentRect:NSMakeRect(0.0, 0.0, kWindowWidth, kWindowHeight)
                                                   styleMask:(NSWindowStyleMaskTitled |
                                                              NSWindowStyleMaskClosable |
                                                              NSWindowStyleMaskMiniaturizable |
                                                              NSWindowStyleMaskResizable)
                                                     backing:NSBackingStoreBuffered
                                                       defer:NO];
    self = [super initWithWindow:window];
    [window release];
    if (!self) {
        return nil;
    }

    shell_ = std::make_unique<team_app::mac::ShellAdapter>(self);
    preview_ = shell_->preview();
    treeItems_ = BuildSidebarTree(preview_.agents);
    terminalAgentIds_ = [[NSArray alloc] init];
    closing_ = NO;

    [[self window] setTitle:[MacShellLabels defaultWindowTitle]];
    [[self window] setMinSize:NSMakeSize(980.0, 760.0)];
    [[self window] center];
    [[self window] setDelegate:self];
    [[self window] setAppearance:[NSAppearance appearanceNamed:NSAppearanceNameDarkAqua]];
    [[self window] setBackgroundColor:AppBackgroundColor()];

	    [self buildInterface];
	    [self refreshFromShell];

	    tickInFlight_ = NO;
	    pollTimer_ = [[NSTimer timerWithTimeInterval:0.25
	                                         target:self
	                                       selector:@selector(tickShell:)
	                                       userInfo:nil
	                                        repeats:YES] retain];
	    [[NSRunLoop mainRunLoop] addTimer:pollTimer_ forMode:NSRunLoopCommonModes];
	    return self;
	}

- (void)dealloc {
    [self stopPolling];
    [treeItems_ release];
    [terminalAgentIds_ release];
    shell_.reset();
    [super dealloc];
}

- (void)stopPolling {
    if (pollTimer_ == nil) {
        return;
    }
    [pollTimer_ invalidate];
    [pollTimer_ release];
    pollTimer_ = nil;
    if (shell_ != nullptr) {
        shell_->recordPollStopped();
    }
}

- (void)buildInterface {
    rootView_ = [[[FlippedView alloc] initWithFrame:NSMakeRect(0.0, 0.0, kWindowWidth, kWindowHeight)] autorelease];
    StylePanel(rootView_, AppBackgroundColor(), AppBackgroundColor());
    [[self window] setContentView:rootView_];

	    toolbarPanel_ = [[[FlippedView alloc] initWithFrame:NSZeroRect] autorelease];
        toolbarPanel_.wantsLayer = NO;
	    [rootView_ addSubview:toolbarPanel_];

	    sessionTitleLabel_ = MakeLabel([MacShellLabels defaultSessionTitle], AccentColor(), TitleFont());
	    [rootView_ addSubview:sessionTitleLabel_];
	    taskLabel_ = MakeLabel([MacShellLabels taskPromptLabel], LabelColor(), HeaderFont());
	    [rootView_ addSubview:taskLabel_];
	    taskHintLabel_ = MakeLabel([MacShellLabels taskPromptHint], DimColor(), BodyFont());
	    taskHintLabel_.alignment = NSTextAlignmentRight;
	    [rootView_ addSubview:taskHintLabel_];

	    promptScrollView_ = MakeTextArea(&promptTextView_, YES);
        promptTextView_.font = BodyFont();
        promptTextView_.textColor = TextColor();
        promptScrollView_.layer.borderColor = ControlBorderColor().CGColor;
	    [rootView_ addSubview:promptScrollView_];

        teamModeGroupPanel_ = MakeChromePanel();
        [rootView_ addSubview:teamModeGroupPanel_];
	    teamModeLabel_ = MakeLabel([MacShellLabels teamModeLabel], LabelColor(), HeaderFont());
	    [rootView_ addSubview:teamModeLabel_];
	    teamModePopup_ = [[[NSPopUpButton alloc] initWithFrame:NSZeroRect pullsDown:NO] autorelease];
	    [teamModePopup_ addItemsWithTitles:[MacShellLabels teamModeOptions]];
	    [teamModePopup_ selectItemWithTitle:@"Full"];
        StylePopupButton(teamModePopup_);
	    [rootView_ addSubview:teamModePopup_];

        launcherGroupPanel_ = MakeChromePanel();
        [rootView_ addSubview:launcherGroupPanel_];
	    launcherLabel_ = MakeLabel([MacShellLabels launcherLabel], LabelColor(), HeaderFont());
	    [rootView_ addSubview:launcherLabel_];
	    launcherPopup_ = [[[NSPopUpButton alloc] initWithFrame:NSZeroRect pullsDown:NO] autorelease];
	    [launcherPopup_ addItemsWithTitles:[MacShellLabels launcherOptions]];
	    [launcherPopup_ selectItemWithTitle:@"Codex"];
        StylePopupButton(launcherPopup_);
	    [rootView_ addSubview:launcherPopup_];

        fenrusGroupPanel_ = MakeChromePanel();
        [rootView_ addSubview:fenrusGroupPanel_];
	    fenrusLabel_ = MakeLabel([MacShellLabels fenrusLabel], LabelColor(), HeaderFont());
	    [rootView_ addSubview:fenrusLabel_];
	    fenrusPopup_ = [[[NSPopUpButton alloc] initWithFrame:NSZeroRect pullsDown:NO] autorelease];
	    [fenrusPopup_ addItemsWithTitles:[MacShellLabels fenrusLauncherOptions]];
        StylePopupButton(fenrusPopup_);
	    [rootView_ addSubview:fenrusPopup_];

        dangerousGroupPanel_ = MakeChromePanel();
        [rootView_ addSubview:dangerousGroupPanel_];
    dangerousModeButton_ = [[[NSButton alloc] initWithFrame:NSZeroRect] autorelease];
    dangerousModeButton_.buttonType = NSButtonTypeSwitch;
	    dangerousModeButton_.title = [MacShellLabels dangerousModeLabel];
	    dangerousModeButton_.state = NSControlStateValueOn;
        StyleCheckButton(dangerousModeButton_);
	    [rootView_ addSubview:dangerousModeButton_];

        commandGroupPanel_ = MakeChromePanel();
        [rootView_ addSubview:commandGroupPanel_];
	    commandLabel_ = MakeLabel([MacShellLabels commandOverrideLabel], LabelColor(), HeaderFont());
	    [rootView_ addSubview:commandLabel_];
	    commandField_ = MakeInputField([MacShellLabels commandOverridePlaceholder]);
	    [rootView_ addSubview:commandField_];

    restoreGroupPanel_ = MakeChromePanel();
    [rootView_ addSubview:restoreGroupPanel_];
    restoreButton_ = MakeActionButton([MacShellLabels restoreButtonLabel]);
    restoreButton_.target = self;
    restoreButton_.action = @selector(handleRestore:);
    [rootView_ addSubview:restoreButton_];

    goGroupPanel_ = MakeChromePanel();
    [rootView_ addSubview:goGroupPanel_];
    goButton_ = MakeActionButton([MacShellLabels goButtonLabel]);
    goButton_.target = self;
    goButton_.action = @selector(handleGo:);
    [rootView_ addSubview:goButton_];

    sidebarPanel_ = [[[FlippedView alloc] initWithFrame:NSZeroRect] autorelease];
    StylePanel(sidebarPanel_, PanelBackgroundColor(), PanelBorderColor());
    [rootView_ addSubview:sidebarPanel_];

    sidebarHeaderLabel_ = MakeLabel([MacShellLabels sidebarTitleLabel], AccentColor(), HeaderFont());
    [sidebarPanel_ addSubview:sidebarHeaderLabel_];
    sidebarDetailLabel_ = MakeLabel([MacShellLabels sidebarAgentsLabel], DimColor(), BodyFont());
    [sidebarPanel_ addSubview:sidebarDetailLabel_];

    sidebarTreeView_ = nil;
    sidebarTreeContentView_ = nil;
    sidebarTreeTextView_ = nil;
    sidebarScrollView_ = nil;
    sidebarTreePaneView_ = [[[WizardSidebarArtView alloc] initWithFrame:NSZeroRect] autorelease];
    StylePanel(sidebarTreePaneView_, EditBackgroundColor(), PaneBorderColor());
    [sidebarPanel_ addSubview:sidebarTreePaneView_];

    sidebarArtView_ = [[[WizardSidebarArtView alloc] initWithFrame:NSZeroRect] autorelease];
    StylePanel(sidebarArtView_, WizardColor(6.0, 14.0, 18.0), PaneBorderColor());
    [sidebarPanel_ addSubview:sidebarArtView_];
    sidebarEmptyStateLabel_ = MakeWrappedLabel(
        @"The team tree will populate here.\nUse Task Prompt above or Restore... to begin a session.",
        DimColor(),
        BodyFont());
    sidebarEmptyStateLabel_.alignment = NSTextAlignmentLeft;
    [sidebarPanel_ addSubview:sidebarEmptyStateLabel_];

        mainPanel_ = [[[FlippedView alloc] initWithFrame:NSZeroRect] autorelease];
        StylePanel(mainPanel_, PanelBackgroundColor(), PaneBorderColor());
        [rootView_ addSubview:mainPanel_];
        toolbarPanel_.hidden = YES;
        for (NSView* view in @[
                 sessionTitleLabel_,
                 taskLabel_,
                 taskHintLabel_,
                 promptScrollView_,
                 teamModeGroupPanel_,
                 teamModeLabel_,
                 teamModePopup_,
                 launcherGroupPanel_,
                 launcherLabel_,
                 launcherPopup_,
                 fenrusGroupPanel_,
                 fenrusLabel_,
                 fenrusPopup_,
                 dangerousGroupPanel_,
                 dangerousModeButton_,
                 commandGroupPanel_,
                 commandLabel_,
                 commandField_,
                 restoreGroupPanel_,
                 restoreButton_,
                 goGroupPanel_,
                 goButton_,
             ]) {
            [view removeFromSuperview];
            [mainPanel_ addSubview:view];
        }

        mainTabSelector_ = [[[NSSegmentedControl alloc] initWithFrame:NSZeroRect] autorelease];
        [mainTabSelector_ setSegmentCount:3];
        [mainTabSelector_ setLabel:[MacShellLabels chatTabLabel] forSegment:0];
        [mainTabSelector_ setLabel:[MacShellLabels terminalsTabLabel] forSegment:1];
        [mainTabSelector_ setLabel:[MacShellLabels summaryTabLabel] forSegment:2];
        mainTabSelector_.selectedSegment = 0;
        mainTabSelector_.target = self;
        mainTabSelector_.action = @selector(handleMainTabChange:);
        StyleSegmentedControl(mainTabSelector_, HeaderFont());
        [mainPanel_ addSubview:mainTabSelector_];

	    mainTabs_ = [[[NSTabView alloc] initWithFrame:NSZeroRect] autorelease];
        mainTabs_.appearance = [NSAppearance appearanceNamed:NSAppearanceNameDarkAqua];
        mainTabs_.tabViewType = NSNoTabsNoBorder;
        mainTabs_.drawsBackground = NO;
	    [mainPanel_ addSubview:mainTabs_];

	    FlippedView* chatView = [[[FlippedView alloc] initWithFrame:NSZeroRect] autorelease];
	    chatTranscriptScrollView_ = MakeTextArea(&chatTranscriptView_, NO);
        chatTranscriptScrollView_.layer.borderColor = PaneBorderColor().CGColor;
	    [chatView addSubview:chatTranscriptScrollView_];
        chatEmptyStateLabel_ = MakeWrappedLabel(
            ChatEmptyStateText(),
            DimColor(),
            BodyFont());
        chatEmptyStateLabel_.alignment = NSTextAlignmentLeft;
        [chatView addSubview:chatEmptyStateLabel_];
	    chatHintLabel_ = MakeLabel([MacShellLabels chatHintLabel], DimColor(), BodyFont());
	    [chatView addSubview:chatHintLabel_];
	    chatInputField_ = MakeInputField(@"Type a message to the team.");
	    [chatView addSubview:chatInputField_];
	    chatSendButton_ = MakeActionButton([MacShellLabels chatSendLabel]);
    chatSendButton_.target = self;
    chatSendButton_.action = @selector(handleChatSend:);
    [chatView addSubview:chatSendButton_];
    NSTabViewItem* chatTab = [[[NSTabViewItem alloc] initWithIdentifier:@"chat"] autorelease];
    chatTab.label = [MacShellLabels chatTabLabel];
    chatTab.view = chatView;
    [mainTabs_ addTabViewItem:chatTab];

    terminalViewContainer_ = [[[FlippedView alloc] initWithFrame:NSZeroRect] autorelease];
    terminalTabs_ = [[[NSSegmentedControl alloc] initWithFrame:NSZeroRect] autorelease];
    terminalTabs_.segmentCount = 0;
    terminalTabs_.target = self;
    terminalTabs_.action = @selector(handleTerminalTabChange:);
    StyleSegmentedControl(terminalTabs_, BodyFont());
    terminalTabs_.hidden = YES;
    [terminalViewContainer_ addSubview:terminalTabs_];
    terminalMetaLabel_ = MakeLabel([MacShellLabels terminalMetaPlaceholder], TextColor(), BodyFont());
    [terminalViewContainer_ addSubview:terminalMetaLabel_];
	    terminalModePopup_ = [[[NSPopUpButton alloc] initWithFrame:NSZeroRect pullsDown:NO] autorelease];
	    [terminalModePopup_ addItemsWithTitles:[MacShellLabels terminalModeOptions]];
	    [terminalModePopup_ selectItemWithTitle:@"Readable"];
	    terminalModePopup_.target = self;
	    terminalModePopup_.action = @selector(handleTerminalModeChange:);
        StylePopupButton(terminalModePopup_);
	    [terminalViewContainer_ addSubview:terminalModePopup_];
    terminalTraceButton_ = [[[NSButton alloc] initWithFrame:NSZeroRect] autorelease];
    terminalTraceButton_.buttonType = NSButtonTypeSwitch;
    terminalTraceButton_.title = [MacShellLabels terminalTraceLabel];
    terminalTraceButton_.target = self;
    terminalTraceButton_.action = @selector(handleTerminalTraceToggle:);
    StyleCheckButton(terminalTraceButton_);
    [terminalViewContainer_ addSubview:terminalTraceButton_];
	    terminalView_ = [[[WizardTeamTerminalView alloc] initWithFrame:NSZeroRect] autorelease];
	    [terminalViewContainer_ addSubview:terminalView_];
	    terminalHintLabel_ = MakeLabel([MacShellLabels terminalHintLabel], DimColor(), BodyFont());
	    [terminalViewContainer_ addSubview:terminalHintLabel_];
	    terminalInputField_ = MakeInputField(@"Send a follow-up to the selected agent.");
	    [terminalViewContainer_ addSubview:terminalInputField_];
    terminalSendButton_ = MakeActionButton([MacShellLabels terminalSendLabel]);
    terminalSendButton_.target = self;
    terminalSendButton_.action = @selector(handleTerminalSend:);
    [terminalViewContainer_ addSubview:terminalSendButton_];
    NSTabViewItem* terminalTab = [[[NSTabViewItem alloc] initWithIdentifier:@"terminal"] autorelease];
    terminalTab.label = [MacShellLabels terminalsTabLabel];
    terminalTab.view = terminalViewContainer_;
    [mainTabs_ addTabViewItem:terminalTab];

    FlippedView* summaryView = [[[FlippedView alloc] initWithFrame:NSZeroRect] autorelease];
    summaryRegion_ = [[[PlaceholderRegionView alloc] initWithTitle:[MacShellLabels summaryBodyTitle]
                                                        detailText:[MacShellLabels summaryWaitingText]] autorelease];
    [summaryView addSubview:summaryRegion_];
    summaryScrollView_ = MakeTextArea(&summaryTextView_, NO);
    summaryScrollView_.layer.borderColor = PaneBorderColor().CGColor;
    summaryScrollView_.autoresizingMask = NSViewWidthSizable | NSViewHeightSizable;
    [summaryRegion_.contentView addSubview:summaryScrollView_];
    summaryEmptyStateLabel_ = MakeWrappedLabel(
        @"Structured plan, execution, and validation notes will appear here.\nStart a task or restore a session to populate the summary view.",
        DimColor(),
        BodyFont());
    summaryEmptyStateLabel_.alignment = NSTextAlignmentLeft;
    [summaryRegion_.contentView addSubview:summaryEmptyStateLabel_];
    NSTabViewItem* summaryTab = [[[NSTabViewItem alloc] initWithIdentifier:@"summary"] autorelease];
    summaryTab.label = [MacShellLabels summaryTabLabel];
    summaryTab.view = summaryView;
    [mainTabs_ addTabViewItem:summaryTab];

    statusStrip_ = [[[FlippedView alloc] initWithFrame:NSZeroRect] autorelease];
    StylePanel(statusStrip_, StatusBackgroundColor(), WizardColor(0.0, 176.0, 190.0));
    [rootView_ addSubview:statusStrip_];
    leftStatusLabel_ = MakeLabel(@"", TextColor(), BodyFont());
    [statusStrip_ addSubview:leftStatusLabel_];
    middleStatusLabel_ = MakeLabel(@"", AccentColor(), BodyFont());
    [statusStrip_ addSubview:middleStatusLabel_];
    rightStatusLabel_ = MakeLabel(@"", DimColor(), BodyFont());
    rightStatusLabel_.alignment = NSTextAlignmentRight;
    [statusStrip_ addSubview:rightStatusLabel_];
    leftStatusDivider_ = MakeDivider();
    [statusStrip_ addSubview:leftStatusDivider_];
    rightStatusDivider_ = MakeDivider();
    [statusStrip_ addSubview:rightStatusDivider_];

    [self layoutShell];
}

- (void)layoutShell {
    NSRect bounds = rootView_.bounds;
    const CGFloat width = NSWidth(bounds);
    const CGFloat height = NSHeight(bounds);
    toolbarPanel_.frame = NSMakeRect(kMargin, kMargin, width - (kMargin * 2.0), kToolbarHeight);
    statusStrip_.frame = NSMakeRect(kMargin, height - kStatusHeight - 8.0, width - (kMargin * 2.0), kStatusHeight);
    const CGFloat contentTop = NSMaxY(toolbarPanel_.frame) + 10.0;
    const CGFloat contentBottom = NSMinY(statusStrip_.frame) - 12.0;
    const CGFloat contentHeight = MAX(280.0, contentBottom - contentTop);
    sidebarPanel_.frame = NSMakeRect(kMargin, contentTop, kSidebarWidth, contentHeight);
    mainPanel_.frame = NSMakeRect(NSMaxX(sidebarPanel_.frame) + 12.0,
                                  contentTop,
                                  width - NSMaxX(sidebarPanel_.frame) - (kMargin + 12.0),
                                  contentHeight);

        const CGFloat mainPanelWidth = NSWidth(mainPanel_.frame);
        const CGFloat mainPanelHeight = NSHeight(mainPanel_.frame);
        const CGFloat mainControlDeckHeight = 194.0;
        sessionTitleLabel_.frame = NSMakeRect(16.0, 10.0, mainPanelWidth - 32.0, 22.0);
        taskLabel_.frame = NSMakeRect(16.0, 36.0, 160.0, 18.0);
        taskHintLabel_.frame = NSMakeRect(MAX(220.0, mainPanelWidth - 388.0), 36.0, 372.0, 18.0);
        promptScrollView_.frame = NSMakeRect(16.0, 58.0, mainPanelWidth - 224.0, 76.0);
        restoreGroupPanel_.frame = NSMakeRect(mainPanelWidth - 216.0, 54.0, 122.0, 80.0);
        restoreButton_.frame = NSMakeRect(mainPanelWidth - 210.0, 62.0, 110.0, 64.0);
        goGroupPanel_.frame = NSMakeRect(mainPanelWidth - 88.0, 54.0, 72.0, 80.0);
        goButton_.frame = NSMakeRect(mainPanelWidth - 84.0, 62.0, 64.0, 64.0);

        teamModeGroupPanel_.frame = NSMakeRect(12.0, 138.0, 128.0, 58.0);
        teamModeLabel_.frame = NSMakeRect(20.0, 142.0, 108.0, 18.0);
        teamModePopup_.frame = NSMakeRect(18.0, 163.0, 116.0, 28.0);

        launcherGroupPanel_.frame = NSMakeRect(144.0, 138.0, 132.0, 58.0);
        launcherLabel_.frame = NSMakeRect(152.0, 142.0, 112.0, 18.0);
        launcherPopup_.frame = NSMakeRect(150.0, 163.0, 120.0, 28.0);

        fenrusGroupPanel_.frame = NSMakeRect(280.0, 138.0, 132.0, 58.0);
        fenrusLabel_.frame = NSMakeRect(288.0, 142.0, 112.0, 18.0);
        fenrusPopup_.frame = NSMakeRect(286.0, 163.0, 120.0, 28.0);

        dangerousGroupPanel_.frame = NSMakeRect(416.0, 138.0, 170.0, 58.0);
        dangerousModeButton_.frame = NSMakeRect(424.0, 162.0, 154.0, 28.0);

        commandGroupPanel_.frame = NSMakeRect(592.0, 138.0, mainPanelWidth - 608.0, 58.0);
        commandLabel_.frame = NSMakeRect(600.0, 142.0, 180.0, 18.0);
        commandField_.frame = NSMakeRect(598.0, 163.0, mainPanelWidth - 620.0, 28.0);

    const CGFloat sidebarInnerWidth = NSWidth(sidebarPanel_.frame) - 24.0;
    sidebarHeaderLabel_.frame = NSMakeRect(12.0, 10.0, sidebarInnerWidth, 18.0);
    sidebarDetailLabel_.frame = NSMakeRect(12.0, 30.0, sidebarInnerWidth, 18.0);
    const BOOL sidebarHasAgents = !preview_.agents.empty();
    const CGFloat treeTop = 56.0;
    const CGFloat sidebarBottomPadding = 12.0;
    if (sidebarHasAgents) {
        sidebarTreePaneView_.frame = NSZeroRect;
        sidebarArtView_.frame = NSMakeRect(12.0,
                                           treeTop,
                                           sidebarInnerWidth,
                                           MAX(220.0, NSHeight(sidebarPanel_.frame) - treeTop - sidebarBottomPadding));
    } else {
        const CGFloat emptyHeight =
            MIN(210.0, MAX(152.0, floor((NSHeight(sidebarPanel_.frame) - treeTop - 36.0) * 0.33)));
        const CGFloat artTop = treeTop + emptyHeight + 16.0;
        const CGFloat artHeight =
            MAX(kSidebarArtHeight, NSHeight(sidebarPanel_.frame) - artTop - sidebarBottomPadding);
        sidebarTreePaneView_.frame = NSMakeRect(12.0, treeTop, sidebarInnerWidth, emptyHeight);
        sidebarArtView_.frame = NSMakeRect(12.0, artTop, sidebarInnerWidth, artHeight);
    }
    sidebarEmptyStateLabel_.frame = NSInsetRect(sidebarTreePaneView_.frame, 14.0, 18.0);
    [self rebuildSidebarTreeButtons];

        mainTabSelector_.frame = NSMakeRect(12.0, mainControlDeckHeight + 8.0, 312.0, 30.0);
        mainTabs_.frame = NSMakeRect(12.0,
                                     mainControlDeckHeight + 46.0,
                                     mainPanelWidth - 24.0,
                                     MAX(220.0, mainPanelHeight - (mainControlDeckHeight + 58.0)));
	    NSRect tabRect = mainTabs_.bounds;
	    NSView* chatView = [[mainTabs_ tabViewItemAtIndex:0] view];
	    NSView* summaryView = [[mainTabs_ tabViewItemAtIndex:2] view];
    chatView.frame = tabRect;
    terminalViewContainer_.frame = tabRect;
    summaryView.frame = tabRect;

	    const CGFloat tabWidth = NSWidth(tabRect);
	    const CGFloat tabHeight = NSHeight(tabRect);
	    chatTranscriptScrollView_.frame = NSMakeRect(12.0, 12.0, tabWidth - 24.0, MAX(180.0, tabHeight - 102.0));
        chatEmptyStateLabel_.frame = NSInsetRect(chatTranscriptScrollView_.frame, 18.0, 24.0);
	    chatHintLabel_.frame = NSMakeRect(12.0, tabHeight - 72.0, tabWidth - 108.0, 18.0);
	    chatInputField_.frame = NSMakeRect(12.0, tabHeight - 46.0, tabWidth - 108.0, 28.0);
	    chatSendButton_.frame = NSMakeRect(tabWidth - 84.0, tabHeight - 46.0, 72.0, 28.0);

    const BOOL terminalTabsVisible = !terminalTabs_.hidden && terminalTabs_.segmentCount > 0;
    const CGFloat terminalTabsTop = 12.0;
    const CGFloat terminalMetaTop = terminalTabsVisible ? 46.0 : 12.0;
    const CGFloat terminalControlsTop = terminalTabsVisible ? 42.0 : 8.0;
    const CGFloat terminalBodyTop = terminalTabsVisible ? 76.0 : 42.0;
	    terminalTabs_.frame = NSMakeRect(12.0, terminalTabsTop, MAX(220.0, tabWidth - 24.0), 28.0);
	    terminalMetaLabel_.frame = NSMakeRect(12.0, terminalMetaTop, tabWidth - 300.0, 18.0);
	    terminalModePopup_.frame = NSMakeRect(tabWidth - 248.0, terminalControlsTop, 108.0, 26.0);
	    terminalTraceButton_.frame = NSMakeRect(tabWidth - 128.0, terminalControlsTop, 116.0, 22.0);
	    terminalView_.frame = NSMakeRect(12.0,
                                         terminalBodyTop,
                                         tabWidth - 24.0,
                                         MAX(180.0, tabHeight - (terminalBodyTop + 100.0)));
	    terminalHintLabel_.frame = NSMakeRect(12.0, tabHeight - 72.0, tabWidth - 108.0, 18.0);
	    terminalInputField_.frame = NSMakeRect(12.0, tabHeight - 46.0, tabWidth - 108.0, 28.0);
	    terminalSendButton_.frame = NSMakeRect(tabWidth - 84.0, tabHeight - 46.0, 72.0, 28.0);

    summaryRegion_.frame = NSMakeRect(12.0, 12.0, tabWidth - 24.0, tabHeight - 24.0);
    [summaryRegion_ layoutSubtreeIfNeeded];
    summaryScrollView_.frame = summaryRegion_.contentView.bounds;
    summaryEmptyStateLabel_.frame = NSInsetRect(summaryRegion_.contentView.bounds, 18.0, 20.0);

    const CGFloat statusWidth = NSWidth(statusStrip_.frame);
    const CGFloat leftColumnWidth = 290.0;
    const CGFloat middleColumnWidth = 250.0;
    leftStatusLabel_.frame = NSMakeRect(12.0, 6.0, leftColumnWidth - 20.0, 18.0);
    leftStatusDivider_.frame = NSMakeRect(leftColumnWidth, 6.0, 1.0, 18.0);
    middleStatusLabel_.frame = NSMakeRect(leftColumnWidth + 16.0, 6.0, middleColumnWidth - 32.0, 18.0);
    rightStatusDivider_.frame = NSMakeRect(leftColumnWidth + middleColumnWidth, 6.0, 1.0, 18.0);
    rightStatusLabel_.frame = NSMakeRect(leftColumnWidth + middleColumnWidth + 16.0,
                                         6.0,
                                         statusWidth - (leftColumnWidth + middleColumnWidth + 28.0),
                                         18.0);
}

- (void)refreshFromShell {
    if (closing_ || shell_ == nullptr) {
        return;
    }
    preview_ = shell_->preview();
    const std::string sidebarSignature = BuildAgentPreviewSignature(preview_.agents);
    if (cachedSidebarSignature_ != sidebarSignature) {
        cachedSidebarSignature_ = sidebarSignature;
        [treeItems_ release];
        treeItems_ = BuildSidebarTree(preview_.agents);
        [self layoutShell];
        [self rebuildSidebarTreeButtons];
    }

    NSString* promptText = ToNSString(shell_->promptTextValue());
    if (![promptTextView_.string isEqualToString:promptText]) {
        promptTextView_.string = promptText;
    }
    NSString* chatInputText = ToNSString(shell_->chatInputTextValue());
    if (![chatInputField_.stringValue isEqualToString:chatInputText]) {
        chatInputField_.stringValue = chatInputText;
    }
    NSString* terminalInputText = ToNSString(shell_->terminalInputTextValue());
    if (![terminalInputField_.stringValue isEqualToString:terminalInputText]) {
        terminalInputField_.stringValue = terminalInputText;
    }
    if (cachedSessionTitle_ != preview_.session_title) {
        cachedSessionTitle_ = preview_.session_title;
        sessionTitleLabel_.stringValue = ToolbarSessionTitle(preview_);
        [[self window] setTitle:[MacShellLabels windowTitleForSessionTitle:ToNSString(preview_.session_title)]];
    }
    const BOOL hasSidebarAgents = !preview_.agents.empty();
    sidebarTreePaneView_.hidden = YES;
    sidebarEmptyStateLabel_.hidden = hasSidebarAgents;
    NSString* sidebarDetail = SidebarDetailText(preview_);
    if (![sidebarDetailLabel_.stringValue isEqualToString:sidebarDetail]) {
        sidebarDetailLabel_.stringValue = sidebarDetail;
    }
    sidebarHeaderLabel_.hidden = hasSidebarAgents;
    sidebarDetailLabel_.hidden = hasSidebarAgents;
    if (hasSidebarAgents) {
        sidebarArtView_.headerText = @"TEAM STATUS";
        sidebarArtView_.bodyText = SidebarStatusBodyText(preview_);
    } else {
        sidebarArtView_.headerText = @"TEAM STATUS";
        sidebarArtView_.bodyText = SidebarStatusBodyText(preview_);
    }
    if (cachedChatTranscript_ != preview_.chat_transcript) {
        cachedChatTranscript_ = preview_.chat_transcript;
        chatTranscriptView_.string = ToNSString(preview_.chat_transcript);
    }
    chatEmptyStateLabel_.hidden = !cachedChatTranscript_.empty();
    if (cachedSummaryText_ != preview_.summary) {
        cachedSummaryText_ = preview_.summary;
        summaryTextView_.string = ToNSString(preview_.summary);
    }
    summaryEmptyStateLabel_.hidden = !cachedSummaryText_.empty();
    if (cachedSummaryDetail_ != preview_.summary_detail) {
        cachedSummaryDetail_ = preview_.summary_detail;
        summaryRegion_.detailText = ToNSString(preview_.summary_detail);
    }
    if (shell_->currentTabValue() >= 0 && shell_->currentTabValue() < mainTabs_.numberOfTabViewItems) {
        [self selectMainTabIndex:shell_->currentTabValue()];
    }

    // Consume one-shot CLI team-mode override on the first layout pass.
    if (pendingLaunchTeamModeOverride_ != TeamAppLaunchTeamModeNone) {
        const team_app::TeamRunMode resolved =
            pendingLaunchTeamModeOverride_ == TeamAppLaunchTeamModeSimple
                ? team_app::TeamRunMode::Simple
                : team_app::TeamRunMode::Full;
        shell_->setLaunchRunMode(resolved);
        pendingLaunchTeamModeOverride_ = TeamAppLaunchTeamModeNone;
    }

    [teamModePopup_ selectItemAtIndex:(shell_->launchRunModeValue() == team_app::TeamRunMode::Simple ? 0 : 1)];
    [launcherPopup_ selectItemAtIndex:ComboIndexForLaunchPreset(shell_->launchProfileValue().preset)];
    [fenrusPopup_ selectItemAtIndex:ComboIndexForFenrusOverride(shell_->fenrusLauncherOverrideValue())];
    RefreshPopupSelectionChrome(teamModePopup_);
    RefreshPopupSelectionChrome(launcherPopup_);
    RefreshPopupSelectionChrome(fenrusPopup_);
    dangerousModeButton_.state = shell_->launchProfileValue().dangerous_mode ? NSControlStateValueOn
                                                                             : NSControlStateValueOff;
    NSString* commandText = ToNSString(shell_->launchProfileValue().command);
    if (![commandField_.stringValue isEqualToString:commandText]) {
        commandField_.stringValue = commandText;
    }
    [terminalModePopup_ selectItemWithTitle:PopupTitleForTerminalMode(shell_->terminalPresentationModeValue())];
    RefreshPopupSelectionChrome(terminalModePopup_);

    const NSInteger previousSegmentCount = terminalTabs_.segmentCount;
    const BOOL terminalTabsWereHidden = terminalTabs_.hidden;
    NSString* previousSelectedAgentId = nil;
    if (terminalTabs_.selectedSegment >= 0 &&
        terminalTabs_.selectedSegment < (NSInteger)[terminalAgentIds_ count]) {
        previousSelectedAgentId =
            [terminalAgentIds_ objectAtIndex:(NSUInteger)terminalTabs_.selectedSegment];
    }

    NSMutableArray<NSString*>* labels = [NSMutableArray array];
    NSMutableArray<NSString*>* ids = [NSMutableArray array];
    CollectTerminalTabLabels(preview_.agents, labels, ids);
    [terminalAgentIds_ release];
    terminalAgentIds_ = [[NSArray alloc] initWithArray:ids];
    terminalTabs_.segmentCount = [labels count];
    terminalTabs_.hidden = ([labels count] == 0);
    NSInteger selected = -1;
    NSString* selectedAgentId = ToNSString(shell_->selectedTerminalAgentIdValue());
    if ([selectedAgentId length] == 0) {
        selectedAgentId = previousSelectedAgentId;
    }
    for (NSUInteger index = 0; index < [labels count]; ++index) {
        [terminalTabs_ setLabel:[labels objectAtIndex:index] forSegment:index];
        if (selectedAgentId != nil && [[ids objectAtIndex:index] isEqualToString:selectedAgentId]) {
            selected = static_cast<NSInteger>(index);
        }
    }
    if (selected < 0 && [ids count] > 0) {
        selected = 0;
        shell_->setSelectedTerminalAgentId(ToStdString([ids objectAtIndex:0]));
    } else if ([ids count] == 0) {
        shell_->setSelectedTerminalAgentId("");
    }
    terminalTabs_.selectedSegment = selected;
    if (terminalTabsWereHidden != terminalTabs_.hidden ||
        previousSegmentCount != terminalTabs_.segmentCount) {
        [self layoutShell];
    }
    terminalTraceButton_.state = shell_->terminalShowLowSignal() ? NSControlStateValueOn
                                                                 : NSControlStateValueOff;
    const std::string terminalMeta = shell_->terminalMetaTextValue();
    const std::string terminalBody = shell_->terminalRenderedTextValue();
    if (cachedTerminalMeta_ != terminalMeta) {
        cachedTerminalMeta_ = terminalMeta;
        terminalMetaLabel_.stringValue = ToNSString(terminalMeta);
    }
    if (cachedTerminalBody_ != terminalBody) {
        cachedTerminalBody_ = terminalBody;
        [terminalView_ configureWithTitle:ToNSString(preview_.terminal_title)
                                 bodyText:ToNSString(terminalBody)];
    }
    if (cachedStatusLeft_ != shell_->leftStatus()) {
        cachedStatusLeft_ = shell_->leftStatus();
        leftStatusLabel_.stringValue = ToNSString(cachedStatusLeft_);
    }
    if (cachedStatusMiddle_ != shell_->middleStatus()) {
        cachedStatusMiddle_ = shell_->middleStatus();
        middleStatusLabel_.stringValue = ToNSString(cachedStatusMiddle_);
    }
    if (cachedStatusRight_ != shell_->rightStatus()) {
        cachedStatusRight_ = shell_->rightStatus();
        rightStatusLabel_.stringValue = ToNSString(cachedStatusRight_);
    }
    [self rebuildSidebarTreeButtons];
}

- (BOOL)confirmProjectTrustMessage:(NSString*)message title:(NSString*)title {
    NSAlert* alert = [[[NSAlert alloc] init] autorelease];
    alert.messageText = title ?: @"Trust Project";
    alert.informativeText = message ?: @"";
    [alert addButtonWithTitle:@"Trust"];
    [alert addButtonWithTitle:@"Cancel"];
    return [alert runModal] == NSAlertFirstButtonReturn;
}

- (void)syncInputsToShell {
    if (closing_ || shell_ == nullptr) {
        return;
    }
    shell_->setPromptText(ToStdString(promptTextView_.string));
    shell_->setChatInputText(ToStdString(chatInputField_.stringValue));
    shell_->setTerminalInputText(ToStdString(terminalInputField_.stringValue));
    shell_->setCurrentTab(MAX(0, (int)mainTabSelector_.selectedSegment));
    shell_->setLaunchRunMode(RunModeFromPopupTitle(teamModePopup_.titleOfSelectedItem));
    shell_->setLaunchProfile(LaunchProfileFromUi(launcherPopup_.titleOfSelectedItem,
                                                 commandField_.stringValue,
                                                 dangerousModeButton_.state == NSControlStateValueOn));
    if ([fenrusPopup_.titleOfSelectedItem isEqualToString:@"Default"]) {
        shell_->setFenrusLauncherOverride(std::nullopt);
    } else {
        shell_->setFenrusLauncherOverride(LaunchPresetFromPopupTitle(fenrusPopup_.titleOfSelectedItem));
    }
    shell_->setTerminalPresentationMode(TerminalModeFromPopupTitle(terminalModePopup_.titleOfSelectedItem));
}

- (void)selectMainTabIndex:(NSInteger)index {
    if (index < 0 || index >= mainTabs_.numberOfTabViewItems) {
        return;
    }
    if (mainTabSelector_.selectedSegment != index) {
        mainTabSelector_.selectedSegment = index;
    }
    if ([mainTabs_ indexOfTabViewItem:mainTabs_.selectedTabViewItem] != index) {
        [mainTabs_ selectTabViewItemAtIndex:index];
    }
    shell_->setCurrentTab((int)index);
}

- (void)rebuildSidebarTreeButtons {
    if (sidebarTreePaneView_ == nil) {
        return;
    }
    sidebarTreePaneView_.headerText = @"TEAM TREE";
    sidebarTreePaneView_.bodyText = ToNSString(BuildSidebarTreeText(preview_.agents));
    [sidebarTreePaneView_ setNeedsDisplay:YES];
}

- (void)handleSidebarAgentClick:(id)sender {
    NSString* agentId = nil;
    if ([sender isKindOfClass:[NSGestureRecognizer class]]) {
        agentId = ((NSGestureRecognizer*)sender).view.identifier;
    } else if ([sender respondsToSelector:@selector(identifier)]) {
        agentId = [sender identifier];
    }
    if (agentId == nil || agentId.length == 0) {
        return;
    }
    shell_->noteExplicitTerminalSelection();
    shell_->setSelectedTerminalAgentId(ToStdString(agentId));
    [self selectMainTabIndex:1];
    [self refreshFromShell];
}

- (void)applyAutomationText:(NSString*)text forControl:(NSString*)control {
    NSString* key = [[control lowercaseString] stringByTrimmingCharactersInSet:[NSCharacterSet whitespaceAndNewlineCharacterSet]];
    if ([key isEqualToString:@"prompt"]) {
        promptTextView_.string = text ?: @"";
        return;
    }
    if ([key isEqualToString:@"chat_input"]) {
        chatInputField_.stringValue = text ?: @"";
        return;
    }
    if ([key isEqualToString:@"terminal_input"]) {
        terminalInputField_.stringValue = text ?: @"";
        return;
    }
    if ([key isEqualToString:@"command"]) {
        commandField_.stringValue = text ?: @"";
    }
}

- (void)applyAutomationComboIndex:(NSInteger)index forControl:(NSString*)control {
    NSString* key = [[control lowercaseString] stringByTrimmingCharactersInSet:[NSCharacterSet whitespaceAndNewlineCharacterSet]];
    if ([key isEqualToString:@"team_mode"] || [key isEqualToString:@"mode"]) {
        [teamModePopup_ selectItemAtIndex:index];
        return;
    }
    if ([key isEqualToString:@"launcher"]) {
        [launcherPopup_ selectItemAtIndex:index];
        return;
    }
    if ([key isEqualToString:@"fenrus_launcher"] || [key isEqualToString:@"fenrus_combo"]) {
        [fenrusPopup_ selectItemAtIndex:index];
        return;
    }
    if ([key isEqualToString:@"terminal_mode"]) {
        [terminalModePopup_ selectItemAtIndex:index];
    }
}

- (void)applyAutomationCheckState:(BOOL)checked forControl:(NSString*)control {
    NSString* key = [[control lowercaseString] stringByTrimmingCharactersInSet:[NSCharacterSet whitespaceAndNewlineCharacterSet]];
    if ([key isEqualToString:@"terminal_trace"]) {
        terminalTraceButton_.state = checked ? NSControlStateValueOn : NSControlStateValueOff;
        return;
    }
    if ([key isEqualToString:@"danger"] || [key isEqualToString:@"danger_check"]) {
        dangerousModeButton_.state = checked ? NSControlStateValueOn : NSControlStateValueOff;
    }
}

- (void)applyAutomationTabIndex:(NSInteger)index forControl:(NSString*)control {
    NSString* key = [[control lowercaseString] stringByTrimmingCharactersInSet:[NSCharacterSet whitespaceAndNewlineCharacterSet]];
    if ([key isEqualToString:@"tab"] || [key isEqualToString:@"main_tab"]) {
        if (index >= 0 && index < mainTabs_.numberOfTabViewItems) {
            [self selectMainTabIndex:index];
        }
        return;
    }
    if ([key isEqualToString:@"agent_tab"] || [key isEqualToString:@"terminal_tab"]) {
        if (index >= 0 && index < terminalTabs_.segmentCount) {
            shell_->noteExplicitTerminalSelection();
            terminalTabs_.selectedSegment = index;
            shell_->setSelectedTerminalAgentId(
                ToStdString([terminalAgentIds_ objectAtIndex:(NSUInteger)index]));
            [self selectMainTabIndex:1];
        }
    }
}

- (void)applyAutomationSelectedAgentId:(NSString*)agentId {
    if (agentId == nil || [agentId length] == 0) {
        return;
    }
    for (NSInteger index = 0; index < (NSInteger)[terminalAgentIds_ count]; ++index) {
        if ([[terminalAgentIds_ objectAtIndex:(NSUInteger)index] isEqualToString:agentId]) {
            shell_->noteExplicitTerminalSelection();
            terminalTabs_.selectedSegment = index;
            shell_->setSelectedTerminalAgentId(ToStdString(agentId));
            [self selectMainTabIndex:1];
            break;
        }
    }
}

- (NSDictionary<NSString*, NSNumber*>*)automationViewMetricsForControl:(NSString*)control
                                                                 error:(NSString* _Nullable * _Nullable)error {
    NSString* key = [[control lowercaseString] stringByTrimmingCharactersInSet:[NSCharacterSet whitespaceAndNewlineCharacterSet]];
    if ([key isEqualToString:@"chat_display"]) {
        return MetricsForTextView(chatTranscriptView_, chatTranscriptScrollView_);
    }
    if ([key isEqualToString:@"terminal_view"] || [key isEqualToString:@"terminal_rich"]) {
        return [terminalView_ automationMetrics];
    }
    if ([key isEqualToString:@"summary"] || [key isEqualToString:@"summary_text"]) {
        return MetricsForTextView(summaryTextView_, summaryScrollView_);
    }
    if ([key isEqualToString:@"sidebar_tree"] || [key isEqualToString:@"tree"] ||
        [key isEqualToString:@"agent_tree"]) {
        NSInteger totalLines = 0;
        NSString* body = sidebarTreePaneView_.bodyText ?: @"";
        if (body.length > 0) {
            totalLines = 1;
            for (NSUInteger index = 0; index < body.length; ++index) {
                if ([body characterAtIndex:index] == '\n') {
                    ++totalLines;
                }
            }
        }
        NSMutableDictionary<NSString*, NSNumber*>* metrics = [NSMutableDictionary dictionary];
        [metrics setObject:@0 forKey:@"first_visible_line"];
        [metrics setObject:@(totalLines) forKey:@"total_lines"];
        [metrics setObject:@NO forKey:@"pinned_to_bottom"];
        [metrics setObject:@(sidebarTreePaneView_.hidden) forKey:@"hidden"];
        [metrics setObject:@(NSMinX(sidebarTreePaneView_.frame)) forKey:@"x"];
        [metrics setObject:@(NSMinY(sidebarTreePaneView_.frame)) forKey:@"y"];
        [metrics setObject:@(NSWidth(sidebarTreePaneView_.frame)) forKey:@"width"];
        [metrics setObject:@(NSHeight(sidebarTreePaneView_.frame)) forKey:@"height"];
        [metrics setObject:@(NSWidth(sidebarTreePaneView_.bounds)) forKey:@"document_width"];
        [metrics setObject:@(NSHeight(sidebarTreePaneView_.bounds)) forKey:@"document_height"];
        return metrics;
    }
    if (error != nil) {
        *error = @"view metrics are only available for output panes";
    }
    return nil;
}

- (BOOL)captureAutomationWindowToPath:(NSString*)path
                                error:(NSString* _Nullable * _Nullable)error {
    if (path == nil || [path length] == 0) {
        if (error != nil) {
            *error = @"missing path";
        }
        return NO;
    }

    NSWindow* window = self.window;
    NSView* contentView = window.contentView;
    if (window == nil || contentView == nil) {
        if (error != nil) {
            *error = @"window unavailable";
        }
        return NO;
    }

    const NSRect bounds = contentView.bounds;
    if (NSIsEmptyRect(bounds)) {
        if (error != nil) {
            *error = @"window bounds are empty";
        }
        return NO;
    }

    [[NSFileManager defaultManager] createDirectoryAtPath:[path stringByDeletingLastPathComponent]
                              withIntermediateDirectories:YES
                                               attributes:nil
                                                    error:nil];

    [window displayIfNeeded];
    [contentView displayIfNeeded];

    NSBitmapImageRep* rep = [contentView bitmapImageRepForCachingDisplayInRect:bounds];
    NSData* png = nil;
    if (rep != nil) {
        [contentView cacheDisplayInRect:bounds toBitmapImageRep:rep];
        png = [rep representationUsingType:NSBitmapImageFileTypePNG properties:@{}];
    }

    if (png == nil) {
        if (error != nil) {
            *error = @"failed to capture a composed window image";
        }
        return NO;
    }

    NSError* writeError = nil;
    const BOOL ok = [png writeToURL:[NSURL fileURLWithPath:path]
                            options:NSDataWritingAtomic
                              error:&writeError];
    if (!ok && error != nil) {
        *error = writeError.localizedDescription ?: @"failed to write png";
    }
    return ok;
}

- (nullable NSString*)agentIdForSelectedTerminalSegment {
    NSInteger selected = terminalTabs_.selectedSegment;
    if (selected < 0 || selected >= (NSInteger)[terminalAgentIds_ count]) {
        return nil;
    }
    return [terminalAgentIds_ objectAtIndex:(NSUInteger)selected];
}

- (void)tickShell:(id)sender {
    (void)sender;
    if (closing_ || tickInFlight_ || shell_ == nullptr) {
        return;
    }
    tickInFlight_ = YES;
    [self syncInputsToShell];
    shell_->tick();
    [self refreshFromShell];
    tickInFlight_ = NO;
}

- (void)windowDidResize:(NSNotification*)notification {
    (void)notification;
    [self layoutShell];
}

- (void)windowWillClose:(NSNotification*)notification {
    (void)notification;
    closing_ = YES;
    [self stopPolling];
    if (shell_ != nullptr) {
        shell_->prepareForWindowClose();
    }
}

- (void)prepareForApplicationTermination {
    closing_ = YES;
    [self stopPolling];
    if (shell_ != nullptr) {
        shell_->prepareForApplicationTermination();
    }
}

- (void)handleRestore:(id)sender {
    (void)sender;
    [self syncInputsToShell];
    const auto& recentEntries = shell_->recentRestoreEntries();
    if (!recentEntries.empty()) {
        NSMenu* menu = [[[NSMenu alloc] initWithTitle:@"Restore"] autorelease];
        const std::size_t maxEntries = std::min<std::size_t>(5, recentEntries.size());
        for (std::size_t index = 0; index < maxEntries; ++index) {
            const auto& entry = recentEntries[index];
            std::string label;
            if (!entry.saved_at.empty()) {
                label += entry.saved_at + "  ";
            }
            if (!entry.phase.empty()) {
                label += "[" + entry.phase + "] ";
            }
            if (!entry.session_title.empty()) {
                label += entry.session_title;
            } else if (!entry.task_excerpt.empty()) {
                label += entry.task_excerpt;
            } else {
                label += "(untitled session)";
            }
            NSMenuItem* item = [[[NSMenuItem alloc] initWithTitle:ToNSString(label)
                                                           action:@selector(handleRestoreMenuItem:)
                                                    keyEquivalent:@""] autorelease];
            item.tag = static_cast<NSInteger>(index);
            item.target = self;
            [menu addItem:item];
        }
        [menu addItem:[NSMenuItem separatorItem]];
        NSMenuItem* browseItem = [[[NSMenuItem alloc] initWithTitle:@"Browse..."
                                                             action:@selector(handleRestoreBrowse:)
                                                      keyEquivalent:@""] autorelease];
        browseItem.target = self;
        [menu addItem:browseItem];
        [menu popUpMenuPositioningItem:nil
                            atLocation:NSMakePoint(0.0, NSHeight(restoreButton_.bounds))
                                inView:restoreButton_];
        return;
    }
    [self handleRestoreBrowse:sender];
}

- (void)handleRestoreMenuItem:(id)sender {
    NSInteger index = [sender tag];
    const auto& recentEntries = shell_->recentRestoreEntries();
    if (index >= 0 && index < (NSInteger)recentEntries.size()) {
        shell_->restoreFromPath(recentEntries[static_cast<std::size_t>(index)].state_path, true);
        [self refreshFromShell];
    }
}

- (void)handleRestoreBrowse:(id)sender {
    (void)sender;
    NSOpenPanel* panel = [NSOpenPanel openPanel];
    panel.title = [MacShellLabels restoreDialogTitle];
    panel.canChooseDirectories = NO;
    panel.canChooseFiles = YES;
    panel.allowedContentTypes = @[ UTTypeJSON ];
    if ([panel runModal] == NSModalResponseOK) {
        shell_->restoreFromPath(std::filesystem::path(ToStdString(panel.URL.path)));
        [self refreshFromShell];
    }
}

- (void)restoreFromLaunchPath:(NSString*)path {
    if (path == nil || [path length] == 0) {
        return;
    }
    shell_->restoreFromPath(std::filesystem::path(ToStdString(path)), true);
    [self refreshFromShell];
}

- (void)setLaunchTeamModeOverride:(TeamAppLaunchTeamMode)mode {
    if (mode == TeamAppLaunchTeamModeNone) {
        return;
    }
    pendingLaunchTeamModeOverride_ = mode;
    // If the shell is already live, apply immediately so the first
    // presented frame shows the correct selection.
    if (shell_ != nullptr && teamModePopup_ != nil) {
        const team_app::TeamRunMode resolved =
            mode == TeamAppLaunchTeamModeSimple
                ? team_app::TeamRunMode::Simple
                : team_app::TeamRunMode::Full;
        shell_->setLaunchRunMode(resolved);
        [teamModePopup_ selectItemAtIndex:(resolved == team_app::TeamRunMode::Simple ? 0 : 1)];
        RefreshPopupSelectionChrome(teamModePopup_);
        pendingLaunchTeamModeOverride_ = TeamAppLaunchTeamModeNone;
    }
}

- (void)handleGo:(id)sender {
    (void)sender;
    [self syncInputsToShell];
    LaunchProfile profile = LaunchProfileFromUi(launcherPopup_.selectedItem.title,
                                                commandField_.stringValue,
                                                dangerousModeButton_.state == NSControlStateValueOn);
    team_app::mac::LaunchSettings settings;
    settings.run_mode = [teamModePopup_.titleOfSelectedItem isEqualToString:@"Simple"]
                            ? team_app::TeamRunMode::Simple
                            : team_app::TeamRunMode::Full;
    settings.default_profile = profile;
    if (![fenrusPopup_.titleOfSelectedItem isEqualToString:@"Default"]) {
        settings.fenrus_override = LaunchPresetFromPopupTitle(fenrusPopup_.titleOfSelectedItem);
    }
    shell_->setPromptText(ToStdString(promptTextView_.string));
    shell_->startTask(settings, ToStdString(promptTextView_.string));
    [self refreshFromShell];
}

- (void)handleChatSend:(id)sender {
    (void)sender;
    [self syncInputsToShell];
    shell_->sendChat(ToStdString(chatInputField_.stringValue));
    chatInputField_.stringValue = @"";
    [self refreshFromShell];
}

- (void)handleTerminalSend:(id)sender {
    (void)sender;
    [self syncInputsToShell];
    NSString* agentId = [self agentIdForSelectedTerminalSegment];
    std::string target = ToStdString(agentId);
    shell_->sendTerminal(target, ToStdString(terminalInputField_.stringValue));
    terminalInputField_.stringValue = @"";
    [self refreshFromShell];
}

- (void)handleMainTabChange:(id)sender {
    (void)sender;
    [self selectMainTabIndex:mainTabSelector_.selectedSegment];
    shell_->setCurrentTab((int)mainTabSelector_.selectedSegment);
    [self refreshFromShell];
}

- (void)handleTerminalTabChange:(id)sender {
    (void)sender;
    NSString* agentId = [self agentIdForSelectedTerminalSegment];
    shell_->noteExplicitTerminalSelection();
    shell_->setSelectedTerminalAgentId(ToStdString(agentId));
    [self refreshFromShell];
}

- (void)handleTerminalTraceToggle:(id)sender {
    (void)sender;
    shell_->setTerminalShowLowSignal(terminalTraceButton_.state == NSControlStateValueOn);
    [self refreshFromShell];
}

- (void)handleTerminalModeChange:(id)sender {
    (void)sender;
    shell_->setTerminalPresentationMode(TerminalModeFromPopupTitle(terminalModePopup_.titleOfSelectedItem));
    [self refreshFromShell];
}

- (NSInteger)outlineView:(NSOutlineView*)outlineView numberOfChildrenOfItem:(id)item {
    (void)outlineView;
    return item == nil ? [treeItems_ count] : [[item children] count];
}

- (id)outlineView:(NSOutlineView*)outlineView child:(NSInteger)index ofItem:(id)item {
    (void)outlineView;
    return item == nil ? [treeItems_ objectAtIndex:(NSUInteger)index]
                       : [[item children] objectAtIndex:(NSUInteger)index];
}

- (BOOL)outlineView:(NSOutlineView*)outlineView isItemExpandable:(id)item {
    (void)outlineView;
    return [[item children] count] > 0;
}

- (NSView*)outlineView:(NSOutlineView*)outlineView viewForTableColumn:(NSTableColumn*)tableColumn item:(id)item {
    (void)tableColumn;
    NSTableCellView* cell = [outlineView makeViewWithIdentifier:@"AgentCell" owner:self];
    if (cell == nil) {
        cell = [[[NSTableCellView alloc] initWithFrame:NSMakeRect(0.0, 0.0, 220.0, 22.0)] autorelease];
        cell.identifier = @"AgentCell";
        NSTextField* label = MakeLabel(@"", TextColor(), MonoFont());
        label.frame = NSMakeRect(4.0, 2.0, 210.0, 18.0);
        [cell addSubview:label];
        cell.textField = label;
    }
    cell.textField.stringValue = [item title];
    return cell;
}

- (void)outlineViewSelectionDidChange:(NSNotification*)notification {
    if (syncingSidebarSelection_) {
        return;
    }
    NSOutlineView* outline = (NSOutlineView*)notification.object;
    id item = [outline itemAtRow:outline.selectedRow];
    if (item != nil) {
        shell_->noteExplicitTerminalSelection();
        shell_->setSelectedTerminalAgentId(ToStdString([item agentId]));
        [self refreshFromShell];
    }
}

@end

namespace team_app::mac {

bool ShellAdapter::confirmProjectTrust(const std::wstring& message,
                                       const std::wstring& title) {
    TeamAppWindowController* owner = owner_;
    if (owner == nil) {
        return false;
    }
    return [owner confirmProjectTrustMessage:ToNSString(wideToUtf8Portable(message))
                                       title:ToNSString(wideToUtf8Portable(title))];
}

void ShowMainWindow() {}

} // namespace team_app::mac
