// wizard_hooks.exe — single dispatcher replacing per-message Python hook spawns.
//
// Usage:  wizard_hooks <hook_name> [extra args...]
//
// Reads the hook event JSON on stdin, runs a native C++ handler when the hook
// has been ported, otherwise transparently falls back to the original Python
// hook (py -3.14 <name>_hook.py [args]). Because the fallback is behavior-
// preserving, settings.json can be wired to this exe for EVERY hook at once;
// hooks are then converted to native one at a time.
//
// Part of the RAM-relief work: a native handler starts in ~5 ms / a few MB vs
// ~150-300 ms + ~25 MB for a cold Python interpreter, and never leaks.

#include <cstdio>
#include <cstdlib>
#include <cstdint>
#include <cctype>
#include <string>
#include <sstream>
#include <iostream>
#include <fstream>
#include <regex>
#include <filesystem>
#include <chrono>
#include <map>
#include <vector>
#include <algorithm>
#include <utility>
#include <functional>
#include <initializer_list>

#include <io.h>
#include <fcntl.h>

#include <nlohmann/json.hpp>

using json = nlohmann::json;
namespace fs = std::filesystem;

// ---------- helpers ----------

static std::string read_all_stdin() {
    std::ostringstream ss;
    ss << std::cin.rdbuf();
    return ss.str();
}

static json parse_event(const std::string& s) {
    try { return json::parse(s); } catch (...) { return json::object(); }
}

static std::string env_s(const char* k) {
    const char* v = std::getenv(k);
    return v ? std::string(v) : std::string();
}

static std::string lower(std::string s) {
    for (auto& c : s) c = static_cast<char>(std::tolower(static_cast<unsigned char>(c)));
    return s;
}

static std::string strip(const std::string& s) {
    size_t a = s.find_first_not_of(" \t\r\n");
    if (a == std::string::npos) return "";
    size_t b = s.find_last_not_of(" \t\r\n");
    return s.substr(a, b - a + 1);
}

// Output equivalent to the Python hooks' `print(json.dumps(...))`. We compare
// PARSED JSON in golden tests, so compact-vs-spaced separators and ascii
// escaping are irrelevant — Claude consumes the parsed object.
static void emit_json(const json& j) {
    const std::string s = j.dump();
    fwrite(s.data(), 1, s.size(), stdout);
    fputc('\n', stdout);   // Python print() appends a newline
}

// Mirror of the hooks' _event_text: first key whose string value is non-empty
// after strip; returns the ORIGINAL (unstripped) value.
static std::string event_text(const json& e, std::initializer_list<const char*> keys) {
    for (const char* k : keys) {
        if (e.contains(k) && e[k].is_string()) {
            std::string v = e[k].get<std::string>();
            if (!strip(v).empty()) return v;
        }
    }
    return "";
}

// ---------- hook_output_dedup (faithful port of src/mcp/hooks/hook_output_dedup.py)
//
// Per-hook last-emission sha8 cache so a hook that fires identical content turn
// after turn only emits once per TTL window. The Python helper keys by
// hook_name and stores sha8 of the content; cache lives at
// ~/.claude/cache/hook_emit_dedup.json (Path.home() == %USERPROFILE% on
// Windows). We honor the same path so behavior matches, and self-contain SHA1
// so no new link dependency / CMake change is required.

static constexpr double DEDUP_DEFAULT_TTL_SECONDS = 300.0;  // 5 min
static constexpr size_t DEDUP_MAX_HOOKS_TRACKED   = 16;      // LRU cap

