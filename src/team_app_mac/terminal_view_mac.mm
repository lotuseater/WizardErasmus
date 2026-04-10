#import "terminal_view_mac.h"

namespace {

NSColor* WizardColor(CGFloat red, CGFloat green, CGFloat blue) {
    return [NSColor colorWithCalibratedRed:red / 255.0
                                     green:green / 255.0
                                      blue:blue / 255.0
                                     alpha:1.0];
}

} // namespace

@implementation WizardTeamTerminalView {
    NSString* titleText_;
    NSString* bodyText_;
    NSScrollView* scrollView_;
    NSTextView* textView_;
}

- (instancetype)initWithFrame:(NSRect)frameRect {
    self = [super initWithFrame:frameRect];
    if (self) {
        titleText_ = [@"Terminal" copy];
        bodyText_ = [@"" copy];
        [self setWantsLayer:YES];
        self.layer.backgroundColor = WizardColor(0.0, 0.0, 0.0).CGColor;
        self.layer.borderColor = WizardColor(0.0, 168.0, 180.0).CGColor;
        self.layer.borderWidth = 2.0;
        self.layer.cornerRadius = 0.0;

        scrollView_ = [[NSScrollView alloc] initWithFrame:NSZeroRect];
        scrollView_.hasVerticalScroller = YES;
        scrollView_.hasHorizontalScroller = NO;
        scrollView_.borderType = NSNoBorder;
        scrollView_.drawsBackground = YES;
        scrollView_.backgroundColor = WizardColor(0.0, 8.0, 10.0);
        scrollView_.wantsLayer = YES;
        scrollView_.layer.backgroundColor = WizardColor(0.0, 8.0, 10.0).CGColor;

        textView_ = [[NSTextView alloc] initWithFrame:NSZeroRect];
        textView_.editable = NO;
        textView_.selectable = YES;
        textView_.drawsBackground = YES;
        textView_.backgroundColor = WizardColor(0.0, 8.0, 10.0);
        textView_.textColor = WizardColor(0.0, 232.0, 232.0);
        textView_.font = [NSFont monospacedSystemFontOfSize:13.0 weight:NSFontWeightRegular];
        textView_.verticallyResizable = YES;
        textView_.horizontallyResizable = NO;
        textView_.insertionPointColor = WizardColor(255.0, 253.0, 85.0);
        textView_.focusRingType = NSFocusRingTypeNone;
        textView_.textContainerInset = NSMakeSize(8.0, 10.0);
        textView_.minSize = NSMakeSize(0.0, 0.0);
        textView_.maxSize = NSMakeSize(CGFLOAT_MAX, CGFLOAT_MAX);
        textView_.autoresizingMask = NSViewWidthSizable;
        [[textView_ textContainer] setContainerSize:NSMakeSize(CGFLOAT_MAX, CGFLOAT_MAX)];
        [[textView_ textContainer] setWidthTracksTextView:YES];
        scrollView_.documentView = textView_;
        [self addSubview:scrollView_];
    }
    return self;
}

- (void)dealloc {
    [titleText_ release];
    [bodyText_ release];
    [scrollView_ release];
    [textView_ release];
    [super dealloc];
}

- (BOOL)isFlipped {
    return YES;
}

- (void)configureWithTitle:(NSString*)titleText bodyText:(NSString*)bodyText {
    [titleText_ release];
    titleText_ = [titleText copy];
    const BOOL wasPinnedToBottom = [[self automationMetrics][@"pinned_to_bottom"] boolValue];
    NSString* nextBodyText = [bodyText copy];
    if (![bodyText_ isEqualToString:nextBodyText]) {
        [bodyText_ release];
        bodyText_ = nextBodyText;
        textView_.string = bodyText_ ?: @"";
        [self updateDocumentLayoutPreservingBottom:wasPinnedToBottom];
    } else {
        [nextBodyText release];
    }
    self.accessibilityLabel = titleText_ ?: @"Terminal";
}

- (NSDictionary<NSString*, NSNumber*>*)automationMetrics {
    NSLayoutManager* layoutManager = textView_.layoutManager;
    NSTextContainer* textContainer = textView_.textContainer;
    NSString* content = textView_.string ?: @"";
    NSUInteger totalLines = 0;
    if ([content length] == 0) {
        totalLines = 0;
    } else {
        totalLines = 1;
        for (NSUInteger i = 0; i < [content length]; ++i) {
            if ([content characterAtIndex:i] == '\n') {
                ++totalLines;
            }
        }
    }

    NSUInteger firstVisibleLine = 0;
    if (layoutManager != nil && textContainer != nil) {
        const NSRect visibleRect = [[scrollView_ contentView] documentVisibleRect];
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

    const NSRect visibleRect = [[scrollView_ contentView] documentVisibleRect];
    const CGFloat visibleBottom = NSMaxY(visibleRect);
    const CGFloat contentBottom = NSMaxY(textView_.bounds);
    const BOOL pinnedToBottom = contentBottom <= 0.0 || (contentBottom - visibleBottom) <= 2.0;

    return @{
        @"first_visible_line" : @(firstVisibleLine),
        @"total_lines" : @(totalLines),
        @"pinned_to_bottom" : @(pinnedToBottom),
    };
}

- (void)drawRect:(NSRect)dirtyRect {
    [super drawRect:dirtyRect];
}

- (void)layout {
    [super layout];
    scrollView_.frame = NSInsetRect(self.bounds, 12.0, 12.0);
    [self updateDocumentLayoutPreservingBottom:[[self automationMetrics][@"pinned_to_bottom"] boolValue]];
}

- (void)updateDocumentLayoutPreservingBottom:(BOOL)pinnedToBottom {
    if (textView_ == nil || scrollView_ == nil) {
        return;
    }

    const NSSize contentSize = scrollView_.contentSize;
    if (contentSize.width <= 1.0 || contentSize.height <= 1.0) {
        return;
    }

    NSTextContainer* textContainer = textView_.textContainer;
    NSLayoutManager* layoutManager = textView_.layoutManager;
    if (textContainer == nil || layoutManager == nil) {
        return;
    }

    textContainer.containerSize = NSMakeSize(contentSize.width, CGFLOAT_MAX);
    textContainer.widthTracksTextView = YES;
    [layoutManager ensureLayoutForTextContainer:textContainer];

    const NSRect usedRect = [layoutManager usedRectForTextContainer:textContainer];
    const CGFloat desiredHeight =
        MAX(contentSize.height,
            ceil(NSMaxY(usedRect) + textView_.textContainerInset.height * 2.0 + 4.0));
    textView_.frame = NSMakeRect(0.0, 0.0, contentSize.width, desiredHeight);

    if (pinnedToBottom) {
        NSClipView* clipView = scrollView_.contentView;
        NSPoint point = NSMakePoint(0.0, MAX(0.0, desiredHeight - contentSize.height));
        [clipView scrollToPoint:point];
        [scrollView_ reflectScrolledClipView:clipView];
    }
}

@end
