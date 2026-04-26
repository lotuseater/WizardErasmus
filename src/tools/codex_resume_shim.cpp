#include <windows.h>
#include <shellapi.h>

#include <algorithm>
#include <chrono>
#include <cctype>
#include <cstdio>
#include <cwctype>
#include <filesystem>
#include <fstream>
#include <iostream>
#include <optional>
#include <sstream>
#include <string>
#include <string_view>
#include <unordered_map>
#include <vector>

namespace fs = std::filesystem;

namespace {

constexpr size_t kPageSize = 60;
constexpr size_t kThreadNameLimit = 96;

struct SessionRecord {
    std::string id;
    std::string thread_name;
    std::string updated_at;
    std::string cwd;
    std::string source;
    std::string path;
    std::string root_kind;
    long long mtime_ticks = 0;
    bool interactive = false;
};

struct ResumeArgs {
    bool handled = false;
    bool subcommand_resume = false;
    bool show_all = false;
    bool include_non_interactive = false;
    bool help_like = false;
    bool has_last = false;
    bool has_explicit_target = false;
};

bool option_consumes_value(const std::string& arg) {
    static const std::vector<std::string_view> with_value = {
        "-c",
        "--config",
        "--enable",
        "--disable",
        "--remote",
        "--remote-auth-token-env",
        "-i",
        "--image",
        "-m",
        "--model",
        "--local-provider",
        "-p",
        "--profile",
        "-s",
        "--sandbox",
        "-C",
        "--cd",
        "--add-dir",
        "-a",
        "--ask-for-approval",
    };
    for (std::string_view option : with_value) {
        if (arg == option) {
            return true;
        }
        if (option.size() > 2 && arg.rfind(std::string(option) + "=", 0) == 0) {
            return false;
        }
    }
    return false;
}

size_t find_codex_subcommand_index(const std::vector<std::string>& args) {
    for (size_t i = 1; i < args.size(); ++i) {
        const std::string& arg = args[i];
        if (arg == "--") {
            return args.size();
        }
        if (arg.empty()) {
            continue;
        }
        if (arg[0] == '-') {
            if (option_consumes_value(arg) && arg.find('=') == std::string::npos && i + 1 < args.size()) {
                ++i;
            }
            continue;
        }
        return i;
    }
    return args.size();
}

std::wstring utf8_to_wide(const std::string& input) {
    if (input.empty()) {
        return {};
    }
    const int required = MultiByteToWideChar(CP_UTF8, 0, input.c_str(), static_cast<int>(input.size()), nullptr, 0);
    if (required <= 0) {
        return {};
    }
    std::wstring output(required, L'\0');
    MultiByteToWideChar(CP_UTF8, 0, input.c_str(), static_cast<int>(input.size()), output.data(), required);
    return output;
}

std::string wide_to_utf8(const std::wstring& input) {
    if (input.empty()) {
        return {};
    }
    const int required = WideCharToMultiByte(CP_UTF8, 0, input.c_str(), static_cast<int>(input.size()), nullptr, 0, nullptr, nullptr);
    if (required <= 0) {
        return {};
    }
    std::string output(required, '\0');
    WideCharToMultiByte(CP_UTF8, 0, input.c_str(), static_cast<int>(input.size()), output.data(), required, nullptr, nullptr);
    return output;
}

std::string trim(std::string value) {
    auto not_space = [](unsigned char ch) { return !std::isspace(ch); };
    value.erase(value.begin(), std::find_if(value.begin(), value.end(), not_space));
    value.erase(std::find_if(value.rbegin(), value.rend(), not_space).base(), value.end());
    return value;
}

std::string to_lower(std::string value) {
    std::transform(value.begin(), value.end(), value.begin(), [](unsigned char ch) {
        return static_cast<char>(std::tolower(ch));
    });
    return value;
}

bool iequals(std::string_view a, std::string_view b) {
    if (a.size() != b.size()) {
        return false;
    }
    for (size_t i = 0; i < a.size(); ++i) {
        if (std::tolower(static_cast<unsigned char>(a[i])) != std::tolower(static_cast<unsigned char>(b[i]))) {
            return false;
        }
    }
    return true;
}

bool icontains(const std::string& haystack, const std::string& needle) {
    return to_lower(haystack).find(to_lower(needle)) != std::string::npos;
}

std::string json_escape(const std::string& value) {
    std::string out;
    out.reserve(value.size() + 8);
    for (unsigned char ch : value) {
        switch (ch) {
        case '\\':
            out += "\\\\";
            break;
        case '"':
            out += "\\\"";
            break;
        case '\n':
            out += "\\n";
            break;
        case '\r':
            out += "\\r";
            break;
        case '\t':
            out += "\\t";
            break;
        default:
            if (ch < 0x20) {
                char buffer[8] = {};
                std::snprintf(buffer, sizeof(buffer), "\\u%04x", static_cast<unsigned int>(ch));
                out += buffer;
            } else {
                out.push_back(static_cast<char>(ch));
            }
            break;
        }
    }
    return out;
}

std::string shorten(const std::string& value, size_t limit) {
    if (value.size() <= limit) {
        return value;
    }
    if (limit <= 3) {
        return value.substr(0, limit);
    }
    return value.substr(0, limit - 3) + "...";
}

std::string normalize_path(const std::string& input) {
    std::wstring wide = utf8_to_wide(input);
    if (wide.empty()) {
        return to_lower(input);
    }
    std::transform(wide.begin(), wide.end(), wide.begin(), [](wchar_t ch) {
        return static_cast<wchar_t>(::towlower(ch));
    });
    for (auto& ch : wide) {
        if (ch == L'/') {
            ch = L'\\';
        }
    }
    return wide_to_utf8(wide);
}

std::optional<std::string> extract_json_string_after(const std::string& text, const std::string& key, size_t start_pos = 0) {
    std::string pattern = "\"" + key + "\"";
    size_t key_pos = text.find(pattern, start_pos);
    if (key_pos == std::string::npos) {
        return std::nullopt;
    }
    size_t colon = text.find(':', key_pos + pattern.size());
    if (colon == std::string::npos) {
        return std::nullopt;
    }
    size_t pos = colon + 1;
    while (pos < text.size() && std::isspace(static_cast<unsigned char>(text[pos]))) {
        ++pos;
    }
    if (pos >= text.size() || text[pos] != '"') {
        return std::nullopt;
    }
    ++pos;
    std::string out;
    bool escaped = false;
    for (; pos < text.size(); ++pos) {
        char ch = text[pos];
        if (escaped) {
            switch (ch) {
            case '"':
            case '\\':
            case '/':
                out.push_back(ch);
                break;
            case 'b':
                out.push_back('\b');
                break;
            case 'f':
                out.push_back('\f');
                break;
            case 'n':
                out.push_back('\n');
                break;
            case 'r':
                out.push_back('\r');
                break;
            case 't':
                out.push_back('\t');
                break;
            case 'u':
                if (pos + 4 < text.size()) {
                    pos += 4;
                }
                break;
            default:
                out.push_back(ch);
                break;
            }
            escaped = false;
            continue;
        }
        if (ch == '\\') {
            escaped = true;
            continue;
        }
        if (ch == '"') {
            return out;
        }
        out.push_back(ch);
    }
    return std::nullopt;
}

long long file_mtime_ticks(const fs::path& path) {
    const auto value = fs::last_write_time(path).time_since_epoch().count();
    return static_cast<long long>(value);
}

std::string home_dir() {
    wchar_t* raw = nullptr;
    size_t len = 0;
    _wdupenv_s(&raw, &len, L"USERPROFILE");
    if (raw == nullptr) {
        return {};
    }
    std::wstring wide(raw);
    free(raw);
    return wide_to_utf8(wide);
}

fs::path codex_dir() {
    return fs::path(utf8_to_wide(home_dir())) / L".codex";
}

fs::path extended_index_path() {
    return codex_dir() / L"resume_picker_index.jsonl";
}

fs::path compat_index_path() {
    return codex_dir() / L"session_index.jsonl";
}

bool load_existing_index(std::unordered_map<std::string, SessionRecord>& by_path) {
    const fs::path index_path = extended_index_path();
    if (!fs::exists(index_path)) {
        return false;
    }
    std::ifstream input(index_path, std::ios::binary);
    if (!input.is_open()) {
        return false;
    }
    std::string line;
    while (std::getline(input, line)) {
        if (line.empty()) {
            continue;
        }
        SessionRecord record;
        record.path = extract_json_string_after(line, "path").value_or("");
        record.id = extract_json_string_after(line, "id").value_or("");
        record.thread_name = extract_json_string_after(line, "thread_name").value_or("");
        record.updated_at = extract_json_string_after(line, "updated_at").value_or("");
        record.cwd = extract_json_string_after(line, "cwd").value_or("");
        record.source = extract_json_string_after(line, "source").value_or("");
        record.root_kind = extract_json_string_after(line, "root_kind").value_or("");
        auto interactive = extract_json_string_after(line, "interactive");
        if (interactive.has_value()) {
            record.interactive = interactive.value() == "true";
        } else {
            record.interactive = line.find("\"interactive\":true") != std::string::npos;
        }
        const auto mtime_text = extract_json_string_after(line, "mtime_ticks");
        if (mtime_text.has_value()) {
            try {
                record.mtime_ticks = std::stoll(mtime_text.value());
            } catch (...) {
                record.mtime_ticks = 0;
            }
        } else {
            const std::string mtime_key = "\"mtime_ticks\":";
            size_t pos = line.find(mtime_key);
            if (pos != std::string::npos) {
                pos += mtime_key.size();
                size_t end = pos;
                while (end < line.size() && (std::isdigit(static_cast<unsigned char>(line[end])) || line[end] == '-')) {
                    ++end;
                }
                try {
                    record.mtime_ticks = std::stoll(line.substr(pos, end - pos));
                } catch (...) {
                    record.mtime_ticks = 0;
                }
            }
        }
        if (!record.path.empty()) {
            by_path[normalize_path(record.path)] = record;
        }
    }
    return true;
}

bool title_candidate_is_noise(const std::string& title) {
    if (title.empty()) {
        return true;
    }
    return title.rfind("# AGENTS.md", 0) == 0 ||
           title.rfind("<environment_context>", 0) == 0 ||
           title.rfind("<INSTRUCTIONS>", 0) == 0 ||
           title.rfind("<permissions instructions>", 0) == 0 ||
           title.rfind("## Memory", 0) == 0;
}

std::string derive_title_from_user_prompt(const std::string& line) {
    size_t search_from = 0;
    while (true) {
        const auto text = extract_json_string_after(line, "text", search_from);
        if (!text.has_value()) {
            return {};
        }
        search_from = line.find("\"text\"", search_from);
        if (search_from == std::string::npos) {
            return {};
        }
        search_from += 6;

        std::string title = text.value();
        const size_t newline = title.find('\n');
        if (newline != std::string::npos) {
            title = title.substr(0, newline);
        }
        title = trim(title);
        if (title_candidate_is_noise(title)) {
            continue;
        }
        if (title.size() > kThreadNameLimit) {
            title = shorten(title, kThreadNameLimit);
        }
        return title;
    }
}

std::optional<SessionRecord> parse_session_file(const fs::path& path, const std::string& root_kind) {
    std::ifstream input(path, std::ios::binary);
    if (!input.is_open()) {
        return std::nullopt;
    }

    SessionRecord record;
    record.path = wide_to_utf8(path.wstring());
    record.root_kind = root_kind;
    record.mtime_ticks = file_mtime_ticks(path);

    std::string line;
    if (!std::getline(input, line)) {
        return std::nullopt;
    }
    if (line.find("\"type\":\"session_meta\"") == std::string::npos) {
        return std::nullopt;
    }
    record.id = extract_json_string_after(line, "id").value_or("");
    record.updated_at = extract_json_string_after(line, "timestamp").value_or("");
    record.cwd = extract_json_string_after(line, "cwd").value_or("");
    record.source = extract_json_string_after(line, "source").value_or("");
    record.interactive = !iequals(record.source, "exec");
    if (record.id.empty() || record.updated_at.empty()) {
        return std::nullopt;
    }

    size_t line_count = 0;
    while (std::getline(input, line) && line_count < 60) {
        ++line_count;
        if (line.find("\"role\":\"user\"") == std::string::npos) {
            continue;
        }
        const std::string title = derive_title_from_user_prompt(line);
        if (!title.empty()) {
            record.thread_name = title;
            break;
        }
    }

    if (record.thread_name.empty()) {
        const fs::path filename = path.filename();
        record.thread_name = filename.stem().string();
    }

    return record;
}

void write_text_file_atomic(const fs::path& destination, const std::string& contents) {
    const fs::path temp = destination.wstring() + L".tmp";
    {
        std::ofstream output(temp, std::ios::binary | std::ios::trunc);
        output.write(contents.data(), static_cast<std::streamsize>(contents.size()));
        output.flush();
        output.close();
    }
    std::error_code ignored;
    fs::remove(destination, ignored);
    fs::rename(temp, destination);
}

std::vector<SessionRecord> build_or_refresh_index() {
    std::unordered_map<std::string, SessionRecord> cached;
    load_existing_index(cached);

    std::unordered_map<std::string, SessionRecord> updated;
    std::vector<std::pair<fs::path, std::string>> roots = {
        {codex_dir() / L"sessions", "sessions"},
        {codex_dir() / L"archived_sessions", "archived_sessions"},
    };

    for (const auto& [root, root_kind] : roots) {
        if (!fs::exists(root)) {
            continue;
        }
        for (const auto& entry : fs::recursive_directory_iterator(root)) {
            if (!entry.is_regular_file() || entry.path().extension() != L".jsonl") {
                continue;
            }
            const std::string normalized = normalize_path(wide_to_utf8(entry.path().wstring()));
            const long long current_ticks = file_mtime_ticks(entry.path());
            auto existing = cached.find(normalized);
            if (existing != cached.end() && existing->second.mtime_ticks == current_ticks) {
                updated[normalized] = existing->second;
                continue;
            }
            auto parsed = parse_session_file(entry.path(), root_kind);
            if (parsed.has_value()) {
                updated[normalized] = std::move(parsed.value());
            }
        }
    }

    std::vector<SessionRecord> records;
    records.reserve(updated.size());
    for (auto& kv : updated) {
        records.push_back(std::move(kv.second));
    }

    std::sort(records.begin(), records.end(), [](const SessionRecord& a, const SessionRecord& b) {
        if (a.updated_at != b.updated_at) {
            return a.updated_at > b.updated_at;
        }
        return a.id > b.id;
    });

    std::ostringstream extended;
    std::ostringstream compat;
    for (const auto& record : records) {
        extended
            << "{\"id\":\"" << json_escape(record.id)
            << "\",\"thread_name\":\"" << json_escape(record.thread_name)
            << "\",\"updated_at\":\"" << json_escape(record.updated_at)
            << "\",\"cwd\":\"" << json_escape(record.cwd)
            << "\",\"source\":\"" << json_escape(record.source)
            << "\",\"path\":\"" << json_escape(record.path)
            << "\",\"root_kind\":\"" << json_escape(record.root_kind)
            << "\",\"mtime_ticks\":" << record.mtime_ticks
            << ",\"interactive\":" << (record.interactive ? "true" : "false")
            << "}\n";
        compat
            << "{\"id\":\"" << json_escape(record.id)
            << "\",\"thread_name\":\"" << json_escape(record.thread_name)
            << "\",\"updated_at\":\"" << json_escape(record.updated_at)
            << "\"}\n";
    }

    fs::create_directories(codex_dir());
    write_text_file_atomic(extended_index_path(), extended.str());
    write_text_file_atomic(compat_index_path(), compat.str());
    return records;
}

ResumeArgs analyze_resume_args(const std::vector<std::string>& args) {
    ResumeArgs info;
    const size_t command_index = find_codex_subcommand_index(args);
    if (command_index >= args.size()) {
        return info;
    }
    if (!iequals(args[command_index], "resume") && !iequals(args[command_index], "fork")) {
        return info;
    }
    info.handled = true;
    info.subcommand_resume = iequals(args[command_index], "resume");

    for (size_t i = command_index + 1; i < args.size(); ++i) {
        const std::string& arg = args[i];
        if (arg == "--") {
            break;
        }
        if (arg == "--help" || arg == "-h") {
            info.help_like = true;
            continue;
        }
        if (arg == "--last") {
            info.has_last = true;
            continue;
        }
        if (arg == "--all") {
            info.show_all = true;
            continue;
        }
        if (arg == "--include-non-interactive") {
            info.include_non_interactive = true;
            continue;
        }
        if (!arg.empty() && arg[0] == '-') {
            continue;
        }
        info.has_explicit_target = true;
        break;
    }
    return info;
}

std::vector<SessionRecord> filter_sessions(const std::vector<SessionRecord>& records,
                                           const ResumeArgs& options,
                                           const std::string& cwd,
                                           const std::string& text_filter) {
    std::vector<SessionRecord> out;
    const std::string normalized_cwd = normalize_path(cwd);
    for (const auto& record : records) {
        if (!options.include_non_interactive && !record.interactive) {
            continue;
        }
        if (!options.show_all && !normalized_cwd.empty() && normalize_path(record.cwd) != normalized_cwd) {
            continue;
        }
        if (!text_filter.empty()) {
            const bool matches =
                icontains(record.thread_name, text_filter) ||
                icontains(record.cwd, text_filter) ||
                icontains(record.id, text_filter);
            if (!matches) {
                continue;
            }
        }
        out.push_back(record);
    }
    if (out.empty() && !options.show_all && text_filter.empty()) {
        for (const auto& record : records) {
            if (!options.include_non_interactive && !record.interactive) {
                continue;
            }
            out.push_back(record);
        }
    }
    return out;
}

std::string prompt_line(const std::string& text) {
    std::cout << text;
    std::cout.flush();
    std::string line;
    std::getline(std::cin, line);
    return trim(line);
}

void print_session_page(const std::vector<SessionRecord>& records, size_t page, const ResumeArgs& options, const std::string& filter) {
    const size_t page_count = (std::max<size_t>)(1, (records.size() + kPageSize - 1) / kPageSize);
    if (page >= page_count) {
        page = page_count - 1;
    }
    const size_t start = page * kPageSize;
    const size_t end = (std::min)(records.size(), start + kPageSize);

    std::cout << "\nFast " << (options.subcommand_resume ? "resume" : "fork")
              << " picker: " << records.size() << " session(s)";
    if (!filter.empty()) {
        std::cout << " | filter=\"" << filter << "\"";
    }
    if (options.show_all) {
        std::cout << " | all cwd";
    }
    if (options.include_non_interactive) {
        std::cout << " | includes non-interactive";
    }
    std::cout << " | page " << (page + 1) << "/" << page_count << "\n";
    std::cout << "Type a number to select, `/text` to filter, `n`/`p` for pages, `q` to cancel.\n\n";

    for (size_t i = start; i < end; ++i) {
        const auto& record = records[i];
        std::cout << (i - start + 1) << ". "
                  << shorten(record.thread_name, 72)
                  << " | " << record.updated_at
                  << " | " << shorten(record.cwd, 48)
                  << " | " << record.source
                  << "\n";
    }
    std::cout << "\n";
}

int run_real_codex(const fs::path& real_exe, const std::vector<std::string>& args, const std::optional<std::string>& injected_target) {
    std::vector<std::wstring> wide_parts;
    wide_parts.emplace_back(real_exe.wstring());
    for (size_t i = 1; i < args.size(); ++i) {
        wide_parts.emplace_back(utf8_to_wide(args[i]));
    }
    if (injected_target.has_value()) {
        wide_parts.emplace_back(utf8_to_wide(injected_target.value()));
    }

    auto quote = [](const std::wstring& value) -> std::wstring {
        if (value.find_first_of(L" \t\"") == std::wstring::npos) {
            return value;
        }
        std::wstring out = L"\"";
        size_t backslashes = 0;
        for (wchar_t ch : value) {
            if (ch == L'\\') {
                ++backslashes;
                out.push_back(ch);
                continue;
            }
            if (ch == L'"') {
                out.append(backslashes, L'\\');
                out.push_back(L'\\');
                out.push_back(ch);
                backslashes = 0;
                continue;
            }
            backslashes = 0;
            out.push_back(ch);
        }
        out.push_back(L'"');
        return out;
    };

    std::wstring cmdline;
    for (size_t i = 0; i < wide_parts.size(); ++i) {
        if (i) {
            cmdline.push_back(L' ');
        }
        cmdline += quote(wide_parts[i]);
    }

    STARTUPINFOW si{};
    si.cb = sizeof(si);
    PROCESS_INFORMATION pi{};
    BOOL ok = CreateProcessW(
        nullptr,
        cmdline.data(),
        nullptr,
        nullptr,
        TRUE,
        0,
        nullptr,
        nullptr,
        &si,
        &pi);
    if (!ok) {
        std::cerr << "codex resume shim: failed to launch real codex binary at "
                  << wide_to_utf8(real_exe.wstring()) << "\n";
        return 1;
    }
    WaitForSingleObject(pi.hProcess, INFINITE);
    DWORD exit_code = 1;
    GetExitCodeProcess(pi.hProcess, &exit_code);
    CloseHandle(pi.hThread);
    CloseHandle(pi.hProcess);
    return static_cast<int>(exit_code);
}

std::optional<std::string> interactive_picker(const std::vector<SessionRecord>& all_records, const ResumeArgs& options) {
    char cwd_buffer[MAX_PATH] = {};
    GetCurrentDirectoryA(MAX_PATH, cwd_buffer);
    std::string cwd = cwd_buffer;
    std::string filter;
    size_t page = 0;

    while (true) {
        std::vector<SessionRecord> visible = filter_sessions(all_records, options, cwd, filter);
        if (visible.empty()) {
            std::cout << "\nNo matching sessions.";
            if (!filter.empty()) {
                std::cout << " Clear the filter or press q to cancel.\n";
            } else {
                std::cout << "\n";
            }
        } else {
            print_session_page(visible, page, options, filter);
        }

        const std::string input = prompt_line("> ");
        if (input.empty()) {
            std::cout << "Cancelled.\n";
            return std::nullopt;
        }
        if (iequals(input, "q") || iequals(input, "quit")) {
            std::cout << "Cancelled.\n";
            return std::nullopt;
        }
        if (!input.empty() && input[0] == '/') {
            filter = trim(input.substr(1));
            page = 0;
            continue;
        }
        if (iequals(input, "n") || iequals(input, "next")) {
            ++page;
            continue;
        }
        if (iequals(input, "p") || iequals(input, "prev")) {
            if (page > 0) {
                --page;
            }
            continue;
        }

        if (visible.empty()) {
            continue;
        }
        const size_t start = page * kPageSize;
        const size_t end = (std::min)(visible.size(), start + kPageSize);
        try {
            const size_t selected = static_cast<size_t>(std::stoul(input));
            if (selected == 0 || start + selected > end) {
                std::cout << "Selection out of range.\n";
                continue;
            }
            return visible[start + selected - 1].id;
        } catch (...) {
            std::cout << "Unknown command.\n";
        }
    }
}

} // namespace