// Minimal public-domain-style SHA-1. Returns the full 40-char lowercase hex
// digest; callers take the first 8 chars to match Python's _sha8.
static std::string sha1_hex(const std::string& msg) {
    auto rol = [](uint32_t v, int b) -> uint32_t { return (v << b) | (v >> (32 - b)); };
    uint32_t h0 = 0x67452301u, h1 = 0xEFCDAB89u, h2 = 0x98BADCFEu,
             h3 = 0x10325476u, h4 = 0xC3D2E1F0u;
    std::string data = msg;
    const uint64_t ml = static_cast<uint64_t>(data.size()) * 8u;
    data.push_back(static_cast<char>(0x80));
    while (data.size() % 64 != 56) data.push_back('\0');
    for (int i = 7; i >= 0; --i)
        data.push_back(static_cast<char>((ml >> (i * 8)) & 0xFF));
    for (size_t chunk = 0; chunk < data.size(); chunk += 64) {
        uint32_t w[80];
        for (int i = 0; i < 16; ++i) {
            w[i] = (static_cast<uint32_t>(static_cast<unsigned char>(data[chunk + i * 4])) << 24)
                 | (static_cast<uint32_t>(static_cast<unsigned char>(data[chunk + i * 4 + 1])) << 16)
                 | (static_cast<uint32_t>(static_cast<unsigned char>(data[chunk + i * 4 + 2])) << 8)
                 | (static_cast<uint32_t>(static_cast<unsigned char>(data[chunk + i * 4 + 3])));
        }
        for (int i = 16; i < 80; ++i) w[i] = rol(w[i-3] ^ w[i-8] ^ w[i-14] ^ w[i-16], 1);
        uint32_t a = h0, b = h1, c = h2, d = h3, e = h4;
        for (int i = 0; i < 80; ++i) {
            uint32_t f, k;
            if (i < 20)      { f = (b & c) | ((~b) & d);          k = 0x5A827999u; }
            else if (i < 40) { f = b ^ c ^ d;                     k = 0x6ED9EBA1u; }
            else if (i < 60) { f = (b & c) | (b & d) | (c & d);   k = 0x8F1BBCDCu; }
            else             { f = b ^ c ^ d;                     k = 0xCA62C1D6u; }
            uint32_t tmp = rol(a, 5) + f + e + k + w[i];
            e = d; d = c; c = rol(b, 30); b = a; a = tmp;
        }
        h0 += a; h1 += b; h2 += c; h3 += d; h4 += e;
    }
    char out[41];
    std::snprintf(out, sizeof(out), "%08x%08x%08x%08x%08x", h0, h1, h2, h3, h4);
    return std::string(out, 40);
}

// Python: _sha8 = sha1(content.encode("utf-8","ignore")).hexdigest()[:8]
static std::string dedup_sha8(const std::string& content) {
    return sha1_hex(content).substr(0, 8);
}

static fs::path dedup_cache_path() {
    // Path.home() on Windows == %USERPROFILE%. Fall back to USERPROFILE only;
    // the Python helper has no env override, so neither do we.
    std::string home = env_s("USERPROFILE");
    if (home.empty()) home = env_s("HOME");
    return fs::path(home) / ".claude" / "cache" / "hook_emit_dedup.json";
}

static bool dedup_disabled() {
    std::string v = lower(strip(env_s("WIZARD_HOOK_DEDUP_DISABLE")));
    return v == "1" || v == "true" || v == "yes" || v == "on";
}

static double now_epoch() {
    return std::chrono::duration<double>(
        std::chrono::system_clock::now().time_since_epoch()).count();
}

