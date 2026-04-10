#include "index/knowledge_base.h"

#include <sqlite3.h>
#include <spdlog/spdlog.h>
#include <openssl/sha.h>

#include <filesystem>
#include <fstream>
#include <sstream>
#include <regex>
#include <chrono>
#include <algorithm>
#include <set>
#include <map>
#include <format>

namespace wizard::index {

namespace fs = std::filesystem;

namespace {

bool regexSearchNoThrow(const std::string& line,
                        std::smatch& match,
                        const std::regex& pattern,
                        const std::string& rel_path,
                        int line_num,
                        std::string_view pattern_name) {
    try {
        return std::regex_search(line, match, pattern);
    } catch (const std::regex_error& e) {
        spdlog::warn("Skipping {} regex on {}:{} due to std::regex_error: {}",
                     pattern_name, rel_path, line_num, e.what());
        return false;
    }
}

} // anonymous namespace

std::string symbolKindStr(SymbolKind kind) {
    switch (kind) {
        case SymbolKind::Function:   return "function";
        case SymbolKind::Method:     return "method";
        case SymbolKind::Class:      return "class";
        case SymbolKind::Struct:     return "struct";
        case SymbolKind::Enum:       return "enum";
        case SymbolKind::Macro:      return "macro";
        case SymbolKind::Variable:   return "variable";
        case SymbolKind::Typedef:    return "typedef";
        case SymbolKind::Namespace:  return "namespace";
        case SymbolKind::Interface:  return "interface";
        case SymbolKind::Property:   return "property";
        case SymbolKind::Constant:   return "constant";
        case SymbolKind::Field:      return "field";
        case SymbolKind::EnumMember: return "enum_member";
    }
    return "unknown";
}

// ── Construction / Schema ──

KnowledgeBase::KnowledgeBase(const fs::path& db_path) : db_path_(db_path) {
    int rc = sqlite3_open(db_path.string().c_str(), &db_);
    if (rc != SQLITE_OK) {
        spdlog::error("Failed to open knowledge base: {}", sqlite3_errmsg(db_));
        db_ = nullptr;
        return;
    }

    // Performance pragmas
    sqlite3_exec(db_, "PRAGMA journal_mode=WAL", nullptr, nullptr, nullptr);
    sqlite3_exec(db_, "PRAGMA synchronous=NORMAL", nullptr, nullptr, nullptr);
    sqlite3_exec(db_, "PRAGMA cache_size=-64000", nullptr, nullptr, nullptr);  // 64MB

    createSchema();
}

KnowledgeBase::~KnowledgeBase() {
    if (db_) {
        sqlite3_close(db_);
    }
}

void KnowledgeBase::createSchema() {
    const char* sql = R"(
        CREATE TABLE IF NOT EXISTS files (
            path TEXT PRIMARY KEY,
            language TEXT,
            size_bytes INTEGER,
            sha256 TEXT,
            line_count INTEGER,
            indexed_at TEXT DEFAULT (datetime('now'))
        );

        CREATE TABLE IF NOT EXISTS symbols (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            name TEXT NOT NULL,
            qualified_name TEXT,
            kind TEXT NOT NULL,
            language TEXT,
            file TEXT NOT NULL,
            line INTEGER,
            signature TEXT,
            scope TEXT,
            FOREIGN KEY (file) REFERENCES files(path)
        );

        CREATE TABLE IF NOT EXISTS relations (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            src_name TEXT NOT NULL,
            dst_name TEXT NOT NULL,
            rel_type TEXT NOT NULL,
            file TEXT,
            weight INTEGER DEFAULT 1
        );

        CREATE TABLE IF NOT EXISTS meta (
            key TEXT PRIMARY KEY,
            value TEXT
        );

        CREATE INDEX IF NOT EXISTS idx_symbols_name ON symbols(name);
        CREATE INDEX IF NOT EXISTS idx_symbols_file ON symbols(file);
        CREATE INDEX IF NOT EXISTS idx_symbols_kind ON symbols(kind);
        CREATE INDEX IF NOT EXISTS idx_symbols_qualified ON symbols(qualified_name);
        CREATE INDEX IF NOT EXISTS idx_relations_src ON relations(src_name);
        CREATE INDEX IF NOT EXISTS idx_relations_dst ON relations(dst_name);
        CREATE INDEX IF NOT EXISTS idx_relations_file ON relations(file);
        CREATE INDEX IF NOT EXISTS idx_files_language ON files(language);

        -- Wizard Memory: lessons learned from past tasks
        CREATE TABLE IF NOT EXISTS lessons (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            category TEXT NOT NULL,    -- 'bug_fix', 'pattern', 'pitfall', 'technique', 'architecture'
            title TEXT NOT NULL,
            content TEXT NOT NULL,
            tags TEXT,                 -- comma-separated tags for search
            project TEXT,              -- project name (for project-specific lessons)
            language TEXT,             -- relevant programming language
            confidence REAL DEFAULT 1.0,  -- 0.0-1.0, decays if proven wrong
            use_count INTEGER DEFAULT 0,
            created_at TEXT DEFAULT (datetime('now')),
            last_used TEXT
        );

        -- Wizard Memory: project-specific knowledge
        CREATE TABLE IF NOT EXISTS project_notes (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            project TEXT NOT NULL,
            topic TEXT NOT NULL,        -- 'architecture', 'conventions', 'gotchas', 'dependencies', 'build'
            content TEXT NOT NULL,
            created_at TEXT DEFAULT (datetime('now')),
            updated_at TEXT DEFAULT (datetime('now'))
        );

        -- Wizard Memory: domain knowledge (internalized from books, articles, docs)
        CREATE TABLE IF NOT EXISTS domain_knowledge (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            domain TEXT NOT NULL,       -- 'cpp', 'python', 'design_patterns', 'algorithms', 'math', 'physics'
            topic TEXT NOT NULL,
            content TEXT NOT NULL,
            source TEXT,                -- book/article/url reference
            tags TEXT,
            created_at TEXT DEFAULT (datetime('now'))
        );

        CREATE INDEX IF NOT EXISTS idx_lessons_category ON lessons(category);
        CREATE INDEX IF NOT EXISTS idx_lessons_tags ON lessons(tags);
        CREATE INDEX IF NOT EXISTS idx_lessons_project ON lessons(project);
        CREATE INDEX IF NOT EXISTS idx_project_notes_project ON project_notes(project);
        CREATE INDEX IF NOT EXISTS idx_project_notes_topic ON project_notes(topic);
        CREATE INDEX IF NOT EXISTS idx_domain_knowledge_domain ON domain_knowledge(domain);
        CREATE INDEX IF NOT EXISTS idx_domain_knowledge_topic ON domain_knowledge(topic);
    )";

