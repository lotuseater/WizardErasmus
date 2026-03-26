#pragma once

#include <string>
#include <vector>
#include <filesystem>
#include <expected>
#include <functional>

struct sqlite3;

namespace wizard::index {

// Symbol kinds (matching Universal Ctags)
enum class SymbolKind {
    Function, Method, Class, Struct, Enum, Macro, Variable, Typedef,
    Namespace, Interface, Property, Constant, Field, EnumMember
};

std::string symbolKindStr(SymbolKind kind);

struct Symbol {
    std::string name;
    std::string qualified_name;  // namespace::class::name
    SymbolKind kind;
    std::string language;
    std::string file;
    int line = 0;
    std::string signature;
    std::string scope;  // enclosing class/namespace
};

struct FileInfo {
    std::string path;
    std::string language;
    int64_t size_bytes = 0;
    std::string sha256;
    int line_count = 0;
    bool changed = false;
};

struct Relation {
    std::string src_name;
    std::string dst_name;
    std::string rel_type;  // "includes", "calls", "inherits", "imports"
    std::string file;
    int weight = 1;
};

struct ContextSuggestion {
    std::string path;
    double score = 0;
    int line_count = 0;
    std::string language;
    std::vector<std::string> evidence;
};

// SQLite-backed project knowledge base.
// Schema mirrors Serial_to_Google_Doc's code_knowledge_base.py.
class KnowledgeBase {
public:
    // Open or create database at path
    explicit KnowledgeBase(const std::filesystem::path& db_path);
    ~KnowledgeBase();

    // Non-copyable
    KnowledgeBase(const KnowledgeBase&) = delete;
    KnowledgeBase& operator=(const KnowledgeBase&) = delete;

    bool isOpen() const { return db_ != nullptr; }

    // ── Indexing ──

    // Index a project directory (incremental — only re-indexes changed files)
    struct IndexStats {
        int files_scanned = 0;
        int files_indexed = 0;
        int symbols_found = 0;
        int relations_found = 0;
        double elapsed_seconds = 0;
    };
    IndexStats indexProject(const std::filesystem::path& root, int max_files = 5000);

    // Index a single file
    void indexFile(const std::filesystem::path& root, const std::filesystem::path& file);

    // ── Querying ──

    // Search symbols by name (supports SQL LIKE patterns)
    std::vector<Symbol> searchSymbols(const std::string& pattern, int limit = 50) const;

    // Get all symbols in a file
    std::vector<Symbol> symbolsInFile(const std::string& path) const;

    // Find files that include/import a given name
    std::vector<std::string> includedBy(const std::string& name) const;

    // Suggest most relevant files for a task
    std::vector<ContextSuggestion> suggestContext(
        const std::string& query, int max_results = 10) const;

    // Get indexed file count
    int fileCount() const;
    int symbolCount() const;

    // ── Memory / Learning ──

    struct Lesson {
        int id = 0;
        std::string category;
        std::string title;
        std::string content;
        std::string tags;
        std::string project;
        std::string language;
        double confidence = 1.0;
        int use_count = 0;
    };

    struct ProjectNote {
        int id = 0;
        std::string project;
        std::string topic;
        std::string content;
    };

    struct DomainKnowledge {
        int id = 0;
        std::string domain;
        std::string topic;
        std::string content;
        std::string source;
        std::string tags;
    };

    // Save a lesson learned (bug fix pattern, technique, pitfall, etc.)
    int saveLesson(const Lesson& lesson);

    // Recall relevant lessons for a task (searches title, content, tags)
    std::vector<Lesson> recallLessons(const std::string& query, int limit = 10) const;

    // Mark a lesson as used (increments use_count, updates last_used)
    void markLessonUsed(int lesson_id);

    // Save a project-specific note
    int saveProjectNote(const ProjectNote& note);

    // Get all notes for a project, optionally filtered by topic
    std::vector<ProjectNote> getProjectNotes(const std::string& project,
                                              const std::string& topic = "") const;

    // Save domain knowledge (from books, articles, docs)
    int saveDomainKnowledge(const DomainKnowledge& dk);

    // Search domain knowledge
    std::vector<DomainKnowledge> searchKnowledge(const std::string& query,
                                                   const std::string& domain = "",
                                                   int limit = 10) const;

    // Get database path
    std::filesystem::path dbPath() const { return db_path_; }

private:
    void createSchema();
    void beginTransaction();
    void commitTransaction();

    // File hashing for change detection
    std::string computeSha256(const std::filesystem::path& path) const;
    std::string getStoredHash(const std::string& rel_path) const;

    // Insert helpers
    void insertFile(const FileInfo& info);
    void insertSymbol(const Symbol& sym);
    void insertRelation(const Relation& rel);

    // Clear data for a file (before re-indexing)
    void clearFile(const std::string& path);

    // Language detection
    static std::string detectLanguage(const std::filesystem::path& path);

    // Per-language symbol extraction
    void extractCppSymbols(const std::string& rel_path, const std::string& content);
    void extractPythonSymbols(const std::string& rel_path, const std::string& content);
    void extractIncludes(const std::string& rel_path, const std::string& content,
                         const std::string& language);

    sqlite3* db_ = nullptr;
    std::filesystem::path db_path_;
};

} // namespace wizard::index
