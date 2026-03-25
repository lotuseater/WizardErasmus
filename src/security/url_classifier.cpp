#include "security/url_classifier.h"

#include <algorithm>

namespace wizard::security {

UrlCategory UrlClassifier::classify(std::string_view url) const {
    // URL classification is handled by HardBlocks (for blocked) and
    // Allowlist (for allowed). This class provides the extraction utility.
    // The Governor combines both checks.
    return UrlCategory::Unknown;
}

std::string UrlClassifier::extractDomain(std::string_view url) {
    // Strip protocol
    auto pos = url.find("://");
    if (pos != std::string_view::npos) {
        url = url.substr(pos + 3);
    }

    // Strip path
    pos = url.find('/');
    if (pos != std::string_view::npos) {
        url = url.substr(0, pos);
    }

    // Strip port
    pos = url.find(':');
    if (pos != std::string_view::npos) {
        url = url.substr(0, pos);
    }

    // Strip auth info
    pos = url.find('@');
    if (pos != std::string_view::npos) {
        url = url.substr(pos + 1);
    }

    return std::string(url);
}

} // namespace wizard::security