    char* err = nullptr;
    if (sqlite3_exec(db_, sql, nullptr, nullptr, &err) != SQLITE_OK) {
        spdlog::error("Schema creation failed: {}", err ? err : "unknown");
        if (err) sqlite3_free(err);
    }
}

void KnowledgeBase::beginTransaction() {
    sqlite3_exec(db_, "BEGIN TRANSACTION", nullptr, nullptr, nullptr);
}

void KnowledgeBase::commitTransaction() {
    sqlite3_exec(db_, "COMMIT", nullptr, nullptr, nullptr);
}

// ── File Hashing ──

std::string KnowledgeBase::computeSha256(const fs::path& path) const {
    std::ifstream file(path, std::ios::binary);
    if (!file.is_open()) return "";

    SHA256_CTX ctx;
    SHA256_Init(&ctx);

    char buf[8192];
    while (file.read(buf, sizeof(buf))) {
        SHA256_Update(&ctx, buf, file.gcount());
    }
    if (file.gcount() > 0) {
        SHA256_Update(&ctx, buf, file.gcount());
    }

    unsigned char hash[SHA256_DIGEST_LENGTH];
    SHA256_Final(hash, &ctx);

    std::string result;
    result.reserve(SHA256_DIGEST_LENGTH * 2);
    for (int i = 0; i < SHA256_DIGEST_LENGTH; i++) {
        result += std::format("{:02x}", hash[i]);
    }
    return result;
}

std::string KnowledgeBase::getStoredHash(const std::string& rel_path) const {
    sqlite3_stmt* stmt;
    sqlite3_prepare_v2(db_, "SELECT sha256 FROM files WHERE path = ?", -1, &stmt, nullptr);
    sqlite3_bind_text(stmt, 1, rel_path.c_str(), -1, SQLITE_TRANSIENT);

    std::string hash;
    if (sqlite3_step(stmt) == SQLITE_ROW) {
        const char* val = reinterpret_cast<const char*>(sqlite3_column_text(stmt, 0));
        if (val) hash = val;
    }
    sqlite3_finalize(stmt);
    return hash;
}

// ── Insert Helpers ──

void KnowledgeBase::insertFile(const FileInfo& info) {
    sqlite3_stmt* stmt;
    sqlite3_prepare_v2(db_,
        "INSERT OR REPLACE INTO files (path, language, size_bytes, sha256, line_count) "
        "VALUES (?, ?, ?, ?, ?)", -1, &stmt, nullptr);
    sqlite3_bind_text(stmt, 1, info.path.c_str(), -1, SQLITE_TRANSIENT);
    sqlite3_bind_text(stmt, 2, info.language.c_str(), -1, SQLITE_TRANSIENT);
    sqlite3_bind_int64(stmt, 3, info.size_bytes);
    sqlite3_bind_text(stmt, 4, info.sha256.c_str(), -1, SQLITE_TRANSIENT);
    sqlite3_bind_int(stmt, 5, info.line_count);
    sqlite3_step(stmt);
    sqlite3_finalize(stmt);
}

void KnowledgeBase::insertSymbol(const Symbol& sym) {
    sqlite3_stmt* stmt;
    sqlite3_prepare_v2(db_,
        "INSERT INTO symbols (name, qualified_name, kind, language, file, line, signature, scope) "
        "VALUES (?, ?, ?, ?, ?, ?, ?, ?)", -1, &stmt, nullptr);
    sqlite3_bind_text(stmt, 1, sym.name.c_str(), -1, SQLITE_TRANSIENT);
    sqlite3_bind_text(stmt, 2, sym.qualified_name.c_str(), -1, SQLITE_TRANSIENT);
    sqlite3_bind_text(stmt, 3, symbolKindStr(sym.kind).c_str(), -1, SQLITE_TRANSIENT);
    sqlite3_bind_text(stmt, 4, sym.language.c_str(), -1, SQLITE_TRANSIENT);
    sqlite3_bind_text(stmt, 5, sym.file.c_str(), -1, SQLITE_TRANSIENT);
    sqlite3_bind_int(stmt, 6, sym.line);
    sqlite3_bind_text(stmt, 7, sym.signature.c_str(), -1, SQLITE_TRANSIENT);
    sqlite3_bind_text(stmt, 8, sym.scope.c_str(), -1, SQLITE_TRANSIENT);
    sqlite3_step(stmt);
    sqlite3_finalize(stmt);
}

void KnowledgeBase::insertRelation(const Relation& rel) {
    sqlite3_stmt* stmt;
    sqlite3_prepare_v2(db_,
        "INSERT INTO relations (src_name, dst_name, rel_type, file, weight) "
        "VALUES (?, ?, ?, ?, ?)", -1, &stmt, nullptr);
    sqlite3_bind_text(stmt, 1, rel.src_name.c_str(), -1, SQLITE_TRANSIENT);
    sqlite3_bind_text(stmt, 2, rel.dst_name.c_str(), -1, SQLITE_TRANSIENT);
    sqlite3_bind_text(stmt, 3, rel.rel_type.c_str(), -1, SQLITE_TRANSIENT);
    sqlite3_bind_text(stmt, 4, rel.file.c_str(), -1, SQLITE_TRANSIENT);
    sqlite3_bind_int(stmt, 5, rel.weight);
    sqlite3_step(stmt);
    sqlite3_finalize(stmt);
}