// Faithful port of hook_output_dedup.should_emit: True to emit, False if the
// content duplicates this hook's previous emit within ttl_seconds. On True,
// records the new sha8 + timestamp. Fail-open: any error → True (emit).
static bool dedup_should_emit(const std::string& hook_name, const std::string& content,
                              double ttl_seconds = DEDUP_DEFAULT_TTL_SECONDS) {
    if (dedup_disabled() || content.empty()) return true;
    try {
        const fs::path cache_path = dedup_cache_path();
        json cache = json::object();
        {
            std::ifstream f(cache_path, std::ios::binary);
            if (f) {
                std::ostringstream ss; ss << f.rdbuf();
                try { json parsed = json::parse(ss.str());
                      if (parsed.is_object()) cache = std::move(parsed); }
                catch (...) { cache = json::object(); }
            }
        }
        const std::string new_sha = dedup_sha8(content);
        const double now = now_epoch();
        if (cache.contains(hook_name) && cache[hook_name].is_object()) {
            const json& prev = cache[hook_name];
            std::string prev_sha = prev.value("sha8", std::string());
            double prev_ts = 0.0;
            if (prev.contains("ts") && prev["ts"].is_number())
                prev_ts = prev["ts"].get<double>();
            if (prev_sha == new_sha && (now - prev_ts) <= ttl_seconds)
                return false;  // identical re-emission within window → suppress
        }
        cache[hook_name] = json{
            {"sha8", new_sha},
            {"ts", now},
            {"content_len", static_cast<long long>(content.size())},
        };
        // LRU prune: keep most-recent DEDUP_MAX_HOOKS_TRACKED by ts.
        if (cache.size() > DEDUP_MAX_HOOKS_TRACKED) {
            std::vector<std::pair<std::string, double>> items;
            for (auto it = cache.begin(); it != cache.end(); ++it) {
                double ts = 0.0;
                if (it.value().is_object() && it.value().contains("ts") &&
                    it.value()["ts"].is_number())
                    ts = it.value()["ts"].get<double>();
                items.emplace_back(it.key(), ts);
            }
            std::sort(items.begin(), items.end(),
                      [](const auto& x, const auto& y) { return x.second > y.second; });
            json pruned = json::object();
            for (size_t i = 0; i < DEDUP_MAX_HOOKS_TRACKED && i < items.size(); ++i)
                pruned[items[i].first] = cache[items[i].first];
            cache = std::move(pruned);
        }
        std::error_code ec;
        fs::create_directories(cache_path.parent_path(), ec);
        std::ofstream f(cache_path, std::ios::binary | std::ios::trunc);
        if (f) { std::string s = cache.dump(); f.write(s.data(),
                 static_cast<std::streamsize>(s.size())); }
        return true;
    } catch (...) {
        return true;  // fail-open
    }
}

// ---------- native handlers ----------

// UserPromptSubmit: nudge Repomix for broad/exploratory prompts.
static int hook_repomix_route_hint(const std::string& input, int, char**) {
    {
        std::string m = lower(env_s("WIZARD_REPOMIX_HINT"));
        if (m == "0" || m == "false" || m == "no" || m == "off") return 0;
    }
    json e = parse_event(input);
    if (!e.is_object()) return 0;
    std::string prompt = event_text(e, {"prompt", "userPrompt", "message"});
    if (prompt.empty() || prompt[0] == '/') return 0;
    static const std::regex re(
        R"(\b(repomix|pack\s+(?:the\s+)?(?:repo|repository|codebase|code\s*base)|explore\s+(?:the\s+)?(?:repo|repository|codebase|code\s*base|whole\s+(?:repo|codebase))|overview\s+of\s+(?:the\s+)?(?:repo|repository|codebase|code\s*base)|audit\s+(?:the\s+)?(?:repo|repository|codebase|code\s*base)|review\s+(?:the\s+)?whole\s+(?:repo|codebase|code\s*base)|survey\s+(?:the\s+)?(?:repo|repository|codebase|code\s*base)|understand\s+(?:the\s+)?(?:repo|codebase|code\s*base|whole\s+(?:repo|codebase))|map\s+(?:out\s+)?(?:the\s+)?(?:repo|codebase|code\s*base)|every\s+file\s+in\s+(?:the\s+)?(?:repo|codebase))\b)",
        std::regex::icase);
    if (!std::regex_search(prompt, re)) return 0;
    // NOTE: hook_output_dedup.should_emit is not yet ported — the C++ version
    // emits on every trigger. First-fire output is identical to Python; only
    // repeated identical fires differ (Python suppresses a duplicate).
    static const char* HINT =
R"hint(<repomix-narrowing>
Broad/exploratory intent detected. Prefer Repomix over fanning out Read/Grep across the tree (~6.8× cheaper per the 2026-05-04 benchmark on this codebase):
  1. `mcp__repomix__pack_codebase(directory=<repo>, compress=True)` — builds a single packed XML/Markdown tree.
  2. `mcp__repomix__grep_repomix_output(pattern=...)` for keyword search.
  3. `mcp__repomix__read_repomix_output(start_line=..., end_line=...)` to slice the pack instead of re-reading source files.
Schemas are deferred — load first via `ToolSearch(query="select:mcp__repomix__pack_codebase,mcp__repomix__grep_repomix_output,mcp__repomix__read_repomix_output")`.
Skip this hint if the question is targeted to a known file — `first_moves_predict` is faster for that.
</repomix-narrowing>)hint";
    emit_json(json{{"additionalContext", HINT}});
    return 0;
}

