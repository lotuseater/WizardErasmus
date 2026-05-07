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
    std::istringstream in{ std::move(text) };
    std::string line;
    while (std::getline(in, line)) {
        const std::string trimmed = trimCopy(line);
        if (trimmed.empty()) {
            continue;
        }

        std::string key;
        std::string detail;
        size_t split = trimmed.find(':');
        if (split == std::string::npos) {
            split = trimmed.find('|');
        }
        if (split != std::string::npos) {
            key = toLowerCopy(trimCopy(trimmed.substr(0, split)));
            detail = toLowerCopy(trimCopy(trimmed.substr(split + 1)));
        } else {
            detail = toLowerCopy(trimCopy(trimmed));
        }

        if (!key.empty() && key != "verdict") {
            const std::string lower = toLowerCopy(trimmed);
            size_t verdict_pos = lower.find("verdict:");
            size_t marker_len = std::string("verdict:").size();
            if (verdict_pos == std::string::npos) {
                verdict_pos = lower.find("verdict|");
                marker_len = std::string("verdict|").size();
            }
            if (verdict_pos == std::string::npos) {
                continue;
            }
            key = "verdict";
            detail = toLowerCopy(trimCopy(trimmed.substr(verdict_pos + marker_len)));
        }
        while (!detail.empty() &&
               (detail.back() == '.' || detail.back() == ';' || detail.back() == ',')) {
            detail.pop_back();
        }

        if (detail == "pass with notes") {
            return ValidationVerdict::PassWithNotes;
        }
        if (detail == "fail") {
            return ValidationVerdict::Fail;
        }
        if (detail == "pass") {
            return ValidationVerdict::Pass;
        }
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
