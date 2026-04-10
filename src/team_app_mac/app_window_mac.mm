#import <AppKit/AppKit.h>

#import "MacShellLabels.h"
#import "PlaceholderRegionView.h"
#import "TeamAppWindowController.h"
#import "app_window_mac.h"
#import "terminal_view_mac.h"

#include "agent_process_mac.h"

namespace {

constexpr CGFloat kWindowWidth = 1100.0;
constexpr CGFloat kWindowHeight = 864.0;
constexpr CGFloat kMargin = 18.0;
constexpr CGFloat kToolbarHeight = 188.0;
constexpr CGFloat kSidebarWidth = 260.0;
constexpr CGFloat kSidebarArtHeight = 168.0;
constexpr CGFloat kStatusHeight = 30.0;

NSColor* WizardColor(CGFloat red, CGFloat green, CGFloat blue, CGFloat alpha = 1.0) {
    return [NSColor colorWithCalibratedRed:red / 255.0
                                     green:green / 255.0
                                      blue:blue / 255.0
                                     alpha:alpha];
}

NSColor* AppBackgroundColor() {
    return WizardColor(0.0, 0.0, 0.0);
}

NSColor* PanelBackgroundColor() {
    return WizardColor(10.0, 10.0, 14.0);
}

NSColor* PanelBorderColor() {
    return WizardColor(76.0, 76.0, 76.0);
}

NSColor* EditBackgroundColor() {
    return WizardColor(18.0, 18.0, 18.0);
}

NSColor* AccentColor() {
    return WizardColor(255.0, 253.0, 85.0);
}

NSColor* LabelColor() {
    return WizardColor(255.0, 0.0, 255.0);
}

NSColor* TextColor() {
    return WizardColor(0.0, 232.0, 232.0);
}

NSColor* DimColor() {
    return WizardColor(150.0, 150.0, 118.0);
}

NSColor* StatusBackgroundColor() {
    return WizardColor(8.0, 16.0, 18.0);
}

void StylePanel(NSView* view, NSColor* fill, NSColor* border) {
    view.wantsLayer = YES;
    view.layer.backgroundColor = fill.CGColor;
    view.layer.borderColor = border.CGColor;
    view.layer.borderWidth = 1.0;
    view.layer.cornerRadius = 0.0;
}

NSFont* TitleFont() {
    return [NSFont fontWithName:@"Avenir Next Condensed Demi Bold" size:18.0] ?: [NSFont boldSystemFontOfSize:18.0];
}

NSFont* HeaderFont() {
    return [NSFont fontWithName:@"Avenir Next Demi Bold" size:13.0] ?: [NSFont boldSystemFontOfSize:13.0];
}

NSFont* BodyFont() {
    return [NSFont systemFontOfSize:12.0];
}

NSFont* MonoFont() {
    return [NSFont monospacedSystemFontOfSize:12.0 weight:NSFontWeightRegular];
}

NSTextField* MakeLabel(NSString* text, NSColor* color, NSFont* font) {
    NSTextField* label = [NSTextField labelWithString:text ?: @""];
    label.backgroundColor = [NSColor clearColor];
    label.textColor = color;
    label.font = font;
    label.lineBreakMode = NSLineBreakByTruncatingTail;
    return label;
}

NSButton* MakeActionButton(NSString* title) {
    NSButton* button = [[[NSButton alloc] initWithFrame:NSZeroRect] autorelease];
    button.title = title ?: @"";
    button.font = HeaderFont();
    button.bezelStyle = NSBezelStyleRegularSquare;
    return button;
}

NSTextField* MakeInputField(NSString* placeholder) {
    NSTextField* field = [[[NSTextField alloc] initWithFrame:NSZeroRect] autorelease];
    field.placeholderString = placeholder ?: @"";
    field.drawsBackground = YES;
    field.backgroundColor = EditBackgroundColor();
    field.textColor = TextColor();
    field.font = BodyFont();
    field.bordered = YES;
    return field;
}

NSScrollView* MakeTextArea(NSTextView** outTextView, BOOL editable) {
    NSScrollView* scrollView = [[[NSScrollView alloc] initWithFrame:NSZeroRect] autorelease];
    scrollView.hasVerticalScroller = YES;
    scrollView.hasHorizontalScroller = NO;
    scrollView.borderType = NSBezelBorder;
    scrollView.drawsBackground = YES;
    scrollView.backgroundColor = EditBackgroundColor();

    NSTextView* textView = [[[NSTextView alloc] initWithFrame:NSZeroRect] autorelease];
    textView.editable = editable;
    textView.selectable = YES;
    textView.drawsBackground = YES;
    textView.backgroundColor = EditBackgroundColor();
    textView.textColor = TextColor();
    textView.font = MonoFont();
    textView.insertionPointColor = AccentColor();
    textView.verticallyResizable = YES;
    textView.horizontallyResizable = NO;
    [[textView textContainer] setContainerSize:NSMakeSize(CGFLOAT_MAX, CGFLOAT_MAX)];
    [[textView textContainer] setWidthTracksTextView:YES];
    scrollView.documentView = textView;

    if (outTextView != nullptr) {
        *outTextView = textView;
    }
    return scrollView;
}

NSString* ToNSString(const std::string& text) {
    return [NSString stringWithUTF8String:text.c_str()];
}

@interface FlippedView : NSView
@end

@implementation FlippedView

- (BOOL)isFlipped {
    return YES;
}

@end

@interface SidebarTreeNode : NSObject {
@private
    NSString* title_;
    NSArray* children_;
}

- (instancetype)initWithTitle:(NSString*)title children:(NSArray*)children;
- (NSString*)title;
- (NSArray*)children;

@end

@implementation SidebarTreeNode

- (instancetype)initWithTitle:(NSString*)title children:(NSArray*)children {
    self = [super init];
    if (!self) {
        return nil;
    }
    title_ = [title copy];
    children_ = [children copy];
    return self;
}

- (void)dealloc {
    [title_ release];
    [children_ release];
    [super dealloc];
}

- (NSString*)title {
    return title_;
}

- (NSArray*)children {
    return children_;
}

@end

NSArray* BuildSidebarTree() {
    return [[NSArray alloc] init];
}

SidebarTreeNode* BuildSidebarNode(const team_app::mac::AgentPreview& preview) {
    NSMutableArray* children = [NSMutableArray arrayWithCapacity:preview.children.size()];
    for (const auto& child : preview.children) {
        [children addObject:BuildSidebarNode(child)];
    }
    NSString* title = ToNSString(preview.title + "  [" + preview.status + "]");
    return [[[SidebarTreeNode alloc] initWithTitle:title children:children] autorelease];
}

NSArray* BuildSidebarTree(const std::vector<team_app::mac::AgentPreview>& previews) {
    NSMutableArray* items = [NSMutableArray arrayWithCapacity:previews.size()];
    for (const auto& preview : previews) {
        [items addObject:BuildSidebarNode(preview)];
    }
    return [[NSArray alloc] initWithArray:items];
}

void CollectTerminalTabLabels(const std::vector<team_app::mac::AgentPreview>& previews,
                              NSMutableArray<NSString*>* labels) {
    for (const auto& preview : previews) {
        if ([labels count] >= 3) {
            return;
        }
        [labels addObject:ToNSString(preview.title)];
        CollectTerminalTabLabels(preview.children, labels);
    }
}

@interface WizardSidebarArtView : NSView
@end

@implementation WizardSidebarArtView

- (BOOL)isFlipped {
    return YES;
}

- (void)drawRect:(NSRect)dirtyRect {
    [super drawRect:dirtyRect];
    [PanelBackgroundColor() setFill];
    NSRectFill(dirtyRect);

    [WizardColor(0.0, 176.0, 190.0) setFill];
    NSRectFill(NSMakeRect(0.0, 0.0, NSWidth(self.bounds), 2.0));

    const CGFloat leftX = 52.0;
    const CGFloat rightX = 156.0;
    const CGFloat baseY = NSHeight(self.bounds) - 48.0;

    [WizardColor(255.0, 110.0, 220.0) setFill];
    NSRectFill(NSMakeRect(leftX - 22.0, baseY - 54.0, 44.0, 34.0));
    NSRectFill(NSMakeRect(leftX - 12.0, baseY - 74.0, 24.0, 20.0));
    NSRectFill(NSMakeRect(leftX - 4.0, baseY - 90.0, 8.0, 16.0));

    [WizardColor(40.0, 96.0, 220.0) setFill];
    NSRectFill(NSMakeRect(rightX - 22.0, baseY - 48.0, 44.0, 28.0));
    NSRectFill(NSMakeRect(rightX - 12.0, baseY - 66.0, 24.0, 18.0));
    NSRectFill(NSMakeRect(rightX - 4.0, baseY - 82.0, 8.0, 16.0));

    NSDictionary* labelAttributes = @{
        NSFontAttributeName: [NSFont monospacedSystemFontOfSize:11.0 weight:NSFontWeightMedium],
        NSForegroundColorAttributeName: DimColor()
    };
    [@"ERASMUS" drawAtPoint:NSMakePoint(20.0, 18.0) withAttributes:labelAttributes];
    [@"FENRUS" drawAtPoint:NSMakePoint(130.0, 18.0) withAttributes:labelAttributes];
}

@end

TeamAppWindowController* gWindowController = nil;

} // namespace