// UserPromptSubmit/Stop: per-session idle/busy signal file for the loop driver.
static int hook_wizard_loop_idle(const std::string&, int argc, char** argv) {
    std::string sid = strip(env_s("WIZARD_LOOP_SESSION_ID"));
    if (sid.empty()) return 0;
    std::string event = lower(strip(argc >= 3 ? std::string(argv[2]) : std::string("idle")));
    if (event != "idle" && event != "busy") return 0;
    std::string dir = strip(env_s("WIZARD_LOOP_SIGNAL_DIR"));
    if (dir.empty()) {
        std::string local = env_s("LOCALAPPDATA");
        if (!local.empty()) dir = local + "\\WizardLoops\\" + sid;
        else dir = env_s("USERPROFILE") + "\\.wizard\\loops\\" + sid;
    }
    std::error_code ec;
    fs::create_directories(dir, ec);
    fs::path target = fs::path(dir) / (event + ".json");
    fs::path tmp = fs::path(dir) / (event + ".json.tmp");
    double ts = std::chrono::duration<double>(
        std::chrono::system_clock::now().time_since_epoch()).count();
    json payload = {{"timestamp", ts}, {"session_id", sid}, {"event", event}};
    {
        std::ofstream f(tmp, std::ios::binary | std::ios::trunc);
        if (!f) return 0;
        std::string s = payload.dump();
        f.write(s.data(), static_cast<std::streamsize>(s.size()));
    }
    fs::rename(tmp, target, ec);
    if (ec) { fs::remove(target, ec); fs::rename(tmp, target, ec); }
    return 0;
}

