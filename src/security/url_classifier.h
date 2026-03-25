#pragma once

#include <string>
#include <string_view>

namespace wizard::security {

enum class UrlCategory {
    Allowed,
    Blocked,
    Unknown  // Not on any list — requires user decision
};

class UrlClassifier {
public:
    UrlCategory classify(std::string_view url) const;

    // Extract domain from a URL
    static std::string extractDomain(std::string_view url);
};

} // namespace wizard::security
