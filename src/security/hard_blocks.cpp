#include "security/hard_blocks.h"

#include <algorithm>
#include <array>
#include <regex>

namespace wizard::security {

namespace {

// All patterns are case-insensitive. These are compiled into the binary.

// --- Mail ---
constexpr std::array kMailFileExtensions = {
    ".ost", ".pst", ".mbox", ".eml", ".emlx"
};

constexpr std::array kMailWindowPatterns = {
    "outlook", "thunderbird", "mail.app", "mailspring",
    "gmail", "yahoo mail", "protonmail", "tutanota"
};

constexpr std::array kMailDomains = {
    "mail.google.com", "gmail.com", "outlook.live.com", "outlook.office.com",
    "outlook.office365.com", "mail.yahoo.com", "protonmail.com", "proton.me",
    "tutanota.com", "zoho.com/mail", "mail.zoho.com",
    "thunderbird.net"
};

// --- Social Messages ---
constexpr std::array kSocialWindowPatterns = {
    "whatsapp", "telegram", "signal", "discord",
    "slack", "messenger", "viber", "skype",
    "wechat", "line", "kakaotalk"
};

constexpr std::array kSocialDomains = {
    "web.whatsapp.com", "web.telegram.org", "discord.com",
    "app.slack.com", "messenger.com", "www.facebook.com/messages",
    "instagram.com/direct", "twitter.com/messages", "x.com/messages"
};

// --- Purchases ---
constexpr std::array kPurchaseUrlPatterns = {
    "checkout", "cart", "payment", "billing",
    "order/confirm", "purchase", "pay.google.com",
    "paypal.com", "stripe.com/pay"
};

constexpr std::array kPurchaseDomains = {
    "pay.google.com", "paypal.com", "venmo.com",
    "checkout.stripe.com"
};

// --- Passwords ---
constexpr std::array kPasswordWindowPatterns = {
    "1password", "lastpass", "keepass", "bitwarden",
    "dashlane", "nordpass", "keeper", "roboform",
    "credential manager", "keychain access"
};

constexpr std::array kPasswordFilePatterns = {
    ".kdbx", ".kdb", "login data", "logins.json", "key3.db", "key4.db",
    "credentials", ".netrc", ".pgpass"
};

constexpr std::array kPasswordEnvPatterns = {
    "password", "passwd", "secret", "token", "api_key", "apikey",
    "private_key", "auth_token", "access_token", "refresh_token"
};

// Exception: we need to read ANTHROPIC_API_KEY ourselves
constexpr std::string_view kAllowedApiKeyEnv = "ANTHROPIC_API_KEY";

bool containsIgnoreCase(std::string_view haystack, std::string_view needle) {
    if (needle.size() > haystack.size()) return false;
    auto it = std::search(
        haystack.begin(), haystack.end(),
        needle.begin(), needle.end(),
        [](char a, char b) { return std::tolower(a) == std::tolower(b); }
    );
    return it != haystack.end();
}

bool endsWithIgnoreCase(std::string_view str, std::string_view suffix) {
    if (suffix.size() > str.size()) return false;
    auto str_end = str.substr(str.size() - suffix.size());
    return std::equal(str_end.begin(), str_end.end(), suffix.begin(),
                      [](char a, char b) { return std::tolower(a) == std::tolower(b); });
}

} // anonymous namespace

BlockResult HardBlocks::checkPath(std::string_view path) const {
    // Mail files
    for (auto ext : kMailFileExtensions) {
        if (endsWithIgnoreCase(path, ext)) {
            return {BlockCategory::Mail,
                    std::string("Access to mail file blocked: ") + std::string(ext)};
        }
    }

    // Password/credential files
    for (auto pat : kPasswordFilePatterns) {
        if (containsIgnoreCase(path, pat)) {
            return {BlockCategory::Passwords,
                    std::string("Access to credential file blocked: ") + std::string(pat)};
        }
    }

    return {BlockCategory::None, ""};
}

BlockResult HardBlocks::checkWindowTitle(std::string_view title) const {
    // Mail windows
    for (auto pat : kMailWindowPatterns) {
        if (containsIgnoreCase(title, pat)) {
            return {BlockCategory::Mail,
                    std::string("Interaction with mail application blocked: ") + std::string(pat)};
        }
    }

    // Social messaging windows
    for (auto pat : kSocialWindowPatterns) {
        if (containsIgnoreCase(title, pat)) {
            return {BlockCategory::SocialMessages,
                    std::string("Interaction with messaging app blocked: ") + std::string(pat)};
        }
    }

    // Password managers
    for (auto pat : kPasswordWindowPatterns) {
        if (containsIgnoreCase(title, pat)) {
            return {BlockCategory::Passwords,
                    std::string("Interaction with password manager blocked: ") + std::string(pat)};
        }
    }

    return {BlockCategory::None, ""};
}

BlockResult HardBlocks::checkUrl(std::string_view url) const {
    // Mail domains
    for (auto domain : kMailDomains) {
        if (containsIgnoreCase(url, domain)) {
            return {BlockCategory::Mail,
                    std::string("Access to mail URL blocked: ") + std::string(domain)};
        }
    }

    // Social messaging domains
    for (auto domain : kSocialDomains) {
        if (containsIgnoreCase(url, domain)) {
            return {BlockCategory::SocialMessages,
                    std::string("Access to social messaging URL blocked: ") + std::string(domain)};
        }
    }

    // Purchase-related URLs
    for (auto pat : kPurchaseUrlPatterns) {
        if (containsIgnoreCase(url, pat)) {
            return {BlockCategory::Purchases,
                    std::string("Access to purchase/payment URL blocked: ") + std::string(pat)};
        }
    }

    for (auto domain : kPurchaseDomains) {
        if (containsIgnoreCase(url, domain)) {
            return {BlockCategory::Purchases,
                    std::string("Access to payment domain blocked: ") + std::string(domain)};
        }
    }

    return {BlockCategory::None, ""};
}

BlockResult HardBlocks::checkEnvVar(std::string_view var_name) const {
    // Allow our own API key
    if (var_name == kAllowedApiKeyEnv) {
        return {BlockCategory::None, ""};
    }

    for (auto pat : kPasswordEnvPatterns) {
        if (containsIgnoreCase(var_name, pat)) {
            return {BlockCategory::Passwords,
                    std::string("Access to sensitive env var blocked: ") + std::string(pat)};
        }
    }

    return {BlockCategory::None, ""};
}

BlockResult HardBlocks::checkProcess(std::string_view process_name) const {
    // Block launching mail clients
    for (auto pat : kMailWindowPatterns) {
        if (containsIgnoreCase(process_name, pat)) {
            return {BlockCategory::Mail,
                    std::string("Launching mail application blocked: ") + std::string(pat)};
        }
    }

    // Block launching social messaging apps
    for (auto pat : kSocialWindowPatterns) {
        if (containsIgnoreCase(process_name, pat)) {
            return {BlockCategory::SocialMessages,
                    std::string("Launching messaging app blocked: ") + std::string(pat)};
        }
    }

    // Block launching password managers
    for (auto pat : kPasswordWindowPatterns) {
        if (containsIgnoreCase(process_name, pat)) {
            return {BlockCategory::Passwords,
                    std::string("Launching password manager blocked: ") + std::string(pat)};
        }
    }

    return {BlockCategory::None, ""};
}

std::string_view HardBlocks::categoryName(BlockCategory cat) {
    switch (cat) {
        case BlockCategory::Mail: return "MAIL_ACCESS_BLOCKED";
        case BlockCategory::SocialMessages: return "SOCIAL_MESSAGES_BLOCKED";
        case BlockCategory::Purchases: return "PURCHASE_BLOCKED";
        case BlockCategory::Passwords: return "PASSWORD_ACCESS_BLOCKED";
        case BlockCategory::None: return "NONE";
    }
    return "UNKNOWN";
}

} // namespace wizard::security
