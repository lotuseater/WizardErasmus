#include <gtest/gtest.h>

#include "team_app/local_environment_note.h"

#include <chrono>
#include <filesystem>
#include <fstream>

namespace {

std::filesystem::path makeTempRoot(const std::string& name) {
    const auto now = std::chrono::steady_clock::now().time_since_epoch().count();
    std::filesystem::path path =
        std::filesystem::temp_directory_path() /
        ("wizard_team_app_local_env_" + name + "_" + std::to_string(now));
    std::filesystem::create_directories(path);
    return path;
}

TEST(LocalEnvironmentNoteTest, ReportsUnbornHeadContractGateMismatch) {
    const std::filesystem::path root = makeTempRoot("unborn");
    std::filesystem::create_directories(root / ".git");
    {
        std::ofstream head(root / ".git" / "HEAD");
        ASSERT_TRUE(head.good());
        head << "ref: refs/heads/main\n";
    }
    {
        std::ofstream gate(root / "GATE_1_CONTRACT_SHA");
        ASSERT_TRUE(gate.good());
        gate << "0ca89306a433cac8eb60d510663e3f4f891802316372fbb6dc6d52a75ac19229\n";
    }

    const std::string note = team_app::detectLocalEnvironmentNote(root);

    EXPECT_NE(note.find("no initial git commit"), std::string::npos);
    EXPECT_NE(note.find("GATE_1_CONTRACT_SHA"), std::string::npos);
    EXPECT_NE(note.find("contract markers"), std::string::npos);

    std::error_code ec;
    std::filesystem::remove_all(root, ec);
}

} // namespace
