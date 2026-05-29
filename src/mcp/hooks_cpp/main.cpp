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
#include <cctype>
#include <string>
#include <sstream>
#include <iostream>
#include <fstream>
#include <regex>
#include <filesystem>
#include <chrono>
#include <map>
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
        {"repomix_route_hint", hook_repomix_route_hint},
        {"wizard_loop_idle",   hook_wizard_loop_idle},
    };
    if (auto it = natives.find(name); it != natives.end())
        return it->second(input, argc, argv);
    return run_python_fallback(name, input, argc, argv);
}
