#include <gtest/gtest.h>

#include "server/tool_dispatch_temp.h"

#include <filesystem>
#include <fstream>

namespace wizard::server {
namespace {

TEST(ToolDispatchTempTest, TempFilesAreUniqueAndCleanedUp) {
    std::filesystem::path first_path;
    std::filesystem::path second_path;

    {
        ScopedTempJsonFile first;
        ScopedTempJsonFile second;

        ASSERT_TRUE(first.write(R"({"tool":"one"})"));
        ASSERT_TRUE(second.write(R"({"tool":"two"})"));

        first_path = first.path();
        second_path = second.path();

        EXPECT_NE(first_path, second_path);
        EXPECT_TRUE(std::filesystem::exists(first_path));
        EXPECT_TRUE(std::filesystem::exists(second_path));
    }

    EXPECT_FALSE(std::filesystem::exists(first_path));
    EXPECT_FALSE(std::filesystem::exists(second_path));
}

} // anonymous namespace
} // namespace wizard::server
