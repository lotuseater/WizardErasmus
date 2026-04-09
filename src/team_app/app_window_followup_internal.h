#pragma once

#include <string>
#include <string_view>

enum class ValidationVerdict {
    Unknown,
    Pass,
    PassWithNotes,
    Fail,
};

ValidationVerdict parseValidationVerdict(std::string text);
std::string parseValidationFollowUpTask(std::string_view response);
std::string ensureValidationFollowUpIndicator(std::string validation, std::string_view follow_up_task);
