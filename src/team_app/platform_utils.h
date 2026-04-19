#pragma once

#include <filesystem>
#include <string>
#include <vector>

namespace team_app {

[[nodiscard]] std::string wideToUtf8Portable(const std::wstring& text);
[[nodiscard]] std::wstring utf8ToWidePortable(const std::string& text);

[[nodiscard]] unsigned long long monotonicTickMs();
[[nodiscard]] unsigned int currentProcessIdPortable();
[[nodiscard]] bool isProcessRunningPortable(unsigned int pid);

[[nodiscard]] std::string localTimestampForFilenamePortable(bool include_millis = false);

[[nodiscard]] std::filesystem::path currentExecutablePathPortable();
[[nodiscard]] std::filesystem::path teamAppConsoleBinaryPathPortable();
[[nodiscard]] std::filesystem::path homeDirectoryPortable();
[[nodiscard]] std::filesystem::path codexConfigPathPortable();
[[nodiscard]] std::filesystem::path defaultRunArtifactRootPortable();
[[nodiscard]] std::filesystem::path transientArtifactRootPortable();
[[nodiscard]] std::filesystem::path beaconPathPortable();

[[nodiscard]] std::string normalizedPathKeyPortable(const std::filesystem::path& path);
[[nodiscard]] std::string trustedProjectHeaderPortable(const std::filesystem::path& path);

[[nodiscard]] bool setEnvVarPortable(const std::string& key, const std::string& value);
[[nodiscard]] std::string searchPathForExecutablePortable(
    const std::vector<std::string>& candidate_names);

} // namespace team_app
