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

        scrollView_ = [[NSScrollView alloc] initWithFrame:NSZeroRect];
        scrollView_.autoresizingMask = NSViewWidthSizable | NSViewHeightSizable;
        scrollView_.hasVerticalScroller = YES;
        scrollView_.hasHorizontalScroller = NO;
        scrollView_.borderType = NSNoBorder;
        scrollView_.drawsBackground = YES;
        scrollView_.backgroundColor = WizardColor(0.0, 8.0, 10.0);

        textView_ = [[NSTextView alloc] initWithFrame:NSZeroRect];
        textView_.editable = NO;
        textView_.selectable = YES;
        textView_.drawsBackground = YES;
        textView_.backgroundColor = WizardColor(0.0, 8.0, 10.0);
        textView_.textColor = WizardColor(0.0, 232.0, 232.0);
        textView_.font = [NSFont monospacedSystemFontOfSize:12.0 weight:NSFontWeightRegular];
        textView_.verticallyResizable = YES;
        textView_.horizontallyResizable = NO;
        textView_.insertionPointColor = WizardColor(255.0, 253.0, 85.0);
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
    NSString* nextBodyText = [bodyText copy];
    if (![bodyText_ isEqualToString:nextBodyText]) {
        [bodyText_ release];
        bodyText_ = nextBodyText;
        textView_.string = bodyText_ ?: @"";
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

    [[WizardColor(0.0, 0.0, 0.0) colorWithAlphaComponent:1.0] setFill];
    NSRectFill(dirtyRect);

    NSRect bounds = self.bounds;
    NSBezierPath* outer = [NSBezierPath bezierPathWithRect:NSInsetRect(bounds, 1.0, 1.0)];
    [WizardColor(0.0, 168.0, 180.0) setStroke];
    [outer setLineWidth:2.0];
    [outer stroke];

    NSRect inner = NSInsetRect(bounds, 10.0, 10.0);
    [[WizardColor(0.0, 8.0, 10.0) colorWithAlphaComponent:1.0] setFill];
    NSBezierPath* innerPath = [NSBezierPath bezierPathWithRect:inner];
    [innerPath fill];
    scrollView_.frame = NSInsetRect(inner, 8.0, 8.0);
}

@end
