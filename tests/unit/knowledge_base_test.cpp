#include <gtest/gtest.h>

#include "index/knowledge_base.h"

#include <filesystem>
#include <fstream>

namespace wizard::index {
namespace {

TEST(KnowledgeBaseTest, IndexProjectSurvivesRegexComplexityInSingleLine) {
    namespace fs = std::filesystem;

    const auto temp_root = fs::temp_directory_path() / "wizard_kb_regex_guard";
    fs::remove_all(temp_root);
    fs::create_directories(temp_root);

    const auto source_path = temp_root / "problematic.cpp";
    {
        std::ofstream source(source_path);
        ASSERT_TRUE(source.is_open());
        source
            << "#include <string>\n"
            << "void safe_fn() {}\n"
            << "void reproduce_regex_issue() {\n"
            << "    blackboard.execution_history.push_back({actionable.id, actionable.action, to_string(step_review.status),\n"
            << "                                            step_review.suggested_changes.empty() ? \"reviewer requested a safer variant\"\n"
            << "                                                                                 : step_review.suggested_changes.front()});\n"
            << "}\n";
    }

    {
        KnowledgeBase kb(temp_root / "kb.sqlite");
        ASSERT_TRUE(kb.isOpen());

        KnowledgeBase::IndexStats stats;
        EXPECT_NO_THROW(stats = kb.indexProject(temp_root, 100));
        EXPECT_GE(stats.files_scanned, 1);

        const auto symbols = kb.searchSymbols("safe_fn", 10);
        EXPECT_FALSE(symbols.empty());
    }

    fs::remove_all(temp_root);
}

} // anonymous namespace
} // namespace wizard::index
