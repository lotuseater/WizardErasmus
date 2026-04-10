#pragma once

// Platform-neutral types shared between Win32 and macOS team app shells.
// Must not include <windows.h> or any platform-specific headers.

#include <algorithm>
#include <cctype>
#include <cstdint>
#include <cwctype>
#include <filesystem>
#include <optional>
#include <sstream>
#include <string>
#include <string_view>
#include <vector>

namespace team_app {

// ── Enums ─────────────────────────────────────────────────────────

enum class Phase { Idle, Planning, Execution, Synthesis, Validation, Complete };

enum class WorkerMode { Direct, Preprocessed, Tips };

enum class TeamRunMode { Simple, Full };

enum class StateAuditTrigger { Transition, Periodic };

enum class TerminalPresentationMode { Raw, Mixed, Readable };

// Semantic role for chat lines — platform shells map to actual colors.
enum class ChatLineRole {
    System,
    Erasmus,
    Fenrus,
    Erana,
    Worker,
    Error,
    User,
    Dim,
};

// ── Data structs ──────────────────────────────────────────────────

struct ChatLine {
    std::wstring sender;
    std::wstring text;
    std::uint32_t color;     // COLORREF-compatible (0x00BBGGRR)
    bool plan_related = false;
};

struct TreeAgent {
    std::string id;
    std::wstring label;
    std::string role;
    std::string status;
    std::vector<TreeAgent> children;
};

struct WorkerSubplanState {
    std::string assignment;
    std::string plan;
    std::string erasmus_review;
    std::string fenrus_review;
    int review_round = 0;
    bool erasmus_review_complete = false;
    bool fenrus_review_complete = false;
    bool erasmus_wants_revision = false;
    bool fenrus_wants_revision = false;
    bool subworkers_launched = false;
    bool synthesis_started = false;
};

struct CompletionReviewState {
    std::string primary_reviewer;
    std::string secondary_reviewer;
    std::string primary_review;
    std::string secondary_review;
    int review_round = 0;
    bool primary_review_complete = false;
    bool secondary_review_complete = false;
    bool primary_wants_revision = false;
    bool secondary_wants_revision = false;
};

struct PendingResume {
    std::string prompt;
    std::string tag;
    std::string detail;
    bool wait_for_network = false;
    bool automatic_retry = false;
    int resume_attempts = 0;
    unsigned long long queued_tick = 0;
    unsigned long long next_retry_tick = 0;
};

struct RecentRestoreEntry {
    std::filesystem::path state_path;
    std::filesystem::path run_dir;
    std::string session_id;
    std::string session_title;
    std::string task_excerpt;
    std::string phase;
    std::string saved_at;
    std::string project_path;
    unsigned int session_pid = 0;
    std::string shutdown_state;
};

struct TokenMetrics {
    int total_agent_calls = 0;
    int preprocessed_calls = 0;
    int local_llm_calls = 0;
    int fallback_count = 0;
    int estimated_tokens_saved = 0;
    int interactive_sessions = 0;
    int subworker_light_model_launches = 0;
    int subworker_strong_model_launches = 0;
    int subworker_escalations = 0;
};

// ── Constants ─────────────────────────────────────────────────────

constexpr int kWorkerCount = 3;
constexpr int kMaxReviewRounds = 3;
constexpr int kMaxPlanRecoveryAttempts = 1;
constexpr int kMaxRedirectsWithoutProgress = 2;
constexpr char kEranaId[] = "Erana";

// ── Free helper functions ─────────────────────────────────────────

inline std::string trimCopy(std::string value) {
    auto is_space = [](unsigned char ch) { return ch <= ' '; };
    while (!value.empty() && is_space(static_cast<unsigned char>(value.front()))) {
        value.erase(value.begin());
    }
    while (!value.empty() && is_space(static_cast<unsigned char>(value.back()))) {
        value.pop_back();
    }
    return value;
}

inline std::wstring trimCopy(std::wstring value) {
    while (!value.empty() && iswspace(value.front())) {
        value.erase(value.begin());
    }
    while (!value.empty() && iswspace(value.back())) {
        value.pop_back();
    }
    return value;
}

inline std::string toLowerCopy(std::string value) {
    for (auto& ch : value) {
        ch = static_cast<char>(std::tolower(static_cast<unsigned char>(ch)));
    }
    return value;
}

inline bool startsWith(std::string_view text, std::string_view prefix) {
    return text.size() >= prefix.size() && text.substr(0, prefix.size()) == prefix;
}

inline bool endsWith(std::string_view text, std::string_view suffix) {
    return text.size() >= suffix.size() &&
        text.substr(text.size() - suffix.size()) == suffix;
}

inline std::string normalizeWhitespace(std::string value) {
    std::string normalized;
    normalized.reserve(value.size());
    bool in_space = false;
    for (unsigned char ch : value) {
        if (std::isspace(ch) != 0) {
            if (!in_space && !normalized.empty()) {
                normalized.push_back(' ');
            }
            in_space = true;
            continue;
        }
        normalized.push_back(static_cast<char>(ch));
        in_space = false;
    }
    return trimCopy(normalized);
}

// ── Tree agent helpers ────────────────────────────────────────────

inline void flattenTreeAgents(const std::vector<TreeAgent>& agents,
                              std::vector<const TreeAgent*>& flat) {
    for (const auto& agent : agents) {
        flat.push_back(&agent);
        flattenTreeAgents(agent.children, flat);
    }
}

inline size_t countTreeAgents(const std::vector<TreeAgent>& agents) {
    size_t count = 0;
    for (const auto& agent : agents) {
        ++count;
        count += countTreeAgents(agent.children);
    }
    return count;
}

inline const TreeAgent* findTreeAgent(const std::vector<TreeAgent>& agents,
                                       const std::string& id) {
    for (const auto& agent : agents) {
        if (agent.id == id) {
            return &agent;
        }
        if (const TreeAgent* child = findTreeAgent(agent.children, id)) {
            return child;
        }
    }
    return nullptr;
}

inline TreeAgent* findTreeAgentMutable(std::vector<TreeAgent>& agents,
                                        const std::string& id) {
    for (auto& agent : agents) {
        if (agent.id == id) {
            return &agent;
        }
        if (TreeAgent* child = findTreeAgentMutable(agent.children, id)) {
            return child;
        }
    }
    return nullptr;
}

// ── Agent ID predicates ───────────────────────────────────────────

inline bool isPrimaryWorkerId(std::string_view id) {
    return id == "worker-1" || id == "worker-2" || id == "worker-3";
}

inline bool isSubworkerId(std::string_view id) {
    return id.find("-subworker-") != std::string_view::npos;
}

inline bool isLeaderId(std::string_view id) {
    return id == "erasmus" || id == "fenrus";
}

inline bool isEranaId(std::string_view id) {
    return id == kEranaId;
}

inline std::string parentWorkerIdForSubworker(std::string_view id) {
    size_t pos = id.find("-subworker-");
    if (pos == std::string_view::npos) {
        return {};
    }
    return std::string(id.substr(0, pos));
}

inline std::string subworkerIdFor(const std::string& worker_id, int sub_index) {
    return worker_id + "-subworker-" + std::to_string(sub_index);
}

inline std::string subworkerLabelForUtf8(const std::string& worker_id, int sub_index) {
    std::string base = "Subworker ";
    if (worker_id == "worker-1") return base + "1." + std::to_string(sub_index);
    if (worker_id == "worker-2") return base + "2." + std::to_string(sub_index);
    if (worker_id == "worker-3") return base + "3." + std::to_string(sub_index);
    return base + worker_id + "." + std::to_string(sub_index);
}

inline std::string primaryWorkerIdFromTag(const std::string& tag) {
    for (const auto& worker_id : { std::string("worker-1"), std::string("worker-2"), std::string("worker-3") }) {
        if (tag.find(worker_id) != std::string::npos) {
            return worker_id;
        }
    }
    return {};
}

inline std::string peerLeaderId(std::string_view leader_id) {
    if (leader_id == "erasmus") return "fenrus";
    if (leader_id == "fenrus") return "erasmus";
    return {};
}

inline std::string baseAgentIdFromProcess(const std::string& id) {
    if (startsWith(id, "erasmus")) return "erasmus";
    if (startsWith(id, "fenrus")) return "fenrus";
    if (startsWith(id, "Erana")) return kEranaId;
    if (startsWith(id, "worker-1")) return "worker-1";
    if (startsWith(id, "worker-2")) return "worker-2";
    if (startsWith(id, "worker-3")) return "worker-3";
    size_t dash = id.find('-');
    return dash == std::string::npos ? id : id.substr(0, dash);
}

// ── Section extraction helpers ────────────────────────────────────

inline std::string extractIndexedSection(const std::string& plan,
                                          const std::string& noun,
                                          int index, int max_index) {
    std::string lower = toLowerCopy(plan);
    std::vector<std::string> patterns = {
        noun + " " + std::to_string(index),
        noun + " #" + std::to_string(index),
        noun + "-" + std::to_string(index),
    };

    size_t begin = std::string::npos;
    for (const auto& pattern : patterns) {
        begin = lower.find(pattern);
        if (begin != std::string::npos) {
            break;
        }
    }
    if (begin == std::string::npos) {
        return {};
    }

    size_t end = plan.size();
    for (int next = index + 1; next <= max_index; ++next) {
        for (const auto& pattern : {
            std::string(noun + " " + std::to_string(next)),
            std::string(noun + " #" + std::to_string(next)),
            std::string(noun + "-" + std::to_string(next))
        }) {
            size_t pos = lower.find(pattern, begin + 1);
            if (pos != std::string::npos) {
                end = std::min(end, pos);
            }
        }
    }
    return trimCopy(plan.substr(begin, end - begin));
}

inline std::string extractWorkerSection(const std::string& plan, int worker_index) {
    return extractIndexedSection(plan, "worker", worker_index, kWorkerCount);
}

inline std::string extractSubworkerSection(const std::string& plan, int subworker_index) {
    return extractIndexedSection(plan, "subworker", subworker_index, kWorkerCount);
}

// ── Display helpers ───────────────────────────────────────────────

inline std::string promptIdentityForAgent(std::string_view agent_id) {
    if (agent_id == "erasmus") return "Erasmus";
    if (agent_id == "fenrus") return "Fenrus";
    if (agent_id == kEranaId) return "Erana";
    return std::string(agent_id);
}

// UTF-8 display name for agent IDs (platform-neutral equivalent of displayNameForAgentId).
inline std::string displayNameForAgentIdUtf8(std::string_view agent_id) {
    if (agent_id == "erasmus") return "Erasmus";
    if (agent_id == "fenrus") return "Fenrus";
    if (agent_id == kEranaId) return "Erana";
    if (agent_id.find("worker-") == 0) {
        size_t worker_num_pos = 7; // length of "worker-"
        size_t subworker_pos = agent_id.find("-subworker-");
        if (subworker_pos == std::string_view::npos) {
            return "Worker " + std::string(agent_id.substr(worker_num_pos));
        }
        std::string worker_num(agent_id.substr(worker_num_pos, subworker_pos - worker_num_pos));
        std::string subworker_num(agent_id.substr(subworker_pos + 11)); // 11 = length of "-subworker-"
        return "Subworker " + worker_num + "." + subworker_num;
    }
    return std::string(agent_id);
}

// Narrow a wstring to UTF-8 (only safe for ASCII content; used for agent labels).
inline std::string toUtf8(const std::wstring& ws) {
    std::string s;
    s.reserve(ws.size());
    for (wchar_t ch : ws) {
        s.push_back(static_cast<char>(ch < 128 ? ch : '?'));
    }
    return s;
}

inline void appendUniqueScope(std::vector<std::string>& scopes, const std::string& scope) {
    if (trimCopy(scope).empty()) return;
    if (std::find(scopes.begin(), scopes.end(), scope) == scopes.end()) {
        scopes.push_back(scope);
    }
}

// ── Review/parsing enums and types ───────────────────────────────

enum class ReviewDecision { Unknown, Approve, Revise };

enum class SupervisorDirectiveMode { Continue, Redirect, Stop };

struct SupervisorDirective {
    std::string worker_id;
    SupervisorDirectiveMode mode = SupervisorDirectiveMode::Continue;
    std::string instruction;
};

inline std::string normalizeSupervisorInstruction(const std::string& instruction) {
    return toLowerCopy(normalizeWhitespace(instruction));
}

enum class FollowUpActionMode { None, Defer, Adjust, Start };

struct FollowUpDecision {
    std::string reply;
    FollowUpActionMode mode = FollowUpActionMode::None;
    std::string detail;
};

// ── Response parsing helpers ─────────────────────────────────────

inline ReviewDecision parseReviewDecision(std::string_view text,
                                          std::string_view approve_token,
                                          std::string_view revise_token) {
    std::string lower = toLowerCopy(std::string(text));
    if (lower.find(revise_token) != std::string::npos) return ReviewDecision::Revise;
    if (lower.find(approve_token) != std::string::npos) return ReviewDecision::Approve;
    if (lower.find("decision:") == std::string::npos &&
        lower.find("revise") != std::string::npos) {
        return ReviewDecision::Revise;
    }
    return ReviewDecision::Unknown;
}

// ── Subworker complexity classifier ───────────────────────────────
// Inline keyword matching to pick the right model for a subworker section.
// Mirrors subworker_classifier.py but avoids subprocess overhead.
inline const std::string& kSubworkerStrongModel() {
    static const std::string value = "claude-opus-4-6";
    return value;
}

inline const std::string& kSubworkerLightModel() {
    static const std::string value = "claude-sonnet-4-5";
    return value;
}

inline std::string classifySubworkerComplexity(const std::string& section,
                                                const std::string& worker_assignment) {
    static const std::vector<std::string> kSimpleKeywords = {
        "review", "format", "formatting", "docs", "documentation",
        "rename", "lint", "linting", "typo", "comment", "comments",
        "verify", "check", "checking", "move", "copy", "list", "count",
        "cleanup", "clean up", "spelling", "whitespace", "style",
        "readme", "changelog", "license", "trivial", "simple",
        "log", "logging", "print", "cosmetic",
    };
    static const std::vector<std::string> kComplexKeywords = {
        "implement", "implementation", "debug", "debugging",
        "security", "vulnerability", "architect", "architecture",
        "refactor", "refactoring", "create", "build", "building",
        "fix", "fixing", "diagnose", "diagnosis", "design",
        "optimize", "optimization", "performance", "concurrency",
        "threading", "async", "integration", "migrate", "migration",
        "rewrite", "restructure", "algorithm", "cryptograph",
        "authentication", "authorization", "injection", "exploit",
    };

    std::string text = section + " " + worker_assignment;
    for (auto& ch : text) {
        ch = static_cast<char>(std::tolower(static_cast<unsigned char>(ch)));
    }
    int simple_hits = 0;
    int complex_hits = 0;
    for (const auto& kw : kSimpleKeywords) {
        if (text.find(kw) != std::string::npos) ++simple_hits;
    }
    for (const auto& kw : kComplexKeywords) {
        if (text.find(kw) != std::string::npos) ++complex_hits;
    }
    if (complex_hits > 0 && complex_hits >= simple_hits) {
        return kSubworkerStrongModel();
    }
    if (simple_hits > 0 && complex_hits == 0) {
        return kSubworkerLightModel();
    }
    return kSubworkerStrongModel();
}

inline bool responseRequestsRevision(std::string text,
                                     std::string_view approve_decision,
                                     std::string_view revise_decision) {
    text = toLowerCopy(std::move(text));
    std::string approve = toLowerCopy(std::string(approve_decision));
    std::string revise = toLowerCopy(std::string(revise_decision));
    bool wants_revision = text.find(revise) != std::string::npos;
    if (!wants_revision && text.find(approve) == std::string::npos) {
        wants_revision = text.find("revise") != std::string::npos ||
            text.find("fail") != std::string::npos;
    }
    return wants_revision;
}

inline std::string reviewSubjectIdFromTag(const std::string& tag) {
    static constexpr std::string_view kMarker = "-review-by-";
    size_t pos = tag.find(kMarker);
    if (pos == std::string::npos) return {};
    return tag.substr(0, pos);
}

inline bool usesFreshReviewContext(std::string_view tag_prefix) {
    return startsWith(tag_prefix, "fenrus-review") ||
        startsWith(tag_prefix, "erasmus-review-") ||
        tag_prefix.find("-review-by-") != std::string_view::npos ||
        startsWith(tag_prefix, "oversight-") ||
        startsWith(tag_prefix, "fenrus-validation");
}

// ── Supervisor directive parsing ─────────────────────────────────

inline std::string matchDirectiveTarget(std::string token,
                                        const std::vector<std::string>& allowed_ids) {
    token = toLowerCopy(trimCopy(token));
    if (token.empty()) return {};
    for (const auto& allowed_id : allowed_ids) {
        if (token == toLowerCopy(allowed_id)) return allowed_id;
        if (isPrimaryWorkerId(allowed_id)) {
            std::string suffix = allowed_id.substr(std::string("worker-").size());
            if (token == "worker " + suffix || token == "worker #" + suffix) return allowed_id;
        }
        if (isSubworkerId(allowed_id)) {
            size_t marker = allowed_id.rfind("-subworker-");
            if (marker != std::string::npos) {
                std::string suffix = allowed_id.substr(marker + std::string("-subworker-").size());
                if (token == "subworker-" + suffix || token == "subworker " + suffix ||
                    token == "subworker #" + suffix) {
                    return allowed_id;
                }
            }
        }
    }
    return {};
}

inline std::optional<SupervisorDirective> parseSupervisorDirectiveLine(
    const std::string& line,
    const std::vector<std::string>& allowed_ids) {
    std::string trimmed = trimCopy(line);
    if (trimmed.empty()) return std::nullopt;
    size_t colon = trimmed.find(':');
    if (colon == std::string::npos) return std::nullopt;
    std::string worker = matchDirectiveTarget(trimCopy(trimmed.substr(0, colon)), allowed_ids);
    if (worker.empty()) return std::nullopt;
    std::string command = trimCopy(trimmed.substr(colon + 1));
    std::string lower_command = toLowerCopy(command);
    SupervisorDirective directive;
    directive.worker_id = worker;
    if (startsWith(lower_command, "continue")) {
        directive.mode = SupervisorDirectiveMode::Continue;
        return directive;
    }
    size_t pipe = command.find('|');
    std::string action = toLowerCopy(trimCopy(command.substr(0, pipe)));
    std::string instruction = pipe == std::string::npos ? std::string() : trimCopy(command.substr(pipe + 1));
    if (action == "redirect" || action == "revise") {
        directive.mode = SupervisorDirectiveMode::Redirect;
        directive.instruction = instruction;
        return directive;
    }
    if (action == "stop" || action == "cancel") {
        directive.mode = SupervisorDirectiveMode::Stop;
        directive.instruction = instruction;
        return directive;
    }
    return std::nullopt;
}

inline std::vector<SupervisorDirective> parseSupervisorDirectives(
    const std::string& response,
    const std::vector<std::string>& allowed_ids) {
    std::vector<SupervisorDirective> directives;
    std::istringstream in(response);
    std::string line;
    while (std::getline(in, line)) {
        if (auto directive = parseSupervisorDirectiveLine(line, allowed_ids)) {
            directives.push_back(*directive);
        }
    }
    return directives;
}

inline std::optional<std::string> parsePeerLeaderNote(const std::string& response) {
    std::istringstream in(response);
    std::string line;
    while (std::getline(in, line)) {
        std::string trimmed = trimCopy(line);
        if (trimmed.empty()) continue;
        size_t split = trimmed.find('|');
        if (split == std::string::npos) split = trimmed.find(':');
        if (split == std::string::npos) continue;
        std::string key = toLowerCopy(trimCopy(trimmed.substr(0, split)));
        if (key != "leader_note" && key != "leader note" && key != "leader-note") continue;
        std::string note = trimCopy(trimmed.substr(split + 1));
        std::string lower_note = toLowerCopy(note);
        if (note.empty() || lower_note == "none" || lower_note == "no note") return std::nullopt;
        return note;
    }
    return std::nullopt;
}

// ── Follow-up decision parsing ───────────────────────────────────

inline std::optional<FollowUpDecision> parseFollowUpDecision(const std::string& response) {
    FollowUpDecision decision;
    bool saw_reply = false;
    bool saw_action = false;
    std::istringstream in(response);
    std::string line;
    while (std::getline(in, line)) {
        std::string trimmed = trimCopy(line);
        if (trimmed.empty()) continue;
        size_t split = trimmed.find('|');
        if (split == std::string::npos) split = trimmed.find(':');
        if (split == std::string::npos) continue;
        std::string key = toLowerCopy(trimCopy(trimmed.substr(0, split)));
        std::string rest = trimCopy(trimmed.substr(split + 1));
        if (key == "reply") { decision.reply = rest; saw_reply = !decision.reply.empty(); continue; }
        if (key != "follow_up" && key != "follow up" && key != "follow-up") continue;
        saw_action = true;
        std::string action = rest;
        std::string detail;
        size_t action_split = rest.find('|');
        if (action_split != std::string::npos) {
            action = trimCopy(rest.substr(0, action_split));
            detail = trimCopy(rest.substr(action_split + 1));
        }
        std::string lower_action = toLowerCopy(action);
        if (lower_action == "defer") { decision.mode = FollowUpActionMode::Defer; decision.detail = detail; }
        else if (lower_action == "start" || lower_action == "begin") { decision.mode = FollowUpActionMode::Start; decision.detail = detail; }
        else if (lower_action == "adjust" || lower_action == "redirect") { decision.mode = FollowUpActionMode::Adjust; decision.detail = detail; }
        else { decision.mode = FollowUpActionMode::None; decision.detail.clear(); }
    }
    if (!saw_reply && !saw_action) return std::nullopt;
    return decision;
}

// ── Erana scope parsing ──────────────────────────────────────────

inline std::string stripTrailingNumericSuffix(std::string value) {
    size_t dash = value.rfind('-');
    if (dash == std::string::npos || dash + 1 >= value.size()) return value;
    if (std::all_of(value.begin() + static_cast<std::ptrdiff_t>(dash + 1), value.end(),
            [](unsigned char ch) { return std::isdigit(ch) != 0; })) {
        value.erase(dash);
    }
    return value;
}

inline std::vector<std::string> eranaScopesFromCommentTag(const std::string& tag) {
    if (!startsWith(tag, "Erana-comment-")) return {};
    std::string base = stripTrailingNumericSuffix(tag.substr(std::string("Erana-comment-").size()));
    std::vector<std::string> scopes;
    if (base == "warmup-task") { appendUniqueScope(scopes, "task"); return scopes; }
    if (base == "initial-plan" || base == "revised-plan") { appendUniqueScope(scopes, "plan"); return scopes; }
    if (startsWith(base, "periodic-")) base = base.substr(std::string("periodic-").size());
    if (endsWith(base, "-revised-subplan") || endsWith(base, "-subplan")) {
        appendUniqueScope(scopes, primaryWorkerIdFromTag(base));
        return scopes;
    }
    if (endsWith(base, "-review")) {
        std::string subject = base.substr(0, base.size() - std::string("-review").size());
        if (isSubworkerId(subject)) {
            appendUniqueScope(scopes, parentWorkerIdForSubworker(subject));
            appendUniqueScope(scopes, subject);
            return scopes;
        }
        appendUniqueScope(scopes, subject);
        return scopes;
    }
    if (isSubworkerId(base)) {
        appendUniqueScope(scopes, parentWorkerIdForSubworker(base));
        appendUniqueScope(scopes, base);
        return scopes;
    }
    appendUniqueScope(scopes, primaryWorkerIdFromTag(base));
    return scopes;
}

inline bool supervisorInstructionRequestsSubworkerLaunch(std::string_view instruction) {
    std::string lower = toLowerCopy(normalizeWhitespace(std::string(instruction)));
    if (lower.empty()) return false;
    return lower.find("launch subworker") != std::string::npos ||
        lower.find("launch all three subworkers") != std::string::npos ||
        lower.find("launch the three subworkers") != std::string::npos ||
        lower.find("stop planning") != std::string::npos ||
        (lower.find("execute it") != std::string::npos &&
         lower.find("sub-plan") != std::string::npos) ||
        (lower.find("sub-plan") != std::string::npos &&
         lower.find("accepted") != std::string::npos &&
         lower.find("launch") != std::string::npos);
}

// ── Misc utility helpers ─────────────────────────────────────────

inline std::string sanitizeUtf8(const std::string& s) {
    std::string out;
    out.reserve(s.size());
    size_t i = 0;
    while (i < s.size()) {
        unsigned char c = static_cast<unsigned char>(s[i]);
        if (c < 0x80) { out.push_back(s[i]); ++i; continue; }
        int len = 0;
        if ((c & 0xE0) == 0xC0) len = 2;
        else if ((c & 0xF0) == 0xE0) len = 3;
        else if ((c & 0xF8) == 0xF0) len = 4;
        else { out += "\xEF\xBF\xBD"; ++i; continue; }
        if (i + len > s.size()) { out += "\xEF\xBF\xBD"; ++i; continue; }
        bool valid = true;
        for (int j = 1; j < len; ++j) {
            if ((static_cast<unsigned char>(s[i + j]) & 0xC0) != 0x80) { valid = false; break; }
        }
        if (valid) { out.append(s, i, len); i += len; }
        else { out += "\xEF\xBF\xBD"; ++i; }
    }
    return out;
}

inline std::string tailExcerpt(const std::string& text, size_t max_chars) {
    if (text.size() <= max_chars) return text;
    return text.substr(text.size() - max_chars);
}

constexpr unsigned long long kAutoResumeRetryBaseMs = 5000ULL;
constexpr unsigned long long kAutoResumeRetryMaxMs  = 60000ULL;

inline unsigned long long automaticResumeRetryDelayMs(int resume_attempts) {
    unsigned long long multiplier = static_cast<unsigned long long>(std::max(1, resume_attempts + 1));
    return std::min(kAutoResumeRetryMaxMs, kAutoResumeRetryBaseMs * multiplier);
}

} // namespace team_app
