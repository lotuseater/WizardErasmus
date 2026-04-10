#import "terminal_view_mac.h"

namespace {

NSColor* WizardColor(CGFloat red, CGFloat green, CGFloat blue) {
    return [NSColor colorWithCalibratedRed:red / 255.0
                                     green:green / 255.0
                                      blue:blue / 255.0
                                     alpha:1.0];
}

NSDictionary* TitleAttributes() {
    return @{
        NSFontAttributeName: [NSFont boldSystemFontOfSize:13.0],
        NSForegroundColorAttributeName: WizardColor(255.0, 253.0, 85.0)
    };
}

NSDictionary* BodyAttributes() {
    NSFont* font = [NSFont monospacedSystemFontOfSize:12.0 weight:NSFontWeightRegular];
    return @{
        NSFontAttributeName: font,
        NSForegroundColorAttributeName: WizardColor(0.0, 232.0, 232.0)
    };
}

} // namespace

@implementation WizardTeamTerminalView {
    NSString* titleText_;
    NSString* bodyText_;
}

- (instancetype)initWithFrame:(NSRect)frameRect {
    self = [super initWithFrame:frameRect];
    if (self) {
        titleText_ = [@"Terminal" copy];
        bodyText_ = [@"" copy];
        [self setWantsLayer:YES];
    }
    return self;
}

- (void)dealloc {
    [titleText_ release];
    [bodyText_ release];
    [super dealloc];
}

- (BOOL)isFlipped {
    return YES;
}

- (void)configureWithTitle:(NSString*)titleText bodyText:(NSString*)bodyText {
    [titleText_ release];
    [bodyText_ release];
    titleText_ = [titleText copy];
    bodyText_ = [bodyText copy];
    [self setNeedsDisplay:YES];
}

- (void)drawRect:(NSRect)dirtyRect {
    [super drawRect:dirtyRect];

    [[WizardColor(0.0, 0.0, 0.0) colorWithAlphaComponent:1.0] setFill];
    NSRectFill(dirtyRect);

    NSRect bounds = self.bounds;
    NSBezierPath* outer = [NSBezierPath bezierPathWithRoundedRect:NSInsetRect(bounds, 1.0, 1.0)
                                                          xRadius:10.0
                                                          yRadius:10.0];
    [WizardColor(0.0, 168.0, 180.0) setStroke];
    [outer setLineWidth:2.0];
    [outer stroke];

    NSRect inner = NSInsetRect(bounds, 10.0, 10.0);
    [[WizardColor(0.0, 8.0, 10.0) colorWithAlphaComponent:1.0] setFill];
    NSBezierPath* innerPath = [NSBezierPath bezierPathWithRoundedRect:inner xRadius:8.0 yRadius:8.0];
    [innerPath fill];

    [titleText_ drawAtPoint:NSMakePoint(NSMinX(inner) + 14.0, NSMinY(inner) + 12.0)
             withAttributes:TitleAttributes()];

    [[WizardColor(255.0, 224.0, 96.0) colorWithAlphaComponent:1.0] setFill];
    NSRectFill(NSMakeRect(NSMinX(inner) + 14.0, NSMinY(inner) + 34.0, NSWidth(inner) - 28.0, 1.0));

    NSRect bodyRect = NSMakeRect(NSMinX(inner) + 14.0,
                                 NSMinY(inner) + 44.0,
                                 NSWidth(inner) - 28.0,
                                 NSHeight(inner) - 58.0);
    [bodyText_ drawInRect:bodyRect withAttributes:BodyAttributes()];
}

@end
