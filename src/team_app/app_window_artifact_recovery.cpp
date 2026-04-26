#include "app_window.h"

#include "team_types.h"
#include "team_workflow_controller.h"
#include "team_workflow_state.h"

#include <algorithm>
#include <cctype>
#include <cstdlib>
#include <filesystem>
#include <fstream>
#include <optional>
#include <sstream>
#include <string>
#include <string_view>
#include <system_error>
#include <utility>
#include <vector>

using namespace team_app;

namespace {

using team_app::isPrimaryWorkerId;
using team_app::trimCopy;

unsigned long long envUnsignedLongLongOrDefaultLocal(const char* name,
                                                     unsigned long long fallback) {
    const char* raw = std::getenv(name);
    if (!raw || !*raw) {
        return fallback;
    }
    try {
        return std::stoull(raw);
    } catch (...) {
        return fallback;
    }
}

std::string utf8PathStringLocal(const std::filesystem::path& path) {
    const std::u8string value = path.u8string();
    return std::string(value.begin(), value.end());
}

std::string stripCommandTokenDecorationsLocal(std::string value) {
    value = trimCopy(std::move(value));
    while (!value.empty() &&
           (value.front() == '`' || value.front() == '\'' || value.front() == '"' ||
            value.front() == '<')) {
        value.erase(value.begin());
        value = trimCopy(std::move(value));
    }
    while (!value.empty() &&
           (value.back() == '`' || value.back() == '\'' || value.back() == '"' ||
            value.back() == '>' || value.back() == '.' || value.back() == ';' ||
            value.back() == ',')) {
        value.pop_back();
        value = trimCopy(std::move(value));
    }
    return value;
}

std::string extractCommandOptionValueLocal(const std::string& text, std::string_view option) {
    const std::string opt(option);
    const std::size_t pos = text.find(opt);
    if (pos == std::string::npos) {
        return {};
    }
    std::size_t i = pos + opt.size();
    while (i < text.size() && std::isspace(static_cast<unsigned char>(text[i])) != 0) {
        ++i;
    }
    if (i >= text.size()) {
        return {};
    }
    char quote = 0;
    if (text[i] == '"' || text[i] == '\'' || text[i] == '`') {
        quote = text[i++];
    }
    std::size_t end = i;
    while (end < text.size()) {
        const char ch = text[end];
        if (quote != 0) {
            if (ch == quote) {
                break;
            }
        } else if (std::isspace(static_cast<unsigned char>(ch)) != 0 ||
                   ch == '`' || ch == ';' || ch == ',') {
            break;
        }
        ++end;
    }
    return stripCommandTokenDecorationsLocal(text.substr(i, end - i));
}

std::optional<int> extractCommandOptionIntLocal(const std::string& text,
                                                std::string_view option) {
    const std::string value = extractCommandOptionValueLocal(text, option);
    if (value.empty()) {
        return std::nullopt;
    }
    try {
        return std::stoi(value);
    } catch (...) {
        return std::nullopt;
    }
}

std::optional<std::filesystem::path> extractWorkOnlyInPathLocal(const std::string& task) {
    constexpr std::string_view marker = "Work only in:";
    const std::size_t pos = task.find(marker);
    if (pos == std::string::npos) {
        return std::nullopt;
    }
    std::size_t begin = pos + marker.size();
    std::size_t end = task.find_first_of("\r\n", begin);
    std::string value = stripCommandTokenDecorationsLocal(
        task.substr(begin, end == std::string::npos ? std::string::npos : end - begin));
    if (value.empty()) {
        return std::nullopt;
    }
    return std::filesystem::u8path(value);
}

} // namespace