@interface TeamAppWindowController () <NSWindowDelegate, NSOutlineViewDataSource, NSOutlineViewDelegate> {
@private
    team_app::mac::SessionPreview preview_;
    NSArray* treeItems_;

    FlippedView* rootView_;
    FlippedView* toolbarPanel_;
    FlippedView* sidebarPanel_;
    FlippedView* statusStrip_;

    NSTextField* sessionTitleLabel_;
    NSTextField* promptLabel_;
    NSTextField* promptHintLabel_;
    NSScrollView* promptScrollView_;
    NSTextView* promptTextView_;
    NSButton* restoreButton_;
    NSButton* goButton_;
    NSTextField* teamModeLabel_;
    NSPopUpButton* teamModePopup_;
    NSTextField* launcherLabel_;
    NSPopUpButton* launcherPopup_;
    NSTextField* fenrusLabel_;
    NSPopUpButton* fenrusPopup_;
    NSButton* dangerousModeButton_;
    NSTextField* commandLabel_;
    NSTextField* commandField_;

    NSScrollView* sidebarScrollView_;
    NSOutlineView* sidebarTreeView_;
    WizardSidebarArtView* sidebarArtView_;

    NSTabView* mainTabs_;
    FlippedView* chatView_;
    NSScrollView* chatTranscriptScrollView_;
    NSTextView* chatTranscriptView_;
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

