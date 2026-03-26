#include "tools/memory_tools.h"
#include "tools/tool_base.h"

#include <format>

namespace wizard::tools {

using ai::ToolResult;
using ai::json;

namespace {

std::shared_ptr<index::KnowledgeBase> g_mem_kb;

ToolResult saveLesson(const json& input) {
    if (!g_mem_kb || !g_mem_kb->isOpen()) return {false, "Knowledge base not initialized", {}};

    index::KnowledgeBase::Lesson lesson;
    lesson.category = input.value("category", "technique");
    lesson.title = input.value("title", "");
    lesson.content = input.value("content", "");
    lesson.tags = input.value("tags", "");
    lesson.project = input.value("project", "");
    lesson.language = input.value("language", "");
    lesson.confidence = input.value("confidence", 1.0);

    if (lesson.title.empty() || lesson.content.empty()) {
        return {false, "title and content are required", {}};
    }

    int id = g_mem_kb->saveLesson(lesson);
    return {true,
            std::format("Saved lesson #{}: [{}] {} (tags: {})", id, lesson.category, lesson.title, lesson.tags),
            {{"id", id}}};
}

ToolResult recallLessons(const json& input) {
    if (!g_mem_kb || !g_mem_kb->isOpen()) return {false, "Knowledge base not initialized", {}};

    auto query = input.value("query", "");
    int limit = input.value("limit", 10);

    if (query.empty()) return {false, "query is required", {}};

    auto lessons = g_mem_kb->recallLessons(query, limit);

    json results = json::array();
    std::string text;
    for (const auto& l : lessons) {
        results.push_back({
            {"id", l.id}, {"category", l.category}, {"title", l.title},
            {"content", l.content}, {"tags", l.tags}, {"project", l.project},
            {"language", l.language}, {"confidence", l.confidence},
            {"use_count", l.use_count}
        });
        text += std::format("  [{}] {} (confidence: {:.0f}%, used {}x)\n    {}\n\n",
                            l.category, l.title, l.confidence * 100, l.use_count,
                            l.content.substr(0, 150));

        // Auto-mark as used
        g_mem_kb->markLessonUsed(l.id);
    }

    return {true,
            std::format("Found {} relevant lessons:\n\n{}", lessons.size(), text),
            results};
}

ToolResult saveProjectNote(const json& input) {
    if (!g_mem_kb || !g_mem_kb->isOpen()) return {false, "Knowledge base not initialized", {}};

    index::KnowledgeBase::ProjectNote note;
    note.project = input.value("project", "");
    note.topic = input.value("topic", "");
    note.content = input.value("content", "");

    if (note.project.empty() || note.topic.empty() || note.content.empty()) {
        return {false, "project, topic, and content are required", {}};
    }

    int id = g_mem_kb->saveProjectNote(note);
    return {true,
            std::format("Saved project note #{}: {} / {}", id, note.project, note.topic),
            {{"id", id}}};
}

ToolResult getProjectNotes(const json& input) {
    if (!g_mem_kb || !g_mem_kb->isOpen()) return {false, "Knowledge base not initialized", {}};

    auto project = input.value("project", "");
    auto topic = input.value("topic", "");

    if (project.empty()) return {false, "project is required", {}};

    auto notes = g_mem_kb->getProjectNotes(project, topic);

    json results = json::array();
    std::string text;
    for (const auto& n : notes) {
        results.push_back({
            {"id", n.id}, {"project", n.project},
            {"topic", n.topic}, {"content", n.content}
        });
        text += std::format("  [{}] {}\n", n.topic, n.content.substr(0, 200));
    }

    return {true,
            std::format("{} notes for '{}'\n\n{}", notes.size(), project, text),
            results};
}

ToolResult saveDomainKnowledge(const json& input) {
    if (!g_mem_kb || !g_mem_kb->isOpen()) return {false, "Knowledge base not initialized", {}};

    index::KnowledgeBase::DomainKnowledge dk;
    dk.domain = input.value("domain", "");
    dk.topic = input.value("topic", "");
    dk.content = input.value("content", "");
    dk.source = input.value("source", "");
    dk.tags = input.value("tags", "");

    if (dk.domain.empty() || dk.topic.empty() || dk.content.empty()) {
        return {false, "domain, topic, and content are required", {}};
    }

    int id = g_mem_kb->saveDomainKnowledge(dk);
    return {true,
            std::format("Saved domain knowledge #{}: [{}] {} (source: {})",
                        id, dk.domain, dk.topic, dk.source.empty() ? "none" : dk.source),
            {{"id", id}}};
}

ToolResult searchDomainKnowledge(const json& input) {
    if (!g_mem_kb || !g_mem_kb->isOpen()) return {false, "Knowledge base not initialized", {}};

    auto query = input.value("query", "");
    auto domain = input.value("domain", "");
    int limit = input.value("limit", 10);

    if (query.empty()) return {false, "query is required", {}};

    auto results_vec = g_mem_kb->searchKnowledge(query, domain, limit);

    json results = json::array();
    std::string text;
    for (const auto& dk : results_vec) {
        results.push_back({
            {"id", dk.id}, {"domain", dk.domain}, {"topic", dk.topic},
            {"content", dk.content}, {"source", dk.source}, {"tags", dk.tags}
        });
        text += std::format("  [{}] {} — {}\n",
                            dk.domain, dk.topic, dk.content.substr(0, 120));
    }

    return {true,
            std::format("Found {} knowledge entries:\n\n{}", results_vec.size(), text),
            results};
}

} // anonymous namespace

void registerMemoryTools(
    ai::ToolRegistry& registry,
    std::shared_ptr<security::Governor> governor,
    std::shared_ptr<index::KnowledgeBase> kb) {

    g_mem_kb = std::move(kb);

    registry.registerTool(makeGovernedTool(
        "save_lesson",
        "Save a lesson learned from a task. Categories: bug_fix, pattern, pitfall, technique, architecture. "
        "The wizard remembers these across sessions and can recall them for future similar tasks.",
        json{
            {"type", "object"},
            {"properties", {
                {"category", {{"type", "string"}, {"enum", {"bug_fix", "pattern", "pitfall", "technique", "architecture"}},
                              {"description", "Lesson category"}}},
                {"title", {{"type", "string"}, {"description", "Short descriptive title"}}},
                {"content", {{"type", "string"}, {"description", "What was learned, including context and solution"}}},
                {"tags", {{"type", "string"}, {"description", "Comma-separated tags for search"}}},
                {"project", {{"type", "string"}, {"description", "Project name (optional)"}}},
                {"language", {{"type", "string"}, {"description", "Programming language (optional)"}}},
                {"confidence", {{"type", "number"}, {"description", "Confidence 0.0-1.0 (default: 1.0)"}}}
            }},
            {"required", json::array({"title", "content"})}
        },
        governor, saveLesson
    ));

    registry.registerTool(makeGovernedTool(
        "recall_lessons",
        "Search wizard's memory for lessons relevant to the current task. Returns past bug fixes, "
        "patterns, pitfalls, and techniques. The wizard gets smarter over time as it accumulates lessons.",
        json{
            {"type", "object"},
            {"properties", {
                {"query", {{"type", "string"}, {"description", "What you're working on — searches titles, content, tags"}}},
                {"limit", {{"type", "integer"}, {"description", "Maximum lessons to return (default: 10)"}}}
            }},
            {"required", json::array({"query"})}
        },
        governor, recallLessons
    ));

    registry.registerTool(makeGovernedTool(
        "save_project_note",
        "Save knowledge about a specific project — architecture decisions, conventions, gotchas, "
        "build quirks, team preferences. Persists across sessions. Updates if same project+topic exists.",
        json{
            {"type", "object"},
            {"properties", {
                {"project", {{"type", "string"}, {"description", "Project name"}}},
                {"topic", {{"type", "string"}, {"description", "Topic: architecture, conventions, gotchas, dependencies, build, testing"}}},
                {"content", {{"type", "string"}, {"description", "The knowledge to save"}}}
            }},
            {"required", json::array({"project", "topic", "content"})}
        },
        governor, saveProjectNote
    ));

    registry.registerTool(makeGovernedTool(
        "get_project_notes",
        "Retrieve saved knowledge about a project. Use at the start of each session to recall "
        "project-specific context — build commands, architecture, conventions, known issues.",
        json{
            {"type", "object"},
            {"properties", {
                {"project", {{"type", "string"}, {"description", "Project name"}}},
                {"topic", {{"type", "string"}, {"description", "Filter by topic (optional)"}}}
            }},
            {"required", json::array({"project"})}
        },
        governor, getProjectNotes
    ));

    registry.registerTool(makeGovernedTool(
        "save_knowledge",
        "Store domain knowledge from books, articles, or documentation. Categories: cpp, python, "
        "design_patterns, algorithms, data_structures, math, physics, networking, security, testing. "
        "The wizard can internalize knowledge to apply to future coding tasks.",
        json{
            {"type", "object"},
            {"properties", {
                {"domain", {{"type", "string"}, {"description", "Knowledge domain (cpp, python, design_patterns, algorithms, math, physics, etc.)"}}},
                {"topic", {{"type", "string"}, {"description", "Specific topic within the domain"}}},
                {"content", {{"type", "string"}, {"description", "The knowledge content — techniques, formulas, patterns, rules"}}},
                {"source", {{"type", "string"}, {"description", "Source reference (book, article, URL)"}}},
                {"tags", {{"type", "string"}, {"description", "Comma-separated search tags"}}}
            }},
            {"required", json::array({"domain", "topic", "content"})}
        },
        governor, saveDomainKnowledge
    ));

    registry.registerTool(makeGovernedTool(
        "search_knowledge",
        "Search the wizard's internalized domain knowledge. Find relevant techniques, patterns, "
        "formulas, or rules from books and articles the wizard has studied.",
        json{
            {"type", "object"},
            {"properties", {
                {"query", {{"type", "string"}, {"description", "What to search for"}}},
                {"domain", {{"type", "string"}, {"description", "Filter by domain (optional)"}}},
                {"limit", {{"type", "integer"}, {"description", "Maximum results (default: 10)"}}}
            }},
            {"required", json::array({"query"})}
        },
        governor, searchDomainKnowledge
    ));
}

} // namespace wizard::tools