// UserPromptSubmit: recommend the slicing planner for large-file refactors.
// Faithful port of large_file_slicing_hint_hook.py (USES dedup).
static int hook_large_file_slicing_hint(const std::string& input, int, char**) {
    json e = parse_event(input);
    if (!e.is_object()) return 0;
    std::string prompt = event_text(e, {"prompt", "userPrompt", "message"});
    // TRIGGER_RE: \b(refactor|split|slice|extract|move|modulari[sz]e|large file|big file|planner)\b
    static const std::regex trigger_re(
        R"(\b(refactor|split|slice|extract|move|modulari[sz]e|large file|big file|planner)\b)",
        std::regex::icase);
    if (prompt.empty() || prompt[0] == '/' || !std::regex_search(prompt, trigger_re))
        return 0;

    std::string cwd = event_text(e, {"cwd", "workingDirectory", "workspace"});
    if (cwd.empty()) { std::error_code ec; cwd = fs::current_path(ec).string(); }

    // FILE_RE: [\w./\\:-]+\.(?:py|cpp|cc|cxx|h|hpp)\b  (case-insensitive)
    static const std::regex file_re(
        R"([\w./\\:-]+\.(?:py|cpp|cc|cxx|h|hpp)\b)", std::regex::icase);

    // _line_count: number of lines as Python text-mode iteration would yield
    // (universal newlines; trailing line without newline still counts).
    auto line_count = [](const fs::path& p) -> long long {
        std::ifstream f(p, std::ios::binary);
        if (!f) return 0;
        std::string data; { std::ostringstream ss; ss << f.rdbuf(); data = ss.str(); }
        if (data.empty()) return 0;
        long long lines = 0; size_t i = 0; const size_t n = data.size();
        bool had_content_on_line = false;
        while (i < n) {
            char ch = data[i];
            if (ch == '\n') { ++lines; had_content_on_line = false; ++i; }
            else if (ch == '\r') {
                ++lines; had_content_on_line = false;
                if (i + 1 < n && data[i + 1] == '\n') i += 2; else ++i;
            } else { had_content_on_line = true; ++i; }
        }
        if (had_content_on_line) ++lines;  // final line without trailing newline
        return lines;
    };

    // _resolve: strip surrounding quotes/backticks, join cwd if relative.
    auto resolve = [&](const std::string& raw) -> fs::path {
        std::string s = raw;
        // Python str.strip("\"'`") strips any of these chars from both ends.
        auto in_set = [](char c) { return c == '"' || c == '\'' || c == '`'; };
        size_t a = 0, b = s.size();
        while (a < b && in_set(s[a])) ++a;
        while (b > a && in_set(s[b - 1])) --b;
        fs::path p = fs::path(s.substr(a, b - a));
        if (!p.is_absolute() && !cwd.empty()) p = fs::path(cwd) / p;
        return p;
    };

    std::vector<std::pair<std::string, long long>> candidates;
    for (auto it = std::sregex_iterator(prompt.begin(), prompt.end(), file_re);
         it != std::sregex_iterator(); ++it) {
        std::string raw = it->str();
        fs::path path = resolve(raw);
        long long lines = line_count(path);
        if (lines >= 1500) {
            std::string rel = raw;
            std::replace(rel.begin(), rel.end(), '\\', '/');
            candidates.emplace_back(rel, lines);
        }
    }

    if (candidates.empty()) {
        std::string lowered = lower(prompt);
        static const char* terms[] = {"large file", "big file", "3000", "5000", "10000"};
        bool any = false;
        for (const char* t : terms)
            if (lowered.find(t) != std::string::npos) { any = true; break; }
        if (!any) return 0;
    }

    std::string file_hint;
    for (size_t i = 0; i < candidates.size() && i < 6; ++i) {
        if (!file_hint.empty()) file_hint += "\n";
        file_hint += "- `" + candidates[i].first + "` (" +
                     std::to_string(candidates[i].second) + " lines)";
    }
    if (file_hint.empty())
        file_hint = "- no explicit large source path found; run `rg --files` and "
                    "choose the target before slicing";

    std::string context =
        "<large-file-slicing>\n"
        "Use the `large-file-slicing` skill before this refactor. In reasonable cases, run:\n"
        "`python tools/slicing_planner.py <large .py/.cpp file> --markdown-out docs/_generated_<name>_slicing.md`\n"
        "Then extract a ranked cohesive family or promote C++ helpers atomically before slicing.\n"
        "Candidate paths:\n" + file_hint + "\n"
        "</large-file-slicing>";

    if (!dedup_should_emit("large_file_slicing_hint", context)) return 0;
    emit_json(json{{"additionalContext", context}});
    return 0;
}

