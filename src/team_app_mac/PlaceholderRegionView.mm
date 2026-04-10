#import "PlaceholderRegionView.h"

namespace {

NSColor* WizardRGB(CGFloat red, CGFloat green, CGFloat blue, CGFloat alpha = 1.0) {
    return [NSColor colorWithCalibratedRed:red / 255.0
                                     green:green / 255.0
                                      blue:blue / 255.0
                                     alpha:alpha];
}

NSTextField* MakeLabel(NSString* text, CGFloat fontSize, NSColor* color, NSFontWeight weight) {
    NSTextField* label = [NSTextField labelWithString:text ?: @""];
    label.translatesAutoresizingMaskIntoConstraints = NO;
    label.textColor = color;
    label.font = [NSFont systemFontOfSize:fontSize weight:weight];
    label.backgroundColor = [NSColor clearColor];
    label.lineBreakMode = NSLineBreakByWordWrapping;
    label.maximumNumberOfLines = 0;
    return label;
}

NSColor* PanelBackgroundColor() {
    return WizardRGB(10.0, 10.0, 14.0);
}

NSColor* PanelBorderColor() {
    return WizardRGB(76.0, 76.0, 76.0);
}

NSColor* AccentColor() {
    return WizardRGB(255.0, 253.0, 85.0);
}

NSColor* HeaderColor() {
    return WizardRGB(255.0, 0.0, 255.0);
}

NSColor* DetailColor() {
    return WizardRGB(150.0, 150.0, 118.0);
}

NSColor* InnerBackgroundColor() {
    return WizardRGB(18.0, 18.0, 18.0);
}

} // namespace

@interface PlaceholderRegionView ()

@property(nonatomic, strong, readwrite) NSTextField* titleLabel;
@property(nonatomic, strong, readwrite) NSTextField* detailLabel;
@property(nonatomic, strong, readwrite) NSView* contentView;
@property(nonatomic, strong) NSView* accentStrip;
@property(nonatomic, assign) BOOL detailVisible;

- (void)syncDetailVisibility;

@end

@implementation PlaceholderRegionView

- (instancetype)initWithTitle:(NSString*)title detailText:(nullable NSString*)detailText {
    self = [super initWithFrame:NSZeroRect];
    if (!self) {
        return nil;
    }

    _titleText = [title copy];
    _detailText = [detailText copy];
    self.wantsLayer = YES;
    self.layer.backgroundColor = PanelBackgroundColor().CGColor;
    self.layer.borderColor = PanelBorderColor().CGColor;
    self.layer.borderWidth = 1.0;
    self.layer.cornerRadius = 0.0;
    self.layer.masksToBounds = YES;

    _accentStrip = [[NSView alloc] initWithFrame:NSZeroRect];
    _accentStrip.wantsLayer = YES;
    _accentStrip.layer.backgroundColor = AccentColor().CGColor;
    [self addSubview:_accentStrip];

    _titleLabel = MakeLabel(_titleText, 14.0, HeaderColor(), NSFontWeightSemibold);
    _titleLabel.translatesAutoresizingMaskIntoConstraints = YES;
    [self addSubview:_titleLabel];

    _detailLabel = MakeLabel(_detailText ?: @"", 12.0, DetailColor(), NSFontWeightRegular);
    _detailLabel.translatesAutoresizingMaskIntoConstraints = YES;
    [self addSubview:_detailLabel];

    _contentView = [[NSView alloc] initWithFrame:NSZeroRect];
    _contentView.wantsLayer = YES;
    _contentView.layer.backgroundColor = InnerBackgroundColor().CGColor;
    _contentView.layer.borderColor = PanelBorderColor().CGColor;
    _contentView.layer.borderWidth = 1.0;
    _contentView.layer.cornerRadius = 0.0;
    [self addSubview:_contentView];

    [self syncDetailVisibility];
    return self;
}

- (BOOL)isFlipped {
    return YES;
}

- (void)setTitleText:(NSString*)titleText {
    _titleText = [titleText copy];
    self.titleLabel.stringValue = _titleText ?: @"";
}

- (void)setDetailText:(nullable NSString*)detailText {
    _detailText = [detailText copy];
    self.detailLabel.stringValue = _detailText ?: @"";
    [self syncDetailVisibility];
}

- (void)syncDetailVisibility {
    const BOOL hasDetail = self.detailText.length > 0;
    self.detailVisible = hasDetail;
    self.detailLabel.hidden = !hasDetail;
    self.detailLabel.alphaValue = hasDetail ? 1.0 : 0.0;
    [self setNeedsLayout:YES];
}

- (void)layout {
    [super layout];

    const CGFloat width = NSWidth(self.bounds);
    const CGFloat height = NSHeight(self.bounds);
    self.accentStrip.frame = NSMakeRect(0.0, 0.0, width, 3.0);

    const CGFloat horizontalInset = 16.0;
    self.titleLabel.frame = NSMakeRect(horizontalInset, 14.0, MAX(40.0, width - horizontalInset * 2.0), 20.0);

    CGFloat contentTop = 46.0;
    if (self.detailVisible) {
        NSSize detailSize = NSZeroSize;
        if (self.detailLabel.cell != nil) {
            detailSize = [self.detailLabel.cell cellSizeForBounds:NSMakeRect(0.0,
                                                                             0.0,
                                                                             MAX(40.0, width - horizontalInset * 2.0),
                                                                             CGFLOAT_MAX)];
        } else {
            detailSize = self.detailLabel.intrinsicContentSize;
        }
        const CGFloat detailHeight = MAX(18.0, ceil(detailSize.height));
        self.detailLabel.frame =
            NSMakeRect(horizontalInset, 38.0, MAX(40.0, width - horizontalInset * 2.0), detailHeight);
        contentTop = NSMaxY(self.detailLabel.frame) + 10.0;
    } else {
        self.detailLabel.frame = NSZeroRect;
    }

    const CGFloat bottomInset = 16.0;
    const CGFloat contentHeight = MAX(72.0, height - contentTop - bottomInset);
    self.contentView.frame = NSMakeRect(horizontalInset,
                                        contentTop,
                                        MAX(40.0, width - horizontalInset * 2.0),
                                        contentHeight);
}

@end