void KnowledgeBase::clearFile(const std::string& path) {
    sqlite3_stmt* stmt;
    sqlite3_prepare_v2(db_, "DELETE FROM symbols WHERE file = ?", -1, &stmt, nullptr);
    sqlite3_bind_text(stmt, 1, path.c_str(), -1, SQLITE_TRANSIENT);
    sqlite3_step(stmt);
    sqlite3_finalize(stmt);

    sqlite3_prepare_v2(db_, "DELETE FROM relations WHERE file = ?", -1, &stmt, nullptr);
    sqlite3_bind_text(stmt, 1, path.c_str(), -1, SQLITE_TRANSIENT);
    sqlite3_step(stmt);
    sqlite3_finalize(stmt);
}

// ── Language Detection ──

std::string KnowledgeBase::detectLanguage(const fs::path& path) {
    static const std::map<std::string, std::string> ext_map = {
        {".cpp", "cpp"}, {".cc", "cpp"}, {".cxx", "cpp"}, {".c", "c"},
        {".h", "cpp"}, {".hpp", "cpp"}, {".hh", "cpp"},
        {".py", "python"}, {".pyw", "python"},
        {".rs", "rust"}, {".go", "go"}, {".java", "java"},
        {".ts", "typescript"}, {".tsx", "typescript"},
        {".js", "javascript"}, {".jsx", "javascript"},
        {".cs", "csharp"}, {".rb", "ruby"}, {".kt", "kotlin"},
        {".swift", "swift"}, {".cmake", "cmake"},
        {".yaml", "yaml"}, {".yml", "yaml"}, {".json", "json"},
        {".toml", "toml"}, {".xml", "xml"}, {".html", "html"},
    };

    auto ext = path.extension().string();
    std::transform(ext.begin(), ext.end(), ext.begin(), ::tolower);

    auto it = ext_map.find(ext);
    if (it != ext_map.end()) return it->second;

    // Check special filenames
    auto name = path.filename().string();
    if (name == "CMakeLists.txt") return "cmake";
    if (name == "Makefile" || name == "makefile") return "make";
    if (name == "Dockerfile") return "docker";

    return "unknown";
}

// ── Symbol Extraction ──

void KnowledgeBase::extractCppSymbols(const std::string& rel_path,
                                       const std::string& content) {
    static const std::regex class_re(R"(^\s*(?:class|struct)\s+(\w+))");
    static const std::regex enum_re(R"(^\s*enum\s+(?:class\s+)?(\w+))");
    static const std::regex ns_re(R"(^\s*namespace\s+(\w+(?:::\w+)*))");
    static const std::regex define_re(R"(^\s*#define\s+(\w+)(?:\(([^)]*)\))?)");
    static const std::regex fn_re(
        R"(^\s*(?:(?:static|inline|virtual|explicit|constexpr|override|const|volatile|noexcept|extern)\s+)*)"
        R"((?:[\w:*&<>,\s]+?)\s+(\w+)\s*\(([^)]*)\)\s*(?:const\s*)?(?:override\s*)?(?:noexcept\s*)?\s*[{;])");

    static const std::set<std::string> skip_names = {
        "if", "for", "while", "switch", "catch", "return", "sizeof", "typeof",
        "else", "do", "case", "break", "continue", "throw", "new", "delete"
    };

    std::istringstream iss(content);
    std::string line;
    int line_num = 0;
    std::string current_ns;
    std::string current_class;

    while (std::getline(iss, line)) {
        line_num++;
        std::smatch m;

        if (regexSearchNoThrow(line, m, class_re, rel_path, line_num, "cpp_class")) {
            current_class = m[1].str();
            auto qn = current_ns.empty() ? current_class : current_ns + "::" + current_class;
            insertSymbol({m[1].str(), qn,
                          line.find("struct") != std::string::npos ? SymbolKind::Struct : SymbolKind::Class,
                          "cpp", rel_path, line_num, "", current_ns});
        } else if (regexSearchNoThrow(line, m, enum_re, rel_path, line_num, "cpp_enum")) {
            insertSymbol({m[1].str(), "", SymbolKind::Enum, "cpp", rel_path, line_num, "", current_ns});
        } else if (regexSearchNoThrow(line, m, ns_re, rel_path, line_num, "cpp_namespace")) {
            current_ns = m[1].str();
        } else if (regexSearchNoThrow(line, m, define_re, rel_path, line_num, "cpp_define")) {
            std::string sig = m[2].matched ? "(" + m[2].str() + ")" : "";
            insertSymbol({m[1].str(), "", SymbolKind::Macro, "cpp", rel_path, line_num, sig, ""});
        } else if (regexSearchNoThrow(line, m, fn_re, rel_path, line_num, "cpp_function")) {
            auto name = m[1].str();
            if (!skip_names.contains(name)) {
                auto kind = current_class.empty() ? SymbolKind::Function : SymbolKind::Method;
                auto scope = current_class.empty() ? current_ns : current_class;
                auto qn = scope.empty() ? name : scope + "::" + name;
                insertSymbol({name, qn, kind, "cpp", rel_path, line_num,
                              "(" + m[2].str() + ")", scope});
            }
        }
    }
}

