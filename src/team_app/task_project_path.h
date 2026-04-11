#pragma once

#include <filesystem>
#include <string>

namespace team_app {

std::string inferTaskProjectPath(const std::string& task_text,
                                 const std::filesystem::path& fallback = {});

} // namespace team_app