    FlippedView* summaryView_;
    PlaceholderRegionView* summaryRegion_;
    NSScrollView* summaryScrollView_;
    NSTextView* summaryTextView_;

    NSTextField* leftStatusLabel_;
    NSTextField* middleStatusLabel_;
    NSTextField* rightStatusLabel_;
}

- (void)buildInterface;
- (void)layoutShell;
- (void)applyPreviewContent;
- (void)handleRestore:(id)sender;
- (void)handleGo:(id)sender;
- (void)handleChatSend:(id)sender;
- (void)handleTerminalSend:(id)sender;
- (void)handleTerminalTabChange:(id)sender;

@end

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

    preview_ = team_app::mac::makeInitialSessionPreview();
    treeItems_ = BuildSidebarTree(preview_.agents);

    [[self window] setTitle:[MacShellLabels defaultWindowTitle]];
    [[self window] setMinSize:NSMakeSize(980.0, 760.0)];
    [[self window] center];
    [[self window] setDelegate:self];

    [self buildInterface];
    [self applyPreviewContent];
    [self layoutShell];
    return self;
}

- (void)dealloc {
    [treeItems_ release];
    [super dealloc];
}

- (void)buildInterface {
    rootView_ = [[[FlippedView alloc] initWithFrame:NSMakeRect(0.0, 0.0, kWindowWidth, kWindowHeight)] autorelease];
    StylePanel(rootView_, AppBackgroundColor(), AppBackgroundColor());
    [[self window] setContentView:rootView_];

    toolbarPanel_ = [[[FlippedView alloc] initWithFrame:NSZeroRect] autorelease];
    StylePanel(toolbarPanel_, PanelBackgroundColor(), PanelBorderColor());
    [rootView_ addSubview:toolbarPanel_];

    sessionTitleLabel_ = MakeLabel([MacShellLabels defaultSessionTitle], AccentColor(), TitleFont());
    [toolbarPanel_ addSubview:sessionTitleLabel_];

    promptLabel_ = MakeLabel([MacShellLabels taskPromptLabel], LabelColor(), HeaderFont());
    [toolbarPanel_ addSubview:promptLabel_];

    promptHintLabel_ = MakeLabel([MacShellLabels taskPromptHint], DimColor(), BodyFont());
    promptHintLabel_.alignment = NSTextAlignmentRight;
    [toolbarPanel_ addSubview:promptHintLabel_];

    promptScrollView_ = MakeTextArea(&promptTextView_, YES);
    [toolbarPanel_ addSubview:promptScrollView_];

    restoreButton_ = MakeActionButton([MacShellLabels restoreButtonLabel]);
    [restoreButton_ setTarget:self];
    [restoreButton_ setAction:@selector(handleRestore:)];
    [toolbarPanel_ addSubview:restoreButton_];

    goButton_ = MakeActionButton([MacShellLabels goButtonLabel]);
    [goButton_ setTarget:self];
    [goButton_ setAction:@selector(handleGo:)];
    [toolbarPanel_ addSubview:goButton_];

    teamModeLabel_ = MakeLabel([MacShellLabels teamModeLabel], LabelColor(), HeaderFont());
    [toolbarPanel_ addSubview:teamModeLabel_];
    teamModePopup_ = [[[NSPopUpButton alloc] initWithFrame:NSZeroRect pullsDown:NO] autorelease];
    [teamModePopup_ addItemsWithTitles:[MacShellLabels teamModeOptions]];
    [toolbarPanel_ addSubview:teamModePopup_];

    launcherLabel_ = MakeLabel([MacShellLabels launcherLabel], LabelColor(), HeaderFont());
    [toolbarPanel_ addSubview:launcherLabel_];
    launcherPopup_ = [[[NSPopUpButton alloc] initWithFrame:NSZeroRect pullsDown:NO] autorelease];
    [launcherPopup_ addItemsWithTitles:[MacShellLabels launcherOptions]];
    [toolbarPanel_ addSubview:launcherPopup_];

    fenrusLabel_ = MakeLabel([MacShellLabels fenrusLabel], LabelColor(), HeaderFont());
    [toolbarPanel_ addSubview:fenrusLabel_];
    fenrusPopup_ = [[[NSPopUpButton alloc] initWithFrame:NSZeroRect pullsDown:NO] autorelease];
    [fenrusPopup_ addItemsWithTitles:[MacShellLabels fenrusLauncherOptions]];
    [toolbarPanel_ addSubview:fenrusPopup_];

    dangerousModeButton_ = [[[NSButton alloc] initWithFrame:NSZeroRect] autorelease];
    dangerousModeButton_.buttonType = NSSwitchButton;
    dangerousModeButton_.title = [MacShellLabels dangerousModeLabel];
    dangerousModeButton_.font = BodyFont();
    [toolbarPanel_ addSubview:dangerousModeButton_];

    commandLabel_ = MakeLabel([MacShellLabels commandOverrideLabel], LabelColor(), HeaderFont());
    [toolbarPanel_ addSubview:commandLabel_];
    commandField_ = MakeInputField([MacShellLabels commandOverridePlaceholder]);
    [toolbarPanel_ addSubview:commandField_];

    sidebarPanel_ = [[[FlippedView alloc] initWithFrame:NSZeroRect] autorelease];
    StylePanel(sidebarPanel_, PanelBackgroundColor(), PanelBorderColor());
    [rootView_ addSubview:sidebarPanel_];

    sidebarTreeView_ = [[[NSOutlineView alloc] initWithFrame:NSZeroRect] autorelease];
    NSTableColumn* column = [[[NSTableColumn alloc] initWithIdentifier:@"agents"] autorelease];
    [column setWidth:220.0];
    [sidebarTreeView_ addTableColumn:column];
    [sidebarTreeView_ setOutlineTableColumn:column];
    [sidebarTreeView_ setHeaderView:nil];
    [sidebarTreeView_ setDelegate:self];
    [sidebarTreeView_ setDataSource:self];
    [sidebarTreeView_ setBackgroundColor:EditBackgroundColor()];
    [sidebarTreeView_ setSelectionHighlightStyle:NSTableViewSelectionHighlightStyleSourceList];

    sidebarScrollView_ = [[[NSScrollView alloc] initWithFrame:NSZeroRect] autorelease];
    sidebarScrollView_.hasVerticalScroller = YES;
    sidebarScrollView_.borderType = NSBezelBorder;
    sidebarScrollView_.drawsBackground = YES;
    sidebarScrollView_.backgroundColor = EditBackgroundColor();
    sidebarScrollView_.documentView = sidebarTreeView_;
    [sidebarPanel_ addSubview:sidebarScrollView_];

    sidebarArtView_ = [[[WizardSidebarArtView alloc] initWithFrame:NSZeroRect] autorelease];
    StylePanel(sidebarArtView_, PanelBackgroundColor(), PanelBorderColor());
    [sidebarPanel_ addSubview:sidebarArtView_];

    mainTabs_ = [[[NSTabView alloc] initWithFrame:NSZeroRect] autorelease];
    [rootView_ addSubview:mainTabs_];

    chatView_ = [[[FlippedView alloc] initWithFrame:NSZeroRect] autorelease];
    chatTranscriptScrollView_ = MakeTextArea(&chatTranscriptView_, NO);
    [chatView_ addSubview:chatTranscriptScrollView_];
    chatHintLabel_ = MakeLabel([MacShellLabels chatHintLabel], LabelColor(), BodyFont());
    [chatView_ addSubview:chatHintLabel_];
    chatInputField_ = MakeInputField(@"Type a message to the team.");
    [chatView_ addSubview:chatInputField_];
    chatSendButton_ = MakeActionButton([MacShellLabels chatSendLabel]);
    [chatSendButton_ setTarget:self];
    [chatSendButton_ setAction:@selector(handleChatSend:)];
    [chatView_ addSubview:chatSendButton_];
    NSTabViewItem* chatTab = [[[NSTabViewItem alloc] initWithIdentifier:@"chat"] autorelease];
    chatTab.label = [MacShellLabels chatTabLabel];
    chatTab.view = chatView_;
    [mainTabs_ addTabViewItem:chatTab];

    terminalViewContainer_ = [[[FlippedView alloc] initWithFrame:NSZeroRect] autorelease];
    terminalTabs_ = [[[NSSegmentedControl alloc] initWithFrame:NSZeroRect] autorelease];
    [terminalTabs_ setSegmentCount:3];
    [terminalTabs_ setLabel:@"Fenrus" forSegment:0];
    [terminalTabs_ setLabel:@"Worker 3" forSegment:1];
    [terminalTabs_ setLabel:@"Subworker 3.1" forSegment:2];
    [terminalTabs_ setTrackingMode:NSSegmentSwitchTrackingSelectOne];
    [terminalTabs_ setSelectedSegment:0];
    [terminalTabs_ setTarget:self];
    [terminalTabs_ setAction:@selector(handleTerminalTabChange:)];
    [terminalViewContainer_ addSubview:terminalTabs_];

    terminalMetaLabel_ = MakeLabel([MacShellLabels terminalMetaPlaceholder], TextColor(), BodyFont());
    [terminalViewContainer_ addSubview:terminalMetaLabel_];
    terminalModePopup_ = [[[NSPopUpButton alloc] initWithFrame:NSZeroRect pullsDown:NO] autorelease];
    [terminalModePopup_ addItemsWithTitles:[MacShellLabels terminalModeOptions]];
    [terminalModePopup_ selectItemWithTitle:@"Readable"];
    [terminalViewContainer_ addSubview:terminalModePopup_];
    terminalTraceButton_ = [[[NSButton alloc] initWithFrame:NSZeroRect] autorelease];
    terminalTraceButton_.buttonType = NSSwitchButton;
    terminalTraceButton_.title = [MacShellLabels terminalTraceLabel];
    terminalTraceButton_.font = BodyFont();
    [terminalViewContainer_ addSubview:terminalTraceButton_];
    terminalView_ = [[[WizardTeamTerminalView alloc] initWithFrame:NSZeroRect] autorelease];
    [terminalViewContainer_ addSubview:terminalView_];
    terminalHintLabel_ = MakeLabel([MacShellLabels terminalHintLabel], LabelColor(), BodyFont());
    [terminalViewContainer_ addSubview:terminalHintLabel_];
    terminalInputField_ = MakeInputField(@"Send a follow-up to the selected agent.");
    [terminalViewContainer_ addSubview:terminalInputField_];
    terminalSendButton_ = MakeActionButton([MacShellLabels terminalSendLabel]);
    [terminalSendButton_ setTarget:self];
    [terminalSendButton_ setAction:@selector(handleTerminalSend:)];
    [terminalViewContainer_ addSubview:terminalSendButton_];
    NSTabViewItem* terminalTab = [[[NSTabViewItem alloc] initWithIdentifier:@"terminal"] autorelease];
    terminalTab.label = [MacShellLabels terminalsTabLabel];
    terminalTab.view = terminalViewContainer_;
    [mainTabs_ addTabViewItem:terminalTab];

    summaryView_ = [[[FlippedView alloc] initWithFrame:NSZeroRect] autorelease];
    summaryRegion_ = [[[PlaceholderRegionView alloc] initWithTitle:[MacShellLabels summaryBodyTitle]
                                                        detailText:[MacShellLabels summaryWaitingText]] autorelease];
    [summaryView_ addSubview:summaryRegion_];
    summaryScrollView_ = MakeTextArea(&summaryTextView_, NO);
    summaryScrollView_.autoresizingMask = NSViewWidthSizable | NSViewHeightSizable;
    [summaryRegion_.contentView addSubview:summaryScrollView_];
    NSTabViewItem* summaryTab = [[[NSTabViewItem alloc] initWithIdentifier:@"summary"] autorelease];
    summaryTab.label = [MacShellLabels summaryTabLabel];
    summaryTab.view = summaryView_;
    [mainTabs_ addTabViewItem:summaryTab];
    [mainTabs_ selectTabViewItemAtIndex:0];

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

    [sidebarTreeView_ reloadData];
    [sidebarTreeView_ expandItem:nil expandChildren:YES];
}