void KnowledgeBase::extractPythonSymbols(const std::string& rel_path,
                                          const std::string& content) {
    static const std::regex class_re(R"(^\s*class\s+(\w+)(?:\s*\(([^)]*)\))?\s*:)");
    static const std::regex fn_re(R"(^\s*(?:async\s+)?def\s+(\w+)\s*\(([^)]*)\))");

    std::istringstream iss(content);
    std::string line;
    int line_num = 0;
    std::string current_class;

    while (std::getline(iss, line)) {
        line_num++;
        std::smatch m;

        if (regexSearchNoThrow(line, m, class_re, rel_path, line_num, "python_class")) {
            current_class = m[1].str();
            std::string bases = m[2].matched ? "(" + m[2].str() + ")" : "";
            insertSymbol({m[1].str(), m[1].str(), SymbolKind::Class,
                          "python", rel_path, line_num, bases, ""});
        } else if (regexSearchNoThrow(line, m, fn_re, rel_path, line_num, "python_function")) {
            auto kind = current_class.empty() ? SymbolKind::Function : SymbolKind::Method;
            auto qn = current_class.empty() ? m[1].str() : current_class + "." + m[1].str();
            insertSymbol({m[1].str(), qn, kind, "python", rel_path, line_num,
                          "(" + m[2].str() + ")", current_class});
        }

        // Reset class context at top-level (no indentation)
        if (!line.empty() && line[0] != ' ' && line[0] != '\t' &&
            !line.starts_with("class ") && !line.starts_with("def ")) {
            // Heuristic: non-indented non-def/class resets class context
        }
    }
}

void KnowledgeBase::extractIncludes(const std::string& rel_path,
                                     const std::string& content,
                                     const std::string& language) {
    if (language == "cpp" || language == "c") {
        static const std::regex inc_re(R"(^\s*#include\s*[<"]([^>"]+)[>"])");
        std::istringstream iss(content);
        std::string line;
        int line_num = 0;
        while (std::getline(iss, line)) {
            line_num++;
            std::smatch m;
            if (regexSearchNoThrow(line, m, inc_re, rel_path, line_num, "cpp_include")) {
                insertRelation({rel_path, m[1].str(), "includes", rel_path, 1});
            }
        }
    } else if (language == "python") {
        static const std::regex imp_re(R"(^\s*(?:from\s+([\w.]+)\s+)?import\s+([\w., ]+))");
        std::istringstream iss(content);
        std::string line;
        int line_num = 0;
        while (std::getline(iss, line)) {
            line_num++;
            std::smatch m;
            if (regexSearchNoThrow(line, m, imp_re, rel_path, line_num, "python_import")) {
                std::string module = m[1].matched ? m[1].str() : m[2].str();
                insertRelation({rel_path, module, "imports", rel_path, 1});
            }
        }
    }
}

// ── Project Indexing ──

KnowledgeBase::IndexStats KnowledgeBase::indexProject(const fs::path& root, int max_files) {
    auto start = std::chrono::steady_clock::now();
    IndexStats stats;

    if (!db_) return stats;

    static const std::set<std::string> skip_dirs = {
        ".git", "node_modules", "build", "__pycache__", "vcpkg_installed",
        ".vs", ".idea", "target", "dist", "venv", ".venv", "env"
    };

    static const std::set<std::string> binary_exts = {
        ".exe", ".dll", ".obj", ".o", ".a", ".lib", ".so", ".dylib",
        ".png", ".jpg", ".jpeg", ".gif", ".bmp", ".ico", ".svg",
        ".zip", ".tar", ".gz", ".7z", ".rar", ".pdf",
        ".pdb", ".ilk", ".exp", ".pch", ".sqlite", ".db",
    };

    // Store root in meta
    sqlite3_stmt* stmt;
    sqlite3_prepare_v2(db_,
        "INSERT OR REPLACE INTO meta (key, value) VALUES ('root', ?)", -1, &stmt, nullptr);
    sqlite3_bind_text(stmt, 1, root.string().c_str(), -1, SQLITE_TRANSIENT);
    sqlite3_step(stmt);
    sqlite3_finalize(stmt);

    beginTransaction();

    for (const auto& entry : fs::recursive_directory_iterator(
             root, fs::directory_options::skip_permission_denied)) {

        if (stats.files_scanned >= max_files) break;

        // Skip excluded directories
        if (entry.is_directory()) {
            auto name = entry.path().filename().string();
            if (skip_dirs.contains(name) || name.starts_with(".")) {
                // Can't actually skip with recursive_directory_iterator easily,
                // but the files underneath will be filtered by path check
            }
            continue;
        }

        if (!entry.is_regular_file()) continue;
        if (entry.file_size() > 2'097'152) continue;  // Skip >2MB

        // Check for excluded directories in path
        auto rel = fs::relative(entry.path(), root).string();
        std::replace(rel.begin(), rel.end(), '\\', '/');
        bool skip = false;
        for (const auto& sd : skip_dirs) {
            if (rel.find(sd + "/") != std::string::npos || rel.starts_with(sd + "/")) {
                skip = true;
                break;
            }
        }
        if (skip) continue;

        auto ext = entry.path().extension().string();
        std::transform(ext.begin(), ext.end(), ext.begin(), ::tolower);
        if (binary_exts.contains(ext)) continue;

        auto lang = detectLanguage(entry.path());
        if (lang == "unknown") continue;

        stats.files_scanned++;

        // Check if file has changed since last index
        auto hash = computeSha256(entry.path());
        auto stored_hash = getStoredHash(rel);
        if (hash == stored_hash) continue;  // Unchanged — skip

        // File changed or new — re-index
        clearFile(rel);

        // Read content
        std::ifstream file(entry.path());
        if (!file.is_open()) continue;
        std::string content((std::istreambuf_iterator<char>(file)), {});
        file.close();

        int line_count = static_cast<int>(std::count(content.begin(), content.end(), '\n')) + 1;

        insertFile({rel, lang, static_cast<int64_t>(entry.file_size()),
                    hash, line_count, true});

        // Extract symbols and relations
        int sym_before = stats.symbols_found;
        if (lang == "cpp" || lang == "c") {
            extractCppSymbols(rel, content);
        } else if (lang == "python") {
            extractPythonSymbols(rel, content);
        }
        extractIncludes(rel, content, lang);

        stats.files_indexed++;

        // Count symbols added (approximate)
        sqlite3_prepare_v2(db_, "SELECT COUNT(*) FROM symbols WHERE file = ?", -1, &stmt, nullptr);
        sqlite3_bind_text(stmt, 1, rel.c_str(), -1, SQLITE_TRANSIENT);
        if (sqlite3_step(stmt) == SQLITE_ROW) {
            stats.symbols_found += sqlite3_column_int(stmt, 0);
        }
        sqlite3_finalize(stmt);
    }

    // Update meta
    sqlite3_prepare_v2(db_,
        "INSERT OR REPLACE INTO meta (key, value) VALUES ('indexed_at', datetime('now'))",
        -1, &stmt, nullptr);
    sqlite3_step(stmt);
    sqlite3_finalize(stmt);

    commitTransaction();

    auto end = std::chrono::steady_clock::now();
    stats.elapsed_seconds = std::chrono::duration<double>(end - start).count();

    spdlog::info("Indexed project: {} files scanned, {} indexed, {} symbols in {:.2f}s",
                 stats.files_scanned, stats.files_indexed, stats.symbols_found,
                 stats.elapsed_seconds);

    return stats;
}

