// Platform-neutral workflow controller — query functions and phase transitions.
// Delegates UI notifications to WorkflowDelegate.

#include "team_workflow_controller.h"
#include "team_workflow_delegate.h"
#include "managed_terminal_semantics.h"
#include "team_types.h"

#include "team_prompt_builder.h"

#include <algorithm>
#include <cstdlib>
#include <filesystem>
#include <fstream>
#include <functional>
#include <iomanip>
#include <optional>
#include <random>
#include <set>
#include <sstream>
#include <string_view>

using namespace team_app;

namespace {

bool isExplicitSerialSharedFileContributionTask(const TeamWorkflowState& state);
bool looksLikeOperationalInProgressReply(const std::string& response);
std::string withReviewRoundTag(const std::string& prefix, int round);

struct SharedFileProgressSnapshot {
    std::filesystem::path file_path;
    int non_empty_line_count = 0;
    std::string last_non_empty_line;
};

std::string trimMatchingQuotesLocal(std::string value) {
    value = trimCopy(std::move(value));
    if (value.size() >= 2) {
        const char first = value.front();
        const char last = value.back();
        const bool matching =
            (first == '"' && last == '"') ||
            (first == '\'' && last == '\'') ||
            (first == '`' && last == '`');
        if (matching) {
            value = trimCopy(value.substr(1, value.size() - 2));
        }
    }
    return value;
}

// State audit constants (Step 5e — moved from app_window.cpp).
constexpr unsigned long long kStateAuditIdleMs = 60000;
constexpr unsigned long long kStateAuditRuntimeMs = 180000;
constexpr unsigned long long kStateAuditServerWaitMs = 180000;
constexpr unsigned long long kStateAuditRecoveryCooldownMs = 30000;

// Supervisor directive constants (Step 5f — moved from app_window.cpp).
constexpr std::size_t kMeaningfulSupervisorProgressBytes = 200;

// Stall recovery constants (Step 5g — moved from app_window.cpp).
constexpr unsigned long long kStalledRunRecoveryIdleMs = 120000;
constexpr unsigned long long kStalledRunRecoveryRuntimeMs = 480000;
constexpr unsigned long long kSoftNudgeIdleMs = 60000;
constexpr unsigned long long kSoftNudgeRuntimeMs = 60000;
constexpr unsigned long long kServerWaitRecoveryMs = 1800000;
constexpr unsigned long long kLeaderServerWaitRecoveryMs = 600000;
constexpr unsigned long long kStalledRunRecoveryCooldownMs = 30000;
constexpr unsigned long long kArtifactRecoveryServerWaitMs = 60000;
constexpr int kMaxStallRecoveriesWithoutProgress = 1;
constexpr int kMaxSoftNudgesWithoutProgress = 1;
constexpr int kMaxSimplePlanReviewRounds = 1;

enum class StateAuditRuleId {
    VisibleStatusMismatch,
    StaleCompletionReview,
    MissingReviewerTurn,
    DuplicateRestoreLineage,
    SuspiciousWorkerCompletion,
};

struct StateAuditIssue {
    StateAuditRuleId id;
    std::string subject_id;
    std::string title;
    std::string detail;
};

std::string pathToUtf8(const std::filesystem::path& path) {
    const auto value = path.u8string();
    return std::string(value.begin(), value.end());
}

std::optional<int> parseLeadingInteger(std::string_view text) {
    std::size_t i = 0;
    while (i < text.size() && std::isspace(static_cast<unsigned char>(text[i])) != 0) {
        ++i;
    }
    std::size_t start = i;
    while (i < text.size() && std::isdigit(static_cast<unsigned char>(text[i])) != 0) {
        ++i;
    }
    if (i == start) {
        return std::nullopt;
    }
    try {
        return std::stoi(std::string(text.substr(start, i - start)));
    } catch (...) {
        return std::nullopt;
    }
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

std::string extractCommandOptionValueLocal(const std::string& text,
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
    const std::size_t begin = pos + marker.size();
    const std::size_t end = task.find_first_of("\r\n", begin);
    std::string value = stripCommandTokenDecorationsLocal(
        task.substr(begin, end == std::string::npos ? std::string::npos : end - begin));
    if (value.empty()) {
        return std::nullopt;
    }
    return std::filesystem::u8path(value);
}

std::string extractCreatedBacktickFilenameLocal(const std::string& task) {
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

std::optional<int> expectedSerialSharedFileLineCountForWorker(const std::string& worker_id) {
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

std::optional<SharedFileProgressSnapshot> readSerialSharedFileProgressSnapshot(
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
        ++snapshot.non_empty_line_count;
    }
    return snapshot;
}

std::optional<std::string> buildRecoveredWorkerResultFromArtifact(
    const TeamWorkflowState& state,
    const std::string& worker_id,
    const WorkerSubplanState& subplan,
    unsigned long long server_wait_ms) {
    const std::string contract = subplan.assignment + "\n" + subplan.plan;
    const std::string output_value = extractCommandOptionValueLocal(contract, "--output");
    if (output_value.empty()) {
        return std::nullopt;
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

std::optional<std::string> buildRecoveredSharedFileContributionResultFromArtifact(
    const TeamWorkflowState& state,
    const std::string& worker_id) {
    if (!isExplicitSerialSharedFileContributionTask(state)) {
        return std::nullopt;
    }
    const auto expected_lines = expectedSerialSharedFileLineCountForWorker(worker_id);
    if (!expected_lines) {
        return std::nullopt;
    }
    auto snapshot = readSerialSharedFileProgressSnapshot(state);
    if (!snapshot || snapshot->non_empty_line_count != *expected_lines ||
        trimCopy(snapshot->last_non_empty_line).empty()) {
        return std::nullopt;
    }
    auto assignment_it = state.worker_subplan_states.find(worker_id);
    std::string assignment = assignment_it == state.worker_subplan_states.end()
        ? std::string{}
        : assignment_it->second.assignment;
    auto quote_start = assignment.find('"');
    auto quote_end = quote_start == std::string::npos ? std::string::npos : assignment.find('"', quote_start + 1);
    if (quote_start != std::string::npos && quote_end != std::string::npos && quote_end > quote_start + 1) {
        const std::string expected_line = assignment.substr(quote_start + 1, quote_end - quote_start - 1);
        if (trimCopy(snapshot->last_non_empty_line) != trimCopy(expected_line)) {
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

struct StructuredSharedFileWorkerReply {
    std::string file_name;
    int non_empty_line_count = 0;
    std::string line_added;
};

std::optional<StructuredSharedFileWorkerReply> parseStructuredSharedFileWorkerReply(
    const std::string& response) {
    StructuredSharedFileWorkerReply parsed;
    bool saw_file = false;
    bool saw_count = false;
    bool saw_line = false;

    std::istringstream input(response);
    std::string raw_line;
    while (std::getline(input, raw_line)) {
        std::string line = raw_line;
        if (!line.empty() && line.back() == '\r') {
            line.pop_back();
        }
        if (startsWith(line, "FILE:")) {
            parsed.file_name = trimCopy(line.substr(5));
            saw_file = !parsed.file_name.empty();
            continue;
        }
        if (startsWith(line, "COUNT:")) {
            const std::string value = trimCopy(line.substr(6));
            try {
                parsed.non_empty_line_count = std::stoi(value);
                saw_count = true;
            } catch (...) {
                parsed.non_empty_line_count = 0;
            }
            continue;
        }
        if (startsWith(line, "LINE:")) {
            parsed.line_added = trimCopy(line.substr(5));
            saw_line = !parsed.line_added.empty();
            continue;
        }
    }

    if (!saw_file || !saw_count || !saw_line) {
        return std::nullopt;
    }
    return parsed;
}

std::optional<std::string> buildVerifiedSharedFileContributionResultFromStructuredReply(
    const TeamWorkflowState& state,
    const std::string& worker_id,
    const std::string& response) {
    if (!isExplicitSerialSharedFileContributionTask(state)) {
        return std::nullopt;
    }
    const auto expected_lines = expectedSerialSharedFileLineCountForWorker(worker_id);
    if (!expected_lines) {
        return std::nullopt;
    }
    const auto parsed = parseStructuredSharedFileWorkerReply(response);
    if (!parsed || parsed->non_empty_line_count != *expected_lines) {
        return std::nullopt;
    }
    const auto snapshot = readSerialSharedFileProgressSnapshot(state);
    if (!snapshot || snapshot->non_empty_line_count != *expected_lines) {
        return std::nullopt;
    }
    if (!trimCopy(parsed->file_name).empty() &&
        toLowerCopy(pathToUtf8(snapshot->file_path.filename())) !=
            toLowerCopy(trimCopy(parsed->file_name))) {
        return std::nullopt;
    }
    if (trimCopy(snapshot->last_non_empty_line) != trimCopy(parsed->line_added)) {
        return std::nullopt;
    }

    std::ostringstream summary;
    summary << "Verified completed serial shared-file contribution from the worker reply and owned artifact.\n\n"
            << "`" << pathToUtf8(snapshot->file_path.filename()) << "`\n"
            << "- Worker: " << worker_id << "\n"
            << "- Non-empty line count: " << snapshot->non_empty_line_count << "\n"
            << "- Expected line count after this lane: " << *expected_lines << "\n"
            << "- Last line: `" << snapshot->last_non_empty_line << "`\n\n"
            << "The worker reply matched the shared file exactly, so Team App accepted the contribution without a redundant per-line review turn.";
    return summary.str();
}

std::string buildSerialSharedFileNoProgressRetryPrompt(
    const TeamWorkflowState& state,
    const std::string& worker_id,
    const std::string& response) {
    const auto expected_lines = expectedSerialSharedFileLineCountForWorker(worker_id);
    const auto snapshot = readSerialSharedFileProgressSnapshot(state);
    const std::string file_name = extractCreatedBacktickFilenameLocal(state.current_task_utf8);

    std::ostringstream prompt;
    prompt << "Your previous reply did not complete your owned shared-file step yet.\n";
    if (expected_lines) {
        prompt << "This lane must leave `" << file_name << "` at exactly " << *expected_lines
               << " non-empty line";
        if (*expected_lines != 1) {
            prompt << "s";
        }
        prompt << " before you answer.\n";
    }
    if (snapshot) {
        prompt << "Current observed file state:\n"
               << "- File: `" << pathToUtf8(snapshot->file_path.filename()) << "`\n"
               << "- Non-empty line count: " << snapshot->non_empty_line_count << "\n";
        if (!trimCopy(snapshot->last_non_empty_line).empty()) {
            prompt << "- Last line now: `" << snapshot->last_non_empty_line << "`\n";
        }
    } else {
        prompt << "Current observed file state: the shared file does not exist yet.\n";
    }
    prompt << "\nDo the append/create step now, then verify the file state yourself.\n"
           << "Return exactly this format and nothing else:\n"
           << "FILE: " << file_name << "\n"
           << "COUNT: <current non-empty line count>\n"
           << "LINE: <exact line you added>\n"
           << "Do not describe an intention, do not summarize the team plan, and do not hand work back for review before the file advances.\n\n"
           << "Previous incomplete reply:\n" << response;
    return prompt.str();
}

inline std::string stateAuditRuleCode(StateAuditRuleId id) {
    switch (id) {
    case StateAuditRuleId::VisibleStatusMismatch:
        return "SA-STATUS-001";
    case StateAuditRuleId::StaleCompletionReview:
        return "SA-REVIEW-001";
    case StateAuditRuleId::MissingReviewerTurn:
        return "SA-REVIEW-002";
    case StateAuditRuleId::DuplicateRestoreLineage:
        return "SA-RESTORE-001";
    case StateAuditRuleId::SuspiciousWorkerCompletion:
        return "SA-COMPLETION-001";
    }
    return "SA-UNKNOWN";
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

inline bool looksLikeRecoverableCodexExecArgvBug(std::string_view detail) {
    return shouldAutoRetryRecoverableCliExecFailure(detail);
}

bool looksLikeTrivialOpeningResponse(const std::string& response) {
    const std::string lower = toLowerCopy(normalizeWhitespace(response));
    static const std::vector<std::string> kOpeningMarkers = {
        "starting ",
        "first, i need to",
        "first i need to",
        "i need to understand",
        "i will inspect",
        "i'll inspect",
        "i'm going to inspect",
        "understand the existing codebase",
        "understand the codebase structure",
        "before i make changes",
        "let me inspect",
    };
    for (const auto& marker : kOpeningMarkers) {
        if (lower.find(marker) != std::string::npos) {
            return true;
        }
    }
    return false;
}

bool looksLikeConcreteOperationalCompletion(const std::string& response) {
    const std::string lower = toLowerCopy(normalizeWhitespace(response));
    static const std::vector<std::string> kCompletionMarkers = {
        "completed",
        "finished",
        "verified",
        "confirmed",
        "sha256",
        "hash",
        "line count",
        "last line",
        "output",
        "file",
        "exists",
        "created",
        "wrote",
        "pass",
    };
    int marker_hits = 0;
    for (const auto& marker : kCompletionMarkers) {
        if (lower.find(marker) != std::string::npos) {
            ++marker_hits;
        }
    }
    return marker_hits >= 2;
}

bool isExactCommandOperationalTask(const TeamWorkflowState& state) {
    const std::string lower = toLowerCopy(state.current_task_utf8);
    return lower.find("operational coordination task") != std::string::npos ||
           lower.find("do not inspect the repo") != std::string::npos ||
           lower.find("exact launch commands") != std::string::npos ||
           lower.find("worker-to-command mapping") != std::string::npos ||
           lower.find("helper script") != std::string::npos;
}

bool isExplicitSerialSharedFileContributionTask(const TeamWorkflowState& state) {
    const std::string lower = toLowerCopy(state.current_task_utf8);
    int marker_hits = 0;
    static const std::vector<std::string> kSerialContributionMarkers = {
        "contributes exactly one line in turn",
        "appends line 2",
        "appends line 3",
        "appends line 4",
        "appends line 5",
        "exactly five non-empty lines total",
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

bool isLightweightCreativeTurnTakingTask(const TeamWorkflowState& state,
                                         const std::string& subject_id = {}) {
    std::string corpus = state.current_task_utf8 + "\n" + state.erasmus_plan;
    if (!subject_id.empty()) {
        if (auto it = state.worker_subplan_states.find(subject_id); it != state.worker_subplan_states.end()) {
            corpus += "\n" + it->second.assignment + "\n" + it->second.plan;
        }
    }
    const std::string lower = toLowerCopy(corpus);
    int marker_hits = 0;
    static const std::vector<std::string> kCreativeMarkers = {
        "different perspective",
        "different perspectives",
        "adds a line in text in turn",
        "write line 1 of the talk",
        "write line 2",
        "write line 3",
        "output: line",
        "perspective:",
        "surprising talk",
        "turn-taking contributions",
    };
    for (const auto& marker : kCreativeMarkers) {
        if (lower.find(marker) != std::string::npos) {
            ++marker_hits;
        }
    }
    return marker_hits >= 2 &&
           !isExactCommandOperationalTask(state) &&
           !isExplicitSerialSharedFileContributionTask(state);
}

std::optional<std::string> extractConcreteCreativeContribution(const std::string& response) {
    if (looksLikeOperationalInProgressReply(response) || looksLikeTrivialOpeningResponse(response)) {
        return std::nullopt;
    }
    std::istringstream stream(response);
    std::vector<std::string> lines;
    std::string line;
    while (std::getline(stream, line)) {
        line = trimCopy(line);
        if (!line.empty()) {
            lines.push_back(line);
        }
    }
    if (lines.empty()) {
        return std::nullopt;
    }

    auto looks_like_meta = [](const std::string& candidate) {
        const std::string lower = toLowerCopy(candidate);
        static const std::vector<std::string> kMetaPrefixes = {
            "i'm ", "i am ", "i’ll ", "i'll ", "assignment:", "output:", "perspective:",
            "dependencies:", "current ", "review ", "previous ", "[team app]", "worker ",
        };
        for (const auto& prefix : kMetaPrefixes) {
            if (startsWith(lower, prefix)) {
                return true;
            }
        }
        return lower.find("producing the single required artifact") != std::string::npos ||
               lower.find("staying inside the assigned lane") != std::string::npos ||
               lower.find("grounded in an everyday scene") != std::string::npos ||
               lower.find("i'm checking") != std::string::npos;
    };

    for (auto it = lines.rbegin(); it != lines.rend(); ++it) {
        std::string candidate = trimMatchingQuotesLocal(*it);
        if (candidate.size() < 16 || looks_like_meta(candidate)) {
            continue;
        }
        bool has_alpha = std::any_of(candidate.begin(), candidate.end(), [](unsigned char ch) {
            return std::isalpha(ch) != 0;
        });
        if (!has_alpha) {
            continue;
        }
        return candidate;
    }
    return std::nullopt;
}

std::string activeCompletionReviewerForSubject(const TeamWorkflowState& state,
                                               const std::string& subject_id) {
    auto it = state.completion_review_states.find(subject_id);
    if (it == state.completion_review_states.end()) {
        return {};
    }
    const CompletionReviewState& review = it->second;
    if (!review.primary_review_complete) {
        return review.primary_reviewer;
    }
    if (!review.primary_wants_revision &&
        !review.secondary_reviewer.empty() &&
        !review.secondary_review_complete) {
        return review.secondary_reviewer;
    }
    return {};
}

std::string activeCompletionReviewTagForSubject(const TeamWorkflowState& state,
                                                const std::string& subject_id) {
    auto it = state.completion_review_states.find(subject_id);
    if (it == state.completion_review_states.end()) {
        return {};
    }
    const std::string reviewer_id = activeCompletionReviewerForSubject(state, subject_id);
    if (reviewer_id.empty()) {
        return {};
    }
    const int round = std::max(1, it->second.active_review_round > 0
                                      ? it->second.active_review_round
                                      : it->second.review_round + 1);
    return withReviewRoundTag(subject_id + "-review-by-" + reviewer_id, round);
}

bool completionReviewHasEffectiveReviewerTurn(const TeamWorkflowState& state,
                                              const WorkflowDelegate* delegate,
                                              const std::string& subject_id) {
    if (!delegate) {
        return false;
    }
    const std::string reviewer_id = activeCompletionReviewerForSubject(state, subject_id);
    if (reviewer_id.empty()) {
        return false;
    }
    const std::string review_tag = activeCompletionReviewTagForSubject(state, subject_id);
    if (!review_tag.empty() && delegate->agentHasTagActiveOrQueued(reviewer_id, review_tag)) {
        return true;
    }
    return delegate->agentHasActiveOrPendingTurn(reviewer_id);
}

bool hasHexRun(const std::string& text, std::size_t min_run) {
    std::size_t run = 0;
    for (unsigned char ch : text) {
        if ((ch >= '0' && ch <= '9') ||
            (ch >= 'a' && ch <= 'f') ||
            (ch >= 'A' && ch <= 'F')) {
            ++run;
            if (run >= min_run) {
                return true;
            }
        } else {
            run = 0;
        }
    }
    return false;
}

bool containsNumberNearMarker(std::string_view haystack,
                              std::string_view marker,
                              std::size_t window_chars = 48) {
    const std::size_t pos = haystack.find(marker);
    if (pos == std::string_view::npos) {
        return false;
    }
    const std::size_t start = pos + marker.size();
    const std::size_t limit = std::min(haystack.size(), start + window_chars);
    for (std::size_t index = start; index < limit; ++index) {
        const unsigned char ch = static_cast<unsigned char>(haystack[index]);
        if (std::isdigit(ch)) {
            return true;
        }
    }
    return false;
}

bool looksLikeOperationalPlanRestatement(const std::string& response) {
    const std::string normalized = normalizeWhitespace(response);
    const std::string lower = toLowerCopy(normalized);
    int plan_markers = 0;
    static const std::vector<std::string> kPlanMarkers = {
        "worker_count:",
        "verification pass 1",
        "verification pass 2",
        "fenrus review",
        "decision: execute",
        "launch the five exact mapped commands",
        "launch workers 1-5",
        "run `python timed_writer.py",
        "each worker owns only",
        "after pass 2",
    };
    for (const auto& marker : kPlanMarkers) {
        if (lower.find(marker) != std::string::npos) {
            ++plan_markers;
        }
    }
    return plan_markers >= 2;
}

bool hasConcreteOperationalEvidence(const std::string& response) {
    const std::string normalized = normalizeWhitespace(response);
    const std::string lower = toLowerCopy(normalized);
    int evidence_hits = 0;
    if (containsNumberNearMarker(lower, "line count")) {
        ++evidence_hits;
    }
    if (containsNumberNearMarker(lower, "lines=") ||
        containsNumberNearMarker(lower, "iterations=")) {
        ++evidence_hits;
    }
    if (lower.find("last line:") != std::string::npos ||
        lower.find("last line =") != std::string::npos ||
        lower.find("last observed line") != std::string::npos) {
        ++evidence_hits;
    }
    if (lower.find("sha256:") != std::string::npos ||
        lower.find("sha256=") != std::string::npos ||
        lower.find("hash:") != std::string::npos ||
        lower.find("hash=") != std::string::npos ||
        hasHexRun(response, 16)) {
        ++evidence_hits;
    }
    if (lower.find("exists: true") != std::string::npos ||
        lower.find("exists = true") != std::string::npos ||
        lower.find("exists and changed") != std::string::npos ||
        lower.find("changed since") != std::string::npos ||
        lower.find("modified at") != std::string::npos ||
        lower.find("timestamp") != std::string::npos) {
        ++evidence_hits;
    }
    return evidence_hits >= 2;
}

bool looksLikeOperationalInProgressReply(const std::string& response) {
    const std::string lower = toLowerCopy(normalizeWhitespace(response));
    return lower.find("i'll run") != std::string::npos ||
           lower.find("i will run") != std::string::npos ||
           lower.find("i'll execute") != std::string::npos ||
           lower.find("i will execute") != std::string::npos ||
           lower.find("i'm doing") != std::string::npos ||
           lower.find("i am doing") != std::string::npos ||
           lower.find("doing the narrow file check") != std::string::npos ||
           lower.find("checking now") != std::string::npos ||
           lower.find("file check now") != std::string::npos ||
           lower.find("i'm checking") != std::string::npos ||
           lower.find("i am checking") != std::string::npos ||
           lower.find("inspect just `") != std::string::npos ||
           lower.find("then inspect") != std::string::npos;
}

bool exactOperationalResultNeedsRetry(const TeamWorkflowState& state,
                                      const std::string& response) {
    if (!isExactCommandOperationalTask(state) ||
        (hasConcreteOperationalEvidence(response) &&
         !looksLikeOperationalInProgressReply(response))) {
        return false;
    }
    const std::string lower = toLowerCopy(normalizeWhitespace(response));
    const bool concrete_failure =
        (lower.find("failed") != std::string::npos ||
         lower.find("missing") != std::string::npos ||
         lower.find("not found") != std::string::npos ||
         lower.find("error") != std::string::npos) &&
        lower.find("exit code 0") == std::string::npos &&
        lower.find("exit code: 0") == std::string::npos;
    if (concrete_failure) {
        return false;
    }
    return looksLikeOperationalPlanRestatement(response) ||
           looksLikeTrivialOpeningResponse(response) ||
           lower.find("i'll execute") != std::string::npos ||
           lower.find("i will execute") != std::string::npos ||
           lower.find("i'm reading") != std::string::npos ||
           lower.find("i am reading") != std::string::npos ||
           lower.find("i'm now reading") != std::string::npos ||
           lower.find("i am now reading") != std::string::npos ||
           lower.find("i'm collecting") != std::string::npos ||
           lower.find("i am collecting") != std::string::npos ||
           lower.find("now to capture") != std::string::npos ||
           looksLikeOperationalInProgressReply(response);
}

std::vector<std::string> activeWorkerIds(const TeamWorkflowState& state) {
    return workerIdsForCount(state.active_worker_count);
}

WorkerSubplanState::LaneStateSnapshot makeLaneStateSnapshot(const std::string& worker_id,
                                                            const std::string& section,
                                                            const std::vector<std::string>& dependencies) {
    WorkerSubplanState::LaneStateSnapshot snapshot;
    snapshot.goal = "Deliver " + worker_id + "'s assigned lane without broad re-discovery.";
    snapshot.owned_scope = trimCopy(section);
    snapshot.dependencies = dependencies;
    snapshot.verification_target =
        "Produce one concrete artifact for this lane and run the focused verification named in the contract.";
    snapshot.strongest_evidence = "Erasmus assigned this scope in the approved team plan.";
    snapshot.open_blocker = dependencies.empty() ? std::string{} : "Wait for dependencies only if they block the owned lane.";
    snapshot.current_round = 1;
    snapshot.round_objective = "Bind scope and produce the first concrete artifact.";
    snapshot.convergence_status = "needs_rework";
    return snapshot;
}

void updateWorkerLaneState(TeamWorkflowState& state,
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

std::string laneRoundObjectiveFor(int round) {
    if (round <= 1) {
        return "Bind scope and produce the first concrete artifact.";
    }
    if (round == 2) {
        return "Close the highest-risk review or execution gap.";
    }
    return "Verify, converge, and stop reopening broad discovery.";
}

struct PlanStructureDiagnostics {
    int declared_worker_count = 0;
    int materialized_worker_count = 0;
    std::vector<std::string> issues;
};

PlanStructureDiagnostics analyzePlanStructure(const std::string& plan) {
    PlanStructureDiagnostics diagnostics;
    diagnostics.declared_worker_count = parsePlannedWorkerCount(plan);
    if (diagnostics.declared_worker_count <= 0) {
        diagnostics.issues.push_back(
            "missing a launchable `WORKER_COUNT` line or usable worker sections");
        return diagnostics;
    }

    const std::vector<std::string> allowed_workers =
        workerIdsForCount(diagnostics.declared_worker_count);
    std::map<std::string, std::vector<std::string>> dependency_graph;
    std::set<std::string> present_workers;

    for (const auto& worker_id : allowed_workers) {
        const int index = std::max(
            1, std::atoi(worker_id.substr(std::string("worker-").size()).c_str()));
        const std::string section = extractWorkerSection(plan, index);
        if (trimCopy(section).empty()) {
            diagnostics.issues.push_back(
                worker_id + " is counted but has no extractable section");
            continue;
        }

        ++diagnostics.materialized_worker_count;
        present_workers.insert(worker_id);
        auto& deps = dependency_graph[worker_id];
        deps = parseDependencyTargets(section, allowed_workers);

        for (const auto& dep : deps) {
            if (dep == worker_id) {
                diagnostics.issues.push_back(worker_id + " depends on itself");
            }
        }

        const std::string raw_dependencies =
            trimCopy(parseTaggedDirectiveValue(section, "dependencies"));
        const std::string lower_dependencies = toLowerCopy(raw_dependencies);
        if (!raw_dependencies.empty() &&
            lower_dependencies != "none" &&
            lower_dependencies != "n/a" &&
            deps.empty()) {
            diagnostics.issues.push_back(
                worker_id + " names dependencies, but Team App could not map them to the declared worker lanes");
        }
    }

    if (diagnostics.materialized_worker_count != diagnostics.declared_worker_count) {
        diagnostics.issues.push_back(
            "declared worker count does not match the number of extractable worker sections");
    }

    enum class VisitState { NotVisited, Visiting, Visited };
    std::map<std::string, VisitState> visit_state;
    std::function<bool(const std::string&)> has_cycle = [&](const std::string& worker_id) {
        VisitState& state = visit_state[worker_id];
        if (state == VisitState::Visiting) {
            return true;
        }
        if (state == VisitState::Visited) {
            return false;
        }
        state = VisitState::Visiting;
        auto it = dependency_graph.find(worker_id);
        if (it != dependency_graph.end()) {
            for (const auto& dep : it->second) {
                if (!present_workers.contains(dep)) {
                    continue;
                }
                if (has_cycle(dep)) {
                    return true;
                }
            }
        }
        state = VisitState::Visited;
        return false;
    };

    for (const auto& worker_id : present_workers) {
        if (has_cycle(worker_id)) {
            diagnostics.issues.push_back(
                "worker dependencies contain a cycle, so at least one lane can never start");
            break;
        }
    }

    return diagnostics;
}

bool planHasLaunchableWorkerStructure(const std::string& plan, int worker_count) {
    if (worker_count <= 0) {
        return false;
    }
    for (int index = 1; index <= worker_count; ++index) {
        if (trimCopy(extractWorkerSection(plan, index)).empty()) {
            return false;
        }
    }
    return true;
}

bool subplanHasLaunchableStructure(const WorkerSubplanState& state) {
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

std::string withReviewRoundTag(const std::string& prefix, int round) {
    return prefix + "-round-" + std::to_string(std::max(1, round));
}

std::string buildStructuralPlanRepairPrompt(const TeamWorkflowState& state,
                                            const std::string& plan,
                                            const PlanStructureDiagnostics& diagnostics) {
    std::ostringstream prompt;
    prompt
        << "Team App could not schedule your plan yet because its worker structure is not safely launchable.\n\n"
        << "Fix these concrete structural issues before Fenrus reviews it:\n";
    for (const auto& issue : diagnostics.issues) {
        prompt << "- " << issue << "\n";
    }
    prompt
        << "\nReturn a corrected team plan with:\n"
        << "- exactly one line `WORKER_COUNT: <1-7>`\n"
        << "- that many extractable `Worker N` sections\n"
        << "- `Dependencies:` only when a lane truly waits on another lane; reference the upstream lane as `Worker-1` or `Worker 1`\n"
        << "- no self-dependencies and no dependency cycles\n\n"
        << "Do not continue broad repo exploration here. Rewrite the structure so Team App can launch it directly.\n\n"
        << buildOriginalTaskBlock(state)
        << "\n\nCurrent plan:\n" << plan;
    return prompt.str();
}

bool isNonBlockingLeaderSupervisionTag(const std::string& agent_id, const std::string& tag) {
    if (!isLeaderId(agent_id)) {
        return false;
    }
    return startsWith(tag, "oversight-") || startsWith(tag, "leader-note-");
}

std::string normalizedLifecycleStatus(std::string value) {
    return toLowerCopy(trimCopy(std::move(value)));
}

bool isPreExecutionLifecycleStatus(const std::string& value) {
    const std::string normalized = normalizedLifecycleStatus(value);
    return normalized == "ready" ||
           normalized == "planning" ||
           normalized == "blocked" ||
           normalized == "pending" ||
           normalized == "pending_review";
}

std::string workstreamLifecycleStatusForAgent(const TeamWorkflowState& state,
                                              const std::string& agent_id) {
    for (const auto& [workstream_id, workstream] : state.workstreams) {
        (void)workstream_id;
        if (workstream.agent_id == agent_id) {
            return workstream.meta.status;
        }
    }
    return {};
}

std::string taskLifecycleStatusForAgent(const TeamWorkflowState& state,
                                        const std::string& agent_id) {
    for (const auto& [task_id, task] : state.task_nodes) {
        (void)task_id;
        if (task.agent_id == agent_id) {
            return task.meta.status;
        }
    }
    return {};
}

bool completedResultIsReviewable(const TeamWorkflowState& state,
                                 const std::string& subject_id) {
    if (!state.last_completed_response.contains(subject_id)) {
        return false;
    }
    if (!isPrimaryWorkerId(subject_id) && !isSubworkerId(subject_id)) {
        return false;
    }

    const std::string workstream_status = workstreamLifecycleStatusForAgent(state, subject_id);
    const std::string task_status = taskLifecycleStatusForAgent(state, subject_id);

    if (isPrimaryWorkerId(subject_id)) {
        const bool has_lifecycle_status = !workstream_status.empty() || !task_status.empty();
        auto subplan_it = state.worker_subplan_states.find(subject_id);
        if (subplan_it != state.worker_subplan_states.end() &&
            has_lifecycle_status &&
            !subplan_it->second.execute_directly &&
            !subplan_it->second.subworkers_launched) {
            return false;
        }
        if (!workstream_status.empty() && isPreExecutionLifecycleStatus(workstream_status)) {
            return false;
        }
        if (!task_status.empty() && isPreExecutionLifecycleStatus(task_status)) {
            return false;
        }
        return true;
    }

    if (!task_status.empty() && isPreExecutionLifecycleStatus(task_status)) {
        return false;
    }
    return true;
}

bool completionReviewStateContradictsExecutionStage(const TeamWorkflowState& state,
                                                    const std::string& subject_id) {
    if (state.worker_finished.contains(subject_id) && state.worker_finished.at(subject_id)) {
        return true;
    }
    const std::string workstream_status = workstreamLifecycleStatusForAgent(state, subject_id);
    const std::string task_status = taskLifecycleStatusForAgent(state, subject_id);
    if (isPrimaryWorkerId(subject_id)) {
        return (!workstream_status.empty() && isPreExecutionLifecycleStatus(workstream_status)) ||
               (!task_status.empty() && isPreExecutionLifecycleStatus(task_status));
    }
    if (isSubworkerId(subject_id)) {
        return !task_status.empty() && isPreExecutionLifecycleStatus(task_status);
    }
    return false;
}

std::string completionReviewScopeIdForSubject(const TeamWorkflowState& state,
                                              const std::string& subject_id) {
    for (const auto& [task_id, task] : state.task_nodes) {
        (void)task_id;
        if (task.agent_id == subject_id) {
            return task.id;
        }
    }
    for (const auto& [workstream_id, workstream] : state.workstreams) {
        (void)workstream_id;
        if (workstream.agent_id == subject_id) {
            return workstream.id;
        }
    }
    return subject_id;
}

void clearCompletionReviewTracking(TeamWorkflowState& state,
                                  const std::string& subject_id) {
    const std::string scope_id = completionReviewScopeIdForSubject(state, subject_id);
    for (auto it = state.review_gates.begin(); it != state.review_gates.end();) {
        if (it->second.stage == "completion" && it->second.scope_id == scope_id) {
            it = state.review_gates.erase(it);
            continue;
        }
        ++it;
    }
    state.completion_review_states.erase(subject_id);
    state.review_recovery_next_tick.erase(subject_id);
    state.review_recovery_attempts.erase(subject_id);
}

void configureTopLevelExecutionShape(TeamWorkflowState& state,
                                     WorkflowDelegate* delegate,
                                     TeamRunMode run_mode) {
    state.run_mode = run_mode;
    if (TreeAgent* erasmus = findTreeAgentMutable(state.tree_agents, "erasmus")) {
        erasmus->children.clear();
    }
    if (delegate) {
        delegate->onTreeRefreshNeeded();
        delegate->onTerminalTabsChanged();
    }
}

}  // namespace

TeamWorkflowController::TeamWorkflowController(TeamWorkflowState& state)
    : s_(state) {}

int TeamWorkflowController::maxPlanReviewRounds() const {
    return s_.run_mode == TeamRunMode::Full ? kMaxReviewRounds : kMaxSimplePlanReviewRounds;
}

std::string TeamWorkflowController::nextWorkflowObjectId(const std::string& prefix) {
    ++s_.next_workflow_object_id;
    return prefix + "-" + std::to_string(s_.next_workflow_object_id);
}

std::string TeamWorkflowController::workstreamIdForAgent(const std::string& agent_id) const {
    for (const auto& [workstream_id, workstream] : s_.workstreams) {
        if (workstream.agent_id == agent_id) {
            return workstream_id;
        }
    }
    return {};
}

std::string TeamWorkflowController::taskNodeIdForAgent(const std::string& agent_id) const {
    for (const auto& [task_id, task] : s_.task_nodes) {
        if (task.agent_id == agent_id) {
            return task_id;
        }
    }
    return {};
}

std::string TeamWorkflowController::activeReviewGateIdForScope(const std::string& scope_id,
                                                               const std::string& stage) const {
    for (const auto& [gate_id, gate] : s_.review_gates) {
        if (gate.scope_id == scope_id && gate.stage == stage) {
            return gate_id;
        }
    }
    return {};
}

bool TeamWorkflowController::workstreamDependenciesSatisfied(const std::string& worker_id,
                                                             std::string* blocker_detail) const {
    const auto workstream_id = workstreamIdForAgent(worker_id);
    if (workstream_id.empty()) {
        return true;
    }
    const auto it = s_.workstreams.find(workstream_id);
    if (it == s_.workstreams.end()) {
        return true;
    }

    for (const auto& dependency_id : it->second.meta.dependencies) {
        auto finished_it = s_.worker_finished.find(dependency_id);
        const bool dependency_finished =
            finished_it != s_.worker_finished.end() && finished_it->second;
        if (!dependency_finished) {
            if (blocker_detail) {
                *blocker_detail = dependency_id + " must finish before this workstream can start";
            }
            return false;
        }
    }

    for (const auto& [intervention_id, intervention] : s_.interventions) {
        if (!intervention.active || !intervention.branch_frozen) {
            continue;
        }
        if (intervention.target_agent_id == worker_id || intervention.target_scope_id == workstream_id) {
            if (blocker_detail) {
                *blocker_detail = !trimCopy(intervention.status_detail).empty()
                    ? intervention.status_detail
                    : "Fenrus froze this branch pending a corrective intervention";
            }
            return false;
        }
    }

    return true;
}

void TeamWorkflowController::syncWorkstreamStatus(const std::string& worker_id,
                                                  const std::string& status,
                                                  const std::string& rationale) {
    const auto workstream_id = workstreamIdForAgent(worker_id);
    if (workstream_id.empty()) {
        return;
    }
    auto it = s_.workstreams.find(workstream_id);
    if (it == s_.workstreams.end()) {
        return;
    }
    it->second.meta.status = status;
    it->second.meta.updated_tick = delegate_ ? delegate_->currentTickMs() : it->second.meta.updated_tick;
    if (!trimCopy(rationale).empty()) {
        it->second.meta.latest_rationale = rationale;
    }
}

void TeamWorkflowController::upsertReviewGateForPlan(bool active,
                                                     const std::string& decision,
                                                     const std::string& reason) {
    if (!s_.active_plan_draft.has_value()) {
        return;
    }
    PlanDraft& plan = *s_.active_plan_draft;
    std::string gate_id = plan.review_gate_id;
    if (gate_id.empty()) {
        gate_id = activeReviewGateIdForScope(plan.id, "plan");
    }
    if (gate_id.empty()) {
        gate_id = nextWorkflowObjectId("review-gate");
        plan.review_gate_id = gate_id;
    }
    ReviewGate& gate = s_.review_gates[gate_id];
    if (gate.id.empty()) {
        gate.id = gate_id;
        gate.scope_id = plan.id;
        gate.requested_by = "erasmus";
        gate.blocking_reviewer = "fenrus";
        gate.stage = "plan";
        gate.meta.owner = "fenrus";
        gate.meta.created_tick = delegate_ ? delegate_->currentTickMs() : 0;
        gate.meta.source_phase = workflowPhaseLabel(s_.phase);
        gate.meta.approval_policy = "fenrus_blocking";
        gate.meta.retry_policy = "single_plan_gate";
    }
    gate.active = active;
    gate.decision_complete = !active && !trimCopy(decision).empty();
    gate.meta.status = active ? "reviewing" : (trimCopy(decision).empty() ? "pending" : decision);
    gate.decision = trimCopy(decision).empty() ? "pending" : decision;
    gate.decision_reason = reason;
    gate.meta.updated_tick = delegate_ ? delegate_->currentTickMs() : gate.meta.updated_tick;
    gate.meta.latest_rationale = reason;
    gate.meta.latest_reviewer_note = !trimCopy(s_.fenrus_history).empty()
        ? tailExcerpt(s_.fenrus_history, 2000)
        : gate.meta.latest_reviewer_note;

    plan.meta.status = active ? "pending_review" : gate.meta.status;
    plan.meta.updated_tick = gate.meta.updated_tick;
    plan.meta.latest_reviewer_note = gate.meta.latest_reviewer_note;
    plan.meta.latest_rationale = reason;
    plan.approved = gate.decision == "approved";
}

void TeamWorkflowController::upsertCompletionReviewGate(const std::string& subject_id,
                                                        bool active,
                                                        const std::string& decision,
                                                        const std::string& reason) {
    if (subject_id.empty()) {
        return;
    }

    std::string scope_id = taskNodeIdForAgent(subject_id);
    if (scope_id.empty()) {
        scope_id = workstreamIdForAgent(subject_id);
    }
    if (scope_id.empty()) {
        scope_id = subject_id;
    }

    std::string gate_id = activeReviewGateIdForScope(scope_id, "completion");
    if (gate_id.empty()) {
        gate_id = nextWorkflowObjectId("review-gate");
    }
    ReviewGate& gate = s_.review_gates[gate_id];
    if (gate.id.empty()) {
        gate.id = gate_id;
        gate.scope_id = scope_id;
        gate.requested_by = subject_id;
        gate.blocking_reviewer = isSubworkerId(subject_id)
            ? parentWorkerIdForSubworker(subject_id)
            : std::string("fenrus");
        gate.stage = "completion";
        gate.meta.owner = gate.blocking_reviewer;
        gate.meta.created_tick = delegate_ ? delegate_->currentTickMs() : 0;
        gate.meta.source_phase = workflowPhaseLabel(s_.phase);
        gate.meta.approval_policy = isSubworkerId(subject_id)
            ? "parent_worker_review"
            : "fenrus_blocking";
        gate.meta.retry_policy = "bounded_rework";
    }
    gate.active = active;
    gate.decision_complete = !active && !trimCopy(decision).empty();
    gate.meta.status = active ? "reviewing" : (trimCopy(decision).empty() ? "pending" : decision);
    gate.decision = trimCopy(decision).empty() ? "pending" : decision;
    gate.decision_reason = reason;
    gate.meta.updated_tick = delegate_ ? delegate_->currentTickMs() : gate.meta.updated_tick;
    gate.meta.latest_rationale = reason;
}

void TeamWorkflowController::appendFollowUpItem(const std::string& source,
                                                const std::string& mode,
                                                const std::string& scope_kind,
                                                const std::string& scope_id,
                                                const std::string& effect,
                                                const std::string& target_owner,
                                                const std::string& detail,
                                                bool supersedes_current_work,
                                                int priority) {
    FollowUpItem item;
    item.id = nextWorkflowObjectId("follow-up");
    item.source = source;
    item.mode = mode;
    item.scope_kind = scope_kind;
    item.scope_id = scope_id;
    item.effect = effect;
    item.target_owner = target_owner;
    item.priority = priority;
    item.supersedes_current_work = supersedes_current_work;
    item.active = true;
    item.detail = detail;
    item.meta.owner = target_owner;
    item.meta.status = mode == "defer" ? "queued" : "active";
    item.meta.created_tick = delegate_ ? delegate_->currentTickMs() : 0;
    item.meta.updated_tick = item.meta.created_tick;
    item.meta.source_phase = workflowPhaseLabel(s_.phase);
    item.meta.latest_rationale = detail;
    s_.follow_up_items[item.id] = std::move(item);
}

void TeamWorkflowController::appendIntervention(const std::string& source,
                                                const std::string& target_scope_id,
                                                const std::string& target_agent_id,
                                                const std::string& type,
                                                const std::string& instruction,
                                                const std::string& status_detail,
                                                bool branch_frozen,
                                                int priority,
                                                bool active) {
    Intervention intervention;
    intervention.id = nextWorkflowObjectId("intervention");
    intervention.source = source;
    intervention.target_scope_id = target_scope_id;
    intervention.target_agent_id = target_agent_id;
    intervention.type = type;
    intervention.instruction = instruction;
    intervention.status_detail = status_detail;
    intervention.branch_frozen = branch_frozen;
    intervention.priority = priority;
    intervention.active = active;
    intervention.meta.owner = source;
    intervention.meta.status = active ? "active" : "recorded";
    intervention.meta.created_tick = delegate_ ? delegate_->currentTickMs() : 0;
    intervention.meta.updated_tick = intervention.meta.created_tick;
    intervention.meta.source_phase = workflowPhaseLabel(s_.phase);
    intervention.meta.latest_rationale = instruction;
    intervention.meta.latest_reviewer_note = status_detail;
    s_.interventions[intervention.id] = std::move(intervention);
}

std::size_t TeamWorkflowController::deactivateActiveInterventionsForAgent(
    const std::string& worker_id, const std::string& reason) {
    if (worker_id.empty()) {
        return 0;
    }
    const std::string workstream_id = workstreamIdForAgent(worker_id);
    const unsigned long long now_tick =
        delegate_ ? delegate_->currentTickMs() : 0;
    std::size_t cleared = 0;
    for (auto& [id, intervention] : s_.interventions) {
        if (!intervention.active) {
            continue;
        }
        if (intervention.target_agent_id != worker_id &&
            (workstream_id.empty() || intervention.target_scope_id != workstream_id)) {
            continue;
        }
        intervention.active = false;
        intervention.branch_frozen = false;
        intervention.meta.status = "superseded";
        intervention.meta.updated_tick = now_tick;
        if (!trimCopy(reason).empty()) {
            intervention.meta.latest_reviewer_note = reason;
        }
        ++cleared;
    }
    return cleared;
}

void TeamWorkflowController::rebuildPlanWorkflowGraph(const std::string& erasmus_plan) {
    s_.workstreams.clear();
    s_.task_nodes.clear();
    s_.review_gates.clear();

    PlanDraft plan;
    plan.id = nextWorkflowObjectId("plan");
    plan.worker_count = parsePlannedWorkerCount(erasmus_plan);
    plan.plan_text = erasmus_plan;
    plan.meta.owner = "erasmus";
    plan.meta.status = s_.plan_review_pending ? "pending_review" : "draft";
    plan.meta.created_tick = delegate_ ? delegate_->currentTickMs() : 0;
    plan.meta.updated_tick = plan.meta.created_tick;
    plan.meta.source_prompt = s_.current_task_utf8;
    plan.meta.source_phase = workflowPhaseLabel(Phase::Planning);
    plan.meta.approval_policy = "fenrus_blocking";
    plan.meta.retry_policy = "single_plan_gate";
    plan.meta.latest_rationale = erasmus_plan;

    const int worker_count = std::max(1, plan.worker_count);
    const std::vector<std::string> allowed_workers = workerIdsForCount(worker_count);
    for (const auto& worker_id : allowed_workers) {
        int index = std::max(1, std::atoi(worker_id.substr(std::string("worker-").size()).c_str()));
        std::string section = extractWorkerSection(erasmus_plan, index);
        if (trimCopy(section).empty()) {
            continue;
        }

        Workstream workstream;
        workstream.id = nextWorkflowObjectId("workstream");
        workstream.agent_id = worker_id;
        workstream.assignment = section;
        workstream.execution_contract = section;
        workstream.lane_state = makeLaneStateSnapshot(worker_id, section, workstream.meta.dependencies);
        workstream.meta.owner = worker_id;
        workstream.meta.status = "planned";
        workstream.meta.dependencies = parseDependencyTargets(section, allowed_workers);
        workstream.meta.created_tick = plan.meta.created_tick;
        workstream.meta.updated_tick = plan.meta.created_tick;
        workstream.meta.source_prompt = erasmus_plan;
        workstream.meta.source_phase = workflowPhaseLabel(Phase::Planning);
        workstream.meta.approval_policy = "fenrus_plan_gate_then_fenrus_completion_gate";
        workstream.meta.retry_policy = "branch_local_rework";
        workstream.meta.latest_rationale = section;

        TaskNode task;
        task.id = nextWorkflowObjectId("task");
        task.agent_id = worker_id;
        task.parent_workstream_id = workstream.id;
        task.instruction = section;
        task.execution_mode = "worker_contract";
        task.meta.owner = worker_id;
        task.meta.status = "pending_schedule";
        task.meta.dependencies = workstream.meta.dependencies;
        task.meta.created_tick = plan.meta.created_tick;
        task.meta.updated_tick = plan.meta.created_tick;
        task.meta.source_prompt = erasmus_plan;
        task.meta.source_phase = workflowPhaseLabel(Phase::Planning);
        task.meta.approval_policy = "fenrus_completion_gate";
        task.meta.retry_policy = "branch_local_rework";
        task.meta.latest_rationale = section;

        workstream.task_node_ids.push_back(task.id);
        plan.workstream_ids.push_back(workstream.id);
        s_.task_nodes[task.id] = std::move(task);
        s_.workstreams[workstream.id] = std::move(workstream);
    }

    s_.active_plan_draft = std::move(plan);
    syncPlannedWorkersInTree(worker_count);
    upsertReviewGateForPlan(s_.plan_review_pending);
    rebuildInspectionState();
}

void TeamWorkflowController::syncPlannedWorkersInTree(int worker_count) {
    if (s_.run_mode != TeamRunMode::Full) {
        return;
    }
    TreeAgent* erasmus = findTreeAgentMutable(s_.tree_agents, "erasmus");
    if (erasmus == nullptr) {
        return;
    }

    const std::vector<std::string> planned_workers = workerIdsForCount(std::max(1, worker_count));
    std::vector<TreeAgent> synced_children;
    synced_children.reserve(planned_workers.size());
    for (const auto& worker_id : planned_workers) {
        std::string status = "waiting";
        if (const TreeAgent* existing = findTreeAgent(erasmus->children, worker_id)) {
            status = existing->status;
        }

        TreeAgent worker;
        worker.id = worker_id;
        const std::string label_utf8 = displayNameForAgentIdUtf8(worker_id);
        worker.label.assign(label_utf8.begin(), label_utf8.end());
        worker.role = "worker";
        worker.status = std::move(status);
        synced_children.push_back(std::move(worker));
    }
    erasmus->children = std::move(synced_children);

    if (delegate_) {
        delegate_->onTreeRefreshNeeded();
        delegate_->onTerminalTabsChanged();
    }
}

void TeamWorkflowController::rebuildInspectionState() {
    s_.inspection_state.ready_workstream_ids.clear();
    s_.inspection_state.waiting_workstream_ids.clear();
    s_.inspection_state.blocked_workstream_ids.clear();
    s_.inspection_state.queued_follow_up_ids.clear();
    s_.inspection_state.active_intervention_id.clear();
    s_.inspection_state.last_control_plane_heartbeat_tick =
        delegate_ ? delegate_->currentTickMs() : s_.inspection_state.last_control_plane_heartbeat_tick;
    s_.inspection_state.last_scheduler_tick = s_.inspection_state.last_control_plane_heartbeat_tick;
    s_.inspection_state.last_wait_reason.clear();

    for (const auto& [workstream_id, workstream] : s_.workstreams) {
        if (workstream.accepted) {
            continue;
        }
        std::string blocker_detail;
        const bool deps_ready = workstreamDependenciesSatisfied(workstream.agent_id, &blocker_detail);
        if (workstream.branch_frozen || !workstream.meta.blockers.empty() || !deps_ready) {
            s_.inspection_state.blocked_workstream_ids.push_back(workstream_id);
            if (s_.inspection_state.last_wait_reason.empty()) {
                s_.inspection_state.last_wait_reason = blocker_detail.empty()
                    ? "a workstream is blocked"
                    : blocker_detail;
            }
            continue;
        }
        if (workstream.ready_to_schedule || workstream.meta.status == "ready" ||
            workstream.meta.status == "planning" || workstream.meta.status == "working") {
            s_.inspection_state.ready_workstream_ids.push_back(workstream_id);
        } else {
            s_.inspection_state.waiting_workstream_ids.push_back(workstream_id);
        }
    }

    for (const auto& [follow_up_id, follow_up] : s_.follow_up_items) {
        if (follow_up.active) {
            s_.inspection_state.queued_follow_up_ids.push_back(follow_up_id);
        }
    }

    for (const auto& [intervention_id, intervention] : s_.interventions) {
        if (intervention.active) {
            s_.inspection_state.active_intervention_id = intervention_id;
            break;
        }
    }
}

void TeamWorkflowController::scheduleExecutionWork(const std::string& reason) {
    if (!delegate_ || s_.run_mode != TeamRunMode::Full || s_.phase != Phase::Execution) {
        rebuildInspectionState();
        return;
    }

    // First, sync worker_finished based on workstream accepted status.
    // An accepted workstream must clear any stale branch freeze so downstream
    // schedulers (synthesis, validation) do not wait on a resolved intervention.
    for (auto& [ws_id, ws] : s_.workstreams) {
        if (ws.accepted) {
            s_.worker_finished[ws.agent_id] = true;
            deactivateActiveInterventionsForAgent(
                ws.agent_id, "workstream accepted; branch freeze cleared");
        }
    }

    for (const auto& worker_id : activeWorkerIds(s_)) {
        if (s_.worker_finished[worker_id]) {
            syncWorkstreamStatus(worker_id, "approved", "workstream accepted");
            continue;
        }

        std::string blocker_detail;
        if (!workstreamDependenciesSatisfied(worker_id, &blocker_detail)) {
            syncWorkstreamStatus(worker_id, "blocked", blocker_detail);
            updateAgentStatus(worker_id, "waiting");
            continue;
        }

        syncWorkstreamStatus(worker_id, "ready", reason);
        if (hasPendingResume(worker_id) || delegate_->agentHasActiveOrPendingTurn(worker_id) ||
            s_.completion_review_states.contains(worker_id)) {
            continue;
        }

        auto state_it = s_.worker_subplan_states.find(worker_id);
        if (state_it == s_.worker_subplan_states.end()) {
            continue;
        }

        WorkerSubplanState& state = state_it->second;
        
        // In the new model, Erasmus's decomposition is the final contract.
        // We skip the mandatory sub-planning turn and launch execution directly.
        if (!state.assignment.empty()) {
            launchWorkerExecution(worker_id);
        } else {
            // Fallback for unexpected empty assignments
            launchWorkerPlanning(worker_id);
        }
    }

    rebuildInspectionState();
}

// ── Tag generation ───────────────────────────────────────────────

std::string TeamWorkflowController::nextTag(const std::string& prefix) {
    ++s_.task_counter;
    std::ostringstream tag;
    tag << prefix << "-" << s_.task_counter;
    return tag.str();
}

// ── Pure queries ─────────────────────────────────────────────────

std::string TeamWorkflowController::currentPhaseLabel() const {
    switch (s_.phase) {
    case Phase::Idle:       return "idle";
    case Phase::Planning:   return "planning";
    case Phase::Execution:  return "execution";
    case Phase::Synthesis:  return "synthesis";
    case Phase::Validation: return "validation";
    case Phase::Complete:   return "complete";
    }
    return "unknown";
}

std::string TeamWorkflowController::synthesisAgentId() const {
    if (s_.run_mode == TeamRunMode::Simple && !s_.simple_execution_agent.empty()) {
        return s_.simple_execution_agent;
    }
    return s_.synthesis_agent_id.empty() ? std::string("erasmus") : s_.synthesis_agent_id;
}

std::string TeamWorkflowController::validationAgentId() const {
    if (s_.run_mode == TeamRunMode::Simple) {
        if (!s_.simple_supervisor_agent.empty()) {
            return s_.simple_supervisor_agent;
        }
        if (!s_.validation_agent_id.empty()) {
            return s_.validation_agent_id;
        }
        return std::string("fenrus");
    }
    return s_.validation_agent_id.empty() ? std::string("fenrus") : s_.validation_agent_id;
}

std::string TeamWorkflowController::leaderBaselineStatus(const std::string& leader_id) const {
    if (!isLeaderId(leader_id)) {
        return "waiting";
    }
    if (hasPendingResume(leader_id)) {
        return "paused";
    }

    switch (s_.phase) {
    case Phase::Planning:
        if (leader_id == "erasmus") {
            return "planning";
        }
        return s_.plan_review_pending ? "reviewing" : "waiting";
    case Phase::Execution:
        if (s_.run_mode == TeamRunMode::Agent) {
            if (leader_id == "erasmus") {
                auto finished_it = s_.worker_finished.find(leader_id);
                return (finished_it != s_.worker_finished.end() && finished_it->second) ? "done" : "working";
            }
            return "waiting";
        }
        if (s_.run_mode == TeamRunMode::Simple) {
            if (leader_id == s_.simple_execution_agent) {
                auto finished_it = s_.worker_finished.find(leader_id);
                return (finished_it != s_.worker_finished.end() && finished_it->second) ? "done" : "working";
            }
            if (leader_id == s_.simple_supervisor_agent) {
                return "supervising";
            }
        }
        for (const auto& [subject_id, state] : s_.completion_review_states) {
            auto finished_it = s_.worker_finished.find(subject_id);
            const bool finished = finished_it != s_.worker_finished.end() && finished_it->second;
            if (finished) {
                continue;
            }
            if (!state.primary_review_complete &&
                state.primary_reviewer == leader_id &&
                completionReviewHasEffectiveReviewerTurn(s_, delegate_, subject_id)) {
                return "reviewing";
            }
            if (state.primary_review_complete &&
                !state.primary_wants_revision &&
                !state.secondary_review_complete &&
                state.secondary_reviewer == leader_id &&
                completionReviewHasEffectiveReviewerTurn(s_, delegate_, subject_id)) {
                return "reviewing";
            }
        }
        return "supervising";
    case Phase::Synthesis:
        return leader_id == synthesisAgentId() ? "synthesizing" : "supervising";
    case Phase::Validation:
        if (s_.run_mode == TeamRunMode::Agent) {
            return leader_id == "erasmus" ? "reviewing" : "waiting";
        }
        if (s_.run_mode == TeamRunMode::Simple && leader_id == s_.simple_execution_agent) {
            auto finished_it = s_.worker_finished.find(leader_id);
            return (finished_it != s_.worker_finished.end() && finished_it->second) ? "done" : "awaiting_review";
        }
        return leader_id == validationAgentId() ? "reviewing" : "supervising";
    case Phase::Complete:
        return "complete";
    case Phase::Idle:
    default:
        return "waiting";
    }
}

bool TeamWorkflowController::hasPendingResume(const std::string& agent_id) const {
    return s_.pending_agent_resumes.find(agent_id) != s_.pending_agent_resumes.end();
}

std::vector<std::string> TeamWorkflowController::pendingReviewSubjectsForReviewer(
    const std::string& reviewer_id) const {
    std::vector<std::string> subjects;
    if (reviewer_id.empty()) {
        return subjects;
    }
    for (const auto& [subject_id, state] : s_.completion_review_states) {
        auto finished_it = s_.worker_finished.find(subject_id);
        bool is_finished = finished_it != s_.worker_finished.end() && finished_it->second;
        if (is_finished) {
            continue;
        }
        if (state.primary_reviewer == reviewer_id && !state.primary_review_complete) {
            subjects.push_back(subject_id);
            continue;
        }
        if (state.secondary_reviewer == reviewer_id &&
            state.primary_review_complete &&
            !state.primary_wants_revision &&
            !state.secondary_review_complete) {
            subjects.push_back(subject_id);
        }
    }
    return subjects;
}

std::string TeamWorkflowController::buildApprovalState(const std::string& agent_id) const {
    auto review_it = s_.completion_review_states.find(agent_id);
    if (review_it == s_.completion_review_states.end()) {
        auto finished_it = s_.worker_finished.find(agent_id);
        return (finished_it != s_.worker_finished.end() && finished_it->second) ? "approved" : "none";
    }

    const CompletionReviewState& state = review_it->second;
    if (!state.primary_review_complete) {
        return "awaiting_primary_review";
    }
    if (state.primary_wants_revision) {
        return "revision_requested";
    }
    if (!state.secondary_reviewer.empty() && !state.secondary_review_complete) {
        return "awaiting_secondary_review";
    }
    if (state.secondary_wants_revision) {
        return "revision_requested";
    }
    return "approved";
}

bool TeamWorkflowController::completionReviewReachedLimit(const std::string& subject_id) const {
    auto review_it = s_.completion_review_states.find(subject_id);
    if (review_it == s_.completion_review_states.end()) {
        return false;
    }

    const CompletionReviewState& state = review_it->second;
    if (state.review_round < kMaxReviewRounds) {
        return false;
    }

    auto finished_it = s_.worker_finished.find(subject_id);
    if (finished_it != s_.worker_finished.end() && finished_it->second) {
        return false;
    }

    return (state.primary_review_complete && state.primary_wants_revision) ||
        (state.secondary_review_complete && state.secondary_wants_revision);
}

std::vector<std::string> TeamWorkflowController::directChildAgentIds(
    const std::string& parent_id) const {
    std::vector<std::string> ids;
    if (const TreeAgent* parent = findTreeAgent(s_.tree_agents, parent_id)) {
        ids.reserve(parent->children.size());
        for (const auto& child : parent->children) {
            ids.push_back(child.id);
        }
    }
    return ids;
}

bool hasActiveWorkerTurn(const TeamWorkflowState& state,
                         const WorkflowDelegate* delegate) {
    if (!delegate) {
        return false;
    }
    for (const auto& worker_id : activeWorkerIds(state)) {
        if (delegate->agentHasActiveOrPendingTurn(worker_id)) {
            return true;
        }
    }
    return false;
}

bool hasTaggedLeaderTurn(const WorkflowDelegate* delegate,
                         const std::string& agent_id,
                         std::initializer_list<std::string> tag_prefixes) {
    if (!delegate || trimCopy(agent_id).empty()) {
        return false;
    }
    for (const std::string& prefix : tag_prefixes) {
        if (!prefix.empty() &&
            delegate->agentHasTagActiveOrQueued(agent_id, prefix)) {
            return true;
        }
    }
    if (!delegate->agentHasActiveOrPendingTurn(agent_id)) {
        return false;
    }

    const auto snap = delegate->agentProcessSnapshot(agent_id);
    if (!snap.exists) {
        return true;
    }
    if (!trimCopy(snap.active_task_tag).empty()) {
        for (const std::string& prefix : tag_prefixes) {
            if (!prefix.empty() && startsWith(snap.active_task_tag, prefix)) {
                return true;
            }
        }
        return false;
    }
    if (snap.awaiting_response || snap.waiting_for_server_reply) {
        return true;
    }
    if (snap.has_finished_run && !snap.completion_handled) {
        return false;
    }
    return true;
}

std::vector<std::string> TeamWorkflowController::teamChatDirectiveTargetIds() const {
    std::vector<std::string> ids;
    std::vector<const TreeAgent*> flat;
    flattenTreeAgents(s_.tree_agents, flat);
    ids.reserve(flat.size());
    for (const TreeAgent* agent : flat) {
        if (!agent || isLeaderId(agent->id) || isEranaId(agent->id)) {
            continue;
        }
        ids.push_back(agent->id);
    }
    return ids;
}

std::vector<std::string> TeamWorkflowController::leaderExecutionWorkerIds() const {
    std::vector<std::string> ids;
    if (s_.run_mode == TeamRunMode::Agent) {
        if (!s_.simple_execution_agent.empty()) {
            auto finished_it = s_.worker_finished.find(s_.simple_execution_agent);
            if (finished_it == s_.worker_finished.end() || !finished_it->second) {
                ids.push_back(s_.simple_execution_agent);
            }
        }
        return ids;
    }
    if (s_.run_mode == TeamRunMode::Simple) {
        if (!s_.simple_execution_agent.empty()) {
            auto finished_it = s_.worker_finished.find(s_.simple_execution_agent);
            if (finished_it == s_.worker_finished.end() || !finished_it->second) {
                ids.push_back(s_.simple_execution_agent);
            }
        }
        return ids;
    }
    for (const std::string& worker_id : activeWorkerIds(s_)) {
        auto plan_it = s_.worker_subplan_states.find(worker_id);
        if (plan_it == s_.worker_subplan_states.end()) {
            continue;
        }
        auto finished_it = s_.worker_finished.find(worker_id);
        if (finished_it != s_.worker_finished.end() && finished_it->second) {
            continue;
        }
        ids.push_back(worker_id);
    }
    return ids;
}

std::vector<std::string> TeamWorkflowController::executionSupervisorIds() const {
    std::vector<std::string> ids;
    if (s_.run_mode == TeamRunMode::Agent) {
        return ids;
    }
    if (s_.run_mode == TeamRunMode::Simple) {
        if (!s_.simple_supervisor_agent.empty() && !leaderExecutionWorkerIds().empty()) {
            ids.push_back(s_.simple_supervisor_agent);
        }
        return ids;
    }
    std::vector<std::string> leader_workers = leaderExecutionWorkerIds();
    if (!leader_workers.empty()) {
        ids.push_back("erasmus");
        ids.push_back("fenrus");
    }
    for (const auto& worker_id : leader_workers) {
        auto plan_it = s_.worker_subplan_states.find(worker_id);
        if (plan_it != s_.worker_subplan_states.end() && plan_it->second.subworkers_launched) {
            ids.push_back(worker_id);
        }
    }
    return ids;
}

std::vector<std::string> TeamWorkflowController::superviseeIds(
    const std::string& supervisor_id) const {
    if (isLeaderId(supervisor_id)) {
        if (s_.run_mode == TeamRunMode::Agent) {
            return {};
        }
        if (s_.run_mode == TeamRunMode::Simple) {
            if (supervisor_id == s_.simple_supervisor_agent && !s_.simple_execution_agent.empty()) {
                return { s_.simple_execution_agent };
            }
            return {};
        }
        return leaderExecutionWorkerIds();
    }
    return directChildAgentIds(supervisor_id);
}

bool TeamWorkflowController::areAllTreeAgentsSettled() const {
    std::vector<const TreeAgent*> flat;
    flattenTreeAgents(s_.tree_agents, flat);
    if (flat.empty()) {
        return false;
    }
    for (const TreeAgent* agent : flat) {
        if (!agent) {
            continue;
        }
        if (isEranaId(agent->id)) {
            continue;
        }
        if (agent->status != "done" && agent->status != "complete") {
            return false;
        }
    }
    return true;
}

bool TeamWorkflowController::areAllSubworkersDone(const std::string& worker_id) const {
    std::vector<std::string> children = directChildAgentIds(worker_id);
    if (children.empty()) {
        return false;
    }
    for (const auto& child_id : children) {
        auto it = s_.worker_finished.find(child_id);
        if (it == s_.worker_finished.end() || !it->second) {
            return false;
        }
        if (s_.completion_review_states.contains(child_id)) {
            return false;
        }
    }
    return true;
}

std::string TeamWorkflowController::resolveAgentIdForProcess(
    const std::string& process_id) const {
    if (auto it = s_.legacy_prompt_agents.find(process_id); it != s_.legacy_prompt_agents.end()) {
        return it->second;
    }

    std::vector<const TreeAgent*> flat;
    flattenTreeAgents(s_.tree_agents, flat);

    std::string best;
    for (const TreeAgent* agent : flat) {
        if (!agent) {
            continue;
        }
        if (process_id == agent->id ||
            startsWith(process_id, agent->id + "-") ||
            startsWith(process_id, agent->id + " ")) {
            if (agent->id.size() > best.size()) {
                best = agent->id;
            }
        }
    }
    if (!best.empty()) {
        return best;
    }
    return baseAgentIdFromProcess(process_id);
}

// ── Phase transitions (mutating, uses delegate) ─────────────────

void TeamWorkflowController::setPhase(Phase phase, const std::string& reason) {
    if (s_.phase == phase) {
        return;
    }
    Phase old_phase = s_.phase;
    s_.phase = phase;
    if (delegate_) {
        delegate_->onRunLogEvent("phase_change",
            currentPhaseLabel() + (reason.empty() ? "" : " | " + reason));
        delegate_->onTeamPlanRefreshNeeded();
        delegate_->onPhaseChanged(old_phase, phase, reason);
    }
}

void TeamWorkflowController::noteShutdownReason(const std::string& reason) {
    if (!reason.empty()) {
        s_.shutdown_reason = reason;
    }
}

// ── Agent status (mutating, uses delegate) ──────────────────────

void TeamWorkflowController::updateAgentStatus(const std::string& id,
                                                const std::string& status) {
    bool changed = false;
    std::function<void(std::vector<TreeAgent>&)> apply =
        [&](std::vector<TreeAgent>& agents) {
            for (auto& agent : agents) {
                if (agent.id == id) {
                    if (agent.status != status) {
                        agent.status = status;
                        changed = true;
                    }
                }
                apply(agent.children);
            }
        };
    apply(s_.tree_agents);
    if (status == "error" || status == "paused") {
        s_.had_agent_errors = true;
    }
    if (changed) {
        if (delegate_) {
            delegate_->onRunLogEvent("agent_status", id + " -> " + status);
        }
        markRelevantSupervisorsDirty(id);
        if (delegate_) {
            delegate_->onAgentStatusChanged(id, status);
        }
    }
}

void TeamWorkflowController::markSupervisorDirty(const std::string& supervisor_id) {
    if (supervisor_id.empty()) {
        return;
    }
    s_.supervisor_dirty_since_tick[supervisor_id] =
        delegate_ ? delegate_->currentTickMs() : 0;
}

void TeamWorkflowController::markRelevantSupervisorsDirty(const std::string& agent_id) {
    if (agent_id.empty()) {
        return;
    }
    if (isLeaderId(agent_id)) {
        std::string peer_id = peerLeaderId(agent_id);
        if (!peer_id.empty()) {
            markSupervisorDirty(peer_id);
        }
        return;
    }
    if (isPrimaryWorkerId(agent_id)) {
        markSupervisorDirty("erasmus");
        markSupervisorDirty("fenrus");
        return;
    }
    if (isSubworkerId(agent_id)) {
        std::string parent_id = parentWorkerIdForSubworker(agent_id);
        if (!parent_id.empty()) {
            markSupervisorDirty(parent_id);
        }
        markSupervisorDirty("erasmus");
        markSupervisorDirty("fenrus");
    }
}

// ── Phase transition methods ────────────────────────────────────

void TeamWorkflowController::spawnWorkers(const std::string& erasmus_plan) {
    const PlanStructureDiagnostics diagnostics = analyzePlanStructure(erasmus_plan);
    if (!diagnostics.issues.empty()) {
        s_.workers_launched = false;
        s_.plan_review_pending = false;
        setPhase(Phase::Planning, "repair_invalid_team_plan");
        if (delegate_) {
            std::ostringstream detail;
            for (const auto& issue : diagnostics.issues) {
                detail << "- " << issue << "\n";
            }
            delegate_->onChatLine(
                ChatLineRole::Error,
                "System",
                "Fenrus approved the plan, but Team App blocked execution because the worker structure was not launchable:\n" +
                    trimCopy(detail.str()),
                true);
        }
        routePromptToAgent(
            "erasmus",
            buildStructuralPlanRepairPrompt(s_, erasmus_plan, diagnostics),
            false,
            "erasmus-adjust-structure");
        updateAgentStatus("erasmus", leaderBaselineStatus("erasmus"));
        updateAgentStatus("fenrus", leaderBaselineStatus("fenrus"));
        return;
    }

    int desired_worker_count = std::max(1, parsePlannedWorkerCount(erasmus_plan));
    if (!s_.active_plan_draft.has_value() || s_.active_plan_draft->plan_text != erasmus_plan ||
        s_.active_plan_draft->worker_count != desired_worker_count) {
        rebuildPlanWorkflowGraph(erasmus_plan);
    }
    upsertReviewGateForPlan(false, "approved", "Fenrus approved the team plan for execution");

    s_.active_worker_count = desired_worker_count;
    s_.workers_launched = true;
    s_.plan_recovery_attempts = 0;
    setPhase(Phase::Execution, "workers_launched");
    s_.workers_done = 0;
    s_.workers_errored = 0;
    s_.oversight_round = 0;
    s_.worker_finished.clear();
    s_.worker_redirects_without_progress.clear();
    s_.worker_transcript_size_at_redirect.clear();
    s_.worker_progress_marker_at_redirect.clear();
    s_.worker_last_redirect_instruction.clear();
    s_.leader_transcript_size_at_note.clear();
    s_.leader_last_peer_note.clear();
    s_.completion_review_states.clear();
    s_.worker_subplan_states.clear();
    s_.subworker_escalation_count.clear();
    s_.subworker_assigned_complexity.clear();

    if (TreeAgent* erasmus = findTreeAgentMutable(s_.tree_agents, "erasmus")) {
        erasmus->children.clear();
        for (const auto& worker_id : activeWorkerIds(s_)) {
            TreeAgent worker;
            worker.id = worker_id;
            std::string label_utf8 = displayNameForAgentIdUtf8(worker_id);
            worker.label.assign(label_utf8.begin(), label_utf8.end());
            worker.role = "worker";
            worker.status = "waiting";
            erasmus->children.push_back(std::move(worker));
        }
    }
    if (delegate_) {
        delegate_->onTreeRefreshNeeded();
        delegate_->onTerminalTabsChanged();
    }

    if (delegate_) {
        delegate_->onChatLine(ChatLineRole::Dim, "System",
            "Fenrus approved the large-task plan. Team App is scheduling dependency-ready workstreams.", true);
        delegate_->onChatLine(ChatLineRole::Erasmus, "Erasmus",
            "Dispatching " + std::to_string(s_.active_worker_count) +
                " bounded workstream contract(s) and waiting to launch only the dependency-ready lanes.", true);
        delegate_->onStatusBarUpdate(0, "Execution phase");
    }
    updateAgentStatus("erasmus", leaderBaselineStatus("erasmus"));
    updateAgentStatus("fenrus", leaderBaselineStatus("fenrus"));

    for (const auto& worker_id : activeWorkerIds(s_)) {
        const auto workstream_id = workstreamIdForAgent(worker_id);
        std::string section;
        if (auto it = s_.workstreams.find(workstream_id); it != s_.workstreams.end()) {
            section = it->second.assignment;
            it->second.ready_to_schedule = true;
            it->second.meta.status = "ready";
            it->second.meta.latest_rationale = "Fenrus approved this workstream for execution scheduling";
        } else {
            int index = std::max(1, std::atoi(worker_id.substr(std::string("worker-").size()).c_str()));
            section = extractWorkerSection(erasmus_plan, index);
        }
        if (section.empty()) {
            section =
                "Follow the team plan and take ownership of the part that best fits " + worker_id + ". "
                "Use the current project as your working directory.";
        }
        WorkerSubplanState& subplan_state = s_.worker_subplan_states[worker_id];
        subplan_state = WorkerSubplanState{};
        subplan_state.assignment = section;
        subplan_state.plan = section; // In new model, assignment IS the plan
        if (const auto workstream_id = workstreamIdForAgent(worker_id); !workstream_id.empty()) {
            if (auto ws_it = s_.workstreams.find(workstream_id); ws_it != s_.workstreams.end()) {
                subplan_state.lane_state = ws_it->second.lane_state;
            }
        }
        subplan_state.execute_directly = true; // Workers start by executing Erasmus's plan directly
        s_.worker_finished[worker_id] = false;
    }
    rebuildInspectionState();
    scheduleExecutionWork("fenrus_plan_gate_approved");
}

void TeamWorkflowController::launchWorkerPlanning(const std::string& worker_id) {
    auto it = s_.worker_subplan_states.find(worker_id);
    if (it == s_.worker_subplan_states.end()) {
        return;
    }

    std::string erana_advisory = buildOptionalEranaAdvisory(s_, { "task", worker_id });
    updateWorkerLaneState(s_, worker_id, [&](WorkerSubplanState::LaneStateSnapshot& lane_state) {
        lane_state.current_round = std::max(1, it->second.review_round + 1);
        lane_state.round_objective = it->second.review_round == 0
            ? "Bind scope and produce the first executable contract."
            : laneRoundObjectiveFor(std::max(2, lane_state.current_round));
        lane_state.convergence_status = "needs_rework";
        lane_state.strongest_evidence = "Current workstream assignment plus the approved team plan.";
    });
    std::string prompt =
        "You are " + promptIdentityForAgent(worker_id) + " inside Wizard Team App. "
        "Convert your assigned workstream into a bounded execution contract before implementation. "
        "This is not a separate approval ceremony: Team App will schedule the contract directly once it is structurally sound. "
        "If Erasmus already gave you an exact command, output path, or numbered operational checklist, preserve that contract exactly and prefer direct execution over helper-task fan-out. "
        "If the work is narrow or mostly sequential, start with `EXECUTION_MODE: DIRECT` and include `Goal:`, `Dependencies:`, `Steps:`, and `Verification:` lines. "
        "If the work has real internal parallelism, start with `SUBWORKER_COUNT: <1-3>` and then provide that many concrete helper-task sections with headings `Subworker 1`, `Subworker 2`, and `Subworker 3` only as needed. "
        "Use helper tasks only when the work is independently parallelizable; otherwise keep ownership and execute directly. "
        "If part of your assignment depends on another lane, name that explicitly with a `Dependencies:` line instead of pretending it can run in parallel. "
        "Timebox reconnaissance aggressively: inspect only the minimum needed to produce the first executable contract in this response. "
        "If the Local environment note identifies a fixable repo or runtime blocker, keep it as owned execution work instead of reopening discovery around it. "
        "Do not execute the task yet.\n\n"
        + buildOriginalTaskBlock(s_) + "\n\n"
        "Your assignment from Erasmus:\n" + it->second.assignment +
        buildLaneStateBlockForWorker(s_, worker_id) +
        erana_advisory;
    routePromptToAgent(worker_id, prompt, false, worker_id + "-plan");
    updateAgentStatus(worker_id, "planning");
    syncWorkstreamStatus(worker_id, "planning", "worker is drafting a bounded execution contract");
}

void TeamWorkflowController::startWorkerSubplanReview(const std::string& worker_id) {
    auto it = s_.worker_subplan_states.find(worker_id);
    if (it == s_.worker_subplan_states.end()) {
        return;
    }

    it->second.active_review_round = std::max(1, it->second.review_round + 1);
    it->second.erasmus_review = "ADVISORY: Erasmus keeps the global run context but does not block worker contract approval.";
    it->second.erasmus_review_complete = true;
    it->second.fenrus_review_complete = false;
    it->second.erasmus_wants_revision = false;
    it->second.fenrus_wants_revision = false;

    std::string fenrus_prompt = buildWorkerSubplanReviewPrompt(s_, worker_id, "fenrus");
    routePromptToAgent(
        "fenrus",
        fenrus_prompt,
        false,
        withReviewRoundTag("fenrus-review-" + worker_id + "-subplan", it->second.active_review_round));
    syncWorkstreamStatus(worker_id, "reviewing", "Fenrus is reviewing the worker execution contract");
    rebuildInspectionState();
}

void TeamWorkflowController::finishWorkerSubplanReview(const std::string& worker_id) {
    auto it = s_.worker_subplan_states.find(worker_id);
    if (it == s_.worker_subplan_states.end()) {
        return;
    }

    if (it->second.fenrus_wants_revision) {
        if (it->second.review_round < kMaxReviewRounds) {
            ++it->second.review_round;
            it->second.active_review_round = std::max(1, it->second.review_round + 1);
            it->second.erasmus_review =
                "ADVISORY: Erasmus keeps the overall plan but Fenrus is the only blocking reviewer here.";
            it->second.erasmus_review_complete = true;
            it->second.fenrus_review_complete = false;
            it->second.erasmus_wants_revision = false;
            it->second.fenrus_wants_revision = false;

            std::string revise_prompt =
                "Fenrus reviewed your execution structure and wants a stronger bounded contract. "
                "Revise it accordingly.\n\n"
                "You may either:\n"
                "- use `EXECUTION_MODE: DIRECT` and provide a bounded execution contract when the work is narrow or sequential, or\n"
                "- use `SUBWORKER_COUNT: <1-3>` and provide that many concrete helper-task sections when the work is independently parallelizable.\n\n"
                "If the review calls out a concrete repo or runtime defect that belongs in execution, give it explicit ownership and verification instead of restating it as a blocker.\n\n"
                "Return only the revised execution contract.\n\n"
                + buildOriginalTaskBlock(s_) + "\n\n"
                "Your assignment from Erasmus:\n" + it->second.assignment + "\n\n"
                + buildLaneStateBlockForWorker(s_, worker_id) + "\n\n"
                "Fenrus review:\n" + it->second.fenrus_review + "\n\n"
                "Current sub-plan:\n" + it->second.plan +
                buildOptionalEranaAdvisory(s_, { "task", worker_id });
            routePromptToAgent(worker_id, revise_prompt, false, worker_id + "-plan-revise");
            updateAgentStatus(worker_id, "planning");
            syncWorkstreamStatus(worker_id, "needs_rework", "Fenrus requested a stronger execution contract");
            rebuildInspectionState();
            return;
        }
    }

    if (!it->second.fenrus_review_complete) {
        updateAgentStatus(worker_id, "planning");
        return;
    }

    ReviewDecision fenrus_decision = parseReviewDecision(
        it->second.fenrus_review, "decision: approve", "decision: revise");
    if (fenrus_decision == ReviewDecision::Unknown) {
        updateAgentStatus(worker_id, "planning");
        return;
    }

    it->second.execute_directly = workerPlanExecutesDirectly(it->second.plan);
    it->second.planned_subworker_count = parsePlannedSubworkerCount(it->second.plan);
    updateWorkerLaneState(s_, worker_id, [&](WorkerSubplanState::LaneStateSnapshot& lane_state) {
        lane_state.current_round = std::max(1, it->second.review_round + 1);
        lane_state.round_objective = laneRoundObjectiveFor(lane_state.current_round);
        lane_state.verification_target =
            "Deliver the owned lane and run the focused verification promised in the approved execution structure.";
        lane_state.convergence_status = "needs_rework";
    });
    if (!subplanHasLaunchableStructure(it->second)) {
        routePromptToAgent(
            worker_id,
            "Your approved worker structure is still not launchable by Team App. "
            "Rewrite it so it is structurally valid.\n\n"
            "Use either `EXECUTION_MODE: DIRECT` with a short execution outline, or `SUBWORKER_COUNT: <1-3>` followed by that many concrete subworker sections.\n\n"
            + buildOriginalTaskBlock(s_) + "\n\n"
            "Your assignment from Erasmus:\n" + it->second.assignment + "\n\n"
            "Current structure:\n" + it->second.plan,
            false,
            worker_id + "-plan-revise-structure");
        updateAgentStatus(worker_id, "planning");
        syncWorkstreamStatus(worker_id, "needs_rework", "execution contract was not structurally launchable");
        rebuildInspectionState();
        return;
    }

    if (const auto workstream_id = workstreamIdForAgent(worker_id); !workstream_id.empty()) {
        auto ws_it = s_.workstreams.find(workstream_id);
        if (ws_it != s_.workstreams.end()) {
            ws_it->second.execution_contract = it->second.plan;
            ws_it->second.ready_to_schedule = true;
            ws_it->second.meta.status = "ready";
            ws_it->second.meta.updated_tick = delegate_ ? delegate_->currentTickMs() : ws_it->second.meta.updated_tick;
            ws_it->second.meta.latest_reviewer_note = it->second.fenrus_review;
        }
    }

    if (it->second.execute_directly || it->second.planned_subworker_count <= 0) {
        launchWorkerExecution(worker_id);
        return;
    }

    launchSubworkersFor(worker_id);
}

void TeamWorkflowController::launchWorkerExecution(const std::string& worker_id) {
    auto it = s_.worker_subplan_states.find(worker_id);
    if (it == s_.worker_subplan_states.end()) {
        return;
    }

    TreeAgent* worker = findTreeAgentMutable(s_.tree_agents, worker_id);
    if (worker) {
        worker->children.clear();
    }
    it->second.execute_directly = true;
    it->second.subworkers_launched = false;
    if (delegate_) {
        delegate_->onTreeRefreshNeeded();
        delegate_->onTerminalTabsChanged();
    }

    const bool serial_shared_file_lane = isExplicitSerialSharedFileContributionTask(s_);
    if (serial_shared_file_lane && delegate_) {
        delegate_->setAgentReasoningEffortOverride(worker_id, "low");
    }
    const std::string operational_guidance = isExactCommandOperationalTask(s_)
        ? "This is an exact-command operational lane. Run the assigned command yourself before you answer. "
          "Do not restate the numbered plan, do not return `WORKER_COUNT`, and do not tell Erasmus or Fenrus what they should do next. "
          "Your reply must contain only observed execution facts from your lane, including the owned output file name plus concrete values such as line count, last line, timestamp, and final hash. "
          "If execution fails or the file is missing, say that plainly with the exact command outcome instead of pretending the plan executed. "
        : std::string{};
    const std::string serial_shared_file_guidance = serial_shared_file_lane
        ? "This is an explicit serial shared-file contribution lane. Only perform your own assigned contribution. "
          "Do not coordinate the remaining workers, do not summarize the whole staged task, do not return `WORKER_COUNT`, "
          "and do not report a global blocker just because later workers depend on your output. "
          "If you completed your assigned line or append step, report only that concrete contribution plus the updated shared-file state needed to verify it, "
          "such as the file name, current line count, and the exact line you added. "
        : std::string{};
    const std::string dependency_guidance = serial_shared_file_lane
        ? "Treat later workers as normal downstream consumers of your output, not as a blocker for your own completion.\n\n"
        : "If your plan names dependencies, complete the independent work first and clearly call out any remaining blocked step.\n\n";

    std::string prompt;
    if (serial_shared_file_lane) {
        const std::string project_path = !trimCopy(s_.target_project_path).empty()
            ? s_.target_project_path
            : pathToUtf8(extractWorkOnlyInPathLocal(s_.current_task_utf8).value_or(std::filesystem::path{}));
        const auto expected_lines = expectedSerialSharedFileLineCountForWorker(worker_id);
        const std::string file_name = extractCreatedBacktickFilenameLocal(s_.current_task_utf8);
        prompt =
            "You are " + promptIdentityForAgent(worker_id) + " inside Wizard Team App.\n"
            "Work only in: " + project_path + "\n\n"
            "This is a serial shared-file micro-lane. Do only your assigned create/append step now.\n"
            "Do not plan, do not summarize the team task, do not coordinate other workers, and do not return `WORKER_COUNT`.\n"
            "The assigned line text is authoritative. Write exactly that line, then verify the shared file state.\n"
            "Return exactly this format and nothing else:\n"
            "FILE: " + file_name + "\n"
            "COUNT: " + (expected_lines ? std::to_string(*expected_lines) : "<current non-empty line count>") + "\n"
            "LINE: <exact line you added>\n\n"
            "Assignment:\n" + it->second.assignment + "\n\n"
            "Approved execution structure:\n" + it->second.plan;
    } else {
        prompt =
            "You are " + promptIdentityForAgent(worker_id) + " inside Wizard Team App. "
            "Execute your assignment directly in the target project instead of spawning subworkers. "
            "Finish the work end-to-end yourself, run the targeted verification needed to defend the result, and report only concrete completed outcomes. "
            "When Erasmus already gave you exact commands, output paths, or expected file contents, follow that contract directly instead of broadening the task into exploratory repo work. "
            + dependency_guidance
            + operational_guidance
            + serial_shared_file_guidance + "\n\n"
            + buildOriginalTaskBlock(s_) + "\n\n"
            "Your assignment from Erasmus:\n" + it->second.assignment + "\n\n"
            "Approved execution structure:\n" + it->second.plan +
            buildLaneStateBlockForWorker(s_, worker_id) +
            buildOptionalEranaAdvisory(s_, { "task", worker_id });
    }
    routePromptToAgent(worker_id, prompt, false, worker_id + "-task");
    updateWorkerLaneState(s_, worker_id, [&](WorkerSubplanState::LaneStateSnapshot& lane_state) {
        lane_state.current_round =
            std::max(1, 1 + s_.worker_redirects_without_progress[worker_id]);
        lane_state.round_objective = laneRoundObjectiveFor(lane_state.current_round);
        lane_state.convergence_status = "needs_rework";
    });
    if (hasPendingResume(worker_id)) {
        updateAgentStatus(worker_id, "paused");
        syncWorkstreamStatus(worker_id, "paused", "worker launch paused before the runtime could start");
    } else {
        updateAgentStatus(worker_id, "working");
        syncWorkstreamStatus(worker_id, "working", "worker is executing directly");
    }
    if (const auto task_id = taskNodeIdForAgent(worker_id); !task_id.empty()) {
        auto task_it = s_.task_nodes.find(task_id);
        if (task_it != s_.task_nodes.end()) {
            task_it->second.meta.status = "working";
            task_it->second.meta.updated_tick = delegate_ ? delegate_->currentTickMs() : task_it->second.meta.updated_tick;
            task_it->second.execution_mode = "direct";
            task_it->second.instruction = it->second.plan;
        }
    }
    rebuildInspectionState();
}

void TeamWorkflowController::launchSubworkersFor(const std::string& worker_id) {
    auto it = s_.worker_subplan_states.find(worker_id);
    if (it == s_.worker_subplan_states.end()) {
        return;
    }

    if (it->second.planned_subworker_count <= 0) {
        launchWorkerExecution(worker_id);
        return;
    }

    TreeAgent* worker = findTreeAgentMutable(s_.tree_agents, worker_id);
    if (worker) {
        worker->children.clear();
        for (int index = 1; index <= it->second.planned_subworker_count; ++index) {
            TreeAgent child;
            child.id = subworkerIdFor(worker_id, index);
            // Label is a wstring in TreeAgent; build from utf8 helper.
            std::string label_utf8 = subworkerLabelForUtf8(worker_id, index);
            child.label.assign(label_utf8.begin(), label_utf8.end());
            child.role = "subworker";
            child.status = "waiting";
            worker->children.push_back(std::move(child));
        }
    }

    it->second.subworkers_launched = true;
    it->second.execute_directly = false;
    if (delegate_) {
        delegate_->onTreeRefreshNeeded();
        delegate_->onTerminalTabsChanged();
    }
    updateAgentStatus(worker_id, "supervising");
    syncWorkstreamStatus(worker_id, "working", "worker launched helper child tasks");
    if (const auto task_id = taskNodeIdForAgent(worker_id); !task_id.empty()) {
        auto task_it = s_.task_nodes.find(task_id);
        if (task_it != s_.task_nodes.end()) {
            task_it->second.meta.status = "working";
            task_it->second.meta.updated_tick = delegate_ ? delegate_->currentTickMs() : task_it->second.meta.updated_tick;
            task_it->second.execution_mode = "helper_tasks";
            task_it->second.helper_requested = true;
            task_it->second.instruction = it->second.plan;
        }
    }

    for (int index = 1; index <= it->second.planned_subworker_count; ++index) {
        std::string child_id = subworkerIdFor(worker_id, index);
        std::string section = extractSubworkerSection(it->second.plan, index);
        if (section.empty()) {
            section =
                "Take ownership of the concrete part of " + worker_id +
                "'s assignment that best matches " + child_id + ".";
        }

        // Classify task complexity and assign per-subworker model via delegate.
        std::string recommended = classifySubworkerComplexity(section, it->second.assignment);
        if (!recommended.empty() && delegate_) {
            std::string current_model = delegate_->agentCurrentModel(child_id);
            if (current_model != recommended) {
                delegate_->setAgentModelOverride(child_id, recommended);
            }
            bool is_light = (recommended.find("sonnet") != std::string::npos);
            if (is_light) {
                ++s_.token_metrics.subworker_light_model_launches;
            } else {
                ++s_.token_metrics.subworker_strong_model_launches;
            }
        }

        std::string prompt =
            "You are " + promptIdentityForAgent(child_id) + " inside Wizard Team App. "
            "Execute your subtask directly in the target project. "
            "Do the work, verify the result with a direct check, then summarize the concrete changes you made. "
            "Only claim exact properties if you explicitly verified them.\n\n"
            + buildOriginalTaskBlock(s_) + "\n\n"
            "Your parent worker assignment:\n" + it->second.assignment + "\n\n"
            "Approved worker sub-plan:\n" + it->second.plan + "\n\n"
            "Your subworker section:\n" + section +
            buildOptionalEranaAdvisory(s_, { "task", worker_id, child_id });
        routePromptToAgent(child_id, prompt, false, child_id + "-task");
        updateAgentStatus(child_id, "working");

        TaskNode task;
        task.id = nextWorkflowObjectId("task");
        task.agent_id = child_id;
        task.parent_workstream_id = workstreamIdForAgent(worker_id);
        task.parent_task_id = taskNodeIdForAgent(worker_id);
        task.instruction = section;
        task.execution_mode = "helper_task";
        task.helper_requested = true;
        task.meta.owner = child_id;
        task.meta.status = "working";
        task.meta.created_tick = delegate_ ? delegate_->currentTickMs() : 0;
        task.meta.updated_tick = task.meta.created_tick;
        task.meta.source_phase = workflowPhaseLabel(s_.phase);
        task.meta.approval_policy = "parent_worker_review";
        task.meta.retry_policy = "bounded_rework";
        task.meta.latest_rationale = section;
        s_.task_nodes[task.id] = std::move(task);
    }
    rebuildInspectionState();
}

void TeamWorkflowController::recordCompletionReview(const std::string& subject_id,
                                                     const std::string& reviewer_id,
                                                     const std::string& response,
                                                     const std::string& tag) {
    auto it = s_.completion_review_states.find(subject_id);
    if (it == s_.completion_review_states.end()) {
        return;
    }

    CompletionReviewState& state = it->second;
    int response_round = parseReviewRoundFromTag(tag);
    if (state.active_review_round > 0 &&
        response_round > 0 &&
        response_round != state.active_review_round) {
        return;
    }

    // Clear exponential cooldown — a real review response arrived.
    s_.review_recovery_next_tick.erase(subject_id);
    s_.review_recovery_attempts.erase(subject_id);

    auto subject_label_utf8 = [&]() -> std::string {
        if (const TreeAgent* agent = findTreeAgent(s_.tree_agents, subject_id)) {
            return toUtf8(agent->label);
        }
        return displayNameForAgentIdUtf8(subject_id);
    };

    auto finalize_approved = [&]() {
        s_.worker_finished[subject_id] = true;
        upsertCompletionReviewGate(subject_id, false, "approved",
                                   "blocking review accepted the completed result");
        s_.completion_review_states.erase(subject_id);
        s_.review_recovery_next_tick.erase(subject_id);
        s_.review_recovery_attempts.erase(subject_id);
        updateAgentStatus(subject_id, "done");
        if (delegate_) {
            delegate_->restoreAgentVisibleStatus(reviewer_id);
        }
        markRelevantSupervisorsDirty(subject_id);
        if (isSubworkerId(subject_id)) {
            if (const auto task_id = taskNodeIdForAgent(subject_id); !task_id.empty()) {
                auto task_it = s_.task_nodes.find(task_id);
                if (task_it != s_.task_nodes.end()) {
                    task_it->second.meta.status = "approved";
                    task_it->second.result = s_.last_completed_response[subject_id];
                    task_it->second.meta.updated_tick = delegate_ ? delegate_->currentTickMs() : task_it->second.meta.updated_tick;
                }
            }
            std::string parent_worker = parentWorkerIdForSubworker(subject_id);
            if (!parent_worker.empty() && areAllSubworkersDone(parent_worker)) {
                onSubworkersDone(parent_worker);
            }
            rebuildInspectionState();
            return;
        }

        if (const auto workstream_id = workstreamIdForAgent(subject_id); !workstream_id.empty()) {
            auto ws_it = s_.workstreams.find(workstream_id);
            if (ws_it != s_.workstreams.end()) {
                ws_it->second.accepted = true;
                ws_it->second.meta.status = "approved";
                ws_it->second.meta.updated_tick = delegate_ ? delegate_->currentTickMs() : ws_it->second.meta.updated_tick;
                ws_it->second.meta.latest_reviewer_note = "Fenrus approved the workstream result";
            }
        }
        ++s_.workers_done;
        if (s_.workers_done >= s_.active_worker_count) {
            onWorkersDone();
        } else {
            scheduleExecutionWork("completion_review_approved");
        }
    };

    auto request_rework = [&](const std::string& requester_label_utf8, const std::string& review_text) {
        CompletionReviewState& state = it->second;
        if (state.review_round >= kMaxReviewRounds) {
            s_.pending_agent_resumes.erase(subject_id);
            if (delegate_) {
                delegate_->onChatLine(ChatLineRole::Error, "System",
                    requester_label_utf8 + " still requested revisions for " + subject_label_utf8() +
                        " after " + std::to_string(kMaxReviewRounds) +
                        " review rounds. Team App is proceeding with the latest result so supervisors can redirect later.");
            }
            finalize_approved();
            return;
        }

        ++state.review_round;
        state.active_review_round = std::max(1, state.review_round + 1);
        upsertCompletionReviewGate(subject_id, false, "needs_rework",
                                   requester_label_utf8 + " requested more concrete work");
        std::string prompt;
        if (isSubworkerId(subject_id)) {
            std::string parent_worker = parentWorkerIdForSubworker(subject_id);
            auto plan_it = s_.worker_subplan_states.find(parent_worker);
            std::string assignment = plan_it == s_.worker_subplan_states.end() ? std::string{} : plan_it->second.assignment;
            std::string plan = plan_it == s_.worker_subplan_states.end() ? std::string{} : plan_it->second.plan;
            int subworker_index = 0;
            if (size_t dash = subject_id.rfind('-'); dash != std::string::npos) {
                subworker_index = std::max(0, std::atoi(subject_id.substr(dash + 1).c_str()));
            }
            std::string section = (plan_it == s_.worker_subplan_states.end() || subworker_index <= 0)
                ? std::string{}
                : extractSubworkerSection(plan_it->second.plan, subworker_index);

            prompt =
                "You are " + promptIdentityForAgent(subject_id) + " inside Wizard Team App. "
                "Execute your subtask directly in the target project again. "
                "Your previous result was not approved. Improve the work accordingly, verify the corrected result, "
                "and summarize only what you directly completed.\n\n"
                + buildOriginalTaskBlock(s_) + "\n\n"
                "Your parent worker assignment:\n" + assignment + "\n\n"
                "Approved worker sub-plan:\n" + plan + "\n\n"
                "Your subworker section:\n" + section + "\n\n"
                "Previous result:\n" + s_.last_completed_response[subject_id] + "\n\n"
                "Review feedback:\n" + review_text +
                buildOptionalEranaAdvisory(s_, { "task", parent_worker, subject_id });
        } else {
            auto plan_it = s_.worker_subplan_states.find(subject_id);
            std::string assignment = plan_it == s_.worker_subplan_states.end() ? std::string{} : plan_it->second.assignment;
            std::string plan = plan_it == s_.worker_subplan_states.end() ? std::string{} : plan_it->second.plan;

            prompt =
                "You are " + promptIdentityForAgent(subject_id) + " inside Wizard Team App. "
                "Your current result for your worker assignment was not approved before acceptance. "
                "Improve the work for your assignment directly as needed, verify the corrected result, "
                "and return one concise updated result for Erasmus.\n\n"
                + buildOriginalTaskBlock(s_) + "\n\n"
                "Your assignment from Erasmus:\n" + assignment + "\n\n"
                "Approved worker sub-plan:\n" + plan + "\n\n"
                "Previous result:\n" + s_.last_completed_response[subject_id] + "\n\n"
                "Review feedback:\n" + review_text +
                buildOptionalEranaAdvisory(s_, { "task", subject_id });
        }

        routePromptToAgent(subject_id, prompt, false, subject_id + "-rework");
        updateAgentStatus(subject_id, "working");
        if (delegate_) {
            delegate_->restoreAgentVisibleStatus(reviewer_id);
        }
        markRelevantSupervisorsDirty(subject_id);
        if (const auto workstream_id = workstreamIdForAgent(subject_id); !workstream_id.empty()) {
            auto ws_it = s_.workstreams.find(workstream_id);
            if (ws_it != s_.workstreams.end()) {
                ws_it->second.accepted = false;
                ws_it->second.meta.status = "needs_rework";
                ws_it->second.meta.updated_tick = delegate_ ? delegate_->currentTickMs() : ws_it->second.meta.updated_tick;
                ws_it->second.meta.latest_reviewer_note = review_text;
            }
        }
        if (delegate_) {
            delegate_->onChatLine(ChatLineRole::Error, "System",
                requester_label_utf8 + " requested revisions before accepting " + subject_label_utf8() + ".");
        }

        // Escalate subworker model if review was rejected
        if (isSubworkerId(subject_id)) {
            maybeEscalateSubworkerModel(subject_id, "review_rejected", state.review_round);
        }
        rebuildInspectionState();
    };

    if (reviewer_id == state.primary_reviewer) {
        state.primary_review = response;
        state.primary_review_complete = true;
        state.primary_wants_revision = responseRequestsRevision(
            response, "decision: approve", "decision: revise");
        if (state.primary_wants_revision) {
            request_rework(displayNameForAgentIdUtf8(reviewer_id), response);
            return;
        }
        if (!state.secondary_reviewer.empty() && !state.secondary_review_complete) {
            updateAgentStatus(subject_id, "awaiting_review");
            updateAgentStatus(state.secondary_reviewer, "reviewing");
            if (delegate_) {
                delegate_->restoreAgentVisibleStatus(state.primary_reviewer);
            }
            markRelevantSupervisorsDirty(subject_id);
            return;
        }
        if (state.secondary_wants_revision) {
            request_rework(displayNameForAgentIdUtf8(state.secondary_reviewer), state.secondary_review);
            return;
        }
        finalize_approved();
        return;
    }

    if (reviewer_id != state.secondary_reviewer) {
        return;
    }

    state.secondary_review = response;
    state.secondary_review_complete = true;
    state.secondary_wants_revision = responseRequestsRevision(
        response, "decision: approve", "decision: revise");
    if (state.secondary_wants_revision) {
        request_rework(displayNameForAgentIdUtf8(reviewer_id), response);
        return;
    }
    if (!state.primary_review_complete) {
        updateAgentStatus(subject_id, "awaiting_review");
        return;
    }
    if (state.primary_wants_revision) {
        request_rework(displayNameForAgentIdUtf8(state.primary_reviewer), state.primary_review);
        return;
    }
    finalize_approved();
}

bool TeamWorkflowController::maybeEscalateSubworkerModel(
    const std::string& agent_id, const std::string& trigger, int failure_count)
{
    if (s_.subworker_escalation_count[agent_id] >= 1) {
        return false;
    }

    if (!delegate_) {
        return false;
    }

    std::string current_model = delegate_->agentCurrentModel(agent_id);

    // Already on strongest model — nowhere to escalate.
    if (current_model == kSubworkerStrongModel() ||
        current_model.find("opus") != std::string::npos) {
        return false;
    }

    bool should_escalate = false;
    std::string reason;
    if (trigger == "review_rejected") {
        should_escalate = true;
        reason = "review rejected";
    } else if (trigger == "stuck" || trigger == "needs_help") {
        should_escalate = true;
        reason = trigger;
    } else if (trigger == "stalled" && failure_count >= 2) {
        should_escalate = true;
        reason = "stalled " + std::to_string(failure_count) + " times";
    }

    if (!should_escalate) {
        return false;
    }

    std::string old_model = current_model;
    delegate_->setAgentModelOverride(agent_id, kSubworkerStrongModel());

    ++s_.subworker_escalation_count[agent_id];
    ++s_.token_metrics.subworker_escalations;

    delegate_->onChatLine(ChatLineRole::System, "System",
        "Escalated " + displayNameForAgentIdUtf8(agent_id) + " from " + old_model +
            " to " + kSubworkerStrongModel() + " (" + reason + ").");
    return true;
}

void TeamWorkflowController::acceptCompletedResultWithoutReview(
    const std::string& subject_id,
    const std::string& reason,
    const std::string& schedule_reason) {
    s_.worker_finished[subject_id] = true;
    s_.worker_redirects_without_progress[subject_id] = 0;
    s_.worker_transcript_size_at_redirect.erase(subject_id);
    s_.worker_progress_marker_at_redirect.erase(subject_id);
    s_.worker_last_redirect_instruction.erase(subject_id);
    upsertCompletionReviewGate(subject_id, false, "approved", reason);
    s_.completion_review_states.erase(subject_id);
    s_.review_recovery_next_tick.erase(subject_id);
    s_.review_recovery_attempts.erase(subject_id);
    updateAgentStatus(subject_id, "done");
    markRelevantSupervisorsDirty(subject_id);
    if (delegate_ && schedule_reason == "artifact_recovery_accepted") {
        delegate_->onRunLogEvent("artifact_acceptance_promoted_terminal", subject_id);
    }

    if (const auto task_id = taskNodeIdForAgent(subject_id); !task_id.empty()) {
        auto task_it = s_.task_nodes.find(task_id);
        if (task_it != s_.task_nodes.end()) {
            task_it->second.meta.status = "approved";
            task_it->second.result = s_.last_completed_response[subject_id];
            task_it->second.meta.updated_tick =
                delegate_ ? delegate_->currentTickMs() : task_it->second.meta.updated_tick;
        }
    }

    updateWorkerLaneState(s_, subject_id, [&](WorkerSubplanState::LaneStateSnapshot& lane_state) {
        lane_state.current_round = std::max(1, lane_state.current_round);
        lane_state.round_objective = "Verification completed for the owned lane.";
        lane_state.convergence_status = "converged";
        lane_state.open_blocker.clear();
    });

    if (isSubworkerId(subject_id)) {
        std::string parent_worker = parentWorkerIdForSubworker(subject_id);
        if (!parent_worker.empty() && areAllSubworkersDone(parent_worker)) {
            onSubworkersDone(parent_worker);
        }
        rebuildInspectionState();
        return;
    }

    if (const auto workstream_id = workstreamIdForAgent(subject_id); !workstream_id.empty()) {
        auto ws_it = s_.workstreams.find(workstream_id);
        if (ws_it != s_.workstreams.end()) {
            ws_it->second.accepted = true;
            ws_it->second.meta.status = "approved";
            ws_it->second.meta.updated_tick =
                delegate_ ? delegate_->currentTickMs() : ws_it->second.meta.updated_tick;
            ws_it->second.meta.latest_reviewer_note = reason;
        }
    }

    int completed_workers = 0;
    for (const auto& worker_id : activeWorkerIds(s_)) {
        if (s_.worker_finished[worker_id]) {
            ++completed_workers;
        }
    }
    s_.workers_done = completed_workers;
    if (s_.workers_done >= s_.active_worker_count && s_.phase == Phase::Execution) {
        onWorkersDone();
    } else if (s_.phase == Phase::Execution) {
        scheduleExecutionWork(schedule_reason);
    } else {
        rebuildInspectionState();
        if ((s_.phase == Phase::Synthesis || s_.phase == Phase::Validation) &&
            !hasActiveWorkerTurn(s_, delegate_)) {
            (void)ensurePhaseCriticalTurnActive();
        }
    }
}

bool TeamWorkflowController::promoteExactCommandArtifactAcceptanceIfReady(
    const std::string& subject_id,
    const std::string& reason,
    const std::string& schedule_reason,
    unsigned long long server_wait_ms) {
    if (!isExactCommandOperationalTask(s_) || !isPrimaryWorkerId(subject_id)) {
        return false;
    }
    auto subplan_it = s_.worker_subplan_states.find(subject_id);
    if (subplan_it == s_.worker_subplan_states.end() ||
        !subplan_it->second.execute_directly ||
        subplan_it->second.subworkers_launched ||
        subplan_it->second.synthesis_started) {
        return false;
    }
    auto recovered = buildRecoveredWorkerResultFromArtifact(
        s_, subject_id, subplan_it->second, server_wait_ms);
    if (!recovered) {
        return false;
    }
    s_.last_completed_response[subject_id] = *recovered;
    if (delegate_) {
        delegate_->onChatLine(
            ChatLineRole::Dim,
            "System",
            displayNameForAgentIdUtf8(subject_id) +
                " owned artifact satisfies the exact-command lane. Team App marked the lane accepted and cleared any stale review state.");
        delegate_->requestEranaCommentary(
            subject_id + "-artifact-accepted",
            promptIdentityForAgent(subject_id) + " artifact result accepted",
            *recovered,
            "This exact-command worker result was verified from the owned output artifact. Offer only optional risk notes.");
    }
    acceptCompletedResultWithoutReview(subject_id, reason, schedule_reason);
    return true;
}

bool TeamWorkflowController::promoteSerialSharedFileAcceptanceIfReady(
    const std::string& subject_id,
    const std::string& reason,
    const std::string& schedule_reason) {
    if (!isExplicitSerialSharedFileContributionTask(s_) || !isPrimaryWorkerId(subject_id)) {
        return false;
    }
    auto recovered = buildRecoveredSharedFileContributionResultFromArtifact(s_, subject_id);
    if (!recovered) {
        return false;
    }
    s_.last_completed_response[subject_id] = *recovered;
    if (delegate_) {
        delegate_->onChatLine(
            ChatLineRole::Dim,
            "System",
            displayNameForAgentIdUtf8(subject_id) +
                " owned shared-file artifact still satisfies the lane. Team App marked it accepted and cleared the stale state.");
    }
    acceptCompletedResultWithoutReview(subject_id, reason, schedule_reason);
    return true;
}

bool TeamWorkflowController::maybeAcceptLightweightCreativeContribution(
    const std::string& subject_id,
    const std::string& response,
    const std::string& reason,
    const std::string& schedule_reason) {
    if (!isLightweightCreativeTurnTakingTask(s_, subject_id)) {
        return false;
    }
    auto contribution = extractConcreteCreativeContribution(response);
    if (!contribution) {
        return false;
    }
    s_.last_completed_response[subject_id] = *contribution;
    if (delegate_) {
        delegate_->onChatLine(
            ChatLineRole::Dim,
            "System",
            displayNameForAgentIdUtf8(subject_id) +
                " returned a concrete owned creative contribution, so Team App accepted that lane without a blocking per-worker completion review.");
    }
    acceptCompletedResultWithoutReview(subject_id, reason, schedule_reason);
    return true;
}

void TeamWorkflowController::onSubworkersDone(const std::string& worker_id) {
    auto it = s_.worker_subplan_states.find(worker_id);
    if (it == s_.worker_subplan_states.end() || it->second.synthesis_started) {
        return;
    }

    it->second.synthesis_started = true;
    updateAgentStatus(worker_id, "synthesizing");
    syncWorkstreamStatus(worker_id, "synthesizing", "worker is synthesizing helper-task results");

    std::ostringstream outputs;
    for (const auto& child_id : directChildAgentIds(worker_id)) {
        outputs << "=== " << child_id << " ===\n"
                << s_.last_completed_response[child_id] << "\n\n";
    }

    std::string prompt =
        "You are " + promptIdentityForAgent(worker_id) + " inside Wizard Team App. "
        "Synthesize your subworker results into one concise report for Erasmus. "
        "State what was completed for your assignment, what you directly verified, and any remaining risk. "
        "Only claim facts supported by the subworker outputs.\n\n"
        + buildOriginalTaskBlock(s_) + "\n\n"
        "Your assignment from Erasmus:\n" + it->second.assignment + "\n\n"
        "Subworker outputs:\n" + outputs.str() +
        buildOptionalEranaAdvisory(s_, { "task", worker_id });
    routePromptToAgent(worker_id, prompt, false, worker_id + "-synthesis");
    updateAgentStatus(worker_id, "synthesizing");
}

void TeamWorkflowController::onWorkersDone() {
    if (s_.phase != Phase::Execution || s_.run_mode != TeamRunMode::Full || !s_.synthesis_result.empty()) {
        return;
    }

    // Do not advance to synthesis if any worker or subworker still has a pending completion review.
    for (const auto& [subject_id, state] : s_.completion_review_states) {
        if (!s_.worker_finished[subject_id]) {
            return;
        }
    }

    setPhase(Phase::Synthesis, "workers_done");
    s_.oversight_round = 0;
    if (delegate_) {
        delegate_->onChatLine(ChatLineRole::Dim, "System",
            "All worker task prompts completed. Erasmus is synthesizing the results.");
        delegate_->onStatusBarUpdate(0, "Synthesis phase");
    }
    updateAgentStatus("erasmus", leaderBaselineStatus("erasmus"));
    updateAgentStatus("fenrus", leaderBaselineStatus("fenrus"));
    rebuildInspectionState();

    if (hasActiveWorkerTurn(s_, delegate_)) {
        if (delegate_) {
            delegate_->onChatLine(
                ChatLineRole::Dim,
                "System",
                "Waiting for worker turns to finish draining before launching Erasmus synthesis.");
        }
        return;
    }

    std::string prompt = buildFinalSynthesisPrompt(s_);
    routePromptToAgent("erasmus", prompt, false, "erasmus-synthesis");
}

bool TeamWorkflowController::demoteToExecutionPhase(const std::string& reason,
                                                     const std::string& message_utf8) {
    if (s_.run_mode != TeamRunMode::Full ||
        (s_.phase != Phase::Synthesis && s_.phase != Phase::Validation)) {
        return false;
    }

    s_.synthesis_result.clear();
    s_.validation_result.clear();
    s_.oversight_round = 0;
    setPhase(Phase::Execution, reason);
    if (delegate_) {
        delegate_->onStatusBarUpdate(0, "Execution phase");
    }
    updateAgentStatus("erasmus", leaderBaselineStatus("erasmus"));
    updateAgentStatus("fenrus", leaderBaselineStatus("fenrus"));
    if (!message_utf8.empty() && delegate_) {
        delegate_->onChatLine(ChatLineRole::Error, "System", message_utf8);
    }
    return true;
}

void TeamWorkflowController::onSynthesisDone(const std::string& synthesis) {
    if (s_.phase != Phase::Synthesis) {
        return;
    }

    setPhase(Phase::Validation, "synthesis_done");
    s_.oversight_round = 0;
    s_.synthesis_result = synthesis;
    s_.synthesis_agent_id = "erasmus";
    s_.validation_agent_id = "fenrus";
    updateAgentStatus("erasmus", leaderBaselineStatus("erasmus"));
    updateAgentStatus("fenrus", leaderBaselineStatus("fenrus"));
    rebuildInspectionState();
    if (delegate_) {
        delegate_->onChatLine(ChatLineRole::Dim, "System",
            "Fenrus is validating Erasmus's synthesis against the worker output.");
        delegate_->onStatusBarUpdate(0, "Validation phase");
    }

    std::string prompt = buildFinalValidationPrompt(s_, synthesis);
    routePromptToAgent("fenrus", prompt, false, "fenrus-validation");
}

void TeamWorkflowController::launchSimpleExecution() {
    s_.workers_launched = true;
    s_.plan_recovery_attempts = 0;
    setPhase(Phase::Execution, "simple_execution_started");
    s_.oversight_round = 0;

    const bool preset_pair =
        (s_.simple_execution_agent == "erasmus" || s_.simple_execution_agent == "fenrus") &&
        (s_.simple_supervisor_agent == "erasmus" || s_.simple_supervisor_agent == "fenrus") &&
        s_.simple_execution_agent != s_.simple_supervisor_agent;
    if (!preset_pair) {
        static thread_local std::mt19937 rng(std::random_device{}());
        std::uniform_int_distribution<int> toss(0, 1);
        bool erasmus_executes = toss(rng) == 0;
        s_.simple_execution_agent = erasmus_executes ? "erasmus" : "fenrus";
        s_.simple_supervisor_agent = erasmus_executes ? "fenrus" : "erasmus";
    }
    s_.synthesis_agent_id = s_.simple_execution_agent;
    s_.validation_agent_id = s_.simple_supervisor_agent;
    s_.worker_finished[s_.simple_execution_agent] = false;
    s_.worker_finished[s_.simple_supervisor_agent] = false;

    updateAgentStatus("erasmus", leaderBaselineStatus("erasmus"));
    updateAgentStatus("fenrus", leaderBaselineStatus("fenrus"));

    std::string executor_label = s_.simple_execution_agent == "erasmus" ? "Erasmus" : "Fenrus";
    std::string supervisor_label = s_.simple_supervisor_agent == "erasmus" ? "Erasmus" : "Fenrus";
    if (delegate_) {
        delegate_->onChatLine(ChatLineRole::Dim, "System",
            (preset_pair
                 ? executor_label + " executes the task while " + supervisor_label + " supervises."
                 : "Simple mode coin flip: " + executor_label + " executes the task while " + supervisor_label + " supervises."));
        delegate_->onStatusBarUpdate(0, "Execution phase");
    }

    routePromptToAgent(s_.simple_execution_agent, buildSimpleExecutionPrompt(s_), false,
        "simple-execution-" + s_.simple_execution_agent);
}

void TeamWorkflowController::launchAgentExecution() {
    s_.workers_launched = true;
    s_.plan_recovery_attempts = 0;
    setPhase(Phase::Execution, "agent_execution_started");
    s_.oversight_round = 0;
    s_.simple_execution_agent = "erasmus";
    s_.simple_supervisor_agent = "fenrus";
    s_.synthesis_agent_id = "erasmus";
    s_.validation_agent_id = "fenrus";
    s_.worker_finished[s_.simple_execution_agent] = false;
    s_.worker_finished["fenrus"] = false;

    updateAgentStatus("erasmus", leaderBaselineStatus("erasmus"));
    updateAgentStatus("fenrus", leaderBaselineStatus("fenrus"));

    if (delegate_) {
        delegate_->onChatLine(
            ChatLineRole::Dim,
            "System",
            "Agent mode is active. Erasmus will execute directly and Fenrus will comment on the final result.");
        delegate_->onStatusBarUpdate(0, "Execution phase");
    }

    routePromptToAgent("erasmus", buildAgentExecutionPrompt(s_), false, "agent-execution-erasmus");
}

void TeamWorkflowController::onSimpleExecutionDone(const std::string& executor_id,
                                                   const std::string& result) {
    s_.synthesis_result = result;
    s_.synthesis_agent_id = executor_id;
    s_.worker_finished[executor_id] = false;
    updateAgentStatus(executor_id, "awaiting_review");

    setPhase(Phase::Validation, "simple_execution_done");
    s_.oversight_round = 0;
    s_.validation_agent_id = s_.simple_supervisor_agent;
    updateAgentStatus("erasmus", leaderBaselineStatus("erasmus"));
    updateAgentStatus("fenrus", leaderBaselineStatus("fenrus"));
    if (delegate_) {
        delegate_->onChatLine(ChatLineRole::Dim, "System",
            displayNameForAgentIdUtf8(s_.simple_supervisor_agent) +
            " is validating the executor's result in simple mode.");
        delegate_->onStatusBarUpdate(0, "Validation phase");
    }

    routePromptToAgent(s_.simple_supervisor_agent,
        buildSimpleValidationPrompt(s_, executor_id, result), false,
        s_.simple_supervisor_agent + "-validation");
}

void TeamWorkflowController::requestValidationRework(const std::string& reviewer_id,
                                                     const std::string& review_text) {
    const std::string rework_agent = synthesisAgentId();
    if (rework_agent.empty()) {
        if (delegate_) {
            delegate_->onChatLine(ChatLineRole::Error, "System",
                displayNameForAgentIdUtf8(reviewer_id) +
                    " rejected the final result, but Team App could not identify who should rework it.");
        }
        return;
    }

    const std::string previous_result =
        s_.run_mode == TeamRunMode::Full
            ? s_.synthesis_result
            : (s_.last_completed_response.contains(rework_agent)
                   ? s_.last_completed_response[rework_agent]
                   : s_.synthesis_result);

    s_.validation_result.clear();
    s_.oversight_round = 0;
    if (s_.run_mode == TeamRunMode::Full) {
        setPhase(Phase::Synthesis, "validation_rework_requested");
        s_.synthesis_agent_id = rework_agent;
    } else {
        setPhase(Phase::Execution, "validation_rework_requested");
        s_.synthesis_agent_id = rework_agent;
        s_.worker_finished[rework_agent] = false;
    }

    updateAgentStatus("erasmus", leaderBaselineStatus("erasmus"));
    updateAgentStatus("fenrus", leaderBaselineStatus("fenrus"));
    if (delegate_) {
        delegate_->onChatLine(ChatLineRole::Error, "System",
            displayNameForAgentIdUtf8(reviewer_id) +
                " requested revisions before the run can finish. Reopening work for " +
                displayNameForAgentIdUtf8(rework_agent) + ".");
        delegate_->onStatusBarUpdate(0,
            s_.run_mode == TeamRunMode::Full ? "Synthesis phase" : "Execution phase");
    }

    routePromptToAgent(rework_agent,
        buildValidationReworkPrompt(s_, rework_agent, previous_result, review_text),
        false,
        "validation-rework-" + rework_agent);
}

void TeamWorkflowController::startCompletionReview(const std::string& subject_id) {
    if (subject_id.empty()) {
        return;
    }
    if (!completedResultIsReviewable(s_, subject_id)) {
        return;
    }

    std::string subject_label_utf8;
    if (const TreeAgent* agent = findTreeAgent(s_.tree_agents, subject_id)) {
        subject_label_utf8 = toUtf8(agent->label);
    } else {
        subject_label_utf8 = displayNameForAgentIdUtf8(subject_id);
    }
    demoteToExecutionPhase(
        "completion_review_reopened",
        subject_label_utf8 + " re-entered completion review before the run finished. Returned to execution.");

    CompletionReviewState& state = s_.completion_review_states[subject_id];
    state.primary_review.clear();
    state.secondary_review.clear();
    state.active_review_round = std::max(1, state.review_round + 1);
    state.primary_review_complete = false;
    state.secondary_review_complete = false;
    state.primary_wants_revision = false;
    state.secondary_wants_revision = false;

    if (isSubworkerId(subject_id)) {
        state.primary_reviewer = parentWorkerIdForSubworker(subject_id);
        state.secondary_reviewer.clear();
        if (state.primary_reviewer.empty()) {
            s_.completion_review_states.erase(subject_id);
            return;
        }
    } else if (isPrimaryWorkerId(subject_id)) {
        state.primary_reviewer = "fenrus";
        state.secondary_reviewer.clear();
    } else {
        s_.completion_review_states.erase(subject_id);
        return;
    }

    upsertCompletionReviewGate(subject_id, true, "pending",
                               "waiting for the blocking completion reviewer");

    if (const auto workstream_id = workstreamIdForAgent(subject_id); !workstream_id.empty()) {
        auto ws_it = s_.workstreams.find(workstream_id);
        if (ws_it != s_.workstreams.end()) {
            ws_it->second.accepted = false;
            ws_it->second.meta.status = "reviewing";
            ws_it->second.meta.updated_tick =
                delegate_ ? delegate_->currentTickMs() : ws_it->second.meta.updated_tick;
            ws_it->second.meta.latest_rationale = "waiting for blocking completion review";
        }
    }
    if (const auto task_id = taskNodeIdForAgent(subject_id); !task_id.empty()) {
        auto task_it = s_.task_nodes.find(task_id);
        if (task_it != s_.task_nodes.end()) {
            task_it->second.meta.status = "reviewing";
            task_it->second.meta.updated_tick =
                delegate_ ? delegate_->currentTickMs() : task_it->second.meta.updated_tick;
        }
    }

    const bool reviewer_already_busy = delegate_->agentHasActiveOrPendingTurn(state.primary_reviewer);
    bool review_dispatched = false;
    if (!reviewer_already_busy) {
        std::string prompt = buildCompletionReviewPrompt(s_, subject_id, state.primary_reviewer, &state);
        review_dispatched = routePromptToAgent(
            state.primary_reviewer,
            prompt,
            false,
            withReviewRoundTag(subject_id + "-review-by-" + state.primary_reviewer, state.active_review_round));
    }
    updateAgentStatus(subject_id, "awaiting_review");
    const bool effective_reviewer_turn =
        review_dispatched || reviewer_already_busy ||
        completionReviewHasEffectiveReviewerTurn(s_, delegate_, subject_id);
    if (effective_reviewer_turn) {
        if (isSubworkerId(subject_id)) {
            updateAgentStatus(state.primary_reviewer, "reviewing_subworkers");
        } else if (isLeaderId(state.primary_reviewer)) {
            updateAgentStatus(state.primary_reviewer, "reviewing");
        }
    } else if (hasPendingResume(state.primary_reviewer)) {
        updateAgentStatus(state.primary_reviewer, "paused");
    }
    markRelevantSupervisorsDirty(subject_id);
    rebuildInspectionState();
}

// ── Prompt routing (Step 5c) ───────────────────────────────────

bool TeamWorkflowController::routePromptToAgent(
    const std::string& agent_id, const std::string& prompt,
    bool add_chat_notice, const std::string& tag_prefix) {
    if (agent_id.empty() || trimCopy(prompt).empty() || !delegate_) {
        return false;
    }

    const TreeAgent* agent = findTreeAgent(s_.tree_agents, agent_id);
    std::string role = agent ? agent->role : "worker";
    std::string cwd = s_.target_project_path.empty() ? "." : s_.target_project_path;
    std::string tag = nextTag(tag_prefix.empty() ? agent_id : tag_prefix);
    bool fresh_context = usesFreshReviewContext(tag);
    bool prioritize = startsWith(tag, "manual-");

    ++s_.token_metrics.total_agent_calls;

    bool dispatched = delegate_->dispatchPromptToRuntime(
        agent_id, prompt, tag, role, cwd, fresh_context, prioritize);

    if (!dispatched) {
        if (isEranaId(agent_id)) {
            delegate_->onChatLine(ChatLineRole::Dim, kEranaId,
                "Gemini unavailable: failed to start or queue the advisory request.");
            updateAgentStatus(agent_id, "waiting");
        } else {
            // Build PendingResume for retry.
            bool is_review_critical = tag.find("-review-by-") != std::string::npos ||
                tag.find("-rework") != std::string::npos;
            unsigned long long now_tick = delegate_->currentTickMs();

            std::string cli = s_.cli_preset_label;
            std::string detail = trimCopy(delegate_->lastRuntimeDispatchFailureDetail(agent_id));
            if (s_.trust_status == "prompt_required") {
                detail = cli + " startup is blocked until project trust is approved.";
            } else if (s_.trust_status == "denied") {
                detail = cli + " startup is blocked because project trust was denied.";
            } else if (s_.trust_status == "write_failed") {
                detail = cli + " startup is blocked because Team App could not write the trusted project entry.";
            } else if (s_.mcp_status == "missing_codex" || s_.mcp_status == "missing_claude") {
                detail = cli + " CLI was not found on this system.";
            } else if (s_.mcp_status == "missing_bridge") {
                detail = cli + " startup could not complete because the MCP bridge was not found.";
            } else if (s_.mcp_status == "bridge_rebuild_failed") {
                detail = cli + " startup could not complete because Wizard bridge repair failed.";
            } else {
                if (detail.empty()) {
                    detail = cli + " startup could not complete.";
                }
            }
            const bool retry_allowed =
                shouldAutoRetryLauncherStartupFailure(s_.trust_status, s_.mcp_status, detail);
            const bool automatic_retry =
                retry_allowed &&
                !looksLikeProviderCapacityFailure(detail) &&
                (looksLikeRecoverableCliExecFailure(detail) || is_review_critical || retry_allowed);

            if (automatic_retry) {
                dispatched = delegate_->dispatchPromptToRuntime(
                    agent_id, prompt, tag, role, cwd, fresh_context, prioritize);
                if (dispatched) {
                    s_.pending_agent_resumes.erase(agent_id);
                    detail.clear();
                }
            }

            if (!dispatched) {
                PendingResume pending{
                    .prompt = prompt,
                    .tag = tag,
                    .detail = detail,
                    .wait_for_network = false,
                    .automatic_retry = automatic_retry,
                    .resume_attempts = 0,
                    .queued_tick = now_tick,
                    .next_retry_tick = automatic_retry ? (now_tick + automaticResumeRetryDelayMs(0)) : 0,
                };
                if (auto it = s_.pending_agent_resumes.find(agent_id); it != s_.pending_agent_resumes.end()) {
                    pending.resume_attempts = it->second.resume_attempts;
                    pending.queued_tick = it->second.queued_tick;
                }
                s_.pending_agent_resumes[agent_id] = std::move(pending);
                updateAgentStatus(agent_id, "paused");

                std::string label = agent ? toUtf8(agent->label) : displayNameForAgentIdUtf8(agent_id);
                delegate_->onChatLine(ChatLineRole::Error, "System",
                    label + " paused before " + cli + " could start. " + detail);
                return false;
            }
        }
    }

    s_.pending_agent_resumes.erase(agent_id);

    // Status updates based on agent type.
    if (isEranaId(agent_id)) {
        updateAgentStatus(agent_id, "commenting");
    } else if (isLeaderId(agent_id)) {
        // In Phase::Complete, leaderBaselineStatus returns "complete" — but the
        // CLI is actually running a follow-up prompt right now. Show "working"
        // so the user sees the agent is active. The tag is always user-driven
        // in this phase (manual-followup-*), and handleCompletedPrompt resets
        // back to "complete" via leaderBaselineStatus when the response lands.
        if (s_.phase == Phase::Complete) {
            updateAgentStatus(agent_id, "working");
        } else {
            updateAgentStatus(agent_id, leaderBaselineStatus(agent_id));
        }
    } else if (isPrimaryWorkerId(agent_id)) {
        auto state_it = s_.worker_subplan_states.find(agent_id);
        if (state_it != s_.worker_subplan_states.end()) {
            if (auto review_it = s_.completion_review_states.find(agent_id);
                review_it != s_.completion_review_states.end() &&
                (!review_it->second.primary_review_complete ||
                 (review_it->second.primary_review_complete &&
                  !review_it->second.primary_wants_revision &&
                  !review_it->second.secondary_reviewer.empty() &&
                  !review_it->second.secondary_review_complete))) {
                updateAgentStatus(agent_id, "awaiting_review");
            } else if (s_.worker_finished[agent_id]) {
                updateAgentStatus(agent_id, "done");
            } else if (state_it->second.synthesis_started) {
                updateAgentStatus(agent_id, "synthesizing");
            } else if (state_it->second.subworkers_launched) {
                updateAgentStatus(agent_id, "supervising");
            } else {
                updateAgentStatus(agent_id, "planning");
            }
        } else {
            updateAgentStatus(agent_id, "working");
        }
    } else {
        updateAgentStatus(agent_id, "working");
    }

    delegate_->onTerminalAgentRouted(agent_id);

    if (add_chat_notice) {
        std::string label = agent ? toUtf8(agent->label) : displayNameForAgentIdUtf8(agent_id);
        delegate_->onChatLine(ChatLineRole::Dim, "System", "Routed prompt to " + label + ".");
    }
    return true;
}

// ── Completed prompt dispatch (Step 5c) ────────────────────────

void TeamWorkflowController::handleCompletedPrompt(
    const std::string& base_id, const std::string& tag, const std::string& response) {
    if (isPrimaryWorkerId(base_id) &&
        (startsWith(tag, base_id + "-task") || startsWith(tag, base_id + "-synthesis") ||
         startsWith(tag, base_id + "-rework") || startsWith(tag, base_id + "-redirect") ||
        startsWith(tag, base_id + "-permission-retry")) &&
        isExplicitSerialSharedFileContributionTask(s_) &&
        s_.worker_finished[base_id]) {
        if (delegate_) {
            delegate_->onChatLine(
                ChatLineRole::Dim,
                "System",
                displayNameForAgentIdUtf8(base_id) +
                    " returned after its shared-file contribution had already been accepted from the verified artifact. Team App kept the verified artifact result.");
        }
        rebuildInspectionState();
        if ((s_.phase == Phase::Execution || s_.phase == Phase::Synthesis ||
             s_.phase == Phase::Validation) &&
            !hasActiveWorkerTurn(s_, delegate_)) {
            if (s_.phase == Phase::Execution &&
                s_.workers_done >= s_.active_worker_count &&
                s_.completion_review_states.empty() &&
                s_.synthesis_result.empty()) {
                onWorkersDone();
            } else {
                (void)ensurePhaseCriticalTurnActive();
            }
        }
        return;
    }

    if (isPrimaryWorkerId(base_id) &&
        (startsWith(tag, base_id + "-task") || startsWith(tag, base_id + "-synthesis") ||
         startsWith(tag, base_id + "-rework") || startsWith(tag, base_id + "-redirect") ||
        startsWith(tag, base_id + "-permission-retry")) &&
        isExactCommandOperationalTask(s_) &&
        s_.worker_finished[base_id] &&
        (!hasConcreteOperationalEvidence(response) ||
         looksLikeOperationalInProgressReply(response))) {
        if (delegate_) {
            delegate_->onChatLine(
                ChatLineRole::Dim,
                "System",
                displayNameForAgentIdUtf8(base_id) +
                    " returned a late partial reply after its artifact had already been verified. Team App kept the verified artifact result.");
        }
        rebuildInspectionState();
        if ((s_.phase == Phase::Execution || s_.phase == Phase::Synthesis ||
             s_.phase == Phase::Validation) &&
            !hasActiveWorkerTurn(s_, delegate_)) {
            if (s_.phase == Phase::Execution &&
                s_.workers_done >= s_.active_worker_count &&
                s_.completion_review_states.empty() &&
                s_.synthesis_result.empty()) {
                onWorkersDone();
            } else {
                (void)ensurePhaseCriticalTurnActive();
            }
        }
        return;
    }

    s_.last_completed_response[base_id] = response;
    s_.pending_agent_resumes.erase(base_id);

    ChatLineRole color_role = ChatLineRole::Worker;
    if (base_id == "erasmus") color_role = ChatLineRole::Erasmus;
    else if (base_id == "fenrus") color_role = ChatLineRole::Fenrus;
    else if (isEranaId(base_id)) color_role = ChatLineRole::Erana;

    std::string label;
    if (const TreeAgent* agent = findTreeAgent(s_.tree_agents, base_id)) {
        label = toUtf8(agent->label);
    } else {
        label = displayNameForAgentIdUtf8(base_id);
    }

    // ── Tag-based dispatch ──────────────────────────────────────

    if (startsWith(tag, "erasmus-plan") || startsWith(tag, "erasmus-adjust")) {
        s_.plan_revision_prompt_pending = false;
        s_.erasmus_plan = response;
        s_.erasmus_history += "\n" + response;
        delegate_->onChatLine(ChatLineRole::Erasmus, "Erasmus", response, true);
        const PlannedTeamComposition composition = parsePlannedTeamComposition(response);
        if (s_.run_mode == TeamRunMode::Full) {
            if (composition == PlannedTeamComposition::Solo) {
                if (delegate_) {
                    delegate_->onChatLine(
                        ChatLineRole::Error,
                        "System",
                        "Full mode rejected a `TEAM_COMPOSITION: SOLO` fallback. Rewrite the plan as a team plan with `WORKER_COUNT: 1` or higher, beginning with `Worker 1`, while Fenrus remains the blocking reviewer.",
                        true);
                }
            } else if (composition == PlannedTeamComposition::Peer) {
                if (delegate_) {
                    delegate_->onChatLine(
                        ChatLineRole::Error,
                        "System",
                        "Full mode rejected a `TEAM_COMPOSITION: PEER` fallback. Rewrite the plan as a worker plan with `WORKER_COUNT: 1` or higher so Worker 1 executes and Fenrus remains the blocking reviewer.",
                        true);
                }
            }
        }
        const PlanStructureDiagnostics diagnostics = analyzePlanStructure(response);
        if (!diagnostics.issues.empty() && s_.run_mode == TeamRunMode::Full) {
            std::ostringstream detail;
            for (const auto& issue : diagnostics.issues) {
                detail << "- " << issue << "\n";
            }
            delegate_->onChatLine(
                ChatLineRole::Error,
                "System",
                "Team App needs one structural rewrite before Fenrus reviews the plan:\n" +
                    trimCopy(detail.str()),
                true);
            routePromptToAgent(
                "erasmus",
                buildStructuralPlanRepairPrompt(s_, response, diagnostics),
                false,
                "erasmus-adjust-structure");
            updateAgentStatus("erasmus", leaderBaselineStatus("erasmus"));
            return;
        }
        if (s_.run_mode == TeamRunMode::Agent) {
            s_.plan_review_pending = false;
            delegate_->requestEranaCommentary(
                startsWith(tag, "erasmus-adjust") ? "revised-plan" : "initial-plan",
                startsWith(tag, "erasmus-adjust") ? "Erasmus revised plan" : "Erasmus initial plan",
                response);
            if (!s_.workers_launched) {
                launchAgentExecution();
            }
            return;
        }
        s_.plan_review_pending = true;
        rebuildPlanWorkflowGraph(response);
        upsertReviewGateForPlan(true, "pending", "waiting for Fenrus's blocking plan review");
        updateAgentStatus("erasmus", leaderBaselineStatus("erasmus"));
        delegate_->requestEranaCommentary(
            startsWith(tag, "erasmus-adjust") ? "revised-plan" : "initial-plan",
            startsWith(tag, "erasmus-adjust") ? "Erasmus revised plan" : "Erasmus initial plan",
            response);
        // Phase G G5 — Fenrus plan-review bypass. When the gate is on AND
        // the plan passes structural checks, synthesize Fenrus's
        // DECISION: EXECUTE response in C++ instead of paying for a full
        // Claude round-trip. The synthesized response feeds the same
        // handler that processes a real Fenrus reply (this method itself,
        // tag-routed below at the "fenrus-review" branch), so all
        // downstream state transitions stay consistent.
        if (team_app::isFenrusBypassEnabled() && team_app::isPlanStructurallyValid(s_.erasmus_plan)) {
            updateAgentStatus("fenrus", leaderBaselineStatus("fenrus"));
            handleCompletedPrompt(
                "fenrus",
                "fenrus-review",
                "DECISION: EXECUTE\n\n[Synthetic Fenrus bypass: plan structurally valid; "
                "WIZARD_TEAM_APP_FENRUS_BYPASS=1.]");
            return;
        }
        std::string review_prompt = buildFenrusPlanReviewPrompt(s_);
        routePromptToAgent("fenrus", review_prompt, false, "fenrus-review");
        updateAgentStatus("fenrus", leaderBaselineStatus("fenrus"));
        return;
    }

    if ((startsWith(tag, "worker-") && tag.find("-plan") != std::string::npos) ||
        (startsWith(tag, "worker-") && tag.find("-plan-revise") != std::string::npos)) {
        std::string worker_id = primaryWorkerIdFromTag(tag);
        if (!worker_id.empty()) {
            auto& state = s_.worker_subplan_states[worker_id];
            state.plan = response;
            state.execute_directly = workerPlanExecutesDirectly(response);
            state.planned_subworker_count = parsePlannedSubworkerCount(response);
            state.active_review_round = 0;
            state.erasmus_review.clear();
            state.fenrus_review.clear();
            state.erasmus_review_complete = false;
            state.fenrus_review_complete = false;
            state.erasmus_wants_revision = false;
            state.fenrus_wants_revision = false;
            delegate_->onChatLine(color_role, label, response, true);
            if (const auto workstream_id = workstreamIdForAgent(worker_id);
                !workstream_id.empty()) {
                auto ws_it = s_.workstreams.find(workstream_id);
                if (ws_it != s_.workstreams.end()) {
                    ws_it->second.execution_contract = response;
                    ws_it->second.ready_to_schedule = true;
                    ws_it->second.meta.updated_tick = delegate_ ? delegate_->currentTickMs() : ws_it->second.meta.updated_tick;
                    ws_it->second.meta.latest_rationale = response;
                    ws_it->second.meta.status = "ready";
                }
            }
            if (const auto task_id = taskNodeIdForAgent(worker_id); !task_id.empty()) {
                auto task_it = s_.task_nodes.find(task_id);
                if (task_it != s_.task_nodes.end()) {
                    task_it->second.instruction = response;
                    task_it->second.execution_mode =
                        state.execute_directly ? "direct" :
                        (state.planned_subworker_count > 0 ? "helper_tasks" : "direct");
                    task_it->second.meta.updated_tick = delegate_ ? delegate_->currentTickMs() : task_it->second.meta.updated_tick;
                    task_it->second.meta.latest_rationale = response;
                    task_it->second.meta.status = "ready";
                }
            }
            updateAgentStatus(worker_id, "planning");
            delegate_->requestEranaCommentary(
                worker_id + (tag.find("-plan-revise") != std::string::npos ? "-revised-subplan" : "-subplan"),
                promptIdentityForAgent(worker_id) +
                    (tag.find("-plan-revise") != std::string::npos ? " revised sub-plan" : " sub-plan"),
                response,
                "Worker assignment:\n" + state.assignment);
            scheduleExecutionWork("worker_execution_contract_ready");
            return;
        }
    }

    if (startsWith(tag, "erasmus-review-") && tag.find("-subplan") != std::string::npos) {
        std::string worker_id = primaryWorkerIdFromTag(tag);
        if (!worker_id.empty()) {
            auto& state = s_.worker_subplan_states[worker_id];
            int response_round = parseReviewRoundFromTag(tag);
            if (state.active_review_round > 0 &&
                response_round > 0 &&
                response_round != state.active_review_round) {
                return;
            }
            state.erasmus_review = response;
            ReviewDecision decision = parseReviewDecision(
                response, "decision: approve", "decision: revise");
            state.erasmus_review_complete = decision != ReviewDecision::Unknown;
            state.erasmus_wants_revision = decision == ReviewDecision::Revise;
            delegate_->onChatLine(ChatLineRole::Erasmus, "Erasmus", response, true);
            updateAgentStatus("erasmus", leaderBaselineStatus("erasmus"));
            if (decision == ReviewDecision::Unknown) {
                updateAgentStatus(worker_id, "planning");
                delegate_->onChatLine(ChatLineRole::Error, "System",
                    "Erasmus review for " + displayNameForAgentIdUtf8(worker_id) +
                    " was not actionable. Keeping the worker in planning until the review returns DECISION: APPROVE or DECISION: REVISE.",
                    true);
                return;
            }
            finishWorkerSubplanReview(worker_id);
            return;
        }
    }

    if (startsWith(tag, "fenrus-review-") && tag.find("-subplan") != std::string::npos) {
        std::string worker_id = primaryWorkerIdFromTag(tag);
        if (!worker_id.empty()) {
            auto& state = s_.worker_subplan_states[worker_id];
            int response_round = parseReviewRoundFromTag(tag);
            if (state.active_review_round > 0 &&
                response_round > 0 &&
                response_round != state.active_review_round) {
                return;
            }
            state.fenrus_review = response;
            ReviewDecision decision = parseReviewDecision(
                response, "decision: approve", "decision: revise");
            state.fenrus_review_complete = decision != ReviewDecision::Unknown;
            state.fenrus_wants_revision = decision == ReviewDecision::Revise;
            delegate_->onChatLine(ChatLineRole::Fenrus, "Fenrus", response, true);
            updateAgentStatus("fenrus", leaderBaselineStatus("fenrus"));
            if (decision == ReviewDecision::Unknown) {
                updateAgentStatus(worker_id, "planning");
                delegate_->onChatLine(ChatLineRole::Error, "System",
                    "Fenrus review for " + displayNameForAgentIdUtf8(worker_id) +
                    " was not actionable. Keeping the worker in planning until the review returns DECISION: APPROVE or DECISION: REVISE.",
                    true);
                return;
            }
            finishWorkerSubplanReview(worker_id);
            return;
        }
    }

    if (std::string review_subject = reviewSubjectIdFromTag(tag); !review_subject.empty()) {
        delegate_->onChatLine(color_role, label, response);
        if (isLeaderId(base_id)) {
            updateAgentStatus(base_id, leaderBaselineStatus(base_id));
        } else {
            delegate_->restoreAgentVisibleStatus(base_id);
        }
        recordCompletionReview(review_subject, base_id, response, tag);
        return;
    }

    if (startsWith(tag, "fenrus-review")) {
        s_.fenrus_history += "\n" + response;
        delegate_->onChatLine(ChatLineRole::Fenrus, "Fenrus", response, true);
        s_.plan_review_pending = false;
        updateAgentStatus("fenrus", leaderBaselineStatus("fenrus"));
        const ReviewDecision decision =
            parseReviewDecision(response, "decision: execute", "decision: revise");
        const bool wants_revision = decision == ReviewDecision::Revise;
        upsertReviewGateForPlan(false,
                                wants_revision ? "needs_rework" : "approved",
                                tailExcerpt(response, 1200));
        if (wants_revision) {
            const bool revision_prompt_active =
                delegate_->agentHasTagActiveOrQueued("erasmus", "erasmus-adjust") ||
                delegate_->agentHasActiveOrPendingTurn("erasmus");
            if (s_.review_round >= maxPlanReviewRounds()) {
                delegate_->onChatLine(ChatLineRole::Error, "System",
                    "Fenrus still requested revisions after " +
                    std::to_string(maxPlanReviewRounds()) +
                    " plan review rounds. Team App is keeping the run in planning and queuing another Erasmus revision instead of forcing execution.");
                delegate_->onStateAuditIssue(
                    "Plan Review Limit Rejected",
                    revision_prompt_active
                        ? "Fenrus still requested revisions after the configured plan review limit, but an existing Erasmus revision was already queued or active. Team App kept the run in planning without duplicating the prompt."
                        : "Fenrus still requested revisions after the configured plan review limit. Team App kept the run in planning and queued another Erasmus revision instead of forcing execution.");
            }
            setPhase(Phase::Planning, "plan_rejected");
            ++s_.review_round;
            if (!revision_prompt_active) {
                routePromptToAgent("erasmus", buildPlanRevisionPrompt(s_), false, "erasmus-adjust");
            }
            updateAgentStatus("erasmus", leaderBaselineStatus("erasmus"));
        } else if (!s_.workers_launched) {
            if (s_.run_mode == TeamRunMode::Simple) {
                launchSimpleExecution();
            } else {
                spawnWorkers(s_.erasmus_plan);
            }
        }
        return;
    }

    if (startsWith(tag, "simple-execution-")) {
        delegate_->onChatLine(color_role, label, response);
        onSimpleExecutionDone(base_id, response);
        return;
    }

    if (startsWith(tag, "agent-execution-")) {
        delegate_->onChatLine(color_role, label, response);
        s_.synthesis_result = response;
        s_.synthesis_agent_id = base_id;
        s_.worker_finished[base_id] = false;
        setPhase(Phase::Validation, "agent_execution_done");
        s_.validation_agent_id = "fenrus";
        updateAgentStatus("erasmus", leaderBaselineStatus("erasmus"));
        updateAgentStatus("fenrus", leaderBaselineStatus("fenrus"));
        if (delegate_) {
            delegate_->onChatLine(ChatLineRole::Dim, "System",
                "Fenrus is reviewing Erasmus's final result.");
            delegate_->onStatusBarUpdate(0, "Validation phase");
        }
        routePromptToAgent("fenrus",
            buildFinalValidationPrompt(s_, response), false,
            "fenrus-validation");
        return;
    }

    if (isSubworkerId(base_id) && startsWith(tag, base_id + "-")) {
        delegate_->onChatLine(color_role, label, response);
        // Auto-nudge: if the agent self-censored a file edit due to a wrong
        // permission assumption, send a correction instead of starting review
        // on incomplete work.
        if (looksLikePermissionSelfCensoring(response) &&
            !startsWith(tag, base_id + "-permission-retry")) {
            delegate_->onChatLine(ChatLineRole::Dim, "System",
                displayNameForAgentIdUtf8(base_id) +
                " skipped a file edit due to a false permission concern. Sending correction.");
            std::string nudge =
                "CORRECTION: You have --dangerously-skip-permissions active. "
                "All file reads, writes, edits, and bash commands are auto-approved. "
                "The file edit(s) you skipped or deferred ARE permitted. "
                "Please complete them now.";
            routePromptToAgent(base_id, nudge, false, base_id + "-permission-retry");
            return;
        }
        delegate_->requestEranaCommentary(
            base_id + "-review",
            promptIdentityForAgent(base_id) + " completed result under worker review",
            response,
            "This subworker result is entering worker review. Offer only optional optimization, code-quality, or verification suggestions.");
        s_.worker_finished[base_id] = false;
        startCompletionReview(base_id);
        return;
    }

    if (isPrimaryWorkerId(base_id) &&
        (startsWith(tag, base_id + "-task") || startsWith(tag, base_id + "-synthesis") || startsWith(tag, base_id + "-rework") ||
         startsWith(tag, base_id + "-redirect") || startsWith(tag, base_id + "-permission-retry") ||
         startsWith(tag, base_id + "-serial-shared-file-retry"))) {
        delegate_->onChatLine(color_role, label, response);
        // Auto-nudge: same permission self-censoring correction for primary workers.
        if (looksLikePermissionSelfCensoring(response) &&
            !startsWith(tag, base_id + "-permission-retry")) {
            delegate_->onChatLine(ChatLineRole::Dim, "System",
                displayNameForAgentIdUtf8(base_id) +
                " skipped a file edit due to a false permission concern. Sending correction.");
            std::string nudge =
                "CORRECTION: You have --dangerously-skip-permissions active. "
                "All file reads, writes, edits, and bash commands are auto-approved. "
                "The file edit(s) you skipped or deferred ARE permitted. "
                "Please complete them now.";
            routePromptToAgent(base_id, nudge, false, base_id + "-permission-retry");
            return;
        }
        if (isExactCommandOperationalTask(s_) &&
            (!hasConcreteOperationalEvidence(response) ||
             looksLikeOperationalInProgressReply(response))) {
            if (promoteExactCommandArtifactAcceptanceIfReady(
                    base_id,
                    "Team App verified the exact-command output artifact and accepted the lane without a redundant retry or review turn",
                    "artifact_recovery_accepted")) {
                return;
            }
        }
        if (exactOperationalResultNeedsRetry(s_, response) &&
            !startsWith(tag, base_id + "-operational-retry")) {
            delegate_->onChatLine(
                ChatLineRole::Error,
                "System",
                displayNameForAgentIdUtf8(base_id) +
                    " returned a plan-style reply instead of concrete execution evidence. Re-running that lane before review.");
            std::string retry_prompt =
                "Your last reply restated the execution plan instead of reporting observed execution facts. "
                "Do the lane now. Return only the owned output file, exact command outcome, line count, last line, timestamp, and final hash that you directly observed. "
                "Do not include `WORKER_COUNT`, numbered instructions, Fenrus review notes, or a plan for Erasmus.";
            routePromptToAgent(base_id, retry_prompt, false, base_id + "-operational-retry");
            if (hasPendingResume(base_id)) {
                updateAgentStatus(base_id, "paused");
                syncWorkstreamStatus(base_id, "paused", "worker retry paused before the runtime could start");
            } else {
                updateAgentStatus(base_id, "working");
                syncWorkstreamStatus(base_id, "working", "worker is re-running after returning plan text instead of execution evidence");
            }
            rebuildInspectionState();
            return;
        }
        std::string completion_response = response;
        const bool artifact_recovery_tag = tag.find("-task-artifact-recovery") != std::string::npos;
        bool artifact_recovered = artifact_recovery_tag;
        if (isExactCommandOperationalTask(s_)) {
            auto subplan_it = s_.worker_subplan_states.find(base_id);
            if (subplan_it != s_.worker_subplan_states.end()) {
                if (auto recovered = buildRecoveredWorkerResultFromArtifact(
                        s_, base_id, subplan_it->second, 0)) {
                    completion_response = *recovered;
                    s_.last_completed_response[base_id] = completion_response;
                    artifact_recovered = true;
                    delegate_->onChatLine(
                        ChatLineRole::Dim,
                        "System",
                        displayNameForAgentIdUtf8(base_id) +
                            " owned artifact satisfied the exact-command lane, so Team App verified the completed artifact facts before review.");
                }
            }
        }
        if (artifact_recovered && isExactCommandOperationalTask(s_)) {
            s_.last_completed_response[base_id] = completion_response;
            delegate_->onChatLine(
                ChatLineRole::Dim,
                "System",
                displayNameForAgentIdUtf8(base_id) +
                    " artifact evidence satisfied the exact-command lane, so Team App accepted it without launching another reviewer turn.");
            delegate_->requestEranaCommentary(
                base_id + "-artifact-accepted",
                promptIdentityForAgent(base_id) + " artifact result accepted",
                completion_response,
                "This exact-command worker result was verified from the owned output artifact. Offer only optional risk notes.");
            acceptCompletedResultWithoutReview(
                base_id,
                "Team App verified the exact-command output artifact and accepted the lane without a redundant review turn",
                "artifact_recovery_accepted");
            return;
        }
        if (auto verified = buildVerifiedSharedFileContributionResultFromStructuredReply(
                s_, base_id, completion_response)) {
            s_.last_completed_response[base_id] = *verified;
            delegate_->onChatLine(
                ChatLineRole::Dim,
                "System",
                displayNameForAgentIdUtf8(base_id) +
                    " returned a shared-file reply that matches the owned artifact exactly, so Team App accepted it without a redundant per-line review turn.");
            delegate_->requestEranaCommentary(
                base_id + "-artifact-accepted",
                promptIdentityForAgent(base_id) + " structured shared-file result accepted",
                *verified,
                "This serial shared-file worker result was verified from the worker reply plus the owned artifact. Offer only optional risk notes.");
            acceptCompletedResultWithoutReview(
                base_id,
                "Team App verified the shared-file worker reply against the owned artifact and accepted the lane without a redundant per-line review turn",
                "serial_shared_file_accepted");
            return;
        }
        if (auto recovered = buildRecoveredSharedFileContributionResultFromArtifact(s_, base_id)) {
            s_.last_completed_response[base_id] = *recovered;
            delegate_->onChatLine(
                ChatLineRole::Dim,
                "System",
                displayNameForAgentIdUtf8(base_id) +
                    " shared-file artifact matches the exact progress for this serial lane, so Team App accepted it without a redundant per-line review turn.");
            delegate_->requestEranaCommentary(
                base_id + "-artifact-accepted",
                promptIdentityForAgent(base_id) + " artifact result accepted",
                *recovered,
                "This serial shared-file worker result was verified from the owned artifact. Offer only optional risk notes.");
            acceptCompletedResultWithoutReview(
                base_id,
                "Team App verified the shared-file artifact progress for this serial lane and accepted it without a redundant per-line review turn",
                "serial_shared_file_accepted");
            return;
        }
        if (isExplicitSerialSharedFileContributionTask(s_)) {
            const int retry_count = s_.worker_redirects_without_progress[base_id];
            if (retry_count < kMaxRedirectsWithoutProgress) {
                delegate_->onChatLine(
                    ChatLineRole::Error,
                    "System",
                    displayNameForAgentIdUtf8(base_id) +
                        " returned before the shared file showed the owned line-count progress. Re-running that lane before review.");
                routePromptToAgent(
                    base_id,
                    buildSerialSharedFileNoProgressRetryPrompt(s_, base_id, response),
                    false,
                    base_id + "-serial-shared-file-retry-" + std::to_string(retry_count + 1));
                ++s_.worker_redirects_without_progress[base_id];
                updateWorkerLaneState(s_, base_id, [&](WorkerSubplanState::LaneStateSnapshot& lane_state) {
                    lane_state.current_round = std::min(3, std::max(2, lane_state.current_round + 1));
                    lane_state.round_objective = laneRoundObjectiveFor(lane_state.current_round);
                    lane_state.convergence_status = "needs_rework";
                    lane_state.open_blocker =
                        "Previous reply did not advance the owned shared-file line count.";
                });
                if (hasPendingResume(base_id)) {
                    updateAgentStatus(base_id, "paused");
                    syncWorkstreamStatus(base_id, "paused", "shared-file retry paused before the runtime could start");
                } else {
                    updateAgentStatus(base_id, "working");
                    syncWorkstreamStatus(base_id, "working", "worker is re-running because the shared file did not advance");
                }
                rebuildInspectionState();
                return;
            }
        }
        if (maybeAcceptLightweightCreativeContribution(
                base_id,
                completion_response,
                "Team App accepted the worker's concrete creative contribution without a blocking per-worker completion review",
                "lightweight_creative_accepted")) {
            return;
        }
        if (isLightweightCreativeTurnTakingTask(s_, base_id)) {
            const int retry_count = s_.worker_redirects_without_progress[base_id];
            if (retry_count < kMaxRedirectsWithoutProgress) {
                delegate_->onChatLine(
                    ChatLineRole::Error,
                    "System",
                    displayNameForAgentIdUtf8(base_id) +
                        " returned narration or intent text instead of the owned line. Re-running that creative lane before review.");
                std::string retry_prompt =
                    "Return only the single concrete line or short contribution you directly own for this turn. "
                    "Do not explain what you will do, do not narrate process, and do not include plan text. "
                    "Write the actual line now.";
                routePromptToAgent(
                    base_id,
                    retry_prompt,
                    false,
                    base_id + "-creative-retry-" + std::to_string(retry_count + 1));
                ++s_.worker_redirects_without_progress[base_id];
                updateWorkerLaneState(s_, base_id, [&](WorkerSubplanState::LaneStateSnapshot& lane_state) {
                    lane_state.current_round = std::min(3, std::max(2, lane_state.current_round + 1));
                    lane_state.round_objective = laneRoundObjectiveFor(lane_state.current_round);
                    lane_state.convergence_status = "needs_rework";
                    lane_state.open_blocker =
                        "Previous reply described intent instead of returning the owned creative contribution.";
                });
                if (hasPendingResume(base_id)) {
                    updateAgentStatus(base_id, "paused");
                    syncWorkstreamStatus(base_id, "paused", "creative retry paused before the runtime could start");
                } else {
                    updateAgentStatus(base_id, "working");
                    syncWorkstreamStatus(base_id, "working", "worker is re-running because the owned creative contribution was not returned");
                }
                rebuildInspectionState();
                return;
            }
        }
        delegate_->requestEranaCommentary(
            base_id + "-review",
            promptIdentityForAgent(base_id) + " completed result under leader review",
            completion_response,
            "This worker result is entering leader review. Offer only optional optimization, code-quality, or verification suggestions.");
        s_.worker_finished[base_id] = false;
        startCompletionReview(base_id);
        return;
    }

    if (startsWith(tag, "erasmus-synthesis")) {
        delegate_->onChatLine(ChatLineRole::Erasmus, "Erasmus", response);
        onSynthesisDone(response);
        return;
    }

    if (startsWith(tag, "validation-rework-")) {
        delegate_->onChatLine(color_role, label, response);
        if (s_.run_mode == TeamRunMode::Full) {
            onSynthesisDone(response);
            return;
        }
        if (s_.run_mode == TeamRunMode::Simple) {
            onSimpleExecutionDone(base_id, response);
            return;
        }
        s_.synthesis_result = response;
        s_.synthesis_agent_id = base_id;
        s_.worker_finished[base_id] = false;
        setPhase(Phase::Validation, "agent_validation_rework_done");
        s_.validation_agent_id = "fenrus";
        updateAgentStatus("erasmus", leaderBaselineStatus("erasmus"));
        updateAgentStatus("fenrus", leaderBaselineStatus("fenrus"));
        if (delegate_) {
            delegate_->onChatLine(ChatLineRole::Dim, "System",
                "Fenrus is re-validating Erasmus's revised final result.");
            delegate_->onStatusBarUpdate(0, "Validation phase");
        }
        routePromptToAgent("fenrus",
            buildFinalValidationPrompt(s_, response), false,
            "fenrus-validation");
        return;
    }

    if (startsWith(tag, "fenrus-validation") || startsWith(tag, "erasmus-validation")) {
        delegate_->onChatLine(color_role, label, response);
        s_.validation_agent_id = base_id;
        if (responseRequestsRevision(response, "verdict: pass", "verdict: fail")) {
            requestValidationRework(base_id, response);
            return;
        }
        delegate_->onValidationDone(response);
        return;
    }

    if (startsWith(tag, "Erana-comment-")) {
        std::string trimmed_response = trimCopy(response);
        std::vector<std::string> scopes = eranaScopesFromCommentTag(tag);
        bool unavailable = startsWith(toLowerCopy(trimmed_response), "gemini unavailable:");
        if (!trimmed_response.empty() && !unavailable) {
            for (const auto& scope : scopes) {
                s_.erana_advice_by_scope[scope] = trimmed_response;
                if (scope == "task" || scope == "plan" || scope == "synthesis") {
                    markSupervisorDirty("erasmus");
                    markSupervisorDirty("fenrus");
                } else if (isPrimaryWorkerId(scope) || isSubworkerId(scope)) {
                    markRelevantSupervisorsDirty(scope);
                }
            }
        }
        if (!trimmed_response.empty()) {
            delegate_->onChatLine(unavailable ? ChatLineRole::Dim : ChatLineRole::Erana,
                kEranaId, trimmed_response, true);
        }
        updateAgentStatus(kEranaId, "waiting");
        delegate_->dispatchInitialErasmusPlanIfReady(true);
        return;
    }

    if (startsWith(tag, "manual-followup-erasmus")) {
        auto decision = parseFollowUpDecision(response);
        std::string reply = decision && !trimCopy(decision->reply).empty()
            ? decision->reply : trimCopy(response);
        bool plan_phase = s_.phase == Phase::Planning;
        if (!reply.empty()) {
            delegate_->onChatLine(ChatLineRole::Erasmus, "Erasmus", reply, plan_phase);
        }

        bool peer_note_sent = false;
        int interventions = 0;
        if (decision) {
            if (decision->mode == FollowUpActionMode::Start && s_.phase == Phase::Complete &&
                !trimCopy(decision->detail).empty()) {
                appendFollowUpItem("user", "start", "run", s_.session_id, "expand",
                                   "erasmus", decision->detail, true, 100);
                delegate_->startCompletedSessionFollowUpTask(decision->detail);
                rebuildInspectionState();
                return;
            } else if (decision->mode == FollowUpActionMode::Defer && !trimCopy(decision->detail).empty()) {
                s_.deferred_follow_up_notes.push_back(decision->detail);
                appendFollowUpItem("user", "defer", "run", s_.session_id, "defer",
                                   "erasmus", decision->detail, false, 50);
                delegate_->onChatLine(ChatLineRole::Dim, "System",
                    "Erasmus queued a deferred follow-up for after the current plan completes.", true);
            } else if (decision->mode == FollowUpActionMode::Adjust) {
                std::vector<std::string> targets = teamChatDirectiveTargetIds();
                appendFollowUpItem("user", "adjust", "run", s_.session_id, "redirect",
                                   "erasmus",
                                   trimCopy(decision->detail).empty() ? reply : decision->detail,
                                   false, 90);
                for (const auto& directive : parseSupervisorDirectives(response, targets)) {
                    if (directive.mode == SupervisorDirectiveMode::Continue) {
                        continue;
                    }
                    const std::string scope_id = workstreamIdForAgent(directive.worker_id);
                    appendIntervention(
                        "erasmus",
                        scope_id.empty() ? directive.worker_id : scope_id,
                        directive.worker_id,
                        directive.mode == SupervisorDirectiveMode::Stop ? "pause" : "redirect",
                        directive.instruction,
                        "user follow-up adjusted the live run through Erasmus",
                        directive.mode == SupervisorDirectiveMode::Stop,
                        90,
                        true);
                }
                interventions = delegate_->applySupervisorDirectivesFromResponse(base_id, response, &targets);
                peer_note_sent = delegate_->applyPeerLeaderNote(base_id, response);
                if (interventions > 0) {
                    delegate_->onChatLine(ChatLineRole::Dim, "System",
                        "Erasmus adjusted the active implementation in response to the user follow-up.");
                }
                if (!targets.empty()) {
                    for (const auto& target_id : targets) {
                        markRelevantSupervisorsDirty(target_id);
                    }
                }
            }
        }

        if (isLeaderId(base_id)) {
            updateAgentStatus(base_id, leaderBaselineStatus(base_id));
        }
        if (decision && decision->mode == FollowUpActionMode::Adjust && interventions == 0 && !peer_note_sent) {
            delegate_->onChatLine(ChatLineRole::Dim, "System",
                "Erasmus kept the current implementation after reviewing the follow-up.");
        }
        rebuildInspectionState();
        return;
    }

    if (startsWith(tag, "manual-") || startsWith(tag, "oversight-") ||
        startsWith(tag, "leader-note-")) {
        bool is_oversight_turn =
            startsWith(tag, "oversight-") &&
            (s_.phase == Phase::Execution || s_.phase == Phase::Synthesis || s_.phase == Phase::Validation);
        std::vector<SupervisorDirective> oversight_directives;
        if (is_oversight_turn) {
            oversight_directives = parseSupervisorDirectives(response, superviseeIds(base_id));
        }
        bool plan_related =
            s_.phase == Phase::Planning ||
            (isPrimaryWorkerId(base_id) &&
             s_.worker_subplan_states.contains(base_id) &&
             !s_.worker_subplan_states[base_id].subworkers_launched &&
             !s_.worker_subplan_states[base_id].synthesis_started);
        if (!plan_related && is_oversight_turn) {
            for (const auto& directive : oversight_directives) {
                auto state_it = s_.worker_subplan_states.find(directive.worker_id);
                if (directive.mode != SupervisorDirectiveMode::Continue &&
                    isPrimaryWorkerId(directive.worker_id) &&
                    state_it != s_.worker_subplan_states.end() &&
                    !state_it->second.subworkers_launched &&
                    !state_it->second.synthesis_started &&
                    !s_.worker_finished[directive.worker_id]) {
                    plan_related = true;
                    break;
                }
            }
        }
        delegate_->onChatLine(color_role, label, response, plan_related);
        if (is_oversight_turn) {
            int interventions = 0;
            bool recovered_completion_review = false;
            if (s_.phase == Phase::Execution) {
                interventions = delegate_->applySupervisorDirectivesFromResponse(base_id, response);
            }
            bool peer_note_sent = isLeaderId(base_id) && delegate_->applyPeerLeaderNote(base_id, response);
            if (interventions > 0) {
                delegate_->onChatLine(ChatLineRole::Dim, "System",
                    displayNameForAgentIdUtf8(base_id) + " issued " + std::to_string(interventions) + " supervisory correction(s).");
            }
            if (peer_note_sent) {
                delegate_->onChatLine(ChatLineRole::Dim, "System",
                    displayNameForAgentIdUtf8(base_id) + " also reviewed the other leader's work.");
            }
            if (!oversight_directives.empty() && interventions == 0 && !peer_note_sent) {
                delegate_->onChatLine(ChatLineRole::Dim, "System",
                    displayNameForAgentIdUtf8(base_id) + " supervised the run and kept all current supervisees on CONTINUE.");
            } else if (oversight_directives.empty() && !peer_note_sent) {
                delegate_->onChatLine(ChatLineRole::Error, "System",
                    displayNameForAgentIdUtf8(base_id) + " supervision response was not actionable.");
            }
            if (isLeaderId(base_id) && s_.phase == Phase::Execution) {
                std::vector<std::string> pending_subjects;
                for (const auto& [subject_id, state] : s_.completion_review_states) {
                    auto finished_it = s_.worker_finished.find(subject_id);
                    const bool finished = finished_it != s_.worker_finished.end() && finished_it->second;
                    if (finished) {
                        continue;
                    }
                    if (!state.primary_review_complete && state.primary_reviewer == base_id) {
                        pending_subjects.push_back(subject_id);
                        continue;
                    }
                    if (state.primary_review_complete &&
                        !state.primary_wants_revision &&
                        !state.secondary_review_complete &&
                        state.secondary_reviewer == base_id) {
                        pending_subjects.push_back(subject_id);
                    }
                }
                for (const auto& subject_id : pending_subjects) {
                    recovered_completion_review =
                        ensureCompletionReviewActive(subject_id) || recovered_completion_review;
                }
            }
            if (recovered_completion_review) {
                rebuildInspectionState();
                return;
            }
            if (isLeaderId(base_id)) {
                updateAgentStatus(base_id, leaderBaselineStatus(base_id));
            } else {
                delegate_->restoreAgentVisibleStatus(base_id);
            }
        } else {
            if (isLeaderId(base_id)) {
                updateAgentStatus(base_id, leaderBaselineStatus(base_id));
            } else {
                delegate_->restoreAgentVisibleStatus(base_id);
            }
        }
        return;
    }

    // Default: show the response as a chat line.
    delegate_->onChatLine(color_role, label, response);
}

// ── Review automation (Step 5d) ─────────────────────────────────

bool TeamWorkflowController::ensureSubplanReviewActive(const std::string& worker_id) {
    if (!delegate_) {
        return false;
    }
    auto it = s_.worker_subplan_states.find(worker_id);
    if (it == s_.worker_subplan_states.end()) {
        return false;
    }

    WorkerSubplanState& state = it->second;
    if (s_.worker_finished[worker_id] || state.subworkers_launched || state.synthesis_started) {
        return false;
    }

    ReviewDecision fenrus_decision = parseReviewDecision(
        state.fenrus_review, "decision: approve", "decision: revise");
    if (state.fenrus_review_complete && fenrus_decision == ReviewDecision::Unknown) {
        state.fenrus_review_complete = false;
        state.fenrus_wants_revision = false;
        delegate_->onStateAuditIssue(
            "Recovered Non-Actionable Worker Subplan Review",
            "Discarded Fenrus's saved sub-plan review for `" + worker_id + "` because it did not contain `DECISION: APPROVE` or `DECISION: REVISE`.");
    }

    if (state.plan.empty()) {
        if (!delegate_->agentHasActiveOrPendingTurn(worker_id)) {
            launchWorkerPlanning(worker_id);
            delegate_->onStateAuditIssue(
                "Recovered Missing Worker Planning Turn",
                "Re-launched the missing planning turn for `" + worker_id + "` because execution state existed without an active or pending planning prompt.");
            return true;
        }
        return false;
    }

    if (!subplanHasLaunchableStructure(state)) {
        if (!delegate_->agentHasActiveOrPendingTurn(worker_id)) {
            routePromptToAgent(
                worker_id,
                "Your worker execution contract is present but not structurally launchable by Team App. "
                "Rewrite it so the scheduler can execute it directly.\n\n"
                "Return either `EXECUTION_MODE: DIRECT` with a bounded execution contract or `SUBWORKER_COUNT: <1-3>` with concrete helper-task sections.\n\n"
                + buildOriginalTaskBlock(s_) + "\n\n"
                "Your assignment from Erasmus:\n" + state.assignment + "\n\n"
                "Current execution contract:\n" + state.plan,
                false,
                worker_id + "-plan-revise-structure");
            delegate_->onStateAuditIssue(
                "Recovered Invalid Worker Execution Contract",
                "Reconstructed a worker contract repair turn for `" + worker_id +
                "` because the saved execution contract was not structurally launchable.");
            return true;
        }
        return false;
    }

    const std::string workstream_status = workstreamLifecycleStatusForAgent(s_, worker_id);
    const std::string task_status = taskLifecycleStatusForAgent(s_, worker_id);
    const bool waiting_for_first_launch =
        !delegate_->agentHasActiveOrPendingTurn(worker_id) &&
        !hasPendingResume(worker_id) &&
        !s_.completion_review_states.contains(worker_id) &&
        !s_.last_completed_response.contains(worker_id) &&
        (workstream_status.empty() ||
         workstream_status == "ready" ||
         workstream_status == "planning" ||
         workstream_status == "needs_rework" ||
         task_status == "ready" ||
         task_status == "planning" ||
         task_status == "needs_rework");
    if (!waiting_for_first_launch) {
        return false;
    }

    scheduleExecutionWork("state_audit_scheduler_recovery");
    delegate_->onStateAuditIssue(
        "Recovered Worker Scheduling Transition",
        "Reconstructed the missing worker scheduling transition for `" + worker_id +
        "` after its execution contract was already available.");
    return true;
}

bool TeamWorkflowController::ensureCompletionReviewActive(const std::string& subject_id) {
    if (!delegate_) {
        return false;
    }
    auto it = s_.completion_review_states.find(subject_id);
    if (it == s_.completion_review_states.end()) {
        return false;
    }
    if (s_.worker_finished[subject_id]) {
        clearCompletionReviewTracking(s_, subject_id);
        return true;
    }
    if (!s_.last_completed_response.contains(subject_id)) {
        return false;
    }
    if (completionReviewStateContradictsExecutionStage(s_, subject_id)) {
        clearCompletionReviewTracking(s_, subject_id);
        return true;
    }
    if (maybeAcceptLightweightCreativeContribution(
            subject_id,
            s_.last_completed_response[subject_id],
            "State audit accepted a concrete creative contribution and cleared the stale completion review",
            "lightweight_creative_accepted")) {
        delegate_->onStateAuditIssue(
            "Recovered Lightweight Creative Contribution",
            "Accepted `" + subject_id +
                "` because its completion review was stale but the worker had already returned a concrete owned creative contribution.");
        return true;
    }

    // Exponential cooldown to avoid burning tokens on repeated recovery dispatches.
    // Backoff: 5s → 15s → 30s → 60s → 120s (capped).
    {
        unsigned long long now_tick = delegate_->currentTickMs();
        auto next_it = s_.review_recovery_next_tick.find(subject_id);
        if (next_it != s_.review_recovery_next_tick.end() && now_tick < next_it->second) {
            return false;
        }
        // Cooldown will be updated when the recovery actually dispatches (below).
    }

    auto bump_cooldown = [&]() {
        int attempts = ++s_.review_recovery_attempts[subject_id];
        constexpr unsigned long long delays[] = {5000, 15000, 30000, 60000, 120000};
        unsigned long long delay = delays[std::min(attempts - 1, 4)];
        s_.review_recovery_next_tick[subject_id] = delegate_->currentTickMs() + delay;
    };

    auto queue_rework = [&](const std::string& review_text) {
        CompletionReviewState& state = it->second;
        if (delegate_->agentHasActiveOrPendingTurn(subject_id)) {
            return false;
        }

        std::string prompt;
        if (isSubworkerId(subject_id)) {
            std::string parent_worker = parentWorkerIdForSubworker(subject_id);
            auto plan_it = s_.worker_subplan_states.find(parent_worker);
            std::string assignment = plan_it == s_.worker_subplan_states.end() ? std::string{} : plan_it->second.assignment;
            std::string plan = plan_it == s_.worker_subplan_states.end() ? std::string{} : plan_it->second.plan;
            int subworker_index = 0;
            if (size_t dash = subject_id.rfind('-'); dash != std::string::npos) {
                subworker_index = std::max(0, std::atoi(subject_id.substr(dash + 1).c_str()));
            }
            std::string section = (plan_it == s_.worker_subplan_states.end() || subworker_index <= 0)
                ? std::string{}
                : extractSubworkerSection(plan_it->second.plan, subworker_index);

            prompt =
                "You are " + promptIdentityForAgent(subject_id) + " inside Wizard Team App. "
                "Execute your subtask directly in the target project again. "
                "Your previous result was not approved. Improve the work accordingly, verify the corrected result, "
                "and summarize only what you directly completed.\n\n"
                + buildOriginalTaskBlock(s_) + "\n\n"
                "Your parent worker assignment:\n" + assignment + "\n\n"
                "Approved worker sub-plan:\n" + plan + "\n\n"
                + buildLaneStateBlockForWorker(s_, parent_worker) + "\n\n"
                "Your subworker section:\n" + section + "\n\n"
                "Previous result:\n" + s_.last_completed_response[subject_id] + "\n\n"
                "Review feedback:\n" + review_text;
        } else if (isPrimaryWorkerId(subject_id)) {
            auto plan_it = s_.worker_subplan_states.find(subject_id);
            std::string assignment = plan_it == s_.worker_subplan_states.end() ? std::string{} : plan_it->second.assignment;
            std::string plan = plan_it == s_.worker_subplan_states.end() ? std::string{} : plan_it->second.plan;

            prompt =
                "You are " + promptIdentityForAgent(subject_id) + " inside Wizard Team App. "
                "Your current result for your worker assignment was not approved before acceptance. "
                "Improve the work for your assignment directly as needed, verify the corrected result, "
                "and return one concise updated result for Erasmus.\n\n"
                + buildOriginalTaskBlock(s_) + "\n\n"
                "Your assignment from Erasmus:\n" + assignment + "\n\n"
                "Approved worker sub-plan:\n" + plan + "\n\n"
                + buildLaneStateBlockForWorker(s_, subject_id) + "\n\n"
                "Previous result:\n" + s_.last_completed_response[subject_id] + "\n\n"
                "Review feedback:\n" + review_text;
        } else {
            return false;
        }

        routePromptToAgent(subject_id, prompt, false, subject_id + "-rework");
        updateAgentStatus(subject_id, "working");
        markRelevantSupervisorsDirty(subject_id);
        delegate_->onStateAuditIssue(
            "Recovered Missing Rework Turn",
            "Reconstructed the missing revision turn for `" + subject_id + "` because review feedback requested changes but no active or pending rework prompt existed.");
        return true;
    };

    auto finalize_approved = [&]() {
        s_.worker_finished[subject_id] = true;
        upsertCompletionReviewGate(subject_id, false, "approved",
                                   "state audit finalized an already-approved result");
        s_.completion_review_states.erase(subject_id);
        s_.review_recovery_next_tick.erase(subject_id);
        s_.review_recovery_attempts.erase(subject_id);
        updateAgentStatus(subject_id, "done");
        if (const auto workstream_id = workstreamIdForAgent(subject_id); !workstream_id.empty()) {
            auto ws_it = s_.workstreams.find(workstream_id);
            if (ws_it != s_.workstreams.end()) {
                ws_it->second.accepted = true;
                ws_it->second.meta.status = "approved";
                ws_it->second.meta.updated_tick = delegate_ ? delegate_->currentTickMs() : ws_it->second.meta.updated_tick;
            }
        }
        updateWorkerLaneState(s_, subject_id, [&](WorkerSubplanState::LaneStateSnapshot& lane_state) {
            lane_state.current_round = std::max(1, lane_state.current_round);
            lane_state.round_objective = "Verification completed for the owned lane.";
            lane_state.convergence_status = "converged";
            lane_state.open_blocker.clear();
        });
        if (isSubworkerId(subject_id)) {
            std::string parent_worker = parentWorkerIdForSubworker(subject_id);
            if (!parent_worker.empty() && areAllSubworkersDone(parent_worker)) {
                onSubworkersDone(parent_worker);
            }
            rebuildInspectionState();
            return;
        }

        int completed_workers = 0;
        for (const auto& worker_id : activeWorkerIds(s_)) {
            if (s_.worker_finished[worker_id]) {
                ++completed_workers;
            }
        }
        s_.workers_done = completed_workers;
        if (s_.workers_done >= s_.active_worker_count && s_.phase == Phase::Execution) {
            onWorkersDone();
        } else {
            scheduleExecutionWork("state_audit_completion_approved");
        }
        delegate_->onStateAuditIssue(
            "Recovered Completion Approval",
            "Finalized the already-approved result for `" + subject_id + "` because the review state had completed but the acceptance transition was missing.");
    };

    auto pass_through_limit = [&](const std::string& reviewer_id, const std::string& review_text) {
        s_.pending_agent_resumes.erase(subject_id);
        delegate_->onChatLine(
            ChatLineRole::Error,
            "System",
            displayNameForAgentIdUtf8(reviewer_id) + " still requested revisions for " +
                displayNameForAgentIdUtf8(subject_id) + " after " +
                std::to_string(kMaxReviewRounds) +
                " review rounds. Team App is proceeding with the latest result so supervisors can redirect later.");
        delegate_->onStateAuditIssue(
            "Passed Through Completion Review Limit",
            "Accepted `" + subject_id + "` after reviewer `" + reviewer_id +
                "` still requested revisions at the review limit.\n\nLatest review:\n" + review_text +
                "\n\nThe result now proceeds automatically, and supervisors may still redirect later.");
        finalize_approved();
        return true;
    };

    CompletionReviewState& state = it->second;
    if (state.primary_reviewer.empty()) {
        startCompletionReview(subject_id);
        delegate_->onStateAuditIssue(
            "Recovered Missing Completion Review State",
            "Rebuilt the completion-review state for `" + subject_id + "` because a completed result existed without reviewer ownership.");
        return true;
    }

    if (state.active_review_round <= 0) {
        state.active_review_round = std::max(1, state.review_round + 1);
    }

    if (!state.primary_review_complete) {
        std::string review_tag = withReviewRoundTag(
            subject_id + "-review-by-" + state.primary_reviewer,
            state.active_review_round);
        bool review_already_dispatched = delegate_->agentHasTagActiveOrQueued(state.primary_reviewer, review_tag);
        if (!review_already_dispatched && !hasPendingResume(state.primary_reviewer)) {
            std::string prompt = buildCompletionReviewPrompt(s_, subject_id, state.primary_reviewer, &state);
            if (!prompt.empty()) {
                const bool dispatched = routePromptToAgent(
                    state.primary_reviewer,
                    prompt,
                    false,
                    review_tag);
                updateAgentStatus(subject_id, "awaiting_review");
                if (dispatched || completionReviewHasEffectiveReviewerTurn(s_, delegate_, subject_id)) {
                    delegate_->onStateAuditIssue(
                        "Recovered Missing Completion Review Turn",
                        "Reconstructed the primary completion review turn for `" + subject_id + "` on reviewer `" + state.primary_reviewer + "`.");
                    bump_cooldown();
                    return true;
                }
            }
        }
        if (isSubworkerId(subject_id) || state.secondary_reviewer.empty()) {
            return false;
        }
    }

    if (state.primary_wants_revision) {
        if (state.review_round >= kMaxReviewRounds) {
            return pass_through_limit(state.primary_reviewer, state.primary_review);
        }
        bool reworked = queue_rework(state.primary_review);
        if (reworked) {
            bump_cooldown();
        }
        return reworked;
    }

    if (!state.secondary_reviewer.empty()) {
        if (!state.secondary_review_complete) {
            std::string review_tag = withReviewRoundTag(
                subject_id + "-review-by-" + state.secondary_reviewer,
                state.active_review_round);
            bool review_already_dispatched = delegate_->agentHasTagActiveOrQueued(state.secondary_reviewer, review_tag);
            if (!review_already_dispatched && !hasPendingResume(state.secondary_reviewer)) {
                std::string prompt = buildCompletionReviewPrompt(s_, subject_id, state.secondary_reviewer, &state);
                if (!prompt.empty()) {
                    const bool dispatched = routePromptToAgent(
                        state.secondary_reviewer,
                        prompt,
                        false,
                        review_tag);
                    updateAgentStatus(subject_id, "awaiting_review");
                    if (dispatched || completionReviewHasEffectiveReviewerTurn(s_, delegate_, subject_id)) {
                        delegate_->onStateAuditIssue(
                            "Recovered Missing Completion Review Turn",
                            "Reconstructed the secondary completion review turn for `" + subject_id + "` on reviewer `" + state.secondary_reviewer + "`.");
                        bump_cooldown();
                        return true;
                    }
                }
            }
            if (!state.primary_review_complete || state.primary_wants_revision) {
                return false;
            }
            return false;
        }

        if (state.secondary_wants_revision) {
            if (state.review_round >= kMaxReviewRounds) {
                return pass_through_limit(state.secondary_reviewer, state.secondary_review);
            }
            bool reworked = queue_rework(state.secondary_review);
            if (reworked) {
                bump_cooldown();
            }
            return reworked;
        }
    }

    finalize_approved();
    return true;
}

bool TeamWorkflowController::ensureCriticalReviewTurnsActive() {
    if (!delegate_) {
        return false;
    }
    bool changed = false;

    if (s_.phase == Phase::Execution &&
        !s_.workers_launched &&
        s_.plan_review_pending) {
        const bool has_pending_plan =
            !trimCopy(s_.erasmus_plan).empty() ||
            (s_.active_plan_draft.has_value() &&
             !trimCopy(s_.active_plan_draft->plan_text).empty());
        const bool has_plan_gate_resume =
            delegate_->agentHasActiveOrPendingTurn("erasmus") ||
            delegate_->agentHasActiveOrPendingTurn("fenrus");
        if (has_pending_plan || has_plan_gate_resume) {
            setPhase(Phase::Planning, "phase_recovered_to_planning");
            updateAgentStatus("erasmus", leaderBaselineStatus("erasmus"));
            updateAgentStatus("fenrus", leaderBaselineStatus("fenrus"));
            delegate_->onStateAuditIssue(
                "Recovered Premature Execution Phase",
                "Returned the run from `execution` to `planning` because the blocking plan gate was still open.");
            return true;
        }
    }

    if (s_.run_mode == TeamRunMode::Full && s_.phase == Phase::Execution) {
        for (const auto& worker_id : activeWorkerIds(s_)) {
            changed = ensureSubplanReviewActive(worker_id) || changed;
        }

        // Detect workers whose subworkers all finished but synthesis was never started.
        for (const auto& worker_id : activeWorkerIds(s_)) {
            if (s_.worker_finished[worker_id]) {
                continue;
            }
            auto sp_it = s_.worker_subplan_states.find(worker_id);
            if (sp_it == s_.worker_subplan_states.end() ||
                !sp_it->second.subworkers_launched ||
                sp_it->second.synthesis_started) {
                continue;
            }
            if (areAllSubworkersDone(worker_id) && !delegate_->agentHasActiveOrPendingTurn(worker_id)) {
                onSubworkersDone(worker_id);
                delegate_->onStateAuditIssue(
                    "Recovered Missing Worker Synthesis",
                    "Triggered synthesis for `" + worker_id + "` because all its subworkers "
                    "finished but synthesis was never started.");
                changed = true;
            }
        }
    }

    std::vector<std::string> stale_reviews;
    std::vector<std::string> impossible_reviews;
    std::vector<std::string> missing_reviews;
    std::vector<std::string> review_subjects;
    review_subjects.reserve(s_.completion_review_states.size());
    for (const auto& [subject_id, _] : s_.completion_review_states) {
        review_subjects.push_back(subject_id);
        if (s_.worker_finished[subject_id]) {
            stale_reviews.push_back(subject_id);
            continue;
        }
        if (completionReviewStateContradictsExecutionStage(s_, subject_id)) {
            impossible_reviews.push_back(subject_id);
        }
    }
    for (const auto& subject_id : stale_reviews) {
        clearCompletionReviewTracking(s_, subject_id);
        changed = true;
    }
    for (const auto& subject_id : impossible_reviews) {
        clearCompletionReviewTracking(s_, subject_id);
        delegate_->onStateAuditIssue(
            "Recovered Impossible Completion Review State",
            "Cleared the stale completion-review state for `" + subject_id +
                "` because the restored/live workflow had no reviewable completed execution for that subject.");
        changed = true;
    }

    // Detect workers marked "done" while a subworker still has a pending review.
    if (s_.run_mode == TeamRunMode::Full) {
        for (const auto& worker_id : activeWorkerIds(s_)) {
            if (!s_.worker_finished[worker_id]) {
                continue;
            }
            for (const auto& child_id : directChildAgentIds(worker_id)) {
                if (s_.completion_review_states.contains(child_id) && !s_.worker_finished[child_id]) {
                    s_.worker_finished[worker_id] = false;
                    updateAgentStatus(worker_id, "reviewing_subworkers");
                    delegate_->onStateAuditIssue(
                        "Recovered Worker-Done-But-Subworker-In-Review",
                        "`" + worker_id + "` was marked done but `" + child_id +
                        "` still has a pending completion review. Reset worker to reviewing_subworkers.");
                    changed = true;
                    break;
                }
            }
        }
    }

    if (s_.run_mode == TeamRunMode::Full && isExactCommandOperationalTask(s_)) {
        for (const auto& worker_id : activeWorkerIds(s_)) {
            if (s_.worker_finished[worker_id]) {
                continue;
            }
            bool artifact_acceptance_was_recorded = false;
            if (const auto workstream_id = workstreamIdForAgent(worker_id); !workstream_id.empty()) {
                if (auto ws_it = s_.workstreams.find(workstream_id); ws_it != s_.workstreams.end()) {
                    const std::string rationale = toLowerCopy(ws_it->second.meta.latest_rationale);
                    const std::string reviewer_note = toLowerCopy(ws_it->second.meta.latest_reviewer_note);
                    artifact_acceptance_was_recorded =
                        rationale.find("artifact_recovery_accepted") != std::string::npos ||
                        reviewer_note.find("verified the exact-command output artifact") != std::string::npos ||
                        reviewer_note.find("accepted the lane without a redundant review") != std::string::npos;
                }
            }
            if (!artifact_acceptance_was_recorded) {
                continue;
            }
            if (promoteExactCommandArtifactAcceptanceIfReady(
                    worker_id,
                    "Team App repaired an exact-command artifact acceptance that had stale live review state",
                    "artifact_recovery_accepted")) {
                delegate_->onStateAuditIssue(
                    "Recovered Accepted Artifact With Stale Review State",
                    "Promoted `" + worker_id +
                        "` to approved because the workstream already recorded artifact acceptance and the owned artifact still satisfies the exact-command lane.");
                changed = true;
            }
        }
    }

    if (s_.run_mode == TeamRunMode::Full && isExplicitSerialSharedFileContributionTask(s_)) {
        for (const auto& worker_id : activeWorkerIds(s_)) {
            if (s_.worker_finished[worker_id]) {
                continue;
            }
            if (promoteSerialSharedFileAcceptanceIfReady(
                    worker_id,
                    "Team App repaired a serial shared-file lane because the owned artifact already showed the accepted progress",
                    "serial_shared_file_accepted")) {
                delegate_->onStateAuditIssue(
                    "Recovered Serial Shared-File Artifact Progress",
                    "Promoted `" + worker_id +
                        "` to approved because the owned shared file already showed this lane's accepted progress.");
                changed = true;
            }
        }
    }

    for (const auto& [subject_id, _] : s_.last_completed_response) {
        if ((!isSubworkerId(subject_id) && !isPrimaryWorkerId(subject_id)) ||
            s_.worker_finished[subject_id] ||
            s_.completion_review_states.contains(subject_id) ||
            delegate_->agentHasActiveOrPendingTurn(subject_id)) {
            continue;
        }
        if (!completedResultIsReviewable(s_, subject_id)) {
            continue;
        }
        missing_reviews.push_back(subject_id);
    }
    for (const auto& subject_id : missing_reviews) {
        if (maybeAcceptLightweightCreativeContribution(
                subject_id,
                s_.last_completed_response[subject_id],
                "State audit accepted a concrete creative contribution without opening a blocking per-worker completion review",
                "lightweight_creative_accepted")) {
            delegate_->onStateAuditIssue(
                "Recovered Lightweight Creative Approval Flow",
                "Accepted `" + subject_id +
                    "` because a concrete creative contribution already existed and no separate completion review was needed.");
            changed = true;
            continue;
        }
        startCompletionReview(subject_id);
        delegate_->onStateAuditIssue(
            "Recovered Missing Approval Flow",
            "Started a missing completion review for `" + subject_id + "` because a completed result existed but no acceptance flow was active.");
        changed = true;
    }

    review_subjects.clear();
    for (const auto& [subject_id, _] : s_.completion_review_states) {
        review_subjects.push_back(subject_id);
    }
    for (const auto& subject_id : review_subjects) {
        changed = ensureCompletionReviewActive(subject_id) || changed;
    }

    if (!impossible_reviews.empty() &&
        s_.run_mode == TeamRunMode::Full &&
        s_.phase == Phase::Execution) {
        scheduleExecutionWork("state_audit_review_repair");
    }

    return changed;
}

bool TeamWorkflowController::ensurePhaseCriticalTurnActive() {
    if (!delegate_) {
        return false;
    }
    if (s_.phase == Phase::Idle || s_.phase == Phase::Complete || s_.current_task_utf8.empty()) {
        return false;
    }

    auto latest_plan_review_decision = [&]() {
        std::string history = toLowerCopy(s_.fenrus_history);
        size_t execute_pos = history.rfind("decision: execute");
        size_t revise_pos = history.rfind("decision: revise");
        if (execute_pos == std::string::npos && revise_pos == std::string::npos) {
            return 0;
        }
        if (execute_pos != std::string::npos &&
            (revise_pos == std::string::npos || execute_pos > revise_pos)) {
            return 1;
        }
        return -1;
    };

    if (s_.run_mode == TeamRunMode::Full) {
        int completed_workers = 0;
        for (const auto& worker_id : activeWorkerIds(s_)) {
            if (s_.worker_finished[worker_id]) {
                ++completed_workers;
            }
        }
        s_.workers_done = completed_workers;

        if (s_.workers_launched && (s_.phase == Phase::Synthesis || s_.phase == Phase::Validation)) {
            bool has_open_execution_work = s_.workers_done < s_.active_worker_count;
            if (!has_open_execution_work) {
                for (const auto& [subject_id, _] : s_.completion_review_states) {
                    if (!s_.worker_finished[subject_id]) {
                        has_open_execution_work = true;
                        break;
                    }
                }
            }
            if (has_open_execution_work) {
                const std::string previous_phase = currentPhaseLabel();
                demoteToExecutionPhase(
                    "phase_recovered_to_execution",
                    "Returned to execution because worker review reopened before completion.");
                delegate_->onStateAuditIssue(
                    "Recovered Premature Synthesis Or Validation Phase",
                    "Returned the run from `" + previous_phase +
                        "` to execution because worker review was still open.");
                return true;
            }
        }
    }

    switch (s_.phase) {
    case Phase::Planning:
        if (s_.erasmus_plan.empty()) {
            if (!delegate_->agentHasActiveOrPendingTurn("erasmus")) {
                routePromptToAgent("erasmus", buildInitialPlanningPrompt(s_), false, "erasmus-plan");
                delegate_->onStateAuditIssue(
                    "Recovered Missing Initial Planning Turn",
                    "Reconstructed Erasmus's initial planning turn because the run was in planning phase with no saved plan and no active planning prompt.");
                return true;
            }
            return false;
        }
        if (s_.plan_review_pending) {
            if (!delegate_->agentHasActiveOrPendingTurn("fenrus")) {
                std::string prompt = buildFenrusPlanReviewPrompt(s_);
                if (!prompt.empty()) {
                    routePromptToAgent("fenrus", prompt, false, "fenrus-review");
                    delegate_->onStateAuditIssue(
                        "Recovered Missing Plan Review Turn",
                        "Reconstructed Fenrus's plan review turn because planning state indicated an outstanding review with no active or pending reviewer prompt.");
                    return true;
                }
            }
            return false;
        }
        if (!s_.workers_launched) {
            int decision = latest_plan_review_decision();
            if (decision < 0) {
                const bool revision_prompt_active =
                    s_.plan_revision_prompt_pending ||
                    delegate_->agentHasTagActiveOrQueued("erasmus", "erasmus-adjust");
                if (s_.review_round >= maxPlanReviewRounds()) {
                    if (revision_prompt_active) {
                        return false;
                    }
                    delegate_->onChatLine(
                        ChatLineRole::Error, "System",
                        "Fenrus still requested revisions after " +
                            std::to_string(maxPlanReviewRounds()) +
                            " plan review rounds. Team App is keeping the run in planning and queuing another Erasmus revision instead of forcing execution later.",
                        true);
                    delegate_->onStateAuditIssue(
                        "Recovered Plan Revision Beyond Review Limit",
                        "Fenrus had already rejected the plan again after the configured review limit. Team App kept the run in planning and reconstructed another Erasmus revision turn.");
                }
                if (!revision_prompt_active) {
                    s_.plan_revision_prompt_pending = true;
                    routePromptToAgent("erasmus", buildPlanRevisionPrompt(s_), false, "erasmus-adjust");
                    delegate_->onStateAuditIssue(
                        "Recovered Missing Plan Revision Turn",
                        "Reconstructed Erasmus's plan-revision turn because Fenrus had already requested revisions but no follow-up revision prompt was active.");
                    return true;
                }
                return false;
            }
            if (decision > 0) {
                if (s_.run_mode == TeamRunMode::Simple) {
                    launchSimpleExecution();
                } else {
                    spawnWorkers(s_.erasmus_plan);
                }
                delegate_->onStateAuditIssue(
                    "Recovered Missing Planning Transition",
                    "Advanced planning into execution because approval was already recorded but the launch transition had not run.");
                return true;
            }
        }
        return false;
    case Phase::Execution:
        if (!s_.workers_launched) {
            int decision = latest_plan_review_decision();
            if (decision < 0) {
                setPhase(Phase::Planning, "phase_recovered_to_planning");
                updateAgentStatus("erasmus", leaderBaselineStatus("erasmus"));
                updateAgentStatus("fenrus", leaderBaselineStatus("fenrus"));
                delegate_->onStateAuditIssue(
                    "Recovered Rejected Plan From Execution",
                    "Returned the run from `execution` to `planning` because Fenrus had already rejected the plan and no worker launch had started.");
                const bool revision_prompt_active = s_.plan_revision_prompt_pending ||
                    delegate_->agentHasTagActiveOrQueued("erasmus", "erasmus-adjust") ||
                    delegate_->agentHasActiveOrPendingTurn("erasmus");
                if (!revision_prompt_active) {
                    s_.plan_revision_prompt_pending = true;
                    routePromptToAgent("erasmus", buildPlanRevisionPrompt(s_), false, "erasmus-adjust");
                    delegate_->onStateAuditIssue(
                        "Recovered Missing Plan Revision Turn",
                        "Queued Erasmus's plan-revision turn after recovering an `execution` phase that had no launched workers but already had a rejected plan review.");
                }
                return true;
            }
        }
        if (!s_.workers_launched && s_.plan_review_pending) {
            const bool has_plan_gate_resume =
                delegate_->agentHasActiveOrPendingTurn("erasmus") ||
                delegate_->agentHasActiveOrPendingTurn("fenrus");
            const bool has_pending_plan =
                !trimCopy(s_.erasmus_plan).empty() ||
                (s_.active_plan_draft.has_value() &&
                 !trimCopy(s_.active_plan_draft->plan_text).empty());
            if (has_pending_plan || has_plan_gate_resume) {
                setPhase(Phase::Planning, "phase_recovered_to_planning");
                updateAgentStatus("erasmus", leaderBaselineStatus("erasmus"));
                updateAgentStatus("fenrus", leaderBaselineStatus("fenrus"));
                delegate_->onStateAuditIssue(
                    "Recovered Premature Execution Phase",
                    "Returned the run from `execution` to `planning` because the blocking plan gate was still open.");
                return true;
            }
        }
        if (s_.run_mode == TeamRunMode::Simple) {
            if (!s_.simple_execution_agent.empty() &&
                !s_.worker_finished[s_.simple_execution_agent] &&
                s_.synthesis_result.empty() &&
                !delegate_->agentHasActiveOrPendingTurn(s_.simple_execution_agent)) {
                launchSimpleExecution();
                delegate_->onStateAuditIssue(
                    "Recovered Missing Simple Execution Turn",
                    "Re-launched the simple execution turn because execution phase existed without an active executor turn.");
                return true;
            }
            return false;
        }
        if (s_.workers_done >= s_.active_worker_count &&
            s_.completion_review_states.empty() &&
            s_.synthesis_result.empty() &&
            !delegate_->agentHasActiveOrPendingTurn(synthesisAgentId())) {
            onWorkersDone();
            delegate_->onStateAuditIssue(
                "Recovered Missing Synthesis Transition",
                "Entered synthesis because all workers were already accepted but the synthesis transition had not executed.");
            return true;
        }
        return false;
    case Phase::Synthesis:
        {
        const bool synthesis_turn_active = hasTaggedLeaderTurn(
            delegate_,
            synthesisAgentId(),
            { "erasmus-synthesis" });
        if (s_.run_mode == TeamRunMode::Full &&
            s_.synthesis_result.empty() &&
            s_.workers_done >= s_.active_worker_count &&
            !synthesis_turn_active &&
            !hasActiveWorkerTurn(s_, delegate_)) {
            routePromptToAgent(
                synthesisAgentId(),
                buildFinalSynthesisPrompt(s_),
                false,
                "erasmus-synthesis");
            delegate_->onStateAuditIssue(
                "Recovered Missing Synthesis Turn",
                "Reconstructed the final synthesis turn because synthesis phase existed without an active synthesis prompt.");
            return true;
        }
        return false;
        }
    case Phase::Validation:
        {
        const std::string validation_agent = validationAgentId();
        const bool validation_turn_active = hasTaggedLeaderTurn(
            delegate_,
            validation_agent,
            { validation_agent + "-validation" });
        if (!s_.synthesis_result.empty() &&
            s_.validation_result.empty() &&
            !validation_turn_active) {
            routePromptToAgent(
                validation_agent,
                buildFinalValidationPrompt(s_, s_.synthesis_result),
                false,
                validation_agent + "-validation");
            delegate_->onStateAuditIssue(
                "Recovered Missing Validation Turn",
                "Reconstructed the final validation turn because validation phase existed without an active validation prompt.");
            return true;
        }
        return false;
        }
    case Phase::Idle:
    case Phase::Complete:
    default:
        return false;
    }
}

// ── State audit & repair (Step 5e) ──────────────────────────────────

bool TeamWorkflowController::restoreMissingPendingResumeState() {
    if (!delegate_) {
        return false;
    }
    unsigned long long now_tick = delegate_->currentTickMs();
    bool changed = false;

    auto queue_pending = [&](const std::string& agent_id,
                             const std::string& prompt,
                             const std::string& tag,
                             const std::string& detail,
                             bool automatic_retry) {
        if (agent_id.empty() || prompt.empty() || tag.empty() || hasPendingResume(agent_id) ||
            completionReviewReachedLimit(agent_id)) {
            return;
        }

        PendingResume pending{
            .prompt = prompt,
            .tag = tag,
            .detail = detail,
            .wait_for_network = automatic_retry && !s_.network_available,
            .automatic_retry = automatic_retry,
            .resume_attempts = 0,
            .queued_tick = now_tick,
            .next_retry_tick = (automatic_retry && s_.network_available)
                ? (now_tick + automaticResumeRetryDelayMs(0))
                : 0,
        };
        s_.pending_agent_resumes[agent_id] = std::move(pending);
        updateAgentStatus(agent_id, "paused");
        delegate_->onStateAuditIssue(
            "Reconstructed Missing Pending Resume",
            "Recovered a missing pending-resume record for `" + agent_id + "`.\n\n"
            "Detail: " + detail + "\n"
            "Tag: `" + tag + "`");
        changed = true;
    };

    for (const auto& agent_id : delegate_->activeExecAgentIds()) {
        if (agent_id.empty() || hasPendingResume(agent_id)) {
            continue;
        }
        if (completionReviewReachedLimit(agent_id)) {
            delegate_->clearAgentFailedRun(agent_id);
            continue;
        }

        auto failed = delegate_->agentFailedRunSnapshot(agent_id);
        if (failed.present) {
            if (isNonBlockingLeaderSupervisionTag(agent_id, failed.tag)) {
                delegate_->clearAgentFailedRun(agent_id);
                updateAgentStatus(agent_id, leaderBaselineStatus(agent_id));
                markSupervisorDirty(agent_id);
                continue;
            }
            queue_pending(
                agent_id,
                failed.prompt,
                failed.tag,
                failed.detail,
                !looksLikeProviderCapacityFailure(failed.detail) &&
                    (!trimCopy(failed.detail).empty() ||
                     failed.likely_transient ||
                     looksLikeRecoverableCodexExecArgvBug(failed.detail)));
            delegate_->clearAgentFailedRun(agent_id);
            continue;
        }
    }

    for (const auto& [proc_id, tag] : s_.legacy_prompt_tags) {
        auto agent_it = s_.legacy_prompt_agents.find(proc_id);
        auto prompt_it = s_.legacy_prompt_bodies.find(proc_id);
        if (agent_it == s_.legacy_prompt_agents.end() || prompt_it == s_.legacy_prompt_bodies.end()) {
            continue;
        }
        const std::string& agent_id = agent_it->second;
        if (agent_id.empty() || tag.empty() || hasPendingResume(agent_id)) {
            continue;
        }
        if (completionReviewReachedLimit(agent_id)) {
            continue;
        }
        if (!delegate_->legacyProcessNeedsRecovery(proc_id, agent_id)) {
            continue;
        }
        std::string detail = delegate_->getAgentLatestError(agent_id);
        if (detail.empty()) {
            detail = "This legacy turn was interrupted when Team App closed. Continue to rerun this step.";
        }
        queue_pending(
            agent_id,
            prompt_it->second,
            tag,
            detail,
            false);
    }

    return changed;
}

bool TeamWorkflowController::clearNonBlockingLeaderPendingResumes() {
    if (!delegate_) {
        return false;
    }

    std::vector<std::pair<std::string, std::string>> cleared;
    for (const auto& [agent_id, pending] : s_.pending_agent_resumes) {
        if (!isNonBlockingLeaderSupervisionTag(agent_id, pending.tag)) {
            continue;
        }
        cleared.push_back({agent_id, pending.tag});
    }

    if (cleared.empty()) {
        return false;
    }

    for (const auto& [agent_id, tag] : cleared) {
        s_.pending_agent_resumes.erase(agent_id);
        delegate_->clearAgentFailedRun(agent_id);
        updateAgentStatus(agent_id, leaderBaselineStatus(agent_id));
        if (startsWith(tag, "leader-note-")) {
            markSupervisorDirty("erasmus");
            markSupervisorDirty("fenrus");
        } else {
            markSupervisorDirty(agent_id);
        }
        delegate_->onStateAuditIssue(
            "Cleared Non-Blocking Leader Resume",
            "Removed the saved paused resume for `" + agent_id +
                "` because `" + tag +
                "` is a low-priority leader supervision turn, not blocking execution.");
    }
    return true;
}

bool TeamWorkflowController::repairInconsistentAgentStates(StateAuditTrigger trigger) {
    if (!delegate_) {
        return false;
    }
    std::vector<StateAuditIssue> issues;
    std::vector<std::pair<std::string, std::string>> status_fixes;
    std::vector<const TreeAgent*> flat;
    flattenTreeAgents(s_.tree_agents, flat);
    for (const TreeAgent* agent : flat) {
        if (!agent) {
            continue;
        }
        std::string expected = delegate_->agentDerivedVisibleStatus(agent->id);
        if (agent->status != expected) {
            std::ostringstream detail;
            detail << "Rule: `" << stateAuditRuleCode(StateAuditRuleId::VisibleStatusMismatch) << "`\n\n"
                   << "- Agent: `" << agent->id << "`\n"
                   << "- Previous status: `" << agent->status << "`\n"
                   << "- Expected status: `" << expected << "`\n"
                   << "- Reason: " << delegate_->agentVisibleStatusReason(agent->id) << "\n";
            issues.push_back({
                StateAuditRuleId::VisibleStatusMismatch,
                agent->id,
                "Corrected visible agent state",
                detail.str(),
            });
            status_fixes.push_back({ agent->id, expected });
        }
    }

    for (const auto& [subject_id, state] : s_.completion_review_states) {
        if (s_.worker_finished.contains(subject_id) && s_.worker_finished.at(subject_id)) {
            std::ostringstream detail;
            detail << "Rule: `" << stateAuditRuleCode(StateAuditRuleId::StaleCompletionReview) << "`\n\n"
                   << "- Subject: `" << subject_id << "`\n"
                   << "- Review state persisted even though the subject was already marked approved.\n";
            issues.push_back({
                StateAuditRuleId::StaleCompletionReview,
                subject_id,
                "Cleared stale completion review state",
                detail.str(),
            });
            continue;
        }
        if (!state.primary_reviewer.empty() &&
            !state.primary_review_complete &&
            !delegate_->agentHasActiveOrPendingTurn(state.primary_reviewer)) {
            std::ostringstream detail;
            detail << "Rule: `" << stateAuditRuleCode(StateAuditRuleId::MissingReviewerTurn) << "`\n\n"
                   << "- Subject: `" << subject_id << "`\n"
                   << "- Missing reviewer turn for `" << state.primary_reviewer << "` while approval is still pending.\n";
            issues.push_back({
                StateAuditRuleId::MissingReviewerTurn,
                subject_id,
                "Recovered missing reviewer turn",
                detail.str(),
            });
        } else if (!state.secondary_reviewer.empty() &&
                   state.primary_review_complete &&
                   !state.primary_wants_revision &&
                   !state.secondary_review_complete &&
                   !delegate_->agentHasActiveOrPendingTurn(state.secondary_reviewer)) {
            std::ostringstream detail;
            detail << "Rule: `" << stateAuditRuleCode(StateAuditRuleId::MissingReviewerTurn) << "`\n\n"
                   << "- Subject: `" << subject_id << "`\n"
                   << "- Missing reviewer turn for `" << state.secondary_reviewer << "` while secondary approval is still pending.\n";
            issues.push_back({
                StateAuditRuleId::MissingReviewerTurn,
                subject_id,
                "Recovered missing secondary reviewer turn",
                detail.str(),
            });
        }
    }

    {
        std::set<std::string> session_ids;
        for (const auto& entry : s_.recent_restore_entries) {
            if (entry.session_id.empty()) {
                continue;
            }
            if (!session_ids.insert(entry.session_id).second) {
                std::ostringstream detail;
                detail << "Rule: `" << stateAuditRuleCode(StateAuditRuleId::DuplicateRestoreLineage) << "`\n\n"
                       << "- Duplicate recent-session lineage detected for session id `" << entry.session_id << "`.\n";
                issues.push_back({
                    StateAuditRuleId::DuplicateRestoreLineage,
                    entry.session_id,
                    "Refreshed recent restore entries after duplicate lineage detection",
                    detail.str(),
                });
                break;
            }
        }
    }

    bool recovered = false;
    for (const auto& [agent_id, expected] : status_fixes) {
        updateAgentStatus(agent_id, expected);
        recovered = true;
    }

    std::vector<std::string> stale_review_subjects;
    for (const auto& [subject_id, _] : s_.completion_review_states) {
        if (s_.worker_finished.contains(subject_id) && s_.worker_finished.at(subject_id)) {
            stale_review_subjects.push_back(subject_id);
        }
    }
    for (const auto& subject_id : stale_review_subjects) {
        s_.completion_review_states.erase(subject_id);
        s_.review_recovery_next_tick.erase(subject_id);
        s_.review_recovery_attempts.erase(subject_id);
        recovered = true;
    }

    bool has_duplicate_lineage = false;
    {
        std::set<std::string> session_ids;
        for (const auto& entry : s_.recent_restore_entries) {
            if (entry.session_id.empty()) {
                continue;
            }
            if (!session_ids.insert(entry.session_id).second) {
                has_duplicate_lineage = true;
                break;
            }
        }
    }
    if (has_duplicate_lineage) {
        delegate_->refreshRecentRestoreEntries();
        recovered = true;
    }

    // Suspicious completion rollback: only fire this repair on transition-time
    // audits when the accepted response still looks like a truncated opening.
    // Periodic live audits must not reopen genuinely completed operational work
    // just because the worker summary is concise.
    //
    // Why: Worker 1 in the 2026-04-15 v1-module-plan run crashed (SIGABRT, exit
    // 134) after emitting only "Starting Worker 1 assignment. First, I need to
    // understand the existing codebase structure..." (145 chars). The old code
    // pushed that as a completed prompt, the review approved it, and the state
    // machine locked worker-1 out of the active tree so no leader directive could
    // reach it. A real synthesis result is hundreds of characters with artifacts
    // discussed.
    //
    // How to apply: only on persisted state — we don't fire during live execution
    // because the legitimate in-flight short responses can exist briefly before a
    // follow-up turn extends them. We gate on: worker_finished=true AND a recorded
    // last_completed_response below the trivial-opening threshold AND the backing
    // workstream is accepted (confirming we've already propagated the fake win).
    if (trigger == StateAuditTrigger::Transition) {
        constexpr std::size_t kSuspiciousCompletionLengthThreshold = 300;
        std::vector<std::string> suspicious_workers;
        for (const auto& [worker_id, finished] : s_.worker_finished) {
            if (!finished) continue;
            auto lcr_it = s_.last_completed_response.find(worker_id);
            if (lcr_it == s_.last_completed_response.end()) continue;
            const std::string& response = lcr_it->second;
            if (response.empty() || response.size() >= kSuspiciousCompletionLengthThreshold) {
                continue;
            }
            if (!looksLikeTrivialOpeningResponse(response) ||
                looksLikeConcreteOperationalCompletion(response)) {
                continue;
            }
            const std::string workstream_id = workstreamIdForAgent(worker_id);
            auto ws_it = workstream_id.empty() ? s_.workstreams.end()
                                               : s_.workstreams.find(workstream_id);
            if (ws_it == s_.workstreams.end() || !ws_it->second.accepted) {
                continue;
            }
            suspicious_workers.push_back(worker_id);
        }
        for (const auto& worker_id : suspicious_workers) {
            std::ostringstream detail;
            const std::string& response = s_.last_completed_response[worker_id];
            detail << "Rule: `" << stateAuditRuleCode(StateAuditRuleId::SuspiciousWorkerCompletion) << "`\n\n"
                   << "- Worker: `" << worker_id << "`\n"
                   << "- Recorded final response length: " << response.size() << " chars (threshold "
                   << kSuspiciousCompletionLengthThreshold << ")\n"
                   << "- Response excerpt: `" << tailExcerpt(normalizeWhitespace(response), 200) << "`\n"
                   << "- Reason: accepted result still reads like a truncated opening instead of a real completion.\n"
                   << "- Action: rolling back worker_finished and workstream acceptance so leaders can redirect.\n";
            issues.push_back({
                StateAuditRuleId::SuspiciousWorkerCompletion,
                worker_id,
                "Rolled back suspicious worker completion",
                detail.str(),
            });

            s_.worker_finished[worker_id] = false;
            s_.last_completed_response.erase(worker_id);
            clearCompletionReviewTracking(s_, worker_id);
            if (const auto workstream_id = workstreamIdForAgent(worker_id); !workstream_id.empty()) {
                auto ws_it = s_.workstreams.find(workstream_id);
                if (ws_it != s_.workstreams.end()) {
                    ws_it->second.accepted = false;
                    ws_it->second.ready_to_schedule = true;
                    ws_it->second.meta.status = "ready";
                    ws_it->second.meta.latest_rationale =
                        "rolled back by SA-COMPLETION-001: accepted result still looked truncated";
                    ws_it->second.meta.latest_reviewer_note.clear();
                    ws_it->second.meta.updated_tick = delegate_->currentTickMs();
                }
            }
            auto subplan_it = s_.worker_subplan_states.find(worker_id);
            if (subplan_it != s_.worker_subplan_states.end()) {
                subplan_it->second.subworkers_launched = false;
                subplan_it->second.synthesis_started = false;
                subplan_it->second.active_review_round = 0;
            }
            if (const auto task_id = taskNodeIdForAgent(worker_id); !task_id.empty()) {
                auto task_it = s_.task_nodes.find(task_id);
                if (task_it != s_.task_nodes.end()) {
                    task_it->second.meta.status = "ready";
                    task_it->second.result.clear();
                    task_it->second.meta.updated_tick = delegate_->currentTickMs();
                }
            }
            updateAgentStatus(worker_id, "paused");
            markRelevantSupervisorsDirty(worker_id);
            recovered = true;
        }
    }

    for (const auto& issue : issues) {
        delegate_->onStateAuditIssue(
            "[" + stateAuditRuleCode(issue.id) + "] " + issue.title,
            issue.detail);
    }
    return recovered;
}

int TeamWorkflowController::countOpenStateAuditIssues() const {
    if (!delegate_) {
        return 0;
    }
    int count = 0;
    std::vector<const TreeAgent*> flat;
    flattenTreeAgents(s_.tree_agents, flat);
    for (const TreeAgent* agent : flat) {
        if (!agent) {
            continue;
        }
        if (agent->status != delegate_->agentDerivedVisibleStatus(agent->id)) {
            ++count;
        }
    }
    for (const auto& [subject_id, state] : s_.completion_review_states) {
        auto finished_it = s_.worker_finished.find(subject_id);
        bool finished = finished_it != s_.worker_finished.end() && finished_it->second;
        if (finished) {
            ++count;
            continue;
        }
        if (!state.primary_reviewer.empty() &&
            !state.primary_review_complete &&
            !delegate_->agentHasActiveOrPendingTurn(state.primary_reviewer)) {
            ++count;
            continue;
        }
        if (!state.secondary_reviewer.empty() &&
            state.primary_review_complete &&
            !state.primary_wants_revision &&
            !state.secondary_review_complete &&
            !delegate_->agentHasActiveOrPendingTurn(state.secondary_reviewer)) {
            ++count;
        }
    }
    std::set<std::string> session_ids;
    for (const auto& entry : s_.recent_restore_entries) {
        if (entry.session_id.empty()) {
            continue;
        }
        if (!session_ids.insert(entry.session_id).second) {
            ++count;
        }
    }
    return count;
}

bool TeamWorkflowController::forceRecoverBlockedState(StateAuditTrigger trigger) {
    if (!delegate_) {
        return false;
    }
    if (trigger != StateAuditTrigger::Periodic || s_.phase == Phase::Idle || s_.phase == Phase::Complete) {
        return false;
    }

    const unsigned long long idle_threshold_ms =
        envUnsignedLongLongOrDefault("WIZARD_TEAM_APP_STATE_AUDIT_IDLE_MS", kStateAuditIdleMs);
    const unsigned long long runtime_threshold_ms =
        envUnsignedLongLongOrDefault("WIZARD_TEAM_APP_STATE_AUDIT_RUNTIME_MS", kStateAuditRuntimeMs);
    const unsigned long long server_wait_threshold_ms =
        envUnsignedLongLongOrDefault("WIZARD_TEAM_APP_STATE_AUDIT_SERVER_WAIT_MS", kStateAuditServerWaitMs);
    const unsigned long long cooldown_ms =
        envUnsignedLongLongOrDefault("WIZARD_TEAM_APP_STATE_AUDIT_COOLDOWN_MS", kStateAuditRecoveryCooldownMs);
    unsigned long long now_tick = delegate_->currentTickMs();

    std::vector<std::string> critical_agents;
    auto push_critical = [&](const std::string& agent_id) {
        if (agent_id.empty() ||
            std::find(critical_agents.begin(), critical_agents.end(), agent_id) != critical_agents.end()) {
            return;
        }
        critical_agents.push_back(agent_id);
    };

    if (s_.phase == Phase::Planning) {
        if (s_.erasmus_plan.empty()) {
            push_critical("erasmus");
        } else if (s_.plan_review_pending) {
            push_critical("fenrus");
        }
    }

    if (s_.phase == Phase::Execution && s_.run_mode == TeamRunMode::Full) {
        for (const auto& worker_id : activeWorkerIds(s_)) {
            auto state_it = s_.worker_subplan_states.find(worker_id);
            if (s_.worker_finished[worker_id] || state_it == s_.worker_subplan_states.end()) {
                continue;
            }
            if (state_it->second.plan.empty()) {
                push_critical(worker_id);
            } else if (!state_it->second.erasmus_review_complete) {
                push_critical("erasmus");
            } else if (!state_it->second.fenrus_review_complete) {
                push_critical("fenrus");
            } else {
                auto snap = delegate_->agentProcessSnapshot(worker_id);
                if (snap.exists && snap.uses_exec_transport && snap.awaiting_response) {
                    push_critical(worker_id);
                }
            }
        }
        for (const auto& leader_id : executionSupervisorIds()) {
            auto snap = delegate_->agentProcessSnapshot(leader_id);
            if (snap.exists && snap.uses_exec_transport &&
                snap.active_task_tag.rfind("oversight-", 0) == 0) {
                push_critical(leader_id);
            }
        }
    } else if (s_.phase == Phase::Execution && s_.run_mode == TeamRunMode::Simple) {
        push_critical(s_.simple_execution_agent);
        for (const auto& leader_id : executionSupervisorIds()) {
            auto snap = delegate_->agentProcessSnapshot(leader_id);
            if (snap.exists && snap.uses_exec_transport &&
                snap.active_task_tag.rfind("oversight-", 0) == 0) {
                push_critical(leader_id);
            }
        }
    }

    for (const auto& [subject_id, state] : s_.completion_review_states) {
        if (s_.worker_finished[subject_id]) {
            continue;
        }
        if (!state.primary_review_complete) {
            push_critical(state.primary_reviewer);
        } else if (state.primary_wants_revision) {
            push_critical(subject_id);
        } else if (!state.secondary_reviewer.empty() && !state.secondary_review_complete) {
            push_critical(state.secondary_reviewer);
        } else if (state.secondary_wants_revision) {
            push_critical(subject_id);
        }
    }

    if ((s_.phase == Phase::Execution || s_.phase == Phase::Synthesis) &&
        s_.run_mode == TeamRunMode::Full &&
        s_.workers_done >= s_.active_worker_count &&
        s_.synthesis_result.empty()) {
        push_critical(synthesisAgentId());
    }
    if (s_.phase == Phase::Validation && s_.validation_result.empty()) {
        push_critical(validationAgentId());
    }

    bool recovered_any = false;
    for (const auto& agent_id : critical_agents) {
        auto snap = delegate_->agentProcessSnapshot(agent_id);
        if (!snap.exists || !snap.uses_exec_transport) {
            s_.agent_last_state_audit_recovery_tick.erase(agent_id);
            s_.agent_state_audit_output_size.erase(agent_id);
            continue;
        }
        if (hasPendingResume(agent_id) || !snap.awaiting_response) {
            continue;
        }

        std::size_t output_size = snap.meaningful_output_size;
        auto size_it = s_.agent_state_audit_output_size.find(agent_id);
        if (size_it != s_.agent_state_audit_output_size.end() && output_size > size_it->second) {
            size_it->second = output_size;
            s_.agent_last_state_audit_recovery_tick.erase(agent_id);
        }

        bool blocked = false;
        if (snap.waiting_for_server_reply) {
            blocked = snap.server_wait_ms >= server_wait_threshold_ms;
        } else {
            blocked = snap.idle_ms >= idle_threshold_ms &&
                snap.run_ms >= runtime_threshold_ms;
        }
        if (!blocked) {
            continue;
        }

        auto cooldown_it = s_.agent_last_state_audit_recovery_tick.find(agent_id);
        if (cooldown_it != s_.agent_last_state_audit_recovery_tick.end() &&
            now_tick > cooldown_it->second &&
            now_tick - cooldown_it->second < cooldown_ms) {
            continue;
        }

        std::ostringstream reason;
        reason << "state audit recovered a blocked critical turn after ";
        if (snap.waiting_for_server_reply) {
            reason << (snap.server_wait_ms / 1000ULL) << "s of server wait";
        } else {
            reason << (snap.idle_ms / 1000ULL) << "s of idle time";
        }
        if (!delegate_->abortStalledAgent(agent_id, reason.str())) {
            continue;
        }

        s_.agent_last_state_audit_recovery_tick[agent_id] = now_tick;
        s_.agent_state_audit_output_size[agent_id] = output_size;
        std::string label = displayNameForAgentIdUtf8(agent_id);
        delegate_->onChatLine(
            ChatLineRole::Error,
            "System",
            "State audit restarted blocked work for " + label + ".");
        delegate_->onStateAuditIssue(
            "Recovered Blocked Critical Turn",
            "Restarted blocked critical work for `" + agent_id + "` after the periodic state audit detected an unresolved critical turn.\n\n"
            "Reason: " + reason.str());

        // Re-snapshot to check whether termination needs handling.
        auto post = delegate_->agentProcessSnapshot(agent_id);
        if (post.exists && post.has_finished_run && !post.completion_handled) {
            delegate_->markAgentTerminationHandled(agent_id);
        }
        recovered_any = true;
    }

    return recovered_any;
}

void TeamWorkflowController::runStateConsistencyAudit(StateAuditTrigger trigger) {
    if (!delegate_) {
        return;
    }
    if (s_.state_audit_running || s_.phase == Phase::Idle || s_.phase == Phase::Complete) {
        return;
    }

    s_.state_audit_running = true;
    bool recovered = clearNonBlockingLeaderPendingResumes();
    recovered = repairInconsistentAgentStates(trigger) || recovered;
    bool should_resume = false;

    if (restoreMissingPendingResumeState()) {
        should_resume = true;
    }
    if (ensurePhaseCriticalTurnActive()) {
        should_resume = true;
    }
    if (ensureCriticalReviewTurnsActive()) {
        should_resume = true;
    }
    recovered = forceRecoverBlockedState(trigger) || recovered;

    if (s_.network_available && should_resume && !s_.pending_agent_resumes.empty()) {
        delegate_->requestResumePendingAgentPrompts("System", true);
    }
    if (recovered && s_.network_available && !s_.pending_agent_resumes.empty()) {
        delegate_->requestResumePendingAgentPrompts("System", true);
    }

    s_.state_audit_running = false;
}

// ── Oversight (Step 5f) ──────────────────────────────────────────

bool TeamWorkflowController::runOversight(bool forced) {
    if (!delegate_) {
        return false;
    }

    std::string supervisor_id;
    bool needs_supervision = forced;
    unsigned long long now_tick = delegate_->currentTickMs();
    const unsigned long long dirty_debounce_ms =
        envUnsignedLongLongOrDefault("WIZARD_TEAM_APP_SUPERVISION_DEBOUNCE_MS", 2500ULL);

    auto supervisor_available = [&](const std::string& candidate_id) {
        if (candidate_id.empty() || hasPendingResume(candidate_id)) {
            return false;
        }
        auto snap = delegate_->agentProcessSnapshot(candidate_id);
        if (snap.exists && snap.awaiting_response) {
            return false;
        }
        return true;
    };
    auto dirty_ready = [&](const std::string& candidate_id) {
        auto it = s_.supervisor_dirty_since_tick.find(candidate_id);
        if (it == s_.supervisor_dirty_since_tick.end()) {
            return false;
        }
        return now_tick <= it->second || now_tick - it->second >= dirty_debounce_ms;
    };
    auto dirty_tick = [&](const std::string& candidate_id) {
        auto it = s_.supervisor_dirty_since_tick.find(candidate_id);
        return it == s_.supervisor_dirty_since_tick.end() ? 0ULL : it->second;
    };
    auto has_blocking_completion_review = [&]() {
        for (const auto& [subject_id, state] : s_.completion_review_states) {
            auto finished_it = s_.worker_finished.find(subject_id);
            const bool finished = finished_it != s_.worker_finished.end() && finished_it->second;
            if (finished) {
                continue;
            }
            if (!state.primary_review_complete ||
                (state.primary_review_complete &&
                 !state.primary_wants_revision &&
                 !state.secondary_reviewer.empty() &&
                 !state.secondary_review_complete)) {
                return true;
            }
        }
        return false;
    };

    if (s_.phase == Phase::Execution) {
        if (has_blocking_completion_review()) {
            return false;
        }
        if (!forced && s_.workers_done >= s_.active_worker_count) {
            return false;
        }

        std::vector<std::string> supervisors = executionSupervisorIds();
        if (supervisors.empty()) {
            return false;
        }

        if (!needs_supervision) {
            needs_supervision = (s_.oversight_round == 0);
            for (const auto& current_supervisor : supervisors) {
                for (const auto& child_id : superviseeIds(current_supervisor)) {
                    auto finished_it = s_.worker_finished.find(child_id);
                    if (finished_it != s_.worker_finished.end() && finished_it->second) {
                        continue;
                    }
                    if (delegate_->agentNeedsRecoveryAttention(child_id)) {
                        needs_supervision = true;
                        break;
                    }
                }
                if (needs_supervision) {
                    break;
                }
            }
        }
        if (!needs_supervision) {
            for (const auto& candidate : supervisors) {
                if (dirty_ready(candidate)) {
                    needs_supervision = true;
                    break;
                }
            }
        }
        std::vector<std::string> ordered_supervisors = supervisors;
        if (forced) {
            std::stable_sort(
                ordered_supervisors.begin(),
                ordered_supervisors.end(),
                [this](const std::string& lhs, const std::string& rhs) {
                    int lhs_recoveries = 0;
                    if (auto it = s_.agent_stall_recovery_count.find(lhs); it != s_.agent_stall_recovery_count.end()) {
                        lhs_recoveries = it->second;
                    }
                    int rhs_recoveries = 0;
                    if (auto it = s_.agent_stall_recovery_count.find(rhs); it != s_.agent_stall_recovery_count.end()) {
                        rhs_recoveries = it->second;
                    }
                    return lhs_recoveries > rhs_recoveries;
                });
        } else if (std::any_of(ordered_supervisors.begin(), ordered_supervisors.end(), dirty_ready)) {
            std::stable_sort(
                ordered_supervisors.begin(),
                ordered_supervisors.end(),
                [&](const std::string& lhs, const std::string& rhs) {
                    bool lhs_dirty = dirty_ready(lhs);
                    bool rhs_dirty = dirty_ready(rhs);
                    if (lhs_dirty != rhs_dirty) {
                        return lhs_dirty;
                    }
                    unsigned long long lhs_tick = dirty_tick(lhs);
                    unsigned long long rhs_tick = dirty_tick(rhs);
                    if (lhs_tick != rhs_tick) {
                        return lhs_tick < rhs_tick;
                    }
                    return false;
                });
        } else {
            std::size_t start_index =
                static_cast<std::size_t>(s_.oversight_round % static_cast<int>(ordered_supervisors.size()));
            std::rotate(
                ordered_supervisors.begin(),
                ordered_supervisors.begin() + static_cast<std::ptrdiff_t>(start_index),
                ordered_supervisors.end());
        }
        for (const auto& candidate : ordered_supervisors) {
            if (supervisor_available(candidate)) {
                supervisor_id = candidate;
                break;
            }
        }
    } else if (s_.phase == Phase::Synthesis) {
        std::string synth_id = synthesisAgentId();
        std::string reviewer_id = peerLeaderId(synth_id);
        if (!needs_supervision) {
            needs_supervision =
                s_.oversight_round == 0 || delegate_->agentNeedsRecoveryAttention(synth_id) || dirty_ready(reviewer_id);
        }
        if (supervisor_available(reviewer_id)) {
            supervisor_id = reviewer_id;
        }
    } else if (s_.phase == Phase::Validation) {
        std::string validation_id = validationAgentId();
        std::string reviewer_id = peerLeaderId(validation_id);
        if (!needs_supervision) {
            needs_supervision =
                s_.oversight_round == 0 || delegate_->agentNeedsRecoveryAttention(validation_id) || dirty_ready(reviewer_id);
        }
        if (supervisor_available(reviewer_id)) {
            supervisor_id = reviewer_id;
        }
    } else {
        return false;
    }

    if (!needs_supervision || supervisor_id.empty()) {
        return false;
    }

    routePromptToAgent(supervisor_id, delegate_->buildOversightPromptFor(supervisor_id), false,
        "oversight-" + supervisor_id);
    s_.supervisor_dirty_since_tick.erase(supervisor_id);
    updateAgentStatus(supervisor_id,
        isLeaderId(supervisor_id) ? leaderBaselineStatus(supervisor_id) : "supervising");
    ++s_.oversight_round;
    return true;
}

int TeamWorkflowController::applySupervisorDirectives(const std::string& supervisor_id,
                                                      const std::string& response,
                                                      const std::vector<std::string>* allowed_targets) {
    if (!delegate_) {
        return 0;
    }

    int applied = 0;
    const std::vector<std::string> default_targets = superviseeIds(supervisor_id);
    const std::vector<std::string>& targets = allowed_targets ? *allowed_targets : default_targets;
    for (const auto& directive : parseSupervisorDirectives(response, targets)) {
        if (directive.mode == SupervisorDirectiveMode::Continue) {
            continue;
        }
        if (s_.worker_finished[directive.worker_id]) {
            continue;
        }
        if (s_.completion_review_states.contains(directive.worker_id) &&
            !delegate_->agentHasActiveOrPendingTurn(directive.worker_id)) {
            if (completionReviewHasEffectiveReviewerTurn(s_, delegate_, directive.worker_id)) {
                delegate_->onChatLine(ChatLineRole::Dim, "System",
                    displayNameForAgentIdUtf8(supervisor_id) + " wanted to redirect " +
                        displayNameForAgentIdUtf8(directive.worker_id) +
                        " but it is awaiting completion review.",
                    true);
                continue;
            }
            clearCompletionReviewTracking(s_, directive.worker_id);
            delegate_->onStateAuditIssue(
                "Cleared Stale Completion Review For Supervisor Redirect",
                "Removed stale completion review ownership from `" + directive.worker_id +
                    "` because " + supervisor_id + " needed to redirect the lane and no effective reviewer turn existed.");
        }

        std::string label = displayNameForAgentIdUtf8(directive.worker_id);
        if (const TreeAgent* agent = findTreeAgent(s_.tree_agents, directive.worker_id)) {
            std::string narrowed = toUtf8(agent->label);
            if (!narrowed.empty()) {
                label = narrowed;
            }
        }

        std::string instruction = directive.instruction;
        if (instruction.empty()) {
            instruction =
                "Stop the current line of work, summarize the concrete progress so far, and finish the smallest useful deliverable for your assignment now.";
        }
        std::string normalized_instruction = normalizeSupervisorInstruction(instruction);
        std::size_t transcript_size = delegate_->agentTranscriptSize(directive.worker_id);
        std::size_t last_size = 0;
        if (auto it = s_.worker_transcript_size_at_redirect.find(directive.worker_id);
            it != s_.worker_transcript_size_at_redirect.end()) {
            last_size = it->second;
        }
        bool made_meaningful_progress =
            transcript_size >= last_size + kMeaningfulSupervisorProgressBytes;
        const std::string current_progress_marker =
            buildWorkerRedirectProgressMarker(directive.worker_id);
        bool made_structural_progress = false;
        if (auto marker_it = s_.worker_progress_marker_at_redirect.find(directive.worker_id);
            marker_it != s_.worker_progress_marker_at_redirect.end() &&
            !marker_it->second.empty()) {
            made_structural_progress = marker_it->second != current_progress_marker;
        }
        if (made_meaningful_progress || made_structural_progress) {
            s_.worker_redirects_without_progress[directive.worker_id] = 0;
        }
        if (s_.worker_redirects_without_progress[directive.worker_id] >= kMaxRedirectsWithoutProgress) {
            updateWorkerLaneState(s_, directive.worker_id, [&](WorkerSubplanState::LaneStateSnapshot& lane_state) {
                lane_state.current_round = std::max(1, 1 + s_.worker_redirects_without_progress[directive.worker_id]);
                lane_state.round_objective = laneRoundObjectiveFor(lane_state.current_round);
                lane_state.convergence_status = "halted";
                lane_state.open_blocker =
                    "Repeated supervisor redirects without meaningful transcript or state progress.";
            });
            delegate_->onChatLine(ChatLineRole::Error, "System",
                displayNameForAgentIdUtf8(supervisor_id) + " wanted to redirect " + label +
                " again, but it has not shown meaningful new output or changed state since the last "
                + std::to_string(kMaxRedirectsWithoutProgress) + " redirects.");
            continue;
        }

        auto snap = delegate_->agentProcessSnapshot(directive.worker_id);
        if (snap.exists && snap.uses_exec_transport && snap.awaiting_response) {
            delegate_->interruptActiveAgentRun(directive.worker_id,
                "Supervisor " + supervisor_id + " redirected this worker.");
        }

        bool needs_subplan_revision = false;
        if (isPrimaryWorkerId(directive.worker_id)) {
            auto state_it = s_.worker_subplan_states.find(directive.worker_id);
            needs_subplan_revision = state_it != s_.worker_subplan_states.end() &&
                !state_it->second.subworkers_launched &&
                !state_it->second.synthesis_started &&
                !s_.worker_finished[directive.worker_id];
            if (needs_subplan_revision && supervisorInstructionRequestsSubworkerLaunch(instruction)) {
                ReviewDecision erasmus_decision = parseReviewDecision(
                    state_it->second.erasmus_review, "decision: approve", "decision: revise");
                ReviewDecision fenrus_decision = parseReviewDecision(
                    state_it->second.fenrus_review, "decision: approve", "decision: revise");
                if (erasmus_decision == ReviewDecision::Approve &&
                    fenrus_decision == ReviewDecision::Approve) {
                    launchSubworkersFor(directive.worker_id);
                    delegate_->onChatLine(
                        ChatLineRole::Dim,
                        "System",
                        displayNameForAgentIdUtf8(supervisor_id) + " launched the approved subworkers for " +
                            label + ".",
                        true);
                    ++applied;
                    continue;
                }
            }
        }

        if (needs_subplan_revision) {
            auto& state = s_.worker_subplan_states[directive.worker_id];
            std::string revise_prompt =
                "Supervisor correction from " + supervisor_id + " inside Wizard Team App.\n\n"
                "Your current worker execution structure is not approved yet. Revise it instead of executing the task.\n"
                "Use either `EXECUTION_MODE: DIRECT` with a short execution outline, or `SUBWORKER_COUNT: <1-3>` followed by that many concrete subworker sections.\n"
                "Apply this corrective instruction exactly:\n" + instruction + "\n\n"
                + buildOriginalTaskBlock(s_) + "\n\n"
                "Your assignment from Erasmus:\n" + state.assignment + "\n\n"
                "Current sub-plan:\n" + state.plan +
                buildLaneStateBlockForWorker(s_, directive.worker_id) +
                "\n\nReturn only the revised execution structure in this response. Do not execute the task yet.";
            routePromptToAgent(directive.worker_id, revise_prompt, true,
                               directive.worker_id + "-plan-revise-supervisor");
            updateWorkerLaneState(s_, directive.worker_id, [&](WorkerSubplanState::LaneStateSnapshot& lane_state) {
                lane_state.current_round = std::min(3, std::max(2, lane_state.current_round + 1));
                lane_state.round_objective = laneRoundObjectiveFor(lane_state.current_round);
                lane_state.convergence_status = "needs_rework";
                lane_state.open_blocker = instruction;
            });
            updateAgentStatus(directive.worker_id, "planning");
            syncWorkstreamStatus(directive.worker_id, "needs_rework",
                                 "supervisor redirected the worker execution contract");
        } else {
            std::string corrective_prompt =
                "Supervisor correction from " + supervisor_id + " inside Wizard Team App.\n\n"
                "Your previous run was interrupted because the team lead wants a more direct course.\n"
                "Follow this replacement instruction exactly:\n" + instruction + "\n\n"
                + buildOriginalTaskBlock(s_) +
                buildLaneStateBlockForWorker(s_, directive.worker_id) +
                "\n\nReport only the concrete result you directly completed and verified after following this corrected direction.";

            routePromptToAgent(directive.worker_id, corrective_prompt, true,
                               directive.worker_id + "-redirect");
            updateWorkerLaneState(s_, directive.worker_id, [&](WorkerSubplanState::LaneStateSnapshot& lane_state) {
                lane_state.current_round = std::min(3, std::max(2, lane_state.current_round + 1));
                lane_state.round_objective = laneRoundObjectiveFor(lane_state.current_round);
                lane_state.convergence_status = "needs_rework";
                lane_state.open_blocker = instruction;
            });
            if (isPrimaryWorkerId(directive.worker_id)) {
                updateAgentStatus(directive.worker_id, "supervising");
                syncWorkstreamStatus(directive.worker_id, "working",
                                     "supervisor redirected the live workstream");
            } else {
                updateAgentStatus(directive.worker_id, "working");
            }
        }
        ++s_.worker_redirects_without_progress[directive.worker_id];
        s_.worker_transcript_size_at_redirect[directive.worker_id] = transcript_size;
        s_.worker_progress_marker_at_redirect[directive.worker_id] =
            buildWorkerRedirectProgressMarker(directive.worker_id);
        s_.worker_last_redirect_instruction[directive.worker_id] = normalized_instruction;
        deactivateActiveInterventionsForAgent(
            directive.worker_id, "superseded by new supervisor intervention");
        appendIntervention(
            supervisor_id,
            workstreamIdForAgent(directive.worker_id).empty() ? directive.worker_id : workstreamIdForAgent(directive.worker_id),
            directive.worker_id,
            directive.mode == SupervisorDirectiveMode::Stop ? "pause" : "redirect",
            instruction,
            "supervisor intervention applied to this branch",
            directive.mode == SupervisorDirectiveMode::Stop,
            80,
            true);
        ++applied;

        std::string message;
        if (needs_subplan_revision) {
            if (directive.mode == SupervisorDirectiveMode::Stop) {
                message = displayNameForAgentIdUtf8(supervisor_id) + " sent " + label + " back for sub-plan revision.";
            } else {
                message = displayNameForAgentIdUtf8(supervisor_id) + " redirected " + label + "'s sub-plan.";
            }
        } else {
            std::string action = directive.mode == SupervisorDirectiveMode::Stop ? "stopped and restarted" : "redirected";
            message = displayNameForAgentIdUtf8(supervisor_id) + " " + action + " " + label + ".";
        }
        delegate_->onChatLine(ChatLineRole::Dim, "System", message, needs_subplan_revision);
    }
    rebuildInspectionState();
    return applied;
}

// ── Stall recovery (Step 5g) ─────────────────────────────────────

std::string TeamWorkflowController::buildLeaderSupervisionProgressMarker(
    const std::string& leader_id) const {
    if (!isLeaderId(leader_id)) {
        return {};
    }

    std::ostringstream marker;
    marker << "phase=" << currentPhaseLabel()
           << ";workers_done=" << s_.workers_done
           << ";plan_pending=" << (s_.plan_review_pending ? 1 : 0)
           << ";synthesis=" << s_.synthesis_result.size()
           << ";validation=" << s_.validation_result.size();

    auto append_subject = [&](const std::string& subject_id) {
        bool finished = false;
        if (auto finished_it = s_.worker_finished.find(subject_id);
            finished_it != s_.worker_finished.end()) {
            finished = finished_it->second;
        }
        marker << ";" << subject_id
               << ":done=" << (finished ? 1 : 0)
               << ":resume=" << (hasPendingResume(subject_id) ? 1 : 0)
               << ":transcript=" << delegate_->agentTranscriptSize(subject_id);
        if (auto completed_it = s_.last_completed_response.find(subject_id);
            completed_it != s_.last_completed_response.end()) {
            marker << ":result=" << completed_it->second.size();
        }
        if (auto review_it = s_.completion_review_states.find(subject_id);
            review_it != s_.completion_review_states.end()) {
            const auto& review = review_it->second;
            marker << ":primary=" << (review.primary_review_complete ? 1 : 0)
                   << ":primary_revise=" << (review.primary_wants_revision ? 1 : 0)
                   << ":secondary=" << (review.secondary_review_complete ? 1 : 0)
                   << ":secondary_revise=" << (review.secondary_wants_revision ? 1 : 0);
        }
        if (auto subplan_it = s_.worker_subplan_states.find(subject_id);
            subplan_it != s_.worker_subplan_states.end()) {
            const auto& subplan = subplan_it->second;
            marker << ":plan=" << subplan.plan.size()
                   << ":launch=" << (subplan.subworkers_launched ? 1 : 0)
                   << ":synth=" << (subplan.synthesis_started ? 1 : 0)
                   << ":er=" << (subplan.erasmus_review_complete ? 1 : 0)
                   << ":fr=" << (subplan.fenrus_review_complete ? 1 : 0)
                   << ":er_revise=" << (subplan.erasmus_wants_revision ? 1 : 0)
                   << ":fr_revise=" << (subplan.fenrus_wants_revision ? 1 : 0);
        }
    };

    for (const auto& subject_id : superviseeIds(leader_id)) {
        append_subject(subject_id);
    }
    if (s_.phase == Phase::Planning || s_.phase == Phase::Synthesis ||
        s_.phase == Phase::Validation) {
        marker << ";erasmus_history=" << s_.erasmus_history.size()
               << ";fenrus_history=" << s_.fenrus_history.size();
    }
    return marker.str();
}

std::string TeamWorkflowController::buildWorkerRedirectProgressMarker(
    const std::string& worker_id) const {
    std::ostringstream marker;
    marker << "agent=" << worker_id
           << ";derived="
           << (delegate_ ? delegate_->agentDerivedVisibleStatus(worker_id) : std::string{})
           << ";pending=" << (hasPendingResume(worker_id) ? 1 : 0)
           << ";active="
           << (delegate_ && delegate_->agentHasActiveOrPendingTurn(worker_id) ? 1 : 0)
           << ";finished="
           << (s_.worker_finished.contains(worker_id) && s_.worker_finished.at(worker_id) ? 1 : 0);

    if (const TreeAgent* agent = findTreeAgent(s_.tree_agents, worker_id)) {
        marker << ";tree=" << agent->status
               << ";children=" << agent->children.size();
        std::size_t done_children = 0;
        for (const auto& child : agent->children) {
            auto done_it = s_.worker_finished.find(child.id);
            if (done_it != s_.worker_finished.end() && done_it->second) {
                ++done_children;
            }
        }
        marker << ";done_children=" << done_children;
    }

    if (delegate_) {
        const auto snap = delegate_->agentProcessSnapshot(worker_id);
        marker << ";awaiting=" << (snap.awaiting_response ? 1 : 0)
               << ";server_wait=" << (snap.waiting_for_server_reply ? 1 : 0)
               << ";tag=" << snap.active_task_tag;
    }

    if (auto review_it = s_.completion_review_states.find(worker_id);
        review_it != s_.completion_review_states.end()) {
        const auto& review = review_it->second;
        marker << ";primary=" << review.primary_reviewer
               << ";primary_done=" << (review.primary_review_complete ? 1 : 0)
               << ";primary_revise=" << (review.primary_wants_revision ? 1 : 0)
               << ";secondary=" << review.secondary_reviewer
               << ";secondary_done=" << (review.secondary_review_complete ? 1 : 0)
               << ";secondary_revise=" << (review.secondary_wants_revision ? 1 : 0);
    }

    if (auto subplan_it = s_.worker_subplan_states.find(worker_id);
        subplan_it != s_.worker_subplan_states.end()) {
        const auto& subplan = subplan_it->second;
        marker << ";subplan=" << subplan.plan.size()
               << ";planned_children=" << subplan.planned_subworker_count
               << ";launch=" << (subplan.subworkers_launched ? 1 : 0)
               << ";synth=" << (subplan.synthesis_started ? 1 : 0)
               << ";er=" << (subplan.erasmus_review_complete ? 1 : 0)
               << ";fr=" << (subplan.fenrus_review_complete ? 1 : 0)
               << ";er_revise=" << (subplan.erasmus_wants_revision ? 1 : 0)
               << ";fr_revise=" << (subplan.fenrus_wants_revision ? 1 : 0)
               << ";direct=" << (subplan.execute_directly ? 1 : 0);
    }

    return marker.str();
}

void TeamWorkflowController::recoverStalledAgents() {
    if (s_.phase == Phase::Idle || s_.phase == Phase::Complete) {
        return;
    }

    const unsigned long long idle_threshold_ms = envUnsignedLongLongOrDefault(
        "WIZARD_TEAM_APP_STALLED_IDLE_MS", kStalledRunRecoveryIdleMs);
    const unsigned long long runtime_threshold_ms = envUnsignedLongLongOrDefault(
        "WIZARD_TEAM_APP_STALLED_RUNTIME_MS", kStalledRunRecoveryRuntimeMs);
    const unsigned long long soft_nudge_idle_ms = envUnsignedLongLongOrDefault(
        "WIZARD_TEAM_APP_SOFT_NUDGE_IDLE_MS",
        std::min(kSoftNudgeIdleMs, kStalledRunRecoveryIdleMs));
    const unsigned long long soft_nudge_runtime_ms = envUnsignedLongLongOrDefault(
        "WIZARD_TEAM_APP_SOFT_NUDGE_RUNTIME_MS",
        std::min(kSoftNudgeRuntimeMs, kStalledRunRecoveryIdleMs));
    const unsigned long long server_wait_threshold_ms = envUnsignedLongLongOrDefault(
        "WIZARD_TEAM_APP_SERVER_WAIT_RECOVERY_MS", kServerWaitRecoveryMs);
    const unsigned long long leader_server_wait_threshold_ms = envUnsignedLongLongOrDefault(
        "WIZARD_TEAM_APP_LEADER_SERVER_WAIT_RECOVERY_MS", kLeaderServerWaitRecoveryMs);
    const unsigned long long artifact_recovery_server_wait_ms = envUnsignedLongLongOrDefault(
        "WIZARD_TEAM_APP_ARTIFACT_RECOVERY_SERVER_WAIT_MS", kArtifactRecoveryServerWaitMs);
    const unsigned long long shared_file_artifact_recovery_server_wait_ms = envUnsignedLongLongOrDefault(
        "WIZARD_TEAM_APP_SHARED_FILE_ARTIFACT_RECOVERY_SERVER_WAIT_MS",
        std::min<unsigned long long>(artifact_recovery_server_wait_ms, 15000ULL));
    const unsigned long long cooldown_ms = envUnsignedLongLongOrDefault(
        "WIZARD_TEAM_APP_STALLED_COOLDOWN_MS", kStalledRunRecoveryCooldownMs);
    const unsigned long long soft_nudge_cooldown_ms = envUnsignedLongLongOrDefault(
        "WIZARD_TEAM_APP_SOFT_NUDGE_COOLDOWN_MS", kStalledRunRecoveryCooldownMs);
    const double max_cpu_percent =
        envDoubleOrDefault("WIZARD_TEAM_APP_STALLED_CPU_MAX_PERCENT", 1.0);
    const int max_recoveries_without_progress = std::max(
        0, static_cast<int>(envUnsignedLongLongOrDefault(
            "WIZARD_TEAM_APP_MAX_STALL_RECOVERIES_WITHOUT_PROGRESS",
            static_cast<unsigned long long>(kMaxStallRecoveriesWithoutProgress))));
    const int max_soft_nudges_without_progress = std::max(
        0, static_cast<int>(envUnsignedLongLongOrDefault(
            "WIZARD_TEAM_APP_MAX_SOFT_NUDGES_WITHOUT_PROGRESS",
            static_cast<unsigned long long>(kMaxSoftNudgesWithoutProgress))));

    const unsigned long long now_tick = delegate_->currentTickMs();
    bool recovered_any = false;

    std::vector<const TreeAgent*> flat;
    flattenTreeAgents(s_.tree_agents, flat);
    for (const TreeAgent* agent : flat) {
        if (!agent) {
            continue;
        }

        const std::string& agent_id = agent->id;
        const auto clear_soft_nudge_state = [&]() {
            s_.agent_last_soft_nudge_tick.erase(agent_id);
            s_.agent_soft_nudge_output_size.erase(agent_id);
            s_.agent_soft_nudge_count.erase(agent_id);
            s_.agent_soft_nudge_scope.erase(agent_id);
            s_.agent_soft_nudge_progress_marker.erase(agent_id);
        };
        auto snap = delegate_->agentProcessSnapshot(agent_id);
        const auto managed = delegate_->agentManagedTerminalSnapshot(agent_id);
        const bool managed_prompt_blocked = managedTerminalIsPromptBlocked(managed);
        const bool managed_plan_mode = managedTerminalIsPlanMode(managed);
        const bool managed_trust_prompt = managedTerminalTrustRecoveryEligible(managed);
        const std::string managed_trust_marker =
            managed.managed_session_id.empty() ? agent_id : managed.managed_session_id;
        if (!snap.exists || snap.is_done) {
            s_.agent_last_stall_recovery_tick.erase(agent_id);
            s_.agent_stall_output_size.erase(agent_id);
            s_.agent_stall_recovery_count.erase(agent_id);
            s_.agent_stall_recovery_scope.erase(agent_id);
            s_.agent_stall_progress_marker.erase(agent_id);
            s_.agent_trust_recovery_marker.erase(agent_id);
            clear_soft_nudge_state();
            continue;
        }

        // Legacy pipe processes don't use the exec transport mechanisms.
        // Use a simple runtime-based stall check.
        if (!snap.uses_exec_transport && snap.backend_is_legacy_pipe) {
            const unsigned long long run_ms = snap.run_ms;
            const unsigned long long idle_ms = snap.idle_ms;
            if (run_ms >= runtime_threshold_ms && idle_ms >= idle_threshold_ms) {
                auto last_tick_it = s_.agent_last_stall_recovery_tick.find(agent_id);
                if (last_tick_it != s_.agent_last_stall_recovery_tick.end() &&
                    (now_tick - last_tick_it->second) < cooldown_ms) {
                    continue;
                }
                int recovery_count = 0;
                if (auto it = s_.agent_stall_recovery_count.find(agent_id);
                    it != s_.agent_stall_recovery_count.end()) {
                    recovery_count = it->second;
                }
                if (recovery_count >= max_recoveries_without_progress) {
                    continue;
                }
                std::string reason = "legacy pipe stalled: no output for " +
                    std::to_string(idle_ms / 1000) + "s, runtime " +
                    std::to_string(run_ms / 1000) + "s";
                if (delegate_->abortStalledAgent(agent_id, reason)) {
                    s_.agent_last_stall_recovery_tick[agent_id] = now_tick;
                    s_.agent_stall_recovery_count[agent_id] = recovery_count + 1;
                    std::string label = agent->label.empty()
                        ? displayNameForAgentIdUtf8(agent_id) : toUtf8(agent->label);
                    delegate_->onChatLine(
                        ChatLineRole::Error, "System",
                        "Health watchdog killed stalled legacy pipe process for " + label + ".");
                    recovered_any = true;
                }
            }
            continue;
        }

        if (!snap.uses_exec_transport) {
            s_.agent_last_stall_recovery_tick.erase(agent_id);
            s_.agent_stall_output_size.erase(agent_id);
            s_.agent_stall_recovery_count.erase(agent_id);
            s_.agent_stall_recovery_scope.erase(agent_id);
            s_.agent_stall_progress_marker.erase(agent_id);
            s_.agent_trust_recovery_marker.erase(agent_id);
            clear_soft_nudge_state();
            continue;
        }

        if (hasPendingResume(agent_id)) {
            clear_soft_nudge_state();
            continue;
        }

        if (managed_trust_prompt) {
            const auto trust_marker_it = s_.agent_trust_recovery_marker.find(agent_id);
            const bool trust_already_requested =
                trust_marker_it != s_.agent_trust_recovery_marker.end() &&
                trust_marker_it->second == managed_trust_marker;
            if (!trust_already_requested) {
                const std::string trust_cwd =
                    !trimCopy(s_.pending_trust_project).empty()
                        ? s_.pending_trust_project
                        : s_.target_project_path;
                if (!trimCopy(trust_cwd).empty()) {
                    s_.agent_trust_recovery_marker[agent_id] = managed_trust_marker;
                    const bool trust_ok = delegate_->requestProjectTrust(trust_cwd);
                    std::string label = agent->label.empty()
                        ? displayNameForAgentIdUtf8(agent_id) : toUtf8(agent->label);
                    delegate_->onChatLine(
                        trust_ok ? ChatLineRole::Dim : ChatLineRole::Error,
                        "System",
                        (trust_ok ? "Requested project trust recovery for "
                                  : "Trust recovery request failed for ") +
                            label + ".");
                    recovered_any = recovered_any || trust_ok;
                }
            }
        } else {
            s_.agent_trust_recovery_marker.erase(agent_id);
        }

        const bool leader_oversight_scope =
            isLeaderId(agent_id) && startsWith(snap.active_task_tag, "oversight-");
        const std::string progress_marker =
            leader_oversight_scope ? buildLeaderSupervisionProgressMarker(agent_id) : std::string{};
        const bool tracked_leader_scope =
            s_.agent_stall_recovery_scope.find(agent_id) != s_.agent_stall_recovery_scope.end() &&
            s_.agent_stall_recovery_scope[agent_id] == "leader-oversight";
        bool recovered_progress = false;
        if (tracked_leader_scope) {
            auto marker_it = s_.agent_stall_progress_marker.find(agent_id);
            if (marker_it != s_.agent_stall_progress_marker.end()) {
                std::string current_marker = progress_marker.empty()
                    ? buildLeaderSupervisionProgressMarker(agent_id)
                    : progress_marker;
                recovered_progress = marker_it->second != current_marker;
            }
        }
        const bool tracked_soft_nudge_leader_scope =
            s_.agent_soft_nudge_scope.find(agent_id) != s_.agent_soft_nudge_scope.end() &&
            s_.agent_soft_nudge_scope[agent_id] == "leader-oversight";
        bool recovered_soft_nudge_progress = false;
        if (tracked_soft_nudge_leader_scope) {
            auto marker_it = s_.agent_soft_nudge_progress_marker.find(agent_id);
            if (marker_it != s_.agent_soft_nudge_progress_marker.end()) {
                std::string current_marker = progress_marker.empty()
                    ? buildLeaderSupervisionProgressMarker(agent_id)
                    : progress_marker;
                recovered_soft_nudge_progress = marker_it->second != current_marker;
            }
        }

        if (!snap.awaiting_response && !managed_prompt_blocked && !managed_plan_mode) {
            const std::size_t output_size = snap.meaningful_output_size;
            auto size_it = s_.agent_stall_output_size.find(agent_id);
            auto soft_nudge_size_it = s_.agent_soft_nudge_output_size.find(agent_id);
            if (recovered_progress ||
                (size_it != s_.agent_stall_output_size.end() && output_size > size_it->second &&
                 !tracked_leader_scope)) {
                if (size_it != s_.agent_stall_output_size.end()) {
                    s_.agent_stall_output_size.erase(size_it);
                }
                s_.agent_stall_recovery_count.erase(agent_id);
                s_.agent_stall_recovery_scope.erase(agent_id);
                s_.agent_stall_progress_marker.erase(agent_id);
            }
            if (recovered_soft_nudge_progress ||
                (soft_nudge_size_it != s_.agent_soft_nudge_output_size.end() &&
                 output_size > soft_nudge_size_it->second &&
                 !tracked_soft_nudge_leader_scope)) {
                clear_soft_nudge_state();
            }
            s_.agent_last_stall_recovery_tick.erase(agent_id);
            continue;
        }

        const unsigned long long idle_ms = snap.idle_ms;
        const unsigned long long run_ms = snap.run_ms;
        const unsigned long long server_wait_ms = snap.server_wait_ms;
        const bool server_waiting = snap.waiting_for_server_reply;
        unsigned long long effective_server_wait_threshold_ms = server_wait_threshold_ms;
        if (isLeaderId(agent_id)) {
            effective_server_wait_threshold_ms =
                std::min(effective_server_wait_threshold_ms, leader_server_wait_threshold_ms);
        }
        const double cpu_percent = delegate_->agentCpuUsagePercent(agent_id);
        bool stalled = false;
        if (managed_prompt_blocked || managed_plan_mode) {
            stalled = false;
        } else if (server_waiting) {
            stalled = idle_ms >= idle_threshold_ms &&
                server_wait_ms >= effective_server_wait_threshold_ms;
        } else {
            stalled = idle_ms >= idle_threshold_ms &&
                run_ms >= runtime_threshold_ms &&
                cpu_percent <= max_cpu_percent;
        }
        const bool soft_nudge_due =
            !managed_prompt_blocked &&
            !server_waiting &&
            idle_ms >= soft_nudge_idle_ms &&
            run_ms >= soft_nudge_runtime_ms &&
            (managed_plan_mode || cpu_percent <= max_cpu_percent);
        if (server_waiting &&
            server_wait_ms >= artifact_recovery_server_wait_ms &&
            isPrimaryWorkerId(agent_id) &&
            !s_.worker_finished[agent_id] &&
            !s_.last_completed_response.contains(agent_id) &&
            !s_.completion_review_states.contains(agent_id)) {
            auto subplan_it = s_.worker_subplan_states.find(agent_id);
            if (subplan_it != s_.worker_subplan_states.end() &&
                subplan_it->second.execute_directly &&
                !subplan_it->second.subworkers_launched &&
                !subplan_it->second.synthesis_started) {
                if (auto recovered = buildRecoveredWorkerResultFromArtifact(
                        s_, agent_id, subplan_it->second, server_wait_ms)) {
                    (void)delegate_->abortStalledAgent(
                        agent_id,
                        "completed artifact recovered while Codex reply was stalled");
                    handleCompletedPrompt(
                        agent_id,
                        agent_id + "-task-artifact-recovery",
                        *recovered);
                    delegate_->onRunLogEvent("artifact_worker_recovered", agent_id);
                    recovered_any = true;
                    continue;
                }
            }
        }
        if (server_waiting &&
            server_wait_ms >= shared_file_artifact_recovery_server_wait_ms &&
            isPrimaryWorkerId(agent_id) &&
            isExplicitSerialSharedFileContributionTask(s_) &&
            !s_.worker_finished[agent_id] &&
            !s_.last_completed_response.contains(agent_id) &&
            !s_.completion_review_states.contains(agent_id)) {
            if (auto recovered = buildRecoveredSharedFileContributionResultFromArtifact(s_, agent_id)) {
                (void)delegate_->abortStalledAgent(
                    agent_id,
                    "completed shared-file contribution recovered while Codex reply was stalled");
                handleCompletedPrompt(
                    agent_id,
                    agent_id + "-task-artifact-recovery",
                    *recovered);
                delegate_->onRunLogEvent("shared_file_artifact_worker_recovered", agent_id);
                recovered_any = true;
                continue;
            }
        }
        const std::size_t output_size = snap.meaningful_output_size;
        auto soft_nudge_size_it = s_.agent_soft_nudge_output_size.find(agent_id);
        if (soft_nudge_size_it != s_.agent_soft_nudge_output_size.end() &&
            output_size > soft_nudge_size_it->second &&
            !tracked_soft_nudge_leader_scope) {
            soft_nudge_size_it->second = output_size;
            s_.agent_soft_nudge_count[agent_id] = 0;
        }

        if (soft_nudge_due) {
            int soft_nudge_count = s_.agent_soft_nudge_count[agent_id];
            auto nudge_tick_it = s_.agent_last_soft_nudge_tick.find(agent_id);
            const bool soft_nudge_cooldown_active =
                nudge_tick_it != s_.agent_last_soft_nudge_tick.end() &&
                now_tick > nudge_tick_it->second &&
                now_tick - nudge_tick_it->second < soft_nudge_cooldown_ms;
            if (soft_nudge_count < max_soft_nudges_without_progress &&
                !soft_nudge_cooldown_active) {
                std::ostringstream nudge_reason;
                if (managed_plan_mode) {
                    nudge_reason << "managed terminal stayed in plan mode for "
                                 << (idle_ms / 1000ULL) << "s";
                } else {
                    nudge_reason << "soft nudger after " << (idle_ms / 1000ULL)
                                 << "s without meaningful output";
                }
                if (delegate_->nudgeStalledAgent(
                        agent_id,
                        "go on",
                        nextTag(agent_id + "-soft-nudge"),
                        nudge_reason.str())) {
                    s_.agent_last_soft_nudge_tick[agent_id] = now_tick;
                    s_.agent_soft_nudge_output_size[agent_id] = output_size;
                    s_.agent_soft_nudge_count[agent_id] = soft_nudge_count + 1;
                    s_.agent_soft_nudge_scope[agent_id] =
                        leader_oversight_scope ? "leader-oversight" : "";
                    if (leader_oversight_scope) {
                        s_.agent_soft_nudge_progress_marker[agent_id] = progress_marker;
                    } else {
                        s_.agent_soft_nudge_progress_marker.erase(agent_id);
                    }
                    std::string label = agent->label.empty()
                        ? displayNameForAgentIdUtf8(agent_id) : toUtf8(agent->label);
                    delegate_->onChatLine(
                        ChatLineRole::Dim, "System",
                        "Soft nudger pinged stalled work for " + label + ".");
                    continue;
                }
            }
        }
        if (!stalled) {
            auto size_it = s_.agent_stall_output_size.find(agent_id);
            if (recovered_progress ||
                (size_it != s_.agent_stall_output_size.end() && output_size > size_it->second &&
                 !tracked_leader_scope)) {
                if (size_it != s_.agent_stall_output_size.end()) {
                    s_.agent_stall_output_size.erase(size_it);
                }
                s_.agent_stall_recovery_count.erase(agent_id);
                s_.agent_stall_recovery_scope.erase(agent_id);
                s_.agent_stall_progress_marker.erase(agent_id);
            }
            if (recovered_soft_nudge_progress ||
                (soft_nudge_size_it != s_.agent_soft_nudge_output_size.end() &&
                 output_size > soft_nudge_size_it->second &&
                 !tracked_soft_nudge_leader_scope)) {
                clear_soft_nudge_state();
            }
            s_.agent_last_stall_recovery_tick.erase(agent_id);
            continue;
        }

        auto size_it = s_.agent_stall_output_size.find(agent_id);
        if (size_it != s_.agent_stall_output_size.end() && output_size > size_it->second &&
            !tracked_leader_scope) {
            size_it->second = output_size;
            s_.agent_stall_recovery_count[agent_id] = 0;
        }

        int recovery_count = s_.agent_stall_recovery_count[agent_id];
        if (recovery_count >= max_recoveries_without_progress) {
            s_.agent_last_stall_recovery_tick[agent_id] = now_tick;
            continue;
        }

        auto cooldown_it = s_.agent_last_stall_recovery_tick.find(agent_id);
        if (cooldown_it != s_.agent_last_stall_recovery_tick.end() &&
            now_tick > cooldown_it->second &&
            now_tick - cooldown_it->second < cooldown_ms) {
            continue;
        }

        std::ostringstream reason;
        if (server_waiting) {
            reason << "request already accepted by Codex; waiting for server reply for "
                   << (server_wait_ms / 1000ULL) << "s with no new protocol output";
            if (isLeaderId(agent_id) &&
                effective_server_wait_threshold_ms < server_wait_threshold_ms) {
                reason << " on a leader supervision turn";
            }
        } else if (idle_ms >= idle_threshold_ms) {
            reason << "no output for " << (idle_ms / 1000ULL)
                   << "s with low CPU (" << std::fixed << std::setprecision(1)
                   << cpu_percent << "%)";
        } else {
            reason << "run timeout after " << (run_ms / 1000ULL)
                   << "s with low CPU (" << std::fixed << std::setprecision(1)
                   << cpu_percent << "%)";
        }

        if (!delegate_->abortStalledAgent(agent_id, reason.str())) {
            continue;
        }

        s_.agent_last_stall_recovery_tick[agent_id] = now_tick;
        s_.agent_stall_output_size[agent_id] = output_size;
        s_.agent_stall_recovery_count[agent_id] = recovery_count + 1;
        s_.agent_stall_recovery_scope[agent_id] =
            leader_oversight_scope ? "leader-oversight" : "";
        if (leader_oversight_scope) {
            s_.agent_stall_progress_marker[agent_id] = progress_marker;
        } else {
            s_.agent_stall_progress_marker.erase(agent_id);
        }
        std::string label = agent->label.empty()
            ? displayNameForAgentIdUtf8(agent_id) : toUtf8(agent->label);
        delegate_->onChatLine(
            ChatLineRole::Error, "System",
            "Health watchdog restarted stalled work for " + label + ".");

        if (isSubworkerId(agent_id)) {
            maybeEscalateSubworkerModel(
                agent_id, "stalled", recovery_count + 1);
        }

        // Refresh snapshot to honor finished-but-unhandled state after abort.
        auto post_snap = delegate_->agentProcessSnapshot(agent_id);
        if (post_snap.has_finished_run && !post_snap.completion_handled) {
            delegate_->markAgentTerminationHandled(agent_id);
        }
        recovered_any = true;
    }

    if (recovered_any) {
        if (s_.network_available && !s_.pending_agent_resumes.empty()) {
            delegate_->requestResumePendingAgentPrompts("System", true);
        }
    }
}
