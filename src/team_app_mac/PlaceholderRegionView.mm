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
@property(nonatomic, strong) NSLayoutConstraint* contentTopWithDetailConstraint;
@property(nonatomic, strong) NSLayoutConstraint* contentTopWithoutDetailConstraint;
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
    self.translatesAutoresizingMaskIntoConstraints = NO;
    self.wantsLayer = YES;
    self.layer.backgroundColor = PanelBackgroundColor().CGColor;
    self.layer.borderColor = PanelBorderColor().CGColor;
    self.layer.borderWidth = 1.0;
    self.layer.cornerRadius = 10.0;
    self.layer.masksToBounds = YES;

    NSView* accentStrip = [[NSView alloc] initWithFrame:NSZeroRect];
    accentStrip.translatesAutoresizingMaskIntoConstraints = NO;
    accentStrip.wantsLayer = YES;
    accentStrip.layer.backgroundColor = AccentColor().CGColor;
    [self addSubview:accentStrip];

    _titleLabel = MakeLabel(_titleText, 13.0, HeaderColor(), NSFontWeightSemibold);
    [self addSubview:_titleLabel];

    _detailLabel = MakeLabel(_detailText ?: @"", 11.0, DetailColor(), NSFontWeightRegular);
    [self addSubview:_detailLabel];

    _contentView = [[NSView alloc] initWithFrame:NSZeroRect];
    _contentView.translatesAutoresizingMaskIntoConstraints = NO;
    _contentView.wantsLayer = YES;
    _contentView.layer.backgroundColor = InnerBackgroundColor().CGColor;
    _contentView.layer.borderColor = PanelBorderColor().CGColor;
    _contentView.layer.borderWidth = 1.0;
    _contentView.layer.cornerRadius = 8.0;
    [self addSubview:_contentView];

    _contentTopWithDetailConstraint =
        [_contentView.topAnchor constraintEqualToAnchor:_detailLabel.bottomAnchor constant:12.0];
    _contentTopWithoutDetailConstraint =
        [_contentView.topAnchor constraintEqualToAnchor:_titleLabel.bottomAnchor constant:12.0];

    [NSLayoutConstraint activateConstraints:@[
        [accentStrip.topAnchor constraintEqualToAnchor:self.topAnchor],
        [accentStrip.leadingAnchor constraintEqualToAnchor:self.leadingAnchor],
        [accentStrip.trailingAnchor constraintEqualToAnchor:self.trailingAnchor],
        [accentStrip.heightAnchor constraintEqualToConstant:2.0],

        [_titleLabel.topAnchor constraintEqualToAnchor:self.topAnchor constant:14.0],
        [_titleLabel.leadingAnchor constraintEqualToAnchor:self.leadingAnchor constant:16.0],
        [_titleLabel.trailingAnchor constraintLessThanOrEqualToAnchor:self.trailingAnchor constant:-16.0],

        [_detailLabel.topAnchor constraintEqualToAnchor:_titleLabel.bottomAnchor constant:4.0],
        [_detailLabel.leadingAnchor constraintEqualToAnchor:self.leadingAnchor constant:16.0],
        [_detailLabel.trailingAnchor constraintEqualToAnchor:self.trailingAnchor constant:-16.0],

        [_contentView.leadingAnchor constraintEqualToAnchor:self.leadingAnchor constant:16.0],
        [_contentView.trailingAnchor constraintEqualToAnchor:self.trailingAnchor constant:-16.0],
        [_contentView.bottomAnchor constraintEqualToAnchor:self.bottomAnchor constant:-16.0],
        [_contentView.heightAnchor constraintGreaterThanOrEqualToConstant:72.0],
    ]];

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
    if (self.detailVisible == hasDetail) {
        return;
    }
    self.detailVisible = hasDetail;
    self.detailLabel.hidden = !hasDetail;
    self.detailLabel.alphaValue = hasDetail ? 1.0 : 0.0;
    self.contentTopWithDetailConstraint.active = hasDetail;
    self.contentTopWithoutDetailConstraint.active = !hasDetail;
}

@end
