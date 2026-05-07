#include <gtest/gtest.h>

#include "team_app/task_project_path.h"

#include <chrono>
#include <filesystem>
#include <fstream>

namespace {

std::filesystem::path makeTempRoot(const std::string& name) {
    const auto now = std::chrono::steady_clock::now().time_since_epoch().count();
    std::filesystem::path path =
        std::filesystem::temp_directory_path() /
        ("wizard_team_app_task_path_" + name + "_" + std::to_string(now));
    std::filesystem::create_directories(path);
    return path;
}

TEST(TaskProjectPathTest, InfersChildFolderUnderExplicitAbsoluteParentWhenItExists) {
    const std::filesystem::path root = makeTempRoot("child");
    const std::filesystem::path parent = root / "GitHub";
    const std::filesystem::path child = parent / "MagicHat";
    std::filesystem::create_directories(child);

    const std::string task =
        "create in " + parent.string() + "/    a new folder MagicHat.\n"
        "Init git repo there.";

    EXPECT_EQ(team_app::inferTaskProjectPath(task), child.string());

    std::error_code ec;
    std::filesystem::remove_all(root, ec);
}

TEST(TaskProjectPathTest, FallsBackToSavedParentAndUpgradesToChildIfPresent) {
    const std::filesystem::path root = makeTempRoot("fallback");
    const std::filesystem::path child = root / "MagicHat";
    std::filesystem::create_directories(child);

    const std::string task = "Create a new folder MagicHat and init git repo there.";

    EXPECT_EQ(team_app::inferTaskProjectPath(task, root), child.string());

    std::error_code ec;
    std::filesystem::remove_all(root, ec);
}

TEST(TaskProjectPathTest, PreservesExactWorkOnlyInDirectoryInsideRepo) {
    const std::filesystem::path root = makeTempRoot("work_only_in");
    const std::filesystem::path repo = root / "Wizard_Erasmus";
    const std::filesystem::path project = repo / "fixtures" / "bounded_task";
    std::filesystem::create_directories(project);
    std::filesystem::create_directories(repo / ".git");

    const std::string task =
        "Work only in: " + project.string() + "\n\n"
        "Operational coordination only.";

    EXPECT_EQ(team_app::inferTaskProjectPath(task), project.lexically_normal().string());

    std::error_code ec;
    std::filesystem::remove_all(root, ec);
}

TEST(TaskProjectPathTest, ExplicitFilePathInsideRepoResolvesToContainingDirectory) {
    const std::filesystem::path root = makeTempRoot("explicit_file");
    const std::filesystem::path repo = root / "Wizard_Erasmus";
    const std::filesystem::path project = repo / "fixtures" / "bounded_task";
    const std::filesystem::path file = project / "notes.md";
    std::filesystem::create_directories(project);
    std::filesystem::create_directories(repo / ".git");
    std::ofstream(file) << "notes";

    const std::string task =
        "Please inspect " + file.string() + " and continue the work there.";

    EXPECT_EQ(team_app::inferTaskProjectPath(task), project.lexically_normal().string());

    std::error_code ec;
    std::filesystem::remove_all(root, ec);
}

} // namespace