- (void)applyPreviewContent {
    promptTextView_.string = ToNSString(preview_.prompt_text);
    sessionTitleLabel_.stringValue = ToNSString(preview_.session_title);
    if (!preview_.session_title.empty()) {
        [[self window] setTitle:[NSString stringWithFormat:@"%@ - %@",
                                 ToNSString(preview_.session_title),
                                 [MacShellLabels defaultWindowTitle]]];
    }
    [teamModePopup_ selectItemWithTitle:@"Full"];
    [launcherPopup_ selectItemWithTitle:@"Codex"];
    [fenrusPopup_ selectItemWithTitle:@"Default"];
    NSMutableArray<NSString*>* terminalLabels = [NSMutableArray arrayWithCapacity:3];
    CollectTerminalTabLabels(preview_.agents, terminalLabels);
    while ([terminalLabels count] < 3) {
        [terminalLabels addObject:[NSString stringWithFormat:@"Agent %lu",
                                   static_cast<unsigned long>([terminalLabels count] + 1)]];
    }
    [terminalTabs_ setSegmentCount:3];
    for (NSInteger index = 0; index < 3; ++index) {
        [terminalTabs_ setLabel:[terminalLabels objectAtIndex:(NSUInteger)index] forSegment:index];
    }
    chatTranscriptView_.string = ToNSString(preview_.chat_transcript);
    summaryTextView_.string = [NSString stringWithFormat:@"%@\n\n%@",
                               [MacShellLabels summaryBodyTitle],
                               ToNSString(preview_.summary)];
    summaryRegion_.detailText = ToNSString(preview_.summary_detail);
    [terminalView_ configureWithTitle:ToNSString(preview_.terminal_title)
                             bodyText:ToNSString(preview_.terminal_body)];

    leftStatusLabel_.stringValue = ToNSString(preview_.primary_status);
    middleStatusLabel_.stringValue = ToNSString(preview_.secondary_status);
    rightStatusLabel_.stringValue = ToNSString(preview_.backend);
}