void KnowledgeBase::indexFile(const fs::path& root, const fs::path& file) {
    if (!db_ || !fs::exists(file)) return;

    auto rel = fs::relative(file, root).string();
    std::replace(rel.begin(), rel.end(), '\\', '/');

    auto lang = detectLanguage(file);
    if (lang == "unknown") return;

    beginTransaction();
    clearFile(rel);

    std::ifstream f(file);
    if (!f.is_open()) { commitTransaction(); return; }
    std::string content((std::istreambuf_iterator<char>(f)), {});
    f.close();

    int line_count = static_cast<int>(std::count(content.begin(), content.end(), '\n')) + 1;
    auto hash = computeSha256(file);

    insertFile({rel, lang, static_cast<int64_t>(fs::file_size(file)), hash, line_count, true});

    if (lang == "cpp" || lang == "c") extractCppSymbols(rel, content);
    else if (lang == "python") extractPythonSymbols(rel, content);
    extractIncludes(rel, content, lang);

    commitTransaction();
}

// ── Querying ──

std::vector<Symbol> KnowledgeBase::searchSymbols(const std::string& pattern, int limit) const {
    std::vector<Symbol> results;
    if (!db_) return results;

    sqlite3_stmt* stmt;
    sqlite3_prepare_v2(db_,
        "SELECT name, qualified_name, kind, language, file, line, signature, scope "
        "FROM symbols WHERE name LIKE ? OR qualified_name LIKE ? ORDER BY name LIMIT ?",
        -1, &stmt, nullptr);

    std::string like = "%" + pattern + "%";
    sqlite3_bind_text(stmt, 1, like.c_str(), -1, SQLITE_TRANSIENT);
    sqlite3_bind_text(stmt, 2, like.c_str(), -1, SQLITE_TRANSIENT);
    sqlite3_bind_int(stmt, 3, limit);

    while (sqlite3_step(stmt) == SQLITE_ROW) {
        Symbol sym;
        sym.name = reinterpret_cast<const char*>(sqlite3_column_text(stmt, 0));
        auto qn = sqlite3_column_text(stmt, 1);
        sym.qualified_name = qn ? reinterpret_cast<const char*>(qn) : "";
        // Map kind string back (simplified)
        sym.kind = SymbolKind::Function;  // Default
        auto kind_str = std::string(reinterpret_cast<const char*>(sqlite3_column_text(stmt, 2)));
        if (kind_str == "class") sym.kind = SymbolKind::Class;
        else if (kind_str == "struct") sym.kind = SymbolKind::Struct;
        else if (kind_str == "enum") sym.kind = SymbolKind::Enum;
        else if (kind_str == "method") sym.kind = SymbolKind::Method;
        else if (kind_str == "macro") sym.kind = SymbolKind::Macro;

        sym.language = reinterpret_cast<const char*>(sqlite3_column_text(stmt, 3));
        sym.file = reinterpret_cast<const char*>(sqlite3_column_text(stmt, 4));
        sym.line = sqlite3_column_int(stmt, 5);
        auto sig = sqlite3_column_text(stmt, 6);
        sym.signature = sig ? reinterpret_cast<const char*>(sig) : "";
        auto sc = sqlite3_column_text(stmt, 7);
        sym.scope = sc ? reinterpret_cast<const char*>(sc) : "";

        results.push_back(sym);
    }
    sqlite3_finalize(stmt);
    return results;
}

std::vector<Symbol> KnowledgeBase::symbolsInFile(const std::string& path) const {
    std::vector<Symbol> results;
    if (!db_) return results;

    sqlite3_stmt* stmt;
    sqlite3_prepare_v2(db_,
        "SELECT name, qualified_name, kind, language, file, line, signature, scope "
        "FROM symbols WHERE file = ? ORDER BY line",
        -1, &stmt, nullptr);
    sqlite3_bind_text(stmt, 1, path.c_str(), -1, SQLITE_TRANSIENT);

    while (sqlite3_step(stmt) == SQLITE_ROW) {
        Symbol sym;
        sym.name = reinterpret_cast<const char*>(sqlite3_column_text(stmt, 0));
        auto qn = sqlite3_column_text(stmt, 1);
        sym.qualified_name = qn ? reinterpret_cast<const char*>(qn) : "";
        sym.kind = SymbolKind::Function;
        sym.language = reinterpret_cast<const char*>(sqlite3_column_text(stmt, 3));
        sym.file = reinterpret_cast<const char*>(sqlite3_column_text(stmt, 4));
        sym.line = sqlite3_column_int(stmt, 5);
        auto sig = sqlite3_column_text(stmt, 6);
        sym.signature = sig ? reinterpret_cast<const char*>(sig) : "";
        results.push_back(sym);
    }
    sqlite3_finalize(stmt);
    return results;
}

