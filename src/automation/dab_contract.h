#pragma once

#include <expected>
#include <string>
#include <string_view>

#include <nlohmann/json.hpp>

namespace wizard::automation {

using json = nlohmann::json;

// Parse stdout and enforce the minimum DAB response contract:
// - valid JSON object
// - string "status" field in {"ok","warning","error"}
// - for "error", return unexpected with the reported message
std::expected<json, std::string> parseAndValidateDabResponse(
    std::string_view output,
    std::string_view context);

} // namespace wizard::automation