- (void)layoutShell {
    NSRect bounds = rootView_.bounds;
    CGFloat width = NSWidth(bounds);
    CGFloat height = NSHeight(bounds);

    toolbarPanel_.frame = NSMakeRect(kMargin, kMargin, width - (kMargin * 2.0), kToolbarHeight);
    statusStrip_.frame = NSMakeRect(kMargin, height - kStatusHeight - 8.0, width - (kMargin * 2.0), kStatusHeight);

    CGFloat contentTop = NSMaxY(toolbarPanel_.frame) + 14.0;
    CGFloat contentBottom = NSMinY(statusStrip_.frame) - 12.0;
    CGFloat contentHeight = MAX(280.0, contentBottom - contentTop);

    sidebarPanel_.frame = NSMakeRect(kMargin, contentTop, kSidebarWidth, contentHeight);
    mainTabs_.frame = NSMakeRect(NSMaxX(sidebarPanel_.frame) + 12.0,
                                 contentTop,
                                 width - NSMaxX(sidebarPanel_.frame) - (kMargin + 12.0),
                                 contentHeight);

    const CGFloat toolbarWidth = NSWidth(toolbarPanel_.frame);
    sessionTitleLabel_.frame = NSMakeRect(16.0, 12.0, toolbarWidth - 32.0, 22.0);
    promptHintLabel_.frame = NSMakeRect(toolbarWidth - 320.0, 16.0, 304.0, 18.0);
    promptLabel_.frame = NSMakeRect(16.0, 40.0, 120.0, 18.0);
    promptScrollView_.frame = NSMakeRect(16.0, 60.0, toolbarWidth - 16.0 - 176.0 - 16.0, 62.0);
    restoreButton_.frame = NSMakeRect(toolbarWidth - 160.0, 60.0, 96.0, 62.0);
    goButton_.frame = NSMakeRect(toolbarWidth - 56.0, 60.0, 40.0, 62.0);

    CGFloat controlsY = 134.0;
    teamModeLabel_.frame = NSMakeRect(16.0, controlsY, 90.0, 18.0);
    teamModePopup_.frame = NSMakeRect(16.0, controlsY + 20.0, 108.0, 28.0);
    launcherLabel_.frame = NSMakeRect(136.0, controlsY, 90.0, 18.0);
    launcherPopup_.frame = NSMakeRect(136.0, controlsY + 20.0, 116.0, 28.0);
    fenrusLabel_.frame = NSMakeRect(264.0, controlsY, 90.0, 18.0);
    fenrusPopup_.frame = NSMakeRect(264.0, controlsY + 20.0, 116.0, 28.0);
    dangerousModeButton_.frame = NSMakeRect(392.0, controlsY + 20.0, 138.0, 24.0);
    commandLabel_.frame = NSMakeRect(542.0, controlsY, 150.0, 18.0);
    commandField_.frame = NSMakeRect(542.0, controlsY + 20.0, toolbarWidth - 558.0, 28.0);

    const CGFloat sidebarInnerWidth = NSWidth(sidebarPanel_.frame) - 24.0;
    const CGFloat treeHeight = MAX(180.0, NSHeight(sidebarPanel_.frame) - kSidebarArtHeight - 28.0);
    sidebarScrollView_.frame = NSMakeRect(12.0, 12.0, sidebarInnerWidth, treeHeight);
    sidebarArtView_.frame = NSMakeRect(12.0, NSMaxY(sidebarScrollView_.frame) + 12.0, sidebarInnerWidth, kSidebarArtHeight);

    NSRect tabRect = [mainTabs_ contentRect];
    chatView_.frame = tabRect;
    terminalViewContainer_.frame = tabRect;
    summaryView_.frame = tabRect;

    const CGFloat tabWidth = NSWidth(tabRect);
    const CGFloat tabHeight = NSHeight(tabRect);
    chatTranscriptScrollView_.frame = NSMakeRect(12.0, 12.0, tabWidth - 24.0, MAX(180.0, tabHeight - 94.0));
    chatHintLabel_.frame = NSMakeRect(12.0, tabHeight - 72.0, tabWidth - 160.0, 18.0);
    chatInputField_.frame = NSMakeRect(12.0, tabHeight - 48.0, tabWidth - 108.0, 28.0);
    chatSendButton_.frame = NSMakeRect(tabWidth - 84.0, tabHeight - 48.0, 72.0, 28.0);

    terminalTabs_.frame = NSMakeRect(12.0, 12.0, MIN(400.0, tabWidth - 220.0), 28.0);
    terminalMetaLabel_.frame = NSMakeRect(12.0, 48.0, tabWidth - 300.0, 18.0);
    terminalModePopup_.frame = NSMakeRect(tabWidth - 248.0, 44.0, 108.0, 26.0);
    terminalTraceButton_.frame = NSMakeRect(tabWidth - 128.0, 44.0, 116.0, 22.0);
    terminalView_.frame = NSMakeRect(12.0, 76.0, tabWidth - 24.0, MAX(180.0, tabHeight - 166.0));
    terminalHintLabel_.frame = NSMakeRect(12.0, tabHeight - 78.0, tabWidth - 160.0, 18.0);
    terminalInputField_.frame = NSMakeRect(12.0, tabHeight - 50.0, tabWidth - 108.0, 28.0);
    terminalSendButton_.frame = NSMakeRect(tabWidth - 84.0, tabHeight - 50.0, 72.0, 28.0);

    summaryRegion_.frame = NSMakeRect(12.0, 12.0, tabWidth - 24.0, tabHeight - 24.0);
    [summaryRegion_ layoutSubtreeIfNeeded];
    summaryScrollView_.frame = summaryRegion_.contentView.bounds;

    leftStatusLabel_.frame = NSMakeRect(12.0, 6.0, 250.0, 18.0);
    middleStatusLabel_.frame = NSMakeRect((NSWidth(statusStrip_.frame) - 220.0) * 0.5, 6.0, 220.0, 18.0);
    rightStatusLabel_.frame = NSMakeRect(NSWidth(statusStrip_.frame) - 320.0, 6.0, 308.0, 18.0);
}

