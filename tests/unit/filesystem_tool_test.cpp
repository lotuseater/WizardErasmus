#include <gtest/gtest.h>

#include "tools/filesystem_tool.h"
#include "tools/tool_base.h"
#include "security/governor.h"
#include "security/allowlist.h"
#include "security/audit_log.h"

#include <filesystem>
#include <fstream>

namespace wizard::tools {
namespace {

namespace fs = std::filesystem;

class FilesystemToolTest : public ::testing::Test {
protected:
    void SetUp() override {
        // Set up permissive governor for testing
        allowlist_ = std::make_shared<security::Allowlist>();
        // Allow temp directory for testing
        temp_dir_ = fs::temp_directory_path() / "wizard_fs_test";
        fs::create_directories(temp_dir_);
        allowlist_->addWorkspace(temp_dir_.string());

        auto pid = std::to_string(
#ifdef _WIN32
            _getpid()
#else
            getpid()
#endif
        );
        audit_path_ = fs::temp_directory_path() /
                       ("wizard_fs_test_audit_" + pid + ".log");
        audit_log_ = std::make_shared<security::AuditLog>(audit_path_);

        governor_ = std::make_shared<security::Governor>(allowlist_, audit_log_);

        // Register filesystem tools
        registerFilesystemTools(registry_, governor_);
    }

    void TearDown() override {
        governor_.reset();
        audit_log_.reset();
        std::error_code ec;
        fs::remove_all(temp_dir_, ec);
        fs::remove(audit_path_, ec);
    }

    // Helper: create a test file
    void createTestFile(const std::string& name, const std::string& content) {
        std::ofstream f(temp_dir_ / name);
        f << content;
    }