std::vector<std::string> KnowledgeBase::includedBy(const std::string& name) const {
    std::vector<std::string> results;
    if (!db_) return results;

    sqlite3_stmt* stmt;
    sqlite3_prepare_v2(db_,
        "SELECT DISTINCT src_name FROM relations WHERE dst_name LIKE ? AND rel_type IN ('includes', 'imports')",
        -1, &stmt, nullptr);
    std::string like = "%" + name + "%";
    sqlite3_bind_text(stmt, 1, like.c_str(), -1, SQLITE_TRANSIENT);

    while (sqlite3_step(stmt) == SQLITE_ROW) {
        results.emplace_back(reinterpret_cast<const char*>(sqlite3_column_text(stmt, 0)));
    }
    sqlite3_finalize(stmt);
    return results;
}

std::vector<ContextSuggestion> KnowledgeBase::suggestContext(
    const std::string& query, int max_results) const {

    if (!db_) return {};

    // Tokenize query
    std::vector<std::string> tokens;
    std::istringstream iss(query);
    std::string word;
    while (iss >> word) {
        std::transform(word.begin(), word.end(), word.begin(), ::tolower);
        if (word.size() > 2) tokens.push_back(word);
    }

    if (tokens.empty()) return {};

    // Score files by multiple evidence sources
    std::map<std::string, ContextSuggestion> scores;

    // Evidence 1: Symbol name matches (weight: 6.0)
    for (const auto& token : tokens) {
        sqlite3_stmt* stmt;
        sqlite3_prepare_v2(db_,
            "SELECT file, name, line_count FROM symbols s "
            "JOIN files f ON s.file = f.path "
            "WHERE LOWER(s.name) LIKE ? OR LOWER(s.qualified_name) LIKE ?",
            -1, &stmt, nullptr);
        std::string like = "%" + token + "%";
        sqlite3_bind_text(stmt, 1, like.c_str(), -1, SQLITE_TRANSIENT);
        sqlite3_bind_text(stmt, 2, like.c_str(), -1, SQLITE_TRANSIENT);

        while (sqlite3_step(stmt) == SQLITE_ROW) {
            auto file = std::string(reinterpret_cast<const char*>(sqlite3_column_text(stmt, 0)));
            auto sym_name = std::string(reinterpret_cast<const char*>(sqlite3_column_text(stmt, 1)));
            auto& s = scores[file];
            s.path = file;
            s.line_count = sqlite3_column_int(stmt, 2);
            s.score += 6.0;
            s.evidence.push_back("symbol:" + sym_name);
        }
        sqlite3_finalize(stmt);
    }

    // Evidence 2: Filename/path matches (weight: 5.0)
    {
        sqlite3_stmt* stmt;
        sqlite3_prepare_v2(db_,
            "SELECT path, language, line_count FROM files", -1, &stmt, nullptr);

        while (sqlite3_step(stmt) == SQLITE_ROW) {
            auto file = std::string(reinterpret_cast<const char*>(sqlite3_column_text(stmt, 0)));
            std::string lower_file = file;
            std::transform(lower_file.begin(), lower_file.end(), lower_file.begin(), ::tolower);

            for (const auto& token : tokens) {
                if (lower_file.find(token) != std::string::npos) {
                    auto& s = scores[file];
                    s.path = file;
                    auto lang = sqlite3_column_text(stmt, 1);
                    s.language = lang ? reinterpret_cast<const char*>(lang) : "";
                    s.line_count = sqlite3_column_int(stmt, 2);
                    s.score += 5.0;
                    s.evidence.push_back("path:" + token);
                }
            }
        }
        sqlite3_finalize(stmt);
    }

    // Evidence 3: Relation matches (weight: 3.5)
    for (const auto& token : tokens) {
        sqlite3_stmt* stmt;
        sqlite3_prepare_v2(db_,
            "SELECT DISTINCT file FROM relations WHERE LOWER(src_name) LIKE ? OR LOWER(dst_name) LIKE ?",
            -1, &stmt, nullptr);
        std::string like = "%" + token + "%";
        sqlite3_bind_text(stmt, 1, like.c_str(), -1, SQLITE_TRANSIENT);
        sqlite3_bind_text(stmt, 2, like.c_str(), -1, SQLITE_TRANSIENT);

        while (sqlite3_step(stmt) == SQLITE_ROW) {
            auto file = std::string(reinterpret_cast<const char*>(sqlite3_column_text(stmt, 0)));
            auto& s = scores[file];
            s.path = file;
            s.score += 3.5;
            s.evidence.push_back("relation:" + token);
        }
        sqlite3_finalize(stmt);
    }

    // Convert to vector and sort
    std::vector<ContextSuggestion> results;
    results.reserve(scores.size());
    for (auto& [_, s] : scores) {
        // Deduplicate evidence
        std::set<std::string> seen;
        std::vector<std::string> deduped;
        for (const auto& e : s.evidence) {
            if (seen.insert(e).second) deduped.push_back(e);
        }
        s.evidence = deduped;
        results.push_back(std::move(s));
    }

    std::sort(results.begin(), results.end(),
              [](const auto& a, const auto& b) { return a.score > b.score; });

    if (static_cast<int>(results.size()) > max_results) {
        results.resize(max_results);
    }

    return results;
}