- (void)windowDidResize:(NSNotification*)notification {
    (void)notification;
    [self layoutShell];
}

- (void)handleRestore:(id)sender {
    (void)sender;
    NSOpenPanel* panel = [NSOpenPanel openPanel];
    panel.title = [MacShellLabels restoreDialogTitle];
    panel.canChooseDirectories = NO;
    panel.canChooseFiles = YES;
    panel.allowedFileTypes = @[ @"json" ];

    if ([panel runModal] == NSModalResponseOK) {
        NSURL* url = [panel URL];
        rightStatusLabel_.stringValue = [NSString stringWithFormat:@"Restore source: %@", [url lastPathComponent] ?: @"selected"];
        middleStatusLabel_.stringValue = @"Restore path selected";
    } else {
        middleStatusLabel_.stringValue = @"Restore cancelled";
    }
}

- (void)handleGo:(id)sender {
    (void)sender;
    NSString* firstLine = [[[promptTextView_.string componentsSeparatedByCharactersInSet:[NSCharacterSet newlineCharacterSet]] firstObject] copy];
    if ([firstLine length] == 0) {
        [firstLine release];
        firstLine = [[MacShellLabels defaultSessionTitle] copy];
    }

    sessionTitleLabel_.stringValue = firstLine;
    [[self window] setTitle:[NSString stringWithFormat:@"%@ - %@", firstLine, [MacShellLabels defaultWindowTitle]]];
    middleStatusLabel_.stringValue = @"Planning staged";
    [firstLine release];
}

