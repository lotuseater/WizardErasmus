#include "automation/dab_contract.h"

#include <format>

namespace wizard::automation {

std::expected<json, std::string> parseAndValidateDabResponse(
    std::string_view output,
    std::string_view context) {

    if (output.empty()) {
        return std::unexpected(std::format(
            "{} returned empty output", context));
    }

    json payload;
    try {
        payload = json::parse(output);
    } catch (const json::exception& e) {
        return std::unexpected(std::format(
            "{} returned invalid JSON: {}", context, e.what()));
    }

    if (!payload.is_object()) {
        return std::unexpected(std::format(
            "{} returned non-object JSON payload", context));
    }

    if (!payload.contains("status") || !payload["status"].is_string()) {
        return std::unexpected(std::format(
            "{} payload missing string 'status' field", context));
    }

    const std::string status = payload["status"].get<std::string>();
    if (status != "ok" && status != "warning" && status != "error") {
        return std::unexpected(std::format(
            "{} payload has unsupported status '{}'", context, status));
    }

    if (status == "error") {
        const std::string msg = payload.value("msg", "Unknown DAB error");
        return std::unexpected(std::format("{} failed: {}", context, msg));
    }

    return payload;
}

} // namespace wizard::automation
