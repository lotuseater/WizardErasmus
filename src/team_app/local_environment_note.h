#pragma once

#include <filesystem>
#include <string>

namespace team_app {

std::string detectLocalEnvironmentNote(const std::filesystem::path& repo_root);

} // namespace team_app