- (void)handleChatSend:(id)sender {
    (void)sender;
    if ([chatInputField_.stringValue length] == 0) {
        return;
    }
    NSString* appended = [NSString stringWithFormat:@"%@\n\nUser: %@",
                          chatTranscriptView_.string ?: @"",
                          chatInputField_.stringValue];
    chatTranscriptView_.string = appended;
    chatInputField_.stringValue = @"";
    middleStatusLabel_.stringValue = @"Chat staged";
}

- (void)handleTerminalSend:(id)sender {
    (void)sender;
    NSString* agentLabel = [terminalTabs_ labelForSegment:MAX(0, [terminalTabs_ selectedSegment])];
    if ([terminalInputField_.stringValue length] == 0) {
        middleStatusLabel_.stringValue = @"Terminal input idle";
        return;
    }

    NSString* body = [NSString stringWithFormat:@"%@\n> %@: %@",
                      ToNSString(preview_.terminal_body),
                      agentLabel ?: @"Agent",
                      terminalInputField_.stringValue];
    [terminalView_ configureWithTitle:agentLabel ?: ToNSString(preview_.terminal_title) bodyText:body];
    terminalInputField_.stringValue = @"";
    middleStatusLabel_.stringValue = @"Terminal cue queued";
}

- (void)handleTerminalTabChange:(id)sender {
    (void)sender;
    NSString* agentLabel = [terminalTabs_ labelForSegment:MAX(0, [terminalTabs_ selectedSegment])];
    terminalMetaLabel_.stringValue = [NSString stringWithFormat:@"%@  |  provider: codex  |  backend: %@",
                                      agentLabel ?: @"Agent",
                                      ToNSString(preview_.backend)];
    [terminalView_ configureWithTitle:agentLabel ?: ToNSString(preview_.terminal_title)
                             bodyText:ToNSString(preview_.terminal_body)];
}