    ai::ToolRegistry registry_;
    std::shared_ptr<security::Allowlist> allowlist_;
    std::shared_ptr<security::AuditLog> audit_log_;
    std::shared_ptr<security::Governor> governor_;
    fs::path temp_dir_;
    fs::path audit_path_;
};


// ── browse_directory ─────────────────────────────────────────────────

TEST_F(FilesystemToolTest, BrowseDirectoryListsFiles) {
    createTestFile("hello.txt", "world");
    createTestFile("main.cpp", "int main() {}");

    auto result = registry_.execute("browse_directory",
        {{"path", temp_dir_.string()}});
    ASSERT_TRUE(result.has_value());
    EXPECT_TRUE(result->success);
    EXPECT_FALSE(result->structured_data.empty());

    // Should list our 2 files
    bool found_hello = false, found_main = false;
    for (const auto& entry : result->structured_data) {
        if (entry["name"] == "hello.txt") found_hello = true;
        if (entry["name"] == "main.cpp") found_main = true;
    }
    EXPECT_TRUE(found_hello);
    EXPECT_TRUE(found_main);
}

TEST_F(FilesystemToolTest, BrowseDirectoryNonexistent) {
    auto result = registry_.execute("browse_directory",
        {{"path", (temp_dir_ / "nonexistent").string()}});
    ASSERT_TRUE(result.has_value());
    EXPECT_FALSE(result->success);
    EXPECT_TRUE(result->content.find("does not exist") != std::string::npos);
}

TEST_F(FilesystemToolTest, BrowseDirectoryHiddenFiles) {
    createTestFile(".hidden", "secret");
    createTestFile("visible.txt", "public");

    // Without show_hidden
    auto result = registry_.execute("browse_directory",
        {{"path", temp_dir_.string()}, {"show_hidden", false}});
    ASSERT_TRUE(result.has_value());
    bool found_hidden = false;
    for (const auto& entry : result->structured_data) {
        if (entry["name"] == ".hidden") found_hidden = true;
    }
    EXPECT_FALSE(found_hidden);

    // With show_hidden
    result = registry_.execute("browse_directory",
        {{"path", temp_dir_.string()}, {"show_hidden", true}});
    ASSERT_TRUE(result.has_value());
    found_hidden = false;
    for (const auto& entry : result->structured_data) {
        if (entry["name"] == ".hidden") found_hidden = true;
    }
    EXPECT_TRUE(found_hidden);
}

TEST_F(FilesystemToolTest, BrowseDirectoryNotADirectory) {
    createTestFile("notadir.txt", "content");
    auto result = registry_.execute("browse_directory",
        {{"path", (temp_dir_ / "notadir.txt").string()}});
    ASSERT_TRUE(result.has_value());
    EXPECT_FALSE(result->success);
    EXPECT_TRUE(result->content.find("Not a directory") != std::string::npos);
}


// ── read_file ────────────────────────────────────────────────────────

TEST_F(FilesystemToolTest, ReadFileReturnsContent) {
    createTestFile("test.txt", "line1\nline2\nline3\n");

    auto result = registry_.execute("read_file",
        {{"path", (temp_dir_ / "test.txt").string()}});
    ASSERT_TRUE(result.has_value());
    EXPECT_TRUE(result->success);
    EXPECT_TRUE(result->content.find("line1") != std::string::npos);
    EXPECT_TRUE(result->content.find("line2") != std::string::npos);
    EXPECT_EQ(result->structured_data["lines_read"], 3);
}

TEST_F(FilesystemToolTest, ReadFileWithOffset) {
    createTestFile("offset.txt", "line1\nline2\nline3\nline4\n");

    auto result = registry_.execute("read_file",
        {{"path", (temp_dir_ / "offset.txt").string()}, {"offset", 2}});
    ASSERT_TRUE(result.has_value());
    EXPECT_TRUE(result->success);
    // Should skip first 2 lines
    EXPECT_TRUE(result->content.find("line3") != std::string::npos);
    EXPECT_TRUE(result->content.find("line1") == std::string::npos);
}

TEST_F(FilesystemToolTest, ReadFileWithMaxLines) {
    std::string content;
    for (int i = 1; i <= 10; i++)
        content += "line" + std::to_string(i) + "\n";
    createTestFile("many.txt", content);

    auto result = registry_.execute("read_file",
        {{"path", (temp_dir_ / "many.txt").string()}, {"max_lines", 3}});
    ASSERT_TRUE(result.has_value());
    EXPECT_TRUE(result->success);
    EXPECT_EQ(result->structured_data["lines_read"], 3);
}

TEST_F(FilesystemToolTest, ReadFileNonexistent) {
    auto result = registry_.execute("read_file",
        {{"path", (temp_dir_ / "nope.txt").string()}});
    ASSERT_TRUE(result.has_value());
    EXPECT_FALSE(result->success);
    EXPECT_TRUE(result->content.find("does not exist") != std::string::npos);
}

TEST_F(FilesystemToolTest, ReadFileEmptyPath) {
    auto result = registry_.execute("read_file", {{"path", ""}});
    ASSERT_TRUE(result.has_value());
    EXPECT_FALSE(result->success);
    EXPECT_TRUE(result->content.find("required") != std::string::npos);
}


// ── write_file ───────────────────────────────────────────────────────

TEST_F(FilesystemToolTest, WriteFileCreatesFile) {
    auto path = (temp_dir_ / "new_file.txt").string();
    auto result = registry_.execute("write_file",
        {{"path", path}, {"content", "hello world"}});
    ASSERT_TRUE(result.has_value());
    EXPECT_TRUE(result->success);

    // Verify file exists and has correct content
    std::ifstream f(path);
    std::string content((std::istreambuf_iterator<char>(f)),
                         std::istreambuf_iterator<char>());
    EXPECT_EQ(content, "hello world");
}

TEST_F(FilesystemToolTest, WriteFileCreatesParentDirs) {
    auto path = (temp_dir_ / "sub" / "deep" / "file.txt").string();
    auto result = registry_.execute("write_file",
        {{"path", path}, {"content", "nested"}});
    ASSERT_TRUE(result.has_value());
    EXPECT_TRUE(result->success);
    EXPECT_TRUE(fs::exists(path));
}

TEST_F(FilesystemToolTest, WriteFileEmptyPath) {
    auto result = registry_.execute("write_file",
        {{"path", ""}, {"content", "test"}});
    ASSERT_TRUE(result.has_value());
    EXPECT_FALSE(result->success);
}

TEST_F(FilesystemToolTest, WriteFileOverwrites) {
    auto path = (temp_dir_ / "overwrite.txt").string();
    (void)registry_.execute("write_file", {{"path", path}, {"content", "original"}});
    (void)registry_.execute("write_file", {{"path", path}, {"content", "replaced"}});

    std::ifstream f(path);
    std::string content((std::istreambuf_iterator<char>(f)),
                         std::istreambuf_iterator<char>());
    EXPECT_EQ(content, "replaced");
}


// ── copy_file ────────────────────────────────────────────────────────

TEST_F(FilesystemToolTest, CopyFileSuccess) {
    createTestFile("source.txt", "copy me");
    auto dst = (temp_dir_ / "dest.txt").string();

    auto result = registry_.execute("copy_file",
        {{"source", (temp_dir_ / "source.txt").string()},
         {"destination", dst}});
    ASSERT_TRUE(result.has_value());
    EXPECT_TRUE(result->success);

    std::ifstream f(dst);
    std::string content((std::istreambuf_iterator<char>(f)),
                         std::istreambuf_iterator<char>());
    EXPECT_EQ(content, "copy me");
}

TEST_F(FilesystemToolTest, CopyFileSourceMissing) {
    auto result = registry_.execute("copy_file",
        {{"source", (temp_dir_ / "nope.txt").string()},
         {"destination", (temp_dir_ / "dst.txt").string()}});
    ASSERT_TRUE(result.has_value());
    EXPECT_FALSE(result->success);
    EXPECT_TRUE(result->content.find("does not exist") != std::string::npos);
}

TEST_F(FilesystemToolTest, CopyFileOutsideWorkspaceBlockedByGovernor) {
    createTestFile("source.txt", "copy me");
    auto outside_dir = temp_dir_.parent_path() / "wizard_fs_outside";
    std::error_code ec;
    fs::create_directories(outside_dir, ec);

    auto result = registry_.execute("copy_file",
        {{"source", (temp_dir_ / "source.txt").string()},
         {"destination", (outside_dir / "dest.txt").string()}});
    ASSERT_TRUE(result.has_value());
    EXPECT_FALSE(result->success);
    EXPECT_TRUE(result->content.find("security policy") != std::string::npos);

    fs::remove_all(outside_dir, ec);
}

TEST_F(FilesystemToolTest, CopyFileMissingParams) {
    auto result = registry_.execute("copy_file",
        {{"source", ""}, {"destination", ""}});
    ASSERT_TRUE(result.has_value());
    EXPECT_FALSE(result->success);
    EXPECT_TRUE(result->content.find("required") != std::string::npos);
}


// ── Tool registration ────────────────────────────────────────────────

TEST_F(FilesystemToolTest, AllToolsRegistered) {
    EXPECT_TRUE(registry_.hasTool("browse_directory"));
    EXPECT_TRUE(registry_.hasTool("read_file"));
    EXPECT_TRUE(registry_.hasTool("write_file"));
    EXPECT_TRUE(registry_.hasTool("copy_file"));
    EXPECT_EQ(registry_.size(), 4u);
}

} // anonymous namespace
} // namespace wizard::tools
