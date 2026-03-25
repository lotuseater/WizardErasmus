#pragma once

#include <string>
#include <string_view>

namespace wizard::security {

enum class WindowCategory {
    IDE,
    Terminal,
    Browser,
    Blocked,
    Unknown
};

class WindowClassifier {
public:
    WindowCategory classify(std::string_view window_title) const;
    static std::string_view categoryName(WindowCategory cat);
};

} // namespace wizard::security
