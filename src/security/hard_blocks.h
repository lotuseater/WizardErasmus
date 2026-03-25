#pragma once

#include <string>
#include <string_view>
#include <optional>

namespace wizard::security {

// Hard blocks are compiled into the binary and CANNOT be overridden by config.
// They protect the user from the AI accessing sensitive areas.
enum class BlockCategory {
    Mail,
    SocialMessages,
    Purchases,
    Passwords,
    None  // Not blocked
};

struct BlockResult {
    BlockCategory category;
    std::string reason;

    explicit operator bool() const { return category != BlockCategory::None; }
};

class HardBlocks {
public:
    // Check if a file path is hard-blocked
    BlockResult checkPath(std::string_view path) const;

    // Check if a window title is hard-blocked
    BlockResult checkWindowTitle(std::string_view title) const;

    // Check if a URL/domain is hard-blocked
    BlockResult checkUrl(std::string_view url) const;

    // Check if an environment variable name is hard-blocked
    BlockResult checkEnvVar(std::string_view var_name) const;

    // Check if a process name is hard-blocked
    BlockResult checkProcess(std::string_view process_name) const;

    static std::string_view categoryName(BlockCategory cat);
};

} // namespace wizard::security