// UserPromptSubmit: route Ben-eligible work to the Ben subagent.
// Faithful port of ben_route_hint_hook.py (USES dedup).
static int hook_ben_route_hint(const std::string& input, int, char**) {
    // _mode() from WIZARD_BEN_ROUTE_MODE: off / required / hint(default).
    std::string mode;
    {
        std::string v = lower(strip(env_s("WIZARD_BEN_ROUTE_MODE")));
        if (v.empty()) v = "hint";
        if (v == "off" || v == "0" || v == "false" || v == "no" || v == "disabled")
            mode = "off";
        else if (v == "required" || v == "deny" || v == "force" || v == "structural")
            mode = "required";
        else
            mode = "hint";
    }
    if (mode == "off") return 0;

    json e = parse_event(input);
    if (!e.is_object()) return 0;

    std::string prompt = event_text(e, {"prompt", "userPrompt", "message"});
    if (prompt.empty()) return 0;

    // Skip slash commands — prompt.lstrip().startswith("/").
    {
        size_t a = prompt.find_first_not_of(" \t\r\n");
        if (a != std::string::npos && prompt[a] == '/') return 0;
    }

    // Skip very short prompts — len(prompt.split()) < 3 (whitespace split).
    {
        int words = 0; bool in_word = false;
        for (char c : prompt) {
            bool ws = (c == ' ' || c == '\t' || c == '\r' || c == '\n' ||
                       c == '\f' || c == '\v');
            if (!ws && !in_word) { ++words; in_word = true; }
            else if (ws) in_word = false;
        }
        if (words < 3) return 0;
    }

    // sample = prompt[:MAX_PROMPT_SAMPLE] (280 chars), then classify sample.
    constexpr size_t MAX_PROMPT_SAMPLE = 280;
    std::string sample = prompt.substr(0, MAX_PROMPT_SAMPLE);

    // TRIGGER_CLASSES: (class_name, regex, default_model). First match wins —
    // order preserved exactly. Patterns mirror ben_route_hint_hook.py verbatim.
    struct Trigger { const char* name; const char* pat; const char* model; };
    static const Trigger TRIGGERS[] = {
        {"test_failure_triage",
         R"(\b(why (did|does) .{0,40}?(suite|tests?|build|run) .{0,20}?(fail|crash|break)|parse (the )?(pytest|ctest|build) (output|log)|narrow (the )?culprit|test failure triage|triage (the )?failure)\b)",
         "sonnet"},
        {"coupling_analysis",
         R"(\b(who (calls|uses|depends on)|who('?s| is) calling|what (calls|uses|depends on|references)|references? to|callers? of|coupling (analysis|map))\b)",
         "sonnet"},
        {"refactor_slice_prep",
         R"(\b(extract (these )?methods?|carve out|split (the file )?into (TUs|translation units)|identify (cohesive )?clusters?|prepare (a )?slice|slicing planner)\b)",
         "sonnet"},
        {"git_history_search",
         R"(\b(when did (\w+ )*change|who touched|git blame|history of (the )?(file|change|commit)|when was (\w+ )*(added|removed|introduced))\b)",
         "haiku"},
        {"spec_compliance",
         R"(\b(does (the )?(spec|memo|design) (say|match)|according to (the )?(spec|memo)|spec compliance|compliance (check|audit))\b)",
         "sonnet"},
        {"log_triage",
         R"(\b(triage (the )?(log|output|crash)|(parse|read) (the )?(crash|error|build) log|why (did|does) it (crash|fail)|what(\s|')s (in )?the (error|crash) log)\b)",
         "haiku"},
        {"memory_recall",
         R"(\b(what did we (decide|discuss|conclude)|in (a |the )?last session|find (a |the )?memor(y|ies) about|recall (notes? )?on)\b)",
         "haiku"},
        {"snapshot_diff",
         R"(\b(diff between (the )?(two )?(beacon|snapshot|state)|what drifted|snapshot diff|state diff)\b)",
         "haiku"},
        {"todo_inventory",
         R"(\b(list (all )?TODOs?|todo inventory|find (all )?(FIXMEs?|XXX markers?|pending markers?))\b)",
         "haiku"},
        {"dead_code_scan",
         R"(\b(find (all )?(unused|unreferenced|dead) (code|functions?|symbols?|files?)|dead code (scan|audit))\b)",
         "sonnet"},
        {"stack_trace_mapping",
         R"(\b((stack )?trace says|map (the )?traceback|show (me )?the lines? from (the )?(trace|traceback))\b)",
         "haiku"},
        {"pr_diff_summary",
         R"(\b(summari[sz]e (the )?(diff|PR|pull request|branch)|group (the )?(commits?|changes?)|what changed (on|in) (this )?(branch|PR))\b)",
         "sonnet"},
        {"repo_onboarding",
         R"(\b(brief me on|introduce me to|where (do|should) I add|how does this (repo|project) work|orient me)\b)",
         "haiku"},
        {"codex_transcript_review",
         R"(\b(read (the )?codex (log|transcript)|what did codex do|codex history)\b)",
         "haiku"},
        {"build_log_triage",
         R"(\b((parse|read) (the )?(build|cmake|ninja|cargo) (log|output)|why didn(’|')t it (compile|build))\b)",
         "sonnet"},
        {"settings_audit",
         R"(\b(what does (my )?settings(\.json)? do|audit (the )?(hooks?|settings?|config)|what hooks are (installed|wired))\b)",
         "haiku"},
        {"memory_hygiene",
         R"(\b(survey (the )?memory (dir|folder)|stale memor(y|ies)|memory hygiene)\b)",
         "haiku"},
        {"cross_project_pattern",
         R"(\b(how did we solve (this|that|X)? in (repo |project )?\w+|cross[- ]project (lookup|search))\b)",
         "sonnet"},
        {"dependency_summary",
         R"(\b(what(\s|')s in (the )?(package\.json|Cargo\.toml|CMakeLists\.txt|pyproject\.toml|requirements\.txt)|dependency (manifest |)summary)\b)",
         "haiku"},
        {"survey_inventory",
         R"(\b(look through|scan (the |through |over )?(?!for\b)|summari[sz]e (the )?\w+|what(\s|')s in (the )?\w+|survey (the )?\w+|inventory (the )?\w+|list all (\w+ )*(in|under|inside))\b)",
         "haiku"},
    };

    std::string class_name, phrase, default_model;
    bool matched = false;
    for (const auto& t : TRIGGERS) {
        std::smatch m;
        std::regex re(t.pat, std::regex::icase);
        if (std::regex_search(sample, m, re)) {
            class_name = t.name;
            phrase = m.str(0);
            // len(phrase) > 80 → phrase[:77] + "..."
            if (phrase.size() > 80) phrase = phrase.substr(0, 77) + "...";
            default_model = t.model;
            matched = true;
            break;
        }
    }
    if (!matched) return 0;

    // _persisted_model(): read MODEL_FILE first non-blank line, lowercased,
    // accept {haiku,sonnet,opus}; default haiku on miss.
    static const char* MODEL_FILE = R"(C:\Users\Oleh\.claude\ben-memory\last_model.txt)";
    std::string persisted = "haiku";
    {
        std::ifstream f(MODEL_FILE, std::ios::binary);
        if (f) {
            std::ostringstream ss; ss << f.rdbuf();
            std::string val = lower(strip(ss.str()));
            if (val == "haiku" || val == "sonnet" || val == "opus") persisted = val;
        }
    }

    // chosen = default_model if default_model != persisted else persisted
    // (== default_model in both branches).
    std::string chosen = (default_model != persisted) ? default_model : persisted;

    std::string block;
    if (mode == "required") {
        block =
            std::string("<ben-route-required>\n") +
            "REQUIRED MCP TOOLS / NEXT ACTION (class: " + class_name + "):\n" +
            "  1. Read " + MODEL_FILE + " (1 line, ≤6 chars).\n" +
            "  2. Pick the model bucket — persisted is `" + persisted +
            "`, default for class `" + class_name + "` is `" + default_model +
            "`. Use `" + chosen + "` unless you have a specific reason otherwise.\n" +
            "  3. If switching model, Write the new bucket to " + MODEL_FILE +
            " (no newline) BEFORE the Agent call.\n" +
            "  4. Call Agent(subagent_type=\"ben\", model=\"" + chosen +
            "\", description=\"<3-5 words>\", prompt=\"<self-contained brief>\").\n" +
            "\n" +
            "Trigger phrase that matched: \"" + phrase + "\".\n" +
            "This is a structurally-binding directive: do not perform the task in the "
            "main thread when a Ben-eligible class fires. The orchestrator's "
            "~/.claude/rules/cognitive-tools.md treats REQUIRED markers as binding.\n" +
            "</ben-route-required>";
    } else {
        block =
            std::string("<ben-route-hint>\n") +
            "BEN-ELIGIBLE TASK DETECTED (class: " + class_name + ").\n" +
            "Trigger phrase that matched: \"" + phrase + "\".\n" +
            "Persisted model: " + persisted + ". Suggested for this class: " +
            default_model + ".\n" +
            "\n" +
            "Suggested next action — offload to Ben so the main thread stays focused:\n" +
            "  Agent(subagent_type=\"ben\", model=\"" + chosen +
            "\", description=\"<3-5 words>\", prompt=\"<self-contained brief>\")\n" +
            "\n" +
            "If you choose a different model than persisted, write the new value to " +
            MODEL_FILE + " BEFORE invoking, so the next call uses it as default.\n" +
            "</ben-route-hint>";
    }

    // Dedup key: f"ben_route_hint:{class_name}".
    if (!dedup_should_emit("ben_route_hint:" + class_name, block)) return 0;
    emit_json(json{{"additionalContext", block}});
    return 0;
}

