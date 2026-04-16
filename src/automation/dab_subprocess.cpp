#include "automation/dab_subprocess.h"
#include "automation/dab_contract.h"
#include "tools/subprocess_runner.h"

#include <spdlog/spdlog.h>
#include <algorithm>
#include <format>
#include <vector>

namespace wizard::automation {

namespace {

std::expected<int, std::string> singleWindowMatch(
    const json& result,
    std::string_view title) {

    auto extract_hwnd = [](const json& entry) -> int {
        if (entry.contains("hwnd") && entry["hwnd"].is_number_integer()) {
            return entry["hwnd"].get<int>();
        }
        return 0;
    };

    if (result.contains("hwnd") && result["hwnd"].is_number_integer()) {
        return result["hwnd"].get<int>();
    }

    std::vector<json> matches;
    for (const char* key : {"matches", "windows"}) {
        if (!result.contains(key) || !result.at(key).is_array()) continue;
        for (const auto& entry : result.at(key)) {
            if (entry.is_object()) matches.push_back(entry);
        }
        if (!matches.empty()) break;
    }

    if (matches.empty()) {
        return std::unexpected(std::format("Window not found: {}", title));
    }
    if (matches.size() != 1) {
        return std::unexpected(
            std::format("Window title '{}' matched {} windows; use hwnd for a deterministic target",
                        title, matches.size()));
    }

    int hwnd = extract_hwnd(matches.front());
    if (hwnd == 0) {
        return std::unexpected(std::format(
            "Window title '{}' resolved to an invalid hwnd", title));
    }
    return hwnd;
}

} // anonymous namespace

DabSubprocess::DabSubprocess(std::string python_cmd,
                             std::filesystem::path dab_script)
    : python_cmd_(std::move(python_cmd))
    , dab_script_(std::move(dab_script)) {

    if (!std::filesystem::exists(dab_script_)) {
        spdlog::warn("DAB script not found: {}", dab_script_.string());
    }
}

std::expected<json, std::string> DabSubprocess::runDab(
    const std::vector<std::string>& args,
    int timeout_ms) const {

    std::vector<std::string> full_args;
    full_args.reserve(args.size() + 1);
    full_args.push_back(dab_script_.string());
    full_args.insert(full_args.end(), args.begin(), args.end());

    const int timeout_seconds = std::max(1, (timeout_ms + 999) / 1000);
    auto run = tools::runSubprocess(
        python_cmd_,
        full_args,
        {},
        timeout_seconds);
    if (!run) {
        return std::unexpected(std::format(
            "Failed to run DAB subprocess: {}", run.error()));
    }

    const auto& proc = *run;
    spdlog::debug("DAB command: {}", proc.command_line);

    if (proc.timed_out) {
        return std::unexpected(std::format(
            "DAB command timed out after {}ms", timeout_ms));
    }

    if (proc.exit_code != 0) {
        auto parsed = parseAndValidateDabResponse(proc.output, "DAB command");
        if (!parsed) {
            return std::unexpected(std::format(
                "DAB exited with code {} and invalid payload: {}",
                proc.exit_code, parsed.error()));
        }
        return std::unexpected(std::format(
            "DAB exited with code {}", proc.exit_code));
    }

    return parseAndValidateDabResponse(proc.output, "DAB command");
}

std::expected<int, std::string> DabSubprocess::resolveHwnd(
    const std::string& title, int hwnd) const {

    if (hwnd != 0) return hwnd;
    if (title.empty()) {
        return std::unexpected("Window title or hwnd is required");
    }

    auto result = runDab({"find_window", title});
    if (!result) return std::unexpected(result.error());

    return singleWindowMatch(*result, title);
}

std::expected<json, std::string> DabSubprocess::findWindow(
    const std::string& title_pattern) {
    return runDab({"find_window", title_pattern});
}

std::expected<json, std::string> DabSubprocess::listWindows() {
    return runDab({"list_windows"});
}

std::expected<bool, std::string> DabSubprocess::screenshot(
    const std::string& window_title, int hwnd_val, const std::string& output_path) {

    auto hwnd = resolveHwnd(window_title, hwnd_val);
    if (!hwnd) return std::unexpected(hwnd.error());

    auto result = runDab({"screenshot", std::to_string(*hwnd), output_path});
    if (!result) return std::unexpected(result.error());
    return true;
}

std::expected<bool, std::string> DabSubprocess::click(
    const std::string& window_title, int hwnd_val,
    int x, int y, bool background) {

    auto hwnd = resolveHwnd(window_title, hwnd_val);
    if (!hwnd) return std::unexpected(hwnd.error());

    std::string cmd = background ? "bg_click" : "click";
    auto result = runDab({cmd, std::to_string(*hwnd),
                          std::to_string(x), std::to_string(y)});
    if (!result) return std::unexpected(result.error());
    return true;
}

std::expected<bool, std::string> DabSubprocess::typeText(
    const std::string& window_title, int hwnd_val,
    const std::string& text) {

    auto hwnd = resolveHwnd(window_title, hwnd_val);
    if (!hwnd) return std::unexpected(hwnd.error());

    auto result = runDab({"type_text", std::to_string(*hwnd), text});
    if (!result) return std::unexpected(result.error());
    return true;
}

std::expected<json, std::string> DabSubprocess::getUiTree(
    const std::string& window_title, int hwnd_val, int max_depth) {

    auto hwnd = resolveHwnd(window_title, hwnd_val);
    if (!hwnd) return std::unexpected(hwnd.error());

    return runDab({"tree", std::to_string(*hwnd), std::to_string(max_depth)});
}

std::expected<bool, std::string> DabSubprocess::sendKeys(
    const std::string& window_title, int hwnd_val,
    const std::string& keys) {

    auto hwnd = resolveHwnd(window_title, hwnd_val);
    if (!hwnd) return std::unexpected(hwnd.error());

    auto result = runDab({"send_keys", std::to_string(*hwnd), keys});
    if (!result) return std::unexpected(result.error());
    return true;
}

std::expected<json, std::string> DabSubprocess::ocrWindow(
    int hwnd, int x, int y, int w, int h) {

    std::vector<std::string> args = {"ocr", std::to_string(hwnd)};
    if (w > 0 && h > 0) {
        args.push_back(std::to_string(x));
        args.push_back(std::to_string(y));
        args.push_back(std::to_string(w));
        args.push_back(std::to_string(h));
    }
    return runDab(args, 60000);
}

std::expected<json, std::string> DabSubprocess::runCommand(
    const std::string& command, const std::vector<std::string>& args) {

    std::vector<std::string> full_args = {command};
    full_args.insert(full_args.end(), args.begin(), args.end());
    return runDab(full_args);
}

} // namespace wizard::automation