int KnowledgeBase::fileCount() const {
    if (!db_) return 0;
    sqlite3_stmt* stmt;
    sqlite3_prepare_v2(db_, "SELECT COUNT(*) FROM files", -1, &stmt, nullptr);
    int count = 0;
    if (sqlite3_step(stmt) == SQLITE_ROW) count = sqlite3_column_int(stmt, 0);
    sqlite3_finalize(stmt);
    return count;
}

int KnowledgeBase::symbolCount() const {
    if (!db_) return 0;
    sqlite3_stmt* stmt;
    sqlite3_prepare_v2(db_, "SELECT COUNT(*) FROM symbols", -1, &stmt, nullptr);
    int count = 0;
    if (sqlite3_step(stmt) == SQLITE_ROW) count = sqlite3_column_int(stmt, 0);
    sqlite3_finalize(stmt);
    return count;
}

// ── Memory / Learning ──

static std::string safeStr(const unsigned char* ptr) {
    return ptr ? reinterpret_cast<const char*>(ptr) : "";
}

int KnowledgeBase::saveLesson(const Lesson& lesson) {
    if (!db_) return -1;

    sqlite3_stmt* stmt;
    sqlite3_prepare_v2(db_,
        "INSERT INTO lessons (category, title, content, tags, project, language, confidence) "
        "VALUES (?, ?, ?, ?, ?, ?, ?)", -1, &stmt, nullptr);
    sqlite3_bind_text(stmt, 1, lesson.category.c_str(), -1, SQLITE_TRANSIENT);
    sqlite3_bind_text(stmt, 2, lesson.title.c_str(), -1, SQLITE_TRANSIENT);
    sqlite3_bind_text(stmt, 3, lesson.content.c_str(), -1, SQLITE_TRANSIENT);
    sqlite3_bind_text(stmt, 4, lesson.tags.c_str(), -1, SQLITE_TRANSIENT);
    sqlite3_bind_text(stmt, 5, lesson.project.c_str(), -1, SQLITE_TRANSIENT);
    sqlite3_bind_text(stmt, 6, lesson.language.c_str(), -1, SQLITE_TRANSIENT);
    sqlite3_bind_double(stmt, 7, lesson.confidence);
    sqlite3_step(stmt);
    sqlite3_finalize(stmt);

    return static_cast<int>(sqlite3_last_insert_rowid(db_));
}

std::vector<KnowledgeBase::Lesson> KnowledgeBase::recallLessons(
    const std::string& query, int limit) const {

    std::vector<Lesson> results;
    if (!db_) return results;

    sqlite3_stmt* stmt;
    sqlite3_prepare_v2(db_,
        "SELECT id, category, title, content, tags, project, language, confidence, use_count "
        "FROM lessons "
        "WHERE title LIKE ? OR content LIKE ? OR tags LIKE ? "
        "ORDER BY confidence DESC, use_count DESC LIMIT ?",
        -1, &stmt, nullptr);

    std::string like = "%" + query + "%";
    sqlite3_bind_text(stmt, 1, like.c_str(), -1, SQLITE_TRANSIENT);
    sqlite3_bind_text(stmt, 2, like.c_str(), -1, SQLITE_TRANSIENT);
    sqlite3_bind_text(stmt, 3, like.c_str(), -1, SQLITE_TRANSIENT);
    sqlite3_bind_int(stmt, 4, limit);

    while (sqlite3_step(stmt) == SQLITE_ROW) {
        Lesson l;
        l.id = sqlite3_column_int(stmt, 0);
        l.category = safeStr(sqlite3_column_text(stmt, 1));
        l.title = safeStr(sqlite3_column_text(stmt, 2));
        l.content = safeStr(sqlite3_column_text(stmt, 3));
        l.tags = safeStr(sqlite3_column_text(stmt, 4));
        l.project = safeStr(sqlite3_column_text(stmt, 5));
        l.language = safeStr(sqlite3_column_text(stmt, 6));
        l.confidence = sqlite3_column_double(stmt, 7);
        l.use_count = sqlite3_column_int(stmt, 8);
        results.push_back(l);
    }
    sqlite3_finalize(stmt);
    return results;
}

void KnowledgeBase::markLessonUsed(int lesson_id) {
    if (!db_) return;
    sqlite3_stmt* stmt;
    sqlite3_prepare_v2(db_,
        "UPDATE lessons SET use_count = use_count + 1, last_used = datetime('now') WHERE id = ?",
        -1, &stmt, nullptr);
    sqlite3_bind_int(stmt, 1, lesson_id);
    sqlite3_step(stmt);
    sqlite3_finalize(stmt);
}

int KnowledgeBase::saveProjectNote(const ProjectNote& note) {
    if (!db_) return -1;

    // Check if note already exists for this project+topic — update if so
    sqlite3_stmt* check;
    sqlite3_prepare_v2(db_,
        "SELECT id FROM project_notes WHERE project = ? AND topic = ?",
        -1, &check, nullptr);
    sqlite3_bind_text(check, 1, note.project.c_str(), -1, SQLITE_TRANSIENT);
    sqlite3_bind_text(check, 2, note.topic.c_str(), -1, SQLITE_TRANSIENT);

    int existing_id = 0;
    if (sqlite3_step(check) == SQLITE_ROW) {
        existing_id = sqlite3_column_int(check, 0);
    }
    sqlite3_finalize(check);

    if (existing_id > 0) {
        // Update existing
        sqlite3_stmt* stmt;
        sqlite3_prepare_v2(db_,
            "UPDATE project_notes SET content = ?, updated_at = datetime('now') WHERE id = ?",
            -1, &stmt, nullptr);
        sqlite3_bind_text(stmt, 1, note.content.c_str(), -1, SQLITE_TRANSIENT);
        sqlite3_bind_int(stmt, 2, existing_id);
        sqlite3_step(stmt);
        sqlite3_finalize(stmt);
        return existing_id;
    }

    sqlite3_stmt* stmt;
    sqlite3_prepare_v2(db_,
        "INSERT INTO project_notes (project, topic, content) VALUES (?, ?, ?)",
        -1, &stmt, nullptr);
    sqlite3_bind_text(stmt, 1, note.project.c_str(), -1, SQLITE_TRANSIENT);
    sqlite3_bind_text(stmt, 2, note.topic.c_str(), -1, SQLITE_TRANSIENT);
    sqlite3_bind_text(stmt, 3, note.content.c_str(), -1, SQLITE_TRANSIENT);
    sqlite3_step(stmt);
    sqlite3_finalize(stmt);

    return static_cast<int>(sqlite3_last_insert_rowid(db_));
}