- (NSInteger)outlineView:(NSOutlineView*)outlineView numberOfChildrenOfItem:(id)item {
    (void)outlineView;
    if (item == nil) {
        return [treeItems_ count];
    }
    return [[item children] count];
}

- (id)outlineView:(NSOutlineView*)outlineView child:(NSInteger)index ofItem:(id)item {
    (void)outlineView;
    if (item == nil) {
        return [treeItems_ objectAtIndex:(NSUInteger)index];
    }
    return [[item children] objectAtIndex:(NSUInteger)index];
}

- (BOOL)outlineView:(NSOutlineView*)outlineView isItemExpandable:(id)item {
    (void)outlineView;
    return [[item children] count] > 0;
}

- (NSView*)outlineView:(NSOutlineView*)outlineView viewForTableColumn:(NSTableColumn*)tableColumn item:(id)item {
    (void)tableColumn;
    NSTableCellView* cell = [outlineView makeViewWithIdentifier:@"AgentCell" owner:self];
    if (cell == nil) {
        cell = [[[NSTableCellView alloc] initWithFrame:NSMakeRect(0.0, 0.0, 200.0, 22.0)] autorelease];
        cell.identifier = @"AgentCell";
        NSTextField* label = MakeLabel(@"", TextColor(), MonoFont());
        label.frame = NSMakeRect(4.0, 2.0, 190.0, 18.0);
        [cell addSubview:label];
        cell.textField = label;
    }
    cell.textField.stringValue = [item title];
    return cell;
}

@end

namespace team_app::mac {

void ShowMainWindow() {
    if (gWindowController == nil) {
        gWindowController = [[TeamAppWindowController alloc] init];
    }
    [gWindowController showWindow:nil];
    [NSApp activateIgnoringOtherApps:YES];
}

} // namespace team_app::mac
