#pragma once

#include "team_workflow_state.h"

#include <algorithm>
#include <cctype>
#include <cstdlib>
#include <filesystem>
#include <fstream>
#include <functional>
#include <optional>
#include <sstream>
#include <string>
#include <string_view>
#include <system_error>
#include <vector>

namespace team_app {

inline std::vector<std::string> activeWorkerIds(const TeamWorkflowState& state) {
    return workerIdsForCount(state.active_worker_count);
}

inline WorkerSubplanState::LaneStateSnapshot makeLaneStateSnapshot(
    const std::string& worker_id,
    const std::string& section,
    const std::vector<std::string>& dependencies) {
    WorkerSubplanState::LaneStateSnapshot snapshot;
    snapshot.context_contract = parseAgentContextContract(section);
    snapshot.goal = "Deliver " + worker_id + "'s assigned lane without broad re-discovery.";
    snapshot.owned_scope = trimCopy(snapshot.context_contract.context_area).empty()
        ? trimCopy(section)
        : trimCopy(snapshot.context_contract.context_area);
    snapshot.dependencies = dependencies;
    snapshot.verification_target =
        trimCopy(snapshot.context_contract.verification).empty()
            ? "Produce one concrete artifact for this lane and run the focused verification named in the contract."
            : trimCopy(snapshot.context_contract.verification);
    snapshot.strongest_evidence = "Erasmus assigned this scope in the approved team plan.";
    snapshot.open_blocker =
        dependencies.empty() ? std::string{} : "Wait for dependencies only if they block the owned lane.";
    snapshot.current_round = 1;
    snapshot.round_objective = "Bind scope and produce the first concrete artifact.";
    snapshot.convergence_status = "needs_rework";
    return snapshot;
}

inline unsigned long long envUnsignedLongLongOrDefault(const char* name,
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

inline double envDoubleOrDefault(const char* name, double fallback) {
    const char* raw = std::getenv(name);
    if (!raw || !*raw) {
        return fallback;
    }
    try {
        return std::stod(raw);
    } catch (...) {
        return fallback;
    }
}

inline bool isExactCommandOperationalTask(const TeamWorkflowState& state) {
    const std::string lower = toLowerCopy(state.current_task_utf8);
    return lower.find("operational coordination task") != std::string::npos ||
           lower.find("operational coordination only") != std::string::npos ||
           lower.find("do not inspect the repo") != std::string::npos ||
           lower.find("no repo exploration") != std::string::npos ||
           lower.find("exact launch commands") != std::string::npos ||
           lower.find("keep this exact mapping") != std::string::npos ||
           lower.find("worker-to-command mapping") != std::string::npos ||
           lower.find("helper script") != std::string::npos;
}

inline void updateWorkerLaneState(
    TeamWorkflowState& state,
    const std::string& worker_id,
    const std::function<void(WorkerSubplanState::LaneStateSnapshot&)>& mutate) {
    if (auto state_it = state.worker_subplan_states.find(worker_id);
        state_it != state.worker_subplan_states.end()) {
        mutate(state_it->second.lane_state);
    }
    for (auto& [_, workstream] : state.workstreams) {
        if (workstream.agent_id == worker_id) {
            mutate(workstream.lane_state);
            break;
        }
    }
}

inline std::string laneRoundObjectiveFor(int round) {
    if (round <= 1) {
        return "Bind scope and produce the first concrete artifact.";
    }
    if (round == 2) {
        return "Close the highest-risk review or execution gap.";
    }
    return "Verify, converge, and stop reopening broad discovery.";
}

inline bool subplanHasLaunchableStructure(const WorkerSubplanState& state) {
    if (state.execute_directly) {
        return !trimCopy(state.plan).empty();
    }
    if (state.planned_subworker_count <= 0) {
        return false;
    }
    for (int index = 1; index <= state.planned_subworker_count; ++index) {
        if (trimCopy(extractSubworkerSection(state.plan, index)).empty()) {
            return false;
        }
    }
    return true;
}

inline std::string withReviewRoundTag(const std::string& prefix, int round) {
    return prefix + "-round-" + std::to_string(std::max(1, round));
}

struct SharedFileProgressSnapshot {
    std::filesystem::path file_path;
    int non_empty_line_count = 0;
    std::string last_non_empty_line;
    std::vector<std::string> non_empty_lines;
};

inline std::string pathToUtf8(const std::filesystem::path& path) {
    const auto value = path.u8string();
    return std::string(value.begin(), value.end());
}

inline std::string stripCommandTokenDecorationsLocal(std::string value,
                                                     bool strip_sentence_period = true) {
    value = trimCopy(std::move(value));
    while (!value.empty() &&
           (value.front() == '`' || value.front() == '\'' || value.front() == '"' ||
            value.front() == '<')) {
        value.erase(value.begin());
        value = trimCopy(std::move(value));
    }
    while (!value.empty()) {
        const char tail = value.back();
        if (!(tail == '`' || tail == '\'' || tail == '"' || tail == '>' ||
              tail == ';' || tail == ',' || (strip_sentence_period && tail == '.'))) {
            break;
        }
        value.pop_back();
        value = trimCopy(std::move(value));
    }
    return value;
}

inline std::string extractCommandOptionValueLocal(const std::string& text,
                                                  std::string_view option) {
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

inline std::vector<std::string> extractCommandOptionValuesLocal(const std::string& text,
                                                                std::string_view option) {
    std::vector<std::string> values;
    const std::string opt(option);
    std::size_t search = 0;
    while (search < text.size()) {
        const std::size_t pos = text.find(opt, search);
        if (pos == std::string::npos) {
            break;
        }
        if (pos + opt.size() < text.size() &&
            std::isspace(static_cast<unsigned char>(text[pos + opt.size()])) == 0) {
            search = pos + opt.size();
            continue;
        }
        std::size_t i = pos + opt.size();
        while (i < text.size() && std::isspace(static_cast<unsigned char>(text[i])) != 0) {
            ++i;
        }
        if (i >= text.size()) {
            break;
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
        std::string value = stripCommandTokenDecorationsLocal(
            text.substr(i, end - i),
            false);
        if (!value.empty()) {
            values.push_back(value);
        }
        search = end + 1;
    }
    return values;
}

inline std::vector<std::string> extractHelperOutputLineValuesLocal(const std::string& text) {
    std::vector<std::string> values;
    std::istringstream input(text);
    std::string line;
    while (std::getline(input, line)) {
        if (!line.empty() && line.back() == '\r') {
            line.pop_back();
        }
        const std::string trimmed = trimCopy(line);
        const std::string lower = toLowerCopy(trimmed);
        if (!startsWith(lower, "line:")) {
            continue;
        }
        std::string value = trimCopy(trimmed.substr(std::string("line:").size()));
        if (!value.empty()) {
            values.push_back(value);
        }
    }
    return values;
}

inline std::optional<int> extractCommandOptionIntLocal(const std::string& text,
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

inline std::optional<std::filesystem::path> extractWorkOnlyInPathLocal(const std::string& task) {
    constexpr std::string_view marker = "Work only in:";
    const std::size_t pos = task.find(marker);
    if (pos == std::string::npos) {
        return std::nullopt;
    }
    const std::size_t begin = pos + marker.size();
    const std::size_t end = task.find_first_of("\r\n", begin);
    std::string value = stripCommandTokenDecorationsLocal(
        task.substr(begin, end == std::string::npos ? std::string::npos : end - begin));
    if (value.empty()) {
        return std::nullopt;
    }
    return std::filesystem::u8path(value);
}

inline std::string extractCreatedBacktickFilenameLocal(const std::string& task) {
    constexpr std::string_view marker = "Create `";
    const std::size_t pos = task.find(marker);
    if (pos == std::string::npos) {
        return {};
    }
    const std::size_t begin = pos + marker.size();
    const std::size_t end = task.find('`', begin);
    if (end == std::string::npos || end <= begin) {
        return {};
    }
    return task.substr(begin, end - begin);
}

inline std::optional<int> expectedSerialSharedFileLineCountForWorker(
    const std::string& worker_id) {
    const std::size_t dash = worker_id.find_last_of('-');
    if (dash == std::string::npos || dash + 1 >= worker_id.size()) {
        return std::nullopt;
    }
    try {
        const int expected_lines = std::stoi(worker_id.substr(dash + 1));
        return expected_lines > 0 ? std::optional<int>(expected_lines) : std::nullopt;
    } catch (...) {
        return std::nullopt;
    }
}

inline std::optional<int> parseMaxSerialLineNumberFromContractLocal(
    const std::string& contract) {
    int max_line_number = 0;
    std::size_t search = 0;
    while (search < contract.size()) {
        const std::size_t marker = contract.find("--line-number", search);
        if (marker == std::string::npos) {
            break;
        }
        std::size_t cursor = marker + std::string("--line-number").size();
        while (cursor < contract.size() &&
               std::isspace(static_cast<unsigned char>(contract[cursor])) != 0) {
            ++cursor;
        }
        const std::size_t begin = cursor;
        while (cursor < contract.size() &&
               std::isdigit(static_cast<unsigned char>(contract[cursor])) != 0) {
            ++cursor;
        }
        if (cursor > begin) {
            try {
                max_line_number = std::max(max_line_number, std::stoi(contract.substr(begin, cursor - begin)));
            } catch (...) {
            }
        }
        search = cursor;
    }
    return max_line_number > 0 ? std::optional<int>(max_line_number) : std::nullopt;
}

inline std::optional<int> expectedSerialSharedFileLineCountForWorker(
    const TeamWorkflowState& state,
    const std::string& worker_id) {
    auto assignment_it = state.worker_subplan_states.find(worker_id);
    if (assignment_it != state.worker_subplan_states.end()) {
        const std::string contract = assignment_it->second.assignment + "\n" + assignment_it->second.plan;
        if (auto parsed = parseMaxSerialLineNumberFromContractLocal(contract)) {
            return parsed;
        }
    }
    return expectedSerialSharedFileLineCountForWorker(worker_id);
}

inline bool looksLikeSharedFileNameLocal(const std::string& value) {
    const std::string lower = toLowerCopy(trimCopy(value));
    return lower.ends_with(".txt") || lower.ends_with(".md") ||
           lower.find('\\') != std::string::npos ||
           lower.find('/') != std::string::npos;
}

inline std::vector<std::string> quotedSegmentsAfterLocal(
    const std::string& text,
    std::size_t begin) {
    std::vector<std::string> segments;
    for (std::size_t i = begin; i < text.size(); ++i) {
        const char quote = text[i];
        if (quote != '"' && quote != '\'' && quote != '`') {
            continue;
        }
        const std::size_t end = text.find(quote, i + 1);
        if (end == std::string::npos) {
            break;
        }
        std::string segment = trimCopy(text.substr(i + 1, end - i - 1));
        if (!segment.empty()) {
            segments.push_back(segment);
        }
        i = end;
    }
    return segments;
}

inline std::optional<std::string> expectedSerialSharedFileLineForWorker(
    const TeamWorkflowState& state,
    const std::string& worker_id) {
    const auto expected_lines = expectedSerialSharedFileLineCountForWorker(state, worker_id);
    if (!expected_lines) {
        return std::nullopt;
    }
    auto assignment_it = state.worker_subplan_states.find(worker_id);
    if (assignment_it == state.worker_subplan_states.end()) {
        return std::nullopt;
    }
    const std::string contract =
        assignment_it->second.assignment + "\n" + assignment_it->second.plan;
    const std::string lower = toLowerCopy(contract);
    const std::string marker = "line " + std::to_string(*expected_lines);

    std::size_t search = 0;
    while (search < lower.size()) {
        const std::size_t marker_pos = lower.find(marker, search);
        if (marker_pos == std::string::npos) {
            break;
        }
        const std::size_t next_line_marker = lower.find("line ", marker_pos + marker.size());
        const std::size_t section_end =
            next_line_marker == std::string::npos ? lower.size() : next_line_marker;
        const std::string section = contract.substr(marker_pos, section_end - marker_pos);
        const std::string section_lower = lower.substr(marker_pos, section_end - marker_pos);

        std::size_t quoted_begin = 0;
        const std::size_t colon = section_lower.find(':');
        if (colon != std::string::npos) {
            quoted_begin = colon + 1;
        }

        for (const auto& segment : quotedSegmentsAfterLocal(section, quoted_begin)) {
            if (!looksLikeSharedFileNameLocal(segment)) {
                return trimCopy(segment);
            }
        }
        search = marker_pos + marker.size();
    }
    return std::nullopt;
}

inline std::optional<SharedFileProgressSnapshot> readSerialSharedFileProgressSnapshot(
    const TeamWorkflowState& state) {
    const std::string file_name = extractCreatedBacktickFilenameLocal(state.current_task_utf8);
    if (file_name.empty()) {
        return std::nullopt;
    }

    std::vector<std::filesystem::path> candidate_dirs;
    if (auto work_only_in = extractWorkOnlyInPathLocal(state.current_task_utf8)) {
        candidate_dirs.push_back(*work_only_in);
    }
    if (!trimCopy(state.target_project_path).empty()) {
        candidate_dirs.push_back(std::filesystem::u8path(state.target_project_path));
    }
    std::error_code cwd_ec;
    candidate_dirs.push_back(std::filesystem::current_path(cwd_ec));

    std::filesystem::path file_path = std::filesystem::u8path(file_name);
    if (file_path.is_relative()) {
        std::filesystem::path resolved;
        for (const auto& dir : candidate_dirs) {
            if (dir.empty()) {
                continue;
            }
            std::error_code exists_ec;
            const std::filesystem::path candidate = dir / file_path;
            if (std::filesystem::exists(candidate, exists_ec) && !exists_ec) {
                resolved = candidate;
                break;
            }
        }
        if (resolved.empty()) {
            return std::nullopt;
        }
        file_path = resolved;
    }

    std::ifstream input(file_path, std::ios::binary);
    if (!input) {
        return std::nullopt;
    }

    SharedFileProgressSnapshot snapshot;
    snapshot.file_path = file_path;
    std::string line;
    while (std::getline(input, line)) {
        if (!line.empty() && line.back() == '\r') {
            line.pop_back();
        }
        if (trimCopy(line).empty()) {
            continue;
        }
        snapshot.last_non_empty_line = line;
        snapshot.non_empty_lines.push_back(line);
        ++snapshot.non_empty_line_count;
    }
    return snapshot;
}

inline bool isExplicitSerialSharedFileContributionTask(const TeamWorkflowState& state) {
    const std::string lower = toLowerCopy(state.current_task_utf8);
    int marker_hits = 0;
    static const std::vector<std::string> kSerialContributionMarkers = {
        "contributes exactly one line in turn",
        "appends line 2",
        "appends line 3",
        "appends line 4",
        "appends line 5",
        "exactly five non-empty lines total",
        "exactly fifteen non-empty lines total",
        "three rounds where workers 1-5 each contribute one line in turn",
        "each worker writes exactly three assigned lines",
        "turn-taking structure",
        "resolves the dialog cleanly",
    };
    for (const auto& marker : kSerialContributionMarkers) {
        if (lower.find(marker) != std::string::npos) {
            ++marker_hits;
        }
    }
    return marker_hits >= 2;
}

inline std::optional<std::string> buildRecoveredWorkerResultFromArtifact(
    const TeamWorkflowState& state,
    const std::string& worker_id,
    const WorkerSubplanState& subplan,
    unsigned long long server_wait_ms,
    const std::string& evidence_text = {}) {
    const std::string contract = subplan.assignment + "\n" + subplan.plan;
    const std::string output_value = extractCommandOptionValueLocal(contract, "--output");
    const std::string shared_file_value = extractCommandOptionValueLocal(contract, "--file");
    std::vector<std::string> expected_shared_lines =
        extractCommandOptionValuesLocal(contract, "--line");
    std::erase_if(expected_shared_lines, [](const std::string& value) {
        const std::string lower = toLowerCopy(value);
        return value.find('<') != std::string::npos ||
               value.find('>') != std::string::npos ||
               lower.find("invented ") != std::string::npos ||
               lower.find("original ") != std::string::npos;
    });
    if (expected_shared_lines.empty() && !evidence_text.empty()) {
        expected_shared_lines = extractCommandOptionValuesLocal(evidence_text, "--line");
    }
    std::erase_if(expected_shared_lines, [](const std::string& value) {
        const std::string lower = toLowerCopy(value);
        return value.find('<') != std::string::npos ||
               value.find('>') != std::string::npos ||
               lower.find("invented ") != std::string::npos ||
               lower.find("original ") != std::string::npos;
    });
    if (expected_shared_lines.empty() && !evidence_text.empty()) {
        expected_shared_lines = extractHelperOutputLineValuesLocal(evidence_text);
    }
    if (output_value.empty()) {
        if (shared_file_value.empty() || expected_shared_lines.empty()) {
            return std::nullopt;
        }

        std::vector<std::filesystem::path> candidate_dirs;
        if (auto work_only_in = extractWorkOnlyInPathLocal(state.current_task_utf8)) {
            candidate_dirs.push_back(*work_only_in);
        }
        if (!trimCopy(state.target_project_path).empty()) {
            candidate_dirs.push_back(std::filesystem::u8path(state.target_project_path));
        }
        std::error_code cwd_ec;
        candidate_dirs.push_back(std::filesystem::current_path(cwd_ec));

        std::filesystem::path output_path = std::filesystem::u8path(shared_file_value);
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
                return std::nullopt;
            }
            output_path = resolved;
        }

        std::ifstream input(output_path, std::ios::binary);
        if (!input) {
            return std::nullopt;
        }
        std::vector<std::string> lines;
        std::string raw_line;
        while (std::getline(input, raw_line)) {
            if (!raw_line.empty() && raw_line.back() == '\r') {
                raw_line.pop_back();
            }
            if (!trimCopy(raw_line).empty()) {
                lines.push_back(raw_line);
            }
        }
        for (const auto& expected_line : expected_shared_lines) {
            bool found = false;
            for (const auto& line : lines) {
                if (trimCopy(line) == trimCopy(expected_line)) {
                    found = true;
                    break;
                }
            }
            if (!found) {
                return std::nullopt;
            }
        }

        std::ostringstream summary;
        summary << "Recovered completed exact-command shared-file worker lane from the owned artifact.\n\n"
                << "`" << pathToUtf8(output_path.filename()) << "`\n"
                << "- Worker: " << worker_id << "\n"
                << "- Non-empty line count: " << lines.size() << "\n"
                << "- Expected owned lines: " << expected_shared_lines.size() << "\n";
        for (const auto& expected_line : expected_shared_lines) {
            summary << "- Owned line present: `" << expected_line << "`\n";
        }
        summary << "\nThe assigned command had already produced every owned story line, so Team App used the artifact evidence instead of leaving the lane in review.";
        return summary.str();
    }
    const int expected_lines = std::max(
        1,
        extractCommandOptionIntLocal(contract, "--iterations").value_or(1));

    std::vector<std::filesystem::path> candidate_dirs;
    if (auto work_only_in = extractWorkOnlyInPathLocal(state.current_task_utf8)) {
        candidate_dirs.push_back(*work_only_in);
    }
    if (!trimCopy(state.target_project_path).empty()) {
        candidate_dirs.push_back(std::filesystem::u8path(state.target_project_path));
    }
    std::error_code cwd_ec;
    candidate_dirs.push_back(std::filesystem::current_path(cwd_ec));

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
            return std::nullopt;
        }
        output_path = resolved;
    }

    std::ifstream input(output_path, std::ios::binary);
    if (!input) {
        return std::nullopt;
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
        return std::nullopt;
    }

    std::error_code ec;
    const std::uintmax_t byte_size = std::filesystem::file_size(output_path, ec);
    const auto write_time = std::filesystem::last_write_time(output_path, ec);

    std::ostringstream summary;
    summary << "Recovered completed exact-command worker lane from the owned artifact after "
            << (server_wait_ms / 1000ULL)
            << "s waiting for the Codex server reply.\n\n"
            << "`" << pathToUtf8(output_path.filename()) << "`\n"
            << "- Worker: " << worker_id << "\n"
            << "- Line count: " << line_count << "\n"
            << "- Expected line count: " << expected_lines << "\n"
            << "- Last line: `" << last_line << "`\n";
    if (!ec) {
        summary << "- Byte size: " << byte_size << "\n"
                << "- Last write tick: " << write_time.time_since_epoch().count() << "\n";
    }
    summary << "\nThe assigned command had already produced the required output file, so Team App used the artifact evidence instead of leaving the lane stuck in `working`.";
    return summary.str();
}

inline std::optional<std::string> buildRecoveredSharedFileContributionResultFromArtifact(
    const TeamWorkflowState& state,
    const std::string& worker_id) {
    if (!isExplicitSerialSharedFileContributionTask(state)) {
        return std::nullopt;
    }
    const auto expected_lines = expectedSerialSharedFileLineCountForWorker(state, worker_id);
    if (!expected_lines) {
        return std::nullopt;
    }
    auto snapshot = readSerialSharedFileProgressSnapshot(state);
    if (!snapshot || snapshot->non_empty_line_count < *expected_lines ||
        trimCopy(snapshot->last_non_empty_line).empty()) {
        return std::nullopt;
    }
    if (const auto expected_line =
            expectedSerialSharedFileLineForWorker(state, worker_id)) {
        if (snapshot->non_empty_lines.size() < static_cast<std::size_t>(*expected_lines) ||
            trimCopy(snapshot->non_empty_lines[*expected_lines - 1]) != trimCopy(*expected_line)) {
            return std::nullopt;
        }
    }

    std::ostringstream summary;
    summary << "Recovered completed serial shared-file contribution from the owned artifact.\n\n"
            << "`" << pathToUtf8(snapshot->file_path.filename()) << "`\n"
            << "- Worker: " << worker_id << "\n"
            << "- Non-empty line count: " << snapshot->non_empty_line_count << "\n"
            << "- Expected line count after this lane: " << *expected_lines << "\n"
            << "- Last line: `" << snapshot->last_non_empty_line << "`\n\n"
            << "The shared file reflects the exact progress this lane owns, so Team App accepted the contribution without adding another blocking per-line review turn.";
    return summary.str();
}

}  // namespace team_app