// ---------- python fallback ----------

static std::string wizard_root() {
    std::string r = env_s("WIZARD_ROOT");
    return r.empty() ? std::string("C:\\Users\\Oleh\\Documents\\GitHub\\Wizard_Erasmus") : r;
}

static std::string hook_py_path(const std::string& name) {
    if (name == "auto_approve_edit")
        return env_s("USERPROFILE") + "\\.claude\\hooks\\auto_approve_edit_hook.py";
    static const std::map<std::string, bool> in_hooks_dir = {
        {"first_moves", true}, {"graphify_scout", true}, {"auto_compact_marker", true},
        {"ben_thread_reuse_guard", true}, {"pretool_cache", true}, {"posttool_cache", true},
        {"first_moves_hit_tracker", true}, {"edit_invalidate", true}, {"bash_bloat_guard", true},
        {"ben_thread_record", true}, {"explore_intercept", true},
    };
    std::string sub = in_hooks_dir.count(name) ? "\\src\\mcp\\hooks\\" : "\\src\\mcp\\";
    return wizard_root() + sub + name + "_hook.py";
}

static int run_python_fallback(const std::string& name, const std::string& input,
                               int argc, char** argv) {
    std::string cmd = "py -3.14 \"" + hook_py_path(name) + "\"";
    for (int i = 2; i < argc; ++i) { cmd += " "; cmd += argv[i]; }
    FILE* p = _popen(cmd.c_str(), "wb");   // we feed child's stdin; its stdout inherits ours
    if (!p) return 0;
    if (!input.empty()) fwrite(input.data(), 1, input.size(), p);
    int rc = _pclose(p);
    return (rc == -1) ? 0 : rc;
}

// ---------- dispatch ----------

int main(int argc, char** argv) {
    _setmode(_fileno(stdout), _O_BINARY);   // raw UTF-8 bytes, no CRLF translation
    if (argc < 2) return 0;
    const std::string name = argv[1];
    const std::string input = read_all_stdin();

    using Handler = std::function<int(const std::string&, int, char**)>;
    static const std::map<std::string, Handler> natives = {
        {"repomix_route_hint",       hook_repomix_route_hint},
        {"wizard_loop_idle",         hook_wizard_loop_idle},
        {"large_file_slicing_hint",  hook_large_file_slicing_hint},
        {"ben_route_hint",           hook_ben_route_hint},
        // claude_route_hint / skill_route_hint intentionally NOT native: their
        // core logic lives in opaque modules (task_family_store SQLite/embedding
        // classifier, claude_route_hints / skill_route_hints sidecar writers).
        // They fall back to Python so behavior stays faithful.
    };
    if (auto it = natives.find(name); it != natives.end())
        return it->second(input, argc, argv);
    return run_python_fallback(name, input, argc, argv);
}