int wmain() {
    int argc = 0;
    wchar_t** argv = CommandLineToArgvW(GetCommandLineW(), &argc);
    if (argv == nullptr || argc <= 0) {
        return 1;
    }

    std::vector<std::string> args;
    args.reserve(static_cast<size_t>(argc));
    for (int i = 0; i < argc; ++i) {
        args.push_back(wide_to_utf8(argv[i]));
    }
    LocalFree(argv);

    const fs::path self_path = fs::canonical(fs::path(utf8_to_wide(args[0])));
    const fs::path real_exe = self_path.parent_path() / L"codex-real.exe";
    if (!fs::exists(real_exe)) {
        std::cerr << "codex resume shim: missing real binary " << wide_to_utf8(real_exe.wstring()) << "\n";
        return 1;
    }

    const ResumeArgs resume_args = analyze_resume_args(args);
    if (!resume_args.handled || resume_args.help_like || resume_args.has_last || resume_args.has_explicit_target) {
        return run_real_codex(real_exe, args, std::nullopt);
    }

    const std::vector<SessionRecord> records = build_or_refresh_index();
    if (records.empty()) {
        std::cerr << "codex resume shim: no indexed sessions found.\n";
        return 1;
    }

    const auto chosen = interactive_picker(records, resume_args);
    if (!chosen.has_value()) {
        return 1;
    }
    return run_real_codex(real_exe, args, chosen);
}