std::vector<KnowledgeBase::ProjectNote> KnowledgeBase::getProjectNotes(
    const std::string& project, const std::string& topic) const {

    std::vector<ProjectNote> results;
    if (!db_) return results;

    sqlite3_stmt* stmt;
    if (topic.empty()) {
        sqlite3_prepare_v2(db_,
            "SELECT id, project, topic, content FROM project_notes WHERE project = ? ORDER BY topic",
            -1, &stmt, nullptr);
        sqlite3_bind_text(stmt, 1, project.c_str(), -1, SQLITE_TRANSIENT);
    } else {
        sqlite3_prepare_v2(db_,
            "SELECT id, project, topic, content FROM project_notes WHERE project = ? AND topic = ?",
            -1, &stmt, nullptr);
        sqlite3_bind_text(stmt, 1, project.c_str(), -1, SQLITE_TRANSIENT);
        sqlite3_bind_text(stmt, 2, topic.c_str(), -1, SQLITE_TRANSIENT);
    }

    while (sqlite3_step(stmt) == SQLITE_ROW) {
        ProjectNote n;
        n.id = sqlite3_column_int(stmt, 0);
        n.project = safeStr(sqlite3_column_text(stmt, 1));
        n.topic = safeStr(sqlite3_column_text(stmt, 2));
        n.content = safeStr(sqlite3_column_text(stmt, 3));
        results.push_back(n);
    }
    sqlite3_finalize(stmt);
    return results;
}

int KnowledgeBase::saveDomainKnowledge(const DomainKnowledge& dk) {
    if (!db_) return -1;

    sqlite3_stmt* stmt;
    sqlite3_prepare_v2(db_,
        "INSERT INTO domain_knowledge (domain, topic, content, source, tags) "
        "VALUES (?, ?, ?, ?, ?)", -1, &stmt, nullptr);
    sqlite3_bind_text(stmt, 1, dk.domain.c_str(), -1, SQLITE_TRANSIENT);
    sqlite3_bind_text(stmt, 2, dk.topic.c_str(), -1, SQLITE_TRANSIENT);
    sqlite3_bind_text(stmt, 3, dk.content.c_str(), -1, SQLITE_TRANSIENT);
    sqlite3_bind_text(stmt, 4, dk.source.c_str(), -1, SQLITE_TRANSIENT);
    sqlite3_bind_text(stmt, 5, dk.tags.c_str(), -1, SQLITE_TRANSIENT);
    sqlite3_step(stmt);
    sqlite3_finalize(stmt);

    return static_cast<int>(sqlite3_last_insert_rowid(db_));
}

std::vector<KnowledgeBase::DomainKnowledge> KnowledgeBase::searchKnowledge(
    const std::string& query, const std::string& domain, int limit) const {

    std::vector<DomainKnowledge> results;
    if (!db_) return results;

    sqlite3_stmt* stmt;
    if (domain.empty()) {
        sqlite3_prepare_v2(db_,
            "SELECT id, domain, topic, content, source, tags FROM domain_knowledge "
            "WHERE topic LIKE ? OR content LIKE ? OR tags LIKE ? "
            "ORDER BY id DESC LIMIT ?",
            -1, &stmt, nullptr);
        std::string like = "%" + query + "%";
        sqlite3_bind_text(stmt, 1, like.c_str(), -1, SQLITE_TRANSIENT);
        sqlite3_bind_text(stmt, 2, like.c_str(), -1, SQLITE_TRANSIENT);
        sqlite3_bind_text(stmt, 3, like.c_str(), -1, SQLITE_TRANSIENT);
        sqlite3_bind_int(stmt, 4, limit);
    } else {
        sqlite3_prepare_v2(db_,
            "SELECT id, domain, topic, content, source, tags FROM domain_knowledge "
            "WHERE domain = ? AND (topic LIKE ? OR content LIKE ? OR tags LIKE ?) "
            "ORDER BY id DESC LIMIT ?",
            -1, &stmt, nullptr);
        sqlite3_bind_text(stmt, 1, domain.c_str(), -1, SQLITE_TRANSIENT);
        std::string like = "%" + query + "%";
        sqlite3_bind_text(stmt, 2, like.c_str(), -1, SQLITE_TRANSIENT);
        sqlite3_bind_text(stmt, 3, like.c_str(), -1, SQLITE_TRANSIENT);
        sqlite3_bind_text(stmt, 4, like.c_str(), -1, SQLITE_TRANSIENT);
        sqlite3_bind_int(stmt, 5, limit);
    }

    while (sqlite3_step(stmt) == SQLITE_ROW) {
        DomainKnowledge dk;
        dk.id = sqlite3_column_int(stmt, 0);
        dk.domain = safeStr(sqlite3_column_text(stmt, 1));
        dk.topic = safeStr(sqlite3_column_text(stmt, 2));
        dk.content = safeStr(sqlite3_column_text(stmt, 3));
        dk.source = safeStr(sqlite3_column_text(stmt, 4));
        dk.tags = safeStr(sqlite3_column_text(stmt, 5));
        results.push_back(dk);
    }
    sqlite3_finalize(stmt);
    return results;
}

} // namespace wizard::index