void AppWindow::recoverCompletedOperationalWorkersFromArtifacts() {
    if (wf_->phase != Phase::Execution || wf_->worker_subplan_states.empty()) {
        return;
    }

    const unsigned long long now = static_cast<unsigned long long>(GetTickCount64());
    const unsigned long long interval_ms = envUnsignedLongLongOrDefaultLocal(
        "WIZARD_TEAM_APP_ARTIFACT_RECOVERY_POLL_MS",
        5000ULL);
    if (last_artifact_recovery_tick_ != 0 &&
        now > last_artifact_recovery_tick_ &&
        now - last_artifact_recovery_tick_ < interval_ms) {
        return;
    }
    last_artifact_recovery_tick_ = now;

    const unsigned long long wait_threshold_ms = envUnsignedLongLongOrDefaultLocal(
        "WIZARD_TEAM_APP_ARTIFACT_RECOVERY_SERVER_WAIT_MS",
        60000ULL);

    std::vector<std::filesystem::path> candidate_dirs;
    if (auto work_only_in = extractWorkOnlyInPathLocal(wf_->current_task_utf8)) {
        candidate_dirs.push_back(*work_only_in);
    }
    if (!trimCopy(wf_->target_project_path).empty()) {
        candidate_dirs.push_back(std::filesystem::u8path(wf_->target_project_path));
    }
    std::error_code cwd_ec;
    candidate_dirs.push_back(std::filesystem::current_path(cwd_ec));

    for (const auto& [worker_id, subplan] : wf_->worker_subplan_states) {
        if (!isPrimaryWorkerId(worker_id) ||
            !subplan.execute_directly ||
            subplan.subworkers_launched ||
            subplan.synthesis_started ||
            wf_->worker_finished[worker_id] ||
            wf_->last_completed_response.contains(worker_id) ||
            wf_->completion_review_states.contains(worker_id)) {
            continue;
        }

        const auto snap = agentProcessSnapshot(worker_id);
        if (!snap.exists || !snap.awaiting_response || !snap.waiting_for_server_reply ||
            snap.server_wait_ms < wait_threshold_ms) {
            continue;
        }

        const std::string contract = subplan.assignment + "\n" + subplan.plan;
        const std::string output_value = extractCommandOptionValueLocal(contract, "--output");
        if (output_value.empty()) {
            continue;
        }
        const int expected_lines = std::max(
            1,
            extractCommandOptionIntLocal(contract, "--iterations").value_or(1));
        std::filesystem::path output_path = std::filesystem::u8path(output_value);
        if (output_path.is_relative()) {
            std::filesystem::path resolved;
            for (const auto& dir : candidate_dirs) {
                if (dir.empty()) {
                    continue;
                }
                std::error_code exists_ec;
                const std::filesystem::path candidate = dir / output_path;
                if (std::filesystem::exists(candidate, exists_ec) && !exists_ec) {
                    resolved = candidate;
                    break;
                }
            }
            if (resolved.empty()) {
                continue;
            }
            output_path = resolved;
        }

        std::ifstream input(output_path, std::ios::binary);
        if (!input) {
            continue;
        }
        std::string line;
        std::string last_line;
        int line_count = 0;
        while (std::getline(input, line)) {
            if (!line.empty() && line.back() == '\r') {
                line.pop_back();
            }
            last_line = line;
            ++line_count;
        }
        if (line_count < expected_lines || trimCopy(last_line).empty()) {
            continue;
        }

        std::error_code ec;
        const std::uintmax_t byte_size = std::filesystem::file_size(output_path, ec);
        const auto write_time = std::filesystem::last_write_time(output_path, ec);
        std::ostringstream summary;
        summary << "Recovered completed exact-command worker lane from the owned artifact after "
                << (snap.server_wait_ms / 1000ULL)
                << "s waiting for the Codex server reply.\n\n"
                << "`" << utf8PathStringLocal(output_path.filename()) << "`\n"
                << "- Line count: " << line_count << "\n"
                << "- Expected line count: " << expected_lines << "\n"
                << "- Last line: `" << last_line << "`\n";
        if (!ec) {
            summary << "- Byte size: " << byte_size << "\n"
                    << "- Last write tick: " << write_time.time_since_epoch().count() << "\n";
        }
        summary << "\nThe assigned command had already produced the required output file, so Team App used the artifact evidence instead of leaving the lane stuck in `working`.";

        (void)abortStalledAgent(worker_id, "completed artifact recovered while Codex reply was stalled");
        ctrl_.handleCompletedPrompt(
            worker_id,
            worker_id + "-task-artifact-recovery",
            summary.str());
        appendRunLogEvent("artifact_worker_recovered", worker_id);
    }
}
