#include "app_window_followup_internal.h"
#include "team_types.h"

#include <cctype>
#include <sstream>
#include <string_view>

namespace {

using team_app::trimCopy;
using team_app::toLowerCopy;

bool hasValidationFollowUpDirective(std::string_view response) {
    std::istringstream in{ std::string(response) };
    std::string line;
    while (std::getline(in, line)) {
        std::string trimmed = trimCopy(line);
        if (trimmed.empty()) {
            continue;
        }

        size_t split = trimmed.find(':');
        if (split == std::string::npos) {
            split = trimmed.find('|');
        }
        if (split == std::string::npos) {
            continue;
        }

        std::string key = toLowerCopy(trimCopy(trimmed.substr(0, split)));
        if (key == "follow_up" || key == "follow up" || key == "follow-up") {
            return true;
        }
    }
    return false;
}

}  // namespace

ValidationVerdict parseValidationVerdict(std::string text) {
    text = toLowerCopy(std::move(text));
    if (text.find("verdict: pass with notes") != std::string::npos) {
        return ValidationVerdict::PassWithNotes;
    }
    if (text.find("verdict: fail") != std::string::npos) {
        return ValidationVerdict::Fail;
    }
    if (text.find("verdict: pass") != std::string::npos) {
        return ValidationVerdict::Pass;
    }
    auto has_word = [&](const std::string& word) {
        size_t pos = 0;
        while ((pos = text.find(word, pos)) != std::string::npos) {
            bool left_ok = (pos == 0) || !std::isalnum(static_cast<unsigned char>(text[pos - 1]));
            size_t end = pos + word.size();
            bool right_ok = (end >= text.size()) || !std::isalnum(static_cast<unsigned char>(text[end]));
            if (left_ok && right_ok) {
                return true;
            }
            pos = end;
        }
        return false;
    };
    if (has_word("passed") || has_word("pass") || has_word("approved") || has_word("validated")) {
        return ValidationVerdict::Pass;
    }
    if (has_word("fail") || has_word("failed") || has_word("rejected")) {
        return ValidationVerdict::Fail;
    }
    return ValidationVerdict::Unknown;
}

std::string parseValidationFollowUpTask(std::string_view response) {
    std::istringstream in{ std::string(response) };
    std::string line;
    while (std::getline(in, line)) {
        std::string trimmed = trimCopy(line);
        if (trimmed.empty()) {
            continue;
        }

        size_t split = trimmed.find(':');
        if (split == std::string::npos) {
            split = trimmed.find('|');
        }
        if (split == std::string::npos) {
            continue;
        }

        std::string key = toLowerCopy(trimCopy(trimmed.substr(0, split)));
        if (key != "follow_up" && key != "follow up" && key != "follow-up") {
            continue;
        }

        std::string detail = trimCopy(trimmed.substr(split + 1));
        std::string lower_detail = toLowerCopy(detail);
        if (detail.empty() || lower_detail == "none" || lower_detail == "n/a" || lower_detail == "no") {
            return {};
        }
        return detail;
    }
    return {};
}

std::string ensureValidationFollowUpIndicator(std::string validation, std::string_view follow_up_task) {
    if (hasValidationFollowUpDirective(validation)) {
        return validation;
    }

    std::string normalized = trimCopy(std::move(validation));
    if (!normalized.empty()) {
        normalized += "\n";
    }

    std::string detail = trimCopy(std::string(follow_up_task));
    if (detail.empty()) {
        detail = "NONE";
    }
    normalized += "FOLLOW_UP: " + detail;
    return normalized;
}
